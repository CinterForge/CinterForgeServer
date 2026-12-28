import hashlib, json, tarfile
from pathlib import Path
from cf.build_cinterforge.runtime import developer_runtime_bundle as d

import pytest

@pytest.fixture(autouse=True)
def _isolated_builds_root(monkeypatch):
    """Legacy fixtures use repo/Builds; production uses centralized CinterIO."""
    monkeypatch.setattr(d, "_builds", lambda repo: Path(repo) / "Builds")


def _tools(repo:Path):
 tools=repo/'Builds/InteractiveFiction/Tools'; (tools/'Inform/test').mkdir(parents=True)
 (tools/'manifest.json').write_text(json.dumps({'schema':'cinterforge.if.runtime-tools.v1'}))
 (tools/'Inform/inform.json').write_text(json.dumps({'schema':'cinterforge.inform-toolchain.v1'}))
 (tools/'Inform/test/inform6').write_text('tool')
 # A publishable Darwin developer runtime contains the actual Graphviz and
 # complete Inform application tree, not only their manifests.
 (tools/'bin').mkdir(parents=True)
 (tools/'bin/dot').write_text('dot')
 (tools/'bin/dot').chmod(0o755)
 (tools/'Inform7/Contents/MacOS').mkdir(parents=True)
 (tools/'Inform7/Contents/Resources/Internal').mkdir(parents=True)
 for name in ('inform7','inform6'):
  executable=tools/'Inform7/Contents/MacOS'/name
  executable.write_text(name)
  executable.chmod(0o755)
 return tools


def _collab(repo:Path,target:str):
 root=repo/'Builds/InteractiveFiction/Collaboration'; (root/'browser').mkdir(parents=True); (root/'licenses').mkdir()
 (root/'browser/colyseus.js').write_text('browser'); (root/'licenses/colyseus.LICENSE').write_text('license')
 (root/'collaboration.json').write_text('{}')
 if target=='Darwin-arm64':
  p=root/'macos-arm64/CinterCollabServer'
 else:
  p=root/'windows-x64/CinterCollabServer.exe'
 p.parent.mkdir(parents=True); p.write_bytes(b'native')
 return p


def test_darwin_target_contains_tools_and_colyseus_but_no_craftmaster(tmp_path):
 repo=tmp_path/'repo'; _tools(repo); _collab(repo,'Darwin-arm64'); out=tmp_path/'out'
 result=d.prepare_target_directory(repo,out,'Darwin-arm64')
 assert result['platform']=='Darwin-arm64'
 assert (out/'InteractiveFiction/Tools/manifest.json').is_file()
 assert (out/'InteractiveFiction/Collaboration/CinterCollabServer').is_file()
 assert (out/'InteractiveFiction/Collaboration/browser/colyseus.js').is_file()
 assert not (out/'CraftMaster').exists()


def test_mac_producer_prepares_windows_if_bootstrap_and_cross_built_colyseus(tmp_path, monkeypatch):
 repo=tmp_path/'repo'; _collab(repo,'Windows-x86')
 def fake_bootstrap(repo, destination):
  root=destination/'InteractiveFiction/WindowsBootstrap'; root.mkdir(parents=True)
  (root/'Inform_10_1_2_Windows.zip').write_bytes(b'inform')
  (root/'Graphviz-15.1.1-win64.zip').write_bytes(b'graphviz')
  (root/'Graphviz-15.1.1-win64.zip.sha256').write_text('hash')
  return {'path':'InteractiveFiction/WindowsBootstrap','files':3}
 monkeypatch.setattr(d,'_stage_windows_if_bootstrap',fake_bootstrap)
 out=tmp_path/'out'; result=d.prepare_target_directory(repo,out,'Windows-x86')
 assert result['platform']=='Windows-x86'
 assert (out/'InteractiveFiction/WindowsBootstrap/Inform_10_1_2_Windows.zip').is_file()
 assert (out/'InteractiveFiction/Collaboration/CinterCollabServer.exe').is_file()
 assert (out/'InteractiveFiction/Collaboration/browser/colyseus.js').is_file()
 assert not (out/'CraftMaster').exists()


def test_target_fails_loud_when_colyseus_missing(tmp_path):
 repo=tmp_path/'repo'; _tools(repo)
 try: d.prepare_target_directory(repo,tmp_path/'out','Darwin-arm64')
 except RuntimeError as exc: assert 'Colyseus collaboration runtime' in str(exc)
 else: raise AssertionError('missing Colyseus target must fail')


def test_darwin_expanded_install_restores_published_tool_executable_modes(tmp_path, monkeypatch):
 repo=tmp_path/'repo'
 source=tmp_path/'download'
 tools=source/'InteractiveFiction/Tools'
 (tools/'bin').mkdir(parents=True)
 (tools/'Inform7/Contents/MacOS').mkdir(parents=True)
 (tools/'Inform7/Contents/Resources/Internal').mkdir(parents=True)
 (tools/'Inform').mkdir(parents=True)
 (tools/'manifest.json').write_text(json.dumps({'schema':'cinterforge.if.runtime-tools.v1'}))
 (tools/'Inform/inform.json').write_text(json.dumps({'schema':'cinterforge.inform-toolchain.v1'}))
 executables=[]
 for relative in ('bin/dot','Inform7/Contents/MacOS/inform7','Inform7/Contents/MacOS/inform6'):
  path=tools/relative; path.write_text('tool'); path.chmod(0o644)
  executables.append(f'InteractiveFiction/Tools/{relative}')
 (source/'developer_runtime.json').write_text(json.dumps({
  'schema':d.SCHEMA,
  'platform':'Darwin-arm64',
  'roots':[{'path':'InteractiveFiction/Tools','files':5}],
  'executable_paths':executables,
 }))
 monkeypatch.setattr(d,'_platform_id',lambda:'Darwin-arm64')
 d.install_directory(repo,source)
 for relative in executables:
  assert (repo/'Builds'/relative).stat().st_mode & 0o111


def test_darwin_install_accepts_complete_inform_bundle_layout_and_restores_modes(tmp_path, monkeypatch):
 repo=tmp_path/'repo'
 source=tmp_path/'download'
 tools=source/'InteractiveFiction/Tools'
 (tools/'bin').mkdir(parents=True)
 # Do not assume the CLI binaries live directly in Contents/MacOS. The producer
 # preserves the complete official app, and the resolver already treats it as a tree.
 (tools/'Inform7/Contents/Resources/Internal').mkdir(parents=True)
 (tools/'Inform7/Contents/Resources/Compilers').mkdir(parents=True)
 (tools/'Inform').mkdir(parents=True)
 (tools/'manifest.json').write_text(json.dumps({'schema':'cinterforge.if.runtime-tools.v1','platform':'macos-arm64','tools':{'dot':{'path':'bin/dot'}}}))
 (tools/'Inform/inform.json').write_text(json.dumps({'schema':'cinterforge.inform-toolchain.v1'}))
 executables=[]
 for relative in ('bin/dot','Inform7/Contents/Resources/Compilers/inform7','Inform7/Contents/Resources/Compilers/inform6'):
  path=tools/relative; path.write_text('tool'); path.chmod(0o644)
  executables.append(f'InteractiveFiction/Tools/{relative}')
 (source/'developer_runtime.json').write_text(json.dumps({
  'schema':d.SCHEMA,
  'platform':'Darwin-arm64',
  'roots':[{'path':'InteractiveFiction/Tools','files':5}],
  'executable_paths':executables,
 }))
 monkeypatch.setattr(d,'_platform_id',lambda:'Darwin-arm64')
 d.install_directory(repo,source)
 assert all((repo/'Builds'/relative).stat().st_mode & 0o111 for relative in executables)


def test_darwin_target_refuses_manifest_only_incomplete_toolchain(tmp_path):
 repo=tmp_path/'repo'
 tools=_tools(repo)
 (tools/'bin/dot').unlink()
 import shutil
 shutil.rmtree(tools/'Inform7')
 _collab(repo,'Darwin-arm64')
 try:
  d.prepare_target_directory(repo,tmp_path/'out','Darwin-arm64')
 except RuntimeError as exc:
  message=str(exc)
  assert 'developer runtime outputs are incomplete' in message
  assert 'bin/dot' in message
  assert 'Inform7' in message
 else:
  raise AssertionError('Mac developer runtime publish must reject a manifest-only toolchain')


def test_nested_server_resolves_shared_builds_and_terminal_source(tmp_path, monkeypatch):
 from cf.io import CinterIO
 builds = tmp_path / 'Builds'
 source = builds / 'Applications/CinterForgeTerminal/Dependencies/Sources/CinterForgeServer'
 (source / 'cf/io').mkdir(parents=True)
 (source / 'cf/io/CinterIO.py').touch()
 (source / 'CinterCore.py').touch()
 monkeypatch.setenv('CINTER_BUILDS_ROOT', str(builds))
 assert CinterIO.cinterforgeBuildsRootPath(source) == builds
 assert CinterIO.cinterforgeServerBuildsRootPath(source) == builds / 'Applications/CinterForgeServer'
 assert CinterIO.cinterforgeSiblingRepoPath('CinterForgeTerminal', source) == tmp_path / 'CinterForgeTerminal'
 assert CinterIO.cinterforgeSiblingRepoPath('CinterForgeVoxel', source) == source.parent / 'CinterForgeVoxel'
 monkeypatch.delenv('CINTER_BUILDS_ROOT')
 with pytest.raises(RuntimeError, match='Nested Server checkout requires'):
  CinterIO.cinterforgeBuildsRootPath(source)


def test_server_rejects_unrelated_builds_root(tmp_path, monkeypatch):
 from cf.io import CinterIO
 source = tmp_path / 'workspace/CinterForgeServer'
 (source / 'cf/io').mkdir(parents=True)
 (source / 'cf/io/CinterIO.py').touch()
 (source / 'CinterCore.py').touch()
 monkeypatch.setenv('CINTER_BUILDS_ROOT', str(tmp_path / 'other/Builds'))
 with pytest.raises(ValueError, match='outside the configured Builds workspace'):
  CinterIO.cinterforgeBuildsRootPath(source)


def test_shared_bedrock_pack_installer_preserves_unrelated_registrations(tmp_path):
    import hashlib, io, runpy, zipfile
    source = Path(__file__).resolve().parents[4] / 'cinterforge-craftmaster/data/CinterForgeBedrockAccess.py'
    install = runpy.run_path(str(source))['install_selected_world_pack']
    root = tmp_path / 'Server'; world = root / 'worlds' / 'Fixture'; world.mkdir(parents=True)
    behavior = world / 'world_behavior_packs.json'; resource = world / 'world_resource_packs.json'
    native = {'pack_id': '00000000-0000-0000-0000-000000000001', 'version': [1, 0, 0]}
    behavior.write_text(json.dumps([native])); resource.write_text('[]')
    ids = ['00000000-0000-0000-0000-000000000002', '00000000-0000-0000-0000-000000000003']
    addon = tmp_path / 'Fixture.mcaddon'
    with zipfile.ZipFile(addon, 'w') as outer:
        for ident, kind in zip(ids, ('script', 'resources')):
            inner = io.BytesIO()
            with zipfile.ZipFile(inner, 'w') as pack:
                module = {'type': kind}
                if kind == 'script':
                    module['entry'] = 'scripts/main.js'
                    pack.writestr('scripts/main.js', '// fixture')
                pack.writestr('manifest.json', json.dumps({'header': {'uuid': ident, 'version': [1, 0, 0]}, 'modules': [module]}))
            outer.writestr(kind + '.mcpack', inner.getvalue())
    record = {'name': 'Fixture', 'bytes': addon.stat().st_size, 'sha256': hashlib.sha256(addon.read_bytes()).hexdigest()}
    install(root, world, record, addon)
    assert json.loads(behavior.read_text()) == [native, {'pack_id': ids[0], 'version': [1, 0, 0]}]
    assert json.loads(resource.read_text()) == [{'pack_id': ids[1], 'version': [1, 0, 0]}]
    assert (root / 'behavior_packs' / ('cinterforge-selected-' + record['sha256'][:12] + '-0') / 'scripts/main.js').is_file()
    install(root, world, record, addon)
    before = behavior.read_bytes(), resource.read_bytes()
    with pytest.raises(RuntimeError, match='SHA-256'):
        install(root, world, {**record, 'sha256': '0'*64}, addon)
    assert (behavior.read_bytes(), resource.read_bytes()) == before
    resource.write_text('{}')
    with pytest.raises(RuntimeError, match='Invalid Bedrock pack registry'):
        install(root, world, None)
    assert behavior.read_bytes() == before[0]
    resource.write_bytes(before[1])
    install(root, world, None)
    assert json.loads(behavior.read_text()) == [native]
    assert json.loads(resource.read_text()) == []
    assert json.loads((world / 'cinterforge-selected-pack.json').read_text())['name'] is None


def test_essentials_and_testgrounds_are_independent(tmp_path):
    import runpy
    data = d.cinterforgeSiblingRepoPath('cinterforge-craftmaster') / 'data'
    api = runpy.run_path(str(data / 'CinterForgeBedrockAccess.py'))
    root = tmp_path / 'BDS'; world = root / 'worlds/fixture'; world.mkdir(parents=True)
    import shutil
    packs = api['authored_essentials_sources'](data)
    data = tmp_path / 'deployment'
    for name, source in packs.items():
        target = data/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    essential = data / 'bedrock_status_bridge'; fixture = data / 'bedrock_testgrounds'
    with pytest.raises(RuntimeError, match='Install CinterForge Essentials'):
        api['install_testgrounds_pack'](root, world, fixture)
    api['install_world_status_bridge'](root, world, essential)
    registry = world / 'world_behavior_packs.json'
    core = json.loads((essential / 'manifest.json').read_text())['header']
    test = json.loads((fixture / 'manifest.json').read_text())['header']
    assert core['name'] == 'CinterForge Essentials'
    assert core['uuid'] != test['uuid']
    assert json.loads(registry.read_text()) == [{'pack_id':core['uuid'],'version':core['version']}]
    assert not (root / 'behavior_packs/cinterforge-testgrounds').exists()
    assert 'function prepareTerminalWall' not in (essential / 'scripts/main.js').read_text()
    assert 'oldChestRemoved' not in (fixture / 'scripts/main.js').read_text()
    api['install_testgrounds_pack'](root, world, fixture)
    before = registry.read_bytes()
    api['install_testgrounds_pack'](root, world, fixture)
    assert registry.read_bytes() == before
    assert json.loads(before) == [{'pack_id':core['uuid'],'version':core['version']},
                                  {'pack_id':test['uuid'],'version':test['version']}]


def test_linux_cairo_acquisition_and_real_relocated_render(tmp_path):
    """Use actual installed Debian libraries, never fake native library bytes."""
    import inspect, io, os, platform, shutil, subprocess, sys, sysconfig, zipfile
    if (platform.system(), platform.machine()) != ('Linux', 'x86_64'):
        pytest.skip('requires native Linux AMD64 producer')
    if not Path('/usr/lib/x86_64-linux-gnu/libcairo.so.2').is_file() or not all(shutil.which(x) for x in ('dpkg-query', 'readelf', 'ldd')):
        pytest.skip('requires actual Debian Cairo packages and tools')
    pytest.importorskip('cairosvg')
    pytest.importorskip('PIL')
    work = tmp_path / 'setup'; work.mkdir()
    first = d._provision_linux_cairo(work, io.StringIO())
    assert 'libcairo.so.2' in first['packages']
    assert not set(first['packages']) & d._LINUX_CAIRO_ABI
    assert d._provision_linux_cairo(work, io.StringIO()) == first
    root = tmp_path / 'different location/python'
    destination = root / 'native/cairo'
    shutil.copytree(work / 'native-cairo', destination)
    # The fixture uses the available native CPython and its installed packages;
    # it does not claim acceptance of the pinned standalone interpreter.
    (root / 'bin').mkdir()
    shutil.copy2(sys.executable, root / 'bin/python')
    d._write_linux_environment_entrypoint(root)
    # Seal actual fixture bytes with the existing archive verifier, then use
    # the existing extraction path to relocate them, including executable bits.
    # This deliberately is not a production wheel inventory or acceptance receipt.
    profile = 'RuntimeEnv'
    data = {'inputs': {'platform': 'linux'}, 'wheels': {profile: {}}, 'native_cairo': first}
    manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION,
                'profile': profile, 'inputs': data['inputs'], 'wheels': {},
                'native_cairo': first, 'producer_sha256': d._runtime_digest(Path(d.__file__)),
                'complete_environment': False, 'entrypoint': d._LINUX_ENV_ENTRYPOINT, 'files': {}}
    archive = tmp_path / 'fixture.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for member in root.rglob('*'):
            if member.is_file():
                relative = member.relative_to(root.parent).as_posix()
                manifest['files'][relative] = {'sha256': d._runtime_digest(member),
                    'size': member.stat().st_size, 'mode': member.stat().st_mode & 0o777}
                z.write(member, relative)
        z.writestr('manifest.json', json.dumps(manifest))
    assert d._verify_environment_archive(archive, data, profile) == manifest
    bad = tmp_path / 'modified.zip'
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(bad, 'w') as target:
        for info in source.infolist():
            if info.filename == d._LINUX_ENV_ENTRYPOINT:
                target.writestr(info, b'#!/bin/sh\nexit 0\n')
            else:
                target.writestr(info, source.read(info))
    with pytest.raises(RuntimeError, match='Linux launcher missing or modified'):
        d._verify_environment_archive(bad, data, profile)
    relocated = tmp_path / 'relocated environment'
    d._safe_extract(archive, relocated)
    shutil.rmtree(root.parent)
    root = relocated / 'python'
    destination = root / 'native/cairo'
    launcher = relocated / d._LINUX_ENV_ENTRYPOINT
    code = inspect.getsource(d._exercise_linux_cairo) + '\nimport os, sys\nsys.path.insert(0, sys.argv.pop(2))\n_exercise_linux_cairo(sys.argv[1])\nassert sys.argv[2:] == ["argument with spaces", "--literal"]\nassert "PYTHONHOME" not in os.environ and "PYTHONPATH" not in os.environ'
    env = dict(os.environ, LD_LIBRARY_PATH='/invalid host library path', PYTHONHOME='/invalid host python',
               PYTHONPATH='/invalid host python modules')
    for key in ('LD_PRELOAD', 'LD_AUDIT'):
        env.pop(key, None)
    result = subprocess.run([str(launcher), '-B', '-I', '-c', code, str(root), sysconfig.get_path('purelib'), 'argument with spaces', '--literal'],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'real SVG raster and relocated library resolution PASS' in result.stdout
    assert launcher.stat().st_mode & 0o777 == 0o755
    # PATH-based invocation and exact child exit status are part of the
    # same generated launcher contract, not a separate command implementation.
    by_path = subprocess.run(['cinter-python', '-c', 'raise SystemExit(42)'], cwd=tmp_path,
                             env=dict(env, PATH=str(launcher.parent) + os.pathsep + env['PATH']),
                             text=True, capture_output=True, timeout=60)
    assert by_path.returncode == 42, by_path.stderr
    (destination / 'lib/libcairo.so.2').unlink()
    missing = subprocess.run([str(launcher), '-c', 'raise SystemExit(42)'], cwd=tmp_path, env=env,
                             text=True, capture_output=True, timeout=60)
    assert missing.returncode == 1 and 'incomplete Linux environment' in missing.stderr
    with (work / 'native-cairo/lib/libcairo.so.2').open('ab') as stream:
        stream.write(b'modified')
    with pytest.raises(RuntimeError, match='native inventory mismatch'):
        d._linux_cairo_receipt(work / 'native-cairo')


def test_linux_wheel_resolution_selects_target_compilers_only():
    linux = ['/builds/resolve/python/bin/python']
    args = ['pip', 'wheel', '-r', '/builds/requirements.txt']
    assert d._wheel_python_command(linux, args, 'linux') == [
        'env', 'CC=gcc', 'CXX=g++', *linux, '-B', '-I', '-m', *args]
    assert d._wheel_python_command(linux, ['ensurepip', '--upgrade'], 'linux') == [
        *linux, '-B', '-I', '-m', 'ensurepip', '--upgrade']
    for system, prefix in [('mac', ['/path/python']), ('win', ['wine', '/path/python.exe'])]:
        assert d._wheel_python_command(prefix, args, system) == [
            *prefix, '-B', '-I', '-m', *args]


def test_wheel_scratch_cleanup_retries_and_preserves_primary_failure(tmp_path, monkeypatch):
    import errno
    import io
    import os
    import runpy
    from ServerSDK.Common.Hosting import filesystem

    archive = tmp_path / 'python.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        member = tarfile.TarInfo('python/lib/fixture.txt')
        member.size = 7
        tar.addfile(member, io.BytesIO(b'payload'))
    portable = runpy.run_path(str(d._SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py'))
    real_rmdir = os.rmdir
    injected = []

    def rmdir(path, *args, **kwargs):
        if Path(path).name == 'lib' and not injected:
            injected.append(path)
            raise OSError(errno.ENOTEMPTY, 'directory not empty', str(path))
        return real_rmdir(path, *args, **kwargs)

    monkeypatch.setattr(os, 'rmdir', rmdir)
    portable['_extract_portable'](archive, tmp_path / 'installed')
    assert injected and (tmp_path / 'installed/lib/fixture.txt').read_bytes() == b'payload'
    assert not list(tmp_path.glob('python-unpack-*'))

    def denied(path, *args, **kwargs):
        raise PermissionError(errno.EACCES, 'permission denied', str(path))

    monkeypatch.setattr(os, 'rmdir', denied)
    with pytest.raises(RuntimeError, match='compiler failed') as error:
        with filesystem.generated_scratch(dir=tmp_path, prefix='resolve-'):
            raise RuntimeError('compiler failed')
    assert 'permission denied' in error.value.__notes__[0]
    with pytest.raises(PermissionError):
        with filesystem.generated_scratch(dir=tmp_path, prefix='resolve-'):
            pass
    monkeypatch.setattr(os, 'rmdir', real_rmdir)


def test_if_producer_and_fontsource_do_not_accumulate_versions(tmp_path, monkeypatch):
    import io
    from cf.build_cinterforge.interactiveFiction import lifecycle as pipeline
    work = tmp_path / 'RuntimeEnvOnly'; work.mkdir()
    font = work / 'FontSource'; font.mkdir(); (font / 'obsolete').write_text('old')
    verified = work / 'Retained'; verified.mkdir(); (verified / 'keep').write_text('verified cache')
    for content in ('first', 'second'):
        with d._environment_scratch(work, lambda msg: None, prefix='resolve-', label='Wheel resolution') as scratch:
            source = scratch / 'FontSource'; source.mkdir(); (source / 'current').write_text(content)
            d._replace_environment_directory(source, font)
        assert list(font.iterdir()) == [font / 'current']
        assert (font / 'current').read_text() == content
        assert {p.name for p in work.iterdir()} == {'FontSource', 'Retained'}
    def retained(work, label, identity, destination, report, **kwargs):
        exe = destination / 'bin/python'; exe.parent.mkdir(parents=True); exe.write_text('fixture')
    monkeypatch.setattr(d, '_retained_tree', retained)
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *a, **k: (
        {'_binary': lambda root, system: root / 'bin/python'}, {}, work,
        {'inputs': {}, 'wheels': {'RuntimeEnv': {}}}))
    monkeypatch.setattr(d, '_environment_native_work', lambda *a: work)
    monkeypatch.setattr(pipeline, 'native_target', lambda: ('mac', 'arm64'))
    calls = []
    def build(exe, report):
        assert exe.is_file()
        calls.append(exe)
        if len(calls) == 2: raise RuntimeError('fixture build failure')
    monkeypatch.setattr(pipeline, 'build', build)
    d._run_if_producer('build', 'mac', io.StringIO(), lambda msg: None)
    with pytest.raises(RuntimeError, match='fixture build failure'):
        d._run_if_producer('build', 'mac', io.StringIO(), lambda msg: None)
    d._run_if_producer('build', 'mac', io.StringIO(), lambda msg: None)
    assert len(calls) == 3
    assert {p.name for p in work.iterdir()} == {'FontSource', 'Retained'}
    assert (verified / 'keep').read_text() == 'verified cache'


def test_environment_lock_accepts_legacy_dotted_wheel_names():
    wheels = {
        'discord.py-2.4.0-py3-none-any.whl': 'a' * 64,
        'CairoSVG-2.7.1-py3-none-any.whl': 'b' * 64,
        'torch-2.4.1+cu121-cp311-cp311-linux_x86_64.whl': 'c' * 64,
        'Example__Name-1.0-1-py3-none-any.whl': 'd' * 64,
    }
    original = wheels.copy()
    assert set(d._environment_lock(wheels).splitlines()) == {
        'discord-py==2.4.0 --hash=sha256:' + 'a' * 64,
        'cairosvg==2.7.1 --hash=sha256:' + 'b' * 64,
        'torch==2.4.1+cu121 --hash=sha256:' + 'c' * 64,
        'example-name==1.0 --hash=sha256:' + 'd' * 64,
    }
    assert wheels == original


def test_environment_lock_rejects_duplicate_normalized_identity_and_bad_inputs():
    with pytest.raises(RuntimeError, match='Multiple resolved wheels for distribution: discord-py'):
        d._environment_lock({'discord.py-2.4.0-py3-none-any.whl': 'a' * 64,
                             'Discord_Py-2.4.0-py3-none-any.whl': 'b' * 64})
    for name in ('../discord.py-2.4.0-py3-none-any.whl',
                 'discord.py-2.4.0-py3-none-any',
                 'discord/py-2.4.0-py3-none-any.whl'):
        with pytest.raises(RuntimeError, match='Invalid wheel filename'):
            d._environment_lock({name: 'a' * 64})
    with pytest.raises(RuntimeError, match='Invalid wheel digest'):
        d._environment_lock({'discord.py-2.4.0-py3-none-any.whl': 'invalid'})


def test_mac_cairo_receipt_and_launcher(tmp_path):
    """Exercise receipt/launcher validation only; these are not Mach-O files."""
    import hashlib, subprocess, os, zipfile
    root = tmp_path / 'mac setup'; lib = root / 'lib'; lib.mkdir(parents=True)
    notice = root / 'licenses/cairo/1.18.4/COPYING'; notice.parent.mkdir(parents=True)
    notice.write_text('fixture notice')
    library = lib / 'libcairo.2.dylib'; library.write_bytes(b'fixture, not a Mach-O')
    data = {'schema': 'cinterforge.mac-cairo.v1', 'platform': 'mac', 'arch': 'arm64',
            'packages': {library.name: {'formula': 'cairo', 'version': '1.18.4', 'source_sha256': 'a'*64}},
            'files': {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in (notice, library)}}
    (root / 'receipt.json').write_text(json.dumps(data))
    assert d._mac_cairo_receipt(root) == data
    python = tmp_path / 'candidate/python'; (python / 'bin').mkdir(parents=True)
    import shutil
    shutil.copytree(root, python / 'native/cairo')
    exe = python / 'bin/python'
    exe.write_text('#!/bin/sh\nprintf "%s\\n" "$DYLD_LIBRARY_PATH" "$1"\nexit 42\n'); exe.chmod(0o755)
    d._write_mac_environment_entrypoint(python)
    launcher = python.parent / d._LINUX_ENV_ENTRYPOINT
    if os.name != 'nt' and __import__('platform').system() != 'Darwin':
        # macOS SIP can strip loader environment variables when executing the
        # system shell; real macOS acceptance must use the actual CPython binary.
        result = subprocess.run([str(launcher), 'argument with spaces'], env=dict(os.environ, DYLD_LIBRARY_PATH='/bad'), capture_output=True, text=True)
        assert result.returncode == 42
        assert result.stdout.splitlines() == [str(python / 'native/cairo/lib'), 'argument with spaces']
    profile = 'RuntimeEnv'
    inputs = {'platform':'mac'}
    receipt = {'inputs': inputs, 'wheels': {profile: {}}, 'native_cairo': data}
    manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION, 'profile': profile,
                'inputs': inputs, 'wheels': {}, 'native_cairo': data, 'producer_sha256': d._runtime_digest(Path(d.__file__)),
                'complete_environment': False, 'entrypoint': d._LINUX_ENV_ENTRYPOINT, 'files': {}}
    archive = tmp_path / 'fixture.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for p in python.rglob('*'):
            if p.is_file():
                name = p.relative_to(python.parent).as_posix()
                manifest['files'][name] = {'sha256': d._runtime_digest(p), 'size': p.stat().st_size, 'mode': p.stat().st_mode & 0o777}
                z.write(p, name)
        z.writestr('manifest.json', json.dumps(manifest))
    assert d._verify_environment_archive(archive, receipt, profile) == manifest
    library.write_bytes(b'changed')
    with pytest.raises(RuntimeError, match='Mac Cairo native inventory mismatch'):
        d._mac_cairo_receipt(root)


def test_mac_cairo_acquisition_requires_native_arm64(tmp_path, monkeypatch):
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    with pytest.raises(RuntimeError, match='requires native macOS ARM64'):
        d._collect_mac_cairo(tmp_path / 'native-cairo')


def test_mac_cairo_runpath_resolution(tmp_path, monkeypatch):
    loader = tmp_path / 'Cellar/brotli/1.2/lib/libbrotlidec.1.dylib'
    loader.parent.mkdir(parents=True)
    local = loader.parent / 'libbrotlicommon.1.dylib'; local.touch()
    inherited = tmp_path / 'opt/other/lib'; inherited.mkdir(parents=True)
    (inherited / local.name).touch()
    (inherited / 'libparent.1.dylib').touch()
    output = f'''{loader}:
Load command 0
          cmd LC_ID_DYLIB
      cmdsize 64
         name @rpath/libbrotlidec.1.dylib (offset 24)
Load command 1
          cmd LC_RPATH
      cmdsize 32
         path @loader_path (offset 12)
Load command 2
          cmd LC_RPATH
      cmdsize 64
         path {inherited} (offset 12)
Load command 3
          cmd LC_RPATH
      cmdsize 32
         path @executable_path/../lib (offset 12)
'''
    def otool(args, **kwargs):
        assert args == ['/usr/bin/otool', '-l', str(loader)]
        return output
    monkeypatch.setattr(d.subprocess, 'check_output', otool)
    roots = d._mac_cairo_runpaths(loader)
    assert roots == (loader.parent, inherited)
    assert d._resolve_mac_cairo_dependency('@rpath/' + local.name, loader, roots) == local
    assert d._resolve_mac_cairo_dependency('@rpath/libparent.1.dylib', loader, roots) == inherited / 'libparent.1.dylib'
    assert d._resolve_mac_cairo_dependency('@loader_path/' + local.name, loader, roots) == local
    assert d._resolve_mac_cairo_dependency(str(local), loader, roots) == local
    with pytest.raises(RuntimeError, match='searched:'):
        d._resolve_mac_cairo_dependency('@rpath/libmissing.dylib', loader, roots)
    with pytest.raises(RuntimeError, match='Unresolved Mac Cairo dependency'):
        d._resolve_mac_cairo_dependency('@executable_path/libmissing.dylib', loader, roots)


def test_mac_cairo_collector_follows_inherited_rpath(tmp_path, monkeypatch):
    """Mock Mach-O tools, exercise actual recursive collection and receipts."""
    cellar = tmp_path / 'Cellar'
    cairo = cellar / 'cairo/1/lib/libcairo.2.dylib'
    decoder = cellar / 'brotli/1/lib/libbrotlidec.1.dylib'
    common = decoder.parent / 'libbrotlicommon.1.dylib'
    for path in (cairo, decoder, common):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.name.encode())
        (path.parent.parent / 'LICENSE').write_text('fixture license')
    brew = tmp_path / 'brew'; brew.touch()
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d.shutil, 'which', lambda name: str(brew))
    def check_output(args, **kwargs):
        if args[0] == str(brew):
            return str(cellar if args[1] == '--cellar' else cairo.parent.parent)
        assert args[:2] == ('/usr/bin/lipo', '-archs')
        return 'arm64'
    monkeypatch.setattr(d.subprocess, 'check_output', check_output)
    monkeypatch.setattr(d, '_mac_cairo_runpaths', lambda p: (decoder.parent,) if p == cairo else ())
    original = {cairo: ['@rpath/' + decoder.name], decoder: ['@rpath/' + common.name], common: ['/usr/lib/libSystem.B.dylib']}
    relocated = {}
    def run(args, **kwargs):
        if args[0] == '/usr/bin/install_name_tool':
            relocated[Path(args[-1])] = [args[i+2] for i, value in enumerate(args) if value == '-change']
    monkeypatch.setattr(d.subprocess, 'run', run)
    monkeypatch.setattr(d, '_mac_cairo_dependencies', lambda path: original[path] if path in original else relocated[path])
    dest = tmp_path / 'native-cairo'
    d._collect_mac_cairo(dest)
    assert set(d._mac_cairo_receipt(dest)['packages']) == {p.name for p in original}
    assert relocated[dest / 'lib' / decoder.name] == ['@loader_path/' + common.name]


