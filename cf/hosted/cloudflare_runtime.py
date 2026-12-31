"""Local workerd execution of the staged UCReg application, never deployment.

Setup owns the pinned binary and Python bundle. Test uses disposable account
storage; Run uses the single persistent local UCReg account authority.
"""
from __future__ import annotations

from contextlib import contextmanager, closing, redirect_stdout
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import subprocess
import tempfile
import time

from cf.io.CinterHTTPS import download

# Published GitHub release asset digests, not inferred executable identities.
WORKERD = '1.20261223.1'
COMPATIBILITY_DATE = '2026-12-23'  # no later than the pinned runtime release
RELEASE = f'https://github.com/cloudflare/workerd/releases/download/v{WORKERD}/'
ASSETS = {
    ('Darwin', 'x86_64'): ('workerd-darwin-64.gz', '9443941a71d8bff67f432354d6a8b44889e5cecd0d2aa7f550569eeeb0003efd'),
    ('Darwin', 'arm64'): ('workerd-darwin-arm64.gz', 'aeb93fc5c47838fe97735bbfbbc5c91899227b5a5be59db6a9be8e42289f317c'),
    ('Linux', 'x86_64'): ('workerd-linux-64.gz', '2e748c9b469139bd740d01a7ed9cadc6b54f071c5e371b72921a7efe48ac4dc6'),
    ('Linux', 'aarch64'): ('workerd-linux-arm64.gz', '6c6e315297d1d40b2a3d663ff5f380e84d53681b67944223d21250b624b42098'),
    ('Windows', 'amd64'): ('workerd-windows-64.gz', 'eeb88a1eced0f471bf604881aa5d57a2a46b97f70e993ac6aa5106878c63415d'),
}
# From the matching release's MODULE.bazel.lock (SRI SHA-256 decoded to hex).
BUNDLE = 'pyodide_314.0.6_2026-08-17_13.capnp.bin'
BUNDLE_SHA = 'be7045d1b63520c23a26c4e895b77d5eedc53736db7bb45063caa3f8c8dc6a71'
BUNDLE_URL = 'https://pyodide-capnp-bin.edgeworker.net/' + BUNDLE
PORT = 20384  # disposable compatibility test listener only
from cf.hosted.ucreg_core import PORT as ACCOUNT_PORT  # one local account authority (20350)
READY = 'CinterForge Cloudflare compatibility fixture'


