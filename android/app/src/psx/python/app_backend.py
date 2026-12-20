import threading
from pathlib import Path

import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request

from psx_data import COLS, history, tickers
from intraday import HOLIDAYS, SPECS, read_candles, future_times
from scs_data import intraday_history, SOURCE as SCS_SOURCE

TIMEFRAMES = {
    '1D': {'label': 'Daily', 'rule': None, 'lookback': 40, 'horizon': 12, 'months': 6},
    '1W': {'label': 'Weekly (experimental)', 'rule': 'W-FRI', 'lookback': 40, 'horizon': 12, 'months': 15},
    '1M': {'label': 'Monthly (experimental)', 'rule': 'M', 'lookback': 40, 'horizon': 12, 'months': 48},
}
TIMEFRAMES.update(SPECS)

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024
model_lock = threading.Lock()
predictor = None


def get_predictor():
    global predictor
    if predictor is None:
        from mobile_predictor import MobilePredictor
        predictor = MobilePredictor()
    return predictor


def records(df, intraday=False):
    return [dict(time=int(pd.Timestamp(date).tz_localize('Asia/Karachi').timestamp()) if intraday else pd.Timestamp(date).strftime('%Y-%m-%d'),
                 **{c: float(row[c]) for c in COLS}) for date, row in df.iterrows()]


def candles_for_timeframe(symbol, timeframe):
    spec = TIMEFRAMES[timeframe]
    source = 'https://dps.psx.com.pk/historical'
    try:
        df = history(symbol) if timeframe == '1D' else history(symbol, months=spec['months'])
    except (ValueError, OSError):
        from psx_backup import daily
        from psx_data import validate
        today = pd.Timestamp.now(tz='Asia/Karachi').tz_localize(None).normalize()
        df = validate(daily(symbol, spec['months'] * 32), today)
        if len(df) < 40 or not (df.tail(40).volume > 0).any():
            raise ValueError('Insufficient completed sessions')
        source = SCS_SOURCE
    if spec['rule'] is not None:
        # Resample completed daily candles only. OHLCV is aggregated from true PSX data;
        # no intraday values are invented. The final in-progress bucket is removed.
        base = df.set_index('timestamps')[COLS]
        grouped = base.resample(spec['rule'], label='right', closed='right').agg(
            {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}
        ).dropna()
        # Do not treat the current week/month as complete just because its last
        # label is in the future relative to the latest daily session.
        grouped = grouped[grouped.index <= base.index.max()]
        df = grouped.reset_index()
        if len(df) < spec['lookback']:
            raise ValueError(f'Not enough completed daily history to build 40 {spec["label"].lower()} candles.')
    return df.tail(spec['lookback']), dict(spec, source=source)


@app.get('/')
def index():
    return render_template('index.html')


@app.get('/api/health')
def health():
    return jsonify(app='psx-only-kronos', status='ready')


@app.get('/api/tickers')
def symbols():
    try:
        rows, stale = tickers()
        return jsonify(tickers=rows, warning='Using a saved PSX ticker list; the live list is unavailable.' if stale else '')
    except ValueError as exc:
        return jsonify(error="Company list unavailable. Retry later."), 503


