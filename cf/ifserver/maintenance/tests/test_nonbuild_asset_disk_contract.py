from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def text(rel): return (ROOT/rel).read_text(encoding='utf-8')


def test_cloudflare_library_compatibility_view_does_not_walk_assets_root():
    body=text('Server/assets/asset_management.py')
    start=body.index('def list_saved()')
    end=body.index('\ndef resolve_saved',start)
    block=body[start:end]
    assert 'load_cloudflare_visual_catalog()' in block
    assert 'assets_root()' not in block

def test_assignment_response_is_cloudflare_inventory_not_story_asset_mirror():
    body=text('Server/assets/asset_command.py')
    start=body.index('def reconcile_story_assigned_assets()')
    end=body.index('\ndef execute_asset_command',start)
    block=body[start:end]
    assert 'assets_root' not in block
    assert 'authority": "cloudflare"' in block
