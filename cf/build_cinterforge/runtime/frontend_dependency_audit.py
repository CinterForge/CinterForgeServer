#!/usr/bin/env python3
"""Audit externally sourced frontend dependencies against authoritative Libs.

The repository contract is simple: executable third-party frontend code belongs
under CinterForgeWebApp/static/Code/Libs.  IF Runtime is a generated closure of
that tree; browser runtimes must not hide in CinterForgeServer/third_party or a
Builds producer directory as an independent source of truth.
"""
from __future__ import annotations

import sys
from pathlib import Path
import os

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, json, re, shutil
from pathlib import Path

SCHEMA='cinterforge.frontend-dependency-audit.v1'
IF_COMPONENTS=frozenset({'Babylon','Havok','PEP','Vue','LilGUI','MSDF-Text','Graphviz','Bocfel','Colyseus','ZMachine','CinterForgeVendor'})
REMOTE_TAG=re.compile(r'<(?:script|link)\b[^>]*(?:src|href)=["\']https?://',re.I)
LIB_REF=re.compile(r'(?:\./|/)?Code/Libs/([^"\'?#>]+)')
TEXT_SUFFIXES={'.html','.htm','.js','.mjs','.css'}

from cf.ifserver.engine.build_layout import if_browser_code_root

def audit(repo:Path)->dict:
    repo=Path(repo).resolve(); libs=if_browser_code_root(repo)/'Libs'
    if not libs.is_dir(): raise RuntimeError(f'authoritative frontend Libs directory missing: {libs}')
    errors=[]
    missing_components=sorted(name for name in IF_COMPONENTS if not (libs/name).exists())
    if missing_components: errors.append('missing authoritative IF frontend components: '+', '.join(missing_components))

    # Every direct CinterForge loader reference into Code/Libs must resolve.
    roots=[if_browser_code_root(repo)]
    missing_refs=[]; remote_tags=[]
    for root in roots:
        if not root.is_dir(): continue
        for p in root.rglob('*'):
            if not p.is_file() or p.suffix.lower() not in TEXT_SUFFIXES: continue
            if libs in p.parents: continue
            text=p.read_text(encoding='utf-8',errors='ignore')
            for rel in LIB_REF.findall(text):
                rel=rel.strip().replace('\\','/')
                if rel and not (libs/rel).exists(): missing_refs.append(f'{os.path.relpath(p,repo)} -> {rel}')
            if REMOTE_TAG.search(text): remote_tags.append(str(os.path.relpath(p,repo)))
    if missing_refs: errors.append('frontend Code/Libs references do not resolve: '+'; '.join(sorted(set(missing_refs))))
    if remote_tags: errors.append('frontend still loads executable third-party code directly from remote URL: '+', '.join(sorted(set(remote_tags))))

    # Browser packages may not live in the old IF third_party source tree.
    # ZMachine was migrated to Libs; patch overlays can leave the obsolete copy
    # behind because ZIP extraction does not perform deletions. Remove that
    # stale copy only after proving its executable bytes match Libs/ZMachine.
    old_third_party=repo/'CinterForgeServer/cf/ifplayer/third_party'
    old_zmachine=old_third_party/'zmachine'
    if old_zmachine.is_dir():
        authoritative=libs/'ZMachine'; mismatches=[]
        for src in old_zmachine.rglob('*'):
            if not src.is_file() or src.suffix.lower() not in {'.js','.mjs','.wasm','.css'}: continue
            rel=src.relative_to(old_zmachine); dst=authoritative/rel
            if not dst.is_file() or src.read_bytes()!=dst.read_bytes(): mismatches.append(str(rel))
        if mismatches:
            errors.append('obsolete IF third_party/zmachine differs from authoritative Libs/ZMachine: '+', '.join(mismatches[:20]))
        else:
            shutil.rmtree(old_zmachine)
            print(f'[frontend-audit] removed verified obsolete runtime: {old_zmachine}')
    if old_third_party.is_dir():
        executable=[p for p in old_third_party.rglob('*') if p.is_file() and p.suffix.lower() in {'.js','.mjs','.wasm','.css'}]
        if executable: errors.append('external frontend runtime remains outside Libs under IF third_party: '+', '.join(str(os.path.relpath(p,repo)) for p in executable[:20]))

    if errors: raise RuntimeError('\n'.join(errors))
    top=sorted(p.name for p in libs.iterdir() if p.name not in {'.DS_Store'} and not p.name.startswith('._'))
    return {'schema':SCHEMA,'libs_root':str(libs),'components':top,'if_components':sorted(IF_COMPONENTS)}

def main(argv=None)->int:
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); a=ap.parse_args(argv)
    print(json.dumps(audit(a.repo_root),indent=2)); return 0
if __name__=='__main__': raise SystemExit(main())
