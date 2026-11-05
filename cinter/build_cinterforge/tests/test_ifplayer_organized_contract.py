from pathlib import Path
import re

HERE=Path(__file__).resolve()
REPO=HERE.parents[3]
IFP=REPO/'CinterForgeServer/cinter/ifplayer'


def test_ifplayer_root_and_python_boundary():
    names={p.name for p in IFP.iterdir() if p.name not in {'.DS_Store','__pycache__'}}
    assert names == {'ifplayer.html','ifeditor.html','Engine','Runtime','Story','Style','Media','Authoring','Server'}
    assert not [p for p in IFP.rglob('*.py') if IFP/'Server' not in p.parents]


def test_player_entry_is_relative_and_serverless():
    text=(IFP/'ifplayer.html').read_text(encoding='utf-8')
    assert not re.search(r'(?:src|href)=["\']/[^"\']+', text)
    assert 'Authoring/' not in text


def test_editor_and_player_are_distinct_entries():
    player=(IFP/'ifplayer.html').read_text(encoding='utf-8')
    editor=(IFP/'ifeditor.html').read_text(encoding='utf-8')
    assert player != editor
    assert 'rpg-editor-tools' not in player
    assert 'rpg-editor-tools' in editor


def test_launchers_use_server_entry_and_accept_registry_titles():
    sh=(REPO/'Cinter').read_text(encoding='utf-8')
    ps=(REPO/'Cinter.ps1').read_text(encoding='utf-8')
    for text in (sh,ps):
        assert 'cinter.ifplayer.Server.engine.ifplayer' in text
        assert 'Unknown Interactive Fiction title' not in text


def test_update_data_stages_products_then_packs_without_obsolete_runtime_stage():
    pipeline=(HERE.parent/'orchestration/update_data_pipeline.py').read_text(encoding='utf-8')
    assert 'interactiveFiction/stage_if_story_products.py' in pipeline
    assert 'interactiveFiction/build_if_packs.py' in pipeline
    assert '--client-libs-only' not in pipeline


def test_pack_builder_is_play_closure_only():
    text=(HERE.parent/'interactiveFiction/build_if_packs.py').read_text(encoding='utf-8')
    assert "PLAY_DIRS=('Engine','Runtime','Story','Style','Media')" in text
    assert "forbidden=('ifeditor.html','Authoring','Server')" in text


def test_update_wrapper_and_blockbench_follow_server_reorganization():
    wrapper=(HERE.parent/'interactiveFiction/update_interactive_fiction.py').read_text(encoding='utf-8')
    assert 'cinter.ifplayer.Server.maintenance.update_data' in wrapper
    assert 'cinter.ifplayer.maintenance' not in wrapper
    blockbench=(IFP/'Server/install/blockbench_install.py').read_text(encoding='utf-8')
    assert 'parents[2] / "Authoring" / "blockbench" / "cinterforge_bridge.js"' in blockbench
    assert 'parent / "presentation" / "blockbench"' not in blockbench


def test_story_product_staging_publishes_player_world_gltf_contract():
    text=(HERE.parent/'interactiveFiction/stage_if_story_products.py').read_text(encoding='utf-8')
    assert "generated_world_gltf = graph / 'dungeon_map.gltf'" in text
    assert "story / 'world_gltf.gltf'" in text
    assert 'generated 3D world missing' in text


def test_pack_validation_requires_player_generated_artifacts():
    text=(HERE.parent/'interactiveFiction/build_if_packs.py').read_text(encoding='utf-8')
    assert "required_story_files=('world_gltf.gltf','canonical_graph.json','program.json')" in text
    assert 'Pack required Player artifacts missing' in text
