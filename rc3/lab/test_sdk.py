"""Run only in a dedicated environment with reviewed hash-locked dependencies."""
import importlib.metadata
import os
import time
import unittest
from unittest.mock import patch
from assert_contract import check_schema, check_result

class SDKIntegration(unittest.TestCase):
    def test_sdk_roundtrip(self):
        self.assertEqual(importlib.metadata.version('mcp'), '1.30.0')
        from starlette.testclient import TestClient
        from server import create_app
        env = {'MAS_LAB_MODE':'local','MAS_LAB_HOST':'127.0.0.1:8765','MAS_LAB_BUILD':'b'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+600)}
        with patch.dict(os.environ,env,clear=False):
            app = create_app()
        with TestClient(app,base_url='http://127.0.0.1:8765') as client:
            headers={'Accept':'application/json, text/event-stream'}
            def rpc(method,params=None,i=1):
                body={'jsonrpc':'2.0','id':i,'method':method}
                if params is not None: body['params']=params
                r=client.post('/mcp',json=body,headers=headers)
                self.assertEqual(r.status_code,200,r.text)
                obj=r.json(); self.assertNotIn('error',obj); return obj['result']
            init=rpc('initialize',{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':'synthetic-test','version':'1'}})
            headers['MCP-Protocol-Version']=init['protocolVersion']
            r=client.post('/mcp',json={'jsonrpc':'2.0','method':'notifications/initialized'},headers=headers)
            self.assertEqual(r.status_code,202)
            tools=rpc('tools/list',i=2)['tools']
            self.assertEqual({t['name'] for t in tools},{'mas_lab_health','mas_lab_cpl'})
            schemas = {}
            for t in tools:
                self.assertTrue(t['annotations']['readOnlyHint'])
                self.assertFalse(t['inputSchema'].get('properties',{}))
                schemas[t['name']] = check_schema(self,t,'b'*32)
            for i,name in enumerate(('mas_lab_health','mas_lab_cpl'),3):
                out=rpc('tools/call',{'name':name,'arguments':{}},i)
                check_result(self,out,schemas[name],name,'b'*32)
            r=client.post('/mcp',json={'jsonrpc':'2.0','id':9,'method':'tools/call','params':{'name':'mas_lab_cpl','arguments':{'cost':1}}},headers=headers)
            self.assertEqual(r.status_code,400)

if __name__=='__main__': unittest.main(verbosity=2)
