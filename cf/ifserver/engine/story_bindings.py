"""Read-only Story-to-World inspection and generated semantic projections.

Inform remains authoritative. No physical overlay is rewritten and no compiler
or game is executed by the live inspector. Build projections use the exact
native profile, not an independently maintained rule language.
"""
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
from cf.ifserver.data.project_paths import authored_root
from collections import Counter
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re


PRODUCTS = ('actions', 'rules', 'scenes', 'scoring')
OVERLAYS = ('people', 'characters', 'places', 'rooms', 'things', 'objects', 'map', 'layout', 'walkthrough', 'world')


def _score_effects(effects):
    for effect in effects or []:
        if isinstance(effect, list) and effect:
            if effect[0] in ('score', 'end'):
                yield effect
            elif effect[0] == 'if':
                for branch in effect[2:]:
                    if isinstance(branch, list):
                        yield from _score_effects(branch)


def generated_semantics(profile):
    """Derived views of the executable profile; no independent authority."""
    common = {'source_sha256': profile['source_sha256'], 'certified': bool(profile.get('certified')),
              'diagnostics': profile.get('diagnostics', [])}
    score_rules = [r for r in profile.get('rules', []) if list(_score_effects(r.get('effects')))]
    # Startup scores are only statically known for unconditional, literal awards.
    initial = 0
    for rule in score_rules:
        if rule['phase'] in ('scene-begins', 'scene-ends'):
            initial = None
            break
        if rule['phase'] != 'startup':
            continue
        if rule.get('when') or rule.get('during') or any(op[0] not in ('score','state','say') for op in rule['effects']):
            initial = None
            break
        initial += sum(op[1] for op in rule['effects'] if op[0] == 'score')
    if profile.get('diagnostics'):
        initial = None
    return {
        'actions.json': dict(common, schema='cinterforge.story.actions.v1', actions=profile.get('actions', {}), grammar=profile.get('grammar', [])),
        'rules.json': dict(common, schema='cinterforge.story.rules.v1', rules=profile.get('rules', []), excluded_utility_rules=profile.get('excluded_utility_rules', [])),
        'scenes.json': dict(common, schema='cinterforge.story.scenes.v1', scenes=profile.get('scenes', {})),
        'scoring.json': dict(common, schema='cinterforge.story.scoring.v1', initial_score=initial,
                             maximum_score=profile.get('max_score'), rules=score_rules),
    }


def _read(project, rel, buffers):
    path = project / rel
    if not path.resolve().is_relative_to(project) or path.is_symlink():
        return None, 'outside project'
    try:
        if rel in buffers:
            return json.loads(buffers[rel]), None
        if not path.is_file():
            return None, 'missing'
        if path.stat().st_size > 8 * 1024 * 1024:
            return None, 'file exceeds inspection limit'
        return json.loads(path.read_text(encoding='utf-8-sig')), None
    except (ValueError, OSError) as exc:
        return None, str(exc)[:250]


def _link(status, detail='', file=None, key=None):
    result = {'status': status, 'detail': str(detail)}
    if file:
        result['file'] = file
    if key:
        result['key'] = key
    return result


def catalog_identity(record, catalog):
    """Explicit migration aliases only; never derive identity from names or object numbers."""
    alias = {'characters': 'character-key', 'rooms': 'location-key', 'objects': 'thing-key'}.get(catalog)
    identity = record.get(alias, record.get('id')) if alias else record.get('id')
    if not isinstance(identity, str) or not identity.strip():
        raise ValueError('Invalid catalog identity: ' + str(record.get('id')))
    if alias and alias in record and not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', identity):
        raise ValueError('Invalid explicit ' + alias + ': ' + identity)
    return identity


