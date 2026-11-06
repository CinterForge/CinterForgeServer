from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]




def test_physics_editor_save_uses_runtime_transport_not_iframe_url():
    world=(ROOT/'Runtime/Engine/World/CIFWorldStore.js').read_text()
    editor=(ROOT/'Authoring/editors/PhysicsEditor.html').read_text()
    server=(ROOT/'Server/engine/ifplayer.py').read_text()
    assert "CIFRuntime.authoringFetch('/host/physics-settings'" in world
    assert "/host/physics-settings?game=" in world
    assert "postRuntimeForGame(game,'world/save'" not in world
    assert "new URL('/world/save',window.location.origin)" not in world
    assert "const persisted={...(payload.settings||{})};" in world
    assert "LoadPhysicsSettings(true)" in editor
    assert "Saved and reloaded from WorldData" in editor
    assert 'body.get("settings")' in server
    assert 'physics.get("settings")' in server
    assert '"settings": persisted.get("settings", {})' in server


def test_editor_staging_refuses_stale_physics_contract():
    server=(ROOT/'Server/engine/ifplayer.py').read_text()
    assert 'current_contract_files = (' in server
    assert 'IFPlayer current-source overlay is stale after staging' in server
    assert 'staged IFPlayer is missing the current Physics persistence contract' in server
    assert '[ifplayer-physics] staged current contract endpoint=/host/physics-settings' in server
    assert '[ifplayer-physics] mutable WorldData authority' in server
