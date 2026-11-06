import json, tarfile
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
