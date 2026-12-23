"""Historical isolated account HTTP contract for integration tests only.

This factory is not imported by the UCReg gateway or exposed by any launcher.
It must not be deployed as a second customer account authority.
"""
from __future__ import annotations

import json
from aiohttp import web
from cf.hosted.accounts import AccountError


def make_app(accounts, commerce):
    def credential(request):
        scheme, _, token = request.headers.get('Authorization', '').partition(' ')
        if scheme != 'Bearer' or not token:
            raise AccountError('Account credential required.', 401)
        return token

    async def body(request):
        try:
            data = await request.json()
        except (ValueError, UnicodeError) as exc:
            raise AccountError('Invalid JSON body.') from exc
        if not isinstance(data, dict):
            raise AccountError('Expected a JSON object.')
        return data

    @web.middleware
    async def guard(request, handler):
        try:
            if request.remote not in ('127.0.0.1', '::1') or request.headers.get('Origin'):
                raise AccountError('Isolated test API accepts loopback non-browser requests only.', 403)
            response = await handler(request)
        except AccountError as exc:
            response = web.json_response({'error': str(exc)}, status=exc.status)
        except web.HTTPException as exc:
            response = web.json_response({'error': exc.reason}, status=exc.status)
        response.headers['Cache-Control'] = 'no-store'
        return response

    async def enroll(request):
        return web.json_response(accounts.enroll(credential(request)))

    async def me(request):
        return web.json_response(accounts.snapshot(accounts.authenticate(credential(request))))

    async def profile(request):
        account = accounts.authenticate(credential(request))
        data = await body(request)
        return web.json_response(accounts.edit_profile(account, data.get('display_name'), data.get('description')))

    async def codes(request):
        account = accounts.authenticate(credential(request))
        return web.json_response(accounts.register_code(account, (await body(request)).get('code')))

    async def active(request):
        account = accounts.authenticate(credential(request))
        return web.json_response(accounts.select_code(account, (await body(request)).get('code')))

    async def publisher(request):
        return web.json_response(accounts.public_publisher(request.match_info['code']))

    async def checkout(request):
        account = accounts.authenticate(credential(request))
        return web.json_response(commerce.checkout(account, (await body(request)).get('sku')))

    async def order(request):
        return web.json_response(accounts.order(accounts.authenticate(credential(request)), request.match_info['order_id']))

    async def webhook(request):
        return web.json_response(commerce.receive(await request.read(), request.headers.get('Stripe-Signature', '')))

    app = web.Application(middlewares=[guard], client_max_size=1024*1024)
    app.add_routes([web.post('/api/v1/accounts/enroll', enroll), web.get('/api/v1/accounts/me', me),
        web.patch('/api/v1/accounts/profile', profile), web.post('/api/v1/accounts/publisher-codes', codes),
        web.put('/api/v1/accounts/active-publisher', active), web.get('/api/v1/publishers/{code}', publisher),
        web.post('/api/v1/commerce/checkout', checkout), web.get('/api/v1/commerce/orders/{order_id}', order),
        web.post('/api/v1/commerce/stripe-webhook', webhook)])
    return app
