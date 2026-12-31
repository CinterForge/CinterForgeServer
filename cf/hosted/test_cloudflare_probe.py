"""CPython reference tests and local Workers runner lifecycle contracts."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import hashlib
import gzip
import platform
import sys
import io
import zipfile
from contextlib import redirect_stdout
from unittest.mock import patch

from cf.hosted.cloudflare_probe import initialize, check_persisted, check_crypto
from cf.hosted import cloudflare_target as target
from cf.hosted import cloudflare_runtime as runtime
from cf.hosted.cloudflare_target import prepare_fixture

SERVER = Path(__file__).resolve().parents[2]


@contextmanager
def reference_folder():
    from cf.io.CinterIO import cinterforgeBuildsRootPath
    intermediates = cinterforgeBuildsRootPath(SERVER) / "Intermediates/WebApps"
    intermediates.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='CloudflareReference-', dir=intermediates) as folder:
        yield Path(folder)


def verify_relay_contract(node, worker):
    """Execute the existing callback contract against the supplied module."""
    import subprocess
    script = r"""
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
const worker = (await import(pathToFileURL(process.argv[1]))).default;
const prefix = 'https://ucreg.io/api/v1/auth/relay/';
const state = 'a'.repeat(64), code = 'opaque+code/=';
const send = (path, init) => worker.fetch(new Request(prefix + path, init));
const post = body => send('apple', {method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body});
let r = await send('health'); assert.equal(r.status,200); assert.equal(await r.text(),'CinterForge federation relay v1');
for (const provider of ['apple','cloudflare']) {
    const data = new URLSearchParams({state,code,redirect_uri:'https://evil.example',user:'private-data',id_token:'secret'});
    r = provider==='apple' ? await post(data) : await send(provider+'?'+data);
    assert.equal(r.status,303); assert.equal(r.headers.get('Set-Cookie'),null);
    assert.match(r.headers.get('Cache-Control'),/no-store/); assert.equal(r.headers.get('Referrer-Policy'),'no-referrer');
    const location = new URL(r.headers.get('Location'));
    assert.equal(location.origin,'http://localhost:20380');
    assert.equal(location.pathname,'/api/v1/auth/callback/'+provider);
    assert.deepEqual([...location.searchParams], [['state',state],['code',code]]);
    assert(!((await r.text()).includes(code)));
}
r = await post(new URLSearchParams({state,error:'user_cancelled',error_description:'private-data'}));
assert.equal(r.status,303); assert.deepEqual([...new URL(r.headers.get('Location')).searchParams],[['state',state],['error','access_denied']]);
for (const form of ['state=x&code=c',`state=${state}&code=c&state=${state}`,`state=${state}&code=c&error=x`,`state=${state}&code=`, `state=${state}&code=%0D%0A`, `state=${state}&code=${'c'.repeat(4097)}`, `state=${state}&code=c&x=${'a'.repeat(17000)}`]) {
    r=await post(form); assert.equal(r.status,400); assert.equal(r.headers.get('Location'),null);
}
assert.equal((await send('apple?state='+state+'&code=c')).status,405);
assert.equal((await send('cloudflare',{method:'POST',body:'x'})).status,405);
assert.equal((await send('apple',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).status,400);
assert.equal((await send('apple?x=1',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:`state=${state}&code=c`})).status,400);
assert.equal((await send('interserver')).status,404);
assert.equal((await worker.fetch(new Request('https://evil.example/api/v1/auth/relay/health'))).status,404);
assert.equal((await worker.fetch(new Request('https://ucreg.io/'))).status,404);
console.log('Relay route, POST/GET, fixed destination, privacy, rejection and cancellation verified');
"""
    result = subprocess.run([str(node), '--input-type=module', '-e', script, str(worker)],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError('Federation relay contract failed: ' + (result.stderr or result.stdout).strip())
    return result.stdout.strip()


class SDKResponseHeaders:
    """Python Workers HTTPMessageMapping stand-in; not native JS Headers."""
    def __init__(self, fields):
        self.fields = list(fields.items())

    def get(self, key):
        return next((v for k, v in self.fields if k.lower() == key.lower()), None)



class ReferenceTests(unittest.TestCase):
    def test_sqlite_contract(self):
        with reference_folder() as folder:
            database = Path(folder) / 'reference.sqlite3'

            def transaction(callback):
                with closing(sqlite3.connect(database)) as db, db:
                    db.row_factory = sqlite3.Row
                    db.execute('PRAGMA foreign_keys=ON')
                    db.execute('BEGIN IMMEDIATE')
                    return callback(db)

            before = initialize(transaction)
            self.assertEqual(before, transaction(check_persisted))

    def test_worker_sql_constraint_diagnostics(self):
        # Load the whole authored Worker module. Only the unavailable upstream
        # SDK/FFI and SQL execution boundary are substituted in this reference test.
        import runpy
        from types import SimpleNamespace
        from cf.hosted.cloudflare_account import AccountTransport

        class ExternalSQLError(Exception):
            pass

        with patch.dict(sys.modules, {
            'workers': SimpleNamespace(DurableObject=object, Response=object, WorkerEntrypoint=object),
            'pyodide.ffi': SimpleNamespace(create_proxy=lambda fn: fn, JsException=ExternalSQLError),
        }):
            worker = runpy.run_path(str(SERVER / 'cf/hosted/cloudflare_worker_probe.py'))
        connection_type = worker['TransactionConnection']

        for message in ('FOREIGN KEY constraint failed: SQLITE_CONSTRAINT_FOREIGNKEY',
                        'UNIQUE constraint failed: accounts.id: SQLITE_CONSTRAINT_UNIQUE'):
            with self.subTest(message=message):
                failure = ExternalSQLError(message)

                def execute(*args):
                    raise failure

                connection = connection_type(SimpleNamespace(exec=execute))
                with self.assertRaises(sqlite3.IntegrityError) as caught:
                    connection.execute('INSERT INTO fixture VALUES (?)', (1,))
                self.assertEqual(str(caught.exception), message)
                self.assertIs(caught.exception.__cause__, failure)
                # The public API must still return the generic conflict, not
                # expose the internal SQL diagnostic or schema names.
                transport = AccountTransport(lambda callback: callback(connection))
                response = transport.dispatch('POST', '/bootstrap',
                    {'Content-Type': 'application/json'}, '{}')
                self.assertEqual(response['status'], 409)
                self.assertEqual(json.loads(response['body']), {'error': 'Conflicting or invalid record'})

        unexpected = ExternalSQLError('SQLITE_BUSY: database is locked')

        def busy(*args):
            raise unexpected

        with self.assertRaises(ExternalSQLError) as caught:
            connection_type(SimpleNamespace(exec=busy)).execute('SELECT 1')
        self.assertIs(caught.exception, unexpected)

    def test_staging_asset_header_init_reference(self):
        # Exercise the authored Worker, not a separate HTTP adapter. The FFI
        # stand-in rejects HeaderInit at constructor boundaries and native
        # iterator conversion. This tests the narrower scalar bridge contract,
        # not the actual cause of a workerd 503. Real workerd Test is separate.
        import asyncio
        import runpy
        from types import SimpleNamespace
        from cf.hosted.cloudflare_account import STAGING_ORIGIN
        from cf.hosted.ucreg_core import RegistryError

        class HeaderProxy:
            def __init__(self, fields):
                self.fields = fields

            def entries(self):
                raise TypeError('Native Headers iterator unavailable through FFI')

            def get(self, key):
                return next((v for k, v in self.fields.items() if k.lower() == key.lower()), None)

            def set(self, key, value):
                self.fields[key] = value

        class Headers:
            @staticmethod
            def new(*args):
                if args:
                    raise TypeError("Incorrect type: the provided value is not of type 'Sequence'.")
                return HeaderProxy({})

        def request_new(url, init):
            self.assertNotIn('headers', init)
            self.assertEqual(init['redirect'], 'manual')
            return SimpleNamespace(url=url, method=init['method'], headers=HeaderProxy({}))

        def response_new(body, init):
            self.assertNotIn('headers', init)
            return SimpleNamespace(body=body, status=init['status'], headers=HeaderProxy({}))

        bridge = {'workers': SimpleNamespace(DurableObject=object,
                                             Response=lambda body, status, headers: SimpleNamespace(body=body,status=status,headers=SDKResponseHeaders(headers)),
                                             WorkerEntrypoint=object),
                  'pyodide.ffi': SimpleNamespace(create_proxy=lambda fn: fn, JsException=Exception,
                                                 to_js=lambda value, **kwargs: bytes(value) if isinstance(value,memoryview) else value),
                  'js': SimpleNamespace(Request=SimpleNamespace(new=request_new), Headers=Headers,
                                        Response=SimpleNamespace(new=response_new),
                                        Object=SimpleNamespace(fromEntries=dict))}
        data = b'0123456789'
        fields = {'Content-Type':'text/html', 'Content-Length':str(len(data)), 'ETag':'"test"',
                  'Cache-Control':'public', 'Set-Cookie':'secret=upstream', 'Content-Encoding':'identity'}
        class Stream:
            # Match the service-binding body contract, NOT JS Response.
            # The actual Mac staging failure was AttributeError on arrayBuffer.
            def __init__(self, chunks):
                self.chunks = iter(chunks)
                self.cancelled = self.released = False
                self.reads = 0

            def getReader(self):
                return self

            async def read(self):
                self.reads += 1
                chunk = next(self.chunks,None)
                return (SimpleNamespace(done=True) if chunk is None else
                        SimpleNamespace(done=False,value=SimpleNamespace(
                            byteLength=len(chunk),to_py=lambda:memoryview(chunk))))

            async def cancel(self):
                self.cancelled = True

            def releaseLock(self):
                self.released = True

        streams = []

        async def fetch(target):
            self.assertEqual(target.url, STAGING_ORIGIN+'/index.html')
            self.assertEqual(target.headers.fields, {'Accept-Encoding':'identity'})
            stream = None if target.method=='HEAD' else Stream((data[:3],data[3:]))
            streams.append(stream)
            # Deliberately no arrayBuffer or other native Response methods.
            return SimpleNamespace(status=200, headers=HeaderProxy(fields), body=stream)

        with patch.dict(sys.modules, bridge):
            worker = runpy.run_path(str(SERVER / 'cf/hosted/cloudflare_worker_probe.py'))['Default']()
            worker.env = SimpleNamespace(ASSETS=SimpleNamespace(fetch=fetch), APPLICATION_MODE='staging', STAGING_BUILD_SHA256='a'*64)
            def asset(method='GET', **headers):
                request = SimpleNamespace(method=method,url=STAGING_ORIGIN+'/',headers=HeaderProxy(headers))
                return asyncio.run(worker.staging_asset(request))
            for method, supplied, status, body, content_range, length in (
                ('GET', {}, 200, 'stream', None, '10'),
                ('HEAD', {'Range':'bytes=2-5'}, 200, None, None, '10'),
                ('GET', {'Range':'bytes=2-5'}, 206, b'2345', 'bytes 2-5/10', '4'),
                ('GET', {'Range':'bytes=2-5', 'If-Range':'"test"'}, 206, b'2345', 'bytes 2-5/10', '4'),
                ('GET', {'Range':'bytes=2-5', 'If-Range':'"stale"'}, 200, 'stream', None, '10'),
                ('GET', {'Range':'bytes=90-'}, 416, None, 'bytes */10', '0'),
            ):
                with self.subTest(method=method, supplied=supplied):
                    request = SimpleNamespace(method=method,url=STAGING_ORIGIN+'/',
                                              headers=HeaderProxy(dict(supplied,Cookie='private',Authorization='private')))
                    result = asyncio.run(worker.fetch(request))
                    self.assertEqual(result.headers.get('X-CinterForge-Staging-Build'),'a'*64)
                    current = streams[-1]
                    self.assertEqual((result.status,result.body),(status,current if body=='stream' else body))
                    if status in (206,416):
                        self.assertTrue(current.released)
                        self.assertFalse(current.cancelled)
                    elif current is not None:
                        self.assertEqual(current.reads,0)
                    self.assertEqual(result.headers.get('content-range'),content_range)
                    self.assertTrue(all(isinstance(k,str) and isinstance(v,str) for k,v in result.headers.fields.items()))
                    self.assertEqual(result.headers.fields['content-length'],length)
                    self.assertEqual(result.headers.fields['content-type'],'text/html')
                    self.assertEqual(result.headers.fields['etag'],'"test"')
                    self.assertEqual(result.headers.fields['cache-control'],'private, no-store, no-transform')
                    self.assertEqual(result.headers.fields['strict-transport-security'],'max-age=31536000')
                    self.assertEqual(result.headers.fields['x-content-type-options'],'nosniff')
                    self.assertEqual(result.headers.fields['referrer-policy'],'no-referrer')
                    self.assertEqual(result.headers.fields['accept-ranges'],'bytes')
                    self.assertNotIn('set-cookie',result.headers.fields)
                    self.assertEqual(fields['Set-Cookie'],'secret=upstream')
                    if status in (206,416): self.assertNotIn('content-encoding',result.headers.fields)

            # Buffering is bounded while reading and must never depend on
            # Content-Length. Check binary integrity across chunk boundaries.
            data = b'\x00\xff\x80\x01\x02\x03\x04\x05\x06\x07'
            self.assertEqual(asset(Range='bytes=1-3').body,b'\xff\x80\x01')
            read_body = worker.staging_asset.__func__.__globals__['read_bounded_body']
            oversize = Stream((b'123',b'456'))
            with self.assertRaises(RegistryError) as caught:
                asyncio.run(read_body(oversize,5,'too large',503))
            self.assertEqual(caught.exception.status,503)
            self.assertTrue(oversize.cancelled)
            self.assertTrue(oversize.released)
            self.assertEqual(asyncio.run(read_body(None,0,'too large',503)),b'')

            async def redirected(target):
                return SimpleNamespace(status=302)
            worker.env.ASSETS.fetch = redirected
            with self.assertRaises(RegistryError) as caught:
                asset()
            self.assertEqual(caught.exception.status,404)

            async def broken(target):
                raise TypeError('private error detail must not be logged')
            worker.env.ASSETS.fetch = broken
            request = SimpleNamespace(method='GET',url=STAGING_ORIGIN+'/',headers=HeaderProxy({}))
            with redirect_stdout(io.StringIO()) as diagnostic:
                result = asyncio.run(worker.fetch(request))
            self.assertEqual(result.status,503)
            self.assertEqual(result.headers.get('X-CinterForge-Staging-Build'),'a'*64)
            self.assertEqual(json.loads(result.body),{'error':'Staging asset service unavailable'})
            self.assertIn('ERROR: asset service: TypeError at broken:',diagnostic.getvalue())
            self.assertNotIn('private error detail',diagnostic.getvalue())

    def test_public_registry_worker_reference(self):
        import asyncio
        import runpy
        from types import SimpleNamespace
        from urllib.parse import urlencode
        from cf.hosted.cloudflare_account import STAGING_ORIGIN
        from cf.hosted.public_registry import PUBLIC_REGISTRY_URL, PUBLIC_REGISTRY_LIMIT
        from cf.hosted.ucreg_core import RegistryError

        class Headers:
            def __init__(self, fields=None): self.fields = dict(fields or {})
            @classmethod
            def new(cls): return cls()
            def get(self, key): return self.fields.get(key)
            def set(self, key, value): self.fields[key] = value

        class NativeCookieHeaders(Headers):
            def __init__(self):
                super().__init__()
                self.cookies = []
            def set(self, key, value):
                if key.lower() == 'set-cookie': self.cookies = [value]
                super().set(key, value)
            def append(self, key, value):
                if key.lower() != 'set-cookie': raise AssertionError('Unexpected appended header')
                self.cookies.append(value)

        class Chunk:
            def __init__(self, data): self.data=data; self.byteLength=len(data)
            def subarray(self, start, end): return Chunk(self.data[start:end])
            def to_py(self): return memoryview(self.data)

        class Stream:
            def __init__(self, data):
                self.data=data; self.chunks=iter((data[:3],data[3:])); self.reads=0
                self.cancelled=False; self.released=False; self.branches=None
            def getReader(self): return self
            async def read(self):
                self.reads += 1
                chunk = next(self.chunks,None)
                return SimpleNamespace(done=True) if chunk is None else SimpleNamespace(done=False,value=Chunk(chunk))
            def releaseLock(self): self.released=True
            def cancel(self):
                self.cancelled=True
                class Completion:
                    def __await__(self):
                        yield from ()
                return Completion()
            def tee(self):
                self.branches=(Stream(self.data),Stream(self.data))
                return self.branches

        calls = []
        image = 'https://cards.scryfall.io/example.jpg'
        archive_bytes = io.BytesIO()
        with zipfile.ZipFile(archive_bytes,'w') as zipped:
            zipped.writestr('Cards/WIZCST/Cards.csv','name,uci\nDragon,fixture')
        archive = Stream(archive_bytes.getvalue())
        length = str(len(archive.data))
        upstream = SimpleNamespace(status=200,headers=Headers({'Content-Type':'application/zip','Content-Length':length,'Set-Cookie':'secret=upstream'}),body=archive)
        async def fetch(url, options):
            calls.append((url,options))
            self.assertEqual(options['redirect'],'error')
            self.assertEqual(set(options['headers'].fields),{'Accept','Accept-Encoding'})
            return upstream
        class BridgeError(Exception): pass
        bridge = {
            'workers':SimpleNamespace(DurableObject=object,Response=lambda body,status,headers:SimpleNamespace(body=body,status=status,headers=SDKResponseHeaders(headers)),WorkerEntrypoint=object),
            'pyodide.ffi':SimpleNamespace(create_proxy=lambda fn:fn,JsException=BridgeError,to_js=lambda value,**kwargs:bytes(value) if isinstance(value,memoryview) else value),
            'js':SimpleNamespace(fetch=fetch,Headers=Headers,AbortSignal=SimpleNamespace(timeout=lambda ms:ms),
                Request=SimpleNamespace(new=lambda *args: self.fail('Denied asset must not construct an upstream request')),
                Response=SimpleNamespace(new=lambda body,init:SimpleNamespace(body=body,status=init['status'],headers=NativeCookieHeaders())),Object=SimpleNamespace(fromEntries=dict))}
        with patch.dict(sys.modules,bridge):
            worker=runpy.run_path(str(SERVER/'cf/hosted/cloudflare_worker_probe.py'))['Default']()
            worker.env=SimpleNamespace(APPLICATION_MODE='staging', STAGING_BUILD_SHA256='a'*64)
            def read(path,method='GET'):
                request=SimpleNamespace(method=method,url=STAGING_ORIGIN+path,headers=Headers({'Cookie':'private','Authorization':'private'}))
                return asyncio.run(worker.staging_public_registry(request))
            response=read('/api/universe/public-registry')
            self.assertEqual(calls[-1][0],PUBLIC_REGISTRY_URL)
            self.assertIs(response.body,archive.branches[1])
            self.assertEqual(response.body.data,archive.data)
            self.assertEqual(response.body.reads,0)
            self.assertEqual(archive.branches[0].reads,2)
            self.assertTrue(archive.branches[0].cancelled)
            self.assertTrue(archive.branches[0].released)
            self.assertFalse(response.body.cancelled)
            self.assertIsNone(response.headers.get('Set-Cookie'))
            self.assertEqual(response.headers.get('Content-Type'),'application/zip')
            for mime in ('binary/octet-stream','application/x-zip','', 'application/octet-stream'):
                upstream.headers.set('Content-Type',mime)
                upstream.body=Stream(archive.data)
                response=read('/api/universe/public-registry')
                self.assertEqual(response.body.data,archive.data)
                self.assertEqual(response.headers.get('Content-Type'),'application/zip')
            # MIME alone is not proof of a ZIP: reject HTML and truncated magic.
            for payload in (b'<html>error',b'PK\x03',b''):
                upstream.headers.set('Content-Type','application/zip')
                upstream.body=Stream(payload)
                with self.assertRaisesRegex(RegistryError,'invalid signature'):
                    read('/api/universe/public-registry')
                self.assertTrue(all(branch.cancelled for branch in upstream.body.branches))
            upstream.body=None
            with self.assertRaisesRegex(RegistryError,'body missing'): read('/api/universe/public-registry')
            upstream.body=Stream(archive.data)
            self.assertIsNone(read('/api/universe/public-registry','HEAD').body)
            self.assertIsNone(upstream.body.branches)
            for value in ('',str(PUBLIC_REGISTRY_LIMIT+1)):
                upstream.headers.set('Content-Length',value)
                with self.assertRaises(RegistryError): read('/api/universe/public-registry')
            upstream.headers.set('Content-Length',length)
            upstream.headers.set('Content-Encoding','gzip')
            with self.assertRaisesRegex(RegistryError,'identity encoding'): read('/api/universe/public-registry')
            upstream.headers.set('Content-Encoding','identity')
            path='/api/universe/public-image?'+urlencode({'url':image})
            upstream.headers.set('Content-Type','image/jpeg')
            upstream.body=Stream(b'\xff\xd8\xfffixture')
            response=read(path)
            self.assertEqual(calls[-1][0],image)
            self.assertEqual(response.body,b'\xff\xd8\xfffixture')
            self.assertIsNone(response.headers.get('Set-Cookie'))
            upstream.body=Stream(b'<html>not an image')
            with self.assertRaises(RegistryError): read(path)
            count=len(calls)
            with self.assertRaises(RegistryError): read('/api/universe/public-image?url=https://evil.example/image.jpg')
            self.assertEqual(len(calls),count)
            # Exercise the actual ingress gate, not only the registry helper.
            admission = {'status':401,'body':'{}'}
            async def dispatch(payload):
                method, url, headers, body, ip = json.loads(payload)
                self.assertEqual((method,url),('GET',STAGING_ORIGIN+'/api/v1/accounts/me'))
                return json.dumps(admission)
            worker.env=SimpleNamespace(ACCOUNTS=SimpleNamespace(getByName=lambda name:SimpleNamespace(dispatch_staging=dispatch)), APPLICATION_MODE='staging', STAGING_BUILD_SHA256='a'*64)
            def ingress(path):
                request=SimpleNamespace(method='GET',url=STAGING_ORIGIN+path,headers=Headers({'Cookie':'fixture'}))
                result = asyncio.run(worker.fetch(request))
                self.assertEqual(result.headers.get('X-CinterForge-Staging-Build'),'a'*64)
                return result
            for status in (401,403):
                admission.update(status=401 if status==401 else 200,body=json.dumps({'staging_access':False}))
                for path in ('/api/universe/public-registry','/api/universe/public-image?'+urlencode({'url':image})):
                    self.assertEqual(ingress(path).status,status)
                self.assertEqual(len(calls),count)
            admission.update(status=200,body=json.dumps({'staging_access':True}))
            upstream.body=Stream(archive.data)
            response=ingress('/api/universe/public-registry')
            self.assertEqual(response.status,200)
            self.assertEqual(response.body.data,archive.data)
            self.assertEqual(len(calls),count+1)

            # Direct denied asset and successful account/API responses take
            # the Python Response path, not the native streaming asset path.
            admission.update(status=401,body='{}')
            self.assertEqual(ingress('/terminal-games/index.html').status,401)
            self.assertEqual(ingress('/bootstrap').status,404)
            admission.update(status=200,body=json.dumps({'staging_access':False}))
            self.assertEqual(ingress('/terminal-games/index.html').status,403)
            self.assertEqual(ingress('/codeoss/index.html').status,403)

            async def account_dispatch(payload):
                method, url, headers, body, ip = json.loads(payload)
                self.assertEqual(method,'GET')
                if url.endswith('/api/v1/accounts/me'):
                    return json.dumps({'status':200,'body':'{}','headers':{'Cache-Control':'no-store'}})
                self.assertEqual(url,STAGING_ORIGIN+'/api/v1/auth/callback/discord?state=fixture&code=fixture')
                return json.dumps({'status':303,'body':'','headers':{'Location':STAGING_ORIGIN+'/',
                    'Cache-Control':'no-store','Set-Cookie':'session=fixture; Path=/; HttpOnly'},
                    'flow_cookie':'flow=; Path=/api/v1/auth/; Max-Age=0'})
            worker.env.ACCOUNTS=SimpleNamespace(getByName=lambda name:SimpleNamespace(dispatch_staging=account_dispatch))
            self.assertEqual(ingress('/api/v1/accounts/me').status,200)
            redirect=ingress('/api/v1/auth/callback/discord?state=fixture&code=fixture')
            self.assertEqual(redirect.status,303)
            self.assertEqual(redirect.headers.get('Location'),STAGING_ORIGIN+'/')
            self.assertEqual(redirect.headers.cookies,
                ['session=fixture; Path=/; HttpOnly; Secure','flow=; Path=/api/v1/auth/; Max-Age=0; Secure'])
            self.assertEqual(redirect.headers.get('Strict-Transport-Security'),'max-age=31536000')
            # Same response construction for local and hosted linking. The
            # SDK stand-in deliberately has no append or set methods.
            result={'status':200,'body':'{}','headers':{'Set-Cookie':'session=fixture','Cache-Control':'no-store'},
                    'flow_cookie':'flow=fixture'}
            local=worker.account_response(result)
            self.assertEqual(local.headers.cookies,['session=fixture','flow=fixture'])
            self.assertIsNone(local.headers.get('X-CinterForge-Staging-Build'))
            hosted=worker.account_response(result,hosted=True)
            self.assertEqual(hosted.headers.cookies,['session=fixture','flow=fixture'])
            self.assertEqual(hosted.headers.get('X-CinterForge-Staging-Build'),'a'*64)

    def test_crypto_contract(self):
        # Run the same contract executed by the real Worker fixture, but do
        # not count this CPython reference test as a WASM acceptance result.
        check_crypto()
        # A newly generated password record must also be readable by the old
        # hashlib implementation, including on native installations not yet
        # updated. Compare against the independent CPython implementation.
        from cf.hosted.ucreg_core import password_hash
        password = 'synthetic compatibility password é'
        algorithm, rounds, salt, key = password_hash(password).split(':')
        self.assertEqual((algorithm, rounds), ('pbkdf2-sha256', '600000'))
        self.assertEqual(len(bytes.fromhex(salt)), 32)
        self.assertEqual(key, hashlib.pbkdf2_hmac('sha256', password.encode(),
                                                 bytes.fromhex(salt), 600000).hex())

    def test_generated_fixture_is_private(self):
        with reference_folder() as folder:
            project = Path(folder)
            prepare_fixture(project)
            config = json.loads((project / 'wrangler.jsonc').read_text())
            self.assertFalse((project / 'wrangler.json').exists())
            self.assertTrue((project / config['main']).is_file())
            self.assertEqual(config['compatibility_flags'], ['python_workers'])
            self.assertFalse(config['workers_dev'])
            self.assertFalse(config['preview_urls'])
            self.assertNotIn('routes', config)
            import tomllib
            project_config = tomllib.loads((project / 'pyproject.toml').read_text())['project']
            self.assertEqual(config['compatibility_date'], '2026-12-23')
            self.assertEqual(project_config['requires-python'], '>=3.14,<3.15')
            self.assertEqual(set(project_config['dependencies']), {
                'bcrypt==5.0.0', 'cryptography==47.0.0', 'pyjwt==2.15.1',
                'cffi==2.0.0', 'pycparser==3.0', 'six==1.17.0', 'workers-runtime-sdk==1.9.7'})
            self.assertEqual(config['migrations'][0]['new_sqlite_classes'], ['CompatibilityObject', 'AccountObject'])
            self.assertEqual({p.relative_to(project).as_posix() for p in project.rglob('*') if p.is_file()}, {
                'wrangler.jsonc', 'pyproject.toml', 'src/main.py', 'src/cf/__init__.py',
                'src/cf/hosted/accounts.py', 'src/cf/hosted/ucreg_core.py',
                'src/cf/hosted/cloudflare_probe.py', 'src/cf/hosted/account_api.py',
                'src/cf/hosted/cloudflare_account.py', 'src/cf/hosted/federation.py',
                'src/cf/hosted/public_registry.py'})


    def test_federation_callback_relay_is_fixed_and_stateless(self):
        from cf.hosted import federation_publish as gate
        try:
            node = gate.relay_node()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        verify_relay_contract(node, SERVER/'cf/hosted/federation_relay.mjs')

    def test_publish_relay_guard_is_early_and_recovers_only_on_failure(self):
        from cf.hosted import federation_publish as gate
        for owner, args, expected in (
            ('terminal', ['all','dev'], False), ('terminal', ['all','all'], False),
            ('terminal', ['all','all','publish','beta'], True),
            ('terminal', ['all','all','publish'], False),
            ('terminal', ['publish','cfterminal','all','internal'], True),
            ('terminal', ['publish','devtools','public'], True),
            ('terminal', ['publish','world','Candlewood','beta'], True),
            ('terminal', ['publish','stories','internal'], True),
            ('terminal', ['host','publish','all','--channel','production'], True),
            ('terminal', ['publish','cfterminal','all','dryrun'], False),
            ('server', ['all','runtimeenv','mac','publish','release'], True),
            ('server', ['publish','sdk','internal'], True),
            ('server', ['steam-publish','--dry-run'], False),
            ('plugins', ['all','UCReg'], True), ('plugins', ['all','all','publish','beta'], True),
            ('craftmaster', ['publish','interserver','[REDACTED]'], True),
            ('craftmaster', ['deploy','beta','interserver'], True),
            ('craftmaster', ['publish','world'], False), ('craftmaster', ['all','linux'], False),
        ):
            with self.subTest(owner=owner,args=args):
                self.assertEqual(gate.requested(owner,args),expected)
        for action in ('setup','build','stage','test','run'):
            for owner in ('server','terminal','plugins','craftmaster'):
                self.assertFalse(gate.requested(owner,[action,'all']))
        # Do not involve real provider endpoints or deployment credentials.
        with patch.object(gate,'healthy',return_value=True), patch.object(gate,'FederationTarget') as owner:
            gate.require_live()
            owner.assert_not_called()
        with reference_folder() as folder:
            instance = gate.FederationTarget(folder)
            source = gate.SOURCE.read_bytes()
            with patch.object(gate,'FederationTarget',return_value=instance), patch.object(gate,'healthy',side_effect=[False,True]), patch.object(gate,'install') as install:
                gate.require_live()
                install.assert_called_once_with(source)
            with patch.object(gate,'FederationTarget',return_value=instance), patch.object(gate,'healthy',return_value=False), patch.object(gate,'install') as install, patch.object(gate.time,'sleep'):
                with self.assertRaisesRegex(RuntimeError,'publication stopped before upload'):
                    gate.require_live()
                install.assert_called_once_with(source)
            with patch.object(gate,'FederationTarget',return_value=instance), patch.object(gate,'healthy',return_value=False), patch.object(gate,'install',side_effect=RuntimeError('insufficient permission')):
                with self.assertRaisesRegex(RuntimeError,'insufficient permission'):
                    gate.require_live()

    def test_federation_owner_lifecycle_uses_tested_stage_and_only_publishes_explicitly(self):
        from cf.hosted import federation_publish as gate
        # Exercise the public launcher without site initialization: a host
        # that happens to preload stdlib http can mask direct-script shadowing
        # by cf/hosted/http.py. Reject incomplete arguments before any I/O.
        import os, shlex, subprocess
        with reference_folder() as folder:
            if os.name != 'nt':
                python = folder / 'python3'
                python.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -S "$@"\n')
                python.chmod(0o755)
                env = dict(os.environ, PATH=str(folder) + os.pathsep + os.environ.get('PATH', ''))
                result = subprocess.run([str(SERVER / 'Cinter'), 'all', 'federation', 'publish'],
                                        cwd=folder, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('all federation accepts only publish <channel>', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
            result = subprocess.run([sys.executable, '-S', '-B', '-m', 'cf.hosted.federation_publish',
                                     'server', 'publish', 'sdk', 'dryrun'], cwd=SERVER,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')
        with reference_folder() as folder:
            instance = gate.FederationTarget(folder)
            source = gate.SOURCE.read_bytes()
            authored = folder/'Authored.mjs'
            authored.write_bytes(source)
            with patch.object(gate,'SOURCE',authored), patch.object(gate,'healthy') as health, patch.object(gate,'install') as install:
                with self.assertRaisesRegex(RuntimeError,'Test'):
                    instance.publish('beta')
                instance.setup()
                instance.build()
                instance.stage()
                with self.assertRaisesRegex(RuntimeError,'Test'):
                    instance.publish('beta')
                instance.test()
                original = instance.staged.read_bytes()
                times = (instance.built.stat().st_mtime_ns, instance.staged.stat().st_mtime_ns)
                instance.build(); instance.stage(); instance.test()
                self.assertEqual(times,(instance.built.stat().st_mtime_ns, instance.staged.stat().st_mtime_ns))
                instance.publish('dryrun')
                health.assert_not_called(); install.assert_not_called()
                # Authored source edits after testing do not reject a sealed publication.
                authored.write_bytes(source + b'\n// New source revision\n')
                health.return_value = True
                instance.publish('beta')
                install.assert_called_once_with(original)
                health.assert_called_once_with(report=instance.report)
                instance.build(); instance.stage()
                with self.assertRaisesRegex(RuntimeError,'Test'):
                    instance.publish('beta')
                install.assert_called_once_with(original)
                instance.test()
                self.assertEqual(instance.accepted(), authored.read_bytes())
                # A corrupt Stage never becomes deployable or reaches the provider.
                instance.staged.write_bytes(b'broken')
                with self.assertRaisesRegex(RuntimeError,'Test'):
                    instance.publish('beta')
                install.assert_called_once_with(original)

    def test_publish_relay_health_and_install_are_scoped(self):
        from cf.hosted import federation_publish as gate
        from urllib.parse import urlsplit
        seen = []
        def reply(url, *, method='GET', data=None, headers=None):
            seen.append((url,method))
            header = {'Cache-Control':'no-store, private','Referrer-Policy':'no-referrer'}
            if url.endswith('/health'):
                return 200,header,b'CinterForge federation relay v1'
            parts = urlsplit(url)
            query = data.decode() if method == 'POST' else parts.query
            return 303,{**header,'Location':gate.LOCAL+parts.path.rsplit('/',1)[1]+'?'+query},b''
        with patch.object(gate,'request',side_effect=reply):
            self.assertTrue(gate.healthy())
        self.assertEqual([method for _,method in seen],['GET','POST','GET'])
        self.assertTrue(all(url.startswith(gate.PUBLIC) for url,_ in seen))
        with patch.object(gate,'request',return_value=(200,{},b'CinterForge federation relay v1')):
            self.assertFalse(gate.healthy())
        # A successful API deployment is not evidence of public reachability.
        # Each failing probe identifies the exact phase/check without logging
        # arbitrary response values (including potential callback credentials).
        import socket, ssl, urllib.error
        marker = b'CinterForge federation relay v1'
        safe = {'Cache-Control': 'no-store, private', 'Referrer-Policy': 'no-referrer'}
        for responses, expected in (
            ([(404, {}, b'private response')], 'GET health: HTTP 404'),
            ([(200, safe, b'private response')], 'GET health: HTTP 200 but response is not'),
            ([(200, {}, marker)], 'GET health: Health response missing Cache-Control'),
            ([(200, safe, marker), (403, {}, b'private response')], 'POST apple: HTTP 403'),
            ([(200, safe, marker), (303, {**safe, 'Location': 'https://other.example/?code=private'}, b'')], 'POST apple: HTTP 303 but callback Location differs'),
            ([urllib.error.URLError(socket.gaierror('private'))], 'GET health: DNS resolution failed'),
            ([urllib.error.URLError(ssl.SSLError('private'))], 'GET health: TLS verification'),
            ([TimeoutError('private')], 'GET health: HTTPS request timed out'),
        ):
            with self.subTest(expected=expected), patch.object(gate, 'request', side_effect=responses):
                messages = []
                self.assertFalse(gate.healthy(report=messages.append))
                self.assertEqual(len(messages), 1)
                self.assertIn(expected, messages[0])
                self.assertNotIn('private', messages[0])
        def changed_header(url, **kwargs):
            status, headers, body = reply(url, **kwargs)
            if '/cloudflare?' in url:
                headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
            return status, headers, body
        with patch.object(gate, 'request', side_effect=changed_header):
            messages = []
            self.assertFalse(gate.healthy(report=messages.append))
            self.assertIn('GET cloudflare: Callback response missing exact Referrer-Policy', messages[0])
        zone, account = 'a'*32, 'b'*32
        target = {'id':zone,'name':'ucreg.io','status':'active','account':{'id':account}}
        calls = []
        def api(token, method, path, payload=None, **kwargs):
            self.assertEqual(token,'fixture-token')
            calls.append((method,path,payload,kwargs))
            if path == '/zones/'+zone:
                return target
            if method == 'GET':
                return [{'pattern':'ucreg.io/*','script':'existing-site'}]
            return {}
        with patch.object(gate,'credentials',return_value=('fixture-token',zone,account)), patch.object(gate,'cf_request',side_effect=api):
            gate.install(gate.SOURCE.read_bytes())
        self.assertEqual([c[0] for c in calls],['GET','GET','PUT','POST','POST'])
        self.assertEqual(calls[2][1],'/accounts/'+account+'/workers/scripts/'+gate.SCRIPT)
        self.assertIn(b'"main_module": "federation_relay.mjs"',calls[2][2])
        self.assertIn(b'"enabled": false',calls[2][2])
        self.assertEqual(calls[3][2],{'enabled':False,'previews_enabled':False})
        self.assertEqual(calls[4][2],{'pattern':gate.ROUTE,'script':gate.SCRIPT})
        with patch.object(gate,'credentials',return_value=('fixture-token',zone,account)), patch.object(gate,'cf_request',side_effect=[target,[{'pattern':gate.ROUTE,'script':'other-owner'}]]) as api:
            with self.assertRaisesRegex(RuntimeError,'conflicts'):
                gate.install(gate.SOURCE.read_bytes())
            self.assertEqual(api.call_count,2)
        with patch.object(gate,'credentials',return_value=('fixture-token',zone,account)), patch.object(gate,'cf_request',return_value={**target,'name':'other.example'}) as api:
            with self.assertRaisesRegex(RuntimeError,'not the active ucreg.io zone'):
                gate.install(gate.SOURCE.read_bytes())
            api.assert_called_once()

    def test_worker_api_failure_identifies_endpoint_and_numeric_codes_without_secrets(self):
        from cf.hosted import federation_publish as gate
        for method, path, expected in (
            ('PUT', '/accounts/private-account/workers/scripts/private-worker', '/accounts/{account}/workers/scripts/{worker}'),
            ('PUT', '/accounts/private-account/workers/domains', '/accounts/{account}/workers/domains'),
            ('DELETE', '/accounts/private-account/workers/domains/private-id', '/accounts/{account}/workers/domains/{domain}'),
            ('GET', '/zones/private-zone/dns_records?name=private-query', '/zones/{zone}/dns_records'),
            ('POST', '/accounts/private-account/workers/assets/upload?base64=true', '/accounts/{account}/workers/assets/upload'),
            ('POST', '/unknown/private-path', 'unrecognized endpoint'),
        ):
            with self.subTest(method=method, expected=expected), patch.object(gate, 'request', return_value=(403, {}, json.dumps({
                'success': False, 'errors': [{'code': 10000, 'message': 'private response'},
                                              {'code': 'private code'}, {'code': True}, {'code': 10000}]
            }).encode())):
                with self.assertRaises(RuntimeError) as exc:
                    gate.cf_request('private-token', method, path, {'secret': 'private payload'})
                message = str(exc.exception)
                self.assertIn(f'{method} {expected} failed (HTTP 403)', message)
                self.assertIn('Cloudflare error codes: 10000;', message)
                self.assertNotIn('private', message)
        for response in ((403, {}, b'private HTML'), (200, {}, b'{"success":false}'),
                         (403, {}, b'{"errors":null}')):
            with patch.object(gate, 'request', return_value=response):
                with self.assertRaisesRegex(RuntimeError, 'Cloudflare error codes: not returned'):
                    gate.cf_request('private-token', 'PUT', '/accounts/private-account/workers/domains')
        with patch.object(gate, 'request', return_value=(200, {}, b'{"success":true,"result":{"id":"fixture"}}')):
            self.assertEqual(gate.cf_request('token', 'PUT', '/accounts/account/workers/domains'), {'id': 'fixture'})

    def test_cloudflare_empty_delete_response_is_not_a_false_failure(self):
        from cf.hosted import federation_publish as gate
        path='/accounts/account/workers/domains/domain'
        with patch.object(gate,'request',return_value=(204,{},b'')):
            self.assertIsNone(gate.cf_request('token','DELETE',path))
            for method in ('GET','PUT','POST'):
                with self.assertRaisesRegex(RuntimeError,'HTTP 204'):
                    gate.cf_request('token',method,path)
        for status,body in ((403,b''),(204,b'{"success":false}'),(200,b'')):
            with patch.object(gate,'request',return_value=(status,{},body)):
                with self.assertRaises(RuntimeError): gate.cf_request('token','DELETE',path)

    def test_if_publish_confirms_route_before_preflight_output(self):
        from cf.hosted import federation_publish as gate
        from cf.build_cinterforge.interactiveFiction import publish_interactive_fiction as publisher
        def unavailable():
            print('[AUTH PUBLISH] Checking live federation callback service')
            raise RuntimeError('fixture unavailable')
        output = io.StringIO()
        with patch.object(sys, 'argv', ['publish_interactive_fiction', '--repo-root', str(SERVER.parent),
                '--config', 'unused.json', '--channel', 'beta']), patch.object(gate, 'require_live', side_effect=unavailable) as check, redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, 'fixture unavailable'):
                publisher.main()
        self.assertEqual(output.getvalue().splitlines(), [
            '[if-publish] Channel beta: cinterforge/CinterForgeServer/Distribution/beta/InteractiveFiction',
            '[AUTH PUBLISH] Checking live federation callback service'])
        check.assert_called_once_with()

    def test_runtime_gate_has_no_side_effects(self):
        with reference_folder() as folder:
            instance = target.Target(folder)
            with patch.object(target, 'download') as acquire:
                with self.assertRaisesRegex(RuntimeError, 'Missing candidate archive'):
                    instance.test()
                acquire.assert_not_called()
            self.assertEqual(list(folder.iterdir()), [])

    def test_candidate_lifecycle_and_integrity(self):
        # Only the external package catalog and downloads are substituted.
        # These are synthetic archives, not evidence of real WASM execution.
        def wheel_bytes(name, filename):
            module = name.replace('-', '_')
            version = filename.split('-')[1]
            dist = f'{module}-{version}.dist-info'
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr(f'{dist}/METADATA', f'Name: {name}\nVersion: {version}\n')
                if name == 'six':
                    archive.writestr(f'{dist}/WHEEL', 'Tag: py2-none-any\nTag: py3-none-any\n')
                    archive.writestr('six.py', '')
                else:
                    archive.writestr(f'{dist}/WHEEL', 'Tag: ' + '-'.join(filename[:-4].split('-')[-3:]) + '\n')
                    archive.writestr(f'{module}/__init__.py', '')
                if name == 'workers-runtime-sdk':
                    # Inert sentinel: vendoring preserves bytes, not execution.
                    archive.writestr('_workers_sdk_patch_loader.pth', 'import synthetic_sdk_hook\n')
                    archive.writestr('another_sdk_hook.pth', 'import another_synthetic_hook\n')
                    archive.writestr('workers/data.pyc', b'synthetic SDK bytecode')
                    archive.writestr('workers/data.bin', b'synthetic SDK data')
                if target.ABI in filename:
                    archive.writestr(f'{module}/test.so', b'\x00asm\x01\x00\x00\x00')
            return output.getvalue()

        catalog = {'info': {'version': '314.0.0', 'python': '3.14.0',
                            'abi_version': '2026_0', 'arch': 'wasm32'}, 'packages': {}}
        content = {}
        pure = {}
        for name, filename in target.PYODIDE_WHEELS.items():
            data = wheel_bytes(name, filename)
            content[target.CATALOG_URL + filename] = data
            catalog['packages'][name] = {'file_name': filename, 'version': filename.split('-')[1],
                'install_dir': 'site', 'depends': [], 'sha256': hashlib.sha256(data).hexdigest()}
        # Observed upstream closure, including the dependency rejected on Mac.
        catalog['packages']['cryptography']['depends'] = ['cffi', 'six']
        catalog['packages']['cffi']['depends'] = ['pycparser']
        for name, (filename, url, _) in target.PURE_WHEELS.items():
            data = wheel_bytes(name, filename)
            content[url] = data
            pure[name] = (filename, url, hashlib.sha256(data).hexdigest())
        content[target.CATALOG_URL + 'pyodide-lock.json'] = json.dumps(catalog).encode()
        # The runtime artifact is an inert synthetic gzip, never executed.
        runtime_archive = gzip.compress(b'synthetic workerd executable')
        runtime_bundle = b'synthetic runtime bundle'
        asset = 'workerd-synthetic.gz'
        host = (platform.system(), platform.machine().lower())
        content[runtime.RELEASE + asset] = runtime_archive
        content[runtime.BUNDLE_URL] = runtime_bundle
        with (reference_folder() as folder, patch.object(target, 'PURE_WHEELS', pure),
              patch.object(runtime, 'ASSETS', {host: (asset, hashlib.sha256(runtime_archive).hexdigest())}),
              patch.object(runtime, 'BUNDLE_SHA', hashlib.sha256(runtime_bundle).hexdigest()),
              redirect_stdout(io.StringIO())):
            instance = target.Target(folder)
            def fetch(url, path, **kwargs):
                path.write_bytes(content[url])
            with (patch.object(target, 'download', side_effect=fetch) as acquire,
                  patch.object(runtime, 'download', side_effect=fetch) as runtime_acquire):
                with self.assertRaisesRegex(RuntimeError, 'Missing Pyodide catalog'):
                    instance.build()
                acquire.assert_not_called()
                instance.setup()
                self.assertEqual(acquire.call_count, 8)
                self.assertEqual(runtime_acquire.call_count, 2)
                instance.setup()
                self.assertEqual(acquire.call_count, 8)
                self.assertEqual(runtime_acquire.call_count, 2)
                instance.build()
                first = instance.built.read_bytes()
                instance.build()
                self.assertEqual(first, instance.built.read_bytes())
                instance.stage()
                self.assertEqual(first, instance.staged.read_bytes())
                instance.verify(instance.staged)
                with zipfile.ZipFile(instance.staged) as archive:
                    receipt = json.loads(archive.read(target.RECEIPT))
                    self.assertFalse(receipt['runtime_accepted'])
                    self.assertFalse(receipt['deployment_authorized'])
                    self.assertIn('python_modules/bcrypt/test.so', archive.namelist())
                    self.assertIn('python_modules/six.py', archive.namelist())
                    hook = 'python_modules/_workers_sdk_patch_loader.pth'
                    self.assertEqual(archive.read(hook), b'import synthetic_sdk_hook\n')
                    self.assertEqual(receipt['files'][hook], hashlib.sha256(archive.read(hook)).hexdigest())
                    # Every file from the official SDK wheel is preserved.
                    with zipfile.ZipFile(io.BytesIO(content[pure['workers-runtime-sdk'][1]])) as sdk:
                        for member in sdk.namelist():
                            self.assertEqual(archive.read('python_modules/' + member), sdk.read(member))
                    self.assertEqual(receipt['wheels']['six']['filename'],
                                     'six-1.17.0-py2.py3-none-any.whl')
                    self.assertEqual(set(receipt['files']), set(archive.namelist()) - {target.RECEIPT})
                tool = runtime.Runtime(folder)
                self.assertEqual(tool.binary.read_bytes(), b'synthetic workerd executable')
                tool.binary.write_bytes(b'corrupt executable')
                with patch.object(runtime.subprocess, 'Popen') as start:
                    with self.assertRaisesRegex(RuntimeError, 'Missing or stale workerd executable'):
                        instance.test()
                    start.assert_not_called()
                self.assertEqual(runtime_acquire.call_count, 2)
                instance.setup()
                self.assertEqual(runtime_acquire.call_count, 2)
                tool.verify()
                # The real runtime is not present. Only verify the controller
                # receives the exact staged files, not a rebuilt artifact.
                with patch.object(runtime, 'run') as run:
                    instance.test()
                    self.assertEqual(run.call_args.args[1], instance.verify(instance.staged))
                self.assertEqual(runtime_acquire.call_count, 2)
                # Corrupt input fails before replacing either prepared artifact.
                bad = instance.cache / target.PYODIDE_WHEELS['bcrypt']
                bad.write_bytes(b'corrupt wheel')
                with self.assertRaisesRegex(RuntimeError, 'Missing or stale'):
                    instance.build()
                with self.assertRaisesRegex(RuntimeError, 'Missing or stale'):
                    instance.stage()
                self.assertEqual(first, instance.built.read_bytes())
                self.assertEqual(first, instance.staged.read_bytes())
                self.assertEqual(acquire.call_count, 8)
                instance.setup()
                self.assertEqual(acquire.call_count, 9)
                instance.built.write_bytes(b'corrupt archive')
                with self.assertRaises(zipfile.BadZipFile):
                    instance.stage()
                self.assertEqual(first, instance.staged.read_bytes())
                self.assertFalse(any(part.startswith('.') for path in folder.rglob('*')
                                     for part in path.relative_to(folder).parts))

    def test_reject_unreviewed_catalog_and_wheel_layout(self):
        catalog = {'info': {'version': '314.0.0', 'python': '3.14.0',
                            'abi_version': '2026_0', 'arch': 'wasm32'}, 'packages': {}}
        for name, filename in target.PYODIDE_WHEELS.items():
            catalog['packages'][name] = {'file_name': filename, 'version': filename.split('-')[1],
                'install_dir': 'site', 'depends': [], 'sha256': 'a' * 64}
        # A compatible lock need not have the same release or patch version
        # as the interpreter. Missing informational fields also do not
        # authorize an unknown ABI or different wheel.
        self.assertEqual(set(target.wheel_plan(catalog)),
                         set(target.PYODIDE_WHEELS) | set(target.PURE_WHEELS))
        info = catalog['info']
        info.pop('version')
        info.pop('python')
        self.assertIn('bcrypt', target.wheel_plan(catalog))
        for field, value in [('abi_version', '2025_0'), ('abi_version', None),
                             ('arch', 'wasm64'), ('arch', None)]:
            with self.subTest(field=field, value=value):
                previous = info[field]
                info[field] = value
                with self.assertRaisesRegex(RuntimeError, 'Incompatible Pyodide catalog'):
                    target.wheel_plan(catalog)
                info[field] = previous
        entry = catalog['packages']['bcrypt']
        expected = entry['file_name']
        entry['file_name'] = 'bcrypt-5.0.0-cp313-cp313-pyemscripten_2025_0_wasm32.whl'
        with self.assertRaisesRegex(RuntimeError, 'does not match candidate wheel bcrypt'):
            target.wheel_plan(catalog)
        entry['file_name'] = expected
        catalog['packages']['cryptography']['depends'] = ['cffi', 'six']
        catalog['packages']['cffi']['depends'] = ['pycparser']
        self.assertIn('six', target.wheel_plan(catalog))
        entry['depends'] = ['unknown-package']
        catalog['packages']['cryptography']['depends'].append('another-unreviewed')
        with self.assertRaisesRegex(RuntimeError,
                                    'Unreviewed Pyodide dependencies: bcrypt:.*unknown-package.*cryptography:.*another-unreviewed'):
            target.wheel_plan(catalog)
        filename = target.PURE_WHEELS['six'][0]
        for tags in ['Tag: py2-none-any\n', 'Tag: py2-none-any\nTag: py3-none-any\nTag: cp314-none-any\n']:
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr('six-1.17.0.dist-info/METADATA', 'Name: six\nVersion: 1.17.0\n')
                archive.writestr('six-1.17.0.dist-info/WHEEL', tags)
            output.seek(0)
            with self.assertRaisesRegex(RuntimeError, 'Wheel identity/tag mismatch'):
                target.wheel_modules('six', filename, output)
        for name, value, error in [('../escape.py', b'', 'Unsafe'),
                                   ('.cache/file', b'', 'hidden'),
                                   ('bcrypt/native.so', b'ELF', 'Non-WASM'),
                                   ('arbitrary.pth', b'import arbitrary', 'Unsupported executable'),
                                   ('_workers_sdk_patch_loader.pth', b'import arbitrary', 'Unsupported executable'),
                                   ('bcrypt/test.pyc', b'', 'Unsupported executable')]:
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr(name, value)
            output.seek(0)
            with self.subTest(path=name), self.assertRaisesRegex(RuntimeError, error):
                target.wheel_modules('bcrypt', target.PYODIDE_WHEELS['bcrypt'], output)

        sdk_name = 'workers-runtime-sdk'
        filename, url, _ = target.PURE_WHEELS[sdk_name]
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('any_sdk_hook.pth', b'import synthetic_sdk_hook\n')
        output.seek(0)
        with self.assertRaisesRegex(RuntimeError, 'pinned wheel SHA-256'):
            target.wheel_modules(sdk_name, filename, output)
        # Even trusted vendor archives must not escape the artifact root.
        for unsafe in ('../escape.py', '.cache/file'):
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w') as archive:
                archive.writestr(unsafe, b'synthetic SDK file')
            digest = hashlib.sha256(output.getvalue()).hexdigest()
            output.seek(0)
            with patch.dict(target.PURE_WHEELS, {sdk_name: (filename, url, digest)}):
                with self.assertRaisesRegex(RuntimeError, 'Unsafe or hidden'):
                    target.wheel_modules(sdk_name, filename, output)

    def test_staging_materialization_carries_tested_build_fingerprint(self):
        with reference_folder() as folder:
            site=folder/'Site';site.mkdir()
            project=folder/'Config';project.mkdir()
            fingerprint='a'*64
            runtime.materialize(project,target.fixture_files(),'fixture',staging_site=site,
                staging_admin={'email':'admin@example.test','password':'fixture password'},staging_build_sha256=fingerprint)
            config=(project/'Probe.capnp').read_text()
            self.assertIn('(name = "STAGING_BUILD_SHA256", text = "'+fingerprint+'")',config)
            self.assertIn('(name = "ASSETS", service = "staging-assets")',config)

    def test_runtime_controller_restarts_and_rejects_invalid_results(self):
        # A synthetic external process exercises the actual host controller,
        # HTTP requests, failure propagation and cleanup. It is NOT workerd,
        # SQLite DO, crypto or cloud acceptance.
        code = """from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import re, sys
