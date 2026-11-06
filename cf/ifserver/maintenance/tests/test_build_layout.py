"""All IF build products resolve under the sibling Builds directory."""
from pathlib import Path
from cf.ifserver.engine import build_layout as layout


def _workspace(tmp_path: Path) -> Path:
    """Represent a real source workspace without creating generated state in repo."""
    server = tmp_path / 'CinterForgeServer'
    (server / 'cf/io').mkdir(parents=True)
    (server / 'cf/io/CinterIO.py').write_text('# canonical source marker\n')
    (server / 'CinterCore.py').write_text('# canonical source marker\n')
    return tmp_path


def test_interactive_fiction_generated_layout_is_product_owned(tmp_path):
    workspace = _workspace(tmp_path)
    root = workspace / 'Builds' / 'InteractiveFiction'
    assert layout.blockbench_root(workspace) == root / 'Blockbench'
    assert layout.codeoss_root(workspace) == root / 'CodeOSS'
    assert layout.graphviz_root(workspace) == root / 'GraphViz'
    assert layout.bocfel_root(workspace) == root / 'Bocfel'
    assert layout.collaboration_root(workspace) == root / 'Collaboration'
    assert layout.if_intermediates_root(workspace) == root / 'Intermediates'
    assert layout.if_tools_root(workspace) == root / 'Tools'
    assert layout.if_engine_root(workspace) == root / 'Runtime' / 'Engine'
    assert layout.if_projects_root(workspace) == root / 'Projects'
    assert layout.if_runtime_root(workspace) == root / 'Runtime'


def test_craftmaster_server_has_separate_product_owner(tmp_path):
    workspace = _workspace(tmp_path)
    assert layout.craftmaster_server_root(workspace) == workspace / 'Builds' / 'CraftMaster' / 'Server'
