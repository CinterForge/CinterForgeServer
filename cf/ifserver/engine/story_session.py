"""Shared trusted-host Story session boundary, independent of any manifestation.

The native profile is the only gameplay/scoring authority. Glulx and dialogue
are independent consumers of the same authored Story. This module does not
modify a Minecraft save, inventory, personal collection or network account.
"""
from cf.ifserver.data.project_paths import authored_root
from copy import deepcopy
import hashlib
import json
import secrets
from pathlib import Path

from cf.ifserver.data.project_source import (
    read_inform7_candidate_member, verify_source_story_product,
)
from .native_game import NativeGame


SCHEMA = 'cinterforge.story.session.v1'
# The three authored entity categories all use the same achievement contract.
# A Person may be credited by meeting or another authored action; a Place by
# entering/discovering it; a Thing by examining, acquiring or using it. These
# examples are not hardcoded triggers: the Story's rules choose the condition
# and point value. A Card is the persistent identity of an earned achievement,
# not a second score increment or an additional copy of a physical item.
CARD_CATEGORIES = {
    'person': 'people',
    'room': 'places',
    'thing': 'things',
}


def _gameplay_profile(profile):
    """Conservative comparison: omit only compiler provenance and source spans.

    Keep rule order, predicates, effects, entities, properties, grammar, scenes,
    tests and all unknown fields. In particular, never ignore scoring changes.
    """
    model = deepcopy(profile)
    for field in ('source_sha256', 'compiler_world'):
        model.pop(field, None)
    for entity in model['entities'].values():
        entity.pop('compiler', None)
        entity.pop('span', None)
        for prop in entity['properties'].values():
            prop.pop('span', None)
    for field in ('actions', 'scenes'):
        for row in model.get(field, {}).values():
            row.pop('span', None)
    for field in ('rules', 'grammar', 'tests'):
        for row in model.get(field, []):
            row.pop('span', None)
    return model


class StoryProduct:
    """One verified, immutable-to-the-caller compiler product.

    A distributed consumer supplies the expected receipt identity from its
    trusted distribution/association. Local authoring can instead use the
    current project, which also checks source freshness. Reference access does
    not require native rule coverage.
    """
    def __init__(self, folder, *, identity, project=None):
        self.folder = Path(folder)
        self.project = Path(project).resolve() if project is not None else None
        self.identity = identity
        self.receipt = verify_source_story_product(self.folder, identity=identity, project=self.project)
        self.story_id = self.receipt['story_id']
        self.semantic = json.loads(read_inform7_candidate_member(self.folder, self.receipt, 'semantic.json'))
        self.profile = json.loads(read_inform7_candidate_member(self.folder, self.receipt, 'native_game.json'))
        if (self.semantic.get('source_sha256') != self.receipt['source_sha256']
                or self.profile.get('schema') != 'cinterforge.native-game.profile.v1'):
            raise ValueError('Inconsistent Story semantic product')

    @classmethod
    def from_project(cls, project):
        from cf.ifserver.data.project_paths import project_semantic_root
        project = Path(project).resolve()
        folder = project_semantic_root(project, source_backed=True)
        receipt = folder / 'candidate.json'
        if receipt.is_symlink() or not receipt.is_file():
            raise ValueError('Build the Story first; compiler product missing')
        identity = hashlib.sha256(receipt.read_bytes()).hexdigest()
        return cls(folder, identity=identity, project=project)

    def reference(self):
        """Verified reference descriptor for the existing Glulxe runtime."""
        read_inform7_candidate_member(self.folder, self.receipt, 'reference.ulx')
        return {'story_id': self.story_id, 'candidate': self.identity,
                'format': '.ulx', 'path': str(self.folder / 'reference.ulx'),
                'sha256': self.receipt['files']['reference.ulx']}

    def open_reference(self, runtime_root, **options):
        """Independent interpreter session; never changes native game state."""
        from cf.ifserver.maintenance.install.glulxe_wasm_install import verify_local_runtime
        from cf.runtime.if_runtime import GlulxeHeadless
        verify_local_runtime(Path(runtime_root))
        return GlulxeHeadless(Path(self.reference()['path']), Path(runtime_root), **options)


