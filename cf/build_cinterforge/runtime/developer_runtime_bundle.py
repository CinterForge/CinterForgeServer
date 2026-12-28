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

# CinterIO is the sole Python authority for developer storage locations.
_SERVER_ROOT = _BUILD_CINTERFORGE_ROOT.parents[1]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cf.io.CinterIO import application_root, cinterforgeBuildsRootPath, cinterforgeServerBuildsRootPath
from cf.io.CinterHTTPS import download as download_https, retrieve as retrieve_https
from ServerSDK.Common.Hosting.filesystem import generated_scratch, remove_generated_tree as _remove_environment_tree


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
 retrieve_https(url, temporary)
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


def _install_windows_if_bootstrap(repo: Path, *, tools=None, installer_root=None, run_installer=None) -> None:
 """Materialize the producer-staged Windows IF compiler and Graphviz locally."""
 bootstrap=_builds(repo)/'InteractiveFiction/WindowsBootstrap'
 if not bootstrap.is_dir():
  raise RuntimeError(f'published Windows IF bootstrap is missing: {bootstrap}')
 tools=Path(tools) if tools is not None else _builds(repo)/'InteractiveFiction/Tools'
 tools.mkdir(parents=True, exist_ok=True)
 graphviz_archive=bootstrap/'Graphviz-15.1.1-win64.zip'
 graphviz_root=tools/'graphviz'
 _remove_environment_tree(graphviz_root)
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
  installer_root=Path(installer_root) if installer_root is not None else tools/'InformInstaller'
  _remove_environment_tree(installer_root); installer_root.mkdir(parents=True, exist_ok=True)
  _safe_extract(bootstrap/'Inform_10_1_2_Windows.zip', installer_root)
  installer=next(iter(installer_root.rglob('Inform_10_1_2_Windows.exe')), None)
  if not installer: raise RuntimeError('published Windows Inform archive has no Inform_10_1_2_Windows.exe')
  inform_home.mkdir(parents=True, exist_ok=True)
  result=(run_installer(installer, inform_home) if run_installer is not None else
          subprocess.run([str(installer),'/S',f'/D={inform_home}'],check=False))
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
 staging=linux/'Server.installing'; _remove_environment_tree(staging); staging.mkdir(parents=True,exist_ok=True)
 _safe_extract(archive,staging)
 if not (staging/'bedrock_server').is_file():
  _remove_environment_tree(staging); raise RuntimeError(f'Linux BDS archive has no bedrock_server: {archive}')
 exe=staging/'bedrock_server'; exe.chmod(exe.stat().st_mode | 0o111)
 _remove_environment_tree(target); staging.replace(target)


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
 _zip_tree_deterministic(bootstrap,archive); _remove_environment_tree(bootstrap)


def _materialize_mac_bootstrap(server_root:Path)->None:
 archive=server_root/MAC_BOOTSTRAP_ARCHIVE; target=server_root/'MacBootstrap'
 if not archive.is_file(): return
 staging=server_root/'MacBootstrap.installing'; _remove_environment_tree(staging); staging.mkdir(parents=True,exist_ok=True); _safe_extract(archive,staging)
 _remove_environment_tree(target); staging.replace(target); archive.unlink()

def prepare_directory(repo_root:Path, destination:Path)->dict:
 repo=repo_root.resolve(); destination=destination.resolve(); entries=[]; roots=[]; missing=[]
 for rel,root,required in _roots(repo):
  absent=[name for name in required if not (root/name).is_file()]
  if absent: missing.append(f"{rel}: {', '.join(absent)}"); continue
  files=[p for p in sorted(root.rglob('*'),key=lambda p:p.relative_to(root).as_posix().casefold()) if p.is_file() and '.DS_Store' not in p.parts and '__pycache__' not in p.parts and not _exclude_craftmaster_runtime_file(rel, p.relative_to(root))]
  if not files: missing.append(f'{rel}: empty'); continue
  roots.append({'path':rel,'files':len(files)}); entries.extend((p,Path(rel)/p.relative_to(root)) for p in files)
 if missing: raise RuntimeError('developer runtime outputs are incomplete; run preflight/update-data first: '+'; '.join(missing))
 _remove_environment_tree(destination); destination.mkdir(parents=True,exist_ok=True)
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
 _remove_environment_tree(destination); destination.mkdir(parents=True,exist_ok=True)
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
 staging=win/'Server.installing'; _remove_environment_tree(staging); staging.mkdir(parents=True,exist_ok=True)
 _safe_extract(archive,staging)
 if not (staging/'bedrock_server.exe').is_file():
  _remove_environment_tree(staging); raise RuntimeError(f'Windows BDS archive has no bedrock_server.exe: {archive}')
 _remove_environment_tree(target); staging.replace(target)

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
  staging=dst.with_name(dst.name+'.installing'); old=dst.with_name(dst.name+'.old'); _remove_environment_tree(staging); shutil.rmtree(old,ignore_errors=True); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copytree(src,staging)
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
 scratch_root = _builds(repo) / 'Intermediates/DeveloperRuntimeInstall'
 scratch_root.mkdir(parents=True, exist_ok=True)
 with generated_scratch(prefix='cinterforge_dev_runtime_', dir=scratch_root) as td:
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
   _remove_environment_tree(staging); shutil.rmtree(old,ignore_errors=True); dst.parent.mkdir(parents=True,exist_ok=True)
   shutil.copytree(src,staging)
   if dst.exists(): dst.replace(old)
   try: staging.replace(dst)
   except Exception:
    shutil.rmtree(dst,ignore_errors=True)
    if old.exists(): old.replace(dst)
    raise
   shutil.rmtree(old,ignore_errors=True)
 return data


# Shared Server environment/Runtime packaging (absorbed from the retired runtime lifecycle).
import argparse
import runpy
import time
from contextlib import contextmanager
import errno
from datetime import datetime, timezone
from cf.io.CinterIO import cinterforgeSiblingRepoPath

RUNTIME_SOURCE = _SERVER_ROOT / "cf/runtime"
RUNTIME_VERSION = '0.1.0'
RUNTIME_WHEEL = 'endstone_cinterforge_runtime-0.1.0-py3-none-any.whl'


def _runtime_digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def _runtime_copy_file(source, destination):
    if not source.is_file() or source.is_symlink():
        raise RuntimeError('Missing or linked authored input: ' + str(source))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _runtime_candidate_inputs(root, package, deploy, *, materialize=False):
    """Shared exact input closure for Build and read-only dependency checks."""
    inputs = {"producer": _runtime_digest(Path(__file__))}
    def record(source, key):
        if not source.is_file() or source.is_symlink():
            raise RuntimeError('Missing or linked runtime input: ' + str(source))
        inputs[key] = _runtime_digest(source)

    def authored_key(source):
        # Source and generated Builds are separate roots. Keep the manifest
        # independent of the checkout and Builds locations.
        return 'ServerSource/' + source.relative_to(_SERVER_ROOT).as_posix()

    def add(source, destination, *, key=None):
        record(source, key if key is not None else authored_key(source))
        if materialize:
            _runtime_copy_file(source, destination)
    for name in ('cinterforge_runtime.py', 'pyproject.toml'):
        add(RUNTIME_SOURCE / name, package / name)
    for name in ('cinterforge_display.py', 'terminal_mount.py'):
        add(_SERVER_ROOT / 'ServerSDK/Bedrock/Display' / name, package / name)
    # The host runtime is a separate RuntimeEnv process, not imported by Endstone's Python.
    host = deploy / 'host-runtime'
    add(RUNTIME_SOURCE / 'display_host.py', host / 'display_host.py')
    add(RUNTIME_SOURCE / 'if_runtime.py', host / 'if_runtime.py')
    add(_SERVER_ROOT / 'ServerSDK/Bedrock/Display/CinterForgeBedrockMap.py', host / 'CinterForgeBedrockMap.py')
    add(_SERVER_ROOT / 'ServerSDK/Common/InteractiveFiction/if_titles.json', host / 'if_titles.json')
    # The pinned interpreter is Server-owned; the retired WebApp checkout is not a build input.
    from cf.ifserver.engine.build_layout import if_browser_code_root
    zmachine = if_browser_code_root(_SERVER_ROOT) / 'Libs/ZMachine'
    script, sources = runpy.run_path(str(RUNTIME_SOURCE / 'if_runtime.py'))['bundle_zmachine'](zmachine)
    if materialize:
        (host / 'zmachine.js').write_text(script, encoding='utf-8')
    for source in sources:
        record(source, 'ZMachine/' + source.relative_to(zmachine).as_posix())
    add(zmachine / 'LICENSE', host / 'ZMachine-LICENSE', key='ZMachine/LICENSE')
    add(RUNTIME_SOURCE / 'prepare.py', deploy / 'prepare.py')
    add(_SERVER_ROOT / 'ServerSDK/Bedrock/Display/terminal_mount.py', deploy / 'terminal_mount.py')
    bds_source = _SERVER_ROOT / 'ServerSDK/Bedrock/CinterForgeBedrockAccess.py'
    add(bds_source, deploy / 'CinterForgeBedrockAccess.py')
    bds = runpy.run_path(str(bds_source))
    # All native pack inputs belong to this invocation's sealed ServerSDK Build.
    for relative, member in bds['authored_essentials_sources'](
            bds_source.parent, _builds(_SERVER_ROOT),
            server_sdk=root/'ServerSDK/Build/ServerSDK').items():
        if materialize:
            _runtime_copy_file(member, deploy / relative)
        inputs['Essentials/' + relative] = _runtime_digest(member)
    add(RUNTIME_SOURCE / 'DEPLOY.md', deploy / 'README.md')
    # Pins are read from the existing owner, never duplicated or relaxed.
    provider_source = _SERVER_ROOT / 'ServerSDK/Bedrock/Display/provider.py'
    provider = runpy.run_path(str(provider_source))
    # Validate the exact copied pack set before candidate reuse or sealing.
    if materialize:
        bds['validate_essentials_dependencies'](deploy)
    record(provider_source, authored_key(provider_source))
    return inputs, provider, bds


def _require_current_server_sdk(root, *, staged):
    from cf.build_cinterforge.runtime import server_sdk
    sdk = root / 'ServerSDK'
    files = (server_sdk.verified_stage(sdk) if staged else
             server_sdk.members(sdk / 'Build/ServerSDK'))
    authored = server_sdk.members(_SERVER_ROOT / 'ServerSDK')
    manifest = {'schema': server_sdk.SCHEMA, 'files': {
        name: hashlib.sha256(data).hexdigest() for name, data in authored.items()}}
    if ('Manifest.json' in authored or 'Manifest.json' not in files or
            json.loads(files['Manifest.json']) != manifest or
            {name: data for name, data in files.items() if name != 'Manifest.json'} != authored):
        raise RuntimeError('ServerSDK differs from authored source')


def _require_current_runtime_candidate(root, *, staged=True):
    """Verify content AND current source, not merely two matching old ZIPs."""
    _require_current_server_sdk(root, staged=staged)
    output = root / ('CinterForgeRuntime-' + RUNTIME_VERSION + '.zip')
    inputs, _, _ = _runtime_candidate_inputs(root, root, root)
    if not output.is_file() or output.is_symlink():
        raise RuntimeError('Missing or linked Server Bedrock hosting Build')
    manifest = _verify_runtime_candidate(output)
    if manifest.get('inputs') != inputs:
        raise RuntimeError('Stale Server Bedrock hosting Build')
    if staged:
        candidate = root / 'Staged' / RUNTIME_VERSION / output.name
        if not candidate.is_file() or candidate.is_symlink():
            raise RuntimeError('Missing or linked Server Bedrock hosting Stage')
        _verify_runtime_candidate(candidate)
        if _runtime_digest(candidate) != _runtime_digest(output):
            raise RuntimeError('Server Bedrock hosting Stage differs from Build')
        return candidate
    return output


def verify_hosting_status():
    """Public read-only owner boundary for local consumers."""
    candidate = _require_current_runtime_candidate(cinterforgeServerBuildsRootPath())
    print('[Server hosting] CURRENT: ' + _runtime_digest(candidate) + ' ' + str(candidate), flush=True)
    return candidate



def _stage_runtime_candidate(root):
    """Stage the exact verified hosting Build; leave current output untouched."""
    output = _require_current_runtime_candidate(root, staged=False)
    staged = root / 'Staged' / RUNTIME_VERSION / output.name
    if any(path.is_symlink() for path in (staged, *staged.parents)):
        raise RuntimeError('Linked Server Bedrock hosting Stage: ' + str(staged))
    if not staged.is_file() or _runtime_digest(staged) != _runtime_digest(output):
        staged.parent.mkdir(parents=True, exist_ok=True)
        with generated_scratch(prefix='stage-', dir=staged.parent) as tmp:
            candidate = Path(tmp) / output.name
            shutil.copy2(output, candidate)
            _verify_runtime_candidate(candidate)
            candidate.replace(staged)
    return _require_current_runtime_candidate(root)


def prepare_hosting(target, *, offline=False):
    """Owner dependency preparation for a consumer's ordinary Setup.

    Reconcile only the platform-neutral SDK and hosting candidate, not the
    unrelated RuntimeEnv/CinterEnv, IF producer, tests or publication.
    A consumer's Build/Stage/Start still verifies without preparing inputs.
    """
    from cf.build_cinterforge.runtime import server_sdk
    root = cinterforgeServerBuildsRootPath()
    root.mkdir(parents=True, exist_ok=True)
    if not offline:
        _endstone_provider()['setup'](cinterforgeBuildsRootPath(), target)
    server_sdk.main('build', root=root / 'ServerSDK')
    server_sdk.main('stage', root=root / 'ServerSDK')
    try:
        _require_current_runtime_candidate(root, staged=False)
    except (RuntimeError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print('[Server hosting] Preparing generated Build: ' + str(error), flush=True)
        _build_runtime_candidate(root, None)
    return _stage_runtime_candidate(root)


def _build_runtime_candidate(root, log):
    _require_current_server_sdk(root, staged=False)
    with generated_scratch(prefix='build-', dir=root) as tmp:
        scratch = Path(tmp)
        package, deploy = scratch / 'package', scratch / 'deployment'
        package.mkdir(); deploy.mkdir()
        inputs, provider, bds = _runtime_candidate_inputs(root, package, deploy, materialize=True)
        output = root / ('CinterForgeRuntime-' + RUNTIME_VERSION + '.zip')
        if any(path.is_symlink() for path in (output, *output.parents)):
            raise RuntimeError('Linked Server Bedrock hosting Build: ' + str(output))
        if output.is_file():
            try:
                _verify_runtime_candidate(output)
                with zipfile.ZipFile(output) as existing:
                    old_manifest = json.loads(existing.read('manifest.json'))
                if old_manifest.get('inputs') == inputs:
                    message = f'[Cinter build] Reusing verified Endstone deployment candidate: {output}'
                    print(message, flush=True)
                    if log is not None:
                        log.write(message + '\n'); log.flush()
                    return
            except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile):
                pass
        env = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch), PIP_NO_CACHE_DIR='1', PYTHONDONTWRITEBYTECODE='1')
        command = [sys.executable, '-B', '-m', 'pip', 'wheel', '--no-build-isolation', '--no-deps', '--no-index', '--wheel-dir', str(deploy), str(package)]
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as proc:
            for line in proc.stdout:
                print(line, end='', flush=True)
                if log is not None:
                    log.write(line); log.flush()
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, command)
        if not (deploy / RUNTIME_WHEEL).is_file():
            raise RuntimeError('Expected Runtime wheel was not built')
        manifest = {'schema':'cinterforge.runtime.deployment.v1','version':RUNTIME_VERSION,'endstone':provider['ENDSTONE'],'bds':bds['BDS_ARCHIVE_VERSION'],'mediaplayer':provider['MEDIAPLAYER'], 'endweave':provider['ENDWEAVE'], 'sdk':'0.1.0', 'inputs':inputs,
                    'provider_pins':{'endstone_and_mediaplayer':provider['PINS'],'endweave':provider['ENDWEAVE_PINS'],'sdk_archive':provider['SDK'],'bds_archive_sha256':bds['BDS_ARCHIVE_SHA256']},
                    'files':{p.relative_to(deploy).as_posix():_runtime_digest(p) for p in sorted(deploy.rglob('*')) if p.is_file()}}
        (deploy / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True)+'\n', encoding='utf-8')
        output = root / ('CinterForgeRuntime-' + RUNTIME_VERSION + '.zip')
        candidate = scratch / output.name
        with zipfile.ZipFile(candidate, 'w', zipfile.ZIP_DEFLATED) as archive:
            for p in sorted(deploy.rglob('*')):
                if p.is_file(): archive.write(p, p.relative_to(deploy).as_posix())
        _verify_runtime_candidate(candidate)
        candidate.replace(output)


def _verify_runtime_candidate(path):
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        files = manifest['files']
        if manifest['schema'] != 'cinterforge.runtime.deployment.v1' or manifest['version'] != RUNTIME_VERSION:
            raise RuntimeError('Wrong Runtime manifest')
        if len(archive.namelist()) != len(set(archive.namelist())) or set(archive.namelist()) != set(files) | {'manifest.json'}:
            raise RuntimeError('Runtime package member mismatch')
        if RUNTIME_WHEEL not in files or 'prepare.py' not in files or 'bedrock_status_bridge/manifest.json' not in files or 'bedrock_terminal_resources/manifest.json' not in files or 'bedrock_testgrounds/manifest.json' not in files:
            raise RuntimeError('Required Runtime deployment inputs missing')
        for name, sha in files.items():
            member = PurePosixPath(name)
            if member.is_absolute() or '..' in member.parts or '\\' in name or ':' in name:
                raise RuntimeError('Unsafe Runtime archive member: '+name)
            if hashlib.sha256(archive.read(name)).hexdigest() != sha:
                raise RuntimeError('Runtime member SHA mismatch: '+name)
    return manifest


def _environment_bases(platform, log):
    """Acquire the selected pinned interpreter archives during Setup only."""
    builds = cinterforgeBuildsRootPath()
    builds.mkdir(parents=True, exist_ok=True)
    producer = _SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py'
    if not producer.is_file():
        raise RuntimeError('Missing ServerSDK portable Python producer: ' + str(producer))
    api = runpy.run_path(str(producer))
    for name in ('archive_spec', 'acquire_archive'):
        if not callable(api.get(name)):
            raise RuntimeError('ServerSDK environment producer lacks ' + name + '')
    if platform not in ('mac', 'linux', 'win', 'all'):
        raise ValueError('Unsupported Server platform: ' + platform)
    targets = tuple(target for target in (('mac', 'arm64'), ('linux', 'x64'), ('win', 'x64')) if platform in ('all', target[0]))
    records = []
    for system, arch in targets:
        spec = api['archive_spec'](builds, system, arch)
        path = spec['path']
        print(f'[Cinter setup] Acquiring {system}/{arch}', flush=True)
        log.write(f'Acquiring {system}/{arch}\n'); log.flush()
        if path.is_symlink():
            raise RuntimeError('Linked interpreter archive: ' + str(path))
        api['acquire_archive'](builds, system, arch)
        if path.is_symlink():
            raise RuntimeError('Linked interpreter archive: ' + str(path))
        status = 'missing'
        if path.is_file():
            if _runtime_digest(path) != spec['sha256']:
                raise RuntimeError('Interpreter archive SHA-256 mismatch: ' + str(path))
            status = 'verified-archive'
        if status != 'verified-archive':
            raise RuntimeError('Interpreter acquisition incomplete: ' + str(path))
        records.append({**spec, 'path': str(path), 'status': status,
                        'profiles': ['CinterEnv', 'RuntimeEnv']})
    return {'scope': 'interpreter archives only', 'producer_sha256': _runtime_digest(producer),
            'targets': records, 'complete_environments_built': False,
            'native_acceptance': False}


# Runtime's Python dependency roots, drawn from the existing Server requirements:
# Card/UCI and Zoomify imports, document/SVG services, and the existing JS engine.
# This is the Python acquisition subset, NOT the complete runtime/native closure.
_RUNTIME_REQUIREMENTS = frozenset({
    'pillow', 'requests', 'piexif', 'openpyxl', 'numpy', 'scipy',
    'pygltflib', 'pytesseract', 'cairosvg', 'pypdf', 'mini-racer',
    'aiohttp', 'bcrypt', 'pyjwt', 'cryptography',
})


def _runtime_requirements_text(requirements, *, inform=False):
    roots = _RUNTIME_REQUIREMENTS | ({"networkx", "playwright", "mistune"} if inform else set())
    import re
    selected = {}
    for line in requirements.splitlines():
        match = re.match(r'^([A-Za-z0-9_.-]+)\s*(?:[=<>!~;#]|$)', line.strip())
        if not match:
            continue
        name = re.sub(r'[-_.]+', '-', match.group(1)).lower()
        if name in roots:
            if name in selected:
                raise RuntimeError('Runtime requirement must be reconciled with existing platform markers: ' + name)
            selected[name] = line
    missing = roots - selected.keys()
    if missing:
        raise RuntimeError('Missing Server requirements for RuntimeEnv: ' + ', '.join(sorted(missing)))
    return '\n'.join(selected[name] for name in sorted(selected)) + '\n'


def _wheel_inventory(directory):
    result = {}
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or path.suffix != '.whl':
            raise RuntimeError('Unexpected dependency wheelhouse member: ' + str(path))
        result[path.name] = _runtime_digest(path)
    if not result:
        raise RuntimeError('Empty dependency wheelhouse: ' + str(directory))
    return result


def _selected_environment_targets(selection):
    return [(system, arch) for system, arch in (('mac', 'arm64'), ('linux', 'x64'), ('win', 'x64'))
            if selection in ('all', system)]


# Match the actual llama.cpp CMake options in the pinned 0.3.19 source.
# Do not discover Homebrew OpenSSL or specialize to the producer's CPU.
# Do not let FindOpenMP add the entire managed toolchain include directory
# to Apple SDK compilation. Its non-SDK headers (notably UUID headers) can
# shadow system headers pulled in by Accelerate. Metal and Accelerate remain
# enabled by their existing upstream defaults; other wheels are unaffected.
_MAC_LLAMA_CMAKE_ARGS = '-DLLAMA_OPENSSL=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF'
# Exact upstream CPU release, not an alternate version or a third-party build.
_WIN_LLAMA_WHEEL = 'llama_cpp_python-0.3.19-cp311-cp311-win_amd64.whl'
_WIN_LLAMA_URL = 'https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.19/' + _WIN_LLAMA_WHEEL
_WIN_LLAMA_SHA256 = '6ac5093812742a5b7c6836a7507404be6c143b60aa1281644039256abbbfd12a'


def _windows_llama_release(requirements, target):
    if (_mac_llama_requirement(requirements) != 'llama-cpp-python==0.3.19' or
            target['arch'] != 'x64' or not target['python'].startswith('3.11.')):
        raise RuntimeError('No verified Windows llama.cpp release wheel for the authored pin/ABI')
    return {'filename': _WIN_LLAMA_WHEEL, 'url': _WIN_LLAMA_URL, 'sha256': _WIN_LLAMA_SHA256}


def _acquire_windows_llama(work, release, report):
    directory = work / 'upstream-wheels'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / release['filename']
    if path.is_file() and not path.is_symlink() and _runtime_digest(path) == release['sha256']:
        report('[Cinter setup] Reusing verified upstream Windows llama.cpp wheel')
        return path
    _remove_environment_tree(path)
    with _environment_scratch(directory, report, prefix='wheel-download-', label='Windows llama.cpp acquisition') as scratch:
        attempt = scratch / path.name
        report('[Cinter setup] Acquiring exact upstream Windows llama.cpp CPU wheel: ' + release['url'])
        download_https(release['url'], attempt, timeout=600)
        if _runtime_digest(attempt) != release['sha256']:
            raise RuntimeError('Windows llama.cpp upstream SHA-256 mismatch')
        attempt.replace(path)
    return path


def _windows_recovery_links(work, scratch, requirements):
    # Previous partial wheelhouses are caches, NOT acquisition receipts. Let
    # target pip resolve the entire authored requirement set before sealing.
    links = []
    for attempt in sorted(work.glob('resolve-*'), key=lambda p: p.name):
        if attempt == scratch or attempt.is_symlink() or not attempt.is_dir():
            continue
        req = attempt / 'requirements.txt'
        if not req.is_file() or req.is_symlink() or req.read_text(encoding='utf-8') != requirements:
            continue
        links.extend(p for p in attempt.iterdir() if p.name.lower() == 'cinterenv' and p.is_dir() and not p.is_symlink()
                     and any(w.is_file() and not w.is_symlink() for w in p.glob('*.whl')))
    # Pip's own built-wheel cache persists even if an old resolver deleted its
    # scratch. Only use completed regular wheel files as local candidates.
    cache = work / 'pip-cache/wheels'
    if cache.is_dir() and not cache.is_symlink():
        links.extend(sorted({p.parent for p in cache.rglob('*.whl') if p.is_file() and not p.is_symlink()
                             and not any(q.is_symlink() for q in p.parents if q != work.parent and q.is_relative_to(work))}))
    return links



# The Dec 28 extraction change affects disposal only, not archive bytes, extraction
# validation or dependency resolution. Retain the original provenance in verified receipts.
_PORTABLE_CLEANUP_COMPATIBILITY = ('ae85f4e0d1c87b5f795bf964ebc2614ade3b78ec0f833e31e650828ca5e911d7',
                                   'b51ab538c957901ed078cee350f9a239dbe9e038fddf3018fbc5a59988b8e201')


def _wheel_inputs_match(recorded, current):
    if not isinstance(recorded, dict) or not isinstance(current, dict):
        return False
    if recorded == current:
        return True
    if (recorded.get('producer_sha256'), current.get('producer_sha256')) != _PORTABLE_CLEANUP_COMPATIBILITY:
        return False
    return dict(recorded, producer_sha256=current['producer_sha256']) == current


def _environment_inputs(target, producer, requirements):
    inputs = {'source_sha256': target['sha256'],
              'producer_sha256': _runtime_digest(producer),
              'requirements_sha256': hashlib.sha256(requirements.encode()).hexdigest(),
              'runtime_requirements_sha256': hashlib.sha256(_runtime_requirements_text(requirements).encode()).hexdigest(),
              'platform': target['platform'], 'arch': target['arch'], 'python': target['python']}
    if target['platform'] == 'mac':
        inputs['llama_cpp_cmake_args'] = _MAC_LLAMA_CMAKE_ARGS
    if target['platform'] == 'win':
        inputs['llama_cpp_upstream_wheel'] = _windows_llama_release(requirements, target)
    return inputs


def _mac_llama_requirement(requirements):
    import re
    # The authored requirement is authoritative; never select another version.
    matches = [line.strip() for line in requirements.splitlines()
               if re.fullmatch(r'llama-cpp-python==[0-9.]+', line.strip())]
    if len(matches) != 1:
        raise RuntimeError('Mac llama.cpp wheel production requires one exact authored version pin')
    return matches[0]


# Linux native Cairo is acquired from the existing signed Debian AMD64 toolchain
# image, never from a second VM or by rebuilding DevTools. The Linux system ABI
# (glibc and its loader) remains a host prerequisite, not a redistributable copy.
_LINUX_CAIRO_ABI = frozenset({'libc.so.6', 'libm.so.6', 'libdl.so.2', 'libpthread.so.0',
                              'librt.so.1', 'ld-linux-x86-64.so.2'})


