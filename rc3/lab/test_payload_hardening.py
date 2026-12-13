"""Local ASGI stub tests only; not SDK logging or external compatibility evidence."""
import asyncio, json, unittest
from lab_core import validate_body, Gate
from test_policy import P, exchange, encode

CANARY='SYNTHETIC_CLIENT_TEXT_9F17'
INIT={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':CANARY,'version':CANARY}}}
class PayloadHardening(unittest.TestCase):
    def test_client_text_not_forwarded(self):
        status,calls,_=asyncio.run(exchange(encode(INIT)))
        self.assertEqual(status,200)
        self.assertNotIn(CANARY.encode(),calls[0]['body'])
        self.assertEqual(json.loads(calls[0]['body'])['params']['clientInfo'],{'name':'mas-local-lab','version':'1'})
    def test_string_id_rejected(self):
        status,calls,events=asyncio.run(exchange(encode(dict(INIT,id=CANARY))))
        self.assertEqual((status,calls),(400,[]));self.assertNotIn(CANARY.encode(),events[-1]['body'])
    def test_bool_id_rejected(self):
        with self.assertRaises(ValueError):validate_body(encode(dict(INIT,id=True)))
    def test_huge_id_rejected(self):
        with self.assertRaises(ValueError):validate_body(encode(dict(INIT,id=2**53)))
    def test_unknown_init_fields_rejected(self):
        with self.assertRaises(ValueError):validate_body(encode(dict(INIT,params=dict(INIT['params'],extra=CANARY))))
    def test_capabilities_rejected(self):
        with self.assertRaises(ValueError):validate_body(encode(dict(INIT,params=dict(INIT['params'],capabilities={'experimental':{CANARY:True}}))))
    def test_invalid_protocol_rejected(self):
        with self.assertRaises(ValueError):validate_body(encode(dict(INIT,params=dict(INIT['params'],protocolVersion=CANARY))))
    def test_content_length_reconciled(self):
        async def run():
            raw=encode(INIT);captured=[]
            async def app(scope,receive,send):
                b=(await receive())['body'];captured.append((scope,b))
                await send({'type':'http.response.start','status':200,'headers':[]});await send({'type':'http.response.body','body':b'ok'})
            async def receive():return {'type':'http.request','body':raw,'more_body':False}
            async def send(msg):pass
            await Gate(app,P)({'type':'http','path':'/mcp','method':'POST','headers':[(b'host',P.host.encode()),(b'content-type',b'application/json'),(b'content-length',str(len(raw)).encode())]},receive,send)
            self.assertEqual(len(captured),1)
            scope,b=captured[0];self.assertEqual([v for k,v in scope['headers'] if k==b'content-length'],[str(len(b)).encode()])
        asyncio.run(run())
