#!/usr/bin/env python3
"""Copy-only migration of recognized user data from historical Builds roots.

Models use their exact owner/repository identity; unknown assets are not copied.
Source data is never modified and destination conflicts are reported.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import re
from datetime import datetime, timezone
from zipfile import ZipFile, ZIP_DEFLATED

CATEGORIES = ("Cards", "CraftMaster", "InteractiveFiction", "Models", "BuiltIn", "Assets", "Applications", "DataSources")
SOURCE_PREFIXES = {"Cards": "Cards", "CraftMaster": "CraftMaster", "InteractiveFiction": "InteractiveFiction", "Models": "Models", "BuiltIn": ".", "Assets": ".", "Applications": ".", "DataSources": "Databases"}


# Persistent verification cache: a cached digest is reused only while the file's
# identity and change metadata remain unchanged. Newly copied files are always
# SHA-256 verified from disk before being published.
_HASH_CACHE = {}
_HASH_CACHE_DIRTY = False


def _file_identity(path):
    info = path.stat(follow_symlinks=False)
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def sha256(path, *, force=False):
    global _HASH_CACHE_DIRTY
    path = Path(path)
    identity = _file_identity(path)
    key = str(path.resolve(strict=True))
    entry = _HASH_CACHE.get(key)
    if not force and entry and entry.get("identity") == identity:
        return entry["sha256"]

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    if _file_identity(path) != identity:
        raise ValueError(f"File changed during SHA-256 verification: {path}")
    result = digest.hexdigest()
    _HASH_CACHE[key] = {"identity": identity, "sha256": result}
    _HASH_CACHE_DIRTY = True
    return result


def load_hash_cache(report_root):
    global _HASH_CACHE, _HASH_CACHE_DIRTY
    _HASH_CACHE = {}
    _HASH_CACHE_DIRTY = False
    cache_file = report_root / "Nuclear_Migration_Hash_Cache.json"
    if not cache_file.is_file() or cache_file.is_symlink():
        return
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == 1 and isinstance(data.get("files"), dict):
            _HASH_CACHE = data["files"]
    except (OSError, ValueError, TypeError):
        print("[nuclear-migrate] Invalid verification cache; rehashing files", flush=True)


def save_hash_cache(report_root):
    if not _HASH_CACHE_DIRTY:
        return
    report_root.mkdir(parents=True, exist_ok=True)
    cache_file = report_root / "Nuclear_Migration_Hash_Cache.json"
    temporary = cache_file.with_name(cache_file.name + ".tmp")
    try:
        temporary.write_text(json.dumps({"version": 1, "files": _HASH_CACHE}), encoding="utf-8")
        temporary.replace(cache_file)
    finally:
        if temporary.exists():
            temporary.unlink()


def safe_child(root, relative):
    rel = Path(relative)
    if rel.is_absolute() or not rel.parts or any(p in (".", "..") for p in rel.parts):
        raise ValueError(f"Unsafe relative path: {relative}")
    target = root.joinpath(*rel.parts)
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink path: {current}")
    return target


REPOSITORY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
# BuiltIn describes the UI/installer, not bundled weights or repository identity.
BUILT_IN_MODELS = {
    "depth-anything-s": "depth-anything-v2-small",
    "depth-anything-v2-small": "depth-anything-v2-small",
    "realesrgan-x4plus": "realesrgan-x4plus",
    "rembg": "rembg",
    "mitsua-diffusion-one": "mitsua-diffusion-one",
    "pleias-rag-1b": "pleias-rag-1b",
}
EXCLUDED_LEGACY_MODELS = {"bonjour-windows", "animalpose-quadruped-character", "depth-anything-b", "depth-anything-l"}


def canonical_repository_id(value):
    """Accept only a model repository ID or its Hugging Face model URL."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.startswith("https://huggingface.co/"):
        value = value.removeprefix("https://huggingface.co/").strip("/")
    if not REPOSITORY_ID.fullmatch(value):
        return None
    if any(part in (".", "..") or ".." in part for part in value.split("/")):
        return None
    return value


def _built_in_folder_files(folder, report):
    """Copy complete BuiltIn folders, including weights linked by model caches.

    A model repository may use symlinks for large files. Resolve their content
    into real destination files; never create broken links in the installation.
    """
    files = []

    def visit(directory, relative, ancestors):
        resolved = directory.resolve(strict=True)
        if resolved in ancestors:
            raise ValueError(f"Recursive model directory link: {directory}")
        for child in sorted(directory.iterdir()):
            destination_relative = relative / child.name
            if child.is_dir():
                visit(child, destination_relative, ancestors | {resolved})
            elif child.is_file():
                files.append((child, destination_relative))
            else:
                raise ValueError(f"Unsupported model entry: {child}")

    try:
        visit(folder, Path(), set())
    except (OSError, ValueError, RuntimeError) as exc:
        report["errors"].append(f"Cannot copy entire BuiltIn folder {folder}: {exc}")
        return []
    return files


