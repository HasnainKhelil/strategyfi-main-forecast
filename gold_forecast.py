import json
import os
import time
import webbrowser
from datetime import datetime, timedelta
import numpy as np
import pandas as pd
import MetaTrader5 as mt5
from model import Kronos, KronosTokenizer, KronosPredictor

SYMBOL       = "XAUUSDm"
INTERVAL     = mt5.TIMEFRAME_M15
YEARS_BACK   = 2
BATCH_SIZE   = 1000       # MT5 max bars per copy_rates_from_pos call
MODEL_CTX    = 480        # bars fed into Kronos (model max context = 512)
PRED_LEN     = 96         # 96 x 15min = next 24 hours
CHART_BARS   = 200        # recent bars to plot on the chart
CSV_PATH     = f"{SYMBOL}_M15_2y.csv"

# ── 1. Connect to MetaTrader5 ──────────────────────────────────────────────
print("Connecting to MetaTrader5 terminal...")
if not mt5.initialize():
    raise RuntimeError(f"MT5 initialize() failed: {mt5.last_error()}")

info = mt5.symbol_info(SYMBOL)
if info is None:
    mt5.shutdown()
    raise RuntimeError(f"Symbol '{SYMBOL}' not found in MT5. "
                       "Make sure it's visible in Market Watch.")
print(f"Connected. Symbol: {SYMBOL}  Bid={info.bid:.3f}  Ask={info.ask:.3f}")

# ── 2. Pull 2 years of M15 history in 1000-bar batches ─────────────────────
# Gold trades ~24h x 5 days/week -> ~96 M15 candles/day -> ~365 trading days/yr
# 2 years ≈ 35,000+ candles, so we loop copy_rates_from_pos with increasing
# offsets until we've covered the target date range (or data runs out).
target_start = datetime.now() - timedelta(days=365 * YEARS_BACK)

print(f"Downloading M15 candles for {SYMBOL} back to ~{target_start.date()} "
      f"in batches of {BATCH_SIZE}...")

all_batches = []
pos = 0
batch_num = 0

while True:
    batch = mt5.copy_rates_from_pos(SYMBOL, INTERVAL, pos, BATCH_SIZE)
    if batch is None or len(batch) == 0:
        print("No more data returned — stopping (broker history limit reached).")
        break

    all_batches.append(batch)
    batch_num += 1

    oldest_time_in_batch = datetime.fromtimestamp(batch[0]["time"])
    print(f"  Batch {batch_num}: {len(batch)} bars, "
          f"oldest = {oldest_time_in_batch}")

    if oldest_time_in_batch <= target_start:
        print("Reached target 2-year lookback.")
        break

    if len(batch) < BATCH_SIZE:
        print("Batch came back short of full size — likely hit start of history.")
        break

    pos += BATCH_SIZE
    time.sleep(0.05)  # be polite to the terminal/broker feed

mt5.shutdown()

if not all_batches:
    raise RuntimeError("No candle data returned from MT5. "
                       "Make sure the symbol is in Market Watch and MT5 is logged in.")

# ── 3. Stitch batches together, dedupe, sort ────────────────────────────────
rates = np.concatenate(all_batches)
df = pd.DataFrame(rates)
df = df.drop_duplicates(subset="time").sort_values("time").reset_index(drop=True)

df["timestamps"] = pd.to_datetime(df["time"], unit="s")
df = df.rename(columns={"tick_volume": "volume"})
df["amount"] = df["close"] * df["volume"]
df = df[["timestamps", "open", "high", "low", "close", "volume", "amount"]].reset_index(drop=True)

# Trim to exactly the target window (batches may overshoot slightly)
df = df[df["timestamps"] >= target_start].reset_index(drop=True)

print(f"\nTotal candles collected: {len(df)}  |  "
      f"from {df['timestamps'].iloc[0]}  to  {df['timestamps'].iloc[-1]}")

