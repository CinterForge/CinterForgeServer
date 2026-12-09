"""Resolve portable authored Entity records without changing the Story model.

A Story catalog can contain legacy inline records or explicit references to
People/<id>/entity.json, Places/<id>/entity.json and Things/<id>/entity.json.
The referenced file owns the entity's portable metadata and local resources;
the catalog row owns Story-specific relationships. No generated input is read.
"""
from pathlib import Path
import json
import re

GROUPS = {'people': 'People', 'places': 'Places', 'things': 'Things'}
LOCAL_FILES = ('portrait', 'image', 'thumbnail', 'dialogue', 'pdf', 'markdown', 'javascript')
IDENTITY = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z')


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
            result.append(row)
            continue
        key = row.get('id')
        if not isinstance(key, str) or not IDENTITY.fullmatch(key):
            raise ValueError('Invalid portable entity ID: ' + str(key))
        relative = f'{GROUPS[group]}/{key}/entity.json'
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
