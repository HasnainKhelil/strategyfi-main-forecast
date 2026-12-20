from pathlib import Path
import subprocess,time,json
root=Path(__file__).resolve().parent
adb=root/'tools/sdk/platform-tools/adb.exe'
def run(*args):return subprocess.run([str(adb),'-s','emulator-5554',*args],capture_output=True,check=True).stdout
for suffix in ['psx','main']:
    run('shell','am','start','-n',f'com.localforecast.mobile.{suffix}/com.localforecast.mobile.MainActivity')
    for attempt in range(45):
        time.sleep(2)
        run('shell','uiautomator','dump','/sdcard/forecast-view.xml')
        if b'android.webkit.WebView' in run('exec-out','cat','/sdcard/forecast-view.xml'):
            time.sleep(3)
            break
    else: raise RuntimeError('Screen did not become ready: '+suffix)
    (root/(suffix+'-preview.png')).write_bytes(run('exec-out','screencap','-p'))
    print('Captured',suffix,flush=True)
run('shell','input','keyevent','3')
time.sleep(35)
result={}
for suffix in ['main','psx']:
    p=subprocess.run([str(adb),'-s','emulator-5554','shell','pidof',f'com.localforecast.mobile.{suffix}'],capture_output=True,text=True)
    result[suffix]={'stopped_after_background':not bool(p.stdout.strip())}
    assert result[suffix]['stopped_after_background'],p.stdout
(root/'lifecycle-verification.json').write_text(json.dumps(result,indent=2))
print(result,flush=True)
