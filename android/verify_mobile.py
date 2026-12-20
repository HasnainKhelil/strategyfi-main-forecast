"""Checks Android predictor math against original weights and both packaged backends."""
import sys, os, tempfile, json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'app/src/main/python'))
import numpy as np
import pandas as pd
from mobile_predictor import MobilePredictor, cancelled, sample

def math_check():
    sys.path.insert(0,str(ROOT.parent/'psx only'))
    import torch
    from model import Kronos, KronosTokenizer
    torch.set_num_threads(2)
    tok=KronosTokenizer.from_pretrained('NeoQuasar/Kronos-Tokenizer-base',local_files_only=True).eval()
    model=Kronos.from_pretrained('NeoQuasar/Kronos-small',local_files_only=True).eval()
    predictor=MobilePredictor(ROOT/'models',seed=123)
    actual_run=predictor.runtime.run
    count={}; errors={}
    def checked(stage,inputs):
        result=actual_run(stage,inputs)
        tensors={k:torch.from_numpy(v.copy()) for k,v in inputs.items()}
        with torch.no_grad():
            if stage=='encode': ref=tok.encode(tensors['x'],half=True)
            elif stage=='decode': ref=[tok.decode([tensors['pre'],tensors['post']],half=True)]
            elif stage=='first':
                logits,ctx=model.decode_s1(tensors['pre'],tensors['post'],tensors['stamp']); ref=[logits[:,-1,:],ctx]
            else: ref=[model.decode_s2(tensors['context'],tensors['chosen'])[:,-1,:]]
        for a,b in zip(result,ref):
            np.testing.assert_allclose(a,b.numpy(),rtol=2e-3,atol=3e-4)
            errors[stage]=max(errors.get(stage,0),float(np.max(np.abs(a-b.numpy()))))
        count[stage]=count.get(stage,0)+1
        return result
    predictor.runtime.run=checked
    dates=pd.Series(pd.date_range('2026-09-01',periods=511,freq='5min'))
    close=100+np.sin(np.arange(511)/10)
    df=pd.DataFrame(dict(open=close,high=close+1,low=close-1,close=close+.2,volume=np.full(511,1000.)))
    future=pd.Series(pd.date_range(dates.iloc[-1]+pd.Timedelta(minutes=5),periods=3,freq='5min'))
    out=predictor.predict(df,dates,future,3,sample_count=2)
    assert out.shape==(3,6) and np.isfinite(out.to_numpy()).all()
    cancelled.set()
    try: predictor.predict(df,dates,future,3)
    except ValueError as e: assert 'cancelled' in str(e)
    else: raise AssertionError('Cancellation ignored')
    finally: cancelled.clear()
    report={'stage_calls':count,'max_abs_error':errors,'context':511,'horizon':3,'samples':2,'sliding_window':True,'cancellation':True}
    (ROOT/'models/mobile-verification.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)

def backend_check(flavor):
    sys.path.insert(0,str(ROOT/f'app/src/{flavor}/python'))
    import mobile_server, requests
    with tempfile.TemporaryDirectory() as temp:
        port,token=mobile_server.start(temp)
        url='http://127.0.0.1:'+port
        try:
            assert requests.get(url).status_code==403
            session=requests.Session();session.cookies['forecast_session']=token
            page=session.get(url); assert page.status_code==200 and 'mobile-status' in page.text
            assert session.get(url,headers={'Origin':'https://example.com'}).status_code==403
            assert session.get(url+'/static/lightweight-charts.js').status_code==200
            assert session.get(url+'/mobile/status').json()['busy'] is False
            import app_backend
            app_backend.predictor=MobilePredictor(ROOT/'models',seed=12)
            if flavor=='psx':
                r=session.post(url+'/api/forecast',json={'symbol':'HBL','timeframe':'1H'},timeout=300)
                data=r.json(); assert r.status_code==200,data
                assert len(data['forecast'])==12 and len(data['historical'])==80
                (ROOT/'models/psx-mobile-live-check.json').write_text(json.dumps(data,indent=2))
            else:
                assert 'MT5 / Exness</option>' not in page.text
                r=session.post(url+'/api/forecast',json={'exchange':'binance','symbol':'BTCUSDT','tf':'1h','horizon':3,'candidates':1},timeout=300)
                data=r.json(); assert r.status_code==200,data
                assert len(data['fc'])==3
                (ROOT/'models/main-mobile-live-check.json').write_text(json.dumps(data,indent=2))
            print(flavor,'authenticated UI, chart assets, rejected foreign origin, and live forecast PASS',flush=True)
        finally: mobile_server.stop()

if __name__=='__main__':
    if len(sys.argv)>1: backend_check(sys.argv[1])
    else: math_check()
