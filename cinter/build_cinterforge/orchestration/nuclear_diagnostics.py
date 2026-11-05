#!/usr/bin/env python3
"""Collect a bounded, read-only nuclear setup report for developer support."""

import argparse
import json
import os
from pathlib import Path
import platform
import re
import sys
from datetime import datetime, timezone
from zipfile import ZipFile, ZIP_DEFLATED


CHECK_DIRECTORIES = (
    "Assistants", "DLC", "Templates", "CraftMaster", "InteractiveFiction",
    "Progress", "Cache", "Temp", "websites", "Models", "Registry", "Cards",
)


def inspect_tree(root: Path, limit: int = 250000) -> dict:
    """Record names and sizes, without reading or including file contents."""
    result = {"exists": root.exists(), "symlink": root.is_symlink(), "entries": [], "truncated": False}
    if not root.is_dir() or root.is_symlink():
        return result
    count = 0
    total_bytes = 0
    for base, directories, filenames in os.walk(root, followlinks=False):
        directories.sort()
        filenames.sort()
        for name in directories + filenames:
            count += 1
            if count > limit:
                result["truncated"] = True
                result["total_bytes_scanned"] = total_bytes
                return result
            path = Path(base) / name
            relative = path.relative_to(root).as_posix()
            try:
                info = path.lstat()
                if path.is_file() and not path.is_symlink():
                    total_bytes += info.st_size
                result["entries"].append({
                    "path": relative,
                    "kind": "symlink" if path.is_symlink() else ("directory" if path.is_dir() else "file"),
                    "bytes": info.st_size if path.is_file() else None,
                })
            except OSError as exc:
                if path.is_file() and not path.is_symlink():
                    total_bytes += info.st_size
                result["entries"].append({"path": relative, "error": str(exc)})
    result["total_bytes_scanned"] = total_bytes
    return result



# Capture installation evidence, not model weights or arbitrary files. These
# catalogs are used by the model discovery/install code and are required to
# distinguish actual installations from generated model-pack staging.
MODEL_CATALOGS = (
    "cinterforge_dlcs.json",
    "generative_models.json",
)
DLC_INSTALL_RECORDS = (
    "Manifests/pack_dlc_manifest.json",
    "PlugIns/.cinterforge_installed_plugins.json",
)
MODEL_METADATA_NAMES = {"metadata.json", "license.json", ".cinterforge_source.json"}
MAX_CATALOG_BYTES = 4 * 1024 * 1024
MAX_METADATA_BYTES = 128 * 1024
MAX_METADATA_FILES = 2500
PRIVATE_KEY_PATTERN = re.compile(
    r"(token|secret|password|passwd|credential|api[_-]?key|authorization|cookie|private[_-]?key)",
    re.IGNORECASE,
)


def redact_json(value):
    """Keep structural installation records but never export credential fields."""
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if PRIVATE_KEY_PATTERN.search(str(key)) else redact_json(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_json(item) for item in value]
    if isinstance(value, str):
        # Strip token-bearing URL query strings even inside otherwise safe fields.
        return re.sub(
            r"(?i)([?&](?:token|access_token|api_key|key|signature|sig)=)[^&#\s]+",
            r"\1[REDACTED]",
            value,
        )
    return value