@app.post('/api/forecast')
def forecast():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get('symbol'), str):
        return jsonify(error='Please select a PSX company ticker.'), 400
    symbol = body['symbol'].strip().upper()
    timeframe = str(body.get('timeframe', '1D')).upper()
    if timeframe not in TIMEFRAMES:
        return jsonify(error='Please choose a supported candle timeframe.'), 400
    if len(symbol) > 20:
        return jsonify(error='Please select a PSX company ticker.'), 400
    if not model_lock.acquire(blocking=False):
        return jsonify(error='Another forecast is running. Please wait for it to finish.'), 409
    try:
        available, _ = tickers()
        company = next((r for r in available if r['symbol'] == symbol), None)
        if company is None:
            return jsonify(error='This app accepts only company tickers in the PSX list.'), 400
        is_intraday = timeframe in SPECS
        imported = is_intraday and bool(body.get('csv'))
        if is_intraday:
            spec = SPECS[timeframe]
            context = read_candles(body.get('csv'), symbol, spec) if imported else intraday_history(symbol, timeframe)
        else:
            context, spec = candles_for_timeframe(symbol, timeframe)
        context = context.reset_index(drop=True)
        if is_intraday:
            dates = future_times(context, spec['horizon'])
        elif timeframe == '1D':
            dates = pd.Series(pd.date_range(context.timestamps.iloc[-1] + pd.Timedelta(days=1), freq=pd.offsets.CustomBusinessDay(holidays=HOLIDAYS), periods=spec['horizon']))
        elif timeframe == '1W':
            dates = pd.Series(pd.date_range(context.timestamps.iloc[-1] + pd.Timedelta(days=7), periods=spec['horizon'], freq='7D'))
        else:
            dates = pd.Series(pd.date_range(context.timestamps.iloc[-1] + pd.offsets.MonthEnd(1), periods=spec['horizon'], freq='M'))
        # Official predictor estimates missing turnover as volume * mean(OHLC).
        # This estimate is disclosed; it is not exchange-reported traded value.
        prediction = get_predictor().predict(context[COLS], context.timestamps, dates,
                                             pred_len=spec['horizon'], T=1.0, top_p=0.9,
                                             top_k=0, sample_count=5, verbose=False)
        if len(prediction) != spec['horizon'] or not np.isfinite(prediction[COLS].to_numpy()).all():
            raise ValueError('Kronos produced an invalid forecast. Please try again.')
        prediction.index = dates
        invalid = ((prediction.high < prediction[['open', 'close', 'low']].max(axis=1)) |
                   (prediction.low > prediction[['open', 'close', 'high']].min(axis=1)) |
                   (prediction[COLS[:4]] <= 0).any(axis=1))
        warnings = ['PSX was not separately evaluated in the paper; forecast accuracy here is unverified.',
                    'Actual PSX daily OHLCV is used. Traded value is estimated by the official predictor.',
                    'Weekly and monthly dates are period labels. Daily dates skip weekends and listed 2026 holidays. Today’s incomplete session is excluded.',
                    'Historical prices are as reported; corporate-action adjustment is not verified.']
        if not is_intraday and spec['source'] == SCS_SOURCE:
            warnings[1] = 'SCS Trade daily OHLCV used because PSX history was unavailable. Traded value is estimated.'
        if any(stamp.year != 2026 for stamp in dates):
            warnings.append("Outside the 2026 PSX calendar, holiday closures are unknown. Check exchange notices.")
        warnings.append("Calendar dates can change, especially lunar holidays. Special hours are not modeled.")
        if is_intraday:
            warnings[1] = ('Using your imported intraday OHLCV file. File identity and source authenticity are not independently verified.' if imported else 'Intraday OHLCV fetched directly from SCS Trade at the selected interval. Provider delays and missing bars are possible.') + ' Traded value is estimated.'
            warnings[2] = 'Times are Pakistan time. Future slots repeat observed weekday times; listed 2026 holidays are skipped. Shortened sessions may differ. Unfinished candles are excluded.'
            if timeframe == '30MIN':
                warnings.append('30-minute 120-to-24 is an app preset, not a window evaluated in the paper.')
        age = (pd.Timestamp.now(tz='Asia/Karachi').date() - context.timestamps.iloc[-1].date()).days
        if age > 5:
            warnings.insert(0, f'Data is {age} calendar days old. Forecast starts after the last available session, not today.')
        if invalid.any():
            warnings.append(f'{int(invalid.sum())} forecast candles have inconsistent OHLC geometry. Their raw values remain in the table and close line; their candle shapes are omitted.')
        return jsonify(symbol=symbol, company=company['name'], timeframe=timeframe,
                       historical=records(context.set_index('timestamps'), is_intraday),
                       forecast=records(prediction, is_intraday), invalid_candles=invalid.tolist(),
                       last_session=context.timestamps.iloc[-1].strftime('%Y-%m-%d %H:%M PKT' if is_intraday else '%Y-%m-%d'),
                       generated_at=pd.Timestamp.now(tz='Asia/Karachi').isoformat(),
                       lookback=spec['lookback'], horizon=spec['horizon'], samples=5, warnings=warnings,
                       source=('User-imported intraday CSV' if imported else SCS_SOURCE) if is_intraday else spec['source'],
                       model='NeoQuasar/Kronos-small')
    except ValueError as exc:
        return jsonify(error="Check the ticker, interval and candle history, including CSV timestamps."), 422
    except Exception:
        app.logger.exception('Forecast failed')
        return jsonify(error='Forecast could not complete. Check your internet connection and try again. Details are in the app window.'), 503
    finally:
        model_lock.release()


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5051, debug=False, threaded=True)
