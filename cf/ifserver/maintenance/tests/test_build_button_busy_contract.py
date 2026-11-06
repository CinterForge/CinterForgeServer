from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PLAYER = ROOT / "Runtime" / "Engine" / "Player"
PLAY = ROOT / "Runtime" / "Engine" / "Play"
UI = ROOT / "Runtime" / "Engine" / "UI"
AUTHORING = ROOT / "Authoring" / "codeoss_extension"


def test_build_button_is_disabled_for_entire_build_lifecycle():
    commands = (PLAY / "CIFCommands.js").read_text()
    lobby = (UI / "CIFLobby.js").read_text()
    extension = (AUTHORING / "extension.js").read_text()

    assert "this.SetBuildBusy(true);" in commands
    assert "if (this.buildInProgress===true)" in commands
    assert "buildButton.disabled=this.buildInProgress;" in commands
    assert "buildOwnedByProjectEditor=true;" in commands
    assert "if (!buildOwnedByProjectEditor)" in commands

    assert "event?.data?.type==='build-story-state'" in lobby
    assert "button.disabled=offline||buildBusy;" in lobby
    assert "CIFCommands.SetBuildBusy(event.data.building===true);" in lobby

    assert "type: 'build-story-state'," in extension
    assert "building: true" in extension
    assert "building: false" in extension
    assert ".finally(" in extension
