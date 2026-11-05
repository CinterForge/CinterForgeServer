#!/usr/bin/env python3
"""Fail-closed, post-build validation of a staged CinterForge product.

This checks the assembled product and compares copied assets to the generated
Builds inputs. It never discovers authored source from Builds, modifies the
product, installs Packs, or claims to have tested launch-time Pack hydration.
"""

import argparse
import hashlib
import json
import os
import plistlib
import platform as host_platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def inventory(root):
    """File-level inventory, rejecting links escaping the staged tree."""
    result = {}
    if not root.is_dir():
        return result
    for directory, subdirectories, filenames in os.walk(root, followlinks=False):
        current = Path(directory)
        for name in subdirectories + filenames:
            path = current / name
            if path.is_symlink():
                resolved = path.resolve()
                if not resolved.is_relative_to(root.resolve()):
                    raise ValueError(f"External symlink in staged assets: {path} -> {resolved}")
        for name in filenames:
            path = current / name
            if path.is_file():
                result[path.relative_to(root).as_posix()] = (path.stat().st_size, digest(path))
    return result


def validate(args):
    product = args.product.resolve()
    builds = args.builds_root.resolve()
    mac = args.platform == "macos"
    resources = product / "Contents" / "Resources" if mac else product
    executable = product / "Contents" / "MacOS" / "CinterForge" if mac else product / "CinterForge.exe"
    python_root = resources / "python"
    app_python = python_root / "app"
    checks = []
    runtime = []
    installed = []

    def observation(name, status, detail, category="runtime"):
        item = {"name": name, "status": status, "detail": detail}
        (runtime if category == "runtime" else installed).append(item)

    def inspect_tree(name, path, category="installed"):
        if not path.exists():
            observation(name, "ABSENT", str(path), category)
            return
        if not path.is_dir():
            observation(name, "FAIL", f"Expected directory: {path}", category)
            return
        try:
            files = sum(1 for entry in path.rglob("*") if entry.is_file())
            observation(name, "PRESENT" if files else "EMPTY", {"path": str(path), "files": files}, category)
        except OSError as error:
            observation(name, "FAIL", str(error), category)

    def record(name, success, detail, required=True):
        status = "PASS" if success else ("FAIL" if required else "WARN")
        checks.append({"name": name, "status": status, "detail": str(detail), "required": required})

    def file(name, path):
        good = path.is_file() and path.stat().st_size > 0
        record(name, good, path)
        return good

    def directory(name, path):
        good = path.is_dir() and any(path.iterdir())
        record(name, good, path)
        return good

    file("application_executable", executable)
    if mac and executable.is_file():
        record("executable_permission", os.access(executable, os.X_OK), executable)
        info = product / "Contents" / "Info.plist"
        if file("bundle_info_plist", info):
            try:
                with info.open("rb") as stream:
                    metadata = plistlib.load(stream)
                record("bundle_executable_identity", metadata.get("CFBundleExecutable") == "CinterForge", metadata.get("CFBundleExecutable"))
                record("bundle_identifier", bool(metadata.get("CFBundleIdentifier")), metadata.get("CFBundleIdentifier"))
            except (ValueError, OSError, plistlib.InvalidFileException) as error:
                record("bundle_plist_parse", False, error)
        framework = product / "Contents" / "Frameworks" / "libpython3.11.dylib"
        file("embedded_python_framework", framework)
    directory("embedded_python", python_root)
    # Validate executable runtime dependencies and entrypoints without executing
    # user code or claiming that a GUI/Steam session has started successfully.
    observation("host_architecture", "INFO", host_platform.machine())
    observation("bundle_runtime_root", "PRESENT" if resources.is_dir() else "ABSENT", str(resources))
    observation("python_entrypoint", "PRESENT" if (app_python / "CinterCore.py").is_file() else "ABSENT", str(app_python / "CinterCore.py"))
    observation("web_entrypoint", "PRESENT" if (resources / "websites" / "index.html").is_file() else "NOT_VERIFIED", str(resources / "websites" / "index.html"))
    observation("runtime_source_selection", "NOT_VERIFIED_PRELAUNCH", "Requires launcher-resolved path diagnostics, not static bundle inspection")
    observation("server_startup", "NOT_VERIFIED_PRELAUNCH", "Requires starting Python server and checking readiness")
    observation("native_gui_launch", "NOT_VERIFIED_PRELAUNCH", "Requires launching application with Steam context")
    observation("model_load", "NOT_VERIFIED_PRELAUNCH", "Requires a runtime model loading check")
    observation("pack_hydration", "NOT_VERIFIED_PRELAUNCH", "Requires runtime Pack install and extraction")
    observation("application_edit_save", "NOT_VERIFIED_PRELAUNCH", "Requires functional write/read check")
    if args.platform == "macos":
        bootstrap = resources / "Runtime" / "Linux" / "MacBootstrap"
        if args.configuration == "Release":
            directory("release_bedrock_bootstrap", bootstrap)
        else:
            record("debug_bedrock_not_bundled", not bootstrap.exists(), bootstrap)
            source_bootstrap = builds / "CraftMaster" / "Server" / "MacBootstrap"
            observation("debug_bedrock_source", "PRESENT" if source_bootstrap.is_dir() else "ABSENT", str(source_bootstrap))
    # Runtime installed content is external to the app bundle. Do not infer
    # Steam's installation from DerivedData or pretend Builds is Steam storage.
    installed_root = args.installed_root
    if installed_root is None:
        candidate = os.environ.get("CINTERFORGE_INSTALL_STORAGE_ROOT", "").strip()
        if candidate:
            installed_root = Path(candidate)
    if installed_root is None:
        observation("steam_storage_root", "NOT_VERIFIED", "Pass --installed-root <Steam app install>/CinterForge, or set CINTERFORGE_INSTALL_STORAGE_ROOT", "installed")
    else:
        installed_root = installed_root.expanduser().resolve()
        observation("steam_storage_root", "PRESENT" if installed_root.is_dir() else "ABSENT", str(installed_root), "installed")
        for name, relative in (
            ("installed_packs", "DLC/Packs"),
            ("installed_pack_plugins", "DLC/PlugIns"),
            ("installed_models", "DLC/Models"),
            ("installed_applications", "Applications"),
            ("installed_databases", "Databases"),
            ("installed_cards", "Cards"),
        ):
            inspect_tree(name, installed_root / relative)
        pack_folder = installed_root / "DLC" / "Packs"
        if pack_folder.is_dir():
            installed_pack_cards = sorted(pack_folder.rglob("*.jpg"))
            bad_cards = [str(p) for p in installed_pack_cards if p.stat().st_size < 4 or p.open("rb").read(3) != b"\xff\xd8\xff"]
            record("installed_pack_jpeg_headers", not bad_cards, {"count": len(installed_pack_cards), "invalid": bad_cards[:20]})
            generated_folder = builds / "SteamPipe" / "Packs"
            if generated_folder.is_dir():
                generated_cards = sorted(generated_folder.rglob("*.jpg"))
                mismatches = []
                for source in generated_cards:
                    dest = pack_folder / source.relative_to(generated_folder)
                    if not dest.is_file() or digest(source) != digest(dest):
                        mismatches.append(str(source.relative_to(generated_folder)))
                observation("developer_pack_staging_match", "MATCH" if not mismatches else "DIFFERENT", {"generated": len(generated_cards), "mismatches": mismatches[:30]}, "installed")
        observation("steam_runtime_path_equivalence", "NOT_VERIFIED_PRELAUNCH", "Compare actual Debug and Release launcher-resolved CINTERFORGE_INSTALL_STORAGE_ROOT values", "installed")
    file("embedded_python_entrypoint", app_python / "CinterCore.py")
    directory("embedded_cinter_package", app_python / "cinter")
    if mac:
        launcher = app_python / "cinterenv" / "bin" / "python"
        file("embedded_worker_python", launcher)
        if launcher.exists():
            record("worker_python_executable", os.access(launcher, os.X_OK), launcher)
    else:
        launcher = app_python / "cinterenv" / "Scripts" / "python.exe"
        file("embedded_worker_python", launcher)

    # These are generated staging inputs, not authored source definitions.
    for label, staged, source in (
        ("websites", resources / "websites", builds / "websites"),
    ):
        if directory(label, staged) and directory(f"{label}_generated_input", source):
            try:
                staged_files = inventory(staged)
                source_files = inventory(source)
                missing = sorted(set(source_files) - set(staged_files))
                extra = sorted(set(staged_files) - set(source_files))
                changed = sorted(name for name in source_files.keys() & staged_files.keys()
                                 if source_files[name] != staged_files[name])
                record(f"{label}_byte_integrity", not (missing or extra or changed),
                       {"source_files": len(source_files), "staged_files": len(staged_files),
                        "missing": missing[:30], "extra": extra[:30], "changed": changed[:30],
                        "total_mismatches": len(missing) + len(extra) + len(changed)})
            except (OSError, ValueError) as error:
                record(f"{label}_byte_integrity", False, error)
    web = resources / "websites"
    record("website_html_present", any(web.rglob("*.html")) if web.is_dir() else False, web)
    bundled_packs = resources / "CinterForge" / "DLC" / "Packs"
    record("no_bundled_steam_dlc_packs", not bundled_packs.exists(), bundled_packs)
    generated_packs = builds / "SteamPipe" / "Packs"
    observation("generated_pack_products", "PRESENT" if generated_packs.is_dir() else "ABSENT", str(generated_packs), "installed")

    # These folders must be created by installation/hydration at runtime.
    forbidden = resources / "CinterForge" / "DLC" / "PlugIns"
    record("no_bundled_runtime_plugins", not forbidden.exists(), forbidden)
    for path in (python_root / "app",):
        if path.is_dir():
            residue = [str(p) for p in path.rglob("*.pyc")]
            residue += [str(p) for p in path.rglob("__pycache__")]
            record("no_python_bytecode_residue", not residue, residue[:20])

    if mac and executable.is_file():
        try:
            signed = subprocess.run(["codesign", "--verify", "--deep", "--strict", str(product)],
                                    capture_output=True, text=True, timeout=120)
            record("macos_code_signature", signed.returncode == 0, signed.stderr.strip() or signed.stdout.strip() or "verified")
        except (OSError, subprocess.TimeoutExpired) as error:
            record("macos_code_signature", False, error)

    return {"schema_version": 3, "runtime_observations": runtime,
            "installed_content_observations": installed,
            "readiness": {"static_bundle": "FAIL" if any(c["status"] == "FAIL" and c["name"] != "macos_code_signature" for c in checks) else "PASS",
                          "runtime_launch": "NOT_VERIFIED_PRELAUNCH",
                          "installed_content": "NOT_VERIFIED" if installed_root is None else "INSPECTED_NOT_RUNTIME_VERIFIED"}, "platform": args.platform, "configuration": args.configuration,
            "product": str(product), "builds_root": str(builds),
            "checked_at": datetime.now(timezone.utc).isoformat(), "checks": checks,
            "thumbnail_count": 0, "runtime_pack_installation": "NOT_VERIFIED_PRELAUNCH",
            "runtime_compositor": "NOT_VERIFIED_PRELAUNCH",
            "status": "FAIL" if any(c["status"] == "FAIL" for c in checks) else "PASS"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("macos", "windows", "linux"), required=True)
    parser.add_argument("--configuration", choices=("Debug", "Release"), required=True)
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--builds-root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--installed-root", type=Path, help="Shared Steam CinterForge content root (never the developer Builds directory)")
    args = parser.parse_args()
    try:
        result = validate(args)
    except Exception as error:
        result = {"status": "FAIL", "fatal_error": f"{type(error).__name__}: {error}",
                  "platform": args.platform, "configuration": args.configuration}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for item in result.get("runtime_observations", []) + result.get("installed_content_observations", []):
        print(f"[build readiness] {item['status']}: {item['name']} {item['detail']}")
    for check in result.get("checks", []):
        print(f"[build integrity] {check['status']}: {check['name']} {check['detail']}")
    if "fatal_error" in result:
        print(f"[build integrity] FAIL: {result['fatal_error']}", file=sys.stderr)
    print(f"[build integrity] {result['status']} report={args.report}")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
