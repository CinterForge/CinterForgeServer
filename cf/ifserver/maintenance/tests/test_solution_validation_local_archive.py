from pathlib import Path

from cinter.ifserver.maintenance.solution_validation import SolutionTarget, _solution_source_text


def test_local_solution_source_is_read_from_real_dracula_inform_project(tmp_path: Path) -> None:
    source = (
        tmp_path / "CinterForgeServer" / "cinter" / "ifplayer" / "Story" / "STORY-Dracula" / "Source"
        / "dracula.inform" / "Source" / "story.ni"
    )
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('Test escape with "look / north".\n', encoding="utf-8")
    target = SolutionTarget(
        alias="dracula",
        story_id="STORY-Dracula",
        title="Dracula",
        source_url="CinterForgeServer/cinter/ifplayer/Story/STORY-Dracula/Source/dracula.inform/Source/story.ni",
        source_format="inform7_test",
        source_key="escape",
        expected_commands=2,
        expected_score=0,
        random_seed=1,
    )
    assert 'Test escape with' in _solution_source_text(tmp_path, target)


def test_local_solution_source_uses_canonical_story_id_directory_name(tmp_path: Path) -> None:
    source = (
        tmp_path / "CinterForgeServer" / "cinter" / "ifplayer" / "Story" / "STORY-Dracula" / "Source"
        / "dracula.inform" / "Source" / "story.ni"
    )
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('Test escape with "look / east".\n', encoding="utf-8")
    target = SolutionTarget(
        alias="dracula",
        story_id="STORY-Dracula",
        title="Dracula",
        source_url="CinterForgeServer/cinter/ifplayer/Story/STORY-Dracula/Source/dracula.inform/Source/story.ni",
        source_format="inform7_test",
        source_key="escape",
        expected_commands=2,
        expected_score=0,
        random_seed=1,
    )
    assert 'Test escape with "look / east".' in _solution_source_text(tmp_path, target)


def test_dracula_solution_resolves_shared_builds_root(tmp_path: Path, monkeypatch) -> None:
    from cinter.ifserver.maintenance import solution_validation

    repo = tmp_path / "Cinter" / "CinterForge"
    repo.mkdir(parents=True)
    builds = tmp_path / "Builds"
    source = builds / "InteractiveFiction/Projects/STORY-Dracula/Source/dracula.inform/Source/story.ni"
    source.parent.mkdir(parents=True)
    source.write_text('Test escape with "look / north".\n', encoding="utf-8")
    monkeypatch.setattr(solution_validation, "builds_root", lambda _: builds)
    target = next(target for target in solution_validation.TARGETS if target.alias == "dracula")
    assert solution_validation._solution_source_text(repo, target) == source.read_text()
