"""Exercise the original archive verifier, with a small controlled IF closure."""
import zipfile
from pathlib import Path
import pytest
from cf.build_cinterforge.interactiveFiction import lifecycle as i
from cf.build_cinterforge.runtime import developer_runtime_bundle as d


@pytest.mark.parametrize("source_present", [True, False])
def test_agatha_thumbnail_discovery_is_bounded(tmp_path, monkeypatch, source_present, capsys):
    import os
    from cf.ifserver.data import project_catalog

    workspace = tmp_path / "Source"
    server = workspace / "CinterForgeServer"
    (server / "cf/io").mkdir(parents=True)
    (server / "cf/io/CinterIO.py").touch()
    (server / "CinterCore.py").touch()
    monkeypatch.delenv("CINTERFORGE_IF_TOOLCHAIN_ROOT", raising=False)
    monkeypatch.setenv("CINTER_REPO_ROOT", str(server))
    story_id = "STORY-Example"
    project = tmp_path / "IFPlayer" / "Story" / story_id
    project.mkdir(parents=True)
    thumbnail = project / "thumbnail.png"
    thumbnail.write_bytes(b"existing artwork")
    os.utime(thumbnail, ns=(1_000_000_000, 1_000_000_000))

    # Neither generated Builds nor an unrelated checkout in the home directory
    # is an authored thumbnail authority, even if the suffix matches exactly.
    for parent in (workspace / "Builds", tmp_path / "Unrelated"):
        unrelated = parent / "nested/Agatha Assistant/Packs" / story_id
        unrelated.mkdir(parents=True)
        (unrelated / "thumbnail.jpg").write_bytes(b"wrong artwork")
    packs = workspace / "CinterForgePlugins/Assistants/Agatha Assistant/Packs"
    if source_present:
        authored = packs / story_id / "thumbnail.png"
        authored.parent.mkdir(parents=True)
        authored.write_bytes(b"new authored artwork")

    original_glob = Path.glob

    def bounded_glob(path, pattern, *args, **kwargs):
        assert "**" not in pattern, f"recursive discovery: {path}/{pattern}"
        return original_glob(path, pattern, *args, **kwargs)

    def reject_rglob(*args, **kwargs):
        pytest.fail("recursive thumbnail discovery")

    monkeypatch.setattr(Path, "glob", bounded_glob)
    monkeypatch.setattr(Path, "rglob", reject_rglob)
    expected = [packs] if source_present else []
    assert project_catalog._agatha_pack_roots(workspace) == expected
    assert project_catalog._agatha_pack_roots(server) == expected
    written = project_catalog.sync_authored_thumbnails(ifplayer_root=project.parent.parent)
    assert written == ([thumbnail] if source_present else [])
    assert thumbnail.read_bytes() == (b"new authored artwork" if source_present else b"existing artwork")
    assert not (project / "thumbnail.jpg").exists()
    if not source_present:
        assert "preserving Project thumbnails" in capsys.readouterr().out
    # Unchanged artwork is not copied again.
    assert project_catalog.sync_authored_thumbnails(ifplayer_root=project.parent.parent) == []


@pytest.fixture
def inform6_library_archive(tmp_path, monkeypatch):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    import urllib.request
    from cf.ifserver.maintenance import update_data as u

    archive = tmp_path / 'upstream-inform_library611.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for name in inform.INFORM6_LIBRARY_FILES:
            z.writestr(name, 'fixture ' + name)
    monkeypatch.setattr(inform, 'INFORM6_LIBRARY_SHA256', inform.sha(archive))
    downloads = []
    def open_archive(request, *, timeout):
        assert request.full_url == (
            "https://mirrors.ibiblio.org/pub/mirrors/interactive-fiction/"
            "programming/inform6/library/old/inform_library611.zip"
        )
        assert request.get_header("User-agent") == u.USER_AGENT
        assert timeout == 120
        downloads.append(request.full_url)
        return archive.open("rb")
    monkeypatch.setattr(urllib.request, "urlopen", open_archive)
    return archive, downloads


def test_inform6_library_setup_and_standalone_compile(tmp_path, monkeypatch, inform6_library_archive):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    from cf.ifserver.maintenance import update_data as u
    import subprocess

    archive, downloads = inform6_library_archive
    tools = tmp_path / 'Application Support' / 'Tools'
    compiler = tools / 'Inform7/Compilers/inform6'
    compiler.parent.mkdir(parents=True)
    compiler.write_bytes(b'original compiler')
    before = (compiler.stat().st_ino, inform.sha(compiler))
    cache = tmp_path / 'cache'
    library = inform.ensure_inform6_library(tools, cache, lambda _: None)
    assert library == tools / inform.INFORM6_LIBRARY_PATH
    assert (library / 'Parser.h').read_text() == 'fixture Parser.h'
    assert len(downloads) == 1
    assert inform.ensure_inform6_library(tools, cache, lambda _: None) == library
    assert len(downloads) == 1
    assert (compiler.stat().st_ino, inform.sha(compiler)) == before
    monkeypatch.setenv('CINTERFORGE_IF_RUNTIME_ROOT', str(tools))
    monkeypatch.delenv('CINTERFORGE_IF_TOOLCHAIN_ROOT', raising=False)
    monkeypatch.setattr(u, '_find_executable', lambda *a: str(compiler))
    source = tmp_path / 'Project with spaces' / 'devours.inf'
    source.parent.mkdir()
    source.write_text('Include "Parser"; Include "VerbLib"; Include "Grammar";')
    output = tmp_path / 'Compiled' / 'devours.z8'
    calls = []
    def compile_fixture(command, **kwargs):
        calls.append(command)
        assert kwargs == {'cwd': str(source.parent), 'check': True}
        assert command[:2] == [str(compiler), '-v8']
        assert command[-2:] == [str(source), str(output)]
        output.write_bytes(b'compiled fixture')
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(u, 'run_process', compile_fixture)
    monkeypatch.setattr(u, 'validate_zmachine', lambda path: None)
    u.compile_inform6(source, output)
    assert calls[-1][2] == f'+include_path=.,{library}'
    # Installed consumers must use their own library even when a developer
    # runtime root also exists in the launching environment.
    installed = tmp_path / 'Installed RuntimeEnv' / 'iftoolchain'
    installed_library = inform.ensure_inform6_library(installed / 'Tools', cache, lambda _: None)
    assert len(downloads) == 1
    monkeypatch.setenv('CINTERFORGE_IF_TOOLCHAIN_ROOT', str(installed))
    u.compile_inform6(source, output)
    assert calls[-1][2] == f'+include_path=.,{installed_library}'
    (installed_library / 'Parser.h').write_text('damaged')
    with pytest.raises(RuntimeError, match='library receipt mismatch'):
        u.compile_inform6(source, output)
    assert len(calls) == 2
    # A project-owned PunyInform library remains authoritative.
    puny = source.parent / 'lib'
    puny.mkdir()
    (puny / 'puny.h').write_text('fixture')
    u.compile_inform6(source, output)
    assert calls[-1][2] == f'+include_path={puny}'


def test_inform6_library_rejects_corrupt_acquisition(tmp_path, monkeypatch, inform6_library_archive):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    archive, downloads = inform6_library_archive
    archive.write_bytes(b'wrong upstream bytes')
    cache = tmp_path / 'cache'
    tools = tmp_path / 'Tools'
    with pytest.raises(RuntimeError, match='archive SHA-256 mismatch'):
        inform.ensure_inform6_library(tools, cache, lambda _: None)
    assert not (tools / inform.INFORM6_LIBRARY_PATH).exists()
    assert not (cache / 'inform_library611.zip').exists()
    assert not list(cache.glob('inform6-library-*'))
    assert len(downloads) == 1


def test_inform6_library_http_failure_is_fatal_without_fallback(
        tmp_path, monkeypatch, inform6_library_archive):
    import urllib.request
    from urllib.error import HTTPError
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform

    archive, _ = inform6_library_archive
    tools = tmp_path / 'Tools'
    cache = tmp_path / 'cache'
    requests = []

    def forbidden(request, *, timeout):
        requests.append(request.full_url)
        raise HTTPError(request.full_url, 403, 'Forbidden', None, None)

    monkeypatch.setattr(urllib.request, 'urlopen', forbidden)
    with pytest.raises(HTTPError, match='403'):
        inform.ensure_inform6_library(tools, cache, lambda _: None)
    assert requests == [inform.INFORM6_LIBRARY_URL]
    assert not list(cache.iterdir())
    assert not (tools / inform.INFORM6_LIBRARY_PATH).exists()



def test_if_runtimeenv_seal_reuse_and_reject_incomplete(tmp_path, monkeypatch):
    data = {'inputs': {'platform':'mac','arch':'arm64'}, 'wheels': {'RuntimeEnv': []}}
    base = tmp_path/'python/bin/python'; base.parent.mkdir(parents=True); base.write_bytes(b'fixture'); base.chmod(0o755)
    archive = tmp_path/'RuntimeEnv.zip'
    verify = lambda p: d._verify_environment_archive(p,data,'RuntimeEnv')
    d._seal_environment_archive(tmp_path,archive,d._environment_candidate_manifest(data,'RuntimeEnv'))
    with pytest.raises(RuntimeError,match='no verified IF'):
        i.validate_environment(verify(archive),'mac','arm64')
    names = ('CinterForgeServer/cf/ifserver/maintenance/update_data.py','CinterForgeServer/cf/ifserver/maintenance/solution_validation.py','CinterForgeServer/cf/ifserver/maintenance/story_build.py','CinterForgeServer/cf/ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine/dist/index.js','Tools/manifest.json','Tools/Inform/inform.json','Tools/Inform/macos-arm64/inform6','Tools/Inform7/inform7','ThirdPartyWebTools/browser.zip')
    files=[]
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    import hashlib
    names += ('CinterForgeServer/cf/runtime/if_runtime.py','CinterForgeServer/cf/runtime/if_titles.json','CinterForgeServer/ServerSDK/Common/InteractiveFiction/StoryEntities.py','CinterForgeServer/cf/io/CinterMarkdownPDF.py','CinterForgeServer/cf/io/CinterChromium.py') + tuple('Tools/Glulxe/'+name for name in g.RUNTIME_SHA256)
    monkeypatch.setattr(g, 'RUNTIME_SHA256', {name:hashlib.sha256(('Tools/Glulxe/'+name).encode()).hexdigest() for name in g.RUNTIME_SHA256})
    names += ('CinterForgeServer/cf/ifserver/engine/conversation.py', 'CinterForgeServer/cf/ifserver/engine/story_session.py', 'CinterForgeServer/cf/ifserver/resources/Dialogue/smoke.rive', 'Tools/Dialogue/manifest.json', 'Tools/Dialogue/rivescript.min.js', 'Tools/Dialogue/RiveScript-LICENSE', 'Tools/Dialogue/StandardBrain-LICENSE', 'Tools/Dialogue/StandardBrain/begin.rive', 'Tools/Dialogue/StandardBrain/clients.rive', 'Tools/Dialogue/StandardBrain/admin.rive')
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    names += tuple('Tools/' + (inform.INFORM6_LIBRARY_PATH / name).as_posix()
                   for name in (*inform.INFORM6_LIBRARY_FILES, 'library.json'))
    for n in (*names,*i._required_player_files()):
        p=tmp_path/'fixture'/n; p.parent.mkdir(parents=True,exist_ok=True); p.write_text(n); files.append((i.IF_PREFIX+n,p))
    monkeypatch.setattr(i,'_payload',lambda *args: iter(files))
    i.seal(archive,'mac','arm64',verify,lambda _:None)
    i.validate_environment(verify(archive),'mac','arm64')
    # Installed consumers must read the sealed engine, not a second copy in
    # writable CinterForge. Test verified fixture bytes from the actual ZIP.
    storage = tmp_path/'CinterForge'
    bundle = tmp_path/'Installed/RuntimeEnv/python/iftoolchain'
    developer = g.runtime_root(storage)
    assert developer == storage/'InteractiveFiction/Glulxe/Runtime'/g.VERSION
    with monkeypatch.context() as scoped:
        scoped.setenv('CINTERFORGE_IF_TOOLCHAIN_ROOT', str(bundle))
        with zipfile.ZipFile(archive) as z:
            for name in g.RUNTIME_SHA256:
                path = bundle/'Tools/Glulxe'/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(z.read(i.IF_PREFIX+'Tools/Glulxe/'+name))
        assert g.runtime_root(storage) == bundle/'Tools/Glulxe'
        assert set(g.verify_local_runtime(g.runtime_root(storage))) == set(g.RUNTIME_SHA256)
        assert not developer.exists()
        # A valid developer cache must not hide a broken installed engine.
        developer.mkdir(parents=True)
        for name in g.RUNTIME_SHA256:
            (developer/name).write_bytes((bundle/'Tools/Glulxe'/name).read_bytes())
        (bundle/'Tools/Glulxe/glulxe.js').write_bytes(b'corrupt')
        with pytest.raises(RuntimeError, match='Missing or corrupt Glulxe runtime member'):
            g.verify_local_runtime(g.runtime_root(storage))
    assert set(g.verify_local_runtime(g.runtime_root(storage))) == set(g.RUNTIME_SHA256)
    old=i.digest(archive)
    i.seal(archive,'mac','arm64',verify,lambda _:None)
    assert i.digest(archive)==old
    with pytest.raises(RuntimeError,match='no verified IF'):
        i.validate_environment(verify(archive),'win','x64')
    with zipfile.ZipFile(archive,'a') as z:
        z.writestr('python/iftoolchain/unexpected','bad')
    with pytest.raises(RuntimeError,match='inventory mismatch'):
        verify(archive)


def test_browser_build_preflight_before_environment_assembly(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(i, 'root', lambda: tmp_path / 'InteractiveFiction')
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path / 'Server')
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    browser = i.browser_root()
    calls = []
    from cf.build_cinterforge.runtime import server_sdk
    monkeypatch.setattr(server_sdk, 'main', lambda *a, **kw: None)
    monkeypatch.setattr(d, '_build_environments', lambda *a, **kw: calls.append('assemble'))
    monkeypatch.setattr(d, '_profile_inputs', lambda *a: (None, None, None, {}))
    monkeypatch.setattr(i, 'seal', lambda *a: calls.append('seal'))
    command = ['build', 'runtimeenv', 'win']
    assert d.server_lifecycle(command) == 1
    assert f'IF required tree missing: {browser}' in capsys.readouterr().out
    assert calls == []
    browser.mkdir(parents=True)
    assert d.server_lifecycle(command) == 1
    assert 'Incomplete IF browser tree' in capsys.readouterr().out
    assert calls == []
    prefix = 'CinterForgeServer/cf/ifserver/resources/Code/'
    required = [name.removeprefix(prefix) for name in i._required_player_files()
                if name.startswith(prefix)]
    required.append('IFPlayer/Runtime/Libs/ZMachine/dist/index.js')
    for name in required:
        path = browser / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture')
    web = i.root() / 'Intermediates/Publish/ThirdPartyWebTools'
    web.mkdir(parents=True)
    assert d.server_lifecycle(command) == 1
    assert 'Empty IF required tree' in capsys.readouterr().out
    assert calls == []
    (web / 'browser.zip').write_bytes(b'fixture')
    assert d.server_lifecycle(command) == 0
    assert calls == ['assemble', 'seal']


def test_inform_setup_reuses_read_only_compilers_and_replaces_changed(tmp_path, monkeypatch):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as tools
    compiler = tmp_path / 'upstream' / 'inform'
    compiler.parent.mkdir()
    compiler.write_text('#!/bin/sh\necho Inform 6.44\n')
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
    compiler.write_text('#!/bin/sh\n# changed binary fixture, same supported version\necho Inform 6.44\n')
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


@pytest.mark.parametrize("fail", [False, True])
def test_codeoss_deep_mac_build_temp_supports_real_node_ipc(tmp_path, monkeypatch, fail):
    import os
    import shutil
    import socket
    import sys
    from cf.ifserver.maintenance.install import codeoss_install as code

    if not hasattr(socket, "AF_UNIX") or sys.platform == "win32":
        pytest.skip("requires Unix-domain sockets")
    node = shutil.which("node")
    if node is None:
        pytest.skip("requires real Node.js")
    root = tmp_path / "deep developer checkout" / ("a" * 55) / "Builds/Applications/CinterForgeServer/Intermediates/Temp"
    root.mkdir(parents=True)
    original = dict(os.environ, TMPDIR=str(root), TMP=str(root), TEMP=str(root))
    sock = root / "tsx-501/990.pipe"
    sock.parent.mkdir()
    assert len(os.fsencode(sock)) > 104
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        with pytest.raises(OSError):
            listener.bind(str(sock))
    monkeypatch.setattr(code.platform, "system", lambda: "Darwin")
    evidence = tmp_path / "evidence.json"
    script = """
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), net = require('node:net');
const temp = os.tmpdir();
const dir = path.join(temp, 'tsx-501'); fs.mkdirSync(dir);
const pipe = path.join(dir, '990.pipe');
const server = net.createServer();
server.listen(pipe, () => {
  fs.writeFileSync(process.argv[1], JSON.stringify({temp, real: fs.realpathSync(temp), pipe, aliases: [process.env.TMPDIR, process.env.TMP, process.env.TEMP]}));
  server.close(() => { if (process.argv[2] === 'fail') { console.error('intentional failure'); process.exitCode = 1; } });
});
"""
    cmd = [node, '-e', script, str(evidence), 'fail' if fail else 'pass']
    if fail:
        with pytest.raises(RuntimeError, match='intentional failure'):
            code._run_checked(cmd, env=original, timeout=10)
    else:
        code._run_checked(cmd, env=original, timeout=10)
    import json
    result = json.loads(evidence.read_text())
    alias = Path(result['temp'])
    real = Path(result['real'])
    assert len(os.fsencode(result['pipe'])) < 104
    assert result['aliases'] == [str(alias)] * 3
    assert real.parent == root.resolve()
    assert not alias.parent.exists()
    assert not real.exists()
    assert original['TMPDIR'] == str(root)
    assert sorted(p.name for p in root.iterdir()) == ['tsx-501']


def test_codeoss_temp_environment_leaves_short_and_non_mac_paths_unchanged(monkeypatch):
    from cf.ifserver.maintenance.install import codeoss_install as code
    short = {'TMPDIR': '/tmp'}
    long = {'TMPDIR': '/tmp/' + 'x' * 120}
    monkeypatch.setattr(code.platform, 'system', lambda: 'Darwin')
    with code._build_process_environment(short) as child:
        assert child is short
    monkeypatch.setattr(code.platform, 'system', lambda: 'Linux')
    with code._build_process_environment(long) as child:
        assert child is long
    with code._build_process_environment(None) as child:
        assert child is None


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


def test_native_if_tools_restage_keeps_verified_target_on_cleanup_failure(tmp_path, monkeypatch, inform6_library_archive):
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
    monkeypatch.setattr(tools, 'verify_mac_headless', lambda *a: None)
    monkeypatch.setattr(d, '_probe_mac_graphviz', lambda *a: None)
    report = []
    i._native_tools(tmp_path, report.append)
    target = i.tools_target('mac', 'arm64')
    assert i._inventory(target) == i._inventory(canonical)
    previous = target.with_name('Tools.previous')
    previous.mkdir()
    (previous / 'keep').write_text('prior failed cleanup')
    # Reproduce the reported macOS ENOTEMPTY while deleting a retired tree.
    rmtree = shutil.rmtree
    attempts = []
    def failing_cleanup(path, *args, **kwargs):
        if Path(path).name == 'Tools-retired':
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError(errno.ENOTEMPTY, 'Directory not empty', 'Contents')
        return rmtree(path, *args, **kwargs)
    monkeypatch.setattr(shutil, 'rmtree', failing_cleanup)
    rules = home / 'Resources/Internal/Standard Rules.i7x'
    rules.write_text('updated fixture')
    i._native_tools(tmp_path, report.append)
    assert i._inventory(target) == i._inventory(canonical)
    assert (previous / 'keep').read_text() == 'prior failed cleanup'
    backups = list(target.parent.glob('Tools.previous-*'))
    assert not backups
    assert len(attempts) == 2
    assert not list(target.parent.glob('if-target-*'))
    assert not (target.parent / 'Tools-retired').exists()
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
    assert not list(target.parent.glob('if-target-*'))
    assert not (target.parent / 'Tools-retired').exists()


