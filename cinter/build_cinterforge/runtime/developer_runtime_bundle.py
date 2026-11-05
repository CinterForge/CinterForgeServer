#!/usr/bin/env python3
"""Package/install finished developer runtimes produced by preflight/update-data.

Consumer developer machines install this archive during ordinary setup.  They do
not rerun preflight/update-data or reacquire upstream toolchains.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

# CinterFileIO is the sole Python authority for developer storage locations.
_SERVER_ROOT = _BUILD_CINTERFORGE_ROOT.parents[1]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cinter.io.CinterFileIO import cinterforgeBuildsRootPath


def _builds(repo: Path) -> Path:
    return cinterforgeBuildsRootPath(repo)
import hashlib, json, os, platform, shutil, subprocess, tarfile, tempfile, urllib.request, zipfile
from pathlib import Path, PurePosixPath

SCHEMA='cinterforge.developer-runtime.v1'
ARCHIVE_NAME='CinterForgeDeveloperRuntime.zip'
MAC_BOOTSTRAP_ARCHIVE='MacBootstrap.zip'

WINDOWS_INFORM_URL='https://github.com/ganelson/inform/releases/download/v10.1.2/Inform_10_1_2_Windows.zip'
WINDOWS_GRAPHVIZ_URL='https://gitlab.com/api/v4/projects/4207231/packages/generic/graphviz-releases/15.1.1/windows_10_cmake_Release_Graphviz-15.1.1-win64.zip'
WINDOWS_GRAPHVIZ_SHA_URL=WINDOWS_GRAPHVIZ_URL+'.sha256'


def _download(url: str, destination: Path) -> None:
 destination.parent.mkdir(parents=True, exist_ok=True)
 if destination.is_file(): return
 temporary=destination.with_suffix(destination.suffix+'.download')
 temporary.unlink(missing_ok=True)
 print(f'[developer-runtime] downloading Windows consumer prerequisite: {url}', flush=True)
 urllib.request.urlretrieve(url, temporary)
 temporary.replace(destination)


def _stage_windows_if_bootstrap(repo: Path, destination: Path) -> dict:
 """Stage Windows IF prerequisites on the Mac producer without executing them."""
 cache=_builds(repo)/'Intermediates/Download/WindowsInteractiveFictionTools'
 inform=cache/'Inform_10_1_2_Windows.zip'
 graphviz=cache/'Graphviz-15.1.1-win64.zip'
 graphviz_sha=cache/'Graphviz-15.1.1-win64.zip.sha256'
 _download(WINDOWS_INFORM_URL, inform)
 _download(WINDOWS_GRAPHVIZ_URL, graphviz)
 _download(WINDOWS_GRAPHVIZ_SHA_URL, graphviz_sha)
 expected=graphviz_sha.read_text(encoding='utf-8').strip().split()[0].lower()
 actual=_sha(graphviz)
 if len(expected)!=64 or expected!=actual:
  raise RuntimeError(f'Windows Graphviz archive SHA-256 mismatch: expected={expected!r} actual={actual}')
 bootstrap=destination/'InteractiveFiction/WindowsBootstrap'
 bootstrap.mkdir(parents=True, exist_ok=True)
 shutil.copy2(inform, bootstrap/inform.name)
 shutil.copy2(graphviz, bootstrap/graphviz.name)
 shutil.copy2(graphviz_sha, bootstrap/graphviz_sha.name)
 return {'path':'InteractiveFiction/WindowsBootstrap','files':3}


def _install_windows_if_bootstrap(repo: Path) -> None:
 """Materialize the producer-staged Windows IF compiler and Graphviz locally."""
 bootstrap=_builds(repo)/'InteractiveFiction/WindowsBootstrap'
 if not bootstrap.is_dir():
  raise RuntimeError(f'published Windows IF bootstrap is missing: {bootstrap}')
 tools=_builds(repo)/'InteractiveFiction/Tools'
 tools.mkdir(parents=True, exist_ok=True)
 graphviz_archive=bootstrap/'Graphviz-15.1.1-win64.zip'
 graphviz_root=tools/'graphviz'
 shutil.rmtree(graphviz_root, ignore_errors=True)
 graphviz_root.mkdir(parents=True, exist_ok=True)
 _safe_extract(graphviz_archive, graphviz_root)
 dot=next((p for p in graphviz_root.rglob('dot.exe') if p.parent.name.casefold()=='bin'), None)
 neato=next((p for p in graphviz_root.rglob('neato.exe') if p.parent.name.casefold()=='bin'), None)
 if not dot or not neato:
  raise RuntimeError('published Windows Graphviz archive did not contain bin/dot.exe and bin/neato.exe')
 manifest={'schema':'cinterforge.if.runtime-tools.v1','platform':'windows-x86_64','layout':'windows-graphviz-bin-v1','tools':{'dot':dot.relative_to(tools).as_posix(),'neato':neato.relative_to(tools).as_posix()}}
 (tools/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
 inform_home=tools/'Inform7'
 inform7=next(iter(inform_home.rglob('inform7.exe')), None) if inform_home.is_dir() else None
 inform6=next(iter(inform_home.rglob('inform6.exe')), None) if inform_home.is_dir() else None
 if not inform7 or not inform6:
  installer_root=tools/'InformInstaller'
  shutil.rmtree(installer_root, ignore_errors=True); installer_root.mkdir(parents=True, exist_ok=True)
  _safe_extract(bootstrap/'Inform_10_1_2_Windows.zip', installer_root)
  installer=next(iter(installer_root.rglob('Inform_10_1_2_Windows.exe')), None)
  if not installer: raise RuntimeError('published Windows Inform archive has no Inform_10_1_2_Windows.exe')
  inform_home.mkdir(parents=True, exist_ok=True)
  result=subprocess.run([str(installer),'/S',f'/D={inform_home}'],check=False)
  if result.returncode: raise RuntimeError(f'published Windows Inform installer failed with exit code {result.returncode}')
  inform7=next(iter(inform_home.rglob('inform7.exe')), None)
  inform6=next(iter(inform_home.rglob('inform6.exe')), None)
 if not inform7 or not inform6: raise RuntimeError(f'published Windows Inform toolchain did not install correctly under {inform_home}')


def _sha(path:Path)->str:
 d=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''): d.update(b)
 return d.hexdigest()


def _roots(repo:Path):
 return [
  ('InteractiveFiction/Tools', _builds(repo)/'InteractiveFiction/Tools', ('manifest.json','Inform/inform.json')),
 ]



def _exclude_craftmaster_runtime_file(root_rel:str, relative:Path)->bool:
 # The Linux BDS working tree is reconstructed locally from the official archive.
 # Distribute only the compact source archive/provenance plus the separately-built
 # MacBootstrap runtime; never publish the 20k+ extracted Linux/Server files.
 if root_rel != 'CraftMaster/Server' or relative.parts[:1] != ('Linux',):
  return False
 return relative.as_posix() not in {'Linux/bedrock-server.zip','Linux/source.json'}

def _materialize_linux_bds(server_root:Path)->None:
 linux=server_root/'Linux'; archive=linux/'bedrock-server.zip'; target=linux/'Server'
 if not archive.is_file():
  return
 staging=linux/'Server.installing'; shutil.rmtree(staging,ignore_errors=True); staging.mkdir(parents=True,exist_ok=True)
 _safe_extract(archive,staging)
 if not (staging/'bedrock_server').is_file():
  shutil.rmtree(staging,ignore_errors=True); raise RuntimeError(f'Linux BDS archive has no bedrock_server: {archive}')
 exe=staging/'bedrock_server'; exe.chmod(exe.stat().st_mode | 0o111)
 shutil.rmtree(target,ignore_errors=True); staging.replace(target)


def _zip_tree_deterministic(source:Path, archive:Path)->None:
 archive.parent.mkdir(parents=True,exist_ok=True); tmp=archive.with_suffix(archive.suffix+'.tmp'); tmp.unlink(missing_ok=True)
 with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
  for src in sorted((p for p in source.rglob('*') if p.is_file() and '.DS_Store' not in p.parts and '__pycache__' not in p.parts),key=lambda p:p.relative_to(source).as_posix().casefold()):
   rel=src.relative_to(source).as_posix(); info=zipfile.ZipInfo(rel); info.date_time=(2026,1,1,0,0,0); info.compress_type=zipfile.ZIP_DEFLATED; info.external_attr=(src.stat().st_mode & 0xFFFF)<<16; z.writestr(info,src.read_bytes())
 tmp.replace(archive)


def _compact_mac_bootstrap(staged_server:Path)->None:
 bootstrap=staged_server/'MacBootstrap'
 if not bootstrap.is_dir(): return
 archive=staged_server/MAC_BOOTSTRAP_ARCHIVE
 _zip_tree_deterministic(bootstrap,archive); shutil.rmtree(bootstrap)


def _materialize_mac_bootstrap(server_root:Path)->None:
 archive=server_root/MAC_BOOTSTRAP_ARCHIVE; target=server_root/'MacBootstrap'
 if not archive.is_file(): return
 staging=server_root/'MacBootstrap.installing'; shutil.rmtree(staging,ignore_errors=True); staging.mkdir(parents=True,exist_ok=True); _safe_extract(archive,staging)
 shutil.rmtree(target,ignore_errors=True); staging.replace(target); archive.unlink()

def prepare_directory(repo_root:Path, destination:Path)->dict:
 repo=repo_root.resolve(); destination=destination.resolve(); entries=[]; roots=[]; missing=[]
 for rel,root,required in _roots(repo):
  absent=[name for name in required if not (root/name).is_file()]
  if absent: missing.append(f"{rel}: {', '.join(absent)}"); continue
  files=[p for p in sorted(root.rglob('*'),key=lambda p:p.relative_to(root).as_posix().casefold()) if p.is_file() and '.DS_Store' not in p.parts and '__pycache__' not in p.parts and not _exclude_craftmaster_runtime_file(rel, p.relative_to(root))]
  if not files: missing.append(f'{rel}: empty'); continue
  roots.append({'path':rel,'files':len(files)}); entries.extend((p,Path(rel)/p.relative_to(root)) for p in files)
 if missing: raise RuntimeError('developer runtime outputs are incomplete; run preflight/update-data first: '+'; '.join(missing))
 shutil.rmtree(destination,ignore_errors=True); destination.mkdir(parents=True,exist_ok=True)
 manifest={'schema':SCHEMA,'platform':_platform_id(),'roots':roots}
 (destination/'developer_runtime.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
 for src,rel in entries:
  dst=destination/rel; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)
 _compact_mac_bootstrap(destination/'CraftMaster/Server')
 return {**manifest,'directory':str(destination)}

def _platform_id()->str:
 system=platform.system(); machine=platform.machine().lower()
 if system=='Darwin' and machine=='arm64': return 'Darwin-arm64'
 # CinterForge's published Windows distribution target is named Windows-x86.
 # It contains the x64 Windows binaries produced by the Mac maintainer pipeline.
 if system=='Windows': return 'Windows-x86'
 return f'{system}-{platform.machine()}'


def _copy_tree_files(source:Path,destination:Path)->None:
 for src in sorted((p for p in source.rglob('*') if p.is_file() and '.DS_Store' not in p.parts and '__pycache__' not in p.parts),key=lambda p:p.relative_to(source).as_posix().casefold()):
  dst=destination/src.relative_to(source); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)


def _safe_extract_tar(archive:Path,dst:Path)->None:
 root=dst.resolve()
 with tarfile.open(archive,'r:*') as tf:
  for member in tf.getmembers():
   target=(dst/member.name).resolve()
   if target!=root and root not in target.parents: raise RuntimeError(f'unsafe developer runtime tar path: {member.name}')
  tf.extractall(dst,filter='data')


def _stage_collaboration_target(repo:Path,destination:Path,target_platform:str)->dict:
 root=_builds(repo)/'InteractiveFiction/Collaboration'
 platform_dir='macos-arm64' if target_platform=='Darwin-arm64' else 'windows-x64' if target_platform=='Windows-x86' else None
 if platform_dir is None: raise RuntimeError(f'unsupported collaboration target: {target_platform}')
 exe_name='CinterCollabServer.exe' if target_platform=='Windows-x86' else 'CinterCollabServer'
 exe=root/platform_dir/exe_name; manifest=root/'collaboration.json'
 if not exe.is_file() or not manifest.is_file():
  raise RuntimeError(f'Colyseus collaboration runtime is not staged for {target_platform}; missing {exe if not exe.is_file() else manifest}')
 dst=destination/'InteractiveFiction/Collaboration'; dst.mkdir(parents=True,exist_ok=True)
 shutil.copy2(exe,dst/exe_name); shutil.copy2(manifest,dst/'collaboration.json')
 for name in ('browser','licenses'):
  src=root/name
  if src.is_dir(): shutil.copytree(src,dst/name,dirs_exist_ok=True)
 return {'path':'InteractiveFiction/Collaboration','files':sum(1 for p in dst.rglob('*') if p.is_file())}

def prepare_target_directory(repo_root:Path,destination:Path,target_platform:str)->dict:
 """Prepare one platform-specific CinterForge developer runtime on the Mac producer.

 This package contains only native/developer runtime material. Third-party Web
 tools and CraftMaster/Minecraft are independently distributed components.
 """
 repo=repo_root.resolve(); destination=destination.resolve()
 if target_platform not in {'Darwin-arm64','Windows-x86'}:
  raise RuntimeError(f'unsupported developer runtime target: {target_platform}')
 shutil.rmtree(destination,ignore_errors=True); destination.mkdir(parents=True,exist_ok=True)
 roots=[]
 if target_platform=='Darwin-arm64':
  tools=_builds(repo)/'InteractiveFiction/Tools'
  required=('manifest.json','Inform/inform.json')
  absent=[name for name in required if not (tools/name).is_file()]
  if absent:
   raise RuntimeError('developer runtime outputs are incomplete; run preflight/update-data first: InteractiveFiction/Tools: '+', '.join(absent))

  # The manifests describe the toolchain; they are not the toolchain.  A Mac
  # developer-runtime is publishable only when it contains the exact native
  # tools that ordinary Setup and a later Editor Build require.  Validate the
  # producer tree before copying/uploading it so a successful R2 sync can never
  # publish a structurally incomplete runtime.
  graphviz=tools/'bin/dot'
  inform_home=tools/'Inform7'
  inform7,inform6,internal=_find_mac_inform_components(inform_home)
  missing=[]
  if not graphviz.is_file() or not os.access(graphviz,os.X_OK):
   missing.append(str(graphviz))
  if inform7 is None or not os.access(inform7,os.X_OK):
   missing.append(str(inform_home/'**/inform7|ni'))
  if inform6 is None or not os.access(inform6,os.X_OK):
   missing.append(str(inform_home/'**/inform6'))
  if internal is None:
   missing.append(str(inform_home/'**/Internal'))
  if missing:
   raise RuntimeError(
    'developer runtime outputs are incomplete; run preflight/update-data first: '+', '.join(missing)
   )

  _copy_tree_files(tools,destination/'InteractiveFiction/Tools')
  # Expanded R2 synchronization transfers file bytes, not POSIX mode bits.
  # Record every executable in the product-owned Tools tree so consumer Setup
  # can restore the producer's executable contract after download.
  executable_paths=[
   (Path('InteractiveFiction/Tools')/path.relative_to(tools)).as_posix()
   for path in tools.rglob('*')
   if path.is_file() and os.access(path,os.X_OK)
  ]
 else:
  roots.append(_stage_windows_if_bootstrap(repo,destination))
 tools_root=destination/'InteractiveFiction/Tools'
 if tools_root.is_dir():
  roots.append({'path':'InteractiveFiction/Tools','files':sum(1 for p in tools_root.rglob('*') if p.is_file())})
 roots.append(_stage_collaboration_target(repo,destination,target_platform))
 manifest={'schema':SCHEMA,'platform':target_platform,'roots':roots}
 if target_platform=='Darwin-arm64': manifest['executable_paths']=sorted(executable_paths)
 (destination/'developer_runtime.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
 return {**manifest,'directory':str(destination)}


def _materialize_windows_bds(server_root:Path)->None:
 win=server_root/'Windows'; archive=win/'bedrock-server.zip'; target=win/'Server'
 if not archive.is_file(): return
 staging=win/'Server.installing'; shutil.rmtree(staging,ignore_errors=True); staging.mkdir(parents=True,exist_ok=True)
 _safe_extract(archive,staging)
 if not (staging/'bedrock_server.exe').is_file():
  shutil.rmtree(staging,ignore_errors=True); raise RuntimeError(f'Windows BDS archive has no bedrock_server.exe: {archive}')
 shutil.rmtree(target,ignore_errors=True); staging.replace(target)

def _find_mac_inform_components(inform_home: Path) -> tuple[Path | None, Path | None, Path | None]:
 """Find the compiler pieces in the complete published Inform application tree."""
 if not inform_home.is_dir():
  return None, None, None
 inform7=next((path for name in ('inform7','ni') for path in inform_home.rglob(name) if path.is_file()),None)
 inform6=next((path for path in inform_home.rglob('inform6') if path.is_file()),None)
 internal=next((path for path in inform_home.rglob('Internal') if path.is_dir()),None)
 return inform7,inform6,internal


def install_directory(repo_root:Path, source:Path)->dict:
 source=source.resolve(); mf=source/'developer_runtime.json'
 if not mf.is_file(): raise RuntimeError('developer runtime folder has no manifest')
 data=json.loads(mf.read_text()); current=_platform_id()
 if data.get('schema')!=SCHEMA: raise RuntimeError(f"unsupported developer runtime schema: {data.get('schema')!r}")
 if data.get('platform')!=current: raise RuntimeError(f"developer runtime platform mismatch: folder={data.get('platform')!r} machine={current!r}")
 repo=repo_root.resolve()
 for item in data.get('roots',[]):
  rel=Path(item['path']); src=source/rel; dst=_builds(repo)/rel
  if not src.is_dir(): raise RuntimeError(f'developer runtime root missing: {rel}')
  staging=dst.with_name(dst.name+'.installing'); old=dst.with_name(dst.name+'.old'); shutil.rmtree(staging,ignore_errors=True); shutil.rmtree(old,ignore_errors=True); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copytree(src,staging)
  if dst.exists(): dst.replace(old)
  try: staging.replace(dst)
  except Exception:
   shutil.rmtree(dst,ignore_errors=True)
   if old.exists(): old.replace(dst)
   raise
  shutil.rmtree(old,ignore_errors=True)
 if current=='Darwin-arm64':
  for relative in data.get('executable_paths',[]):
   relative_path=Path(relative)
   if relative_path.is_absolute() or '..' in relative_path.parts:
    raise RuntimeError(f'unsafe published executable path: {relative!r}')
   executable=_builds(repo)/relative_path
   if not executable.is_file():
    raise RuntimeError(f'published Mac executable missing after install: {executable}')
   executable.chmod(executable.stat().st_mode | 0o111)

  # Ordinary Setup must leave the exact tools that a later Editor Build resolves.
  tools=_builds(repo)/'InteractiveFiction/Tools'
  graphviz=tools/'bin/dot'
  inform_home=tools/'Inform7'
  inform7,inform6,internal=_find_mac_inform_components(inform_home)
  missing=[]
  if not graphviz.is_file() or not os.access(graphviz,os.X_OK): missing.append(str(graphviz))
  if inform7 is None or not os.access(inform7,os.X_OK): missing.append(str(inform_home/'**/inform7|ni'))
  if inform6 is None or not os.access(inform6,os.X_OK): missing.append(str(inform_home/'**/inform6'))
  if internal is None: missing.append(str(inform_home/'**/Internal'))
  if missing:
   raise RuntimeError('published Mac Interactive Fiction toolchain is incomplete after install: '+', '.join(missing))
 if current=='Windows-x86':
  _install_windows_if_bootstrap(repo)
 return data


def prepare_archive(repo_root:Path, archive_path:Path)->dict:
 repo=repo_root.resolve(); archive=archive_path.resolve(); entries=[]; roots=[]
 missing=[]
 for rel,root,required in _roots(repo):
  absent=[name for name in required if not (root/name).is_file()]
  if absent:
   missing.append(f"{rel}: {', '.join(absent)}")
   continue
  files=[p for p in sorted(root.rglob('*'),key=lambda p:p.relative_to(root).as_posix().casefold()) if p.is_file() and '.DS_Store' not in p.parts and '__pycache__' not in p.parts and not _exclude_craftmaster_runtime_file(rel, p.relative_to(root))]
  if not files: missing.append(f'{rel}: empty'); continue
  roots.append({'path':rel,'files':len(files)})
  entries.extend((p, f'{rel}/{p.relative_to(root).as_posix()}') for p in files)
 if missing:
  raise RuntimeError('developer runtime outputs are incomplete; run preflight/update-data first: '+'; '.join(missing))
 manifest={'schema':SCHEMA,'platform':_platform_id(),'roots':roots}
 archive.parent.mkdir(parents=True,exist_ok=True); tmp=archive.with_suffix('.zip.tmp'); tmp.unlink(missing_ok=True)
 with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
  info=zipfile.ZipInfo('developer_runtime.json'); info.date_time=(2026,1,1,0,0,0); info.compress_type=zipfile.ZIP_DEFLATED
  z.writestr(info,json.dumps(manifest,indent=2,sort_keys=True)+'\n')
  for src,name in entries:
   info=zipfile.ZipInfo(name); info.date_time=(2026,1,1,0,0,0); info.compress_type=zipfile.ZIP_DEFLATED
   # Preserve executable bits for Inform, BDS and Mac bootstrap executables/scripts.
   info.external_attr=(src.stat().st_mode & 0xFFFF)<<16
   z.writestr(info,src.read_bytes())
 tmp.replace(archive)
 return {**manifest,'archive':str(archive),'sha256':_sha(archive)}


def _safe_extract(archive:Path,dst:Path):
 root=dst.resolve()
 with zipfile.ZipFile(archive) as z:
  for info in z.infolist():
   target=(dst/Path(*PurePosixPath(info.filename).parts)).resolve()
   if target!=root and root not in target.parents: raise RuntimeError(f'unsafe developer runtime path: {info.filename}')
   if info.is_dir(): target.mkdir(parents=True,exist_ok=True); continue
   target.parent.mkdir(parents=True,exist_ok=True)
   with z.open(info) as s,target.open('wb') as o: shutil.copyfileobj(s,o)
   mode=(info.external_attr>>16)&0xFFFF
   if mode: target.chmod(mode)


def install_archive(repo_root:Path, archive_path:Path)->dict:
 repo=repo_root.resolve()
 with tempfile.TemporaryDirectory(prefix='cinterforge_dev_runtime_') as td:
  root=Path(td); _safe_extract(archive_path.resolve(),root)
  mf=root/'developer_runtime.json'
  if not mf.is_file(): raise RuntimeError('developer runtime archive has no manifest')
  data=json.loads(mf.read_text())
  if data.get('schema')!=SCHEMA: raise RuntimeError(f"unsupported developer runtime schema: {data.get('schema')!r}")
  current=f'{platform.system()}-{platform.machine()}'
  if data.get('platform') != current:
   raise RuntimeError(f"developer runtime platform mismatch: archive={data.get('platform')!r} machine={current!r}")
  for item in data.get('roots',[]):
   rel=Path(item['path']); src=root/rel; dst=_builds(repo)/rel
   if not src.is_dir(): raise RuntimeError(f'developer runtime root missing: {rel}')
   staging=dst.with_name(dst.name+'.installing'); old=dst.with_name(dst.name+'.old')
   shutil.rmtree(staging,ignore_errors=True); shutil.rmtree(old,ignore_errors=True); dst.parent.mkdir(parents=True,exist_ok=True)
   shutil.copytree(src,staging)
   if dst.exists(): dst.replace(old)
   try: staging.replace(dst)
   except Exception:
    shutil.rmtree(dst,ignore_errors=True)
    if old.exists(): old.replace(dst)
    raise
   shutil.rmtree(old,ignore_errors=True)
 return data
