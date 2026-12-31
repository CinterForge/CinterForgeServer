"""Python Worker entrypoint for local, staging and compatibility modes."""
from urllib.parse import urlencode, urlsplit, quote
import hmac
import json
import sqlite3

from workers import DurableObject, Response, WorkerEntrypoint
from pyodide.ffi import create_proxy, JsException
from cf.hosted.cloudflare_account import (AccountTransport, StagingTransport, STAGING_ORIGIN, PRODUCTION_ORIGIN,
                                           staging_request, staging_asset_route, staging_byte_range,
                                           HEADER_NAMES, MAX_ASSET_BYTES, body_limit)
from cf.hosted.account_api import bootstrap_staging
from cf.hosted.commerce import hosted_commerce

from cf.hosted.cloudflare_probe import check_crypto, check_persisted, initialize
from cf.hosted.federation import FederationCore
from cf.hosted.ucreg_core import RegistryError
from cf.hosted.public_registry import (PUBLIC_REGISTRY_ROUTES, PUBLIC_IMAGE_TYPES, PUBLIC_IMAGE_LIMIT,
    public_registry_target, public_image_valid, public_archive_length)


class Row:
    def __init__(self, names, values):
        self.names, self.values = names, values

    def keys(self):
        return self.names

    def __getitem__(self, index):
        return self.values[self.names.index(index) if isinstance(index, str) else index]


class Cursor:
    def __init__(self, cursor, sql):
        self.sql = sql
        names = list(cursor.columnNames)
        self.rows = iter(Row(names, list(values)) for values in cursor.raw().toArray())

    @property
    def rowcount(self):
        return int(self.sql.exec("SELECT changes()").raw().toArray()[0][0])

    @property
    def lastrowid(self):
        return int(self.sql.exec("SELECT last_insert_rowid()").raw().toArray()[0][0])

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


class TransactionConnection:
    in_transaction = True

    def __init__(self, sql):
        self.sql = sql

    def execute(self, statement, parameters=()):
        try:
            return Cursor(self.sql.exec(statement, *parameters), self.sql)
        except JsException as exc:
            message = str(exc)
            if 'SQLITE_CONSTRAINT' in message or 'constraint failed' in message.lower():
                # Preserve the engine's constraint diagnostic for internal callers.
                # AccountTransport sanitizes integrity errors at the HTTP boundary.
                raise sqlite3.IntegrityError(message) from exc
            raise

    def executemany(self, statement, parameter_rows):
        for parameters in parameter_rows:
            self.execute(statement, parameters)


class SQLObject(DurableObject):
    def _transaction(self, callback):
        # Capture Python results and domain exceptions without serializing them
        # through JS. The callback must throw for rollback; never swallow it.
        results, failures = [], []
        def invoke():
            try:
                results.append(callback(TransactionConnection(self.ctx.storage.sql)))
            except Exception as exc:
                failures.append(exc)
                raise
        proxy = create_proxy(invoke)
        try:
            try:
                self.ctx.storage.transactionSync(proxy)
            except Exception:
                if failures:
                    raise failures[0] from None
                raise
            return results[0]
        finally:
            proxy.destroy()


class CompatibilityObject(SQLObject):
    async def seed(self):
        check_crypto()
        return initialize(self._transaction)

    async def verify(self):
        return self._transaction(check_persisted)


async def read_bounded_body(stream, limit, error, status):
    # Request and service-binding Response wrappers both expose a native body
    # stream. Do not depend on JS Response methods on Python SDK wrappers.
    body = bytearray()
    if stream is None:
        return body
    reader = stream.getReader()
    try:
        while True:
            chunk = await reader.read()
            if chunk.done:
                break
            if len(body) + int(chunk.value.byteLength) > limit:
                await reader.cancel()
                raise RegistryError(error, status)
            body.extend(chunk.value.to_py())
    finally:
        reader.releaseLock()
    return body


