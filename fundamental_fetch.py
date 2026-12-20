"""Fetch attributed context without API keys or an extra language-model service.

Facts come from FRED, Binance, and PSX. Direction and confidence are conservative
rule-based estimates, NOT values asserted by the providers or calibrated odds.
Every request uses fixed provider URLs; user-entered URLs are never fetched.
"""
import csv
import io
import math
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

import pandas as pd
import requests


def _text(url, params=None):
    with requests.get(url, params=params, timeout=(4, 12), stream=True,
                      headers={"User-Agent": "StrategyFi/1.0 (public market data)"}) as response:
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_content(16384):
            size += len(chunk)
            if size > 2_000_000:
                raise ValueError("Provider response exceeds the size limit")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8-sig")


def _number(value):
    value = str(value).strip().replace(",", "")
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Provider returned a non-finite number")
    return result


def _clip(value):
    return max(-1.0, min(1.0, float(value)))


def _fred(series, now):
    """Use five published observations, retaining their actual observation dates."""
    start = (now - pd.Timedelta(days=45)).strftime("%Y-%m-%d")
    payload = _text("https://fred.stlouisfed.org/graph/fredgraph.csv", {"id": series, "cosd": start})
    rows = []
    for row in csv.DictReader(io.StringIO(payload)):
        if row.get(series) in (None, "", "."):
            continue
        date = pd.Timestamp(row.get("observation_date", row.get("DATE")), tz="UTC")
        if not pd.isna(date) and date <= now:
            rows.append((date, _number(row[series])))
    rows = sorted(dict(rows).items())
    if len(rows) < 5:
        raise ValueError("Fewer than five usable observations")
    before, latest = rows[-5], rows[-1]
    if (now - latest[0]) > pd.Timedelta(days=10):
        raise ValueError(f"Latest observation ({latest[0].date()}) is too old")
    return before, latest


def _signal(exchange, symbol, category, score, confidence, source, summary,
            observed, expires, now, **extra):
    return dict(exchange=exchange, symbol=symbol, category=category,
                score=round(_clip(score), 4), confidence=confidence, source=source,
                summary=summary, observed_at=observed.isoformat(), expires_at=expires.isoformat(),
                fetched_at=now.isoformat(), assessment_method="automatic_rules_v1",
                **extra)


def _macro(exchange, symbol, series, sign, confidence, now):
    before, latest = _fred(series, now)
    date, value = latest
    old_date, old_value = before
    if series == "DTWEXBGS":
        if old_value <= 0 or value <= 0:
            raise ValueError("Invalid dollar index")
        change = (value / old_value - 1) * 100
        score = sign * change / 1.0
        category, name = "macro", "Broad US dollar index"
        detail = f"{change:+.2f}%"
        rule = "A 1% move over five observations maps to a full-strength dollar-direction score."
    else:
        change = value - old_value
        score = sign * change / .25
        category = "policy"
        name = "US 10-year real Treasury yield" if series == "DFII10" else "US 2-year Treasury yield"
        detail = f"{change:+.2f} percentage points"
        rule = "A 0.25 percentage-point move over five observations maps to a full-strength yield-direction score."
    if abs(change) < (0.05 if series == "DTWEXBGS" else 0.01):
        score = 0
    direction = "supportive" if score > 0 else "a headwind" if score < 0 else "neutral"
    summary = (f"{name}: {value:.4f} on {date.date()}, {detail} since {old_date.date()}. "
               f"The app treats this move as {direction} for {symbol}. "
               "This is a macro proxy, not a prediction of the next central-bank decision.")
    return _signal(exchange, symbol, category, score, confidence,
                   f"https://fred.stlouisfed.org/series/{series}", summary, date,
                   min(date + pd.Timedelta(days=10), now + pd.Timedelta(hours=24)), now,
                   data_as_of=str(date.date()), baseline_date=str(old_date.date()),
                   value=value, previous_value=old_value, rule=rule,
                   confidence_basis="Fixed conservative rule weight; not a probability of price direction.")


def _funding(exchange, symbol, now):
    import json
    source = "https://fapi.binance.com/fapi/v1/fundingRate"
    rows = json.loads(_text(source, {"symbol": symbol, "limit": 3}))
    if not isinstance(rows, list) or not rows:
        raise ValueError("No funding observations returned")
    valid = []
    for row in rows:
        if row.get("symbol") != symbol:
            continue
        when = pd.Timestamp(_number(row["fundingTime"]), unit="ms", tz="UTC")
        rate = _number(row["fundingRate"])
        if when <= now and now - when <= pd.Timedelta(hours=36):
            valid.append((when, rate))
    if not valid:
        raise ValueError("Funding data is missing, stale or belongs to another symbol")
    valid.sort()
    observed = valid[-1][0]
    rate = sum(x[1] for x in valid) / len(valid)
    # Funding measures crowding; normal positive carry is not a bearish signal.
    score = -_clip((rate - .0001) / .0005) if rate > .0003 else -_clip(rate / .0005) if rate < -.0001 else 0
    note = "long crowding risk" if score < 0 else "short crowding risk" if score > 0 else "no extreme crowding signal"
    return _signal(exchange, symbol, "supply_demand", score, .40,
                   source + "?symbol=" + symbol + "&limit=3",
                   f"Mean funding across {len(valid)} recent payments: {rate * 100:+.4f}% per payment; {note}. "
                   "This positioning proxy does not measure token supply or company earnings.",
                   observed, min(observed + pd.Timedelta(hours=36), now + pd.Timedelta(hours=8)), now,
                   value=rate, data_as_of=observed.isoformat(),
                   rule="Contrarian crowding estimate only for funding above +0.03% or below -0.01% per payment.",
                   confidence_basis="Limited directional value of funding; fixed 0.40 weight.")


