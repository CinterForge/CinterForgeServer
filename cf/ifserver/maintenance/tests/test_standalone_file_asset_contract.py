from pathlib import Path

IFPLAYER = Path(__file__).resolve().parents[3]
REPO_CINTER = IFPLAYER.parent




def test_stage_excludes_shared_assets_from_game_products():
    source=(REPO_CINTER/'build_cinterforge/interactiveFiction/stage_if_story_products.py').read_text(encoding='utf-8')
    assert "_write_file_resource_bundle(root, include_assets=False)" in source
    assert "_copy_assigned_assets(repo,alias,root/'Assets',graph_data)" not in source


def test_standalone_file_player_never_polls_authoring_reload_host():
    source=(IFPLAYER/'Runtime/Engine/Play/CIFRuntime.js').read_text(encoding='utf-8')
    assert "(!window.CINTERFORGE_IF_RESOURCE_ONLY || String(window.CINTERFORGE_IF_AUTHORING_BASE || '').trim())" in source
    assert "^https?:$/.test(String(window.location?.protocol || ''))" in source




def test_file_player_routes_settings_to_embedded_engine_settings():
    source=(IFPLAYER/'Runtime/Engine/Play/CIFRuntime.js').read_text(encoding='utf-8')
    assert "String(window.location?.protocol || '') === 'file:'" in source
    assert "presentationAssetUrl(`Runtime/Engine/${raw}`)" in source
    assert "presentationAssetUrl(`Runtime/Engine/Settings/${raw.slice(5)}`)" in source



