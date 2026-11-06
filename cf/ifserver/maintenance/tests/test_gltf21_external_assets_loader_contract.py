import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "Runtime" / "Engine" / "Asset" / "CIFGltf21ExternalAssets.js"


def test_replacement_loader_is_registered_after_babylon_gltf_loader():
    source = LIB.read_text(encoding="utf-8")
    assert "LoadSceneAsync" in source
    assert "extras?.cinterforge?.assetList" in source
    assert "replacementAsset" in source
    assert "LoadAssetContainerAsync" in source
    assert "instantiateModelsToScene" in source
    assert "root.parent = placement" in source

    for html_name in ("ifplayer.html", "ifeditor.html"):
        html = (ROOT / html_name).read_text(encoding="utf-8")
        loaders = 'Runtime/Libs/vendor/babylon/9.26.1/babylonjs.loaders.min.js'
        external = 'Runtime/Engine/Asset/CIFGltf21ExternalAssets.js'
        assert loaders in html
        assert external in html
        assert html.index(loaders) < html.index(external)




def test_local_test_resolves_testing_grounds_replacements_by_uci_to_local_blockify():
    regression = (ROOT / "Runtime" / "Engine" / "Test" / "CITestRegressionWorld.js").read_text(encoding="utf-8")
    loader = LIB.read_text(encoding="utf-8")

    assert "stagedAssetUrl('testing-grounds-gltf'" in regression
    assert "requestAsset(testingGroundsPath)" not in regression
    assert "replacement?.uci" in regression
    assert "operation:'local-blockify-load'" in regression
    assert "stagedAssetUrl('saved-file'" in regression
    assert "resolveReplacementURL" in loader


def test_testing_grounds_reuses_unique_uci_templates_and_babylon_instances():
    regression = (ROOT / "Runtime" / "Engine" / "Test" / "CITestRegressionWorld.js").read_text(encoding="utf-8")
    loader = LIB.read_text(encoding="utf-8")

    assert "localBlockifyURLPromises=new Map()" in regression
    assert "localBlockifyURLPromises.get(uci)" in regression
    assert "localBlockifyURLPromises.set(uci,modelURLPromise)" in regression
    assert "const resolvedAssetPromises = new Map();" in loader
    assert "const identityKey = String(replacement.uci || replacement.uri || replacementIndex);" in loader
    assert "await Promise.allSettled([...resolvedAssetPromises.values()]);" in loader
    assert "{ doNotInstantiate: false }" in loader
    assert "uniqueAssets: resolvedAssetPromises.size" in loader
