"""Local Workers request/response adapter for the shared UCReg account API.

Only the host-owned loopback ingress calls this adapter. Provider secrets stay
in the Worker; verified provider enrollment uses the same account ledger.
No native database access is involved.
"""
from collections import defaultdict, deque
from http.cookies import CookieError, SimpleCookie
import json
import re
import sqlite3
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

from cf.hosted.accounts import AccountError, Accounts
from cf.hosted.account_api import AccountAPI, JSON_ROUTES, MIGRATION_LIMIT, bootstrap_local, login
from cf.hosted.ucreg_core import COOKIE, SESSION_AGE, RegistryError, text_field, migrate
from cf.hosted.federation import FLOW_COOKIE, AGE, native_schema

MAX_BODY = 1024 * 1024


def body_limit(path):
    if path == '/bootstrap':
        return MIGRATION_LIMIT
    if path == '/api/v1/registry/bulk':
        # A bounded CSV is encoded as JSON internally; escaped characters can
        # expand up to sixfold. The shared CSV operation checks decoded bytes.
        return 6 * MAX_BODY + 4096
    return MAX_BODY
HEADER_NAMES = ('Authorization', 'Cookie', 'Content-Type', 'X-CSRF-Token', 'Origin', 'X-Cinter-Browser-Origin', 'X-Cinter-Native-Federation')
NATIVE_FLOW_COOKIE = 'cinterforge_native_auth_flow'


