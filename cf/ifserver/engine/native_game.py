"""Source-driven experimental game engine. No interpreter or bytecode access.

This is a bounded Inform profile, NOT an Inform implementation. Unsupported
rules are reported and prevent certified execution. Development exploration is
explicitly provisional; neither it nor a compiler World index certifies parity.
"""
from copy import deepcopy
import hashlib
import json
import re

from .source_topology import inform7_source_outline

OPPOSITE = dict(north='south', south='north', east='west', west='east',
                northeast='southwest', southwest='northeast', northwest='southeast',
                southeast='northwest', up='down', down='up', **{'in':'out', 'out':'in'})
ALIASES = dict(n='north', s='south', e='east', w='west', ne='northeast', nw='northwest',
               se='southeast', sw='southwest', u='up', d='down')
BUILTINS = {'going', 'taking', 'dropping', 'opening', 'unlocking', 'examining', 'looking', 'asking', 'giving'}


def _norm(value):
    return re.sub(r'^the\s+', '', value.strip(), flags=re.I).casefold()


def compile_native_profile(source, *, outline=None):
    """Produce serializable executable rules and explicit coverage diagnostics."""
    semantic = deepcopy(outline) if outline is not None else inform7_source_outline(source)
    if semantic['source_sha256'] != hashlib.sha256(source.encode('utf-8')).hexdigest():
        raise ValueError('Semantic model does not match source')
    diagnostics = deepcopy(semantic['diagnostics'])
    entities = {e['key']:e for e in semantic['entities'] if e['key']}
    names = {_norm(e['name']): k for k, e in entities.items()}
    player = names.get(_norm(semantic['player'])) if semantic['player'] else '@player'
    if player is None:
        diagnostics.append({'code':'unresolved-native-player', 'message':semantic['player']})
    kinds = {e['kind'] for e in entities.values()} | {'person', 'thing', 'room'}
    actions = {a['name'].casefold():a for a in semantic['actions']}

    # Rule operands are stable entity keys, or the current action noun.
    def ref(v, variables=()):
        n = _norm(v)
        if n in variables or n == 'noun':
            return '$noun'
        if n == 'player':
            if player is None:
                raise ValueError('player has no resolved stable identity')
            return player
        if n not in names:
            raise ValueError('unknown entity: '+v)
        return names[n]

    # Resolve scene predicates before compiling rule headers and bodies.
    scenes = {}
    for scene in semantic['scenes']:
        key = _norm(scene['name'])
        if key in scenes:
            diagnostics.append({'code':'duplicate-native-scene', 'message':scene['name'], 'span':scene['span']})
        scenes[key] = dict(scene, begin=None, end=None)
    def scene_ref(value):
        key = _norm(value)
        if key not in scenes:
            raise ValueError('unknown scene: '+value)
        return key

    def condition(value, variables):
        """Prefer a complete predicate before trying explicit conjunctions."""
        try:
            return single_condition(value, variables)
        except ValueError as error:
            for match in re.finditer(r' and ', value):
                try:
                    return ['all', condition(value[:match.start()], variables),
                            condition(value[match.end():], variables)]
                except ValueError:
                    continue
            raise error

    def single_condition(value, variables):
        value = value.strip()
        if (x := re.fullmatch(r'(.+?) (?:is|has) (happening|ended|begun)', value, re.I)):
            return ['scene', scene_ref(x[1]), x[2].casefold()]
        if (x := re.fullmatch(r'the score is (at least |at most |greater than |less than )?(\d+)', value, re.I)):
            return ['score-test', (x[1] or '').strip().casefold(), int(x[2])]
        if (x := re.fullmatch(r'the ([\w-]+) of (.+?) is (at least |at most |greater than |less than )?(-?\d+)', value, re.I)):
            return ['number-test', ref(x[2], variables), x[1].casefold(), (x[3] or '').strip().casefold(), int(x[4])]
        if (x := re.fullmatch(r'play begins', value, re.I)):
            return ['play-begins']
        if value.casefold() == 'the score is the maximum score':
            return ['max-score']
        if (x := re.fullmatch(r'(.+?) is not an? (.+)', value, re.I)) and x[2] in kinds:
            return ['not-kind', ref(x[1], variables), x[2]]
        if (x := re.fullmatch(r'(.+?) is (greeted|ungreeted|credited|uncredited|unlocked|locked|open|closed)', value, re.I)):
            return ['state', ref(x[1], variables), x[2]]
        if (x := re.fullmatch(r'(.+?) carries (.+)', value, re.I)):
            return ['parent', ref(x[2], variables), ref(x[1], variables)]
        if (x := re.fullmatch(r'(.+?) is in (.+)', value, re.I)):
            return ['parent', ref(x[1], variables), ref(x[2], variables)]
        raise ValueError('unsupported condition: '+value)

    def parse_body(rule, variables):
        """Compile indented rule statements, including nested if/otherwise."""
        # Recover indentation from the original source: the outline's display
        # body strips leading whitespace from the first line.
        span = rule['body_span']
        raw = source[span['start']:span['end']]
        lines = []
        for line in raw.splitlines():
            if line.strip():
                indent = len(line.expandtabs(4))-len(line.expandtabs(4).lstrip())
                lines.append((indent, line.strip()))
        if not lines:
            raise ValueError('empty rule')
        def block(i, level):
            out = []
            while i < len(lines) and lines[i][0] == level:
                t = lines[i][1]
                i += 1
                if t == 'otherwise:':
                    return out, i-1
                if (x := re.fullmatch(r'if (.+):', t, re.I)):
                    if i >= len(lines) or lines[i][0] <= level:
                        raise ValueError('empty if')
                    yes, i = block(i, lines[i][0])
                    no = []
                    if i < len(lines) and lines[i] == (level, 'otherwise:'):
                        i += 1
                        if i >= len(lines) or lines[i][0] <= level:
                            raise ValueError('empty otherwise')
                        no, i = block(i, lines[i][0])
                    out.append(['if', condition(x[1], variables), yes, no])
                    continue
                t = t.rstrip(';.')

                if (x := re.fullmatch(r'say "(.*)"( instead)?', t)):
                    out.append(['say', x[1]])
                    if x[2]:
                        out.append(['stop'])
                elif (x := re.fullmatch(r'increase the score by (\d+)', t)):
                    out.append(['score', int(x[1])])
                elif (x := re.fullmatch(r'(increase|decrease) the ([\w-]+) of (.+?) by (\d+)', t)):
                    out.append(['increase', ref(x[3], variables), x[2].casefold(), int(x[4]) * (1 if x[1] == 'increase' else -1)])
                elif (x := re.fullmatch(r'now (.+?) is (greeted|ungreeted|credited|uncredited)', t)):
                    out.append(['state', ref(x[1], variables), x[2]])
                elif (x := re.fullmatch(r'now (.+?) carries (.+)', t)):
                    out.append(['move', ref(x[2], variables), ref(x[1], variables)])
                elif t == 'continue the action':
                    out.append(['continue'])
                elif (x := re.fullmatch(r'end the story( finally)? saying "(.*)"', t)):
                    out.append(['end', bool(x[1]), x[2]])
                elif t == 'stop the action':
                    out.append(['stop'])
                elif (x := re.fullmatch(r'try going (\w+)', t)) and {'inside': 'in', 'outside': 'out'}.get(x[1], x[1]) in OPPOSITE:
                    # Delegate to the standard movement action, including its authored rules.
                    out.append(['try-going', {'inside': 'in', 'outside': 'out'}.get(x[1], x[1])])
                elif (x := re.fullmatch(r'try (.+?) the noun', t)) and x[1] in actions:
                    out.append(['try', x[1]])
                else:
                    raise ValueError('unsupported effect: '+t)
            return out, i
        out, i = block(0, lines[0][0])
        if i != len(lines):
            raise ValueError('unresolved rule indentation')
        return out

    for transition in semantic.get('scene_transitions', []):
        try:
            scene = scenes[scene_ref(transition['scene'])]
            event = {'begins':'begin', 'ends':'end'}[transition['event']]
            if scene[event] is not None:
                raise ValueError('multiple transition predicates')
            scene[event] = condition(transition['condition'], ())
        except ValueError as exc:
            diagnostics.append({'code':'unsupported-native-scene', 'message':str(exc), 'span':transition['span']})
    for scene in scenes.values():
        if scene['begin'] is None:
            diagnostics.append({'code':'unsupported-native-scene', 'message':scene['name']+': no supported beginning', 'span':scene['span']})
        if scene['recurring'] and scene['end'] is None:
            diagnostics.append({'code':'unsupported-native-scene', 'message':scene['name']+': recurring scene requires ending', 'span':scene['span']})

    # Each rule records its phase, action selector, condition and ordered effects.
    rules = []
    excluded = []
    for rule in semantic['rules']:
        h = rule['header']
        low = h.casefold()
        # Authoring/debug commands do not drive native gameplay; retain explicit
        # coverage entries, not silently accepted rule stubs.
        if low.startswith('to say coordinates of ') or low in {'carry out mapping', 'carry out exporting world data'}:
            excluded.append({'header':h, 'reason':'authoring utility, not native gameplay', 'span':rule['span']})
            continue
        try:
            during = None
            if low == 'when play begins':
                phase = 'startup'
                action = 'startup'
                tail = ''
            elif (x := re.fullmatch(r'when (.+?) (begins|ends)', h, re.I)):
                phase = 'scene-'+x[2].casefold()
                action = scene_ref(x[1])
                tail = ''
            elif low == 'every turn':
                phase = 'turn'
                action = 'turn'
                tail = ''
            elif (x := re.fullmatch(r'every turn during (.+)', h, re.I)):
                phase = 'turn'
                action = 'turn'
                tail = ''
                during = scene_ref(x[1])
            else:
                x = re.fullmatch(r'(before|instead of|check|carry out|after) (.+)', h, re.I)
                if not x:
                    raise ValueError('unsupported rule header')
                phase = x[1].casefold()
                rest = x[2]
                action = next((a for a in sorted(BUILTINS | set(actions), key=len, reverse=True) if rest.casefold() == a or rest.casefold().startswith(a+' ')), None)
                if not action:
                    raise ValueError('unsupported action')
                tail = rest[len(action):].strip()
            variables = []
            match = {}
            first = False
            when = None
            if tail == 'for the first time' or tail.endswith(' for the first time'):
                first = True
                tail = tail.removesuffix('for the first time').strip()
            if ' during ' in tail:
                tail, sc = tail.rsplit(' during ', 1)
                during = scene_ref(sc)
            elif tail.startswith('during '):
                during = scene_ref(tail[7:])
                tail = ''
            conditional = None
            if ' when ' in tail:
                tail, conditional = tail.split(' when ', 1)
            if tail:
                if (x := re.fullmatch(r'an? (.+?) \(called (\w+)\)', tail)) and x[1] in kinds:
                    match['kind'] = x[1]
                    variables = [x[2]]
                elif (x := re.fullmatch(r'an? (.+?) about "(.*)"', tail)) and x[1] in kinds:
                    match.update(kind=x[1], topic=x[2])
                elif action == 'going' and tail.startswith('to '):
                    match['destination'] = ref(tail[3:])
                elif action == 'going' and (x := re.fullmatch(r'(\w+) through (.+)', tail)):
                    match.update(direction=x[1], portal=ref(x[2]))
                elif action == 'unlocking' and (x := re.fullmatch(r'(.+?) with (.+)', tail)):
                    match.update(noun=ref(x[1]), second=ref(x[2]))
                elif action == 'giving' and (x := re.fullmatch(r'(.+?) to (.+)', tail)):
                    match.update(noun=ref(x[1]), second=ref(x[2]))
                else:
                    match['noun'] = ref(tail)
            if conditional is not None:
                when = condition(conditional, variables)
            effects = parse_body(rule, variables)
            def has_continue(ops):
                return any(op[0] == 'continue' or (op[0] == 'if' and any(has_continue(branch) for branch in op[2:])) for op in ops)
            if has_continue(effects) and (phase != 'after' or effects[-1][0] != 'continue' or has_continue(effects[:-1])):
                raise ValueError('continue the action requires the end of an After rule')
            rules.append(dict(phase=phase, action=action, match=match, first=first, when=when,
                              effects=effects, header=h, span=rule['span'], during=during))
        except ValueError as exc:
            diagnostics.append({'code':'unsupported-native-rule', 'message':f'{h}: {exc}', 'span':rule['span']})

    # Resolve physical-independent navigation and initial object state.
    edges = {}
    portal_edges = {}
    def edge(a, d, b, portal=None):
        if a not in entities or b not in entities or d not in OPPOSITE:
            diagnostics.append({'code':'unsupported-native-exit', 'message':str((a, d, b))})
            return
        old = edges.setdefault(a, {}).get(d)
        if old and old != b:
            diagnostics.append({'code':'conflicting-native-exit', 'message':str((a, d, b, old))})
            return
        edges[a][d] = b
        if portal:
            portal_edges.setdefault(a, {})[d] = portal
    for e in semantic['exits']:
        edge(e['from_key'], e['direction'], e['to_key'])
    for e in semantic['exits']:
        # Inform's reciprocal spatial relation; explicit exits win.
        if OPPOSITE.get(e['direction']) not in edges.get(e['to_key'], {}):
            edge(e['to_key'], OPPOSITE.get(e['direction']), e['from_key'])
    for p in semantic['portals']:
        if p['key'] not in entities or any(side['room_key'] not in entities for side in p['sides']):
            diagnostics.append({'code':'unresolved-native-portal', 'message':p['name'], 'span':p['span']})
            continue
        a, b = p['sides']
        edge(a['room_key'], a['direction'], b['room_key'], p['key'])
        edge(b['room_key'], b['direction'], a['room_key'], p['key'])
    parents = {}
    keys = {}
    for p in semantic['placements']:
        # Source outlines retain unresolved entities for authoring. They cannot
        # be keys or executable references in the stable-ID native model.
        if p['from_key'] not in entities or (p['to_key'] not in entities and not (p['to_key'] == player == '@player' and p['relation'] in ('carried by', 'worn by'))):
            diagnostics.append({'code':'unresolved-native-placement',
                'message':f"{p['from']} {p['relation']} {p['to']}", 'span':p['span']})
            continue
        if p['relation'] == 'unlocks':
            keys[p['to_key']] = p['from_key']
        else:
            parents[p['from_key']] = p['to_key']
    states = {k:[] for k in entities}
    for k, e in entities.items():
        states[k] = [d['state'] for d in semantic.get('kind_defaults', []) if d['kind'] in (e['kind'], e['category'], 'object') or (d['kind'] == 'thing' and e['category'] == 'person')]
        if e['kind'] == 'door':
            states[k] += ['closed', 'openable']
        if e['kind'] == 'scenery':
            states[k].append('fixed in place')
    for a in semantic['initial_assertions']:
        k = names.get(_norm(a['subject']))
        if k:
            for flag in a['states']:
                opposite = {'open':'closed', 'closed':'open', 'locked':'unlocked', 'unlocked':'locked', 'credited':'uncredited', 'uncredited':'credited'}.get(flag)
                if opposite in states[k]:
                    states[k].remove(opposite)
                if flag not in states[k]:
                    states[k].append(flag)
    start = names.get(_norm(semantic['start']['room'])) if semantic['start'] else None
    if not start:
        diagnostics.append({'code':'missing-start', 'message':'No explicit start room'})
    if player is not None and start is not None:
        parents[player] = start
    return dict(schema='cinterforge.native-game.profile.v1', source_sha256=semantic['source_sha256'],
                compiler_world=semantic.get('compiler_world'), certified=False, diagnostics=diagnostics,
                excluded_utility_rules=excluded, entities=entities, names=names, player=player,
                start=start, edges=edges, portals=portal_edges, keys=keys, parents=parents, states=states,
                max_score=semantic['metadata'].get('maximum_score'), rules=rules, actions=actions,
                grammar=semantic['grammar'], tests=semantic['tests'], metadata=semantic['metadata'], scenes=scenes)