def _person_representation_links(record, placement, project, assets, filename, key):
    """Report authoring coverage, not live Minecraft acceptance."""
    r = record or {}
    p = placement or {}
    portrait = r.get('portrait')
    if isinstance(portrait, str) and portrait:
        rel = portrait.removeprefix('Data/').removeprefix('Source/')
        target = (authored_root(project) / rel).resolve() if project else None
        if target and target.is_relative_to((authored_root(project)).resolve()) and target.is_file():
            image = _link('unspecified' if r.get('portrait_placeholder') else 'linked',
                          'Placeholder portrait; replace artwork' if r.get('portrait_placeholder') else 'Local portrait present', filename, key)
        else:
            image = _link('missing', 'Portrait file not found: ' + portrait, filename, key)
    else:
        image = _link('unverified' if any(r.get(k) for k in ('image','character-asset','asset3d_uci')) else 'missing',
                      'No explicit portrait; shared asset resolution not verified', filename if record else None, key)
    if r.get('runtime_representation') == 'external-only':
        return {'Portrait': image, 'Java': _link('not-required'), 'Bedrock': _link('not-required')}
    java = _link('declared' if _xyz(p.get('anchor')) else 'missing',
                 'Authored Java placement; entity spawn not verified' if _xyz(p.get('anchor')) else 'No authored physical character placement',
                 authored_member(authored_root(project), 'layout.json').relative_to(project).as_posix() if project and authored_member(authored_root(project), 'layout.json').is_file() else None, key)
    ref = next((r.get(k) for k in ('character-asset','asset3d_uci','asset_ref','asset3d') if isinstance(r.get(k),str) and r.get(k)), None)
    if not ref:
        ref = next((x.get('uci') for x in r.get('assets',[]) if isinstance(x,dict) and x.get('uci')), None) if isinstance(r.get('assets'),list) else None
    # A UCI identifies shared artwork, not a verified Bedrock entity. Native
    # fallback may exist; absence of a custom asset does not block text play.
    if not ref:
        bedrock = _link('missing','No custom Bedrock character asset binding; native fallback not verified',filename if record else None,key)
    else:
        asset = _asset_link(r, None, assets)
        bedrock = _link('missing' if asset['status']=='missing' else 'conflict' if asset['status']=='conflict' else 'unverified',
                        ref + ' · Blockify entity geometry, textures, animations and behavior not verified',filename,key)
    return {'Portrait': image, 'Java': java, 'Bedrock': bedrock}


def _xyz(v):
    return isinstance(v, list) and len(v) == 3 and all(type(x) in (int, float) and math.isfinite(x) for x in v)


def _asset_link(record, placement, root):
    """Distinguish authored references from local availability and live runtime verification."""
    r = record or {}
    p = placement or {}
    refs = [p.get('path'), r.get('character-asset'), r.get('asset3d_uci'), r.get('asset_ref'), r.get('asset3d')]
    refs.extend(x.get('uci') for x in r.get('assets', []) if isinstance(x, dict)) if isinstance(r.get('assets'), list) else None
    ref = next((x for x in refs if isinstance(x, str) and x), None)
    native = p.get('object') or r.get('minecraft_id')
    if not ref:
        return _link('declared', str(native) + ' · runtime not verified') if native else _link('not-required' if r.get('runtime_representation') == 'external-only' else 'unspecified', 'No explicit custom asset reference')
    if root is None or not root.is_dir():
        return _link('unverified', ref + ' · Assets library unavailable')
    if ref.startswith('Assets/'):
        relative = PurePosixPath(ref)
        if '..' not in relative.parts and '\\' not in ref:
            target = root.joinpath(*relative.parts[1:]).resolve()
            if target.is_relative_to(root) and target.is_file():
                return _link('linked', ref + ' · local file present')
        return _link('missing', ref + ' · local file not found')
    if re.fullmatch(r'CINTERASST[A-Za-z0-9#_-]{5,90}', ref):
        # Canonical assets use category[/subgroup]/UCI; do not walk arbitrary packs.
        matches = [p for pattern in (ref, '*/'+ref, '*/*/'+ref) for p in root.glob(pattern)
                   if p.is_dir() and not p.is_symlink() and p.resolve().is_relative_to(root)]
        valid = []
        for p in matches:
            try:
                if json.loads((p/'manifest.json').read_text(encoding='utf-8')).get('uci') == ref:
                    valid.append(p)
            except (ValueError, OSError, AttributeError):
                pass
        return _link('linked' if len(valid)==1 else 'conflict' if len(valid)>1 else 'missing', ref + ' · local manifest, not runtime verification')
    return _link('unverified', ref + ' · unsupported local reference type')