async def checked_registry_stream(stream, length):
    # Check actual ZIP magic, not the CDN's optional MIME metadata. Keep the
    # other tee branch untouched so the full archive reaches JSZip without
    # copying the potentially large payload into the Python/WASM heap.
    if stream is None:
        raise RegistryError('Public Registry archive body missing', 503)
    branches = stream.tee()
    probe, body = branches[0], branches[1]
    reader = probe.getReader()
    valid = False
    try:
        prefix = bytearray()
        while len(prefix) < 4:
            chunk = await reader.read()
            if chunk.done:
                break
            remaining = 4 - len(prefix)
            if len(prefix) + int(chunk.value.byteLength) > length:
                raise RegistryError('Public Registry archive exceeds declared size', 503)
            prefix.extend(chunk.value.subarray(0, remaining).to_py())
        if prefix != b'PK\x03\x04':
            raise RegistryError('Public Registry response is not a ZIP archive (invalid signature)', 503)
        valid = True
        return body
    finally:
        # Do not await cancellation of just one tee branch: its promise can
        # remain pending until the other branch is consumed or cancelled.
        reader.cancel()
        reader.releaseLock()
        if not valid:
            await body.cancel()


async def provider_http(method, url, *, data=None, headers=None):
    # Only the shared provider verifier constructs destinations. Workerd's
    # network service denies private addresses; no browser URL is fetched.
    from js import fetch, AbortSignal, Headers, Object
    from pyodide.ffi import to_js
    if urlsplit(url).scheme != 'https':
        raise RegistryError('Invalid provider endpoint',503)
    outgoing = Headers.new()
    for name, value in (headers or {}).items():
        outgoing.set(name,value)
    options = {'method':method,'headers':outgoing,'redirect':'error','signal':AbortSignal.timeout(15000)}
    if data is not None:
        if isinstance(data, str):
            # JSON exchanges use the same bounded HTTPS transport as OAuth forms.
            outgoing.set('Content-Type','application/json')
            options['body'] = data
        else:
            outgoing.set('Content-Type','application/x-www-form-urlencoded')
            options['body'] = urlencode(data)
    response = await fetch(url,to_js(options,dict_converter=Object.fromEntries))
    body = await read_bounded_body(response.body, 1024*1024, 'Provider response too large', 503)
    return int(response.status),bytes(body)


class AccountObject(SQLObject):
    async def dispatch_staging(self, message):
        mode = getattr(self.env, 'APPLICATION_MODE', '')
        if mode not in ('staging', 'production'):
            raise RuntimeError('Hosted account ingress is not enabled')
        if not hasattr(self, 'staging_transport'):
            settings = json.loads(getattr(self.env, 'FEDERATION_SETTINGS', '{}'))
            federation = FederationCore(self._transaction, PRODUCTION_ORIGIN if mode == 'production' else STAGING_ORIGIN, settings, provider_http)
            # Only deployment secrets can create the initial administrator.
            # No HTTP request, identity assertion or legacy snapshot is used.
            bootstrap_staging(self._transaction, getattr(self.env, 'STAGING_ADMIN_EMAIL', None),
                              getattr(self.env, 'STAGING_ADMIN_PASSWORD', None), **({'production': True} if mode == 'production' else {}))
            commerce = None
            if mode == 'staging':
                commerce = hosted_commerce(self._transaction, json.loads(getattr(self.env, 'STRIPE_SANDBOX_SETTINGS', '{}') or '{}'), provider_http)
            self.staging_transport = StagingTransport(self._transaction, federation=federation, commerce=commerce)
        return json.dumps(await self.staging_transport.hosted(*json.loads(message)))

    async def dispatch(self, message):
        if getattr(self.env, 'APPLICATION_MODE', '') in ('staging', 'production'):
            raise RuntimeError('Private local account ingress is not available in staging')
        if not hasattr(self, 'transport'):
            federation = None
            origin = getattr(self.env,'FEDERATION_ORIGIN',None)
            if origin:
                settings = json.loads(getattr(self.env,'FEDERATION_SETTINGS','{}'))
                federation = FederationCore(self._transaction,origin,settings,provider_http)
            self.transport = AccountTransport(self._transaction,federation=federation)
        args = json.loads(message)
        path = urlsplit(args[1]).path
        if path in ('/api/v1/auth/providers', '/api/v1/auth/start') or path.startswith(('/api/v1/auth/callback/', '/api/v1/auth/native/')):
            return json.dumps(await self.transport.dispatch_federation(*args))
        return json.dumps(self.transport.dispatch(*args))


