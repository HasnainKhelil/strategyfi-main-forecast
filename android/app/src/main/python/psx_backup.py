"""Fallback for unavailable PSX portal routes. Never substitute synthetic prices."""
import json
from pathlib import Path
import re
import time
import requests
import pandas as pd


def saved_companies():
    return json.loads(Path(__file__).with_name('psx_symbols.json').read_text(encoding='utf8'))


def daily(symbol, days):
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,19}', symbol):
        raise ValueError('Invalid PSX symbol')
    end = int(time.time())
    response = requests.get('https://chart.scstrade.com/history',
        params={'symbol': symbol, 'resolution': 'D', 'from': end-days*86400,
                'to': end, 'countback': days}, timeout=(8, 25))
    response.raise_for_status()
    data = response.json()
    if data.get('s') != 'ok' or not data.get('t'):
        raise ValueError('Daily candles unavailable')
    frame = pd.DataFrame({name: data[key] for name, key in
                          zip(['open', 'high', 'low', 'close', 'volume'], 'ohlcv')}, dtype=float)
    frame['timestamps'] = pd.to_datetime(data['t'], unit='s', utc=True).tz_convert(
        'Asia/Karachi').tz_localize(None).normalize()
    return frame
