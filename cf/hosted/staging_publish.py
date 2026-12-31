"""Private staging lifecycle, consuming the existing WebApp and Worker owners.

The local compatibility artifact is never uploaded as a fixture. Publish uses
its exact verified Python module closure, a separate staging binding, a tested
asset manifest and a fixed staging domain. No production or local DB access.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
from pathlib import Path
import re
import secrets
import socket
import stat
import ssl
import time
import uuid
from urllib.parse import urlencode
from urllib.error import URLError

from cf.hosted.cloudflare_account import (STAGING_ORIGIN, PRODUCTION_ORIGIN, MAX_ASSET_BYTES,
                                           staging_asset_route, staging_asset_excluded,
                                           PUBLIC_CARD_ASSETS, LINK_PREVIEW_ASSET)
from cf.hosted.cloudflare_target import Target, SERVER
from cf.hosted import cloudflare_runtime as runtime, federation_publish as cloud
from cf.hosted.federation import developer_credentials, provider_settings, FederationCore
from cf.hosted.ucreg_core import email_field, password_hash, RegistryError
from cf.hosted.commerce import SANDBOX_KEY, WEBHOOK_KEY, WEBHOOK, hosted_commerce
from ServerSDK.Common.Hosting.filesystem import generated_scratch

HOST = 'staging.ucreg.io'
SCRIPT = 'cinterforge-ucreg-staging'
MIGRATION = 'ucreg-staging-v1'
EMAIL = 'CINTER_AUTH_STAGING_ADMIN_EMAIL'
PASSWORD = 'CINTER_AUTH_STAGING_ADMIN_PASSWORD'
PRODUCTION_HOST = 'ucreg.io'
PRODUCTION_SCRIPT = 'cinterforge-ucreg-production'
PRODUCTION_MIGRATION = 'ucreg-production-v1'
PRODUCTION_EMAIL = 'CINTER_AUTH_PRODUCTION_ADMIN_EMAIL'
PRODUCTION_PASSWORD = 'CINTER_AUTH_PRODUCTION_ADMIN_PASSWORD'
STORE_SCRIPT = '/Code/Components/StorePanel.js'
MAX_ASSETS = 20000  # safe on either Workers plan
# DNS negative caches can outlive a newly attached Cloudflare custom domain.
# Give normal activation five minutes without tearing down its managed DNS.
DNS_ACTIVATION_DELAYS = (3, 6, 12, 24, 45, 60, 60, 60, 30)


class DNSActivationPending(RuntimeError):
    """No HTTP response was obtained: activation is unverified, not rejected."""


def canonical(value):
    return (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_inventory():
    """Fingerprint authored inputs; generated output is inventoried separately."""
    web = SERVER.parent / 'CinterForgeWebApp'
    from cf.hosted.store_catalog import catalog_path, load_catalog
    path = catalog_path()
    load_catalog(path)
    result = {'cfdev/store.json': runtime._hash(path)}
    for name in ('Cinter','layouts','static','Assets','config','data','content','runtime','tools'):
        root = web / name
        paths = (root,) if root.is_file() else root.rglob('*')
        for path in sorted(paths):
            relative = path.relative_to(web)
            if any(part.startswith('.') or part == '__pycache__' for part in relative.parts):
                continue
            if path.is_symlink():
                raise RuntimeError('Unexpected symlink in authored WebApp: ' + str(relative))
            if path.is_file():
                result[relative.as_posix()] = runtime._hash(path)
    # The other authored browser producer is the Terminal owner. Include the
    # current stage deployment code itself in acceptance identity as well.
    terminal = SERVER.parent/'CinterForgeTerminal/webapp'
    for name in ('index.html','CinterForgeTerminal.js','client','css','data','ocr','joshua','codeoss/CinterForgeCodeOSS.js'):
        root=terminal/name
        for path in sorted((root,) if root.is_file() else root.rglob('*')):
            relative=path.relative_to(terminal)
            if any(part.startswith('.') or part=='__pycache__' for part in relative.parts): continue
            if path.is_symlink(): raise RuntimeError('Unexpected Terminal browser symlink: '+str(relative))
            if path.is_file(): result['Terminal/'+relative.as_posix()]=runtime._hash(path)
    # A producer recipe change must also invalidate an existing staging receipt.
    code_producer = terminal.parent / 'host/codeoss/producer.py'
    result['Terminal/host/codeoss/producer.py'] = runtime._hash(code_producer)
    for name in ('staging_publish.py','cloudflare_target.py','cloudflare_runtime.py','federation_publish.py','stripe_catalog.py','store_catalog.py'):
        result['Server/'+name]=runtime._hash(Path(__file__).with_name(name))
    return digest(canonical(result))


def site_inventory(site, *, production=False):
    """Exact reviewed asset closure, never publish hidden or private files."""
    index = site / 'index.html'
    if site.is_symlink() or not index.is_file() or index.is_symlink():
        raise RuntimeError('Missing private staging Hugo output')
    shell = index.read_text(encoding='utf-8')
    if production:
        if 'CINTERFORGE_PUBLIC_PRODUCTION = true' not in shell or 'CINTERFORGE_PRIVATE_STAGING = true' in shell or 'data-production-anonymous' not in shell:
            raise RuntimeError('Site was not built for the approved public production policy')
    elif 'CINTERFORGE_PRIVATE_STAGING = true' not in shell or 'data-staging-public' not in shell:
        raise RuntimeError('Site was not built for the approved private staging policy')
    manifest, hashes, folded = {}, {}, set()
    oversized = []
    for path in sorted(site.rglob('*')):
        rel = path.relative_to(site)
        # Finder can recreate these regular metadata files after the browser
        # producer has pruned its candidate, including during the workerd Test.
        # They are never part of the asset closure or the upload manifest. Only
        # these known file basenames are exempt; links, directories, other
        # hidden files and private assets still fail the boundary check.
        if path.name == '.DS_Store' or path.name.startswith('._'):
            try:
                mode = path.lstat().st_mode
            except FileNotFoundError:
                continue  # transient host metadata disappeared during inventory
            if stat.S_ISREG(mode):
                continue
        if path.is_symlink():
            raise RuntimeError('Unexpected symlink in staging site: ' + str(rel))
        if staging_asset_excluded(rel.parts, directory=path.is_dir()):
            raise RuntimeError('Forbidden staging asset: ' + str(rel))
        if path.is_dir():
            continue
        key = '/' + rel.as_posix()
        if key.casefold() in folded:
            raise RuntimeError('Case-colliding staging asset: ' + key)
        folded.add(key.casefold())
        size = path.stat().st_size
        if size > MAX_ASSET_BYTES:
            oversized.append((key, size))
            continue
        raw = path.read_bytes()
        # Cloudflare's documented direct-upload example uses truncated SHA256
        # of base64(bytes) + extension. Keep full SHA256 for our own evidence.
        asset_hash = digest(base64.b64encode(raw)+path.suffix.lstrip('.').encode())[:32]
        manifest[key] = {'hash': asset_hash, 'size': size}
        hashes[key] = digest(raw)
    if oversized:
        details = '\n'.join(f'  {key}: {size:,} bytes' for key, size in oversized)
        raise RuntimeError(f'{len(oversized)} staging asset(s) exceed Cloudflare 25 MiB limit ({MAX_ASSET_BYTES:,} bytes):\n{details}')
    if len(manifest) > MAX_ASSETS:
        raise RuntimeError('Staging exceeds the reviewed 20,000-asset limit')
    for key in ('/index.html','/Code/CinterForge.js','/Code/Components/SettingsPanel.js',
                '/HostedRuntime/initialize.json','/HostedRuntime/public-initialize.json','/terminal-games/index.html'):
        if key not in manifest:
            raise RuntimeError('Missing required staging asset: ' + key)
    return manifest, hashes


def module_parts(files):
    entry = json.loads(files['wrangler.jsonc'])['main']
    names = [entry] + sorted(name for name in files if name != entry and name.startswith(('src/','python_modules/')))
    parts = []
    for name in names:
        module = name.removeprefix('src/')
        if any(ch in module for ch in ('\r','\n','"','\\')):
            raise RuntimeError('Invalid Worker module path')
        parts.append((module,'text/x-python' if module.endswith('.py') else 'application/octet-stream',files[name]))
    return entry.removeprefix('src/'), parts


def multipart(parts):
    boundary = 'CinterForge' + uuid.uuid4().hex
    chunks = []
    for name, mime, data in parts:
        if any(ch in name for ch in ('\r','\n','"','\\')):
            raise RuntimeError('Invalid multipart part name')
        filename = '' if name == 'metadata' else f'; filename="{name}"'
        chunks.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"{filename}\r\nContent-Type: {mime}\r\n\r\n'.encode(),data,b'\r\n'))
    chunks.append(f'--{boundary}--\r\n'.encode())
    return b''.join(chunks), 'multipart/form-data; boundary='+boundary


def upload_assets(token, account, site, manifest, hashes, *, production=False):
    session = cloud.cf_request(token,'POST',f'/accounts/{account}/workers/scripts/{PRODUCTION_SCRIPT if production else SCRIPT}/assets-upload-session',{'manifest':manifest},timeout=120)
    if not isinstance(session,dict) or not isinstance(session.get('jwt'),str) or not session['jwt'] or not isinstance(session.get('buckets'),list):
        raise RuntimeError('Invalid staging asset upload session')
    upload_token = session['jwt']
    by_hash = {}
    for key, entry in manifest.items():
        if entry['hash'] in by_hash and hashes[by_hash[entry['hash']]] != hashes[key]:
            raise RuntimeError('Staging asset hash collision')
        by_hash[entry['hash']] = key
    buckets = session['buckets']
    seen = set()
    completion = upload_token if not buckets else None
    for index, bucket in enumerate(buckets):
        if not isinstance(bucket,list) or not bucket or any(key not in by_hash or key in seen for key in bucket) or len(set(bucket)) != len(bucket):
            raise RuntimeError('Invalid Cloudflare asset upload bucket')
        parts = []
        for key in bucket:
            seen.add(key)
            path = by_hash[key]
            raw = (site / path.lstrip('/')).read_bytes()
            if digest(raw) != hashes[path]:
                raise RuntimeError('Staged asset changed during Publish: '+path)
            parts.append((key,mimetypes.guess_type(path)[0] or 'application/octet-stream',base64.b64encode(raw)))
        body, mime = multipart(parts)
        result = cloud.cf_request(upload_token,'POST',f'/accounts/{account}/workers/assets/upload?base64=true',body,content_type=mime,timeout=300)
        if index == len(buckets)-1:
            completion = result.get('jwt') if isinstance(result,dict) else None
        print(f'[Staging] Asset bucket {index+1}/{len(buckets)} uploaded',flush=True)
    if not isinstance(completion,str) or not completion:
        raise RuntimeError('Missing Cloudflare asset completion token')
    return completion


def private_settings(*, production=False, values=None):
    if values is None:
        values = developer_credentials(required=True)
    email_key = PRODUCTION_EMAIL if production else EMAIL
    try:
        email = email_field({'email':values.get(email_key)})
    except RegistryError as exc:
        raise RuntimeError(f'providers.ucreg_auth.env.{email_key}: {exc}') from None
    password_key = PRODUCTION_PASSWORD if production else PASSWORD
    password = values.get(password_key)
    try:
        password_hash(password)  # validate policy without retaining the hash
    except RegistryError as exc:
        raise RuntimeError(f'providers.ucreg_auth.env.{password_key}: {exc}') from None
    except UnicodeError:
        raise RuntimeError(f'providers.ucreg_auth.env.{password_key}: invalid Unicode text') from None
    settings = provider_settings(values, strict=True)
    # The shared provider verifier reports only fixed, credential-free reasons.
    FederationCore(None,PRODUCTION_ORIGIN if production else STAGING_ORIGIN,settings,None)
    return email,password,settings


def metadata(files, completion, email, password, settings, *, fresh, build_sha256, production=False, commerce=None):
    if not re.fullmatch(r"[0-9a-f]{64}", build_sha256):
        raise RuntimeError("Invalid staging build fingerprint")
    cfg = json.loads(files['wrangler.jsonc'])
    entry,_ = module_parts(files)
    result = {'main_module':entry,'compatibility_date':cfg['compatibility_date'],
              'compatibility_flags':cfg['compatibility_flags'],
              'bindings':[{'name':'APPLICATION_MODE','type':'plain_text','text':'production' if production else 'staging'},
                          {'name':'STAGING_BUILD_SHA256','type':'plain_text','text':build_sha256},
                          {'name':'ACCOUNTS','type':'durable_object_namespace','class_name':'AccountObject'},
                          {'name':'ASSETS','type':'assets'},
                          {'name':'STAGING_ADMIN_EMAIL','type':'secret_text','text':email},
                          {'name':'STAGING_ADMIN_PASSWORD','type':'secret_text','text':password},
                          {'name':'FEDERATION_SETTINGS','type':'secret_text','text':json.dumps(settings)}],
              'assets':{'jwt':completion,'config':{'run_worker_first':True,'html_handling':'none','not_found_handling':'none'}},
              'observability':{'enabled':False},'logpush':False,'tail_consumers':[],
              'tags':['cinterforge-production' if production else 'cinterforge-private-staging']}
    if production and commerce:
        raise RuntimeError('Sandbox commerce is forbidden in production')
    # Explicit empty binding disables checkout after configuration is removed.
    if not production:
        result['bindings'].append({'name':'STRIPE_SANDBOX_SETTINGS','type':'secret_text','text':json.dumps(commerce or {})})
    if fresh:
        result['migrations'] = {'new_tag':PRODUCTION_MIGRATION if production else MIGRATION,'new_sqlite_classes':['AccountObject']}
    return result


def staging_domain(token, zone, account):
    """Inspect only the exact staging hostname, rejecting foreign ownership."""
    base = f'/accounts/{account}/workers/domains'
    domains = cloud.cf_request(token,'GET',base+'?'+urlencode({'hostname':HOST}))
    if not isinstance(domains,list) or any(not isinstance(row,dict) for row in domains):
        raise RuntimeError('Cannot inspect existing staging domain')
    matches = [row for row in domains if row.get('hostname') == HOST]
    if len(matches)>1 or any(row.get('service')!=SCRIPT or row.get('zone_id')!=zone
                             or row.get('environment','production')!='production' for row in matches):
        raise RuntimeError('Staging hostname belongs to another Worker; preserving it')
    return matches[0] if matches else None


def deployment_versions(deployment):
    """Validate the provider's active version allocation, not a script tag."""
    if not isinstance(deployment, dict) or deployment.get('strategy') != 'percentage':
        raise RuntimeError('Invalid staging deployment strategy')
    rows = deployment.get('versions')
    if not isinstance(rows, list) or not rows:
        raise RuntimeError('Missing staging deployment versions')
    from decimal import Decimal
    versions = []
    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError('Invalid staging deployment version')
        version, percent = row.get('version_id'), row.get('percentage')
        if (not isinstance(version, str) or not re.fullmatch(r'[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}', version)
                or type(percent) not in (int, float) or not 0.01 <= percent <= 100):
            raise RuntimeError('Invalid staging deployment version allocation')
        versions.append({'version_id':version.lower(), 'percentage':percent})
    if len({row['version_id'] for row in versions}) != len(versions) or sum(Decimal(str(row['percentage'])) for row in versions) != 100:
        raise RuntimeError('Invalid staging deployment traffic total')
    return sorted(versions, key=lambda row:row['version_id'])