def _digest(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def _hash(path):
    with path.open('rb') as stream:
        return _digest(stream)


def _verified(path, digest):
    return path.is_file() and not path.is_symlink() and _hash(path) == digest


def _acquire(path, url, digest):
    if _verified(path, digest):
        print(f'[Cloudflare] REUSE {path}', flush=True)
        return
    print(f'[Cloudflare] ACQUIRE {url}', flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='Acquire-', dir=path.parent) as folder:
        pending = Path(folder) / path.name
        download(url, pending, timeout=300)
        if not _verified(pending, digest):
            raise RuntimeError(f'Upstream SHA-256 mismatch: {path.name}')
        pending.replace(path)


class Runtime:
    def __init__(self, builds):
        machine = platform.machine().lower()
        host = (platform.system(), machine)
        if host not in ASSETS:
            raise RuntimeError(f'No reviewed workerd prebuilt for {host[0]} {host[1]}')
        asset, self.archive_sha = ASSETS[host]
        root = builds / 'Tools/Cloudflare'
        self.archive = root / f'workerd-{WORKERD}' / asset
        self.binary = self.archive.parent / (asset[:-3] + ('.exe' if host[0] == 'Windows' else ''))
        self.bundle = root / 'Pyodide-314.0.6' / 'Runtime' / BUNDLE

    def setup(self):
        _acquire(self.archive, RELEASE + self.archive.name, self.archive_sha)
        with gzip.open(self.archive, 'rb') as stream:
            expected = _digest(stream)
        if not _verified(self.binary, expected) or not os.access(self.binary, os.X_OK):
            with tempfile.TemporaryDirectory(prefix='Extract-', dir=self.archive.parent) as folder:
                pending = Path(folder) / self.binary.name
                with gzip.open(self.archive, 'rb') as source, pending.open('wb') as output:
                    shutil.copyfileobj(source, output)
                if not _verified(pending, expected):
                    raise RuntimeError('workerd executable extraction hash mismatch')
                pending.chmod(0o755)
                pending.replace(self.binary)
            print(f'[Cloudflare] PREPARE {self.binary}', flush=True)
        else:
            print(f'[Cloudflare] REUSE {self.binary}', flush=True)
        _acquire(self.bundle, BUNDLE_URL, BUNDLE_SHA)
        self.verify()

    def verify(self):
        # Do not repair or acquire anything in Test. Verify the executable
        # against decompressed bytes of the independently pinned archive.
        if not _verified(self.archive, self.archive_sha):
            raise RuntimeError('Missing or stale workerd archive; run ./Cinter setup cloudflare')
        with gzip.open(self.archive, 'rb') as stream:
            expected = _digest(stream)
        if not _verified(self.binary, expected) or not os.access(self.binary, os.X_OK):
            raise RuntimeError('Missing or stale workerd executable; run ./Cinter setup cloudflare')
        if not _verified(self.bundle, BUNDLE_SHA):
            raise RuntimeError('Missing or stale workerd Python bundle; run ./Cinter setup cloudflare')

    def command(self):
        return [str(self.binary), 'serve', 'Probe.capnp', 'probe',
                '--pyodide-bundle-disk-cache-dir=' + str(self.bundle.parent)]


def materialize(project, files, token, *, application=False, data=None, port=None, staging_site=None, staging_admin=None, staging_build_sha256=None, production=False):
    """Build the local runtime config from the already verified archive members.

    The entrypoint's module root is src; vendored paths must retain their
    exact python_modules/ prefix. The archive receipt/config are not modules.
    """
    port = PORT if port is None else port
    config = json.loads(files['wrangler.jsonc'])
    entry = config['main']
    bindings = config['durable_objects']['bindings']
    if (config['workers_dev'] or config['preview_urls'] or config.get('routes')
            or {b['class_name'] for b in bindings} != set(config['migrations'][0]['new_sqlite_classes'])):
        raise RuntimeError('Expected private SQLite compatibility fixture')
    staging = staging_site is not None
    if staging:
        if application or data is not None or not staging_admin or not staging_build_sha256:
            raise RuntimeError('Staging tests require disposable storage and synthetic administrator')
        bindings = [b for b in bindings if b['name']=='ACCOUNTS']
    names = [entry] + sorted(name for name in files if name != entry and
                             name.startswith(('src/', 'python_modules/')))
    module_rows = []
    module_names = set()
    for name in names:
        module = name.removeprefix('src/')
        if module.casefold() in module_names:
            raise RuntimeError(f'Duplicate workerd module: {module}')
        module_names.add(module.casefold())
        kind = 'pythonModule' if name.endswith('.py') else 'data'
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(files[name])
        module_rows.append(f'(name = {json.dumps(module)}, {kind} = embed {json.dumps(name)})')
    if data is None:
        (project / 'Data').mkdir()
        data_path = 'Data'
    else:
        data.mkdir(parents=True, exist_ok=True)
        data_path = str(data.resolve())
    binding_rows = [f'(name = {json.dumps(b["name"])}, durableObjectNamespace = {json.dumps(b["class_name"])})' for b in bindings]
    if staging:
        binding_rows.extend([
            f'(name = "APPLICATION_MODE", text = {json.dumps("production" if production else "staging")})',
            f'(name = "STAGING_BUILD_SHA256", text = {json.dumps(staging_build_sha256)})',
            '(name = "ASSETS", service = "staging-assets")',
            f'(name = "STAGING_ADMIN_EMAIL", text = {json.dumps(staging_admin["email"])})',
            f'(name = "STAGING_ADMIN_PASSWORD", text = {json.dumps(staging_admin["password"])})',
            # Synthetic provider settings exercise the real browser link start
            # without exchanging any provider credentials or opening the network.
            '(name = "FEDERATION_SETTINGS", text = '+json.dumps(json.dumps({
                'CINTER_AUTH_STEAM_ENABLED':'1','CINTER_AUTH_DISCORD_CLIENT_ID':'123456789012345678'}))+')'])
        if not production:
            binding_rows.append('(name = "STRIPE_SANDBOX_SETTINGS", text = "{}")')
    else:
        binding_rows.append(f'(name = "PROBE_TOKEN", text = {json.dumps(token)})')
        # The isolated fixture exercises the same browser routes without provider
        # credentials or network access. Only the real local application can fetch.
        binding_rows.append('(name = "FEDERATION_ORIGIN", text = "http://localhost:20380")')
        if application:
            from cf.hosted.federation import developer_credentials, provider_settings
            binding_rows.append('(name = "APPLICATION_MODE", text = "local")')
            settings = provider_settings(developer_credentials())
            # Configured HTTPS-only providers use the fixed public callback relay.
            # No network or availability check is performed during local startup.
            private_json(project/'Federation.json',settings)
            binding_rows.append('(name = "FEDERATION_SETTINGS", text = embed "Federation.json")')
        else:
            binding_rows.append('(name = "FEDERATION_SETTINGS", text = "{}")')
    network = '(allow = ["public"], tlsOptions = (trustBrowserCas = true))' if application else '(allow = [])'
    namespace_rows = [f'(className = {json.dumps(b["class_name"])}, uniqueKey = {json.dumps(config["name"] + "-" + b["name"])}, enableSql = true)' for b in bindings]
    # Keep namespace identities stable across local application restarts.
    modules = ',\n          '.join(module_rows)
    date = json.dumps(config['compatibility_date'])
    flags = json.dumps(config['compatibility_flags'])
    extra_services = ''
    socket_service = 'probe'
    if staging:
        # A test-only transport sets the HTTPS request origin as the real edge
        # would. The product Worker has no test bypass or probe token binding.
        (project/'StagingTestIngress.mjs').write_text('''export default {
  async fetch(request, env) {
    if (request.headers.get('X-Cinter-Probe') !== env.TOKEN) return new Response('Not found', {status:404});
    const url = new URL(request.url);
    if (url.pathname === '/ready' && !url.search) return new Response('CinterForge Cloudflare compatibility fixture');
    const headers = new Headers(request.headers);
    headers.delete('X-Cinter-Probe');
    headers.set('CF-Connecting-IP','192.0.2.10');
    const target = new Request('https://staging.ucreg.io'+url.pathname+url.search, {
      method:request.method, headers, body:request.method === 'POST' ? request.body : null, redirect:'manual'});
    return env.STAGING.fetch(target);
  }
};'''.replace('https://staging.ucreg.io', 'https://ucreg.io' if production else 'https://staging.ucreg.io'), encoding='utf-8')
        extra_services = f'''(name = "test-ingress", worker = (
            compatibilityDate = {date},
            modules = [(name = "StagingTestIngress.mjs", esModule = embed "StagingTestIngress.mjs")],
            bindings = [(name = "TOKEN", text = {json.dumps(token)}), (name = "STAGING", service = "probe")]
        )),
        (name = "staging-assets", disk = (path = {json.dumps(str(staging_site.resolve()))}, writable = false)),'''
        socket_service = 'test-ingress'
    (project / 'Probe.capnp').write_text(f'''using Workerd = import "/workerd/workerd.capnp";
const probe :Workerd.Config = (
  services = [
    (name = "probe", worker = (
      compatibilityDate = {date},
      compatibilityFlags = {flags},
      modules = [
          {modules}
      ],
      bindings = [
        {', '.join(binding_rows)}
      ],
      durableObjectNamespaces = [{', '.join(namespace_rows)}],
      durableObjectStorage = (localDisk = "probe-data")
    )),
    (name = "probe-data", disk = (path = {json.dumps(data_path)}, writable = true)),
    {extra_services}
    (name = "internet", network = {network})
  ],
  sockets = [(name = "http", address = "127.0.0.1:{port}", http = (), service = {json.dumps(socket_service)})]
);
''', encoding='utf-8')
    (project / 'Probe.capnp').chmod(0o600)


def request(method, path, token, timeout=30, *, port=None):
    # http.client avoids ambient proxy settings and does not follow redirects.
    conn = http.client.HTTPConnection('127.0.0.1', PORT if port is None else port, timeout=timeout)
    try:
        conn.request(method, path, headers={'X-Cinter-Probe': token})
        with conn.getresponse() as response:
            body = response.read(4097)
            if len(body) > 4096:
                raise RuntimeError('Oversized compatibility response')
            return response.status, body.decode('utf-8', errors='replace')
    finally:
        conn.close()


def expect(method, path, token, status=200):
    result, body = request(method, path, token, timeout=120)
    if result != status:
        raise RuntimeError(f'{method} {path}: HTTP {result}; expected {status}: {body}')
    return body


def _available(port=None):
    port = PORT if port is None else port
    with socket.socket() as sock:
        # A prior test connection may still be in TIME_WAIT after restart.
        if os.name != 'nt':
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(('127.0.0.1', port))
        except OSError as exc:
            raise RuntimeError(f'UCReg loopback port {port} is occupied by another service; no existing process was stopped') from exc


@contextmanager
def running(runtime, project, token, phase, *, port=None):
    port = PORT if port is None else port
    _available(port)
    # Keep temporary paths visible, isolate ambient credentials/config and
    # use explicit disk paths. The pinned workerd is not a hardened sandbox.
    for name in ('Home', 'Temp', 'Cache', 'Config', 'State'):
        (project / name).mkdir(exist_ok=True)
    env = {key: os.environ[key] for key in ('PATH', 'SYSTEMROOT', 'WINDIR') if key in os.environ}
    env.update(HOME=str(project/'Home'), USERPROFILE=str(project/'Home'),
               TMPDIR=str(project/'Temp'), TMP=str(project/'Temp'), TEMP=str(project/'Temp'),
               XDG_CACHE_HOME=str(project/'Cache'), XDG_CONFIG_HOME=str(project/'Config'),
               XDG_STATE_HOME=str(project/'State'), XDG_DATA_HOME=str(project/'State'),
               APPDATA=str(project/'Config'), LOCALAPPDATA=str(project/'Cache'))
    log = project / (phase + '.log')
    print(f'[Cloudflare] {phase}: workerd loopback {port}', flush=True)
    failure = None
    with log.open('wb') as output:
        process = subprocess.Popen(runtime.command(), cwd=project, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 120
            while True:
                if process.poll() is not None:
                    raise RuntimeError(f'workerd exited during {phase} (exit {process.returncode})')
                try:
                    status, body = request('GET', '/ready', token, timeout=2, port=port)
                except (OSError, http.client.HTTPException):
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f'workerd readiness timed out during {phase}')
                    time.sleep(0.25)
                    continue
                if status != 200 or body != READY:
                    raise RuntimeError(f'Unexpected workerd readiness response: HTTP {status}: {body}')
                break
            yield process
            if process.poll() is not None:
                raise RuntimeError(f'workerd exited during {phase} (exit {process.returncode})')
        except (OSError, RuntimeError, http.client.HTTPException) as exc:
            failure = exc
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=15)
                    if failure is None:
                        failure = RuntimeError(f'workerd did not terminate cleanly during {phase}')
    if failure:
        # Include actual diagnostics on failure, not expected retry noise.
        with log.open('rb') as stream:
            stream.seek(max(0, log.stat().st_size - 16384))
            diagnostic = stream.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'{failure}\nworkerd diagnostics ({phase}):\n{diagnostic}'.replace(token, '[probe token]')) from failure