def _runtime_model_folders(root, report):
    """Resolve existing model payloads by their declared repository identity.

    The generated download catalog is migration evidence only, not an
    installation manifest. The destination contains only owner/repository.
    """
    models_root = root / "Models"
    catalog = models_root / "cinterforge_dlcs.json"
    if not models_root.is_dir() or models_root.is_symlink():
        return []
    if not catalog.is_file() or catalog.is_symlink():
        report["unclassified"].append({"path": str(models_root), "reason": "No repository mapping catalog; cannot safely migrate"})
        return []
    try:
        data = json.loads(catalog.read_text(encoding="utf-8"))
        dlcs = data["dlcs"]
        if not isinstance(dlcs, list):
            raise ValueError("Invalid DLC catalog")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report["errors"].append(f"Cannot read model repository mapping {catalog}: {exc}")
        return []

    selections = []
    visited = set()
    for dlc in dlcs:
        for row in dlc.get("spreadsheet_rows", []):
            identifier = str(row.get("model_id") or "")
            if identifier in EXCLUDED_LEGACY_MODELS:
                report.setdefault("model_exclusions", []).append({"id": identifier, "reason": "Excluded from migration"})
                continue
            built_in_id = BUILT_IN_MODELS.get(identifier)
            repository = None if built_in_id else canonical_repository_id(row.get("repo"))
            category_name = str(dlc.get("name", ""))
            if (not category_name or Path(category_name).name != category_name
                    or not identifier or Path(identifier).name != identifier
                    or identifier in (".", "..") or category_name in (".", "..")):
                report["errors"].append(f"Unsafe model catalog path: {category_name!r}/{identifier!r}")
                continue
            source = models_root / category_name / identifier
            if not repository and not built_in_id:
                report["unclassified"].append({"path": str(source), "reason": "Missing valid owner/repository model ID", "repository": row.get("repo")})
                continue
            if not source.is_dir() or source.is_symlink():
                continue
            if source in visited:
                continue
            visited.add(source)
            # Every entry of a declared model folder belongs to the model.
            # Follow model-cache links and copy their actual bytes into BuiltIn.
            files = _built_in_folder_files(source, report)
            if not files:
                report["unclassified"].append({"path": str(source), "reason": "No readable files in model folder"})
                continue
            for file, subpath in files:
                selections.append((file, "BuiltIn" if built_in_id else "Models", built_in_id or repository, subpath))
            report.setdefault("model_candidates", []).append({
                "path": str(source),
                "destination_category": "BuiltIn" if built_in_id else "Models",
                "identity": built_in_id or repository,
                "files": len(files),
                "selection": "Complete folder, including dereferenced weight links",
            })
    return selections



ASSET_SCHEMA = "cinterforge.asset-folder.v3"
ASSET_LIBRARY_SCHEMA = "cinterforge.assets-library.v3"


def _asset_owned_names(manifest):
    """Use the asset manager's version/artifact ownership records, not folder guesses."""
    names = {"manifest.json"}
    for version in manifest.get("versions", []):
        if not isinstance(version, dict):
            raise ValueError("Invalid asset version")
        artifacts = version.get("artifacts") or {}
        if not isinstance(artifacts, dict):
            raise ValueError("Invalid asset artifacts")
        for record in artifacts.values():
            if isinstance(record, dict) and record.get("file"):
                names.add(record["file"])
        for record in version.get("portable_files") or []:
            if not isinstance(record, dict):
                raise ValueError("Invalid portable asset file")
            if record.get("file"):
                names.add(record["file"])
        # Legacy version fields are still accepted by the asset manager.
        for field in ("source_file", "thumbnail_file", "preview_file", "runtime_file"):
            if isinstance(version.get(field), str) and version[field]:
                names.add(version[field])
    return names


