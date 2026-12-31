"""Workers request/response adapters for the shared UCReg account API.

Local ingress requires its host-owned token; hosted staging validates its
fixed HTTPS origin and session policy. Provider secrets stay in the Worker.
No native database access is involved.
"""
from collections import defaultdict, deque
from http.cookies import CookieError, SimpleCookie
import json
import hashlib
import ipaddress
import re
import sqlite3
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit, unquote

from cf.hosted.accounts import AccountError, Accounts
from cf.hosted.account_api import AccountAPI, JSON_ROUTES, MIGRATION_LIMIT, bootstrap_local, login, enroll_with_password
from cf.hosted.ucreg_core import COOKIE, SESSION_AGE, RegistryError, text_field, migrate, staging_mode, production_mode, digest
from cf.hosted.federation import FLOW_COOKIE, AGE, native_schema
from cf.hosted.commerce import CHECKOUT, WEBHOOK, CANCEL

MAX_BODY = 1024 * 1024
MAX_ASSET_BYTES = 25 * 1024 * 1024


def body_limit(path):
    if path == '/api/v1/auth/signup':
        return 16384
    if path == '/bootstrap':
        return MIGRATION_LIMIT
    if path == '/api/v1/registry/bulk':
        # A bounded CSV is encoded as JSON internally; escaped characters can
        # expand up to sixfold. The shared CSV operation checks decoded bytes.
        return 6 * MAX_BODY + 4096
    return MAX_BODY
HEADER_NAMES = ('Authorization', 'Cookie', 'Content-Type', 'X-CSRF-Token', 'Origin', 'X-Cinter-Browser-Origin', 'X-Cinter-Native-Federation', 'Stripe-Signature')
STAGING_ORIGIN = "https://staging.ucreg.io"
PRODUCTION_ORIGIN = "https://ucreg.io"
NATIVE_FLOW_COOKIE = 'cinterforge_native_auth_flow'
COMPANION_RETURN = 'cinterforge-companion://account/return'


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

    async def dispatch_native_federation(self, method, target, headers, payload, *, hosted=False):
        """Transport only; the shared core owns durable handoff and identity."""
        marker = headers.get('X-Cinter-Native-Federation')
        parts = urlsplit(target)
        try:
            if self.federation is None or self.federation.origin not in ((STAGING_ORIGIN, PRODUCTION_ORIGIN) if hosted else ('http://localhost:20380',)):
                raise RegistryError('Native browser federation is unavailable',503)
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
                if route==('POST','/api/v1/auth/native/start' if hosted else '/api/v1/auth/start'):
                    if hosted and body.get('invitation'):
                        raise RegistryError('Create invited accounts on the UCReg website first',403)
                    self.rate('native-federation-start',30,300)
                    return self.result(await self.federation.begin_native(request,body))
                if hosted and route==('POST','/api/v1/auth/native/discord/session'):
                    return self.result(await self.federation.discord_session(request))
                if hosted and route==('POST','/api/v1/auth/native/apple/start'):
                    return self.result(await self.federation.begin_apple_device(request,body))
                if hosted and route==('POST','/api/v1/auth/native/apple/complete'):
                    status,token = await self.federation.complete_apple_device(request,body)
                    return self.result({'status':status},token=token)
                if route==('POST','/api/v1/auth/native/claim'):
                    status,token = self.federation.claim_native(request,body.get('claim'),cancel=body.get('cancel',False))
                    return self.result({'status':status},token=token)
                if not hosted and route==('POST','/api/v1/auth/native/java-observation'):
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
                state = dict(pairs).get('state','')
                client = self.transaction(lambda db: db.execute('SELECT client FROM native_federation_handoffs WHERE state=?',(digest(state),)).fetchone())
                companion_return = hosted and client is not None and client[0] == 'companion'
                try:
                    await self.federation.complete(request,parts.path.rsplit('/',1)[1],pairs,native=True)
                except RegistryError:
                    # Hosted callbacks have already matched the browser proof.
                    # The claim, not the browser, delivers the saved failure.
                    if not hosted:
                        raise
                response = self.result({} if companion_return else {'status':'complete','message':'Return to CinterForge to continue.'}, 303 if companion_return else 200)
                if companion_return:
                    response['headers']['Location'] = COMPANION_RETURN
                response['headers']['Set-Cookie'] = f'{NATIVE_FLOW_COOKIE}=; Path=/api/v1/auth/; HttpOnly; SameSite=Lax; Max-Age=0'
                return response
            raise RegistryError('Unsupported native authorization route',404)
        except (RegistryError,AccountError) as exc:
            return self.result({'error':str(exc)},exc.status)
        except ValueError:
            return self.result({'error':'Invalid authorization request'},400)
        except sqlite3.IntegrityError:
            return self.result({'error':'Conflicting or invalid record'},409)

    def dispatch(self, method, target, headers, payload, *, hosted_enrollment=False):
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
            enrollment = hosted_enrollment and route == ('POST','/api/v1/auth/signup')
            if not enrollment and route not in JSON_ROUTES and route not in (('POST','/bootstrap'), ('POST','/api/v1/registry/bulk')):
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
            if enrollment:
                token, csrf, role = enroll_with_password(self.transaction, request, body)
                return self.result({'success': True, 'role': role, 'csrf_token': csrf}, token=token)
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


