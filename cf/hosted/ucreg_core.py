"""Shared UCReg schema, account operations and session policy.

The native HTTP host and the Cloudflare target consume these same functions.
This module has no socket server, event loop or provider transport dependency.
"""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import hmac
import re
import secrets
import time

from cf.hosted.accounts import Accounts, BUILT_IN_PUBLISHERS

PORT = 20350
LOCAL_MAX_CODES = 10
ROLES = frozenset({'admin', 'manager', 'member'})
SCOPES = frozenset({'cards:read', 'cards:write', 'assets:read', 'assets:write',
                    'users:manage', 'tokens:manage'})
COOKIE = 'cinterforge_ucreg_session'
SESSION_AGE = 8 * 60 * 60
FEDERATION_CONFIRM_AGE = 10 * 60
# Legacy users.email is NOT NULL UNIQUE. Provider-only users need an internal
# non-routable identifier, not an asserted email or a fabricated password.
FEDERATED_EMAIL_DOMAIN = "@accounts.invalid"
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


def _password_key(password, salt, rounds, length=32):
    # The shared cryptography dependency implements PBKDF2 on both native and
    # Workers targets, where CPython's OpenSSL-backed hashlib API is absent.
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=length, salt=salt,
                      iterations=rounds).derive(password.encode())


def password_hash(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise RegistryError('Password must contain 12–1024 characters')
    salt = secrets.token_bytes(32)
    key = _password_key(password, salt, 600000)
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
        actual = _password_key(password, salt, rounds, len(expected))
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


def internal_federated_email(email):
    return email.casefold().endswith(FEDERATED_EMAIL_DOMAIN)


def password_signin_available(email, stored):
    return bool(stored) and not internal_federated_email(email)


def email_field(body):
    email = text_field(body, 'email', required=True, maximum=254).lower()
    # Match ordinary email addresses used by the legacy UCReg login.
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9.-]+\.[a-z0-9-]+", email):
        raise RegistryError('Invalid email address')
    if internal_federated_email(email):
        raise RegistryError("Reserved internal account address")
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


def provision_verified_user(db, provider, subject):
    """Called only after provider proof, within the existing account transaction."""
    # Neither provider email nor name is a login credential. A random internal
    # identifier satisfies the old users schema without reserving anyone’s email.
    address = "federated-" + secrets.token_hex(16) + FEDERATED_EMAIL_DOMAIN
    user_id = db.execute("INSERT INTO users(email,password_hash,role,is_active) VALUES (?,?,'member',1)",
                         (address, "")).lastrowid
    account = provision_account(db, user_id)
    db.execute("INSERT INTO linked_identities(provider,subject,account_id) VALUES (?,?,?)",
               (provider, subject, account))
    return db.execute("SELECT id,session_version FROM users WHERE id=?", (user_id,)).fetchone()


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


def valid_csrf(expected, supplied):
    return isinstance(supplied, str) and bool(re.fullmatch(r'[0-9a-f]{64}', supplied)) and hmac.compare_digest(expected, supplied)


def staging_mode(db):
    # Explicitly initialized in the independent staging ledger, never inferred
    # from the request hostname, headers or the existence of an HTTPS origin.
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='staging_grants'").fetchone() is not None


def production_mode(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_account_policy'").fetchone() is not None


def grant_invited_production_access(db, user_id):
    if production_mode(db):
        db.execute('INSERT INTO staging_grants(user_id) VALUES (?)', (user_id,))


def redeem_enrollment_invitation(db, invitation_digest):
    # Called inside the account-creation transaction by both signup methods.
    # A failed creation must roll back consumption; a successful one is single-use.
    if not invitation_digest or not db.execute(
            'DELETE FROM staging_invitations WHERE code_digest=? AND expires>?',
            (invitation_digest, int(time.time()))).rowcount:
        raise RegistryError('A valid CinterForge invitation is required for a new account',403)


def has_staging_access(db, user_id):
    if not staging_mode(db):
        return True
    return db.execute("""SELECT 1 FROM users u WHERE u.id=? AND u.is_active=1
        AND (u.role='admin' OR EXISTS(SELECT 1 FROM staging_grants g WHERE g.user_id=u.id))""", (user_id,)).fetchone() is not None


def require_staging_access(db, user_id):
    if not has_staging_access(db, user_id):
        raise RegistryError('Staging access has not been granted', 403)


def session(db, request, roles=None, mutate=False, *, allow_pending=False):
    token = request.cookies.get(COOKIE, '')
    if not re.fullmatch(r'[0-9a-f]{64}', token):
        raise RegistryError('Not logged in', 401)
    return session_by_digest(db,digest(token),roles,mutate,request.headers if mutate else None, allow_pending=allow_pending)


def session_by_digest(db, token_digest, roles=None, mutate=False, headers=None, *, allow_pending=False):
    """Recheck an already authenticated server-side session reference."""
    if not isinstance(token_digest,str) or not re.fullmatch(r'[0-9a-f]{64}',token_digest):
        raise RegistryError('Not logged in',401)
    user = db.execute('''SELECT u.id,u.email,u.role,s.csrf,s.federation_confirmed_at FROM sessions s
        JOIN users u ON u.id=s.user_id WHERE s.digest=? AND s.expires>?
        AND u.is_active=1 AND u.session_version=s.session_version''',
        (token_digest, int(time.time()))).fetchone()
    if not user:
        raise RegistryError('Session expired or account access changed', 401)
    if not allow_pending:
        require_staging_access(db, user['id'])
    if roles and user['role'] not in roles:
        raise RegistryError('Forbidden', 403)
    if mutate and not valid_csrf(user['csrf'], (headers or {}).get('X-CSRF-Token','')):
        raise RegistryError('Invalid CSRF token', 403)
    return user


def federation_confirmation_recent(confirmed_at, now=None):
    now = int(time.time()) if now is None else now
    return type(confirmed_at) is int and 0 <= now-confirmed_at < FEDERATION_CONFIRM_AGE


def issue_session(db, token, user_id, version, csrf, *, allow_pending=False):
    if not allow_pending:
        require_staging_access(db, user_id)
    now = int(time.time())
    db.execute('INSERT INTO sessions(digest,user_id,session_version,csrf,expires,federation_confirmed_at) VALUES (?,?,?,?,?,?)',
               (digest(token), user_id, version, csrf, now+SESSION_AGE, now))


def migrate_session_confirmation(db):
    if 'federation_confirmed_at' not in {row[1] for row in db.execute('PRAGMA table_info(sessions)')}:
        # Existing sessions remain valid, but cannot claim recent authentication.
        db.execute('ALTER TABLE sessions ADD COLUMN federation_confirmed_at INTEGER NOT NULL DEFAULT 0')


def migrate(db):
    migrate_session_confirmation(db)
    Accounts.migrate_identity_schema(db)
    db.execute('''CREATE TABLE IF NOT EXISTS federation_flows (
        state TEXT PRIMARY KEY, browser TEXT NOT NULL, provider TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        session_digest TEXT, verifier TEXT NOT NULL, expires INTEGER NOT NULL)''')
    if 'resource' not in {row[1] for row in db.execute('PRAGMA table_info(federation_flows)')}:
        db.execute("ALTER TABLE federation_flows ADD COLUMN resource TEXT NOT NULL DEFAULT ''")


