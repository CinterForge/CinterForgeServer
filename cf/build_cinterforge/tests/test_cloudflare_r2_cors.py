import importlib.util
from pathlib import Path
import xml.etree.ElementTree as ET

MODULE_PATH = Path(__file__).resolve().parent.parent / "publishing/cloudflare_r2_sync.py"
spec = importlib.util.spec_from_file_location("cloudflare_r2_sync", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_public_asset_cors_is_origin_independent_and_verified(monkeypatch):
    calls = []
    response = b'''<?xml version="1.0" encoding="UTF-8"?>
<CORSConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<CORSRule><ID>cinterforge-public-assets</ID><AllowedOrigin>*</AllowedOrigin><AllowedMethod>GET</AllowedMethod><AllowedMethod>HEAD</AllowedMethod><AllowedHeader>*</AllowedHeader></CORSRule>
</CORSConfiguration>'''

    def fake_request(cfg, method, key="", query_params=None, body=b"", headers=None):
        calls.append((method, key, query_params, body, headers))
        return 200, {}, response

    monkeypatch.setattr(mod, "_request", fake_request)
    mod.ensure_public_asset_cors({"bucket": "assets"})

    assert [c[0] for c in calls] == ["PUT", "GET"]
    assert calls[0][2] == {"cors": ""}
    root = ET.fromstring(calls[0][3])
    assert [x.text for x in root.findall("{*}CORSRule/{*}AllowedOrigin")] == ["*"]
    assert {x.text for x in root.findall("{*}CORSRule/{*}AllowedMethod")} == {"GET", "HEAD"}


def test_upload_sync_repairs_cors_before_object_work(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(mod, "ensure_public_asset_cors", lambda cfg: order.append("cors"))
    monkeypatch.setattr(mod, "_local_files", lambda folder, extension: {})
    monkeypatch.setattr(mod, "_list_remote", lambda cfg, prefix: order.append("list") or {})
    mod.upload_sync({"bucket": "assets", "object_prefix": "assets"}, tmp_path, "assets", "", no_delete=True)
    assert order[:2] == ["cors", "list"]
