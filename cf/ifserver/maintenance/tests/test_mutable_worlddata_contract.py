from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]


def test_runtime_mutable_worlddata_defaults_to_builds_authoring():
    source=(ROOT/'Server/engine/ifplayer.py').read_text()
    assert '_interactive_fiction_root(repo) / "Authoring" / "WorldData" / story_id' in source
    assert 'starter_runtime / "WorldData"' not in source


def test_update_data_does_not_rewrite_checked_in_story_data():
    source=(ROOT/'Server/maintenance/update_data.py').read_text()
    assert 'normalize_with_authored(canonical_graph, write_canonical=False)' in source
    assert 'normalize_with_authored(canonical_graph, write_canonical=True)' not in source
    assert '"Authoring" / "GeneratedWorldData" / card_id' in source


def test_physics_uses_single_authoring_authority_for_read_and_write():
    server=(ROOT/'Server/engine/ifplayer.py').read_text()
    world=(ROOT/'Runtime/Engine/World/CIFWorldStore.js').read_text()
    assert 'request_path == "/host/physics-settings"' in server
    assert 'path == "/host/physics-settings"' in server
    assert 'save_editable_dataset(game, "physics", physics)' in server
    assert '/host/physics-settings?game=' in world
    assert "authoringFetch('/host/physics-settings'" in world
