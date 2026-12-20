from pathlib import Path
import os, subprocess
root=Path(__file__).resolve().parent
env=os.environ.copy()
env['JAVA_HOME']=str(next((root/'tools').glob('jdk-*')))
env['ANDROID_HOME']=str(root/'tools/sdk')
env['ANDROID_AVD_HOME']=str(root/'emulator')
env['JAVA_TOOL_OPTIONS']='-Djdk.net.unixdomain.tmpdir="'+str(root/'tmp')+'"'
manager=root/'tools/sdk/cmdline-tools/latest/bin/sdkmanager.bat'
subprocess.run([str(manager),'--sdk_root='+str(root/'tools/sdk'),'emulator','system-images;android-30;default;x86_64'],
               input='y\n'*5,text=True,env=env,check=True)
avd=root/'tools/sdk/cmdline-tools/latest/bin/avdmanager.bat'
subprocess.run([str(avd),'create','avd','--name','ForecastTest','--package','system-images;android-30;default;x86_64','--force'],
               input='no\n',text=True,env=env,check=True)
print('Emulator prepared.')
