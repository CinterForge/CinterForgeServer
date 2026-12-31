"""Developer-owned public Store catalog. Never read or publish config.json."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from cf.hosted.accounts import LICENSE_PRODUCTS, CAPABILITIES


def catalog_path():
    return Path.home() / 'cfdev/store.json'


def load_catalog(path=None):
    path = Path(path) if path is not None else catalog_path()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f'Store catalog unavailable or invalid: {path}; install the private cfdev/store.json catalog') from exc
    expected = set(LICENSE_PRODUCTS) | {'terminal', 'companion'}
    if not isinstance(data, dict) or set(data) != {'currency','order','families','products'} or data['currency'] != 'USD':
        raise RuntimeError('Invalid Store catalog: expected public USD product data only')
    products = data['products']
    if not isinstance(products, dict) or set(products) != expected:
        raise RuntimeError('Store catalog SKUs do not match account license definitions')
    if not isinstance(data['order'], list) or len(data['order']) != len(expected) or set(data['order']) != expected or data['order'][0] != 'terminal':
        raise RuntimeError('Invalid Store catalog order')
    if not isinstance(data['families'], list) or len(data['families']) != 3 or set(data['families']) != {'developer','designer','collectors'}:
        raise RuntimeError('Invalid Store catalog families')
    for sku, product in products.items():
        allowed = {'name','price','desc','image','features','includes','note'} | ({'app_store_url'} if sku == 'companion' else set())
        if not isinstance(product, dict) or set(product) - allowed:
            raise RuntimeError(f'Unexpected Store product fields: {sku}')
        price = product.get('price')
        if type(price) is not int or (price != 0 if sku == 'terminal' else price <= 0):
            raise RuntimeError(f'Invalid Store price: {sku}')
        for key in ('name','desc','image'):
            if not isinstance(product.get(key), str) or not product[key].strip():
                raise RuntimeError(f'Invalid Store product {key}: {sku}')
        if not re.fullmatch(r'Assets/Images/Store/[A-Za-z0-9_-]+\.png', product['image']):
            raise RuntimeError(f'Invalid Store product image: {sku}')
        for key in ('features','includes'):
            if key in product and (not isinstance(product[key], list) or not all(isinstance(item,str) for item in product[key])):
                raise RuntimeError(f'Invalid Store product {key}: {sku}')
        if 'note' in product and not isinstance(product['note'],str):
            raise RuntimeError(f'Invalid Store product note: {sku}')
        includes = product.get('includes',[])
        if sku in LICENSE_PRODUCTS:
            if (set(includes) - set(LICENSE_PRODUCTS) or sku in includes or
                    set(product.get('includes',[sku])) & CAPABILITIES != LICENSE_PRODUCTS[sku]):
                raise RuntimeError(f'Store bundle does not match account license: {sku}')
        elif includes:
            raise RuntimeError(f'Non-license Store product cannot contain licenses: {sku}')
    companion = products['companion']
    link = companion.get('app_store_url','')
    if not isinstance(link,str):
        raise RuntimeError('Invalid Companion App Store URL')
    if link:
        url = urlsplit(link)
        if url.scheme != 'https' or url.netloc != 'apps.apple.com' or not re.fullmatch(r'/[A-Za-z0-9/_-]*id[0-9]+/?',url.path) or url.query or url.fragment:
            raise RuntimeError('Companion App Store URL must be an Apple product listing')
    companion['app_store_url'] = link
    # Legacy catalog note described the old mockup; Apple owns the actual price.
    companion.pop('note',None)
    return data


def public_catalog_json(path=None):
    return json.dumps(load_catalog(path),ensure_ascii=True,separators=(',',':'))


def hugo_environment(env=None):
    # A string parameter (explicitly typed in Hugo config). Only public product
    # data enters the renderer, never the private provider configuration.
    return dict(os.environ if env is None else env,
                HUGO_PARAMS_STORECATALOG=base64.b64encode(public_catalog_json().encode()).decode('ascii'))


if __name__ == '__main__':
    print(hugo_environment({})['HUGO_PARAMS_STORECATALOG'])
