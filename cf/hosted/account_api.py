"""UCReg account and Registry operations shared by native and Workers HTTP adapters.

Callbacks own each synchronous SQL transaction. No socket server, filesystem,
provider networking or HTTP framework is required by these operations.
"""
from __future__ import annotations
import base64
import binascii
import hashlib
import csv
import io
from datetime import datetime, timezone
import json
import re
import secrets
import sqlite3
import time

from cf.hosted.accounts import Accounts, LICENSE_PRODUCTS
from cf.hosted.ucreg_core import (COOKIE, SESSION_AGE, CARD_COLUMNS, RegistryError,
    digest, password_hash, verify_password, text_field, email_field, row_id,
    active_field, role_field, scope_field, expiration, provision_account,
    account_snapshot, valid_csrf, session, issue_session, SCHEMA, migrate_accounts, migrate,
    internal_federated_email, password_signin_available, staging_mode, require_staging_access, has_staging_access, redeem_enrollment_invitation, production_mode, grant_invited_production_access)

def login(transaction, email, password, previous):
    # Verify outside the write transaction; recheck version/hash before
    # creating the new session so a concurrent password reset wins.
    user = transaction(lambda db: db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone())
    fallback = 'pbkdf2-sha256:600000:' + '00'*32 + ':' + '00'*32
    available = user and password_signin_available(user['email'], user['password_hash'])
    valid = verify_password(password, user['password_hash'] if available else fallback)
    if not available or not valid or not user['is_active']:
        raise RegistryError('Invalid credentials', 401)
    token, csrf = secrets.token_hex(32), secrets.token_hex(32)
    now = int(time.time())
    def issue(db):
        current = db.execute('SELECT * FROM users WHERE id=?', (user['id'],)).fetchone()
        if not current or not current['is_active'] or any(current[k] != user[k] for k in ('password_hash','session_version')):
            raise RegistryError('Account access changed; sign in again', 401)
        db.execute('DELETE FROM sessions WHERE expires<=?', (now,))
        if re.fullmatch(r'[0-9a-f]{64}', previous or ''):
            db.execute('DELETE FROM sessions WHERE digest=?', (digest(previous),))
        issue_session(db, token, user['id'], current['session_version'], csrf, allow_pending=staging_mode(db))
        return token, csrf, current['role']
    return transaction(issue)


def enroll_with_password(transaction, request, body):
    """Invitation-only password enrollment in the isolated staging ledger.

    An email here is a chosen login name, not proof of mailbox ownership.
    Never link by email, overwrite an account, or grant staging privileges.
    """
    email = email_field(body)
    code = body.get('invitation')
    if not isinstance(code, str) or not re.fullmatch(r'[0-9a-f]{64}', code):
        raise RegistryError('A valid CinterForge invitation is required for a new account',403)
    invite = digest(code)
    def check(db):
        if not staging_mode(db):
            raise RegistryError('Invitation enrollment is unavailable',404)
        try:
            session(db, request, allow_pending=True)
        except RegistryError as exc:
            if exc.status != 401:
                raise
        else:
            raise RegistryError('Sign out before creating another account',409)
        if not db.execute('SELECT 1 FROM staging_invitations WHERE code_digest=? AND expires>?',
                          (invite,int(time.time()))).fetchone():
            raise RegistryError('A valid CinterForge invitation is required for a new account',403)
        if db.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone():
            raise RegistryError('An account already uses this email. Sign in instead.',409)
    transaction(check)
    stored = password_hash(body.get('password'))
    token, csrf = secrets.token_hex(32), secrets.token_hex(32)
    def issue(db):
        check(db)
        redeem_enrollment_invitation(db, invite)
        identifier = create(db,'users',{'email':email,'password_hash':stored,'role':'member','is_active':1})
        provision_account(db, identifier)
        grant_invited_production_access(db, identifier)
        db.execute('DELETE FROM sessions WHERE expires<=?',(int(time.time()),))
        issue_session(db,token,identifier,0,csrf,allow_pending=True)
        return token,csrf,'member'
    return transaction(issue)


def rows(cursor):
    return [dict(row) for row in cursor]


def one(cursor):
    row = cursor.fetchone()
    return dict(row) if row else None


def authorize(db, request, scope, roles=None, mutate=False):
    if 'Authorization' not in request.headers:
        return session(db, request, roles, mutate)
    if staging_mode(db):
        raise RegistryError('Staging requires an approved tester session', 403)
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
    return {'success': True, **data}


