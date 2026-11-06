import json

from cinter.ifserver.assets import asset_management as am








def test_fully_qualified_override_remains_exact(monkeypatch):
    monkeypatch.setenv("CINTERFORGE_ASSETS_CLOUDFLARE_PREFIX", "testing/custom-assets")
    monkeypatch.setattr(am, "_asset_provider_config", lambda: {"object_prefix": "usdz"})
    assert am._cloudflare_prefix() == "testing/custom-assets"