def test_mac_llama_policy_is_targeted_and_receipted(tmp_path):
    args = ['pip', 'wheel', '--no-deps', 'llama-cpp-python==0.3.19']
    prefix = ['/path/python']
    command = d._wheel_python_command(prefix, args, 'mac', mac_llama=True)
    assert command == [
        'env', 'CMAKE_ARGS=-DLLAMA_OPENSSL=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF',
        *prefix, '-B', '-I', '-m', *args]
    assert d._wheel_python_command(prefix, args, 'mac') == [
        *prefix, '-B', '-I', '-m', *args]
    with pytest.raises(RuntimeError):
        d._wheel_python_command(prefix, args, 'linux', mac_llama=True)
    requirements = (d._SERVER_ROOT / 'requirements.txt').read_text()
    assert d._mac_llama_requirement(requirements) == 'llama-cpp-python==0.3.19'
    for invalid in ('llama-cpp-python>=0.3.19', 'llama-cpp-python==0.3.19\nllama-cpp-python==0.3.20'):
        with pytest.raises(RuntimeError):
            d._mac_llama_requirement(invalid)
    producer = tmp_path / 'producer.py'
    producer.write_text('producer')
    common = {'sha256': 'hash', 'arch': 'arm64', 'python': '3.11.18'}
    assert d._environment_inputs(dict(common, platform='mac'), producer, requirements)['llama_cpp_cmake_args'] == d._MAC_LLAMA_CMAKE_ARGS
    assert 'llama_cpp_cmake_args' not in d._environment_inputs(dict(common, platform='linux', arch='x64'), producer, requirements)
    # The changed native wheel policy invalidates the full Mac wheelhouse,
    # not the independently acquired RuntimeEnv or other platform policies.
    mac = dict(common, platform='mac')
    assert '-DGGML_OPENMP=OFF' in d._environment_inputs(mac, producer, requirements)['llama_cpp_cmake_args']
    assert 'llama_cpp_cmake_args' not in d._runtime_only_inputs(mac, producer, requirements)
    assert '-DGGML_METAL=OFF' not in d._MAC_LLAMA_CMAKE_ARGS
    assert '-DGGML_ACCELERATE=OFF' not in d._MAC_LLAMA_CMAKE_ARGS


def test_completed_environment_cleanup_preserves_sealed_output(tmp_path, monkeypatch):
    import errno
    original_rmtree = d.shutil.rmtree
    messages, calls = [], []
    monkeypatch.setattr(d.time, 'sleep', lambda seconds: None)
    def persistent(path):
        calls.append(path)
        raise OSError(errno.ENOTEMPTY, 'directory not empty')
    monkeypatch.setattr(d.shutil, 'rmtree', persistent)
    output = tmp_path / 'CinterEnv.zip'
    with pytest.raises(OSError, match='directory not empty'):
        with d._environment_scratch(tmp_path, messages.append, prefix='assemble-', label='Build CinterEnv') as scratch:
            candidate = scratch / output.name
            candidate.write_bytes(b'sealed fixture')
            candidate.replace(output)
    assert output.read_bytes() == b'sealed fixture'
    assert len(calls) == 4 and scratch.exists()
    assert 'cleanup also failed' in messages[0] and str(scratch) in messages[0]
    with pytest.raises(RuntimeError, match='sealing failed') as error:
        with d._environment_scratch(tmp_path, messages.append, prefix='assemble-', label='Build RuntimeEnv'):
            raise RuntimeError('sealing failed')
    assert 'cleanup also failed' in error.value.__notes__[0]
    def denied(path):
        raise OSError(errno.EACCES, 'permission denied')
    monkeypatch.setattr(d.shutil, 'rmtree', denied)
    with pytest.raises(OSError, match='permission denied'):
        with d._environment_scratch(tmp_path, messages.append, prefix='assemble-', label='Build'):
            pass
    monkeypatch.setattr(d.shutil, 'rmtree', original_rmtree)


@pytest.mark.parametrize('previous_producer', [
    '086754acabc523dec2623c0684e9cf8eda437a49df5858e38c4da2fee9428895',
    '3af094f4c0d19800a5d3b590997b2232330e825734d984392a5ad0730f5d105d',
    '928820bc55124addf31a008c9a9e9476b0cf00e666e33d0edf9c6c4076c9cc68',
    'eee126d7e3304c1ab8d08c93c5058af05c4b30b17c0813baf1b90d78d4093500',
    'd2d75216ca032d687afe938d0d2ca0b549d1678792ffa8f3249f4ef55cbaa8f8',
    '38b0d4ddd62dd3982f7723cbe8659d3d26bef70c0033bab74cd3a8991f60919d',
    '5a06d003dd5d5195a195412ef0ffd70d2837fb119fbbd03a17c1ae4609a50302',
])
def test_build_reuses_verified_prior_candidate_and_assembles_remaining_profile(tmp_path, monkeypatch, previous_producer):
    import io
    import errno
    import zipfile
    root = tmp_path / 'output'
    work = tmp_path / 'work'; work.mkdir()
    profile = 'CinterEnv'
    previous = d._environment_archive(root, 'mac', 'arm64', profile)
    previous.parent.mkdir(parents=True)
    # Offline assembly control-flow fixture: tiny stand-in executable bytes,
    # not a claim of target Python installation or native acceptance.
    data = {'inputs': {'platform': 'mac', 'arch': 'arm64'},
            'wheels': {'CinterEnv': {}, 'RuntimeEnv': {}}}
    exe = tmp_path / 'fixture-exe'; exe.write_bytes(b'fixture interpreter'); exe.chmod(0o755)
    manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION, 'profile': profile,
                'inputs': data['inputs'], 'wheels': {}, 'producer_sha256': previous_producer,
                'complete_environment': False, 'files': {'python/bin/python': {
                    'sha256': d._runtime_digest(exe), 'size': exe.stat().st_size, 'mode': 0o755}}}
    def seal(path, metadata, content=exe):
        with zipfile.ZipFile(path, 'w') as archive:
            archive.write(content, 'python/bin/python')
            archive.writestr('manifest.json', json.dumps(metadata))
    seal(previous, manifest)
    assert d._verify_environment_archive(previous, data, profile) == manifest
    checksum = d._runtime_digest(previous)
    invalid = tmp_path / 'invalid.zip'
    seal(invalid, dict(manifest, producer_sha256='0'*64))
    with pytest.raises(RuntimeError, match='producer_sha256'):
        d._verify_environment_archive(invalid, data, profile)
    seal(invalid, dict(manifest, inputs={'platform': 'linux'}))
    with pytest.raises(RuntimeError, match='inputs'):
        d._verify_environment_archive(invalid, data, profile)
    corrupt = tmp_path / 'corrupt'; corrupt.write_bytes(b'corrupt interpreter'); corrupt.chmod(0o755)
    seal(invalid, manifest, corrupt)
    with pytest.raises(RuntimeError, match='member SHA mismatch'):
        d._verify_environment_archive(invalid, data, profile)
    commands = []
    def extract(_, python):
        target = python / 'bin/python'; target.parent.mkdir(parents=True)
        d.shutil.copy2(exe, target)
    api = {'_extract_portable': extract, '_binary': lambda python, system: python / 'bin/python'}
    class InstallFixture:
        def __init__(self, command, **kwargs):
            commands.append(command); self.stdout = io.StringIO('fixture install\n')
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def wait(self): return 0
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path / name)
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *target: (api, {'path': exe}, work, data))
    monkeypatch.setattr(d.subprocess, 'Popen', InstallFixture)
    monkeypatch.setattr(d.time, 'sleep', lambda seconds: None)
    original_rmtree = d.shutil.rmtree
    cleanup_attempts = []
    def busy(path):
        if Path(path).name.startswith('assemble-'):
            cleanup_attempts.append(path)
            if len(cleanup_attempts) == 1:
                raise OSError(errno.ENOTEMPTY, 'directory not empty')
        return original_rmtree(path)
    monkeypatch.setattr(d.shutil, 'rmtree', busy)
    log = io.StringIO()
    d._build_environments(root, 'mac', log)
    assert d._runtime_digest(previous) == checksum
    assert len(commands) == 2 and 'ensurepip' in commands[0] and 'pip' in commands[1]
    runtime = d._environment_archive(root, 'mac', 'arm64', 'RuntimeEnv')
    assert d._verify_environment_archive(runtime, data, 'RuntimeEnv')['producer_sha256'] == d._runtime_digest(Path(d.__file__))
    assert 'Reusing verified Python environment candidate' in log.getvalue()
    assert len(cleanup_attempts) == 2 and not list(work.glob('assemble-*'))
    d._stage_environments(root, 'mac', lambda msg: None)
    assert d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', profile)) == checksum
    monkeypatch.setattr(d.shutil, 'rmtree', original_rmtree)


def test_mac_ocr_collection_and_archive_upgrade(tmp_path, monkeypatch):
    """Exercise real collector/receipt/reseal logic with explicit Mach-O tool fixtures."""
    import io, os, zipfile
    cellar = tmp_path / 'Cellar'
    keg = cellar / 'tesseract/5.5.3'
    executable = keg / 'bin/tesseract'
    model = keg / 'share/tessdata/eng.traineddata'
    library = cellar / 'leptonica/1/lib/libleptonica.6.dylib'
    for path in (executable, model, model.parent / 'osd.traineddata', model.parent / 'configs/tsv', library):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.name.encode())
    (keg / 'LICENSE').write_text('fixture notice')
    (library.parent.parent / 'leptonica-license.txt').write_text('fixture Leptonica notice')
    brew = tmp_path / 'brew'; brew.touch()
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d.shutil, 'which', lambda name: str(brew))
    def check_output(args, **kwargs):
        if args[0] == str(brew):
            return str(cellar if args[1] == '--cellar' else keg)
        assert args[:2] == ('/usr/bin/lipo', '-archs')
        return 'arm64'
    monkeypatch.setattr(d.subprocess, 'check_output', check_output)
    monkeypatch.setattr(d, '_mac_cairo_runpaths', lambda p, *args: (library.parent,) if p == executable else ())
    original = {executable: ['@rpath/' + library.name], library: ['/usr/lib/libSystem.B.dylib']}
    relocated = {}
    def run(args, **kwargs):
        if args[0] == '/usr/bin/install_name_tool':
            relocated[Path(args[-1])] = [args[i+2] for i, value in enumerate(args) if value == '-change']
    monkeypatch.setattr(d.subprocess, 'run', run)
    monkeypatch.setattr(d, '_mac_cairo_dependencies', lambda path, **kwargs: original[path] if path in original else relocated[path])
    work = tmp_path / 'work'; work.mkdir()
    ocr = work / 'native-ocr'
    d._collect_mac_cairo(ocr, ocr=True)
    native_ocr = d._mac_cairo_receipt(ocr, ocr=True)
    assert set(native_ocr['packages']) == {'tesseract', 'eng.traineddata', 'osd.traineddata', 'configs/tsv', library.name}
    assert relocated[ocr / 'libexec/tesseract'] == ['@loader_path/../lib/' + library.name]
    assert (ocr / 'tessdata/eng.traineddata').read_bytes() == model.read_bytes()
    assert (ocr / 'bin/tesseract').read_bytes() == d._MAC_OCR_WRAPPER
    notice = 'licenses/leptonica/1/leptonica-license.txt'
    assert native_ocr['files'][notice] == d._runtime_digest(library.parent.parent / 'leptonica-license.txt')
    # Existing verified Cairo-only archive: preserve each installed member
    # exactly, except the authored launcher which must expose OCR.
    native = work / 'native-cairo'; (native / 'lib').mkdir(parents=True)
    (native / 'lib/libcairo.2.dylib').write_bytes(b'fixture Cairo')
    notice = native / 'licenses/cairo/1/LICENSE'; notice.parent.mkdir(parents=True); notice.write_text('fixture')
    cairo = {'schema': 'cinterforge.mac-cairo.v1', 'platform': 'mac', 'arch': 'arm64',
             'packages': {'libcairo.2.dylib': {'formula': 'cairo', 'version': '1', 'source_sha256': 'a'*64}},
             'files': {p.relative_to(native).as_posix(): d._runtime_digest(p) for p in native.rglob('*') if p.is_file()}}
    (native / 'receipt.json').write_text(json.dumps(cairo))
    wheel = work / 'CinterEnv/matplotlib-3.11.2-cp311-cp311-macosx_11_0_arm64.whl'
    wheel.parent.mkdir()
    with zipfile.ZipFile(wheel, 'w') as archive:
        for name in ('DejaVuSans.ttf', 'DejaVuSans-Bold.ttf', 'DejaVuSerif.ttf', 'DejaVuSansMono.ttf', 'LICENSE_DEJAVU'):
            archive.writestr('matplotlib/mpl-data/fonts/ttf/' + name, b'fixture ' + name.encode())
        archive.writestr('matplotlib/mpl-data/fonts/ttf/LICENSE_STIX', b'not selected')
    data = {'inputs': {'platform': 'mac', 'arch': 'arm64'},
            'wheels': {'CinterEnv': {wheel.name: d._runtime_digest(wheel)}, 'RuntimeEnv': {}},
            'native_cairo': cairo, 'native_ocr': native_ocr}
    base = {k: v for k, v in data.items() if k != 'native_ocr'}
    root = tmp_path / 'output'
    tree = tmp_path / 'old/python'; (tree / 'bin').mkdir(parents=True)
    exe = tree / 'bin/python'; exe.write_bytes(b'fixture interpreter'); exe.chmod(0o755)
    d.shutil.copytree(native, tree / 'native/cairo')
    d._write_mac_environment_entrypoint(tree)
    before = {}
    for profile in d._ENVIRONMENT_PROFILES:
        output = d._environment_archive(root, 'mac', 'arm64', profile)
        output.parent.mkdir(parents=True, exist_ok=True)
        manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION, 'profile': profile,
                    'inputs': data['inputs'], 'wheels': data['wheels'][profile], 'producer_sha256': '1059e2f4d9493f6e508d9914e714d5ac22bf887a74886e81b977498e00376c2c',
                    'complete_environment': False, 'native_cairo': cairo, 'entrypoint': d._LINUX_ENV_ENTRYPOINT, 'files': {}}
        with zipfile.ZipFile(output, 'w') as archive:
            for path in tree.rglob('*'):
                if path.is_file():
                    name = path.relative_to(tree.parent).as_posix()
                    manifest['files'][name] = {'sha256': d._runtime_digest(path), 'size': path.stat().st_size, 'mode': path.stat().st_mode & 0o777}
                    archive.write(path, name)
            archive.writestr('manifest.json', json.dumps(manifest))
        before[profile] = d._verify_environment_archive(output, base, profile)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path / name)
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *target: ({}, {}, work, data))
    def unexpected(*args, **kwargs):
        pytest.fail('must not install Python again')
    monkeypatch.setattr(d.subprocess, 'Popen', unexpected)
    log = io.StringIO()
    d._build_environments(root, 'mac', log)
    assert log.getvalue().count('Reusing verified installed Python tree and adding Mac OCR') == 2
    d._stage_environments(root, 'mac', lambda msg: None)
    for profile in d._ENVIRONMENT_PROFILES:
        path = d._environment_archive(root, 'mac', 'arm64', profile)
        manifest = d._verify_environment_archive(path, data, profile)
        assert manifest['native_ocr'] == native_ocr
        for name, entry in before[profile]['files'].items():
            if name != d._LINUX_ENV_ENTRYPOINT:
                assert manifest['files'][name] == entry
        assert manifest['files'][d._LINUX_ENV_ENTRYPOINT] != before[profile]['files'][d._LINUX_ENV_ENTRYPOINT]
        assert d._runtime_digest(path) == d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', profile))
    # Upgrade the now-verified OCR archives with the actual receipted wheel
    # subset. The previous interpreter, Cairo and OCR bytes must not change.
    before_fonts = {profile: d._verify_environment_archive(d._environment_archive(root, 'mac', 'arm64', profile), data, profile)
                    for profile in d._ENVIRONMENT_PROFILES}
    receipt, payload = d._mac_font_payload(work, data['wheels']['CinterEnv'])
    assert set(payload) == {'fonts.conf', 'faces/DejaVuSans.ttf', 'faces/DejaVuSans-Bold.ttf',
                            'faces/DejaVuSerif.ttf', 'faces/DejaVuSansMono.ttf', 'licenses/LICENSE_DEJAVU'}
    data['native_fonts'] = receipt
    d._build_environments(root, 'mac', log)
    assert log.getvalue().count('Reusing verified installed Python tree and adding Mac fonts') == 2
    d._stage_environments(root, 'mac', lambda msg: None)
    for profile in d._ENVIRONMENT_PROFILES:
        path = d._environment_archive(root, 'mac', 'arm64', profile)
        manifest = d._verify_environment_archive(path, data, profile)
        assert manifest['native_fonts'] == receipt
        for name, entry in before_fonts[profile]['files'].items():
            if name != d._LINUX_ENV_ENTRYPOINT:
                assert manifest['files'][name] == entry
        with zipfile.ZipFile(path) as archive:
            assert archive.read(d._LINUX_ENV_ENTRYPOINT) == d._MAC_FONT_ENV_LAUNCHER
            for name, content in payload.items():
                assert archive.read('python/native/fonts/' + name) == content
        assert d._runtime_digest(path) == d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', profile))
    # The native relocation recipe upgrades an already verified fonts archive
    # without touching its acquired wheelhouse or reinstalling Python.
    before_relocation = {profile: d._verify_environment_archive(d._environment_archive(root, 'mac', 'arm64', profile), data, profile)
                         for profile in d._ENVIRONMENT_PROFILES}
    data['mac_native_relocation'] = True
    d._build_environments(root, 'mac', log)
    assert log.getvalue().count('Reusing verified installed Python tree and adding Mac native path relocation') == 2
    d._stage_environments(root, 'mac', lambda msg: None)
    for profile in d._ENVIRONMENT_PROFILES:
        output = d._environment_archive(root, 'mac', 'arm64', profile)
        manifest = d._verify_environment_archive(output, data, profile)
        assert manifest['files'] == before_relocation[profile]['files']
        assert manifest['mac_native_relocation'] == {'schema': d._MAC_RELOCATION_SCHEMA, 'files': {}}
        assert d._runtime_digest(output) == d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', profile))
    # Extend the already sealed v1 CinterEnv receipt; leave the verified
    # RuntimeEnv archive byte-identical and avoid installing packages again.
    old_cinter = d._environment_archive(root, 'mac', 'arm64', 'CinterEnv')
    old_runtime = d._environment_archive(root, 'mac', 'arm64', 'RuntimeEnv')
    runtime_sha = d._runtime_digest(old_runtime)
    data['mac_native_relocation_extended'] = True
    with pytest.raises(RuntimeError, match='relocation receipt missing'):
        d._verify_environment_archive(old_cinter, data, 'CinterEnv')
    d._build_environments(root, 'mac', log)
    assert 'Reusing verified installed Python tree and adding Mac extended native path relocation' in log.getvalue()
    assert d._verify_environment_archive(old_cinter, data, 'CinterEnv')['mac_native_relocation']['schema'] == d._MAC_RELOCATION_EXTENDED_SCHEMA
    assert d._runtime_digest(old_runtime) == runtime_sha
    d._stage_environments(root, 'mac', lambda msg: None)
    assert d._runtime_digest(old_cinter) == d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', 'CinterEnv'))
    with pytest.raises(RuntimeError, match='source wheel SHA-256 mismatch'):
        d._mac_font_payload(work, {wheel.name: 'a'*64})
    (ocr / 'tessdata/eng.traineddata').write_bytes(b'corrupt')
    with pytest.raises(RuntimeError, match='Mac OCR native inventory mismatch'):
        d._mac_cairo_receipt(ocr, ocr=True)