def _discover_assets(root, source_index, report):
    """Select the UCI asset library used by IF Push/Pull, not legacy asset folders.

    asset_management._uci_asset_folders expects <kind>/CINTERASST<uci>/manifest.json.
    Preserve every regular file under the authoritative UCI directory, including
    representations and sync metadata, without synthesizing a different identity.
    """
    selections = []
    asset_roots = (root / "InteractiveFiction" / "Assets", root / "Assets")
    for assets in asset_roots:
        if not assets.is_dir() or assets.is_symlink():
            continue
        for manifest_path in sorted(assets.glob("*/CINTERASST*/manifest.json")):
            folder = manifest_path.parent
            try:
                if folder.is_symlink() or manifest_path.is_symlink():
                    raise ValueError("Symlinked UCI asset")
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict) or manifest.get("uci") != folder.name:
                    raise ValueError("UCI manifest identity does not match directory")
                approved = []
                for current, dirs, filenames in os.walk(folder, followlinks=False):
                    here = Path(current)
                    for name in dirs:
                        if (here / name).is_symlink():
                            raise ValueError("Symlinked UCI asset directory")
                    for name in filenames:
                        file = here / name
                        if file.is_symlink():
                            raise ValueError("Symlinked UCI asset file")
                        if file.is_file():
                            approved.append(file)
                for file in approved:
                    selections.append({
                        "category": "Assets", "source_index": source_index,
                        "relative_path": file.relative_to(root).as_posix(),
                        "destination_relative_path": file.relative_to(assets).as_posix(),
                        "sha256": sha256(file), "evidence": "Canonical UCI asset folder",
                    })
                report.setdefault("asset_candidates", []).append({
                    "uci": folder.name, "path": str(folder), "files": len(approved),
                    "destination": f"Assets/{folder.relative_to(assets).as_posix()}",
                })
            except (OSError, ValueError, TypeError) as exc:
                report["unclassified"].append({"path": str(folder), "reason": str(exc)})
        report.setdefault("asset_discovery", []).append({"root": str(assets), "uci_candidates": sum(1 for entry in report.get("asset_candidates", []) if entry["path"].startswith(str(assets) + os.sep))})
    return selections


def _discover_applications(root, source_index, report):
    """Find actual Suite Installed folders by their server.py/apps.json authority.

    Staged Suite root names can differ across releases. An Installed directory
    is accepted only beside the existing Suite server and app catalog.
    """
    selections = []
    candidates = [
        root / "creativeSuite" / "Baseline",
        root / "CreativeSuite" / "Baseline",
        root / "creativeSuite",
        root / "CreativeSuite",
    ]
    for suite in candidates:
        installed = suite / "Installed"
        if not installed.is_dir() or installed.is_symlink():
            continue
        if not (suite / "apps.json").is_file():
            report.setdefault("application_discovery", []).append({"path": str(installed), "reason": "No Suite server/catalog authority"})
            continue
        report.setdefault("application_discovery", []).append({"path": str(installed), "reason": "Suite installation store found"})
        for application in sorted(installed.iterdir()):
            if not application.is_dir() or application.is_symlink():
                continue
            state_path = application / "state.json"
            try:
                if not state_path.is_file() or state_path.is_symlink():
                    raise ValueError("No completed Suite installation state")
                state = json.loads(state_path.read_text(encoding="utf-8"))
                if not isinstance(state, dict) or state.get("phase") != "installed":
                    raise ValueError("Suite installation not complete")
                installed_path = state.get("installedPath")
                if not isinstance(installed_path, str) or not installed_path:
                    raise ValueError("No installed application path")
                # The state may hold an absolute path to an earlier Builds root.
                # Its relative Applications suffix must resolve inside this app.
                old_path = Path(installed_path)
                marker = application.name
                pieces = old_path.parts
                if marker not in pieces:
                    raise ValueError("Recorded install path does not identify this application")
                marker_index = len(pieces) - 1 - list(reversed(pieces)).index(marker)
                suffix = pieces[marker_index + 1:]
                if not suffix or suffix[0] != "Applications":
                    raise ValueError("Recorded installation is not in managed Applications")
                actual = application.joinpath(*suffix)
                if not actual.exists() or actual.is_symlink():
                    raise ValueError("Installed application payload is missing")
                approved = []
                for current, directories, filenames in os.walk(application, followlinks=False):
                    here = Path(current)
                    directories[:] = [name for name in sorted(directories) if name != "MountedVolume"]
                    for name in directories:
                        if (here / name).is_symlink():
                            report.setdefault("application_symlinks", []).append({"path": str(here / name), "reason": "Requires symlink-preserving migration"})
                    for name in sorted(filenames):
                        file = here / name
                        if file.is_symlink():
                            report.setdefault("application_symlinks", []).append({"path": str(file), "reason": "Requires symlink-preserving migration"})
                            continue
                        # Migration is lossless: never classify files by extension.
                        # An executable, installer, archive, or auxiliary file can
                        # all be part of a user's existing installation.
                        if file.is_file():
                            approved.append(file)
                for file in approved:
                    selections.append({
                        "category": "Applications", "source_index": source_index,
                        "relative_path": file.relative_to(root).as_posix(),
                        "destination_relative_path": ("macOS/" + file.relative_to(installed).as_posix()),
                        "sha256": sha256(file), "evidence": "Completed Suite-managed application",
                    })
                report.setdefault("application_candidates", []).append({"path": str(application), "files": len(approved)})
            except (OSError, ValueError, TypeError) as exc:
                report["unclassified"].append({"path": str(application), "reason": str(exc)})
    if not report.get("application_candidates"):
        report.setdefault("application_discovery", []).append({"root": str(root), "reason": "No completed managed Suite applications discovered"})
    return selections


