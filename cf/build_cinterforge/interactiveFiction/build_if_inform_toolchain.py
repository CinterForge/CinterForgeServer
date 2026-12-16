#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, hashlib, json, os, platform, re, shutil, subprocess, tempfile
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

INFORM_RELEASE = 'v10.1.2'

# The standalone Inform 6 standard library was previously supplied by the IDE
# distribution. It is platform independent, and is not part of Inform 7 Internal.
INFORM6_LIBRARY_PATH = Path('Inform/Library/6.11')
# Use the independently hosted IF Archive mirror listed by the Archive itself.
# The archive's pinned digest is unchanged; this is the primary source on all
# platforms, not a retry path for the blocked ifarchive.org endpoint.
INFORM6_LIBRARY_URL = ('https://mirrors.ibiblio.org/pub/mirrors/interactive-fiction/'
                       'programming/inform6/library/old/inform_library611.zip')
# Published FreeBSD games/inform distinfo for this exact upstream archive.
INFORM6_LIBRARY_SHA256 = 'e6887175afd1291eaeb0dc10bf30534fae79920da3cc61488179b5059bfa1eeb'
INFORM6_LIBRARY_FILES = ('English.h', 'Grammar.h', 'Parser.h', 'VerbLib.h',
                         'infix.h', 'linklpa.h', 'linklv.h', 'parserm.h',
                         'readme.txt', 'verblibm.h')


def _inform6_library_record(library):
    return {
        'schema': 'cinterforge.inform6-library.v1',
        'url': INFORM6_LIBRARY_URL,
        'archive_sha256': INFORM6_LIBRARY_SHA256,
        'files': {name: sha(library / name) for name in INFORM6_LIBRARY_FILES},
    }


def verify_inform6_library(library):
    library = Path(library)
    if not library.is_dir() or library.is_symlink():
        raise RuntimeError(f'Inform 6 standard library missing: {library}; run Server Setup')
    entries = {p.name: p for p in library.iterdir()
               if p.name != '.DS_Store' and not p.name.startswith('._')}
    if (set(entries) != set(INFORM6_LIBRARY_FILES) | {'library.json'} or
            any(not p.is_file() or p.is_symlink() for p in entries.values())):
        raise RuntimeError(f'Incomplete Inform 6 standard library: {library}')
    record = _inform6_library_record(library)
    if json.loads((library / 'library.json').read_text()) != record:
        raise RuntimeError(f'Inform 6 standard library receipt mismatch: {library}')
    return library


def ensure_inform6_library(tools_root, cache, report=print):
    """Setup owns acquisition; existing compiler executables are never rebuilt."""
    import zipfile

    library = Path(tools_root) / INFORM6_LIBRARY_PATH
    if library.exists() or library.is_symlink():
        verify_inform6_library(library)
        report(f'[Cinter setup] Reusing verified Inform 6 library 6/11: {library}')
        return library
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    library.parent.mkdir(parents=True, exist_ok=True)
    archive = cache / 'inform_library611.zip'
    with tempfile.TemporaryDirectory(prefix='inform6-library-', dir=cache) as scratch:
        candidate = Path(scratch) / archive.name
        if not archive.exists():
            report(f'[Cinter setup] Acquiring Inform 6 library 6/11: {INFORM6_LIBRARY_URL}')
            # Use the same identified HTTP client as other IF acquisitions.
            # HTTP failures propagate unchanged; never retry under another identity.
            from cf.ifserver.maintenance.update_data import download
            download(INFORM6_LIBRARY_URL, candidate)
            if sha(candidate) != INFORM6_LIBRARY_SHA256:
                raise RuntimeError(f'Inform 6 library archive SHA-256 mismatch: {INFORM6_LIBRARY_URL}')
            candidate.replace(archive)
        if archive.is_symlink() or sha(archive) != INFORM6_LIBRARY_SHA256:
            raise RuntimeError(f'Inform 6 library archive SHA-256 mismatch: {archive}')
        staged = Path(scratch) / 'Library'
        staged.mkdir()
        with zipfile.ZipFile(archive) as source:
            if (len(source.namelist()) != len(INFORM6_LIBRARY_FILES) or
                    set(source.namelist()) != set(INFORM6_LIBRARY_FILES)):
                raise RuntimeError(f'Unexpected Inform 6 library archive members: {archive}')
            for name in INFORM6_LIBRARY_FILES:
                (staged / name).write_bytes(source.read(name))
        (staged / 'library.json').write_text(json.dumps(_inform6_library_record(staged),
                                                       indent=2, sort_keys=True) + '\n')
        verify_inform6_library(staged)
        staged.replace(library)
    report(f'[Cinter setup] Inform 6 library 6/11 ready: {library}')
    return library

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