def _collect_linux_cairo(destination, collector_sha256):
    """Run in the actual Linux AMD64 producer; copy SONAMEs and package notices."""
    import hashlib, json, os, platform, re, shutil, subprocess
    from pathlib import Path
    if platform.system() != 'Linux' or platform.machine() not in ('x86_64', 'AMD64'):
        raise RuntimeError('Cairo acquisition requires Linux x86-64')
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=False)
    libraries = root / 'lib'; libraries.mkdir()
    notices = root / 'licenses'; notices.mkdir()
    cairo = Path('/usr/lib/x86_64-linux-gnu/libcairo.so.2')
    if not cairo.is_file():
        raise RuntimeError('Missing Debian libcairo2 in the Linux producer; restore compatible published DevTools')
    env = dict(os.environ, LC_ALL='C')
    for key in ('LD_LIBRARY_PATH', 'LD_PRELOAD', 'LD_AUDIT'):
        env.pop(key, None)
    def run(*args):
        return subprocess.check_output(args, text=True, env=env, stderr=subprocess.STDOUT).strip()
    core = {'libc.so.6', 'libm.so.6', 'libdl.so.2', 'libpthread.so.0', 'librt.so.1', 'ld-linux-x86-64.so.2'}
    paths = {'libcairo.so.2': cairo}
    for line in run('ldd', str(cairo)).splitlines():
        line = line.strip()
        if not line or line.startswith('linux-vdso.so.1'):
            continue
        if 'not found' in line:
            raise RuntimeError('Unresolved native Cairo dependency: ' + line)
        match = re.fullmatch(r'(\S+) => (/\S+) \(0x[0-9a-fA-F]+\)', line)
        if match:
            name, path = match.groups()
            if name in core:
                continue
            if not re.fullmatch(r'lib[A-Za-z0-9_.+\-]+\.so(?:\.[A-Za-z0-9_.+\-]+)?', name):
                raise RuntimeError('Unexpected Cairo SONAME: ' + name)
            paths[name] = Path(path)
        elif not (line.startswith('/') and Path(line.split()[0]).name in core):
            raise RuntimeError('Unexpected ldd output: ' + line)
    packages = {}
    for name, path in sorted(paths.items()):
        actual = path.resolve(strict=True)
        if not actual.is_file() or not actual.is_relative_to('/usr/lib/x86_64-linux-gnu'):
            raise RuntimeError('Cairo dependency is outside Debian AMD64 library root: ' + str(actual))
        # Resolve installed package ownership, not just the loader's current
        # alias. A stale SONAME symlink may still point at a previous package
        # version; only copy a file in the current package's checksum inventory.
        owner = None
        for candidate in dict.fromkeys((str(actual), str(actual).removeprefix('/usr'),
                                        str(path), '/usr/lib/x86_64-linux-gnu/' + name)):
            try:
                lines = run('dpkg-query', '-S', candidate).splitlines()
            except subprocess.CalledProcessError:
                continue
            if len(lines) == 1 and lines[0].partition(': ')[2] == candidate:
                owner = lines[0].partition(': ')[0]
                break
        if not owner or not re.fullmatch(r'[a-z0-9+.-]+(?::amd64)?', owner):
            raise RuntimeError('Cairo library lacks an attributable Debian package: ' + str(actual))
        checksums = Path(run('dpkg-query', '--control-path', owner, 'md5sums')).read_text().splitlines()
        candidates = []
        for entry in checksums:
            digest, relative = entry.split(maxsplit=1)
            installed = Path('/') / relative
            if installed.name != name and not installed.name.startswith(name + '.'):
                continue
            if installed.is_symlink() or not installed.is_file() or not installed.resolve().is_relative_to('/usr/lib/x86_64-linux-gnu'):
                continue
            with installed.open('rb') as stream:
                if hashlib.file_digest(stream, 'md5').hexdigest() != digest:
                    continue
            soname = run('readelf', '-d', str(installed))
            if re.search(r'\(SONAME\).*\[' + re.escape(name) + r'\]', soname):
                candidates.append(installed)
        if len(candidates) != 1:
            raise RuntimeError('No unique verified installed package file for ' + name + ' (' + owner + ')')
        actual = candidates[0]
        version, architecture = run('dpkg-query', '-W', '-f=${Version} ${Architecture}', owner).split()
        if architecture != 'amd64':
            raise RuntimeError('Unexpected native Cairo package architecture: ' + owner)
        package = owner.split(':')[0]
        notice = (Path('/usr/share/doc') / package / 'copyright').resolve(strict=True)
        if not notice.is_file() or not notice.is_relative_to('/usr/share/doc'):
            raise RuntimeError('Missing package notice: ' + owner)
        shutil.copy2(actual, libraries / name)
        shutil.copy2(notice, notices / (package + '.copyright'))
        packages[name] = {'package': owner, 'version': version}
    # Confirm the copied closure before sealing it, including any dependencies
    # introduced by a newer installed package behind an old SONAME symlink.
    linked = subprocess.check_output(['ldd', str(libraries / 'libcairo.so.2')],
                                     text=True, env=dict(env, LD_LIBRARY_PATH=str(libraries)))
    resolved = set()
    for line in linked.splitlines():
        if 'not found' in line:
            raise RuntimeError('Unresolved copied Cairo dependency: ' + line)
        match = re.fullmatch(r'(\S+) => (/.+?) \(0x[0-9a-fA-F]+\)', line.strip())
        if match and match.group(1) not in core:
            name, location = match.groups()
            if name not in packages or Path(location).resolve() != (libraries / name).resolve():
                raise RuntimeError('Copied Cairo dependency escaped closure: ' + line)
            resolved.add(name)
    if resolved != set(packages) - {'libcairo.so.2'}:
        raise RuntimeError('Copied Cairo dependency inventory differs from target closure')
    inventory = {}
    for path in sorted(root.rglob('*')):
        if path.is_file():
            with path.open('rb') as stream:
                inventory[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
    receipt = {'schema': 'cinterforge.linux-cairo.v1', 'platform': 'linux', 'arch': 'x64',
               'packages': packages, 'files': inventory, 'collector_sha256': collector_sha256,
               'glibc': run('getconf', 'GNU_LIBC_VERSION')}
    (root / 'receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print('Linux Cairo: copied', len(packages), 'native libraries with Debian package notices', flush=True)


def _linux_cairo_receipt(root):
    """Verify exact Setup native files before they enter either profile."""
    import inspect, re
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError('Missing Linux native Cairo acquisition; run ./Cinter setup linux')
    receipt_path = root / 'receipt.json'
    if receipt_path.is_symlink() or not receipt_path.is_file():
        raise RuntimeError('Missing Linux Cairo receipt; run ./Cinter setup linux')
    data = json.loads(receipt_path.read_text(encoding='utf-8'))
    if (data.get('schema'), data.get('platform'), data.get('arch')) != ('cinterforge.linux-cairo.v1', 'linux', 'x64'):
        raise RuntimeError('Invalid Linux Cairo receipt')
    expected = hashlib.sha256(inspect.getsource(_collect_linux_cairo).encode()).hexdigest()
    if data.get('collector_sha256') != expected:
        raise RuntimeError('Linux Cairo acquisition recipe changed; rerun Setup')
    inventory = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise RuntimeError('Unsafe native Cairo member: ' + str(path))
        if path.is_file() and path != receipt_path:
            relative = path.relative_to(root).as_posix()
            if not re.fullmatch(r'(?:lib/lib[A-Za-z0-9_.+\-]+\.so(?:\.[A-Za-z0-9_.+\-]+)?|licenses/[a-z0-9+.-]+\.copyright)', relative):
                raise RuntimeError('Unexpected native Cairo member: ' + relative)
            inventory[relative] = _runtime_digest(path)
    if inventory != data['files'] or 'lib/libcairo.so.2' not in inventory:
        raise RuntimeError('Linux Cairo native inventory mismatch; rerun Setup')
    libraries = {name.removeprefix('lib/') for name in inventory if name.startswith('lib/')}
    if libraries != set(data['packages']) or libraries & _LINUX_CAIRO_ABI:
        raise RuntimeError('Invalid Linux Cairo package closure')
    for package in data['packages'].values():
        if 'licenses/' + package['package'].split(':')[0] + '.copyright' not in inventory or not package['version']:
            raise RuntimeError('Missing Linux Cairo package provenance')
    return data


def _environment_diagnostic(system, name):
    folder = application_root() / 'Logs/CinterForgeServer/Environments' / system
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _provision_linux_cairo(work, log, cross=None):
    import inspect
    destination = work / 'native-cairo'
    collector = inspect.getsource(_collect_linux_cairo)
    collector_sha256 = hashlib.sha256(collector.encode()).hexdigest()
    try:
        data = _linux_cairo_receipt(destination)
        message = '[Cinter setup] Linux native Cairo cache verified'
    except (OSError, ValueError, KeyError, RuntimeError):
        with _environment_scratch(work, print, prefix='cairo-', label='Linux Cairo acquisition') as temporary:
            candidate = temporary / 'native-cairo'
            if cross:
                code = collector + '\nimport sys\n_collect_linux_cairo(sys.argv[1], sys.argv[2])'
                result = cross.execute(['python3', '-B', '-I', '-c', code, cross.path(candidate), collector_sha256],
                                       cwd=work, timeout=300, network=False, stream_output=True,
                                       diagnostic_log=_environment_diagnostic('linux', 'native-cairo-acquisition.log'))
                if result.returncode:
                    raise RuntimeError('Linux Cairo acquisition failed: ' + result.stdout[-2000:])
            else:
                _collect_linux_cairo(candidate, collector_sha256)
            data = _linux_cairo_receipt(candidate)
            if destination.is_symlink():
                raise RuntimeError('Unsafe Linux Cairo destination')
            _replace_environment_directory(candidate, destination)
        message = '[Cinter setup] Linux native Cairo acquired and verified'
    print(message, flush=True); log.write(message + '\n'); log.flush()
    return data


_WINDOWS_CAIRO_PACKAGE = 'mingw-w64-ucrt-x86_64-cairo'
_WINDOWS_CAIRO_RECEIPT = 'native/cairo/receipt.json'


def _windows_cairo_receipt(root):
    """Validate the acquired redistributable UCRT64 package closure."""
    import re, struct
    receipt = root / 'receipt.json'
    if root.is_symlink() or receipt.is_symlink() or not receipt.is_file():
        raise RuntimeError('Missing Windows Cairo acquisition; run ./Cinter setup win')
    data = json.loads(receipt.read_text(encoding='utf-8'))
    if (data.get('schema'), data.get('platform'), data.get('arch')) != ('cinterforge.windows-cairo.v1', 'win', 'x64'):
        raise RuntimeError('Invalid Windows Cairo receipt')
    packages = data['packages']
    if _WINDOWS_CAIRO_PACKAGE not in packages or not re.fullmatch(r'[0-9a-f]{64}', data['repository_sha256']):
        raise RuntimeError('Missing Windows Cairo package provenance')
    for name, item in packages.items():
        if (not name.startswith('mingw-w64-ucrt-x86_64-') or not item['version'] or
                not re.fullmatch(r'[0-9a-f]{64}', item['sha256']) or
                not re.fullmatch(r'[A-Za-z0-9._+~@%-]+\.pkg\.tar\.(?:zst|xz|gz)', item['filename'])):
            raise RuntimeError('Invalid Windows Cairo package provenance: ' + name)
    files = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise RuntimeError('Unsafe Windows Cairo member: ' + str(path))
        if not path.is_file() or path == receipt:
            continue
        rel = path.relative_to(root).as_posix()
        if path.name == '.DS_Store' and rel not in data['files']:
            continue
        if re.fullmatch(r'[A-Za-z0-9_.+-]+\.dll', rel, re.I):
            with path.open('rb') as f:
                header = f.read(64)
                if len(header) != 64 or header[:2] != b'MZ':
                    raise RuntimeError('Windows Cairo dependency is not PE: ' + rel)
                f.seek(struct.unpack_from('<I', header, 60)[0])
                if f.read(6) != b'PE\0\0\x64\x86':
                    raise RuntimeError('Windows Cairo dependency is not AMD64: ' + rel)
        elif not rel.startswith('native/cairo/licenses/'):
            raise RuntimeError('Unexpected Windows Cairo member: ' + rel)
        files[rel] = _runtime_digest(path)
    if (files != data['files'] or 'libcairo-2.dll' not in files or
            not any(name.startswith('native/cairo/licenses/cairo/') for name in files) or
            len({name.casefold() for name in files}) != len(files)):
        raise RuntimeError('Windows Cairo native inventory mismatch; rerun Setup')
    return data


def _provision_windows_cairo(work, log, cross=None):
    """Acquire official prebuilt UCRT64 packages using Terminal's existing MSYS2 resolver.

    Only the DLLs and upstream notices are installed; never install a second
    Python or mutate the shared compiler installation. Retain exact packages.
    """
    builds = cinterforgeBuildsRootPath()
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    destination = work / 'native-windows-cairo'
    try:
        data = _windows_cairo_receipt(destination)
    except (OSError, ValueError, KeyError, RuntimeError):
        sys.path.insert(0, str(terminal))
        try:
            from host.windows import windows_msys2_cross as msys
            cache = work / 'native-windows-cairo-downloads'
            with _environment_scratch(work, print, prefix='win-cairo-', label='Windows Cairo acquisition') as temporary:
                # First use an already retained official UCRT64 catalog only if
                # all of its required exact package archives are locally present.
                shared = application_root() / 'Toolchains/Windows/Downloads/UCRT64'
                database = shared / 'ucrt64.db.tar.zst'
                def catalog(path):
                    if cross:
                        return msys._repo_packages(path, cross=cross, builds=builds)
                    # Native Windows ships libarchive tar.exe with zstd support.
                    tree = temporary / ('catalog-' + str(time.time_ns())); tree.mkdir()
                    subprocess.run(['tar.exe', '-xf', str(path), '-C', str(tree)], check=True, timeout=120)
                    tar = tree.with_suffix('.tar')
                    with tarfile.open(tar, 'w') as archive:
                        for desc in sorted(tree.glob('*/desc')):
                            if desc.is_file() and not desc.is_symlink():
                                archive.add(desc, arcname=desc.relative_to(tree).as_posix())
                    return msys._read_repository_tar(tar)
                def resolve(path):
                    packages = catalog(path)
                    names = msys._resolve(packages, roots=(_WINDOWS_CAIRO_PACKAGE,))
                    return {name: packages[name] for name in names}
                selected = None
                if database.is_file() and database.with_name(database.name + '.json').is_file():
                    try:
                        msys._fetch(msys.UCRT_URL + 'ucrt64.db.tar.zst', database)
                        options = resolve(database)
                        if all((shared / item['filename']).is_file() and
                               _runtime_digest(shared / item['filename']) == item['sha256'] for item in options.values()):
                            selected = options
                    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, tarfile.TarError):
                        pass
                if selected is None:
                    # Refresh a single catalog, rather than accumulating dated snapshots.
                    database = msys._fetch(msys.UCRT_URL + 'ucrt64.db.tar.zst', temporary / 'ucrt64.db.tar.zst')
                    selected = resolve(database)
                archives = []
                for name, item in selected.items():
                    existing = shared / item['filename']
                    if existing.is_file() and _runtime_digest(existing) == item['sha256']:
                        archives.append(existing)
                    else:
                        archives.append(msys._fetch(msys.UCRT_URL + item['filename'], cache / item['filename'], sha256=item['sha256']))
                unpacked = temporary / 'packages'; unpacked.mkdir()
                if cross:
                    msys._unpack_ucrt(cross, builds, unpacked, archives)
                else:
                    for archive in archives:
                        subprocess.run(['tar.exe', '-xf', str(archive), '-C', str(unpacked)], check=True, timeout=300)
                candidate = temporary / 'native-windows-cairo'; candidate.mkdir()
                # Keep the dependency closure from the official package index,
                # not a guessed list of individual DLLs. Python's executable
                # directory is an ordinary Windows DLL search location.
                for dll in sorted((unpacked / 'ucrt64/bin').glob('*.dll')):
                    if dll.is_symlink() or not dll.is_file():
                        raise RuntimeError('Unsafe Windows Cairo package DLL: ' + str(dll))
                    shutil.copy2(dll, candidate / dll.name)
                notices = unpacked / 'ucrt64/share/licenses'
                for notice in sorted(notices.rglob('*')):
                    if notice.is_symlink() or not (notice.is_dir() or notice.is_file()):
                        raise RuntimeError('Unsafe Windows Cairo package notice: ' + str(notice))
                    if notice.is_file() and notice.name != '.DS_Store':
                        dest = candidate / 'native/cairo/licenses' / notice.relative_to(notices)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(notice, dest)
                data = {'schema': 'cinterforge.windows-cairo.v1', 'platform': 'win', 'arch': 'x64',
                        'repository_sha256': _runtime_digest(database),
                        'packages': {name: {key: item[key] for key in ('filename', 'version', 'sha256')}
                                     for name, item in selected.items()},
                        'files': {path.relative_to(candidate).as_posix(): _runtime_digest(path)
                                  for path in candidate.rglob('*') if path.is_file()}}
                (candidate / 'receipt.json').write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')
                data = _windows_cairo_receipt(candidate)
                if destination.is_symlink():
                    raise RuntimeError('Unsafe Windows Cairo destination')
                _replace_environment_directory(candidate, destination)
        finally:
            sys.path.remove(str(terminal))
    message = '[Cinter setup] Windows native Cairo package closure verified'
    print(message, flush=True); log.write(message + '\n'); log.flush()
    return data


def _install_windows_cairo(source, python, data):
    """Add only verified package members beside the portable CPython executable."""
    members = dict(data['files'])
    # The Mac filesystem may be case-sensitive while the target is not.
    existing = {path.name.casefold(): path.name for path in python.iterdir()}
    for name, digest in members.items():
        if '/' not in name and existing.get(name.casefold(), name) != name:
            raise RuntimeError('Windows Cairo case-insensitive member collision: ' + name)
        src = source / name
        dest = python / name
        if src.is_symlink() or _runtime_digest(src) != digest:
            raise RuntimeError('Windows Cairo source changed: ' + name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() or (dest.exists() and (not dest.is_file() or _runtime_digest(dest) != digest)):
            raise RuntimeError('Windows Cairo member collides with installed Python: ' + name)
        if not dest.exists():
            shutil.copy2(src, dest)
    dest = python / 'native/cairo/receipt.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() or dest.is_symlink():
        raise RuntimeError('Windows Cairo receipt collides with installed Python')
    dest.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def _exercise_windows_cairo(python_root, bundled_libffi_sha256=None):
    """Run real CairoSVG before inspecting where Windows actually loaded Cairo."""
    import ctypes, hashlib, io, json
    from pathlib import Path
    import cairosvg
    from PIL import Image
    root = Path(python_root).resolve()
    receipt = json.loads((root / 'native/cairo/receipt.json').read_text(encoding='utf-8'))
    png = cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8" fill="#123456"/></svg>')
    with Image.open(io.BytesIO(png)) as image:
        if image.size != (8, 8) or image.convert('RGB').getpixel((4, 4)) != (18, 52, 86):
            raise RuntimeError('Bundled Windows Cairo rendered incorrect output')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = ctypes.c_void_p
    kernel.GetModuleFileNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    kernel.GetModuleFileNameW.restype = ctypes.c_uint32
    for name in receipt['files']:
        if '/' in name or not name.lower().endswith('.dll'):
            continue
        handle = kernel.GetModuleHandleW(name)
        if not handle:
            if name == 'libcairo-2.dll':
                raise RuntimeError('Bundled Windows Cairo DLL was not loaded')
            continue
        buffer = ctypes.create_unicode_buffer(32768)
        count = kernel.GetModuleFileNameW(handle, buffer, len(buffer))
        if not count or count >= len(buffer):
            raise RuntimeError('Cannot resolve loaded Windows Cairo DLL: ' + name)
        loaded = Path(buffer.value).resolve()
        if loaded == (root / name).resolve():
            continue
        # CPython's _ctypes can load its own bundled libffi before Cairo.
        # Windows reuses the loaded module by basename. Accept only this
        # exact second path, bound to the already verified staged manifest.
        if (name == 'libffi-8.dll' and bundled_libffi_sha256 and
                loaded == (root / 'DLLs/libffi-8.dll').resolve()):
            with loaded.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() == bundled_libffi_sha256:
                    print('Windows Cairo shares verified CPython DLLs/libffi-8.dll', flush=True)
                    continue
        raise RuntimeError('Windows Cairo DLL escaped bundled libraries: ' + name + ': ' + buffer.value)
    print('Bundled Windows Cairo: real SVG raster and relocated DLL resolution PASS', flush=True)


def _exercise_linux_cairo(python_root):
    """Execute actual SVG rendering and reject a system Cairo fallback."""
    import io, json, os, re, subprocess
    from pathlib import Path
    root = Path(python_root).resolve() / 'native/cairo'
    receipt = json.loads((root / 'receipt.json').read_text(encoding='utf-8'))
    library = root / 'lib'
    if os.environ.get('LD_LIBRARY_PATH') != str(library):
        raise RuntimeError('Linux Cairo requires the relocated native library search path')
    linked = subprocess.check_output(['ldd', str(library / 'libcairo.so.2')], text=True)
    for name in receipt['packages']:
        if name == 'libcairo.so.2':
            continue
        match = re.search(r'^\s*' + re.escape(name) + r' => (/.+?) \(0x[0-9a-fA-F]+\)\s*$', linked, re.MULTILINE)
        if not match or Path(match.group(1)).resolve() != (library / name).resolve():
            raise RuntimeError('Cairo dependency escaped bundled libraries: ' + name)
    import cairosvg
    from PIL import Image
    png = cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8" fill="#123456"/></svg>')
    with Image.open(io.BytesIO(png)) as image:
        if image.size != (8, 8) or image.convert('RGB').getpixel((4, 4)) != (18, 52, 86):
            raise RuntimeError('Bundled Cairo rendered incorrect output')
    maps = Path('/proc/self/maps').read_text().splitlines()
    loaded = {Path(line.split(maxsplit=5)[5]).resolve() for line in maps
              if len(line.split(maxsplit=5)) == 6 and line.split(maxsplit=5)[5].startswith('/')}
    if (library / 'libcairo.so.2').resolve() not in loaded:
        raise RuntimeError('SVG renderer did not load bundled Cairo')
    for name in receipt['packages']:
        expected = (library / name).resolve()
        if expected not in loaded:
            raise RuntimeError('SVG renderer did not load bundled dependency: ' + name)
        if any((path.name == name or path.name.startswith(name + '.')) and path != expected for path in loaded):
            raise RuntimeError('SVG renderer also loaded an external dependency: ' + name)
    print('Bundled Linux Cairo: real SVG raster and relocated library resolution PASS', flush=True)


# macOS maintainer Setup uses the existing Server Homebrew dependency policy.
# Only verified copies enter the archives; consumer machines need no Homebrew.
def _mac_cairo_dependencies(path, *, executable=False):
    output = subprocess.check_output(['/usr/bin/otool', '-L', str(path)], text=True)
    if executable:
        return [line.strip().split(' (', 1)[0] for line in output.splitlines()[1:] if line.strip()]
    identity = subprocess.check_output(['/usr/bin/otool', '-D', str(path)], text=True).splitlines()
    if len(identity) != 2:
        raise RuntimeError('Expected one ARM64 dylib identity: ' + str(path))
    deps = [line.strip().split(' (', 1)[0] for line in output.splitlines()[1:] if line.strip()]
    if not deps or deps[0] != identity[1].strip():
        raise RuntimeError('Unexpected dylib load commands: ' + str(path))
    return deps[1:]


def _mac_cairo_runpaths(path, executable_dir=None):
    """Read LC_RPATH entries in load-command order (not install IDs)."""
    import re
    output = subprocess.check_output(['/usr/bin/otool', '-l', str(path)], text=True)
    result = []
    for command in re.split(r'^Load command \d+\s*$', output, flags=re.MULTILINE)[1:]:
        if not re.search(r'^\s*cmd LC_RPATH\s*$', command, re.MULTILINE):
            continue
        match = re.search(r'^\s*path (.+?) \(offset \d+\)\s*$', command, re.MULTILINE)
        if not match:
            raise RuntimeError('Malformed LC_RPATH in Mac Cairo dependency: ' + str(path))
        value = match.group(1)
        if value == '@loader_path':
            result.append(path.parent)
        elif value.startswith('@loader_path/'):
            result.append(path.parent / value[len('@loader_path/'):])
        elif executable_dir is not None and value == '@executable_path':
            result.append(executable_dir)
        elif executable_dir is not None and value.startswith('@executable_path/'):
            result.append(executable_dir / value[len('@executable_path/'):])
        elif value.startswith('/'):
            result.append(Path(value))
        # Executable-relative or other dynamic roots cannot be inferred from
        # the standalone dylib graph; never guess from an unrelated brew keg.
    return tuple(dict.fromkeys(result))


def _resolve_mac_cairo_dependency(dep, loader, runpaths, executable_dir=None):
    if dep.startswith('@loader_path/'):
        candidates = [loader.parent / dep[len('@loader_path/'):]]
    elif dep.startswith('@rpath/'):
        candidates = [root / dep[len('@rpath/'):] for root in runpaths]
    elif executable_dir is not None and dep.startswith('@executable_path/'):
        candidates = [executable_dir / dep[len('@executable_path/'):]]
    elif dep.startswith('/'):
        candidates = [Path(dep)]
    else:
        candidates = []
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise RuntimeError('Unresolved Mac Cairo dependency: ' + dep +
                       ' (loader: ' + str(loader) + '; searched: ' +
                       ', '.join(map(str, candidates)) + ')')


def _recover_mac_leptonica_notice(keg, destination):
    """Read the exact installed formula's verified upstream release, not HEAD.

    Homebrew's keg can omit the project-prefixed license.  Never substitute a
    generic BSD text or a license from a different version of Leptonica.
    """
    import re
    version = re.fullmatch(r'(\d+\.\d+\.\d+)(?:_\d+)?', keg.name)
    recipe = keg / '.brew/leptonica.rb'
    if not version or recipe.is_symlink() or not recipe.is_file():
        raise RuntimeError('Cannot recover Leptonica notice: missing exact installed formula provenance: ' + str(recipe))
    release = version.group(1)
    expected_url = ('https://github.com/DanBloomberg/leptonica/releases/download/' +
                    release + '/leptonica-' + release + '.tar.gz')
    match = re.search(r'^\s*url "([^"\n]+)"\s*\n\s*sha256 "([0-9a-f]{64})"',
                      recipe.read_text(encoding='utf-8'), re.MULTILINE)
    if not match or match.group(1) != expected_url:
        raise RuntimeError('Cannot recover Leptonica notice: installed formula release URL/SHA-256 mismatch: ' + str(recipe))
    # Scratch stays inside the existing Builds-owned native acquisition.
    destination.parent.mkdir(parents=True, exist_ok=True)
    with generated_scratch(prefix='leptonica-notice-', dir=destination.parent) as scratch:
        source = Path(scratch) / 'release.tar.gz'
        print('[Cinter setup] Recovering Leptonica notice from verified release ' + release, flush=True)
        retrieve_https(expected_url, source)
        if _runtime_digest(source) != match.group(2):
            raise RuntimeError('Leptonica source archive SHA-256 mismatch')
        with tarfile.open(source, 'r:gz') as archive:
            name = 'leptonica-' + release + '/leptonica-license.txt'
            members = [member for member in archive if member.name == name]
            if len(members) != 1 or not members[0].isfile() or not 0 < members[0].size <= 1024 * 1024:
                raise RuntimeError('Missing or unsafe Leptonica release license: ' + name)
            with archive.extractfile(members[0]) as notice:
                content = notice.read()
            if not content.strip():
                raise RuntimeError('Empty Leptonica release license')
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / 'leptonica-license.txt'
        target.write_bytes(content)
        # Record the exact recipe and source digest with the copied notice.
        (destination / 'source.json').write_text(json.dumps({
            'url': expected_url, 'sha256': match.group(2),
            'installed_formula_sha256': _runtime_digest(recipe), 'member': name,
        }, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return target


def _acquire_mac_glib_source_notices(keg, destination):
    """Collect GLib's SPDX notices from the exact installed formula release.

    Modern GLib's COPYING is a symlink into LICENSES. Read regular archive
    members directly, never extract symlinks or substitute a generic license.
    """
    import re
    version = re.fullmatch(r'(\d+\.\d+)\.(\d+)(?:_\d+)?', keg.name)
    recipe = keg / '.brew/glib.rb'
    if not version or recipe.is_symlink() or not recipe.is_file():
        raise RuntimeError('Missing exact installed GLib formula provenance: ' + str(recipe))
    series = version.group(1)
    release = series + '.' + version.group(2)
    expected_url = ('https://download.gnome.org/sources/glib/' + series +
                    '/glib-' + release + '.tar.xz')
    match = re.search(r'^\s*url "([^"\n]+)"\s*\n\s*sha256 "([0-9a-f]{64})"',
                      recipe.read_text(encoding='utf-8'), re.MULTILINE)
    if not match or match.group(1) != expected_url:
        raise RuntimeError('Installed GLib formula release URL/SHA-256 mismatch: ' + str(recipe))
    destination.parent.mkdir(parents=True, exist_ok=True)
    contents = {}
    archive_root = 'glib-' + release
    required = 'LICENSES/LGPL-2.1-or-later.txt'
    with generated_scratch(prefix='glib-notices-', dir=destination.parent) as scratch:
        source = Path(scratch) / 'release.tar.xz'
        print('[Cinter setup] Acquiring GLib notices from verified release ' + release, flush=True)
        retrieve_https(expected_url, source)
        if _runtime_digest(source) != match.group(2):
            raise RuntimeError('GLib source archive SHA-256 mismatch')
        with tarfile.open(source, 'r:xz') as archive:
            for member in archive:
                parts = PurePosixPath(member.name).parts
                if (len(parts) != 3 or parts[:2] != (archive_root, 'LICENSES') or
                        not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+\-]*\.txt', parts[2])):
                    continue
                relative = '/'.join(parts[1:])
                if (relative in contents or not member.isfile() or
                        not 0 < member.size <= 1024 * 1024):
                    raise RuntimeError('Duplicate, missing or unsafe GLib notice: ' + member.name)
                with archive.extractfile(member) as notice:
                    content = notice.read()
                if not content.strip():
                    raise RuntimeError('Empty GLib source notice: ' + member.name)
                contents[relative] = content
        if required not in contents:
            raise RuntimeError('Missing GLib release license: ' + archive_root + '/' + required)
        targets = []
        for relative, content in sorted(contents.items()):
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            targets.append(target)
        (destination / 'source.json').write_text(json.dumps({
            'url': expected_url, 'sha256': match.group(2),
            'installed_formula_sha256': _runtime_digest(recipe),
            'members': {archive_root + '/' + name: hashlib.sha256(content).hexdigest()
                        for name, content in sorted(contents.items())},
        }, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return targets


def _collect_mac_cairo(destination, *, ocr=False, graphviz=False):
    """Collect the existing Homebrew-native dependency closure for a Server tool."""
    import re
    if ocr and graphviz:
        raise ValueError('Select exactly one native dependency closure')
    label = 'Mac Graphviz' if graphviz else 'Mac OCR' if ocr else 'Mac Cairo'
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
        raise RuntimeError(label + ' acquisition requires native macOS ARM64')
    brew = shutil.which('brew') or '/opt/homebrew/bin/brew'
    if not Path(brew).is_file():
        raise RuntimeError(label + ' Setup requires the existing Server maintainer Homebrew installation')
    def run(*args):
        return subprocess.check_output(args, text=True).strip()
    cellar = Path(run(brew, '--cellar')).resolve()
    formula_name = 'graphviz' if graphviz else 'tesseract' if ocr else 'cairo'
    source_name = 'bin/dot' if graphviz else 'bin/tesseract' if ocr else 'lib/libcairo.2.dylib'
    prefix = Path(run(brew, '--prefix', formula_name))
    source = prefix / source_name
    if not source.is_file():
        # Same unattended, no-cleanup formula acquisition as legacy Server Setup.
        env = dict(os.environ, HOMEBREW_NO_INSTALL_CLEANUP='1', HOMEBREW_NO_AUTO_UPDATE='1', NONINTERACTIVE='1', CI='1')
        subprocess.run([brew, 'install', formula_name], env=env, check=True)
        prefix = Path(run(brew, '--prefix', formula_name))
        source = prefix / source_name
    lib = destination / 'lib'; lib.mkdir(parents=True)
    licenses = destination / 'licenses'; licenses.mkdir()
    copied = {}; packages = {}; edges = {}; notices = {}; destinations = {}; executables = set()
    executable_dir = source.resolve(strict=True).parent if ocr or graphviz else None
    def acquire(path, name, inherited_runpaths=(), *, executable=False, language=False, plugin=False):
        if not (executable or language) and not re.fullmatch(r'lib[A-Za-z0-9_.+\-]+\.dylib', name):
            raise RuntimeError('Unexpected ' + label + ' library name: ' + name)
        real = path.resolve(strict=True)
        if graphviz and not executable and real.parent.name == 'graphviz':
            plugin = True
        if not real.is_relative_to(cellar) or not real.is_file():
            raise RuntimeError(label + ' dependency outside Homebrew Cellar: ' + str(real))
        if name in copied:
            if copied[name] != real:
                raise RuntimeError('Conflicting ' + label + ' library name: ' + name)
            return
        if not language and run('/usr/bin/lipo', '-archs', str(real)) != 'arm64':
            raise RuntimeError(label + ' dependency is not thin ARM64: ' + str(real))
        formula, version, *_ = real.relative_to(cellar).parts
        keg = cellar / formula / version
        copied[name] = real
        packages[name] = {'formula': formula, 'version': version, 'source_sha256': _runtime_digest(real)}
        if (formula, version) not in notices:
            notice_dir = licenses / formula / version
            found = []
            for item in sorted(keg.rglob('*')):
                if (item.is_file() and not item.is_symlink() and
                    (item.name.upper().startswith(('LICENSE', 'LICENCE', 'COPYING', 'COPYRIGHT', 'NOTICE')) or
                     item.name.casefold() == 'leptonica-license.txt' and formula == 'leptonica' or
                     graphviz and formula == 'glib' and item.parent.name == 'LICENSES' and
                     re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+\-]*\.txt', item.name))):
                    relative = item.relative_to(keg)
                    target = notice_dir / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
                    found.append(target.relative_to(destination).as_posix())
            if graphviz and formula == 'glib':
                # A stray copyright notice is not the GLib license. Modern
                # kegs may omit the entire LICENSES directory (COPYING is a
                # symlink upstream). Acquire the exact source notices then.
                primary = {'COPYING', 'LGPL-2.1-or-later.txt'}
                if not any(Path(name).name in primary and
                           (destination / name).read_bytes().strip() for name in found):
                    targets = _acquire_mac_glib_source_notices(keg, notice_dir)
                    found.extend(target.relative_to(destination).as_posix() for target in targets)
            if not found and ocr and formula == 'leptonica':
                target = _recover_mac_leptonica_notice(keg, notice_dir)
                found.append(target.relative_to(destination).as_posix())
            if not found:
                raise RuntimeError('Missing redistribution notices for ' + label + ' formula: ' + formula + ' (keg: ' + str(keg) + ')')
            notices[formula, version] = found
        target = (destination / ('bin' if graphviz else 'libexec') / name if executable else
                  destination / 'tessdata' / name if language else
                  lib / 'graphviz' / name if plugin else lib / name)
        destinations[name] = target
        if executable:
            executables.add(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(real, target)
        target.chmod(0o644 if language else 0o755)
        if language:
            return
        edges[name] = []
        own_runpaths = _mac_cairo_runpaths(real, executable_dir) if ocr or graphviz else _mac_cairo_runpaths(real)
        runpaths = tuple(dict.fromkeys((*own_runpaths, *inherited_runpaths)))
        dependencies = _mac_cairo_dependencies(real, executable=True) if executable else _mac_cairo_dependencies(real)
        for dep in dependencies:
            if dep.startswith(('/usr/lib/', '/System/Library/')):
                continue
            dep_path = _resolve_mac_cairo_dependency(dep, real, runpaths, executable_dir)
            acquire(dep_path, dep_path.name, runpaths)
            edges[name].append((dep, dep_path.name))
    if graphviz:
        for name in ('dot', 'neato'):
            acquire(prefix / 'bin' / name, name, executable=True)
        plugins = sorted((prefix / 'lib/graphviz').glob('libgvplugin*.dylib'))
        if not plugins:
            raise RuntimeError('Missing native Graphviz plugins: ' + str(prefix / 'lib/graphviz'))
        for plugin in plugins:
            acquire(plugin, plugin.name, plugin=True)
    elif ocr:
        acquire(source, 'tesseract', executable=True)
        for name in ('eng.traineddata', 'osd.traineddata', 'configs/tsv'):
            acquire(prefix / 'share/tessdata' / name, name, language=True)
        bindir = destination / 'bin'; bindir.mkdir()
        wrapper = bindir / 'tesseract'
        wrapper.write_bytes(_MAC_OCR_WRAPPER)
        wrapper.chmod(0o755)
    else:
        acquire(source, 'libcairo.2.dylib')
    for name, dependencies in edges.items():
        executable = name in executables
        target = destinations[name]
        command = ['/usr/bin/install_name_tool']
        if not executable:
            command += ['-id', '@loader_path/' + target.name]
        for old, new in dependencies:
            relative = os.path.relpath(destinations[new], target.parent)
            command += ['-change', old, '@loader_path/' + relative]
        if graphviz:
            # All non-system edges have been resolved to copied files. Remove
            # the original Homebrew search paths as well as rewriting loads.
            runpaths = [value for value in _mac_macho_load_commands(target)['rpaths']
                        if value.startswith('/') and not value.startswith(('/usr/lib/', '/System/Library/'))]
            if runpaths:
                _mac_macho_load_commands(target, remove_rpaths=runpaths)
        if len(command) > 1:
            subprocess.run(command + [str(target)], check=True, capture_output=True, text=True)
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(target)], check=True, capture_output=True, text=True)
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(target)], check=True, capture_output=True, text=True)
        relocated = _mac_cairo_dependencies(target, executable=True) if executable else _mac_cairo_dependencies(target)
        for dep in relocated:
            if dep.startswith(('/usr/lib/', '/System/Library/')):
                continue
            if not dep.startswith('@loader_path/'):
                raise RuntimeError('Mac native dependency escaped bundle: ' + dep)
            resolved = (target.parent / dep.removeprefix('@loader_path/')).resolve()
            if resolved not in {path.resolve() for path in destinations.values()} or not resolved.is_file():
                raise RuntimeError('Mac native dependency escaped bundle: ' + dep)
    if graphviz:
        env = dict(os.environ, GVBINDIR=str(lib / 'graphviz'))
        for key in ('DYLD_LIBRARY_PATH', 'DYLD_FALLBACK_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES'):
            env.pop(key, None)
        subprocess.run([str(destination / 'bin/dot'), '-c'], env=env, check=True)
        _probe_mac_graphviz(destination)
    data = {'schema': 'cinterforge.mac-graphviz.v1' if graphviz else 'cinterforge.mac-ocr.v1' if ocr else 'cinterforge.mac-cairo.v1', 'platform': 'mac', 'arch': 'arm64',
            'packages': packages, 'files': {p.relative_to(destination).as_posix(): _runtime_digest(p)
                                          for p in sorted(destination.rglob('*')) if p.is_file()}}
    (destination / 'receipt.json').write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def _probe_mac_graphviz(root):
    """Exercise the actual relocated native graph/layout/render engines."""
    root = Path(root)
    env = dict(os.environ, GVBINDIR=str(root / 'lib/graphviz'))
    for key in ('DYLD_LIBRARY_PATH', 'DYLD_FALLBACK_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES'):
        env.pop(key, None)
    graph = b'digraph { a -> b }\n'
    for tool, fmt, marker in (('dot', 'svg', b'<svg'), ('dot', 'plain', b'graph '),
                              ('dot', 'png', b'\x89PNG\r\n\x1a\n'), ('neato', 'svg', b'<svg')):
        result = subprocess.run([str(root / 'bin' / tool), '-T' + fmt], input=graph,
                                env=env, capture_output=True)
        if result.returncode or marker not in result.stdout:
            raise RuntimeError(f'Mac Graphviz {tool} -T{fmt} failed ({result.returncode}): {result.stderr!r}')


def _mac_cairo_receipt(root, *, ocr=False):
    import re
    receipt = root / 'receipt.json'
    if root.is_symlink() or receipt.is_symlink() or not receipt.is_file():
        raise RuntimeError('Missing Mac OCR acquisition; run ./Cinter setup mac' if ocr else
                           'Missing Mac Cairo acquisition; run ./Cinter setup mac')
    data = json.loads(receipt.read_text(encoding='utf-8'))
    schema = 'cinterforge.mac-ocr.v1' if ocr else 'cinterforge.mac-cairo.v1'
    if (data.get('schema'), data.get('platform'), data.get('arch')) != (schema, 'mac', 'arm64'):
        raise RuntimeError('Invalid Mac Cairo receipt')
    inventory = {}
    for p in sorted(root.rglob('*')):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise RuntimeError('Unsafe Mac Cairo member: ' + str(p))
        if p.is_file() and p != receipt:
            name = p.relative_to(root).as_posix()
            if not (re.fullmatch(r'lib/lib[A-Za-z0-9_.+\-]+\.dylib', name) or name.startswith('licenses/') or
                    (ocr and name in ('bin/tesseract', 'libexec/tesseract', 'tessdata/eng.traineddata',
                                      'tessdata/osd.traineddata', 'tessdata/configs/tsv'))):
                raise RuntimeError('Unexpected Mac Cairo member: ' + name)
            inventory[name] = _runtime_digest(p)
    required = {'bin/tesseract', 'libexec/tesseract', 'tessdata/eng.traineddata',
                'tessdata/osd.traineddata', 'tessdata/configs/tsv'} if ocr else {'lib/libcairo.2.dylib'}
    if inventory != data['files'] or not required <= inventory.keys():
        raise RuntimeError('Mac OCR native inventory mismatch; rerun Setup' if ocr else 'Mac Cairo native inventory mismatch; rerun Setup')
    if ocr and ((root / 'bin/tesseract').read_bytes() != _MAC_OCR_WRAPPER or
                any((root / name).stat().st_mode & 0o777 != 0o755 for name in ('bin/tesseract', 'libexec/tesseract'))):
        raise RuntimeError('Invalid Mac OCR executable or wrapper')
    packages = {name.removeprefix('lib/') for name in inventory if name.startswith('lib/')}
    if ocr:
        packages.update(('tesseract', 'eng.traineddata', 'osd.traineddata', 'configs/tsv'))
    if packages != set(data['packages']):
        raise RuntimeError('Invalid Mac Cairo library closure')
    for package in data['packages'].values():
        if not package['formula'] or not package['version'] or not any(
            name.startswith('licenses/' + package['formula'] + '/' + package['version'] + '/') for name in inventory):
            raise RuntimeError('Missing Mac Cairo package provenance')
    return data


_MAC_OCR_WRAPPER = b'''#!/bin/sh
set -eu
unset CDPATH
root=$(cd -P -- "${0%/*}/.." && pwd -P)
unset DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH DYLD_INSERT_LIBRARIES DYLD_FRAMEWORK_PATH DYLD_FALLBACK_FRAMEWORK_PATH
export TESSDATA_PREFIX="$root/tessdata"
exec "$root/libexec/tesseract" "$@"
'''


def _provision_mac_cairo(work, log, *, ocr=False):
    label = 'OCR' if ocr else 'Cairo'
    directory = 'native-ocr' if ocr else 'native-cairo'
    destination = work / directory
    try:
        data = _mac_cairo_receipt(destination, ocr=ocr)
        message = f'[Cinter setup] Mac native {label} cache verified'
    except (OSError, ValueError, KeyError, RuntimeError):
        if destination.is_symlink():
            raise RuntimeError('Unsafe Mac Cairo destination')
        with _environment_scratch(work, print, prefix=directory + '-', label='Mac ' + label + ' acquisition') as temporary:
            candidate = temporary / directory
            _collect_mac_cairo(candidate, ocr=ocr)
            data = _mac_cairo_receipt(candidate, ocr=ocr)
            _replace_environment_directory(candidate, destination)
        message = f'[Cinter setup] Mac native {label} acquired and verified'
    print(message, flush=True); log.write(message + '\n'); log.flush()
    return data


def _exercise_mac_cairo(python_root):
    import ctypes, io, json, os
    from pathlib import Path
    lib = Path(python_root).resolve() / 'native/cairo/lib'
    receipt = json.loads((lib.parent / 'receipt.json').read_text())
    if os.environ.get('DYLD_LIBRARY_PATH') != str(lib):
        raise RuntimeError('Mac Cairo requires the relocated native library search path')
    import cairosvg
    from PIL import Image
    png = cairosvg.svg2png(bytestring=b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8" fill="#123456"/></svg>')
    with Image.open(io.BytesIO(png)) as image:
        if image.size != (8, 8) or image.convert('RGB').getpixel((4, 4)) != (18, 52, 86):
            raise RuntimeError('Bundled Mac Cairo rendered incorrect output')
    dyld = ctypes.CDLL(None)
    dyld._dyld_image_count.restype = ctypes.c_uint32
    dyld._dyld_get_image_name.argtypes = [ctypes.c_uint32]
    dyld._dyld_get_image_name.restype = ctypes.c_char_p
    loaded = {Path(os.fsdecode(dyld._dyld_get_image_name(i))).resolve()
              for i in range(dyld._dyld_image_count()) if dyld._dyld_get_image_name(i)}
    for name in receipt['packages']:
        if (lib / name).resolve() not in loaded:
            raise RuntimeError('SVG renderer did not load bundled Mac dependency: ' + name)
        if any(p.name == name and p != (lib / name).resolve() for p in loaded):
            raise RuntimeError('SVG renderer also loaded external Mac dependency: ' + name)
    print('Bundled Mac Cairo: real SVG raster and relocated library resolution PASS', flush=True)


def _exercise_mac_ocr(python_root):
    import shutil, pytesseract
    from pathlib import Path
    from PIL import Image, ImageDraw, ImageFont
    root = Path(python_root).resolve() / 'native/ocr'
    executable = shutil.which('tesseract')
    if not executable or Path(executable).resolve() != root / 'bin/tesseract':
        raise RuntimeError('OCR executable escapes relocated environment: ' + str(executable))
    image = Image.new('RGB', (640, 120), 'white')
    draw = ImageDraw.Draw(image)
    draw.text((20, 20), 'CINTER FORGE', font=ImageFont.load_default(size=64), fill='black')
    result = pytesseract.image_to_string(image, lang='eng', config='--psm 7', timeout=30)
    if ' '.join(result.upper().split()) != 'CINTER FORGE':
        raise RuntimeError('Bundled Tesseract OCR returned unexpected text: ' + repr(result))
    rows = pytesseract.image_to_data(image, lang='eng', config='--psm 7',
                                    output_type=pytesseract.Output.DICT, timeout=30)
    positions = [i for i, word in enumerate(rows['text']) if word.strip()]
    words = ' '.join(rows['text'][i].upper() for i in positions)
    if words != 'CINTER FORGE' or any(
            not (0 <= rows['left'][i] < image.width and 0 <= rows['top'][i] < image.height and
                 0 < rows['width'][i] <= image.width - rows['left'][i] and
                 0 < rows['height'][i] <= image.height - rows['top'][i]) for i in positions):
        raise RuntimeError('Bundled Tesseract TSV returned unexpected words or geometry: ' + repr(words))
    print('Bundled Mac Tesseract: real English OCR and TSV PASS', flush=True)


def _wheel_python_command(prefix, args, system, *, mac_llama=False):
    command = [*prefix, '-B', '-I', '-m', *args]
    if system == 'linux' and args[0] == 'pip':
        # The existing Debian AMD64 toolchain provides GCC/G++; do not
        # inherit the portable CPython build compiler for native wheels.
        command = ['env', 'CC=gcc', 'CXX=g++', *command]
    if mac_llama:
        if system != 'mac' or args[0] != 'pip':
            raise RuntimeError('Mac llama.cpp compiler policy is only for the Mac pip build')
        command = ['env', 'CMAKE_ARGS=' + _MAC_LLAMA_CMAKE_ARGS, *command]
    return command


@contextmanager
def _environment_scratch(work, report, *, prefix, label, fixed_name=False):
    """Dispose of producer work on success and failure; preserve the primary error.

    Acceptance uses one fixed workspace per target/profile. A directory left
    by a forcibly interrupted run is an explicit error, not another copy.
    """
    if fixed_name:
        scratch = work / prefix
        try:
            scratch.mkdir()
        except FileExistsError as exc:
            raise RuntimeError(f'{label}: workspace already exists: {scratch}; '
                               'stop any active Test and remove the abandoned workspace before rerunning') from exc
    else:
        scratch = Path(tempfile.mkdtemp(prefix=prefix, dir=work))
    try:
        yield scratch
    finally:
        original_error = sys.exc_info()[1]
        try:
            _remove_environment_tree(scratch)
        except OSError as cleanup_error:
            message = f'{label} cleanup also failed at {scratch}: {cleanup_error}'
            report(message)
            if original_error is not None:
                original_error.add_note(message)
            else:
                raise


def _replace_environment_directory(source, destination):
    """Promote verified generated output with one bounded, recoverable rollback path."""
    retired = destination.with_name(destination.name + '-retired')
    if destination.is_symlink() or retired.is_symlink():
        raise RuntimeError('Unsafe environment destination: ' + str(destination))
    # Recover an interrupted promotion, or clear its already-obsolete rollback.
    # Never create a timestamped previous-version directory.
    if retired.exists():
        if not destination.exists():
            retired.replace(destination)
        else:
            _remove_environment_tree(retired)
    if destination.exists():
        destination.replace(retired)
    try:
        source.replace(destination)
    except BaseException:
        if retired.exists():
            retired.replace(destination)
        raise
    _remove_environment_tree(retired)


def _retained_inventory(root, *, ignore_finder_metadata=False):
    """Exact regular-file inventory; no links or implicit cache trust."""
    result = {}
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError('Missing or linked retained tree: ' + str(root))
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise RuntimeError('Unsafe retained member: ' + str(path))
        if path.is_file():
            if ignore_finder_metadata and path.name == '.DS_Store':
                continue
            result[path.relative_to(root).as_posix()] = {
                'sha256': _runtime_digest(path), 'size': path.stat().st_size,
                'mode': path.stat().st_mode & 0o777}
    if not result:
        raise RuntimeError('Empty retained tree: ' + str(root))
    return result


def _retained_difference(actual, expected, *, windows_paths=False):
    # A Windows target uses case-insensitive paths even when sealed on a
    # Linux guest. A Mac extraction can preserve a different directory case.
    # Permit that spelling difference only for a one-to-one inventory with
    # identical bytes, sizes and (where supported) modes. Never collapse two
    # file members into one or accept extra, missing or changed data.
    def indexed(files):
        result = {}
        for name, entry in files.items():
            key = name.casefold() if windows_paths else name
            if key in result:
                raise RuntimeError('Ambiguous retained file names: ' + result[key][0] + ' and ' + name)
            result[key] = (name, entry)
        return result
    actual, expected = indexed(actual), indexed(expected)
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    fields = ('sha256', 'size') if os.name == 'nt' else ('sha256', 'size', 'mode')
    different = []
    for key in sorted(actual.keys() & expected.keys()):
        name, entry = actual[key]
        wanted = expected[key][1]
        for field in fields:
            if entry[field] != wanted[field]:
                different.append(f'{name} {field}: expected {wanted[field]}, got {entry[field]}')
    if not (missing or extra or different):
        return ''
    return (f'missing={len(missing)} {[expected[k][0] for k in missing[:8]]}; '
            f'extra={len(extra)} {[actual[k][0] for k in extra[:8]]}; '
            f'changed fields={len(different)} {different[:8]}')


def _retained_matches(actual, expected, *, windows_paths=False):
    return not _retained_difference(actual, expected, windows_paths=windows_paths)


def _retained_tree(work, label, identity, destination, report, *, produce=None, expected_files=None, windows_paths=False):
    """Checkpoint successful expensive phases, with exact input and byte checks.

    Never reuse a partial tree. Discard invalid attempts; only an atomically
    sealed checkpoint can be restored into a fresh work tree.
    """
    # Finder may create metadata on host-mounted extraction trees at any time.
    # Exclude only ordinary .DS_Store files outside the verified payload; all
    # archived members, links and unrelated extras remain subject to checks.
    clean_archive = expected_files is not None and not any(
        PurePosixPath(name).name == '.DS_Store' for name in expected_files)
    # Installed Python work trees, like the sealed ZIP, exclude ordinary
    # Finder metadata. Old installed-Python receipts may list those files.
    # The inventory still rejects links and other nonregular members.
    installed_python = expected_files is None and label in (
        'CinterEnv-installed-python', 'RuntimeEnv-installed-python')
    def inventory(root):
        return _retained_inventory(root, ignore_finder_metadata=clean_archive or installed_python)
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    parent = work / 'Retained' / label
    parent.mkdir(parents=True, exist_ok=True)
    cache = parent / key
    if cache.exists() or cache.is_symlink():
        try:
            if cache.is_symlink() or (cache / 'receipt.json').is_symlink():
                raise RuntimeError('Linked retained checkpoint')
            saved = json.loads((cache / 'receipt.json').read_text(encoding='utf-8'))
            if saved['identity'] != identity:
                raise RuntimeError('Retained checkpoint input identity differs from receipt')
            saved_files = saved['files']
            if installed_python:
                saved_files = {name: entry for name, entry in saved_files.items()
                               if PurePosixPath(name).name != '.DS_Store'}
            actual = inventory(cache / 'payload')
            if actual != saved_files:
                difference = _retained_difference(actual, saved_files)
                raise RuntimeError('Retained checkpoint differs from receipt: ' + (difference or 'record metadata changed'))
            if expected_files is not None:
                difference = _retained_difference(saved_files, expected_files, windows_paths=windows_paths)
                if difference:
                    raise RuntimeError('Retained checkpoint differs from expected files: ' + difference)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            _remove_environment_tree(cache)
            report(f'Retained checkpoint rejected and removed ({exc}): {cache}')
        else:
            shutil.copytree(cache / 'payload', destination)
            report(f'Reusing verified retained {label}: {cache}')
            return True
    if produce is None:
        return False
    produce()
    actual = inventory(destination)
    if expected_files is not None:
        difference = _retained_difference(actual, expected_files, windows_paths=windows_paths)
        if difference:
            raise RuntimeError('Retained extracted bytes differ from verified archive manifest: ' + difference)
    with _environment_scratch(parent, report, prefix=key + '-pending-', label='Retained checkpoint') as attempt:
        shutil.copytree(destination, attempt / 'payload')
        _write_environment_json(attempt / 'receipt.json', {'identity': identity,
                               'files': inventory(attempt / 'payload')})
        attempt.replace(cache)
    report(f'Retained verified {label}: {cache}')
    return True


def _target_scratch_command(command, cross, scratch, system):
    """Explicit guest temp paths on the mounted Builds tree, not container /tmp."""
    scratch = scratch / 'tmp'
    scratch.mkdir(parents=True, exist_ok=True)
    guest = cross.path(scratch)
    target = 'Z:' + guest.replace('/', '\\') if system == 'win' else guest
    return ['env', 'TMPDIR=' + guest, 'TMP=' + target, 'TEMP=' + target, *command]


# The existing Mac font payload is derived from this exact previously acquired
# owner wheel (see Drop 29). Acquire the wheel alone, not Matplotlib or its deps.
_RUNTIME_FONT_REQUIREMENT = 'matplotlib==3.11.2'


def _runtime_only_work(system, arch):
    return cinterforgeServerBuildsRootPath() / 'Intermediates/Environments' / system / arch / 'RuntimeEnvOnly'


def _runtime_only_inputs(target, producer, requirements):
    inputs = {'source_sha256': target['sha256'], 'producer_sha256': _runtime_digest(producer),
              'runtime_requirements_sha256': hashlib.sha256(_runtime_requirements_text(requirements, inform=True).encode()).hexdigest(),
              'platform': target['platform'], 'arch': target['arch'], 'python': target['python'],
              'profile': 'RuntimeEnv'}
    if target['platform'] == 'mac':
        inputs['font_requirement'] = _RUNTIME_FONT_REQUIREMENT
    return inputs


def _runtime_only_inventory_matches(work, data):
    return (_wheel_inventory(work / 'RuntimeEnv') == data['wheels']['RuntimeEnv'] and
            (data['inputs']['platform'] != 'mac' or
             _wheel_inventory(work / 'FontSource') == data['font_wheels']))


def _legacy_runtime_wheels(native_work, inputs):
    # Existing combined Setup receipts are a verified cache seed, not a
    # prerequisite. Do not inspect or resolve the complete AI wheelhouse.
    try:
        old = json.loads((native_work / 'python-wheels.json').read_text(encoding='utf-8'))
        if old['schema'] != 'cinterforge.python-wheel-acquisition.v1':
            return None
        if any(old['inputs'].get(k) != v for k, v in inputs.items() if k not in ('profile', 'font_requirement')):
            return None
        if _wheel_inventory(native_work / 'RuntimeEnv') != old['wheels']['RuntimeEnv']:
            return None
        return old
    except (OSError, ValueError, KeyError, RuntimeError):
        return None


def _provision_python_wheels(base_report, log, *, runtime_only=False):
    """Resolve actual target Python wheels with the existing native/AMD64 runners.

    Use the full authored requirements on that target, then resolve the runtime
    subset offline from exactly those wheels. The existing developer venv and
    Terminal runtime are not changed. A wheel acquisition receipt is never a
    full environment or a native acceptance receipt.
    """
    builds = cinterforgeBuildsRootPath()
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    producer = _SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py'
    api = runpy.run_path(str(producer))
    requirements = (_SERVER_ROOT / 'requirements.txt').read_text(encoding='utf-8')
    runtime_requirements = _runtime_requirements_text(requirements, inform=runtime_only)
    root = cinterforgeServerBuildsRootPath() / 'Intermediates/Environments'
    root.mkdir(parents=True, exist_ok=True)
    local = {'Darwin': 'mac', 'Linux': 'linux', 'Windows': 'win'}.get(platform.system())
    machine = platform.machine().lower()
    local_arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'amd64': 'x64', 'x86_64': 'x64'}.get(machine)
    targets = base_report['targets']
    foreign = [t for t in targets if (t['platform'], t['arch']) != (local, local_arch)]
    if foreign and local != 'mac':
        raise RuntimeError('Foreign environment acquisition requires the existing macOS AMD64 build backend')
    results = []

    def provision_target(target, cross=None):
        system, arch = target['platform'], target['arch']
        work = root / system / arch
        work.mkdir(parents=True, exist_ok=True)
        if system == 'linux':
            _provision_linux_cairo(work, log, cross)
        elif system == 'win':
            _provision_windows_cairo(work, log, cross)
        elif system == 'mac':
            _provision_mac_cairo(work, log)
            _provision_mac_cairo(work, log, ocr=True)
        native_work = work
        if runtime_only:
            work = _runtime_only_work(system, arch)
            work.mkdir(parents=True, exist_ok=True)
        receipt = work / 'python-wheels.json'
        inputs = (_runtime_only_inputs(target, producer, requirements) if runtime_only
                  else _environment_inputs(target, producer, requirements))
        def say(message):
            print(message, flush=True); log.write(message + '\n'); log.flush()
        if receipt.is_file():
            try:
                data = json.loads(receipt.read_text(encoding='utf-8'))
                if (data.get('schema') == 'cinterforge.python-wheel-acquisition.v1' and _wheel_inputs_match(data['inputs'], inputs) and
                    (_runtime_only_inventory_matches(work, data) if runtime_only else
                     all(_wheel_inventory(work / profile) == data['wheels'][profile]
                         for profile in ('CinterEnv', 'RuntimeEnv')))):
                    say(f'[Cinter setup] {system}/{arch}: existing Python wheel acquisition verified')
                    return data
            except (OSError, ValueError, KeyError, RuntimeError):
                pass
        receipt.unlink(missing_ok=True)
        with _environment_scratch(work, say, prefix='resolve-', label='[Cinter setup] Wheel resolution') as scratch:
            python = scratch / 'python'
            api['_extract_portable'](Path(target['path']), python)
            exe = api['_binary'](python, system)
            if system != 'win' and not exe.is_file():
                shutil.copy2(python / 'bin/python3', exe)
            if not exe.is_file():
                raise RuntimeError('Target Python executable missing: ' + str(exe))
            full = scratch / 'CinterEnv'
            runtime = scratch / 'RuntimeEnv'
            full_requirements = scratch / 'requirements.txt'
            full_requirements.write_text(requirements, encoding='utf-8')
            minimal_requirements = scratch / 'runtime-requirements.txt'
            minimal_requirements.write_text(runtime_requirements, encoding='utf-8')
            cache = native_work / 'pip-cache'; cache.mkdir(exist_ok=True)
            if cross:
                def target_path(path):
                    value = cross.path(path)
                    return 'Z:' + value.replace('/', '\\') if system == 'win' else value
                prefix = ['wine', cross.path(exe)] if system == 'win' else [cross.path(exe)]
            else:
                target_path = str
                prefix = [str(exe)]
            def execute(args, *, network, mac_llama=False):
                command = _wheel_python_command(prefix, args, system, mac_llama=mac_llama)
                say('[Cinter setup] ' + system + ': ' + ' '.join(command))
                if cross:
                    result = cross.execute(_target_scratch_command(command, cross, scratch, system), cwd=scratch, timeout=14400,
                                           network=network, stream_output=True,
                                           diagnostic_log=_environment_diagnostic(system, args[0] + '-resolution.log'))
                    if result.returncode:
                        raise RuntimeError(f'{system} dependency acquisition failed ({result.returncode}): {result.stdout[-2000:]}')
                else:
                    env = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                               PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PIP_DISABLE_PIP_VERSION_CHECK='1')
                    with subprocess.Popen(command, cwd=scratch, env=env, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True, errors='replace') as process:
                        for line in process.stdout:
                            print(line, end='', flush=True); log.write(line); log.flush()
                        if process.wait():
                            raise RuntimeError(f'{system} dependency acquisition failed ({process.returncode})')
            if system == 'linux':
                if cross:
                    compiler_probe = cross.execute(
                        ['sh', '-ec', 'command -v gcc && command -v g++'],
                        cwd=scratch, timeout=180, network=False, stream_output=True,
                        diagnostic_log=_environment_diagnostic(system, 'linux-compilers.log'))
                    if compiler_probe.returncode:
                        raise RuntimeError('Linux GCC/G++ missing from the existing managed toolchain')
                elif not all(shutil.which(tool) for tool in ('gcc', 'g++')):
                    raise RuntimeError('Linux Setup requires the existing native GCC/G++ toolchain')
            # ensurepip uses the interpreter's bundled, offline wheels, not host pip.
            execute(['ensurepip', '--upgrade'], network=False)
            common = ['pip', '--isolated', '--disable-pip-version-check', '--no-input',
                      '--cache-dir', target_path(cache), 'wheel', '--prefer-binary', '--no-clean']
            if runtime_only:
                legacy = _legacy_runtime_wheels(native_work, inputs)
                def resolve_runtime_only():
                    if legacy is not None:
                        shutil.copytree(native_work / 'RuntimeEnv', runtime)
                        if _wheel_inventory(runtime) != legacy['wheels']['RuntimeEnv']:
                            raise RuntimeError('Legacy RuntimeEnv wheel cache changed during copy')
                    else:
                        runtime.mkdir()
                        execute(common + ['--wheel-dir', target_path(runtime),
                                          '-r', target_path(minimal_requirements)], network=True)
                    _wheel_inventory(runtime)
                _retained_tree(work, 'RuntimeEnv-wheels', inputs, runtime, say, produce=resolve_runtime_only)
                inventories = {'RuntimeEnv': _wheel_inventory(runtime)}
                data = {'schema': 'cinterforge.python-wheel-acquisition.v1', 'inputs': inputs,
                        'wheels': inventories, 'scope': 'RuntimeEnv Python wheels only', 'complete_environment': False}
                destinations = [(runtime, work / 'RuntimeEnv')]
                if system == 'mac':
                    fonts = scratch / 'FontSource'
                    def resolve_fonts():
                        fonts.mkdir()
                        candidates = [name for name in (legacy or {}).get('wheels', {}).get('CinterEnv', {})
                                      if name.lower().startswith('matplotlib-3.11.2-')]
                        if len(candidates) == 1:
                            name = candidates[0]
                            source = native_work / 'CinterEnv' / name
                            if (source.is_file() and not source.is_symlink() and
                                    _runtime_digest(source) == legacy['wheels']['CinterEnv'][name]):
                                shutil.copy2(source, fonts / name)
                        if not any(fonts.iterdir()):
                            execute(common + ['--no-deps', '--only-binary=:all:', '--wheel-dir', target_path(fonts),
                                              _RUNTIME_FONT_REQUIREMENT], network=True)
                        _mac_font_payload(scratch, _wheel_inventory(fonts), wheel_directory='FontSource')
                    _retained_tree(work, 'Mac-font-source', inputs, fonts, say, produce=resolve_fonts)
                    data['font_wheels'] = _wheel_inventory(fonts)
                    _mac_font_payload(scratch, data['font_wheels'], wheel_directory='FontSource')
                    destinations.append((fonts, work / 'FontSource'))
                for source, destination in destinations:
                    if destination.is_symlink():
                        raise RuntimeError('Unsafe dependency wheelhouse destination: ' + str(destination))
                    _replace_environment_directory(source, destination)
                _write_environment_json(receipt, data)
                say(f'[Cinter setup] {system}/{arch}: RuntimeEnv {len(inventories["RuntimeEnv"])} wheels; CinterEnv untouched')
                return data
            mac_llama_inventory = {}
            local_wheels = []
            windows_wheel = None
            recovery_links = []
            if system == 'win':
                windows_wheel = _acquire_windows_llama(work, inputs['llama_cpp_upstream_wheel'], say)
                recovery_links = _windows_recovery_links(work, scratch, requirements)
            if system == 'mac':
                # Build only the pinned native wheel under its own policy/cache.
                # Keep all existing general pip downloads; do not reuse a wheel
                # compiled with different host flags from that cache.
                policy = hashlib.sha256(_MAC_LLAMA_CMAKE_ARGS.encode()).hexdigest()
                llama_cache = cache / ('llama-' + policy)
                llama_cache.mkdir(exist_ok=True)
                llama_wheels = scratch / 'mac-llama'
                requirement = _mac_llama_requirement(requirements)
                say(f'[Cinter setup] Building portable Mac {requirement} ({_MAC_LLAMA_CMAKE_ARGS})')
                def resolve_llama():
                    llama_wheels.mkdir()
                    execute(['pip', '--isolated', '--disable-pip-version-check', '--no-input',
                             '--cache-dir', target_path(llama_cache), 'wheel', '--no-clean',
                             '--no-deps', '--no-binary=llama-cpp-python',
                             '--wheel-dir', target_path(llama_wheels), requirement],
                            network=True, mac_llama=True)
                    _wheel_inventory(llama_wheels)
                _retained_tree(work, 'mac-llama-wheels', inputs, llama_wheels, say, produce=resolve_llama)
                mac_llama_inventory = _wheel_inventory(llama_wheels)
                if len(mac_llama_inventory) != 1:
                    raise RuntimeError('Expected exactly one pinned Mac llama.cpp wheel')
                local_wheels = ['--find-links', target_path(llama_wheels)]
            say(f'[Cinter setup] Resolving {system}/{arch} CinterEnv dependencies from existing requirements.txt')
            def resolve_full():
                full.mkdir()
                args = common + local_wheels + ['--wheel-dir', target_path(full), '-r', target_path(full_requirements)]
                if windows_wheel is not None:
                    # Explicit local wheel requirement prevents pip from falling
                    # back to the unavailable Windows NMake compiler.
                    args += [target_path(windows_wheel), '--only-binary=llama-cpp-python']
                    recovery = [arg for path in recovery_links for arg in ('--find-links', target_path(path))]
                    if any(path.parent != work / 'pip-cache' and path.name.lower() == 'cinterenv' for path in recovery_links):
                        say('[Cinter setup] Trying retained Windows wheelhouse offline before online resolution')
                        try:
                            execute(args + recovery + ['--no-index', '--only-binary=:all:'], network=False)
                        except RuntimeError as exc:
                            _remove_environment_tree(full)
                            full.mkdir()
                            say(f'[Cinter setup] Offline cache incomplete; using existing pip cache: {exc}')
                            execute(args + recovery, network=True)
                    else:
                        execute(args + recovery, network=True)
                    selected = full / windows_wheel.name
                    if not selected.is_file() or _runtime_digest(selected) != inputs['llama_cpp_upstream_wheel']['sha256']:
                        raise RuntimeError('Windows CinterEnv did not use the exact upstream llama.cpp wheel')
                else:
                    execute(args, network=True)
                _wheel_inventory(full)
            _retained_tree(work, 'CinterEnv-wheels', {'inputs': inputs, 'mac_llama': mac_llama_inventory}, full, say, produce=resolve_full)
            if mac_llama_inventory and any(_runtime_digest(full / name) != digest
                                          for name, digest in mac_llama_inventory.items()):
                raise RuntimeError('Mac CinterEnv did not use the portable llama.cpp wheel')
            say(f'[Cinter setup] Resolving {system}/{arch} RuntimeEnv from the same offline wheel set')
            def resolve_runtime():
                runtime.mkdir()
                execute(common + ['--no-index', '--find-links', target_path(full), '--wheel-dir', target_path(runtime),
                                  '-r', target_path(minimal_requirements)], network=False)
                _wheel_inventory(runtime)
            _retained_tree(work, 'RuntimeEnv-wheels', {'inputs': inputs, 'full_wheels': _wheel_inventory(full)}, runtime, say, produce=resolve_runtime)
            inventories = {profile: _wheel_inventory(scratch / profile) for profile in ('CinterEnv', 'RuntimeEnv')}
            if not all(inventories['CinterEnv'].get(name) == digest for name, digest in inventories['RuntimeEnv'].items()):
                raise RuntimeError('RuntimeEnv wheels differ from CinterEnv resolved closure')
            for profile in ('CinterEnv', 'RuntimeEnv'):
                destination = work / profile
                if destination.is_symlink():
                    raise RuntimeError('Unsafe dependency wheelhouse destination: ' + str(destination))
                _replace_environment_directory((scratch / profile), destination)
            data = {'schema': 'cinterforge.python-wheel-acquisition.v1', 'inputs': inputs,
                    'wheels': inventories, 'scope': 'Python wheels only',
                    'complete_environment': False}
            receipt.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')
            say(f'[Cinter setup] {system}/{arch}: CinterEnv {len(inventories["CinterEnv"])} wheels; RuntimeEnv {len(inventories["RuntimeEnv"])} wheels')
            return data

    for target in targets:
        if (target['platform'], target['arch']) == (local, local_arch):
            results.append(provision_target(target))
    if foreign:
        # One existing shared AMD64 image for Linux and Windows, not a second VM.
        sys.path.insert(0, str(terminal))
        try:
            from host.lifecycle.unpacked_release import setup_restore_if_needed
            setup_restore_if_needed(builds)
            from host.lifecycle.amd64_backend import managed_amd64_backend
            from host.windows.windows_environment import WindowsCrossEnvironment
            with managed_amd64_backend(builds, setup=True):
                cross = WindowsCrossEnvironment(builds).ensure_portable_image()
                # The existing managed native volume also hosts Server's Linux
                # environment assembly; Linux does not initialize or run Wine.
                cross.prepare_wine_runtime()
                for target in foreign:
                    results.append(provision_target(target, cross))
        finally:
            sys.path.remove(str(terminal))
    return results





_ENVIRONMENT_PROFILES = ('CinterEnv', 'RuntimeEnv')
_ENVIRONMENT_SCHEMA = 'cinterforge.python-environment.candidate.v1'


# Matplotlib is already in the verified CinterEnv wheelhouse. Copy only its
# redistributable DejaVu faces and accompanying license into both profiles;
# RuntimeEnv does not need to install Matplotlib to render text.
_MAC_FONT_CONFIG = b'''<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <reset-dirs/>
  <dir prefix="relative">faces</dir>
  <cachedir prefix="xdg">fontconfig</cachedir>
  <alias><family>sans-serif</family><prefer><family>DejaVu Sans</family></prefer></alias>
  <alias><family>serif</family><prefer><family>DejaVu Serif</family></prefer></alias>
  <alias><family>monospace</family><prefer><family>DejaVu Sans Mono</family></prefer></alias>
</fontconfig>
'''


def _mac_font_payload(work, wheels, *, wheel_directory='CinterEnv'):
    """Derive exact font bytes from the already receipted owner wheel."""
    import re, stat
    candidates = [name for name in wheels if name.lower().startswith('matplotlib-')]
    if len(candidates) != 1:
        raise RuntimeError('Expected one verified Matplotlib wheel for portable Mac fonts')
    wheel = work / wheel_directory / candidates[0]
    if wheel.is_symlink() or _runtime_digest(wheel) != wheels[candidates[0]]:
        raise RuntimeError('Mac font source wheel SHA-256 mismatch')
    prefix = 'matplotlib/mpl-data/fonts/ttf/'
    files = {'fonts.conf': _MAC_FONT_CONFIG}
    with zipfile.ZipFile(wheel) as archive:
        for member in archive.infolist():
            if not member.filename.startswith(prefix):
                continue
            name = member.filename[len(prefix):]
            if not (name == 'LICENSE_DEJAVU' or re.fullmatch(r'DejaVu[A-Za-z0-9-]+\.ttf', name)):
                continue
            if member.is_dir() or stat.S_ISLNK(member.external_attr >> 16) or not 0 < member.file_size <= 5 * 1024 * 1024:
                raise RuntimeError('Unsafe Mac font wheel member: ' + member.filename)
            target = 'licenses/' + name if name == 'LICENSE_DEJAVU' else 'faces/' + name
            if target in files:
                raise RuntimeError('Duplicate Mac font wheel member: ' + name)
            files[target] = archive.read(member)
    required = {'licenses/LICENSE_DEJAVU', 'faces/DejaVuSans.ttf', 'faces/DejaVuSans-Bold.ttf',
                'faces/DejaVuSerif.ttf', 'faces/DejaVuSansMono.ttf'}
    if not required <= files.keys() or not files['licenses/LICENSE_DEJAVU'].strip():
        raise RuntimeError('Verified Matplotlib wheel lacks required DejaVu faces or notice')
    receipt = {'schema': 'cinterforge.mac-fonts.v1', 'wheel': candidates[0],
               'wheel_sha256': wheels[candidates[0]],
               'files': {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())}}
    return receipt, files


def _exercise_mac_fonts(python_root):
    import ctypes, io, os
    from pathlib import Path
    from PIL import Image, ImageFont
    import cairosvg
    root = Path(python_root).resolve()
    fonts = root / 'native/fonts'
    if (os.environ.get('FONTCONFIG_FILE') != str(fonts / 'fonts.conf') or
            os.environ.get('XDG_CACHE_HOME') != str(root / 'native/cache')):
        raise RuntimeError('Mac Fontconfig does not use the relocated configuration')
    # Load the exact same receipted Fontconfig library used by bundled Cairo.
    fc = ctypes.CDLL(str(root / 'native/cairo/lib/libfontconfig.1.dylib'))
    ptr = ctypes.c_void_p
    fc.FcNameParse.argtypes = [ctypes.c_char_p]; fc.FcNameParse.restype = ptr
    fc.FcConfigSubstitute.argtypes = [ptr, ptr, ctypes.c_int]; fc.FcConfigSubstitute.restype = ctypes.c_int
    fc.FcDefaultSubstitute.argtypes = [ptr]; fc.FcDefaultSubstitute.restype = None
    fc.FcFontMatch.argtypes = [ptr, ptr, ctypes.POINTER(ctypes.c_int)]; fc.FcFontMatch.restype = ptr
    fc.FcPatternGetString.argtypes = [ptr, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]
    fc.FcPatternGetString.restype = ctypes.c_int
    fc.FcPatternDestroy.argtypes = [ptr]; fc.FcPatternDestroy.restype = None
    for family, name in ((b'sans-serif', 'DejaVuSans.ttf'), (b'serif', 'DejaVuSerif.ttf'),
                         (b'monospace', 'DejaVuSansMono.ttf')):
        pattern = fc.FcNameParse(family)
        if not pattern:
            raise RuntimeError('Cannot create Fontconfig pattern')
        match = None
        try:
            if not fc.FcConfigSubstitute(None, pattern, 0):
                raise RuntimeError('Fontconfig substitution failed')
            fc.FcDefaultSubstitute(pattern)
            result = ctypes.c_int()
            match = fc.FcFontMatch(None, pattern, ctypes.byref(result))
            file = ctypes.c_char_p()
            if not match or fc.FcPatternGetString(match, b'file', 0, ctypes.byref(file)) != 0:
                raise RuntimeError('Fontconfig could not match ' + repr(family))
            if Path(os.fsdecode(file.value)).resolve() != fonts / 'faces' / name:
                raise RuntimeError('Fontconfig matched an unexpected face: ' + repr(file.value))
        finally:
            if match:
                fc.FcPatternDestroy(match)
            fc.FcPatternDestroy(pattern)
    font = ImageFont.truetype(str(fonts / 'faces/DejaVuSans.ttf'), 24)
    if font.getlength('CinterForge') <= 0:
        raise RuntimeError('Bundled Pillow font measurement failed')
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="60"><text x="5" y="35" font-family="DejaVu Sans" font-size="24">CinterForge</text></svg>'
    with Image.open(io.BytesIO(cairosvg.svg2png(bytestring=svg))) as image:
        if not image.convert('RGBA').getchannel('A').getbbox():
            raise RuntimeError('Bundled SVG text rendered no glyphs')
    print('Bundled Mac fonts: isolated Fontconfig matches, Pillow metrics and SVG text PASS', flush=True)


def _mac_macho_load_commands(path, *, remove_rpaths=()):
    """Read the real ARM64 Mach-O slice; optionally remove external LC_RPATHs."""
    import struct
    if any(not value.startswith('/') or value.startswith(('/usr/lib/', '/System/Library/')) for value in remove_rpaths):
        raise RuntimeError('Refusing to remove a non-external Mach-O runpath')
    with path.open('r+b' if remove_rpaths else 'rb') as f:
        magic = f.read(4)
        thin = {b'\xcf\xfa\xed\xfe': '<', b'\xfe\xed\xfa\xcf': '>'}
        fat = {b'\xca\xfe\xba\xbe': ('>', False), b'\xbe\xba\xfe\xca': ('<', False),
               b'\xca\xfe\xba\xbf': ('>', True), b'\xbf\xba\xfe\xca': ('<', True)}
        if magic not in thin and magic not in fat:
            return None
        size = path.stat().st_size
        offset = 0; extent = size
        def read_at(position, length):
            if position < 0 or length < 0 or position + length > size:
                raise RuntimeError('Truncated Mach-O: ' + str(path))
            f.seek(position)
            value = f.read(length)
            if len(value) != length:
                raise RuntimeError('Truncated Mach-O: ' + str(path))
            return value
        if magic in fat:
            endian, wide = fat[magic]
            count, = struct.unpack(endian + 'I', read_at(4, 4))
            # CAFEBABE is also Java class magic. Real universal binaries have
            # a small architecture table; Java classes are not Mach-O files.
            if not 0 < count <= 32:
                return None
            stride = 32 if wide else 20
            arm = []
            for i in range(count):
                row = struct.unpack(endian + ('IIQQII' if wide else 'IIIII'), read_at(8 + i * stride, stride))
                if row[0] == 0x0100000c:
                    arm.append((row[2], row[3]))
            if len(arm) != 1:
                return {'arm64': False, 'loads': [], 'rpaths': [], 'minimum_os': None}
            offset, extent = arm[0]
            if offset + extent > size or extent < 32:
                raise RuntimeError('Invalid ARM64 slice: ' + str(path))
            magic = read_at(offset, 4)
        if magic not in thin:
            raise RuntimeError('Invalid Mach-O header: ' + str(path))
        endian = thin[magic]
        _, cpu, _, _, count, commands_size, _, _ = struct.unpack(endian + '8I', read_at(offset, 32))
        if cpu != 0x0100000c:
            return {'arm64': False, 'loads': [], 'rpaths': [], 'minimum_os': None}
        if commands_size > extent - 32 or commands_size > 16 * 1024 * 1024 or count > commands_size // 8:
            raise RuntimeError('Invalid Mach-O load command table: ' + str(path))
        commands = read_at(offset + 32, commands_size)
        result = {'arm64': True, 'loads': [], 'rpaths': [], 'minimum_os': None}
        def version(value):
            return [value >> 16, (value >> 8) & 255, value & 255]
        position = 0
        retained = []
        for _ in range(count):
            if position + 8 > len(commands):
                raise RuntimeError('Truncated Mach-O load command: ' + str(path))
            cmd, length = struct.unpack_from(endian + 'II', commands, position)
            if length < 8 or length % 4 or position + length > len(commands):
                raise RuntimeError('Invalid Mach-O load command size: ' + str(path))
            data = commands[position:position + length]
            kind = cmd & 0x7fffffff
            drop = False
            if kind in (0xc, 0x18, 0x1f, 0x20, 0x23, 0x1c):
                if length < 12:
                    raise RuntimeError('Invalid Mach-O path command: ' + str(path))
                start, = struct.unpack_from(endian + 'I', data, 8)
                end = data.find(b'\0', start)
                if start < 12 or end < start:
                    raise RuntimeError('Invalid Mach-O path: ' + str(path))
                value = data[start:end].decode('utf-8')
                if kind == 0x1c:
                    result['rpaths'].append(value)
                    drop = value in remove_rpaths
                else:
                    result['loads'].append({'path': value, 'weak': kind == 0x18})
            elif kind in (0x24, 0x32):
                if length < (24 if kind == 0x32 else 16):
                    raise RuntimeError('Invalid Mach-O version command: ' + str(path))
                if kind == 0x32:
                    target_platform, minimum = struct.unpack_from(endian + 'II', data, 8)
                    if target_platform != 1:
                        result['non_macos_platform'] = target_platform
                else:
                    minimum, = struct.unpack_from(endian + 'I', data, 8)
                result['minimum_os'] = max(result['minimum_os'] or [0, 0, 0], version(minimum))
            if not drop:
                retained.append(data)
            position += length
        if position != len(commands):
            raise RuntimeError('Mach-O load command size mismatch: ' + str(path))
        if len(retained) != count:
            # Remove whole LC_RPATH commands, including duplicates. Keep every
            # segment/file offset and the original header extent unchanged.
            # Only the ARM64 slice is changed; the caller must re-sign it.
            body = b''.join(retained)
            f.seek(offset + 16)
            f.write(struct.pack(endian + 'II', len(retained), len(body)))
            f.seek(offset + 32)
            f.write(body.ljust(commands_size, b'\0'))
        return result


def _audit_mac_native_tree(python_root):
    """Inventory all packaged Mach-O images and direct native path hazards.

    @rpath may depend on a caller's runpath stack; unresolved entries remain
    explicitly open, not silently treated as isolated or loadable.
    """
    root = Path(python_root).resolve()
    images = {}
    for path in sorted(root.rglob('*')):
        if path.is_file():
            info = _mac_macho_load_commands(path)
            if info is not None:
                images[path.relative_to(root).as_posix()] = info
    issues = []; unresolved = []
    system_prefixes = ('/usr/lib/', '/System/Library/')
    maximum = max((info['minimum_os'] for info in images.values() if info['minimum_os']), default=None)
    def expand(value, loader):
        if value == '@loader_path' or value.startswith('@loader_path/'):
            return (loader.parent / value.removeprefix('@loader_path').lstrip('/')).resolve()
        if value == '@executable_path' or value.startswith('@executable_path/'):
            # Python and the bundled Tesseract are distinct executable roots.
            base = root / ('native/ocr/libexec' if loader.is_relative_to(root / 'native/ocr') else 'bin')
            return (base / value.removeprefix('@executable_path').lstrip('/')).resolve()
        if value.startswith('/'):
            return Path(value)
        return None
    for name, info in images.items():
        loader = root / name
        if not info['arm64'] or info.get('non_macos_platform'):
            issues.append({'image': name, 'reason': 'not a native ARM64 macOS image'})
        for runpath in info['rpaths']:
            target = expand(runpath, loader)
            if target is not None and not target.is_relative_to(root) and not str(target).startswith(system_prefixes):
                issues.append({'image': name, 'reason': 'external LC_RPATH', 'path': runpath})
        for dep in info['loads']:
            value = dep['path']
            if value.startswith(system_prefixes):
                continue
            if value.startswith('@rpath/'):
                targets = [expand(r, loader) for r in info['rpaths']]
                paths = [(r / value[len('@rpath/'):]).resolve() for r in targets if r is not None]
                if not any(p.is_relative_to(root) and p.is_file() for p in paths):
                    unresolved.append({'image': name, 'path': value, 'weak': dep['weak']})
                continue
            target = expand(value, loader)
            if target is None or not target.is_relative_to(root) or not target.is_file():
                issues.append({'image': name, 'reason': 'external or missing direct dependency', 'path': value, 'weak': dep['weak']})
    return {'schema': 'cinterforge.mac-native-audit.v1', 'images': images,
            'maximum_recorded_minimum_os': maximum, 'issues': issues, 'unresolved_runpaths': unresolved}



_MAC_RELOCATION_SCHEMA = 'cinterforge.mac-native-relocation.v1'
_MAC_RELOCATION_EXTENDED_SCHEMA = 'cinterforge.mac-native-relocation.v2'
_MAC_OCR_RELOCATABLE = 'native/ocr/lib/libjpeg.8.dylib'
_MAC_SITE = 'lib/python3.11/site-packages/'


def _mac_native_relocation_plan(root, audit, *, extended=False):
    """Only remove external absolute search paths; resolve known owner-local edges.

    Never select a library by global basename or assume optional backends exist.
    The audit after assembly remains authoritative for unresolved edges.
    """
    images = audit['images']
    plan = {}
    def entry(name):
        return plan.setdefault(name, {'remove_rpaths': [], 'changes': {}})
    def change(name, old, target):
        if target not in images or not images[target]['arm64'] or images[target].get('non_macos_platform'):
            return
        relative = os.path.relpath(root / target, (root / name).parent)
        entry(name)['changes'][old] = '@loader_path/' + relative
    for issue in audit['issues']:
        name = issue['image']; value = issue.get('path', '')
        if not (name.startswith(_MAC_SITE) or name == _MAC_OCR_RELOCATABLE):
            continue
        if issue['reason'] == 'external LC_RPATH' and value.startswith('/'):
            if value not in entry(name)['remove_rpaths']:
                entry(name)['remove_rpaths'].append(value)
        elif issue['reason'] == 'external or missing direct dependency':
            if (name.startswith(_MAC_SITE + 'open3d/cpu/') and
                    value == '/opt/homebrew/opt/libomp/lib/libomp.dylib'):
                change(name, value, _MAC_SITE + 'open3d/libomp.dylib')
            # Flattened Qt framework aliases have identical bytes but a different
            # loader directory. Prove the alias identity before rebasing it.
            elif name.startswith(_MAC_SITE + 'pymeshlab/Frameworks/Qt') and value.startswith('@loader_path/'):
                alias = PurePosixPath(name)
                framework = next((p for p in alias.parents if p.name.endswith('.framework')), None)
                if framework is None:
                    continue
                canonical = framework / 'Versions/5' / framework.stem
                canonical_name = canonical.as_posix()
                if (canonical_name in images and name != canonical_name and
                        _runtime_digest(root / name) == _runtime_digest(root / canonical_name)):
                    target = ((root / canonical_name).parent / value[len('@loader_path/'):]).resolve()
                    if target.is_relative_to(root):
                        change(name, value, target.relative_to(root).as_posix())
    torch_libraries = {'libc10.dylib', 'libtorch.dylib', 'libtorch_cpu.dylib', 'libtorch_python.dylib'}
    mesh_libraries = {'libexternal-glew.dylib', 'libmeshlab-common.dylib', 'libwebp.7.dylib'}
    for issue in audit['unresolved_runpaths']:
        name = issue['image']; value = issue['path']; basename = value.removeprefix('@rpath/')
        if not name.startswith(_MAC_SITE) or '/' in basename:
            continue
        package = name[len(_MAC_SITE):].split('/')[0]
        if package in ('llvmlite', 'numba') and basename in ('libc++.1.dylib', 'libz.1.dylib'):
            entry(name)['changes'][value] = '/usr/lib/' + basename
        elif extended and package == 'numba' and name.endswith('/np/ufunc/omppool.cpython-311-darwin.so') and basename == 'libomp.dylib':
            # Use the already bundled PyTorch OpenMP runtime, not a host dylib.
            change(name, value, _MAC_SITE + 'torch/lib/libomp.dylib')
        elif (extended and package == 'pymeshlab' and
              name in {_MAC_SITE + 'pymeshlab/Frameworks/' + x for x in
                       ('libwebp.7.dylib', 'libwebpdemux.2.dylib', 'libwebpmux.3.dylib')} and
              basename == 'libsharpyuv.0.dylib'):
            # Pillow ships the matching versioned SONAME. No basename search
            # across unrelated wheels or fallback to Homebrew.
            change(name, value, _MAC_SITE + 'PIL/.dylibs/libsharpyuv.0.dylib')
        elif package in ('torch', 'torchvision', 'torchaudio', 'torio', 'open3d') and basename in torch_libraries:
            change(name, value, _MAC_SITE + 'torch/lib/' + basename)
        elif package == 'pymeshlab' and basename in mesh_libraries:
            change(name, value, _MAC_SITE + 'pymeshlab/Frameworks/' + basename)
        elif package in ('torchaudio', 'torio') and basename.startswith(('libtorchaudio', 'libtorio_')):
            change(name, value, (PurePosixPath(name).parent / basename).as_posix())
    return plan


def _mac_sign_relocated_image(path, root, report):
    """Sign a Mach-O file, not an incomplete enclosing wheel framework bundle."""
    def sign(image):
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(image)], check=True, capture_output=True, text=True)
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(image)], check=True, capture_output=True, text=True)
    if not any(parent.name.endswith('.framework') for parent in path.relative_to(root).parents):
        sign(path)
        return
    # The wheel contains flattened framework aliases rather than a normal
    # signable framework bundle. codesign otherwise attempts bundle discovery
    # and rejects the ambiguous layout. Sign and verify the individual image
    # in the existing Builds assembly scratch, with no framework ancestor.
    with _environment_scratch(root.parent, report, prefix='sign-image-', label='[Cinter build] Mac image signing') as scratch:
        image = scratch / path.name
        shutil.copy2(path, image)
        sign(image)
        signed_digest = _runtime_digest(image)
        shutil.copyfile(image, path)
        if _runtime_digest(path) != signed_digest:
            raise RuntimeError('Mac signed image copy mismatch: ' + str(path))


