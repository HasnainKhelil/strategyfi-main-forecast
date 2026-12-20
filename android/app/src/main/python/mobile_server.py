"""Authenticated loopback transport, never a public or PC-hosted server."""
import os, threading, secrets
from pathlib import Path
from flask import request, jsonify, abort
from werkzeug.serving import make_server
from mobile_predictor import cancelled, status

server=None
forecast_lock=threading.Lock()

MOBILE_UI='''<style>#mobile-status{position:sticky;top:0;z-index:999;background:#17283c;padding:10px;font:14px Arial;color:#d8e9ff}#mobile-cancel{margin-left:10px;padding:7px}</style>
<div id="mobile-status"><span id="mobile-message">Runs on this phone. Keep the app open while forecasting.</span><button id="mobile-cancel" hidden>Cancel forecast</button></div>
<script>
// Compatibility with older Android System WebView installations.
if(!Element.prototype.replaceChildren)Element.prototype.replaceChildren=function(...nodes){while(this.firstChild)this.removeChild(this.firstChild);this.append(...nodes);};
if(!Array.prototype.at)Object.defineProperty(Array.prototype,'at',{value:function(i){i=Math.trunc(i)||0;if(i<0)i+=this.length;return this[i];},configurable:true,writable:true});
setInterval(async()=>{try{let s=await(await fetch('/mobile/status')).json(); document.getElementById('mobile-message').textContent=s.message; document.getElementById('mobile-cancel').hidden=!s.busy; MobileFiles.busy(s.busy);}catch(e){}},1000);
document.getElementById('mobile-cancel').onclick=()=>fetch('/mobile/cancel',{method:'POST'});
document.addEventListener('click',async e=>{let a=e.target.closest('a');if(a&&a.download&&a.href.startsWith('blob:')){e.preventDefault();let b=await(await fetch(a.href)).blob();let r=new FileReader();r.onload=()=>MobileFiles.save(a.download,r.result.split(',')[1]);r.readAsDataURL(b);}},true);
// Existing export buttons create detached anchors; preserve their download content.
const originalClick=HTMLAnchorElement.prototype.click;
HTMLAnchorElement.prototype.click=function(){if(this.download&&this.href.startsWith('blob:')){let name=this.download;fetch(this.href).then(r=>r.blob()).then(b=>{let f=new FileReader();f.onload=()=>MobileFiles.save(name,f.result.split(',')[1]);f.readAsDataURL(b);});}else originalClick.call(this);};
</script>'''

def start(files_dir):
    global server
    os.environ['FORECAST_FILES']=files_dir
    import app_backend
    app=app_backend.app
    token=secrets.token_urlsafe(32)
    @app.before_request
    def authorize():
        if request.cookies.get('forecast_session')!=token: abort(403)
        origin=request.headers.get('Origin')
        if origin and origin!=request.host_url.rstrip('/'): abort(403)
        if request.path=='/api/forecast':
            if not forecast_lock.acquire(blocking=False): return jsonify(error='A forecast is already running.'),409
            request.mobile_forecast=True
            cancelled.clear(); status.update(busy=True,message='Fetching market data. Keep this app open.')
    @app.after_request
    def finish(response):
        if getattr(request,'mobile_forecast',False):
            status.update(busy=False,message='Ready. Forecast complete.' if response.status_code==200 else 'Forecast stopped. See the message below.')
            forecast_lock.release()
        if request.path=='/' and response.status_code==200:
            response.set_data(response.get_data(as_text=True).replace('<body>','<body>'+MOBILE_UI))
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response
    @app.get('/mobile/status')
    def progress(): return jsonify(status)
    @app.post('/mobile/cancel')
    def cancel():
        cancelled.set(); status['message']='Cancelling after the current calculation or data request…'
        return jsonify(ok=True)
    server=make_server('127.0.0.1',0,app,threaded=True)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return [str(server.server_port),token]

def stop():
    cancelled.set()
    if server: server.shutdown(); server.server_close()
