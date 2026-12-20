import math
import os
import threading
import time
import numpy as np
import pandas as pd
import requests
import json
from flask import Flask, jsonify, request, Response
from mobile_predictor import MobilePredictor
from master_inference import run_master, load_context, validate_history
from fundamental_fetch import fetch_context

try:
    import MetaTrader5 as mt5
    MT5_OK = bool(mt5.initialize())
except Exception:
    mt5, MT5_OK = None, False

FAPI = "https://fapi.binance.com/fapi/v1/"
COLS = ["open", "high", "low", "close", "volume", "amount"]
FOMC = ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
        "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"]
SECS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400,
        "6h": 21600, "1d": 86400, "1w": 604800, "1M": 2592000}
MAX_CANDLES = 2000   # most recent candles kept per ticker/timeframe (only limits 1m and 5m)
ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(os.environ["FORECAST_FILES"], "data_cache")
os.makedirs(CACHE, exist_ok=True)
DEF = {"1m": 60, "5m": 72, "15m": 96, "1h": 24, "4h": 30,
       "6h": 28, "1d": 30, "1w": 12, "1M": 6}
MT5_TF = {}
if MT5_OK:
    MT5_TF = {"1m": mt5.TIMEFRAME_M1, "5m": mt5.TIMEFRAME_M5, "15m": mt5.TIMEFRAME_M15,
              "1h": mt5.TIMEFRAME_H1, "4h": mt5.TIMEFRAME_H4, "6h": mt5.TIMEFRAME_H6,
              "1d": mt5.TIMEFRAME_D1, "1w": mt5.TIMEFRAME_W1, "1M": mt5.TIMEFRAME_MN1}

mlock, xlock = threading.Lock(), threading.Lock()
predictor = None


def get_predictor():
    global predictor
    if predictor is None:
        from mobile_predictor import MobilePredictor
        predictor = MobilePredictor()
    return predictor




app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 128 * 1024


