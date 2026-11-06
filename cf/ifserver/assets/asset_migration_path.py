"""Resolve the AssetMigration catalog from the authoritative IFPlayer website.

The CSV is a browser-source asset, not part of cinter/ifplayer Python code.
"""
from __future__ import annotations

import os
from pathlib import Path


def asset_migration_csv() -> Path:
    from cinter.ifserver.assets.asset_management import project_root

    relative = Path("Code/IFPlayer/Media/content-packs/assets/AssetMigration.csv")
    repository = project_root()
    storage = os.environ.get("CINTERFORGE_STORAGE_ROOT", "").strip()
    candidates = []
    if storage:
        candidates.append(Path(storage).expanduser() / "CinterForge/websites/dev" / relative)
    candidates.append(repository / "Builds/CinterForge/websites/dev" / relative)
    candidates.append(repository / "CinterForgeWebApp/static" / relative)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        "IFPlayer AssetMigration.csv missing from authoritative website: "
        + "; ".join(str(candidate) for candidate in candidates)
    )
