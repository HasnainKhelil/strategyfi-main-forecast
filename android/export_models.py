"""Export and numerically check the four Kronos stages for Android ONNX Runtime.

Run from the desktop project venv. This is build tooling, not an Android app.
"""
import json
import sys
from pathlib import Path
import numpy as np
import torch
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from model import Kronos, KronosTokenizer


class Encode(torch.nn.Module):
    def __init__(self, tokenizer):
        super().__init__(); self.tokenizer = tokenizer

    def forward(self, x):
        return tuple(self.tokenizer.encode(x, half=True))


class Decode(torch.nn.Module):
    def __init__(self, tokenizer):
        super().__init__(); self.tokenizer = tokenizer

    def forward(self, pre, post):
        # Arithmetic equivalent of bit extraction, supported by ONNX opset 17.
        t = self.tokenizer
        mask = 2 ** torch.arange(t.codebook_dim // 2, device=pre.device)
        a = torch.remainder(torch.div(pre.unsqueeze(-1), mask, rounding_mode='floor'), 2)
        b = torch.remainder(torch.div(post.unsqueeze(-1), mask, rounding_mode='floor'), 2)
        quantized = (torch.cat((a,b), dim=-1).float()*2-1) / (t.codebook_dim**0.5)
        z = t.post_quant_embed(quantized)
        for layer in t.decoder:
            z = layer(z)
        return t.head(z)


class First(torch.nn.Module):
    def __init__(self, model):
        super().__init__(); self.model = model

    def forward(self, pre, post, stamp):
        logits, context = self.model.decode_s1(pre, post, stamp)
        return logits[:, -1, :], context


class Second(torch.nn.Module):
    def __init__(self, model):
        super().__init__(); self.model = model

    def forward(self, context, chosen):
        return self.model.decode_s2(context, chosen)[:, -1, :]


def main():
    torch.set_num_threads(2)
    torch.manual_seed(42)
    output = ROOT / 'android' / 'models'
    output.mkdir(parents=True, exist_ok=True)
    tok = KronosTokenizer.from_pretrained('NeoQuasar/Kronos-Tokenizer-base', local_files_only=True).eval()
    model = Kronos.from_pretrained('NeoQuasar/Kronos-small', local_files_only=True).eval()
    x = torch.randn(1,40,6)
    pre,post = tok.encode(x,half=True)
    stamp = torch.tensor([[[0.,10.,1.,14.,10.]]*40])
    _,context = model.decode_s1(pre,post,stamp)
    chosen=pre[:,-1:]
    cases=[('encode',Encode(tok),(x,),['x'],['pre','post']),
           ('decode',Decode(tok),(pre,post),['pre','post'],['values']),
           ('first',First(model),(pre,post,stamp),['pre','post','stamp'],['logits','context']),
           ('second',Second(model),(context,chosen),['context','chosen'],['logits'])]
    report={}
    with torch.no_grad():
        for name,module,args,inputs,outputs in cases:
            module.eval()
            # Clear rotary caches so tracing records dynamic positional creation.
            for part in module.modules():
                if hasattr(part,'seq_len_cached'):
                    part.seq_len_cached=None
            axes={key:{0:'batch',1:'sequence'} for key in inputs if key!='chosen'}
            if 'chosen' in inputs: axes['chosen']={0:'batch'}
            for key in outputs:
                axes[key]={0:'batch'}
                if key!='logits': axes[key][1]='sequence'
            path=output/(name+'.onnx')
            torch.onnx.export(module,args,str(path),input_names=inputs,output_names=outputs,
                              dynamic_axes=axes,opset_version=17,dynamo=False)
            session=ort.InferenceSession(str(path),providers=['CPUExecutionProvider'])
            errors=[]
            for length in (17,40,80):
                a=tuple(v[:,:length] if v.shape[1]!=1 else v for v in args)
                if length>40:
                    a=tuple(v.repeat(1,2,*([1]*(v.ndim-2))) if v.shape[1]==40 else v for v in args)
                expected=module(*a)
                if isinstance(expected,torch.Tensor): expected=(expected,)
                actual=session.run(None,{k:v.detach().numpy() for k,v in zip(inputs,a)})
                for ref,val in zip(expected,actual):
                    np.testing.assert_allclose(val,ref.detach().numpy(),rtol=2e-3,atol=2e-4)
                    errors.append(float(np.max(np.abs(val-ref.detach().numpy()))))
            report[name]={'bytes':path.stat().st_size,'max_abs_error':max(errors),'lengths':[17,40,80]}
            print(name,report[name],flush=True)
            del session
    (output/'verification.json').write_text(json.dumps(report,indent=2),encoding='utf8')


if __name__=='__main__':
    main()