class Default(WorkerEntrypoint):
    def hosted_origin(self):
        return PRODUCTION_ORIGIN if getattr(self.env, 'APPLICATION_MODE', '') == 'production' else STAGING_ORIGIN

    def hosted_accounts(self):
        return self.env.ACCOUNTS.getByName('production-accounts' if self.hosted_origin() == PRODUCTION_ORIGIN else 'staging-accounts')

    def staging_headers(self, headers):
        # Set the server-owned fingerprint before constructing either kind of
        # response. Python Workers Response.headers is an HTTPMessageMapping,
        # not a native JS Headers object; only the latter exposes .set().
        build = getattr(self.env, 'STAGING_BUILD_SHA256', '')
        if build:
            headers['X-CinterForge-Staging-Build'] = build
        return headers

    async def staging_admission(self, request):
        headers = {name: request.headers.get(name) for name in ('Cookie','Authorization')
                   if request.headers.get(name) is not None}
        stub = self.hosted_accounts()
        result = json.loads(await stub.dispatch_staging(json.dumps([
            'GET', self.hosted_origin()+'/api/v1/accounts/me', headers, '', None])))
        if result['status'] != 200:
            raise RegistryError('Staging sign-in required',result['status'])
        account = json.loads(result['body'])
        if account.get('staging_access') is not True:
            raise RegistryError('Staging access has not been granted',403)
        return account

    async def staging_asset(self, request):
        # Static content is served only after the same persistent account
        # authority has approved the request. No private cookies are forwarded
        # to the assets service. Preserve ranges, never client cache validators.
        from js import Request as JSRequest, Response as JSResponse, Object
        from pyodide.ffi import to_js
        path, public, entitlement = staging_asset_route(request.method, request.url, **({'origin': PRODUCTION_ORIGIN} if self.hosted_origin() == PRODUCTION_ORIGIN else {}))
        if not public:
            account = await self.staging_admission(request)
            if entitlement and entitlement not in account['entitlements']:
                raise RegistryError('Account entitlement required: '+entitlement,403)
        assets = getattr(self.env, 'ASSETS', None)
        if assets is None:
            raise RegistryError('Staging assets unavailable',503)
        # Workers Static Assets does not implement Range. Slice a bounded
        # asset only after authorization; normal GET remains streamed.
        target = JSRequest.new(self.hosted_origin()+quote(path,safe='/'),to_js({
            'method':request.method,'redirect':'manual'},dict_converter=Object.fromEntries))
        target.headers.set('Accept-Encoding','identity')
        response = await assets.fetch(target)
        # Do not follow asset redirects into another service or a less
        # restrictive path. Assets are configured with html_handling=none.
        if 300 <= response.status < 400:
            raise RegistryError('Unexpected asset redirect',404)
        # Never pass HeaderInit or an iterable Headers proxy across the Python
        # FFI. Read only scalar asset metadata, then populate the new mutable
        # response using the native Headers.set API. Do not relay upstream
        # cookies, cache policy, redirects or arbitrary response headers.
        headers = {}
        for name in ('content-type','content-length','content-encoding',
                     'content-language','content-disposition','etag','last-modified','vary'):
            value = response.headers.get(name)
            if value is not None:
                headers[name] = str(value)
        # Preserve the exact tested bytes across the Cloudflare edge.
        headers.update({'cache-control':'private, no-store, no-transform',
                        'strict-transport-security':'max-age=31536000',
                        'x-content-type-options':'nosniff',
                        'referrer-policy':'no-referrer'})
        status = int(response.status)
        body = None if request.method == 'HEAD' or status in (204, 205, 304) else response.body
        if status == 200:
            headers['accept-ranges'] = 'bytes'
            requested = request.headers.get('Range')
            validator = request.headers.get('If-Range')
            if request.method == 'GET' and requested and (not validator or validator == headers.get('etag')):
                raw = await read_bounded_body(body, MAX_ASSET_BYTES,
                                              'Staging asset exceeds configured size limit', 503)
                length = len(raw)
                selected = staging_byte_range(requested,length)
                headers.pop('content-encoding', None)
                if selected is None:
                    status,body=416,None
                    headers['content-range'] = f'bytes */{length}'
                    headers['content-length'] = '0'
                else:
                    start,end=selected
                    # Explicit buffer conversion produces a JS Uint8Array, not
                    # a Python object proxy or an implicitly decoded string.
                    status,body=206,to_js(memoryview(raw)[start:end+1])
                    headers['content-range'] = f'bytes {start}-{end}/{length}'
                    headers['content-length'] = str(end-start+1)
        outgoing = JSResponse.new(body,to_js({'status':status},dict_converter=Object.fromEntries))
        for name,value in self.staging_headers(headers).items():
            outgoing.headers.set(name,value)
        return outgoing

    async def staging_public_registry(self, request):
        from js import fetch, Headers, AbortSignal, Response as JSResponse, Object
        from pyodide.ffi import to_js
        url, image = public_registry_target(request.method, request.url, self.hosted_origin())
        outgoing = Headers.new()
        outgoing.set('Accept-Encoding', 'identity')
        outgoing.set('Accept', 'image/jpeg,image/png,image/webp,image/gif' if image else 'application/zip,application/octet-stream')
        try:
            upstream = await fetch(url, to_js({'method':request.method,'headers':outgoing,
                'redirect':'error','signal':AbortSignal.timeout(30000 if image else 90000)},dict_converter=Object.fromEntries))
            status = int(upstream.status)
            if status != 200:
                raise RegistryError(f'Public Registry upstream HTTP {status}', 502 if image else 503)
            mime = str(upstream.headers.get('Content-Type') or '').split(';')[0].lower().strip()
            if image:
                if mime not in PUBLIC_IMAGE_TYPES:
                    raise RegistryError('Public Card response is not a supported image', 502)
                payload = await read_bounded_body(upstream.body, PUBLIC_IMAGE_LIMIT, 'Public Card image exceeds size limit', 502)
                if not public_image_valid(mime, payload):
                    raise RegistryError('Invalid public Card image bytes', 502)
                body = to_js(memoryview(payload))
                length = len(payload)
            else:
                encoding = str(upstream.headers.get('Content-Encoding') or 'identity').lower()
                if encoding != 'identity':
                    raise RegistryError('Public Registry archive requires identity encoding',503)
                length = public_archive_length(str(upstream.headers.get('Content-Length') or ''))
                # GET verifies the ZIP signature even when R2 serves generic
                # download metadata. HEAD returns metadata only; the browser's
                # existing JSZip parser validates the complete archive on GET.
                body = None if request.method == 'HEAD' else await checked_registry_stream(upstream.body, length)
                mime = 'application/zip'
            response = JSResponse.new(body, to_js({'status':200},dict_converter=Object.fromEntries))
            headers = self.staging_headers({'Content-Type':mime,'Content-Length':str(length),
                                            'Cache-Control':'no-store, no-transform',
                                            'Strict-Transport-Security':'max-age=31536000',
                                            'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})
            for name,value in headers.items():
                response.headers.set(name,value)
            return response
        except RegistryError:
            raise
        except (OSError, JsException) as exc:
            raise RegistryError('Public Registry upstream unavailable',502 if image else 503) from exc

    async def staging_fetch(self, request):
        # Do not forward private host tokens or the local bootstrap/fixture
        # routes, even if a caller knows the exact private header names.
        phase = 'asset'
        try:
            path = urlsplit(request.url).path
            if path in PUBLIC_REGISTRY_ROUTES:
                phase = 'public Registry'
                if self.hosted_origin() != PRODUCTION_ORIGIN:
                    await self.staging_admission(request)
                return await self.staging_public_registry(request)
            if not path.startswith('/api/v1/'):
                return await self.staging_asset(request)
            phase = 'account'
            headers = {name: request.headers.get(name) for name in HEADER_NAMES
                       if request.headers.get(name) is not None}
            target, _ = staging_request(request.method, request.url, headers, **({'origin': PRODUCTION_ORIGIN} if self.hosted_origin() == PRODUCTION_ORIGIN else {}))
            limit = body_limit(urlsplit(target).path)
            length = request.headers.get('Content-Length')
            if length and (not length.isdigit() or int(length) > limit):
                raise RegistryError('Request too large', 413)
            payload = ''
            if request.method == 'POST':
                # Read incrementally: Content-Length is not a security boundary.
                data = await read_bounded_body(request.body, limit, 'Request too large', 413)
                try:
                    payload = data.decode('utf-8')
                except UnicodeError:
                    raise RegistryError('Invalid request encoding', 400) from None
            stub = self.hosted_accounts()
            result = json.loads(await stub.dispatch_staging(json.dumps([
                request.method, request.url, headers, payload,
                request.headers.get('CF-Connecting-IP')])))
        except RegistryError as exc:
            result = AccountTransport.result({'error': str(exc)}, exc.status)
        except Exception as exc:
            # Retain a server-side failure location without logging request
            # data, credentials, provider bodies or exception arguments.
            trace = exc.__traceback__
            while trace.tb_next is not None:
                trace = trace.tb_next
            print(f'[Staging] ERROR: {phase} service: {type(exc).__name__} at '
                  f'{trace.tb_frame.f_code.co_name}:{trace.tb_lineno}', flush=True)
            result = AccountTransport.result({'error': f'Staging {phase} service unavailable'}, 503)
        result = StagingTransport.secure_result(result)
        return self.account_response(result, hosted=True)

    def account_response(self, result, *, hosted=False):
        headers = self.staging_headers(result['headers']) if hosted else result['headers']
        if not result.get('flow_cookie'):
            return Response(result['body'], status=result['status'], headers=headers)
        # The Python SDK exposes HTTPMessageMapping, not JS Headers. Linking
        # and callback responses must carry TWO independent Set-Cookie fields.
        # Use the same scalar native response boundary as streamed assets;
        # never fold cookie values or mutate the SDK mapping with JS methods.
        from js import Response as JSResponse, Object
        from pyodide.ffi import to_js
        response = JSResponse.new(result['body'], to_js({'status':result['status']},
                                                       dict_converter=Object.fromEntries))
        for name, value in headers.items():
            response.headers.set(name, value)
        response.headers.append('Set-Cookie', result['flow_cookie'])
        return response

    async def fetch(self, request):
        mode = getattr(self.env, 'APPLICATION_MODE', '')
        if mode == 'production' and urlsplit(request.url).netloc == 'www.ucreg.io':
            if request.method not in ('GET','HEAD'):
                return Response('Not found',status=404,headers={'Cache-Control':'no-store'})
            parts=urlsplit(request.url)
            return Response('',status=308,headers={'Location':PRODUCTION_ORIGIN+(parts.path or '/')+('?' + parts.query if parts.query else ''),'Cache-Control':'no-store'})
        if mode in ('staging', 'production'):
            return await self.staging_fetch(request)
        if mode not in ('', 'local'):
            return Response('Not found', status=404)
        token = getattr(self.env, 'PROBE_TOKEN', None)
        supplied = request.headers.get('X-Cinter-Probe') or ''
        if not token or not hmac.compare_digest(supplied, token):
            return Response('Not found', status=404)
        parts = urlsplit(request.url)
        path = parts.path
        if request.method == 'GET' and path == '/ready':
            return Response('CinterForge Cloudflare compatibility fixture', headers={'Cache-Control': 'no-store'})
        if request.method == 'POST' and path in ('/seed', '/verify') and not getattr(self.env, 'APPLICATION_MODE', ''):
            stub = self.env.COMPATIBILITY.getByName('disposable-fixture')
            value = await (stub.seed() if path == '/seed' else stub.verify())
            return Response(value, headers={'Cache-Control': 'no-store'})
        if path == '/bootstrap' or path.startswith('/api/'):
            length = request.headers.get('Content-Length')
            if length and (not length.isdigit() or int(length) > body_limit(path)):
                return Response('Request too large', status=413)
            payload = await request.text() if request.method == 'POST' else ''
            headers = {name: request.headers.get(name) for name in HEADER_NAMES if request.headers.get(name) is not None}
            stub = self.env.ACCOUNTS.getByName('local-accounts')
            target = path + ('?' + parts.query if parts.query else '')
            result = json.loads(await stub.dispatch(json.dumps([request.method, target, headers, payload])))
            return self.account_response(result)
        return Response('Not found', status=404)
