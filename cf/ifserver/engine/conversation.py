"""Offline RiveScript dialogue using the existing RuntimeEnv V8 host.

Only trusted project/upstream scripts are loaded. No game mutations or network
bindings are exposed. Each character gets a separate bot; player IDs partition
its conversational state. Use existing authored fields, not a new schema.
"""
from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
from cf.ifserver.data.project_paths import authored_root
import hashlib
import json
import re
from pathlib import Path
from copy import deepcopy

from cf.ifserver.maintenance.install.rivescript_install import verify_runtime


class Conversation:
    def __init__(self, runtime_root, person=None, script=None, *, scripts=()):
        from py_mini_racer import mini_racer
        files = verify_runtime(runtime_root)
        self._host = mini_racer()
        self.ctx = self._host.__enter__()
        try:
            self.ctx.eval('globalThis.window=globalThis; globalThis.self=globalThis; globalThis.console=globalThis.console||{log(){},warn(){},error(){}};', timeout_sec=5)
            self.ctx.eval(files['rivescript.min.js'].read_text('utf-8'), timeout_sec=15)
            self.ctx.eval('var bot = new RiveScript({strict:true, depth:30});', timeout_sec=5)
            # Stream upstream source in stable order (browser-compatible API).
            for name,path in sorted(files.items()):
                if name.startswith('StandardBrain/') and name.endswith('.rive'):
                    if self.ctx.eval('bot.stream('+json.dumps(path.read_text('utf-8-sig'))+')', timeout_sec=20) is False:
                        raise RuntimeError(f'Invalid Standard Brain script: {name}')
            for path in (*scripts, *((script,) if script is not None else ())):
                if self.ctx.eval('bot.stream('+json.dumps(Path(path).read_text('utf-8-sig'))+')', timeout_sec=10) is False:
                    raise RuntimeError('Invalid authored dialogue script: ' + Path(path).name)
            if person:
                native_fields = ('name','fullname','age','birthday','sex','location','city',
                                 'eyes','hair','hairlen','color','band','book','author','job','website')
                fields = {key: person.get(key) for key in native_fields}
                fields['fullname'] = fields['fullname'] or fields['name']
                fields['job'] = fields['job'] or person.get('profession-name')
                fields['location'] = fields['location'] or person.get('initial_location_id')
                fields['description'] = person.get('description')
                fields['biography'] = person.get('biography-text')
                for key,value in fields.items():
                    if isinstance(value,(str,int)) and not isinstance(value,bool):
                        self.ctx.eval('bot.setVariable('+json.dumps(key)+','+json.dumps(str(value))+')', timeout_sec=5)
            # Never let a caller-supplied player identity become the example botmaster.
            self.ctx.eval('bot.setVariable("master","cinterforge-runtime");bot.sortReplies()', timeout_sec=60)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _user(player_id):
        if not isinstance(player_id, str) or not player_id:
            raise ValueError('Invalid conversation player ID')
        return 'player-'+hashlib.sha256(player_id.encode('utf-8')).hexdigest()

    def _await_js(self, expression, *, timeout=20):
        # The browser distribution can return a Promise-compatible object
        # rather than a native V8 Promise. MiniRacer maps the former to a
        # Mapping, whose get() is not a promise wait. A native async function
        # assimilates either kind of thenable (and propagates rejection).
        promise = self.ctx.eval('(async () => await ('+expression+'))()', timeout_sec=15)
        return promise.get(timeout=timeout)

    def set_user_vars(self, player_id, fields):
        user = self._user(player_id)
        self._await_js('bot.setUservars('+json.dumps(user)+','+json.dumps(fields)+')')

    def reply(self, player_id, message):
        if not isinstance(message,str) or len(message)>4096:
            raise ValueError('Invalid conversation input')
        user = self._user(player_id)
        result = self._await_js('bot.reply('+json.dumps(user)+','+json.dumps(message)+')')
        if not isinstance(result,str) or not result.strip() or result.startswith('ERR:'):
            raise RuntimeError(f'RiveScript reply failed: {result!r}')
        return result

    def close(self):
        if self._host is not None:
            host, self._host = self._host, None
            host.__exit__(None,None,None)

    def __enter__(self):
        return self

    def __exit__(self,*exc):
        self.close()



