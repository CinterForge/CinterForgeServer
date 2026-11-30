#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, hashlib, json, os, platform, shutil, subprocess, tempfile
from pathlib import Path
from cf.io.CinterIO import cinterforgeBuildsRootPath

SCHEMA='cinterforge.inform-toolchain.v1'
def sha(p):
 h=hashlib.sha256();
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
 return h.hexdigest()
def replace_tool_file(source, target):
 """Copy a changed tool without truncating a read-only cached executable."""
 with tempfile.TemporaryDirectory(prefix='tool-copy-', dir=target.parent) as scratch:
  candidate=Path(scratch)/target.name
  shutil.copy2(source,candidate)
  if sha(candidate)!=sha(source):
   raise RuntimeError(f'IF tool copy verification failed: {source}')
  # Windows does not permit replacement of a read-only destination. Restore
  # its permissions if replacement fails; POSIX needs no destination mutation.
  old_mode=None
  if os.name=='nt' and target.is_file() and not target.stat().st_mode & 0o200:
   old_mode=target.stat().st_mode
   target.chmod(old_mode|0o200)
  try:
   os.replace(candidate,target)
  except BaseException:
   if old_mode is not None: target.chmod(old_mode)
   raise

def find(repo):
 roots=[]
 e=os.environ.get('CINTERFORGE_INFORM_HOME','').strip()
 if e: roots.append(Path(e).expanduser())
 roots.append(cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools/Inform7')
 if platform.system()=='Darwin': roots += [Path('/Applications/Inform.app'),Path.home()/'Applications/Inform.app']
 out={}
 i6=os.environ.get('CINTERFORGE_INFORM6','').strip()
 if i6 and Path(i6).is_file(): out['inform6']=Path(i6)
 else:
  q=shutil.which('inform6') or shutil.which('inform')
  if q: out['inform6']=Path(q)
 for root in roots:
  if not root.exists(): continue
  names=['inform7','ni'] if platform.system()!='Windows' else ['inform7.exe','ni.exe']
  for n in names:
   hits=list(root.rglob(n))
   if hits: out['inform7']=hits[0]; out['inform_home']=root; break
  if 'inform6' not in out:
   hits=list(root.rglob('inform6' + ('.exe' if platform.system()=='Windows' else '')))
   if hits: out['inform6']=hits[0]
  if 'inform7' in out: break
 return out
def stage_compilers(found, root, plat, probe, *, prepare_home=None):
 """Record the same compiler closure using the selected target's executor."""
 dst=root/plat
 if 'inform6' not in found: raise RuntimeError('Inform 6 compiler not found; setup must establish CINTERFORGE_INFORM6 first')
 dst.mkdir(parents=True,exist_ok=True)
 records=[]
 for key in ('inform6','inform7'):
  src=found.get(key)
  if not src: continue
  name=src.name; target=dst/name
  if src.resolve()!=target.resolve() and (not target.is_file() or sha(src)!=sha(target)):
   replace_tool_file(src,target)
  if target.stat().st_mode & 0o111 != 0o111:
   target.chmod(target.stat().st_mode|0o111)
  cp=probe(target)
  records.append({'kind':key,'file':f'{plat}/{name}','bytes':target.stat().st_size,'sha256':sha(target),'probe_returncode':cp.returncode,'probe':((cp.stdout or "")+(cp.stderr or ""))[-2000:]})
 if prepare_home is not None: prepare_home()
 manifest={'schema':SCHEMA,'platform':plat,'tools':records,'inform7_present':'inform7' in found}
 (root/'inform.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
 print(f"[inform-toolchain] staged {len(records)} compiler executable(s) platform={plat} inform7={manifest['inform7_present']}")
 return root
def build(repo:Path, require_inform7=False):
 found=find(repo); root=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools/Inform'; plat={'Darwin':'macos-arm64','Windows':'windows-x64','Linux':'linux-x64'}.get(platform.system(),platform.system().lower())
 if require_inform7 and 'inform7' not in found: raise RuntimeError('Official Inform 7 compiler/toolchain not found')
 def prepare_home():
  # Preserve the complete official Inform 7 installation, not just its translator.
  # The translator needs Internal, Inform 6, and Inblorb to build a .zblorb.
  # Consumer Setup distributes Builds/InteractiveFiction/Tools unchanged.
  if 'inform7' in found:
   source_home=found['inform_home']
   product_home=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools/Inform7'
   if source_home.resolve()!=product_home.resolve():
    shutil.rmtree(product_home,ignore_errors=True)
    shutil.copytree(source_home,product_home,symlinks=True)
   print(f'[inform-toolchain] staged complete official Inform 7 installation: {product_home}')
 stage_compilers(found, root, plat, lambda target: subprocess.run([str(target),'-v'],text=True,capture_output=True,timeout=15),prepare_home=prepare_home)
 return root
if __name__=='__main__':
 ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--require-inform7',action='store_true'); a=ap.parse_args(); build(a.repo_root.resolve(),a.require_inform7)
