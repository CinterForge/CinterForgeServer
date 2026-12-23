#!/usr/bin/env python3
"""Publish one built IF Player closure. Shared Asset URLs are external runtime references."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

from cf.io.CinterIO import cinterforgeBuildsRootPath

DEFAULT_PROVIDER='cloudflare_r2_usdz'
DEFAULT_PREFIX='interactive-fiction/games'


def _config_path(explicit:Path|None)->Path:
    candidates=[]
    if explicit: candidates.append(explicit.expanduser())
    env=os.environ.get('CINTERFORGE_CONFIG','').strip()
    if env: candidates.append(Path(env).expanduser())
    candidates += [Path.home()/'cfdev'/'config.json', Path.home()/'dev'/'config.json']
    for p in candidates:
        if p.is_file(): return p.resolve()
    raise RuntimeError('Cloudflare config not found (set CINTERFORGE_CONFIG or use ~/cfdev/config.json)')


def _provider_config(config:Path, provider:str)->dict:
    data=json.loads(config.read_text(encoding='utf-8'))
    providers=data.get('providers') if isinstance(data,dict) else None
    cfg=providers.get(provider) if isinstance(providers,dict) else None
    if not isinstance(cfg,dict) and isinstance(data,dict): cfg=data.get(provider)
    if not isinstance(cfg,dict): raise RuntimeError(f'Cloudflare provider {provider!r} not found in {config}')
    merged=dict(cfg)
    for key in ('env','environment'):
        nested=cfg.get(key)
        if isinstance(nested,dict): merged.update(nested)
    return merged


def _public_base(cfg:dict)->str:
    explicit=os.environ.get('CINTERFORGE_IF_GAMES_PUBLIC_BASE_URL','').strip().rstrip('/')
    if explicit: return explicit
    asset_base=os.environ.get('CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL','').strip().rstrip('/')
    if asset_base: return asset_base[:-7] if asset_base.endswith('/assets') else asset_base
    for key in ('public_base_url','publicBaseUrl','CINTERFORGE_CLOUDFLARE_R2_USDZ_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_DEV_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_JSON_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_PUBLIC_BASE_URL'):
        value=str(cfg.get(key) or '').strip().rstrip('/')
        if value: return value
    raise RuntimeError('Cloudflare provider has no public base URL')



def stage_public_project(project: Path, approval: Path, destination: Path) -> dict:
    """Stage an explicitly reviewed, read-only project snapshot for the browser.

    The Game publish path stays unchanged. A Game already being public does
    not grant permission to expose its authored Source or generated Site.
    """
    project = Path(project)
    approval = json.loads(Path(approval).read_text(encoding='utf-8'))
    if (approval.get('schema') != 'cinterforge.project.approved.v1'
            or approval.get('story_id') != project.name
            or approval.get('redistribution_approved') is not True
            or not isinstance(approval.get('files'),list) or not approval['files']):
        raise ValueError('Explicit reviewed project file list required')
    if not re.fullmatch(r'STORY-[A-Za-z0-9_-]+',project.name) or any(p.is_symlink() for p in (project,*project.parents)):
        raise ValueError('Unsafe project root')
    if destination.exists(): raise FileExistsError(destination)
    members=[]; seen=set()
    for name in approval['files']:
        if not isinstance(name,str) or '\\' in name or '\x00' in name: raise ValueError('Invalid approved path')
        parts=name.split('/')
        if (len(parts)<2 or parts[0] not in ('Source','Game','Site') or name in seen
                or any(not part or part.startswith('.') or part in ('Intermediates','__pycache__','__MACOSX') for part in parts)):
            raise ValueError('Invalid approved project path: '+name)
        source=project.joinpath(*parts)
        if not source.is_file() or any(p.is_symlink() for p in (source,*source.parents)) or not source.resolve().is_relative_to(project.resolve()) or source.stat().st_size>64*1024*1024:
            raise ValueError('Unsafe or unavailable approved project file: '+name)
        seen.add(name); members.append((name,source))
    destination.mkdir(parents=True)
    try:
        files=[]
        for name,source in sorted(members):
            raw=source.read_bytes()
            if len(raw)>64*1024*1024: raise ValueError('Approved project file exceeds 64 MiB')
            target=destination/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
            files.append({'path':name,'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
        # Compute the existing semantic tree from ONLY the reviewed snapshot.
        # A partial approval still has the real ordinary Explorer and previews.
        from cf.ifserver.data.story_workspace import workspace_index
        try: current=workspace_index(destination)
        except (OSError,ValueError,KeyError): current=None
        if current:
            for rows in current.get('groups',{}).values():
                for row in rows: row['can_attach_reward']=False
        workspace={'current':current,'sources':['/'+name for name in sorted(seen) if name.startswith('Source/') and name.lower().endswith('.ni')]}
        manifest={'schema':'cinterforge.project.public.v1','story_id':project.name,'files':files,'workspace':workspace}
        (destination/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
        return manifest
    except BaseException:
        shutil.rmtree(destination)
        raise


def publish(repo:Path, story_id:str, *, config:Path|None=None, provider:str|None=None, prefix:str|None=None, public_project_files:Path|None=None)->str:
    repo=repo.resolve(); story_id=story_id.strip()
    if not story_id or '/' in story_id or '\\' in story_id or '..' in story_id: raise RuntimeError(f'Invalid story id: {story_id!r}')
    from cf.ifserver.data.project_paths import project_game_root, story_root
    game=project_game_root(story_root()/story_id)
    if not game.is_dir(): raise RuntimeError(f'Built IF game missing: {game}')
    if (game/'Assets').exists(): raise RuntimeError(f'{story_id}: shared Assets leaked into built game')
    if not (game/'index.html').is_file(): raise RuntimeError(f'{story_id}: Play/index.html missing from built game')
    config=_config_path(config); provider=(provider or os.environ.get('CINTERFORGE_IF_GAME_PUBLISH_PROVIDER') or os.environ.get('CINTERFORGE_ASSETS_CLOUDFLARE_PROVIDER') or DEFAULT_PROVIDER).strip()
    base_prefix=(prefix or os.environ.get('CINTERFORGE_IF_GAME_PUBLISH_PREFIX') or DEFAULT_PREFIX).strip('/')
    remote_prefix=f'{base_prefix}/{story_id}'
    cfg=_provider_config(config,provider); public=_public_base(cfg)
    sync=repo/'CinterForgeServer/cf/build_cinterforge/publishing/cloudflare_r2_sync.py'
    if not sync.is_file(): raise RuntimeError(f'Cloudflare sync tool missing: {sync}')
    # Shared Assets are external runtime references. Build/publish deliberately
    # does not require, upload, or validate a local Assets tree; the generated
    # Cloudflare URLs are trusted here and resolved by the Player at runtime.
    command=[sys.executable,str(sync),'upload-sync','--config',str(config),'--provider',provider,'--prefix',remote_prefix,'--local',str(game),'--extension','','--allow-upload']
    print(f'[if-game-publish] START story={story_id} local={game} remote={remote_prefix}',flush=True)
    subprocess.run(command,cwd=repo,check=True)
    if public_project_files is not None:
        builds=Path(cinterforgeBuildsRootPath())
        scratch=builds/'Intermediates/InteractiveFiction/PublicProject'
        scratch.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='publish-',dir=scratch) as directory:
            snapshot=Path(directory)/story_id
            stage_public_project(story_root()/story_id,public_project_files,snapshot)
            project_prefix=f'interactive-fiction/projects/{story_id}'
            subprocess.run([sys.executable,str(sync),'upload-sync','--config',str(config),'--provider',provider,'--prefix',project_prefix,'--local',str(snapshot),'--extension','','--allow-upload'],cwd=repo,check=True)
            print(f'[if-game-publish] Public project manifest {public}/{project_prefix}/manifest.json',flush=True)
    print(f'[if-game-publish] COMPLETE story={story_id}',flush=True)
    return f"{public}/{remote_prefix}/index.html"


def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--story-id',required=True); ap.add_argument('--config',type=Path); ap.add_argument('--provider'); ap.add_argument('--prefix'); ap.add_argument('--public-project-files',type=Path,help='Explicit reviewed project file list; do not expose source by default'); a=ap.parse_args(argv)
    url=publish(a.repo_root,a.story_id,config=a.config,provider=a.provider,prefix=a.prefix,public_project_files=a.public_project_files)
    print(f'[if-game-publish] URL {url}',flush=True); return 0
if __name__=='__main__': raise SystemExit(main())
