"""Independent Server federation target and shared early Publish prerequisite.

Only Publish contacts the live service. Recovery uses the same local lifecycle
and deploys only tested Stage bytes, never the full UCReg account backend.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import socket
import ssl
import subprocess
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SERVER = Path(__file__).resolve().parents[2]

SOURCE = Path(__file__).with_name('federation_relay.mjs')
CHANNELS = ('internal', 'beta', 'release', 'dryrun')
DOMAIN = 'ucreg.io'
SCRIPT = 'cinterforge-federation-relay'
ROUTE = DOMAIN + '/api/v1/auth/relay/*'
PUBLIC = 'https://' + ROUTE[:-1]
LOCAL = 'http://localhost:20380/api/v1/auth/callback/'
API = 'https://api.cloudflare.com/client/v4'
ID = re.compile(r'[a-fA-F0-9]{32}\Z')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, *, method='GET', data=None, headers=None, timeout=12, max_bytes=2 * 1024 * 1024):
    # Never forward an API bearer token or follow a callback into localhost.
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as res:
            return res.status, res.headers, res.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.headers, exc.read(max_bytes + 1)


def healthy(report=None):
    """Live protocol probe; report only safe, actionable diagnostics on failure."""
    def reject(problem):
        if report is not None:
            report('[AUTH CHECK] ' + endpoint + ': ' + problem)
        return False

    headers = {'Cache-Control': 'no-cache', 'Accept': 'text/plain'}
    endpoint = 'GET health'
    try:
        status, response, body = request(PUBLIC + 'health', headers=headers)
        if status != 200:
            return reject(f'HTTP {status}; expected 200 (check DNS, HTTPS and Worker route)')
        if body != b'CinterForge federation relay v1':
            return reject('HTTP 200 but response is not the federation health marker (check Worker routing)')
        if 'no-store' not in response.get('Cache-Control', ''):
            return reject('Health response missing Cache-Control no-store (check Cloudflare response rules)')
        # Synthetic, non-secret cancellation; no provider or account touched.
        state = uuid.uuid4().hex + uuid.uuid4().hex
        data = urllib.parse.urlencode({'state': state, 'error': 'access_denied'})
        for provider in ('apple', 'cloudflare'):
            endpoint = ('POST ' if provider == 'apple' else 'GET ') + provider
            if provider == 'apple':
                status, response, _ = request(PUBLIC + provider, method='POST', data=data.encode(),
                    headers={**headers, 'Content-Type': 'application/x-www-form-urlencoded'})
            else:
                status, response, _ = request(PUBLIC + provider + '?' + data, headers=headers)
            if status != 303:
                return reject(f'HTTP {status}; expected 303 callback handoff (check Worker routing or security rules)')
            if response.get('Location') != LOCAL + provider + '?' + data:
                return reject('HTTP 303 but callback Location differs from the fixed localhost handoff')
            if 'no-store' not in response.get('Cache-Control', ''):
                return reject('Callback response missing Cache-Control no-store (check Cloudflare response rules)')
            if response.get('Referrer-Policy') != 'no-referrer':
                return reject('Callback response missing exact Referrer-Policy no-referrer (check Cloudflare response rules)')
        return True
    except (OSError, ValueError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        # Never log provider response bodies, URLs, query strings, redirects,
        # headers or arbitrary exception messages; only a safe classification.
        if isinstance(reason, socket.gaierror):
            problem = 'DNS resolution failed for ucreg.io'
        elif isinstance(reason, ssl.SSLError):
            problem = 'TLS verification or handshake failed for ucreg.io'
        elif isinstance(reason, TimeoutError):
            problem = 'HTTPS request timed out'
        elif isinstance(exc, ValueError):
            problem = 'Invalid HTTPS request or response'
        else:
            problem = 'HTTPS connection failed for ucreg.io'
        return reject(problem)


def credentials():
    """Read the existing private developer configuration, never R2 S3 keys."""
    # The owner transport already supports both top-level and providers/env shapes.
    from cf.build_cinterforge.publishing import cloudflare_r2_sync as r2
    explicit = (os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or
                os.environ.get('CINTER_CLOUDFLARE_CONFIG') or
                os.environ.get('CINTERFORGE_CONFIG_JSON'))
    home = Path.home()
    if os.name != 'nt':
        try:
            import pwd
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        except (ImportError, KeyError, OSError):
            pass
    paths = r2._candidate_config_paths(Path(explicit) if explicit else home / 'cfdev/config.json')
    choices = []
    explicit_token = os.environ.get('CLOUDFLARE_API_TOKEN')
    for path in paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise RuntimeError('Cannot read existing private Cloudflare configuration') from None
        if not isinstance(data, dict):
            raise RuntimeError('Invalid private Cloudflare configuration')
        configured = r2._provider_from_config(data, 'cloudflare_workers')
        if configured and configured.get('enabled', True) is not False:
            token = configured.get('CLOUDFLARE_API_TOKEN') or configured.get('api_token')
            zone = configured.get('CLOUDFLARE_ZONE_ID') or configured.get('zone_id') or ''
            account = configured.get('CLOUDFLARE_ACCOUNT_ID') or configured.get('account_id') or ''
            if token:
                # A deliberately configured Workers credential takes precedence
                # over a cache-purge-only token from the storage provider.
                return validate_credentials(token, zone, account)
        for name in r2._provider_names(data):
            cfg = r2._provider_from_config(data, name)
            if not cfg or cfg.get('enabled', True) is False:
                continue
            if r2._extract_canonical_fields(cfg).get('bucket') != 'cinterforge':
                continue
            token = cfg.get('cache_api_token') or cfg.get('CLOUDFLARE_API_TOKEN')
            zone = cfg.get('cache_zone_id') or cfg.get('zone_id') or cfg.get('CLOUDFLARE_ZONE_ID') or ''
            if token:
                choices.append((token, zone, ''))
    if explicit_token:
        return validate_credentials(explicit_token, os.environ.get('CLOUDFLARE_ZONE_ID', ''),
                                    os.environ.get('CLOUDFLARE_ACCOUNT_ID', ''))
    unique = list(dict.fromkeys(choices))
    if len(unique) == 1:
        return validate_credentials(*unique[0])
    raise RuntimeError('Configure providers.cloudflare_workers.env.CLOUDFLARE_API_TOKEN in the existing private config.json; '
                       'requires Workers Scripts Write, Workers Routes Write and Zone Read for ucreg.io')


def validate_credentials(token, zone, account):
    if not isinstance(token, str) or not token.strip() or re.search(r'\s', token):
        raise RuntimeError('Invalid Cloudflare Workers API token configuration')
    if any(not isinstance(value, str) or (value and not ID.fullmatch(value)) for value in (zone, account)):
        raise RuntimeError('Invalid Cloudflare account or zone identifier')
    return token, zone, account


def cf_request(token, method, path, payload=None, *, content_type='application/json', timeout=12):
    data = payload if isinstance(payload, bytes) else (json.dumps(payload).encode() if payload is not None else None)
    status, _, body = request(API + path, method=method, data=data, headers={
        'Authorization': 'Bearer ' + token, 'Content-Type': content_type, 'Accept': 'application/json'}, **({'timeout': timeout} if timeout != 12 else {}))
    # The domain-detachment endpoint returns HTTP 204 with no JSON envelope.
    # Only an empty, successful DELETE may use this response contract. The
    # caller must still verify that the owned domain is absent afterwards.
    if method == 'DELETE' and status == 204 and not body:
        return None
    try:
        result = json.loads(body)
    except (UnicodeError, ValueError):
        result = {}
    if not isinstance(result, dict) or not 200 <= status < 300 or result.get('success') is not True:
        # Use fixed endpoint templates, never arbitrary URL segments, queries,
        # response messages, multipart bodies, headers or bearer credentials.
        endpoint = urllib.parse.urlsplit(path).path
        templates = (
            (r'/zones', '/zones'),
            (r'/zones/[^/]+', '/zones/{zone}'),
            (r'/zones/[^/]+/dns_records', '/zones/{zone}/dns_records'),
            (r'/zones/[^/]+/workers/routes', '/zones/{zone}/workers/routes'),
            (r'/accounts/[^/]+/workers/scripts', '/accounts/{account}/workers/scripts'),
            (r'/accounts/[^/]+/workers/scripts/[^/]+', '/accounts/{account}/workers/scripts/{worker}'),
            (r'/accounts/[^/]+/workers/scripts/[^/]+/deployments', '/accounts/{account}/workers/scripts/{worker}/deployments'),
            (r'/accounts/[^/]+/workers/scripts/[^/]+/subdomain', '/accounts/{account}/workers/scripts/{worker}/subdomain'),
            (r'/accounts/[^/]+/workers/scripts/[^/]+/assets-upload-session', '/accounts/{account}/workers/scripts/{worker}/assets-upload-session'),
            (r'/accounts/[^/]+/workers/assets/upload', '/accounts/{account}/workers/assets/upload'),
            (r'/accounts/[^/]+/workers/domains', '/accounts/{account}/workers/domains'),
            (r'/accounts/[^/]+/workers/domains/[^/]+', '/accounts/{account}/workers/domains/{domain}'),
        )
        label = next((template for pattern, template in templates if re.fullmatch(pattern, endpoint)), 'unrecognized endpoint')
        errors = result.get('errors') if isinstance(result, dict) else None
        codes = sorted({row['code'] for row in errors if isinstance(row, dict)
                        and type(row.get('code')) is int and 0 <= row['code'] <= 99999999}) if isinstance(errors, list) else []
        detail = ', '.join(map(str, codes[:20])) if codes else 'not returned'
        hint = ('; verify account, zone, token scope and provider permissions' if status in (401, 403) else '')
        raise RuntimeError(f'Cloudflare Workers API {method} {label} failed (HTTP {status}); Cloudflare error codes: {detail}{hint}')
    return result.get('result')


def resolve_zone(token, zone, account):
    """Resolve the existing active UCReg zone without mutating Cloudflare."""
    if zone:
        target = cf_request(token, 'GET', '/zones/' + zone)
    else:
        targets = cf_request(token, 'GET', '/zones?name=ucreg.io&status=active')
        if not isinstance(targets, list) or len(targets) != 1:
            raise RuntimeError('Cannot uniquely resolve the existing ucreg.io Cloudflare zone')
        target = targets[0]
    if not isinstance(target, dict) or target.get('name') != DOMAIN or target.get('status') != 'active':
        raise RuntimeError('Configured Cloudflare zone is not the active ucreg.io zone')
    zone = target.get('id', '')
    resolved = (target.get('account') or {}).get('id', '')
    if not isinstance(zone, str) or not ID.fullmatch(zone) or not isinstance(resolved, str) or not ID.fullmatch(resolved) or (account and account != resolved):
        raise RuntimeError('Cloudflare zone/account identity mismatch; no deployment attempted')
    return zone, resolved


def install(source):
    """Deploy the exact tested module supplied by the owner lifecycle."""
    token, zone, account = credentials()
    zone, resolved = resolve_zone(token, zone, account)
    routes_path = '/zones/' + zone + '/workers/routes'
    routes = cf_request(token, 'GET', routes_path)
    if not isinstance(routes, list):
        raise RuntimeError('Cannot verify existing Cloudflare Worker routes')
    already = False
    for row in routes:
        pattern = row.get('pattern', '')
        normalized = re.sub(r'^https?://', '', pattern, flags=re.I)
        if normalized.startswith(DOMAIN + '/api/v1/auth/relay/'):
            if pattern == ROUTE and row.get('script') == SCRIPT:
                already = True
            elif row.get('script') != SCRIPT or pattern != ROUTE:
                raise RuntimeError('Existing federation callback route conflicts; preserving its owner')
    boundary = 'CinterForge' + uuid.uuid4().hex
    metadata = {'main_module': 'federation_relay.mjs', 'compatibility_date': '2026-12-28',
                'bindings': [], 'observability': {'enabled': False}, 'logpush': False, 'tail_consumers': []}
    parts = []
    for name, content_type, value in [('metadata', 'application/json', json.dumps(metadata).encode()),
            ('federation_relay.mjs', 'application/javascript+module', source)]:
        filename = '; filename="federation_relay.mjs"' if name.endswith('.mjs') else ''
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{filename}\r\nContent-Type: {content_type}\r\n\r\n'.encode(), value, b'\r\n']
    parts.append(f'--{boundary}--\r\n'.encode())
    script_path = '/accounts/' + resolved + '/workers/scripts/' + SCRIPT
    cf_request(token, 'PUT', script_path, b''.join(parts), content_type='multipart/form-data; boundary=' + boundary)
    cf_request(token, 'POST', script_path + '/subdomain', {'enabled': False, 'previews_enabled': False})
    if not already:
        cf_request(token, 'POST', routes_path, {'pattern': ROUTE, 'script': SCRIPT})


def relay_node():
    """Reuse installed DevTools or the host's existing Node; no npm environment."""
    from cf.io.CinterIO import application_root
    system = platform.system()
    if system == 'Darwin':
        candidate = application_root() / 'Toolchains/mac/env/bin/node'
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js is unavailable; prepare the existing CinterForge DevTools through its owner lifecycle')
    return node


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _replace(path, data):
    """Atomically replace one generated output, reusing unchanged bytes."""
    from ServerSDK.Common.Hosting.filesystem import generated_scratch
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with generated_scratch(dir=path.parent, prefix='Candidate-') as scratch:
        pending = Path(scratch) / path.name
        pending.write_bytes(data)
        pending.replace(path)
    return True


