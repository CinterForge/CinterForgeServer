"""Exercise the original archive verifier, with a small controlled IF closure."""
import zipfile
from pathlib import Path
import pytest
from cf.build_cinterforge.interactiveFiction import lifecycle as i
from cf.build_cinterforge.runtime import developer_runtime_bundle as d


def test_if_runtimeenv_seal_reuse_and_reject_incomplete(tmp_path, monkeypatch):
    data = {'inputs': {'platform':'mac','arch':'arm64'}, 'wheels': {'RuntimeEnv': []}}
    base = tmp_path/'python/bin/python'; base.parent.mkdir(parents=True); base.write_bytes(b'fixture'); base.chmod(0o755)
    archive = tmp_path/'RuntimeEnv.zip'
    verify = lambda p: d._verify_environment_archive(p,data,'RuntimeEnv')
    d._seal_environment_archive(tmp_path,archive,d._environment_candidate_manifest(data,'RuntimeEnv'))
    with pytest.raises(RuntimeError,match='no verified IF'):
        i.validate_environment(verify(archive),'mac','arm64')
    names = ('CinterForgeServer/cf/ifserver/maintenance/update_data.py','CinterForgeServer/cf/ifserver/maintenance/solution_validation.py','CinterForgeServer/cf/ifserver/maintenance/story_build.py','CinterForgeServer/cf/ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine/dist/index.js','Tools/manifest.json','Tools/Inform/inform.json','Tools/Inform7/inform7','ThirdPartyWebTools/browser.zip')
    files=[]
    for n in names:
        p=tmp_path/'fixture'/n; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(n); files.append((i.IF_PREFIX+n,p))
    monkeypatch.setattr(i,'_payload',lambda *args: iter(files))
    i.seal(archive,'mac','arm64',verify,lambda _:None)
    i.validate_environment(verify(archive),'mac','arm64')
    old=i.digest(archive)
    i.seal(archive,'mac','arm64',verify,lambda _:None)
    assert i.digest(archive)==old
    with pytest.raises(RuntimeError,match='no verified IF'):
        i.validate_environment(verify(archive),'win','x64')
    with zipfile.ZipFile(archive,'a') as z:
        z.writestr('python/iftoolchain/unexpected','bad')
    with pytest.raises(RuntimeError,match='inventory mismatch'):
        verify(archive)


def test_inform_setup_reuses_read_only_compilers_and_replaces_changed(tmp_path, monkeypatch):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as tools
    compiler = tmp_path / 'upstream' / 'inform'
    compiler.parent.mkdir()
    compiler.write_text('#!/bin/sh\necho Inform 6.41\n')
    compiler.chmod(0o555)
    monkeypatch.setattr(tools, 'cinterforgeBuildsRootPath', lambda _: tmp_path / 'Builds')
    monkeypatch.setattr(tools, 'find', lambda _: {'inform6': compiler})
    monkeypatch.setattr(tools.platform, 'system', lambda: 'Darwin')
    destination = tools.build(tmp_path) / 'macos-arm64/inform'
    assert destination.stat().st_mode & 0o777 == 0o555
    original_inode = destination.stat().st_ino
    tools.build(tmp_path)
    assert destination.stat().st_ino == original_inode
    compiler.chmod(0o755)
    compiler.write_text('#!/bin/sh\necho Inform 6.42\n')
    compiler.chmod(0o555)
    tools.build(tmp_path)
    assert destination.read_bytes() == compiler.read_bytes()
    assert destination.stat().st_mode & 0o777 == 0o555
    assert compiler.stat().st_mode & 0o777 == 0o555
    source = compiler.parent
    target = tmp_path / 'restored'
    i._copy(source, target)
    compiler.chmod(0o755)
    compiler.write_text('#!/bin/sh\necho Inform 6.43\n')
    compiler.chmod(0o555)
    i._copy(source, target)
    assert (target / 'inform').read_bytes() == compiler.read_bytes()
    assert (target / 'inform').stat().st_mode & 0o777 == 0o555


