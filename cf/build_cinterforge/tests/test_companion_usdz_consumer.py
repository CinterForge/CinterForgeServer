"""Server may only publish verified Companion-staged USDZ assets."""
import hashlib
import json
from pathlib import Path

import pytest
from cf.build_cinterforge.orchestration import product_asset_sync as sync

def test_server_consumes_companion_stage_not_source(tmp_path, monkeypatch):
    builds=tmp_path/"Builds";monkeypatch.setattr(sync,"builds_root",lambda repo:builds)
    upload=builds/"Companion/Staged/USDZ";upload.mkdir(parents=True)
    data=b"normalized-usdz";(upload/"toy.usdz").write_bytes(data)
    stage=builds/"Companion/Staged/USDZ";stage.mkdir(parents=True, exist_ok=True)
    (stage/"manifest.json").write_text(json.dumps({"schema":"cinterforge.companion.usdz.v2",
        "products":[{"file":"toy.usdz","sha256":hashlib.sha256(data).hexdigest()}]}))
    dispatched=[];monkeypatch.setattr(sync,"_run_cloudflare_sync",lambda *a,**kw:dispatched.append((a,kw)) or True)
    sync.publish_usdz(tmp_path,tmp_path,tmp_path/"config.json",no_publish=True)
    assert not dispatched
    sync.publish_usdz(tmp_path,tmp_path,tmp_path/"config.json",no_publish=False)
    assert dispatched and dispatched[0][0][2]=="cloudflare_r2_usdz"
    (upload/"toy.usdz").write_bytes(b"modified")
    with pytest.raises(RuntimeError,match="missing or changed"):
        sync.publish_usdz(tmp_path,tmp_path,tmp_path/"config.json",no_publish=False)

def test_no_implicit_companion_build(tmp_path,monkeypatch):
    monkeypatch.setattr(sync,"builds_root",lambda repo:tmp_path/"Builds")
    monkeypatch.setattr(sync,"_run_cloudflare_sync",lambda *a,**kw: pytest.fail("unexpected publish"))
    sync.publish_usdz(tmp_path,tmp_path,tmp_path/"config.json",no_publish=False)


def test_companion_cdn_inventory_only_selects_private_inputs():
    from cf.build_cinterforge.orchestration.builds_inventory import (
        classify_builds_path, is_reflected_builds_file,
    )
    included = (
        'Companion/3D/USD/Upload/Bored.usdz',
        'Companion/3D/CraftMaster/Reality Composer Projects/Package.swift',
        'Companion/Examples/Cards/Card.jpg',
        'Companion/Resources/Registry/Output/zips/CardIndex.zip',
    )
    excluded = (
        'Companion/Inputs/USDZ/Bored.usdz',
        'Companion/DerivedData/Xcode/Build/app',
        'Companion/Intermediates/USDZ/Sources/Bored.usdz',
        'Companion/Staged/USDZ/Bored.usdz',
        'Companion/Products/USDZ/Bored.usdz',
        'Companion/Logs/appclip-build.log',
        'Companion/Examples/ExamplesDownload/Examples.zip',
        'Companion/3D/CraftMaster/Reality Composer Projects/.swiftpm/config',
    )
    for path in included:
        assert is_reflected_builds_file(path), path
        data = classify_builds_path(path)
        assert data['classification'] == 'development', path
        assert data['object_key'] == path, path
    for path in excluded:
        assert not is_reflected_builds_file(path), path
        assert classify_builds_path(path)['classification'] == 'local', path
