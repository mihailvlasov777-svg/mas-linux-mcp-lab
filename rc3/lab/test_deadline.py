import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from lab_core import Policy, Gate, DeadlineReached
from once_guard import claim_once, remaining
from test_limits import invoke

class DeadlineTests(unittest.IsolatedAsyncioTestCase):
    def policy(self):
        return Policy('127.0.0.1:8765','a'*32,1060)

    async def test_wall_rollback_sticky(self):
        with patch('lab_core.time.time',return_value=1000), patch('lab_core.elapsed_clock',return_value=10):
            p=self.policy(); self.assertTrue(p.active(1001)); self.assertFalse(p.active(1000)); self.assertFalse(p.active(1002))

    async def test_elapsed_expiry_sticky(self):
        with patch('lab_core.time.time',return_value=1000), patch('lab_core.elapsed_clock',return_value=10) as clock:
            p=self.policy(); clock.return_value=70; self.assertFalse(p.active()); clock.return_value=11; self.assertFalse(p.active())

    async def test_wall_expiry_sticky(self):
        with patch('lab_core.time.time',return_value=1000), patch('lab_core.elapsed_clock',return_value=10):
            p=self.policy(); self.assertFalse(p.active(1060)); self.assertFalse(p.active(1001))

    async def test_late_start_refused(self):
        events=[]
        with patch('lab_core.time.time',return_value=1000) as wall, patch('lab_core.elapsed_clock',return_value=10):
            p=self.policy()
            async def app(scope,receive,send):
                await receive(); wall.return_value=1060
                await send({'type':'http.response.start','status':200,'headers':[]})
            self.assertEqual(await invoke(Gate(app,p),events=events),410)
            self.assertEqual(len(events),2)

    async def test_late_body_aborted(self):
        events=[]
        with patch('lab_core.time.time',return_value=1000) as wall, patch('lab_core.elapsed_clock',return_value=10):
            p=self.policy()
            async def app(scope,receive,send):
                await receive(); await send({'type':'http.response.start','status':200,'headers':[]}); wall.return_value=1060
                await send({'type':'http.response.body','body':b'late'})
            self.assertEqual(await invoke(Gate(app,p),events=events),410)
            self.assertEqual(len(events),2)

class OnceTests(unittest.TestCase):
    def test_consumed_no_restart(self):
        with tempfile.TemporaryDirectory() as d:
            claim_once(d,'a'*32)
            with self.assertRaises(FileExistsError): claim_once(d,'a'*32)
            with self.assertRaises(FileExistsError): claim_once(d,'b'*32)
    def test_corrupt_marker_refused(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d,'consumed').write_bytes(b'')
            with self.assertRaises(FileExistsError): claim_once(d,'a'*32)
    def test_missing_dir_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError): claim_once(Path(d,'absent'),'a'*32)
    def test_insecure_dir_refused(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d).chmod(0o755)
            with self.assertRaises(PermissionError): claim_once(d,'a'*32)
    def test_symlink_dir_refused(self):
        with tempfile.TemporaryDirectory() as d:
            target=Path(d,'target');target.mkdir(mode=0o700); link=Path(d,'link');link.symlink_to(target,target_is_directory=True)
            with self.assertRaises(OSError): claim_once(link,'a'*32)
    def test_elapsed_bound(self): self.assertEqual(remaining(1060,1000,10,1001,70),0)
    def test_wall_bound(self): self.assertEqual(remaining(1060,1000,10,1060,11),0)
    def test_rollback_bound(self): self.assertEqual(remaining(1060,1000,10,999,11),0)
    def test_positive_bound(self): self.assertEqual(remaining(1060,1000,10,1005,20),50)

    def test_concurrent_claim_only_one(self):
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as d:
            def attempt(_):
                try: claim_once(d,'a'*32); return True
                except FileExistsError: return False
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(attempt,range(16))),1)

    def test_watchdog_kills_owned_direct_child(self):
        import subprocess, sys, time
        from once_guard import watch_child
        wall, elapsed = time.time(), time.clock_gettime(time.CLOCK_BOOTTIME)
        proc=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(30)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            self.assertEqual(watch_child(proc,wall+.25,wall,elapsed),'DEADLINE')
            self.assertIsNotNone(proc.poll())
            self.assertLess(time.clock_gettime(time.CLOCK_BOOTTIME)-elapsed,5)
        finally:
            if proc.poll() is None: proc.kill();proc.wait()

    def test_watchdog_clock_rollback_kills_child(self):
        import subprocess, sys, time
        from once_guard import watch_child
        wall, elapsed = time.time(), time.clock_gettime(time.CLOCK_BOOTTIME)
        proc=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(30)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            with patch('once_guard.time.time',return_value=wall-1):
                self.assertEqual(watch_child(proc,wall+60,wall,elapsed),'CLOCK_ROLLBACK')
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None: proc.kill();proc.wait()
