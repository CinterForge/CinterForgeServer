#!/usr/bin/env python3
"""Authoritative generated-build layout for CinterForge Interactive Fiction."""
from __future__ import annotations

import sys
from pathlib import Path

# Import the canonical external Builds resolver from the CinterForge server.
_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cf.io.CinterIO import cinterforgeBuildsRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
from pathlib import Path

STARTER_PACK_NAME = "Interactive Fiction Starter Pack"

def if_root(repo_root: Path) -> Path:
    return cinterforgeBuildsRootPath(repo_root) / "InteractiveFiction"

def assets_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "Assets"

def intermediates_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "Intermediates"

def product_staging_root(repo_root: Path) -> Path:
    return intermediates_root(repo_root) / "ProductStaging" / STARTER_PACK_NAME

def pack_build_root(repo_root: Path) -> Path:
    """Disposable scratch used while assembling project-owned Packs."""
    return intermediates_root(repo_root) / "PackBuild"

def starter_pack_root(repo_root: Path) -> Path:
    return intermediates_root(repo_root) / STARTER_PACK_NAME

def engine_root(repo_root: Path) -> Path:
    return starter_pack_root(repo_root) / "Runtime" / "Engine"

def projects_root(repo_root: Path) -> Path:
    from cf.ifserver.data.project_paths import configured_build_project, configured_projects_root
    selected = configured_build_project()
    return selected.parent if selected is not None else (configured_projects_root() or if_root(repo_root) / "Projects")

def story_play_root(repo_root: Path, story_id: str) -> Path:
    """Return the built, runnable Pack owned by one STORY project."""
    from cf.ifserver.data.project_paths import project_game_root
    return project_game_root(projects_root(repo_root) / story_id)

def runtime_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "Runtime"

def tool_bundles_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "ToolBundles"

def tools_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "Tools"

def collaboration_root(repo_root: Path) -> Path:
    return if_root(repo_root) / "Collaboration"