# ── 4. Save full 2-year history to CSV permanently ──────────────────────────
df.to_csv(CSV_PATH, index=False)
print(f"Saved full 2-year M15 history to: {os.path.abspath(CSV_PATH)}")

# ── 5. Prepare inputs (most recent 480 bars for the forecast) ──────────────
model_df = df.tail(MODEL_CTX).reset_index(drop=True)

x_df        = model_df[["open", "high", "low", "close", "volume", "amount"]]
x_timestamp = model_df["timestamps"]
last_time   = model_df["timestamps"].iloc[-1]

future_timestamps = pd.date_range(
    start=last_time + pd.Timedelta(minutes=15),
    periods=PRED_LEN, freq="15min"
)
y_timestamp = pd.Series(future_timestamps)

# ── 6. Load forecasting model ───────────────────────────────────────────────
print("\nLoading forecasting model (downloads once, then cached)...")
tokenizer  = KronosTokenizer.from_pretrained("NeoQuasar/Kronos-Tokenizer-base")
model      = Kronos.from_pretrained("NeoQuasar/Kronos-small")
predictor  = KronosPredictor(model, tokenizer, max_context=512, device="cpu")

# ── 7. Generate forecast ────────────────────────────────────────────────────
print(f"Generating {PRED_LEN}-step forecast (next 24 hours)...")
pred_df = predictor.predict(
    df=x_df, x_timestamp=x_timestamp, y_timestamp=y_timestamp,
    pred_len=PRED_LEN, T=1.0, top_p=0.9, sample_count=1
)
print(f"Last historical close  : {model_df['close'].iloc[-1]:.3f}")
print(f"Forecast close in 24h  : {pred_df['close'].iloc[-1]:.3f}")

# ── 8. Build chart data ─────────────────────────────────────────────────────
hist_show = df.tail(CHART_BARS)

historical_data = []
for _, row in hist_show.iterrows():
    t = pd.Timestamp(row["timestamps"])
    historical_data.append({
        "time"  : int(t.timestamp()),
        "open"  : round(float(row["open"]),  3),
        "high"  : round(float(row["high"]),  3),
        "low"   : round(float(row["low"]),   3),
        "close" : round(float(row["close"]), 3)
    })

forecast_data = []
for idx, row in pred_df.iterrows():
    t = pd.Timestamp(idx)
    forecast_data.append({
        "time"  : int(t.timestamp()),
        "open"  : round(float(row["open"]),  3),
        "high"  : round(float(row["high"]),  3),
        "low"   : round(float(row["low"]),   3),
        "close" : round(float(row["close"]), 3)
    })

# ── 9. Build HTML chart (TradingView Lightweight Charts style) ──────────────
html_template = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<title>XAUUSDm M15 - StrategyFi 24h Forecast</title>
<script src="https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
  body { margin:0; background:#131722; font-family: Arial, sans-serif; }
  #legend { color:#d1d4dc; text-align:center; padding:10px; font-size:14px; }
  #chart  { width:100vw; height:88vh; position:relative; }
  #ohlc-box {
    position:absolute; left:12px; top:8px; z-index:2;
    font-size:14px; color:#d1d4dc;
    background:rgba(19,23,34,0.92); padding:9px 15px;
    border-radius:6px; pointer-events:none; line-height:1.7;
  }
</style></head>
<body>
<div id="legend">
  XAUUSDm M15 &mdash;
  <span style="color:#26a69a">&#9646;</span> Historical &nbsp;|&nbsp;
  <span style="color:#2962ff">&#9646;</span><span style="color:#ff9800">&#9646;</span> StrategyFi 24h Forecast &nbsp;|&nbsp;
  Scroll to zoom &middot; Drag to pan &middot; Hover for O/H/L/C
</div>
<div id="chart"><div id="ohlc-box">Loading...</div></div>