def ep(ts):
    return ((pd.Series(list(ts)) - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype(int).tolist()


def binance_all(sym, tf, since):
    now_ms = int(time.time() * 1000)
    start = int(since * 1000) if since else max(0, now_ms - MAX_CANDLES * SECS[tf] * 1000)
    rows, n, retries = [], 0, 0
    while True:
        r = requests.get(FAPI + "klines", params=dict(symbol=sym, interval=tf, startTime=start, limit=1500), timeout=20)
        if r.status_code in (418, 429):
            retries += 1
            if retries > 3:
                raise ValueError("Binance rate limit reached; try again later")
            time.sleep(2 * retries)
            continue
        retries = 0
        r.raise_for_status()
        b = r.json()
        if not b:
            break
        rows += b
        start = b[-1][0] + 1
        n += 1
        if n % 20 == 0:
            print("  %s %s: %d candles downloaded so far..." % (sym, tf, len(rows)))
        if len(b) < 1500:
            break
        time.sleep(0.3)
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows).iloc[:, :6]
    d.columns = ["t"] + COLS[:5]
    d["timestamps"] = pd.to_datetime(d["t"], unit="ms")
    d[COLS[:5]] = d[COLS[:5]].astype(float)
    return d


def mt5_all(sym, tf, since):
    mt5.symbol_select(sym, True)
    parts, pos = [], 0
    while True:
        r = mt5.copy_rates_from_pos(sym, MT5_TF[tf], pos, 10000)
        if r is None or len(r) == 0:
            break
        parts.append(r)
        pos += len(r)
        if len(r) < 10000 or pos >= MAX_CANDLES or (since and r[0]["time"] <= since):
            break
    if not parts:
        return pd.DataFrame()
    d = pd.DataFrame(np.concatenate(parts)).rename(columns={"tick_volume": "volume"})
    d["timestamps"] = pd.to_datetime(d["time"], unit="s")
    return d


PSX = "https://dps.psx.com.pk/"
UA = {"User-Agent": "Mozilla/5.0", "Referer": PSX}


import socket
from requests.adapters import HTTPAdapter

PSX_HOST = "dps.psx.com.pk"
PSX_SEEDS = [os.environ["PSX_NODE"]] if os.environ.get("PSX_NODE") else ["52.128.23.16"]
psx_pinned = [None]


class _Pin(HTTPAdapter):
    def init_poolmanager(self, *a, **kw):
        kw["server_hostname"] = PSX_HOST
        kw["assert_hostname"] = PSX_HOST
        super().init_poolmanager(*a, **kw)


def psx_json(path):
    # some PSX nodes answer 404 on every data route, so try each node directly (TLS still checked against the real hostname)
    cands = ([psx_pinned[0]] if psx_pinned[0] else []) + PSX_SEEDS
    try:
        cands += [a[4][0] for a in socket.getaddrinfo(PSX_HOST, 443, socket.AF_INET)]
    except Exception:
        pass
    seen, last = set(), "no node answered"
    for ip in cands:
        if ip in seen:
            continue
        seen.add(ip)
        try:
            s = requests.Session()
            s.mount("https://", _Pin())
            r = s.get("https://%s/%s" % (ip, path), headers=dict(UA, Host=PSX_HOST, Connection="close"), timeout=20)
            if r.ok:
                psx_pinned[0] = ip
                return r.json()
            last = "node %s -> HTTP %d" % (ip, r.status_code)
        except Exception as e:
            last = "node %s -> %s" % (ip, str(e)[:120])
        print("  PSX " + last)
        if psx_pinned[0] == ip:
            psx_pinned[0] = None
    raise ValueError("PSX portal did not answer correctly (%s). Wait a few minutes and try again." % last)


def _psx_json_old(path, tries=8):
    last = "no response"
    for i in range(tries):
        try:
            r = requests.get(PSX + path, headers=dict(UA, Connection="close"), timeout=20)
            if r.ok:
                return r.json()
            last = "HTTP %d" % r.status_code
        except Exception as e:
            last = str(e)
        print("  PSX retry %d/%d (%s)" % (i + 1, tries, last))
        time.sleep(2 * (i + 1))
    raise ValueError("PSX portal did not answer correctly (%s). Wait a minute and try again." % last)


def psx_df(sym, tf):
    try:
        rows = (psx_json("timeseries/eod/" + sym) or {}).get("data") or []
    except ValueError:
        rows = []
    backup = not rows
    if backup:
        from psx_backup import daily
        candles = daily(sym, 3000)
        rows = [(int(r.timestamps.timestamp()), r.close, r.volume, r.open)
                for r in candles.itertuples()]
    if not rows:
        raise ValueError("No PSX data for " + sym)
    d = pd.DataFrame([x[:4] for x in rows], columns=["t", "close", "volume", "open"])
    d[["close", "volume", "open"]] = d[["close", "volume", "open"]].apply(pd.to_numeric, errors="coerce")
    d = d.dropna(subset=["close", "open"]).fillna(0)
    d["timestamps"] = pd.to_datetime(d["t"], unit="s", utc=True).dt.tz_convert("Asia/Karachi").dt.tz_localize(None).dt.normalize()
    d["high"], d["low"] = d[["open", "close"]].max(axis=1), d[["open", "close"]].min(axis=1)
    d["amount"] = d["close"] * d["volume"]
    d = d.drop_duplicates("timestamps", keep="last").sort_values("timestamps").set_index("timestamps")
    if tf != "1d":
        d = d.resample("W-MON" if tf == "1w" else "MS", closed="left", label="left").agg(
            dict(open="first", high="max", low="min", close="last", volume="sum", amount="sum")).dropna(subset=["open"])
    result = d.reset_index()[["timestamps"] + COLS]
    result.attrs["psx_backup"] = backup
    return result


def get_df(ex, sym, tf):
    if ex == "psx":
        return psx_df(sym, tf)
    # Keep provider values out of filesystem paths.
    import hashlib
    cache_key = hashlib.sha256(json.dumps([ex, sym, tf]).encode()).hexdigest()
    fn = os.path.join(CACHE, cache_key + ".csv")
    old = pd.read_csv(fn, parse_dates=["timestamps"]) if os.path.exists(fn) else None
    since = None
    if old is not None and len(old):
        since = int((old.timestamps.iloc[-1] - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1))
    if ex == "mt5":
        with xlock:
            d = mt5_all(sym, tf, since)
    else:
        d = binance_all(sym, tf, since)
    if len(d):
        d["amount"] = d["close"] * d["volume"]
        d = d[["timestamps"] + COLS]
        d = pd.concat([old, d]) if old is not None else d
    else:
        d = old
    if d is None or len(d) == 0:
        raise ValueError("No data returned for " + sym)
    d = d.drop_duplicates("timestamps", keep="last").sort_values("timestamps").reset_index(drop=True)
    d = d.tail(MAX_CANDLES).reset_index(drop=True)
    d.to_csv(fn, index=False)
    return d


def indicators(d):
    d = d.copy()
    d["sma20"], d["sma50"] = d.close.rolling(20).mean(), d.close.rolling(50).mean()
    dl = d.close.diff()
    ag, al = dl.clip(lower=0).rolling(14).mean(), (-dl.clip(upper=0)).rolling(14).mean()
    d["rsi"] = (100 - 100 / (1 + ag / al.replace(0, np.nan))).mask((al == 0) & (ag > 0), 100).mask((ag == 0) & (al == 0), 50)
    d["macd"] = d.close.ewm(span=12, adjust=False).mean() - d.close.ewm(span=26, adjust=False).mean()
    d["sig"] = d.macd.ewm(span=9, adjust=False).mean()
    d["mh"] = d.macd - d.sig
    return d


def sr_zones(d, w=10, tol=0.005, band=0.12):
    h, l = d.high.values, d.low.values
    hi = [h[i] for i in range(w, len(d) - w) if h[i] == h[i - w:i + w + 1].max()]
    lo = [l[i] for i in range(w, len(d) - w) if l[i] == l[i - w:i + w + 1].min()]

    def cluster(levels):
        cl = []
        for v in sorted(levels):
            for c in cl:
                if abs(v - c[0]) / c[0] < tol:
                    c[1] += 1
                    c[0] += (v - c[0]) / c[1]
                    break
            else:
                cl.append([v, 1])
        return cl
    cl = cluster(hi + lo)
    px = float(d.close.iloc[-1])
    near = [c for c in cl if abs(c[0] - px) / px <= band]

    def pick(xs):
        return [float(c[0]) for c in sorted(xs, key=lambda c: -c[1])[:3]]
    return pick([c for c in near if c[0] > px]), pick([c for c in near if c[0] < px])


def jget(url, **p):
    try:
        r = requests.get(url, params=p, headers=UA, timeout=10)
        return r.json() if r.ok else None
    except Exception:
        return None


def fundamentals(ex, sym, tf, full, d):
    out = []

    def add(label, text, tone="neu"):
        out.append(dict(label=label, text=text, tone=tone))
    px, ts = float(full.close.iloc[-1]), full.timestamps.iloc[-1]
    parts = []
    for k, v in (("7d", 7), ("30d", 30), ("90d", 90), ("1y", 365)):
        s = full[full.timestamps <= ts - pd.Timedelta(days=v)]
        if not s.empty:
            parts.append((k, (px / float(s.close.iloc[-1]) - 1) * 100))
    if parts:
        add("Momentum", "  ".join("%s %+.1f%%" % p for p in parts),
            "pos" if parts[min(1, len(parts) - 1)][1] > 0 else "neg")
    yr = full[full.timestamps > ts - pd.Timedelta(days=365)]
    if len(yr) > 20 and yr.high.max() > yr.low.min():
        hi, lo = float(yr.high.max()), float(yr.low.min())
        pos = (px - lo) / (hi - lo) * 100
        add("52-week range", "%.0f%% of the way from low to high; %.0f%% below the high" % (pos, (1 - px / hi) * 100),
            "pos" if pos > 60 else "neg" if pos < 30 else "neu")
    if pd.notna(d.sma50.iloc[-1]) and pd.notna(d.rsi.iloc[-1]):
        s20, s50, rs = float(d.sma20.iloc[-1]), float(d.sma50.iloc[-1]), float(d.rsi.iloc[-1])
        up, dn = px > s20 > s50, px < s20 < s50
        add("Trend", "%s; RSI %.0f%s" % ("Uptrend (price > SMA20 > SMA50)" if up else
                                         "Downtrend (price < SMA20 < SMA50)" if dn else "No clear trend (mixed averages)",
                                         rs, " - overbought" if rs > 70 else " - oversold" if rs < 30 else ""),
            "pos" if up else "neg" if dn else "neu")
    rg = float(((d.high - d.low) / d.close).tail(14).mean() * 100)
    vr = float(d.volume.tail(5).mean() / max(d.volume.tail(50).mean(), 1e-9))
    add("Activity", "Average candle range %.2f%% (14 bars); volume %.1fx its 50-bar average" % (rg, vr))
    if ex == "binance":
        F = "https://fapi.binance.com/"
        pi, tk = jget(F + "fapi/v1/premiumIndex", symbol=sym), jget(F + "fapi/v1/ticker/24hr", symbol=sym)
        pc = float(tk["priceChangePercent"]) if tk else 0.0
        if pi:
            fr = float(pi["lastFundingRate"]) * 100
            add("Funding", "%+.4f%% per 8h (about %+.0f%% a year). %s" % (fr, fr * 3 * 365,
                "Longs paying heavily - crowded long" if fr > 0.03 else
                "Shorts paying - crowded short" if fr < -0.01 else "Balanced positioning"),
                "neg" if fr > 0.03 else "pos" if fr < -0.01 else "neu")
            add("Perp basis", "Mark vs index %+.3f%%" % ((float(pi["markPrice"]) / float(pi["indexPrice"]) - 1) * 100))
        oi = jget(F + "futures/data/openInterestHist", symbol=sym, period="1h", limit=24)
        if oi and len(oi) > 1:
            a, b = float(oi[0]["sumOpenInterestValue"]), float(oi[-1]["sumOpenInterestValue"])
            ch = (b / a - 1) * 100 if a else 0
            msg = ("Rising price + rising OI: new longs entering" if pc > 0 else "Falling price + rising OI: new shorts entering") \
                if ch > 3 else ("Positions closing - the move may be fading" if ch < -3 else "Little change in positioning")
            add("Open interest", "%s, %+.1f%% over 24h. %s" % ("$%.1fM" % (b / 1e6) if b >= 1e6 else "$%.0fK" % (b / 1e3), ch, msg),
                ("pos" if pc > 0 else "neg") if abs(ch) > 3 and ch > 0 else "neu")
        ls = jget(F + "futures/data/globalLongShortAccountRatio", symbol=sym, period="1h", limit=1)
        if ls:
            r = float(ls[0]["longShortRatio"])
            add("Long/short accounts", "%.2f - %s" % (r, "crowded long (squeeze risk)" if r > 1.5 else
                                                      "crowded short (squeeze risk)" if r < 0.8 else "balanced"),
                "neg" if r > 1.5 else "pos" if r < 0.8 else "neu")
        if tk:
            add("24h", "Price %+.1f%%, traded volume $%.0fM" % (pc, float(tk["quoteVolume"]) / 1e6))
    if ex == "mt5":
        with xlock:
            si = mt5.symbol_info(sym)
        if si:
            add("Costs & carry", "Spread %d points; overnight swap long %.2f / short %.2f (positive = you earn it)" %
                (si.spread, si.swap_long, si.swap_short))
    if ex == "psx":
        add("Note", "Company financials and dividends are not included - this is a price-based read only.")
    else:
        nxt = [pd.Timestamp(x) for x in FOMC if pd.Timestamp(x) >= pd.Timestamp.now().normalize()]
        if nxt:
            dd = (nxt[0] - pd.Timestamp.now().normalize()).days
            add("Macro calendar", "Next FOMC rate decision in %d days (%s)" % (dd, nxt[0].strftime("%d %b")),
                "neg" if dd <= 7 else "neu")
    sc = sum(1 if o["tone"] == "pos" else -1 if o["tone"] == "neg" else 0 for o in out)
    return dict(head="Leans bullish" if sc >= 2 else "Leans bearish" if sc <= -2 else "Mixed / neutral", items=out)


@app.route("/api/tickers")
def tickers():
    try:
        if request.args.get("exchange") == "mt5":
            if not MT5_OK:
                return jsonify(error="MT5 not connected - open MT5, log in, then restart this app", symbols=[])
            with xlock:
                return jsonify(symbols=sorted(s.name for s in mt5.symbols_get()))
        if request.args.get("exchange") == "psx":
            try:
                j = psx_json("symbols")
            except ValueError:
                from psx_backup import saved_companies
                return jsonify(symbols=sorted(r['symbol'] for r in saved_companies()),
                               warning="Using saved PSX tickers. Listings may have changed.")
            j = j.get("data", []) if isinstance(j, dict) else j
            return jsonify(symbols=sorted(s["symbol"] for s in j if not s.get("isDebt")))
        info = requests.get(FAPI + "exchangeInfo", timeout=20).json()
        return jsonify(symbols=sorted(s["symbol"] for s in info["symbols"]
                                      if "PERPETUAL" in s["contractType"] and s["status"] == "TRADING"))
    except Exception as e:
        return jsonify(error="Ticker service unavailable. Retry later.", symbols=[])


@app.route("/api/fundamental-context")
def automatic_fundamental_context():
    try:
        result = fetch_context(request.args.get("exchange"), request.args.get("symbol", "").strip())
        response = jsonify(result)
        response.headers["Cache-Control"] = "no-store"
        return response
    except ValueError as exc:
        return jsonify(error="Check the selected market and symbol."), 400


@app.route("/api/forecast", methods=["GET", "POST"])
def forecast():
    try:
        args = request.get_json() if request.method == "POST" else request.args
        if not isinstance(args, dict) and request.method == "POST":
            raise ValueError("Request must contain a JSON object")
        ex, sym, tf = args.get("exchange"), args.get("symbol"), args.get("tf")
        if ex not in ("binance", "mt5", "psx"):
            raise ValueError("Choose Binance, MT5 or PSX")
        if not isinstance(sym, str) or not sym.strip() or len(sym) > 80 or any(c in sym for c in '/\\\x00'):
            raise ValueError("Choose a valid ticker")
        sym = sym.strip()
        n = int(args.get("horizon", 24))
        candidates = int(args.get("candidates", 3))
        if not 1 <= n <= 120 or not 1 <= candidates <= 5:
            raise ValueError("Use 1–120 forecast candles and 1–5 candidate paths")
        context = args.get("context") if "context" in args else {"signals": []}
        if not isinstance(context, dict) or not isinstance(context.get("signals", []), list):
            raise ValueError("Fundamental context must contain a signals list")
        if tf not in DEF:
            raise ValueError("Unsupported candle size")
        if ex == "mt5" and not MT5_OK:
            raise ValueError("MT5 is not connected")
        if ex == "psx" and tf not in ("1d", "1w", "1M"):
            raise ValueError("PSX data only supports 1d, 1w and 1M candles")
        df = get_df(ex, sym, tf)
        backup = df.attrs.get("psx_backup", False)
        # Exclude the live, incomplete candle. All providers use bar-open timestamps.
        now = pd.Timestamp.now(tz="UTC").tz_localize(None)
        ends = df.timestamps + (pd.DateOffset(months=1) if tf == "1M" else pd.Timedelta(seconds=SECS[tf]))
        df = df.loc[ends <= now].reset_index(drop=True)
        df = validate_history(df)
        if len(df) < 60:
            raise ValueError("Only %d candles exist for %s %s - not enough history to forecast" % (len(df), sym, tf))
        warn = ("Limited history (%d candles) - treat this forecast with extra caution" % len(df)) if len(df) < 300 else ""
        age = (now - df.timestamps.iloc[-1]).total_seconds()
        if age > SECS[tf] * 3:
            warn += " History may be stale or the market is closed; projection starts after the last observed candle."
        if ex in ("mt5", "psx"):
            warn += " Future timestamps are approximate; exchange holidays and broker sessions are not modeled."
        total = len(df)
        full = df
        if ex == "psx":
            warn = ("PSX candle ranges are estimated from open and close. " + warn).strip()
        if backup:
            warn = "SCS Trade daily prices used because PSX history was unavailable. " + warn
        df = indicators(df.tail(5000).reset_index(drop=True))
        ctx = df.tail(480).reset_index(drop=True)
        last = ctx.timestamps.iloc[-1]
        if ex == "psx" and tf == "1d":
            fut = pd.bdate_range(last + pd.Timedelta(days=1), periods=n)
        elif tf == "1M":
            fut = pd.date_range(last + pd.DateOffset(months=1), periods=n, freq="MS")
        else:
            st = pd.Timedelta(seconds=SECS[tf])
            fut = pd.date_range(last + st, periods=n, freq=st)
        with mlock:
            p, baseline, scenario, analysis = run_master(get_predictor(), df, fut, context, ex, sym, candidates)
        px = float(ctx.close.iloc[-1])
        P = int(max(2, min(8, 4 - math.floor(math.log10(abs(px) or 1)))))
        h = df.tail(600)
        t, ft = ep(h.timestamps), ep(p.index)

        def cs(d, tt):
            return [dict(time=a, open=round(float(o), P), high=round(float(hh), P), low=round(float(l), P),
                         close=round(float(c), P), volume=float(v)) for a, o, hh, l, c, v in zip(tt, d.open, d.high, d.low, d.close, d.volume)]

        def ln(col, r=P):
            return [dict(time=a, value=round(float(v), r)) for a, v in zip(t, h[col]) if pd.notna(v)]
        res, sup = sr_zones(df.tail(3000))
        marks = []
        tt = np.array(t)
        for d0 in ([] if ex == "psx" else FOMC):
            e = int(pd.Timestamp(d0).timestamp())
            if tt[0] <= e <= ft[-1]:
                m = int(tt[max(0, np.searchsorted(tt, e, side="right") - 1)])
                marks.append(dict(time=m, position="aboveBar", color="#f5c518", shape="arrowDown", text="FOMC"))
        fund = fundamentals(ex, sym, tf, full, df)
        mh = [dict(time=a, value=round(float(v), 8), color="#26a69a" if v >= 0 else "#ef5350")
              for a, v in zip(t, h.mh) if pd.notna(v)]
        return jsonify(hist=cs(h, t), historical_high_low="estimated from open and close" if ex=="psx" else "provider", fc=cs(p, ft), sma20=ln("sma20"), sma50=ln("sma50"), rsi=ln("rsi", 2),
                       macd=ln("macd", 8), sig=ln("sig", 8), mh=mh, res=[round(x, P) for x in res],
                       sup=[round(x, P) for x in sup], fomc=marks, fund=fund, prec=P, warn=warn.strip(), total=total,
                       baseline=cs(baseline, ft), scenario=cs(scenario, ft) if scenario is not None else [],
                       analysis=analysis, exchange=ex, symbol=sym, timeframe=tf,
                       as_of=pd.Timestamp.now(tz="UTC").isoformat(), last_observation=last.isoformat())
    except (ValueError, TypeError, KeyError) as e:
        return jsonify(error="Check forecast settings and available market history."), 400
    except Exception as e:
        return jsonify(error="Forecast unavailable. Check the model and market service."), 500





@app.route("/")
def home():
    import json
    with open(os.path.join(ROOT, "templates", "master.html"), encoding="utf-8") as handle:
        return Response(handle.read().replace("__DEF__", json.dumps(DEF)), mimetype="text/html")


if __name__ == "__main__":
    import webbrowser
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
    print("\nOpening http://127.0.0.1:5000 in your browser...")
    app.run(host="127.0.0.1", port=5000, threaded=True)
