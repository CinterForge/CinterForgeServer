#!/usr/bin/env python3
"""Package/install finished third-party browser runtimes used by CinterForge.

Maintainer builds own upstream source acquisition/compilation.  This module owns
only the consumer artifact boundary: finished Web trees plus their CinterForge
manifest are archived for product distribution and transactionally installed on
consumer machines. Source checkouts, npm caches, and build tools never cross this
boundary. Browser-runtime dependencies staged inside Web (including the Code-OSS
TextMate/Oniguruma modules) are part of the finished runtime and are distributed.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Import the central storage authority even when invoked as a standalone script.
_CINTERFORGE_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_CINTERFORGE_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_CINTERFORGE_SERVER_ROOT))

from cinter.io.CinterFileIO import cinterforgeBuildsRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

SCHEMA = "cinterforge.third-party-web-tools.v1"
def archive_name(tool_name: str) -> str:
    if tool_name not in WEB_TOOLS:
        raise KeyError(tool_name)
    return f"CinterForge{tool_name}WebRuntime.zip"

# Consumer-only packaged browser runtimes. Maintainer Source trees never cross this boundary.
WEB_TOOLS = {
    "Blockbench": {
        "manifest": "blockbench.json",
        "required": ("index.html", "dist/bundle.js", "cinterforge/cinterforge_bridge.js"),
    },
    "CodeOSS": {
        "manifest": "codeoss.json",
        "required": (
            "out/vs/code/browser/workbench/workbench.html",
            "LICENSE.txt",
            "ThirdPartyNotices.txt",
            "product.json",
            "node_modules/vscode-textmate/release/main.js",
            "node_modules/vscode-oniguruma/release/main.js",
            "node_modules/vscode-oniguruma/release/onig.wasm",
        ),
    },
    "GraphViz": {
        "manifest": "graphviz_wasm.json",
        "required": ("package.json",),
        # @viz-js/viz may embed its WASM payload in generated JS; an external
        # .wasm file is not part of the upstream package contract.
        "required_globs": ("*.js",),
    },
    "Bocfel": {
        "manifest": "bocfel_wasm.json",
        "required": ("bocfel.js", "bocfel.wasm", "asyncglk.js", "LICENSE", "NOTICE"),
    },
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_tool_root(root: Path, tool_name: str) -> dict:
    spec = WEB_TOOLS[tool_name]
    web = root / "Web"
    missing = [rel for rel in spec["required"] if not (web / rel).is_file()]
    for pattern in spec.get("required_globs", ()):
        if not any(path.is_file() for path in web.rglob(pattern)):
            missing.append(f"glob:{pattern}")
    manifest_path = root / str(spec["manifest"])
    if not manifest_path.is_file():
        missing.append(str(spec["manifest"]))
    if missing:
        raise RuntimeError(f"{tool_name} packaged web runtime is incomplete: " + ", ".join(missing))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"{tool_name} manifest is unreadable: {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError(f"{tool_name} manifest must contain a JSON object: {manifest_path}")
    return manifest


def prepare_tool_archive(repo_root: Path, tool_name: str, archive_path: Path) -> dict:
    """Create one deterministic consumer archive for exactly one web tool."""
    repo_root = repo_root.resolve()
    archive_path = archive_path.resolve()
    root = cinterforgeBuildsRootPath(repo_root) / "InteractiveFiction" / tool_name
    manifest = _validate_tool_root(root, tool_name)
    manifest_name = str(WEB_TOOLS[tool_name]["manifest"])
    entries: list[tuple[Path, str]] = [(root / manifest_name, f"{tool_name}/{manifest_name}")]
    for source in sorted((root / "Web").rglob("*"), key=lambda p: p.relative_to(root).as_posix().casefold()):
        if not source.is_file():
            continue
        rel_parts = source.relative_to(root).parts
        if any(part == ".DS_Store" or part.startswith("._") or part == "__MACOSX" for part in rel_parts):
            continue
        entries.append((source, f"{tool_name}/{source.relative_to(root).as_posix()}"))
    tool = {
        "manifest": manifest_name,
        "upstream_commit": str(manifest.get("commit") or ""),
        "version": str(manifest.get("version") or ""),
    }
    transport_manifest = {"schema": SCHEMA, "tools": {tool_name: tool}}
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    temp = archive_path.with_suffix(archive_path.suffix + ".tmp")
    temp.unlink(missing_ok=True)
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        info = zipfile.ZipInfo("third_party_web_tools.json")
        info.date_time = (2026, 1, 1, 0, 0, 0); info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, json.dumps(transport_manifest, indent=2, sort_keys=True) + "\n")
        for source, archive_entry in entries:
            info = zipfile.ZipInfo(archive_entry)
            info.date_time = (2026, 1, 1, 0, 0, 0); info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, source.read_bytes())
    temp.replace(archive_path)
    return {**transport_manifest, "archive": str(archive_path), "sha256": _sha256(archive_path)}


def prepare_archives(repo_root: Path, output_dir: Path) -> dict[str, dict]:
    """Prepare all tools independently so one tool change cannot dirty another archive."""
    return {name: prepare_tool_archive(repo_root, name, output_dir / archive_name(name)) for name in sorted(WEB_TOOLS)}


def _safe_extract(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(archive_path, "r") as zf:
        for info in zf.infolist():
            parts = PurePosixPath(info.filename).parts
            target = (destination / Path(*parts)).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"unsafe third-party web-tool archive path: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)


def _replace_directory(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + ".installing")
    old = destination.with_name(destination.name + ".old")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    shutil.copytree(source, staging)
    try:
        if destination.exists():
            destination.replace(old)
        try:
            staging.replace(destination)
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            if old.exists():
                old.replace(destination)
            raise
        shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def install_tool_archive(repo_root: Path, tool_name: str, archive_path: Path) -> dict:
    """Install exactly one packaged Web tree without touching maintainer Source."""
    repo_root = repo_root.resolve(); archive_path = archive_path.resolve()
    with tempfile.TemporaryDirectory(prefix=f"cinterforge_{tool_name.lower()}_") as td:
        extracted = Path(td); _safe_extract(archive_path, extracted)
        transport_path = extracted / "third_party_web_tools.json"
        if not transport_path.is_file():
            raise RuntimeError(f"third-party web-tool archive has no transport manifest: {archive_path}")
        transport = json.loads(transport_path.read_text(encoding="utf-8"))
        if transport.get("schema") != SCHEMA:
            raise RuntimeError(f"unsupported third-party web-tool archive schema: {transport.get('schema')!r}")
        tools = transport.get("tools") or {}
        if set(tools) != {tool_name}:
            raise RuntimeError(f"{tool_name} archive contains unexpected tools: {sorted(tools)}")
        source_root = extracted / tool_name
        _validate_tool_root(source_root, tool_name)
        destination_root = cinterforgeBuildsRootPath(repo_root) / "InteractiveFiction" / tool_name
        _replace_directory(source_root / "Web", destination_root / "Web")
        destination_root.mkdir(parents=True, exist_ok=True)
        manifest_name = str(WEB_TOOLS[tool_name]["manifest"])
        shutil.copy2(source_root / manifest_name, destination_root / manifest_name)
    return transport


def install_archives(repo_root: Path, archive_dir: Path) -> dict:
    installed = {}
    for tool_name in sorted(WEB_TOOLS):
        result = install_tool_archive(repo_root, tool_name, archive_dir / archive_name(tool_name))
        installed.update(result.get("tools") or {})
    return {"schema": SCHEMA, "tools": installed}

