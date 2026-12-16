import importlib.util
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import pytest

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


def test_upload_sync_does_not_require_bucket_cors_permissions(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(mod, "ensure_public_asset_cors", lambda cfg: order.append("cors"))
    monkeypatch.setattr(mod, "_local_files", lambda folder, extension, **kwargs: order.append("local") or {})
    monkeypatch.setattr(mod, "_list_remote", lambda cfg, prefix: order.append("list") or {})
    mod.upload_sync({"bucket": "assets", "object_prefix": "assets"}, tmp_path, "assets", "", no_delete=True)
    assert order == ["local", "list", "list"]  # Includes post-upload verification.


def _dev_provider(bucket="cdn-assets-dev", *, nested=False, endpoint="https://account.r2.cloudflarestorage.com"):
    fields = {
        "CINTERFORGE_CLOUDFLARE_R2_JSON_BUCKET": bucket,
        "CINTERFORGE_CLOUDFLARE_R2_JSON_ENDPOINT_URL": endpoint,
        "CINTERFORGE_CLOUDFLARE_R2_JSON_ACCESS_KEY_ID": "test-access",
        "CINTERFORGE_CLOUDFLARE_R2_JSON_SECRET_ACCESS_KEY": "test-secret",
    }
    return {"enabled": True, "env": fields} if nested else {
        "enabled": True, "bucket": bucket, "endpoint_url": endpoint,
        "access_key_id": "test-access", "secret_access_key": "test-secret",
    }


def test_companion_auto_reuses_existing_env_nested_private_provider(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"providers": {
        "cloudflare_r2_usdz": _dev_provider(nested=True),
        "cloudflare_r2_public": _dev_provider("cinterforge"),
    }}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    cfg = mod._load_config(config, "auto", required_bucket="cdn-assets-dev")
    assert cfg["bucket"] == "cdn-assets-dev"
    assert cfg["access_key_id"] == "test-access"
    assert cfg["endpoint_url"] == "https://account.r2.cloudflarestorage.com"


@pytest.mark.parametrize("name", ["cdn-assets-dev", "cloudflare_r2_json-2"])
def test_plugins_resolves_existing_dev_provider(tmp_path, monkeypatch, name):
    config = tmp_path / "config.json"
    provider = {"env": {
        "CINTERFORGE_CLOUDFLARE_R2_DEV_ENABLED": "1",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_BUCKET": "cdn-assets-dev",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_ENDPOINT_URL": "https://dev.r2.cloudflarestorage.com",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_ACCESS_KEY_ID": "test-access",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_SECRET_ACCESS_KEY": "test-secret",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_OBJECT_PREFIX": "private-assets",
        "CINTERFORGE_CLOUDFLARE_R2_DEV_REGION": "auto",
    }}
    providers = {name: provider, "cloudflare_r2_json": _dev_provider("cinterforge")}
    config.write_text(json.dumps({"providers": providers}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    for selected in ("auto", name):
        cfg = mod._load_config(config, selected, required_bucket="cdn-assets-dev")
        assert cfg["bucket"] == "cdn-assets-dev"
        assert cfg["endpoint_url"] == "https://dev.r2.cloudflarestorage.com"
        assert cfg["access_key_id"] == "test-access"
        assert cfg["secret_access_key"] == "test-secret"
        assert cfg["object_prefix"] == "private-assets"
        assert cfg["region"] == "auto"

    provider["env"]["CINTERFORGE_CLOUDFLARE_R2_DEV_ENABLED"] = "0"
    config.write_text(json.dumps({"providers": providers}))
    with pytest.raises(KeyError, match="No enabled, complete"):
        mod._load_config(config, "auto", required_bucket="cdn-assets-dev")
    with pytest.raises(KeyError, match="provider disabled"):
        mod._load_config(config, name, required_bucket="cdn-assets-dev")


def test_companion_auto_uses_actual_complete_config_across_fallbacks(tmp_path, monkeypatch):
    first, second = tmp_path / "cfdev.json", tmp_path / "dev.json"
    first.write_text(json.dumps({"cloudflare_r2_companion": {"bucket": "cdn-assets-dev"}}))
    second.write_text(json.dumps({"cloudflare_r2_builds": _dev_provider()}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [first, second])
    cfg = mod._load_config(first, "auto", required_bucket="cdn-assets-dev")
    assert cfg["bucket"] == "cdn-assets-dev"


def test_companion_explicit_public_provider_cannot_upload_to_private_namespace(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"cloudflare_r2_companion": _dev_provider("cinterforge")}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    with pytest.raises(RuntimeError, match="requires private bucket"):
        mod._load_config(config, "cloudflare_r2_companion", required_bucket="cdn-assets-dev")
    with pytest.raises(KeyError, match="No enabled, complete"):
        mod._load_config(config, "auto", required_bucket="cdn-assets-dev")


def test_companion_auto_rejects_ambiguous_private_accounts(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"providers": {
        "cloudflare_r2_first": _dev_provider(),
        "cloudflare_r2_second": _dev_provider(endpoint="https://different-account.r2.cloudflarestorage.com"),
    }}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    with pytest.raises(RuntimeError, match="Multiple Cloudflare R2 accounts"):
        mod._load_config(config, "auto", required_bucket="cdn-assets-dev")


def test_companion_transport_cli_resolves_private_bucket_before_transfer(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"providers": {"cloudflare_r2_usdz": _dev_provider(nested=True)}}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    transfers = []
    monkeypatch.setattr(mod, "download_sync", lambda cfg, local, prefix, extension, **kwargs:
                        transfers.append((cfg["bucket"], str(local), prefix)))
    args = ["download-sync", "--config", str(config), "--provider", "auto",
            "--require-bucket", "cdn-assets-dev", "--local", str(tmp_path / "3D"),
            "--prefix", "Companion/3D", "--no-delete", "--extension", ""]
    assert mod.main(args) == 0
    assert transfers == [("cdn-assets-dev", str(tmp_path / "3D"), "Companion/3D")]
    config.write_text(json.dumps({"providers": {"cloudflare_r2_usdz": _dev_provider("cinterforge")}}))
    with pytest.raises(KeyError, match="No enabled, complete"):
        mod.main(args)
    assert len(transfers) == 1  # No transfer when bucket guard fails.


def test_legacy_companion_alias_resolves_configured_private_provider_without_require_bucket(tmp_path, monkeypatch):
    # An older Companion subprocess passes this explicit alias even when no
    # config entry by that name exists. Don't require the user to add duplicate
    # credentials or downgrade the shared transport.
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"providers": {"cloudflare_r2_builds": _dev_provider(nested=True)}}))
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    cfg = mod._load_config(config, "cloudflare_r2_companion")
    assert cfg["bucket"] == "cdn-assets-dev"
    assert cfg["access_key_id"] == "test-access"
    transfers = []
    local = tmp_path / "3D"
    local.mkdir()
    monkeypatch.setattr(mod, "upload_sync", lambda cfg, local, prefix, extension, **kwargs:
                        transfers.append((cfg["bucket"], prefix)))
    assert mod.main(["upload-sync", "--config", str(config), "--provider", "cloudflare_r2_companion",
                     "--local", str(local), "--prefix", "Companion/3D", "--extension", "",
                     "--no-delete", "--allow-upload"]) == 0
    assert transfers == [("cdn-assets-dev", "Companion/3D")]


def test_legacy_companion_alias_fails_closed_for_public_or_ambiguous_buckets(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    monkeypatch.setattr(mod, "_candidate_config_paths", lambda _: [config])
    # A real, explicitly configured alias may not silently fall back when
    # its configured bucket is public, even if a separate private provider exists.
    config.write_text(json.dumps({"providers": {
        "cloudflare_r2_companion": _dev_provider("cinterforge"),
        "cloudflare_r2_builds": _dev_provider(),
    }}))
    with pytest.raises(RuntimeError, match="requires private bucket"):
        mod._load_config(config, "cloudflare_r2_companion")
    # Missing alias with only the public bucket must also fail.
    config.write_text(json.dumps({"providers": {"cloudflare_r2_public": _dev_provider("cinterforge")}}))
    with pytest.raises(KeyError, match="No enabled, complete"):
        mod._load_config(config, "cloudflare_r2_companion")
    # Multiple R2 accounts targeting the same private bucket are ambiguous.
    config.write_text(json.dumps({"providers": {
        "cloudflare_r2_a": _dev_provider(),
        "cloudflare_r2_b": _dev_provider(endpoint="https://other.r2.cloudflarestorage.com"),
    }}))
    with pytest.raises(RuntimeError, match="Multiple Cloudflare R2 accounts"):
        mod._load_config(config, "cloudflare_r2_companion")
    with pytest.raises(RuntimeError, match="may only use private bucket"):
        mod._load_config(config, "cloudflare_r2_companion", required_bucket="cinterforge")


def test_signed_request_timeout_fails_without_retry(monkeypatch):
    calls = []
    monkeypatch.setenv('CINTERFORGE_CLOUDFLARE_IO_TIMEOUT_SECONDS', '30')
    monkeypatch.setattr(mod, '_aws_sig_v4_headers', lambda *a: {})

    def fail(request, *, timeout):
        calls.append((request.get_method(), timeout))
        raise TimeoutError('connection timed out')

    monkeypatch.setattr(mod.urllib.request, 'urlopen', fail)
    with pytest.raises(RuntimeError, match=r'R2 PUT catalog.jpg failed.*connection timed out'):
        mod._request({'bucket': 'assets', 'endpoint_url': 'https://example.invalid'},
                     'PUT', key='catalog.jpg', body=b'card')
    assert calls == [('PUT', 30.0)]
