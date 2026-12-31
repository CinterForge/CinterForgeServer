"""Local UCReg contract: real HTTP, persistent database and versioned account routes."""
from pathlib import Path
import hashlib
import json
import os
import sqlite3
import runpy
import secrets
import time
from unittest.mock import patch
import tempfile
import unittest

from aiohttp import CookieJar, FormData
from aiohttp.test_utils import TestClient, TestServer

from cf.hosted.accounts import AccountError, Accounts
from cf.hosted.federation import VerifiedIdentity
from cf.hosted.ucreg import (COOKIE, LocalAPI, Registry, SESSION_AGE, PORT, SCHEMA,
                             digest, password_hash, verify_password)


class UCRegHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.database = root/'ucreg.sqlite3'
        self.site = root/'site'
        self.site.mkdir()
        (self.site/'index.html').write_text('<html>UCReg</html>')
        (self.site/'admin').mkdir()
        (self.site/'admin'/'index.html').write_text('admin page')
        (self.site/'api').mkdir()
        (self.site/'api'/'old.php').write_text('<?php private code ?>')
        (self.site/'image.png').write_bytes(b'1234567890')
        (root/'private.html').write_text('private')
        (self.site/'escape.html').symlink_to(root/'private.html')
        self.registry = Registry.initialize(self.database,'admin@example.test','local admin password')
        self.client = await self.open_client()

    async def open_client(self):
        client = TestClient(TestServer(LocalAPI(Registry(self.database),self.site).app()),
                            cookie_jar=CookieJar(unsafe=True))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def login(self, client=None, email='admin@example.test', password='local admin password'):
        client = client or self.client
        response = await client.post('/api/v1/auth/login',json={'email':email,'password':password})
        self.assertEqual(response.status,200,await response.text())
        self.assertTrue(response.cookies[COOKIE]['httponly'])
        self.assertEqual(response.cookies[COOKIE]['samesite'],'Strict')
        return (await response.json())['csrf_token']

    async def call(self, endpoint, body, *, client=None, csrf=None, token=None, status=200):
        headers = {}
        if csrf is not None: headers['X-CSRF-Token']=csrf
        if token is not None: headers['Authorization']='Bearer '+token
        response=await (client or self.client).post(endpoint,json=body,headers=headers)
        self.assertEqual(response.status,status,await response.text())
        return await response.json()

    async def create_user(self, csrf, role='member'):
        return (await self.call('/api/v1/admin/users',{'action':'create','email':'person@example.test',
            'password':'local user password','role':role},csrf=csrf))['id']

    async def issue_token(self, csrf, scope, **extra):
        return await self.call('/api/v1/admin/tokens',{'action':'create','name':'Integration test','scope':scope,**extra},csrf=csrf)

    async def test_remove_one_connected_identity_preserves_account(self):
        csrf = await self.login()
        account = await (await self.client.get('/api/v1/accounts/me')).json()
        def seed(db):
            for subject in ('76561198000000000','76561198000000001'):
                db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)', ('steam',subject,account['cinterforge_id']))
        self.registry.apply(seed)
        second = await self.open_client()
        await self.login(client=second)
        path = '/api/v1/accounts/identities/unlink'
        body = {'provider':'steam','reference':'76561198000000001'}
        await self.call(path,body,status=403)
        await self.call(path,{'provider':'steam','reference':'76561198000000009'},csrf=csrf,status=404)
        await self.call(path,body,csrf=csrf)
        current = await (await self.client.get('/api/v1/accounts/me')).json()
        self.assertEqual(current['cinterforge_id'],account['cinterforge_id'])
        self.assertEqual(current['entitlements'],account['entitlements'])
        self.assertEqual(current['connected_providers'],['steam'])
        self.assertEqual([i['reference'] for i in current['connected_identities']],['76561198000000000'])
        self.assertEqual((await second.get('/api/v1/accounts/me')).status,401)
        await self.call(path,body,csrf=csrf,status=404)

    async def test_local_federation_discovery_remains_unconfigured(self):
        response=await self.client.get('/api/v1/auth/providers')
        self.assertEqual(response.status,200)
        self.assertEqual((await response.json())['providers'],[])
        for provider in ('microsoft','steam','apple','google','discord'):
            response=await self.client.post('/api/v1/auth/start',json={'provider':provider,'mode':'login'})
            self.assertEqual(response.status,404)
        await self.login()
        response=await self.client.get('/api/v1/auth/providers')
        self.assertEqual((await response.json())['providers'],[])

    async def test_normal_browser_federation_uses_shared_account_without_flags(self):
        from urllib.parse import parse_qs, urlsplit
        from unittest.mock import AsyncMock
        from cf.hosted.federation import Federation, FLOW_COOKIE
        origin = 'http://localhost:20380'
        headers = {'Host': 'localhost:20380', 'Origin': origin}
        # This is the exact normal WebApp gateway class and canonical origin.
        # An empty developer home and no environment variables must still work.
        import sys
        runtime_dir = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp/runtime'
        sys.path.insert(0, str(runtime_dir))
        try:
            import live
            with patch('cf.hosted.federation.Path.home', return_value=Path(self.directory.name)), \
                 patch.dict(os.environ, {}, clear=True):
                gateway = live.LiveAPI(self.registry, origin=origin)
                app = gateway.app()
            async with TestClient(TestServer(app)) as client:
                response = await client.get('/api/v1/auth/providers', headers=headers)
                self.assertEqual((await response.json())['providers'], ['steam'])
                self.assertEqual((await client.get('/api/v1/auth/providers')).status, 403)
                alias = {'Host':'localhost:20350'}
                self.assertEqual((await client.get('/api/v1/accounts/me',headers=alias)).status,401)
                old = await client.get('/',headers=alias,allow_redirects=False)
                self.assertEqual(old.status,307)
                self.assertEqual(old.headers['Location'],origin+'/')
                self.assertEqual((await client.get('/api/v1/auth/providers',headers=alias)).status,403)
                wrong = {**headers, 'Origin': 'http://other.example'}
                self.assertEqual((await client.post('/api/v1/auth/start', headers=wrong,
                    json={'provider':'steam','mode':'login'})).status, 403)
                response = await client.post('/api/v1/auth/login', headers=headers,
                    json={'email':'admin@example.test','password':'local admin password'})
                self.assertEqual(response.status, 200, await response.text())
                self.assertEqual(response.cookies[COOKIE]['samesite'], 'Lax')
                cookie = COOKIE+'='+response.cookies[COOKIE].value
                csrf = (await response.json())['csrf_token']
                signed_in = {**headers,'Cookie':cookie,'X-CSRF-Token':csrf}
                response = await client.get('/api/v1/accounts/me', headers=signed_in)
                account = (await response.json())['cinterforge_id']
                response = await client.post('/api/v1/auth/start',headers=signed_in,
                    json={'provider':'steam','mode':'link'})
                self.assertEqual(response.status, 200, await response.text())
                query = parse_qs(urlsplit((await response.json())['url']).query)
                self.assertEqual(query['openid.realm'], [origin+'/'])
                callback = query['openid.return_to'][0]
                self.assertTrue(callback.startswith(origin+'/api/v1/auth/callback/steam?state='))
                flow = FLOW_COOKIE+'='+response.cookies[FLOW_COOKIE].value
                cb_headers = {'Host':'localhost:20380','Cookie':cookie+'; '+flow,'Sec-Fetch-Site':'cross-site'}
                with patch.object(Federation,'steam_subject',new_callable=AsyncMock,return_value='76561198000000000') as verify:
                    alternate = await client.get(callback[len(origin):],headers={**cb_headers,'Host':'localhost:20350'},allow_redirects=False)
                    self.assertEqual(alternate.status,403)
                    result = await client.get(callback[len(origin):],headers=cb_headers,allow_redirects=False)
                    self.assertEqual(result.status,303,await result.text())
                    self.assertEqual((await client.get(callback[len(origin):],headers=cb_headers,allow_redirects=False)).status,401)
                    self.assertEqual(verify.await_count,1)
                current = await (await client.get('/api/v1/accounts/me',headers=signed_in)).json()
                self.assertEqual(current['connected_providers'],['steam'])
                self.assertEqual(current['connected_identities'],[{'provider':'steam','reference':'76561198000000000','name':'','email':''}])
                self.assertEqual(current['cinterforge_id'],account)
                # Reauthorize the original identity to enrich its profile. Optional
                # profile lookup failure never breaks the already verified identity.
                from cf.hosted.federation import FederationCore
                key = 'a'*32
                async def profile_http(method,url,*,data=None,headers=None):
                    self.assertEqual(method,'GET')
                    self.assertEqual(url,'https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/?steamids=76561198000000000')
                    self.assertEqual(headers,{'x-webapi-key':key})
                    return 200,json.dumps({'response':{'players':[{'steamid':'76561198000000001','personaname':'Wrong player'},{'steamid':'76561198000000000','personaname':'Fixture Persona'}]}}).encode()
                core = FederationCore(self.registry.apply,origin,{'STEAM_API_KEY':key},profile_http)
                self.assertEqual(await core.steam_identity('76561198000000000'),VerifiedIdentity('76561198000000000','Fixture Persona'))
                core.request_http = AsyncMock(return_value=(200,json.dumps({'response':{'players':[
                    {'steamid':'76561198000000001','personaname':'Other Persona'},
                    {'steamid':'76561198000000003','personaname':'Unrelated Persona'}]}}).encode()))
                self.assertEqual(await core.steam_profiles(['76561198000000000','76561198000000001']), {
                    '76561198000000000': ('','not_returned'), '76561198000000001': ('Other Persona','')})
                core.request_http.assert_awaited_once()
                core.request_http = AsyncMock(return_value=(503,b'{}'))
                with self.assertLogs('cf.hosted.federation',level='WARNING'):
                    self.assertEqual(await core.steam_identity('76561198000000000'),VerifiedIdentity('76561198000000000'))
                    self.assertEqual((await core.steam_profiles(['76561198000000000']))['76561198000000000'], ('','unavailable'))
                    core.request_http = AsyncMock(return_value=(403,b'{}'))
                    self.assertEqual((await core.steam_profiles(['76561198000000000']))['76561198000000000'], ('','credentials_rejected'))
                core.request_http = AsyncMock(return_value=(200,b'{"response":{"players":[]}}'))
                self.assertEqual((await core.steam_profiles(['76561198000000000']))['76561198000000000'], ('','not_returned'))
                core.steam_key = ''
                self.assertEqual((await core.steam_profiles(['76561198000000000']))['76561198000000000'], ('','not_configured'))
                # The normal live gateway retains existing API/host behavior.
                self.assertEqual((await client.get('/api/v1/accounts/me',headers={'Host':'localhost:20350','Cookie':cookie})).status,200)
        finally:
            sys.path.remove(str(runtime_dir))

    async def test_federation_upgrades_existing_strict_session_before_cross_site_return(self):
        from aiohttp import DummyCookieJar
        from urllib.parse import parse_qs, urlsplit
        from unittest.mock import AsyncMock
        from cf.hosted.federation import Federation, FLOW_COOKIE
        # Existing users can still have the Strict cookie issued before the
        # normal browser gateway acquired a canonical federation origin.
        legacy = await self.client.post('/api/v1/auth/login', json={
            'email':'admin@example.test','password':'local admin password'})
        self.assertEqual(legacy.status, 200)
        old = legacy.cookies[COOKIE]
        self.assertEqual(old['samesite'], 'Strict')
        csrf = (await legacy.json())['csrf_token']
        cookie = COOKIE+'='+old.value
        with self.registry.transaction() as db:
            original = tuple(db.execute('SELECT * FROM sessions WHERE digest=?',(digest(old.value),)).fetchone())
        origin = 'http://localhost:20380'
        headers = {'Host':'localhost:20380','Origin':origin,'Cookie':cookie,'X-CSRF-Token':csrf}
        async with TestClient(TestServer(LocalAPI(self.registry,self.site,origin=origin).app()),
                              cookie_jar=DummyCookieJar()) as client:
            async def begin():
                response = await client.post('/api/v1/auth/start',headers=headers,json={
                    'provider':'steam','mode':'link','current_password':'local admin password'})
                self.assertEqual(response.status,200,await response.text())
                # aiohttp does not enforce SameSite. Model the browser's
                # cross-site top-level GET explicitly from Set-Cookie policy.
                effective = response.cookies.get(COOKIE,old)
                flow = response.cookies[FLOW_COOKIE]
                callback = parse_qs(urlsplit((await response.json())['url']).query)['openid.return_to'][0]
                return callback[len(origin):], effective, flow
            callback, effective, flow = await begin()
            cb = {'Host':'localhost:20380','Sec-Fetch-Site':'cross-site'}
            def return_cookie(session_cookie, flow_cookie):
                return '; '.join(m.key+'='+m.value for m in (session_cookie,flow_cookie)
                                 if m['samesite'].lower()=='lax')
            with patch.object(Federation,'steam_subject',new_callable=AsyncMock,return_value='76561198000000000'):
                result = await client.get(callback,headers={**cb,'Cookie':return_cookie(effective,flow)},allow_redirects=False)
                self.assertEqual(result.status,303,await result.text())
                self.assertEqual(result.headers['Location'],'/?account=1')
                self.assertEqual(effective.value,old.value)
                self.assertEqual(effective['samesite'],'Lax')
                self.assertTrue(effective['httponly'])
                self.assertEqual(effective['path'],'/')
                self.assertEqual((await client.get(callback,headers={**cb,'Cookie':return_cookie(effective,flow)},allow_redirects=False)).status,401)
                me = await (await client.get('/api/v1/accounts/me',headers=headers)).json()
                self.assertEqual(me['connected_providers'],['steam'])
                # A valid provider response alone must never substitute for
                # the original account session, even after a successful link.
                callback, effective, flow = await begin()
                denied = await client.get(callback,headers={**cb,'Cookie':flow.key+'='+flow.value},allow_redirects=False)
                self.assertEqual(denied.status,401)
                with self.registry.transaction() as db:
                    self.assertEqual(tuple(db.execute('SELECT * FROM sessions WHERE digest=?',(digest(old.value),)).fetchone()),original)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM linked_identities').fetchone()[0],1)
                callback, effective, flow = await begin()
                self.assertEqual((await client.post('/api/v1/auth/logout',headers=headers,json={})).status,200)
                revoked = await client.get(callback,headers={**cb,'Cookie':return_cookie(effective,flow)},allow_redirects=False)
                self.assertEqual(revoked.status,401)
                # The already linked identity can now sign in independently.
                response = await client.post('/api/v1/auth/start',headers={'Host':'localhost:20380','Origin':origin},json={'provider':'steam','mode':'login'})
                self.assertEqual(response.status,200,await response.text())
                self.assertNotIn(COOKIE,response.cookies)
                flow = response.cookies[FLOW_COOKIE]
                callback = parse_qs(urlsplit((await response.json())['url']).query)['openid.return_to'][0][len(origin):]
                result = await client.get(callback,headers={**cb,'Cookie':flow.key+'='+flow.value},allow_redirects=False)
                self.assertEqual(result.status,303,await result.text())
                new_cookie = COOKIE+'='+result.cookies[COOKIE].value
                signed_in = await (await client.get('/api/v1/accounts/me',headers={'Host':'localhost:20380','Cookie':new_cookie})).json()
                self.assertEqual(signed_in['cinterforge_id'],me['cinterforge_id'])

    def test_existing_developer_provider_config_is_automatic_and_optional(self):
        from cf.hosted.federation import Federation
        root = Path(self.directory.name)
        path = root/'cfdev/config.json'; path.parent.mkdir()
        path.write_text(json.dumps({'providers':{'ucreg_auth':{'env':{
            'CINTER_AUTH_GOOGLE_CLIENT_ID':'google-client',
            'CINTER_AUTH_GOOGLE_CLIENT_SECRET':'google-secret',
            'CINTER_AUTH_DISCORD_CLIENT_ID':'incomplete',
            'CINTER_AUTH_APPLE_CLIENT_ID':'apple-client',
            'CINTER_AUTH_APPLE_CLIENT_SECRET':'apple-secret'}},'steam':{'env':{'STEAM_API_KEY':'a'*32}}}}))
        with patch('cf.hosted.federation.Path.home',return_value=root), patch.dict(os.environ,{},clear=True), \
                self.assertLogs('cf.hosted.federation',level='WARNING') as messages:
            federation = Federation(LocalAPI(self.registry,None,origin='http://localhost:20380'))
            config = federation.config
            self.assertEqual(federation.steam_key,'a'*32)
            self.assertEqual(set(config),{'steam','google','apple'})
            self.assertEqual(config['google'],('google-client','google-secret'))
            # No private local config is read for an HTTPS deployment or native adapter.
            self.assertEqual(Federation(LocalAPI(self.registry,None,origin='https://stage.example.test')).config,{})
            self.assertEqual(Federation(LocalAPI(self.registry,None)).config,{})
            path.write_text(json.dumps({'providers':{'steam':{'env':{'STEAM_API_KEY':'b'*32}}}}))
            self.assertEqual(Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).steam_key,'b'*32)
            path.write_text(json.dumps({'providers':{'ucreg_auth':{'env':{}}}}))
            with patch.dict(os.environ,{'STEAM_API_KEY':'c'*32}):
                self.assertEqual(Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).steam_key,'c'*32)
            # Companion deliberately consumes the public ID even when its
            # automatic provider export is disabled. The account config and
            # Companion config may be in different existing private files.
            from cf.hosted.federation import developer_credentials, provider_settings
            shared_path = root/'cfdev/cfdev.json'
            shared_path.write_text(json.dumps({'providers':{'discord_dev':{'enabled':False,'env':{
                'CINTERFORGE_DISCORD_DEV_CLIENT_ID':'123456789012345678',
                'CINTERFORGE_DISCORD_DEV_CLIENT_SECRET':'never-export-secret',
                'CINTERFORGE_DISCORD_DEV_BOT_TOKEN':'never-used-for-federation'}}}}))
            path.write_text(json.dumps({'providers':{'ucreg_auth':{'env':{
                'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32}}}}))
            shared = Federation(LocalAPI(self.registry,None,origin='http://localhost:20380'))
            self.assertEqual(shared.config['discord'],('123456789012345678',''))
            self.assertIn('cloudflare',shared.config)
            self.assertEqual(provider_settings(developer_credentials()),{
                'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32,
                'CINTER_AUTH_DISCORD_CLIENT_ID':'123456789012345678'})
            # Explicit account settings still take priority, including a
            # deliberately disabled provider. Never replace a partial override.
            for env, expected in [({'CINTER_AUTH_DISCORD_CLIENT_ID':'explicit-client',
                                     'CINTER_AUTH_DISCORD_CLIENT_SECRET':'explicit-secret'},('explicit-client','explicit-secret')),
                                  ({'CINTER_AUTH_DISCORD_CLIENT_ID':''},None)]:
                path.write_text(json.dumps({'providers':{'ucreg_auth':{'env':env}}}))
                self.assertEqual(Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).config.get('discord'),expected)
            path.write_text(json.dumps({'providers':{'ucreg_auth':{'enabled':False,'env':{}}}}))
            self.assertNotIn('discord',Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).config)
            path.write_text(json.dumps({'providers':{'ucreg_auth':{'env':{}}}}))
            shared_path.write_text(json.dumps({'discord_dev':{'env':{'CINTERFORGE_DISCORD_DEV_CLIENT_ID':True}}}))
            self.assertNotIn('discord',Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).config)
            path.write_text('{invalid json')
            self.assertEqual(set(Federation(LocalAPI(self.registry,None,origin='http://localhost:20380')).config),{'steam'})
        self.assertTrue(any('incomplete developer provider configuration: discord' in line for line in messages.output))
        self.assertTrue(any('unable to read private developer provider configuration' in line for line in messages.output))

    async def test_apple_key_file_and_verified_code_exchange(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec, rsa
        import jwt
        from urllib.parse import parse_qs, urlsplit
        from types import SimpleNamespace
        from cf.hosted.federation import (FederationCore, developer_credentials, provider_settings,
            APPLE_TEAM, APPLE_KEY_ID, APPLE_KEY, APPLE_KEY_PATH, APPLE_ISSUER, LOCAL_ORIGIN,
            RELAY_ORIGIN, FLOW_COOKIE)
        from cf.hosted.ucreg_core import RegistryError
        root = Path(self.directory.name)
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        keyfile = root / 'AuthKey_TESTKEY123.p8'
        keyfile.write_bytes(pem)
        configfile = root / 'config.json'
        settings = {'CINTER_AUTH_APPLE_CLIENT_ID':'io.example.fixture', APPLE_TEAM:'TESTTEAM12',
                    APPLE_KEY_ID:'TESTKEY123', APPLE_KEY_PATH:keyfile.name,
                    'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32}
        def write_config():
            configfile.write_text(json.dumps({'providers':{'ucreg_auth':{'env':settings}}}))
        write_config()
        with patch.dict(os.environ, {'CINTERFORGE_CONFIG_JSON':str(configfile)}, clear=True):
            loaded = provider_settings(developer_credentials())
            self.assertEqual(loaded[APPLE_KEY], pem.decode())
            self.assertNotIn(APPLE_KEY_PATH, loaded)
            settings[APPLE_KEY_PATH] = 'missing.p8'; write_config()
            with self.assertLogs('cf.hosted.federation', level='WARNING') as logs:
                bad = FederationCore(self.registry.apply,LOCAL_ORIGIN,provider_settings(developer_credentials()),None)
            self.assertNotIn('apple',bad.config)
            self.assertIn('cloudflare',bad.config)
            self.assertNotIn(str(root),str(logs.output))
        for invalid in ({**loaded, APPLE_KEY:'not a key'}, {**loaded, APPLE_KEY_ID:'bad'},
                        {**loaded, 'CINTER_AUTH_APPLE_CLIENT_SECRET':'old secret'}):
            with self.assertRaisesRegex(RuntimeError,'Invalid Apple signing configuration'):
                FederationCore(self.registry.apply,'https://stage.example.test',invalid,None)
        apple_key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(apple_key.public_key()))
        jwk['kid'] = 'fixture-apple'
        nonce = ''
        subject = 'fixture-apple-user'
        expected_redirect = RELAY_ORIGIN+'apple'
        calls = []
        async def provider_http(method,url,*,data=None,headers=None):
            calls.append((method,url))
            if method == 'POST':
                self.assertEqual(url,APPLE_ISSUER+'/auth/token')
                self.assertEqual(data['redirect_uri'],expected_redirect)
                self.assertEqual(data['client_id'],settings['CINTER_AUTH_APPLE_CLIENT_ID'])
                self.assertNotIn('code_verifier',data)
                encoded = data['client_secret']
                self.assertEqual(jwt.get_unverified_header(encoded)['kid'],settings[APPLE_KEY_ID])
                claims = jwt.decode(encoded,key.public_key(),algorithms=['ES256'],audience=APPLE_ISSUER,
                                    issuer=settings[APPLE_TEAM],subject=settings['CINTER_AUTH_APPLE_CLIENT_ID'])
                self.assertEqual(claims['exp']-claims['iat'],300)
                self.assertLessEqual(abs(time.time()-claims['iat']),10)
                now = int(time.time())
                token = jwt.encode({'sub':subject,'aud':settings['CINTER_AUTH_APPLE_CLIENT_ID'],
                    'iss':APPLE_ISSUER,'iat':now,'exp':now+60,'nonce':nonce,'email':'relay@example.test'},
                    apple_key,algorithm='RS256',headers={'kid':jwk['kid']})
                return 200,json.dumps({'id_token':token}).encode()
            self.assertEqual((method,url),('GET',APPLE_ISSUER+'/auth/keys'))
            return 200,json.dumps({'keys':[jwk]}).encode()
        local = FederationCore(self.registry.apply,LOCAL_ORIGIN,loaded,provider_http)
        origin = LOCAL_ORIGIN
        request = SimpleNamespace(host=urlsplit(origin).netloc,headers={'Origin':origin},cookies={})
        async def authorize():
            nonlocal nonce
            url,browser = await local.begin(request,{'provider':'apple','mode':'login'})
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params['client_id'],[settings['CINTER_AUTH_APPLE_CLIENT_ID']])
            self.assertEqual(params['response_mode'],['form_post'])
            self.assertNotIn('client_secret',params)
            nonce = params['nonce'][0]
            callback = SimpleNamespace(host=request.host,headers=request.headers,cookies={FLOW_COOKIE:browser})
            pairs = [('state',params['state'][0]),('code','fixture-code')]
            token = await local.complete(callback,'apple',pairs)
            with self.assertRaises(RegistryError):
                await local.complete(callback,'apple',pairs)
            return self.registry.apply(lambda db: tuple(db.execute(
                'SELECT u.role,l.account_id,i.profile_email FROM sessions s JOIN users u ON u.id=s.user_id '
                'JOIN ucreg_account_links l ON l.user_id=u.id JOIN linked_identities i ON i.account_id=l.account_id '
                'WHERE s.digest=? AND i.provider=?',(digest(token),'apple')).fetchone()))
        first = await authorize()
        self.assertEqual(first[0],'member')
        self.assertEqual(first[2],'relay@example.test')
        self.assertEqual(await authorize(),first)
        self.assertEqual(len(calls),4)
        # Bind a different Apple identity to an authenticated existing account.
        # Both identities report the same email; this must not merge accounts.
        admin_token, admin_csrf, _ = self.registry.login('admin@example.test','local admin password',None)
        admin_id = self.registry.apply(lambda db: db.execute(
            'SELECT l.account_id FROM sessions s JOIN ucreg_account_links l ON l.user_id=s.user_id '
            'WHERE s.digest=?',(digest(admin_token),)).fetchone()[0])
        subject = 'fixture-second-apple-user'
        linking = SimpleNamespace(host=request.host,headers={'Origin':origin,'X-CSRF-Token':admin_csrf},
                                  cookies={COOKIE:admin_token})
        url,browser = await local.begin(linking,{'provider':'apple','mode':'link'})
        params = parse_qs(urlsplit(url).query)
        nonce = params['nonce'][0]
        linking.cookies[FLOW_COOKIE] = browser
        self.assertIsNone(await local.complete(linking,'apple',[('state',params['state'][0]),('code','fixture-link')]))
        linked = self.registry.apply(lambda db: db.execute(
            'SELECT account_id FROM linked_identities WHERE provider=? AND subject=?',('apple',subject)).fetchone()[0])
        self.assertEqual(linked,admin_id)
        self.assertNotEqual(linked,first[1])
        self.assertEqual(len(calls),6)
        # The same signer and verifier are used by HTTPS deployments. No local
        # relay address or filesystem path is used for the token exchange.
        remote = FederationCore(self.registry.apply,'https://stage.example.test',loaded,provider_http)
        expected_redirect = 'https://stage.example.test/api/v1/auth/callback/apple'
        verified = await remote.verified_identity('apple','fixture-code',nonce)
        self.assertEqual(verified,VerifiedIdentity(subject,'','relay@example.test'))
        with self.assertRaisesRegex(RegistryError,'Provider nonce mismatch'):
            await remote.verified_identity('apple','fixture-code','different-nonce')

    async def test_local_https_relay_registration_and_one_use_return(self):
        from cf.hosted.federation import FederationCore, FLOW_COOKIE, LOCAL_ORIGIN, RELAY_ORIGIN, provider_settings
        from cf.hosted.ucreg_core import RegistryError
        from urllib.parse import parse_qs, urlsplit
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        settings = {'CINTER_AUTH_APPLE_CLIENT_ID':'fixture-apple',
                    'CINTER_AUTH_APPLE_CLIENT_SECRET':'fixture-secret',
                    'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32}
        request = SimpleNamespace(host='localhost:20380',headers={'Origin':LOCAL_ORIGIN},cookies={})
        self.assertEqual(provider_settings({**settings,'CINTER_AUTH_CLOUDFLARE_TEAM':'obsolete',
            'CINTER_AUTH_CLOUDFLARE_CLIENT_SECRET':'obsolete-secret'}),settings)
        unconfigured = FederationCore(self.registry.apply,LOCAL_ORIGIN,{},AsyncMock())
        self.assertEqual(set(unconfigured.config),{'steam'})
        invalid = FederationCore(self.registry.apply,LOCAL_ORIGIN,{**settings,'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'bad/client'},AsyncMock())
        self.assertNotIn('cloudflare',invalid.config)
        local = FederationCore(self.registry.apply,LOCAL_ORIGIN,settings,AsyncMock())
        self.assertEqual(set(local.config),{'steam','apple','cloudflare'})
        self.assertEqual(local.redirect_uri('steam'),LOCAL_ORIGIN+'/api/v1/auth/callback/steam')
        remote = FederationCore(self.registry.apply,'https://stage.example.test',settings,AsyncMock())
        self.assertEqual(remote.redirect_uri('apple'),'https://stage.example.test/api/v1/auth/callback/apple')
        self.assertFalse(FederationCore(self.registry.apply,'http://127.0.0.1:20380',settings,AsyncMock()).relay)
        for provider in ('apple','cloudflare'):
            url,browser = await local.begin(request,{'provider':provider,'mode':'login'})
            params = parse_qs(urlsplit(url).query)
            self.assertEqual(params['redirect_uri'],[RELAY_ORIGIN+provider])
            if provider=='apple':
                self.assertEqual(params['response_mode'],['form_post'])
                verifier = params['nonce'][0]
            else:
                import base64
                self.assertEqual(urlsplit(url).netloc,'dash.cloudflare.com')
                self.assertEqual(params['code_challenge_method'],['S256'])
                self.assertNotIn('nonce',params)
                verifier = self.registry.apply(lambda db: db.execute(
                    'SELECT verifier FROM federation_flows WHERE state=?', (digest(params['state'][0]),)).fetchone()[0])
                self.assertNotIn(verifier,url)
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                self.assertEqual(params['code_challenge'],[challenge])
            pairs = [('state',params['state'][0]),('code','fixture-code')]
            # A public callback alone is insufficient. The original browser
            # cookie is required, and the state can only be consumed once.
            with self.assertRaises(RegistryError) as exc:
                await local.complete(request,provider,pairs)
            self.assertEqual(exc.exception.status,401)
            verified = AsyncMock(return_value=VerifiedIdentity('unlinked-identity'))
            with patch.object(local,'verified_identity',verified):
                original = SimpleNamespace(host=request.host,headers=request.headers,cookies={FLOW_COOKIE:browser})
                token = await local.complete(original,provider,pairs)
                self.assertRegex(token,r'^[0-9a-f]{64}$')
                enrolled = self.registry.apply(lambda db: db.execute(
                    'SELECT u.role,u.password_hash FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.digest=?',
                    (digest(token),)).fetchone())
                self.assertEqual(tuple(enrolled),('member',''))
                verified.assert_awaited_once_with(provider,'fixture-code',verifier)
                with self.assertRaises(RegistryError) as exc:
                    await local.complete(original,provider,pairs)
                self.assertEqual(exc.exception.status,401)
                self.assertEqual(verified.await_count,1)
        # A provider code exchange must use the public URI, not the local
        # return URI. Rejection from the provider cannot grant an identity.
        local.request_http = AsyncMock(return_value=(400,b'{}'))
        with self.assertRaises(RegistryError):
            await local.verified_identity('apple','code','nonce')
        self.assertEqual(local.request_http.await_args.kwargs['data']['redirect_uri'],RELAY_ORIGIN+'apple')

    async def test_login_me_logout_and_reopen(self):
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,401)
        self.assertEqual((await self.client.get('/api/me.php')).status,404)
        self.assertEqual((await self.client.post('/api/login.php',json={})).status,404)
        csrf=await self.login()
        me=await self.client.get('/api/v1/accounts/me')
        self.assertEqual(me.headers['Cache-Control'],'no-store')
        self.assertEqual((await me.json())['csrf_token'],csrf)
        old=self.client.session.cookie_jar.filter_cookies(self.client.make_url('/'))[COOKIE].value
        reopened=await self.open_client()
        reopened.session.cookie_jar.update_cookies({COOKIE:old},response_url=reopened.make_url('/'))
        self.assertEqual((await reopened.get('/api/v1/accounts/me')).status,200)
        self.assertEqual((await self.client.get('/api/v1/auth/logout')).status,404)
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,200)
        self.assertEqual((await self.client.post('/api/v1/auth/logout',json={})).status,403)
        response=await self.client.post('/api/v1/auth/logout',json={},headers={'X-CSRF-Token':csrf})
        self.assertEqual(response.status,200)
        self.assertEqual((await reopened.get('/api/v1/accounts/me')).status,401)
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,401)

    async def test_shared_session_snapshot_switch_and_grant_refresh(self):
        csrf = await self.login()
        admin = await (await self.client.get('/api/v1/accounts/me')).json()
        member_id = await self.create_user(csrf)
        member = await self.open_client()
        await self.login(member, 'person@example.test', 'local user password')
        first = await (await member.get('/api/v1/accounts/me')).json()
        self.assertNotEqual(first['cinterforge_id'], admin['cinterforge_id'])
        self.assertEqual(first['owned_skus'], [])
        for action, expected in [('grant', ['code','publisher']), ('revoke', [])]:
            response = await self.client.post('/api/v1/admin/licenses', headers={'X-CSRF-Token':csrf},
                json={'action':action,'id':member_id,'sku':'developer','reason':'Account integration test'})
            self.assertEqual(response.status, 200, await response.text())
            current = await (await member.get('/api/v1/accounts/me')).json()
            self.assertIn('csrf_token',current)
            self.assertIn('permissions',current)
            self.assertEqual(current['entitlements'], expected)
            self.assertEqual(current['cinterforge_id'], first['cinterforge_id'])
        await self.login(member)
        switched = await (await member.get('/api/v1/accounts/me')).json()
        self.assertEqual(switched['cinterforge_id'], admin['cinterforge_id'])
        response = await member.post('/api/v1/auth/logout', json={}, headers={'X-CSRF-Token':switched['csrf_token']})
        self.assertEqual(response.status, 200)
        self.assertEqual((await member.get('/api/v1/accounts/me')).status, 401)

    async def test_user_creation_and_session_revocation(self):
        csrf=await self.login()
        identifier=await self.create_user(csrf)
        member=await self.open_client()
        member_csrf=await self.login(member,'person@example.test','local user password')
        await self.call('/api/v1/admin/users',{'action':'read'},client=member,status=403)
        await self.call('/api/v1/registry/cards',{'action':'create','name':'Not allowed'},client=member,csrf=member_csrf,status=403)
        result=await self.call('/api/v1/admin/users',{'action':'read','id':identifier})
        self.assertEqual(result['data']['email'],'person@example.test')
        self.assertNotIn('password_hash',result['data'])
        await self.call('/api/v1/admin/users',{'action':'update','id':identifier,'role':'manager'},csrf=csrf)
        self.assertEqual((await member.get('/api/v1/accounts/me')).status,401)
        member_csrf=await self.login(member,'person@example.test','local user password')
        await self.call('/api/v1/registry/cards',{'action':'create','name':'Manager card'},client=member,csrf=member_csrf)
        await self.call('/api/v1/admin/users',{'action':'update','id':identifier,'is_active':0},csrf=csrf)
        self.assertEqual((await member.get('/api/v1/accounts/me')).status,401)
        self.assertEqual((await member.post('/api/v1/auth/login',json={'email':'person@example.test','password':'local user password'})).status,401)

    async def test_user_password_validation_and_optional_password_update(self):
        csrf = await self.login()
        body = {'action':'create','email':'new@example.test','password':'123456',
                'role':'member','is_active':1}
        rejected = await self.call('/api/v1/admin/users',body,csrf=csrf,status=400)
        self.assertEqual(rejected['error'],'Password must contain 12–1024 characters')
        users = await self.call('/api/v1/admin/users',{'action':'read'})
        self.assertEqual(len(users['data']),1)
        body['password'] = 'a long password'
        created = await self.call('/api/v1/admin/users',body,csrf=csrf)
        self.assertEqual(len(created['cinterforge_id']),6)
        await self.call('/api/v1/admin/users',{'action':'update','id':created['id'],
            'email':'changed@example.test','role':'member','is_active':1},csrf=csrf)
        member = await self.open_client()
        await self.login(member,'changed@example.test','a long password')
        conflict = await self.call('/api/v1/admin/users',{**body,'email':'changed@example.test'},
                                   csrf=csrf,status=409)
        self.assertIn('error',conflict)

    async def test_account_identity_persistence_and_isolation(self):
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,401)
        csrf=await self.login()
        response=await self.client.get('/api/v1/accounts/me')
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        admin=await response.json()
        self.assertRegex(admin['cinterforge_id'],r'^[A-Z][A-Z0-9]{5}$')
        self.assertEqual(admin['active_publisher_code'],admin['cinterforge_id'])
        self.assertFalse(admin['registered'])
        self.assertEqual(admin['connected_providers'],[])
        self.assertEqual(admin['entitlements'],[])
        self.assertEqual((await (await self.client.get('/api/v1/accounts/me')).json())['cinterforge_id'],admin['cinterforge_id'])
        # The browser route reads the very same account model, not a duplicate authority.
        canonical = Accounts(self.database).snapshot(admin['cinterforge_id'])
        self.assertEqual({key:admin[key] for key in canonical},canonical)
        identifier=await self.create_user(csrf)
        member=await self.open_client()
        await self.login(member,'person@example.test','local user password')
        profile=await (await member.get('/api/v1/accounts/me')).json()
        code=profile['cinterforge_id']
        self.assertNotEqual(code,admin['cinterforge_id'])
        self.assertEqual((await self.call('/api/v1/admin/users',{'action':'read','id':identifier}))['data']['cinterforge_id'],code)
        self.assertEqual((await (await member.get('/api/v1/accounts/me?account_id='+admin['cinterforge_id'])).json())['cinterforge_id'],code)
        token=(await self.issue_token(csrf,'cards:read'))['token']
        self.assertEqual((await member.get('/api/v1/accounts/me',headers={'Authorization':'Bearer '+token})).status,401)
        self.assertEqual((await member.post('/api/v1/accounts/link',json={'provider':'google','subject':'fake'})).status,404)
        with self.registry.transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM credentials').fetchone()[0],0)
        await self.call('/api/v1/admin/users',{'action':'update','id':identifier,'email':'renamed@example.test'},csrf=csrf)
        self.assertEqual((await member.get('/api/v1/accounts/me')).status,401)
        await self.login(member,'renamed@example.test','local user password')
        self.assertEqual((await (await member.get('/api/v1/accounts/me')).json())['cinterforge_id'],code)
        # Fresh server instance and browser sign-in use the same ID.
        reopened=await self.open_client()
        await self.login(reopened,'renamed@example.test','local user password')
        self.assertEqual((await (await reopened.get('/api/v1/accounts/me')).json())['cinterforge_id'],code)
        await self.call('/api/v1/admin/users',{'action':'delete','id':identifier},csrf=csrf)
        self.assertEqual((await reopened.get('/api/v1/accounts/me')).status,401)
        with self.registry.transaction() as db:
            self.assertIsNone(db.execute('SELECT user_id FROM ucreg_account_links WHERE account_id=?',(code,)).fetchone()[0])
            self.assertEqual(db.execute('SELECT account_id FROM publisher_codes WHERE code=?',(code,)).fetchone()[0],code)

    async def test_admin_license_authority_overlap_audit_and_persistence(self):
        csrf = await self.login()
        identifier = await self.create_user(csrf)
        member = await self.open_client()
        member_csrf = await self.login(member, 'person@example.test', 'local user password')
        path = '/api/v1/admin/licenses'
        async def action(operation, sku=None, *, client=None, csrf_token=csrf, status=200, extra=None):
            body = {'action':operation, 'id':identifier, 'sku':sku, 'reason':'Beta test'}
            body.update(extra or {})
            headers = {'X-CSRF-Token':csrf_token} if csrf_token else {}
            response = await (client or self.client).post(path, json=body, headers=headers)
            self.assertEqual(response.status, status, await response.text())
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            return await response.json()
        await action('read', client=member, csrf_token=member_csrf, status=403)
        await action('grant', 'studio', client=member, csrf_token=member_csrf, status=403)
        await action('grant', 'studio', csrf_token=None, status=403)
        await action('grant', 'invalid', status=400)
        await action('grant', 'code', extra={'reason':''}, status=400)
        self.assertEqual((await action('read'))['entitlements'], [])
        result = await action('grant', 'developer')
        self.assertEqual(result['entitlements'], ['code','publisher'])
        self.assertTrue(result['changed'])
        self.assertFalse((await action('grant','developer'))['changed'])
        await action('grant','code')
        result = await action('revoke','developer')
        self.assertEqual(result['entitlements'], ['code'])
        self.assertEqual(len(result['history']), 2)
        audit = next(g for g in result['history'] if g['sku']=='developer')
        self.assertIsNotNone(audit['revoked_at'])
        admin_id = (await (await self.client.get('/api/v1/accounts/me')).json())['cinterforge_id']
        self.assertEqual(audit['granted_by'], admin_id)
        self.assertEqual(audit['revoked_by'], admin_id)
        self.assertEqual(audit['revoke_reason'], 'Beta test')
        self.assertEqual((await action('grant','studio'))['owned_skus'], sorted(['studio','developer','designer','collectors','code','publisher','media','voxel','identifire','vault']))
        await action('revoke','studio')
        member_snapshot = await (await member.get('/api/v1/accounts/me')).json()
        self.assertEqual(member_snapshot['entitlements'], ['code'])
        account = member_snapshot['cinterforge_id']
        self.assertEqual(member_snapshot['manual_skus'], ['code'])
        self.assertEqual((await (await self.client.get('/api/v1/accounts/me')).json())['entitlements'], [])
        # A paid order is a separate source. Revoking a manual grant never
        # removes a purchase, and payment reversal never removes another grant.
        with self.registry.transaction() as db:
            db.execute("INSERT INTO orders(id,account_id,sku,price_id,kind,status,created) VALUES (?,?,?,?,?,?,?)", ('order-fixture',account,'code-editor','price-fixture','license','paid',1))
        result = await action('revoke','code')
        self.assertEqual(result['manual_skus'], [])
        self.assertEqual(result['paid_skus'], ['code'])
        self.assertEqual(result['entitlements'], ['code'])
        with Registry(self.database).transaction() as db:
            Accounts.require_entitlement(db, account, 'code')
            with self.assertRaises(AccountError) as denied:
                Accounts.require_entitlement(db, account, 'publisher')
            self.assertEqual(denied.exception.status, 403)
            db.execute("UPDATE orders SET status='refunded' WHERE id='order-fixture'")
        self.assertEqual((await action('read'))['entitlements'], [])
        await action('grant','designer')
        reopened = await self.open_client()
        await self.login(reopened, 'person@example.test', 'local user password')
        self.assertEqual((await (await reopened.get('/api/v1/accounts/me')).json())['entitlements'], ['media','voxel'])
        token = (await self.issue_token(csrf,'cards:read'))['token']
        response = await self.client.post(path, json={'action':'read','id':identifier}, headers={'Authorization':'Bearer '+token})
        self.assertEqual(response.status,403)

    async def test_csrf_and_admin_safety(self):
        csrf=await self.login()
        await self.call('/api/v1/admin/users',{'action':'create','email':'x@example.test','password':'password long enough','role':'member'},status=403)
        await self.call('/api/v1/admin/users',{'action':'create','email':'x@example.test','password':'password long enough','role':'root'},csrf=csrf,status=400)
        await self.call('/api/v1/admin/users',{'action':'delete','id':1},csrf=csrf,status=409)
        await self.call('/api/v1/admin/users',{'action':'update','id':1,'is_active':0},csrf=csrf,status=409)
        await self.call('/api/v1/registry/cards',{'action':'create','name':'Card'},csrf='wrong',status=403)
        self.assertEqual((await self.client.post('/api/v1/auth/login',json={'email':'admin@example.test','password':'wrong password'},headers={'Origin':'https://other.example'})).status,403)
        self.assertEqual((await self.client.get('/',headers={'Host':'other.example'})).status,403)

    async def test_cards_crud_and_public_search(self):
        csrf=await self.login()
        result=await self.call('/api/v1/registry/cards',{'action':'create','name':'Gold Coin','description':'Lobby','image_url':'/image.png'},csrf=csrf)
        identifier=result['id']
        await self.call('/api/v1/registry/cards',{'action':'create','name':'gold coin'},csrf=csrf,status=409)
        public=await self.open_client()
        response=await public.get('/api/v1/registry/search?q=Lobby')
        self.assertEqual((await response.json())[0]['id'],identifier)
        self.assertEqual((await public.get('/api/v1/registry/cards/check?name=Gold%20Coin')).status,401)
        check=await self.client.get('/api/v1/registry/cards/check?name=Gold%20Coin')
        self.assertEqual(await check.json(),{'exists':True,'id':identifier})
        await self.call('/api/v1/registry/cards',{'action':'update','id':identifier,'description':'New description'},csrf=csrf)
        self.assertEqual((await self.call('/api/v1/registry/cards',{'action':'read','id':identifier}))['data']['description'],'New description')
        self.assertEqual((await self.client.get('/api/v1/admin/stats')).status,200)
        await self.call('/api/v1/registry/cards',{'action':'delete','id':identifier},csrf=csrf)
        self.assertEqual(await (await public.get('/api/v1/registry/search')).json(),[])

    async def test_hashed_scoped_tokens(self):
        csrf=await self.login()
        issued=await self.issue_token(csrf,'cards:read')
        token=issued['token']
        self.assertEqual(len(token),64)
        with self.registry.transaction() as db:
            self.assertEqual(db.execute('SELECT token_hash FROM api_tokens').fetchone()[0],hashlib.sha256(token.encode()).hexdigest())
        listing=await self.call('/api/v1/admin/tokens',{'action':'read','id':issued['id']})
        self.assertNotIn('token',listing['data'])
        self.assertNotIn('token_hash',listing['data'])
        await self.call('/api/v1/registry/cards',{'action':'read'},token=token)
        await self.call('/api/v1/registry/cards',{'action':'create','name':'No'},token=token,status=403)
        await self.call('/api/v1/admin/users',{'action':'read'},token=token,status=403)
        await self.call('/api/v1/admin/tokens',{'action':'update','id':issued['id'],'scope':'cards:write'},csrf=csrf)
        await self.call('/api/v1/registry/cards',{'action':'create','name':'Token card'},token=token)
        await self.call('/api/v1/registry/cards',{'action':'read'},token=token,status=403)
        await self.call('/api/v1/admin/tokens',{'action':'delete','id':issued['id']},csrf=csrf)
        await self.call('/api/v1/registry/cards',{'action':'create','name':'Revoked'},token=token,status=401)
        with self.registry.transaction() as db:
            self.assertGreaterEqual(db.execute('SELECT COUNT(*) FROM token_logs').fetchone()[0],2)
        expired=await self.issue_token(csrf,'cards:read',expires_at='2001-01-01')
        await self.call('/api/v1/registry/cards',{'action':'read'},token=expired['token'],status=401)
        await self.call('/api/v1/admin/tokens',{'action':'create','name':'Invalid','scope':'root'},csrf=csrf,status=400)

    async def test_assets_and_scope_boundaries(self):
        csrf=await self.login()
        token=(await self.issue_token(csrf,'assets:read,assets:write'))['token']
        item={'uci':'ABC123','name':'Card Asset','type':'CARD','user_id':'ABC123','pub_id':'ABC123','json_blob':{'title':'Test'}}
        await self.call('/api/v1/registry/assets',{'action':'create',**item},csrf=csrf,status=401)
        identifier=(await self.call('/api/v1/registry/assets',{'action':'create',**item},token=token))['id']
        result=await self.call('/api/v1/registry/assets',{'action':'get','id':identifier},token=token)
        self.assertEqual(json.loads(result['data']['json_blob']),item['json_blob'])
        result=await self.call('/api/v1/registry/assets',{'action':'batch_create','assets':[item,{**item,'uci':'ABC124'},{}]},token=token)
        self.assertEqual((result['created'],result['skipped'],len(result['errors'])),(1,1,1))
        result=await self.call('/api/v1/registry/assets',{'action':'search','pub_id':'ABC123','limit':10},token=token)
        self.assertEqual(len(result['data']),2)
        await self.call('/api/v1/registry/assets',{'action':'update','id':identifier,'name':'Renamed'},token=token)
        self.assertEqual((await self.call('/api/v1/registry/assets',{'action':'get','id':identifier},token=token))['data']['name'],'Renamed')
        await self.call('/api/v1/registry/assets',{'action':'delete','id':identifier},token=token)
        await self.call('/api/v1/registry/assets',{'action':'read','limit':-1},token=token,status=400)

    async def test_bulk_csv_and_duplicate_handling(self):
        csrf=await self.login()
        form=FormData()
        form.add_field('csv',b'name,description,image_url\nCoin,One,\nCoin,Two,\n,Missing,\n',filename='cards.csv')
        response=await self.client.post('/api/v1/registry/bulk',data=form,headers={'X-CSRF-Token':csrf})
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual(await response.json(),{'success':True,'created':1,'skipped':2,'errors':[]})
        token=(await self.issue_token(csrf,'assets:read,assets:write'))['token']
        form=FormData()
        form.add_field('type','assets')
        form.add_field('csv',b'uci,name,type,user_id,pub_id,json_blob\nABC123,Asset,CARD,ABC123,ABC123,e30=\n',filename='assets.csv')
        response=await self.client.post('/api/v1/registry/bulk',data=form,headers={'Authorization':'Bearer '+token})
        self.assertEqual(response.status,200,await response.text())
        self.assertEqual((await response.json())['created'],1)
        result=await self.call('/api/v1/registry/assets',{'action':'read'},token=token)
        self.assertEqual(result['data'][0]['json_blob'],'{}')

    async def test_static_range_and_private_files(self):
        self.assertEqual(await (await self.client.get('/')).text(),'<html>UCReg</html>')
        self.assertEqual(await (await self.client.get('/admin/')).text(),'admin page')
        response=await self.client.get('/image.png',headers={'Range':'bytes=2-4'})
        self.assertEqual(response.status,206)
        self.assertEqual(await response.read(),b'345')
        for path in ('/api/old.php','/escape.html','/private.html','/api/unknown.php'):
            self.assertEqual((await self.client.get(path)).status,404)
        response=await self.client.post('/api/unknown.php',json={})
        self.assertEqual(response.status,404)
        self.assertNotIn('private',await response.text())

    async def test_login_rate_limit_and_expiration(self):
        csrf=await self.login()
        with self.registry.transaction() as db:
            db.execute('UPDATE sessions SET expires=0')
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,401)
        for _ in range(9):
            self.assertEqual((await self.client.post('/api/v1/auth/login',json={})).status,400)
        self.assertEqual((await self.client.post('/api/v1/auth/login',json={})).status,429)


class UCRegStagingAccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from unittest.mock import AsyncMock
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.registry=Registry.initialize(self.root/'staging.sqlite3','admin@example.test','local admin password')
        self.site=self.root/'site'; self.site.mkdir()
        (self.site/'index.html').write_text('fixture')
        self.origin='https://stage.example.test'
        self.headers={'Host':'stage.example.test','Origin':self.origin}
        self.provider_patch=patch.dict(os.environ,{'CINTER_AUTH_GOOGLE_CLIENT_ID':'fixture-client','CINTER_AUTH_GOOGLE_CLIENT_SECRET':'fixture-secret',
            'CINTER_AUTH_STEAM_ENABLED':'1','CINTER_AUTH_MICROSOFT_CLIENT_ID':'fixture-ms','CINTER_AUTH_MICROSOFT_CLIENT_SECRET':'fixture-ms-secret',
            'CINTER_AUTH_DISCORD_CLIENT_ID':'fixture-discord','CINTER_AUTH_DISCORD_CLIENT_SECRET':'fixture-discord-secret',
            'CINTER_AUTH_APPLE_CLIENT_ID':'fixture-apple','CINTER_AUTH_APPLE_CLIENT_SECRET':'fixture-apple-secret',
            'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32})
        self.provider_patch.start();self.addCleanup(self.provider_patch.stop)
        self.client=TestClient(TestServer(LocalAPI(self.registry,self.site,origin=self.origin).app()))
        await self.client.start_server(); self.addAsyncCleanup(self.client.close)
        self.session_cookie=''; self.csrf=''

    async def request(self,method,path,body=None,*,cookie=None,origin=True,**headers):
        h={'Host':'stage.example.test',**headers}
        if origin: h['Origin']=self.origin
        if cookie is None: cookie=self.session_cookie
        if cookie: h['Cookie']=cookie
        return await self.client.request(method,path,headers=h,json=body,allow_redirects=False)

    async def login(self,email='admin@example.test',password='local admin password'):
        response=await self.request('POST','/api/v1/auth/login',{'email':email,'password':password},cookie='')
        self.assertEqual(response.status,200,await response.text())
        self.assertTrue(response.cookies[COOKIE]['secure']); self.assertTrue(response.cookies[COOKIE]['httponly'])
        self.assertEqual(response.cookies[COOKIE]['samesite'],'Lax')
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.session_cookie=COOKIE+'='+response.cookies[COOKIE].value
        self.csrf=(await response.json())['csrf_token']
        return await (await self.request('GET','/api/v1/accounts/me')).json()

    async def start(self,mode,provider='google',password='local admin password'):
        from urllib.parse import urlsplit,parse_qs
        from cf.hosted.federation import FLOW_COOKIE
        response=await self.request('POST','/api/v1/auth/start',{'provider':provider,'mode':mode,'current_password':password},**{'X-CSRF-Token':self.csrf})
        self.assertEqual(response.status,200,await response.text())
        url=(await response.json())['url']; query=parse_qs(urlsplit(url).query)
        self.assertNotIn('fixture-secret',url)
        self.assertTrue(response.cookies[FLOW_COOKIE]['secure'])
        if mode == 'link':
            self.assertEqual(response.cookies[COOKIE].value,self.session_cookie.split('=',1)[1])
            self.assertTrue(response.cookies[COOKIE]['secure'])
            self.assertTrue(response.cookies[COOKIE]['httponly'])
            self.assertEqual(response.cookies[COOKIE]['samesite'],'Lax')
        else:
            self.assertNotIn(COOKIE,response.cookies)
        flow=FLOW_COOKIE+'='+response.cookies[FLOW_COOKIE].value
        if provider=='steam': state=parse_qs(urlsplit(query['openid.return_to'][0]).query)['state'][0]
        else: state=query['state'][0]
        if mode == 'link' and provider in ('microsoft','google'):
            self.assertEqual(query.get('prompt'), ['select_account'])
        return state,flow,query

    async def test_secure_origin_and_password_change(self):
        from cf.hosted.federation import PROVIDERS
        self.assertEqual((await self.client.get('/api/v1/accounts/me')).status,403)
        self.assertEqual((await self.request('POST','/api/v1/auth/login',{'email':'admin@example.test','password':'local admin password'},origin=False)).status,403)
        response=await self.request('GET','/api/v1/auth/providers')
        self.assertEqual(set((await response.json())['providers']),set(PROVIDERS))
        me=await self.login(); old=self.session_cookie
        self.assertEqual((await self.request('POST','/api/v1/auth/password',{'current_password':'wrong','new_password':'new secure password'},**{'X-CSRF-Token':self.csrf})).status,401)
        self.assertEqual((await self.request('POST','/api/v1/auth/password',{'current_password':'local admin password','new_password':'new secure password'})).status,403)
        self.assertEqual((await self.request('POST','/api/v1/auth/password',{'current_password':'local admin password','new_password':'new secure password'},**{'X-CSRF-Token':self.csrf})).status,200)
        self.assertEqual((await self.request('GET','/api/v1/accounts/me',cookie=old)).status,401)
        self.assertEqual((await self.login(password='new secure password'))['cinterforge_id'],me['cinterforge_id'])

    async def test_discord_public_client_oauth(self):
        from cf.hosted.federation import Federation
        import base64
        app = '123456789012345678'
        subject = '234567890123456789'
        expected_challenge = ''
        async def provider_http(method,url,*,data=None,headers=None):
            if method == 'POST':
                self.assertEqual(url,'https://discord.com/api/oauth2/token')
                self.assertEqual(data['client_id'],app)
                self.assertEqual(data['redirect_uri'],self.origin+'/api/v1/auth/callback/discord')
                self.assertEqual(data['grant_type'],'authorization_code')
                self.assertNotIn('client_secret',data)
                challenge=base64.urlsafe_b64encode(hashlib.sha256(data['code_verifier'].encode()).digest()).decode().rstrip('=')
                self.assertEqual(challenge,expected_challenge)
                return 200,json.dumps({'access_token':'fixture-access','token_type':'Bearer'}).encode()
            self.assertEqual(url,'https://discord.com/api/users/@me')
            self.assertEqual(headers,{'Authorization':'Bearer fixture-access'})
            return 200,json.dumps({'id':subject,'username':'FixtureDiscord','discriminator':'0'}).encode()
        with patch.dict(os.environ,{'CINTER_AUTH_DISCORD_CLIENT_ID':app,'CINTER_AUTH_DISCORD_CLIENT_SECRET':''}), \
                patch.object(Federation,'native_http',staticmethod(provider_http)):
            self.client=TestClient(TestServer(LocalAPI(self.registry,self.site,origin=self.origin).app()))
        await self.client.start_server(); self.addAsyncCleanup(self.client.close)
        self.assertIn('discord',(await (await self.request('GET','/api/v1/auth/providers')).json())['providers'])
        async def authorize(mode):
            nonlocal expected_challenge
            state,flow,params=await self.start(mode,provider='discord')
            self.assertEqual(params['client_id'],[app])
            self.assertEqual(params['code_challenge_method'],['S256'])
            expected_challenge=params['code_challenge'][0]
            result=await self.request('GET','/api/v1/auth/callback/discord?code=proof&state='+state,
                                      cookie='; '.join(filter(None,(self.session_cookie,flow))),origin=False)
            self.assertEqual(result.status,303,await result.text())
            if mode == 'login':
                self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
            me=await (await self.request('GET','/api/v1/accounts/me')).json()
            self.csrf=me['csrf_token']
            self.assertIn('discord',me['connected_providers'])
            return me
        async def logout():
            self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':self.csrf})).status,200)
            self.session_cookie='';self.csrf=''
        member=await authorize('login')
        self.assertEqual(member['entitlements'],[])
        await logout()
        self.assertEqual((await authorize('login'))['cinterforge_id'],member['cinterforge_id'])
        await logout()
        admin=await self.login()
        subject='345678901234567890'
        self.assertEqual((await authorize('link'))['cinterforge_id'],admin['cinterforge_id'])

    async def test_cloudflare_account_oauth(self):
        from cf.hosted.federation import Federation, FederationCore, LOCAL_ORIGIN, RELAY_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        import base64
        client_id, user_id = 'a'*32, 'b'*32
        scopes = 'user-details.read account-settings.read'
        grant = {'access_token':'fixture-access','token_type':'Bearer','scope':scopes}
        user = {'id':user_id,'first_name':'Fixture','last_name':'Person','email':'cloudflare@example.test'}
        envelope = {'success':True,'result':user}
        accounts = {'success':True,'result':[{'id':'c'*32,'name':'Not a user identity'}]}
        expected_uri = self.origin+'/api/v1/auth/callback/cloudflare'
        expected_challenge = None
        calls = []
        async def provider_http(method,url,*,data=None,headers=None):
            calls.append((method,url))
            if method == 'POST':
                self.assertEqual(url,'https://dash.cloudflare.com/oauth2/token')
                self.assertEqual(data['client_id'],client_id)
                self.assertEqual(data['redirect_uri'],expected_uri)
                self.assertEqual(data['grant_type'],'authorization_code')
                self.assertNotIn('client_secret',data)
                if expected_challenge:
                    challenge = base64.urlsafe_b64encode(hashlib.sha256(data['code_verifier'].encode()).digest()).decode().rstrip('=')
                    self.assertEqual(challenge,expected_challenge)
                return 200,json.dumps(grant).encode()
            self.assertEqual(headers,{'Authorization':'Bearer fixture-access'})
            if url == 'https://api.cloudflare.com/client/v4/user':
                return 200,json.dumps(envelope).encode()
            self.assertEqual(url,'https://api.cloudflare.com/client/v4/accounts?per_page=1')
            return 200,json.dumps(accounts).encode()
        # Use the real reference HTTP routes and account ledger; substitute
        # only the external provider HTTPS boundary, not identity verification.
        with patch.object(Federation,'native_http',staticmethod(provider_http)):
            self.client=TestClient(TestServer(LocalAPI(self.registry,self.site,origin=self.origin).app()))
        await self.client.start_server(); self.addAsyncCleanup(self.client.close)
        me=await self.login()
        legacy=hashlib.sha256(('https://old.cloudflareaccess.com/cdn-cgi/access/sso/oidc/client\0'+user_id).encode()).hexdigest()
        self.registry.apply(lambda db: db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)',
            ('cloudflare',legacy,me['cinterforge_id'])))
        state,flow,params=await self.start('link',provider='cloudflare')
        self.assertEqual(params['client_id'],[client_id])
        self.assertEqual(params['redirect_uri'],[expected_uri])
        self.assertEqual(params['scope'],[scopes])
        self.assertEqual(params['response_type'],['code'])
        self.assertEqual(params['code_challenge_method'],['S256'])
        self.assertNotIn('nonce',params)
        expected_challenge=params['code_challenge'][0]
        callback='/api/v1/auth/callback/cloudflare?code=proof&state='+state
        cookies=self.session_cookie+'; '+flow
        self.assertEqual((await self.request('GET',callback,cookie=self.session_cookie,origin=False)).status,401)
        self.assertFalse(calls)
        result=await self.request('GET',callback,cookie=cookies,origin=False)
        self.assertEqual(result.status,303,await result.text())
        self.assertEqual(len(calls),3)
        self.assertEqual((await self.request('GET',callback,cookie=cookies,origin=False)).status,401)
        self.assertEqual(len(calls),3)
        linked=await (await self.request('GET','/api/v1/accounts/me')).json()
        self.assertEqual(linked['cinterforge_id'],me['cinterforge_id'])
        self.assertEqual(linked['entitlements'],me['entitlements'])
        identity=next(i for i in linked['connected_identities'] if i['name']=='Fixture Person')
        self.assertEqual(identity['email'],'cloudflare@example.test')
        subject=hashlib.sha256(('https://dash.cloudflare.com\0'+user_id).encode()).hexdigest()
        self.assertNotEqual(subject,legacy)
        self.assertEqual(self.registry.apply(lambda db: {row[0] for row in db.execute(
            "SELECT subject FROM linked_identities WHERE provider='cloudflare'")}),{subject,legacy})
        self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':self.csrf})).status,200)
        self.session_cookie=''; self.csrf=''
        state,flow,params=await self.start('login',provider='cloudflare')
        expected_challenge=params['code_challenge'][0]
        result=await self.request('GET','/api/v1/auth/callback/cloudflare?code=proof&state='+state,cookie=flow,origin=False)
        self.assertEqual(result.status,303,await result.text())
        self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
        returned=await (await self.request('GET','/api/v1/accounts/me')).json()
        self.assertEqual(returned['cinterforge_id'],me['cinterforge_id'])
        self.assertEqual(returned['entitlements'],me['entitlements'])
        # Required scopes and authenticated stable user ID, never account ID,
        # email, a failed envelope or an unverified token claim.
        expected_challenge=None
        settings={'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':client_id}
        expected_uri=RELAY_ORIGIN+'cloudflare'
        local=FederationCore(self.registry.apply,LOCAL_ORIGIN,settings,provider_http)
        self.assertEqual(local.config['cloudflare'],(client_id,''))
        self.assertEqual(await local.verified_identity('cloudflare','proof','verifier'),
                         VerifiedIdentity(subject,'Fixture Person','cloudflare@example.test'))
        self.assertNotIn('cloudflare',FederationCore(self.registry.apply,'http://127.0.0.1:20380',settings,provider_http).config)
        for obj,key,bad,status in [(grant,'token_type','Basic',401),(grant,'scope','user-details.read',403),
                                   (envelope,'success',False,401),(user,'id','',401),(accounts,'success',False,403)]:
            old=obj[key]; obj[key]=bad
            with self.assertRaises(RegistryError) as error:
                await local.verified_identity('cloudflare','proof','verifier')
            self.assertEqual(error.exception.status,status)
            obj[key]=old

    async def test_link_login_conflicts_state_and_replay(self):
        from cf.hosted.federation import Federation
        from unittest.mock import AsyncMock
        me=await self.login()
        # Recent sign-in suffices, but an explicit wrong password is rejected;
        # CSRF and account/session binding remain mandatory.
        self.assertFalse((await (await self.request('GET','/api/v1/auth/providers')).json())['link_confirmation_required'])
        body={'provider':'google','mode':'link'}
        headers={'X-CSRF-Token':self.csrf}
        self.assertEqual((await self.request('POST','/api/v1/auth/start',body,**headers)).status,200)
        with self.registry.transaction() as db:
            db.execute('UPDATE sessions SET federation_confirmed_at=0')
        self.assertTrue((await (await self.request('GET','/api/v1/auth/providers')).json())['link_confirmation_required'])
        self.assertEqual((await self.request('POST','/api/v1/auth/start',body,**headers)).status,428)
        self.assertEqual((await self.request('POST','/api/v1/auth/start',{**body,'current_password':'wrong'},**headers)).status,401)
        self.assertEqual((await self.request('POST','/api/v1/auth/start',{**body,'current_password':'local admin password'},**headers)).status,200)
        self.assertFalse((await (await self.request('GET','/api/v1/auth/providers')).json())['link_confirmation_required'])
        self.assertEqual((await self.request('POST','/api/v1/auth/start',{'provider':'microsoft','mode':'link'},**headers)).status,200)
        # Anonymous login cannot replace an already authenticated account.
        for body,csrf,expected in [({'provider':'google','mode':'link','current_password':'wrong'},self.csrf,401),
             ({'provider':'google','mode':'link','current_password':'local admin password'},'',403),
             ({'provider':'google','mode':'login'},self.csrf,409)]:
            self.assertEqual((await self.request('POST','/api/v1/auth/start',body,**{'X-CSRF-Token':csrf})).status,expected)
        _,_,microsoft=await self.start('link',provider='microsoft')
        self.assertEqual(microsoft['prompt'],['select_account'])
        self.assertEqual(microsoft['redirect_uri'],[self.origin+'/api/v1/auth/callback/microsoft'])
        self.assertIn('https://graph.microsoft.com/User.Read',microsoft['scope'][0].split())
        # Exercise the actual Microsoft UserInfo exchange, substituting only
        # provider HTTP. A sign-in name must not hide a returned display name.
        from cf.hosted.federation import FederationCore
        async def microsoft_http(method,url,*,data=None,headers=None):
            if method == 'POST':
                self.assertEqual(url,'https://login.microsoftonline.com/common/oauth2/v2.0/token')
                return 200,b'{"access_token":"fixture-access"}'
            self.assertEqual(url,'https://graph.microsoft.com/oidc/userinfo')
            self.assertEqual(headers,{'Authorization':'Bearer fixture-access'})
            return 200,json.dumps({'sub':'ms-subject','name':'Fixture Person',
                'preferred_username':'sign-in@example.test','email':'sign-in@example.test'}).encode()
        core=FederationCore(self.registry.apply,self.origin,dict(os.environ),microsoft_http)
        self.assertEqual(await core.verified_identity('microsoft','fixture-code','fixture-verifier'),
                         VerifiedIdentity('ms-subject','Fixture Person','sign-in@example.test'))
        # Missing OIDC names must trigger Graph automatically while retaining
        # the already verified OIDC subject, not Graph's unrelated object ID.
        async def microsoft_missing_name_http(method,url,*,data=None,headers=None):
            if method == 'POST':
                return 200,b'{"access_token":"fixture-access"}'
            self.assertEqual(headers,{'Authorization':'Bearer fixture-access'})
            if url == 'https://graph.microsoft.com/oidc/userinfo':
                return 200,b'{"sub":"ms-subject","name":"sign-in@example.test","email":"sign-in@example.test"}'
            self.assertEqual(url,'https://graph.microsoft.com/v1.0/me?$select=displayName,givenName,surname')
            return 200,b'{"id":"different-object-id","displayName":"Graph Persona"}'
        core.request_http = microsoft_missing_name_http
        self.assertEqual(await core.verified_identity('microsoft','fixture-code','fixture-verifier'),
                         VerifiedIdentity('ms-subject','Graph Persona','sign-in@example.test'))
        from cf.hosted.federation import profile_identity
        self.assertEqual(profile_identity('microsoft','ms-subject',{'given_name':'Fixture','family_name':'Person','preferred_username':'sign-in@example.test'}).name,'Fixture Person')
        self.assertEqual(profile_identity('microsoft','ms-subject',{'preferred_username':'sign-in@example.test'}).name,'')
        state,flow,query=await self.start('link')
        self.assertEqual(query['code_challenge_method'],['S256'])
        callback='/api/v1/auth/callback/google?code=provider-proof&state='+state
        cookie=self.session_cookie+'; '+flow
        with patch.object(Federation,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity('verified-user','Verified Person','person@example.test')) as verify:
            self.assertEqual((await self.request('GET',callback,cookie=self.session_cookie,origin=False)).status,401)
            self.assertEqual((await self.request('GET',callback.replace('/google?','/discord?'),cookie=cookie,origin=False)).status,401)
            self.assertEqual((await self.request('GET',callback,cookie=cookie,origin=False,**{'Sec-Fetch-Site':'cross-site'})).status,303)
            self.assertEqual((await self.request('GET',callback,cookie=cookie,origin=False)).status,401)
            self.assertEqual(verify.await_count,1)
            linked = await (await self.request('GET','/api/v1/accounts/me')).json()
            self.assertEqual(linked['connected_providers'],['google'])
            self.assertEqual(linked['connected_identities'][0]['name'],'Verified Person')
            self.assertEqual(linked['connected_identities'][0]['email'],'person@example.test')
            # Missing optional claims on reauthorization do not erase a known name.
            verify.return_value=VerifiedIdentity('verified-user')
            state,flow,_=await self.start('link')
            cb='/api/v1/auth/callback/google?code=proof&state='+state
            self.assertEqual((await self.request('GET',cb,cookie=self.session_cookie+'; '+flow,origin=False)).status,303)
            refreshed=await (await self.request('GET','/api/v1/accounts/me')).json()
            self.assertEqual(refreshed['connected_identities'],linked['connected_identities'])
            # Create a different account and attempt to attach the same subject.
            new=await self.request('POST','/api/v1/admin/users',{'action':'create','email':'second@example.test','password':'second user password','role':'member','is_active':1},**{'X-CSRF-Token':self.csrf})
            self.assertEqual(new.status,200,await new.text())
            second=await self.login('second@example.test','second user password')
            state,flow,_=await self.start('link',password='second user password')
            cb='/api/v1/auth/callback/google?code=proof&state='+state
            self.assertEqual((await self.request('GET',cb,cookie=self.session_cookie+'; '+flow,origin=False)).status,409)
            # Logout, then use linked identity from the other client session.
            self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':self.csrf})).status,200)
            self.session_cookie='';self.csrf=''
            state,flow,_=await self.start('login')
            cb='/api/v1/auth/callback/google?code=proof&state='+state
            result=await self.request('GET',cb,cookie=flow,origin=False)
            self.assertEqual(result.status,303,await result.text())
            self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
            linked=await (await self.request('GET','/api/v1/accounts/me')).json()
            self.assertEqual(linked['cinterforge_id'],me['cinterforge_id'])
            self.assertNotEqual(linked['cinterforge_id'],second['cinterforge_id'])

    async def test_admin_recovery_preserves_ownership_and_revokes_access(self):
        await self.login(); admin_cookie=self.session_cookie; admin_csrf=self.csrf
        result=await self.request('POST','/api/v1/admin/users',{'action':'create','email':'recover@example.test','password':'original password','role':'member','is_active':1},**{'X-CSRF-Token':admin_csrf})
        self.assertEqual(result.status,200,await result.text())
        member=await self.login('recover@example.test','original password')
        member_cookie=self.session_cookie; member_csrf=self.csrf
        with self.registry.transaction() as db:
            uid=db.execute('SELECT id FROM users WHERE email=?',('recover@example.test',)).fetchone()[0]
            account=member['cinterforge_id']
            db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)',('google','recovery-fixture',account))
        grant=await self.request('POST','/api/v1/admin/licenses',{'action':'grant','id':uid,'sku':'code','reason':'fixture'},cookie=admin_cookie,**{'X-CSRF-Token':admin_csrf})
        self.assertEqual(grant.status,200,await grant.text())
        data={'id':uid,'reason':'verified claimant','current_password':'local admin password','new_password':'recovered password'}
        self.assertEqual((await self.request('POST','/api/v1/admin/recovery',data,**{'X-CSRF-Token':member_csrf})).status,403)
        result=await self.request('POST','/api/v1/admin/recovery',data,cookie=admin_cookie,**{'X-CSRF-Token':admin_csrf})
        self.assertEqual(result.status,200,await result.text())
        self.assertEqual((await result.json())['identities_revoked'],1)
        self.assertEqual((await self.request('GET','/api/v1/accounts/me',cookie=member_cookie)).status,401)
        recovered=await self.login('recover@example.test','recovered password')
        self.assertEqual(recovered['cinterforge_id'],account)
        self.assertIn('code',recovered['entitlements'])
        self.assertEqual(recovered['connected_providers'],[])
        with self.registry.transaction() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM account_recoveries').fetchone()[0],1)

    async def provider_login(self, provider):
        state,flow,_=await self.start('login',provider=provider)
        cb=f'/api/v1/auth/callback/{provider}?code=proof&state='+state
        response=await self.request('GET',cb,cookie=flow,origin=False)
        return response,cb,flow

    async def test_first_provider_login_enrolls_member_and_returns_same_account(self):
        from cf.hosted.federation import Federation, PROVIDERS
        from unittest.mock import AsyncMock
        # Even a provider reporting the existing administrator's email must
        # receive a separate member account, never administrative grants.
        codes=set()
        for provider in PROVIDERS:
            with self.subTest(provider=provider), \
                    patch.object(Federation,'verified_identity',new_callable=AsyncMock,
                                 return_value=VerifiedIdentity('fixture-subject','Provider Person','admin@example.test')), \
                    patch.object(Federation,'steam_subject',new_callable=AsyncMock,return_value='76561198000000000'), \
                    patch.object(Federation,'steam_identity',new_callable=AsyncMock,
                                 return_value=VerifiedIdentity('76561198000000000','Steam Person')):
                result,callback,flow=await self.provider_login(provider)
                self.assertEqual(result.status,303,await result.text())
                self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
                me=await (await self.request('GET','/api/v1/accounts/me')).json()
                self.csrf=me['csrf_token']
                self.assertRegex(me['cinterforge_id'],r'^[A-Z][A-Z0-9]{5}$')
                self.assertNotIn(me['cinterforge_id'],codes)
                codes.add(me['cinterforge_id'])
                self.assertEqual(me['role'],'member')
                self.assertEqual(me['email'],'')
                self.assertFalse(me['password_configured'])
                self.assertEqual(me['entitlements'],[])
                self.assertEqual(me['connected_providers'],[provider])
                self.assertEqual((await self.request('GET',callback,cookie=flow,origin=False)).status,401)
                unlink={k:me['connected_identities'][0][k] for k in ('provider','reference')}
                self.assertEqual((await self.request('POST','/api/v1/accounts/identities/unlink',unlink,**{'X-CSRF-Token':self.csrf})).status,409)
                self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':self.csrf})).status,200)
                self.session_cookie=''; self.csrf=''
                result,_,_=await self.provider_login(provider)
                self.assertEqual(result.status,303,await result.text())
                self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
                returned=await (await self.request('GET','/api/v1/accounts/me')).json()
                self.assertEqual(returned['cinterforge_id'],me['cinterforge_id'])
                self.assertEqual(returned['connected_identities'],me['connected_identities'])
                self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':returned['csrf_token']})).status,200)
                self.session_cookie=''; self.csrf=''
        with self.registry.transaction() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1+len(PROVIDERS))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users WHERE password_hash='' AND email LIKE '%@accounts.invalid'").fetchone()[0],len(PROVIDERS))

    async def test_provider_only_link_recent_signin_and_recovery(self):
        from cf.hosted.federation import Federation
        from unittest.mock import AsyncMock
        with patch.object(Federation,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity('new-user','New User')):
            result,_,_=await self.provider_login('cloudflare')
            self.assertEqual(result.status,303,await result.text())
            self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
            me=await (await self.request('GET','/api/v1/accounts/me')).json()
            self.csrf=me['csrf_token']
            with self.registry.transaction() as db:
                db.execute('UPDATE sessions SET federation_confirmed_at=0')
            headers={'X-CSRF-Token':self.csrf}
            response=await self.request('POST','/api/v1/auth/start',{'provider':'discord','mode':'link'},**headers)
            self.assertEqual(response.status,428)
            self.assertIn('Sign out and sign in again',await response.text())
            self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**headers)).status,200)
            self.session_cookie='';self.csrf=''
            result,_,_=await self.provider_login('cloudflare')
            self.assertEqual(result.status,303,await result.text())
            self.session_cookie=COOKIE+'='+result.cookies[COOKIE].value
            self.csrf=(await (await self.request('GET','/api/v1/accounts/me')).json())['csrf_token']
            state,flow,_=await self.start('link',provider='discord',password='')
            result=await self.request('GET','/api/v1/auth/callback/discord?code=proof&state='+state,cookie=self.session_cookie+'; '+flow,origin=False)
            self.assertEqual(result.status,303,await result.text())
            linked=await (await self.request('GET','/api/v1/accounts/me')).json()
            self.assertEqual(linked['cinterforge_id'],me['cinterforge_id'])
            self.assertEqual(linked['connected_providers'],['cloudflare','discord'])
            unlink={k:linked['connected_identities'][0][k] for k in ('provider','reference')}
            self.assertEqual((await self.request('POST','/api/v1/accounts/identities/unlink',unlink,**{'X-CSRF-Token':self.csrf})).status,200)
            self.assertEqual((await self.request('POST','/api/v1/auth/logout',{},**{'X-CSRF-Token':self.csrf})).status,200)
            self.session_cookie='';self.csrf=''
            with self.registry.transaction() as db:
                db.execute('UPDATE users SET is_active=0 WHERE id=?',(me['id'],))
            result,_,_=await self.provider_login('discord')
            self.assertEqual(result.status,403)
            with self.registry.transaction() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
                db.execute('UPDATE users SET is_active=1 WHERE id=?',(me['id'],))
            await self.login()
            recovery={'id':me['id'],'reason':'independently verified claimant','current_password':'local admin password','new_password':'new recovered password'}
            headers={'X-CSRF-Token':self.csrf}
            self.assertEqual((await self.request('POST','/api/v1/admin/recovery',recovery,**headers)).status,400)
            self.assertEqual((await self.request('POST','/api/v1/admin/recovery',{**recovery,'email':'admin@example.test'},**headers)).status,409)
            self.assertEqual((await self.request('POST','/api/v1/admin/recovery',{**recovery,'email':'recovered@example.test'},**headers)).status,200)
            recovered=await self.login('recovered@example.test','new recovered password')
            self.assertEqual(recovered['cinterforge_id'],me['cinterforge_id'])
            self.assertTrue(recovered['password_configured'])
            self.assertEqual(recovered['connected_providers'],[])


class UCRegStagingDeliveryTests(unittest.TestCase):
    """Reference tests of the actual staging route and deployment producers."""
    def test_webapp_lifecycle_imports_shared_owner_on_first_invocation(self):
        import subprocess, sys, tomllib
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root = Path(__file__).resolve().parents[3]
        # Hugo coerces environment overrides using the declared config type.
        # An undeclared flag can become the nonempty string "false", which
        # is truthy in every authored template that uses it as a condition.
        with (root / 'CinterForgeWebApp/config/_default/params.toml').open('rb') as stream:
            params = tomllib.load(stream)
        for flag in ('accountGateway', 'privateStaging', 'publicProduction'):
            self.assertIs(params.get(flag), False, flag)
        scratch = root / 'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        # Isolated interpreter: importing this Server test module must not
        # accidentally make ServerSDK available to the WebApp entrypoint.
        # Substitute only external producers; run the real dispatcher, browser
        # build, scratch ownership and output replacement in a fresh process.
        harness = r"""
import runpy, sys
from pathlib import Path
from unittest.mock import patch
launcher, builds, verb, target = sys.argv[1:]
main = runpy.run_path(launcher)['main']
builds = Path(builds)
restricted = builds / 'Restricted'
site = (builds / 'Applications/UCReg' / target.capitalize() if target in ('staging','production') else restricted) / 'Site'
site.mkdir(parents=True)
(site / 'old.html').write_text('previous')
phases = []
def hugo(*args, **kwargs):
    assert '--baseURL' in args
    assert args[args.index('--baseURL') + 1] == ({'staging':'https://staging.ucreg.io/','production':'https://ucreg.io/'}.get(target,'http://localhost:20380/'))
    env = kwargs['env']
    assert env['HUGO_PARAMS_ACCOUNTGATEWAY'] == 'true'
    assert env['HUGO_PARAMS_PRIVATESTAGING'] == ('true' if target == 'staging' else 'false')
    assert env['HUGO_PARAMS_PUBLICPRODUCTION'] == ('true' if target == 'production' else 'false')
    candidate = Path(args[args.index('--destination') + 1])
    candidate.mkdir()
    (candidate / 'index.html').write_text('candidate')
def runtime(python, *args, **kwargs):
    if args[0] == '-m':
        assert args[1] == 'cf.hosted.staging_publish'
        assert ('--production' in args) == (target == 'production')
        phases.append(args[2])
    else:
        assert Path(args[0]).name == 'stage_browser.py'
        assert ('--private-staging' in args) == (target in ('staging','production'))
        assert Path(args[args.index('--site') + 1], 'index.html').is_file()
        phases.append('browser')
assert 'ServerSDK' not in sys.modules
sys.argv = [launcher, verb, target]
with patch.dict(main.__globals__, BUILDS=builds, RESTRICTED=restricted,
                setup=lambda **kwargs: None, require_environment=lambda **kwargs: 'python',
                prepare_local=lambda: 'python', hugo_tool=lambda: 'hugo',
                execute=hugo, runtime_execute=runtime):
    main()
assert phases == ({'all': ['setup', 'build', 'browser', 'record_build', 'stage', 'test'],
                   'build': ['build', 'browser', 'record_build']}[verb] if target in ('staging','production') else ['browser']), phases
assert (site / 'index.html').read_text() == 'candidate'
assert not (site / 'old.html').exists()
assert not list(site.parent.glob('WebApp-*'))
from ServerSDK.Common.Hosting import filesystem
assert Path(filesystem.__file__).resolve().is_relative_to(Path(launcher).parent.parent / 'CinterForgeServer')
"""
        for verb, target in (('all', 'staging'), ('build', 'staging'), ('all','production'), ('build', 'local')):
            with self.subTest(verb=verb, target=target), generated_scratch(dir=scratch, prefix='WebAppLifecycle-') as folder:
                result = subprocess.run([sys.executable, '-I', '-B', '-c', harness,
                    str(root / 'CinterForgeWebApp/Cinter'), folder, verb, target],
                    cwd=root / 'CinterForgeWebApp', capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_staging_setup_reconciles_existing_code_output(self):
        import sys
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root = Path(__file__).resolve().parents[3]
        scratch = root / 'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        launcher = runpy.run_path(str(root / 'CinterForgeWebApp/Cinter'))
        setup = launcher['setup']
        with generated_scratch(dir=scratch, prefix='CodeSetup-') as folder:
            workspace = Path(folder)
            web = workspace / 'CinterForgeWebApp'
            web.mkdir()
            builds = workspace / 'Builds'
            with patch.dict(setup.__globals__, ROOT=web, BUILDS=builds,
                            execute=lambda *a, **k: None,
                            hugo_tool=lambda: 'hugo',
                            require_environment=lambda: 'python',
                            prepare_local=lambda: 'python',
                            runtime_execute=lambda *a, **k: None), \
                    patch.object(sys, 'path', [str(root / 'CinterForgeWebApp/tools'), *sys.path]):
                from web_lifecycle import code
                with patch.object(code, 'valid', return_value=True), patch.object(code, 'setup') as reconcile:
                    with self.assertRaisesRegex(RuntimeError, 'current CinterForgeCode source checkout'):
                        setup(staging=True)
                    reconcile.assert_not_called()
                    (workspace / 'CinterForgeCode').mkdir()
                    setup(staging=True)
                    reconcile.assert_called_once_with(workspace, builds)
                    reconcile.reset_mock()
                    setup()
                    reconcile.assert_not_called()

    def test_code_owner_keeps_compiled_patch_inputs_readable(self):
        import sys
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root = Path(__file__).resolve().parents[3]
        scratch = root / 'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        with patch.object(sys, 'path', [str(root / 'CinterForgeTerminal'), *sys.path]):
            from host.codeoss import producer
        with generated_scratch(dir=scratch, prefix='CodeBundle-') as folder:
            source = Path(folder)
            font = source / 'node_modules/@vscode/codicons/dist/codicon.ttf'
            font.parent.mkdir(parents=True)
            font.write_bytes(b'font fixture')
            builder = source / 'build/next/index.ts'
            builder.parent.mkdir(parents=True)
            builder.write_text('// substituted external compiler')
            commands = []
            def external(command, **kwargs):
                commands.append(command)
                if command[1] == str(builder):
                    output = source / 'out-vscode-reh-web'
                    workbench = output / 'vs/code/browser/workbench'
                    workbench.mkdir(parents=True)
                    (workbench / 'workbench.html').write_text('<html></html>')
                    (workbench / 'workbench.js').write_text('const fixture = true;')
                    (output / 'nls.messages.js').write_text('const nls = [];')
            with patch.object(producer, '_code_tools', return_value=(Path('node'), ['pnpm'], {}, 'fixture')), \
                    patch.object(producer, '_run_checked', side_effect=external):
                producer._build_web(source)
            self.assertEqual(commands[0], ['node', str(builder), 'bundle', '--nls',
                                           '--target', 'server-web', '--out', 'out-vscode-reh-web'])
            self.assertEqual(commands[1], ['pnpm', 'run', 'gulp', 'compile-extensions-build'])

    def test_code_owner_compacts_only_after_real_worker_patches(self):
        import sys
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root = Path(__file__).resolve().parents[3]
        with patch.object(sys, 'path', [str(root / 'CinterForgeTerminal'), *sys.path]):
            from host.codeoss import producer
        scratch = root / 'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        with generated_scratch(dir=scratch, prefix='CodeWorkerOrder-') as folder:
            source, web = Path(folder) / 'Source', Path(folder) / 'Web'
            (source / 'build').mkdir(parents=True)
            out = web / 'out'
            # Readable compiler-output fixture with both sides of the worker
            # bridge. The actual producer's strict patch code is exercised.
            workbench = web / producer._WORKBENCH_BUNDLES[0]
            host = web / producer._WORKBENCH_BUNDLES[1]
            iframe = out / 'vs/workbench/services/extensions/worker/webWorkerExtensionHostIframe.html'
            for path in (workbench, host, iframe):
                path.parent.mkdir(parents=True, exist_ok=True)
            workbench.write_text('export class WorkerFactory {\n  create(descriptor) {\n    const workerRunnerUrl = this.getWorkerUrl(descriptor);\n    const workerUrlWithNls = getWorkerBootstrapUrl(descriptor.label, workerRunnerUrl, this._getWorkerLoadingFailedErrorMessage(descriptor));\n    try {\n      const worker = createBlobWorker(workerUrlWithNls, { name: descriptor.label, type: "module" });\n      return whenESMWorkerReady(worker).finally(() => URL.revokeObjectURL(workerUrlWithNls));\n    } catch (error) {\n      URL.revokeObjectURL(workerUrlWithNls);\n      throw error;\n    }\n  }\n  async $readExtensionFile(uri) { return uri; }\n}\n')
            host.write_text('export function createNested(bootstrap, options2) {\n    const blob = new Blob([bootstrap], { type: "application/javascript" });\n    const blobUrl = URL.createObjectURL(blob);\n    const channel = new MessageChannel();\n    const id2 = blobUrl;\n    const msg = {\n      type: "_newWorker",\n      id: id2,\n      port: channel.port2,\n      url: blobUrl,\n      options: options2\n    };\n    return msg;\n}\nexport function load(proxy, module2) { return proxy.$readExtensionFile(module2); }\n')
            iframe.write_text("<meta content=\"script-src 'sha256-stale='\"><script>\n\t\t\tconst worker = new Worker(URL.createObjectURL(blob), { name, type: 'module' });\n</script>")
            (out / 'nls.messages.js').write_text('globalThis._VSCODE_NLS_MESSAGES = [];')
            # Exercise the actual renderer against a compact staged inventory.
            html = workbench.with_suffix('.html')
            html.write_text("<html><head><script>const baseUrl = new URL(document.getElementById('vscode-workbench-web-base-url').getAttribute('data-settings'), window.location.origin).toString();\n\t\tglobalThis._VSCODE_FILE_ROOT = baseUrl + '/out/';</script></head></html>")
            extension = web / 'extensions/cinterforge-if'
            extension.mkdir(parents=True)
            languages = ['json', 'jsonc', 'javascript', 'python', 'html', 'inform7', 'inform6', 'zil', 'markdown', 'rivescript']
            (extension / 'package.json').write_text(json.dumps({
                'name': 'cinterforge-if', 'publisher': 'cinterforge',
                'contributes': {'languages': [{'id': x} for x in languages],
                                'grammars': [{'language': x} for x in languages],
                                'themes': [{'uiTheme': 'vs'}, {'uiTheme': 'vs-dark'}]}}))
            calls = []
            def external(command, **kwargs):
                # External esbuild execution is substituted here. Assert its
                # actual inputs were already patched and CSP refreshed.
                calls.append(command)
                self.assertEqual(kwargs['cwd'], source / 'build')
                self.assertEqual(command[-2:], [str(workbench), str(host)])
                self.assertIn('minify: true', command[2])
                self.assertIn("format: 'esm'", command[2])
                text = workbench.read_text()
                self.assertLess(text.index('globalThis.location?.protocol === "file:"'),
                                text.index('const workerUrlWithNls = getWorkerBootstrapUrl'))
                self.assertIn('bootstrap: fileProtocol ? bootstrap : void 0', host.read_text())
                self.assertIn('cinterforgeFileExtensionHostWorker.js', iframe.read_text())
                self.assertNotIn('sha256-stale=', iframe.read_text())
                self.assertTrue(iframe.with_name('cinterforgeFileExtensionHostWorker.js').is_file())
            with patch.object(producer, '_code_tools', return_value=(Path('node'), ['pnpm'], {}, 'fixture')), \
                    patch.object(producer, '_run_checked', side_effect=external), \
                    patch.object(producer, 'validate_codeoss_web') as validate:
                producer._finalize_static_workbench(source, web)
                validate.assert_called_once_with(web)
                self.assertEqual(len(calls), 1)
                # A lost/changed patch anchor must still stop compilation
                # rather than permitting a minified but broken artifact.
                workbench.write_text('export const incompatible = true;')
                html.write_text("<html><head><script>const baseUrl = new URL(document.getElementById('vscode-workbench-web-base-url').getAttribute('data-settings'), window.location.origin).toString();\n\t\tglobalThis._VSCODE_FILE_ROOT = baseUrl + '/out/';</script></head></html>")
                with self.assertRaisesRegex(RuntimeError, 'web-worker bootstrap changed upstream'):
                    producer._finalize_static_workbench(source, web)
                self.assertEqual(len(calls), 1)

    def test_staging_inventory_reports_all_oversized_assets(self):
        from cf.hosted import staging_publish as stage
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        builds = Path(__file__).resolve().parents[3] / 'Builds'
        scratch = builds / 'Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        with generated_scratch(dir=scratch, prefix='AssetSizes-') as folder:
            site = Path(folder)
            for name in ('index.html', 'Code/CinterForge.js', 'Code/Components/SettingsPanel.js',
                         'HostedRuntime/initialize.json', 'HostedRuntime/public-initialize.json', 'terminal-games/index.html'):
                file = site / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('CINTERFORGE_PRIVATE_STAGING = true; data-staging-public' if name == 'index.html' else name)
            workbench = site / 'codeoss/out/vs/code/browser/workbench/workbench.js'
            other = site / 'blockbench/dist/bundle.js'
            for file in (workbench, other):
                file.parent.mkdir(parents=True, exist_ok=True)
                with file.open('wb') as stream:
                    stream.truncate(stage.MAX_ASSET_BYTES + 1)
            with self.assertRaisesRegex(RuntimeError, r'2 staging asset\(s\) exceed') as error:
                stage.site_inventory(site)
            for file in (workbench, other):
                self.assertIn('/' + file.relative_to(site).as_posix(), str(error.exception))
                self.assertEqual(file.stat().st_size, stage.MAX_ASSET_BYTES + 1)
            for file in (workbench, other):
                file.write_bytes(b'valid compact bundle')
            assets, _ = stage.site_inventory(site)
            self.assertIn('/codeoss/out/vs/code/browser/workbench/workbench.js', assets)
            self.assertIn('/blockbench/dist/bundle.js', assets)

    def test_static_route_boundary(self):
        from cf.hosted.cloudflare_account import staging_asset_route, STAGING_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        def route(path,method='GET'): return staging_asset_route(method,STAGING_ORIGIN+path)
        self.assertEqual(route('/?account=1'),('/index.html',True,None))
        self.assertEqual(route('/Code/Components/SettingsPanel.js'),('/Code/Components/SettingsPanel.js',True,None))
        self.assertEqual(route('/terminal-games/index.html'),('/terminal-games/index.html',False,None))
        self.assertEqual(route('/Assets/Images/Stories/sample.jpg'),('/Assets/Images/Stories/sample.jpg',False,None))
        self.assertEqual(route('/codeoss/out/workbench.html'),('/codeoss/out/workbench.html',False,'code'))
        self.assertEqual(route('/api/initialize'),('/HostedRuntime/initialize.json',False,None))
        self.assertEqual(route('/api/universe/initialize'),('/HostedRuntime/public-initialize.json',False,None))
        self.assertEqual(route('/Code/Workspaces/Universe/Universe.html'),('/Code/Workspaces/Universe/Universe.html',False,None))
        self.assertEqual(route('/Assets/3D/Card/Card.gltf'),('/Assets/3D/Card/Card.gltf',False,None))
        self.assertEqual(route('/Code/Workspaces/Forge/Forge.html'),('/Code/Workspaces/Forge/Forge.html',False,None))
        for path in ('/HostedRuntime/public-initialize.json','/api/universe/initialize?x=1'):
            with self.assertRaises(RegistryError): route(path)
        for path in ('/HostedRuntime/initialize.json','/hostedruntime/initialize.json','/bootstrap','/ready','/api/v1/auth/native/claim','/api/not-a-route','/Code/%2e%2e/private','/Code/%252e%252e/private','/Code/a%5cb.js','/Code//a.js','/Code/%00x.js','/private.p8','/Code/file.py','/api/initialize?x=1'):
            with self.subTest(path=path), self.assertRaises(RegistryError): route(path)
        with self.assertRaises(RegistryError): route('/index.html','POST')
        for origin in ('http://staging.ucreg.io','https://staging.ucreg.io.evil.test','https://ucreg.io','https://test.workers.dev'):
            with self.assertRaises(RegistryError): staging_asset_route('GET',origin+'/index.html')

    def test_public_registry_target_only_fixed_archive_and_allowlisted_images(self):
        from cf.hosted.public_registry import (public_registry_target, public_archive_length,
            PUBLIC_REGISTRY_URL, PUBLIC_REGISTRY_LIMIT, public_image_valid)
        from cf.hosted.cloudflare_account import STAGING_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        from urllib.parse import urlencode
        origin = STAGING_ORIGIN
        self.assertEqual(public_registry_target('GET',origin+'/api/universe/public-registry',origin),(PUBLIC_REGISTRY_URL,False))
        self.assertEqual(public_registry_target('HEAD',origin+'/api/universe/public-registry',origin),(PUBLIC_REGISTRY_URL,False))
        url='https://cards.scryfall.io/normal/example.jpg'
        self.assertEqual(public_registry_target('GET',origin+'/api/universe/public-image?'+urlencode({'url':url}),origin),(url,True))
        for bad in ('https://evil.example/a.jpg','http://cards.scryfall.io/a.jpg','https://ucreg.io/private.jpg','https://cards.scryfall.io:443/a.jpg'):
            with self.assertRaises(RegistryError): public_registry_target('GET',origin+'/api/universe/public-image?'+urlencode({'url':bad}),origin)
        for path in ('/api/universe/public-registry?url=evil','/api/universe/public-image?url=x&url=y'):
            with self.assertRaises(RegistryError): public_registry_target('GET',origin+path,origin)
        for value in ('', '0', str(PUBLIC_REGISTRY_LIMIT+1), 'abc'):
            with self.assertRaises(RegistryError): public_archive_length(value)
        self.assertEqual(public_archive_length(str(PUBLIC_REGISTRY_LIMIT)),PUBLIC_REGISTRY_LIMIT)
        self.assertTrue(public_image_valid('image/png',b'\x89PNG\r\n\x1a\n'))
        self.assertFalse(public_image_valid('image/png',b'<html>'))

    def test_production_card_model_dependencies_and_live_boundary(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.cloudflare_account import (staging_asset_route, PRODUCTION_ORIGIN,
            STAGING_ORIGIN, PUBLIC_CARD_ASSETS, LINK_PREVIEW_ASSET)
        web = Path(__file__).resolve().parents[3]/'CinterForgeWebApp/static'
        model_path = PUBLIC_CARD_ASSETS[0]
        model = json.loads((web/model_path.lstrip('/')).read_bytes())
        dependencies = {str(Path(model_path).parent / item['uri'])
                        for item in model['buffers'] + model['images']}
        self.assertEqual(set(PUBLIC_CARD_ASSETS), {model_path} | dependencies)
        for path in PUBLIC_CARD_ASSETS:
            self.assertTrue((web/path.lstrip('/')).is_file(), path)
            for method in ('GET','HEAD'):
                self.assertEqual(staging_asset_route(method,PRODUCTION_ORIGIN+path,origin=PRODUCTION_ORIGIN), (path,True,None))
                self.assertEqual(staging_asset_route(method,STAGING_ORIGIN+path), (path,False,None))
        for path in ('/Assets/3D/Card/Card.bin','/Assets/3D/Card/private.bin','/terminal-games/index.html'):
            self.assertFalse(staging_asset_route('GET',PRODUCTION_ORIGIN+path,origin=PRODUCTION_ORIGIN)[1])
        for origin in (PRODUCTION_ORIGIN,STAGING_ORIGIN):
            self.assertEqual(staging_asset_route('GET',origin+LINK_PREVIEW_ASSET,origin=origin),(LINK_PREVIEW_ASSET,True,None))
        shell = b'<html>fixture</html>'
        payloads = {path:(web/path.lstrip('/')).read_bytes() for path in (*PUBLIC_CARD_ASSETS,LINK_PREVIEW_ASSET)}
        payloads['/index.html'] = shell
        hashes = {path:stage.digest(data) for path,data in payloads.items()}
        headers = {'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':'a'*64}
        from urllib.parse import urlsplit
        def request(url,**kwargs):
            parts=urlsplit(url); path=parts.path
            self.assertEqual(parts.netloc,'ucreg.io')
            if path in ('/api/v1/accounts/me','/terminal-games/index.html'): return 401,headers,b''
            if path in ('/HostedRuntime/initialize.json','/bootstrap'): return 404,headers,b''
            if path in ('/api/universe/public-registry','/api/universe/public-image'): return 400,headers,b''
            return 200,headers,payloads.get('/index.html' if path=='/' else path,b'')
        with patch.object(stage.cloud,'request',side_effect=request) as api:
            stage.verify_live({},hashes,build_sha256='a'*64,production=True)
            requested={urlsplit(c.args[0]).path for c in api.call_args_list}
            self.assertTrue(set(PUBLIC_CARD_ASSETS)<=requested)
        # Reproduce the production publish regression: a current shell can be
        # followed by an old edge Worker denying a newly public preview or model.
        previous = dict(headers, **{'X-CinterForge-Staging-Build':'b'*64})
        for asset in (LINK_PREVIEW_ASSET, '/Assets/3D/Card/card.bin'):
            def propagating(url, **kwargs):
                nonlocal attempts
                if urlsplit(url).path == '/':
                    attempts += 1
                if attempts == 1 and urlsplit(url).path == asset:
                    return 401,previous,b''
                return request(url, **kwargs)
            attempts = 0
            with patch.object(stage.cloud,'request',side_effect=propagating), patch.object(stage.time,'sleep') as sleep:
                stage.verify_live({},hashes,build_sha256='a'*64,production=True)
                self.assertEqual(attempts,2)
                sleep.assert_called_once_with(3)
            for denied_headers in (headers, {'Cache-Control':'private, no-store'}, previous):
                def persistently_denied(url, **kwargs):
                    if urlsplit(url).path == asset:
                        return 401,denied_headers,b''
                    return request(url, **kwargs)
                with patch.object(stage.cloud,'request',side_effect=persistently_denied), patch.object(stage.time,'sleep') as sleep:
                    with self.assertRaisesRegex(RuntimeError,'HTTP 401; expected 200'):
                        stage.verify_live({},hashes,build_sha256='a'*64,production=True)
                    self.assertEqual(sleep.call_count,5 if denied_headers is previous else 0)
        # A missing or modified binary cannot pass Publish even with the correct shell.
        binary='/Assets/3D/Card/card.bin'
        def denied(url,**kwargs):
            if urlsplit(url).path==binary: return 401,headers,b''
            return request(url,**kwargs)
        with patch.object(stage.cloud,'request',side_effect=denied), self.assertRaisesRegex(RuntimeError,'card.bin: HTTP 401'):
            stage.verify_live({},hashes,build_sha256='a'*64,production=True)
        def corrupted(url,**kwargs):
            if urlsplit(url).path==binary: return 200,headers,b'wrong bytes'
            return request(url,**kwargs)
        with patch.object(stage.cloud,'request',side_effect=corrupted), self.assertRaisesRegex(RuntimeError,'card.bin differs'):
            stage.verify_live({},hashes,build_sha256='a'*64,production=True)

    def test_production_admin_email_uses_private_configuration(self):
        from cf.hosted import staging_publish as stage
        values={stage.PRODUCTION_EMAIL:'different-admin@example.test',stage.PRODUCTION_PASSWORD:'private fixture password',
                stage.EMAIL:'staging@example.test',stage.PASSWORD:'staging fixture password'}
        with patch.object(stage,'developer_credentials',return_value=values):
            email,password,settings=stage.private_settings(production=True)
            self.assertEqual((email,password),(values[stage.PRODUCTION_EMAIL],values[stage.PRODUCTION_PASSWORD]))
            self.assertNotIn(stage.PRODUCTION_EMAIL,settings)
            self.assertNotIn(stage.PRODUCTION_PASSWORD,settings)
            self.assertEqual(stage.private_settings()[:2],(values[stage.EMAIL],values[stage.PASSWORD]))
        for invalid in (None,'not an address'):
            with patch.object(stage,'developer_credentials',return_value=dict(values,**{stage.PRODUCTION_EMAIL:invalid})):
                with self.assertRaisesRegex(RuntimeError,'CINTER_AUTH_PRODUCTION_ADMIN_EMAIL') as exc:
                    stage.private_settings(production=True)
                self.assertNotIn(values[stage.PRODUCTION_PASSWORD],str(exc.exception))

    def test_production_profile_menu_not_hidden_when_signed_out(self):
        import re, shutil
        web=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        template=(web/'layouts/_default/index.html').read_text()
        self.assertIn('partial "components/profile_button.html"',template)
        self.assertIn('action: open-account',(web/'data/components/dropdowns/profile_menu.yaml').read_text())
        self.assertNotRegex(template,r'body\[data-production-anonymous\]\s+\.appHeader__global-actions\s*\{\s*display:\s*none')
        self.assertIn('body[data-production-anonymous] #CinterButton',template)
        self.assertNotRegex(template,r'body\[data-production-anonymous\]\s+#ProfileButton\s*\{\s*display:\s*none')
        self.assertIn('data-action="open-account"',(web/'static/Code/Components/SettingsPanel.js').read_text())
        executable=shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable: self.skipTest('Chromium unavailable')
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('Playwright unavailable')
        style=next(css for css in re.findall(r'<style>(.*?)</style>',template,re.S)
                   if 'body[data-production-anonymous]' in css)
        # Exercise the authored policy CSS against the existing component IDs.
        # Full Hugo output and browser integration remain the lifecycle gate.
        markup='''<div class="appHeader__global-actions"><button id="CinterButton">Cinter</button>
        <span id="ProfileIdentity">Signed out</span><div id="ProfileButton"><button>Profile</button>
        <button data-action="open-account">Account</button><button data-action="open-store-panel">Store</button>
        <button data-action="quit-app">Quit</button></div><button id="HelpButton">Help</button></div>'''
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=executable,args=['--no-sandbox'],timeout=10000)
            try:
                page=browser.new_page()
                page.set_content('<style>'+style+'</style><body data-production-anonymous="true">'+markup+'</body>')
                self.assertTrue(page.locator('#ProfileButton').is_visible())
                self.assertTrue(page.locator('#ProfileIdentity').is_visible())
                self.assertTrue(page.locator('[data-action="open-account"]').is_visible())
                self.assertTrue(page.locator('[data-action="open-store-panel"]').is_visible())
                self.assertFalse(page.locator('#CinterButton').is_visible())
                page.evaluate("document.body.removeAttribute('data-production-anonymous')")
                self.assertTrue(page.locator('[data-action="open-store-panel"]').is_visible())
                self.assertTrue(page.locator('#CinterButton').is_visible())
            finally: browser.close()

    def test_staging_range_contract(self):
        from cf.hosted.cloudflare_account import staging_byte_range as parse
        for value,expected in [('bytes=0-0',(0,0)),('bytes=3-',(3,9)),('bytes=-4',(6,9)),('bytes=-100',(0,9)),('bytes=7-99',(7,9)),('bytes=10-',None),('bytes=8-7',None),('bytes=0-1,3-4',None),('bytes=-0',None),('bytes=-',None)]:
            self.assertEqual(parse(value,10),expected,value)
        self.assertIsNone(parse('bytes=0-0',0))

    def test_worker_metadata_has_only_staging_bindings(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.cloudflare_target import fixture_files
        files=fixture_files()
        metadata=stage.metadata(files,'synthetic-completion','admin@example.test','synthetic password',{'CINTER_AUTH_APPLE_CLIENT_ID':'test'},fresh=True,build_sha256='a'*64)
        self.assertEqual(metadata['main_module'],'main.py')
        self.assertEqual(metadata['migrations'],{'new_tag':stage.MIGRATION,'new_sqlite_classes':['AccountObject']})
        self.assertEqual({b['name'] for b in metadata['bindings']},{'APPLICATION_MODE','STAGING_BUILD_SHA256','ACCOUNTS','ASSETS','STAGING_ADMIN_EMAIL','STAGING_ADMIN_PASSWORD','FEDERATION_SETTINGS','STRIPE_SANDBOX_SETTINGS'})
        self.assertIn({'name':'STAGING_BUILD_SHA256','type':'plain_text','text':'a'*64},metadata['bindings'])
        self.assertIn({'name':'STRIPE_SANDBOX_SETTINGS','type':'secret_text','text':'{}'},metadata['bindings'])
        from cf.hosted.test_hosted import sandbox_settings
        commerce = sandbox_settings()
        configured = stage.metadata(files,'synthetic','a','b',{},fresh=False,build_sha256='a'*64,commerce=commerce)
        secret = next(b for b in configured['bindings'] if b['name']=='STRIPE_SANDBOX_SETTINGS')
        self.assertEqual(secret['type'],'secret_text')
        self.assertEqual(json.loads(secret['text']),commerce)
        production = stage.metadata(files,'synthetic','a','b',{},fresh=False,build_sha256='a'*64,production=True)
        self.assertNotIn('STRIPE_SANDBOX_SETTINGS',{b['name'] for b in production['bindings']})
        with self.assertRaises(RuntimeError):
            stage.metadata(files,'synthetic','a','b',{},fresh=False,build_sha256='a'*64,production=True,commerce=commerce)
        self.assertTrue(metadata['assets']['config']['run_worker_first'])
        self.assertFalse(metadata['observability']['enabled'])
        self.assertNotIn('migrations',stage.metadata(files,'synthetic','a','b',{},fresh=False,build_sha256='a'*64))
        entry,parts=stage.module_parts(files)
        self.assertEqual(entry,'main.py')
        self.assertEqual(parts[0][2],files['src/main.py'])
        self.assertTrue(all(name.endswith('.py') and mime=='text/x-python' for name,mime,_ in parts))

    def test_production_first_publish_verifies_single_admin(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.account_api import bootstrap_staging
        from cf.hosted.cloudflare_account import StagingTransport, PRODUCTION_ORIGIN
        from cf.hosted.federation import FederationCore
        import asyncio
        with sqlite3.connect(':memory:') as db:
            db.row_factory=sqlite3.Row
            def txn(operation):
                with db: return operation(db)
            email='pete@example.test'; password='production fixture password'; fingerprint='a'*64
            bootstrap_staging(txn,email,password,production=True)
            core=FederationCore(txn,PRODUCTION_ORIGIN,{},None)
            transport=StagingTransport(txn,federation=core)
            def request(url,method='GET',data=None,headers=None,**kwargs):
                reply=asyncio.run(transport.hosted(method,url,headers or {},data.decode() if data else '', '192.0.2.32'))
                return reply['status'],dict(reply['headers'],**{'X-CinterForge-Staging-Build':fingerprint}),reply['body'].encode()
            with patch.object(stage.cloud,'request',side_effect=request):
                stage.verify_initial_production_admin(email,password,fingerprint)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)
                with self.assertRaises(RuntimeError): stage.verify_initial_production_admin(email,'incorrect password',fingerprint)

    def test_production_routes_preserve_existing_relay(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.cloudflare_target import fixture_files
        rows=[{'id':'f'*32,'pattern':stage.cloud.ROUTE,'script':stage.cloud.SCRIPT}]
        writes=[]
        def request(token,method,path,body=None,**kwargs):
            self.assertIn('/workers/routes',path)
            if method=='GET': return list(rows)
            writes.append((method,path,body))
            if method=='POST':
                row={**body,'id':str(len(rows))*32}
                rows.append(row); return row
            if method=='DELETE': rows[:]=[row for row in rows if row['id']!=path.rsplit('/',1)[1]];return None
            self.fail(method)
        with patch.object(stage.cloud,'cf_request',side_effect=request):
            added=[];stage.production_attach('fixture','a'*32,added)
            self.assertEqual(set(stage.production_routes('fixture','a'*32)),set(stage.PRODUCTION_ROUTES))
            self.assertEqual(writes[0][2],{'pattern':'ucreg.io/reg/*'})
            stage.production_attach('fixture','a'*32,added)
            self.assertEqual(len(writes),3)
            stage.production_detach_new('fixture','a'*32,added)
            self.assertEqual(len(rows),1);self.assertEqual(rows[0]['pattern'],stage.cloud.ROUTE)
            rows.append({'id':'e'*32,'pattern':'ucreg.io/*','script':'unrelated'})
            with self.assertRaisesRegex(RuntimeError,'Conflicting'):stage.production_routes('fixture','a'*32)
        meta=stage.metadata(fixture_files(),'fixture','pete@example.test','fixture password',{},fresh=True,build_sha256='a'*64,production=True)
        self.assertEqual(meta['migrations']['new_tag'],stage.PRODUCTION_MIGRATION)
        self.assertIn({'name':'APPLICATION_MODE','type':'plain_text','text':'production'},meta['bindings'])

    def test_native_account_environment_cookie_isolation(self):
        import sys
        from types import SimpleNamespace
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root=Path(__file__).resolve().parents[3]
        sys.path.insert(0,str(root/'CinterForgeTerminal/webapp'))
        try: from runtime import CinterForgeAccountTransport as native
        finally: sys.path.pop(0)
        scratch=root/'Builds/Intermediates/UCRegTests';scratch.mkdir(parents=True,exist_ok=True)
        with generated_scratch(dir=scratch,prefix='AccountEnvironment-') as folder:
            config=Path(folder)/'config.json'
            with patch.dict(os.environ,{'CINTERFORGE_CONFIG_JSON':str(config)}):
                config.write_text('{}');self.assertEqual(native.account_environment(SimpleNamespace()),'production')
                config.write_text(json.dumps({'accounts':{'environment':'staging'}}))
                owner=SimpleNamespace(); self.assertEqual(native.account_environment(owner),'staging')
                handler=SimpleNamespace(server=owner,headers={'Cookie':native.COOKIE+'_production='+'a'*64+'; '+native.COOKIE+'_staging='+'b'*64})
                with patch.object(native,'hosted_request',return_value=(200,b'{}',None)) as req:
                    native.account_request(handler,'GET','/api/v1/accounts/me',None,{})
                    req.assert_called_once_with('staging','GET','/api/v1/accounts/me',None,{'Cookie':native.COOKIE+'='+'b'*64})
                config.write_text(json.dumps({'accounts':{'environment':'unknown'}}))
                with self.assertRaises(RuntimeError):native.account_environment(SimpleNamespace())

    def test_publish_configuration_diagnostics_are_actionable_and_private(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.federation import developer_credentials, APPLE_KEY, APPLE_KEY_PATH, APPLE_TEAM, APPLE_KEY_ID
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        scratch=Path(__file__).resolve().parents[3]/'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True,exist_ok=True)
        with generated_scratch(dir=scratch,prefix='PrivateConfig-') as folder:
            root=Path(folder)
            config=root/'config.json'
            password='synthetic-password-never-print'
            valid={stage.EMAIL:'admin@example.test',stage.PASSWORD:password}
            def write(env, enabled=True):
                config.write_text(json.dumps({'providers':{'ucreg_auth':{'enabled':enabled,'env':env}}}))
            def rejected(expected):
                with self.assertRaisesRegex(RuntimeError,expected) as error:
                    stage.private_settings()
                message=str(error.exception)
                for value in (password,'secret-marker','admin@example.test',str(root)):
                    self.assertNotIn(value,message)
            with patch.dict(os.environ,{'CINTERFORGE_CONFIG_JSON':str(config)},clear=True), patch('cf.hosted.federation.Path.home',return_value=root):
                rejected('Developer configuration not found.*CINTERFORGE_CONFIG_JSON')
                config.write_text('{"secret-marker":')
                rejected('cannot read valid JSON')
                config.write_text('{}')
                rejected('missing providers.ucreg_auth')
                write(valid,False)
                rejected('providers.ucreg_auth.enabled is false')
                write({stage.PASSWORD:password})
                rejected(stage.EMAIL)
                write({**valid,stage.PASSWORD:'short'})
                rejected(stage.PASSWORD+'.*12')
                write({**valid,'CINTER_AUTH_MICROSOFT_CLIENT_ID':'secret-marker'})
                rejected('CINTER_AUTH_MICROSOFT_CLIENT_SECRET')
                write({**valid,'CINTER_AUTH_GOOGLE_CLIENT_SECRET':'secret-marker'})
                rejected('CINTER_AUTH_GOOGLE_CLIENT_ID')
                write({**valid,'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'secret-marker'})
                rejected('CINTER_AUTH_CLOUDFLARE_CLIENT_ID')
                write({**valid,'CINTER_AUTH_DISCORD_CLIENT_ID':123})
                rejected('CINTER_AUTH_DISCORD_CLIENT_ID')
                write({**valid,APPLE_KEY_PATH:'secret-marker.p8'})
                rejected(APPLE_KEY_PATH)
                apple={'CINTER_AUTH_APPLE_CLIENT_ID':'io.example.fixture',APPLE_TEAM:'TESTTEAM12',APPLE_KEY_ID:'TESTKEY123'}
                write({**valid,**apple,APPLE_KEY:'secret-marker'})
                rejected(APPLE_KEY)
                write({**valid,**apple,APPLE_TEAM:'secret-marker',APPLE_KEY:'invalid'})
                rejected(APPLE_TEAM)
                key=ec.generate_private_key(ec.SECP256R1())
                pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
                (root/'AuthKey.p8').write_bytes(pem)
                write({**valid,**apple,APPLE_KEY_PATH:'AuthKey.p8',APPLE_KEY:pem.decode()})
                rejected(APPLE_KEY_PATH)
                write({**valid,**apple,APPLE_KEY_PATH:'AuthKey.p8','CINTER_AUTH_APPLE_CLIENT_SECRET':'secret-marker'})
                rejected('CINTER_AUTH_APPLE_CLIENT_SECRET')
                # Absent optional providers remain valid; a shared Discord public
                # client needs no secret. Staging admin credentials never enter
                # the federation binding.
                write({**valid,**apple,APPLE_KEY_PATH:'AuthKey.p8',
                       'CINTER_AUTH_DISCORD_CLIENT_ID':'123456789012345678',
                       'CINTER_AUTH_CLOUDFLARE_CLIENT_ID':'a'*32,
                       'UNRELATED':'secret-marker'})
                email,actual,settings=stage.private_settings()
                self.assertEqual((email,actual),(valid[stage.EMAIL],password))
                self.assertEqual(settings[APPLE_KEY],pem.decode())
                self.assertNotIn(APPLE_KEY_PATH,settings)
                self.assertNotIn(stage.PASSWORD,settings)
                self.assertNotIn('UNRELATED',settings)
                # Invalid settings stop the actual Publish entry point before any
                # Cloudflare credential lookup, upload, or domain mutation.
                write({**valid,'CINTER_AUTH_MICROSOFT_CLIENT_ID':'secret-marker'})
                target=stage.StagingTarget(root/'Builds')
                current={'assets':{},'sha256':{}}
                target.tested.parent.mkdir(parents=True,exist_ok=True)
                target.tested.write_bytes(stage.canonical({'schema':'cinterforge.staging.workerd-test.v1',
                    'stage_sha256':stage.digest(stage.canonical(current))}))
                with patch.object(target,'accepted_stage',return_value=(current,{})), patch.object(stage.cloud,'credentials') as credentials, patch.object(stage.cloud,'cf_request') as request:
                    with self.assertRaisesRegex(RuntimeError,'CINTER_AUTH_MICROSOFT_CLIENT_SECRET'):
                        target.publish('internal')
                    credentials.assert_not_called()
                    request.assert_not_called()
                config.write_text('{invalid json')
                with self.assertLogs('cf.hosted.federation',level='WARNING'):
                    self.assertEqual(developer_credentials(),{})

    def test_publish_requires_current_actual_runtime_receipt(self):
        from cf.hosted import staging_publish as stage
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        builds=Path(__file__).resolve().parents[3]/'Builds'
        scratch=builds/'Intermediates/UCRegTests';scratch.mkdir(parents=True,exist_ok=True)
        with generated_scratch(dir=scratch,prefix='PublishGate-') as folder:
            target=stage.StagingTarget(Path(folder))
            with patch.object(target,'accepted_stage',return_value=({'assets':{},'sha256':{}},{})), patch.object(stage.cloud,'credentials') as credentials:
                with self.assertRaisesRegex(RuntimeError,'actual workerd Test receipt'): target.publish('internal')
                credentials.assert_not_called()

    def test_asset_inventory_rejects_unreviewed_private_files(self):
        from cf.hosted import staging_publish as stage
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        builds=Path(__file__).resolve().parents[3]/'Builds'
        scratch=builds/'Intermediates/UCRegTests';scratch.mkdir(parents=True,exist_ok=True)
        with generated_scratch(dir=scratch,prefix='AssetInventory-') as folder:
            site=Path(folder)
            for name in ('index.html','Code/CinterForge.js','Code/Components/SettingsPanel.js','HostedRuntime/initialize.json','HostedRuntime/public-initialize.json','terminal-games/index.html'):
                f=site/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text('CINTERFORGE_PRIVATE_STAGING = true; data-staging-public' if name=='index.html' else name)
            assets,hashes=stage.site_inventory(site)
            self.assertEqual(len(assets),6)
            self.assertEqual(hashes['/index.html'],hashlib.sha256((site/'index.html').read_bytes()).hexdigest())
            (site/'AuthKey.p8').write_text('synthetic private key')
            with self.assertRaisesRegex(RuntimeError,'Forbidden staging asset'): stage.site_inventory(site)
            (site/'AuthKey.p8').unlink()
            (site/'PrivateLink').symlink_to(site/'index.html')
            with self.assertRaisesRegex(RuntimeError,'symlink'): stage.site_inventory(site)

    def test_hosted_lifecycle_ignores_late_finder_metadata_only(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.cloudflare_account import staging_asset_route, STAGING_ORIGIN, PRODUCTION_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        builds = Path(__file__).resolve().parents[3] / 'Builds'
        scratch = builds / 'Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        with generated_scratch(dir=scratch, prefix='HostedFinderMetadata-') as folder:
            for production in (False, True):
                with self.subTest(production=production):
                    target = stage.StagingTarget(Path(folder), production=production)
                    site = target.site
                    shell = ('CINTERFORGE_PUBLIC_PRODUCTION = true; data-production-anonymous'
                             if production else 'CINTERFORGE_PRIVATE_STAGING = true; data-staging-public')
                    for name in ('index.html', 'Code/CinterForge.js', 'Code/Components/SettingsPanel.js',
                                 'HostedRuntime/initialize.json', 'HostedRuntime/public-initialize.json',
                                 'terminal-games/index.html'):
                        file = site / name
                        file.parent.mkdir(parents=True, exist_ok=True)
                        file.write_text(shell if name == 'index.html' else name)
                    original = stage.site_inventory(site, production=production)
                    worker = target.compatibility.built
                    worker.parent.mkdir(parents=True, exist_ok=True)
                    worker.write_bytes(b'fixture worker')
                    def stage_worker():
                        target.compatibility.staged.parent.mkdir(parents=True, exist_ok=True)
                        target.compatibility.staged.write_bytes(worker.read_bytes())
                    def inject_during_test(*args, **kwargs):
                        (site / '.DS_Store').write_bytes(b'Finder changed during workerd')
                        (site / 'Code/._CinterForge.js').write_bytes(b'AppleDouble')
                    with patch.object(stage, 'source_inventory', return_value='fixture source'), \
                            patch.object(target.compatibility, 'verify', return_value={}), \
                            patch.object(target.compatibility, 'stage', side_effect=stage_worker), \
                            patch.object(target.compatibility, 'test'), \
                            patch.object(stage.runtime, 'test_staging', side_effect=inject_during_test) as test, \
                            patch.object(stage.runtime, 'Runtime'), \
                            patch.object(stage.cloud, 'credentials') as credentials:
                        target.record_build()
                        (site / 'Code/.DS_Store').write_bytes(b'Finder after Build')
                        target.stage()
                        target.test()
                        test.assert_called_once()
                        (site / '.DS_Store').write_bytes(b'Finder after Test')
                        target.publish('dryrun')
                        credentials.assert_not_called()
                        self.assertEqual(stage.site_inventory(site, production=production), original)
                        origin = PRODUCTION_ORIGIN if production else STAGING_ORIGIN
                        for name in ('/.DS_Store', '/Code/.DS_Store', '/Code/._CinterForge.js'):
                            with self.assertRaises(RegistryError):
                                staging_asset_route('GET', origin + name, origin=origin)
                        # Excluded-looking links and directories are not accepted.
                        for name in ('.env', 'private.p8'):
                            private = site / name
                            private.write_bytes(b'private')
                            with self.assertRaisesRegex(RuntimeError, 'Forbidden staging asset'):
                                target.current()
                            private.unlink()
                        metadata = site / '.DS_Store'
                        metadata.unlink()
                        metadata.symlink_to(site / 'index.html')
                        with self.assertRaisesRegex(RuntimeError, 'symlink'):
                            target.current()
                        metadata.unlink()
                        metadata.mkdir()
                        with self.assertRaisesRegex(RuntimeError, 'Forbidden staging asset'):
                            target.current()
                        metadata.rmdir()
                        (site / 'Code/CinterForge.js').write_bytes(b'changed real asset')
                        with self.assertRaisesRegex(RuntimeError, 'Build is stale'):
                            target.current()

    def test_private_browser_assembly_excludes_nested_development_assets(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.cloudflare_account import staging_asset_route, STAGING_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        root = Path(__file__).resolve().parents[3]
        scratch = root / 'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True, exist_ok=True)
        browser = runpy.run_path(str(root / 'CinterForgeWebApp/runtime/stage_browser.py'))
        code, voxel = browser['code'], browser['voxel']
        with generated_scratch(dir=scratch, prefix='BrowserAssets-') as folder:
            builds, site = Path(folder) / 'Builds', Path(folder) / 'Site'
            def write(base, name, value=None):
                path = base / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name if value is None else value)
            for name in ('Code/CinterForge.js','Code/Components/SettingsPanel.js',
                         'HostedRuntime/initialize.json','HostedRuntime/public-initialize.json','terminal-games/index.html'):
                write(site, name)
            write(site, 'index.html', 'CINTERFORGE_PRIVATE_STAGING = true; data-staging-public')
            code_root = builds / 'InteractiveFiction/CodeOSS/Web'
            voxel_root = builds / 'InteractiveFiction/Blockbench/Web'
            workbench = 'out/vs/code/browser/workbench/workbench'
            retained = (workbench+'.html', workbench+'.css', workbench+'.js', 'out/nls.messages.js',
                        'extensions/css-language-features/server/dist/server.js')
            excluded = ('extensions/css-language-features/server/.vscode/launch.json',
                        'extensions/__pycache__/cache.bin', 'extensions/__MACOSX/debris.json',
                        'extensions/hidden/.config', 'extensions/source.js.map',
                        'extensions/private.P8', 'extensions/_redirects', 'extensions/_headers')
            for name in (*retained, *excluded):
                write(code_root, name)
            for name in ('index.html','dist/bundle.js','dist/.debug/options.json','dist/cache.zip'):
                write(voxel_root, name)
            code.build(builds, site, site, None)
            voxel.build(builds, site, site, None)
            with self.assertRaisesRegex(RuntimeError, 'Forbidden staging asset'):
                stage.site_inventory(site)
            browser['prepare_private_assets'](site)
            assets, hashes = stage.site_inventory(site)
            for name in retained:
                key = '/codeoss/'+name
                self.assertIn(key, assets)
                self.assertEqual(hashes[key], hashlib.sha256((code_root/name).read_bytes()).hexdigest())
            self.assertIn('/blockbench/dist/bundle.js', assets)
            for name in excluded:
                self.assertTrue((code_root/name).is_file(), name)
                self.assertFalse((site/'codeoss'/name).exists(), name)
                with self.assertRaises(RegistryError):
                    staging_asset_route('GET', STAGING_ORIGIN+'/codeoss/'+name)
            self.assertFalse((site/'codeoss/extensions/css-language-features/server/.vscode').exists())
            self.assertFalse((site/'blockbench/dist/.debug').exists())
            self.assertTrue((voxel_root/'dist/.debug/options.json').is_file())
            # The owner output can be reused on a first build or repeat build.
            browser['prepare_private_assets'](site)
            self.assertEqual(stage.site_inventory(site), (assets, hashes))
            # Never conceal a link by pruning its parent directory.
            hidden = site / '.unsafe'
            hidden.mkdir()
            (hidden/'link').symlink_to(code_root/workbench, target_is_directory=False)
            with self.assertRaisesRegex(RuntimeError, 'symlinks'):
                browser['prepare_private_assets'](site)

    def test_conflicting_domain_preflight_does_not_mutate(self):
        from cf.hosted import staging_publish as stage
        with patch.object(stage.cloud,'resolve_zone',return_value=('zone','account')),patch.object(stage.cloud,'cf_request',side_effect=[[],[{'hostname':stage.HOST,'service':'different-worker','zone_id':'zone'}]]) as api:
            with self.assertRaisesRegex(RuntimeError,'another Worker'): stage.cloud_preflight('token','','')
            self.assertTrue(all(call.args[1]=='GET' for call in api.call_args_list))

    def test_live_boundary_propagation_and_fail_closed_diagnostics(self):
        from cf.hosted import staging_publish as stage
        from urllib.error import URLError
        import socket
        body=b'fixture staging shell'
        hashes={'/index.html':stage.digest(body), '/HostedRuntime/public-initialize.json':stage.digest(b'public boot'), '/cinterforge-link-preview.png':stage.digest(b'preview')}
        headers={'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':'a'*64}
        responses=[(200,headers,body),(200,headers,b'providers'),(401,headers,b''),
                   (401,headers,b''),(404,headers,b''),(404,headers,b''),(401,headers,b''),(200,headers,b'preview'),
                   (401,headers,b''),(401,headers,b''),(401,headers,b'')]
        with patch.object(stage.cloud,'request',side_effect=[URLError(socket.gaierror('private DNS diagnostic')),*responses]) as api, patch.object(stage.time,'sleep') as sleep:
            stage.verify_live({},hashes,build_sha256='a'*64)
            self.assertEqual(api.call_count,len(responses)+1)
            self.assertEqual(api.call_args_list[1].kwargs['max_bytes'],stage.MAX_ASSET_BYTES)
            self.assertEqual(api.call_args_list[1].kwargs['headers']['Accept-Encoding'],'identity')
            sleep.assert_called_once_with(3)
        with patch.object(stage.cloud,'request',side_effect=[*responses[:2],(200,headers,b'private account')]) as api, patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'GET /api/v1/accounts/me: HTTP 200; expected 401'):
                stage.verify_live({},hashes,build_sha256='a'*64)
            self.assertEqual(api.call_count,3)
            sleep.assert_not_called()
        with patch.object(stage.cloud,'request',return_value=(200,{},body)), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'GET /: HTTP 200; missing Cache-Control no-store'):
                stage.verify_live({},hashes,build_sha256='a'*64)
            sleep.assert_not_called()
        with patch.object(stage.cloud,'request',return_value=(200,headers,b'wrong body')):
            with self.assertRaisesRegex(RuntimeError,'live shell hash differs.*expected 21 bytes, received 10 bytes'):
                stage.verify_live({'/index.html':{'size':len(body)}},hashes,build_sha256='a'*64)
        # The observed edge header omission must not mask the actual hash.
        # Accept only when all exact bytes and anonymous boundary checks pass.
        from contextlib import redirect_stdout
        from io import StringIO
        edge_headers={'Cache-Control':'private, no-store','X-CinterForge-Staging-Build':'a'*64}
        output=StringIO()
        with patch.object(stage.cloud,'request',side_effect=[(200,edge_headers,body),*responses[1:]]) as api, redirect_stdout(output):
            stage.verify_live({},hashes,build_sha256='a'*64)
            self.assertEqual(api.call_count,len(responses))
        self.assertIn('WARN: edge response omitted Cache-Control no-transform',output.getvalue())
        with patch.object(stage.cloud,'request',return_value=(200,edge_headers,b'wrong body')):
            with self.assertRaisesRegex(RuntimeError,'live shell hash differs.*no-transform missing at edge'):
                stage.verify_live({},hashes,build_sha256='a'*64)
        with patch.object(stage.cloud,'request',side_effect=[(200,edge_headers,body),responses[1],(200,edge_headers,b'private account')]):
            with self.assertRaisesRegex(RuntimeError,'GET /api/v1/accounts/me: HTTP 200; expected 401'):
                stage.verify_live({},hashes,build_sha256='a'*64)
        with patch.object(stage.cloud,'request',return_value=(200,{**headers,'Content-Encoding':'gzip'},body)):
            with self.assertRaisesRegex(RuntimeError,'unexpected content encoding'):
                stage.verify_live({},hashes,build_sha256='a'*64)
        with patch.object(stage.cloud,'request',return_value=(503,{},b'private upstream')), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'GET /: HTTP 503; expected 200') as exc:
                stage.verify_live({},hashes,build_sha256='a'*64)
            self.assertNotIn('private upstream',str(exc.exception))
            self.assertEqual(sleep.call_count,5)

    def test_dns_activation_pending_is_not_an_http_boundary_failure(self):
        from cf.hosted import staging_publish as stage
        from urllib.error import URLError
        import socket
        dns_error=URLError(socket.gaierror('private resolver diagnostic'))
        headers={'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':'a'*64}
        body=b'shell'
        hashes={'/index.html':stage.digest(body)}
        with patch.object(stage.cloud,'request',side_effect=dns_error) as api, patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(stage.DNSActivationPending,'DNS resolution failed') as exc:
                stage.verify_live({},hashes,build_sha256='a'*64)
            self.assertNotIn('private resolver diagnostic',str(exc.exception))
            self.assertEqual(api.call_count,len(stage.DNS_ACTIVATION_DELAYS)+1)
            self.assertEqual([call.args[0] for call in sleep.call_args_list],list(stage.DNS_ACTIVATION_DELAYS))
            self.assertEqual(sum(stage.DNS_ACTIVATION_DELAYS),300)
        # Once any HTTP response is received, later DNS errors cannot mask
        # a potentially failed boundary. Ordinary rollback remains required.
        for first in ((503,{},b''),(200,headers,body)):
            with patch.object(stage.cloud,'request',side_effect=[first]+[dns_error]*12), patch.object(stage.time,'sleep'):
                with self.assertRaisesRegex(RuntimeError,'DNS resolution failed') as exc:
                    stage.verify_live({},hashes,build_sha256='a'*64)
                self.assertNotIsInstance(exc.exception,stage.DNSActivationPending)

    def test_live_shell_only_proven_trailing_lf_is_accepted(self):
        from cf.hosted import staging_publish as stage
        from io import StringIO
        from contextlib import redirect_stdout
        shell=b'<html><body>fixture</body></html>\n'
        headers={'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':'a'*64}
        hashes={'/index.html':stage.digest(shell), '/HostedRuntime/public-initialize.json':stage.digest(b'boot'), '/cinterforge-link-preview.png':stage.digest(b'png')}
        tail=[(200,headers,b'providers'),(401,headers,b''),(401,headers,b''),(404,headers,b''),(404,headers,b''),(401,headers,b''),(200,headers,b'png'),(401,headers,b''),(401,headers,b''),(401,headers,b'')]
        output=StringIO()
        with patch.object(stage.cloud,'request',side_effect=[(200,headers,shell+b'\n'),*tail]), redirect_stdout(output):
            stage.verify_live({'/index.html':{'size':len(shell)}},hashes,build_sha256='a'*64)
        self.assertIn('edge appended one LF',output.getvalue())
        for bad in (shell+b'X',shell+b'\n\n',shell.replace(b'fixture',b'changed')+b'\n',shell[:-1]+b' '):
            with patch.object(stage.cloud,'request',return_value=(200,headers,bad)):
                with self.assertRaisesRegex(RuntimeError,'live shell hash differs'): stage.verify_live({},hashes,build_sha256='a'*64)
        with patch.object(stage.cloud,'request',side_effect=[(200,headers,shell+b'\n'),*tail[:1],(200,headers,b'private')]):
            with self.assertRaisesRegex(RuntimeError,'accounts/me: HTTP 200'): stage.verify_live({},hashes,build_sha256='a'*64)

    def test_live_boundary_requires_tested_build_on_every_response(self):
        from cf.hosted import staging_publish as stage
        shell=b'new shell'
        old=b'old shell'  # same length, different SHA-256
        hashes={'/index.html':stage.digest(shell), '/cinterforge-link-preview.png':stage.digest(b'preview')}
        fingerprint='a'*64
        headers={'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':fingerprint}
        previous={'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':'b'*64}
        statuses=(200,200,401,401,404,404,401,200,401,401,401)
        bodies=(shell,b'providers',b'',b'',b'',b'',b'',b'preview',b'',b'',b'')
        current=[(status,headers,body) for status,body in zip(statuses,bodies)]
        stale=[(status,previous,body) for status,body in zip(statuses,bodies)]
        stale[0]=(200,previous,old)
        # One old deployment then the exact tested deployment is normal.
        with patch.object(stage.cloud,'request',side_effect=stale+current) as api, patch.object(stage.time,'sleep') as sleep:
            stage.verify_live({},hashes,build_sha256=fingerprint)
            self.assertEqual(api.call_count,22)
            sleep.assert_called_once_with(3)
        # A mixed deployment cannot be accepted even when its shell is exact.
        mixed=current.copy();mixed[-1]=stale[-1]
        with patch.object(stage.cloud,'request',side_effect=mixed*6), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'tested build not yet observed'):
                stage.verify_live({},hashes,build_sha256=fingerprint)
            self.assertEqual(sleep.call_count,5)
        # A changed response from the current build is not propagation.
        with patch.object(stage.cloud,'request',return_value=(200,headers,old)), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'live shell hash differs.*expected SHA-256.*received SHA-256'):
                stage.verify_live({'/index.html':{'size':len(shell)}},hashes,build_sha256=fingerprint)
            sleep.assert_not_called()
        # A security breach is still a hard failure even at an old edge.
        with patch.object(stage.cloud,'request',side_effect=stale[:2]+[(200,previous,b'private')]), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'accounts/me: HTTP 200'):
                stage.verify_live({},hashes,build_sha256=fingerprint)
            sleep.assert_not_called()

    def test_live_store_script_and_stripe_binding(self):
        from cf.hosted import staging_publish as stage
        from cf.hosted.commerce import verify_event
        script = b'current Store controller'
        version = stage.digest(script)
        shell = f'<script src="./{stage.STORE_SCRIPT.lstrip("/")}?v={version}"></script>'.encode()
        hashes = {'/index.html':stage.digest(shell), '/cinterforge-link-preview.png':stage.digest(b'preview'), stage.STORE_SCRIPT:version}
        fingerprint = 'a'*64
        headers = {'Cache-Control':'private, no-store, no-transform','X-CinterForge-Staging-Build':fingerprint}
        statuses = (200,200,401,401,404,404,401,200,401,401,401,200)
        bodies = (shell,b'providers',b'',b'',b'',b'',b'',b'preview',b'',b'',b'',script)
        responses = [(status,headers,body) for status,body in zip(statuses,bodies)]
        # Candidate check uses the actual shell's versioned script reference.
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        scratch = Path(__file__).resolve().parents[3]/'Builds/Intermediates/UCRegTests'
        scratch.mkdir(parents=True,exist_ok=True)
        with generated_scratch(dir=scratch,prefix='StripeStore-') as folder:
            site = Path(folder)
            (site/'index.html').write_bytes(shell)
            stage.verify_store_candidate(site,hashes)
            (site/'index.html').write_bytes(shell.replace(version.encode(),b'0'*64))
            with self.assertRaisesRegex(RuntimeError,'version does not match'):
                stage.verify_store_candidate(site,hashes)
        with patch.object(stage.cloud,'request',side_effect=responses) as api:
            stage.verify_live({},hashes,build_sha256=fingerprint)
            self.assertEqual(api.call_args_list[-1].args[0], stage.STAGING_ORIGIN+stage.STORE_SCRIPT+'?v='+version)
        with patch.object(stage.cloud,'request',side_effect=responses[:-1]+[(200,headers,b'old demo script')]):
            with self.assertRaisesRegex(RuntimeError,'differs from tested asset'):
                stage.verify_live({},hashes,build_sha256=fingerprint)
        secret = 'whsec_test_fixture'
        def signed_probe(url, *, method, data, headers):
            self.assertEqual(url,stage.STAGING_ORIGIN+stage.WEBHOOK)
            self.assertEqual(method,'POST')
            self.assertEqual(data,b'{}')
            with self.assertRaisesRegex(AccountError,'Invalid test webhook event'):
                verify_event(data,headers['Stripe-Signature'],secret)
            return 400,{'X-CinterForge-Staging-Build':fingerprint},b'{"error":"Invalid test webhook event."}'
        with patch.object(stage.cloud,'request',side_effect=signed_probe):
            stage.verify_live_stripe_binding(secret,fingerprint)
        for response in ((503,headers,b'{"error":"Stripe sandbox checkout is not configured"}'),
                         (400,headers,b'{"error":"Invalid webhook signature."}'),
                         (400,{'X-CinterForge-Staging-Build':'b'*64},b'{"error":"Invalid test webhook event."}')):
            with patch.object(stage.cloud,'request',return_value=response):
                with self.assertRaisesRegex(RuntimeError,'webhook binding verification failed'):
                    stage.verify_live_stripe_binding(secret,fingerprint)

    def test_publish_version_rollback_never_deletes_dns_or_data(self):
        from cf.hosted import staging_publish as stage
        from ServerSDK.Common.Hosting.filesystem import generated_scratch
        from contextlib import ExitStack
        builds=Path(__file__).resolve().parents[3]/'Builds'
        scratch=builds/'Intermediates/UCRegTests';scratch.mkdir(parents=True,exist_ok=True)
        current={'assets':{},'sha256':{}}
        old=[{'version_id':'11111111-1111-4111-8111-111111111111','percentage':100}]
        candidate=[{'version_id':'22222222-2222-4222-8222-222222222222','percentage':100}]
        verified=[{'version_id':'33333333-3333-4333-8333-333333333333','percentage':100}]
        other=[{'version_id':'44444444-4444-4444-8444-444444444444','percentage':100}]
        owned={'id':'domain_opaque','hostname':stage.HOST,'service':stage.SCRIPT,'zone_id':'zone'}
        # Use a stateful provider double: rollback must actually change active
        # versions, and no path may issue a destructive DNS/data API call.
        for name,attached,fresh,has_receipt,failure in (
            ('success',True,False,False,None),
            ('recreate',False,False,False,None),
            ('verified',True,False,True,'hash'),
            ('rollback-ack-only',True,False,True,'ack-only'),
            ('first-upgrade',False,False,False,'hash'),
            ('security',True,False,True,'security'),
            ('rollback-failed',True,False,True,'rollback'),
            ('rollback-unconfirmed',True,False,True,'unconfirmed'),
            ('dns-new',False,False,False,'dns'),
            ('dns-existing',True,False,True,'dns'),
            ('fresh-failed',False,True,False,'hash'),
            ('concurrent',True,False,True,'concurrent')):
            with self.subTest(name=name), generated_scratch(dir=scratch,prefix='VersionRollback-') as folder:
                target=stage.StagingTarget(Path(folder))
                target.tested.parent.mkdir(parents=True,exist_ok=True)
                target.tested.write_bytes(stage.canonical({'schema':'cinterforge.staging.workerd-test.v1','stage_sha256':stage.digest(stage.canonical(current))}))
                if has_receipt:
                    target.published.write_bytes(stage.canonical({'schema':'cinterforge.staging.published.v1','account':'account','zone':'zone','script':stage.SCRIPT,'versions':verified,'stage_sha256':'fixture'}))
                before=target.published.read_bytes() if has_receipt else None
                active=None if fresh else old
                domain=owned if attached else None
                def api(token,method,path,payload=None,**kwargs):
                    nonlocal active,domain
                    if method=='GET' and path.endswith('/deployments'):
                        return {'deployments':[{'strategy':'percentage','versions':active}]} if active else {'deployments':[]}
                    if method=='PUT' and path.endswith('/'+stage.SCRIPT):
                        active=candidate; return None
                    if method=='POST' and path.endswith('/subdomain'):
                        self.assertEqual(payload,{'enabled':False,'previews_enabled':False});return None
                    if method=='PUT' and path.endswith('/workers/domains'):
                        self.assertIsNone(domain);domain=owned;return owned
                    if method=='GET' and '/workers/domains?' in path:
                        return [domain] if domain else []
                    if method=='POST' and path.endswith('/deployments'):
                        expected=verified if has_receipt else old
                        self.assertEqual(payload,{'strategy':'percentage','versions':expected})
                        if failure=='rollback': raise RuntimeError('Cloudflare rollback HTTP 403')
                        if failure!='unconfirmed': active=expected
                        return {'id':'acknowledged'} if failure=='ack-only' else {'strategy':'percentage','versions':expected}
                    self.fail(f'Unexpected API operation: {method} {path}')
                def live(*args, **kwargs):
                    nonlocal active
                    self.assertEqual(kwargs['build_sha256'],stage.digest(stage.canonical(current)))
                    if failure=='dns': raise stage.DNSActivationPending('DNS resolution failed')
                    if failure=='concurrent': active=other; return
                    if failure=='security': raise RuntimeError('GET /api/v1/accounts/me: HTTP 200; expected 401')
                    if failure: raise RuntimeError('live shell hash differs')
                with ExitStack() as stack:
                    for obj,attr,value in ((target,'accepted_stage',(current,{})),(stage,'developer_credentials',{}),(stage,'private_settings',('admin@example.test','fixture password',{})),(stage.cloud,'credentials',('token','zone','account')),(stage,'cloud_preflight',('zone','account',fresh,attached)),(stage,'upload_assets','completion'),(stage,'metadata',{}),(stage,'module_parts',('main.py',[]))):
                        stack.enter_context(patch.object(obj,attr,return_value=value))
                    calls=stack.enter_context(patch.object(stage.cloud,'cf_request',side_effect=api))
                    stack.enter_context(patch.object(stage,'verify_live',side_effect=live))
                    stack.enter_context(patch.object(stage.time,'sleep'))
                    if failure:
                        with self.assertRaises(RuntimeError) as error: target.publish('internal')
                        message=str(error.exception)
                        if failure=='dns': self.assertIn('owned staging custom domain retained',message)
                        elif failure in ('rollback','unconfirmed','concurrent') or fresh:
                            self.assertIn('Worker version rollback failed',message)
                            self.assertIn('DNS and data were not deleted',message)
                        else:
                            self.assertIn('restored and confirmed active',message)
                            self.assertIn('DNS and data retained',message)
                            self.assertEqual(active,verified if has_receipt else old)
                            if not has_receipt: self.assertIn('not independently verified',message)
                        self.assertEqual(target.published.read_bytes() if target.published.exists() else None,before)
                    else:
                        target.publish('internal')
                        self.assertEqual(json.loads(target.published.read_bytes())['versions'],candidate)
                        target.invalidate()
                        self.assertTrue(target.published.exists())
                    self.assertEqual(domain,owned)
                    self.assertFalse(any(call.args[1]=='DELETE' for call in calls.call_args_list))
                    self.assertEqual(sum(call.args[1]=='PUT' and call.args[2].endswith('/workers/domains') for call in calls.call_args_list),0 if attached else 1)
                    if failure=='concurrent': self.assertEqual(active,other)

    def test_rollback_requires_authoritative_readback_not_post_shape(self):
        from cf.hosted import staging_publish as stage
        previous=[{'version_id':'11111111-1111-4111-8111-111111111111','percentage':100}]
        candidate=[{'version_id':'22222222-2222-4222-8222-222222222222','percentage':100}]
        other=[{'version_id':'33333333-3333-4333-8333-333333333333','percentage':100}]
        with patch.object(stage,'active_deployment',side_effect=[candidate,candidate,previous]), patch.object(stage.cloud,'cf_request',return_value={'id':'ack'}) as api, patch.object(stage.time,'sleep') as sleep:
            stage.restore_deployment('token','/scripts/staging',previous,candidate)
            api.assert_called_once_with('token','POST','/scripts/staging/deployments',{'strategy':'percentage','versions':previous})
            sleep.assert_called_once_with(2)
        with patch.object(stage,'active_deployment',side_effect=[candidate,other]), patch.object(stage.cloud,'cf_request',return_value=None), patch.object(stage.time,'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError,'Active Worker changed during rollback'):
                stage.restore_deployment('token','/scripts/staging',previous,candidate)
            sleep.assert_not_called()

    def test_deployment_api_contract_rejects_invalid_allocations(self):
        from cf.hosted import staging_publish as stage
        old=[{'version_id':'11111111-1111-4111-8111-111111111111','percentage':100}]
        good={'strategy':'percentage','versions':old}
        for invalid in (None,{}, {'strategy':'wrong','versions':old}, {'strategy':'percentage','versions':[]},
                        {'strategy':'percentage','versions':[{'version_id':'bad','percentage':100}]},
                        {'strategy':'percentage','versions':[{'version_id':old[0]['version_id'],'percentage':99}]},
                        {'strategy':'percentage','versions':[{'version_id':old[0]['version_id'],'percentage':True}]},
                        {'strategy':'percentage','versions':[{'version_id':old[0]['version_id'],'percentage':50}]*2}):
            with self.assertRaises(RuntimeError):stage.deployment_versions(invalid)
        with patch.object(stage.cloud,'request',return_value=(200,{},json.dumps({'success':True,'result':{'deployments':[good]}}).encode())) as api:
            self.assertEqual(stage.active_deployment('token','/accounts/account/workers/scripts/'+stage.SCRIPT),old)
            self.assertEqual(api.call_args.kwargs['method'],'GET')
        with patch.object(stage.cloud,'request',return_value=(204,{},b'')):
            self.assertIsNone(stage.cloud.cf_request('token','DELETE','/accounts/account/workers/domains/domain_id'))
        with patch.object(stage.cloud,'request',return_value=(403,{},b'{}')):
            with self.assertRaisesRegex(RuntimeError,r'workers/scripts/\{worker\}/deployments failed \(HTTP 403\)'):
                stage.active_deployment('token','/accounts/account/workers/scripts/'+stage.SCRIPT)

    def test_staging_invitation_link_actual_settings(self):
        import shutil
        executable=shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable: self.skipTest('Chromium unavailable')
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('Playwright unavailable')
        from cf.hosted.cloudflare_account import staging_asset_route, STAGING_ORIGIN
        web=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        settings=(web/'layouts/partials/overlays/settings_panel.html').read_text()
        meta=(web/'layouts/partials/head/meta.html').read_text()
        self.assertIn('property="og:title" content="You\'re invited to CinterForge"',meta)
        self.assertIn('property="og:image" content="{{ "cinterforge-link-preview.png" | absURL }}"',meta)
        image='/cinterforge-link-preview.png'
        self.assertEqual(staging_asset_route('GET',STAGING_ORIGIN+image),(image,True,None))
        self.assertTrue((web/'static'/image.lstrip('/')).is_file())
        code='a'*64
        markup='<html><head><meta property="og:url" content="'+STAGING_ORIGIN+'/"></head><body>'+settings+'</body></html>'
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=executable,args=['--no-sandbox'],timeout=10000)
            try:
                context=browser.new_context()
                page=context.new_page();page.set_default_timeout(5000)
                page.set_content(markup)
                page.add_script_tag(path=web/'static/Code/Components/SettingsPanel.js')
                page.evaluate('''(code)=>{
                    window.CINTERFORGE_PRIVATE_STAGING=true;
                    Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.testClipboard=value;}}});
                    const panel=document.querySelector('#SettingsPanel'),root=panel.querySelector('[data-account-settings]');
                    panel.hidden=root.hidden=root.querySelector('[data-ucreg-users]').hidden=false;
                    const account={role:'admin',csrf_token:'test-csrf'};
                    const accounts={state:{status:'authenticated',account},request:async(path,body,csrf)=>{
                        if(path!=='/api/v1/admin/users'||csrf!=='test-csrf') throw new Error('Unexpected API request');
                        if(body.action==='staging_invite'||body.action==='staging_invite_copy') return {code,expires:Math.floor(Date.now()/1000)+86400};
                        return {staging:true,data:[],invitations:[{label:'Tester',reference:'b'.repeat(64),copyable:1,expires:Math.floor(Date.now()/1000)+86400}]};
                    }};
                    window.testSettings=new AccountSettings({Accounts:accounts},root,panel);
                    testSettings.ucRegSession=account;testSettings.section='account-users';
                    return testSettings.RefreshUCRegUsers(root);
                }''',code)
                self.assertFalse(page.locator('[data-ucreg-invite-copy]').is_visible())
                page.locator('[data-ucreg-invite-label]').fill('Tester')
                page.locator('[data-ucreg-invite-create]').click()
                page.locator('[data-ucreg-invite-copy]').wait_for(state='visible')
                link=STAGING_ORIGIN+'/#invite='+code
                self.assertEqual(page.locator('[data-ucreg-invite-link]').input_value(),link)
                page.locator('[data-ucreg-invite-copy]').click()
                page.wait_for_function("document.querySelector('[data-ucreg-user-status]').textContent==='Invitation link copied.'")
                self.assertEqual(page.evaluate('window.testClipboard'),link)
                page.evaluate("()=>{navigator.clipboard.writeText=async()=>{throw new Error('Clipboard denied');};}")
                page.locator('[data-ucreg-invite-copy]').click()
                page.wait_for_function("document.querySelector('[data-ucreg-user-status]').textContent.startsWith('Clipboard unavailable')")
                self.assertEqual(page.locator('[data-ucreg-invite-link]').evaluate('(e)=>e.value.substring(e.selectionStart,e.selectionEnd)'),link)
                page.locator('[data-ucreg-invite-list] button').filter(has_text='Copy Link').click()
                page.wait_for_function("document.querySelector('[data-ucreg-user-status]').textContent.startsWith('Invitation link ready')")
                self.assertEqual(page.locator('[data-ucreg-invite-link]').input_value(),link)
                page.evaluate("""()=>{
                    window.ClipboardItem=class {constructor(items){this.items=items;}};
                    const request=testSettings.gCinter.Accounts.request;
                    testSettings.gCinter.Accounts.request=async(...args)=>{
                        if(args[1]?.action==='staging_invite_copy'){
                            window.copyResponseReady=false;
                            await new Promise(resolve=>setTimeout(resolve,80));
                            window.copyResponseReady=true;
                        }
                        return request(...args);
                    };
                    navigator.clipboard.write=async items=>{
                        if(window.copyResponseReady)throw new Error('Clipboard activation lost');
                        window.testClipboard=await (await items[0].items['text/plain']).text();
                    };
                }""")
                page.locator('[data-ucreg-invite-list] button').filter(has_text='Copy Link').click()
                page.wait_for_function("document.querySelector('[data-ucreg-user-status]').textContent==='Invitation link copied.'")
                self.assertEqual(page.evaluate('window.testClipboard'),link)
                page.locator('[data-ucreg-invite-list] button').filter(has_text='Revoke invitation').click()
                page.locator('[data-ucreg-invite-copy]').wait_for(state='hidden')
                self.assertEqual(page.locator('[data-ucreg-invite-link]').input_value(),'')
                receiver=context.new_page();receiver.set_default_timeout(5000)
                requests=[]
                receiver.on('request',lambda request:requests.append(request.url))
                receiver.set_content(markup)
                receiver.evaluate('(hash)=>{window.location.hash=hash;}', 'invite='+code)
                receiver.add_script_tag(path=web/'static/Code/Components/SettingsPanel.js')
                receiver.evaluate('''()=>{
                    window.CINTERFORGE_PRIVATE_STAGING=true;
                    const panel=document.querySelector('#SettingsPanel'),root=panel.querySelector('[data-account-settings]');
                    panel.hidden=root.hidden=false;
                    const accounts={state:{status:'anonymous'},request:async(path,body)=>{
                        if(path==='/api/v1/auth/providers') return {providers:['steam'],staging:true};
                        if(path==='/api/v1/auth/start'){window.testEnrollment=body;throw new Error('Fixture provider unavailable');}
                        throw new Error('Unexpected API request');
                    }};
                    window.testSettings=new AccountSettings({Accounts:accounts},root,panel);
                    return testSettings.RenderUCRegProviders(root,accounts.state);
                }''')
                self.assertEqual(receiver.url,'about:blank')
                invitation=receiver.locator('[data-ucreg-staging-invitation] input')
                self.assertEqual(invitation.input_value(),code)
                receiver.evaluate('testSettings.RenderUCRegProviders(testSettings.root,testSettings.gCinter.Accounts.state)')
                self.assertEqual(invitation.input_value(),code)
                receiver.locator('[data-ucreg-provider="steam"]').click()
                receiver.wait_for_function('Boolean(window.testEnrollment)')
                self.assertEqual(receiver.evaluate('window.testEnrollment'),{'provider':'steam','mode':'login','invitation':code})
                self.assertTrue(all(code not in request for request in requests))
                self.assertEqual(invitation.input_value(),code)
                # The same actual Settings component must use the signed-in native
                # authority, not the page's staging metadata, to construct links.
                page.evaluate('''code=>{
                    window.CINTERFORGE_PRIVATE_STAGING=false;window.CINTERFORGE_DESKTOP_HOST=true;
                    testSettings.ucRegSession.account_environment='production';
                    testSettings.ShowStagingInvitationLink(testSettings.root,{code,expires:Math.floor(Date.now()/1000)+3600},testSettings.ucRegSession);
                }''',code)
                self.assertEqual(page.locator('[data-ucreg-invite-link]').input_value(),'https://ucreg.io/#invite='+code)
                page.evaluate('''code=>{
                    testSettings.ucRegSession.account_environment='staging';
                    testSettings.ShowStagingInvitationLink(testSettings.root,{code,expires:Math.floor(Date.now()/1000)+3600},testSettings.ucRegSession);
                }''',code)
                self.assertEqual(page.locator('[data-ucreg-invite-link]').input_value(),link)
                # In production, invitation enrollment does not require separate staging approval.
                receiver.evaluate('''()=>{window.CINTERFORGE_PRIVATE_STAGING=false;window.CINTERFORGE_PUBLIC_PRODUCTION=true;return testSettings.RenderUCRegProviders(testSettings.root,testSettings.gCinter.Accounts.state);}''')
                self.assertIn('using your invitation',receiver.locator('[data-ucreg-linked]').text_content())
            finally: browser.close()

    def test_staging_delete_user_actual_settings(self):
        import shutil
        executable=shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable: self.skipTest('Chromium unavailable')
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('Playwright unavailable')
        web=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        settings=(web/'layouts/partials/overlays/settings_panel.html').read_text()
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=executable,args=['--no-sandbox'],timeout=10000)
            try:
                page=browser.new_page();page.set_default_timeout(5000)
                page.set_content('<body>'+settings+'</body>')
                page.add_script_tag(path=web/'static/Code/Components/SettingsPanel.js')
                page.evaluate('''()=>{
                    const panel=document.querySelector('#SettingsPanel'),root=panel.querySelector('[data-account-settings]');
                    panel.hidden=root.hidden=root.querySelector('[data-ucreg-users]').hidden=false;
                    const account={id:1,role:'admin',csrf_token:'test-csrf'};
                    let users=[{id:1,cinterforge_id:'ADMIN1',email:'owner@example.test',role:'admin',is_active:1},
                               {id:2,cinterforge_id:'TEST01',email:'tester@example.test',role:'member',is_active:1,staging_access:true}];
                    window.deletions=[];
                    const accounts={state:{status:'authenticated',account},request:async(path,body,csrf)=>{
                        if(path!=='/api/v1/admin/users'||csrf!=='test-csrf') throw new Error('Unexpected API request');
                        if(body.action==='delete'){
                            deletions.push(body);
                            if(window.rejectDelete) throw new Error('Fixture rejection');
                            users=users.filter(u=>u.id!==body.id);return {deleted:1};
                        }
                        return {staging:true,data:users,invitations:[]};
                    }};
                    window.testSettings=new AccountSettings({Accounts:accounts},root,panel);
                    testSettings.ucRegSession=account;testSettings.section='account-users';
                    return testSettings.RefreshUCRegUsers(root);
                }''')
                row=page.locator('[data-ucreg-user-rows] tr').filter(has_text='TEST01')
                self.assertEqual(page.locator('[data-ucreg-user-rows] tr').filter(has_text='ADMIN1').get_by_text('Delete user',exact=True).count(),0)
                row.get_by_text('Delete user',exact=True).click()
                self.assertEqual(page.evaluate('deletions.length'),0)
                row.get_by_text('Cancel',exact=True).click()
                self.assertEqual(page.evaluate('deletions.length'),0)
                page.evaluate('window.rejectDelete=true')
                row.get_by_text('Delete user',exact=True).click()
                row.get_by_text('Confirm deletion',exact=True).click()
                page.wait_for_function("document.querySelector('[data-ucreg-user-status]').textContent==='Fixture rejection'")
                row.get_by_text('Delete user',exact=True).wait_for(state='visible')
                page.evaluate('window.rejectDelete=false')
                row.get_by_text('Delete user',exact=True).click()
                row.get_by_text('Confirm deletion',exact=True).click()
                row.wait_for(state='detached')
                self.assertEqual(page.evaluate('deletions.at(-1)'),{'action':'delete','id':2,'confirmation':'TEST01'})
                self.assertIn('Tester deleted',page.locator('[data-ucreg-user-status]').text_content())
            finally: browser.close()

    def test_locked_staging_uses_existing_account_settings(self):
        import shutil
        executable=shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable: self.skipTest('Chromium unavailable')
        try: from playwright.sync_api import sync_playwright
        except ImportError: self.skipTest('Playwright unavailable')
        web=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        settings=(web/'layouts/partials/overlays/settings_panel.html').read_text()
        with sync_playwright() as engine:
            browser=engine.chromium.launch(executable_path=executable,args=['--no-sandbox'],timeout=10000)
            try:
                page=browser.new_page();page.set_default_timeout(5000)
                page.set_content('<body data-staging-public="true" data-staging-locked="true">'+settings+'</body>')
                page.evaluate('''()=>{
                    window.CINTERFORGE_PRIVATE_STAGING=true;
                    window.snapshot=null;window.refreshes=0;
                    // about:blank has opaque storage; provide a tab-scoped storage stand-in.
                    const storage=new Map();Object.defineProperty(window,'sessionStorage',{value:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}});
                    window.fetch=async(path)=>{if(path.endsWith('/accounts/me'))window.refreshes++;return {status:path.endsWith('/providers')||window.snapshot?200:401,ok:path.endsWith('/providers')||!!window.snapshot,json:async()=>path.endsWith('/providers')?{providers:['apple'],staging:true,link_confirmation_required:false}:window.snapshot||{}};};
                }''')
                page.add_script_tag(path=web/'static/Code/Components/SettingsPanel.js')
                page.add_script_tag(path=web/'static/Code/CinterForge.js')
                # Exercise actual staging startup dispatch without inventing a
                # complete built Hugo page in this reference fixture.
                page.evaluate('''()=>{
                    const initialize=Cinter.Initialize;
                    window.entered=false;
                    Cinter.Initialize=function(){if(this._stagingStarted){window.entered=true;return;}return initialize.call(this);};
                    Cinter.Initialize();
                }''')
                page.locator('[data-ucreg-login]').wait_for(state='visible')
                self.assertFalse(page.evaluate('window.entered || Cinter._stagingAdmitted'))
                self.assertEqual(page.evaluate("['Universe','Terminal','Collection','Forge'].filter(name=>Cinter.IsWorkspaceAvailable({name}))"),[])
                page.evaluate('window.CinterSettingsPanel.close()')
                self.assertTrue(page.locator('[data-ucreg-login]').is_visible())
                page.evaluate("window.location.hash='invite='+'b'.repeat(64)")
                page.wait_for_function("document.querySelector('[data-ucreg-staging-invitation] input').value==='b'.repeat(64)")
                self.assertTrue(page.locator('[data-ucreg-login]').is_visible())
                self.assertEqual(page.locator('[data-ucreg-email-heading]').text_content(),'Create account with email')
                self.assertTrue(page.locator('[data-ucreg-confirm-password]').is_visible())
                self.assertEqual(page.locator('[data-ucreg-account-heading]').text_content(),'Sign Up')
                self.assertEqual(page.locator('[data-ucreg-account-status]').text_content(),'Create your CinterForge account')
                apple=page.locator('[data-ucreg-provider="apple"]')
                self.assertIn('Create account with Apple',apple.text_content())
                self.assertFalse(page.evaluate('Boolean(window.location.hash)'))
                # Simulate a back/forward-cache restore with disabled controls.
                page.evaluate("document.querySelector('[data-ucreg-provider=apple]').disabled=true;window.dispatchEvent(new Event('pageshow'))")
                page.wait_for_function("!document.querySelector('[data-ucreg-provider=apple]').disabled")
                self.assertEqual(page.evaluate("sessionStorage.getItem('Cinter.Account.Invitation')"),'b'*64)
                page.evaluate("window.location.hash='invite='+'c'.repeat(64)")
                page.wait_for_function("document.querySelector('[data-ucreg-staging-invitation] input').value==='c'.repeat(64)")
                self.assertFalse(page.evaluate('Boolean(window.location.hash)'))
                page.evaluate("""()=>{
                    const prior=window.fetch;
                    window.fetch=async(path,options)=>{
                        if(path==='/api/v1/auth/signup'){
                            window.signupBody=JSON.parse(options.body);
                            window.snapshot={cinterforge_id:'TEST01',csrf_token:'fixture',email:'tester@example.test',role:'member',owned_skus:[],entitlements:[],staging_access:false};
                            return {status:200,ok:true,json:async()=>({success:true})};
                        }
                        return prior(path,options);
                    };
                }""")
                form=page.locator('[data-ucreg-login]')
                form.locator('[name=email]').fill('tester@example.test')
                form.locator('[name=password]').fill('fixture password 123')
                form.locator('[name=confirm_password]').fill('different password 123')
                form.get_by_role('button',name='Create account',exact=True).click()
                page.wait_for_function("document.querySelector('[data-ucreg-account-status]').textContent==='Passwords do not match.'")
                self.assertFalse(page.evaluate('Boolean(window.signupBody)'))
                form.locator('[name=confirm_password]').fill('fixture password 123')
                form.get_by_role('button',name='Create account',exact=True).click()
                page.wait_for_function('Boolean(window.signupBody)')
                self.assertEqual(page.evaluate('window.signupBody'),{'email':'tester@example.test','password':'fixture password 123','invitation':'c'*64})
                page.locator('[data-ucreg-staging-pending]').wait_for(state='visible')
                self.assertEqual(page.locator('[data-ucreg-account-heading]').text_content(),'Staging access awaiting approval')
                self.assertFalse(page.locator('[data-ucreg-signin-layout]').is_visible())
                self.assertTrue(page.locator('[data-ucreg-logout]').is_visible())
                self.assertFalse(page.evaluate('window.entered || Cinter._stagingAdmitted'))
                self.assertIsNone(page.evaluate("sessionStorage.getItem('Cinter.Account.Invitation')"))
                prior=page.evaluate('window.refreshes')
                page.locator('[data-ucreg-check-staging]').click()
                page.wait_for_function('(prior)=>window.refreshes>prior',arg=prior)
                self.assertTrue(page.locator('[data-ucreg-staging-pending]').is_visible())
            finally: browser.close()


class UCRegPrivateStagingPolicyTests(unittest.IsolatedAsyncioTestCase):
    """Shared SQL policy; synthetic provider responses, not hosted acceptance."""
    async def asyncSetUp(self):
        from cf.hosted.account_api import bootstrap_staging, AccountAPI, login
        from cf.hosted.federation import FederationCore
        from types import SimpleNamespace
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.addCleanup(self.db.close)
        def transaction(operation):
            with self.db:
                return operation(self.db)
        self.transaction = transaction
        self.assertTrue(bootstrap_staging(transaction, 'owner@example.test', 'private stage password'))
        self.assertFalse(bootstrap_staging(transaction, 'owner@example.test', 'private stage password'))
        self.api = AccountAPI(transaction)
        self.origin = 'https://staging.ucreg.io'
        async def provider_http(*args, **kwargs):
            self.fail('Provider HTTP must be explicitly simulated in these reference tests')
        self.federation = FederationCore(transaction,self.origin,{
            'CINTER_AUTH_DISCORD_CLIENT_ID':'123456789012345678'},provider_http)
        token,csrf,_ = login(transaction,'owner@example.test','private stage password',None)
        self.admin = SimpleNamespace(host='staging.ucreg.io',cookies={COOKIE:token},headers={'Origin':self.origin,'X-CSRF-Token':csrf})

    async def test_stripe_sandbox_hosted_session_and_signed_webhook(self):
        from cf.hosted.cloudflare_account import StagingTransport, staging_request, PRODUCTION_ORIGIN
        from cf.hosted.commerce import hosted_commerce, CHECKOUT, CANCEL, WEBHOOK
        from cf.hosted.test_hosted import SimulatedSandboxHTTP, sandbox_settings
        from cf.hosted.ucreg_core import RegistryError
        http = SimulatedSandboxHTTP()
        commerce = hosted_commerce(self.transaction,sandbox_settings(),http)
        transport = StagingTransport(self.transaction,federation=self.federation,commerce=commerce)
        headers = dict(self.admin.headers,Cookie=COOKIE+'='+self.admin.cookies[COOKIE],**{'Content-Type':'application/json'})
        async def post(path,body,fields=headers):
            payload = body if isinstance(body,str) else json.dumps(body)
            return await transport.hosted('POST',self.origin+path,fields,payload,'192.0.2.30')
        for path in (CHECKOUT,CANCEL,WEBHOOK):
            with self.assertRaises(RegistryError) as error:
                staging_request('POST',PRODUCTION_ORIGIN+path,headers,origin=PRODUCTION_ORIGIN)
            self.assertEqual(error.exception.status,404)
        self.assertEqual((await post(CHECKOUT,{'sku':'designer'},dict(headers,Origin='https://evil.example')))['status'],403)
        self.assertEqual((await post(CHECKOUT,{'sku':'designer'},dict(headers,**{'X-CSRF-Token':'0'*64})))['status'],403)
        self.assertEqual((await post(CHECKOUT,{'sku':'designer'},dict(headers,Cookie='')))['status'],401)
        self.assertEqual((await post(CHECKOUT,{'sku':'designer','price_id':'price_forged'}))['status'],400)
        self.assertEqual((await post(CHECKOUT,{'sku':'companion'}))['status'],400)
        self.assertEqual(http.calls,[])
        # Publication probes the actual signature verifier with an invalid event,
        # not a fake payment or order. The probe must be completely read-only.
        import hmac
        stamp = str(int(time.time()))
        signature = hmac.new(commerce.webhook_secret.encode(),stamp.encode()+b'.{}',hashlib.sha256).hexdigest()
        probe = await post(WEBHOOK,'{}',{'Content-Type':'application/json','Stripe-Signature':f't={stamp},v1={signature}'})
        self.assertEqual(probe['status'],400)
        self.assertEqual(json.loads(probe['body']),{'error':'Invalid test webhook event.'})
        self.assertEqual(self.transaction(lambda db: db.execute('SELECT COUNT(*) FROM stripe_events').fetchone()[0]),0)
        self.assertEqual(self.transaction(lambda db: db.execute('SELECT COUNT(*) FROM orders').fetchone()[0]),0)
        self.assertEqual(http.calls,[])
        response = await post(CHECKOUT,{'sku':'designer'})
        self.assertEqual(response['status'],200,response)
        order = json.loads(response['body'])
        async def me():
            response = await transport.hosted('GET',self.origin+'/api/v1/accounts/me',headers,'','192.0.2.30')
            return json.loads(response['body'])
        before = await me()
        self.assertTrue(before['stripe_sandbox_checkout'])
        self.assertEqual(before['stripe_sandbox_pending']['id'],order['order_id'])
        self.assertEqual(before['entitlements'],[])
        self.assertEqual((await post(WEBHOOK,{} ,{'Content-Type':'application/json'}))['status'],400)
        session = http.paid(next(iter(http.sessions)))
        raw,signature = http.event('evt_hosted','checkout.session.completed',session)
        signed = {'Content-Type':'application/json','Stripe-Signature':signature}
        self.assertEqual((await post(WEBHOOK,raw.decode()+' ',signed))['status'],400)
        self.assertEqual((await me())['entitlements'],[])
        self.assertEqual((await post(WEBHOOK,raw.decode(),signed))['status'],200)
        self.assertEqual((await post(WEBHOOK,raw.decode(),signed))['status'],200)
        after = await me()
        self.assertIsNone(after['stripe_sandbox_pending'])
        self.assertEqual(after['entitlements'],['media','voxel'])

    def invitation(self):
        return self.api.users(self.admin,{'action':'staging_invite','label':'Named tester'})['code']

    async def begin(self, code='', *, request=None, mode='login'):
        from types import SimpleNamespace
        from urllib.parse import parse_qs, urlsplit
        from cf.hosted.federation import FLOW_COOKIE
        request = request or SimpleNamespace(host='staging.ucreg.io',cookies={},headers={'Origin':self.origin})
        body = {'mode':mode,'provider':'discord'}
        if code: body['invitation'] = code
        url,browser = await self.federation.begin(request,body)
        state = parse_qs(urlsplit(url).query)['state'][0]
        if code:
            self.assertNotIn(code,url)
        request.cookies[FLOW_COOKIE] = browser
        return request,state

    async def finish(self, flow, subject):
        from unittest.mock import AsyncMock
        request,state = flow
        with patch.object(self.federation,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity(subject,'Tester','same@example.test')):
            token = await self.federation.complete(request,'discord',[('state',state),('code','synthetic')])
        if token: request.cookies[COOKIE] = token
        return request

    async def test_invitation_required_and_one_use(self):
        from cf.hosted.ucreg_core import RegistryError
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(await self.begin(),'111111111111111111')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)
        code = self.invitation()
        pending, competing = await self.begin(code), await self.begin(code)
        request = await self.finish(pending,'111111111111111111')
        account = self.api.account_me(request)
        self.assertEqual(account['role'],'member')
        self.assertEqual(account['owned_skus'],[])
        self.assertIs(account['staging_access'],False)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_grants').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_invitations').fetchone()[0],0)
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(competing,'222222222222222222')
        again = await self.finish(await self.begin(),'111111111111111111')
        self.assertEqual(self.api.account_me(again)['cinterforge_id'],account['cinterforge_id'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)

    async def test_revocation_wins_over_inflight_login_and_preserves_account(self):
        from cf.hosted.ucreg_core import RegistryError
        request = await self.finish(await self.begin(self.invitation()),'111111111111111111')
        account = self.api.account_me(request)
        pending = await self.begin()
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':False})
        with self.assertRaises(RegistryError): self.api.account_me(request)
        returned = await self.finish(pending,'111111111111111111')
        self.assertIs(self.api.account_me(returned)['staging_access'],False)
        code = self.invitation()
        returned = await self.finish(await self.begin(code),'111111111111111111')
        self.assertIs(self.api.account_me(returned)['staging_access'],False)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_invitations').fetchone()[0],1)
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':True})
        self.assertIs(self.api.account_me(returned)['staging_access'],True)
        self.assertEqual(self.api.account_me(returned)['cinterforge_id'],account['cinterforge_id'])

    async def test_delete_tester_releases_provider_for_new_invitation_only(self):
        from cf.hosted.ucreg_core import RegistryError
        from types import SimpleNamespace
        subject = '111111111111111111'
        code = self.invitation()
        member = await self.finish(await self.begin(code),subject)
        account = self.api.account_me(member)
        member.headers['X-CSRF-Token'] = account['csrf_token']
        identifier, old_id = account['id'], account['cinterforge_id']
        self.api.users(self.admin,{'action':'staging_access','id':identifier,'allowed':True})
        linked = await self.finish(await self.begin(request=member,mode='link'),'222222222222222222')
        pending_link = await self.begin(request=member,mode='link')
        body = {'action':'delete','id':identifier,'confirmation':old_id}
        with self.assertRaises(RegistryError): self.api.users(member,body)
        bad_admin = SimpleNamespace(cookies=self.admin.cookies,headers={'Origin':self.origin})
        with self.assertRaisesRegex(RegistryError,'Invalid CSRF'): self.api.users(bad_admin,body)
        with self.assertRaisesRegex(RegistryError,'Confirm the tester'):
            self.api.users(self.admin,dict(body,confirmation='wrong'))
        self.assertEqual(self.api.account_me(linked)['cinterforge_id'],old_id)
        admin = self.api.account_me(self.admin)
        with self.assertRaisesRegex(RegistryError,'last active administrator'):
            self.api.users(self.admin,dict(body,id=admin['id'],confirmation=admin['cinterforge_id']))
        self.transaction(lambda db: db.execute('INSERT INTO credentials(digest,account_id) VALUES (?,?)',('a'*64,old_id)))
        self.assertEqual(self.api.users(self.admin,body)['deleted'],1)
        for request in (member,linked):
            with self.assertRaises(RegistryError): self.api.account_me(request)
        with self.assertRaises(RegistryError): await self.finish(pending_link,'333333333333333333')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM linked_identities WHERE account_id=?',(old_id,)).fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_grants WHERE user_id=?',(identifier,)).fetchone()[0],0)
        self.assertIsNone(self.db.execute('SELECT user_id FROM ucreg_account_links WHERE account_id=?',(old_id,)).fetchone()[0])
        self.assertEqual(self.db.execute('SELECT revoked FROM credentials WHERE account_id=?',(old_id,)).fetchone()[0],1)
        self.assertIsNotNone(self.db.execute('SELECT code FROM publisher_codes WHERE code=?',(old_id,)).fetchone())
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(await self.begin(),subject)
        with self.assertRaisesRegex(RegistryError,'Invalid or expired staging invitation'):
            await self.finish(await self.begin(code),subject)
        new = await self.finish(await self.begin(self.invitation()),subject)
        new_account = self.api.account_me(new)
        self.assertNotEqual(new_account['cinterforge_id'],old_id)
        self.assertNotEqual(new_account['id'],identifier)
        self.assertEqual(new_account['owned_skus'],[])
        with self.assertRaisesRegex(RegistryError,'User not found'):
            self.api.users(self.admin,body)
        self.assertEqual(self.api.account_me(new)['cinterforge_id'],new_account['cinterforge_id'])

    async def test_invitation_copy_and_legacy_hash_only_migration(self):
        from cf.hosted.ucreg_core import RegistryError
        from cf.hosted.account_api import bootstrap_staging
        code = self.invitation()
        reference = digest(code)
        response = self.api.users(self.admin,{'action':'staging_invite_copy','reference':reference})
        self.assertEqual(response['code'],code)
        item = self.api.users(self.admin,{'action':'read'})['invitations'][0]
        self.assertNotIn('copy_code',item)
        self.assertNotIn('code',item)
        self.assertEqual(item['copyable'],1)
        # Recreate the pre-upgrade schema without changing the authoritative fixture rows.
        self.transaction(lambda db: db.execute('ALTER TABLE staging_invitations DROP COLUMN copy_code'))
        self.assertFalse(bootstrap_staging(self.transaction,'owner@example.test','private stage password'))
        item = self.api.users(self.admin,{'action':'read'})['invitations'][0]
        self.assertEqual(item['copyable'],0)
        with self.assertRaisesRegex(RegistryError,'older invitation'):
            self.api.users(self.admin,{'action':'staging_invite_copy','reference':reference})
        request=await self.finish(await self.begin(code),'111111111111111111')
        self.assertIs(self.api.account_me(request)['staging_access'],False)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_invitations').fetchone()[0],0)
        with self.assertRaises(RegistryError): self.api.users(self.admin,{'action':'staging_invite_copy','reference':reference})
        other=self.invitation()
        request.headers['X-CSRF-Token']=self.api.account_me(request)['csrf_token']
        with self.assertRaises(RegistryError): self.api.users(request,{'action':'staging_invite_copy','reference':digest(other)})
        self.api.users(self.admin,{'action':'staging_invite_revoke','reference':digest(other)})
        with self.assertRaises(RegistryError): self.api.users(self.admin,{'action':'staging_invite_copy','reference':digest(other)})

    async def test_invite_revocation_and_expiry_during_provider_return(self):
        from cf.hosted.ucreg_core import RegistryError
        code = self.invitation()
        pending = await self.begin(code)
        self.api.users(self.admin,{'action':'staging_invite_revoke','reference':digest(code)})
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(pending,'111111111111111111')
        code = self.invitation()
        pending = await self.begin(code)
        self.transaction(lambda db: db.execute('UPDATE staging_invitations SET expires=0'))
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(pending,'111111111111111111')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)

    async def test_administrator_only_and_password_access(self):
        from cf.hosted.ucreg_core import RegistryError
        from cf.hosted.account_api import login
        member = await self.finish(await self.begin(self.invitation()),'111111111111111111')
        account = self.api.account_me(member)
        member.headers['X-CSRF-Token']=account['csrf_token']
        with self.assertRaises(RegistryError): self.api.users(member,{'action':'staging_invite','label':'Unauthorized'})
        user = self.api.users(self.admin,{'action':'create','role':'member','email':'password@example.test','password':'stage tester password'})
        from types import SimpleNamespace
        token,csrf,_=login(self.transaction,'password@example.test','stage tester password',None)
        pending = SimpleNamespace(cookies={COOKIE:token},headers={'X-CSRF-Token':csrf})
        self.assertIs(self.api.account_me(pending)['staging_access'],False)
        self.api.logout(pending)
        with self.assertRaises(RegistryError): self.api.account_me(pending)
        self.api.users(self.admin,{'action':'staging_access','id':user['id'],'allowed':True})
        _,_,role=login(self.transaction,'password@example.test','stage tester password',None)
        self.assertEqual(role,'member')
        self.assertTrue(self.api.users(self.admin,{'action':'read'})['staging'])

    async def test_linking_and_api_tokens_cannot_bypass_access(self):
        from types import SimpleNamespace
        from cf.hosted.ucreg_core import RegistryError
        member = await self.finish(await self.begin(self.invitation()),'111111111111111111')
        account = self.api.account_me(member)
        member.headers['X-CSRF-Token'] = account['csrf_token']
        with self.assertRaisesRegex(RegistryError,'Staging access has not been granted'):
            await self.begin(request=member,mode='link')
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':True})
        linked = await self.finish(await self.begin(request=member,mode='link'),'222222222222222222')
        self.assertEqual(self.api.account_me(linked)['cinterforge_id'],account['cinterforge_id'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
        api_token = 'a'*64
        self.transaction(lambda db: db.execute("INSERT INTO api_tokens(token_hash,name,type,scope) VALUES (?,?,'product','cards:read')",(digest(api_token),'Fixture')))
        with self.assertRaisesRegex(RegistryError,'approved tester session'):
            self.api.search(SimpleNamespace(headers={'Authorization':'Bearer '+api_token},cookies={},query={},path='/api/v1/registry/search',remote='127.0.0.1'))
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':False})
        with self.assertRaises(RegistryError): self.api.account_me(linked)

    async def test_invited_password_signup_shared_ledger(self):
        from cf.hosted.ucreg_core import RegistryError
        from cf.hosted.cloudflare_account import StagingTransport, AccountTransport
        transport=StagingTransport(self.transaction, federation=self.federation)
        same={'Origin':self.origin,'Content-Type':'application/json'}
        async def signup(body,headers=None,ip='192.0.2.20'):
            return await transport.hosted('POST',self.origin+'/api/v1/auth/signup',headers or same,json.dumps(body),ip)
        code=self.invitation()
        body={'email':'new@example.test','password':'valid fixture password','invitation':code}
        self.assertEqual((await signup(body,dict(same,Origin='https://evil.example')))['status'],403)
        self.assertEqual(AccountTransport(self.transaction).dispatch('POST','/api/v1/auth/signup',same,json.dumps(body))['status'],404)
        self.assertEqual((await signup(dict(body,invitation='a'*64)))['status'],403)
        self.assertEqual((await signup(dict(body,password='short')))['status'],400)
        self.assertEqual((await signup(dict(body,email='owner@example.test')))['status'],409)
        self.assertEqual((await signup(body,dict(same,Cookie=COOKIE+'='+self.admin.cookies[COOKIE])))['status'],409)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_invitations').fetchone()[0],1)
        competing=await self.begin(code)
        result=await signup(dict(body,role='admin',staging_access=True))
        self.assertEqual(result['status'],200,result)
        self.assertIn('; Secure',result['headers']['Set-Cookie'])
        cookie={'Cookie':result['headers']['Set-Cookie'].split(';')[0]}
        async def get(path):return await transport.hosted('GET',self.origin+path,cookie,'','192.0.2.20')
        me=json.loads((await get('/api/v1/accounts/me'))['body'])
        self.assertEqual(me['email'],body['email']);self.assertEqual(me['role'],'member')
        self.assertIs(me['staging_access'],False)
        self.assertEqual((await get('/api/v1/registry/search'))['status'],403)
        self.assertEqual((await signup(dict(body,email='another@example.test')))['status'],403)
        with self.assertRaisesRegex(RegistryError,'invitation is required'):
            await self.finish(competing,'123456789012345671')
        self.api.users(self.admin,{'action':'staging_access','id':me['id'],'allowed':True})
        self.assertEqual((await get('/api/v1/registry/search'))['status'],200)
        logged=await transport.hosted('POST',self.origin+'/api/v1/auth/login',same,json.dumps(body),'192.0.2.20')
        self.assertEqual(logged['status'],200,logged)
        self.api.users(self.admin,{'action':'delete','id':me['id'],'confirmation':me['cinterforge_id']})
        self.assertEqual((await get('/api/v1/accounts/me'))['status'],401)
        fresh=await signup(dict(body,invitation=self.invitation()))
        self.assertEqual(fresh['status'],200,fresh)
        cookie={'Cookie':fresh['headers']['Set-Cookie'].split(';')[0]}
        renewed=json.loads((await get('/api/v1/accounts/me'))['body'])
        self.assertNotEqual(renewed['cinterforge_id'],me['cinterforge_id'])
        self.assertIs(renewed['staging_access'],False)

    async def test_hosted_ingress_uses_same_ledger_and_secure_sessions(self):
        from cf.hosted.cloudflare_account import StagingTransport
        from cf.hosted.federation import FLOW_COOKIE
        from unittest.mock import AsyncMock
        from urllib.parse import parse_qs, urlsplit
        transport = StagingTransport(self.transaction, federation=self.federation)
        host = self.origin
        same = {'Origin': host, 'Content-Type': 'application/json'}
        async def call(method, path, headers=None, body=None, ip='192.0.2.10'):
            return await transport.hosted(method, host+path, headers or {},
                                          json.dumps(body) if body is not None else '', ip)
        login = await call('POST','/api/v1/auth/login',same,{'email':'owner@example.test','password':'private stage password'})
        self.assertEqual(login['status'],200,login)
        cookie = login['headers']['Set-Cookie']
        self.assertIn('; Secure',cookie)
        self.assertIn('HttpOnly',cookie)
        self.assertNotIn('Domain=',cookie)
        self.assertEqual(login['headers']['Strict-Transport-Security'],'max-age=31536000')
        admin = dict(same,Cookie=cookie.split(';')[0], **{'X-CSRF-Token':json.loads(login['body'])['csrf_token']})
        me = await call('GET','/api/v1/accounts/me',admin)
        self.assertEqual(json.loads(me['body'])['role'],'admin')
        code = json.loads((await call('POST','/api/v1/admin/users',admin,{'action':'staging_invite','label':'Tester'}))['body'])['code']
        begin = await call('POST','/api/v1/auth/start',same,{'mode':'login','provider':'discord','invitation':code})
        self.assertEqual(begin['status'],200,begin)
        flow = begin['headers']['Set-Cookie']
        self.assertTrue(flow.startswith(FLOW_COOKIE+'='))
        self.assertIn('; Secure',flow)
        state = parse_qs(urlsplit(json.loads(begin['body'])['url']).query)['state'][0]
        with patch.object(self.federation,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity('123456789012345679','Tester','tester@example.test')):
            finish = await call('GET','/api/v1/auth/callback/discord?state='+state+'&code=synthetic',{'Cookie':flow.split(';')[0]})
        self.assertEqual(finish['status'],303,finish)
        self.assertIn('; Secure',finish['headers']['Set-Cookie'])
        self.assertIn('; Secure',finish['flow_cookie'])
        member = {'Cookie':finish['headers']['Set-Cookie'].split(';')[0]}
        user = json.loads((await call('GET','/api/v1/accounts/me',member))['body'])
        self.assertEqual(user['role'],'member')
        self.assertIs(user['staging_access'],False)
        self.assertEqual((await call('GET','/api/v1/registry/search',member))['status'],403)
        self.assertEqual((await call('POST','/api/v1/admin/users',dict(same,**member,**{'X-CSRF-Token':user['csrf_token']}),{'action':'read'}))['status'],403)
        self.assertEqual((await call('POST','/api/v1/admin/users',admin,{'action':'staging_access','id':user['id'],'allowed':True}))['status'],200)
        self.assertEqual((await call('GET','/api/v1/registry/search',member))['status'],200)
        self.assertEqual((await call('POST','/api/v1/admin/users',admin,{'action':'staging_access','id':user['id'],'allowed':False}))['status'],200)
        self.assertIn((await call('GET','/api/v1/registry/search',member))['status'],(401,403))

    async def test_hosted_ingress_rejects_private_and_cross_origin_routes(self):
        from cf.hosted.cloudflare_account import StagingTransport
        transport = StagingTransport(self.transaction,federation=self.federation)
        forged = {'Origin':self.origin,'Content-Type':'application/json','X-Cinter-Probe':'secret',
                  'X-Cinter-Native-Federation':'client','X-Cinter-Browser-Origin':self.origin}
        for path in ('/bootstrap','/ready','/seed','/verify','/api/v1/auth/native/java-observation',
                     '/api/v1/auth/callback/unknown','/api/v1/auth/callback/x/apple',
                     '/api/v1/auth/%6cogin'):
            for method in ('GET','POST'):
                reply = await transport.hosted(method,self.origin+path,forged,'{}','192.0.2.10')
                self.assertEqual(reply['status'],404,(path,reply))
        for method, path in (('GET','/api/v1/auth/native/start'), ('GET','/api/v1/auth/native/claim'), ('POST','/api/v1/auth/native/launch')):
            reply = await transport.hosted(method,self.origin+path,forged,'{}','192.0.2.10')
            self.assertEqual(reply['status'],404,reply)
        for method, path in (('POST','/api/v1/auth/native/claim'), ('GET','/api/v1/auth/native/launch')):
            reply = await transport.hosted(method,self.origin+path,forged,'{}','192.0.2.10')
            self.assertEqual(reply['status'],401,reply)
        reply = await transport.hosted('POST',self.origin+'/api/v1/auth/native/start',dict(forged,Origin='https://evil.test'),'{}','192.0.2.10')
        self.assertEqual(reply['status'],403,reply)
        for origin in ('http://staging.ucreg.io','https://ucreg.io','https://staging.ucreg.io.evil.test','https://staging.ucreg.io:443'):
            reply = await transport.hosted('GET',origin+'/api/v1/auth/providers',forged,'','192.0.2.10')
            self.assertEqual(reply['status'],404,reply)
        for origin in ('null','https://evil.test',''):
            reply = await transport.hosted('POST',self.origin+'/api/v1/auth/login',dict(forged,Origin=origin),'{}','192.0.2.10')
            self.assertEqual(reply['status'],403,reply)
        reply = await transport.hosted('GET',self.origin+'/api/v1/registry/search',forged,'','192.0.2.10')
        self.assertEqual(reply['status'],401,reply)
        reply = await transport.hosted('GET',self.origin+'/api/v1/registry/search',dict(forged,Authorization='Bearer '+'a'*64),'','192.0.2.10')
        self.assertEqual(reply['status'],403,reply)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)

    async def test_companion_native_claim_uses_existing_staging_identity(self):
        from cf.hosted.cloudflare_account import StagingTransport, COMPANION_RETURN, NATIVE_FLOW_COOKIE
        from unittest.mock import AsyncMock
        from urllib.parse import urlsplit, parse_qs
        transport = StagingTransport(self.transaction, federation=self.federation)
        same = {'Origin':self.origin,'Content-Type':'application/json'}
        async def call(method, path, headers=None, body=None):
            return await transport.hosted(method,self.origin+path,headers or {},
                                          json.dumps(body) if body is not None else '', '192.0.2.43')
        async def start(mode='login', headers=same):
            reply = await call('POST','/api/v1/auth/native/start',headers,{'mode':mode,'provider':'discord'})
            self.assertEqual(reply['status'],200,reply)
            return json.loads(reply['body'])
        async def launch(flow):
            reply = await call('GET',flow['url'].removeprefix(self.origin))
            self.assertEqual(reply['status'],303,reply)
            proof = reply['headers']['Set-Cookie']
            self.assertTrue(proof.startswith(NATIVE_FLOW_COOKIE+'='))
            self.assertIn('; Secure',proof)
            self.assertNotIn(flow['claim'],reply['headers']['Location'])
            return parse_qs(urlsplit(reply['headers']['Location']).query)['state'][0], proof.split(';')[0]
        async def claim(flow, headers=same, cancel=False):
            return await call('POST','/api/v1/auth/native/claim',headers,{'claim':flow['claim'],'cancel':cancel})
        async def complete(state, proof, subject):
            with patch.object(self.federation,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity(subject,'Fixture','fixture@example.test')):
                return await call('GET','/api/v1/auth/callback/discord?state='+state+'&code=synthetic',{'Cookie':proof})
        # Create the user through the existing invited Web account flow.
        subject = '123456789012345679'
        web = await self.finish(await self.begin(self.invitation()),subject)
        web_account = self.api.account_me(web)
        denied = await call('POST','/api/v1/auth/native/start',same,{'provider':'discord','mode':'login','invitation':self.invitation()})
        self.assertEqual(denied['status'],403,denied)
        flow = await start()
        self.assertEqual(json.loads((await claim(flow))['body'])['status'],'pending')
        state, proof = await launch(flow)
        self.assertEqual((await call('GET',flow['url'].removeprefix(self.origin)))['status'],401)
        self.assertEqual((await complete(state,NATIVE_FLOW_COOKIE+'='+'a'*64,subject))['status'],401)
        reply = await complete(state,proof,subject)
        self.assertEqual(reply['status'],303,reply)
        self.assertEqual(reply['headers']['Location'],COMPANION_RETURN)
        self.assertNotIn(COOKIE+'=',reply['headers'].get('Set-Cookie',''))
        self.assertNotIn(flow['claim'],json.dumps(reply))
        self.assertEqual((await complete(state,proof,subject))['status'],401)
        result = await claim(flow)
        self.assertEqual(result['status'],200,result)
        self.assertEqual(json.loads(result['body'])['status'],'complete')
        self.assertIn('; Secure',result['headers']['Set-Cookie'])
        mobile = {'Cookie':result['headers']['Set-Cookie'].split(';')[0]}
        account = json.loads((await call('GET','/api/v1/accounts/me',mobile))['body'])
        self.assertEqual(account['cinterforge_id'],web_account['cinterforge_id'])
        self.assertIs(account['staging_access'],False)
        self.assertEqual((await call('GET','/api/v1/registry/search',mobile))['status'],403)
        self.assertEqual((await claim(flow))['status'],401)
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':True})
        current = json.loads((await call('GET','/api/v1/accounts/me',mobile))['body'])
        self.assertIs(current['staging_access'],True)
        authenticated = dict(same,**mobile,**{'X-CSRF-Token':current['csrf_token']})
        # Link another verified identity to that exact account, not a new account.
        link = await start('link',authenticated)
        state, proof = await launch(link)
        other = '123456789012345680'
        self.assertEqual((await complete(state,proof,other))['status'],303)
        self.assertEqual((await claim(link))['status'],401) # not the originating session
        linked = await claim(link,authenticated)
        self.assertEqual(json.loads(linked['body'])['status'],'complete')
        self.assertNotIn('Set-Cookie',linked['headers'])
        self.assertEqual(len(json.loads((await call('GET','/api/v1/accounts/me',mobile))['body'])['connected_identities']),2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
        # Normal Web sign-in remains independent of an abandoned native proof.
        ordinary, state = await self.begin()
        from cf.hosted.federation import FLOW_COOKIE
        stale = proof+'; '+FLOW_COOKIE+'='+ordinary.cookies[FLOW_COOKIE]
        response = await complete(state,stale,subject)
        self.assertEqual(response['headers']['Location'],'/?account=1')
        self.assertIn(COOKIE+'=',response['headers']['Set-Cookie'])
        # A cancelled authorization cannot later establish a session.
        cancelled = await start()
        state, proof = await launch(cancelled)
        self.assertEqual(json.loads((await claim(cancelled,cancel=True))['body'])['status'],'cancelled')
        self.assertEqual((await complete(state,proof,subject))['status'],401)
        # A new, uninvited native identity must not enroll itself.
        unknown = await start()
        state, proof = await launch(unknown)
        self.assertEqual((await complete(state,proof,'123456789012345681'))['status'],303)
        self.assertEqual((await claim(unknown))['status'],403)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
        # Revoke staging; the phone credential must no longer authorize data.
        self.api.users(self.admin,{'action':'staging_access','id':account['id'],'allowed':False})
        self.assertIn((await call('GET','/api/v1/registry/search',mobile))['status'],(401,403))

    async def test_native_apple_signed_token_returns_existing_account_and_enrolls_pending(self):
        from cf.hosted.cloudflare_account import StagingTransport
        from cf.hosted.federation import APPLE_COMPANION_AUDIENCE, APPLE_ISSUER
        from cryptography.hazmat.primitives.asymmetric import rsa
        import jwt
        key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())); jwk['kid']='fixture'
        self.federation.config['apple']=('io.example.web','fixture-secret')
        async def provider_http(method,url,**kwargs):
            self.assertEqual((method,url),('GET',APPLE_ISSUER+'/auth/keys'))
            return 200,json.dumps({'keys':[jwk]})
        self.federation.request_http=provider_http
        transport=StagingTransport(self.transaction,federation=self.federation)
        same={'Origin':self.origin,'Content-Type':'application/json'}
        async def post(path, body, headers=None):
            return await transport.hosted('POST',self.origin+path,dict(same,**(headers or {})),json.dumps(body),'192.0.2.44')
        async def challenge(headers=None,mode='login'):
            reply=await post('/api/v1/auth/native/apple/start',{'mode':mode},headers)
            self.assertEqual(reply['status'],200,reply)
            return json.loads(reply['body'])
        def assertion(flow,subject,**changes):
            now=int(time.time())
            return jwt.encode({'iss':APPLE_ISSUER,'aud':APPLE_COMPANION_AUDIENCE,'sub':subject,'nonce':flow['nonce'],
                               'iat':now,'exp':now+300,**changes},key,algorithm='RS256',headers={'kid':'fixture'})
        async def complete(flow,subject,headers=None,**changes):
            return await post('/api/v1/auth/native/apple/complete',{**flow,'identity_token':assertion(flow,subject,**changes)},headers)
        # Link from the existing account, then sign in with the same Apple subject on a second device.
        admin_cookie={'Cookie':COOKIE+'='+self.admin.cookies[COOKIE],'X-CSRF-Token':self.admin.headers['X-CSRF-Token']}
        linked=await challenge(admin_cookie,'link')
        self.assertEqual((await complete(linked,'existing-apple',admin_cookie))['status'],200)
        existing=await challenge()
        reply=await complete(existing,'existing-apple')
        self.assertEqual(reply['status'],200,reply)
        self.assertEqual((await complete(existing,'existing-apple'))['status'],401)
        cookie={'Cookie':reply['headers']['Set-Cookie'].split(';')[0]}
        result=await transport.hosted('GET',self.origin+'/api/v1/accounts/me',cookie,'','192.0.2.44')
        self.assertEqual(json.loads(result['body'])['cinterforge_id'],self.api.account_me(self.admin)['cinterforge_id'])
        # Wrong audience or nonce cannot enroll; nor can an existing flow be replayed.
        count=self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        for changes in ({'aud':'io.example.web'},{'nonce':'different'},{'exp':int(time.time())-1}):
            flow=await challenge(); denied=await complete(flow,'unverified',**changes)
            self.assertEqual(denied['status'],401,denied)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],count)
        flow=await challenge(); reply=await complete(flow,'first-ios-user')
        self.assertEqual(reply['status'],200,reply)
        mobile={'Cookie':reply['headers']['Set-Cookie'].split(';')[0]}
        me=await transport.hosted('GET',self.origin+'/api/v1/accounts/me',mobile,'','192.0.2.44')
        self.assertIs(json.loads(me['body'])['staging_access'],False)
        self.assertEqual((await transport.hosted('GET',self.origin+'/api/v1/registry/search',mobile,'','192.0.2.44'))['status'],403)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],count+1)
        self.assertEqual((await complete(await challenge(),'first-ios-user'))['status'],200)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM users').fetchone()[0],count+1)

    async def test_discord_comms_grant_follows_account_and_refreshes_once(self):
        from cf.hosted.cloudflare_account import StagingTransport
        from cf.hosted.federation import FLOW_COOKIE, DISCORD_COMMS_SCOPE
        from urllib.parse import urlsplit,parse_qs
        from types import SimpleNamespace
        import asyncio
        subject='123456789012345679'
        transport=StagingTransport(self.transaction,federation=self.federation)
        account=self.api.account_me(self.admin)['cinterforge_id']
        self.db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)',('discord',subject,account));self.db.commit()
        headers={'Origin':self.origin,'Content-Type':'application/json','Cookie':COOKIE+'='+self.admin.cookies[COOKIE], 'X-CSRF-Token':self.admin.headers['X-CSRF-Token']}
        async def sdk(headers=headers):
            return await transport.hosted('POST',self.origin+'/api/v1/auth/native/discord/session',headers,'{}','192.0.2.45')
        self.assertEqual(json.loads((await sdk())['body'])['status'],'consent_required')
        self.assertEqual((await sdk({'Origin':self.origin,'Content-Type':'application/json'}))['status'],401)
        self.assertEqual((await sdk({k:v for k,v in headers.items() if k!='X-CSRF-Token'}))['status'],403)
        refreshes=[]
        async def provider_http(method,url,*,data=None,headers=None):
            if method=='POST':
                if data['grant_type']=='refresh_token':
                    refreshes.append(data['refresh_token']); await asyncio.sleep(0.01)
                    return 200,json.dumps({'access_token':'renewed-access','refresh_token':'renewed-refresh','expires_in':3600,'token_type':'Bearer','scope':DISCORD_COMMS_SCOPE})
                return 200,json.dumps({'access_token':'fixture-access','refresh_token':'fixture-refresh','expires_in':3600,'token_type':'Bearer','scope':DISCORD_COMMS_SCOPE})
            self.assertEqual(headers,{'Authorization':'Bearer fixture-access'})
            return 200,json.dumps({'id':subject,'username':'Fixture Discord'})
        self.federation.request_http=provider_http
        url,proof=await self.federation.begin(self.admin,{'provider':'discord','mode':'link','resource':'discord_comms'})
        query=parse_qs(urlsplit(url).query)
        self.assertEqual(query['scope'],[DISCORD_COMMS_SCOPE])
        self.admin.cookies[FLOW_COOKIE]=proof
        await self.federation.complete(self.admin,'discord',[('state',query['state'][0]),('code','verified-fixture')])
        first=await sdk();self.assertEqual(first['status'],200,first)
        self.assertEqual(json.loads(first['body'])['access_token'],'fixture-access')
        self.assertNotIn('fixture-refresh',first['body']);self.assertEqual(first['headers']['Cache-Control'],'no-store')
        profile=self.api.account_me(self.admin)
        self.assertTrue(profile['discord_comms_authorized']);self.assertNotIn('fixture-access',json.dumps(profile))
        # A second CinterForge session obtains the same account's grant without Discord login.
        from cf.hosted.account_api import login
        token,csrf,_=login(self.transaction,'owner@example.test','private stage password',None)
        second={**headers,'Cookie':COOKIE+'='+token,'X-CSRF-Token':csrf}
        self.assertEqual(json.loads((await sdk(second))['body'])['access_token'],'fixture-access')
        raw=self.db.execute("SELECT discord_grant FROM linked_identities WHERE provider='discord'").fetchone()[0]
        grant=json.loads(raw);grant['expiry']=int(time.time())-1
        self.db.execute("UPDATE linked_identities SET discord_grant=? WHERE provider='discord'",(json.dumps(grant),));self.db.commit()
        one,two=await asyncio.gather(sdk(),sdk(second))
        self.assertEqual([json.loads(x['body'])['access_token'] for x in (one,two)],['renewed-access','renewed-access'])
        self.assertEqual(refreshes,['fixture-refresh'])
        self.db.execute("DELETE FROM linked_identities WHERE provider='discord'");self.db.commit()
        self.assertEqual(json.loads((await sdk(second))['body'])['status'],'not_linked')

    async def test_hosted_rate_limit_survives_transport_restart(self):
        from cf.hosted.cloudflare_account import StagingTransport
        from cf.hosted.ucreg_core import RegistryError
        first = StagingTransport(self.transaction,federation=self.federation)
        for _ in range(10):
            first.rate_client('POST','/api/v1/auth/login','2001:db8:abcd:1::1')
        second = StagingTransport(self.transaction,federation=self.federation)
        with self.assertRaisesRegex(RegistryError,'Too many requests'):
            second.rate_client('POST','/api/v1/auth/login','2001:db8:abcd:1::9')
        second.rate_client('POST','/api/v1/auth/login','2001:db8:abcd:2::1')
        with self.assertRaisesRegex(RegistryError,'Missing verified edge client address'):
            second.rate_client('POST','/api/v1/auth/login',None)
        self.transaction(lambda db: db.execute('UPDATE staging_rate_limits SET expires=0'))
        second.rate_client('POST','/api/v1/auth/login','2001:db8:abcd:1::9')
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM staging_rate_limits').fetchone()[0],1)

    async def test_production_invitation_and_ledger_isolation(self):
        from cf.hosted.account_api import bootstrap_staging, login, AccountAPI
        from cf.hosted.federation import FederationCore
        from cf.hosted.cloudflare_account import StagingTransport, staging_asset_route, PRODUCTION_ORIGIN
        from cf.hosted.ucreg_core import RegistryError
        from types import SimpleNamespace
        with sqlite3.connect(':memory:') as db:
            db.row_factory=sqlite3.Row
            def txn(operation):
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    return operation(db)
            self.assertTrue(bootstrap_staging(txn,'pete@example.test','production fixture password',production=True))
            self.assertFalse(bootstrap_staging(txn,'pete@example.test','different fixture password',production=True))
            self.assertEqual(db.execute('SELECT email,role FROM users').fetchall()[0][:],('pete@example.test','admin'))
            with self.assertRaises(RegistryError): bootstrap_staging(txn,'owner@example.test','stage fixture password')
            with self.assertRaises(RegistryError): bootstrap_staging(self.transaction,'pete@example.test','production fixture password',production=True)
            core=FederationCore(txn,PRODUCTION_ORIGIN,{'CINTER_AUTH_DISCORD_CLIENT_ID':'123456789012345678'},None)
            transport=StagingTransport(txn,federation=core)
            with self.assertRaises(RuntimeError): StagingTransport(self.transaction,federation=core)
            token,csrf,_=login(txn,'pete@example.test','production fixture password',None)
            admin=SimpleNamespace(host='ucreg.io',cookies={COOKIE:token},headers={'Origin':PRODUCTION_ORIGIN,'X-CSRF-Token':csrf})
            api=AccountAPI(txn)
            self.assertTrue(api.account_me(admin)['staging_access'])
            async def call(method,path,headers=None,body=None):
                return await transport.hosted(method,PRODUCTION_ORIGIN+path,headers or {},json.dumps(body) if body is not None else '', '192.0.2.30')
            same={'Origin':PRODUCTION_ORIGIN,'Content-Type':'application/json'}
            user={'email':'new@example.test','password':'new fixture password'}
            self.assertEqual((await call('POST','/api/v1/auth/signup',same,user))['status'],403)
            self.assertEqual((await call('GET','/api/v1/accounts/me'))['status'],401)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],1)
            self.assertTrue(staging_asset_route('GET',PRODUCTION_ORIGIN+'/api/universe/initialize',origin=PRODUCTION_ORIGIN)[1])
            self.assertFalse(staging_asset_route('GET',self.origin+'/api/universe/initialize')[1])
            self.assertFalse(staging_asset_route('GET',PRODUCTION_ORIGIN+'/terminal-games/index.html',origin=PRODUCTION_ORIGIN)[1])
            code=api.users(admin,{'action':'staging_invite','label':'Fixture'})['code']
            enrolled=await call('POST','/api/v1/auth/signup',same,dict(user,invitation=code))
            self.assertEqual(enrolled['status'],200,enrolled)
            cookie={'Cookie':enrolled['headers']['Set-Cookie'].split(';')[0]}
            me=json.loads((await call('GET','/api/v1/accounts/me',cookie))['body'])
            self.assertTrue(me['staging_access']); self.assertEqual(me['role'],'member')
            self.assertEqual((await call('POST','/api/v1/auth/signup',same,dict(user,email='other@example.test',invitation=code)))['status'],403)
            flow=await call('POST','/api/v1/auth/native/start',same,{'mode':'login','provider':'discord','client':'desktop'})
            self.assertEqual(flow['status'],200,flow)
            flow=json.loads(flow['body'])
            launch=await call('GET',flow['url'].removeprefix(PRODUCTION_ORIGIN))
            self.assertEqual(launch['status'],303,launch)
            from urllib.parse import parse_qs, urlsplit
            from unittest.mock import AsyncMock
            state=parse_qs(urlsplit(launch['headers']['Location']).query)['state'][0]
            with patch.object(core,'verified_identity',new_callable=AsyncMock,return_value=VerifiedIdentity('123456789012345678','Unknown','unknown@example.test')):
                result=await call('GET','/api/v1/auth/callback/discord?state='+state+'&code=synthetic',{'Cookie':launch['headers']['Set-Cookie'].split(';')[0]})
            self.assertEqual(result['status'],200,result)
            self.assertNotIn('Location',result['headers'])
            denied=await call('POST','/api/v1/auth/native/claim',same,{'claim':flow['claim']})
            self.assertEqual(denied['status'],403,denied)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
            # Exercise the production ingress across independent Web, desktop,
            # and Companion sessions. Only external Discord HTTP is simulated.
            from cf.hosted.federation import DISCORD_COMMS_SCOPE
            from cf.hosted.cloudflare_account import COMPANION_RETURN
            subject = '123456789012345679'
            async def discord_http(method, url, *, data=None, headers=None):
                if method == 'POST':
                    self.assertEqual(data['redirect_uri'], PRODUCTION_ORIGIN+'/api/v1/auth/callback/discord')
                    return 200, json.dumps({'access_token':'fixture-access','refresh_token':'fixture-refresh',
                        'expires_in':3600,'token_type':'Bearer','scope':DISCORD_COMMS_SCOPE})
                self.assertEqual(headers, {'Authorization':'Bearer fixture-access'})
                return 200, json.dumps({'id':subject,'username':'Production fixture'})
            core.request_http = discord_http
            web = {**same, **cookie, 'X-CSRF-Token':me['csrf_token']}
            for resource in ('', 'discord_comms'):
                start = await call('POST','/api/v1/auth/start',web,
                    {'mode':'link','provider':'discord','resource':resource})
                self.assertEqual(start['status'],200,start)
                query = parse_qs(urlsplit(json.loads(start['body'])['url']).query)
                if resource:
                    self.assertEqual(query['scope'],[DISCORD_COMMS_SCOPE])
                proof = start['flow_cookie'].split(';')[0]
                callback = await call('GET','/api/v1/auth/callback/discord?state='+query['state'][0]+'&code=fixture',
                    {'Cookie':cookie['Cookie']+'; '+proof})
                self.assertEqual(callback['status'],303,callback)
            devices = [web]
            for client in ('desktop','companion'):
                started = await call('POST','/api/v1/auth/native/start',same,
                    {'mode':'login','provider':'discord','client':client})
                self.assertEqual(started['status'],200,started)
                flow = json.loads(started['body'])
                launch = await call('GET',flow['url'].removeprefix(PRODUCTION_ORIGIN))
                self.assertEqual(launch['status'],303,launch)
                state = parse_qs(urlsplit(launch['headers']['Location']).query)['state'][0]
                callback = await call('GET','/api/v1/auth/callback/discord?state='+state+'&code=fixture',
                    {'Cookie':launch['headers']['Set-Cookie'].split(';')[0]})
                self.assertEqual(callback['status'],303 if client=='companion' else 200,callback)
                if client=='companion': self.assertEqual(callback['headers']['Location'],COMPANION_RETURN)
                claimed = await call('POST','/api/v1/auth/native/claim',same,{'claim':flow['claim']})
                self.assertEqual(claimed['status'],200,claimed)
                device = {**same,'Cookie':claimed['headers']['Set-Cookie'].split(';')[0]}
                snapshot = await call('GET','/api/v1/accounts/me',device)
                self.assertEqual(snapshot['status'],200,snapshot)
                device['X-CSRF-Token'] = json.loads(snapshot['body'])['csrf_token']
                devices.append(device)
            self.assertEqual(len({device['Cookie'] for device in devices}),3)
            async def snapshots(expected):
                for device in devices:
                    reply = await call('GET','/api/v1/accounts/me',device)
                    self.assertEqual(reply['status'],200,reply)
                    profile = json.loads(reply['body'])
                    self.assertEqual(profile['cinterforge_id'],me['cinterforge_id'])
                    self.assertEqual(profile['entitlements'],expected)
                    self.assertTrue(profile['discord_comms_authorized'])
                    self.assertNotIn('fixture-access',reply['body'])
                    self.assertNotIn('fixture-refresh',reply['body'])
                    self.assertEqual([i['reference'] for i in profile['connected_identities'] if i['provider']=='discord'],
                                     [Accounts.identity_reference('discord',subject)])
            await snapshots([])
            for device in devices:
                grant = await call('POST','/api/v1/auth/native/discord/session',device,{})
                self.assertEqual(grant['status'],200,grant)
                self.assertEqual(json.loads(grant['body'])['access_token'],'fixture-access')
                self.assertNotIn('fixture-refresh',grant['body'])
                self.assertEqual(grant['headers']['Cache-Control'],'no-store')
            authority = {**same,'Cookie':COOKIE+'='+token,'X-CSRF-Token':csrf}
            for action,sku,expected in (('grant','developer',['code','publisher']),
                                       ('grant','code',['code','publisher']),
                                       ('revoke','developer',['code']),('revoke','code',[])):
                body = {'action':action,'id':me['id'],'sku':sku,'reason':'Production acceptance fixture'}
                self.assertEqual((await call('POST','/api/v1/admin/licenses',devices[1],body))['status'],403)
                result = await call('POST','/api/v1/admin/licenses',authority,body)
                self.assertEqual(result['status'],200,result)
                self.assertEqual(json.loads(result['body'])['entitlements'],expected)
                await snapshots(expected)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],2)
            # Revocation invalidates all three sessions and their SDK-token requests.
            result = await call('POST','/api/v1/admin/users',authority,
                {'action':'staging_access','id':me['id'],'allowed':False})
            self.assertEqual(result['status'],200,result)
            for device in devices:
                self.assertEqual((await call('GET','/api/v1/accounts/me',device))['status'],401)
                self.assertEqual((await call('POST','/api/v1/auth/native/discord/session',device,{}))['status'],401)

    async def test_staging_never_converts_existing_local_ledger(self):
        from cf.hosted.account_api import bootstrap_local, bootstrap_staging
        from cf.hosted.ucreg_core import RegistryError, staging_mode
        with self.assertRaisesRegex(RegistryError,'Staging ledger cannot be used'):
            bootstrap_local(self.transaction,'local@example.test','local admin password')
        with sqlite3.connect(':memory:') as other:
            other.row_factory=sqlite3.Row
            def transaction(callback):
                with other: return callback(other)
            bootstrap_local(transaction,'local@example.test','local admin password')
            self.assertFalse(transaction(staging_mode))
            with self.assertRaisesRegex(RegistryError,'non-staging ledger'):
                bootstrap_staging(transaction,'owner@example.test','private stage password')
            self.assertFalse(transaction(staging_mode))

class UCRegStorageTests(unittest.TestCase):
    def test_canonical_local_port(self):
        root=Path(__file__).resolve().parents[3]
        lifecycle=runpy.run_path(str(root/'CinterForgeWebApp/Cinter'))
        self.assertEqual(PORT,20350)
        self.assertEqual(lifecycle['UCREG_PORT'],PORT)
        self.assertEqual(lifecycle['WEBAPP_PORT'],20380)
        self.assertEqual(lifecycle['HUGO_PORT'],20381)
        self.assertNotEqual(PORT,20340)

    def test_shared_runtimeenv_dependency_repair(self):
        import subprocess, contextlib, io
        from unittest.mock import Mock
        root = Path(__file__).resolve().parents[3]
        lifecycle = runpy.run_path(str(root/'CinterForgeWebApp/Cinter'))
        require = lifecycle['require_environment']
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)/'RuntimeEnv'
            python = runtime/'python/bin/cinter-python'
            python.parent.mkdir(parents=True)
            python.touch()
            for results, archive, builds, succeeds in (
                    ([0], None, False, True),
                    ([1, 0], None, True, True),
                    ([1, 0], (runtime/'RuntimeEnv.zip', {}), False, True),
                    ([1, 1], (runtime/'RuntimeEnv.zip', {}), False, False)):
                with self.subTest(results=results, archive=archive):
                    owner = Mock()
                    owner._server_environment_target.return_value = ('linux', 'x64')
                    owner._server_environment_root.return_value = runtime
                    owner.runtime_python_environment.return_value = {'PYTHONNOUSERSITE':'1'}
                    execute = Mock()
                    accepted = Mock(return_value=archive)
                    with patch.dict(require.__globals__, {'runtime_owner': lambda: owner, 'execute': execute,
                                                          'accepted_account_archive': accepted}), \
                            patch.object(subprocess, 'run', side_effect=[subprocess.CompletedProcess([], code, 'RuntimeEnv verified\n' if code == 0 else '', 'fixture diagnostic' if code else '') for code in results]) as probe, \
                            contextlib.redirect_stdout(io.StringIO()) as captured:
                        if succeeds:
                            self.assertEqual(require(), python)
                        else:
                            with self.assertRaisesRegex(RuntimeError, 'No repeated rebuild'):
                                require()
                    self.assertNotIn('fixture diagnostic', captured.getvalue())
                    self.assertNotIn('probe failed', captured.getvalue())
                    self.assertEqual(probe.call_count, len(results))
                    for call in probe.call_args_list:
                        self.assertEqual(call.args[0][:4], [str(python), '-B', '-I', '-c'])
                        self.assertEqual(call.kwargs['cwd'], runtime)
                        self.assertEqual(call.kwargs['env'], {'PYTHONNOUSERSITE':'1'})
                    owner._server_environment_root.assert_called_once_with(lifecycle['BUILDS'])
                    execute.assert_not_called()
                    if builds:
                        owner.prepare_local_runtimeenv.assert_called_once_with(lifecycle['BUILDS'], 'linux')
                    else:
                        owner.prepare_local_runtimeenv.assert_not_called()
                    if results[0] == 0:
                        owner.prepare_runtime_environment.assert_not_called()
                        accepted.assert_not_called()
                    else:
                        owner.prepare_runtime_environment.assert_called_once_with(lifecycle['BUILDS'], 'linux')

    def test_local_acceptance_never_builds_runtime(self):
        from unittest.mock import Mock
        import subprocess
        lifecycle=runpy.run_path(str(Path(__file__).resolve().parents[3]/'CinterForgeWebApp/Cinter'))
        require=lifecycle['require_environment']
        with tempfile.TemporaryDirectory() as directory:
            runtime=Path(directory)/'RuntimeEnv'; python=runtime/'python/bin/cinter-python'
            python.parent.mkdir(parents=True); python.touch()
            owner=Mock(); owner._server_environment_target.return_value=('linux','x64'); owner._server_environment_root.return_value=runtime; owner.runtime_python_environment.return_value={}
            execute=Mock(); accepted=Mock()
            with patch.dict(require.__globals__, {'runtime_owner':lambda:owner, 'execute':execute, 'accepted_account_archive':accepted}), patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','missing bcrypt')):
                with self.assertRaisesRegex(RuntimeError,'not ready for Test'):
                    lifecycle['test']()
            execute.assert_not_called(); accepted.assert_not_called(); owner.prepare_local_runtimeenv.assert_not_called(); owner.prepare_runtime_environment.assert_not_called()

    def test_accepted_account_archive_requires_current_pins(self):
        import zipfile
        from unittest.mock import Mock
        root = Path(__file__).resolve().parents[3]
        lifecycle = runpy.run_path(str(root/'CinterForgeWebApp/Cinter'))
        pins = lifecycle['account_pins']()
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory)/'RuntimeEnv.zip'
            owner = Mock()
            owner._runtime_owner_archive.return_value = archive
            owner._cached_runtime_candidate.return_value = (archive, {'verified': True})
            for omitted in (None, 'bcrypt'):
                wheels = {f'{name}-{version}-py3-none-any.whl': 'fixture' for name, version in pins.items() if name != omitted}
                with zipfile.ZipFile(archive, 'w') as payload:
                    payload.writestr('manifest.json', json.dumps({'wheels': wheels}))
                result = lifecycle['accepted_account_archive'](owner, 'linux', pins)
                if omitted:
                    self.assertIsNone(result)
                else:
                    self.assertEqual(result, (archive, {'verified': True}))

    def test_runtimeenv_consumer_python_isolation(self):
        import subprocess, sys
        root = Path(__file__).resolve().parents[3]
        lifecycle = runpy.run_path(str(root/'CinterForgeWebApp/Cinter'))
        owner = lifecycle['runtime_owner']()
        poisoned = dict(os.environ, PYTHONPATH='/invalid', PYTHONHOME='/invalid',
                        PYTHONEXECUTABLE='/invalid', __PYVENV_LAUNCHER__='/invalid',
                        VIRTUAL_ENV='/invalid', DYLD_LIBRARY_PATH='/invalid')
        clean = owner.runtime_python_environment(poisoned)
        for key in ('PYTHONPATH','PYTHONHOME','PYTHONEXECUTABLE','__PYVENV_LAUNCHER__','VIRTUAL_ENV','DYLD_LIBRARY_PATH'):
            self.assertNotIn(key, clean)
        self.assertEqual(clean['PYTHONNOUSERSITE'], '1')
        result = subprocess.run([sys.executable, '-B', '-I', '-c', 'import sys; print(sys.executable)'],
                                env=clean, capture_output=True, text=True, check=True)
        self.assertEqual(Path(result.stdout.strip()).resolve(), Path(sys.executable).resolve())
        from unittest.mock import Mock
        execute = Mock()
        run = lifecycle['runtime_execute']
        with patch.dict(run.__globals__, {'execute':execute, 'runtime_owner':lambda:owner}):
            run(sys.executable, '-m', 'cf.hosted.ucreg', cwd=root, env=poisoned)
        self.assertEqual(execute.call_args.args[1:4], ('-B','-E','-s'))
        self.assertNotIn('PYTHONHOME', execute.call_args.kwargs['env'])

    def test_runtimeenv_account_dependencies_are_canonical(self):
        from cf.build_cinterforge.runtime import developer_runtime_bundle as runtime
        requirements = (Path(__file__).resolve().parents[2]/'requirements.txt').read_text()
        names = {'aiohttp', 'bcrypt', 'pyjwt', 'cryptography'}
        for inform in (False, True):
            selected = runtime._runtime_requirements_text(requirements, inform=inform).splitlines()
            self.assertEqual(names, {line.split('==', 1)[0].lower() for line in selected} & names)
        self.assertNotIn('aiohttp==', (Path(__file__).parent/'requirements.txt').read_text())

    def test_existing_database_migrates_without_replacing_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'v1.sqlite3'
            password=password_hash('local admin password')
            cookie=secrets.token_hex(32)
            csrf=secrets.token_hex(32)
            with sqlite3.connect(path) as db:
                db.executescript(SCHEMA)
                db.execute('INSERT INTO users(id,email,password_hash,role) VALUES (7,?,?,?)',('admin@example.test',password,'admin'))
                db.execute('INSERT INTO sessions(digest,user_id,session_version,csrf,expires) VALUES (?,?,?,?,?)',(digest(cookie),7,0,csrf,int(time.time())+3600))
                db.execute('INSERT INTO cards(name) VALUES (?)',('Existing card',))
                db.execute('INSERT INTO assets(uci,name,type,user_id,pub_id) VALUES (?,?,?,?,?)',('old','Legacy','CARD','OLDUSR','OLDPUB'))
                db.execute('INSERT INTO api_tokens(token_hash,name,type,scope) VALUES (?,?,?,?)',(digest('a'*64),'Existing token','user','cards:read'))
            # Inject a failure after DDL to prove no partial migration persists.
            with patch.object(Accounts,'allocate_account',side_effect=RuntimeError('injected failure')):
                with self.assertRaisesRegex(RuntimeError,'injected failure'):
                    Registry(path)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT version FROM ucreg_schema').fetchone()[0],1)
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='accounts'").fetchone())
            registry=Registry(path)
            with registry.transaction() as db:
                self.assertEqual(db.execute('SELECT version FROM ucreg_schema').fetchone()[0],2)
                self.assertEqual(tuple(db.execute('SELECT id,email,password_hash,role FROM users').fetchone()),(7,'admin@example.test',password,'admin'))
                self.assertEqual(tuple(db.execute('SELECT digest,user_id,csrf FROM sessions').fetchone()),(digest(cookie),7,csrf))
                self.assertEqual(db.execute('SELECT name FROM cards').fetchone()[0],'Existing card')
                self.assertEqual(db.execute('SELECT name FROM assets').fetchone()[0],'Legacy')
                self.assertEqual(db.execute('SELECT token_hash FROM api_tokens').fetchone()[0],digest('a'*64))
                code=db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=7').fetchone()[0]
                reserved={r[0] for r in db.execute('SELECT code FROM publisher_codes WHERE account_id IS NULL')}
                self.assertTrue({'OLDUSR','OLDPUB','WIZCST','POKEMN','KONAMI'}<=reserved)
                self.assertNotIn(code,reserved)
                self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
            with Registry(path).transaction() as db:
                self.assertEqual(db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=7').fetchone()[0],code)
                self.assertEqual(db.execute('SELECT count(*) FROM accounts').fetchone()[0],1)

    def test_license_schema_migration_preserves_existing_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'db.sqlite3'
            registry = Registry.initialize(path,'admin@example.test','local admin password')
            with registry.transaction() as db:
                code = db.execute('SELECT account_id FROM ucreg_account_links').fetchone()[0]
                db.execute('DROP TABLE license_grants')
                db.execute("UPDATE settings SET value='1' WHERE name='schema_version'")
            # Failure during schema installation rolls back DDL and version.
            from cf.hosted import accounts as model
            with patch.object(model, 'GRANT_SCHEMA', model.GRANT_SCHEMA+'INVALID SQL;'):
                with self.assertRaises(sqlite3.OperationalError):
                    Registry(path)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT value FROM settings WHERE name='schema_version'").fetchone()[0],'1')
                self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='license_grants'").fetchone())
            with Registry(path).transaction() as db:
                self.assertEqual(db.execute("SELECT value FROM settings WHERE name='schema_version'").fetchone()[0],'2')
                self.assertEqual(db.execute('SELECT account_id FROM ucreg_account_links').fetchone()[0],code)
                self.assertEqual(Accounts.license_snapshot(db,code)['entitlements'],[])

    def test_product_mapping_matches_store_and_native_test_grants(self):
        from cf.hosted.accounts import LICENSE_PRODUCTS
        root = Path(__file__).resolve().parents[3]
        from cf.hosted.store_catalog import load_catalog
        store = load_catalog()['products']
        # Kevin's standalone WebApp test does not require Terminal source.
        from cf.hosted.accounts import CAPABILITIES
        native_source = root/'CinterForgeTerminal/webapp/runtime/CinterForgeCapabilities.py'
        if native_source.is_file():
            self.assertEqual(LICENSE_PRODUCTS,runpy.run_path(str(native_source))['_TEST_PRODUCTS'])
        self.assertEqual(set(LICENSE_PRODUCTS),{key for key in store if key not in ('terminal','companion')})
        for sku, capabilities in LICENSE_PRODUCTS.items():
            self.assertEqual(capabilities, set(store[sku].get('includes',[sku])) & CAPABILITIES)

    def test_standalone_accounts_allocator_remains_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'accounts.sqlite3'
            accounts=Accounts.initialize(path,['WIZCST','POKEMN','KONAMI','LEGACY'],10)
            token=secrets.token_hex(32)
            profile=accounts.enroll(token)
            code=profile['cinterforge_id']
            self.assertEqual(Accounts(path).enroll(token),profile)
            self.assertEqual(accounts.authenticate(token),code)
            with self.assertRaises(AccountError):
                accounts.authenticate(code)
            accounts.bind_verified_identity(code,'google','test-verified-subject')
            new_device=secrets.token_hex(32)
            self.assertEqual(accounts.sign_in_verified_identity('google','test-verified-subject',new_device)['cinterforge_id'],code)
            self.assertEqual(accounts.authenticate(new_device),code)
            self.assertEqual(accounts.register_code(code,'MYCODE')['active_publisher_code'],'MYCODE')

    def test_legacy_hashes(self):
        salt=b'legacy test salt'
        password='legacy password'
        key=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,200000)
        self.assertTrue(verify_password(password,f'pbkdf2:{salt.hex()}:{key.hex()}'))
        self.assertFalse(verify_password('wrong',f'pbkdf2:{salt.hex()}:{key.hex()}'))
        import bcrypt
        hashed=bcrypt.hashpw(password.encode(),bcrypt.gensalt(rounds=4)).decode().replace('$2b$','$2y$')
        for prefix in ('','bcrypt:','passlib:'):
            self.assertTrue(verify_password(password,prefix+hashed))
            self.assertFalse(verify_password('wrong',prefix+hashed))

    def test_prepare_local_creates_private_credentials_once_and_preserves_identity(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Data' / 'ucreg.sqlite3'
            registry = Registry.prepare_local(path)
            receipt = path.parent / 'local-admin.json'
            credentials = json.loads(receipt.read_text())
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with registry.transaction() as db:
                user = db.execute('SELECT * FROM users').fetchone()
                self.assertEqual(user['email'], credentials['email'])
                self.assertTrue(verify_password(credentials['password'], user['password_hash']))
                identity = db.execute('SELECT account_id FROM ucreg_account_links').fetchone()[0]
            original = receipt.read_bytes()
            registry = Registry.prepare_local(path)
            self.assertEqual(receipt.read_bytes(), original)
            with registry.transaction() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 1)
                self.assertEqual(db.execute('SELECT account_id FROM ucreg_account_links').fetchone()[0], identity)
            receipt.unlink()
            Registry.prepare_local(path)
            self.assertFalse(receipt.exists())

    def test_prepare_existing_database_never_creates_bootstrap_admin(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'db.sqlite3'
            Registry.initialize(path, 'existing@example.test', 'local admin password')
            registry = Registry.prepare_local(path)
            self.assertFalse((path.parent / 'local-admin.json').exists())
            with registry.transaction() as db:
                self.assertEqual([r[0] for r in db.execute('SELECT email FROM users')], ['existing@example.test'])

    def test_local_launcher_requires_local_target_and_prepares_both_modes(self):
        import subprocess, sys
        root = Path(__file__).resolve().parents[3]
        launcher = root / 'CinterForgeWebApp/Cinter'
        result = subprocess.run([sys.executable, str(launcher), 'run', 'staging'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        lifecycle = runpy.run_path(str(launcher))
        self.assertEqual(lifecycle['LOCAL_ORIGIN'], 'http://localhost:20380')
        from unittest.mock import Mock
        prepare = Mock()
        execute = Mock()
        run = lifecycle['run']
        with patch.dict(run.__globals__, {'prepare_local': prepare, 'execute': execute,
                 'hugo_tool': lambda: 'hugo', 'LIVE': Path(tempfile.gettempdir())}):
            run(True)
        prepare.assert_called_once()
        self.assertIn('--account-policy', execute.call_args.args)
        self.assertNotIn('--database', execute.call_args.args)
        self.assertNotIn('--cloudflare', execute.call_args.args)
        restricted = lifecycle['run_restricted']
        execute.reset_mock()
        build = Mock()
        with patch.dict(restricted.__globals__, {'build_restricted': build, 'execute': execute, 'RESTRICTED': Path(tempfile.gettempdir())}):
            restricted()
        build.assert_called_once()
        self.assertIn('--restricted', execute.call_args.args)
        self.assertNotIn('--database', execute.call_args.args)
        self.assertNotIn('--cloudflare', execute.call_args.args)
        self.assertIn(lifecycle['LOCAL_ORIGIN'], execute.call_args.args)

    def test_terminal_run_local_delegates_to_shared_owner(self):
        import sys
        from unittest.mock import Mock
        root = Path(__file__).resolve().parents[3]
        terminal = root / 'CinterForgeTerminal'
        sys.path.insert(0, str(terminal))
        try:
            from host.lifecycle import development
            lifecycle=runpy.run_path(str(terminal/'Cinter'))
            for args in (['run','local'], ['run','local','--account-policy']):
                with self.subTest(args=args):
                    execute=Mock()
                    with patch.object(development, 'managed_build_environment') as build_env, \
                         patch.object(development, 'run', execute):
                        self.assertEqual(lifecycle['main'](args), 0)
                    execute.assert_called_once_with(root/'CinterForgeWebApp', sys.executable, '-B', root/'CinterForgeWebApp/Cinter', *args)
                    build_env.assert_not_called()
        finally:
            sys.path.remove(str(terminal))

    def test_initialization_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'db.sqlite3'
            Registry.initialize(path,'admin@example.test','local admin password')
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            original=path.read_bytes()
            with self.assertRaises(FileExistsError):
                Registry.initialize(path,'other@example.test','another admin password')
            self.assertEqual(path.read_bytes(),original)


@unittest.skipUnless(os.environ.get('CINTER_UCREG_TEST_SITE'), 'Built UCReg site not supplied')
class UCRegBuiltSiteTests(unittest.IsolatedAsyncioTestCase):
    async def test_built_site_and_live_login_route(self):
        site = Path(os.environ['CINTER_UCREG_TEST_SITE'])
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry.initialize(Path(directory)/'test.sqlite3','admin@example.test','local admin password')
            async with TestClient(TestServer(LocalAPI(registry,site).app()),cookie_jar=CookieJar(unsafe=True)) as client:
                for route in ('/','/admin/login/','/admin/','/registry/','/css/style.css','/js/login.min.js'):
                    response = await client.get(route)
                    self.assertEqual(response.status,200,route)
                    self.assertTrue(await response.read(),route)
                response = await client.post('/api/v1/auth/login',json={'email':'admin@example.test','password':'local admin password'})
                self.assertEqual(response.status,200)
                self.assertEqual((await client.get('/api/v1/accounts/me')).status,200)
                self.assertEqual((await client.get('/api/old.php')).status,404)


class UCRegLiveWebAppTests(unittest.IsolatedAsyncioTestCase):
    def test_shared_public_registry_search_uses_real_csv_parser_and_archive(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for browser Registry contract')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        script = r'''
const fs=require('fs'), vm=require('vm'), assert=require('assert');
global.window=global; global.location=new URL('http://localhost:20380'); global.document={documentElement:{dataset:{}}};
const root='static/Code/';
const run=path=>vm.runInThisContext(fs.readFileSync(root+path,'utf8'),{filename:path});
run('Cinter/Document/CinterUCI.js');
run('Components/CardSearchProvider.js');
run('CinterForge.js'); Object.assign(Cinter,{gWorkspaceLocalPreview:true,gUCRegData:{private:'keep'}});
global.JSZip=require('./static/Code/Libs/Zip/jszip.min.js');
run('Workspaces/Identifire/Identifire.js');
run('Workspaces/Universe/Universe.js');
(async()=>{
 const zip=new JSZip();
 const header='UCI,CardName,CardType,SetName,ImageURL,Year,SetCode\n';
 zip.file('Cards/WIZCST/Cards.csv',header+
 'WIZCSTSCRY1993lea#1en,"Black, Lotus",Artifact,Alpha,https://cards.scryfall.io/one.jpg,1993,lea\n'+
 'WIZCSTSCRY1994leg#2en,Dragon,Creature,Legends,https://cards.scryfall.io/two.jpg,1994,leg\n'+
 'WIZCSTSCRY1994leg#3en,Black Lotus,Artifact,Legends,https://cards.scryfall.io/another.jpg,1994,leg\n');
 zip.file('Cards/KONAMI/Cards.csv',header+'KONAMIYGDB2002lob#1en,Blue-Eyes White Dragon,Monster,LOB,https://images.ygoprodeck.com/three.jpg,2002,lob\n');
 const bytes=await zip.generateAsync({type:'arraybuffer'});
 let calls=0; global.fetch=async(url,opts)=>{calls++;assert.equal(url,'/api/universe/public-registry');assert.equal(opts.credentials,'same-origin');return {ok:true,arrayBuffer:async()=>bytes};};
 const [a,b]=await Promise.all([PublicRegistrySearch.load(Cinter),PublicRegistrySearch.load(Cinter)]);
 assert.strictEqual(a,b); assert.equal(calls,1);
 assert.deepEqual(PublicRegistrySearch.codes(a),['KONAMI','WIZCST']);
 const [x,y]=await Promise.all([PublicRegistrySearch.publisher(Cinter,a,'WIZCST'),PublicRegistrySearch.publisher(Cinter,b,'WIZCST')]);
 assert.strictEqual(x,y); assert.equal(x.Cards.index.length,3); assert.deepEqual(Cinter.gUCRegData,{private:'keep'});
 const lotus=PublicRegistrySearch.search(x,'Black Lotus','','')[0];assert.equal(lotus.label,'Black, Lotus');
 assert.equal(PublicRegistrySearch.search(x,lotus.key,'','')[0].key,lotus.key);
 assert.equal(PublicRegistrySearch.search(x,'','1994','leg').length,2);
 assert.equal(PublicRegistrySearch.search(x,'','1993','leg').length,0);
 const model=PublicRegistrySearch.selectorModel(x,'WIZCST','Magic');
 model._identifireSelectorSearchQueries.card_names='Black Lotus';
 const selection=model.BuildIdentifireUniverseSources({uci:lotus.key,manual:true});
 assert.equal(selection.mode,'name-primary'); assert.equal(selection.selectedUci,lotus.key);
 assert.equal(selection.labels.card_names.length,2);
 assert.deepEqual(selection.labels.year,['1994','1993']);
 assert.equal(selection.labels.set_names.length,2);
 assert.equal(selection.maps.year['1994'],'WIZCSTSCRY1994leg#3en');
 const changed=model.BuildIdentifireUniverseSources({uci:selection.maps.year['1994'],manual:true});
 assert.equal(changed.currentLabels.year,'1994');assert.match(changed.currentLabels.set_names,/Legends/);
 assert.equal(model.CountIdentifireNameSearchMatches('not a card'),0);
 // Exercise the actual shared panel and OCR suggestion against the same parsed archive.
 const element=()=>({children:[],isConnected:true,value:'',append(...nodes){this.children.push(...nodes);if(!this.value&&nodes[0]?.value)this.value=nodes[0].value;},replaceChildren(...nodes){this.children=nodes;this.value='';},setAttribute(){}});
 global.document={createElement:element};const host=element(), selections=[];
 const panel=PublicRegistrySearch.mount(host,Cinter,{publisher:'WIZCST',select:(pub,key)=>selections.push(key)});
 assert.equal(await panel.suggestName([{text:'Black Lotus'}]),'Black, Lotus');
 assert(selections.at(-1).includes('lea')||selections.at(-1).includes('leg'));
 assert.equal(await panel.suggestName([{text:'unknown title'}]),'');
 assert.equal(await panel.suggestName([{text:'Dragon'}],()=>false),'');
 assert.deepEqual(Cinter.gUCRegData,{private:'keep'});
 const other=await PublicRegistrySearch.publisher(Cinter,a,'KONAMI');assert.equal(other.Cards.index.length,1);
 await assert.rejects(PublicRegistrySearch.publisher(Cinter,a,'UNKNOWN'),/Unknown public publisher/);
 const viewer=Object.create(UniverseWorkspace.prototype);viewer.gCinter=Cinter;viewer.publicRegistryData={WIZCST:x};
 assert.equal(viewer.GetHostedImageURLForRegistryUCI(new UCI(lotus.key)),'https://cards.scryfall.io/one.jpg');
 // A failed archive request is not cached forever; the next attempt can recover.
 Cinter.gWorkspaceLocalPreview=false;
 global.fetch=async()=>({ok:false,status:503});await assert.rejects(PublicRegistrySearch.load(Cinter),/503/);
 global.fetch=async(url,opts)=>{assert.equal(opts.credentials,'omit');return {ok:true,arrayBuffer:async()=>bytes};};
 assert.equal(PublicRegistrySearch.codes(await PublicRegistrySearch.load(Cinter)).length,2);
})().catch(e=>{console.error(e);process.exitCode=1;});
'''
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_identifire_browser_uses_authored_upload_and_both_card_viewers(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for Identifire browser contract')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
global.window=global; global.Cinter={gUCRegData:{}};
const root='static/Code/'; const run=p=>vm.runInThisContext(fs.readFileSync(root+p,'utf8'),{filename:p});
run('Cinter/Document/CinterUCI.js');run('Components/CardSearchProvider.js');run('Workspaces/Identifire/Identifire.js');
const w=new IdentifireWorkspace();const events=[],status=[];const raw=new Blob(['raw'],{type:'image/jpeg'}),work=new Blob(['work'],{type:'image/jpeg'}),canonical=new Blob(['clean'],{type:'image/jpeg'});
const key='WIZCSTSCRY2023ltr#66en',dragon='WIZCSTSCRY2019gnt#1en',plugin={publisher_code:'WIZCST',template_name:'UCREG-MAGIC'};
const cards={index:[dragon,key],[key]:{name:'Ringsight',set_name:'The Lord of the Rings',raw:{cardname:'Ringsight'}},[dragon]:{name:'Dragon',raw:{cardname:'Dragon'}}};
w.gCinter={IsHostedBrowser:()=>true,gUCRegData:{WIZCST:{Cards:cards}},UpdateStatusBar:s=>status.push(s)};
w.GetCurrentIdentifirePlugin=()=>plugin;w.WaitForIdentifireRegistryReady=async()=>({ok:true});w.UpdateIdentifireModeUI=()=>{};w.SetTemplatePropertiesEmpty=()=>{};
w.RenderSourcePreview=async()=>events.push('source-template');w.RenderRegistryPreview=(_,b)=>{assert.equal(b,canonical);events.push('registry-template');};w.RenderTemplatePropertiesPanel=()=>events.push('properties-template');w.UpdateViewers=(imageData,uci)=>{assert.equal(imageData.croppedFile,canonical);assert.equal(uci,key);events.push('updated');};
const sourceGeometry={text:'Ringsight',words:[{text:'Ringsight',bbox:{x0:300,y0:400,x1:410,y1:425}},{text:'Rules',bbox:{x0:290,y0:620,x1:450,y1:650}}],lines:[]};
const workGeometry={text:'Ringsight',words:[{text:'Ringsight',bbox:{x0:50,y0:60,x1:160,y1:85}}],lines:[]};
w.GetImageBlobDimensions=async b=>b===work?{width:600,height:900}:{width:900,height:1400};w.RenderImageBlobForOrientationOCR=async b=>b;
w.RunTesseractOCRForBlob=async (b,label)=>{if(label==='stage1-precanonical-geometry'){assert.equal(b,work);events.push('work-ocr');return workGeometry;}return sourceGeometry;};w.ScoreOrientationOCRResult=()=>({score:100});
w.CropImageBlobToRect=async(b,rect)=>{assert.equal(b,raw);assert.equal(rect.method,'ocr-loose-seed-no-aspect');assert(rect.sx>0&&rect.sy>0);assert(rect.sw<900&&rect.sh<1400);work.__identifireRoughCrop=rect;events.push('pre-crop');return work;};
global.cv={Mat(){},imread(){},imshow(){}};global.CinterForgeOpenCVCardNormalizer={normalizeCardBlob:async (b,ocr,opts)=>{assert.equal(b,work);assert.equal(ocr,workGeometry);assert.equal(opts.inputIsPrecanonicalWorkCrop,true);assert.equal(opts.ocrSourceWidth,600);assert.equal(opts.ocrSourceHeight,900);events.push('cleanup');return canonical;}};
w.EnsureImageRecognitionSignals=async d=>{assert.equal(d.croppedFile,canonical);events.push('signals');};w.EnsureRecognitionSignals=async d=>{assert.equal(d.croppedFile,canonical);d.text='Ringsight';d.ocr_source='canonical';events.push('final-ocr');};w.HasRecognitionSignals=()=>false;w.IsLikelyCardBackImageData=()=>false;
(async()=>{w._workspaceEnterToken=1;w.currentRecognitionResult={uci:dragon};w._identifireSelectorSearchQueries={card_names:'Dragon'};
 await w.RunBrowserScan({file:raw,originalFile:raw,file_info:{name:'Ringsight.jpg'}});
 assert.equal(w.currentRecognitionResult?.uci,key,JSON.stringify(status));assert.deepEqual(events,['source-template','pre-crop','work-ocr','cleanup','registry-template','signals','final-ocr','properties-template','updated']);assert.equal(w._identifireSelectorSearchQueries.card_names,undefined);assert(status.some(s=>s.includes('Suggested match')));
 await assert.rejects(w.RunSharedNativeCardNormalizer(raw,{words:[]},{}),/no usable OCR locator geometry/);
 const before=events.length;const pending=w.RunBrowserScan({file:raw,originalFile:raw,file_info:{name:'old.jpg'}});w._workspaceEnterToken++;await pending;assert.equal(events.length,before);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_identifire_real_opencv_preprocessing_and_filters(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for real OpenCV regression')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        if subprocess.run([node, '-e', "require('skia-canvas')"], cwd=webapp, capture_output=True).returncode:
            self.skipTest('Optional skia-canvas headless DOM adapter unavailable')
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const {Canvas,Image,ImageData}=require('skia-canvas');
const base=process.cwd()+'/static/Code/';
const run=p=>vm.runInThisContext(fs.readFileSync(base+p,'utf8'),{filename:p});
const cvModule=require(base+'Libs/OpenCV/opencv.js');
cvModule.then(async cv=>{
 try {
  global.window=global;global.cv=cv;global.HTMLCanvasElement=Canvas;global.HTMLImageElement=Image;global.ImageData=ImageData;global.Image=Image;
  global.document={createElement(tag){assert.equal(tag,'canvas');return new Canvas(1,1);}};
  // Adapt only DOM image decoding and Canvas.toBlob. OpenCV, the actual crop,
  // perspective, rotation, trimming and fill functions run without mocks.
  const blobs=new WeakMap();function blobFor(canvas){const bytes=canvas.toBufferSync('png');const b=new Blob([bytes],{type:'image/png'});blobs.set(b,bytes);return b;}
  URL.createObjectURL=b=>{assert(blobs.has(b));return blobs.get(b);};URL.revokeObjectURL=()=>{};
  Canvas.prototype.toBlob=function(cb){cb(blobFor(this));};
  run('Libs/OpenCV/CinterCVCardNormalizer.js');run('Workspaces/Identifire/Identifire.js');
  const w=new IdentifireWorkspace();w.gCinter={IsHostedBrowser:()=>true};w.GetIdentifirePublisherBorderFillStyle=()=> '#050505';
  function scan(low){const c=new Canvas(1500,2000),ctx=c.getContext('2d');ctx.fillStyle='#050505';ctx.fillRect(0,0,1500,2000);ctx.translate(330,410);
   ctx.fillStyle=low?'#292723':'#b4a36a';ctx.fillRect(200,240,400,560);
   ctx.fillStyle=low?'#1a1a1a':'#161616';ctx.fillRect(208,248,384,544);
   ctx.fillStyle=low?'#292723':'#b4a36a';ctx.fillRect(220,260,360,48);
   ctx.fillStyle=low?'#32302b':'#966524';ctx.fillRect(220,315,360,260);
   ctx.fillStyle=low?'#383630':'#decda0';ctx.fillRect(220,590,360,190);
   ctx.fillStyle=low?'#282828':'#151515';for(let y=610;y<760;y+=25)ctx.fillRect(230,y,320,6);return blobFor(c);}
  const locator={words:[{text:'Ringsight',bbox:{x0:565,y0:680,x1:675,y1:706}},{text:'Rule text',bbox:{x0:562,y0:1020,x1:882,y1:1165}}]};
  const opts={maxSide:1024,outputHeight:560};let normalized=false;
  w.RunTesseractOCRForBlob=async(b,label)=>{assert.equal(label,'stage1-precanonical-geometry');const r=b.__identifireRoughCrop;assert(r);
   const map=({text,bbox})=>({text,bbox:{x0:(bbox.x0-r.sx)*r.scale/(normalized?r.outputWidth:1),y0:(bbox.y0-r.sy)*r.scale/(normalized?r.outputHeight:1),x1:(bbox.x1-r.sx)*r.scale/(normalized?r.outputWidth:1),y1:(bbox.y1-r.sy)*r.scale/(normalized?r.outputHeight:1)}});return {words:locator.words.map(map)};};
  // The previous direct full-scan invocation reproduces the reported error.
  const faint=scan(true);await assert.rejects(CinterForgeOpenCVCardNormalizer.normalizeCardBlob(faint,locator,opts),/no card contour\/projection found inside OCR-union crop/);
  for(const low of [false,true]){normalized=low;const out=await w.RunSharedNativeCardNormalizer(low?faint:scan(false),locator,opts);const m=out.__cinterforgeCrop;
   assert(m&&m.usedOpenCV);assert(m.precanonicalWorkCrop.sx>0&&m.precanonicalWorkCrop.sy>0);assert(m.precanonicalWorkCrop.sw<1500&&m.precanonicalWorkCrop.sh<2000);
   assert.equal(m.storedCropRect.method,'caller-precanonical-work-crop-full-image');assert(m.edgeFillApplied.applied);assert(m.postPerspectiveMat);assert(m.connectedEdgeTrim);assert(m.finalForegroundFill);
   assert.equal(m.usedOCRFallback,low);if(!low)assert(m.usedContour||m.contour.method==='opencv-edge-projection-stored-crop');
   const im=await w.LoadImageElementFromBlob(out);assert.equal(im.height,560);assert(Math.abs(im.width/im.height-400/560)<.10);
  }
  process.exit(0);
 }catch(e){console.error(e);process.exit(1);}
});
"""
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_registry_3d_scene_geometry_and_camera_fit(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for Babylon scene contract')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
global.window=global; global.addEventListener=()=>{}; global.removeEventListener=()=>{}; global.BABYLON=require('./static/Code/Libs/Babylon/babylon.js');
const loader=fs.readFileSync('static/Code/Libs/Babylon/babylonjs.loaders.min.js','utf8'),mod={exports:{}};
new Function('module','exports','require',loader)(mod,mod.exports,()=>BABYLON);
vm.runInThisContext(fs.readFileSync('static/Code/Cinter/Render/Cinter3D.js','utf8'));
vm.runInThisContext(fs.readFileSync('static/Code/Workspaces/Universe/Universe.js','utf8'));
(async()=>{
 const engine=new BABYLON.NullEngine({renderWidth:960,renderHeight:600});const scene=new BABYLON.Scene(engine);
 const gltf=JSON.parse(fs.readFileSync('static/Assets/3D/Card/Card.gltf'));
 gltf.buffers[0].uri='data:application/octet-stream;base64,'+fs.readFileSync('static/Assets/3D/Card/card.bin').toString('base64');
 // Real authored model and UV geometry; omit placeholder images for NullEngine.
 for(const mat of gltf.materials)delete mat.pbrMetallicRoughness.baseColorTexture;
 delete gltf.images;delete gltf.textures;delete gltf.samplers;
 await BABYLON.SceneLoader.AppendAsync('', 'data:'+JSON.stringify(gltf),scene,undefined,'.gltf');
 const camera=new BABYLON.ArcRotateCamera('test',0,0,3,BABYLON.Vector3.Zero(),scene);
 const viewer=Object.create(Cinter3D.prototype);Object.assign(viewer,{scene,engine,camera});
 viewer.CaptureBaseCardSceneMeshes();const front=scene.getMeshByName('Card.Front'),back=scene.getMeshByName('Card.Back');
 assert(front&&back);const normal=BABYLON.Vector3.TransformNormal(BABYLON.Vector3.FromArray(front.getVerticesData(BABYLON.VertexBuffer.NormalKind)),front.getWorldMatrix()).normalize();
 assert(normal.z>.99);viewer.FitPublicCardPreview();const wide=camera.radius;
 assert.equal(camera.alpha,Math.PI/2);assert.equal(camera.beta,Math.PI/2);assert(camera.target.y>1);
 const width=engine.getRenderWidth.bind(engine);engine.getRenderWidth=()=>200;viewer.FitPublicCardPreview();assert(camera.radius>wide);engine.getRenderWidth=width;
 const tex=BABYLON.RawTexture.CreateRGBTexture(new Uint8Array([64,128,192]),1,1,scene,false,false);
 const backMaterial=back.material;assert(viewer.ApplyPrimaryCardTextureToMesh(front,tex,{publicCard:true}));
 assert.equal(front.material.emissiveTexture,tex);assert(front.material.emissiveColor.equals(BABYLON.Color3.Black()));
 assert(front.material.diffuseColor.equals(BABYLON.Color3.Black()));assert.equal(front.material.disableLighting,true);assert.equal(back.material,backMaterial);
 // StandardMaterial adds the base emissive color to the texture. White was the previous defect.
 assert(BABYLON.Effect.ShadersStore.defaultPixelShader.includes('emissiveColor+=texture2D'));
 const origTexture=BABYLON.Texture;
 // Emulate only the browser-specific image decoder; exercise the real upload orchestration.
 BABYLON.Texture=function(url,scene,mips,invert,sampling,loaded,failed){assert.equal(invert,false);const raw=BABYLON.RawTexture.CreateRGBTexture(new Uint8Array([32,64,96]),1,1,scene,false,false);queueMicrotask(loaded);return raw;};
 Object.assign(BABYLON.Texture,origTexture);
 global.fetch=async()=>({status:200,blob:async()=>new Blob([new Uint8Array([1,2,3])],{type:'image/jpeg'})});
 await new Promise((resolve,reject)=>assert(viewer.SetPrimaryCardImageURL('https://cards.scryfall.io/card.jpg',{publicCard:true,onLoad:resolve,onError:reject})));
 assert(front.isVisible);assert.equal(back.material,backMaterial);assert.equal(front.material.emissiveTexture,viewer._primaryCardPreviewTexture);
 global.fetch=async()=>({status:502,json:async()=>({error:'image upstream failed'})});
 await new Promise((resolve,reject)=>{assert(viewer.SetPrimaryCardImageURL('https://cards.scryfall.io/error.jpg',{publicCard:true,onLoad:()=>reject(Error('unexpected load')),onError:err=>{assert.match(err.message,/image upstream failed/);resolve();}}));});
 assert.equal(front.isVisible,false);BABYLON.Texture=origTexture;
 viewer.destroy();assert(scene.isDisposed);
 const source=fs.readFileSync('static/Code/Workspaces/Universe/Universe.js','utf8');assert(source.includes('new Cinter3D(cinter)'));assert(!source.includes('MeshBuilder.CreatePlane'));
 const html=fs.readFileSync('layouts/workspace/universe.html','utf8');assert(html.includes('data-registry-card-stage'));assert(!html.includes('data-playbar'));
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])

    def test_shared_browser_account_lifecycle(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        script = r"""
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const source=fs.readFileSync('static/Code/CinterForge.js','utf8');
const window=new EventTarget(), document=new EventTarget();
window.location=new URL('http://localhost:20380');document.documentElement={dataset:{}};
let intervals=[];window.setInterval=(fn,ms)=>intervals.push({fn,ms});document.hidden=false;
let events=0; window.addEventListener('cinterforge-account-changed',()=>events++);
let current=null, next=null, waitForAbort=false, deadline=null;
const profile=(id,rights=[])=>({cinterforge_id:id,csrf_token:'csrf-'+id,owned_skus:rights,entitlements:rights});
const response=(status,data)=>({status,ok:status===200,json:async()=>data});
const fetch=async(path,options)=>{
 assert.equal(options.cache,'no-store'); assert.equal(options.credentials,'same-origin');
 if(path==='/api/v1/accounts/me') {
   if(waitForAbort) { waitForAbort=false; return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true})); }
   if(next){const promise=next;next=null;return promise;}
   return current?response(200,current):response(401,{error:'Not logged in'});
 }
 if(path==='/api/v1/auth/login'){current=profile('NEW123');return response(200,{});}
 if(path==='/api/v1/auth/logout'){assert.equal(options.headers['X-CSRF-Token'],current.csrf_token);current=null;return response(200,{});}
 throw Error(path);
};
const context={window,document,fetch,Event,Error,Promise,JSON,Array,URL,URLSearchParams,AbortController,setTimeout:(fn,ms)=>{assert.equal(ms,12000);deadline=fn;return fn;},clearTimeout:()=>{}};
vm.runInNewContext(source,context,{filename:'CinterForge.js'});
const {Cinter}=context;
(async()=>{
 const a=Cinter.Accounts;
 await a.refresh();assert.equal(a.state.status,'anonymous');
 current=profile('OLD123',['code']);await a.refresh();assert.equal(a.state.account.cinterforge_id,'OLD123');
 const oldEvents=events;await a.refresh();assert.equal(events,oldEvents);
 let resolve;next=new Promise(r=>resolve=r);const old=a.refresh();
 await a.login('new@example.test','fixture');assert.equal(a.state.account.cinterforge_id,'NEW123');
 resolve(response(200,profile('OLD123',['code'])));await old;
 assert.equal(a.state.account.cinterforge_id,'NEW123');assert.equal(a.state.account.owned_skus.length,0);
 // An already-started poll cannot overwrite a newer committed grant/revoke.
 let staleGrant;next=new Promise(r=>staleGrant=r);const beforeGrant=a.refresh();
 current=profile('NEW123',['publisher']);await a.refresh({fresh:true});assert.equal(a.state.account.owned_skus[0],'publisher');
 staleGrant(response(200,profile('NEW123')));await beforeGrant;assert.equal(a.state.account.owned_skus[0],'publisher');
 // The same existing polling loop refreshes when a tab becomes visible again.
 a.start();await a.refresh();a.start();assert.equal(intervals.length,1);assert.equal(intervals[0].ms,15000);
 document.hidden=true;current=profile('NEW123');intervals[0].fn();assert.equal(a.state.account.owned_skus[0],'publisher');
 document.hidden=false;document.dispatchEvent(new Event('visibilitychange'));await a.refresh();assert.equal(a.state.account.owned_skus.length,0);
 current=profile('NEW123',['publisher']);window.dispatchEvent(new Event('pageshow'));await a.refresh();assert.equal(a.state.account.owned_skus[0],'publisher');
 next=Promise.reject(new Error('network unavailable'));await a.refresh();assert.equal(a.state.status,'offline');assert.equal(a.state.account,null);
 await a.refresh();assert.equal(a.state.status,'authenticated');
 waitForAbort=true;const stalled=a.refresh();deadline();await stalled;assert.equal(a.state.status,'offline');assert.equal(a.state.error,'Account refresh timed out');assert.equal(a.state.account,null);
 await a.refresh();assert.equal(a.state.status,'authenticated');
 current=null;await a.refresh();assert.equal(a.state.status,'expired');assert.equal(a.state.account,null);
 await a.login('new@example.test','fixture');
 next=new Promise(r=>resolve=r);const oldLogout=a.refresh();await a.logout();
 resolve(response(200,profile('NEW123',['publisher'])));await oldLogout;
 assert.equal(a.state.status,'anonymous');assert.equal(a.state.account,null);
 window.CINTERFORGE_DESKTOP_HOST=true;await a.login('new@example.test','fixture');assert.equal(a.state.status,'authenticated');await a.logout();assert.equal(a.state.status,'anonymous');
 for(const environment of ['production','staging']){
  current={...profile('PEND12'),account_environment:environment,staging_access:false};await a.refresh();assert.equal(a.state.status,'staging-pending');
  current={...current,staging_access:true};await a.refresh();assert.equal(a.state.status,'authenticated');
  current={...profile('PEND12'),account_environment:environment};await a.refresh();assert.equal(a.state.status,'staging-pending');
  await a.logout();assert.equal(a.state.status,'anonymous');
 }
 // The original federation return opens the global Account overlay from the real
 // application initializer, not a UCReg Login tab. Stub unrelated workspace boot.
 window.CINTERFORGE_DESKTOP_HOST=false;window.location=new URL('http://localhost:20380/?account=1&keep=1');
 let opened=[],selected=[];
 window.CinterSettingsPanel={openAccountReturn:()=>opened.push('account-return'),open:section=>opened.push(section)};
 window.history={state:null,replaceState:(state,title,url)=>{window.location=new URL(url)}};
 Cinter.Web.enabled=true;Cinter.gWebFullAccess=true;
 Cinter.InitializeStage=()=>{};Cinter.InitializeComponents=()=>{};Cinter.InitializeWorkspaces=done=>done();
 Cinter.UpdateProfileIdentityUI=()=>{};Cinter.gOriginalWorkspacesJSON={current:'Universe'};Cinter.gComponents={};Cinter.gActiveWorkspaces=['Universe'];
 Cinter.WorkspaceButtonClicked=name=>{selected.push(name);return Promise.resolve()};
 context.setTimeout=(fn,ms)=>{assert.equal(ms,20);fn();return fn;};
 Cinter.InitializeApplication();await Promise.resolve();await Promise.resolve();
 assert.deepEqual(selected,['Universe']);assert.deepEqual(opened,['account-return']);
 assert.equal(window.location.search,'?keep=1');
 window.CINTERFORGE_DESKTOP_HOST=true;
 const offered={...profile('NEW123'),java_connection_offer:{id:'one',name:'JavaFixture'}};
 a.publish('authenticated',offered);assert.deepEqual(opened,['account-return','account-federation']);
 a.publish('authenticated',{...offered,entitlements:['code']});assert.equal(opened.length,2);
 a.publish('authenticated',{...offered,java_connection_offer:{id:'two',name:'Other'}});assert.equal(opened.length,3);
 window.CINTERFORGE_DESKTOP_HOST=false;a.publish('authenticated',{...offered,java_connection_offer:{id:'three',name:'Other'}});assert.equal(opened.length,3);
 console.log('Account lifecycle, grant refresh, network loss, expiry, stale session responses and callback navigation passed');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_store_account_ownership_projection(self):
        import shutil, subprocess
        node=shutil.which('node')
        if not node: self.skipTest('Node unavailable')
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        script=r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const window=new EventTarget();window.innerWidth=1200;window.innerHeight=900;
const account={status:'authenticated',account:{owned_skus:[]}};window.Cinter={Accounts:{state:account,refresh:async()=>account}};
const catalog=JSON.parse(process.argv[1]);
const node=()=>({hidden:false,textContent:'',innerHTML:'',focus(){},offsetWidth:500,offsetHeight:400});
const elements=new Map(), buttons=['studio','developer','code','publisher','companion'].map(sku=>({dataset:{storeProduct:sku},indicator:{hidden:true},unowned:{hidden:false},querySelector(s){return s==='[data-store-ownership]'?this.indicator:this.unowned;}}));
const panel=new EventTarget();Object.assign(panel,{dataset:{storeCatalog:JSON.stringify(catalog)},open:false,style:{getPropertyValue:()=>'',setProperty(){}},showModal(){this.open=true;},close(){this.open=false;},contains:()=>true,querySelectorAll:s=>s==='[data-store-home] [data-store-product]'?buttons:[],querySelector(s){if(!elements.has(s))elements.set(s,node());return elements.get(s);}});
const document=new EventTarget();document.querySelector=s=>s==='[data-store-panel]'?panel:null;document.body={setAttribute(){},removeAttribute(){}};
const context={window,document,Event,CustomEvent};vm.runInNewContext(fs.readFileSync('static/Code/Components/StorePanel.js','utf8'),context,{filename:'StorePanel.js'});
assert(window.CinterStorePanel.open());
function click(dataset){const event=new Event('click');Object.defineProperty(event,'target',{value:{closest:()=>({dataset,disabled:false})}});panel.dispatchEvent(event);}
const grant=()=>window.dispatchEvent(new Event('cinterforge-account-changed'));
click({storeProduct:'code'});click({storeAdd:'code'});click({storeProduct:'media'});click({storeAdd:'media'});
assert.equal(panel.querySelector('[data-store-count]').textContent,'(2)');
account.account.owned_skus=['developer','code','publisher'];grant();
assert.equal(panel.querySelector('[data-store-count]').textContent,'(1)');assert.match(panel.querySelector('[data-store-status]').textContent,/Already-owned/);
assert.equal(buttons[0].indicator.hidden,true);assert.equal(buttons[1].indicator.hidden,false);assert.equal(buttons[2].indicator.hidden,false);assert.equal(buttons[1].unowned.hidden,true);
click({storeProduct:'code'});grant();assert.equal(panel.querySelector('[data-store-add]').disabled,true);assert.equal(panel.querySelector('[data-store-add]').textContent,'Owned');
account.account.owned_skus=[];grant();assert.equal(buttons[2].indicator.hidden,true);assert.equal(panel.querySelector('[data-store-add]').disabled,false);
account.account.owned_skus=['code'];account.status='offline';grant();assert.equal(panel.querySelector('[data-store-add]').disabled,false);
account.status='authenticated';window.CINTERFORGE_DESKTOP_HOST=true;window.Cinter.gDesktopEntitlementTest=true;window.CinterStorePanel.refreshTestMode();assert.equal(buttons[2].indicator.hidden,true);
"""
        from cf.hosted.store_catalog import public_catalog_json
        result=subprocess.run([node,'-e',script,public_catalog_json()],cwd=webapp,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_browser_uses_authored_workspace_dispatch(self):
        import shutil
        import subprocess
        node = shutil.which('node')
        if not node:
            self.skipTest('Node unavailable for browser workspace contract')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        script = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');global.window=global;
global.location=new URL('http://localhost:20380');global.addEventListener=()=>{};
const nodes=new Map();global.document={documentElement:{dataset:{}},getElementById:id=>{if(id==='SplashFrame')return null;if(!nodes.has(id))nodes.set(id,{style:{},setAttribute(){},replaceChildren(){}});return nodes.get(id);},querySelector:()=>null};
global.requestAnimationFrame=()=>{};global.Z={showImage(){}};
const requests=[],events=[],initialized=[];
for(const name of ['Collection','Vault','Identifire','Forge','Cinter','Universe','Lobby'])global[name+'Workspace']=class{init(c,p,done){initialized.push(name);done();}HandleEvent(c,e){events.push([name,e.type]);}};
const metadata=JSON.parse(fs.readFileSync('static/Code/Workspaces/Workspaces.json','utf8'));
const code=fs.readFileSync('static/Code/CinterForge.js','utf8');vm.runInThisContext(code,{filename:'CinterForge.js'});
Object.assign(Cinter,{Web:{enabled:true},app_mode:'Web',gWorkspaceSettings:{},gOriginalWorkspacesJSON:metadata,gComponents:{},DownloadItem(url,path,kind,cb){requests.push(url);cb('AUTHORED '+url);}});
assert(!code.includes('CinterBrowserCore'));assert(!code.includes('RenderBrowserCoreWorkspace'));
assert(!fs.readFileSync('layouts/partials/loaders/jsCodeFiles.html','utf8').includes('BrowserCore.js'));
const shared=[];Cinter.RenderSharedWorkspace=entry=>{assert.equal(entry.name,'Terminal');shared.push(entry.tools[0].route);};
let ready=false;Cinter.InitializeWorkspaces(()=>ready=true);assert(ready);assert.equal(initialized.length,6);assert(!Cinter.gWorkspaces.Terminal);assert(!Cinter.gWorkspaces.Lobby);assert(!Cinter.gWorkspaces.Plugin);
Cinter.WorkspaceButtonClicked('Terminal');assert.deepEqual(shared,['terminal-games/index.html']);
for(const [name,owner] of [['Collection','Collection'],['Cinter','Cinter'],['Forge','Forge'],['Identifire','Identifire'],['Vault','Vault'],['Universe','Universe']]){
 Cinter.WorkspaceButtonClicked(name);assert.equal(requests.at(-1),'./Code/Workspaces/'+owner+'/'+owner+'.html');assert.equal(nodes.get('workspace').innerHTML,'AUTHORED '+requests.at(-1));assert.deepEqual(events.at(-1),[owner,'enter']);assert(fs.existsSync('layouts/workspace/'+owner.toLowerCase()+'.html'));
}
assert.equal(events.filter(e=>e[1]==='exit').length,5);
console.log('six authored workspace paths and Terminal owner dispatch executed');
"""
        result = subprocess.run([node, '-e', script], cwd=webapp, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])

    def test_workspace_motion_setting_in_browser_and_native_host(self):
        """Exercise the actual shared switcher and Settings click handler in a DOM."""
        import shutil
        executable = shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable:
            self.skipTest('Chromium unavailable for shared navigation test')
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest('Playwright unavailable for shared navigation test')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        components = webapp / 'static/Code/Components'
        settings = (webapp / 'layouts/partials/overlays/settings_panel.html').read_text()
        css = (webapp / 'Assets/SASS/components/_workspaceSwitcher.sass').read_text()
        native = 'html[data-cinter-desktop] [data-workspace-switcher][data-workspace-switcher-style="label-group"]'
        self.assertIn(native + ':not(.is-fixed-navigation)', css)
        self.assertIn(native + '.is-fixed-navigation', css)
        self.assertNotIn(native + '\n', css)
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=executable, args=['--no-sandbox'], timeout=10000)
            try:
                def open_page(desktop, saved):
                    page = browser.new_page()
                    page.set_default_timeout(5000)
                    page.set_content('<div data-workspace-switcher data-workspace-switcher-style="label-group" '
                                     'data-position="top-center" data-workspace-switcher-motion="animated"></div>'
                                     + settings)
                    page.evaluate('''({desktop,saved})=>{
                        window.CINTERFORGE_DESKTOP_HOST=desktop;
                        if(desktop)document.documentElement.dataset.cinterDesktop='true';
                        // set_content uses an opaque origin; isolate storage without a network server.
                        const storage=new Map([['cinter.deprecatedWorkspaceSwitcherVisible','true']]);
                        if(saved!==null)storage.set('cinter.workspaceSwitcherMotion',saved);
                        Object.defineProperty(window,'localStorage',{configurable:true,value:{
                            getItem:key=>storage.get(key)??null,
                            setItem:(key,value)=>storage.set(key,String(value)),
                            removeItem:key=>storage.delete(key)}});
                        window.Cinter={gCurrentWorkspaceName:'Terminal',gComponents:{},
                            WorkspaceButtonClicked(name){this.gCurrentWorkspaceName=name;
                                this.gComponents.WorkspaceSwitcher.SetActiveWorkspace(name);}};
                    }''', {'desktop': desktop, 'saved': saved})
                    page.add_script_tag(path=components / 'WorkspaceSwitcher.js')
                    page.add_script_tag(path=components / 'SettingsPanel.js')
                    page.evaluate('''()=>{
                        const sw=Cinter.gComponents.WorkspaceSwitcher=new WorkspaceSwitcher(Cinter).Initialize();
                        sw.EnsureControl('Terminal','terminal-test','');
                        sw.EnsureControl('Collection','collection-test','');
                        CinterSettingsPanel.open();
                    }''')
                    return page
                for desktop in (False, True):
                    with self.subTest(desktop=desktop):
                        page = open_page(desktop, None)
                        nav = page.locator('[data-workspace-switcher]')
                        toggle = page.locator('[data-action="toggle-workspace-motion"]')
                        self.assertTrue(toggle.is_visible())
                        self.assertEqual(toggle.get_attribute('aria-pressed'), 'true')
                        self.assertIn('is-collapsed', nav.get_attribute('class'))
                        nav.dispatch_event('pointerenter')
                        self.assertIn('is-expanded', nav.get_attribute('class'))
                        nav.dispatch_event('pointerleave')
                        self.assertIn('is-collapsed', nav.get_attribute('class'))
                        toggle.dispatch_event('click')
                        self.assertEqual(toggle.get_attribute('aria-pressed'), 'false')
                        self.assertIn('is-fixed-navigation', nav.get_attribute('class'))
                        self.assertIn('is-expanded', nav.get_attribute('class'))
                        nav.dispatch_event('pointerenter')
                        nav.dispatch_event('pointerleave')
                        self.assertNotIn('is-collapsed', nav.get_attribute('class'))
                        self.assertTrue(page.locator('#collection-test').is_visible())
                        page.locator('#collection-test').dispatch_event('click')
                        self.assertEqual(page.evaluate('Cinter.gCurrentWorkspaceName'), 'Collection')
                        self.assertIn('is-fixed-navigation', nav.get_attribute('class'))
                        saved = page.evaluate('localStorage.getItem("cinter.workspaceSwitcherMotion")')
                        self.assertEqual(saved, 'fixed')
                        page.close()
                        page = open_page(desktop, saved)
                        nav = page.locator('[data-workspace-switcher]')
                        toggle = page.locator('[data-action="toggle-workspace-motion"]')
                        self.assertEqual(toggle.get_attribute('aria-pressed'), 'false')
                        self.assertIn('is-fixed-navigation', nav.get_attribute('class'))
                        toggle.dispatch_event('click')
                        self.assertEqual(toggle.get_attribute('aria-pressed'), 'true')
                        self.assertNotIn('is-fixed-navigation', nav.get_attribute('class'))
                        self.assertIn('is-collapsed', nav.get_attribute('class'))
                        self.assertEqual(page.evaluate('localStorage.getItem("cinter.workspaceSwitcherMotion")'), 'animated')
                        nav.dispatch_event('pointerenter')
                        self.assertIn('is-expanded', nav.get_attribute('class'))
                        page.close()
            finally:
                browser.close()

    async def test_owner_terminal_games_and_code_source(self):
        import base64
        import os
        import sys
        from aiohttp import web
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path[:0] = [str(webapp / 'runtime'), str(webapp / 'tools')]
        try:
            import live
            import build_integrated_webapps as producer
        finally:
            del sys.path[:2]
        with tempfile.TemporaryDirectory() as directory:
            # macOS tempfile may return /var/... (a symlink to /private/var).
            # Canonicalize the trusted fixture, not user-supplied production paths.
            root = Path(directory).resolve(strict=True)
            projects = root/'Projects'
            project = projects / producer.LOBBY_ID
            (project/'Game').mkdir(parents=True)
            (project/'Game/index.html').write_text('<html>Lobby fixture</html>')
            (project/'Game/manifest.json').write_text(json.dumps({'story_id':producer.LOBBY_ID,'kind':'playable-pack','entry':'index.html'}))
            source = project/'Source/Code/Lets All Go to the Lobby.inform/Source/story.ni'
            source.parent.mkdir(parents=True)
            source.write_text('The Lobby is a room.')
            from cf.ifserver.data.project_paths import configured_projects_root
            # A real caller-provided symlink remains invalid, even though the
            # test's OS-owned temporary parent has been canonicalized.
            alias = root/'linked-projects'
            alias.symlink_to(projects, target_is_directory=True)
            with patch.dict(os.environ, {'CINTERFORGE_PROJECTS_ROOT': str(alias)}):
                with self.assertRaisesRegex(ValueError, 'Invalid configured Projects root'):
                    configured_projects_root()
            with patch.dict(os.environ, {'CINTERFORGE_PROJECTS_ROOT': str(projects)}):
                catalog = producer.bundle_terminal_games(webapp, root/'terminal-games', local=True)
                game = producer.lobby_game(webapp)
            self.assertEqual([g['id'] for g in catalog['games']], ['joshua','lobby'])
            self.assertEqual(game, project/'Game')
            owner = (root/'terminal-games/index.html').read_text()
            self.assertIn('data-cinter-terminal-mode="browser"',owner)
            self.assertIn('id="computer-view"',owner)
            self.assertIn('CinterForgeAPI.js',owner)
            self.assertIn('CinterForgeEmulators.js',owner)
            self.assertTrue((root/'terminal-games/client/CinterForgeSessionIO.js').is_file())
            self.assertTrue((root/'terminal-games/joshua/index.html').is_file())
            async def code(request):
                status, headers, payload = live.runtime.dispatch('/code/command', request.method, body=await request.read())
                return web.Response(status=status, headers=dict(headers), body=payload)
            upstream = web.Application(); upstream.router.add_post('/code/command',code)
            registry = Registry.initialize(root/'db.sqlite3','admin@example.test','local admin password')
            async with TestServer(upstream) as server, TestClient(TestServer(live.LiveAPI(registry, runtime_origin=str(server.make_url('/')).rstrip('/'), browser_assets=root, lobby_game=game).app())) as client:
                for path in ('/terminal-games/index.html','/terminal-games/joshua/index.html','/terminal-games/lobby/index.html'):
                    response=await client.get(path); self.assertEqual(response.status,200,path);await response.read()
                with patch.object(live.runtime,'_LOCAL_EXECUTION_MODE','dev'), patch.object(live.runtime,'_LOCAL_LOBBY_PROJECT',project), patch.object(live.runtime,'LOBBY_PROJECT_MANIFEST_URL',''):
                    source_path='/'+source.relative_to(project).as_posix()
                    for op, path, expected in [('read-directory','/',200),('read-directory','/Source',200),('stat',source_path,200),('write-file',source_path,403),('read-file','/../secret',404),('read-file',source_path,200),('stat','/Game/index.html',200)]:
                        response=await client.post('/code/command',json={'operation':op,'path':path})
                        self.assertEqual(response.status,expected,await response.text())
                        if op=='read-file' and expected==200:
                            self.assertEqual(base64.b64decode((await response.json())['data']),source.read_bytes())
                    with patch.object(live.runtime,'_LOCAL_EXECUTION_MODE','website'):
                        response=await client.post('/code/command',json={'operation':'read-file','path':source_path})
                        self.assertEqual(response.status,404)

    async def test_account_policy_code_revocation(self):
        import sys
        from aiohttp import web
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        sys.path.insert(0,str(webapp/'runtime'))
        try: import live
        finally: sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            registry=Registry.initialize(Path(directory)/'db.sqlite3','admin@example.test','local admin password')
            calls=[]
            async def code(request):
                calls.append(await request.json())
                self.assertNotIn('Cookie', request.headers)
                self.assertTrue(request.headers.get('X-Cinter-Runtime-Owner'))
                return web.json_response({'ok':True})
            upstream=web.Application(); upstream.router.add_post('/code/command',code)
            async with TestServer(upstream) as server:
                gateway=live.LiveAPI(registry,runtime_origin=str(server.make_url('/')).rstrip('/'),account_policy=True)
                async with TestClient(TestServer(gateway.app()),cookie_jar=CookieJar(unsafe=True)) as client:
                    async def command(): return await client.post('/code/command',json={'operation':'read-directory','path':'/'})
                    self.assertEqual((await command()).status,401)
                    self.assertEqual((await client.get('/host/code-workspace')).status,401)
                    self.assertEqual((await client.get('/code/preview/test')).status,401)
                    self.assertEqual((await client.get('/api?route=/code/command')).status,400)
                    await client.post('/api/v1/auth/login',json={'email':'admin@example.test','password':'local admin password'})
                    me=await (await client.get('/api/v1/accounts/me')).json()
                    self.assertEqual((await command()).status,403)
                    self.assertEqual(calls,[])
                    async def change(action,sku):
                        result=await client.post('/api/v1/admin/licenses',headers={'X-CSRF-Token':me['csrf_token']},json={'action':action,'sku':sku,'id':me['id'],'reason':'fixture'})
                        self.assertEqual(result.status,200,await result.text())
                    await change('grant','developer')
                    self.assertEqual((await command()).status,200)
                    await change('grant','code');await change('revoke','developer')
                    self.assertEqual((await command()).status,200)
                    await change('revoke','code')
                    self.assertEqual((await command()).status,403)
                    self.assertEqual(len(calls),2)
                    self.assertEqual((await client.get('/host/code-workspace')).status,403)
                    self.assertEqual((await client.get('/code/preview/test')).status,403)
                    # The internal runtime may not accept caller-originated requests.
                    out=[]
                    with patch.object(live.runtime,'_LOCAL_ACCOUNT_POLICY',True),patch.object(live.runtime,'_LOCAL_ACCOUNT_OWNER',gateway.runtime_owner):
                        b''.join(live.runtime._local_application({'PATH_INFO':'/code/command','REQUEST_METHOD':'POST'},lambda status,headers:out.append(status)))
                    self.assertTrue(out[0].startswith('403'))

    async def test_account_policy_owner_boundaries(self):
        import sys
        from aiohttp import web
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        sys.path.insert(0,str(webapp/'runtime'))
        try: import live
        finally: sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve()
            registry=Registry.initialize(root/'db.sqlite3','admin@example.test','local admin password')
            for path in ('InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html',
                         'InteractiveFiction/Blockbench/Web/index.html', 'browser/codeoss/if/games.json',
                         'browser/terrain-atelier/index.html', 'frontend/index.html'):
                file=root/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_text('fixture')
            calls=[]
            async def upstream(request):
                calls.append(request.path)
                return web.Response(text='preview',headers={'Cache-Control':'public, max-age=60','ETag':'"fixture"'})
            app=web.Application();app.router.add_route('*','/{path:.*}',upstream)
            async with TestServer(app) as server:
                origin=str(server.make_url('/')).rstrip('/')
                gateway=live.LiveAPI(registry,builds=root,browser_assets=root/'browser',
                    converter_frontend=root/'frontend',converter_grant='fixture',converter_origin=origin,
                    runtime_origin=origin,account_policy=True)
                async with TestClient(TestServer(gateway.app()),cookie_jar=CookieJar(unsafe=True)) as client:
                    code='/codeoss/out/vs/code/browser/workbench/workbench.html'
                    voxel='/blockbench/index.html'
                    terrain='/terrain-atelier/index.html'
                    media='/creative-suite/media-encoder/index.html'
                    assets='/assets-library/SVG/Assets/private.glb'
                    proxy='/creative-suite/media-encoder/api/jobs'
                    publisher='/api/live/craftmaster/open'
                    preview='/code/preview/test/Source/story.ni'
                    self.assertEqual((await client.get('/codeoss/if/games.json')).status,200)
                    for path in (code,'/websites/dev'+code,voxel,terrain,media,assets,proxy,preview,'/websites/dev'+preview):
                        self.assertEqual((await client.get(path)).status,401,path)
                    await client.post('/api/v1/auth/login',json={'email':'admin@example.test','password':'local admin password'})
                    me=await (await client.get('/api/v1/accounts/me')).json()
                    for path in (code,voxel,terrain,media,assets,proxy,preview):
                        self.assertEqual((await client.get(path)).status,403,path)
                    self.assertEqual(calls,[])
                    async def change(action,sku):
                        response=await client.post('/api/v1/admin/licenses',headers={'X-CSRF-Token':me['csrf_token']},json={'action':action,'sku':sku,'id':me['id'],'reason':'fixture'})
                        self.assertEqual(response.status,200,await response.text())
                    await change('grant','studio')
                    for path in (code,'/websites/dev'+code,voxel,terrain,media):
                        self.assertEqual((await client.get(path)).status,200,path)
                    response=await client.get('/websites/dev'+preview)
                    self.assertEqual(response.status,200)
                    self.assertEqual(response.headers['Cache-Control'],'no-store')
                    self.assertNotIn('ETag',response.headers)
                    self.assertEqual(calls,[preview])
                    for path in (assets,proxy,'/api/search'):
                        self.assertEqual((await client.get(path)).status,403,path)
                    origin_header={'Origin':str(client.make_url('/')).rstrip('/')}
                    self.assertEqual((await client.post(publisher,headers=origin_header,json={})).status,403)
                    self.assertEqual((await client.post(proxy,headers=origin_header,json={})).status,403)
                    self.assertEqual(calls,[preview])
                    await change('revoke','studio')
                    for path in (code,voxel,terrain,media,preview):
                        self.assertEqual((await client.get(path)).status,403,path)

    async def test_restricted_static_isolated_and_range_revocation(self):
        import sys
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        sys.path.insert(0,str(webapp/'runtime'))
        try: import live
        finally: sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve();site=root/'site';site.mkdir()
            registry=Registry.initialize(root/'staging.sqlite3','admin@example.test','local admin password')
            for relative in ('index.html','codeoss/index.html','codeoss/out/workbench.js','codeoss/if/game.z8','identifire/renderers/card.js',
                             'terminal-games/projects/private/index.html','_builds-assets/private.glb','private.sqlite3','livereload'):
                path=site/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('0123456789')
            origin='https://stage.example.test'
            gateway=live.LiveAPI(registry,account_policy=True,restricted_site=site,origin=origin)
            async with TestClient(TestServer(gateway.app())) as client:
                headers={'Host':'stage.example.test','Origin':origin}
                async def get(path,**extra): return await client.get(path,headers={**headers,**extra})
                self.assertEqual((await get('/')).status,200)
                status = await (await get('/api/live/status')).json()
                self.assertEqual(status['mode'], 'local-restricted')
                self.assertTrue(status['local_preview'])
                self.assertEqual((await get('/codeoss/if/game.z8')).status,200)
                self.assertEqual((await get('/codeoss/out/workbench.js')).status,401)
                self.assertEqual((await get('/websites/dev/codeoss/out/workbench.js')).status,401)
                self.assertEqual((await get('/CODEOSS/out/workbench.js')).status,401)
                self.assertEqual((await get('/websites/dev//codeoss/out/workbench.js')).status,404)
                self.assertEqual((await get('/identifire/renderers/card.js')).status,401)
                for path in ('/private.sqlite3','/livereload','/_builds-assets/private.glb','/terminal-games/projects/private/index.html'):
                    self.assertEqual((await get(path)).status,404,path)
                self.assertEqual((await get('/api?resource=command')).status,400)
                response=await client.post('/api/v1/auth/login',headers=headers,json={'email':'admin@example.test','password':'local admin password'})
                self.assertEqual(response.status,200,await response.text())
                headers['Cookie']=COOKIE+'='+response.cookies[COOKIE].value
                me=await (await get('/api/v1/accounts/me')).json()
                self.assertEqual((await get('/codeoss/out/workbench.js')).status,403)
                async def change(action):
                    response=await client.post('/api/v1/admin/licenses',headers={**headers,'X-CSRF-Token':me['csrf_token']},json={'action':action,'sku':'studio','id':me['id'],'reason':'fixture'})
                    self.assertEqual(response.status,200,await response.text())
                await change('grant')
                response=await get('/codeoss/out/workbench.js',Range='bytes=2-5')
                self.assertEqual(response.status,206);self.assertEqual(await response.text(),'2345')
                self.assertEqual(response.headers['Cache-Control'],'no-store')
                self.assertEqual((await get('/identifire/renderers/card.js')).status,200)
                await change('revoke')
                self.assertEqual((await get('/codeoss/out/workbench.js',Range='bytes=2-5')).status,403)
                self.assertEqual((await get('/identifire/renderers/card.js')).status,403)

    def test_shared_federation_controls_visible_and_fail_closed(self):
        import shutil, subprocess
        node=shutil.which('node')
        if not node: self.skipTest('Node unavailable')
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        script=r"""
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const html=fs.readFileSync('layouts/partials/overlays/settings_panel.html','utf8');
const section=html.match(/<section data-ucreg-federation([^>]*)>([\s\S]*?)<\/section>/);
assert(section);assert(!/\bhidden\b/.test(section[1]));
const controls=[...section[2].matchAll(/<button type="button" class="ucreg-provider-button" data-settings-action-row data-ucreg-provider="(\w+)" data-order="(\d+)" data-label="([^"]+)" disabled>([\s\S]*?)<\/button>/g)].map(m=>{
 const label={textContent:m[3]},badge={textContent:'Not configured'},profile={textContent:'',hidden:true};
 assert(m[4].includes('data-ucreg-provider-label')&&m[4].includes('data-ucreg-provider-badge'));
 assert(m[4].includes('"name" "'+m[1]+'"'));assert(fs.existsSync('Assets/svg/'+m[1]+'.svg'));
 return {dataset:{ucregProvider:m[1],order:m[2],label:m[3]},disabled:true, label,badge,profile,after(list){this.list=list;},querySelector:s=>s==='[data-ucreg-provider-label]'?label:s==='[data-ucreg-provider-accounts]'?profile:badge};
});
assert.deepEqual(controls.map(b=>b.dataset.ucregProvider),['microsoft','steam','apple','discord','cloudflare']);
const nodes=Object.fromEntries(['provider-heading','provider-status','cancel-authorization','linked','link-password','account-status','provider-buttons','unavailable-buttons','unavailable'].map(k=>['[data-ucreg-'+k+']',{textContent:'',hidden:true}]));
const input={value:''};nodes['[data-ucreg-link-password]'].querySelector=()=>input;
const active=nodes['[data-ucreg-provider-buttons]'],other=nodes['[data-ucreg-unavailable-buttons]'];
for(const container of [active,other])container.appendChild=button=>{button.parent=container;};
const panel={hidden:true,querySelector:s=>nodes[s],querySelectorAll:s=>s==='[data-ucreg-provider]'?controls:controls.map(b=>b.list).filter(Boolean)};
const root={isConnected:true,querySelector:s=>s==='[data-ucreg-federation]'?panel:nodes[s]};
const source=fs.readFileSync('static/Code/Components/SettingsPanel.js','utf8');
global.window=new EventTarget();global.document={readyState:'loading',addEventListener(){},createElement(){return {children:[],append(...items){this.children.push(...items)},appendChild(item){this.children.push(item)},setAttribute(){},remove(){}}}};
vm.runInThisContext(source,{filename:'SettingsPanel.js'});
const workspace=Object.create(AccountSettings.prototype);workspace.gCinter={Accounts:{state:null}};
let providers=[],calls=[],redirects=[];global.window={location:{protocol:'http:',assign:url=>redirects.push(url)}};
workspace.UCRegRequest=async (...args)=>{calls.push(args);if(args[0].endsWith('/providers'))return {providers};return {url:'https://provider.example.test/authorize'};};
const render=state=>{workspace.gCinter.Accounts.state=state;return workspace.RenderUCRegProviders(root,state);};
const allDisabled=()=>assert(controls.every(b=>b.disabled));
const button=p=>controls.find(b=>b.dataset.ucregProvider===p);
assert.equal(button('google'),undefined); // Deferred provider is absent even when advertised by the server.
(async()=>{
 await render({status:'anonymous'});assert(!panel.hidden);allDisabled();assert(controls.every(b=>b.parent===other&&b.label.textContent===b.dataset.label));assert(button('apple').badge.textContent==='Not configured');assert.equal(button('interserver'),undefined);assert(nodes['[data-ucreg-provider-status]'].textContent.includes('Use your email'));assert(nodes['[data-ucreg-link-password]'].hidden);
 const account={csrf_token:'fixture-csrf',connected_providers:['discord'],connected_identities:[{provider:'discord',reference:'one',email:'first@example.test'},{provider:'discord',reference:'two',email:'second@example.test'}]};
 await render({status:'authenticated',account});assert(!panel.hidden);allDisabled();assert(button('discord').badge.textContent==='Connected');assert(button('discord').parent===active);assert(controls.every(b=>b.parent===active));
 providers=['discord','google','steam','unknown'];await render({status:'authenticated',account});assert(!button('steam').disabled);assert(button('steam').label.textContent==='Connect Steam');assert(button('steam').parent===active);assert(!button('discord').disabled);assert(button('discord').list.children[0].children[0].textContent.includes('first@example.test'));assert(button('discord').list.children[1].children[0].textContent.includes('second@example.test'));assert(button('apple').disabled);assert(nodes['[data-ucreg-link-password]'].hidden);
 const count=calls.length;await button('steam').onclick();assert.equal(calls.length,count);assert(nodes['[data-ucreg-provider-status]'].textContent.includes('Confirm'));input.value='fixture-password';await button('steam').onclick();assert.deepEqual(calls.at(-1),['/api/v1/auth/start',{provider:'steam',mode:'link',current_password:'fixture-password'},'fixture-csrf']);assert.equal(input.value,'');assert.equal(redirects.length,1);assert(nodes['[data-ucreg-link-password]'].hidden);
 await render({status:'anonymous'});assert.equal(button('google'),undefined);assert(!button('discord').disabled);assert(!button('steam').disabled);await button('discord').onclick();assert.deepEqual(calls.at(-1),['/api/v1/auth/start',{provider:'discord',mode:'login'},undefined]);assert.equal(redirects.length,2);
 // Java's missing profile is a passive instruction, not another OAuth action or a developer error.
 providers=['microsoft','steam'];
 for (const profile of [undefined,{java:{name:'',status:'Minecraft Services denied application access (HTTP 403); App ID review may be required'},bedrock:{name:'Xbox Fixture'}}]) {
     account.minecraft_profile=profile;
     const requestsBefore=calls.length, redirectsBefore=redirects.length;
     await render({status:'authenticated',account});
     const row=button('microsoft').list.children.at(-1);
     assert(row.children[0].children.some(n=>n.textContent==='Minecraft Java: Log into a Minecraft Java server managed by Terminal'));
     assert(!row.children[0].children.some(n=>n.textContent.includes('App ID review')));
     assert.equal(row.children[1].children[0].textContent,profile?'Change Bedrock account':'Connect Bedrock');
     assert.equal(calls.length,requestsBefore+1);assert.equal(calls.at(-1)[0],'/api/v1/auth/providers');assert.equal(redirects.length,redirectsBefore);
 }
 // Bedrock keeps the existing separate consent action and previously obtained names.
 account.minecraft_profile={java:{name:'JavaFixture'},bedrock:{name:'Xbox Fixture'}};
 await render({status:'authenticated',account});const gameRow=button('microsoft').list.children.at(-1);
 assert(gameRow.children[0].children.some(n=>n.textContent==='Minecraft Java: JavaFixture'));
 assert(gameRow.children[0].children.some(n=>n.textContent==='Minecraft Bedrock / Xbox: Xbox Fixture'));
 const gameButton=gameRow.children[1].children[0];assert.equal(gameButton.textContent,'Change Bedrock account');
 input.value='fixture-password';await gameButton.onclick();assert.deepEqual(calls.at(-1),['/api/v1/auth/start',{provider:'microsoft',mode:'link',resource:'minecraft',current_password:'fixture-password'},'fixture-csrf']);
 assert.equal(redirects.length,3);redirects.pop();
 // New local Java joins require a single explicit decision; no name or UUID is sent by the browser.
 account.minecraft_profile={java:{name:'OldUnconfirmed',source:'local_server'},bedrock:{name:'Xbox Fixture'}};
 account.java_connection_offer={id:'fixture-offer',name:'NewPlayer',replaces:'OldUnconfirmed'};
 workspace.isVisible=()=>false;let decisions=0;workspace.RefreshUCRegAccount=async(r,fresh)=>{assert.equal(r,root);assert(fresh);decisions++;};
 await render({status:'authenticated',account});
 let javaPrompt=button('microsoft').list.children.at(-1);
 assert(javaPrompt.children[0].textContent.includes('Replace Minecraft Java player OldUnconfirmed with NewPlayer?'));
 assert(button('microsoft').list.children.at(-2).children[0].children.some(n=>n.textContent==='Minecraft Java: Log into a Minecraft Java server managed by Terminal'));
 await javaPrompt.children[1].children[1].onclick();assert.deepEqual(calls.at(-1),['/api/v1/accounts/minecraft/java/confirm',{offer:'fixture-offer',accept:false},'fixture-csrf']);
 await javaPrompt.children[1].children[0].onclick();assert.deepEqual(calls.at(-1),['/api/v1/accounts/minecraft/java/confirm',{offer:'fixture-offer',accept:true},'fixture-csrf']);assert.equal(decisions,2);
 delete account.java_connection_offer;
 delete account.minecraft_profile;
 // Recent authorization must omit the password, and stale server policy must ask for it.
 workspace.UCRegRequest=async (...args)=>{calls.push(args);if(args[0].endsWith('/providers'))return {providers:['steam'],link_confirmation_required:false};const error=Error('Confirm your CinterForge password to connect services');error.status=428;throw error;};
 await render({status:'authenticated',account});assert(nodes['[data-ucreg-link-password]'].hidden);await button('steam').onclick();assert.deepEqual(calls.at(-1),['/api/v1/auth/start',{provider:'steam',mode:'link'},'fixture-csrf']);assert(!nodes['[data-ucreg-link-password]'].hidden);assert(!button('steam').disabled);
 // Provider-only accounts must not be asked for a nonexistent password.
 const providerOnly={...account,password_configured:false};
 workspace.UCRegRequest=async (...args)=>{calls.push(args);return {providers:['steam'],link_confirmation_required:true};};
 await render({status:'authenticated',account:providerOnly});const before=calls.length;await button('steam').onclick();
 assert.equal(calls.length,before);assert(nodes['[data-ucreg-link-password]'].hidden);assert(nodes['[data-ucreg-provider-status]'].textContent.includes('Sign out and sign in again'));
 workspace.UCRegRequest=async (...args)=>{calls.push(args);if(args[0].endsWith('/providers'))return {providers:['steam'],link_confirmation_required:false};const error=Error('Sign out and sign in again with a connected service before connecting another service.');error.status=428;throw error;};
 await render({status:'authenticated',account:providerOnly});await button('steam').onclick();
 assert(nodes['[data-ucreg-link-password]'].hidden);assert(!button('steam').disabled);
 // Native uses the host-opened browser and polls a one-use claim; it never navigates the WebView.
 window.CINTERFORGE_DESKTOP_HOST=true;let polls=0,refreshed=0;const claim='C'.repeat(64);
 workspace.UCRegRequest=async (path,body)=>{if(path.endsWith('/providers'))return {providers:['steam']};if(path.endsWith('/start'))return {claim};assert.equal(path,'/api/v1/auth/native/claim');assert.deepEqual(body,{claim});return {status:++polls===1?'pending':'complete'};};
 workspace.RefreshUCRegAccount=async(r,fresh)=>{assert.equal(r,root);assert(fresh);refreshed++;};
 await render({status:'anonymous'});await button('steam').onclick();assert.equal(polls,2);assert.equal(refreshed,1);assert.equal(redirects.length,2);
 // Abandon an Apple browser authorization without returning to Terminal.
 // The existing shared control must permit cancellation and another provider.
 let cancelled=0, started=[];
 workspace.UCRegRequest=async (path,body)=>{
     if(path.endsWith('/providers'))return {providers:['apple','steam','microsoft','discord','cloudflare']};
     if(path.endsWith('/start')){started.push(body.provider);return {claim};}
     assert.equal(path,'/api/v1/auth/native/claim');
     if(body.cancel){cancelled++;return {status:'cancelled'};}
     return {status:'pending'};
 };
 await render({status:'anonymous'});const attempt=button('apple').onclick();
 await Promise.resolve();allDisabled();
 const cancel=nodes['[data-ucreg-cancel-authorization]'];
 assert.equal(cancel.hidden,false,'pending browser authorization has no cancel control');
 // Account refresh/reopening must neither lose the claim nor allow a competing flow.
 await render({status:'anonymous'});allDisabled();assert.equal(cancel.hidden,false);
 await button('steam').onclick();assert.deepEqual(started,['apple']);
 cancel.onclick();await attempt;assert.equal(cancelled,1);assert(cancel.hidden);
 for(const b of controls)assert(!b.disabled);
 assert.match(nodes['[data-ucreg-provider-status]'].textContent,/cancelled/i);
 // Provider failure must release all configured controls as well.
 workspace.UCRegRequest=async (path,body)=>{
     if(path.endsWith('/providers'))return {providers:['apple','steam','microsoft','discord','cloudflare']};
     if(path.endsWith('/start')){started.push(body.provider);return {claim};}
     const error=Error('Provider sign-in cancelled or invalid');error.status=401;throw error;
 };
 await button('steam').onclick();assert.deepEqual(started,['apple','steam']);assert(cancel.hidden);
 for(const b of controls)assert(!b.disabled);
 assert.match(nodes['[data-ucreg-provider-status]'].textContent,/cancelled or invalid/);
 // Failure before the browser opens and expiry without a callback must also unlock.
 workspace.UCRegRequest=async path=>{
     if(path.endsWith('/providers'))return {providers:['apple','steam','microsoft','discord','cloudflare']};
     throw Error('Could not open the external browser for sign-in');
 };
 await button('discord').onclick();assert(cancel.hidden);
 for(const b of controls)assert(!b.disabled);
 assert.match(nodes['[data-ucreg-provider-status]'].textContent,/Could not open/);
 workspace.UCRegRequest=async path=>path.endsWith('/providers')?{providers:['apple','steam','microsoft','discord','cloudflare']}:path.endsWith('/start')?{claim}:{status:'pending'};
 const realNow=Date.now;let now=0;Date.now=()=>now;
 try {
     const expired=button('cloudflare').onclick();await Promise.resolve();now=600001;await expired;
 } finally {Date.now=realNow;}
 assert(cancel.hidden);for(const b of controls)assert(!b.disabled);
 assert.match(nodes['[data-ucreg-provider-status]'].textContent,/expired/);
 window.CINTERFORGE_DESKTOP_HOST=false;
 workspace.UCRegRequest=async()=>{throw Error('offline')};await render({status:'anonymous'});assert(!panel.hidden);allDisabled();assert(nodes['[data-ucreg-provider-status]'].textContent.includes('could not be checked'));
 let resolve;workspace.UCRegRequest=()=>new Promise(r=>resolve=r);const pending=render({status:'authenticated',account});await render({status:'offline'});resolve({providers:['steam']});await pending;assert(!panel.hidden);allDisabled();assert(controls.every(b=>b.onclick===null));assert(!nodes['[data-ucreg-linked]'].textContent.includes('Google'));
 // A second render of the same snapshot also supersedes older discovery.
 const state={status:'anonymous'};let first,second;workspace.UCRegRequest=()=>new Promise(r=>{if(!first)first=r;else second=r;});const a=render(state),b=render(state);second({providers:[]});await b;first({providers:['apple']});await a;allDisabled();assert(button('apple').badge.textContent==='Not configured');
 console.log('Federation controls: authored logos, configured and connected groups, fail-closed unavailable controls, native handoff, discovery failure and stale responses passed');
})().catch(e=>{console.error(e);process.exit(1)});
"""
        result=subprocess.run([node,'-e',script],cwd=webapp,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_account_settings_overlay_uses_shared_session_and_navigation(self):
        """Exercise real Settings and account scripts with only the HTTP boundary substituted."""
        import shutil
        executable = shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable:
            self.skipTest('Chromium unavailable for account overlay test')
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest('Playwright unavailable for account overlay test')
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        settings = (webapp / 'layouts/partials/overlays/settings_panel.html').read_text()
        universe = (webapp / 'layouts/workspace/universe.html').read_text()
        self.assertNotIn('data-ucreg-tab="login"', universe)
        self.assertNotIn('data-ucreg-login', universe)
        self.assertEqual(settings.count('<form data-ucreg-login'), 1)
        self.assertIn('action: open-account', (webapp / 'data/components/dropdowns/profile_menu.yaml').read_text())
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=executable, args=['--no-sandbox'], timeout=10000)
            try:
                for desktop in (False, True):
                    with self.subTest(desktop=desktop):
                        page = browser.new_page()
                        page.set_default_timeout(5000)
                        page.set_content('<button data-action="open-account">Account</button>'+settings)
                        page.evaluate('''desktop=>{
                            window.CINTERFORGE_DESKTOP_HOST=desktop;
                            window.CINTERFORGE_WEB_MODE=!desktop;
                            window.fixtureUser=null;
                            window.fixtureRole='admin';
                            window.adminReads=0;
                            window.fixtureStarts=[];
                            window.fixtureCancels=0;
                            window.fixtureAuthorizationComplete=false;
                            const reply=(status,data)=>({status,ok:status===200,json:async()=>structuredClone(data)});
                            window.fetch=async(path,options)=>{
                                if(path==='/api/v1/accounts/me')return fixtureUser?reply(200,fixtureUser):reply(401,{});
                                if(path==='/api/v1/auth/login'){
                                    fixtureUser={id:1,cinterforge_id:'ABC123',email:'fixture@example.test',role:fixtureRole,
                                        csrf_token:'fixture-csrf',owned_skus:['code'],entitlements:['code'],connected_providers:['steam'],
                                        connected_identities:[{provider:'steam',reference:'76561198000000000',name:'Fixture Persona',email:'',name_source:'local_steam_client'},{provider:'steam',reference:'76561198000000001',name:'Other Persona',email:''}]};
                                    return reply(200,{});
                                }
                                if(path==='/api/v1/auth/logout'){window.fixturePreviousUser=fixtureUser;fixtureUser=null;return reply(200,{});}
                                if(path==='/api/v1/accounts/identities/unlink'){const body=JSON.parse(options.body);fixtureUser.connected_identities=fixtureUser.connected_identities.filter(i=>i.provider!==body.provider||i.reference!==body.reference);return reply(200,{success:true});}
                                if(path==='/api/v1/auth/providers')return reply(200,{providers:['steam','google','apple','microsoft','discord','cloudflare'],link_confirmation_required:false});
                                if(path==='/api/v1/auth/start'){
                                    fixtureStarts.push(JSON.parse(options.body).provider);
                                    return reply(200,{claim:'C'.repeat(64)});
                                }
                                if(path==='/api/v1/auth/native/claim'){
                                    const body=JSON.parse(options.body);
                                    if(body.cancel){fixtureCancels++;return reply(200,{status:'cancelled'});}
                                    if(fixtureAuthorizationComplete){fixtureUser=fixturePreviousUser;return reply(200,{status:'complete'});}
                                    return reply(200,{status:'pending'});
                                }
                                if(path==='/api/v1/admin/users'){
                                    if(fixtureUser?.role!=='admin')return reply(403,{});
                                    adminReads++;return reply(200,{data:[{id:1,cinterforge_id:'ABC123',email:'fixture@example.test',role:'admin',is_active:1}]});
                                }
                                throw Error(path);
                            };
                        }''', desktop)
                        page.add_script_tag(path=webapp / 'static/Code/Components/SettingsPanel.js')
                        page.add_script_tag(path=webapp / 'static/Code/CinterForge.js')
                        page.evaluate('Cinter.Accounts.refresh()')
                        page.locator('[data-action="open-account"]').click()
                        root = page.locator('[data-account-settings]')
                        login = root.locator('[data-ucreg-login]')
                        federation = root.locator('[data-ucreg-signin-layout]')
                        nav = lambda name: page.locator('[data-settings-nav-item][data-section="account-'+name+'"]')
                        for name in ('federation','password','licenses','users'):
                            nav(name).dispatch_event('click')
                            login.wait_for(state='visible')
                            self.assertFalse(root.locator('[data-ucreg-users]').is_visible())
                            self.assertFalse(root.locator('[data-ucreg-password]').is_visible())
                        # The requested section opens after sign-in, without a workspace change.
                        nav('licenses').dispatch_event('click')
                        login.locator('[name=email]').fill('fixture@example.test')
                        login.locator('[name=password]').fill('test password')
                        login.locator('button').click()
                        root.locator('[data-ucreg-owned]').wait_for(state='visible')
                        self.assertIn('code', root.locator('[data-ucreg-owned-skus]').inner_text())
                        self.assertFalse(login.is_visible())
                        self.assertFalse(federation.is_visible())
                        nav('federation').dispatch_event('click')
                        federation.wait_for(state='visible')
                        self.assertEqual(set(root.locator('[data-ucreg-provider-buttons] [data-ucreg-provider]').evaluate_all('(buttons)=>buttons.map(b=>b.dataset.ucregProvider)')),
                                         {'microsoft','steam','apple','discord','cloudflare'})
                        self.assertEqual(root.locator('[data-ucreg-provider="google"]').count(),0)
                        steam = root.locator('[data-ucreg-provider="steam"]')
                        self.assertIn('Connect / add account',steam.locator('[data-ucreg-provider-badge]').inner_text())
                        identities = root.locator('[data-ucreg-identity-list="steam"]')
                        self.assertEqual(root.locator('[data-ucreg-refresh-profiles]').count(),0)
                        nav('password').dispatch_event('click')
                        page.evaluate("fixtureUser.connected_identities[0].name='Updated Persona'")
                        nav('federation').dispatch_event('click')
                        identities.get_by_text('Updated Persona', exact=False).wait_for(state='visible')
                        self.assertTrue(steam.is_enabled())
                        self.assertIn('Updated Persona',identities.inner_text())
                        self.assertIn('Other Persona',identities.inner_text())
                        self.assertIn('Steam client',identities.inner_text())
                        other = identities.locator('.ucreg-identity-row').filter(has_text='Other Persona')
                        other.get_by_role('button', name='Remove Steam account Other Persona').click()
                        other.get_by_role('button', name='Remove Steam account Other Persona').click()
                        other.wait_for(state='detached')
                        self.assertIn('Updated Persona',identities.inner_text())
                        microsoft = root.locator('[data-ucreg-identity-list="microsoft"]')
                        self.assertIn('Minecraft Java: Log into a Minecraft Java server managed by Terminal',microsoft.inner_text())
                        self.assertIn('Minecraft Bedrock / Xbox: Not connected',microsoft.inner_text())
                        page.evaluate("fixtureUser.minecraft_profile={java:{name:'JavaFixture',status:''},bedrock:{name:'Xbox Fixture',status:''}}")
                        nav('password').dispatch_event('click')
                        nav('federation').dispatch_event('click')
                        microsoft.get_by_text('Minecraft Java: JavaFixture').wait_for(state='visible')
                        self.assertIn('Minecraft Bedrock / Xbox: Xbox Fixture',microsoft.inner_text())
                        self.assertFalse(root.locator('[data-ucreg-unavailable]').is_visible())
                        nav('password').dispatch_event('click')
                        root.locator('[data-ucreg-password]').wait_for(state='visible')
                        self.assertFalse(federation.is_visible())
                        page.evaluate('''()=>{
                            const data=new Map([['Cinter.Account.ReturnSection','account-licenses']]);
                            Object.defineProperty(window,'sessionStorage',{configurable:true,value:{
                                getItem:key=>data.get(key)??null,removeItem:key=>data.delete(key)}});
                            CinterSettingsPanel.openAccountReturn();
                        }''')
                        root.locator('[data-ucreg-owned]').wait_for(state='visible')
                        self.assertIsNone(page.evaluate("sessionStorage.getItem('Cinter.Account.ReturnSection')"))
                        nav('users').dispatch_event('click')
                        root.locator('[data-ucreg-user-rows] tr').wait_for(state='visible')
                        self.assertEqual(page.evaluate('adminReads'),1)
                        page.evaluate('CinterSettingsPanel.close()')
                        self.assertFalse(root.is_visible())
                        page.locator('[data-action="open-account"]').click()
                        federation.wait_for(state='visible')
                        root.locator('[data-ucreg-logout]').click()
                        login.wait_for(state='visible')
                        self.assertEqual(root.locator('[data-ucreg-user-rows] tr').count(),0)
                        if desktop:
                            # Exercise the real overlay's DOM, close/reopen and
                            # account refresh with the same shared controller.
                            apple = root.locator('[data-ucreg-provider="apple"]')
                            cancel = root.locator('[data-ucreg-cancel-authorization]')
                            apple.click()
                            cancel.wait_for(state='visible')
                            self.assertFalse(steam.is_enabled())
                            page.evaluate('CinterSettingsPanel.close()')
                            page.locator('[data-action="open-account"]').click()
                            cancel.wait_for(state='visible')
                            self.assertFalse(steam.is_enabled())
                            cancel.click()
                            cancel.wait_for(state='hidden')
                            steam.click()
                            self.assertEqual(page.evaluate('fixtureStarts'),['apple','steam'])
                            self.assertEqual(page.evaluate('fixtureCancels'),1)
                            page.evaluate('fixtureAuthorizationComplete=true')
                            page.wait_for_function("Cinter.Accounts.state.account?.cinterforge_id==='ABC123'")
                            cancel.wait_for(state='hidden')
                            self.assertTrue(apple.is_enabled())
                            root.locator('[data-ucreg-logout]').click()
                            login.wait_for(state='visible')
                        page.evaluate("fixtureRole='member'")
                        nav('users').dispatch_event('click')
                        login.locator('[name=email]').fill('fixture@example.test')
                        login.locator('[name=password]').fill('test password')
                        login.locator('button').click()
                        page.wait_for_function("Cinter.Accounts.state.account?.role==='member'")
                        self.assertFalse(nav('users').is_visible())
                        self.assertEqual(nav('federation').get_attribute('aria-current'),'page')
                        self.assertFalse(root.locator('[data-ucreg-users]').is_visible())
                        self.assertEqual(page.evaluate('adminReads'),1)
                        page.close()
            finally:
                browser.close()

    def test_account_gateway_routes_are_same_origin(self):
        import shutil, subprocess
        node=shutil.which('node')
        if not node: self.skipTest('Node unavailable')
        source=Path(__file__).resolve().parents[3]/'CinterForgeWebApp/static/Code/CinterForge.js'
        js=r"""
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const text=fs.readFileSync(process.argv[1],'utf8');
for(const origin of ['http://localhost:20380','https://stage.example.test']) {
 const location=new URL(origin+'/?cinterApi=local');
 const ctx={Cinter:{},window:{CINTERFORGE_ACCOUNT_GATEWAY:true,CINTERFORGE_WEB_MODE:true,location},document:{documentElement:{dataset:{}}},URL,URLSearchParams};
 vm.runInNewContext(text,ctx,{filename:'CinterForge.js'});
 assert(ctx.Cinter.Web.enabled);assert.equal(ctx.Cinter.Web.apiBase(),'/api');
 for(const route of ['/api/initialize','/api/packs','/api/packs/code','/api/assets/card','/api/gallery']) assert.equal(ctx.Cinter.Web.endpoint(route),route);
}
"""
        result=subprocess.run([node,'-e',js,str(source)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_single_code_extension_stages_identical_worker(self):
        """Exercise the real Server and Terminal staging owners without rebuilding Code."""
        import shutil, subprocess, sys
        from cf.ifserver.maintenance import extension_bundle as owner
        from cf.ifserver.maintenance.install import codeoss_install
        from cf.ifserver.engine.http_paths import resolve_ifplayer_http_path
        workspace = Path(__file__).resolve().parents[3]
        terminal = workspace / 'CinterForgeTerminal'
        if str(terminal) not in sys.path:
            sys.path.insert(0, str(terminal))
        from host.codeoss import extension_bundle as adapter, producer, setup
        source = owner.authored_extension()
        self.assertEqual(adapter.authored_extension(), source)
        self.assertIs(adapter.render_extension_bundle, owner.render_extension_bundle)
        self.assertFalse(owner.source_files(terminal / 'webapp/codeoss/extension'))
        self.assertFalse(owner.source_files(workspace / 'CinterForgeWebApp/static/Code/IFPlayer/Authoring/codeoss_extension'))
        fingerprint = owner.extension_fingerprint(source)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server_web, terminal_web = root/'ServerWeb', root/'TerminalWeb'
            codeoss_install._stage_cinterforge_extension(server_web)
            producer._stage_cinterforge_extension(terminal_web)
            server_ext = server_web/'extensions/cinterforge-if'
            terminal_ext = terminal_web/'extensions/cinterforge-if'
            expected = owner.render_extension_bundle(source).encode()
            for ext in (server_ext, terminal_ext):
                self.assertEqual((ext/'extension.bundle.js').read_bytes(), expected)
                self.assertEqual(json.loads((ext/'package.json').read_text())['browser'], './extension.bundle.js')
                for path in owner.source_files(source):
                    if path.name != 'package.json':
                        self.assertEqual((ext/path.relative_to(source)).read_bytes(), path.read_bytes())
            self.assertEqual((server_ext/'package.json').read_bytes(), (terminal_ext/'package.json').read_bytes())
            self.assertTrue(setup._extension_matches_source(terminal_web))
            self.assertEqual((terminal_ext/'Preview.css').read_bytes(), (terminal/'webapp/css/12-code.css').read_bytes())
            publication = root/'Publication'; publication.mkdir()
            with patch.object(codeoss_install, 'codeoss_web_root', return_value=server_web):
                served = resolve_ifplayer_http_path('/codeoss/extensions/cinterforge-if/package.json', publication)
                self.assertEqual(served, server_ext/'package.json')
                self.assertEqual(json.loads(served.read_text())['browser'], './extension.bundle.js')
            # A source bundle with missing or malformed language resources must
            # be rejected before replacing the previously staged extension.
            incomplete = root / 'IncompleteExtension'
            shutil.copytree(source, incomplete)
            for relative in ('package.nls.json', 'language-configuration.json',
                             'syntaxes/inform6.tmLanguage.json',
                             'syntaxes/inform7.tmLanguage.json', 'syntaxes/zil.tmLanguage.json'):
                resource = incomplete / relative
                original = resource.read_bytes()
                with self.subTest(missing=relative):
                    resource.unlink()
                    with self.assertRaisesRegex(FileNotFoundError, relative):
                        owner.stage_extension(incomplete, server_ext)
                    with self.assertRaisesRegex(FileNotFoundError, relative):
                        owner.extension_fingerprint(incomplete)
                    self.assertEqual((server_ext/'extension.bundle.js').read_bytes(), expected)
                    resource.write_bytes(original)
                with self.subTest(invalid=relative):
                    resource.write_text('{invalid')
                    with self.assertRaisesRegex(ValueError, relative):
                        owner.stage_extension(incomplete, server_ext)
                    self.assertEqual((server_ext/'extension.bundle.js').read_bytes(), expected)
                    resource.write_bytes(original)
            manifest_path = incomplete / 'package.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['contributes']['grammars'][0]['path'] = '../outside.json'
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'Unsafe Code-OSS extension resource path'):
                owner.stage_extension(incomplete, server_ext)
            self.assertEqual((server_ext/'extension.bundle.js').read_bytes(), expected)
            # Re-staging removes obsolete generated members and never edits source.
            (terminal_ext/'retired.js').write_text('old')
            producer._stage_cinterforge_extension(terminal_web)
            self.assertFalse((terminal_ext/'retired.js').exists())
            self.assertEqual(owner.extension_fingerprint(source), fingerprint)
            node = shutil.which('node')
            if node:
                for path in (server_ext/'extension.bundle.js', terminal_ext/'workbench_ui.js'):
                    result = subprocess.run([node, '--check', str(path)], capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_shared_code_story_source_restoration(self):
        import shutil, subprocess
        node=shutil.which('node')
        if not node: self.skipTest('Node unavailable')
        from cf.ifserver.maintenance.extension_bundle import authored_extension
        editors=[authored_extension() / 'editor/StoryEditor.js']
        js=r"""
const assert=require('node:assert/strict'), fs=require('node:fs'),vm=require('node:vm');
const uri=path=>({scheme:'cinterforge',path});
const missing=()=>Object.assign(new Error('missing'),{code:'FileNotFound'});
function fixture(entries){return {stat:async u=>{if (!(u.path in entries)) throw missing();return {type:Array.isArray(entries[u.path])?2:1}},readDirectory:async u=>entries[u.path]}};
(async()=>{
 for(const path of process.argv.slice(1)){
  let closed=[],shown=[];
  const vscode={Uri:{parse:s=>uri(s.slice('cinterforge:'.length)),joinPath:(parent,name)=>uri(parent.path+'/'+name)},FileType:{File:1,Directory:2},window:{activeTextEditor:null,showTextDocument:async doc=>shown.push(doc.uri.path)},workspace:{openTextDocument:async uri=>({uri})},commands:{executeCommand:async cmd=>{assert.equal(cmd,'workbench.action.closeActiveEditor');closed.push(vscode.window.activeTextEditor.document.uri.path);vscode.window.activeTextEditor=null;}}};
  const context={CinterForgeCode:{vscode}};vm.runInNewContext(fs.readFileSync(path,'utf8'),context,{filename:path});const C=context.CinterForgeCode;
  const browser=fixture({'/Source':[['Code',2]],'/Source/Code':[['Lobby.inform',2]],'/Source/Code/Lobby.inform':[['Source',2]],'/Source/Code/Lobby.inform/Source':[['story.ni',1]],'/Source/Code/Lobby.inform/Source/story.ni':'story'});
  const options={candidates:['/Project/Source/story.ni'],roots:['/Project/Source','/Source','/Project/cca']};
  vscode.window.activeTextEditor={document:{uri:uri('/Lobby/story.ni'),isDirty:false}};
  await C.restoreStoryEditor(browser,options);assert.deepEqual(closed,['/Lobby/story.ni']);assert.equal(shown.at(-1),'/Source/Code/Lobby.inform/Source/story.ni');
  vscode.window.activeTextEditor={document:{uri:uri('/Lobby/story.ni'),isDirty:true}};await C.restoreStoryEditor(browser,options);assert.equal(closed.length,1);
  vscode.window.activeTextEditor.document.isDirty=false;
  await assert.rejects(C.restoreStoryEditor({stat:async()=>{throw Object.assign(new Error('offline'),{code:'Unavailable'})}},options),/offline/);assert.equal(closed.length,1);
  vscode.window.activeTextEditor=null;
  await C.restoreStoryEditor(fixture({'/Project/Source/story.ni':'story'}),options);assert.equal(shown.at(-1),'/Project/Source/story.ni');
  await C.restoreStoryEditor(fixture({'/Project/cca':[['story.zil',1]],'/Project/cca/story.zil':'story'}),options);assert.equal(shown.at(-1),'/Project/cca/story.zil');
  await assert.rejects(C.restoreStoryEditor(fixture({}),options),/no active Inform or ZIL source/);
 }
})().catch(e=>{console.error(e);process.exit(1)});
"""
        result=subprocess.run([node,'-e',js,*map(str,editors)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_account_policy_navigation_projection(self):
        import shutil, subprocess
        node=shutil.which('node')
        if not node: self.skipTest('Node unavailable')
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        script=r"""
const assert=require('assert'),fs=require('fs'),vm=require('vm');global.window=new EventTarget();
window.location=new URL('http://localhost:20380');global.document={documentElement:{dataset:{}}};
const entries=JSON.parse(fs.readFileSync('static/Code/Workspaces/Workspaces.json')).workspaces;
const controls=new Set(), exits=[];
const source=fs.readFileSync('static/Code/CinterForge.js','utf8');vm.runInThisContext(source,{filename:'CinterForge.js'});
Object.assign(Cinter,{Web:{enabled:true},app_mode:'Web',gOriginalWorkspacesJSON:{workspaces:entries},gComponents:{WorkspaceSwitcher:{RemoveSession:n=>controls.delete(n)}},Accounts:{state:{status:'anonymous'}},EnsureWorkspaceControl:n=>controls.add(n),WorkspaceButtonClicked:n=>exits.push(n)});
Cinter.ReconcileWorkspaceAccess();assert(!controls.has('Code'));assert(controls.has('Universe'));assert(!controls.has('Terminal'));
Cinter.Accounts.state={status:'authenticated',account:{entitlements:['code']}};Cinter.ReconcileWorkspaceAccess();assert(controls.has('Code'));assert(controls.has('Publish'));
Cinter.gCurrentWorkspace='Code';Cinter.Accounts.state.account.entitlements=[];Cinter.ReconcileWorkspaceAccess();assert(!controls.has('Code'));assert.deepEqual(exits,['Universe']);
Cinter.gWebFullAccess=true;Cinter.ReconcileWorkspaceAccess();assert(controls.has('Code'));assert(controls.has('Publish'));
window.CINTERFORGE_DESKTOP_HOST=true;Cinter.app_mode='Desktop';Cinter.gDesktopDevelopmentAccess=true;
Cinter.gCurrentWorkspace='Terminal';Cinter.ApplyDevelopmentEntitlements({revision:1,account_mode:true,entitlements:[]});assert(!controls.has('Code'));
Cinter.Accounts.state.account.entitlements=['code'];Cinter.ReconcileWorkspaceAccess();assert(controls.has('Code'));
Cinter.Accounts.state.account.entitlements=[];Cinter.ReconcileWorkspaceAccess();assert(!controls.has('Code'));
Cinter.ApplyDevelopmentEntitlements({revision:2,account_mode:false,test_mode:false,entitlements:[]});assert(controls.has('Code'));assert.equal(controls.size,11);
const menu=fs.readFileSync('../CinterForgeTerminal/webapp/client/CinterForgeMenus.js','utf8');window.Cinter=Cinter;
window.CinterForgeClientState={browserOnly:false,$:()=>null,CODE_MENU_NAMES:[],platform:'mac'};
vm.runInThisContext(menu,{filename:'CinterForgeMenus.js'});const menus=window.CinterForgeClientState;
assert(menus.terminalItems().find(x=>x.action==='terminal:code').enabled);
Cinter.gDesktopAccountPolicy=true;assert(!menus.terminalItems().find(x=>x.action==='terminal:code').enabled);
Cinter.Accounts.state.account.entitlements=['code'];assert(menus.terminalItems().find(x=>x.action==='terminal:code').enabled);
Cinter.Accounts.state.account.entitlements=[];assert(!menus.terminalItems().find(x=>x.action==='terminal:code').enabled);

"""
        result=subprocess.run([node,'-e',script],cwd=webapp,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    async def test_local_webapp_linked_steam_persona_display(self):
        import sys
        from cf.hosted import cloudflare_runtime
        webapp = Path(__file__).resolve().parents[3]/'CinterForgeWebApp/runtime'
        sys.path.insert(0,str(webapp))
        try:
            from live import LiveAPI
        finally:
            sys.path.pop(0)
        origin = 'http://localhost:20380'
        snapshot = {'cinterforge_id':'ABC123','connected_identities':[
            {'provider':'steam','reference':'76561198000000000','name':'','email':''},
            {'provider':'steam','reference':'76561198000000001','name':'','email':''}]}
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)/'loginusers.vdf'
            cache.write_text('"users"\n{\n"76561198000000000"\n{\n"PersonaName" "Local Persona"\n}\n'
                '"76561198000000002"\n{\n"PersonaName" "Unrelated Persona"\n"MostRecent" "1"\n}\n}\n')
            gateway = LiveAPI(None, origin=origin, worker_token='a'*64)
            from unittest.mock import AsyncMock
            from cf.hosted.federation import Federation
            provider_http = AsyncMock(return_value=(200,json.dumps({'response':{'players':[
                {'steamid':'76561198000000001','personaname':'API Persona'}]}}).encode()))
            with patch.object(cloudflare_runtime,'account_request',return_value=(200,json.dumps(snapshot).encode(),[])), \
                    patch('cf.io.CinterSteam._steam_loginusers_paths',return_value=[cache]), \
                    patch('cf.hosted.federation.developer_credentials',return_value={'STEAM_API_KEY':'a'*32}), \
                    patch.object(Federation,'native_http',provider_http):
                async with TestClient(TestServer(gateway.app())) as client:
                    response = await client.get('/api/v1/accounts/me',headers={'Host':'localhost:20380'})
                    self.assertEqual(response.status,200)
                    self.assertEqual(response.headers.get('Cache-Control'),'no-store')
                    result = await response.json()
                    self.assertEqual(result['connected_identities'][0]['name'],'Local Persona')
                    self.assertEqual(result['connected_identities'][1]['name'],'API Persona')
                    self.assertEqual(result['connected_identities'][1]['name_source'],'steam_web_api')
                    provider_http.assert_awaited_once()
                    self.assertIn('steamids=76561198000000001',provider_http.call_args.args[1])
                    self.assertNotIn('Unrelated Persona',json.dumps(result))
                    self.assertEqual(snapshot['connected_identities'][0]['name'],'')

    def test_native_local_account_transport_same_database(self):
        import http.client, http.server, sys, threading, socket
        from http.cookies import SimpleCookie
        terminal=Path(__file__).resolve().parents[3]/'CinterForgeTerminal/webapp'
        sys.path.insert(0,str(terminal))
        try:
            import runtime.CinterForgeAccountTransport as transport
            from runtime.CinterForgeCapabilities import DevelopmentEntitlements, test_entitlement_required
            from runtime.CinterForgeDevTools import _server_environment_root
            from runtime.CinterForgeCardService import CinterForgeCardService
        finally: sys.path.pop(0)
        serve_account=transport.serve_account
        fixture_port=None
        for candidate in range(20351,20360):
            with socket.socket() as listener:
                try: listener.bind(("127.0.0.1",candidate))
                except OSError: continue
                fixture_port=candidate;break
        if fixture_port is None: self.skipTest("No isolated account test port available")
        # Retain the native cookie/loopback proof and execute the actual adapter,
        # real HTTP, managed child process and Server-owned account database.
        class Handler(http.server.BaseHTTPRequestHandler):
            def _native_if_display(self):
                return self.client_address[0]=='127.0.0.1' and SimpleCookie(self.headers.get('Cookie','')).get('cinter_native') is not None and SimpleCookie(self.headers.get('Cookie',''))['cinter_native'].value=='fixture-native'
            def _json(self, status, data):
                payload=json.dumps(data).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            def do_GET(self):
                if self.path=='/fixture/protected-code':
                    if not test_entitlement_required(self,'code'): self._json(200,{})
                elif not serve_account(self,'GET'): self._json(404,{})
            def do_POST(self):
                if not serve_account(self,'POST'): self._json(404,{})
            def log_message(self,*args): pass
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve(); builds=root/'Builds'; hosted=builds/'Applications/UCReg/Hosted'
            database=hosted/'Data/ucreg.sqlite3'; registry=Registry.initialize(database,'admin@example.test','local admin password')
            (root/'CinterForgeServer').symlink_to(Path(__file__).resolve().parents[2],target_is_directory=True)
            # Simulate the relocated RuntimeEnv launcher, using the actual test interpreter.
            # The account adapter must find this canonical path, not Hosted/Environment.
            runtime = _server_environment_root(builds)
            launcher = runtime / ('python/python.exe' if os.name == 'nt' else 'python/bin/cinter-python')
            launcher.parent.mkdir(parents=True)
            if os.name == 'nt':
                launcher.symlink_to(Path(sys.executable))
            else:
                import shlex
                launcher.write_text('#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' "$@"\n')
                launcher.chmod(0o755)
            self.assertFalse((hosted/'Environment').exists())
            # Management transport imports its existing verified Map SDK resource.
            # Stage the exact owner file as an explicit fixture, not a fake module.
            sdk=builds/'Applications/CinterForgeServer/ServerSDK/Stage/ServerSDK'
            name='Bedrock/Display/CinterForgeBedrockMap.py'
            resource=sdk/name;resource.parent.mkdir(parents=True)
            resource.write_bytes((Path(__file__).resolve().parents[2]/'ServerSDK'/name).read_bytes())
            (sdk/'Manifest.json').write_text(json.dumps({'schema':'cinterforge.server-sdk.v1','files':{name:hashlib.sha256(resource.read_bytes()).hexdigest()}}))
            # Substitute only the upstream workerd process at the HTTP boundary.
            # Use the same shared application adapter and real SQLite transactions.
            from cf.hosted.cloudflare_account import AccountTransport
            from unittest.mock import Mock
            from io import BytesIO
            grant = 'a'*64
            from cf.hosted.federation import FederationCore
            import asyncio
            adapter = AccountTransport(registry.apply,federation=FederationCore(registry.apply,'http://localhost:20380',{},None))
            class Worker(http.server.BaseHTTPRequestHandler):
                def do_GET(self): self.route()
                def do_POST(self): self.route()
                def route(self):
                    if self.headers.get('X-Cinter-Probe') != grant:
                        self.send_error(404); return
                    args=(self.command,self.path,dict(self.headers),self.rfile.read(int(self.headers.get('Content-Length','0'))).decode())
                    result = (asyncio.run(adapter.dispatch_federation(*args)) if self.path.startswith('/api/v1/auth/native/') else adapter.dispatch(*args))
                    self.send_response(result['status'])
                    for k,v in result['headers'].items(): self.send_header(k,v)
                    self.end_headers(); self.wfile.write(result['body'].encode())
                def log_message(self,*args): pass
            worker = http.server.HTTPServer(('127.0.0.1',fixture_port), Worker)
            worker_thread = threading.Thread(target=worker.serve_forever,daemon=True); worker_thread.start()
            from cf.build_cinterforge.tests.test_local_http import _NATIVE_CHILD_SCRIPT
            cache = root/'SteamCache/loginusers.vdf'
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text('"users"\n{\n'
                '"76561198000000000"\n{\n"PersonaName" "Local Persona"\n"AccountName" "private-login"\n}\n'
                '"76561198000000001"\n{\n"PersonaName" "Old Persona"\n}\n'
                '"76561198000000003"\n{\n"PersonaName" "Unrelated Persona"\n"MostRecent" "1"\n}\n}\n')
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1',0)); card_port=reservation.getsockname()[1]
            script = _NATIVE_CHILD_SCRIPT.replace("start_local_listener(app, '127.0.0.1', 0)",
                f"start_local_listener(app, '127.0.0.1', {card_port})")
            env = dict(os.environ, HOME=str(root), USERPROFILE=str(root), PYTHONDONTWRITEBYTECODE='1')
            env.pop('STEAM_API_KEY',None)
            env['CINTERFORGE_CONFIG_JSON'] = str(root/'nonexistent-config.json')
            # Substitute only the external Steam cache location in the real owner child.
            script = ('import sys; from pathlib import Path; from unittest.mock import patch; '
                      'patch("cf.io.CinterSteam._steam_loginusers_paths", return_value=[Path(sys.argv[1])]).start()\n' + script)
            card_service = CinterForgeCardService([sys.executable,'-B','-u','-c',script,str(cache)],
                cwd=Path(__file__).resolve().parents[2],env=env,port=card_port,startup_timeout=15)
            self.addCleanup(card_service.stop)
            child = Mock(stdin=BytesIO(),stdout=BytesIO(json.dumps({'port':fixture_port,'token':grant}).encode()+b'\n'))
            child.poll.return_value = None
            httpd=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler);httpd.mutable_builds=builds;httpd.account_service=None;httpd.account_service_lock=threading.Lock();httpd.card_service=card_service;httpd.account_environment_name='development'
            httpd.java_profile_lock=threading.Lock();httpd.java_profile_observation=None;httpd.craftmaster_admin_process=None
            httpd.development_entitlements=DevelopmentEntitlements(True);httpd.development_entitlements.apply("account")
            thread=threading.Thread(target=httpd.serve_forever,daemon=True);thread.start()
            host='127.0.0.1:'+str(httpd.server_port);cookies='cinter_native=fixture-native'
            def call(method,path,body=None,csrf=None,cookie=None,origin=None):
                conn=http.client.HTTPConnection(host,timeout=20)
                headers={'Cookie':cookies if cookie is None else cookie}
                if body is not None:headers.update({'Content-Type':'application/json','Origin':origin or 'http://'+host})
                if csrf:headers['X-CSRF-Token']=csrf
                try:
                    conn.request(method,path,json.dumps(body) if body is not None else None,headers); response=conn.getresponse();return response.status,json.loads(response.read()),response.getheader('Set-Cookie')
                finally:conn.close()
            try:
                with patch.dict(os.environ,{'CINTER_TERMINAL_RUNTIME_MODE':'developer','CINTER_BUILDS_ROOT':str(builds)}), patch.object(transport,'PORT',fixture_port), patch.object(transport.subprocess,'Popen',return_value=child):
                    self.assertEqual(call('GET','/api/v1/accounts/me',cookie='')[0],403)
                    self.assertEqual(call('POST','/api/v1/auth/login',{},origin='http://evil.invalid')[0],403)
                    self.assertIsNone(httpd.account_service)
                    self.assertEqual(call('GET','/api/v1/accounts/me')[0],401)
                    direct=http.client.HTTPConnection('127.0.0.1',fixture_port,timeout=5)
                    try:
                        direct.request('GET','/api/v1/accounts/me');response=direct.getresponse();self.assertEqual(response.status,404);response.read()
                    finally:direct.close()
                    status,_,cookie=call('POST','/api/v1/auth/login',{'email':'admin@example.test','password':'local admin password'})
                    self.assertEqual(status,200);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
                    cookies+='; '+cookie.split(';',1)[0];status,me,_=call('GET','/api/v1/accounts/me');self.assertEqual(status,200)
                    from cf.hosted.ucreg import account_snapshot
                    with registry.transaction() as db:
                        self.assertEqual(account_snapshot(db,me['id'])['cinterforge_id'],me['cinterforge_id'])
                        for subject, name in [('76561198000000000',''), ('76561198000000001','Provider Persona'), ('76561198000000002','')]:
                            db.execute('INSERT INTO linked_identities(provider,subject,account_id,profile_name) VALUES (?,?,?,?)', ('steam',subject,me['cinterforge_id'],name))
                    # The native gateway must not import any Server packages.
                    import builtins
                    real_import = builtins.__import__
                    def without_steam(name, *args, **kwargs):
                        if name == 'cf.io.CinterSteam':
                            raise AssertionError('Native host must not import Server Steam code')
                        return real_import(name, *args, **kwargs)
                    with patch('builtins.__import__', side_effect=without_steam):
                        status, display, _ = call('GET','/api/v1/accounts/me')
                        self.assertEqual(status,200)
                        profiles = {p['reference']:p for p in display['connected_identities']}
                        self.assertEqual(profiles['76561198000000000']['name'],'Local Persona')
                        self.assertEqual(profiles['76561198000000000']['name_source'],'local_steam_client')
                        self.assertEqual(profiles['76561198000000001']['name'],'Provider Persona')
                        self.assertEqual(profiles['76561198000000002']['name'],'')
                        self.assertEqual(profiles['76561198000000002']['name_status'],'not_configured')
                        self.assertNotIn('Unrelated Persona',json.dumps(display))
                        self.assertNotIn('private-login',json.dumps(display))
                        self.assertEqual(call('GET','/api/v1/accounts/me',cookie='cinter_native=fixture-native')[0],401)
                        cache.write_text(cache.read_text().replace('Local Persona','Updated Persona'))
                        self.assertEqual(call('GET','/api/v1/accounts/me')[1]['connected_identities'][0]['name'],'Updated Persona')
                    # An unauthenticated caller cannot invoke the private route.
                    direct = http.client.HTTPConnection('127.0.0.1',card_port,timeout=5)
                    try:
                        direct.request('POST','/api/v1/native/steam/profiles',json.dumps({'subjects':['76561198000000000']}),{'Content-Type':'application/json'})
                        response=direct.getresponse();self.assertEqual(response.status,401);response.read()
                    finally:direct.close()
                    with patch.object(card_service,'open_response',side_effect=OSError('fixture transport unavailable')):
                        status, fallback, _ = call('GET','/api/v1/accounts/me')
                        self.assertEqual(status,200)
                        self.assertEqual(fallback['cinterforge_id'],me['cinterforge_id'])
                        self.assertTrue(fallback['csrf_token'])
                    with registry.transaction() as db:
                        self.assertEqual(db.execute('SELECT profile_name FROM linked_identities WHERE subject=?',('76561198000000000',)).fetchone()[0],'')
                    # Real native account GET -> private Worker request ->
                    # persistent shared snapshot. Only the external CraftMaster
                    # process/console observation is substituted at this boundary.
                    game={'java':{'name':'','status':'API unavailable'},'bedrock':{'name':'Xbox Fixture','status':''}}
                    with registry.transaction() as db:
                        db.execute('UPDATE accounts SET minecraft_profile=? WHERE id=?',(json.dumps(game),me['cinterforge_id']))
                    httpd.craftmaster_admin_process=Mock();httpd.craftmaster_admin_process.poll.return_value=None
                    observed={'session':'a'*32,'sequence':1,'player':{'name':'JavaFixture','uuid':'01234567-89ab-4cde-8fab-0123456789ab'}}
                    route='/api/v1/accounts/minecraft/java/confirm'
                    with patch('runtime.CinterForgeCraftMasterMap.management_request',return_value=observed) as observation:
                        status,pending,_=call('GET','/api/v1/accounts/me');self.assertEqual(status,200)
                        offer=pending['java_connection_offer']
                        self.assertEqual(offer['name'],'JavaFixture')
                        self.assertEqual(pending['minecraft_profile'],game)
                        observation.assert_called_once_with('/api/craftmaster/manage/java-connection-observation',{},optional=True,timeout=2)
                        with registry.transaction() as db:
                            self.assertEqual(account_snapshot(db,me['id'])['minecraft_profile'],game)
                        self.assertEqual(call('GET','/api/v1/accounts/me')[1]['java_connection_offer'],offer)
                        self.assertEqual(call('POST','/api/v1/auth/native/java-observation',observed['player'],me['csrf_token'])[0],404)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True,'name':'Forged'},me['csrf_token'])[0],400)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True},'wrong')[0],403)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True},me['csrf_token'],cookie='cinter_native=fixture-native')[0],409)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':False},me['csrf_token'])[0],200)
                        self.assertNotIn('java_connection_offer',call('GET','/api/v1/accounts/me')[1])
                        self.assertEqual(call('GET','/api/v1/accounts/me')[1]['minecraft_profile'],game)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True},me['csrf_token'])[0],409)
                        # The next actual join can be approved, exactly once.
                        observed['sequence']=2
                        offer=call('GET','/api/v1/accounts/me')[1]['java_connection_offer']
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True},me['csrf_token'])[0],200)
                        self.assertEqual(call('POST',route,{'offer':offer['id'],'accept':True},me['csrf_token'])[0],409)
                        profile=call('GET','/api/v1/accounts/me')[1]
                        self.assertNotIn('java_connection_offer',profile)
                        self.assertEqual(profile['minecraft_profile']['java']['name'],'JavaFixture')
                        self.assertEqual(profile['minecraft_profile']['java']['source'],'local_server')
                        self.assertTrue(profile['minecraft_profile']['java']['confirmed'])
                        self.assertEqual(profile['minecraft_profile']['bedrock'],game['bedrock'])
                        self.assertEqual(profile['cinterforge_id'],me['cinterforge_id'])
                        self.assertEqual(profile['entitlements'],[])
                        with registry.transaction() as db:
                            self.assertEqual(account_snapshot(db,me['id'])['minecraft_profile'],profile['minecraft_profile'])
                            self.assertEqual(db.execute('SELECT count(*) FROM linked_identities').fetchone()[0],3)
                        observed['sequence']=3
                        self.assertNotIn('java_connection_offer',call('GET','/api/v1/accounts/me')[1])
                        observed['sequence']=4
                        observed['player']={'name':'OtherPlayer','uuid':'01234567-89ab-4cde-8fab-0123456789ac'}
                        other=call('GET','/api/v1/accounts/me')[1]
                        self.assertEqual(other['java_connection_offer']['replaces'],'JavaFixture')
                        self.assertEqual(other['minecraft_profile'],profile['minecraft_profile'])
                        # A changed/ambiguous receipt invalidates the outstanding approval.
                        observed['sequence']=5;observed['player']=None
                        self.assertEqual(call('POST',route,{'offer':other['java_connection_offer']['id'],'accept':True},me['csrf_token'])[0],409)
                        self.assertEqual(call('GET','/api/v1/accounts/me')[1]['minecraft_profile'],profile['minecraft_profile'])
                        self.assertEqual(call('POST','/api/v1/accounts/identities/unlink',{'resource':'minecraft'},me['csrf_token'])[0],200)
                        self.assertNotIn('minecraft_profile',call('GET','/api/v1/accounts/me')[1])
                    httpd.craftmaster_admin_process=None
                    self.assertEqual(call('GET','/fixture/protected-code')[0],403)
                    payload={'action':'grant','sku':'code','id':me['id'],'reason':'native fixture'}
                    self.assertEqual(call('POST','/api/v1/admin/licenses',payload)[0],403)
                    self.assertEqual(call('POST','/api/v1/admin/licenses',payload,me['csrf_token'])[0],200)
                    self.assertEqual(call('GET','/api/v1/accounts/me')[1]['entitlements'],['code'])
                    with registry.transaction() as db: self.assertEqual(account_snapshot(db,me['id'])['entitlements'],['code'])
                    self.assertEqual(call('GET','/fixture/protected-code')[0],200)
                    payload['action']='revoke'
                    self.assertEqual(call('POST','/api/v1/admin/licenses',payload,me['csrf_token'])[0],200)
                    self.assertEqual(call('GET','/fixture/protected-code')[0],403)
                    self.assertEqual(call('POST','/api/v1/auth/logout',{},me['csrf_token'])[0],200)
                    self.assertEqual(call('GET','/api/v1/accounts/me')[0],401)
            finally:
                httpd.shutdown();thread.join();httpd.server_close()
                if httpd.account_service: httpd.account_service.stop()
                worker.shutdown();worker_thread.join();worker.server_close()

    def test_public_project_snapshot_read_only_and_preview(self):
        import io
        import sys
        from cf.build_cinterforge.interactiveFiction.publish_if_story_game import stage_public_project
        webapp=Path(__file__).resolve().parents[3]/'CinterForgeWebApp'
        sys.path.insert(0,str(webapp/'runtime'))
        try: import CinterRuntime as runtime
        finally: sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            # macOS tempfile may return /var/... (a symlink to /private/var).
            # Canonicalize the trusted fixture, not user-supplied production paths.
            root=Path(directory).resolve(strict=True);project=root/'STORY-Lets-All-Go-to-the-Lobby'
            files={'Source/Code/story.ni':b'The Lobby is a room.','Game/index.html':b'<html>Game</html>','Site/index.html':b'<html>Site</html>','Site/style.css':b'body{}'}
            for name,data in {**files,'Source/private.txt':b'PRIVATE'}.items():
                target=project/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            approval=root/'approval.json'
            value={'schema':'cinterforge.project.approved.v1','story_id':project.name,'redistribution_approved':True,'files':list(files)}
            approval.write_text(json.dumps(value))
            snapshot=root/'stage'/project.name
            alias_parent=root/'linked-project-parent'
            alias_parent.symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'Unsafe project root'):
                stage_public_project(alias_parent/project.name,approval,root/'invalid-link')
            self.assertFalse((root/'invalid-link').exists())
            manifest=stage_public_project(project,approval,snapshot)
            self.assertFalse((snapshot/'Source/private.txt').exists())
            self.assertEqual({v['path'] for v in manifest['files']},set(files))
            self.assertEqual(manifest['workspace']['sources'],['/Source/Code/story.ni'])
            value['files'].append('../secret');approval.write_text(json.dumps(value))
            with self.assertRaises(ValueError): stage_public_project(project,approval,root/'invalid')
            def call(op,**kwargs):
                status,_,data=runtime.dispatch('/code/command','POST',body=json.dumps({'operation':op,**kwargs}).encode())
                return status,json.loads(data)
            class Response(io.BytesIO): pass
            class Opener:
                def open(self,request,**kwargs):
                    url=request.full_url
                    if url.endswith('/manifest.json'): return Response((snapshot/'manifest.json').read_bytes())
                    name=url.split('/project/',1)[1];return Response((snapshot/name).read_bytes())
            with patch.object(runtime,'LOBBY_PROJECT_MANIFEST_URL','https://cdn.example/project/manifest.json'),patch.object(runtime,'build_opener',return_value=Opener()),patch.object(runtime,'_LOCAL_EXECUTION_MODE','website'),patch.object(runtime,'_PROJECT_MANIFEST_CACHE',{}),patch.object(runtime,'_PROJECT_PREVIEWS',{}):
                self.assertEqual(call('workspace-state')[1]['source'],'published')
                self.assertEqual({e['name'] for e in call('read-directory',path='/')[1]['entries']},{'Source','Game','Site'})
                self.assertEqual(call('read-file',path='/Source/private.txt')[0],404)
                self.assertEqual(call('write-file',path='/Source/Code/story.ni')[0],403)
                self.assertEqual(call('story-play-entry')[1]['path'],'/Game/index.html')
                status,preview=call('story-website-preview',group='home');self.assertEqual(status,200)
                def get(path,range_header=None):
                    response=[];environ={'REQUEST_METHOD':'GET','PATH_INFO':path,'HTTP_HOST':'localhost:20380','wsgi.url_scheme':'http'}
                    if range_header: environ['HTTP_RANGE']=range_header
                    denied=[]
                    b''.join(runtime.application(environ,lambda status,headers:denied.append(status)))
                    self.assertTrue(denied[0].startswith('403'))
                    with patch.object(runtime,'_LOCAL_ACCOUNT_POLICY',True),patch.object(runtime,'_LOCAL_ACCOUNT_OWNER','fixture-owner'):
                        environ['HTTP_X_CINTER_RUNTIME_OWNER']='fixture-owner'
                        content=b''.join(runtime.application(environ,lambda status,headers:response.append((status,dict(headers)))))
                    return response[0],content
                (status,headers),data=get(preview['url']);self.assertTrue(status.startswith('200'));self.assertEqual(data,files['Site/index.html'])
                self.assertIn('sandbox',headers['Content-Security-Policy']);self.assertNotIn('allow-same-origin',headers['Content-Security-Policy'])
                prefix=preview['url'].rsplit('/Site/',1)[0]
                self.assertTrue(get(prefix+'/Source/Code/story.ni')[0][0].startswith('404'))
                self.assertEqual(get(prefix+'/Site/style.css','bytes=0-3')[1],b'body')
                (snapshot/'Site/style.css').write_bytes(b'corrupted')
                self.assertEqual(call('read-file',path='/Site/style.css')[0],503)

    def test_live_assets_root_selection(self):
        import sys
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp/'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            # macOS tempfile may return /var/... (a symlink to /private/var).
            # Canonicalize the trusted fixture, not user-supplied production paths.
            root = Path(directory).resolve(strict=True)
            builds = root/'Builds'
            (builds/'Assets').mkdir(parents=True)
            native = root/'Native'
            native.mkdir()
            with patch.dict(os.environ, {'CINTERFORGE_DESKTOP_USER_DATA_ROOT':str(native), 'CINTERFORGE_ASSETS_ROOT':''}):
                self.assertEqual(live.live_asset_root(builds), builds/'Assets')
                (native/'Assets').mkdir()
                self.assertEqual(live.live_asset_root(builds), native/'Assets')
                with patch.dict(os.environ, {'CINTERFORGE_ASSETS_ROOT':str(root/'Selected')}):
                    self.assertEqual(live.live_asset_root(builds),root/'Selected')
                    self.assertFalse((root/'Selected').exists())

    async def test_publisher_reuses_verified_owner(self):
        import sys
        from aiohttp import web
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0,str(webapp/'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        identity = ['<html data-hosted data-management>Admin</html>']
        async def admin(request): return web.Response(text=identity[0],content_type='text/html')
        upstream=web.Application();upstream.router.add_get('/admin/',admin)
        with tempfile.TemporaryDirectory() as directory:
            registry=Registry.initialize(Path(directory)/'db.sqlite3','admin@example.test','local admin password')
            service=live.LiveAPI(registry)
            async with TestServer(upstream) as owner, TestClient(TestServer(service.app())) as client:
                with patch.object(live,'CRAFTMASTER_PORT',owner.port):
                    route='/api/live/craftmaster/open'
                    origin=str(client.make_url('/')).rstrip('/')
                    response=await client.post(route,headers={'Origin':origin});self.assertEqual(response.status,200,await response.text())
                    self.assertEqual((await response.json())['url'],f'http://127.0.0.1:{owner.port}/admin/')
                    self.assertIsNone(service.craftmaster_process)
                    response=await client.post(route,headers={'Origin':'https://example.invalid'});self.assertEqual(response.status,403)
                    identity[0]='not CraftMaster'
                    response=await client.post(route,headers={'Origin':origin});self.assertEqual(response.status,503)

    async def test_live_public_image_proxy_rejects_other_origins_and_returns_image(self):
        import sys
        from aiohttp import web
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        valid = 'https://ucreg.io/reg/cards/WIZCSTSCRY2019TNTGN2%231en.jpg'
        self.assertEqual(live.public_image_url(valid), valid)
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry.initialize(Path(directory)/'test.sqlite3', 'admin@example.test', 'local admin password')
            payload = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63606060f80f0001040100a9f5f9f50000000049454e44ae426082')
            async def image(request):
                self.assertNotIn('Cookie', request.headers)
                self.assertNotIn('Authorization', request.headers)
                return web.Response(body=payload, content_type='image/png')
            async def nonimage(request):
                return web.Response(text='not an image', content_type='text/html')
            async def redirect(request):
                raise web.HTTPFound('/image')
            remote = web.Application()
            remote.router.add_get('/image', image);remote.router.add_get('/nonimage', nonimage);remote.router.add_get('/redirect', redirect)
            async with TestClient(TestServer(live.LiveAPI(registry).app())) as client, TestServer(remote) as upstream:
                for invalid in ('http://cards.scryfall.io/card.jpg','https://localhost/card.jpg','https://cards.scryfall.io@localhost/card.jpg','https://ucreg.io/api/v1/accounts/me','https://ucreg.io/reg/cards/..%2fapi.jpg','https://cards.scryfall.io:444/card.jpg'):
                    result=await client.get('/api/universe/public-image',params={'url':invalid});self.assertEqual(result.status,400,invalid)
                for endpoint, expected in (('/image',200),('/nonimage',502),('/redirect',502)):
                    with patch.object(live,'public_image_url',return_value=str(upstream.make_url(endpoint))):
                        result=await client.get('/api/universe/public-image',params={'url':valid},headers={'Authorization':'Bearer test','Cookie':'session=test'})
                        self.assertEqual(result.status,expected,await result.text() if result.status!=200 else '')
                        if expected==200:
                            self.assertEqual(await result.read(),payload);self.assertEqual(result.content_type,'image/png')

    def test_live_staging_missing_dialogue_does_not_block_games_or_terrain(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import sys
        from types import SimpleNamespace
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        def games(builds, destination):
            destination.mkdir(parents=True)
            (destination / 'games.json').write_text('{}')
        def terrain(repo, destination, hugo):
            (destination / 'terrain-atelier').mkdir(parents=True)
        old = SimpleNamespace(__file__='old/build_integrated_webapps.py', bundle_approved_if_games=games)
        modules = {'build_integrated_webapps': old,
                   'web_lifecycle.creative_tools': SimpleNamespace(build_terrain=terrain)}
        with tempfile.TemporaryDirectory() as directory:
            args = SimpleNamespace(builds=Path(directory), hugo_command=['hugo'])
            log = StringIO()
            with patch.object(live.importlib, 'import_module', side_effect=modules.__getitem__), redirect_stdout(log):
                root = live.stage_live_browser_assets(args)
            self.assertTrue((root / 'codeoss/if/games.json').is_file())
            self.assertTrue((root / 'terrain-atelier').is_dir())
            self.assertFalse((root / 'cinter/dialogue').exists())
            self.assertIn('old/build_integrated_webapps.py lacks bundle_browser_dialogue', log.getvalue())
            self.assertIn('Terrain Atelier: ready', log.getvalue())

    async def test_occupied_api_port_does_not_touch_database_or_start_hugo(self):
        import socket
        import sys
        from types import SimpleNamespace
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        with socket.socket() as existing:
            existing.bind(('127.0.0.1', 0))
            existing.listen(1)
            port = existing.getsockname()[1]
            with patch.object(live, 'WEBAPP_PORT', port), \
                    patch.object(live, 'Registry') as registry, \
                    patch('asyncio.create_subprocess_exec') as launch:
                with self.assertRaisesRegex(RuntimeError, 'WebApp gateway cannot listen'):
                    await live.run_live(SimpleNamespace())
                registry.assert_not_called()
                launch.assert_not_called()
            # The conflicting listener remains owned by its original process.
            with socket.create_connection(('127.0.0.1', port), timeout=1):
                pass
        # Once released, the same port is usable again.
        with socket.socket() as retry:
            retry.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            retry.bind(('127.0.0.1', port))

    async def test_hugo_proxy_browser_session_and_live_reload(self):
        from aiohttp import web
        import sys
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            from live import LiveAPI, REVISION
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry.initialize(Path(directory)/'test.sqlite3', 'admin@example.test', 'local admin password')
            async def hugo(request):
                self.assertNotIn('Cookie', request.headers)
                if request.path == '/livereload':
                    self.assertEqual(request.headers.get('Origin'), 'http://' + request.host)
                    ws = web.WebSocketResponse(protocols=('livereload-test',))
                    await ws.prepare(request)
                    async for msg in ws:
                        await ws.send_str(msg.data)
                    return ws
                return web.Response(text='<html>Hugo live</html>', content_type='text/html')
            async def runtime(request):
                self.assertNotIn('Cookie', request.headers)
                return web.json_response({'ok': True, 'resource': request.query.get('resource')})
            upstream = web.Application()
            upstream.router.add_get('/{path:.*}', hugo)
            runtime_app = web.Application()
            runtime_app.router.add_get('/api', runtime)
            async with TestServer(upstream) as hugo_server, TestServer(runtime_app) as runtime_server:
                gateway = LiveAPI(registry, hugo_origin=str(hugo_server.make_url('/')).rstrip('/'),
                                  runtime_origin=str(runtime_server.make_url('/')).rstrip('/'))
                async with TestClient(TestServer(gateway.app()), cookie_jar=CookieJar(unsafe=True)) as client:
                    page = await client.get('/')
                    self.assertIn('Hugo live', await page.text())
                    self.assertEqual(page.headers['Cache-Control'], 'no-store')
                    self.assertEqual(page.headers['X-Cinter-WebApp-Revision'], REVISION)
                    old_origin = await client.get('/?test=1', headers={'Host':'localhost:20350'}, allow_redirects=False)
                    self.assertEqual(old_origin.status, 307)
                    self.assertEqual(old_origin.headers['Location'], 'http://localhost:20380/?test=1')
                    self.assertEqual((await client.get('/api/v1/accounts/me', headers={'Host':'localhost:20350'})).status, 401)
                    info = await (await client.get('/api/live/status')).json()
                    self.assertEqual(info['revision'], REVISION)
                    self.assertFalse(info['code'])
                    self.assertFalse(info['identifire_templates']['SOURCE-Timestamp'])
                    gateway.builds = Path(directory).resolve() / 'Builds'
                    template = gateway.builds / 'Templates/Output/SOURCE-Timestamp.jpg'
                    template.parent.mkdir(parents=True)
                    template.write_bytes(b'fixture owner Card')
                    response = await client.get('/api/live/identifire-template?name=SOURCE-Timestamp')
                    self.assertEqual(response.status, 200)
                    self.assertEqual(await response.read(), template.read_bytes())
                    self.assertEqual((await client.get('/api/live/identifire-template?name=UCREG-MAGIC')).status, 503)
                    self.assertEqual((await client.get('/api/live/identifire-template?name=private')).status, 404)
                    self.assertEqual((await client.get('/identifire/renderers/private.js')).status, 404)

                    self.assertEqual((await client.get('/api/v1/accounts/me')).status, 401)
                    logged = await client.post('/api/v1/auth/login', json={'email':'admin@example.test', 'password':'local admin password'})
                    csrf = (await logged.json())['csrf_token']
                    self.assertEqual(logged.status, 200)
                    me = await (await client.get('/api/v1/accounts/me')).json()
                    self.assertEqual(me['role'], 'admin')
                    self.assertEqual(len(me['cinterforge_id']), 6)
                    self.assertIn('Hugo live', await (await client.get('/')).text())
                    result = await (await client.get('/api?resource=initialize')).json()
                    self.assertEqual(result['resource'], 'initialize')
                    self.assertEqual((await client.get('/api/v1/unknown')).status, 404)
                    self.assertEqual((await client.post('/api/v1/auth/login', headers={'Origin':'http://evil.invalid'}, json={})).status, 403)
                    async with client.ws_connect('/livereload', protocols=('livereload-test',), headers={'Origin':str(client.make_url('/')).rstrip('/')}) as ws:
                        self.assertEqual(ws.protocol, 'livereload-test')
                        await ws.send_str('hello')
                        self.assertEqual((await ws.receive()).data, 'hello')
                    response = await client.post('/api/v1/admin/users', headers={'X-CSRF-Token':csrf}, json={
                        'action':'create','email':'member@example.test','password':'test member password','role':'member'})
                    self.assertEqual(response.status, 200, await response.text())
                    member_id = (await response.json())['id']
                    response = await client.post('/api/v1/admin/licenses', headers={'X-CSRF-Token':csrf}, json={
                        'action':'grant','id':member_id,'sku':'developer','reason':'Local beta'})
                    self.assertEqual(response.status,200,await response.text())
                    self.assertEqual((await response.json())['entitlements'],['code','publisher'])
                    response = await client.post('/api/v1/auth/logout', headers={'X-CSRF-Token':csrf}, json={})
                    self.assertEqual(response.status, 200)
                    self.assertEqual((await client.get('/api/v1/accounts/me')).status, 401)

    async def test_live_identifire_owner_renderers(self):
        import sys
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        if not (webapp.parent / 'CinterForgePlugins').is_dir():
            self.skipTest('CinterForgePlugins owner checkout not supplied; real renderer delivery untested')
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            from live import LiveAPI
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry.initialize(Path(directory)/'test.sqlite3', 'admin@example.test', 'local admin password')
            async with TestClient(TestServer(LiveAPI(registry).app())) as client:
                for name in ('SOURCE-Timestamp','UCREG-MAGIC','UCREG-POKEMON','UCREG-YUGIOH'):
                    response = await client.get('/identifire/renderers/'+name+'.js')
                    self.assertEqual(response.status, 200, await response.text())
                    self.assertIn('RegisterCinterForgePlugin', await response.text())
                self.assertEqual((await client.get('/identifire/renderers/private.js')).status, 404)

    async def test_live_browser_component_mounts(self):
        import sys
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            from live import LiveAPI
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = Registry.initialize(root/'test.sqlite3', 'admin@example.test', 'local admin password')
            staged = root/'Browser'
            files = {
                '/codeoss/out/vs/code/browser/workbench/workbench.html':root/'InteractiveFiction/CodeOSS/Web/out/vs/code/browser/workbench/workbench.html',
                '/blockbench/index.html':root/'InteractiveFiction/Blockbench/Web/index.html',
                '/terrain-atelier/index.html':staged/'terrain-atelier/index.html',
                '/codeoss/if/games.json':staged/'codeoss/if/games.json',
                '/cinter/dialogue/rivescript.min.js':staged/'cinter/dialogue/rivescript.min.js',
            }
            for path in files.values():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'component fixture')
            async with TestClient(TestServer(LiveAPI(registry, builds=root, browser_assets=staged).app())) as client:
                for url in files:
                    for prefix in ('', '/websites/dev'):
                        response = await client.get(prefix+url)
                        self.assertEqual(response.status,200,url)
                        self.assertEqual(await response.read(),b'component fixture')
                response = await client.get('/codeoss/if/games.json', headers={'Range':'bytes=0-8'})
                self.assertEqual(response.status,206)
                self.assertEqual(await response.read(),b'component')
                self.assertEqual((await client.get('/codeoss/.hidden')).status,404)
                self.assertEqual((await client.get('/blockbench/missing.js')).status,404)
                files['/codeoss/out/vs/code/browser/workbench/workbench.html'].unlink()
                missing = await client.get('/codeoss/out/vs/code/browser/workbench/workbench.html')
                self.assertEqual(missing.status,503)
                self.assertIn('Code-OSS owner build incomplete', (await missing.json())['error'])

    async def test_live_registry_archive_and_converter_owner(self):
        import asyncio
        import sys
        import zipfile
        from aiohttp import web
        webapp = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp'
        sys.path.insert(0, str(webapp / 'runtime'))
        try:
            import live
        finally:
            sys.path.pop(0)
        if not live.CONVERTER.is_dir():
            self.skipTest('CinterForgeConverter owner checkout not supplied; real Converter integration untested')
        self.assertTrue((live.CONVERTER/'ConverterLocalServer.py').is_file(), 'Missing Converter owner launcher')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = Registry.initialize(root/'test.sqlite3', 'admin@example.test', 'local admin password')
            archive = root/'Registry/Output/Upload/Cards.zip'
            archive.parent.mkdir(parents=True)
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('Cards/WIZCST/Cards.csv', 'test registry fixture')
            payload = archive.read_bytes()
            assets = root/'Native'/'Assets'
            folder = assets/'Animated/Mixamo/CINTERASST-fixture'
            folder.mkdir(parents=True)
            (assets/'fixture.png').write_bytes(b'0123456789')
            (folder/'fixture.glb').write_bytes(b'fixture glb')
            (folder/'manifest.json').write_text(json.dumps({'uci':'CINTERASST-fixture','versions':[{'file':'fixture.glb'}]}))
            grant = secrets.token_urlsafe(36)
            frontend = live.CONVERTER/'web'
            # Exercise the actual sibling owner's HTTP service, not a fake API.
            process = await asyncio.create_subprocess_exec(sys.executable, '-B', '-u',
                str(live.CONVERTER/'ConverterLocalServer.py'), '--frontend', str(frontend),
                '--builds', str(root), '--assets-root', str(assets), '--port', '0', '--owner-stdin',
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
            try:
                process.stdin.write((grant+'\n').encode())
                await process.stdin.drain()
                ready = json.loads(await asyncio.wait_for(process.stdout.readline(), 10))
                gateway = live.LiveAPI(registry, builds=root, converter_frontend=frontend,
                    converter_grant=grant, converter_origin=ready['converter_url'].rstrip('/'))
                async with TestClient(TestServer(gateway.app())) as client:
                    result = await client.get('/api/universe/public-registry')
                    self.assertEqual(result.status, 200)
                    self.assertEqual(await result.read(), payload)
                    for url in ('/creative-suite/media-encoder/MediaEncoder/index.html?embedded=1',
                                '/creative-suite/media-encoder/MediaEncoder/app.js',
                                '/websites/dev/creative-suite/media-encoder/DataSources/index.html',
                                '/Blockify/', '/formats.html'):
                        result = await client.get(url)
                        self.assertEqual(result.status, 200, url)
                        self.assertGreater(len(await result.read()), 100)
                    result = await client.get('/creative-suite/media-encoder/api/health')
                    self.assertEqual(result.status, 200, await result.text())
                    self.assertEqual((await result.json())['schema'], 'cinterforge.cfconverter.api.v1')
                    result = await client.post('/creative-suite/media-encoder/api/unknown',
                        headers={'Origin': str(client.make_url('/')).rstrip('/')}, json={})
                    self.assertEqual(result.status, 404, await result.text())
                    result = await client.post('/creative-suite/media-encoder/api/unknown', json={})
                    self.assertEqual(result.status, 403)
                    result = await client.get('/creative-suite/media-encoder/api/health', headers={'Sec-Fetch-Site':'cross-site'})
                    self.assertEqual(result.status, 403)
                    result = await client.get('/assets-library/SVG/Assets/VoxelGallery.html')
                    self.assertEqual(result.status, 200, await result.text())
                    gallery = await result.text()
                    self.assertIn('CinterForge Asset Gallery · 1 assets', gallery)
                    self.assertIn('Animated/Mixamo/CINTERASST-fixture/fixture.glb', gallery)
                    result = await client.get('/assets-library/SVG/Assets/fixture.png', headers={'Range':'bytes=2-5'})
                    self.assertEqual(result.status,206)
                    self.assertEqual(await result.read(),b'2345')
                    result = await client.get('/creative-suite/media-encoder/.DS_Store')
                    self.assertEqual(result.status,404)
                    result = await client.get('/creative-suite/media-encoder/ConverterAPI.py')
                    self.assertEqual(result.status,404)
                    archive.unlink()
                    async def published(request):
                        self.assertNotIn('Cookie', request.headers)
                        self.assertNotIn('Authorization', request.headers)
                        return web.Response(body=payload, content_type='application/zip')
                    upstream = web.Application()
                    upstream.router.add_get('/Cards.zip', published)
                    async with TestServer(upstream) as remote:
                        with patch.object(live, 'PUBLIC_REGISTRY_URL', str(remote.make_url('/Cards.zip'))):
                            result = await client.get('/api/universe/public-registry')
                            self.assertEqual(result.status,200)
                            self.assertEqual(await result.read(),payload)
            finally:
                process.stdin.close()
                try:
                    await asyncio.wait_for(process.wait(), 5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