MAC_PREBUILT_URL = ('https://github.com/ganelson/inform/releases/download/v10.1.2/'
                    'inform_10_1_2_macOS_1_82_3.dmg')
# Homebrew's published checksum for the official 10.1.2 / 1.82.3 release.
MAC_PREBUILT_SHA256 = '01160096f0d19b1674c56c2dd2c8dc6f39b09cdccc1452b549843690c82b4a94'
MAC_PREBUILT_SCHEMA = 'cinterforge.inform-headless-mac-prebuilt.v1'


def _mac_prebuilt_record(home):
    return {'schema': MAC_PREBUILT_SCHEMA, 'url': MAC_PREBUILT_URL,
            'archive_sha256': MAC_PREBUILT_SHA256, 'files': mac_headless_files(home)}


def verify_mac_headless(home):
    home = Path(home)
    record = json.loads((home / 'headless.json').read_text())
    expected = _mac_prebuilt_record(home)
    if record != expected:
        raise RuntimeError(f'Headless Inform receipt mismatch: {home}')
    return record


def _extract_mac_prebuilt(mount, home):
    """Select the official CLI closure without installing or opening the IDE."""
    contents = mount / 'Inform.app/Contents'
    resources = contents / 'Resources'
    binaries = contents / 'MacOS'
    compilers = home / 'Compilers'
    compilers.mkdir(parents=True)
    # Inform for macOS 1.82.3 installs the current translator and packager
    # under the IDE's historical executable names (ni and cBlorb).
    # https://github.com/TobyLobster/Inform/blob/1.82.3/inform/Scripts/final_build_phase.sh
    # Use only the current release binaries, never the retrospective versions.
    release_names = {'inform7': 'ni', 'inform6': 'inform6', 'inblorb': 'cBlorb'}
    for name, release_name in release_names.items():
        source = binaries / release_name
        if not source.is_file() or not source.resolve().is_relative_to(contents.resolve()):
            raise RuntimeError(f'Official Mac Inform compiler missing: {source}')
        shutil.copy2(source, compilers / name)
    internal = resources / 'Internal'
    if not internal.is_dir():
        raise RuntimeError(f'Official Mac Inform resources missing: {internal}')
    for path in internal.rglob('*'):
        if path.is_symlink() and not path.resolve().is_relative_to(internal.resolve()):
            raise RuntimeError(f'Inform resource link escapes package: {path}')
    shutil.copytree(internal, home / 'Internal',
                    ignore=shutil.ignore_patterns('.DS_Store', '._*', '__MACOSX'))
    notices = home / 'licenses'
    notices.mkdir()
    for base in (mount, contents, resources):
        for path in sorted(base.iterdir()):
            if (path.is_file() and not path.is_symlink() and
                    path.name.lower().startswith(('license', 'licence', 'copying', 'notice'))):
                shutil.copy2(path, notices / (base.name + '-' + path.name))


def _acquire_mac_prebuilt(cache, work, home, report):
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    archive = cache / MAC_PREBUILT_URL.rsplit('/', 1)[-1]
    if not archive.exists():
        report(f'[Cinter setup] Acquiring official Inform 10.1.2 prebuilt: {MAC_PREBUILT_URL}')
        candidate = work / archive.name
        env_bundle._download(MAC_PREBUILT_URL, candidate)
        if sha(candidate) != MAC_PREBUILT_SHA256:
            raise RuntimeError(f'Official Mac Inform archive SHA-256 mismatch: {candidate}')
        candidate.replace(archive)
    if archive.is_symlink() or sha(archive) != MAC_PREBUILT_SHA256:
        raise RuntimeError(f'Official Mac Inform archive SHA-256 mismatch: {archive}')
    mount = work / 'MountedInform'
    mount.mkdir()
    subprocess.run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-noautoopen',
                    '-mountpoint', str(mount), str(archive)], check=True)
    try:
        _extract_mac_prebuilt(mount, home)
    finally:
        subprocess.run(['hdiutil', 'detach', str(mount)], check=True)
    _accept_mac_prebuilt(work, home)


def _accept_mac_prebuilt(work, home):
    def run(args, cwd):
        print('[Cinter setup] Inform CLI: ' + ' '.join(map(str, args)), flush=True)
        subprocess.run(list(map(str, args)), cwd=cwd, check=True)
    for name in ('inform7', 'inform6', 'inblorb'):
        run(['lipo', '-verify_arch', 'arm64', home / 'Compilers' / name], work)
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


