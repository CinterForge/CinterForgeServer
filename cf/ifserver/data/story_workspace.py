"""Read-only semantic workspace index for Code; no new Story format."""
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
import json
from pathlib import Path
from cf.ifserver.data.project_paths import authored_root
from cf.ifserver.engine.story_bindings import catalog_identity
from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog, GROUPS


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

    result = {'name': project.name[6:].replace('-', ' '), 'files': {}, 'groups': {}, 'site': (project / 'Site').is_dir(), 'site_home': (project / 'Site/index.html').is_file()}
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
            entities.append({'id': key, 'name': row.get('name') or key, 'source': relative(metadata),
                             'resources': resources})
        if len({e['id'] for e in entities}) != len(entities):
            raise ValueError('Duplicate Story workspace entity: ' + group)
        result['groups'][group] = sorted(entities, key=lambda e: (e['name'].casefold(), e['id']))
    return result
