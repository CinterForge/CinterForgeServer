from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _mini_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    scripts = root / "CinterForgeServer" / "cinter" / "build_cinterforge"
    scripts.mkdir(parents=True)
    shutil.copy2(HERE / "setup_cinterforge.sh", scripts / "setup_cinterforge.sh")
    shutil.copy2(HERE / "orchestration/preflight_handoff.py", scripts / "orchestration/preflight_handoff.py")
    shutil.copy2(HERE / "common/legal_bundle.py", scripts / "common/legal_bundle.py")
    (scripts / "interactiveFiction/build_if_collaboration.py").write_text(
        """#!/usr/bin/env python3
import argparse, json, platform
from pathlib import Path
ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--target',required=True); a=ap.parse_args()
r=a.repo_root/'Builds/InteractiveFiction/Collaboration'; (r/'browser').mkdir(parents=True,exist_ok=True); (r/'licenses').mkdir(parents=True,exist_ok=True)
(r/'browser/colyseus.js').write_text('browser'); (r/'licenses/fixture.LICENSE').write_text('license')
d='linux-x64' if a.target=='linux-x64' else ('macos-arm64' if platform.system()=='Darwin' and platform.machine()=='arm64' else ('linux-x64' if platform.system()=='Linux' else platform.system().lower()))
e=r/d/'CinterCollabServer'; e.parent.mkdir(parents=True,exist_ok=True); e.write_text('exe'); e.chmod(0o755)
(r/'collaboration.json').write_text(json.dumps({'targets':{d:str(e)},'smoke_tests':{d:{'status':'passed','health':{'ok':True,'service':'cinter-collab'},'graceful_shutdown':True}}}))
""", encoding="utf-8")
    cache = root / "Builds/InteractiveFiction/OfflineCache/Collaboration/linux-x64"
    (cache / "node_modules").mkdir(parents=True)
    (cache / "node_modules/.preflight-cache-fixture").write_text("fixture", encoding="utf-8")
    with zipfile.ZipFile(cache / "bun-linux-x64-v1.4.2.zip", "w") as archive:
        archive.writestr("bun-linux-x64/bun", "fixture")
    from openpyxl import Workbook
    rag = scripts / "rag"
    rag.mkdir(parents=True)
    wb = Workbook(); ws = wb.active; ws.title = "Acquisition Sources"
    ws.append(["Source ID", "Enabled", "Output Corpus", "Downloader", "Source URL", "Parser", "Extension"])
    ws.append(["fixture-source", True, "minecraft", "http", "https://example.invalid/source.json", "json", "json"])
    wb.save(rag / "CinterForge RAGs.xlsx")
    raw = root / "Builds/Intermediates/Downloads/minecraft/fixture-source/source.json"
    raw.parent.mkdir(parents=True); raw.write_text('{"fixture":true}', encoding="utf-8")
    return root


