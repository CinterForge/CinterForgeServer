"""Local Workers request/response adapter for the shared UCReg account API.

Only the host-owned loopback ingress calls this adapter. No provider secrets,
public signup, hosted TLS assumptions or native database access are involved.
"""
from collections import defaultdict, deque
from http.cookies import CookieError, SimpleCookie
import json
import sqlite3
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

from cf.hosted.accounts import AccountError
from cf.hosted.account_api import AccountAPI, JSON_ROUTES, MIGRATION_LIMIT, bootstrap_local, login
from cf.hosted.ucreg_core import COOKIE, SESSION_AGE, RegistryError, text_field

MAX_BODY = 1024 * 1024


def body_limit(path):
    if path == '/bootstrap':
        return MIGRATION_LIMIT
    if path == '/api/bulk_upload.php':
        # A bounded CSV is encoded as JSON internally; escaped characters can
        # expand up to sixfold. The shared CSV operation checks decoded bytes.
        return 6 * MAX_BODY + 4096
    return MAX_BODY
HEADER_NAMES = ('Authorization', 'Cookie', 'Content-Type', 'X-CSRF-Token')


class AccountTransport:
    def __init__(self, transaction):
        self.transaction = transaction
        self.api = AccountAPI(transaction)
        self.attempts = defaultdict(deque)

    def rate(self, endpoint, maximum, seconds):
        # Local owner is the sole ingress. Hosted per-client/distributed rate
        # limiting must be accepted separately, never trust a client IP header.
        bucket = self.attempts[endpoint]
        now = time.monotonic()
        while bucket and bucket[0] <= now-seconds:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise RegistryError('Too many requests; try again later', 429)
        bucket.append(now)

    @staticmethod
    def result(data, status=200, *, token=None, clear=False):
        headers = {'Cache-Control': 'no-store', 'Content-Type': 'application/json; charset=utf-8',
                   'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'}
        if token is not None or clear:
            headers['Set-Cookie'] = (f'{COOKIE}={token or ""}; Path=/; HttpOnly; SameSite=Lax; '
                                     f'Max-Age={0 if clear else SESSION_AGE}')
        return {'status': status, 'body': json.dumps(data, ensure_ascii=False), 'headers': headers}

    def dispatch(self, method, target, headers, payload):
        try:
            if len(payload.encode('utf-8')) > body_limit(urlsplit(target).path):
                raise RegistryError('Request too large', 413)
            parts = urlsplit(target)
            cookies = SimpleCookie()
            try:
                cookies.load(headers.get('Cookie', ''))
            except CookieError:
                raise RegistryError('Invalid cookie', 400) from None
            request = SimpleNamespace(path=parts.path, query=dict(parse_qsl(parts.query, keep_blank_values=True)),
                cookies={key: morsel.value for key, morsel in cookies.items()}, headers=headers, remote='127.0.0.1')
            path = request.path
            route = (method, path)
            if route == ('GET', '/api/v1/auth/providers'):
                return self.result({'providers': []})
            if path.startswith(('/api/v1/auth/start', '/api/v1/auth/callback/')):
                raise RegistryError('Not implemented in the local Workers adapter', 503)
            if route not in JSON_ROUTES and route not in (('POST','/api/login.php'), ('POST','/bootstrap'), ('POST','/api/bulk_upload.php')):
                raise RegistryError('Unsupported UCReg API path or method', 404)
            body = None
            if method == 'POST':
                if headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
                    raise RegistryError('JSON request required', 415)
                try:
                    body = json.loads(payload)
                except (ValueError, UnicodeError):
                    raise RegistryError('Invalid JSON') from None
                if not isinstance(body, dict):
                    raise RegistryError('JSON object required')
            if path == '/bootstrap':
                return self.result({'created': bootstrap_local(self.transaction, body.get('email'), body.get('password'), body.get('snapshot'))})
            if path == '/api/login.php':
                self.rate('login', 10, 300)
                email = text_field(body, 'email', required=True, maximum=254).lower()
                password = body.get('password')
                if not isinstance(password, str) or not 1 <= len(password) <= 1024:
                    raise RegistryError('Email & password required')
                token, csrf, role = login(self.transaction, email, password, request.cookies.get(COOKIE))
                return self.result({'success': True, 'role': role, 'csrf_token': csrf}, token=token)
            name = 'bulk' if path == '/api/bulk_upload.php' else JSON_ROUTES[route]
            if name in ('search', 'check'):
                self.rate(name, 30, 60)
            if name in ('change_password', 'recover_account'):
                self.rate(name, 10, 300)
            result = getattr(self.api, name)(request, body)
            if name == 'recover_account':
                result, clear = result
            else:
                clear = name in ('logout', 'change_password')
            return self.result(result, clear=clear)
        except (RegistryError, AccountError) as exc:
            return self.result({'error': str(exc)}, exc.status)
        except sqlite3.IntegrityError:
            return self.result({'error': 'Conflicting or invalid record'}, 409)