def active_deployment(token, script_path):
    """The first deployment returned by Cloudflare is the active allocation."""
    result = cloud.cf_request(token, 'GET', script_path+'/deployments')
    rows = result.get('deployments') if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError('Cannot inspect active staging Worker deployment')
    return deployment_versions(rows[0]) if rows else None


def restore_deployment(token, script_path, previous, candidate):
    """Restore traffic to retained versions. Never mutate domains or storage."""
    if previous is None:
        raise RuntimeError('No previous deployed Worker version available for rollback')
    active = active_deployment(token, script_path)
    if active != previous:
        if candidate is None or active != candidate:
            raise RuntimeError('Active Worker changed or upload outcome unknown; refusing to overwrite another deployment')
        # The mutation's successful API envelope acknowledges the request,
        # not the active traffic allocation. Some responses omit the strategy
        # or allocation. Always read back the authoritative deployment list.
        cloud.cf_request(token, 'POST', script_path+'/deployments',
                         {'strategy':'percentage','versions':previous})
        for attempt in range(6):
            active = active_deployment(token, script_path)
            if active == previous:
                return
            if active != candidate:
                raise RuntimeError('Active Worker changed during rollback confirmation; preserving it')
            if attempt < 5:
                print(f'[Staging] Waiting for rollback allocation confirmation ({attempt+1}/5)',flush=True)
                time.sleep(2)
        raise RuntimeError('Previous Worker version allocation not confirmed active')
    if active_deployment(token, script_path) != previous:
        raise RuntimeError('Previous Worker version allocation not confirmed active')


