"""Additional local tests of RC3 gate; no SDK or external network needed."""
import asyncio
import json
import time
import unittest
from unittest.mock import patch
from lab_core import Gate, Policy, DeadlineReached, MAX_RESPONSE, validate_body
from test_policy import P, CALL, encode, exchange
from test_limits import SCOPE, invoke, ok

class RC3Policy(unittest.IsolatedAsyncioTestCase):
    async def test_header_allowlist(self):
        captured=[]
        async def app(scope,receive,send):
            captured.extend(scope['headers']); await ok(scope,receive,send)
        async def receive(): return {'type':'http.request','body':encode(CALL)}
        events=[]
        async def send(m): events.append(m)
        await Gate(app,P)(dict(SCOPE,headers=SCOPE['headers']+[(b'x-client',b'SYNTHETIC_CANARY'),(b'authorization',b'SYNTHETIC_CANARY')]),receive,send)
        self.assertEqual(events[0]['status'],200)
        self.assertEqual({k for k,v in captured},{b'host',b'content-type',b'accept',b'content-length'})
        self.assertNotIn(b'SYNTHETIC_CANARY',repr(captured).encode())
    async def test_bad_protocol_header(self):
        for extra in [[(b'mcp-protocol-version',b'SYNTHETIC_CANARY')],[(b'mcp-protocol-version',b'2025-06-18')]*2,[(b'mcp-session-id',b'x')]]:
            self.assertEqual((await asyncio.to_thread(lambda: asyncio.run(exchange(headers=SCOPE['headers']+extra))))[0],400)
    async def test_accept_header(self):
        self.assertEqual((await asyncio.to_thread(lambda: asyncio.run(exchange(headers=SCOPE['headers']+[(b'accept',b'SYNTHETIC_CANARY')]))))[0],406)
    async def test_missing_initialize_fields(self):
        with self.assertRaises(ValueError):
            validate_body(encode({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}}))
    async def test_response_bound(self):
        async def app(scope,receive,send):
            await receive(); await send({'type':'http.response.start','status':200,'headers':[]}); await send({'type':'http.response.body','body':b'x'*(MAX_RESPONSE+1)})
        self.assertEqual(await invoke(Gate(app,P)),502)
    async def test_sdk_error_metadata_not_forwarded(self):
        async def app(scope,receive,send):
            await receive(); await send({'type':'http.response.start','status':400,'headers':[(b'x-echo',b'CANARY')]}); await send({'type':'http.response.body','body':b'CANARY'})
        events=[]; self.assertEqual(await invoke(Gate(app,P),events=events),400); self.assertNotIn('CANARY',repr(events))
    async def test_blocking_send_aborts(self):
        events=[]
        async def receive(): return {'type':'http.request','body':encode(CALL)}
        async def send(m):
            events.append(m); await asyncio.sleep(10)
        with patch('lab_core.SEND_TIMEOUT',.02):
            with self.assertRaises(TimeoutError): await Gate(ok,P)(SCOPE,receive,send)
        self.assertEqual(len(events),1)
    async def test_managed_lease_deadline_sticky(self):
        with patch('lab_core.time.time',return_value=1000),patch('lab_core.elapsed_clock',return_value=10) as clock:
            p=Policy(P.host,P.build,1060,False,12)
            self.assertEqual(p.remaining(),2)
            clock.return_value=12
            self.assertFalse(p.active());clock.return_value=11;self.assertFalse(p.active())
            with self.assertRaises(DeadlineReached):await invoke(Gate(ok,p))
    async def test_lease_input_validation(self):
        env={'MAS_LAB_HOST':P.host,'MAS_LAB_BUILD':P.build,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+60),'MAS_LAB_LEASE_END_NS':'bad'}
        with self.assertRaises(ValueError):Policy.from_env(env)
    async def test_no_second_status_after_send_error(self):
        events=[]
        async def receive():return {'type':'http.request','body':encode(CALL)}
        async def send(m):
            events.append(m)
            if len(events)==2:raise ConnectionError('synthetic')
        with self.assertRaises(ConnectionError):await Gate(ok,P)(SCOPE,receive,send)
        self.assertEqual([m['type'] for m in events],['http.response.start','http.response.body'])

    async def test_managed_json_error_sanitized(self):
        p=Policy(P.host,P.build,int(time.time())+60,False, __import__('lab_core').elapsed_clock()+50)
        async def app(scope,receive,send):
            await receive(); await send({'type':'http.response.start','status':200,'headers':[]}); await send({'type':'http.response.body','body':b'{"jsonrpc":"2.0","id":1,"error":{"code":-1,"message":"CANARY"}}'})
        events=[]; self.assertEqual(await invoke(Gate(app,p),events=events),200)
        self.assertNotIn('CANARY',repr(events)); self.assertEqual(json.loads(events[-1]['body'])['error']['message'],'LAB_REQUEST_REFUSED')
    async def test_managed_wrong_response_id_refused(self):
        p=Policy(P.host,P.build,int(time.time())+60,False, __import__('lab_core').elapsed_clock()+50)
        async def app(scope,receive,send):
            await receive(); await send({'type':'http.response.start','status':200,'headers':[]}); await send({'type':'http.response.body','body':b'{"jsonrpc":"2.0","id":2,"result":{}}'})
        self.assertEqual(await invoke(Gate(app,p)),502)
    async def test_managed_same_origin_refused(self):
        p=Policy(P.host,P.build,int(time.time())+60,False, __import__('lab_core').elapsed_clock()+50)
        status,_,_=await asyncio.to_thread(lambda:asyncio.run(exchange(policy=p,headers=SCOPE['headers']+[(b'origin',p.origin.encode())])))
        self.assertEqual(status,403)

    async def test_managed_202_body_refused(self):
        p=Policy(P.host,P.build,int(time.time())+60,False, __import__('lab_core').elapsed_clock()+50)
        async def app(scope,receive,send):
            await receive(); await send({'type':'http.response.start','status':202,'headers':[]}); await send({'type':'http.response.body','body':b'CANARY'})
        self.assertEqual(await invoke(Gate(app,p)),502)
