import json
import os
import webbrowser
import numpy as np
import pandas as pd
import yfinance as yf
from model import Kronos, KronosTokenizer, KronosPredictor

SYMBOL = "XAUUSD=X"
INTERVAL = "15m"
HISTORY_DAYS = 60      # Yahoo Finance's hard maximum for 15-minute data
LOOKBACK = 480         # recent history fed to the model (model's hard limit, don't change)
PRED_LEN = 96          # 96 x 15min = next 24 hours
N_SAMPLES = 3          # number of forecast runs to average

print(f"Downloading {HISTORY_DAYS} days of {SYMBOL} {INTERVAL} data from Yahoo Finance...")
gold = yf.download(SYMBOL, period=f"{HISTORY_DAYS}d", interval=INTERVAL)
gold = gold.reset_index()
gold.columns = [c[0] if isinstance(c, tuple) else c for c in gold.columns]
gold = gold.rename(columns={
    "Datetime": "timestamps", "Date": "timestamps",
    "Open": "open", "High": "high", "Low": "low",
    "Close": "close", "Volume": "volume"
})
gold["amount"] = gold["close"] * gold["volume"]
gold["timestamps"] = pd.to_datetime(gold["timestamps"])
if gold["timestamps"].dt.tz is not None:
    gold["timestamps"] = gold["timestamps"].dt.tz_localize(None)
df = gold.dropna().reset_index(drop=True)
print(f"Downloaded {len(df)} candles total")

model_input = df.tail(LOOKBACK).reset_index(drop=True)
x_df = model_input[['open', 'high', 'low', 'close', 'volume', 'amount']]
x_timestamp = model_input['timestamps']

last_time = df['timestamps'].iloc[-1]
future_timestamps = pd.date_range(start=last_time + pd.Timedelta(minutes=15), periods=PRED_LEN, freq='15min')
y_timestamp = pd.Series(future_timestamps)

print("Loading forecasting model (downloads once, then cached)...")
tokenizer = KronosTokenizer.from_pretrained("NeoQuasar/Kronos-Tokenizer-base")
model = Kronos.from_pretrained("NeoQuasar/Kronos-small")
predictor = KronosPredictor(model, tokenizer, max_context=512, device="cpu")

print(f"Running {N_SAMPLES} forecast samples...")
all_runs = []
for i in range(N_SAMPLES):
    print(f"  Sample run {i+1} of {N_SAMPLES}...")
    run_df = predictor.predict(
        df=x_df, x_timestamp=x_timestamp, y_timestamp=y_timestamp,
        pred_len=PRED_LEN, T=1.0, top_p=0.9, sample_count=1
    )
    all_runs.append(run_df)

opens = np.stack([r['open'].values for r in all_runs])
highs = np.stack([r['high'].values for r in all_runs])
lows = np.stack([r['low'].values for r in all_runs])
closes = np.stack([r['close'].values for r in all_runs])

avg_open, avg_high, avg_low, avg_close = opens.mean(0), highs.mean(0), lows.mean(0), closes.mean(0)
min_close, max_close = closes.min(0), closes.max(0)

historical_data = []
for _, row in df.iterrows():
    t = pd.Timestamp(row['timestamps'])
    historical_data.append({
        "time": int(t.timestamp()),
        "open": round(float(row['open']), 2), "high": round(float(row['high']), 2),
        "low": round(float(row['low']), 2), "close": round(float(row['close']), 2)
    })

forecast_data, avg_line_data, upper_band_data, lower_band_data = [], [], [], []
for i, t in enumerate(future_timestamps):
    tsec = int(pd.Timestamp(t).timestamp())
    forecast_data.append({
        "time": tsec,
        "open": round(float(avg_open[i]), 2), "high": round(float(avg_high[i]), 2),
        "low": round(float(avg_low[i]), 2), "close": round(float(avg_close[i]), 2)
    })
    avg_line_data.append({"time": tsec, "value": round(float(avg_close[i]), 2)})
    upper_band_data.append({"time": tsec, "value": round(float(max_close[i]), 2)})
    lower_band_data.append({"time": tsec, "value": round(float(min_close[i]), 2)})

html_template = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>XAU/USD 15-min Chart</title>
<script src="https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
  body { margin:0; background:#131722; font-family: Arial, sans-serif; }
  #legend { color:#d1d4dc; text-align:center; padding:10px; font-size:14px; }
  #chart { width:100vw; height:85vh; position:relative; }
  #ohlc-box { position:absolute; left:12px; top:8px; z-index:2; font-size:14px;
              color:#d1d4dc; background:rgba(19,23,34,0.9); padding:8px 14px;
              border-radius:6px; pointer-events:none; line-height:1.5; }