def test_mac_leptonica_missing_notice_recovery(tmp_path, monkeypatch):
    """Recover only the exact installed formula source; fail on corrupt or wrong-version source."""
    import io, tarfile
    keg = tmp_path / 'Cellar/leptonica/1.87.0_1'
    recipe = keg / '.brew/leptonica.rb'; recipe.parent.mkdir(parents=True)
    source = tmp_path / 'source.tar.gz'
    notice = b'fixture upstream license text'
    member = 'leptonica-1.87.0/leptonica-license.txt'
    with tarfile.open(source, 'w:gz') as archive:
        entry = tarfile.TarInfo(member); entry.size = len(notice)
        archive.addfile(entry, io.BytesIO(notice))
    url = 'https://github.com/DanBloomberg/leptonica/releases/download/1.87.0/leptonica-1.87.0.tar.gz'
    digest = d._runtime_digest(source)
    recipe.write_text(f'class Leptonica < Formula\n  url "{url}"\n  sha256 "{digest}"\nend\n')
    calls = []
    def retrieve(actual_url, dest):
        calls.append(actual_url)
        d.shutil.copy2(source, dest)
    monkeypatch.setattr(d.urllib.request, 'urlretrieve', retrieve)
    destination = tmp_path / 'native-ocr/licenses/leptonica/1.87.0_1'
    copied = d._recover_mac_leptonica_notice(keg, destination)
    assert calls == [url] and copied.read_bytes() == notice
    assert json.loads((destination / 'source.json').read_text()) == {
        'url': url, 'sha256': digest, 'installed_formula_sha256': d._runtime_digest(recipe), 'member': member}
    source.write_bytes(b'corrupt source')
    with pytest.raises(RuntimeError, match='SHA-256 mismatch'):
        d._recover_mac_leptonica_notice(keg, destination)
    assert copied.read_bytes() == notice
    recipe.write_text(recipe.read_text().replace('1.87.0', '1.88.0'))
    with pytest.raises(RuntimeError, match='URL/SHA-256 mismatch'):
        d._recover_mac_leptonica_notice(keg, destination)
    recipe.unlink()
    with pytest.raises(RuntimeError, match='installed formula provenance'):
        d._recover_mac_leptonica_notice(keg, destination)
    assert calls == [url, url]



def test_mac_native_inventory_arm64_and_universal(tmp_path):
    """Explicit Mach-O load-command fixtures, not actual Mac execution."""
    import struct
    def path_command(kind, name, dylib=True):
        offset = 24 if dylib else 12
        raw = name.encode() + b'\0'
        size = (offset + len(raw) + 7) & ~7
        return (struct.pack('<III', kind, size, offset) + bytes(offset - 12) + raw).ljust(size, b'\0')
    def image(*commands, cpu=0x0100000c):
        body = b''.join(commands)
        return struct.pack('<8I', 0xfeedfacf, cpu, 0, 6, len(commands), len(body), 0, 0) + body
    def minimum(major):
        return struct.pack('<6I', 0x32, 24, 1, major << 16, 0, 0)
    lib = tmp_path / 'lib'; lib.mkdir()
    (lib / 'liblocal.dylib').write_bytes(image(minimum(12)))
    (lib / 'libuse.dylib').write_bytes(image(minimum(27),
        path_command(0x8000001c, '@loader_path', False),
        path_command(0xc, '@rpath/liblocal.dylib'),
        path_command(0xc, '/usr/lib/libSystem.B.dylib'),
        path_command(0xc, '/opt/homebrew/lib/libmissing.dylib'),
        path_command(0x80000018, '@rpath/libunresolved.dylib')))
    arm = image(minimum(15)); intel = image(minimum(10), cpu=0x01000007)
    fat = (struct.pack('>II', 0xcafebabe, 2) +
           struct.pack('>IIIII', 0x01000007, 0, 64, len(intel), 0) +
           struct.pack('>IIIII', 0x0100000c, 0, 128, len(arm), 0)).ljust(64, b'\0')
    (lib / 'universal.so').write_bytes((fat + intel).ljust(128, b'\0') + arm)
    (lib / 'intel.so').write_bytes(intel)
    (lib / 'text.txt').write_text('not Mach-O')
    audit = d._audit_mac_native_tree(tmp_path)
    assert audit['maximum_recorded_minimum_os'] == [27, 0, 0]
    assert audit['images']['lib/universal.so']['minimum_os'] == [15, 0, 0]
    assert {issue['image'] for issue in audit['issues']} == {'lib/libuse.dylib', 'lib/intel.so'}
    assert audit['unresolved_runpaths'] == [{'image': 'lib/libuse.dylib', 'path': '@rpath/libunresolved.dylib', 'weak': True}]
    # A fat binary's non-ARM64 slice and overall extent are unchanged by
    # the ARM64-only command removal before native re-signing.
    arm = image(minimum(15), path_command(0x8000001c, '/opt/vendor/lib', False), path_command(0x8000001c, '/opt/vendor/lib', False))
    fat = (struct.pack('>II', 0xcafebabe, 2) +
           struct.pack('>IIIII', 0x01000007, 0, 64, len(intel), 0) +
           struct.pack('>IIIII', 0x0100000c, 0, 128, len(arm), 0)).ljust(64, b'\0')
    universal = lib / 'universal.so'
    original = (fat + intel).ljust(128, b'\0') + arm
    universal.write_bytes(original)
    d._mac_macho_load_commands(universal, remove_rpaths=['/opt/vendor/lib'])
    assert universal.read_bytes()[:128] == original[:128]
    assert universal.stat().st_size == len(original)
    assert d._mac_macho_load_commands(universal)['rpaths'] == []
    assert d._mac_macho_load_commands(universal)['minimum_os'] == [15, 0, 0]
    with pytest.raises(RuntimeError, match='non-external Mach-O runpath'):
        d._mac_macho_load_commands(universal, remove_rpaths=['@loader_path'])
    (lib / 'bad.so').write_bytes(image(minimum(12))[:-4])
    with pytest.raises(RuntimeError, match='Invalid Mach-O load command table'):
        d._audit_mac_native_tree(tmp_path)



def test_mac_native_relocation_duplicate_runpaths_and_record(tmp_path, monkeypatch):
    """Edit real load-command bytes; signing is mocked, not Mac acceptance."""
    import base64, csv, struct
    def path_command(kind, value, start):
        raw = value.encode() + b'\0'
        size = (start + len(raw) + 7) & ~7
        return (struct.pack('<III', kind, size, start) + bytes(start - 12) + raw).ljust(size, b'\0')
    minimum = struct.pack('<6I', 0x32, 24, 1, 12 << 16, 0, 0)
    external = path_command(0x8000001c, '/opt/upstream/lib', 12)
    local = path_command(0x8000001c, '@loader_path', 12)
    load = path_command(0xc, '/usr/lib/libSystem.B.dylib', 24)
    body = minimum + external + local + external + load
    original = struct.pack('<8I', 0xfeedfacf, 0x0100000c, 0, 6, 5, len(body), 0, 0) + body + b'unchanged binary payload'
    site = tmp_path / d._MAC_SITE
    image = site / 'sample/libsample.dylib'; image.parent.mkdir(parents=True); image.write_bytes(original)
    def wheel_hash(data):
        return 'sha256=' + base64.urlsafe_b64encode(bytes.fromhex(data)).decode().rstrip('=')
    before = d._runtime_digest(image)
    record = site / 'sample-1.dist-info/RECORD'; record.parent.mkdir(); record.write_text(f'sample/libsample.dylib,{wheel_hash(before)},{len(original)}\n')
    overlap = site / 'other-1.dist-info/RECORD'; overlap.parent.mkdir(); overlap.write_text('sample/libsample.dylib,sha256=not-the-installed-file,42\n')
    original_overlap = overlap.read_bytes()
    ocr = tmp_path / d._MAC_OCR_RELOCATABLE; ocr.parent.mkdir(parents=True); ocr.write_bytes(original)
    calls = []
    def run(args, **kwargs):
        assert args[0] == '/usr/bin/codesign'
        calls.append(args)
    monkeypatch.setattr(d.subprocess, 'run', run)
    result = d._mac_relocate_native_tree(tmp_path, lambda msg: None)
    relative = image.relative_to(tmp_path).as_posix()
    assert result['files'][relative]['before'] == before
    assert result['files'][relative]['after'] == d._runtime_digest(image)
    assert result['files'][d._MAC_OCR_RELOCATABLE]['before'] == before
    assert d._mac_macho_load_commands(image)['rpaths'] == ['@loader_path']
    assert d._mac_macho_load_commands(image)['minimum_os'] == [12, 0, 0]
    assert image.read_bytes()[-len(b'unchanged binary payload'):] == b'unchanged binary payload'
    assert len(image.read_bytes()) == len(original)
    assert list(csv.reader(record.read_text().splitlines())) == [['sample/libsample.dylib', wheel_hash(d._runtime_digest(image)), str(len(original))]]
    assert overlap.read_bytes() == original_overlap
    assert len(calls) == 4
    assert d._audit_mac_native_tree(tmp_path)['issues'] == []
    # Re-run does not sign or rewrite unchanged binaries.
    assert d._mac_relocate_native_tree(tmp_path, lambda msg: None)['files'] == {}
    # Reject an altered or ownerless installed wheel, not silently bless it.
    image.write_bytes(original)
    record.unlink()
    with pytest.raises(RuntimeError, match='missing matching wheel RECORD owners'):
        d._mac_relocate_native_tree(tmp_path, lambda msg: None)


def test_mac_native_plan_uses_owner_specific_libraries(tmp_path):
    """Use actual audited package layouts; do not resolve by global basename."""
    site = d._MAC_SITE
    def add(name, content=b'fixture'):
        path = tmp_path / (site + name); path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(content)
        return site + name
    alias = add('pymeshlab/Frameworks/QtCore.framework/QtCore')
    canonical = add('pymeshlab/Frameworks/QtCore.framework/Versions/5/QtCore')
    mesh = add('pymeshlab/Frameworks/libpcre2-16.0.dylib')
    torch = add('torch/lib/libtorch_cpu.dylib')
    vision = add('torchvision/_C.so')
    open3d = add('open3d/cpu/open3d_torch_ops.dylib')
    omp = add('open3d/libomp.dylib')
    decoy = add('other/libtensorflow_framework.2.dylib')
    tf = add('open3d/cpu/open3d_tf_ops.dylib')
    images = {name: {'arm64': True} for name in (alias, canonical, mesh, torch, vision, open3d, omp, decoy, tf)}
    audit = {'images': images, 'issues': [
        {'image': alias, 'reason': 'external or missing direct dependency', 'path': '@loader_path/../../../libpcre2-16.0.dylib'},
        {'image': open3d, 'reason': 'external or missing direct dependency', 'path': '/opt/homebrew/opt/libomp/lib/libomp.dylib'},
        {'image': vision, 'reason': 'external LC_RPATH', 'path': '/Users/runner/lib'}],
        'unresolved_runpaths': [
            {'image': vision, 'path': '@rpath/libtorch_cpu.dylib'},
            {'image': tf, 'path': '@rpath/libtensorflow_framework.2.dylib'}]}
    plan = d._mac_native_relocation_plan(tmp_path, audit)
    assert plan[alias]['changes'] == {'@loader_path/../../../libpcre2-16.0.dylib': '@loader_path/../libpcre2-16.0.dylib'}
    assert plan[open3d]['changes'] == {'/opt/homebrew/opt/libomp/lib/libomp.dylib': '@loader_path/../libomp.dylib'}
    assert plan[vision] == {'remove_rpaths': ['/Users/runner/lib'], 'changes': {'@rpath/libtorch_cpu.dylib': '@loader_path/../torch/lib/libtorch_cpu.dylib'}}
    assert tf not in plan
    (tmp_path / alias).write_bytes(b'not the canonical framework image')
    assert alias not in d._mac_native_relocation_plan(tmp_path, audit)


def test_mac_framework_signing_uses_verified_standalone_image(tmp_path, monkeypatch):
    """codesign bundle discovery must not see flattened framework ancestors."""
    root = tmp_path / 'assemble' / 'python'
    path = root / d._MAC_SITE / 'pymeshlab/Frameworks/QtCore.framework/QtCore'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'original image')
    path.chmod(0o755)
    calls = []
    def run(args, **kwargs):
        image = Path(args[-1])
        assert image.name == path.name
        assert image.parent.parent == root.parent
        assert not any(p.name.endswith('.framework') for p in image.parents)
        assert path.read_bytes() == b'original image'
        assert kwargs['check']
        calls.append(args)
        if '--sign' in args:
            image.write_bytes(b'signed image')
        else:
            assert '--verify' in args and '--strict' in args
            assert image.read_bytes() == b'signed image'
    monkeypatch.setattr(d.subprocess, 'run', run)
    d._mac_sign_relocated_image(path, root, lambda msg: None)
    assert len(calls) == 2
    assert path.read_bytes() == b'signed image'
    assert path.stat().st_mode & 0o777 == 0o755
    assert list(root.parent.glob('sign-image-*')) == []
    # Failed verification must not copy the unverified signature back.
    path.write_bytes(b'original image')
    def fail_verify(args, **kwargs):
        run(args, **kwargs)
        if '--verify' in args:
            raise d.subprocess.CalledProcessError(1, args, stderr='invalid signature')
    monkeypatch.setattr(d.subprocess, 'run', fail_verify)
    with pytest.raises(d.subprocess.CalledProcessError, match='returned non-zero'):
        d._mac_sign_relocated_image(path, root, lambda msg: None)
    assert path.read_bytes() == b'original image'
    assert list(root.parent.glob('sign-image-*')) == []


def test_mac_extended_relocation_exact_owners_and_receipt_chain(tmp_path):
    site = d._MAC_SITE
    pool = site + 'numba/np/ufunc/omppool.cpython-311-darwin.so'
    omp = site + 'torch/lib/libomp.dylib'
    sharp = site + 'PIL/.dylibs/libsharpyuv.0.dylib'
    webps = [site + 'pymeshlab/Frameworks/' + x for x in
             ('libwebp.7.dylib', 'libwebpdemux.2.dylib', 'libwebpmux.3.dylib')]
    tf = site + 'open3d/cpu/open3d_tf_ops.dylib'
    decoy = site + 'other/libomp.dylib'
    audit = {'images': {n: {'arm64': True} for n in (pool, omp, sharp, *webps, tf, decoy)},
             'issues': [], 'unresolved_runpaths': [
                 {'image': pool, 'path': '@rpath/libomp.dylib'},
                 *[{'image': n, 'path': '@rpath/libsharpyuv.0.dylib'} for n in webps],
                 {'image': tf, 'path': '@rpath/libtensorflow_framework.2.dylib'}]}
    assert not d._mac_native_relocation_plan(tmp_path, audit)
    plan = d._mac_native_relocation_plan(tmp_path, audit, extended=True)
    assert set(plan) == {pool, *webps}
    assert plan[pool]['changes'] == {'@rpath/libomp.dylib': '@loader_path/../../../torch/lib/libomp.dylib'}
    assert all(plan[n]['changes'] == {'@rpath/libsharpyuv.0.dylib': '@loader_path/../../PIL/.dylibs/libsharpyuv.0.dylib'} for n in webps)
    audit['images'].pop(omp)
    assert pool not in d._mac_native_relocation_plan(tmp_path, audit, extended=True)
    audit['images'][sharp]['arm64'] = False
    assert not d._mac_native_relocation_plan(tmp_path, audit, extended=True)
    # Earlier receipt entries are carried through even if their binaries or
    # their wheel RECORD rows receive another transformation.
    rec = site + 'numba-0.59.1.dist-info/RECORD'
    old = {'schema': d._MAC_RELOCATION_SCHEMA, 'files': {
        pool: {'before': 'a'*64, 'after': 'b'*64, 'old_size': 100,
               'changes': {'@rpath/libc++.1.dylib': '/usr/lib/libc++.1.dylib'}, 'remove_rpaths': ['/tmp/old']},
        rec: {'before': 'c'*64, 'after': 'd'*64, 'record': True},
        d._MAC_OCR_RELOCATABLE: {'before': 'e'*64, 'after': 'f'*64}}}
    delta = {pool: dict(plan[pool], before='b'*64, after='1'*64, old_size=110),
             rec: {'before': 'd'*64, 'after': '2'*64, 'record': True}}
    merged = d._merge_mac_relocation(old, delta, extended=True)
    assert merged['schema'] == d._MAC_RELOCATION_EXTENDED_SCHEMA
    assert merged['files'][pool] == {'before': 'a'*64, 'after': '1'*64, 'old_size': 100,
                                    'changes': {'@rpath/libc++.1.dylib': '/usr/lib/libc++.1.dylib', **plan[pool]['changes']},
                                    'remove_rpaths': ['/tmp/old']}
    assert merged['files'][rec] == {'before': 'c'*64, 'after': '2'*64, 'record': True}
    assert merged['files'][d._MAC_OCR_RELOCATABLE] == old['files'][d._MAC_OCR_RELOCATABLE]
    delta[pool]['before'] = '0'*64
    with pytest.raises(RuntimeError, match='receipt chain mismatch'):
        d._merge_mac_relocation(old, delta, extended=True)
    compile(d._MAC_NUMBA_OMP_PROBE, '<numba probe>', 'exec')
    compile(d._MAC_MESHLAB_PROBE, '<meshlab probe>', 'exec')


def test_environment_beta_optional_edges_are_exact_and_not_runtime_exemptions():
    edges = d._mac_optional_backend_edges()
    assert len(edges) == 33
    audit = {'issues': [], 'unresolved_runpaths': [{'image': i, 'path': p, 'weak': False} for i,p in sorted(edges)],
             'maximum_recorded_minimum_os': [27, 2, 0]}
    status = d._environment_native_status('mac', 'CinterEnv', audit)
    assert status['static_native_audit'] == 'known-optional-backends-only'
    assert len(status['unavailable_optional_backend_edges']) == 33
    assert status['maximum_recorded_minimum_os'] == [27, 2, 0]
    with pytest.raises(RuntimeError, match='unexpected'):
        d._environment_native_status('mac', 'RuntimeEnv', audit)
    with pytest.raises(RuntimeError, match='unexpected'):
        d._environment_native_status('mac', 'CinterEnv', dict(audit, issues=[{'reason': 'external LC_RPATH'}]))
    with pytest.raises(RuntimeError, match='unexpected'):
        d._environment_native_status('mac', 'CinterEnv', dict(audit, unresolved_runpaths=[{'image': d._MAC_SITE+'other.so', 'path': '@rpath/libsox.dylib'}]))
    assert d._environment_native_status('mac', 'RuntimeEnv', dict(audit, unresolved_runpaths=[]))['static_native_audit'] == 'clean'
    assert d._environment_native_status('linux', 'RuntimeEnv')['static_native_audit'] == 'not-run'


