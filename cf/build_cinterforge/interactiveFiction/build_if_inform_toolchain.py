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

# Official core source releases, not the separately maintained IDEs.
MAC_CORE_REFS = {
 'inweb': ('v7.2.0', '60735b4c46de5ba8bd6ceca61b7266a76d76af35'),
 'intest': ('v2.1.0', '45b6278c633a7fa20395d17b87e91dcd3049052a'),
 'inform': ('v10.1.2', '1f43d739eb5afa81241fed0abf39bb3ce0332dde'),
}
MAC_CORE_SCHEMA = 'cinterforge.inform-headless-mac-arm64.v1'

def mac_headless_files(home):
 """Reject an IDE or incomplete compiler closure, without inspecting an app."""
 home=Path(home)
 if not home.is_dir() or {p.name for p in home.iterdir()}-{'Compilers','Internal','licenses','headless.json'}:
  raise RuntimeError(f'Non-headless Inform payload: {home}')
 compilers=home/'Compilers'
 if not compilers.is_dir() or {p.name for p in compilers.iterdir()}!={'inform7','inform6','inblorb'}:
  raise RuntimeError(f'Incomplete headless Inform compilers: {home}')
 if not (home/'Internal/Extensions/Graham Nelson/Standard Rules.i7x').is_file():
  raise RuntimeError(f'Inform Standard Rules missing: {home}')
 if not (home/'Internal/Inter').is_dir():
  raise RuntimeError(f'Inform compiled kits missing: {home}')
 for p in home.rglob('*'):
  if p.is_symlink() or p.suffix.lower() in ('.app','.dylib','.framework') or p.name=='Contents':
   raise RuntimeError(f'Unexpected link or GUI/native library in headless Inform: {p}')
 for p in compilers.iterdir():
  if not p.is_file() or not os.access(p,os.X_OK):
   raise RuntimeError(f'Inform executable missing or not executable: {p}')
 return {p.relative_to(home).as_posix():{'sha256':sha(p),'mode':p.stat().st_mode & 0o777}
         for p in sorted(home.rglob('*')) if p.is_file() and p!=home/'headless.json'}

def verify_mac_headless(home):
 expected={'schema':MAC_CORE_SCHEMA,'sources':{k:v[1] for k,v in MAC_CORE_REFS.items()},'files':mac_headless_files(home)}
 if json.loads((Path(home)/'headless.json').read_text())!=expected:
  raise RuntimeError(f'Headless Inform receipt mismatch: {home}')
 return expected

def _mac_source_checkout(cache, name, work):
 tag,commit=MAC_CORE_REFS[name]; url=f'https://github.com/ganelson/{name}.git'
 source=cache/f'{name}-{commit}'
 cache.mkdir(parents=True,exist_ok=True)
 def git(*args):
  return subprocess.check_output(['git',*map(str,args)],text=True).strip()
 if not source.is_dir():
  with tempfile.TemporaryDirectory(prefix='inform-source-',dir=cache) as tmp:
   candidate=Path(tmp)/name
   subprocess.run(['git','clone','--bare','--depth','1','--branch',tag,url,str(candidate)],check=True)
   if git('-C',candidate,'rev-parse','HEAD')!=commit:
    raise RuntimeError(f'Inform upstream commit mismatch: {name} {tag}')
   subprocess.run(['git','-C',str(candidate),'fsck','--full'],check=True)
   candidate.replace(source)
 if git('-C',source,'rev-parse','HEAD')!=commit or git('-C',source,'remote','get-url','origin')!=url:
  raise RuntimeError(f'Unexpected retained Inform source: {source}')
 # Build in a disposable checkout, never mutate the acquired source cache.
 subprocess.run(['git','clone','--no-hardlinks',str(source),str(work/name)],check=True)
 if git('-C',work/name,'rev-parse','HEAD')!=commit:
  raise RuntimeError(f'Inform build checkout commit mismatch: {name}')

