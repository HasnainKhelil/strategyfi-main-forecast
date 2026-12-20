"""Public PSX historical tables: true OHLCV, never synthetic candle wicks."""
import json
import re
import socket
import time
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parent
import os
CACHE = Path(os.environ['FORECAST_FILES']) / 'data_cache'
CACHE.mkdir(exist_ok=True)
HOST = 'dps.psx.com.pk'
COLS = ['open', 'high', 'low', 'close', 'volume']


class Pin(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        kwargs.update(server_hostname=HOST, assert_hostname=HOST)
        super().init_poolmanager(*args, **kwargs)


def portal(path, data=None):
    # PSX's DNS pool sometimes sends data requests to a node returning 404.
    # TLS certificate and hostname verification remain enabled on every node.
    addresses = ['52.128.23.16']
    try:
        addresses += [a[4][0] for a in socket.getaddrinfo(HOST, 443, socket.AF_INET)]
    except OSError:
        pass
    error = None
    for ip in list(dict.fromkeys(addresses))[:3]:
        try:
            with requests.Session() as session:
                session.mount('https://', Pin())
                response = session.request('POST' if data else 'GET', f'https://{ip}/{path}',
                    data=data, headers={'Host': HOST, 'User-Agent': 'Mozilla/5.0',
                    'Referer': f'https://{HOST}/historical'}, timeout=(8, 20))
                response.raise_for_status()
                return response
        except requests.RequestException as exc:
            error = exc
    raise ValueError('PSX data is temporarily unavailable. Please try again later.') from error


def tickers():
    cache = CACHE / 'symbols.json'
    stale = False
    if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
        rows = json.loads(cache.read_text(encoding='utf8'))
    else:
        try:
            rows = portal('symbols').json()
            if not isinstance(rows, list) or not rows:
                raise ValueError('PSX returned an empty ticker list.')
            cache.write_text(json.dumps(rows), encoding='utf8')
        except (ValueError, requests.RequestException):
            if not cache.exists():
                from psx_backup import saved_companies
                return saved_companies(), True
            rows = json.loads(cache.read_text(encoding='utf8'))
            stale = True
    result = sorted([{'symbol': r['symbol'], 'name': r.get('name', r['symbol'])}
                     for r in rows if not r.get('isDebt') and not r.get('isETF')
                     and re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,19}', r.get('symbol', ''))],
                    key=lambda r: r['symbol'])
    if not result:
        raise ValueError('No PSX company tickers were returned.')
    return result, stale


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None
        self.headers = []

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        if tag in ('td', 'th'):
            self.cell = ''
            self.tag = tag

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            if tag == 'th':
                self.headers.append(self.cell.strip().lower())
            elif self.row is not None:
                self.row.append(self.cell.strip())
            self.cell = None
        if tag == 'tr' and self.row:
            self.rows.append(self.row)
            self.row = None


def parse_month(html):
    table = Table()
    table.feed(html)
    if not table.rows:
        if 'No data' in html or 'No record' in html or 'historicalTable' in html:
            return []
        raise ValueError('PSX returned an unexpected history page.')
    if table.headers != ['date'] + COLS:
        raise ValueError('The PSX history format changed. Forecast stopped to protect data accuracy.')
    result = []
    for row in table.rows:
        if len(row) != 6:
            raise ValueError('PSX returned an incomplete history row.')
        result.append({'timestamps': pd.to_datetime(row[0], format='%b %d, %Y'),
                       **dict(zip(COLS, [float(x.replace(',', '')) for x in row[1:]]))})
    return result


def validate(df, today):
    df = df.sort_values('timestamps').drop_duplicates('timestamps', keep='last')
    # Today's session is excluded even after close, so no partial day enters the model.
    df = df[df.timestamps < today].copy()
    if not np.isfinite(df[COLS].to_numpy()).all():
        raise ValueError('PSX data contains missing or invalid values.')
    if ((df[COLS[:4]] <= 0).any(axis=1) | (df.volume < 0)).any():
        raise ValueError('PSX returned invalid prices or volume.')
    if ((df.high < df[['open', 'close', 'low']].max(axis=1)) |
            (df.low > df[['open', 'close', 'high']].min(axis=1))).any():
        raise ValueError('PSX returned inconsistent candle prices.')
    return df.reset_index(drop=True)


def history(symbol, months=6):
    today = pd.Timestamp.now(tz='Asia/Karachi').tz_localize(None).normalize()
    import hashlib
    ticker_key = hashlib.sha256(symbol.encode('utf8')).hexdigest()
    records = []
    # Longer windows are needed when the user asks for weekly or monthly candles.
    for offset in range(max(6, min(60, int(months)))):
        month = (today.to_period('M') - offset)
        path = CACHE / f'{ticker_key}-{month}.json'
        if path.exists() and time.time() - path.stat().st_mtime < 3600:
            rows = json.loads(path.read_text(encoding='utf8'))
        else:
            rows = parse_month(portal('historical', {'symbol': symbol, 'month': month.month,
                                                     'year': month.year}).text)
            path.write_text(json.dumps(rows, default=str), encoding='utf8')
        records.extend(rows)
        # Daily history target scales with the requested aggregation window.
        # Keep the default light, while weekly/monthly callers can obtain enough
        # completed candles to form their 40-candle context.
        target = 65 if months <= 6 else max(65, int(months * 18))
        if len(records) >= target:
            break
    if not records:
        raise ValueError('No daily price history is available for this PSX company.')
    df = pd.DataFrame(records)
    df['timestamps'] = pd.to_datetime(df.timestamps)
    df = validate(df, today)
    if len(df) < 40:
        raise ValueError(f'Only {len(df)} completed sessions are available. Kronos needs 40.')
    if not (df.tail(40).volume > 0).any():
        raise ValueError('This company has no trading volume in the last 40 available sessions.')
    return df
