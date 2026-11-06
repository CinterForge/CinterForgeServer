from pathlib import Path


def test_per_story_svg_presentation_never_copies_global_story_tree():
    visualization = Path(__file__).resolve().parents[2] / "engine" / "visualization.py"
    text = visualization.read_text(encoding="utf-8")
    body = text.split("def _write_ifplayer_html", 1)[1].split("PLAYER_STATE_BEGIN", 1)[0]

    assert 'presentation_dirs = ("Runtime", "Style", "Media", "Authoring")' in body
    assert '("Engine", "Runtime", "Story", "Style", "Media", "Authoring")' not in body
    assert 'if "Story" in presentation_dirs:' in body
    assert 'raise RuntimeError("per-story IFPlayer presentation must not include the global Story tree")' in body
