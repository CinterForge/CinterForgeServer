"""Isolated account/commerce integration tests. No provider calls or charges."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest

from aiohttp.test_utils import TestClient, TestServer

from cf.hosted.accounts import AccountError, Accounts
from cf.hosted.commerce import Commerce, verify_event
from cf.hosted.http import make_app


class SimulatedStripeTransport:
    """Explicit test double at the provider HTTP boundary, not a live adapter."""

    def __init__(self):
        self.sessions = {}
        self.intents = {}
        self.last_request = None

    def request(self, method, path, **kwargs):
        self.last_request = (method, path, kwargs)
        if method == 'POST' and path == 'checkout/sessions':
            data = kwargs['data']
            sequence = len(self.sessions) + 1
            session_id = f'cs_test_{sequence}'
            intent_id = f'pi_test_{sequence}'
            metadata = {'cinterforge_order': data['metadata[cinterforge_order]']}
            self.intents[intent_id] = {'id': intent_id, 'metadata': metadata, 'livemode': False,
                                       'status': 'succeeded', 'latest_charge': {'paid': True, 'captured': True,
                                       'amount_refunded': 0, 'disputed': False}}
            self.sessions[session_id] = {
                'id': session_id, 'url': f'https://checkout.stripe.com/c/pay/{session_id}',
                'livemode': False, 'mode': 'payment', 'payment_status': 'unpaid',
                'client_reference_id': data['client_reference_id'], 'metadata': metadata,
                'line_items': {'has_more': False, 'data': [{'price': {'id': data['line_items[0][price]']}, 'quantity': 1}]},
                'payment_intent': self.intents[intent_id],
            }
            return self.sessions[session_id]
        if method == 'GET' and path.startswith('checkout/sessions/'):
            return self.sessions[path.rsplit('/', 1)[1]]
        if method == 'GET' and path.startswith('payment_intents/'):
            return self.intents[path.rsplit('/', 1)[1]]
        raise AssertionError((method, path, kwargs))


def signed(event, secret='test_webhook_secret', timestamp=None):
    raw = json.dumps(event, separators=(',', ':')).encode()
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), str(timestamp).encode() + b'.' + raw, hashlib.sha256).hexdigest()
    return raw, f't={timestamp},v1={digest}'


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'accounts.sqlite3'
        self.accounts = Accounts.initialize(self.path, ['WIZCST', 'POKEMN', 'KONAMI', 'LEGACY'], 10)
        self.token = secrets.token_hex(32)
        self.account = self.accounts.enroll(self.token)['cinterforge_id']
        self.stripe = SimulatedStripeTransport()
        self.commerce = Commerce(self.accounts, self.stripe, {
            'code-extra': {'price_id': 'price_code', 'kind': 'publisher_code'},
            'code-editor': {'price_id': 'price_editor', 'kind': 'license'},
        }, 'test_webhook_secret', 'https://ucreg.io/account/', False)

    def register(self):
        # Simulates the output of a verified provider adapter. No public route
        # invokes this with client-supplied identity claims.
        self.accounts.bind_verified_identity(self.account, 'steam', 'test-verified-subject')

    def event(self, event_id, event_type, obj):
        return self.commerce.receive(*signed({'id': event_id, 'type': event_type, 'livemode': False,
                                             'data': {'object': obj}}))

    def session(self, sku):
        order = self.commerce.checkout(self.account, sku)
        with self.accounts.transaction() as db:
            sid = db.execute('SELECT session_id FROM orders WHERE id=?', (order['order_id'],)).fetchone()[0]
        return order, self.stripe.sessions[sid]

    def paid(self, session, event_id='evt_paid'):
        session['payment_status'] = 'paid'
        return self.event(event_id, 'checkout.session.completed', {'id': session['id']})

    def test_enrollment_persistent_and_private(self):
        same = Accounts(self.path).enroll(self.token)
        self.assertEqual(same['cinterforge_id'], self.account)
        self.assertEqual(self.accounts.authenticate(self.token), self.account)
        self.assertRegex(self.account, r'^[A-Z][A-Z0-9]{5}$')
        self.assertEqual(same['active_publisher_code'], self.account)
        self.assertNotIn(self.token, self.path.read_bytes().decode('latin1'))
        self.assertFalse(same['registered'])
        with self.assertRaises(AccountError):
            self.accounts.authenticate(self.account)

    def test_parallel_enrollment_same_credential(self):
        token = secrets.token_hex(32)
        with ThreadPoolExecutor(max_workers=5) as pool:
            accounts = list(pool.map(lambda _: self.accounts.enroll(token)['cinterforge_id'], range(10)))
        self.assertEqual(len(set(accounts)), 1)

    def test_requires_inventory_and_never_reinitializes(self):
        with self.assertRaises(FileExistsError):
            Accounts.initialize(self.path, ['WIZCST', 'POKEMN', 'KONAMI'], 10)
        with self.assertRaises(ValueError):
            Accounts.initialize(Path(self.temp.name) / 'missing.sqlite3', [], 10)
        self.register()
        for code in ['WIZCST', 'POKEMN', 'KONAMI', 'LEGACY', '0AB123']:
            with self.assertRaises(AccountError):
                self.accounts.register_code(self.account, code)
        self.assertTrue(self.accounts.snapshot(self.account)['free_code_available'])

    def test_verified_identity_cannot_attach_to_two_accounts(self):
        self.register()
        other = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        with self.assertRaises(AccountError):
            self.accounts.bind_verified_identity(other, 'steam', 'test-verified-subject')
        for provider in ['microsoft', 'discord', 'apple', 'google']:
            self.accounts.bind_verified_identity(self.account, provider, 'test-' + provider)
        self.assertEqual(len(self.accounts.snapshot(self.account)['connected_providers']), 5)

    def test_returning_identity_on_another_device_preserves_account(self):
        self.register()
        self.accounts.register_code(self.account, 'PETE01')
        self.accounts.edit_profile(self.account, 'Pete Example', 'Profile')
        phone_token = secrets.token_hex(32)
        expected = self.accounts.snapshot(self.account)
        result = self.accounts.sign_in_verified_identity(
            'steam', 'test-verified-subject', phone_token)
        self.assertEqual(result, expected)
        restarted = Accounts(self.path)
        self.assertEqual(restarted.authenticate(phone_token), self.account)
        self.assertEqual(restarted.authenticate(self.token), self.account)
        self.assertEqual(restarted.enroll(phone_token), expected)
        self.assertEqual(restarted.sign_in_verified_identity(
            'steam', 'test-verified-subject', phone_token), expected)
        with restarted.transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM accounts').fetchone()[0], 1)

    def test_returning_identity_does_not_transfer_anonymous_account(self):
        self.register()
        other_token = secrets.token_hex(32)
        other = self.accounts.enroll(other_token)
        with self.assertRaises(AccountError) as error:
            self.accounts.sign_in_verified_identity('steam', 'test-verified-subject', other_token)
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.accounts.authenticate(other_token), other['cinterforge_id'])
        self.assertEqual(self.accounts.snapshot(other['cinterforge_id']), other)

    def test_returning_identity_rejects_unknown_and_revoked_credentials(self):
        self.register()
        fresh = secrets.token_hex(32)
        for provider, subject, status in [('discord', 'test-verified-subject', 404),
                                           ('steam', 'unknown', 404),
                                           ('invalid', 'unknown', 400),
                                           ([], 'unknown', 400)]:
            with self.assertRaises(AccountError) as error:
                self.accounts.sign_in_verified_identity(provider, subject, fresh)
            self.assertEqual(error.exception.status, status)
        with self.assertRaises(AccountError):
            self.accounts.authenticate(fresh)
        self.accounts.sign_in_verified_identity('steam', 'test-verified-subject', fresh)
        with self.accounts.transaction() as db:
            db.execute('UPDATE credentials SET revoked=1 WHERE digest=?',
                       (hashlib.sha256(fresh.encode('ascii')).hexdigest(),))
        with self.assertRaises(AccountError) as error:
            self.accounts.sign_in_verified_identity('steam', 'test-verified-subject', fresh)
        self.assertEqual(error.exception.status, 401)
        with self.assertRaises(AccountError):
            self.accounts.authenticate(fresh)

    def test_free_code_then_paid_credit_and_switch(self):
        self.register()
        result = self.accounts.register_code(self.account, 'PETE01')
        self.assertEqual(result['active_publisher_code'], 'PETE01')
        self.assertEqual(result['cinterforge_id'], self.account)
        with self.assertRaises(AccountError) as error:
            self.accounts.register_code(self.account, 'PETE02')
        self.assertEqual(error.exception.status, 402)
        _, session = self.session('code-extra')
        self.paid(session)
        self.accounts.register_code(self.account, 'PETE02')
        with self.assertRaises(AccountError):
            self.accounts.register_code(self.account, 'PETE03')
        self.assertEqual(self.accounts.select_code(self.account, 'PETE01')['active_publisher_code'], 'PETE01')
        self.assertEqual(self.accounts.snapshot(self.account)['publisher_code_credits'], 0)
        self.assertEqual(self.accounts.public_publisher('PETE02')['code'], 'PETE02')

    def test_profile_free_and_historical_names_reserved(self):
        self.register()
        self.accounts.edit_profile(self.account, 'Example Name', 'one')
        self.accounts.edit_profile(self.account, 'Another Name', 'two')
        self.assertTrue(self.accounts.snapshot(self.account)['free_code_available'])
        other = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        self.accounts.bind_verified_identity(other, 'google', 'second-user')
        with self.assertRaises(AccountError):
            self.accounts.edit_profile(other, 'example name', 'x')
        with self.accounts.transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM name_history WHERE code=?', (self.account,)).fetchone()[0], 3)

    def test_registration_and_checkout_require_verified_account(self):
        with self.assertRaises(AccountError):
            self.accounts.register_code(self.account, 'CUSTOM')
        with self.assertRaises(AccountError):
            self.commerce.checkout(self.account, 'code-editor')

    def test_checkout_not_entitled_until_paid_and_duplicate_safe(self):
        self.register()
        order, session = self.session('code-editor')
        self.assertEqual(self.accounts.order(self.account, order['order_id'])['status'], 'pending')
        self.event('evt_unpaid', 'checkout.session.completed', {'id': session['id']})
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'], [])
        self.paid(session)
        self.paid(session)
        self.paid(session, 'evt_another')
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'], ['code'])
        with self.assertRaises(AccountError):
            self.commerce.checkout(self.account, 'code-editor')

    def test_webhook_signature_expiry_and_order_validation(self):
        self.register()
        _, session = self.session('code-editor')
        raw, signature = signed({'id': 'evt_bad'}, timestamp=int(time.time()) - 600)
        with self.assertRaises(AccountError):
            verify_event(raw, signature, 'test_webhook_secret')
        raw, signature = signed({'id': 'evt_bad'})
        with self.assertRaises(AccountError):
            verify_event(raw + b' ', signature, 'test_webhook_secret')
        session['line_items']['data'][0]['price']['id'] = 'price_other'
        with self.assertRaises(RuntimeError):
            self.paid(session)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'], [])

    def test_reject_live_mode_and_wrong_account_metadata(self):
        with self.assertRaises(ValueError):
            Commerce(self.accounts, self.stripe, {}, 'secret', 'https://ucreg.io/account/', True)
        self.register()
        order, session = self.session('code-editor')
        other = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        session['client_reference_id'] = other
        with self.assertRaises(RuntimeError):
            self.paid(session, 'evt_retry')
        self.assertEqual(self.accounts.order(self.account, order['order_id'])['status'], 'pending')
        with self.accounts.transaction() as db:
            self.assertIsNone(db.execute('SELECT id FROM stripe_events WHERE id=?', ('evt_retry',)).fetchone())
        session['client_reference_id'] = self.account
        self.paid(session, 'evt_retry')
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'], ['code'])
        self.assertEqual(self.accounts.snapshot(other)['entitlements'], [])

    def test_refund_revokes_even_after_duplicate_paid_event(self):
        self.register()
        _, session = self.session('code-editor')
        self.paid(session)
        self.event('evt_refund', 'charge.refunded', {'payment_intent': session['payment_intent']['id']})
        self.paid(session, 'evt_delayed')
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'], [])

    def test_paid_code_refund_preserves_namespace_and_disables_selection(self):
        self.register()
        self.accounts.register_code(self.account, 'PETE01')
        _, session = self.session('code-extra')
        self.paid(session)
        self.accounts.register_code(self.account, 'PETE02')
        self.event('evt_refund', 'charge.refunded', {'payment_intent': session['payment_intent']['id']})
        result = self.accounts.snapshot(self.account)
        self.assertEqual(result['cinterforge_id'], self.account)
        self.assertFalse(next(code for code in result['publisher_codes'] if code['code'] == 'PETE02')['available'])
        with self.assertRaises(AccountError):
            self.accounts.select_code(self.account, 'PETE02')
        self.assertEqual(self.accounts.public_publisher('PETE02')['code'], 'PETE02')
        self.accounts.select_code(self.account, 'PETE01')

    def test_pending_checkout_prevents_duplicate_and_expired_allows_new(self):
        self.register()
        _, session = self.session('code-editor')
        with self.assertRaises(AccountError):
            self.commerce.checkout(self.account, 'code-editor')
        self.event('evt_expired', 'checkout.session.expired', {'id': session['id']})
        self.session('code-editor')

    def test_cross_account_order_and_code_access(self):
        self.register()
        order, _ = self.session('code-editor')
        other = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        with self.assertRaises(AccountError):
            self.accounts.order(other, order['order_id'])
        with self.assertRaises(AccountError):
            self.accounts.select_code(other, self.account)

    def test_free_code_is_consumed_atomically(self):
        self.register()

        def reserve(code):
            try:
                self.accounts.register_code(self.account, code)
                return 200
            except AccountError as error:
                return error.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, ['BRAND1', 'BRAND2']))
        self.assertEqual(sorted(results), [200, 402])
        self.assertEqual(len(self.accounts.snapshot(self.account)['publisher_codes']), 2)

    def test_capacity_counts_default_free_and_pending_credit(self):
        path = Path(self.temp.name) / 'cap.sqlite3'
        self.accounts = Accounts.initialize(path, ['WIZCST', 'POKEMN', 'KONAMI'], 3)
        self.account = self.accounts.enroll(self.token)['cinterforge_id']
        self.commerce.accounts = self.accounts
        self.register()
        self.accounts.register_code(self.account, 'PETE01')
        _, session = self.session('code-extra')
        self.paid(session)
        with self.assertRaises(AccountError):
            self.commerce.checkout(self.account, 'code-extra')
        self.accounts.register_code(self.account, 'PETE02')
        with self.assertRaises(AccountError):
            self.accounts.register_code(self.account, 'PETE03')

    def test_http_authentication_and_nonexistent_identity_claim_route(self):
        async def exercise():
            async with TestClient(TestServer(make_app(self.accounts, self.commerce))) as client:
                response = await client.get('/api/v1/accounts/me')
                self.assertEqual(response.status, 401)
                auth = {'Authorization': 'Bearer ' + self.token}
                response = await client.post('/api/v1/accounts/enroll', headers=auth)
                self.assertEqual((await response.json())['cinterforge_id'], self.account)
                response = await client.get('/api/v1/accounts/me', headers=auth)
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                response = await client.post('/api/v1/accounts/link', headers=auth,
                                             json={'provider': 'steam', 'subject': 'unverified'})
                self.assertEqual(response.status, 404)
                response = await client.post('/api/v1/commerce/checkout', headers=auth, json={'sku': 'code-editor'})
                self.assertEqual(response.status, 403)
                self.register()
                response = await client.patch('/api/v1/accounts/profile', headers=auth,
                                              json={'display_name': 'Example', 'description': 'profile'})
                self.assertEqual(response.status, 200)
                response = await client.post('/api/v1/accounts/publisher-codes', headers=auth, json={'code': 'PETE01'})
                self.assertEqual(response.status, 200)
                response = await client.get('/api/v1/publishers/PETE01')
                self.assertEqual(set((await response.json()).keys()), {'code', 'display_name', 'description'})
                response = await client.post('/api/v1/commerce/checkout', headers=auth,
                                             json={'sku': 'code-editor', 'price_id': 'price_forged'})
                self.assertEqual(response.status, 200)
                self.assertEqual(self.stripe.last_request[2]['data']['line_items[0][price]'], 'price_editor')
                response = await client.post('/api/v1/commerce/stripe-webhook', data=b'{}')
                self.assertEqual(response.status, 400)
        asyncio.run(exercise())


class StripeCatalogTests(unittest.TestCase):
    def setUp(self):
        from cf.hosted import stripe_catalog
        self.module = stripe_catalog
        self.products = {}
        self.prices = {}
        self.writes = []
        self.calls = 0

    def http(self, url, *, method, headers, data):
        from urllib.parse import urlsplit, parse_qs
        self.calls += 1
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.netloc), ('https', 'api.stripe.com'))
        self.assertEqual(headers['Authorization'], 'Bearer sk_test_fixture')
        path = parts.path
        if method == 'GET':
            if path.startswith('/v1/products/'):
                row = self.products.get(path.rsplit('/', 1)[1])
                return (200, {}, json.dumps(row).encode()) if row else (404, {}, b'{"error":{"code":"resource_missing"}}')
            self.assertEqual(path, '/v1/prices')
            query = parse_qs(parts.query)
            rows = [row for row in self.prices.values() if row['lookup_key'] == query['lookup_keys[]'][0]
                    and row['active'] == (query['active'][0] == 'true')]
            return 200, {}, json.dumps({'object':'list','has_more':False,'data':rows}).encode()
        self.assertEqual(method, 'POST')
        self.assertTrue(headers['Idempotency-Key'].startswith('cinterforge-catalog-'))
        self.writes.append(path)
        fields = {key: val[0] for key,val in parse_qs(data.decode()).items()}
        if path == '/v1/products':
            row = {'object':'product','id':fields['id'],'name':fields['name'],'active':True,'livemode':False,
                   'metadata':{'cinterforge_sku':fields['metadata[cinterforge_sku]']}}
            self.products[row['id']] = row
        else:
            self.assertEqual(path, '/v1/prices')
            row = {'object':'price','id':'price_fixture_' + str(len(self.prices)), 'active':True,'livemode':False,
                   'type':'one_time','billing_scheme':'per_unit','currency':fields['currency'],
                   'unit_amount':int(fields['unit_amount']),'product':fields['product'],'lookup_key':fields['lookup_key']}
            self.prices[row['id']] = row
        return 200, {}, json.dumps(row).encode()

    def provision(self):
        return self.module.provision_sandbox({self.module.KEY:'sk_test_fixture'}, http=self.http)

    def test_authored_catalog_idempotent(self):
        catalog = self.provision()
        self.assertEqual(set(catalog), {'code','publisher','voxel','media','vault','identifire','developer','designer','collectors','studio'})
        self.assertEqual(sorted(p['unit_amount'] for p in self.prices.values()), sorted(amount for _,amount in self.module.store_products().values()))
        self.assertEqual(len(self.writes),20)
        self.assertEqual(self.provision(),catalog)
        self.assertEqual(len(self.writes),20)

    def test_catalog_private_source_and_apple_only(self):
        from cf.hosted.store_catalog import catalog_path, load_catalog, hugo_environment
        import base64
        self.assertEqual(catalog_path(), Path.home()/'cfdev/store.json')
        with self.assertRaisesRegex(RuntimeError,'Store catalog unavailable'):
            load_catalog(catalog_path().with_name('missing-test-catalog.json'))
        public = json.loads(base64.b64decode(hugo_environment({})['HUGO_PARAMS_STORECATALOG']))
        self.assertIn('companion',public['products'])
        self.assertNotIn('companion',self.module.store_products())
        self.assertNotIn('terminal',self.module.store_products())
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory)/'store.json'
            public['products']['code']['price'] += 7
            candidate.write_text(json.dumps(public))
            self.assertEqual(self.module.store_products(candidate)['code'][1],public['products']['code']['price']*100)
            public['products']['companion']['app_store_url'] = 'https://example.com/app/id123'
            candidate.write_text(json.dumps(public))
            with self.assertRaisesRegex(RuntimeError,'Apple product listing'):
                load_catalog(candidate)
            public['products']['companion']['app_store_url'] = 'https://apps.apple.com/us/app/example/id123'
            candidate.write_text(json.dumps(public))
            self.assertEqual(load_catalog(candidate)['products']['companion']['app_store_url'],public['products']['companion']['app_store_url'])

    def test_no_live_or_unconfigured_calls(self):
        self.assertIsNone(self.module.provision_sandbox({},http=self.http))
        self.assertIsNone(self.module.provision_sandbox({self.module.KEY:'sk_test_fixture'},production=True,http=self.http))
        with self.assertRaisesRegex(RuntimeError,'never a live key'):
            self.module.provision_sandbox({self.module.KEY:'sk_live_fixture'},http=self.http)
        self.assertEqual(self.calls,0)

    def test_conflict_before_any_write(self):
        self.provision()
        self.writes.clear()
        self.products.pop('prod_cinterforge_code')
        for key,row in list(self.prices.items()):
            if row['product']=='prod_cinterforge_code':
                self.prices.pop(key)
            elif row['product']=='prod_cinterforge_studio':
                row['unit_amount']=1
        with self.assertRaisesRegex(RuntimeError,'Conflicting Stripe sandbox price: studio'):
            self.provision()
        self.assertEqual(self.writes,[])

    def test_resume_after_interrupted_product_creation(self):
        self.provision()
        for key,row in list(self.prices.items()):
            if row['product']=='prod_cinterforge_studio':
                self.prices.pop(key)
        self.writes.clear()
        self.provision()
        self.assertEqual(self.writes,['/v1/prices'])



class SimulatedSandboxHTTP:
    """Provider HTTP test double; exercises the production async transport adapter."""
    def __init__(self):
        self.sessions = {}
        self.intents = {}
        self.keys = {}
        self.requests = {}
        self.rejections = {}
        self.calls = []
        self.lose_response = False
        self.after_create = None
        self.on_intent_read = None

    async def __call__(self, method, url, *, data=None, headers=None):
        import copy
        from urllib.parse import urlsplit, parse_qs
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc) == ('https','api.stripe.com')
        assert headers['Authorization'] == 'Bearer sk_test_fixture'
        path = parts.path.removeprefix('/v1/')
        self.calls.append((method,path,data,headers.get('Idempotency-Key')))
        if method == 'POST' and path == 'checkout/sessions':
            key = headers['Idempotency-Key']
            # Endive rejects the removed parameter, and Stripe replays the
            # stored response only for identical parameters and key.
            assert headers['Stripe-Version'] == '2026-12-16.endive'
            if key in self.requests and self.requests[key] != data:
                return 400, b'{"error":{"type":"idempotency_error"}}'
            self.requests[key] = copy.deepcopy(data)
            if key in self.rejections:
                return self.rejections[key]
            if 'payment_method_types[0]' in data:
                self.rejections[key] = (400, b'{"error":{"type":"invalid_request_error","param":"payment_method_types","message":"Removed in Endive"}}')
                return self.rejections[key]
            assert data.get('allowed_payment_method_types[0]') == 'card'
            if key not in self.keys:
                sid = 'cs_test_' + str(len(self.sessions)+1)
                intent = 'pi_test_' + str(len(self.sessions)+1)
                self.keys[key] = sid
                metadata = {'cinterforge_order':data['metadata[cinterforge_order]']}
                price_id = data['line_items[0][price]']
                self.sessions[sid] = {'id':sid, 'mode':'payment','livemode':False,
                    'client_reference_id':data['client_reference_id'],'metadata':metadata,
                    'url':'https://checkout.stripe.com/c/pay/'+sid,'status':'open','payment_status':'unpaid',
                    'payment_intent':None,'currency':'usd','amount_total':3500,'amount_subtotal':3500,
                    'line_items':{'has_more':False,'data':[{'quantity':1,'price':{'id':price_id,'unit_amount':3500,'currency':'usd'}}]}}
                self.intents[intent] = {'id':intent,'livemode':False,'metadata':metadata,'status':'succeeded',
                    'amount_received':3500,'currency':'usd','latest_charge':{'paid':True,'captured':True,
                    'currency':'usd','amount_captured':3500,'amount_refunded':0,'disputed':False}}
                if self.after_create:
                    await self.after_create(copy.deepcopy(self.sessions[sid]))
            row = self.sessions[self.keys[key]]
            if self.lose_response:
                self.lose_response = False
                raise OSError('simulated loss after Stripe created session')
        elif method == 'GET' and path.startswith('checkout/sessions/'):
            row = self.sessions[path.rsplit('/',1)[1]]
        elif method == 'POST' and path.endswith('/expire'):
            row = self.sessions[path.split('/')[2]]
            if row['status'] != 'open':
                return 400,b'{"error":{}}'
            row.update(status='expired',url=None)
        elif method == 'GET' and path.startswith('payment_intents/'):
            row = copy.deepcopy(self.intents[path.rsplit('/',1)[1]])
            if self.on_intent_read and 'expand[]' in parse_qs(parts.query):
                await self.on_intent_read()
        else:
            raise AssertionError(path)
        return 200,json.dumps(row).encode()

    def paid(self, sid):
        row = self.sessions[sid]
        intent = next(i for i,p in self.intents.items() if p['metadata']==row['metadata'])
        row.update(status='complete',payment_status='paid',payment_intent=intent,url=None)
        return row

    def event(self, identifier, kind, obj, *, live=False):
        return signed({'id':identifier,'type':kind,'livemode':live,'data':{'object':obj}}, 'whsec_fixture')


def sandbox_settings():
    from cf.hosted.accounts import LICENSE_PRODUCTS
    return {'key':'sk_test_fixture','secret':'whsec_fixture','catalog':{
        sku:{'kind':'license','price_id':'price_'+sku} for sku in LICENSE_PRODUCTS}}


class HostedStripeSandboxTests(unittest.IsolatedAsyncioTestCase):
    """Async order/HTTP/SQL policy, not live Stripe or native acceptance."""
    async def asyncSetUp(self):
        from cf.hosted.commerce import hosted_commerce
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.accounts = Accounts.initialize(Path(self.temp.name)/'accounts.sqlite3', ['WIZCST','POKEMN','KONAMI'],10)
        self.account = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        self.other = self.accounts.enroll(secrets.token_hex(32))['cinterforge_id']
        self.in_sql = False
        def transaction(operation):
            self.assertFalse(self.in_sql)
            with self.accounts.transaction() as db:
                self.in_sql = True
                try: return operation(db)
                finally: self.in_sql = False
        self.transaction = transaction
        self.http = SimulatedSandboxHTTP()
        async def request(*args, **kwargs):
            self.assertFalse(self.in_sql, 'Stripe network call inside SQL transaction')
            return await self.http(*args, **kwargs)
        self.commerce = hosted_commerce(transaction,sandbox_settings(),request)

    async def checkout(self, sku='designer', account=None):
        # Session-to-account mapping is exercised separately at the hosted
        # ingress. Here use the identical transaction and async order policy.
        return await self.commerce._async(self.commerce._checkout(sku,lambda db: account or self.account,hosted=True))

    async def cancel(self, order, account=None):
        return await self.commerce._async(self.commerce._cancel(order,lambda db: account or self.account))

    async def event(self, identifier, kind, obj, **options):
        return await self.commerce.hosted_receive(*self.http.event(identifier,kind,obj,**options))

    async def test_price_and_resume_and_cancel(self):
        order = await self.checkout()
        self.assertEqual(await self.checkout(),order)
        self.assertEqual(len(self.http.sessions),1)
        first = self.http.calls[0]
        self.assertEqual(first[2]['line_items[0][price]'],'price_designer')
        self.assertEqual(first[2]['client_reference_id'],self.account)
        self.assertEqual(first[2]['allowed_payment_method_types[0]'],'card')
        self.assertNotIn('payment_method_types[0]', first[2])
        self.assertEqual(first[3], 'cinterforge-order-v2-' + order['order_id'])
        self.assertEqual(first[2]['success_url'],'https://staging.ucreg.io/?store=1')
        for sku in ('companion','terminal','price_forged','code'):
            with self.assertRaises(AccountError): await self.checkout(sku)
        with self.assertRaises(AccountError): await self.cancel(order['order_id'],self.other)
        self.assertEqual((await self.cancel(order['order_id']))['status'],'expired')
        self.assertEqual((await self.cancel(order['order_id']))['status'],'expired')
        await self.checkout('code')
        self.assertEqual(len(self.http.sessions),2)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],[])

    async def test_response_loss_reuses_idempotency_key(self):
        self.http.lose_response = True
        with self.assertRaises(AccountError): await self.checkout()
        order = await self.checkout()
        self.assertEqual(len(self.http.sessions),1)
        self.assertEqual(self.http.calls[0][3],self.http.calls[1][3])
        self.assertEqual(self.accounts.order(self.account,order['order_id'])['status'],'pending')

    async def test_recover_cached_endive_rejection(self):
        # Model the real pre-fix pending order and cached HTTP 400; the same
        # reservation must survive and the corrected request must not use the
        # rejected key. Lost responses on the new request remain idempotent.
        order_id = secrets.token_hex(16)
        with self.accounts.transaction() as db:
            db.execute("INSERT INTO orders(id,account_id,sku,price_id,kind,created) VALUES (?,?,?,?,?,?)",
                       (order_id,self.account,'designer','price_designer','license',int(time.time())))
        old_key = 'cinterforge-order-' + order_id
        data = {'mode':'payment','client_reference_id':self.account,
                'metadata[cinterforge_order]':order_id,
                'payment_intent_data[metadata][cinterforge_order]':order_id,
                'line_items[0][price]':'price_designer','line_items[0][quantity]':1,
                'success_url':self.commerce.return_url,'cancel_url':self.commerce.return_url,
                'payment_method_types[0]':'card'}
        with self.assertRaisesRegex(AccountError, 'invalid_request_error; parameter: payment_method_types'):
            await self.commerce.transport.request('POST','checkout/sessions',data=data,idempotency_key=old_key)
        self.assertEqual(len(self.http.sessions),0)
        corrected = dict(data)
        corrected.pop('payment_method_types[0]')
        corrected['allowed_payment_method_types[0]'] = 'card'
        with self.assertRaisesRegex(AccountError, 'idempotency_error'):
            await self.commerce.transport.request('POST','checkout/sessions',data=corrected,idempotency_key=old_key)
        self.http.lose_response = True
        with self.assertRaises(AccountError): await self.checkout()
        order = await self.checkout()
        self.assertEqual(order['order_id'],order_id)
        self.assertEqual(len(self.http.sessions),1)
        self.assertEqual(self.http.calls[-1][3], 'cinterforge-order-v2-' + order_id)
        self.assertEqual(self.http.calls[-2][3], self.http.calls[-1][3])
        self.assertEqual(await self.checkout(),order)
        self.assertEqual(len(self.http.sessions),1)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],[])
        session = self.http.paid(next(iter(self.http.sessions)))
        await self.event('evt_recovered','checkout.session.completed',session)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],['media','voxel'])

    async def test_stripe_error_diagnostics_do_not_echo_raw_payload(self):
        from cf.hosted.commerce import StripeTransport
        async def rejected(*args, **kwargs):
            return 400, b'{"error":{"type":"invalid_request_error","param":"secret_value","message":"sk_test_private_data"}}'
        transport = StripeTransport('sk_test_fixture', rejected)
        with self.assertRaises(AccountError) as error:
            await transport.request('POST','checkout/sessions',data={'mode':'payment'})
        self.assertIn('invalid_request_error',str(error.exception))
        self.assertNotIn('secret_value',str(error.exception))
        self.assertNotIn('sk_test_private_data',str(error.exception))

    async def test_verified_paid_event_and_refund(self):
        order = await self.checkout()
        sid = next(iter(self.http.sessions))
        raw,signature = self.http.event('evt_bad','checkout.session.completed',{'id':sid})
        with self.assertRaises(AccountError): await self.commerce.hosted_receive(raw+b' ',signature)
        with self.assertRaises(AccountError): await self.event('evt_live','checkout.session.completed',{'id':sid},live=True)
        await self.event('evt_unpaid','checkout.session.completed',{'id':sid})
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],[])
        session = self.http.paid(sid)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],[])
        await self.event('evt_paid','checkout.session.completed',session)
        await self.event('evt_paid','checkout.session.completed',session)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],['media','voxel'])
        self.assertEqual(self.accounts.snapshot(self.other)['entitlements'],[])
        with self.assertRaises(AccountError): await self.checkout('voxel')
        with self.assertRaises(AccountError): await self.cancel(order['order_id'])
        with self.accounts.transaction() as db:
            Accounts.change_manual_grant(db,self.account,self.other,'media','grant','fixture independent grant')
        await self.event('evt_refund','charge.refunded',{'payment_intent':session['payment_intent']})
        await self.event('evt_late_paid','checkout.session.completed',session)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],['media'])
        self.assertEqual(self.accounts.order(self.account,order['order_id'])['status'],'revoked')

    async def test_amount_mismatch_and_retry(self):
        order = await self.checkout()
        sid = next(iter(self.http.sessions))
        session = self.http.paid(sid)
        session['amount_total'] = 1
        with self.assertRaises(RuntimeError): await self.event('evt_retry','checkout.session.completed',session)
        self.assertEqual(self.accounts.order(self.account,order['order_id'])['status'],'pending')
        session['amount_total'] = 3500
        await self.event('evt_retry','checkout.session.completed',session)
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],['media','voxel'])

    async def test_webhook_before_session_binding_retries(self):
        async def before_bind(session):
            with self.assertRaises(AccountError) as error:
                await self.event('evt_early','checkout.session.completed',session)
            self.assertEqual(error.exception.status,503)
        self.http.after_create = before_bind
        order = await self.checkout()
        session = self.http.paid(next(iter(self.http.sessions)))
        await self.event('evt_early','checkout.session.completed',session)
        self.assertEqual(self.accounts.order(self.account,order['order_id'])['status'],'paid')

    async def test_refund_during_provider_read_wins(self):
        order = await self.checkout()
        session = self.http.paid(next(iter(self.http.sessions)))
        async def refund():
            await self.event('evt_refund_first','charge.refunded',{'payment_intent':session['payment_intent']})
        self.http.on_intent_read = refund
        await self.event('evt_paid_late','checkout.session.completed',session)
        self.assertEqual(self.accounts.order(self.account,order['order_id'])['status'],'revoked')
        self.assertEqual(self.accounts.snapshot(self.account)['entitlements'],[])

    async def test_no_live_or_apple_checkout_configuration(self):
        from cf.hosted.commerce import hosted_commerce
        self.assertIsNone(hosted_commerce(self.transaction,{},self.http))
        for field,value in [('key','sk_live_fixture'),('secret','invalid'),('catalog',{'companion':{'kind':'license','price_id':'price_app'}})]:
            with self.assertRaises((RuntimeError,ValueError)):
                hosted_commerce(self.transaction,dict(sandbox_settings(),**{field:value}),self.http)
        self.assertEqual(self.http.calls,[])

if __name__ == '__main__':
    unittest.main()