def migration_source(root, selection):
    """Allow only a declared application symlink as the final source component."""
    relative = Path(selection["relative_path"])
    if "link_target" not in selection:
        if selection["category"] in ("BuiltIn", "Models"):
            if relative.is_absolute() or not relative.parts or any(part in (".", "..") for part in relative.parts):
                raise ValueError(f"Unsafe model source path: {relative}")
            return root.joinpath(*relative.parts)
        return safe_child(root, relative)
    if selection["category"] != "Applications" or len(relative.parts) < 2:
        raise ValueError("Only application symlinks may be migrated")
    parent = safe_child(root, relative.parent)
    return parent / relative.name


def migration_source_hash(source, selection):
    if "link_target" in selection:
        if not source.is_symlink() or os.readlink(source) != selection["link_target"]:
            raise ValueError("Application symlink changed")
        return hashlib.sha256(os.fsencode(selection["link_target"])).hexdigest()
    if not source.is_file() or (source.is_symlink() and selection["category"] not in ("BuiltIn", "Models")):
        raise ValueError("Missing or unsupported source")
    return sha256(source)


def _application_link_selection(link, application_root, source_root, source_index, destination_prefix, report):
    """Preserve internal relative symlinks without allowing an app to escape its folder."""
    destination = link.relative_to(application_root).as_posix()
    link_target = os.readlink(link)
    if os.path.isabs(link_target):
        report.setdefault("application_symlinks", []).append({
            "path": str(link), "reason": "Absolute symlink cannot be made relocatable",
        })
        return None
    resolved = (link.parent / link_target).resolve(strict=False)
    if not resolved.is_relative_to(application_root.resolve()):
        report.setdefault("application_symlinks", []).append({
            "path": str(link), "reason": "Symlink points outside its application folder",
        })
        return None
    return {
        "category": "Applications",
        "source_index": source_index,
        "relative_path": link.relative_to(source_root).as_posix(),
        "destination_relative_path": destination_prefix + destination,
        "link_target": link_target,
        "sha256": hashlib.sha256(link_target.encode("utf-8", "surrogateescape")).hexdigest(),
        "evidence": "Internal application symlink",
    }


def _discover_linux_suite_applications(root, source_index, report):
    """Migrate Linux guest-installed payloads, not the guest download staging area.

    LinuxKit installs into CreativeSuite/Linux/Installed, independently of the
    macOS Suite state.json installation store. AppImages are application payloads.
    """
    selections = []
    installed = root / "CreativeSuite" / "Linux" / "Installed"
    if not installed.is_dir() or installed.is_symlink():
        report.setdefault("application_discovery", []).append({
            "path": str(installed), "reason": "Linux Suite Installed directory not found",
        })
        return selections

    report.setdefault("application_discovery", []).append({
        "path": str(installed), "reason": "Linux guest-installed Suite applications found",
    })
    for application in sorted(installed.iterdir()):
        if not application.is_dir() or application.is_symlink():
            continue
        count = 0
        for current, directories, filenames in os.walk(application, followlinks=False):
            here = Path(current)
            for name in sorted(directories):
                link = here / name
                if link.is_symlink():
                    selection = _application_link_selection(
                        link, application, root, source_index,
                        "Linux/" + application.name + "/", report,
                    )
                    if selection:
                        selections.append(selection)
                        count += 1
            directories[:] = [name for name in sorted(directories) if not (here / name).is_symlink()]
            for name in sorted(filenames):
                file = here / name
                if file.is_symlink():
                    selection = _application_link_selection(
                        file, application, root, source_index,
                        "Linux/" + application.name + "/", report,
                    )
                    if selection:
                        selections.append(selection)
                        count += 1
                    continue
                if not file.is_file():
                    continue
                selections.append({
                    "category": "Applications",
                    "source_index": source_index,
                    "relative_path": file.relative_to(root).as_posix(),
                    "destination_relative_path": "Linux/" + file.relative_to(installed).as_posix(),
                    "sha256": sha256(file),
                    "evidence": "Linux guest-installed Creative Suite application",
                })
                count += 1
        report.setdefault("application_candidates", []).append({
            "path": str(application), "platform": "Linux", "files": count,
        })
    return selections


