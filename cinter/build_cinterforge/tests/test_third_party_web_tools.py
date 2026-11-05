from __future__ import annotations

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from cinter.build_cinterforge.runtime import third_party_web_tools as tools
def _make_blockbench(repo: Path) -> None:
    root = repo / "Builds" / "InteractiveFiction" / "Blockbench"
    web = root / "Web"
    (web / "dist").mkdir(parents=True)
    (web / "cinterforge").mkdir(parents=True)
    (web / "index.html").write_text("<html></html>\n", encoding="utf-8")
    (web / "dist" / "bundle.js").write_text("bundle\n", encoding="utf-8")
    (web / "cinterforge" / "cinterforge_bridge.js").write_text("bridge\n", encoding="utf-8")
    (web / "LICENSE.MD").write_text("license\n", encoding="utf-8")
    (root / "blockbench.json").write_text(json.dumps({"commit": "abc", "version": "5.test"}), encoding="utf-8")



def _make_codeoss(repo: Path) -> None:
    root = repo / "Builds" / "InteractiveFiction" / "CodeOSS"
    web = root / "Web"
    workbench = web / "out" / "vs" / "code" / "browser" / "workbench"
    workbench.mkdir(parents=True)
    workbench.joinpath("workbench.html").write_text("<html></html>\n", encoding="utf-8")
    (web / "resources").mkdir()
    (web / "LICENSE.txt").write_text("MIT\n", encoding="utf-8")
    (web / "ThirdPartyNotices.txt").write_text("notices\n", encoding="utf-8")
    (web / "product.json").write_text("{}\n", encoding="utf-8")
    for rel in (
        "node_modules/vscode-textmate/release/main.js",
        "node_modules/vscode-oniguruma/release/main.js",
        "node_modules/vscode-oniguruma/release/onig.wasm",
    ):
        target = web / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"runtime\n")
    (root / "codeoss.json").write_text(json.dumps({"commit": "def", "version": "1.test"}), encoding="utf-8")


def _make_bocfel_wasm(repo: Path) -> None:
    root = repo / "Builds" / "InteractiveFiction" / "Bocfel"
    web = root / "Web"
    web.mkdir(parents=True)
    for name in ("asyncglk.js", "bocfel.js", "bocfel.wasm", "LICENSE", "NOTICE"):
        (web / name).write_bytes((name + "\n").encode())
    (root / "bocfel_wasm.json").write_text(json.dumps({"commit": "ghi", "version": "wasm"}), encoding="utf-8")


def _make_graphviz_wasm(repo: Path) -> None:
    root = repo / "Builds" / "InteractiveFiction" / "GraphViz"
    web = root / "Web"
    web.mkdir(parents=True)
    (web / "package.json").write_text(json.dumps({"name": "@viz-js/viz", "version": "3.test"}), encoding="utf-8")
    (web / "viz-js.js").write_text("runtime\n", encoding="utf-8")
    (root / "graphviz_wasm.json").write_text(json.dumps({"commit": "jkl", "version": "3.test"}), encoding="utf-8")


def test_archive_contains_runtime_not_source_or_node_modules(tmp_path):
    repo = tmp_path / "producer"
    _make_blockbench(repo)
    _make_codeoss(repo)
    _make_bocfel_wasm(repo)
    _make_graphviz_wasm(repo)
    source = repo / "Builds" / "InteractiveFiction" / "Blockbench" / "Source"
    (source / "node_modules" / "x").mkdir(parents=True)
    (source / "node_modules" / "x" / "junk.js").write_text("junk", encoding="utf-8")
    archive = tmp_path / tools.archive_name("Blockbench")

    result = tools.prepare_tool_archive(repo, "Blockbench", archive)

    import zipfile
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
    assert "Blockbench/Web/index.html" in names
    assert "Blockbench/Web/LICENSE.MD" in names
    assert "Blockbench/blockbench.json" in names
    assert not any("Source/" in name for name in names)
    assert not any(name.startswith("Blockbench/Source/") or name.startswith("CodeOSS/Source/") or name.startswith("Bocfel/Source/") or name.startswith("GraphViz/Source/") for name in names)
    assert result["tools"]["Blockbench"]["upstream_commit"] == "abc"


def test_consumer_install_preserves_local_source_and_installs_web(tmp_path):
    producer = tmp_path / "producer"
    consumer = tmp_path / "consumer"
    _make_blockbench(producer)
    _make_codeoss(producer)
    _make_bocfel_wasm(producer)
    _make_graphviz_wasm(producer)
    archive_dir = tmp_path / "archives"
    tools.prepare_archives(producer, archive_dir)

    local_source = consumer / "Builds" / "InteractiveFiction" / "Blockbench" / "Source"
    local_source.mkdir(parents=True)
    (local_source / "keep.txt").write_text("maintainer checkout", encoding="utf-8")
    tools.install_archives(consumer, archive_dir)

    assert (consumer / "Builds" / "InteractiveFiction" / "Blockbench" / "Web" / "index.html").is_file()
    assert (consumer / "Builds" / "InteractiveFiction" / "Blockbench" / "blockbench.json").is_file()
    assert (consumer / "Builds" / "InteractiveFiction" / "Bocfel" / "Web" / "bocfel.wasm").is_file()
    assert (consumer / "Builds" / "InteractiveFiction" / "Bocfel" / "Web" / "NOTICE").is_file()
    assert (consumer / "Builds" / "InteractiveFiction" / "GraphViz" / "Web" / "package.json").is_file()
    assert (consumer / "Builds" / "InteractiveFiction" / "GraphViz" / "Web" / "viz-js.js").is_file()
    assert (local_source / "keep.txt").read_text(encoding="utf-8") == "maintainer checkout"