class NativeGame:
    """Deterministic, serializable state for development exploration and tests.

    Explicit experimental opt-in: production builds remain gated until full
    compiler-validated behavior coverage and cross-engine acceptance exist.
    """
    def __init__(self, model, *, provisional=False):
        if not provisional:
            raise ValueError('Native profile is not certified; experimental execution only')
        if model['diagnostics']:
            raise ValueError('Unsupported native semantics: '+json.dumps(model['diagnostics']))
        if (model.get('compiler_world') or {}).get('identity_resolved') is False:
            raise ValueError('Unresolved compiler identities; native execution unavailable')
        self.model = deepcopy(model)
        self.identity = hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest()
        self.state = dict(parents=deepcopy(model['parents']), states=deepcopy(model['states']), score=0,
                        properties={k:{p:v['value'] for p, v in e['properties'].items()} for k, e in model['entities'].items()},
                        seen=[], finished=False, won=False,
                        scenes={k:{'active':False, 'begun':False, 'ended':False} for k in model.get('scenes', {})})
        self.messages = []
        self.action_discoveries = set()
        self._dispatch('startup', {})
        self._scene_tick(startup=True)

    @property
    def room(self):
        return self.state['parents'][self.model['player']]

    def snapshot(self):
        """Copy all mutable game state, bound to the exact model hash."""
        return deepcopy({'model':self.identity, 'state':self.state})

    def restore(self, snapshot):
        """Restore a snapshot only within the same semantic profile."""
        if snapshot['model'] != self.identity:
            raise ValueError('Snapshot belongs to a different model')
        self.state = deepcopy(snapshot['state'])
        self.messages = []
        self.action_discoveries.clear()
    def _name(self, k):
        return self.state['properties'].get(k, {}).get('printed name', self.model['entities'].get(k, {}).get('name', 'player'))
    def room_presentation(self):
        """Current authored room name and description, without advancing a turn."""
        room = self.room
        return {'room': room, 'name': self._name(room),
                'description': str(self.state['properties'].get(room, {}).get('description', ''))}

    def _kind(self, k, kind):
        e = self.model['entities'].get(k, {})
        return e.get('kind') == kind or e.get('category') == kind
    def _visible(self, k):
        if k in self.model['portals'].get(self.room, {}).values():
            return True
        seen = set()
        while k not in seen:
            if k in (self.room, self.model['player']):
                return True
            seen.add(k)
            parent = self.state['parents'].get(k)
            if parent is None or (self._kind(parent, 'container') and 'closed' in self.state['states'].get(parent, [])):
                return False
            k = parent
        return False
    def _ref(self, k, ctx):
        return ctx.get('noun') if k == '$noun' else k
    def _condition(self, c, ctx):
        op, *a = c
        if op == 'all':
            return all(self._condition(part, ctx) for part in a)
        if op == 'max-score':
            return self.state['score'] == self.model['max_score']
        if op == 'play-begins':
            return bool(ctx.get('startup'))
        if op == 'scene':
            return self.state['scenes'][a[0]][{'happening':'active', 'ended':'ended', 'begun':'begun'}[a[1]]]
        if op in ('score-test', 'number-test'):
            if op == 'score-test':
                number, comparison, target = self.state['score'], *a
            else:
                number = self.state['properties'].get(self._ref(a[0], ctx), {}).get(a[1], 0)
                comparison, target = a[2:]
                if type(number) is not int:
                    raise ValueError('Expected numeric property: '+a[1])
            return {'':number == target, 'at least':number >= target, 'at most':number <= target,
                    'greater than':number > target, 'less than':number < target}[comparison]
        k = self._ref(a[0], ctx)
        if op == 'not-kind':
            return not self._kind(k, a[1])
        if op == 'state':
            flags = self.state['states'].get(k, [])
            return a[1] in flags or (a[1] == 'unlocked' and 'locked' not in flags)
        if op == 'parent':
            return self.state['parents'].get(k) == self._ref(a[1], ctx)
        raise ValueError(op)
    def _say(self, text, ctx):
        def sub(m):
            s = m[1]
            k = ctx.get('noun')
            props = self.state['properties'].get(k, {})
            if s in ('line break', 'paragraph break'):
                return '\n' if s == 'line break' else '\n\n'
            if s == 'score':
                return str(self.state['score'])
            if s == 'maximum score':
                return str(self.model['max_score'])
            if s.startswith('printed name of the assigned-worker of '):
                return self._name(self.model['names'].get(_norm(props.get('assigned-worker', ''))))
            if s.startswith('printed name of ') or s.startswith('the '):
                return self._name(k)
            if s.startswith('character-key of '):
                return k
            raise ValueError('Unsupported text substitution: '+s)
        self.messages.append(re.sub(r'\[([^]]+)\]', sub, text))
    def _effects(self, effects, ctx):
        for op, *a in effects:
            if op == 'say':
                self._say(a[0], ctx)
            elif op == 'score':
                self.state['score'] += a[0]
            elif op == 'increase':
                p = self.state['properties'].setdefault(self._ref(a[0], ctx), {})
                p[a[1]] = p.get(a[1], 0)+a[2]
            elif op == 'state':
                flags = self.state['states'].setdefault(self._ref(a[0], ctx), [])
                other = {'greeted':'ungreeted', 'ungreeted':'greeted', 'credited':'uncredited', 'uncredited':'credited'}[a[1]]
                if other in flags:
                    flags.remove(other)
                if a[1] not in flags:
                    flags.append(a[1])
            elif op == 'move':
                item, holder = (self._ref(value, ctx) for value in a)
                if not self._kind(item, 'thing') or (not self._kind(holder, 'person') and holder != self.model['player']):
                    raise ValueError('Invalid ownership transfer')
                cursor = holder
                seen = set()
                while cursor is not None and cursor not in seen:
                    if cursor == item:
                        raise ValueError('Cyclic ownership transfer')
                    seen.add(cursor)
                    cursor = self.state['parents'].get(cursor)
                self.state['parents'][item] = holder
            elif op == 'continue':
                return False
            elif op == 'if':
                if self._effects(a[1] if self._condition(a[0], ctx) else a[2], ctx):
                    return True
            elif op == 'end':
                self.state.update(finished=True, won=a[0])
                self._say(a[1], ctx)
                return True
            elif op == 'try-going':
                self._dispatch('going', {'direction': a[0]})
                return True
            elif op == 'try':
                self._dispatch(a[0], ctx)
                return True
            elif op == 'stop':
                return True
            else:
                raise ValueError(op)
        return False

    def _phase(self, phase, action, ctx):
        """Dispatch matching rules in authored order for one action phase."""
        for i, r in enumerate(self.model['rules']):
            if r['phase'] != phase or r['action'] != action:
                continue
            if r.get('during') and not self.state['scenes'][r['during']]['active']:
                continue
            if any(not self._kind(ctx.get('noun'), v) if k == 'kind' else ctx.get(k) != v for k, v in r['match'].items()):
                continue
            if r['when'] and not self._condition(r['when'], ctx):
                continue
            marker = str(i)
            if r['first'] and marker in self.state['seen']:
                continue
            if r['first']:
                self.state['seen'].append(marker)
            stopped = self._effects(r['effects'], ctx)
            if stopped or phase == 'instead of':
                return True
        return False

    def _dispatch(self, action, ctx):
        # Capture stable IDs at the actual dispatch boundary (including nested
        # authored actions and parsed commands), never by parsing output text.
        # Visibility is evaluated before the action can move or consume an
        # entity. The enclosing StorySession still owns transaction commit.
        observed = {key for key in (ctx.get('noun'), ctx.get('second'))
                    if key in self.model['entities'] and self._visible(key)}
        accepted = self._dispatch_action(action, ctx)
        if accepted:
            self.action_discoveries.update(observed)
        return accepted

    def _dispatch_action(self, action, ctx):
        """Apply checks, default action mechanics, then authored effects."""
        if self.state['finished']:
            return False
        if action == 'startup':
            self._phase('startup', action, ctx)
            return True
        if action == 'going':
            d = ctx['direction']
            ctx = dict(ctx, destination=self.model['edges'].get(self.room, {}).get(d), portal=self.model['portals'].get(self.room, {}).get(d))
            if not ctx['destination']:
                self.messages.append('No exit.')
                return False
        elif ctx.get('noun') and not self._visible(ctx['noun']):
            self.messages.append('Not visible.')
            return False
        if action == 'giving':
            recipient = ctx.get('second')
            if (not self._kind(recipient, 'person') or not self._visible(recipient)
                    or self.state['parents'].get(ctx.get('noun')) != self.model['player']):
                return False
        for phase in ('before', 'instead of', 'check'):
            if self._phase(phase, action, ctx):
                return phase == 'instead of'
        n = ctx.get('noun')
        flags = self.state['states'].get(n, [])
        player = self.model['player']
        if action == 'going':
            p = ctx['portal']
            if p:
                f = self.state['states'][p]
                if 'locked' in f:
                    self.messages.append('Locked.')
                    return False
                if 'closed' in f:
                    f.remove('closed')
                    f.append('open')
            self.state['parents'][player] = ctx['destination']
            self.messages.append(self._name(self.room))
        elif action == 'taking':
            if not self._kind(n, 'thing') or self._kind(n, 'door') or 'fixed in place' in flags or self.state['parents'].get(n) == player:
                return False
            if self._kind(self.state['parents'].get(n), 'person'):
                return False
            self.state['parents'][n] = player
        elif action == 'dropping':
            if self.state['parents'].get(n) != player:
                return False
            self.state['parents'][n] = self.room
        elif action == 'opening':
            if 'openable' not in flags or 'locked' in flags or 'open' in flags:
                return False
            if 'closed' in flags:
                flags.remove('closed')
            flags.append('open')
        elif action == 'unlocking':
            k = ctx.get('second')
            if self.model['keys'].get(n) != k or self.state['parents'].get(k) != player or 'locked' not in flags:
                return False
            flags.remove('locked')
            flags.append('unlocked')
        elif action == 'examining':
            self.messages.append(str(self.state['properties'].get(n, {}).get('description', self._name(n))))
        elif action == 'looking':
            presentation = self.room_presentation()
            self.messages.append(presentation['name'])
            if presentation['description']:
                self.messages.append(presentation['description'])
        elif action not in self.model['actions']:
            return False
        if not self._phase('carry out', action, ctx):
            self._phase('after', action, ctx)
        return True
    def _scene_tick(self, *, startup=False):
        # Bounded experimental semantics: one transition per scene per boundary,
        # then cascade other eligible scenes in authored order. No hidden turns.
        transitioned = set()
        ctx = {'startup':startup}
        while not self.state['finished']:
            changed = False
            for key, spec in self.model.get('scenes', {}).items():
                if key in transitioned:
                    continue
                state = self.state['scenes'][key]
                event = None
                if state['active'] and spec['end'] and self._condition(spec['end'], ctx):
                    state.update(active=False, ended=True)
                    event = 'ends'
                elif not state['active'] and (not state['begun'] or spec['recurring']) and self._condition(spec['begin'], ctx):
                    state.update(active=True, begun=True, ended=False)
                    event = 'begins'
                if event:
                    transitioned.add(key)
                    changed = True
                    self._phase('scene-'+event, key, ctx)
                    if self.state['finished']:
                        return
            if not changed:
                return

    def act(self, action, **ctx):
        """Execute one stable-ID action and advance eligible scene/turn rules."""
        self.messages = []
        self.action_discoveries.clear()
        if action not in BUILTINS and action not in self.model['actions']:
            raise ValueError('Unknown action')
        if action in {'mapping', 'exporting world data'}:
            raise ValueError('Authoring utility is not a native game action')
        for k in ('noun', 'second'):
            if k in ctx and ctx[k] not in self.model['entities']:
                raise ValueError('Unknown entity')
        accepted = self._dispatch(action, ctx)
        return self._finish_turn(accepted)

    def _finish_turn(self, accepted):
        if accepted and not self.state['finished']:
            self._scene_tick()
            if not self.state['finished']:
                self._phase('turn', 'turn', {})
        return dict(accepted=accepted, output='\n'.join(self.messages), room=self.room, score=self.state['score'], finished=self.state['finished'], won=self.state['won'])

    def observe_ownership(self, owners):
        """Apply a batch of confirmed external ownership facts, then turn rules.

        Only trusted host observations of unique semantic Things are accepted.
        This does not execute a taking/giving action, authorize a physical
        transaction, or invent a quantity model. The host has already observed
        the outcome in its own gameplay authority. Repeated facts are no-ops.
        """
        if not isinstance(owners, dict) or not owners:
            raise ValueError('Ownership observation requires a nonempty mapping')
        entities = self.model['entities']
        player = self.model['player']
        proposed = deepcopy(self.state['parents'])
        for item, holder in owners.items():
            if (not isinstance(item, str) or item == player or
                    entities.get(item, {}).get('category') != 'thing' or
                    self._kind(item, 'door') or 'fixed in place' in self.state['states'].get(item, [])):
                raise ValueError('Invalid observed movable Thing')
            if holder is not None and (not isinstance(holder, str) or
                    (holder != player and not any(self._kind(holder, kind) for kind in ('person', 'room', 'container', 'supporter')))):
                raise ValueError('Invalid observed owner/location')
            proposed[item] = holder
        for item in owners:
            cursor, seen = item, set()
            while cursor is not None:
                if cursor in seen:
                    raise ValueError('Cyclic observed ownership')
                seen.add(cursor)
                cursor = proposed.get(cursor)
        self.messages = []
        if self.state['finished'] or proposed == self.state['parents']:
            return self._finish_turn(False)
        before = self.snapshot()
        try:
            self.state['parents'] = proposed
            return self._finish_turn(True)
        except Exception:
            self.restore(before)
            raise
    def command(self, text):
        """Minimal development parser. Minecraft callers use stable-ID act()."""
        s = text.strip().casefold()
        direction = s.removeprefix('go ')
        d = ALIASES.get(direction, {'inside': 'in', 'outside': 'out'}.get(direction, direction))
        if d in OPPOSITE:
            return self.act('going', direction=d)
        if s == 'look':
            return self.act('looking')
        def lookup(name):
            direct = self.model['names'].get(_norm(name))
            if direct is not None:
                return direct
            matches = {self.model['names'][_norm(g['target'])] for g in self.model['grammar']
                       if _norm(g['target']) in self.model['names']
                       and _norm(name) in {_norm(p) for p in g['patterns']}}
            return next(iter(matches)) if len(matches) == 1 else None
        if (m := re.fullmatch(r'give (.+) to (.+)', s)):
            return self.act('giving', noun=lookup(m[1]), second=lookup(m[2]))
        for g in self.model['grammar']:
            action = g['target'].casefold()
            # Authored fixed-direction grammar, e.g. a named entrance.
            # Both physical entry and text aliases execute the same going rules.
            if action.startswith('going ') and s in {p.casefold() for p in g['patterns']}:
                direction = action.removeprefix('going ')
                direction = {'inside': 'in', 'outside': 'out'}.get(direction, direction)
                if direction in OPPOSITE:
                    return self.act('going', direction=direction)
            if action not in self.model['actions']:
                continue
            for p in g['patterns']:
                for placeholder in ('[someone]', '[something]'):
                    if p.endswith(' '+placeholder):
                        prefix = p[:-len(placeholder)].casefold()
                        if s.startswith(prefix):
                            return self.act(action, noun=lookup(s[len(prefix):]))
                if s == p.casefold() and action not in {'mapping', 'exporting world data'}:
                    return self.act(action)
        if (m := re.fullmatch(r'unlock (.+) with (.+)', s)):
            return self.act('unlocking', noun=lookup(m[1]), second=lookup(m[2]))
        for verb, a in [('take', 'taking'), ('drop', 'dropping'), ('open', 'opening'), ('examine', 'examining')]:
            if s.startswith(verb+' '):
                return self.act(a, noun=lookup(s[len(verb)+1:]))
        raise ValueError('Unsupported command: '+text)

    def action_candidates(self):
        """Enumerate bounded-profile actions; dispatch remains the authority.

        These are candidates, not guaranteed legal actions. No interpreter,
        story-name switch or authored solution is consulted.
        """
        if self.state['finished']:
            return
        for direction in sorted(self.model['edges'].get(self.room, {})):
            yield {'action':'going', 'direction':direction}
        player = self.model['player']
        for key, entity in sorted(self.model['entities'].items()):
            if key == player or entity['category'] == 'room' or not self._visible(key):
                continue
            flags = self.state['states'].get(key, [])
            held = self.state['parents'].get(key) == player
            if entity['category'] == 'thing':
                if held:
                    yield {'action':'dropping', 'noun':key}
                    for rule in self.model['rules']:
                        if rule['action'] == 'giving' and rule['match'].get('noun') == key:
                            recipient = rule['match'].get('second')
                            if recipient and self._visible(recipient):
                                yield {'action':'giving', 'noun':key, 'second':recipient}
                elif entity['kind'] != 'door' and 'fixed in place' not in flags:
                    yield {'action':'taking', 'noun':key}
                if 'openable' in flags and 'open' not in flags:
                    yield {'action':'opening', 'noun':key}
                lock_key = self.model['keys'].get(key)
                if 'locked' in flags and lock_key and self.state['parents'].get(lock_key) == player:
                    yield {'action':'unlocking', 'noun':key, 'second':lock_key}
            if any(r['action'] == 'examining' for r in self.model['rules']):
                yield {'action':'examining', 'noun':key}
            for action, spec in sorted(self.model['actions'].items()):
                if spec['definition'].casefold() == 'applying to one visible thing':
                    yield {'action':action, 'noun':key}
            for rule in self.model['rules']:
                if rule['action'] == 'asking' and 'topic' in rule['match']:
                    match = rule['match']
                    if (not match.get('kind') or self._kind(key, match['kind'])) and (not match.get('noun') or match['noun'] == key):
                        yield {'action':'asking', 'noun':key, 'topic':match['topic']}
        for action, spec in sorted(self.model['actions'].items()):
            if spec['definition'].casefold() == 'applying to nothing':
                yield {'action':action}


