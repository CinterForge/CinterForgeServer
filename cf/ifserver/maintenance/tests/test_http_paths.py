from pathlib import Path

from cinter.ifserver.engine.http_paths import resolve_ifplayer_http_path


def test_publication_paths_and_story_root_aliases(tmp_path):
    svg = tmp_path / "SVG"
    svg.mkdir()
    (svg / "ifplayer.html").write_text("viewer", encoding="utf-8")
    (svg / "map_shell.json").write_text("{}", encoding="utf-8")
    (svg / "terrain.json").write_text("{}", encoding="utf-8")
    story = svg / "stories" / "cca"
    story.mkdir(parents=True)
    (story / "logical_graph.json").write_text("{}", encoding="utf-8")

    assert resolve_ifplayer_http_path("/SVG/ifplayer.html", tmp_path) == svg / "ifplayer.html"
    assert resolve_ifplayer_http_path("/map_shell.json", tmp_path) == svg / "map_shell.json"
    assert resolve_ifplayer_http_path("/terrain.json?t=1", tmp_path) == svg / "terrain.json"
    assert resolve_ifplayer_http_path("/SVG/stories/cca/logical_graph.json", tmp_path) == story / "logical_graph.json"


def test_publication_resolver_rejects_traversal(tmp_path):
    (tmp_path / "SVG").mkdir()
    assert resolve_ifplayer_http_path("/../../etc/passwd", tmp_path) is None


def test_staged_publication_owns_assets_rpg_and_codeoss_before_source_fallbacks(tmp_path):
    files = {
        "Assets/Animated/Default/DefaultCharacter.glb": b"character",
        "rpg/lib/HavokPhysics_umd.js": b"havok",
        "codeoss/out/vs/code/browser/workbench/workbench.html": b"workbench",
    }
    for rel, data in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for rel in files:
        assert resolve_ifplayer_http_path("/" + rel, tmp_path) == tmp_path / rel
