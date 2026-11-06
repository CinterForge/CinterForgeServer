#!/usr/bin/env python3
"""Backfill missing Blockify recipe metadata without regenerating any asset.

This utility intentionally edits manifest.json only. It never invokes Blockify,
thumbnail generation, MCAddon generation, or any other asset pipeline stage.

Use --preflight to report what would change. Use --write to add only missing
runtime_recipe/runtime_recipe_fingerprint fields to complete block representations.
Existing non-empty recipe metadata is never overwritten.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cinter.io.HopeFileIO import cinterforgeBuildsRootPath

BLOCKIFY_RUNTIME_RECIPE = "bedrock16-batched-static-humanoid-presentation-v11"
BLOCKIFY_RUNTIME_RECIPE_FINGERPRINT = hashlib.sha256(
    BLOCKIFY_RUNTIME_RECIPE.encode("utf-8")
).hexdigest()


def project_root() -> Path:
    return Path(__file__).resolve().parents[5]


def default_assets_root() -> Path:
    override = os.environ.get("CINTERFORGE_ASSETS_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return cinterforgeBuildsRootPath(project_root() / "CinterForge") / "InteractiveFiction" / "Assets"


def declared_files(representation: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in ("model", "thumbnail", "edits", "minecraft"):
        value = str(representation.get(key) or "").strip()
        if value:
            paths.append(value)
    for value in representation.get("files") or []:
        value = str(value or "").strip()
        if value:
            paths.append(value)
    return list(dict.fromkeys(paths))


def representation_is_complete(asset_folder: Path, representation: dict[str, Any]) -> tuple[bool, list[str]]:
    paths = declared_files(representation)
    if not paths:
        return False, ["<no declared files>"]

    missing: list[str] = []
    root = asset_folder.resolve()
    for relative_path in paths:
        candidate = (root / relative_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            missing.append(f"<outside asset folder>:{relative_path}")
            continue
        if not candidate.is_file():
            missing.append(relative_path)
    return not missing, missing


def inspect_manifest(manifest_path: Path) -> dict[str, Any]:
    asset_folder = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    representations = manifest.get("representations")
    if not isinstance(representations, dict):
        return {"manifest": manifest, "changes": [], "skipped": []}

    changes: list[str] = []
    skipped: list[str] = []
    for key, representation in representations.items():
        if not str(key).startswith("block_") or not isinstance(representation, dict):
            continue

        recipe = str(representation.get("runtime_recipe") or "").strip()
        fingerprint = str(representation.get("runtime_recipe_fingerprint") or "").strip()
        if recipe or fingerprint:
            # Never rewrite existing provenance. A stale recipe must remain visible
            # to normal Blockify preflight rather than being silently relabeled.
            skipped.append(f"{key}:metadata-present")
            continue

        complete, missing = representation_is_complete(asset_folder, representation)
        if not complete:
            skipped.append(f"{key}:incomplete:{','.join(missing)}")
            continue

        representation["runtime_recipe"] = BLOCKIFY_RUNTIME_RECIPE
        representation["runtime_recipe_fingerprint"] = BLOCKIFY_RUNTIME_RECIPE_FINGERPRINT
        changes.append(str(key))

    return {"manifest": manifest, "changes": changes, "skipped": skipped}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Backfill missing v11 Blockify recipe metadata in complete asset manifests only."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true", help="Report changes without writing files.")
    mode.add_argument("--write", action="store_true", help="Write only missing recipe metadata.")
    parser.add_argument(
        "--assets-root",
        type=Path,
        default=default_assets_root(),
        help="Assets root (defaults to Builds/InteractiveFiction/Assets or CINTERFORGE_ASSETS_ROOT).",
    )
    args = parser.parse_args()

    assets_root = args.assets_root.expanduser().resolve()
    if not assets_root.is_dir():
        raise SystemExit(f"Assets root does not exist: {assets_root}")

    manifests = sorted(assets_root.rglob("manifest.json"), key=lambda path: str(path).casefold())
    candidates = 0
    written = 0
    unchanged = 0
    failures = 0

    for manifest_path in manifests:
        try:
            result = inspect_manifest(manifest_path)
            changes = result["changes"]
            if not changes:
                unchanged += 1
                continue

            candidates += 1
            relative = manifest_path.relative_to(assets_root)
            print(f"{'WRITE' if args.write else 'WOULD WRITE'} · {relative} · {','.join(changes)}")
            if args.write:
                # Preserve all existing manifest content and formatting convention;
                # only the two missing provenance fields above have been added.
                manifest_path.write_text(
                    json.dumps(result["manifest"], indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                written += 1
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            failures += 1
            print(f"ERROR · {manifest_path} · {type(error).__name__}: {error}")

    action = "written" if args.write else "would_write"
    print(
        f"SUMMARY · manifests={len(manifests)} · candidates={candidates} · "
        f"{action}={written if args.write else candidates} · unchanged={unchanged} · failures={failures}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
