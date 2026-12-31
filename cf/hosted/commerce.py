"""Test-mode Stripe commerce on the existing account ledger.

The same order policy runs under the isolated synchronous reference transport
and the hosted asynchronous Worker. Provider requests never hold SQL open.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlsplit, urlencode

from cf.hosted.accounts import AccountError, Accounts, LEGACY_LICENSE_SKUS, LICENSE_PRODUCTS

API_VERSION = "2026-12-16.endive"
CHECKOUT = "/api/v1/commerce/checkout"
WEBHOOK = "/api/v1/commerce/stripe-webhook"
CANCEL = "/api/v1/commerce/cancel"
WEBHOOK_KEY = "CINTER_STRIPE_SANDBOX_WEBHOOK_SECRET"
SANDBOX_KEY = "CINTER_STRIPE_SANDBOX_SECRET_KEY"


def verify_event(raw, signature, secret):
    """Verify the original bytes before parsing any event fields."""
    if not isinstance(raw, bytes) or not isinstance(signature, str) or not secret:
        raise AccountError('Missing webhook signature.')
    fields = {}
    for part in signature.split(','):
        key, sep, value = part.strip().partition('=')
        if sep:
            fields.setdefault(key, []).append(value)
    timestamps = fields.get('t', [])
    if len(timestamps) != 1 or not re.fullmatch(r'[0-9]{1,12}', timestamps[0]):
        raise AccountError('Invalid webhook timestamp.')
    if abs(time.time() - int(timestamps[0])) > 300:
        raise AccountError('Expired webhook signature.')
    expected = hmac.new(secret.encode(), timestamps[0].encode() + b'.' + raw,
                        hashlib.sha256).hexdigest()
    if not any(re.fullmatch(r'[0-9a-f]{64}', value) and hmac.compare_digest(expected, value)
               for value in fields.get('v1', [])):
        raise AccountError('Invalid webhook signature.')
    try:
        event = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise AccountError('Invalid webhook JSON.') from exc
    if (not isinstance(event, dict) or not isinstance(event.get('id'), str)
            or not event['id'] or not isinstance(event.get('type'), str)
            or event.get('livemode') is not False or not isinstance(event.get('data'), dict)
            or not isinstance(event['data'].get('object'), dict)):
        raise AccountError('Invalid test webhook event.')
    return event


def provider_id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r'[A-Za-z0-9_]+', value):
        raise RuntimeError('Invalid provider object identifier.')
    return value


class Commerce:
    def __init__(self, accounts, transport, catalog, webhook_secret, return_url, live=False, *, transaction=None):
        if live is not False:
            raise ValueError('This isolated commerce adapter is test-mode only.')
        url = urlsplit(return_url)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError('An operator-configured HTTPS return URL is required.')
        if not isinstance(webhook_secret, str) or not webhook_secret:
            raise ValueError('A webhook verification secret is required.')
        self.accounts = accounts
        self.hosted_transaction = transaction
        self.transport = transport
        self.catalog = {}
        for sku, product in catalog.items():
            kind = product.get('kind')
            if (kind not in ('publisher_code', 'license') or
                    (kind == 'license' and LEGACY_LICENSE_SKUS.get(sku, sku) not in LICENSE_PRODUCTS)
                    or not re.fullmatch(r'price_[A-Za-z0-9_]+', product.get('price_id', ''))):
                raise ValueError('Invalid configured commerce product.')
            self.catalog[sku] = dict(product)
        self.webhook_secret = webhook_secret
        self.return_url = return_url

    def transaction(self, callback):
        if self.hosted_transaction is not None:
            return self.hosted_transaction(callback)
        with self.accounts.transaction() as db:
            return callback(db)

    def _sync(self, steps):
        try:
            step = next(steps)
            while True:
                method, path, options = step
                step = steps.send(self.transport.request(method, path, **options))
        except StopIteration as done:
            return done.value
        finally:
            steps.close()

    async def _async(self, steps):
        try:
            step = next(steps)
            while True:
                method, path, options = step
                step = steps.send(await self.transport.request(method, path, **options))
        except StopIteration as done:
            return done.value
        finally:
            steps.close()

    def checkout(self, account, sku):
        return self._sync(self._checkout(sku, lambda db: account))

    async def hosted_checkout(self, request, sku):
        from cf.hosted.ucreg_core import session, account_snapshot
        return await self._async(self._checkout(sku, lambda db:
            account_snapshot(db, session(db, request, mutate=True)['id'])['cinterforge_id'], hosted=True))

    @staticmethod
    def checkout_url(session):
        checkout_url = urlsplit(session.get('url', ''))
        if (session.get('livemode') is not False or session.get('mode') != 'payment'
                or checkout_url.scheme != 'https' or checkout_url.netloc != 'checkout.stripe.com'):
            raise RuntimeError('Unexpected provider checkout response.')
        return session['url']

    def _checkout(self, sku, account_for, hosted=False):
        if not isinstance(sku, str) or sku not in self.catalog:
            raise AccountError('Unknown product.')
        product = self.catalog[sku]
        kind, price = product['kind'], product['price_id']
        if hosted and kind != 'license':
            raise AccountError('Unknown product.')
        def reserve(db):
            account = account_for(db)
            if not hosted:
                self.accounts.require_registered(db, account)
            if kind == 'license':
                canonical = LEGACY_LICENSE_SKUS.get(sku, sku)
                snapshot = Accounts.license_snapshot(db, account)
                if canonical in snapshot['owned_skus'] or (hosted and LICENSE_PRODUCTS[canonical].issubset(snapshot['entitlements'])):
                    raise AccountError('Product already owned.', 409)
                pending = db.execute("SELECT * FROM orders WHERE account_id=? AND kind='license' AND status='pending'", (account,)).fetchall()
                for row in pending:
                    if hosted or LEGACY_LICENSE_SKUS.get(row['sku'], row['sku']) == canonical:
                        if hosted and row['sku'] == sku:
                            if row['price_id'] != price:
                                raise AccountError('Pending checkout uses an earlier price; complete or expire it first.', 409)
                            return dict(row)
                        raise AccountError('Checkout already pending.', 409)
            else:
                state = Accounts._snapshot(db, account)
                pending = db.execute("SELECT count(*) FROM orders WHERE account_id=? AND kind='publisher_code' AND status='pending'", (account,)).fetchone()[0]
                if pending:
                    raise AccountError('Checkout already pending.', 409)
                reserved = len(state['publisher_codes']) + int(state['free_code_available']) + state['publisher_code_credits']
                if reserved >= state['max_codes']:
                    raise AccountError('Publisher-code limit reached.', 409)
            order_id = secrets.token_hex(16)
            db.execute('INSERT INTO orders(id,account_id,sku,price_id,kind,created) VALUES (?,?,?,?,?,?)',
                       (order_id, account, sku, price, kind, int(time.time())))
            return dict(db.execute('SELECT * FROM orders WHERE id=?',(order_id,)).fetchone())
        order = self.transaction(reserve)
        order_id, account = order['id'], order['account_id']
        if hosted and order['session_id']:
            sid = provider_id(order['session_id'], 'cs_test_')
            current = yield ('GET', 'checkout/sessions/' + sid, {})
            self._session_identity(order, current)
            if current.get('status') == 'open':
                return {'order_id': order_id, 'url': self.checkout_url(current)}
            if current.get('status') == 'expired':
                self.transaction(lambda db: db.execute("UPDATE orders SET status='expired' WHERE id=? AND status='pending'", (order_id,)))
                raise AccountError('Previous checkout expired. Select Checkout again to start a new one.', 409)
            raise AccountError('Checkout completed; waiting for verified payment status.', 409)
        # Stripe retains idempotency keys for at least 24 hours. Never recreate
        # an ambiguous, old reservation with an expired provider key.
        if hosted and time.time() - order['created'] >= 23 * 3600:
            raise AccountError('Checkout requires operator reconciliation. No new payment was started.', 409)
        fields = {
            'mode': 'payment', 'client_reference_id': account,
            'metadata[cinterforge_order]': order_id,
            'payment_intent_data[metadata][cinterforge_order]': order_id,
            'line_items[0][price]': price, 'line_items[0][quantity]': 1,
            'success_url': self.return_url, 'cancel_url': self.return_url,
        }
        options = {'data': fields}
        if hosted:
            fields['allowed_payment_method_types[0]'] = 'card'
            # Hosted checkout has always pinned Endive, which rejects the old
            # payment_method_types request before creating a Session. Stripe
            # may cache that rejection (and reject changed parameters under
            # the old key). Use a new stable request generation for unbound
            # reservations only; bound Sessions above are never recreated.
            # The age guard above still protects ambiguous expired keys.
            options['idempotency_key'] = 'cinterforge-order-v2-' + order_id
        result = yield ('POST', 'checkout/sessions', options)
        sid = provider_id(result.get('id'), 'cs_test_')
        url = self.checkout_url(result)
        self._session_identity(dict(order, session_id=sid), result)
        intent = result.get('payment_intent')
        if isinstance(intent, dict):
            intent = intent.get('id')
        if intent is not None:
            intent = provider_id(intent, 'pi_')
        def bind(db):
            # Concurrent retries use one provider idempotency key. Never
            # overwrite a conflicting association or a webhook decision.
            row = db.execute('SELECT * FROM orders WHERE id=?',(order_id,)).fetchone()
            if row['session_id'] not in (None, sid) or row['payment_intent'] not in (None, intent) and intent is not None:
                raise RuntimeError('Conflicting checkout reservation.')
            db.execute('UPDATE orders SET session_id=?, payment_intent=COALESCE(payment_intent,?) WHERE id=?', (sid, intent, order_id))
            return row['status']
        if self.transaction(bind) != 'pending':
            raise AccountError('Checkout is no longer pending.', 409)
        return {'order_id': order_id, 'url': url}

    @staticmethod
    def _session_identity(order, session):
        if (session.get('livemode') is not False or session.get('mode') != 'payment'
                or session.get('id') != order['session_id']
                or session.get('client_reference_id') != order['account_id']
                or session.get('metadata', {}).get('cinterforge_order') != order['id']):
            raise RuntimeError('Checkout does not match reserved order.')

    def _payment(self, order, session, *, hosted=False):
        self._session_identity(order, session)
        items = session.get('line_items', {})
        lines = items.get('data', [])
        if (items.get('has_more') is not False or len(lines) != 1
                or lines[0].get('quantity') != 1
                or lines[0].get('price', {}).get('id') != order['price_id']):
            raise RuntimeError('Checkout price or quantity does not match reserved order.')
        if session.get('payment_status') != 'paid':
            return None, None
        if hosted:
            price = lines[0]['price']
            amount = price.get('unit_amount')
            if (type(amount) is not int or amount <= 0 or price.get('currency') != 'usd'
                    or session.get('currency') != 'usd' or session.get('amount_total') != amount
                    or session.get('amount_subtotal') != amount):
                raise RuntimeError('Checkout amount or currency does not match the reserved price.')
        payment = session.get('payment_intent')
        intent_id = provider_id(payment.get('id') if isinstance(payment, dict) else payment, 'pi_')
        if order['payment_intent'] and order['payment_intent'] != intent_id:
            raise RuntimeError('Payment intent does not match reserved order.')
        intent = yield ('GET', 'payment_intents/' + intent_id, {'params': {'expand[]': 'latest_charge'}})
        if (intent.get('id') != intent_id or intent.get('livemode') is not False
                or intent.get('metadata', {}).get('cinterforge_order') != order['id']
                or intent.get('status') != 'succeeded'):
            raise RuntimeError('Payment does not match reserved order.')
        if hosted and (intent.get('currency') != 'usd' or intent.get('amount_received') != amount):
            raise RuntimeError('Captured payment amount does not match checkout.')
        charge = intent.get('latest_charge')
        if not isinstance(charge, dict) or charge.get('paid') is not True or charge.get('captured') is not True:
            raise RuntimeError('Payment not captured.')
        if hosted and (charge.get('currency') != 'usd' or charge.get('amount_captured') != amount):
            raise RuntimeError('Charge amount does not match checkout.')
        refund = charge.get('amount_refunded')
        if type(refund) is not int or refund < 0 or type(charge.get('disputed')) is not bool:
            raise RuntimeError('Missing charge status.')
        return intent_id, 'revoked' if refund or charge['disputed'] else 'paid'

    async def hosted_cancel(self, request, order_id):
        from cf.hosted.ucreg_core import session, account_snapshot
        return await self._async(self._cancel(order_id, lambda db:
            account_snapshot(db, session(db, request, mutate=True)['id'])['cinterforge_id']))

    def _cancel(self, order_id, account_for):
        if not isinstance(order_id, str) or not re.fullmatch('[0-9a-f]{32}', order_id):
            raise AccountError('Invalid checkout order.')
        def lookup(db):
            account = account_for(db)
            row = db.execute("SELECT * FROM orders WHERE id=? AND account_id=? AND kind='license'", (order_id, account)).fetchone()
            if row is None:
                raise AccountError('Order not found.',404)
            return dict(row)
        order = self.transaction(lookup)
        if order['status'] == 'expired':
            return {'status':'expired'}
        if order['status'] != 'pending' or not order['session_id']:
            raise AccountError('Checkout cannot be cancelled. Resume an unbound checkout or wait for payment verification.',409)
        sid = provider_id(order['session_id'], 'cs_test_')
        current = yield ('GET','checkout/sessions/'+sid,{})
        self._session_identity(order,current)
        if current.get('status') == 'open':
            current = yield ('POST','checkout/sessions/'+sid+'/expire', {'idempotency_key':'cinterforge-expire-'+order_id})
            self._session_identity(order,current)
        if current.get('status') != 'expired' or current.get('payment_status') != 'unpaid':
            raise AccountError('Checkout is not unpaid and expired; waiting for payment verification.',409)
        def expire(db):
            row = db.execute('SELECT status FROM orders WHERE id=?',(order_id,)).fetchone()
            if row['status'] not in ('pending','expired'):
                raise AccountError('Checkout payment status changed; refresh your account.',409)
            db.execute("UPDATE orders SET status='expired' WHERE id=? AND status='pending'",(order_id,))
        self.transaction(expire)
        return {'status':'expired'}

    def receive(self, raw, signature):
        return self._sync(self._receive(raw, signature))

    async def hosted_receive(self, raw, signature):
        return await self._async(self._receive(raw, signature, hosted=True))

    def _receive(self, raw, signature, hosted=False):
        event = verify_event(raw, signature, self.webhook_secret)
        kind, obj = event['type'], event['data']['object']
        def seen(db):
            return db.execute('SELECT 1 FROM stripe_events WHERE id=?', (event['id'],)).fetchone() is not None
        if self.transaction(seen):
            return {'received': True}
        order_id = intent_id = status = None
        if kind in ('checkout.session.completed', 'checkout.session.async_payment_succeeded',
                    'checkout.session.async_payment_failed', 'checkout.session.expired'):
            sid = provider_id(obj.get('id'), 'cs_test_')
            def lookup(db):
                row = db.execute('SELECT * FROM orders WHERE session_id=?', (sid,)).fetchone()
                if row is None and hosted:
                    metadata = obj.get('metadata') or {}
                    candidate = metadata.get('cinterforge_order') if isinstance(metadata, dict) else None
                    if isinstance(candidate, str) and re.fullmatch('[0-9a-f]{32}', candidate):
                        row = db.execute('SELECT * FROM orders WHERE id=?',(candidate,)).fetchone()
                        if row is not None:
                            # Event may precede binding of the provider response.
                            # Fail transiently; Stripe retries, never lose it.
                            raise AccountError('Checkout reservation not yet bound.', 503)
                return dict(row) if row is not None else None
            order = self.transaction(lookup)
            if order and order['status'] == 'pending':
                order_id = order['id']
                if kind in ('checkout.session.expired', 'checkout.session.async_payment_failed'):
                    status = 'expired' if kind.endswith('.expired') else 'failed'
                else:
                    session = yield ('GET', 'checkout/sessions/' + sid, {'params': {'expand[]': ['line_items']}})
                    intent_id, status = yield from self._payment(order, session, hosted=hosted)
        elif kind in ('charge.refunded', 'charge.dispute.created'):
            intent_id = provider_id(obj.get('payment_intent'), 'pi_')
            row = self.transaction(lambda db: db.execute('SELECT id FROM orders WHERE payment_intent=?',(intent_id,)).fetchone())
            if row is not None:
                order_id = row[0]
            elif hosted:
                # A refund/dispute can arrive before the paid event binds the
                # intent. Resolve the provider's own order metadata, not a UI claim.
                intent = yield ('GET', 'payment_intents/' + intent_id, {})
                if intent.get('id') != intent_id or intent.get('livemode') is not False:
                    raise RuntimeError('Invalid refund payment intent.')
                candidate = (intent.get('metadata') or {}).get('cinterforge_order')
                if isinstance(candidate, str) and re.fullmatch('[0-9a-f]{32}', candidate):
                    order_id = candidate
            status = 'revoked'
        def commit(db):
            if seen(db):
                return
            if order_id and status:
                if status == 'revoked':
                    # A concurrent refund/dispute must win over a paid event
                    # that was awaiting provider I/O. Never revoke manual grants.
                    db.execute("UPDATE orders SET status='revoked',payment_intent=COALESCE(payment_intent,?) WHERE id=? AND status IN ('pending','paid') AND (payment_intent IS NULL OR payment_intent=?)", (intent_id, order_id, intent_id))
                else:
                    db.execute("UPDATE orders SET status=?,payment_intent=COALESCE(payment_intent,?) WHERE id=? AND status='pending'", (status, intent_id, order_id))
            db.execute('INSERT INTO stripe_events VALUES (?,?)', (event['id'], int(time.time())))
        self.transaction(commit)
        return {'received': True}


class StripeTransport:
    """Bounded HTTPS adapter using the Worker-owned outbound provider transport."""
    def __init__(self, key, http):
        if not isinstance(key, str) or not re.fullmatch(r'(?:sk|rk)_test_[A-Za-z0-9_]+', key):
            raise ValueError('Stripe sandbox key required.')
        self.key, self.http = key, http

    async def request(self, method, path, *, data=None, params=None, idempotency_key=None):
        if not ((method == 'POST' and (path == 'checkout/sessions' or re.fullmatch(r'checkout/sessions/cs_test_[A-Za-z0-9_]+/expire',path))) or
                (method == 'GET' and re.fullmatch(r'(?:checkout/sessions/cs_test_|payment_intents/pi_)[A-Za-z0-9_]+', path))):
            raise RuntimeError('Unsupported Stripe endpoint.')
        headers = {'Authorization': 'Bearer ' + self.key, 'Stripe-Version': API_VERSION, 'Accept': 'application/json'}
        if method == 'POST' and data is None:
            data = {}
        if idempotency_key:
            headers['Idempotency-Key'] = idempotency_key
        if params:
            path += '?' + urlencode(params, doseq=True)
        try:
            status, raw = await self.http(method, 'https://api.stripe.com/v1/' + path, data=data, headers=headers)
            if status != 200:
                # Surface bounded, known diagnostic fields, never raw Stripe
                # messages (which may include customer or credential data).
                details = []
                try:
                    error = json.loads(raw).get('error', {}) if len(raw) <= 65536 else {}
                    if isinstance(error, dict):
                        kind = error.get('type')
                        if kind in ('invalid_request_error', 'idempotency_error', 'api_error',
                                    'authentication_error', 'permission_error', 'rate_limit_error', 'card_error'):
                            details.append(kind)
                        param = error.get('param')
                        # Only names of fields this adapter actually sends,
                        # including the documented root of array parameters.
                        names = {name.split('[', 1)[0] for name in (data or {})}
                        if isinstance(param, str) and (param in (data or {}) or param in names):
                            details.append('parameter: ' + param)
                except (ValueError, AttributeError, TypeError):
                    pass
                diagnostic = '; ' + '; '.join(details) if details else ''
                action = 'Check Stripe Dashboard API logs.' if status == 400 else 'Retry or check Stripe Dashboard API logs.'
                raise AccountError(f'Stripe sandbox request failed (HTTP {status}{diagnostic}). {action}', 503)
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError('Invalid provider response')
            return payload
        except AccountError:
            raise
        except Exception:
            raise AccountError('Stripe sandbox request unavailable. Retry checkout; existing orders are preserved.', 503) from None


def hosted_commerce(transaction, settings, http):
    if not settings:
        return None
    if not isinstance(settings, dict) or set(settings) != {'key','secret','catalog'}:
        raise RuntimeError('Invalid Stripe sandbox settings.')
    catalog = settings['catalog']
    if not isinstance(catalog, dict) or set(catalog) != set(LICENSE_PRODUCTS) or any(not isinstance(p, dict) or p.get('kind') != 'license' for p in catalog.values()):
        raise RuntimeError('Invalid Stripe sandbox license catalog.')
    if not isinstance(settings['secret'], str) or not re.fullmatch(r'whsec_[A-Za-z0-9_]+', settings['secret']):
        raise RuntimeError('Invalid Stripe sandbox webhook secret.')
    return Commerce(None, StripeTransport(settings['key'], http), catalog, settings['secret'],
                    'https://staging.ucreg.io/?store=1', transaction=transaction)
