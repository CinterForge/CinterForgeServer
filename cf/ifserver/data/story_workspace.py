"""Semantic workspace index and explicit entity reward authoring for Code."""
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
import json
import hashlib
import os
import tempfile
from pathlib import Path
from cf.ifserver.data.project_paths import authored_root
from cf.ifserver.engine.story_bindings import catalog_identity
from ServerSDK.Common.InteractiveFiction.StoryEntities import (resolve_catalog, GROUPS,
    IDENTITY, MAX_REWARD_CARD_BYTES, resolve_reward_card)


def workspace_index(project):
    project = Path(project).resolve()
    data = authored_root(project)
    if not data.is_dir() or data.is_symlink():
        raise ValueError('Missing or unsafe Story authoring directory')

    def relative(path):
        if not path.resolve().is_relative_to(project) or any(p.is_symlink() for p in (path, *path.parents)):
            raise PermissionError('Unsafe Story workspace resource: ' + str(path))
        return '/' + path.relative_to(project).as_posix()

    def resource(path):
        return {'name': path.name, 'path': relative(path)}

    result = {'project_key': hashlib.sha256(str(project).encode()).hexdigest(),
              'name': project.name[6:].replace('-', ' '), 'files': {}, 'groups': {}, 'site': (project / 'Site').is_dir(), 'site_home': (project / 'Site/index.html').is_file()}
    for name in ('world', 'layout', 'walkthrough', 'validation', 'website'):
        path = authored_member(data, name + '.json')
        if path.is_file():
            result['files'][name] = relative(path)
    for name, path in (('hud', authored_member(data, 'JavaScript/HUD.html')), ('character_panel', authored_member(data, 'Dialogs/Character.html'))):
        if path.is_file():
            result['files'][name] = relative(path)
            result['files'][name + '_style'] = relative(path.with_suffix('.css')) if path.with_suffix('.css').is_file() else None
    for group, legacy in [('people', 'characters'), ('places', 'rooms'), ('things', 'objects')]:
        paths = [authored_member(data, name + '.json') for name in (group, legacy) if (authored_member(data, name + '.json')).is_file()]
        if len(paths) > 1:
            raise ValueError('Ambiguous Story catalog: ' + group)
        if not paths:
            continue
        path = paths[0]
        result['files'][group] = relative(path)
        raw = json.loads(path.read_text('utf-8-sig'))
        attachable_catalog = path.stem == group and isinstance(raw, list)
        if isinstance(raw, dict) and isinstance(raw.get('records'), dict):
            raw = list(raw['records'].values())
        if not isinstance(raw, list):
            raise ValueError('Invalid Story catalog: ' + group)
        rows = resolve_catalog(data, group, raw) if path.stem == group else raw
        entities = []
        for original, row in zip(raw, rows):
            if not isinstance(row, dict):
                raise ValueError('Invalid Story entity: ' + group)
            key = catalog_identity(row, path.stem)
            metadata = data / original['entity'] if 'entity' in original else path
            resources = []
            if metadata != path:
                for member in sorted(metadata.parent.rglob('*')):
                    parts = member.relative_to(metadata.parent).parts
                    if any(p.startswith('.') or p in ('__MACOSX', '__pycache__', 'Intermediates') for p in parts):
                        continue
                    if member.is_file() and member != metadata:
                        resources.append(resource(member))
            else:
                for field in ('portrait', 'image', 'thumbnail', 'dialogue', 'pdf', 'markdown', 'javascript'):
                    value = row.get(field)
                    if isinstance(value, str) and (data / value).is_file():
                        resources.append(resource(data / value))
            reward = row.get('reward_card') if path.stem == group and metadata != path else None
            reward_path = data / reward['file'] if reward else None
            entities.append({'id': key, 'name': row.get('name') or key, 'source': relative(metadata),
                             'resources': resources, 'can_attach_reward': attachable_catalog and metadata != path and not reward,
                             'reward_card': ({**reward, 'path': relative(reward_path), 'bytes': reward_path.stat().st_size} if reward else None)})
        if len({e['id'] for e in entities}) != len(entities):
            raise ValueError('Duplicate Story workspace entity: ' + group)
        result['groups'][group] = sorted(entities, key=lambda e: (e['name'].casefold(), e['id']))
    return result



