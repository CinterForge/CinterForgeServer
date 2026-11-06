from pathlib import Path
import inspect

import pytest

from cinter.ifserver.maintenance.update_data import merge_registered_local_stories, _source_asset


def _dracula_source(tmp_path: Path) -> Path:
    project = (
        tmp_path / "CinterForgeServer" / "cinter" / "ifplayer" / "Story"
        / "STORY-Dracula" / "Source" / "dracula.inform"
    )
    source = project / "Source" / "story.ni"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('Test escape with "look / north".\n', encoding="utf-8")
    return project


def test_unstaged_registered_maintainer_story_is_skipped_without_product_runtime(tmp_path: Path) -> None:
    rows = merge_registered_local_stories(tmp_path, [])
    assert rows == []


def test_unstaged_maintainer_story_reuses_installed_product_runtime(tmp_path: Path) -> None:
    runtime = (
        tmp_path / "Builds" / "InteractiveFiction" / "Intermediates" / "ProductStaging"
        / "Interactive Fiction Starter Pack" / "Products" / "STORY-Dracula" / "Story" / "output.z8"
    )
    runtime.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_bytes(b"runtime")

    rows = merge_registered_local_stories(tmp_path, [])
    assert len(rows) == 1
    assert rows[0]["ifdb_title"] == "Dracula"
    assert rows[0]["playback_or_download_url"] == runtime.as_uri()
    assert rows[0]["inform_source_found"] == "no"
    assert rows[0]["inform_source_url"] == ""


def test_real_dracula_project_and_zblorb_are_registered(tmp_path: Path) -> None:
    project = _dracula_source(tmp_path)
    runtime = project.parent / "Release" / "Castle Dracula.zblorb"
    runtime.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_bytes(b"FORM\x00\x00\x00\x04IFRS")

    rows = merge_registered_local_stories(tmp_path, [])
    assert len(rows) == 1
    assert rows[0]["playback_or_download_url"] == runtime.as_uri()
    assert rows[0]["inform_source_url"] == project.as_uri()
    assert rows[0]["inform_source_file"] == "Source/story.ni"


def test_real_dracula_project_can_reuse_staged_product_runtime(tmp_path: Path) -> None:
    project = _dracula_source(tmp_path)
    runtime = (
        tmp_path / "Builds" / "InteractiveFiction" / "Intermediates" / "ProductStaging"
        / "Interactive Fiction Starter Pack" / "Products" / "STORY-Dracula" / "Story"
        / "Castle Dracula.zblorb"
    )
    runtime.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_bytes(b"runtime")

    rows = merge_registered_local_stories(tmp_path, [])
    assert len(rows) == 1
    assert rows[0]["playback_or_download_url"] == runtime.as_uri()
    assert rows[0]["inform_source_url"] == project.as_uri()


def test_real_dracula_project_directory_is_preserved_as_source_tree(tmp_path: Path) -> None:
    project = _dracula_source(tmp_path)
    row = {
        "inform_source_url": project.as_uri(),
        "inform_source_file": "Source/story.ni",
        "inform_source_found": "yes",
    }
    source_file, extracted = _source_asset(row, tmp_path / "stage", False)
    assert source_file is not None
    assert source_file.read_text(encoding="utf-8").startswith("Test escape")
    assert any(path.name == "story.ni" for path in extracted)
    assert source_file.is_relative_to(tmp_path / "stage")


def test_source_project_without_any_prebuilt_runtime_still_fails_loudly(tmp_path: Path) -> None:
    _dracula_source(tmp_path)
    with pytest.raises(RuntimeError, match="only partially staged"):
        merge_registered_local_stories(tmp_path, [])


def test_dracula_maintainer_paths_use_canonical_story_id_directory_name(tmp_path: Path) -> None:
    project = (
        tmp_path / "CinterForgeServer" / "cinter" / "ifplayer" / "Story"
        / "STORY-Dracula" / "Source" / "dracula.inform"
    )
    source = project / "Source" / "story.ni"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('Test escape with "look / west".\n', encoding="utf-8")
    runtime = project.parent / "Release" / "Castle Dracula.zblorb"
    runtime.parent.mkdir(parents=True, exist_ok=True)
    runtime.write_bytes(b"FORM\x00\x00\x00\x04IFRS")

    rows = merge_registered_local_stories(tmp_path, [])
    assert len(rows) == 1
    assert rows[0]["playback_or_download_url"] == runtime.as_uri()
    assert rows[0]["inform_source_url"] == project.as_uri()
    assert rows[0]["inform_source_file"] == "Source/story.ni"


