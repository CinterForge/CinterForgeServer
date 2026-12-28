"""Python Worker entrypoint for private local application and compatibility tests."""
from urllib.parse import urlencode, urlsplit
import hmac
import json
import sqlite3

from workers import DurableObject, Response, WorkerEntrypoint
from pyodide.ffi import create_proxy, JsException
from cf.hosted.cloudflare_account import AccountTransport, HEADER_NAMES, body_limit

from cf.hosted.cloudflare_probe import check_crypto, check_persisted, initialize
from cf.hosted.federation import FederationCore
from cf.hosted.ucreg_core import RegistryError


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
    body = bytearray()
    if response.body is not None:
        reader = response.body.getReader()
        try:
            while True:
                chunk = await reader.read()
                if chunk.done:
                    break
                body.extend(chunk.value.to_py())
                if len(body)>1024*1024:
                    await reader.cancel()
                    raise RegistryError('Provider response too large',503)
        finally:
            reader.releaseLock()
    return int(response.status),bytes(body)


class AccountObject(SQLObject):
    async def dispatch(self, message):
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
    async def fetch(self, request):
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
            response = Response(result['body'], status=result['status'], headers=result['headers'])
            if result.get('flow_cookie'):
                response.headers.append('Set-Cookie',result['flow_cookie'])
            return response
        return Response('Not found', status=404)
