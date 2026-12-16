#!/usr/bin/env python3
"""Read-only IFPlayer machine-state snapshot for cross-machine diagnosis."""
from __future__ import annotations
import argparse, hashlib, json, os, platform, subprocess, sys
from pathlib import Path

from cf.io.CinterFileIO import cinterforgeBuildsRootPath

SCHEMA='cinterforge.if.machine-diagnostic.v1'

def sha(path:Path)->str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def file_row(path:Path, base:Path)->dict:
    return {'path':path.relative_to(base).as_posix(),'size':path.stat().st_size,'sha256':sha(path)}

def inventory(root:Path, base:Path)->list[dict]:
    if not root.is_dir(): return []
    return [file_row(p,base) for p in sorted(root.rglob('*')) if p.is_file() and p.name not in {'.DS_Store'} and '__pycache__' not in p.parts and p.suffix!='.pyc']

def git(repo:Path)->dict:
    def run(*args):
        p=subprocess.run(['git','-C',str(repo),*args],text=True,capture_output=True)
        return p.stdout.strip() if p.returncode==0 else ''
    return {'head':run('rev-parse','HEAD'),'branch':run('branch','--show-current'),'status_porcelain':run('status','--porcelain=v1')}

def json_summary(path:Path)->dict:
    if not path.is_file(): return {'present':False}
    row={'present':True,'size':path.stat().st_size,'sha256':sha(path)}
    try:
        d=json.loads(path.read_text(encoding='utf-8'))
        if isinstance(d,dict):
            row['schema']=d.get('schema','')
            for key in ('story_id','story','runtime_filename','runtime_relative_path','component_count'):
                if key in d: row[key]=d[key]
            for key in ('rooms','connections','states','transitions','objects','characters'):
                if key in d and isinstance(d[key],(list,dict)): row[key+'_count']=len(d[key])
    except Exception as e: row['json_error']=str(e)
    return row

def find_repo(start:Path)->Path:
    p=start.resolve()
    for q in (p,*p.parents):
        if (q/'CinterForgeWebApp/static/Code/IFPlayer').is_dir(): return q
        child=q/'CinterForge'
        if (child/'CinterForgeWebApp/static/Code/IFPlayer').is_dir(): return child
    raise RuntimeError(f'Could not locate CinterForge repository root from {p}')

def snapshot(repo:Path, story:str)->dict:
    sid=story if story.startswith('STORY-') else ('STORY-Dracula' if story.casefold()=='dracula' else 'STORY-'+story)
    builds = cinterforgeBuildsRootPath(repo) / 'InteractiveFiction'
    from cf.ifserver.data.project_paths import story_root
    ifroot=repo/'CinterForgeWebApp/static/Code/IFPlayer'; project=story_root()/sid
    if not project.is_dir(): raise RuntimeError(f'Project not found: {project}')
    critical=[
      repo/'CinterForgeServer/cinter/ifserver/engine/ifplayer.py', ifroot/'Runtime/Engine/Play/CIFRuntime.js',
      ifroot/'Runtime/Engine/UI/CIFLobby.js', ifroot/'Runtime/Libs', project/'Source',
      project/'Data', project/'Story', project/'Game'
    ]
    runtime_files=sorted((project/'Source').rglob('*.z*')) if (project/'Source').is_dir() else []
    graph_candidates=[project/'Story/dungeon_map.json',project/'Data/map.json']
    graph_candidates += sorted(builds.rglob(f'*{sid}*/canonical_graph.json'))
    graph_candidates += sorted(builds.rglob(f'*{sid}*/automated_traversal.json'))
    codeoss=builds/'CodeOSS/Web'
    # Source and generated files live in sibling trees. Use their shared parent
    # so diagnostic paths remain portable and never require an absolute path.
    source_root = repo.parent.parent
    report={
      'schema':SCHEMA,'story':sid,
      'machine':{'platform':platform.platform(),'python':sys.version.split()[0]},
      'git':git(repo),
      'runtime_candidates':[file_row(p,source_root) for p in runtime_files],
      'graph_state':{p.relative_to(source_root).as_posix():json_summary(p) for p in graph_candidates if p.is_file()},
      'critical':{},
      'codeoss':{'present':codeoss.is_dir(),'file_count':len(inventory(codeoss,source_root))},
    }
    # Hash the files that determine runtime/editor behavior without dumping their contents.
    for p in critical:
        key=p.relative_to(source_root).as_posix()
        if p.is_file(): report['critical'][key]=file_row(p,source_root)
        elif p.is_dir():
            rows=inventory(p,source_root); digest=hashlib.sha256('\n'.join(f"{r['path']} {r['sha256']}" for r in rows).encode()).hexdigest()
            report['critical'][key]={'present':True,'file_count':len(rows),'tree_sha256':digest,'files':rows}
        else: report['critical'][key]={'present':False}
    # Specific generated/runtime files implicated by Kevin's symptoms.
    report['checks']={
      'project_dungeon_map':json_summary(project/'Story/dungeon_map.json'),
      'project_data_map':json_summary(project/'Data/map.json'),
      'game_present':(project/'Game/ifplayer.html').is_file(),
      'game_story_zblorb_present':(project/'Game/Story/story.zblorb').is_file(),
      'server_theme_default_source':'ifplayer_dark_theme = False',
    }
    return report

def comparable(r:dict)->dict:
    r=json.loads(json.dumps(r)); r.pop('machine',None)
    if 'git' in r: r['git'].pop('status_porcelain',None)
    return r

def main(argv=None)->int:
    ap=argparse.ArgumentParser(description='Capture or compare read-only IFPlayer machine state.')
    ap.add_argument('--story',default='dracula'); ap.add_argument('--output',type=Path)
    ap.add_argument('--compare',nargs=2,type=Path,metavar=('A','B'))
    ap.add_argument('--repo',type=Path)
    a=ap.parse_args(argv)
    if a.compare:
        left=json.loads(a.compare[0].read_text()); right=json.loads(a.compare[1].read_text())
        if comparable(left)==comparable(right): print('MATCH: diagnostic states are equivalent (machine metadata ignored)'); return 0
        # Produce a compact path-oriented diff.
        def flat(x,p=''):
            out={}
            if isinstance(x,dict):
                for k,v in x.items(): out.update(flat(v,f'{p}.{k}' if p else k))
            elif isinstance(x,list): out[p]=x
            else: out[p]=x
            return out
        l,r=flat(comparable(left)),flat(comparable(right)); keys=sorted(set(l)|set(r)); n=0
        for k in keys:
            if l.get(k)!=r.get(k): print(f'DIFF {k}\n  A={l.get(k)!r}\n  B={r.get(k)!r}'); n+=1
        print(f'DIFFERENCES: {n}'); return 1
    repo = find_repo(a.repo or Path.cwd())
    builds = cinterforgeBuildsRootPath(repo)
    out = (a.output or (builds / 'InteractiveFiction' / 'Diagnostics' / f'{a.story}-machine-diagnostic.json')).resolve()
    out.parent.mkdir(parents=True,exist_ok=True); data=snapshot(repo,a.story)
    out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(f'[ifplayer diagnostic] wrote {out}')
    print(f"[ifplayer diagnostic] story={data['story']} runtime_candidates={len(data['runtime_candidates'])} dungeon_connections={data['checks']['project_dungeon_map'].get('connections_count','?')}")
    return 0
if __name__=='__main__': raise SystemExit(main())