class AccountTransport:
    def __init__(self, transaction, *, federation=None):
        self.transaction = transaction
        self.api = AccountAPI(transaction)
        self.attempts = defaultdict(deque)
        self.federation = federation

    def rate(self, endpoint, maximum, seconds):
        # Local owner is the sole ingress. Hosted per-client/distributed rate
        # limiting must be accepted separately, never trust a client IP header.
        bucket = self.attempts[endpoint]
        now = time.monotonic()
        while bucket and bucket[0] <= now-seconds:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise RegistryError('Too many requests; try again later', 429)
        bucket.append(now)

    @staticmethod
    def result(data, status=200, *, token=None, clear=False):
        headers = {'Cache-Control': 'no-store', 'Content-Type': 'application/json; charset=utf-8',
                   'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'}
        if token is not None or clear:
            headers['Set-Cookie'] = (f'{COOKIE}={token or ""}; Path=/; HttpOnly; SameSite=Lax; '
                                     f'Max-Age={0 if clear else SESSION_AGE}')
        return {'status': status, 'body': json.dumps(data, ensure_ascii=False), 'headers': headers}

    async def dispatch_federation(self, method, target, headers, payload):
        # Native and browser ingress markers come only from authenticated host
        # adapters. The external browser never receives a native session.
        if headers.get("X-Cinter-Native-Federation") in ("client", "browser"):
            return await self.dispatch_native_federation(method, target, headers, payload)
        parts = urlsplit(target)
        if self.federation is None or headers.get('X-Cinter-Browser-Origin') != self.federation.origin:
            return self.dispatch(method, target, headers, payload)
        try:
            if len(payload.encode('utf-8')) > MAX_BODY or len(parts.query)>16384:
                raise RegistryError('Request too large',413)
            cookies = SimpleCookie()
            try:
                cookies.load(headers.get('Cookie',''))
            except CookieError:
                raise RegistryError('Invalid cookie',400) from None
            request = SimpleNamespace(host=urlsplit(self.federation.origin).netloc,
                headers=headers, cookies={k:v.value for k,v in cookies.items()})
            if method == 'GET' and parts.path == '/api/v1/auth/providers':
                return self.result(self.federation.provider_status(request))
            if method == 'POST' and parts.path == '/api/v1/auth/start':
                self.rate('federation-start',30,300)
                if headers.get('Content-Type','').split(';')[0].strip().lower() != 'application/json':
                    raise RegistryError('JSON request required',415)
                try:
                    body = json.loads(payload)
                except (ValueError,UnicodeError):
                    raise RegistryError('Invalid JSON') from None
                if not isinstance(body,dict):
                    raise RegistryError('JSON object required')
                url, browser = await self.federation.begin(request,body)
                response = self.result({'success':True,'url':url}, token=request.cookies[COOKIE] if body['mode']=='link' else None)
                flow_cookie = f'{FLOW_COOKIE}={browser}; Path=/api/v1/auth/; HttpOnly; SameSite=Lax; Max-Age={AGE}'
                if body['mode']=='link':
                    # Reissue any pre-cutover Strict cookie for the verified cross-site GET return.
                    response['flow_cookie'] = flow_cookie
                else:
                    response['headers']['Set-Cookie'] = flow_cookie
                return response
            if method == 'GET' and parts.path.startswith('/api/v1/auth/callback/'):
                self.rate('federation-callback',60,300)
                token = await self.federation.complete(request,parts.path.rsplit('/',1)[1],
                                                      parse_qsl(parts.query,keep_blank_values=True,max_num_fields=64))
                response = self.result({},303,token=token)
                response['headers']['Location'] = '/?account=1'
                # The browser-flow cookie is short lived and state is consumed
                # atomically. On login forward the session cookie plus expiry.
                response['flow_cookie'] = f'{FLOW_COOKIE}=; Path=/api/v1/auth/; HttpOnly; SameSite=Lax; Max-Age=0'
                return response
            raise RegistryError('Unsupported authorization route',404)
        except (RegistryError, AccountError) as exc:
            return self.result({'error':str(exc)},exc.status)
        except ValueError:
            return self.result({'error':'Invalid authorization response'},400)
        except sqlite3.IntegrityError:
            return self.result({'error':'Conflicting or invalid record'},409)

    async def dispatch_native_federation(self, method, target, headers, payload):
        """Transport only; the shared core owns durable handoff and identity."""
        marker = headers.get('X-Cinter-Native-Federation')
        parts = urlsplit(target)
        try:
            if self.federation is None or self.federation.origin != 'http://localhost:20380':
                raise RegistryError('Local browser federation is unavailable',503)
            if len(payload.encode('utf-8'))>MAX_BODY or len(parts.query)>16384:
                raise RegistryError('Request too large',413)
            cookies = SimpleCookie()
            try: cookies.load(headers.get('Cookie',''))
            except CookieError: raise RegistryError('Invalid cookie',400) from None
            request = SimpleNamespace(host=urlsplit(self.federation.origin).netloc,
                headers={**headers,'Origin':self.federation.origin},cookies={})
            route = (method,parts.path)
            if marker=='client':
                if parts.query: raise RegistryError('Invalid native authorization request')
                if COOKIE in cookies and re.fullmatch('[0-9a-f]{64}',cookies[COOKIE].value):
                    request.cookies[COOKIE] = cookies[COOKIE].value
                if route==('GET','/api/v1/auth/providers'):
                    return self.result(self.federation.provider_status(request))
                if method!='POST' or headers.get('Content-Type','').split(';')[0].strip().lower()!='application/json':
                    raise RegistryError('JSON request required',415)
                body = json.loads(payload)
                if not isinstance(body,dict): raise RegistryError('JSON object required')
                if route==('POST','/api/v1/auth/start'):
                    self.rate('native-federation-start',30,300)
                    return self.result(await self.federation.begin_native(request,body))
                if route==('POST','/api/v1/auth/native/claim'):
                    status,token = self.federation.claim_native(request,body.get('claim'),cancel=body.get('cancel',False))
                    return self.result({'status':status},token=token)
                if route==('POST','/api/v1/auth/native/java-observation'):
                    # Not in JSON_ROUTES: neither hosted/browser callers nor the
                    # native WebView can submit their own player name or UUID.
                    return self.result(self.api.observe_local_java(request,body))
                raise RegistryError('Unsupported native authorization route',404)
            if marker!='browser' or method!='GET':
                raise RegistryError('Unsupported native authorization route',404)
            pairs = parse_qsl(parts.query,keep_blank_values=True,max_num_fields=64)
            if route==('GET','/api/v1/auth/native/launch'):
                self.rate('native-federation-launch',60,300)
                if len(pairs)!=1 or pairs[0][0]!='ticket': raise RegistryError('Invalid authorization launch',401)
                url,proof = self.federation.launch_native(pairs[0][1])
                response = self.result({},303)
                response['headers']['Location'] = url
                response['headers']['Set-Cookie'] = f'{NATIVE_FLOW_COOKIE}={proof}; Path=/api/v1/auth/; HttpOnly; SameSite=Lax; Max-Age={AGE}'
                return response
            if parts.path.startswith('/api/v1/auth/callback/'):
                self.rate('native-federation-callback',60,300)
                # Ignore external browser UCReg sessions and private headers.
                request.cookies[FLOW_COOKIE] = cookies[NATIVE_FLOW_COOKIE].value if NATIVE_FLOW_COOKIE in cookies else ''
                await self.federation.complete(request,parts.path.rsplit('/',1)[1],pairs,native=True)
                response = self.result({'status':'complete'})
                response['headers']['Set-Cookie'] = f'{NATIVE_FLOW_COOKIE}=; Path=/api/v1/auth/; HttpOnly; SameSite=Lax; Max-Age=0'
                return response
            raise RegistryError('Unsupported native authorization route',404)
        except (RegistryError,AccountError) as exc:
            return self.result({'error':str(exc)},exc.status)
        except ValueError:
            return self.result({'error':'Invalid authorization request'},400)
        except sqlite3.IntegrityError:
            return self.result({'error':'Conflicting or invalid record'},409)

    def dispatch(self, method, target, headers, payload):
        try:
            if len(payload.encode('utf-8')) > body_limit(urlsplit(target).path):
                raise RegistryError('Request too large', 413)
            parts = urlsplit(target)
            cookies = SimpleCookie()
            try:
                cookies.load(headers.get('Cookie', ''))
            except CookieError:
                raise RegistryError('Invalid cookie', 400) from None
            request = SimpleNamespace(path=parts.path, query=dict(parse_qsl(parts.query, keep_blank_values=True)),
                cookies={key: morsel.value for key, morsel in cookies.items()}, headers=headers, remote='127.0.0.1')
            path = request.path
            route = (method, path)
            if route == ('GET', '/api/v1/auth/providers'):
                return self.result({'providers': []})
            if path.startswith(('/api/v1/auth/start', '/api/v1/auth/callback/')):
                raise RegistryError('Federated sign-in requires the configured browser origin', 503)
            if route not in JSON_ROUTES and route not in (('POST','/bootstrap'), ('POST','/api/v1/registry/bulk')):
                raise RegistryError('Unsupported UCReg API path or method', 404)
            body = None
            if method == 'POST':
                if headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
                    raise RegistryError('JSON request required', 415)
                try:
                    body = json.loads(payload)
                except (ValueError, UnicodeError):
                    raise RegistryError('Invalid JSON') from None
                if not isinstance(body, dict):
                    raise RegistryError('JSON object required')
            if path == '/bootstrap':
                created = bootstrap_local(self.transaction, body.get('email'), body.get('password'), body.get('snapshot'))
                # Upgrade only the active Worker store, never the read-only
                # legacy migration source. No schema writes on claim polling.
                def upgrade(db):
                    migrate(db)
                    native_schema(db)
                self.transaction(upgrade)
                return self.result({'created': created})
            if path == '/api/v1/auth/login':
                self.rate('login', 10, 300)
                email = text_field(body, 'email', required=True, maximum=254).lower()
                password = body.get('password')
                if not isinstance(password, str) or not 1 <= len(password) <= 1024:
                    raise RegistryError('Email & password required')
                token, csrf, role = login(self.transaction, email, password, request.cookies.get(COOKIE))
                return self.result({'success': True, 'role': role, 'csrf_token': csrf}, token=token)
            name = 'bulk' if path == '/api/v1/registry/bulk' else JSON_ROUTES[route]
            if name in ('search', 'check'):
                self.rate(name, 30, 60)
            if name in ('change_password', 'recover_account'):
                self.rate(name, 10, 300)
            result = getattr(self.api, name)(request, body)
            if name == 'recover_account':
                result, clear = result
            else:
                clear = name in ('logout', 'change_password')
            return self.result(result, clear=clear)
        except (RegistryError, AccountError) as exc:
            return self.result({'error': str(exc)}, exc.status)
        except sqlite3.IntegrityError:
            return self.result({'error': 'Conflicting or invalid record'}, 409)
