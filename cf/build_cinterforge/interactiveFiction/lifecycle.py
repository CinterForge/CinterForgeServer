"""Server-owned IF lifecycle adapter. Invokes the original producers, not replacement engines.

Platform-neutral projects have one authority; native Tools are retained per target.
Setup runs the full update-data producer. Build runs solution replay and the original
product/Pack producers. Stage/Test/Publish validate complete project archives.
"""
from __future__ import annotations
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
    return {'dot':dot,'inform6':inform6,'inform7':inform7,'home':home}

def _native_tools(repo, report):
    """Reactivate the existing complete runtime bundle, not a second compiler."""
    from cf.build_cinterforge.runtime import developer_runtime_bundle as env_bundle
    system,arch=native_target(); canonical=root()/'Tools'; target=tools_target(system,arch)
    # Prefer the exact previous complete product (including Graphviz libraries).
    for p in (canonical,target):
        try:
            _validate_tools(p,system,arch)
            if p!=canonical: _copy(p,canonical)
            break
        except (OSError,ValueError,RuntimeError): pass
    else:
        if system=='win':
            env_bundle._stage_windows_if_bootstrap(repo,root().parent)
            env_bundle._install_windows_if_bootstrap(repo)
        else:
            # Restore the same archived runtime named by the original IF setup.
            key=platform_key(system,arch)
            name=f'CinterForge-InteractiveFictionRuntime-v2-{key}.tar.gz'
            cache=root()/'ToolBundles'/name
            explicit=os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_ARCHIVE')
            archive=Path(explicit).expanduser() if explicit else cache
            if not archive.is_file():
                url=os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_URL') or (os.environ.get('CINTERFORGE_IF_RUNTIME_BUNDLE_BASE_URL','https://cdndev.ucreg.io/interactive-fiction/tools').rstrip('/')+'/'+name)
                report(f'[Cinter setup] Restoring existing IF runtime bundle: {url}')
                env_bundle._download(url,archive)
            with tempfile.TemporaryDirectory(prefix='if-native-',dir=root()) as tmp:
                unpacked=Path(tmp); env_bundle._safe_extract_tar(archive,unpacked)
                candidates=[unpacked,*[p.parent for p in unpacked.rglob('manifest.json') if p.parent.name=='Tools']]
                source=next((p for p in candidates if (p/'manifest.json').is_file() and (p/'bin').is_dir()),None)
                if source is None: raise RuntimeError(f'Existing IF native archive has no Tools manifest/bin: {archive}')
                # Older native bundle may have Graphviz but not the official app. Existing
                # compiler producer can complete it from the locally installed Inform app.
                mf=json.loads((source/'manifest.json').read_text())
                if mf.get('schema')!='cinterforge.if.runtime-tools.v1' or mf.get('platform')!=key:
                    raise RuntimeError(f'Wrong IF native runtime archive: {archive}')
                _copy(source,canonical)
    build_if_inform_toolchain.build(repo,require_inform7=True)
    resolved=_validate_tools(canonical,system,arch)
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
        with tempfile.TemporaryDirectory(prefix='if-target-',dir=target.parent) as tmp:
            staged=Path(tmp)/'Tools'; _copy(canonical,staged); _validate_tools(staged,system,arch)
            if _inventory(staged)!=canonical_inventory:
                raise RuntimeError(f'IF native tool copy inventory mismatch: {staged}')
            # Never depend on deleting an earlier backup to activate verified tools.
            # Keep the old tree on the same volume until the new tree is installed.
            backup=None
            if target.exists():
                backup=Path(tempfile.mkdtemp(prefix='Tools.previous-',dir=target.parent))
                target.replace(backup/'Tools')
            try:
                staged.replace(target)
            except BaseException:
                if backup is not None:
                    (backup/'Tools').replace(target)
                    backup.rmdir()
                raise
            if backup is not None:
                try:
                    shutil.rmtree(backup)
                except OSError as exc:
                    # macOS can refuse to remove nonempty app-bundle directories.
                    # The replacement is already verified and active; retain and
                    # report the generated backup rather than fail Setup or purge caches.
                    report(f'[Cinter setup] Retained previous IF tool backup: {backup} ({exc})')
    report(f'[Cinter setup] Native IF tools ready: {target}')
    return resolved

