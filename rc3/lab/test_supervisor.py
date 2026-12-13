import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from supervisor import launch

class SupervisorTests(unittest.TestCase):
    def env(self):return {'MAS_LAB_MODE':'local','MAS_LAB_HOST':'127.0.0.1:8765','MAS_LAB_BUILD':'d'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+20),'SECRET_TEST':'never-forward'}
    def test_public_refused_before_claim(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):launch(dict(self.env(),MAS_LAB_MODE='public'),d)
            self.assertFalse(Path(d,'consumed').exists())
    def test_root_refused(self):
        with patch('supervisor.os.geteuid',return_value=0):
            with self.assertRaises(RuntimeError):launch(self.env(),'/unused')
    def test_claim_before_spawn_and_env(self):
        with tempfile.TemporaryDirectory() as d:
            real=subprocess.Popen
            def spawn(args,**kw):
                self.assertTrue(Path(d,'consumed').exists());self.assertNotIn('SECRET_TEST',kw['env'])
                self.assertEqual(Path(args[-1]).name,'serve_local.py');self.assertEqual(kw['env']['MAS_LAB_HOST'],'127.0.0.1:8765')
                return real([sys.executable,'-I','-c','pass'],**kw)
            with patch('supervisor.subprocess.Popen',side_effect=spawn) as mock:
                self.assertEqual(launch(self.env(),d),'CHILD_EXIT')
                with self.assertRaises(FileExistsError):launch(self.env(),d)
                self.assertEqual(mock.call_count,1)
    def test_spawn_failure_consumes(self):
        with tempfile.TemporaryDirectory() as d,patch('supervisor.subprocess.Popen',side_effect=OSError):
            with self.assertRaises(OSError):launch(self.env(),d)
            self.assertTrue(Path(d,'consumed').exists())
    def test_stop_kills_direct_child(self):
        with tempfile.TemporaryDirectory() as d:
            real=subprocess.Popen; children=[]
            def spawn(args,**kw):
                p=real([sys.executable,'-I','-c','import time;time.sleep(30)'],**kw);children.append(p)
                os.kill(os.getpid(),signal.SIGTERM);return p
            try:
                with patch('supervisor.subprocess.Popen',side_effect=spawn):self.assertEqual(launch(self.env(),d),'STOP_REQUESTED')
                self.assertIsNotNone(children[0].poll())
            finally:
                for p in children:
                    if p.poll() is None:p.kill();p.wait()