def _mac_relocate_native_tree(root, report, *, extended=False, previous=None):
    """Re-sign affected images and seal a before/after transformation inventory."""
    import base64, csv
    root = Path(root).resolve()
    audit = _audit_mac_native_tree(root)
    plan = _mac_native_relocation_plan(root, audit, extended=extended)
    changed = {}
    for name, recipe in sorted(plan.items()):
        path = root / name
        original = audit['images'][name]
        if not original['arm64'] or original.get('non_macos_platform'):
            raise RuntimeError('Refusing to modify non-native Mac image: ' + name)
        before = _runtime_digest(path)
        old_size = path.stat().st_size
        mode = path.stat().st_mode & 0o777
        try:
            path.chmod(mode | 0o200)
            if recipe['remove_rpaths']:
                _mac_macho_load_commands(path, remove_rpaths=recipe['remove_rpaths'])
            if recipe['changes']:
                command = ['/usr/bin/install_name_tool']
                for old, new in recipe['changes'].items():
                    command += ['-change', old, new]
                subprocess.run(command + [str(path)], check=True, capture_output=True, text=True)
            _mac_sign_relocated_image(path, root, report)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f'Mac native relocation failed for {name}: {exc.stderr or exc.stdout or exc}') from exc
        finally:
            path.chmod(mode)
        expected = dict(original, loads=[dict(dep, path=recipe['changes'].get(dep['path'], dep['path'])) for dep in original['loads']],
                        rpaths=[value for value in original['rpaths'] if value not in recipe['remove_rpaths']])
        if _mac_macho_load_commands(path) != expected:
            raise RuntimeError('Unexpected Mac load command transformation: ' + name)
        changed[name] = dict(recipe, before=before, after=_runtime_digest(path), old_size=old_size)
    # Update RECORD rows owned by the original installed bytes. Do not rewrite
    # an unrelated distribution's preexisting overlapping-file hash.
    site = root / _MAC_SITE
    pending = {name for name in changed if name.startswith(_MAC_SITE)}
    for record in sorted(site.glob('*.dist-info/RECORD')):
        before = _runtime_digest(record)
        with record.open(newline='', encoding='utf-8') as stream:
            rows = list(csv.reader(stream))
        updated = False
        for row in rows:
            if len(row) != 3:
                continue
            name = _MAC_SITE + row[0]
            if name not in changed:
                continue
            info = changed[name]
            def wheel_hash(digest):
                return 'sha256=' + base64.urlsafe_b64encode(bytes.fromhex(digest)).decode().rstrip('=')
            if row[1] != wheel_hash(info['before']) or row[2] != str(info['old_size']):
                continue
            row[1] = wheel_hash(info['after']); row[2] = str((root / name).stat().st_size)
            pending.discard(name); updated = True
        if updated:
            with record.open('w', newline='', encoding='utf-8') as stream:
                csv.writer(stream, lineterminator='\n').writerows(rows)
            changed[record.relative_to(root).as_posix()] = {'before': before, 'after': _runtime_digest(record), 'record': True}
    if pending:
        raise RuntimeError('Mac relocation missing matching wheel RECORD owners: ' + ', '.join(sorted(pending)))
    report(f'[Cinter build] Mac native relocation: {len(plan)} images; {len(changed)-len(plan)} wheel RECORDs updated')
    return _merge_mac_relocation(previous, changed, extended=extended)