@pytest.mark.parametrize('profile', ['CinterEnv', 'RuntimeEnv'])
def test_environment_receipt_bound_to_staged_and_built_bytes(tmp_path, monkeypatch, profile):
    import zipfile
    system, arch = 'linux', 'x64'
    data = {'inputs': {'platform': system, 'arch': arch}, 'wheels': {profile: {}}}
    exe = tmp_path / 'exe'; exe.write_bytes(b'fixture'); exe.chmod(0o755)
    manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION, 'profile': profile,
                'inputs': data['inputs'], 'wheels': {}, 'producer_sha256': '69ce4c722993a9b6f09d3f48fa7b1b1cf6ae77b2bfedc811b10a370ed19f953a',
                'complete_environment': False, 'files': {'python/bin/python': {'mode': 0o755, 'size': exe.stat().st_size, 'sha256': d._runtime_digest(exe)}}}
    built = d._environment_archive(tmp_path, system, arch, profile)
    staged = d._environment_archive(tmp_path/'Staged'/d.RUNTIME_VERSION, system, arch, profile)
    built.parent.mkdir(parents=True); staged.parent.mkdir(parents=True)
    with zipfile.ZipFile(built, 'w') as z:
        z.write(exe, 'python/bin/python'); z.writestr('manifest.json', json.dumps(manifest))
    d.shutil.copy2(built, staged)
    with pytest.raises(RuntimeError, match='Missing environment Test receipt'):
        d._verified_environment_acceptance(tmp_path, system, arch, profile, data)
    # Scope/identity fixture only: actual receipts are emitted by target Test.
    receipt = d._environment_acceptance(tmp_path, system, arch, profile, staged, d._runtime_digest(staged), d._environment_native_status(system, profile))
    path = d._environment_test_receipt(tmp_path, system, arch, profile)
    d._write_environment_json(path, receipt)
    if profile == 'RuntimeEnv':
        with pytest.raises(RuntimeError, match='Missing Standard Brain conversation Test receipt'):
            d._verified_environment_acceptance(tmp_path, system, arch, profile, data)
        receipt['passed_probes'].append(d._DIALOGUE_SMOKE_PROBE)
        d._write_environment_json(path, receipt)
        with pytest.raises(RuntimeError, match='Missing CraftU compile/play Test receipt'):
            d._verified_environment_acceptance(tmp_path, system, arch, profile, data)
        receipt['passed_probes'].extend((d._CRAFTU_SMOKE_PROBE, d._DIALOGUE_SMOKE_PROBE))
        d._write_environment_json(path, receipt)
        from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
        with pytest.raises(RuntimeError, match='no verified IF toolchain'):
            d._verified_environment_acceptance(tmp_path, system, arch, profile, data)
        monkeypatch.setattr(ifp, 'validate_environment', lambda *args: None)
    assert d._verified_environment_acceptance(tmp_path, system, arch, profile, data) == (staged, receipt)
    if profile == 'RuntimeEnv':
        monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
        monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
        monkeypatch.setattr(d, '_profile_inputs', lambda *args: (None, None, None, data))
        monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda *args: tmp_path)
        monkeypatch.setattr(d, 'application_root', lambda: tmp_path/'Application')
        def no_rebuild(*args):
            pytest.fail('Current verified bytes must not cause a dependency rebuild')
        monkeypatch.setattr(d, 'server_lifecycle', no_rebuild)
        source = d._craftu_source(tmp_path)
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text('fixture CraftU source')
        receipt['craftu_sha256'] = d._runtime_digest(source)
        d._write_environment_json(path, receipt)
        original = built.read_bytes()
        receipt_bytes = path.read_bytes()
        # Interrupted/corrupt Build or Stage: restore the exact accepted bytes.
        # The real owner Test gate skips current acceptance, so no native
        # interpreter is required for these archive/receipt fixtures.
        for damaged in (built, staged):
            damaged.write_bytes(b'interrupted generated ZIP')
            assert d.prepare_runtimeenv(system, offline=True) == (staged, receipt)
            assert built.read_bytes() == staged.read_bytes() == original
            assert path.read_bytes() == receipt_bytes
        stamps = [p.stat().st_mtime_ns for p in (built, staged, path)]
        assert d.prepare_runtimeenv(system, offline=True) == (staged, receipt)
        assert [p.stat().st_mtime_ns for p in (built, staged, path)] == stamps
        # A newer valid Build with a different digest cannot be overwritten by
        # the old accepted Stage. Stage it and require actual owner acceptance.
        exe.write_bytes(b'new verified fixture bytes')
        manifest['files']['python/bin/python'].update(size=exe.stat().st_size, sha256=d._runtime_digest(exe))
        with zipfile.ZipFile(built, 'w') as z:
            z.write(exe, 'python/bin/python'); z.writestr('manifest.json', json.dumps(manifest))
        new_bytes = built.read_bytes()
        assert new_bytes != original
        # Substitute only the execution boundary, not the archive or receipt
        # validation. Deliberate failed native execution must not be accepted.
        monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
        monkeypatch.setattr(d.platform, 'machine', lambda: 'x86_64')
        def reject_execution(*args):
            assert not path.exists()
            raise RuntimeError('fixture stops before native execution')
        monkeypatch.setattr(d, '_extract_environment_for_acceptance', reject_execution)
        with pytest.raises(RuntimeError, match='fixture stops before native execution'):
            d.prepare_runtimeenv(system, offline=True)
        assert built.read_bytes() == staged.read_bytes() == new_bytes
        assert not path.exists()
        # A receipt from the previous ZIP is still rejected, not rewritten.
        d._write_environment_json(path, receipt)
        with pytest.raises(RuntimeError, match='Stale environment Test receipt'):
            d._verified_environment_acceptance(tmp_path, system, arch, profile, data)
    else:
        d._write_environment_json(path, dict(receipt, archive_sha256='0'*64))
        with pytest.raises(RuntimeError, match='Stale environment Test receipt'):
            d._verified_environment_acceptance(tmp_path, system, arch, profile, data)


def test_server_sdk_chat_agent_required_in_source_and_stage(tmp_path, monkeypatch):
    from cf.build_cinterforge.runtime import server_sdk
    source = tmp_path/'Repo/ServerSDK'
    source.mkdir(parents=True)
    (source/'__init__.py').write_text('')
    monkeypatch.setattr(server_sdk, 'REPO', source.parent)
    root = tmp_path/'Output'
    with pytest.raises(ValueError, match='missing Java/ChatAgent.java'):
        server_sdk.main('build', root=root)
    agent = source/'Java/ChatAgent.java'
    agent.parent.mkdir()
    agent.write_bytes(b'agent source')
    with pytest.raises(ValueError, match='missing Java/Events.py'):
        server_sdk.main('build', root=root)
    events = agent.parent/'Events.py'
    events.write_text('# stale parser\n')
    with pytest.raises(ValueError, match='lacks native_chat_event'):
        server_sdk.main('build', root=root)
    events.write_text('def native_chat_event(line, token): pass\n')
    server_sdk.main('build', root=root)
    server_sdk.main('stage', root=root)
    assert server_sdk.verified_stage(root)['Java/ChatAgent.java'] == agent.read_bytes()
    # Even a self-consistent older artifact must not authorize Stage.
    built = root/'Build/ServerSDK'
    (built/'Java/ChatAgent.java').unlink()
    manifest = json.loads((built/'Manifest.json').read_text())
    del manifest['files']['Java/ChatAgent.java']
    (built/'Manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='missing Java/ChatAgent.java'):
        server_sdk.main('stage', root=root)
    # A present but obsolete parser can also have a valid manifest.
    server_sdk.main('build', root=root)
    obsolete = built/'Java/Events.py'
    obsolete.write_text('# stale parser\n')
    manifest = json.loads((built/'Manifest.json').read_text())
    import hashlib
    manifest['files']['Java/Events.py'] = hashlib.sha256(obsolete.read_bytes()).hexdigest()
    (built/'Manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='lacks native_chat_event'):
        server_sdk.main('stage', root=root)


def test_server_lifecycle_endstone_candidate_failure_blocks_full_publish(tmp_path, monkeypatch):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    from cf.ifserver.maintenance.install import rivescript_install
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    calls = []
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    monkeypatch.setattr(d, '_endstone_provider', lambda: {'setup': lambda *a: None})
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
    monkeypatch.setattr(d, "_run_if_producer", lambda phase, *args: calls.append("if-"+phase))
    monkeypatch.setattr(d, "_selected_environment_targets", lambda *args: [("mac", "arm64")])
    monkeypatch.setattr(d, "_profile_inputs", lambda *args: (None,None,None,{}))
    monkeypatch.setattr(d, "_verify_environment_archive", lambda *args: {})
    monkeypatch.setattr(ifp, "require_browser_build_inputs", lambda: None)
    monkeypatch.setattr(ifp, "seal", lambda *args: calls.append("seal-if"))
    monkeypatch.setattr(ifp, "validate_environment", lambda *args: None)
    monkeypatch.setattr(ifp, "stage", lambda *args: calls.append("stage-if"))
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, '_environment_bases', lambda target, log: calls.append('setup') or {})
    monkeypatch.setattr(d, '_provision_python_wheels', lambda bases, log, **kwargs: [{'inputs': {'platform': 'mac'}}])
    monkeypatch.setattr(d, '_build_environments', lambda *args: calls.append('build'))
    monkeypatch.setattr(d, '_stage_environments', lambda *args: calls.append('stage'))
    monkeypatch.setattr(d, '_test_environments', lambda *args: calls.append('test'))
    monkeypatch.setattr(d, '_publish_environments', lambda root, target, channel, report: calls.append(('publish',target,channel)))
    def fail(*args):
        raise RuntimeError('standalone candidate unavailable')
    monkeypatch.setattr(d, '_build_runtime_candidate', fail)
    monkeypatch.setattr(d, '_verify_runtime_candidate', fail)
    assert d.server_lifecycle(['all','mac','publish','beta']) == 1
    assert calls == ['setup', 'if-setup', 'if-build', 'build', 'seal-if']
    assert not (tmp_path / 'ServerSDK/Stage/ServerSDK').exists()
    log = tmp_path / 'CinterForge/Logs/CinterForgeServer/Lifecycle/all-mac.log'
    assert 'standalone candidate unavailable' in log.read_text()


def test_runtimeenv_scoped_lifecycle_does_not_build_other_products(tmp_path, monkeypatch):
    native = tmp_path / 'CinterForge'
    monkeypatch.setenv('CINTERFORGE_ROOT', str(native))
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    from cf.ifserver.maintenance.install import rivescript_install
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    calls = []
    def pull(builds, *, pull):
        assert pull
        calls.append("endstone-pull")
    monkeypatch.setattr(d, "_endstone_provider", lambda: {"endstone_inputs": pull})
    from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
    monkeypatch.setattr(d, "_run_if_producer", lambda phase, *args: calls.append("if-"+phase))
    monkeypatch.setattr(d, "_selected_environment_targets", lambda *args: [("mac", "arm64")])
    monkeypatch.setattr(d, "_profile_inputs", lambda *args: (None,None,None,{}))
    monkeypatch.setattr(d, "_verify_environment_archive", lambda *args: {})
    monkeypatch.setattr(ifp, "require_browser_build_inputs", lambda: None)
    monkeypatch.setattr(ifp, "seal", lambda *args: calls.append("seal-if"))
    monkeypatch.setattr(ifp, "validate_environment", lambda *args: None)
    monkeypatch.setattr(ifp, "stage", lambda *args: calls.append("stage-if"))
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, '_environment_bases', lambda *args: {})
    def setup(*args, runtime_only=False):
        assert runtime_only
        calls.append('setup')
        return []
    monkeypatch.setattr(d, '_provision_python_wheels', setup)
    for phase in ('build', 'stage', 'test', 'publish'):
        def scoped(*args, runtime_only=False, phase=phase):
            assert runtime_only
            calls.append(phase)
        monkeypatch.setattr(d, '_' + phase + '_environments', scoped)
    def unexpected(*args, **kwargs):
        pytest.fail('RuntimeEnv scope must not build or publish Endstone hosting')
    monkeypatch.setattr(d, '_build_runtime_candidate', unexpected)
    monkeypatch.setattr(d, '_verify_runtime_candidate', unexpected)
    monkeypatch.setattr(d, '_publish_hosting_candidates', unexpected)
    assert d.server_lifecycle(['all', 'runtimeenv', 'mac', 'publish', 'beta']) == 0
    assert calls == ['endstone-pull','setup','if-setup','if-build','build','seal-if','stage-if','stage','stage-if','if-test','test','stage-if','publish','if-beta']
    assert d._selected_profiles(True) == ('RuntimeEnv',)
    lifecycle_log = native / 'Logs/CinterForgeServer/Lifecycle/all-runtimeenv-mac.log'
    assert not (tmp_path / 'Logs').exists()
    assert lifecycle_log.is_file()
    assert 'Started UTC:' in lifecycle_log.read_text()
    calls.clear()
    assert d.server_lifecycle(['all', 'runtimeenv', 'mac', 'publish', 'beta']) == 0
    assert list(lifecycle_log.parent.glob('*.log')) == [lifecycle_log]
    assert lifecycle_log.read_text().count('Started UTC:') == 1
    from cf.build_cinterforge.runtime import server_sdk
    assert server_sdk.verified_stage(tmp_path/'ServerSDK')['Common/Endpoints/Commands.py']

def test_environment_publish_scope_and_manifest_committed_last(tmp_path, monkeypatch):
    import sys, types, io
    artifacts = []
    for profile in d._ENVIRONMENT_PROFILES:
        path = tmp_path / (profile+'.zip'); path.write_bytes(profile.encode())
        receipt = d._environment_acceptance(tmp_path,'mac','arm64',profile,path,d._runtime_digest(path),d._environment_native_status('mac',profile,{'issues':[],'unresolved_runpaths':[],'maximum_recorded_minimum_os':[27,2,0]}))
        artifacts.append((path,receipt))
    monkeypatch.setattr(d,'_environment_wheel_inputs',lambda *args: (None,None,None,{}))
    monkeypatch.setattr(d,'_verified_environment_acceptance',lambda root,system,arch,profile,data: artifacts[d._ENVIRONMENT_PROFILES.index(profile)])
    from cf.build_cinterforge.runtime import server_sdk
    server_sdk.main('build', root=tmp_path/'ServerSDK')
    server_sdk.main('stage', root=tmp_path/'ServerSDK')
    wheel_prefix = 'CinterForgeCraftMaster/Endstone'
    wheels = []
    for name in ('endstone-linux.whl', 'endstone-win.whl'):
        path = tmp_path / name
        path.write_bytes(name.encode())
        wheels.append((path, d._runtime_digest(path)))
    monkeypatch.setattr(d, '_endstone_provider', lambda: {
        'ENDSTONE_OBJECT_PREFIX': wheel_prefix,
        'endstone_inputs': lambda builds: wheels})
    remote={}; uploaded=[]; buckets=[]; purges=[]
    def put(cfg,key,path):
        uploaded.append(key); remote[key]=path.read_bytes()
    def get(cfg,key,path,expected_size):
        assert len(remote[key])==expected_size; path.write_bytes(remote[key])
    r2=types.SimpleNamespace(_load_config=lambda path,provider,required_bucket: buckets.append(required_bucket) or {'bucket':required_bucket},
        _list_remote=lambda cfg,prefix: {key[len(prefix)+1:]: {'size':len(value)} for key,value in remote.items() if key.startswith(prefix+'/')}, _cache_purge_settings=lambda *args: None, _put_file=put, _get_file=get,
        _request=lambda cfg,method,key: (200,{},remote[key]), purge_bucket_cache=lambda *args: purges.append('purged'))
    host=types.ModuleType('host'); host.__path__=[]
    publishing=types.ModuleType('host.publishing'); publishing.cloudflare_r2_sync=r2
    monkeypatch.setitem(sys.modules,'host',host); monkeypatch.setitem(sys.modules,'host.publishing',publishing)
    monkeypatch.setattr(d,'cinterforgeSiblingRepoPath',lambda name: tmp_path)
    monkeypatch.delenv('CINTERFORGE_SETUP_DISABLE_UPLOADS',raising=False)
    from urllib.error import HTTPError
    def public(request, timeout):
        assert request.get_header('User-agent').startswith('CinterForgeServer/')
        assert purges
        return io.BytesIO(remote[request.full_url.removeprefix('https://cinterforge.ucreg.io/')])
    def blocked(request, timeout):
        raise HTTPError(request.full_url, 403, 'Forbidden', {'CF-Ray':'fixture-ray','CF-Mitigated':'challenge'}, None)
    monkeypatch.setattr(d.urllib.request,'urlopen',blocked)
    d._publish_environments(tmp_path,'mac','dryrun',lambda msg: None)
    assert not uploaded and buckets==['cdn-assets-dev','cinterforge']
    with pytest.raises(RuntimeError,match='Production environment release'):
        d._publish_environments(tmp_path,'mac','release',lambda msg: None)
    with pytest.raises(RuntimeError,match=r'Public CDN GET failed HTTP 403: .*CF-Ray=fixture-ray'):
        d._publish_environments(tmp_path,'mac','beta',lambda msg: None)
    assert len(uploaded)==1 and not any(k.endswith('manifest.json') for k in remote)
    monkeypatch.setattr(d.urllib.request,'urlopen',public)
    d._publish_environments(tmp_path,'mac','beta',lambda msg: None)
    prefix='CinterForgeServer/Distribution/beta/Environments/mac/arm64/'
    sdk_prefix='CinterForgeServer/Distribution/beta/ServerSDK/'
    assert len(uploaded)==7 and uploaded[:2]==[wheel_prefix+'/'+p.name for p, _ in wheels]
    assert all(k.startswith(prefix) for k in uploaded[2:5])
    assert uploaded[4]==prefix+'manifest.json'
    assert uploaded[-1]==sdk_prefix+'manifest.json'
    sdk_manifest=json.loads(remote[uploaded[-1]])
    sdk_bytes=remote[sdk_manifest['artifact']['key']]
    assert hashlib.sha256(sdk_bytes).hexdigest()==sdk_manifest['artifact']['sha256']
    from zipfile import ZipFile
    with ZipFile(io.BytesIO(sdk_bytes)) as archive:
        assert {name:archive.read('ServerSDK/'+name) for name in server_sdk.verified_stage(tmp_path/'ServerSDK')} == server_sdk.verified_stage(tmp_path/'ServerSDK')
    manifest=json.loads(remote[uploaded[4]])
    assert set(manifest['artifacts'])==set(d._ENVIRONMENT_PROFILES)
    assert all(not item['test']['standalone_endstone_accepted'] for item in manifest['artifacts'].values())
    previous_cinter = manifest['artifacts']['CinterEnv']
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *args, **kwargs: (None, None, None, {}))
    uploaded.clear()
    d._publish_environments(tmp_path, 'mac', 'beta', lambda msg: None, runtime_only=True)
    assert uploaded == [prefix + 'manifest.json']
    merged = json.loads(remote[uploaded[0]])
    assert merged['artifacts']['CinterEnv'] == previous_cinter
    assert merged['artifacts']['RuntimeEnv'] == manifest['artifacts']['RuntimeEnv']
    # Independent SDK publication uses the exact existing object and manifest,
    # and never requests environment or Endstone acquisition.
    monkeypatch.setattr(d,'cinterforgeServerBuildsRootPath',lambda:tmp_path)
    monkeypatch.setattr(d,'_environment_wheel_inputs',lambda *a,**kw:pytest.fail('SDK must not provision environments'))
    monkeypatch.setattr(d,'_endstone_provider',lambda:pytest.fail('SDK must not acquire Endstone'))
    uploaded.clear()
    assert d.server_lifecycle(['publish','sdk','beta'])==0
    assert not uploaded
    assert json.loads(remote[sdk_prefix+'manifest.json'])==sdk_manifest
    deployments=[]
    monkeypatch.setattr(d.subprocess,'run',lambda argv,**opts:deployments.append((argv,opts)))
    assert d.server_lifecycle(['publish','sdk','interserver'])==0
    assert deployments[0][0][1:3]==['deploy-serversdk','interserver']
    assert deployments[0][1]=={'check':True}
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *args, **kwargs: (None, None, None, {}))
    # A changed Stage must fail before any remote upload.
    (tmp_path/'ServerSDK/Stage/ServerSDK/README.md').write_text('altered')
    uploaded.clear()
    with pytest.raises(ValueError, match='ServerSDK Stage manifest mismatch'):
        d._publish_environments(tmp_path, 'mac', 'beta', lambda msg: None, runtime_only=True)
    assert not uploaded
    assert d.server_lifecycle(['publish','sdk','beta'])==1
    assert not uploaded


def test_retained_successful_phase_reuses_bytes_and_discards_failed_work(tmp_path):
    messages, calls = [], []
    identity = {'input_sha256': 'a' * 64}
    expected = {'member': {'sha256': hashlib.sha256(b'installed wheel').hexdigest(),
                           'size': len(b'installed wheel'), 'mode': 0o644}}
    first = tmp_path / 'first'
    def produce():
        calls.append('install'); first.mkdir()
        (first / 'member').write_bytes(b'installed wheel')
        (first / 'member').chmod(0o644)
    d._retained_tree(tmp_path, 'installed', identity, first, messages.append, produce=produce, expected_files=expected)
    next_tree = tmp_path / 'second'
    d._retained_tree(tmp_path, 'installed', identity, next_tree, messages.append,
                     produce=lambda: pytest.fail('must not reinstall'), expected_files=expected)
    assert calls == ['install'] and (next_tree / 'member').read_bytes() == b'installed wheel'
    (next_tree / 'member').write_bytes(b'changed by packaging')
    cache = next((tmp_path / 'Retained/installed').iterdir())
    assert (cache / 'payload/member').read_bytes() == b'installed wheel'
    (cache / 'payload/member').write_bytes(b'corrupt')
    third = tmp_path / 'third'
    def repair():
        third.mkdir(); (third / 'member').write_bytes(b'installed wheel'); (third / 'member').chmod(0o644)
    d._retained_tree(tmp_path, 'installed', identity, third, messages.append, produce=repair, expected_files=expected)
    assert (third / 'member').read_bytes() == b'installed wheel'
    assert not list((tmp_path / 'Retained/installed').glob('*-rejected-*'))
    with pytest.raises(RuntimeError, match='packaging failure'):
        with d._environment_scratch(tmp_path, messages.append, prefix='assemble-', label='Build') as scratch:
            (scratch / 'work').write_text('retained')
            raise RuntimeError('packaging failure')
    assert not scratch.exists()
    assert not list(tmp_path.glob('assemble-*'))


@pytest.mark.parametrize('failure', ['none', 'changed-member', 'probe-failure'])
def test_acceptance_extraction_is_disposable(tmp_path, monkeypatch, failure):
    import zipfile
    work = tmp_path / 'EnvironmentAcceptance'
    work.mkdir()
    member = tmp_path / 'module.py'
    member.write_bytes(b'verified payload')
    member.chmod(0o644)
    archive = tmp_path / 'RuntimeEnv.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        output.write(member, 'python/module.py')
    manifest = {'files': {'python/module.py': {
        'sha256': d._runtime_digest(member), 'size': member.stat().st_size, 'mode': 0o644}}}
    if failure == 'changed-member':
        manifest['files']['python/module.py']['sha256'] = '0' * 64
    monkeypatch.setattr(d, '_retained_tree', lambda *a, **k: pytest.fail('Test must not retain extracted environments'))
    calls = []
    extract = d._safe_extract

    def count_extraction(*args):
        calls.append(args[1])
        extract(*args)

    monkeypatch.setattr(d, '_safe_extract', count_extraction)
    name = 'mac-arm64-RuntimeEnv'

    def execute():
        with d._environment_scratch(work, lambda msg: None, prefix=name,
                                    label='Test', fixed_name=True) as scratch:
            python = d._extract_environment_for_acceptance(archive, scratch, manifest, 'mac')
            assert python == work / name / 'python'
            assert (python / 'module.py').read_bytes() == b'verified payload'
            if failure == 'probe-failure':
                raise RuntimeError('native probe failed')

    for _ in range(2):
        if failure == 'none':
            execute()
        else:
            expected = 'manifest' if failure == 'changed-member' else 'native probe failed'
            with pytest.raises(RuntimeError, match=expected):
                execute()
        assert list(work.iterdir()) == []
    assert calls == [work / name, work / name]
    assert archive.is_file()


def test_acceptance_does_not_overwrite_existing_workspace(tmp_path):
    active = tmp_path / 'mac-arm64-CinterEnv'
    active.mkdir()
    (active / 'sentinel').write_text('active Test')
    with pytest.raises(RuntimeError, match='workspace already exists'):
        with d._environment_scratch(tmp_path, lambda msg: None, prefix=active.name,
                                    label='Test', fixed_name=True):
            pytest.fail('Must not overwrite an existing workspace')
    assert (active / 'sentinel').read_text() == 'active Test'
    assert list(tmp_path.iterdir()) == [active]


def test_foreign_python_scratch_is_mounted_builds(tmp_path):
    class Cross:
        def path(self, path):
            return '/builds/' + path.relative_to(tmp_path).as_posix()
    scratch = tmp_path / 'work'; scratch.mkdir()
    linux = d._target_scratch_command(['python', '-B'], Cross(), scratch, 'linux')
    assert linux == ['env', 'TMPDIR=/builds/work/tmp', 'TMP=/builds/work/tmp', 'TEMP=/builds/work/tmp', 'python', '-B']
    win = d._target_scratch_command(['wine', 'python.exe'], Cross(), scratch, 'win')
    assert win == ['env', 'TMPDIR=/builds/work/tmp', 'TMP=Z:\\builds\\work\\tmp', 'TEMP=Z:\\builds\\work\\tmp', 'wine', 'python.exe']
    assert (scratch / 'tmp').is_dir()