def run(runtime, files, work):
    runtime.verify()  # no writes or downloads before prerequisites pass
    cache_before = {p.relative_to(runtime.bundle.parent).as_posix() for p in runtime.bundle.parent.rglob('*')}
    _available()
    token = secrets.token_hex(32)
    with tempfile.TemporaryDirectory(prefix='WorkerdTest-', dir=work) as folder:
        project = Path(folder)
        try:
            materialize(project, files, token)
            with running(runtime, project, token, 'Seed'):
                expect('GET', '/ready', 'invalid', 404)
                expect('GET', '/unknown', token, 404)
                account = expect('POST', '/seed', token)
                if not re.fullmatch('[A-Z][A-Z0-9]{5}', account):
                    raise RuntimeError('Invalid synthetic account ID from compatibility fixture')
                if expect('POST', '/verify', token) != account:
                    raise RuntimeError('Compatibility fixture did not preserve committed account')
                application_state = exercise_application(token, project / 'Legacy.sqlite3')
            # New process, same isolated storage directory; no reseeding.
            with running(runtime, project, token, 'Restart'):
                if expect('POST', '/verify', token) != account:
                    raise RuntimeError('Compatibility fixture did not survive workerd restart')
                verify_application(token, application_state)
        finally:
            hidden = [str(path.relative_to(project)) for path in project.rglob('*')
                      if path.is_dir() and path.name.startswith('.')]
            if hidden:
                raise RuntimeError(f'workerd created prohibited hidden directories: {hidden}')
        runtime.verify()
        cache_after = {p.relative_to(runtime.bundle.parent).as_posix() for p in runtime.bundle.parent.rglob('*')}
        if cache_after != cache_before:
            raise RuntimeError('workerd changed the prepared Python runtime cache during Test')
    print('[Cloudflare] PASS local workerd compatibility and account HTTP contracts (crypto, transactions, migration, login, grants, revocation, native handoff rejection and restart). '
          'Hosted Cloudflare execution, outbound HTTP, concurrency, CPU limits and PITR are not accepted.', flush=True)


