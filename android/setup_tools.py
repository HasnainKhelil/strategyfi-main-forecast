"""Download the local Android build toolchain used by this project."""
from pathlib import Path
import concurrent.futures, hashlib, json, re, subprocess, os, zipfile
import requests

ROOT = Path(__file__).resolve().parent
DEST = ROOT / 'tools'
DEST.mkdir(exist_ok=True)

def download(url, path, sha=None):
    if not path.exists():
        print('Downloading', path.name, flush=True)
        with requests.get(url, stream=True, timeout=(30,120)) as r:
            r.raise_for_status()
            with path.open('wb') as f:
                for chunk in r.iter_content(1024*1024): f.write(chunk)
    if sha and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        raise ValueError('Checksum mismatch: '+str(path))
    return path

def java():
    data=requests.get('https://api.adoptium.net/v3/assets/latest/17/hotspot', params={'architecture':'x64','image_type':'jdk','os':'windows'},timeout=30).json()[0]
    p=data['binary']['package']
    path=download(p['link'], DEST/'jdk.zip', p['checksum'])
    if not list(DEST.glob('jdk-*/bin/java.exe')):
        zipfile.ZipFile(path).extractall(DEST)
    return next(DEST.glob('jdk-*/bin/java.exe')).parents[1]

def gradle():
    url='https://services.gradle.org/distributions/gradle-8.9-bin.zip'
    checksum=requests.get(url+'.sha256',timeout=30).text.strip()
    path=download(url,DEST/'gradle.zip',checksum)
    if not (DEST/'gradle-8.9/bin/gradle.bat').exists(): zipfile.ZipFile(path).extractall(DEST)

def sdk():
    page=requests.get('https://developer.android.com/studio',timeout=40).text
    urls=re.findall(r'https://dl\.google\.com/android/repository/commandlinetools-win-[^\s"<>]+?\.zip',page)
    url=urls[0] if urls else 'https://dl.google.com/android/repository/commandlinetools-win-13114758_latest.zip'
    path=download(url,DEST/'sdk.zip')
    target=DEST/'sdk/cmdline-tools/latest'
    if not (target/'bin/sdkmanager.bat').exists():
        target.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir(): continue
                relative=Path(*Path(info.filename).parts[1:])
                p=target/relative; p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(z.read(info))

with concurrent.futures.ThreadPoolExecutor(3) as pool:
    jobs=[pool.submit(f) for f in (java,gradle,sdk)]
    results=[job.result() for job in jobs]
env=os.environ.copy(); env['JAVA_HOME']=str(results[0])
manager=str(DEST/'sdk/cmdline-tools/latest/bin/sdkmanager.bat')
subprocess.run([manager,'--sdk_root='+str(DEST/'sdk'),'platforms;android-35','build-tools;35.0.0','platform-tools'],text=True,env=env,check=True)
print('Build tools ready.',flush=True)
