"""Isolated test-mode commerce contract, using an injected provider transport.

No network adapter, credentials, CLI or routes in the active UCReg service are
installed by this module. The existing Accounts database is the ledger.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlsplit

from cf.hosted.accounts import AccountError, LEGACY_LICENSE_SKUS, LICENSE_PRODUCTS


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
    def __init__(self, accounts, transport, catalog, webhook_secret, return_url, live=False):
        if live is not False:
            raise ValueError('This isolated commerce adapter is test-mode only.')
        url = urlsplit(return_url)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.fragment:
            raise ValueError('An operator-configured HTTPS return URL is required.')
        if not isinstance(webhook_secret, str) or not webhook_secret:
            raise ValueError('A webhook verification secret is required.')
        self.accounts = accounts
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

    def checkout(self, account, sku):
        if not isinstance(sku, str) or sku not in self.catalog:
            raise AccountError('Unknown product.')
        product = self.catalog[sku]
        kind, price = product['kind'], product['price_id']
        order_id = secrets.token_hex(16)
        # Reserve before the provider request, so concurrent requests cannot
        # start duplicate checkouts. A transport failure leaves a pending order
        # for explicit reconciliation; never automatically initiate a new charge.
        with self.accounts.transaction() as db:
            self.accounts.require_registered(db, account)
            if kind == 'license':
                canonical = LEGACY_LICENSE_SKUS.get(sku, sku)
                if canonical in self.accounts.license_snapshot(db, account)['owned_skus']:
                    raise AccountError('Product already owned.', 409)
                pending = db.execute("SELECT sku FROM orders WHERE account_id=? AND kind='license' AND status='pending'", (account,))
                if any(LEGACY_LICENSE_SKUS.get(row[0], row[0]) == canonical for row in pending):
                    raise AccountError('Checkout already pending.', 409)
            else:
                state = self.accounts._snapshot(db, account)
                pending = db.execute("SELECT count(*) FROM orders WHERE account_id=? AND kind='publisher_code' AND status='pending'", (account,)).fetchone()[0]
                if pending:
                    raise AccountError('Checkout already pending.', 409)
                reserved = len(state['publisher_codes']) + int(state['free_code_available']) + state['publisher_code_credits']
                if reserved >= state['max_codes']:
                    raise AccountError('Publisher-code limit reached.', 409)
            db.execute('INSERT INTO orders(id,account_id,sku,price_id,kind,created) VALUES (?,?,?,?,?,?)',
                       (order_id, account, sku, price, kind, int(time.time())))
        session = self.transport.request('POST', 'checkout/sessions', data={
            'mode': 'payment', 'client_reference_id': account,
            'metadata[cinterforge_order]': order_id,
            'payment_intent_data[metadata][cinterforge_order]': order_id,
            'line_items[0][price]': price, 'line_items[0][quantity]': 1,
            'success_url': self.return_url, 'cancel_url': self.return_url,
        })
        sid = provider_id(session.get('id'), 'cs_test_')
        checkout_url = urlsplit(session.get('url', ''))
        if (session.get('livemode') is not False or session.get('mode') != 'payment'
                or checkout_url.scheme != 'https' or checkout_url.netloc != 'checkout.stripe.com'):
            raise RuntimeError('Unexpected provider checkout response.')
        intent = session.get('payment_intent')
        if isinstance(intent, dict):
            intent = intent.get('id')
        if intent is not None:
            intent = provider_id(intent, 'pi_')
        with self.accounts.transaction() as db:
            db.execute('UPDATE orders SET session_id=?, payment_intent=? WHERE id=?', (sid, intent, order_id))
        return {'order_id': order_id, 'url': session['url']}

    def _payment(self, order, session):
        if (session.get('livemode') is not False or session.get('mode') != 'payment'
                or session.get('id') != order['session_id']
                or session.get('client_reference_id') != order['account_id']
                or session.get('metadata', {}).get('cinterforge_order') != order['id']):
            raise RuntimeError('Checkout does not match reserved order.')
        items = session.get('line_items', {})
        lines = items.get('data', [])
        if (items.get('has_more') is not False or len(lines) != 1
                or lines[0].get('quantity') != 1
                or lines[0].get('price', {}).get('id') != order['price_id']):
            raise RuntimeError('Checkout price or quantity does not match reserved order.')
        if session.get('payment_status') != 'paid':
            return None, None
        payment = session.get('payment_intent')
        intent_id = provider_id(payment.get('id') if isinstance(payment, dict) else payment, 'pi_')
        if order['payment_intent'] and order['payment_intent'] != intent_id:
            raise RuntimeError('Payment intent does not match reserved order.')
        intent = self.transport.request('GET', 'payment_intents/' + intent_id,
                                        params={'expand[]': 'latest_charge'})
        if (intent.get('id') != intent_id or intent.get('livemode') is not False
                or intent.get('metadata', {}).get('cinterforge_order') != order['id']
                or intent.get('status') != 'succeeded'):
            raise RuntimeError('Payment does not match reserved order.')
        charge = intent.get('latest_charge')
        if not isinstance(charge, dict) or charge.get('paid') is not True or charge.get('captured') is not True:
            raise RuntimeError('Payment not captured.')
        refund = charge.get('amount_refunded')
        if type(refund) is not int or refund < 0 or type(charge.get('disputed')) is not bool:
            raise RuntimeError('Missing charge status.')
        return intent_id, 'revoked' if refund or charge['disputed'] else 'paid'

    def receive(self, raw, signature):
        event = verify_event(raw, signature, self.webhook_secret)
        kind, obj = event['type'], event['data']['object']
        with self.accounts.transaction() as db:
            if db.execute('SELECT 1 FROM stripe_events WHERE id=?', (event['id'],)).fetchone():
                return {'received': True}
            if kind in ('checkout.session.completed', 'checkout.session.async_payment_succeeded',
                        'checkout.session.async_payment_failed', 'checkout.session.expired'):
                sid = provider_id(obj.get('id'), 'cs_test_')
                order = db.execute('SELECT * FROM orders WHERE session_id=?', (sid,)).fetchone()
                if order and order['status'] == 'pending':
                    if kind in ('checkout.session.expired', 'checkout.session.async_payment_failed'):
                        db.execute('UPDATE orders SET status=? WHERE id=?',
                                   ('expired' if kind.endswith('.expired') else 'failed', order['id']))
                    else:
                        session = self.transport.request('GET', 'checkout/sessions/' + sid,
                            params={'expand[]': ['line_items', 'payment_intent.latest_charge']})
                        intent, status = self._payment(order, session)
                        if status:
                            db.execute('UPDATE orders SET status=?,payment_intent=? WHERE id=?',
                                       (status, intent, order['id']))
            elif kind in ('charge.refunded', 'charge.dispute.created'):
                intent = provider_id(obj.get('payment_intent'), 'pi_')
                db.execute("UPDATE orders SET status='revoked' WHERE payment_intent=? AND status IN ('pending','paid')", (intent,))
            # Record only after successful handling. A validation or transport
            # failure rolls back, allowing a later retry of the same event.
            db.execute('INSERT INTO stripe_events VALUES (?,?)', (event['id'], int(time.time())))
        return {'received': True}
