"""On-device integration diagnostic invoked only by the instrumentation suite."""
import json
import numpy as np
import pandas as pd
from mobile_predictor import MobilePredictor, cancelled

def run():
    cancelled.clear()
    x=np.arange(40,dtype=np.float32)
    close=100+np.sin(x/5)
    frame=pd.DataFrame(dict(open=close,high=close+1,low=close-1,close=close+.2,volume=1000+x))
    dates=pd.Series(pd.date_range('2026-09-01',periods=40,freq='h'))
    future=pd.Series(pd.date_range(dates.iloc[-1]+pd.Timedelta(hours=1),periods=2,freq='h'))
    result=MobilePredictor(seed=123).predict(frame,dates,future,2,sample_count=1)
    assert result.shape==(2,6) and np.isfinite(result.to_numpy()).all()
    import app_backend
    if hasattr(app_backend,'TIMEFRAMES'):
        from scs_data import intraday_history
        live=intraday_history('HBL','1H')
    else:
        import time
        live=app_backend.binance_all('BTCUSDT','1h',time.time()-120*3600)
    assert len(live)>=60
    return json.dumps({'rows':len(result),'finite':True,'close':result.close.tolist(),'live_candles':len(live)})
