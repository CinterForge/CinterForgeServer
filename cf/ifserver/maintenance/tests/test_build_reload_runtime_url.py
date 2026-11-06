from pathlib import Path

from cinter.ifserver.engine.ifplayer import _rewrite_live_story_runtime_url


def test_build_reload_rewrites_runtime_extension_from_z3_to_z8(tmp_path: Path):
    engine = tmp_path / "Runtime" / "Engine"
    (engine / "Play").mkdir(parents=True)
    bootstrap = engine / "Play" / "CIFPlayBootstrap.js"
    bootstrap.write_text(
        "window.CINTERFORGE_IF_ACTIVE_GAME = \"story-the-library-of-horror\";\n"
        "window.CINTERFORGE_IF_STORY_URL = \"./Story/story.z3\";\n",
        encoding="utf-8",
    )

    _rewrite_live_story_runtime_url(tmp_path, "story.z8")

    text = bootstrap.read_text(encoding="utf-8")
    assert 'window.CINTERFORGE_IF_STORY_URL = "./Story/story.z8";' in text
    assert "story.z3" not in text


def test_build_reload_fails_loudly_without_single_runtime_url_assignment(tmp_path: Path):
    engine = tmp_path / "Runtime" / "Engine"
    (engine / "Play").mkdir(parents=True)
    bootstrap = engine / "Play" / "CIFPlayBootstrap.js"
    bootstrap.write_text("window.CINTERFORGE_IF_ACTIVE_GAME = 'library';\n", encoding="utf-8")

    try:
        _rewrite_live_story_runtime_url(tmp_path, "story.z8")
    except RuntimeError as exc:
        assert "exactly one CINTERFORGE_IF_STORY_URL assignment" in str(exc)
    else:
        raise AssertionError("missing runtime URL assignment must fail")