def story_dialogue_context(project, semantic, profile):
    """Compose the read-only authored context without inventing game state.

    All character knowledge and response logic remain project content. This
    context is for trusted authored scripts, never a public website payload.
    """
    from .story_bindings import catalog_identity, generated_semantics
    project = Path(project).resolve()
    if semantic['source_sha256'] != profile['source_sha256']:
        raise ValueError('Story conversation semantic/profile mismatch')
    data = authored_root(project)
    if not data.is_dir() or data.is_symlink():
        raise ValueError('Story Data directory missing or unsafe')

    def read(relative, default):
        path = authored_member(data, relative)
        if not path.resolve().is_relative_to(data.resolve()) or path.is_symlink():
            raise ValueError('Unsafe story dialogue input: ' + relative)
        if not path.exists():
            return default
        if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError('Invalid story dialogue input: ' + relative)
        return json.loads(path.read_text('utf-8-sig'))

    result = {'story_id': project.name, 'source_sha256': semantic['source_sha256'],
              'metadata': deepcopy(semantic.get('metadata', {})), 'player': profile.get('player'),
              'people': {}, 'places': {}, 'things': {},
              'connections': deepcopy(profile.get('edges', [])),
              'initial_parents': deepcopy(profile.get('parents', {})),
              'initial_states': deepcopy(profile.get('states', {})),
              'authored_semantics': {key: deepcopy(semantic.get(key)) for key in
                   ('actions', 'rules', 'scenes', 'scene_transitions', 'exits', 'placements',
                    'initial_assertions', 'kind_defaults', 'grammar', 'portals', 'start')},
              'world': read('world.json', {}), 'map': read('map.json', {}),
              'layout': read('layout.json', {}),
              'knowledge': read('Dialogue/knowledge.json', {})}
    for group, category, legacy in (('people','person','characters'),
                                     ('places','room','rooms'), ('things','thing','objects')):
        names = [name for name in (group, legacy) if (authored_member(data, name + '.json')).exists()]
        if len(names) > 1:
            raise ValueError('Ambiguous dialogue catalog: ' + group)
        raw = read(names[0] + '.json', []) if names else []
        if names and names[0] == group:
            from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
            raw = resolve_catalog(data, group, raw)
        if isinstance(raw, dict):
            raw = list(raw.get('records', {}).values())
        if not isinstance(raw, list):
            raise ValueError('Invalid dialogue catalog: ' + group)
        entries = result[group]
        for record in raw:
            if not isinstance(record, dict) or not record.get('id'):
                continue
            identity = catalog_identity(record, names[0])
            if identity in entries:
                raise ValueError('Duplicate dialogue catalog identity: ' + identity)
            entries[identity] = deepcopy(record)
        for entity in semantic.get('entities', []):
            if entity.get('category') != category or not entity.get('key'):
                continue
            identity = entity['key']
            entry = entries.setdefault(identity, {})
            entry.setdefault('id', identity)
            entry.setdefault('name', entity['name'])
            entry['semantic'] = deepcopy(entity)
    for name, view in generated_semantics(profile).items():
        result[name.removesuffix('.json')] = view
    return result


