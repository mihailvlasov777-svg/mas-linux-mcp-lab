"""Entrypoint in isolated venv. Check installed metadata before SDK tests."""
import importlib.metadata as md
import json
from pathlib import Path
import re
import sys
import unittest

root=Path(__file__).resolve().parent
sys.path.insert(0,str(root))
def norm(n):return re.sub(r'[-_.]+','-',n).lower()

def inventory():
    assert sys.prefix!=sys.base_prefix, 'VENV_REQUIRED'
    pins={norm(r['name']):r['version'] for r in json.loads((root/'linux_pins.json').read_text(encoding='utf-8'))}
    installed={}
    for d in md.distributions():
        name=norm(d.metadata['Name'])
        assert name not in installed,'DUPLICATE_DIST'
        installed[name]=d.version
        assert Path(d.locate_file('')).resolve().is_relative_to(Path(sys.prefix).resolve()), 'OUTSIDE_VENV'
    assert {k:v for k,v in installed.items() if k!='pip'}==pins, 'INSTALLED_PIN_MISMATCH'
    assert 'pip' in installed,'PIP_MISSING'
    print('INSTALLED_PINS_PASS',len(pins),flush=True)

if __name__=='__main__':
    inventory()
    mode=sys.argv[1]
    if mode=='inventory':sys.exit(0)
    mods={'sdk':['test_sdk'],'loopback':['test_loopback'],'logging':['test_sdk_logging'],'regression':['test_policy','test_limits','test_ingress_delta','test_payload_hardening','test_deadline','test_supervisor','test_rc3_policy','test_managed_stack']}[mode]
    suite=unittest.defaultTestLoader.loadTestsFromNames(mods)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun==(96 if mode=='regression' else 1) and not result.skipped else 1)
