#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import unicodedata
from pathlib import Path, PurePosixPath


def normalized_text(value: str) -> str:
    return unicodedata.normalize("NFC", str(value))


def _identity(value: str, form: str) -> str:
    return unicodedata.normalize(form, str(value)).casefold()


def _unique_component_match(parent: Path, component: str) -> Path | None:
    children = list(parent.iterdir())
    stages = (
        ("canonical Unicode", lambda name: _identity(name, "NFC")),
        ("decomposed Unicode", lambda name: _identity(name, "NFD")),
    )
    for label, key_fn in stages:
        wanted = key_fn(component)
        matches = [child for child in children if key_fn(child.name) == wanted]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(repr(child.name) for child in matches)
            raise RuntimeError(
                f"ambiguous Unicode path component {component!r} below {parent} "
                f"using {label} matching: {names}"
            )
    return None


def resolve_existing_path(path: Path, *, require_exists: bool = False) -> Path:
    candidate = path.expanduser()
    if candidate.exists():
        return candidate.resolve()

    if candidate.is_absolute():
        resolved = Path(candidate.anchor)
        parts = candidate.parts[1:]
    else:
        resolved = Path.cwd()
        parts = candidate.parts

    for index, component in enumerate(parts):
        direct = resolved / component
        if direct.exists():
            resolved = direct
            continue
        if not resolved.is_dir():
            break
        match = _unique_component_match(resolved, component)
        if match is None:
            break
        resolved = match
    else:
        return resolved.resolve()

    unresolved = resolved.joinpath(*parts[index:]) if 'index' in locals() else candidate
    if require_exists:
        raise FileNotFoundError(
            f"path does not exist after Unicode-safe resolution: requested={candidate} resolved_prefix={resolved}"
        )
    return unresolved.resolve()


def normalized_archive_name(name: str) -> str:
    raw = str(name).replace("\\", "/")
    normalized = unicodedata.normalize("NFC", raw)
    path = PurePosixPath(normalized)
    if not normalized or normalized.startswith("/") or ".." in path.parts:
        raise ValueError(f"unsafe archive path: {name}")
    return path.as_posix()


def archive_identity(name: str) -> str:
    return normalized_archive_name(name).casefold()


def assistant_project_entries(repo_root: Path) -> list[dict[str, object]]:
    """Discover authored Assistant projects from Plugins, never generated Builds.

    A project is a direct child directory of Assistants. External projects are
    synced into that tree separately and are discovered the same way.
    """
    assistants_root = repo_root / "CinterForgePlugins" / "Assistants"
    if not assistants_root.is_dir():
        raise RuntimeError(f"Assistant source directory is missing: {assistants_root}")

    projects = []
    for project in sorted(assistants_root.iterdir(), key=lambda item: item.name.casefold()):
        if not project.is_dir() or project.name.startswith("."):
            continue
        relative = project.relative_to(repo_root).as_posix()
        projects.append({
            "relative": f"CinterForge/{relative}",
            "requested": project,
            "path": project.resolve(),
            "optional": False,
            "required": True,
            "available": True,
            "external": False,
            "assistant_id": project.name,
            "kind": "",
            "logical_root": "",
            "build_mirror": "",
        })
    if not projects:
        raise RuntimeError(f"No Assistant directories found: {assistants_root}")
    return projects