def test_ifplayer_codeoss_reuses_legacy_archive_without_touching_terminal(tmp_path, monkeypatch):
    import json
    import shutil
    from cf.ifserver.engine import build_layout
    from cf.ifserver.maintenance.install import codeoss_install as code
    from cf.build_cinterforge.runtime import third_party_web_tools as packs
    from cf.build_cinterforge.runtime import client_vendor

    builds = tmp_path / 'Builds'
    monkeypatch.setattr(build_layout, 'builds_root', lambda _: builds)
    authored = tmp_path / 'Code/IFPlayer/Authoring/codeoss_extension'
    authored.mkdir(parents=True)
    (authored / 'extension.js').write_text('legacy extension')
    (authored / 'package.json').write_text(json.dumps({'browser': './extension.js'}))
    monkeypatch.setattr(code, 'if_browser_code_root', lambda _: tmp_path / 'Code')
    terminal = builds / 'InteractiveFiction/CodeOSS'
    root = build_layout.codeoss_root(tmp_path)
    assert root == terminal.with_name('IFPlayerCodeOSS')
    assert packs.tool_root(tmp_path, 'CodeOSS') == root
    assert packs.tool_root(tmp_path, 'Blockbench') == terminal.with_name('Blockbench')
    monkeypatch.setattr(code, 'codeoss_build_root', lambda _: root)

    # Real package verifier and actual archive round-trip; tiny static fixture.
    web = root / 'Web'
    required = set(packs.WEB_TOOLS['CodeOSS']['required']) | {
        'out/vs/code/browser/workbench/workbench.js', 'out/nls.messages.js',
    }
    for name in required:
        path = web / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture')
    (web / 'resources').mkdir()
    workbench = web / 'out/vs/code/browser/workbench/workbench.html'
    workbench.write_text("<script>new URL(document.getElementById('vscode-workbench-web-base-url').getAttribute('data-settings'), window.location.href).toString().replace(/\\/$/, '')</script>")
    workbench.with_name('workbench.js').write_text('vscode-workbench-builtin-extensions')
    for name in code.CODEOSS_REQUIRED_BROWSER_EXTENSIONS:
        ext = web / 'extensions' / name
        ext.mkdir(parents=True)
        (ext / 'package.json').write_text(json.dumps({'browser': './index.js'}))
        (ext / 'index.js').write_text('fixture')
    ext = web / 'extensions/cinterforge-if'
    shutil.copytree(authored, ext)
    (ext / 'package.json').write_text(json.dumps({'browser': './extension.bundle.js'}))
    (ext / 'extension.bundle.js').write_text('fixture bundled extension')
    manifest = {'schema': code.CODEOSS_SCHEMA, 'repository': code.CODEOSS_REPOSITORY,
                'commit': code.CODEOSS_REF, 'ref': code.CODEOSS_REF, 'web': str(web)}
    (root / 'codeoss.json').write_text(json.dumps(manifest))
    archive = builds / 'InteractiveFiction/Intermediates/Publish/ThirdPartyWebTools' / packs.archive_name('CodeOSS')
    # resources is an empty directory in this fixture; transport archives only
    # files, so provide a real resource as production does.
    (web / 'resources/icon.txt').write_text('fixture')
    packs.prepare_tool_archive(tmp_path, 'CodeOSS', archive)
    shutil.rmtree(root)
    (terminal / 'Source').mkdir(parents=True)
    (terminal / 'Source/local-edit.ts').write_text('current fork')
    (terminal / 'Web').mkdir()
    (terminal / 'Web/marker').write_text('current Terminal build')
    (terminal / 'codeoss.json').write_text(json.dumps({'repository':'https://github.com/CinterForge/CinterForgeCode.git'}))
    before = {p.relative_to(terminal):p.read_bytes() for p in terminal.rglob('*') if p.is_file()}
    monkeypatch.setattr(code, '_sync_checkout', lambda *a, **k: pytest.fail('unexpected upstream build'))
    got = code.ensure_codeoss(tmp_path, refresh=True)
    assert got['commit'] == code.CODEOSS_REF
    assert got['web'] == str(web)
    assert (web / 'extensions/cinterforge-if/extension.js').read_text() == 'legacy extension'
    assert {p.relative_to(terminal):p.read_bytes() for p in terminal.rglob('*') if p.is_file()} == before
    # Both distribution formats must consume the IFPlayer root, not Terminal.
    monkeypatch.setattr(client_vendor, 'vendor_root', lambda _: tmp_path/'vendor')
    client_vendor.build_tool(tmp_path, 'CodeOSS')
    with zipfile.ZipFile(tmp_path/'vendor/CodeOSS.cflib') as z:
        assert z.read('extensions/cinterforge-if/extension.js') == b'legacy extension'
    shutil.rmtree(root)
    packs.install_tool_archive(tmp_path, 'CodeOSS', archive)
    assert (web / 'extensions/cinterforge-if/extension.js').is_file()
    assert {p.relative_to(terminal):p.read_bytes() for p in terminal.rglob('*') if p.is_file()} == before


def test_ifplayer_codeoss_refuses_foreign_checkout_without_mutating_it(tmp_path):
    import shutil
    import subprocess
    from cf.ifserver.maintenance.install import codeoss_install as code
    git = shutil.which('git')
    if git is None:
        pytest.skip('git unavailable')
    source = tmp_path / 'Source'
    subprocess.run([git, 'init', '-q', str(source)], check=True)
    subprocess.run([git, '-C', str(source), 'remote', 'add', 'origin',
                    'https://github.com/CinterForge/CinterForgeCode.git'], check=True)
    local = source / 'local-edit.ts'
    local.write_text('keep this')
    with pytest.raises(RuntimeError, match='different owner'):
        code._sync_checkout(source, refresh=True, ref=code.CODEOSS_REF)
    assert local.read_text() == 'keep this'
    assert subprocess.check_output([git, '-C', str(source), 'remote', 'get-url', 'origin'], text=True).strip().endswith('/CinterForgeCode.git')


