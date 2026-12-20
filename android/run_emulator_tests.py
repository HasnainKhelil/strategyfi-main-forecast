from pathlib import Path
import subprocess, sys
root=Path(__file__).resolve().parent
adb=root/'tools/sdk/platform-tools/adb.exe'
def call(*args,timeout=360):
    return subprocess.run([str(adb),'-s','emulator-5554',*map(str,args)],capture_output=True,text=True,timeout=timeout,check=True).stdout
for flavor,suffix in [('general','main'),('psx','psx')]:
    if len(sys.argv)>1 and flavor!=sys.argv[1]: continue
    print('Installing and testing',flavor,flush=True)
    print(call('install','-r',root/f'app/build/outputs/apk/{flavor}/debug/app-{flavor}-debug.apk'),flush=True)
    print(call('install','-r',root/f'app/build/outputs/apk/androidTest/{flavor}/debug/app-{flavor}-debug-androidTest.apk'),flush=True)
    result=call('shell','am','instrument','-w','-e','waitForActivitiesToComplete','false',f'com.localforecast.mobile.{suffix}.test/androidx.test.runner.AndroidJUnitRunner')
    (root/(flavor+'-android-test.txt')).write_text(result,encoding='utf8')
    print(result,flush=True)
    if 'OK (1 test)' not in result: raise RuntimeError(flavor+' Android integration failed')
print('Selected Android integration tests passed.',flush=True)