def test_staging(worker_runtime, files, work, site, *, build_sha256, production=False):
    """Exercise exact staged bytes in real workerd, never the live account DB."""
    from ServerSDK.Common.Hosting.filesystem import generated_scratch
    from cf.hosted.cloudflare_account import PUBLIC_CARD_ASSETS, LINK_PREVIEW_ASSET
    worker_runtime.verify()
    token = secrets.token_hex(32)
    admin = {'email':'staging-admin@example.test','password':secrets.token_urlsafe(32)}
    member = {'email':'staging-member@example.test','password':secrets.token_urlsafe(32)}
    origin = {'Origin':'https://ucreg.io' if production else 'https://staging.ucreg.io'}
    with generated_scratch(dir=work, prefix='StagingTest-') as folder:
        project = Path(folder)
        materialize(project, files, token, staging_site=site, staging_admin=admin, staging_build_sha256=build_sha256, production=production)
        with running(worker_runtime, project, token, 'Staging'):
            def check(path, expected, headers=None, *, method='GET', asset=False, expected_headers=None):
                status, body, response = account_request(method,path,token,headers=headers,response_headers=True)
                if status != expected:
                    raise RuntimeError(f'Staging Test {method} {path}: HTTP {status}; expected {expected}')
                fields = {k.lower(): v for k,v in response}
                if 'no-store' not in fields.get('cache-control',''):
                    raise RuntimeError('Staging response lacks no-store: '+path)
                if fields.get('x-cinterforge-staging-build') != build_sha256:
                    raise RuntimeError('Staging response lacks exact tested build fingerprint: '+path)
                required = {'strict-transport-security':'max-age=31536000',
                            'x-content-type-options':'nosniff', 'referrer-policy':'no-referrer'} if asset else {}
                required.update(expected_headers or {})
                for name, value in required.items():
                    if fields.get(name) != value:
                        raise RuntimeError(f'Staging Test {method} {path}: incorrect {name}')
                if asset and 'no-transform' not in fields.get('cache-control',''):
                    raise RuntimeError('Staging asset lacks no-transform: '+path)
                if asset and 'set-cookie' in fields:
                    raise RuntimeError('Staging asset leaked a cookie: '+path)
                return body
            shell = check('/',200,asset=True)
            if shell != (site/'index.html').read_bytes(): raise RuntimeError('Staging shell mismatch')
            if check('/',200,method='HEAD',asset=True): raise RuntimeError('Staging HEAD returned a body')
            check('/Code/Components/SettingsPanel.js',200,asset=True)
            preview = LINK_PREVIEW_ASSET
            preview_title = ("Explore the Universal Card Registry and Download CinterForge Terminal"
                             if production else "You're invited to CinterForge")
            if (f'property="og:title" content="{preview_title}"'.encode() not in shell
                    or ('property="og:image" content="'+origin['Origin']+preview+'"').encode() not in shell):
                raise RuntimeError('Hosted link preview metadata missing or incorrect for environment')
            if check(preview,200,asset=True)!=(site/preview.lstrip('/')).read_bytes():
                raise RuntimeError('Staging invitation preview image mismatch')
            protected = ('/terminal-games/index.html','/api/initialize','/api/universe/initialize',
                         '/Code/Workspaces/Universe/Universe.html','/Code/Workspaces/Universe/Universe.json',
                         *PUBLIC_CARD_ASSETS,'/api/universe/public-registry',
                         '/api/universe/public-image?url=https%3A%2F%2Fcards.scryfall.io%2Fexample.jpg',
                         '/api/v1/registry/search')
            if production:
                public = ('/api/universe/initialize','/Code/Workspaces/Universe/Universe.html','/Code/Workspaces/Universe/Universe.json',*PUBLIC_CARD_ASSETS)
                for route in public:
                    body = check(route,200,asset=True)
                    if route in PUBLIC_CARD_ASSETS and body != (site/route.lstrip('/')).read_bytes():
                        raise RuntimeError('Production Registry Card asset mismatch: '+route)
                # Reject an invalid URL before any external HTTP in the isolated test.
                check('/api/universe/public-registry?url=bad',400)
                check('/api/universe/public-image?url=https%3A%2F%2Fevil.example%2Fimage.jpg',400)
                protected = ('/terminal-games/index.html','/api/initialize','/api/v1/registry/search')
                json_account('POST','/api/v1/auth/signup',token,member,origin,status=403)
            for route in (*protected, '/api/v1/accounts/me'):
                check(route,401)
            for route in ('/bootstrap','/ready?forward=1','/seed','/verify','/HostedRuntime/initialize.json',
                          '/api/v1/auth/native/java-observation','/api/v1/auth/native/claim'):
                check(route,404)
            account, cookie = json_account('POST','/api/v1/auth/login',token,admin,origin)
            admin_headers = dict(origin,Cookie=cookie.split(';')[0],**{'X-CSRF-Token':account['csrf_token']})
            if '; Secure' not in cookie: raise RuntimeError('Staging cookie not Secure')
            # Actual workerd ingress must fail closed without sandbox settings;
            # production must never expose the sandbox endpoints.
            from cf.hosted.commerce import CHECKOUT, CANCEL, WEBHOOK
            for route, body in ((CHECKOUT,{'sku':'designer'}),(CANCEL,{'order_id':'0'*32})):
                json_account('POST',route,token,body,admin_headers,status=404 if production else 503)
            json_account('POST',WEBHOOK,token,{},origin,status=404 if production else 400)
            profile = json.loads(check('/api/v1/accounts/me',200,admin_headers))
            if profile.get('stripe_sandbox_checkout'):
                raise RuntimeError('Unconfigured checkout unexpectedly enabled')
            # Exercise authenticated link (not just anonymous login) through
            # actual hosted ingress. Link start must reissue the session AND
            # flow cookie independently, with no provider network access.
            from cf.hosted.federation import FLOW_COOKIE
            from cf.hosted.ucreg_core import COOKIE
            from urllib.parse import parse_qs, urlsplit
            providers = json.loads(check('/api/v1/auth/providers',200,admin_headers))
            for provider in ('steam','discord'):
                if provider not in providers['providers']:
                    raise RuntimeError('Hosted federation fixture missing '+provider)
                request_body = json.dumps({'provider':provider,'mode':'link',
                                           'current_password':admin['password']}).encode()
                status, body, fields = account_request('POST','/api/v1/auth/start',token,request_body,
                    dict(admin_headers,**{'Content-Type':'application/json'}),response_headers=True)
                if status != 200:
                    raise RuntimeError(f'Hosted {provider} link start: HTTP {status}; expected 200')
                cookies = [v for k,v in fields if k.lower()=='set-cookie']
                if (len(cookies)!=2 or not all('; Secure' in c for c in cookies)
                        or not any(c.startswith(COOKIE+'=') for c in cookies)
                        or not any(c.startswith(FLOW_COOKIE+'=') for c in cookies)):
                    raise RuntimeError('Hosted '+provider+' link start did not return separate secure session and flow cookies')
                if dict((k.lower(),v) for k,v in fields).get('x-cinterforge-staging-build') != build_sha256:
                    raise RuntimeError('Hosted link response lacks exact tested build fingerprint')
                authorization = urlsplit(json.loads(body)['url'])
                params = parse_qs(authorization.query)
                redirect = params['openid.return_to' if provider=='steam' else 'redirect_uri'][0]
                if urlsplit(redirect)._replace(query='',fragment='').geturl() != origin['Origin']+'/api/v1/auth/callback/'+provider:
                    raise RuntimeError('Hosted '+provider+' link start returned an incorrect callback origin')
            if check('/terminal-games/index.html',200,admin_headers)!=(site/'terminal-games/index.html').read_bytes():
                raise RuntimeError('Staged game shell mismatch')
            check('/api/initialize',200,admin_headers)
            public_boot = check('/api/universe/initialize',200,admin_headers,asset=True)
            if public_boot != (site/'HostedRuntime/public-initialize.json').read_bytes():
                raise RuntimeError('UCReg initialization differs from staged metadata')
            config = json.loads(public_boot)
            if config.get('default_workspace') != 'Universe' or config.get('templates') != []:
                raise RuntimeError('UCReg bootstrap exposes an unexpected workspace or catalog')
            check('/Code/Workspaces/Universe/Universe.html',200,admin_headers,asset=True)
            check('/Code/Workspaces/Universe/Universe.json',200,admin_headers,asset=True)
            check('/Assets/3D/Card/Card.gltf',200,admin_headers,asset=True)
            check('/api/universe/public-image?url=https%3A%2F%2Fevil.example%2Fimage.jpg',400,admin_headers)
            check('/api/universe/public-registry?url=bad',400,admin_headers)
            invitation,_ = json_account('POST','/api/v1/admin/users',token,{'action':'staging_invite','label':'Fixture'},admin_headers)
            listing,_ = json_account('POST','/api/v1/admin/users',token,{'action':'read'},admin_headers)
            item = next(item for item in listing['invitations'] if item['label']=='Fixture')
            copied,_ = json_account('POST','/api/v1/admin/users',token,{'action':'staging_invite_copy','reference':item['reference']},admin_headers)
            if copied['code'] != invitation['code'] or 'code' in item or not item['copyable']:
                raise RuntimeError('Invitation copy contract failed')
            game = (site/'terminal-games/index.html').read_bytes()
            partial = check('/terminal-games/index.html',206,dict(admin_headers,Range='bytes=0-15'),asset=True,
                            expected_headers={'content-range':f'bytes 0-15/{len(game)}','content-length':'16','accept-ranges':'bytes'})
            if partial != game[:16]:
                raise RuntimeError('Staging byte range mismatch')
            if check('/terminal-games/index.html',416,dict(admin_headers,Range='bytes=999999999-'),asset=True,
                     expected_headers={'content-range':f'bytes */{len(game)}','content-length':'0'}):
                raise RuntimeError('Staging unsatisfiable range returned a body')
            json_account('POST','/api/v1/auth/signup',token,dict(member,invitation='0'*64),origin,status=403)
            _,member_cookie=json_account('POST','/api/v1/auth/signup',token,dict(member,invitation=invitation['code']),origin)
            member_headers={'Cookie':member_cookie.split(';')[0]}
            pending = json.loads(check('/api/v1/accounts/me',200,member_headers))
            created = pending
            json_account('POST','/api/v1/auth/signup',token,dict(member,email='another@example.test',invitation=invitation['code']),origin,status=403)
            if production:
                if pending['staging_access'] is not True or pending['owned_skus']:
                    raise RuntimeError('Invited production member admission/ownership mismatch')
                check('/api/initialize',200,member_headers)
            else:
                if pending['staging_access'] is not False or pending['entitlements'] or pending['owned_skus']:
                    raise RuntimeError('Pending account has staging rights')
                for route in protected:
                    check(route,403,member_headers)
            json_account('POST','/api/v1/admin/users',token,{'action':'staging_access','id':created['id'],'allowed':True},admin_headers)
            if json.loads(check('/api/v1/accounts/me',200,member_headers))['staging_access'] is not True:
                raise RuntimeError('Staging grant did not activate pending session')
            check('/terminal-games/index.html',200,member_headers)
            check('/codeoss/index.html',403,member_headers)
            json_account('POST','/api/v1/admin/users',token,{'action':'staging_access','id':created['id'],'allowed':False},admin_headers)
            if account_request('GET','/terminal-games/index.html',token,headers=member_headers)[0] not in (401,403):
                raise RuntimeError('Revoked tester can still read protected assets')
            json_account('POST','/api/v1/admin/users',token,{'action':'staging_access','id':created['id'],'allowed':True},admin_headers)
            _,member_cookie=json_account('POST','/api/v1/auth/login',token,member,origin)
            member_headers={'Cookie':member_cookie.split(';')[0]}
            json_account('POST','/api/v1/admin/users',token,{'action':'delete','id':created['id']},admin_headers,status=400)
            deleted,_=json_account('POST','/api/v1/admin/users',token,{'action':'delete','id':created['id'],'confirmation':created['cinterforge_id']},admin_headers)
            if deleted.get('deleted') != 1: raise RuntimeError('Staging tester deletion failed')
            check('/api/v1/accounts/me',401,member_headers)
            json_account('POST','/api/v1/auth/login',token,member,origin,status=401)
            next_invitation,_=json_account('POST','/api/v1/admin/users',token,{'action':'staging_invite','label':'Re-enrollment'},admin_headers)
            _,pending_cookie = json_account('POST','/api/v1/auth/signup',token,dict(member,invitation=next_invitation['code']),origin)
            pending_headers={'Cookie':pending_cookie.split(';')[0]}
            pending = json.loads(check('/api/v1/accounts/me',200,pending_headers))
            if pending['id']==created['id'] or pending['cinterforge_id']==created['cinterforge_id']:
                raise RuntimeError('Deleted tester identity was reused')
            if pending['staging_access'] is not production: raise RuntimeError('Recreated user admission mismatch')
            check('/api/initialize',200 if production else 403,pending_headers)
            json_account('POST','/api/v1/auth/logout',token,{},dict(origin,**pending_headers,**{'X-CSRF-Token':pending['csrf_token']}))
            check('/api/v1/accounts/me',401,pending_headers)
        with running(worker_runtime,project,token,'StagingRestart'):
            if account_request('GET','/api/v1/accounts/me',token,headers=admin_headers)[0]!=200:
                raise RuntimeError('Staging session failed to survive restart')
            if account_request('GET','/terminal-games/index.html',token,headers=member_headers)[0] not in (401,403):
                raise RuntimeError('Revocation did not survive restart')


