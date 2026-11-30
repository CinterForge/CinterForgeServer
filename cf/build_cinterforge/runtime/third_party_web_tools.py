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

from cf.io.CinterIO import cinterforgeBuildsRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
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


def tool_root(repo_root: Path, tool_name: str) -> Path:
    """Keep the legacy IFPlayer browser package separate from Terminal's Code fork."""
    from cf.ifserver.engine.build_layout import codeoss_root, if_tool_root
    return codeoss_root(repo_root) if tool_name == "CodeOSS" else if_tool_root(repo_root, tool_name)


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
    root = tool_root(repo_root, tool_name)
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
    scratch = tool_root(repo_root, tool_name).parent / "Intermediates" / "ResourceInstall"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"cinterforge_{tool_name.lower()}_", dir=scratch) as td:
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
        destination_root = tool_root(repo_root, tool_name)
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



def _retained_resource_mismatch(root: Path, tool_name: str, expected: dict[Path, str]) -> str | None:
    """Verify consumer bytes; tolerate only unlisted regular macOS Finder metadata."""
    try:
        web = root / "Web"
        if root.is_symlink() or web.is_symlink():
            return "resource root or Web is a symbolic link"
        _validate_tool_root(root, tool_name)
        actual = {Path(WEB_TOOLS[tool_name]["manifest"])}
        for path in web.rglob("*"):
            rel = path.relative_to(root)
            if path.is_symlink():
                return f"unexpected symbolic link: {rel}"
            if path.is_dir():
                continue
            if not path.is_file():
                return f"unexpected non-regular resource: {rel}"
            if sys.platform == "darwin" and path.name == ".DS_Store" and rel not in expected:
                continue
            actual.add(rel)
        missing = sorted(str(rel) for rel in set(expected) - actual)
        extra = sorted(str(rel) for rel in actual - set(expected))
        if missing or extra:
            return (f"inventory mismatch (missing {len(missing)}: {missing[:8]}, "
                    f"extra {len(extra)}: {extra[:8]})")
        resolved_root = root.resolve()
        for rel, digest in expected.items():
            path = root / rel
            if (path.is_symlink() or not path.is_file()
                    or not path.resolve().is_relative_to(resolved_root)):
                return f"unsafe or missing resource: {rel}"
            if _sha256(path) != digest:
                return f"SHA-256 mismatch: {rel}"
        return None
    except (OSError, RuntimeError, ValueError) as exc:
        return str(exc)


def sync_retained_archives(repo_root: Path, archive_dir: Path, *, operation: str, source_storage: Path | None = None) -> None:
    """Setup installs owner archives; Build checks them; Stage copies verified Web bytes.

    The enclosing RuntimeEnv verifies every archive against its immutable SHA256
    inventory. Compare actual installed member bytes to that archive, not mtime.
    Preserve tool Source trees and do not invoke upstream build or network code.
    """
    if operation not in {"setup", "verify", "stage"}:
        raise ValueError(f"Invalid IF resource operation: {operation}")
    if operation == "stage" and source_storage is None:
        raise ValueError("Stage requires the retained Setup storage root")
    for name, spec in sorted(WEB_TOOLS.items()):
        archive_path = archive_dir / archive_name(name)
        destination = tool_root(repo_root, name)
        with zipfile.ZipFile(archive_path) as archive:
            expected = {}
            for member in archive.infolist():
                path = PurePosixPath(member.filename)
                if member.is_dir():
                    continue
                if member.filename == "third_party_web_tools.json":
                    continue
                if (path.is_absolute() or ".." in path.parts or "\\" in member.filename
                        or ":" in member.filename or path.as_posix() != member.filename
                        or len(path.parts) < 2 or path.parts[0] != name
                        or (path.parts[1] != "Web" and tuple(path.parts[1:]) != (spec["manifest"],))):
                    raise RuntimeError(f"Unsafe IF resource member: {member.filename}")
                rel = Path(*path.parts[1:])
                if rel in expected:
                    raise RuntimeError(f"Duplicate IF resource: {member.filename}")
                with archive.open(member) as stream:
                    expected[rel] = hashlib.file_digest(stream, "sha256").hexdigest()
            manifest = json.loads(archive.read("third_party_web_tools.json"))
            if manifest.get("schema") != SCHEMA or set(manifest.get("tools", {})) != {name}:
                raise RuntimeError(f"Invalid IF resource archive: {archive_path}")
        mismatch = _retained_resource_mismatch(destination, name, expected)
        if mismatch is None:
            print(f"[IF Resources] Current: {name}", flush=True)
            continue
        if operation == "verify":
            raise RuntimeError(f"IF Resources missing or changed: {destination}: {mismatch}; run Setup")
        print(f"[IF Resources] {name}: {mismatch}", flush=True)
        if operation == "setup":
            install_tool_archive(repo_root, name, archive_path)
        else:
            source = source_storage / "InteractiveFiction" / destination.name
            source_mismatch = _retained_resource_mismatch(source, name, expected)
            if source_mismatch is not None:
                raise RuntimeError(f"Retained IF Resources missing or changed: {source}: {source_mismatch}; run Setup")
            _replace_directory(source / "Web", destination / "Web")
            shutil.copy2(source / spec["manifest"], destination / spec["manifest"])
        mismatch = _retained_resource_mismatch(destination, name, expected)
        if mismatch is not None:
            raise RuntimeError(f"IF Resources verification failed: {destination}: {mismatch}")
        print(f"[IF Resources] {operation}: {name} ({len(expected)} files)", flush=True)