class FederationTarget:
    """One dependency-free Worker product, no other owner build or runtime."""
    def __init__(self, builds=None, report=print):
        if builds is None:
            from cf.io.CinterIO import cinterforgeBuildsRootPath
            builds = cinterforgeBuildsRootPath(SERVER)
        self.root = builds / 'Applications/CinterForgeServer/Federation'
        self.built = self.root / 'Built/federation_relay.mjs'
        self.staged = self.root / 'Staged/federation_relay.mjs'
        self.receipt = self.root / 'Staged/Test.json'
        self.report = report

    def setup(self):
        # This module has no external dependencies. Reuse the existing toolchain.
        node = relay_node()
        result = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=15)
        if result.returncode:
            raise RuntimeError('Existing Node.js cannot run: ' + (result.stderr or result.stdout).strip())
        self.report(f'[AUTH SETUP] CURRENT: {node} {result.stdout.strip()} (no service availability required)')

    def build(self):
        source = SOURCE.read_bytes()
        if not source:
            raise RuntimeError('Empty authored federation module')
        action = 'BUILT' if _replace(self.built, source) else 'CURRENT'
        self.report(f'[AUTH BUILD] {action}: {self.built} sha256={_sha(source)}')

    def stage(self):
        if not self.built.is_file():
            raise RuntimeError('Missing federation Build output; run the owner Build phase')
        source = self.built.read_bytes()
        # Test receipt is for the exact staged bytes, not the authored checkout.
        if not self.staged.is_file() or self.staged.read_bytes() != source:
            self.receipt.unlink(missing_ok=True)
        action = 'STAGED' if _replace(self.staged, source) else 'CURRENT'
        self.report(f'[AUTH STAGE] {action}: {self.staged} sha256={_sha(source)}')

    def test(self):
        from cf.hosted.test_cloudflare_probe import verify_relay_contract
        self.receipt.unlink(missing_ok=True)
        if not self.staged.is_file():
            raise RuntimeError('Missing federation Stage output; run the owner Stage phase')
        source = self.staged.read_bytes()
        evidence = verify_relay_contract(relay_node(), self.staged)
        if source != self.staged.read_bytes():
            raise RuntimeError('Federation Stage output changed during Test; repeat Stage and Test')
        _replace(self.receipt, self._test_receipt(source))
        self.report('[AUTH TEST] PASS: ' + evidence + ' (local JavaScript runtime; live Cloudflare separate)')

    @staticmethod
    def _test_receipt(source):
        return (json.dumps({'schema': 'cinterforge.federation.test.v1', 'sha256': _sha(source)}, sort_keys=True) + '\n').encode()

    def accepted(self):
        if not self.staged.is_file() or not self.receipt.is_file():
            raise RuntimeError('Missing federation Stage/Test output; run ./Cinter all federation')
        source = self.staged.read_bytes()
        if self.receipt.read_bytes() != self._test_receipt(source):
            raise RuntimeError('Federation Stage differs from its Test receipt; run ./Cinter all federation')
        return source

    def prepare(self):
        self.setup()
        self.build()
        self.stage()
        self.test()

    def publish(self, channel):
        if channel not in CHANNELS:
            raise ValueError('Invalid federation publication channel')
        source = self.accepted()
        if channel == 'dryrun':
            self.report(f'[AUTH PUBLISH] DRY RUN: {SCRIPT} {ROUTE} sha256={_sha(source)}; no cloud access')
            return
        # The relay itself is a shared live prerequisite, not a per-channel
        # service. Explicit Publish updates it even if the previous version is live.
        self.report(f'[AUTH PUBLISH] Deploying tested relay: {channel} sha256={_sha(source)}')
        install(source)
        self.report('[AUTH PUBLISH] Cloudflare accepted Worker and route configuration; verifying public HTTPS callbacks')
        for attempt in range(6):
            if healthy(report=self.report):
                self.report('[AUTH PUBLISH] Ready: callback service live')
                return
            if attempt < 5:
                time.sleep(2)
        raise RuntimeError('Federation callback service remains unavailable after deployment; publication stopped before upload')


