"""One-click launcher: isolated Python dependencies, local Node runtime, then the workbench."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import venv
import webbrowser
import zipfile

ROOT=Path(__file__).resolve().parent.parent
PYTHON=ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
RUNTIME=ROOT/'.runtime'


def invoke(args, **kwargs):
    return subprocess.run([str(x) for x in args],check=True,cwd=ROOT,**kwargs)


def prepare_python():
    if sys.version_info<(3,11):raise RuntimeError('Please install Python 3.11 or newer, then double-click start.bat again.')
    if not PYTHON.is_file():
        print('[1/3] Creating the project Python environment...',flush=True)
        venv.EnvBuilder(with_pip=True).create(ROOT/'.venv')
    requirements=ROOT/'requirements.txt';stamp=ROOT/'.venv'/'.requirements.sha256'
    digest=hashlib.sha256(requirements.read_bytes()).hexdigest()
    ready=subprocess.run([str(PYTHON),'-c','import requests, PIL, imageio_ffmpeg'],capture_output=True).returncode==0
    if not ready or not stamp.exists() or stamp.read_text().strip()!=digest:
        print('[1/3] Installing Python dependencies (first launch needs Internet)...',flush=True)
        invoke([PYTHON,'-m','pip','install','--disable-pip-version-check','--timeout','60','--retries','2','--progress-bar','off','-r',requirements])
        stamp.write_text(digest,encoding='ascii')
    return PYTHON


def node_ok(path):
    try:
        r=subprocess.run([str(path),'--version'],capture_output=True,text=True,timeout=10)
        return r.returncode==0 and int(r.stdout.strip().lstrip('v').split('.')[0])>=20
    except (OSError,ValueError,subprocess.TimeoutExpired):return False


def download(url, target):
    if not url.startswith('https://nodejs.org/dist/'):raise RuntimeError('Unexpected runtime download URL')
    request=urllib.request.Request(url,headers={'User-Agent':'ai-manju-workbench-launcher'})
    with urllib.request.urlopen(request,timeout=90) as response,target.open('wb') as output:
        shutil.copyfileobj(response,output)


def safe_zip_extract(archive, target):
    boundary=target.resolve()
    for info in archive.infolist():
        destination=(target/info.filename).resolve()
        if not destination.is_relative_to(boundary):raise RuntimeError('Unsafe runtime archive path')
        if (info.external_attr>>16)&0o170000==0o120000:raise RuntimeError('Runtime archive contains a symbolic link')
    archive.extractall(target)


def prepare_node():
    installed=shutil.which('node')
    if installed and node_ok(installed):return Path(installed)
    for candidate in sorted(RUNTIME.glob('node-v*-win-*/node.exe'),reverse=True):
        if node_ok(candidate):return candidate
    if os.name!='nt':raise RuntimeError('Install Node.js 20 or newer before starting the workbench.')
    arch='arm64' if platform.machine().lower() in ('arm64','aarch64') else 'x64'
    print('[2/3] Downloading the official Node.js LTS portable runtime...',flush=True)
    RUNTIME.mkdir(exist_ok=True)
    request=urllib.request.Request('https://nodejs.org/dist/index.json',headers={'User-Agent':'ai-manju-workbench-launcher'})
    with urllib.request.urlopen(request,timeout=30) as response:releases=json.load(response)
    version=next(r['version'] for r in releases if r.get('lts') and f'win-{arch}-zip' in r.get('files',[]))
    if not re.fullmatch(r'v\d+\.\d+\.\d+',version):raise RuntimeError('Invalid Node.js release version')
    filename=f'node-{version}-win-{arch}.zip';base=f'https://nodejs.org/dist/{version}/'
    with tempfile.TemporaryDirectory(prefix='node-download-',dir=RUNTIME) as tmp:
        folder=Path(tmp);archive=folder/filename;checksums=folder/'SHASUMS256.txt'
        download(base+filename,archive);download(base+'SHASUMS256.txt',checksums)
        entries=[line.split() for line in checksums.read_text().splitlines()]
        expected=next((parts[0] for parts in entries if len(parts)==2 and parts[1].lstrip('*')==filename),None)
        actual=hashlib.sha256(archive.read_bytes()).hexdigest()
        if not expected or actual!=expected:raise RuntimeError('Node.js checksum verification failed; the download was not installed.')
        with zipfile.ZipFile(archive) as bundle:safe_zip_extract(bundle,RUNTIME)
    node=RUNTIME/f'node-{version}-win-{arch}'/'node.exe'
    if not node_ok(node):raise RuntimeError('Downloaded Node.js runtime could not start.')
    return node


def existing_service(url):
    try:
        with urllib.request.urlopen(url+'/api/projects',timeout=2) as response:data=json.load(response)
        return isinstance(data,dict) and data.get('ok') is True and isinstance(data.get('projects'),list)
    except (OSError,ValueError,urllib.error.URLError):return False


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--check',action='store_true',help='Prepare and verify dependencies without starting the server.')
    parser.add_argument('--port',type=int,default=8788)
    args=parser.parse_args(argv)
    if not 1024<=args.port<=65535:raise RuntimeError('Port must be between 1024 and 65535.')
    url=f'http://127.0.0.1:{args.port}'
    if not args.check and existing_service(url):
        print('Workbench is already running: '+url,flush=True)
        if not args.no_browser:webbrowser.open(url)
        return 0
    python=prepare_python();node=prepare_node()
    env={**os.environ,'PATH':str(node.parent)+os.pathsep+os.environ.get('PATH',''),'PORT':str(args.port),'PYTHONUTF8':'1'}
    invoke([python,'-c','import imageio_ffmpeg, pathlib; assert pathlib.Path(imageio_ffmpeg.get_ffmpeg_exe()).is_file()'])
    print('Python, Node.js and FFmpeg are ready.',flush=True)
    if args.check:return 0
    print('[3/3] Starting the workbench: '+url,flush=True)
    child=subprocess.Popen([str(python),str(ROOT/'server.py')],cwd=ROOT,env=env)
    try:
        for _ in range(80):
            if child.poll() is not None:raise RuntimeError('Server exited during startup. Check the messages above.')
            if existing_service(url):break
            time.sleep(.2)
        else:raise RuntimeError('Server startup timed out. Check whether the selected port is occupied.')
        if not args.no_browser:webbrowser.open(url)
        print('Keep this window open. Press Ctrl+C to stop the workbench.',flush=True)
        return child.wait()
    except KeyboardInterrupt:
        print('\nStopping the workbench...',flush=True)
        return 0
    finally:
        if child.poll() is None:
            child.terminate()
            try:child.wait(timeout=10)
            except subprocess.TimeoutExpired:child.kill();child.wait()


if __name__=='__main__':
    try:raise SystemExit(main())
    except (RuntimeError,OSError,ValueError,subprocess.CalledProcessError,urllib.error.URLError) as exc:
        print('\nStartup failed: '+str(exc)+'\nSee README.md and docs/USAGE.md for help.',file=sys.stderr)
        raise SystemExit(1)
