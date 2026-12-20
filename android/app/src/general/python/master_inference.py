"""Context overlays for Kronos. Scores are heuristics, never win probabilities.

The pretrained tokenizer has no macro input or directional token vocabulary.
Consequently we select whole sampled paths, and expose a *separate synthetic
scenario* on conflict instead of pretending arbitrary logit edits are calibrated.
No orders are placed by this module.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

COLS = ["open", "high", "low", "close", "volume", "amount"]
WEIGHTS = {"macro": 0.30, "policy": 0.30, "earnings": 0.20, "supply_demand": 0.20}


def validate_history(frame):
    """Reject broken observations rather than passing them into normalization."""
    d = frame.copy().reset_index(drop=True)
    if len(d) < 60 or not {"timestamps", *COLS}.issubset(d.columns):
        raise ValueError("At least 60 OHLCV/amount candles with timestamps are required")
    d[COLS] = d[COLS].apply(pd.to_numeric, errors="raise")
    d["timestamps"] = pd.to_datetime(d.timestamps, errors="raise")
    if d.timestamps.isna().any() or not d.timestamps.is_monotonic_increasing or d.timestamps.duplicated().any():
        raise ValueError("History timestamps must be unique, valid and increasing")
    if not np.isfinite(d[COLS].to_numpy()).all():
        raise ValueError("History contains non-finite numbers")
    if (d[COLS[:4]] <= 0).any().any() or (d[["volume", "amount"]] < 0).any().any():
        raise ValueError("Prices must be positive; volume and amount must be nonnegative")
    if (d.high < d[["open", "close", "low"]].max(axis=1)).any() or (d.low > d[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("History contains invalid candle geometry")
    return d


def technical_sketch(frame):
    """Use only observed bars; a pivot needs three already observed bars to confirm.

    Order blocks are explicitly heuristic opposite candles before displacement,
    not evidence of institutional orders. Fibonacci anchors follow swing order.
    """
    d = frame.tail(240).reset_index(drop=True)
    previous = d.close.shift(1)
    tr = pd.concat([d.high - d.low, (d.high - previous).abs(), (d.low - previous).abs()], axis=1).max(axis=1)
    atr = max(float(tr.tail(20).mean()), float(d.close.iloc[-1]) * 1e-6)
    px = float(d.close.iloc[-1])
    fast, slow = float(d.close.tail(20).mean()), float(d.close.tail(50).mean())
    score = float(np.clip((fast - slow) / atr / 3, -1, 1))
    direction = 1 if score >= 0.15 else -1 if score <= -0.15 else 0
    pivots = {}
    lines = []
    for column, is_high in (("high", True), ("low", False)):
        values = d[column].to_numpy()
        indices = [i for i in range(3, len(d) - 3)
                   if values[i] == (max(values[i-3:i+4]) if is_high else min(values[i-3:i+4]))]
        pivots[column] = indices
        if len(indices) >= 2:
            a, b = indices[-2:]
            slope = float((values[b] - values[a]) / (b - a))
            lines.append(dict(kind="resistance" if is_high else "support", slope_per_bar=slope,
                              points=[dict(time=int(pd.Timestamp(d.timestamps.iloc[i]).timestamp()), value=float(values[i])) for i in (a, b)],
                              current=float(values[b] + slope * (len(d) - 1 - b))))
    high_idx = pivots["high"][-1] if pivots["high"] else int(d.high.idxmax())
    low_idx = pivots["low"][-1] if pivots["low"] else int(d.low.idxmin())
    # Choose the preceding opposite pivot, so anchors represent one ordered swing.
    rising = high_idx > low_idx
    if rising:
        prior = [i for i in pivots["low"] if i < high_idx]
        low_idx = prior[-1] if prior else int(d.low.iloc[:high_idx + 1].idxmin())
    else:
        prior = [i for i in pivots["high"] if i < low_idx]
        high_idx = prior[-1] if prior else int(d.high.iloc[:low_idx + 1].idxmax())
    hi, lo = float(d.high.iloc[high_idx]), float(d.low.iloc[low_idx])
    span = max(hi - lo, 0)
    fib = {str(r): float(hi - span * r if rising else lo + span * r) for r in (0.382, 0.618, 0.786)}
    extensions = {str(r): float(lo + span * r if rising else hi - span * r) for r in (1.272, 1.618)}
    blocks = []
    for i in range(max(1, len(d) - 80), len(d)):
        before, candle = d.iloc[i-1], d.iloc[i]
        body = candle.close - candle.open
        if abs(body) > 1.5 * atr and (before.close - before.open) * body < 0:
            side = 1 if body > 0 else -1
            lower, upper = float(before.low), float(before.high)
            later = d.close.iloc[i:]
            if not ((later < lower).any() if side == 1 else (later > upper).any()):
                blocks.append(dict(direction=side, low=lower, high=upper,
                                   time=int(pd.Timestamp(before.timestamps).timestamp())))
    prior_hi, prior_lo = float(d.high.iloc[-21:-1].max()), float(d.low.iloc[-21:-1].min())
    breakout = 1 if px > prior_hi else -1 if px < prior_lo else 0
    sweep = "upper" if d.high.iloc[-1] > prior_hi and px <= prior_hi else "lower" if d.low.iloc[-1] < prior_lo and px >= prior_lo else "none"
    return dict(direction=direction, score=score, atr=atr, price=px,
                structure="bullish" if direction == 1 else "bearish" if direction == -1 else "mixed",
                breakout=breakout, liquidity_sweep=sweep, trendlines=lines,
                swing_high=hi, swing_low=lo, fibonacci=fib, extensions=extensions,
                swing_direction="up" if rising else "down", order_blocks=blocks[-4:],
                note="Technical heuristics; order blocks do not establish institutional activity.")


def fundamental_gears(document, exchange, symbol, as_of=None):
    """Ingest explicitly attributed, asset-specific directional assessments.

    A score is the source author's assessment of impact on THIS asset [-1,1],
    not the sign of an interest-rate change. Missing categories keep zero weight
    rather than being silently reweighted into strong evidence. Expired, future,
    unscoped or unattributed inputs cannot trigger an override.
    """
    now = pd.Timestamp.now(tz="UTC") if as_of is None else pd.Timestamp(as_of)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    if not isinstance(document, dict) or not isinstance(document.get("signals", []), list):
        raise ValueError("Fundamental context must be an object containing a signals list")
    accepted, rejected, buckets = [], [], {k: [] for k in WEIGHTS}
    for signal in document.get("signals", []):
        try:
            if not isinstance(signal, dict):
                raise ValueError("signal must be an object")
            if signal.get("exchange") != exchange or signal.get("symbol") != symbol:
                raise ValueError("different exchange or symbol")
            category = signal["category"]
            if category not in WEIGHTS:
                raise ValueError("unknown category")
            for key in ("source", "summary"):
                if not isinstance(signal.get(key), str) or not signal[key].strip():
                    raise ValueError("source and summary are required")
            observed = pd.Timestamp(signal["observed_at"])
            expires = pd.Timestamp(signal["expires_at"])
            if pd.isna(observed) or pd.isna(expires) or observed.tzinfo is None or expires.tzinfo is None:
                raise ValueError("dated evidence needs timezone-aware timestamps")
            if not observed <= now < expires:
                raise ValueError("evidence is expired or not yet observed")
            score, confidence = float(signal["score"]), float(signal["confidence"])
            if not np.isfinite([score, confidence]).all() or not -1 <= score <= 1 or not 0 <= confidence <= 1:
                raise ValueError("score or confidence outside allowed range")
            buckets[category].append(score * confidence)
            accepted.append(dict(signal, score=score, confidence=confidence))
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            rejected.append("Invalid context input. Check dates, values and source fields.")
    score = sum(WEIGHTS[k] * float(np.mean(v)) for k, v in buckets.items() if v)
    coverage = sum(WEIGHTS[k] for k, v in buckets.items() if v)
    direction = 1 if score >= 0.20 else -1 if score <= -0.20 else 0
    return dict(score=score, direction=direction, coverage=coverage,
                status="available" if accepted else "unavailable", accepted=accepted, rejected=rejected,
                weights=WEIGHTS, note="User/provider assessments; source attribution is not independent verification.")


def load_context(path=None):
    if path is None or not Path(path).exists():
        return {"signals": []}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def normalize_path(frame):
    """Repair decoder geometry, retaining an explicit repair count in metadata."""
    p = frame[COLS].astype(float).copy()
    if not np.isfinite(p.to_numpy()).all() or (p[COLS[:4]] <= 0).any().any():
        raise ValueError("Kronos produced non-finite or nonpositive prices")
    original = p.copy()
    p["high"] = original[COLS[:4]].max(axis=1)
    p["low"] = original[COLS[:4]].min(axis=1)
    p[["volume", "amount"]] = p[["volume", "amount"]].clip(lower=0)
    repairs = int((p != original).any(axis=1).sum())
    return p, repairs


def trap_scenario(base, technical, fundamental_direction):
    """An explicit counterfactual: brief technical extension, then FA reversal.

    This deterministic price-space construction is never labeled a model sample.
    Preserve modeled wick/body proportions and volume; make no volume catalyst up.
    """
    n = len(base)
    if n < 3:
        return None  # A one/two-candle horizon cannot express this pattern.
    ta, atr, px = technical["direction"], technical["atr"], technical["price"]
    step = np.linspace(0, 1, n)
    offset = np.interp(step, [0, 0.25, 1], [0.20 * ta, 0.70 * ta, 1.50 * fundamental_direction]) * atr
    p = base.copy()
    closes = np.maximum(px + offset, px * 0.001)
    opens = np.r_[px, closes[:-1]]
    upper = (base.high - base[["open", "close"]].max(axis=1)).clip(lower=0).to_numpy()
    lower = (base[["open", "close"]].min(axis=1) - base.low).clip(lower=0).to_numpy()
    p["open"], p["close"] = opens, closes
    p["high"] = np.maximum(opens, closes) + upper
    p["low"] = np.maximum(np.minimum(opens, closes) - lower, px * 0.0001)
    p["amount"] = p.volume * p[COLS[:4]].mean(axis=1)
    return p


def run_master(predictor, history, future, context, exchange, symbol, candidates=3, as_of=None):
    history = validate_history(history)
    if not 1 <= candidates <= 5 or not 1 <= len(future) <= 120:
        raise ValueError("Use 1–5 candidate paths and 1–120 future candles")
    future = pd.DatetimeIndex(future)
    if future.isna().any() or not future.is_monotonic_increasing or future.has_duplicates or future[0] <= history.timestamps.iloc[-1]:
        raise ValueError("Forecast timestamps must increase uniquely after the observed history")
    ta = technical_sketch(history)
    fa = fundamental_gears(context, exchange, symbol, as_of)
    td, fd = ta["direction"], fa["direction"]
    state = "conflict" if td * fd == -1 else "alignment" if td * fd == 1 else "unconfirmed"
    # Alter sampling breadth on conflict, but do not claim this forces direction.
    temperature, top_p = (1.15, 0.95) if state == "conflict" else (1.0, 0.90)
    target = fd or td
    ctx = history.tail(480).reset_index(drop=True)
    paths, summaries = [], []
    for i in range(candidates):
        raw = predictor.predict(df=ctx[COLS], x_timestamp=ctx.timestamps,
                                y_timestamp=pd.Series(future), pred_len=len(future),
                                T=temperature, top_p=top_p, sample_count=1, verbose=False)
        p, repairs = normalize_path(raw)
        paths.append(p)
        move = float((p.close.iloc[-1] - ta["price"]) / ta["atr"])
        # The score ranks direction, bounded to avoid preferring extreme outliers.
        rank = float(target * np.tanh(move) - 0.05 * max(abs(move) - 4, 0)) if target else -abs(move)
        summaries.append(dict(candidate=i + 1, end_close=float(p.close.iloc[-1]),
                              move_atr=move, ranking_score=rank, geometry_repairs=repairs,
                              matches_direction=bool(target and move * target > 0)))
    selected = max(range(len(paths)), key=lambda i: summaries[i]["ranking_score"])
    chosen = paths[selected]
    scenario = trap_scenario(chosen, ta, fd) if state == "conflict" else None
    invalidation = (max(ta["swing_high"], ta["price"]) + ta["atr"] * 0.25 if target < 0 else
                    max(min(ta["swing_low"], ta["price"]) - ta["atr"] * 0.25, ta["price"] * 0.0001) if target > 0 else None)
    metadata = dict(state=state, technical=ta, fundamentals=fa, selected_candidate=selected + 1,
                    candidates=summaries, sampling=dict(temperature=temperature, top_p=top_p),
                    selected_matches_direction=summaries[selected]["matches_direction"],
                    invalidation=invalidation, invalidation_direction="above" if target < 0 else "below" if target > 0 else None,
                    scenario_label="Synthetic fundamental-override scenario" if scenario is not None else None,
                    scenario_note="At least 3 forecast candles are required for a trap scenario" if state == "conflict" and scenario is None else None,
                    confidence="Uncalibrated: alignment is not a success probability",
                    volume_note="Model-derived volume; MT5 uses tick volume. Synthetic scenario retains sampled volume.")
    return chosen, paths[0], scenario, metadata


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Export a context-aware forecast from local OHLCV CSV")
    parser.add_argument("csv")
    parser.add_argument("--exchange", choices=["binance", "mt5", "psx"], required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--frequency", default="15min", help="Pandas frequency; use B for weekday-only daily sessions")
    parser.add_argument("--horizon", type=int, default=12)
    parser.add_argument("--candidates", type=int, default=3)
    parser.add_argument("--context", default="fundamental_context.json")
    parser.add_argument("--output", default="forecast_output")
    args = parser.parse_args()
    if not 1 <= args.horizon <= 120 or not 1 <= args.candidates <= 5:
        parser.error("Use 1–120 forecast candles and 1–5 candidate paths")
    from model import Kronos, KronosTokenizer, KronosPredictor
    d = validate_history(pd.read_csv(args.csv, parse_dates=["timestamps"]))
    future = pd.date_range(d.timestamps.iloc[-1] + pd.tseries.frequencies.to_offset(args.frequency), periods=args.horizon, freq=args.frequency)
    tok = KronosTokenizer.from_pretrained("NeoQuasar/Kronos-Tokenizer-base").eval()
    mod = Kronos.from_pretrained("NeoQuasar/Kronos-small").eval()
    pred = KronosPredictor(mod, tok, device="cpu", max_context=512)
    chosen, raw, scenario, meta = run_master(pred, d, future, load_context(args.context), args.exchange, args.symbol, args.candidates)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    chosen.to_csv(output / "selected.csv", index_label="timestamps")
    raw.to_csv(output / "baseline.csv", index_label="timestamps")
    if scenario is not None:
        scenario.to_csv(output / "synthetic_scenario.csv", index_label="timestamps")
    (output / "analysis.json").write_text(json.dumps(meta, indent=2, allow_nan=False), encoding="utf-8")
    print(f"Saved {meta['state']} forecast to {output.resolve()}")
