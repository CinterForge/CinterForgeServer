#!/usr/bin/env python3
"""Stage a playable Pack's own Runtime for Lobby execution.

Forge owns source projects and Play(Test). A built Pack owns its complete playable
Runtime closure. Lobby stages/launches that Pack; it never assembles a player
from Forge's authoring/test tree.
"""
from __future__ import annotations
import argparse, json, os, shutil
from pathlib import Path

from cf.io.CinterFileIO import cinterforgeBuildsRootPath

SCHEMA='cinterforge.if.runtime-stage.v3'

def if_root(repo: Path) -> Path:
    for name in ('CINTERFORGE_INSTALL_STORAGE_ROOT','CINTERFORGE_STORAGE_ROOT'):
        value=str(os.environ.get(name,'') or '').strip()
        if value: return Path(value).expanduser().resolve()/'InteractiveFiction'
    return cinterforgeBuildsRootPath(repo) / 'InteractiveFiction'

def projects_root(repo: Path)->Path:
    from cf.ifserver.data.project_paths import configured_projects_root
    return configured_projects_root() or if_root(repo)/'Projects'
def story_pack(repo: Path, story_id: str)->Path:
    from cf.ifserver.data.project_paths import project_game_root
    return project_game_root(projects_root(repo)/story_id)
def runtime_root(repo: Path)->Path: return if_root(repo)/'Runtime'

def _overlay(src:Path,dst:Path)->None:
    if not src.is_dir(): raise RuntimeError(f'Required Pack Runtime is missing: {src}')
    shutil.copytree(src,dst,dirs_exist_ok=True)

def stage_many(repo_root:Path, story_ids:list[str])->dict:
    repo=Path(repo_root).resolve()
    if not story_ids: raise RuntimeError('At least one playable Pack is required')
    packs=[story_pack(repo,sid) for sid in story_ids]
    for pack in packs:
        manifest=pack/'manifest.json'
        if not manifest.is_file(): raise RuntimeError(f'Playable Pack is not installed: {pack}')
        payload=json.loads(manifest.read_text(encoding='utf-8'))
        if payload.get('kind')!='playable-pack': raise RuntimeError(f'Pack is not a playable Pack: {pack}')
        if not (pack/'Runtime').is_dir(): raise RuntimeError(f'Pack has no Runtime closure: {pack}')
    target=runtime_root(repo); temp=target.with_name(target.name+'.tmp')
    if temp.exists(): shutil.rmtree(temp)
    temp.mkdir(parents=True)
    for pack in packs: _overlay(pack/'Runtime',temp)
    base=if_root(repo)
    manifest={'schema':SCHEMA,'model':'playable-pack-runtime','pack_ids':story_ids,
              'packs':[str(pack.relative_to(base)) if pack.is_relative_to(base) else str(pack) for pack in packs]}
    (temp/'runtime.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    if target.exists(): shutil.rmtree(target)
    os.replace(temp,target)
    return {'runtime':str(target),'pack_ids':story_ids}

def stage(repo_root:Path, story_id:str)->dict: return stage_many(repo_root,[story_id])

def main(argv=None)->int:
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--story-id',required=True); a=ap.parse_args(argv)
    print(json.dumps(stage(a.repo_root,a.story_id),indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