def model_installation_evidence(runtime: Path) -> tuple[dict, dict]:
    """Read only allowlisted JSON records; separately inventory ALL model paths."""
    model_root = runtime / "DLC" / "Models"
    evidence = {
        "source": str(model_root),
        "catalogs": {},
        "model_metadata": {},
        "errors": [],
        "notes": [
            "Evidence is diagnostic only; presence does not prove a model is installed.",
            "Model binaries, caches, reports and user content are never included.",
        ],
    }
    if model_root.is_symlink():
        evidence["errors"].append("Model root is a symlink; refusing traversal")
        return evidence, {"entries": [], "error": "symlinked model root"}
    if not model_root.is_dir():
        return evidence, {"exists": False, "entries": []}

    # This inventory has no global Builds limit, so it remains complete even
    # when the 250k-entry general diagnostic inventory is truncated.
    inventory = inspect_tree(model_root, limit=1000000)
    for name in MODEL_CATALOGS:
        path = model_root / name
        if not path.is_file() or path.is_symlink():
            evidence["catalogs"][name] = {"status": "missing_or_unsafe"}
            continue
        try:
            if path.stat().st_size > MAX_CATALOG_BYTES:
                evidence["catalogs"][name] = {"status": "oversize", "bytes": path.stat().st_size}
                continue
            evidence["catalogs"][name] = {"status": "ok", "data": redact_json(json.loads(path.read_text(encoding="utf-8")))}
        except (OSError, UnicodeError, ValueError) as exc:
            evidence["catalogs"][name] = {"status": "error", "message": str(exc)}

    evidence["dlc_install_records"] = {}
    for name in DLC_INSTALL_RECORDS:
        path = runtime / "DLC" / name
        if not path.is_file() or path.is_symlink():
            evidence["dlc_install_records"][name] = {"status": "missing_or_unsafe"}
            continue
        try:
            if path.stat().st_size > MAX_CATALOG_BYTES:
                evidence["dlc_install_records"][name] = {"status": "oversize", "bytes": path.stat().st_size}
                continue
            evidence["dlc_install_records"][name] = {"status": "ok", "data": redact_json(json.loads(path.read_text(encoding="utf-8")))}
        except (OSError, UnicodeError, ValueError) as exc:
            evidence["dlc_install_records"][name] = {"status": "error", "message": str(exc)}

    metadata_paths = []
    for base, dirs, files in os.walk(model_root, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not (Path(base) / name).is_symlink())
        for name in sorted(files):
            if name in MODEL_METADATA_NAMES:
                metadata_paths.append(Path(base) / name)
    evidence["metadata_files_found"] = len(metadata_paths)
    evidence["metadata_files_limit"] = MAX_METADATA_FILES
    for path in metadata_paths[:MAX_METADATA_FILES]:
        relative = path.relative_to(model_root).as_posix()
        if path.is_symlink():
            evidence["model_metadata"][relative] = {"status": "symlink_skipped"}
            continue
        try:
            size = path.stat().st_size
            if size > MAX_METADATA_BYTES:
                evidence["model_metadata"][relative] = {"status": "oversize", "bytes": size}
                continue
            evidence["model_metadata"][relative] = {"status": "ok", "data": redact_json(json.loads(path.read_text(encoding="utf-8")))}
        except (OSError, UnicodeError, ValueError) as exc:
            evidence["model_metadata"][relative] = {"status": "error", "message": str(exc)}
    if len(metadata_paths) > MAX_METADATA_FILES:
        evidence["errors"].append("Metadata file cap reached; evidence incomplete")
    if inventory.get("truncated"):
        evidence["errors"].append("Model inventory truncated")
    return evidence, inventory



def model_migration_assessment(evidence: dict, inventory: dict) -> dict:
    """Explain migration eligibility without mistaking build catalogs for installs.

    The model DLC catalog is generated by the build pipeline. Its presence
    proves staging, NOT that a user installed a model via the application UI.
    Never use it alone as authority to copy or delete model weights.
    """
    paths = [item for item in inventory.get("entries", []) if item.get("kind") == "file"]
    generated_catalog = evidence.get("catalogs", {}).get("cinterforge_dlcs.json", {})
    installed_plugins = evidence.get("dlc_install_records", {}).get(
        "PlugIns/.cinterforge_installed_plugins.json", {}
    )
    build_catalog = generated_catalog.get("data", {}) if generated_catalog.get("status") == "ok" else {}
    plugin_data = installed_plugins.get("data", {}) if installed_plugins.get("status") == "ok" else {}
    build_groups = {str(item.get("name")) for item in build_catalog.get("dlcs", []) if isinstance(item, dict)}
    grouped = {}
    for entry in paths:
        name = entry["path"].split("/", 1)[0]
        record = grouped.setdefault(name, {"files": 0, "bytes": 0})
        record["files"] += 1
        record["bytes"] += entry.get("bytes") or 0

    return {
        "migration_destination": "<SteamAppInstallDir>/Models (inside outer steamapps/common/CinterForge)",
        "source": evidence.get("source"),
        "decision": "BLOCKED: no verified per-model UI-install ownership records in the collected evidence",
        "reason": (
            "cinterforge_dlcs.json is a generated build/bake catalog; "
            ".cinterforge_installed_plugins.json records installed Pack plugins, "
            "not independently verified user-installed model weights. "
            "Neither proves which model files are user-owned."
        ),
        "build_catalog_generated_by": build_catalog.get("generated_by"),
        "installed_plugin_manifest_schema": plugin_data.get("schema"),
        "groups": [
            {
                "directory": name,
                **details,
                "in_generated_build_catalog": name in build_groups,
                "migration_status": "unclassified_do_not_delete",
            }
            for name, details in sorted(grouped.items())
        ],
        "inventory_truncated": inventory.get("truncated", False),
        "safe_to_nuclear": not bool(paths) and not inventory.get("truncated", False),
    }


