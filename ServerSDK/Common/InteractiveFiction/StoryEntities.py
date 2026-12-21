"""Resolve portable authored Entity records without changing the Story model.

A Story catalog can contain legacy inline records or explicit references to
People/<id>/entity.json, Places/<id>/entity.json and Things/<id>/entity.json.
The referenced file owns the entity's portable metadata and local resources;
the catalog row owns Story-specific relationships. No generated input is read.
"""
from pathlib import Path
import json
import hashlib
import re

GROUPS = {'people': 'People', 'places': 'Places', 'things': 'Things'}
LOCAL_FILES = ('portrait', 'image', 'thumbnail', 'dialogue', 'pdf', 'markdown', 'javascript')
IDENTITY = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z')
MAX_REWARD_CARD_BYTES = 256 * 1024 * 1024


# Physical paths for the organized authoring format. These roles are resolved
# once, not by probing for a missing member in another format. Authored asset
# references themselves are always literal paths relative to Source.
STORY_LAYOUT_VERSION = 2
_STORY_CATALOGS = frozenset({
    'world.json', 'people.json', 'places.json', 'things.json', 'layout.json',
    'walkthrough.json', 'validation.json', 'website.json', 'map.json',
    'characters.json', 'rooms.json', 'objects.json', 'solutions.json',
    'map_shell.json', 'item-artwork.json', 'map',
})
_SOURCE_FOLDERS = {
    'JavaScript': 'Code/JavaScript', 'Dialogue': 'Code/Dialogue',
    'People': 'Media/People', 'Places': 'Media/Places', 'Things': 'Media/Things',
    'Sounds': 'Media/Sounds', 'Videos': 'Media/Videos',
    'Dialogs': 'UI/Dialogs', 'GameTheme': 'UI/GameTheme', 'WebsiteTheme': 'UI/WebsiteTheme',
    'java_object_datapack': 'Minecraft/Java Data',
    'java_object_resources': 'Minecraft/Java Resources',
    'bedrock_object_datapack': 'Minecraft/Bedrock Data',
    'bedrock_object_resources': 'Minecraft/Bedrock Resources',
}


def organized_source(root):
    """Identify the explicit Source/Story format, including incomplete inputs."""
    root = Path(root)
    marker = root / 'Story'
    if root.name != 'Source' or not (marker.exists() or marker.is_symlink()):
        return False
    if marker.is_symlink() or not marker.is_dir() or root.is_symlink():
        raise ValueError('Unsafe organized Story directory: ' + str(marker))
    if (any((root / name).exists() or (root / name).is_symlink() for name in _STORY_CATALOGS)
            or any(root.glob('*.json'))):
        raise ValueError('Mixed flat and organized Story catalogs: ' + str(root))
    return True


def authored_root(project):
    """Return the base for literal authored asset references."""
    project = Path(project)
    source = project / 'Source'
    return source if organized_source(source) or (source / 'world.json').is_file() else project / 'Data'


def authored_member(root, role):
    """Resolve an internal catalog/folder role, not a user-supplied asset path."""
    root = Path(root)
    role = Path(role)
    if not role.parts or role.is_absolute() or '..' in role.parts:
        raise ValueError('Invalid Story member role: ' + str(role))
    if organized_source(root):
        first, *tail = role.parts
        if first in _STORY_CATALOGS or (len(role.parts) == 1 and role.suffix == '.json'):
            role = Path('Story', first, *tail)
        elif first in _SOURCE_FOLDERS:
            role = Path(_SOURCE_FOLDERS[first], *tail)
    return root / role


def semantic_directory(project):
    project = Path(project)
    return project / ('Intermediates' if organized_source(project / 'Source') else 'Source/Intermediates')


def _local_file(folder, relative):
    if not isinstance(relative, str) or not relative or '\\' in relative or ':' in relative:
        raise ValueError('Invalid entity-local path: ' + str(relative))
    parts = relative.split('/')
    if any(not p or p.startswith('.') or p == '__MACOSX' or any(ord(c)<32 or ord(c)==127 for c in p) for p in parts):
        raise ValueError('Unsafe entity-local path: ' + relative)
    path = folder.joinpath(*parts)
    if not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Missing or linked entity resource: ' + str(path))
    return path