def _build_mac_core(cache, work, home):
 """Upstream documented CLI build; never download or open Inform.app."""
 for name in MAC_CORE_REFS: _mac_source_checkout(cache,name,work)
 def run(args,cwd):
  print('[Cinter setup] Inform CLI: '+' '.join(map(str,args)),flush=True)
  subprocess.run(list(map(str,args)),cwd=cwd,check=True)
 run(['bash','inweb/scripts/first.sh','macosarm'],work)
 run(['bash','intest/scripts/first.sh'],work)
 source=work/'inform'
 run(['../inweb/Tangled/inweb','-prototype','scripts/inform.mkscript','-makefile','makefile'],source)
 run(['make','makers'],source)
 # Inbuild and Inter are build-time prerequisites for the bundled kits.
 run(['make',*[f'{n}/Tangled/{n}' for n in ('inform7','inform6','inblorb','inbuild','inter')]],source)
 for target in ('forcekits','forceextensions','localintegration'): run(['make',target],source)
 (home/'Compilers').mkdir(parents=True)
 for name in ('inform7','inform6','inblorb'):
  dest=home/'Compilers'/name
  shutil.copy2(source/name/'Tangled'/name,dest)
  run(['lipo','-verify_arch','arm64',dest],work)
 # Internal is the upstream CLI resource tree, including built Inter kits.
 shutil.copytree(source/'inform7/Internal',home/'Internal',ignore=shutil.ignore_patterns('.DS_Store','.git','__pycache__'))
 licenses=home/'licenses'; licenses.mkdir()
 for name in MAC_CORE_REFS:
  for path in (work/name).iterdir():
   if path.is_file() and path.name.lower().startswith(('license','licence','copying')):
    shutil.copy2(path,licenses/(name+'-'+path.name))
 # Keep the actual native audit enabled, including during acquisition.
 from cf.build_cinterforge.runtime.developer_runtime_bundle import _audit_mac_native_tree
 audit=_audit_mac_native_tree(home)
 if audit['issues'] or audit['unresolved_runpaths'] or not all('Compilers/'+n in audit['images'] for n in ('inform7','inform6','inblorb')):
  raise RuntimeError(f'Native headless Inform dependency audit failed: {audit}')
 # Real CLI smoke on the producer, using the same format/flags as RuntimeEnv.
 project=work/'Acceptance.inform'; (project/'Source').mkdir(parents=True); (project/'Build').mkdir()
 (project/'Source/story.ni').write_text('"Acceptance" by CinterForge\n\nThe Lab is a room.\n')
 run([home/'Compilers/inform7','-internal',home/'Internal','-project',project,'-format=Inform6/16','-release'],project)
 output=project/'Build/output.z8'
 run([home/'Compilers/inform6','-v8','-wE2~S~D','-z','-s',project/'Build/auto.inf',output],project)
 if not output.is_file() or output.read_bytes()[:1]!=b'\x08':
  raise RuntimeError('Native Inform CLI Z8 acceptance failed')
 blorb=project/'Build/acceptance.zblorb'
 run([home/'Compilers/inblorb',project/'Release.blurb',blorb],project)
 if not blorb.is_file() or blorb.read_bytes()[:4]!=b'FORM':
  raise RuntimeError('Native Inform CLI Inblorb acceptance failed')

def ensure_mac_headless(home, cache, report=print, *, retained=None):
 """Setup-only. Reuse a verified closure; atomically retire the old GUI tree."""
 home=Path(home); cache=Path(cache)
 try:
  verify_mac_headless(home)
  report(f'[Cinter setup] Reusing verified headless Inform CLI: {home}')
  return home
 except (OSError,ValueError,RuntimeError): pass
 if platform.system()!='Darwin' or platform.machine().lower() not in ('arm64','aarch64'):
  raise RuntimeError('Native Inform CLI acquisition requires macOS ARM64')
 cache.mkdir(parents=True,exist_ok=True); home.parent.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='inform-cli-',dir=cache) as tmp:
  work=Path(tmp); candidate=work/'Inform7'
  reusable=False
  if retained is not None:
   try: verify_mac_headless(retained)
   except (OSError,ValueError,RuntimeError): pass
   else:
    shutil.copytree(retained,candidate)
    verify_mac_headless(candidate)
    reusable=True
    report(f'[Cinter setup] Restored verified headless Inform CLI from {retained}')
  if not reusable: _build_mac_core(cache/'Sources',work,candidate)
  record={'schema':MAC_CORE_SCHEMA,'sources':{k:v[1] for k,v in MAC_CORE_REFS.items()},'files':mac_headless_files(candidate)}
  (candidate/'headless.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
  verify_mac_headless(candidate)
  # Preserve the old payload outside Tools so it cannot enter a new RuntimeEnv.
  backup=None
  if home.exists():
   backup=Path(tempfile.mkdtemp(prefix='Inform7.previous-',dir=cache))/'Inform7'
   home.replace(backup)
  try: candidate.replace(home)
  except BaseException:
   if backup is not None: backup.replace(home)
   raise
  if backup is not None: report(f'[Cinter setup] Retained previous Inform payload outside Tools: {backup}')
 report(f'[Cinter setup] Native headless Inform CLI ready: {home}')
 return home

def find(repo):
 roots=[]
 e=os.environ.get('CINTERFORGE_INFORM_HOME','').strip()
 if e: roots.append(Path(e).expanduser())
 roots.append(cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools/Inform7')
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
 if platform.system()=='Darwin' and require_inform7:
  home=root.parent/'Inform7'
  verify_mac_headless(home)
  found={'inform7':home/'Compilers/inform7','inform6':home/'Compilers/inform6','inform_home':home}
 if require_inform7 and 'inform7' not in found: raise RuntimeError('Official Inform 7 compiler/toolchain not found')
 def prepare_home():
  # macOS Setup already owns the verified CLI closure. Never copy an app.
  if platform.system()=='Darwin':
   if 'inform7' in found: verify_mac_headless(root.parent/'Inform7')
   return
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