def network_failure(exc):
    reason = exc.reason if isinstance(exc,URLError) else exc
    if isinstance(reason,socket.gaierror): return 'DNS resolution failed'
    if isinstance(reason,ssl.SSLError): return 'TLS verification or handshake failed'
    if isinstance(reason,TimeoutError): return 'HTTPS request timed out'
    return 'HTTPS request failed ('+type(reason).__name__+')'


def cloud_preflight(token, zone, account):
    """Inspect existing owners. Refuse to replace unrelated DNS or Workers."""
    zone, account = cloud.resolve_zone(token,zone,account)
    base = f'/accounts/{account}/workers'
    # The script listing includes the migration tag. Do not adopt an unknown
    # Worker or replay a migration against existing persistent data.
    scripts = cloud.cf_request(token,'GET',base+'/scripts')
    if not isinstance(scripts,list): raise RuntimeError('Cannot inspect existing Worker ownership')
    existing = [row for row in scripts if row.get('id') == SCRIPT]
    if len(existing)>1 or (existing and existing[0].get('migration_tag') != MIGRATION):
        raise RuntimeError('Existing staging Worker has an unknown migration owner; preserving it')
    attached = staging_domain(token,zone,account)
    if attached is None:
        records = cloud.cf_request(token,'GET',f'/zones/{zone}/dns_records?'+urlencode({'name':HOST}))
        if not isinstance(records,list) or records:
            raise RuntimeError('Staging hostname already has DNS records; refusing to overwrite them')
    routes = cloud.cf_request(token,'GET',f'/zones/{zone}/workers/routes')
    if not isinstance(routes,list): raise RuntimeError('Cannot inspect Worker routes')
    import fnmatch
    for row in routes:
        pattern = re.sub(r'^https?://','',row.get('pattern',''),flags=re.I).split('/',1)[0]
        if fnmatch.fnmatchcase(HOST,pattern.lower()):
            raise RuntimeError('Existing Worker route matches staging hostname; refusing to override it')
    return zone,account,not existing,attached is not None


