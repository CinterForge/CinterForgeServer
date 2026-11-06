from pathlib import Path


def test_resource_host_does_not_own_test_view_state():
    src = (Path(__file__).parents[2] / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    assert 'if path == "/world/local-test-view":' not in src
    assert '"test_view"' not in src


def test_editor_test_uses_cloudflare_testing_grounds_and_browser_local_pose():
    player = (Path(__file__).parents[3] / "Runtime" / "Engine" / "Test" / "CITestRegressionWorld.js").read_text(encoding="utf-8")
    assert "const structureUrl=CIFRuntime.requestAsset(testingGroundsPath);" in player
    assert "presentationRootUrl(`Assets/${testingGroundsPath}`)" not in player
    assert "authoringFetch('/world/local-test-view'" not in player
    assert "cinterforge.ifplayer.test-view.v2:${testViewWorldKey}" in player
