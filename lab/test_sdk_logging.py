"""Synthetic canaries only. Actual SDK/ASGI capture, not platform log proof."""
import contextlib
import io
import json
import logging
import os
import time
import unittest
from unittest.mock import patch

CANARY = 'MAS_SYNTHETIC_LOG_CANARY_71F30B'

class SDKLogging(unittest.TestCase):
    def test_sdk_logging_boundary(self):
        from starlette.testclient import TestClient
        from server import create_app
        env = {'MAS_LAB_MODE':'local','MAS_LAB_HOST':'127.0.0.1:8765','MAS_LAB_BUILD':'d'*32,'MAS_LAB_EXPIRES_UNIX':str(int(time.time())+600)}
        captured = io.StringIO()
        class Capture(logging.Handler):
            def emit(self, record):
                captured.write(self.format(record) + '\n')
        handler = Capture()
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler); root.setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
                with patch.dict(os.environ,env,clear=False): app=create_app()
                with TestClient(app,base_url='http://127.0.0.1:8765') as client:
                    headers={'Accept':'application/json, text/event-stream','Content-Type':'application/json'}
                    init={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18','capabilities':{},'clientInfo':{'name':CANARY,'version':CANARY}}}
                    r=client.post('/mcp',json=init,headers=headers)
                    self.assertEqual(r.status_code,200)
                    self.assertNotIn(CANARY,r.text)
                    self.assertNotIn('error',r.json())
                    headers['MCP-Protocol-Version']=r.json()['result']['protocolVersion']
                    r=client.post('/mcp',json={'jsonrpc':'2.0','method':'notifications/initialized'},headers=headers)
                    self.assertEqual(r.status_code,202)
                    for raw in (json.dumps(dict(init,id=CANARY)),json.dumps(dict(init,params=dict(init['params'],extra=CANARY))),'{'+CANARY):
                        r=client.post('/mcp',content=raw,headers=headers)
                        self.assertEqual(r.status_code,400)
                        self.assertNotIn(CANARY,r.text)
                    r=client.post('/mcp',json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'mas_lab_cpl','arguments':{}}},headers=headers)
                    self.assertEqual(r.status_code,200)
                    self.assertNotIn('error',r.json())
                    self.assertNotIn(CANARY,r.text)
            self.assertIn('mas_lab_cpl',captured.getvalue(),'CAPTURE_NOT_EXERCISED')
            self.assertTrue(CANARY not in captured.getvalue(),'CANARY_LOG_LEAK')
        finally:
            root.removeHandler(handler); root.setLevel(level); handler.close()