PRODUCTION_ROUTE_OWNERS = {'ucreg.io/reg/*': None, 'ucreg.io/*': PRODUCTION_SCRIPT, 'www.ucreg.io/*': PRODUCTION_SCRIPT}
PRODUCTION_ROUTES = tuple(PRODUCTION_ROUTE_OWNERS)


def production_routes(token, zone):
    import fnmatch
    rows = cloud.cf_request(token,'GET',f'/zones/{zone}/workers/routes')
    if not isinstance(rows,list) or any(not isinstance(row,dict) for row in rows):
        raise RuntimeError('Cannot inspect production Worker routes')
    found = {}
    for row in rows:
        pattern = row.get('pattern','')
        host = re.sub(r'^https?://','',pattern,flags=re.I).split('/',1)[0].lower()
        if not any(fnmatch.fnmatchcase(name,host) for name in (PRODUCTION_HOST,'www.'+PRODUCTION_HOST)):
            continue
        if pattern == cloud.ROUTE and row.get('script') == cloud.SCRIPT:
            continue  # more specific relay route must remain owned by relay
        if pattern not in PRODUCTION_ROUTES or row.get('script') != PRODUCTION_ROUTE_OWNERS[pattern] or pattern in found or not cloud.ID.fullmatch(str(row.get('id',''))):
            raise RuntimeError('Conflicting existing production Worker route; preserving its owner')
        found[pattern] = row['id']
    return found


def production_preflight(token, zone, account):
    zone,account=cloud.resolve_zone(token,zone,account)
    scripts=cloud.cf_request(token,'GET',f'/accounts/{account}/workers/scripts')
    if not isinstance(scripts,list): raise RuntimeError('Cannot inspect production Worker ownership')
    existing=[row for row in scripts if row.get('id')==PRODUCTION_SCRIPT]
    if len(existing)>1 or (existing and existing[0].get('migration_tag')!=PRODUCTION_MIGRATION):
        raise RuntimeError('Existing production Worker has unknown migration owner; preserving it')
    for hostname in (PRODUCTION_HOST,'www.'+PRODUCTION_HOST):
        domains=cloud.cf_request(token,'GET',f'/accounts/{account}/workers/domains?'+urlencode({'hostname':hostname}))
        if not isinstance(domains,list) or any(row.get('hostname')==hostname for row in domains):
            raise RuntimeError('Existing custom domain conflicts with production route; preserving it')
        records=cloud.cf_request(token,'GET',f'/zones/{zone}/dns_records?'+urlencode({'name':hostname}))
        if not isinstance(records,list) or not any(row.get('name')==hostname and row.get('type') in ('A','AAAA','CNAME') and row.get('proxied') is True for row in records):
            raise RuntimeError(f'{hostname} requires its existing proxied DNS record; no DNS changes attempted')
    found=production_routes(token,zone)
    if found and not existing: raise RuntimeError('Production routes exist but Worker missing; preserving DNS and data')
    return zone,account,not existing, bool(found)


def production_attach(token,zone,added):
    endpoint=f'/zones/{zone}/workers/routes'
    for pattern in PRODUCTION_ROUTES:
        if pattern in production_routes(token,zone): continue
        owner = PRODUCTION_ROUTE_OWNERS[pattern]
        payload = {'pattern':pattern, 'script':owner} if owner is not None else {'pattern':pattern}
        result=cloud.cf_request(token,'POST',endpoint,payload)
        identifier = result.get('id','') if isinstance(result,dict) else ''
        if not cloud.ID.fullmatch(str(identifier)):
            raise RuntimeError('Production route creation response unverified; inspect route ownership before retrying')
        added.append((pattern,identifier))
        found=production_routes(token,zone)
        if found.get(pattern) != identifier: raise RuntimeError('New production route not confirmed')


def production_detach_new(token,zone,added):
    for pattern,identifier in reversed(added):
        if production_routes(token,zone).get(pattern)!=identifier:
            raise RuntimeError('Production route changed; refusing to remove it')
        cloud.cf_request(token,'DELETE',f'/zones/{zone}/workers/routes/{identifier}')
        if pattern in production_routes(token,zone): raise RuntimeError('New production route still present after rollback')


def verify_production_routes(token,zone):
    if set(production_routes(token,zone))!=set(PRODUCTION_ROUTES):
        raise RuntimeError('Production routes not confirmed')
    status,headers,_=cloud.request('https://www.ucreg.io/',headers={'Cache-Control':'no-cache'})
    if status!=308 or headers.get('Location')!='https://ucreg.io/':
        raise RuntimeError('Production www redirect not verified')
    if not cloud.healthy(): raise RuntimeError('Existing federation relay not verified after production activation')