OWNER_HEADER = 'X-Cinter-Probe'


def account_root(builds):
    return builds / 'Applications/UCReg/Cloudflare'


def owner_receipt(builds):
    return account_root(builds) / 'LocalOwner.json'


def account_request(method, path, token, body=None, headers=None, *, port=None, response_headers=False):
    conn = http.client.HTTPConnection('127.0.0.1', PORT if port is None else port, timeout=120)
    try:
        outgoing = dict(headers or {}, **{OWNER_HEADER: token})
        conn.request(method, path, body=body, headers=outgoing)
        with conn.getresponse() as response:
            data = response.read(2 * 1024 * 1024 + 1)
            if len(data) > 2 * 1024 * 1024:
                raise RuntimeError('Account response too large')
            return response.status, data, (response.getheaders() if response_headers else response.getheader('Set-Cookie'))
    finally:
        conn.close()


def json_account(method, path, token, data=None, headers=None, status=200, *, port=None):
    outgoing = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        outgoing['Content-Type'] = 'application/json'
    code, payload, cookie = account_request(method, path, token, body, outgoing, port=port)
    if code != status:
        # Do not echo credentials or cookies; the route and status are sufficient.
        raise RuntimeError(f"{method} {path.partition('?')[0]}: HTTP {code}; expected {status}")
    return json.loads(payload), cookie


