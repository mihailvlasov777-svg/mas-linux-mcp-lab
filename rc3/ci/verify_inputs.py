"""Verify exact source and public wheel sets before privileged staging on disposable CI."""
import hashlib,json,re,stat,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def require(ok, label):
    if not ok: raise ValueError(label)

def source():
    seen=set()
    for line in (ROOT/'SHA256SUMS.txt').read_text('ascii').splitlines():
        digest,name=line.split('  ',1)
        require(re.fullmatch(r'[a-f0-9]{64}',digest) and re.fullmatch(r'(lab|ingress|ci)/[A-Za-z0-9_.-]+',name) and name not in seen,'MANIFEST_FORMAT')
        p=ROOT/name
        require(not p.parent.is_symlink() and stat.S_ISREG(p.lstat().st_mode) and sha(p)==digest,'SOURCE_HASH:'+name)
        seen.add(name)
    actual=set()
    for p in ROOT.rglob('*'):
        require(not p.is_symlink(),'SOURCE_SYMLINK')
        if p.is_file(): actual.add(p.relative_to(ROOT).as_posix())
    require(actual==seen|{'SHA256SUMS.txt'},'SOURCE_SET')
    print('RC3_SOURCE_PINS_PASS',len(seen),flush=True)

def wheels(directory):
    rows=json.loads((ROOT/'lab/linux_pins.json').read_text('utf-8'))
    require(len(rows)==29 and len({r['name'] for r in rows})==29 and len({r['wheel'] for r in rows})==29,'WHEEL_COUNT')
    require((ROOT/'lab/requirements-linux.lock').read_text('ascii')==''.join(f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}\n" for r in rows),'LOCK_MISMATCH')
    require(directory.is_dir() and not directory.is_symlink(),'WHEEL_DIR')
    require({p.name for p in directory.iterdir()}=={r['wheel'] for r in rows},'WHEEL_SET')
    for row in rows:
        require(re.fullmatch(r'[A-Za-z0-9_.+-]+\.whl',row['wheel']) and re.fullmatch(r'[a-f0-9]{64}',row['sha256']),'WHEEL_FORMAT')
        p=directory/row['wheel'];require(stat.S_ISREG(p.lstat().st_mode) and sha(p)==row['sha256'],'WHEEL_HASH:'+row['name'])
    print('RC3_WHEEL_PINS_PASS',len(rows),flush=True)

if __name__=='__main__':
    source()
    if len(sys.argv)==2:wheels(Path(sys.argv[1]))
    elif len(sys.argv)!=1:raise ValueError('ARGUMENTS')