def logout_session(db, request, csrf):
    user = session(db, request, allow_pending=True)
    if not valid_csrf(user['csrf'], csrf):
        raise RegistryError('Invalid CSRF token', 403)
    db.execute('DELETE FROM sessions WHERE digest=?', (digest(request.cookies[COOKIE]),))


class AccountAPI:
    def __init__(self, transaction):
        self.transaction = transaction

    def account_me(self, request, body=None):
        if 'Authorization' in request.headers:
            raise RegistryError('Account access requires a browser session', 401)
        def operation(db):
            user = dict(session(db, request, allow_pending=True))
            user.pop('federation_confirmed_at', None)
            user.update(account_snapshot(db, user['id']))
            if staging_mode(db):
                user['staging_access'] = has_staging_access(db, user['id'])
            stored = db.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0]
            user['password_configured'] = password_signin_available(user['email'], stored)
            if internal_federated_email(user['email']):
                user['email'] = ''
                identities = user['connected_identities']
                user['display_name'] = next((i['name'] for i in identities if i['name']),
                    next((i['email'] for i in identities if i['email']), user['cinterforge_id']))
            user['discord_comms_authorized'] = bool(db.execute("SELECT 1 FROM linked_identities WHERE account_id=? AND provider='discord' AND discord_grant<>''", (user['cinterforge_id'],)).fetchone())
            if user.get('staging_access') is False:
                # Pending sessions identify only their own account and can sign out.
                # The ordinary session guard still rejects every protected operation.
                user = {key: user[key] for key in ('id','email','role','csrf','cinterforge_id','staging_access') } | {
                    'display_name': user.get('display_name',''), 'owned_skus': [], 'entitlements': []}
            return user
        user = self.transaction(operation)
        user['csrf_token'] = user.pop('csrf')
        user['permissions'] = {key: user['role']=='admin' for key in ('manageUsers','manageTokens')}
        return user

    def logout(self, request, body=None):
        self.transaction(lambda db: logout_session(db, request, request.headers.get('X-CSRF-Token', '')))
        return success()

    def observe_local_java(self, request, body):
        """Native-owner observation only: this is display metadata, not identity proof.

        The private transport has already restricted the source to an authenticated
        local Java join. Never grant a license or create a linked login identity.
        """
        if 'Authorization' in request.headers or set(body) != {'name','uuid','expected_profile','confirmed'} or type(body['confirmed']) is not bool:
            raise RegistryError('Invalid local Java observation',403)
        name, identifier = body['name'],body['uuid']
        if (not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,16}',name)
                or not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',identifier)):
            raise RegistryError('Invalid observed Java profile')
        def operation(db):
            user=session(db,request,mutate=True)
            account=account_snapshot(db,user['id'])['cinterforge_id']
            row=db.execute('SELECT minecraft_profile FROM accounts WHERE id=?',(account,)).fetchone()
            previous=json.loads(row[0]) if row[0] else None
            if previous != body['expected_profile']:
                raise RegistryError('Minecraft connection changed during observation',409)
            profile=previous or {'java':{'name':'','status':''},'bedrock':{'name':'','status':''}}
            old=profile.get('java',{})
            # Separately authorized profiles are not replaced by local observations.
            if old.get('name') and old.get('source')!='local_server':
                raise RegistryError('Java profile already authorized separately',409)
            # Only explicit native approval can add or replace a local UUID.
            if not body['confirmed'] and not (old.get('uuid')==identifier and old.get('confirmed') is True):
                raise RegistryError('Confirm the local Java connection first',403)
            profile['java']={'name':name,'status':'','source':'local_server','uuid':identifier,'confirmed':True}
            db.execute('UPDATE accounts SET minecraft_profile=? WHERE id=?',(json.dumps(profile),account))
            return success(minecraft_profile=profile)
        return self.transaction(operation)

    def unlink_identity(self, request, body=None):
        # A removal is scoped to the signed-in account, never an admin-wide
        # identity operation. A provider-only user must retain a sign-in method.
        if 'Authorization' in request.headers:
            raise RegistryError('Account access requires a browser session', 401)
        provider, reference = body.get('provider'), body.get('reference')
        game_profile = body.get('resource') == 'minecraft'
        if 'resource' in body and (not game_profile or provider is not None or reference is not None):
            raise RegistryError('Choose a single connected resource')
        if not game_profile and (not isinstance(provider, str) or not isinstance(reference, str) or not provider or not reference):
            raise RegistryError('Choose a connected account')
        def operation(db):
            actor = session(db, request, mutate=True)
            account = account_snapshot(db, actor['id'])['cinterforge_id']
            if game_profile:
                if not db.execute("UPDATE accounts SET minecraft_profile='' WHERE id=? AND minecraft_profile<>''", (account,)).rowcount:
                    raise RegistryError('Minecraft connection not found',404)
            else:
                matches = [row[0] for row in db.execute('SELECT subject FROM linked_identities WHERE account_id=? AND provider=?', (account, provider))
                           if Accounts.identity_reference(provider, row[0]) == reference]
                if len(matches) != 1:
                    raise RegistryError('Connected account not found', 404)
                credential = db.execute('SELECT email,password_hash FROM users WHERE id=?', (actor['id'],)).fetchone()
                if (not password_signin_available(credential['email'], credential['password_hash'])
                        and db.execute('SELECT COUNT(*) FROM linked_identities WHERE account_id=?', (account,)).fetchone()[0] <= 1):
                    raise RegistryError('Connect another sign-in service before removing your last sign-in method.',409)
                db.execute('DELETE FROM linked_identities WHERE account_id=? AND provider=? AND subject=?', (account, provider, matches[0]))
            # Revoke other sessions and cancel pending linking; the currently
            # authorized account remains usable and keeps its licenses.
            token_digest = digest(request.cookies[COOKIE])
            db.execute('UPDATE users SET session_version=session_version+1 WHERE id=?', (actor['id'],))
            db.execute('DELETE FROM sessions WHERE user_id=? AND digest<>?', (actor['id'], token_digest))
            db.execute('UPDATE sessions SET session_version=session_version+1 WHERE digest=?', (token_digest,))
            db.execute('DELETE FROM federation_flows WHERE user_id=?', (actor['id'],))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_federation_handoffs'").fetchone():
                db.execute('DELETE FROM native_federation_handoffs WHERE user_id=?', (actor['id'],))
            return success()
        return self.transaction(operation)

    def users(self, request, body=None):
        action = body.get('action')
        def operation(db):
            # Administrative user mutation via service token is intentionally
            # not enabled until a non-escalating delegation policy is defined.
            if 'Authorization' in request.headers:
                raise RegistryError('User administration requires an administrator session',403)
            session(db, request, {'admin'}, action!='read')
            stage = staging_mode(db)
            if action in ('staging_invite', 'staging_invite_copy', 'staging_invite_revoke', 'staging_access'):
                if not stage:
                    raise RegistryError('Staging administration is unavailable', 404)
                if action == 'staging_invite':
                    label = text_field(body, 'label', required=True, maximum=120)
                    code = secrets.token_hex(32)
                    now = int(time.time())
                    db.execute('DELETE FROM staging_invitations WHERE expires<=?', (now,))
                    if db.execute('SELECT COUNT(*) FROM staging_invitations').fetchone()[0] >= 100:
                        raise RegistryError('Revoke an outstanding invitation before creating another', 409)
                    db.execute('INSERT INTO staging_invitations(code_digest,label,expires,copy_code) VALUES (?,?,?,?)',
                               (digest(code), label, now+86400, code))
                    return success(code=code, expires=now+86400)
                if action in ('staging_invite_revoke', 'staging_invite_copy'):
                    reference = text_field(body, 'reference', required=True, maximum=64)
                    if not re.fullmatch('[0-9a-f]{64}', reference):
                        raise RegistryError('Invalid invitation reference')
                    if action == 'staging_invite_copy':
                        invite = db.execute('SELECT copy_code,expires FROM staging_invitations WHERE code_digest=? AND expires>?', (reference,int(time.time()))).fetchone()
                        if not invite:
                            raise RegistryError('Invitation expired or no longer exists',404)
                        if not invite['copy_code'] or digest(invite['copy_code']) != reference:
                            raise RegistryError('This older invitation cannot be copied. Create a new invitation if needed.',409)
                        return success(code=invite['copy_code'],expires=invite['expires'])
                    return success(deleted=db.execute('DELETE FROM staging_invitations WHERE code_digest=?',(reference,)).rowcount)
                identifier = row_id(body)
                allowed = body.get('allowed')
                if type(allowed) is not bool:
                    raise RegistryError('Invalid staging access')
                target = db.execute('SELECT role FROM users WHERE id=?',(identifier,)).fetchone()
                if not target:
                    raise RegistryError('User not found',404)
                if target['role']=='admin':
                    raise RegistryError('Administrators already have staging access; change their role or account status first',409)
                if allowed:
                    db.execute('INSERT OR IGNORE INTO staging_grants(user_id) VALUES (?)',(identifier,))
                else:
                    db.execute('DELETE FROM staging_grants WHERE user_id=?',(identifier,))
                    db.execute('UPDATE users SET session_version=session_version+1 WHERE id=?',(identifier,))
                    db.execute('DELETE FROM sessions WHERE user_id=?',(identifier,))
                return success()
            if action == 'read':
                sql = ('SELECT u.id,u.email,u.role,u.is_active,l.account_id AS cinterforge_id '
                       'FROM users u JOIN ucreg_account_links l ON l.user_id=u.id')
                data = one(db.execute(sql+' WHERE u.id=?',(row_id(body),))) if 'id' in body else rows(db.execute(sql+' ORDER BY u.id DESC'))
                for user in ([data] if isinstance(data,dict) else data or []):
                    if internal_federated_email(user['email']):
                        user['email'] = ''
                    if stage:
                        user['staging_access'] = has_staging_access(db, user['id'])
                        if not user['email']:
                            # Provider-reported email is display information only; never merge identities by email.
                            profile = db.execute("SELECT profile_email,profile_name FROM linked_identities WHERE account_id=? ORDER BY CASE WHEN COALESCE(profile_email,'')!='' THEN 0 ELSE 1 END,provider,subject LIMIT 1", (user['cinterforge_id'],)).fetchone()
                            if profile:
                                user['provider_email'] = profile['profile_email'] or ''
                                user['display_name'] = profile['profile_name'] or ''
                if stage:
                    invites = rows(db.execute('SELECT code_digest AS reference,label,expires,CASE WHEN copy_code IS NULL THEN 0 ELSE 1 END AS copyable FROM staging_invitations WHERE expires>? ORDER BY expires', (int(time.time()),)))
                    return success(data=data, staging=True, invitations=invites)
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
                if body.get('password'):
                    if internal_federated_email(fields.get('email', old['email'])):
                        raise RegistryError('Assign a verified login email before setting a password',409)
                    fields['password_hash'] = password_hash(body['password'])
                if not fields: raise RegistryError('Nothing to update')
            removing_admin = action=='delete' or fields.get('role',old['role'])!='admin' or not fields.get('is_active',old['is_active'])
            if old['role']=='admin' and old['is_active'] and removing_admin and db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0] <= 1:
                raise RegistryError('Cannot remove the last active administrator',409)
            if action == 'delete':
                if stage:
                    # Staging testers may enroll again with a NEW invitation.
                    # Ordinary account deletion retains identity reservations;
                    # only this isolated staging ledger releases them for retesting.
                    if old['role'] == 'admin':
                        raise RegistryError('Administrator accounts cannot be deleted in staging',409)
                    account = db.execute('SELECT account_id FROM ucreg_account_links WHERE user_id=?',(identifier,)).fetchone()
                    if not account:
                        raise RegistryError('Tester account mapping not found',409)
                    if body.get('confirmation') != account[0]:
                        raise RegistryError('Confirm the tester CinterForge ID before deleting',400)
                    db.execute('DELETE FROM linked_identities WHERE account_id=?',(account[0],))
                    db.execute('UPDATE credentials SET revoked=1 WHERE account_id=?',(account[0],))
                    db.execute("UPDATE accounts SET minecraft_profile='' WHERE id=?",(account[0],))
                    # Keep the historical account, publisher code, grants and
                    # purchase/audit references. Never transfer them to a new user.
                # Cascades remove sessions, staging grants and pending linked flows.
                return success(deleted=db.execute('DELETE FROM users WHERE id=?',(identifier,)).rowcount)
            fields['session_version'] = old['session_version']+1
            count = update(db,'users',identifier,fields)
            db.execute('DELETE FROM sessions WHERE user_id=?',(identifier,))
            return success(updated=count)

        return self.transaction(operation)

    def licenses(self, request, body=None):
        action = body.get('action')
        if action not in ('read', 'grant', 'revoke'):
            raise RegistryError('Invalid license operation')
        def operation(db):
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

        return self.transaction(operation)

    def stats(self, request, body=None):
        def operation(db):
            session(db,request,{'admin','manager'})
            return success(data={key: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                                 for key, table in (('cards','cards'),('users','users'),('tokens','api_tokens'))})

        return self.transaction(operation)

    def search(self, request, body=None):
        def operation(db):
            if staging_mode(db):
                authorize(db, request, 'cards:read')
            return search_cards(db,text_field(request.query,'q'))

        return self.transaction(operation)

    def check(self, request, body=None):
        def operation(db):
            authorize(db,request,'cards:read')
            row = db.execute('SELECT id FROM cards WHERE name=?',(text_field(request.query,'name'),)).fetchone()
            return {'exists':True,'id':row[0]} if row else {'exists':False}

        return self.transaction(operation)

    def cards(self, request, body=None):
        action = body.get('action')
        if action not in ('read','create','update','delete'):
            raise RegistryError('Invalid action')
        def operation(db):
            authorize(db,request,'cards:read' if action=='read' else 'cards:write',{'admin','manager'},action!='read')
            if action=='read':
                data = one(db.execute(f'SELECT {CARD_COLUMNS} FROM cards WHERE id=?',(row_id(body),))) if 'id' in body else search_cards(db,text_field(body,'q'),recent=True)
                return success(data=data)
            if action=='create': return success(id=create(db,'cards',card_fields(body,True)))
            identifier = row_id(body)
            if action=='update': return success(updated=update(db,'cards',identifier,card_fields(body,False)))
            return success(deleted=db.execute('DELETE FROM cards WHERE id=?',(identifier,)).rowcount)

        return self.transaction(operation)

    def bulk(self, request, body):
        kind, content = body.get('type', 'cards'), body.get('csv')
        if kind not in ('cards', 'assets') or not isinstance(content, str):
            raise RegistryError('CSV upload failed')
        if len(content.encode('utf-8')) > 1024*1024:
            raise RegistryError('CSV too large', 413)
        try:
            reader = csv.DictReader(io.StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
            required = {'name'} if kind == 'cards' else {'uci','name','type','user_id','pub_id'}
            if not reader.fieldnames or not required <= set(reader.fieldnames) or len(reader.fieldnames) != len(set(reader.fieldnames)):
                raise RegistryError('Invalid CSV header')
            items = list(reader)
        except (UnicodeError, csv.Error) as exc:
            raise RegistryError('Invalid CSV encoding or format') from exc
        if len(items) > 10000:
            raise RegistryError('CSV row limit exceeded', 413)
        def operation(db):
            authorize(db, request, kind+':write', {'admin','manager'}, True)
            if kind == 'assets':
                return success(**asset_batch(db, items, csv_input=True))
            result = {'created':0,'skipped':0,'errors':[]}
            for item in items:
                try:
                    name = text_field(item, 'name')
                    if not name or db.execute('SELECT id FROM cards WHERE name=?', (name,)).fetchone():
                        result['skipped'] += 1
                        continue
                    create(db, 'cards', card_fields(item, True))
                    result['created'] += 1
                except (RegistryError, sqlite3.IntegrityError) as exc:
                    result['errors'].append({'name':item.get('name',''), 'error':str(exc) if isinstance(exc, RegistryError) else 'Conflicting card'})
            return success(**result)
        return self.transaction(operation)

    def tokens(self, request, body=None):
        action = body.get('action')
        def operation(db):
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

        return self.transaction(operation)

    def assets(self, request, body=None):
        action = body.get('action')
        reads = ('get','read','search')
        if action not in (*reads,'create','batch_create','update','delete'):
            raise RegistryError('Invalid action')
        if 'Authorization' not in request.headers:
            raise RegistryError('Authentication required',401)
        def operation(db):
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

        return self.transaction(operation)

    def change_password(self, request, body):
        def read(db):
            user = session(db, request, mutate=True)
            old = db.execute('SELECT password_hash,session_version FROM users WHERE id=?', (user['id'],)).fetchone()
            return user, old
        user, old = self.transaction(read)
        if not verify_password(body.get('current_password'), old['password_hash']):
            raise RegistryError('Invalid credentials', 401)
        hashed = password_hash(body.get('new_password'))
        def change(db):
            actor = session(db, request, mutate=True)
            if actor['id'] != user['id']:
                raise RegistryError('Account changed', 409)
            changed = db.execute('UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=? AND session_version=?', (hashed,user['id'],old['session_version'])).rowcount
            if not changed: raise RegistryError('Account changed', 409)
            db.execute('DELETE FROM sessions WHERE user_id=?', (user['id'],))
            return success()
        return self.transaction(change)

    def recover_account(self, request, body):
        identifier, reason = row_id(body), text_field(body,'reason',required=True,maximum=500)
        def read(db):
            actor = session(db,request,{'admin'},True)
            proof = db.execute('SELECT password_hash,session_version FROM users WHERE id=?',(actor['id'],)).fetchone()
            return actor, proof
        actor, proof = self.transaction(read)
        if not verify_password(body.get('current_password'),proof['password_hash']):
            raise RegistryError('Confirm administrator password',401)
        hashed = password_hash(body.get('new_password'))
        def recover(db):
            current = session(db,request,{'admin'},True)
            if current['id'] != actor['id'] or db.execute('SELECT session_version FROM users WHERE id=?',(actor['id'],)).fetchone()[0]!=proof['session_version']:
                raise RegistryError('Administrator session changed',409)
            target = db.execute('SELECT l.account_id,u.email FROM ucreg_account_links l JOIN users u ON u.id=l.user_id WHERE u.id=? AND u.is_active=1',(identifier,)).fetchone()
            if not target: raise RegistryError('Active user not found',404)
            actor_account = account_snapshot(db,actor['id'])['cinterforge_id']
            # Recovery removes every provider; a provider-only user needs a
            # real independently verified login address to avoid lockout.
            email = email_field(body) if internal_federated_email(target['email']) else target['email']
            db.execute('UPDATE users SET email=?,password_hash=?,session_version=session_version+1 WHERE id=?',(email,hashed,identifier))
            db.execute('DELETE FROM sessions WHERE user_id=?',(identifier,))
            db.execute('DELETE FROM federation_flows WHERE user_id=?',(identifier,))
            count = db.execute('DELETE FROM linked_identities WHERE account_id=?',(target[0],)).rowcount
            db.execute("UPDATE accounts SET minecraft_profile='' WHERE id=?", (target[0],))
            db.execute('UPDATE credentials SET revoked=1 WHERE account_id=?',(target[0],))
            db.execute('INSERT INTO account_recoveries(actor_account,target_account,reason,identities_revoked,created) VALUES (?,?,?,?,?)',(actor_account,target[0],reason,count,int(time.time())))
            return success(identities_revoked=count,cinterforge_id=target[0]), identifier==actor['id']
        return self.transaction(recover)


def migrate_recovery(db):
    db.execute('''CREATE TABLE IF NOT EXISTS account_recoveries (
        id INTEGER PRIMARY KEY, actor_account TEXT NOT NULL REFERENCES accounts(id),
        target_account TEXT NOT NULL REFERENCES accounts(id), reason TEXT NOT NULL,
        identities_revoked INTEGER NOT NULL, created INTEGER NOT NULL)''')


# Ordered by foreign-key dependencies. These are the existing version-2
# schema columns, not a second schema or a provider-specific database model.
MIGRATION_TABLES = {
    'ucreg_schema': 'version',
    'users': 'id email password_hash role is_active session_version',
    'sessions': 'digest user_id session_version csrf expires',
    'cards': 'id name description image_url',
    'api_tokens': 'id token_hash name description type owner scope is_active created_at expires_at',
    'assets': 'id uci name description type image_url card_url is_active language user_id pub_id json_blob created_at updated_at',
    'token_logs': 'id token_id endpoint ip created_at',
    'settings': 'name value',
    'accounts': 'id active_code free_used created',
    'credentials': 'digest account_id revoked',
    'linked_identities': 'provider subject account_id',
    'orders': 'id account_id sku price_id kind status session_id payment_intent created',
    'publisher_codes': 'code account_id display_name description order_id created',
    'names': 'normalized account_id display_name',
    'name_history': 'sequence code display_name changed',
    'stripe_events': 'id received',
    'license_grants': 'id account_id sku granted_by granted_at grant_reason revoked_by revoked_at revoke_reason',
    'ucreg_account_links': 'account_id user_id',
    'federation_flows': 'state browser provider user_id session_digest verifier expires',
    'account_recoveries': 'id actor_account target_account reason identities_revoked created',
}
SEQUENCE_TABLES = frozenset(('users', 'cards', 'api_tokens', 'assets', 'token_logs'))
MIGRATION_LIMIT = 8 * 1024 * 1024
MIGRATION_KEY = 'local_legacy_snapshot_sha256'
IDENTITY_PROFILE_COLUMNS = 'profile_name profile_email'


def migration_columns(name, entries):
    columns = MIGRATION_TABLES[name]
    if name == 'linked_identities' and entries and isinstance(entries[0], list):
        if len(entries[0]) == 6:
            return columns + ' ' + IDENTITY_PROFILE_COLUMNS + ' discord_grant'
        if len(entries[0]) == 5:
            return columns + ' ' + IDENTITY_PROFILE_COLUMNS
    if name == 'accounts' and entries and isinstance(entries[0], list) and len(entries[0]) == 5:
        return columns + ' minecraft_profile'
    if name == 'federation_flows' and entries and isinstance(entries[0], list) and len(entries[0]) == 8:
        return columns + ' resource'
    return columns


def snapshot_digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True).encode()).hexdigest()