def _owned_experience_cards(native_root):
    """List only the active local owner's saved Experience Cards, not Pack templates."""
    from cf.io.CinterIO import local_card_identity
    from cf.io.CinterFileIO import cinterforge_parse_v1_card_uci
    identity = local_card_identity(native_root)
    folder = Path(native_root) / 'Cards' / identity['collection_owner_folder'] / 'EXPC'
    if any(p.is_symlink() for p in (folder, *folder.parents)):
        raise ValueError('Linked personal Collection folder')
    cards = {}
    for path in sorted(folder.glob('*/*.jpg')) + sorted(folder.glob('*/*.jpeg')):
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            continue
        try:
            parsed = cinterforge_parse_v1_card_uci(path.stem)
        except (ValueError, RuntimeError):
            continue
        if (parsed.get('type_code') != 'EXPC' or parsed.get('publisher') != identity['active_publisher_code']
                or parsed.get('date') != path.parent.name):
            continue
        if path.stem in cards:
            raise ValueError('Ambiguous Collection Card: ' + path.stem)
        cards[path.stem] = path
    return cards


def experience_card_choices(native_root):
    return [{'uci': uci, 'bytes': path.stat().st_size} for uci, path in
            sorted(_owned_experience_cards(native_root).items(),
                   key=lambda item: item[1].stat().st_mtime_ns, reverse=True)]


def _verify_experience_jpeg(path, uci):
    # Use the existing Server Card reader, including its v2/v3 EXIF framing.
    from cf.io.CinterUCI import _read_embedded_payload_blocks_from_card
    from PIL import Image
    with Image.open(path) as image:
        if image.format != 'JPEG':
            raise ValueError('Selected file is not a JPEG Card')
        image.verify()
    blocks, version = _read_embedded_payload_blocks_from_card(path)
    if version not in (2, 3) or not blocks:
        raise ValueError('Selected JPEG has no supported Card payload')
    state = json.loads(blocks[0].decode('utf-8'))
    if isinstance(state, dict) and 'state' in state:
        state = state['state']
    if (not isinstance(state, dict) or state.get('uci') != uci or
            not str(state.get('template_name') or state.get('template') or '').startswith('EXPERIENCE-')):
        raise ValueError('Experience Card metadata does not match its saved UCI')
    if version == 3:
        from cf.io.CinterUCI import _v3_asset_manifest_from_blocks
        manifest = _v3_asset_manifest_from_blocks(blocks)
        if not isinstance(manifest, dict) or not isinstance(manifest.get('assets'), list):
            raise ValueError('Experience Card is missing its payload manifest')
        seen = set()
        for asset in manifest['assets']:
            if not isinstance(asset, dict):
                raise ValueError('Invalid Experience Card payload entry')
            index = asset.get('block')
            if type(index) is not int or not 2 <= index < len(blocks) or index in seen or asset.get('size') != len(blocks[index]):
                raise ValueError('Incomplete Experience Card payload')
            seen.add(index)
            if asset.get('role') == 'experience-model':
                model = asset.get('metadata') or {}
                if not isinstance(model, dict) or model.get('sha256') != hashlib.sha256(blocks[index]).hexdigest():
                    raise ValueError('Experience Card model checksum mismatch')
        if seen != set(range(2, len(blocks))):
            raise ValueError('Experience Card has unlisted payload blocks')


