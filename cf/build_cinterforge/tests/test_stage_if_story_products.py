from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path


def _load_stage_module(script: Path, staging: Path):
    """Provide only external runtime boundaries; exercise the real story stage."""
    repo = staging.parents[4]
    layout = types.ModuleType("cf.build_cinterforge.interactiveFiction.if_build_layout")
    layout.product_staging_root = lambda workspace: staging
    fileio = types.ModuleType("cf.io.CinterFileIO")
    fileio.cinterforgeBuildsRootPath = lambda workspace: Path(workspace) / "Builds"
    world = types.ModuleType("cf.ifserver.data.world_data")
    world.normalize_with_authored = lambda payload, write_canonical=False: {"normalized": payload}
    projects = types.ModuleType("cf.ifserver.data.project_paths")
    projects.project_root_for_story_id = lambda sid: repo / "Builds/InteractiveFiction/Projects" / sid
    assets = types.ModuleType("cf.ifserver.assets.asset_management")
    assets.public_asset_base_url = lambda: "https://cinterforge.ucreg.io/Assets"
    assets.terrain_world_payload = lambda *args: []
    modules = {
        "cf": types.ModuleType("cf"),
        "cf.io": types.ModuleType("cf.io"),
        "cf.io.CinterFileIO": fileio,
        "cf.build_cinterforge": types.ModuleType("cf.build_cinterforge"),
        "cf.build_cinterforge.interactiveFiction": types.ModuleType("cf.build_cinterforge.interactiveFiction"),
        "cf.build_cinterforge.interactiveFiction.if_build_layout": layout,
        "cf.ifserver": types.ModuleType("cf.ifserver"),
        "cf.ifserver.data": types.ModuleType("cf.ifserver.data"),
        "cf.ifserver.data.world_data": world,
        "cf.ifserver.data.project_paths": projects,
        "cf.ifserver.assets": types.ModuleType("cf.ifserver.assets"),
        "cf.ifserver.assets.asset_management": assets,
    }
    old = {name: sys.modules.get(name) for name in modules}
    sys.modules.update(modules)
    try:
        spec = importlib.util.spec_from_file_location("stage_if_story_products_under_test", script)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module, old, modules
    except Exception:
        for name, previous in old.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
        raise


def test_world_data_is_generated_from_canonical_graph_not_removed_world_json():
    script = Path(__file__).resolve().parents[1] / "interactiveFiction/stage_if_story_products.py"
    source = script.read_text(encoding="utf-8")
    assert "for name in ('canonical_graph.json','dungeon_map.json')" in source
    assert "graph/'world.json'" not in source

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        staging = repo / "Builds" / "InteractiveFiction" / "Intermediates" / "ProductStaging" / "Interactive Fiction Starter Pack"
        ifp = repo / "CinterForgeWebApp" / "static" / "Code" / "IFPlayer"
        for name in ("Engine", "Runtime", "Style", "Media", "Authoring", "Server"):
            (ifp / name).mkdir(parents=True, exist_ok=True)
        (ifp / "ifplayer.html").write_text("player", encoding="utf-8")
        (ifp / "ifeditor.html").write_text("editor", encoding="utf-8")
        (repo / "CinterForgeServer" / "cf" / "ifserver" / "data").mkdir(parents=True, exist_ok=True)
        (repo / "CinterForgeServer" / "cf" / "ifserver" / "data" / "story_registry.json").write_text(
            json.dumps({"stories": [{"story_id": "STORY-Test", "alias": "test", "title": "Test"}]}), encoding="utf-8"
        )
        settings = ifp / "Runtime" / "Engine" / "settings"
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "ifplayer_settings.json").write_text("{}", encoding="utf-8")
        graph = staging / "Graphs" / "STORY-Test"
        (graph / "SVG").mkdir(parents=True, exist_ok=True)
        (graph / "canonical_graph.json").write_text(json.dumps({"rooms": [{"id": "start"}]}), encoding="utf-8")
        (graph / "dungeon_map.json").write_text('{}\n', encoding='utf-8')
        (graph / "dungeon_map.gltf").write_text('{}\n', encoding='utf-8')
        (graph / "SVG" / "ifplayer_panels.json").write_text("{}\n", encoding="utf-8")
        (graph / "SVG" / "ifplayer.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><g class="edge"><path d="M0 0L1 1"/></g></svg>\n', encoding='utf-8')
        story_src = staging / "Stories" / "STORY-Test"
        story_src.mkdir(parents=True, exist_ok=True)
        (story_src / "test.z5").write_bytes(b"\x05fixture")
        default = repo / "Builds" / "InteractiveFiction" / "Assets" / "Animated" / "Default"
        default.mkdir(parents=True, exist_ok=True)
        (default / "DefaultCharacter.glb").write_bytes(b"glb")
        unified = staging / "UnifiedScene"
        unified.mkdir(parents=True, exist_ok=True)
        (unified / "unified_scene.json").write_text("{}\n", encoding="utf-8")

        module, old, modules = _load_stage_module(script, staging)
        try:
            result = module.stage(repo)
        finally:
            for name, previous in old.items():
                if previous is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = previous
        assert result["stories"] == 1
        payload = json.loads((repo / "Builds" / "InteractiveFiction" / "Projects" / "STORY-Test" / "Story" / "world_data.json").read_text(encoding="utf-8"))
        assert payload == {"ok": True, "world_data": {"normalized": {"rooms": [{"id": "start"}]}}}

def test_generated_bootstrap_uses_packaged_zmachine_dist_in_place():
    script = Path(__file__).resolve().parents[1] / "interactiveFiction/stage_if_story_products.py"
    source = script.read_text(encoding="utf-8")
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/dist/';" in source
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/';" not in source

