"""Stable IFPlayer runtime code identity used to reject stale live processes."""
from __future__ import annotations

import hashlib
from pathlib import Path


def compute_code_signature() -> str:
    """Hash IFPlayer executable/presentation source that must match a live process.

    The signature is content-based so it is portable across users, checkout roots,
    app bundles, macOS, Windows, and Linux. Generated/runtime data is excluded.
    """
    # Implementation lives in Server/, but identity covers the complete IFPlayer
    # source tree so client/server source drift is still detected.
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.sha256()
    suffixes = {".py", ".js", ".css", ".html"}
    excluded_dirs = {"__pycache__", "data", "frobozz", "media"}
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.casefold() not in suffixes:
            continue
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if any(part in excluded_dirs for part in rel.parts[:-1]):
            continue
        files.append(path)
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(rel)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


# Each IFPlayer process captures this once at import/startup. If source files are
# replaced while that process remains alive, its identity intentionally stays old.
STARTUP_CODE_SIGNATURE = compute_code_signature()
