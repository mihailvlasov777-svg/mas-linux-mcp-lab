"""Actual HTTP requests to one ephemeral loopback socket. Never a public server."""
import http.client
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch
from assert_contract import check_schema, check_result

class Loopback(unittest.TestCase):
    def test_wire_sdk(self):
        import uvicorn
        from server import create_app
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1',0));sock.listen(16)
            port=sock.getsockname()[1]
            host=f'127.0.0.1:{port}'
            env={'MAS_LAB_MODE':'local','MAS_LAB_HOST':host,'MAS_LAB_BUILD':'c'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+600)}
            with patch.dict(os.environ,env,clear=False): app=create_app()
            config=uvicorn.Config(app,host='127.0.0.1',port=port,workers=1,log_level='warning',access_log=False,proxy_headers=False,lifespan='on',timeout_graceful_shutdown=5)
            server=uvicorn.Server(config)
            errors=[]
            def serve():
                try:server.run(sockets=[sock])
                except BaseException as e: errors.append(type(e).__name__)
            thread=threading.Thread(target=serve,daemon=True);thread.start()
            try:
                until=time.monotonic()+10
                while not server.started and thread.is_alive() and time.monotonic()<until:time.sleep(.02)
                self.assertTrue(server.started,errors)
                headers={'Accept':'application/json, text/event-stream','Content-Type':'application/json'}
                def request(body, status=200,extra=None):
                    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=8)
                    try:
                        conn.request('POST','/mcp',json.dumps(body),headers=dict(headers,**(extra or {})))
                        r=conn.getresponse();raw=r.read();self.assertEqual(r.status,status,raw[:1000]);return json.loads(raw) if status==200 else None
                    finally:conn.close()
                def rpc(i,method,params=None):
                    b={'jsonrpc':'2.0','id':i,'method':method}
                    if params is not None:b['params']=params
                    value=request(b);self.assertEqual(value['id'],i);self.assertNotIn('error',value);return value['result']
                init=rpc(1,'initialize',{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'synthetic-wire','version':'1'}})
                headers['MCP-Protocol-Version']=init['protocolVersion']
                request({'jsonrpc':'2.0','method':'notifications/initialized'},202)
                tools=rpc(2,'tools/list')['tools'];self.assertEqual({t['name'] for t in tools},{'mas_lab_health','mas_lab_cpl'})
                schemas = {}
                for t in tools:
                    self.assertTrue(t['annotations']['readOnlyHint']);self.assertFalse(t['inputSchema'].get('properties',{}))
                    schemas[t['name']] = check_schema(self,t,'c'*32)
                for i,name in enumerate(('mas_lab_health','mas_lab_cpl'),3):
                    res=rpc(i,'tools/call',{'name':name,'arguments':{}})
                    check_result(self,res,schemas[name],name,'c'*32)
                request({'jsonrpc':'2.0','id':9,'method':'tools/call','params':{'name':'mas_lab_cpl','arguments':{'cost':1}}},400)
                request({'jsonrpc':'2.0','id':10,'method':'tools/call','params':{'name':'unknown','arguments':{}}},400)
                request({'jsonrpc':'2.0','id':11,'method':'tools/list'},403,{'Origin':'https://example.invalid'})
            finally:
                server.should_exit=True;thread.join(10)
                self.assertFalse(thread.is_alive(),'SERVER_SHUTDOWN_TIMEOUT')
            self.assertFalse(errors)
        # Do not rely on port reuse; verify the owned thread has ended.

if __name__=='__main__':unittest.main(verbosity=2)