def ensure_mac_headless(home, cache, report=print):
    """Setup acquires verified upstream binaries; never compiles third-party tools."""
    home, cache = Path(home), Path(cache)
    try:
        verify_mac_headless(home)
    except (OSError, ValueError, RuntimeError):
        pass
    else:
        report(f'[Cinter setup] Reusing verified headless Inform CLI: {home}')
        return home
    if platform.system() != 'Darwin' or platform.machine().lower() not in ('arm64', 'aarch64'):
        raise RuntimeError('Native Inform CLI acquisition requires macOS ARM64')
    cache.mkdir(parents=True, exist_ok=True)
    home.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='inform-cli-', dir=cache) as tmp:
        work = Path(tmp)
        candidate = work / 'Inform7'
        _acquire_mac_prebuilt(cache, work, candidate, report)
        (candidate / 'headless.json').write_text(
            json.dumps(_mac_prebuilt_record(candidate), indent=2, sort_keys=True) + '\n')
        verify_mac_headless(candidate)
        # The caller stages a fresh candidate, never overwrite an existing IDE.
        if home.exists():
            raise RuntimeError(f'Cannot replace unverified Inform toolchain in place: {home}')
        candidate.replace(home)
    report(f'[Cinter setup] Native headless Inform CLI ready: {home}')
    return home

# Standalone Inform 6 has an independent version contract. Inform 7's
# bundled 6.41 remains inside Inform7 for translating Inform 7 source.
STANDALONE_INFORM6_VERSION = '6.44'
STANDALONE_INFORM6_ARCHIVES = {
    'win': ('https://github.com/DavidKinder/Inform6/releases/download/v6.44/inform644_win32.zip',
            '70900ea74795e8b7cccc39f7666cf9e26112dfda71845c99b569f79fd1f8ebc3'),
    'linux': ('https://deb.debian.org/debian/pool/main/i/inform6-compiler/inform6-compiler_6.44-2_amd64.deb',
              '6b8f8469550e550d405dc07c7ae72d864d09f263ee82f2f8e1b4885622ca1491'),
}
INFORM_PLATFORMS = {'mac': 'macos-arm64', 'win': 'windows-x64', 'linux': 'linux-x64'}


def standalone_inform6_path(tools, system):
    return Path(tools) / 'Inform' / INFORM_PLATFORMS[system] / ('inform6.exe' if system == 'win' else 'inform6')


def retained_standalone_inform6(tools, system):
    """An old 6.41 receipt needs acquisition; a damaged 6.44 receipt is fatal."""
    tools = Path(tools)
    receipt = tools / 'Inform/inform.json'
    if not receipt.is_file():
        return None
    record = json.loads(receipt.read_text())
    if record.get('schema') != SCHEMA or record.get('platform') != INFORM_PLATFORMS[system]:
        return None
    entries = [entry for entry in record.get('tools', []) if entry.get('kind') == 'inform6']
    if len(entries) != 1 or not compiler_probe_passed('inform6', entries[0].get('probe_returncode'), entries[0].get('probe', '')):
        return None
    entry = entries[0]
    path = standalone_inform6_path(tools, system)
    if (entry.get('file') != path.relative_to(tools / 'Inform').as_posix() or
            not path.is_file() or sha(path) != entry.get('sha256')):
        raise RuntimeError(f'Standalone Inform 6 receipt mismatch: {path}')
    return path


def require_standalone_inform6(tools, system):
    path = retained_standalone_inform6(tools, system)
    if path is None:
        raise RuntimeError(f'Standalone Inform 6.44 missing in {tools}; run Server Setup')
    return path


