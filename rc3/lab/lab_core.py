"""Synthetic-only contract and ingress policy; no network or filesystem operations."""
import asyncio
from collections import deque
import json
import re
import time
import threading
from dataclasses import dataclass, field

MAX_BODY = 8192
MAX_HEADER_BYTES = 8192
MAX_HEADERS = 64
MAX_CONCURRENT = 4
MAX_PER_MINUTE = 60
BODY_TIMEOUT = 5.0
APP_TIMEOUT = 10.0
SEND_TIMEOUT = 2.0
MAX_RESPONSE = 32768
PROTOCOLS = frozenset({'2025-03-26', '2025-06-18', '2025-11-25'})
TOOLS = frozenset({'mas_lab_health', 'mas_lab_cpl'})
METHODS = frozenset({'initialize', 'notifications/initialized', 'ping', 'tools/list', 'tools/call'})

def elapsed_clock():
    # Linux boottime includes suspend; local fallback is not deployment evidence.
    if hasattr(time, 'CLOCK_BOOTTIME'):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


class DeadlineReached(RuntimeError):
    pass


@dataclass(frozen=True)
class Policy:
    host: str
    build: str
    expires: int
    public: bool = False
    lease_end: float | None = None
    _elapsed_end: float = field(init=False, repr=False, compare=False)
    _last_wall: float = field(init=False, repr=False, compare=False)
    _last_elapsed: float = field(init=False, repr=False, compare=False)
    _expired: bool = field(init=False, default=False, repr=False, compare=False)
    _clock_lock: object = field(init=False, default_factory=threading.Lock, repr=False, compare=False)

    def __post_init__(self):
        wall, elapsed = time.time(), elapsed_clock()
        object.__setattr__(self, '_last_wall', wall)
        object.__setattr__(self, '_last_elapsed', elapsed)
        natural_end = elapsed + min(3600, max(0, self.expires - wall))
        if self.lease_end is not None:
            if not elapsed < self.lease_end <= elapsed + 3600:
                raise ValueError('LEASE_INVALID')
            natural_end = self.lease_end
        object.__setattr__(self, '_elapsed_end', natural_end)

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
        lease = env.get('MAS_LAB_LEASE_END_NS')
        if lease is not None and (mode != 'local' or not re.fullmatch(r'[0-9]{1,20}', lease)):
            raise ValueError('LEASE_INVALID')
        return cls(host, build, int(expiry), mode == 'public', int(lease)/1e9 if lease else None)

    def remaining(self, now=None):
        with self._clock_lock:
            wall, elapsed = (time.time() if now is None else now), elapsed_clock()
            if (self._expired or wall >= self.expires or elapsed >= self._elapsed_end
                    or wall < self._last_wall or elapsed < self._last_elapsed):
                object.__setattr__(self, '_expired', True)
                return 0.0
            object.__setattr__(self, '_last_wall', wall)
            object.__setattr__(self, '_last_elapsed', elapsed)
            return max(0.0, min(self.expires - wall, self._elapsed_end - elapsed))

    def active(self, now=None):
        return self.remaining(now) > 0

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
    elif 'id' not in req or type(req['id']) is not int or not -(2**53-1) <= req['id'] <= 2**53-1:
        raise ValueError('ID')
    params = req.get('params', {})
    if not isinstance(params, dict):
        raise ValueError('PARAMS')
    if method == 'initialize':
        # Local experiment: no arbitrary client text or capabilities reach the SDK.
        # External client compatibility must be assessed separately.
        if set(params) != {'protocolVersion', 'capabilities', 'clientInfo'}:
            raise ValueError('INIT_FIELDS')
        version = params.get('protocolVersion')
        if not isinstance(version, str) or version not in PROTOCOLS:
            raise ValueError('INIT_PROTOCOL')
        if params.get('capabilities', {}) != {}:
            raise ValueError('INIT_CAPABILITIES')
        info = params.get('clientInfo', {})
        if not isinstance(info, dict) or set(info) != {'name', 'version'} or any(not isinstance(v, str) or not v for v in info.values()):
            raise ValueError('INIT_CLIENT')
        req['params'] = {'protocolVersion': version, 'capabilities': {}, 'clientInfo': {'name':'mas-local-lab', 'version':'1'}}
    elif method == 'tools/call':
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
            # Fixed failure responses only. An expired managed lease must not start a new response.
            left = self.policy.remaining()
            if self.policy.lease_end is not None and left <= 0:
                raise DeadlineReached('LAB_EXPIRED')
            async with asyncio.timeout(min(SEND_TIMEOUT, left) if left > 0 else SEND_TIMEOUT):
                await send({'type':'http.response.start','status':status,'headers':[(b'content-type',b'text/plain'),(b'cache-control',b'no-store')]})
                await send({'type':'http.response.body','body':b'LAB_REQUEST_REFUSED'})
        # One ASGI event loop/one worker only. All increments before the first await.
        now = time.monotonic()
        while self.arrivals and self.arrivals[0] <= now - 60:
            self.arrivals.popleft()
        if self.inflight >= MAX_CONCURRENT or len(self.arrivals) >= MAX_PER_MINUTE:
            return await reject(429)
        self.arrivals.append(now)
        self.inflight += 1
        try:
            if not self.policy.active():
                return await reject(410)
            if scope.get('path') != '/mcp' or scope.get('raw_path', b'/mcp') != b'/mcp' or scope.get('query_string', b''):
                return await reject(404)
            if scope.get('method') != 'POST':
                return await reject(405)
            headers = scope.get('headers', [])
            if len(headers) > MAX_HEADERS or sum(len(k)+len(v)+4 for k,v in headers) > MAX_HEADER_BYTES:
                return await reject(431)
            def values(key): return [v for k,v in headers if k.lower() == key]
            if values(b'host') != [self.policy.host.encode()]:
                return await reject(421)
            origins = values(b'origin')
            if origins not in ([], [self.policy.origin.encode()]) or (self.policy.lease_end is not None and origins):
                return await reject(403)
            ct = values(b'content-type')
            if len(ct) != 1 or ct[0].split(b';')[0].strip().lower() != b'application/json':
                return await reject(415)
            if values(b'content-encoding'):
                return await reject(415)
            # Only checked, canonical protocol fields cross the SDK boundary.
            accepts = values(b'accept')
            if len(accepts) > 1 or (accepts and {v.strip() for v in accepts[0].lower().split(b',')} != {b'application/json', b'text/event-stream'}):
                return await reject(406)
            versions = values(b'mcp-protocol-version')
            if len(versions) > 1 or (versions and versions[0] not in {v.encode('ascii') for v in PROTOCOLS}):
                return await reject(400)
            if values(b'mcp-session-id') or len(values(b'content-length')) > 1:
                return await reject(400)
            clean = [(b'host', self.policy.host.encode()), (b'content-type', b'application/json'), (b'accept', b'application/json, text/event-stream')]
            if versions: clean.append((b'mcp-protocol-version', versions[0]))
            if origins: clean.append((b'origin', self.policy.origin.encode()))
            await self._process(dict(scope, headers=clean), receive, send, reject)
        finally:
            self.inflight -= 1

    async def _process(self, scope, receive, send, reject):
        body = bytearray()
        oversized = False
        try:
            async with asyncio.timeout(min(BODY_TIMEOUT, self.policy.remaining())):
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
            parsed = validate_body(bytes(body))
        except (ValueError, UnicodeError, RecursionError, TypeError):
            return await reject(400)
        if not self.policy.active():
            return await reject(410)
        # Sanitize the body and reconcile length for every accepted request.
        if parsed['method'] == 'initialize':
            versions = [v for k,v in scope['headers'] if k == b'mcp-protocol-version']
            if versions and versions != [parsed['params']['protocolVersion'].encode('ascii')]:
                return await reject(400)
            body = json.dumps(parsed, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        scope = dict(scope, headers=scope['headers'] + [(b'content-length',str(len(body)).encode('ascii'))])
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {'type':'http.request','body':bytes(body),'more_body':False}
            return await receive()
        # Bounded response assembly; never send partial successful status from SDK.
        response_start = None
        response_body = bytearray()
        finished = False
        async def collect(message):
            nonlocal response_start, finished
            if not self.policy.active():
                raise DeadlineReached('LAB_EXPIRED')
            if message['type'] == 'http.response.start' and response_start is None and not finished:
                response_start = message['status']
            elif message['type'] == 'http.response.body' and response_start is not None and not finished:
                chunk = message.get('body', b'')
                if len(response_body) + len(chunk) > MAX_RESPONSE:
                    raise ValueError('RESPONSE_LIMIT')
                response_body.extend(chunk)
                finished = not message.get('more_body', False)
            else:
                raise ValueError('RESPONSE_SEQUENCE')
        try:
            async with asyncio.timeout(min(APP_TIMEOUT, self.policy.remaining())):
                await self.app(scope, replay, collect)
        except DeadlineReached:
            return await reject(410)
        except TimeoutError:
            return await reject(504)
        except ValueError:
            return await reject(502)
        if not finished or response_start is None:
            return await reject(502)
        if not self.policy.active():
            return await reject(410)
        status = response_start
        if status not in (200, 202):
            return await reject(status if 400 <= status <= 599 else 502)
        if self.policy.lease_end is not None and status == 202 and (parsed['method'] != 'notifications/initialized' or response_body):
            return await reject(502)
        if self.policy.lease_end is not None and status == 200:
            # The managed profile is JSON-only; never forward a raw SDK error message.
            try:
                value = json.loads(response_body, object_pairs_hook=_pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('NONFINITE')))
                if (not isinstance(value, dict) or value.get('jsonrpc') != '2.0'
                        or 'id' not in parsed or type(value.get('id')) is not int
                        or value['id'] != parsed['id'] or ('error' in value) == ('result' in value)):
                    raise ValueError('RESPONSE_ENVELOPE')
                if 'error' in value:
                    response_body = bytearray(json.dumps({'jsonrpc':'2.0','id':parsed['id'],'error':{'code':-32603,'message':'LAB_REQUEST_REFUSED'}},separators=(',',':')).encode('ascii'))
            except (ValueError,TypeError,UnicodeError,RecursionError):
                return await reject(502)
        # Preserve only fixed response metadata; SDK errors never cross as raw text.
        content_type = b'application/json' if status == 200 else b'text/plain'
        headers = [(b'content-type',content_type),(b'cache-control',b'no-store'),(b'content-length',str(len(response_body)).encode('ascii'))]
        # Once the first send starts, any timeout must abort the transport; no second status.
        async with asyncio.timeout(min(SEND_TIMEOUT, self.policy.remaining())):
            await send({'type':'http.response.start','status':status,'headers':headers})
            if not self.policy.active():
                raise DeadlineReached('LAB_EXPIRED')
            await send({'type':'http.response.body','body':bytes(response_body)})