# Only the reviewed HTTPS account endpoints are admitted. Local bootstrap,
# native Java observation and private host markers remain unavailable.
# Companion handoff requires the same origin, one-use ticket and separate claim.
STAGING_NATIVE = frozenset({('POST', '/api/v1/auth/native/discord/session'),
                            ('POST', '/api/v1/auth/native/apple/start'),
                            ('POST', '/api/v1/auth/native/apple/complete'),
                            ('POST', '/api/v1/auth/native/start'),
                            ('POST', '/api/v1/auth/native/claim'),
                            ('GET', '/api/v1/auth/native/launch')})
STAGING_PUBLIC = frozenset({('GET', '/api/v1/auth/providers'),
                            ('POST', '/api/v1/auth/login'),
                            ('POST', '/api/v1/auth/signup'),
                            ('POST', '/api/v1/auth/start')})
STAGING_ROUTES = frozenset(JSON_ROUTES) | STAGING_PUBLIC | STAGING_NATIVE | {('POST', '/api/v1/registry/bulk')}


def staging_request(method, url, headers, *, origin=STAGING_ORIGIN):
    """Validate the actual HTTPS request, not client-supplied ingress markers.

    Return the canonical target and only the public HTTP header allowlist.
    Cloudflare's outer Worker is the sole caller of the staging DO.
    """
    parts = urlsplit(url)
    if (parts.scheme != 'https' or parts.netloc != urlsplit(origin).netloc
            or parts.fragment or len(parts.query) > 16384):
        raise RegistryError('Not found', 404)
    path = parts.path
    if path == WEBHOOK and method == 'POST' and origin == STAGING_ORIGIN and not parts.query:
        # Only the signed provider payload can authorize this endpoint. Do not
        # copy browser cookies, CSRF or native ingress markers to it.
        if headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
            raise RegistryError('JSON request required', 415)
        if not headers.get('Stripe-Signature'):
            raise RegistryError('Missing webhook signature', 400)
        return path, {'Stripe-Signature': headers['Stripe-Signature']}
    checkout = method == 'POST' and origin == STAGING_ORIGIN and path in (CHECKOUT, CANCEL)
    callback = (method == 'GET' and path.startswith('/api/v1/auth/callback/')
                and path.rsplit('/', 1)[-1] in ('apple', 'cloudflare', 'discord', 'microsoft', 'steam', 'google')
                and path.count('/') == 5)
    if (method, path) not in STAGING_ROUTES and not callback and not checkout:
        raise RegistryError('Not found', 404)
    if method == 'POST' and (headers.get('Origin') != origin or parts.query):
        raise RegistryError('Same-origin JSON request required', 403)
    if method == 'POST' and headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
        raise RegistryError('JSON request required', 415)
    # Ignore externally supplied X-Cinter-* headers and reject bearer tokens.
    # The account session cookie is the canonical hosted credential.
    if headers.get('Authorization') is not None:
        raise RegistryError('Staging requires an approved tester session', 403)
    clean = {name: headers[name] for name in ('Cookie', 'Content-Type', 'Origin', 'X-CSRF-Token')
             if headers.get(name) is not None}
    clean['X-Cinter-Browser-Origin'] = origin
    return path + ('?' + parts.query if parts.query else ''), clean


