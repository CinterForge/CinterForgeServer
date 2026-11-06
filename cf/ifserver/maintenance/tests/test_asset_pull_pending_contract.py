from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_pull_is_additive_and_protects_replaced_local_files():
    transport = _read("Server/assets/asset_transport.py")
    pull = transport[transport.index("def pull_official("):transport.index("def sync_official(")]
    assert '"download-sync", destination, no_delete=True' in pull
    assert "backup_replaced=pending_run" in pull
    assert 'destination.parent / "Pending" / "Assets"' in transport
    assert '"deleted": 0' in pull
    assert 'Pull complete: {added} file(s) added, {changed} file(s) changed.' in pull


def test_cloudflare_download_helper_backs_up_before_overwrite_and_never_deletes_on_pull():
    helper = _read("../build_cinterforge/publishing/cloudflare_r2_sync.py")
    download = helper[helper.index("def download_sync("):helper.index("def main(")]
    assert "shutil.copy2(path, backup_path)" in download
    assert download.index("shutil.copy2(path, backup_path)") < download.index('_get_file(cfg, r["key"], path, size)')
    assert "if no_delete:" in download
    assert "added={added} changed={changed}" in download


def test_push_reports_added_and_changed_and_keeps_no_delete():
    transport = _read("Server/assets/asset_transport.py")
    publish = transport[transport.index("def publish_official("):]
    assert "no_delete=True" in publish
    assert '"added": added, "changed": changed' in publish
    assert 'Push complete: {added} file(s) added, {changed} file(s) changed in Cloudflare.' in publish
    helper = _read("../build_cinterforge/publishing/cloudflare_r2_sync.py")
    upload = helper[helper.index("def upload_sync("):helper.index("def download_sync(")]
    assert "if r is None:" in upload
    assert "added += 1" in upload
    assert "changed += 1" in upload
    assert "added={added} changed={changed}" in upload
