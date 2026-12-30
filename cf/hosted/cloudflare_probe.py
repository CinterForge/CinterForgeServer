"""Disposable Cloudflare compatibility contract. No production routes or data.

Use the existing UCReg schema, migrations and account methods, not copies.
Each callback is synchronous and runs within a single storage transaction.
"""
from __future__ import annotations

import re
import secrets
import time
from types import SimpleNamespace

from cf.hosted.accounts import Accounts, BUILT_IN_PUBLISHERS
from cf.hosted.ucreg_core import (COOKIE, SCHEMA, RegistryError, account_snapshot, migrate,
                             digest, migrate_accounts, password_hash, session,
                             verify_password)


class ProbeRollback(Exception):
    pass


def require(condition, message):
    if not condition:
        raise RuntimeError('Cloudflare compatibility: ' + message)


def must_rollback(transaction, callback):
    reached = False

    def fail(db):
        nonlocal reached
        callback(db)
        reached = True
        raise ProbeRollback('Intentional test rollback')

    try:
        transaction(fail)
    except Exception as exc:
        require(reached and 'Intentional test rollback' in str(exc),
                'transaction failed for a reason other than deliberate rollback')
    else:
        raise RuntimeError('Cloudflare compatibility: transaction swallowed exception')


def initialize(transaction):
    """Create only synthetic records in a new isolated test database."""
    token = secrets.token_hex(32)
    csrf = secrets.token_hex(32)

    def seed(db):
        for statement in SCHEMA.split(';'):
            if statement.strip():
                db.execute(statement)
        db.executemany('INSERT INTO users(email,password_hash,role) VALUES (?,?,?)', [
            ('admin@example.test', 'disabled-fixture', 'admin'),
            ('member@example.test', 'disabled-fixture', 'member'),
        ])
        migrate_accounts(db)
        Accounts.migrate_license_schema(db)
        migrate(db)
        admin = account_snapshot(db, 1)['cinterforge_id']
        member = account_snapshot(db, 2)['cinterforge_id']
        require(admin != member and all(re.fullmatch('[A-Z][A-Z0-9]{5}', x)
                    for x in (admin, member)), 'account ID allocation')
        require(not {admin, member} & BUILT_IN_PUBLISHERS, 'reserved publisher allocation')
        Accounts.change_manual_grant(db, member, admin, 'developer', 'grant', 'fixture')
        Accounts.change_manual_grant(db, member, admin, 'code', 'grant', 'fixture')
        Accounts.change_manual_grant(db, member, admin, 'developer', 'revoke', 'fixture')
        require(Accounts.license_snapshot(db, member)['entitlements'] == ['code'], 'overlapping grants')
        db.execute('INSERT INTO sessions(digest,user_id,session_version,csrf,expires) VALUES (?,?,?,?,?)',
                   (digest(token), 2, 0, csrf, int(time.time()) + 3600))
        request = SimpleNamespace(cookies={COOKIE: token}, headers={'X-CSRF-Token': csrf})
        require(session(db, request, mutate=True)['id'] == 2, 'session lookup and CSRF')
        db.execute('UPDATE users SET session_version=session_version+1 WHERE id=2')
        try:
            session(db, request)
        except RegistryError as exc:
            require(exc.status == 401, 'session invalidation status')
        else:
            raise RuntimeError('Cloudflare compatibility: revoked session survived')
        return member

    member = transaction(seed)
    must_rollback(transaction, lambda db: db.execute('UPDATE users SET is_active=0 WHERE id=2'))

    def require_constraint(statement, parameters, label, error_fragment):
        reached = False

        def invalid(db):
            nonlocal reached
            db.execute('UPDATE users SET is_active=0 WHERE id=2')
            reached = True
            db.execute(statement, parameters)

        try:
            transaction(invalid)
        except Exception as exc:
            require(reached and error_fragment in str(exc).upper(),
                    label + ' transaction failed without the expected constraint error')
        else:
            raise RuntimeError('Cloudflare compatibility: ' + label + ' constraint not enforced')

    require_constraint('INSERT INTO sessions(digest,user_id,session_version,csrf,expires) VALUES (?,?,?,?,?)',
                       ('invalid', 9999, 0, 'invalid', 0), 'foreign key', 'FOREIGN KEY')
    require_constraint('INSERT INTO accounts(id,active_code,created) VALUES (?,?,?)',
                       (member, member, 0), 'unique account ID', 'UNIQUE')
    require(transaction(check_persisted) == member, 'transaction rollback or committed state')
    return member


def check_persisted(db):
    """Called again after stopping and restarting the local Workers runtime."""
    row = db.execute('SELECT is_active,session_version FROM users WHERE id=2').fetchone()
    require(row is not None and row[0] == 1 and row['session_version'] == 1,
            'rollback or persisted session version')
    require(db.execute('SELECT count(*) FROM sessions').fetchone()[0] == 1, 'session row count')
    snapshot = account_snapshot(db, 2)
    require(snapshot['entitlements'] == ['code'], 'persisted grants')
    return snapshot['cinterforge_id']


