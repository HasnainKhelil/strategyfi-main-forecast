"""Public SCS Trade UDF feed used by its real-time chart page."""
import re
import time
import pandas as pd
import requests
from intraday import SPECS, read_candles

SOURCE = 'https://www.scstrade.com/TechnicalAnalysis/TA_RealTimeCharting.aspx'
FEED = 'https://chart.scstrade.com/history'


def decode(payload):
    if not isinstance(payload, dict) or payload.get('s') != 'ok':
        raise ValueError('SCS Trade has no candle history available for this company and interval.')
    keys = {'t':'time', 'o':'open', 'h':'high', 'l':'low', 'c':'close', 'v':'volume'}
    arrays = [payload.get(k) for k in keys]
    if any(not isinstance(a, list) for a in arrays) or not arrays[0] or len({len(a) for a in arrays}) != 1:
        raise ValueError('SCS Trade returned incomplete candle data. Forecast stopped.')
    if len(arrays[0]) > 50000:
        raise ValueError('SCS Trade returned too many candles.')
    return pd.DataFrame({name:payload[k] for k,name in keys.items()})


def intraday_history(symbol, timeframe):
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,19}', symbol) or timeframe not in SPECS:
        raise ValueError('Select a valid PSX ticker and intraday timeframe.')
    spec = SPECS[timeframe]
    # Enough calendar days for the paper context, with room for holidays/gaps.
    days = max(21, int(spec['lookback'] * spec['minutes'] / 300 * 2.2))
    end = int(time.time())
    try:
        response = requests.get(FEED, params={'symbol':symbol, 'resolution':str(spec['minutes']),
            'from':end-days*86400, 'to':end, 'countback':spec['lookback']+100},
            headers={'Referer':SOURCE, 'User-Agent':'PSX-Only-Research/1.0'}, timeout=(8,30))
        response.raise_for_status()
        data = decode(response.json())
    except requests.RequestException as exc:
        raise ValueError('SCS Trade is unavailable. Please try again later or use an optional candle CSV.') from exc
    except (TypeError, KeyError) as exc:
        raise ValueError('SCS Trade returned an unexpected history format.') from exc
    return read_candles(data.to_csv(index=False), symbol, spec)