def schema_exists(db):
    return db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ucreg_schema'").fetchone() is not None


def install_local_schema(db):
    for statement in SCHEMA.split(';'):
        if statement.strip(): db.execute(statement)
    migrate_accounts(db)
    Accounts.migrate_license_schema(db)
    migrate(db)
    migrate_recovery(db)


def import_local_snapshot(transaction, snapshot):
    """One atomic, idempotent cutover of the existing developer DB.

    Only the private owner can invoke this. Never execute source database DDL,
    regenerate IDs, merge two independently modified stores or reset data.
    """
    if not isinstance(snapshot, dict) or set(snapshot) != {'tables', 'sequences'}:
        raise RegistryError('Invalid local account migration snapshot')
    tables, sequences = snapshot['tables'], snapshot['sequences']
    if (not isinstance(tables, dict) or set(tables) != set(MIGRATION_TABLES)
            or not isinstance(sequences, dict) or set(sequences) - SEQUENCE_TABLES
            or tables['ucreg_schema'] != [[2]]):
        raise RegistryError('Unsupported local account migration schema', 409)
    for name, columns in MIGRATION_TABLES.items():
        entries = tables[name]
        columns = migration_columns(name, entries) if isinstance(entries, list) else columns
        if not isinstance(entries, list) or any(not isinstance(row, list) or len(row) != len(columns.split()) or any(
                value is not None and not isinstance(value, str) and
                (type(value) is not int or abs(value) > 2**53-1) for value in row) for row in entries):
            raise RegistryError('Unsupported local migration row in ' + name, 409)
    if any(type(value) is not int or not 0 <= value <= 2**53-1 for value in sequences.values()):
        raise RegistryError('Unsupported local migration sequence', 409)
    if [row for row in tables['settings'] if row[0] == 'schema_version'] != [['schema_version', '2']]:
        raise RegistryError('Unsupported local account ledger version', 409)
    if not tables['users'] or any(row[0] == MIGRATION_KEY for row in tables['settings']):
        raise RegistryError('Invalid local account migration source', 409)
    fingerprint = snapshot_digest(snapshot)

    def copy(db):
        if schema_exists(db):
            previous = db.execute('SELECT value FROM settings WHERE name=?', (MIGRATION_KEY,)).fetchone()
            if previous and previous[0] == fingerprint:
                return False
            raise RegistryError('Both local account stores contain different data; refusing to overwrite either store', 409)
        install_local_schema(db)
        # Empty schema initialization creates only metadata and reserved codes.
        # Replace those defaults with the exact original rows before import.
        for name in ('ucreg_schema', 'publisher_codes', 'settings'):
            db.execute('DELETE FROM ' + name)
        for name, columns in MIGRATION_TABLES.items():
            entries = tables[name]
            columns = migration_columns(name, entries)
            if entries:
                db.executemany('INSERT INTO ' + name + '(' + ','.join(columns.split()) + ') VALUES (' +
                               ','.join('?' for _ in columns.split()) + ')', entries)
            actual = [list(row[i] for i in range(len(columns.split()))) for row in
                      db.execute('SELECT ' + ','.join(columns.split()) + ' FROM ' + name + ' ORDER BY rowid')]
            if actual != entries:
                raise RegistryError('Local account migration verification failed: ' + name, 409)
        # Preserve AUTOINCREMENT high-water marks, including deleted IDs.
        for name, high in sequences.items():
            current = db.execute('SELECT seq FROM sqlite_sequence WHERE name=?', (name,)).fetchone()
            if current is None:
                db.execute('INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)', (name, high))
            elif current[0] != high:
                if current[0] > high:
                    raise RegistryError('Invalid local account migration sequence: ' + name, 409)
                db.execute('UPDATE sqlite_sequence SET seq=? WHERE name=?', (high, name))
            if db.execute('SELECT seq FROM sqlite_sequence WHERE name=?', (name,)).fetchone()[0] != high:
                raise RegistryError('Local account migration sequence verification failed', 409)
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise RegistryError('Local account migration foreign-key verification failed', 409)
        db.execute('INSERT INTO settings VALUES (?,?)', (MIGRATION_KEY, fingerprint))
        return True
    return transaction(copy)


