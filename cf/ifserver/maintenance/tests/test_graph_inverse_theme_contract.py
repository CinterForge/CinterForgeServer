from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_graph_canvas_follows_ui_theme_without_generic_fill_inversion():
    source = (ROOT / "Runtime/Engine/Map/CIFMapRuntime.js").read_text()
    assert "CIFGraph.applyLogicalGraphTheme(graphSvg, darkUi);" in source
    assert "CIFGraph.normalizeEmbeddedSvgPresentation(graphSvg, darkUi);" in source
    theme_block = source[source.index("static applyUiTheme()") : source.index("static toggleUiTheme()") ]
    assert "applyInlineSvgTheme(graphSvg, darkUi);" not in theme_block
    assert "const graphDark = !darkUi;" not in theme_block


def test_graph_cells_contrast_canvas_and_text_follows_ui_mode():
    source = (ROOT / "Runtime/Engine/Graph/CIFGraph.js").read_text()
    block = source[source.index("static applyLogicalGraphTheme") : source.index("static normalizeEmbeddedSvgPresentation") ]
    assert "cell.setAttribute('fill', dark ? '#ffffff' : '#000000');" in block
    assert "text.setAttribute('fill', dark ? '#000000' : '#ffffff');" in block
    assert "const hasLiveRoomPresentation = !!node.dataset.mapState;" in block
    assert "background-color', dark ? '#000000' : '#ffffff'" in block


