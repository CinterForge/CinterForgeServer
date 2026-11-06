from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def test_local_project_asset_browser_uses_local_asset_authority():
    browser = (ROOT / "Runtime/Engine/Asset/CIFAssetBrowser.js").read_text(encoding="utf-8")
    library = (ROOT / "Runtime/Engine/Asset/CIFAssetLibrary.js").read_text(encoding="utf-8")

    assert "canonical local UCI Asset Library" in browser
    assert "Cloudflare is only a Push/Pull transport boundary" in browser
    assert "el.status.textContent='Local Assets';" in browser
    assert "local asset folders" in library
    assert "shared asset folders" not in library


def test_local_assets_has_unassigned_category_driven_by_active_world_assignments():
    browser = (ROOT / "Runtime/Engine/Asset/CIFAssetBrowser.js").read_text(encoding="utf-8")
    library = (ROOT / "Runtime/Engine/Asset/CIFAssetLibrary.js").read_text(encoding="utf-8")
    player = (ROOT / "ifplayer.html").read_text(encoding="utf-8")
    editor = (ROOT / "ifeditor.html").read_text(encoding="utf-8")

    assert "data-saved-category=\"Unassigned\"" in player
    assert "data-saved-category=\"Unassigned\"" in editor
    assert "ActiveAssignedUCIs" in library
    assert "this.savedCategory==='Unassigned'" in library
    assert "RefreshLocalAssignmentState" in library
    assert "asset_saved_unassigned" in browser
