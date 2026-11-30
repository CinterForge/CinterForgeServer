#!/usr/bin/env python3
"""Authoritative IF browser-library closure and runtime staging.

Every externally sourced frontend dependency lives in the normal repository
``static/Code/Libs`` tree.  This manifest is the single IF runtime closure;
Runtime and preflight are generated from the same rows.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import hashlib, shutil
from pathlib import Path

SCHEMA='cinterforge.if-client-libs.v4'
# source path below static/Code/Libs -> runtime path below Runtime/Libs.
# Runtime paths preserve the historical /rpg/lib URLs where required.
RUNTIME_FILES={
    'Havok/HavokPhysics_umd.js':'HavokPhysics_umd.js',
    'Havok/HavokPhysics.wasm':'HavokPhysics.wasm',
    'PEP/pep.js':'pep.js',
    'Vue/vue.global.prod.min.js':'vue.global.prod.min.js',
    'LilGUI/lil-gui.umd.min.js':'lil-gui.umd.min.js',
    'MSDF-Text/babylon-msdf-text.es.js':'MSDF-Text/babylon-msdf-text.es.js',
    'MSDF-Text/MSDF-text-single.js':'MSDF-Text/MSDF-text-single.js',
    'MSDF-Text/fontAssets/abel-regular.json':'MSDF-Text/fontAssets/abel-regular.json',
    'MSDF-Text/fontAssets/roboto-regular.png':'MSDF-Text/fontAssets/roboto-regular.png',
    'MSDF-Text/fontAssets/roboto-regular.json':'MSDF-Text/fontAssets/roboto-regular.json',
    'MSDF-Text/fontAssets/abel-regular.png':'MSDF-Text/fontAssets/abel-regular.png',
    'Graphviz/dist/viz.js':'Graphviz/dist/viz.js',
    'Graphviz/package.json':'Graphviz/package.json',
    'Bocfel/asyncglk.js':'Bocfel/asyncglk.js',
    'Bocfel/bocfel.js':'Bocfel/bocfel.js',
    'Bocfel/bocfel.wasm':'Bocfel/bocfel.wasm',
    'Colyseus/colyseus.js':'Colyseus/colyseus.js',
    'ZMachine/package.json':'ZMachine/package.json',
}

from cf.ifserver.engine.build_layout import if_browser_code_root

def libs_root(repo:Path)->Path:
    return if_browser_code_root(repo)/'Libs'

def _sha(p:Path)->str:
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def inventory(repo:Path)->list[dict]:
    root=libs_root(repo); rows=[]; missing=[]
    runtime_files=dict(RUNTIME_FILES)
    babylon=root/'Babylon'/'9.26.1'/'manifest.json'
    if babylon.is_file():
        import json
        manifest=json.loads(babylon.read_text(encoding='utf-8'))
        for item in manifest.get('files',[]):
            name=str(item.get('file') or '')
            if name:
                runtime_files[f'Babylon/9.26.1/{name}']=f'vendor/babylon/9.26.1/{name}'
        runtime_files['Babylon/9.26.1/manifest.json']='vendor/babylon/9.26.1/manifest.json'
    zmachine_dist=root/'ZMachine'/'dist'
    if zmachine_dist.is_dir():
        for p in sorted(zmachine_dist.rglob('*.js')):
            rel=p.relative_to(root).as_posix()
            runtime_files[rel]=rel
    for source_rel,runtime_rel in runtime_files.items():
        p=root/source_rel
        if not p.is_file(): missing.append(source_rel); continue
        rows.append({'path':source_rel,'runtime_path':runtime_rel,'bytes':p.stat().st_size,'sha256':_sha(p)})
    if missing: raise RuntimeError('authoritative IF client libraries missing from static/Code/Libs: '+', '.join(missing))
    return rows

def copy_runtime(repo:Path,dest:Path)->dict:
    root=libs_root(repo); rows=inventory(repo); dest=Path(dest)
    shutil.rmtree(dest,ignore_errors=True); dest.mkdir(parents=True,exist_ok=True)
    for row in rows:
        source=root/row['path']; target=dest/row['runtime_path']
        target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source,target)
    expected={r['runtime_path']:(r['bytes'],r['sha256']) for r in rows}
    copied=inventory_from(dest)
    if copied != expected: raise RuntimeError(f'IF client runtime copy differs from authoritative Libs closure: {dest}')
    return {'schema':SCHEMA,'files':len(rows),'bytes':sum(r['bytes'] for r in rows)}

def inventory_from(root:Path)->dict[str,tuple[int,str]]:
    out={}
    for p in sorted(Path(root).rglob('*')):
        if p.is_file() and p.name != '.DS_Store' and not p.name.startswith('._'):
            out[p.relative_to(root).as_posix()]=(p.stat().st_size,_sha(p))
    return out

def source_for_runtime(repo:Path, runtime_rel:str)->Path|None:
    runtime_rel=runtime_rel.replace("\\", "/").lstrip("/")
    for row in inventory(repo):
        if row['runtime_path'] == runtime_rel:
            p=libs_root(repo)/row['path']
            return p if p.is_file() else None
    return None

def assert_no_source_duplicate(repo:Path)->None:
    legacy=Path(repo).resolve()/'CinterForgeServer/cf/ifplayer/Runtime/Engine/open-world-builder/lib'
    if legacy.exists(): raise RuntimeError(f'IF client libraries have a duplicate source tree; remove it: {legacy}')
