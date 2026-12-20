"""Validate broker-exported candles. Never manufacture intraday OHLC from daily bars."""
import io
import numpy as np
import pandas as pd
from psx_data import COLS, validate

SPECS = {
    '5MIN': dict(label='5 minutes', minutes=5, lookback=480, horizon=96),
    '15MIN': dict(label='15 minutes', minutes=15, lookback=160, horizon=32),
    '30MIN': dict(label='30 minutes', minutes=30, lookback=120, horizon=24),
    '1H': dict(label='1 hour', minutes=60, lookback=80, horizon=12),
    '4H': dict(label='4 hours', minutes=240, lookback=90, horizon=18),
}


def read_candles(text, symbol, spec, now=None):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Choose a CSV candle export for this ticker and timeframe first. Daily prices cannot supply intraday candles.')
    try:
        df = pd.read_csv(io.StringIO(text))
        df.columns = [str(c).strip().lower().lstrip('\ufeff') for c in df.columns]
        if len(set(df.columns)) != len(df.columns):
            raise ValueError('Duplicate CSV columns.')
        datecol = next((c for c in ('timestamps', 'timestamp', 'datetime', 'time') if c in df), None)
        if datecol is None or not set(COLS).issubset(df.columns):
            raise ValueError('CSV needs time, open, high, low, close and volume columns.')
        if 'symbol' in df and not df.symbol.astype(str).str.upper().eq(symbol).all():
            raise ValueError('The file ticker does not match the selected company.')
        if pd.api.types.is_numeric_dtype(df[datecol]):
            unit = 'ms' if df[datecol].abs().median() > 1e11 else 's'
            dates = pd.to_datetime(df[datecol], unit=unit, utc=True).dt.tz_convert('Asia/Karachi').dt.tz_localize(None)
        else:
            dates = pd.to_datetime(df[datecol], format='mixed')
            if dates.dt.tz is not None:
                dates = dates.dt.tz_convert('Asia/Karachi').dt.tz_localize(None)
        df['timestamps'] = dates
        if dates.isna().any() or dates.duplicated().any():
            raise ValueError('CSV timestamps must be present and unique.')
        df[COLS] = df[COLS].apply(pd.to_numeric, errors='raise')
        if len(df) > 50000:
            raise ValueError('Please export at most 50,000 candles.')
        now = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz='Asia/Karachi').tz_localize(None)
        # Exclude any candle whose full requested duration has not elapsed.
        df = validate(df, now - pd.Timedelta(minutes=spec['minutes']) + pd.Timedelta(nanoseconds=1))
        if len(df) < spec['lookback']:
            raise ValueError(f"Need {spec['lookback']} completed {spec['label']} candles; the file has {len(df)}.")
        delta = df.timestamps.diff().dt.total_seconds().div(60)
        same_day = df.timestamps.dt.normalize().eq(df.timestamps.shift().dt.normalize())
        gaps = delta[same_day]
        if gaps.empty or (gaps < spec['minutes']).any() or not np.isclose(gaps, spec['minutes']).any():
            raise ValueError('The candle spacing does not match the selected timeframe. Export that interval directly from your broker.')
        if not (df.tail(spec['lookback']).volume > 0).any():
            raise ValueError('The most recent candles contain no trading volume.')
        return df.tail(spec['lookback']).reset_index(drop=True)
    except (TypeError, OverflowError, pd.errors.ParserError) as exc:
        raise ValueError('Could not read the candle file. Check its dates and numeric columns.') from exc


# Snapshot of the PSX 2026 annual calendar. Lunar dates may change.
HOLIDAYS = tuple("2026-" + day for day in
                 "02-05 03-20 03-21 03-22 03-23 05-01 05-26 05-27 05-28 06-25 06-26 08-14 08-25 11-09 12-25".split())


def future_times(context, horizon):
    """Repeat observed weekday time slots; no claim of an official exchange calendar."""
    dates = context.timestamps
    slots = {}
    for stamp in dates:
        slots.setdefault(stamp.weekday(), set()).add(stamp - stamp.normalize())
    if any(day not in slots for day in range(5)):
        raise ValueError('The file must include Monday through Friday sessions to estimate future intraday times.')
    last = dates.iloc[-1]
    result = []
    for day in pd.date_range(last.normalize(), periods=370):
        if day.strftime("%Y-%m-%d") in HOLIDAYS:
            continue
        for offset in sorted(slots.get(day.weekday(), [])) if day.weekday() < 5 else []:
            stamp = day + offset
            if stamp > last:
                result.append(stamp)
                if len(result) == horizon:
                    return pd.Series(result)
    raise ValueError('Unable to construct future candle times from this file.')
