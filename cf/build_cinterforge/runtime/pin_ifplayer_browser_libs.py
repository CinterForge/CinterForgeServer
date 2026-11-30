#!/usr/bin/env python3
"""Acquire exact-version browser libraries that IFPlayer previously loaded from CDN."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import hashlib, json
from pathlib import Path
from urllib.request import urlopen
VERSION='9.26.1'
FILES={
 'babylon.js':f'https://cdn.jsdelivr.net/npm/babylonjs@{VERSION}/babylon.js',
 'babylon.gui.min.js':f'https://cdn.jsdelivr.net/npm/babylonjs-gui@{VERSION}/babylon.gui.min.js',
 'babylonjs.loaders.min.js':f'https://cdn.jsdelivr.net/npm/babylonjs-loaders@{VERSION}/babylonjs.loaders.min.js',
 'babylonjs.materials.min.js':f'https://cdn.jsdelivr.net/npm/babylonjs-materials@{VERSION}/babylonjs.materials.min.js',
 'babylonjs.serializers.min.js':f'https://cdn.jsdelivr.net/npm/babylonjs-serializers@{VERSION}/babylonjs.serializers.min.js',
 'babylon.inspector-v2.bundle.js':f'https://cdn.jsdelivr.net/npm/babylonjs-inspector@{VERSION}/babylon.inspector-v2.bundle.js',
}
from cf.ifserver.engine.build_layout import if_browser_code_root

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def ensure(repo:Path):
 root=if_browser_code_root(repo)/'Libs/Babylon'/VERSION; root.mkdir(parents=True,exist_ok=True)
 rec=[]
 for name,url in FILES.items():
  p=root/name
  if not p.is_file():
   print(f'[vendor] download pinned {url}',flush=True)
   with urlopen(url,timeout=120) as r: p.write_bytes(r.read())
  if p.stat().st_size<=0: raise RuntimeError(f'empty pinned browser library: {p}')
  rec.append({'file':name,'url':url,'bytes':p.stat().st_size,'sha256':sha(p)})
 m={'schema':'cinterforge.ifplayer-browser-libs.v1','babylon_version':VERSION,'files':rec}
 (root/'manifest.json').write_text(json.dumps(m,indent=2,sort_keys=True)+'\n')
 return m
if __name__=='__main__':
 import argparse
 ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); a=ap.parse_args(); print(json.dumps(ensure(a.repo_root.resolve()),indent=2))
