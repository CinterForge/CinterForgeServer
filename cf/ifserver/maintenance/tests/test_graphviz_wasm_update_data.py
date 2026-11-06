from pathlib import Path










def test_graphviz_wasm_manifest_accepts_no_external_wasm(tmp_path):
    import json
    from cinter.ifserver.maintenance.graphviz_wasm_install import _package_manifest

    (tmp_path / "package.json").write_text(
        json.dumps({"name": "@viz-js/viz", "version": "3.30.0", "main": "./dist/viz.js"}), encoding="utf-8"
    )
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "viz.js").write_text("export const wasm = true;", encoding="utf-8")
    info = _package_manifest(tmp_path)
    assert info["entry"] == "dist/viz.js"
    assert info["wasm_files"] == []
    assert info["wasm_delivery"] == "embedded-js"


def test_graphviz_wasm_recovers_license_omitted_by_npm_payload(tmp_path, monkeypatch):
    from io import BytesIO
    from cinter.ifserver.maintenance import graphviz_wasm_install as install

    class Response(BytesIO):
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.close()

    license_text = b"MIT License\n\nCopyright (c) Michael Daines\n\nPermission is hereby granted...\n"
    monkeypatch.setattr(install, "urlopen", lambda url, timeout=30: Response(license_text))
    files = install._ensure_license_file(tmp_path, {"license": "MIT"})
    assert files == ["LICENSE"]
    assert (tmp_path / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


def test_graphviz_wasm_license_recovery_is_version_pinned():
    from cinter.ifserver.maintenance.graphviz_wasm_install import GRAPHVIZ_WASM_LICENSE_URL
    assert "release-viz-3.30.0/LICENSE" in GRAPHVIZ_WASM_LICENSE_URL


def test_graphviz_wasm_rejects_missing_declared_entry(tmp_path):
    import json
    import pytest
    from cinter.ifserver.maintenance.graphviz_wasm_install import _package_manifest

    (tmp_path / "package.json").write_text(
        json.dumps({"name": "@viz-js/viz", "version": "3.30.0", "main": "./dist/viz.js"}), encoding="utf-8"
    )
    (tmp_path / "some-other.js").write_text("export {};", encoding="utf-8")
    with pytest.raises(RuntimeError, match="declared entry point is missing"):
        _package_manifest(tmp_path)
