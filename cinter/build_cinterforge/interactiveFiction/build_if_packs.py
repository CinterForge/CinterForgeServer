#!/usr/bin/env python3
"""Publish IF Packs by selecting the already-working Play closure."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse,json,shutil,sys,tarfile,re,os,time
from pathlib import Path
SERVER_ROOT=Path(__file__).resolve().parent.parents[2]
if str(SERVER_ROOT) not in sys.path: sys.path.insert(0,str(SERVER_ROOT))
from cinter.build_cinterforge.interactiveFiction.if_build_layout import if_root,pack_build_root,starter_pack_root,product_staging_root,story_play_root,projects_root
SCHEMA='cinterforge.if.packs.v4'
PLAY_DIRS=('Runtime','Story','Style','Media')


def _rmtree_strict(path:Path,*,attempts:int=20,delay:float=0.1)->None:
    """Remove a detached generated tree, retrying only macOS ENOTEMPTY races."""
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if getattr(exc,'errno',None)!=66 or attempt+1>=attempts:
                raise
            time.sleep(delay)
    raise RuntimeError(f'Could not remove generated directory: {path}')


def _unique_sibling(path:Path,label:str)->Path:
    """Return a short, visible generated-work sibling.

    These directories are disposable publication/install scratch state. Keep the
    name readable and visible; a stale same-PID work tree is safe to remove.
    """
    candidate=path.parent/f'_cf_{label[:1]}_{os.getpid():x}'
    if candidate.exists():
        _rmtree_strict(candidate)
    return candidate


def _replace_directory(staged:Path,destination:Path)->None:
    """Atomically publish a staged directory without deleting the live tree in place.

    macOS can return ENOTEMPTY when shutil.rmtree() races a process still touching a
    generated tree.  Move the old tree out of the canonical path first, publish the
    replacement, then remove the detached old tree.  A cleanup failure remains loud.
    """
    destination.parent.mkdir(parents=True,exist_ok=True)
    retired=_unique_sibling(destination,'retired')
    if destination.exists():
        destination.rename(retired)
    try:
        staged.rename(destination)
    except Exception:
        if retired.exists() and not destination.exists():
            retired.rename(destination)
        raise
    if retired.exists():
        _rmtree_strict(retired)

def _registry(repo:Path):
    p=repo/'CinterForgeServer/cinter/ifserver/data/story_registry.json'; data=json.loads(p.read_text())
    return [r for r in data.get('stories',[]) if isinstance(r,dict) and r.get('story_id')]

def _effective_registry(repo:Path, staging:Path):
    # The generated catalog is authoritative for workbook/acquired stories.
    # The checked-in registry contributes metadata for first-class local stories,
    # but a downloadable story must not be duplicated there merely to be buildable.
    by_id={str(r['story_id']):dict(r) for r in _registry(repo)}
    generated=staging/'interactive_fiction.json'
    if generated.is_file():
        catalog=json.loads(generated.read_text(encoding='utf-8'))
        if catalog.get('schema') not in (None,'cinterforge.interactive_fiction.catalog.v2'):
            raise RuntimeError(f'Unsupported generated IF catalog schema: {catalog.get("schema")!r} in {generated}')
        items=catalog.get('items')
        if not isinstance(items,list):
            raise RuntimeError(f'Generated IF catalog is missing items[]: {generated}')
        for item in items:
            if not isinstance(item,dict):
                raise RuntimeError(f'Generated IF catalog contains a non-object story entry: {generated}')
            sid=str(item.get('story_id') or '').strip()
            if not sid:
                raise RuntimeError(f'Generated IF catalog story is missing story_id: {item!r}')
            merged=dict(by_id.get(sid,{})); merged.update(item)
            # Generated workbook stories are keyed canonically by story_id.
            # interactive_fiction.json does not promise an alias field, so derive
            # the normal Editor/runtime alias from that canonical ID only when the
            # checked-in registry has not supplied a first-class alias.
            if not str(merged.get('alias') or '').strip():
                merged['alias']=re.sub(r'[^a-z0-9]+','-',sid.casefold()).strip('-')
            by_id[sid]=merged
    return list(by_id.values())

def _validate_product(p:Path,sid:str):
    # ProductStaging is the disposable editor/player shell. The successful Story
    # is Project-owned and is deliberately not required here. Pack assembly joins
    # this shell with Projects/<story>/Story below.
    required=('ifplayer.html','ifeditor.html','Runtime','Style','Media','Authoring')
    missing=[x for x in required if not (p/x).exists()]
    if missing: raise RuntimeError(f'{sid}: staged IFPlayer product incomplete: {missing}')
    # Shared Assets are never part of a staged story product. Projects retain
    # portable <builds>/... references and standalone builds resolve them to the
    # authoritative Cloudflare Assets location. Catch any producer regression
    # here before the Pack is assembled.
    if (p/'Assets').exists():
        raise RuntimeError(f'{sid}: shared Assets leaked into staged IFPlayer product')

def _validate_pack(p:Path,sid:str):
    required=('index.html',*PLAY_DIRS); missing=[x for x in required if not (p/x).exists()]
    if missing: raise RuntimeError(f'{sid}: Pack Play closure incomplete: {missing}')
    forbidden=('ifeditor.html','Authoring','Server')
    leaked=[x for x in forbidden if (p/x).exists()]
    if leaked: raise RuntimeError(f'{sid}: authoring/server content leaked into Pack: {leaked}')
    if list(p.rglob('*.py')): raise RuntimeError(f'{sid}: Python leaked into Pack')
    required_story_files=('world_gltf.gltf','world_svg.svg','canonical_graph.json','program.json','ifplayer_panels.json')
    missing_story=[name for name in required_story_files if not (p/'Story'/name).is_file()]
    if missing_story: raise RuntimeError(f'{sid}: Pack required Player artifacts missing: {missing_story}')
    # Shared Assets are deliberately absent from story Packs. The platform owns
    # the Cloudflare-backed Assets library and resolves every Assets/... request
    # through that verified shared cache. A Pack containing Assets is a build error.
    if (p/'Assets').exists():
        raise RuntimeError(f'{sid}: shared Assets leaked into story Pack')
    file_bundle=p/'Runtime/Engine/ifplayer_file_resources.js'
    if not file_bundle.is_file():
        raise RuntimeError(f'{sid}: Pack direct-file resource bundle missing: {file_bundle}')
    bundle_text=file_bundle.read_text(encoding='utf-8',errors='replace')
    if '"Assets/' in bundle_text:
        raise RuntimeError(f'{sid}: shared Assets leaked into direct-file resource bundle')
    graph=json.loads((p/'Story/canonical_graph.json').read_text(encoding='utf-8'))
    structural_edges=[edge for edge in (graph.get('edges') or []) if isinstance(edge,dict) and edge.get('type') in {'structural_exit','structural_procedural_bridge'}]
    if structural_edges and 'class=\"edge\"' not in (p/'Story/world_svg.svg').read_text(encoding='utf-8'):
        raise RuntimeError(f'{sid}: Pack graph has {len(structural_edges)} structural connections but world_svg.svg has no rendered Graphviz edges')
    html=(p/'index.html').read_text(encoding='utf-8')
    if re.search(r'(?:src|href)=["\']/[^"\']+',html): raise RuntimeError(f'{sid}: Player HTML contains root-absolute resource URLs')

def build(repo_root:Path,target_story:str|None=None)->dict:
    repo=Path(repo_root).resolve(); staging=product_staging_root(repo); products=staging/'Products'; scratch=pack_build_root(repo)
    target=str(target_story or '').strip().casefold()
    temp=_unique_sibling(scratch,'story-build' if target else 'build')
    if not products.is_dir(): raise RuntimeError(f'Staged IF products missing: {products}')
    temp.mkdir(parents=True); stories=[]
    rows=_effective_registry(repo,staging)
    rows_by_id = {str(row.get('story_id') or ''): row for row in rows}

    if target:
        # A Project -> Build is transactional and scoped to the selected story.
        # Other launcher entries may intentionally have no ordinary story build
        # row (for example a metaproject), and must never block this Project's
        # successful Story/Play publication.
        rows=[
            row for row in rows
            if target in {
                str(row.get('story_id') or '').casefold(),
                str(row.get('alias') or '').casefold(),
            }
        ]
        if len(rows)!=1:
            raise RuntimeError(
                f'Expected exactly one IF story for scoped Pack build {target_story!r}, '
                f'found {len(rows)}'
            )
    else:
        # Whole-product/update-data packaging is intentionally stricter: every
        # launcher Project must have a build catalog row before publishing the
        # complete collection.
        from cinter.ifserver.data.project_catalog import generate_projects_manifest, sync_authored_thumbnails
        sync_authored_thumbnails()

        # The Editor launcher contains both runnable Story projects and authored
        # Series/metaprojects.  Series belong in the launcher, but they deliberately
        # have no standalone runtime/Play closure and therefore must not be required
        # to have a generated story-catalog row here.  Project metadata, rather than
        # the presence or absence of a runtime, makes that distinction.
        project_catalog = generate_projects_manifest(
            mode='editor',
            publish=False,
            include_files=False,
        )
        runnable_launcher_ids = {
            str(project.get('id') or '')
            for project in project_catalog.get('projects', [])
            if isinstance(project, dict)
            and str(project.get('id') or '')
            and project.get('project_type') != 'Series'
        }
        missing_catalog_rows = sorted(runnable_launcher_ids - set(rows_by_id), key=str.casefold)
        if missing_catalog_rows:
            raise RuntimeError(f'Runnable launcher projects are missing build catalog rows: {missing_catalog_rows}')
        rows = [rows_by_id[story_id] for story_id in sorted(runnable_launcher_ids, key=str.casefold)]
    # The Starter Pack is the generic editor-capable IFPlayer application template.
    # Story Packs below are Player-only closures.  Keep these products distinct.
    ifp=repo/'CinterForgeWebApp/static/Code/IFPlayer'
    if not target:
        starter=temp/'Interactive Fiction Starter Pack'; starter.mkdir()
        for name in ('Runtime','Style','Media','Authoring'):
            destination_name='Media' if name=='media' else name
            shutil.copytree(ifp/name, starter/destination_name, ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store'))
        for name in ('ifplayer.html','ifeditor.html'):
            shutil.copy2(ifp/name, starter/name)

    for row in rows:
        sid=str(row['story_id'])
        product=products/sid
        _validate_product(product,sid)

        # Story is the durable output of the successful compile + Solution replay.
        # Never require or consume a duplicate Story snapshot from ProductStaging:
        # doing so makes disposable packaging scratch an accidental authority.
        project_story=projects_root(repo)/sid/'Story'
        if not project_story.is_dir():
            raise RuntimeError(f'{sid}: successful Project Story is missing: {project_story}')

        pack=temp/sid
        pack.mkdir()
        shutil.copy2(product/'ifplayer.html',pack/'index.html')
        for name in PLAY_DIRS:
            source=project_story if name=='Story' else product/name
            shutil.copytree(source,pack/name)
        # Pack bootstrap is explicitly serverless even though ProductStaging is editor-capable.
        bootstrap=pack/'Runtime/Engine/ifplayer_bootstrap.js'; text=bootstrap.read_text(encoding='utf-8')
        text='\n'.join(line for line in text.splitlines() if 'CINTERFORGE_IF_AUTHORING_BASE' not in line)+'\n'; bootstrap.write_text(text,encoding='utf-8')
        (pack/'manifest.json').write_text(json.dumps({'schema':SCHEMA,'kind':'playable-pack','story_id':sid,'entry':'index.html'},indent=2,sort_keys=True)+'\n',encoding='utf-8')
        _validate_pack(pack,sid); stories.append(sid)
    # A story Pack is project-owned durable build output. Intermediates is used
    # only while assembling it; successful publication commits Pack/ beneath the
    # corresponding Projects/STORY-* directory. Play/index.html is the runnable
    # Player entry point.
    for sid in stories:
        staged = temp / sid
        destination = story_play_root(repo, sid)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _replace_directory(staged, destination)
    if not target:
        staged_starter = temp / 'Interactive Fiction Starter Pack'
        if staged_starter.is_dir():
            _replace_directory(staged_starter, starter_pack_root(repo))
    _rmtree_strict(temp)

    return {
        'projects_root': str(projects_root(repo)),
        'stories': len(stories),
        'target_story': stories[0] if target else None,
        'model': 'project-owned-play-closure',
    }

def archive_packs(repo_root:Path,archive_root:Path):
    projects=projects_root(repo_root); out=Path(archive_root).resolve(); out.mkdir(parents=True,exist_ok=True); result=[]
    for project in sorted((p for p in projects.glob('STORY-*') if p.is_dir()),key=lambda p:p.name.casefold()):
        pack=project/'Play'
        if not pack.is_dir(): continue
        safe=re.sub(r'[^A-Za-z0-9._-]+','-',project.name).strip('-'); archive=out/f'{safe}.tar.gz'
        with tarfile.open(archive,'w:gz') as tf: tf.add(pack,arcname=project.name)
        result.append(archive)
    return result

def main(argv=None):
    ap=argparse.ArgumentParser();ap.add_argument('--repo-root',type=Path,required=True);ap.add_argument('--archive-root',type=Path);ap.add_argument('--story');a=ap.parse_args(argv);r=build(a.repo_root,a.story)
    if a.archive_root:r['archives']=[str(x) for x in archive_packs(a.repo_root,a.archive_root)]
    print(json.dumps(r,indent=2));return 0
if __name__=='__main__':raise SystemExit(main())