config = Path('Probe.capnp').read_text()
token = re.search(r'PROBE_TOKEN", text = "([a-f0-9]+)"', config).group(1)
port = int(re.search(r'127.0.0.1:([0-9]+)', config).group(1))
state = Path('Data/id')
class Handler(BaseHTTPRequestHandler):
    def do_GET(self): self.handle_request()
    def do_POST(self): self.handle_request()
    def handle_request(self):
        status, value = 404, 'Not found'
        if self.headers.get('X-Cinter-Probe') == token:
            if self.command == 'GET' and self.path == '/ready':
                status, value = 200, 'CinterForge Cloudflare compatibility fixture'
            elif self.command == 'POST' and self.path == '/seed':
                status, value = 200, 'A12345'
                state.write_text(value)
            elif self.command == 'POST' and self.path == '/verify' and state.is_file():
                status, value = 200, state.read_text()
                if sys.argv[1] == 'bad-restart' and Path('Restart.log').exists():
                    value = 'B12345'
        self.send_response(status)
        self.end_headers()
        self.wfile.write(value.encode())
HTTPServer.allow_reuse_address = True
HTTPServer(('127.0.0.1', port), Handler).serve_forever()
"""
        with reference_folder() as folder, redirect_stdout(io.StringIO()):
            # A verified fixture is the real authored closure; synthetic
            # vendor entries exercise text and binary module materialization.
            files = target.fixture_files()
            files['python_modules/example/__init__.py'] = b''
            files['python_modules/example/native.so'] = b'\x00asm'
            files['python_modules/_workers_sdk_patch_loader.pth'] = b'import synthetic_sdk_hook\n'
            project = folder/'ConfigCheck'
            project.mkdir()
            runtime.materialize(project, files, '1234')
            config = (project/'Probe.capnp').read_text()
            self.assertIn('(name = "main.py", pythonModule = embed "src/main.py")', config)
            self.assertIn('(name = "cf/hosted/accounts.py", pythonModule = embed "src/cf/hosted/accounts.py")', config)
            self.assertIn('(name = "python_modules/example/native.so", data = embed "python_modules/example/native.so")', config)
            self.assertIn('(name = "python_modules/_workers_sdk_patch_loader.pth", data = embed "python_modules/_workers_sdk_patch_loader.pth")', config)
            self.assertEqual((project/'python_modules/_workers_sdk_patch_loader.pth').read_bytes(),
                             b'import synthetic_sdk_hook\n')
            self.assertNotIn('Candidate.json', config)
            self.assertIn('enableSql = true', config)
            self.assertIn('network = (allow = [])', config)
            self.assertIn('127.0.0.1:20384', config)
            # Isolate only the upstream executable and its verified inputs.
            class SyntheticRuntime:
                bundle = folder/'Runtime'/'synthetic.bundle'
                def verify(self):
                    pass
                def command(self):
                    return [sys.executable, '-B', '-c', code, self.mode]
            fake = SyntheticRuntime()
            fake.bundle.parent.mkdir()
            fake.bundle.write_bytes(b'synthetic')
            fake.mode = 'ok'
            with patch.object(runtime, 'exercise_application', return_value={}) as exercise, patch.object(runtime, 'verify_application') as verify:
                runtime.run(fake, files, folder)
                exercise.assert_called_once()
                verify.assert_called_once()
                self.assertFalse(list(folder.glob('WorkerdTest-*')))
                fake.mode = 'bad-restart'
                with self.assertRaisesRegex(RuntimeError, 'did not survive workerd restart'):
                    runtime.run(fake, files, folder)
            self.assertFalse(list(folder.glob('WorkerdTest-*')))

    def test_private_local_migration_preserves_discord_grant(self):
        from cf.hosted.account_api import import_local_snapshot
        with reference_folder() as folder:
            source=folder/'legacy.sqlite3'
            account=runtime.migration_fixture(source, {'email':'migration@example.test','password':'fixture password'})
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("INSERT INTO linked_identities(provider,subject,account_id) VALUES ('discord','123',?)",(account,))
            empty=runtime.legacy_snapshot(source)
            self.assertEqual(len(empty['tables']['linked_identities'][0]),5)
            grant='{"fixture":"private grant"}'
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("UPDATE linked_identities SET discord_grant=?",(grant,))
            snapshot=runtime.legacy_snapshot(source)
            self.assertEqual(snapshot['tables']['linked_identities'][0][-1],grant)
            with closing(sqlite3.connect(folder/'destination.sqlite3')) as db:
                db.row_factory=sqlite3.Row
                db.execute('PRAGMA foreign_keys=ON')
                def transaction(callback):
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        return callback(db)
                self.assertTrue(import_local_snapshot(transaction,snapshot))
                self.assertEqual(db.execute('SELECT discord_grant FROM linked_identities').fetchone()[0],grant)
                self.assertFalse(import_local_snapshot(transaction,snapshot))

    def test_single_local_authority_migration_and_owner_lifecycle(self):
        # Exercise the actual Server owner, locks, private receipt, migration,
        # persistent storage and reuse. Substitute only the workerd executable
        # and its SQLite FFI with a real HTTP listener and CPython SQLite.
        import http.server
        import socket
        import threading
        import copy
        from unittest.mock import Mock
        from cf.hosted.cloudflare_account import AccountTransport
        from cf.hosted.ucreg_core import digest
        with reference_folder() as folder, redirect_stdout(io.StringIO()):
            builds = folder/'Builds'
            legacy = builds/'Applications/UCReg/Hosted/Data/ucreg.sqlite3'
            legacy.parent.mkdir(parents=True)
            admin = {'email':'migration@example.test','password':'existing fixture password'}
            account = runtime.migration_fixture(legacy, admin)
            session = 'b'*64
            with closing(sqlite3.connect(legacy)) as db, db:
                from cf.hosted.accounts import Accounts
                db.row_factory = sqlite3.Row
                db.execute('PRAGMA foreign_keys=ON')
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO sessions(digest,user_id,session_version,csrf,expires) VALUES (?,?,?,?,?)', (digest(session), 1, 0, 'c'*64, 2**31-1))
                Accounts.change_manual_grant(db, account, account, 'code', 'grant', 'migration fixture')
                db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)',('steam','76561198000000000',account))
                # Model the original version-2 legacy layout, before identity metadata.
                db.execute('ALTER TABLE linked_identities DROP COLUMN discord_grant')
                db.execute('ALTER TABLE linked_identities DROP COLUMN profile_email')
                db.execute('ALTER TABLE linked_identities DROP COLUMN profile_name')
            before = legacy.read_bytes()
            with socket.socket() as listener:
                listener.bind(('127.0.0.1',0)); port=listener.getsockname()[1]
            starts = []
            @contextmanager
            def reference_running(_runtime, project, token, phase, *, port=None):
                starts.append(port)
                database = runtime.account_root(builds)/'Data/reference.sqlite3'
                def transaction(callback):
                    with closing(sqlite3.connect(database)) as db, db:
                        db.row_factory=sqlite3.Row
                        db.execute('PRAGMA foreign_keys=ON')
                        db.execute('BEGIN IMMEDIATE')
                        return callback(db)
                adapter = AccountTransport(transaction)
                class Handler(http.server.BaseHTTPRequestHandler):
                    def do_GET(self): self.route()
                    def do_POST(self): self.route()
                    def route(self):
                        if self.headers.get('X-Cinter-Probe') != token:
                            self.send_error(404);return
                        if self.path == '/ready':
                            self.send_response(200);self.end_headers();self.wfile.write(runtime.READY.encode());return
                        result = adapter.dispatch(self.command,self.path,dict(self.headers),self.rfile.read(int(self.headers.get('Content-Length','0'))).decode())
                        self.send_response(result['status'])
                        for key,value in result['headers'].items(): self.send_header(key,value)
                        self.end_headers();self.wfile.write(result['body'].encode())
                    def log_message(self,*args): pass
                server = http.server.HTTPServer(('127.0.0.1',port), Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    yield Mock()
                finally:
                    server.shutdown();thread.join();server.server_close()
            # Actual materialize() needs an existing work directory, normally
            # provided by Stage. No native data or extra runtime is created.
            work=target.Target(builds).work;work.mkdir(parents=True)
            with patch.object(runtime,'ACCOUNT_PORT',port), patch.object(runtime,'Runtime',return_value=Mock()), \
                    patch.object(target.Target,'verify',return_value=target.fixture_files()), patch.object(runtime,'running',side_effect=reference_running):
                with runtime.local_application(builds) as (token, process):
                    self.assertEqual(runtime.active_owner(builds),token)
                    self.assertIsNotNone(process)
                    with runtime.local_application(builds) as (other, attached):
                        self.assertEqual(other,token);self.assertIsNone(attached)
                        self.assertEqual(starts,[port])
                    headers={'Cookie':'cinterforge_ucreg_session='+session}
                    me,_=runtime.json_account('GET','/api/v1/accounts/me',token,headers=headers,port=port)
                    self.assertEqual(me['cinterforge_id'],account)
                    self.assertEqual(me['entitlements'],['code'])
                    self.assertEqual(me['connected_identities'],[{'provider':'steam','reference':'76561198000000000','name':'','email':''}])
                    # The persisted active store gains metadata in place, not a new DB.
                    active_db = runtime.account_root(builds)/'Data/reference.sqlite3'
                    with closing(sqlite3.connect(active_db)) as db, db:
                        db.execute("UPDATE linked_identities SET profile_name='Fixture Persona' WHERE provider='steam'")
                    self.assertFalse((runtime.account_root(builds)/'local-admin.json').exists())
                    snapshot=runtime.legacy_snapshot(legacy)
                    changed=copy.deepcopy(snapshot)
                    changed['tables']['users'][0][1]='different@example.test'
                    runtime.json_account('POST','/bootstrap',token,{'snapshot':changed},status=409,port=port)
                    self.assertEqual(legacy.read_bytes(),before)
                self.assertFalse(runtime.owner_receipt(builds).exists())
                with runtime.local_application(builds) as (token, process):
                    me,_=runtime.json_account('GET','/api/v1/accounts/me',token,headers=headers,port=port)
                    self.assertEqual(me['cinterforge_id'],account)
                    self.assertEqual(me['entitlements'],['code'])
                    self.assertEqual(me['connected_identities'][0]['name'],'Fixture Persona')
                self.assertEqual(starts,[port,port])
                self.assertEqual(legacy.read_bytes(),before)
                self.assertFalse(runtime.owner_receipt(builds).exists())

    def test_native_authorization_cancellation_is_session_bound_and_final(self):
        # Exercise the real Worker request adapter and durable transaction policy
        # with local SQLite and a controlled upstream provider exchange.
        import asyncio
        from urllib.parse import parse_qs, urlsplit, urlencode
        from cf.hosted.cloudflare_account import AccountTransport, NATIVE_FLOW_COOKIE
        from cf.hosted.federation import FederationCore, native_schema
        from cf.hosted.ucreg import Registry
        from cf.hosted.ucreg_core import COOKIE, digest
        import time

        with reference_folder() as folder:
            registry = Registry.initialize(folder/'accounts.sqlite3', 'admin@example.test', 'fixture password')
            registry.apply(native_schema)
            origin = 'http://localhost:20380'
            settings = {'CINTER_AUTH_DISCORD_CLIENT_ID':'123456789',
                        'CINTER_AUTH_GOOGLE_CLIENT_ID':'fixture-client',
                        'CINTER_AUTH_GOOGLE_CLIENT_SECRET':'fixture-secret'}
            async def exercise():
                entered, release = asyncio.Event(), asyncio.Event()
                async def provider_http(method, url, *, data=None, headers=None):
                    if method == 'POST':
                        if data['code'] == 'slow':
                            entered.set()
                            await release.wait()
                        return 200, b'{"access_token":"fixture-token"}'
                    return 200, b'{"id":"1234567890","sub":"google-fixture","name":"Fixture User"}'
                transport = AccountTransport(registry.apply, federation=FederationCore(registry.apply, origin, settings, provider_http))
                async def client(path, body, session='', csrf=''):
                    return await transport.dispatch_federation('POST', path, {
                        'X-Cinter-Native-Federation':'client', 'Content-Type':'application/json',
                        'Cookie':f'{COOKIE}={session}' if session else '', 'X-CSRF-Token':csrf}, json.dumps(body))
                async def start(provider='discord', mode='login', session='', csrf=''):
                    result = await client('/api/v1/auth/start', {'provider':provider, 'mode':mode}, session, csrf)
                    self.assertEqual(result['status'],200,result)
                    return json.loads(result['body'])
                async def browser(target, proof=''):
                    return await transport.dispatch_federation('GET', target, {
                        'X-Cinter-Native-Federation':'browser', 'Cookie':proof}, '')
                async def launch(flow, provider='discord', code='ok'):
                    url = urlsplit(flow['url'])
                    result = await browser(url.path+'?'+url.query)
                    self.assertEqual(result['status'],303,result)
                    proof = result['headers']['Set-Cookie'].split(';',1)[0]
                    self.assertTrue(proof.startswith(NATIVE_FLOW_COOKIE+'='))
                    state = parse_qs(urlsplit(result['headers']['Location']).query)['state'][0]
                    return '/api/v1/auth/callback/'+provider+'?'+urlencode({'state':state,'code':code}), proof
                async def claim(flow, *, cancel=False, session=''):
                    return await client('/api/v1/auth/native/claim', {'claim':flow['claim'], 'cancel':cancel}, session)
                def counts(db):
                    return tuple(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in ('users','linked_identities','sessions'))
                initial = registry.apply(counts)

                # Closing before launch: no spent ticket, callback or claim can survive.
                flow = await start()
                self.assertEqual((await claim(flow,cancel='true'))['status'],400)
                self.assertEqual((await claim(flow,cancel=True,session='a'*64))['status'],401)
                self.assertEqual(json.loads((await claim(flow,cancel=True))['body']),{'status':'cancelled'})
                url = urlsplit(flow['url'])
                self.assertEqual((await browser(url.path+'?'+url.query))['status'],401)
                self.assertEqual((await claim(flow))['status'],401)
                # Closing the browser after launch must invalidate its callback.
                flow = await start()
                callback,proof = await launch(flow)
                self.assertEqual(json.loads((await claim(flow))['body']),{'status':'pending'})
                cancelled = await claim(flow,cancel=True)
                self.assertEqual(json.loads(cancelled['body']),{'status':'cancelled'})
                self.assertNotIn('Set-Cookie',cancelled['headers'])
                self.assertEqual((await browser(callback,proof))['status'],401)
                # A callback already exchanging its code cannot commit after cancellation.
                flow = await start()
                callback,proof = await launch(flow,code='slow')
                exchange = asyncio.create_task(browser(callback,proof))
                try:
                    await asyncio.wait_for(entered.wait(),2)
                    self.assertEqual(json.loads((await claim(flow,cancel=True))['body']),{'status':'cancelled'})
                finally:
                    release.set()
                self.assertEqual((await exchange)['status'],401)
                self.assertEqual(registry.apply(counts),initial)
                # A different provider can immediately authorize; if completion
                # won the race, cancellation must report/collect that result.
                flow = await start('google')
                callback,proof = await launch(flow,'google')
                self.assertEqual((await browser(callback,proof))['status'],200)
                completed = await claim(flow,cancel=True)
                self.assertEqual(json.loads(completed['body']),{'status':'complete'})
                self.assertIn('Set-Cookie',completed['headers'])
                self.assertEqual((await claim(flow))['status'],401)
                self.assertEqual(registry.apply(counts),tuple(n+1 for n in initial))
                # Signed-in linking uses the original session, not simply a
                # claim from another account, and cancellation preserves links.
                session = completed['headers']['Set-Cookie'].split(';',1)[0].split('=',1)[1]
                csrf = registry.apply(lambda db: db.execute('SELECT csrf FROM sessions WHERE digest=?',(digest(session),)).fetchone()[0])
                registry.apply(lambda db: db.execute('UPDATE sessions SET federation_confirmed_at=? WHERE digest=?',(int(time.time()),digest(session))))
                flow = await start(mode='link',session=session,csrf=csrf)
                callback,proof = await launch(flow)
                self.assertEqual((await claim(flow,cancel=True))['status'],401)
                self.assertEqual(json.loads((await claim(flow,cancel=True,session=session))['body']),{'status':'cancelled'})
                self.assertEqual((await browser(callback,proof))['status'],401)
                self.assertEqual(registry.apply(counts),tuple(n+1 for n in initial))
            asyncio.run(exercise())

    def test_application_http_contract_reference(self):
        from cf.hosted.cloudflare_account import AccountTransport
        import asyncio
        import http.server
        import threading
        from http.client import HTTPConnection
        from types import SimpleNamespace
        from aiohttp import DummyCookieJar
        from aiohttp.test_utils import TestClient, TestServer
        from cf.hosted.ucreg_core import COOKIE
        from cf.hosted.federation import FederationCore, FLOW_COOKIE
        from urllib.parse import parse_qs, urlsplit, urlencode
        webapp = SERVER.parent / "CinterForgeWebApp/runtime"
        terminal = SERVER.parent / "CinterForgeTerminal/webapp"
        sys.path[:0] = [str(webapp), str(terminal)]
        try:
            import live
            from runtime import CinterForgeAccountTransport as native
        finally:
            del sys.path[:2]
        with reference_folder() as folder:
            database = folder/'accounts.sqlite3'
            def transaction(callback):
                with closing(sqlite3.connect(database)) as db, db:
                    db.row_factory = sqlite3.Row
                    db.execute('PRAGMA foreign_keys=ON')
                    db.execute('BEGIN IMMEDIATE')
                    return callback(db)
            origin = 'http://localhost:20380'
            exchanges = []
            java_denied = False
            provider_settings = {'CINTER_AUTH_GOOGLE_CLIENT_ID':'fixture-client','CINTER_AUTH_GOOGLE_CLIENT_SECRET':'fixture-secret',
                                 'CINTER_AUTH_MICROSOFT_CLIENT_ID':'fixture-ms','CINTER_AUTH_MICROSOFT_CLIENT_SECRET':'fixture-ms-secret'}
            async def provider_http(method,url,*,data=None,headers=None):
                exchanges.append((method,url))
                if url == 'https://login.microsoftonline.com/consumers/oauth2/v2.0/token':
                    self.assertEqual(data['client_id'],'fixture-ms')
                    self.assertEqual(data['scope'],'XboxLive.signin')
                    self.assertEqual(data['redirect_uri'],origin+'/api/v1/auth/callback/microsoft')
                    self.assertTrue(data['code_verifier'])
                    return 200,b'{"access_token":"fixture-xbox-oauth"}'
                if url == 'https://user.auth.xboxlive.com/user/authenticate':
                    self.assertEqual(json.loads(data)['Properties']['RpsTicket'],'d=fixture-xbox-oauth')
                    return 200,b'{"Token":"fixture-user-token"}'
                if url == 'https://xsts.auth.xboxlive.com/xsts/authorize':
                    self.assertEqual(json.loads(data)['Properties']['UserTokens'],['fixture-user-token'])
                    party = json.loads(data)['RelyingParty']
                    if party == 'rp://api.minecraftservices.com/':
                        return 200,b'{"Token":"fixture-java-xsts","DisplayClaims":{"xui":[{"uhs":"hashJava"}]}}'
                    self.assertEqual(party,'http://xboxlive.com')
                    return 200,b'{"Token":"fixture-xbox-xsts","DisplayClaims":{"xui":[{"uhs":"hashXbox","xid":"123456789"}]}}'
                if url == 'https://profile.xboxlive.com/users/xuid(123456789)/profile/settings?settings=Gamertag':
                    self.assertEqual(headers['Authorization'],'XBL3.0 x=hashXbox;fixture-xbox-xsts')
                    return 200,b'{"profileUsers":[{"id":"000","settings":[{"id":"Gamertag","value":"Wrong User"}]},{"id":"123456789","settings":[{"id":"Gamertag","value":"Xbox Fixture"}]}]}'
                if url == 'https://api.minecraftservices.com/authentication/login_with_xbox':
                    self.assertEqual(json.loads(data)['identityToken'],'XBL3.0 x=hashJava;fixture-java-xsts')
                    if java_denied: return 403,b'{}'
                    return 200,b'{"access_token":"fixture-minecraft-token"}'
                if url == 'https://api.minecraftservices.com/minecraft/profile':
                    self.assertEqual(headers['Authorization'],'Bearer fixture-minecraft-token')
                    return 200,b'{"id":"1234567890abcdef1234567890abcdef","name":"JavaFixture"}'
                if (method,url) == ('POST','https://oauth2.googleapis.com/token'):
                    self.assertEqual(data['client_id'],'fixture-client')
                    self.assertEqual(data['client_secret'],'fixture-secret')
                    self.assertEqual(data['redirect_uri'],origin+'/api/v1/auth/callback/google')
                    self.assertTrue(data['code_verifier'])
                    if data['code'] == 'rejected': return 400,b'{}'
                    tokens={'fixture-code':'fixture-token','native-fixture-code':'native-fixture-token',
                            'new-native-code':'new-native-token'}
                    self.assertIn(data['code'],tokens)
                    return 200,json.dumps({'access_token':tokens[data['code']]}).encode()
                self.assertEqual((method,url),('GET','https://openidconnect.googleapis.com/v1/userinfo'))
                profiles={'Bearer fixture-token':('verified-fixture-subject','browser@example.test'),
                          'Bearer native-fixture-token':('verified-native-fixture-subject','native@example.test'),
                          'Bearer new-native-token':('new-native-subject','native@example.test')}
                self.assertIn(headers['Authorization'],profiles)
                subject,email=profiles[headers['Authorization']]
                return 200,json.dumps({'sub':subject,'email':email,'name':'Provider profile'}).encode()
            federation = FederationCore(transaction,origin,provider_settings,provider_http)
            transport = AccountTransport(transaction,federation=federation)
            for method, path in [('GET','/api/me.php'),('POST','/api/login.php'),
                                 ('POST','/api/add_card.php'),('GET','/api/v1/auth/logout')]:
                self.assertEqual(transport.dispatch(method,path,{},'')['status'],404)
            token = 'a' * 64
            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self): self.route()
                def do_POST(self): self.route()
                def route(self):
                    if self.headers.get('X-Cinter-Probe') != token:
                        self.send_error(404); return
                    if self.path == '/ready':
                        self.send_response(200); self.end_headers(); self.wfile.write(runtime.READY.encode()); return
                    body = self.rfile.read(int(self.headers.get('Content-Length','0'))).decode()
                    if urlsplit(self.path).path in ('/api/v1/auth/providers','/api/v1/auth/start') or self.path.startswith(('/api/v1/auth/callback/','/api/v1/auth/native/')):
                        result = asyncio.run(transport.dispatch_federation(self.command,self.path,dict(self.headers),body))
                    else:
                        result = transport.dispatch(self.command, self.path, dict(self.headers), body)
                    payload = result['body'].encode()
                    self.send_response(result['status'])
                    for key, value in result['headers'].items(): self.send_header(key,value)
                    if result.get('flow_cookie'): self.send_header('Set-Cookie',result['flow_cookie'])
                    self.send_header('Content-Length', str(len(payload)))
                    self.end_headers(); self.wfile.write(payload)
                def log_message(self, *args): pass
            httpd = http.server.HTTPServer(('127.0.0.1',0), Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()
            try:
                with patch.object(runtime, 'PORT', httpd.server_port), patch.object(runtime, 'ACCOUNT_PORT', httpd.server_port):
                    state = runtime.exercise_application(token, folder/'Legacy.sqlite3')
                    # Both real client adapters talk to the same reference
                    # account HTTP server; only the upstream workerd/SQL
                    # engine is replaced by CPython SQLite here.
                    site = folder/'Site'
                    resource = site/'codeoss/out/workbench.js'
                    resource.parent.mkdir(parents=True)
                    resource.write_text('0123456789')
                    (site/'index.html').write_text('browser fixture')
                    builds = folder/'Builds'
                    receipt = runtime.owner_receipt(builds)
                    receipt.parent.mkdir(parents=True)
                    runtime.private_json(receipt, {'port': httpd.server_port, 'token': token})
                    (folder/'CinterForgeServer').symlink_to(SERVER, target_is_directory=True)
                    from runtime.CinterForgeDevTools import _server_environment_root
                    launcher = _server_environment_root(builds)/('python/python.exe' if sys.platform == 'win32' else 'python/bin/cinter-python')
                    launcher.parent.mkdir(parents=True)
                    launcher.touch()
                    from unittest.mock import Mock
                    child = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(json.dumps({'port': native.PORT, 'token':token}).encode()+b'\n'))
                    child.poll.return_value = None
                    # Real native transport selection; only substitute the
                    # test listener address, never the account implementation.
                    owner = SimpleNamespace(mutable_builds=builds, account_service_lock=threading.Lock(), account_service=None, account_environment_name="development")
                    handler = SimpleNamespace(server=owner, headers={})
                    def native_connection(host, port, timeout):
                        self.assertEqual((host, port), ('127.0.0.1', 20350))
                        return HTTPConnection(host, httpd.server_port, timeout=timeout)
                    origin = 'http://localhost:20380'
                    origin_headers = {'Host': 'localhost:20380', 'Origin': origin}
                    admin_headers = dict(origin_headers, **state['admin'])
                    credentials = {'email':'browser@example.test','password':'browser and native password'}
                    async def both_clients():
                        gateway = live.LiveAPI(None, account_policy=True, restricted_site=site, origin=origin, worker_token=token)
                        async with TestClient(TestServer(gateway.app()), cookie_jar=DummyCookieJar()) as client:
                            async def get(path, headers):
                                return await client.get(path, headers=headers)
                            async def post(path, data, headers, status=200):
                                response = await client.post(path, json=data, headers=headers)
                                self.assertEqual(response.status, status, await response.text())
                                return response
                            self.assertEqual((await get('/api/live/status', origin_headers)).status, 200)
                            self.assertEqual((await get('/codeoss/out/workbench.js', origin_headers)).status, 401)
                            self.assertEqual((await get('/bootstrap', origin_headers)).status, 404)
                            discovery = await get('/api/v1/auth/providers', origin_headers)
                            self.assertEqual((await discovery.json())['providers'], ['google','microsoft','steam'])
                            created = await (await post('/api/v1/admin/users', dict(credentials,action='create',role='member'),admin_headers)).json()
                            await post('/api/v1/auth/login', credentials, dict(origin_headers, Origin='http://evil.invalid'),403)
                            logged = await post('/api/v1/auth/login', credentials, origin_headers)
                            csrf = (await logged.json())['csrf_token']
                            headers = dict(origin_headers, Cookie=COOKIE+'='+logged.cookies[COOKIE].value, **{'X-CSRF-Token': csrf})
                            me = await (await get('/api/v1/accounts/me',headers)).json()
                            self.assertEqual(me['cinterforge_id'], created['cinterforge_id'])
                            self.assertEqual((await get('/codeoss/out/workbench.js',headers)).status,403)
                            def native_login():
                                code, _, cookie = native.account_request(handler,'POST','/api/v1/auth/login',json.dumps(credentials).encode(),{'Content-Type':'application/json'})
                                self.assertEqual(code,200)
                                handler.headers['Cookie'] = cookie.split(';',1)[0]
                                self.assertIsInstance(owner.account_service,native.LocalAccountOwner)
                            def native_me():
                                code, payload, _ = native.account_request(handler,'GET','/api/v1/accounts/me',None,{})
                                self.assertEqual(code,200)
                                return json.loads(payload)
                            await asyncio.to_thread(native_login)
                            self.assertEqual((await asyncio.to_thread(native_me))['cinterforge_id'], me['cinterforge_id'])
                            self.assertFalse((builds/'Applications/UCReg/Hosted').exists())
                            grant = {'action':'grant','sku':'code','id':created['id'],'reason':'fixture'}
                            await post('/api/v1/admin/licenses',grant,admin_headers)
                            self.assertEqual((await asyncio.to_thread(native_me))['entitlements'], ['code'])
                            asset = await get('/codeoss/out/workbench.js',dict(headers,Range='bytes=2-5'))
                            self.assertEqual(asset.status,206); self.assertEqual(await asset.text(),'2345')
                            await post('/api/v1/admin/licenses',dict(grant,action='revoke'),admin_headers)
                            self.assertEqual((await asyncio.to_thread(native_me))['entitlements'], [])
                            self.assertEqual((await get('/codeoss/out/workbench.js',headers)).status,403)
                            # Real gateway -> HTTP -> Worker adapter -> SQLite.
                            # The only substituted provider boundary is token/userinfo HTTPS.
                            async def begin(mode, active, code='fixture-code'):
                                response = await post('/api/v1/auth/start',{'provider':'google','mode':mode},active)
                                if mode == 'link':
                                    self.assertEqual(len(response.headers.getall('Set-Cookie')),2)
                                    self.assertEqual(response.cookies[COOKIE]['samesite'],'Lax')
                                self.assertEqual(response.headers['Referrer-Policy'],'no-referrer')
                                authorization = parse_qs(urlsplit((await response.json())['url']).query)
                                self.assertEqual(authorization['code_challenge_method'],['S256'])
                                cookie = FLOW_COOKIE+'='+response.cookies[FLOW_COOKIE].value
                                callback = '/api/v1/auth/callback/google?'+urlencode({'state':authorization['state'][0],'code':code})
                                callback_headers = dict(active, Cookie=(active.get('Cookie','')+'; '+cookie).lstrip('; '))
                                callback_headers.pop('Origin',None)
                                return callback,callback_headers
                            callback, proof = await begin('link',headers)
                            rejected = await client.get(callback+'&state=duplicate',headers=proof,allow_redirects=False)
                            self.assertEqual(rejected.status,401)
                            self.assertFalse(exchanges)
                            linked = await client.get(callback,headers=proof,allow_redirects=False)
                            self.assertEqual(linked.status,303,await linked.text())
                            self.assertEqual(linked.headers['Location'],'/?account=1')
                            self.assertEqual(linked.cookies[FLOW_COOKIE]['max-age'],'0')
                            self.assertEqual((await client.get(callback,headers=proof,allow_redirects=False)).status,401)
                            linked_profile = await (await get('/api/v1/accounts/me',headers)).json()
                            self.assertEqual(linked_profile['connected_providers'],['google'])
                            self.assertEqual(linked_profile['connected_identities'][0]['email'],'browser@example.test')
                            await post('/api/v1/auth/logout',{},headers)
                            self.assertEqual((await get('/api/v1/accounts/me',headers)).status,401)
                            callback,proof = await begin('login',origin_headers,'rejected')
                            self.assertEqual((await client.get(callback,headers=proof,allow_redirects=False)).status,401)
                            callback,proof = await begin('login',origin_headers)
                            signed = await client.get(callback,headers=proof,allow_redirects=False)
                            self.assertEqual(signed.status,303,await signed.text())
                            self.assertEqual(len(signed.headers.getall('Set-Cookie')),2)
                            signed_headers = dict(origin_headers,Cookie=COOKIE+'='+signed.cookies[COOKIE].value)
                            self.assertEqual((await (await get('/api/v1/accounts/me',signed_headers)).json())['cinterforge_id'],me['cinterforge_id'])
                            self.assertEqual(len(exchanges),5)
                            # Exercise the actual native POST adapter, its OS-browser
                            # launch boundary, the existing Card-service callback
                            # middleware and the private Worker HTTP transport.
                            from cf.io.CinterLocalHTTP import (local_http_middleware,
                                configure_native_authorization)
                            from cf.hosted.cloudflare_account import NATIVE_FLOW_COOKIE
                            from aiohttp import web
                            from aiohttp.test_utils import make_mocked_request
                            from unittest.mock import Mock
                            from contextlib import ExitStack
                            owner.server_port = 20300
                            owner.card_service = Mock()
                            browser_app = web.Application()
                            configure_native_authorization(browser_app,'b'*48)
                            def native_post(path, data, csrf=None):
                                payload = json.dumps(data).encode()
                                h = SimpleNamespace(server=owner,path=path,headers={
                                    'Host':'127.0.0.1:20300','Origin':'http://127.0.0.1:20300',
                                    'Content-Type':'application/json','Content-Length':str(len(payload)),
                                    **handler.headers,**({'X-CSRF-Token':csrf} if csrf else {})},
                                    _native_if_display=lambda:True,rfile=io.BytesIO(payload),wfile=io.BytesIO(),
                                    send_response=Mock(),send_header=Mock(),end_headers=Mock(),_json=Mock())
                                self.assertTrue(native.serve_account(h,'POST'))
                                if h._json.called:
                                    return h._json.call_args.args[0],h._json.call_args.args[1],{}
                                code = h.send_response.call_args.args[0]
                                result_headers = dict(call.args for call in h.send_header.call_args_list)
                                return code,json.loads(h.wfile.getvalue()),result_headers
                            async def browser_get(target, cookie='', **extra):
                                # The only substituted ingress boundary is the
                                # loopback socket address: no production port is
                                # bound in the reference suite. Actual middleware
                                # and account HTTP connection are used.
                                socket_transport = Mock()
                                socket_transport.get_extra_info.return_value = ('127.0.0.1',20380)
                                request = make_mocked_request('GET',target,headers={
                                    'Host':'localhost:20380','Sec-Fetch-Site':'cross-site',
                                    'Sec-Fetch-Mode':'navigate','Sec-Fetch-Dest':'document',
                                    **({'Cookie':cookie} if cookie else {}),**extra},
                                    app=browser_app,transport=socket_transport)
                                async def forbidden(_):
                                    self.fail('Native browser ingress bypassed the account handoff')
                                return await local_http_middleware(request,forbidden)
                            async def native_flow(mode, csrf=None, resource=None, provider_code='native-fixture-code'):
                                code,result,headers = await asyncio.to_thread(native_post,'/api/v1/auth/start',
                                    {'provider':'microsoft' if resource else 'google','mode':mode,**({'resource':resource} if resource else {})},csrf)
                                self.assertEqual(code,200,result)
                                self.assertEqual(set(result),{'success','claim'})
                                self.assertNotIn('Set-Cookie',headers)
                                launch_url = urlsplit(open_browser.call_args.args[0])
                                self.assertEqual((launch_url.scheme,launch_url.netloc),('http','localhost:20380'))
                                launch_path = launch_url.path+'?'+launch_url.query
                                launched = await browser_get(launch_path)
                                self.assertEqual(launched.status,303)
                                proof = launched.headers['Set-Cookie'].split(';',1)[0]
                                self.assertTrue(proof.startswith(NATIVE_FLOW_COOKIE+'='))
                                self.assertNotIn(COOKIE+'=',proof)
                                self.assertNotIn(parse_qs(launch_url.query)['ticket'][0],proof)
                                self.assertEqual((await browser_get(launch_path)).status,401)
                                authorization = parse_qs(urlsplit(launched.headers['Location']).query)
                                if resource:
                                    self.assertEqual(authorization['scope'],['XboxLive.signin'])
                                callback = '/api/v1/auth/callback/'+('microsoft' if resource else 'google')+'?'+urlencode({'state':authorization['state'][0],'code':provider_code})
                                claim = {'claim':result['claim']}
                                self.assertEqual((await asyncio.to_thread(native_post,'/api/v1/auth/native/claim',claim))[1],{'status':'pending'})
                                self.assertEqual((await browser_get(callback)).status,401)
                                self.assertEqual((await browser_get(callback,proof,**{'Sec-Fetch-Mode':'cors'})).status,403)
                                # A spoofed browser session cannot replace the
                                # native link intent. No native cookie is returned.
                                returned = await browser_get(callback,proof+'; '+admin_headers['Cookie'])
                                self.assertEqual(returned.status,200,returned.text)
                                self.assertTrue(returned.headers['Set-Cookie'].startswith(NATIVE_FLOW_COOKIE+'=;'))
                                self.assertEqual((await browser_get(callback,proof)).status,401)
                                # Recreate the actual account/federation adapters
                                # after provider return; durable claim survives.
                                nonlocal transport
                                transport = AccountTransport(transaction,federation=FederationCore(transaction,origin,
                                    provider_settings,provider_http))
                                result = await asyncio.to_thread(native_post,'/api/v1/auth/native/claim',claim)
                                self.assertEqual(result[:2],(200,{'status':'complete'}))
                                self.assertEqual((await asyncio.to_thread(native_post,'/api/v1/auth/native/claim',claim))[0],401)
                                return result[2]
                            with ExitStack() as stack:
                                stack.enter_context(patch.dict('os.environ',{'CINTER_TERMINAL_RUNTIME_MODE':'developer',
                                    'CINTERFORGE_BUILD_MODE':'Debug','CINTERFORGE_DESKTOP_APP_ROOT':str(builds),
                                    'CINTERFORGE_STORAGE_ROOT':str(builds)}))
                                open_browser = stack.enter_context(patch.object(native.webbrowser,'open',return_value=True))
                                # Link a second verified Google subject in the
                                # native app, then sign in through that subject.
                                # It must map to the same CinterForge account.
                                before_native = await asyncio.to_thread(native_me)
                                self.assertNotIn('Set-Cookie',await native_flow('link',before_native['csrf_token']))
                                after_native = await asyncio.to_thread(native_me)
                                # Linking another subject changes only the connected identity list;
                                # the original session, account and entitlements are unchanged.
                                self.assertEqual({k:v for k,v in after_native.items() if k!='connected_identities'},
                                                 {k:v for k,v in before_native.items() if k!='connected_identities'})
                                self.assertEqual(len(after_native['connected_identities']),2)
                                self.assertEqual(transaction(lambda db: db.execute('SELECT COUNT(*) FROM linked_identities WHERE provider=? AND subject=?',('google','verified-native-fixture-subject')).fetchone()[0]),1)
                                code,_,_ = await asyncio.to_thread(native_post,'/api/v1/auth/logout',{},before_native['csrf_token'])
                                self.assertEqual(code,200)
                                handler.headers.pop('Cookie',None)
                                returned = await native_flow('login')
                                self.assertIn(COOKIE+'=',returned['Set-Cookie'])
                                self.assertIn('SameSite=Strict',returned['Set-Cookie'])
                                handler.headers['Cookie'] = returned['Set-Cookie'].split(';',1)[0]
                                self.assertEqual((await asyncio.to_thread(native_me))['cinterforge_id'],me['cinterforge_id'])
                                linked_profiles = await asyncio.to_thread(native_me)
                                self.assertEqual(linked_profiles['connected_providers'],['google'])
                                self.assertEqual({p['email'] for p in linked_profiles['connected_identities']},{'browser@example.test','native@example.test'})
                                removed = next(p for p in linked_profiles['connected_identities'] if p['email']=='browser@example.test')
                                unlink = {'provider':removed['provider'],'reference':removed['reference']}
                                route = '/api/v1/accounts/identities/unlink'
                                self.assertEqual((await asyncio.to_thread(native_post,route,unlink))[0],403)
                                self.assertEqual((await asyncio.to_thread(native_post,route,unlink,linked_profiles['csrf_token']))[0],200)
                                current = await asyncio.to_thread(native_me)
                                self.assertEqual(current['cinterforge_id'],me['cinterforge_id'])
                                self.assertEqual(current['entitlements'],linked_profiles['entitlements'])
                                self.assertEqual([p['email'] for p in current['connected_identities']],['native@example.test'])
                                self.assertEqual((await get('/api/v1/accounts/me',signed_headers)).status,401)
                                # A deliberately detached identity no longer has access to
                                # its former owner's account; it enrolls a new member.
                                callback,proof = await begin('login',origin_headers)
                                enrolled = await client.get(callback,headers=proof,allow_redirects=False)
                                self.assertEqual(enrolled.status,303,await enrolled.text())
                                enrollment_headers = dict(origin_headers,Cookie=COOKIE+'='+enrolled.cookies[COOKIE].value)
                                new_member = await (await get('/api/v1/accounts/me',enrollment_headers)).json()
                                self.assertNotEqual(new_member['cinterforge_id'],current['cinterforge_id'])
                                self.assertEqual(new_member['role'],'member')
                                self.assertFalse(new_member['password_configured'])
                                self.assertEqual(new_member['entitlements'],[])
                                # Same native application transport, with Xbox resource consent;
                                # no new sign-in identity, token retention, or manual name entry.
                                current = await asyncio.to_thread(native_me)
                                nonlocal java_denied
                                java_denied = True
                                self.assertNotIn('Set-Cookie',await native_flow('link',current['csrf_token'],resource='minecraft'))
                                partial = await asyncio.to_thread(native_me)
                                self.assertIn('App ID review',partial['minecraft_profile']['java']['status'])
                                self.assertEqual(partial['minecraft_profile']['bedrock']['name'],'Xbox Fixture')
                                java_denied = False
                                self.assertNotIn('Set-Cookie',await native_flow('link',current['csrf_token'],resource='minecraft'))
                                updated = await asyncio.to_thread(native_me)
                                self.assertEqual(updated['minecraft_profile'],{'java':{'name':'JavaFixture','status':''},'bedrock':{'name':'Xbox Fixture','status':''}})
                                self.assertEqual(updated['connected_identities'],current['connected_identities'])
                                self.assertEqual(updated['cinterforge_id'],current['cinterforge_id'])
                                self.assertEqual(updated['entitlements'],current['entitlements'])
                                browser_session = await post('/api/v1/auth/login', credentials, origin_headers)
                                game_headers = dict(origin_headers,Cookie=COOKIE+'='+browser_session.cookies[COOKIE].value,
                                    **{'X-CSRF-Token':(await browser_session.json())['csrf_token']})
                                shared = await (await get('/api/v1/accounts/me',game_headers)).json()
                                self.assertEqual(shared['minecraft_profile'],updated['minecraft_profile'])
                                await post('/api/v1/auth/start',{'provider':'microsoft','mode':'login','resource':'minecraft'},origin_headers,400)
                                game_start = await post('/api/v1/auth/start',{'provider':'microsoft','mode':'link','resource':'minecraft'},game_headers)
                                authorization = parse_qs(urlsplit((await game_start.json())['url']).query)
                                self.assertEqual(authorization['scope'],['XboxLive.signin'])
                                game_callback = '/api/v1/auth/callback/microsoft?'+urlencode({'state':authorization['state'][0],'code':'fixture-code'})
                                proof = FLOW_COOKIE+'='+game_start.cookies[FLOW_COOKIE].value
                                game_return_headers = dict(game_headers,Cookie=game_headers['Cookie']+'; '+proof)
                                game_return_headers.pop('Origin')
                                game_return = await client.get(game_callback,headers=game_return_headers,allow_redirects=False)
                                self.assertEqual(game_return.status,303,await game_return.text())
                                self.assertEqual((await client.get(game_callback,headers=game_return_headers,allow_redirects=False)).status,401)
                                self.assertEqual((await asyncio.to_thread(native_me))['minecraft_profile'],updated['minecraft_profile'])
                                self.assertNotIn('fixture-user-token',str(updated))
                                self.assertNotIn('123456789',json.dumps(updated['minecraft_profile']))
                                self.assertNotIn('minecraft_profile',await (await get('/api/v1/accounts/me',admin_headers)).json())
                                self.assertEqual((await asyncio.to_thread(native_post,route,{'resource':'minecraft'},current['csrf_token']))[0],200)
                                self.assertNotIn('minecraft_profile',await asyncio.to_thread(native_me))
                                # First-time native sign-in: account creation happens
                                # only after provider proof; only the device claim
                                # gets a session. Repeat sign-in must reuse the ID.
                                old_member=await asyncio.to_thread(native_me)
                                self.assertEqual((await asyncio.to_thread(native_post,'/api/v1/auth/logout',{},old_member['csrf_token']))[0],200)
                                handler.headers.pop('Cookie',None)
                                enrolled=await native_flow('login',provider_code='new-native-code')
                                handler.headers['Cookie']=enrolled['Set-Cookie'].split(';',1)[0]
                                new_native=await asyncio.to_thread(native_me)
                                self.assertNotEqual(new_native['cinterforge_id'],old_member['cinterforge_id'])
                                self.assertFalse(new_native['password_configured'])
                                self.assertEqual(new_native['role'],'member')
                                self.assertEqual(new_native['entitlements'],[])
                                self.assertEqual((await asyncio.to_thread(native_post,'/api/v1/auth/logout',{},new_native['csrf_token']))[0],200)
                                handler.headers.pop('Cookie',None)
                                returned=await native_flow('login',provider_code='new-native-code')
                                handler.headers['Cookie']=returned['Set-Cookie'].split(';',1)[0]
                                self.assertEqual((await asyncio.to_thread(native_me))['cinterforge_id'],new_native['cinterforge_id'])
                                await asyncio.to_thread(native_login)

                            self.assertEqual((await asyncio.to_thread(native_me))['cinterforge_id'],me['cinterforge_id'])
                            # A failed selected Worker owner must fail closed,
                            # not quietly start the native account database.
                            with patch.object(owner.account_service,'request',side_effect=OSError('fixture disconnect')):
                                with self.assertRaises(OSError):
                                    await asyncio.to_thread(native_me)
                            self.assertFalse((builds/'Applications/UCReg/Hosted').exists())
                        # Ordinary Full-mode gateway must use the same Worker,
                        # not just the restricted account-policy preview.
                        full = live.LiveAPI(None, origin=origin, worker_token=token)
                        async with TestClient(TestServer(full.app()), cookie_jar=DummyCookieJar()) as client:
                            status=await client.get('/api/live/status',headers=origin_headers)
                            self.assertEqual((await status.json())['account_backend'],'workerd')
                            me=await client.get('/api/v1/accounts/me',headers=admin_headers)
                            self.assertEqual(me.status,200)
                            from aiohttp import FormData
                            form=FormData()
                            form.add_field('type','cards')
                            form.add_field('csv',b'name,description\nFull WebApp fixture,CSV upload\n',filename='cards.csv',content_type='text/csv')
                            uploaded=await client.post('/api/v1/registry/bulk',data=form,headers=admin_headers)
                            self.assertEqual(uploaded.status,200,await uploaded.text())
                            self.assertEqual((await uploaded.json())['created'],1)
                            search=await client.get('/api/v1/registry/search?q=Full%20WebApp%20fixture',headers=origin_headers)
                            self.assertEqual((await search.json())[0]['name'],'Full WebApp fixture')
                    with patch.object(native,'HTTPConnection',side_effect=native_connection), patch.object(native.subprocess,'Popen',return_value=child) as launch:
                        asyncio.run(both_clients())
                        self.assertIn('serve-local', launch.call_args.args[0])
                    transport = AccountTransport(transaction,federation=FederationCore(transaction,origin,{},provider_http))
                    runtime.verify_application(token, state)
            finally:
                httpd.shutdown(); thread.join(); httpd.server_close()

    def test_staged_account_core_does_not_import_native_transport(self):
        import subprocess
        import sys
        with reference_folder() as folder:
            prepare_fixture(folder)
            code = """import sys
from importlib.abc import MetaPathFinder
class NoNativeHTTP(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] == 'aiohttp':
            raise AssertionError('Native aiohttp leaked into portable account code')
sys.meta_path.insert(0, NoNativeHTTP())
from cf.hosted.cloudflare_probe import initialize, check_persisted
from cf.hosted.cloudflare_account import AccountTransport
from cf.hosted.ucreg_core import password_hash, verify_password
assert verify_password('reference-password', password_hash('reference-password'))
"""
            subprocess.run([sys.executable, '-B', '-c', code], cwd=folder/'src', check=True)


if __name__ == '__main__':
    unittest.main()
