"""Verified provider sign-in/linking against the existing UCReg account ledger.

No email matching or automatic merging. Invited members link once while signed
in. Provider secrets exist only in the server process. No token retention.
"""
from __future__ import annotations
import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from cf.hosted.ucreg_core import (COOKIE, SESSION_AGE, RegistryError, digest,
                                 session, session_by_digest, verify_password, migrate)

# Fixed providers: no caller-defined token/userinfo endpoints or issuer URLs.
PROVIDERS = {
    'google': ('https://accounts.google.com/o/oauth2/v2/auth', 'https://oauth2.googleapis.com/token',
               'https://openidconnect.googleapis.com/v1/userinfo', 'openid', 'sub', True),
    'microsoft': ('https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
                  'https://login.microsoftonline.com/common/oauth2/v2.0/token',
                  'https://graph.microsoft.com/oidc/userinfo', 'openid profile', 'sub', True),
    'discord': ('https://discord.com/oauth2/authorize', 'https://discord.com/api/oauth2/token',
                'https://discord.com/api/users/@me', 'identify', 'id', True),
    'apple': ('https://appleid.apple.com/auth/authorize', 'https://appleid.apple.com/auth/token',
              'https://appleid.apple.com/auth/keys', '', 'sub', False),
    'steam': ('https://steamcommunity.com/openid/login', '', '', '', '', False),
}
FLOW_COOKIE = 'cinterforge_auth_flow'
AGE = 600
# Fixed public transport for local development, not an account endpoint.
LOCAL_ORIGIN = 'http://localhost:20380'
RELAY_ORIGIN = 'https://ucreg.io/api/v1/auth/relay/'
RELAY_PROVIDERS = frozenset(('apple', 'cloudflare'))


def native_schema(db):
    # Transient handoff state in the existing Worker account database. Not a
    # new account store; no raw session, provider token or claim is persisted.
    # The legacy SQLite migration contract remains unchanged.
    db.execute('''CREATE TABLE IF NOT EXISTS native_federation_handoffs (
        state TEXT PRIMARY KEY, claim TEXT NOT NULL UNIQUE, ticket TEXT NOT NULL UNIQUE,
        authorization_url TEXT NOT NULL, original_session TEXT NOT NULL,
        mode TEXT NOT NULL CHECK(mode IN ('link','login')),
        provider TEXT NOT NULL, status TEXT NOT NULL, expires INTEGER NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        session_version INTEGER, subject TEXT, error TEXT, error_status INTEGER)''')
    db.execute('DELETE FROM native_federation_handoffs WHERE expires<=?',(int(time.time()),))


def session_reference(request):
    value = request.cookies.get(COOKIE,'')
    return digest(value) if isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) else ''


def developer_credentials():
    """Read the existing private CinterForge provider config, never a new file.

    Local development and hosted secrets have separate trust boundaries. Do
    not import publishing tools into the account runtime or copy credentials
    into a generated site, process command line, or application bundle.
    """
    explicit = os.environ.get('CINTERFORGE_CONFIG_JSON', '').strip()
    candidates = ([Path(explicit).expanduser()] if explicit else
                  [Path.home() / 'dev/config.json', Path.home() / 'cfdev/config.json'])
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Expected config object')
            providers = data.get('providers', {})
            provider = (providers.get('ucreg_auth') if isinstance(providers, dict) else None)
            if provider is None:
                provider = data.get('ucreg_auth')
            if provider is None:
                continue
            if not isinstance(provider, dict) or not isinstance(provider.get('env', {}), dict):
                raise ValueError('Invalid ucreg_auth provider')
            if provider.get('enabled') is False:
                return {}
            return dict(provider.get('env', {}))
        except (OSError, UnicodeError, ValueError):
            # Do not leak a malformed file's contents or abort ordinary Dev.
            logging.getLogger(__name__).warning('UCReg: unable to read private developer provider configuration')
            return {}
    return {}


def provider_settings(settings):
    # Only federation configuration, never unrelated credentials in config.json.
    names = {f'CINTER_AUTH_{name.upper()}_{suffix}' for name in (*PROVIDERS, 'cloudflare')
             for suffix in ('CLIENT_ID', 'CLIENT_SECRET')}
    names.update(('CINTER_AUTH_STEAM_ENABLED', 'CINTER_AUTH_CLOUDFLARE_TEAM'))
    return {key: value for key, value in settings.items() if key in names and isinstance(value, str)}


