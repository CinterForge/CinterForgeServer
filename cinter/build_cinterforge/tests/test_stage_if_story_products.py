from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path


def _load_stage_module(script: Path, staging: Path):
    layout = types.ModuleType("cinter.build_cinterforge.if_build_layout")
    layout.product_staging_root = lambda repo: staging
    libs = types.ModuleType("cinter.build_cinterforge.if_client_libs")
    libs.copy_runtime = lambda repo, dst: dst.mkdir(parents=True, exist_ok=True)
    world = types.ModuleType("cinter.ifplayer.Server.data.world_data")
    world.normalize_with_authored = lambda payload, write_canonical=False: {"normalized": payload}
    modules = {
        "cinter": types.ModuleType("cinter"),
        "cinter.build_cinterforge": types.ModuleType("cinter.build_cinterforge"),
        "cinter.build_cinterforge.if_build_layout": layout,
        "cinter.ifplayer": types.ModuleType("cinter.ifplayer"),
        "cinter.ifplayer.Server": types.ModuleType("cinter.ifplayer.Server"),
        "cinter.ifplayer.Server.data": types.ModuleType("cinter.ifplayer.Server.data"),
        "cinter.ifplayer.Server.data.world_data": world,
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
    script = Path(__file__).resolve().with_name("interactiveFiction/stage_if_story_products.py")
    source = script.read_text(encoding="utf-8")
    assert "graph / 'canonical_graph.json'" in source
    assert "graph / 'world.json'" not in source

    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        staging = repo / "Builds" / "InteractiveFiction" / "Intermediates" / "ProductStaging" / "Interactive Fiction Starter Pack"
        ifp = repo / "CinterForgeServer" / "cinter" / "ifplayer"
        for name in ("Engine", "Runtime", "Style", "Media", "Authoring", "Server"):
            (ifp / name).mkdir(parents=True, exist_ok=True)
        (ifp / "ifplayer.html").write_text("player", encoding="utf-8")
        (ifp / "ifeditor.html").write_text("editor", encoding="utf-8")
        (ifp / "Server" / "data").mkdir(parents=True, exist_ok=True)
        (ifp / "Server" / "data" / "story_registry.json").write_text(
            json.dumps({"stories": [{"story_id": "STORY-Test", "alias": "test", "title": "Test"}]}), encoding="utf-8"
        )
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
        payload = json.loads((staging / "Products" / "STORY-Test" / "Story" / "world_data.json").read_text(encoding="utf-8"))
        assert payload == {"ok": True, "world_data": {"normalized": {"rooms": [{"id": "start"}]}}}

def test_generated_bootstrap_uses_packaged_zmachine_dist_in_place():
    script = Path(__file__).resolve().with_name("interactiveFiction/stage_if_story_products.py")
    source = script.read_text(encoding="utf-8")
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/dist/';" in source
    assert "window.CINTERFORGE_IF_ZMACHINE_BASE_URL = './Runtime/Libs/ZMachine/';" not in source