# Only the login shell and reviewed boot assets are public. All staging
# workspaces and Registry data require an approved session. Unknown API paths
# never fall through to the asset service.
_BOOT_SUFFIXES = frozenset(('js','mjs','css','png','jpg','jpeg','webp','gif','svg','ico','woff','woff2','ttf'))
_DENIED_SUFFIXES = frozenset(('py','php','sqlite','sqlite3','db','pem','key','p8','sh','ps1','gguf','zip','env','map'))
PUBLIC_CARD_ASSETS = (
    '/Assets/3D/Card/Card.gltf', '/Assets/3D/Card/card.bin',
    '/Assets/3D/Card/frontImage.jpg', '/Assets/3D/Card/backImage.jpg',
)
LINK_PREVIEW_ASSET = '/cinterforge-link-preview.png'
_RUNTIME_ASSETS = {
    '/api/initialize': '/HostedRuntime/initialize.json',
    '/api/capabilities': '/HostedRuntime/capabilities.json',
    '/api/health': '/HostedRuntime/health.json',
    '/api/packs': '/HostedRuntime/packs.json',
    '/api/cards': '/HostedRuntime/cards.json',
    '/api/templates': '/HostedRuntime/templates.json',
    '/api/minecraft': '/HostedRuntime/minecraft.json',
    '/api/gallery': '/HostedRuntime/gallery.json',
}


def staging_asset_excluded(parts, *, directory=False):
    """One path policy for browser assembly, inventory and hosted ingress."""
    if any(part.startswith('.') or part.casefold() in
           ('__pycache__', '__macosx', '_headers', '_redirects') for part in parts):
        return True
    return bool(parts and not directory and parts[-1].rsplit('.', 1)[-1].lower() in _DENIED_SUFFIXES)