def test_shell_repair_preserves_independent_build_trees_in_place(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    pairs = [
        ("MaintainerTools", "InteractiveFiction/MaintainerTools"),
        ("ToolBundles", "InteractiveFiction/ToolBundles"),
        ("Assets", "InteractiveFiction/Assets"),
        ("Tools", "InteractiveFiction/Tools"),
    ]
    for left, right in pairs:
        lp = repo / "Builds" / left / "left.txt"
        rp = repo / "Builds" / right / "right.txt"
        lp.parent.mkdir(parents=True, exist_ok=True); lp.write_text("left", encoding="utf-8")
        rp.parent.mkdir(parents=True, exist_ok=True); rp.write_text("right", encoding="utf-8")

    proc = subprocess.run(
        ["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--repair-only"],
        cwd=repo, text=True, capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "automatic relocation disabled" in proc.stdout
    for left, right in pairs:
        assert (repo / "Builds" / left / "left.txt").read_text(encoding="utf-8") == "left"
        assert (repo / "Builds" / right / "right.txt").read_text(encoding="utf-8") == "right"


def test_setup_scripts_have_no_automatic_build_tree_moves() -> None:
    sh = (HERE / "setup_cinterforge.sh").read_text(encoding="utf-8")
    ps = (HERE / "setup_cinterforge.ps1").read_text(encoding="utf-8")
    assert "repair_move_dir" not in sh
    assert "Move-LegacyBuildDirectory" not in ps
    for name in ("MaintainerTools", "ToolBundles", "Assets", "Blockbench", "CodeOSS", "GraphViz"):
        assert f'repair_move_dir "${{builds}}/{name}"' not in sh
        assert f'Move-LegacyBuildDirectory (Join-Path $Builds "{name}")' not in ps
    assert "Repair-BuildsPreflight" in ps
    assert "repair_builds_preflight" in sh

def test_preflight_never_copies_interactive_fiction_assets(tmp_path: Path) -> None:
    import json, zipfile
    repo = _mini_repo(tmp_path)
    asset = repo / "Builds/InteractiveFiction/Assets/local/model.glb"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"local-only")
    source = repo / "CinterForgeServer/cinter/ifplayer/data/reference.json"
    source.parent.mkdir(parents=True)
    source.write_text('{"asset":"Builds/InteractiveFiction/Assets/local/model.glb"}', encoding="utf-8")
    proc = subprocess.run(["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--preflight"], cwd=repo, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload_assets = repo / "Builds/CinterForgePreflight/Payload/Builds/InteractiveFiction/Assets"
    assert not payload_assets.exists()
    with zipfile.ZipFile(repo / "Builds/CinterForgePreflight.zip") as z:
        assert z.testzip() is None
        assert "CinterForgePreflight/BUILDS_REPORT.txt" not in z.namelist()
        assert not any(name.startswith("CinterForgePreflight/Payload/Builds/InteractiveFiction/Assets/") for name in z.namelist())
        manifest=json.loads(z.read("CinterForgePreflight/PREFLIGHT_MANIFEST.json"))
        assert not any(x["path"].startswith("InteractiveFiction/Assets/") for x in manifest["captured_files"])
        assert not any("node_modules" in x["path"] or "npm-cache" in x["path"] for x in manifest["captured_files"])


def test_preflight_budget_fails_before_payload_is_created(tmp_path: Path) -> None:
    import importlib.util
    repo = _mini_repo(tmp_path)
    module_path = repo / "CinterForgeServer/cinter/build_cinterforge/orchestration/preflight_handoff.py"
    spec = importlib.util.spec_from_file_location("preflight_budget_test", module_path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.MAX_PAYLOAD_BYTES = 1
    try:
        module.stage(repo)
    except RuntimeError as exc:
        assert "budget exceeded before staging" in str(exc)
    else:
        raise AssertionError("expected preflight budget failure")
    assert not (repo / "Builds/CinterForgePreflight/Payload").exists()


def test_preflight_never_stages_large_generated_decoy(tmp_path: Path) -> None:
    import zipfile
    repo = _mini_repo(tmp_path)
    decoy = repo / "Builds/InteractiveFiction/Intermediates/huge-generated.bin"
    decoy.parent.mkdir(parents=True)
    with decoy.open("wb") as handle:
        handle.truncate(1024 * 1024 * 1024)
    proc = subprocess.run(["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--preflight"], cwd=repo, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = repo / "Builds/CinterForgePreflight/Payload"
    assert not (payload / "Builds/InteractiveFiction/Intermediates").exists()
    assert sum(p.stat().st_size for p in payload.rglob("*") if p.is_file()) < 1024 * 1024
    with zipfile.ZipFile(repo / "Builds/CinterForgePreflight.zip") as z:
        assert not any("huge-generated.bin" in name for name in z.namelist())




def test_no_asset_reference_can_expand_preflight_payload(tmp_path: Path) -> None:
    """Neither maintained source nor generated output may cause Assets to enter preflight."""
    import json
    repo = _mini_repo(tmp_path)
    for name in ("source-ref.glb", "generated-ref.glb"):
        asset = repo / "Builds/InteractiveFiction/Assets/local" / name
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(name.encode("utf-8"))
    source = repo / "CinterForgeServer/cinter/ifplayer/data/reference.json"
    source.parent.mkdir(parents=True)
    source.write_text('{"asset":"Builds/InteractiveFiction/Assets/local/source-ref.glb"}', encoding="utf-8")
    staging = repo / "Builds/InteractiveFiction/Intermediates/ProductStaging/generated.json"
    staging.parent.mkdir(parents=True)
    staging.write_text('{"asset":"Builds/InteractiveFiction/Assets/local/generated-ref.glb"}', encoding="utf-8")
    proc = subprocess.run(
        ["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--preflight"],
        cwd=repo, text=True, capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    manifest = json.loads((repo / "Builds/CinterForgePreflight/PREFLIGHT_MANIFEST.json").read_text(encoding="utf-8"))
    assert not any(row["path"].startswith("InteractiveFiction/Assets/") for row in manifest["captured_files"])
    assert not (repo / "Builds/CinterForgePreflight/Payload/Builds/InteractiveFiction/Assets").exists()



def test_preflight_carries_only_raw_acquisition_cache_and_restore_accepts_repo_root_flag(tmp_path: Path) -> None:
    import json
    repo = _mini_repo(tmp_path)
    proc = subprocess.run(["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--preflight"], cwd=repo, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    manifest = json.loads((repo / "Builds/CinterForgePreflight/PREFLIGHT_MANIFEST.json").read_text(encoding="utf-8"))
    acq = [x for x in manifest["captured_files"] if x["path"].startswith("InteractiveFiction/OfflineCache/Acquisition/")]
    assert [x["path"] for x in acq] == ["InteractiveFiction/OfflineCache/Acquisition/Downloads/minecraft/fixture-source/source.json"]
    assert not any("Parsed/" in x["path"] or "Normalized/" in x["path"] for x in manifest["captured_files"])
    restored = tmp_path / "restored"; restored.mkdir()
    rp = repo / "Builds/CinterForgePreflight/restore_preflight.py"
    cp = subprocess.run(["python", str(rp), "--repo-root", str(restored)], text=True, capture_output=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr
    seeded = restored / "Builds/Intermediates/Downloads/minecraft/fixture-source/source.json"
    assert seeded.read_text(encoding="utf-8") == '{"fixture":true}'

def test_blockbench_preflight_carries_only_finished_web_runtime(tmp_path: Path) -> None:
    import importlib.util, json
    repo = tmp_path / "repo"; repo.mkdir()
    module_path = Path(__file__).with_name("orchestration/preflight_handoff.py")
    spec = importlib.util.spec_from_file_location("preflight_handoff_blockbench_final_test", module_path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    root = repo / "Builds/InteractiveFiction/Blockbench"
    (root / "Web/js").mkdir(parents=True)
    (root / "Web/index.html").write_text("web", encoding="utf-8")
    (root / "Web/js/bundle.js").write_text("js", encoding="utf-8")
    (root / "Source/node_modules/pkg").mkdir(parents=True)
    (root / "Source/node_modules/pkg/huge.bin").write_bytes(b"x" * 1024)
    (root / "OfflineCache/npm-cache").mkdir(parents=True)
    (root / "OfflineCache/npm-cache/blob").write_bytes(b"cache")
    (root / "blockbench.json").write_text(json.dumps({"commit":"abc123"}), encoding="utf-8")
    final, error = mod._prepare_blockbench_final_artifact(repo)
    assert error is None and final == root
    plan=[]; mod._add_tree_to_plan(root / "Web", Path("InteractiveFiction/Blockbench/Web"), plan, "runtime")
    paths={x["payload_rel"].as_posix() for x in plan}
    assert "InteractiveFiction/Blockbench/Web/index.html" in paths
    assert "InteractiveFiction/Blockbench/Web/js/bundle.js" in paths
    assert all("Source" not in x and "node_modules" not in x and "OfflineCache" not in x for x in paths)


def test_blockbench_final_artifact_requires_web_index_and_manifest(tmp_path: Path) -> None:
    import importlib.util
    repo=tmp_path/"repo"; repo.mkdir(); root=repo/"Builds/InteractiveFiction/Blockbench"; root.mkdir(parents=True)
    module_path=Path(__file__).with_name("orchestration/preflight_handoff.py")
    spec=importlib.util.spec_from_file_location("preflight_handoff_blockbench_missing_test",module_path); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    final,error=mod._prepare_blockbench_final_artifact(repo)
    assert final is None and "finished Web runtime is missing" in error



def test_collaboration_preflight_builds_even_when_output_tree_does_not_exist(tmp_path: Path) -> None:
    import importlib.util
    repo = _mini_repo(tmp_path)
    root = repo / "Builds/InteractiveFiction/Collaboration"
    shutil.rmtree(root, ignore_errors=True)
    module_path = Path(__file__).with_name("orchestration/preflight_handoff.py")
    spec = importlib.util.spec_from_file_location("preflight_collab_required_test", module_path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    final, error = mod._prepare_collaboration_final_artifact(repo)
    assert error is None, error
    assert final == root
    assert (root / "linux-x64/CinterCollabServer").is_file()
    host_dir = "macos-arm64" if mod.platform.system() == "Darwin" and mod.platform.machine() == "arm64" else ("linux-x64" if mod.platform.system() == "Linux" else mod.platform.system().lower())
    assert (root / host_dir / "CinterCollabServer").is_file()

def test_preflight_legal_bundle_is_payload_root_and_libs_copy(tmp_path: Path) -> None:
    repo = _mini_repo(tmp_path)
    lic = repo / 'Builds/InteractiveFiction/TestDependency/LICENSE'
    lic.parent.mkdir(parents=True, exist_ok=True)
    lic.write_text('Permission is hereby granted, free of charge, to any person obtaining a copy', encoding='utf-8')
    proc = subprocess.run(["bash", str(repo / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"), "--preflight"], cwd=repo, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (repo/'CinterForgeWebApp/static/Code/Libs/Legal/SUMMARY.md').is_file()
    assert (repo/'Builds/CinterForgePreflight/Payload/Legal/SUMMARY.md').is_file()
    with zipfile.ZipFile(repo/'Builds/CinterForgePreflight.zip') as z:
        assert 'CinterForgePreflight/Payload/Legal/SUMMARY.md' in z.namelist()

def test_preflight_stage_direct_script_bootstraps_cinter_package_path(tmp_path, monkeypatch):
    import importlib.util, sys
    repo=tmp_path
    server=repo/'CinterForgeServer'; pkg=server/'cinter/build_cinterforge'; pkg.mkdir(parents=True)
    (server/'cinter/__init__.py').write_text('')
    (pkg/'common/__init__.py').write_text('')
    # The regression is the package-root bootstrap itself: stage must insert the
    # repo's CinterForgeServer before its first cinter.* helper import.
    module_path=Path(__file__).with_name('orchestration/preflight_handoff.py')
    spec=importlib.util.spec_from_file_location('preflight_direct_import_regression',module_path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    monkeypatch.setattr(mod,'generate_builds_report',lambda r: None)
    # Stop immediately after the import/bootstrap boundary rather than constructing
    # a complete preflight fixture.
    monkeypatch.setattr(mod,'_plan_payload',lambda r: (_ for _ in ()).throw(RuntimeError('after-bootstrap')))
    try:
        mod.stage(repo)
    except ModuleNotFoundError as exc:
        assert not str(exc).startswith("No module named 'cinter'")
    except Exception:
        pass
    assert str(server) in sys.path
