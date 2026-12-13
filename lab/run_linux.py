"""Offline Linux lab only; never launches an externally reachable listener."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def ordinary(p, directory=False):
    mode = p.lstat().st_mode
    return stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode)

def verify_manifest(root):
    manifest = root/'SHA256SUMS.txt'
    require(ordinary(manifest), 'MANIFEST_TYPE')
    seen = set()
    for line in manifest.read_text('ascii').splitlines():
        h,n = line.split('  ',1)
        require(re.fullmatch(r'[a-f0-9]{64}',h) and re.fullmatch(r'[A-Za-z0-9_.-]+',n) and n not in {'.','..','SHA256SUMS.txt'} and n not in seen,'MANIFEST_FORMAT')
        require(ordinary(root/n) and sha(root/n)==h,'MANIFEST_HASH:'+n)
        seen.add(n)
    require({x.name for x in root.iterdir()}==seen|{'SHA256SUMS.txt'},'MANIFEST_SET')
    return len(seen)

def load_pins(root):
    rows=json.loads((root/'linux_pins.json').read_text('utf-8'))
    require(len(rows)==29 and len({r['name'] for r in rows})==29 and len({r['wheel'] for r in rows})==29,'PIN_COUNT')
    for r in rows:
        require(set(r)=={'name','version','wheel','sha256'} and re.fullmatch(r'[a-z0-9-]+',r['name']) and re.fullmatch(r'[A-Za-z0-9_.+!-]+',r['version']) and re.fullmatch(r'[A-Za-z0-9_.+-]+\.whl',r['wheel']) and re.fullmatch(r'[a-f0-9]{64}',r['sha256']), 'PIN_FORMAT')
    require('pywin32' not in {r['name'] for r in rows},'WINDOWS_PIN')
    require(lock_text(rows)==(root/'requirements-linux.lock').read_text('ascii'),'LOCK_MISMATCH')
    return rows

def lock_text(rows):
    return ''.join(f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}\n" for r in rows)

def verify_wheels(root, rows):
    require(ordinary(root,True),'WHEEL_DIR')
    require({p.name for p in root.iterdir()}=={r['wheel'] for r in rows},'WHEEL_SET')
    for r in rows:
        p=root/r['wheel']
        require(ordinary(p) and sha(p)==r['sha256'],'WHEEL_HASH:'+r['name'])
    return len(rows)

def runtime_check():
    require(sys.platform=='linux' and sys.version_info[:3]==(3,14,10) and platform.machine()=='x86_64' and platform.python_implementation()=='CPython', 'TARGET_RUNTIME_MISMATCH')
    require(os.confstr('CS_GNU_LIBC_VERSION')=='glibc 2.36','GLIBC_MISMATCH')
    require(os.getuid()!=0,'ROOT_FORBIDDEN')
    require({p.name for p in Path('/sys/class/net').iterdir()}=={'lo'},'NON_LOOPBACK_INTERFACE')
    require(os.environ.get('MAS_LAB_MODE','local')=='local','PUBLIC_FORBIDDEN')

def pip_args(py,work):
    return [str(py),'-I','-B','-m','pip','--isolated','--disable-pip-version-check','--no-input','--no-cache-dir','install','--no-index','--no-deps','--only-binary=:all:','--require-hashes','--no-compile','--find-links',str(work/'wheels'),'-r',str(work/'requirements-linux.lock')]

def run(stage,args,work,env,timeout):
    try:
        p=subprocess.run(args,cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout,check=False)
        print(json.dumps({'stage':stage,'exit':p.returncode,'result':'PASS' if p.returncode==0 else 'FAIL'}),flush=True)
        print(p.stdout.decode('utf-8','replace')[-16000:],flush=True)
        return p.returncode==0
    except (OSError,subprocess.TimeoutExpired) as e:
        print(json.dumps({'stage':stage,'result':'FAIL','reason':type(e).__name__}),flush=True)
        return False

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--wheels',required=True,type=Path);args=ap.parse_args()
    print('MANIFEST_PASS',verify_manifest(HERE),flush=True)
    runtime_check()
    print('LINUX_TARGET_PASS',flush=True)
    rows=load_pins(HERE)
    print('WHEEL_PINS_PASS',verify_wheels(args.wheels,rows),flush=True)
    with tempfile.TemporaryDirectory(prefix='MAS_H29L9_',dir='/tmp') as td:
        work=Path(td);(work/'wheels').mkdir();(work/'lab').mkdir();(work/'scratch').mkdir()
        for r in rows:shutil.copyfile(args.wheels/r['wheel'],work/'wheels'/r['wheel'])
        verify_wheels(work/'wheels',rows)
        shutil.copyfile(HERE/'requirements-linux.lock',work/'requirements-linux.lock')
        for name in ('server.py','lab_core.py','assert_contract.py','test_sdk.py','test_loopback.py','sdk_child.py','linux_pins.json','test_sdk_logging.py','test_policy.py','test_limits.py','test_ingress_delta.py','test_payload_hardening.py'):
            shutil.copyfile(HERE/name,work/'lab'/name)
            require(sha(HERE/name)==sha(work/'lab'/name),'COPY_HASH')
        env={'PATH':'/usr/local/bin:/usr/bin:/bin','HOME':str(work/'scratch'),'TMPDIR':str(work/'scratch'),'PIP_CONFIG_FILE':os.devnull,'LANG':'C.UTF-8','MAS_LAB_MODE':'local'}
        if not run('VENV',[sys.executable,'-I','-B','-m','venv',str(work/'venv')],work,env,120):return 3
        py=work/'venv/bin/python'
        if not run('INSTALL_OFFLINE',pip_args(py,work),work,env,240):return 4
        if not run('PIP_CHECK',[str(py),'-I','-B','-m','pip','--isolated','--disable-pip-version-check','check'],work,env,60):return 5
        for stage,mode in [('INVENTORY','inventory'),('SDK_TEST','sdk'),('LOOPBACK_TEST','loopback'),('SDK_LOGGING_TEST','logging'),('LOCAL_REGRESSION','regression')]:
            if not run(stage,[str(py),'-I','-B',str(work/'lab/sdk_child.py'),mode],work,env,90):return 6
    print(json.dumps({'verdict':'H29L12C_LINUX_SDK_PASS','packages':29,'sdk':'1.30.0','remote_mcp':'NOT_TESTED','external_deployment':'NO_GO','model_calls':0}),flush=True)
    return 0

if __name__=='__main__':
    try:sys.exit(main())
    except (OSError,ValueError,TypeError,KeyError) as e:
        print(json.dumps({'verdict':'H29L12C_BLOCKED','reason':str(e) if isinstance(e,ValueError) else type(e).__name__,'external_deployment':'NO_GO'}));sys.exit(2)
