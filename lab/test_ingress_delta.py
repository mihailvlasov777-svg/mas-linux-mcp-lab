import asyncio, unittest
from unittest.mock import patch
from lab_core import Gate, MAX_PER_MINUTE, MAX_HEADERS, MAX_HEADER_BYTES, MAX_CONCURRENT
from test_limits import SCOPE, ok
from test_policy import P, CALL, encode

async def hit(gate, scope=None, send_hook=None):
    messages=[]
    async def receive(): return {'type':'http.request','body':encode(CALL),'more_body':False}
    async def send(message):
        messages.append(message)
        if send_hook: await send_hook(message)
    await gate(SCOPE if scope is None else scope, receive, send)
    return messages[0]['status']

class IngressDelta(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_requests_charge_budget(self):
        g=Gate(ok,P)
        for _ in range(MAX_PER_MINUTE): self.assertEqual(await hit(g,dict(SCOPE,path='/wrong')),404)
        self.assertEqual(await hit(g),429)
        self.assertEqual(g.inflight,0)
    async def test_bad_origin_charges_budget(self):
        g=Gate(ok,P)
        self.assertEqual(await hit(g,dict(SCOPE,headers=SCOPE['headers']+[(b'origin',b'https://invalid.example')])),403)
        self.assertEqual(len(g.arrivals),1)
    async def test_header_count_bound(self):
        g=Gate(ok,P)
        self.assertEqual(await hit(g,dict(SCOPE,headers=SCOPE['headers']+[(b'x-test',b'x')]*MAX_HEADERS)),431)
        self.assertEqual(g.inflight,0)
    async def test_header_bytes_bound(self):
        g=Gate(ok,P)
        self.assertEqual(await hit(g,dict(SCOPE,headers=SCOPE['headers']+[(b'x-test',b'x'*MAX_HEADER_BYTES)])),431)
        self.assertEqual(await hit(g),200)
    async def test_early_reject_holds_slot(self):
        g=Gate(ok,P); release=asyncio.Event(); entered=asyncio.Event(); n=0
        async def hold(message):
            nonlocal n
            if message['type']=='http.response.start':
                n+=1
                if n==MAX_CONCURRENT:entered.set()
                await release.wait()
        tasks=[asyncio.create_task(hit(g,dict(SCOPE,path='/wrong'),hold)) for _ in range(MAX_CONCURRENT)]
        try:
            await asyncio.wait_for(entered.wait(),1)
            self.assertEqual(await hit(g),429)
        finally:
            release.set(); self.assertEqual(await asyncio.gather(*tasks),[404]*MAX_CONCURRENT)
        self.assertEqual(g.inflight,0)
    async def test_send_error_releases_slot(self):
        g=Gate(ok,P)
        async def broken(message):raise ConnectionError('synthetic')
        with self.assertRaises(ConnectionError):await hit(g,dict(SCOPE,path='/wrong'),broken)
        self.assertEqual(g.inflight,0)
        self.assertEqual(await hit(g),200)