def _environment(tools=None):
    env=dict(os.environ,CINTERFORGE_UPDATE_DATA_PIPELINE='1',
             CINTERFORGE_STORAGE_ROOT=str(root().parent),
             CINTERFORGE_IF_BROWSER_CODE_ROOT=str(browser_root()),
             CINTERFORGE_IF_RUNTIME_ROOT=str(root()/'Tools'),
             PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
    env.pop('CINTERFORGE_INSTALL_STORAGE_ROOT',None)
    if tools:
        env.update(CINTERFORGE_INFORM_HOME=str(tools['home']),CINTERFORGE_INFORM6=str(tools['inform6']),CINTERFORGE_GRAPHVIZ_DOT=str(tools['dot']))
    # Keep the legacy browser test runtime's cache inside Builds.
    env['PLAYWRIGHT_BROWSERS_PATH']=str(root()/'Intermediates/Playwright')
    return env

def _run(python, module, report, env, *args):
    cmd=[str(python),'-B','-m',module,*map(str,args)]
    report('[Cinter IF] '+' '.join(cmd))
    with subprocess.Popen(cmd,cwd=SERVER,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,errors='replace') as p:
        for line in p.stdout: report(line.rstrip('\n'))
        if p.wait(): raise RuntimeError(f'Existing IF producer failed ({p.returncode}): {module}')

def _ensure_projects(report):
    from cf.ifserver.data.story_registry import story_specs
    from . import if_starter_resource_sync
    projects=root()/'Projects'; projects.mkdir(parents=True,exist_ok=True)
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


def setup(python, report, *, target):
    """Run the existing complete update-data producer during Setup."""
    root().mkdir(parents=True,exist_ok=True)
    _ensure_projects(report)
    tools=_native_tools(WORKSPACE,report)
    system,arch=target
    if target!=native_target():
        # Existing native target tools must be staged separately, as the old
        # developer-runtime bootstrap did. Never treat a foreign compiler as native.
        _validate_tools(tools_target(system,arch),system,arch)
    source=SERVER/'cf/ifserver/resources/Code'; _copy(source,browser_root())
    # The checked-in browser runtime already contains these exact pinned libraries.
    # Reuse the original authority migration, including existing Babylon manifest.
    fallback=browser_root()/'IFPlayer/Runtime/Libs/vendor/babylon/9.26.1'
    durable=browser_root()/'Libs/Babylon/9.26.1'
    if not durable.is_dir() and fallback.is_dir(): _copy(fallback,durable)
    env=_environment(tools)
    # Legacy full browser outputs are retained, including Bocfel's web assets;
    # the actual story interpreter stays the existing JavaScript Z-machine.
    _run(python,'cf.build_cinterforge.interactiveFiction.build_if_collaboration',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.runtime.pin_ifplayer_browser_libs',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.runtime.external_frontend_libs',report,env,'--repo-root',WORKSPACE,'--runtime-subset')
    # update_data's original third-party archive stage requires the legacy Bocfel
    # browser output even when the JS interpreter is selected for gameplay.
    _run(python,'cf.build_cinterforge.interactiveFiction.lifecycle',report,env,'browser-inputs')
    _run(python,'cf.ifserver.maintenance.update_data',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.ifserver.maintenance.solution_validation',report,env,'--repo-root',WORKSPACE,'--prepare-sources')
    _run(python,'cf.build_cinterforge.runtime.client_vendor',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.runtime.frontend_dependency_audit',report,env,'--repo-root',WORKSPACE)
    _record(root()/'Intermediates/RuntimeEnvIF/setup.json',{'schema':SCHEMA,'projects':sorted(p.name for p in (root()/'Projects').glob('STORY-*')),'native':list(native_target())})
    report('[Cinter setup] PASS: existing complete IF update-data pipeline')

def project_bundle(): return root()/'ToolBundles/InteractiveFictionStoryPacks'

def build(python, report):
    if not (root()/'Intermediates/RuntimeEnvIF/setup.json').is_file(): raise RuntimeError('Run RuntimeEnv Setup to execute the original IF update-data pipeline first')
    tools=_validate_tools(root()/'Tools',*native_target()); env=_environment(tools)
    env['CINTERFORGE_IF_OFFLINE']='1'
    _run(python,'cf.ifserver.maintenance.solution_validation',report,env,'--repo-root',WORKSPACE)
    # Stage the original product trees before constructing project-owned Play.
    _run(python,'cf.build_cinterforge.interactiveFiction.stage_if_story_products',report,env,'--repo-root',WORKSPACE)
    _run(python,'cf.build_cinterforge.interactiveFiction.build_if_packs',report,env,'--repo-root',WORKSPACE)
    # Preserve the original shared playable runtime staging, including Collaboration.
    _run(python,'cf.build_cinterforge.interactiveFiction.lifecycle',report,env,'runtime-staging')
    starter=root()/'Intermediates/Interactive Fiction Starter Pack'
    catalog=root()/'Intermediates/ProductStaging/Interactive Fiction Starter Pack/interactive_fiction.json'
    _run(python,'cf.build_cinterforge.interactiveFiction.build_if_product_bundle',report,env,'--root',starter,'--write-manifest','--stage-shared-runtime')
    _run(python,'cf.build_cinterforge.interactiveFiction.build_if_story_pack_bundle',report,env,'build','--root',root()/'Projects','--starter-root',starter,'--output-root',project_bundle(),'--catalog',catalog)
    build_if_story_pack_bundle.validate_bundle(project_bundle())
    # Keep full independent starter-resource publication, not merely the zcode files.
    _run(python,'cf.build_cinterforge.interactiveFiction.if_starter_resource_sync',report,env,'build','--root',starter,'--publish-root',root()/'ToolBundles/InteractiveFictionStarterResources','--asset-root',root().parent/'Assets','--asset-prefix','assets')
    report('[Cinter build] PASS: original IF solutions, story products and complete project packs')

def _runtime_tool_files(native, system):
    """Keep the full official installation in Setup's cache, ship headless tools on Mac."""
    for p in _files(native):
        rel=p.relative_to(native).parts
        if system=='mac' and rel[:2]==('Inform7','Contents'):
            # The official Mac app also carries its GUI, Swift compatibility
            # frameworks and separate Zoom/Glulxe/Git clients. The headless
            # producer uses only MacOS compiler/packager binaries and Resources
            # (including Internal and Library). Do not package GUI dependencies.
            if len(rel)>=3 and rel[2]=='MacOS':
                if len(rel)!=4 or rel[3] not in {'inform7','ni','inform6','inblorb','cBlorb'}:
                    continue
            elif len(rel)>=3 and rel[2] not in {'Resources','Info.plist','PkgInfo'}:
                continue
        yield p

def _payload(system,arch):
    # Preserve the original IF producer code, helpers and browser source. No Server
    # application executable or AI authoring environment is required.
    for sub in ('cf/ifserver','cf/io','cf/imaging','cf/build_cinterforge/interactiveFiction','cf/build_cinterforge/runtime','cf/build_cinterforge/common','cf/build_cinterforge/input','cf/build_cinterforge/publishing'):
        for p in _files(SERVER/sub):
            rel=p.relative_to(SERVER).as_posix()
            if rel.startswith('cf/ifserver/resources/Code/'): continue
            yield IF_PREFIX+'CinterForgeServer/'+rel,p
    yield IF_PREFIX+'CinterForgeServer/cf/__init__.py',SERVER/'cf/__init__.py'
    for p in _files(browser_root()):
        yield IF_PREFIX+'CinterForgeServer/cf/ifserver/resources/Code/'+p.relative_to(browser_root()).as_posix(),p
    native=tools_target(system,arch); _validate_tools(native,system,arch)
    for p in _runtime_tool_files(native,system): yield IF_PREFIX+'Tools/'+p.relative_to(native).as_posix(),p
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

def validate_environment(manifest,system,arch):
    data=manifest.get('if_toolchain',{})
    files={k for k in manifest['files'] if k.startswith(IF_PREFIX)}
    if data!={'schema':SCHEMA,'platform':system,'arch':arch,'files':len(files)}:
        raise RuntimeError('RuntimeEnv has no verified IF toolchain; run RuntimeEnv Setup and Build')
    required=('CinterForgeServer/cf/ifserver/maintenance/update_data.py','CinterForgeServer/cf/ifserver/maintenance/solution_validation.py','CinterForgeServer/cf/ifserver/maintenance/story_build.py','CinterForgeServer/cf/ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine/dist/index.js','Tools/manifest.json','Tools/Inform/inform.json')
    missing=[n for n in required if IF_PREFIX+n not in files]
    if missing or not any(n.startswith(IF_PREFIX+'Tools/Inform7/') for n in files) or not any(n.startswith(IF_PREFIX+'ThirdPartyWebTools/') for n in files):
        raise RuntimeError(f'Incomplete RuntimeEnv IF closure: {missing}')

def stage(report):
    build_if_story_pack_bundle.validate_bundle(project_bundle())
    report('[Cinter stage] verified complete independent IF project bundle')

def publish(python, channel, report):
    build_if_story_pack_bundle.validate_bundle(project_bundle())
    if channel=='dryrun': return
    # Preserve the original private story distribution provider and rights policy.
    # Never route restricted projects to a public environment channel.
    report('[Cinter publish] Publishing IF projects through their existing configured provider, independently of RuntimeEnv channel')
    config=Path(os.environ.get('CINTERFORGE_CLOUDFLARE_CONFIG') or os.environ.get('CINTER_CLOUDFLARE_CONFIG') or str(Path.home()/'cfdev/config.json')).expanduser()
    _run(python,'cf.build_cinterforge.interactiveFiction.publish_interactive_fiction',report,_environment(),'--repo-root',WORKSPACE,'--config',config)

def main():
    if sys.argv[1:]==['browser-inputs']:
        from cf.ifserver.maintenance.install.bocfel_wasm_install import ensure_bocfel_wasm
        ensure_bocfel_wasm(WORKSPACE,refresh=False,force=False)
        return 0
    if sys.argv[1:]==['runtime-staging']:
        from cf.ifserver.maintenance.runtime_staging import stage_many
        ids=sorted(p.name for p in (root()/'Projects').glob('STORY-*') if (p/'Play/manifest.json').is_file())
        with tempfile.TemporaryDirectory(prefix='if-runtime-',dir=root()) as tmp:
            saved=Path(tmp)/'Collaboration'
            current=root()/'Runtime/Collaboration'
            if current.is_dir(): _copy(current,saved)
            stage_many(WORKSPACE,ids)
            if saved.is_dir(): _copy(saved,current)
        return 0
    raise SystemExit('IF lifecycle is invoked by Server ./Cinter setup/build/stage/test/publish runtimeenv')
if __name__=='__main__': raise SystemExit(main())