def reference_command(model, step):
    """Translate a stable-ID action to authored Inform command grammar.

    This is an adapter for reference replay, not native game execution. Do not
    guess a command for a custom action with no supported grammar pattern.
    """
    action = step['action']

    def noun(key):
        return model['entities'][step[key]]['name']

    if action == 'going':
        return step['direction']
    if action == 'looking':
        return 'look'
    verbs = {'taking': 'take', 'dropping': 'drop', 'opening': 'open',
             'examining': 'examine'}
    if action in verbs:
        return f"{verbs[action]} {noun('noun')}"
    if action == 'giving':
        return f"give {noun('noun')} to {noun('second')}"
    if action == 'unlocking':
        return f"unlock {noun('noun')} with {noun('second')}"
    if action == 'asking':
        return f"ask {noun('noun')} about {step['topic']}"
    for grammar in model['grammar']:
        if grammar['target'].casefold() != action:
            continue
        for pattern in grammar['patterns']:
            if 'noun' in step:
                for placeholder in ('[someone]', '[something]'):
                    if pattern.endswith(' '+placeholder):
                        return pattern.replace(placeholder, noun('noun'))
            if 'noun' not in step and '[' not in pattern:
                return pattern
    raise ValueError(f'No supported reference command grammar for {step!r}')


