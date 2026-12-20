"""Kronos sampling using the original model stages exported to ONNX.

Samples run sequentially to bound phone memory. They are averaged exactly as
in the official predictor; random-number streams are not PyTorch-identical.
"""
import threading
from pathlib import Path
import numpy as np
import pandas as pd

COLS=['open','high','low','close','volume','amount']
cancelled=threading.Event()
status={'busy':False,'message':'Ready'}

def check_cancel():
    if cancelled.is_set(): raise ValueError('Forecast cancelled.')

class Runtime:
    def __init__(self, model_dir=None):
        self.sessions={}
        self.model_dir=model_dir
        if model_dir is None:
            from java import jclass
            self.bridge=jclass('com.localforecast.mobile.OrtBridge')

    def run(self, stage, inputs):
        check_cancel()
        if self.model_dir is not None:
            import onnxruntime as ort
            if stage not in self.sessions:
                opt=ort.SessionOptions(); opt.intra_op_num_threads=2
                self.sessions[stage]=ort.InferenceSession(str(Path(self.model_dir)/(stage+'.onnx')),opt)
            return self.sessions[stage].run(None,inputs)
        values=[np.ascontiguousarray(v) for v in inputs.values()]
        output=self.bridge.run(stage,list(inputs),[v.tobytes() for v in values],
                               [list(v.shape) for v in values],[v.dtype==np.int64 for v in values])
        b,t=values[0].shape[:2]
        if stage=='encode': shapes=[(b,t),(b,t)]; dtype='<i8'
        elif stage=='decode': shapes=[(b,t,6)]; dtype='<f4'
        elif stage=='first': shapes=[(b,-1),(b,t,-1)]; dtype='<f4'
        else: shapes=[(b,-1)]; dtype='<f4'
        return [np.frombuffer(bytes(v),dtype=dtype).reshape(shape).copy() for v,shape in zip(output,shapes)]

def sample(logits, temperature, top_k, top_p, rng):
    v=np.array(logits[0]/temperature,dtype=np.float64)
    order=np.argsort(-v)
    if top_k>0:
        v[v<v[order[min(top_k,len(v))-1]]]=-np.inf
    elif top_p<1:
        p=np.exp(v[order]-np.max(v)); p/=p.sum()
        remove=np.cumsum(p)>top_p
        remove[1:]=remove[:-1].copy(); remove[0]=False
        v[order[remove]]=-np.inf
    p=np.exp(v-np.max(v)); p/=p.sum()
    return np.array([[rng.choice(len(p),p=p)]],dtype=np.int64)

def stamps(times):
    d=pd.DatetimeIndex(times)
    return np.array([d.minute,d.hour,d.weekday,d.day,d.month],dtype=np.float32).T[None]

class MobilePredictor:
    def __init__(self, model_dir=None, seed=None):
        self.runtime=Runtime(model_dir); self.rng=np.random.default_rng(seed)

    def predict(self,df,x_timestamp,y_timestamp,pred_len,T=1.,top_k=0,top_p=.9,sample_count=1,verbose=False):
        if not 1<=pred_len<=120 or len(y_timestamp)!=pred_len or not 1<=sample_count<=5:
            raise ValueError('Unsupported forecast size.')
        check_cancel()
        d=df.copy()
        if 'volume' not in d: d['volume']=0.; d['amount']=0.
        if 'amount' not in d: d['amount']=d.volume*d[COLS[:4]].mean(axis=1)
        x=d[COLS].to_numpy(dtype=np.float32)
        if len(x)>512 or not np.isfinite(x).all(): raise ValueError('Invalid model context.')
        mean=x.mean(axis=0); std=x.std(axis=0)
        x=np.clip((x-mean)/(std+1e-5),-5,5)[None]
        pre,post=self.runtime.run('encode',{'x':x})
        full_stamp=np.concatenate([stamps(x_timestamp),stamps(y_timestamp)],axis=1)
        results=[]
        for k in range(sample_count):
            a,b=pre.copy(),post.copy()
            for i in range(pred_len):
                check_cancel()
                status['message']=f'On-phone forecast: sample {k+1}/{sample_count}, candle {i+1}/{pred_len}. Keep this app open.'
                end=len(df)+i; start=max(0,end-512)
                logits,context=self.runtime.run('first',{'pre':a[:,-512:],'post':b[:,-512:],'stamp':full_stamp[:,start:end]})
                chosen=sample(logits,T,top_k,top_p,self.rng)
                second=self.runtime.run('second',{'context':context,'chosen':chosen})[0]
                a=np.concatenate([a,chosen],axis=1)
                b=np.concatenate([b,sample(second,T,top_k,top_p,self.rng)],axis=1)
            decoded=self.runtime.run('decode',{'pre':a[:,-512:],'post':b[:,-512:]})[0]
            results.append(decoded[0,-pred_len:])
        out=np.mean(results,axis=0)*(std+1e-5)+mean
        if not np.isfinite(out).all(): raise ValueError('The model returned invalid values. Please retry.')
        return pd.DataFrame(out,columns=COLS,index=y_timestamp)