def resolve_reward_card(folder, binding):
    """Resolve an explicitly authored immutable JPEG reward, not a gallery reference."""
    if not isinstance(binding, dict) or set(binding) != {'uci', 'file', 'sha256'}:
        raise ValueError('Invalid entity reward Card binding')
    uci, filename, expected = binding['uci'], binding['file'], binding['sha256']
    if (not isinstance(uci, str) or not re.fullmatch(r'[A-Za-z0-9]{6}EXPC[0-9]{8}[A-Za-z0-9_-]{1,8}#[A-Za-z0-9_.-]+[a-z]{2}', uci)
            or not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected)
            or filename != uci + '.jpg'):
        raise ValueError('Invalid Experience Card identity or filename')
    path = _local_file(folder, filename)
    size = path.stat().st_size
    if not 3 <= size <= MAX_REWARD_CARD_BYTES:
        raise ValueError('Invalid reward Card size: ' + filename)
    with path.open('rb') as stream:
        if stream.read(3) != b'\xff\xd8\xff':
            raise ValueError('Reward Card is not a JPEG: ' + filename)
        stream.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError('Reward Card checksum mismatch: ' + filename)
    return path


def resolve_catalog(root, group, rows):
    """Return the existing source-relative catalog contract, without writes.

    Inline rows remain unchanged; references are an explicit authored format,
    not a recovery path. Local assets are checked before returning references.
    Story fields cannot silently override entity fields, or vice versa.
    """
    if group not in GROUPS or not isinstance(rows, list):
        return rows
    root = Path(root).absolute()
    result = []
    for row in rows:
        if not isinstance(row, dict) or 'entity' not in row:
            if isinstance(row, dict) and 'reward_card' in row:
                raise ValueError('Reward Card requires an entity.json resource')
            result.append(row)
            continue
        key = row.get('id')
        if not isinstance(key, str) or not IDENTITY.fullmatch(key):
            raise ValueError('Invalid portable entity ID: ' + str(key))
        relative = authored_member(root, f'{GROUPS[group]}/{key}/entity.json').relative_to(root).as_posix()
        if row['entity'] != relative:
            raise ValueError('Entity reference must be ' + relative)
        path = _local_file(root, relative)
        if path.stat().st_size > 1024 * 1024:
            raise ValueError('Entity metadata exceeds 1 MiB: ' + relative)
        entity = json.loads(path.read_text('utf-8-sig'))
        if not isinstance(entity, dict) or entity.get('id') != key or 'entity' in entity:
            raise ValueError('Entity metadata identity mismatch: ' + relative)
        overlay = {k: v for k, v in row.items() if k not in ('id', 'entity')}
        overlap = set(overlay) & set(entity)
        if overlap:
            raise ValueError('Duplicate entity and Story fields: ' + relative + ': ' + ', '.join(sorted(overlap)))
        for field in LOCAL_FILES:
            if field in overlay:
                raise ValueError('Entity-local resource belongs in ' + relative + ': ' + field)
            if field in entity:
                local = _local_file(path.parent, entity[field])
                entity[field] = local.relative_to(root).as_posix()
        if 'reward_card' in overlay:
            raise ValueError('Reward Card belongs in ' + relative)
        if 'reward_card' in entity:
            reward = entity['reward_card']
            card = resolve_reward_card(path.parent, reward)
            entity['reward_card'] = {**reward, 'file': card.relative_to(root).as_posix()}
        if 'item_artwork' in overlay:
            raise ValueError('Item artwork belongs in ' + relative)
        if 'item_artwork' in entity:
            artwork = entity['item_artwork']
            if group != 'things' or not isinstance(artwork, dict):
                raise ValueError('Invalid entity item artwork: ' + relative)
            texture = _local_file(path.parent, artwork.get('texture'))
            if not artwork['texture'].startswith('Java/assets/'):
                raise ValueError('Item artwork must be in the entity Java pack: ' + relative)
            artwork['texture'] = texture.relative_to(root).as_posix()
        result.append({**entity, **overlay})
    return result