def test_native_if_tools_restage_keeps_verified_target_on_cleanup_failure(tmp_path, monkeypatch):
    import errno
    import json
    import shutil
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as tools

    root = tmp_path / 'Builds/InteractiveFiction'
    canonical = root / 'Tools'
    home = canonical / 'Inform7/Contents'
    (home / 'Resources/Internal').mkdir(parents=True)
    (home / 'Resources/Internal/Standard Rules.i7x').write_text('fixture')
    for name in ('bin/dot', 'Inform7/Contents/MacOS/ni', 'Inform7/Contents/MacOS/inform6',
                 'Inform7/Contents/MacOS/inblorb'):
        p = canonical / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(name)
        p.chmod(0o555)
    (canonical / 'manifest.json').write_text(json.dumps({
        'schema': 'cinterforge.if.runtime-tools.v1', 'platform': 'macos-arm64',
        'tools': {'dot': 'bin/dot'},
    }))
    monkeypatch.setattr(i, 'root', lambda: root)
    monkeypatch.setattr(i, 'native_target', lambda: ('mac', 'arm64'))
    monkeypatch.setattr(tools, 'build', lambda *a, **k: None)
    report = []
    i._native_tools(tmp_path, report.append)
    target = i.tools_target('mac', 'arm64')
    assert i._inventory(target) == i._inventory(canonical)
    previous = target.with_name('Tools.previous')
    previous.mkdir()
    (previous / 'keep').write_text('prior failed cleanup')
    # Reproduce the reported macOS ENOTEMPTY while deleting a retired tree.
    rmtree = shutil.rmtree
    def failing_cleanup(path, *args, **kwargs):
        if Path(path).name.startswith('Tools.previous-'):
            raise OSError(errno.ENOTEMPTY, 'Directory not empty', 'Contents')
        return rmtree(path, *args, **kwargs)
    monkeypatch.setattr(shutil, 'rmtree', failing_cleanup)
    rules = home / 'Resources/Internal/Standard Rules.i7x'
    rules.write_text('updated fixture')
    i._native_tools(tmp_path, report.append)
    assert i._inventory(target) == i._inventory(canonical)
    assert (previous / 'keep').read_text() == 'prior failed cleanup'
    backups = list(target.parent.glob('Tools.previous-*'))
    assert len(backups) == 1
    assert (backups[0] / 'Tools/Inform7/Contents/Resources/Internal/Standard Rules.i7x').read_text() == 'fixture'
    assert any('Retained previous IF tool backup' in message for message in report)
    # Identical native Setup must not recopy, rename, or remove any tool tree.
    with monkeypatch.context() as m:
        m.setattr(i, '_copy', lambda *a, **k: pytest.fail('unexpected identical tool copy'))
        i._native_tools(tmp_path, report.append)
    # A failed promotion must restore the previous verified target, and fail Setup.
    before = i._inventory(target)
    rules.write_text('third fixture')
    replace = Path.replace
    def fail_promotion(self, destination):
        if self.parent.name.startswith('if-target-') and Path(destination) == target:
            raise OSError(errno.EIO, 'fixture promotion failure')
        return replace(self, destination)
    monkeypatch.setattr(Path, 'replace', fail_promotion)
    with pytest.raises(OSError, match='fixture promotion failure'):
        i._native_tools(tmp_path, report.append)
    assert i._inventory(target) == before
    assert (previous / 'keep').is_file()
    assert list(target.parent.glob('Tools.previous-*')) == backups


@pytest.mark.parametrize('suffix,release,expected_release,package', [
    ('.z8', True, True, False), ('.z8', False, False, False),
    ('.zblorb', False, True, True),
])
def test_official_inform_compiler_release_mode_and_packaging(tmp_path, monkeypatch, suffix, release, expected_release, package):
    from cf.ifserver.maintenance import update_data as u
    app = tmp_path / 'Inform7'
    macos = app / 'Contents/MacOS'
    macos.mkdir(parents=True)
    internal = app / 'Contents/Resources/Internal'
    internal.mkdir(parents=True)
    library = app / 'Contents/Resources/Library/6.11'
    library.mkdir(parents=True)
    install = {'root': app, 'internal': internal}
    for name in ('ni', 'inform6', 'inblorb'):
        install[name] = macos / name
        install[name].write_text('fixture')
    source_root = tmp_path / 'Source'
    project = source_root / 'Story.inform'
    story = project / 'Source/story.ni'
    story.parent.mkdir(parents=True)
    story.write_text('"Story" by Tester\nThe Lab is a room.\n')
    output = tmp_path / 'Compiled' / ('Story' + suffix)
    commands = []
    validated = []
    monkeypatch.delenv('CINTERFORGE_INFORM7_COMPILE', raising=False)
    monkeypatch.setattr(u, '_find_executable', lambda *a: 'inf7' if expected_release else None)
    monkeypatch.setattr(u, '_official_inform_installation', lambda: install)
    monkeypatch.setattr(u, '_install_inform7_dependencies', lambda *a: None)
    monkeypatch.setattr(u, 'validate_zmachine', lambda p: validated.append(p))
    def run(command, *, cwd, check):
        assert check is True
        commands.append((command, cwd))
        if command[0] == str(install['ni']):
            (project / 'Build/auto.inf').write_text('fixture')
            if expected_release:
                (project / 'Release.blurb').write_text('fixture')
        else:
            Path(command[-1]).write_bytes(b'fixture output')
    monkeypatch.setattr(u, 'run_process', run)
    assert u.compile_inform7(source_root, story, output, release=release) == output
    ni, cwd = commands[0]
    assert ni == [str(install['ni']), '-internal', str(internal), '-project', str(project), '-format=Inform6/16'] + (['-release'] if expected_release else [])
    assert cwd == str(project if expected_release else source_root)
    flags = ['-v8', '-wE2~S~D', '-z', '-s'] if expected_release else ['-v8', '-wE2SD']
    intermediate = project / 'Build/output.z8' if package else output
    assert commands[1] == ([str(install['inform6']), *flags, f'+include_path={library},.,../Source', str(project / 'Build/auto.inf'), str(intermediate)], str(project))
    if package:
        assert commands[2] == ([str(install['inblorb']), str(project / 'Release.blurb'), str(output)], str(project))
    assert len(commands) == (3 if package else 2)
    assert intermediate in validated and output in validated


