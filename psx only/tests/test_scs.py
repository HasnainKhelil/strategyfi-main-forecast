import sys
from pathlib import Path
import unittest
from unittest.mock import patch, Mock
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as web
from scs_data import decode, intraday_history, SOURCE
from intraday import SPECS, read_candles
from test_intraday import fixture

class SCSTests(unittest.TestCase):
    def test_incomplete_or_empty_response_rejected(self):
        for payload in [None, {'s':'no_data'}, {'s':'ok','t':[1],'o':[]}, {'s':'ok','t':[]}]:
            with self.assertRaises(ValueError): decode(payload)

    def test_public_feed_mapping_all_intervals(self):
        for tf,spec in SPECS.items():
            df=fixture(spec)
            df.time=df.time.dt.tz_localize('Asia/Karachi').astype('int64')//10**9
            data={'s':'ok',**{k:df[c].tolist() for k,c in {'t':'time','o':'open','h':'high','l':'low','c':'close','v':'volume'}.items()}}
            response=Mock();response.json.return_value=data
            with patch('scs_data.requests.get',return_value=response) as get:
                result=intraday_history('HBL',tf)
            self.assertEqual(get.call_args.kwargs['params']['resolution'],str(spec['minutes']))
            self.assertEqual(len(result),spec['lookback'])
            self.assertEqual(result.high.iloc[-1],12.)

    def test_no_csv_uses_direct_feed(self):
        spec=SPECS['1H'];df=read_candles(fixture(spec).to_csv(index=False),'HBL',spec)
        model=Mock();model.predict.return_value=df.drop(columns=['timestamps','symbol','time']).tail(12)
        with patch.object(web,'tickers',return_value=([dict(symbol='HBL',name='Habib Bank')],False)), patch.object(web,'intraday_history',return_value=df) as fetch, patch.object(web,'get_predictor',return_value=model):
            r=web.app.test_client().post('/api/forecast',json={'symbol':'HBL','timeframe':'1H'})
        self.assertEqual(r.status_code,200,r.get_json())
        fetch.assert_called_once_with('HBL','1H')
        self.assertEqual(r.get_json()['source'],SOURCE)

    def test_feed_failure_never_runs_model(self):
        with patch.object(web,'tickers',return_value=([dict(symbol='HBL',name='Habib Bank')],False)), patch.object(web,'intraday_history',side_effect=ValueError('SCS unavailable')), patch.object(web,'get_predictor') as model:
            r=web.app.test_client().post('/api/forecast',json={'symbol':'HBL','timeframe':'5MIN'})
        self.assertEqual(r.status_code,422)
        model.assert_not_called()