def verify_initial_production_admin(email,password,build_sha256):
    """First publication must prove the actual administrator and private ledger."""
    from http.cookies import SimpleCookie
    from cf.hosted.ucreg_core import COOKIE
    origin=PRODUCTION_ORIGIN
    headers={'Origin':origin,'Content-Type':'application/json','Cache-Control':'no-cache'}
    def call(method,path,body=None,extra=None):
        status,response,payload=cloud.request(origin+path,method=method,
            data=canonical(body) if body is not None else None,headers={**headers,**(extra or {})})
        if status!=200 or response.get('X-CinterForge-Staging-Build')!=build_sha256:
            raise RuntimeError(f'Production administrator verification {path}: HTTP {status}; expected current deployment')
        return response,json.loads(payload)
    response,_=call('POST','/api/v1/auth/login',{'email':email,'password':password})
    cookie=SimpleCookie(response.get('Set-Cookie',''))
    if COOKIE not in cookie or not re.fullmatch('[0-9a-f]{64}',cookie[COOKIE].value):
        raise RuntimeError('Production administrator session not issued')
    session_headers={'Cookie':COOKIE+'='+cookie[COOKIE].value}
    _,profile=call('GET','/api/v1/accounts/me',extra=session_headers)
    csrf=profile.get('csrf_token','')
    if not re.fullmatch('[0-9a-f]{64}',csrf): raise RuntimeError('Production administrator session invalid')
    session_headers['X-CSRF-Token']=csrf
    try:
        if profile.get('email')!=email or profile.get('role')!='admin' or profile.get('staging_access') is not True:
            raise RuntimeError('Production administrator identity or access not confirmed')
        _,listing=call('POST','/api/v1/admin/users',{'action':'read'},session_headers)
        users=listing.get('data')
        if not isinstance(users,list) or len(users)!=1 or users[0].get('email')!=email:
            raise RuntimeError('Initial production ledger does not contain exactly the approved administrator')
    finally:
        call('POST','/api/v1/auth/logout',{},session_headers)
    print('[Production] Initial administrator and single-account ledger verified',flush=True)


def verify_store_candidate(site, hashes):
    """Require the exact Store script version that the staging browser loads."""
    script_hash = hashes.get(STORE_SCRIPT, '')
    if not re.fullmatch(r'[0-9a-f]{64}', script_hash):
        raise RuntimeError('Stripe Store script missing from tested site')
    shell = (site / 'index.html').read_text(encoding='utf-8')
    if f'./{STORE_SCRIPT.lstrip("/")}?v={script_hash}' not in shell:
        raise RuntimeError('Stripe Store script version does not match tested site asset')


def verify_live_stripe_binding(secret, build_sha256):
    """Prove live staging is using the configured secret without creating an event or order.

    The intentionally incomplete JSON is signed correctly but fails event validation
    before any ledger or Stripe operation. A missing or incorrect secret fails at
    a different point. Never log the signature, secret or returned body.
    """
    raw = b'{}'
    stamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), stamp.encode() + b'.' + raw, hashlib.sha256).hexdigest()
    try:
        status, headers, payload = cloud.request(STAGING_ORIGIN + WEBHOOK, method='POST', data=raw,
            headers={'Content-Type':'application/json', 'Cache-Control':'no-cache',
                     'Stripe-Signature':f't={stamp},v1={signature}'})
        response = json.loads(payload)
    except (OSError, ValueError, UnicodeError):
        raise RuntimeError('Stripe sandbox webhook binding verification failed; no payment or order submitted') from None
    if (status != 400 or headers.get('X-CinterForge-Staging-Build') != build_sha256
            or not isinstance(response,dict) or response.get('error') != 'Invalid test webhook event.'):
        raise RuntimeError(f'Stripe sandbox webhook binding verification failed (HTTP {status}); check staging Worker signing secret and build')
    print('[Stripe] Live staging Store assets and webhook signing binding verified; real Stripe checkout acceptance outstanding',flush=True)


