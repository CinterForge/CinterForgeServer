from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_existing_story_versions_cover_z3_z5_z8():
    stories = ROOT / "Story"
    paths = [
        stories / "STORY-Zork-I-The-Great-Underground-Empire/Story/zork1.z3",
        stories / "STORY-Colossal-Cave-Adventure/Story/Advent.z5",
        stories / "STORY-Adventure-In-Humongous-Cave/Story/HugeCave.z8",
    ]
    assert [path.read_bytes()[0] for path in paths] == [3, 5, 8]


def test_normal_player_session_uses_browser_javascript_vm_not_player_command_http():
    panels = (ROOT / "Runtime/Engine/UI/CIFPanels.js").read_text(encoding="utf-8")
    transport = (ROOT / "Runtime/Engine/Play/CIFRuntime.js").read_text(encoding="utf-8")
    presentation = (ROOT / "Server/engine/traversal/presentation.py").read_text(encoding="utf-8")
    assert "CIFRuntime.playerCommand(command)" in panels
    assert "window.cinterZMachinePlayerCommand" in transport
    assert "fetch(`${base}/player/command`" not in transport
    # The Python command endpoint is no longer routable by IFPlayer's POST allow-list.
    allow_line = next(line for line in presentation.splitlines() if 'path not in {' in line and '/player/session' in line)
    assert '"/player/command"' not in allow_line
