"""Transactional account, publisher namespace and entitlement authority.

The public CinterForge ID is not an authentication credential. All mutations
receive the account resolved by the server, never a client-asserted owner ID.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import re
import secrets
import sqlite3
import string
import time
import unicodedata
from pathlib import Path


PROVIDERS = frozenset({'steam', 'microsoft', 'apple', 'google', 'discord', 'cloudflare'})
CODE = re.compile(r'[A-Z][A-Z0-9]{5}\Z')
CREDENTIAL = re.compile(r'[0-9a-f]{64}\Z')
RESERVED_NAMES = frozenset({'admin', 'administrator', 'system', 'support', 'cinterforge', 'ucreg'})
# Existing built-in Identifire publishers are never available for new accounts.
BUILT_IN_PUBLISHERS = frozenset({'WIZCST', 'POKEMN', 'KONAMI'})


class AccountError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def publisher_code(value: str) -> str:
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise AccountError('Publisher code must be six uppercase ASCII letters/digits, starting with a letter.')
    return value


def normalized_name(value: str) -> tuple[str, str]:
    if not isinstance(value, str):
        raise AccountError('Display name must be text.')
    name = unicodedata.normalize('NFKC', value).strip()
    if not 1 <= len(name) <= 64 or not any(c.isalnum() for c in name):
        raise AccountError('Display name must contain 1–64 characters including a letter or number.')
    if any(not (c.isalnum() or c in " ._-' ") for c in name):
        raise AccountError('Display name contains unsupported characters.')
    key = ' '.join(name.split()).casefold()
    if key in RESERVED_NAMES:
        raise AccountError('This display name is reserved.', 409)
    return name, key


def credential_hash(token: str) -> str:
    if not isinstance(token, str) or not CREDENTIAL.fullmatch(token):
        raise AccountError('A valid account credential is required.', 401)
    return hashlib.sha256(token.encode('ascii')).hexdigest()


# Commercial SKU expansion matches the existing WebApp Store and native test
# entitlement contract. Historical capability names remain accepted for paid
# orders only; administrators grant canonical products.
CAPABILITIES = frozenset({'code', 'publisher', 'voxel', 'media', 'identifire', 'vault'})
LICENSE_PRODUCTS = {sku: frozenset({sku}) for sku in CAPABILITIES}
LICENSE_PRODUCTS.update({
    'developer': frozenset({'code', 'publisher'}),
    'designer': frozenset({'voxel', 'media'}),
    'collectors': frozenset({'identifire', 'vault'}),
    'studio': CAPABILITIES,
})
LEGACY_LICENSE_SKUS = {'code-editor': 'code', 'converter': 'media'}
GRANT_SCHEMA = """
CREATE TABLE license_grants (
    id INTEGER PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    sku TEXT NOT NULL,
    granted_by TEXT NOT NULL REFERENCES accounts(id),
    granted_at INTEGER NOT NULL,
    grant_reason TEXT NOT NULL,
    revoked_by TEXT REFERENCES accounts(id),
    revoked_at INTEGER,
    revoke_reason TEXT,
    CHECK ((revoked_at IS NULL AND revoked_by IS NULL AND revoke_reason IS NULL) OR
           (revoked_at IS NOT NULL AND revoked_by IS NOT NULL AND revoke_reason IS NOT NULL))
);
CREATE UNIQUE INDEX license_grants_active ON license_grants(account_id, sku) WHERE revoked_at IS NULL;
"""

SCHEMA = """
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE accounts (
    id TEXT PRIMARY KEY, active_code TEXT NOT NULL,
    free_used INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL
);
CREATE TABLE credentials (
    digest TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE linked_identities (
    provider TEXT NOT NULL, subject TEXT NOT NULL,
    account_id TEXT NOT NULL REFERENCES accounts(id),
    PRIMARY KEY(provider, subject)
);
CREATE TABLE orders (
    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
    sku TEXT NOT NULL, price_id TEXT NOT NULL, kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', session_id TEXT UNIQUE,
    payment_intent TEXT UNIQUE, created INTEGER NOT NULL,
    UNIQUE(account_id, id)
);
CREATE TABLE publisher_codes (
    code TEXT PRIMARY KEY COLLATE NOCASE,
    account_id TEXT REFERENCES accounts(id),
    display_name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    order_id TEXT UNIQUE REFERENCES orders(id), created INTEGER NOT NULL
);
CREATE TABLE names (
    normalized TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
    display_name TEXT NOT NULL
);
CREATE TABLE name_history (
    sequence INTEGER PRIMARY KEY, code TEXT NOT NULL REFERENCES publisher_codes(code),
    display_name TEXT NOT NULL, changed INTEGER NOT NULL
);
CREATE TABLE stripe_events (id TEXT PRIMARY KEY, received INTEGER NOT NULL);
"""


class Accounts:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise RuntimeError(f'Account database not initialized: {self.path}')
        with self.transaction() as db:
            self.migrate_license_schema(db)
            self.migrate_identity_schema(db)

    @classmethod
    def initialize(cls, path: Path, reserved_codes: list[str], max_codes: int) -> Accounts:
        """Explicit one-time initialization from an operator-audited inventory."""
        cls.validate_inventory(reserved_codes, max_codes)
        path = Path(path).resolve()
        if path.exists():
            raise FileExistsError(path)
        # Exclusive creation; protect credentials/order data on the host.
        import os
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        db = sqlite3.connect(path)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            cls.install_schema(db, reserved_codes, max_codes)
            db.commit()
        except BaseException:
            db.rollback()
            db.close()
            path.unlink()
            raise
        finally:
            db.close()
        return cls(path)

    @staticmethod
    def validate_inventory(reserved_codes, max_codes):
        if type(max_codes) is not int or max_codes < 2:
            raise ValueError('max_codes must include default and at least one custom code.')
        if not isinstance(reserved_codes, list) or any(
            not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{6}', code)
            for code in reserved_codes
        ):
            raise ValueError('Reserved inventory must contain exact six-character legacy codes.')
        if not BUILT_IN_PUBLISHERS.issubset({code.upper() for code in reserved_codes}):
            raise ValueError('Reservation inventory must include WIZCST, POKEMN and KONAMI.')

    @classmethod
    def install_schema(cls, db, reserved_codes, max_codes):
        """Install the account tables inside the caller's write transaction.

        Do not use executescript here: sqlite3 implicitly commits the caller's
        transaction before executing a script. All schema statements are static.
        """
        if not db.in_transaction:
            raise RuntimeError('Account schema installation requires a transaction.')
        cls.validate_inventory(reserved_codes, max_codes)
        for statement in SCHEMA.split(';'):
            if statement.strip():
                db.execute(statement)
        db.executemany('INSERT INTO settings VALUES (?, ?)', [
            ('schema_version', '1'), ('max_codes', str(max_codes)),
        ])
        cls.reserve_legacy_codes(db, reserved_codes)
        cls.migrate_license_schema(db)
        cls.migrate_identity_schema(db)

    @staticmethod
    def migrate_license_schema(db):
        if not db.in_transaction:
            raise RuntimeError('License migration requires a transaction.')
        version = db.execute("SELECT value FROM settings WHERE name='schema_version'").fetchone()
        if version and version[0] == '2':
            return
        if not version or version[0] != '1':
            raise RuntimeError('Unsupported hosted account schema version.')
        for statement in GRANT_SCHEMA.split(';'):
            if statement.strip():
                db.execute(statement)
        db.execute("UPDATE settings SET value='2' WHERE name='schema_version'")

    @staticmethod
    def migrate_identity_schema(db):
        """Add private display metadata and explicitly consented Comms grant without replacing any identity or account."""
        columns = {row[1] for row in db.execute('PRAGMA table_info(linked_identities)')}
        for name in ('profile_name', 'profile_email', 'discord_grant'):
            if name not in columns:
                db.execute("ALTER TABLE linked_identities ADD COLUMN " + name + " TEXT NOT NULL DEFAULT ''")
        if 'minecraft_profile' not in {row[1] for row in db.execute('PRAGMA table_info(accounts)')}:
            # Separately consented game profile; not a login identity or entitlement.
            db.execute("ALTER TABLE accounts ADD COLUMN minecraft_profile TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def license_snapshot(db, account):
        if not db.execute('SELECT 1 FROM accounts WHERE id=?', (account,)).fetchone():
            raise AccountError('Account not found.', 404)
        manual = {r[0] for r in db.execute(
            'SELECT sku FROM license_grants WHERE account_id=? AND revoked_at IS NULL', (account,))}
        paid = {LEGACY_LICENSE_SKUS.get(r[0], r[0]) for r in db.execute(
            "SELECT sku FROM orders WHERE account_id=? AND kind='license' AND status='paid'", (account,))}
        grants = manual | paid
        effective = set().union(*(LICENSE_PRODUCTS.get(sku, frozenset()) for sku in grants))
        owned = set(grants) | effective
        if 'studio' in grants:
            owned.update(('developer', 'designer', 'collectors'))
        return {'granted_skus': sorted(grants), 'manual_skus': sorted(manual),
                'paid_skus': sorted(paid), 'owned_skus': sorted(owned),
                'entitlements': sorted(effective)}

    @classmethod
    def require_entitlement(cls, db, account, capability):
        if capability not in CAPABILITIES:
            raise ValueError('Unknown protected capability: ' + str(capability))
        if capability not in cls.license_snapshot(db, account)['entitlements']:
            raise AccountError('Entitlement required: ' + capability, 403)

    @classmethod
    def change_manual_grant(cls, db, account, actor, sku, action, reason):
        # Caller resolves authenticated administrator and subject inside this
        # same transaction. No API allows a caller to assert its own actor.
        if not db.in_transaction:
            raise RuntimeError('License changes require a transaction.')
        if not isinstance(sku, str) or sku not in LICENSE_PRODUCTS or action not in ('grant', 'revoke'):
            raise AccountError('Unknown license product or operation.')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise AccountError('A grant/revocation reason of 1–500 characters is required.')
        reason = reason.strip()
        cls.license_snapshot(db, account)
        existing = db.execute('SELECT id FROM license_grants WHERE account_id=? AND sku=? AND revoked_at IS NULL',
                              (account, sku)).fetchone()
        now = int(time.time())
        if action == 'grant' and not existing:
            db.execute('INSERT INTO license_grants(account_id,sku,granted_by,granted_at,grant_reason) VALUES (?,?,?,?,?)',
                       (account, sku, actor, now, reason))
            return True
        if action == 'revoke' and existing:
            db.execute('UPDATE license_grants SET revoked_by=?,revoked_at=?,revoke_reason=? WHERE id=?',
                       (actor, now, reason, existing[0]))
            return True
        return False

    @staticmethod
    def reserve_legacy_codes(db, codes):
        if not db.in_transaction:
            raise RuntimeError('Code reservation requires a transaction.')
        if any(not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{6}', code) for code in codes):
            raise ValueError('Invalid legacy code inventory.')
        db.executemany(
            'INSERT INTO publisher_codes(code, display_name, created) VALUES (?, ?, ?) '
            'ON CONFLICT(code) DO NOTHING',
            [(code, '', int(time.time())) for code in sorted({c.upper() for c in codes})],
        )

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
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

    def enroll(self, token: str) -> dict:
        """Client persists 256 random bits before enrollment; repeat is idempotent."""
        digest = credential_hash(token)
        with self.transaction() as db:
            existing = db.execute('SELECT account_id, revoked FROM credentials WHERE digest=?', (digest,)).fetchone()
            if existing:
                if existing['revoked']:
                    raise AccountError('Account credential revoked.', 401)
                return self._snapshot(db, existing['account_id'])
            code = self.allocate_account(db)
            db.execute('INSERT INTO credentials(digest, account_id) VALUES (?, ?)', (digest, code))
            return self._snapshot(db, code)

    @classmethod
    def allocate_account(cls, db):
        """Internal allocation in an existing write transaction; no credentials issued."""
        if not db.in_transaction:
            raise RuntimeError('Account allocation requires a transaction.')
        # Numeric-leading codes are excluded to avoid the legacy Steam
        # base62 encoding of unsigned 32-bit account numbers.
        for _ in range(128):
            code = secrets.choice(string.ascii_uppercase) + ''.join(
                secrets.choice(string.ascii_uppercase + string.digits) for _ in range(5)
            )
            if not cls._code_taken(db, code):
                break
        else:
            raise RuntimeError('Unable to allocate a unique CinterForge ID.')
        db.execute('INSERT INTO accounts(id, active_code, created) VALUES (?, ?, ?)',
                   (code, code, int(time.time())))
        cls._insert_code(db, code, code, None)
        return code

    def authenticate(self, token: str) -> str:
        with self.transaction() as db:
            row = db.execute(
                'SELECT account_id FROM credentials WHERE digest=? AND revoked=0', (credential_hash(token),)
            ).fetchone()
            if not row:
                raise AccountError('Unknown or revoked account credential.', 401)
            return row[0]

    def snapshot(self, account: str) -> dict:
        with self.transaction() as db:
            return self._snapshot(db, account)

    @staticmethod
    def _registered(db, account):
        return bool(db.execute('SELECT 1 FROM linked_identities WHERE account_id=?', (account,)).fetchone())

    def require_registered(self, db, account):
        if not self._registered(db, account):
            raise AccountError('Connect a verified identity before using this capability.', 403)

    def bind_verified_identity(self, account: str, provider: str, subject: str) -> None:
        """Internal only: caller MUST have verified provider proof and link intent.

        Never expose this method as a client-supplied provider/subject route.
        """
        self._validate_identity(provider, subject)
        with self.transaction() as db:
            previous = db.execute(
                'SELECT account_id FROM linked_identities WHERE provider=? AND subject=?', (provider, subject)
            ).fetchone()
            if previous and previous[0] != account:
                raise AccountError('Identity is already linked to another account.', 409)
            if not previous:
                db.execute('INSERT INTO linked_identities(provider,subject,account_id) VALUES (?, ?, ?)', (provider, subject, account))

    @staticmethod
    def _validate_identity(provider: str, subject: str) -> None:
        if (not isinstance(provider, str) or provider not in PROVIDERS
                or not isinstance(subject, str) or not subject or len(subject) > 512):
            raise AccountError('Invalid verified identity.')

    def sign_in_verified_identity(self, provider: str, subject: str,
                                  device_token: str) -> dict:
        """Issue a credential for an existing federated account on another device.

        Internal only: a trusted callback must verify the provider proof and
        bind the sign-in intent to this particular device credential. Never
        accept a raw provider/subject claim over HTTP. An already-enrolled
        credential is not transferred between accounts; account switching or
        anonymous-account consolidation requires a separate explicit flow.
        """
        self._validate_identity(provider, subject)
        digest = credential_hash(device_token)
        with self.transaction() as db:
            identity = db.execute(
                'SELECT account_id FROM linked_identities WHERE provider=? AND subject=?',
                (provider, subject),
            ).fetchone()
            if not identity:
                raise AccountError('Verified identity is not linked to a CinterForge account.', 404)
            account = identity['account_id']
            credential = db.execute(
                'SELECT account_id, revoked FROM credentials WHERE digest=?', (digest,),
            ).fetchone()
            if credential:
                if credential['revoked']:
                    raise AccountError('Account credential revoked.', 401)
                if credential['account_id'] != account:
                    raise AccountError('Device credential belongs to another account.', 409)
            else:
                db.execute('INSERT INTO credentials(digest, account_id) VALUES (?, ?)',
                           (digest, account))
            return self._snapshot(db, account)

    @staticmethod
    def _code_taken(db, code):
        return bool(db.execute('SELECT 1 FROM publisher_codes WHERE code=?', (code,)).fetchone() or
                    db.execute('SELECT 1 FROM names WHERE normalized=?', (code.casefold(),)).fetchone())

    @staticmethod
    def _insert_code(db, account, code, order):
        now = int(time.time())
        db.execute('INSERT INTO publisher_codes(code, account_id, display_name, order_id, created) VALUES (?, ?, ?, ?, ?)',
                   (code, account, code, order, now))
        db.execute('INSERT INTO names VALUES (?, ?, ?)', (code.casefold(), account, code))
        db.execute('INSERT INTO name_history(code, display_name, changed) VALUES (?, ?, ?)', (code, code, now))

    def register_code(self, account: str, code: str) -> dict:
        code = publisher_code(code)
        with self.transaction() as db:
            self.require_registered(db, account)
            current = db.execute('SELECT free_used FROM accounts WHERE id=?', (account,)).fetchone()
            if self._code_taken(db, code):
                raise AccountError('Publisher code is unavailable.', 409)
            count = db.execute('SELECT count(*) FROM publisher_codes WHERE account_id=?', (account,)).fetchone()[0]
            cap = int(db.execute("SELECT value FROM settings WHERE name='max_codes'").fetchone()[0])
            if count >= cap:
                raise AccountError('Publisher-code limit reached.', 409)
            order = None
            if current[0]:
                paid = db.execute("""
                    SELECT id FROM orders WHERE account_id=? AND kind='publisher_code' AND status='paid'
                    AND NOT EXISTS (SELECT 1 FROM publisher_codes WHERE order_id=orders.id)
                    ORDER BY created, id LIMIT 1
                """, (account,)).fetchone()
                if not paid:
                    raise AccountError('Purchase an additional publisher-code entitlement.', 402)
                order = paid[0]
            self._insert_code(db, account, code, order)
            db.execute('UPDATE accounts SET free_used=1, active_code=? WHERE id=?', (code, account))
            return self._snapshot(db, account)

    def select_code(self, account: str, code: str) -> dict:
        code = publisher_code(code)
        with self.transaction() as db:
            if not db.execute("""
                SELECT 1 FROM publisher_codes p LEFT JOIN orders o ON o.id=p.order_id
                WHERE p.code=? AND p.account_id=? AND (p.order_id IS NULL OR o.status='paid')
            """, (code, account)).fetchone():
                raise AccountError('Publisher code is not available to this account.', 403)
            db.execute('UPDATE accounts SET active_code=? WHERE id=?', (code, account))
            return self._snapshot(db, account)

    def edit_profile(self, account: str, name: str, description: str) -> dict:
        name, key = normalized_name(name)
        if not isinstance(description, str) or len(description) > 4000:
            raise AccountError('Description must be text of at most 4000 characters.')
        with self.transaction() as db:
            self.require_registered(db, account)
            owner = db.execute('SELECT account_id FROM names WHERE normalized=?', (key,)).fetchone()
            code_owner = db.execute('SELECT account_id FROM publisher_codes WHERE code=?', (name,)).fetchone()
            if (owner and owner[0] != account) or (code_owner and code_owner[0] != account):
                raise AccountError('Display name is unavailable.', 409)
            active = db.execute('SELECT active_code FROM accounts WHERE id=?', (account,)).fetchone()[0]
            old = db.execute('SELECT display_name FROM publisher_codes WHERE code=?', (active,)).fetchone()[0]
            db.execute('INSERT INTO names VALUES (?, ?, ?) ON CONFLICT(normalized) DO UPDATE SET display_name=excluded.display_name',
                       (key, account, name))
            db.execute('UPDATE publisher_codes SET display_name=?, description=? WHERE code=?', (name, description, active))
            if old != name:
                db.execute('INSERT INTO name_history(code, display_name, changed) VALUES (?, ?, ?)',
                           (active, name, int(time.time())))
            return self._snapshot(db, account)

    @staticmethod
    def identity_reference(provider, subject):
        return subject if provider == 'steam' else hashlib.sha256((provider+'\0'+subject).encode()).hexdigest()[:12]

    @staticmethod
    def _snapshot(db, account):
        row = db.execute('SELECT * FROM accounts WHERE id=?', (account,)).fetchone()
        if not row:
            raise AccountError('Account not found.', 404)
        codes = [dict(r) for r in db.execute("""
            SELECT p.code, p.display_name, p.description,
                   CASE WHEN p.order_id IS NULL OR o.status='paid' THEN 1 ELSE 0 END AS available
            FROM publisher_codes p LEFT JOIN orders o ON o.id=p.order_id
            WHERE p.account_id=? ORDER BY p.created, p.code
        """, (account,))]
        identities = []
        for identity in db.execute("SELECT provider,subject,profile_name,profile_email FROM linked_identities WHERE account_id=? ORDER BY provider,subject", (account,)):
            provider, subject, name, email = (identity[i] for i in range(4))
            # An opaque subject is not a username. Use a stable display reference
            # for old/missing profiles; Steam's public ID is itself useful.
            reference = Accounts.identity_reference(provider, subject)
            identities.append({'provider': provider, 'reference': reference, 'name': name, 'email': email})
        providers = sorted({identity['provider'] for identity in identities})
        credits = db.execute("""
            SELECT count(*) FROM orders WHERE account_id=? AND kind='publisher_code' AND status='paid'
            AND NOT EXISTS (SELECT 1 FROM publisher_codes WHERE order_id=orders.id)
        """, (account,)).fetchone()[0]
        return {'cinterforge_id': account, 'active_publisher_code': row['active_code'],
                'registered': bool(providers), 'connected_providers': providers, 'connected_identities': identities, 'publisher_codes': codes,
                **({'minecraft_profile': json.loads(row['minecraft_profile'])} if row['minecraft_profile'] else {}),
                'free_code_available': not bool(row['free_used']), 'publisher_code_credits': credits,
                'max_codes': int(db.execute("SELECT value FROM settings WHERE name='max_codes'").fetchone()[0]),
                **Accounts.license_snapshot(db, account)}

    def order(self, account: str, order_id: str) -> dict:
        with self.transaction() as db:
            row = db.execute('SELECT id, sku, kind, status FROM orders WHERE id=? AND account_id=?',
                             (order_id, account)).fetchone()
            if not row:
                raise AccountError('Order not found.', 404)
            return dict(row)

    def public_publisher(self, code: str) -> dict:
        with self.transaction() as db:
            row = db.execute('SELECT code, display_name, description FROM publisher_codes WHERE code=? AND account_id IS NOT NULL', (code,)).fetchone()
            if not row:
                raise AccountError('Publisher not found.', 404)
            # Do not expose private account IDs or connected provider subjects.
            return dict(row)