<script>
const chart = LightweightCharts.createChart(document.getElementById('chart'), {
    width : window.innerWidth,
    height: window.innerHeight * 0.88,
    layout: { background: { color: '#131722' }, textColor: '#d1d4dc' },
    grid  : { vertLines: { color: '#232632' }, horzLines: { color: '#232632' } },
    rightPriceScale: { borderColor: '#484c52' },
    timeScale: { borderColor: '#484c52', timeVisible: true, secondsVisible: false },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal }
});

const historicalData = __HISTORICAL_DATA__;
const forecastData   = __FORECAST_DATA__;

const historicalSeries = chart.addCandlestickSeries({
    upColor: '#26a69a', downColor: '#ef5350',
    borderVisible: false,
    wickUpColor: '#26a69a', wickDownColor: '#ef5350'
});
historicalSeries.setData(historicalData);

const forecastSeries = chart.addCandlestickSeries({
    upColor: '#2962ff', downColor: '#ff9800',
    borderVisible: false,
    wickUpColor: '#2962ff', wickDownColor: '#ff9800'
});
forecastSeries.setData(forecastData);

chart.addLineSeries({
    color: 'rgba(255,255,255,0.35)',
    lineWidth: 1,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    lastValueVisible: false, priceLineVisible: false
}).setData([
    { time: historicalData[historicalData.length-1].time, value: __LAST_CLOSE__ },
    { time: forecastData[forecastData.length-1].time,     value: __LAST_CLOSE__ }
]);

chart.timeScale().fitContent();

const ohlcBox = document.getElementById('ohlc-box');
function fmt(v) { return Number(v).toFixed(3); }

function renderBox(time, bar, label, color) {
    const d    = new Date(time * 1000);
    const tstr = d.toLocaleString();
    const chg  = bar.close - bar.open;
    const pct  = ((chg / bar.open) * 100).toFixed(2);
    const sign = chg >= 0 ? '+' : '';
    ohlcBox.innerHTML =
        '<div style="font-weight:bold;color:' + color + ';">' +
            label + ' &mdash; ' + tstr +
        '</div>' +
        '<div>O: <b>' + fmt(bar.open)  + '</b> &nbsp; ' +
             'H: <b>' + fmt(bar.high)  + '</b> &nbsp; ' +
             'L: <b>' + fmt(bar.low)   + '</b> &nbsp; ' +
             'C: <b>' + fmt(bar.close) + '</b></div>' +
        '<div style="color:' + (chg >= 0 ? '#26a69a' : '#ef5350') + ';">' +
            sign + fmt(chg) + ' (' + sign + pct + '%)' +
        '</div>';
}

chart.subscribeCrosshairMove(param => {
    if (!param.time || !param.seriesData) return;
    const histBar = param.seriesData.get(historicalSeries);
    const foreBar = param.seriesData.get(forecastSeries);
    if      (histBar) renderBox(param.time, histBar, 'Historical', '#26a69a');
    else if (foreBar) renderBox(param.time, foreBar, 'StrategyFi Forecast', '#2962ff');
});

if (historicalData.length > 0) {
    const last = historicalData[historicalData.length - 1];
    renderBox(last.time, last, 'Historical', '#26a69a');
}

window.addEventListener('resize', () => {
    chart.applyOptions({
        width : window.innerWidth,
        height: window.innerHeight * 0.88
    });
});
</script></body></html>"""

last_close = round(float(model_df["close"].iloc[-1]), 3)

html_out = html_template
html_out = html_out.replace("__HISTORICAL_DATA__", json.dumps(historical_data))
html_out = html_out.replace("__FORECAST_DATA__",   json.dumps(forecast_data))
html_out = html_out.replace("__LAST_CLOSE__",      str(last_close))

output_path = os.path.abspath("gold_chart.html")
with open(output_path, "w", encoding="utf-8") as f:
    f.write(html_out)

print(f"\nChart saved to: {output_path}")
webbrowser.open("file://" + output_path)