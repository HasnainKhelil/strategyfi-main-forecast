import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as web
from intraday import SPECS, read_candles, future_times


def fixture(spec):
    # Synthetic data only for validation; never provided as market history.
    stamps = [d + pd.Timedelta(hours=9, minutes=30+m)
              for d in pd.bdate_range('2025-01-01', periods=100)
              for m in range(0, 360, spec['minutes'])]
    return pd.DataFrame(dict(time=stamps, open=10., high=12., low=9., close=11., volume=1000., symbol='HBL'))


class IntradayTests(unittest.TestCase):
    def test_all_intervals_reach_predictor_with_distinct_times(self):
        for tf, spec in SPECS.items():
            with self.subTest(tf=tf):
                model = Mock()
                model.predict.side_effect=lambda x, t, future, **kw: pd.DataFrame(dict(open=10.,high=12.,low=9.,close=11.,volume=1000.),index=range(kw['pred_len']))
                with patch.object(web,'tickers',return_value=([dict(symbol='HBL',name='Habib Bank')],False)), patch.object(web,'get_predictor',return_value=model):
                    response=web.app.test_client().post('/api/forecast',json=dict(symbol='HBL',timeframe=tf,csv=fixture(spec).to_csv(index=False)))
                self.assertEqual(response.status_code,200,response.get_json())
                data=response.get_json()
                self.assertEqual(len(data['historical']),spec['lookback'])
                self.assertEqual(len(data['forecast']),spec['horizon'])
                times=[r['time'] for r in data['historical']+data['forecast']]
                self.assertTrue(all(isinstance(t,int) for t in times))
                self.assertEqual(times,sorted(set(times)))
                self.assertEqual(model.predict.call_args.kwargs['pred_len'],spec['horizon'])
                self.assertTrue(all(d.weekday()<5 for d in model.predict.call_args.args[2]))

    def test_invalid_files_stop_before_inference(self):
        spec=SPECS['5MIN'];df=fixture(spec)
        cases=[None,df.assign(symbol='DCL').to_csv(index=False),df.assign(high=8.).to_csv(index=False),df.head(10).to_csv(index=False),fixture(SPECS['1H']).to_csv(index=False)]
        for text in cases:
            with self.subTest(text=str(text)[:40]), self.assertRaises(ValueError):
                read_candles(text,'HBL',spec)

    def test_partial_bar_and_unix_timezone(self):
        spec=SPECS['15MIN'];df=fixture(spec);last=df.time.iloc[-1]
        parsed=read_candles(df.to_csv(index=False),'HBL',spec,now=last+pd.Timedelta(minutes=10))
        self.assertLess(parsed.timestamps.iloc[-1],last)
        df.time=df.time.dt.tz_localize('Asia/Karachi').astype('int64')//10**9
        unix=read_candles(df.to_csv(index=False),'HBL',spec,now=last+pd.Timedelta(hours=1))
        self.assertEqual(unix.timestamps.iloc[-1],last)

    def test_missing_weekday_schedule_rejected(self):
        with self.assertRaises(ValueError):
            future_times(pd.DataFrame(dict(timestamps=pd.date_range('2025-01-06 09:30',periods=80,freq='5min'))),12)


if __name__=='__main__':
    unittest.main()
