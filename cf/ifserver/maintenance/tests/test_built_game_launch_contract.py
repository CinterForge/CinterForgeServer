from pathlib import Path

LOBBY = Path(__file__).resolve().parents[3] / "Runtime" / "Engine" / "UI" / "CIFLobby.js"


def test_built_file_game_enters_execution_when_packaged_world_is_ready():
    body = LOBBY.read_text(encoding="utf-8")
    marker = "else if (window.CINTERFORGE_IF_PLAYER_SHELL === true && location.protocol === 'file:')"
    branch = body.split(marker, 1)[1].split("// Capability negotiation", 1)[0]
    assert "this.setPlayerSplash('ready','Load Pack');" in branch
    assert "window.CINTERFORGE_IF_AUTO_PLAY=true;" in branch
    assert branch.index("window.CINTERFORGE_IF_AUTO_PLAY=true;") < branch.index("this.setPlayerSplash('playing');")
    assert "this.setPlayerSplash('playing');" in branch
    assert "await this.enterExecutionView();" in branch
    assert "this.setPlayerSplash('ready','Ready');" not in branch