</style></head>
<body>
<div id="legend">XAU/USD 15-min &mdash; Green/Red = history &nbsp;|&nbsp; Blue/Orange = averaged forecast (3 runs, next 24h) &nbsp;|&nbsp; Yellow band = forecast range &nbsp;|&nbsp; White dashed = average line</div>
<div id="chart"><div id="ohlc-box"></div></div>
<script>
const chart = LightweightCharts.createChart(document.getElementById('chart'), {
    width: window.innerWidth, height: window.innerHeight * 0.85,
    layout: { background: { color: '#131722' }, textColor: '#d1d4dc' },
    grid: { vertLines: { color: '#232632' }, horzLines: { color: '#232632' } },
    rightPriceScale: { borderColor: '#484c52' },
    timeScale: { borderColor: '#484c52', timeVisible: true, secondsVisible: false },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal }
});

const historicalData = __HISTORICAL_DATA__;
const forecastData = __FORECAST_DATA__;
const upperBandData = __UPPER_BAND__;
const lowerBandData = __LOWER_BAND__;
const avgLineData = __AVG_LINE__;

const upperBandSeries = chart.addAreaSeries({
    topColor: 'rgba(255, 214, 0, 0.28)', bottomColor: 'rgba(255, 214, 0, 0.28)',
    lineColor: 'rgba(255, 214, 0, 0.5)', lineWidth: 1,
});
upperBandSeries.setData(upperBandData);

const lowerMaskSeries = chart.addAreaSeries({
    topColor: '#131722', bottomColor: '#131722',
    lineColor: 'rgba(255, 214, 0, 0.5)', lineWidth: 1,
});
lowerMaskSeries.setData(lowerBandData);

const historicalSeries = chart.addCandlestickSeries({
    upColor: '#26a69a', downColor: '#ef5350', borderVisible: false,
    wickUpColor: '#26a69a', wickDownColor: '#ef5350'
});
historicalSeries.setData(historicalData);

const forecastSeries = chart.addCandlestickSeries({
    upColor: '#2962ff', downColor: '#ff9800', borderVisible: false,
    wickUpColor: '#2962ff', wickDownColor: '#ff9800'
});
forecastSeries.setData(forecastData);

const avgLineSeries = chart.addLineSeries({
    color: '#ffffff', lineWidth: 2, lineStyle: LightweightCharts.LineStyle.Dashed,
});
avgLineSeries.setData(avgLineData);

chart.timeScale().fitContent();
const ohlcBox = document.getElementById('ohlc-box');

function renderBox(time, bar, label, color) {
    const d = new Date(time * 1000);
    const tstr = d.toLocaleString();
    ohlcBox.innerHTML =
        '<div style="font-weight:bold;color:' + color + ';">' + label + ' &mdash; ' + tstr + '</div>' +
        '<div>Open: <b>' + bar.open + '</b> &nbsp; High: <b>' + bar.high + '</b></div>' +
        '<div>Low: <b>' + bar.low + '</b> &nbsp; Close: <b>' + bar.close + '</b></div>';
}

chart.subscribeCrosshairMove(param => {
    if (!param.time || !param.seriesData) return;
    const histBar = param.seriesData.get(historicalSeries);
    const foreBar = param.seriesData.get(forecastSeries);
    if (histBar) renderBox(param.time, histBar, 'Historical', '#26a69a');
    else if (foreBar) renderBox(param.time, foreBar, 'Forecast', '#2962ff');
});

if (historicalData.length > 0) {
    const last = historicalData[historicalData.length - 1];
    renderBox(last.time, last, 'Historical', '#26a69a');
}

window.addEventListener('resize', () => {
    chart.applyOptions({ width: window.innerWidth, height: window.innerHeight * 0.85 });
});
</script></body></html>"""

html_out = html_template
html_out = html_out.replace("__HISTORICAL_DATA__", json.dumps(historical_data))
html_out = html_out.replace("__FORECAST_DATA__", json.dumps(forecast_data))
html_out = html_out.replace("__UPPER_BAND__", json.dumps(upper_band_data))
html_out = html_out.replace("__LOWER_BAND__", json.dumps(lower_band_data))
html_out = html_out.replace("__AVG_LINE__", json.dumps(avg_line_data))

output_path = os.path.abspath("xauusd_chart.html")
with open(output_path, "w", encoding="utf-8") as f:
    f.write(html_out)

print(f"Chart saved to: {output_path}")
webbrowser.open("file://" + output_path)