def bootstrap_staging(transaction, email, password, *, production=False):
    """Initialize a new staging ledger through the deployment-owned boundary only.

    Never convert or import the local or production database. No HTTP route
    exposes this function; the hosted ingress must supply deployment secrets.
    """
    def existing(db):
        if not schema_exists(db):
            return False
        if not staging_mode(db):
            raise RegistryError('Refusing to initialize hosted accounts in an existing non-staging ledger', 409)
        if production_mode(db) != production:
            raise RegistryError('Refusing to initialize hosted accounts in a different ledger environment', 409)
        # Additive migration: older hash-only invitations remain valid, but cannot be recovered.
        if 'copy_code' not in {row[1] for row in db.execute('PRAGMA table_info(staging_invitations)')}:
            db.execute('ALTER TABLE staging_invitations ADD COLUMN copy_code TEXT')
        return True
    if transaction(existing):
        return False
    email = email_field({'email': email})
    hashed = password_hash(password)
    def initialize(db):
        if existing(db):
            return False
        install_local_schema(db)
        if production:
            db.execute('CREATE TABLE production_account_policy (version INTEGER NOT NULL CHECK(version=1))')
            db.execute('INSERT INTO production_account_policy VALUES (1)')
        db.execute('CREATE TABLE staging_grants (user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE)')
        db.execute('CREATE TABLE staging_invitations (code_digest TEXT PRIMARY KEY, label TEXT NOT NULL, expires INTEGER NOT NULL, copy_code TEXT)')
        db.execute("ALTER TABLE federation_flows ADD COLUMN staging_invite TEXT NOT NULL DEFAULT ''")
        db.execute('INSERT INTO users(email,password_hash,role) VALUES (?,?,?)', (email,hashed,'admin'))
        provision_account(db, db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()[0])
        return True
    return transaction(initialize)