def _merge_mac_relocation(previous, changed, *, extended=False):
    # Prior receipts must already have passed the full archive verifier. Keep
    # acquisition-to-current provenance even when a wheel RECORD or image was
    # changed by more than one relocation pass.
    result = dict(previous['files']) if previous else {}
    for name, current in changed.items():
        if name not in result:
            result[name] = current
            continue
        old = result[name]
        if old['after'] != current['before'] or bool(old.get('record')) != bool(current.get('record')):
            raise RuntimeError('Mac relocation receipt chain mismatch: ' + name)
        combined = dict(current, before=old['before'])
        if not current.get('record'):
            changes = dict(old['changes'])
            for source, target in current['changes'].items():
                if source in changes or source in changes.values():
                    raise RuntimeError('Overlapping Mac relocation recipe: ' + name)
                changes[source] = target
            combined.update(old_size=old['old_size'], changes=changes,
                            remove_rpaths=list(dict.fromkeys(old['remove_rpaths'] + current['remove_rpaths'])))
        result[name] = combined
    return {'schema': _MAC_RELOCATION_EXTENDED_SCHEMA if extended else _MAC_RELOCATION_SCHEMA,
            'files': result}

def _environment_wheel_inputs(system, arch, *, runtime_only=False):
    """Build/Stage consume Setup receipts; they never acquire dependencies."""
    builds = cinterforgeBuildsRootPath()
    producer = _SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py'
    api = runpy.run_path(str(producer))
    target = api['archive_spec'](builds, system, arch)
    work = cinterforgeServerBuildsRootPath() / 'Intermediates/Environments' / system / arch
    native_work = work
    if runtime_only:
        work = _runtime_only_work(system, arch)
    receipt = work / 'python-wheels.json'
    setup_command = f'./Cinter setup {"runtimeenv " if runtime_only else ""}{system}'
    if not receipt.is_file():
        raise RuntimeError(f'{system}/{arch}: missing Python wheel acquisition; run {setup_command}')
    requirements = (_SERVER_ROOT / 'requirements.txt').read_text(encoding='utf-8')
    inputs = (_runtime_only_inputs(target, producer, requirements) if runtime_only
              else _environment_inputs(target, producer, requirements))
    data = json.loads(receipt.read_text(encoding='utf-8'))
    if data.get('schema') != 'cinterforge.python-wheel-acquisition.v1' or not _wheel_inputs_match(data.get('inputs') or {}, inputs):
        raise RuntimeError(f'{system}/{arch}: outdated wheel acquisition; run {setup_command}')
    if not target['path'].is_file() or target['path'].is_symlink() or _runtime_digest(target['path']) != target['sha256']:
        raise RuntimeError(f'{system}/{arch}: missing or modified Setup interpreter archive')
    if runtime_only:
        if not _runtime_only_inventory_matches(work, data):
            raise RuntimeError(f'{system}/{arch}: modified RuntimeEnv wheelhouse; rerun {setup_command}')
    else:
        for profile in _ENVIRONMENT_PROFILES:
            if _wheel_inventory(work / profile) != data['wheels'][profile]:
                raise RuntimeError(f'{system}/{arch}: modified {profile} wheelhouse; rerun Setup')
        if any(data['wheels']['CinterEnv'].get(name) != digest
               for name, digest in data['wheels']['RuntimeEnv'].items()):
            raise RuntimeError(f'{system}/{arch}: shared dependency closure differs between profiles')
    if system == 'linux':
        data['native_cairo'] = _linux_cairo_receipt(native_work / 'native-cairo')
    elif system == 'win':
        data['native_windows_cairo'] = _windows_cairo_receipt(native_work / 'native-windows-cairo')
    elif system == 'mac':
        data['native_cairo'] = _mac_cairo_receipt(native_work / 'native-cairo')
        data['native_ocr'] = _mac_cairo_receipt(native_work / 'native-ocr', ocr=True)
        data['native_fonts'], _ = _environment_fonts(work, data)
        data['mac_native_relocation'] = True
        data['mac_native_relocation_extended'] = True
    return api, target, work, data


