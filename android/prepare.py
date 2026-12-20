"""Copy approved desktop features into flavor-specific mobile source trees."""
from pathlib import Path
import re, shutil
ROOT=Path(__file__).resolve().parents[1]
ANDROID=ROOT/'android'
SRC=ANDROID/'app/src'
for flavor in ('general','psx'):
    out=SRC/flavor/'python'; out.mkdir(parents=True,exist_ok=True)
    source=ROOT if flavor=='general' else ROOT/'psx only'
    files=['master_inference.py','fundamental_fetch.py'] if flavor=='general' else ['psx_data.py','intraday.py','scs_data.py']
    for name in files:
        s=(source/name).read_text(encoding='utf8')
        if name=='psx_data.py':
            s=s.replace("CACHE = ROOT / 'data_cache'", "import os\nCACHE = Path(os.environ['FORECAST_FILES']) / 'data_cache'")
        s=s.replace("'ME'","'M'")
        (out/name).write_text(s,encoding='utf8')
    s=(source/('strategyfi_app.py' if flavor=='general' else 'app.py')).read_text(encoding='utf8')
    s=s.replace('from model import Kronos, KronosTokenizer, KronosPredictor','from mobile_predictor import MobilePredictor')
    s=re.sub(r'def get_predictor\(\):.*?\n    return predictor',
        'def get_predictor():\n    global predictor\n    if predictor is None:\n        from mobile_predictor import MobilePredictor\n        predictor = MobilePredictor()\n    return predictor',s,flags=re.S)
    s=s.replace("'ME'","'M'")
    if flavor=='general':
        s=s.replace('CACHE = os.path.join(ROOT, "data_cache")','CACHE = os.path.join(os.environ["FORECAST_FILES"], "data_cache")')
        s=s.replace('MAX_CANDLES = 300000','MAX_CANDLES = 2000')
        s=s.replace('load_context(os.path.join(ROOT, "fundamental_context.json"))','{"signals": []}')
        s=s.replace('print("MT5 connected." if MT5_OK else "MT5 not connected - only Binance will work.")','')
    (out/'app_backend.py').write_text(s,encoding='utf8')
    shutil.copytree(source/'templates',out/'templates',dirs_exist_ok=True)
    shutil.copytree(ROOT/'psx only/static',out/'static',dirs_exist_ok=True)
    if flavor=='general':
        page=out/'templates/master.html'; s=page.read_text(encoding='utf8')
        s=s.replace('<meta charset="utf-8">','<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">')
        s=s.replace('https://unpkg.com/lightweight-charts@4.1.0/dist/lightweight-charts.standalone.production.js','/static/lightweight-charts.js')
        s=s.replace('<option value="mt5">MT5 / Exness</option>','')
        s=s.replace('<header>', '<header><p>Phone edition · MT5/Exness requires Windows and is unavailable here. Internet is needed for prices.</p>')
        page.write_text(s,encoding='utf8')
assets=SRC/'main/assets'
(assets/'models').mkdir(parents=True,exist_ok=True)
for file in (ANDROID/'models').glob('*.onnx'): shutil.copy2(file,assets/'models'/file.name)
(assets/'licenses').mkdir(exist_ok=True)
shutil.copy2(ROOT/'LICENSES/KRONOS-MIT.txt',assets/'licenses/Kronos-MIT.txt')
shutil.copy2(ROOT/'psx only/static/CHART-LICENSE.txt',assets/'licenses/Chart-license.txt')
shutil.copy2(ROOT/'psx only/static/CHART-NOTICE.txt',assets/'licenses/Chart-notice.txt')
(ANDROID/'local.properties').write_text('sdk.dir='+str(ANDROID/'tools/sdk').replace('\\','/')+'\n',encoding='utf8')
print('Prepared both mobile source variants and bundled model assets.')
