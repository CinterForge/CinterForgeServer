from pathlib import Path

from cinter.ifserver.engine.code_bridge import CodeBridge
from cinter.ifserver.engine.ifplayer import _prepare_code_story_workspace


def test_story_workspace_exposes_stable_story_authoring_roots(tmp_path, monkeypatch):
    payload = tmp_path / "Builds" / "InteractiveFiction" / "Interactive Fiction Starter Pack"
    story_id = "STORY-Test"
    source = payload / "Sources" / story_id
    output = payload / "Stories" / story_id
    graph = payload / "Graphs" / story_id
    runtime_data = payload / "Runtime" / story_id
    for folder in (source, output, graph, runtime_data):
        folder.mkdir(parents=True)
    (source / "story.ni").write_text('"Test"\n', encoding="utf-8")
    runtime = output / "story.z8"; runtime.write_bytes(b"Z8")
    (graph / "rooms.json").write_text("{}\n", encoding="utf-8")
    (runtime_data / "program.json").write_text("{}\n", encoding="utf-8")
    publication = tmp_path / "Published"; (publication / "SVG").mkdir(parents=True)
    (publication / "ifplayer.html").write_text("runtime", encoding="utf-8")

    # Keep this unit test independent of the real saved-asset library.
    monkeypatch.setenv("CINTERFORGE_ASSETS_ROOT", str(tmp_path / "Assets"))
    workspace = _prepare_code_story_workspace(publication, runtime, alias="not-a-real-story")
    bridge = CodeBridge(workspace)

    names = [row["name"] for row in bridge.execute({"operation": "read-directory", "path": "/"})["entries"]]
    assert names == ["Project", "Output", "Assets", "Intermediates"]
    assert bridge.execute({"operation": "read-file", "path": "/Project/story.ni"})["size"] > 0
    assert bridge.execute({"operation": "read-file", "path": "/Output/story.z8"})["size"] == 2


def test_story_workspace_edits_authoritative_source_through_facade(tmp_path, monkeypatch):
    payload = tmp_path / "Pack"; story_id = "STORY-Test"
    source = payload / "Sources" / story_id; output = payload / "Stories" / story_id
    source.mkdir(parents=True); output.mkdir(parents=True)
    target = source / "story.ni"; target.write_text("before\n", encoding="utf-8")
    runtime = output / "story.z8"; runtime.write_bytes(b"Z8")
    publication = tmp_path / "Published"; (publication / "SVG").mkdir(parents=True)
    monkeypatch.setenv("CINTERFORGE_ASSETS_ROOT", str(tmp_path / "Assets"))
    workspace = _prepare_code_story_workspace(publication, runtime, alias="not-a-real-story")
    bridge = CodeBridge(workspace)
    import base64
    bridge.execute({"operation": "write-file", "path": "/Project/story.ni", "data": base64.b64encode(b"after\n").decode("ascii")})
    assert target.read_text(encoding="utf-8") == "after\n"


def test_code_bridge_mirrors_browser_owned_ifplayer_theme(tmp_path):
    bridge = CodeBridge(tmp_path / "workspace")
    assert bridge.execute({"operation": "get-theme"}) == {"ok": True, "dark": False}
    assert bridge.execute({"operation": "set-theme", "dark": True}) == {"ok": True, "dark": True}
    assert bridge.execute({"operation": "get-theme"}) == {"ok": True, "dark": True}
    assert bridge.execute({"operation": "set-theme", "dark": False}) == {"ok": True, "dark": False}


def test_frobozz_workspace_exposes_each_registered_story_by_alias(tmp_path, monkeypatch):
    from cinter.ifserver.data.metaproject import constituent_specs
    payload = tmp_path / "Interactive Fiction Starter Pack"
    specs = constituent_specs()
    assert {spec.alias for spec in specs} >= {"cca", "zork1", "zork2", "zork3"}
    runtimes = {}
    for spec in specs:
        source = payload / "Sources" / spec.story_id
        output = payload / "Stories" / spec.story_id
        graph = payload / "Graphs" / spec.story_id
        generated = payload / "Runtime" / spec.story_id
        for folder in (source, output, graph, generated): folder.mkdir(parents=True)
        suffix = ".inf" if spec.alias == "cca" else ".zil"
        (source / f"{spec.alias}{suffix}").write_text(f"{spec.alias}\n", encoding="utf-8")
        runtime = output / f"{spec.alias}.z3"; runtime.write_bytes(b"Z3")
        runtimes[spec.alias] = runtime
    publication = tmp_path / "Runtime" / "Frobozz"; (publication / "SVG").mkdir(parents=True)
    monkeypatch.setenv("CINTERFORGE_ASSETS_ROOT", str(tmp_path / "Assets"))
    workspace = _prepare_code_story_workspace(publication, runtimes["cca"], alias="cca")
    bridge = CodeBridge(workspace)
    for spec in specs:
        suffix = ".inf" if spec.alias == "cca" else ".zil"
        assert bridge.execute({"operation":"read-file","path":f"/Project/{spec.alias}/{spec.alias}{suffix}"})["size"] > 0
        assert bridge.execute({"operation":"read-file","path":f"/Output/{spec.alias}/{spec.alias}.z3"})["size"] == 2


def test_single_story_workspace_is_outside_runtime_target_and_cannot_recurse(tmp_path, monkeypatch):
    payload = tmp_path / "Interactive Fiction Starter Pack"
    story_id = "STORY-Dracula"
    source = payload / "Sources" / story_id
    output = payload / "Stories" / story_id
    graph = payload / "Graphs" / story_id
    runtime_data = payload / "Runtime" / story_id
    for folder in (source, output, graph, runtime_data):
        folder.mkdir(parents=True)
    runtime = output / "output.z8"
    runtime.write_bytes(b"Z8")

    # Reproduce the stale recursive facade left by the old implementation.
    legacy = runtime_data / ".cinterforge-code-workspace"
    legacy.mkdir()
    (legacy / "stale.txt").write_text("stale", encoding="utf-8")

    monkeypatch.setenv("CINTERFORGE_ASSETS_ROOT", str(tmp_path / "Assets"))
    workspace = _prepare_code_story_workspace(runtime_data, runtime, alias="dracula")

    assert workspace == (project_root / "Runtime" / "CodeWorkspace").resolve()
    assert not legacy.exists()
    assert workspace not in runtime_data.parents
    assert runtime_data not in workspace.parents

    bridge = CodeBridge(workspace)
    names = [row["name"] for row in bridge.execute({"operation": "read-directory", "path": "/"})["entries"]]
    assert names == ["Project", "Output", "Assets", "Intermediates"]
    assert bridge.execute({"operation": "workspace-state"})["ok"] is True