def _environment_fonts(work, data):
    if data['inputs'].get('profile') == 'RuntimeEnv':
        return _mac_font_payload(work, data['font_wheels'], wheel_directory='FontSource')
    return _mac_font_payload(work, data['wheels']['CinterEnv'])


def _environment_native_work(work, data):
    return work.parent if data['inputs'].get('profile') == 'RuntimeEnv' else work


def _selected_profiles(runtime_only):
    return ('RuntimeEnv',) if runtime_only else _ENVIRONMENT_PROFILES


def _profile_inputs(system, arch, profile, runtime_only=False, combined=None):
    # Once an independent RuntimeEnv receipt exists, aggregate operations use
    # it too, rather than replacing the standalone archive with a legacy one.
    if profile == 'RuntimeEnv' and (runtime_only or (_runtime_only_work(system, arch) / 'python-wheels.json').is_file()):
        return _environment_wheel_inputs(system, arch, runtime_only=True)
    return combined if combined is not None else _environment_wheel_inputs(system, arch)


def _environment_archive(root, system, arch, profile):
    return root / 'Environments' / system / arch / (profile + '.zip')


def _environment_lock(wheels):
    """Install the exact wheel set, never re-resolve floating requirements in Build."""
    import re
    locked = {}
    for filename, digest in sorted(wheels.items()):
        fields = filename.removesuffix('.whl').split('-')
        # Legacy wheel filenames can retain dots (e.g. discord.py). Normalize
        # the requirement identity, not the acquired filename or its hash.
        if (not filename.endswith('.whl') or len(fields) not in (5, 6) or
                not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9_.]*[A-Za-z0-9])?', fields[0]) or
                not re.fullmatch(r'[A-Za-z0-9_.!+]+', fields[1])):
            raise RuntimeError('Invalid wheel filename: ' + filename)
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise RuntimeError('Invalid wheel digest: ' + filename)
        key = re.sub(r'[-_.]+', '-', fields[0]).lower()
        if key in locked:
            raise RuntimeError('Multiple resolved wheels for distribution: ' + key)
        locked[key] = f'{key}=={fields[1]} --hash=sha256:{digest}'
    return '\n'.join(locked.values()) + '\n'


# The portable application entrypoint is generated by the existing owner Build.
# Keep the actual CPython executable intact (including sys.executable semantics).
# Endstone hosts with their own embedded Python do not use this launcher.
_LINUX_ENV_ENTRYPOINT = 'python/bin/cinter-python'
_LINUX_ENV_LAUNCHER = b"""#!/bin/sh
set -eu
# Resolve relative to the installed launcher, not the invoking working directory.
unset CDPATH
root=$(cd -P -- "${0%/*}/.." && pwd -P)
case "$root" in
    *:*|*';'*) echo 'CinterForge: environment path contains a loader separator' >&2; exit 1 ;;
esac
native="$root/native/cairo/lib"
if [ ! -x "$root/bin/python" ] || [ ! -f "$native/libcairo.so.2" ] || [ ! -f "$root/native/cairo/receipt.json" ]; then
    echo 'CinterForge: incomplete Linux environment; restore the verified owner archive' >&2
    exit 1
fi
unset LD_PRELOAD LD_AUDIT PYTHONHOME PYTHONPATH PYTHONUSERBASE PYTHONSTARTUP VIRTUAL_ENV
export LD_LIBRARY_PATH="$native"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
exec "$root/bin/python" "$@"
"""


# Same public entrypoint as Linux, with target-native loader isolation.
_MAC_ENV_LAUNCHER = _LINUX_ENV_LAUNCHER.replace(b'libcairo.so.2', b'libcairo.2.dylib').replace(
    b'incomplete Linux environment', b'incomplete Mac environment').replace(
    b'unset LD_PRELOAD LD_AUDIT', b'unset DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH DYLD_INSERT_LIBRARIES DYLD_FRAMEWORK_PATH DYLD_FALLBACK_FRAMEWORK_PATH LD_PRELOAD LD_AUDIT').replace(
    b'export LD_LIBRARY_PATH=', b'export DYLD_LIBRARY_PATH=')


_MAC_OCR_ENV_LAUNCHER = _MAC_ENV_LAUNCHER.replace(
    b'exec "$root/bin/python" "$@"',
    b'if [ ! -x "$root/native/ocr/bin/tesseract" ] || [ ! -x "$root/native/ocr/libexec/tesseract" ] || [ ! -f "$root/native/ocr/tessdata/eng.traineddata" ]; then\n'
    b"    echo 'CinterForge: incomplete Mac OCR environment' >&2; exit 1\nfi\n"
    b'export PATH="$root/native/ocr/bin:$PATH"\nexec "$root/bin/python" "$@"')


_MAC_FONT_ENV_LAUNCHER = _MAC_OCR_ENV_LAUNCHER.replace(
    b'exec "$root/bin/python" "$@"',
    b'unset FONTCONFIG_SYSROOT FONTCONFIG_FILE FONTCONFIG_PATH\n'
    b'export FONTCONFIG_FILE="$root/native/fonts/fonts.conf" FONTCONFIG_PATH="$root/native/fonts"\n'
    b'export XDG_CACHE_HOME="$root/native/cache"\n'
    b'exec "$root/bin/python" "$@"')


def _environment_launcher(system, *, ocr=False, fonts=False):
    if system == 'mac' and fonts:
        if not ocr:
            raise RuntimeError('Mac font launcher requires OCR closure')
        return _MAC_FONT_ENV_LAUNCHER
    return (_MAC_OCR_ENV_LAUNCHER if ocr else _MAC_ENV_LAUNCHER) if system == 'mac' else _LINUX_ENV_LAUNCHER


def _write_mac_environment_entrypoint(python_root, *, ocr=False, fonts=False):
    launcher = python_root.parent / _LINUX_ENV_ENTRYPOINT
    if launcher.exists() or launcher.is_symlink():
        raise RuntimeError('Mac environment launcher collides with interpreter input: ' + str(launcher))
    launcher.write_bytes(_environment_launcher('mac', ocr=ocr, fonts=fonts))
    launcher.chmod(0o755)


def _write_linux_environment_entrypoint(python_root):
    launcher = python_root.parent / _LINUX_ENV_ENTRYPOINT
    if launcher.exists() or launcher.is_symlink():
        raise RuntimeError('Linux environment launcher collides with interpreter input: ' + str(launcher))
    launcher.write_bytes(_LINUX_ENV_LAUNCHER)
    launcher.chmod(0o755)


# Existing payload and execution contracts are unchanged by the December 28
# cleanup/hosting orchestration increments. Preserve their verified provenance.
_ENVIRONMENT_ORCHESTRATION_PRODUCERS = (
    '14fc149e798c7434318b6a8a1b747e90ba4b51f02e748398238ef4f5a0c72568',
    '7ecaf5a67a6c85ba8c157b173eb4437d0c61a813b0de647364efba73ce193a60',
    '50679def710113a02d88982d96d9fa7bf93620b8bce543d4db5be915590f66d6',
)


def _verify_environment_archive(path, data, profile):
    """Verify the sealed candidate against current Setup inputs, including every byte."""
    import stat
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        expected_fields = {'schema': _ENVIRONMENT_SCHEMA, 'version': RUNTIME_VERSION,
                           'profile': profile, 'inputs': data['inputs'], 'wheels': data['wheels'][profile]}
        mismatches = [name for name, value in expected_fields.items() if manifest.get(name) != value]
        # Drops 24–26 share the Cairo-only assembly recipe. Drop 27 adds OCR
        # for Mac; earlier archives must match the legacy receipt and launcher
        # before Build can reuse their installed tree. Drop 28 changes only notice
        # acquisition; Drop 27 archives still require exact current receipts.
        # No member checks skipped.
        # The user-supplied pre-119 producer and Drop 119 differ only in
        # standalone pack dependency validation, not the environment recipe.
        # The two immediately preceding IF lifecycle producers used the
        # same Python assembly recipe; retain full byte/receipt verification.
        # Acceptance storage changed without changing the environment recipe.
        # Drop 44 changes orchestration and preflight only, not Python assembly.
        # The exact incoming source remains compatible subject to all existing
        # input, native closure and member checks below.
        compatible_producers = (_runtime_digest(Path(__file__)),
                                *_ENVIRONMENT_ORCHESTRATION_PRODUCERS,
                                'd068633d7ab38214e096cc4215716a9bb9e0d218d540b11473852c6edd20f998',  # Unchanged assembly; Mac llama policy is independently checked in inputs
                                'c15993058fe8f12242e66c0fdfc438f1e834a6a8849000173b8693f328b8c1ed',  # Verified predecessor: HTTPS transport only; identical environment assembly
                                '086754acabc523dec2623c0684e9cf8eda437a49df5858e38c4da2fee9428895',  # Drop 48: unchanged Python assembly
                                '5939acbdc7e92f6aaf635b404d21c5f976ab3f2afda0caa52d5118d86146808c',  # Drop 47: identical Python assembly recipe
                                '3af094f4c0d19800a5d3b590997b2232330e825734d984392a5ad0730f5d105d',
                                'd3b71c81e3f1bc5c4eaa1ff67af0ee12ad81c650bb75c29e022abd91543edeb1',
                                '1794dde1b8be8bc8f29e3a330c8eeea2a6e5517253df36eb7e0c85a272f4884c',
                                '685b1b5779ce50013d3933d982bb09048ff74b02226ba4c60c0a7739f1955d71',
                                '928820bc55124addf31a008c9a9e9476b0cf00e666e33d0edf9c6c4076c9cc68',
                                'e78848432577faafa6c0612cda6983b240aa7cacb7ac3cdeb8b29b7f4ea07f0a',
                                'b114fac5f8197d973e2005d29d8b41d93c9ce456eaad4c01064f6eb846e169ef',
                                '5c8968521860be2582459a574ead46b4ed88520b7dad676efb0a309b5c41c05f',
                                'f8027fd6e605a8f5fe856328a29b88248338f09cb137e39b1b5843d16584b899',
                                'eee126d7e3304c1ab8d08c93c5058af05c4b30b17c0813baf1b90d78d4093500',
                                'd2d75216ca032d687afe938d0d2ca0b549d1678792ffa8f3249f4ef55cbaa8f8',
                                '1059e2f4d9493f6e508d9914e714d5ac22bf887a74886e81b977498e00376c2c',
                                'd632c7849f29075cb4d49b8154dfe80f9d19f4fc601f33e40c90f658f6eb23e9',
                                'e211d50c5bf2a9fbb14eb13f32fff3c47dfef50a3a7d6ab2033ccd401e3da073',
                                'fd5bdcc8a377c6f7adc75b2f16e0eef7b4ce60d295b78105cd707c0eb7ddcecd',
                                '0904b3ec91b1a9cedbb69deb291c08cbe34c4ccad4c0668f7fa402ae112732fd',
                                '53aed8cabcb63c2a1dc9e0d57736fcf609637e90621650c5c0a0b5b3e317ee00',
                                '69ce4c722993a9b6f09d3f48fa7b1b1cf6ae77b2bfedc811b10a370ed19f953a',
                                '71f3b949a1dce5dc43d15654771e0ff69d1d7d66427c493e4070012a68003f6c',
                                'e880665790bcb2b586527f7a5911d61617fd9ae9ec6f44d89d44d00621dc2645', 'a8c84f4d1615db7b6b2f88a7511ed84c9d30a33b9ebfddb1aca6d6f42f4e4861', 'b691e9c57c4df63606862c3cf88199494a4a003ba23b609a3e0bb238d202a757', '82577cd1ed380a0fecd41a7f5c001b4ab9be78933dbcbba49504cd02229407a7', '4ab8067bd3a8bf007a08bdceb68f7a3b0f80fa6aeecf1ada67ff6033706bdbf3', '38cffe7735f0aa50f930a0b1d4eaf2febe3438a0313321983e33afeae7542a8a', 'f47f2f888e84069091d1df86d07d5504ea091e9a65c038939599ad52b2c3391a', '57b197c3827144f38456cade0148bdff8901ab39732e50d824e74877e86b5ff3',
                                '38b0d4ddd62dd3982f7723cbe8659d3d26bef70c0033bab74cd3a8991f60919d',
                                '5a06d003dd5d5195a195412ef0ffd70d2837fb119fbbd03a17c1ae4609a50302',
                                '11d69b47fe51a039bf15ff4f54005634be70093fecd7a0c1637ac63002f049df')
        if manifest.get('producer_sha256') not in compatible_producers:
            mismatches.append('producer_sha256')
        if manifest.get('complete_environment') is not False:
            mismatches.append('complete_environment')
        if mismatches:
            raise RuntimeError('Environment candidate is stale or incompatible (' + ', '.join(mismatches) + '): ' + str(path))
        files = manifest['files']
        relocation = manifest.get('mac_native_relocation')
        relocated = {}
        if data.get('mac_native_relocation'):
            schema = (_MAC_RELOCATION_EXTENDED_SCHEMA if profile == 'CinterEnv' and data.get('mac_native_relocation_extended')
                      else _MAC_RELOCATION_SCHEMA)
            if not isinstance(relocation, dict) or relocation.get('schema') != schema:
                raise RuntimeError('Environment Mac native relocation receipt missing')
            relocated = relocation['files']
            for name, item in relocated.items():
                if (not (name.startswith(_MAC_SITE) or name == _MAC_OCR_RELOCATABLE) or
                        any(not isinstance(item.get(key), str) or len(item[key]) != 64 or
                            any(c not in '0123456789abcdef' for c in item[key]) for key in ('before', 'after')) or
                        files.get('python/' + name, {}).get('sha256') != item['after']):
                    raise RuntimeError('Invalid Mac native relocation member: ' + name)
                if item.get('record') is True:
                    if not name.startswith(_MAC_SITE) or not name.endswith('.dist-info/RECORD'):
                        raise RuntimeError('Invalid Mac wheel RECORD relocation member: ' + name)
                else:
                    removed = item.get('remove_rpaths')
                    changes = item.get('changes')
                    if (not isinstance(removed, list) or not isinstance(changes, dict) or not (removed or changes) or
                            any(not isinstance(value, str) or not value.startswith('/') or
                                value.startswith(('/usr/lib/', '/System/Library/')) for value in removed) or
                            any(not isinstance(value, str) or not value.startswith(('@loader_path/', '/usr/lib/')) for value in changes.values()) or
                            not isinstance(item.get('old_size'), int) or item['old_size'] <= 0):
                        raise RuntimeError('Invalid Mac native relocation recipe: ' + name)
                if name == _MAC_OCR_RELOCATABLE and (item['before'] != data['native_ocr']['files']['lib/libjpeg.8.dylib'] or item.get('changes') or not item.get('remove_rpaths')):
                    raise RuntimeError('Invalid Mac OCR relocation provenance')
        elif relocation is not None:
            raise RuntimeError('Unexpected Mac native relocation receipt')
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != set(files) | {'manifest.json'}:
            raise RuntimeError('Environment candidate archive inventory mismatch: ' + str(path))
        if data['inputs']['platform'] == 'win':
            # Reject aliases that cannot coexist on a native Windows volume
            # before any extraction, rather than silently overwriting members.
            folded = {}
            for name in names:
                key = name.casefold()
                if key in folded:
                    raise RuntimeError('Windows archive case-insensitive file collision: ' + folded[key] + ' and ' + name)
                folded[key] = name
            for key, name in folded.items():
                if any(str(parent) in folded for parent in PurePosixPath(key).parents):
                    raise RuntimeError('Windows archive file/directory collision: ' + name)
        if manifest.get('native_windows_cairo') != data.get('native_windows_cairo'):
            raise RuntimeError('Environment Windows native Cairo receipt mismatch: ' + str(path))
        if data.get('native_windows_cairo'):
            for name, digest in data['native_windows_cairo']['files'].items():
                if files.get('python/' + name, {}).get('sha256') != digest:
                    raise RuntimeError('Environment Windows Cairo file missing or modified: ' + name)
            receipt_member = 'python/' + _WINDOWS_CAIRO_RECEIPT
            if receipt_member not in files or json.loads(archive.read(receipt_member)) != data['native_windows_cairo']:
                raise RuntimeError('Environment Windows Cairo receipt missing or modified')
        if manifest.get('native_cairo') != data.get('native_cairo'):
            raise RuntimeError('Environment native Cairo receipt mismatch: ' + str(path))
        if manifest.get('native_ocr') != data.get('native_ocr'):
            raise RuntimeError('Environment native OCR receipt mismatch: ' + str(path))
        if manifest.get('native_fonts') != data.get('native_fonts'):
            raise RuntimeError('Environment native fonts receipt mismatch: ' + str(path))
        if data.get('native_fonts'):
            for name, digest in data['native_fonts']['files'].items():
                if files.get('python/native/fonts/' + name, {}).get('sha256') != digest:
                    raise RuntimeError('Environment native font file missing or modified: ' + name)
        entrypoint = _LINUX_ENV_ENTRYPOINT if data.get('native_cairo') else None
        if manifest.get('entrypoint') != entrypoint:
            raise RuntimeError('Environment entrypoint mismatch: ' + str(path))
        if entrypoint and (entrypoint not in files or files[entrypoint].get('mode') != 0o755 or
                           archive.read(entrypoint) != _environment_launcher(data['inputs']['platform'], ocr=bool(data.get('native_ocr')), fonts=bool(data.get('native_fonts')))):
            label = 'Mac' if data['inputs']['platform'] == 'mac' else 'Linux'
            raise RuntimeError('Environment ' + label + ' launcher missing or modified: ' + str(path))
        if data.get('native_cairo'):
            for name, digest in data['native_cairo']['files'].items():
                if files.get('python/native/cairo/' + name, {}).get('sha256') != digest:
                    raise RuntimeError('Environment native Cairo file missing or modified: ' + name)
            receipt_member = 'python/native/cairo/receipt.json'
            if receipt_member not in files or json.loads(archive.read(receipt_member)) != data['native_cairo']:
                raise RuntimeError('Environment native Cairo receipt missing or modified')
        if data.get('native_ocr'):
            for name, digest in data['native_ocr']['files'].items():
                transformed = relocated.get('native/ocr/' + name)
                expected_digest = transformed['after'] if transformed else digest
                if files.get('python/native/ocr/' + name, {}).get('sha256') != expected_digest:
                    raise RuntimeError('Environment native OCR file missing or modified: ' + name)
            receipt_member = 'python/native/ocr/receipt.json'
            if receipt_member not in files or json.loads(archive.read(receipt_member)) != data['native_ocr']:
                raise RuntimeError('Environment native OCR receipt missing or modified')
            for name in ('bin/tesseract', 'libexec/tesseract'):
                if files['python/native/ocr/' + name]['mode'] != 0o755:
                    raise RuntimeError('Environment native OCR executable mode mismatch: ' + name)
        executable = 'python/python.exe' if data['inputs']['platform'] == 'win' else 'python/bin/python'
        if executable not in files:
            raise RuntimeError('Environment candidate has no interpreter: ' + str(path))
        for name, expected in files.items():
            member = PurePosixPath(name)
            info = archive.getinfo(name)
            if (member.is_absolute() or '..' in member.parts or '\\' in name or ':' in name or
                    member.parts[:1] != ('python',) or not stat.S_ISREG(info.external_attr >> 16)):
                raise RuntimeError('Unsafe environment archive member: ' + name)
            if (info.external_attr >> 16) & 0o777 != expected['mode'] or info.file_size != expected['size']:
                raise RuntimeError('Environment archive member metadata mismatch: ' + name)
            with archive.open(info) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected['sha256']:
                    raise RuntimeError('Environment archive member SHA mismatch: ' + name)
    return manifest


def _environment_candidate_manifest(data, profile):
    manifest = {'schema': _ENVIRONMENT_SCHEMA, 'version': RUNTIME_VERSION, 'profile': profile,
                'inputs': data['inputs'], 'wheels': data['wheels'][profile],
                'producer_sha256': _runtime_digest(Path(__file__)), 'complete_environment': False,
                'scope': 'portable interpreter and installed Python wheels',
                'outstanding': ['native library closure', 'relocated entry point execution',
                                'complete application/runtime capabilities and native acceptance'], 'files': {}}
    return manifest


