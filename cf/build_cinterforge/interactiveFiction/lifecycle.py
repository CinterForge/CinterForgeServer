"""Server-owned IF lifecycle adapter. Invokes the original producers, not replacement engines.

Platform-neutral projects have one authority; native Tools are retained per target.
Setup prepares native and web tools. Build runs the update-data producer, solution
replay and the original product/Pack producers. Stage/Test/Publish validate complete project archives.
"""
from __future__ import annotations
from cf.ifserver.data.project_paths import project_semantic_root, project_validation_root
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

from cf.io.CinterIO import cinterforgeBuildsRootPath
from cf.ifserver.engine.build_layout import if_browser_code_root
from cf.ifserver.data.project_paths import story_root
from . import build_if_inform_toolchain, build_if_story_pack_bundle, build_if_packs, stage_if_story_products

SERVER = Path(__file__).resolve().parents[3]
WORKSPACE = SERVER.parent
IF_PREFIX = 'python/iftoolchain/'
SCHEMA = 'cinterforge.runtimeenv.if-toolchain.v1'

def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def native_target():
    return ({'Darwin':'mac','Linux':'linux','Windows':'win'}[platform.system()],
            {'arm64':'arm64','aarch64':'arm64','x86_64':'x64','amd64':'x64'}[platform.machine().lower()])

def platform_key(system, arch):
    return {'mac':'macos','win':'windows','linux':'linux'}[system] + '-' + ('arm64' if arch == 'arm64' else 'x86_64')

def root():
    return cinterforgeBuildsRootPath() / 'InteractiveFiction'

def browser_root():
    return root() / 'Intermediates/BrowserSource/Code'

def tools_target(system, arch):
    return root() / 'Intermediates/RuntimeEnvTools' / system / arch / 'Tools'

def _files(path):
    path=Path(path)
    if not path.is_dir(): raise RuntimeError(f'IF required tree missing: {path}')
    for p in sorted(path.rglob('*')):
        if any(x in {'.git','__pycache__','node_modules','__MACOSX'} for x in p.relative_to(path).parts) or p.name in {'.DS_Store','desktop.ini','Thumbs.db'} or p.name.startswith('._') or p.suffix == '.pyc':
            continue
        if p.is_symlink() and not p.resolve().is_relative_to(path.resolve()):
            raise RuntimeError(f'IF file link escapes required tree: {p}')
        if p.is_file(): yield p

def _copy(source, destination):
    destination=Path(destination)
    for p in _files(source):
        target=destination/p.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or digest(p)!=digest(target): build_if_inform_toolchain.replace_tool_file(p,target)
        elif target.stat().st_mode & 0o777 != p.stat().st_mode & 0o777: target.chmod(p.stat().st_mode & 0o777)

def _inventory(path):
    return {p.relative_to(path).as_posix(): {'sha256':digest(p),'size':p.stat().st_size,'mode':p.stat().st_mode & 0o777} for p in _files(path)}