def collect(runtime: Path, status: int, dry_run: bool = False) -> dict:
    """Inspect only the selected runtime root; never traverse sibling user folders."""
    if not runtime.is_absolute() or runtime.is_symlink() or runtime.name != "Builds":
        raise ValueError("Diagnostics require an absolute, non-symlink Builds root")
    data = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "setup_exit_code": status,
        "dry_run": dry_run,
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "runtime_root": str(runtime),
        "directories": {},
        "warnings": [],
    }
    # Inventory every entry in Builds, not just the known reset targets.
    data["complete_builds_inventory"] = inspect_tree(runtime)
    data["top_level_entries"] = sorted(p.name for p in runtime.iterdir()) if runtime.is_dir() else []
    for name in CHECK_DIRECTORIES:
        path = runtime / name
        if path.is_symlink():
            data["warnings"].append(f"Unexpected symlink at {name}")
        data["directories"][name] = inspect_tree(path)
    assistants = data["directories"]["Assistants"]["entries"]
    hero = [entry["path"] for entry in assistants if entry["path"].lower().split("/")[0] == "hero"]
    if hero:
        data["warnings"].append("Stale Hero Assistant detected")
    plugins = {}
    for entry in assistants:
        path = entry["path"]
        if "/PluginCode/" in path and path.lower().endswith(".js"):
            plugins.setdefault(path.rsplit("/", 1)[-1].lower(), []).append(path)
    data["duplicate_template_plugin_names"] = {
        name: paths for name, paths in sorted(plugins.items()) if len(paths) > 1
    }
    if data["duplicate_template_plugin_names"]:
        data["warnings"].append("Duplicate Assistant PluginCode filenames detected")
    if status:
        data["warnings"].append("Setup did not finish successfully")
    if not data["directories"]["websites"]["exists"]:
        data["warnings"].append("Generated websites directory missing")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--setup-exit-code", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        report = collect(args.runtime_root, args.setup_exit_code, args.dry_run)
        output_dir = args.runtime_root / "Diagnostics"
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archive = output_dir / f"Nuclear_Diagnostics_{timestamp}.zip"
        summary = (
            f"Mode: {'DRY RUN (no deletion or setup)' if args.dry_run else 'POST SETUP'}\n"
            f"Nuclear setup exit code: {args.setup_exit_code}\n"
            f"Runtime: {args.runtime_root}\n"
            f"Warnings: {len(report['warnings'])}\n"
            + "".join(f"- {warning}\n" for warning in report["warnings"])
            + "\nThis archive includes redacted model installation JSON records and inventory metadata, but no model weights, registry data, or user files.\n"
        )
        model_evidence, model_inventory = model_installation_evidence(args.runtime_root)
        migration_assessment = model_migration_assessment(model_evidence, model_inventory)
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr("summary.txt", summary)
            bundle.writestr("runtime_inventory.json", json.dumps(report, indent=2))
            bundle.writestr("all_builds_inventory.json", json.dumps(report["complete_builds_inventory"], indent=2))
            bundle.writestr("model_installation_records.json", json.dumps(model_evidence, indent=2))
            bundle.writestr("complete_dlc_models_inventory.json", json.dumps(model_inventory, indent=2))
            bundle.writestr("model_migration_assessment.json", json.dumps(migration_assessment, indent=2))
        print(f"[nuclear diagnostics] Report: {archive}", flush=True)
        print(summary, flush=True)
        return 0
    except (OSError, ValueError) as exc:
        print(f"[nuclear diagnostics] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