def require_live():
    print('[AUTH PUBLISH] Checking live federation callback service', flush=True)
    if healthy(report=lambda message: print(message, flush=True)):
        print('[AUTH PUBLISH] CURRENT: callback service live', flush=True)
        return
    print('[AUTH PUBLISH] Callback service unavailable; restoring dedicated Worker', flush=True)
    target = FederationTarget()
    target.prepare()
    target.publish('release')


def lifecycle(argv):
    """Dispatch the standard owner verbs; no separate public script workflow."""
    parser = argparse.ArgumentParser(prog='./Cinter', usage='%(prog)s <setup|build|stage|test|all|publish> federation [publish <channel>]')
    parser.add_argument('phase', choices=('setup', 'build', 'stage', 'test', 'all', 'publish'))
    parser.add_argument('target', choices=('federation',))
    parser.add_argument('tail', nargs='*')
    args = parser.parse_args(argv)
    channel = None
    if args.phase == 'publish':
        if len(args.tail) != 1 or args.tail[0] not in CHANNELS:
            parser.error('publish federation requires an explicit channel: ' + ', '.join(CHANNELS))
        channel = args.tail[0]
    elif args.phase == 'all' and args.tail:
        if len(args.tail) != 2 or args.tail[0] != 'publish' or args.tail[1] not in CHANNELS:
            parser.error('all federation accepts only publish <channel>')
        channel = args.tail[1]
    elif args.tail:
        parser.error('unexpected arguments')
    from cf.io.CinterIO import application_root
    logs = application_root() / 'Logs/CinterForgeServer/Lifecycle'
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / f'{args.phase}-federation.log'
    with log_path.open('w', encoding='utf-8') as log:
        def report(message):
            print(message, flush=True)
            log.write(message + '\n'); log.flush()
        target = FederationTarget(report=report)
        try:
            if args.phase == 'all':
                target.prepare()
            elif args.phase != 'publish':
                getattr(target, args.phase)()
            if channel:
                target.publish(channel)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            report(f'[AUTH {args.phase.upper()}] FAIL: {exc}')
            return 1
        report(f'[Cinter {args.phase}] PASS federation; log: {log_path}')
    return 0