def bootstrap_local(transaction, email, password, snapshot=None):
    """Only the private local Worker launcher may provision the account store."""
    if snapshot is not None:
        return import_local_snapshot(transaction, snapshot)
    def existing_local(db):
        if staging_mode(db):
            raise RegistryError('Staging ledger cannot be used by local bootstrap',409)
        return schema_exists(db)
    if transaction(existing_local):
        return False
    email = email_field({'email': email})
    hashed = password_hash(password)
    def create_database(db):
        if existing_local(db):
            return False
        install_local_schema(db)
        db.execute('INSERT INTO users(email,password_hash,role) VALUES (?,?,?)', (email,hashed,'admin'))
        provision_account(db, db.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone()[0])
        return True
    return transaction(create_database)


# Canonical versioned UCReg URLs; the transport adapters do not implement account rules.
JSON_ROUTES = {
    ('POST','/api/v1/auth/login'): 'login',
    ('GET','/api/v1/accounts/me'): 'account_me',
    ('POST','/api/v1/accounts/identities/unlink'): 'unlink_identity',
    ('POST','/api/v1/auth/logout'): 'logout', ('POST','/api/v1/admin/users'): 'users',
    ('POST','/api/v1/admin/licenses'): 'licenses', ('GET','/api/v1/admin/stats'): 'stats',
    ('GET','/api/v1/registry/search'): 'search', ('GET','/api/v1/registry/cards/check'): 'check',
    ('POST','/api/v1/registry/cards'): 'cards',
    ('POST','/api/v1/admin/tokens'): 'tokens', ('POST','/api/v1/registry/assets'): 'assets',
    ('POST','/api/v1/auth/password'): 'change_password', ('POST','/api/v1/admin/recovery'): 'recover_account',
}
