#!/usr/bin/env python3
"""Maintain the packaged browser Graphviz runtime used by IFPlayer.

Only maintainer ``--update-data`` may invoke npm.  Ordinary CinterForge runtime
consumes the finished ``Builds/InteractiveFiction/GraphViz/Web`` tree, which is also included in
the shared third-party-web-tools package.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from ..engine.build_layout import graphviz_root
import shutil
import subprocess
from typing import Any
from cf.io.CinterHTTPS import download as download_https

GRAPHVIZ_WASM_PACKAGE = "@viz-js/viz"
GRAPHVIZ_WASM_VERSION = "3.30.0"
GRAPHVIZ_WASM_SCHEMA = "cinterforge.graphviz-wasm-web.v1"
GRAPHVIZ_WASM_LICENSE_URL = (
    f"https://raw.githubusercontent.com/mdaines/viz-js/release-viz-{GRAPHVIZ_WASM_VERSION}/LICENSE"
)


def _log(message: str) -> None:
    print(f"[graphviz-wasm] {message}", flush=True)


def graphviz_wasm_build_root(repo_root: Path) -> Path:
    return graphviz_root(Path(repo_root))


def graphviz_wasm_web_root(repo_root: Path) -> Path:
    return graphviz_wasm_build_root(repo_root) / "Web"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _package_manifest(web: Path) -> dict[str, Any]:
    package_json = web / "package.json"
    if not package_json.is_file():
        raise RuntimeError(f"Graphviz WASM package.json missing: {package_json}")
    package = json.loads(package_json.read_text(encoding="utf-8"))
    if str(package.get("name") or "") != GRAPHVIZ_WASM_PACKAGE:
        raise RuntimeError(f"unexpected Graphviz WASM package: {package.get('name')!r}")
    js_files = sorted(p.relative_to(web).as_posix() for p in web.rglob("*.js") if p.is_file())
    wasm_files = sorted(p.relative_to(web).as_posix() for p in web.rglob("*.wasm") if p.is_file())
    # @viz-js/viz 3.x is a WebAssembly Graphviz build, but current releases may
    # embed the WebAssembly payload in the generated JavaScript rather than ship
    # a sibling .wasm file.  The npm package itself is the consumer artifact; do
    # not impose an external-.wasm layout that upstream does not promise.
    if not js_files:
        raise RuntimeError(
            f"Graphviz WASM staged package is incomplete: js={len(js_files)} root={web}"
        )
    wasm_delivery = "external" if wasm_files else "embedded-js"
    # Consume the package through its declared browser/default entry point, not
    # an internal source filename.  @viz-js/viz 3.30.0 publishes dist/viz.js.
    entry = str(package.get("main") or "").strip()
    if entry.startswith("./"):
        entry = entry[2:]
    if not entry or not (web / entry).is_file():
        raise RuntimeError(
            f"Graphviz WASM declared entry point is missing: main={package.get('main')!r} root={web}"
        )
    return {
        "package": package,
        "entry": entry,
        "js_files": js_files,
        "wasm_files": wasm_files,
        "wasm_delivery": wasm_delivery,
    }


def _ensure_license_file(staging: Path, package: dict[str, Any]) -> list[str]:
    """Preserve the upstream license even when the npm tarball omits LICENSE.

    @viz-js/viz 3.30.0 declares MIT in package.json but its published npm
    payload currently omits the repository LICENSE file.  Maintainer
    update-data is allowed network access, so acquire the license from the
    version-pinned upstream release tag and include it in the consumer tree.
    """
    candidates = [
        p for p in staging.iterdir()
        if p.is_file() and p.name.casefold().startswith(("license", "licence"))
    ]
    if candidates:
        return sorted(p.relative_to(staging).as_posix() for p in candidates)

    declared = str(package.get("license") or "").strip()
    if declared.casefold() != "mit":
        raise RuntimeError(
            f"Graphviz WASM package has no bundled license and declares unexpected license {declared!r}"
        )

    target = staging / "LICENSE"
    _log(f"npm payload omitted LICENSE; retrieving pinned upstream license {GRAPHVIZ_WASM_LICENSE_URL}")
    try:
        # Validate the license before replacing its final staged path.
        import tempfile
        with tempfile.TemporaryDirectory(prefix="license-acquire-", dir=staging) as scratch:
            candidate = Path(scratch) / "LICENSE"
            download_https(GRAPHVIZ_WASM_LICENSE_URL, candidate, timeout=30)
            payload = candidate.read_bytes()
    except Exception as exc:
        raise RuntimeError(
            f"Graphviz WASM package omitted LICENSE and pinned upstream license retrieval failed: {exc}"
        ) from exc
    text = payload.decode("utf-8")
    if "MIT License" not in text or "Michael Daines" not in text:
        raise RuntimeError("Graphviz WASM pinned upstream LICENSE content failed validation")
    target.write_text(text.rstrip() + "\n", encoding="utf-8")
    return ["LICENSE"]


def graphviz_wasm_is_installed(repo_root: Path) -> bool:
    try:
        info = _package_manifest(graphviz_wasm_web_root(repo_root))
    except Exception:
        return False
    return str(info["package"].get("version") or "") == GRAPHVIZ_WASM_VERSION


def ensure_graphviz_wasm(
    repo_root: Path,
    *,
    refresh: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Acquire ``@viz-js/viz`` during update-data and stage a consumer-only Web tree."""
    repo = Path(repo_root).resolve()
    root = graphviz_wasm_build_root(repo)
    web = root / "Web"
    manifest_path = root / "graphviz_wasm.json"
    if graphviz_wasm_is_installed(repo) and not refresh and not force:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        _log(f"ready web={web}")
        return manifest

    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError("Graphviz WASM update-data producer requires npm; ordinary runtime does not")

    source = root / "Source"
    install_root = source / "npm"
    package_root = install_root / "node_modules" / "@viz-js" / "viz"
    staging = root / "Web.staging"
    if refresh or force:
        shutil.rmtree(install_root, ignore_errors=True)
    install_root.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env.setdefault("npm_config_audit", "false")
    env.setdefault("npm_config_fund", "false")
    command = [
        npm, "install", "--prefix", str(install_root), "--ignore-scripts", "--no-save", "--no-audit", "--no-fund",
        f"{GRAPHVIZ_WASM_PACKAGE}@{GRAPHVIZ_WASM_VERSION}",
    ]
    _log(f"installing {GRAPHVIZ_WASM_PACKAGE}@{GRAPHVIZ_WASM_VERSION}")
    subprocess.run(command, cwd=str(repo), env=env, check=True)
    if not package_root.is_dir():
        raise RuntimeError(f"npm did not stage Graphviz WASM package: {package_root}")

    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(package_root, staging)
    info = _package_manifest(staging)
    package = info["package"]
    license_files = _ensure_license_file(staging, package)

    shutil.rmtree(web, ignore_errors=True)
    staging.replace(web)
    manifest = {
        "schema": GRAPHVIZ_WASM_SCHEMA,
        "package": GRAPHVIZ_WASM_PACKAGE,
        "version": str(package.get("version") or GRAPHVIZ_WASM_VERSION),
        "source": "npm",
        "web_root": "Web",
        "entry": info["entry"],
        "js_files": info["js_files"],
        "wasm_files": info["wasm_files"],
        "wasm_delivery": info["wasm_delivery"],
        "package_json_sha256": _sha256(web / "package.json"),
        "license_files": license_files,
    }
    root.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _log(f"ready version={manifest['version']} web={web}")
    return manifest


def graphviz_wasm_runtime_root(repo_root: Path) -> Path:
    """Locate the installed consumer runtime in source or packaged execution.

    Source/update-data trees install under <repo>/Builds.  Packaged CinterForge
    workers are rooted inside the app bundle, while their downloaded product
    data lives under the native host's CINTERFORGE_*_STORAGE_ROOT (the Builds
    root itself).  Runtime must consume that installed product rather than
    looking for an impossible Contents/Resources/python/app/Builds tree.
    """
    for name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        value = str(os.environ.get(name, "") or "").strip()
        if value:
            return Path(value).expanduser().resolve() / "GraphvizWASM"
    return graphviz_wasm_build_root(repo_root)


def ensure_graphviz_wasm_for_runtime(repo_root: Path) -> dict[str, Any]:
    """Validate the already packaged runtime without ever invoking npm."""
    root = graphviz_wasm_runtime_root(repo_root)
    web = root / "Web"
    try:
        _package_manifest(web)
    except Exception as exc:
        raise RuntimeError(
            f"Graphviz WASM browser runtime is not installed at {web}; "
            "run maintainer --update-data or install the packaged third-party web tools"
        ) from exc
    manifest_path = root / "graphviz_wasm.json"
    return json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
