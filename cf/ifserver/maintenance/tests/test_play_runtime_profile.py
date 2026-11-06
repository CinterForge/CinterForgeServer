from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
REPO=ROOT.parents[2]





def test_pack_builder_excludes_test_scene_from_pack_runtime():
    builder=(REPO/'CinterForgeServer/cinter/build_cinterforge/interactiveFiction/build_if_packs.py').read_text(encoding='utf-8')
    assert "Worlds/regression_world.gltf" not in builder
    assert "'Runtime'" in builder or 'Runtime/' in builder
