"""Synthetic-only contract and ingress policy; no network or filesystem operations."""
import asyncio
from collections import deque
import json
import re
import time
from dataclasses import dataclass

MAX_BODY = 8192
MAX_CONCURRENT = 4
MAX_PER_MINUTE = 60
BODY_TIMEOUT = 5.0
APP_TIMEOUT = 10.0
TOOLS = frozenset({'mas_lab_health', 'mas_lab_cpl'})
METHODS = frozenset({'initialize', 'notifications/initialized', 'ping', 'tools/list', 'tools/call'})

@dataclass(frozen=True)
class Policy:
    host: str
    build: str
    expires: int
    public: bool = False

    @classmethod
    def from_env(cls, env, now=None):
        now = int(time.time()) if now is None else now
        mode = env.get('MAS_LAB_MODE', 'local')
        host = env.get('MAS_LAB_HOST', '')
        build = env.get('MAS_LAB_BUILD', '')
        expiry = env.get('MAS_LAB_EXPIRES_UNIX', '')
        if not re.fullmatch(r'[a-f0-9]{32}', build):
            raise ValueError('BUILD_INVALID')
        if not re.fullmatch(r'[0-9]{10}', expiry) or not now < int(expiry) <= now + 3600:
            raise ValueError('EXPIRY_INVALID')
        if mode == 'local':
            if not re.fullmatch(r'127\.0\.0\.1:[0-9]{1,5}', host) or not 1 <= int(host.split(':')[1]) <= 65535:
                raise ValueError('LOCAL_HOST_INVALID')
        elif mode == 'public':
            if env.get('MAS_LAB_PUBLIC_APPROVAL') != 'PUBLIC_SYNTHETIC_ONLY_APPROVED':
                raise ValueError('PUBLIC_NOT_APPROVED')
            if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com', host):
                raise ValueError('PUBLIC_HOST_INVALID')
            if env.get('RENDER_EXTERNAL_HOSTNAME') != host:
                raise ValueError('HOST_MISMATCH')
        else:
            raise ValueError('MODE_INVALID')
        return cls(host, build, int(expiry), mode == 'public')

    def active(self, now=None):
        return (time.time() if now is None else now) < self.expires

    @property
    def origin(self):
        return ('https://' if self.public else 'http://') + self.host


def health(policy):
    if not policy.active():
        raise ValueError('LAB_EXPIRED')
    return {'synthetic_only': True, 'production': 'NO_GO', 'model_calls': 0, 'build': policy.build}


def cpl(policy):
    return dict(health(policy), cost=100, leads=4, cpl=25.0)


def _pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('DUPLICATE_KEY')
        out[key] = value
    return out


def validate_body(raw):
    if len(raw) > MAX_BODY:
        raise ValueError('BODY_LIMIT')
    req = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                     parse_constant=lambda _: (_ for _ in ()).throw(ValueError('NONFINITE')))
    if not isinstance(req, dict) or req.get('jsonrpc') != '2.0' or set(req) - {'jsonrpc','id','method','params'}:
        raise ValueError('ENVELOPE')
    method = req.get('method')
    if not isinstance(method, str) or method not in METHODS:
        raise ValueError('METHOD')
    if method == 'notifications/initialized':
        if 'id' in req or req.get('params', {}) != {}:
            raise ValueError('NOTIFICATION')
    elif 'id' not in req or type(req['id']) not in (int, str):
        raise ValueError('ID')
    params = req.get('params', {})
    if not isinstance(params, dict):
        raise ValueError('PARAMS')
    if method == 'tools/call':
        name = params.get('name')
        if not isinstance(name, str) or name not in TOOLS or set(params) - {'name','arguments'} or params.get('arguments', {}) != {}:
            raise ValueError('TOOL_INPUT')
    elif method in {'tools/list', 'ping'} and params != {}:
        raise ValueError('PARAMS')
    return req


class Gate:
    """ASGI ingress wrapper. Not authentication, not an OS sandbox."""
    def __init__(self, app, policy):
        self.app, self.policy = app, policy
        self.inflight = 0
        self.arrivals = deque()

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            return await self.app(scope, receive, send)
        if scope['type'] != 'http':
            if scope['type'] == 'websocket':
                await send({'type':'websocket.close','code':1008})
            return
        async def reject(status):
            await send({'type':'http.response.start','status':status,'headers':[(b'content-type',b'text/plain'),(b'cache-control',b'no-store')]})
            await send({'type':'http.response.body','body':b'LAB_REQUEST_REFUSED'})
        if not self.policy.active():
            return await reject(410)
        if scope.get('path') != '/mcp' or scope.get('query_string', b''):
            return await reject(404)
        if scope.get('method') != 'POST':
            return await reject(405)
        headers = scope.get('headers', [])
        def values(key): return [v for k,v in headers if k.lower() == key]
        if values(b'host') != [self.policy.host.encode()]:
            return await reject(421)
        origins = values(b'origin')
        if origins not in ([], [self.policy.origin.encode()]):
            return await reject(403)
        ct = values(b'content-type')
        if len(ct) != 1 or ct[0].split(b';')[0].strip().lower() != b'application/json':
            return await reject(415)
        if values(b'content-encoding'):
            return await reject(415)
        # One ASGI event loop/one worker only. All increments before the first await.
        now = time.monotonic()
        while self.arrivals and self.arrivals[0] <= now - 60:
            self.arrivals.popleft()
        if self.inflight >= MAX_CONCURRENT or len(self.arrivals) >= MAX_PER_MINUTE:
            return await reject(429)
        self.arrivals.append(now)
        self.inflight += 1
        try:
            await self._process(scope, receive, send, reject)
        finally:
            self.inflight -= 1

    async def _process(self, scope, receive, send, reject):
        body = bytearray()
        oversized = False
        try:
            async with asyncio.timeout(BODY_TIMEOUT):
                while True:
                    msg = await receive()
                    if msg['type'] != 'http.request':
                        return
                    chunk = msg.get('body', b'')
                    if len(body) + len(chunk) > MAX_BODY:
                        oversized = True
                        break
                    body.extend(chunk)
                    if not msg.get('more_body', False):
                        break
        except TimeoutError:
            return await reject(408)
        if oversized:
            return await reject(413)
        try:
            validate_body(bytes(body))
        except (ValueError, UnicodeError, RecursionError, TypeError):
            return await reject(400)
        if not self.policy.active():
            return await reject(410)
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {'type':'http.request','body':bytes(body),'more_body':False}
            return await receive()
        started = False
        async def no_store(message):
            nonlocal started
            if message['type'] == 'http.response.start':
                started = True
                message = dict(message, headers=[(k,v) for k,v in message.get('headers',[]) if k.lower() != b'cache-control'] + [(b'cache-control',b'no-store')])
            await send(message)
        try:
            async with asyncio.timeout(APP_TIMEOUT):
                await self.app(scope, replay, no_store)
        except TimeoutError:
            if started:
                # ASGI server must terminate the incomplete response. Never send a second status.
                raise
            return await reject(504)