def test_windows_prebuilt_llama_acquisition_and_cache(tmp_path, monkeypatch):
    import io
    req = 'llama-cpp-python==0.3.19\n'
    release = d._windows_llama_release(req, {'arch': 'x64', 'python': '3.11.18'})
    assert release['filename'] == 'llama_cpp_python-0.3.19-cp311-cp311-win_amd64.whl'
    assert release['sha256'] == '6ac5093812742a5b7c6836a7507404be6c143b60aa1281644039256abbbfd12a'
    with pytest.raises(RuntimeError, match='No verified Windows'):
        d._windows_llama_release(req, {'arch': 'arm64', 'python': '3.11.18'})
    with pytest.raises(RuntimeError, match='No verified Windows'):
        d._windows_llama_release(req, {'arch': 'x64', 'python': '3.12.1'})
    payload = b'fixture release wheel'
    release = dict(release, sha256=hashlib.sha256(payload).hexdigest())
    calls = []
    def fetch(url, timeout):
        calls.append(url)
        return io.BytesIO(payload)
    monkeypatch.setattr(d.urllib.request, 'urlopen', fetch)
    wheel = d._acquire_windows_llama(tmp_path, release, lambda msg: None)
    assert wheel.read_bytes() == payload
    assert d._acquire_windows_llama(tmp_path, release, lambda msg: None) == wheel
    assert calls == [release['url']]
    wheel.write_bytes(b'corrupt cached wheel')
    monkeypatch.setattr(d.urllib.request, 'urlopen', lambda *a, **k: io.BytesIO(b'wrong download'))
    with pytest.raises(RuntimeError, match='SHA-256 mismatch'):
        d._acquire_windows_llama(tmp_path, release, lambda msg: None)
    assert not wheel.exists()
    assert not list(wheel.parent.iterdir())


def test_windows_recovery_links_match_previous_requirements(tmp_path):
    req = 'llama-cpp-python==0.3.19\n'
    good = tmp_path / 'resolve-good'; bad = tmp_path / 'resolve-bad'; current = tmp_path / 'resolve-current'
    for path, text in ((good, req), (bad, 'different'), (current, req)):
        (path / 'CinterEnv').mkdir(parents=True)
        (path / 'requirements.txt').write_text(text)
        (path / 'CinterEnv/example-1-py3-none-any.whl').write_bytes(b'fixture')
    cached = tmp_path / 'pip-cache/wheels/aa/bb'; cached.mkdir(parents=True)
    (cached / 'example-1-py3-none-any.whl').write_bytes(b'fixture')
    assert set(d._windows_recovery_links(tmp_path, current, req)) == {good / 'CinterEnv', cached}


@pytest.mark.parametrize('runtime_only', [False, True])
@pytest.mark.parametrize('failure', ['mac', 'linux', 'win', None])
def test_all_platforms_stop_on_first_failure_and_publish_after_test(tmp_path, monkeypatch, capsys, runtime_only, failure):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe, rivescript_install
    from cf.build_cinterforge.interactiveFiction import lifecycle as story_pipeline
    from cf.build_cinterforge.runtime import server_sdk

    calls = []
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setattr(d, '_endstone_provider', lambda: {
        'setup': lambda *a: None, 'endstone_inputs': lambda *a, **kw: None})
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)

    def setup(target, log):
        calls.append((target, 'setup'))
        if target == failure:
            raise RuntimeError(f'{target} acquisition failed')
        return {}

    monkeypatch.setattr(d, '_environment_bases', setup)
    monkeypatch.setattr(d, '_provision_python_wheels', lambda *a, **kw: [])
    monkeypatch.setattr(d, '_run_if_producer', lambda *a: None)
    monkeypatch.setattr(d, '_profile_inputs', lambda *a: (None, None, None, {}))
    monkeypatch.setattr(d, '_verify_environment_archive', lambda *a: {})
    for name in ('seal', 'setup_target_tools', 'validate_environment', 'stage', 'require_browser_build_inputs'):
        monkeypatch.setattr(story_pipeline, name, lambda *a: None)
    for phase in ('build', 'stage', 'test', 'publish'):
        monkeypatch.setattr(d, f'_{phase}_environments',
                            lambda root, target, *a, phase=phase, **kw: calls.append((target, phase)))
    # Full-scope tests use a small hosting candidate, not real network or native work.
    output = tmp_path / ('CinterForgeRuntime-' + d.RUNTIME_VERSION + '.zip')
    output.write_bytes(b'hosting fixture')
    monkeypatch.setattr(d, '_build_runtime_candidate', lambda *a: None)
    monkeypatch.setattr(d, '_require_current_runtime_candidate', lambda *a, **kw: output)
    monkeypatch.setattr(d, '_verify_runtime_candidate', lambda *a: {})
    monkeypatch.setattr(d, '_publish_hosting_candidates', lambda *a: None)
    scope = ['runtimeenv'] if runtime_only else []
    assert d.server_lifecycle(['all', *scope, 'all', 'publish', 'beta']) == int(failure is not None)
    expected = []
    for target in ('mac', 'linux', 'win'):
        expected.append((target, 'setup'))
        if target == failure:
            break
        expected.extend((target, phase) for phase in ('build', 'stage', 'test'))
    if failure is None:
        expected.extend((target, 'publish') for target in ('mac', 'linux', 'win'))
    else:
        assert f'{failure} acquisition failed' in capsys.readouterr().out
    assert calls == expected
    if failure != 'mac':
        assert server_sdk.verified_stage(tmp_path / 'ServerSDK')


@pytest.mark.parametrize('system', ['linux', 'win'])
@pytest.mark.parametrize('runtime_only', [False, True])
def test_foreign_lifecycle_has_only_target_if_hooks(tmp_path, monkeypatch, system, runtime_only):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    from cf.ifserver.maintenance.install import rivescript_install
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
    calls = []
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    monkeypatch.setattr(d, '_endstone_provider', lambda: {
        'setup': lambda *a: None, 'endstone_inputs': lambda *a, **kw: None})
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    def unexpected(*args, **kwargs):
        pytest.fail('Foreign lifecycle must not run shared IF production')
    for name in ('setup', 'build', 'stage', 'publish'):
        monkeypatch.setattr(ifp, name, unexpected)
    monkeypatch.setattr(ifp, 'setup_target_tools', lambda target, arch, report: calls.append(('tools', target, arch)))
    monkeypatch.setattr(ifp, "require_browser_build_inputs", lambda: None)
    monkeypatch.setattr(ifp, 'seal', lambda archive, target, arch, *args: calls.append(('seal', target, arch)))
    monkeypatch.setattr(ifp, 'validate_environment', lambda manifest, target, arch: calls.append(('validate', target, arch)))
    monkeypatch.setattr(d, '_profile_inputs', lambda *args: (None,None,None,{}))
    monkeypatch.setattr(d, '_verify_environment_archive', lambda *args: {})
    monkeypatch.setattr(d, '_run_if_producer', unexpected)
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, '_environment_bases', lambda target, log: calls.append('setup') or {})
    monkeypatch.setattr(d, '_provision_python_wheels', lambda *args, **kwargs: [])
    for phase in ('build', 'stage', 'test', 'publish'):
        def scoped(*args, phase=phase, **kwargs):
            assert args[1] == system
            calls.append(phase)
        monkeypatch.setattr(d, '_' + phase + '_environments', scoped)
    monkeypatch.setattr(d, '_build_runtime_candidate', lambda *args: None)
    output = tmp_path / ('CinterForgeRuntime-' + d.RUNTIME_VERSION + '.zip')
    output.write_bytes(b'hosting fixture')
    monkeypatch.setattr(d, '_require_current_runtime_candidate', lambda *a, **kw: output)
    monkeypatch.setattr(d, '_verify_runtime_candidate', lambda *a: {})
    monkeypatch.setattr(d, '_publish_hosting_candidates', lambda *args: None)
    scope = ['runtimeenv'] if runtime_only else []
    assert d.server_lifecycle(['all', *scope, system, 'publish', 'beta']) == 0
    assert calls == ['setup', ('tools', system, 'x64'), 'build', ('seal', system, 'x64'), ('validate', system, 'x64'), 'stage', 'test', 'publish']


@pytest.mark.parametrize('phase', ['setup', 'build', 'stage', 'test', 'publish'])
def test_direct_all_targets_only_mac_runs_if(tmp_path, monkeypatch, phase):
    from cf.ifserver.maintenance.install import glulxe_wasm_install as glulxe
    monkeypatch.setattr(glulxe, 'acquire_glulxe_prebuilt', lambda *a: None)
    monkeypatch.setattr(glulxe, 'prepare_local_runtime', lambda *a: None)
    from cf.ifserver.maintenance.install import rivescript_install
    monkeypatch.setattr(rivescript_install, 'acquire_dialogue', lambda *a: None)
    monkeypatch.setenv(glulxe.LICENSE_REVIEW_ENV, glulxe.LICENSE_REVIEW_TOKEN)
    from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
    calls = []
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    monkeypatch.setattr(d, '_endstone_provider', lambda: {
        'setup': lambda *a: None, 'endstone_inputs': lambda *a, **kw: None})
    monkeypatch.setattr(d.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, '_environment_bases', lambda *args: {})
    monkeypatch.setattr(d, '_provision_python_wheels', lambda *args, **kwargs: [])
    monkeypatch.setattr(d, '_run_if_producer', lambda p, target, *args: calls.append(('producer', p, target)))
    monkeypatch.setattr(d, '_profile_inputs', lambda *args: (None, None, None, {}))
    monkeypatch.setattr(d, '_verify_environment_archive', lambda *args: {})
    monkeypatch.setattr(ifp, "require_browser_build_inputs", lambda: None)
    monkeypatch.setattr(ifp, 'seal', lambda archive, system, arch, *args: calls.append(('seal', system, arch)))
    monkeypatch.setattr(ifp, 'setup_target_tools', lambda system, arch, *args: calls.append(('tools', system, arch)))
    monkeypatch.setattr(ifp, 'validate_environment', lambda manifest, system, arch: calls.append(('validate', system, arch)))
    monkeypatch.setattr(ifp, 'stage', lambda *args: calls.append(('stage',)))
    for p in ('build', 'stage', 'test', 'publish'):
        monkeypatch.setattr(d, '_' + p + '_environments', lambda *args, **kwargs: None)
    from cf.build_cinterforge.runtime import server_sdk
    if phase in ('stage', 'test', 'publish'):
        server_sdk.main('build', root=tmp_path/'ServerSDK')
    if phase in ('test', 'publish'):
        server_sdk.main('stage', root=tmp_path/'ServerSDK')
    assert d.server_lifecycle([phase, 'runtimeenv', 'all', *(['beta'] if phase == 'publish' else [])]) == 0
    if phase == 'build':
        assert (tmp_path/'ServerSDK/Build/ServerSDK/Manifest.json').is_file()
    if phase == 'stage':
        assert server_sdk.verified_stage(tmp_path/'ServerSDK')
    assert calls == {'setup': [('producer', 'setup', 'mac'), ('tools', 'linux', 'x64'), ('tools', 'win', 'x64')],
                     'build': [('producer', 'build', 'mac'), ('seal', 'mac', 'arm64'), ('seal', 'linux', 'x64'), ('seal', 'win', 'x64')],
                     'stage': [('validate', 'mac', 'arm64'), ('validate', 'linux', 'x64'), ('validate', 'win', 'x64'), ('stage',)],
                     'test': [('stage',), ('producer', 'test', 'mac')],
                     'publish': [('stage',), ('producer', 'beta', 'mac')]}[phase]


def test_runtime_candidate_inputs_separate_source_and_builds(tmp_path, monkeypatch):
    """Exercise the real SDK pack closure and JS linker with sibling Builds."""
    import shutil
    from cf.build_cinterforge.runtime import server_sdk

    builds = tmp_path / 'Builds'
    root = builds / 'Applications/CinterForgeServer'
    assert not d._SERVER_ROOT.is_relative_to(builds)
    monkeypatch.setattr(d, '_builds', lambda repo: builds)
    monkeypatch.setattr(d, 'cinterforgeServerBuildsRootPath', lambda: root)
    server_sdk.main('build', root=root / 'ServerSDK')
    server_sdk.main('stage', root=root / 'ServerSDK')
    d._require_current_server_sdk(root, staged=True)

    # The actual producer uses generated browser inputs, not the source copy.
    original = d._SERVER_ROOT / 'cf/ifserver/resources/Code/Libs/ZMachine'
    browser = builds / 'InteractiveFiction/Intermediates/BrowserSource/Code'
    zmachine = browser / 'Libs/ZMachine'
    shutil.copytree(original, zmachine)
    monkeypatch.setenv('CINTERFORGE_IF_BROWSER_CODE_ROOT', str(browser))
    package = tmp_path / 'package'
    deploy = tmp_path / 'deploy'
    package.mkdir()
    deploy.mkdir()
    built, provider, bds = d._runtime_candidate_inputs(root, package, deploy, materialize=True)
    checked, _, _ = d._runtime_candidate_inputs(root, root, root)
    assert checked == built
    for name in ('ServerSDK/Bedrock/Display/provider.py', 'ServerSDK/Bedrock/CinterForgeBedrockAccess.py',
                 'cf/runtime/cinterforge_runtime.py'):
        assert built['ServerSource/' + name] == d._runtime_digest(d._SERVER_ROOT / name)
    assert built['ZMachine/dist/core/ZMachine.js'] == d._runtime_digest(zmachine / 'dist/core/ZMachine.js')
    assert built['ZMachine/LICENSE'] == d._runtime_digest(zmachine / 'LICENSE')
    assert built['Essentials/bedrock_status_bridge/manifest.json'] == d._runtime_digest(deploy / 'bedrock_status_bridge/manifest.json')
    assert (deploy / 'host-runtime/zmachine.js').is_file()
    assert all(not Path(key).is_absolute() for key in built)

    # Real wheel and hosting ZIP, no remote provider downloads or native launch.
    staged = d.prepare_hosting('mac', offline=True)
    runtime = root/'Environments/mac/arm64/RuntimeEnv.zip'
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b'accepted unrelated environment; must not touch')
    runtime_before = (runtime.read_bytes(), runtime.stat().st_mtime_ns)
    # A different generated-browser root with identical bytes is equivalent.
    relocated = tmp_path / 'RelocatedBrowser/Code'
    shutil.copytree(browser, relocated)
    monkeypatch.setenv('CINTERFORGE_IF_BROWSER_CODE_ROOT', str(relocated))
    moved, _, _ = d._runtime_candidate_inputs(root, root, root)
    assert moved == built
    changed = relocated / 'Libs/ZMachine/dist/core/ZMachine.js'
    with changed.open('a', encoding='utf-8') as handle:
        handle.write('\n// changed input\n')
    updated, _, _ = d._runtime_candidate_inputs(root, root, root)
    assert updated['ZMachine/dist/core/ZMachine.js'] != built['ZMachine/dist/core/ZMachine.js']
    assert updated != built

    # Reproduce Pete's internally consistent but stale local SDK Build/Stage.
    sdk = root/'ServerSDK'
    old = sdk/'Build/ServerSDK'
    member = 'Java/ChatAgent.java'
    path = old/member
    path.write_bytes(path.read_bytes() + b'\n// obsolete source\n')
    manifest = json.loads((old/'Manifest.json').read_text())
    manifest['files'][member] = hashlib.sha256(path.read_bytes()).hexdigest()
    (old/'Manifest.json').write_text(json.dumps(manifest))
    server_sdk.main('stage', root=sdk)
    with pytest.raises(RuntimeError, match='ServerSDK differs from authored source'):
        d.verify_hosting_status()
    # First Setup repairs the SDK and the affected hosting candidate together.
    assert d.prepare_hosting('mac', offline=True) == staged
    assert d.verify_hosting_status() == staged
    assert d._verify_runtime_candidate(staged)['inputs'] == updated
    assert server_sdk.verified_stage(sdk)[member] == (d._SERVER_ROOT/'ServerSDK'/member).read_bytes()
    output = root/staged.name
    sdk_manifest = sdk/'Stage/ServerSDK/Manifest.json'
    stamps = tuple(p.stat().st_mtime_ns for p in (output, staged, sdk_manifest))
    assert d.prepare_hosting('mac', offline=True) == staged
    assert tuple(p.stat().st_mtime_ns for p in (output, staged, sdk_manifest)) == stamps
    staged.unlink()
    assert d.prepare_hosting('mac', offline=True) == staged
    assert d._runtime_digest(output) == d._runtime_digest(staged)
    assert output.stat().st_mtime_ns == stamps[0]
    assert (runtime.read_bytes(), runtime.stat().st_mtime_ns) == runtime_before


def test_hosting_publication_is_separate_and_manifest_committed_last(tmp_path, monkeypatch):
    import sys, types, io
    from zipfile import ZipFile
    terminal=tmp_path/'CinterForgeTerminal'
    launcher=d._SERVER_ROOT/'ServerSDK/Bedrock/Display/launch.py'; assert launcher.is_file()
    root=tmp_path/'Builds/Applications/CinterForgeServer'; root.mkdir(parents=True)
    provider=tmp_path/'Builds/Applications/CinterForgeServer/Dependencies/BedrockDisplay/linux'; provider.mkdir(parents=True)
    names=['endstone_mediaplayer.so','python/bin/python3','site/endstone.py']
    for name in names:
        p=provider/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(name.encode()); p.chmod(0o755)
    pins={'endstone_and_mediaplayer':{'linux':['platform','a'*64,'release','b'*64,'plugin']},'sdk_archive':['sdk','c'*64],'endweave':{'linux':['wheel','e'*64]},'bds_archive_sha256':{'linux':'d'*64}}
    receipt={'schema':'cinterforge.terminal.bedrock-display.v1','target':'linux','endstone':'0.11.17.dev128','mediaplayer':'2.3.1',
             'endstone_artifact_sha256':'a'*64,'wheel_sha256':'f'*64,'provider_sha256':'b'*64,'sdk_sha256':'c'*64,'endweave':'0.7.0','endweave_wheel_sha256':'e'*64,'files':{name:d._runtime_digest(provider/name) for name in names}}
    (provider/'receipt.json').write_text(json.dumps(receipt))
    built=root/'CinterForgeRuntime-0.1.0.zip'; staged=root/'Staged/0.1.0'/built.name; staged.parent.mkdir(parents=True)
    payload={name:name.encode() for name in (d.RUNTIME_WHEEL,'prepare.py','terminal_mount.py','CinterForgeBedrockAccess.py','bedrock_status_bridge/manifest.json',
                                           'bedrock_terminal_resources/manifest.json','bedrock_testgrounds/manifest.json')}
    with ZipFile(built,'w') as z:
        for name,data in payload.items(): z.writestr(name,data)
        z.writestr('manifest.json',json.dumps({'schema':'cinterforge.runtime.deployment.v1','version':'0.1.0','endstone':'0.11.17.dev128','mediaplayer':'2.3.1','endweave':'0.7.0','sdk':'0.1.0','bds':'1.26.65.1',
            'files':{name:hashlib.sha256(data).hexdigest() for name,data in payload.items()},'provider_pins':pins}))
    staged.write_bytes(built.read_bytes())
    monkeypatch.setattr(d,'cinterforgeBuildsRootPath',lambda:tmp_path/'Builds')
    monkeypatch.setattr(d,'cinterforgeSiblingRepoPath',lambda name:tmp_path/name)
    def check_provider(path,meta,target):
        assert target=='linux' and all(d._runtime_digest(path/name)==sha for name,sha in meta['files'].items())
    monkeypatch.setattr(d.runpy,'run_path',lambda *a,**k:{'_display_provider_members':check_provider,'display_generated_member':lambda name: name.endswith('.pyc'),'compatible_bds_entry':lambda target:{'sha256':'d'*64}})
    remote={}; uploaded=[]
    def put(cfg,key,path): uploaded.append(key); remote[key]=path.read_bytes()
    def get(cfg,key,path,expected_size):
        assert len(remote[key])==expected_size; path.write_bytes(remote[key])
    r2=types.SimpleNamespace(_load_config=lambda *a,**k:{},_cache_purge_settings=lambda *a:None,
        _list_remote=lambda cfg,prefix:{key[len(prefix)+1:]:{'size':len(data)} for key,data in remote.items() if key.startswith(prefix+'/')},
        _put_file=put,_get_file=get,_request=lambda cfg,method,key:(200,{},remote[key]),purge_bucket_cache=lambda *a:None)
    host=types.ModuleType('host'); host.__path__=[]
    publishing=types.ModuleType('host.publishing'); publishing.cloudflare_r2_sync=r2
    monkeypatch.setitem(sys.modules,'host',host); monkeypatch.setitem(sys.modules,'host.publishing',publishing)
    monkeypatch.setattr(d.urllib.request,'urlopen',lambda request,timeout:io.BytesIO(remote[request.full_url.removeprefix('https://cinterforge.ucreg.io/')]))
    d._publish_hosting_candidates(root,'linux','release',lambda msg:None)
    assert not uploaded
    d._publish_hosting_candidates(root,'linux','beta',lambda msg:None)
    assert len(uploaded)==2 and uploaded[-1].endswith('/manifest.json')
    doc=json.loads(remote[uploaded[-1]]); assert doc['standalone_endstone_accepted'] is False
    local=root/'Distribution/beta/Bedrock/linux/x64'/d._HOSTING_NAME
    assert doc['artifact']['sha256']==d._runtime_digest(local)
    manifest=d._hosting_bundle_manifest(local,'linux','x64')
    assert 'provider/python/bin/python3' in manifest['files'] and 'launch.py' in manifest['files']
    assert not any('bedrock_server' in name for name in manifest['files'])
    assert manifest['files']['provider/python/bin/python3']['mode']==0o755
    d._publish_hosting_candidates(root,'linux','beta',lambda msg:None)
    assert len(uploaded)==3 and uploaded[-1].endswith('/manifest.json')
    with pytest.raises(RuntimeError,match='Build and Stage differ'):
        built.write_bytes(b'changed'); d._assemble_hosting_bundle(root,'linux','x64',local.parent,lambda msg:None)


@pytest.mark.parametrize('system', ['linux', 'win'])
def test_guest_native_assembly_seals_and_reuses_offline_candidate(tmp_path, monkeypatch, system):
    """Real safe extraction/sealing and offline job contract; interpreter/pip fixture."""
    import io
    import contextlib
    from types import SimpleNamespace
    producer = d._SERVER_ROOT / 'ServerSDK/Common/Hosting/portable_python.py'
    source = tmp_path / 'interpreter.tar.gz'
    name = 'python/python.exe' if system == 'win' else 'python/bin/python'
    payload = b'fixture interpreter bytes'
    with tarfile.open(source, 'w:gz') as archive:
        info = tarfile.TarInfo(name); info.size = len(payload); info.mode = 0o755
        archive.addfile(info, io.BytesIO(payload))
    work = tmp_path / 'shared'; work.mkdir()
    wheelhouse = work / 'RuntimeEnv'; wheelhouse.mkdir()
    wheel = wheelhouse / 'example-1.0-py3-none-any.whl'; wheel.write_bytes(b'fixture wheel')
    data = {'inputs': {'platform': system, 'arch': 'x64', 'source_sha256': d._runtime_digest(source)},
            'wheels': {'RuntimeEnv': {wheel.name: d._runtime_digest(wheel)}}}
    if system == 'linux':
        cairo = work / 'native-cairo'; cairo.mkdir()
        (cairo / 'fixture.so').write_bytes(b'fixture Cairo')
        data['native_cairo'] = {'files': {'fixture.so': d._runtime_digest(cairo / 'fixture.so')}}
        (cairo / 'receipt.json').write_text(json.dumps(data['native_cairo']))
    else:
        data['native_windows_cairo'] = _windows_cairo_fixture(work)
    native_root = tmp_path / 'vm'; native_root.mkdir()
    installs = []
    def process(command, *, cwd, env, check):
        assert cwd.is_relative_to(native_root)
        assert env['TMPDIR'] == str(cwd / 'tmp')
        assert env['PIP_NO_INDEX'] == '1' and check
        if system == 'win':
            assert command[0] == 'wine' and env['TMP'].startswith('Z:')
        else:
            assert command[0].startswith(str(native_root))
        if 'pip' in command:
            assert '--require-hashes' in command and '--no-index' in command
            assert (cwd / 'wheels' / wheel.name).read_bytes() == wheel.read_bytes()
            assert d._runtime_digest(wheel) in (cwd / 'wheels.txt').read_text()
            (cwd / 'python' / 'installed').write_bytes(b'installed wheel fixture')
        installs.append(command)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(d.subprocess, 'run', process)
    executions = []
    class Cross:
        def path(self, p): return str(p)
        def execute(self, command, **kwargs):
            assert kwargs['native_workspace'] and not kwargs['network']
            assert command[-1] == ('wine' if system == 'win' else 'linux')
            compile(Path(command[-3]).read_text(), command[-3], 'exec')
            job = json.loads(Path(command[-2]).read_text())
            executions.append(job['reuse'])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                d._assemble_environment_in_guest(job, native_root, producer)
            return SimpleNamespace(returncode=0, stdout=out.getvalue())
    messages = []
    output = tmp_path / 'RuntimeEnv.zip'
    for run in range(2):
        scratch = work / f'assemble-{run}'; scratch.mkdir()
        d._build_foreign_environment(Cross(), {'path': source}, work, data, 'RuntimeEnv', scratch, output, messages.append)
        result = d._verify_environment_archive(output, data, 'RuntimeEnv')
        assert result['files'][name]['mode'] == 0o755
        assert 'python/installed' in result['files']
        if system == 'linux':
            assert result['entrypoint'] == d._LINUX_ENV_ENTRYPOINT
        else:
            assert result['native_windows_cairo'] == data['native_windows_cairo']
            assert 'python/libcairo-2.dll' in result['files']
        assert not (scratch / 'python').exists()
    assert len(installs) == 2 and executions == [True, True]
    sealed = next(native_root.glob('*/candidate.zip'))
    sealed.write_bytes(b'corrupt retained candidate')
    scratch = work / 'assemble-repair'; scratch.mkdir()
    d._build_foreign_environment(Cross(), {'path': source}, work, data, 'RuntimeEnv', scratch, output, messages.append)
    assert len(installs) == 4 and executions[-2:] == [True, False]
    assert not (scratch / 'RuntimeEnv.zip-rejected').exists()
    assert not list(native_root.glob('*/rejected-*.zip'))
    assert not list(native_root.glob('*/a-*'))
    d._verify_environment_archive(output, data, 'RuntimeEnv')


