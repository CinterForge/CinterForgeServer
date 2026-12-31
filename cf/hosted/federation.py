"""Verified provider sign-in/linking against the existing UCReg account ledger.

No email matching or automatic merging. First verified sign-in provisions a
member; returning sign-in and signed-in linking preserve account ownership.
Provider secrets exist only in the server process. Explicit Discord Comms grants are account-owned; ordinary identity-only flows do not retain tokens.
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
from typing import NamedTuple
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs
from cf.hosted.ucreg_core import (COOKIE, SESSION_AGE, RegistryError, digest,
                                 session, session_by_digest, verify_password, migrate,
                                 federation_confirmation_recent, issue_session, provision_verified_user,
                                 password_signin_available, staging_mode, redeem_enrollment_invitation, production_mode, grant_invited_production_access)

# Fixed providers: no caller-defined token/userinfo endpoints or issuer URLs.
PROVIDERS = {
    'google': ('https://accounts.google.com/o/oauth2/v2/auth', 'https://oauth2.googleapis.com/token',
               'https://openidconnect.googleapis.com/v1/userinfo', 'openid profile email', 'sub', True),
    'microsoft': ('https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
                  'https://login.microsoftonline.com/common/oauth2/v2.0/token',
                  'https://graph.microsoft.com/oidc/userinfo', 'openid profile email https://graph.microsoft.com/User.Read', 'sub', True),
    'discord': ('https://discord.com/oauth2/authorize', 'https://discord.com/api/oauth2/token',
                'https://discord.com/api/users/@me', 'identify', 'id', True),
    'apple': ('https://appleid.apple.com/auth/authorize', 'https://appleid.apple.com/auth/token',
              'https://appleid.apple.com/auth/keys', '', 'sub', False),
    'steam': ('https://steamcommunity.com/openid/login', '', '', '', '', False),
    'cloudflare': ('https://dash.cloudflare.com/oauth2/auth', 'https://dash.cloudflare.com/oauth2/token',
                   'https://api.cloudflare.com/client/v4/user', 'user-details.read account-settings.read', 'id', True),
}
FLOW_COOKIE = 'cinterforge_auth_flow'
AGE = 600
# Fixed public transport for local development, not an account endpoint.
LOCAL_ORIGIN = 'http://localhost:20380'
RELAY_ORIGIN = 'https://ucreg.io/api/v1/auth/relay/'
RELAY_PROVIDERS = frozenset(('apple', 'cloudflare'))
XBOX_OAUTH = 'https://login.microsoftonline.com/consumers/oauth2/v2.0/'
XBOX_SCOPE = 'XboxLive.signin'
DISCORD_COMMS_SCOPE = 'identify openid sdk.social_layer'


class VerifiedIdentity(NamedTuple):
    subject: str
    name: str = ''
    email: str = ''


def profile_text(value):
    # Provider display text is untrusted presentation data, never an identity
    # key or authorization claim. Limit length and discard control characters.
    if not isinstance(value, str):
        return ''
    return ''.join(c for c in value if c.isprintable()).strip()[:254]


def profile_identity(provider, subject, claims):
    if provider == 'discord':
        name = profile_text(claims.get('username'))
        discriminator = claims.get('discriminator')
        if name and isinstance(discriminator, str) and re.fullmatch(r'[0-9]{4}', discriminator) and discriminator != '0000':
            name += '#' + discriminator
    else:
        # Prefer a provider's actual display name, not its sign-in username.
        # A username can be an email address and is not a game/persona name.
        name = profile_text(claims.get('name')) or profile_text(' '.join(filter(None, (profile_text(claims.get('given_name')), profile_text(claims.get('family_name'))))))
        if not name and provider != 'microsoft':
            name = profile_text(claims.get('preferred_username'))
    email = profile_text(claims.get('email'))
    if provider == 'microsoft' and '@' in name and name.casefold() in (email.casefold(), profile_text(claims.get('preferred_username')).casefold()):
        name = ''
    return VerifiedIdentity(subject, name, email)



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
    if 'resource' not in {row[1] for row in db.execute('PRAGMA table_info(native_federation_handoffs)')}:
        db.execute("ALTER TABLE native_federation_handoffs ADD COLUMN resource TEXT NOT NULL DEFAULT ''")
    if 'client' not in {row[1] for row in db.execute('PRAGMA table_info(native_federation_handoffs)')}:
        db.execute("ALTER TABLE native_federation_handoffs ADD COLUMN client TEXT NOT NULL DEFAULT 'companion'")
    db.execute('DELETE FROM native_federation_handoffs WHERE expires<=?',(int(time.time()),))


def session_reference(request):
    value = request.cookies.get(COOKIE,'')
    return digest(value) if isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) else ''


def shared_discord_client(account_paths):
    """Read the same public application ID as Companion, not its bot credentials.

    The existing discord_dev enabled flag controls automatic environment export;
    Companion deliberately reads its public ID even when export is disabled.
    Local federation is another explicit consumer of that same public client.
    """
    explicit = os.environ.get('CINTERFORGE_CFDEV_CONFIG', '').strip()
    home = Path.home()
    workspace = Path(__file__).resolve().parents[3]
    paths = [Path(explicit).expanduser()] if explicit else [
        workspace / 'cfdev.json', home / 'cfdev/cfdev.json',
        home / 'cfdev/config.json', home / 'cfdev.json', home / 'dev/config.json',
        workspace / 'CinterForgeCompanion/cfdev.json', *account_paths]
    for path in dict.fromkeys(paths):
        if not path.is_file():
            continue
        try:
            config = json.loads(path.read_text(encoding='utf-8'))
            providers = config.get('providers', {})
            provider = config.get('discord_dev')
            if provider is None and isinstance(providers, dict):
                provider = providers.get('discord_dev')
            if provider is None:
                continue
            value = provider['env']['CINTERFORGE_DISCORD_DEV_CLIENT_ID']
            client = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ''
            if not re.fullmatch(r'[1-9][0-9]{0,19}', client) or int(client) >= 2**64:
                raise ValueError('Invalid Discord application ID')
            return {'CINTER_AUTH_DISCORD_CLIENT_ID': client}
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError):
            logging.getLogger(__name__).warning('UCReg: unable to read shared Discord application ID from developer configuration')
            return {}
    return {}


APPLE_TEAM = 'CINTER_AUTH_APPLE_TEAM_ID'
APPLE_KEY_ID = 'CINTER_AUTH_APPLE_KEY_ID'
APPLE_KEY = 'CINTER_AUTH_APPLE_PRIVATE_KEY'
APPLE_KEY_PATH = 'CINTER_AUTH_APPLE_KEY_PATH'
APPLE_ISSUER = 'https://appleid.apple.com'
# Full Companion app only, not the App Clip or a caller-selected audience.
APPLE_COMPANION_AUDIENCE = 'com.cinterforge.ar'


class ProviderConfigurationError(ValueError):
    """Fixed diagnostic text only; never include credential values."""


class AppleSigner:
    """Use the registered P-256 key only in the account authority."""
    def __init__(self, client, team, key_id, pem):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        for field, value, pattern in (
            ('CINTER_AUTH_APPLE_CLIENT_ID', client, r'[A-Za-z0-9][A-Za-z0-9.-]{0,254}'),
            (APPLE_TEAM, team, r'[A-Z0-9]{10}'),
            (APPLE_KEY_ID, key_id, r'[A-Z0-9]{10}'),
        ):
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                raise ProviderConfigurationError(field + ': missing or invalid identifier')
        if not isinstance(pem, str) or not 1 <= len(pem) <= 16384:
            raise ProviderConfigurationError(APPLE_KEY + ': missing or invalid PEM (or check ' + APPLE_KEY_PATH + ')')
        try:
            private_key = serialization.load_pem_private_key(pem.encode('ascii'), password=None)
        except Exception:
            # Cryptography exceptions may include sensitive backend details.
            raise ProviderConfigurationError(APPLE_KEY + ': expected an unencrypted PEM private key') from None
        if not isinstance(private_key, ec.EllipticCurvePrivateKey) or not isinstance(private_key.curve, ec.SECP256R1):
            raise ProviderConfigurationError(APPLE_KEY + ': Apple signing requires a P-256 private key')
        self.client, self.team, self.key_id, self.key = client, team, key_id, private_key

    def client_secret(self):
        import jwt
        now = int(time.time())
        # Short-lived, freshly signed on the actual code exchange. No stored
        # JWT, manual refresh, key disclosure, or change to identity verification.
        return jwt.encode({'iss': self.team, 'sub': self.client, 'aud': APPLE_ISSUER,
                           'iat': now, 'exp': now + 300}, self.key,
                          algorithm='ES256', headers={'kid': self.key_id})


def developer_credentials(*, required=False):
    """Read the existing private CinterForge provider config, never a new file.

    Local development and hosted secrets have separate trust boundaries. Do
    not import publishing tools into the account runtime or copy credentials
    into a generated site, process command line, or application bundle.
    """
    explicit = os.environ.get('CINTERFORGE_CONFIG_JSON', '').strip()
    candidates = ([Path(explicit).expanduser()] if explicit else
                  [Path.home() / 'dev/config.json', Path.home() / 'cfdev/config.json'])
    steam_fallback = os.environ.get('STEAM_API_KEY', '').strip()
    settings = {}
    found_provider = False
    found_file = False
    for path in candidates:
        source = 'CINTERFORGE_CONFIG_JSON' if explicit else ('~/dev/config.json' if path == candidates[0] else '~/cfdev/config.json')
        if not path.is_file():
            continue
        found_file = True
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Expected config object')
            providers = data.get('providers', {})
            provider = (providers.get('ucreg_auth') if isinstance(providers, dict) else None)
            if provider is None:
                provider = data.get('ucreg_auth')
            steam = providers.get('steam', {}) if isinstance(providers, dict) else {}
            steam_env = steam.get('env', {}) if isinstance(steam, dict) and steam.get('enabled') is not False else {}
            steam_key = steam_env.get('STEAM_API_KEY') if isinstance(steam_env, dict) else None
            if isinstance(steam_key, str) and steam_key.strip():
                steam_fallback = steam_key.strip()
            if provider is None:
                continue
            if not isinstance(provider, dict) or not isinstance(provider.get('env', {}), dict):
                raise ValueError('Invalid ucreg_auth provider')
            if provider.get('enabled') is False:
                if required:
                    raise RuntimeError(source + ': providers.ucreg_auth.enabled is false')
                return {}
            if required and 'env' not in provider:
                raise RuntimeError(source + ': missing providers.ucreg_auth.env')
            found_provider = True
            settings = dict(provider.get('env', {}))
            # Only the local owner resolves a private filesystem path. The
            # portable Worker receives the PEM through its existing secret binding.
            if APPLE_KEY_PATH in settings:
                key_path = settings.pop(APPLE_KEY_PATH)
                try:
                    if APPLE_KEY in settings or not isinstance(key_path, str) or not key_path.strip():
                        raise ValueError('Ambiguous Apple private key')
                    key_file = Path(key_path).expanduser()
                    if not key_file.is_absolute():
                        key_file = path.parent / key_file
                    with key_file.open('rb') as stream:
                        pem = stream.read(16385)
                    if not 1 <= len(pem) <= 16384:
                        raise ValueError('Invalid Apple private key size')
                    settings[APPLE_KEY] = pem.decode('ascii')
                except (OSError, ValueError, UnicodeError):
                    if required:
                        raise RuntimeError(source + ': providers.ucreg_auth.env.' + APPLE_KEY_PATH +
                                           ': cannot read valid PEM; specify exactly one private key source') from None
                    # Disable only the misconfigured provider; never fall back
                    # to a static JWT when an explicit key path failed.
                    settings[APPLE_KEY] = ''
                    logging.getLogger(__name__).warning('UCReg: unable to read configured Apple private key')
            break
        except (OSError, UnicodeError, ValueError):
            if required:
                raise RuntimeError(source + ': cannot read valid JSON configuration with a providers.ucreg_auth.env object') from None
            # Do not leak a malformed file's contents or abort ordinary Dev.
            logging.getLogger(__name__).warning('UCReg: unable to read private developer provider configuration')
            return {}
    if required and not found_provider:
        if not found_file:
            raise RuntimeError('Developer configuration not found: ' + ('CINTERFORGE_CONFIG_JSON' if explicit else '~/dev/config.json or ~/cfdev/config.json'))
        raise RuntimeError('Developer configuration is missing providers.ucreg_auth')
    if not any(key in settings for key in ('CINTER_AUTH_DISCORD_CLIENT_ID', 'CINTER_AUTH_DISCORD_CLIENT_SECRET')):
        settings.update(shared_discord_client(candidates))
    if not settings.get('STEAM_API_KEY') and steam_fallback:
        settings['STEAM_API_KEY'] = steam_fallback
    return settings


def provider_settings(settings, *, strict=False):
    # Only federation configuration, never unrelated credentials in config.json.
    names = {f'CINTER_AUTH_{name.upper()}_{suffix}' for name in PROVIDERS if name != 'cloudflare'
             for suffix in ('CLIENT_ID', 'CLIENT_SECRET')}
    names.update(('CINTER_AUTH_STEAM_ENABLED', 'CINTER_AUTH_CLOUDFLARE_CLIENT_ID', 'STEAM_API_KEY',
                  APPLE_TEAM, APPLE_KEY_ID, APPLE_KEY))
    if strict:
        invalid = sorted(key for key in names if key in settings and not isinstance(settings[key], str))
        if invalid:
            raise RuntimeError('providers.ucreg_auth.env: expected text for ' + ', '.join(invalid))
    return {key: value for key, value in settings.items() if key in names and isinstance(value, str)}


class FederationCore:
    """One transaction/verification policy for both reference and Workers adapters.

    Network exchange and password verification run outside SQL transactions.
    Only an explicitly authorized Discord Comms resource grant is retained.
    Its refresh credential stays in the existing private account ledger.
    """
    def __init__(self, transaction, origin, settings, request_http, password_check=None):
        self.transaction = transaction
        self.origin = origin
        self.secure = bool(origin and origin.startswith('https://'))
        self.relay = origin == LOCAL_ORIGIN
        self.request_http = request_http
        self.password_check = password_check or self.check_password
        self.discord_refresh_lock = asyncio.Lock()
        self.config = {}
        self.apple_signer = None
        self.provider_endpoints = dict(PROVIDERS)
        steam_key = settings.get('STEAM_API_KEY', '')
        self.steam_key = steam_key if isinstance(steam_key, str) and re.fullmatch(r'[0-9a-fA-F]{32}', steam_key) else ''
        if not origin:
            return
        if not self.secure or settings.get('CINTER_AUTH_STEAM_ENABLED') == '1':
            self.config['steam'] = ('', '')
        for name in self.provider_endpoints:
            if name == 'steam' or (name in RELAY_PROVIDERS and not (self.secure or self.relay)):
                continue
            prefix = 'CINTER_AUTH_' + name.upper()
            client, secret = settings.get(prefix+'_CLIENT_ID'), settings.get(prefix+'_CLIENT_SECRET')
            if name == 'apple' and any(field in settings for field in (APPLE_TEAM, APPLE_KEY_ID, APPLE_KEY, APPLE_KEY_PATH)):
                try:
                    if secret:
                        raise ProviderConfigurationError(prefix+'_CLIENT_SECRET: remove the static secret when using Apple key signing')
                    self.apple_signer = AppleSigner(client, settings.get(APPLE_TEAM),
                                                     settings.get(APPLE_KEY_ID), settings.get(APPLE_KEY))
                except ProviderConfigurationError as exc:
                    if self.secure:
                        raise RuntimeError('Invalid Apple signing configuration: '+str(exc)) from None
                    logging.getLogger(__name__).warning('UCReg: invalid developer Apple signing configuration')
                    continue
                except Exception:
                    if self.secure:
                        raise RuntimeError('Apple signing runtime initialization failed') from None
                    logging.getLogger(__name__).warning('UCReg: Apple signing runtime initialization failed')
                    continue
                self.config[name] = (client, '')
                continue
            if name == 'cloudflare':
                # The registered self-managed client is public (none + S256),
                # not an Access SaaS OIDC client or an operator API token.
                if not client:
                    continue
                if not isinstance(client, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', client):
                    if self.secure:
                        raise RuntimeError('Invalid Cloudflare OAuth client ID: CINTER_AUTH_CLOUDFLARE_CLIENT_ID must contain 32 hexadecimal characters')
                    logging.getLogger(__name__).warning('UCReg: invalid developer Cloudflare OAuth client ID')
                    continue
                self.config[name] = (client, '')
                continue
            if not client and not secret:
                continue
            if name == 'discord' and not secret and isinstance(client, str) and re.fullmatch(r'[1-9][0-9]{0,19}', client) and int(client) < 2**64:
                # Companion's public client uses S256; the initial code
                # exchange supports PKCE without a client secret.
                self.config[name] = (client, '')
                continue
            if not all(isinstance(value, str) and value.strip() for value in (client, secret)):
                if self.secure:
                    missing = [prefix+'_'+suffix for suffix,value in (('CLIENT_ID',client),('CLIENT_SECRET',secret))
                                   if not isinstance(value,str) or not value.strip()]
                    raise RuntimeError('Incomplete provider configuration: '+name+'; missing or invalid '+', '.join(missing))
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

    def provider_status(self, request):
        def check(db):
            try:
                user = session(db, request, allow_pending=True)
            except RegistryError as exc:
                if exc.status != 401:
                    raise
                return True
            return not federation_confirmation_recent(user['federation_confirmed_at'])
        result = {'providers': sorted(self.config), 'link_confirmation_required': self.transaction(check)}
        if self.transaction(staging_mode):
            result['staging'] = True
        return result

    async def begin(self, request, body, *, handoff=None, native_client="companion"):
        name = body.get('provider')
        if not isinstance(name,str) or name not in self.config:
            raise RegistryError('Provider is not configured', 404)
        self.require_origin(request)
        # Prevent login CSRF: only same-origin JSON POSTs; never a GET action.
        if request.headers.get('Origin') != self.origin:
            raise RegistryError('Same-origin authorization required', 403)
        mode = body.get('mode')
        if mode not in ('link','login'): raise RegistryError('Invalid authorization action')
        resource = body.get('resource', '')
        if resource and (mode != 'link' or (resource, name) not in (('minecraft','microsoft'),('discord_comms','discord'))):
            raise RegistryError('Invalid resource authorization action')
        invitation = body.get('invitation', '')
        if invitation and (mode!='login' or not isinstance(invitation,str) or not re.fullmatch('[0-9a-f]{64}', invitation)):
            raise RegistryError('Invalid staging invitation', 400)
        state, browser, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        confirmed = None
        if mode == 'link':
            def password_proof(db):
                actor = session(db, request, mutate=True)
                row = db.execute('SELECT id,email,password_hash,session_version FROM users WHERE id=?',(actor['id'],)).fetchone()
                return {**{key: row[key] for key in ('id','email','password_hash','session_version')},
                        'recent': federation_confirmation_recent(actor['federation_confirmed_at'])}
            confirmed = self.transaction(password_proof)
            supplied = body.get('current_password')
            if not confirmed['recent'] and not password_signin_available(confirmed['email'], confirmed['password_hash']):
                raise RegistryError('Sign out and sign in again with a connected service before connecting another service.',428)
            if supplied is not None and supplied != '':
                if not await self.password_check(supplied, confirmed['password_hash']):
                    raise RegistryError('Incorrect CinterForge password',401)
                confirmed['password_verified'] = True
            elif not confirmed['recent']:
                raise RegistryError('Confirm your CinterForge password to connect services',428)
        authorize, _, _, scope, _, pkce = self.provider_endpoints[name]
        params = dict(client_id=self.config[name][0], redirect_uri=self.redirect_uri(name),
                      response_type='code', scope=scope, state=state)
        if resource == 'minecraft':
            # Xbox consent is separate from Graph/OIDC. Never use this token as
            # a Microsoft sign-in proof; attach only game display metadata to
            # the authenticated CinterForge account that initiated consent.
            authorize = XBOX_OAUTH + 'authorize'
            params['scope'] = XBOX_SCOPE
        if resource == 'discord_comms':
            params['scope'] = DISCORD_COMMS_SCOPE
        if name == 'steam':
            params = {'openid.ns':'http://specs.openid.net/auth/2.0','openid.mode':'checkid_setup',
                      'openid.return_to':self.redirect_uri(name)+'?'+urlencode({'state':state}),
                      'openid.realm':self.origin+'/',
                      'openid.identity':'http://specs.openid.net/auth/2.0/identifier_select',
                      'openid.claimed_id':'http://specs.openid.net/auth/2.0/identifier_select'}
        elif name == 'apple':
            params.update(response_mode='form_post' if self.relay else 'query', nonce=verifier)
            if self.relay:
                params['scope'] = 'email'
            else:
                params.pop('scope')
        if mode == 'link' and name in ('google', 'microsoft'):
            params['prompt'] = 'select_account'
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
                if not federation_confirmation_recent(user['federation_confirmed_at']):
                    if not confirmed.get('password_verified'):
                        raise RegistryError('Confirm your CinterForge password to connect services',428)
                    db.execute('UPDATE sessions SET federation_confirmed_at=? WHERE digest=?',
                               (int(time.time()), session_digest))
            else:
                try: session(db,request,allow_pending=True)
                except RegistryError as exc:
                    if exc.status != 401: raise
                else: raise RegistryError('Sign out before signing in with another identity', 409)
            db.execute('DELETE FROM federation_flows WHERE expires<=?', (int(time.time()),))
            db.execute('INSERT INTO federation_flows(state,browser,provider,user_id,session_digest,verifier,expires,resource) VALUES (?,?,?,?,?,?,?,?)',
                       (digest(state),digest(browser),name,user_id,session_digest,verifier,int(time.time())+AGE,resource))
            if staging_mode(db):
                if invitation:
                    # The invitation is bound to this flow and redeemed only
                    # after the provider subject is verified. No email matching.
                    invite_digest = digest(invitation)
                    if not db.execute('SELECT 1 FROM staging_invitations WHERE code_digest=? AND expires>?', (invite_digest,int(time.time()))).fetchone():
                        raise RegistryError('Invalid or expired staging invitation',403)
                    db.execute('UPDATE federation_flows SET staging_invite=? WHERE state=?',(invite_digest,digest(state)))
            elif invitation:
                raise RegistryError('Staging invitations are unavailable',400)
            if handoff is not None:
                db.execute('DELETE FROM native_federation_handoffs WHERE expires<=?',(int(time.time()),))
                if db.execute('SELECT COUNT(*) FROM native_federation_handoffs').fetchone()[0]>=64:
                    raise RegistryError('Too many pending authorizations',429)
                claim,ticket = handoff
                db.execute('''INSERT INTO native_federation_handoffs
                    (state,claim,ticket,authorization_url,original_session,mode,provider,status,expires,user_id,resource,client)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''', (digest(state),digest(claim),digest(ticket),url,
                    session_reference(request),mode,name,'ready',int(time.time())+AGE,user_id,resource,native_client))
        self.transaction(insert_flow)
        return url, browser

    async def begin_native(self, request, body):
        claim,ticket = (secrets.token_urlsafe(48) for _ in range(2))
        client = body.get("client", "companion")
        if client not in ("desktop", "companion"): raise RegistryError("Invalid native client")
        await self.begin(request,body,handoff=(claim,ticket),native_client=client)
        return {'success':True,'claim':claim,'url':self.origin+'/api/v1/auth/native/launch?'+urlencode({'ticket':ticket})}

    async def begin_apple_device(self, request, body):
        """Issue a one-use nonce for native Sign in with Apple, not a web redirect."""
        claim, ticket = (secrets.token_urlsafe(48) for _ in range(2))
        flow_body = {**body, 'provider': 'apple'}
        url, proof = await self.begin(request, flow_body, handoff=(claim, ticket))
        params = parse_qs(urlsplit(url).query)
        state, nonce = params['state'][0], params['nonce'][0]
        def mark(db):
            db.execute("UPDATE native_federation_handoffs SET status='apple-ready',authorization_url='' WHERE state=? AND status='ready'", (digest(state),))
        self.transaction(mark)
        return {'state': state, 'nonce': nonce, 'proof': proof, 'claim': claim}

    async def complete_apple_device(self, request, body):
        state, proof, claim = (body.get(key, '') for key in ('state','proof','claim'))
        if not all(isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_-]{64}',v) for v in (state,proof,claim)):
            raise RegistryError('Invalid native Apple authorization',401)
        def check(db):
            row = db.execute("SELECT state,original_session,status FROM native_federation_handoffs WHERE claim=? AND expires>?", (digest(claim),int(time.time()))).fetchone()
            if not row or row['state']!=digest(state) or row['status']!='apple-ready' or row['original_session']!=session_reference(request):
                raise RegistryError('Apple authorization expired or account changed',401)
        self.transaction(check)
        request.cookies[FLOW_COOKIE] = proof
        await self.complete(request,'apple',[('state',state),('identity_token',body.get('identity_token',''))],native=True,apple_device=True)
        return self.claim_native(request,claim)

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

    def claim_native(self, request, claim, *, cancel=False):
        if not isinstance(cancel,bool):
            raise RegistryError('Invalid authorization cancellation',400)
        if not isinstance(claim,str) or not re.fullmatch('[A-Za-z0-9_-]{64}',claim):
            raise RegistryError('Invalid authorization claim',401)
        def collect(db):
            row = db.execute('SELECT * FROM native_federation_handoffs WHERE claim=? AND expires>?',(digest(claim),int(time.time()))).fetchone()
            if row is None or row['original_session']!=session_reference(request):
                raise RegistryError('Authorization expired or account changed',401)
            # Cancel only the caller's own handoff. Deleting a verifying
            # handoff also prevents its in-flight provider exchange from
            # committing an identity: finish() requires that same row.
            # If completion won the transaction race, collect its existing
            # result normally instead of falsely reporting cancellation.
            if cancel and row['status'] in ('ready','apple-ready','launched','verifying','failed'):
                db.execute('DELETE FROM federation_flows WHERE state=?',(row['state'],))
                db.execute('DELETE FROM native_federation_handoffs WHERE state=?',(row['state'],))
                return 'cancelled',None,None
            if row['status'] in ('ready','apple-ready','launched','verifying'):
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
            if row['resource'] == 'minecraft':
                user = db.execute("""SELECT u.id,u.session_version FROM users u
                    JOIN ucreg_account_links l ON l.user_id=u.id JOIN accounts a ON a.id=l.account_id
                    WHERE u.id=? AND u.is_active=1 AND u.session_version=? AND a.minecraft_profile<>''""",
                    (row['user_id'],row['session_version'])).fetchone()
            if user is None:
                raise RegistryError('Account access changed; sign in again',401)
            token = None
            if row['mode']=='link':
                if session(db,request)['id']!=user['id']:
                    raise RegistryError('Account changed during linking',409)
            else:
                try: session(db,request,allow_pending=True)
                except RegistryError as exc:
                    if exc.status!=401: raise
                else: raise RegistryError('Account changed during sign-in',409)
                token,csrf = secrets.token_hex(32),secrets.token_hex(32)
                issue_session(db, token, user['id'], user['session_version'], csrf, allow_pending=staging_mode(db))
            db.execute('DELETE FROM native_federation_handoffs WHERE state=?',(row['state'],))
            return 'complete',token,None
        status,value,error_status = self.transaction(collect)
        if status=='failed':
            raise RegistryError(value,error_status)
        return status,value

    async def minecraft_profile(self, code, verifier):
        """Read both game names from one separately consented personal Xbox account.

        No game access/refresh tokens, XUID, or game ownership claim is retained.
        The scope is Xbox-only, not a second login identity or a Graph token.
        """
        async def exchange(method, url, stage, *, data=None, headers=None):
            try:
                status, body = await self.request_http(method, url, data=data, headers=headers)
                if status != 200:
                    if status == 403 and stage == 'Minecraft Services authorization':
                        raise RegistryError('Minecraft Services denied application access (HTTP 403); App ID review may be required',403)
                    if status == 404 and stage == 'Minecraft Java profile':
                        raise RegistryError('No Minecraft Java profile returned',404)
                    raise RegistryError(f'{stage} failed (HTTP {status})',503 if status >= 500 else 403)
                value = json.loads(body)
                if not isinstance(value,dict):
                    raise ValueError('Invalid profile response')
                return value
            except RegistryError:
                raise
            except Exception:
                raise RegistryError(stage+' unavailable',503) from None

        def token(value, key):
            result = value.get(key)
            if (not isinstance(result,str) or not result or len(result)>16384 or
                    any(ord(c)<33 or ord(c)>126 for c in result)):
                raise RegistryError('Provider returned an invalid game token',503)
            return result

        async def post(url, stage, data):
            return await exchange('POST',url,stage,data=json.dumps(data),
                headers={'Content-Type':'application/json','Accept':'application/json','x-xbl-contract-version':'1'})

        client, secret = self.config['microsoft']
        grant = await exchange('POST',XBOX_OAUTH+'token','Xbox consent',data=dict(
            client_id=client,client_secret=secret,grant_type='authorization_code',code=code,
            redirect_uri=self.redirect_uri('microsoft'),code_verifier=verifier,scope=XBOX_SCOPE))
        msa = token(grant,'access_token')
        user = await post('https://user.auth.xboxlive.com/user/authenticate','Xbox user authorization',{
            'Properties':{'AuthMethod':'RPS','SiteName':'user.auth.xboxlive.com','RpsTicket':'d='+msa},
            'RelyingParty':'http://auth.xboxlive.com','TokenType':'JWT'})
        user_token = token(user,'Token')

        async def xsts(party, stage):
            result = await post('https://xsts.auth.xboxlive.com/xsts/authorize',stage,{
                'Properties':{'SandboxId':'RETAIL','UserTokens':[user_token]},
                'RelyingParty':party,'TokenType':'JWT'})
            try:
                claims = result['DisplayClaims']['xui']
                if len(claims)!=1 or not isinstance(claims[0],dict):
                    raise ValueError('Invalid user claim')
                claim = claims[0]
                uhs = token(claim,'uhs')
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',uhs):
                    raise ValueError('Invalid user hash')
                return 'XBL3.0 x='+uhs+';'+token(result,'Token'),claim
            except (KeyError,ValueError,TypeError):
                raise RegistryError(stage+' returned no verified user claim',503) from None

        async def java():
            header,_ = await xsts('rp://api.minecraftservices.com/','Minecraft Java Xbox authorization')
            result = await post('https://api.minecraftservices.com/authentication/login_with_xbox',
                                'Minecraft Services authorization',{'identityToken':header})
            profile = await exchange('GET','https://api.minecraftservices.com/minecraft/profile','Minecraft Java profile',
                                     headers={'Authorization':'Bearer '+token(result,'access_token')})
            name, identifier = profile.get('name'),profile.get('id')
            if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,16}',name) or not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-fA-F]{32}',identifier):
                raise RegistryError('Minecraft Services returned no valid Java profile',503)
            return name

        async def bedrock():
            header,claim = await xsts('http://xboxlive.com','Xbox profile authorization')
            name = profile_text(claim.get('gtg'))
            if name:
                return name
            xuid = claim.get('xid',claim.get('xuid'))
            if not isinstance(xuid,str) or not re.fullmatch(r'[0-9]{1,20}',xuid):
                raise RegistryError('Xbox returned no profile identifier',503)
            result = await exchange('GET',f'https://profile.xboxlive.com/users/xuid({xuid})/profile/settings?settings=Gamertag',
                                    'Xbox gamertag profile',headers={'Authorization':header,'x-xbl-contract-version':'2'})
            users = result.get('profileUsers',[])
            if not isinstance(users,list):
                raise RegistryError('Xbox returned an invalid profile',503)
            matches = [p for p in users if isinstance(p,dict) and p.get('id')==xuid]
            if len(matches)==1 and isinstance(matches[0].get('settings'),list):
                names = [profile_text(p.get('value')) for p in matches[0]['settings'] if isinstance(p,dict) and p.get('id')=='Gamertag']
                if len(names)==1 and names[0]:
                    return names[0]
            raise RegistryError('Xbox did not return a gamertag for the authorized account',503)

        async def read(operation):
            try:
                return {'name':await operation(),'status':''}
            except RegistryError as exc:
                return {'name':'','status':str(exc)}
        java_profile, xbox_profile = await asyncio.gather(read(java),read(bedrock))
        return {'java':java_profile,'bedrock':xbox_profile}

    async def verify_apple_token(self, encoded, nonce, audience):
        import jwt
        if not isinstance(encoded,str) or not encoded or len(encoded)>16384:
            raise RegistryError('Invalid provider identity',401)
        try:
            status, body = await self.request_http('GET', self.provider_endpoints['apple'][2])
            if status != 200: raise RegistryError('Provider keys unavailable',503)
            keys = json.loads(body)['keys']
            header = jwt.get_unverified_header(encoded)
            if header.get('alg') != 'RS256': raise RegistryError('Unexpected signing algorithm',401)
            key = next(k for k in keys if k.get('kid') == header.get('kid') and k.get('kty') == 'RSA')
            claims = jwt.decode(encoded,jwt.PyJWK.from_dict(key).key,algorithms=['RS256'],audience=audience,issuer=APPLE_ISSUER,options={'require':['exp','iat','sub','nonce']})
            if claims['nonce'] != nonce: raise RegistryError('Provider nonce mismatch',401)
            subject = claims['sub']
            if not isinstance(subject,str) or not subject or len(subject)>512:
                raise RegistryError('Invalid provider subject',401)
            return profile_identity('apple',subject,claims)
        except RegistryError: raise
        except (jwt.PyJWTError, StopIteration):
            raise RegistryError('Invalid provider identity',401) from None
        except Exception:
            raise RegistryError('Provider verification unavailable',503) from None

    def discord_grant(self, tokens, previous=None):
        previous = previous or {}
        if not isinstance(tokens,dict): raise RegistryError('Invalid Discord authorization',401)
        scope = tokens.get('scope',previous.get('scope',''))
        if not isinstance(scope,str) or not {'identify','sdk.social_layer'}.issubset(scope.split()):
            raise RegistryError('Discord Chat & Voice permissions were not granted',403)
        access = tokens.get('access_token','')
        refresh = tokens.get('refresh_token',previous.get('refresh',''))
        seconds = tokens.get('expires_in')
        if (str(tokens.get('token_type','')).lower()!='bearer' or type(seconds) is not int or not 0<seconds<=86400*365
                or not all(isinstance(v,str) and 0<len(v)<=16384 and all(33<=ord(c)<=126 for c in v) for v in (access,refresh))):
            raise RegistryError('Invalid Discord authorization',401)
        return {'client':self.config['discord'][0], 'access':access, 'refresh':refresh, 'expiry':int(time.time())+seconds,'scope':scope}

    async def discord_session(self, request):
        """Issue only a short-lived SDK access token to the approved account.

        Refresh stays at the account authority. Serialize rotations and compare
        the stored grant before committing an asynchronous refresh. Unlinking or
        revoking staging during the request prevents token delivery.
        """
        self.require_origin(request)
        if request.headers.get('Origin')!=self.origin:
            raise RegistryError('Same-origin authorization required',403)
        def read(db):
            actor=session(db,request,mutate=True)
            account=db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?',(actor['id'],)).fetchone()[0]
            rows=list(db.execute("SELECT subject,discord_grant FROM linked_identities WHERE account_id=? AND provider='discord'",(account,)))
            if not rows: return account,None,None,'not_linked'
            grants=[r for r in rows if r['discord_grant']]
            if len(grants)!=1 or 'discord' not in self.config: return account,None,None,'consent_required'
            return account,grants[0]['subject'],grants[0]['discord_grant'],'ready'
        async with self.discord_refresh_lock:
            account,subject,raw,status=self.transaction(read)
            if status!='ready': return {'status':status}
            try: grant=json.loads(raw)
            except (ValueError,TypeError): raise RegistryError('Invalid stored Discord grant',503) from None
            client,secret=self.config['discord']
            if grant.get('client')!=client: return {'status':'consent_required'}
            if grant['expiry']<=int(time.time())+300:
                data={'client_id':client,'grant_type':'refresh_token','refresh_token':grant['refresh']}
                if secret: data['client_secret']=secret
                try:
                    code,body=await self.request_http('POST',self.provider_endpoints['discord'][1],data=data)
                    tokens=json.loads(body)
                except Exception: raise RegistryError('Discord authorization refresh unavailable',503) from None
                if code!=200:
                    if code in (400,401) and isinstance(tokens,dict) and tokens.get('error')=='invalid_grant':
                        def clear(db):
                            db.execute("UPDATE linked_identities SET discord_grant='' WHERE account_id=? AND provider='discord' AND subject=? AND discord_grant=?",(account,subject,raw))
                        self.transaction(clear)
                        return {'status':'consent_required'}
                    raise RegistryError('Discord authorization refresh unavailable',503)
                updated=self.discord_grant(tokens,grant)
                def commit(db):
                    row=db.execute("SELECT discord_grant FROM linked_identities WHERE account_id=? AND provider='discord' AND subject=?",(account,subject)).fetchone()
                    if not row or row[0]!=raw:
                        raise RegistryError('Discord authorization changed; retry',409)
                    db.execute("UPDATE linked_identities SET discord_grant=? WHERE account_id=? AND provider='discord' AND subject=?",(json.dumps(updated),account,subject))
                self.transaction(commit)
                grant=updated
                if self.transaction(read)!=(account,subject,json.dumps(updated),'ready'):
                    raise RegistryError('Discord authorization changed; retry',409)
            return {'status':'ready','application_id':client,'subject':subject,'access_token':grant['access'],'expires_at':grant['expiry']}

    async def verified_identity(self, name, code, verifier, *, comms_grant=None):
        _, token_url, info_url, _, subject_key, pkce = self.provider_endpoints[name]
        client, secret = self.config[name]
        data = dict(client_id=client,grant_type='authorization_code',
                    code=code,redirect_uri=self.redirect_uri(name))
        if pkce: data['code_verifier']=verifier
        # Fixed HTTPS destinations, no redirects, bounded response, no proof logs.
        try:
            if name == 'apple' and self.apple_signer is not None:
                secret = self.apple_signer.client_secret()
            if secret:
                data['client_secret'] = secret
            status, body = await self.request_http('POST', token_url, data=data)
            if status != 200: raise RegistryError('Provider code rejected',401)
            tokens = json.loads(body)
            if name == 'discord' and comms_grant is not None:
                comms_grant.update(self.discord_grant(tokens))
            if name == 'apple':
                return await self.verify_apple_token(tokens.get('id_token',''), verifier, client)
            if name == 'cloudflare':
                # Cloudflare code-only clients authorize API scopes, not an
                # OIDC ID token. Never assume an openid grant or accept an
                # unverified identity from the browser or token payload.
                if str(tokens.get('token_type', '')).lower() != 'bearer':
                    raise RegistryError('Cloudflare returned an invalid token type',401)
                granted = tokens.get('scope')
                if granted is not None and (not isinstance(granted,str) or
                        not set(self.provider_endpoints[name][3].split()).issubset(granted.split())):
                    raise RegistryError('Cloudflare required permissions were not granted',403)
            token = tokens.get('access_token')
            if not isinstance(token,str) or not token or len(token)>16384 or any(ord(c)<33 or ord(c)>126 for c in token):
                raise RegistryError('Invalid provider token',401)
            status, body = await self.request_http('GET', info_url, headers={'Authorization':'Bearer '+token})
            if status != 200: raise RegistryError('Provider identity rejected',401)
            claims = json.loads(body)
            if name == 'cloudflare':
                if not isinstance(claims,dict) or claims.get('success') is not True or not isinstance(claims.get('result'),dict):
                    raise RegistryError('Cloudflare user details rejected',401)
                user = claims['result']
                user_id = user.get('id')
                if not isinstance(user_id,str) or not re.fullmatch(r'[0-9a-fA-F]{32}',user_id):
                    raise RegistryError('Cloudflare returned no stable user identity',401)
                # Check the required read-only account grant with a bounded
                # discovery request. Account IDs are not user identities.
                status, body = await self.request_http('GET',
                    'https://api.cloudflare.com/client/v4/accounts?per_page=1',
                    headers={'Authorization':'Bearer '+token})
                if status != 200:
                    raise RegistryError('Cloudflare account discovery rejected',503 if status >= 500 else 403)
                accounts = json.loads(body)
                if not isinstance(accounts,dict) or accounts.get('success') is not True or not isinstance(accounts.get('result'),list):
                    raise RegistryError('Cloudflare account discovery rejected',403)
                # Preserve the distinction from all legacy Access issuer/subject
                # pairs. No email matching, account merge or token retention.
                subject = hashlib.sha256(('https://dash.cloudflare.com\0'+user_id.lower()).encode()).hexdigest()
                claims = {'given_name':user.get('first_name'), 'family_name':user.get('last_name'),
                          'email':user.get('email')}
            else:
                subject = claims.get(subject_key)
        except RegistryError: raise
        except Exception: raise RegistryError('Provider verification unavailable',503) from None
        if not isinstance(subject,str) or not subject or len(subject)>512:
            raise RegistryError('Provider returned no stable identity',401)
        identity = profile_identity(name, subject, claims)
        if name == 'microsoft' and not identity.name:
            # The UserInfo subject is the verified account key. Use the same
            # delegated Graph access token only to obtain display metadata.
            # Never replace the subject with Graph's different user ID.
            try:
                status, body = await self.request_http('GET',
                    'https://graph.microsoft.com/v1.0/me?$select=displayName,givenName,surname',
                    headers={'Authorization': 'Bearer '+token})
                if status == 200:
                    profile = json.loads(body)
                    extra = profile_identity(name, subject, {
                        'name': profile.get('displayName'), 'given_name': profile.get('givenName'),
                        'family_name': profile.get('surname'), 'email': identity.email,
                        'preferred_username': claims.get('preferred_username')})
                    if extra.name:
                        identity = extra
                else:
                    logging.getLogger(__name__).warning('UCReg: Microsoft Graph profile lookup returned HTTP %s', status)
            except Exception:
                logging.getLogger(__name__).warning('UCReg: Microsoft Graph profile lookup unavailable')
        return identity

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

    async def steam_profiles(self, subjects):
        """One exact-ID lookup; return presentation data and safe diagnostics.

        OpenID supplies identity, not names. Missing metadata never changes
        authentication or ownership. The credential stays in the HTTPS header.
        """
        subjects = tuple(dict.fromkeys(subjects))
        if not subjects or len(subjects) > 100 or any(not re.fullmatch(r'[0-9]{17}', subject) for subject in subjects):
            raise ValueError('Invalid Steam profile subjects')
        if not self.steam_key:
            return {subject: ('', 'not_configured') for subject in subjects}
        reason = 'unavailable'
        try:
            url = 'https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?' + urlencode({'steamids': ','.join(subjects)})
            status, body = await self.request_http('GET', url, headers={'x-webapi-key': self.steam_key})
            if status == 200:
                players = json.loads(body)['response']['players']
                names = {player.get('steamid'): profile_text(player.get('personaname')) for player in players}
                return {subject: (names.get(subject, ''), '' if names.get(subject) else 'not_returned') for subject in subjects}
            reason = 'credentials_rejected' if status in (401, 403) else 'unavailable'
            logging.getLogger(__name__).warning('UCReg: Steam profile lookup returned HTTP %s', status)
        except Exception:
            logging.getLogger(__name__).warning('UCReg: Steam profile lookup unavailable')
        return {subject: ('', reason) for subject in subjects}

    async def steam_identity(self, subject):
        name, _ = (await self.steam_profiles([subject]))[subject]
        return VerifiedIdentity(subject, name)

    async def complete(self, request, name, pairs, *, native=False, apple_device=False):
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
                if not handoff or handoff['status']!=('apple-ready' if apple_device else 'launched') or handoff['expires']<=int(time.time()):
                    raise RegistryError('Native authorization expired or already used',401)
                db.execute("UPDATE native_federation_handoffs SET status='verifying' WHERE state=?",(state_digest,))
            elif handoff:
                raise RegistryError('Native authorization requires its original browser return',401)
            db.execute('DELETE FROM federation_flows WHERE state=?',(state_digest,))
            result = {key: flow[key] for key in ('user_id','session_digest','verifier','resource')}
            if staging_mode(db):
                result['staging_invite'] = flow['staging_invite']
            if flow['user_id'] is not None:
                actor = db.execute('SELECT session_version FROM users WHERE id=?',(flow['user_id'],)).fetchone()
                result['session_version'] = actor[0] if actor else None
            return result
        flow = self.transaction(consume_flow)
        try:
            if flow['resource'] == 'minecraft':
                code = query.get('code','')
                if not code or len(code)>4096:
                    raise RegistryError('Minecraft authorization cancelled or invalid',401)
                profile = await self.minecraft_profile(code, flow['verifier'])
                def finish_resource(db):
                    if native and not db.execute("SELECT 1 FROM native_federation_handoffs WHERE state=? AND status='verifying' AND expires>?", (state_digest,int(time.time()))).fetchone():
                        raise RegistryError('Native authorization expired',401)
                    user = session_by_digest(db,flow['session_digest']) if native else session(db,request)
                    if (user['id'] != flow['user_id'] or (not native and digest(request.cookies[COOKIE]) != flow['session_digest'])
                            or db.execute('SELECT session_version FROM users WHERE id=?',(user['id'],)).fetchone()[0] != flow['session_version']):
                        raise RegistryError('Account changed during linking',409)
                    # Replace the profile pair atomically; never combine different
                    # Xbox accounts or treat a game name as an identity credential.
                    old = db.execute('SELECT a.minecraft_profile FROM accounts a JOIN ucreg_account_links l ON l.account_id=a.id WHERE l.user_id=?', (user['id'],)).fetchone()
                    previous=json.loads(old[0]) if old and old[0] else {}
                    if previous and not any(part['name'] for part in profile.values()):
                        if any(part.get('name') for part in previous.values()):
                            raise RegistryError('Minecraft profile not changed: '+profile['java']['status']+'; '+profile['bedrock']['status'],503)
                    # Local Java observations are separate from the Xbox
                    # authorization; changing Bedrock must not erase them.
                    if previous.get('java',{}).get('source')=='local_server':
                        profile['java']=previous['java']
                    db.execute('UPDATE accounts SET minecraft_profile=? WHERE id=(SELECT account_id FROM ucreg_account_links WHERE user_id=?)',
                               (json.dumps(profile),user['id']))
                    if native:
                        db.execute("UPDATE native_federation_handoffs SET status='complete',user_id=?,session_version=? WHERE state=?",
                                   (user['id'],flow['session_version'],state_digest))
                self.transaction(finish_resource)
                return None
            comms_grant = {} if flow['resource']=='discord_comms' else None
            if apple_device:
                if name != 'apple': raise RegistryError('Invalid native Apple provider',401)
                identity = await self.verify_apple_token(query.get('identity_token',''),flow['verifier'],APPLE_COMPANION_AUDIENCE)
            elif name == 'steam':
                identity = await self.steam_identity(await self.steam_subject(query,state))
            else:
                code = query.get('code','')
                if not code or len(code)>4096: raise RegistryError('Provider sign-in cancelled or invalid',401)
                if comms_grant is not None:
                    identity = await self.verified_identity(name,code,flow['verifier'],comms_grant=comms_grant)
                else:
                    identity = await self.verified_identity(name,code,flow['verifier'])
            subject = identity.subject
            if comms_grant is not None and (not re.fullmatch(r"[1-9][0-9]{16,19}",subject) or int(subject)>=2**64):
                raise RegistryError("Invalid Discord SDK identity",401)
            def finish(db):
                token = None
                if native:
                    handoff = db.execute("SELECT * FROM native_federation_handoffs WHERE state=? AND status='verifying' AND expires>?",(state_digest,int(time.time()))).fetchone()
                    if not handoff: raise RegistryError('Native authorization expired',401)
                existing = db.execute('SELECT account_id FROM linked_identities WHERE provider=? AND subject=?',(name,subject)).fetchone()
                if flow['user_id'] is not None:
                    user = session_by_digest(db,flow['session_digest']) if native else session(db,request)
                    if (user['id'] != flow['user_id'] or (not native and digest(request.cookies[COOKIE]) != flow['session_digest'])
                            or db.execute('SELECT session_version FROM users WHERE id=?',(user['id'],)).fetchone()[0] != flow['session_version']):
                        raise RegistryError('Account changed during linking',409)
                    account = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?',(user['id'],)).fetchone()[0]
                    if existing and existing[0]!=account: raise RegistryError('Identity is already linked to another account',409)
                    if comms_grant is not None and (not existing or existing[0]!=account):
                        raise RegistryError('Authorize Chat & Voice using your already connected Discord identity',409)
                    if not existing: db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)',(name,subject,account))
                    user = db.execute('SELECT id,session_version FROM users WHERE id=?',(user['id'],)).fetchone()
                else:
                    try:
                        if native: session_by_digest(db,handoff['original_session'],allow_pending=True)
                        else: session(db,request,allow_pending=True)
                    except RegistryError as exc:
                        if exc.status != 401: raise
                    else: raise RegistryError('Account changed during sign-in',409)
                    user = db.execute('SELECT u.id,u.session_version FROM users u JOIN ucreg_account_links l ON l.user_id=u.id WHERE l.account_id=? AND u.is_active=1', (existing[0],)).fetchone() if existing else None
                    if existing:
                        # A disabled/deleted linked owner is not a new user.
                        if not user: raise RegistryError('Account access is unavailable',403)
                    else:
                        if staging_mode(db) and (production_mode(db) or not apple_device or flow.get('staging_invite')):
                            redeem_enrollment_invitation(db, flow.get('staging_invite',''))
                        user = provision_verified_user(db, name, subject)
                        grant_invited_production_access(db, user['id'])
                    # Invitation authorizes membership, not staging access.
                    if not native:
                        token,csrf = secrets.token_hex(32),secrets.token_hex(32)
                        issue_session(db, token, user['id'], user['session_version'], csrf, allow_pending=staging_mode(db))
                # Refresh display metadata only after the verified link or
                # existing sign-in has succeeded. A missing optional claim must
                # not erase previously supplied profile information.
                db.execute("""UPDATE linked_identities SET
                    profile_name=COALESCE(NULLIF(?, ''),profile_name),
                    profile_email=COALESCE(NULLIF(?, ''),profile_email)
                    WHERE provider=? AND subject=?""", (identity.name,identity.email,name,subject))
                if comms_grant is not None:
                    # Keep one active Comms identity per CinterForge account.
                    db.execute("UPDATE linked_identities SET discord_grant='' WHERE account_id=? AND provider='discord'",(account,))
                    db.execute("UPDATE linked_identities SET discord_grant=? WHERE account_id=? AND provider='discord' AND subject=?",(json.dumps(comms_grant),account,subject))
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
        return web.json_response(self.provider_status(request))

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
