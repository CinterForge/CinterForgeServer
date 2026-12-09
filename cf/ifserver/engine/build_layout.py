"""Authoritative generated-build layout for CinterForge Interactive Fiction.

All IF maintainer outputs live below Builds/InteractiveFiction.  Runtime code
must consume finished product/pack artifacts, not maintainer Source trees.
"""
from __future__ import annotations
import sys
from pathlib import Path

# Support direct invocation without depending on the caller's PYTHONPATH.
_CINTERFORGE_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTERFORGE_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTERFORGE_SERVER_ROOT))


def builds_root(repo_root: Path) -> Path:
    """Resolve generated products through lightweight central CinterIO (no runtime imports)."""
    from cf.io.CinterIO import cinterforgeBuildsRootPath

    return cinterforgeBuildsRootPath(repo_root)

def interactive_fiction_root(repo_root: Path) -> Path:
    return builds_root(repo_root) / "InteractiveFiction"


def if_tool_root(repo_root: Path, name: str) -> Path:
    if not name or Path(name).name != name:
        raise ValueError(f"invalid Interactive Fiction tool name: {name!r}")
    return interactive_fiction_root(repo_root) / name


def blockbench_root(repo_root: Path) -> Path:
    return if_tool_root(repo_root, "Blockbench")


def codeoss_root(repo_root: Path) -> Path:
    # Terminal owns the maintained CinterForgeCode fork at CodeOSS. The
    # historical IFPlayer browser adapter has different source and extensions.
    return if_tool_root(repo_root, "IFPlayerCodeOSS")


def graphviz_root(repo_root: Path) -> Path:
    return if_tool_root(repo_root, "GraphViz")


def bocfel_root(repo_root: Path) -> Path:
    return if_tool_root(repo_root, "Bocfel")


def collaboration_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "Collaboration"


def if_intermediates_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "Intermediates"


def if_tools_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "Tools"


def if_tool_bundles_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "ToolBundles"


def if_maintainer_tools_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "MaintainerTools"


def if_engine_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "Runtime" / "Engine"


def if_projects_root(repo_root: Path) -> Path:
    from cf.ifserver.data.project_paths import configured_build_project, configured_projects_root
    selected = configured_build_project()
    return selected.parent if selected is not None else (configured_projects_root() or interactive_fiction_root(repo_root) / "Projects")

def if_story_play_root(repo_root: Path, story_id: str) -> Path:
    from cf.ifserver.data.project_paths import project_game_root
    return project_game_root(if_projects_root(repo_root) / story_id)


def if_runtime_root(repo_root: Path) -> Path:
    return interactive_fiction_root(repo_root) / "Runtime"


def craftmaster_server_root(repo_root: Path) -> Path:
    return builds_root(repo_root) / "CraftMaster" / "Server"


def if_browser_code_root(repo_root: Path | None = None) -> Path:
    """IF authoring browser inputs owned by Server; generated copies live in Builds."""
    import os
    configured = os.environ.get("CINTERFORGE_IF_BROWSER_CODE_ROOT", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[1] / "resources" / "Code"
