from pathlib import Path


def test_http_runtime_assets_use_staged_svg_boundary_not_removed_ui_endpoint():
    source = (Path(__file__).resolve().parents[3] / "Runtime" / "Engine" / "Play" / "CIFRuntime.js").read_text(encoding="utf-8")
    start = source.index("    static runtimeAssetUrl(name) {")
    end = source.index("    static async authoringFetch", start)
    block = source[start:end]

    assert "presentationAssetUrl(`SVG/${relativeName}`)" in block
    assert "`${base}/ui/${relativeName}`" not in block