def test_cross_runner_mounts_existing_native_volume_without_wine_for_linux(tmp_path, monkeypatch):
    from types import SimpleNamespace
    terminal = d._SERVER_ROOT.parent / 'CinterForgeTerminal'
    monkeypatch.syspath_prepend(str(terminal))
    from host.windows import windows_environment as w
    from host.lifecycle import amd64_backend
    builds = tmp_path / 'Builds'; builds.mkdir()
    cross = w.WindowsCrossEnvironment(builds, repository=terminal)
    cross.provider = 'docker-linux-amd64-wine'; cross.docker = 'docker'; cross.image = 'image:test'
    monkeypatch.setattr(cross, '_require_wine_volume', lambda: 'verified-volume')
    monkeypatch.setattr(amd64_backend, 'docker_bind_source', str)
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout='')
    monkeypatch.setattr(w, '_run', run)
    cross.execute(['python3', 'job.py', 'linux'], cwd=builds, native_workspace=True)
    assert 'type=volume,src=verified-volume,dst=/cinterwine' in calls[-1]
    assert 'HOME=/cinterwine/home' in calls[-1]
    assert not any('WINEPREFIX=' in token for token in calls[-1])
    cross.execute(['python3', 'job.py', 'wine'], cwd=builds, native_workspace=True)
    assert 'WINEPREFIX=/cinterwine/prefix' in calls[-1]
    cross.execute(['python3', 'job.py'], cwd=builds)
    assert not any('type=volume' in token for token in calls[-1])


def _windows_cairo_fixture(work):
    """PE header fixture only; actual Windows raster probe is in lifecycle Test."""
    import struct
    source = work / 'native-windows-cairo'; source.mkdir(parents=True)
    header = bytearray(64); header[:2] = b'MZ'; struct.pack_into('<I', header, 60, 64)
    for name in ('libcairo-2.dll', 'libpixman-1-0.dll'):
        (source / name).write_bytes(header + b'PE\0\0\x64\x86' + name.encode())
    notice = source / 'native/cairo/licenses/cairo/COPYING'; notice.parent.mkdir(parents=True)
    notice.write_text('test license fixture')
    data = {'schema': 'cinterforge.windows-cairo.v1', 'platform': 'win', 'arch': 'x64',
            'repository_sha256': '1'*64, 'packages': {d._WINDOWS_CAIRO_PACKAGE: {
                'filename': 'mingw-w64-ucrt-x86_64-cairo-test-any.pkg.tar.zst', 'version': 'test', 'sha256': '2'*64}},
            'files': {p.relative_to(source).as_posix(): d._runtime_digest(p) for p in source.rglob('*') if p.is_file()}}
    (source / 'receipt.json').write_text(json.dumps(data))
    assert d._windows_cairo_receipt(source) == data
    return data


def test_windows_cairo_upgrade_preserves_both_completed_environment_payloads(tmp_path, monkeypatch):
    import io
    work = tmp_path / 'work'; work.mkdir()
    native = _windows_cairo_fixture(work)
    old = {'inputs': {'platform': 'win', 'arch': 'x64'}, 'wheels': {'CinterEnv': {}, 'RuntimeEnv': {}}}
    data = dict(old, native_windows_cairo=native)
    root = tmp_path / 'output'
    before = {}
    for profile in d._ENVIRONMENT_PROFILES:
        scratch = work / profile; python = scratch / 'python'; python.mkdir(parents=True)
        (python / 'python.exe').write_bytes(b'previous installed interpreter')
        (python / 'installed-wheel').write_bytes(profile.encode())
        manifest = d._environment_candidate_manifest(old, profile)
        # Actual immediately preceding Drop47 producer.
        manifest['producer_sha256'] = '4ab8067bd3a8bf007a08bdceb68f7a3b0f80fa6aeecf1ada67ff6033706bdbf3'
        out = d._environment_archive(root, 'win', 'x64', profile); out.parent.mkdir(parents=True, exist_ok=True)
        d._seal_environment_archive(scratch, out, manifest)
        before[profile] = d._verify_environment_archive(out, old, profile)['files']
        with pytest.raises(RuntimeError, match='Windows native Cairo receipt mismatch'):
            d._verify_environment_archive(out, data, profile)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path / name)
    monkeypatch.setattr(d.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'AMD64')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *args: ({}, {}, work, data))
    def fail(*args, **kwargs):
        pytest.fail('Do not install Python again')
    monkeypatch.setattr(d, '_retained_tree', fail)
    monkeypatch.setattr(d.subprocess, 'Popen', fail)
    log = io.StringIO()
    d._build_environments(root, 'win', log)
    assert log.getvalue().count('Reusing verified installed Python tree and adding Windows native Cairo DLLs') == 2
    d._stage_environments(root, 'win', lambda msg: None)
    for profile in d._ENVIRONMENT_PROFILES:
        out = d._environment_archive(root, 'win', 'x64', profile)
        new = d._verify_environment_archive(out, data, profile)
        assert new['native_windows_cairo'] == native
        assert all(new['files'][k] == v for k,v in before[profile].items())
        assert set(new['files']) == set(before[profile]) | {'python/' + n for n in native['files']} | {'python/native/cairo/receipt.json'}
        assert d._runtime_digest(out) == d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'win', 'x64', profile))
    # Exact current receipt and retained verified archive are reused, not resealed.
    log = io.StringIO(); d._build_environments(root, 'win', log)
    assert log.getvalue().count('Reusing verified Python environment candidate') == 2


def test_windows_cairo_receipt_rejects_corruption_wrong_arch_and_collisions(tmp_path):
    source = tmp_path / 'native-windows-cairo'; native = _windows_cairo_fixture(tmp_path)
    (source / '.DS_Store').write_bytes(b'Finder metadata')
    assert d._windows_cairo_receipt(source) == native
    python = tmp_path / 'python'; python.mkdir()
    (python / 'libcairo-2.dll').write_bytes(b'other owner')
    with pytest.raises(RuntimeError, match='collides'):
        d._install_windows_cairo(source, python, native)
    dll = source / 'libcairo-2.dll'; original = dll.read_bytes()
    dll.write_bytes(original + b'changed')
    with pytest.raises(RuntimeError, match='inventory mismatch'):
        d._windows_cairo_receipt(source)
    dll.write_bytes(original[:68] + b'\x4c\x01' + original[70:])
    with pytest.raises(RuntimeError, match='not AMD64'):
        d._windows_cairo_receipt(source)


def test_windows_cairo_setup_reuses_verified_msys2_package_catalog(tmp_path, monkeypatch):
    """Use the real existing MSYS2 catalog resolver and exact package hashes."""
    import io, struct, sys
    from types import SimpleNamespace
    terminal = d._SERVER_ROOT.parent / 'CinterForgeTerminal'
    monkeypatch.syspath_prepend(str(terminal))
    from host.windows import windows_msys2_cross as msys
    builds = tmp_path / 'Builds'; native = tmp_path / 'CinterForge'
    monkeypatch.setenv('CINTERFORGE_ROOT', str(native))
    shared = native / 'Toolchains/Windows/Downloads/UCRT64'; shared.mkdir(parents=True)
    work = builds / 'Applications/CinterForgeServer/Intermediates/Environments/win/x64'; work.mkdir(parents=True)
    package_names = [d._WINDOWS_CAIRO_PACKAGE, 'mingw-w64-ucrt-x86_64-pixman']
    def add(archive, name, payload):
        info = tarfile.TarInfo(name); info.size = len(payload); info.mode = 0o644
        archive.addfile(info, io.BytesIO(payload))
    header = bytearray(64); header[:2] = b'MZ'; struct.pack_into('<I', header, 60, 64)
    database = shared / 'ucrt64.db.tar.zst'
    with tarfile.open(database, 'w:gz') as index:
        for name, dll in zip(package_names, ('libcairo-2.dll', 'libpixman-1-0.dll')):
            file = shared / (name + '-1-any.pkg.tar.gz')
            with tarfile.open(file, 'w:gz') as package:
                add(package, 'ucrt64/bin/' + dll, header + b'PE\0\0\x64\x86' + dll.encode())
                add(package, 'ucrt64/share/licenses/' + name.split('-')[-1] + '/COPYING', b'fixture notice')
                add(package, 'ucrt64/include/header.h', b'not a runtime member')
            record = {'NAME': name, 'FILENAME': file.name, 'VERSION': '1', 'SHA256SUM': d._runtime_digest(file)}
            if name == package_names[0]: record['DEPENDS'] = package_names[1]
            add(index, name + '-1/desc', ''.join('%' + k + '%\n' + v + '\n\n' for k,v in record.items()).encode())
    database.with_name(database.name + '.json').write_text(json.dumps({'url': msys.UCRT_URL + database.name, 'sha256': d._runtime_digest(database)}))
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: builds)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: terminal)
    monkeypatch.setattr(msys.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('Verified cache must not access network'))
    calls = []
    class Cross:
        def path(self, p): return str(p)
        def execute(self, command, **kwargs):
            assert command[:4] == ['bash', '-o', 'pipefail', '-c']
            calls.append(command)
            # Existing MSYS2 runner contract; use real archive extraction for
            # these tiny trusted fixtures, not actual AMD64 guest execution.
            root = Path(command[6])
            for filename in command[7:]:
                with tarfile.open(filename, 'r:*') as package:
                    package.extractall(root, filter='data')
            return SimpleNamespace(returncode=0, stdout='')
    cross = Cross(); log = io.StringIO()
    receipt = d._provision_windows_cairo(work, log, cross)
    assert set(receipt['packages']) == set(package_names)
    assert set(receipt['files']) == {'libcairo-2.dll', 'libpixman-1-0.dll', 'native/cairo/licenses/cairo/COPYING', 'native/cairo/licenses/pixman/COPYING'}
    assert d._provision_windows_cairo(work, log, cross) == receipt and len(calls) == 1


def test_windows_extracted_inventory_case_spelling_and_exact_bytes():
    info = {'sha256': 'a'*64, 'size': 4, 'mode': 0o644}
    actual = {'Lib/site-packages/Package/data': info}
    expected = {'Lib/site-packages/package/data': info}
    assert not d._retained_matches(actual, expected)
    assert d._retained_matches(actual, expected, windows_paths=True)
    assert 'sha256' in d._retained_difference(actual, {next(iter(expected)): dict(info, sha256='b'*64)}, windows_paths=True)
    assert 'extra=1' in d._retained_difference(dict(actual, unrelated=info), expected, windows_paths=True)
    with pytest.raises(RuntimeError, match='Ambiguous retained file names'):
        d._retained_matches(actual, dict(expected, **actual), windows_paths=True)

def test_environment_reseals_only_finder_metadata_from_verified_archive(tmp_path, monkeypatch):
    import io, zipfile, stat
    work = tmp_path / 'work'; work.mkdir()
    root = tmp_path / 'server-builds'
    data = {'inputs': {'platform': 'win', 'arch': 'x64'},
            'wheels': {profile: {} for profile in d._ENVIRONMENT_PROFILES}}
    for profile in d._ENVIRONMENT_PROFILES:
        output = d._environment_archive(root, 'win', 'x64', profile)
        output.parent.mkdir(parents=True, exist_ok=True)
        scratch = tmp_path / profile
        (scratch / 'python/Lib').mkdir(parents=True)
        (scratch / 'python/python.exe').write_bytes(b'interpreter')
        (scratch / 'python/Lib/module.py').write_bytes(b'unchanged payload')
        (scratch / 'python/Lib/.DS_Store').write_bytes(b'Finder metadata')
        manifest = d._environment_candidate_manifest(data, profile)
        d._seal_environment_archive(scratch, output, manifest)
        assert 'python/Lib/.DS_Store' not in manifest['files']
        if profile == 'CinterEnv':
            # Reproduce the legacy archive using an actual regular ZIP member.
            info = zipfile.ZipInfo('python/Lib/.DS_Store')
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            payload = b'old Finder data'
            manifest['files'][info.filename] = {'sha256': hashlib.sha256(payload).hexdigest(),
                                                'size': len(payload), 'mode': 0o644}
            old = output.with_suffix('.old')
            with zipfile.ZipFile(output) as source, zipfile.ZipFile(old, 'w') as target:
                for member in source.infolist():
                    if member.filename != 'manifest.json':
                        target.writestr(member, source.read(member))
                target.writestr(info, payload)
                target.writestr('manifest.json', json.dumps(manifest))
            old.replace(output)
        assert d._verify_environment_archive(output, data, profile) == manifest
    original = {}
    for profile in d._ENVIRONMENT_PROFILES:
        path = d._environment_archive(root, 'win', 'x64', profile)
        original[profile] = (d._runtime_digest(path), d._verify_environment_archive(path, data, profile))
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path / name)
    monkeypatch.setattr(d.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'AMD64')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *args: ({}, {}, work, data))
    monkeypatch.setattr(d, '_retained_tree', lambda *a, **k: pytest.fail('No reinstall'))
    monkeypatch.setattr(d.subprocess, 'Popen', lambda *a, **k: pytest.fail('No reinstall'))
    log = io.StringIO()
    d._build_environments(root, 'win', log)
    assert 'Removed 1 Finder metadata members' in log.getvalue()
    for profile in d._ENVIRONMENT_PROFILES:
        path = d._environment_archive(root, 'win', 'x64', profile)
        current = d._verify_environment_archive(path, data, profile)
        prior_digest, prior = original[profile]
        assert current['files'] == {k:v for k,v in prior['files'].items() if not k.endswith('/.DS_Store')}
        if profile == 'CinterEnv':
            backup = path.with_name(path.name + '-finder-metadata-' + prior_digest)
            assert not backup.exists()
        else:
            assert d._runtime_digest(path) == prior_digest


def test_clean_environment_extraction_ignores_only_finder_metadata(tmp_path):
    payload = b'code'
    expected = {'module.py': {'sha256': hashlib.sha256(payload).hexdigest(), 'size': len(payload), 'mode': 0o644}}
    work = tmp_path / 'work'; work.mkdir()
    destination = tmp_path / 'first'
    def produce():
        destination.mkdir()
        (destination / 'module.py').write_bytes(payload)
        (destination / 'module.py').chmod(0o644)
        (destination / '.DS_Store').write_bytes(b'Finder metadata')
    identity = {'archive_sha256': 'a'*64}
    assert d._retained_tree(work, 'test', identity, destination, lambda _: None,
                            produce=produce, expected_files=expected)
    cache = next((work / 'Retained/test').iterdir()) / 'payload'
    (cache / '.DS_Store').write_bytes(b'changed by Finder')
    assert d._retained_tree(work, 'test', identity, tmp_path / 'second', lambda _: None,
                            expected_files=expected)
    (cache / 'module.py').write_bytes(b'bad!')
    assert not d._retained_tree(work, 'test', identity, tmp_path / 'third', lambda _: None,
                                expected_files=expected)
    # Unrelated extras still fail, even when Finder metadata is ignored.
    destination = tmp_path / 'extra'
    def produce_extra():
        produce()
        (destination / 'unexpected').write_bytes(b'not metadata')
    with pytest.raises(RuntimeError, match='extra=1'):
        d._retained_tree(work, 'extra', identity, destination, lambda _: None,
                         produce=produce_extra, expected_files=expected)


def test_lockard_headless_real_bytecode_and_quetzal(tmp_path):
    """Supporting fixture: execute actual compiled 0.3.2 core, not a mock VM."""
    import base64, runpy, shutil, struct, subprocess
    source = d.RUNTIME_SOURCE.parent/'ifserver/resources/Code/IFPlayer/Runtime/Libs/ZMachine'
    adapter = runpy.run_path(str(d.RUNTIME_SOURCE/'if_runtime.py'))
    bundle, inputs = adapter['bundle_zmachine'](source)
    assert source/'LICENSE' in inputs and 'globalThis.CinterZMachine' in bundle
    data = bytearray(2048); data[0] = 3
    for offset,value in ((4,1024),(6,1024),(8,128),(10,160),(12,384),(14,1024),(24,896),(26,1024)):
        struct.pack_into('>H',data,offset,value)
    data[129]=4; data[64]=32
    # print_char '>', sread, print_char '!', quit.
    code=bytes([0xe5,0x7f,62,0xe4,0x5f,64,0,0xe5,0x7f,33,0xba]);data[1024:1024+len(code)]=code
    encoded=base64.b64encode(data).decode('ascii')
    node=shutil.which('node')
    if not node: pytest.skip('Node is only a regression test runner; native RuntimeEnv acceptance is separate')
    script=tmp_path/'fixture.cjs'
    script.write_text(bundle+'\n'+adapter['HOST_JS']+'\n'+'''
const assert=require('node:assert/strict');
(async()=>{
  const story=STORY_BYTES;
  cinterStart(story,null); await new Promise(r=>setImmediate(r));
  assert(JSON.parse(cinterState()).ready); assert.equal(JSON.parse(cinterState()).output,'>');
  const snap=JSON.parse(cinterSnapshot()); assert.equal(snap.schema,'cinterforge.if.quetzal.v1');
  cinterStart(story,snap); await new Promise(r=>setImmediate(r));
  assert(JSON.parse(cinterState()).ready); assert.equal(JSON.parse(cinterState()).output,'>');
  cinterSubmit('look'); await new Promise(r=>setImmediate(r));
  const state=JSON.parse(cinterState()); assert(state.finished); assert(state.output.endsWith('look\\n!'));
})().catch(e=>{console.error(e);process.exitCode=1;});
'''.replace('STORY_BYTES',json.dumps(encoded)),encoding='utf-8')
    subprocess.run([node,str(script)],check=True,timeout=15)


def test_in_world_atlas_pff_overlays_zoom_and_exit(tmp_path):
    import io, runpy, struct, uuid
    from PIL import Image
    terminal=d.cinterforgeSiblingRepoPath('CinterForgeTerminal')
    if not terminal.is_dir():
        terminal=d.RUNTIME_SOURCE.parents[2]/'CinterForgeTerminal'
    mod=runpy.run_path(str(d._SERVER_ROOT/'ServerSDK/Bedrock/Display/CinterForgeBedrockMap.py'))
    world=tmp_path/'World'; root=world/'CinterForge/Maps/World'; dim=root/'Overworld';dim.mkdir(parents=True)
    folder=tmp_path/'display-io';folder.mkdir()
    (dim/'LiveMap POIs.json').write_text(json.dumps({'originX':0,'originZ':0}))
    (dim/'World POIs.json').write_text(json.dumps({'villages':[
        {'bellX':20,'bellZ':20,'minX':20,'minZ':20,'maxX':30,'maxZ':30},
        {'bellX':90,'bellZ':90,'minX':80,'minZ':80,'maxX':99,'maxZ':99}]}))
    (root/'MapAnnotations.json').write_text(json.dumps({'village:overworld:20:20':{
        'name':'Saved Town','color':'#123456','bounds':{'minX':10,'minZ':12,'maxX':50,'maxZ':60}},
        'village:overworld:90:90':{'hidden':True}}))
    (root/'MapPlayers.json').write_text(json.dumps({'players':[{'uuid':'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
        'playerName':'Player','dimension':'overworld','hasPosition':True,'posX':20,'posZ':20}]}))
    raw=io.BytesIO();Image.new('RGB',(128,128),'green').save(raw,format='PNG');tile=raw.getvalue()
    header=bytearray(1064)
    for at,val in ((4,106),(108,512),(124,1),(1052,128),(1056,128)):struct.pack_into('>I',header,at,val)
    (dim/'World Zoomify.pff').write_bytes(header+struct.pack('>Q',1072+len(tile))+tile)
    class Manager:
        def find_java_world(self,name):return {'id':'fixture','name':'World','path':str(world)}
        def craftmaster_output_root(self,row):return world/'CinterForge'
    maps=mod['DisplayMaps'](Manager(),folder);maps.start('screen','World',256,256,generate_missing=False)
    frame=maps.turn('screen',uuid.uuid4().hex)['map'];assert frame['tiles'];assert len(frame['overlays'])==2
    village,player=frame['overlays'];assert village['name']=='Saved Town' and village['color']=='#123456'
    assert player['name']=='Player'
    frame=maps.turn('screen',uuid.uuid4().hex,'zoom+')['map'];assert frame['overlays'][0]['box']!=village['box']
    assert maps.turn('screen',uuid.uuid4().hex,'exit')['mode']=='terminal'

    # Every Bedrock size uses the same native controls, but only 5x4 gives
    # terrain space to the directory. Include offscreen and no-position entries.
    record=json.loads((dim/'World POIs.json').read_text())
    for key in mod['CONTENT_LAYERS']:
        record[key]=[{'x':40,'y':64,'z':40},{'x':90,'y':64,'z':90}]
    for i in range(20):
        record['villages'].append({'bellX':200+i*10,'bellZ':200,'minX':200+i*10,'minZ':200,
            'maxX':205+i*10,'maxZ':205,'name':f'Town {i:02d}'})
    (dim/'World POIs.json').write_text(json.dumps(record))
    roster=json.loads((root/'MapPlayers.json').read_text())
    roster['players'] += [{'uuid':str(uuid.UUID(int=i+1)),'playerName':f'Visitor {i:02d}',
                           'hasPosition':False} for i in range(20)]
    (root/'MapPlayers.json').write_text(json.dumps(roster))
    maps=mod['DisplayMaps'](Manager(),folder,dialog_controls=True)
    for size in ((128,128),(256,256),(384,384),(512,512),(256,128),(384,256),(512,384),(640,512)):
        maps.start('screen','World',*size,generate_missing=False)
        def turn(action='refresh'):return maps.turn('screen',uuid.uuid4().hex,action)['map']
        frame=turn();assert not frame['buttons'] and frame['view_height']==size[1]
        assert len(frame['layers'])==13
        assert {x['key'] for x in frame['layers'] if x['visible']}=={'players','places','spawn'}
        assert ('directory' in frame)==(size==(640,512))
        if size!=(640,512):
            assert frame['map_width']==size[0]
            with pytest.raises(ValueError,match='5×4'):turn('list:players:next')
        else:
            assert frame['map_width']==432
            assert frame['directory']['players']['total']==21
            assert frame['directory']['places']['total']==21 # excludes hidden place
            assert frame['directory']['players']['rows'][0]['name']=='1. Player'
            assert frame['directory']['places']['rows'][0]['name']=='Saved Town'
            second=turn('list:players:next')['directory']['players']
            assert second['page']==1 and len(second['rows'])==7
            assert second['rows'][-1]['name']=='21. Visitor 19'
            assert turn('list:players:next')['directory']['players']==second
            assert turn('list:places:next')['directory']['places']['rows'][-1]['name']=='Town 19'
            # Lists do not depend on which markers are visible.
            assert turn('layer:players')['directory']['players']==second
        frame=turn('layer:all')
        assert all(x['visible'] for x in frame['layers'])
        content=[x for x in frame['overlays'] if x['kind']=='content']
        assert len(content)==1 and set(content[0]['colors'])=={v[1] for v in mod['CONTENT_LAYERS'].values()}
        assert turn('layer:all')['overlays']==[]
        frame=turn('layer:chests')
        assert all(x['kind']=='content' for x in frame['overlays'])
        assert set(frame['overlays'][0]['colors'])=={'#ffd24a'}
        assert maps.turn('screen',uuid.uuid4().hex,'exit')['mode']=='terminal'


