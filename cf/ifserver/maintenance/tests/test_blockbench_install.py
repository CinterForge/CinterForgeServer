from __future__ import annotations

import json
from pathlib import Path

from cinter.ifserver.maintenance.install import blockbench_install as bi


def _fake_built_source(root: Path) -> Path:
    source = root / "Source"
    (source / "dist").mkdir(parents=True, exist_ok=True)
    (source / "css").mkdir(exist_ok=True)
    (source / "assets").mkdir(exist_ok=True)
    (source / "dist" / "bundle.js").write_text("window.Blockbench={};\n", encoding="utf-8")
    (source / "css" / "general.css").write_text("body{}\n", encoding="utf-8")
    (source / "assets" / "logo_text_white.svg").write_text("<svg/>\n", encoding="utf-8")
    (source / "index.html").write_text(
        '<!doctype html><html><body><script type="module" src="dist/bundle.js"></script></body></html>\n',
        encoding="utf-8",
    )
    (source / "LICENSE.MD").write_text("GPL\n", encoding="utf-8")
    (source / "package.json").write_text(json.dumps({"version": "5.test"}), encoding="utf-8")
    return source


def test_stage_web_installs_bridge_into_local_blockbench(tmp_path):
    source = _fake_built_source(tmp_path)
    bridge = tmp_path / "bridge.js"
    bridge.write_text("window.CinterForgeBlockbenchBridge={};\n", encoding="utf-8")
    web = tmp_path / "Web"

    bi._stage_web(source, web, bridge)

    assert (web / "index.html").is_file()
    assert (web / "dist" / "bundle.js").is_file()
    assert (web / "assets" / "logo_text_white.svg").is_file()
    assert (web / "LICENSE.MD").is_file()
    assert (web / "cinterforge" / "cinterforge_bridge.js").read_text(encoding="utf-8") == bridge.read_text(encoding="utf-8")
    text = (web / "index.html").read_text(encoding="utf-8")
    assert '<script src="cinterforge/cinterforge_bridge.js"></script>' in text
    assert bi.blockbench_is_installed(tmp_path) is False  # path contract is repo/Builds/InteractiveFiction/Blockbench/Web


def test_missing_blockbench_runtime_never_builds_on_consumer(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    monkeypatch.setattr(bi, "_sync_checkout", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("consumer invoked git")))
    monkeypatch.setattr(bi, "_build_web", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("consumer invoked npm")))

    try:
        bi.ensure_blockbench(repo, refresh=False)
    except RuntimeError as exc:
        assert "Packaged Blockbench web runtime is missing" in str(exc)
    else:
        raise AssertionError("missing consumer runtime should fail instead of building")


