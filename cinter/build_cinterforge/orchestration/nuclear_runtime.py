#!/usr/bin/env python3
"""Reset only explicitly disposable CinterForge runtime trees.

The sibling Steam user-data folders are deliberately never resolved or traversed.
This is a runtime reset, not a source/build-tool or user-data cleanup.
"""

import argparse
import os
from pathlib import Path
import shutil
import sys


DISPOSABLE_DIRECTORIES = (
    "Assistants",
    "DLC",
    "Templates",
    "CraftMaster",
    "InteractiveFiction",
    "Progress",
    "Cache",
    "Temp",
    "websites",
)
DISPOSABLE_FILES = ("ServerSettings.json",)
PROTECTED_DIRECTORIES = ("Models", "Registry", "Cards")


def reset_runtime(root: Path, *, registry_only: bool, confirmed: bool, dry_run: bool = False) -> None:
    if not root.is_absolute() or root.is_symlink():
        raise RuntimeError(f"Runtime root must be an absolute, non-symlink path: {root}")

    # Do not allow an arbitrary filesystem location to become a deletion root.
    if root.name not in {"Builds", "CinterForge"}:
        raise RuntimeError(f"Unexpected runtime root name: {root}")

    if root.name == "CinterForge" and not (root / "CinterForge.app").exists() and not (root / "CinterForge.exe").exists():
        raise RuntimeError(f"Production root does not contain a CinterForge application: {root}")

    # The OUTER Steam product root owns permanent Cards/CraftMaster/IF/Models.
    # Nuclear is only permitted on the INNER CinterForge runtime directory.
    if root.name == "CinterForge" and any(
        (root / category).exists()
        for category in ("Cards", "CraftMaster", "InteractiveFiction", "Models")
    ) and not (root / "DLC").exists():
        raise RuntimeError(
            "Refusing to reset a possible OUTER Steam product root. "
            "Pass the inner CinterForge runtime directory, never the parent "
            "containing persistent user data."
        )

    if registry_only and not confirmed:
        raise RuntimeError("Registry deletion requires --confirm-registry-delete")

    # A fresh machine may have no Builds directory yet. A reset of an absent
    # runtime is already complete; ordinary setup will create what it needs.
    if not root.exists() and not registry_only and root.name == "Builds":
        print(f"[nuclear] Runtime does not exist yet: {root}; nothing to remove.", flush=True)
        return
    if not root.is_dir():
        raise RuntimeError(f"Runtime root is not a directory: {root}")

    # DLC/Models mixes UI-installed weights with generated Pack payloads and
    # build reports. Until a manifest-driven, verified migration is available,
    # never destroy a nonempty model tree. This check precedes ALL deletion.
    if not registry_only:
        legacy_models = root / "DLC" / "Models"
        if legacy_models.is_symlink():
            raise RuntimeError(f"Refusing to inspect a symlinked model root: {legacy_models}")
        if legacy_models.is_dir() and any(legacy_models.iterdir()):
            if dry_run:
                print(
                    f"[nuclear] DRY RUN: model migration required before cleanup: {legacy_models}",
                    flush=True,
                )
            else:
                raise RuntimeError(
                    "Refusing nuclear cleanup: DLC/Models contains data that has "
                    "not been migrated to persistent user Models storage. "
                    f"Source: {legacy_models}. Run --dryrun and send diagnostics."
                )

    names = ("Registry",) if registry_only else DISPOSABLE_DIRECTORIES + DISPOSABLE_FILES
    for name in names:
        if not registry_only and name in PROTECTED_DIRECTORIES:
            raise RuntimeError(f"Protected path cannot be deleted: {name}")
        target = root / name
        if target.is_symlink():
            raise RuntimeError(f"Refusing to delete a symlink: {target}")

    # Validate the entire allowlist before deleting any entry.
    for name in names:
        target = root / name
        if not target.exists():
            continue
        if dry_run:
            print(f"[nuclear] DRY RUN: would remove {target}", flush=True)
            continue
        print(f"[nuclear] Removing {target}", flush=True)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.is_file():
            target.unlink()
        else:
            raise RuntimeError(f"Unsupported runtime entry: {target}")
    print("[nuclear] Dry run complete; nothing was deleted." if dry_run else "[nuclear] Cleanup complete; run ordinary setup to reinstall runtime assets.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", required=True, type=Path)
    parser.add_argument("--registry-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm-registry-delete", action="store_true")
    args = parser.parse_args()
    try:
        reset_runtime(
            args.runtime_root,
            registry_only=args.registry_only,
            confirmed=args.confirm_registry_delete,
            dry_run=args.dry_run,
        )
    except (RuntimeError, OSError) as exc:
        print(f"[nuclear] ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
