from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

def test_style_entrypoint_matches_flat_organized_style_tree():
    css = (ROOT / "Style" / "ifplayer.css").read_text(encoding="utf-8")
    for name in (
        "01-foundation.css", "02-graph.css", "03-cards-agents.css",
        "04-session.css", "05-vocabulary-learnings.css",
        "06-agent-map-controls.css", "07-runtime-world-controls.css",
        "08-world-editor.css", "09-objaverse.css", "10-rpg.css",
        "11-input.css", "12-code.css",
    ):
        assert f'@import url("{name}")' in css
        assert (ROOT / "Style" / name).is_file()
    assert '@import url("css/' not in css

def test_single_story_bootstrap_uses_staged_zmachine_distribution():
    source = (ROOT / "Server" / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Story/zmachine/';" in source
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/';" not in source
    assert (ROOT / "Runtime" / "Libs" / "ZMachine" / "dist" / "index.js").is_file()