def staging_asset_route(method, url, *, origin=STAGING_ORIGIN):
    """Return exact asset path, public boot status and required entitlement.

    Only this mapping can address HostedRuntime. Reject ambiguous encodings
    before handing a path to the asset binding; no asset-first fallback.
    """
    parts = urlsplit(url)
    if (method not in ('GET','HEAD') or parts.scheme != 'https' or
            parts.netloc != urlsplit(origin).netloc or parts.fragment or
            len(parts.query) > 16384):
        raise RegistryError('Not found', 404)
    try:
        path = unquote(parts.path, errors='strict') or '/'
    except UnicodeError:
        raise RegistryError('Not found',404) from None
    if (not path.startswith('/') or '//' in path or '\\' in path or '%' in path or
            any(ord(ch) < 32 or ord(ch) == 127 for ch in path) or
            staging_asset_excluded(tuple(part for part in path.split('/') if part), directory=path.endswith('/'))):
        raise RegistryError('Not found', 404)
    low = path.lower()
    if path == '/api/universe/initialize':
        if parts.query:
            raise RegistryError('Not found',404)
        return '/HostedRuntime/public-initialize.json', origin == PRODUCTION_ORIGIN, None
    if path in _RUNTIME_ASSETS:
        if parts.query:
            raise RegistryError('Not found',404)
        return _RUNTIME_ASSETS[path], False, None
    if (low in ('/bootstrap','/seed','/verify','/ready','/api','/host','/hostedruntime','/_headers','/_redirects') or
            low.startswith(('/api/','/host/','/hostedruntime/','/_builds-assets/','/assets-library/','/terminal-games/projects/','/code/command','/code/preview/','/livereload'))):
        raise RegistryError('Not found',404)
    if low.startswith('/creative-suite/media-encoder/api/'):
        raise RegistryError('Not found',404)
    suffix = low.rsplit('/',1)[-1].rsplit('.',1)[-1]
    if path in ('/','/index.html'):
        return '/index.html', True, None
    public = ((path.startswith(('/Code/','/css/','/js/','/Assets/Fonts/')) and suffix in _BOOT_SUFFIXES)
              or path in ('/favicon.ico','/favicon-16x16.png','/favicon-32x32.png','/apple-touch-icon.png','/android-chrome-512x512.png','/inverted-192x192.png','/site.webmanifest',LINK_PREVIEW_ASSET))
    # Public production uses the existing Universe workspace and Card viewer.
    # Never expose other workspace JSON/HTML, hosted catalog or protected APIs.
    if origin == PRODUCTION_ORIGIN:
        public = public or path in (
            '/Code/Workspaces/Workspaces.json', '/Code/Workspaces/Universe/Universe.html',
            '/Code/Workspaces/Universe/Universe.json', '/Code/Libs/Babylon/universeViewer.html',
            *PUBLIC_CARD_ASSETS)
        public = public or (path.startswith('/Assets/3D/Card/') and suffix in _BOOT_SUFFIXES)
    # Login shell assets remain public; staging Registry metadata and content do not.
    public = public or path in ('/Code/Libs/FileTree/tree.html', '/Assets/Audio/soundMap.json')
    public = public or (path.startswith('/Assets/Images/Store/') and suffix in _BOOT_SUFFIXES)
    public = public or (path.startswith('/Assets/Audio/') and suffix in ('mp3','ogg','wav'))
    paid = None
    for prefixes, right in ((('/codeoss',),'code'), (('/blockbench','/terrain-atelier','/blockify'),'voxel'),
                             (('/creative-suite/media-encoder','/formats.html'),'media'), (('/identifire',),'identifire')):
        if any(low == prefix or low.startswith(prefix+'/') for prefix in prefixes):
            paid = right
            break
    if low.startswith('/codeoss/if/'):
        paid = None
    if path.endswith('/'):
        path += 'index.html'
    return path, public and paid is None, paid


def staging_byte_range(value, length):
    """Single bounded byte range for Workers assets (which return full files)."""
    match = re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})', value or '')
    if not match or not length or not any(match.groups()):
        return None
    first,last = match.groups()
    if not first:
        count = int(last)
        return (max(0,length-count),length-1) if count else None
    start = int(first)
    end = min(int(last),length-1) if last else length-1
    return (start,end) if start <= end else None


