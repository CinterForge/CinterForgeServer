from pathlib import Path

import pytest

from cinter.ifserver.engine.ifplayer import _create_inform_story_project


def test_new_story_project_creates_authoritative_inform_project(tmp_path: Path) -> None:
    created = _create_inform_story_project(tmp_path, "My Great Story")
    project = (
        tmp_path / "CinterForgeServer" / "cinter" / "ifplayer" / "Story"
        / "STORY-My-Great-Story" / "Source" / "my-great-story.inform"
    )
    story = project / "Source" / "story.ni"
    assert created["story_id"] == "STORY-My-Great-Story"
    assert Path(created["inform_project"]) == project
    assert story.read_text(encoding="utf-8") == '"My Great Story" by CinterForge\n'
    assert not (tmp_path / "Builds" / "InteractiveFiction" / "Sources").exists()


def test_new_story_project_cancel_equivalent_empty_name_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Project name is required"):
        _create_inform_story_project(tmp_path, "   ")
    assert not (tmp_path / "CinterForgeServer").exists()


def test_new_story_project_refuses_existing_story(tmp_path: Path) -> None:
    _create_inform_story_project(tmp_path, "Dracula")
    with pytest.raises(FileExistsError, match="already exists"):
        _create_inform_story_project(tmp_path, "Dracula")