def test_standalone_display_modes_survive_worker_restart(tmp_path, monkeypatch):
    import io, runpy, shutil, struct, sys, uuid
    from PIL import Image
    terminal=d.cinterforgeSiblingRepoPath('CinterForgeTerminal')
    if not terminal.is_dir():
        terminal=d.RUNTIME_SOURCE.parents[2]/'CinterForgeTerminal'
    payload=tmp_path/'host';payload.mkdir()
    for name in ('display_host.py','if_runtime.py'):shutil.copyfile(d.RUNTIME_SOURCE/name,payload/name)
    shutil.copyfile(d._SERVER_ROOT/'ServerSDK/Bedrock/Display/CinterForgeBedrockMap.py',payload/'CinterForgeBedrockMap.py')
    shutil.copyfile(terminal/'webapp/data/if_titles.json',payload/'if_titles.json')
    monkeypatch.setattr(sys,'path',list(sys.path));monkeypatch.delitem(sys.modules,'CinterForgeBedrockMap',raising=False)
    monkeypatch.delitem(sys.modules,'if_runtime',raising=False)
    mod=runpy.run_path(str(payload/'display_host.py'))
    world=tmp_path/'World';root=world/'CinterForge/Maps/World';dim=root/'Overworld';dim.mkdir(parents=True)
    (world/'level.dat').write_bytes(b'fixture')
    (dim/'LiveMap POIs.json').write_text(json.dumps({'originX':0,'originZ':0}))
    raw=io.BytesIO();Image.new('RGB',(128,128),'green').save(raw,format='PNG');tile=raw.getvalue()
    header=bytearray(1064)
    for at,val in ((4,106),(108,512),(124,1),(1052,128),(1056,128)):struct.pack_into('>I',header,at,val)
    (dim/'World Zoomify.pff').write_bytes(header+struct.pack('>Q',1072+len(tile))+tile)
    queue=tmp_path/'display-io';queue.mkdir();stories=tmp_path/'IF/Titles';stories.mkdir(parents=True)
    inventory={'worlds':[{'id':'fixture','name':'World','path':str(world),'edition':'java'}]}
    def host():return mod['DisplayHost'](queue,inventory,'fixture',stories)
    h=host();screen='cinter_'+uuid.uuid4().hex;other='cinter_'+uuid.uuid4().hex
    def turn(h,command='',action=None,screen=screen):
        return h.command(uuid.uuid4().hex,{'screen':screen,'command':command,'action':action,'width':256,'height':256,'operator':True})
    frame=turn(h,'craftmaster')['map'];assert frame['view_height']==256 and not frame['buttons'] and frame['tiles']
    turn(h,action='zoom+');turn(h,action='right');turn(h,action='layer:chests');turn(h,action='layer:players');saved=h.read_state(screen);assert saved['mode']=='map' and 'chests' in saved['layers'] and 'players' not in saved['layers']
    h.close();h=host();frame=turn(h,action='resume')['map'];assert frame['view_height']==256 and not frame['buttons'];assert h.read_state(screen)==saved
    # Pre-layer saved sessions remain resumable with the original default layers.
    previous={k:v for k,v in saved.items() if k not in ('layers','list_pages')}
    h.close();h=host();h.state_path(screen).write_text(json.dumps(previous))
    assert {x['key'] for x in turn(h,action='resume')['map']['layers'] if x['visible']}=={'players','places','spawn'}
    assert turn(h,action='resume',screen=other)['mode']=='terminal'
    assert turn(h,action='nether')['map']['dimension']=='Nether';h.close();h=host()
    assert turn(h,action='resume')['map']['dimension']=='Nether'
    assert turn(h,action='overworld')['map']['dimension']=='Overworld'
    assert turn(h,action='exit')['mode']=='terminal';h.close();h=host();assert turn(h,action='resume')['mode']=='terminal'
    # Exercise dispatch/active story selection independently of native V8 (the
    # actual Lockard bytecode + snapshot test above exercises the VM itself).
    class Story:
        finished=False;startup_output='Existing story prompt'
        def __init__(self,story,root,save):self.save=save
        def wait(self):return {'output':self.startup_output}
        def submit(self,command,**kw):return {'output':command,'finished':command=='quit'}
        def close(self):pass
    g=mod['DisplayHost'].start_story.__globals__
    monkeypatch.setitem(g,'ZMachineHeadless',Story)
    monkeypatch.setitem(g,'acquire_story',lambda cache,item:cache/item['file'])
    assert turn(h,'play zork1')['mode']=='if'; assert h.read_state(screen)=={'mode':'if','story':'zork1'}
    h.close();h=host();assert turn(h,action='resume')['output']=='Existing story prompt'
    assert turn(h,'look')['mode']=='if';assert turn(h,'quit')['mode']=='terminal'
    h.close();h=host();assert turn(h,action='resume')['mode']=='terminal'
    h.close()
    sys.modules.pop('CinterForgeBedrockMap',None);sys.modules.pop('if_runtime',None)


def test_standalone_map_dialog_only_and_reopens_current_mode(tmp_path, monkeypatch):
    """Exercise real plugin callbacks with an isolated form/SDK adapter fixture."""
    import runpy, sys, types
    from PIL import Image
    from types import SimpleNamespace as NS
    class Form:
        def __init__(self,**kwargs):self.__dict__.update(kwargs);self.buttons=[]
        def add_button(self,label):self.buttons.append(label);return self
    class ActionForm(Form):pass
    class ModalForm(Form):pass
    for name,attributes in {
        'endstone':{'Player':object}, 'endstone.event':{'event_handler':lambda f:f,'ScriptMessageEvent':object,'PlayerQuitEvent':object,'PlayerChatEvent':object},
        'endstone.form':{'ActionForm':ActionForm,'ModalForm':ModalForm,'TextInput':lambda *a,**k:None},
        'endstone.plugin':{'Plugin':object},'endstone_mediaplayer':{'mediaplayer':lambda:None},
        'terminal_mount':{k:None for k in ('SLOTS','blank','filled_panel','panel_geometry','tile_label','write_slot','remember_map_ids','repair_map_ids')},
    }.items():
        module=types.ModuleType(name);module.__dict__.update(attributes);monkeypatch.setitem(sys.modules,name,module)
    terminal=d.cinterforgeSiblingRepoPath('CinterForgeTerminal')
    if not terminal.is_dir():
        terminal=d.RUNTIME_SOURCE.parents[2]/'CinterForgeTerminal'
    source=d._SERVER_ROOT/'ServerSDK/Bedrock/Display/cinterforge_display.py'
    mod=runpy.run_path(str(source));plugin=mod['CinterForgeDisplay']()
    name='cinter_'+'1'*32
    class Screen:
        def info(self):return NS(pixel_width=128,pixel_height=128)
        def update_region(self,x,y,w,h,raw,**kwargs):self.frame=Image.frombytes('RGBA',(w,h),raw)
    screen=Screen();plugin.mp=NS(screen=lambda _:screen);plugin.hosted=True;plugin.io=tmp_path
    for key,value in {'pending':{},'transcripts':{},'story_modes':set(),'map_modes':{},'dialog_maps':set(),'restored':{name},'resume_requests':set(),'map_refresh':{},'map_clicks':{},'focus':{},'mount_ready':True,'mounts':{}}.items():setattr(plugin,key,value)
    callbacks=[];events=[]
    class Player:
        name='Test';unique_id='test';is_op=True;form=None
        def send_form(self,form):self.form=form
        def close_form(self):
            if self.form:
                form,self.form=self.form,None;form.on_close(self)
        def send_message(self,message):pass
    class Chat:
        def __init__(self,p,message):self.player=p;self.message=message;self.is_cancelled=False
        def cancel(self):self.is_cancelled=True
    player=Player();plugin.server=NS(get_player=lambda _:player,scheduler=NS(run_task=lambda p,cb,**kw:callbacks.append(cb)))
    plugin.emit_mount=lambda event,data:events.append((event,data));plugin.end_focus=lambda _:None
    plugin.logger=NS(info=lambda _:None,warning=lambda _:None,error=lambda _:None)
    def deliver(result,tile=False):
        request=next(iter(plugin.pending));(tmp_path/(request+'.response.json')).write_text(json.dumps(result))
        if tile:
            bundle=tmp_path/(request+'.tiles');bundle.mkdir();Image.new('RGBA',(128,128),(0,100,0,255)).save(bundle/'0-0-0.png')
        plugin.poll()
        while callbacks:callbacks.pop(0)()
    frame={'title':'World','dimension':'Overworld','width':128,'height':128,'view_height':128,'buttons':[],
           'tiles':[['0-0-0.png',0,0,128,128]],'status':'Overworld','overlays':[]}
    def chat(message,p=player):
        event=Chat(p,message);plugin.chat_input(event);return event.is_cancelled
    assert not chat('normal multiplayer chat')
    # A Story Arcade has its own native session, never the legacy form or
    # standalone interpreter request. The same physical screen remains.
    plugin.arcades={};commands=[]
    plugin.server.command_sender=object()
    plugin.server.dispatch_command=lambda sender,command:commands.append(command)
    plugin.open_arcade(player,name,'workstation')
    assert plugin.is_chat_focus(plugin.focus[player.unique_id]) and player.form is None
    assert 'arcade_open' in commands[-1]
    assert chat('play zork1') and 'arcade_chat' in commands[-1] and not plugin.pending
    token='2'*32;Image.new('RGB',(1024,1024),(0,200,0)).save(tmp_path/(token+'.arcade.png'))
    q={'screen':name,'object':'workstation','frame':token,'nonce':'a'*48,'_receipt':'b'*32}
    plugin.arcade_frame(player,q)
    assert screen.frame.size==(128,128) and screen.frame.getpixel((0,0))==(0,200,0,255)
    assert json.loads(commands[-1].split(' ',2)[2])['error']==''
    last=screen.frame.tobytes();assert chat(':exit') and not plugin.focus
    assert 'arcade_close' in commands[-1] and screen.frame.tobytes()==last
    assert not chat('normal chat again');plugin.arcades.clear()
    plugin.open_form(player,name);assert player.form is None and plugin.is_chat_focus(plugin.focus[player.unique_id])
    other=Player();other.unique_id='other';other.name='Other'
    assert not chat('ordinary chat',other)
    assert chat('a'*181) and not plugin.pending
    player.is_op=False
    assert chat('play zork1') and not plugin.pending
    player.is_op=True
    cancelled=Chat(player,'already cancelled');cancelled.cancel()
    plugin.chat_input(cancelled);assert not plugin.pending
    frame['layers']=[{'key':'players','label':'Players','visible':True},{'key':'chests','label':'Chests','visible':False}]
    assert chat('craftmaster');assert chat('second command while busy') and len(plugin.pending)==1;deliver({'mode':'map','map':frame},tile=True)
    assert isinstance(player.form,ActionForm) and player.form.buttons[0]=='Done'
    assert 'Hide Players' in player.form.buttons and 'Show Chests' in player.form.buttons
    assert not any('Places (' in b for b in player.form.buttons)
    assert screen.frame.getpixel((0,0))==(0,100,0,255) and screen.frame.getpixel((127,127))==(0,100,0,255)
    assert ('map_mode',{'screen':name,'active':False}) in events
    # Native Done response consumes only the form, never sends an exit command.
    map_frame=screen.frame.tobytes();old_form=player.form
    old_form.on_submit(player,0);assert name in plugin.map_modes and not plugin.focus and not plugin.pending
    plugin.open_form(player,name);assert isinstance(player.form,ActionForm)
    old_form.on_close(player);assert plugin.focus # late close cannot dismiss new form
    assert screen.frame.tobytes()==map_frame
    player.form.on_submit(player,player.form.buttons.index('+ Zoom in'))
    request=next(iter(plugin.pending));assert json.loads((tmp_path/(request+'.request.json')).read_text())['action']=='zoom+'
    deliver({'mode':'map','map':frame},tile=True);assert isinstance(player.form,ActionForm)
    player.form.on_submit(player,player.form.buttons.index('Show Chests'))
    request=next(iter(plugin.pending));assert json.loads((tmp_path/(request+'.request.json')).read_text())['action']=='layer:chests'
    frame['layers'][1]['visible']=True
    deliver({'mode':'map','map':frame},tile=True);assert 'Hide Chests' in player.form.buttons
    player.close_form();assert name in plugin.map_modes and not plugin.focus
    plugin.open_form(player,name);assert 'Hide Chests' in player.form.buttons
    player.form.on_submit(player,player.form.buttons.index('Return to Terminal'));deliver({'mode':'terminal','output':'CraftMaster map closed.'})
    assert player.form is None and name not in plugin.map_modes and plugin.is_chat_focus(plugin.focus[player.unique_id])
    assert chat(':exit');assert not plugin.focus and not plugin.pending
    assert not chat('normal multiplayer chat')
    plugin.transcripts.clear();assert 'CraftMaster map closed.' in plugin.saved_transcript(name)
    plugin.open_form(player,name);assert chat('play zork1')
    deliver({'mode':'if','replace':True,'output':'Story prompt'});assert name in plugin.story_modes
    assert player.form is None and plugin.is_chat_focus(plugin.focus[player.unique_id])
    assert chat('look');assert player.form is None
    assert chat(':exit');assert not plugin.focus and name in plugin.story_modes
    deliver({'mode':'if','replace':True,'output':'You see a lamp.'})
    assert not plugin.focus and player.form is None and name in plugin.story_modes
    plugin.open_form(player,name);assert player.form is None and plugin.is_chat_focus(plugin.focus[player.unique_id])
    assert 'You see a lamp.' in plugin.saved_transcript(name)
    assert chat(':exit');assert not plugin.focus
    plugin.open_form(player,name)
    plugin.quit(NS(player=player));assert not plugin.focus
    assert not chat('normal multiplayer chat after quit')
    plugin.open_form(player,name)
    state=plugin.focus[player.unique_id]
    plugin.focus[player.unique_id]=(state[0],state[1],0,state[3])
    assert chat('expired command') and not plugin.focus and not plugin.pending
    assert not chat('normal multiplayer chat after expiry')
    # 5x4 sidebar is rendered by the same native map renderer; smaller screens
    # retain their complete terrain area. List paging is a native action.
    screen.info=lambda:NS(pixel_width=640,pixel_height=512)
    big={'title':'World','dimension':'Overworld','width':640,'height':512,'view_height':512,
         'map_width':432,'buttons':[],'tiles':[['0-0-0.png',0,0,432,512]],'status':'Overworld',
         'overlays':[{'kind':'content','point':[20,20],'name':'','color':'#ffd24a','colors':['#ffd24a']},
                     {'kind':'village','box':[50,50,100,100],'color':'#f97316','name':'Saved Town'}],
         'layers':frame['layers'],'directory':{
             'players':{'rows':[{'name':'1. Player','color':'#38bdf8'}],'total':15,'page':0,'pages':2},
             'places':{'rows':[{'name':'Saved Town','color':'#f97316'}],'total':1,'page':0,'pages':1}}}
    bundle=tmp_path/'sidebar';bundle.mkdir();Image.new('RGBA',(128,128),(0,100,0,255)).save(bundle/'0-0-0.png')
    plugin.render_map(name,big,bundle)
    assert set(plugin.map_modes)=={name} and plugin.dialog_maps=={name}
    assert screen.frame.size==(640,512)
    assert screen.frame.getpixel((431,511))==(0,100,0,255)
    assert screen.frame.getpixel((639,511))!=(0,100,0,255)
    assert screen.frame.getpixel((20,20))!=(0,100,0,255)
    plugin.open_form(player,name)
    assert 'Players (1/2) →' in player.form.buttons and not any('Places (' in b for b in player.form.buttons)
    player.form.on_submit(player,player.form.buttons.index('Players (1/2) →'))
    request=next(iter(plugin.pending));assert json.loads((tmp_path/(request+'.request.json')).read_text())['action']=='list:players:next'
    big['directory']['players'].update(page=1,rows=[{'name':'15. Last Player','color':'#38bdf8'}])
    deliver({'mode':'map','map':big},tile=True)
    assert '← Players (2/2)' in player.form.buttons
    player.form.on_submit(player,0);assert not plugin.focus and not plugin.pending
    plugin.open_form(player,name);assert '← Players (2/2)' in player.form.buttons
    player.close_form()
    # Check the real, title-scoped client JSON UI routes Done to cancellation
    # and Enter to submission. This is not a live Bedrock keystroke test.
    craftmaster=d.cinterforgeSiblingRepoPath('cinterforge-craftmaster')
    import runpy
    pack = runpy.run_path(str(craftmaster/'data/CinterForgeBedrockAccess.py'))['authored_essentials_roots'](craftmaster/'data')['bedrock_terminal_resources']
    ui=json.loads((pack/'ui/server_form.json').read_text())
    bar=ui['cinter_command']['controls'][0]['bar']['controls']
    done=bar[1]['done@common_buttons.light_text_button']
    assert done['$button_text']=='Done' and done['$pressed_button_name']=='button.menu_exit'
    assert done['button_mappings'][0]['to_button_id']=='button.menu_exit'
    assert any(x['from_button_id']=='button.menu_ok' and x['to_button_id']=='button.submit_custom_form'
               for x in ui['cinter_input@common.text_edit_box']['button_mappings'])
    assert 'CinterForge Terminal' in ui['long_form']['modifications'][0]['value'][1]['source_property_name']


@pytest.mark.parametrize('profile', ['CinterEnv', 'RuntimeEnv'])
def test_installed_python_checkpoint_ignores_finder_only(tmp_path, profile):
    label = profile + '-installed-python'
    identity = {'install_recipe': 'isolated-offline-ensurepip-no-compile-v1'}
    messages = []
    first = tmp_path / 'first'
    def produce():
        (first / 'lib').mkdir(parents=True)
        (first / 'lib/module.py').write_bytes(b'verified module')
        (first / 'lib/.DS_Store').write_bytes(b'Finder metadata')
    assert d._retained_tree(tmp_path, label, identity, first, messages.append, produce=produce)
    cache = next((tmp_path / 'Retained' / label).iterdir())
    receipt_path = cache / 'receipt.json'
    receipt = json.loads(receipt_path.read_text())
    assert 'lib/.DS_Store' not in receipt['files']
    # Reproduce a prior receipt that included Finder metadata, then Finder
    # changing the file after the checkpoint was sealed.
    receipt['files'] = d._retained_inventory(cache / 'payload')
    receipt_path.write_text(json.dumps(receipt))
    (cache / 'payload/lib/.DS_Store').write_bytes(b'new Finder bytes')
    second = tmp_path / 'second'
    assert d._retained_tree(tmp_path, label, identity, second, messages.append,
                            produce=lambda: pytest.fail('No reinstall'))
    assert (second / 'lib/module.py').read_bytes() == b'verified module'
    (cache / 'payload/lib/module.py').write_bytes(b'changed module')
    assert not d._retained_tree(tmp_path, label, identity, tmp_path / 'third', messages.append)
    assert 'lib/module.py sha256' in messages[-1]
    assert not list((tmp_path / 'Retained' / label).glob('*-rejected-*'))


def test_verified_extractor_retries_only_transient_error_in_fresh_tree(tmp_path, monkeypatch):
    import errno
    source = tmp_path / 'input.tar.gz'
    destination = tmp_path / 'python'
    calls, messages = [], []
    def extract(archive, target):
        assert archive == source and not target.exists()
        calls.append(target)
        target.mkdir()
        if len(calls) == 1:
            (target / 'partial').write_bytes(b'not reusable')
            raise OSError(errno.ENOTEMPTY, 'Directory not empty', 'lib')
        (target / 'verified').write_bytes(b'complete')
    monkeypatch.setattr(d.time, 'sleep', lambda _: None)
    d._extract_environment_python({'_extract_portable': extract}, source, destination, messages.append)
    assert len(calls) == 2
    assert (destination / 'verified').read_bytes() == b'complete'
    assert not (destination / 'partial').exists()
    assert not list(tmp_path.glob('python-extract-rejected-*'))
    assert 'retrying verified archive' in messages[0]
    failures = []
    def bad(archive, target):
        failures.append(archive)
        raise OSError(errno.EACCES, 'permission denied')
    with pytest.raises(OSError, match='permission denied'):
        d._extract_environment_python({'_extract_portable': bad}, source, tmp_path / 'denied', messages.append)
    assert len(failures) == 1


def test_pack_only_update_reuses_both_mac_environment_archives(tmp_path, monkeypatch):
    import io
    work = tmp_path / 'work'; work.mkdir()
    root = tmp_path / 'output'
    data = {'inputs': {'platform': 'mac', 'arch': 'arm64'},
            'wheels': {'CinterEnv': {}, 'RuntimeEnv': {}}}
    prior = {'CinterEnv': '5a06d003dd5d5195a195412ef0ffd70d2837fb119fbbd03a17c1ae4609a50302',
             'RuntimeEnv': '38b0d4ddd62dd3982f7723cbe8659d3d26bef70c0033bab74cd3a8991f60919d'}
    original = {}
    for profile, producer in prior.items():
        scratch = work / profile
        executable = scratch / 'python/bin/python'
        executable.parent.mkdir(parents=True)
        executable.write_bytes(profile.encode()); executable.chmod(0o755)
        manifest = d._environment_candidate_manifest(data, profile)
        manifest['producer_sha256'] = producer
        out = d._environment_archive(root, 'mac', 'arm64', profile)
        out.parent.mkdir(parents=True, exist_ok=True)
        d._seal_environment_archive(scratch, out, manifest)
        original[profile] = d._runtime_digest(out)
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path / name)
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d, '_environment_wheel_inputs', lambda *args: ({}, {}, work, data))
    monkeypatch.setattr(d, '_retained_tree', lambda *a, **k: pytest.fail('No reinstall'))
    monkeypatch.setattr(d.subprocess, 'Popen', lambda *a, **k: pytest.fail('No pip'))
    log = io.StringIO()
    d._build_environments(root, 'mac', log)
    assert log.getvalue().count('Reusing verified Python environment candidate') == 2
    d._stage_environments(root, 'mac', lambda _: None)
    for profile, checksum in original.items():
        assert d._runtime_digest(d._environment_archive(root, 'mac', 'arm64', profile)) == checksum
        assert d._runtime_digest(d._environment_archive(root / 'Staged' / d.RUNTIME_VERSION, 'mac', 'arm64', profile)) == checksum


def test_relocated_inform_acceptance_uses_shared_glulx_probe():
    import inspect
    code = inspect.getsource(d._test_environments)
    assert 'inspect.getsource(_foreign_if_smoke)' in code
    assert 'acceptance.z8' not in code
    probe = inspect.getsource(d._foreign_if_smoke)
    assert 'craftu.ulx' in probe and 'compile_ni_glulx' in probe
    assert 'ZMachineHeadless' not in probe


def test_foreign_craftu_smoke_compiles_release_and_requires_real_command_result(tmp_path, monkeypatch):
    import inspect, sys, types
    from cf.ifserver.maintenance import update_data
    p = tmp_path / 'python'
    work = tmp_path / 'IFAcceptance'
    work.mkdir()
    source = work / 'story.ni'
    source.write_text('"CraftMaster University" by CinterForge\n\nThe Front Gate is a room.\n')
    calls = []
    from cf.build_cinterforge.interactiveFiction import build_if_inform_toolchain as inform
    standalone = p/'iftoolchain/Tools/Inform/linux-x64/inform6'
    monkeypatch.setattr(inform, 'require_standalone_inform6', lambda tools, system: standalone)
    def compile_standalone(source_path, output):
        assert source_path == work/'standalone.inf' and 'Include "Parser";' in source_path.read_text()
        assert output == work/'standalone.z8'
        assert __import__('os').environ['CINTERFORGE_INFORM6'] == str(standalone)
        calls.append('standalone')
        output.write_bytes(b'\x00'*60 + b'6.44')
    monkeypatch.setattr(update_data, 'compile_inform6', compile_standalone)
    def compile_story(root, source_path, output, *, release=False):
        assert root == work and source_path == source and release
        calls.append('compile')
        output.write_bytes(b'compiled fixture')
    monkeypatch.setattr(update_data, 'compile_ni_glulx', compile_story)
    monkeypatch.setattr(update_data, 'validate_glulx', lambda output: calls.append('validate'))
    class Machine:
        finished = False
        startup_output = 'CraftMaster University\nFront Gate\n>'
        def __init__(self, output, root):
            assert output.read_bytes() == b'compiled fixture' and root == p/'iftoolchain/Tools/Glulxe'
            assert output.suffix == '.ulx'
            calls.append('start')
        def submit(self, command):
            assert command == 'north'
            calls.append('north')
            return dict(ready=True, finished=False, output='Front Gate\n> north\nMoat Bridge\n>')
        def close(self): calls.append('close')
    def load_host(path):
        assert Path(path) == p/'iftoolchain/CinterForgeServer/cf/runtime/if_runtime.py'
        return {'GlulxeHeadless': Machine}
    monkeypatch.setattr(d.runpy, 'run_path', load_host)
    monkeypatch.setattr(sys, 'path', sys.path[:])
    for name in ('CINTERFORGE_IF_TOOLCHAIN_ROOT','CINTERFORGE_STORAGE_ROOT','CINTERFORGE_IF_RUNTIME_ROOT','CINTERFORGE_INFORM_HOME','CINTERFORGE_IF_BROWSER_CODE_ROOT','CINTERFORGE_INFORM7_COMPILE','CINTERFORGE_INF7','CINTERFORGE_IF_TOOL_BIN','CINTERFORGE_INFORM6'):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv(name, 'fixture')
    compile(inspect.getsource(d._foreign_if_smoke), '<target smoke>', 'exec')
    d._foreign_if_smoke(str(p))
    assert calls == ['standalone', 'compile', 'validate', 'start', 'north', 'close']
    monkeypatch.setattr(Machine, 'submit', lambda self, command: dict(ready=True, finished=False, output='Front Gate'))
    with pytest.raises(RuntimeError, match='did not reach Moat Bridge'):
        d._foreign_if_smoke(str(p))
    assert calls[-1] == 'close'


