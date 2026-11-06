from pathlib import Path


def test_launch_stages_rpg_from_organized_engine_tree():
    launcher = (Path(__file__).resolve().parents[2] / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    start = launcher.index("def _stage_static_browser_runtime(")
    end = launcher.find("\ndef ", start + 4)
    helper = launcher[start:] if end < 0 else launcher[start:end]
    assert 'rpg_source = (root / "Runtime" / "Engine").resolve()' in helper
    assert 'Path(__file__).resolve().parent / "open-world-builder"' not in helper
    assert 'rpg_source / "Play" / "CIFRPGRuntime.js"' in helper
