from pathlib import Path

from cinter.ifserver.engine.code_bridge import CodeBridge


def test_workspace_state_does_not_follow_broken_symlink(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "story.ni").write_text('"Test" by CinterForge\n', encoding="utf-8")
    (workspace / "vanished").symlink_to(tmp_path / "does-not-exist", target_is_directory=True)

    payload = CodeBridge(workspace).execute({"operation": "workspace-state"})

    assert payload["ok"] is True
    assert len(payload["revision"]) == 64


def test_workspace_state_is_stable_and_changes_with_authoritative_file(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = workspace / "story.ni"
    source.write_text("first", encoding="utf-8")
    bridge = CodeBridge(workspace)

    first = bridge.execute({"operation": "workspace-state"})["revision"]
    again = bridge.execute({"operation": "workspace-state"})["revision"]
    source.write_text("second-version", encoding="utf-8")
    changed = bridge.execute({"operation": "workspace-state"})["revision"]

    assert first == again
    assert changed != first
