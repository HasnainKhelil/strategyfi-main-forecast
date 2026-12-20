import sys
import unittest
import runpy
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as web
from psx_data import parse_month, validate


def frame():
    dates = pd.bdate_range('2026-07-01', periods=45)
    return pd.DataFrame({'timestamps': dates, 'open': 10., 'high': 12.,
                         'low': 9., 'close': 11., 'volume': 1000.})


class AppTests(unittest.TestCase):
    def setUp(self):
        self.client = web.app.test_client()

    def test_public_table_preserves_true_wicks(self):
        html = '<table><tr>' + ''.join('<th>'+h+'</th>' for h in ['DATE','OPEN','HIGH','LOW','CLOSE','VOLUME']) + '</tr><tr>' + ''.join('<td>'+x+'</td>' for x in ['Sep 30, 2026','9.42','9.62','9.41','9.51','597,375']) + '</tr></table>'
        row = parse_month(html)[0]
        self.assertEqual(row['high'], 9.62)
        self.assertEqual(row['low'], 9.41)
        self.assertEqual(row['volume'], 597375)

    def test_schema_change_fails(self):
        with self.assertRaises(ValueError):
            parse_month('<table><tr><th>CLOSE</th></tr><tr><td>12</td></tr></table>')

    def test_partial_session_removed(self):
        df = frame()
        result = validate(df, df.timestamps.iloc[-1])
        self.assertEqual(len(result), 44)

    def test_invalid_history_rejected(self):
        df = frame(); df.loc[3, 'high'] = 8
        with self.assertRaises(ValueError):
            validate(df, pd.Timestamp('2027-01-01'))

    @patch.object(web, 'tickers', return_value=([{'symbol':'DCL','name':'Dewan Cement'}], False))
    def test_non_psx_ticker_rejected(self, _):
        for symbol in ['BTCUSDT', 'XAUUSD', '../DCL']:
            self.assertEqual(self.client.post('/api/forecast', json={'symbol':symbol}).status_code, 400)

    def test_bad_requests(self):
        for payload in [None, [], {}, {'symbol':3}]:
            self.assertEqual(self.client.post('/api/forecast', json=payload).status_code, 400)

    @patch.object(web, 'history', side_effect=ValueError('Data unavailable'))
    @patch.object(web, 'tickers', return_value=([{'symbol':'DCL','name':'Dewan Cement'}], False))
    def test_data_failure_does_not_forecast(self, _, __):
        with patch.object(web, 'get_predictor') as model:
            self.assertEqual(self.client.post('/api/forecast', json={'symbol':'DCL'}).status_code, 422)
            model.assert_not_called()
        self.assertFalse(web.model_lock.locked())

    @patch.object(web, 'history', side_effect=lambda symbol: frame())
    @patch.object(web, 'tickers', return_value=([{'symbol':'DCL','name':'Dewan Cement'}], False))
    def test_paper_window_average_and_raw_values(self, _, __):
        prediction = frame().drop(columns='timestamps').iloc[:12].copy()
        prediction.iloc[0, prediction.columns.get_loc('high')] = 8.25
        model = Mock()
        model.predict.return_value = prediction
        with patch.object(web, 'get_predictor', return_value=model):
            response = self.client.post('/api/forecast', json={'symbol':'dcl'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data['forecast']), 12)
        self.assertEqual(data['forecast'][0]['high'], 8.25)
        self.assertTrue(data['invalid_candles'][0])
        args, kwargs = model.predict.call_args
        self.assertEqual(len(args[0]), 40)
        self.assertEqual(kwargs['sample_count'], 5)
        self.assertEqual(kwargs['pred_len'], 12)
        self.assertTrue(all(d.weekday() < 5 for d in args[2]))
        self.assertGreater(args[2].iloc[0], args[1].iloc[-1])

    def test_concurrent_forecast(self):
        web.model_lock.acquire()
        try:
            self.assertEqual(self.client.post('/api/forecast', json={'symbol':'DCL'}).status_code, 409)
        finally:
            web.model_lock.release()

    def test_launcher_opens_existing_instance(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"app":"psx-only-kronos"}'
        with patch('urllib.request.urlopen', return_value=response), patch('webbrowser.open') as browser:
            runpy.run_path(str(Path(web.__file__).with_name('launch.py')))
        browser.assert_called_once_with('http://127.0.0.1:5051')

    def test_launcher_starts_local_server(self):
        with patch('urllib.request.urlopen', side_effect=OSError()), patch('webbrowser.open') as browser, patch('werkzeug.serving.make_server') as server:
            runpy.run_path(str(Path(web.__file__).with_name('launch.py')))
        server.assert_called_once_with('127.0.0.1', 5051, web.app, threaded=True)
        server.return_value.serve_forever.assert_called_once()
        browser.assert_called_once_with('http://127.0.0.1:5051')


if __name__ == '__main__':
    unittest.main()