def acquire_standalone_inform6(tools, cache, system, report=print, *, extract_deb=None):
    """Acquire the separately versioned compiler using native prebuilts only."""
    retained = retained_standalone_inform6(tools, system)
    if retained is not None:
        report(f'[Cinter setup] Reusing verified standalone Inform 6.44: {retained}')
        return retained
    path = standalone_inform6_path(tools, system)
    path.parent.mkdir(parents=True, exist_ok=True)
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='inform6-', dir=cache) as scratch:
        scratch = Path(scratch)
        if system == 'mac':
            brew = shutil.which('brew') or '/opt/homebrew/bin/brew'
            if not Path(brew).is_file():
                raise RuntimeError('Standalone Inform 6 Setup requires the existing Homebrew toolchain')
            def prefix():
                return Path(subprocess.check_output([brew, '--prefix', 'inform6'], text=True).strip())
            source = prefix() / 'bin/inform-6.44'
            if not source.is_file():
                env = dict(os.environ, HOMEBREW_NO_INSTALL_CLEANUP='1',
                           HOMEBREW_NO_AUTO_UPDATE='1', NONINTERACTIVE='1', CI='1')
                subprocess.run([brew, 'install', '--force-bottle', 'inform6'], env=env, check=True)
                source = prefix() / 'bin/inform-6.44'
            if not source.is_file():
                raise RuntimeError(f'Homebrew Inform 6.44 prebuilt missing: {source}')
            subprocess.run(['/usr/bin/lipo', '-verify_arch', 'arm64', str(source)], check=True)
        else:
            from cf.ifserver.maintenance.update_data import download
            url, expected = STANDALONE_INFORM6_ARCHIVES[system]
            archive = cache / url.rsplit('/', 1)[-1]
            if not archive.exists():
                report(f'[Cinter setup] Acquiring standalone Inform 6.44: {url}')
                pending = scratch / archive.name
                download(url, pending)
                if sha(pending) != expected:
                    raise RuntimeError(f'Standalone Inform 6 archive SHA-256 mismatch: {url}')
                pending.replace(archive)
            if archive.is_symlink() or sha(archive) != expected:
                raise RuntimeError(f'Standalone Inform 6 archive SHA-256 mismatch: {archive}')
            if system == 'win':
                import zipfile
                with zipfile.ZipFile(archive) as package:
                    members = [member for member in package.infolist()
                               if not member.is_dir() and Path(member.filename).suffix.lower() == '.exe']
                    if len(members) != 1:
                        raise RuntimeError(f'Expected one standalone Inform compiler in {archive}: {package.namelist()}')
                    source = scratch / 'inform6.exe'
                    source.write_bytes(package.read(members[0]))
            else:
                extracted = scratch / 'debian'
                extracted.mkdir()
                if extract_deb is None:
                    subprocess.run(['dpkg-deb', '-x', str(archive), str(extracted)], check=True)
                else:
                    extract_deb(archive, extracted)
                source = extracted / 'usr/bin/inform6'
                if not source.is_file() or not source.resolve().is_relative_to(extracted.resolve()):
                    raise RuntimeError(f'Standalone Inform 6 compiler missing: {source}')
        replace_tool_file(source, path)
        path.chmod(0o755)
    report(f'[Cinter setup] Standalone Inform 6.44 staged for native probe: {path}')
    return path


def find(repo):
 roots=[]
 e=os.environ.get('CINTERFORGE_INFORM_HOME','').strip()
 if e: roots.append(Path(e).expanduser())
 roots.append(cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools/Inform7')
 out={}
 i6=os.environ.get('CINTERFORGE_INFORM6','').strip()
 if i6 and Path(i6).is_file(): out['inform6']=Path(i6)
 else:
  system={'Darwin':'mac','Windows':'win','Linux':'linux'}.get(platform.system())
  staged=retained_standalone_inform6(cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Tools',system) if system else None
  q=staged or shutil.which('inform6') or shutil.which('inform')
  if q: out['inform6']=Path(q)
 for root in roots:
  if not root.exists(): continue
  names=['inform7','ni'] if platform.system()!='Windows' else ['inform7.exe','ni.exe']
  for n in names:
   hits=list(root.rglob(n))
   if hits: out['inform7']=hits[0]; out['inform_home']=root; break
  if 'inform7' in out: break
 return out
def compiler_probe_arguments(kind):
 return ['-h1'] if kind == 'inform6' else ['-version']

def compiler_probe_passed(kind, returncode, output):
 expected = {'inform6': STANDALONE_INFORM6_VERSION, 'inform7': '10.1.2'}[kind]
 return (returncode == 0 and re.search(r'(?<![\d.])' + re.escape(expected) + r'(?![\d.])', output) is not None
         and not re.search(r'fatal error|unknown command line switch|must be followed by', output, re.I))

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
  cp=probe(target, compiler_probe_arguments(key))
  output=(cp.stdout or "")+(cp.stderr or "")
  if not compiler_probe_passed(key, cp.returncode, output):
   raise RuntimeError(f'Inform compiler probe failed: {target} ({cp.returncode}): {output}')
  records.append({'kind':key,'file':f'{plat}/{name}','bytes':target.stat().st_size,'sha256':sha(target),'probe_returncode':cp.returncode,'probe':output[:2000]})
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
  found={'inform7':home/'Compilers/inform7','inform_home':home}
 if require_inform7:
  system={'Darwin':'mac','Linux':'linux','Windows':'win'}[platform.system()]
  found['inform6']=acquire_standalone_inform6(root.parent, root.parent.parent/'ToolBundles/Inform6Compiler', system)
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
 stage_compilers(found, root, plat, lambda target, arguments: subprocess.run([str(target),*arguments],text=True,capture_output=True,timeout=15),prepare_home=prepare_home)
 return root
if __name__=='__main__':
 ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--require-inform7',action='store_true'); a=ap.parse_args(); build(a.repo_root.resolve(),a.require_inform7)