class StoryConversation:
    """One character in one trusted caller-owned session; no game mutations.

    A caller supplies current state on each turn from its own game authority.
    A static authoring preview passes no state, never pretends a game is live.
    RiveScript receives JSON strings in user variables cinter_world,
    cinter_character, cinter_state and cinter_session. Scripts may parse them
    in authored JS objects or use the scalar cinter_score/cinter_location
    variables. No question/answer or knowledge policy is coded here.
    """
    def __init__(self, runtime_root, project, semantic, profile, character_id, *, session_id, player_id):
        if not all(isinstance(v, str) and v for v in (session_id, player_id, character_id)):
            raise ValueError('Story conversation requires session, player and character IDs')
        self.world = story_dialogue_context(project, semantic, profile)
        person = self.world['people'].get(character_id)
        if (not person or 'semantic' not in person or character_id == profile.get('player')):
            raise ValueError('Unknown or non-conversable story character')
        self.character_id = character_id
        self.session_id, self.player_id = session_id, player_id
        self.user = json.dumps([session_id, player_id, character_id], ensure_ascii=False)
        self.person = deepcopy(person)
        props = person['semantic'].get('properties', {})
        for key in ('description', 'printed name'):
            value = props.get(key, {}).get('value')
            if value is not None:
                self.person.setdefault('name' if key == 'printed name' else key, value)
        data = authored_root(Path(project).resolve())
        root = authored_member(data, 'Dialogue')
        if root.is_symlink():
            raise ValueError('Unsafe dialogue directory')
        scripts = []
        def add(path, required=False):
            if not path.resolve().is_relative_to(data.resolve()) or path.is_symlink() or path.suffix.lower() != '.rive':
                raise ValueError('Unsafe authored dialogue path')
            if path.exists():
                if not path.is_file() or path.stat().st_size > 1024 * 1024:
                    raise ValueError('Invalid authored dialogue script: ' + path.name)
                scripts.append(path)
            elif required:
                raise ValueError('Missing authored dialogue script: ' + path.name)
        add(root / 'shared.rive')
        explicit = person.get('dialogue')
        if explicit is not None:
            if not isinstance(explicit, str) or not explicit.strip():
                raise ValueError('Invalid authored dialogue binding')
            relative = Path(explicit.removeprefix('Data/').removeprefix('Source/'))
            if relative.is_absolute() or '..' in relative.parts or '\\' in explicit:
                raise ValueError('Unsafe authored dialogue binding')
            add(data / relative, required=True)
        elif re.fullmatch(r'[a-z0-9][a-z0-9_-]*', character_id):
            add(root / 'Characters' / (character_id + '.rive'))
        self.bot = Conversation(runtime_root, self.person, scripts=scripts)

    @classmethod
    def from_project(cls, runtime_root, project, character_id, *, session_id, player_id):
        """Use current verified compiler-backed project data; dialogue edits need no Build."""
        from cf.ifserver.data.project_source import verify_source_story_product, read_inform7_candidate_member
        project = Path(project).resolve()
        from cf.ifserver.data.project_paths import project_semantic_root
        story = project_semantic_root(project)
        if not (story/'candidate.json').is_file():
            raise RuntimeError('Build the story first; missing semantic product')
        identity = hashlib.sha256((story/'candidate.json').read_bytes()).hexdigest()
        receipt = verify_source_story_product(story, identity=identity, project=project)
        semantic = json.loads(read_inform7_candidate_member(story, receipt, 'semantic.json'))
        profile = json.loads(read_inform7_candidate_member(story, receipt, 'native_game.json'))
        return cls(runtime_root, project, semantic, profile, character_id,
                   session_id=session_id, player_id=player_id)

    def reply(self, message, *, state=None):
        if state is not None and not isinstance(state, dict):
            raise ValueError('Game context must be a state object supplied by the caller')
        # Read-only data is refreshed by the game authority, never by the
        # website or by a conversational response. Null means no live game.
        session = {'session_id': self.session_id, 'player_id': self.player_id,
                   'character_id': self.character_id, 'live': state is not None}
        fields = {name: json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                  for name, value in [('cinter_world', self.world), ('cinter_character', self.person),
                                      ('cinter_state', state), ('cinter_session', session)]}
        fields['cinter_character_id'] = self.character_id
        fields['cinter_live'] = 'true' if state is not None else 'false'
        fields['cinter_score'] = str(state.get('score', 'unknown')) if state is not None else 'unknown'
        fields['cinter_location'] = str(state.get('parents', {}).get(self.world['player'], 'unknown')) if state is not None else 'unknown'
        fields['cinter_character_location'] = str(state.get('parents', {}).get(self.character_id, 'unknown')) if state is not None else 'unknown'
        self.bot.set_user_vars(self.user, fields)
        return self.bot.reply(self.user, message)

    def close(self):
        self.bot.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def smoke(runtime_root, script):
    # These two prompts are defined by upstream clients.rive, not our probe.
    with Conversation(runtime_root, {'name':'Guide'}, script) as bot:
        for player, name in (('player-a','Ada'), ('player-b','Grace')):
            if name.casefold() not in bot.reply(player,'My name is '+name).casefold():
                raise RuntimeError('Standard Brain greeting did not use the player name')
        for player, name in (('player-a','Ada'), ('player-b','Grace')):
            if name.casefold() not in bot.reply(player,'What is my name?').casefold():
                raise RuntimeError('Standard Brain player state mismatch')
        bot.set_user_vars('player-a', {'cinter_context_probe': 'north'})
        bot.set_user_vars('player-b', {'cinter_context_probe': 'south'})
        if (bot.reply('player-a','cinter context probe') != 'north' or
                bot.reply('player-b','cinter context probe') != 'south'):
            raise RuntimeError('Injected context mismatch')
        if bot.reply('player-a','cinter test identity') != 'Guide':
            raise RuntimeError('Character variable mismatch')
        if bot.reply('player-a','cinter remember alpha') != 'Stored.':
            raise RuntimeError('Conversation state write failed')
        if bot.reply('player-a','cinter recall') != 'alpha':
            raise RuntimeError('Conversation state read failed')
        if bot.reply('player-b','cinter recall') == 'alpha':
            raise RuntimeError('Conversation state crossed player identities')
    print('RiveScript Standard Brain offline conversation PASS: Guide; independent player state', flush=True)