def private_json(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())


def legacy_snapshot(path):
    """Read the old account database without opening it as a writable authority."""
    from cf.hosted.account_api import MIGRATION_TABLES, SEQUENCE_TABLES, MIGRATION_LIMIT, IDENTITY_PROFILE_COLUMNS
    if not path.is_file() or path.is_symlink():
        raise RuntimeError('Existing UCReg migration source is not a regular database')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise RuntimeError('Existing UCReg database failed integrity checks; no migration performed')
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables != set(MIGRATION_TABLES) | {'sqlite_sequence'}:
            raise RuntimeError('Existing UCReg schema differs from the supported migration schema; no data was changed')
        if db.execute("SELECT name FROM sqlite_master WHERE type IN ('view','trigger')").fetchone():
            raise RuntimeError('Existing UCReg database contains unsupported custom schema objects')
        result = {}
        for name, columns in MIGRATION_TABLES.items():
            actual = [row[1] for row in db.execute('PRAGMA table_info('+name+')')]
            expected = columns.split()
            allowed = (expected, expected + IDENTITY_PROFILE_COLUMNS.split()) if name == 'linked_identities' else (expected,)
            if name == 'linked_identities':
                allowed += (expected + IDENTITY_PROFILE_COLUMNS.split() + ['discord_grant'],)
            if name == 'sessions':
                allowed += (expected + ['federation_confirmed_at'],)
            if name == 'accounts':
                allowed += (expected + ['minecraft_profile'],)
            if name == 'federation_flows':
                allowed += (expected + ['resource'],)
            if actual not in allowed:
                raise RuntimeError('Existing UCReg schema differs for '+name+'; no data was changed')
            # Recent confirmation is transient; do not transfer it or change the legacy fingerprint.
            selected = expected if name == 'sessions' else actual
            # A same-authority private migration must preserve any existing grant.
            # Empty additive grant storage must not change the legacy fingerprint.
            if name == 'linked_identities' and actual[-1] == 'discord_grant':
                if not db.execute("SELECT 1 FROM linked_identities WHERE discord_grant<>'' LIMIT 1").fetchone():
                    selected = actual[:-1]
            # Preserve the existing legacy fingerprint for empty additive fields.
            if name in ('accounts', 'federation_flows') and actual != expected:
                if not db.execute("SELECT 1 FROM "+name+" WHERE "+actual[-1]+"<>'' LIMIT 1").fetchone():
                    selected = expected
            result[name] = [list(row) for row in db.execute('SELECT '+','.join(selected)+' FROM '+name+' ORDER BY rowid')]
        sequences = dict(db.execute('SELECT name,seq FROM sqlite_sequence'))
        if set(sequences) - SEQUENCE_TABLES:
            raise RuntimeError('Unexpected UCReg ID sequence; no migration performed')
    snapshot = {'tables': result, 'sequences': sequences}
    try:
        encoded = json.dumps({'snapshot': snapshot}, ensure_ascii=True).encode()
    except (TypeError, ValueError) as exc:
        raise RuntimeError('Existing UCReg data contains unsupported migration values') from exc
    if len(encoded) > MIGRATION_LIMIT:
        raise RuntimeError('Existing UCReg database exceeds the bounded atomic migration size; no data was changed')
    return snapshot


@contextmanager
def owner_lock(builds):
    """Serialize ownership changes, not requests or account transactions."""
    root = account_root(builds)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = root / 'Owner.lock'
    if root.is_symlink() or lock.is_symlink():
        raise RuntimeError('Unsafe local UCReg owner lock')
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'r+b') as stream:
        if os.name == 'nt':
            import msvcrt
            if not stream.read(1):
                stream.seek(0); stream.write(b'0'); stream.flush()
            deadline = time.monotonic()+180
            while True:
                stream.seek(0)
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline: raise RuntimeError('UCReg owner startup is still locked')
                    time.sleep(.25)
        else:
            import fcntl
            deadline = time.monotonic()+180
            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline: raise RuntimeError('UCReg owner startup is still locked')
                    time.sleep(.25)
        # OS releases the lock on close or process exit; never unlink it.
        yield


def active_owner(builds):
    receipt = owner_receipt(builds)
    if not receipt.exists() and not receipt.is_symlink():
        return None
    if receipt.is_symlink() or (os.name != 'nt' and receipt.stat().st_mode & 0o077):
        raise RuntimeError('Unsafe local UCReg owner receipt')
    value = json.loads(receipt.read_text(encoding='utf-8'))
    token = value.get('token', '')
    if value.get('port') != ACCOUNT_PORT or not isinstance(token, str) or not re.fullmatch('[0-9a-f]{64}', token):
        # A prior development increment used a different application port.
        # Never attach to it, but retire its receipt only when it has stopped.
        if value.get('port') == PORT and isinstance(token, str) and re.fullmatch('[0-9a-f]{64}', token):
            _available(PORT)
            receipt.unlink()
            return None
        raise RuntimeError('Invalid local UCReg owner receipt')
    try:
        status, body = request('GET', '/ready', token, timeout=2, port=ACCOUNT_PORT)
    except (OSError, http.client.HTTPException):
        _available(ACCOUNT_PORT)  # do not remove proof of an occupied listener
        receipt.unlink()
        return None
    if status != 200 or body != READY:
        raise RuntimeError('Unexpected local UCReg owner identity; no fallback attempted')
    return token