def test_update_data_blockbench_path_still_builds_and_reuses_commit(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    calls = []
    def fake_sync(source, *, refresh, ref):
        calls.append(("sync", refresh, ref))
        _fake_built_source(source.parent)
        return "abc123"
    def fake_build(source, *, npm_cache=None):
        calls.append(("build", source))
        assert npm_cache is None
        return "5.test"
    monkeypatch.setattr(bi, "_sync_checkout", fake_sync)
    monkeypatch.setattr(bi, "_build_web", fake_build)

    result = bi.ensure_blockbench(repo, refresh=True)
    assert result["commit"] == "abc123"
    assert calls[0] == ("sync", True, "master")
    calls.clear()
    bi.ensure_blockbench(repo, refresh=True)
    assert calls == [("sync", True, "master")]

def test_runtime_blockbench_failure_does_not_abort_ifplayer_startup(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "CinterForge"
    repo.mkdir()

    def fail_setup(*args, **kwargs):
        raise RuntimeError("Blockbench setup requires node; executable not found")

    monkeypatch.setattr(bi, "ensure_blockbench", fail_setup)
    result = bi.ensure_blockbench_for_runtime(repo)

    assert result == {}
    output = capsys.readouterr().out
    assert "unavailable during runtime startup" in output
    assert "requires node" in output
    assert "continuing without Blockbench" in output

def test_local_runtime_rewrites_upstream_telemetry_and_supplies_service_worker(tmp_path):
    from cinter.ifserver.maintenance.install.blockbench_install import _make_cinterforge_local_runtime
    web = tmp_path / "Web"
    (web / "dist").mkdir(parents=True)
    bundle = web / "dist" / "bundle.js"
    bundle.write_text("fetch('https://blckbn.ch/api/stats/plugins?weeks=2'); fetch('https://blckbn.ch/api/event/new_installation')", encoding="utf-8")
    _make_cinterforge_local_runtime(web)
    text = bundle.read_text(encoding="utf-8")
    assert "https://blckbn.ch/api/" not in text
    assert "/blockbench/cinterforge/api/stats/plugins" in text
    assert "/blockbench/cinterforge/api/event/new_installation" in text
    assert (web / "service_worker.js").is_file()

def test_ifplayer_hosts_local_blockbench_telemetry_compatibility_endpoints():
    source = (Path(__file__).resolve().parents[3] / "Server" / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    assert 'request_path == "/blockbench/cinterforge/api/stats/plugins"' in source
    assert 'path.startswith("/blockbench/cinterforge/api/event/")' in source

def test_update_data_uses_offline_blockbench_npm_cache_without_git(tmp_path, monkeypatch):
    repo = tmp_path / "CinterForge"
    repo.mkdir()
    cache = repo / bi.BLOCKBENCH_OFFLINE_CACHE_REL
    cached_source = cache / "Source"
    _fake_built_source(cache)
    (cached_source / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (cache / "npm-cache" / "_cacache").mkdir(parents=True)
    (cache / "web-build-profile").mkdir(parents=True)
    (cache / "web-build-profile/package.json").write_text(json.dumps({"name":"web-profile","version":"5.test"}), encoding="utf-8")
    (cache / "web-build-profile/package-lock.json").write_text(json.dumps({"lockfileVersion":3,"packages":{}}), encoding="utf-8")
    (cache / "manifest.json").write_text(json.dumps({
        "schema": "cinterforge.blockbench-offline-build-input.v4",
        "repository": bi.BLOCKBENCH_REPOSITORY,
        "ref": "master",
        "commit": "offline123",
        "version": "5.test",
        "dependency_transport": "npm-linux-x64-web-content-cache",
        "target_os": "linux",
        "target_cpu": "x64",
    }), encoding="utf-8")
    calls = []
    monkeypatch.setattr(bi, "_sync_checkout", lambda *a, **k: (_ for _ in ()).throw(AssertionError("offline path invoked git")))
    def fake_build(source, *, npm_cache=None):
        calls.append(npm_cache)
        assert not (source / "node_modules").exists()
        assert npm_cache == cache / "npm-cache"
        _fake_built_source(source.parent)
        return "5.test"
    monkeypatch.setattr(bi, "_build_web", fake_build)

    result = bi.ensure_blockbench(repo, refresh=True)
    assert result["commit"] == "offline123"
    assert calls == [cache / "npm-cache"]
    assert bi.blockbench_is_installed(repo)


def test_build_web_offline_runs_real_npm_ci_with_cache_and_scripts_enabled(tmp_path, monkeypatch):
    source = tmp_path / "Source"
    source.mkdir()
    (source / "package.json").write_text(json.dumps({"version": "5.test"}), encoding="utf-8")
    (source / "package-lock.json").write_text("{}\n", encoding="utf-8")
    npm_cache = tmp_path / "npm-cache"
    npm_cache.mkdir()
    profile = tmp_path / "web-build-profile"
    profile.mkdir()
    (profile / "package.json").write_text(json.dumps({"name":"web-profile","version":"5.test"}), encoding="utf-8")
    (profile / "package-lock.json").write_text(json.dumps({"lockfileVersion":3,"packages":{}}), encoding="utf-8")
    calls = []
    monkeypatch.setattr(bi, "_command_version", lambda name: (20, 0, 0) if name == "node" else None)
    monkeypatch.setattr(bi.shutil, "which", lambda name: "/usr/bin/npm" if name == "npm" else None)
    def fake_run(command, *, cwd):
        calls.append(command)
        if command[1:3] == ["run", "build-web"]:
            (source / "dist").mkdir()
            (source / "dist" / "bundle.js").write_text("built\n", encoding="utf-8")
    monkeypatch.setattr(bi, "_run_checked", fake_run)

    assert bi._build_web(source, npm_cache=npm_cache) == "5.test"
    assert calls[0] == [
        "/usr/bin/npm", "ci", "--offline", "--os=linux", "--cpu=x64", "--cache", str(npm_cache), "--no-audit", "--no-fund"
    ]
    assert "--ignore-scripts" not in calls[0]
    assert calls[1] == ["/usr/bin/npm", "run", "build-web"]