def test_preflight_acquires_missing_bocfel_maintenance_host(monkeypatch, tmp_path: Path) -> None:
    import builtins
    import cinter.ifserver.maintenance.update_data as update_data

    real_import = builtins.__import__
    attempts = {"py_mini_racer": 0}

    def fake_import(name, *args, **kwargs):
        if name == "py_mini_racer":
            attempts["py_mini_racer"] += 1
            if attempts["py_mini_racer"] == 1:
                raise ImportError("not installed yet")
            return object()
        return real_import(name, *args, **kwargs)

    class Result:
        returncode = 0

    calls = []
    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(update_data.subprocess, "run", lambda argv, **kwargs: calls.append(argv) or Result())
    monkeypatch.setattr(update_data, "_find_executable", lambda env, names: "/usr/bin/dot" if env == "CINTERFORGE_GRAPHVIZ_DOT" else None)

    resolved = update_data.preflight_toolchain([])
    assert resolved["runtime_tester"] == "bocfel-wasm/mini-racer"
    assert calls == [[
        update_data.sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
        "--prefer-binary", "mini-racer==0.14.1",
    ]]


def test_targeted_build_preflights_only_selected_story(monkeypatch, tmp_path: Path) -> None:
    """Editor Build must not require compiler families used only by other stories."""
    import cinter.ifserver.maintenance.update_data as update_data

    rows = [
        {
            "ifdb_title": "Dracula",
            "query_title": "Dracula",
            "inform_source_found": "yes",
            "inform_system": "Inform 7",
            "playback_or_download_url": "file:///dracula.z8",
            "file_name": "dracula.z8",
        },
        {
            "ifdb_title": "Zork I",
            "query_title": "Zork I",
            "inform_source_found": "yes",
            "inform_system": "ZIL source",
            "playback_or_download_url": "file:///zork1.z3",
            "file_name": "zork1.z3",
        },
    ]
    seen = []
    monkeypatch.setattr(update_data, "load_rows", lambda workbook: (rows, {}, []))
    monkeypatch.setattr(update_data, "merge_registered_local_stories", lambda repo, incoming: incoming)
    monkeypatch.setattr(update_data, "preflight_toolchain", lambda incoming: seen.extend(incoming) or {})

    # Stop immediately after preflight: this test is specifically the toolchain scope contract.
    import sys
    import types
    fake_hopeuci = types.ModuleType("cinter.io.HopeUCI")
    fake_hopeuci.UCI = object
    fake_hopeuci.writeEXIF = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, "cinter.io.HopeUCI", fake_hopeuci)
    monkeypatch.setattr(update_data, "graphviz_root", lambda repo: tmp_path / "missing-graphviz")
    with pytest.raises(RuntimeError, match="Graphviz WASM"):
        update_data.build(tmp_path, tmp_path / "catalog.xlsx", target_alias="dracula", explicit_rebuild=True)

    assert [row["ifdb_title"] for row in seen] == ["Dracula"]


def test_existing_graph_reuse_requires_selected_runtime_hash(tmp_path: Path) -> None:
    """A graph produced from different VM bytes must never be reused for a fresh Build runtime."""
    import json
    import cinter.ifserver.maintenance.update_data as update_data

    graph_dir = tmp_path / "Graphs" / "STORY-Dracula"
    (graph_dir / "SVG").mkdir(parents=True)
    (graph_dir / "z_structure.json").write_text("{}", encoding="utf-8")
    (graph_dir / "ifplayer.html").write_text("ok", encoding="utf-8")
    (graph_dir / "SVG" / "ifplayer.svg").write_text("<svg/>", encoding="utf-8")
    (graph_dir / "canonical_graph.json").write_text(
        json.dumps({"runtime_sha256": "old-runtime", "analysis": {"traversal_state_count": 1}}),
        encoding="utf-8",
    )

    assert update_data._reuse_existing_graph_report(
        graph_dir, expected_runtime_sha256="new-runtime"
    ) is None
    report = update_data._reuse_existing_graph_report(
        graph_dir, expected_runtime_sha256="old-runtime"
    )
    assert report is not None
    assert report["state_count"] == 1


