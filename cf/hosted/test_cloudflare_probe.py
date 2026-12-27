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
BUILDS = SERVER.parent / "Builds"
INTERMEDIATES = BUILDS / "Intermediates/WebApps"


@contextmanager
def reference_folder():
    INTERMEDIATES.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='CloudflareReference-', dir=INTERMEDIATES) as folder:
        yield Path(folder)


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
                'src/cf/hosted/cloudflare_account.py'})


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
                db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)', (digest(session), 1, 0, 'c'*64, 2**31-1))
                Accounts.change_manual_grant(db, account, account, 'code', 'grant', 'migration fixture')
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
                    me,_=runtime.json_account('GET','/api/me.php',token,headers=headers,port=port)
                    self.assertEqual(me['cinterforge_id'],account)
                    self.assertEqual(me['entitlements'],['code'])
                    self.assertFalse((runtime.account_root(builds)/'local-admin.json').exists())
                    snapshot=runtime.legacy_snapshot(legacy)
                    changed=copy.deepcopy(snapshot)
                    changed['tables']['users'][0][1]='different@example.test'
                    runtime.json_account('POST','/bootstrap',token,{'snapshot':changed},status=409,port=port)
                    self.assertEqual(legacy.read_bytes(),before)
                self.assertFalse(runtime.owner_receipt(builds).exists())
                with runtime.local_application(builds) as (token, process):
                    me,_=runtime.json_account('GET','/api/me.php',token,headers=headers,port=port)
                    self.assertEqual(me['cinterforge_id'],account)
                    self.assertEqual(me['entitlements'],['code'])
                self.assertEqual(starts,[port,port])
                self.assertEqual(legacy.read_bytes(),before)
                self.assertFalse(runtime.owner_receipt(builds).exists())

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
            transport = AccountTransport(transaction)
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
                    result = transport.dispatch(self.command, self.path, dict(self.headers), body)
                    payload = result['body'].encode()
                    self.send_response(result['status'])
                    for key, value in result['headers'].items(): self.send_header(key,value)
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
                    owner = SimpleNamespace(mutable_builds=builds, account_service_lock=threading.Lock(), account_service=None)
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
                            self.assertEqual((await get('/api/v1/auth/providers', origin_headers)).status, 200)
                            created = await (await post('/api/manage_users.php', dict(credentials,action='create',role='member'),admin_headers)).json()
                            await post('/api/login.php', credentials, dict(origin_headers, Origin='http://evil.invalid'),403)
                            logged = await post('/api/login.php', credentials, origin_headers)
                            csrf = (await logged.json())['csrf_token']
                            headers = dict(origin_headers, Cookie=COOKIE+'='+logged.cookies[COOKIE].value, **{'X-CSRF-Token': csrf})
                            me = await (await get('/api/me.php',headers)).json()
                            self.assertEqual(me['cinterforge_id'], created['cinterforge_id'])
                            self.assertEqual((await get('/codeoss/out/workbench.js',headers)).status,403)
                            def native_login():
                                code, _, cookie = native.account_request(handler,'POST','/api/login.php',json.dumps(credentials).encode(),{'Content-Type':'application/json'})
                                self.assertEqual(code,200)
                                handler.headers['Cookie'] = cookie.split(';',1)[0]
                                self.assertIsInstance(owner.account_service,native.LocalAccountOwner)
                            def native_me():
                                code, payload, _ = native.account_request(handler,'GET','/api/me.php',None,{})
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
                            await post('/api/logout.php',{},headers)
                            self.assertEqual((await get('/api/me.php',headers)).status,401)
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
                            me=await client.get('/api/me.php',headers=admin_headers)
                            self.assertEqual(me.status,200)
                            from aiohttp import FormData
                            form=FormData()
                            form.add_field('type','cards')
                            form.add_field('csv',b'name,description\nFull WebApp fixture,CSV upload\n',filename='cards.csv',content_type='text/csv')
                            uploaded=await client.post('/api/bulk_upload.php',data=form,headers=admin_headers)
                            self.assertEqual(uploaded.status,200,await uploaded.text())
                            self.assertEqual((await uploaded.json())['created'],1)
                            search=await client.get('/api/search.php?q=Full%20WebApp%20fixture',headers=origin_headers)
                            self.assertEqual((await search.json())[0]['name'],'Full WebApp fixture')
                    with patch.object(native,'HTTPConnection',side_effect=native_connection), patch.object(native.subprocess,'Popen',return_value=child) as launch:
                        asyncio.run(both_clients())
                        self.assertIn('serve-local', launch.call_args.args[0])
                    transport = AccountTransport(transaction)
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