def test_source_only_inform_project_requests_release_seed(tmp_path, monkeypatch):
    from cf.ifserver.maintenance import update_data as u
    builds = tmp_path / 'Builds'
    projects = builds / 'InteractiveFiction/Projects'
    story_id = 'STORY-CraftMaster-University'
    source_root = projects / story_id / 'Source'
    source = source_root / 'CraftMaster University.inform/Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('"CraftMaster University" by Tester\nThe Lab is a room.\n')
    monkeypatch.setattr(u, '_installed_agatha_projects_root', lambda: projects)
    monkeypatch.setattr(u, 'builds_root', lambda _: builds)
    monkeypatch.setattr(u, 'validate_zmachine', lambda p: None)
    calls = []
    def compile_seed(root, hint, output, *, release=False):
        calls.append((root, hint, release))
        output.write_bytes(b'release fixture')
        return output
    monkeypatch.setattr(u, 'compile_inform7', compile_seed)
    rows = u._select_assistant_story_rows(tmp_path, [])
    seed = builds / 'InteractiveFiction/Compiled' / story_id / 'initial.z8'
    assert calls == [(source_root, source, True)]
    assert seed.read_bytes() == b'release fixture'
    assert rows[0]['playback_or_download_url'] == seed.as_uri()
    assert rows[0]['_catalog_source'] == 'agatha_local_project'
    # A failed recompilation must not clobber an already accepted seed.
    def fail_seed(root, hint, output, *, release=False):
        assert release
        output.write_bytes(b'incomplete fixture')
        raise RuntimeError('fixture compile failure')
    monkeypatch.setattr(u, 'compile_inform7', fail_seed)
    with pytest.raises(RuntimeError, match='fixture compile failure'):
        u._select_assistant_story_rows(tmp_path, [])
    assert seed.read_bytes() == b'release fixture'