def _discover_bedrock_servers(root, source_index, report):
    """Preserve both native Bedrock server installations, regardless of host OS.

    macOS producers prepare Linux and Windows builds together. The downloaded
    archive is not the installed server: the extracted Server tree is.
    """
    selections = []
    for platform_name, executable_name in (
        ("Linux", "bedrock_server"),
        ("Windows", "bedrock_server.exe"),
    ):
        server = root / "CraftMaster" / "Server" / platform_name / "Server"
        if not server.is_dir() or server.is_symlink():
            continue
        executable = server / executable_name
        if not executable.is_file() or executable.is_symlink():
            report["unclassified"].append({
                "path": str(server),
                "reason": f"Extracted Bedrock server missing {executable_name}",
            })
            continue
        count = 0
        for current_directory, directories, filenames in os.walk(server, followlinks=False):
            current = Path(current_directory)
            for directory in sorted(directories):
                link = current / directory
                if link.is_symlink():
                    selection = _application_link_selection(
                        link, server, root, source_index,
                        f"{platform_name}/Minecraft Bedrock Server/", report,
                    )
                    if selection:
                        selections.append(selection)
                        count += 1
            directories[:] = [name for name in sorted(directories) if not (current / name).is_symlink()]
            for filename in sorted(filenames):
                file = current / filename
                if file.is_symlink():
                    selection = _application_link_selection(
                        file, server, root, source_index,
                        f"{platform_name}/Minecraft Bedrock Server/", report,
                    )
                    if selection:
                        selections.append(selection)
                        count += 1
                    continue
                if not file.is_file():
                    continue
                selections.append({
                    "category": "Applications",
                    "source_index": source_index,
                    "relative_path": file.relative_to(root).as_posix(),
                    "destination_relative_path": (
                        f"{platform_name}/Minecraft Bedrock Server/"
                        f"{file.relative_to(server).as_posix()}"
                    ),
                    "sha256": sha256(file),
                    "evidence": f"Extracted {platform_name} Minecraft Bedrock dedicated server",
                })
                count += 1
        report.setdefault("bedrock_server_candidates", []).append({
            "source": str(server),
            "destination": f"Applications/{platform_name}/Minecraft Bedrock Server",
            "files": count,
        })
    return selections