def _seal_environment_archive(scratch, candidate, manifest):
    python = scratch / 'python'
    with zipfile.ZipFile(candidate, 'w', zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
        for path in sorted(python.rglob('*')):
            if path.is_symlink():
                raise RuntimeError('Linked environment member: ' + str(path))
            if not path.is_file() or path.name == '.DS_Store' or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            relative = path.relative_to(scratch).as_posix()
            manifest['files'][relative] = {'sha256': _runtime_digest(path), 'size': path.stat().st_size,
                                           'mode': path.stat().st_mode & 0o777}
            archive.write(path, relative)
        archive.writestr('manifest.json', json.dumps(manifest, indent=2, sort_keys=True) + '\n')



def _reseal_environment_without_finder_metadata(source, data, profile, manifest, report):
    """Repair an already verified archive without reinstalling its dependencies."""
    removed = {name for name in manifest['files'] if PurePosixPath(name).name == '.DS_Store'}
    if not removed:
        return False
    original = _runtime_digest(source)
    with _environment_scratch(source.parent, report, prefix='reseal-',
                              label='Environment Finder metadata repair') as scratch:
        candidate = scratch / source.name
        manifest['files'] = {name: entry for name, entry in manifest['files'].items() if name not in removed}
        manifest['producer_sha256'] = _runtime_digest(Path(__file__))
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(candidate, 'w', allowZip64=True) as clean:
            for name in sorted(manifest['files']):
                info = old.getinfo(name)
                with old.open(info) as incoming, clean.open(info, 'w', force_zip64=True) as outgoing:
                    shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
            clean.writestr('manifest.json', json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        _verify_environment_archive(candidate, data, profile)
        if _runtime_digest(source) != original:
            raise RuntimeError('Environment archive changed during Finder metadata repair')
        candidate.replace(source)
        report(f'[Cinter build] Removed {len(removed)} Finder metadata members from verified archive: {source}')
    return True


def _assemble_environment_in_guest(job, native_root, producer):
    """Run under the managed guest's Python, not on the macOS bind mount.

    The only large transfer out is the ZIP. A completed candidate is retained
    for a retry of the host transfer; disposable assembly attempts are removed.
    The host independently verifies the candidate before committing it.
    """
    system = job['system']
    manifest = job['manifest']
    key = job['key']
    cache = native_root / key
    cache.mkdir(parents=True, exist_ok=True)
    sealed = cache / 'candidate.zip'
    if sealed.is_symlink():
        raise RuntimeError('Linked guest candidate')
    if sealed.is_file() and job.get('reuse', True):
        print('Reusing guest-native sealed candidate: ' + str(sealed), flush=True)
    else:
        if sealed.exists():
            sealed.unlink()
        with tempfile.TemporaryDirectory(prefix='a-', dir=cache) as temporary_root:
            scratch = Path(temporary_root)
            print('Guest-native environment assembly: ' + str(scratch), flush=True)
            python = scratch / 'python'
            api = runpy.run_path(str(producer))
            source = Path(job['interpreter'])
            if _runtime_digest(source) != manifest['inputs']['source_sha256']:
                raise RuntimeError('Guest interpreter input SHA mismatch')
            api['_extract_portable'](source, python)
            exe = api['_binary'](python, system)
            if system != 'win' and not exe.is_file():
                shutil.copy2(python / 'bin/python3', exe)
            if not exe.is_file():
                raise RuntimeError('Target Python executable missing: ' + str(exe))
            # Copy each verified wheel once rather than allowing pip/Wine random
            # reads and metadata lookups across VirtioFS for every installed file.
            wheels = scratch / 'wheels'
            wheels.mkdir()
            for name, digest in manifest['wheels'].items():
                if Path(name).name != name or not name.endswith('.whl'):
                    raise RuntimeError('Unsafe wheel name: ' + name)
                shutil.copy2(Path(job['wheelhouse']) / name, wheels / name)
                if _runtime_digest(wheels / name) != digest:
                    raise RuntimeError('Guest wheel SHA mismatch: ' + name)
            lock = scratch / 'wheels.txt'
            lock.write_text(job['lock'], encoding='utf-8')
            temporary = scratch / 'tmp'; temporary.mkdir()
            def target_path(path):
                value = str(path)
                return 'Z:' + value.replace('/', '\\') if system == 'win' else value
            prefix = ['wine', str(exe)] if system == 'win' else [str(exe)]
            env = dict(os.environ, TMPDIR=str(temporary), TMP=target_path(temporary),
                       TEMP=target_path(temporary), PYTHONDONTWRITEBYTECODE='1',
                       PYTHONNOUSERSITE='1', PIP_NO_CACHE_DIR='1', PIP_NO_INDEX='1')
            for args in (['ensurepip', '--upgrade'],
                         ['pip', '--isolated', '--disable-pip-version-check', '--no-input', 'install',
                          '--no-index', '--no-deps', '--no-compile', '--no-cache-dir', '--require-hashes',
                          '--find-links', target_path(wheels), '-r', target_path(lock)]):
                command = prefix + ['-B', '-I', '-m', *args]
                print('Guest install: ' + ' '.join(command), flush=True)
                subprocess.run(command, cwd=scratch, env=env, check=True)
            if job.get('windows_cairo'):
                _install_windows_cairo(Path(job['windows_cairo']), python, manifest['native_windows_cairo'])
            if job.get('cairo'):
                shutil.copytree(Path(job['cairo']), python / 'native/cairo')
                launcher = scratch / job['entrypoint']
                if launcher.exists() or launcher.is_symlink():
                    raise RuntimeError('Linux environment launcher collides with interpreter input')
                launcher.write_bytes(bytes.fromhex(job['launcher_hex']))
                launcher.chmod(0o755)
            pending = scratch / 'candidate.zip'
            print('Sealing guest-native environment: ' + str(pending), flush=True)
            _seal_environment_archive(scratch, pending, manifest)
            pending.replace(sealed)
    destination = Path(job['destination'])
    # A failed copy never becomes the canonical output. Host verifies every
    # member against the manifest before replacing the existing Build ZIP.
    shutil.copyfile(sealed, destination)
    print('Transferred sealed guest-native archive: ' + str(destination), flush=True)


def _build_foreign_environment(cross, target, work, data, profile, scratch, output, report):
    import inspect
    system = data['inputs']['platform']
    native_work = _environment_native_work(work, data)
    manifest = _environment_candidate_manifest(data, profile)
    job = {'system': system, 'manifest': manifest, 'interpreter': cross.path(Path(target['path'])),
           'wheelhouse': cross.path(work / profile), 'lock': _environment_lock(data['wheels'][profile]),
           'destination': cross.path(scratch / output.name)}
    if data.get('native_windows_cairo'):
        manifest['native_windows_cairo'] = data['native_windows_cairo']
        manifest['scope'] += ', Windows native Cairo DLL package closure'
        job['windows_cairo'] = cross.path(native_work / 'native-windows-cairo')
    if data.get('native_cairo'):
        manifest['native_cairo'] = data['native_cairo']
        manifest['entrypoint'] = _LINUX_ENV_ENTRYPOINT
        manifest['scope'] += ', Linux native Cairo closure and portable Python entrypoint'
        manifest['outstanding'].remove('relocated entry point execution')
        manifest['outstanding'].append('native target entrypoint acceptance and console-script relocation')
        job.update(cairo=cross.path(native_work / 'native-cairo'), entrypoint=_LINUX_ENV_ENTRYPOINT,
                   launcher_hex=_LINUX_ENV_LAUNCHER.hex())
    # Key only exact assembly inputs/recipe, not the transient host output path.
    job['key'] = hashlib.sha256(json.dumps({'manifest': manifest, 'recipe': 'guest-native-v1'},
                                         sort_keys=True).encode()).hexdigest()[:32]
    code = ('import hashlib,json,os,runpy,shutil,subprocess,sys,tempfile,time,zipfile\n'
            'from pathlib import Path\n' + '\n'.join(inspect.getsource(fn) for fn in
            (_runtime_digest, _seal_environment_archive, _install_windows_cairo, _assemble_environment_in_guest)) +
            '\n_assemble_environment_in_guest(json.loads(Path(sys.argv[1]).read_text()), '
            'Path("/cinterwine/home/ServerEnvironments"), Path(sys.argv[1]).with_name("portable_python.py"))\n')
    producer = scratch / 'portable_python.py'
    shutil.copy2(_SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py', producer)
    shutil.copy2(_SERVER_ROOT / 'ServerSDK/Common/Hosting/filesystem.py', scratch / 'filesystem.py')
    config = scratch / 'native-assembly.json'
    script = scratch / 'native-assembly.py'
    script.write_text(code, encoding='utf-8')
    candidate = scratch / output.name
    for reuse in (True, False):
        job['reuse'] = reuse
        config.write_text(json.dumps(job), encoding='utf-8')
        # The explicit wine argument lets the existing runner mount and set
        # up Wine's prefix even though the outer process is Linux Python.
        command = ['python3', '-B', '-u', cross.path(script), cross.path(config), 'wine' if system == 'win' else 'linux']
        report(f'[Cinter build] {system}/{profile}: installing and sealing on the guest-native filesystem')
        result = cross.execute(command, cwd=scratch, timeout=14400, network=False, native_workspace=True,
                               stream_output=True, diagnostic_log=_environment_diagnostic(system, profile + '-install.log'))
        if result.returncode:
            raise RuntimeError(f'{profile} guest assembly failed ({result.returncode}): {result.stdout[-2000:]}')
        try:
            _verify_environment_archive(candidate, data, profile)
        except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
            if not reuse or 'Reusing guest-native sealed candidate:' not in (result.stdout or ''):
                raise
            if candidate.exists():
                candidate.unlink()
            report(f'[Cinter build] Guest candidate rejected ({exc}); rebuilding once')
            continue
        candidate.replace(output)
        report(f'[Cinter build] Python environment candidate: {output} ({output.stat().st_size:,} bytes)')
        return


def _extract_environment_python(api, archive, destination, report):
    """Retry transient filesystem errors from the existing verified extractor.

    The nested portable-Python unpack scratch can race host metadata writers.
    Never interpret a failed extraction/cleanup as successful extraction;
    retry the same producer in an empty destination and discard failed attempts.
    """
    for attempt in range(3):
        try:
            api['_extract_portable'](archive, destination)
            return
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EBUSY) or attempt == 2:
                raise
            if destination.exists() or destination.is_symlink():
                _remove_environment_tree(destination)
            report(f'[Cinter build] Portable Python extraction attempt {attempt + 1} failed ({exc}); retrying verified archive in a fresh tree')
            time.sleep(0.25 * (attempt + 1))


def _build_environments(root, selection, log, *, runtime_only=False):
    """Assemble the two Python environment candidates from Setup's offline wheels."""
    builds = cinterforgeBuildsRootPath()
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    local = {'Darwin': 'mac', 'Linux': 'linux', 'Windows': 'win'}.get(platform.system())
    local_arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'amd64': 'x64', 'x86_64': 'x64'}.get(platform.machine().lower())
    targets = _selected_environment_targets(selection)
    profiles = _selected_profiles(runtime_only)
    acquired = {target: {profile: _profile_inputs(*target, profile, runtime_only) for profile in profiles}
                for target in targets}
    foreign = [target for target in targets if target != (local, local_arch)]
    if foreign and local != 'mac':
        raise RuntimeError('Foreign environment Build requires the existing macOS AMD64 backend')

    def say(message):
        print(message, flush=True); log.write(message + '\n'); log.flush()

    def build_target(system, arch, cross=None):
        for profile in profiles:
            api, target, work, data = acquired[system, arch][profile]
            native_work = _environment_native_work(work, data)
            output = _environment_archive(root, system, arch, profile)
            output.parent.mkdir(parents=True, exist_ok=True)
            previous = None
            if output.is_file():
                try:
                    verified = _verify_environment_archive(output, data, profile)
                except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
                    # Upgrade only from a fully verified earlier payload. Never
                    # strip a changed receipt or bless a corrupt existing member.
                    alternatives = []
                    if system == 'win' and data.get('native_windows_cairo'):
                        alternatives.append(({k: v for k, v in data.items() if k != 'native_windows_cairo'}, 'Windows native Cairo DLLs'))
                    if profile == 'CinterEnv' and data.get('mac_native_relocation_extended'):
                        alternatives.append(({k: v for k, v in data.items() if k != 'mac_native_relocation_extended'},
                                             'Mac extended native path relocation'))
                    if data.get('mac_native_relocation'):
                        alternatives.append(({k: v for k, v in data.items() if k != 'mac_native_relocation'}, 'Mac native path relocation'))
                    if data.get('native_fonts'):
                        alternatives.append(({k: v for k, v in data.items() if k not in ('native_fonts', 'mac_native_relocation')}, 'Mac fonts'))
                    if data.get('native_ocr') and data.get('native_cairo'):
                        alternatives.append(({k: v for k, v in data.items() if k not in ('native_ocr', 'native_fonts', 'mac_native_relocation')},
                                             'Mac OCR and fonts' if data.get('native_fonts') else 'Mac OCR'))
                    for old_data, addition in alternatives:
                        try:
                            previous = _verify_environment_archive(output, old_data, profile)
                            say(f'[Cinter build] Reusing verified installed Python tree and adding {addition}: {output}')
                            break
                        except (OSError, ValueError, KeyError, RuntimeError, zipfile.BadZipFile):
                            pass
                    if previous is None:
                        say(f'[Cinter build] Cannot reuse {output}: {exc}; rebuilding from verified Setup inputs')
                else:
                    if not _reseal_environment_without_finder_metadata(output, data, profile, verified, say):
                        say(f'[Cinter build] Reusing verified Python environment candidate: {output}')
                    continue
            with _environment_scratch(work, say, prefix='assemble-',
                                      label=f'[Cinter build] {system}/{arch} {profile}') as scratch:
                python = scratch / 'python'
                if previous is not None:
                    _safe_extract(output, scratch)
                    if system != 'win':
                        (scratch / _LINUX_ENV_ENTRYPOINT).unlink()
                else:
                    identity = {'inputs': data['inputs'], 'wheels': data['wheels'][profile],
                                'install_recipe': 'isolated-offline-ensurepip-no-compile-v1'}
                    if cross and not _retained_tree(work, profile + '-installed-python', identity, python, say):
                        _build_foreign_environment(cross, target, work, data, profile, scratch, output, say)
                        continue
                    def install_python():
                        _extract_environment_python(api, target['path'], python, say)
                        exe = api['_binary'](python, system)
                        if system != 'win' and not exe.is_file():
                            shutil.copy2(python / 'bin/python3', exe)
                        if not exe.is_file():
                            raise RuntimeError('Target Python executable missing: ' + str(exe))
                        lock = scratch / 'wheels.txt'
                        lock.write_text(_environment_lock(data['wheels'][profile]), encoding='utf-8')
                        target_path = str
                        prefix = [str(exe)]
                        def execute(args):
                            command = prefix + ['-B', '-I', '-m', *args]
                            say('[Cinter build] ' + system + '/' + profile + ': ' + ' '.join(command))
                            env = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                                       PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PIP_NO_CACHE_DIR='1')
                            with subprocess.Popen(command, cwd=scratch, env=env, stdout=subprocess.PIPE,
                                                  stderr=subprocess.STDOUT, text=True, errors='replace') as process:
                                for line in process.stdout:
                                    print(line, end='', flush=True); log.write(line); log.flush()
                                if process.wait():
                                    raise RuntimeError(f'{profile} install failed ({process.returncode})')
                        execute(['ensurepip', '--upgrade'])
                        execute(['pip', '--isolated', '--disable-pip-version-check', '--no-input', 'install',
                                 '--no-index', '--no-deps', '--no-compile', '--no-cache-dir', '--require-hashes',
                                 '--find-links', target_path(work / profile), '-r', target_path(lock)])
                    if not cross:
                        _retained_tree(work, profile + '-installed-python', identity, python, say, produce=install_python)
                manifest = _environment_candidate_manifest(data, profile)
                if data.get('native_windows_cairo'):
                    _install_windows_cairo(native_work / 'native-windows-cairo', python, data['native_windows_cairo'])
                    manifest['native_windows_cairo'] = data['native_windows_cairo']
                    manifest['scope'] += ', Windows native Cairo DLL package closure'
                if data.get('native_cairo'):
                    if previous is None:
                        shutil.copytree(native_work / 'native-cairo', python / 'native/cairo')
                    manifest['native_cairo'] = data['native_cairo']
                    if system == 'mac':
                        if data.get('native_ocr'):
                            if previous is None or not previous.get('native_ocr'):
                                shutil.copytree(native_work / 'native-ocr', python / 'native/ocr')
                            manifest['native_ocr'] = data['native_ocr']
                            manifest['scope'] += ', Mac native OCR (English)'
                        if data.get('native_fonts'):
                            receipt, payload = _environment_fonts(work, data)
                            if receipt != data['native_fonts']:
                                raise RuntimeError('Mac font source changed during Build')
                            for name, content in payload.items():
                                dest = python / 'native/fonts' / name
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(content)
                            manifest['native_fonts'] = receipt
                            manifest['scope'] += ', relocated DejaVu fonts and Fontconfig'
                        _write_mac_environment_entrypoint(python, ocr=bool(data.get('native_ocr')), fonts=bool(data.get('native_fonts')))
                    else:
                        _write_linux_environment_entrypoint(python)
                    manifest['entrypoint'] = _LINUX_ENV_ENTRYPOINT
                    manifest['scope'] += ', ' + ('Mac' if system == 'mac' else 'Linux') + ' native Cairo closure and portable Python entrypoint'
                    manifest['outstanding'].remove('relocated entry point execution')
                    manifest['outstanding'].append('native target entrypoint acceptance and console-script relocation')
                if data.get('mac_native_relocation'):
                    manifest['mac_native_relocation'] = _mac_relocate_native_tree(
                        python, say, extended=profile == 'CinterEnv' and bool(data.get('mac_native_relocation_extended')),
                        previous=previous.get('mac_native_relocation') if previous else None)
                    manifest['scope'] += ', receipted Mac native path relocation'
                candidate = scratch / output.name
                say(f'[Cinter build] Sealing {system}/{arch} {profile}')
                _seal_environment_archive(scratch, candidate, manifest)
                _verify_environment_archive(candidate, data, profile)
                candidate.replace(output)
                say(f'[Cinter build] Python environment candidate: {output} ({output.stat().st_size:,} bytes)')

    for system, arch in targets:
        if (system, arch) == (local, local_arch):
            build_target(system, arch)
    if foreign:
        sys.path.insert(0, str(terminal))
        try:
            from host.lifecycle.amd64_backend import managed_amd64_backend
            from host.windows.windows_environment import WindowsCrossEnvironment
            with managed_amd64_backend(builds, setup=False):
                cross = WindowsCrossEnvironment(builds).ensure_portable_image()
                for system, arch in foreign:
                    build_target(system, arch, cross)
        finally:
            sys.path.remove(str(terminal))


def _environment_output_paths(*paths):
    for path in paths:
        if any(p.is_symlink() for p in (path, *path.parents)) or (path.exists() and not path.is_file()):
            raise RuntimeError('Unsafe generated environment output: ' + str(path))


def _copy_environment_archive(source, destination, verify):
    """Reuse identical bytes; otherwise atomically promote a verified copy."""
    _environment_output_paths(source, destination)
    digest = _runtime_digest(source)
    if destination.is_file() and _runtime_digest(destination) == digest:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    with generated_scratch(prefix='stage-', dir=destination.parent) as tmp:
        candidate = Path(tmp) / destination.name
        shutil.copy2(source, candidate)
        verify(candidate)
        if _runtime_digest(candidate) != digest or _runtime_digest(source) != digest:
            raise RuntimeError('Environment source changed during copy: ' + str(source))
        candidate.replace(destination)
    return True


def _stage_environments(root, selection, report, *, runtime_only=False):
    """Stage only the sealed Build archives, with no dependency install or rebuild."""
    for system, arch in _selected_environment_targets(selection):
        for profile in _selected_profiles(runtime_only):
            _, _, _, data = _profile_inputs(system, arch, profile, runtime_only)
            source = _environment_archive(root, system, arch, profile)
            staged = _environment_archive(root / 'Staged' / RUNTIME_VERSION, system, arch, profile)
            _environment_output_paths(source, staged)
            verify = lambda path: _verify_environment_archive(path, data, profile)
            verify(source)
            changed = _copy_environment_archive(source, staged, verify)
            report(f'[Cinter stage] Python environment {"staged" if changed else "CURRENT"}: {staged}')


# Run real compiled operations in the staged target, not import-only checks.
_MAC_NUMBA_OMP_PROBE = """import torch, numba, numpy as np
from numba import njit, prange
numba.config.THREADING_LAYER = 'omp'
numba.set_num_threads(min(2, numba.config.NUMBA_NUM_THREADS))
@njit(parallel=True)
def squares(a):
    out = np.empty_like(a)
    for i in prange(len(a)):
        out[i] = a[i] * a[i]
    return out
x = np.arange(128, dtype=np.float64)
if not np.array_equal(squares(x), x*x) or numba.threading_layer() != 'omp':
    raise RuntimeError('Native Numba OpenMP execution failed')
print('Mac Numba OpenMP parallel execution PASS')
"""

_MAC_MESHLAB_PROBE = """import ctypes, os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import numpy as np
import pymeshlab
# Force dyld to resolve the exact previously missing SharpYUV edges, not
# merely whichever image formats MeshLab happens to use in this operation.
frameworks = Path(sys.prefix) / 'lib/python3.11/site-packages/pymeshlab/Frameworks'
for name in ('libwebp.7.dylib', 'libwebpdemux.2.dylib', 'libwebpmux.3.dylib'):
    ctypes.CDLL(str(frameworks / name))
vertices = np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]])
faces = np.array([[0,2,1],[0,1,3],[0,3,2],[1,2,3]], dtype=np.int32)
ms = pymeshlab.MeshSet()
ms.add_mesh(pymeshlab.Mesh(vertex_matrix=vertices, face_matrix=faces), 'tetrahedron')
with tempfile.TemporaryDirectory() as temp:
    obj = str(Path(temp) / 'mesh.obj')
    ms.save_current_mesh(obj)
    loaded = pymeshlab.MeshSet()
    loaded.load_new_mesh(obj)
    mesh = loaded.current_mesh()
    if mesh.vertex_number() != 4 or mesh.face_number() != 4:
        raise RuntimeError('Native MeshLab OBJ roundtrip failed')
print('Mac MeshLab SharpYUV loading and OBJ roundtrip PASS')
"""


_ENV_TEST_SCHEMA = 'cinterforge.python-environment.test.v1'
_ENV_PUBLISH_SCHEMA = 'cinterforge.python-environment.distribution.v1'


def _environment_test_receipt(root, system, arch, profile):
    return root / 'Staged' / RUNTIME_VERSION / 'Environments' / system / arch / (profile + '.test.json')


def _write_environment_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with generated_scratch(prefix='receipt-', dir=path.parent) as scratch:
        temporary = Path(scratch) / path.name
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        temporary.replace(path)


def _mac_optional_backend_edges():
    """Exact missing backend edges from the accepted Drop 32 audit inventory.

    These are not claimed to work. Only these known CinterEnv references may
    remain as disclosed beta limitations; no path or architecture exemptions.
    """
    result = {(_MAC_SITE + 'open3d/cpu/open3d_tf_ops.dylib', '@rpath/libtensorflow_framework.2.dylib')}
    for name in ('_torchaudio_sox.so', 'libtorchaudio_sox.so'):
        result.add((_MAC_SITE + 'torchaudio/lib/' + name, '@rpath/libsox.dylib'))
    for generation in (4, 5, 6):
        for name in (f'_torio_ffmpeg{generation}.so', f'libtorio_ffmpeg{generation}.so'):
            for library, major in (('avutil', 52+generation), ('avcodec', 54+generation),
                                   ('avformat', 54+generation), ('avdevice', 54+generation),
                                   ('avfilter', 3+generation)):
                result.add((_MAC_SITE + 'torio/lib/' + name, f'@rpath/lib{library}.{major}.dylib'))
    return result


def _environment_native_status(system, profile, audit=None):
    """Keep genuine native errors fatal; describe the tested environment scope."""
    limitations = ['Full application integration is not part of this environment Test.',
                   'Complete dynamic native isolation and clean-machine acceptance not established.']
    details = {'static_native_audit': 'not-run', 'maximum_recorded_minimum_os': None,
               'unavailable_optional_backend_edges': [], 'limitations': limitations}
    if system == 'mac':
        if audit is None:
            raise RuntimeError('Missing Mac native audit')
        allowed = _mac_optional_backend_edges() if profile == 'CinterEnv' else set()
        unexpected = [edge for edge in audit['unresolved_runpaths']
                      if (edge['image'], edge['path']) not in allowed]
        if audit['issues'] or unexpected:
            raise RuntimeError('Mac native closure has unexpected path, architecture or dependency issues')
        details.update(static_native_audit='known-optional-backends-only' if audit['unresolved_runpaths'] else 'clean',
                       maximum_recorded_minimum_os=audit['maximum_recorded_minimum_os'],
                       unavailable_optional_backend_edges=audit['unresolved_runpaths'])
        if audit['unresolved_runpaths']:
            limitations.append('Open3D TensorFlow and/or TorchAudio SoX/FFmpeg backends have unresolved libraries; see exact edges.')
        limitations.append('Support below the recorded maximum macOS deployment minimum is not established.')
    else:
        limitations.append('Full ELF/DLL closure and native OCR/font packaging are not established for this target.')
    return details


def _environment_acceptance(root, system, arch, profile, staged, digest, status):
    if _runtime_digest(staged) != digest:
        raise RuntimeError('Staged environment changed during Test')
    probes = ['relocated Python', 'pip check', 'runtime imports', 'native V8']
    if system in ('mac', 'linux', 'win'):
        probes.append('bundled Cairo SVG')
    if system == 'mac':
        probes.extend(['bundled Tesseract English OCR/TSV', 'bundled fonts', 'NumPy/SciPy'])
        if profile == 'CinterEnv':
            probes.extend(['PyTorch/torchvision CPU', 'Numba OpenMP', 'MeshLab OBJ'])
    return {'schema': _ENV_TEST_SCHEMA, 'version': RUNTIME_VERSION,
            'platform': system, 'arch': arch, 'profile': profile,
            'archive_sha256': digest, 'bytes': staged.stat().st_size,
            'test_producer_sha256': _runtime_digest(Path(__file__)),
            'tested_utc': datetime.now(timezone.utc).isoformat(),
            'scope': 'relocated environment execution', 'result': 'pass',
            'native_status': status, 'passed_probes': probes, 'standalone_endstone_accepted': False}


def _verified_environment_acceptance(root, system, arch, profile, data, *, require_current_craftu=False):
    staged, receipt = _verified_staged_environment_acceptance(
        root, system, arch, profile, data, require_current_craftu=require_current_craftu)
    built = _environment_archive(root, system, arch, profile)
    _environment_output_paths(built)
    _verify_environment_archive(built, data, profile)
    if _runtime_digest(built) != receipt['archive_sha256']:
        raise RuntimeError('Staged environment differs from Build')
    return staged, receipt


def _verified_staged_environment_acceptance(root, system, arch, profile, data, *, require_current_craftu=False):
    staged = _environment_archive(root / 'Staged' / RUNTIME_VERSION, system, arch, profile)
    receipt_path = _environment_test_receipt(root, system, arch, profile)
    _environment_output_paths(staged, receipt_path)
    staged_manifest = _verify_environment_archive(staged, data, profile)
    digest = _runtime_digest(staged)
    if not receipt_path.is_file():
        raise RuntimeError(f'Missing environment Test receipt; run ./Cinter test {system}')
    receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
    if not isinstance(receipt, dict):
        raise RuntimeError('Invalid environment Test receipt')
    fields = {'schema': _ENV_TEST_SCHEMA, 'version': RUNTIME_VERSION,
              'platform': system, 'arch': arch, 'profile': profile,
              'archive_sha256': digest, 'bytes': staged.stat().st_size,
              'scope': 'relocated environment execution', 'result': 'pass',
              'standalone_endstone_accepted': False}
    if (any(receipt.get(key) != value for key, value in fields.items()) or
            receipt.get('test_producer_sha256') not in (_runtime_digest(Path(__file__)), *_ENVIRONMENT_ORCHESTRATION_PRODUCERS, 'd068633d7ab38214e096cc4215716a9bb9e0d218d540b11473852c6edd20f998', 'c15993058fe8f12242e66c0fdfc438f1e834a6a8849000173b8693f328b8c1ed', '3af094f4c0d19800a5d3b590997b2232330e825734d984392a5ad0730f5d105d', 'd3b71c81e3f1bc5c4eaa1ff67af0ee12ad81c650bb75c29e022abd91543edeb1', '685b1b5779ce50013d3933d982bb09048ff74b02226ba4c60c0a7739f1955d71',  '928820bc55124addf31a008c9a9e9476b0cf00e666e33d0edf9c6c4076c9cc68', 'e78848432577faafa6c0612cda6983b240aa7cacb7ac3cdeb8b29b7f4ea07f0a', 'f8027fd6e605a8f5fe856328a29b88248338f09cb137e39b1b5843d16584b899', '71f3b949a1dce5dc43d15654771e0ff69d1d7d66427c493e4070012a68003f6c', 'e880665790bcb2b586527f7a5911d61617fd9ae9ec6f44d89d44d00621dc2645', 'a8c84f4d1615db7b6b2f88a7511ed84c9d30a33b9ebfddb1aca6d6f42f4e4861', 'b691e9c57c4df63606862c3cf88199494a4a003ba23b609a3e0bb238d202a757', '82577cd1ed380a0fecd41a7f5c001b4ab9be78933dbcbba49504cd02229407a7', '4ab8067bd3a8bf007a08bdceb68f7a3b0f80fa6aeecf1ada67ff6033706bdbf3', '38cffe7735f0aa50f930a0b1d4eaf2febe3438a0313321983e33afeae7542a8a', 'f47f2f888e84069091d1df86d07d5504ea091e9a65c038939599ad52b2c3391a', '57b197c3827144f38456cade0148bdff8901ab39732e50d824e74877e86b5ff3',
                                '38b0d4ddd62dd3982f7723cbe8659d3d26bef70c0033bab74cd3a8991f60919d',
                                '5a06d003dd5d5195a195412ef0ffd70d2837fb119fbbd03a17c1ae4609a50302',
                                '11d69b47fe51a039bf15ff4f54005634be70093fecd7a0c1637ac63002f049df')):
        raise RuntimeError(f'Stale environment Test receipt; run ./Cinter test {system}')
    if profile == 'RuntimeEnv':
        if _DIALOGUE_SMOKE_PROBE not in receipt.get('passed_probes', []):
            raise RuntimeError(f'Missing Standard Brain conversation Test receipt; run ./Cinter test {system}')
        if _CRAFTU_SMOKE_PROBE not in receipt.get('passed_probes', []):
            raise RuntimeError(f'Missing CraftU compile/play Test receipt; run ./Cinter test {system}')
        from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
        story_pipeline.validate_environment(staged_manifest, system, arch)
        # Legacy receipts prove execution but did not bind the external story.
        # Keep their previous publication contract; incremental Test requires
        # the source identity. New receipts always bind it for both operations.
        if require_current_craftu or 'craftu_sha256' in receipt:
            source = _craftu_source(cinterforgeBuildsRootPath())
            if (not source.is_file() or source.is_symlink() or
                    receipt.get('craftu_sha256') != _runtime_digest(source)):
                raise RuntimeError(f'Stale or missing CraftU source identity; run ./Cinter test {system}')
    status = receipt['native_status']
    if not isinstance(status, dict) or not status.get('limitations'):
        raise RuntimeError('Missing scoped environment limitations')
    return staged, receipt


def _verify_public_environment(key, size, digest, report):
    from urllib.error import HTTPError
    from urllib.parse import quote
    url = 'https://cinterforge.ucreg.io/' + quote(key, safe='/')
    request = urllib.request.Request(url, headers={'User-Agent': 'CinterForgeServer/' + RUNTIME_VERSION,
                                                  'Cache-Control': 'no-cache', 'Accept': '*/*'})
    report('[Cinter publish] Verifying public CDN: ' + url)
    remote_hash = hashlib.sha256(); remote_size = 0
    try:
        with urllib.request.urlopen(request, timeout=90) as stream:
            for block in iter(lambda: stream.read(1024*1024), b''):
                remote_hash.update(block); remote_size += len(block)
                if remote_size > size:
                    raise RuntimeError('Unexpected public environment length: ' + url)
    except HTTPError as error:
        headers = error.headers or {}
        raise RuntimeError(f'Public CDN GET failed HTTP {error.code}: {url}; '
                           f'CF-Ray={headers.get("CF-Ray", "unavailable")}, '
                           f'CF-Mitigated={headers.get("CF-Mitigated", "unavailable")}; '
                           'authenticated R2 verification passed. Check custom-domain access rules; retry Publish.') from error
    if remote_size != size or remote_hash.hexdigest() != digest:
        raise RuntimeError('Public environment SHA-256 mismatch: ' + url)