@pytest.mark.parametrize('system,arch,key', [('linux','x64','linux-x86_64'), ('win','x64','windows-x86_64')])
def test_foreign_if_setup_restores_target_bundle_without_mutating_host(tmp_path, monkeypatch, system, arch, key):
    import json
    import subprocess
    import sys
    import tarfile
    from contextlib import contextmanager
    from cf.build_cinterforge.runtime import developer_runtime_bundle as d
    import cf.io.CinterIO as cio

    root = tmp_path/'Builds/InteractiveFiction'
    host = root/'Tools'; host.mkdir(parents=True)
    (host/'keep').write_text('macOS authority')
    host_before = i._inventory(host)
    monkeypatch.setattr(i, 'root', lambda: root)
    monkeypatch.setattr(i, 'native_target', lambda: ('mac','arm64'))
    terminal = Path(__file__).resolve().parents[4]/'CinterForgeTerminal'
    monkeypatch.setattr(cio, 'cinterforgeSiblingRepoPath', lambda *a: terminal)
    monkeypatch.syspath_prepend(str(terminal))
    from host.lifecycle import amd64_backend
    from host.windows import windows_environment
    events=[]
    @contextmanager
    def managed(builds, *, setup):
        assert builds == root.parent and setup
        events.append('guest'); yield
    monkeypatch.setattr(amd64_backend, 'managed_amd64_backend', managed)
    class Cross:
        def __init__(self, builds): assert builds == root.parent
        def ensure_portable_image(self): return self
        def prepare_wine_runtime(self): events.append('wine')
        def path(self, path): return str(path)
        def execute(self, command, **kwargs):
            events.append(command)
            assert ('wine' in command) == (system == 'win')
            return subprocess.CompletedProcess(command, 0, 'fixture compiler version')
    monkeypatch.setattr(windows_environment, 'WindowsCrossEnvironment', Cross)
    source = tmp_path/'fixture/Tools'
    (source/'Inform7/Internal').mkdir(parents=True)
    (source/'Inform7/Internal/Standard Rules.i7x').write_text('fixture')
    suffix = '.exe' if system == 'win' else ''
    for name in ('bin/dot','Inform7/inform7','Inform7/inform6','Inform7/inblorb'):
        p=source/(name+suffix); p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(key+name); p.chmod(0o755)
    (source/'manifest.json').write_text(json.dumps({'schema':'cinterforge.if.runtime-tools.v1','platform':key,'tools':{'dot':'bin/dot'+suffix}}))
    cache=root/'ToolBundles'; cache.mkdir()
    archive=cache/f'CinterForge-InteractiveFictionRuntime-v2-{key}.tar.gz'
    with tarfile.open(archive,'w:gz') as tar: tar.add(source,arcname='Tools')
    monkeypatch.setattr(d, '_download', lambda *a: pytest.fail('unexpected network acquisition'))
    target=i.tools_target(system,arch)
    assert not target.exists()
    i._acquire_foreign_tools(tmp_path,system,arch,lambda _:None)
    assert i._inventory(host)==host_before
    assert i._validate_tools(target,system,arch)['inform7'].read_text()==key+'Inform7/inform7'
    receipt=json.loads((target/'Inform/inform.json').read_text())
    assert receipt['platform']==('windows-x64' if system=='win' else 'linux-x64')
    assert len(receipt['tools'])==2
    assert events.count('guest')==1 and events.count('wine')==(system=='win')
    # Exact acquired target is reused without a second guest or network request.
    before=list(events)
    i._acquire_foreign_tools(tmp_path,system,arch,lambda _:None)
    assert events==before
    # Corrupt a receipted member; restore exact bytes from the retained archive.
    tool=target/'Inform7'/('inform7'+suffix)
    tool.write_text('corrupt')
    i._acquire_foreign_tools(tmp_path,system,arch,lambda _:None)
    assert tool.read_text()==key+'Inform7/inform7'
    assert events.count('guest')==2
    assert i._inventory(host)==host_before


def test_setup_acquires_missing_foreign_tools_before_running_producers(tmp_path, monkeypatch):
    monkeypatch.setattr(i,'root',lambda:tmp_path)
    monkeypatch.setattr(i,'native_target',lambda:('mac','arm64'))
    events=[]
    monkeypatch.setattr(i,'_ensure_projects',lambda report:None)
    monkeypatch.setattr(i,'_native_tools',lambda *args:events.append('native') or {})
    monkeypatch.setattr(i,'_acquire_foreign_tools',lambda repo,system,arch,report:events.append((system,arch)))
    monkeypatch.setattr(i,'_copy',lambda *args:None)
    monkeypatch.setattr(i,'_run',lambda python,module,*args:events.append(module))
    i.setup('python',lambda _:None,target=('linux','x64'))
    assert events[:2]==['native',('linux','x64')]
    assert 'cf.ifserver.maintenance.update_data' in events[2:]
    events.clear()
    i.setup('python',lambda _:None,target=('mac','arm64'))
    assert events[0]=='native' and ('linux','x64') not in events