def solve_native_profile(model, *, max_expansions=5000, max_states=30000, max_depth=512):
    """Bounded deterministic best-first exploration of the native profile.

    This is a development solver, not a proof of full Inform equivalence or of
    unsolvability. The returned winning route is replayed independently from
    the initial state. Limits are explicit and never imply failure to win.
    """
    import heapq
    from itertools import count
    if min(max_expansions, max_states, max_depth) < 1:
        raise ValueError('Native exploration limits must be positive')
    game = NativeGame(model, provisional=True)
    def fingerprint(snapshot):
        # State flags and first-time rule markers are sets semantically. Other
        # fields retain their exact representation; no lossy room/score hash.
        state = dict(snapshot['state'])
        state['states'] = {k:sorted(v) for k, v in state['states'].items()}
        state['seen'] = sorted(state['seen'])
        return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    initial = game.snapshot()
    first = fingerprint(initial)
    serial = count()
    frontier = [(-game.state['score'], 0, next(serial), first, initial)]
    parents = {first:None}
    expansions = 0
    best_score = game.state['score']
    truncated = False
    while frontier and expansions < max_expansions:
        _, depth, _, current, snapshot = heapq.heappop(frontier)
        game.restore(snapshot)
        if game.state['won']:
            route = []
            while parents[current] is not None:
                current, action = parents[current]
                route.append(action)
            route.reverse()
            replay = NativeGame(model, provisional=True)
            for step in route:
                result = replay.act(**step)
                if not result['accepted']:
                    raise RuntimeError('Native winning route could not be independently replayed')
            if not replay.state['won'] or fingerprint(replay.snapshot()) != fingerprint(snapshot):
                raise RuntimeError('Native winning replay state mismatch')
            return {'status':'won', 'route':route, 'score':replay.state['score'],
                    'room':replay.room, 'expansions':expansions, 'states':len(parents),
                    'scope':'experimental-native-profile-only'}
        if depth >= max_depth or game.state['finished']:
            truncated |= depth >= max_depth
            continue
        expansions += 1
        candidates = list(game.action_candidates())
        for action in candidates:
            game.restore(snapshot)
            result = game.act(**action)
            if not result['accepted']:
                continue
            child = game.snapshot()
            identity = fingerprint(child)
            if identity in parents:
                continue
            if len(parents) >= max_states:
                truncated = True
                continue
            best_score = max(best_score, result['score'])
            parents[identity] = (current, action)
            heapq.heappush(frontier, (-result['score'], depth+1, next(serial), identity, child))
    return {'status':'limit-reached' if truncated or frontier else 'not-found', 'route':[],
            'score':best_score, 'expansions':expansions, 'states':len(parents),
            'scope':'experimental-native-profile-only'}
