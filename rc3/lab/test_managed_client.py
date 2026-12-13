"""Exact pinned MCP client through Nginx, plus bounded synthetic negative tests.
Run inside the disposable systemd unit's private network as a non-root observer.
"""
import asyncio
import http.client
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from assert_contract import check_schema, check_result

HOST='127.0.0.1:18081'
URL='http://'+HOST+'/mcp'
BUILD='e'*32
CANARY='MAS_RC3_SYNTHETIC_9B1C'


def require(ok, label):
    if not ok: raise RuntimeError(label)


def check_context():
    require(os.getuid()!=0,'ROOT_FORBIDDEN')
    require({n for _,n in socket.if_nameindex()}=={'lo'},'PRIVATE_NETWORK_REQUIRED')
    require(importlib.metadata.version('mcp')=='1.30.0','SDK_PIN')


async def real_client():
    from mcp import ClientSession, types
    from mcp.client import streamable_http
    factory=getattr(streamable_http,'streamable_http_client',None) or getattr(streamable_http,'streamablehttp_client',None)
    require(factory is not None,'SDK_CLIENT_API_MISSING')
    print('MCP_CLIENT_API',factory.__name__,flush=True)
    check=unittest.TestCase()
    async with asyncio.timeout(15):
        async with factory(URL) as streams:
            read,write,_=streams
            async with ClientSession(read,write,client_info=types.Implementation(name='mas-rc3-ci-client',version='1')) as session:
                init=await session.initialize()
                require(bool(init.protocolVersion),'INIT_PROTOCOL')
                tools=(await session.list_tools()).tools
                require({t.name for t in tools}=={'mas_lab_health','mas_lab_cpl'},'TOOLS_CONTRACT')
                schemas={}
                for t in tools:
                    obj=t.model_dump(mode='json',by_alias=True,exclude_none=True)
                    require(obj['annotations']['readOnlyHint'] is True,'READ_ONLY')
                    require(not obj['inputSchema'].get('properties'),'INPUT_CONTRACT')
                    schemas[t.name]=check_schema(check,obj,BUILD)
                for name in ('mas_lab_health','mas_lab_cpl'):
                    result=(await session.call_tool(name,arguments={})).model_dump(mode='json',by_alias=True,exclude_none=True)
                    check_result(check,result,schemas[name],name,BUILD)
    print('RC3_REAL_MCP_CLIENT_PASS',flush=True)


def request(body, status, path='/mcp', extra=None):
    c=http.client.HTTPConnection('127.0.0.1',18081,timeout=5)
    headers={'Accept':'application/json, text/event-stream','Content-Type':'application/json','MCP-Protocol-Version':'2025-06-18'}
    headers.update(extra or {})
    try:
        c.request('POST',path,body,headers)
        r=c.getresponse();data=r.read(65537)
        require(len(data)<=65536 and r.status==status,'NEGATIVE_STATUS_'+str(r.status))
        require(CANARY.encode() not in data and CANARY not in repr(r.getheaders()),'CANARY_RESPONSE_LEAK')
    finally:c.close()


def negatives():
    raw=json.dumps({'jsonrpc':'2.0','id':8,'method':'tools/list'}).encode()
    request(raw,400,extra={'MCP-Protocol-Version':CANARY})
    request(raw,406,extra={'Accept':CANARY})
    request(raw,403,extra={'Origin':'https://example.invalid'})
    request(raw,421,extra={'Host':'bad.invalid'})
    request(raw,404,path='/mcp?x='+CANARY)
    request(b'{'+CANARY.encode(),400)
    request(json.dumps({'jsonrpc':'2.0','id':CANARY,'method':'tools/list'}),400)
    request(json.dumps({'jsonrpc':'2.0','id':9,'method':'tools/call','params':{'name':'mas_lab_cpl','arguments':{'unexpected':CANARY}}}),400)
    request(raw,200,extra={'X-Synthetic-Canary':CANARY})
    request(b'x'*8193,413)
    print('RC3_WIRE_NEGATIVES_PASS',flush=True)


def incomplete_headers():
    # Four simultaneous incomplete requests: no large traffic or real targets.
    sockets=[]
    try:
        for _ in range(4):
            s=socket.create_connection(('127.0.0.1',18081),timeout=4);sockets.append(s);s.sendall(b'POST /mcp HTTP/1.1\r\nHost: ')
        start=time.monotonic()
        for s in sockets:
            data=s.recv(4096)
            require(not data or b'408' in data,'SLOW_HEADER_STATUS')
        require(time.monotonic()-start<5,'SLOW_HEADER_TIME')
    finally:
        for s in sockets:s.close()
    print('RC3_INCOMPLETE_HEADERS_PASS',flush=True)


def duplicate_protocol():
    c=http.client.HTTPConnection('127.0.0.1',18081,timeout=5)
    raw=b'{"jsonrpc":"2.0","id":11,"method":"tools/list"}'
    try:
        c.putrequest('POST','/mcp');c.putheader('Content-Type','application/json');c.putheader('Accept','application/json, text/event-stream');c.putheader('MCP-Protocol-Version','2025-06-18');c.putheader('MCP-Protocol-Version',CANARY);c.putheader('Content-Length',str(len(raw)));c.endheaders(raw)
        response=c.getresponse();data=response.read(65537)
        require(response.status in (400,431),'DUPLICATE_HEADER_ACCEPTED')
        require(CANARY.encode() not in data,'CANARY_RESPONSE_LEAK')
    finally:c.close()
    print('RC3_DUPLICATE_PROTOCOL_PASS',flush=True)


def slow_body():
    with socket.create_connection(('127.0.0.1',18081),timeout=7) as s:
        s.sendall(b'POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:18081\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\nContent-Length: 100\r\n\r\n{')
        start=time.monotonic();raw=b''
        # Send below the idle timeout, but above the complete-body budget.
        s.settimeout(.3)
        while time.monotonic()-start<7:
            try:
                s.sendall(b' ');chunk=s.recv(4096)
                if not chunk:break
                raw+=chunk
                if b'\r\n' in raw:break
            except socket.timeout:continue
            except (BrokenPipeError,ConnectionResetError):break
        require(time.monotonic()-start<7,'SLOW_BODY_TOTAL_TIMEOUT')
        require(not raw or b'408' in raw or b'400' in raw,'SLOW_BODY_STATUS')
    request(b'{"jsonrpc":"2.0","id":12,"method":"tools/list"}',200)
    print('RC3_SLOW_BODY_RECOVERY_PASS',flush=True)


if __name__=='__main__':
    check_context()
    asyncio.run(real_client());negatives();duplicate_protocol();incomplete_headers();slow_body()
