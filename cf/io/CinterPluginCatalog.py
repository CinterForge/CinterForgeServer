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
        if (len(parts) not in (2, 3) or any(not part or part.startswith('.') or
                part == '__MACOSX' or '\\' in part or ':' in part for part in parts)
                or parts[-1] != Path(parts[-1]).name or not parts[-1].endswith('.jpg')
                or '/'.join(parts[:-1]) not in ('Packs', 'Templates', 'Catalog/Packs', 'Catalog/Templates')
                or ('Packs' in parts and not re.fullmatch(r'PACK-[A-Za-z0-9][A-Za-z0-9_-]*\.jpg', parts[-1]))):
            raise RuntimeError(f'Unsafe Plugins distribution path: {relative}')
        checksum, size = record.get('sha256'), record.get('bytes')
        if (not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{64}', checksum)
                or type(size) is not int or size <= 0 or relative.casefold() in names
                or record.get('key') != f'CinterForgePlugins/Distribution/{channel}/Native/Objects/{checksum}/{relative}'):
            raise RuntimeError(f'Invalid Plugins distribution record: {relative}')
        names.add(relative.casefold())
        records[relative] = record
    for family in ('Packs', 'Templates'):
        full = {path for path in records if path.startswith(family + '/')}
        faces = {path.removeprefix('Catalog/') for path in records if path.startswith('Catalog/' + family + '/')}
        if not full or full != faces:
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
    faces = {path: record for path, record in records.items() if path.startswith('Catalog/')}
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
                   pack_metadata, extract_templates) -> dict:
    """Refresh installed selections only; never install catalog Pack faces.

    An installed Card is the payload itself. The manifest retains selected
    standalone templates and Pack-owned extracted template identities.
    """
    records = distribution_records(manifest)
    plugins = root / 'PlugIns'
    packs = plugins / 'Packs'
    templates = plugins / 'Templates'
    packs.mkdir(parents=True, exist_ok=True)
    templates.mkdir(parents=True, exist_ok=True)
    installed_path = plugins / INSTALLED_NAME
    old = json.loads(installed_path.read_text()) if installed_path.is_file() else {}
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
            if (previous.get('sha256') != checksum or current != target or
                    any(not _target(root, 'PlugIns/Templates/' + child).is_file() for child in children)):
                metadata = pack_metadata(current)
                if not metadata:
                    raise RuntimeError(f'Installed Card has no Pack payload: {name}')
                child_root = scratch / 'Children' / name
                child_root.mkdir(parents=True)
                children = extract_templates(current, child_root)
                for child in children:
                    if Path(child).name != child:
                        raise RuntimeError(f'Invalid extracted template: {child}')
                    source = child_root / child
                    dest = _target(root, 'PlugIns/Templates/' + child)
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
                                template_dests=children))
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
        for name in previous_children - children - selected_templates:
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


def runtime_sync(root: Path, packaged: Path | None, *, pack_metadata, extract_templates) -> None:
    """Use the same verified beta manifest with existing authorized R2 access.

    No dev credentials are bundled. Offline/native installs without a private
    transport use their verified local/bundled catalog and bundled base Cards.
    An explicit HTTPS distribution endpoint can supply authorized downloads.
    """
    from urllib.request import urlopen
    from urllib.parse import urlsplit, quote
    channel = os.environ.get('CINTERFORGE_PLUGIN_CHANNEL', 'beta')
    if channel not in ('beta', 'internal'):
        raise RuntimeError(f'Unsupported Plugins channel: {channel}')
    prefix = f'CinterForgePlugins/Distribution/{channel}/Native/'
    url = os.environ.get('CINTERFORGE_PLUGIN_DISTRIBUTION_URL', '').rstrip('/')
    config = Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or os.environ.get('CINTER_CLOUDFLARE_CONFIG') or Path.home() / 'cfdev/config.json')
    transport = None
    if url:
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise RuntimeError('Plugins distribution requires an authorized HTTPS endpoint')
        with urlopen(url + '/manifest.json', timeout=30) as response:
            manifest = json.load(response)
    elif config.is_file():
        from cf.build_cinterforge.publishing import cloudflare_r2_sync as transport
        cfg = transport._load_config(config, 'auto', required_bucket='cdn-assets-dev')
        _, _, body = transport._request(cfg, 'GET', key=prefix + 'manifest.json')
        manifest = json.loads(body)
    else:
        local = root / 'Catalog' / MANIFEST_NAME
        bundled = packaged / MANIFEST_NAME if packaged else None
        manifest_path = local if local.is_file() else bundled
        if not manifest_path or not manifest_path.is_file():
            raise RuntimeError('Plugins distribution manifest not installed; run Plugins Setup or use an authorized distribution')
        manifest = json.loads(manifest_path.read_text())
    if manifest.get('channel') != channel:
        raise RuntimeError('Plugins distribution channel mismatch')
    base_templates = packaged.parent / 'PlugIns/Templates' if packaged else None

    def fetch(record, target):
        relative = record['path']
        source = None
        if packaged and relative.startswith('Catalog/'):
            source = packaged / relative.removeprefix('Catalog/')
        elif base_templates and relative.startswith('Templates/'):
            source = base_templates / Path(relative).name
        if source and matches(source, record):
            shutil.copyfile(source, target)
        elif url:
            suffix = record['key'].removeprefix(prefix)
            with urlopen(url + '/' + quote(suffix, safe='/'), timeout=120) as response, target.open('wb') as output:
                shutil.copyfileobj(response, output)
        elif transport:
            transport._get_file(cfg, record['key'], target, expected_size=record['bytes'])
        else:
            raise RuntimeError(f'Installed Plugins update requires authorized download: {relative}')

    sync_catalog(root, manifest, fetch)
    sync_installed(root, manifest, fetch, bundled_templates=base_templates,
                   pack_metadata=pack_metadata, extract_templates=extract_templates)