class StagingTransport(AccountTransport):
    """Hosted ingress for the existing account API; never a second ledger."""

    def __init__(self, transaction, *, federation, commerce=None):
        if federation is None or federation.origin not in (STAGING_ORIGIN, PRODUCTION_ORIGIN):
            raise RuntimeError('Staging requires its fixed HTTPS federation origin')
        super().__init__(transaction, federation=federation)
        if commerce is not None and federation.origin != STAGING_ORIGIN:
            raise RuntimeError("Sandbox commerce cannot be enabled in production")
        self.commerce = commerce
        if not transaction(staging_mode) or transaction(production_mode) != (federation.origin == PRODUCTION_ORIGIN):
            raise RuntimeError('Hosted account origin does not match its initialized ledger')
        transaction(migrate)
        transaction(native_schema)

    def rate(self, endpoint, maximum, seconds):
        # These expensive endpoints are bounded by the durable edge-IP policy.
        if endpoint not in ('login', 'federation-start', 'federation-callback', 'change_password', 'recover_account', 'native-federation-start',
                            'native-federation-launch', 'native-federation-callback'):
            super().rate(endpoint, maximum, seconds)

    def rate_client(self, method, path, client_ip):
        # The edge supplies CF-Connecting-IP; no client X-Forwarded-For or
        # client-supplied proxy token participates. Durable SQL makes the
        # limit survive isolate eviction. Bound both the window and row count.
        limits = {('POST', '/api/v1/auth/login'): ('login', 10),
                  ('POST', '/api/v1/auth/signup'): ('signup', 10),
                  ('POST', CHECKOUT): ('checkout', 20),
                  ('POST', CANCEL): ('checkout', 20),
                  ('POST', '/api/v1/auth/start'): ('start', 30),
                  ('POST', '/api/v1/auth/native/start'): ('start', 30),
                  ('POST', '/api/v1/auth/native/discord/session'): ('discord-session', 120),
                  ('POST', '/api/v1/auth/native/apple/start'): ('start', 30),
                  ('POST', '/api/v1/auth/native/apple/complete'): ('native-claim', 120),
                  ('POST', '/api/v1/auth/native/claim'): ('native-claim', 120),
                  ('GET', '/api/v1/auth/native/launch'): ('native-launch', 60),
                  ('POST', '/api/v1/auth/password'): ('password', 10),
                  ('POST', '/api/v1/admin/recovery'): ('recovery', 10)}
        limit = limits.get((method, path))
        if method == 'GET' and path.startswith('/api/v1/auth/callback/'):
            limit = ('callback', 60)
        if limit is None:
            return
        try:
            address = ipaddress.ip_address(client_ip)
        except (ValueError, TypeError):
            raise RegistryError('Missing verified edge client address', 403) from None
        # Group IPv6 by /64 to avoid trivial rotation. Persist a digest rather
        # than a raw address. This is a rate key, not an identity proof.
        network = str(ipaddress.ip_network(f'{address}/64', strict=False)) if address.version == 6 else str(address)
        key = hashlib.sha256(network.encode('ascii')).hexdigest()
        now = int(time.time())
        endpoint, maximum = limit
        def count(db):
            db.execute('CREATE TABLE IF NOT EXISTS staging_rate_limits (client TEXT NOT NULL, endpoint TEXT NOT NULL, expires INTEGER NOT NULL, attempts INTEGER NOT NULL, PRIMARY KEY(client,endpoint))')
            db.execute('DELETE FROM staging_rate_limits WHERE expires<=?', (now,))
            row = db.execute('SELECT attempts FROM staging_rate_limits WHERE client=? AND endpoint=?', (key, endpoint)).fetchone()
            if row is not None:
                if row[0] >= maximum:
                    return False
                db.execute('UPDATE staging_rate_limits SET attempts=attempts+1 WHERE client=? AND endpoint=?', (key, endpoint))
            else:
                if db.execute('SELECT COUNT(*) FROM staging_rate_limits').fetchone()[0] >= 10000:
                    return False
                db.execute('INSERT INTO staging_rate_limits VALUES (?,?,?,1)', (key, endpoint, now+300))
            return True
        if not self.transaction(count):
            raise RegistryError('Too many requests; try again later', 429)

    def native_return(self, target, headers):
        # Select native return only with the original launch proof and state.
        # An abandoned native cookie must not intercept ordinary web sign-in.
        try:
            pairs = parse_qsl(urlsplit(target).query, keep_blank_values=True, max_num_fields=64)
            query = dict(pairs)
            cookies = SimpleCookie()
            cookies.load(headers.get('Cookie', ''))
            state = query.get('state', '')
            proof = cookies[NATIVE_FLOW_COOKIE].value if NATIVE_FLOW_COOKIE in cookies else ''
            if len(query) != len(pairs) or not all(re.fullmatch('[A-Za-z0-9_-]{64}', v) for v in (state, proof)):
                return False
        except (CookieError, ValueError):
            return False
        return self.transaction(lambda db: db.execute('''SELECT 1 FROM native_federation_handoffs h
            JOIN federation_flows f ON f.state=h.state WHERE h.state=? AND f.browser=?
            AND f.provider=? AND h.status='launched' AND h.expires>? AND f.expires>?''',
            (digest(state), digest(proof), urlsplit(target).path.rsplit('/',1)[-1], int(time.time()), int(time.time()))).fetchone() is not None)

    async def hosted(self, method, url, headers, payload, client_ip):
        try:
            target, clean = staging_request(method, url, headers, origin=self.federation.origin)
            path = urlsplit(target).path
            self.rate_client(method, path, client_ip)
            if path in (CHECKOUT, WEBHOOK, CANCEL):
                if self.commerce is None:
                    raise RegistryError('Stripe sandbox checkout is not configured',503)
                if path == WEBHOOK:
                    result = self.result(await self.commerce.hosted_receive(payload.encode('utf-8'), clean['Stripe-Signature']))
                else:
                    try:
                        body = json.loads(payload)
                        cookies = SimpleCookie()
                        cookies.load(clean.get('Cookie',''))
                    except (ValueError, CookieError):
                        raise RegistryError('Invalid checkout request',400) from None
                    field = 'sku' if path == CHECKOUT else 'order_id'
                    if not isinstance(body,dict) or set(body) != {field}:
                        raise RegistryError('Checkout requires one product SKU' if path == CHECKOUT else 'Cancellation requires an order ID',400)
                    request = SimpleNamespace(cookies={key:m.value for key,m in cookies.items()}, headers=clean)
                    result = self.result(await (self.commerce.hosted_checkout(request,body[field]) if path == CHECKOUT else self.commerce.hosted_cancel(request,body[field])))
            elif (method, path) in STAGING_NATIVE or (path.startswith('/api/v1/auth/callback/') and self.native_return(target, clean)):
                # Derive the transport marker only after public ingress validation.
                clean['X-Cinter-Native-Federation'] = 'client' if method == 'POST' else 'browser'
                result = await self.dispatch_native_federation(method, target, clean, payload, hosted=True)
            elif (method, path) in STAGING_PUBLIC or path.startswith('/api/v1/auth/callback/'):
                if path in ('/api/v1/auth/login','/api/v1/auth/signup'):
                    result = self.dispatch(method, target, clean, payload, hosted_enrollment=True)
                else:
                    result = await self.dispatch_federation(method, target, clean, payload)
            elif (method, path) in (('GET','/api/v1/accounts/me'), ('POST','/api/v1/auth/logout')):
                # A pending account may inspect its own limited session and sign out.
                result = self.dispatch(method, target, clean, payload)
            else:
                # Gate every non-public route, including ordinarily public
                # Registry reads, before the shared API executes its own checks.
                check = self.dispatch('GET', '/api/v1/accounts/me', clean, '')
                if check['status'] != 200:
                    return self.secure_result(check)
                if json.loads(check['body']).get('staging_access') is not True:
                    raise RegistryError('Staging access has not been granted',403)
                result = self.dispatch(method, target, clean, payload)
            if path == '/api/v1/accounts/me' and result['status'] == 200 and self.commerce is not None:
                snapshot = json.loads(result['body'])
                snapshot['stripe_sandbox_checkout'] = snapshot.get('staging_access') is True
                if snapshot['stripe_sandbox_checkout']:
                    row = self.transaction(lambda db: db.execute("SELECT id,sku,session_id FROM orders WHERE account_id=? AND kind='license' AND status='pending' ORDER BY created,id LIMIT 1", (snapshot['cinterforge_id'],)).fetchone())
                    snapshot['stripe_sandbox_pending'] = {'id':row['id'],'sku':row['sku'],'can_cancel':bool(row['session_id'])} if row else None
                result['body'] = json.dumps(snapshot)
            return self.secure_result(result)
        except (RegistryError, AccountError) as exc:
            return self.secure_result(self.result({'error': str(exc)}, exc.status))

    @staticmethod
    def secure_result(result):
        for field, owner in (('Set-Cookie', result['headers']), ('flow_cookie', result)):
            if field in owner and '; secure' not in owner[field].lower():
                owner[field] += '; Secure'
        result['headers']['Strict-Transport-Security'] = 'max-age=31536000'
        return result