@pytest.mark.parametrize('suffix,release,expected_release,package', [
    ('.z8', True, True, False), ('.z8', False, False, False),
    ('.zblorb', False, True, True),
    ('.ulx', True, True, False), ('.ulx', False, False, False),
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
    monkeypatch.setattr(u, 'validate_glulx', lambda p: validated.append(p))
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
    assert ni == [str(install['ni']), '-internal', str(internal), '-project', str(project), '-format=Inform6/32' if suffix == '.ulx' else '-format=Inform6/16'] + (['-release'] if expected_release else [])
    assert cwd == str(project if expected_release else source_root)
    flags = ['-v8', '-wE2~S~D', '-z', '-s'] if expected_release else ['-v8', '-wE2SD']
    if suffix == '.ulx':
        flags[0] = '-G'
    intermediate = project / 'Build/output.z8' if package else output
    assert commands[1] == ([str(install['inform6']), *flags, f'+include_path={library},.,../Source', str(project / 'Build/auto.inf'), str(intermediate)], str(project))
    if package:
        assert commands[2] == ([str(install['inblorb']), str(project / 'Release.blurb'), str(output)], str(project))
    assert len(commands) == (3 if package else 2)
    assert intermediate in validated and output in validated


def test_legacy_source_only_inform_project_requests_release_seed(tmp_path, monkeypatch):
    from cf.ifserver.maintenance import update_data as u
    builds = tmp_path / 'Builds'
    projects = builds / 'InteractiveFiction/Projects'
    story_id = 'STORY-CraftMaster-University'
    source_root = projects / story_id / 'Source'
    source = source_root / 'CraftMaster University.inform/Source/story.i7'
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


def test_ni_project_never_selects_legacy_runtime(tmp_path, monkeypatch):
    from cf.ifserver.data import project_source as ps
    from cf.ifserver.maintenance import update_data as u
    builds = tmp_path / 'Builds'
    projects = builds / 'InteractiveFiction/Projects'
    project = projects / 'STORY-CraftMaster-University'
    source = project / 'Source/CraftMaster University.inform/Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('"CraftMaster University" by Tester\nThe Lab is a room.\n')
    old = project / 'Story/old.z8'
    old.parent.mkdir(); old.write_bytes(b'prior story output')
    release = project / 'Source/Release/old.zblorb'
    release.parent.mkdir(); release.write_bytes(b'prior source release')
    monkeypatch.setattr(u, '_installed_agatha_projects_root', lambda: projects)
    monkeypatch.setattr(u, 'builds_root', lambda _: builds)
    monkeypatch.setattr(u, 'compile_inform7', lambda *a, **k: pytest.fail('legacy compiler must not run'))
    monkeypatch.setattr(u, 'validate_zmachine', lambda *a: pytest.fail('legacy binary must not be inspected'))
    assert ps.resolve_project_source(project).source == source
    for rows in ([], [{'ifdb_title':'CraftMaster University','playback_or_download_url':release.as_uri()}]):
        with pytest.raises(RuntimeError, match='requires Glulx/Glulxe'):
            u._select_assistant_story_rows(tmp_path, rows)
    with pytest.raises(RuntimeError, match='refusing legacy Z-code'):
        ps.build_project_source_runtime(project, builds / 'scratch')
    assert old.read_bytes() == b'prior story output'
    assert release.read_bytes() == b'prior source release'
    # Generated wrappers and library examples do not migrate a legacy project.
    source.unlink()
    example = project / 'Source/Examples/story.ni'
    example.parent.mkdir(); example.write_text('Example')
    generated = project / 'Source/CinterForgeSource.inform/Source/story.ni'
    generated.parent.mkdir(parents=True); generated.write_text('Generated')
    assert ps.authoritative_ni_source(project) is None


def test_ni_glulx_compile_only_atomic_integrity(tmp_path, monkeypatch):
    import struct
    from cf.ifserver.maintenance import update_data as u
    source = tmp_path / 'Source/story.ni'
    source.parent.mkdir(); source.write_text('"Fixture" by Tester\nThe Lab is a room.\n')
    output = tmp_path / 'Builds/story.ulx'
    output.parent.mkdir(); output.write_bytes(b'previous output')
    # A synthetic header/checksum fixture, NOT a runnable Glulx story.
    data = bytearray(256)
    struct.pack_into('>4s8I', data, 0, b'Glul', 0x00030103, 256, 256, 512, 256, 36, 0, 0)
    struct.pack_into('>I', data, 32, sum(w[0] for w in struct.iter_unpack('>I', data)) & 0xffffffff)
    calls = []
    def compiler(root, hint, candidate, *, release):
        calls.append((root, hint, candidate.suffix, release))
        assert not candidate.exists()
        candidate.write_bytes(data)
        return candidate
    monkeypatch.setattr(u, 'compile_inform7', compiler)
    assert u.compile_ni_glulx(source.parent, source, output) == output
    assert output.read_bytes() == data
    assert calls == [(source.parent, source, '.ulx', True)]
    with pytest.raises(RuntimeError, match='requires a .ulx'):
        u.compile_ni_glulx(source.parent, source, output.with_suffix('.z8'))
    monkeypatch.setattr(u, 'compile_inform7', lambda root, hint, candidate, **kw: candidate.write_bytes(b'bad'))
    with pytest.raises(RuntimeError, match='Glulx validation failed'):
        u.compile_ni_glulx(source.parent, source, output)
    assert output.read_bytes() == data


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
            assert command[-1] in ('-h1', '-version')
            return subprocess.CompletedProcess(command, 0, 'Inform 6.44' if command[-1] == '-h1' else 'Inform 7 10.1.2')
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
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    def standalone(tools, cache, target_system, report, **kwargs):
        assert target_system == system
        path = inform.standalone_inform6_path(tools, system)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('standalone 6.44'); path.chmod(0o755)
        return path
    monkeypatch.setattr(inform, 'acquire_standalone_inform6', standalone)
    target=i.tools_target(system,arch)
    assert not target.exists()
    i._acquire_foreign_tools(tmp_path,system,arch,lambda _:None)
    assert i._inventory(host)==host_before
    assert i._validate_tools(target,system,arch)['inform7'].read_text()==key+'Inform7/inform7'
    receipt=json.loads((target/'Inform/inform.json').read_text())
    assert receipt['platform']==('windows-x64' if system=='win' else 'linux-x64')
    assert len(receipt['tools'])==2
    assert inform.require_standalone_inform6(target, system).read_text() == 'standalone 6.44'
    assert (target/'Inform7'/('inform6'+suffix)).read_text() == key+'Inform7/inform6'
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
    monkeypatch.setattr(i,'_run',lambda python,module,*args:events.append((module, args[-1])))
    i.setup('python',lambda _:None,target=('linux','x64'))
    assert events[:2]==['native',('linux','x64')]
    assert ('cf.ifserver.maintenance.update_data','--prepare-only') in events[2:]
    assert events.index(('cf.build_cinterforge.interactiveFiction.lifecycle','browser-inputs')) < events.index(('cf.build_cinterforge.runtime.external_frontend_libs','--runtime-subset'))
    assert not any(isinstance(event,tuple) and event[-1] in ('--produce-only','--acceptance-only') for event in events)
    events.clear()
    i.setup('python',lambda _:None,target=('mac','arm64'))
    assert events[0]=='native' and ('linux','x64') not in events


def test_if_setup_prepare_only_never_builds_or_executes_acceptance(tmp_path, monkeypatch):
    from cf.ifserver.maintenance import update_data as u
    from cf.ifserver.data import project_paths
    events=[]
    monkeypatch.setenv('CINTERFORGE_UPDATE_DATA_PIPELINE','1')
    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT',str(tmp_path))
    monkeypatch.setattr(project_paths,'migrate_legacy_projects',lambda:[])
    for name in ('ensure_blockbench','ensure_codeoss','ensure_graphviz_wasm','ensure_bocfel_wasm'):
        monkeypatch.setattr(u,name,lambda *a,name=name,**kw:events.append(name))
    monkeypatch.setattr(u,'ensure_codeoss_test_node',lambda *a:events.append('node') or tmp_path/'node')
    def forbidden(*args,**kwargs):
        pytest.fail('Setup must not compile a story or execute acceptance')
    monkeypatch.setattr(u,'build',forbidden)
    monkeypatch.setattr(u.subprocess,'run',forbidden)
    from cf.build_cinterforge.runtime import third_party_web_tools as web
    monkeypatch.setattr(web,'prepare_archives',lambda *args:events.append('archives') or {})
    monkeypatch.setattr(u,'if_intermediates_root',lambda *a:tmp_path)
    monkeypatch.setattr(u.sys,'path',u.sys.path[:])
    assert u.main(['--repo-root',str(tmp_path),'--prepare-only']) == 0
    assert events==['ensure_blockbench','ensure_codeoss','ensure_graphviz_wasm','ensure_bocfel_wasm','archives','node']


def test_bocfel_clean_setup_acquires_complete_package_and_reuses_it(tmp_path, monkeypatch):
    from cf.ifserver.maintenance.install import bocfel_wasm_install as b
    from cf.ifserver.maintenance import bocfel_stdio
    from cf.build_cinterforge.runtime import third_party_web_tools as web

    builds = tmp_path / 'Builds'
    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT', str(builds))
    monkeypatch.setattr(web, 'tool_root', lambda repo, name: builds / 'InteractiveFiction' / name)
    calls = []
    # Exercise the real staging and archive producer with the checked-in runtime
    # and fixture notices, without contacting the upstream Git repository.
    assets = i.SERVER / 'cf/ifserver/resources/Code/IFPlayer/Runtime/Libs/Bocfel'

    def checkout(source, *, refresh, ref):
        import shutil
        calls.append((refresh, ref))
        (source / 'public').mkdir(parents=True)
        for name in b._RUNTIME_FILES:
            shutil.copy2(assets / name, source / 'public' / name)
        for name in b._LICENSE_FILES:
            (source / name).write_text('test notice ' + name)
        return '1' * 40

    monkeypatch.setattr(b, '_sync_checkout', checkout)
    monkeypatch.setattr(i, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(i.sys, 'argv', ['lifecycle', 'browser-inputs'])
    with pytest.raises(RuntimeError, match='not installed'):
        b.ensure_bocfel_wasm(tmp_path)
    assert calls == []
    assert i.main() == 0
    expected = builds / 'InteractiveFiction/Bocfel/Web'
    assert b.bocfel_wasm_web_root(tmp_path) == bocfel_stdio._web_root(tmp_path) == expected
    for name in b._RUNTIME_FILES:
        assert (expected / name).read_bytes() == (assets / name).read_bytes()
    archive = tmp_path / 'Bocfel.zip'
    web.prepare_tool_archive(tmp_path, 'Bocfel', archive)
    with zipfile.ZipFile(archive) as packaged:
        for name in (*b._RUNTIME_FILES, *b._LICENSE_FILES):
            assert packaged.read('Bocfel/Web/' + name) == (expected / name).read_bytes()
        assert 'Bocfel/bocfel_wasm.json' in packaged.namelist()
    assert i.main() == 0
    assert calls == [(False, b.BOCFEL_WASM_REF)]
    (expected / 'NOTICE').unlink()
    with pytest.raises(RuntimeError, match='Incomplete Bocfel runtime.*NOTICE'):
        i.main()
    assert len(calls) == 1


def test_bocfel_setup_propagates_acquisition_failure(tmp_path, monkeypatch):
    from cf.ifserver.maintenance.install import bocfel_wasm_install as b

    monkeypatch.setenv('CINTERFORGE_STORAGE_ROOT', str(tmp_path / 'Builds'))
    monkeypatch.setattr(i, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(i.sys, 'argv', ['lifecycle', 'browser-inputs'])
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise RuntimeError('upstream acquisition failed')

    monkeypatch.setattr(b, '_sync_checkout', fail)
    with pytest.raises(RuntimeError, match='upstream acquisition failed'):
        i.main()
    assert calls == [1]
    assert not b.bocfel_wasm_web_root(tmp_path).exists()


def test_source_backed_stage_rejects_old_project_pack(tmp_path,monkeypatch):
    monkeypatch.setattr(i,'root',lambda:tmp_path)
    source=tmp_path/'Projects/STORY-Source/Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('"Source" by CinterForge\n\nThe Lab is a room.\n')
    def forbidden(*args,**kwargs):
        pytest.fail('Must not accept a stale project bundle')
    monkeypatch.setattr(i.build_if_story_pack_bundle,'validate_bundle',forbidden)
    with pytest.raises(RuntimeError,match='requires Glulx/Glulxe'):
        i.stage(lambda _:None)
    with pytest.raises(RuntimeError,match='requires Glulx/Glulxe'):
        i.publish('python','beta',lambda _:None)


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


@pytest.mark.parametrize('format_flag', ['-format=Inform6/16', '-format=Inform6/32'])
@pytest.mark.parametrize('platform,executable,flags,append', [
    ('linux', 'inform7', ['-release'], True),
    ('linux', 'inform7', [], True),
    ('linux', 'inform7', ['-no-census-update'], False),
    ('darwin', 'inform7', ['-release'], False),
    ('win32', 'inform7.exe', ['-release'], True),
    ('win32', 'inform7.exe', [], True),
    ('win32', 'Inform7.EXE', ['-release'], True),
    ('win32', 'inform7.exe', ['-no-census-update'], False),
    ('win32', 'inform6.exe', ['-release'], False),
    ('linux', 'inform6', ['-release'], False),
])
def test_headless_inform_census_launch_contract(tmp_path, monkeypatch, platform, executable, flags, append, format_flag):
    from cf.ifserver.engine import process_launch as launch
    command = [tmp_path / executable, '-internal', str(tmp_path / 'Internal'),
               '-project', str(tmp_path / 'Story.inform'), format_flag, *flags]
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


def test_mac_runtimeenv_reseal_excludes_gui_and_keeps_compiler_resources(tmp_path, monkeypatch, inform6_library_archive):
    """Use the real payload collector and ZIP verifier on the reported app layout."""
    import json
    source = tmp_path / 'Server'
    ifroot = tmp_path / 'InteractiveFiction'
    monkeypatch.setattr(i, 'SERVER', source)
    monkeypatch.setattr(i, 'WORKSPACE', tmp_path)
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
    put(source / 'cf/runtime/if_runtime.py')
    put(source / 'cf/io/CinterMarkdownPDF.py')
    put(source / 'cf/io/CinterChromium.py')
    put(source / 'ServerSDK/Common/InteractiveFiction/StoryEntities.py')
    put(source/'ServerSDK/Common/InteractiveFiction/if_titles.json')
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    import hashlib
    monkeypatch.setattr(g, 'RUNTIME_SHA256', {name:hashlib.sha256(b'fixture').hexdigest() for name in g.RUNTIME_SHA256})
    for name in g.RUNTIME_SHA256:
        put(ifroot / 'Glulxe/Runtime' / g.VERSION / name)
    from cf.ifserver.maintenance.install import rivescript_install as rs
    dialogue_members = ('manifest.json','rivescript.min.js','RiveScript-LICENSE','StandardBrain-LICENSE','StandardBrain/begin.rive','StandardBrain/clients.rive','StandardBrain/admin.rive')
    dialogue = ifroot/'Dialogue/Runtime'/rs.VERSION/'StandardBrain'
    for name in dialogue_members:
        put(dialogue/name)
    monkeypatch.setattr(rs,'verify_runtime',lambda root: {name:root/name for name in dialogue_members})
    put(source/'cf/ifserver/engine/conversation.py')
    put(source/'cf/ifserver/engine/story_session.py')
    put(source/'cf/ifserver/resources/Dialogue/smoke.rive')
    for name in ('update_data.py', 'solution_validation.py', 'story_build.py'):
        put(source / 'cf/ifserver/maintenance' / name)
    put(i.browser_root() / 'IFPlayer/Runtime/Libs/ZMachine/dist/index.js')
    for name in i._required_player_files():
        rel=name.removeprefix('CinterForgeServer/')
        browser_prefix='cf/ifserver/resources/Code/'
        put(i.browser_root()/rel.removeprefix(browser_prefix) if rel.startswith(browser_prefix) else source/rel)
    put(ifroot / 'Intermediates/Publish/ThirdPartyWebTools/browser.zip')
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    library = inform.ensure_inform6_library(ifroot / 'Tools', ifroot / 'ToolBundles/Inform6Library', lambda _: None)
    native = i.tools_target('mac', 'arm64')
    put(native / 'manifest.json', json.dumps({'schema': 'cinterforge.if.runtime-tools.v1',
        'platform': 'macos-arm64', 'tools': {'dot': 'bin/dot'}}))
    put(native / 'bin/dot', executable=True)
    standalone = put(inform.standalone_inform6_path(native, 'mac'), 'standalone 6.44', executable=True)
    put(native / 'Inform/inform.json', json.dumps({'schema': inform.SCHEMA, 'platform': 'macos-arm64',
        'tools': [{'kind': 'inform6', 'file': 'macos-arm64/inform6', 'sha256': inform.sha(standalone),
                   'probe_returncode': 0, 'probe': 'Inform 6.44'}]}))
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
        assert all(z.read(i.IF_PREFIX + 'Tools/' + (inform.INFORM6_LIBRARY_PATH / p.name).as_posix()) == p.read_bytes()
                   for p in library.iterdir())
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
    monkeypatch.setattr(i, 'root', lambda: tmp_path/'Builds/InteractiveFiction')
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
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    monkeypatch.setattr(i, 'root', lambda: tmp_path/'Builds/InteractiveFiction')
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
    monkeypatch.setattr(i, 'require_browser_build_inputs', lambda: None)
    monkeypatch.setattr(i, 'setup_target_tools', lambda *a: None)
    monkeypatch.setattr(i, 'validate_environment', lambda *a: None)
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path / 'server-builds')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *a, **kw: ({'_binary': lambda *a: Path(sys.executable)}, {}, work, {'inputs': {}, 'wheels': {'RuntimeEnv': []}}))
    monkeypatch.setattr(d, '_retained_tree', lambda *a, **kw: True)
    monkeypatch.setattr(d, '_environment_native_work', lambda *a: work)
    monkeypatch.setattr(d, '_profile_inputs', lambda *a: (None, None, None, {}))
    monkeypatch.setattr(d, '_verify_environment_archive', lambda *a: {})
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    from cf.ifserver.maintenance.install import rivescript_install
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    monkeypatch.setattr(i, 'test', lambda *a: None)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda *a: tmp_path / 'Builds')
    monkeypatch.setattr(d, '_environment_bases', lambda *a: {})
    monkeypatch.setattr(d, '_provision_python_wheels', lambda *a, **kw: [])
    for name in ('_build_environments', '_stage_environments', '_test_environments', '_build_runtime_candidate', '_publish_hosting_candidates'):
        monkeypatch.setattr(d, name, lambda *a, **kw: None)
    monkeypatch.setattr(d, '_endstone_provider', lambda: {'setup': lambda *a: None})
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    output = tmp_path / 'server-builds' / ('CinterForgeRuntime-' + d.RUNTIME_VERSION + '.zip')
    output.parent.mkdir(exist_ok=True)
    output.write_bytes(b'hosting fixture')
    monkeypatch.setattr(d, '_require_current_runtime_candidate', lambda *a, **kw: output)
    monkeypatch.setattr(d, '_verify_runtime_candidate', lambda *a: {})
    published = []
    monkeypatch.setattr(d, '_publish_environments', lambda root, target, channel, report, **kw: published.append((target, channel)))
    assert d.server_lifecycle(command) == 0
    assert json.loads(config.with_name('observed.json').read_text())['channel'] == 'beta'
    assert published == ([('mac', 'beta')] if command[0]=='publish' else [('mac','beta'),('linux','beta'),('win','beta')])


@pytest.mark.parametrize('authored_relative', ['Data', 'Source/Story'])
def test_product_stage_copies_authored_map_shell(tmp_path, authored_relative):
    from cf.build_cinterforge.interactiveFiction import stage_if_story_products
    from cf.ifserver.data.project_paths import authored_root

    project = tmp_path / 'STORY-Map-Shell'
    authored = project / authored_relative
    authored.mkdir(parents=True)
    staged = tmp_path / 'StagedStory'
    staged.mkdir()
    source = authored / 'map_shell.json'
    source.write_text('{"saved_layout": true}\n', encoding='utf-8')
    destination = staged / 'map_shell.json'
    destination.write_text('{"stale_layout": true}\n', encoding='utf-8')

    stage_if_story_products._stage_map_shell(authored_root(project), staged)

    assert destination.read_bytes() == source.read_bytes()


def test_standalone_play_generated_entrypoints_and_resource_closure(tmp_path):
    from cf.build_cinterforge.interactiveFiction import stage_if_story_products as stage, build_if_packs as packs
    root=tmp_path/'Play'
    def put(name, text):
        path=root/name; path.parent.mkdir(parents=True,exist_ok=True); path.write_text(text)
        return path
    (root/'Media').mkdir(parents=True)
    put('Style/ifplayer.css','body{}')
    put('index.html', '<link rel="stylesheet" href="Style/ifplayer.css?v=1">'+''.join(f'<script src="{n}"></script>' for n in (stage.PLAY_FILE_RESOURCES,stage.PLAY_CATALOG,stage.PLAY_BOOTSTRAP)))
    for name in ('canonical_graph.json','program.json','ifplayer_panels.json','world_gltf.gltf'):
        put('Story/'+name,'{}')
    put('Story/world_svg.svg','<svg/>')
    put('Story/story.zblorb','story bytes')
    put('Story/.DS_Store','ignored')
    put('Runtime/Engine/settings/ifplayer_settings.json','{}')
    put('Runtime/Engine/Session/entry.js',"import { value } from './dependency.js'; export const result=value;")
    dependency=put('Runtime/Engine/Session/dependency.js','export const value=42;')
    old=put(stage.PLAY_BOOTSTRAP,'// unconfigured source placeholder')
    put(stage.PLAY_FILE_RESOURCES,'// unconfigured source placeholder')
    with pytest.raises(RuntimeError,match='missing STANDALONE_GAME'):
        packs._validate_pack(root,'fixture')
    stage._write_bootstrap(root,{'story_id':'fixture'},'story.zblorb',authoring=False,asset_base_url='https://example.invalid/assets')
    stage._write_file_resource_bundle(root)
    packs._validate_pack(root,'fixture')
    import base64
    modules=stage._standalone_module_sources(root)
    assert b'cinterforge-play/Runtime/Engine/Session/dependency.js' in base64.b64decode(modules['Runtime/Engine/Session/entry.js'])
    dependency.write_text('export const value=43;')
    with pytest.raises(RuntimeError,match='module closure missing or stale'):
        packs._validate_pack(root,'fixture')
    stage._write_file_resource_bundle(root)
    packs._validate_pack(root,'fixture')
    assert not (root/'Runtime/Engine/ifplayer_bootstrap.js').exists()
    assert not (root/'Runtime/Engine/ifplayer_file_resources.js').exists()
    put('Story/program.json','{"changed":true}')
    with pytest.raises(RuntimeError,match='embedded resource differs'):
        packs._validate_pack(root,'fixture')
    stage._write_file_resource_bundle(root)
    (root/stage.PLAY_CATALOG).unlink()
    with pytest.raises(RuntimeError,match='catalog bootstrap missing'):
        packs._validate_pack(root,'fixture')


def test_terminal_play_closure_and_distribution(tmp_path):
    import json, shutil, tarfile, hashlib
    from cf.ifserver.engine.build_layout import if_browser_code_root
    from cf.build_cinterforge.interactiveFiction import terminal_play as terminal, build_if_packs as packs, build_if_story_pack_bundle as distribution
    source=if_browser_code_root()/'IFPlayer'
    story=tmp_path/'Story'; story.mkdir()
    (story/'story.z8').write_bytes(b'compiled fixture')
    (story/'program.json').write_text('{"random_seed":7}')
    (story/'minecraft_spatial_plan.json').write_text('{"locations":[]}')
    (story/'.DS_Store').write_text('ignored')
    sid='STORY-Terminal-Fixture'; row={'story_id':sid,'title':'Terminal Fixture'}
    shell=tmp_path/'Shell'; terminal.create_shell(shell,source,source,story,row)
    project=tmp_path/'Projects'/sid; play=project/'Play'; project.mkdir(parents=True)
    manifest={'schema':packs.SCHEMA,'kind':'playable-pack','presentation':'terminal','story_id':sid,'entry':'index.html'}
    hashes=packs._PackHashes(tmp_path/'verification.json')
    args=({name:story if name=='Story' else shell/name for name in packs.PLAY_DIRS},{'index.html':shell/'index.html'},hashes)
    kwargs={'generated':{'manifest.json':json.dumps(manifest).encode()},'ignore':packs.STARTER_IGNORE,'validate':lambda p:terminal.validate(p,sid)}
    assert packs._assemble('test',play,tmp_path/'unused',*args,**kwargs)
    assert not packs._assemble('test',tmp_path/'unused',play,*args,**kwargs)
    assert (play/'Story/minecraft_spatial_plan.json').read_bytes()==(story/'minecraft_spatial_plan.json').read_bytes()
    assert not (play/'Story/.DS_Store').exists()
    html=(play/'index.html').read_text(); assert 'Terminal</option>' in html and 'data:text/javascript;base64,' not in html
    assert not (play/'Runtime/Engine/Test').exists()
    packs._validate_pack(play,sid)
    binary=play/'Story/story.z8'; binary.write_bytes(b'stale')
    with pytest.raises(RuntimeError,match='stale embedded Terminal story'): terminal.validate(play,sid)
    binary.write_bytes((story/'story.z8').read_bytes())
    # Unlike a legacy RPG pack, a Terminal pack is a full closure and must not
    # be seeded with the authoring Starter Pack on a clean machine.
    bundle=tmp_path/'Bundle'; bundle.mkdir(); delta=tmp_path/'Delta'/sid; delta.mkdir(parents=True)
    files,omitted=distribution._copy_delta(project,source,delta)
    assert omitted==0 and 'Play/Runtime/Libs/ZMachine/LICENSE' in files
    archive=bundle/(sid+'.tar.gz')
    with tarfile.open(archive,'w:gz') as tf: tf.add(delta,arcname=sid)
    (bundle/'manifest.json').write_text(json.dumps({'schema':distribution.SCHEMA,'packs':[{'story_id':sid,'archive':archive.name,'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}]}))
    installed=tmp_path/'Installed'; distribution.install(bundle,installed,source)
    restored=installed/sid/'Play'; terminal.validate(restored,sid)
    assert not (restored/'Runtime/Engine/Test').exists()
    assert (restored/'index.html').read_bytes()==(play/'index.html').read_bytes()


def test_glulxe_prebuilt_acquisition_integrity_reuse_and_rejection(tmp_path, monkeypatch):
    """Synthetic archive tests acquisition, never claims actual VM execution."""
    import base64, hashlib, io, json, tarfile
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    upstream = tmp_path / 'upstream.tgz'
    with tarfile.open(upstream, 'w:gz') as tar:
        for name, data in {
            'package/build/glulxe.js': b'fixture JS',
            'package/build/glulxe.wasm': b'\x00asm\x01\x00\x00\x00',
            'package/build/asyncglk.js': b'fixture host',
            'package/package.json': json.dumps({'name':g.PACKAGE,'version':g.VERSION}).encode(),
            'package/build/scare.wasm': b'unrelated interpreter',
        }.items():
            info = tarfile.TarInfo(name); info.size = len(data); tar.addfile(info, io.BytesIO(data))
    data = upstream.read_bytes()
    monkeypatch.setattr(g, 'ARCHIVE_SHA256', hashlib.sha256(data).hexdigest())
    metadata = {'name':g.PACKAGE,'version':g.VERSION,'dist':{'tarball':g.ARCHIVE_URL,'integrity':'sha512-'+base64.b64encode(hashlib.sha512(data).digest()).decode()}}
    calls = []
    def download(url, destination):
        calls.append(url)
        destination.write_bytes(json.dumps(metadata).encode() if url == g.METADATA_URL else data)
    monkeypatch.setattr(g, '_download', download)
    cache = tmp_path / 'cache'
    receipt = g.acquire_glulxe_prebuilt(cache, lambda _:None)
    assert not receipt['runtime_verified'] and not receipt['redistribution_ready']
    assert set(receipt['members']) == set(g.REQUIRED)
    assert calls == [g.METADATA_URL, g.ARCHIVE_URL]
    assert g.acquire_glulxe_prebuilt(cache, lambda _:None) == receipt
    assert len(calls) == 2
    assert {p.name for p in cache.iterdir()} == {g.ARCHIVE_NAME,'registry.json','acquisition.json'}
    (cache/g.ARCHIVE_NAME).write_bytes(b'corrupt')
    assert g.acquire_glulxe_prebuilt(cache, lambda _:None) == receipt
    assert len(calls) == 4
    (cache/g.ARCHIVE_NAME).write_bytes(b'corrupt')
    metadata['dist']['integrity'] = 'sha512-'+base64.b64encode(bytes(64)).decode()
    with pytest.raises(RuntimeError, match='SHA-512 mismatch'):
        g.acquire_glulxe_prebuilt(cache, lambda _:None)
    assert (cache/g.ARCHIVE_NAME).read_bytes() == b'corrupt'


@pytest.mark.parametrize('trust', ['system', 'managed', 'explicit', 'curl'])
def test_glulxe_macos_https_transport(tmp_path, monkeypatch, trust):
    from types import SimpleNamespace
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    monkeypatch.setattr(g.sys, 'platform', 'darwin')
    for name in ('SSL_CERT_FILE', 'CINTERFORGE_MANAGED_CA_FILE', 'CURL_CA_BUNDLE'):
        monkeypatch.delenv(name, raising=False)
    if trust == 'managed':
        monkeypatch.setenv('SSL_CERT_FILE', '/managed/cacert.pem')
        monkeypatch.setenv('CINTERFORGE_MANAGED_CA_FILE', '/managed/cacert.pem')
    if trust == 'explicit':
        monkeypatch.setenv('SSL_CERT_FILE', '/private/ca.pem')
    if trust == 'curl':
        monkeypatch.setenv('CURL_CA_BUNDLE', '/private/curl-ca.pem')
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        assert command[:2] == ['/usr/bin/curl', '--disable']
        assert '--insecure' not in command and '--retry' not in command
        assert command[command.index('--proto') + 1] == '=https'
        assert command[command.index('--proto-redir') + 1] == '=https'
        if trust in ('explicit', 'curl'):
            assert command[command.index('--cacert')+1] == ('/private/ca.pem' if trust == 'explicit' else '/private/curl-ca.pem')
        else:
            assert '--cacert' not in command and 'SSL_CERT_FILE' not in kwargs['env']
        Path(command[command.index('--output')+1]).write_bytes(b'fixture')
        return SimpleNamespace(returncode=0, stderr='')
    from cf.io import CinterHTTPS
    monkeypatch.setattr(CinterHTTPS.subprocess, 'run', run)
    destination = tmp_path / 'archive'
    g._download(g.ARCHIVE_URL, destination)
    assert destination.read_bytes() == b'fixture' and len(calls) == 1
    with pytest.raises(ValueError, match='Unexpected Glulxe'):
        g._download('http://registry.npmjs.org/', destination)
    def failed(*args, **kwargs):
        return SimpleNamespace(returncode=60, stderr='certificate verification failed')
    monkeypatch.setattr(CinterHTTPS.subprocess, 'run', failed)
    with pytest.raises(RuntimeError, match='curl exit 60.*certificate verification failed'):
        g._download(g.METADATA_URL, destination)


def test_glulxe_real_prebuilt_input_output(tmp_path):
    """Execute the actual pinned VM and shared headless JS adapter, not a stub.

    This development probe uses Node's V8 if installed. Target acceptance
    must still execute the MiniRacer host and real Inform compilation.
    """
    import shutil, subprocess, struct, importlib.util
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    from cf.runtime.if_runtime import prepare_glulxe_factory, GLULXE_HOST_JS, GlulxeHeadless
    cache = i.root() / 'Glulxe/Acquisition' / g.VERSION
    has_mini = importlib.util.find_spec('py_mini_racer') is not None
    has_node = shutil.which('node') is not None
    if not (cache/g.ARCHIVE_NAME).is_file() or not (has_mini or has_node):
        pytest.skip('Requires verified Glulxe cache and MiniRacer or local Node V8')
    members = g.glulxe_runtime_members(cache)
    import hashlib
    assert {name:hashlib.sha256(data).hexdigest() for name,data in members.items()} == g.RUNTIME_SHA256
    for name, data in members.items():
        (tmp_path/name).write_bytes(data)
    assert set(g.verify_local_runtime(tmp_path)) == set(g.RUNTIME_SHA256)
    # Original tiny Glulx test program, not a compiled game being analyzed.
    # Open text buffer, print, request a line twice, print, quit.
    word = lambda n: struct.pack('>I', n)
    code = bytearray([0xc1, 4, 1, 0, 0])
    def op(n, args):
        code.extend(bytes([n]) if n < 128 else struct.pack('>H', n|0x8000))
        modes = [m for m,v in args]
        code.extend(bytes(modes[j]|((modes[j+1] if j+1<len(modes) else 0)<<4) for j in range(0,len(modes),2)))
        for mode, value in args:
            if mode in (1,9): code.extend(bytes([value]))
            elif mode == 3: code.extend(word(value))
    def glk(selector, args, dest=(0,0)):
        for value in reversed(args):
            op(0x40, [(9,0) if value == 'win' else (3,value), (8,0)])
        op(0x130, [(3,selector),(3,len(args)),dest])
    op(0x149, [(1,2),(0,0)])
    glk(0x23,[0,0,0,3,1],(9,0)); glk(0x2f,['win'])
    op(0x72,[(3,300)])
    glk(0xd0,['win',512,32,0]); glk(0xc0,[544]); op(0x72,[(3,330)])
    glk(0xd0,['win',512,32,0]); glk(0xc0,[544]); op(0x120,[])
    rom=bytearray(768); rom[:36]=struct.pack('>9I',0x476c756c,0x00030103,512,768,1024,4096,36,0,0)
    rom[36:36+len(code)]=code
    for offset, value in [(300,b'\xe0Glulxe ready\n\0'),(330,b'\xe0Command passed\0')]:
        rom[offset:offset+len(value)]=value
    rom[32:36]=word(sum(struct.unpack('>192I',rom))&0xffffffff)
    (tmp_path/'probe.ulx').write_bytes(rom)
    (tmp_path/'adapter.js').write_text(prepare_glulxe_factory((tmp_path/'glulxe.js').read_text())+'\n'+GLULXE_HOST_JS)
    probe = r'''
const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
async function run(){
 const c=vm.createContext({setTimeout,clearTimeout});
 vm.runInContext(fs.readFileSync('adapter.js','utf8'),c);
 for(const [n,f] of [['wasm','glulxe.wasm'],['story','probe.ulx']]){const b=fs.readFileSync(f);c[n]=vm.runInContext(`new Uint8Array(${b.length})`,c);c[n].set(b)}
 await vm.runInContext('cinterGlulxeStart(wasm,story,"probe.ulx",1)',c);
 async function wait(){for(let i=0;i<500;i++){let s=JSON.parse(vm.runInContext('cinterGlulxeState()',c));if(s.error)throw Error(s.error);if(s.ready||s.finished)return s;await new Promise(r=>setTimeout(r,5))}throw Error('timeout')}
 let s=await wait();assert(s.ready&&s.output.includes('Glulxe ready'));
 vm.runInContext('cinterGlulxeSubmit("north")',c);s=await wait();assert(s.ready&&s.output.includes('north')&&s.output.includes('Command passed'));
 vm.runInContext('cinterGlulxeSubmit("south")',c);s=await wait();assert(s.finished&&!s.ready&&s.output.includes('south'));
}
run().catch(e=>{console.error(e);process.exitCode=1});
'''
    (tmp_path/'probe.cjs').write_text(probe)
    if has_node:
        subprocess.run(['node', 'probe.cjs'], cwd=tmp_path, check=True, timeout=20)
        # Exercise the actual standalone Terminal browser adapter, with a minimal
        # DOM harness and real pinned WASM. No fake VM, fetch, or HTTP backend.
        from cf.build_cinterforge.interactiveFiction.terminal_play import _glulxe_modules
        from cf.ifserver.engine.build_layout import if_browser_code_root
        import json, base64
        lib=tmp_path/'Runtime/Libs/Glulxe'
        lib.mkdir(parents=True)
        for name in members:
            shutil.copy2(tmp_path/name,lib/name)
        (tmp_path/'browser-modules.js').write_text(_glulxe_modules(tmp_path))
        player=if_browser_code_root()/'IFPlayer/Runtime/Terminal/TerminalPlay.js'
        shutil.copy2(player,tmp_path/'TerminalPlay.js')
        (tmp_path/'game.json').write_text(json.dumps({'story_id':'STORY-Probe','filename':'probe.ulx',
            'story_base64':base64.b64encode(rom).decode(),'sha256':hashlib.sha256(rom).hexdigest(),
            'interpreter':'glulxe','random_seed':1}))
        (tmp_path/'browser.cjs').write_text(r"""
const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const {webcrypto}=require('node:crypto');
function element(){return {children:[],value:'',textContent:'',disabled:false,
 addEventListener(t,cb){this[t]=cb},append(p){this.children.push(p)},
 replaceChildren(){this.children=[]},focus(){}}}
const elements=new Map();
const document={getElementById(id){if(!elements.has(id))elements.set(id,element());return elements.get(id)},createElement:element,documentElement:{dataset:{}},baseURI:'file:///index.html'};
const context=vm.createContext({setTimeout,clearTimeout,URL,TextEncoder,TextDecoder,performance,crypto:webcrypto,atob,btoa,console,document});
context.window=context;
context.CINTERFORGE_TERMINAL_GAME=JSON.parse(fs.readFileSync('game.json','utf8'));
async function run(){
 vm.runInContext(fs.readFileSync('browser-modules.js','utf8'),context);
 await vm.runInContext(fs.readFileSync('TerminalPlay.js','utf8'),context);
 const input=elements.get('command'),prompt=elements.get('prompt');
 const output=()=>elements.get('transcript').children.map(p=>p.textContent).join('\n');
 assert(!input.disabled&&output().includes('Glulxe ready'),output());
 input.value='north';await prompt.submit({preventDefault(){}});
 assert(!input.disabled&&output().includes('Command passed'),output());
 input.value='south';await prompt.submit({preventDefault(){}});
 assert(input.disabled&&elements.get('status').textContent==='Game ended',output());
}
run().catch(e=>{console.error(e);process.exitCode=1});
""")
        subprocess.run(['node','browser.cjs'],cwd=tmp_path,check=True,timeout=20)
    if has_mini:
        machine = GlulxeHeadless(tmp_path/'probe.ulx', tmp_path)
        try:
            assert not machine.finished and 'Glulxe ready' in machine.startup_output
            state = machine.submit('north')
            assert state['ready'] and 'Command passed' in state['output']
            state = machine.submit('south')
            assert state['finished'] and not state['ready']
        finally:
            machine.close()


def test_glulxe_native_save_round_trip(tmp_path):
    """Real native save opcode and fresh-context restore, not a solver snapshot."""
    import base64, hashlib, importlib.util, shutil, struct, subprocess
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    from cf.runtime.if_runtime import (prepare_glulxe_factory, GLULXE_HOST_JS,
                                       GlulxeHeadless, _glulxe_native_save_bytes)
    cache = i.root() / 'Glulxe/Acquisition' / g.VERSION
    has_node = shutil.which('node') is not None
    has_mini = importlib.util.find_spec('py_mini_racer') is not None
    if not (cache/g.ARCHIVE_NAME).is_file() or not (has_node or has_mini):
        pytest.skip('Requires verified Glulxe cache and a V8 host')
    for name, data in g.glulxe_runtime_members(cache).items():
        (tmp_path/name).write_bytes(data)
    # Original tiny Glulx fixture: save or restore via actual Glk streams.
    w=lambda n:struct.pack('>I', n & 0xffffffff)
    b=bytearray([0xc1,4,4,0,0]) # window, file ref, stream, status
    labels={}; branches=[]
    def op(n,args):
     b.extend(bytes([n]) if n<128 else struct.pack('>H',n|0x8000)); modes=[m for m,v in args]; b.extend(bytes(modes[i]|((modes[i+1] if i+1<len(modes) else 0)<<4) for i in range(0,len(modes),2)))
     for m,v in args:
      if m in (1,5,9,13):b.extend(bytes([v]))
      elif m in (2,6,10,14):b.extend(struct.pack('>H',v))
      elif m in (3,7,11,15):
       if isinstance(v,str): branches.append((len(b),v));b.extend(b'\0'*4)
       else:b.extend(w(v))
    def glk(sel,args,dest=(0,0)):
     for v in reversed(args):op(0x40,[v if isinstance(v,tuple) else (3,v),(8,0)])
     op(0x130,[(3,sel),(3,len(args)),dest])
    def label(s): labels[s]=len(b)
    def say(addr):op(0x72,[(3,addr)])
    def line():glk(0xd0,[(9,0),768,32,0]);glk(0xc0,[800])
    def openfile(mode):
     glk(0x62,[1,mode,0],(9,4));glk(0x42,[(9,4),mode,0],(9,8))
    op(0x149,[(1,2),(0,0)]);glk(0x23,[0,0,0,3,1],(9,0));glk(0x2f,[(9,0)]);say(512);line();op(0x4a,[(3,768),(0,0),(9,12)]) # aloadb
    op(0x24,[(9,12),(1,ord('r')),(3,'restore')]) # jeq
    openfile(1);op(0x123,[(9,8),(9,12)])
    op(0x22,[(9,12),(3,'saved')])
    # The Glulx spec makes saved Glk object references invalid on restore.
    # Rediscover this fixture's sole text window, as Inform's GGRecoverObjects
    # does. Never force interpreter IDs or substitute a replay for native save.
    glk(0x20,[0,0],(9,0));glk(0x2f,[(9,0)]);say(592);op(0x20,[(3,'end')])
    label('saved');glk(0x44,[(9,8),0]);say(552);op(0x20,[(3,'end')]);label('restore');openfile(2);op(0x124,[(9,8),(9,12)]);say(632)
    label('end');line();op(0x120,[])
    for offset,s in branches:b[offset:offset+4]=w(labels[s]-(offset+4)+2)
    assert 36+len(b)<=512
    rom=bytearray(1024);rom[:36]=struct.pack('>9I',0x476c756c,0x00030103,768,1024,1280,4096,36,0,0);rom[36:36+len(b)]=b
    for o,s in [(512,b'\xe0Ready\0'),(552,b'\xe0Native saved\0'),(592,b'\xe0Native restored\0'),(632,b'\xe0Restore failed\0')]:rom[o:o+len(s)]=s
    rom[32:36]=w(sum(struct.unpack('>256I',rom))&0xffffffff);story=tmp_path/'saveprobe.ulx';story.write_bytes(rom)
    probe = r'''
const vm=require('node:vm'), fs=require('node:fs'), assert=require('node:assert/strict'), path=require('node:path');
async function start(save){const c=vm.createContext({setTimeout,clearTimeout}); vm.runInContext(fs.readFileSync('adapter.js','utf8'),c);for(const [n,f] of [['wasm','glulxe.wasm'],['story','saveprobe.ulx']]){const b=fs.readFileSync(f);c[n]=vm.runInContext(`new Uint8Array(${b.length})`,c);c[n].set(b)} c.saved=save;await vm.runInContext('cinterGlulxeStart(wasm,story,"saveprobe.ulx",1,saved)',c);return c;}
async function wait(c){for(let i=0;i<500;i++){let s=JSON.parse(vm.runInContext('cinterGlulxeState()',c));if(s.error)throw Error(s.error);if(s.ready||s.finished)return s;await new Promise(r=>setTimeout(r,5))}throw Error('timeout')}
(async()=>{let c=await start(null);assert((await wait(c)).ready);assert.equal(vm.runInContext('cinterGlulxeNativeSave()',c),null); vm.runInContext('cinterGlulxeSubmit("save")',c);let s=await wait(c);assert(s.ready); const save=new Uint8Array(vm.runInContext('cinterGlulxeNativeSave()',c));assert(save&&save.length>20);fs.writeFileSync('native.ifzs',save);const isolated=await start(null);await wait(isolated);assert.equal(vm.runInContext('cinterGlulxeNativeSave()',isolated),null);assert(s.output.includes('Native saved'));c=await start(save); await wait(c);vm.runInContext('cinterGlulxeSubmit("restore")',c);s=await wait(c);assert(s.ready&&s.output.includes('Native restored')&&!s.output.includes('Restore failed'));})().catch(e=>{console.error(e);process.exitCode=1})

'''
    (tmp_path/'adapter.js').write_text(prepare_glulxe_factory((tmp_path/'glulxe.js').read_text())+'\n'+GLULXE_HOST_JS)
    (tmp_path/'saveprobe.cjs').write_text(probe)
    story_hash = hashlib.sha256(rom).hexdigest()
    if has_node:
        subprocess.run(['node','saveprobe.cjs'],cwd=tmp_path,check=True,timeout=20)
        native = (tmp_path/'native.ifzs').read_bytes()
        record = {'schema':'cinterforge.if.glulxe.native.v1','story_sha256':story_hash,
                  'data_base64':base64.b64encode(native).decode()}
        assert _glulxe_native_save_bytes(record,story_hash) == native
        with pytest.raises(ValueError,match='incompatible'):
            _glulxe_native_save_bytes(record,'0'*64)
        with pytest.raises(ValueError,match='IFZS'):
            _glulxe_native_save_bytes({**record,'data_base64':base64.b64encode(native[:-1]).decode()},story_hash)
    if has_mini:
        machine = GlulxeHeadless(story,tmp_path)
        try:
            assert machine.export_native_save() is None
            assert 'Native saved' in machine.submit('save')['output']
            record = machine.export_native_save()
            assert record and _glulxe_native_save_bytes(record,story_hash)
        finally:
            machine.close()
        restored = GlulxeHeadless(story,tmp_path,native_save=record)
        try:
            assert 'Native restored' in restored.submit('restore')['output']
        finally:
            restored.close()


def test_inform7_source_outline_structured_profile(tmp_path):
    from cf.ifserver.data.project_source import inspect_inform7_project
    project = tmp_path / 'STORY-Outline'
    source = project / 'Source/story.ni'
    source.parent.mkdir(parents=True)
    text = '''"Example" by CinterForge

Volume 1 - Definitions
A guide is a kind of person.
A kiosk is a kind of thing.
A room has a text called location-key.
A guide has a text called character-key.

Volume 2 - Places
The Hall is a room. The location-key of the Hall is "hall".
The description of the Hall is "A.  Hall: [line break] A fake room is a room.".
[The Ghost Room is a room. [Nested comment.]]
The Loft is a room.
The location-key of the Loft is "loft".
The Loft is above the Hall.
The player is in the Hall.

Volume 3 - People
Ada is a guide in the Hall.
The character-key of Ada is "ada".
The Desk is a kiosk in the Loft.

Meeting is an action applying to one visible thing.
Carry out meeting:
\tsay "The Fake is a room.";
\tnow Ada is in the Loft.

Arrival is a scene.
Test arrival with "up / down".
'''
    source.write_text(text)
    overlay = project / 'Data/layout.json'
    overlay.parent.mkdir()
    overlay.write_text('{"positions": [{"x": 0, "y": 64, "z": 0}]}')
    before = overlay.read_bytes()
    model = inspect_inform7_project(project)
    assert model['source_entry'] == 'story.ni' and not model['compiler_resolved']
    entities = {n['name']: n for n in model['entities']}
    assert set(entities) == {'Hall', 'Loft', 'Ada', 'Desk'}
    assert entities['Ada']['category'] == 'person' and entities['Ada']['key'] == 'ada'
    assert entities['Desk']['category'] == 'thing' and entities['Desk']['key'] is None
    assert entities['Hall']['properties']['description']['value'].startswith('A.  Hall:')
    assert [(e['from'], e['to'], e['direction']) for e in model['exits']] == [('Hall', 'Loft', 'up')]
    assert {(r['from'], r['to']) for r in model['placements']} == {('Ada', 'Hall'), ('Desk', 'Loft')}
    assert model['start']['room'] == 'Hall'
    assert [r['header'] for r in model['rules']] == ['Carry out meeting']
    assert model['tests'][0]['commands'] == 'up / down'
    assert model['scenes'][0]['name'] == 'Arrival'
    assert model['actions'][0]['name'] == 'Meeting'
    assert len(model['headings']) == 3
    where = entities['Hall']['span']
    assert text[where['start']:where['end']] == 'The Hall is a room.'
    assert overlay.read_bytes() == before
    assert not (project / 'Story').exists()


def test_inform7_source_outline_diagnostics_no_guessed_ids():
    from cf.ifserver.engine.source_topology import inform7_source_outline
    source = '''"Example" by CinterForge
The Hall is a room. The location-key of the Hall is "hall".
The Loft is a room. The location-key of the Loft is "hall".
The Loft is north of the Hall.
The Study is a room. The Study is north of the Hall.
The Missing is east of the Hall.
The player is in the Hall.
The Desk is a thing in the Unknown.
The next declaration is'''
    model = inform7_source_outline(source)
    assert {d['code'] for d in model['diagnostics']} >= {
        'duplicate-key', 'conflicting-exit', 'unresolved-direction',
        'unresolved-placement', 'incomplete-declaration', 'missing-key',
    }
    assert len(model['exits']) == 1
    assert not model['placements']
    assert next(n for n in model['entities'] if n['name'] == 'Loft')['key'] is None


def test_inform7_map_reconciliation(tmp_path):
    import json
    from cf.ifserver.data.project_source import inspect_inform7_map
    project = tmp_path / 'STORY-Map'
    source = project / 'Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('The Hall is a room. The location-key of the Hall is "hall".\nThe Loft is a room. The location-key of the Loft is "loft".\nThe Study is a room.\n')
    path = project / 'Data/map.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'rooms': {'object:10': {'location_id': 'hall', 'localXYZ': [0, 0, -1]}, 'object:20': {'location_id': 'removed', 'localXYZ': [1, 2, 3]}, 'object:30': {'name': 'Study'}}}))
    before = path.read_bytes()
    result = inspect_inform7_map(project)
    assert {n['status'] for n in result['nodes']} == {'matched', 'unplaced', 'ambiguous', 'unconfirmed-map-only'}
    assert next(n for n in result['nodes'] if n['status'] == 'matched')['xyz'] == [0, 0, -1]
    assert path.read_bytes() == before
    assert not (project / 'Story').exists()
    # Generated Inform uses exactly the same comparison, not a project exception.
    original = source.read_text()
    source.write_text('[CinterForge: generated source]\n' + original)
    generated = inspect_inform7_map(project)
    assert generated['source_mode'] == 'generated' and not generated['source_editable']
    assert [(n['status'], n['location_id'], n['xyz']) for n in generated['nodes']] == [(n['status'], n['location_id'], n['xyz']) for n in result['nodes']]
    assert generated['source_entry'] == 'Source/story.ni' and generated['map_entry'] == 'Data/map.json'
    source.write_text(original + '\nThe description of the Hall is "[CinterForge: generated source]".\n[ordinary comment [CinterForge: generated source]]')
    assert inspect_inform7_map(project)['source_editable']
    nested = path.parent / 'map/map.json'
    nested.parent.mkdir(); path.rename(nested)
    doc = json.loads(nested.read_bytes()); doc['rooms']['object:10']['localXYZ'] = [0.5, 0, -1.25]
    nested.write_text(json.dumps(doc))
    places = project / 'Data/places.json'
    places.write_text(json.dumps([{'id':'hall','name':'Hall'}, {'id':'old','name':'Old'}]))
    things = project / 'Data/things.json'
    things.write_text(json.dumps([{'id':'product','name':'Merchandise','runtime_representation':'external-only'}]))
    original_files = {p: p.read_bytes() for p in (nested, places, things, source)}
    nested_result = inspect_inform7_map(project)
    assert nested_result['map_entry'] == 'Data/map/map.json'
    assert next(n for n in nested_result['nodes'] if n['status']=='matched')['xyz'] == [0.5, 0, -1.25]
    assert nested_result['catalogs']['places']['counts'] == {'matched':1,'unconfirmed-catalog-only':1,'story-only':1,'ambiguous':1}
    assert nested_result['catalogs']['things']['counts'] == {'external-only':1}
    assert original_files == {p:p.read_bytes() for p in original_files}
    source.write_text(original + '\nThe Closet is a room. The location-key of the Closet is "hall".')
    conflict = inspect_inform7_map(project)
    assert next(n for n in conflict['nodes'] if n['location_id']=='hall')['status']=='ambiguous'
    # Native example: a single authoritative layout replaces duplicate logical coordinates.
    nested.unlink()
    source.write_text(original)
    layout = project / 'Data/layout.json'
    layout.write_text(json.dumps({'schema':'cinterforge.world.layout.v2', 'places':{'hall':{'anchor':[0, 0, -1]}, 'loft':{'anchor':[2, 3, 4]}}}))
    projected = inspect_inform7_map(project)
    assert projected['map_entry'] == 'Data/layout.json'
    assert {n['location_id']:n['xyz'] for n in projected['nodes'] if n['status']=='matched'} == {'hall':[0,0,-1], 'loft':[2,3,4]}
    assert not (project/'Data/map.json').exists()


def test_structured_source_doors_plural_entities_and_manifest_composition(tmp_path, monkeypatch):
    """One source model, explicit identities, and manifest-selected map authority."""
    import json
    from cf.ifserver.data.project_source import inspect_inform7_project, inspect_inform7_map
    from cf.ifserver.maintenance import update_data as u
    from cf.ifserver.data.story_registry import BY_ALIAS
    project = tmp_path / 'Projects/STORY-Composition'
    source = project / 'Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('''"Test" by Tester
[CinterForge: generated source]
The Hall is a room.
The location-key of the Hall is "hall".
The description of Hall is "A hall."
The Loft is a room.
The location-key of Loft is "loft".
The Gate is a door. The Gate is east of the Hall and west of the Loft. The Gate is locked and closed.
The thing-key of Gate is "gate".
Ada is a woman.
The character-key of Ada is "ada".
The player is Ada.
The player is in the Hall.
The notes are on the Gate.
The thing-key of the notes is "notes".
The wolves are animals in the Loft.
The character-key of wolves is "wolves".
Meeting is an action applying to one visible thing.
Understand "meet [someone]" or "greet [someone]" as meeting.
Carry out meeting:
\tsay "A. colon: in text".
Test greeting with "meet Ada".
''')
    model = inspect_inform7_project(project)
    assert not model['diagnostics']
    assert model['metadata']['title'] == 'Test'
    assert len(model['entities']) == 6
    assert model['portals'][0]['key'] == 'gate'
    assert model['portals'][0]['sides'] == [{'room':'Hall','room_key':'hall','direction':'east'}, {'room':'Loft','room_key':'loft','direction':'west'}]
    assert model['initial_assertions'][0]['states'] == ['locked','closed']
    assert model['player'] == 'Ada' and model['start']['room'] == 'Hall'
    assert model['grammar'][0]['patterns'] == ['meet [someone]', 'greet [someone]']
    assert model['rules'][0]['body'] == 'say "A. colon: in text".'
    assert model['placements'][0]['from_key'] == 'notes'
    assert model['placements'][0]['to_key'] == 'gate'
    assert model['tests'][0]['name'] == 'greeting'
    data = project / 'Data'
    (data / 'map').mkdir(parents=True)
    (data / 'map.json').write_text('{}')  # not the declared authority
    actual_map = data / 'map/map.json'
    actual_map.write_text(json.dumps({'rooms': {
        'legacy:other': {'name':'Loft', 'game':'cca', 'localXYZ':[1,2,3]},
        'object:12': {'name':'hall', 'localXYZ':[4,5,6]},
    }}))
    catalog = data / 'rooms.json'
    catalog.write_text(json.dumps({'records': {'object:12': {'id':'object:12','name':'Hall'}}}))
    manifest = project / 'Project/metaproject.json'
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({'schema':'cinterforge.if.project.v1','project_type':'Series',
        'composition':{'map':'Data/map/map.json'},'play':{'enabled':False},
        'stories':[{'story_id':BY_ALIAS['cca'].story_id,'alias':'cca'}]}))
    before = {f: f.read_bytes() for f in (source, actual_map, catalog, manifest)}
    comparison = inspect_inform7_map(project)
    assert comparison['map_entry'] == 'Data/map/map.json'
    assert comparison['source_editable'] is False
    assert comparison['nodes'][0]['reason'] == 'constituent-semantic-output-required'
    assert 'suggested_location_id' not in comparison['nodes'][0]
    assert comparison['nodes'][1]['status'] == 'ambiguous'
    assert comparison['nodes'][1]['suggested_location_id'] == 'hall'
    assert comparison['nodes'][1]['source'] is None
    assert comparison['catalogs']['places']['catalog_entry'] == 'Data/rooms.json'
    assert comparison['catalogs']['places']['counts']['ambiguous'] == 1
    assert before == {f:f.read_bytes() for f in before}
    monkeypatch.setattr(u, '_installed_agatha_projects_root', lambda: project.parent)
    # A non-runnable Series must not enter the legacy runtime or Glulx
    # standalone build guard, even if the workbook includes an old runtime.
    assert u._select_assistant_story_rows(tmp_path, [{'query_title':'Composition'}]) == []


def test_inform7_fresh_world_index_uses_source_only(tmp_path, monkeypatch):
    from cf.ifserver.maintenance import update_data as u
    from cf.ifserver.engine.source_topology import inform7_world_index
    project = tmp_path / 'STORY-Index'
    source = project / 'Source/World.inform/Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('The Hall is a room. The location-key of Hall is "hall".\nAda is a woman in the Hall. The character-key of Ada is "ada".\n')
    old_index = source.parent.parent / 'Index/World.html'
    old_index.parent.mkdir()
    old_index.write_text('stale index must not be copied')
    old_binary = source.parent.parent / 'Build/output.z8'
    old_binary.parent.mkdir()
    old_binary.write_bytes(b'never inspect')
    compiler = tmp_path / 'inform7'
    compiler.write_bytes(b'fixture translator')
    internal = tmp_path / 'Internal'
    internal.mkdir()
    monkeypatch.setattr(u, '_official_inform_installation', lambda: {'ni':compiler,'internal':internal})
    html = '''<p class="tightin1">room &gt; <b>Hall</b></p>
<p class="hangingin1">location-key: <span class="indexdullblue">"hall"</span></p>
<p class="tightin1">thing &gt; person &gt; woman &gt; <b>Ada</b></p>
<p class="hangingin1">character-key: <span class="indexdullblue">"ada"</span></p>
<p class="tightin1"><i>initial location</i>: in Hall</p>'''
    commands = []
    def translate(command, **kwargs):
        commands.append(command)
        target = Path(command[command.index('-project')+1])
        assert target != source.parent.parent
        assert (target/'Source/story.ni').read_bytes() == source.read_bytes()
        assert not (target/'Index').exists() and not (target/'Build/output.z8').exists()
        (target/'Build/auto.inf').write_text('generated source')
        (target/'Index').mkdir()
        (target/'Index/World.html').write_text(html)
    monkeypatch.setattr(u, 'run_process', translate)
    model = u.compile_inform7_world_model(project, tmp_path/'scratch')
    assert len(commands) == 1 and '-format=Inform6/32' in commands[0]
    assert model['compiler_world']['fresh_translation']
    assert model['compiler_world']['identity_resolved']
    assert not model['compiler_resolved']  # world index does not certify arbitrary game logic
    assert next(x for x in model['entities'] if x['key']=='ada')['compiler']['initial_location']=='in Hall'
    assert old_index.read_text() == 'stale index must not be copied'
    assert old_binary.read_bytes() == b'never inspect'
    assert not list((tmp_path/'scratch').iterdir())
    assert inform7_world_index(html)['entities'][0]['key']=='hall'
    monkeypatch.setattr(u,'run_process', lambda *a,**kw: None)
    with pytest.raises(RuntimeError,match='no Build/auto.inf'):
        u.compile_inform7_world_model(project,tmp_path/'scratch')


def test_native_source_profile_state_and_rule_execution():
    from cf.ifserver.engine.native_game import compile_native_profile, NativeGame
    source = '''"Test Story" by CinterForge

Use scoring.
A room has a text called location-key.
A faculty member is a kind of person.
A faculty member has a text called character-key.
A faculty member can be greeted or ungreeted. A faculty member is usually ungreeted.
The Hall is a room.
The location-key of the Hall is "hall".
The Office is a room.
The location-key of the Office is "office".
The Office is north of the Hall.
The Guide is a faculty member in the Office.
The character-key of the Guide is "guide".
The player is in the Hall.
The maximum score is 1.
Meeting is an action applying to one visible thing.
Understand "meet [someone]" as meeting.
Carry out meeting a faculty member (called host):
\tif host is greeted:
\t\tsay "Already met.";
\totherwise:
\t\tnow host is greeted;
\t\tincrease the score by 1;
\t\tif the score is the maximum score:
\t\t\tend the story finally saying "Done!".
'''
    model = compile_native_profile(source)
    assert not model['diagnostics'], model['diagnostics']
    assert not model['certified']
    with pytest.raises(ValueError, match='not certified'):
        NativeGame(model)
    with pytest.raises(ValueError, match='Unresolved compiler identities'):
        NativeGame(dict(model, compiler_world={'identity_resolved':False}), provisional=True)
    game = NativeGame(model, provisional=True)
    assert not game.act('meeting', noun='guide')['accepted']
    before = game.snapshot()
    assert game.command('north')['room'] == 'office'
    assert game.command('meet Guide')['won']
    assert game.state['score'] == 1
    assert not game.act('meeting', noun='guide')['accepted']
    game.restore(before)
    assert game.room == 'hall' and game.state['score'] == 0 and not game.state['won']
    other = NativeGame(model, provisional=True)
    assert other.snapshot() == before
    assert game.act('going', direction='north')['accepted']
    assert game.act('going', direction='south')['room'] == 'hall'
    from cf.ifserver.engine.native_game import solve_native_profile
    solved = solve_native_profile(model)
    assert solved['status'] == 'won' and solved['score'] == 1
    assert solved['route'] == [{'action':'going','direction':'north'}, {'action':'meeting','noun':'guide'}]
    assert solve_native_profile(model) == solved
    assert solve_native_profile(model, max_expansions=1)['status'] == 'limit-reached'
    unsupported = compile_native_profile(source + '\nEvery turn:\n\tnow the moon is full.\n')
    assert any(d['code'] == 'unsupported-native-rule' for d in unsupported['diagnostics'])
    with pytest.raises(ValueError, match='Unsupported native semantics'):
        NativeGame(unsupported, provisional=True)

    # Possession, not the transaction, is the achievement condition. Separate
    # players begin with independent credit flags and retain spent-item credit.
    achievement = compile_native_profile('"Achievement Test" by CinterForge\nUse scoring.\nThe maximum score is 2.\nA room has a text called location-key.\nA thing has a text called thing-key.\nA person has a text called character-key.\nAn object can be credited or uncredited. An object is usually uncredited.\nThe Hall is a room.\nThe location-key of the Hall is "hall".\nThe player is in the Hall.\nThe seller is a person in the Hall.\nThe character-key of the seller is "seller".\nThe token is a thing carried by the player.\nThe thing-key of the token is "token".\nUnderstand "credit" as the token.\nThe prize is a thing carried by the seller.\nThe thing-key of the prize is "prize".\nWhen play begins:\n\tnow the token is credited;\n\tincrease the score by 1.\nInstead of giving the token to the seller:\n\tnow the seller carries the token;\n\tnow the player carries the prize.\nEvery turn:\n\tif the player carries the prize and the prize is uncredited:\n\t\tnow the prize is credited;\n\t\tincrease the score by 1;\n\tif the score is the maximum score:\n\t\tend the story finally saying "Done!".\n')
    assert not achievement['diagnostics'], achievement['diagnostics']
    from cf.ifserver.engine.story_bindings import generated_semantics
    assert generated_semantics(achievement)['scoring.json']['initial_score'] == 1
    first = NativeGame(achievement, provisional=True)
    other = NativeGame(achievement, provisional=True)
    assert first.state['score'] == 1 and 'credited' in first.state['states']['token']
    assert not first.command('take prize')['accepted']
    assert first.command('give credit to seller')['won']
    assert first.state['score'] == 2 and first.state['parents']['token'] == 'seller'
    assert 'credited' in first.state['states']['token'] and 'credited' in first.state['states']['prize']
    assert not first.command('give credit to seller')['accepted']
    assert other.state['score'] == 1 and not other.state['won']
    assert solve_native_profile(achievement)['score'] == 2

    # A stack has one semantic Thing/credit identity even when two units can
    # be spent independently. Exercise generic authored numeric predicates,
    # arithmetic, Thing grammar, ownership transitions and session persistence.
    from types import SimpleNamespace
    from cf.ifserver.engine.native_game import reference_command
    from cf.ifserver.engine.story_session import StorySession
    counted = """"Counted Story" by CinterForge
Use scoring.
The maximum score is 2.
A room has a text called location-key.
A person has a text called character-key.
A thing has a text called thing-key.
A thing has a number called stack-count.
An object can be credited or uncredited. An object is usually uncredited.
The Hall is a room.
The location-key of the Hall is "hall".
The player is in the Hall.
The seller is a person in the Hall.
The character-key of the seller is "seller".
The token is a thing carried by the player.
The thing-key of the token is "token".
The stack-count of the token is 2.
The prize is a thing carried by the seller.
The thing-key of the prize is "prize".
Purchasing is an action applying to one visible thing.
Understand "purchase [something]" as purchasing.
When play begins:
    now the token is credited;
    increase the score by 1.
Instead of purchasing the prize:
    if the seller carries the prize and the player carries the token and the stack-count of the token is greater than 0:
        decrease the stack-count of the token by 1;
        now the player carries the prize;
        say "Sold.";
    otherwise:
        say "Not sold.".
Every turn:
    if the player carries the prize and the prize is uncredited:
        now the prize is credited;
        increase the score by 1.
"""
    model = compile_native_profile(counted)
    assert not model['diagnostics'], model['diagnostics']
    # Synthetic product is deliberately only a source-level session fixture;
    # the real Story Build/Test still verifies compiler identity and reference.
    product = SimpleNamespace(profile=model, receipt={'compiler_world': {'identity_resolved': True}},
                              story_id='STORY-Counted', identity='source-test', project=None)
    session = StorySession(product, player_id='one', session_id='test', provisional=True)
    assert session.view()['inventory_counts'] == {'token': 2}
    assert session.view()['earned_cards'] == []
    assert reference_command(model, {'action':'purchasing', 'noun':'prize'}) == 'purchase prize'
    bought = session.command('purchase prize')
    assert bought['inventory_counts'] == {'prize':1, 'token':1}
    assert bought['score'] == 2 and bought['inventory_count_changes'] == [
        {'entity_id':'prize','before':0,'after':1}, {'entity_id':'token','before':2,'after':1}]
    assert [c['entity_id'] for c in bought['new_cards']] == ['hall', 'prize', 'token']
    again = session.command('purchase prize')
    assert again['score'] == 2 and not again['new_cards'] and not again['inventory_count_changes']
    restored = StorySession(product, player_id='one', session_id='test', provisional=True)
    assert restored.restore(session.snapshot()) == session.view()
    assert restored.snapshot() == session.snapshot()
    assert StorySession(product, player_id='two', session_id='test', provisional=True).view()['inventory_counts'] == {'token':2}

    # Receipt-only changes must not invalidate an already purchased item or
    # issue starting coins again. Legacy snapshots already carry a model hash.
    from copy import deepcopy
    saved = session.snapshot()
    rebuilt = SimpleNamespace(**{**vars(product), 'identity': 'rebuilt-receipt'})
    resumed = StorySession(rebuilt, player_id='one', session_id='test', provisional=True)
    assert resumed.restore(saved) == {**session.view(), 'candidate': rebuilt.identity}
    assert resumed.snapshot()['native'] == saved['native']
    assert resumed.view()['earned_cards'] == saved['earned_cards']
    assert not resumed.command('purchase prize')['inventory_count_changes']
    for field in ('schema', 'story_id', 'player_id', 'session_id'):
        invalid = {**saved, field: 'wrong'}
        with pytest.raises(ValueError, match='identity mismatch: '+field):
            resumed.restore(invalid)
    corrupted = {**saved, 'score': 99}
    before = resumed.snapshot()
    with pytest.raises(ValueError, match='Inconsistent Story snapshot'):
        resumed.restore(corrupted)
    assert resumed.snapshot() == before

    # Compiler/source provenance may change without changing executable rules.
    moved = deepcopy(model)
    moved['source_sha256'] = 'changed source evidence'
    moved['rules'][0]['span']['line'] += 1
    newer = SimpleNamespace(**{**vars(rebuilt), 'profile': moved})
    migrated = StorySession(newer, player_id='one', session_id='test', provisional=True)
    with pytest.raises(ValueError, match='native model mismatch'):
        migrated.restore(saved)
    assert migrated.restore(saved, previous_product=product)['score'] == 2
    assert migrated.snapshot()['native']['state'] == saved['native']['state']
    assert migrated.snapshot()['native']['model'] != saved['native']['model']
    # A different rule, even if its score/state shape happens to fit, is not
    # compatible. Nor may a different historical receipt authorize restore.
    changed = deepcopy(moved)
    changed['rules'][0]['effects'].append(['say', 'different gameplay'])
    incompatible = SimpleNamespace(**{**vars(newer), 'profile': changed})
    rejected = StorySession(incompatible, player_id='one', session_id='test', provisional=True)
    before = rejected.snapshot()
    with pytest.raises(ValueError, match='native model mismatch'):
        rejected.restore(saved, previous_product=product)
    assert rejected.snapshot() == before
    with pytest.raises(ValueError, match='native model mismatch'):
        migrated.restore(saved, previous_product=rebuilt)

    # Live hosts prepare first, confirm physical mutations, and commit exactly
    # once. A failed physical transaction must not consume a coin or award a Card.
    staged = StorySession(product, player_id='one', session_id='live', provisional=True)
    original = staged.snapshot()
    prepared = staged.prepare_action('purchasing', noun='prize')
    assert staged.snapshot() == original
    assert prepared['transition']['inventory_count_changes'] == bought['inventory_count_changes']
    assert prepared['candidate_snapshot']['score'] == 2
    with pytest.raises(RuntimeError, match='awaiting commit or abort'):
        staged.command('purchase prize')
    with pytest.raises(RuntimeError, match='awaiting commit or abort'):
        staged.restore(original)
    with pytest.raises(ValueError, match='Unknown prepared'):
        staged.commit_action('invalid')
    assert staged.abort_action(prepared['token']) == staged.view()
    assert staged.snapshot() == original
    with pytest.raises(ValueError, match='Unknown prepared'):
        staged.commit_action(prepared['token'])
    with pytest.raises(ValueError, match='Unknown entity'):
        staged.prepare_action('purchasing', noun='missing')
    assert staged.snapshot() == original
    prepared = staged.prepare_action('purchasing', noun='prize')
    token = prepared['token']
    prepared['candidate_snapshot']['native']['state']['score'] = 999
    prepared['transition']['new_cards'].clear()
    committed = staged.commit_action(token)
    assert committed['score'] == 2 and committed['new_cards'] == bought['new_cards']
    assert staged.snapshot()['score'] == 2
    with pytest.raises(ValueError, match='Unknown prepared'):
        staged.commit_action(token)
    repeated = staged.prepare_action('purchasing', noun='prize')
    assert not repeated['transition']['inventory_count_changes']
    assert not repeated['transition']['new_cards']
    staged.abort_action(repeated['token'])

    unique = SimpleNamespace(profile=achievement, receipt=product.receipt,
                             story_id='STORY-Unique', identity='unique-test', project=None)
    uncounted = StorySession(unique, player_id='one', session_id='live', provisional=True)
    plan = uncounted.prepare_action('giving', noun='token', second='seller')
    assert plan['transition']['inventory_count_changes'] == [
        {'entity_id':'prize','before':0,'after':1}, {'entity_id':'token','before':1,'after':0}]
    assert not uncounted.view()['won'] and 'inventory_counts' not in uncounted.view()
    assert uncounted.commit_action(plan['token'])['won']


def test_person_place_thing_achievement_contract():
    from types import SimpleNamespace
    from cf.ifserver.engine.native_game import compile_native_profile
    from cf.ifserver.engine.story_session import StorySession

    source = """"Discovery Fixture" by CinterForge
Use scoring.
The maximum score is 3.
A room has a text called location-key.
A person has a text called character-key.
A thing has a text called thing-key.
An object can be credited or uncredited. An object is usually uncredited.
Flatland is a room.
The location-key of Flatland is "outside".
The Hall is a room.
The location-key of the Hall is "hall".
The Hall is inside from Flatland.
Hall-entering is an action applying to nothing.
Understand "enter hall" as hall-entering.
Carry out hall-entering:
    try going inside.
The player is in Flatland.
The Guide is a person in the Hall.
The character-key of the Guide is "guide".
The token is a thing in the Hall.
The thing-key of the token is "token".
Meeting is an action applying to one visible thing.
Understand "meet [someone]" as meeting.
Carry out meeting the Guide:
    if the Guide is uncredited:
        now the Guide is credited;
        increase the score by 1.
After going to the Hall:
    if the Hall is uncredited:
        now the Hall is credited;
        increase the score by 1;
    continue the action.
Every turn:
    if the player carries the token and the token is uncredited:
        now the token is credited;
        increase the score by 1.
"""
    profile = compile_native_profile(source)
    assert not profile['diagnostics'], profile['diagnostics']
    product = SimpleNamespace(profile=profile, receipt={'compiler_world': {'identity_resolved': True}},
                              story_id='STORY-Discovery', identity='fixture', project=None)
    session = StorySession(product, player_id='one', session_id='test', provisional=True)
    assert session.view()['score'] == 0
    assert session.prepare_place_entry('outside') is None
    for direction in ('north', 'south', 'east', 'west'):
        assert session.command(direction)['score'] == 0
        assert session.view()['room'] == 'outside'
    assert session.command('enter hall')['score'] == 1
    session = StorySession(product, player_id='one', session_id='test', provisional=True)
    with pytest.raises(ValueError, match='Unknown Story Place'):
        session.prepare_place_entry('guide')
    plan = session.prepare_place_entry('hall')
    assert session.view()['room'] == 'outside'
    assert plan['transition']['new_cards'] == [
        {'story_id': 'STORY-Discovery', 'category': 'places', 'entity_id': 'hall'}]
    session.abort_action(plan['token'])
    assert session.view()['score'] == 0
    plan = session.prepare_place_entry('hall')
    assert session.commit_action(plan['token'])['score'] == 1
    assert session.prepare_place_entry('hall') is None
    plan = session.prepare_place_entry('outside')
    session.commit_action(plan['token'])
    plan = session.prepare_place_entry('hall')
    assert session.commit_action(plan['token'])['new_cards'] == []
    assert session.command('meet guide')['new_cards'][0]['category'] == 'people'
    assert session.command('meet guide')['new_cards'] == []
    assert session.command('take token')['new_cards'][0]['category'] == 'things'
    assert session.command('drop token')['new_cards'] == []
    assert session.command('take token')['new_cards'] == []
    assert session.view()['score'] == 3
    assert {(c['category'], c['entity_id']) for c in session.view()['earned_cards']} == {
        ('people', 'guide'), ('places', 'hall'), ('places', 'outside'), ('things', 'token')}
    restored = StorySession(product, player_id='one', session_id='test', provisional=True)
    assert restored.restore(session.snapshot()) == session.view()
    other = StorySession(product, player_id='two', session_id='test', provisional=True)
    assert other.view()['score'] == 0 and other.view()['earned_cards'] == []

    # Discovery does not require credit, scoring, or possession. Neither
    # invisible targets nor aborted preparations may earn an identity.
    assert not other.command('examine guide')['result']['accepted']
    assert other.view()['earned_cards'] == []
    initial = other.prepare_room_visit()
    assert initial['transition']['new_cards'] == [
        {'story_id': 'STORY-Discovery', 'category': 'places', 'entity_id': 'outside'}]
    other.abort_action(initial['token'])
    assert other.view()['earned_cards'] == []
    initial = other.prepare_room_visit()
    assert other.commit_action(initial['token'])['score'] == 0
    repeated = other.prepare_room_visit()
    assert repeated['transition']['new_cards'] == []
    other.commit_action(repeated['token'])
    other.command('enter hall')
    plan = other.prepare_command('examine guide')
    assert plan['transition']['new_cards'] == [
        {'story_id': 'STORY-Discovery', 'category': 'people', 'entity_id': 'guide'}]
    other.abort_action(plan['token'])
    assert not any(c['entity_id'] == 'guide' for c in other.view()['earned_cards'])
    guide = other.command('examine guide')
    assert guide['score'] == 1 and guide['new_cards'] == plan['transition']['new_cards']
    token = other.command('examine token')
    assert token['score'] == 1 and token['new_cards'][0]['entity_id'] == 'token'
    assert 'token' not in token['inventory']
    assert other.command('meet guide')['new_cards'] == []
    assert other.command('take token')['new_cards'] == []
    assert other.view()['score'] == 3

    # Trusted legacy snapshots retain their original earned identities. New
    # observations can add discoveries; restoring itself never awards more.
    old = session.snapshot()
    old['earned_cards'] = [c for c in old['earned_cards'] if c['entity_id'] != 'outside']
    restored.restore(old)
    assert restored.snapshot() == old
    plan = restored.prepare_place_entry('outside')
    assert plan['transition']['new_cards'][0]['entity_id'] == 'outside'
    restored.commit_action(plan['token'])
    assert restored.view()['score'] == 3


def test_inform7_build_candidate_is_fresh_shared_and_nonproduction(tmp_path, monkeypatch):
    import hashlib
    import json
    import struct
    from cf.ifserver.maintenance import update_data as u
    from cf.ifserver.engine import native_game
    from cf.ifserver.data.world_data import story_alias

    projects = tmp_path / 'Builds/InteractiveFiction/Projects'
    project = projects / 'STORY-Lobby'
    source = project / 'Source/Lobby.inform/Source/story.ni'
    source.parent.mkdir(parents=True)
    source.write_text('''"Lobby" by CinterForge
Use scoring.
A room has a text called location-key.
The Lobby is a room.
The location-key of the Lobby is "lobby".
The player is in the Lobby.
The maximum score is 1.
Completing is an action applying to nothing.
Understand "finish" as completing.
Carry out completing:
	increase the score by 1;
	end the story finally saying "Done!".
''')
    old = project / 'Story/old.z8'
    old.parent.mkdir(); old.write_bytes(b'prior accepted output')
    data = project / 'Data'; data.mkdir()
    overlay = data / 'map.json'
    overlay.write_text(json.dumps({'rooms':{'legacy:4':{'name':'Lobby','location_id':'lobby','localXYZ':[1,2,3]}}}))
    legacy = projects / 'STORY-Legacy/Source'; legacy.mkdir(parents=True)
    (legacy / 'legacy.inf').write_text('Legacy source')
    before = {p:p.read_bytes() for p in (source, old, overlay)}
    compiler = tmp_path / 'inform7'; compiler.write_bytes(b'fixture compiler')
    internal = tmp_path / 'Internal'; internal.mkdir()
    backend = tmp_path / 'inform6'; backend.write_bytes(b'fixture backend')
    monkeypatch.setattr(u, '_official_inform_installation', lambda: {'ni':compiler,'internal':internal,'inform6':backend,'root':tmp_path})
    # Structural-only fixture: never claim this is a playable compiled story.
    glulx = bytearray(256)
    struct.pack_into('>4s8I', glulx, 0, b'Glul', 0x00030103, 256, 256, 512, 256, 36, 0, 0)
    struct.pack_into('>I', glulx, 32, sum(w[0] for w in struct.iter_unpack('>I', glulx)) & 0xffffffff)
    intermediate = tmp_path / 'Builds/InteractiveFiction/Intermediates'
    monkeypatch.setattr(u, 'if_intermediates_root', lambda _: intermediate)
    monkeypatch.setattr(u, '_installed_agatha_projects_root', lambda: projects)
    calls = []
    def translate(command, **kwargs):
        import subprocess
        calls.append(command)
        if command[0] == str(backend):
            assert '-G' in command
            assert Path(command[-2]) == Path(calls[-2][calls[-2].index('-project')+1]) / 'Build/auto.inf'
            assert Path(command[-2]).read_text() == 'fixture generated source'
            Path(command[-1]).write_bytes(glulx)
            return subprocess.CompletedProcess(command, 0, stdout="")
        target = Path(command[command.index('-project')+1])
        assert (target/'Source/story.ni').read_bytes() == source.read_bytes()
        (target/'Build/auto.inf').write_text('fixture generated source')
        (target/'Index').mkdir()
        (target/'Index/World.html').write_text('''<p class="tightin1">room &gt; <b>Lobby</b></p>
<p class="hangingin1">location-key: <span class="indexdullblue">"lobby"</span></p>''')
        return subprocess.CompletedProcess(command, 0, stdout="")
    monkeypatch.setattr(u, 'run_process', translate)
    real_native_game = native_game.NativeGame
    monkeypatch.setattr(native_game, 'NativeGame', lambda *a, **k: pytest.fail('No gameplay execution in Build'))
    monkeypatch.setattr(u, 'load_rows', lambda _: ([], {}, []))
    monkeypatch.setattr(u, 'merge_registered_local_stories', lambda _, rows, **kw: rows)
    monkeypatch.setattr(u, 'validate_zmachine', lambda *a: pytest.fail('legacy binary validation must not run'))
    alias = story_alias(project.name, 'Lobby')
    u.build_source_candidates(tmp_path, target_alias=alias)
    root = intermediate / 'SourceStoryCandidates' / project.name
    candidates = list(root.iterdir())
    assert len(candidates) == 1 and len(calls) == 2
    assert '-E2SD' in calls[1] and '-wE2SD' not in calls[1]
    assert list((intermediate/'SourceStoryCompilerLogs'/project.name).glob('*.log'))
    candidate = candidates[0]
    receipt = json.loads((candidate/'candidate.json').read_bytes())
    assert candidate.name == hashlib.sha256((candidate/'candidate.json').read_bytes()).hexdigest()
    assert not receipt['production_certified'] and not receipt['execution_tested']
    assert receipt['native_profile_supported'] and receipt['compiler_world']['fresh_translation']
    assert (candidate/'reference.ulx').read_bytes() == glulx
    assert receipt['glulx_reference']['mode'] == 'debug'
    assert receipt['glulx_reference']['checksum_ok']
    assert receipt['glulx_reference']['source_sha256'] == receipt['source_sha256']
    assert receipt['glulx_reference']['compiler_sha256'] == hashlib.sha256(backend.read_bytes()).hexdigest()
    assert receipt['glulx_reference']['sha256'] == receipt['files']['reference.ulx']
    for name, digest in receipt['files'].items():
        assert hashlib.sha256((candidate/name).read_bytes()).hexdigest() == digest
    semantic = json.loads((candidate/'semantic.json').read_bytes())
    profile = json.loads((candidate/'native_game.json').read_bytes())
    comparison = json.loads((candidate/'reconciliation.json').read_bytes())
    assert semantic['source_sha256'] == profile['source_sha256'] == comparison['source_sha256']
    assert semantic['entities'][0]['compiler']['key'] == 'lobby'
    assert comparison['nodes'][0]['source']['compiler']['key'] == 'lobby'
    assert comparison['nodes'][0]['status'] == 'matched'
    website = (candidate/'website.html').read_text()
    assert 'Lobby' in website and 'Private authoring preview' in website
    assert 'website.css' in receipt['files'] and 'website.html' in receipt['files']
    from cf.ifserver.engine.story_bindings import generated_semantics
    for name, value in generated_semantics(profile).items():
        assert name in receipt['files'] and json.loads((candidate/name).read_bytes()) == value
    assert 'class="cf-site-section" hidden' in website and 'data-directory-search' in website
    from cf.ifserver.engine.visualization import source_story_website_preview
    (data/'website.json').write_text(json.dumps({'title':'<Lobby>', 'labels':{'people':'Visitors'}, 'visibility':{'rules':False}}))
    theme = data/'WebsiteTheme'; theme.mkdir()
    (theme/'style.css').write_text('body{color:navy}')
    themed = source_story_website_preview(project, semantic, profile)
    assert b'&lt;Lobby&gt;' in themed['website.html'] and b'<Lobby>' not in themed['website.html']
    assert b'Visitors' in themed['website.html'] and b'id="rules"' not in themed['website.html']
    assert themed['website.css'].startswith(b'body{color:navy}')
    from cf.ifserver.engine.visualization import build_source_story_site
    from PIL import Image
    site_result = build_source_story_site(project, semantic, profile)
    site = project / 'Site'
    assert site_result['counts']['places'] == 1
    assert (site/'places/lobby.html').is_file()
    assert (site/'map.html').is_file() and (site/'portfolio.html').is_file()
    assert 'Map' in (site/'index.html').read_text() and 'Portfolio' in (site/'index.html').read_text()
    assert json.loads((site/'portfolio.json').read_text()) == {'photos': []}
    assert json.loads((site/'map.json').read_text())['logical'][0]['xyz'] == [1, 2, 3]
    assert json.loads((site/'map.json').read_text())['logical'][0]['page'] == 'places/lobby.html'
    assert '&lt;Lobby&gt;' in (site/'index.html').read_text()
    assert 'Visitors' in (site/'index.html').read_text()
    assert 'Private authoring preview' not in (site/'index.html').read_text()
    assert len((site/'places/lobby.html').read_text().splitlines()) > 10
    assert Image.open(site/'media/preview.png').size == (1200, 630)
    assert 'color:navy' in (site/'media/theme/style.css').read_text()
    assert old.read_bytes() == before[old]
    (site/'obsolete.html').write_text('prior generated output')
    # Finder may recreate metadata in the retired Site during recursive cleanup.
    # Reproduce the reported ENOTEMPTY once and ensure publication still passes.
    import errno
    import shutil
    real_rmtree = shutil.rmtree
    attempts = []
    scratch_root = project/'Source/Intermediates/SiteBuild'
    def racing_rmtree(path, *args, **kwargs):
        path = Path(path)
        if path.parent == scratch_root:
            attempts.append(path)
            if len(attempts) == 1:
                assert (path/'previous-Site/obsolete.html').is_file()
                (path/'previous-Site/.DS_Store').write_bytes(b'Finder metadata')
                raise OSError(errno.ENOTEMPTY, 'Directory not empty', str(path))
        return real_rmtree(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(shutil, 'rmtree', racing_rmtree)
        build_source_story_site(project, semantic, profile)
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert not (site/'obsolete.html').exists()
    assert not list(scratch_root.iterdir())
    assert not list(project.glob('.Site-build-*'))
    (data/'website.json').unlink(); (theme/'style.css').unlink(); theme.rmdir()
    from cf.ifserver.data.project_source import inspect_inform7_map
    from cf.ifserver.engine import build_layout
    monkeypatch.setattr(build_layout, 'if_intermediates_root', lambda _: intermediate)
    current = inspect_inform7_map(project)
    assert current['compiler_world']['fresh_translation']
    assert current['nodes'][0]['source']['compiler']['key'] == 'lobby'
    assert 'matching Build' in current['build_evidence']
    assert not (intermediate/'SourceStoryCandidates/STORY-Legacy').exists()
    assert before == {p:p.read_bytes() for p in before}
    (candidate/'.DS_Store').write_bytes(b'ignored metadata')
    assert u.prepare_inform7_build_candidate(tmp_path,project) == candidate
    # Changes to the physical overlay yield a different candidate, preserving the old one.
    overlay.write_text(json.dumps({'rooms':{}}))
    assert inspect_inform7_map(project)['nodes'][0]['status'] == 'unplaced'
    original_source = source.read_bytes()
    source.write_bytes(original_source + b'\n[Changed source.]\n')
    assert 'compiler_world' not in inspect_inform7_map(project)
    source.write_bytes(original_source)
    newer = u.prepare_inform7_build_candidate(tmp_path,project)
    assert newer != candidate and (candidate/'candidate.json').is_file()
    assert json.loads((newer/'reconciliation.json').read_bytes())['nodes'][0]['status'] == 'unplaced'
    (newer/'semantic.json').write_text('corrupt')
    with pytest.raises(RuntimeError, match='semantic integrity mismatch'):
        inspect_inform7_map(project)
    with pytest.raises(RuntimeError, match='integrity mismatch'):
        u.prepare_inform7_build_candidate(tmp_path,project)
    # A real translated story may have unkeyed objects (e.g. older CraftU
    # workstations). Retain the unresolved entities in the semantic candidate,
    # but never serialize None as a native identity or accept execution.
    source.write_bytes(original_source + b'\nThe Desk is a thing in the Lobby.\nThe Chair is a thing in the Lobby.\n')
    incomplete = u.prepare_inform7_build_candidate(tmp_path,project)
    incomplete_receipt = json.loads((incomplete/'candidate.json').read_bytes())
    incomplete_model = json.loads((incomplete/'native_game.json').read_bytes())
    incomplete_semantic = json.loads((incomplete/'semantic.json').read_bytes())
    assert not incomplete_receipt['native_profile_supported']
    assert incomplete_model['parents'] == {'@player':'lobby'}
    assert {e['name'] for e in incomplete_semantic['entities'] if e['key'] is None} == {'Desk','Chair'}
    assert sum(d['code']=='unresolved-native-placement' for d in incomplete_model['diagnostics']) == 2
    assert incomplete_receipt['files']['native_game.json'] == hashlib.sha256((incomplete/'native_game.json').read_bytes()).hexdigest()
    # An incomplete native model remains a valid compiled reference product.
    from cf.ifserver.data.project_source import verified_source_candidate, verify_source_story_product
    assert verified_source_candidate(project, incomplete) == incomplete_receipt
    assert verify_source_story_product(incomplete, identity=incomplete.name, project=project) == incomplete_receipt
    retained = set(root.iterdir())
    def bad_backend(command, **kwargs):
        import subprocess
        if command[0] == str(backend):
            Path(command[-1]).write_bytes(b'bad')
            return subprocess.CompletedProcess(command, 0, stdout='')
        return translate(command, **kwargs)
    monkeypatch.setattr(u, 'run_process', bad_backend)
    with pytest.raises(RuntimeError, match='Glulx validation failed'):
        u.prepare_inform7_build_candidate(tmp_path,project)
    assert set(root.iterdir()) == retained
    import subprocess
    monkeypatch.setattr(u, 'run_process', lambda command, **kwargs: subprocess.CompletedProcess(command, 0, stdout=''))
    with pytest.raises(RuntimeError, match='no Build/auto.inf'):
        u.prepare_inform7_build_candidate(tmp_path,project)
    assert old.read_bytes() == before[old]
    # Aggregate candidate generation now has a separate Test handoff. It must
    # not enter the legacy catalog, modify Story/Play, or run a VM during Build.
    source.write_bytes(original_source)
    overlay.write_bytes(before[overlay])
    monkeypatch.setattr(u, 'run_process', translate)
    u.build_source_candidates(tmp_path)
    selection = json.loads((intermediate/'SourceStorySelection.json').read_text())
    assert selection['candidates'] == {project.name: candidate.name}
    assert old.read_bytes() == before[old]
    assert not (project/'Play').exists()
    monkeypatch.setattr(native_game, 'NativeGame', real_native_game)
    from cf.runtime import if_runtime
    from cf.ifserver.maintenance.install import glulxe_wasm_install
    shared=i.root()/'Glulxe/Runtime'/glulxe_wasm_install.VERSION
    real_verifier=glulxe_wasm_install.verify_local_runtime
    monkeypatch.setattr(glulxe_wasm_install, 'verify_local_runtime', lambda root: {})
    submitted = []
    class FixtureReference:
        startup_output = 'Lobby'
        def __init__(self, path, engine_root):
            assert path == candidate/'reference.ulx'
        def submit(self, command):
            submitted.append(command)
            return {'output':'Lobby\nDone!', 'ready':True, 'finished':False}
        def close(self):
            submitted.append('closed')
    # This fixture checks orchestration only: it is not actual Inform parity.
    monkeypatch.setattr(if_runtime, 'GlulxeHeadless', FixtureReference)
    reports = u.test_source_candidates(tmp_path)
    report = reports[project.name]
    assert submitted == ['finish', 'closed']
    assert report['native_solution']['score'] == 1
    assert report['reference_victory_message'] == 'Done!'
    assert not report['production_certified']
    path = intermediate/'SourceStoryTests'/project.name/candidate.name/'replay.json'
    assert json.loads(path.read_bytes()) == report
    assert not receipt['execution_tested']  # immutable Build receipt
    (candidate/'reference.ulx').write_bytes(b'corrupt')
    with pytest.raises(RuntimeError, match='reference.ulx integrity mismatch'):
        u.test_source_candidates(tmp_path)
    (candidate/'reference.ulx').write_bytes(glulx)
    source.write_bytes(original_source + b'\n[Changed source.]\n')
    with pytest.raises(RuntimeError, match='Stale or mismatched'):
        u.test_source_candidates(tmp_path)
    source.write_bytes(original_source)
    class WrongReference(FixtureReference):
        def submit(self, command):
            return {'output':'No victory', 'ready':True, 'finished':False}
    monkeypatch.setattr(if_runtime, 'GlulxeHeadless', WrongReference)
    with pytest.raises(RuntimeError, match='did not show the native victory message'):
        u.test_source_candidates(tmp_path)
    assert old.read_bytes() == before[old]

    # Exercise actual production routing (only unavailable compiler and card
    # dependency are fixtures), actual pack assembly, distribution and Stage.
    import shutil, sys, types
    from cf.io import CinterIO
    from cf.ifserver.data import project_paths
    from cf.build_cinterforge.interactiveFiction import (
        stage_if_story_products as stage, build_if_packs as packs,
        build_if_story_pack_bundle as distribution, if_build_layout as layout,
        terminal_play,
    )
    from cf.ifserver.engine.build_layout import if_browser_code_root
    monkeypatch.setattr(u, 'builds_root', lambda _: tmp_path/'Builds')
    monkeypatch.setattr(CinterIO, 'cinterforgeBuildsRootPath', lambda *a: tmp_path/'Builds')
    monkeypatch.setattr(layout, 'cinterforgeBuildsRootPath', lambda *a: tmp_path/'Builds')
    monkeypatch.setattr(stage, 'cinterforgeBuildsRootPath', lambda *a: tmp_path/'Builds')
    original_story_root = project_paths.story_root
    monkeypatch.setattr(project_paths, 'story_root', lambda: projects)
    # lifecycle imports the canonical resolver directly. Bind its test input
    # too, otherwise aggregate Stage checks the real user's Projects instead.
    monkeypatch.setattr(i, 'story_root', lambda: projects)
    monkeypatch.setattr(stage, '_registry', lambda *a: [])
    monkeypatch.setattr(packs, '_registry', lambda *a: [])
    monkeypatch.setenv('CINTERFORGE_IF_OFFLINE', '1')
    monkeypatch.setenv('CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL', 'https://example.invalid/assets')
    graphviz = tmp_path/'Graphviz'; (graphviz/'Web').mkdir(parents=True)
    (graphviz/'Web/package.json').write_text('{}'); (graphviz/'Web/viz.js').write_text('// fixture')
    (graphviz/'graphviz_wasm.json').write_text('{}')
    monkeypatch.setattr(u, 'graphviz_root', lambda _: graphviz)
    card_module = types.ModuleType('cf.io.CinterUCI')
    class FixtureUCI:
        def __init__(self, _): pass
        def initialize_from_generated_card(self, *a): pass
        def getCardUCIString(self): return 'fixture-card'
    card_module.UCI=FixtureUCI
    card_module.writeEXIF=lambda *a: None
    monkeypatch.setitem(sys.modules, 'cf.io.CinterUCI', card_module)
    # The production catalog's source path must not validate a legacy runtime.
    monkeypatch.setattr(u, 'validate_zmachine', lambda *a: pytest.fail('source story entered legacy VM'))
    monkeypatch.setattr(u, 'preflight_toolchain', lambda *a: pytest.fail('source-only build entered legacy preflight'))
    u.build(tmp_path, tmp_path/'unused.csv', target_alias=alias)
    catalog_path=layout.product_staging_root(tmp_path)/'interactive_fiction.json'
    catalog=json.loads(catalog_path.read_bytes())
    row=catalog['items'][0]
    assert row['story_id']==project.name and row['runtime_format']=='.ulx' and row['source_candidate']==candidate.name
    assert (catalog_path.parent/row['runtime_payload']).read_bytes()==glulx
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(tmp_path/'Builds/Assets'))
    stage.stage(tmp_path, alias)
    assert (project/'Site/index.html').is_file()
    assert (project/'Site/site-manifest.json').is_file()
    assert json.loads((project/'Source/Intermediates/Validation'/candidate.name/'replay.json').read_bytes())==report
    assert old.read_bytes() == before[old]
    assert (project/'Source/Intermediates/reference.ulx').read_bytes()==glulx
    assert (project/'Source/Intermediates/semantic.json').read_bytes()==(candidate/'semantic.json').read_bytes()
    # Use the real pinned upstream runtime if acquired (as in maintainer Setup).
    # Structural packaging coverage must remain runnable on a clean test host.
    runtime=tmp_path/'Builds/InteractiveFiction/Glulxe/Runtime'/glulxe_wasm_install.VERSION
    if shared.is_dir():
        shutil.copytree(shared,runtime)
        monkeypatch.setattr(glulxe_wasm_install,'verify_local_runtime',real_verifier)
    else:
        runtime.mkdir(parents=True)
        (runtime/'glulxe.js').write_text('async function Module(){}; export default Module;')
        (runtime/'glulxe.wasm').write_bytes(b'\x00asm\x01\x00\x00\x00')
        (runtime/'LICENSE').write_text('fixture license')
        monkeypatch.setattr(glulxe_wasm_install,'verify_local_runtime',lambda root: {name:root/name for name in glulxe_wasm_install.RUNTIME_SHA256})
    # A scratch tree retained after a persistent filesystem error must not leak
    # into the sealed Game or its embedded Site copy.
    retained = project/'Source/Intermediates/SiteBuild/Site-build-retained'
    retained.mkdir(parents=True, exist_ok=True)
    (retained/'scratch.txt').write_text('not part of Game')
    (retained/'.DS_Store').write_bytes(b'Finder metadata')
    packs.build(tmp_path, alias)
    assert not (project/'Game/Story/SiteBuild').exists()
    assert not (project/'Site/Game/Story/SiteBuild').exists()
    assert list(retained.parent.iterdir()) == [retained]
    assert not list(project.glob('.Site-build-*'))
    assert not list((project/'Site').glob('_cf_*'))
    terminal_play.validate(project/'Game',project.name)
    terminal_play.validate(project/'Site/Game',project.name)
    assert (project/'Site/Game/manifest.json').read_bytes()==(project/'Game/manifest.json').read_bytes()
    assert 'src="Game/index.html"' in (project/'Site/play.html').read_text()
    assert json.loads((project/'Site/site-manifest.json').read_text())['game_entry']=='Game/index.html'
    assert json.loads((project/'Game/manifest.json').read_bytes())['source_candidate']==candidate.name
    assert (project/'Game/Story/reference.ulx').read_bytes()==glulx
    assert (project/'Game/Story/native_game.json').read_bytes()==(candidate/'native_game.json').read_bytes()
    assert not (project/'Game/Story/Validation').exists()
    # The same existing production candidate -> Stage -> Game pipeline must
    # publish into the exact selected external project, even with another
    # copy of its ID in the ordinary developer Projects root. The compiler
    # and VM remain the structural fixtures declared above.
    selected = tmp_path / 'User Selected Projects' / project.name
    shutil.copytree(project/'Source', selected/'Source', ignore=shutil.ignore_patterns('Intermediates'))
    shutil.copytree(project/'Data', selected/'Data')
    original_game = (project/'Game/manifest.json').read_bytes()
    with monkeypatch.context() as scoped:
        scoped.setenv('CINTERFORGE_IF_BUILD_PROJECT', str(selected))
        scoped.setattr(project_paths, 'story_root', original_story_root)
        scoped.setattr(u, '_installed_agatha_projects_root', original_story_root)
        u.build(tmp_path, tmp_path/'unused.csv', target_alias=alias)
        stage.stage(tmp_path, selected.name)
        packs.build(tmp_path, selected.name)
        terminal_play.validate(selected/'Game', selected.name)
        terminal_play.validate(selected/'Site/Game', selected.name)
        assert (selected/'Source/Intermediates/reference.ulx').read_bytes() == glulx
        assert (selected/'Game/Story/reference.ulx').read_bytes() == glulx
        assert (selected/'Site/index.html').is_file()
        assert (project/'Game/manifest.json').read_bytes() == original_game
        assert (selected/source.relative_to(project)).read_bytes() == source.read_bytes()
        # Exercise the same Play shell with an installed-style engine and no
        # dependency on the mutable developer engine cache.
        installed_bundle = tmp_path/'Installed RuntimeEnv/python/iftoolchain'
        shutil.copytree(runtime, installed_bundle/'Tools/Glulxe')
        with monkeypatch.context() as installed:
            installed.setenv('CINTERFORGE_IF_TOOLCHAIN_ROOT', str(installed_bundle))
            installed.setattr(CinterIO, 'cinterforgeBuildsRootPath', lambda *a: tmp_path/'CinterForge')
            ifp = if_browser_code_root(tmp_path)/'IFPlayer'
            installed_shell = tmp_path/'installed-play-shell'
            selected_row = json.loads(catalog_path.read_bytes())['items'][0]
            terminal_play.create_shell(installed_shell, ifp, catalog_path.parent/'Products'/selected.name,
                                       selected/'Source/Intermediates', selected_row)
            assert (installed_shell/'index.html').is_file()
            assert (installed_shell/'Runtime/Libs/Glulxe/glulxe.wasm').read_bytes() == (runtime/'glulxe.wasm').read_bytes()
            assert not (tmp_path/'CinterForge').exists()
    # Explicit publication mirrors the generated Site, independent of native
    # gameplay acceptance, and cannot touch any legacy Game/WorldData prefix.
    from cf.build_cinterforge.interactiveFiction import publish_if_story_game as publisher
    from cf.build_cinterforge.publishing import cloudflare_r2_sync as r2
    from cf.build_cinterforge.publishing import content_catalog as content
    prefix=f'interactive-fiction/sites/beta/{project.name}'
    legacy=f'interactive-fiction/games/{project.name}/WorldData/keep.json'
    release=f'interactive-fiction/sites/{project.name}/index.html'
    remote={legacy:b'world', release:b'release', prefix+'/stale.html':b'stale', prefix+'/index.html':b'x'*(project/'Site/index.html').stat().st_size}
    def list_remote(cfg, key):
        return {name[len(key)+1:]:{'key':name,'size':len(data),'etag':'multipart-2'} for name,data in remote.items() if name.startswith(key+'/')}
    def put_file(cfg,key,path,**kwargs): remote[key]=path.read_bytes()
    def request(cfg,method,key='',body=b'',headers=None,**kwargs):
        assert cfg['bucket']=='cinterforge'
        if method=='GET':
            if key not in remote: raise RuntimeError('R2 GET failed: HTTP 404: missing')
            return 200, {'ETag':'"fixture"'},remote[key]
        assert method=='PUT'
        if key.endswith('/catalog.json'):
            assert headers.get('If-Match' if key in remote else 'If-None-Match')==('"fixture"' if key in remote else '*')
        remote[key]=body
        return 200,{},b''
    monkeypatch.setattr(r2,'_load_config',lambda *a,**kw: {'bucket':kw['required_bucket'],'endpoint_url':'https://example.invalid','object_prefix':'cinterforge'})
    monkeypatch.setattr(r2,'_list_remote',list_remote)
    monkeypatch.setattr(r2,'_put_file',put_file)
    monkeypatch.setattr(r2,'_delete',lambda cfg,key: remote.pop(key))
    monkeypatch.setattr(r2,'_request',request)
    monkeypatch.delenv('CINTERFORGE_SETUP_DISABLE_UPLOADS',raising=False)
    (project/'Site/.DS_Store').write_bytes(b'Finder')
    assert publisher.publish(project,channel='beta')==f'https://cinterforge.ucreg.io/{prefix}/index.html'
    expected={f'{prefix}/{rel}':(project/'Site'/rel).read_bytes() for rel in publisher._inventory(project/'Site')}
    catalog_key='interactive-fiction/sites/beta/catalog.json'
    assert json.loads(remote[catalog_key])['games'][project.name]['site']=='/'+prefix+'/index.html'
    assert b'/cinterforge/assets/beta/' in remote['beta/index.html']
    assert b'/CinterForgeCraftMaster/Worlds/beta/catalog.json' in remote['beta/index.html']
    assert remote=={legacy:b'world',release:b'release',**expected,catalog_key:remote[catalog_key],'beta/index.html':remote['beta/index.html']}
    committed=dict(remote)
    assert not (project/'Site/.cinterforge_sync_hashes.json').exists()
    (project/'Site/secret.rive').write_text('private dialogue')
    with pytest.raises(RuntimeError,match='Private or scratch'):
        publisher.publish(project,channel='beta')
    assert remote==committed
    (project/'Site/secret.rive').unlink()
    publisher.unpublish(project,channel='beta')
    assert json.loads(remote[catalog_key])['games']=={}
    assert not any(key.startswith(prefix+'/') for key in remote)
    assert remote[legacy]==b'world' and remote[release]==b'release'
    # A changed authored source cannot publish the previous generated Site.
    source.write_bytes(original_source+b'\n[Changed source.]\n')
    committed = dict(remote)
    with pytest.raises(RuntimeError, match='Stale or mismatched'):
        publisher.publish(project, channel='beta')
    assert remote == committed
    source.write_bytes(original_source)
    assert publisher.publish(project,channel='beta')==f'https://cinterforge.ucreg.io/{prefix}/index.html'
    assert content.destination('internal')['bucket']=='cdn-assets-dev'
    assert content.destination('release')['root']=='index.html'
    assert content.destination('beta')['root']=='beta/index.html'
    assert content.destination('release')['games'] != content.destination('beta')['games']
    (project/'Site/.DS_Store').unlink()
    assert source.read_bytes()==before[source] and overlay.read_bytes()==before[overlay]
    bundle=tmp_path/'Builds/InteractiveFiction/ToolBundles/InteractiveFictionStoryPacks'
    starter=if_browser_code_root()/'IFPlayer'
    distribution.build(projects,starter,bundle,catalog_path)
    monkeypatch.setattr(i,'root',lambda:projects.parent)
    i.stage(lambda _:None)
    restored=tmp_path/'Restored'
    distribution.install(bundle,restored,starter)
    terminal_play.validate(restored/project.name/'Game',project.name)
    assert (restored/project.name/'Source/Intermediates/reference.ulx').read_bytes()==glulx
    assert (restored/project.name/'Site/index.html').is_file()
    assert not (restored/project.name/'Source/Intermediates/SiteBuild').exists()
    source.write_bytes(original_source+b'\n[Changed source.]\n')
    with pytest.raises(RuntimeError,match='Stale or mismatched'):
        i.stage(lambda _:None)
    source.write_bytes(original_source)
    (project/'Game/Story/reference.ulx').write_bytes(b'corrupt')
    with pytest.raises(RuntimeError,match='reference.ulx integrity mismatch'):
        i.stage(lambda _:None)

    # Run the same production path with an incomplete native profile and a
    # valid authored Glulx walkthrough. Compiler and VM remain fixtures.
    source.write_bytes(original_source + b'\nThe Desk is a thing in the Lobby.\nThe Chair is a thing in the Lobby.\n')
    (data/'walkthrough.json').write_text(json.dumps(['finish']))
    (data/'validation.json').write_text(json.dumps({
        'schema':'cinterforge.if.authored-solution.v1', 'source':'Data/walkthrough.json',
        'expected_commands':1, 'expected_score':1, 'random_seed':1,
        'completion_markers':['Done!'],
    }))
    u.build(tmp_path, tmp_path/'unused.csv', target_alias=alias)
    catalog=json.loads(catalog_path.read_bytes())
    unsupported_id=catalog['items'][0]['source_candidate']
    unsupported=root/unsupported_id
    unsupported_receipt=verified_source_candidate(project,unsupported)
    assert not unsupported_receipt['native_profile_supported']
    stage.stage(tmp_path,alias)
    packs.build(tmp_path,alias)
    terminal_play.validate(project/'Game',project.name)
    terminal_play.validate(project/'Site/Game',project.name)
    distribution.build(projects,starter,bundle,catalog_path)
    i.stage(lambda _:None)
    class AuthoredReference:
        startup_output='Lobby'
        def __init__(self,path,engine_root,random_seed):
            assert path==unsupported/'reference.ulx' and random_seed==1
        def submit(self,command):
            assert command=='finish'
            return {'output':'Done! You scored 1 out of 1.','ready':True,'finished':True}
        def close(self): pass
    monkeypatch.setattr(if_runtime,'GlulxeHeadless',AuthoredReference)
    monkeypatch.setattr(native_game,'solve_native_profile',lambda *_:pytest.fail('Unsupported native profile executed'))
    # Aggregate Test consumes the aggregate Build selection, not a targeted Build.
    assert u.build_source_candidates(tmp_path)[project.name] == unsupported
    reports=u.test_source_candidates(tmp_path)
    assert reports[project.name]['native_solution']['status']=='unsupported'
    assert reports[project.name]['authored_replay']['status']=='passed'
    assert reports[project.name]['authored_replay']['observed_score']==1
    assert not reports[project.name]['production_certified']


def test_native_scene_transitions_scoped_rules_and_snapshots():
    from cf.ifserver.engine.native_game import compile_native_profile, NativeGame, solve_native_profile
    source = '''"Scenes" by CinterForge
Use scoring.
A room has a text called location-key.
The Lobby is a room.
The location-key of the Lobby is "lobby".
The Gallery is a room.
The location-key of the Gallery is "gallery".
The Gallery is north of the Lobby.
The player is in the Lobby.
The maximum score is 4.
Orientation is a scene.
Orientation begins when play begins.
Orientation ends when the player is in the Gallery.
Visit is a recurring scene.
Visit begins when the player is in the Gallery.
Visit ends when the player is in the Lobby.
Completion is a scene.
Completion begins when the score is at least 4.
When Orientation begins:
\tsay "Welcome.".
When Orientation ends:
\tincrease the score by 1.
When Visit begins:
\tincrease the score by 1.
When Visit ends:
\tsay "Goodbye.".
Every turn during Visit:
\tsay "Gallery open.".
When Completion begins:
\tend the story finally saying "Done.".
'''
    model = compile_native_profile(source)
    assert not model['diagnostics'], model['diagnostics']
    game = NativeGame(model, provisional=True)
    assert game.state['scenes']['orientation']['active'] and game.messages == ['Welcome.']
    initial = game.snapshot()
    assert not game.act('going', direction='west')['accepted']
    assert game.snapshot() == initial
    result = game.command('north')
    assert result['score'] == 2 and 'Gallery open.' in result['output']
    assert game.state['scenes']['orientation']['ended'] and game.state['scenes']['visit']['active']
    first_visit = game.snapshot()
    assert 'Gallery open.' not in game.command('south')['output']
    assert game.state['scenes']['visit']['ended']
    assert game.command('north')['score'] == 3
    game.command('south')
    assert game.command('north')['won']
    game.restore(first_visit)
    assert not game.state['won'] and game.state['scenes']['visit']['active']
    game.restore(initial)
    assert game.state['scenes']['orientation']['active']
    assert solve_native_profile(model)['status'] == 'won'
    for bad in ('Orientation begins when the moon rises.', 'Orientation ends happily when the score is 2.'):
        unsupported = compile_native_profile(source + '\n' + bad + '\n')
        assert unsupported['diagnostics']
        with pytest.raises(ValueError, match='Unsupported native semantics'):
            NativeGame(unsupported, provisional=True)


def test_standard_brain_setup_reuse_manifest_and_tamper(tmp_path, monkeypatch):
    """Acquisition fixture only: never represents a passing dialogue engine."""
    import base64, hashlib, io, json, tarfile
    from cf.ifserver.maintenance.install import rivescript_install as rs
    revision = '1'*40
    package = json.dumps({'name':'rivescript','version':rs.VERSION,'license':'MIT'}).encode()
    def archive(members):
        buf=io.BytesIO()
        with tarfile.open(fileobj=buf,mode='w:gz') as out:
            for name,data in members.items():
                info=tarfile.TarInfo(name); info.size=len(data)
                out.addfile(info,io.BytesIO(data))
        return buf.getvalue()
    npm=archive({'package/package.json':package,'package/LICENSE':b'MIT fixture',
                 'package/dist/rivescript.min.js':b'fixture, not an interpreter'})
    prefix='rivescript-js-'+revision+'/'
    source=archive({prefix+'package.json':package,prefix+'LICENSE':b'MIT fixture',
                    **{prefix+'eg/brain/'+name:b'fixture script' for name in ('begin.rive','clients.rive','admin.rive')},
                    prefix+'eg/brain/.DS_Store':b'ignore',prefix+'eg/other/example.rive':b'ignore'})
    meta=json.dumps({'name':'rivescript','version':rs.VERSION,'gitHead':revision,
                     'dist':{'tarball':rs.NPM_ARCHIVE,'integrity':'sha512-'+base64.b64encode(hashlib.sha512(npm).digest()).decode()}}).encode()
    downloads={rs.NPM+'/'+rs.VERSION:meta,rs.NPM_ARCHIVE:npm,
               'https://codeload.github.com/aichaos/rivescript-js/tar.gz/'+revision:source}
    calls=[]
    def download(url,path):
        calls.append(url); path.write_bytes(downloads[url])
    monkeypatch.setattr(rs,'_get',download)
    runtime=rs.acquire_dialogue(tmp_path,lambda _:None)
    assert len(calls)==3
    files=rs.verify_runtime(runtime)
    assert set(files)=={'manifest.json','rivescript.min.js','RiveScript-LICENSE','StandardBrain-LICENSE',
                       'StandardBrain/begin.rive','StandardBrain/clients.rive','StandardBrain/admin.rive'}
    assert rs.acquire_dialogue(tmp_path,lambda _:None)==runtime and len(calls)==3
    files['StandardBrain/clients.rive'].write_bytes(b'corrupt')
    with pytest.raises(RuntimeError,match='missing/corrupt'):
        rs.verify_runtime(runtime)
    rs.acquire_dialogue(tmp_path,lambda _:None)
    assert rs.verify_runtime(runtime)['StandardBrain/clients.rive'].read_bytes()==b'fixture script'
    cache=tmp_path/'Acquisition'/rs.VERSION/'StandardBrain'
    (cache/'source.tar.gz').write_bytes(b'corrupt')
    with pytest.raises(RuntimeError,match='source archive integrity mismatch'):
        rs.acquire_dialogue(tmp_path,lambda _:None)
    assert len(calls)==3


def test_glulxe_publish_review_is_explicit_and_preflighted(tmp_path, monkeypatch):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    import os, sys, subprocess
    receipt = tmp_path / 'Approvals/Glulxe.json'
    monkeypatch.setattr(g, '_review_path', lambda: receipt)
    monkeypatch.delenv(g.LICENSE_REVIEW_ENV,raising=False)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:False)
    def unexpected(*args,**kwargs):
        pytest.fail('Publish preflight must precede Setup')
    monkeypatch.setattr(d,'_environment_bases',unexpected)
    assert d.server_lifecycle(['all','all','publish','beta'])==1
    assert not receipt.exists()
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr('builtins.input',lambda _: 'no')
    with pytest.raises(RuntimeError,match='explicit release-owner'):
        g.require_redistribution_review(prompt=True,report=lambda _:None)
    assert not receipt.exists()
    monkeypatch.setattr('builtins.input',lambda _: 'yes')
    g.require_redistribution_review(prompt=True,report=lambda _:None)
    assert g._has_review(receipt)
    assert g.LICENSE_REVIEW_ENV not in os.environ
    original = receipt.read_bytes()
    monkeypatch.setattr('builtins.input',unexpected)
    g.require_redistribution_review(prompt=True,report=lambda _:None)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:False)
    g.require_redistribution_review(report=lambda _:None)
    assert receipt.read_bytes() == original
    # A fresh process cannot inherit an in-memory acknowledgement.
    result = subprocess.run([sys.executable, '-B', '-c',
        'from pathlib import Path; from cf.ifserver.maintenance.install import glulxe_wasm_install as g; '
        'import sys; g._review_path = lambda: Path(sys.argv[1]); g.require_redistribution_review()',
        str(receipt)], cwd=i.SERVER, env={k:v for k,v in os.environ.items() if k != g.LICENSE_REVIEW_ENV},
        capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'Reusing saved' in result.stdout
    with monkeypatch.context() as m:
        m.setattr(g, 'RUNTIME_SHA256', {'glulxe.wasm':'changed'})
        with pytest.raises(RuntimeError,match='explicit release-owner'):
            g.require_redistribution_review(prompt=True,report=lambda _:None)
    receipt.write_text('{invalid', encoding='utf-8')
    with pytest.raises(RuntimeError,match='explicit release-owner'):
        g.require_redistribution_review(prompt=True,report=lambda _:None)
    receipt.unlink()
    monkeypatch.setenv(g.LICENSE_REVIEW_ENV,g.LICENSE_REVIEW_TOKEN)
    g.require_redistribution_review(prompt=True,report=lambda _:None)
    assert not receipt.exists()  # CI token is explicit but invocation-only.


def test_glulxe_publish_review_requires_durable_save(tmp_path, monkeypatch):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as g
    import sys
    blocked = tmp_path / 'not-a-directory'
    blocked.write_text('fixture')
    receipt = blocked / 'Glulxe.json'
    monkeypatch.setattr(g, '_review_path', lambda: receipt)
    monkeypatch.delenv(g.LICENSE_REVIEW_ENV,raising=False)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr('builtins.input',lambda _: 'yes')
    with pytest.raises(RuntimeError,match='Cannot save Glulxe release-owner review'):
        g.require_redistribution_review(prompt=True,report=lambda _:None)
    assert not receipt.exists()


def test_standard_brain_real_offline_smoke(tmp_path):
    from cf.ifserver.maintenance.install import rivescript_install as rs
    from cf.ifserver.engine.conversation import smoke
    runtime=i.root()/'Dialogue/Runtime'/rs.VERSION/'StandardBrain'
    if not (runtime/'manifest.json').is_file():
        pytest.skip('Real upstream prebuilt not acquired; run Server Setup')
    pytest.importorskip('py_mini_racer')
    smoke(runtime,i.SERVER/'cf/ifserver/resources/Dialogue/smoke.rive')
    from cf.ifserver.engine.conversation import StoryConversation
    from cf.ifserver.engine.source_topology import inform7_source_outline
    from cf.ifserver.engine.native_game import compile_native_profile
    project = tmp_path/'STORY-Talk'
    dialogue = project/'Data/Dialogue'
    (dialogue/'Characters').mkdir(parents=True)
    (dialogue/'shared.rive').write_text('! version = 2.0\n+ cinter live probe\n- <get cinter_score>\n+ cinter store *\n- <set story_memory=<star>>Stored.\n+ cinter recall story\n- <get story_memory>\n')
    (dialogue/'Characters/guide.rive').write_text('! version = 2.0\n+ cinter guide probe\n- <bot name>\n')
    source = '"Talk" by CinterForge\nA room has a text called location-key.\nA person has a text called character-key.\nThe Hall is a room.\nThe location-key of the Hall is "hall".\nThe Guide is a person in the Hall.\nThe character-key of the Guide is "guide".\nThe player is in the Hall.\n'
    outline = inform7_source_outline(source)
    profile = compile_native_profile(source,outline=outline)
    with StoryConversation(runtime,project,outline,profile,'guide',session_id='one',player_id='a') as a, \
         StoryConversation(runtime,project,outline,profile,'guide',session_id='two',player_id='a') as b:
        assert a.reply('cinter live probe') == 'unknown'
        assert a.reply('cinter guide probe') == 'Guide'
        assert a.reply('cinter live probe',state={'score':7}) == '7'
        assert a.reply('cinter store alpha') == 'Stored.'
        assert a.reply('cinter recall story') == 'alpha'
        assert b.reply('cinter recall story') != 'alpha'



def test_conversation_native_promise_boundary():
    """Exercise the emitted JS against a non-native thenable in real V8 (Node).

    This is a boundary regression, not the packaged Standard Brain smoke.
    """
    import json, shutil, subprocess
    from cf.ifserver.engine.conversation import Conversation
    node = shutil.which('node')
    if not node:
        pytest.skip('Node V8 unavailable for thenable boundary regression')

    expressions = []

    class CapturePromise:
        def get(self, *, timeout):
            assert timeout == 20
            return 'test reply'

    class CaptureContext:
        def eval(self, expression, *, timeout_sec):
            assert timeout_sec == 15
            expressions.append(expression)
            return CapturePromise()

    bot = Conversation.__new__(Conversation)
    bot.ctx = CaptureContext()
    bot.set_user_vars('player-a', {'probe': 'north'})
    assert bot.reply('player-a', 'message') == 'test reply'
    assert bot.reply('player-b', 'message') == 'test reply'
    with pytest.raises(ValueError):
        bot.reply('', 'message')
    code = r'''
const assert = require('node:assert/strict');
const { types } = require('node:util');
const expressions = JSON.parse(process.argv[1]);
const state = new Map();
const thenable = (value) => ({then(resolve) {resolve(value)}});
const bot = {
    setUservars(user, fields) { return {then(resolve) {state.set(user, fields); resolve();}}; },
    reply(user, message) { return thenable(state.get(user)?.probe ?? 'unknown'); }
};
(async () => {
    assert.equal(types.isPromise(bot.reply('example', 'message')), false);
    for (const [index, expected] of [undefined, 'north', 'unknown'].entries()) {
        const promise = eval(expressions[index]);
        assert.equal(types.isPromise(promise), true);
        assert.equal(await promise, expected);
    }
    bot.reply = () => ({then(resolve, reject) {reject(new Error('fixture rejection'));}});
    await assert.rejects(eval(expressions[1]), /fixture rejection/);
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    subprocess.run([node, '-e', code, json.dumps(expressions)], check=True, timeout=20)


def test_source_only_site_ignores_generated_resource_copies(tmp_path):
    from cf.ifserver.engine.source_topology import inform7_source_outline
    from cf.ifserver.engine.native_game import compile_native_profile
    from cf.ifserver.engine.visualization import build_source_story_site
    project = tmp_path / 'STORY-Lobby'
    data = project / 'Source'; data.mkdir(parents=True)
    (data / 'world.json').write_text('{}')
    source = '"Lobby" by CinterForge\nA room has a text called location-key.\nThe Lobby is a room.\nThe location-key of the Lobby is "lobby".\nThe player is in the Lobby.\n'
    semantic = inform7_source_outline(source)
    profile = compile_native_profile(source, outline=semantic)
    registry = data / 'item-artwork.json'; registry.write_text('{"records":{}}')
    portfolio = data / 'portfolio'; portfolio.mkdir(); (portfolio / 'photos.json').write_text('{"photos":[]}')
    generated = data / 'Intermediates' / 'Generated'; generated.mkdir(parents=True)
    (generated / 'item-artwork.json').write_text('not authored JSON')
    (generated / 'portfolio').mkdir(); (generated / 'portfolio/photos.json').write_text('not authored JSON')
    result = build_source_story_site(project, semantic, profile)
    assert result['counts']['places'] == 1
    assert result['portfolio_photos'] == 0
    assert (generated / 'item-artwork.json').read_text() == 'not authored JSON'
    (data / 'duplicate').mkdir(); (data / 'duplicate/item-artwork.json').write_text('{}')
    with pytest.raises(ValueError, match='Ambiguous authored item-artwork'):
        build_source_story_site(project, semantic, profile)
    assert (project / 'Site/index.html').is_file()
    assert not list((data / 'Intermediates/SiteBuild').iterdir())


def test_story_conversation_project_context(tmp_path, monkeypatch):
    """Check authored context, live-state handoff and session isolation separately from V8."""
    import json
    from cf.ifserver.engine import conversation as c
    from cf.ifserver.engine.source_topology import inform7_source_outline
    from cf.ifserver.engine.native_game import compile_native_profile, NativeGame
    from cf.ifserver.engine.visualization import build_source_story_site
    project = tmp_path/'STORY-Talk'
    data = project/'Data'
    dialogue = data/'Dialogue'
    (dialogue/'Characters').mkdir(parents=True)
    source = '''"Talk" by CinterForge

Use scoring.
A room has a text called location-key.
A person has a text called character-key.
The Hall is a room.
The location-key of the Hall is "hall".
The Guide is a person in the Hall.
The character-key of the Guide is "guide".
The Guest is a person in the Hall.
The character-key of the Guest is "guest".
The player is in the Hall.
The maximum score is 1.
'''
    semantic = inform7_source_outline(source)
    profile = compile_native_profile(source, outline=semantic)
    assert not profile['diagnostics'], profile['diagnostics']
    (data/'people.json').write_text(json.dumps([{'id':'guide','name':'Guide','knowledge':{'hide':['secret']}}, {'id':'guest','name':'Guest'}]))
    (data/'things.json').write_text(json.dumps([{'id':'book','name':'Book','emerald-price':3,'seller_id':'guide','runtime_representation':'external-only'}]))
    (dialogue/'knowledge.json').write_text(json.dumps({'guide':{'hide':['secret']}}))
    shared = dialogue/'shared.rive'
    shared.write_text('! version = 2.0\n+ shared probe\n- Shared.\n')
    individual = dialogue/'Characters/guide.rive'
    individual.write_text('! version = 2.0\n+ guide probe\n- Guide.\n')
    # A capture bot verifies the real adapter inputs without pretending to run
    # the upstream interpreter; the real packaged smoke below exercises that.
    class CaptureBot:
        def __init__(self, runtime, person, *, scripts):
            self.scripts = [p.read_text() for p in scripts]
            self.person, self.users = person, {}
        def set_user_vars(self, user, fields):
            self.users.setdefault(user, {}).update(fields)
        def reply(self, user, message):
            return self.users[user]['cinter_score']
        def close(self): pass
    monkeypatch.setattr(c,'Conversation',CaptureBot)
    game = NativeGame(profile, provisional=True)
    before = game.snapshot()
    with c.StoryConversation(tmp_path,project,semantic,profile,'guide',session_id='one',player_id='player') as guide, \
         c.StoryConversation(tmp_path,project,semantic,profile,'guest',session_id='one',player_id='player') as guest, \
         c.StoryConversation(tmp_path,project,semantic,profile,'guide',session_id='two',player_id='player') as other:
        assert guide.bot.scripts == [shared.read_text(),individual.read_text()]
        assert guest.bot.scripts == [shared.read_text()]
        assert len({guide.user,guest.user,other.user}) == 3
        assert guide.reply('score') == 'unknown'
        fields = guide.bot.users[guide.user]
        assert json.loads(fields['cinter_state']) is None and fields['cinter_live'] == 'false'
        assert json.loads(fields['cinter_world'])['things']['book']['emerald-price'] == 3
        assert json.loads(fields['cinter_world'])['knowledge']['guide']['hide'] == ['secret']
        assert json.loads(fields['cinter_character'])['knowledge']['hide'] == ['secret']
        assert guide.reply('score',state=game.state) == '0'
        assert fields['cinter_location'] == 'hall' and fields['cinter_character_location'] == 'hall'
        game.state['score'] = 1
        assert guide.reply('score',state=game.state) == '1'
        assert other.reply('score') == 'unknown'
        assert json.loads(fields['cinter_state'])['score'] == 1
        game.restore(before)
        assert guide.reply('score',state=game.state) == '0'
    individual.write_text('! version = 2.0\n+ guide probe\n- Edited.\n')
    with c.StoryConversation(tmp_path,project,semantic,profile,'guide',session_id='three',player_id='player') as guide:
        assert guide.bot.scripts[-1] == individual.read_text()
    assert game.snapshot() == before
    with pytest.raises(ValueError,match='Unknown or non-conversable'):
        c.StoryConversation(tmp_path,project,semantic,profile,'missing',session_id='one',player_id='player')
    result = build_source_story_site(project,semantic,profile)
    assert result['counts']['people'] == 2
    assert 'data-talk-character="guide"' in (project/'Site/people/guide.html').read_text()
    assert 'data-talk-character' not in (project/'Site/places/hall.html').read_text()
    assert not list((project/'Site').rglob('*.rive'))
    assert not list((project/'Site').rglob('knowledge.json'))
    assert 'Live conversation requires a connected CinterForge service' in (project/'Site/site.js').read_text()
    # Reject an explicit path outside Data, even when the file exists.
    (project/'outside.rive').write_text(shared.read_text())
    (data/'people.json').write_text(json.dumps([{'id':'guide','dialogue':'../outside.rive'}]))
    with pytest.raises(ValueError,match='Unsafe authored dialogue binding'):
        c.StoryConversation(tmp_path,project,semantic,profile,'guide',session_id='one',player_id='player')


def test_editor_build_selected_project_root(tmp_path, monkeypatch):
    from cf.ifserver.data import project_paths
    from cf.ifserver.maintenance import update_data, story_build
    from cf.ifserver.engine import build_layout
    from cf.build_cinterforge.interactiveFiction import if_build_layout
    storage = tmp_path / 'Builds'
    native = tmp_path / 'CinterForge'
    default = native / 'Projects'
    monkeypatch.setenv('CINTERFORGE_ROOT', str(native))
    monkeypatch.setattr('cf.io.CinterIO.cinterforgeBuildsRootPath', lambda *args: storage)
    monkeypatch.setattr(if_build_layout, 'cinterforgeBuildsRootPath', lambda *args: storage)
    monkeypatch.delenv('CINTERFORGE_IF_BUILD_PROJECT', raising=False)
    monkeypatch.delenv('CINTERFORGE_PROJECTS_ROOT', raising=False)
    assert project_paths.story_root() == default
    assert if_build_layout.projects_root(tmp_path) == default
    assert build_layout.if_projects_root(tmp_path) == default
    assert not (storage / 'InteractiveFiction/Projects').exists()
    sid = 'STORY-Lets-All-Go-to-the-Lobby'
    alias = sid.casefold()
    ordinary = default / sid / 'Source'
    ordinary.mkdir(parents=True)
    (ordinary / 'story.ni').write_text('ordinary project')
    chosen = tmp_path / 'User Projects With Spaces' / sid
    (chosen / 'Source').mkdir(parents=True)
    (chosen / 'Source/story.ni').write_text('selected project')
    (chosen.parent / 'STORY-Unrelated').mkdir()  # incomplete unrelated project
    monkeypatch.setenv('CINTERFORGE_IF_BUILD_PROJECT', str(chosen))
    assert project_paths.configured_build_project() == chosen
    assert project_paths.story_root() == chosen.parent
    assert if_build_layout.projects_root(tmp_path) == chosen.parent
    assert build_layout.if_projects_root(tmp_path) == chosen.parent
    assert update_data._selected_assistant_story_ids(tmp_path, alias) == [sid]
    assert update_data._source_candidate_projects(tmp_path, alias) == [chosen]
    assert project_paths.project_root_for_story_id(sid) == chosen
    assert if_build_layout.story_play_root(tmp_path, sid) == chosen / 'Play'
    assert (ordinary / 'story.ni').read_text() == 'ordinary project'
    with pytest.raises(RuntimeError, match='does not match'):
        update_data._selected_assistant_story_ids(tmp_path, 'dracula')
    with pytest.raises(ValueError, match='does not match'):
        story_build.run(tmp_path, 'dracula')
    with pytest.raises(RuntimeError, match='does not match'):
        update_data._selected_assistant_story_ids(tmp_path, None)
    monkeypatch.setenv('CINTERFORGE_IF_BUILD_PROJECT', 'relative/STORY-Wrong')
    with pytest.raises(ValueError, match='Invalid selected Story'):
        project_paths.story_root()
    monkeypatch.delenv('CINTERFORGE_IF_BUILD_PROJECT')
    assert project_paths.story_root() == default
    monkeypatch.setenv('CINTERFORGE_PROJECTS_ROOT', str(chosen.parent))
    assert project_paths.story_root() == chosen.parent
    assert if_build_layout.projects_root(tmp_path) == chosen.parent
    assert build_layout.if_projects_root(tmp_path) == chosen.parent


@pytest.mark.parametrize("project_authority", ["native", "configured", "selected"])
def test_legacy_topology_uses_shared_projects_root(tmp_path, monkeypatch, project_authority):
    import hashlib
    import json
    from cf.ifserver.engine import core
    from cf.ifserver.maintenance.spatial_scene import generate_default
    from cf.ifserver.maintenance.minecraft_spatial import build_spatial_plan

    sid = "STORY-Zork-I-The-Great-Underground-Empire"
    native = tmp_path / "Application Support" / "CinterForge"
    builds = tmp_path / "Builds" / "InteractiveFiction"
    pack = builds / "Intermediates" / "ProductStaging" / "Starter Pack"
    output = pack / "Graphs" / sid
    output.mkdir(parents=True)
    monkeypatch.setenv("CINTERFORGE_ROOT", str(native))
    monkeypatch.delenv("CINTERFORGE_PROJECTS_ROOT", raising=False)
    monkeypatch.delenv("CINTERFORGE_IF_BUILD_PROJECT", raising=False)
    projects = native / "Projects"
    if project_authority != "native":
        projects = tmp_path / "User Projects"
        projects.mkdir()
    source = projects / sid / "Source"
    source.mkdir(parents=True)
    if project_authority == "configured":
        monkeypatch.setenv("CINTERFORGE_PROJECTS_ROOT", str(projects))
    elif project_authority == "selected":
        monkeypatch.setenv("CINTERFORGE_IF_BUILD_PROJECT", str(source.parent))
    runtime = b"exact runtime identity fixture"
    digest = hashlib.sha256(runtime).hexdigest()
    (source / "story.z3").write_bytes(runtime)
    (source / "rooms.zil").write_text(
        '<ROOM FIRST (DESC "First Room") (EAST TO SECOND)>\n'
        '<ROOM SECOND (DESC "Second Room") (WEST TO FIRST)>\n'
    )

    # A stale packaged source tree must not outrank the active Project.
    packaged = pack / "Sources" / sid
    packaged.mkdir(parents=True)
    (packaged / "story.z3").write_bytes(runtime)
    (packaged / "rooms.zil").write_text('<ROOM WRONG (DESC "Wrong Room")>')
    assert core._matching_source_root(pack, sid, digest) == source

    def fresh_graph():
        return {
            "story_id": sid,
            "title": "Zork I",
            "nodes": [
                {"id": "object:1", "type": "object", "name": "First Room"},
                {"id": "object:2", "type": "object", "name": "Second Room"},
            ],
            "edges": [],
        }

    graph = fresh_graph()
    report = core.merge_matching_source_topology(graph, output, runtime_sha256=digest)
    assert report["runtime_match"] is True
    assert report["mapped_source_room_count"] == 2
    assert report["merged_edge_count"] == 2
    assert all(node["semantic_role"] == "room" for node in graph["nodes"])
    graph["graphviz_layout"] = {"positions": {"object:1": [0, 0], "object:2": [10, 0]}}
    (output / "canonical_graph.json").write_text(json.dumps(graph))
    scene = generate_default(output.parent, story_ids={sid})
    plan = build_spatial_plan(scene, "zork1")
    assert len(plan["rooms"]) == 2
    assert plan["connections"]

    # Refuse mismatched authored runtime identity even when a stale package
    # could match the previous bytes. Never invent rooms to satisfy export.
    (source / "story.z3").write_bytes(b"different runtime")
    graph = fresh_graph()
    report = core.merge_matching_source_topology(graph, output, runtime_sha256=digest)
    assert report["runtime_match"] is False
    assert report["reason"] == "source_compiled_runtime_hash_mismatch_or_missing"
    assert not graph["edges"]
    assert all("semantic_role" not in node for node in graph["nodes"])


def test_if_artwork_library_is_independent_of_builds_and_project_selection(tmp_path, monkeypatch):
    from PIL import Image
    from cf.ifserver.maintenance import update_data

    native = tmp_path / "Application Support" / "CinterForge"
    builds = tmp_path / "Builds"
    projects = tmp_path / "Selected Projects"
    projects.mkdir()
    monkeypatch.setenv("CINTERFORGE_ROOT", str(native))
    monkeypatch.setenv("CINTERFORGE_PROJECTS_ROOT", str(projects))
    monkeypatch.setenv("CINTERFORGE_IF_OFFLINE", "1")
    monkeypatch.setattr(update_data, "builds_root", lambda repo: builds)
    artwork = native / "Assets" / "IFArtwork"
    assert update_data.if_artwork_root() == artwork
    artwork.mkdir(parents=True)
    cover = artwork / "STORY-Example.jpg"
    Image.new("RGB", (24, 36), (20, 90, 160)).save(cover)
    assert update_data.download_cover("", cover, "Example")["status"] == "cached"
    with Image.open(cover) as image:
        assert image.size == (24, 36)
    assert not builds.exists()
    assert not (projects / "Artwork").exists()


def test_games_only_arcade_uses_existing_catalog_and_interpreters(tmp_path, monkeypatch):
    from cf.runtime import if_runtime as runtime
    from unittest.mock import Mock
    import shutil
    # Same catalog that is copied into the owner RuntimeEnv closure.
    catalog_source = Path(__file__).resolve().parents[3]/'ServerSDK/Common/InteractiveFiction/if_titles.json'
    titles = runtime.catalog(catalog_source)
    assert len(titles) == 16 and 'zork1' in titles
    monkeypatch.setattr(runtime,'catalog',lambda path: titles)
    story = tmp_path/'Zork1.z5'; story.touch()
    monkeypatch.setattr(runtime,'acquire_story',lambda cache,item: story)
    vm = Mock(startup_output='West of House',finished=False)
    vm.submit.return_value={'output':'You are standing west of a white house.','finished':False}
    factory=Mock(return_value=vm)
    monkeypatch.setattr(runtime,'ZMachineHeadless',factory)
    ref=Mock(startup_output='Outside',finished=False)
    product=Mock();product.open_reference.return_value=ref
    arcade=runtime.GamesOnlySession(tmp_path/'Tools',product,tmp_path/'Arcade'/'player')
    assert all(key in arcade.open()['output'] for key in titles)
    assert arcade.submit('play zork1')['output']=='West of House'
    assert factory.call_args.args[0]==story
    assert (tmp_path/'Arcade/player/zmachine.js').stat().st_size>100000
    assert arcade.submit('look')['output'].startswith('You are standing')
    assert arcade.submit(':games')['mode']=='menu'
    vm.close.assert_called_once()
    assert arcade.submit('play lobby')['output']=='Outside'
    product.open_reference.assert_called_once_with(tmp_path/'Tools/Glulxe')
    arcade.close();ref.close.assert_called_once()


@pytest.mark.parametrize("organized", [False, True])
def test_portable_story_entity_catalog(tmp_path, organized):
    import json
    from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
    from cf.ifserver.engine.source_topology import inform7_source_outline
    from cf.ifserver.engine.native_game import compile_native_profile
    from cf.ifserver.engine.conversation import story_dialogue_context
    from cf.ifserver.engine.visualization import build_source_story_site, source_story_website_preview
    from cf.ifserver.data.world_data import _canonical_catalog_dataset, write_catalog_dataset
    from cf.ifserver.engine.story_bindings import inspect_story_bindings
    project = tmp_path/'STORY-Portable'
    data = project/'Source'
    catalog_root = data/'Story' if organized else data
    catalog_root.mkdir(parents=True)
    prefix = 'Media/People/guide/' if organized else 'People/guide/'
    entity = data/prefix
    entity.mkdir(parents=True)
    (catalog_root/'world.json').write_text('{}')
    (entity/'Portrait.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12"><rect width="12" height="12"/></svg>')
    (entity/'Guide.rive').write_text('! version = 2.0\n+ hello\n- Hello.\n')
    record = {'id':'guide','name':'Portable Guide','description':'Entity-local biography.',
              'portrait':'Portrait.svg','dialogue':'Guide.rive'}
    metadata = entity/'entity.json'
    metadata.write_text(json.dumps(record))
    rows = [{'id':'guide','entity':prefix+'entity.json','initial_location_id':'hall'}]
    catalog = catalog_root/'people.json'
    catalog.write_text(json.dumps(rows))
    (catalog_root/'places.json').write_text(json.dumps([{'id':'hall','name':'Hall'}]))
    (catalog_root/'things.json').write_text('[]')
    source = '"Portable" by CinterForge\n\nA room has a text called location-key.\nA person has a text called character-key.\nThe Hall is a room.\nThe location-key of the Hall is "hall".\nThe Guide is a person in the Hall.\nThe character-key of the Guide is "guide".\nThe player is in the Hall.\n'
    semantic = inform7_source_outline(source)
    profile = compile_native_profile(source, outline=semantic)
    assert not profile['diagnostics'], profile['diagnostics']
    expected = {**record,'portrait':prefix+'Portrait.svg','dialogue':prefix+'Guide.rive','initial_location_id':'hall'}
    assert resolve_catalog(data,'people',rows) == [expected]
    assert _canonical_catalog_dataset(data,'characters')['records']['guide'] == expected
    assert story_dialogue_context(project,semantic,profile)['people']['guide']['dialogue'] == expected['dialogue']
    inspection = inspect_story_bindings(outline=semantic, profile=profile, project=str(project))
    assert not inspection['overlay_errors']
    assert b'Portable Guide' in source_story_website_preview(project,semantic,profile)['website.html']
    assert build_source_story_site(project,semantic,profile)['counts']['people'] == 1
    assert 'Portable Guide' in (project/'Site/people/guide.html').read_text()
    assert not list((project/'Site').rglob('*.rive'))
    assert json.loads(catalog.read_text()) == rows and json.loads(metadata.read_text()) == record
    for bad in ({**rows[0],'entity':'../entity.json'}, {**rows[0],'name':'Duplicate'}):
        with pytest.raises(ValueError): resolve_catalog(data,'people',[bad])
    metadata.write_text(json.dumps({**record,'portrait':'../missing.svg'}))
    with pytest.raises(ValueError,match='Unsafe entity-local path'): resolve_catalog(data,'people',rows)
    metadata.write_text(json.dumps(record))
    (entity/'Portrait.svg').unlink()
    with pytest.raises(ValueError,match='Missing or linked entity resource'): resolve_catalog(data,'people',rows)
    with pytest.raises(ValueError,match='legacy bulk edits'): write_catalog_dataset(data,'characters',{'records':{'guide':expected}})
    assert resolve_catalog(data,'people',[expected]) == [expected]


def test_clean_mac_if_setup_uses_producers_not_legacy_cdn(tmp_path, monkeypatch, inform6_library_archive):
    import json
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform

    builds = tmp_path / 'InteractiveFiction'
    monkeypatch.setattr(i, 'root', lambda: builds)
    monkeypatch.setattr(i, 'native_target', lambda: ('mac', 'arm64'))
    monkeypatch.setattr(d, '_download', lambda *a: pytest.fail('obsolete CDN request'))
    calls = []
    def graphviz(destination, *, graphviz=False):
        assert graphviz
        calls.append('graphviz')
        (destination / 'bin').mkdir(parents=True)
        for name in ('dot', 'neato'):
            path = destination / 'bin' / name
            path.write_text(name); path.chmod(0o755)
        (destination / 'receipt.json').write_text(json.dumps({
            'schema': 'cinterforge.mac-graphviz.v1', 'platform': 'mac', 'arch': 'arm64',
            'files': {'bin/' + name: i.digest(destination / 'bin' / name) for name in ('dot', 'neato')},
        }))
    def headless(home, cache, report):
        calls.append('inform')
        (home / 'Compilers').mkdir(parents=True)
        (home / 'Internal').mkdir()
        (home / 'Internal/Standard Rules.i7x').write_text('fixture')
        for name in ('inform7', 'inform6', 'inblorb'):
            path = home / 'Compilers' / name
            path.write_text(name); path.chmod(0o755)
        (home / 'headless.json').write_text('{}')
    def verify(home):
        if not (home / 'headless.json').is_file() or (home / 'headless.json').read_text() != '{}':
            raise RuntimeError('missing official prebuilt Inform')
    monkeypatch.setattr(d, '_collect_mac_cairo', graphviz)
    monkeypatch.setattr(d, '_probe_mac_graphviz', lambda root: calls.append('probe'))
    monkeypatch.setattr(inform, 'ensure_mac_headless', headless)
    monkeypatch.setattr(inform, 'verify_mac_headless', verify)
    monkeypatch.setattr(inform, 'build', lambda *a, **kw: calls.append('stage'))
    canonical = builds / 'Tools'
    target = i.tools_target('mac', 'arm64')
    i._native_tools(tmp_path, lambda _: None)
    assert calls.count('graphviz') == calls.count('inform') == 1
    assert i._inventory(canonical) == i._inventory(target)
    assert not list(target.parent.glob('if-native-*'))
    i._native_tools(tmp_path, lambda _: None)
    assert calls.count('graphviz') == calls.count('inform') == 1
    # Replace both obsolete source-built trees, with no stale compiler assets.
    for previous in (canonical, target):
        (previous / 'Inform7/headless.json').write_text('source-built')
        (previous / 'Inform7/obsolete-source').write_text('obsolete')
    i._native_tools(tmp_path, lambda _: None)
    assert calls.count('graphviz') == calls.count('inform') == 2
    assert i._inventory(canonical) == i._inventory(target)
    assert all(not (p / 'Inform7/obsolete-source').exists() for p in (canonical, target))
    (canonical / 'bin/dot').write_text('damaged')
    with pytest.raises(RuntimeError, match='Graphviz acquisition inventory mismatch'):
        i._native_tools(tmp_path, lambda _: None)
    assert calls.count('graphviz') == 2


def test_foreign_if_archive_selection_does_not_probe_legacy_cdn(tmp_path, monkeypatch):
    from urllib.error import HTTPError
    monkeypatch.setattr(i, 'root', lambda: tmp_path)
    for key in ('CINTERFORGE_IF_RUNTIME_BUNDLE_ARCHIVE', 'CINTERFORGE_IF_RUNTIME_BUNDLE_URL',
                'CINTERFORGE_IF_RUNTIME_BUNDLE_BASE_URL'):
        monkeypatch.delenv(key, raising=False)
    def forbidden(url, path):
        raise HTTPError(url, 403, 'Forbidden', None, None)
    monkeypatch.setattr(d, '_download', forbidden)
    assert i._target_archive('linux', 'x64', lambda _: None) is None
    monkeypatch.setenv('CINTERFORGE_IF_RUNTIME_BUNDLE_BASE_URL', 'https://example.invalid/tools')
    with pytest.raises(HTTPError, match='403'):
        i._target_archive('win', 'x64', lambda _: None)


def test_inform_compiler_probes_use_real_flags_and_reject_errors(tmp_path):
    import subprocess
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    source = tmp_path / 'source'; source.mkdir()
    found = {}
    for name in ('inform6', 'inform7'):
        path = source / name; path.write_text(name); path.chmod(0o755); found[name] = path
    calls = []
    def probe(path, args):
        calls.append((path.name, args))
        return subprocess.CompletedProcess(args, 0, 'Inform 6.44' if path.name == 'inform6' else 'Inform 7 10.1.2', '')
    inform.stage_compilers(found, tmp_path / 'valid', 'macos-arm64', probe)
    assert calls == [('inform6', ['-h1']), ('inform7', ['-version'])]
    for output in ('Inform 6.41', 'Inform 6.44: fatal error', 'unexpected stdout'):
        with pytest.raises(RuntimeError, match='Inform compiler probe failed'):
            inform.stage_compilers(found, tmp_path / 'invalid', 'macos-arm64',
                                   lambda p, a: subprocess.CompletedProcess(a, 0, output, ''))
    assert not (tmp_path / 'invalid/inform.json').exists()


def test_mac_inform_official_prebuilt_acquisition_and_reuse(tmp_path, monkeypatch):
    import json
    import shutil
    import subprocess
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform

    archive = tmp_path / 'fixture.dmg'
    archive.write_bytes(b'official prebuilt fixture')
    monkeypatch.setattr(inform, 'MAC_PREBUILT_SHA256', inform.sha(archive))
    monkeypatch.setattr(inform.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(inform.platform, 'machine', lambda: 'arm64')
    calls = []

    def download(url, dest):
        assert url == inform.MAC_PREBUILT_URL
        calls.append('download')
        shutil.copyfile(archive, dest)

    def run(command, **kwargs):
        assert command[0] == 'hdiutil' and kwargs == {'check': True}
        calls.append(command[1])
        if command[1] == 'attach':
            mount = Path(command[command.index('-mountpoint') + 1])
            contents = mount / 'Inform.app/Contents'
            binaries = contents / 'MacOS'
            binaries.mkdir(parents=True)
            # Match the official 1.82.3 bundle, not the installed CLI names.
            for name in ('ni', 'inform6', 'cBlorb', 'Inform'):
                binary = binaries / name
                binary.write_text(name)
                binary.chmod(0o755)
            retrospective = binaries / '6M62'
            retrospective.mkdir()
            (retrospective / 'ni').write_text('obsolete translator')
            (retrospective / 'cBlorb').write_text('obsolete packager')
            internal = contents / 'Resources/Internal'
            rules = internal / 'Extensions/Graham Nelson/Standard Rules.i7x'
            rules.parent.mkdir(parents=True)
            rules.write_text('rules')
            (internal / 'Inter').mkdir()
            (internal / 'Inter/kit').write_text('kit')
            (contents / 'Resources/COPYING').write_text('license')
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(d, '_download', download)
    monkeypatch.setattr(inform.subprocess, 'run', run)
    monkeypatch.setattr(inform, '_accept_mac_prebuilt', lambda work, home: calls.append('accept'))
    home = tmp_path / 'Tools/Inform7'
    cache = tmp_path / 'cache'
    inform.ensure_mac_headless(home, cache)
    assert calls == ['download', 'attach', 'detach', 'accept']
    record = inform.verify_mac_headless(home)
    assert record['schema'] == inform.MAC_PREBUILT_SCHEMA
    assert {p.name for p in (home / 'Compilers').iterdir()} == {'inform7', 'inform6', 'inblorb'}
    assert (home / 'Compilers/inform7').read_text() == 'ni'
    assert (home / 'Compilers/inform6').read_text() == 'inform6'
    assert (home / 'Compilers/inblorb').read_text() == 'cBlorb'
    assert not list(home.rglob('6M62'))
    assert not list(home.rglob('*.app'))
    assert not list(cache.glob('inform-cli-*'))
    inform.ensure_mac_headless(home, cache)
    assert calls == ['download', 'attach', 'detach', 'accept']
    # A source-built receipt is not a valid official-prebuilt receipt.
    historical = tmp_path / 'historical/Inform7'
    shutil.copytree(home, historical)
    old_record = {'schema': 'cinterforge.inform-headless-mac-arm64.v1',
                  'files': inform.mac_headless_files(historical)}
    (historical / 'headless.json').write_text(json.dumps(old_record))
    with pytest.raises(RuntimeError, match='receipt mismatch'):
        inform.verify_mac_headless(historical)
    assert calls == ['download', 'attach', 'detach', 'accept']


@pytest.mark.parametrize('missing', ['ni', 'inform6', 'cBlorb'])
def test_mac_inform_prebuilt_rejects_missing_current_compiler(tmp_path, missing):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform

    mount = tmp_path / 'mount'
    binaries = mount / 'Inform.app/Contents/MacOS'
    retrospective = binaries / '6M62'
    retrospective.mkdir(parents=True)
    for name in ('ni', 'inform6', 'cBlorb'):
        if name != missing:
            (binaries / name).write_text('current ' + name)
        (retrospective / name).write_text('obsolete ' + name)
    with pytest.raises(RuntimeError, match=f'Official Mac Inform compiler missing: .*MacOS/{missing}'):
        inform._extract_mac_prebuilt(mount, tmp_path / 'Inform7')


def test_mac_inform_prebuilt_rejects_bad_hash_before_mount(tmp_path, monkeypatch):
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    monkeypatch.setattr(inform.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(inform.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d, '_download', lambda url, path: path.write_bytes(b'bad archive'))
    monkeypatch.setattr(inform.subprocess, 'run', lambda *a, **kw: pytest.fail('bad archive mounted'))
    home = tmp_path / 'Tools/Inform7'
    cache = tmp_path / 'cache'
    with pytest.raises(RuntimeError, match='archive SHA-256 mismatch'):
        inform.ensure_mac_headless(home, cache)
    assert not home.exists()
    assert not list(cache.iterdir())


@pytest.mark.parametrize('system', ['mac', 'linux', 'win'])
def test_standalone_inform6_prebuilt_replaces_old_receipt(tmp_path, monkeypatch, system):
    import json
    import subprocess
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    from cf.ifserver.maintenance import update_data as u

    tools = tmp_path / 'Tools'
    suffix = '.exe' if system == 'win' else ''
    bundled = tools / 'Inform7/Compilers' / ('inform6' + suffix)
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b'Inform 7 backend 6.41')
    standalone = inform.standalone_inform6_path(tools, system)
    standalone.parent.mkdir(parents=True)
    standalone.write_bytes(b'obsolete 6.41')
    record = tools / 'Inform/inform.json'
    record.write_text(json.dumps({'schema': inform.SCHEMA, 'platform': inform.INFORM_PLATFORMS[system],
        'tools': [{'kind': 'inform6', 'file': standalone.relative_to(tools/'Inform').as_posix(),
                   'sha256': inform.sha(standalone), 'probe_returncode': 0, 'probe': 'Inform 6.41'}]}))
    calls = []
    binary = b'prebuilt standalone Inform 6.44'
    if system == 'mac':
        brew = tmp_path / 'brew'; brew.touch()
        keg = tmp_path / 'keg'; (keg/'bin').mkdir(parents=True)
        monkeypatch.setattr(inform.shutil, 'which', lambda name: str(brew))
        monkeypatch.setattr(inform.subprocess, 'check_output', lambda *a, **kw: str(keg))
        def run(command, **kwargs):
            calls.append(command)
            if command[1:3] == ['install', '--force-bottle']:
                (keg/'bin/inform-6.44').write_bytes(binary)
            return subprocess.CompletedProcess(command, 0)
        monkeypatch.setattr(inform.subprocess, 'run', run)
    else:
        url, _ = inform.STANDALONE_INFORM6_ARCHIVES[system]
        archive = tmp_path / 'upstream'
        if system == 'win':
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('inform.exe', binary)
        else:
            archive.write_bytes(b'fixture deb')
        monkeypatch.setitem(inform.STANDALONE_INFORM6_ARCHIVES, system, (url, inform.sha(archive)))
        def download(url, destination):
            calls.append(url); destination.write_bytes(archive.read_bytes())
        monkeypatch.setattr(u, 'download', download)
    def extract(archive, destination):
        path = destination / 'usr/bin/inform6'; path.parent.mkdir(parents=True)
        path.write_bytes(binary)
    assert inform.acquire_standalone_inform6(tools, tmp_path/'cache', system, extract_deb=extract) == standalone
    assert standalone.read_bytes() == binary
    assert bundled.read_bytes() == b'Inform 7 backend 6.41'
    inform.stage_compilers({'inform6': standalone}, tools/'Inform', inform.INFORM_PLATFORMS[system],
                           lambda *a: subprocess.CompletedProcess([], 0, 'Inform 6.44', ''))
    assert inform.require_standalone_inform6(tools, system) == standalone
    previous = list(calls)
    assert inform.acquire_standalone_inform6(tools, tmp_path/'cache', system) == standalone
    assert calls == previous
    standalone.write_bytes(b'damaged')
    with pytest.raises(RuntimeError, match='receipt mismatch'):
        inform.acquire_standalone_inform6(tools, tmp_path/'cache', system)


@pytest.mark.parametrize('damage', ['none', 'source', 'output', 'missing'])
def test_if_build_phase_receipt_reuses_exact_products(tmp_path, damage):
    source = tmp_path / 'source.ni'
    source.write_text('authored source')
    output = tmp_path / 'products'
    receipt = tmp_path / 'receipt.json'
    actions = []
    def inputs(h): return i.build_signature([source], h)
    def outputs(h): return i.build_signature([output, output/'story.ulx'], h, required=True)
    def build():
        actions.append(True)
        output.mkdir(exist_ok=True)
        (output/'story.ulx').write_text('compiled product')
    def run():
        hashes = i.build_if_packs._PackHashes(tmp_path/'verification.json')
        try:
            return i._build_phase(receipt, lambda: inputs(hashes), lambda: outputs(hashes), build, lambda _:None, 'test')
        finally:
            hashes.save()
    assert run() is True
    if damage == 'source': source.write_text('modified source')
    elif damage == 'output': (output/'story.ulx').write_text('tampered product')
    elif damage == 'missing': (output/'story.ulx').unlink()
    assert run() is (damage != 'none')
    assert run() is False
    assert len(actions) == (1 if damage == 'none' else 2)


def test_if_build_phase_failed_action_invalidates_receipt(tmp_path):
    receipt = tmp_path/'receipt.json'
    assert i._build_phase(receipt, lambda: 'first', lambda: 'product', lambda: None, lambda _:None, 'test')
    def fail(): raise RuntimeError('producer failure')
    with pytest.raises(RuntimeError, match='producer failure'):
        i._build_phase(receipt, lambda: 'changed', lambda: 'product', fail, lambda _:None, 'test')
    assert not receipt.exists()


def test_if_production_recipe_excludes_transport(tmp_path, monkeypatch):
    # Verify the actual owner recipe separation, not a mocked dirty-check outcome.
    server = tmp_path/'Server'
    cf = server/'cf'
    for directory in ('ifserver/maintenance/install', 'ifserver/resources/Code', 'ifserver/engine', 'io', 'imaging', 'build_cinterforge/common', 'build_cinterforge/input'):
        (cf/directory).mkdir(parents=True, exist_ok=True)
    acquire = cf/'ifserver/maintenance/install/glulxe_wasm_install.py'
    acquire.write_text('transport one')
    producer = cf/'ifserver/maintenance/update_data.py'
    producer.write_text('producer one')
    monkeypatch.setattr(i, 'SERVER', server)
    h = i.build_if_packs._PackHashes(tmp_path/'hashes.json')
    fingerprint = lambda: i.build_signature(i._production_recipes(), h)
    initial = fingerprint()
    acquire.write_text('transport two')
    assert fingerprint() == initial
    producer.write_text('producer two')
    assert fingerprint() != initial


@pytest.mark.parametrize('owner', ['rivescript', 'codeoss', 'babylon'])
def test_shared_https_clean_mac_acquisition(tmp_path, monkeypatch, owner):
    """All three owners use the same verified system HTTPS client on macOS."""
    from types import SimpleNamespace
    from cf.io import CinterHTTPS as https
    from cf.ifserver.maintenance.install import rivescript_install as rs, codeoss_install as code
    from cf.build_cinterforge.runtime import pin_ifplayer_browser_libs as browser
    monkeypatch.setattr(https.sys, 'platform', 'darwin')
    monkeypatch.setenv('SSL_CERT_FILE', '/managed/cacert.pem')
    monkeypatch.setenv('CINTERFORGE_MANAGED_CA_FILE', '/managed/cacert.pem')
    monkeypatch.delenv('CURL_CA_BUNDLE', raising=False)
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        assert command[:2] == ['/usr/bin/curl', '--disable']
        assert '--insecure' not in command and '--retry' not in command
        assert '--cacert' not in command and 'SSL_CERT_FILE' not in kwargs['env']
        assert command[command.index('--proto-redir')+1] == '=https'
        Path(command[command.index('--output')+1]).write_bytes(b'fixture')
        return SimpleNamespace(returncode=0, stderr='')
    monkeypatch.setattr(https.subprocess, 'run', run)
    target = tmp_path / 'download'
    if owner == 'rivescript':
        rs._get(rs.NPM+'/'+rs.VERSION, target)
        rs._get(rs.NPM_ARCHIVE, target)
        rs._get('https://codeload.github.com/aichaos/rivescript-js/tar.gz/'+'1'*40, target)
        assert len(calls)==3 and all('User-Agent: CinterForgeServer-Dialogue' in c for c in calls)
    elif owner == 'codeoss':
        code._download('https://nodejs.org/dist/v22.0.0/SHASUMS256.txt', target)
        assert len(calls)==1
    else:
        monkeypatch.setattr(browser, 'if_browser_code_root', lambda _: tmp_path)
        browser.ensure(tmp_path)
        assert len(calls)==len(browser.FILES)
        target = tmp_path/'Libs/Babylon'/browser.VERSION/'babylon.js'
    assert target.read_bytes()==b'fixture'
    def fail(command, **kwargs):
        Path(command[command.index('--output')+1]).write_bytes(b'partial')
        return SimpleNamespace(returncode=60, stderr='certificate verify failed')
    monkeypatch.setattr(https.subprocess, 'run', fail)
    with pytest.raises(RuntimeError, match='curl exit 60.*certificate verify failed'):
        https.download('https://registry.npmjs.org/rivescript', target)
    assert target.read_bytes()==b'fixture'
    assert not list(target.parent.glob('https-acquire-*'))


def test_offline_runtime_verifiers_do_not_import_acquisition_transport(tmp_path, monkeypatch):
    import hashlib
    import importlib.util
    import json
    import sys
    from cf.ifserver.maintenance.install import glulxe_wasm_install, rivescript_install

    monkeypatch.setitem(sys.modules, 'cf.io.CinterHTTPS', None)
    def load(original):
        spec = importlib.util.spec_from_file_location('offline_' + original.__name__.split('.')[-1], original.__file__)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    glulxe = load(glulxe_wasm_install)
    root = tmp_path/'Glulxe'; root.mkdir()
    expected = {}
    for name in glulxe.RUNTIME_SHA256:
        data = name.encode(); (root/name).write_bytes(data)
        expected[name] = hashlib.sha256(data).hexdigest()
    glulxe.RUNTIME_SHA256 = expected
    assert set(glulxe.verify_local_runtime(root)) == set(expected)
    with pytest.raises(ModuleNotFoundError, match='CinterHTTPS'):
        glulxe._download(glulxe.ARCHIVE_URL, root/'archive.tgz')

    dialogue = load(rivescript_install)
    brain = tmp_path/'Dialogue'; brain.mkdir()
    files = {}
    for name in ('rivescript.min.js', 'RiveScript-LICENSE', 'StandardBrain-LICENSE',
                 'StandardBrain/begin.rive', 'StandardBrain/clients.rive', 'StandardBrain/admin.rive'):
        member = brain/name; member.parent.mkdir(exist_ok=True)
        data = name.encode(); member.write_bytes(data); files[name] = hashlib.sha256(data).hexdigest()
    (brain/'manifest.json').write_text(json.dumps({'schema': dialogue.SCHEMA, 'version': dialogue.VERSION,
                                                 'source_commit': 'a'*40, 'files': files}))
    assert set(dialogue.verify_runtime(brain)) == set(files) | {'manifest.json'}
    with pytest.raises(ModuleNotFoundError, match='CinterHTTPS'):
        dialogue._get(dialogue.NPM_ARCHIVE, brain/'archive.tgz')


def test_shared_story_production_reuses_receipt_across_interpreters(tmp_path, monkeypatch):
    from cf.ifserver.data import project_catalog
    import json
    root = tmp_path/'InteractiveFiction'; receipts = root/'Intermediates/RuntimeEnvIF'
    receipts.mkdir(parents=True)
    (receipts/'setup.json').write_text(json.dumps({'phase': 'dependency-preparation'}))
    authored = tmp_path/'story.ni'; authored.write_text('first')
    compiled = tmp_path/'story.ulx'
    calls = []
    monkeypatch.setattr(i, 'root', lambda: root)
    monkeypatch.setattr(i, 'native_target', lambda: ('mac', 'arm64'))
    monkeypatch.setattr(i, '_validate_tools', lambda path, *_: {'home': path/'Inform7'})
    monkeypatch.setattr(i, '_environment', lambda tools: {'CINTERFORGE_IF_RUNTIME_ROOT': str(tools['home'].parent),
        'CINTERFORGE_IF_TOOLCHAIN_ROOT': '/temporary/iftoolchain'})
    monkeypatch.setattr(project_catalog, 'sync_authored_thumbnails', lambda: [])
    monkeypatch.setattr(i, '_production_signature', lambda h: i.build_signature([authored], h))
    monkeypatch.setattr(i, '_catalog_outputs', lambda h: i.build_signature([compiled], h, required=True))
    def run(python, module, report, env, *args):
        assert env['PYTHONPATH'] == str(i.SERVER)
        assert env['CINTERFORGE_IF_RUNTIME_ROOT'] == str(root/'Tools')
        assert 'CINTERFORGE_IF_TOOLCHAIN_ROOT' not in env
        calls.append((python, module))
        if module.endswith('update_data'):
            compiled.write_text(authored.read_text())
    monkeypatch.setattr(i, '_run', run)
    assert i.ensure_story_production('server-python', lambda _: None) is True
    assert i.ensure_story_production('plugins-python', lambda _: None) is False
    assert len(calls) == 2
    authored.write_text('changed')
    assert i.ensure_story_production('plugins-python', lambda _: None) is True
    assert i.ensure_story_production('server-python', lambda _: None) is False
    assert len(calls) == 4
    assert compiled.read_text() == 'changed'


def test_if_pack_context_uses_producer_not_host_python(tmp_path, monkeypatch):
    import json
    import subprocess
    import sys
    # This runtime stand-in exercises the actual subprocess/result boundary,
    # not a mocked import into the lightweight host interpreter.
    runtime = tmp_path/'producer.py'
    assets = tmp_path/'Assets'
    url = 'https://public.example/assets'
    runtime.write_text('import json, os, sys\n'
        'assert sys.argv[1:] == ["-B", "-m", "cf.build_cinterforge.interactiveFiction.lifecycle", "pack-context"]\n'
        'print("[Cinter IF pack context] " + json.dumps([os.environ["TEST_ASSETS"], os.environ["TEST_PUBLIC_URL"]]))\n')
    real_run = subprocess.run
    calls = []
    def run(cmd, **kw):
        assert cmd[0] == 'verified-runtime-python'
        assert kw['cwd'] == i.SERVER
        calls.append(cmd)
        return real_run([sys.executable, str(runtime), *cmd[1:]], **kw)
    monkeypatch.setattr(i.subprocess, 'run', run)
    monkeypatch.setattr(i, '_pack_context', lambda: pytest.fail('runtime imported into build controller'))
    env = {'TEST_ASSETS': str(assets), 'TEST_PUBLIC_URL': url}
    context = i._pack_context_in_runtime('verified-runtime-python', lambda _:None, env)
    assert context == (str(assets), url)
    assert len(calls) == 1
    monkeypatch.setattr(i, '_build_projects', lambda: [])
    monkeypatch.setattr(i, '_catalog_outputs', lambda _: 'catalog-hash')
    signatures = []
    def signature(paths, hashes, **kwargs):
        signatures.append(paths)
        return 'input-hash'
    monkeypatch.setattr(i, 'build_signature', signature)
    assert i._pack_signature(None, context=context) == ['catalog-hash', 'input-hash', 'input-hash', url]
    assert assets in signatures[0]


def test_if_pack_context_failure_surfaces_runtime_error(monkeypatch):
    import subprocess
    messages = []
    monkeypatch.setattr(i.subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout='ModuleNotFoundError: runtime dependency\n'))
    with pytest.raises(RuntimeError, match='packaging context failed'):
        i._pack_context_in_runtime('runtime-python', messages.append, {})
    assert 'ModuleNotFoundError: runtime dependency' in messages


def test_if_packaging_failure_preserves_production_receipt(tmp_path, monkeypatch):
    import json
    receipts = tmp_path/'Intermediates/RuntimeEnvIF'
    receipts.mkdir(parents=True)
    monkeypatch.setattr(i, 'root', lambda: tmp_path)
    monkeypatch.setattr(i, '_require_production_setup', lambda: receipts)
    monkeypatch.setattr(i, '_validate_tools', lambda *a: {})
    monkeypatch.setattr(i, '_environment', lambda _: {})
    monkeypatch.setattr(i, '_pack_context_in_runtime', lambda *a: (str(tmp_path/'Assets'), 'https://example.invalid/assets'))
    production = receipts/'story-production.json'
    calls = []
    def produce(*a, **k):
        i._build_phase(production, lambda: 'authored', lambda: 'verified',
                       lambda: calls.append('production'), lambda _:None, 'production')
    monkeypatch.setattr(i, 'ensure_story_production', produce)
    monkeypatch.setattr(i, '_pack_signature', lambda h, **k: 'pack-inputs')
    monkeypatch.setattr(i, '_pack_outputs', lambda h: 'pack-outputs')
    def run(*a, **k):
        calls.append('package')
        raise RuntimeError('packaging failed')
    monkeypatch.setattr(i, '_run', run)
    for _ in range(2):
        with pytest.raises(RuntimeError, match='packaging failed'):
            i.build('runtime-python', lambda _:None)
        assert json.loads(production.read_text())['outputs'] == 'verified'
        assert not (receipts/'story-packaging.json').exists()
    assert calls == ['production', 'package', 'package']