def discover_user_files(roots, report):
    """Select only files with recognizable user-owned storage provenance.

    A generated card or a model catalog is not proof of user ownership.  IF
    manual saves are selected from the actual player_saves.json save-slot index.
    Unrecognized data is reported rather than copied.
    """
    selections = []
    card_user_folder = re.compile(r"^.+ \([A-Za-z0-9]{6}\)$")

    for index, root in enumerate(roots):
        selections.extend(_discover_assets(root, index, report))
        selections.extend(_discover_applications(root, index, report))
        selections.extend(_discover_linux_suite_applications(root, index, report))
        database_names = {
            "PD12MSearch": "pd12m_index.db", "ObjaverseSearch": "objaverse_index.db",
            "MixamoSearch": "mixamo_index.db", "OpenclipartSearch": "openclipart_index.db",
            "HeroiconsSearch": "heroicons_index.db", "LucideSearch": "lucide_index.db",
            "KenneySearch": "kenney_index.db", "IncompetechSearch": "incompetech_index.db",
            "PolyhavenSearch": "polyhaven_index.db",
        }
        for provider, filename in database_names.items():
            file = root / "Databases" / provider / filename
            if file.is_file() and not file.is_symlink() and file.stat().st_size >= 4096:
                selections.append({
                    "category": "DataSources", "source_index": index,
                    "relative_path": f"{provider}/{filename}",
                    "sha256": sha256(file), "evidence": "Existing downloaded Suite database",
                })

        cards = root / "Cards"
        if cards.is_dir() and not cards.is_symlink():
            for owner in sorted(cards.iterdir()):
                if owner.is_symlink() or not owner.is_dir():
                    continue
                if not card_user_folder.fullmatch(owner.name):
                    report["unclassified"].append({"path": str(owner), "reason": "Not a recognized Steam-user card folder"})
                    continue
                for card in sorted(owner.rglob("*.jpg")):
                    if card.is_symlink() or not card.is_file():
                        continue
                    relative = card.relative_to(cards)
                    # Cards are indexed by user / type / date / UCI.jpg.
                    if len(relative.parts) != 4 or not re.fullmatch(r"\d{8}", relative.parts[2]):
                        report["unclassified"].append({"path": str(card), "reason": "Unexpected user-card hierarchy"})
                        continue
                    selections.append({"category": "Cards", "source_index": index, "relative_path": relative.as_posix(), "sha256": sha256(card), "evidence": "Steam-user UCI card hierarchy"})

        if_root = root / "InteractiveFiction"
        if if_root.is_dir() and not if_root.is_symlink():
            for ledger in sorted(if_root.rglob("player_saves.json")):
                if ledger.is_symlink() or ledger.parent.name != "Saves":
                    continue
                try:
                    payload = json.loads(ledger.read_text(encoding="utf-8"))
                    if not isinstance(payload, dict) or payload.get("schema") != "cinterforge.if.player-saves.v1":
                        raise ValueError("Unknown player save ledger schema")
                    rows = payload.get("saves")
                    if not isinstance(rows, list):
                        raise ValueError("Missing save rows")
                    approved = [ledger]
                    for row in rows:
                        if not isinstance(row, dict) or not re.fullmatch(r"save-[0-9]+", str(row.get("id", ""))):
                            raise ValueError("Unexpected save identifier")
                        saved = ledger.parent / (row["id"] + ".sav")
                        if not saved.is_file() or saved.is_symlink():
                            raise ValueError(f"Missing save payload: {saved.name}")
                        approved.append(saved)
                    story_candidates = [part for part in ledger.relative_to(if_root).parts if part.startswith("STORY-")]
                    if len(story_candidates) != 1:
                        raise ValueError("Expected exactly one STORY- directory in save path")
                    story_name = story_candidates[0]
                    if not re.fullmatch(r"STORY-[A-Za-z0-9][A-Za-z0-9_.-]*", story_name):
                        raise ValueError("Unsafe story identifier")
                    for file in approved:
                        selections.append({
                            "category": "InteractiveFiction",
                            "source_index": index,
                            "relative_path": file.relative_to(if_root).as_posix(),
                            "destination_relative_path": f"Saves/{story_name}/{file.name}",
                            "sha256": sha256(file),
                            "evidence": "Player manual save ledger",
                        })
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    report["unclassified"].append({"path": str(ledger), "reason": str(exc)})

        # First-class IF Projects are mutable authored work. Preserve the
        # editable project authority, not generated Play/Runtime staging.
        projects_root = if_root / "Projects"
        if projects_root.is_dir() and not projects_root.is_symlink():
            for project in sorted(projects_root.iterdir()):
                if project.is_symlink() or not project.is_dir():
                    report["unclassified"].append({"path": str(project), "reason": "Not a regular project directory"})
                    continue
                if not re.fullmatch(r"STORY-[A-Za-z0-9][A-Za-z0-9_.-]*", project.name):
                    report["unclassified"].append({"path": str(project), "reason": "Invalid STORY project identifier"})
                    continue
                # A collaborative working copy includes project identity,
                # synchronization state and user-authored assets, not just the
                # Source/Data/Story folders. Preserve relative paths verbatim.
                # Never copy generated Play/Runtime/Intermediates closures.
                generated = {"Play", "Runtime", "Intermediates"}
                for current_root, directories, filenames in os.walk(project, followlinks=False):
                    current = Path(current_root)
                    directories[:] = [name for name in sorted(directories)
                                      if name not in generated and not (current / name).is_symlink()]
                    for filename in sorted(filenames):
                        file = current / filename
                        if file.is_symlink():
                            report["errors"].append(f"Symlinked IF project file: {file}")
                            continue
                        if not file.is_file() or file.name in (".DS_Store", "Thumbs.db", "desktop.ini"):
                            continue
                        relative = file.relative_to(if_root)
                        selections.append({
                            "category": "InteractiveFiction",
                            "source_index": index,
                            "relative_path": relative.as_posix(),
                            "destination_relative_path": relative.as_posix(),
                            "sha256": sha256(file),
                            "evidence": "Collaborative IF project working copy (including sync identity)",
                        })
                report.setdefault("project_candidates", []).append({
                    "path": str(project), "destination": f"InteractiveFiction/Projects/{project.name}",
                    "included": ["Complete working copy, including project and sync metadata"],
                    "excluded_generated": ["Runtime", "Play", "Intermediates"],
                })

        selections.extend(_discover_bedrock_servers(root, index, report))

        craftmaster = root / "CraftMaster"
        if craftmaster.is_dir():
            report["unclassified"].append({
                "path": str(craftmaster),
                "reason": "CraftMaster user ownership not classified; no automatic copy",
            })
        # BuiltIn models are installed directly into Steam by --update-data.
        # Nuclear migration must never overwrite those persistent installations.
        for model_file, destination_category, model_id, subpath in _runtime_model_folders(root, report):
            if destination_category == "BuiltIn":
                continue
            selections.append({
                "category": destination_category,
                "source_index": index,
                # BuiltIn source authority is the Builds root (SOURCE_PREFIXES["BuiltIn"] == ".").
                # Models source authority is Builds/Models. Keep the paths
                # relative to the matching category root so preflight and copy
                # resolve the same real file, including symlinked weights.
                "relative_path": model_file.relative_to(
                    root if destination_category == "BuiltIn" else root / "Models"
                ).as_posix(),
                "destination_relative_path": f"{model_id}/{subpath.as_posix()}",
                "sha256": sha256(model_file),
                "evidence": f"Source catalog classification: {destination_category}/{model_id}",
            })
    return selections


