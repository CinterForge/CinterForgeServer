"""Persistent, server-wide Bedrock allowlist and operator policy.

The policy belongs to the Bedrock *installation*, never to a world. Bedrock's
native allowlist.json and permissions.json are reconciled under its one Run
root. Xbox XUIDs are learned only from authenticated Bedrock server join logs;
name-only operators remain pending until their XUID is known.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import time
from typing import Callable
from urllib.parse import urlparse
import urllib.request
import shlex
import shutil
import tempfile
import uuid
import zipfile

_SCHEMA = 'cinterforge.bedrock.server-access.v1'
_NAME = re.compile(r'[A-Za-z0-9_ .-]{1,32}\Z')
_JOIN = re.compile(r'Player (?:connected:|Spawned:)\s*(.+?)[, ]+xuid:\s*(\d+)', re.I)
_LOG_PREFIX = re.compile(r'^\[\d{4}-\d\d-\d\d [^]]+\s+(?:INFO|WARN|ERROR)\]\s*')
_SAY = re.compile(r'^(?:\[([^]\r\n]{1,32})\]|<([^>\r\n]{1,32})>)\s+(.{1,240})$')
_SCRIPT_EVENT = re.compile(r'CINTERFORGE_MC_STATUS:(\{[^\r\n]{1,2048}\})')


def _name(value: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value) or value != value.strip() or not value.strip():
        raise ValueError('Expected an Xbox gamertag (1–32 characters, letters, numbers, spaces, _ . -)')
    return value


def _legacy_allowlist(data) -> list[dict] | None:
    """Recognize old allowlist representations without discarding player data.

    The Bedrock Dedicated Server requires a JSON array of player objects.
    Convert only unambiguous representations and back up the original bytes.
    """
    if data is None or data == {}:
        return []
    if isinstance(data, dict):
        if 'name' in data and set(data).issubset({'name', 'xuid', 'ignoresPlayerLimit'}):
            data = [data]
        else:
            recognized = [key for key in ('players', 'allowlist', 'whitelist', 'entries') if key in data]
            if len(recognized) != 1:
                return None
            data = data[recognized[0]]
    if not isinstance(data, list):
        return None
    result = []
    for item in data:
        if isinstance(item, str):
            if not _NAME.fullmatch(item) or item != item.strip() or not item.strip():
                return None
            result.append({'ignoresPlayerLimit': False, 'name': item})
        elif isinstance(item, dict):
            if not isinstance(item.get('name'), str) or not _NAME.fullmatch(item['name']):
                return None
            result.append(dict(item))
        else:
            return None
    return result


def _read_list(path: Path) -> list[dict]:
    if path.is_symlink():
        raise RuntimeError('Refusing linked Bedrock access file: ' + str(path))
    if not path.is_file():
        return []
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f'Invalid JSON in Bedrock access file {path}: {exc}; original preserved') from exc
    if isinstance(data, list) and all(isinstance(item, dict) for item in data):
        for index, item in enumerate(data):
            if path.name == 'allowlist.json':
                name = item.get('name')
                if not isinstance(name, str) or not _NAME.fullmatch(name):
                    raise RuntimeError(f'Unrecognized Bedrock allowlist entry {index} in {path}; '
                                       'original preserved (no players discarded)')
            elif path.name == 'permissions.json' and not str(item.get('xuid', '')).isdigit():
                raise RuntimeError(f'Unrecognized Bedrock permissions entry {index} in {path}; '
                                   'original preserved (no permissions discarded)')
        return data
    if path.name != 'allowlist.json':
        raise RuntimeError(f'Invalid Bedrock access file {path}: expected JSON array of objects, '
                           f'got {type(data).__name__}; original preserved')
    migrated = _legacy_allowlist(data)
    if migrated is None:
        raise RuntimeError(f'Unrecognized Bedrock allowlist format in {path}: '
                           f'got {type(data).__name__}; original preserved. '
                           'Expected an array of player objects or a recognized legacy player list.')
    # A successful recognition must never silently replace a user's older
    # allowlist. Preserve the exact original bytes before making it BDS-native.
    backup = path.with_name(path.name + '.before-CinterForge-' + uuid.uuid4().hex[:12] + '.bak')
    with backup.open('xb') as handle:
        handle.write(raw)
        handle.flush()
        os.fsync(handle.fileno())
    _atomic_json(path, migrated)
    return migrated


def _atomic_json(path: Path, data) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError('Refusing linked Bedrock access path: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '-' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


TERMINAL_RESOURCE_PACK_MEMBERS = (
    'manifest.json', 'textures/item_texture.json', 'ui/server_form.json', 'ui/scoreboards.json',
    *(f'textures/items/cinter_terminal_{size}.png'
      for size in ('1', '2', '3', '4', 'sm', 'med', 'lg', 'xl')),
)


def validate_pack_dependency(manifest: dict, required: dict,
                             manifest_path: Path, dependency_path: Path) -> None:
    """Require the exact dependency UUID/version and diagnose mixed pack inputs."""
    expected = {'uuid': required['uuid'], 'version': required['version']}
    dependencies = manifest.get('dependencies', [])
    matches = [entry for entry in dependencies if isinstance(entry, dict)
               and entry.get('uuid') == required['uuid']]
    if matches != [expected]:
        raise RuntimeError(
            f"CinterForge pack dependency mismatch: {manifest_path} "
            f"(version={manifest['header']['version']}) declares {matches!r}; "
            f"{dependency_path} requires {expected!r}. "
            "Restore the matching authored pack set; rebuild/stage Server before "
            "CraftMaster Setup/Build/Stage. No world deletion or purge needed.")


def _essentials_sdk(data, builds=None, server_sdk=None):
    if server_sdk is not None:
        return Path(server_sdk)
    data = Path(data)
    if (data/'ServerSDK/Manifest.json').is_file():
        return data/'ServerSDK'
    if builds is None:
        builds = os.environ.get('CINTER_BUILDS_ROOT') or data.parent.parent/'Builds'
    return Path(builds)/'Applications/CinterForgeServer/ServerSDK/Stage/ServerSDK'


def authored_essentials_roots(data: Path, builds: Path | None = None, *, server_sdk=None) -> dict[str, Path]:
    sdk = _essentials_sdk(data, builds, server_sdk)
    roots = {name: sdk/'Bedrock/Packs'/name for name in ('bedrock_status_bridge', 'bedrock_terminal_resources', 'bedrock_testgrounds')}
    for root in roots.values():
        manifest = root/'manifest.json'
        if not manifest.is_file() or any(p.is_symlink() for p in (manifest,*manifest.parents)):
            raise RuntimeError('Missing or linked ServerSDK Essentials manifest: '+str(manifest))
    return roots


SERVER_BRIDGE_SCRIPTS = ('Events.js','Status.js','PlayerPositions.js','Inventory.js','Forms.js','Observations.js')
RUNTIME_BRIDGE_SCRIPTS = ('TerminalGeometry.js','StoragePolicy.js','SpatialPolicy.js')


def authored_essentials_sources(data: Path, builds: Path | None = None, *, server_sdk=None, runtime_sdk=None, runtime_policy_source=None) -> dict[str, Path]:
    """One verified ServerSDK closure for both native pack producers."""
    sdk = _essentials_sdk(data, builds, server_sdk)
    manifest = sdk/'Manifest.json'
    if not manifest.is_file() or any(p.is_symlink() for p in (manifest,*manifest.parents)):
        raise RuntimeError('ServerSDK not staged: '+str(sdk))
    release = json.loads(manifest.read_text('utf-8'))
    if release.get('schema') != 'cinterforge.server-sdk.v1' or not isinstance(release.get('files'),dict):
        raise RuntimeError('Invalid ServerSDK manifest: '+str(manifest))
    sources = {}
    def add(name, path):
        relative = path.relative_to(sdk).as_posix()
        if (name in sources or not path.is_file() or any(p.is_symlink() for p in (path,*path.parents))
                or hashlib.sha256(path.read_bytes()).hexdigest() != release['files'].get(relative)):
            raise RuntimeError('Duplicate or unverified Essentials member: '+str(path))
        sources[name] = path
    for pack, root in authored_essentials_roots(data, builds, server_sdk=sdk).items():
        for path in sorted(root.rglob('*')):
            rel = path.relative_to(root)
            if any(p.startswith('.') or p in ('__MACOSX','__pycache__','Icon\r') for p in rel.parts): continue
            if path.is_symlink(): raise RuntimeError('Linked Essentials member: '+str(path))
            if path.is_file(): add(pack+'/'+rel.as_posix(),path)
    for name in SERVER_BRIDGE_SCRIPTS:
        add('bedrock_status_bridge/scripts/'+name,sdk/'Bedrock'/name)
    for name in RUNTIME_BRIDGE_SCRIPTS:
        add('bedrock_status_bridge/scripts/'+name,sdk/'Bedrock/JavaScript'/name)
    return sources


def validate_essentials_dependencies(data: Path, *, authored_roots=None) -> None:
    """Preflight all three authored or extracted manifests, without world writes."""
    roots = authored_roots if authored_roots is not None else {name: data / name for name in ('bedrock_status_bridge', 'bedrock_terminal_resources', 'bedrock_testgrounds')}
    behavior, resource, fixture = (roots[name] / 'manifest.json' for name in ('bedrock_status_bridge', 'bedrock_terminal_resources', 'bedrock_testgrounds'))
    def load(path):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError('Missing or linked pack manifest: ' + str(path))
        return json.loads(path.read_text('utf-8'))
    bp, rp, tp = load(behavior), load(resource), load(fixture)
    validate_pack_dependency(bp, rp['header'], behavior, resource)
    validate_pack_dependency(tp, bp['header'], fixture, behavior)


def install_world_status_bridge(server_root: Path, target: Path, authored: Path) -> None:
    """Install the same packaged communications assets into an isolated managed world."""
    # Validate the full authored resource pack before changing either world registry.
    resources = authored.parent / 'bedrock_terminal_resources'
    for member in TERMINAL_RESOURCE_PACK_MEMBERS:
        path = resources / member
        if not path.is_file() or path.is_symlink():
            raise RuntimeError('Packaged Terminal resource missing: ' + str(path) +
                               '; rebuild and stage the owning Server and CraftMaster products')
    resource_manifest = json.loads((resources / 'manifest.json').read_text('utf-8'))['header']
    manifest_file = authored / 'manifest.json'
    assets = ('manifest.json', 'scripts/main.js', 'items/terminal.json', *(f'items/terminal_{key}.json' for key in ('1','2','3','4','sm','med','lg','xl')))
    if any(not (authored / name).is_file() or (authored / name).is_symlink() for name in assets):
        raise RuntimeError('Packaged CinterForge Minecraft status bridge is missing')
    manifest = json.loads(manifest_file.read_text('utf-8'))
    validate_pack_dependency(manifest, resource_manifest, manifest_file, resources / 'manifest.json')
    if tuple(manifest['header']['version']) >= (1, 0, 21):
        assets += ('items/graphic_novel.json', 'items/card.json', 'items/binder.json',
                   'blocks/collection.json', 'blocks/magazine_rack.json')
        extra_resources = ('blocks.json', 'textures/terrain_texture.json', 'texts/en_US.lang',
                           *(f'textures/items/cinter_{name}.png' for name in ('graphic_novel', 'card', 'binder')),
                           *(f'textures/blocks/cinter_{name}_{face}.png' for name in ('collection', 'magazine_rack') for face in ('front', 'side')))
        if any(not (authored / name).is_file() or (authored / name).is_symlink() for name in assets):
            raise RuntimeError('Incomplete CinterForge Essentials object definitions')
        if any(not (resources / name).is_file() or (resources / name).is_symlink() for name in extra_resources):
            raise RuntimeError('Incomplete CinterForge Essentials object textures')
    if tuple(manifest['header']['version']) >= (1, 0, 25):
        assets += ('items/cinter_spawn_egg.json', 'items/cinterforge.json', 'entities/cinter.json', 'trading/economy_trades/cinter.json')
    if tuple(manifest['header']['version']) >= (1, 0, 26):
        assets += ('scripts/storage.js', 'entities/collection_visual.json', 'entities/magazine_rack_visual.json')
        for name in ('entity/collection_visual.entity.json', 'entity/magazine_rack_visual.entity.json',
                     'models/entity/cinter_storage.geo.json', 'animations/cinter_storage.animation.json',
                     'render_controllers/cinter_storage.render_controllers.json', 'textures/entity/cinter_storage.png'):
            if not (resources / name).is_file() or (resources / name).is_symlink():
                raise RuntimeError('Missing CinterForge storage resource: ' + name)
    if tuple(manifest['header']['version']) >= (1, 0, 27):
        assets += ('entities/cinterforge_visual.json', 'blocks/cinterforge_upper.json')
        for name in ('entity/cinterforge_visual.entity.json', 'textures/entity/cinter_arcade.png', 'textures/blocks/cinter_arcade_upper.png'):
            if not (resources / name).is_file() or (resources / name).is_symlink():
                raise RuntimeError('Missing CinterForge Arcade resource: ' + name)
    if tuple(manifest['header']['version']) >= (1, 0, 35):
        assets += ('scripts/npc_ui.js',)
    if tuple(manifest['header']['version']) >= (1, 0, 36):
        assets += ('scripts/Scoreboard.js',)
    if any(not (authored / name).is_file() or (authored / name).is_symlink() for name in assets):
        raise RuntimeError('Incomplete CinterForge Essentials pack')
    if "from './Events.js'" in (authored / 'scripts/main.js').read_text('utf-8'):
        required_scripts = ('terminal.js', *[name for name in SERVER_BRIDGE_SCRIPTS if name not in ('Forms.js','Observations.js')])
        if "from './Forms.js'" in (authored / 'scripts/npc_ui.js').read_text('utf-8'):
            required_scripts += ('Forms.js',)
        for script, imported in (('npc_ui.js','Observations.js'), ('npc_ui.js','SpatialPolicy.js'),
                                 ('storage.js','StoragePolicy.js'), ('terminal.js','TerminalGeometry.js')):
            if ("from './"+imported+"'") in (authored/'scripts'/script).read_text('utf-8'):
                required_scripts += (imported,)
        for name in required_scripts:
            member = authored / 'scripts' / name
            if not member.is_file() or member.is_symlink():
                raise RuntimeError('Incomplete native bridge script: ' + str(member))
    # The behavior pack has more than the original Terminal items. Copy its
    # complete authored tree, just as the resource pack installer already does.
    all_assets = []
    for member in authored.rglob('*'):
        if member.is_symlink(): raise RuntimeError('Linked authored Essentials member: ' + str(member))
        relative = member.relative_to(authored)
        if member.is_file() and not any(part.startswith('.') or part == '__pycache__' for part in relative.parts):
            all_assets.append(relative.as_posix())
    assets = tuple(sorted(all_assets))
    pack_id = manifest['header']['uuid']
    version = manifest['header']['version']
    destination = server_root / 'behavior_packs' / 'cinterforge-status-bridge'
    if destination.parent.is_symlink():
        raise RuntimeError('Refusing symlinked Bedrock behavior-packs root')
    for folder in (destination, *(destination / name for name in sorted({str(Path(asset).parent) for asset in assets if Path(asset).parent != Path('.')}))):
        for parent in (folder, *folder.parents):
            if parent == destination.parent: break
            if parent.is_symlink(): raise RuntimeError('Refusing symlinked Bedrock status bridge directory')
        folder.mkdir(parents=True, exist_ok=True)
    for name in assets:
        source, output = authored / name, destination / name
        if output.is_symlink():
            raise RuntimeError('Refusing symlinked Bedrock status bridge asset')
        if not output.is_file() or output.read_bytes() != source.read_bytes():
            output.write_bytes(source.read_bytes())

    registry_path = target / 'world_behavior_packs.json'
    if registry_path.is_symlink():
        raise RuntimeError('Refusing symlinked world behavior-pack registry')
    entries = json.loads(registry_path.read_text('utf-8')) if registry_path.is_file() else []
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise RuntimeError('Invalid existing Bedrock world behavior-pack registry: ' + str(registry_path))
    entry = {'pack_id': pack_id, 'version': version}
    current = [item for item in entries if item.get('pack_id') != pack_id]
    current.append(entry)
    if entries != current:
        temporary = registry_path.with_name(registry_path.name + '-' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(current, indent=2) + '\n', encoding='utf-8')
            os.replace(temporary, registry_path)
        finally:
            temporary.unlink(missing_ok=True)

    resource_destination = server_root / 'resource_packs' / 'cinterforge-terminal-resources'
    if resource_destination.parent.is_symlink() or resource_destination.is_symlink():
        raise RuntimeError('Refusing linked Terminal resource pack')
    for source in resources.rglob('*'):
        if source.is_symlink(): raise RuntimeError('Linked authored Terminal resource')
        if not source.is_file(): continue
        output = resource_destination / source.relative_to(resources)
        for parent in (output, *output.parents):
            if parent == resource_destination.parent: break
            if parent.is_symlink(): raise RuntimeError('Linked installed Terminal resource')
        output.parent.mkdir(parents=True, exist_ok=True)
        if not output.is_file() or output.read_bytes() != source.read_bytes(): output.write_bytes(source.read_bytes())
    registry_path = target / 'world_resource_packs.json'
    if registry_path.is_symlink(): raise RuntimeError('Linked world resource registry')
    entries = json.loads(registry_path.read_text('utf-8')) if registry_path.is_file() else []
    if not isinstance(entries,list) or any(not isinstance(item,dict) for item in entries): raise RuntimeError('Invalid resource registry')
    entry = {'pack_id':resource_manifest['uuid'],'version':resource_manifest['version']}
    # The built-in form and item atlas must take precedence over other packs.
    current = [entry] + [item for item in entries if item.get('pack_id') != entry['pack_id']]
    if current != entries:
        temporary = registry_path.with_name(registry_path.name + '-' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(current,indent=2)+'\n',encoding='utf-8')
            os.replace(temporary,registry_path)
        finally: temporary.unlink(missing_ok=True)


def install_testgrounds_pack(server_root: Path, target: Path, authored: Path) -> None:
    """Enable the optional fixture pack on a stopped world; never generate blocks here."""
    manifest_path = authored / 'manifest.json'
    script_path = authored / 'scripts/main.js'
    essentials_path = authored.parent / 'bedrock_status_bridge/manifest.json'
    for path in (manifest_path, script_path, essentials_path):
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise RuntimeError('Missing or linked built-in pack member: ' + str(path))
    manifest = json.loads(manifest_path.read_text('utf-8'))
    essentials = json.loads(essentials_path.read_text('utf-8'))['header']
    header = manifest['header']
    if header['name'] != 'CinterForge Test Grounds':
        raise RuntimeError('Unexpected Test Grounds pack name: ' + str(header['name']))
    validate_pack_dependency(manifest, essentials, manifest_path, essentials_path)
    registry = target / 'world_behavior_packs.json'
    if registry.is_symlink() or not registry.is_file():
        raise RuntimeError('Install CinterForge Essentials before Test Grounds')
    entries = json.loads(registry.read_text('utf-8'))
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise RuntimeError('Invalid Bedrock behavior-pack registry')
    if {'pack_id': essentials['uuid'], 'version': essentials['version']} not in entries:
        raise RuntimeError('Install CinterForge Essentials before Test Grounds')
    dest = server_root / 'behavior_packs/cinterforge-testgrounds'
    for path in (dest.parent, dest, dest / 'scripts'):
        if path.is_symlink():
            raise RuntimeError('Linked installed Test Grounds directory')
        path.mkdir(parents=True, exist_ok=True)
    for source, output in ((manifest_path, dest / 'manifest.json'), (script_path, dest / 'scripts/main.js')):
        if output.is_symlink():
            raise RuntimeError('Linked installed Test Grounds member')
        if not output.is_file() or source.read_bytes() != output.read_bytes():
            shutil.copy2(source, output)
    current = [item for item in entries if item.get('pack_id') != header['uuid']]
    current.append({'pack_id': header['uuid'], 'version': header['version']})
    if current != entries:
        _atomic_json(registry, current)


def extract_bedrock_archive(archive: Path, target: Path, *, max_uncompressed_bytes: int) -> None:
    """Existing Bedrock ZIP extraction, shared with the standalone runtime."""
    with zipfile.ZipFile(archive) as source_archive:
        archive_entries = source_archive.infolist()
        if len(archive_entries) > 25000:
            raise ValueError('Bedrock archive has too many entries')

        total_uncompressed_bytes = sum(entry.file_size for entry in archive_entries)
        if total_uncompressed_bytes > max_uncompressed_bytes:
            raise ValueError('Bedrock archive uncompressed size exceeds limit')

        resolved_destination_root = target.resolve()
        for archive_entry in archive_entries:
            entry_name = archive_entry.filename.replace('\\', '/')
            relative_entry_path = Path(entry_name)
            is_zip_symlink = (
                (archive_entry.external_attr >> 16) & 0o170000
            ) == 0o120000
            if (
                relative_entry_path.is_absolute()
                or '..' in relative_entry_path.parts
                or not entry_name
                or is_zip_symlink
            ):
                raise ValueError('Bedrock archive contains a traversal or symlink entry')

            extracted_path = (target / relative_entry_path).resolve()
            if not extracted_path.is_relative_to(resolved_destination_root):
                raise ValueError('Bedrock archive escapes installation root')

        source_archive.extractall(target)



def _pack_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def direct_world_name(source: Path) -> str:
    """Use the portable actual save folder, never a hash, for direct hosting."""
    name = Path(source).name
    if (not name or name in ('.', '..') or name != name.strip() or name.endswith('.')
            or any(ord(c) < 32 or c in '\\/:*?"<>|' for c in name)
            or len(name.encode('utf-8')) > 240):
        raise ValueError('Invalid direct Bedrock save folder: ' + repr(name))
    return name


def direct_world_references(server_root: Path, source: Path) -> tuple[Path, Path]:
    source = Path(source)
    worlds = server_root / 'worlds'
    legacy = 'CinterForge-' + hashlib.sha256(str(source).encode('utf-8')).hexdigest()[:12]
    return worlds / direct_world_name(source), worlds / legacy


def managed_world_target(server_root: Path, target: Path, *, direct_source: Path | None = None) -> Path:
    """Resolve only the exact, explicitly selected Linux hosting alias.

    Ordinary desktop managed-world paths retain the original no-link policy.
    The alias lives outside the portable save; pack and NBT edits use the real
    world directory, never an arbitrary or transitively linked path.
    """
    if (any(p.is_symlink() for p in (server_root, *server_root.parents, target.parent))
            or not server_root.is_dir() or target.parent != server_root / 'worlds'):
        raise RuntimeError('Expected a managed Bedrock world directly inside the server worlds directory')
    if direct_source is None:
        if target.is_symlink() or not target.is_dir():
            raise RuntimeError('Expected a managed Bedrock world directly inside the server worlds directory')
        return target
    source = Path(direct_source)
    named, legacy = direct_world_references(server_root, source)
    if (not source.is_absolute() or any(p.is_symlink() for p in (source, *source.parents))
            or not target.is_symlink() or target not in (named, legacy)
            or target.resolve(strict=True) != source or not source.is_dir()
            or not (source/'level.dat').is_file() or not (source/'db').is_dir()
            or any(p.is_symlink() for p in source.rglob('*'))):
        raise RuntimeError('Unsafe direct Bedrock world alias')
    return source



def world_story_pack(world: Path):
    """Resolve one save-owned Story bundle, independent of optional Add-Ons."""
    world = Path(world)
    # Converted Bedrock cache may be selected directly; canonical Java save
    # remains the owner of the Story binding and exported resource archive.
    if world.parent.name == 'Bedrock' and world.parent.parent.name == 'CinterForge':
        original = world.parent.parent.parent
        if (original/'level.dat').is_file():
            world = original
    root = world/'CinterForge'
    bundle, design = root/'StoryPacks.zip', root/'WorldDesign.json'
    if not bundle.exists() and not bundle.is_symlink():
        return None
    if any(p.is_symlink() for p in (bundle, design, root, world, *world.parents)):
        raise RuntimeError('Linked world Story pack')
    if not design.is_file() or not bundle.is_file():
        raise RuntimeError('Story pack requires a world design binding')
    with zipfile.ZipFile(bundle) as archive:
        names = ['ItemBindings.json','JavaResources.zip','BedrockBehavior.mcpack','BedrockResources.mcpack']
        if sorted(archive.namelist()) != sorted(names) or sum(i.file_size for i in archive.infolist()) > 128*1024**2:
            raise RuntimeError('Invalid world Story pack members')
        receipt = json.loads(archive.read('ItemBindings.json'))
        story = receipt.get('story')
        if (receipt.get('schema') != 'cinterforge.story.item-bindings.v1' or not isinstance(story,str)
                or not re.fullmatch(r'STORY-[A-Za-z0-9_-]{1,121}',story)
                or json.loads(design.read_text('utf-8')).get('story_id') != story
                or set(receipt.get('archives',{})) != set(names[1:])):
            raise RuntimeError('World Story pack identity mismatch')
        for name in names[1:]:
            if hashlib.sha256(archive.read(name)).hexdigest() != receipt['archives'][name]:
                raise RuntimeError('World Story pack member differs: '+name)
    return bundle, receipt


def command_story_item(raw):
    """Explicit command visibility for Story-owned native item definitions.

    Older item formats have had a native command-enumeration bug when the
    menu category is absent or none. Do not change the item ID, texture or
    gameplay semantics. Explicit visible categories are retained.
    """
    item = json.loads(raw)
    description = item['minecraft:item']['description']
    category = description.get('menu_category') or {}
    if not isinstance(category, dict):
        raise ValueError('Invalid Story item menu category')
    updated = dict(category)
    if updated.get('category') in (None, 'none'):
        updated['category'] = 'items'
        updated.pop('group', None)
    updated['is_hidden_in_commands'] = False
    if updated == category:
        return raw
    description['menu_category'] = updated
    return (json.dumps(item, indent=2, ensure_ascii=False)+'\n').encode('utf-8')


def install_world_story_pack(server_root, target, source_world, *, report=lambda message: None, direct_source=None):
    """Register Story packs independently from a player's selected Add-On."""
    try:
        resolved = world_story_pack(source_world)
        record = None
        bundle = None
        bound_items = set()
        if resolved:
            bundle, receipt = resolved
            record = {'name':receipt['story'], 'sha256':_pack_sha256(bundle),'bytes':bundle.stat().st_size}
            bound_items = {row['bedrock']['item'] for row in receipt['items'].values()}
            bound_items.update(row['item'] for row in receipt.get('graphic_novels', {}).values())
        install_selected_world_pack(server_root,target,record,bundle,report=report,
                                    direct_source=direct_source,story=True,story_items=bound_items)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, zipfile.BadZipFile) as error:
        report('Story resources unavailable; starting Bedrock anyway: '+str(error))