class _Tables(HTMLParser):
    """Small table reader: preserve blank cells and nested spans without extra deps."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.table, self.row, self.cell = [], None, None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table": self.table = []
        elif tag == "tr" and self.table is not None: self.row = []
        elif tag in ("td", "th") and self.row is not None: self.cell = []

    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None


def _earnings(exchange, symbol, now):
    source = "https://dps.psx.com.pk/company/" + symbol
    parser = _Tables()
    parser.feed(_text(source))
    for table in parser.tables:
        if len(table) < 2 or len(table[0]) < 3:
            continue
        years = table[0][1:]
        if not all(re.fullmatch(r"20\d{2}", year) for year in years):
            continue
        eps = next((row[1:] for row in table[1:] if row and row[0] == "EPS"), None)
        if eps is None:
            continue
        pairs = []
        for year, value in zip(years, eps):
            if value.strip() not in ("", "-", "--"):
                pairs.append((int(year), _number(value)))
        pairs.sort(reverse=True)
        if len(pairs) < 2:
            raise ValueError("Two annual EPS values are not available")
        (year, value), (prior_year, previous) = pairs[:2]
        if year not in (now.year, now.year - 1) or prior_year != year - 1:
            raise ValueError("Comparable recent annual EPS values are not available")
        # Symmetric denominator also handles losses/turnarounds without dividing by 0.
        change = (value - previous) / max(abs(value), abs(previous), .01)
        score = _clip(change / .5)
        return _signal(exchange, symbol, "earnings", score, .45, source,
                       f"PSX annual EPS: {value:.2f} for {year}, versus {previous:.2f} for {prior_year}. "
                       "The automatic assessment follows the change in earnings. These are historical annual figures, "
                       "not an earnings surprise or a new announcement. Publication time is not available in this table.",
                       now, now + pd.Timedelta(hours=24), now, data_as_of=f"Fiscal year {year}",
                       timestamp_basis="Current retrieval of the annual financial table, not publication time",
                       value=value, previous_value=previous,
                       rule="EPS change / max(abs(current EPS), abs(previous EPS), 0.01), divided by 0.5 and clipped to [-1, 1].",
                       confidence_basis="Annual historical data with unknown publication time; fixed 0.45 weight.")
    raise ValueError("The company page does not contain a readable annual EPS table")


def fetch_context(exchange, symbol, now=None):
    if exchange not in ("mt5", "binance", "psx") or not isinstance(symbol, str) or not re.fullmatch(r"[A-Za-z0-9_.#-]{1,80}", symbol):
        raise ValueError("Select a valid exchange and ticker first")
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    jobs, notes = [], []

    def macro(series, sign, confidence):
        jobs.append((series, lambda: _macro(exchange, symbol, series, sign, confidence, now)))

    if exchange == "psx":
        jobs.append(("PSX annual earnings", lambda: _earnings(exchange, symbol, now)))
        notes.append("Coverage: annual company earnings only. Pakistan policy, breaking news and dividends are not included.")
    elif exchange == "binance":
        jobs.append(("Binance funding", lambda: _funding(exchange, symbol.upper(), now)))
        macro("DTWEXBGS", -1, .40)
        notes.append("Coverage: funding crowding and broad dollar conditions. Token-specific news and supply events are not included.")
    else:
        ticker = symbol.upper()
        if re.match(r"^(XAUUSD|XAGUSD)(?:[A-Z0-9_.#-]*)$", ticker) or ticker in ("GOLD", "GOLDM"):
            macro("DFII10", -1, .65)
            macro("DTWEXBGS", -1, .60)
            notes.append("Coverage: US real yields and the broad dollar. Physical supply, geopolitics and breaking news are not included.")
        else:
            pair = re.match(r"^(EUR|GBP|AUD|NZD|USD|JPY|CHF|CAD)(EUR|GBP|AUD|NZD|USD|JPY|CHF|CAD)(?:[A-Z0-9_.#-]*)$", ticker)
            if pair and pair[1] != pair[2] and "USD" in pair.groups():
                sign = 1 if pair[1] == "USD" else -1
                macro("DGS2", sign, .40)
                macro("DTWEXBGS", sign, .40)
                notes.append("Coverage: the US dollar side only. The other currency's policy and economic news are not included.")
            else:
                notes.append("Automatic fundamental coverage is not available for this MT5 ticker. You can still generate a technical forecast.")
    signals, errors = [], []
    if jobs:
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = [(label, pool.submit(job)) for label, job in jobs]
            for label, future in pending:
                try:
                    signal = future.result()
                    # Preserve the exact broker/exchange ticker for downstream matching.
                    signal["symbol"] = symbol
                    signals.append(signal)
                except (requests.RequestException, ValueError, TypeError, KeyError, UnicodeError) as exc:
                    errors.append(f"{label}: source unavailable")
    status = "ready" if signals and not errors else "partial" if signals else "unavailable"
    return dict(status=status, exchange=exchange, symbol=symbol, fetched_at=now.isoformat(),
                context={"signals": signals}, warnings=notes + errors,
                explanation="Scores and confidence are automatic rule-based estimates, not provider forecasts or win probabilities.")
