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
from aiohttp import ClientSession, ClientTimeout, web
from cf.hosted.ucreg import (COOKIE, SESSION_AGE, RegistryError, body_json, digest,
                            session, success, verify_password)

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


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS federation_flows (
        state TEXT PRIMARY KEY, browser TEXT NOT NULL, provider TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        session_digest TEXT, verifier TEXT NOT NULL, expires INTEGER NOT NULL)''')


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


class Federation:
    def __init__(self, api):
        self.api = api
        self.config = {}
        # The native local account adapter has no browser callback origin;
        # never advertise a flow that its transport cannot complete.
        if not api.origin:
            return
        # Local Steam OpenID needs no application credentials. All other local
        # credentials use the existing private developer config, automatically.
        # A deployed HTTPS service reads secrets injected by the host instead.
        settings = os.environ if api.secure else developer_credentials()
        if not api.secure or settings.get('CINTER_AUTH_STEAM_ENABLED') == '1':
            self.config['steam'] = ('', '')
        for name in PROVIDERS:
            if name == 'steam' or (name == 'apple' and not api.secure):
                continue
            prefix = 'CINTER_AUTH_' + name.upper()
            client, secret = settings.get(prefix+'_CLIENT_ID'), settings.get(prefix+'_CLIENT_SECRET')
            if not client and not secret:
                continue
            if not all(isinstance(value, str) and value.strip() for value in (client, secret)):
                # A half-configured optional provider must not stop development.
                # Staging must refuse an incomplete configured provider.
                if api.secure:
                    raise RuntimeError('Incomplete provider configuration: '+name)
                logging.getLogger(__name__).warning('UCReg: incomplete developer provider configuration: %s', name)
                continue
            self.config[name] = (client, secret)

    def require_origin(self, request):
        if not self.api.origin or request.host != urlsplit(self.api.origin).netloc:
            raise RegistryError('Configured account origin required',403)

    async def providers(self, request):
        if self.api.origin:
            self.require_origin(request)
        return web.json_response({'providers': sorted(self.config)})

    def redirect_uri(self, name):
        return self.api.origin + '/api/v1/auth/callback/' + name

    async def start(self, request):
        self.api.rate(request, 'federation-start', 30, 300)
        body = await body_json(request)
        name = body.get('provider')
        if not isinstance(name,str) or name not in self.config:
            raise RegistryError('Provider is not configured', 404)
        self.require_origin(request)
        # Prevent login CSRF: only same-origin JSON POSTs; never a GET action.
        if request.headers.get('Origin') != self.api.origin:
            raise RegistryError('Same-origin authorization required', 403)
        mode = body.get('mode')
        if mode not in ('link','login'): raise RegistryError('Invalid authorization action')
        state, browser, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        confirmed = None
        if mode == 'link':
            with self.api.registry.transaction() as db:
                actor = session(db,request,mutate=True)
                confirmed = db.execute('SELECT id,password_hash,session_version FROM users WHERE id=?',(actor['id'],)).fetchone()
            if not await asyncio.to_thread(verify_password,body.get('current_password'),confirmed['password_hash']):
                raise RegistryError('Confirm current password before linking',401)
        with self.api.registry.transaction() as db:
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
        authorize, _, _, scope, _, pkce = PROVIDERS[name]
        params = dict(client_id=self.config[name][0], redirect_uri=self.redirect_uri(name),
                      response_type='code', scope=scope, state=state)
        if name == 'steam':
            params = {'openid.ns':'http://specs.openid.net/auth/2.0','openid.mode':'checkid_setup',
                      'openid.return_to':self.redirect_uri(name)+'?'+urlencode({'state':state}),
                      'openid.realm':self.api.origin+'/',
                      'openid.identity':'http://specs.openid.net/auth/2.0/identifier_select',
                      'openid.claimed_id':'http://specs.openid.net/auth/2.0/identifier_select'}
        elif name == 'apple':
            params.update(response_mode='query', nonce=verifier)
            params.pop('scope')
        if pkce:
            params.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='), code_challenge_method='S256')
        response = success(url=authorize+'?'+urlencode(params))
        if mode == 'link':
            # A session from an older/origin-less local host may still have a
            # SameSite=Strict cookie. The flow cookie would reach the provider's
            # top-level GET callback but that session cookie would not. Reissue
            # the already authenticated cookie using the canonical origin's
            # policy before leaving our site. Do not mint a new session, extend
            # its database expiry, or relax callback session/state validation.
            self.api.set_session_cookie(response, request.cookies[COOKIE])
        response.set_cookie(FLOW_COOKIE,browser,secure=self.api.secure,httponly=True,samesite='Lax',path='/api/v1/auth/',max_age=AGE)
        return response

    async def verified_subject(self, name, code, verifier):
        _, token_url, info_url, _, subject_key, pkce = PROVIDERS[name]
        client, secret = self.config[name]
        data = dict(client_id=client,client_secret=secret,grant_type='authorization_code',
                    code=code,redirect_uri=self.redirect_uri(name))
        if pkce: data['code_verifier']=verifier
        # Fixed HTTPS destinations, no redirects, bounded time, never log proof.
        try:
            async with ClientSession(timeout=ClientTimeout(total=15)) as http:
                async with http.post(token_url,data=data,allow_redirects=False) as response:
                    if response.status != 200: raise RegistryError('Provider code rejected',401)
                    tokens = await response.json()
                if name == 'apple':
                    import jwt
                    encoded = tokens.get('id_token','')
                    if not isinstance(encoded,str) or len(encoded)>16384: raise RegistryError('Invalid Apple identity',401)
                    async with http.get(info_url,allow_redirects=False) as response:
                        if response.status != 200: raise RegistryError('Apple keys unavailable',503)
                        keys = (await response.json())['keys']
                    header = jwt.get_unverified_header(encoded)
                    if header.get('alg') != 'RS256': raise RegistryError('Unexpected Apple signing algorithm',401)
                    key = next(k for k in keys if k.get('kid') == header.get('kid') and k.get('kty') == 'RSA')
                    claims = jwt.decode(encoded,jwt.PyJWK.from_dict(key).key,algorithms=['RS256'],audience=client,issuer='https://appleid.apple.com',options={'require':['exp','iat','sub','nonce']})
                    if claims['nonce'] != verifier: raise RegistryError('Apple nonce mismatch',401)
                    subject = claims['sub']
                    if not isinstance(subject,str) or not subject or len(subject)>512: raise RegistryError('Invalid Apple subject',401)
                    return subject
                token = tokens.get('access_token')
                if not isinstance(token,str) or not token or len(token)>16384:
                    raise RegistryError('Invalid provider token',401)
                async with http.get(info_url,headers={'Authorization':'Bearer '+token},allow_redirects=False) as response:
                    if response.status != 200: raise RegistryError('Provider identity rejected',401)
                    subject = (await response.json()).get(subject_key)
        except RegistryError: raise
        except Exception as exc: raise RegistryError('Provider verification unavailable',503) from exc
        if not isinstance(subject,str) or not subject or len(subject)>512:
            raise RegistryError('Provider returned no stable identity',401)
        return subject

    async def steam_subject(self, query, state):
        if any(len(query.getall(key)) != 1 for key in query):
            raise RegistryError('Duplicate Steam response field',401)
        required = {'op_endpoint','claimed_id','identity','return_to','response_nonce','assoc_handle'}
        signed = set(query.get('openid.signed','').split(','))
        endpoint = PROVIDERS['steam'][0]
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
            async with ClientSession(timeout=ClientTimeout(total=15)) as http:
                async with http.post(endpoint,data=data,allow_redirects=False) as response:
                    if response.status != 200 or 'is_valid:true' not in (await response.text()).splitlines():
                        raise RegistryError('Steam identity rejected',401)
        except RegistryError: raise
        except Exception as exc: raise RegistryError('Steam verification unavailable',503) from exc
        return match[1]

    async def callback(self, request):
        self.require_origin(request)
        name = request.match_info['provider']
        if any(len(request.query.getall(key)) != 1 for key in request.query):
            raise RegistryError('Duplicate authorization response field',401)
        state, browser = request.query.get('state',''),request.cookies.get(FLOW_COOKIE,'')
        if name not in self.config or not all(re.fullmatch(r'[A-Za-z0-9_-]{64}',v) for v in (state,browser)):
            raise RegistryError('Invalid authorization flow',401)
        with self.api.registry.transaction() as db:
            flow = db.execute('SELECT * FROM federation_flows WHERE state=? AND browser=? AND provider=? AND expires>?',
                              (digest(state),digest(browser),name,int(time.time()))).fetchone()
            if not flow: raise RegistryError('Authorization flow expired or already used',401)
            db.execute('DELETE FROM federation_flows WHERE state=?',(digest(state),))
        if name == 'steam':
            subject = await self.steam_subject(request.query,state)
        else:
            code = request.query.get('code','')
            if not code or len(code)>4096: raise RegistryError('Provider sign-in cancelled or invalid',401)
            subject = await self.verified_subject(name,code,flow['verifier'])
        token = None
        with self.api.registry.transaction() as db:
            existing = db.execute('SELECT account_id FROM linked_identities WHERE provider=? AND subject=?',(name,subject)).fetchone()
            if flow['user_id'] is not None:
                user = session(db,request)
                if user['id'] != flow['user_id'] or digest(request.cookies[COOKIE]) != flow['session_digest']:
                    raise RegistryError('Account changed during linking',409)
                account = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?',(user['id'],)).fetchone()[0]
                if existing and existing[0]!=account: raise RegistryError('Identity is already linked to another account',409)
                if not existing: db.execute('INSERT INTO linked_identities VALUES (?,?,?)',(name,subject,account))
            else:
                try: session(db,request)
                except RegistryError as exc:
                    if exc.status != 401: raise
                else: raise RegistryError('Account changed during sign-in',409)
                user = db.execute('SELECT u.id,u.session_version FROM users u JOIN ucreg_account_links l ON l.user_id=u.id WHERE l.account_id=? AND u.is_active=1', (existing[0],)).fetchone() if existing else None
                if not user: raise RegistryError('Identity is not linked. Sign in with your invited account and link it first.',403)
                token,csrf = secrets.token_hex(32),secrets.token_hex(32)
                db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',(digest(token),user['id'],user['session_version'],csrf,int(time.time())+SESSION_AGE))
        response = web.HTTPSeeOther('/?account=1')
        response.del_cookie(FLOW_COOKIE,path='/api/v1/auth/')
        if token: self.api.set_session_cookie(response,token)
        return response