@pytest.mark.parametrize("corrupt", [False, True])
def test_linux_upstream_package_layout_and_cross_package_graphviz_alias(tmp_path, monkeypatch, corrupt):
    """Package-manager fixtures; verify the actual staging path/alias logic."""
    import json, hashlib
    import subprocess
    import shutil
    import tempfile
    native=tmp_path/'guest-native'; native.mkdir()
    original_tmp=tempfile.TemporaryDirectory
    created=[]
    def native_temp(*args, **kwargs):
        assert kwargs['dir']=='/tmp'
        kwargs['dir']=native
        result=original_tmp(*args, **kwargs)
        created.append(Path(result.name))
        return result
    monkeypatch.setattr(tempfile, 'TemporaryDirectory', native_temp)
    monkeypatch.setenv('TMPDIR', str(tmp_path/'shared'))
    cache=tmp_path/'apt'; archives=cache/'archives'; archives.mkdir(parents=True)
    packages={'graphviz':'1','libgvc6':'1','libc6':'1'}
    for name in packages: (archives/(name+'.deb')).write_text('untrusted shared '+name)
    inform=tmp_path/'inform.deb'; inform.write_text('official fixture')
    def write(root, relative, value):
        p=root/relative; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(value); p.chmod(0o755); return p
    commands=[]
    def check_output(command, **kwargs):
        if command[0]=='apt-get': return '\n'.join('Inst '+name+' ('+version+' Debian)' for name,version in packages.items())
        if command[0]=='apt-cache':
            return '\n\n'.join('Package: '+name+'\nVersion: '+version+'\nArchitecture: amd64\nSHA256: '+hashlib.sha256(name.encode()).hexdigest() for name,version in packages.items())
        assert command[:2]==['dpkg-deb','-f']
        assert Path(command[2]).is_relative_to(created[0])
        return Path(command[2]).stem if command[-1]=='Package' else '1'
    def run(command, **kwargs):
        commands.append(command)
        if command[0]=='apt-get':
            path=Path(next(arg.split('=',1)[1] for arg in command if arg.startswith('Dir::Cache::archives=')))
            assert path.is_relative_to(created[0])
            assert not path.is_relative_to(cache)
            if '--download-only' in command:
                for name in packages:
                    (path/(name+'.deb')).write_text('damaged' if corrupt and name=='graphviz' else name)
        if command[:2]==['dpkg-deb','-x']:
            name=Path(command[2]).stem; out=Path(command[3])
            assert Path(command[2]).is_relative_to(created[0])
            assert out.is_relative_to(created[0])
            assert not out.is_relative_to(dest.parent)
            if name=='graphviz':
                (out/'usr/bin').mkdir(parents=True)
                (out/'usr/bin/dot').symlink_to('../sbin/libgvc6-config-update')
                (out/'usr/bin/neato').symlink_to('dot')
            elif name=='libgvc6':
                write(out,'usr/sbin/libgvc6-config-update','graphviz fixture')
                write(out,'usr/lib/x86_64-linux-gnu/graphviz/libgvplugin_core.so.6','plugin fixture')
            elif name=='inform':
                for exe in ('inform7','inform6','inblorb'): write(out,'usr/lib/x86_64-linux-gnu/inform7-ide/'+exe,exe)
                write(out,'usr/share/inform7-ide/Languages/English/English Language.i7x','resource fixture')
            else: pytest.fail('glibc must not be extracted into runtime')
        return subprocess.CompletedProcess(command,0,'<svg/>' if '-Tsvg' in command else '')
    monkeypatch.setattr(subprocess,'check_output',check_output)
    monkeypatch.setattr(subprocess,'run',run)
    dest=tmp_path/'candidate/Tools'
    dest.parent.mkdir()
    if corrupt:
        with pytest.raises(RuntimeError,match='Native Debian archive SHA256 mismatch'):
            i._linux_if_packages(dest,inform,cache)
        assert not dest.exists()
        assert all((archives/(name+'.deb')).read_text()=='untrusted shared '+name for name in packages)
        return
    i._linux_if_packages(dest,inform,cache)
    assert (dest/'bin/dot').read_text() == (dest/'bin/neato').read_text() == 'graphviz fixture'
    assert not (dest/'bin/dot').is_symlink()
    assert (dest/'Inform7/Internal/Languages/English/English Language.i7x').is_file()
    assert (dest/'Inform7/Compilers/inform6').is_file()
    assert set(json.loads((dest/'licenses/debian-packages.json').read_text())) == set(packages)
    assert any('--download-only' in cmd for cmd in commands)
    assert len(created)==1 and not created[0].exists()
    assert all((archives/(name+'.deb')).read_text()=='untrusted shared '+name for name in packages)


@pytest.mark.parametrize('platform,executable,flags,append', [
    ('linux', 'inform7', ['-release'], True),
    ('linux', 'inform7', [], True),
    ('linux', 'inform7', ['-no-census-update'], False),
    ('darwin', 'inform7', ['-release'], False),
    ('win32', 'inform7.exe', ['-release'], False),
    ('linux', 'inform6', ['-release'], False),
])
def test_headless_inform_linux_census_launch_contract(tmp_path, monkeypatch, platform, executable, flags, append):
    from cf.ifserver.engine import process_launch as launch
    command = [tmp_path / executable, '-internal', str(tmp_path / 'Internal'),
               '-project', str(tmp_path / 'Story.inform'), '-format=Inform6/16', *flags]
    original = list(command)
    calls = []
    result = object()
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return result
    monkeypatch.setattr(launch.sys, 'platform', platform)
    monkeypatch.setattr(launch, 'platform_process_kwargs', lambda **kw: {})
    monkeypatch.setattr(launch.subprocess, 'run', run)
    assert launch.run_process(command, cwd=tmp_path, check=True) is result
    assert calls == [([str(value) for value in original] + (['-no-census-update'] if append else []),
                      {'cwd': tmp_path, 'check': True})]
    assert command == original
    calls.clear()
    launch.run_process([tmp_path / executable, '-v'], check=False)
    assert calls == [([str(tmp_path / executable), '-v'], {'check': False})]


