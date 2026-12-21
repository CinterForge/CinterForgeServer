"""Shared distribution contract for Catalog installers and installed payload Cards.

Used by Plugins Setup/Publish and the native Card service. No source discovery,
Steam identity, public redistribution, or developer Builds writes at launch.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


MANIFEST_NAME = 'cinterforge_catalog_metadata.json'
INSTALLED_NAME = 'cinterforge_installed_plugins.json'
SCHEMA = 'cinterforge.plugins.distribution.v2'


def digest(path: Path) -> str:
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def pack_template_members(card: Path) -> dict:
    """Locate flat v3 Template members without decoding entire multi-GB Cards."""
    import struct
    with card.open('rb') as stream:
        marker = re.search(rb'AI Control Data: (\d{16})', stream.read(1024 * 1024))
        if not marker:
            return {}
        base = int(marker.group(1))
        stream.seek(base)
        header = stream.read(28)
        if len(header) != 28 or header[:8] != b'04200420':
            raise RuntimeError(f'Invalid Pack payload: {card}')
        size, version, _, _, table = struct.unpack('<IIIII', header[8:])
        if size != 28 or version != 3 or not 32 <= table <= 800000 or table % 8:
            raise RuntimeError(f'Invalid Pack offset table: {card}')
        data = stream.read(table)
        if len(data) != table:
            raise RuntimeError(f'Truncated Pack offset table: {card}')
        offsets = struct.unpack('<' + 'Q' * (table // 8), data)
        if (offsets[0] < 28 + table or offsets[-1] != card.stat().st_size - base
                or any(a >= b for a, b in zip(offsets, offsets[1:]))
                or offsets[2] - offsets[1] > 16 * 1024 * 1024):
            raise RuntimeError(f'Invalid Pack block boundaries: {card}')
        stream.seek(base + offsets[1])
        inventory = json.loads(stream.read(offsets[2] - offsets[1]))
        if (not isinstance(inventory, dict) or inventory.get('format') != 'cinterforge.payload.assets'
                or not isinstance(inventory.get('assets'), list)):
            raise RuntimeError(f'Invalid Pack asset manifest: {card}')
        result = {}
        for asset in inventory['assets']:
            if not isinstance(asset, dict):
                raise RuntimeError(f'Invalid Pack asset manifest member: {card}')
            path = asset.get('path', '')
            if not isinstance(path, str) or not re.fullmatch(r'Templates/[A-Za-z0-9][A-Za-z0-9_.-]*\.jpg', path):
                continue
            name = path.split('/')[1]
            block = asset.get('block')
            if name in result or type(block) is not int or not 2 <= block < len(offsets) - 1:
                raise RuntimeError(f'Invalid Pack template member: {card} :: {path}')
            result[name] = (base + offsets[block], offsets[block + 1] - offsets[block])
        return result


def pack_template_digest(card: Path, member: tuple, destination: Path | None = None) -> str:
    """Hash a member and optionally stream it to disposable install storage."""
    from contextlib import nullcontext
    start, remaining = member
    checksum = hashlib.sha256()
    if destination is not None:
        destination.parent.mkdir(parents=True, exist_ok=True)
    with card.open('rb') as stream, (destination.open('wb') if destination is not None else nullcontext()) as out:
        stream.seek(start)
        while remaining:
            data = stream.read(min(remaining, 4 * 1024 * 1024))
            if not data:
                raise RuntimeError(f'Truncated Pack template: {card}')
            checksum.update(data)
            if out is not None:
                out.write(data)
            remaining -= len(data)
    return checksum.hexdigest()


def pack_owned_templates(manifest: dict, records: dict) -> dict:
    """Application-local projection; published transport records remain intact."""
    owned = manifest.get('pack_owned_templates', {})
    if not isinstance(owned, dict):
        raise RuntimeError('Invalid Pack-owned template inventory')
    for name, owners in owned.items():
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.jpg', name)
                or 'Templates/' + name not in records or 'Catalog/Templates/' + name not in records
                or not isinstance(owners, list) or len(owners) != 1
                or any(not isinstance(owner, str) or 'Packs/' + owner not in records for owner in owners)):
            raise RuntimeError(f'Invalid Pack-owned template: {name}')
        if any(records['Templates/' + name][key] != records['Catalog/Templates/' + name][key]
               for key in ('bytes', 'sha256')):
            raise RuntimeError(f'Conflicting Pack-owned Template records: {name}')
    return owned


def catalog_template_aliases(manifest: dict, records: dict) -> dict:
    """An exact listing Card can serve as the source of its runtime template."""
    aliases = manifest.get('catalog_template_aliases', {})
    if not isinstance(aliases, dict):
        raise RuntimeError('Invalid Catalog template aliases')
    owned = pack_owned_templates(manifest, records)
    for name, owner in aliases.items():
        if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.jpg', name)
                or name in owned or not isinstance(owner, str)
                or not re.fullmatch(r'PACK-[A-Za-z0-9][A-Za-z0-9_-]*\.jpg', owner)):
            raise RuntimeError(f'Invalid Catalog template alias: {name}')
        listing = records.get('Catalog/Packs/' + owner)
        template = records.get('Templates/' + name)
        face = records.get('Catalog/Templates/' + name)
        if not listing or not template or not face or any(
                listing[key] != template[key] or face[key] != template[key] for key in ('bytes', 'sha256')):
            raise RuntimeError(f'Catalog template alias differs from source: {name}')
    return aliases


def write_manifest(path: Path, manifest: dict) -> None:
    data = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.next')
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def distribution_records(manifest: dict) -> dict:
    channel = manifest.get('channel')
    if (manifest.get('schema') != SCHEMA or manifest.get('family') != 'Native'
            or channel not in ('internal', 'beta') or not isinstance(manifest.get('files'), list)):
        raise RuntimeError('Invalid Plugins distribution manifest')
    records = {}
    names = set()
    for record in manifest['files']:
        relative = record.get('path', '')
        parts = relative.split('/')
        safe = not any(not part or part.startswith('.') or part == '__MACOSX' or '\\' in part or ':' in part for part in parts)
        card = (len(parts) in (2, 3) and parts[-1].endswith('.jpg')
                and '/'.join(parts[:-1]) in ('Packs', 'Templates', 'Catalog/Packs', 'Catalog/Templates')
                and ('Packs' not in parts or re.fullmatch(r'PACK-[A-Za-z0-9][A-Za-z0-9_-]*\.jpg', parts[-1])))
        database = len(parts) == 3 and parts[0] == 'Databases' and parts[-1].endswith('.db')
        model = len(parts) >= 3 and parts[0] == 'Models' and re.fullmatch(r'[a-z0-9_-]+', parts[1])
        if not safe or not (card or database or model):
            raise RuntimeError(f'Unsafe Plugins distribution path: {relative}')
        checksum, size = record.get('sha256'), record.get('bytes')
        if (not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum)
                or type(size) is not int or size <= 0 or relative.casefold() in names
                or record.get('key') != f'CinterForgePlugins/Distribution/{channel}/Native/Objects/{checksum}/{relative}'):
            raise RuntimeError(f'Invalid Plugins distribution record: {relative}')
        names.add(relative.casefold())
        records[relative] = record
    catalog = manifest.get('catalog', {})
    direct = catalog.get('third_party_delivery') == 'direct'
    prepared = catalog.get('third_party_delivery') == 'prepared-indexes'
    if prepared and any(path.startswith('Models/') for path in records):
        raise RuntimeError('Prepared-index catalog must not distribute model weights')
    collection = catalog.get('collection', [])
    if direct and any(path.startswith(('Databases/', 'Models/')) for path in records):
        raise RuntimeError('Direct acquisition catalog must not distribute third-party files')
    catalog_only = set()
    declared_raw = set()
    collection_ids = set()
    for row in collection:
        identity = row.get('content_id')
        if not isinstance(identity, str) or not re.fullmatch(r'PACK-[A-Za-z0-9][A-Za-z0-9_-]*', identity) or identity.casefold() in collection_ids:
            raise RuntimeError(f'Invalid or duplicate Catalog Pack: {identity}')
        collection_ids.add(identity.casefold())
        if row.get('pack_card_image') != f'Catalog/Packs/{identity}.jpg':
            raise RuntimeError(f'Invalid Catalog listing path for {identity}')
        kind, availability = row.get('payload_kind'), row.get('availability')
        if kind in ('database', 'model', 'feature', 'application') or availability == 'coming_soon':
            if row.get('payload_cards'):
                raise RuntimeError(f'Catalog-only product has a Pack JPEG payload: {identity}')
            catalog_only.add(f'Packs/{identity}.jpg')
            raw = row.get('payload_files', [])
            if not isinstance(raw, list) or len(raw) != len(set(raw)):
                raise RuntimeError(f'Invalid raw payload list for {identity}')
            if availability == 'coming_soon' or kind == 'feature':
                if raw:
                    raise RuntimeError(f'Unexpected payload for {identity}')
            elif kind in ('database', 'model'):
                if direct or (prepared and kind == 'model'):
                    if kind == 'model' and row.get('acquisition') == 'built_in':
                        if (raw or row.get('owner') != 'cinter' or row.get('built_in') is not True
                                or not str(row.get('model_id', '')).startswith('pleias-') or row.get('installer')):
                            raise RuntimeError(f'Invalid built-in model definition: {identity}')
                        continue
                    installer = row.get('installer')
                    expected_id = (row.get('model_id') if kind == 'model' else
                                   str(row.get('template_id', '')).removeprefix('INSTALL-DB-').casefold())
                    if (raw or row.get('acquisition') != 'direct' or
                            not isinstance(expected_id, str) or not re.fullmatch(r'[a-z0-9_-]+', expected_id) or
                            installer != {'kind': kind, 'id': expected_id} or
                            type(row.get('install_size_bytes')) is not int or row['install_size_bytes'] <= 0):
                        raise RuntimeError(f'Invalid direct installer definition: {identity}')
                    continue
                prefix = 'Databases/' if kind == 'database' else 'Models/'
                if not raw or any(path not in records or not path.startswith(prefix) for path in raw):
                    raise RuntimeError(f'Missing raw payload for {identity}')
                if row.get('download_size_bytes') != sum(records[path]['bytes'] for path in raw):
                    raise RuntimeError(f'Incorrect payload size for {identity}')
                if prepared and kind == 'database':
                    provider = str(row.get('template_id', '')).removeprefix('INSTALL-DB-').casefold()
                    if (row.get('acquisition') != 'prepared' or row.get('installer') != {'kind': 'database', 'id': provider}
                            or raw != [catalog.get('databases', {}).get(provider)]):
                        raise RuntimeError(f'Invalid prepared database installer: {identity}')
                declared_raw.update(raw)
    for key, model in catalog.get('forge_models', {}).items():
        if (not (direct or prepared) or not re.fullmatch(r'[a-z0-9_-]+', key) or key.startswith('pleias-')
                or model.get('owner') != 'forge-ai-control' or model.get('acquisition') != 'direct'
                or model.get('installer') != {'kind': 'model', 'id': key}
                or type(model.get('install_size_bytes')) is not int or model['install_size_bytes'] <= 0):
            raise RuntimeError(f'Invalid Forge model definition: {key}')
    for key, paths in catalog.get('models', {}).items():
        if not isinstance(paths, list) or not paths or any(path not in records or not path.startswith(f'Models/{key}/') for path in paths):
            raise RuntimeError(f'Invalid model payload inventory: {key}')
        declared_raw.update(paths)
    for key, path in catalog.get('databases', {}).items():
        if path not in records or not path.startswith('Databases/'):
            raise RuntimeError(f'Invalid database payload inventory: {key}')
        declared_raw.add(path)
    actual_raw = {path for path in records if path.startswith(('Databases/', 'Models/'))}
    if actual_raw != declared_raw:
        raise RuntimeError('Unlisted or missing independent Plugins payloads')
    for family in ('Packs', 'Templates'):
        full = {path for path in records if path.startswith(family + '/')}
        faces = {path.removeprefix('Catalog/') for path in records if path.startswith('Catalog/' + family + '/')}
        expected = full | (catalog_only if family == 'Packs' else set())
        if not full or full & catalog_only or expected != faces:
            raise RuntimeError(f'Incomplete Plugins installer/payload pairs: {family}')
    return records


def _target(root: Path, relative: str) -> Path:
    target = root
    for part in relative.split('/'):
        target = target / part
        if target.is_symlink():
            raise RuntimeError(f'Symlink in Plugins destination: {target}')
    if target.exists() and not target.is_file():
        raise RuntimeError(f'Invalid Plugins destination: {target}')
    return target


def matches(path: Path, record: dict) -> bool:
    return path.is_file() and path.stat().st_size == record['bytes'] and digest(path) == record['sha256']


def _verified_download(record: dict, target: Path, fetch) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fetch(record, target)
    if not matches(target, record):
        raise RuntimeError(f'Plugins checksum mismatch: {record["path"]}')
    with target.open('rb') as stream:
        if stream.read(3) != b'\xff\xd8\xff':
            raise RuntimeError(f'Invalid Plugins JPEG: {target}')


def _scratch(root: Path) -> Path:
    scratch = root / 'Intermediates/CinterForgeTerminal/PluginSync'
    scratch.mkdir(parents=True, exist_ok=True)
    return scratch


def sync_catalog(root: Path, manifest: dict, fetch) -> None:
    records = distribution_records(manifest)
    owned = pack_owned_templates(manifest, records)
    aliases = catalog_template_aliases(manifest, records)
    faces = {path: record for path, record in records.items() if path.startswith('Catalog/')
             and not (path.startswith('Catalog/Templates/') and Path(path).name in (owned.keys() | aliases.keys()))}
    changes = []
    with tempfile.TemporaryDirectory(prefix='catalog-', dir=_scratch(root)) as temporary:
        scratch = Path(temporary)
        for relative, record in sorted(faces.items()):
            target = _target(root, relative)
            if not matches(target, record):
                candidate = scratch / relative
                _verified_download(record, candidate, fetch)
                changes.append((candidate, target))
        for candidate, target in changes:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(candidate, target)
        for family in ('Packs', 'Templates'):
            folder = root / 'Catalog' / family
            for path in folder.glob('*.jpg'):
                if path.name.startswith('.'):
                    continue
                if path.relative_to(root).as_posix() not in faces:
                    _target(root, path.relative_to(root).as_posix()).unlink()
        write_manifest(root / 'Catalog' / MANIFEST_NAME, manifest)


def sync_installed(root: Path, manifest: dict, fetch, *, bundled_templates: Path | None = None,
                   pack_metadata, extract_templates, install_all=False) -> dict:
    """Reconcile selected payloads, or all bundled payloads for native startup.

    An installed Card is the payload itself. The manifest retains selected
    standalone templates and Pack-owned extracted template identities.
    """
    records = distribution_records(manifest)
    owned = pack_owned_templates(manifest, records)
    plugins = root / 'PlugIns'
    packs = plugins / 'Packs'
    templates = plugins / 'Templates'
    packs.mkdir(parents=True, exist_ok=True)
    templates.mkdir(parents=True, exist_ok=True)
    installed_path = plugins / INSTALLED_NAME
    try:
        old = json.loads(installed_path.read_text()) if installed_path.is_file() else {}
        if not isinstance(old, dict) or (old and old.get('schema') != 'cinterforge.installed_plugins.v2'):
            raise ValueError('Invalid installed receipt')
    except (ValueError, UnicodeError) as error:
        if not install_all:
            raise
        print(f'[Plugins] Repairing damaged managed installation receipt: {error}', flush=True)
        old = {}
    old_entries = {entry['pack_dest']: entry for entry in old.get('entries', []) if entry.get('payload_installed') is True}
    previous_children = {name for entry in old_entries.values() for name in entry.get('template_dests', [])}
    if any(not isinstance(name, str) or Path(name).name != name or not name.endswith('.jpg') for name in previous_children):
        raise RuntimeError('Invalid installed Pack template inventory')
    selected_templates = set(old.get('selected_templates', []))
    selected_templates.update(path.name for path in templates.glob('*.jpg') if not path.name.startswith('.') and path.name not in previous_children)
    if 'selected_templates' not in old:
        # Preserve the existing application's initial built-in template set;
        # new Catalog entries are not automatically selected on later launches.
        if bundled_templates and bundled_templates.is_dir():
            selected_templates.update(path.name for path in bundled_templates.glob('*.jpg') if not path.name.startswith('.'))
    selected_packs = set(old_entries)
    if install_all:
        selected_templates.update(Path(path).name for path in records if path.startswith('Templates/'))
        selected_packs.update(Path(path).name for path in records if path.startswith('Packs/'))
    selected_templates.difference_update(owned)
    stale_faces = []
    for path in packs.glob('*.jpg'):
        if path.name.startswith('.'):
            continue
        face = records.get('Catalog/Packs/' + path.name)
        if path.name not in selected_packs and face and matches(path, face):
            stale_faces.append(path)
        else:
            # A manually installed full Card must contain actual Pack metadata.
            if path.name not in selected_packs:
                metadata = pack_metadata(path)
                if metadata:
                    selected_packs.add(path.name)
                else:
                    stale_faces.append(path)
    entries = []
    changes = {}
    with tempfile.TemporaryDirectory(prefix='installed-', dir=_scratch(root)) as temporary:
        scratch = Path(temporary)
        for name in sorted(selected_packs):
            if Path(name).name != name or not re.fullmatch(r'PACK-[A-Za-z0-9][A-Za-z0-9_-]*\.jpg', name):
                raise RuntimeError(f'Invalid installed Pack identity: {name}')
            target = _target(root, 'PlugIns/Packs/' + name)
            record = records.get('Packs/' + name)
            previous = old_entries.get(name, {})
            current = target
            if record and not matches(target, record):
                current = scratch / 'Packs' / name
                _verified_download(record, current, fetch)
                changes[target] = current
            if not current.is_file():
                raise RuntimeError(f'Installed Pack missing from Catalog and disk: {name}')
            checksum = record['sha256'] if record else digest(current)
            children = previous.get('template_dests', [])
            child_hashes = previous.get('template_hashes', {})
            managed = {child for child, owners in owned.items() if name in owners}
            if (previous.get('sha256') != checksum or current != target or
                    not managed.issubset(children) or
                    bool((set(children) & set(owned)) - managed) or
                    any(not matches(_target(root, 'PlugIns/Templates/' + child), records['Templates/' + child])
                        for child in managed) or
                    any(not _target(root, 'PlugIns/Templates/' + child).is_file() or
                        (('Templates/' + child) not in records and
                         digest(_target(root, 'PlugIns/Templates/' + child)) != child_hashes.get(child))
                        for child in children)):
                metadata = pack_metadata(current)
                if not metadata:
                    raise RuntimeError(f'Installed Card has no Pack payload: {name}')
                child_root = scratch / 'Children' / name
                child_root.mkdir(parents=True)
                children = extract_templates(current, child_root)
                # Exact authored template records override the legacy listing-card
                # heuristic only for byte-verified members of this Pack.
                if managed:
                    members = pack_template_members(current)
                    for child in sorted(managed):
                        record = records['Templates/' + child]
                        if child not in members or members[child][1] != record['bytes'] or pack_template_digest(
                                current, members[child], child_root / child) != record['sha256']:
                            raise RuntimeError(f'Pack-owned template differs from Catalog: {name} :: {child}')
                children = sorted((set(children) - set(owned)) | managed)
                child_hashes = {}
                for child in children:
                    if Path(child).name != child:
                        raise RuntimeError(f'Invalid extracted template: {child}')
                    source = child_root / child
                    child_hashes[child] = digest(source)
                    dest = _target(root, 'PlugIns/Templates/' + child)
                    if install_all and 'Templates/' + child in records and child not in owned:
                        continue
                    if dest in changes and digest(changes[dest]) != digest(source):
                        raise RuntimeError(f'Conflicting installed template payloads: {child}')
                    if not dest.is_file() or digest(dest) != digest(source):
                        changes[dest] = source
            else:
                metadata = previous
            ref = 'PlugIns/Packs/' + name
            entries.append(dict(metadata, content_id=Path(name).stem, pack_dest=name,
                                pack_runtime_ref=ref, source=ref, source_card_name=name,
                                size=current.stat().st_size, sha256=checksum, payload_installed=True,
                                template_dests=children, template_hashes=child_hashes))
        for name in sorted(selected_templates):
            if Path(name).name != name or not name.endswith('.jpg'):
                raise RuntimeError(f'Invalid installed template identity: {name}')
            target = _target(root, 'PlugIns/Templates/' + name)
            record = records.get('Templates/' + name)
            if record and not matches(changes.get(target, target), record):
                candidate = scratch / 'Templates' / name
                _verified_download(record, candidate, fetch)
                changes[target] = candidate
            elif not record and not target.is_file() and target not in changes:
                raise RuntimeError(f'Installed template missing from Catalog and disk: {name}')
        children = {name for entry in entries for name in entry['template_dests']}
        for target, candidate in changes.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(candidate, target)
        for path in stale_faces:
            path.unlink()
        for name in (previous_children | set(owned)) - children - selected_templates:
            if Path(name).name != name:
                raise RuntimeError(f'Invalid obsolete template identity: {name}')
            _target(root, 'PlugIns/Templates/' + name).unlink(missing_ok=True)
        result = {'schema': 'cinterforge.installed_plugins.v2', 'entries': entries,
                  'selected_templates': sorted(selected_templates),
                  'installed_payload_count': len(entries),
                  'catalog_pack_count': len([key for key in records if key.startswith('Catalog/Packs/')]),
                  'catalog_template_count': len([key for key in records if key.startswith('Catalog/Templates/')])}
        write_manifest(installed_path, result)
    return result


def stage_builtin_model(root: Path, manifest: dict, card: Path) -> None:
    """Stream the original native v3 payload member, never acquire a model at launch."""
    import struct
    model = manifest.get('catalog', {}).get('builtin_model')
    if not model:
        raise RuntimeError('Bundled catalog is missing Cinter built-in model metadata')
    asset = model.get('asset', '')
    parts = asset.split('/')
    if (model.get('id') != 'pleias-rag-1b-q4_k_m' or model.get('card') != 'Templates/CONV-CINTER.jpg'
            or len(parts) != 2 or parts[0] != 'Models' or not re.fullmatch(r'[A-Za-z0-9_-]+\.gguf', parts[1])
            or type(model.get('bytes')) is not int or model['bytes'] <= 0
            or not re.fullmatch(r'[0-9a-f]{64}', str(model.get('sha256', '')))):
        raise RuntimeError('Invalid bundled Cinter model metadata')
    relative = f'Models/BuiltIn/{model["id"]}/{parts[1]}'
    target = _target(root, relative)
    if not matches(target, model):
        # Read only the native manifest and selected member, not the entire Card into RAM.
        with card.open('rb') as stream:
            marker = re.search(rb'AI Control Data: (\d{16})', stream.read(1024 * 1024))
            if not marker:
                raise RuntimeError(f'Missing embedded model payload: {card}')
            offset = int(marker.group(1))
            stream.seek(offset)
            header = stream.read(28)
            if len(header) != 28 or header[:8] != b'04200420':
                raise RuntimeError(f'Invalid native Card payload: {card}')
            size, version, _, _, table_size = struct.unpack('<IIIII', header[8:])
            if size != 28 or version != 3 or table_size < 32 or table_size > 800000 or table_size % 8:
                raise RuntimeError(f'Invalid native Card offset table: {card}')
            offsets = struct.unpack('<' + 'Q' * (table_size // 8), stream.read(table_size))
            if (offsets[0] < 28 + table_size or offsets[-1] != card.stat().st_size - offset
                    or any(a >= b for a, b in zip(offsets, offsets[1:]))
                    or offsets[2] - offsets[1] > 16 * 1024 * 1024):
                raise RuntimeError(f'Invalid native Card block boundaries: {card}')
            stream.seek(offset + offsets[1])
            inventory = json.loads(stream.read(offsets[2] - offsets[1]))
            entries = [entry for entry in inventory.get('assets', []) if entry.get('path') == asset]
            if inventory.get('format') != 'cinterforge.payload.assets' or len(entries) != 1:
                raise RuntimeError(f'Missing exact Cinter model member: {asset}')
            block = entries[0].get('block')
            if type(block) is not int or not 2 <= block < len(offsets) - 1 or offsets[block + 1] - offsets[block] != model['bytes']:
                raise RuntimeError(f'Cinter model block size mismatch: {asset}')
            with tempfile.TemporaryDirectory(prefix='builtin-', dir=_scratch(root)) as work:
                candidate = Path(work) / parts[1]
                stream.seek(offset + offsets[block])
                remaining = model['bytes']
                checksum = hashlib.sha256()
                with candidate.open('wb') as out:
                    while remaining:
                        data = stream.read(min(remaining, 4 * 1024 * 1024))
                        if not data:
                            raise RuntimeError(f'Truncated Cinter model: {asset}')
                        checksum.update(data)
                        out.write(data)
                        remaining -= len(data)
                if checksum.hexdigest() != model['sha256']:
                    raise RuntimeError(f'Cinter model checksum mismatch: {asset}')
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(candidate, target)
    write_manifest(_target(root, str(Path(relative).parent / 'cinterforge-model.json').replace('\\', '/')),
                   dict(model, filename=parts[1], precision='q4_k_m', size=model['bytes'], builtin_owner='Cinter'))


def runtime_sync(root: Path, packaged: Path | None, *, pack_metadata, extract_templates) -> None:
    """Reconcile all bundled content on every native launch, entirely offline.

    Distribution transport is an explicit Setup/installer action, never startup.
    The sealed application catalog is authoritative even when a stale local
    catalog or developer R2 credentials exist.
    """
    local = root / 'Catalog'
    source_root = packaged if packaged is not None else local
    manifest_path = source_root / MANIFEST_NAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise RuntimeError(f'Missing verified local Plugins catalog: {manifest_path}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    records = distribution_records(manifest)

    owned = pack_owned_templates(manifest, records)
    aliases = catalog_template_aliases(manifest, records)

    def fetch(record, target):
        relative = record['path']
        if relative.startswith(('Catalog/Templates/', 'Templates/')) and Path(relative).name in aliases:
            relative = 'Catalog/Packs/' + aliases[Path(relative).name]
        if not relative.startswith(('Catalog/', 'Packs/', 'Templates/')):
            raise RuntimeError(f'Optional payload cannot be installed at startup: {relative}')
        source = source_root / relative.removeprefix('Catalog/')
        if not matches(source, record):
            raise RuntimeError(f'Local bundled payload missing or damaged: {source}; launch intact installation media')
        shutil.copyfile(source, target)

    if packaged is not None:
        verified = {}
        for relative, record in records.items():
            if not relative.startswith(('Catalog/', 'Packs/', 'Templates/')):
                continue
            if relative.startswith(('Catalog/Templates/', 'Templates/')) and Path(relative).name in (owned.keys() | aliases.keys()):
                continue
            source = source_root / relative.removeprefix('Catalog/')
            identity = (record['bytes'], record['sha256'])
            if source in verified:
                if verified[source] != identity:
                    raise RuntimeError(f'Conflicting bundled aliases: {source}')
                continue
            if not matches(source, record):
                raise RuntimeError(f'Local bundled payload missing or damaged: {source}; launch intact installation media')
            verified[source] = identity
        sync_catalog(root, manifest, fetch)
    sync_installed(root, manifest, fetch, install_all=packaged is not None,
                   pack_metadata=pack_metadata, extract_templates=extract_templates)
    if packaged is not None:
        stage_builtin_model(root, manifest, root / 'PlugIns/Templates/CONV-CINTER.jpg')


# Runtime model menu projection. Native local models are installed separately
# from Catalog listing Cards; do not require a retired Steam Pack receipt.
def native_generation_model(models_root: Path, model: dict) -> dict | None:
    """Return the declared model at its actual native path, or no usable row.

    This is a bounded lookup over the two native model collections and the
    catalog's explicit model paths, never a recursive search for checkpoints.
    """
    models_root = models_root.resolve()
    model_id = str(model.get('id') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', model_id):
        return None
    if model.get('selection_kind') != 'sd_model':
        return None
    runtime = str(model.get('model_runtime') or model.get('runtime') or '').lower()
    family = str(model.get('model_family') or '').lower()
    if runtime not in ('diffusers', 'torch', 'diffusers-single-file', 'safetensors', 'onnx'):
        return None

    def safe_relative(raw):
        if not isinstance(raw, str) or not raw or '\\' in raw or ':' in raw:
            return None
        parts = raw.split('/')
        if any(not part or part.startswith('.') for part in parts):
            return None
        return Path(*parts)

    def usable(relative, *, directory=False):
        if relative is None:
            return False
        path = models_root / relative
        if not path.resolve().is_relative_to(models_root):
            return False
        return path.is_dir() if directory else path.is_file() and path.stat().st_size > 0

    # Exact manifest paths, including native collection prefixes, and the
    # direct installer's stable model-ID folder. Preserve declared filenames.
    fields = ('baked_diffusers_dir', 'model_baked_diffusers_dir', 'model_path', 'onnx_dir', 'model_onnx_dir')
    declared = [safe_relative(model.get(key)) for key in fields]
    folders = [Path(section) / model_id for section in ('Downloaded', 'BuiltIn')]
    for relative in declared:
        if relative is None:
            continue
        if relative.parts[0] not in ('Downloaded', 'BuiltIn'):
            folders.extend(Path(section) / relative for section in ('Downloaded', 'BuiltIn'))
        folders.append(relative)
    folders = list(dict.fromkeys(folders))
    required_sd15 = ('model_index.json', 'scheduler/scheduler_config.json',
                     'tokenizer/vocab.json', 'tokenizer/merges.txt',
                     'text_encoder/config.json', 'text_encoder/model.safetensors',
                     'unet/config.json', 'unet/diffusion_pytorch_model.safetensors',
                     'vae/config.json', 'vae/diffusion_pytorch_model.safetensors')
    selected = None
    for folder in folders:
        if not usable(folder, directory=True):
            continue
        if model_id == 'mitsua-diffusion-one':
            receipt_path = models_root / folder / 'cinterforge-model.json'
            if receipt_path.is_symlink() or not receipt_path.is_file():
                continue
            try:
                receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if not isinstance(receipt, dict):
                continue
            sizes = receipt.get('sizes')
            if (receipt.get('sha') != model.get('revision') or receipt.get('repo_id') != model.get('repository') or
                    not isinstance(sizes, dict) or not sizes or set(required_sd15) - sizes.keys()):
                continue
            if not all(safe_relative(name) is not None and usable(folder / name) and type(size) is int and (models_root / folder / name).stat().st_size == size for name, size in sizes.items()):
                continue
        if runtime in ('diffusers', 'torch'):
            # SD1.5 needs its complete offline component layout. SDXL folder
            # installs are not projected from an unverified single file.
            required = required_sd15 if family == 'sd15' else ()
            if not required or not all(usable(folder / filename) for filename in required):
                continue
            selected = dict(model, model_path=folder.as_posix(), baked_diffusers_dir=folder.as_posix(),
                            model_baked_diffusers_dir=folder.as_posix(), model_file_path='', base_path='')
        elif runtime in ('diffusers-single-file', 'safetensors'):
            filename = safe_relative(model.get('model_file_path'))
            if not filename or family != 'sdxl' or filename.suffix.lower() != '.safetensors':
                continue
            target = folder / filename.name
            if not usable(target):
                continue
            selected = dict(model, model_path=folder.as_posix(), model_file_path=target.as_posix(),
                            base_path='', baked_diffusers_dir='')
        else:
            if not usable(folder / 'model_index.json'):
                continue
            if not any(p.is_file() and p.stat().st_size > 0 and p.resolve().is_relative_to(models_root)
                       for p in (models_root / folder).rglob('*.onnx')):
                continue
            selected = dict(model, model_path=folder.as_posix(), onnx_dir=folder.as_posix(),
                            model_onnx_dir=folder.as_posix(), model_file_path='', base_path='')
        selected.update(dlc_path=folder.as_posix(), model_output_path=selected.get('model_file_path') or folder.as_posix(),
                        local_available=True, installed=True)
        return selected
    return None


# Generation compatibility is a separate runtime contract from acquisition.
# The model ID and revision come from the staged Plugins source catalog.
def desktop_forge_generation_models() -> list[dict]:
    import csv
    catalog = Path(__file__).resolve().parents[2] / 'PluginsModelAcquisition/pipeline/build/models/input/HuggingFace.csv'
    if not catalog.is_file():
        raise FileNotFoundError(f'Missing staged Plugins model catalog: {catalog}')
    with catalog.open(encoding='utf-8-sig', newline='') as stream:
        rows = [row for row in csv.DictReader(stream) if row['ID'] == 'mitsua-diffusion-one']
    if len(rows) != 1 or not re.fullmatch(r'[0-9a-f]{40}', rows[0]['Revision']):
        raise RuntimeError('Mitsua requires a pinned Plugins source revision')
    row = rows[0]
    folder = 'Downloaded/' + row['ID']
    return [dict(id=row['ID'], name=row['Name'], selection_kind='sd_model',
                 runtime='diffusers', model_runtime='diffusers', model_family='sd15',
                 model_path=folder, baked_diffusers_dir=folder,
                 repository=row['HuggingFace Repo'], revision=row['Revision'])]


def desktop_forge_model_status(root: Path) -> list[dict]:
    result = []
    for row in desktop_forge_generation_models():
        installed = native_generation_model(root / 'Models', row)
        result.append(dict(id=row['id'], name=row['name'], installed=installed is not None,
                           revision=row['revision'], acquisition='direct',
                           inference_verified=False))
    return result