def _endstone_provider():
    return runpy.run_path(str(_SERVER_ROOT / 'ServerSDK/Bedrock/Display/provider.py'))


def _publish_endstone_wheels(r2, cfg, inputs, report, *, public):
    """Publish raw wheel bytes under the fixed Setup acquisition keys."""
    prefix = _endstone_provider()['ENDSTONE_OBJECT_PREFIX']
    existing = r2._list_remote(cfg, prefix)
    for source, digest in inputs:
        key = f'{prefix}/{source.name}'
        size = source.stat().st_size
        if _runtime_digest(source) != digest:
            raise RuntimeError('Endstone wheel changed during publication: ' + str(source))
        if source.name not in existing:
            r2._put_file(cfg, key, source)
        with generated_scratch(prefix='verify-', dir=source.parent) as scratch:
            checked = Path(scratch) / source.name
            r2._get_file(cfg, key, checked, expected_size=size)
            if _runtime_digest(checked) != digest:
                raise RuntimeError('R2 Endstone wheel SHA-256 mismatch: ' + key)
        if public:
            r2.purge_bucket_cache(cfg)
            _verify_public_environment(key, size, digest, report)
        report('[Cinter publish] Verified Endstone wheel: ' + key)


def _publish_sdk_archive(r2, cfg, sdk_archive, prefix, channel, report):
    """Use the same SDK object keys and verification as environment publication."""
    target_prefix = prefix + '/ServerSDK'
    digest = _runtime_digest(sdk_archive)
    size = sdk_archive.stat().st_size
    key = f'{target_prefix}/{digest}/{sdk_archive.name}'
    existing = r2._list_remote(cfg, target_prefix)
    if existing.get(f'{digest}/{sdk_archive.name}', {}).get('size') != size:
        r2._put_file(cfg, key, sdk_archive)
    with generated_scratch(prefix='verify-', dir=sdk_archive.parent) as scratch:
        checked = Path(scratch)/sdk_archive.name
        r2._get_file(cfg, key, checked, expected_size=size)
        if _runtime_digest(checked) != digest:
            raise RuntimeError('R2 ServerSDK SHA-256 mismatch: ' + key)
    manifest = sdk_archive.parent/'manifest.json'
    _write_environment_json(manifest, {'schema': 'cinterforge.server-sdk.distribution.v1',
        'channel': channel, 'version': RUNTIME_VERSION,
        'artifact': {'key': key, 'bytes': size, 'sha256': digest}})
    manifest_key = target_prefix + '/manifest.json'
    if channel == 'beta':
        r2.purge_bucket_cache(cfg)
        _verify_public_environment(key, size, digest, report)
    if ('manifest.json' not in existing or
            r2._request(cfg, 'GET', key=manifest_key)[2] != manifest.read_bytes()):
        r2._put_file(cfg, manifest_key, manifest)
    _, _, payload = r2._request(cfg, 'GET', key=manifest_key)
    if hashlib.sha256(payload).hexdigest() != _runtime_digest(manifest):
        raise RuntimeError('R2 ServerSDK manifest mismatch: ' + manifest_key)
    r2.purge_bucket_cache(cfg)
    if channel == 'beta':
        _verify_public_environment(manifest_key, manifest.stat().st_size, _runtime_digest(manifest), report)
    report(f'[Cinter publish] PASS {channel} ServerSDK: {manifest_key}')


def publish_sdk(channel, report=print):
    """Independent publication of the current platform-neutral ServerSDK."""
    if channel not in ('internal', 'beta', 'release', 'interserver'):
        raise ValueError('SDK channel must be internal, beta, release or interserver')
    if os.environ.get('CINTERFORGE_SETUP_DISABLE_UPLOADS') == '1':
        raise RuntimeError('Publishing disabled on Setup/test machine')
    root = cinterforgeServerBuildsRootPath()
    _require_current_server_sdk(root, staged=True)
    from cf.build_cinterforge.runtime import server_sdk
    archive = server_sdk.publication_archive(root/'ServerSDK',
        root/'Distribution'/channel/'ServerSDK/ServerSDK.zip')
    if channel == 'interserver':
        # The configured SSH deployment is owned by CraftMaster. Reuse its
        # existing authenticated controller transfer, not a second SSH stack.
        craftmaster = cinterforgeSiblingRepoPath('cinterforge-craftmaster')
        subprocess.run([str(craftmaster/'Cinter'), 'deploy-serversdk', 'interserver', str(archive)], check=True)
        return
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    sys.path.insert(0, str(terminal))
    try:
        from host.publishing import cloudflare_r2_sync as r2
        config = Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or
                      os.environ.get('CINTER_CLOUDFLARE_CONFIG') or
                      str(Path.home() / 'cfdev/config.json')).expanduser()
        cfg = r2._load_config(config, 'auto', required_bucket='cdn-assets-dev' if channel == 'internal' else 'cinterforge')
        r2._cache_purge_settings(cfg)
        prefix = 'CinterForgeServer/Distribution' + ('/beta' if channel == 'beta' else '')
        _publish_sdk_archive(r2, cfg, archive, prefix, channel, report)
    finally:
        sys.path.remove(str(terminal))


def _publish_environments(root, selection, channel, report, *, runtime_only=False):
    """Publish Server environments, SDK and pinned raw Endstone acquisition inputs."""
    # Validate every selected archive before making any remote change.
    targets = {}
    for system, arch in _selected_environment_targets(selection):
        targets[system, arch] = []
        for profile in _selected_profiles(runtime_only):
            _, _, _, data = _profile_inputs(system, arch, profile, runtime_only)
            targets[system, arch].append(_verified_environment_acceptance(root, system, arch, profile, data))
    if channel != 'dryrun' and any(receipt.get('profile') == 'RuntimeEnv' and _CRAFTU_SMOKE_PROBE in receipt.get('passed_probes', [])
                                   for artifacts in targets.values() for _, receipt in artifacts):
        from cf.ifserver.maintenance.install.glulxe_wasm_install import require_redistribution_review
        require_redistribution_review(report=report)
    # The current Test contract is intentionally scoped beta acceptance. Do
    # not advertise untested older OS support or complete isolation as release.
    if channel == 'release' and any(receipt['native_status']['limitations']
                                    for artifacts in targets.values() for _, receipt in artifacts):
        raise RuntimeError('Production environment release requires clean-machine and full native environment acceptance; use beta for the current scoped Test receipts')
    if channel != 'dryrun' and os.environ.get('CINTERFORGE_SETUP_DISABLE_UPLOADS') == '1':
        raise RuntimeError('Publishing disabled on Setup/test machine')
    from cf.build_cinterforge.runtime import server_sdk
    sdk_archive = server_sdk.publication_archive(root/'ServerSDK',
        root/'Distribution'/channel/'ServerSDK/ServerSDK.zip')
    endstone_inputs = _endstone_provider()['endstone_inputs'](cinterforgeBuildsRootPath())
    # Reuse the existing shared Terminal transport (same owner dependency as
    # portable Python and managed AMD64 runner). No application install needed.
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    sys.path.insert(0, str(terminal))
    try:
        from host.publishing import cloudflare_r2_sync as r2
        config = Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or
                      os.environ.get('CINTER_CLOUDFLARE_CONFIG') or
                      str(Path.home() / 'cfdev/config.json')).expanduser()
        prefix = 'CinterForgeServer/Distribution'
        if channel == 'dryrun':
            for bucket in ('cdn-assets-dev', 'cinterforge'):
                cfg = r2._load_config(config, 'auto', required_bucket=bucket)
                r2._list_remote(cfg, prefix)
            report('[Cinter publish] DRYRUN PASS: verified scoped environment receipts and ServerSDK; zero uploads')
            return
        bucket = 'cdn-assets-dev' if channel == 'internal' else 'cinterforge'
        cfg = r2._load_config(config, 'auto', required_bucket=bucket)
        r2._cache_purge_settings(cfg)
        _publish_endstone_wheels(r2, cfg, endstone_inputs, report, public=(bucket == 'cinterforge'))
        if channel == 'beta':
            prefix += '/beta'
        # Per-target manifest avoids overwriting another platform's index.
        for (system, arch), artifacts in targets.items():
            target_prefix = f'{prefix}/Environments/{system}/{arch}'
            local = root / 'Distribution' / channel / 'Environments' / system / arch
            local.mkdir(parents=True, exist_ok=True)
            document = {'schema': _ENV_PUBLISH_SCHEMA, 'version': RUNTIME_VERSION,
                        'channel': channel, 'platform': system, 'arch': arch,
                        'scope': 'tested Python environments; not standalone Endstone', 'artifacts': {}}
            existing = r2._list_remote(cfg, target_prefix)
            if runtime_only and 'manifest.json' in existing:
                _, _, payload = r2._request(cfg, 'GET', key=target_prefix + '/manifest.json')
                prior_document = json.loads(payload)
                if (any(prior_document.get(k) != document[k] for k in ('schema', 'version', 'channel', 'platform', 'arch')) or
                        not isinstance(prior_document.get('artifacts'), dict) or
                        set(prior_document['artifacts']) - set(_ENVIRONMENT_PROFILES)):
                    raise RuntimeError('Cannot safely merge RuntimeEnv into existing environment manifest: ' + target_prefix)
                # Preserve the independently published CinterEnv entry verbatim.
                document['artifacts'].update(prior_document['artifacts'])
            with generated_scratch(prefix='publish-', dir=local) as scratch:
                for source, receipt in artifacts:
                    digest = receipt['archive_sha256']
                    size = receipt['bytes']
                    if source.stat().st_size != size or _runtime_digest(source) != digest:
                        raise RuntimeError('Environment changed during publication: ' + str(source))
                    # Content-addressed ZIPs keep the previous manifest usable
                    # until the new, authenticated manifest is committed.
                    key = f'{target_prefix}/{digest}/{source.name}'
                    prior = existing.get(f'{digest}/{source.name}')
                    if prior and prior.get('size') == size:
                        report('[Cinter publish] Reusing existing content-addressed R2 object: ' + key)
                    else:
                        r2._put_file(cfg, key, source)
                    checked = Path(scratch) / source.name
                    r2._get_file(cfg, key, checked, expected_size=size)
                    if _runtime_digest(checked) != digest:
                        raise RuntimeError('R2 environment SHA-256 mismatch: ' + key)
                    checked.unlink()
                    if channel == 'beta':
                        r2.purge_bucket_cache(cfg)
                        _verify_public_environment(key, size, digest, report)
                    document['artifacts'][receipt['profile']] = {'key': key, 'bytes': size, 'sha256': digest,
                                                                  'test': receipt}
                    report('[Cinter publish] Verified environment upload: ' + key)
                manifest = local / 'manifest.json'
                _write_environment_json(manifest, document)
                key = target_prefix + '/manifest.json'
                r2._put_file(cfg, key, manifest)
                _, _, payload = r2._request(cfg, 'GET', key=key)
                if hashlib.sha256(payload).hexdigest() != _runtime_digest(manifest):
                    raise RuntimeError('R2 environment manifest mismatch: ' + key)
                r2.purge_bucket_cache(cfg)
                if channel == 'beta':
                    _verify_public_environment(key, manifest.stat().st_size, _runtime_digest(manifest), report)
                report(f'[Cinter publish] PASS {channel} {system}/{arch}: {key}')
        _publish_sdk_archive(r2, cfg, sdk_archive, prefix, channel, report)
    finally:
        sys.path.remove(str(terminal))



_HOSTING_SCHEMA = 'cinterforge.bedrock-hosting.distribution.v1'
_HOSTING_NAME = 'BedrockHosting.zip'
_HOSTING_SCOPE = 'standalone Bedrock deployment candidate; native client acceptance pending'


def _hosting_bundle_manifest(path, system, arch, *, expected=None):
    """Verify every packaged byte, mode and explicit platform scope."""
    import stat
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if len(names) != len(set(n.casefold() for n in names)):
            raise RuntimeError('Duplicate hosting bundle member')
        doc = json.loads(z.read('manifest.json'))
        fields = {'schema': _HOSTING_SCHEMA, 'version': RUNTIME_VERSION, 'platform': system,
                  'arch': arch, 'scope': _HOSTING_SCOPE, 'standalone_endstone_accepted': False}
        files = doc.get('files')
        if (any(doc.get(k) != v for k, v in fields.items()) or not isinstance(files, dict) or
                set(names) != set(files) | {'manifest.json'} or
                (expected is not None and doc != expected)):
            raise RuntimeError('Hosting bundle manifest mismatch')
        provider_target = 'win' if system == 'win' else 'linux'
        required = {'deployment.zip', 'launch.py', 'provider/receipt.json',
                    'provider/' + ('endstone_mediaplayer.dll' if provider_target == 'win' else 'endstone_mediaplayer.so'),
                    'provider/' + ('python/python.exe' if provider_target == 'win' else 'python/bin/python3')}
        if system == 'mac':
            required |= {'guest/' + name for name in ('run-mac-bds.sh', 'CinterBDSVM', 'CinterBDSNetRelay',
                'cinter-bds-kernel', 'cinter-bds-initrd.img', 'cinter-bds-cmdline',
                'GuestRuntime/glibc-x86_64/ld-linux-x86-64.so.2', 'GuestRuntime/cinter-nethernet-probe')}
        if not required <= set(files) or sum(z.getinfo(n).file_size for n in names) > 8*1024**3:
            raise RuntimeError('Incomplete or oversized hosting bundle')
        for name, entry in files.items():
            rel = PurePosixPath(name)
            info = z.getinfo(name); mode = info.external_attr >> 16
            if (name != rel.as_posix() or rel.is_absolute() or '..' in rel.parts or '\\' in name or ':' in name or
                    not stat.S_ISREG(mode) or info.file_size != entry['size'] or mode & 0o777 != entry['mode'] or
                    rel.name.lower() in ('bedrock_server', 'bedrock_server.exe') or
                    rel.name.lower().startswith('bedrock-server-') or
                    not (name in ('deployment.zip', 'launch.py') or name.startswith('provider/') or
                         (system == 'mac' and name.startswith('guest/')))):
                raise RuntimeError('Unsafe hosting bundle member: ' + name)
            with z.open(info) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != entry['sha256']:
                    raise RuntimeError('Hosting member SHA mismatch: ' + name)
    return doc


def _assemble_hosting_bundle(root, system, arch, local, report):
    """Compose existing owner outputs only; never download BDS or build Terminal."""
    builds = cinterforgeBuildsRootPath()
    built = root / ('CinterForgeRuntime-' + RUNTIME_VERSION + '.zip')
    staged = root / 'Staged' / RUNTIME_VERSION / built.name
    for source in (built, staged):
        if not source.is_file() or any(part.is_symlink() for part in (source, *source.parents)):
            raise RuntimeError('Missing or linked Server deployment candidate: ' + str(source))
    manifest = _verify_runtime_candidate(staged)
    pins = manifest['provider_pins']
    if (any(manifest.get(k) != v for k,v in {'endstone':'0.11.17.dev128','mediaplayer':'2.3.1','endweave':'0.7.0','sdk':'0.1.0','bds':'1.26.65.1'}.items()) or
            not {'terminal_mount.py','CinterForgeBedrockAccess.py'} <= manifest['files'].keys()):
        raise RuntimeError('Incompatible standalone deployment inputs')
    if _runtime_digest(built) != _runtime_digest(staged):
        raise RuntimeError('Server deployment Build and Stage differ')
    target = 'win' if system == 'win' else 'linux'
    provider = builds / 'Applications/CinterForgeServer/Dependencies/BedrockDisplay' / target
    receipt = provider / 'receipt.json'
    if not receipt.is_file() or any(part.is_symlink() for part in (receipt, *receipt.parents)):
        raise RuntimeError('Missing or linked Server display provider receipt: ' + str(receipt))
    meta = json.loads(receipt.read_text('utf-8'))
    pin = pins['endstone_and_mediaplayer'][target]
    expected = {'schema': 'cinterforge.terminal.bedrock-display.v1', 'target': target,
                'endstone': '0.11.17.dev128', 'mediaplayer': '2.3.1', 'endweave': manifest['endweave'],
                'endweave_wheel_sha256': pins['endweave'][target][1], 'endstone_artifact_sha256': pin[1],
                'provider_sha256': pin[3], 'sdk_sha256': pins['sdk_archive'][1]}
    if any(meta.get(k) != v for k,v in expected.items()):
        raise RuntimeError('Server provider receipt differs from Server deployment pins')
    access = runpy.run_path(str(_SERVER_ROOT / 'ServerSDK/Bedrock/CinterForgeBedrockAccess.py'))
    if pins['bds_archive_sha256'][target] != access['compatible_bds_entry'](target)['sha256']:
        raise RuntimeError('Standalone deployment official Bedrock pin mismatch')
    access['_display_provider_members'](provider, meta, target)
    sources = {'deployment.zip': staged, 'launch.py': _SERVER_ROOT / 'ServerSDK/Bedrock/Display/launch.py',
               'provider/receipt.json': provider / 'receipt.json'}
    sources.update({'provider/' + n: provider / n for n in meta['files'] if not access['display_generated_member'](n)})
    if system == 'mac':
        from ServerSDK.Bedrock.Hosting.LinuxKit.lifecycle import verify_guest
        guest = verify_guest()
        if guest.resolve() != (builds / 'Applications/CinterForgeServer/Dependencies/LinuxKit/mac/arm64').resolve():
            raise RuntimeError('Unexpected Server LinuxKit owner path')
        for path in sorted(guest.rglob('*')):
            relative = path.relative_to(guest)
            if any(part == '.DS_Store' or part.startswith('._') or part in ('__MACOSX','__pycache__') for part in relative.parts):
                continue
            if path.is_symlink():
                raise RuntimeError('Linked LinuxKit hosting member: ' + str(path))
            if path.is_file():
                sources['guest/' + relative.as_posix()] = path
    files = {}
    for name, source in sources.items():
        if (not source.is_file() or source.is_symlink() or PurePosixPath(name).name.lower() in ('bedrock_server', 'bedrock_server.exe')
                or PurePosixPath(name).name.lower().startswith('bedrock-server-')):
            raise RuntimeError('Missing, linked or prohibited hosting input: ' + str(source))
        files[name] = {'sha256': _runtime_digest(source), 'size': source.stat().st_size, 'mode': source.stat().st_mode & 0o777}
    doc = {'schema': _HOSTING_SCHEMA, 'version': RUNTIME_VERSION, 'platform': system, 'arch': arch,
           'scope': _HOSTING_SCOPE, 'standalone_endstone_accepted': False, 'files': files}
    local.mkdir(parents=True, exist_ok=True)
    archive = local / _HOSTING_NAME
    if archive.is_file() and not archive.is_symlink():
        try:
            _hosting_bundle_manifest(archive, system, arch, expected=doc)
            report('[Cinter publish] Reusing verified Bedrock hosting bundle: ' + str(archive))
            return archive
        except (OSError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile):
            pass
    if archive.is_symlink():
        raise RuntimeError('Linked hosting archive: ' + str(archive))
    with _environment_scratch(local, report, prefix='hosting-', label='Hosting bundle') as scratch:
        pending = scratch / _HOSTING_NAME
        with zipfile.ZipFile(pending, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, source in sorted(sources.items()):
                z.write(source, name)
            z.writestr('manifest.json', json.dumps(doc, indent=2, sort_keys=True) + '\n')
        _hosting_bundle_manifest(pending, system, arch, expected=doc)
        pending.replace(archive)
    return archive


def _publish_hosting_candidates(root, selection, channel, report):
    """Independent beta-only hosting distribution; never claim Endstone Test."""
    if channel != 'beta':
        return
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    sys.path.insert(0, str(terminal))
    try:
        from host.publishing import cloudflare_r2_sync as r2
        config = Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or
                      os.environ.get('CINTER_CLOUDFLARE_CONFIG') or str(Path.home() / 'cfdev/config.json')).expanduser()
        cfg = r2._load_config(config, 'auto', required_bucket='cinterforge')
        r2._cache_purge_settings(cfg)
        for system, arch in _selected_environment_targets(selection):
            prefix = f'CinterForgeServer/Distribution/beta/Bedrock/{system}/{arch}'
            local = root / 'Distribution/beta/Bedrock' / system / arch
            source = _assemble_hosting_bundle(root, system, arch, local, report)
            digest = _runtime_digest(source); size = source.stat().st_size
            key = f'{prefix}/{digest}/{source.name}'
            existing = r2._list_remote(cfg, prefix).get(f'{digest}/{source.name}')
            if not existing or existing.get('size') != size:
                r2._put_file(cfg, key, source)
            checked = local / (digest + '-remote.zip')
            if not checked.is_file() or checked.stat().st_size != size or _runtime_digest(checked) != digest:
                r2._get_file(cfg, key, checked, expected_size=size)
            if _runtime_digest(checked) != digest:
                raise RuntimeError('R2 hosting bundle SHA mismatch: ' + key)
            r2.purge_bucket_cache(cfg)
            _verify_public_environment(key, size, digest, report)
            manifest = local / 'manifest.json'
            _write_environment_json(manifest, {'schema': _HOSTING_SCHEMA, 'version': RUNTIME_VERSION,
                'platform': system, 'arch': arch, 'scope': _HOSTING_SCOPE, 'standalone_endstone_accepted': False,
                'artifact': {'key': key, 'sha256': digest, 'bytes': size}})
            r2._put_file(cfg, prefix + '/manifest.json', manifest)
            _, _, payload = r2._request(cfg, 'GET', key=prefix + '/manifest.json')
            if hashlib.sha256(payload).hexdigest() != _runtime_digest(manifest):
                raise RuntimeError('R2 hosting manifest mismatch')
            r2.purge_bucket_cache(cfg)
            _verify_public_environment(prefix + '/manifest.json', manifest.stat().st_size, _runtime_digest(manifest), report)
            report(f'[Cinter publish] PASS beta {system}/{arch} standalone Bedrock hosting candidate (not native accepted)')
    finally:
        sys.path.remove(str(terminal))

_CRAFTU_SMOKE_PROBE = 'Standalone Inform 6.44 compile; CraftU Glulx release compile and Glulxe north command'
_DIALOGUE_SMOKE_PROBE = 'RiveScript Standard Brain offline conversation and player isolation'


def _craftu_source(builds):
    from cf.ifserver.data.project_paths import story_root
    return (story_root() / 'STORY-CraftMaster-University/Source'
            / 'CraftMaster University.inform/Source/story.ni')


def _foreign_if_smoke(python_root):
    """One real offline compile/play of the current CraftU source in RuntimeEnv."""
    import os, sys, re, runpy
    from pathlib import Path
    p = Path(python_root)
    bundle = p / 'iftoolchain'
    server = bundle / 'CinterForgeServer'
    work = p.parent / 'IFAcceptance'
    source = work / 'story.ni'
    output = work / 'craftu.ulx'
    for key in ('CINTERFORGE_INFORM7_COMPILE', 'CINTERFORGE_INF7', 'CINTERFORGE_IF_TOOL_BIN'):
        os.environ.pop(key, None)
    os.environ.update(CINTERFORGE_IF_TOOLCHAIN_ROOT=str(bundle),
                      CINTERFORGE_STORAGE_ROOT=str(work),
                      CINTERFORGE_IF_RUNTIME_ROOT=str(bundle / 'Tools'),
                      CINTERFORGE_INFORM_HOME=str(bundle / 'Tools/Inform7'),
                      CINTERFORGE_IF_BROWSER_CODE_ROOT=str(server / 'cf/ifserver/resources/Code'))
    sys.path.insert(0, str(server))
    from cf.ifserver.maintenance.update_data import compile_inform6, compile_ni_glulx, validate_glulx
    from cf.build_cinterforge.interactiveFiction.build_if_inform_toolchain import require_standalone_inform6
    system = {'darwin': 'mac', 'win32': 'win', 'linux': 'linux'}[sys.platform]
    os.environ['CINTERFORGE_INFORM6'] = str(require_standalone_inform6(bundle / 'Tools', system))
    # Compile directly against the separately shipped standard library, not
    # against Inform 7's generated auto.inf. The compiler version is embedded
    # in the Z-machine header, so a silently selected 6.41 cannot pass Test.
    standalone = work / 'standalone.inf'
    standalone.write_text('Constant Story "Standalone Inform acceptance";\n'
                          'Constant Headline "^Acceptance^";\n'
                          'Include "Parser";\nInclude "VerbLib";\n'
                          'Object TestRoom "Test Room" with description "Ready." has light;\n'
                          '[ Initialise; location = TestRoom; ];\nInclude "Grammar";\n',
                          encoding='ascii')
    zcode = work / 'standalone.z8'
    compile_inform6(standalone, zcode)
    if zcode.read_bytes()[60:64] != b'6.44':
        raise RuntimeError('Standalone Inform acceptance did not use Inform 6.44')
    print('Standalone Inform 6.44 and standard library compile PASS', flush=True)
    compile_ni_glulx(work, source, output, release=True)
    validate_glulx(output)
    host = runpy.run_path(str(server / 'cf/runtime/if_runtime.py'))
    machine = host['GlulxeHeadless'](output, bundle / 'Tools/Glulxe')
    try:
        if machine.finished or not re.search(r'(?im)^\s*Front Gate\s*$', machine.startup_output):
            raise RuntimeError('CraftU did not start at Front Gate: ' + machine.startup_output[-2000:])
        result = machine.submit('north')
        if not result['ready'] or result['finished'] or not re.search(r'(?im)^\s*Moat Bridge\s*$', result['output']):
            raise RuntimeError('CraftU north command did not reach Moat Bridge: ' + result['output'][-2000:])
    finally:
        machine.close()
    print('CraftU Glulx compile and Glulxe play PASS: Front Gate -> Moat Bridge', flush=True)


def _linux_acceptance_native(job, native_parent='/tmp'):
    """Use one disposable, case-sensitive Linux workspace for all acceptance probes.

    The only shared files are the already verified ZIP, job, optional authored
    CraftU source and diagnostics. Never extract or execute Linux on the bind mount.
    """
    import os, shutil, subprocess, tarfile, tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix='cinter-linux-acceptance-', dir=native_parent) as native:
        scratch = Path(native)
        archive = scratch / 'environment.zip'
        shutil.copyfile(job['archive'], archive)
        if _runtime_digest(archive) != job['archive_sha256']:
            raise RuntimeError('Linux acceptance archive changed while copying to native storage')
        _safe_extract(archive, scratch)
        archive.unlink()
        python = scratch / 'python'
        difference = _retained_difference(_retained_inventory(python), job['files'])
        if difference:
            raise RuntimeError('Native Linux extracted bytes differ from verified archive manifest: ' + difference)
        print('[Cinter test] Native Linux case-sensitive extraction and exact manifest PASS', flush=True)
        work = scratch / 'IFAcceptance'
        if job.get('craftu_source'):
            work.mkdir()
            shutil.copyfile(job['craftu_source'], work / 'story.ni')
            if _runtime_digest(work / 'story.ni') != job['craftu_sha256']:
                raise RuntimeError('CraftU acceptance source changed while copying to native storage')
        tmp = scratch / 'tmp'; tmp.mkdir()
        home = scratch / 'home'; home.mkdir()
        env = dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / 'cache'),
                   TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp),
                   PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PIP_NO_INDEX='1')
        for key in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'LD_LIBRARY_PATH',
                    'LD_PRELOAD', 'LD_AUDIT', 'DYLD_LIBRARY_PATH',
                    'DYLD_FALLBACK_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES'):
            env.pop(key, None)
        try:
            for args in job['probes']:
                args = [str(python) if arg == job['python_marker'] else arg for arg in args]
                subprocess.run([str(scratch / job['entrypoint']), '-B', '-I', *args],
                               cwd=scratch, env=env, timeout=900, check=True)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            # Keep the compiler's real diagnostic files, not a corrupt host
            # extraction or another multi-gigabyte environment copy.
            if work.is_dir():
                try:
                    bundle = scratch / 'IFAcceptance.tar.gz'
                    with tarfile.open(bundle, 'w:gz') as out:
                        out.add(work, arcname='IFAcceptance')
                    shutil.copyfile(bundle, Path(job['diagnostics']) / bundle.name)
                except OSError as error:
                    print('Could not retain Linux IF diagnostics: ' + str(error), flush=True)
            raise


def _linux_acceptance_script():
    import inspect
    return ('from __future__ import annotations\n'
            'import hashlib,json,os,shutil,subprocess,sys,tarfile,tempfile,zipfile\n'
            'from pathlib import Path, PurePosixPath\n' + '\n'.join(inspect.getsource(fn) for fn in
            (_runtime_digest, _safe_extract, _retained_inventory, _retained_difference,
             _linux_acceptance_native)) +
            '\n_linux_acceptance_native(json.loads(Path(sys.argv[1]).read_text()))\n')


def _extract_environment_for_acceptance(staged, scratch, manifest, system):
    """Extract exactly once into the disposable workspace and verify every member."""
    _safe_extract(staged, scratch)
    python = scratch / 'python'
    expected = {name.removeprefix('python/'): entry
                for name, entry in manifest['files'].items()}
    actual = _retained_inventory(python, ignore_finder_metadata=not any(
        PurePosixPath(name).name == '.DS_Store' for name in expected))
    difference = _retained_difference(actual, expected, windows_paths=system == 'win')
    if difference:
        raise RuntimeError('Extracted acceptance bytes differ from verified archive manifest: ' + difference)
    return python


