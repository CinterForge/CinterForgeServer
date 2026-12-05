from __future__ import annotations
import argparse, json, os, subprocess, sys
from pathlib import Path
from . import update_data
from cf.ifserver.maintenance.solution_validation import discover_solution_targets
from cf.io.CinterIO import cinterforgeBuildsRootPath
from cf.ifserver.data.project_paths import project_semantic_root, project_game_root, project_validation_root

def _built_story_id(repo:Path, alias:str)->str:
    builds_root = cinterforgeBuildsRootPath(repo)
    staging = builds_root / 'InteractiveFiction/Intermediates/ProductStaging/Interactive Fiction Starter Pack/interactive_fiction.json'
    if staging.is_file():
        data=json.loads(staging.read_text(encoding='utf-8'))
        for row in data.get('items',[]):
            if not isinstance(row,dict): continue
            sid=str(row.get('story_id') or '').strip()
            row_alias=str(row.get('alias') or '').strip().casefold()
            derived='-'.join(part for part in sid.casefold().replace('_','-').split('-') if part)
            if sid and alias in {sid.casefold(),row_alias,derived}: return sid
    from cf.ifserver.data.project_paths import story_root
    projects = story_root()
    matches=[p.name for p in projects.iterdir() if p.is_dir() and project_game_root(p).is_dir() and alias in {p.name.casefold(),p.name.casefold().removeprefix('story-')}] if projects.is_dir() else []
    if len(matches)==1: return matches[0]
    raise RuntimeError(f'Could not resolve built story id for alias={alias!r}')

def run(repo:Path, alias:str)->None:
    repo=repo.resolve(); alias=alias.strip().casefold()
    from cf.ifserver.data.project_paths import configured_build_project
    from cf.ifserver.data.world_data import story_alias
    selected = configured_build_project()
    if selected is not None:
        expected = story_alias(selected.name, selected.name[6:].replace('-', ' '))
        if alias != expected.casefold():
            raise ValueError(f'Story alias {alias!r} does not match selected project {selected}')
        print(f'[story-build] Selected project: {selected}', flush=True)
    workbook=repo/'CinterForgeServer/cf/build_cinterforge/input/Interactive Fiction.csv'
    print(f'[story-build] START alias={alias}',flush=True)
    os.environ['CINTERFORGE_IF_ZMACHINE_BACKEND']='javascript'
    # Editor/Player marks its selected Graphs/STORY tree immutable for runtime
    # activity.  This command is the explicit build-time producer and runs in a
    # child process that otherwise inherits that runtime guard.  Do not let the
    # runtime-only boundary reject the build's legitimate graph publication.
    os.environ.pop('CINTERFORGE_IF_IMMUTABLE_GRAPH_ROOT', None)
    update_data.build(repo,workbook,force=False,target_alias=alias,explicit_rebuild=True)
    # Deterministic solution validation/Play publication is a stronger contract
    # than an Editor Build. Source-backed Editor stories such as Devours are
    # deliberately buildable even when they do not have a published solution
    # replay. Keep the validated Pack path only for registered solution stories.
    selection = selected.name if selected is not None else alias
    targets = discover_solution_targets(repo, selection=selection)
    spec = targets[0] if targets else None
    if spec is None:
        print(f'[story-build] source build complete; skipping deterministic solution validation because alias={alias} is has no discovered Solution',flush=True)
    else:
        solution=repo/'CinterForgeServer/cf/build_cinterforge/interactiveFiction/update_interactive_fiction_solutions.py'
        subprocess.run([sys.executable,str(solution),'--repo-root',str(repo),'--target',spec.alias,'--force','--zmachine-backend','javascript'],cwd=repo,check=True)
        # Surface the exact transcript artifact produced by the validator.  The Code
        # Z-Machine terminal consumes these marker lines verbatim; this is not a
        # second/cosmetic replay.
        from cf.ifserver.data.project_paths import project_root_for_story_id
        story_replay_root = project_validation_root(project_root_for_story_id(spec.story_id)) / 'Artifacts'
        matches=sorted(
            story_replay_root.glob('replay-seed-*-latest.transcript.txt'),
            key=lambda p:p.stat().st_mtime,
            reverse=True,
        ) if story_replay_root.is_dir() else []
        transcript=next((p for p in matches if 'status=passed' in p.read_text(encoding='utf-8',errors='replace').splitlines()),None)
        if transcript is None:
            raise RuntimeError(f'Verified replay transcript missing for {alias} ({spec.story_id})')
        print(f'[story-build-replay] BEGIN {transcript}',flush=True)
        for line in transcript.read_text(encoding='utf-8',errors='replace').splitlines():
            print(f'[story-build-replay] {line}',flush=True)
        print('[story-build-replay] END',flush=True)
    stage=repo/'CinterForgeServer/cf/build_cinterforge/interactiveFiction/stage_if_story_products.py'
    subprocess.run([sys.executable,str(stage),'--repo-root',str(repo),'--story',selection],cwd=repo,check=True)
    packs=repo/'CinterForgeServer/cf/build_cinterforge/interactiveFiction/build_if_packs.py'
    subprocess.run([sys.executable,str(packs),'--repo-root',str(repo),'--story',selection],cwd=repo,check=True)
    # Build ends at the local staged Product. Push is the only operation allowed
    # to publish to Cloudflare/R2. Keeping publication out of this process makes
    # Edit -> Save -> Build -> Test/Play a completely local development loop.
    story_id=selected.name if selected is not None else (spec.story_id if spec is not None else _built_story_id(repo,alias))
    from cf.ifserver.data.project_paths import project_root_for_story_id
    project=project_root_for_story_id(story_id)
    if selected is not None and project.resolve() != selected:
        raise RuntimeError(f'Built project does not match selection: {project}')
    story=project_semantic_root(project)
    runtimes=[p for p in story.iterdir() if p.is_file() and p.suffix.casefold() in {'.z1','.z2','.z3','.z4','.z5','.z6','.z7','.z8','.zblorb','.ulx'}] if story.is_dir() else []
    if len(runtimes)!=1:
        raise RuntimeError(f'Project Story runtime is missing/ambiguous for {alias}: {story} found={len(runtimes)}')
    game=project_game_root(project)
    pack_entry=game/'index.html'
    if not pack_entry.is_file():
        raise RuntimeError(f'Project Play entry was not generated for {alias}: {pack_entry}')
    from cf.build_cinterforge.interactiveFiction.build_if_packs import _validate_pack
    _validate_pack(game,story_id)
    if (story / 'candidate.json').is_file():
        site=project/'Site'
        if not (site/'index.html').is_file() or not (site/'site-manifest.json').is_file():
            raise RuntimeError(f'Project Site missing for {alias}: {site}')
        print(f'[story-build] SITE {site}', flush=True)
    print(f'[story-build] PROJECT {project}',flush=True)
    print(f'[story-build] PACK {pack_entry}',flush=True)
    print(f'[story-build] BUILD SUCCESS alias={alias}',flush=True)

def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--story',required=True); a=ap.parse_args(argv)
    try: run(a.repo_root,a.story); return 0
    except Exception as exc:
        print(f'[story-build] BUILD FAILED: {type(exc).__name__}: {exc}',file=sys.stderr,flush=True); return 1
if __name__=='__main__': raise SystemExit(main())