class FederationCore:
    """One transaction/verification policy for both reference and Workers adapters.

    Network exchange and password verification run outside SQL transactions.
    Provider access tokens are not retained or used for resource authorization.
    """
    def __init__(self, transaction, origin, settings, request_http, password_check=None):
        self.transaction = transaction
        self.origin = origin
        self.secure = bool(origin and origin.startswith('https://'))
        self.relay = origin == LOCAL_ORIGIN
        self.request_http = request_http
        self.password_check = password_check or self.check_password
        self.config = {}
        self.provider_endpoints = dict(PROVIDERS)
        self.issuer = None
        if not origin:
            return
        if not self.secure or settings.get('CINTER_AUTH_STEAM_ENABLED') == '1':
            self.config['steam'] = ('', '')
        # Cloudflare Access issues an app-specific OIDC subject. Scope the
        # stored subject to its exact issuer so replacing the Access app cannot
        # turn another account into an existing CinterForge identity.
        team = settings.get('CINTER_AUTH_CLOUDFLARE_TEAM', '')
        client = settings.get('CINTER_AUTH_CLOUDFLARE_CLIENT_ID', '')
        if (self.secure or self.relay) and (team or client or settings.get('CINTER_AUTH_CLOUDFLARE_CLIENT_SECRET')):
            if not (re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', team)
                    and re.fullmatch(r'[A-Za-z0-9_-]{1,128}', client)):
                if self.secure:
                    raise RuntimeError('Invalid Cloudflare Access team or client ID')
                logging.getLogger(__name__).warning('UCReg: incomplete or invalid developer Cloudflare Access configuration')
                team = client = ''
        else:
            team = client = ''
        if team and client:
            self.issuer = f'https://{team}.cloudflareaccess.com/cdn-cgi/access/sso/oidc/{client}'
            self.provider_endpoints['cloudflare'] = (self.issuer+'/authorization', self.issuer+'/token',
                                             self.issuer+'/jwks', 'openid', 'sub', True)
        for name in self.provider_endpoints:
            if name == 'steam' or (name == 'apple' and not (self.secure or self.relay)):
                continue
            prefix = 'CINTER_AUTH_' + name.upper()
            client, secret = settings.get(prefix+'_CLIENT_ID'), settings.get(prefix+'_CLIENT_SECRET')
            if not client and not secret:
                continue
            if not all(isinstance(value, str) and value.strip() for value in (client, secret)):
                if self.secure:
                    raise RuntimeError('Incomplete provider configuration: '+name)
                logging.getLogger(__name__).warning('UCReg: incomplete developer provider configuration: %s', name)
                continue
            self.config[name] = (client, secret)

    @staticmethod
    async def check_password(password, stored):
        return verify_password(password, stored)

    def require_origin(self, request):
        if not self.origin or request.host != urlsplit(self.origin).netloc:
            raise RegistryError('Configured account origin required',403)

    def redirect_uri(self, name):
        # The authorization and token exchange must use exactly the same
        # registered URI; the local completion route itself is unchanged.
        if self.relay and name in RELAY_PROVIDERS:
            return RELAY_ORIGIN + name
        return self.origin + '/api/v1/auth/callback/' + name

    async def begin(self, request, body, *, handoff=None):
        name = body.get('provider')
        if not isinstance(name,str) or name not in self.config:
            raise RegistryError('Provider is not configured', 404)
        self.require_origin(request)
        # Prevent login CSRF: only same-origin JSON POSTs; never a GET action.
        if request.headers.get('Origin') != self.origin:
            raise RegistryError('Same-origin authorization required', 403)
        mode = body.get('mode')
        if mode not in ('link','login'): raise RegistryError('Invalid authorization action')
        state, browser, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        confirmed = None
        if mode == 'link':
            def password_proof(db):
                actor = session(db, request, mutate=True)
                row = db.execute('SELECT id,password_hash,session_version FROM users WHERE id=?',(actor['id'],)).fetchone()
                return {key: row[key] for key in ('id','password_hash','session_version')}
            confirmed = self.transaction(password_proof)
            if not await self.password_check(body.get('current_password'), confirmed['password_hash']):
                raise RegistryError('Confirm current password before linking',401)
        authorize, _, _, scope, _, pkce = self.provider_endpoints[name]
        params = dict(client_id=self.config[name][0], redirect_uri=self.redirect_uri(name),
                      response_type='code', scope=scope, state=state)
        if name == 'steam':
            params = {'openid.ns':'http://specs.openid.net/auth/2.0','openid.mode':'checkid_setup',
                      'openid.return_to':self.redirect_uri(name)+'?'+urlencode({'state':state}),
                      'openid.realm':self.origin+'/',
                      'openid.identity':'http://specs.openid.net/auth/2.0/identifier_select',
                      'openid.claimed_id':'http://specs.openid.net/auth/2.0/identifier_select'}
        elif name == 'apple':
            params.update(response_mode='form_post' if self.relay else 'query', nonce=verifier)
            params.pop('scope')
        elif name == 'cloudflare':
            params['nonce'] = verifier
        if pkce:
            params.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='), code_challenge_method='S256')
        url = authorize+'?'+urlencode(params)
        def insert_flow(db):
            user_id = session_digest = None
            if mode == 'link':
                user = session(db, request, mutate=True)
                user_id = user['id']
                if user_id != confirmed['id'] or db.execute('SELECT session_version FROM users WHERE id=?',(user_id,)).fetchone()[0] != confirmed['session_version']:
                    raise RegistryError('Account changed',409)
                session_digest = digest(request.cookies[COOKIE])
            else:
                try: session(db,request)
                except RegistryError as exc:
                    if exc.status != 401: raise
                else: raise RegistryError('Sign out before signing in with another identity', 409)
            db.execute('DELETE FROM federation_flows WHERE expires<=?', (int(time.time()),))
            db.execute('INSERT INTO federation_flows VALUES (?,?,?,?,?,?,?)',
                       (digest(state),digest(browser),name,user_id,session_digest,verifier,int(time.time())+AGE))
            if handoff is not None:
                db.execute('DELETE FROM native_federation_handoffs WHERE expires<=?',(int(time.time()),))
                if db.execute('SELECT COUNT(*) FROM native_federation_handoffs').fetchone()[0]>=64:
                    raise RegistryError('Too many pending authorizations',429)
                claim,ticket = handoff
                db.execute('''INSERT INTO native_federation_handoffs
                    (state,claim,ticket,authorization_url,original_session,mode,provider,status,expires,user_id)
                    VALUES (?,?,?,?,?,?,?,?,?,?)''', (digest(state),digest(claim),digest(ticket),url,
                    session_reference(request),mode,name,'ready',int(time.time())+AGE,user_id))
        self.transaction(insert_flow)
        return url, browser

    async def begin_native(self, request, body):
        claim,ticket = (secrets.token_urlsafe(48) for _ in range(2))
        await self.begin(request,body,handoff=(claim,ticket))
        return {'success':True,'claim':claim,'url':self.origin+'/api/v1/auth/native/launch?'+urlencode({'ticket':ticket})}

    def launch_native(self, ticket):
        if not isinstance(ticket,str) or not re.fullmatch('[A-Za-z0-9_-]{64}',ticket):
            raise RegistryError('Invalid authorization launch',401)
        proof = secrets.token_urlsafe(48)
        def launch(db):
            now = int(time.time())
            row = db.execute('''SELECT h.state,h.authorization_url FROM native_federation_handoffs h
                JOIN federation_flows f ON f.state=h.state WHERE h.ticket=? AND h.status='ready' AND h.expires>? AND f.expires>?''',
                (digest(ticket),now,now)).fetchone()
            if row is None:
                raise RegistryError('Authorization launch expired or already used',401)
            # Browser proof is freshly generated at launch. Only its digest
            # is stored; a spent launch ticket is not a callback credential.
            db.execute('UPDATE federation_flows SET browser=? WHERE state=?',(digest(proof),row['state']))
            db.execute("UPDATE native_federation_handoffs SET status='launched',authorization_url='' WHERE state=?",(row['state'],))
            return row['authorization_url']
        return self.transaction(launch),proof

    def claim_native(self, request, claim):
        if not isinstance(claim,str) or not re.fullmatch('[A-Za-z0-9_-]{64}',claim):
            raise RegistryError('Invalid authorization claim',401)
        def collect(db):
            row = db.execute('SELECT * FROM native_federation_handoffs WHERE claim=? AND expires>?',(digest(claim),int(time.time()))).fetchone()
            if row is None or row['original_session']!=session_reference(request):
                raise RegistryError('Authorization expired or account changed',401)
            if row['status'] in ('ready','launched','verifying'):
                return 'pending',None,None
            if row['status']=='failed':
                db.execute('DELETE FROM native_federation_handoffs WHERE state=?',(row['state'],))
                return 'failed',row['error'],row['error_status']
            if row['status']!='complete':
                raise RegistryError('Invalid authorization result',409)
            # The verified identity must still be linked, and the account must
            # not have been revoked, recovered or otherwise changed since return.
            user = db.execute('''SELECT u.id,u.session_version FROM users u
                JOIN ucreg_account_links l ON l.user_id=u.id
                JOIN linked_identities i ON i.account_id=l.account_id
                WHERE u.id=? AND u.is_active=1 AND u.session_version=? AND i.provider=? AND i.subject=?''',
                (row['user_id'],row['session_version'],row['provider'],row['subject'])).fetchone()
            if user is None:
                raise RegistryError('Account access changed; sign in again',401)
            token = None
            if row['mode']=='link':
                if session(db,request)['id']!=user['id']:
                    raise RegistryError('Account changed during linking',409)
            else:
                try: session(db,request)
                except RegistryError as exc:
                    if exc.status!=401: raise
                else: raise RegistryError('Account changed during sign-in',409)
                token,csrf = secrets.token_hex(32),secrets.token_hex(32)
                db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',(digest(token),user['id'],user['session_version'],csrf,int(time.time())+SESSION_AGE))
            db.execute('DELETE FROM native_federation_handoffs WHERE state=?',(row['state'],))
            return 'complete',token,None
        status,value,error_status = self.transaction(collect)
        if status=='failed':
            raise RegistryError(value,error_status)
        return status,value

    async def verified_subject(self, name, code, verifier):
        _, token_url, info_url, _, subject_key, pkce = self.provider_endpoints[name]
        client, secret = self.config[name]
        data = dict(client_id=client,client_secret=secret,grant_type='authorization_code',
                    code=code,redirect_uri=self.redirect_uri(name))
        if pkce: data['code_verifier']=verifier
        # Fixed HTTPS destinations, no redirects, bounded response, no proof logs.
        try:
            status, body = await self.request_http('POST', token_url, data=data)
            if status != 200: raise RegistryError('Provider code rejected',401)
            tokens = json.loads(body)
            if name in ('apple','cloudflare'):
                import jwt
                encoded = tokens.get('id_token','')
                if not isinstance(encoded,str) or not encoded or len(encoded)>16384:
                    raise RegistryError('Invalid provider identity',401)
                status, body = await self.request_http('GET', info_url)
                if status != 200: raise RegistryError('Provider keys unavailable',503)
                keys = json.loads(body)['keys']
                issuer = 'https://appleid.apple.com' if name == 'apple' else self.issuer
                try:
                    header = jwt.get_unverified_header(encoded)
                    if header.get('alg') != 'RS256': raise RegistryError('Unexpected signing algorithm',401)
                    key = next(k for k in keys if k.get('kid') == header.get('kid') and k.get('kty') == 'RSA')
                    claims = jwt.decode(encoded,jwt.PyJWK.from_dict(key).key,algorithms=['RS256'],audience=client,issuer=issuer,options={'require':['exp','iat','sub','nonce']})
                except (jwt.PyJWTError, StopIteration):
                    raise RegistryError('Invalid provider identity',401) from None
                if claims['nonce'] != verifier: raise RegistryError('Provider nonce mismatch',401)
                subject = claims['sub']
                if not isinstance(subject,str) or not subject or len(subject)>512:
                    raise RegistryError('Invalid provider subject',401)
                if name == 'cloudflare':
                    subject = hashlib.sha256((issuer+'\0'+subject).encode()).hexdigest()
                return subject
            token = tokens.get('access_token')
            if not isinstance(token,str) or not token or len(token)>16384 or any(ord(c)<33 or ord(c)>126 for c in token):
                raise RegistryError('Invalid provider token',401)
            status, body = await self.request_http('GET', info_url, headers={'Authorization':'Bearer '+token})
            if status != 200: raise RegistryError('Provider identity rejected',401)
            subject = json.loads(body).get(subject_key)
        except RegistryError: raise
        except Exception: raise RegistryError('Provider verification unavailable',503) from None
        if not isinstance(subject,str) or not subject or len(subject)>512:
            raise RegistryError('Provider returned no stable identity',401)
        return subject

    async def steam_subject(self, query, state):
        required = {'op_endpoint','claimed_id','identity','return_to','response_nonce','assoc_handle'}
        signed = set(query.get('openid.signed','').split(','))
        endpoint = self.provider_endpoints['steam'][0]
        claimed = query.get('openid.claimed_id','')
        match = re.fullmatch(r'https?://steamcommunity\.com/openid/id/([0-9]{17})',claimed)
        if (query.get('openid.ns')!='http://specs.openid.net/auth/2.0' or query.get('openid.mode')!='id_res'
                or query.get('openid.op_endpoint')!=endpoint or not match or query.get('openid.identity')!=claimed
                or not required <= signed or not query.get('openid.sig')
                or query.get('openid.return_to')!=self.redirect_uri('steam')+'?'+urlencode({'state':state})):
            raise RegistryError('Invalid Steam authorization assertion',401)
        try:
            nonce = datetime.strptime(query.get('openid.response_nonce','')[:20],'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
            if abs(time.time()-nonce.timestamp())>AGE: raise ValueError('nonce expired')
        except ValueError as exc: raise RegistryError('Invalid Steam response nonce',401) from exc
        data = {k:v for k,v in query.items() if k.startswith('openid.')}
        data['openid.mode']='check_authentication'
        try:
            status, body = await self.request_http('POST', endpoint, data=data)
            if status != 200 or 'is_valid:true' not in body.decode('utf-8').splitlines():
                raise RegistryError('Steam identity rejected',401)
        except RegistryError: raise
        except Exception: raise RegistryError('Steam verification unavailable',503) from None
        return match[1]

    async def complete(self, request, name, pairs, *, native=False):
        self.require_origin(request)
        query = dict(pairs)
        if len(query) != len(pairs):
            raise RegistryError('Duplicate authorization response field',401)
        state, browser = query.get('state',''),request.cookies.get(FLOW_COOKIE,'')
        if name not in self.config or not all(re.fullmatch(r'[A-Za-z0-9_-]{64}',v) for v in (state,browser)):
            raise RegistryError('Invalid authorization flow',401)
        state_digest = digest(state)
        def consume_flow(db):
            flow = db.execute('SELECT * FROM federation_flows WHERE state=? AND browser=? AND provider=? AND expires>?',
                              (state_digest,digest(browser),name,int(time.time()))).fetchone()
            if not flow: raise RegistryError('Authorization flow expired or already used',401)
            handoff = None
            if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='native_federation_handoffs'").fetchone():
                handoff = db.execute('SELECT * FROM native_federation_handoffs WHERE state=?',(state_digest,)).fetchone()
            if native:
                if not handoff or handoff['status']!='launched' or handoff['expires']<=int(time.time()):
                    raise RegistryError('Native authorization expired or already used',401)
                db.execute("UPDATE native_federation_handoffs SET status='verifying' WHERE state=?",(state_digest,))
            elif handoff:
                raise RegistryError('Native authorization requires its original browser return',401)
            db.execute('DELETE FROM federation_flows WHERE state=?',(state_digest,))
            return {key: flow[key] for key in ('user_id','session_digest','verifier')}
        flow = self.transaction(consume_flow)
        try:
            if name == 'steam':
                subject = await self.steam_subject(query,state)
            else:
                code = query.get('code','')
                if not code or len(code)>4096: raise RegistryError('Provider sign-in cancelled or invalid',401)
                subject = await self.verified_subject(name,code,flow['verifier'])
            def finish(db):
                token = None
                if native:
                    handoff = db.execute("SELECT * FROM native_federation_handoffs WHERE state=? AND status='verifying' AND expires>?",(state_digest,int(time.time()))).fetchone()
                    if not handoff: raise RegistryError('Native authorization expired',401)
                existing = db.execute('SELECT account_id FROM linked_identities WHERE provider=? AND subject=?',(name,subject)).fetchone()
                if flow['user_id'] is not None:
                    user = session_by_digest(db,flow['session_digest']) if native else session(db,request)
                    if user['id'] != flow['user_id'] or (not native and digest(request.cookies[COOKIE]) != flow['session_digest']):
                        raise RegistryError('Account changed during linking',409)
                    account = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?',(user['id'],)).fetchone()[0]
                    if existing and existing[0]!=account: raise RegistryError('Identity is already linked to another account',409)
                    if not existing: db.execute('INSERT INTO linked_identities VALUES (?,?,?)',(name,subject,account))
                    user = db.execute('SELECT id,session_version FROM users WHERE id=?',(user['id'],)).fetchone()
                else:
                    try:
                        if native: session_by_digest(db,handoff['original_session'])
                        else: session(db,request)
                    except RegistryError as exc:
                        if exc.status != 401: raise
                    else: raise RegistryError('Account changed during sign-in',409)
                    user = db.execute('SELECT u.id,u.session_version FROM users u JOIN ucreg_account_links l ON l.user_id=u.id WHERE l.account_id=? AND u.is_active=1', (existing[0],)).fetchone() if existing else None
                    if not user: raise RegistryError('Identity is not linked. Sign in with your invited account and link it first.',403)
                    if not native:
                        token,csrf = secrets.token_hex(32),secrets.token_hex(32)
                        db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',(digest(token),user['id'],user['session_version'],csrf,int(time.time())+SESSION_AGE))
                if native:
                    # No session token is minted for the external browser. The
                    # device must redeem its separate claim against this proof.
                    db.execute("UPDATE native_federation_handoffs SET status='complete',user_id=?,session_version=?,subject=? WHERE state=?",
                               (user['id'],user['session_version'],subject,state_digest))
                return token
            return self.transaction(finish)
        except Exception as exc:
            if native:
                message,status = (str(exc),exc.status) if isinstance(exc,RegistryError) else ('Authorization could not be completed',503)
                self.transaction(lambda db: db.execute("UPDATE native_federation_handoffs SET status='failed',error=?,error_status=? WHERE state=? AND status='verifying'",
                                                       (message,status,state_digest)))
            raise


class Federation(FederationCore):
    """Existing aiohttp reference adapter, not a second running account service."""
    def __init__(self, api):
        self.api = api
        settings = os.environ if api.secure else developer_credentials() if api.origin else {}
        super().__init__(api.registry.apply, api.origin, settings, self.native_http, self.native_password)

    @staticmethod
    async def native_password(password, stored):
        return await asyncio.to_thread(verify_password, password, stored)

    @staticmethod
    async def native_http(method, url, *, data=None, headers=None):
        from aiohttp import ClientSession, ClientTimeout
        async with ClientSession(timeout=ClientTimeout(total=15)) as http:
            async with http.request(method, url, data=data, headers=headers, allow_redirects=False) as response:
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body.extend(chunk)
                    if len(body) > 1024*1024:
                        raise RegistryError('Provider response too large',503)
                return response.status, bytes(body)

    async def providers(self, request):
        from aiohttp import web
        if self.origin:
            self.require_origin(request)
        return web.json_response({'providers': sorted(self.config)})

    async def start(self, request):
        from cf.hosted.ucreg import body_json, success
        self.api.rate(request, 'federation-start', 30, 300)
        body = await body_json(request)
        url, browser = await self.begin(request, body)
        response = success(url=url)
        if body['mode'] == 'link':
            self.api.set_session_cookie(response, request.cookies[COOKIE])
        response.set_cookie(FLOW_COOKIE,browser,secure=self.secure,httponly=True,samesite='Lax',path='/api/v1/auth/',max_age=AGE)
        return response

    async def callback(self, request):
        from aiohttp import web
        token = await self.complete(request, request.match_info['provider'], list(request.query.items()))
        response = web.HTTPSeeOther('/?account=1')
        response.del_cookie(FLOW_COOKIE,path='/api/v1/auth/')
        if token: self.api.set_session_cookie(response,token)
        return response
