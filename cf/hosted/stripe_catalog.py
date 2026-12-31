"""Publish-time sandbox Stripe catalog provisioning from the authored Store.

No customer, checkout, webhook, payment or account ledger is touched here.
The normal staging Publish is the only caller. No live key is accepted.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlencode

from cf.hosted.accounts import LICENSE_PRODUCTS
from cf.hosted.federation_publish import request

KEY = 'CINTER_STRIPE_SANDBOX_SECRET_KEY'
API = 'https://api.stripe.com/v1/'
API_VERSION = '2026-12-16.endive'
STORE = Path(__file__).resolve().parents[3] / 'CinterForgeWebApp/data/store.json'


def store_products(path=STORE):
    """One price source: the existing Store, restricted to actual license SKUs."""
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('currency') != 'USD':
        raise RuntimeError('Stripe catalog requires the authored USD Store')
    products = data['products']
    result = {}
    for sku in sorted(LICENSE_PRODUCTS):
        product = products.get(sku, {})
        amount = product.get('price')
        name = product.get('name')
        if type(amount) is not int or amount <= 0 or not isinstance(name, str) or not name.strip():
            raise RuntimeError('Missing valid Store license product: ' + sku)
        result[sku] = (name, amount * 100)
    return result


class SandboxCatalog:
    def __init__(self, key, http=request):
        if not isinstance(key, str) or not re.fullmatch(r'(?:sk|rk)_test_[A-Za-z0-9_]+', key):
            raise RuntimeError(KEY + ': use a Stripe sandbox secret or restricted key, never a live key')
        self._key = key
        self._http = http

    def call(self, method, path, *, fields=None, missing=False):
        # Destinations and paths are authored by this class, not clients.
        headers = {'Authorization': 'Bearer ' + self._key, 'Stripe-Version': API_VERSION,
                   'Accept': 'application/json'}
        data = None
        if fields is not None:
            encoded = urlencode(fields).encode('ascii')
            if method == 'GET':
                path += '?' + encoded.decode('ascii')
            else:
                data = encoded
                headers['Content-Type'] = 'application/x-www-form-urlencoded'
                headers['Idempotency-Key'] = 'cinterforge-catalog-' + hashlib.sha256(path.encode() + b'\n' + encoded).hexdigest()
        try:
            status, _, raw = self._http(API + path, method=method, headers=headers, data=data)
        except (OSError, ValueError):
            raise RuntimeError('Stripe sandbox catalog connection failed; retry staging Publish') from None
        if len(raw) > 2 * 1024 * 1024:
            raise RuntimeError('Stripe sandbox catalog response exceeded size limit')
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise RuntimeError(f'Stripe sandbox catalog returned invalid JSON (HTTP {status})') from None
        if not isinstance(payload, dict):
            raise RuntimeError('Invalid Stripe sandbox catalog response')
        if missing and status == 404 and isinstance(payload.get('error'), dict) and payload['error'].get('code') == 'resource_missing':
            return None
        if status != 200:
            # Do not log a provider response, key, or arbitrary error text.
            raise RuntimeError(f'Stripe sandbox catalog {method} {path.split("?", 1)[0]}: HTTP {status}; check sandbox key and Product/Price permissions')
        return payload

    @staticmethod
    def require_product(product, product_id, sku, name):
        if (product.get('id') != product_id or product.get('object') != 'product'
                or product.get('livemode') is not False or product.get('active') is not True
                or product.get('name') != name or not isinstance(product.get('metadata'), dict)
                or product['metadata'].get('cinterforge_sku') != sku):
            raise RuntimeError('Conflicting Stripe sandbox product: ' + sku + '; existing product preserved')

    @staticmethod
    def require_price(price, product_id, lookup, amount, sku):
        if (not isinstance(price.get('id'), str) or not re.fullmatch(r'price_[A-Za-z0-9_]+', price['id'])
                or price.get('object') != 'price' or price.get('product') != product_id
                or price.get('lookup_key') != lookup or price.get('livemode') is not False
                or price.get('active') is not True or price.get('currency') != 'usd'
                or price.get('type') != 'one_time' or price.get('billing_scheme') != 'per_unit'
                or type(price.get('unit_amount')) is not int or price['unit_amount'] != amount):
            raise RuntimeError('Conflicting Stripe sandbox price: ' + sku + '; existing price preserved')
        return price['id']

    def prices(self, lookup):
        rows = []
        for active in ('true', 'false'):
            result = self.call('GET', 'prices', fields={'lookup_keys[]': lookup, 'active': active, 'limit': 10})
            if (result.get('object') != 'list' or result.get('has_more') is not False
                    or not isinstance(result.get('data'), list) or not all(isinstance(row, dict) for row in result['data'])):
                raise RuntimeError('Incomplete Stripe sandbox price lookup: ' + lookup)
            rows.extend(result['data'])
        return rows

    def ensure(self, products):
        # Inspect the whole catalog before any write. Never transfer a lookup
        # key, silently replace an incompatible price, or archive a product.
        pending = []
        for sku, (name, amount) in products.items():
            if sku not in LICENSE_PRODUCTS:
                raise RuntimeError('Unknown Stripe license SKU: ' + sku)
            product_id = 'prod_cinterforge_' + sku
            lookup = 'cinterforge_' + sku
            product = self.call('GET', 'products/' + product_id, missing=True)
            if product is not None:
                self.require_product(product, product_id, sku, name)
            rows = self.prices(lookup)
            if len(rows) > 1 or (rows and product is None):
                raise RuntimeError('Conflicting Stripe sandbox price ownership: ' + sku)
            price_id = self.require_price(rows[0], product_id, lookup, amount, sku) if rows else None
            pending.append((sku, name, amount, product_id, lookup, product, price_id))
        catalog = {}
        for sku, name, amount, product_id, lookup, product, price_id in pending:
            if product is None:
                product = self.call('POST', 'products', fields={'id': product_id, 'name': name,
                                    'metadata[cinterforge_sku]': sku})
                self.require_product(product, product_id, sku, name)
            if price_id is None:
                price = self.call('POST', 'prices', fields={'product': product_id, 'lookup_key': lookup,
                                  'currency': 'usd', 'unit_amount': amount})
                price_id = self.require_price(price, product_id, lookup, amount, sku)
            catalog[sku] = {'kind': 'license', 'price_id': price_id}
        return catalog


def provision_sandbox(values, *, production=False, http=request):
    if production or KEY not in values:
        return None  # No Stripe call in production, or when not configured.
    return SandboxCatalog(values[KEY], http).ensure(store_products())
