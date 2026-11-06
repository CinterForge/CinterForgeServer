import json
from pathlib import Path
import cinter.ifserver.data.project_paths as project_paths


def test_project_asset_closure_validates_builds_without_copying(monkeypatch, tmp_path: Path):
    story_root = tmp_path / "CinterForgeServer/cinter/ifplayer/Story"
    project = story_root / "STORY-Dracula"
    data = project / "Data"
    data.mkdir(parents=True)
    (data / "objects.json").write_text(json.dumps({"path":"Builds/InteractiveFiction/Assets/Objects/Door/Door3.glb"}))
    managed = tmp_path / "Builds/InteractiveFiction/Assets/Objects/Door"
    managed.mkdir(parents=True)
    (managed / "Door3.glb").write_bytes(b"glb")
    monkeypatch.setattr(project_paths, "story_root", lambda: story_root)
    report = project_paths.validate_asset_references(tmp_path, "dracula")
    assert report["missing"] == []
    assert report["references"] == ["Objects/Door/Door3.glb"]
    assert not (project / "Assets").exists()


def test_project_asset_closure_can_defer_physical_presence_to_runtime_sync(monkeypatch, tmp_path: Path):
    story_root = tmp_path / "CinterForgeServer/cinter/ifplayer/Story"
    project = story_root / "STORY-Dracula"
    data = project / "Data"
    data.mkdir(parents=True)
    (data / "objects.json").write_text(
        json.dumps({"path": "Builds/InteractiveFiction/Assets/Objects/Door/Door3.glb"})
    )
    monkeypatch.setattr(project_paths, "story_root", lambda: story_root)

    report = project_paths.validate_asset_references(tmp_path, "dracula", require_present=False)

    assert report["references"] == ["Objects/Door/Door3.glb"]
    assert report["missing"] == ["Objects/Door/Door3.glb"]




def test_project_asset_closure_accepts_portable_builds_token(monkeypatch, tmp_path: Path):
    story_root = tmp_path / "CinterForgeServer/cinter/ifplayer/Story"
    project = story_root / "STORY-Dracula"
    data = project / "Data"
    data.mkdir(parents=True)
    (data / "objects.json").write_text(json.dumps({"path":"<builds>/InteractiveFiction/Assets/Objects/Door/Door3.glb"}))
    managed = tmp_path / "Builds/InteractiveFiction/Assets/Objects/Door"
    managed.mkdir(parents=True)
    (managed / "Door3.glb").write_bytes(b"glb")
    monkeypatch.setattr(project_paths, "story_root", lambda: story_root)
    report = project_paths.validate_asset_references(tmp_path, "dracula")
    assert report["references"] == ["Objects/Door/Door3.glb"]
    assert report["missing"] == []


