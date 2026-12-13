import asyncio
import json
import time
import unittest
from lab_core import Policy, Gate, health, cpl, validate_body, MAX_BODY

NOW = int(time.time())
BASE = {'MAS_LAB_HOST':'127.0.0.1:8765','MAS_LAB_BUILD':'a'*32,'MAS_LAB_EXPIRES_UNIX':str(NOW+1800)}
P = Policy.from_env(BASE)
CALL = {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'mas_lab_cpl','arguments':{}}}

def encode(x): return json.dumps(x).encode()

async def exchange(body=None, policy=P, path='/mcp', method='POST', headers=None, query=b''):
    events=[]
    calls=[]
    async def downstream(scope, receive, send):
        calls.append(await receive())
        await send({'type':'http.response.start','status':200,'headers':[]})
        await send({'type':'http.response.body','body':b'ok'})
    async def receive(): return {'type':'http.request','body':encode(CALL) if body is None else body,'more_body':False}
    async def send(msg): events.append(msg)
    scope={'type':'http','path':path,'method':method,'query_string':query,'headers':headers if headers is not None else [(b'host',policy.host.encode()),(b'content-type',b'application/json')]}
    await Gate(downstream,policy)(scope,receive,send)
    return events[0]['status'],calls,events

class PolicyTests(unittest.TestCase):
    def test_fixed_health(self): self.assertEqual(health(P),{'synthetic_only':True,'production':'NO_GO','model_calls':0,'build':'a'*32})
    def test_fixed_cpl(self): self.assertEqual(cpl(P)['cpl'],25.0)
    def test_missing_build(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_BUILD=''))
    def test_expired_config(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_EXPIRES_UNIX=str(NOW)))
    def test_overlong_config(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_EXPIRES_UNIX=str(NOW+3601)),NOW)
    def test_local_host_rejected(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_HOST='0.0.0.0:8000'))
    def test_public_needs_approval(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_MODE='public',MAS_LAB_HOST='test.onrender.com'))
    def test_public_host_must_match(self):
        with self.assertRaises(ValueError): Policy.from_env(dict(BASE,MAS_LAB_MODE='public',MAS_LAB_HOST='test.onrender.com',MAS_LAB_PUBLIC_APPROVAL='PUBLIC_SYNTHETIC_ONLY_APPROVED'))
    def test_public_valid(self):
        p=Policy.from_env(dict(BASE,MAS_LAB_MODE='public',MAS_LAB_HOST='test.onrender.com',RENDER_EXTERNAL_HOSTNAME='test.onrender.com',MAS_LAB_PUBLIC_APPROVAL='PUBLIC_SYNTHETIC_ONLY_APPROVED'))
        self.assertEqual(p.origin,'https://test.onrender.com')
    def test_expired_tool(self):
        with self.assertRaises(ValueError): health(Policy(P.host,P.build,NOW-1))
    def test_allowed_call(self): self.assertEqual(validate_body(encode(CALL)),CALL)
    def test_reject_unknown_tool(self):
        with self.assertRaises(ValueError): validate_body(encode(dict(CALL,params={'name':'shell'})))
    def test_reject_arguments(self):
        with self.assertRaises(ValueError): validate_body(encode(dict(CALL,params={'name':'mas_lab_cpl','arguments':{'path':'x'}})))
    def test_reject_duplicate(self):
        with self.assertRaises(ValueError): validate_body(b'{"jsonrpc":"2.0","id":1,"method":"ping","method":"tools/call"}')
    def test_reject_batch(self):
        with self.assertRaises(ValueError): validate_body(encode([CALL]))
    def test_reject_notification_call(self):
        with self.assertRaises(ValueError): validate_body(encode({k:v for k,v in CALL.items() if k!='id'}))
    def test_reject_resource(self):
        with self.assertRaises(ValueError): validate_body(encode(dict(CALL,method='resources/read')))
    def test_valid_init(self): self.assertEqual(validate_body(encode(dict(jsonrpc='2.0',id=1,method='initialize',params={'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'synthetic','version':'1'}})))['method'],'initialize')
    def test_gate_accept_and_replay(self):
        s,c,e=asyncio.run(exchange()); self.assertEqual(s,200); self.assertEqual(c[0]['body'],encode(CALL)); self.assertIn((b'cache-control',b'no-store'),e[0]['headers'])
    def denied(self, status, **kwargs):
        s,c,_=asyncio.run(exchange(**kwargs)); self.assertEqual((s,c),(status,[]))
    def test_gate_expiry(self): self.denied(410,policy=Policy(P.host,P.build,NOW-1))
    def test_gate_route(self): self.denied(404,path='/other')
    def test_gate_query(self): self.denied(404,query=b'x=1')
    def test_gate_method(self): self.denied(405,method='GET')
    def test_gate_host(self): self.denied(421,headers=[(b'host',b'evil'),(b'content-type',b'application/json')])
    def test_gate_origin(self): self.denied(403,headers=[(b'host',P.host.encode()),(b'origin',b'https://evil'),(b'content-type',b'application/json')])
    def test_gate_type(self): self.denied(415,headers=[(b'host',P.host.encode()),(b'content-type',b'text/plain')])
    def test_gate_size(self): self.denied(413,body=b'x'*(MAX_BODY+1))
    def test_gate_invalid(self): self.denied(400,body=b'not json')
    def test_gate_duplicate_host(self): self.denied(421,headers=[(b'host',P.host.encode()),(b'host',P.host.encode()),(b'content-type',b'application/json')])

if __name__=='__main__': unittest.main(verbosity=2)
