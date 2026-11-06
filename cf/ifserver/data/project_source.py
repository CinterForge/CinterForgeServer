"""Resolve and build the authoritative source owned by one IF Project."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

SOURCE_SUFFIXES = {".inf", ".ni", ".i7", ".zil"}
GENERATED_SOURCE_COMPONENTS = {"cinterforgesource.inform"}


def _is_generated_source_copy(path: Path, source_root: Path) -> bool:
    """Return True for compiler wrappers that must never become Project Source authority."""
    relative_parts = {part.casefold() for part in path.relative_to(source_root).parts}
    return bool(relative_parts & GENERATED_SOURCE_COMPONENTS)
RUNTIME_SUFFIXES = {f".z{i}" for i in range(1, 9)} | {".zblorb"}


@dataclass(frozen=True)
class ProjectSource:
    kind: str
    source: Path
    source_root: Path


def _words(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", value.casefold())
        if token not in {"story", "the", "of", "a", "an", "and"}
    }


def _source_score(path: Path, source_root: Path, story_id: str) -> tuple[int, int, str]:
    relative = path.relative_to(source_root)
    parts = [part.casefold() for part in relative.parts]
    stem_words = _words(path.stem)
    story_words = _words(story_id.removeprefix("STORY-"))
    score = 0
    score += 20 * len(stem_words & story_words)
    if path.name.casefold() == "story.ni":
        score += 25
    if path.suffix.casefold() == ".zil" and path.parent.name.casefold() in path.stem.casefold():
        score += 50
    if any(part in {"tests", "test", "howto", "documentation", "examples", "example"} for part in parts):
        score -= 100
    if any(part in {"local", "extracted"} for part in parts[:-1]):
        score -= 10
    # Prefer the authored project/source nearest the Project Source root when
    # semantic identity is otherwise equal. This keeps generated/compiler copies
    # from silently outranking the maintained source.
    return score, -len(relative.parts), relative.as_posix().casefold()


def resolve_project_source(project: Path) -> ProjectSource:
    """Resolve exactly one maintained source entry point from Project/Source.

    Selection is format/data driven. We deliberately ignore test/example source
    bundled with libraries and rank candidates by stable story identity. If the
    best semantic score is tied, fail loudly rather than choosing arbitrarily.
    """
    project = Path(project).resolve()
    source_root = project / "Source"
    if not source_root.is_dir():
        raise RuntimeError(f"IF Project has no Source folder: {project}")

    candidates = [
        path
        for path in source_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in SOURCE_SUFFIXES
        and not _is_generated_source_copy(path, source_root)
    ]
    if not candidates:
        raise RuntimeError(f"IF Project has no supported source under {source_root}")

    ranked = sorted(
        ((_source_score(path, source_root, project.name), path) for path in candidates),
        key=lambda row: row[0],
        reverse=True,
    )
    best_score, best = ranked[0]
    semantic_score = best_score[:2]
    tied = [path for score, path in ranked if score[:2] == semantic_score]
    if len(tied) > 1:
        raise RuntimeError(
            f"IF Project source is ambiguous for {project.name}: "
            f"{[path.relative_to(source_root).as_posix() for path in tied]}"
        )

    suffix = best.suffix.casefold()
    kind = "inform7" if suffix in {".ni", ".i7"} else ("inform6" if suffix == ".inf" else "zil")
    return ProjectSource(kind=kind, source=best, source_root=source_root)


def source_tree_sha256(source_root: Path) -> str:
    """Hash the maintained IF source tree without machine-specific path data."""
    source_root = Path(source_root).resolve()
    digest = hashlib.sha256()
    files = sorted(
        path for path in source_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in SOURCE_SUFFIXES
        and not _is_generated_source_copy(path, source_root)
    )
    for path in files:
        relative = path.relative_to(source_root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def find_source_runtime(project: Path) -> Path | None:
    """Return a single intentional source-side runtime, if one exists."""
    source_root = Path(project).resolve() / "Source"
    if not source_root.is_dir():
        return None

    release = source_root / "Release"
    release_candidates = []
    if release.is_dir():
        release_candidates = [
            path for path in release.iterdir()
            if path.is_file() and path.suffix.casefold() in RUNTIME_SUFFIXES
        ]
    if len(release_candidates) == 1:
        return release_candidates[0]
    if len(release_candidates) > 1:
        raise RuntimeError(f"Project Source/Release contains multiple runtimes: {release_candidates}")

    # Historical ZIL repositories conventionally keep their curated binary in a
    # COMPILED folder beside the source. This is source provenance, not a hidden
    # product fallback, and lets the Project launch before a local rebuild.
    compiled_candidates = [
        path for path in source_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in RUNTIME_SUFFIXES
        and "compiled" in {part.casefold() for part in path.relative_to(source_root).parts[:-1]}
    ]
    if len(compiled_candidates) == 1:
        return compiled_candidates[0]
    if len(compiled_candidates) > 1:
        raise RuntimeError(f"Project Source contains multiple curated COMPILED runtimes: {compiled_candidates}")
    return None


def build_project_source_runtime(project: Path, output_root: Path) -> Path:
    """Prepare the Project runtime in disposable launch scratch.

    Inform source is compiled. ZIL is never compiled here: ZIL projects require
    a checked-in compiled runtime and use their source only for world-data mining.
    """
    resolved = resolve_project_source(project)
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    from cinter.ifserver.maintenance import update_data

    if resolved.kind == "inform7":
        output = output_root / f"{project.name}.zblorb"
        runtime = update_data.compile_inform7(resolved.source_root, resolved.source, output)
    elif resolved.kind == "inform6":
        output = output_root / f"{project.name}.z8"
        runtime = update_data.compile_inform6(resolved.source, output)
    elif resolved.kind == "zil":
        # ZIL is source-analysis input, not a source-build format in IFPlayer.
        # Historical ZIL projects must carry their already-compiled Z-machine
        # runtime. Build mines the ZIL for authored world structure while the
        # existing runtime remains executable authority.
        existing_runtime = find_source_runtime(project)
        if existing_runtime is None:
            raise RuntimeError(
                f"ZIL Project requires an existing compiled Z-machine story under Source/Release "
                f"or a Source/.../COMPILED folder: {project}. CinterForge does not compile ZIL."
            )
        output = output_root / existing_runtime.name
        shutil.copy2(existing_runtime, output)
        runtime = output
    else:
        raise RuntimeError(f"Unsupported IF Project source kind: {resolved.kind}")

    # This disposable receipt proves which current Project Source produced the
    # runtime. It contains only portable identity/hashes, never absolute paths.
    receipt = {
        "story_id": project.name,
        "source_kind": resolved.kind,
        "source_entry": resolved.source.relative_to(resolved.source_root).as_posix(),
        "source_tree_sha256": source_tree_sha256(resolved.source_root),
        "runtime_sha256": hashlib.sha256(Path(runtime).read_bytes()).hexdigest(),
    }
    (output_root / "SourceBuild.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return Path(runtime)