def verify_live(manifest, hashes, *, build_sha256, production=False):
    """Verify anonymous HTTPS boundary; never log returned bodies or headers."""
    if not re.fullmatch(r"[0-9a-f]{64}", build_sha256):
        raise RuntimeError("Invalid staging build fingerprint")
    checks = (('/',200),('/api/v1/auth/providers',200),('/api/v1/accounts/me',401),
              ('/terminal-games/index.html',401),('/HostedRuntime/initialize.json',404),('/bootstrap',404),
              ('/api/universe/initialize',401),(LINK_PREVIEW_ASSET,200),
              ('/Code/Workspaces/Universe/Universe.html',401),('/api/universe/public-registry',401),
              ('/api/universe/public-image?url=https%3A%2F%2Fcards.scryfall.io%2Fexample.jpg',401))
    if production:
        # Check actual public assets, plus unauthorized workspace and account
        # requests. Invalid registry URLs are rejected without downloading a ZIP.
        checks = (('/',200),('/api/v1/auth/providers',200),('/api/v1/accounts/me',401),
                  ('/terminal-games/index.html',401),('/HostedRuntime/initialize.json',404),('/bootstrap',404),
                  ('/api/universe/initialize',200),(LINK_PREVIEW_ASSET,200),
                  ('/Code/Workspaces/Universe/Universe.html',200),
                  *((path,200) for path in PUBLIC_CARD_ASSETS),('/api/universe/public-registry?url=bad',400),
                  ('/api/universe/public-image?url=https%3A%2F%2Fevil.example%2Fimage.jpg',400))
    # The browser loads the versioned script URL, not just the verified HTML.
    # The exact asset closure includes this boot script in real publications.
    store_path = STORE_SCRIPT + '?v=' + hashes[STORE_SCRIPT] if STORE_SCRIPT in hashes else None
    if store_path:
        checks += ((store_path,200),)
    dns_only = True
    for attempt in range(len(DNS_ACTIVATION_DELAYS)+1):
        retry = None
        missing_no_transform = False
        trailing_lf = False
        deployment_pending = None
        for path, expected in checks:
            try:
                status, headers, body = cloud.request((PRODUCTION_ORIGIN if production else STAGING_ORIGIN)+path,
                    headers={'Cache-Control':'no-cache','Accept-Encoding':'identity'},
                    **({'max_bytes':MAX_ASSET_BYTES} if path=='/' else {}))
            except OSError as exc:
                reason = exc.reason if isinstance(exc,URLError) else exc
                dns_only = dns_only and path=='/' and isinstance(reason,socket.gaierror)
                retry = f'Staging verification GET {path}: {network_failure(exc)}'
                break
            # A response was received. Never classify a later failure as
            # DNS-only activation, even if the next request cannot resolve.
            dns_only = False
            live_build = headers.get('X-CinterForge-Staging-Build', '')
            current_build = live_build == build_sha256
            known_previous_build = not current_build and bool(re.fullmatch(r'[0-9a-f]{64}', live_build))
            if status != expected:
                observed = live_build if re.fullmatch(r'[0-9a-f]{64}', live_build) else 'missing or invalid'
                problem = (f'Staging verification GET {path}: HTTP {status}; expected {expected}'
                           f'; expected build {build_sha256}, observed {observed}')
                # A successful unauthorized response is a security failure,
                # not propagation delay. Restore the prior Worker version.
                if expected in (401,404) and 200 <= status < 300:
                    raise RuntimeError(problem)
                # A previously deployed Worker may still deny a newly public
                # asset while the candidate propagates. Retry the entire boundary
                # only when the response identifies a different valid build.
                # Current-build or unidentified 401s remain hard failures.
                if expected == 200 and status == 401 and known_previous_build:
                    deployment_pending = problem + '; previous edge build still serving'
                    retry = deployment_pending
                    break
                # DNS/certificate activation can yield transient origin errors.
                if status == 404 or 500 <= status < 600:
                    retry = problem
                    break
                raise RuntimeError(problem)
            if 'no-store' not in headers.get('Cache-Control','').lower():
                raise RuntimeError(f'Staging verification GET {path}: HTTP {status}; missing Cache-Control no-store')
            # The build marker identifies the exact locally tested Worker and
            # asset closure. A previous edge deployment is not acceptance,
            # even if its HTML happens to have identical bytes. Never skip
            # status or access checks while waiting for propagation.
            if not current_build:
                observed = live_build if re.fullmatch(r'[0-9a-f]{64}', live_build) else 'missing or invalid'
                detail = f'Staging verification GET {path}: tested build not yet observed at edge (expected {build_sha256}, observed {observed})'
                if path == '/':
                    detail += f'; expected shell SHA-256 {hashes["/index.html"]}, received {digest(body)}'
                deployment_pending = deployment_pending or detail
            if current_build and (path == LINK_PREVIEW_ASSET or (production and path in PUBLIC_CARD_ASSETS) or path == store_path):
                asset_path = STORE_SCRIPT if path == store_path else path
                if digest(body) != hashes[asset_path]:
                    raise RuntimeError(f'Staging verification: {path} differs from tested asset')
            if path=='/':
                encoding = headers.get('Content-Encoding','identity').lower()
                if encoding not in ('','identity'):
                    raise RuntimeError('Staging verification GET /: unexpected content encoding despite identity request')
                # The Worker still emits no-transform and local Test requires
                # it. At the edge, header presence is not proof of integrity;
                # check the actual bytes even if a response rule changes it.
                missing_no_transform = 'no-transform' not in headers.get('Cache-Control','').lower()
                if len(body)>MAX_ASSET_BYTES:
                    raise RuntimeError('Staging verification GET /: live shell exceeds asset size limit')
                if digest(body) != hashes['/index.html']:
                    # An edge can append a single LF outside a complete HTML
                    # document. Prove every original byte is identical; do
                    # not normalize scripts, interior whitespace or other assets.
                    trailing_lf = (body.endswith(b'\n') and body[:-1].rstrip(b' \t\r\n').lower().endswith(b'</html>')
                                   and digest(body[:-1]) == hashes['/index.html'])
                if current_build and digest(body) != hashes['/index.html'] and not trailing_lf:
                    size = manifest.get('/index.html',{}).get('size','unknown')
                    header_hint = '; Cache-Control no-transform missing at edge' if missing_no_transform else ''
                    raise RuntimeError(f'Staging verification GET /: HTTP 200; live shell hash differs from tested asset (expected {size} bytes, received {len(body)} bytes){header_hint}; expected SHA-256 {hashes["/index.html"]}, received SHA-256 {digest(body)}; check staging-scoped Cloudflare HTML transformations, cache/response rules and deployment version')
        if retry is None and deployment_pending is not None:
            retry = deployment_pending
        if retry is None:
            if trailing_lf:
                print('[Staging] WARN: edge appended one LF after complete HTML; all original bytes, preview image and anonymous access boundary verified',flush=True)
            if missing_no_transform:
                print('[Staging] WARN: edge response omitted Cache-Control no-transform; live shell integrity, preview image hashes and anonymous access boundary verified; check staging-scoped Cloudflare response rules',flush=True)
            return
        if dns_only:
            if attempt == len(DNS_ACTIVATION_DELAYS):
                raise DNSActivationPending(retry)
            delay = DNS_ACTIVATION_DELAYS[attempt]
            print(f'[Staging] {retry}; waiting for DNS activation ({attempt+1}/{len(DNS_ACTIVATION_DELAYS)}, {delay}s)',flush=True)
            time.sleep(delay)
        else:
            if attempt >= 5:
                raise RuntimeError(retry)
            level = '' if retry == deployment_pending else 'WARN: '
            print(f'[Staging] {level}{retry}; retrying HTTPS activation check ({attempt+1}/5)',flush=True)
            time.sleep(3)