def requested(owner, args):
    """Only actual publication intent, never ordinary local lifecycle phases."""
    args = list(args)
    if not args:
        return False
    if owner == 'terminal' and args[:2] == ['host', 'publish']:
        return '--dry-run' not in args and '--dryrun' not in args
    if args[0] == 'all':
        if owner == 'plugins':
            return args[1:2] in (['UCReg'], ['publish']) or args[1:3] == ['all', 'publish']
        offset = 3 if owner == 'server' and args[1:2] == ['runtimeenv'] else 2
        return len(args) > offset+1 and args[offset] == 'publish' and args[offset+1] != 'dryrun'
    if args[0] == 'deploy' and owner == 'craftmaster':
        return True
    if args[0] not in ('publish', 'steam-publish'):
        return False
    if '--dry-run' in args or '--dryrun' in args or args[-1] == 'dryrun':
        return False
    if owner == 'terminal':
        if args[1:2] in (['assets'], ['stories'], ['content'], ['lagomorph']):
            return True
        if args[1:2] == ['world']:
            return len(args) > 2
        return args[-1] in ('internal', 'beta', 'release', 'public')
    if owner == 'craftmaster':
        if args in (['publish'], ['publish', 'craftmaster'], ['publish', 'world']):
            return False
        return True
    return True


def main(argv):
    try:
        if len(argv) >= 2 and argv[1] == 'federation':
            return lifecycle(argv)
        if not argv or requested(argv[0], argv[1:]):
            require_live()
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'[AUTH PUBLISH] FAIL: {exc}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
