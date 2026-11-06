"""Canonical IFPlayer browser-resource path resolution.

Both standalone IFPlayer and CinterForge-embedded IFPlayer are served by the same
fixed-origin HTTP server.  This module owns the mapping from browser URL paths to
physical files so launch modes cannot drift into separate path contracts.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit


def _safe_child(root: Path, relative: str) -> Path | None:
    root = root.resolve()
    text = unquote(str(relative or "")).replace("\\", "/").lstrip("/")
    rel = Path(text)
    if not text or rel.is_absolute() or ".." in rel.parts:
        return None
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def resolve_ifplayer_http_path(request_target: str, publication_root: Path) -> Path | None:
    """Resolve one IFPlayer GET/HEAD request to its authoritative file.

    Resolution is deliberately publication-first.  ``_stage_static_browser_runtime``
    builds the exact portable tree consumed by both standalone IFPlayer and the
    CinterForge-embedded viewer; serving a different filesystem first was the
    source of the embedded and standalone and packaged/source drift.  Developer/source roots are
    fallback providers only when a resource was not staged.
    """
    path = urlsplit(str(request_target or "")).path or "/"
    publication_root = Path(publication_root).resolve()

    if path == "/rpg" or path == "/rpg/":
        path = "/rpg/index.html"

    # Active single-story resources historically appear as bare root names.
    # Normalize once at the server boundary; callers do not need launch-mode
    # conditionals and both embedded/standalone use this same mapping.
    if path in {"/map_shell.json", "/terrain.json", "/logical_graph.json", "/program.json", "/vocabulary.json", "/learnings.json"}:
        path = "/SVG" + path

    # TestingGrounds is editable project source while the authoring server is
    # running. Serve that directory in place so Creative autosave and the next
    # editor reload see the exact same files. Do not copy/stage this tree into
    # the publication: that creates a second snapshot which can immediately go
    # stale after testing_grounds.gltf is edited.
    if path.startswith("/Assets/TestingGrounds/"):
        # Use the asset subsystem's authoritative project-root resolver. Do not
        # infer the CinterForge checkout from this module's physical depth: the
        # server package can live at different depths in developer checkouts and
        # packaged installs, while asset_management already owns that contract.
        from cinter.ifserver.assets.asset_management import project_root
        testing_grounds_root = (
            project_root()
            / "Builds" / "InteractiveFiction" / "Assets" / "TestingGrounds"
        ).resolve()
        candidate = _safe_child(testing_grounds_root, path[len("/Assets/TestingGrounds/"):])
        return candidate if candidate and candidate.is_file() else None

    # The staged publication is the runtime contract.  This is what makes a
    # consumer install independent of repository layout and also ensures /Assets,
    # /rpg and /codeoss resolve identically in standalone and embedded launches.
    staged = _safe_child(publication_root, path.lstrip("/"))
    if staged and staged.is_file():
        return staged

    # Source/developer fallbacks.  They are intentionally secondary: a packaged
    # publication must never be shadowed by a different inferred Builds root.
    if path.startswith("/rpg/lib/"):
        libs_root = (Path(__file__).resolve().parents[2] / "Runtime" / "Libs").resolve()
        candidate = _safe_child(libs_root, path[len("/rpg/lib/"):])
        return candidate if candidate and candidate.is_file() else None

    if path.startswith("/rpg/"):
        rpg_root = (Path(__file__).resolve().parents[2] / "Runtime" / "Engine" / "CIF").resolve()
        candidate = _safe_child(rpg_root, path[len("/rpg/"):])
        return candidate if candidate and candidate.is_file() else None

    if path.startswith("/blockbench/"):
        # Blockbench is a packaged third-party Web runtime owned by Builds, not
        # by an individual story publication.  Serve it through the same fixed
        # IFPlayer origin so standalone and embedded Assets use one contract.
        from cinter.ifserver.maintenance.install.blockbench_install import blockbench_web_root
        candidate = _safe_child(Path(blockbench_web_root()), path[len("/blockbench/"):])
        return candidate if candidate and candidate.is_file() else None

    if path.startswith("/codeoss/extensions/cinterforge-if/"):
        from cinter.io.HopeFileIO import resource_path
        extension_root = (
            Path(resource_path("Code/IFPlayer/ifeditor.html")).resolve().parent
            / "Authoring" / "codeoss_extension"
        ).resolve()
        if extension_root.is_dir():
            candidate = _safe_child(extension_root, path[len("/codeoss/extensions/cinterforge-if/"):])
            if candidate and candidate.is_file():
                return candidate

    if path.startswith("/codeoss/"):
        from cinter.ifserver.maintenance.install.codeoss_install import codeoss_web_root
        candidate = _safe_child(Path(codeoss_web_root()), path[len("/codeoss/"):])
        return candidate if candidate and candidate.is_file() else None

    return None
