from pathlib import Path
import secrets, subprocess
root=Path(__file__).resolve().parent
folder=root/'signing';folder.mkdir(exist_ok=True)
if not (folder/'release.jks').exists():
    import os
    if not os.environ.get('FORECAST_KEY_PASSWORD'):
        raise SystemExit('Set FORECAST_KEY_PASSWORD from your secret manager first.')
    exe=next((root/'tools').glob('jdk-*/bin/keytool.exe'))
    subprocess.run([str(exe),'-genkeypair','-keystore',str(folder/'release.jks'),'-storepass:env','FORECAST_KEY_PASSWORD',
                    '-keypass:env','FORECAST_KEY_PASSWORD','-alias','forecast','-keyalg','RSA','-keysize','3072',
                    '-validity','10000','-dname','CN=Local Forecast Apps','-storetype','JKS'],check=True)
print('Signing key ready. Keep android/signing private and backed up for future app updates.')