def inspect_story_bindings(project, outline, profile, *, buffers=None, assets=None, source_file=None):
    project = Path(project).resolve() if project else None
    assets = Path(assets).resolve() if assets else None
    buffers = buffers or {}
    tabs = {name: [] for name in ('People', 'Places', 'Things', 'Actions', 'Rules', 'Scenes', 'Scoring', 'Walkthrough', 'World')}
    result = {'tabs': tabs, 'source_sha256': outline['source_sha256'], 'diagnostics': profile.get('diagnostics', []),
              'build': 'No verified matching Build', 'overlay_errors': []}
    prefix = authored_member(authored_root(project), 'world.json').parent.relative_to(project).as_posix() + '/' if project else 'Data/'
    data = {}
    for name in OVERLAYS:
        rel = prefix+name+'.json'
        value, error = _read(project, rel, buffers) if project else (None, 'no Story project selected')
        if not error and name in ('people', 'places', 'things'):
            from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
            try:
                value = resolve_catalog(authored_root(project), name, value)
            except (OSError, ValueError) as exc:
                error = str(exc)
        data[name] = (value, error)
        if error and error != 'missing' and project:
            result['overlay_errors'].append({'file':rel,'error':error})
    layout = data['layout'][0] if isinstance(data['layout'][0], dict) else {}
    map_entry = prefix+'map.json' if data['map'][0] is not None else None
    logical = data['map'][0] if isinstance(data['map'][0], dict) else {}
    if data['map'][1] == 'missing':
        from cf.ifserver.data.project_source import layout_map_overlay
        logical = layout_map_overlay(layout)
        if logical:
            map_entry = prefix+'layout.json'
    map_rooms = logical.get('rooms', {})
    map_rooms = map_rooms if isinstance(map_rooms, dict) else {}
    by_map = {}
    for mk, row in map_rooms.items():
        if isinstance(row, dict):
            stable = row.get('location_id') or (mk if re.fullmatch(r'[a-z0-9][a-z0-9_-]*', mk) else None)
            if isinstance(stable, str):
                by_map.setdefault(stable, []).append((mk,row))
    entities = outline.get('entities', [])
    keys = Counter(e.get('key') for e in entities if e.get('key'))
    source_id = source_file or ''
    built = set()
    if project:
        try:
            from cf.ifserver.data.project_source import verify_inform7_candidate_source, read_inform7_candidate_member
            story = project/'Story'
            receipt = json.loads((story/'candidate.json').read_text(encoding='utf-8'))
            verify_inform7_candidate_source(project, receipt)
            if receipt['source_sha256'] == outline['source_sha256']:
                native = json.loads(read_inform7_candidate_member(story, receipt, 'native_game.json'))
                if native.get('source_sha256') == outline['source_sha256']:
                    expected = generated_semantics(native)
                    for file in expected:
                        if file in receipt['files'] and json.loads(read_inform7_candidate_member(story, receipt, file)) == expected[file]:
                            built.add(file)
                    result['build'] = 'Matching source and verified native profile · not gameplay certification'
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
            pass
    for name, category, legacy in (('people','person','characters'), ('places','room','rooms'), ('things','thing','objects')):
        tab = tabs[name.title()]
        chosen = [k for k in (name,legacy) if data[k][1] != 'missing' and data[k][1] != 'no Story project selected']
        catname = chosen[0] if len(chosen)==1 else name
        filename = prefix+''+catname+'.json'
        raw,error = data[catname]
        if len(chosen)>1:
            error = 'Multiple catalog authorities: '+', '.join(chosen)
        rows = list(raw['records'].values()) if isinstance(raw, dict) and isinstance(raw.get('records'), dict) else raw
        if not isinstance(rows,list):
            rows=[]
            error=error or 'Expected catalog array or records object'
        lookup = {}
        for r in rows:
            if isinstance(r,dict) and isinstance(r.get('id'),str):
                try:
                    identity = catalog_identity(r, catname)
                except ValueError as exc:
                    error = str(exc)
                    identity = r['id']
                lookup.setdefault(identity,[]).append(r)
        placements = layout.get(name, {})
        placements = placements if isinstance(placements,dict) else {}
        placements = {k:v for k,v in placements.items() if isinstance(k,str)}
        source_keys = set()
        for e in (x for x in entities if x.get('category')==category):
            key=e.get('key');source_keys.add(key)
            records=lookup.get(key,[]);record=records[0] if len(records)==1 else None
            row={'name':e['name'],'key':key,'line':e.get('span',{}).get('line'),'detail':e.get('kind',''),'links':{}}
            link=row['links']
            link['Story']=_link('linked' if key and keys[key]==1 else 'conflict','Stable key' if key else 'Stable key missing')
            if error: link['JSON']=_link('conflict' if error!='missing' else 'missing',error,filename if raw is not None else None,key)
            elif not key or keys[key]>1 or len(records)>1: link['JSON']=_link('conflict','Ambiguous identity',filename,key)
            elif not record: link['JSON']=_link('missing','No matching stable ID',filename,key)
            else:
                conflicts=[]
                if category=='room' and isinstance(record.get('connections'),dict):
                    edges=profile.get('edges',{}).get(key,{})
                    conflicts.extend(f'{direction}: {target} != {edges.get(direction)}' for direction,target in record['connections'].items() if edges.get(direction)!=target)
                holder=record.get('initial_holder')
                parent=profile.get('parents',{}).get(key)
                if isinstance(holder,dict) and holder.get('id') and parent and holder['id']!=parent: conflicts.append('Initial holder differs from Inform: '+str(parent))
                if record.get('runtime_representation')=='external-only': conflicts.append('Declared external-only but present in Inform')
                link['JSON']=_link('conflict' if conflicts else 'linked','; '.join(conflicts) or 'Stable ID matches',filename,key)
            if category=='room':
                nodes=by_map.get(key,[])
                valid=len(nodes)==1 and _xyz(nodes[0][1].get('localXYZ'))
                link['Map']=_link('linked' if valid else 'conflict' if len(nodes)>1 else 'missing', 'Logical coordinates' if valid else 'No unique placed logical node', map_entry, nodes[0][0] if nodes else key)
            placement=placements.get(key)
            if isinstance(placement,dict):
                ok=_xyz(placement.get('anchor'))
                link['Layout']=_link('linked' if ok else 'conflict',str(placement.get('anchor')) if ok else 'Invalid anchor',prefix+'layout.json',key)
            else:
                required=bool(record and record.get('runtime_representation')=='native') or category=='person' and bool(layout)
                optional=bool(record and record.get('runtime_representation')=='external-only')
                link['Layout']=_link('missing' if required else 'not-required' if optional else 'unspecified','No explicit physical placement' if not required else 'Expected physical placement',prefix+'layout.json' if layout else None,key)
            link['Asset']=_asset_link(record,placement if isinstance(placement,dict) else None,assets)
            if category == 'person':
                link.update(_person_representation_links(record, placement if isinstance(placement,dict) else None, project, assets, filename, key))
            tab.append(row)
        for key in sorted(set(lookup)|set(placements)):
            if key in source_keys:continue
            rs=lookup.get(key,[]);r=rs[0] if rs else {};p=placements.get(key)
            external=r.get('runtime_representation')=='external-only';legacy_key=bool(re.fullmatch(r'object:\d+',key))
            tab.append({'name':r.get('name',key),'key':key,'detail':'Authored overlay only','links':{
                'Story':_link('not-required' if external else 'conflict' if legacy_key else 'overlay-only','External catalog' if external else 'Legacy object number is not a stable ID' if legacy_key else 'No source stable ID'),
                'JSON':_link('conflict' if len(rs)>1 or error else 'overlay-only' if rs else 'unspecified', 'Duplicate or ambiguous catalog' if len(rs)>1 or error else '',filename if rs else None,key),
                'Layout':_link('linked' if isinstance(p,dict) and _xyz(p.get('anchor')) else 'conflict' if p is not None else 'not-required' if external else 'unspecified', '', prefix+'layout.json' if p is not None else None,key),
                'Asset':_asset_link(r,p if isinstance(p,dict) else None,assets)}})
    def behavior(tab, name, span, detail, status, file, key=None):
        tabs[tab].append({'name':name,'line':(span or {}).get('line'),'detail':detail,'links':{
            'Native':_link(status, 'Bounded source profile; not runtime parity'),
            'Generated JSON':_link('linked' if file in built else 'unverified','Matching Build file' if file in built else 'Build required or stale','Story/'+file if file in built else None,key)}})
    for a in outline.get('actions',[]):
        key=a['name'].casefold(); patterns=[p for g in outline.get('grammar',[]) if g['target'].casefold()==key for p in g['patterns']]
        utility='out of world' in a.get('definition','').lower()
        # The profile retaining an action declaration does not prove executable dispatch.
        compiled=any(r.get('action')==key for r in profile.get('rules',[]))
        behavior('Actions',a['name'],a.get('span'),a.get('definition','')+' · '+', '.join(patterns), 'not-required' if utility else 'compiled' if compiled else 'unverified','actions.json',key)
    rules={r['header']:r for r in profile.get('rules',[])}
    excluded={r['header'] for r in profile.get('excluded_utility_rules',[])}
    for r in outline.get('rules',[]):
        key=r['header'];compiled=rules.get(key)
        behavior('Rules',key,r.get('span'),json.dumps({'phase':compiled.get('phase'),'when':compiled.get('when'),'effects':compiled.get('effects')},ensure_ascii=False) if compiled else r.get('body',''), 'compiled' if compiled else 'not-required' if key in excluded else 'unsupported','rules.json',key)
    for s in outline.get('scenes',[]):
        key=s['name'].casefold();native=profile.get('scenes',{}).get(key)
        behavior('Scenes',s['name'],s.get('span'),json.dumps(native,ensure_ascii=False) if native else '', 'compiled' if native and native.get('begin') is not None else 'unsupported','scenes.json',key)
    behavior('Scoring','Maximum score',None,str(profile.get('max_score')), 'declared' if profile.get('max_score') is not None else 'unspecified','scoring.json')
    for r in generated_semantics(profile)['scoring.json']['rules']:
        behavior('Scoring',r['header'],r.get('span'),json.dumps(r.get('effects'),ensure_ascii=False),'compiled','scoring.json',r['header'])
    walk,walk_error=data['walkthrough']; commands=walk if isinstance(walk,list) else walk.get('commands',[]) if isinstance(walk,dict) else []
    if not isinstance(commands,list):
        walk_error='Expected commands array';commands=[]
    def norm(s): return ' '.join(s.lower().split())
    normalized=[norm(c) if isinstance(c,str) else None for c in commands]
    def command_binding(value):
        # Static command/operand recognition only. No session mutation or
        # implicit claims that the action can succeed at this step.
        from .native_game import ALIASES, OPPOSITE
        if not isinstance(value,str) or not value.strip():
            return _link('conflict','Invalid command')
        command=norm(value); direction=ALIASES.get(command,command)
        if direction in OPPOSITE: return _link('declared','going · '+direction+' · not replayed')
        if command=='look': return _link('declared','looking · not replayed')
        names=profile.get('names',{})
        def operand(text):
            name = re.sub(r'^the\s+','',text.strip()).casefold()
            if name in names:
                return names[name]
            aliases = {names[g['target'].casefold()] for g in profile.get('grammar', [])
                       if g['target'].casefold() in names and name in [p.casefold() for p in g['patterns']]}
            return next(iter(aliases)) if len(aliases) == 1 else None
        def match(action, args):
            found=[operand(x) for x in args]
            return _link('declared' if all(found) else 'unverified',action+' · '+', '.join(k or ('unresolved: '+v) for k,v in zip(found,args))+' · not replayed')
        for grammar in profile.get('grammar',[]):
            action=grammar['target'].casefold()
            if action not in profile.get('actions',{}):continue
            for pattern in grammar['patterns']:
                p=pattern.casefold()
                if p.endswith(' [someone]') and command.startswith(p[:-len('[someone]')]):
                    return match(action,[command[len(p)-len('[someone]'):]])
                if command==p:return _link('declared',action+' · not replayed')
        if (m:=re.fullmatch(r'unlock (.+) with (.+)',command)):return match('unlocking',list(m.groups()))
        if (m:=re.fullmatch(r'give (.+) to (.+)',command)):return match('giving',list(m.groups()))
        for verb,action in [('take','taking'),('drop','dropping'),('open','opening'),('examine','examining')]:
            if command.startswith(verb+' '):return match(action,[command[len(verb)+1:]])
        return _link('unverified','No supported static command match; may be valid Inform grammar')
    for t in outline.get('tests',[]):
        seq=[norm(c) for c in t['commands'].split('/') if c.strip()]
        matched=bool(seq) and any(normalized[i:i+len(seq)]==seq for i in range(len(normalized)))
        tabs['Walkthrough'].append({'name':t['name'],'line':t.get('span',{}).get('line'),'detail':t['commands'],'links':{'Walkthrough':_link('linked' if matched else 'unspecified','Exact command subsequence' if matched else 'Independent test; no exact walkthrough match',prefix+'walkthrough.json' if walk is not None else None)}})
    for i,c in enumerate(commands):
        tabs['Walkthrough'].append({'name':f'{i+1}. {c}' if isinstance(c,str) else f'{i+1}. Invalid command','detail':'Authored walkthrough · execution not verified','links':{'Walkthrough':_link('declared' if isinstance(c,str) and c.strip() else 'conflict','',prefix+'walkthrough.json'), 'Command':command_binding(c)}})
    if walk_error:
        tabs['Walkthrough'].append({'name':'Walkthrough file','links':{'Walkthrough':_link('missing' if walk_error=='missing' else 'conflict',walk_error)}})
    world=data['world'][0];world=world if isinstance(world,dict) else {}
    def worldrow(name,actual,expected=None,compare=False):
        status='missing' if actual is None else 'conflict' if compare and actual!=expected else 'linked' if compare else 'declared'
        tabs['World'].append({'name':name,'detail':f'Inform: {expected}' if compare else '', 'links':{'World':_link(status,json.dumps(actual,ensure_ascii=False),prefix+'world.json' if world else None,name)}})
    worldrow('source',world.get('source'),source_id,bool(source_id))
    worldrow('start_location_id',world.get('start_location_id'),profile.get('start'),True)
    worldrow('maximum_score',world.get('maximum_score'),profile.get('max_score'),True)
    if 'initial_score' in world:
        starting_score = generated_semantics(profile)['scoring.json']['initial_score']
        worldrow('initial_score',world['initial_score'],starting_score,starting_score is not None)
    for k in ('story_id','initial_emerald_balance','coordinate_convention'):
        worldrow(k,world.get(k),project.name if k=='story_id' and project else None,k=='story_id' and bool(project))
    if 'currency' in world:worldrow('currency',world['currency'])
    else:tabs['World'].append({'name':'currency','detail':'Default: Emerald, 1:1','links':{'World':_link('not-required','Optional custom currency configuration',prefix+'world.json' if world else None)}})
    tabs['World'].append({'name':'Build evidence','detail':result['build'],'links':{'Generated JSON':_link('linked' if len(built)==4 else 'unverified',f'{len(built)}/4 verified derived files')}})
    for issue in result['overlay_errors']:
        tabs['World'].append({'name':issue['file'],'detail':issue['error'],'links':{'JSON':_link('conflict',issue['error'],issue['file'])}})
    return result
