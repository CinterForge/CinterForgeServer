from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENGINE = ROOT / "Runtime" / "Engine"


def test_only_runtime_constructs_public_managed_asset_url():
    files = list(ENGINE.rglob("*.js"))
    owners = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL" in text:
            owners.append(path.relative_to(ROOT).as_posix())
    assert owners == ["Runtime/Engine/Play/CIFRuntime.js"]







def test_worlddata_managed_identity_is_relative_and_does_not_capture_plain_strings():
    from cinter.ifserver.data.world_data import _world_asset_reference
    assert _world_asset_reference('<builds>/InteractiveFiction/Assets/Objects/Door/Door.glb') == 'Objects/Door/Door.glb'
    assert _world_asset_reference('Objects/Door/Door.glb') == 'Objects/Door/Door.glb'
    assert _world_asset_reference('https://bucket.example/assets/Objects/Door/Door.glb') == ''
    assert _world_asset_reference('Dracula') == ''

def test_authoring_server_does_not_proxy_managed_assets():
    source = (ROOT / 'Server/engine/traversal/presentation.py').read_text(encoding='utf-8')
    assert 'parsed.path.startswith("/Assets/")' not in source
    assert '[ifplayer assets proxy]' not in source