@contextmanager
def application(runtime, files, builds, work):
    """The sole local account service. No WebApp listener or native database writes."""
    runtime.verify()
    _available(ACCOUNT_PORT)
    root = account_root(builds)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = root / 'Data'
    if root.is_symlink() or data.is_symlink():
        raise RuntimeError('Local Workers storage must not be a symlink')
    receipt = owner_receipt(builds)
    token = secrets.token_hex(32)
    legacy = builds / 'Applications/UCReg/Hosted/Data/ucreg.sqlite3'
    admin = root / 'local-admin.json'
    if legacy.exists() or legacy.is_symlink():
        credentials = {'snapshot': legacy_snapshot(legacy)}
    else:
        fresh = not data.exists() or not any(data.iterdir())
        if fresh and not admin.exists():
            private_json(admin, {'email': 'admin@cinterforge.test', 'password': secrets.token_urlsafe(32)})
        credentials = json.loads(admin.read_text()) if admin.is_file() else {}
    with tempfile.TemporaryDirectory(prefix='LocalWorker-', dir=work) as folder:
        project = Path(folder)
        materialize(project, files, token, application=True, data=data, port=ACCOUNT_PORT)
        with running(runtime, project, token, 'Application', port=ACCOUNT_PORT) as process:
            status, payload, _ = account_request('POST', '/bootstrap', token, json.dumps(credentials).encode(),
                                                  {'Content-Type': 'application/json'}, port=ACCOUNT_PORT)
            result = json.loads(payload)
            if status != 200:
                # The private bootstrap returns bounded, non-secret domain errors.
                raise RuntimeError('Local UCReg initialization failed: '+str(result.get('error', status)))
            if result.get('created'):
                if 'snapshot' in credentials:
                    print('[UCReg] Migrated existing account data; original database retained as read-only migration source.', flush=True)
                else:
                    print(f'[UCReg] Created local administrator; private credentials: {admin}', flush=True)
            # Publish only after initialization succeeds. A client cannot see
            # an authenticated but uninitialized account authority.
            private_json(receipt, {'port': ACCOUNT_PORT, 'token': token})
            try:
                print(f'[UCReg] Local account authority: {data}', flush=True)
                yield token, process
            finally:
                receipt.unlink(missing_ok=True)


@contextmanager
def local_application(builds):
    """Start or reuse the one Server-owned account authority for either app.

    The first consumer owns the child until it closes. Other consumers reuse
    its authenticated receipt; a stopped owner is never a different backend.
    """
    from cf.hosted.cloudflare_target import Target
    context = None
    with owner_lock(builds):
        token = active_owner(builds)
        if token is None:
            target = Target(builds)
            files = target.verify(target.staged)
            context = application(Runtime(builds), files, builds, target.work)
            token, process = context.__enter__()
        else:
            process = None
            print('[UCReg] Reusing the running local account authority', flush=True)
    try:
        yield token, process
    finally:
        if context is not None:
            with owner_lock(builds):
                context.__exit__(None, None, None)


def serve_local(builds):
    # The native host supervises this existing RuntimeEnv child over its
    # private stdin/stdout pipe. Only the readiness response contains a grant.
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        with local_application(builds) as (token, process):
            print(json.dumps({'port': ACCOUNT_PORT, 'token': token}), file=output, flush=True)
            sys.stdin.read()


def migration_fixture(path, admin):
    """Create disposable legacy data using the original schema and hash format."""
    from cf.hosted.account_api import install_local_schema
    from cf.hosted.ucreg_core import provision_account
    salt = secrets.token_bytes(32)
    hashed = 'pbkdf2-sha256:600000:' + salt.hex() + ':' + hashlib.pbkdf2_hmac(
        'sha256', admin['password'].encode(), salt, 600000).hex()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        install_local_schema(db)
        db.execute('INSERT INTO users(email,password_hash,role) VALUES (?,?,?)', (admin['email'], hashed, 'admin'))
        account = provision_account(db, db.execute('SELECT id FROM users').fetchone()[0])
        # Include a deleted high-water ID: migration must not recycle it.
        db.execute("INSERT INTO cards(id,name) VALUES (100,'Deleted fixture')")
        db.execute('DELETE FROM cards WHERE id=100')
    return account