def attach_experience_card(project, native_root, group, entity_id, uci):
    """Snapshot the selected original Card into the existing entity resource folder.

    This is an authoring operation only. It never grants a reward to a player,
    edits game scoring or mutates the user's Collection Card.
    """
    project = Path(project).resolve()
    data = authored_root(project)
    if group not in GROUPS or not isinstance(entity_id, str) or not IDENTITY.fullmatch(entity_id):
        raise ValueError('Select an authored Person, Place or Thing')
    catalog = authored_member(data, group + '.json')
    if not catalog.is_file() or any(p.is_symlink() for p in (catalog, *catalog.parents)):
        raise ValueError('Missing or linked Story catalog')
    rows = json.loads(catalog.read_text('utf-8-sig'))
    if not isinstance(rows, list):
        raise ValueError('Reward attachment requires an authored entity catalog')
    matches = [row for row in rows if isinstance(row, dict) and row.get('id') == entity_id]
    if len(matches) != 1 or 'entity' not in matches[0]:
        raise ValueError('Reward attachment requires a portable entity.json record')
    # Validate the existing record and exact catalog path before writing.
    resolve_catalog(data, group, matches)
    metadata = authored_member(data, f'{GROUPS[group]}/{entity_id}/entity.json')
    original = metadata.read_bytes()
    record = json.loads(original.decode('utf-8-sig'))
    source = _owned_experience_cards(native_root).get(uci) if isinstance(uci, str) else None
    if source is None:
        raise ValueError('Select an existing Experience Card from your local Collection')
    if not 3 <= source.stat().st_size <= MAX_REWARD_CARD_BYTES:
        raise ValueError('Experience Card exceeds the supported reward size')
    filename = uci + '.jpg'
    target = metadata.parent / filename
    if target.is_symlink():
        raise ValueError('Linked reward Card destination')
    temp_card = None
    temp_metadata = None
    created = False
    try:
        before = source.stat()
        digest = hashlib.sha256()
        size = 0
        with tempfile.NamedTemporaryFile(dir=metadata.parent, suffix='.jpg', prefix='.reward-', delete=False) as out:
            temp_card = Path(out.name)
            with source.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    size += len(chunk)
                    if size > MAX_REWARD_CARD_BYTES:
                        raise ValueError('Experience Card exceeds the supported reward size')
                    digest.update(chunk)
                    out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        after = source.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino) or size != before.st_size:
            raise ValueError('Collection Card changed while copying; retry after Save completes')
        _verify_experience_jpeg(temp_card, uci)
        binding = {'uci': uci, 'file': filename, 'sha256': digest.hexdigest()}
        if 'reward_card' in record and record['reward_card'] != binding:
            raise ValueError('Entity already has a different reward Card; do not overwrite an authored reward')
        if target.exists():
            resolve_reward_card(metadata.parent, binding)
        else:
            # No overwrite even if an external editor creates the path concurrently.
            os.link(temp_card, target)
            created = True
            resolve_reward_card(metadata.parent, binding)
        if record.get('reward_card') == binding:
            return {'reward_card': binding, 'path': '/' + target.relative_to(project).as_posix(), 'unchanged': True}
        record['reward_card'] = binding
        with tempfile.NamedTemporaryFile(dir=metadata.parent, suffix='.json', prefix='.reward-', delete=False) as out:
            temp_metadata = Path(out.name)
            out.write((json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
            out.flush()
            os.fsync(out.fileno())
        if metadata.read_bytes() != original:
            raise ValueError('Entity metadata changed during attachment; retry after saving your edits')
        os.chmod(temp_metadata, metadata.stat().st_mode & 0o777)
        os.replace(temp_metadata, metadata)
        created = False  # Metadata and payload are now committed together.
        return {'reward_card': binding, 'path': '/' + target.relative_to(project).as_posix(), 'unchanged': False}
    finally:
        if created:
            target.unlink(missing_ok=True)
        for path in (temp_card, temp_metadata):
            if path is not None:
                path.unlink(missing_ok=True)