class StorySession:
    """One player, one compiled native profile, one trusted caller.

    Calls must be serialized by the owner. Only authenticated host code may
    supply player/session IDs or restore a snapshot. Native execution remains
    explicitly provisional, even for a compiler-resolved supported profile.
    Card keys are semantic references for the existing collection service,
    not newly minted Card records or inventory objects.
    """
    def __init__(self, product, *, player_id, session_id, provisional=False, dialogue_runtime=None, dialogue_project=None):
        if not all(isinstance(v, str) and v.strip() for v in (player_id, session_id)):
            raise ValueError('Player and session identity required')
        if product.receipt['compiler_world'].get('identity_resolved') is not True:
            raise ValueError('Compiler-resolved Story identity required')
        self.product = product
        self.player_id, self.session_id = player_id, session_id
        self.game = NativeGame(product.profile, provisional=provisional)
        self.dialogue_runtime = dialogue_runtime
        # The deployment owner may supply its already verified private Data
        # closure without transporting the authoring Source or public Site.
        self.dialogue_project = (Path(dialogue_project).resolve()
                                 if dialogue_project is not None else product.project)
        if self.dialogue_project is not None and (self.dialogue_project.name != product.story_id
                or not (authored_root(self.dialogue_project)).is_dir()):
            raise ValueError('Dialogue Data does not belong to the associated Story')
        self._bots = {}
        self._earned = set()
        self._pending = None
        self._collect()

    def _card(self, key):
        if key == ('story', self.product.story_id):
            return {'story_id': self.product.story_id, 'category': 'story', 'entity_id': self.product.story_id}
        category, entity = key
        return {'story_id': self.product.story_id, 'category': category, 'entity_id': entity}

    def _achievement_key(self, entity_id):
        """Return the stable Card identity of an eligible Person, Place or Thing."""
        if entity_id == self.game.model['player']:
            return None
        entity = self.game.model['entities'].get(entity_id, {})
        category = CARD_CATEGORIES.get(entity.get('category'))
        return (category, entity_id) if category else None

    def _collect(self):
        """Project authored achievement state into a once-per-entity collection.

        NativeGame executes the author's scoring rules. This method never
        changes the score, guesses an achievement from an anonymous score
        change, or assumes that every entity is worth a point. The authored
        `credited` flag is common to People, Places and Things. The earlier
        `greeted` convention remains supported for existing Person rules.
        Spending a Thing or revisiting a Place does not revoke its Card.
        """
        before = set(self._earned)
        for entity_id, flags in self.game.state['states'].items():
            key = self._achievement_key(entity_id)
            if key is None:
                continue
            category, _ = key
            credited = 'credited' in flags
            legacy_person_credit = category == 'people' and 'greeted' in flags
            if credited or legacy_person_credit:
                self._earned.add(key)

        # Completion is its own Story Card, not another entity achievement.
        if self.game.state['won']:
            self._earned.add(('story', self.product.story_id))
        return [self._card(key) for key in sorted(self._earned - before)]

    def _inventory(self, state):
        """Keep stable entity identity separate from explicitly authored stack count."""
        player = self.game.model['player']
        counts = {}
        for key, parent in state['parents'].items():
            if parent != player or self.game.model['entities'].get(key, {}).get('category') != 'thing':
                continue
            count = state['properties'].get(key, {}).get('stack-count', 1)
            if type(count) is not int or count < 0:
                raise ValueError('Invalid authored stack-count: ' + key)
            if count:
                counts[key] = count
        return dict(sorted(counts.items()))

    def view(self):
        state = self.game.state
        inventory = self._inventory(state)
        result = {'schema': SCHEMA, 'story_id': self.product.story_id, 'candidate': self.product.identity,
                'player_id': self.player_id, 'session_id': self.session_id, 'provisional': True,
                'room': self.game.room, 'score': state['score'], 'maximum_score': self.game.model['max_score'],
                'finished': state['finished'], 'won': state['won'],
                'inventory': list(inventory),
                'earned_cards': [self._card(key) for key in sorted(self._earned)]}
        # Preserve the v1 snapshot shape for existing uncounted Stories.
        if any('stack-count' in props for props in state['properties'].values()):
            result['inventory_counts'] = inventory
        return result

    def _require_idle(self):
        if self._pending is not None:
            raise RuntimeError('A prepared Story action is awaiting commit or abort')

    def _execute(self, fn, *args, record_room=False, **kwargs):
        self._require_idle()
        before = self.game.snapshot()
        previous_room = self.game.room
        earned = set(self._earned)
        try:
            result = fn(*args, **kwargs)
            entry = None
            if result.get('accepted') and (record_room or self.game.room != previous_room):
                entry = self.room_presentation()
                if entry['first_visit']:
                    self.game.state.setdefault('visited_rooms', []).append(self.game.room)
            awards = self._collect()
            old, new = before['state']['parents'], self.game.state['parents']
            changes = [{'entity_id': key, 'before': old.get(key), 'after': new.get(key)}
                       for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)]
            view = self.view()
            transition = {'result': result, 'new_cards': awards, 'ownership_changes': changes, **view}
            if entry is not None:
                transition['room_entry'] = entry
            previous = self._inventory(before['state'])
            current = self._inventory(self.game.state)
            transition['inventory_count_changes'] = [
                {'entity_id': key, 'before': previous.get(key, 0), 'after': current.get(key, 0)}
                for key in sorted(previous.keys() | current.keys())
                if previous.get(key, 0) != current.get(key, 0)]
            return transition
        except Exception:
            self.game.restore(before)
            self._earned = earned
            raise

    def act(self, action, **args):
        """Apply an authored stable-ID action, never an arbitrary state patch."""
        if not isinstance(action, str) or any(k not in ('noun', 'second', 'direction', 'topic')
                                                or not isinstance(v, str) for k, v in args.items()):
            raise ValueError('Invalid Story action')
        return self._execute(self.game.act, action, **args)

    def prepare_action(self, action, **args):
        """Evaluate a stable-ID action without committing any logical state.

        Trusted, serialized host callers only. One pending action per session.
        The transition describes authored results (including inventory deltas
        for uncounted Things); it is not proof of physical execution. The host
        owns command verification, rollback/reconciliation and durable journal
        recovery. Persist the before and candidate snapshots if coordinating
        across processes. Never retry a physical delta blindly after a crash.
        """
        return self._prepare(self.act, action, **args)

    def _prepare(self, operation, *args, **kwargs):
        self._require_idle()
        before = self.snapshot()
        earned = set(self._earned)
        messages = list(self.game.messages)
        try:
            transition = operation(*args, **kwargs)
            candidate = self.snapshot()
            after_messages = list(self.game.messages)
        finally:
            self.game.restore(before['native'])
            self._earned = earned
            self.game.messages = messages
        token = secrets.token_hex(24)
        self._pending = (token, before, candidate, transition, after_messages)
        return deepcopy({'token': token, 'transition': transition,
                         'candidate_snapshot': candidate})

    def prepare_command(self, text):
        """Prepare parser input in the same live session as native actions.

        The native owner must reject unsupported physical effects before commit.
        This is not a browser endpoint or a second interpreter session.
        """
        return self._prepare(self.command, text)

    def room_presentation(self):
        result = self.game.room_presentation()
        result['first_visit'] = self.game.room not in self.game.state.get('visited_rooms', [])
        return result

    def prepare_room_visit(self):
        """Record observed entry into the current logical room without a turn.

        Used for initial native observation and reconnect, when no going action
        is necessary. The visit record is persisted only on commit.
        """
        return self._prepare(self._execute, lambda: {'accepted': True, 'output': '',
            'room': self.game.room, 'score': self.game.state['score'],
            'finished': self.game.state['finished'], 'won': self.game.state['won']}, record_room=True)

    def prepare_place_entry(self, place_id):
        """Prepare movement after the trusted host observes entry into a Place.

        CraftMaster resolves player position against authored bounds, relative
        to the world's construction origin. It supplies the resulting stable
        Place ID, never a client-supplied score or Card. Run the existing
        authored going rules so physical and text movement share semantics.
        An unchanged location is a no-op; ambiguous or disconnected movement
        is explicitly rejected rather than bypassing doors or Story rules.
        The host commits only after confirming the transition is acceptable.
        """
        self._require_idle()
        if self._achievement_key(place_id) != ('places', place_id):
            raise ValueError('Unknown Story Place')
        if place_id == self.game.room:
            return None
        exits = self.game.model['edges'].get(self.game.room, {})
        directions = [direction for direction, destination in exits.items()
                      if destination == place_id]
        if len(directions) != 1:
            raise ValueError('Observed Place has no unique authored exit from current Place')
        return self.prepare_action('going', direction=directions[0])

    def _prepared(self, token):
        if self._pending is None or token != self._pending[0]:
            raise ValueError('Unknown prepared Story action')
        return self._pending

    def commit_action(self, token):
        """Commit once, only after the trusted host confirms its physical work.

        No Minecraft commands or collection writes happen here. Card keys and
        the final score remain projections for the existing owner services.
        """
        _, before, candidate, transition, messages = self._prepared(token)
        if self.snapshot() != before:
            raise RuntimeError('Prepared Story action base state changed')
        self.game.restore(candidate['native'])
        self._earned = {(c['category'], c['entity_id']) for c in candidate['earned_cards']}
        self.game.messages = list(messages)
        self._pending = None
        return deepcopy(transition)

    def abort_action(self, token):
        """Discard a preparation; the host must reconcile any physical changes."""
        self._prepared(token)
        self._pending = None
        return self.view()

    def observe_ownership(self, owners):
        """Trusted confirmed physical facts; evaluate authored turn predicates.

        No Minecraft access, inventory writes, or purchase authority. The caller
        must authenticate the player and confirm the facts independently.
        """
        return self._execute(self.game.observe_ownership, owners)

    def command(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise ValueError('Invalid Story command')
        return self._execute(self.game.command, text)

    def snapshot(self):
        """Owner-managed persistence, not an untrusted client save format."""
        return {**self.view(), 'native': self.game.snapshot()}

    def restore(self, snapshot, *, previous_product=None):
        """Restore a trusted host snapshot across compatible compiler receipts.

        A receipt identifies the entire build, not just native gameplay. The
        native model hash remains authoritative; for a changed model hash only
        a verified historical product with identical executable semantics may
        establish compatibility. Never infer compatibility from score alone.
        """
        self._require_idle()
        expected = self.view()
        for field in ('schema', 'story_id', 'player_id', 'session_id'):
            if snapshot.get(field) != expected[field]:
                raise ValueError('Story snapshot identity mismatch: ' + field)
        if not isinstance(snapshot.get('candidate'), str) or not snapshot['candidate']:
            raise ValueError('Story snapshot identity mismatch: candidate missing')
        native = snapshot['native']
        if native['model'] != self.game.identity:
            if (previous_product is None
                    or previous_product.story_id != self.product.story_id
                    or previous_product.identity != snapshot['candidate']
                    or hashlib.sha256(json.dumps(previous_product.profile, sort_keys=True).encode()).hexdigest() != native['model']
                    or _gameplay_profile(previous_product.profile) != _gameplay_profile(self.product.profile)):
                raise ValueError('Story snapshot native model mismatch: saved gameplay differs or historical product unavailable; progress preserved')
            native = {**native, 'model': self.game.identity}
        cards = set()
        for card in snapshot['earned_cards']:
            key = (card['category'], card['entity_id'])
            valid = key == ('story', self.product.story_id) or (
                self._achievement_key(key[1]) == key)
            if not valid or card != self._card(key):
                raise ValueError('Invalid earned Card identity')
            cards.add(key)
        before, earned = self.game.snapshot(), set(self._earned)
        try:
            self.game.restore(native)
            self._earned = cards
            self._collect()
            if ('story', self.product.story_id) in self._earned and not self.game.state['won']:
                raise ValueError('Completion Card without a winning state')
            if self.view() != {**{k: snapshot.get(k) for k in expected},
                                'candidate': self.product.identity}:
                raise ValueError('Inconsistent Story snapshot')
        except Exception:
            self.game.restore(before)
            self._earned = earned
            raise
        # Dialogue has its own session-local state, not serialized by NativeGame.
        self.close()
        return self.view()

    def talk(self, character_id, message):
        """Live read-only dialogue with current native context.

        Meeting/scoring is a separate authored action. A reply never grants
        inventory, Cards or score. Portable hosts must supply authored Data
        through an owner-verified private Data closure; never fabricate a conversation.
        """
        if self.dialogue_project is None or self.dialogue_runtime is None:
            raise RuntimeError('Authored dialogue inputs or runtime unavailable')
        if character_id == self.game.model['player'] or not self.game._kind(character_id, 'person') or not self.game._visible(character_id):
            raise ValueError('Character not available in this Story session')
        if character_id not in self._bots:
            from .conversation import StoryConversation
            self._bots[character_id] = StoryConversation(
                self.dialogue_runtime, self.dialogue_project, self.product.semantic, self.product.profile,
                character_id, session_id=self.session_id, player_id=self.player_id)
        return {'reply': self._bots[character_id].reply(message, state=deepcopy(self.game.state)), **self.view()}

    def close(self):
        self._pending = None
        for bot in self._bots.values():
            bot.close()
        self._bots.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
