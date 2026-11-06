from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]


def test_project_open_finalize_migrates_legacy_in_memory_only():
    command=(ROOT/'Server/assets/asset_command.py').read_text(encoding='utf-8')
    block=command[command.index('if operation == "project-open-finalize"'):command.index('if operation == "sync-mark-dirty"')]
    assert 'reconcile_loaded_world_data_provenance(alias)' in block
    assert 'mark_dirty(' not in block
    assert 'sync_now(' not in block
    assert 'publication={"state":"read-only"}' in block

def test_published_game_has_known_missing_asset_no_404_contract():
    stage=(ROOT.parent/'build_cinterforge/interactiveFiction/stage_if_story_products.py').read_text(encoding='utf-8')
    loader=(ROOT/'Runtime/Engine/Asset/CIFAssetLoader.js').read_text(encoding='utf-8')
    assert 'CINTERFORGE_IF_KNOWN_MISSING_ASSETS' in stage
    assert 'canonical_asset_available' in stage
    assert 'missingSet.has(String(resolved))' in loader
    assert 'using Missing Asset placeholder without HTTP request' in loader
