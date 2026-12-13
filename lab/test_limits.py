import asyncio
import time
import os
import unittest
from unittest.mock import patch
import lab_core as core
from test_policy import P, CALL, encode

SCOPE={'type':'http','path':'/mcp','method':'POST','query_string':b'', 'headers':[(b'host',P.host.encode()),(b'content-type',b'application/json')]}

async def invoke(gate, receive=None, events=None):
    if events is None: events=[]
    async def default_receive(): return {'type':'http.request','body':encode(CALL),'more_body':False}
    async def send(msg): events.append(msg)
    await gate(SCOPE, receive or default_receive, send)
    return events[0]['status'] if events else None

async def ok(scope,receive,send):
    await receive()
    await send({'type':'http.response.start','status':200,'headers':[]})
    await send({'type':'http.response.body','body':b'ok'})

class Limits(unittest.IsolatedAsyncioTestCase):
    async def test_public_start_hard_disabled(self):
        from server import create_app
        env={'MAS_LAB_MODE':'public','MAS_LAB_HOST':'test.onrender.com','RENDER_EXTERNAL_HOSTNAME':'test.onrender.com','MAS_LAB_PUBLIC_APPROVAL':'PUBLIC_SYNTHETIC_ONLY_APPROVED','MAS_LAB_BUILD':'a'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+600)}
        with patch.dict(os.environ,env,clear=True):
            with self.assertRaisesRegex(RuntimeError,'PUBLIC_DEPLOYMENT_NO_GO'): create_app()
    async def test_rate_limit(self):
        g=core.Gate(ok,P)
        for _ in range(core.MAX_PER_MINUTE): self.assertEqual(await invoke(g),200)
        self.assertEqual(await invoke(g),429)
        self.assertEqual(len(g.arrivals),core.MAX_PER_MINUTE)
        self.assertEqual(g.inflight,0)
    async def test_rate_window_recovers(self):
        g=core.Gate(ok,P)
        g.arrivals.extend([time.monotonic()-61]*core.MAX_PER_MINUTE)
        self.assertEqual(await invoke(g),200)
        self.assertEqual(len(g.arrivals),1)
    async def test_concurrency(self):
        g=core.Gate(ok,P); release=asyncio.Event(); entered=asyncio.Event(); n=0
        async def receive():
            nonlocal n
            n+=1
            if n==core.MAX_CONCURRENT: entered.set()
            await release.wait()
            return {'type':'http.request','body':encode(CALL),'more_body':False}
        tasks=[asyncio.create_task(invoke(g,receive)) for _ in range(core.MAX_CONCURRENT)]
        try:
            await asyncio.wait_for(entered.wait(),1)
            self.assertEqual(await invoke(g),429)
        finally:
            release.set(); results=await asyncio.gather(*tasks)
        self.assertEqual(results,[200]*core.MAX_CONCURRENT)
        self.assertEqual(g.inflight,0)
        self.assertEqual(await invoke(g),200)
    async def test_body_timeout(self):
        g=core.Gate(ok,P)
        async def slow(): await asyncio.sleep(10)
        with patch.object(core,'BODY_TIMEOUT',.02): self.assertEqual(await invoke(g,slow),408)
        self.assertEqual(g.inflight,0)
        self.assertEqual(await invoke(g),200)
    async def test_app_timeout(self):
        async def slow(*args): await asyncio.sleep(10)
        g=core.Gate(slow,P)
        with patch.object(core,'APP_TIMEOUT',.02): self.assertEqual(await invoke(g),504)
        self.assertEqual(g.inflight,0)
    async def test_after_headers_timeout_no_double_response(self):
        async def slow(scope,receive,send):
            await send({'type':'http.response.start','status':200,'headers':[]})
            await asyncio.sleep(10)
        g=core.Gate(slow,P); events=[]
        with patch.object(core,'APP_TIMEOUT',.02):
            with self.assertRaises(TimeoutError): await invoke(g,events=events)
        self.assertEqual(len(events),1); self.assertEqual(g.inflight,0)
    async def test_disconnect_releases_slot(self):
        g=core.Gate(ok,P)
        async def disconnected(): return {'type':'http.disconnect'}
        self.assertIsNone(await invoke(g,disconnected)); self.assertEqual(g.inflight,0)
    async def test_expiry_during_body(self):
        g=core.Gate(ok,P)
        with patch.object(core.Policy,'active',side_effect=[True,False]):
            self.assertEqual(await invoke(g),410)
        self.assertEqual(g.inflight,0)
    async def test_chunked_oversize(self):
        g=core.Gate(ok,P)
        async def receive(): return {'type':'http.request','body':b'x'*4097,'more_body':True}
        self.assertEqual(await invoke(g,receive),413); self.assertEqual(g.inflight,0)

if __name__=='__main__': unittest.main(verbosity=2)
