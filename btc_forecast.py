import json
import os
import webbrowser
import numpy as np
import pandas as pd
import requests
from model import Kronos, KronosTokenizer, KronosPredictor

SYMBOL = "BTCUSDT"
INTERVAL = "5m"
HISTORY_DAYS = 7       # 7 days of 5-min candles — plenty of context, fast to download
LOOKBACK = 480         # bars fed into the model (hard limit: 512)
PRED_LEN = 12          # 12 x 5min = next 1 hour
CHART_BARS = 500       # recent bars shown on the dashboard (~41 hours of 5-min)

# Confirmed 2026 FOMC decision dates
FOMC_DATES_2026 = [
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"
]

def get_binance_klines(symbol, interval, days_back):
    import time
    url = "https://api.binance.com/api/v3/klines"
    end_time = int(pd.Timestamp.utcnow().timestamp() * 1000)
    start_time = int((pd.Timestamp.utcnow() - pd.Timedelta(days=days_back)).timestamp() * 1000)
    all_rows = []
    current_end = end_time
    batch_num = 0
    while current_end > start_time:
        params = {"symbol": symbol, "interval": interval, "endTime": current_end, "limit": 1000}
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        all_rows = batch + all_rows
        current_end = batch[0][0] - 1
        batch_num += 1
        if batch_num % 5 == 0:
            print(f"  Fetched batch {batch_num} (back to {pd.to_datetime(batch[0][0], unit='ms')})")
        time.sleep(0.2)
        if batch[0][0] <= start_time:
            break
    df = pd.DataFrame(all_rows, columns=[
        "open_time", "open", "high", "low", "close", "volume",
        "close_time", "quote_asset_volume", "num_trades",
        "taker_buy_base", "taker_buy_quote", "ignore"
    ])
    df["timestamps"] = pd.to_datetime(df["open_time"], unit="ms")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)
    df["amount"] = df["close"] * df["volume"]
    df = df.drop_duplicates(subset="timestamps").sort_values("timestamps").reset_index(drop=True)
    return df[["timestamps", "open", "high", "low", "close", "volume", "amount"]]