def install_selected_world_pack(server_root: Path, target: Path, record: dict | None,
                                source: Path | None = None, *, report=lambda message: None, direct_source: Path | None = None, story=False, story_items=None) -> None:
    """Install/remove a verified Add-On on a stopped, backed-up managed world.

    Retain the existing selection receipt and unrelated world-native packs.
    Both desktop and standalone preparation call this implementation.
    """
    target = managed_world_target(server_root, target, direct_source=direct_source)
    if record is not None and (not isinstance(record, dict)
            or not isinstance(record.get('name'), str) or not record['name'].strip()
            or not re.fullmatch(r'[0-9a-f]{64}', str(record.get('sha256', '')))
            or type(record.get('bytes')) is not int or record['bytes'] <= 0):
        raise RuntimeError('Invalid selected world pack record')
    previous_receipt = target / ('cinterforge-story-pack.json' if story else 'cinterforge-selected-pack.json')
    if previous_receipt.is_symlink():
        raise RuntimeError('Unsafe Bedrock pack receipt')
    previous = (json.loads(previous_receipt.read_text('utf-8'))
                if previous_receipt.is_file() else {})
    old = previous.get('entries', [])
    if not isinstance(old, list):
        raise RuntimeError('Invalid previously applied pack state')
    registries = {}
    for kind, filename in (('behavior', 'world_behavior_packs.json'), ('resource', 'world_resource_packs.json')):
        path = target / filename
        if path.is_symlink():
            raise RuntimeError('Unsafe Bedrock pack registry')
        entries = json.loads(path.read_text('utf-8')) if path.is_file() else []
        if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
            raise RuntimeError('Invalid Bedrock pack registry')
        registries[kind] = entries
    additions: list[tuple[str, dict]] = []
    if record:
        if (source is None or source.is_symlink() or not source.is_file() or
                source.stat().st_size != record['bytes'] or
                _pack_sha256(source) != record['sha256']):
            raise RuntimeError('Selected world pack is missing or failed SHA-256 verification')
        with tempfile.TemporaryDirectory(prefix='bedrock-pack-', dir=server_root) as scratch:
            temp = Path(scratch)
            with zipfile.ZipFile(source) as addon:
                nested = [row for row in addon.infolist() if row.filename.lower().endswith('.mcpack') and not row.is_dir()]
                if not nested or len(nested) > 32:
                    raise RuntimeError('Selected Add-On must contain 1–32 .mcpack archives')
                if sum(row.file_size for row in nested) > 4 * 1024**3:
                    raise RuntimeError('Selected pack exceeds unpacked size limit')
                for index, member in enumerate(nested):
                    embedded = temp / ('module-' + str(index) + '.mcpack')
                    with addon.open(member) as reader, embedded.open('wb') as output:
                        shutil.copyfileobj(reader, output, length=1024 * 1024)
                    extracted = temp / ('unpacked-' + str(index))
                    extracted.mkdir()
                    extract_bedrock_archive(embedded, extracted, max_uncompressed_bytes=4 * 1024**3)
                    roots = [extracted] if (extracted / 'manifest.json').is_file() else [
                        row for row in extracted.iterdir() if row.is_dir() and (row / 'manifest.json').is_file()]
                    if len(roots) != 1:
                        raise RuntimeError('Pack module must contain exactly one manifest.json')
                    manifest = json.loads((roots[0] / 'manifest.json').read_text('utf-8'))
                    header = manifest.get('header') or {}
                    pack_id, version = header.get('uuid'), header.get('version')
                    modules = manifest.get('modules') or []
                    if (not isinstance(pack_id, str) or not re.fullmatch(r'[0-9a-fA-F-]{36}', pack_id)
                            or not isinstance(version, list) or len(version) != 3 or
                            any(type(v) is not int or v < 0 for v in version)):
                        raise RuntimeError('Selected pack has an invalid UUID/version')
                    kinds = {m.get('type') for m in modules if isinstance(m, dict)}
                    kind = 'resource' if 'resources' in kinds else 'behavior' if kinds.intersection(('data', 'script')) else None
                    if kind is None:
                        raise RuntimeError('Pack module has no behavior/resource modules')
                    # The client downloads resource textures; behavior code
                    # remains on this server. Validate its declared entry
                    # before registering a seemingly successful Add-On.
                    if kind == 'behavior':
                        for module in modules:
                            if not isinstance(module, dict) or module.get('type') != 'script':
                                continue
                            entry = module.get('entry')
                            if (not isinstance(entry, str) or not entry.endswith(('.js', '.mjs'))
                                    or not re.fullmatch(r'[A-Za-z0-9_./-]+', entry)
                                    or any(part in ('', '.', '..') for part in entry.split('/'))
                                    or not (roots[0] / entry).is_file()):
                                raise RuntimeError('Selected behavior pack is missing declared script: ' + str(entry))
                    if story and kind == 'behavior' and story_items is not None:
                        # Migrate old save-owned pack archives on installation;
                        # never rewrite the authored source or attached ZIP.
                        found = set()
                        migrated = False
                        for item_path in sorted((roots[0]/'items').rglob('*.json')):
                            if any(part.startswith('.') or part == '__MACOSX' for part in item_path.relative_to(roots[0]).parts):
                                continue
                            raw = item_path.read_bytes()
                            identity = json.loads(raw)['minecraft:item']['description']['identifier']
                            if identity not in story_items:
                                continue
                            if identity in found:
                                raise RuntimeError('Duplicate bound Story item: '+identity)
                            found.add(identity)
                            updated = command_story_item(raw)
                            if updated != raw:
                                item_path.write_bytes(updated)
                                migrated = True
                            report('CINTER_STORY_ITEM_INSTALLED id='+identity)
                        if found != story_items:
                            raise RuntimeError('Missing bound Story item definitions: '+', '.join(sorted(story_items-found)))
                        if migrated:
                            # Native pack caches key on UUID/version. Register the
                            # deterministic migrated version, not the old version.
                            version = [version[0], version[1], version[2]+1]
                            header['version'] = version
                            for module in modules:
                                module['version'] = version
                            (roots[0]/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
                            report('CINTER_STORY_ITEM_COMMAND_VISIBILITY_MIGRATED version='+'.'.join(map(str,version)))
                    other_receipt = target / ('cinterforge-selected-pack.json' if story else 'cinterforge-story-pack.json')
                    if other_receipt.is_symlink():
                        raise RuntimeError('Unsafe other pack receipt')
                    if other_receipt.is_file() and any(row.get('pack_id') == pack_id for row in
                            json.loads(other_receipt.read_text('utf-8')).get('entries',[])):
                        raise RuntimeError('Story and optional Add-On share a pack UUID')
                    key = ('cinterforge-story-' + pack_id.lower() if story else
                           'cinterforge-selected-' + record['sha256'][:12] + '-' + str(index))
                    root = server_root / (kind + '_packs')
                    if root.is_symlink():
                        raise RuntimeError('Unsafe managed pack root')
                    root.mkdir(parents=True, exist_ok=True)
                    destination = root / key
                    if destination.is_symlink():
                        raise RuntimeError('Unsafe managed selected-pack directory')
                    if story and destination.exists():
                        # Stable UUID directory: update only our own module,
                        # avoiding stale duplicate UUIDs on the next launch.
                        if not destination.is_dir() or any(p.is_symlink() for p in destination.rglob('*')):
                            raise RuntimeError('Unsafe existing Story pack')
                        previous_header = json.loads((destination/'manifest.json').read_text('utf-8'))['header']
                        if previous_header['uuid'] != pack_id:
                            raise RuntimeError('Story pack directory has another owner')
                        pending = temp / ('ready-'+str(index))
                        backup = temp / ('backup-'+str(index))
                        shutil.copytree(roots[0],pending,symlinks=False)
                        destination.rename(backup)
                        try:
                            pending.rename(destination)
                        except BaseException:
                            backup.rename(destination)
                            raise
                    elif not destination.exists():
                        shutil.copytree(roots[0], destination, symlinks=False)
                    additions.append((kind, {'pack_id': pack_id, 'version': version}))
    if record and not any(kind == 'behavior' for kind, _ in additions):
        raise RuntimeError('Selected Add-On has no server behavior pack; resource download alone cannot provide items or commands')
    if record:
        behavior = sum(kind == 'behavior' for kind, _ in additions)
        resources = sum(kind == 'resource' for kind, _ in additions)
        report(f'CINTER_ADDON_VALIDATED name={record["name"]} '
                         f'archive_bytes={record["bytes"]} behavior_packs={behavior} resource_packs={resources}')
    # Commit the manifest registrations after the modules themselves were
    # prepared. Unknown user/addon entries and the status bridge survive.
    for kind, filename in (('behavior', 'world_behavior_packs.json'),
                           ('resource', 'world_resource_packs.json')):
        path = target / filename
        entries = registries[kind]
        removed_ids = {row['pack_id'] for row in old if isinstance(row, dict) and
                       row.get('kind') == kind and isinstance(row.get('pack_id'), str)}
        updated = [row for row in entries if row.get('pack_id') not in removed_ids]
        for category, entry in additions:
            if category == kind:
                updated = [row for row in updated if row.get('pack_id') != entry['pack_id']]
                updated.append(entry)
        temporary = path.with_name(filename + '-' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(updated, indent=2) + '\n', encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    active = {'schema': 'cinterforge.terminal.applied-pack.v1',
              'name': record['name'] if record else None,
              'entries': [{'kind': kind, **entry} for kind, entry in additions]}
    temporary = previous_receipt.with_name(previous_receipt.name + '-' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(active, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, previous_receipt)
    finally:
        temporary.unlink(missing_ok=True)


def copy_managed_world(source: Path, destination: Path) -> None:
    # Never follow Minecraft-world symlinks or overwrite an existing server save.
    if source.is_symlink() or not source.is_dir():
        raise RuntimeError('World source is not a safe directory')
    for parent, dirs, files in os.walk(source, followlinks=False):
        for name in dirs + files:
            if (Path(parent) / name).is_symlink():
                raise RuntimeError('World contains a symlink: ' + name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.parent / ('world-import-' + uuid.uuid4().hex)
    try:
        shutil.copytree(source, temp, symlinks=False)
        if destination.exists() or destination.is_symlink():
            raise RuntimeError('Selected server world already exists unexpectedly')
        temp.rename(destination)
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def install_cinter_utility_pack(server_root: Path, target: Path, *, report=lambda message: None, direct_source: Path | None = None) -> dict:
    """Install the existing Cinter chest command AFTER the selected Add-On.

    Generate the function in the stopped managed Bedrock world, never in Java terrain.
    Only item definitions belonging to the selected, registered behavior
    modules are included; an unrelated server pack cannot contaminate it.
    """
    target = managed_world_target(server_root, target, direct_source=direct_source)
    pack_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
        'https://cinterforge.com/minecraft/cinter-utility-pack'))
    module_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
        'https://cinterforge.com/minecraft/cinter-utility-pack/module'))
    registry = target / 'world_behavior_packs.json'
    applied = target / 'cinterforge-selected-pack.json'
    if registry.is_symlink() or applied.is_symlink():
        raise RuntimeError('Unsafe world pack registration path')
    references = json.loads(registry.read_text('utf-8')) if registry.is_file() else []
    receipt = json.loads(applied.read_text('utf-8')) if applied.is_file() else {}
    if (not isinstance(references, list) or
            any(not isinstance(row, dict) for row in references) or
            not isinstance(receipt, dict) or not isinstance(receipt.get('entries', []), list)):
        raise RuntimeError('Invalid selected pack registration for utility commands')
    selected_ids = {row.get('pack_id') for row in receipt.get('entries', [])
                    if isinstance(row, dict) and row.get('kind') == 'behavior'
                    and isinstance(row.get('pack_id'), str)}
    active_ids = {row.get('pack_id') for row in references}
    selected_ids.intersection_update(active_ids)
    behavior_root = server_root / 'behavior_packs'
    if behavior_root.is_symlink():
        raise RuntimeError('Unsafe Bedrock behavior pack root')
    item_ids: set[str] = set()
    matched_ids: set[str] = set()
    if selected_ids:
        for pack_root in behavior_root.iterdir():
            if pack_root.is_symlink():
                raise RuntimeError('Unsafe symlinked server behavior pack')
            if not pack_root.is_dir() or not (pack_root / 'manifest.json').is_file():
                continue
            manifest_file = pack_root / 'manifest.json'
            if manifest_file.is_symlink():
                raise RuntimeError('Unsafe symlinked pack manifest')
            manifest = json.loads(manifest_file.read_text('utf-8'))
            identity = (manifest.get('header') or {}).get('uuid')
            if identity not in selected_ids:
                continue
            matched_ids.add(identity)
            items = pack_root / 'items'
            if not items.is_dir():
                continue
            if items.is_symlink():
                raise RuntimeError('Unsafe symlinked item definitions')
            for path in items.rglob('*.json'):
                if path.is_symlink() or any(parent.is_symlink() for parent in path.parents
                                           if parent == items or items in parent.parents):
                    raise RuntimeError('Unsafe linked item definition: ' + str(path))
                entry = json.loads(path.read_text('utf-8'))
                identifier = str((((entry.get('minecraft:item') or {}).get('description') or {})
                                  .get('identifier') or '')).strip()
                if identifier.startswith('cinter:'):
                    if not re.fullmatch(r'cinter:[a-z0-9_./-]+', identifier):
                        raise RuntimeError('Invalid Cinter item identifier: ' + identifier)
                    item_ids.add(identifier)
    if matched_ids != selected_ids:
        raise RuntimeError('A selected behavior pack was not installed in the managed Bedrock server')
    if len(item_ids) + (len(item_ids) + 26) // 27 > 10000:
        raise RuntimeError('Cinter chest function exceeds Minecraft command limit')
    utility_dir = behavior_root / ('cinterforge_' + pack_id)
    if utility_dir.is_symlink():
        raise RuntimeError('Unsafe generated Cinter utility pack path')
    # No selected behavior pack: retire ONLY our own utility registration.
    # Preserve the status bridge and other user-owned pack references.
    if not selected_ids:
        updated = [row for row in references if row.get('pack_id') != pack_id]
        if updated != references:
            replacement = registry.with_name(registry.name + '-' + uuid.uuid4().hex + '.tmp')
            try:
                replacement.write_text(json.dumps(updated, indent=2) + '\n', 'utf-8')
                os.replace(replacement, registry)
            finally:
                replacement.unlink(missing_ok=True)
        report('Cinter utility commands: no selected behavior pack; previous utility disabled')
        return {'items': 0, 'chests': 0, 'enabled': False}

    sorted_items = sorted(item_ids)
    # Change the pack version with the actual command contents so a different
    # per-world pack does not reuse Minecraft's cached utility definition.
    signature = hashlib.sha256('\n'.join(sorted_items).encode('utf-8')).digest()
    version = [1, int.from_bytes(signature[:2], 'big'),
               int.from_bytes(signature[2:4], 'big')]
    manifest = {'format_version': 2,
                'header': {'name': 'Cinter Utility Commands',
                           'description': 'World-level utilities generated by CinterForge.',
                           'uuid': pack_id, 'version': version,
                           'min_engine_version': [1, 20, 0]},
                'modules': [{'type': 'data', 'uuid': module_id, 'version': version}]}
    lines = []
    # Preserve the original CraftMaster two-chest behavior: 27 items per
    # chest, five columns, spaced two blocks, starting three ahead.
    for index, item in enumerate(sorted_items):
        chest, slot = divmod(index, 27)
        x = (chest % 5) * 2
        z = 3 + (chest // 5) * 2
        if slot == 0:
            lines.append(f'setblock ^{x} ^ ^{z} chest replace')
        lines.append(f'replaceitem block ^{x} ^ ^{z} slot.container {slot} {item} 1')
    if not lines:
        lines.append('say CinterForge: the selected pack contains no cinter items')
    behavior_root.mkdir(parents=True, exist_ok=True)
    staging = behavior_root / ('cinterforge-utility-stage-' + uuid.uuid4().hex)
    backup = behavior_root / ('cinterforge-utility-backup-' + uuid.uuid4().hex)
    committed = False
    try:
        (staging / 'functions' / 'cinter').mkdir(parents=True)
        (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', 'utf-8')
        (staging / 'functions' / 'cinter' / 'makechests.mcfunction').write_text(
            '\n'.join(lines) + '\n', 'utf-8')
        if utility_dir.exists():
            utility_dir.rename(backup)
        try:
            staging.rename(utility_dir)
        except BaseException:
            if backup.exists():
                backup.rename(utility_dir)
            raise
        updated = [row for row in references if row.get('pack_id') != pack_id]
        updated.append({'pack_id': pack_id, 'version': version})
        replacement = registry.with_name(registry.name + '-' + uuid.uuid4().hex + '.tmp')
        try:
            replacement.write_text(json.dumps(updated, indent=2) + '\n', 'utf-8')
            os.replace(replacement, registry)
            committed = True
        except BaseException:
            shutil.rmtree(utility_dir)
            if backup.exists():
                backup.rename(utility_dir)
            raise
        finally:
            replacement.unlink(missing_ok=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
        if committed and backup.exists():
            shutil.rmtree(backup)
    chests = (len(sorted_items) + 26) // 27
    report(f'CINTER_UTILITY_READY items={len(sorted_items)} chests={chests} '
                     'command=/function cinter/makechests')
    if not item_ids:
        report('Cinter utility commands: selected Add-On provides no cinter:* items')
    return {'items': len(sorted_items), 'chests': chests,
            'enabled': True, 'command': '/function cinter/makechests'}


def sync_package_run_tree(package: Path, run_root: Path, target: str, *,
                          live, report=lambda message: None) -> None:
    """Refresh official runtime files on package changes, never user state.

    A pre-existing Run directory used to keep the old executable even
    after the verified package changed. The receipt is committed only
    after all package-owned runtime files have been copied successfully.
    """
    if target not in ('linux', 'win') or package.is_symlink() or run_root.is_symlink():
        raise RuntimeError('Invalid Bedrock package or Run directory')
    receipt = json.loads((package / 'receipt.json').read_text('utf-8'))
    digest = receipt.get('sha256')
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise RuntimeError('Invalid Bedrock package digest')
    marker = run_root / '.cinter/run-package.json'
    if marker.is_symlink() or marker.parent.is_symlink():
        raise RuntimeError('Linked Bedrock run package receipt')
    previous = json.loads(marker.read_text('utf-8')) if marker.is_file() else {}
    executable = 'bedrock_server.exe' if target == 'win' else 'bedrock_server'
    current_binary = run_root / executable
    if current_binary.is_symlink():
        raise RuntimeError('Linked Bedrock run executable')
    # A legacy or interrupted Run tree has no matching receipt. Refresh
    # every package-owned file, not just the executable (which may have
    # already been copied before an interruption).
    refresh = previous.get('sha256') != digest or not current_binary.is_file()
    if refresh and live():
        raise RuntimeError('Stop Bedrock before refreshing its runtime files')
    mutable_roots = {'worlds', 'plugins', 'logs', 'config', 'development_behavior_packs',
                     'development_resource_packs', 'server.properties', 'allowlist.json',
                     'whitelist.json', 'permissions.json', 'valid_known_packs.json'}
    for source in package.rglob('*'):
        relative = source.relative_to(package)
        if source.is_symlink():
            raise RuntimeError('Linked Bedrock package member: ' + str(source))
        if relative == Path('receipt.json'):
            continue
        destination = run_root / relative
        # LinuxKit's existing Mac launcher refreshes its glibc tree with
        # cp -R, which can recreate the producer's shared-library aliases.
        # Our installed package has regular copies of those same members.
        # Reconcile only a package-owned leaf alias in that guest tree;
        # never dereference its target (even if dangling or absolute).
        # Parent links, source links and all other destination links remain
        # forbidden. Atomic replacement below replaces the directory entry,
        # not the object to which it points.
        if (any(parent.is_symlink() for parent in destination.parents
                if parent.is_relative_to(run_root)) or
                not destination.parent.resolve().is_relative_to(run_root.resolve())):
            raise RuntimeError('Linked Bedrock runtime destination: ' + str(destination))
        repair_alias = destination.is_symlink()
        if repair_alias:
            if not (target == 'linux' and len(relative.parts) > 2 and
                    relative.parts[:2] == ('.cinter', 'glibc-x86_64') and source.is_file()):
                raise RuntimeError('Linked Bedrock runtime destination: ' + str(destination))
            if live():
                raise RuntimeError('Stop Bedrock before refreshing its runtime files')
        elif not destination.resolve().is_relative_to(run_root.resolve()):
            raise RuntimeError('Linked Bedrock runtime destination: ' + str(destination))
        if source.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            if not repair_alias and destination.exists() and (not refresh or relative.parts[0] in mutable_roots):
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Atomic per-file promotion preserves executable mode and makes
            # an interrupted upgrade retryable without touching world data.
            fd, temp_name = tempfile.mkstemp(prefix='bedrock-runtime-', dir=destination.parent)
            os.close(fd)
            temp = Path(temp_name)
            try:
                shutil.copy2(source, temp)
                os.replace(temp, destination)
            finally:
                temp.unlink(missing_ok=True)
    _atomic_json(marker, {'sha256': digest, 'version': receipt.get('version')})
    if refresh:
        report('Bedrock run package refreshed; preserving worlds and server settings: ' + str(receipt.get('version')))


class BedrockServerAccess:
    def __init__(self, installation_root: Path, run_root: Path, *, live, send, event, command):
        self.root = installation_root
        self.run_root = run_root
        self.path = installation_root / 'ServerAccess.json'
        self.live = live
        self.send = send
        self.event = event
        self.command = command
        self._partial = ''
        self._promoted = set()

    def _load(self) -> dict:
        if self.path.is_symlink():
            raise RuntimeError('Refusing linked server access policy')
        if not self.path.is_file():
            # Retain the user's existing native allowlist when this capability
            # is first introduced. Do not claim unknown XUIDs are named ops.
            existing = _read_list(self.run_root / 'allowlist.json')
            players = []
            for item in existing:
                name = item.get('name')
                if not isinstance(name, str) or not _NAME.fullmatch(name):
                    raise RuntimeError('Cannot import existing Bedrock allowlist entry without '
                                       'a supported gamertag; refusing to discard it')
                if name.casefold() not in {player.casefold() for player in players}:
                    players.append(name)
            known = {item['name'].casefold(): str(item['xuid']) for item in existing
                     if str(item.get('xuid', '')).isdigit()}
            return {'schema': _SCHEMA, 'operators': [], 'allowlist': players, 'xuids': known}
        state = json.loads(self.path.read_text('utf-8'))
        if not isinstance(state, dict) or state.get('schema') != _SCHEMA:
            raise RuntimeError('Invalid Bedrock ServerAccess.json; refusing to replace operator policy')
        for key in ('operators', 'allowlist'):
            if not isinstance(state.get(key), list) or not all(isinstance(x, str) and _NAME.fullmatch(x) for x in state[key]):
                raise RuntimeError('Invalid Bedrock ServerAccess.json ' + key)
        if not isinstance(state.get('xuids'), dict):
            raise RuntimeError('Invalid Bedrock ServerAccess.json xuids')
        return state

    def snapshot(self) -> dict:
        state = self._load()
        known = state['xuids']
        native = _read_list(self.run_root / 'permissions.json')
        other = [str(item.get('xuid')) for item in native
                 if item.get('permission') == 'operator' and str(item.get('xuid', '')).isdigit()
                 and str(item['xuid']) not in set(known.values())]
        return {'operators': [{'name': name, 'xuid': known.get(name.casefold()),
                 'status': 'known-xuid' if known.get(name.casefold()) else 'pending-join'}
                 for name in state['operators']],
                'allowlist': sorted(state['allowlist'], key=str.casefold),
                'other_operator_xuids': other, 'policy_path': str(self.path),
                'allowlist_enabled': self._allowlist_enabled()}

    def _allowlist_enabled(self) -> bool:
        path = self.run_root / 'server.properties'
        if not path.is_file() or path.is_symlink():
            return False
        return any(line.strip().lower() == 'allow-list=true' for line in path.read_text('utf-8').splitlines())

    def _apply_native(self, state: dict, *, running: bool) -> None:
        if not self.run_root.is_dir():
            # `bedrock op Kevin` can run before BDS was installed; synchronize
            # native files when the server is subsequently installed/started.
            return
        original_allow = _read_list(self.run_root / 'allowlist.json')
        prior = {str(item.get('name', '')).casefold(): item for item in original_allow}
        new_allow = []
        for name in state['allowlist']:
            existing = prior.get(name.casefold(), {})
            xuid = state['xuids'].get(name.casefold()) or existing.get('xuid')
            entry = {'ignoresPlayerLimit': bool(existing.get('ignoresPlayerLimit', False)), 'name': name}
            if str(xuid or '').isdigit(): entry['xuid'] = str(xuid)
            new_allow.append(entry)
        if new_allow != original_allow:
            _atomic_json(self.run_root / 'allowlist.json', new_allow)
        original_permissions = _read_list(self.run_root / 'permissions.json')
        native = {str(item.get('xuid')): dict(item) for item in original_permissions
                  if str(item.get('xuid', '')).isdigit()}
        ops = {name.casefold() for name in state['operators']}
        for name, xuid in state['xuids'].items():
            if name not in ops or not str(xuid).isdigit():
                continue  # Do not change permissions not owned by our op policy.
            native[str(xuid)] = {'permission': 'operator', 'xuid': str(xuid)}
        new_permissions = list(native.values())
        if new_permissions != original_permissions:
            _atomic_json(self.run_root / 'permissions.json', new_permissions)
        if running:
            # BDS does not watch edits to its JSON files automatically.
            self.send('allowlist reload')
            self.send('permission reload')

    def apply_before_launch(self) -> None:
        state = self._load()
        self._promoted.clear()
        self._partial = ''
        self._apply_native(state, running=False)

    def change(self, kind: str, action: str, raw_name: str) -> dict:
        if kind not in ('op', 'allowlist') or action not in ('add', 'remove'):
            raise ValueError('Expected bedrock op|allowlist [add|remove] <gamertag>')
        name = _name(raw_name)
        state = self._load()
        # Refuse partial policy changes if an existing native file cannot be
        # interpreted. Recognized legacy allowlists are backed up and migrated.
        if self.run_root.is_dir():
            _read_list(self.run_root / 'allowlist.json')
            _read_list(self.run_root / 'permissions.json')
        key = 'operators' if kind == 'op' else 'allowlist'
        normalized = name.casefold()
        if action == 'remove' and kind == 'allowlist' and any(x.casefold() == normalized for x in state['operators']):
            raise ValueError('This player is an operator; remove their operator role first')
        state[key] = [x for x in state[key] if x.casefold() != normalized]
        if action == 'add':
            state[key].append(name)
            if kind == 'op' and not any(x.casefold() == normalized for x in state['allowlist']):
                state['allowlist'].append(name)
        _atomic_json(self.path, state)
        running = bool(self.live())
        self._apply_native(state, running=running)
        if action == 'remove' and kind == 'op':
            # Removing a persistent operator must also revoke their native
            # XUID permission, not merely stop reapplying it next launch.
            xuid = state['xuids'].get(normalized)
            if str(xuid or '').isdigit() and self.run_root.is_dir():
                native_path = self.run_root / 'permissions.json'
                native = _read_list(native_path)
                updated = [({**item, 'permission': 'member'} if str(item.get('xuid')) == xuid else item)
                           for item in native]
                if updated != native:
                    _atomic_json(native_path, updated)
                    if running:
                        self.send('permission reload')
        if running and kind == 'op':
            # BDS can op only a connected player by name. The XUID-backed
            # operator role also persists and is reapplied on future starts.
            self.send(('op ' if action == 'add' else 'deop ') + _quote(name))
        return self.snapshot()

    def observe(self, data: bytes) -> None:
        # Called by the existing owning Bedrock PTY reader, not a parallel
        # Minecraft connection or an extra poller/process.
        self._partial += data.decode('utf-8', 'replace')
        if len(self._partial) > 16384:
            self._partial = self._partial[-8192:]
        lines = self._partial.split('\n')
        self._partial = lines.pop()
        for raw in lines:
            line = _LOG_PREFIX.sub('', raw.rstrip('\r'))
            joined = _JOIN.search(line)
            if joined:
                name, xuid = joined.group(1).strip(), joined.group(2)
                state = self._load()
                if any(n.casefold() == name.casefold() for n in state['allowlist']):
                    if state['xuids'].get(name.casefold()) != xuid:
                        state['xuids'][name.casefold()] = xuid
                        _atomic_json(self.path, state)
                        self._apply_native(state, running=True)
                    if any(n.casefold() == name.casefold() for n in state['operators']) and name.casefold() not in self._promoted:
                        if 'Spawned:' in line:
                            self._promoted.add(name.casefold())
                            self.send('op ' + _quote(name))
            # Decode the Script API event line already present in the Bedrock
            # console. Status/chat are display messages. Every cinter command
            # goes directly to the owning Bedrock tab's real host Bash PTY.
            script_event = _SCRIPT_EVENT.search(line)
            if script_event:
                try:
                    payload = json.loads(script_event.group(1))
                    if not isinstance(payload, dict):
                        continue
                    kind = payload.get('type')
                    sender = str(payload.get('sender', 'World'))[:32].strip()
                    if not sender or any(ord(c) < 32 for c in sender):
                        continue
                    if kind == 'command':
                        command = payload.get('command')
                        if (isinstance(command, str) and command.strip() and
                                len(command.encode('utf-8')) <= 2048 and
                                not any(c in command for c in '\r\n\x00')):
                            self.command(sender, command)
                    elif kind == 'native-command':
                        name, argument = payload.get('name'), payload.get('argument')
                        # Native commands are typed single game/world names, never
                        # arbitrary shell fragments or CraftMaster CLI switches.
                        if (name in ('play', 'craftmaster') and isinstance(argument, str)
                                and 0 < len(argument) <= 160 and argument == argument.strip()
                                and not argument.startswith('-') and argument.isprintable()
                                and all(ord(c) >= 32 and ord(c) != 127 for c in argument)
                                and (name != 'craftmaster' or argument.casefold() not in
                                     {'worlds', 'players', 'convert', 'export-name', 'self-test',
                                      'capabilities', 'help'})):
                            self.command(sender, name + ' ' + shlex.quote(argument))
                        else:
                            self.event(sender + ': Invalid CinterForge command argument', kind='minecraft-say')
                    elif kind in ('chat', 'status'):
                        message = str(payload.get('message', ''))[:240].strip()
                        if message and not any(ord(c) < 32 for c in message):
                            self.event(sender + ':' + message, kind='minecraft-say')
                except (ValueError, TypeError):
                    pass
                continue
            # Older server plugins may write conventional chat lines.
            speech = _SAY.fullmatch(line)
            if speech:
                sender = speech.group(1) or speech.group(2)
                message = speech.group(3)
                if sender.lower() not in ('info', 'error', 'warn'):
                    self.event(sender + ':' + message, kind='minecraft-say')


def _quote(name: str) -> str:
    return '"' + _name(name) + '"' if ' ' in name else _name(name)


# Official server compatibility, download transport and LAN discovery.
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
DOWNLOAD_URL = "https://www.minecraft.net/en-us/download/server/bedrock"
# Mojang CDN public download request pattern (also works for historical ZIPs).
BDS_DOWNLOAD_USER_AGENT = "Mozilla/5.0"

# Endstone 0.11.17.dev128's supported BDS release. Pin the actual official archive
# as recorded in EndstoneMC/bedrock-server-data v2/release/1.26.65/metadata.json.
# The registry version is 1.26.65; the official ZIP and server report 1.26.65.1.
BDS_VERSION = '1.26.65'
BDS_ARCHIVE_VERSION = '1.26.65.1'
BDS_ARCHIVE_SHA256 = {
    'linux': '4443e58064f5fa96f3464ab46c20cd89b631f7117e4c94d327f48c4eb64f9969',
    'win': 'c98b9824783b000b8a8d602e6f58467725316c8f635739b1e31998871995621e',
}


def compatible_bds_entry(target):
    kind = 'win' if target == 'win' else 'linux'
    return {'version': BDS_VERSION, 'sha256': BDS_ARCHIVE_SHA256[target],
            'url': f'https://www.minecraft.net/bedrockdedicatedserver/bin-{kind}/bedrock-server-{BDS_ARCHIVE_VERSION}.zip'}


def verified_bds_receipt(receipt, target):
    """Recognize the exact supported official package, including legacy null versions.

    Never infer a version from a filename, a log, or an arbitrary checksum.
    The prior Setup/Test installer saved the verified archive digest but no
    version; only the exact pinned archive can be migrated without a download.
    """
    expected = compatible_bds_entry(target)
    if (not isinstance(receipt, dict) or receipt.get('schema') != 'cinterforge.bedrock.package.v1'
            or receipt.get('platform') != target):
        raise ValueError('invalid installed Bedrock package receipt')
    version = receipt.get('version')
    if (receipt.get('sha256') != expected['sha256'] or
            version not in (None, '', BDS_VERSION, BDS_ARCHIVE_VERSION)):
        raise ValueError(f'installed Bedrock version={version!r}, archive SHA-256={receipt.get("sha256")!r}; '
                         f'Endstone 0.11.17.dev128 requires the official {BDS_ARCHIVE_VERSION} {target} archive '
                         f'({expected["sha256"]})')
    return {**receipt, 'version': expected['version'], 'source': expected['url']}


def mac_bedrock_run_command(builds: Path, run_root: Path) -> tuple[list[str], dict[str, str]]:
    """Use the existing signed LinuxKit guest and property-aware LAN relay.

    The producer and staged dependency path are unchanged. Callers own process
    supervision, EULA, world selection and provider preparation.
    """
    guest = builds / 'Applications/CinterForgeServer/Dependencies/LinuxKit/mac/arm64'
    launcher = guest / 'run-mac-bds.sh'
    for name in ('run-mac-bds.sh', 'CinterBDSVM', 'cinter-bds-kernel',
                 'cinter-bds-initrd.img', 'cinter-bds-cmdline',
                 'GuestRuntime/glibc-x86_64/ld-linux-x86-64.so.2',
                 'GuestRuntime/cinter-nethernet-probe', 'CinterBDSNetRelay'):
        path = guest / name
        if not path.is_file():
            raise RuntimeError('LinuxKit networking dependency missing: ' + str(path))
    script = launcher.read_text(encoding='utf-8', errors='replace')
    if 'CinterBDSNetRelay' not in script or 'CINTER_BDS_PROPERTY_PORTS_V1' not in script:
        raise RuntimeError('Installed LinuxKit launcher is stale (missing LAN relay). '
                           'Run ./Cinter setup all, ./Cinter build all and ./Cinter stage all.')
    for name in ('bedrock_server', 'server.properties'):
        if not (run_root / name).is_file():
            raise RuntimeError('LinuxKit server runtime incomplete: ' + str(run_root / name))
    return ['/bin/sh', str(launcher), str(run_root)], {}


def display_generated_member(name: str) -> bool:
    """Disposable caches and macOS metadata are not provider inputs."""
    parts = Path(name).parts
    return any(p in ('.DS_Store', '__MACOSX', '__pycache__') or p.startswith('._') for p in parts) or Path(name).suffix.lower() in ('.pyc', '.pyo')


def _display_provider_members(root: Path, meta: dict, target: str) -> None:
    """Validate the existing Setup receipt against the exact installed bytes."""
    files = meta.get('files')
    plugin = 'endstone_mediaplayer.dll' if target == 'win' else 'endstone_mediaplayer.so'
    python = 'python/python.exe' if target == 'win' else 'python/bin/python3'
    if not isinstance(files, dict) or not {plugin, python} <= files.keys() or not any(
            isinstance(name, str) and name.startswith('site/') and not display_generated_member(name) for name in files):
        raise RuntimeError('Incomplete Bedrock display dependency receipt')
    if meta.get('endweave') is not None:
        version = meta['endweave']
        info = 'site/endstone_endweave-' + version + '.dist-info/'
        if (not {'site/endweave/__init__.py', info+'METADATA', info+'entry_points.txt'} <= files.keys()
                or not any(name.startswith('site/endweave/') and name.endswith(('.so', '.pyd')) for name in files)
                or not re.fullmatch(r'[0-9a-f]{64}', meta.get('endweave_wheel_sha256', ''))):
            raise RuntimeError('Incomplete pinned Endweave provider')
    for name, digest in files.items():
        if (not isinstance(name, str) or not name or '\\' in name or ':' in name or
                Path(name).is_absolute() or '..' in Path(name).parts or
                name in ('receipt.json', 'enabled') or Path(name).as_posix() != name or
                not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
            raise RuntimeError('Invalid Bedrock display dependency member: ' + repr(name))
        path = root / name
        if (path.is_symlink() or
                any(parent.is_symlink() for parent in path.parents if parent != root and parent.is_relative_to(root)) or
                not path.resolve().is_relative_to(root.resolve())):
            raise RuntimeError('Missing or linked Bedrock display dependency: ' + str(path))
        # Legacy receipts may list generated caches or Finder sidecars. They
        # are not required provider bytes and need not exist or match a hash.
        # Path and symlink safety checks still apply to every receipt entry.
        if display_generated_member(name):
            if path.exists() and not (path.is_file() or path.is_dir()):
                raise RuntimeError('Unsafe Bedrock display metadata: ' + str(path))
            continue
        if not path.is_file():
            raise RuntimeError('Missing or linked Bedrock display dependency: ' + str(path))
        if _pack_sha256(path) != digest:
            raise RuntimeError('Corrupt Bedrock display dependency: ' + str(path))


def prepare_display_provider(source: Path, run_root: Path, target: str) -> Path:
    """Install the existing provider closure, never a substitute BDS runtime.

    Source is supplied by the caller (currently the existing Terminal Setup
    dependency). Only the provider-owned display-runtime directory is replaced;
    worlds, settings and unrelated plugins are outside this operation. The
    caller installs its application adapter and commits the enabled marker last.
    """
    if target not in ('linux', 'win') or run_root.is_symlink() or source.is_symlink():
        raise RuntimeError('Invalid Bedrock display provider location')
    root = run_root / '.cinter/display-runtime'
    if root.is_symlink() or root.parent.is_symlink():
        raise RuntimeError('Linked Bedrock display runtime')
    (root / 'enabled').unlink(missing_ok=True)
    receipt = source / 'receipt.json'
    if receipt.is_symlink() or not receipt.is_file():
        raise RuntimeError('Bedrock display dependencies missing: run ./Cinter setup all, build and stage')
    raw = receipt.read_bytes()
    meta = json.loads(raw)
    if (not isinstance(meta, dict) or meta.get('schema') != 'cinterforge.terminal.bedrock-display.v1'
            or meta.get('target') != target):
        raise RuntimeError('Invalid Bedrock display dependency receipt')
    marker = root / 'receipt.json'
    if marker.is_symlink():
        raise RuntimeError('Linked Bedrock display runtime receipt')
    if marker.is_file() and marker.read_bytes() == raw:
        try:
            _display_provider_members(root, meta, target)
            return root
        except RuntimeError:
            pass  # Repair from the verified producer, not from the network.
    _display_provider_members(source, meta, target)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='display-runtime-install-', dir=root.parent) as scratch:
        stage = Path(scratch) / 'runtime'
        previous = Path(scratch) / 'previous'
        stage.mkdir()
        # Copy exactly the receipt inventory, never unrelated source entries.
        for name in meta['files']:
            if display_generated_member(name):
                continue
            destination = stage / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, destination)
        (stage / 'receipt.json').write_bytes(raw)
        _display_provider_members(stage, meta, target)
        if root.exists():
            root.rename(previous)
        try:
            stage.rename(root)
        except Exception:
            if previous.exists():
                previous.rename(root)
            raise
    return root


def install_display_native_plugin(root: Path, run_root: Path, target: str) -> None:
    """Replace only the known MediaPlayer binary; leave other plugins intact."""
    if target not in ('linux', 'win'):
        raise RuntimeError('Unsupported Bedrock display target')
    plugin = 'endstone_mediaplayer.dll' if target == 'win' else 'endstone_mediaplayer.so'
    source = root / plugin
    plugins = run_root / 'plugins'
    destination = plugins / plugin
    if plugins.is_symlink() or destination.is_symlink() or source.is_symlink() or not source.is_file():
        raise RuntimeError('Missing or linked Bedrock MediaPlayer plugin')
    plugins.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='mediaplayer-', dir=plugins)
    os.close(fd)
    temp = Path(name)
    try:
        shutil.copy2(source, temp)
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def _checked_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Bedrock downloads require an HTTPS official source URL')
    hostname = parsed.hostname.lower()
    if not (hostname == 'minecraft.net' or hostname.endswith('.minecraft.net')
            or hostname == 'minecraft.azureedge.net'):
        raise ValueError('Bedrock package URL must point to the official Minecraft distribution')
    return url


def _curl_download(url: str, archive: Path, report: Callable[[str], None]) -> None:
    """Native official-download transport (also supports existing partials).

    curl writes only into the selected installation staging directory. The caller
    still compares the complete archive against independently obtained SHA-256
    metadata before extracting anything.
    """
    binary = shutil.which('curl')
    if not binary:
        raise RuntimeError('curl is unavailable for official download')
    _checked_url(url)
    diagnostic = archive.with_suffix('.curl.log')
    initial_size = archive.stat().st_size if archive.exists() else 0
    report(f'Official curl GET from {initial_size / 1048576:.2f} MiB: {url}')
    # Partial responses are handled by curl's -C -, and --fail ensures HTTP
    # errors (including a 403) are treated as failures, not ZIP content.
    command = [binary, '--disable', '--fail', '--location', '--proto', '=https',
               '--proto-redir', '=https', '--max-redirs', '4',
               '--connect-timeout', '15', '--max-time', '300',
               '--speed-limit', '1024', '--speed-time', '25',
               '--retry', '2', '--retry-delay', '2',
               '--user-agent', BDS_DOWNLOAD_USER_AGENT,
               '--header', 'Accept-Encoding: identity',
               '--silent', '--show-error',
               *(['--continue-at', '-'] if initial_size else []),
               '--output', str(archive), '--write-out', '\nHTTP %{http_code} final=%{url_effective} bytes=%{size_download}\n',
               url]
    with diagnostic.open('wb') as errors:
        process = subprocess.Popen(command, stdout=errors, stderr=subprocess.STDOUT)
        previous = -1
        deadline = time.monotonic() + 320
        try:
            while process.poll() is None:
                count = archive.stat().st_size if archive.exists() else 0
                if count > MAX_DOWNLOAD_BYTES:
                    process.kill()
                    raise RuntimeError('Bedrock download exceeds size limit')
                if count != previous:
                    report(f'curl download: {count / 1048576:.2f} MiB received')
                    previous = count
                if time.monotonic() > deadline:
                    process.kill()
                    raise RuntimeError('curl exceeded its bounded download time')
                time.sleep(1)
            result = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    tail = diagnostic.read_text('utf-8', errors='replace')[-2048:].strip()
    if result:
        raise RuntimeError(f'curl failed with exit {result}: {tail or "no HTTP response"}')
    if not archive.is_file() or archive.stat().st_size == 0:
        raise RuntimeError(f'curl returned no archive bytes: {tail}')
    final = re.search(r'HTTP \d+ final=(\S+) bytes=', tail)
    if not final:
        raise RuntimeError('curl did not report its final official URL')
    _checked_url(final.group(1))
    report(f'curl completed ({archive.stat().st_size / 1048576:.2f} MiB): {tail}')


_RAKNET_MAGIC = bytes.fromhex('00ffff00fefefefefdfdfdfd12345678')


def _parse_raknet_pong(packet: bytes, address: str, port: int) -> dict | None:
    """Read a RakNet unconnected-pong MOTD without trusting arbitrary UDP data."""
    if len(packet) < 35 or packet[0] != 0x1C or packet[17:33] != _RAKNET_MAGIC:
        return None

    motd_length_bytes = int.from_bytes(packet[33:35], 'big')
    if motd_length_bytes > 2048 or 35 + motd_length_bytes > len(packet):
        return None

    motd = packet[35:35 + motd_length_bytes].decode('utf-8', errors='replace')
    motd_fields = motd.split(';')
    return {
        'address': address,
        'port': port,
        'name': (motd_fields[1] if len(motd_fields) > 1 else motd)[:160],
        'protocol': 'RakNet unconnected pong',
    }


def discover_lan_bedrock(*, timeout: float = 1.5, ports=(19132, 19133)) -> list[dict]:
    """Discover nearby Bedrock servers with a bounded host-side UDP scan.

    This proves only host-side UDP reception. The separate guest-relay marker
    is required to establish whether a packet crossed LinuxKit's boundary.
    """
    timeout = max(0.1, min(float(timeout), 3.0))
    discovery_sockets = []
    discovered_servers = {}

    try:
        for bedrock_port in dict.fromkeys(ports):
            udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            udp_socket.bind(('0.0.0.0', 0))
            discovery_sockets.append((udp_socket, bedrock_port))

            # RakNet Unconnected Ping: packet ID + timestamp + magic + GUID.
            ping = (
                b'\x01'
                + struct.pack('>Q', int(time.time() * 1000))
                + _RAKNET_MAGIC
                + b'CINTERFG'
            )
            try:
                udp_socket.sendto(ping, ('255.255.255.255', bedrock_port))
            except OSError:
                pass  # Restricted hosts may still receive other LAN traffic.

        deadline = time.monotonic() + timeout
        while discovery_sockets and time.monotonic() < deadline:
            remaining_seconds = max(0, deadline - time.monotonic())
            ready_sockets, _, _ = select.select(
                [udp_socket for udp_socket, _ in discovery_sockets],
                [], [], remaining_seconds,
            )
            for udp_socket in ready_sockets:
                try:
                    packet, (address, port) = udp_socket.recvfrom(4096)
                except OSError:
                    continue

                discovered_server = _parse_raknet_pong(packet, address, port)
                if discovered_server:
                    discovered_servers[(address, port)] = discovered_server
    finally:
        for udp_socket, _ in discovery_sockets:
            udp_socket.close()

    return sorted(
        discovered_servers.values(),
        key=lambda server: (
            server['name'].casefold(), server['address'], server['port']
        ),
    )






def _zip_header(path: Path) -> bytes:
    with path.open('rb') as stream:
        return stream.read(4)


def download_official_bedrock(url: str, archive: Path, attempts: int = 3, *,
                              progress: Callable[[str], None] | None = None):
    """One consent-gated caller-owned official acquisition transport.

    Prefer the native curl GET used by upstream installers, with the minimal
    documented public CDN user agent. Fresh requests do not send a Range or
    Referer header. Fall back to Python's independent HTTP stack on failure.
    The caller must verify the pinned SHA-256 before installation.
    """
    _checked_url(url)
    headers = {'User-Agent': BDS_DOWNLOAD_USER_AGENT, 'Accept-Encoding': 'identity'}
    part = archive.with_suffix(archive.suffix + '.part')

    class OfficialRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, msg, headers, newurl):
            _checked_url(newurl)
            return super().redirect_request(request, fp, code, msg, headers, newurl)

    def report(message):
        if progress is not None:
            progress(message)
        else:
            print('[BEDROCK SETUP] ' + message, flush=True)

    def retain_partial():
        if part.exists():
            part.rename(part.with_name(part.name + '.' + uuid.uuid4().hex))

    def validate():
        if not part.is_file() or not 4 <= part.stat().st_size <= MAX_DOWNLOAD_BYTES or _zip_header(part) != b'PK\x03\x04':
            raise RuntimeError('Official response is not a bounded ZIP archive')
        with zipfile.ZipFile(part) as package:
            bad = package.testzip()
            if bad is not None:
                raise RuntimeError(f'BDS ZIP CRC failure at {bad}')
        os.replace(part, archive)

    errors = []
    if shutil.which('curl'):
        # Do not inherit a possibly machine-specific range, proxy or header
        # option from .curlrc; normal system proxy/TLS configuration remains.
        retain_partial()
        try:
            _curl_download(url, part, report)
            validate()
            return
        except Exception as exc:
            errors.append(f'curl: {exc}')
            report(errors[-1])
    opener = urllib.request.build_opener(OfficialRedirect())
    for attempt in range(1, max(1, attempts) + 1):
        try:
            retain_partial()
            req = urllib.request.Request(url, headers=headers)
            report(f'Official Python GET (attempt {attempt}): {url}')
            with opener.open(req, timeout=25) as response, part.open('wb') as out:
                _checked_url(response.geturl())
                if getattr(response, 'status', 200) != 200:
                    raise RuntimeError(f'HTTP {response.status}')
                expected = response.headers.get('Content-Length')
                if expected is not None and int(expected) > MAX_DOWNLOAD_BYTES:
                    raise RuntimeError('BDS download exceeds size limit')
                total = last_notice = 0
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError('BDS download exceeds size limit')
                    out.write(chunk)
                    if total - last_notice >= 8 * 1024 * 1024:
                        report(f'Python download: {total / 1048576:.1f} MiB received')
                        last_notice = total
                out.flush()
                os.fsync(out.fileno())
            if expected is not None and total != int(expected):
                raise RuntimeError(f'truncated response bytes={total} expected={expected}')
            validate()
            return
        except urllib.error.HTTPError as exc:
            fields = {key: exc.headers.get(key) for key in ('Server', 'Via', 'X-Cache', 'X-Ms-Request-Id', 'CF-Ray', 'Retry-After') if exc.headers and exc.headers.get(key)}
            errors.append(f'Python HTTP {exc.code} {exc.reason}: {exc.geturl()} {fields}')
            report(errors[-1])
            exc.close()
            if 400 <= exc.code < 500 and exc.code not in (408, 429):
                break  # Do not repeatedly request a URL that explicitly denied access.
        except Exception as exc:
            errors.append(f'Python attempt {attempt}: {exc}')
            report(errors[-1])
        if attempt < attempts:
            time.sleep(attempt * 2)
    raise RuntimeError(f'Official BDS download failed: {url}; ' + '; '.join(errors)
                       + f'; retained acquisition folder: {archive.parent}')
