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