def test_explicit_story_build_requests_graph_rebuild_for_fresh_runtime() -> None:
    """Fresh authoritative VM bytes must explicitly authorize replacing the stale canonical graph."""
    import inspect
    import cinter.ifserver.maintenance.update_data as update_data
    import cinter.ifserver.engine.map_output as map_output

    build_source = inspect.getsource(update_data.build)
    prepare_source = inspect.getsource(map_output.prepare_canonical_if_graph)
    assert "rebuild_for_runtime=explicit_rebuild" in build_source
    assert "canonical_path.exists() and not rebuild_for_runtime" in prepare_source
    assert "_reuse_existing_graph_report(" not in build_source
    assert "reconciling graph/presentation" in build_source


def test_declared_archive_source_reacquires_stale_cache_and_selects_exact_file(tmp_path: Path, monkeypatch) -> None:
    import zipfile
    import cinter.ifserver.maintenance.update_data as update_data

    stage = tmp_path / "stage"
    cached = stage / "Downloads" / "v6_8.zip"
    cached.parent.mkdir(parents=True)
    with zipfile.ZipFile(cached, "w") as archive:
        archive.writestr("old-package/unrelated.inf", "old")

    fresh = tmp_path / "fresh.zip"
    with zipfile.ZipFile(fresh, "w") as archive:
        archive.writestr("PunyInform-v6_8/library_of_horror.inf", "Include \"globals.h\";\n")
        archive.writestr("PunyInform-v6_8/lib/globals.h", "! dependency\n")
        archive.writestr("PunyInform-v6_8/lib/puny.h", "! dependency\n")

    calls: list[bool] = []
    real_download = update_data.download

    def fake_download(url: str, destination: Path, force: bool = False) -> Path:
        calls.append(force)
        if force:
            import shutil
            shutil.copy2(fresh, destination)
            return destination
        return real_download(url, destination, force)

    monkeypatch.setattr(update_data, "download", fake_download)
    row = {
        "inform_source_url": "https://example.invalid/v6_8.zip",
        "inform_source_file": "library_of_horror.inf",
        "inform_source_found": "Yes",
    }
    source, extracted = _source_asset(row, stage, False)
    assert source is not None
    assert source.name == "library_of_horror.inf"
    assert source.read_text(encoding="utf-8").startswith('Include "globals.h"')
    assert any(path.name == "puny.h" for path in extracted)
    assert calls == [False, True]


def test_declared_exact_source_fails_loudly_when_authoritative_archive_lacks_it(tmp_path: Path, monkeypatch) -> None:
    import zipfile
    import cinter.ifserver.maintenance.update_data as update_data

    package = tmp_path / "package.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("PunyInform-v6_8/minimal.inf", "minimal")

    def fake_download(url: str, destination: Path, force: bool = False) -> Path:
        import shutil
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(package, destination)
        return destination

    monkeypatch.setattr(update_data, "download", fake_download)
    row = {
        "inform_source_url": "https://example.invalid/v6_8.zip",
        "inform_source_file": "library_of_horror.inf",
        "inform_source_found": "Yes",
    }
    with pytest.raises(RuntimeError, match="refusing to silently stage this story as runtime-only"):
        _source_asset(row, tmp_path / "stage", False)


def test_real_library_workbook_row_is_an_enforced_exact_source_contract() -> None:
    from cinter.build_cinterforge.common.input_csv import load_csv_workbook
    from cinter.ifserver.maintenance import update_data

    repo = Path(__file__).resolve().parents[6]
    workbook_path = Path("CinterForge IF Downloads")
    workbook = load_csv_workbook(workbook_path)
    rows = list(workbook[update_data.SHEET_NAME].iter_rows(values_only=True))
    headers = [str(value or "").strip() for value in rows[0]]
    library = None
    for values in rows[1:]:
        row = {headers[i]: values[i] for i in range(min(len(headers), len(values))) if headers[i]}
        if str(row.get("ifdb_title") or "").strip() == "The Library of Horror":
            library = row
            break
    assert library is not None
    assert str(library.get("inform_source_found") or "").strip().casefold() == "yes"
    assert str(library.get("inform_source_file") or "").strip() == "library_of_horror.inf"
    assert str(library.get("inform_source_url") or "").strip().endswith("/PunyInform/archive/refs/tags/v6_8.zip")

    build_source = inspect.getsource(update_data.build)
    assert "declared_source_found" in build_source
    assert "refusing source=none" in build_source