def run(repo, steam_root, plan_path, report_root, execute):
    repo = repo.resolve(strict=True)
    if repo.name != "Cinter":
        raise ValueError(f"Expected Cinter repository: {repo}")
    if steam_root.name != "CinterForge" or steam_root.is_symlink() or any(parent.is_symlink() for parent in steam_root.parents):
        raise ValueError(f"Expected outer Steam CinterForge product root: {steam_root}")
    roots = [repo.parent / "Builds", repo / "CinterForge" / "Builds"]
    report = {"mode": "migrate" if execute else "dryrun", "source_roots": [], "destination": str(steam_root), "items": [], "errors": [], "unclassified": []}
    for root in roots:
        entry = {"path": str(root), "exists": root.is_dir(), "symlink": root.is_symlink(), "categories": {}}
        if root.is_symlink():
            report["errors"].append(f"Symlinked Builds root: {root}")
        elif root.is_dir():
            for category, prefix in SOURCE_PREFIXES.items():
                folder = root / prefix
                if folder.is_symlink():
                    report["errors"].append(f"Symlinked source category: {folder}")
                elif folder.is_dir():
                    entry["categories"][category] = {"path": str(folder), "entries": sum(1 for _ in folder.iterdir())}
        report["source_roots"].append(entry)

    load_hash_cache(report_root)
    selections = discover_user_files(roots, report) if not plan_path else []
    if plan_path:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        selections = plan.get("files", [])
        if not isinstance(selections, list):
            raise ValueError("Migration plan 'files' must be a list")
    # Resolve conflicts per destination, not globally. A bad Models metadata
    # record must never prevent unrelated Projects from being preserved.
    planned_destinations = {}
    blocked_destinations = set()
    eligible = []
    conflicts = []
    verified_existing = set()
    for selection in selections:
        try:
            category = selection["category"]
            index = selection["source_index"]
            if category not in CATEGORIES or type(index) is not int or index not in (0, 1):
                raise ValueError("Invalid category or source_index")
            source = migration_source(roots[index] / SOURCE_PREFIXES[category], selection)
            relative = selection.get("destination_relative_path", selection["relative_path"])
            target = safe_child(steam_root / category, relative)
            if "link_target" not in selection and (not source.is_file() or (source.is_symlink() and category not in ("BuiltIn", "Models"))):
                raise ValueError("Missing or symlinked source")
            source_hash = selection.get("sha256")
            if not isinstance(source_hash, str) or len(source_hash) != 64:
                raise ValueError("Missing approved source SHA-256")
            destination_key = str(target)
            existing_hash = planned_destinations.get(destination_key)
            if existing_hash is not None and existing_hash != source_hash:
                blocked_destinations.add(destination_key)
                raise ValueError("Different source contents map to the same destination")
            planned_destinations[destination_key] = source_hash
            if target.exists() or target.is_symlink():
                if "link_target" in selection:
                    matches = target.is_symlink() and os.readlink(target) == selection["link_target"]
                else:
                    matches = (not target.is_symlink() and target.is_file()
                               and target.stat().st_size == source.stat().st_size
                               and sha256(target) == source_hash)
                if not matches:
                    blocked_destinations.add(destination_key)
                    raise ValueError("Destination conflict: existing file differs")
            if target.exists() or target.is_symlink():
                verified_existing.add(destination_key)
            eligible.append((selection, destination_key))
        except (KeyError, ValueError, OSError, TypeError) as exc:
            conflicts.append({"selection": selection, "error": str(exc)})

    # Reject every version of a disputed destination; never pick a winner
    # based on enumeration order. Identical duplicate sources are safe.
    selected = []
    seen = set()
    pending_bytes = 0
    pending_files = 0
    for selection, destination_key in eligible:
        if destination_key in blocked_destinations or destination_key in seen:
            continue
        seen.add(destination_key)
        selected.append(selection)
        if not Path(destination_key).exists():
            source = migration_source(roots[selection["source_index"]] / SOURCE_PREFIXES[selection["category"]], selection)
            pending_bytes += 0 if "link_target" in selection else source.stat().st_size
            pending_files += 1
    report["preflight"] = {"pending_bytes": pending_bytes, "pending_files": pending_files,
                            "conflicts": len(conflicts), "blocked_destinations": len(blocked_destinations)}
    report["conflicts"] = conflicts
    report["skipped_conflicting_destinations"] = sorted(blocked_destinations)
    if execute and pending_files:
        steam_root.mkdir(parents=True, exist_ok=True)
        free_bytes = shutil.disk_usage(steam_root).free
        reserve_bytes = max(2 * 1024 ** 3, pending_bytes // 20)
        report["preflight"].update({"free_bytes": free_bytes, "reserve_bytes": reserve_bytes})
        if pending_bytes + reserve_bytes > free_bytes:
            report["errors"].append({
                "error": "Insufficient free space; migration has not started copying files",
                "required_bytes": pending_bytes + reserve_bytes,
                "available_bytes": free_bytes,
            })
            selected = []

    # Non-conflicting categories continue even if Models has collisions.
    # Capacity failures still stop all copying before any write.
    selections = selected

    for selection in selections:
        try:
            category = selection["category"]
            index = selection["source_index"]
            relative = selection["relative_path"]
            if category not in CATEGORIES or type(index) is not int or index not in (0, 1):
                raise ValueError("Invalid category or source_index")
            source_root = roots[index] / SOURCE_PREFIXES[category]
            source = migration_source(source_root, selection)
            destination_relative = selection.get("destination_relative_path", relative)
            if category == "Models":
                parts = Path(destination_relative).parts
                if len(parts) < 3 or canonical_repository_id("/".join(parts[:2])) != "/".join(parts[:2]):
                    raise ValueError("Models destination must be owner/repository/file")
            if category == "BuiltIn":
                parts = Path(destination_relative).parts
                if len(parts) < 2 or parts[0] not in set(BUILT_IN_MODELS.values()):
                    raise ValueError("BuiltIn destination must use a declared BuiltIn identifier")
            target = safe_child(steam_root / category, destination_relative)
            source_hash = migration_source_hash(source, selection)
            expected = selection.get("sha256")
            if not expected or expected != source_hash:
                raise ValueError("Source SHA-256 missing or mismatch; refresh approval plan")
            if target.exists() or target.is_symlink():
                if str(target) not in verified_existing:
                    raise ValueError("Destination changed since preflight")
                if "link_target" in selection:
                    matches = target.is_symlink() and os.readlink(target) == selection["link_target"]
                else:
                    matches = (not target.is_symlink() and target.is_file()
                               and target.stat().st_size == source.stat().st_size
                               and sha256(target) == source_hash)
                if not matches:
                    raise ValueError("Destination conflict: existing file differs")
                status = "already_verified"
            elif execute:
                target.parent.mkdir(parents=True, exist_ok=True)
                if "link_target" in selection:
                    os.symlink(selection["link_target"], target)
                    status = "linked_verified"
                    report["items"].append({"source": str(source), "destination": str(target),
                        "link_target": selection["link_target"], "status": status})
                    continue
                temp = target.with_name(target.name + ".migration-incomplete")
                if temp.exists():
                    raise ValueError("Incomplete migration temp file exists")
                try:
                    shutil.copy2(source, temp)
                    if sha256(temp, force=True) != source_hash:
                        raise ValueError("Copied file verification failed")
                    temp.rename(target)
                finally:
                    if temp.exists():
                        temp.unlink()
                status = "copied_verified"
            else:
                status = "would_copy"
            report["items"].append({"source": str(source), "destination": str(target), "bytes": 0 if "link_target" in selection else source.stat().st_size, "sha256": source_hash, "status": status})
        except (KeyError, ValueError, OSError, TypeError) as exc:
            report["errors"].append({"selection": selection, "error": str(exc)})
            if execute:
                break
    if not selections and not report["errors"]:
        report["unclassified"].append("No ownership-proven files found. Nothing copied; unclassified data stays in Builds.")
    save_hash_cache(report_root)
    report_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    archive = report_root / f"Nuclear_Migration_{stamp}.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as output:
        output.writestr("migration_report.json", json.dumps(report, indent=2))
        output.writestr("migration_plan_example.json", json.dumps({"files": [{"category": "Models", "source_index": 0, "relative_path": "example/model.bin", "sha256": "REPLACE_WITH_VERIFIED_SHA256"}]}, indent=2))
    print(f"[nuclear-migrate] Report: {archive}", flush=True)
    print(f"[nuclear-migrate] Files copied: {sum(x['status'] == 'copied_verified' for x in report['items'])}; errors: {len(report['errors'])}", flush=True)
    return 1 if report["errors"] or report["conflicts"] else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--steam-root", type=Path, required=True)
    parser.add_argument("--report-root", type=Path, required=True)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    try:
        return run(args.repo_root, args.steam_root, args.plan, args.report_root, args.execute)
    except (ValueError, OSError) as exc:
        print(f"[nuclear-migrate] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