def get_order_book(symbol, limit=15):
    url = "https://api.binance.com/api/v3/depth"
    resp = requests.get(url, params={"symbol": symbol, "limit": limit}, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    bids = [(float(p), float(q)) for p, q in data["bids"]]
    asks = [(float(p), float(q)) for p, q in data["asks"]]
    return bids, asks

def compute_indicators(df):
    df = df.copy()
    df["sma20"] = df["close"].rolling(20).mean()
    df["sma50"] = df["close"].rolling(50).mean()
    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean().replace(0, np.nan)
    rs = avg_gain / avg_loss
    df["rsi"] = 100 - (100 / (1 + rs))
    ema12 = df["close"].ewm(span=12, adjust=False).mean()
    ema26 = df["close"].ewm(span=26, adjust=False).mean()
    df["macd"] = ema12 - ema26
    df["macd_signal"] = df["macd"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df["macd"] - df["macd_signal"]
    return df

def find_sr_zones(df, window=10, tolerance_pct=0.003, top_n=4):
    h, l = df["high"].values, df["low"].values
    highs, lows = [], []
    for i in range(window, len(df) - window):
        if h[i] == h[i - window:i + window + 1].max():
            highs.append(h[i])
        if l[i] == l[i - window:i + window + 1].min():
            lows.append(l[i])
    def cluster(levels):
        levels = sorted(levels)
        clusters = []
        for lvl in levels:
            placed = False
            for c in clusters:
                if abs(lvl - c["level"]) / c["level"] < tolerance_pct:
                    c["count"] += 1
                    c["level"] = (c["level"] * (c["count"] - 1) + lvl) / c["count"]
                    placed = True
                    break
            if not placed:
                clusters.append({"level": lvl, "count": 1})
        clusters.sort(key=lambda c: -c["count"])
        return [round(c["level"], 2) for c in clusters[:top_n]]
    return cluster(highs), cluster(lows)

print(f"Downloading {HISTORY_DAYS} days of {SYMBOL} {INTERVAL} data from Binance...")
df = get_binance_klines(SYMBOL, INTERVAL, HISTORY_DAYS)
print(f"Downloaded {len(df)} candles total")

df = compute_indicators(df)
resistance_zones, support_zones = find_sr_zones(df.tail(CHART_BARS))
print(f"Resistance zones: {resistance_zones}")
print(f"Support zones: {support_zones}")

print("Fetching live order book snapshot from Binance...")
bids, asks = get_order_book(SYMBOL)

model_input = df.tail(LOOKBACK).reset_index(drop=True)
x_df = model_input[['open', 'high', 'low', 'close', 'volume', 'amount']]
x_timestamp = model_input['timestamps']
last_time = df['timestamps'].iloc[-1]
future_timestamps = pd.date_range(start=last_time + pd.Timedelta(minutes=5), periods=PRED_LEN, freq='5min')
y_timestamp = pd.Series(future_timestamps)

print("Loading forecasting model (downloads once, then cached)...")
tokenizer = KronosTokenizer.from_pretrained("NeoQuasar/Kronos-Tokenizer-base")
model = Kronos.from_pretrained("NeoQuasar/Kronos-small")
predictor = KronosPredictor(model, tokenizer, max_context=512, device="cpu")

print(f"Generating {PRED_LEN}-step forecast (next 1 hour)...")
pred_df = predictor.predict(
    df=x_df, x_timestamp=x_timestamp, y_timestamp=y_timestamp,
    pred_len=PRED_LEN, T=1.0, top_p=0.9, sample_count=1
)
print(f"Last historical close : {model_input['close'].iloc[-1]:.2f}")
print(f"Forecast close in 1h  : {pred_df['close'].iloc[-1]:.2f}")

hist_show = df.tail(CHART_BARS)

historical_data, sma20_data, sma50_data, rsi_data = [], [], [], []
macd_data, signal_data, hist_data = [], [], []
for _, row in hist_show.iterrows():
    t = int(pd.Timestamp(row['timestamps']).timestamp())
    historical_data.append({"time": t, "open": round(row['open'], 2), "high": round(row['high'], 2),
                             "low": round(row['low'], 2), "close": round(row['close'], 2)})
    if pd.notna(row['sma20']):
        sma20_data.append({"time": t, "value": round(row['sma20'], 2)})
    if pd.notna(row['sma50']):
        sma50_data.append({"time": t, "value": round(row['sma50'], 2)})
    if pd.notna(row['rsi']):
        rsi_data.append({"time": t, "value": round(row['rsi'], 2)})
    if pd.notna(row['macd']):
        macd_data.append({"time": t, "value": round(row['macd'], 4)})
        signal_data.append({"time": t, "value": round(row['macd_signal'], 4)})
        hist_data.append({"time": t, "value": round(row['macd_hist'], 4),
                           "color": "#26a69a" if row['macd_hist'] >= 0 else "#ef5350"})

forecast_data = []
for idx, row in pred_df.iterrows():
    t = int(pd.Timestamp(idx).timestamp())
    forecast_data.append({"time": t, "open": round(float(row['open']), 2), "high": round(float(row['high']), 2),
                           "low": round(float(row['low']), 2), "close": round(float(row['close']), 2)})

fomc_markers = []
chart_start = hist_show['timestamps'].iloc[0]
chart_end = future_timestamps[-1]
for d in FOMC_DATES_2026:
    dt = pd.Timestamp(d)
    if chart_start <= dt <= chart_end:
        fomc_markers.append({"time": int(dt.timestamp()), "position": "aboveBar",
                              "color": "#f5c518", "shape": "arrowDown", "text": "FOMC"})

bid_rows = "".join(
    f'<div class="ob-row"><div class="ob-bar ob-bid" style="width:{min(100, q / max(b[1] for b in bids) * 100):.0f}%"></div>'
    f'<span class="ob-price">{p:,.2f}</span><span class="ob-qty">{q:.3f}</span></div>'
    for p, q in bids[:12]
)
ask_rows = "".join(
    f'<div class="ob-row"><div class="ob-bar ob-ask" style="width:{min(100, q / max(a[1] for a in asks) * 100):.0f}%"></div>'
    f'<span class="ob-price">{p:,.2f}</span><span class="ob-qty">{q:.3f}</span></div>'
    for p, q in list(reversed(asks[:12]))
)

html_template = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>BTC/USDT 5-min - Forecast Dashboard</title>
<script src="https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js"></script>
<style>
  body { margin:0; background:#0e1117; font-family: Arial, sans-serif; color:#d1d4dc; }
  #legend { text-align:center; padding:8px; font-size:13px; }
  .layout { display:flex; }
  .charts-col { flex:3; }
  #main { width:100%; height:440px; position:relative; }
  #rsi { width:100%; height:130px; }
  #macd { width:100%; height:150px; }
  #ohlc-box { position:absolute; left:10px; top:6px; z-index:2; font-size:13px;
              background:rgba(19,23,34,0.9); padding:7px 12px; border-radius:6px; line-height:1.5; pointer-events:none;}
  .ob-panel { flex:1; max-width:280px; padding:10px; font-size:12px; }
  .ob-title { text-align:center; font-weight:bold; margin-bottom:6px; }
  .ob-row { display:flex; align-items:center; height:18px; position:relative; margin:1px 0; }
  .ob-bar { position:absolute; right:0; top:0; height:100%; opacity:0.25; }
  .ob-bid { background:#26a69a; right:auto; left:0; }
  .ob-ask { background:#ef5350; }
  .ob-price { width:90px; text-align:right; padding-right:8px; z-index:1; }
  .ob-qty { width:70px; text-align:right; z-index:1; }
  .panel-label { font-size:12px; color:#787b86; padding:4px 10px; }
</style></head>
<body>
<div id="legend">BTC/USDT 5-min &mdash; Showing last ~500 candles + 1h forecast &mdash; SMA20/50, Support/Resistance, FOMC markers &mdash; RSI &amp; MACD below &mdash; live order book right</div>
<div class="layout">
  <div class="charts-col">
    <div id="main"><div id="ohlc-box">Loading...</div></div>
    <div class="panel-label">RSI (14)</div>
    <div id="rsi"></div>
    <div class="panel-label">MACD (12, 26, 9)</div>
    <div id="macd"></div>
  </div>
  <div class="ob-panel">
    <div class="ob-title">Live Order Book</div>
    <div style="color:#ef5350; font-size:11px; margin-bottom:2px;">Asks (sell orders)</div>
    __ASK_ROWS__
    <div style="border-top:1px solid #333; margin:6px 0;"></div>
    <div style="color:#26a69a; font-size:11px; margin-bottom:2px;">Bids (buy orders)</div>
    __BID_ROWS__
  </div>
</div>

<script>
const historicalData = __HISTORICAL_DATA__;
const forecastData = __FORECAST_DATA__;
const sma20Data = __SMA20__;
const sma50Data = __SMA50__;
const rsiData = __RSI__;
const macdData = __MACD__;
const signalData = __SIGNAL__;
const histData = __HIST__;
const resistanceZones = __RESISTANCE__;
const supportZones = __SUPPORT__;
const fomcMarkers = __FOMC__;

const mainChart = LightweightCharts.createChart(document.getElementById('main'), {
    layout: { background: { color: '#0e1117' }, textColor: '#d1d4dc' },
    grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
    rightPriceScale: { borderColor: '#333' },
    timeScale: { borderColor: '#333', timeVisible: true, secondsVisible: false },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal }
});

const histSeries = mainChart.addCandlestickSeries({
    upColor: '#26a69a', downColor: '#ef5350', borderVisible: false,
    wickUpColor: '#26a69a', wickDownColor: '#ef5350'
});
histSeries.setData(historicalData);
histSeries.setMarkers(fomcMarkers);

const foreSeries = mainChart.addCandlestickSeries({
    upColor: '#2962ff', downColor: '#ff9800', borderVisible: false,
    wickUpColor: '#2962ff', wickDownColor: '#ff9800'
});
foreSeries.setData(forecastData);

mainChart.addLineSeries({ color: '#ffffff', lineWidth: 1 }).setData(sma20Data);
mainChart.addLineSeries({ color: '#ab47bc', lineWidth: 1 }).setData(sma50Data);

resistanceZones.forEach(lvl => {
    histSeries.createPriceLine({ price: lvl, color: '#ef5350', lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed, title: 'R' });
});
supportZones.forEach(lvl => {
    histSeries.createPriceLine({ price: lvl, color: '#26a69a', lineWidth: 1,
        lineStyle: LightweightCharts.LineStyle.Dashed, title: 'S' });
});

const rsiChart = LightweightCharts.createChart(document.getElementById('rsi'), {
    layout: { background: { color: '#0e1117' }, textColor: '#d1d4dc' },
    grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
    rightPriceScale: { borderColor: '#333' },
    timeScale: { borderColor: '#333', timeVisible: true, secondsVisible: false, visible: false }
});
const rsiSeries = rsiChart.addLineSeries({ color: '#f5c518', lineWidth: 1 });
rsiSeries.setData(rsiData);
rsiSeries.createPriceLine({ price: 70, color: '#ef5350', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dotted });
rsiSeries.createPriceLine({ price: 30, color: '#26a69a', lineWidth: 1, lineStyle: LightweightCharts.LineStyle.Dotted });

const macdChart = LightweightCharts.createChart(document.getElementById('macd'), {
    layout: { background: { color: '#0e1117' }, textColor: '#d1d4dc' },
    grid: { vertLines: { color: '#1e222d' }, horzLines: { color: '#1e222d' } },
    rightPriceScale: { borderColor: '#333' },
    timeScale: { borderColor: '#333', timeVisible: true, secondsVisible: false, visible: false }
});
macdChart.addHistogramSeries({ priceFormat: { type: 'volume' } }).setData(histData);
macdChart.addLineSeries({ color: '#2962ff', lineWidth: 1 }).setData(macdData);
macdChart.addLineSeries({ color: '#ff9800', lineWidth: 1 }).setData(signalData);

const allCharts = [mainChart, rsiChart, macdChart];
let syncing = false;
allCharts.forEach((chart, idx) => {
    chart.timeScale().subscribeVisibleLogicalRangeChange(range => {
        if (syncing || !range) return;
        syncing = true;
        allCharts.forEach((other, j) => { if (j !== idx) other.timeScale().setVisibleLogicalRange(range); });
        syncing = false;
    });
});
mainChart.timeScale().fitContent();

const ohlcBox = document.getElementById('ohlc-box');
function renderBox(time, bar, label, color) {
    const tstr = new Date(time * 1000).toLocaleString();
    ohlcBox.innerHTML = '<div style="font-weight:bold;color:' + color + ';">' + label + ' &mdash; ' + tstr + '</div>' +
        '<div>O: <b>' + bar.open + '</b> H: <b>' + bar.high + '</b> L: <b>' + bar.low + '</b> C: <b>' + bar.close + '</b></div>';
}
mainChart.subscribeCrosshairMove(param => {
    if (!param.time || !param.seriesData) return;
    const h = param.seriesData.get(histSeries);
    const f = param.seriesData.get(foreSeries);
    if (h) renderBox(param.time, h, 'Historical', '#26a69a');
    else if (f) renderBox(param.time, f, 'Forecast', '#2962ff');
});
if (historicalData.length > 0) {
    const last = historicalData[historicalData.length - 1];
    renderBox(last.time, last, 'Historical', '#26a69a');
}
</script></body></html>"""

html_out = html_template
html_out = html_out.replace("__HISTORICAL_DATA__", json.dumps(historical_data))
html_out = html_out.replace("__FORECAST_DATA__", json.dumps(forecast_data))
html_out = html_out.replace("__SMA20__", json.dumps(sma20_data))
html_out = html_out.replace("__SMA50__", json.dumps(sma50_data))
html_out = html_out.replace("__RSI__", json.dumps(rsi_data))
html_out = html_out.replace("__MACD__", json.dumps(macd_data))
html_out = html_out.replace("__SIGNAL__", json.dumps(signal_data))
html_out = html_out.replace("__HIST__", json.dumps(hist_data))
html_out = html_out.replace("__RESISTANCE__", json.dumps(resistance_zones))
html_out = html_out.replace("__SUPPORT__", json.dumps(support_zones))
html_out = html_out.replace("__FOMC__", json.dumps(fomc_markers))
html_out = html_out.replace("__ASK_ROWS__", ask_rows)
html_out = html_out.replace("__BID_ROWS__", bid_rows)

output_path = os.path.abspath("btc_dashboard.html")
with open(output_path, "w", encoding="utf-8") as f:
    f.write(html_out)

print(f"Dashboard saved to: {output_path}")
webbrowser.open("file://" + output_path)