"""Read-only authored command path replay; never contact a running game or world."""
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
import json
import math
from pathlib import Path
from cf.ifserver.data.project_paths import authored_root
from cf.ifserver.engine.native_game import NativeGame, compile_native_profile


def story_path_preview(project, source, kind):
    project = Path(project).resolve()
    data = authored_root(project)
    if kind not in ('walkthrough', 'validation'):
        raise ValueError('Invalid Story Path kind')
    def load(path):
        if not path.resolve().is_relative_to(data.resolve()) or path.is_symlink():
            raise PermissionError('Unsafe authored path: ' + str(path))
        return json.loads(path.read_text('utf-8-sig'))
    contract = None
    if kind == 'validation':
        from cf.ifserver.maintenance.update_data import authored_walkthrough
        contract = authored_walkthrough(project)
        if contract is None:
            return {'steps': [], 'note': 'No authored validation path.'}
        commands = contract['commands']
    else:
        commands = load(authored_member(data, 'walkthrough.json'))
    if not isinstance(commands, list) or any(not isinstance(c, str) or not c.strip() for c in commands):
        raise ValueError('Expected an authored command sequence')
    if not commands:
        return {'steps': [], 'note': 'No authored walkthrough steps.'}
    layout = load(authored_member(data, 'layout.json'))
    anchors = {}
    for group in ('places', 'people', 'things'):
        for key, row in layout.get(group, {}).items():
            a = row.get('anchor')
            if isinstance(a, list) and len(a) == 3 and all(type(n) in (int, float) and math.isfinite(n) for n in a):
                if key in anchors:
                    raise ValueError('Ambiguous Layout identity: ' + key)
                anchors[key] = a
    source = Path(source)
    if not source.resolve().is_relative_to(project.resolve()) or source.is_symlink():
        raise PermissionError('Unsafe Inform source')
    profile = compile_native_profile(source.read_text('utf-8-sig'))
    class Trace(NativeGame):
        def act(self, action, **ctx):
            self.trace = (action, dict(ctx))
            return super().act(action, **ctx)
    game = Trace(profile, provisional=True)
    start = {'entity': game.room, 'anchor': anchors.get(game.room), 'score': game.state['score']}
    steps = []
    for i, command in enumerate(commands, 1):
        try:
            before = game.room
            # Capture noun/second before execution so purchases and ownership changes
            # cannot change the location of the action retroactively.
            parents = dict(game.state['parents'])
            game.trace = None
            result = game.command(command)
            action, ctx = game.trace
            if not result['accepted']:
                raise ValueError(result['output'] or 'Action rejected')
            target = game.room if action == 'going' or before != game.room else ctx.get('second') or ctx.get('noun') or before
            key = target
            seen = set()
            while key is not None and key not in seen and key not in anchors:
                seen.add(key)
                key = parents.get(key)
            steps.append({'number': i, 'command': command, 'action': action, 'entity': target,
                          'placement': key if key in anchors else None, 'anchor': anchors.get(key),
                          'room': game.room, 'score': result['score'], 'output': result['output']})
        except (ValueError, KeyError) as exc:
            return {'start': start, 'steps': steps, 'error': f'Step {i} ({command}): {exc}', 'expected_score': contract['expected_score'] if contract else None}
    return {'start': start, 'steps': steps, 'expected_score': contract['expected_score'] if contract else None,
            'score': game.state['score'], 'won': game.state['won'],
            'note': 'Saved authored source replay (provisional); not a validation result or a navigable block-by-block route.'}
