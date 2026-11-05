import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).resolve().parent.parent / "orchestration/product_asset_sync.py"
spec = importlib.util.spec_from_file_location("product_asset_sync_publish_test", MODULE)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(mod)


def test_publish_report_success(tmp_path, capsys):
    steps = [
        {"name": "Developer runtime", "status": "ok", "ok": True, "required": True},
        {"name": "Registry", "status": "skipped", "ok": True, "required": False, "reason": "source data not installed"},
    ]
    report = mod._write_publish_report(tmp_path, steps)
    assert report["consumer_setup_ready"] is True
    saved = json.loads((tmp_path / "Builds/Manifest/publish_report.json").read_text())
    assert saved["schema"] == "cinterforge.publish-readiness.v1"
    out = capsys.readouterr().out
    assert "[OK] Developer runtime" in out
    assert "[SKIPPED] Registry: source data not installed" in out
    assert "CONSUMER SETUP READINESS: READY" in out


def test_publish_report_required_failure_is_not_ready(tmp_path, capsys):
    steps = [{"name": "IF product", "status": "failed", "ok": False, "required": True, "reason": "missing archive"}]
    report = mod._write_publish_report(tmp_path, steps)
    assert report["consumer_setup_ready"] is False
    out = capsys.readouterr().out
    assert "[FAILED] IF product: missing archive" in out
    assert "PUBLISH: FAILED" in out


def test_publish_report_required_skip_is_not_ready(tmp_path):
    steps = [{"name": "Generated templates", "status": "skipped", "ok": False, "required": True, "reason": "artwork stale"}]
    assert mod._write_publish_report(tmp_path, steps)["consumer_setup_ready"] is False


def test_upload_sync_has_post_upload_remote_verification():
    source = (Path(__file__).resolve().parent.parent / "publishing/cloudflare_r2_sync.py").read_text(encoding="utf-8")
    assert "verified_remote = _list_remote(cfg, prefix)" in source
    assert "upload-sync remote verification failed" in source


def test_optional_artwork_skip_does_not_block_consumer_setup(tmp_path):
    steps = [
        {"name": "Generated templates", "status": "skipped", "ok": True, "required": False, "reason": "artwork stale"},
        {"name": "Third-party Web runtime", "status": "ok", "ok": True, "required": True},
        {"name": "Developer runtime", "status": "ok", "ok": True, "required": True},
        {"name": "Interactive Fiction product", "status": "ok", "ok": True, "required": True},
        {"name": "Pack payloads", "status": "skipped", "ok": True, "required": False, "reason": "artwork stale"},
    ]
    assert mod._write_publish_report(tmp_path, steps)["consumer_setup_ready"] is True


def test_publish_main_marks_stale_artwork_surfaces_optional():
    source = MODULE.read_text(encoding="utf-8")
    assert '_publish_report_skip(publish_steps, "Generated templates", artwork_freshness_reason, required=False)' in source
    assert '_publish_report_skip(publish_steps, "Pack payloads", artwork_freshness_reason, required=False)' in source
    assert 'Independent runtime/library Publish will continue.' in source
