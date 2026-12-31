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
        self.assertEqual(sorted(p['unit_amount'] for p in self.prices.values()), [2000]*6+[3500]*3+[6000])
        self.assertEqual(len(self.writes),20)
        self.assertEqual(self.provision(),catalog)
        self.assertEqual(len(self.writes),20)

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


if __name__ == '__main__':
    unittest.main()