def _record(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp=path.with_suffix('.tmp'); temp.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n'); temp.replace(path)

def _validate_tools(path, system, arch):
    manifest=json.loads((path/'manifest.json').read_text())
    if manifest.get('schema')!='cinterforge.if.runtime-tools.v1' or manifest.get('platform')!=platform_key(system,arch):
        raise RuntimeError(f'IF native tool platform mismatch: {path}')
    value=manifest.get('tools',{}).get('dot')
    if isinstance(value,dict): value=value.get('path')
    dot=path/(value or ('bin/dot.exe' if system=='win' else 'bin/dot'))
    if not dot.resolve().is_relative_to(path.resolve()) or not dot.is_file(): raise RuntimeError(f'Graphviz dot missing: {dot}')
    home=path/'Inform7'; suffix='.exe' if system=='win' else ''
    def find(*names):
        return next((p for name in names for p in home.rglob(name+suffix) if p.is_file()),None)
    inform7,inform6,inblorb=find('inform7','ni'),find('inform6'),find('inblorb','cBlorb')
    if not inform7 or not inform6 or not inblorb or not any(p.is_dir() for p in home.rglob('Internal')):
        raise RuntimeError(f'Complete official Inform 7, Inform 6, Inblorb and Internal missing: {home}')
    for p in (dot,inform7,inform6,inblorb):
        if system!='win' and not os.access(p,os.X_OK): raise RuntimeError(f'IF executable permission missing: {p}')
    return {'dot':dot,'inform7_backend':inform6,'inform7':inform7,'inblorb':inblorb,'home':home}

def _acquire_mac_tools(canonical, target, report):
    """Produce the native tools from their owners, not from a published runtime."""
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle

    target.parent.mkdir(parents=True, exist_ok=True)
    cache = root() / 'Intermediates/InformCLI'
    with env_bundle._environment_scratch(target.parent, report,
                                         prefix='if-native-', label='Mac IF native tools') as scratch:
        candidate = scratch / 'Tools'
        report('[Cinter setup] Acquiring native Graphviz from the Server Homebrew toolchain')
        env_bundle._collect_mac_cairo(candidate, graphviz=True)
        (candidate / 'receipt.json').rename(candidate / 'graphviz-acquisition.json')
        build_if_inform_toolchain.ensure_mac_headless(
            candidate / 'Inform7', cache, report)
        _record(candidate / 'manifest.json', {
            'schema': 'cinterforge.if.runtime-tools.v1', 'platform': 'macos-arm64',
            'tools': {'dot': 'bin/dot', 'neato': 'bin/neato'},
            'inform_release': build_if_inform_toolchain.INFORM_RELEASE,
        })
        _validate_tools(candidate, 'mac', 'arm64')
        _validate_mac_graphviz(candidate)
        env_bundle._replace_environment_directory(candidate, canonical)


def _validate_mac_graphviz(path):
    """Verify acquired Graphviz bytes; native legacy tools still require real probes."""
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    receipt = path / 'graphviz-acquisition.json'
    if receipt.is_file():
        record = json.loads(receipt.read_text())
        if (record.get('schema') != 'cinterforge.mac-graphviz.v1' or
                record.get('platform') != 'mac' or record.get('arch') != 'arm64' or
                not record.get('files')):
            raise RuntimeError(f'Invalid Mac Graphviz acquisition receipt: {receipt}')
        actual = {name: digest(path / name) for name in record['files']
                  if (path / name).is_file() and (path / name).resolve().is_relative_to(path.resolve())}
        owned = {p.relative_to(path).as_posix() for directory in ('bin', 'lib', 'licenses')
                 if (path / directory).is_dir() for p in _files(path / directory)}
        if actual != record['files'] or owned != set(record['files']):
            raise RuntimeError(f'Mac Graphviz acquisition inventory mismatch: {path}')
    env_bundle._probe_mac_graphviz(path)


def _native_tools(repo, report):
    """Prepare the native compiler and Graphviz closure using the actual producers."""
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    system, arch = native_target()
    canonical = root() / 'Tools'
    target = tools_target(system, arch)
    if (system, arch) == ('mac', 'arm64'):
        for previous in (canonical, target):
            try:
                _validate_tools(previous, system, arch)
                build_if_inform_toolchain.verify_mac_headless(previous / 'Inform7')
            except (OSError, ValueError, RuntimeError):
                continue
            _validate_mac_graphviz(previous)
            if previous != canonical:
                canonical.parent.mkdir(parents=True, exist_ok=True)
                with env_bundle._environment_scratch(canonical.parent, report,
                                                     prefix='if-native-', label='Mac IF native tools') as scratch:
                    candidate = scratch / 'Tools'
                    _copy(previous, candidate)
                    _validate_tools(candidate, system, arch)
                    _validate_mac_graphviz(candidate)
                    env_bundle._replace_environment_directory(candidate, canonical)
            break
        else:
            _acquire_mac_tools(canonical, target, report)
        _validate_mac_graphviz(canonical)
    else:
        for previous in (canonical, target):
            try:
                _validate_tools(previous, system, arch)
            except (OSError, ValueError, RuntimeError):
                continue
            if previous != canonical:
                _copy(previous, canonical)
            break
        else:
            if system == 'win':
                env_bundle._stage_windows_if_bootstrap(repo, root().parent)
                env_bundle._install_windows_if_bootstrap(repo)
            else:
                archive = _target_archive(system, arch, report)
                if archive is None:
                    raise RuntimeError(f'Native IF tools for {system}/{arch} require the existing macOS producer')
                with tempfile.TemporaryDirectory(prefix='if-native-', dir=root()) as tmp:
                    unpacked = Path(tmp)
                    env_bundle._safe_extract_tar(archive, unpacked)
                    candidates = [unpacked, *[p.parent for p in unpacked.rglob('manifest.json') if p.parent.name == 'Tools']]
                    source = next((p for p in candidates if (p / 'manifest.json').is_file() and (p / 'bin').is_dir()), None)
                    if source is None:
                        raise RuntimeError(f'Existing IF native archive has no Tools manifest/bin: {archive}')
                    _validate_tools(source, system, arch)
                    _copy(source, canonical)
    build_if_inform_toolchain.build(repo, require_inform7=True)
    build_if_inform_toolchain.ensure_inform6_library(
        canonical, root() / 'ToolBundles/Inform6Library', report)
    resolved = _validate_tools(canonical, system, arch)
    _stage_tools(canonical, target, system, arch, report)
    return resolved


def _stage_tools(canonical,target,system,arch,report):
    # Separate target inventory: never ship Mac tools in Windows/Linux archives.
    # Reuse byte-identical validated trees without even staging a second copy.
    canonical_inventory=_inventory(canonical)
    try:
        _validate_tools(target,system,arch)
        unchanged=_inventory(target)==canonical_inventory
    except (OSError,ValueError,RuntimeError):
        unchanged=False
    if not unchanged:
        target.parent.mkdir(parents=True,exist_ok=True)
        from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
        with env_bundle._environment_scratch(target.parent, report, prefix='if-target-', label='IF native tools') as tmp:
            staged=tmp/'Tools'; _copy(canonical,staged); _validate_tools(staged,system,arch)
            if (system, arch) == ('mac', 'arm64'):
                _validate_mac_graphviz(staged)
            if _inventory(staged)!=canonical_inventory:
                raise RuntimeError(f'IF native tool copy inventory mismatch: {staged}')
            env_bundle._replace_environment_directory(staged,target)
    report(f'[Cinter setup] Native IF tools ready: {target}')


def _target_archive(system, arch, report):
    """Select retained or explicitly configured archives, never probe the old CDN."""
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    name = f'CinterForge-InteractiveFictionRuntime-v2-{platform_key(system, arch)}.tar.gz'
    explicit = os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_ARCHIVE')
    if explicit:
        archive = Path(explicit).expanduser()
        if not archive.is_file():
            raise RuntimeError(f'Configured IF native runtime archive missing: {archive}')
        return archive
    archive = root() / 'ToolBundles' / name
    if archive.is_file():
        return archive
    base = os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_BASE_URL')
    url = os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_URL') or (base.rstrip('/') + '/' + name if base else None)
    if not url:
        return None  # Clean producer Setup directly acquires upstream tools.
    report(f'[Cinter setup] Acquiring explicitly configured IF runtime bundle: {url}')
    env_bundle._download(url, archive)  # A configured acquisition error is fatal.
    return archive


def _linux_if_packages(destination, inform_deb, cache):
    """Acquire Graphviz from authenticated Debian packages in the existing AMD64 guest.

    Keep APT working state on disposable native storage. Do not install packages into the guest or
    distribute glibc/its loader. The official Inform IDE package provides the
    headless executables and resources; no IDE process is needed.
    """
    import os, shutil, subprocess, hashlib, json, tempfile
    from pathlib import Path
    destination, inform_deb, cache=map(Path,(destination,inform_deb,cache))
    def run(*args,**kwargs):
        kwargs.setdefault('env',dict(os.environ,LC_ALL='C'))
        subprocess.run([str(a) for a in args],check=True,**kwargs)
    # All APT state and package I/O must be native, not on the Mac bind mount.
    # The retained shared archive cache is deliberately left untouched: a clean
    # 27 MB reacquisition already failed when downloaded directly to that mount.
    # Successful target tools have their own persistent verified acquisition receipt.
    published=destination
    with tempfile.TemporaryDirectory(prefix='cinter-if-debian-',dir='/tmp') as native_tmp:
        scratch=Path(native_tmp)
        apt_root=scratch/'apt'; apt_root.mkdir()
        lists=apt_root/'lists'; archives=apt_root/'archives'
        for d in (lists/'partial',archives/'partial'):
            d.mkdir(parents=True,exist_ok=True)
        status=apt_root/'status'; status.touch()
        config=apt_root/'apt.conf'
        config.write_text('#clear APT::Update::Post-Invoke;\n#clear APT::Update::Post-Invoke-Success;\n#clear DPkg::Post-Invoke;\n')
        options=['-c',str(config),'-o',f'Dir::State::lists={lists}',
                 '-o',f'Dir::State::status={status}','-o',f'Dir::Cache::archives={archives}',
                 '-o','Dir::Cache::pkgcache=','-o','Dir::Cache::srcpkgcache=',
                 '-o','Debug::NoLocking=1','-o','APT::Get::AllowUnauthenticated=false']
        apt=['apt-get',*options]
        run(*apt,'update')
        plan=subprocess.check_output([*apt,'-s','--no-install-recommends','install','graphviz'],text=True,env=dict(os.environ,LC_ALL='C'))
        import re
        selected={}
        for line in plan.splitlines():
            match=re.match(r'^Inst (\S+) \((\S+)',line)
            if match: selected[match[1].split(':')[0]]=match[2]
        if 'graphviz' not in selected: raise RuntimeError('APT did not resolve Graphviz')
        # Compare each archive to the SHA256 from the authenticated index, not a
        # self-generated receipt. The native download directory starts empty.
        metadata=subprocess.check_output(['apt-cache',*options,'show',*[name+'='+version for name,version in sorted(selected.items())]],text=True,env=dict(os.environ,LC_ALL='C'))
        expected={}
        for stanza in metadata.split('\n\n'):
            fields=dict(line.split(': ',1) for line in stanza.splitlines() if ': ' in line and not line[0].isspace())
            name=fields.get('Package'); sha=fields.get('SHA256','')
            if name in selected and fields.get('Version')==selected[name] and fields.get('Architecture') in ('all','amd64') and re.fullmatch(r'[0-9a-f]{64}',sha):
                expected.setdefault(name,set()).add(sha)
        if set(expected)!=set(selected):
            raise RuntimeError('Missing authenticated Debian SHA256: '+str(sorted(set(selected)-set(expected))))
        run(*apt,'-y','--download-only','--no-install-recommends','install','graphviz')
        print('[Cinter setup] Verifying native Debian downloads against authenticated SHA256',flush=True)
        destination=scratch/'Tools'; destination.mkdir()
        # Extract into individual scratch directories so package symlinks cannot
        # redirect later package extraction outside the destination.
        unpack=Path(native_tmp)/'debian-packages'; unpack.mkdir()
        notices=destination/'licenses'; notices.mkdir(parents=True,exist_ok=True)
        binaries=destination/'bin'; binaries.mkdir(parents=True,exist_ok=True)
        libraries=destination/'lib'; libraries.mkdir(parents=True,exist_ok=True)
        plugins=libraries/'graphviz'; plugins.mkdir(exist_ok=True)
        package_roots=[]; provenance={}
        for deb in sorted(archives.glob('*.deb')):
            name=subprocess.check_output(['dpkg-deb','-f',str(deb),'Package'],text=True).strip()
            version=subprocess.check_output(['dpkg-deb','-f',str(deb),'Version'],text=True).strip()
            if selected.get(name)!=version: continue
            if name in provenance: raise RuntimeError('Duplicate resolved Debian package: '+name)
            sha=hashlib.sha256(deb.read_bytes()).hexdigest()
            if sha not in expected[name]:
                raise RuntimeError('Native Debian archive SHA256 mismatch: '+str(deb))
            provenance[name]={'version':version,'sha256':sha}
            if name in ('libc6','libc-bin','libc-dev-bin'): continue
            folder=unpack/deb.stem; folder.mkdir()
            run('dpkg-deb','-x',deb,folder); package_roots.append(folder)
            notice=folder/'usr/share/doc'/name/'copyright'
            if notice.is_file() and notice.resolve().is_relative_to(folder.resolve()):
                shutil.copy2(notice,notices/(name+'.copyright'))
        if set(provenance)!=set(selected): raise RuntimeError('Missing authenticated Debian package archives: '+str(sorted(set(selected)-set(provenance))))
        (notices/'debian-packages.json').write_text(json.dumps(provenance,sort_keys=True,indent=2)+'\n')
        # Debian uses SONAME symlinks and Graphviz command aliases. Flatten these
        # into real files, resolving only within the authenticated package payloads.
        def copy(src,dst):
            if not src.is_file(): return
            if dst.exists():
                if hashlib.sha256(src.read_bytes()).digest()!=hashlib.sha256(dst.read_bytes()).digest():
                    raise RuntimeError('Conflicting Debian IF package member: '+str(dst))
                return
            shutil.copy2(src,dst)
        def package_file(relative,seen=()):
            if relative in seen: raise RuntimeError('Cyclic package alias: '+relative)
            for folder in package_roots:
                src=folder/relative
                if src.is_symlink():
                    link=os.readlink(src)
                    import posixpath
                    joined=posixpath.normpath(link.lstrip('/') if link.startswith('/') else posixpath.join(posixpath.dirname(relative),link))
                    if joined.startswith('../'): raise RuntimeError('Unsafe package alias: '+relative)
                    return package_file(joined,(*seen,relative))
                if src.is_file() and src.resolve().is_relative_to(folder.resolve()): return src
            raise RuntimeError('Missing package file: '+relative)
        for folder in package_roots:
            for base in (folder/'usr/lib/x86_64-linux-gnu',folder/'lib/x86_64-linux-gnu'):
                if not base.is_dir(): continue
                for src in sorted(base.glob('*.so*')):
                    if src.is_file() and src.resolve().is_relative_to(folder.resolve()): copy(src,libraries/src.name)
                for src in sorted((base/'graphviz').glob('*.so*')):
                    if src.is_file() and src.resolve().is_relative_to(folder.resolve()): copy(src,plugins/src.name)
        for name in ('dot','neato'):
            copy(package_file('usr/bin/'+name),binaries/name)
            if not (binaries/name).is_file(): raise RuntimeError('Debian Graphviz missing '+name)
        env=dict(os.environ,LD_LIBRARY_PATH=str(libraries),GVBINDIR=str(plugins))
        run(binaries/'dot','-c',env=env)
        result=subprocess.run([str(binaries/'dot'),'-Tsvg'],input='digraph { a -> b }',text=True,capture_output=True,check=True,env=env)
        if '<svg' not in result.stdout: raise RuntimeError('Staged Linux Graphviz SVG probe failed')
        # The official .deb includes the complete command-line compiler and resources.
        official=Path(native_tmp)/'official-inform'; official.mkdir()
        native_inform=scratch/inform_deb.name
        inform_sha=hashlib.sha256(inform_deb.read_bytes()).hexdigest()
        shutil.copy2(inform_deb,native_inform)
        if hashlib.sha256(native_inform.read_bytes()).hexdigest()!=inform_sha:
            raise RuntimeError('Inform archive changed while copying to native storage')
        run('dpkg-deb','-x',native_inform,official)
        home=destination/'Inform7'; compilers=home/'Compilers'; compilers.mkdir(parents=True)
        for name in ('inform7','inform6','inblorb'):
            source=official/'usr/lib/x86_64-linux-gnu/inform7-ide'/name
            if not source.is_file(): raise RuntimeError('Official Linux Inform compiler missing: '+str(source))
            shutil.copy2(source,compilers/name)
        # The Linux package calls this resource directory inform7-ide, not Internal.
        resources=official/'usr/share/inform7-ide'
        for member in resources.rglob('*'):
            if member.is_symlink() and not member.resolve().is_relative_to(resources.resolve()):
                raise RuntimeError('Official Inform resource link escapes package: '+str(member))
        shutil.copytree(resources,home/'Internal')
        notice=official/'usr/share/doc/inform7-ide/copyright'
        if notice.is_file(): shutil.copy2(notice,notices/'inform7-ide.copyright')
        # Do not expose a partially extracted product to the shared mount.
        shutil.copytree(destination,published)
        for src in destination.rglob('*'):
            if src.is_file():
                dst=published/src.relative_to(destination)
                if hashlib.sha256(src.read_bytes()).digest()!=hashlib.sha256(dst.read_bytes()).digest():
                    raise RuntimeError('Linux IF staged copy SHA256 mismatch: '+str(dst))
    print('[Cinter setup] Linux IF upstream packages staged and Graphviz SVG probe passed',flush=True)


def _acquire_foreign_tools(repo,system,arch,report):
    """Setup-only target acquisition using the existing Terminal AMD64 runner."""
    import inspect
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    from cf.io.CinterIO import cinterforgeSiblingRepoPath
    target=tools_target(system,arch)
    verified_inventory = False
    try:
        _validate_tools(target,system,arch)
        receipt=json.loads((target/'Inform/inform.json').read_text())
        inventory=json.loads((target.parent/'tools-acquisition.json').read_text())
        expected={'linux':'linux-x64','win':'windows-x64'}[system]
        if inventory=={'platform':platform_key(system,arch),'files':_inventory(target)} and receipt.get('schema')==build_if_inform_toolchain.SCHEMA and receipt.get('platform')==expected and receipt.get('inform7_present'):
            records=receipt.get('tools',[])
            if {entry['kind'] for entry in records}=={'inform6','inform7'} and all(
                (target/'Inform'/entry['file']).is_file() and digest(target/'Inform'/entry['file'])==entry['sha256']
                for entry in records):
                verified_inventory = True
                if all(build_if_inform_toolchain.compiler_probe_passed(
                        entry['kind'], entry.get('probe_returncode'), entry.get('probe', ''))
                        for entry in records):
                    build_if_inform_toolchain.require_standalone_inform6(target, system)
                    report(f'[Cinter setup] Reusing verified IF target tools: {target}')
                    return
    except (OSError,ValueError,RuntimeError,KeyError,TypeError): pass
    if native_target()!=('mac','arm64') or (system,arch) not in (('linux','x64'),('win','x64')):
        raise RuntimeError(f'Foreign IF acquisition requires the existing macOS AMD64 backend: {system}/{arch}')
    target.parent.mkdir(parents=True,exist_ok=True)
    # A previously receipted target that no longer matches its receipt must
    # be reacquired, not merely re-hashed. Legacy complete trees may be
    # adopted once after the original target compiler probes.
    adopt=verified_inventory
    if not (target.parent/'tools-acquisition.json').exists():
        try:
            _validate_tools(target,system,arch)
            adopt=True
        except (OSError,ValueError,RuntimeError): pass
    archive=None if adopt else _target_archive(system,arch,report)
    terminal=cinterforgeSiblingRepoPath('CinterForgeTerminal',repo)
    sys.path.insert(0,str(terminal))
    try:
        from host.lifecycle.amd64_backend import managed_amd64_backend
        from host.windows.windows_environment import WindowsCrossEnvironment
        with tempfile.TemporaryDirectory(prefix='if-acquire-',dir=target.parent) as temp:
            scratch=Path(temp); candidate=scratch/'Tools'
            # Reuse complete retained trees even if they predate the acquisition receipt.
            if adopt: _copy(target,candidate)
            if not adopt and archive is not None:
                unpacked=scratch/'archive'; unpacked.mkdir()
                env_bundle._safe_extract_tar(archive,unpacked)
                sources=[unpacked,*[p.parent for p in unpacked.rglob('manifest.json') if p.parent.name=='Tools']]
                source=next((p for p in sources if (p/'manifest.json').is_file() and
                    json.loads((p/'manifest.json').read_text()).get('platform')==platform_key(system,arch)),None)
                if source is None: raise RuntimeError(f'Wrong IF native runtime archive: {archive}')
                _copy(source,candidate)
            with managed_amd64_backend(root().parent,setup=True):
                cross=WindowsCrossEnvironment(root().parent).ensure_portable_image()
                if system=='win': cross.prepare_wine_runtime()
                def execute(command,**kwargs):
                    result=cross.execute(env_bundle._target_scratch_command(command,cross,scratch,system),cwd=scratch,timeout=1800,stream_output=True,**kwargs)
                    if result.returncode: raise RuntimeError(f'IF target command failed ({result.returncode}): {command[0]}: {(result.stdout or "")[-2000:]}')
                    return result
                if adopt or archive is not None:
                    resolved = _validate_tools(candidate, system, arch)
                else:
                    if system=='win':
                        env_bundle._stage_windows_if_bootstrap(repo,root().parent)
                        def install(exe,home):
                            dest='Z:'+cross.path(home).replace('/','\\')
                            return execute(['wine',cross.path(exe),'/S','/D='+dest])
                        env_bundle._install_windows_if_bootstrap(repo,tools=candidate,installer_root=scratch/'InformInstaller',run_installer=install)
                    else:
                        # Pinned official Inform release (not a source build).
                        name='inform7-ide_2.0.0-1_amd64.deb'
                        cache=root()/'ToolBundles/LinuxInteractiveFictionTools'
                        deb=cache/name
                        env_bundle._download('https://github.com/ganelson/inform/releases/download/v10.1.2/'+name,deb)
                        # A legacy Graphviz-only bundle is retained, but the
                        # authenticated upstream closure is staged independently.
                        code=inspect.getsource(_linux_if_packages)+'\nimport sys\n_linux_if_packages(*sys.argv[1:])'
                        execute(['python3','-B','-I','-c',code,cross.path(candidate),cross.path(deb),cross.path(cache/'apt')],network=True)
                        _record(candidate/'manifest.json',{'schema':'cinterforge.if.runtime-tools.v1','platform':platform_key(system,arch),
                            'tools':{'dot':'bin/dot','neato':'bin/neato'},'inform_release':'10.1.2','inform_archive_sha256':digest(deb)})
                    resolved=_validate_tools(candidate,system,arch)
                # Reuse the existing Inform compiler staging/manifest producer.
                # Run version probes on the target, never on macOS.
                def probe(path, arguments):
                    command=(['wine'] if system=='win' else [])+[cross.path(path),*arguments]
                    return cross.execute(env_bundle._target_scratch_command(command,cross,scratch,system),cwd=scratch,timeout=60,stream_output=True)
                def extract_standalone_deb(archive, destination):
                    code = ("import pathlib, shutil, subprocess, sys, tempfile\n"
                            "with tempfile.TemporaryDirectory(prefix='cinter-inform6-', dir='/tmp') as scratch:\n"
                            "    root = pathlib.Path(scratch)\n"
                            "    subprocess.run(['dpkg-deb', '-x', sys.argv[1], str(root)], check=True)\n"
                            "    source = root / 'usr/bin/inform6'\n"
                            "    target = pathlib.Path(sys.argv[2]) / 'usr/bin/inform6'\n"
                            "    target.parent.mkdir(parents=True, exist_ok=True)\n"
                            "    shutil.copy2(source, target)\n")
                    execute(['python3', '-B', '-I', '-c', code, cross.path(archive), cross.path(destination)])
                resolved['inform6'] = build_if_inform_toolchain.acquire_standalone_inform6(
                    candidate, root() / 'ToolBundles/Inform6Compiler', system, report,
                    extract_deb=extract_standalone_deb)
                build_if_inform_toolchain.stage_compilers(resolved,candidate/'Inform',
                    'windows-x64' if system=='win' else 'linux-x64',probe)
                # Relocated RuntimeEnv Test, not these acquisition probes,
                # establishes actual compilation acceptance.
                _validate_tools(candidate,system,arch)
                _stage_tools(candidate,target,system,arch,report)
                _record(target.parent/'tools-acquisition.json',{'platform':platform_key(system,arch),'files':_inventory(target)})
    finally:
        sys.path.remove(str(terminal))

def _environment(tools=None):
    env=dict(os.environ,CINTERFORGE_UPDATE_DATA_PIPELINE='1',
             CINTERFORGE_STORAGE_ROOT=str(root().parent),
             CINTERFORGE_IF_BROWSER_CODE_ROOT=str(browser_root()),
             CINTERFORGE_IF_RUNTIME_ROOT=str(root()/'Tools'),
             PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
    env.pop('CINTERFORGE_INSTALL_STORAGE_ROOT',None)
    if tools:
        env.update(CINTERFORGE_INFORM_HOME=str(tools['home']),CINTERFORGE_INFORM6=str(build_if_inform_toolchain.require_standalone_inform6(tools['home'].parent, native_target()[0])),CINTERFORGE_GRAPHVIZ_DOT=str(tools['dot']))
    # Keep the legacy browser test runtime's cache inside Builds.
    env['PLAYWRIGHT_BROWSERS_PATH']=str(root()/'Intermediates/Playwright')
    return env

def _run(python, module, report, env, *args, expected_publish_route=None):
    if expected_publish_route is None:
        cmd=[str(python),'-B','-m',module,*map(str,args)]
    else:
        # Publish from the owning checkout, never a same-named installed module
        # reached via an inherited Python path. The publisher owns R2 routing.
        script=SERVER.joinpath(*module.split('.')).with_suffix('.py')
        if not script.is_file() or not script.resolve().is_relative_to(SERVER.resolve()):
            raise RuntimeError(f'Current IF publisher missing: {script}')
        env=dict(env,PYTHONPATH=str(SERVER),CINTER_REPO_ROOT=str(SERVER),CINTER_SERVER_ROOT=str(SERVER))
        env.pop('CINTERFORGE_IF_TOOLCHAIN_ROOT',None)
        cmd=[str(python),'-B','-u',str(script),*map(str,args)]
    report('[Cinter IF] '+' '.join(cmd))
    with subprocess.Popen(cmd,cwd=SERVER,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace') as p:
        pending_route=expected_publish_route
        for line in p.stdout:
            line=line.rstrip('\n')
            report(line)
            if pending_route is not None and line.strip():
                # The existing channel-aware publisher announces its destination
                # before any packaging or upload steps. Do not continue a child
                # that has announced the default/internal or another wrong route.
                if line.strip()!=pending_route:
                    if p.poll() is None:
                        p.terminate()
                        try: p.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            p.kill(); p.wait()
                    raise RuntimeError(f'IF publish destination not confirmed: expected {pending_route!r}, got {line!r}')
                pending_route=None
        if p.wait(): raise RuntimeError(f'Existing IF producer failed ({p.returncode}): {module}')
        if pending_route is not None:
            raise RuntimeError(f'IF publisher exited without confirming destination: {pending_route}')

def _ensure_projects(report):
    from cf.ifserver.data.story_registry import story_specs
    from . import if_starter_resource_sync
    projects=story_root(); projects.mkdir(parents=True,exist_ok=True)
    # CraftU is a new local project, not a required member of an older release.
    required={spec.story_id for spec in story_specs() if spec.alias != 'craftu'} | {'STORY-Frobozz'}
    present={p.name for p in projects.glob('STORY-*') if p.is_dir()}
    if not required.issubset(present):
        bundles=root()/'ToolBundles'; starter=root()/'Intermediates/Interactive Fiction Starter Pack'
        local=bundles/'InteractiveFictionStoryPacks'
        local_resources=bundles/'InteractiveFictionStarterResources/resource_manifest.json'
        config=Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or os.environ.get('CINTER_CLOUDFLARE_CONFIG') or str(Path.home()/'cfdev/config.json')).expanduser()
        provider=os.environ.get('CINTERFORGE_IF_PUBLISH_PROVIDER','cloudflare_r2_usdz')
        base=os.environ.get('CINTERFORGE_IF_STARTER_BUNDLE_BASE_URL','https://cdndev.ucreg.io/interactive-fiction').rstrip('/')
        # Do not modify the installed starter tree or overwrite any existing project.
        with tempfile.TemporaryDirectory(prefix='if-project-restore-',dir=root()) as tmp:
            scratch=Path(tmp); restored=scratch/'Projects'; generic=scratch/'Starter'
            if starter.is_dir(): _copy(starter,generic)
            elif local_resources.is_file(): if_starter_resource_sync.install(generic,str(local_resources),None)
            else: if_starter_resource_sync.install(generic,base+'/resources/resource_manifest.json',base+'/resources',r2_config=config if config.is_file() else None,r2_provider=provider)
            if (local/'manifest.json').is_file():
                build_if_story_pack_bundle.validate_bundle(local)
                build_if_story_pack_bundle.install(local,restored,generic)
            else:
                cache=bundles/'InteractiveFictionStoryPacksDownload'
                if config.is_file():
                    build_if_story_pack_bundle.install_r2(config,provider,os.environ.get('CINTERFORGE_IF_STORY_PACK_PREFIX','interactive-fiction/story-packs'),cache,restored,generic)
                else:
                    build_if_story_pack_bundle.install_remote(base+'/story-packs',cache,restored,generic)
            for project in sorted(restored.glob('STORY-*')):
                destination=projects/project.name
                if not destination.exists(): project.replace(destination); report('[Cinter setup] Restored existing project '+project.name)
        present={p.name for p in projects.glob('STORY-*') if p.is_dir()}
    missing=required-present
    if missing: raise RuntimeError('Required existing IF projects are absent: '+', '.join(sorted(missing)))
    report('[Cinter setup] IF projects: '+', '.join(sorted(present)))


def setup_target_tools(system, arch, report):
    """Acquire only native target tools; never process or publish projects."""
    if (system, arch) == native_target():
        _native_tools(WORKSPACE, report)
    else:
        build_if_inform_toolchain.ensure_inform6_library(
            root() / 'Tools', root() / 'ToolBundles/Inform6Library', report)
        _acquire_foreign_tools(WORKSPACE, system, arch, report)


def setup(python, report, *, target):
    """Prepare the existing IF dependencies without building or testing stories."""
    root().mkdir(parents=True,exist_ok=True)
    _ensure_projects(report)
    tools=_native_tools(WORKSPACE,report)
    system,arch=target
    if target!=native_target():
        _acquire_foreign_tools(WORKSPACE,system,arch,report)
    source=SERVER/'cf/ifserver/resources/Code'; _copy(source,browser_root())
    # The checked-in browser runtime already contains these exact pinned libraries.
    # Reuse the original authority migration, including existing Babylon manifest.
    fallback=browser_root()/'IFPlayer/Runtime/Libs/vendor/babylon/9.26.1'
    durable=browser_root()/'Libs/Babylon/9.26.1'
    if not durable.is_dir() and fallback.is_dir(): _copy(fallback,durable)
    env=_environment(tools)
    # Legacy browser assets are retained; interpreter selection happens at Build.
    _run(python,'cf.build_cinterforge.interactiveFiction.build_if_collaboration',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.runtime.pin_ifplayer_browser_libs',report,env,'--repo-root',WORKSPACE)
    # Acquire the complete Bocfel distribution before consolidating browser
    # assets. Headless traversal and independent web-tool packaging need it.
    _run(python,'cf.build_cinterforge.interactiveFiction.lifecycle',report,env,'browser-inputs')
    _run(python,'cf.build_cinterforge.runtime.external_frontend_libs',report,env,'--repo-root',WORKSPACE,'--runtime-subset')
    _run(python,'cf.ifserver.maintenance.update_data',report,env,'--repo-root',WORKSPACE,'--prepare-only')
    _run(python,'cf.build_cinterforge.runtime.client_vendor',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.runtime.frontend_dependency_audit',report,env,'--repo-root',WORKSPACE)
    _record(root()/'Intermediates/RuntimeEnvIF/setup.json',{'schema':SCHEMA,'phase':'dependency-preparation','projects':sorted(p.name for p in story_root().glob('STORY-*')),'native':list(native_target())})
    report('[Cinter setup] PASS: IF dependency preparation; story production deferred to Build')

def project_bundle(): return root()/'ToolBundles/InteractiveFictionStoryPacks'

# Use the existing Pack content-hash memo for lifecycle freshness, too.  A
# changed download implementation is not a changed compiler or story input.
_BUILD_IGNORE = build_if_packs.STARTER_IGNORE + ('.git', 'node_modules', '.pytest_cache')
_AUTHORED_IGNORE = _BUILD_IGNORE + ('Intermediates', 'Build', 'Index', 'Release', 'Validation')


def build_signature(paths, hashes, *, ignore=_BUILD_IGNORE, required=False):
    """Hash names, contents and modes, not timestamps or transient work paths.

    Optional paths record absence (including added/deleted authored inputs).
    Required output roots must actually exist before a success receipt is issued.
    Reuse the Pack producer's stat-keyed SHA-256 memo; never trust mtime alone.
    """
    rows = []
    for path in sorted(set(map(Path, paths)), key=str):
        if path.is_dir():
            dirs, files = build_if_packs._tree(path, hashes, ignore=ignore)
            rows.append((str(path), sorted(dirs), sorted(files.items())))
        elif path.is_file():
            rows.append((str(path), hashes.digest(path)))
        elif required:
            return None
        else:
            rows.append((str(path), 'missing'))
    return hashlib.sha256(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode()).hexdigest()


def _build_projects():
    return sorted(p for p in story_root().glob('STORY-*') if p.is_dir())


def _project_inputs(project):
    # Source, legacy Data and Project metadata are authored. Game, Site, Story,
    # Play and Validation are producer outputs, never authored invalidators.
    return [project / name for name in ('Source', 'Data', 'Project',
            'thumbnail.png', 'thumbnail.jpg', 'thumbnail.jpeg', 'thumbnail.svg')]


def _production_recipes():
    cf = SERVER / 'cf'
    ifs = cf / 'ifserver'
    # Acquisition implementations and tests do not change the produced story
    # bytes. Bind the *actual* prepared tool/browser bytes below instead.
    return ([p for p in ifs.iterdir() if p.name not in ('maintenance', 'resources', 'tests', '__pycache__')]
            + [p for p in (ifs / 'maintenance').iterdir()
               if p.name not in ('install', 'tests', '__pycache__') and not p.name.endswith('_install.py')]
            + [p for p in (ifs / 'resources').iterdir() if p.name != 'Code']
            + [cf / 'io', cf / 'imaging', cf / 'build_cinterforge/common',
               cf / 'build_cinterforge/input', SERVER / 'ServerSDK/Common/InteractiveFiction'])


def _production_signature(hashes):
    from cf.io.CinterIO import application_root
    paths = _production_recipes() + [root()/'Tools', browser_root(),
             root()/'GraphViz/Web', root()/'GraphViz/graphviz_wasm.json', root()/'Glulxe/Runtime',
             application_root()/'Assets/IFArtwork']
    # Native tools and browser inputs include real content, not Setup's
    # timestamps, logs, scratch paths or the download transport implementation.
    authored = [p for project in _build_projects() for p in _project_inputs(project)]
    return [build_signature(paths, hashes),
            build_signature(authored, hashes, ignore=_AUTHORED_IGNORE),
            os.environ.get('CINTERFORGE_IF_ZMACHINE_BACKEND', 'javascript')]


def _catalog_outputs(hashes):
    from cf.ifserver.data.project_paths import project_validation_root
    intermediate = root()/'Intermediates'
    payload = intermediate/'ProductStaging/Interactive Fiction Starter Pack'
    catalog = payload/'interactive_fiction.json'
    report = story_root()/'validation_report.json'
    if not catalog.is_file() or not report.is_file():
        return None
    try:
        rows = json.loads(catalog.read_text())['items']
        proofs = json.loads(report.read_text())
        if not rows or not proofs['all_passed']:
            return None
        paths = [catalog, report, payload/'Cards', payload/'Stories', payload/'Artwork',
                 payload/'Graphs', payload/'Runtime']
        for row in rows:
            sid = row['story_id']
            paths.extend((payload/'Cards'/f'{sid}.jpg', payload/row['runtime_relative_path']))
            if row.get('source_candidate'):
                paths.append(intermediate/'SourceStoryCandidates'/sid/row['source_candidate'])
        for proof in proofs['stories']:
            folder = project_validation_root(story_root()/proof['story_id'])/'Solution'
            paths.extend(folder/name for name in ('solution.json','solution.commands',
                         'solution.transcript.txt','verified_replay.jsonl'))
        # Capture generated graphs/plans as well as the compiled products.
        paths += [p for p in payload.iterdir() if p.name != 'Products']
        return build_signature(paths, hashes, required=True)
    except (KeyError, TypeError, ValueError):
        return None


def _pack_context():
    # Asset management imports the full runtime (including openpyxl and the
    # Card image dependencies). Only invoke this in the verified RuntimeEnv.
    from cf.ifserver.assets.asset_management import assets_root
    from .stage_if_story_products import _public_asset_base_url
    return str(assets_root()), _public_asset_base_url()


def _pack_context_in_runtime(python, report, env):
    # The outer Server lifecycle runs on the lightweight build Python. Resolve
    # packaging authority under the very same interpreter and environment as
    # the packaging commands, rather than importing the runtime into the host.
    cmd = [str(python), '-B', '-m',
           'cf.build_cinterforge.interactiveFiction.lifecycle', 'pack-context']
    report('[Cinter IF] ' + ' '.join(cmd))
    proc = subprocess.run(cmd, cwd=SERVER, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors='replace')
    prefix = '[Cinter IF pack context] '
    context = []
    for line in proc.stdout.splitlines():
        if line.startswith(prefix):
            context.append(line[len(prefix):])
        else:
            report(line)
    if proc.returncode:
        raise RuntimeError(f'IF RuntimeEnv packaging context failed (exit {proc.returncode})')
    if len(context) != 1:
        raise RuntimeError('IF RuntimeEnv did not return one packaging context')
    result = json.loads(context[0])
    if (not isinstance(result, list) or len(result) != 2
            or not all(isinstance(value, str) and value for value in result)
            or not Path(result[0]).is_absolute()):
        raise RuntimeError('Invalid IF RuntimeEnv packaging context')
    return tuple(result)


def _pack_signature(hashes, *, context=None):
    # Plugins already runs inside its verified RuntimeEnv; Server supplies
    # the context from its separate producer Python explicitly.
    assets, public_url = _pack_context() if context is None else context
    authored = [p for project in _build_projects() for p in _project_inputs(project)]
    recipes = [SERVER/'cf/build_cinterforge/interactiveFiction',
               SERVER/'cf/ifserver/maintenance/runtime_staging.py',
               SERVER/'cf/ifserver/data/project_catalog.py', browser_root(),
               root().parent/'Assets', Path(assets), root()/'Glulxe/Runtime']
    return [_catalog_outputs(hashes), build_signature(recipes, hashes),
            build_signature(authored, hashes, ignore=_AUTHORED_IGNORE),
            public_url]


def _pack_outputs(hashes):
    from cf.ifserver.data.project_paths import project_game_root, project_semantic_root
    intermediate = root()/'Intermediates'
    payload = intermediate/'ProductStaging/Interactive Fiction Starter Pack'
    catalog = payload/'interactive_fiction.json'
    if not catalog.is_file():
        return None
    try:
        rows = json.loads(catalog.read_text())['items']
        if not rows:
            return None
        paths = [payload/'Products', intermediate/'Interactive Fiction Starter Pack',
                 project_bundle(), root()/'ToolBundles/InteractiveFictionStarterResources',
                 root()/'Runtime']
        for row in rows:
            project = story_root()/row['story_id']
            source_backed = bool(row.get('source_candidate'))
            paths += [project_game_root(project, source_backed=source_backed),
                      project_semantic_root(project, source_backed=source_backed)]
            if source_backed:
                paths.append(project/'Site')
        # Test owns Validation independently; a new proof must not invalidate
        # the generated Game/Site/semantic products on the next Build.
        return build_signature(paths, hashes, ignore=_BUILD_IGNORE+('Validation',), required=True)
    except (KeyError, TypeError, ValueError):
        return None


def _build_phase(receipt, inputs, outputs, action, report, label):
    source = inputs()
    result = outputs()
    try:
        previous = json.loads(receipt.read_text())
    except (FileNotFoundError, ValueError):
        previous = None
    if not isinstance(previous, dict):
        previous = None
    if result is not None and previous == {'schema': 1, 'inputs': source, 'outputs': result}:
        report(f'[Cinter IF] CURRENT {label}; verified unchanged inputs and products')
        return False
    reason = ('no prior receipt' if not previous else 'inputs changed'
              if previous.get('inputs') != source else 'output missing or changed')
    report(f'[Cinter IF] BUILD {label}: {reason}')
    receipt.unlink(missing_ok=True)
    action()
    result = outputs()
    if result is None:
        raise RuntimeError(f'Incomplete IF {label} outputs; no success receipt')
    # Some producer operations update retained authored map/thumbnail inputs.
    # Record their final identities rather than forcing a second build.
    _record(receipt, {'schema': 1, 'inputs': inputs(), 'outputs': result})
    return True


def _require_production_setup():
    receipts = root()/'Intermediates/RuntimeEnvIF'
    receipt = receipts/'setup.json'
    if not receipt.is_file() or json.loads(receipt.read_text()).get('phase')!='dependency-preparation':
        raise RuntimeError('Run RuntimeEnv Setup to prepare IF dependencies first')
    return receipts


def ensure_story_production(python, report, *, env=None, hashes=None):
    """Share one current-source production/proof receipt across Server and Plugins.

    The local developer producer uses the prepared canonical Builds tools and
    browser inputs regardless of which verified Python interpreter launched it.
    An extracted RuntimeEnv supplies Python dependencies, not a second story
    producer or a competing compiled-story authority.
    """
    receipts = _require_production_setup()
    if env is None:
        tools = _validate_tools(root()/'Tools', *native_target())
        env = _environment(tools)
    env = dict(env, PYTHONPATH=str(SERVER))
    # Only the current-source developer subprocess uses the canonical tools.
    # The installed Plugins distribution continues to use its sealed RuntimeEnv.
    env.pop('CINTERFORGE_IF_TOOLCHAIN_ROOT', None)
    from cf.ifserver.data.project_catalog import sync_authored_thumbnails
    sync_authored_thumbnails()
    own_hashes = hashes is None
    if own_hashes:
        hashes = build_if_packs._PackHashes(receipts/'build-verification.json')

    def produce():
        _run(python,'cf.ifserver.maintenance.update_data',report,env,'--repo-root',WORKSPACE,'--produce-only')
        _run(python,'cf.ifserver.maintenance.solution_validation',report,env,'--repo-root',WORKSPACE)

    try:
        return _build_phase(receipts/'story-production.json', lambda: _production_signature(hashes),
                            lambda: _catalog_outputs(hashes), produce, report, 'story production and solution proofs')
    finally:
        if own_hashes:
            hashes.save()


def build(python, report):
    receipts = _require_production_setup()
    tools=_validate_tools(root()/'Tools',*native_target()); env=_environment(tools)
    hashes=build_if_packs._PackHashes(receipts/'build-verification.json')
    starter=root()/'Intermediates/Interactive Fiction Starter Pack'
    catalog=root()/'Intermediates/ProductStaging/Interactive Fiction Starter Pack/interactive_fiction.json'

    def package():
        # The existing owners generate Project semantics, Game, Site and Packs.
        _run(python,'cf.build_cinterforge.interactiveFiction.stage_if_story_products',report,env,'--repo-root',WORKSPACE)
        _run(python,'cf.build_cinterforge.interactiveFiction.build_if_packs',report,env,'--repo-root',WORKSPACE)
        _run(python,'cf.build_cinterforge.interactiveFiction.lifecycle',report,env,'runtime-staging')
        _run(python,'cf.build_cinterforge.interactiveFiction.build_if_product_bundle',report,env,'--root',starter,'--write-manifest','--stage-shared-runtime')
        _run(python,'cf.build_cinterforge.interactiveFiction.build_if_story_pack_bundle',report,env,'build','--root',story_root(),'--starter-root',starter,'--output-root',project_bundle(),'--catalog',catalog)
        build_if_story_pack_bundle.validate_bundle(project_bundle())
        _run(python,'cf.build_cinterforge.interactiveFiction.if_starter_resource_sync',report,env,'build','--root',starter,'--publish-root',root()/'ToolBundles/InteractiveFictionStarterResources','--asset-root',root().parent/'Assets','--asset-prefix','assets')

    try:
        context = _pack_context_in_runtime(python, report, env)
        ensure_story_production(python, report, env=env, hashes=hashes)
        _build_phase(receipts/'story-packaging.json', lambda: _pack_signature(hashes, context=context),
                     lambda: _pack_outputs(hashes), package, report, 'story packaging')
    finally:
        hashes.save()
    report('[Cinter build] PASS: original IF solutions, story products and complete project packs')

def test(python, report):
    tools=_validate_tools(root()/'Tools',*native_target())
    env=_environment(tools)
    _run(python,'cf.ifserver.maintenance.update_data',report,env,'--repo-root',WORKSPACE,'--source-acceptance-only')
    _run(python,'cf.ifserver.maintenance.update_data',report,env,'--repo-root',WORKSPACE,'--acceptance-only')


def _headless_native_member(relative, system):
    """The maintainer Inform.app is not the distributed headless runtime."""
    parts=Path(relative).parts
    if system=='mac' and parts[:3]==('Inform7','Contents','MacOS') and len(parts)==4:
        # Keep the actual command-line compiler/packager and adjacent dynamic
        # libraries, not the graphical IDE or its interpreter clients. Preserve
        # the original app-relative resource and library layout for the tools.
        name=parts[-1]
        return name in {'inform7','ni','inform6','inblorb','cBlorb'} or name.endswith(('.dylib','.so'))
    return True


def _payload(system,arch):
    # Preserve the original IF producer code, helpers and browser source. No Server
    # application executable or AI authoring environment is required.
    for sub in ('cf/ifserver','cf/io','cf/imaging','cf/build_cinterforge/interactiveFiction','cf/build_cinterforge/runtime','cf/build_cinterforge/common','cf/build_cinterforge/input','cf/build_cinterforge/publishing'):
        for p in _files(SERVER/sub):
            rel=p.relative_to(SERVER).as_posix()
            if rel.startswith('cf/ifserver/resources/Code/'): continue
            yield IF_PREFIX+'CinterForgeServer/'+rel,p
    yield IF_PREFIX+'CinterForgeServer/cf/__init__.py',SERVER/'cf/__init__.py'
    # Reuse the same headless host on all targets, including native macOS.
    yield IF_PREFIX+'CinterForgeServer/cf/runtime/if_runtime.py',SERVER/'cf/runtime/if_runtime.py'
    yield IF_PREFIX+'CinterForgeServer/cf/runtime/if_titles.json',SERVER/'ServerSDK/Common/InteractiveFiction/if_titles.json'
    entity_catalog = 'ServerSDK/Common/InteractiveFiction/StoryEntities.py'
    yield IF_PREFIX+'CinterForgeServer/'+entity_catalog, SERVER/entity_catalog
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    for name,path in glulxe.verify_local_runtime(root()/'Glulxe/Runtime'/glulxe.VERSION).items():
        yield IF_PREFIX+'Tools/Glulxe/'+name,path
    from cf.ifserver.maintenance.install import rivescript_install as dialogue
    for name,path in dialogue.verify_runtime(root()/'Dialogue/Runtime'/dialogue.VERSION/'StandardBrain').items():
        yield IF_PREFIX+'Tools/Dialogue/'+name,path
    for p in _files(browser_root()):
        yield IF_PREFIX+'CinterForgeServer/cf/ifserver/resources/Code/'+p.relative_to(browser_root()).as_posix(),p
    native=tools_target(system,arch); _validate_tools(native,system,arch)
    build_if_inform_toolchain.require_standalone_inform6(native, system)
    # The same verified, architecture-independent standard library belongs in
    # every target archive, including previously retained foreign tool trees.
    library_path = build_if_inform_toolchain.INFORM6_LIBRARY_PATH
    library = build_if_inform_toolchain.verify_inform6_library(root() / 'Tools' / library_path)
    for p in _files(library):
        yield IF_PREFIX + 'Tools/' + (library_path / p.relative_to(library)).as_posix(), p
    for p in _files(native):
        relative=p.relative_to(native).as_posix()
        if Path(relative).is_relative_to(library_path):
            continue
        if _headless_native_member(relative,system):
            yield IF_PREFIX+'Tools/'+relative,p
    # All third-party browser packages produced by original update_data are retained.
    web=root()/'Intermediates/Publish/ThirdPartyWebTools'
    for p in _files(web): yield IF_PREFIX+'ThirdPartyWebTools/'+p.relative_to(web).as_posix(),p

def seal(archive, system, arch, verify, report):
    """Extend the existing verified RuntimeEnv archive, with an exact manifest."""
    records={}; sources={}
    for name,p in _payload(system,arch):
        if name in records: raise RuntimeError(f'Duplicate IF payload: {name}')
        sources[name]=p; records[name]={'sha256':digest(p),'size':p.stat().st_size,'mode':p.stat().st_mode & 0o777}
    manifest=verify(archive)
    previous={k:v for k,v in manifest['files'].items() if k.startswith(IF_PREFIX)}
    identity={'schema':SCHEMA,'platform':system,'arch':arch,'files':len(records)}
    if previous==records and manifest.get('if_toolchain')==identity:
        validate_environment(manifest,system,arch)
        report(f'[Cinter build] Reusing verified IF toolchain in {archive}'); return
    manifest['files']={k:v for k,v in manifest['files'].items() if not k.startswith(IF_PREFIX)}|records
    manifest['if_toolchain']=identity
    candidate=archive.with_suffix('.if-pending.zip')
    try:
        with zipfile.ZipFile(archive) as src, zipfile.ZipFile(candidate,'w',zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True) as dst:
            for info in src.infolist():
                if info.filename=='manifest.json' or info.filename.startswith(IF_PREFIX): continue
                with src.open(info) as a,dst.open(info,'w',force_zip64=True) as b: shutil.copyfileobj(a,b,1024*1024)
            for name,p in sources.items():
                info=zipfile.ZipInfo.from_file(p,name); info.compress_type=zipfile.ZIP_DEFLATED
                with p.open('rb') as a,dst.open(info,'w',force_zip64=True) as b: shutil.copyfileobj(a,b,1024*1024)
            dst.writestr('manifest.json',json.dumps(manifest,indent=2,sort_keys=True)+'\n')
        verified=verify(candidate); validate_environment(verified,system,arch); candidate.replace(archive)
    finally: candidate.unlink(missing_ok=True)
    report(f'[Cinter build] IF toolchain sealed in {archive}: {len(records)} files')

def _required_player_files():
    player='CinterForgeServer/cf/ifserver/resources/Code/IFPlayer/'
    return tuple(player+n for n in (
        'ifplayer.html', 'Style/ifplayer.css', 'terminalplay.html', 'Style/TerminalPlay.css',
        'Runtime/Terminal/TerminalPlay.js', 'Runtime/Engine/Session/CinterZMachineRuntime.js', 'Runtime/Engine/Session/CinterIFSession.js', 'Runtime/Engine/Play/CIFBrowserHost.js',
        stage_if_story_products.PLAY_BOOTSTRAP, stage_if_story_products.PLAY_FILE_RESOURCES,
        'Runtime/Engine/Play/CIFRuntime.js','Runtime/Engine/Play/CIPlayRuntime.js',
        'Runtime/Engine/Play/CIFRPGRuntime.js','Runtime/Engine/UI/CIFLobby.js',
        'Runtime/Engine/Player/CIFPlayerRPG.js','Runtime/Engine/settings/ifplayer_settings.json',
        'Runtime/Libs/HavokPhysics_umd.js','Runtime/Libs/HavokPhysics.wasm',
        'Runtime/Libs/vue.global.prod.min.js','Runtime/Libs/Colyseus/colyseus.js',
        'Runtime/Libs/vendor/babylon/9.26.1/babylon.js',
        'Runtime/Libs/vendor/babylon/9.26.1/babylon.gui.min.js',
        'Runtime/Libs/vendor/babylon/9.26.1/babylonjs.loaders.min.js',
    )) + tuple('CinterForgeServer/cf/build_cinterforge/interactiveFiction/'+n for n in ('stage_if_story_products.py','build_if_packs.py','terminal_play.py'))

def require_browser_build_inputs():
    """Reject absent or incomplete shared IF products before environment Build."""
    browser = browser_root()
    available = {path.relative_to(browser).as_posix() for path in _files(browser)}
    prefix = 'CinterForgeServer/cf/ifserver/resources/Code/'
    required = {name.removeprefix(prefix) for name in _required_player_files()
                if name.startswith(prefix)}
    required.add('IFPlayer/Runtime/Libs/ZMachine/dist/index.js')
    missing = sorted(required - available)
    if missing:
        raise RuntimeError(f'Incomplete IF browser tree: {browser}; missing: {", ".join(missing)}')
    web = root() / 'Intermediates/Publish/ThirdPartyWebTools'
    if not any(_files(web)):
        raise RuntimeError(f'Empty IF required tree: {web}')


def validate_environment(manifest,system,arch):
    data=manifest.get('if_toolchain',{})
    files={k for k in manifest['files'] if k.startswith(IF_PREFIX)}
    if data!={'schema':SCHEMA,'platform':system,'arch':arch,'files':len(files)}:
        raise RuntimeError('RuntimeEnv has no verified IF toolchain; run RuntimeEnv Setup and Build')
    required=('CinterForgeServer/cf/ifserver/maintenance/update_data.py','CinterForgeServer/cf/ifserver/maintenance/solution_validation.py','CinterForgeServer/cf/ifserver/maintenance/story_build.py','CinterForgeServer/cf/ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine/dist/index.js','Tools/manifest.json','Tools/Inform/inform.json')
    required += _required_player_files()
    required += (build_if_inform_toolchain.standalone_inform6_path(Path('Tools'), system).as_posix(),)
    required += tuple('Tools/' + (build_if_inform_toolchain.INFORM6_LIBRARY_PATH / name).as_posix()
                      for name in (*build_if_inform_toolchain.INFORM6_LIBRARY_FILES, 'library.json'))
    required += ('CinterForgeServer/cf/runtime/if_runtime.py',
                 'CinterForgeServer/cf/runtime/if_titles.json',
                 'CinterForgeServer/cf/io/CinterMarkdownPDF.py',
                 'CinterForgeServer/cf/io/CinterChromium.py',
                 'CinterForgeServer/ServerSDK/Common/InteractiveFiction/StoryEntities.py',
                 'CinterForgeServer/cf/ifserver/engine/conversation.py',
                 'CinterForgeServer/cf/ifserver/engine/story_session.py',
                 'CinterForgeServer/cf/ifserver/resources/Dialogue/smoke.rive',
                 'Tools/Dialogue/manifest.json','Tools/Dialogue/rivescript.min.js',
                 'Tools/Dialogue/RiveScript-LICENSE','Tools/Dialogue/StandardBrain-LICENSE',
                 'Tools/Dialogue/StandardBrain/begin.rive','Tools/Dialogue/StandardBrain/clients.rive',
                 'Tools/Dialogue/StandardBrain/admin.rive')
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    required += tuple('Tools/Glulxe/'+name for name in glulxe.RUNTIME_SHA256)
    excluded=sorted(n for n in files if n.startswith(IF_PREFIX+'Tools/') and not _headless_native_member(n.removeprefix(IF_PREFIX+'Tools/'),system))
    if excluded:
        raise RuntimeError(f'RuntimeEnv contains non-headless macOS Inform application files; run Build: {excluded}')
    missing=[n for n in required if IF_PREFIX+n not in files]
    for name,expected in glulxe.RUNTIME_SHA256.items():
        record=manifest['files'].get(IF_PREFIX+'Tools/Glulxe/'+name)
        if record is not None and record.get('sha256')!=expected:
            raise RuntimeError(f'RuntimeEnv Glulxe member digest mismatch: {name}')
    if missing or not any(n.startswith(IF_PREFIX+'Tools/Inform7/') for n in files) or not any(n.startswith(IF_PREFIX+'ThirdPartyWebTools/') for n in files):
        raise RuntimeError(f'Incomplete RuntimeEnv IF closure: {missing}')

def _validate_source_test_receipt(project, candidate, identity, report, runtime_sha256):
    """Require current reference replay evidence, independently of native coverage."""
    from cf.ifserver.maintenance.update_data import authored_walkthrough

    def invalid():
        raise RuntimeError(f'{project.name}: invalid source-backed Test receipt')

    if (report.get('schema') != 'cinterforge.inform7.source-test.v1'
            or report.get('candidate') != identity
            or report.get('glulxe_runtime_sha256') != runtime_sha256):
        invalid()
    contract = authored_walkthrough(project)
    authored = report.get('authored_replay', {})
    authored_pass = (contract is not None and authored.get('status') == 'passed'
                     and type(authored.get('observed_score')) is int
                     and authored['observed_score'] == contract['expected_score']
                     and authored.get('validation_sha256') == contract['validation_sha256']
                     and authored.get('walkthrough_sha256') == contract['walkthrough_sha256'])
    # When an authored contract exists, missing/stale evidence must not be
    # masked by a successful solver-generated route.
    if contract is not None and not authored_pass:
        invalid()
    native_status = report.get('native_solution', {}).get('status')
    native_supported = (candidate.get('native_profile_supported') is True
                        and candidate.get('compiler_world', {}).get('identity_resolved') is True)
    if native_supported:
        if native_status != 'won' or not report.get('reference_victory_message'):
            invalid()
    elif native_status != 'unsupported' or not authored_pass:
        invalid()


def _validate_source_backed_release_readiness(*, require_test=False):
    """Validate the actual local Game and Site closure, not merely a candidate.

    Stage validates Build bytes without executing a game. Publish also requires
    matching reference replay evidence, independent of native coverage.
    Never accept cached Z-code products for .ni.
    """
    from cf.ifserver.data.project_source import authoritative_ni_source, verify_source_story_product
    from .terminal_play import validate as validate_terminal
    from cf.ifserver.maintenance.install.glulxe_wasm_install import RUNTIME_SHA256
    import tarfile
    for project in sorted(story_root().glob('STORY-*')):
        if not project.is_dir() or authoritative_ni_source(project) is None:
            continue
        metadata=project/'Project/metaproject.json'
        if metadata.is_file():
            authored=json.loads(metadata.read_bytes())
            if (authored.get('schema')=='cinterforge.if.project.v1'
                    and authored.get('project_type')=='Series'
                    and authored.get('play',{}).get('enabled') is False):
                continue
        manifest=project/'Game/manifest.json'
        if not manifest.is_file():
            raise RuntimeError(f'{project.name}: Inform 7 source requires Glulx/Glulxe Story/Play; run Build')
        pack=json.loads(manifest.read_bytes())
        identity=pack.get('source_candidate')
        if pack.get('interpreter')!='glulxe' or not identity:
            raise RuntimeError(f'{project.name}: Inform 7 source requires Glulx/Glulxe Story/Play; refusing stale legacy Pack')
        receipt=verify_source_story_product(project_semantic_root(project, source_backed=True),identity=identity,project=project)
        verify_source_story_product(project/'Game/Story',identity=identity,project=project)
        validate_terminal(project/'Game',project.name)
        archive=project_bundle()/f'{project.name}.tar.gz'
        if not archive.is_file():
            raise RuntimeError(f'{project.name}: current source-backed distribution archive missing')
        with tarfile.open(archive,'r:gz') as tf:
            members=['Game/manifest.json','Game/index.html','Site/index.html','Site/site-manifest.json']
            members.extend(f'{base}/{name}' for base in (project_semantic_root(project, source_backed=True).relative_to(project).as_posix(),'Game/Story')
                           for name in ('candidate.json',*receipt['files']))
            members.extend(f'Game/Runtime/Libs/Glulxe/{name}' for name in RUNTIME_SHA256)
            for rel in members:
                try:
                    member=tf.extractfile(f'{project.name}/{rel}')
                except KeyError as exc:
                    raise RuntimeError(f'{project.name}: missing source-backed archive member {rel}') from exc
                if member is None or hashlib.sha256(member.read()).hexdigest()!=digest(project/rel):
                    raise RuntimeError(f'{project.name}: stale source-backed archive member {rel}')
        if require_test:
            evidence=project_validation_root(project, source_backed=True)/identity/'replay.json'
            if not evidence.is_file():
                raise RuntimeError(f'{project.name}: current source-backed Test receipt missing')
            report=json.loads(evidence.read_bytes())
            _validate_source_test_receipt(project, receipt, identity, report, RUNTIME_SHA256)


def stage(report):
    _validate_source_backed_release_readiness()
    build_if_story_pack_bundle.validate_bundle(project_bundle())
    report('[Cinter stage] verified complete independent IF project bundle')

def publish(python, channel, report):
    _validate_source_backed_release_readiness(require_test=True)
    build_if_story_pack_bundle.validate_bundle(project_bundle())
    if channel=='dryrun': return
    # Share the explicit release-owner decision with RuntimeEnv publication.
    if any((project_semantic_root(p)/'candidate.json').is_file() for p in story_root().glob('STORY-*')):
        from cf.ifserver.maintenance.install.glulxe_wasm_install import require_redistribution_review
        require_redistribution_review(report=report)
    if channel not in ('internal','beta','release'):
        raise ValueError(f'Invalid IF publish channel: {channel}')
    # Match the environment distribution channel policy and the existing
    # publisher's actual destination announcement. Never fall back to internal.
    bucket='cdn-assets-dev' if channel=='internal' else 'cinterforge'
    prefix='CinterForgeServer/Distribution'+('/beta' if channel=='beta' else '')+'/InteractiveFiction'
    route=f'[if-publish] Channel {channel}: {bucket}/{prefix}'
    report(f'[Cinter publish] Required IF destination: {bucket}/{prefix}')
    config=Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or os.environ.get('CINTER_CLOUDFLARE_CONFIG') or str(Path.home()/'cfdev/config.json')).expanduser()
    _run(python,'cf.build_cinterforge.interactiveFiction.publish_interactive_fiction',report,_environment(),'--repo-root',WORKSPACE,'--config',config,'--channel',channel,expected_publish_route=route)

def main():
    if sys.argv[1:]==['pack-context']:
        print('[Cinter IF pack context] ' + json.dumps(_pack_context()))
        return 0
    if sys.argv[1:]==['browser-inputs']:
        from cf.ifserver.maintenance.install.bocfel_wasm_install import ensure_bocfel_wasm
        ensure_bocfel_wasm(WORKSPACE, acquire_missing=True)
        return 0
    if sys.argv[1:]==['runtime-staging']:
        from cf.ifserver.maintenance.runtime_staging import stage_many
        from cf.ifserver.data.project_paths import project_game_root
        ids=sorted(p.name for p in story_root().glob('STORY-*') if (project_game_root(p)/'manifest.json').is_file())
        with tempfile.TemporaryDirectory(prefix='if-runtime-',dir=root()) as tmp:
            saved=Path(tmp)/'Collaboration'
            current=root()/'Runtime/Collaboration'
            if current.is_dir(): _copy(current,saved)
            stage_many(WORKSPACE,ids)
            if saved.is_dir(): _copy(saved,current)
        return 0
    raise SystemExit('IF lifecycle is invoked by Server ./Cinter setup/build/stage/test/publish runtimeenv')
if __name__=='__main__': raise SystemExit(main())
