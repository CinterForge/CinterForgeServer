#!/usr/bin/env python3
"""Consolidate finished externally-produced browser runtimes into static/Code/Libs.

Libs is the durable source of truth. Builds producer trees are inputs only.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Import the canonical external Builds resolver from the CinterForge server.
_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cinter.io.CinterFileIO import cinterforgeBuildsRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, json, shutil
from pathlib import Path

SCHEMA='cinterforge.external-frontend-libs.v1'

# These components predate static/Code/Libs authority and historically lived in
# the checked-in Fixed9 Runtime/Libs closure.  During the authority migration,
# seed static/Code/Libs from that existing source exactly once when the
# authoritative component is absent.  After seeding, all normal generation is
# one-way from static/Code/Libs -> Runtime/Libs.
LEGACY_RUNTIME_COMPONENTS={
    'Havok': ('HavokPhysics_umd.js','HavokPhysics.wasm'),
    'PEP': ('pep.js',),
    'Vue': ('vue.global.prod.min.js',),
    'LilGUI': ('lil-gui.umd.min.js',),
    'MSDF-Text': ('MSDF-Text',),
    'ZMachine': ('ZMachine',),
    # Graphviz/Bocfel are already shipped in the checked-in IFPlayer runtime.
    # A consumer/preflight checkout must not require their maintainer producer
    # trees under Builds merely to consolidate the durable Libs authority.
    'Graphviz': ('Graphviz',),
    'Bocfel': ('Bocfel',),
    'Colyseus': ('Colyseus',),
}

def migrate_legacy_ifplayer_authority(repo:Path)->list[str]:
    repo=Path(repo).resolve()
    libs=repo/'CinterForgeWebApp/static/Code/Libs'
    legacy=repo/'CinterForgeServer/cinter/ifplayer/Runtime/Libs'
    migrated=[]
    for component,items in LEGACY_RUNTIME_COMPONENTS.items():
        dest=libs/component
        if dest.exists():
            continue
        sources=[legacy/item for item in items]
        # A producer-only fixture (and a fresh maintainer checkout before the
        # runtime subset is staged) legitimately has no legacy runtime copy.
        # Migration is opportunistic; the caller's required producer/Libs checks
        # below remain responsible for failing when a component is truly absent.
        if not all(src.exists() for src in sources):
            continue
        stage=dest.with_name(dest.name+'.authority-migration')
        shutil.rmtree(stage,ignore_errors=True); stage.mkdir(parents=True,exist_ok=True)
        for src in sources:
            target=stage/(src.name if src.is_file() else '')
            if src.is_dir():
                shutil.rmtree(stage,ignore_errors=True)
                shutil.copytree(src,stage)
            else:
                shutil.copy2(src,target)
        dest.parent.mkdir(parents=True,exist_ok=True); stage.replace(dest)
        migrated.append(component)
        print(f'[vendor] migrated legacy IF runtime authority: {component} -> {dest}',flush=True)
    return migrated

def _copy(src:Path,dst:Path)->None:
    if not src.is_file(): raise RuntimeError(f'external frontend runtime file missing: {src}')
    dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)

def sync(repo:Path, *, require_all:bool=True)->dict:
    repo=Path(repo).resolve(); libs=repo/'CinterForgeWebApp/static/Code/Libs'; builds=cinterforgeBuildsRootPath(repo)/'InteractiveFiction'
    legacy=repo/'CinterForgeServer/cinter/ifplayer/Runtime/Libs'
    migrate_legacy_ifplayer_authority(repo)
    specs={
      'Graphviz': [
        (builds/'GraphViz/Web/dist/viz.js', libs/'Graphviz/dist/viz.js', legacy/'Graphviz/dist/viz.js'),
        (builds/'GraphViz/Web/package.json', libs/'Graphviz/package.json', legacy/'Graphviz/package.json'),
      ],
      'Bocfel': [
        (builds/'Bocfel/Web/asyncglk.js', libs/'Bocfel/asyncglk.js', legacy/'Bocfel/asyncglk.js'),
        (builds/'Bocfel/Web/bocfel.js', libs/'Bocfel/bocfel.js', legacy/'Bocfel/bocfel.js'),
        (builds/'Bocfel/Web/bocfel.wasm', libs/'Bocfel/bocfel.wasm', legacy/'Bocfel/bocfel.wasm'),
      ],
      'Colyseus': [(builds/'Collaboration/browser/colyseus.js', libs/'Colyseus/colyseus.js', legacy/'Colyseus/colyseus.js')],
    }
    result={'schema':SCHEMA,'components':{}}
    missing=[]
    for name,triples in specs.items():
        # Prefer a complete freshly-produced component.  A consumer/preflight
        # checkout is also valid when it contains the durable Libs copy or the
        # checked-in IFPlayer runtime copy.  Never require Builds producer trees
        # merely to run preflight/setup/update-data on another developer machine.
        producer_complete=all(src.is_file() for src,_,_ in triples)
        durable_complete=all(dst.is_file() for _,dst,_ in triples)
        runtime_complete=all(fallback.is_file() for _,_,fallback in triples)

        if producer_complete:
            root=libs/name; shutil.rmtree(root,ignore_errors=True)
            for src,dst,_ in triples: _copy(src,dst)
        elif durable_complete:
            pass
        elif runtime_complete:
            root=libs/name; shutil.rmtree(root,ignore_errors=True)
            for _,dst,fallback in triples: _copy(fallback,dst)
            print(f'[vendor] seeded checked-in IF runtime: {name} -> {root}',flush=True)
        else:
            component_missing=[]
            for src,dst,fallback in triples:
                if not (src.is_file() or dst.is_file() or fallback.is_file()):
                    component_missing.append(f'{src} (or {dst} / {fallback})')
            if require_all: missing.extend(component_missing or [name])
            continue

        result['components'][name]=[dst.relative_to(libs).as_posix() for _,dst,_ in triples]
    if missing: raise RuntimeError('finished external frontend runtimes missing from producer, durable Libs, and checked-in IFPlayer runtime: '+', '.join(missing))
    libs.mkdir(parents=True,exist_ok=True)
    (libs/'external_frontend_manifest.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    return result

def sync_ifplayer_runtime(repo:Path)->dict:
    """Materialize the shipped IFPlayer library closure from authoritative Libs.

    static/Code/Libs is the complete durable library source. Runtime/Libs is a
    generated, player-only subset: no authoring/server tools and no producer
    discovery occurs during product staging or launch.
    """
    repo=Path(repo).resolve()
    libs=repo/'CinterForgeWebApp/static/Code/Libs'
    dest=repo/'CinterForgeWebApp/static/Code/IFPlayer/Runtime/Libs'
    babylon_version='9.26.1'
    directory_specs={
      'Graphviz': (libs/'Graphviz', dest/'Graphviz'),
      'Bocfel': (libs/'Bocfel', dest/'Bocfel'),
      'Colyseus': (libs/'Colyseus', dest/'Colyseus'),
      'ZMachine': (libs/'ZMachine', dest/'ZMachine'),
      'MSDF-Text': (libs/'MSDF-Text', dest/'MSDF-Text'),
      'Babylon': (libs/'Babylon'/babylon_version, dest/'vendor/babylon'/babylon_version),
    }
    file_specs={
      'HavokPhysics_umd.js': libs/'Havok/HavokPhysics_umd.js',
      'HavokPhysics.wasm': libs/'Havok/HavokPhysics.wasm',
      'pep.js': libs/'PEP/pep.js',
      'vue.global.prod.min.js': libs/'Vue/vue.global.prod.min.js',
      'lil-gui.umd.min.js': libs/'LilGUI/lil-gui.umd.min.js',
    }
    missing=[]
    for name,(src,_) in directory_specs.items():
        if not src.is_dir(): missing.append(f'{name}: {src}')
    for name,src in file_specs.items():
        if not src.is_file(): missing.append(f'{name}: {src}')
    if missing:
        raise RuntimeError('authoritative IF runtime inputs missing from static/Code/Libs: '+', '.join(missing))

    stage=dest.with_name('Libs.update-data-staging')
    shutil.rmtree(stage,ignore_errors=True); stage.mkdir(parents=True)
    for _,(src,target) in directory_specs.items():
        rel=target.relative_to(dest); shutil.copytree(src,stage/rel,dirs_exist_ok=True)
    for name,src in file_specs.items():
        _copy(src,stage/name)

    # Direct file:// Player cannot fetch Havok's sibling .wasm in Safari.  The
    # Player physics module imports this generated byte module, so Runtime/Libs
    # must produce it every time the runtime subset is rebuilt.  Generating it
    # here is essential: replacing Runtime/Libs and relying on a checked-in copy
    # makes --update-data silently delete a required standalone-Player input.
    import base64
    havok_bytes=(stage/'HavokPhysics.wasm').read_bytes()
    havok_b64=base64.b64encode(havok_bytes).decode('ascii')
    (stage/'HavokPhysics_wasm.js').write_text(
        '// Generated by external_frontend_libs.py from HavokPhysics.wasm.\n'
        'export const HAVOK_WASM_BASE64 = '+json.dumps(havok_b64)+';\n',
        encoding='utf-8',
    )
    shutil.rmtree(dest,ignore_errors=True); stage.replace(dest)
    files=sorted(p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file())
    if not files: raise RuntimeError(f'generated IFPlayer Runtime/Libs is empty: {dest}')

    # Report the complete shipped closure, including root-level runtime files.
    # Previously this field listed only copied directories, which made a healthy
    # Havok/PEP/Vue/LilGUI staging run look as though those components had been
    # omitted.  Also validate the generated standalone Havok module at the same
    # destructive staging boundary that creates it.
    required_runtime_files=tuple(file_specs) + ('HavokPhysics_wasm.js',)
    missing_runtime=[name for name in required_runtime_files if not (dest/name).is_file()]
    if missing_runtime:
        raise RuntimeError('generated IFPlayer Runtime/Libs missing required root files: '+', '.join(missing_runtime))
    # The old server-owned copy is obsolete. Remove it only after the new
    # web-app runtime has been generated and validated successfully.
    legacy_runtime = repo / 'CinterForgeServer/cinter/ifplayer/Runtime/Libs'
    if legacy_runtime.is_dir():
        shutil.rmtree(legacy_runtime)
        print(f'[vendor] removed obsolete IFPlayer runtime libraries: {legacy_runtime}', flush=True)
    return {
      'runtime_root':str(dest),
      'files':len(files),
      'components':sorted((*directory_specs.keys(),'Havok','PEP','Vue','LilGUI')),
      'root_files':sorted(required_runtime_files),
    }


def main(argv=None)->int:
    ap=argparse.ArgumentParser()
    ap.add_argument('--repo-root',type=Path,required=True)
    ap.add_argument('--runtime-subset',action='store_true')
    ap.add_argument('--runtime-only',action='store_true')
    a=ap.parse_args(argv)
    if a.runtime_only:
        result={'schema':SCHEMA,'ifplayer_runtime':sync_ifplayer_runtime(a.repo_root)}
    else:
        result=sync(a.repo_root,require_all=True)
        if a.runtime_subset:
            result['ifplayer_runtime']=sync_ifplayer_runtime(a.repo_root)
    print(json.dumps(result,indent=2,sort_keys=True))
    return 0


if __name__=='__main__': raise SystemExit(main())