@pytest.mark.parametrize('failure', [None, 'archive', 'member', 'probe'])
def test_linux_native_acceptance_preserves_case_distinct_members(tmp_path, failure):
    """Execute the exact guest script with a real case-sensitive ZIP extraction."""
    import os, stat, subprocess, sys, zipfile
    # The fixture runs on Linux, not an ordinary case-insensitive Mac volume.
    if sys.platform != 'linux':
        pytest.skip('requires a native case-sensitive Linux test filesystem')
    archive = tmp_path / 'fixture.zip'
    files = {
        'python/share/terminfo/A/Aterm': (b'upper', 0o644),
        'python/share/terminfo/a/aterm': (b'lower', 0o644),
        'python/share/terminfo/E/Eterm': (b'upper E', 0o644),
        'python/share/terminfo/e/eterm': (b'lower e', 0o644),
        'python/bin/cinter-python': (
            ('#!/bin/sh\nexec "' + sys.executable + '" "$@"\n').encode(), 0o755),
    }
    manifest = {}
    with zipfile.ZipFile(archive, 'w') as out:
        for name, (payload, mode) in files.items():
            member = zipfile.ZipInfo(name)
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | mode) << 16
            out.writestr(member, payload)
            manifest[name.removeprefix('python/')] = {
                'sha256': hashlib.sha256(payload).hexdigest(), 'size': len(payload), 'mode': mode}
    story = tmp_path / 'story.ni'; story.write_text('fixture story')
    marker = '__CINTER_LINUX_ACCEPTANCE_PYTHON__'
    probe = '''import os,sys
from pathlib import Path
root = Path(sys.argv[1])
assert root.parent == Path.cwd()
assert root.parent.parent == Path('/tmp')
assert Path(os.environ['TMPDIR']).parent == root.parent
assert (root/'share/terminfo/A/Aterm').read_bytes() == b'upper'
assert (root/'share/terminfo/a/aterm').read_bytes() == b'lower'
assert (root/'share/terminfo/E/Eterm').read_bytes() == b'upper E'
assert (root/'share/terminfo/e/eterm').read_bytes() == b'lower e'
assert (root.parent/'IFAcceptance/story.ni').read_text() == 'fixture story'
print('native fixture probe passed', flush=True)
'''
    if failure == 'probe':
        probe += '\nraise RuntimeError("deliberate probe failure")\n'
    job = {'archive': str(archive), 'archive_sha256': d._runtime_digest(archive),
           'files': manifest, 'entrypoint': 'python/bin/cinter-python',
           'python_marker': marker, 'probes': [['-c', probe, marker]],
           'diagnostics': str(tmp_path), 'craftu_source': str(story),
           'craftu_sha256': d._runtime_digest(story)}
    if failure == 'archive':
        job['archive_sha256'] = '0' * 64
    if failure == 'member':
        manifest['share/terminfo/a/aterm']['sha256'] = '0' * 64
    script = tmp_path / 'native-acceptance.py'; script.write_text(d._linux_acceptance_script())
    config = tmp_path / 'native-acceptance.json'; config.write_text(json.dumps(job))
    # Simulate the cross runner overriding TMPDIR to a shared host path.
    result = subprocess.run([sys.executable, '-B', '-u', str(script), str(config)],
                            cwd=tmp_path, env=dict(os.environ, TMPDIR=str(tmp_path)),
                            capture_output=True, text=True)
    assert (archive.is_file() and story.read_text() == 'fixture story')
    if failure is None:
        assert result.returncode == 0, result.stderr
        assert 'exact manifest PASS' in result.stdout
        assert 'native fixture probe passed' in result.stdout
    else:
        assert result.returncode != 0
        expected = {'archive': 'archive changed while copying',
                    'member': 'extracted bytes differ', 'probe': 'deliberate probe failure'}
        assert expected[failure] in result.stderr
        if failure == 'probe':
            with tarfile.open(tmp_path/'IFAcceptance.tar.gz') as retained:
                assert retained.extractfile('IFAcceptance/story.ni').read() == b'fixture story'
        else:
            assert 'native fixture probe passed' not in result.stdout


@pytest.mark.parametrize('change', ['none', 'source', 'archive', 'producer', 'missing', 'malformed', 'legacy'])
@pytest.mark.parametrize('previous', ['685b1b5779ce50013d3933d982bb09048ff74b02226ba4c60c0a7739f1955d71', '3af094f4c0d19800a5d3b590997b2232330e825734d984392a5ad0730f5d105d'])
def test_incremental_environment_acceptance_skips_only_current_profiles(tmp_path, monkeypatch, change, previous):
    import io
    import sys
    import types
    import zipfile
    from contextlib import contextmanager
    from cf.build_cinterforge.interactiveFiction import lifecycle as ifp
    system, arch = 'linux', 'x64'
    monkeypatch.setenv('CINTERFORGE_ROOT', str(tmp_path / 'CinterForge'))
    source = d._craftu_source(tmp_path)
    source.parent.mkdir(parents=True)
    source.write_text('CraftU fixture')
    monkeypatch.setattr(d, 'cinterforgeBuildsRootPath', lambda: tmp_path)
    monkeypatch.setattr(d, 'cinterforgeSiblingRepoPath', lambda name: tmp_path)
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(ifp, 'validate_environment', lambda *args: None)
    data = {'inputs': {'platform': system, 'arch': arch}, 'wheels': {p: {} for p in d._ENVIRONMENT_PROFILES}}
    exe = tmp_path / 'exe'; exe.write_bytes(b'fixture'); exe.chmod(0o755)
    receipts = {}
    for profile in d._ENVIRONMENT_PROFILES:
        built = d._environment_archive(tmp_path, system, arch, profile)
        staged = d._environment_archive(tmp_path/'Staged'/d.RUNTIME_VERSION, system, arch, profile)
        built.parent.mkdir(parents=True, exist_ok=True); staged.parent.mkdir(parents=True, exist_ok=True)
        manifest = {'schema': d._ENVIRONMENT_SCHEMA, 'version': d.RUNTIME_VERSION, 'profile': profile,
                    'inputs': data['inputs'], 'wheels': {}, 'producer_sha256': previous,
                    'complete_environment': False, 'files': {'python/bin/python': {'mode': 0o755, 'size': exe.stat().st_size, 'sha256': d._runtime_digest(exe)}}}
        with zipfile.ZipFile(built, 'w') as z:
            z.write(exe, 'python/bin/python'); z.writestr('manifest.json', json.dumps(manifest))
        d.shutil.copy2(built, staged)
        receipt = d._environment_acceptance(tmp_path, system, arch, profile, staged, d._runtime_digest(staged), d._environment_native_status(system, profile))
        receipt['test_producer_sha256'] = previous
        if profile == 'RuntimeEnv':
            receipt['passed_probes'].extend((d._CRAFTU_SMOKE_PROBE, d._DIALOGUE_SMOKE_PROBE))
            if change != 'legacy': receipt['craftu_sha256'] = d._runtime_digest(source)
            if change == 'producer': receipt['test_producer_sha256'] = '0'*64
        path = d._environment_test_receipt(tmp_path, system, arch, profile)
        d._write_environment_json(path, receipt)
        receipts[profile] = path
    if change == 'source': source.write_text('Changed CraftU fixture')
    if change == 'archive': staged.write_bytes(b'invalid zip')
    if change == 'missing': receipts['RuntimeEnv'].unlink()
    if change == 'malformed': receipts['RuntimeEnv'].write_text('[]')
    cinter_before = receipts['CinterEnv'].read_bytes()
    runtime_before = receipts['RuntimeEnv'].read_bytes() if receipts['RuntimeEnv'].exists() else None
    attempts = []; guest = []
    @contextmanager
    def backend(*args, **kwargs):
        guest.append('started'); yield
    # The backend is not needed at all when receipts match. For stale cases
    # stop deliberately before any real guest commands; assert the pending
    # profile and receipt invalidation rather than fabricating a Test pass.
    host = types.ModuleType('host'); host.__path__ = []
    life = types.ModuleType('host.lifecycle'); life.__path__ = []
    windows = types.ModuleType('host.windows'); windows.__path__ = []
    backend_module = types.ModuleType('host.lifecycle.amd64_backend'); backend_module.managed_amd64_backend = backend
    cross_module = types.ModuleType('host.windows.windows_environment'); cross_module.WindowsCrossEnvironment = lambda *args: types.SimpleNamespace(ensure_portable_image=lambda: object())
    for module in (host, life, windows, backend_module, cross_module): monkeypatch.setitem(sys.modules, module.__name__, module)
    def inputs(system, arch, profile, runtime_only):
        if guest:
            attempts.append(profile)
            assert not receipts[profile].exists()
            raise RuntimeError('fixture stops before execution')
        return None, None, None, data
    monkeypatch.setattr(d, '_profile_inputs', inputs)
    log = io.StringIO()
    if change == 'none':
        d._test_environments(tmp_path, 'linux', log)
        assert not guest and not attempts
        assert receipts['RuntimeEnv'].read_bytes() == runtime_before
        assert 'SKIP linux/x64 RuntimeEnv' in log.getvalue()
        assert not (tmp_path/'Intermediates/EnvironmentAcceptance').exists()
    else:
        with pytest.raises(RuntimeError, match='fixture stops before execution'):
            d._test_environments(tmp_path, 'linux', log)
        assert guest == ['started'] and attempts == ['RuntimeEnv']
        assert not receipts['RuntimeEnv'].exists()
    assert receipts['CinterEnv'].read_bytes() == cinter_before
    assert 'SKIP linux/x64 CinterEnv' in log.getvalue()


def test_endstone_development_artifact_pin(tmp_path, monkeypatch):
    """Publish and pull the pinned raw wheels without GitHub or interactive auth."""
    import io, types
    provider = d._endstone_provider()
    settings = provider['endstone_inputs'].__globals__
    monkeypatch.setattr(d, '_endstone_provider', lambda: provider)
    prefix = provider['ENDSTONE_OBJECT_PREFIX']
    builds = tmp_path / 'producer' / 'Builds'
    local = provider['ENDSTONE_LOCAL_DIRECTORY']
    assert local == 'Applications/CinterForgeCraftMaster/Endstone'
    assert prefix == 'CinterForgeCraftMaster/Endstone'
    root = builds / local
    root.mkdir(parents=True)
    for target, pin in list(settings['PINS'].items()):
        platform = pin[0]
        filename = f"endstone-{settings['ENDSTONE']}-cp311-cp311-{platform}.whl"
        fixture = ('wheel fixture only ' + target).encode()
        (root / filename).write_bytes(fixture)
        monkeypatch.setitem(settings['PINS'], target, (platform, hashlib.sha256(fixture).hexdigest(), *pin[2:]))
    remote, requests, uploads = {}, [], []
    def put(cfg, key, path):
        uploads.append(key)
        remote[key] = path.read_bytes()
    def get(cfg, key, path, expected_size):
        assert len(remote[key]) == expected_size
        path.write_bytes(remote[key])
    def public(request, timeout):
        url = request.full_url
        requests.append(url)
        assert url.startswith(provider['ENDSTONE_BASE']) and url.endswith('.whl')
        return io.BytesIO(remote[url.removeprefix('https://cinterforge.ucreg.io/')])
    r2 = types.SimpleNamespace(_list_remote=lambda cfg, prefix: {key[len(prefix)+1:]: {'size': len(value)} for key,value in remote.items() if key.startswith(prefix+'/')}, _put_file=put, _get_file=get, purge_bucket_cache=lambda cfg: None)
    monkeypatch.setattr(d.urllib.request, 'urlopen', public)
    inputs = provider['endstone_inputs'](builds, pull=True)
    assert len(inputs) == 2 and not requests
    d._publish_endstone_wheels(r2, {}, inputs, lambda msg: None, public=True)
    assert len(uploads) == 2 and len(requests) == 2
    consumer = tmp_path / 'consumer' / 'Builds'
    pulled = provider['endstone_inputs'](consumer, pull=True)
    assert [(p.name, sha) for p, sha in pulled] == [(p.name, sha) for p, sha in inputs]
    assert len(requests) == 4
    for (source, sha), (copy, copy_sha) in zip(inputs, pulled):
        assert source.read_bytes() == copy.read_bytes() and sha == copy_sha
    assert provider['endstone_inputs'](consumer, pull=True) == pulled
    assert len(requests) == 4
    for target, pin in settings['PINS'].items():
        output = tmp_path / target
        output.mkdir()
        assert provider['acquire_endstone'](consumer / local, target, output) == pin[1]
        name = f"endstone-{settings['ENDSTONE']}-cp311-cp311-{pin[0]}.whl"
        assert (output / name).read_bytes() == (consumer / local / name).read_bytes()
    d._publish_endstone_wheels(r2, {}, inputs, lambda msg: None, public=True)
    assert len(uploads) == 2
    pulled[0][0].write_bytes(b'corrupt wheel')
    with pytest.raises(RuntimeError, match='Pinned Endstone wheel SHA-256 mismatch'):
        provider['endstone_inputs'](consumer, pull=True)
    pulled[0][0].unlink()
    remote[prefix + '/' + pulled[0][0].name] = b'corrupt remote wheel'
    with pytest.raises(RuntimeError, match='SHA-256 mismatch'):
        provider['endstone_inputs'](consumer, pull=True)
    assert not pulled[0][0].exists()


@pytest.mark.parametrize('compile_fails', [False, True])
def test_linuxkit_guest_probe_uses_disposable_builds_intermediates(tmp_path, monkeypatch, compile_fails):
    import struct
    import subprocess
    from ServerSDK.Bedrock.Hosting.LinuxKit import guest_inputs

    builds = tmp_path / 'Builds'
    destination = builds / 'Applications/CinterForgeServer/Dependencies/LinuxKit/mac/arm64/GuestRuntime'
    loader = destination / 'glibc-x86_64/ld-linux-x86-64.so.2'
    loader.parent.mkdir(parents=True)

    def write_elf(path, machine):
        header = bytearray(20)
        header[:6] = b'\x7fELF\x02\x01'
        struct.pack_into('<H', header, 18, machine)
        path.write_bytes(header)

    write_elf(loader, 62)
    staged = []

    def fake_run(command, **kwargs):
        assert command[:3] == ['docker', 'run', '--rm']
        mount = next(arg for arg in command if arg.endswith(',dst=/source,readonly'))
        scratch = Path(mount.removeprefix('type=bind,src=').removesuffix(',dst=/source,readonly'))
        assert scratch.parent == builds / 'Applications/CinterForgeServer/Intermediates'
        assert not scratch.name.startswith('.')
        assert (scratch / guest_inputs.PROBE_SOURCE.name).read_bytes() == guest_inputs.PROBE_SOURCE.read_bytes()
        assert not (builds / 'CinterForgeServer').exists()
        staged.append(scratch)
        if compile_fails:
            raise subprocess.CalledProcessError(1, command)
        write_elf(destination / 'cinter-nethernet-probe', 183)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(guest_inputs, '_run', fake_run)
    if compile_fails:
        with pytest.raises(subprocess.CalledProcessError):
            guest_inputs.provision_guest_runtime(destination, 'docker', {})
    else:
        guest_inputs.provision_guest_runtime(destination, 'docker', {})
        # A verified probe is reused without staging or running a compiler.
        guest_inputs.provision_guest_runtime(destination, 'docker', {})
    assert len(staged) == 1
    assert not staged[0].exists()
    assert not (builds / 'CinterForgeServer').exists()
    assert not list((builds / 'Applications/CinterForgeServer/Intermediates').iterdir())


@pytest.mark.parametrize('glib_notice', ['installed', 'source'])
def test_mac_graphviz_collector_relocates_plugins_and_probes(tmp_path, monkeypatch, glib_notice):
    import json
    import subprocess
    cellar = tmp_path / 'Cellar'
    keg = cellar / 'graphviz/15.1.1'
    dot = keg / 'bin/dot'
    neato = keg / 'bin/neato'
    lib = keg / 'lib/libgvc.6.dylib'
    plugin = keg / 'lib/graphviz/libgvplugin_core.6.dylib'
    for path in (dot, neato, lib, plugin):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.name)
    (keg / 'LICENSE').write_text('fixture notice')
    glib = cellar / 'glib/2.90.1/lib/libglib-2.0.0.dylib'
    glib.parent.mkdir(parents=True)
    glib.write_text('fixture glib')
    glib_keg = glib.parent.parent
    notice = 'LICENSES/LGPL-2.1-or-later.txt'
    content = b'fixture LGPL text'
    downloads = []
    if glib_notice == 'installed':
        (glib_keg / 'LICENSES').mkdir()
        (glib_keg / notice).write_bytes(content)
        (glib_keg / 'COPYING').symlink_to(notice)
        monkeypatch.setattr(d.urllib.request, 'urlretrieve', lambda *a: pytest.fail('No download for installed notices'))
    else:
        archive, url = _glib_notice_fixture(tmp_path, glib_keg, {notice: content, 'LICENSES/MIT.txt': b'fixture MIT text'})
        (glib_keg / 'COPYING').symlink_to(notice)
        def retrieve(actual_url, destination):
            assert actual_url == url
            downloads.append(actual_url)
            d.shutil.copy2(archive, destination)
        monkeypatch.setattr(d.urllib.request, 'urlretrieve', retrieve)
    brew = tmp_path / 'brew'; brew.touch()
    monkeypatch.setattr(d.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(d.platform, 'machine', lambda: 'arm64')
    monkeypatch.setattr(d.shutil, 'which', lambda name: str(brew))
    def output(args, **kwargs):
        if args[0] == str(brew):
            return str(cellar if args[1] == '--cellar' else keg)
        assert args[:2] == ('/usr/bin/lipo', '-archs')
        return 'arm64'
    monkeypatch.setattr(d.subprocess, 'check_output', output)
    monkeypatch.setattr(d, '_mac_cairo_runpaths', lambda *a: ())
    monkeypatch.setattr(d, '_mac_macho_load_commands', lambda *a, **kw: {'rpaths': []})
    original = {dot: [str(lib)], neato: [str(lib)], plugin: [str(lib)],
                lib: [str(glib)], glib: ['/usr/lib/libSystem.B.dylib']}
    relocated = {}; probes = []
    def run(args, **kwargs):
        if args[0] == '/usr/bin/install_name_tool':
            relocated[Path(args[-1])] = [args[i+2] for i, value in enumerate(args) if value == '-change']
        elif Path(args[0]).name in ('dot', 'neato'):
            probes.append((Path(args[0]).name, args[1]))
            assert kwargs['env']['GVBINDIR'] == str(destination / 'lib/graphviz')
            if args[1] == '-c':
                (destination / 'lib/graphviz/config6').write_text('fixture plugin config')
            else:
                data = {'-Tsvg': b'<svg/>', '-Tplain': b'graph 1 1 1', '-Tpng': b'\x89PNG\r\n\x1a\n'}[args[1]]
                return subprocess.CompletedProcess(args, 0, data, b'')
    monkeypatch.setattr(d.subprocess, 'run', run)
    monkeypatch.setattr(d, '_mac_cairo_dependencies', lambda path, **kw: original[path] if path in original else relocated[path])
    destination = tmp_path / 'Tools'
    d._collect_mac_cairo(destination, graphviz=True)
    assert relocated[destination / 'bin/dot'] == ['@loader_path/../lib/' + lib.name]
    assert relocated[destination / 'lib/graphviz' / plugin.name] == ['@loader_path/../' + lib.name]
    assert probes == [('dot', '-c'), ('dot', '-Tsvg'), ('dot', '-Tplain'), ('dot', '-Tpng'), ('neato', '-Tsvg')]
    receipt = json.loads((destination / 'receipt.json').read_text())
    assert receipt['schema'] == 'cinterforge.mac-graphviz.v1'
    assert receipt['files']['lib/graphviz/config6'] == d._runtime_digest(destination / 'lib/graphviz/config6')
    assert 'licenses/graphviz/15.1.1/LICENSE' in receipt['files']
    license_path = 'licenses/glib/2.90.1/' + notice
    assert (destination / license_path).read_bytes() == content
    assert receipt['files'][license_path] == hashlib.sha256(content).hexdigest()
    assert len(downloads) == (1 if glib_notice == 'source' else 0)
    if glib_notice == 'source':
        provenance = 'licenses/glib/2.90.1/source.json'
        assert provenance in receipt['files']
        assert 'licenses/glib/2.90.1/LICENSES/MIT.txt' in receipt['files']
        assert json.loads((destination / provenance).read_text())['url'] == url


def _glib_notice_fixture(tmp_path, keg, notices):
    import io
    source = tmp_path / 'glib-2.90.1.tar.xz'
    with tarfile.open(source, 'w:xz') as archive:
        for name, content in notices.items():
            member = tarfile.TarInfo('glib-2.90.1/' + name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
        copying = tarfile.TarInfo('glib-2.90.1/COPYING')
        copying.type = tarfile.SYMTYPE
        copying.linkname = 'LICENSES/LGPL-2.1-or-later.txt'
        archive.addfile(copying)
    recipe = keg / '.brew/glib.rb'
    recipe.parent.mkdir(parents=True, exist_ok=True)
    url = 'https://download.gnome.org/sources/glib/2.90/glib-2.90.1.tar.xz'
    recipe.write_text(f'class Glib < Formula\n  url "{url}"\n  sha256 "{d._runtime_digest(source)}"\nend\n')
    return source, url


@pytest.mark.parametrize('failure', ['hash', 'wrong-version', 'missing-primary', 'empty-primary', 'missing-recipe'])
def test_mac_graphviz_glib_notice_acquisition_fails_closed(tmp_path, monkeypatch, failure):
    keg = tmp_path / 'Cellar/glib/2.90.1'
    primary = 'LICENSES/LGPL-2.1-or-later.txt'
    notices = {'LICENSES/MIT.txt': b'fixture MIT'}
    if failure != 'missing-primary':
        notices[primary] = b'' if failure == 'empty-primary' else b'fixture LGPL'
    source, url = _glib_notice_fixture(tmp_path, keg, notices)
    recipe = keg / '.brew/glib.rb'
    if failure == 'hash':
        source.write_bytes(b'corrupted archive')
    elif failure == 'wrong-version':
        recipe.write_text(recipe.read_text().replace('2.90.1', '2.90.2'))
    elif failure == 'missing-recipe':
        recipe.unlink()
    calls = []
    def retrieve(actual_url, destination):
        assert actual_url == url
        calls.append(actual_url)
        d.shutil.copy2(source, destination)
    monkeypatch.setattr(d.urllib.request, 'urlretrieve', retrieve)
    target = tmp_path / 'licenses/glib/2.90.1'
    with pytest.raises(RuntimeError, match={
        'hash': 'SHA-256 mismatch', 'wrong-version': 'URL/SHA-256 mismatch',
        'missing-primary': 'Missing GLib release license', 'empty-primary': 'unsafe GLib notice',
        'missing-recipe': 'formula provenance',
    }[failure]):
        d._acquire_mac_glib_source_notices(keg, target)
    assert not target.exists()
    assert not list(target.parent.glob('glib-notices-*'))
    assert len(calls) == (0 if failure in ('wrong-version', 'missing-recipe') else 1)