class StagingTarget:
    def __init__(self, builds, *, production=False):
        self.builds = builds
        self.production = production
        self.mode = 'production' if production else 'staging'
        self.options = {'production': True} if production else {}
        self.root = builds/'Applications/UCReg'/self.mode.capitalize()
        self.site = self.root/'Site'
        self.built = self.root/'Build.json'
        self.staged = self.root/'Stage.json'
        self.tested = self.root/'Test.json'
        # Publication evidence survives ordinary Build/Stage/Test invalidation.
        self.published = self.root/'Published.json'
        self.compatibility = Target(builds)

    def invalidate(self):
        for path in (self.built,self.staged,self.tested): path.unlink(missing_ok=True)

    def record_build(self):
        manifest, hashes = site_inventory(self.site, **self.options)
        self.compatibility.verify(self.compatibility.built)
        cloud._replace(self.built,canonical({'worker':runtime._hash(self.compatibility.built),
                                             'web_source':source_inventory(),'assets':manifest,'sha256':hashes}))
        print('[Staging] Recorded exact browser and Python Worker build',flush=True)

    def current(self):
        if not self.built.is_file(): raise RuntimeError('Missing staging Build receipt; run ./Cinter build staging')
        self.compatibility.verify(self.compatibility.built)
        manifest,hashes = site_inventory(self.site, **self.options)
        value = {'worker':runtime._hash(self.compatibility.built),'web_source':source_inventory(),'assets':manifest,'sha256':hashes}
        if self.built.read_bytes()!=canonical(value): raise RuntimeError('Staging Build is stale; run ./Cinter build staging')
        return value

    def stage(self):
        self.tested.unlink(missing_ok=True)
        current = self.current()
        self.compatibility.stage()
        if runtime._hash(self.compatibility.staged)!=current['worker']: raise RuntimeError('Staged Worker changed')
        cloud._replace(self.staged,canonical(current))
        print('[Staging] Prepared exact private site and Worker for Test',flush=True)

    def accepted_stage(self):
        current=self.current()
        if not self.staged.is_file() or self.staged.read_bytes()!=canonical(current):
            raise RuntimeError('Staging candidate is not staged/current; run ./Cinter stage staging')
        files=self.compatibility.verify(self.compatibility.staged)
        if runtime._hash(self.compatibility.staged)!=current['worker']: raise RuntimeError('Staged Worker changed')
        return current,files

    def test(self):
        self.tested.unlink(missing_ok=True)
        current,files=self.accepted_stage()
        self.compatibility.test()
        runtime.test_staging(runtime.Runtime(self.builds),files,self.root,self.site,build_sha256=digest(canonical(current)), **self.options)
        if self.accepted_stage()[0]!=current: raise RuntimeError('Staging candidate changed during Test')
        cloud._replace(self.tested,canonical({'schema':f'cinterforge.{self.mode}.workerd-test.v1','stage_sha256':digest(canonical(current))}))
        print('[Staging] PASS local workerd hosted ingress and asset boundary; live Cloudflare and browser acceptance separate',flush=True)

    def publish(self, channel):
        current,files=self.accepted_stage()
        expected=canonical({'schema':f'cinterforge.{self.mode}.workerd-test.v1','stage_sha256':digest(canonical(current))})
        if not self.tested.is_file() or self.tested.read_bytes()!=expected:
            raise RuntimeError(f'Missing current actual workerd Test receipt; run ./Cinter test {self.mode}')
        if channel=='dryrun':
            print(f'[{self.mode.capitalize()}] DRY RUN {PRODUCTION_HOST if self.production else HOST}; {len(current["assets"])} assets; no cloud access',flush=True)
            return
        if channel!=('release' if self.production else 'internal'): raise RuntimeError('Invalid hosted publication channel')
        values = developer_credentials(required=True)
        email,password,settings=private_settings(values=values, **self.options)
        token,zone,account=cloud.credentials()
        zone,account,fresh,attached=(production_preflight if self.production else cloud_preflight)(token,zone,account)
        script = PRODUCTION_SCRIPT if self.production else SCRIPT
        script_path=f'/accounts/{account}/workers/scripts/{script}'
        previous = None if fresh else active_deployment(token,script_path)
        verified = None
        if self.published.is_file():
            try:
                record = json.loads(self.published.read_bytes())
                if record['schema'] != f'cinterforge.{self.mode}.published.v1' or record['account'] != account or record['zone'] != zone or record['script'] != script:
                    raise ValueError('publication identity mismatch')
                verified = deployment_versions({'strategy':'percentage','versions':record['versions']})
            except (KeyError,TypeError,ValueError,RuntimeError):
                raise RuntimeError('Invalid previous staging publication receipt; preserving existing deployment and DNS') from None
            if fresh:
                raise RuntimeError('Verified staging publication exists but Worker is missing; preserving data and DNS')
        # The sandbox catalog is an optional, explicitly configured provider
        # prerequisite. Production and dryrun never contact Stripe here.
        commerce = None
        if not self.production:
            from cf.hosted.stripe_catalog import provision_sandbox
            secret = values.get(WEBHOOK_KEY)
            if secret is not None and (SANDBOX_KEY not in values or not isinstance(secret, str) or not re.fullmatch(r'whsec_[A-Za-z0-9_]+', secret)):
                raise RuntimeError('Configure a valid sandbox Stripe key and webhook signing secret together')
            catalog = provision_sandbox(values)
            if catalog is not None:
                if secret is not None:
                    commerce = {'key': values[SANDBOX_KEY], 'secret': secret, 'catalog': catalog}
                    hosted_commerce(None, commerce, None)  # validate exact Worker binding before upload
                    verify_store_candidate(self.site, current['sha256'])
                print(f'[Stripe] Verified {len(catalog)} sandbox license products and one-time prices; checkout {"configured" if commerce else "disabled (webhook signing secret not configured)"}', flush=True)
            else:
                print('[Stripe] Sandbox checkout disabled (sandbox API key not configured)', flush=True)
        completion=upload_assets(token,account,self.site,current['assets'],current['sha256'], **self.options)
        if self.accepted_stage()[0]!=current: raise RuntimeError('Staging candidate changed during upload')
        if not fresh and active_deployment(token,script_path)!=previous:
            raise RuntimeError('Active staging deployment changed during upload; refusing to overwrite it')
        build_sha256=digest(canonical(current))
        meta=metadata(files,completion,email,password,settings,fresh=fresh,build_sha256=build_sha256, commerce=commerce, **self.options)
        _,parts=module_parts(files)
        body,mime=multipart([('metadata','application/json',canonical(meta))]+parts)
        domain_path=f'/accounts/{account}/workers/domains'
        domain={'hostname':HOST,'service':SCRIPT,'environment':'production','zone_id':zone,'enabled':True,'previews_enabled':False}
        candidate = None
        added_routes = []
        try:
            cloud.cf_request(token,'PUT',script_path,body,content_type=mime,timeout=300)
            print('[Staging] Worker upload accepted',flush=True)
            candidate=active_deployment(token,script_path)
            if candidate is None or len(candidate)!=1 or candidate[0]['percentage']!=100:
                raise RuntimeError('Uploaded staging Worker deployment is not active at 100 percent')
            cloud.cf_request(token,'POST',script_path+'/subdomain',{'enabled':False,'previews_enabled':False})
            if self.production:
                production_attach(token,zone,added_routes)
            elif attached:
                print('[Staging] Reusing existing staging custom domain; checking live HTTPS boundary',flush=True)
            else:
                cloud.cf_request(token,'PUT',domain_path,domain)
                print('[Staging] Custom domain attached; checking live HTTPS boundary',flush=True)
            verify_live(current['assets'],current['sha256'],build_sha256=build_sha256, **self.options)
            if commerce is not None:
                verify_live_stripe_binding(commerce['secret'], build_sha256)
            if self.production:
                verify_production_routes(token,zone)
                status,headers,_=cloud.request(PRODUCTION_ORIGIN+'/api/universe/public-registry',method='HEAD',headers={'Cache-Control':'no-cache','Accept-Encoding':'identity'},timeout=100)
                if status!=200 or headers.get('X-CinterForge-Staging-Build')!=build_sha256 or headers.get('Content-Type','').split(';')[0]!='application/zip':
                    raise RuntimeError(f'Production public Registry metadata verification failed: HTTP {status}')
                if verified is None:
                    verify_initial_production_admin(email,password,build_sha256)
            if active_deployment(token,script_path)!=candidate:
                raise RuntimeError('Active staging deployment changed during live verification')
            cloud._replace(self.published,canonical({'schema':f'cinterforge.{self.mode}.published.v1',
                'account':account,'zone':zone,'script':script,'versions':candidate,
                'stage_sha256':digest(canonical(current))}))
        except DNSActivationPending as failure:
            if self.production:
                production_detach_new(token,zone,added_routes)
                if previous is not None:
                    restore_deployment(token,script_path,verified or previous,candidate)
                raise RuntimeError(f'{failure}; production activation unverified; DNS and data retained') from None
            # No HTTP response was received. Preserve the domain and locally
            # tested candidate; the next normal Publish may verify activation.
            try:
                owned = staging_domain(token,zone,account)
            except (OSError,RuntimeError) as inspection:
                reason = network_failure(inspection) if isinstance(inspection,OSError) else str(inspection)
                raise RuntimeError(f'{failure}; staging domain ownership could not be confirmed: {reason}; no DNS changes attempted; inspect {HOST}') from None
            if owned is None:
                raise RuntimeError(f'{failure}; custom domain is absent in Cloudflare; inspect {HOST}') from None
            raise RuntimeError(f'{failure}; DNS activation pending, owned staging custom domain retained; retry ./Cinter publish staging internal after DNS resolves; live HTTPS verification not accepted') from None
        except (OSError,RuntimeError) as failure:
            detail = network_failure(failure) if isinstance(failure,OSError) else str(failure)
            if self.production:
                # Only routes created by this invocation may be removed. The
                # existing Namecheap origin/DNS and the relay stay untouched.
                try:
                    production_detach_new(token,zone,added_routes)
                except (OSError,RuntimeError) as exc:
                    raise RuntimeError(f'{detail}; production route recovery failed: {exc}; DNS and data retained') from None
                if previous is None:
                    raise RuntimeError(f'{detail}; first production deployment not accepted; confirmed new routes removed where possible; inspect route ownership if creation was unverified; Worker/data retained') from None
            # Version rollback is independent of routing and persistent data.
            # Older installations have no verified publication receipt. Capture
            # their active allocation, but never mislabel it as verified.
            rollback = verified if verified is not None else previous
            label = 'last live-verified' if verified is not None else 'previous active (not independently verified)'
            try:
                restore_deployment(token,script_path,rollback,candidate)
            except (OSError,RuntimeError) as exc:
                reason = network_failure(exc) if isinstance(exc,OSError) else str(exc)
                raise RuntimeError(f'{detail}; Worker version rollback failed: {reason}; DNS and data were not deleted; inspect {HOST} immediately') from None
            raise RuntimeError(f'{detail}; {label} Worker version allocation restored and confirmed active; DNS and data retained; live acceptance outstanding') from None
        print(f'[{self.mode.capitalize()}] Live HTTPS boundary verified: {PRODUCTION_ORIGIN if self.production else STAGING_ORIGIN}; real tester/provider acceptance outstanding',flush=True)


def lifecycle(argv):
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('setup','build','record_build','stage','test','publish'))
    parser.add_argument('builds',type=Path)
    parser.add_argument('channel',nargs='?',choices=('internal','release','dryrun'))
    parser.add_argument('--production',action='store_true')
    args=parser.parse_args(argv)
    target=StagingTarget(args.builds, production=args.production)
    if args.phase=='setup': target.compatibility.setup()
    elif args.phase=='build':
        target.invalidate()
        target.compatibility.build()
    elif args.phase=='publish':
        if args.channel is None: parser.error('Publish requires release or dryrun for production, internal or dryrun for staging')
        target.publish(args.channel)
    else: getattr(target,args.phase)()


if __name__=='__main__':
    import sys
    try: lifecycle(sys.argv[1:])
    except (OSError, RuntimeError, ValueError) as exc:
        print('[Staging] FAIL: '+str(exc),file=sys.stderr)
        raise SystemExit(1)