def test_mac_runtimeenv_reseal_excludes_gui_and_keeps_compiler_resources(tmp_path, monkeypatch):
    """Use the real payload collector and ZIP verifier on the reported app layout."""
    import json
    source = tmp_path / 'Server'
    ifroot = tmp_path / 'InteractiveFiction'
    monkeypatch.setattr(i, 'SERVER', source)
    monkeypatch.setattr(i, 'root', lambda: ifroot)

    def put(path, value='fixture', executable=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
        if executable:
            path.chmod(0o755)
        return path

    for sub in ('cf/ifserver', 'cf/io', 'cf/imaging', 'cf/build_cinterforge/interactiveFiction',
                'cf/build_cinterforge/runtime', 'cf/build_cinterforge/common',
                'cf/build_cinterforge/input', 'cf/build_cinterforge/publishing'):
        put(source / sub / '__init__.py')
    put(source / 'cf/__init__.py')
    for name in ('update_data.py', 'solution_validation.py', 'story_build.py'):
        put(source / 'cf/ifserver/maintenance' / name)
    put(i.browser_root() / 'IFPlayer/Runtime/Libs/ZMachine/dist/index.js')
    put(ifroot / 'Intermediates/Publish/ThirdPartyWebTools/browser.zip')
    native = i.tools_target('mac', 'arm64')
    put(native / 'manifest.json', json.dumps({'schema': 'cinterforge.if.runtime-tools.v1',
        'platform': 'macos-arm64', 'tools': {'dot': 'bin/dot'}}))
    put(native / 'bin/dot', executable=True)
    put(native / 'Inform/inform.json')
    app = native / 'Inform7/Contents'
    keep = [put(app / 'MacOS' / name, executable=True) for name in ('inform7', 'inform6', 'inblorb')]
    keep += [put(app / 'MacOS/libcompiler.dylib'), put(app / 'Resources/Internal/Extensions/fixture.i7x'),
             put(app / 'Resources/Library/6.11/Parser.h'), put(native / 'lib/libgvc.dylib')]
    gui = [put(app / 'MacOS' / name, executable=True) for name in ('Inform', 'glulxe-client', 'zmachine-client')]
    original_native = i._inventory(native)
    env = tmp_path / 'env'
    python = put(env / 'python/bin/python', executable=True)
    data = {'inputs': {'platform': 'mac', 'arch': 'arm64'}, 'wheels': {'RuntimeEnv': []}}
    archive = tmp_path / 'RuntimeEnv.zip'
    verify = lambda p: d._verify_environment_archive(p, data, 'RuntimeEnv')
    d._seal_environment_archive(env, archive, d._environment_candidate_manifest(data, 'RuntimeEnv'))

    # Reproduce the previously sealed full app, then use the actual new collector.
    with monkeypatch.context() as old:
        old.setattr(i, '_headless_native_member', lambda relative, system: True)
        i.seal(archive, 'mac', 'arm64', verify, lambda _: None)
    name = lambda p: i.IF_PREFIX + 'Tools/' + p.relative_to(native).as_posix()
    stale = verify(archive)
    assert all(name(p) in stale['files'] for p in gui)
    with pytest.raises(RuntimeError, match='non-headless macOS Inform'):
        i.validate_environment(stale, 'mac', 'arm64')
    i.seal(archive, 'mac', 'arm64', verify, lambda _: None)
    manifest = verify(archive)
    i.validate_environment(manifest, 'mac', 'arm64')
    with zipfile.ZipFile(archive) as z:
        assert z.read('python/bin/python') == python.read_bytes()
        assert all(z.read(name(p)) == p.read_bytes() for p in keep)
        assert all(name(p) not in z.namelist() for p in gui)
        assert all((z.getinfo(name(p)).external_attr >> 16) & 0o111 for p in keep[:3])
    assert i._inventory(native) == original_native
    assert all(i._headless_native_member(p.relative_to(native).as_posix(), system)
               for system in ('linux', 'win') for p in gui)
    old = i.digest(archive)
    i.seal(archive, 'mac', 'arm64', verify, lambda _: None)
    assert i.digest(archive) == old


@pytest.mark.parametrize('channel', ['internal', 'beta', 'release', 'dryrun'])
def test_shared_if_publisher_preserves_requested_channel(tmp_path, monkeypatch, channel):
    calls = []
    config = tmp_path / 'config.json'
    monkeypatch.setenv('CINTERFORGE_CLOUDFLARE_CONFIG', str(config))
    monkeypatch.setattr(i.build_if_story_pack_bundle, 'validate_bundle', lambda *args: None)
    monkeypatch.setattr(i, 'project_bundle', lambda: tmp_path)
    monkeypatch.setattr(i, '_environment', lambda: {})
    monkeypatch.setattr(i, '_run', lambda *args, **kwargs: calls.append((args, kwargs)))
    i.publish('python', channel, lambda _: None)
    if channel == 'dryrun':
        assert calls == []
    else:
        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args[1] == 'cf.build_cinterforge.interactiveFiction.publish_interactive_fiction'
        assert args[4:] == ('--repo-root', i.WORKSPACE, '--config', config, '--channel', channel)
        bucket = 'cdn-assets-dev' if channel == 'internal' else 'cinterforge'
        prefix = 'CinterForgeServer/Distribution' + ('/beta' if channel == 'beta' else '') + '/InteractiveFiction'
        assert kwargs == {'expected_publish_route': f'[if-publish] Channel {channel}: {bucket}/{prefix}'}


def _publisher_fixture(tmp_path, monkeypatch, *, wrong_route=False):
    """Real subprocess boundary, no network or production publisher mutation."""
    import os
    server = tmp_path / 'CinterForgeServer'
    script = server / 'cf/build_cinterforge/interactiveFiction/publish_interactive_fiction.py'
    script.parent.mkdir(parents=True)
    config = tmp_path / 'config.json'
    config.write_text('{}')
    script.write_text('''import argparse, json, os, time
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--repo-root', required=True)
p.add_argument('--config', required=True)
p.add_argument('--channel', required=True, choices=('internal','beta','release'))
a=p.parse_args()
route = 'internal' if ''' + repr(wrong_route) + ''' else a.channel
bucket='cdn-assets-dev' if route=='internal' else 'cinterforge'
prefix='CinterForgeServer/Distribution'+('/beta' if route=='beta' else '')+'/InteractiveFiction'
print(f'[if-publish] Channel {route}: {bucket}/{prefix}', flush=True)
if route != a.channel:
    time.sleep(30)
Path(a.config).with_name('observed.json').write_text(json.dumps(dict(vars(a), cwd=str(Path.cwd()), pythonpath=os.environ.get('PYTHONPATH'), script=__file__)))
''')
    monkeypatch.setattr(i, 'SERVER', server)
    monkeypatch.setattr(i, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(i, 'project_bundle', lambda: tmp_path)
    monkeypatch.setattr(i.build_if_story_pack_bundle, 'validate_bundle', lambda *args: None)
    monkeypatch.setattr(i, '_environment', lambda: dict(os.environ, PYTHONPATH='/wrong/installed/source'))
    monkeypatch.setenv('CINTERFORGE_CLOUDFLARE_CONFIG', str(config))
    return server, script, config


@pytest.mark.parametrize('channel', ['internal', 'beta', 'release'])
def test_publish_real_subprocess_pins_checkout_and_channel(tmp_path, monkeypatch, channel):
    import json, sys
    server, script, config = _publisher_fixture(tmp_path, monkeypatch)
    i.publish(sys.executable, channel, lambda _: None)
    result = json.loads(config.with_name('observed.json').read_text())
    assert result == {'repo_root': str(tmp_path), 'config': str(config), 'channel': channel,
                      'cwd': str(server), 'pythonpath': str(server), 'script': str(script)}


def test_publish_rejects_default_internal_before_continuing(tmp_path, monkeypatch):
    import sys
    _, _, config = _publisher_fixture(tmp_path, monkeypatch, wrong_route=True)
    with pytest.raises(RuntimeError, match='IF publish destination not confirmed'):
        i.publish(sys.executable, 'beta', lambda _: None)
    assert not config.with_name('observed.json').exists()


@pytest.mark.parametrize('command', [['publish', 'mac', 'beta'], ['all', 'all', 'publish', 'beta']])
def test_actual_server_dispatch_through_if_producer_to_publisher(tmp_path, monkeypatch, command):
    import json, sys
    _, _, config = _publisher_fixture(tmp_path, monkeypatch)
    work = tmp_path / 'producer-work'; work.mkdir()
    # Keep real server_lifecycle, _run_if_producer, publish and subprocess _run.
    # Stub only expensive acquisition, runtime assembly and R2 operations.
    monkeypatch.setattr(i, 'native_target', lambda: ('mac', 'arm64'))
    monkeypatch.setattr(i, 'setup', lambda *a, **kw: None)
    monkeypatch.setattr(i, 'build', lambda *a: None)
    monkeypatch.setattr(i, 'stage', lambda *a: None)
    monkeypatch.setattr(i, 'seal', lambda *a: None)
    monkeypatch.setattr(i, 'setup_target_tools', lambda *a: None)
    monkeypatch.setattr(i, 'validate_environment', lambda *a: None)
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path / 'server-builds')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *a, **kw: ({'_binary': lambda *a: Path(sys.executable)}, {}, work, {'inputs': {}, 'wheels': {'RuntimeEnv': []}}))
    monkeypatch.setattr(d, '_retained_tree', lambda *a, **kw: True)
    monkeypatch.setattr(d, '_environment_native_work', lambda *a: work)
    monkeypatch.setattr(d, '_profile_inputs', lambda *a: (None, None, None, {}))
    monkeypatch.setattr(d, '_verify_environment_archive', lambda *a: {})
    monkeypatch.setattr(d, '_environment_bases', lambda *a: {})
    monkeypatch.setattr(d, '_provision_python_wheels', lambda *a, **kw: [])
    for name in ('_build_environments', '_stage_environments', '_test_environments', '_build_runtime_candidate', '_publish_hosting_candidates'):
        monkeypatch.setattr(d, name, lambda *a, **kw: None)
    def absent(*a):
        raise RuntimeError('independent Endstone candidate absent')
    monkeypatch.setattr(d, '_verify_runtime_candidate', absent)
    published = []
    monkeypatch.setattr(d, '_publish_environments', lambda root, target, channel, report, **kw: published.append((target, channel)))
    assert d.server_lifecycle(command) == 0
    assert json.loads(config.with_name('observed.json').read_text())['channel'] == 'beta'
    assert published == ([('mac', 'beta')] if command[0]=='publish' else [('mac','beta'),('linux','beta'),('win','beta')])