def exercise_application(token, legacy=None):
    """Exercise real application routes, optionally importing the old schema."""
    admin = {'email': 'admin@example.test', 'password': secrets.token_urlsafe(32)}
    member = {'email': 'member@example.test', 'password': secrets.token_urlsafe(32)}
    if legacy is not None:
        expected = migration_fixture(legacy, admin)
        before = _hash(legacy)
        snapshot = legacy_snapshot(legacy)
        result, _ = json_account('POST', '/bootstrap', token, {'snapshot': snapshot})
        repeated, _ = json_account('POST', '/bootstrap', token, {'snapshot': snapshot})
        if repeated.get('created') is not False or _hash(legacy) != before:
            raise RuntimeError('Local migration must be idempotent and preserve the source database')
    else:
        result, _ = json_account('POST', '/bootstrap', token, admin)
    if result.get('created') is not True:
        raise RuntimeError('Expected a fresh isolated account store')
    json_account('GET', '/api/v1/accounts/me', token, status=401)
    json_account('POST', '/api/v1/auth/login', token, dict(admin, password='incorrect password'), status=401)
    _, cookie = json_account('POST', '/api/v1/auth/login', token, admin)
    ah = {'Cookie': cookie.split(';', 1)[0]}
    me, _ = json_account('GET', '/api/v1/accounts/me', token, headers=ah)
    ah['X-CSRF-Token'] = me['csrf_token']
    # Verify the real browser entrypoint can create and consume a persisted
    # authorization flow without contacting an external provider or real account.
    browser = {'X-Cinter-Browser-Origin':'http://localhost:20380','Origin':'http://localhost:20380'}
    providers,_ = json_account('GET','/api/v1/auth/providers',token,headers=browser)
    if 'steam' not in providers['providers']:
        raise RuntimeError('Browser federation discovery did not reach the Worker')
    native,_ = json_account('GET','/api/v1/auth/providers',token)
    if native['providers']:
        raise RuntimeError('Native OAuth must remain unavailable without browser handoff')
    result,flow = json_account('POST','/api/v1/auth/start',token,{'provider':'steam','mode':'login'},browser)
    from urllib.parse import parse_qs, urlsplit
    redirect = parse_qs(urlsplit(result['url']).query)['openid.return_to'][0]
    callback = urlsplit(redirect)
    path = callback.path+'?'+callback.query
    json_account('GET',path,token,headers=browser,status=401)  # missing browser proof
    proof = dict(browser,Cookie=flow.split(';',1)[0])
    json_account('GET',path,token,headers=proof,status=401)  # invalid Steam assertion; no outbound call
    json_account('GET',path,token,headers=proof,status=401)  # consumed state cannot replay
    # Native handoff uses the same provider callback and a separate one-use
    # browser launch/claim. Keep a launched flow across the real Test restart.
    client = {'X-Cinter-Native-Federation':'client'}
    external = {'X-Cinter-Native-Federation':'browser'}
    from cf.hosted.cloudflare_account import NATIVE_FLOW_COOKIE
    from cf.hosted.ucreg_core import COOKIE
    discovery,_ = json_account('GET','/api/v1/auth/providers',token,headers=client)
    if 'steam' not in discovery['providers']:
        raise RuntimeError('Native federation discovery did not reach the Worker')
    handoff,session_cookie = json_account('POST','/api/v1/auth/start',token,{'provider':'steam','mode':'login'},client)
    if session_cookie:
        raise RuntimeError('Native authorization start must not issue a session cookie')
    claim = {'claim':handoff['claim']}
    pending,_ = json_account('POST','/api/v1/auth/native/claim',token,claim,client)
    if pending.get('status')!='pending': raise RuntimeError('Unverified native claim was accepted')
    launch = urlsplit(handoff['url'])
    launch_path = launch.path+'?'+launch.query
    status,_,response_headers = account_request('GET',launch_path,token,headers=external,response_headers=True)
    launch_headers = {k.lower():v for k,v in response_headers}
    if status!=303 or not launch_headers.get('set-cookie','').startswith(NATIVE_FLOW_COOKIE+'=') or COOKIE+'=' in launch_headers.get('set-cookie',''):
        raise RuntimeError('Native browser launch did not isolate browser proof')
    json_account('GET',launch_path,token,headers=external,status=401)
    callback = urlsplit(parse_qs(urlsplit(launch_headers['location']).query)['openid.return_to'][0])
    native_return = callback.path+'?'+callback.query
    native_proof = dict(external,Cookie=launch_headers['set-cookie'].split(';',1)[0])
    json_account('GET',native_return,token,headers=external,status=401)
    if legacy is not None:
        if me['cinterforge_id'] != expected:
            raise RuntimeError('Migration changed the existing CinterForge ID')
        # Exercise the shared CSV mutation and check the legacy ID high-water mark.
        json_account('POST', '/api/v1/registry/bulk', token,
                     {'type':'cards','csv':'name,description\nMigrated fixture,Local acceptance\n'}, ah)
        cards, _ = json_account('GET', '/api/v1/registry/search?q=Migrated%20fixture', token, headers=ah)
        # The legacy search returns a result envelope; check the actual row below.
        found = cards.get('cards', cards.get('results', [])) if isinstance(cards, dict) else cards
        if not any(row.get('name') == 'Migrated fixture' and row.get('id', 0) > 100 for row in found):
            raise RuntimeError('Migrated account card sequence was not preserved')
    created, _ = json_account('POST', '/api/v1/admin/users', token, dict(member, action='create', role='member'), ah)
    json_account('POST', '/api/v1/admin/users', token, dict(member, action='create', role='member'), ah, 409)
    _, cookie = json_account('POST', '/api/v1/auth/login', token, member)
    mh = {'Cookie': cookie.split(';', 1)[0]}
    profile, _ = json_account('GET', '/api/v1/accounts/me', token, headers=mh)
    mh['X-CSRF-Token'] = profile['csrf_token']
    if profile['cinterforge_id'] != created['cinterforge_id'] or profile['entitlements']:
        raise RuntimeError('New account snapshot does not match created identity')
    change = {'action':'grant', 'sku':'code', 'id':created['id'], 'reason':'local application acceptance'}
    json_account('POST', '/api/v1/admin/licenses', token, change, mh, 403)
    json_account('POST', '/api/v1/admin/licenses', token, change, {'Cookie':ah['Cookie']}, 403)
    json_account('POST', '/api/v1/admin/licenses', token, change, ah)
    rights, _ = json_account('GET', '/api/v1/accounts/me', token, headers=mh)
    if rights['entitlements'] != ['code']:
        raise RuntimeError('Grant was not reflected in the live member session')
    return {'admin': ah, 'member': mh, 'profile': profile, 'change': change,
            'native': (native_return,native_proof,claim,client)}


def verify_application(token, state):
    # No real provider proof is used by the disposable no-network fixture.
    # The invalid assertion must consume the persisted handoff even after restart.
    native_return,proof,claim,client = state['native']
    pending,_ = json_account('POST','/api/v1/auth/native/claim',token,claim,client)
    if pending.get('status')!='pending': raise RuntimeError('Native handoff did not survive Workers restart')
    json_account('GET',native_return,token,headers=proof,status=401)
    json_account('GET',native_return,token,headers=proof,status=401)
    json_account('POST','/api/v1/auth/native/claim',token,claim,client,status=401)
    json_account('POST','/api/v1/auth/native/claim',token,claim,client,status=401)
    profile, _ = json_account('GET', '/api/v1/accounts/me', token, headers=state['member'])
    if profile['cinterforge_id'] != state['profile']['cinterforge_id'] or profile['entitlements'] != ['code']:
        raise RuntimeError('Account session or grant did not survive Workers restart')
    json_account('POST', '/api/v1/admin/licenses', token, dict(state['change'], action='revoke'), state['admin'])
    profile, _ = json_account('GET', '/api/v1/accounts/me', token, headers=state['member'])
    if profile['entitlements']:
        raise RuntimeError('Revocation did not update the live account')
    json_account('POST', '/api/v1/auth/logout', token, {}, state['member'])
    json_account('GET', '/api/v1/accounts/me', token, headers=state['member'], status=401)


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != 'serve-local':
        raise SystemExit('Local account service is owned by the normal Terminal and WebApp launchers')
    try:
        serve_local(Path(sys.argv[2]).resolve(strict=True))
    except (OSError, RuntimeError, ValueError, http.client.HTTPException) as exc:
        print(f'[UCReg] FAIL: {exc}', file=sys.stderr, flush=True)
        raise SystemExit(1) from None
