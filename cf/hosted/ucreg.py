"""UCReg legacy API migration, loopback development host.

Legacy numeric UCReg user IDs are retained for administration; each local
user maps to one permanent CinterForge ID in the existing Accounts tables.
Never deploy this local SQLite/HTTP host to the public Internet.
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
from collections import defaultdict, deque
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit
import re
import secrets
import sqlite3
import time

from aiohttp import web

from cf.hosted.accounts import AccountError, Accounts, BUILT_IN_PUBLISHERS, LICENSE_PRODUCTS

from cf.hosted.ucreg_core import (
    PORT, LOCAL_MAX_CODES, ROLES, SCOPES, COOKIE, SESSION_AGE, CARD_COLUMNS, SCHEMA,
    RegistryError, digest, password_hash, verify_password, text_field, email_field,
    row_id, active_field, role_field, scope_field, expiration, legacy_codes,
    provision_account, migrate_accounts, account_snapshot, valid_csrf, session,
    migrate as migrate_federation,
)

from cf.hosted.account_api import (AccountAPI, JSON_ROUTES, login as account_login, logout_session, migrate_recovery,
    rows, one, authorize, search_cards, card_fields, asset_fields, asset_batch, update, create)


class Registry:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        with self.transaction() as db:
            migrate_accounts(db)
            Accounts.migrate_license_schema(db)
            migrate_federation(db)
            migrate_recovery(db)

    @classmethod
    def initialize(cls, path, email, password):
        email = email_field({'email': email})
        hashed = password_hash(password)
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('PRAGMA foreign_keys=ON')
                db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
                db.execute('INSERT INTO users(email,password_hash,role) VALUES (?,?,?)',
                           (email, hashed, 'admin'))
                migrate_accounts(db)
        except BaseException:
            path.unlink()
            raise
        return cls(path)

    @classmethod
    def prepare_local(cls, path):
        """Provision a fresh local developer DB once, never reset an existing one."""
        path = Path(path).resolve()
        if path.is_file():
            return cls(path)
        import secrets
        import json
        email = 'admin@cinterforge.test'
        password = secrets.token_urlsafe(32)
        receipt = path.parent / 'local-admin.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        # Reserve the private credential file before creating the database. Do not
        # overwrite a prior bootstrap or ever emit the generated password to logs.
        fd = os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'w') as out:
                json.dump({'email': email, 'password': password}, out)
                out.write('\n')
                out.flush()
                os.fsync(out.fileno())
            result = cls.initialize(path, email, password)
        except BaseException:
            # Preserve the receipt if initialization reached the durable database.
            if not path.exists(): receipt.unlink(missing_ok=True)
            raise
        print(f'Created local UCReg administrator; private credentials: {receipt}', flush=True)
        return result

    @contextmanager
    def transaction(self):
        # mode=rw refuses to silently create a replacement database.
        db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def apply(self, callback):
        with self.transaction() as db:
            return callback(db)

    def login(self, email, password, previous):
        return account_login(self.apply, email, password, previous)


def success(**data):
    return web.json_response({'success': True, **data})


async def body_json(request):
    if request.content_type != 'application/json':
        raise RegistryError('JSON request required', 415)
    try:
        value = await request.json()
    except (ValueError, UnicodeError):
        raise RegistryError('Invalid JSON') from None
    if not isinstance(value, dict):
        raise RegistryError('JSON object required')
    return value


class LocalAPI:
    def __init__(self, registry, site_root, *, origin=None, strict_origin=True):
        self.registry = registry
        self.origin = origin
        if origin is not None:
            parts = urlsplit(origin)
            if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
                    or parts.path or parts.query or parts.fragment or origin != f"{parts.scheme}://{parts.netloc}"
                    or (parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1"))):
                raise ValueError("Use an exact HTTPS origin, or HTTP localhost for tests")
        self.secure = bool(origin and origin.startswith("https://"))
        # The live developer gateway retains its existing local API aliases.
        # OAuth still has exactly one canonical callback origin. Hosted and
        # restricted-preview services retain the strict origin policy.
        self.strict_origin = bool(origin and (strict_origin or self.secure))
        self.site_root = Path(site_root).resolve() if site_root is not None else None
        if self.site_root is not None and not (self.site_root/'index.html').is_file():
            raise FileNotFoundError(f'Build the UCReg Hugo website first: {self.site_root}')
        # Loopback-only, single-process rate limiter. Not a distributed limit.
        self.attempts = defaultdict(deque)

    def rate(self, request, endpoint, maximum, seconds):
        bucket = self.attempts[(endpoint, request.remote)]
        now = time.monotonic()
        while bucket and bucket[0] <= now-seconds:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise RegistryError('Too many requests; try again later', 429)
        bucket.append(now)

    @web.middleware
    async def guard(self, request, handler):
        try:
            # Prevent local browser access via DNS rebinding or cross-origin
            # requests. Forwarded headers are deliberately not trusted.
            if self.strict_origin:
                if request.host != urlsplit(self.origin).netloc or request.remote not in ('127.0.0.1','::1'):
                    raise RegistryError('Configured account origin required',403)
            elif (not re.fullmatch(r'(localhost|127\.0\.0\.1)(:\d{1,5})?', request.host)
                  or (self.origin and request.remote not in ('127.0.0.1','::1'))):
                raise RegistryError('Local UCReg host required',403)
            origin = request.headers.get('Origin')
            if origin is not None and origin != (self.origin if self.strict_origin else f'http://{request.host}'):
                raise RegistryError('Cross-origin request refused', 403)
            callback = (self.origin and request.host == urlsplit(self.origin).netloc
                        and request.method == 'GET' and request.path.startswith('/api/v1/auth/callback/'))
            if request.headers.get('Sec-Fetch-Site') == 'cross-site' and request.path.startswith('/api/') and not callback:
                raise RegistryError('Cross-site request refused', 403)
            if self.strict_origin and request.method not in ('GET','HEAD','OPTIONS') and origin != self.origin:
                raise RegistryError('Same-origin request required', 403)
            response = await handler(request)
        except (RegistryError, AccountError) as exc:
            response = web.json_response({'error': str(exc)}, status=exc.status)
        except sqlite3.IntegrityError:
            response = web.json_response({'error': 'Conflicting or invalid record'}, status=409)
        except web.HTTPException as exc:
            response = exc
        except Exception:
            logging.getLogger(__name__).exception('UCReg request failed: %s', request.path)
            response = web.json_response({'error': 'Server error; see local service log'}, status=500)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        if self.origin:
            response.headers['Referrer-Policy'] = 'no-referrer'
            response.headers['Cache-Control'] = 'no-store'
            if self.secure:
                response.headers['Strict-Transport-Security'] = 'max-age=86400'
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    async def login(self, request):
        import asyncio
        self.rate(request, 'login', 10, 300)
        body = await body_json(request)
        email = text_field(body, 'email', required=True, maximum=254).lower()
        password = body.get('password')
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            raise RegistryError('Email & password required')
        token, csrf, role = await asyncio.to_thread(self.registry.login, email, password, request.cookies.get(COOKIE))
        response = success(role=role, csrf_token=csrf)
        self.set_session_cookie(response, token)
        return response

    def set_session_cookie(self, response, token):
        response.set_cookie(COOKIE, token, httponly=True, secure=self.secure,
                            samesite='Lax' if self.origin else 'Strict', path='/', max_age=SESSION_AGE)

    async def change_password(self, request):
        self.rate(request, 'password', 10, 300)
        body = await body_json(request)
        result = await self.account_operation('change_password', request, body)
        response = web.json_response(result)
        response.del_cookie(COOKIE, path='/')
        return response

    async def recover_account(self, request):
        self.rate(request, 'recovery', 10, 300)
        body = await body_json(request)
        result, revoke_cookie = await self.account_operation('recover_account', request, body)
        response = web.json_response(result)
        if revoke_cookie: response.del_cookie(COOKIE, path='/')
        return response

    async def account_operation(self, name, request, body=None):
        import asyncio
        return await asyncio.to_thread(getattr(AccountAPI(self.registry.apply), name), request, body)

    async def me(self, request):
        return web.json_response(await self.account_operation('me', request))

    async def account_me(self, request):
        return web.json_response(await self.account_operation('account_me', request))

    async def logout(self, request):
        csrf = request.headers.get('X-CSRF-Token', '')
        if request.method == 'POST' and request.content_type == 'application/x-www-form-urlencoded':
            csrf = (await request.post()).get('csrf', '')
        with self.registry.transaction() as db:
            user = session(db, request)
            if request.method == 'GET':
                # Keep existing legacy logout links, but don't mutate on GET.
                return web.Response(text='<!doctype html><html><title>Sign out</title>'
                    '<form method="post"><p>Sign out of UCReg?</p>'
                    f'<input type="hidden" name="csrf" value="{user["csrf"]}">'
                    '<button type="submit">Sign out</button></form></html>', content_type='text/html')
            logout_session(db, request, csrf)
        response = success() if request.content_type == 'application/json' else web.HTTPSeeOther('/admin/login/')
        response.del_cookie(COOKIE, path='/')
        return response

    async def users(self, request):
        body = await body_json(request)
        return web.json_response(await self.account_operation("users", request, body))

    async def licenses(self, request):
        body = await body_json(request)
        return web.json_response(await self.account_operation("licenses", request, body))

    async def stats(self, request):
        body = None
        return web.json_response(await self.account_operation("stats", request, body))

    async def search(self, request):
        body = None
        self.rate(request, 'search', 30, 60)
        return web.json_response(await self.account_operation("search", request, body))

    async def check(self, request):
        body = None
        self.rate(request, 'check', 30, 60)
        return web.json_response(await self.account_operation("check", request, body))

    async def cards(self, request):
        body = await body_json(request)
        return web.json_response(await self.account_operation("cards", request, body))

    async def tokens(self, request):
        body = await body_json(request)
        return web.json_response(await self.account_operation("tokens", request, body))

    async def assets(self, request):
        body = await body_json(request)
        return web.json_response(await self.account_operation("assets", request, body))

    async def bulk(self, request):
        if request.content_type != 'multipart/form-data':
            raise RegistryError('CSV upload required',415)
        # Read multipart outside the database transaction; aiohttp enforces
        # client_max_size on post(). Never use the client-supplied filename.
        form=await request.post()
        kind=form.get('type','cards')
        upload=form.get('csv')
        if kind not in ('cards','assets') or not isinstance(upload,web.FileField):
            raise RegistryError('CSV upload failed')
        try:
            content=upload.file.read(1024*1024+1)
            if len(content)>1024*1024: raise RegistryError('CSV too large',413)
            text=content.decode('utf-8-sig')
        except UnicodeError as exc:
            raise RegistryError('Invalid CSV encoding or format') from exc
        finally:
            upload.file.close()
        return web.json_response(await self.account_operation('bulk',request,{'type':kind,'csv':text}))

    async def unknown_api(self, request):
        raise RegistryError('Unsupported UCReg API path or method',404)

    async def static(self, request):
        path=request.match_info['path']
        if self.site_root is None:
            raise RegistryError('Static site not configured',404)
        if path.startswith('api/') or any(part.startswith('.') for part in path.split('/') if part):
            raise RegistryError('Not found',404)
        file=(self.site_root/path).resolve()
        if file.is_dir(): file=(file/'index.html').resolve()
        allowed={'.html','.css','.js','.json','.xml','.svg','.png','.jpg','.jpeg','.webp','.gif','.ico','.woff','.woff2','.csv','.webmanifest'}
        if not file.is_relative_to(self.site_root) or not file.is_file() or file.suffix.lower() not in allowed:
            raise RegistryError('Not found',404)
        return web.FileResponse(file)

    def app(self):
        app=web.Application(middlewares=[self.guard],client_max_size=1024*1024)
        from cf.hosted.federation import Federation
        federation = Federation(self) if self.registry is not None else None
        app.add_routes([
            web.get('/api/v1/auth/providers', federation.providers if federation else self.unknown_api),
            web.post('/api/v1/auth/start', federation.start if federation else self.unknown_api),
            web.get('/api/v1/auth/callback/{provider}', federation.callback if federation else self.unknown_api),
            web.get('/api/logout.php',self.logout,allow_head=False),
            *((web.get if method == 'GET' else web.post)(path, getattr(self, name))
              for (method, path), name in JSON_ROUTES.items()),
            web.post('/api/bulk_upload.php',self.bulk), web.route('*','/api',self.unknown_api),
            web.route('*','/api/{path:.*}',self.unknown_api),
            web.get('/{path:.*}',self.static),
        ])
        return app


if __name__ == "__main__":
    raise SystemExit("The legacy UCReg HTTP service is retired; use the normal application lifecycle.")
