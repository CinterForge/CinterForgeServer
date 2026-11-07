"""Resolve the Converter-owned editable content Pack spreadsheet.

AssetMigration.csv is project data at <workspace>/Builds/Assets/ContentPacks,
not website/browser source, an intermediate, or a test fixture.
"""
from __future__ import annotations

from pathlib import Path

from cf.io.CinterIO import cinterforgeContentPacksRootPath


def content_packs_root() -> Path:
    """Resolve the authored Pack project root without creating it."""
    return cinterforgeContentPacksRootPath().resolve()


def asset_migration_csv() -> Path:
    """Require the authoritative CSV; do not silently fall back to a stale copy."""
    path = content_packs_root() / "assets" / "AssetMigration.csv"
    if not path.is_file():
        raise FileNotFoundError(
            f"Converter Pack spreadsheet missing: {path}. "
            "Import the project data to Builds/Assets/ContentPacks first."
        )
    return path


def generate_asset_gallery() -> dict:
    """Delegate static gallery generation to the authoritative Converter CLI."""
    import json
    import subprocess
    import sys
    from cf.io.CinterIO import cinterforgeBuildsRootPath, cinterforgeSiblingRepoPath

    builds = cinterforgeBuildsRootPath().resolve()
    generator = cinterforgeSiblingRepoPath("CinterForgeConverter") / "api" / "asset_gallery.py"
    if not generator.is_file():
        raise FileNotFoundError(f"Converter Asset Gallery generator is missing: {generator}")
    result = subprocess.run(
        [sys.executable, str(generator), "--builds", str(builds)],
        text=True, capture_output=True, timeout=120, check=False,
    )
    if result.returncode:
        raise RuntimeError(
            "Converter Asset Gallery failed: " + (result.stderr or result.stdout).strip()[:2000]
        )
    return json.loads(result.stdout)