def _test_environments(root, selection, log, *, runtime_only=False):
    """Run the real staged interpreters from a relocated extraction.

    Issue scoped environment receipts only after real target execution.
    Application and Endstone acceptance remain independent.
    """
    builds = cinterforgeBuildsRootPath()
    terminal = cinterforgeSiblingRepoPath('CinterForgeTerminal')
    local = {'Darwin': 'mac', 'Linux': 'linux', 'Windows': 'win'}.get(platform.system())
    local_arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'amd64': 'x64', 'x86_64': 'x64'}.get(platform.machine().lower())
    targets = _selected_environment_targets(selection)
    failures = []

    def say(message):
        print(message, flush=True); log.write(message + '\n'); log.flush()

    # Resolve current Setup inputs and verify receipt/archive identity before
    # opening a VM. A missing or stale receipt schedules only that profile.
    pending = {}
    for system, arch in targets:
        for profile in _selected_profiles(runtime_only):
            path = _environment_test_receipt(root, system, arch, profile)
            if path.is_file():
                say(f'[Cinter test] Checking previous acceptance: {system}/{arch} {profile}')
                try:
                    _, _, _, data = _profile_inputs(system, arch, profile, runtime_only)
                    _verified_environment_acceptance(root, system, arch, profile, data,
                                                     require_current_craftu=True)
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile) as exc:
                    say(f'[Cinter test] RETEST {system}/{arch} {profile}: {exc}')
                else:
                    say(f'[Cinter test] SKIP {system}/{arch} {profile}: verified acceptance current')
                    continue
            # Invalidate only the profile that must execute again, before any
            # guest startup or probe failure can leave a misleading receipt.
            path.unlink(missing_ok=True)
            pending.setdefault((system, arch), []).append(profile)
    if not pending:
        say('[Cinter test] PASS: all selected environment acceptance receipts current; no execution required')
        return
    foreign = [target for target in pending if target != (local, local_arch)]
    if foreign and local != 'mac':
        raise RuntimeError('Foreign environment Test requires the existing macOS AMD64 backend')
    scratch_root = root / 'Intermediates/EnvironmentAcceptance'
    scratch_root.mkdir(parents=True, exist_ok=True)

    def test_target(system, arch, cross=None):
        for profile in pending[system, arch]:
            try:
                api, target, _, data = _profile_inputs(system, arch, profile, runtime_only)
                staged = _environment_archive(root / 'Staged' / RUNTIME_VERSION, system, arch, profile)
                staged_manifest = _verify_environment_archive(staged, data, profile)
                if profile == 'RuntimeEnv':
                    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                    story_pipeline.validate_environment(staged_manifest, system, arch)
                built = _environment_archive(root, system, arch, profile)
                _verify_environment_archive(built, data, profile)
                digest = _runtime_digest(staged)
                if digest != _runtime_digest(built):
                    raise RuntimeError('Staged environment differs from Build')
                status = None
                craftu_sha256 = None
                with _environment_scratch(scratch_root, say, prefix=f'{system}-{arch}-{profile}',
                                          label=f'[Cinter test] {system}/{arch} {profile}',
                                          fixed_name=True) as scratch:
                    diagnostics = application_root() / 'Logs/CinterForgeServer/EnvironmentAcceptance' / system / arch / profile
                    diagnostics.mkdir(parents=True, exist_ok=True)
                    for filename in ('last-command.log', 'native-audit.json', 'IFAcceptance.tar.gz'):
                        (diagnostics / filename).unlink(missing_ok=True)
                    # Linux ZIPs legitimately contain distinct case-sensitive
                    # terminfo entries. The macOS bind mount cannot materialize
                    # that inventory. Queue the same probes for one native run.
                    native_linux = cross is not None and system == 'linux'
                    probes = []
                    python = scratch / 'python'
                    if native_linux:
                        expected = '__CINTER_LINUX_ACCEPTANCE_PYTHON__'
                        prefix = []
                    else:
                        python = _extract_environment_for_acceptance(staged, scratch, staged_manifest, system)
                        exe = (scratch / _LINUX_ENV_ENTRYPOINT if data.get('native_cairo')
                               else api['_binary'](python, system))
                        if cross:
                            prefix = ['wine', cross.path(exe)] if system == 'win' else [cross.path(exe)]
                            expected = cross.path(python)
                            if system == 'win':
                                expected = 'Z:' + expected.replace('/', '\\')
                        else:
                            prefix = [str(exe)]
                            expected = str(python)

                    def execute(args):
                        if native_linux:
                            probes.append(args)
                            return
                        command = prefix + ['-B', '-I', *args]
                        if cross:
                            result = cross.execute(_target_scratch_command(command, cross, scratch, system), cwd=scratch, timeout=900,
                                                   network=False, stream_output=True,
                                                   diagnostic_log=diagnostics / 'last-command.log')
                            output = result.stdout or ''
                            log.write(output + '\n'); log.flush()
                        else:
                            env = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch),
                                       PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PIP_NO_INDEX='1')
                            for key in ('PYTHONPATH', 'PYTHONHOME', 'VIRTUAL_ENV', 'LD_LIBRARY_PATH',
                                        'DYLD_LIBRARY_PATH', 'DYLD_FALLBACK_LIBRARY_PATH', 'DYLD_INSERT_LIBRARIES'):
                                env.pop(key, None)
                            env.pop('LD_PRELOAD', None); env.pop('LD_AUDIT', None)
                            result = subprocess.run(command, cwd=scratch, env=env, timeout=900,
                                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                    text=True, errors='replace', check=False)
                            output = result.stdout or ''
                            say(output.rstrip())
                        if result.returncode:
                            raise RuntimeError(f'Target interpreter exited {result.returncode}: {output[-2000:]}')

                    say(f'[Cinter test] Executing relocated staged {system}/{arch} {profile}')
                    # Check actual executable and Python search roots, then use
                    # the installed pip to validate the real resolved closure.
                    execute(['-c', "import sys, sysconfig, pathlib, platform\nroot = pathlib.Path(sys.argv[1]).resolve()\nfor name, value in [('executable', sys.executable), ('prefix', sys.prefix), ('base_prefix', sys.base_prefix), ('stdlib', sysconfig.get_path('stdlib')), ('purelib', sysconfig.get_path('purelib')), ('platlib', sysconfig.get_path('platlib'))]:\n    if not pathlib.Path(value).resolve().is_relative_to(root):\n        raise RuntimeError(f'{name} escapes staged environment: {value}')\nfor value in sys.path:\n    if not value or not pathlib.Path(value).resolve().is_relative_to(root):\n        raise RuntimeError(f'Python search path escapes staged environment: {value}')\nif platform.python_version() != sys.argv[2]:\n    raise RuntimeError(f'Unexpected Python version: {platform.python_version()}')\nprint(sys.executable, platform.python_version())", expected, target['python']])
                    execute(['-m', 'pip', '--isolated', '--disable-pip-version-check', 'check'])
                    # Import the existing runtime's real Python dependencies,
                    # including CairoSVG's native loader. Linux additionally
                    # renders real pixels and checks relocated library resolution.
                    if data.get('native_cairo'):
                        import inspect
                        exercise = _exercise_mac_cairo if system == 'mac' else _exercise_linux_cairo
                        code = inspect.getsource(exercise) + '\nimport sys\n' + exercise.__name__ + '(sys.argv[1])'
                        execute(['-c', code, expected])
                    if data.get('native_windows_cairo'):
                        import inspect
                        code = inspect.getsource(_exercise_windows_cairo) + '\nimport sys\n_exercise_windows_cairo(sys.argv[1], sys.argv[2])'
                        libffi = staged_manifest['files'].get('python/DLLs/libffi-8.dll', {}).get('sha256', '')
                        execute(['-c', code, expected, libffi])
                    if data.get('native_ocr'):
                        import inspect
                        code = inspect.getsource(_exercise_mac_ocr) + '\nimport sys\n_exercise_mac_ocr(sys.argv[1])'
                        execute(['-c', code, expected])
                    if data.get('native_fonts'):
                        import inspect
                        code = inspect.getsource(_exercise_mac_fonts) + '\nimport sys\n_exercise_mac_fonts(sys.argv[1])'
                        execute(['-c', code, expected])
                    execute(['-c', 'import PIL, piexif, requests, pypdf, cairosvg, aiohttp, bcrypt, jwt, cryptography; print("Runtime Python imports loaded")'])
                    if profile == 'RuntimeEnv':
                        import inspect
                        work = scratch / 'IFAcceptance'
                        work.mkdir()
                        _runtime_copy_file(_craftu_source(builds), work / 'story.ni')
                        craftu_sha256 = _runtime_digest(work / 'story.ni')
                        execute(['-c', inspect.getsource(_foreign_if_smoke) + '\nimport sys\n_foreign_if_smoke(sys.argv[1])', expected])
                        execute(['-c', 'import sys\nfrom pathlib import Path\nbundle=Path(sys.argv[1])/"iftoolchain"\nserver=bundle/"CinterForgeServer"\nsys.path.insert(0,str(server))\nfrom cf.ifserver.engine.conversation import smoke\nsmoke(bundle/"Tools/Dialogue",server/"cf/ifserver/resources/Dialogue/smoke.rive")', expected])

                    # mini-racer is the distribution name, py_mini_racer is
                    # its import namespace (also used by Bocfel maintenance).
                    # Exercise the native V8 engine, not just its Python wrapper.
                    execute(['-c', 'from py_mini_racer import mini_racer\nwith mini_racer() as ctx:\n    if ctx.eval("6 * 7", timeout_sec=5) != 42:\n        raise RuntimeError("MiniRacer JavaScript evaluation failed")\nprint("MiniRacer native JavaScript execution PASS")'])
                    if native_linux:
                        job = {'archive': cross.path(staged), 'archive_sha256': digest,
                               'files': {name.removeprefix('python/'): entry
                                         for name, entry in staged_manifest['files'].items()},
                               'entrypoint': (_LINUX_ENV_ENTRYPOINT if data.get('native_cairo')
                                              else 'python/bin/python'),
                               'python_marker': expected, 'probes': probes,
                               'diagnostics': cross.path(diagnostics)}
                        if profile == 'RuntimeEnv':
                            source = scratch / 'IFAcceptance/story.ni'
                            job.update(craftu_source=cross.path(source), craftu_sha256=craftu_sha256)
                        config = scratch / 'native-acceptance.json'
                        script = scratch / 'native-acceptance.py'
                        config.write_text(json.dumps(job), encoding='utf-8')
                        script.write_text(_linux_acceptance_script(), encoding='utf-8')
                        result = cross.execute(['python3', '-B', '-u', cross.path(script), cross.path(config)],
                                               cwd=scratch, timeout=3600, network=False, stream_output=True,
                                               diagnostic_log=diagnostics / 'last-command.log')
                        output = result.stdout or ''
                        log.write(output + '\n'); log.flush()
                        if result.returncode:
                            raise RuntimeError(f'Native Linux acceptance exited {result.returncode}: {output[-2000:]}')
                    if system == 'mac':
                        audit = _audit_mac_native_tree(python)
                        audit['archive_sha256'] = _runtime_digest(staged)
                        audit_path = diagnostics / 'native-audit.json'
                        audit_path.write_text(json.dumps(audit, indent=2, sort_keys=True) + '\n', encoding='utf-8')
                        say(f'[Cinter test] Mac native inventory: {len(audit["images"])} images; '
                            f'maximum recorded minimum OS {audit["maximum_recorded_minimum_os"]}; '
                            f'{len(audit["issues"])} direct path/architecture issues; '
                            f'{len(audit["unresolved_runpaths"])} context-dependent runpaths: {audit_path}')
                        for issue in audit['issues'][:25]:
                            say('[Cinter test] Mac native audit: ' + json.dumps(issue, sort_keys=True))
                        for name, info in audit['images'].items():
                            if info['minimum_os'] == audit['maximum_recorded_minimum_os']:
                                say('[Cinter test] Mac maximum recorded minimum OS image: ' + name)
                        # Exercise the libraries whose search paths have been
                        # altered. Keep the full audit even if a probe fails.
                        execute(['-c', 'import numpy as np; from scipy.linalg import solve\na=np.array([[3.,1.],[1.,2.]])\nb=np.array([9.,8.])\nif not np.allclose(np.linalg.solve(a,b), [2.,3.]) or not np.allclose(solve(a,b), [2.,3.]):\n    raise RuntimeError("Native numerical calculation failed")\nprint("Mac NumPy and SciPy native numerical execution PASS")'])
                        if profile == 'CinterEnv':
                            execute(['-c', 'import torch; from torchvision.ops import nms\nboxes=torch.tensor([[0.,0.,10.,10.],[1.,1.,9.,9.]])\nif nms(boxes,torch.tensor([0.9,0.8]),0.5).tolist() != [0]:\n    raise RuntimeError("Native torchvision NMS failed")\nprint("Mac PyTorch and torchvision native CPU execution PASS")'])
                        if profile == 'CinterEnv' and data.get('mac_native_relocation_extended'):
                            execute(['-c', _MAC_NUMBA_OMP_PROBE])
                            execute(['-c', _MAC_MESHLAB_PROBE])
                        try:
                            status = _environment_native_status(system, profile, audit)
                        except RuntimeError as exc:
                            raise RuntimeError(str(exc) + '; see ' + str(audit_path)) from exc
                        if status['unavailable_optional_backend_edges']:
                            say(f'[Cinter test] {profile}: {len(status["unavailable_optional_backend_edges"])} known optional backend references; disclosed in beta receipt')
                    else:
                        status = _environment_native_status(system, profile)
                receipt = _environment_acceptance(root, system, arch, profile, staged, digest, status)
                if profile == 'RuntimeEnv':
                    if not craftu_sha256 or _runtime_digest(_craftu_source(builds)) != craftu_sha256:
                        raise RuntimeError('CraftU source changed during Test')
                    receipt['craftu_sha256'] = craftu_sha256
                    receipt['passed_probes'].extend((_CRAFTU_SMOKE_PROBE, _DIALOGUE_SMOKE_PROBE))
                _write_environment_json(_environment_test_receipt(root, system, arch, profile), receipt)
                say(f'[Cinter test] PASS {system}/{arch} {profile}: scoped environment Test receipt issued; standalone Endstone not tested')
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
                failures.append(f'{system}/{arch} {profile}: {exc}')
                say('[Cinter test] FAILED ' + failures[-1])

    for system, arch in pending:
        if (system, arch) == (local, local_arch):
            test_target(system, arch)
    if foreign:
        sys.path.insert(0, str(terminal))
        try:
            from host.lifecycle.amd64_backend import managed_amd64_backend
            from host.windows.windows_environment import WindowsCrossEnvironment
            with managed_amd64_backend(builds, setup=False):
                cross = WindowsCrossEnvironment(builds).ensure_portable_image()
                for system, arch in foreign:
                    test_target(system, arch, cross)
        finally:
            sys.path.remove(str(terminal))
    if failures:
        raise RuntimeError('Staged environment execution failed: ' + '; '.join(failures))


def prepare_runtimeenv(target, *, offline=False):
    """Reconcile one local dependency in the consuming Setup, not in Test.

    A verified new Build wins over the old Stage/receipt. If Build is missing
    or corrupt, restore a still-current, accepted Stage rather than rebuild.
    Never stamp acceptance on new bytes: execute the existing owner probes.
    """
    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
    targets = _selected_environment_targets(target)
    if len(targets) != 1:
        raise ValueError('RuntimeEnv dependency requires one platform')
    system, arch = targets[0]
    root = cinterforgeServerBuildsRootPath()
    profile = 'RuntimeEnv'
    built = _environment_archive(root, system, arch, profile)
    staged = _environment_archive(root / 'Staged' / RUNTIME_VERSION, system, arch, profile)
    receipt = _environment_test_receipt(root, system, arch, profile)
    _environment_output_paths(built, staged, receipt)
    recoverable = (FileNotFoundError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile)

    def inputs():
        return _profile_inputs(system, arch, profile, True)[3]

    def verify(path, data):
        manifest = _verify_environment_archive(path, data, profile)
        story_pipeline.validate_environment(manifest, system, arch)
        return manifest

    def owner_phase(phase):
        if server_lifecycle([phase, 'runtimeenv', system]):
            raise RuntimeError(f'Server RuntimeEnv {phase} failed for {system}/{arch}; see Server lifecycle log')

    prepared = False
    try:
        data = inputs()
    except recoverable as exc:
        if offline:
            raise RuntimeError(f'Offline RuntimeEnv preparation lacks verified Setup inputs: {exc}') from exc
        print(f'[Server RuntimeEnv] Preparing {system}/{arch} Setup inputs: {exc}', flush=True)
        owner_phase('setup')
        prepared = True
        data = inputs()

    try:
        verify(built, data)
    except recoverable as exc:
        print(f'[Server RuntimeEnv] Reconciling {system}/{arch} Build: {exc}', flush=True)
        try:
            _verified_staged_environment_acceptance(root, system, arch, profile, data,
                                                    require_current_craftu=True)
        except recoverable:
            # No verified current Build or accepted Stage. Use the existing
            # scoped producer, not the full Server/CinterEnv lifecycle.
            if not offline and not prepared:
                owner_phase('setup')
            owner_phase('build')
            data = inputs()
            verify(built, data)
        else:
            _copy_environment_archive(staged, built, lambda path: verify(path, data))
            print(f'[Server RuntimeEnv] Restored verified Build from accepted Stage: {built}', flush=True)

    if _copy_environment_archive(built, staged, lambda path: verify(path, data)):
        print(f'[Server RuntimeEnv] Staged verified Build: {staged}', flush=True)
    logs = application_root() / 'Logs/CinterForgeServer/Lifecycle'
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / f'test-runtimeenv-{system}.log').open('w', encoding='utf-8') as log:
        _test_environments(root, system, log, runtime_only=True)
    return _verified_environment_acceptance(root, system, arch, profile, data,
                                            require_current_craftu=True)


def _run_if_producer(phase, selection, log, report):
    """Run the existing shared IF producers only for the macOS lifecycle."""
    if selection not in ('mac', 'all'):
        return
    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
    system, arch = story_pipeline.native_target()
    if system != 'mac':
        raise RuntimeError('Interactive Fiction production requires the macOS maintainer')
    api, target, work, data = _environment_wheel_inputs(system, arch, runtime_only=True)
    with _environment_scratch(work, report, prefix='if-producer-',
                              label='Native IF producer Python') as scratch:
        python = scratch / 'python'
        identity = {'inputs': data['inputs'], 'wheels': data['wheels']['RuntimeEnv'],
                    'install_recipe': 'isolated-offline-ensurepip-no-compile-v1'}
        def install_python():
            _extract_environment_python(api, target['path'], python, report)
            exe = api['_binary'](python, system)
            if system != 'win' and not exe.is_file():
                shutil.copy2(python / 'bin/python3', exe)
            lock = scratch / 'wheels.txt'
            lock.write_text(_environment_lock(data['wheels']['RuntimeEnv']), encoding='utf-8')
            commands = [['ensurepip', '--upgrade'], ['pip', '--isolated', '--disable-pip-version-check', '--no-input', 'install',
                '--no-index', '--no-deps', '--no-compile', '--no-cache-dir', '--require-hashes',
                '--find-links', str(work / 'RuntimeEnv'), '-r', str(lock)]]
            for arguments in commands:
                command = [str(exe), '-B', '-I', '-m', *arguments]
                report('[Cinter IF] ' + ' '.join(command))
                with subprocess.Popen(command, cwd=scratch, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as child:
                    for line in child.stdout: report(line.rstrip('\n'))
                    if child.wait(): raise RuntimeError('Native IF producer Python preparation failed')
        _retained_tree(work, 'RuntimeEnv-installed-python', identity, python, report,
                       produce=install_python if phase == 'setup' else None)
        exe = api['_binary'](python, system)
        if not exe.is_file(): raise RuntimeError('Native IF producer Python missing; rerun RuntimeEnv Setup')
        # The temporary producer uses the same verified native Cairo closure as
        # the final RuntimeEnv, without mutating its retained Python checkpoint.
        native = _environment_native_work(work, data)
        if data.get('native_windows_cairo'):
            _install_windows_cairo(native / 'native-windows-cairo', python, data['native_windows_cairo'])
        elif data.get('native_cairo'):
            shutil.copytree(native / 'native-cairo', python / 'native/cairo')
            if system == 'mac':
                _write_mac_environment_entrypoint(python, ocr=False, fonts=False)
            else:
                _write_linux_environment_entrypoint(python)
            exe = scratch / _LINUX_ENV_ENTRYPOINT
        if phase == 'setup':
            for selected in _selected_environment_targets('mac'):
                story_pipeline.setup(exe, report, target=selected)
        elif phase == 'build':
            story_pipeline.build(exe, report)
        elif phase == 'test':
            story_pipeline.test(exe, report)
        else:
            story_pipeline.publish(exe, phase, report)


def server_lifecycle(arguments):
    """Existing Server lifecycle; environments and Endstone have separate acceptance."""
    parser = argparse.ArgumentParser(prog='./Cinter', usage='%(prog)s <setup|build|stage|test|all|publish> [runtimeenv] <mac|win|linux|all> [publish <channel>]')
    arguments = list(arguments)
    if len(arguments) >= 2 and arguments[:2] == ['publish', 'sdk']:
        if len(arguments) != 3:
            parser.error('publish sdk requires one explicit channel')
        try:
            publish_sdk(arguments[2])
        except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            print(f'[Cinter publish sdk] {exc}', flush=True)
            return 1
        return 0
    runtime_only = len(arguments) >= 2 and arguments[1] == 'runtimeenv'
    if runtime_only:
        del arguments[1]
    scope = ['runtimeenv'] if runtime_only else []
    options = {'runtime_only': True} if runtime_only else {}
    parser.add_argument('phase', choices=('setup', 'build', 'stage', 'test', 'all', 'publish'))
    parser.add_argument('platform', choices=('mac', 'win', 'linux', 'all'))
    parser.add_argument('tail', nargs='*')
    args = parser.parse_args(arguments)
    channels = ('internal', 'beta', 'release', 'dryrun')
    if args.phase == 'all':
        if args.tail and (len(args.tail) != 2 or args.tail[0] != 'publish' or args.tail[1] not in channels):
            parser.error('all accepts only an explicit publish <channel> suffix')
    elif args.phase == 'publish':
        if len(args.tail) != 1 or args.tail[0] not in channels:
            parser.error('publish requires an explicit channel')
    elif args.tail:
        parser.error('unexpected arguments; publishing is explicit and follows acceptance')
    if (args.phase == 'publish' or (args.phase == 'all' and args.tail)) and args.tail[-1] != 'dryrun':
        from cf.ifserver.maintenance.install.glulxe_wasm_install import require_redistribution_review
        try:
            require_redistribution_review(prompt=True)
        except RuntimeError as exc:
            print(f'[Cinter publish] {exc}', flush=True)
            return 1
    if args.phase == 'all' and args.platform == 'all':
        targets = [system for system, _ in _selected_environment_targets('all')]
        # Shared IF inputs are produced by Mac. Never start a dependent target
        # after a failed lifecycle, and do not publish any target until every
        # requested target has passed Test.
        for system in targets:
            status = server_lifecycle(['all', *scope, system])
            if status:
                print(f'[Cinter] FAILED platform lifecycle: {system}; remaining targets and publish skipped', flush=True)
                return status
        if args.tail:
            for system in targets:
                status = server_lifecycle(['publish', *scope, system, args.tail[-1]])
                if status:
                    print(f'[Cinter] FAILED platform publish: {system}; remaining publications skipped', flush=True)
                    return status
        return 0
    root = cinterforgeServerBuildsRootPath()
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / 'Intermediates/Temp'
    cache = root / 'Intermediates/Cache'
    for directory in (temporary, cache):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary),
                      XDG_CACHE_HOME=str(cache), PIP_CACHE_DIR=str(cache / 'pip'),
                      PYTHONDONTWRITEBYTECODE='1')
    tempfile.tempdir = str(temporary)
    output = root / ('CinterForgeRuntime-' + RUNTIME_VERSION + '.zip')
    logs = application_root() / 'Logs/CinterForgeServer/Lifecycle'
    logs.mkdir(parents=True, exist_ok=True)
    # Shared IF production is macOS-owned. A direct <phase> all includes mac
    # once, while the aggregate all/all dispatcher invokes mac separately.
    include_if = args.platform in ('mac', 'all')
    phases = ['setup', 'build', 'stage', 'test'] if args.phase == 'all' else [args.phase]
    if args.phase == 'all' and args.tail:
        phases.append('publish')
    with (logs / (args.phase + '-' + ('runtimeenv-' if runtime_only else '') + args.platform + '.log')).open('w', encoding='utf-8') as log:
        def report(message):
            print(message, flush=True)
            log.write(message + '\n'); log.flush()
        report(f'[Cinter] Started UTC: {datetime.now(timezone.utc).isoformat()}')
        try:
            for phase in phases:
                report(f'[Cinter {phase}] {"RuntimeEnv only / " if runtime_only else ""}{args.platform}')
                if phase == 'setup':
                    # One portable upstream prebuilt for every target. Acquire before
                    # native tooling/project work, which may fail independently.
                    from cf.ifserver.maintenance.install import glulxe_wasm_install
                    glulxe_cache = cinterforgeBuildsRootPath() / 'InteractiveFiction/Glulxe/Acquisition' / glulxe_wasm_install.VERSION
                    glulxe_wasm_install.acquire_glulxe_prebuilt(glulxe_cache, report)
                    glulxe_wasm_install.prepare_local_runtime(glulxe_cache, report)
                    from cf.ifserver.maintenance.install import rivescript_install
                    rivescript_install.acquire_dialogue(cinterforgeBuildsRootPath()/'InteractiveFiction/Dialogue', report)
                    provider = _endstone_provider()
                    if runtime_only:
                        provider['endstone_inputs'](cinterforgeBuildsRootPath(), pull=True)
                    else:
                        provider['setup'](cinterforgeBuildsRootPath(), args.platform)
                        if args.platform in ('mac', 'all') and platform.system() == 'Darwin':
                            from ServerSDK.Bedrock.Hosting.LinuxKit.lifecycle import setup_hosting
                            setup_hosting()
                    bases = _environment_bases(args.platform, log)
                    report(json.dumps(bases, indent=2))
                    results = _provision_python_wheels(bases, log, **options)
                    if not runtime_only:
                        _provision_python_wheels(bases, log, runtime_only=True)
                    for result in results:
                        report('[Cinter setup] Python dependency acquisition complete for ' + result['inputs']['platform'])
                    if include_if:
                        _run_if_producer('setup', 'mac', log, report)
                        report('[Cinter setup] PASS: environment acquisition and IF dependencies prepared; no story build')
                    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                    for system, arch in _selected_environment_targets(args.platform):
                        if system != 'mac':
                            story_pipeline.setup_target_tools(system, arch, report)
                    if not include_if:
                        report('[Cinter setup] PASS: environment acquisition and target IF tools only')
                elif phase == 'build':
                    from cf.build_cinterforge.runtime import server_sdk
                    server_sdk.main('build', root=root/'ServerSDK')
                    report('[Cinter build] ServerSDK built')
                    if include_if:
                        _run_if_producer('build', 'mac', log, report)
                    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                    # Verify the shared browser closure before installing or
                    # sealing any target Python environment.
                    story_pipeline.require_browser_build_inputs()
                    _build_environments(root, args.platform, log, **options)
                    for system, arch in _selected_environment_targets(args.platform):
                        _, _, _, data = _profile_inputs(system, arch, 'RuntimeEnv', True)
                        candidate = _environment_archive(root, system, arch, 'RuntimeEnv')
                        story_pipeline.seal(candidate, system, arch, lambda path: _verify_environment_archive(path, data, 'RuntimeEnv'), report)
                    report('[Cinter build] PASS: selected environment archives and IF products sealed' if include_if else
                           '[Cinter build] PASS: selected environment archives and target IF tools sealed')
                    if runtime_only:
                        continue
                    # Full lifecycle requires hosting; runtimeenv is the explicit independent scope.
                    _build_runtime_candidate(root, log)
                    _require_current_runtime_candidate(root, staged=False)
                    report(f'[Cinter build] Bedrock hosting Build CURRENT: {output}')
                elif phase == 'stage':
                    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                    for system, arch in _selected_environment_targets(args.platform):
                        _, _, _, data = _profile_inputs(system, arch, 'RuntimeEnv', True)
                        story_pipeline.validate_environment(_verify_environment_archive(_environment_archive(root, system, arch, 'RuntimeEnv'), data, 'RuntimeEnv'), system, arch)
                    if include_if:
                        story_pipeline.stage(report)
                    _stage_environments(root, args.platform, report, **options)
                    report('[Cinter stage] PASS: selected environment archives staged')
                    from cf.build_cinterforge.runtime import server_sdk
                    server_sdk.main('stage', root=root/'ServerSDK')
                    report('[Cinter stage] ServerSDK staged')
                    if runtime_only:
                        continue
                    staged = _stage_runtime_candidate(root)
                    report(f'[Cinter stage] Bedrock hosting Stage CURRENT: {staged}')
                elif phase == 'test':
                    from cf.build_cinterforge.runtime import server_sdk
                    server_sdk.verified_stage(root/'ServerSDK')
                    report('[Cinter test] ServerSDK Stage integrity verified')
                    if not runtime_only:
                        candidate = _require_current_runtime_candidate(root)
                        report('[Cinter test] Bedrock hosting source/Build/Stage CURRENT: ' + _runtime_digest(candidate) + '; live gameplay acceptance separate')
                    if include_if:
                        from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                        story_pipeline.stage(report)
                        _run_if_producer('test', 'mac', log, report)
                    else:
                        report('[Cinter test] IF: one target CraftU compile/play smoke only')
                    _test_environments(root, args.platform, log, **options)
                elif phase == 'publish':
                    if not runtime_only:
                        _require_current_runtime_candidate(root)
                    if include_if:
                        from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
                        story_pipeline.stage(report)
                    else:
                        report('[Cinter publish] Shared IF publishing skipped; macOS only')
                    _publish_environments(root, args.platform, args.tail[-1], report, **options)
                    if include_if and args.tail[-1] != 'dryrun':
                        _run_if_producer(args.tail[-1], 'mac', log, report)
                    if runtime_only:
                        continue
                    _publish_hosting_candidates(root, args.platform, args.tail[-1], report)
        except Exception as exc:
            import traceback
            log.write(traceback.format_exc())
            log.flush()
            report(f'[Cinter] FAILED: {exc}')
            return 1
    return 0
