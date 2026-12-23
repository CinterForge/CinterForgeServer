"""UCReg legacy API migration, loopback development host.

Legacy numeric UCReg user IDs are retained for administration; each local
user maps to one permanent CinterForge ID in the existing Accounts tables.
Never deploy this local SQLite/HTTP host to the public Internet.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import csv
import io
from collections import defaultdict, deque
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import getpass
import hashlib
import hmac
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

PORT = 20350
LOCAL_MAX_CODES = 10
ROLES = frozenset({'admin', 'manager', 'member'})
SCOPES = frozenset({'cards:read', 'cards:write', 'assets:read', 'assets:write',
                    'users:manage', 'tokens:manage'})
COOKIE = 'cinterforge_ucreg_session'
SESSION_AGE = 8 * 60 * 60
CARD_COLUMNS = 'id, name, description, image_url'
SCHEMA = '''
CREATE TABLE ucreg_schema (version INTEGER NOT NULL CHECK(version=1));
INSERT INTO ucreg_schema VALUES (1);
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','manager','member')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    session_version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sessions (
    digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_version INTEGER NOT NULL, csrf TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    description TEXT, image_url TEXT
);
CREATE TABLE api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL, description TEXT, type TEXT NOT NULL CHECK(type IN ('user','product')),
    owner TEXT, scope TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, expires_at TEXT
);
CREATE TABLE assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, uci TEXT NOT NULL COLLATE NOCASE UNIQUE,
    name TEXT NOT NULL, description TEXT, type TEXT NOT NULL,
    image_url TEXT, card_url TEXT, is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    language TEXT NOT NULL DEFAULT 'en', user_id TEXT NOT NULL, pub_id TEXT NOT NULL,
    json_blob TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX assets_user ON assets(user_id);
CREATE INDEX assets_publisher ON assets(pub_id);
CREATE INDEX assets_type ON assets(type);
CREATE TABLE token_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, token_id INTEGER NOT NULL,
    endpoint TEXT NOT NULL, ip TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
'''


class RegistryError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def password_hash(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise RegistryError('Password must contain 12–1024 characters')
    salt = secrets.token_bytes(32)
    key = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600000)
    return f'pbkdf2-sha256:600000:{salt.hex()}:{key.hex()}'


def verify_password(password, stored):
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        return False
    try:
        if stored.startswith('pbkdf2:'):
            _, salt, key = stored.split(':')
            rounds = 200000
        elif stored.startswith('pbkdf2-sha256:'):
            _, rounds, salt, key = stored.split(':')
            rounds = int(rounds)
            if rounds != 600000:
                return False
        else:
            encoded = stored.removeprefix('bcrypt:').removeprefix('passlib:')
            if not re.fullmatch(r'\$2[aby]\$(0[4-9]|1[0-6])\$[./A-Za-z0-9]{53}', encoded):
                return False
            # PHP bcrypt passwords use the first 72 bytes. Do not change that
            # contract for imported hashes; new passwords use PBKDF2 above.
            try:
                import bcrypt
            except ImportError as exc:
                raise RegistryError('Legacy bcrypt verification dependency is missing', 503) from exc
            return bcrypt.checkpw(password.encode()[:72], encoded.encode('ascii'))
        salt, expected = bytes.fromhex(salt), bytes.fromhex(key)
        if not 8 <= len(salt) <= 128 or not 16 <= len(expected) <= 64:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, rounds, len(expected))
        return hmac.compare_digest(expected, actual)
    except (ValueError, TypeError):
        return False


def text_field(body, name, *, required=False, default='', maximum=4096):
    value = body.get(name, default)
    if not isinstance(value, str):
        raise RegistryError(f'{name} must be text')
    value = value.strip()
    if (required and not value) or len(value) > maximum:
        raise RegistryError(f'Invalid {name}')
    return value


def email_field(body):
    email = text_field(body, 'email', required=True, maximum=254).lower()
    # Match ordinary email addresses used by the legacy UCReg login.
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z0-9-]+", email):
        raise RegistryError('Invalid email address')
    return email


def row_id(body):
    value = body.get('id')
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise RegistryError('Invalid ID')
    return value


def active_field(body):
    value = body.get('is_active', 1)
    if type(value) is not int or value not in (0, 1):
        raise RegistryError('is_active must be 0 or 1')
    return value


def role_field(body):
    role = text_field(body, 'role', required=True)
    if role not in ROLES:
        raise RegistryError('Invalid user role')
    return role


def scope_field(body):
    scopes = [s.strip() for s in text_field(body, 'scope', required=True).split(',')]
    if len(scopes) != len(set(scopes)) or not set(scopes) <= SCOPES:
        raise RegistryError('Invalid token scopes')
    return ','.join(scopes)


def expiration(value):
    if value in (None, ''):
        return None
    if not isinstance(value, str):
        raise RegistryError('Invalid expiration')
    try:
        date = datetime.fromisoformat(value)
        # The existing datetime-local field has no timezone. Local development
        # interprets it as UTC; production migration must reconcile old dates.
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    except (ValueError, OverflowError):
        raise RegistryError('Invalid expiration') from None


def legacy_codes(db):
    # Local-only inventory: preserve codes already represented in the Registry.
    # Production must supply the complete, independently audited namespace.
    codes = set(BUILT_IN_PUBLISHERS)
    for row in db.execute('SELECT DISTINCT user_id FROM assets UNION SELECT DISTINCT pub_id FROM assets'):
        if isinstance(row[0], str) and re.fullmatch(r'[A-Za-z0-9_.-]{6}', row[0]):
            codes.add(row[0].upper())
    return sorted(codes)


def provision_account(db, user_id, *, reserve=True):
    existing = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?', (user_id,)).fetchone()
    if existing:
        return existing[0]
    if reserve:
        Accounts.reserve_legacy_codes(db, legacy_codes(db))
    code = Accounts.allocate_account(db)
    db.execute('INSERT INTO ucreg_account_links(account_id,user_id) VALUES (?,?)', (code, user_id))
    return code


def migrate_accounts(db):
    version = db.execute('SELECT version FROM ucreg_schema').fetchone()[0]
    if version == 2:
        return
    if version != 1:
        raise RuntimeError(f'Unsupported UCReg schema: {version}')
    # One transaction: either all tables, reservations and links exist or the
    # original version-1 database remains unchanged. No user rows are replaced.
    Accounts.install_schema(db, legacy_codes(db), LOCAL_MAX_CODES)
    db.execute('''CREATE TABLE ucreg_account_links (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL
    )''')
    for row in db.execute('SELECT id FROM users ORDER BY id').fetchall():
        provision_account(db, row[0], reserve=False)
    db.execute('DROP TABLE ucreg_schema')
    db.execute('CREATE TABLE ucreg_schema (version INTEGER NOT NULL CHECK(version=2))')
    db.execute('INSERT INTO ucreg_schema VALUES (2)')


def account_snapshot(db, user_id):
    row = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?', (user_id,)).fetchone()
    if not row:
        raise RuntimeError('UCReg user has no CinterForge account mapping.')
    return Accounts._snapshot(db, row[0])


class Registry:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise FileNotFoundError(self.path)
        with self.transaction() as db:
            migrate_accounts(db)
            Accounts.migrate_license_schema(db)
            from cf.hosted.federation import migrate
            migrate(db)
            db.execute('''CREATE TABLE IF NOT EXISTS account_recoveries (
                id INTEGER PRIMARY KEY, actor_account TEXT NOT NULL REFERENCES accounts(id),
                target_account TEXT NOT NULL REFERENCES accounts(id), reason TEXT NOT NULL,
                identities_revoked INTEGER NOT NULL, created INTEGER NOT NULL)''')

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

    def login(self, email, password, previous):
        # Verify outside the write transaction; recheck version/hash before
        # creating the new session so a concurrent password reset wins.
        with self.transaction() as db:
            user = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        fallback = 'pbkdf2-sha256:600000:' + '00'*32 + ':' + '00'*32
        valid = verify_password(password, user['password_hash'] if user else fallback)
        if not user or not valid or not user['is_active']:
            raise RegistryError('Invalid credentials', 401)
        token, csrf = secrets.token_hex(32), secrets.token_hex(32)
        now = int(time.time())
        with self.transaction() as db:
            current = db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
            if not current or not current['is_active'] or any(current[k] != user[k] for k in ('password_hash','session_version')):
                raise RegistryError('Account access changed; sign in again', 401)
            db.execute('DELETE FROM sessions WHERE expires<=?', (now,))
            if re.fullmatch(r'[0-9a-f]{64}', previous or ''):
                db.execute('DELETE FROM sessions WHERE digest=?', (digest(previous),))
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',
                       (digest(token), user['id'], current['session_version'], csrf, now+SESSION_AGE))
        return token, csrf, current['role']


def rows(cursor):
    return [dict(row) for row in cursor]


def one(cursor):
    row = cursor.fetchone()
    return dict(row) if row else None


def valid_csrf(expected, supplied):
    return isinstance(supplied, str) and bool(re.fullmatch(r'[0-9a-f]{64}', supplied)) and hmac.compare_digest(expected, supplied)


def session(db, request, roles=None, mutate=False):
    token = request.cookies.get(COOKIE, '')
    if not re.fullmatch(r'[0-9a-f]{64}', token):
        raise RegistryError('Not logged in', 401)
    user = db.execute('''SELECT u.id,u.email,u.role,s.csrf FROM sessions s
        JOIN users u ON u.id=s.user_id WHERE s.digest=? AND s.expires>?
        AND u.is_active=1 AND u.session_version=s.session_version''',
        (digest(token), int(time.time()))).fetchone()
    if not user:
        raise RegistryError('Session expired or account access changed', 401)
    if roles and user['role'] not in roles:
        raise RegistryError('Forbidden', 403)
    if mutate and not valid_csrf(user['csrf'], request.headers.get('X-CSRF-Token','')):
        raise RegistryError('Invalid CSRF token', 403)
    return user


def authorize(db, request, scope, roles=None, mutate=False):
    if 'Authorization' not in request.headers:
        return session(db, request, roles, mutate)
    match = re.fullmatch(r'Bearer ([a-fA-F0-9]{32,64})', request.headers['Authorization'], re.I)
    if not match:
        raise RegistryError('Invalid API token', 401)
    token = db.execute('''SELECT id, scope FROM api_tokens WHERE token_hash=? AND is_active=1
        AND (expires_at IS NULL OR expires_at>CURRENT_TIMESTAMP)''',
        (digest(match[1].lower()),)).fetchone()
    if not token:
        raise RegistryError('Invalid or expired API token', 401)
    if scope not in {value.strip() for value in token['scope'].split(',')}:
        raise RegistryError('Insufficient token scope', 403)
    db.execute('INSERT INTO token_logs(token_id,endpoint,ip) VALUES (?,?,?)',
               (token['id'], request.path, request.remote or ''))
    return token


def search_cards(db, q, *, recent=False):
    if q:
        return rows(db.execute(f'SELECT {CARD_COLUMNS} FROM cards WHERE name LIKE ? OR description LIKE ? ORDER BY name LIMIT 100',
                               (f'%{q}%', f'%{q}%')))
    order = 'id DESC' if recent else 'name'
    return rows(db.execute(f'SELECT {CARD_COLUMNS} FROM cards ORDER BY {order} LIMIT 50'))


def card_fields(body, create):
    fields = {}
    for key in ('name','description','image_url'):
        if create or key in body:
            fields[key] = text_field(body, key, required=key=='name') or (None if key=='image_url' else '')
    return fields


def asset_fields(body, create_record):
    fields = {}
    required = {'uci': 32, 'name': 255, 'type': 4, 'user_id': 64, 'pub_id': 64}
    optional = {'description': 65536, 'image_url': 128, 'card_url': 128, 'language': 5}
    for name, limit in (required | optional).items():
        if create_record or name in body:
            if name in optional and name != 'language' and body.get(name) is None:
                fields[name] = None
            else:
                value = text_field(body, name, required=name in required or name=='language',
                                   default='en' if name=='language' else '', maximum=limit)
                fields[name] = value or None
    if create_record or 'is_active' in body:
        fields['is_active'] = active_field(body)
    if create_record or 'json_blob' in body:
        blob = body.get('json_blob')
        if blob is not None and not isinstance(blob, (str, dict, list)):
            raise RegistryError('Invalid json_blob')
        fields['json_blob'] = json.dumps(blob, ensure_ascii=False) if isinstance(blob, (list, dict)) else blob
    return fields


def asset_batch(db, items, *, csv_input=False):
    result = {'created': 0, 'skipped': 0, 'errors': []}
    for item in items:
        name = item.get('name', '') if isinstance(item, dict) else ''
        try:
            if not isinstance(item, dict):
                raise RegistryError('Asset must be an object')
            if any(not str(item.get(key) or '').strip() for key in ('uci','name','type','user_id','pub_id')):
                result['skipped'] += 1
                continue
            if csv_input:
                item = dict(item)
                item['is_active'] = int(item.get('is_active') or 1)
                item['language'] = item.get('language') or 'en'
                if item.get('json_blob'):
                    blob = item['json_blob']
                    try:
                        decoded = json.loads(blob)
                    except ValueError:
                        decoded = json.loads(base64.b64decode(blob, validate=True))
                    item['json_blob'] = json.dumps(decoded, ensure_ascii=False)
                else:
                    item['json_blob'] = None
            create(db,'assets',asset_fields(item,True))
            result['created'] += 1
        except (RegistryError, ValueError, TypeError, binascii.Error, sqlite3.IntegrityError) as exc:
            result['errors'].append({'name':name, 'uci':item.get('uci','') if isinstance(item,dict) else '',
                                     'error': str(exc) if isinstance(exc,RegistryError) else 'Invalid or conflicting asset'})
    return result


def update(db, table, identifier, fields):
    if not fields:
        raise RegistryError('Nothing to update')
    assignments = ','.join(f'{key}=?' for key in fields)
    return db.execute(f'UPDATE {table} SET {assignments} WHERE id=?', (*fields.values(), identifier)).rowcount


def create(db, table, fields):
    return db.execute(f'INSERT INTO {table} ({",".join(fields)}) VALUES ({",".join("?" for _ in fields)})',
                      tuple(fields.values())).lastrowid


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
        import asyncio
        self.rate(request, 'password', 10, 300)
        body = await body_json(request)
        with self.registry.transaction() as db:
            user = session(db, request, mutate=True)
            old = db.execute('SELECT password_hash,session_version FROM users WHERE id=?', (user['id'],)).fetchone()
        if not await asyncio.to_thread(verify_password, body.get('current_password'), old['password_hash']):
            raise RegistryError('Invalid credentials', 401)
        hashed = await asyncio.to_thread(password_hash, body.get('new_password'))
        with self.registry.transaction() as db:
            actor = session(db, request, mutate=True)
            if actor['id'] != user['id']:
                raise RegistryError('Account changed', 409)
            changed = db.execute('UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=? AND session_version=?', (hashed,user['id'],old['session_version'])).rowcount
            if not changed: raise RegistryError('Account changed', 409)
            db.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
        response = success()
        response.del_cookie(COOKIE, path='/')
        return response

    async def recover_account(self, request):
        # Staff-assisted recovery for invited staging accounts. The operator
        # must independently verify the claimant. No email-based account merge.
        import asyncio
        self.rate(request,'recovery',10,300)
        body = await body_json(request)
        identifier, reason = row_id(body), text_field(body,'reason',required=True,maximum=500)
        with self.registry.transaction() as db:
            actor = session(db,request,{'admin'},True)
            proof = db.execute('SELECT password_hash,session_version FROM users WHERE id=?',(actor['id'],)).fetchone()
        if not await asyncio.to_thread(verify_password,body.get('current_password'),proof['password_hash']):
            raise RegistryError('Confirm administrator password',401)
        hashed = await asyncio.to_thread(password_hash,body.get('new_password'))
        with self.registry.transaction() as db:
            current = session(db,request,{'admin'},True)
            if current['id'] != actor['id'] or db.execute('SELECT session_version FROM users WHERE id=?',(actor['id'],)).fetchone()[0]!=proof['session_version']:
                raise RegistryError('Administrator session changed',409)
            target = db.execute('SELECT l.account_id FROM ucreg_account_links l JOIN users u ON u.id=l.user_id WHERE u.id=? AND u.is_active=1',(identifier,)).fetchone()
            if not target: raise RegistryError('Active user not found',404)
            actor_account = account_snapshot(db,actor['id'])['cinterforge_id']
            db.execute('UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=?',(hashed,identifier))
            db.execute('DELETE FROM sessions WHERE user_id=?',(identifier,))
            db.execute('DELETE FROM federation_flows WHERE user_id=?',(identifier,))
            # Remove all external sign-in credentials, but retain the permanent
            # ID, publisher codes, orders, manual grants, and audit record.
            count = db.execute('DELETE FROM linked_identities WHERE account_id=?',(target[0],)).rowcount
            db.execute('UPDATE credentials SET revoked=1 WHERE account_id=?',(target[0],))
            db.execute('INSERT INTO account_recoveries(actor_account,target_account,reason,identities_revoked,created) VALUES (?,?,?,?,?)',(actor_account,target[0],reason,count,int(time.time())))
        response=success(identities_revoked=count,cinterforge_id=target[0])
        if identifier==actor['id']: response.del_cookie(COOKIE,path='/')
        return response

    async def me(self, request):
        with self.registry.transaction() as db:
            user = dict(session(db, request))
            profile = account_snapshot(db, user['id'])
            # Return session metadata and the canonical account snapshot from
            # one transaction: separate requests can straddle an account switch.
            user.update(profile)
        user['csrf_token'] = user.pop('csrf')
        user['permissions'] = {key: user['role']=='admin' for key in ('manageUsers','manageTokens')}
        return web.json_response(user)

    async def account_me(self, request):
        # Browser session only. A legacy service API token is not an account
        # credential, and a caller cannot supply an account ID or provider claim.
        if 'Authorization' in request.headers:
            raise RegistryError('Account access requires a browser session', 401)
        with self.registry.transaction() as db:
            user = session(db, request)
            return web.json_response(account_snapshot(db, user['id']))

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
            if not valid_csrf(user['csrf'],csrf):
                raise RegistryError('Invalid CSRF token',403)
            db.execute('DELETE FROM sessions WHERE digest=?', (digest(request.cookies[COOKIE]),))
        response = success() if request.content_type == 'application/json' else web.HTTPSeeOther('/admin/login/')
        response.del_cookie(COOKIE, path='/')
        return response

    async def users(self, request):
        body = await body_json(request)
        action = body.get('action')
        with self.registry.transaction() as db:
            # Administrative user mutation via service token is intentionally
            # not enabled until a non-escalating delegation policy is defined.
            if 'Authorization' in request.headers:
                raise RegistryError('User administration requires an administrator session',403)
            session(db, request, {'admin'}, action!='read')
            if action == 'read':
                sql = ('SELECT u.id,u.email,u.role,u.is_active,l.account_id AS cinterforge_id '
                       'FROM users u JOIN ucreg_account_links l ON l.user_id=u.id')
                data = one(db.execute(sql+' WHERE u.id=?',(row_id(body),))) if 'id' in body else rows(db.execute(sql+' ORDER BY u.id DESC'))
                return success(data=data)
            if action == 'create':
                identifier = create(db,'users',{'email':email_field(body),'password_hash':password_hash(body.get('password')),
                                               'role':role_field(body),'is_active':active_field(body)})
                code = provision_account(db, identifier)
                return success(id=identifier, cinterforge_id=code)
            if action not in ('update','delete'):
                raise RegistryError('Invalid action')
            identifier = row_id(body)
            old = db.execute('SELECT * FROM users WHERE id=?',(identifier,)).fetchone()
            if not old:
                raise RegistryError('User not found',404)
            fields = {}
            if action == 'update':
                if 'email' in body: fields['email'] = email_field(body)
                if 'role' in body: fields['role'] = role_field(body)
                if 'is_active' in body: fields['is_active'] = active_field(body)
                if body.get('password'): fields['password_hash'] = password_hash(body['password'])
                if not fields: raise RegistryError('Nothing to update')
            removing_admin = action=='delete' or fields.get('role',old['role'])!='admin' or not fields.get('is_active',old['is_active'])
            if old['role']=='admin' and old['is_active'] and removing_admin and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0] <= 1:
                raise RegistryError('Cannot remove the last active administrator',409)
            if action == 'delete':
                return success(deleted=db.execute('DELETE FROM users WHERE id=?',(identifier,)).rowcount)
            fields['session_version'] = old['session_version']+1
            count = update(db,'users',identifier,fields)
            db.execute('DELETE FROM sessions WHERE user_id=?',(identifier,))
            return success(updated=count)

    async def licenses(self, request):
        body = await body_json(request)
        action = body.get('action')
        if action not in ('read', 'grant', 'revoke'):
            raise RegistryError('Invalid license operation')
        with self.registry.transaction() as db:
            if 'Authorization' in request.headers:
                raise RegistryError('License administration requires an administrator session', 403)
            actor = session(db, request, {'admin'}, action != 'read')
            identifier = row_id(body)
            target = db.execute('SELECT l.account_id, u.is_active FROM users u '
                                'JOIN ucreg_account_links l ON l.user_id=u.id WHERE u.id=?',
                                (identifier,)).fetchone()
            if not target:
                raise RegistryError('User not found', 404)
            account = target['account_id']
            changed = False
            if action != 'read':
                if action == 'grant' and not target['is_active']:
                    raise RegistryError('Cannot grant a license to an inactive user', 409)
                actor_id = account_snapshot(db, actor['id'])['cinterforge_id']
                changed = Accounts.change_manual_grant(db, account, actor_id, body.get('sku'), action, body.get('reason'))
            history = rows(db.execute('SELECT id,sku,granted_by,granted_at,grant_reason,revoked_by,revoked_at,revoke_reason '
                                      'FROM license_grants WHERE account_id=? ORDER BY id DESC', (account,)))
            return success(cinterforge_id=account, changed=changed,
                           products={sku: sorted(caps) for sku, caps in sorted(LICENSE_PRODUCTS.items())},
                           history=history, **Accounts.license_snapshot(db, account))

    async def stats(self, request):
        with self.registry.transaction() as db:
            session(db,request,{'admin','manager'})
            return success(data={key: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                                 for key, table in (('cards','cards'),('users','users'),('tokens','api_tokens'))})

    async def search(self, request):
        self.rate(request,'search',30,60)
        with self.registry.transaction() as db:
            return web.json_response(search_cards(db,text_field(request.query,'q')))

    async def check(self, request):
        self.rate(request,'check',30,60)
        with self.registry.transaction() as db:
            authorize(db,request,'cards:read')
            row = db.execute('SELECT id FROM cards WHERE name=?',(text_field(request.query,'name'),)).fetchone()
            return web.json_response({'exists':True,'id':row[0]} if row else {'exists':False})

    async def cards(self, request):
        body = await body_json(request)
        action = 'create' if request.path.endswith('/add_card.php') else body.get('action')
        if action not in ('read','create','update','delete'):
            raise RegistryError('Invalid action')
        with self.registry.transaction() as db:
            authorize(db,request,'cards:read' if action=='read' else 'cards:write',{'admin','manager'},action!='read')
            if action=='read':
                data = one(db.execute(f'SELECT {CARD_COLUMNS} FROM cards WHERE id=?',(row_id(body),))) if 'id' in body else search_cards(db,text_field(body,'q'),recent=True)
                return success(data=data)
            if action=='create': return success(id=create(db,'cards',card_fields(body,True)))
            identifier = row_id(body)
            if action=='update': return success(updated=update(db,'cards',identifier,card_fields(body,False)))
            return success(deleted=db.execute('DELETE FROM cards WHERE id=?',(identifier,)).rowcount)

    async def tokens(self, request):
        body = await body_json(request)
        action = body.get('action')
        with self.registry.transaction() as db:
            # Do not grant a service token authority to create or modify other
            # tokens until strict delegation and ownership are implemented.
            if 'Authorization' in request.headers:
                raise RegistryError('Token administration requires an administrator session',403)
            session(db,request,{'admin'},action!='read')
            if action=='read':
                sql='SELECT id,name,description,type,owner,scope,is_active,created_at,expires_at FROM api_tokens'
                data=one(db.execute(sql+' WHERE id=?',(row_id(body),))) if 'id' in body else rows(db.execute(sql+' ORDER BY id DESC'))
                return success(data=data)
            if action=='delete':
                # Revoke instead of destroying the ID referenced by audit logs.
                return success(deleted=update(db,'api_tokens',row_id(body),{'is_active':0}))
            if action not in ('create','update'):
                raise RegistryError('Invalid action')
            fields={}
            for field in ('name','description','owner','type','scope','is_active','expires_at'):
                if action=='update' and field not in body and not (field=='expires_at' and 'expires' in body): continue
                if field=='scope': fields[field]=scope_field(body)
                elif field=='is_active': fields[field]=active_field(body)
                elif field=='expires_at': fields[field]=expiration(body.get(field,body.get('expires')))
                else: fields[field]=text_field(body,field,required=field in ('name','type'),default='user' if field=='type' else '')
            if 'type' in fields and fields['type'] not in ('user','product'): raise RegistryError('Invalid token type')
            if action=='update': return success(updated=update(db,'api_tokens',row_id(body),fields))
            raw=secrets.token_hex(32)
            fields['token_hash']=digest(raw)
            return success(id=create(db,'api_tokens',fields),token=raw)

    async def assets(self, request):
        body = await body_json(request)
        action = body.get('action')
        reads = ('get','read','search')
        if action not in (*reads,'create','batch_create','update','delete'):
            raise RegistryError('Invalid action')
        if 'Authorization' not in request.headers:
            raise RegistryError('Authentication required',401)
        with self.registry.transaction() as db:
            authorize(db,request,'assets:read' if action in reads else 'assets:write')
            if action=='get':
                return success(data=one(db.execute('SELECT * FROM assets WHERE id=?',(row_id(body),))))
            if action in ('read','search'):
                filters = {key:text_field(body,key) for key in ('uci','user_id','pub_id','type') if body.get(key) is not None}
                limit, offset = body.get('limit',50), body.get('offset',0)
                if type(limit) is not int or type(offset) is not int or not 1<=limit<=1000 or not 0<=offset<=2**63-1:
                    raise RegistryError('Invalid pagination')
                where = ' WHERE '+' AND '.join(f'{key}=?' for key in filters) if filters else ''
                return success(data=rows(db.execute('SELECT * FROM assets'+where+' ORDER BY id DESC LIMIT ? OFFSET ?',(*filters.values(),limit,offset))))
            if action=='create':
                return success(id=create(db,'assets',asset_fields(body,True)))
            if action=='batch_create':
                items=body.get('assets')
                if not isinstance(items,list) or not 1<=len(items)<=1000:
                    raise RegistryError('1–1000 assets required')
                return success(**asset_batch(db,items))
            identifier=row_id(body)
            if action=='update':
                fields=asset_fields(body,False)
                if not fields: raise RegistryError('Nothing to update')
                fields['updated_at']=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
                return success(updated=update(db,'assets',identifier,fields))
            return success(deleted=db.execute('DELETE FROM assets WHERE id=?',(identifier,)).rowcount)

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
            reader=csv.DictReader(io.StringIO(content.decode('utf-8-sig'),newline=''),strict=True)
            required={'name'} if kind=='cards' else {'uci','name','type','user_id','pub_id'}
            if not reader.fieldnames or not required<=set(reader.fieldnames) or len(reader.fieldnames)!=len(set(reader.fieldnames)):
                raise RegistryError('Invalid CSV header')
            items=list(reader)
        except (UnicodeError,csv.Error) as exc:
            raise RegistryError('Invalid CSV encoding or format') from exc
        finally:
            upload.file.close()
        if len(items)>10000:
            raise RegistryError('CSV row limit exceeded',413)
        with self.registry.transaction() as db:
            authorize(db,request,kind+':write',{'admin','manager'},True)
            if kind=='assets':
                return success(**asset_batch(db,items,csv_input=True))
            result={'created':0,'skipped':0,'errors':[]}
            for item in items:
                try:
                    name=text_field(item,'name')
                    if not name or db.execute('SELECT id FROM cards WHERE name=?',(name,)).fetchone():
                        result['skipped']+=1
                        continue
                    create(db,'cards',card_fields(item,True))
                    result['created']+=1
                except (RegistryError,sqlite3.IntegrityError) as exc:
                    result['errors'].append({'name':item.get('name',''),'error':str(exc) if isinstance(exc,RegistryError) else 'Conflicting card'})
            return success(**result)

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
        federation = Federation(self)
        app.add_routes([
            web.get('/api/v1/auth/providers', federation.providers),
            web.post('/api/v1/auth/start', federation.start),
            web.get('/api/v1/auth/callback/{provider}', federation.callback),
            web.post('/api/v1/auth/password', self.change_password),
            web.post('/api/v1/admin/recovery', self.recover_account),
            web.post('/api/login.php',self.login), web.get('/api/me.php',self.me),
            web.get('/api/v1/accounts/me',self.account_me),
            web.post('/api/v1/admin/licenses',self.licenses),
            web.get('/api/logout.php',self.logout,allow_head=False), web.post('/api/logout.php',self.logout),
            web.post('/api/manage_users.php',self.users), web.get('/api/admin_stats.php',self.stats),
            web.get('/api/search.php',self.search), web.get('/api/check_card.php',self.check),
            web.post('/api/admin.php',self.cards), web.post('/api/add_card.php',self.cards),
            web.post('/api/manage_tokens.php',self.tokens), web.post('/api/assets.php',self.assets),
            web.post('/api/bulk_upload.php',self.bulk), web.route('*','/api',self.unknown_api),
            web.route('*','/api/{path:.*}',self.unknown_api),
            web.get('/{path:.*}',self.static),
        ])
        return app


async def serve_native(database, port=PORT):
    """Private developer-host adapter to the SAME LocalAPI and database.

    The owner sends a per-process grant over its private stdin pipe. No public
    routes, no second account store, and no orphan service after owner exits.
    """
    import asyncio
    import sys
    grant = sys.stdin.readline().strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{48,128}', grant):
        raise RuntimeError('Native account owner proof required')
    api = LocalAPI(Registry(database), None)
    @web.middleware
    async def private(request, handler):
        if not hmac.compare_digest(request.headers.get('X-Cinter-Account-Owner', ''), grant):
            return web.json_response({'error': 'Native account owner required'}, status=403,
                                     headers={'Cache-Control':'no-store'})
        return await handler(request)
    app = api.app()
    app.middlewares.insert(0, private)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', port).start()
        print('CINTER_ACCOUNT_READY', flush=True)
        await asyncio.to_thread(sys.stdin.read)
    finally:
        await runner.cleanup()


def main():
    parser=argparse.ArgumentParser(description='UCReg loopback development service (not for production)')
    sub=parser.add_subparsers(dest='command',required=True)
    init=sub.add_parser('initialize')
    init.add_argument('--database',type=Path,required=True)
    init.add_argument('--email',required=True)
    prepare=sub.add_parser('prepare-local')
    prepare.add_argument('--database',type=Path,required=True)
    serve=sub.add_parser('serve')
    serve.add_argument('--database',type=Path,required=True)
    serve.add_argument('--site',type=Path,required=True,help='Built Hugo public_html directory')
    serve.add_argument('--port',type=int,default=PORT)
    native=sub.add_parser('serve-native')
    native.add_argument('--database',type=Path,required=True)
    native.add_argument('--port',type=int,choices=range(20350,20360),default=PORT)
    args=parser.parse_args()
    if args.command=='serve-native':
        import asyncio
        asyncio.run(serve_native(args.database,args.port))
    elif args.command=='prepare-local':
        Registry.prepare_local(args.database)
    elif args.command=='initialize':
        password=getpass.getpass('Local administrator password: ')
        if password!=getpass.getpass('Confirm password: '): parser.error('Passwords do not match')
        Registry.initialize(args.database,args.email,password)
        print(f'Initialized local UCReg database: {args.database.resolve()}')
    else:
        web.run_app(LocalAPI(Registry(args.database),args.site).app(),host='127.0.0.1',port=args.port,access_log=None)


if __name__=='__main__':
    main()
