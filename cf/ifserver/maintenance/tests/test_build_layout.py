from pathlib import Path
from cinter.ifserver.engine import build_layout as layout

def test_interactive_fiction_generated_layout_is_product_owned(tmp_path):
    root = tmp_path / "Builds" / "InteractiveFiction"
    assert layout.blockbench_root(tmp_path) == root / "Blockbench"
    assert layout.codeoss_root(tmp_path) == root / "CodeOSS"
    assert layout.graphviz_root(tmp_path) == root / "GraphViz"
    assert layout.bocfel_root(tmp_path) == root / "Bocfel"
    assert layout.collaboration_root(tmp_path) == root / "Collaboration"
    assert layout.if_intermediates_root(tmp_path) == root / "Intermediates"
    assert layout.if_tools_root(tmp_path) == root / "Tools"
    assert layout.if_engine_root(tmp_path) == root / "Runtime" / "Engine"
    assert layout.if_packs_root(tmp_path) == root / "Intermediates" / "Packs"
    assert layout.if_runtime_root(tmp_path) == root / "Runtime"

def test_craftmaster_server_has_separate_product_owner(tmp_path):
    assert layout.craftmaster_server_root(tmp_path) == tmp_path / "Builds" / "CraftMaster" / "Server"