def check_crypto():
    """Exercise the actual password verifier and dependencies, not a mock."""
    import bcrypt
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    password = 'synthetic compatibility password é'
    hashed = password_hash(password)
    require(verify_password(password, hashed) and not verify_password('wrong', hashed), 'PBKDF2')
    # Independent CPython hashlib reference vectors (UTF-8, salt bytes 0–31).
    # The Worker must verify previously stored hashes, not merely agree with
    # its own newly generated hashes. No hashlib.pbkdf2_hmac call in the target.
    salt = bytes(range(32)).hex()
    modern = '3151ba67213c2820978f001fc76827ecb52ab88b31309f0b15f3d3bfd6a8ce01'
    legacy = ('236e126f5f2e997c8b485b8d9b24945f6a45132da8405471504609c7708702b4'
              '1fb1975a317bdca19c18b26d753fe3870e7699f5c75dcb44ee9030e65eac1c9f')
    for stored in (f'pbkdf2-sha256:600000:{salt}:{modern}',
                   *(f'pbkdf2:{salt}:{legacy[:length * 2]}' for length in (16, 32, 64))):
        require(verify_password(password, stored) and not verify_password('wrong', stored),
                'existing PBKDF2 hash interoperability')
    # Exercise a realistic imported bcrypt cost, not only the minimum cost.
    # This checks the existing PHP first-72-byte behavior, including bcrypt 5
    # implementations that reject input longer than 72 bytes.
    legacy_password = 'é' * 40
    legacy = bcrypt.hashpw(legacy_password.encode()[:72], bcrypt.gensalt(rounds=12)).decode().replace('$2b$', '$2y$')
    require(verify_password(legacy_password, 'bcrypt:' + legacy) and
            not verify_password('wrong', legacy), 'bcrypt cost 12 and legacy byte truncation')
    require(not verify_password(password, 'bcrypt:invalid') and
            not verify_password(password, 'pbkdf2-sha256:1:00:00'), 'malformed password hashes')
    # The very same signer must work in the target's pinned Python/WASM
    # crypto closure, not only in CPython. The private key is disposable.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cf.hosted.federation import AppleSigner, APPLE_ISSUER
    signing_key = ec.generate_private_key(ec.SECP256R1())
    pem = signing_key.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode('ascii')
    signer = AppleSigner('io.example.fixture','TESTTEAM12','TESTKEY123',pem)
    signed = signer.client_secret()
    claims = jwt.decode(signed,signing_key.public_key(),algorithms=['ES256'],audience=APPLE_ISSUER,
                        issuer='TESTTEAM12')
    require(jwt.get_unverified_header(signed)['kid']=='TESTKEY123' and
            claims['sub']=='io.example.fixture' and claims['exp']-claims['iat']==300,
            'Apple ES256 client secret signing and key import')
    # Real RSA signature, JWK import and claims using the API used by Apple.
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.PyJWK.from_json(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())).key
    now = int(time.time())
    claims = {'sub': 'fixture', 'aud': 'fixture', 'iss': 'https://appleid.apple.com',
              'iat': now, 'exp': now + 60, 'nonce': 'fixture'}
    encoded = jwt.encode(claims, key, algorithm='RS256')

    def decode(token, audience='fixture', issuer=claims['iss']):
        return jwt.decode(token, jwk, algorithms=['RS256'], audience=audience,
                          issuer=issuer, options={'require': ['exp', 'iat', 'sub', 'nonce']})

    require(decode(encoded) == claims, 'RSA/JWK/JWT claims')

    def rejected(label, expected, operation):
        try:
            operation()
        except expected:
            return
        raise RuntimeError('Cloudflare compatibility: invalid JWT accepted (' + label + ')')

    rejected('audience', jwt.InvalidAudienceError, lambda: decode(encoded, audience='wrong'))
    rejected('issuer', jwt.InvalidIssuerError, lambda: decode(encoded, issuer='https://wrong.example.test'))
    expired = jwt.encode(dict(claims, exp=now - 1), key, algorithm='RS256')
    rejected('expiry', jwt.ExpiredSignatureError, lambda: decode(expired))
    missing_nonce = jwt.encode({k: v for k, v in claims.items() if k != 'nonce'}, key, algorithm='RS256')
    rejected('missing nonce', jwt.MissingRequiredClaimError, lambda: decode(missing_nonce))
    header, payload, signature = encoded.split('.')
    corrupted_signature = ('A' if signature[0] != 'A' else 'B') + signature[1:]
    rejected('signature', jwt.InvalidSignatureError,
             lambda: decode('.'.join((header, payload, corrupted_signature))))
