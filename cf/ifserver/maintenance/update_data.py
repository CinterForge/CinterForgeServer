#!/usr/bin/env python3
"""Interactive Fiction lifecycle producer.

Setup prepares dependencies; Build generates source-backed candidates and the
existing legacy Starter Pack; Test executes acceptance. Native Inform 7
candidates are separate from the historical Z-machine catalog, graph and card
pipeline. They must not be passed to legacy binary analysis or replace an
accepted Story/Play product before the downstream consumers support them.
"""
from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
from cf.ifserver.data.project_paths import authored_root

from ..engine.process_launch import run_process

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import struct
import sys
import tarfile
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from cf.io.CinterHTTPS import download as download_https
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

# Establish the package roots before importing the modular IF subsystem.  This
# script is executed directly by setup/update-data, so Python otherwise starts
# with only build_cinterforge/ on sys.path.
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_DIR = SCRIPT_DIR.parents[2]
REPO_ROOT_DEFAULT = SERVER_DIR.parent
for candidate in (str(SERVER_DIR), str(REPO_ROOT_DEFAULT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

import importlib

from cf.ifserver.engine.build_layout import builds_root, codeoss_root, graphviz_root, if_intermediates_root
from cf.ifserver.data.world_data import normalize_with_authored, apply_to_graph
from cf.ifserver.maintenance.install.blockbench_install import ensure_blockbench
from cf.ifserver.maintenance.install.bocfel_wasm_install import ensure_bocfel_wasm
from cf.ifserver.maintenance.install.codeoss_install import ensure_codeoss, ensure_codeoss_test_node
from cf.ifserver.maintenance.graphviz_wasm_install import ensure_graphviz_wasm
from cf.ifserver.settings import SETTINGS_DIR as IFPLAYER_SETTINGS_DIR, runtime_value, zmachine_suffixes

# Do not import the full traversal engine during update-data startup.  Most
# maintainer runs already have a usable static graph and presentation and should
# only verify/reuse those durable artifacts.  Load the engine lazily only for a
# title whose initial graph/output is genuinely missing.
from cf.ifserver.engine.build_layout import if_browser_code_root

def _load_if_graph_api():
    module = importlib.import_module("cf.ifserver.main")
    return module.PIPELINE_REVISION, module.prepare_canonical_if_graph


def _retire_changed_source_graph(
    repo: Path, graph_dir: Path, runtime: Path, staged_story_dir: Path, *, story_id: str,
) -> bool:
    """Retain incompatible runtime-bound graph state before a source-owned rebuild.

    A freshly compiled local story is authoritative.  Its old graph and VM
    checkpoints cannot be attached to different runtime bytes.  Keep compatible
    graphs and all unrelated stories untouched; preserve the old state outside
    product staging rather than requiring manual deletion or publishing it.
    """
    canonical = graph_dir / "canonical_graph.json"
    if not canonical.is_file():
        return False
    saved = json.loads(canonical.read_text(encoding="utf-8"))
    if not isinstance(saved, dict):
        raise RuntimeError(f"{story_id}: canonical graph JSON is not an object")
    saved_story = str(saved.get("story_id") or "").strip()
    if saved_story and saved_story != story_id:
        raise RuntimeError(f"{story_id}: canonical graph belongs to {saved_story}")
    previous_sha = str(saved.get("runtime_sha256") or "").strip()
    current_sha = sha256(runtime)
    if not previous_sha or previous_sha == current_sha:
        return False

    retained_root = if_intermediates_root(repo) / "RetainedGraphs" / story_id
    retained_root.mkdir(parents=True, exist_ok=True)
    retained = Path(tempfile.mkdtemp(prefix="runtime-", dir=retained_root))
    shutil.copy2(canonical, retained / canonical.name)
    # The former runtime may still be staged. Preserve it when available,
    # but do not pretend it can be recovered after an earlier failed rebuild.
    if staged_story_dir.is_dir():
        for candidate in staged_story_dir.iterdir():
            if (candidate.is_file() and candidate.suffix.casefold() in Z_SUFFIXES
                    and sha256(candidate) == previous_sha):
                shutil.copy2(candidate, retained / candidate.name)
                break
    # These files contain old VM state, not reusable presentation assets.
    for name in ("automated_traversal.json", "traversal_resume.json", "TraversalState"):
        checkpoint = graph_dir / name
        if checkpoint.exists():
            shutil.move(str(checkpoint), str(retained / name))
    log(
        f"{story_id}: source-owned runtime changed "
        f"{previous_sha[:12]} -> {current_sha[:12]}; "
        f"retained incompatible graph/checkpoint at {retained}"
    )
    return True


def _reuse_existing_graph_report(graph_dir: Path, *, expected_runtime_sha256: str = "") -> dict[str, Any] | None:
    required = [
        graph_dir / "canonical_graph.json",
        graph_dir / "z_structure.json",
        graph_dir / "ifplayer.html",
        graph_dir / "SVG" / "ifplayer.svg",
    ]
    if not all(path.is_file() for path in required):
        return None
    try:
        graph = json.loads(required[0].read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(graph, dict):
        return None
    if expected_runtime_sha256:
        graph_runtime_sha256 = str(graph.get("runtime_sha256") or "").strip()
        if graph_runtime_sha256 != expected_runtime_sha256:
            return None
    analysis = graph.get("analysis") if isinstance(graph.get("analysis"), dict) else {}
    semantic = graph.get("semantic") if isinstance(graph.get("semantic"), dict) else {}
    property_semantics = graph.get("property_semantics")
    if not isinstance(property_semantics, dict):
        property_semantics = analysis.get("property_semantics") if isinstance(analysis.get("property_semantics"), dict) else {}
    return {
        "state_count": int(analysis.get("traversal_state_count") or 0),
        "transition_count": int(analysis.get("traversal_transition_count") or 0),
        "exploration_status": str(analysis.get("exploration_status") or "existing"),
        "game_completed": bool(analysis.get("game_completed", False)),
        "truncated": bool(analysis.get("truncated", False)),
        "static_object_count": int(analysis.get("static_object_count") or 0),
        "static_property_count": int(analysis.get("static_property_count") or 0),
        "structural_room_count": int(analysis.get("structural_room_count") or 0),
        "structural_exit_count": int(analysis.get("structural_exit_count") or 0),
        "property_semantics": property_semantics,
        "pipeline_revision": str(graph.get("pipeline_revision") or analysis.get("runtime_pipeline_revision") or "existing"),
    }


SHEET_NAME = "Playable Z + Inform"

# IF Archive groups a number of translated/non-English Z-machine titles beneath
# language-named path segments.  The Starter Pack is English-only for now so the
# automated parser/traversal can rely on one interaction language.  Authored
# workbook metadata takes precedence when present; this path check is only a
# deterministic fallback for catalogs that predate the language column.
NON_ENGLISH_ARCHIVE_LANGUAGE_SEGMENTS = {
    "czech",
    "danish",
    "dutch",
    "finnish",
    "french",
    "german",
    "italian",
    "norwegian",
    "polish",
    "portuguese",
    "russian",
    "spanish",
    "swedish",
}
Z_SUFFIXES = zmachine_suffixes()
SOURCE_SUFFIXES = {".inf", ".ni", ".i7", ".zil"}
TEXT_SOURCE_NAMES = {"source.txt", "story.txt"}
ARCHIVE_SUFFIXES = (".zip", ".tar.gz", ".tgz", ".tar")
USER_AGENT = "CinterForge-InteractiveFiction/2.0"
STARTER_PAYLOAD_FOLDER = runtime_value("starter_pack_folder")


def log(message: str) -> None:
    print(f"[interactive_fiction] {message}", flush=True)


def slug(value: str, limit: int = 48) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")
    return (text[:limit].rstrip("-") or "Story")


def story_card_id(title: str) -> str:
    return f"STORY-{slug(title)}"


def request_url(url: str) -> str:
    url = url.strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.netloc.casefold() == "github.com" and "/blob/" in parsed.path:
        before, after = parsed.path.split("/blob/", 1)
        url = urllib.parse.urlunsplit(
            ("https", "raw.githubusercontent.com", f"/{before.strip('/')}/{after}", parsed.query, "")
        )
        parsed = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(urllib.parse.unquote(parsed.path), safe="/%:@")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def download(url: str, destination: Path, force: bool = False) -> Path:
    if destination.is_file() and destination.stat().st_size and not force:
        return destination
    if os.environ.get("CINTERFORGE_IF_OFFLINE") == "1" and urllib.parse.urlsplit(url).scheme != "file":
        raise RuntimeError(f"Missing retained IF input: {destination}; run Setup before Build")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_suffix(destination.suffix + ".download")
    temp_path.unlink(missing_ok=True)
    normalized = request_url(url)
    if urllib.parse.urlsplit(normalized).scheme == "https":
        download_https(normalized, temp_path, timeout=120, headers={"User-Agent": USER_AGENT})
    else:
        request = urllib.request.Request(normalized, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response, temp_path.open("wb") as target:
            shutil.copyfileobj(response, target)
    if not temp_path.is_file() or temp_path.stat().st_size <= 0:
        raise RuntimeError(f"empty download: {url}")
    temp_path.replace(destination)
    log(f"downloaded {url} -> {destination}")
    return destination


def _archive_members(container: Path) -> list[tuple[str, bytes]]:
    members: list[tuple[str, bytes]] = []
    lower = container.name.casefold()
    if lower.endswith(".zip"):
        with zipfile.ZipFile(container) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    members.append((info.filename, archive.read(info)))
    elif lower.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(container, "r:*") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle:
                    members.append((member.name, handle.read()))
    return members


def extract_archive(container: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []
    for member_name, data in _archive_members(container):
        relative = Path(member_name)
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"unsafe archive member in {container}: {member_name}")
        output = out_dir / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
        results.append(output)
    return results


def extract_single_z(container: Path, out_dir: Path) -> Path | None:
    found: list[tuple[str, bytes]] = []
    for member_name, data in _archive_members(container):
        if Path(member_name).suffix.casefold() in Z_SUFFIXES:
            found.append((Path(member_name).name, data))
    if not found:
        return None

    selected: tuple[str, bytes]
    if len(found) == 1:
        selected = found[0]
    else:
        stems = {Path(name).stem.casefold() for name, _ in found}
        if len(stems) != 1:
            raise RuntimeError(
                f"{container} contains multiple distinct Z-machine payloads: "
                f"{[name for name, _ in found]}"
            )

        # A ZBlorb is the same Z-machine story wrapped with its resources.  When an
        # archive contains both the plain story and exactly one ZBlorb for the same
        # stem, prefer the resource-bearing ZBlorb.  This is deterministic and keeps
        # images/sound that would be lost by choosing the bare .zN file.
        resource_candidates = [
            item for item in found if Path(item[0]).suffix.casefold() in {".zblorb", ".zlb"}
        ]
        if len(resource_candidates) == 1:
            selected = resource_candidates[0]
        else:
            raise RuntimeError(
                f"{container} contains multiple Z-machine payloads for the same story "
                f"but no unique resource-bearing payload: {[name for name, _ in found]}"
            )

    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / selected[0]
    output.write_bytes(selected[1])
    return output


def ensure_jpeg(path: Path) -> None:
    from PIL import Image

    with Image.open(path) as image:
        image.load()
        image.convert("RGB").save(path, format="JPEG", quality=92)


def _placeholder_cover(path: Path, title: str) -> None:
    """Create a deterministic local cover when a catalog image URL is unavailable.

    Artwork is presentation data, not a reason to abort acquisition of an otherwise
    valid story.  The placeholder is intentionally simple and contains only the
    story title plus CinterForge Interactive Fiction branding.
    """
    from PIL import Image, ImageDraw, ImageFont

    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (720, 1000), (28, 28, 32))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    margin = 64
    max_chars = 34
    words = str(title or "Interactive Fiction").split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = word if not current else f"{current} {word}"
        if len(candidate) > max_chars and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    y = 390
    for line in lines[:6]:
        draw.text((margin, y), line, fill=(240, 240, 240), font=font)
        y += 34
    draw.text((margin, 850), "CinterForge Interactive Fiction", fill=(180, 180, 180), font=font)
    image.save(path, format="JPEG", quality=92)


def if_artwork_root() -> Path:
    """Return the persistent IF cover library, independent of developer Builds."""
    from cf.io.CinterIO import application_root

    return application_root() / "Assets" / "IFArtwork"


def download_cover(url: str, destination: Path, title: str, force: bool = False) -> dict[str, Any]:
    """Download and validate cover art without allowing a bad CDN response to kill --update-data."""
    candidates: list[str] = []
    if url:
        candidates.append(url)
        parsed = urllib.parse.urlsplit(url)
        if parsed.netloc.casefold() == "ifdb.org" and parsed.path.casefold().endswith("/coverart"):
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if "thumbnail" in query:
                query.pop("thumbnail", None)
                full_query = urllib.parse.urlencode(query, doseq=True)
                full = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, full_query, parsed.fragment))
                if full not in candidates:
                    candidates.append(full)

    if os.environ.get("CINTERFORGE_IF_OFFLINE") == "1":
        if destination.is_file():
            ensure_jpeg(destination)
            return {"status": "cached", "url": ""}
        _placeholder_cover(destination, title)
        return {"status": "placeholder", "url": "", "reason": "offline authored build; no retained cover"}
    errors: list[str] = []
    for candidate in candidates:
        try:
            # Never preserve a previously cached non-image response.
            if destination.exists():
                try:
                    ensure_jpeg(destination)
                    if not force:
                        return {"status": "cached", "url": candidate}
                except Exception:
                    destination.unlink(missing_ok=True)
            download(candidate, destination, force=True)
            ensure_jpeg(destination)
            return {"status": "downloaded", "url": candidate}
        except Exception as exc:
            errors.append(f"{candidate}: {exc}")
            destination.unlink(missing_ok=True)
            log(f"WARNING: cover download was not a usable image for {title}: {candidate}: {exc}")

    _placeholder_cover(destination, title)
    log(f"WARNING: using generated placeholder cover for {title}; attempted {len(candidates)} URL(s)")
    return {"status": "placeholder", "url": "", "errors": errors}


def _starter_pack_language_eligibility(row: dict[str, Any]) -> tuple[bool, str]:
    """Return whether a curated IF row is eligible for the English Starter Pack.

    Prefer explicit catalog data.  Older workbooks do not yet carry language
    metadata, so IF Archive's language collection path is used as a deterministic
    fallback.  This is intentionally title-agnostic.
    """
    eligible_text = str(row.get("starter_pack_eligible") or "").strip().casefold()
    if eligible_text in {"no", "false", "0", "exclude", "excluded"}:
        return False, "starter_pack_eligible=no"

    language = str(row.get("language") or row.get("story_language") or "").strip()
    if language:
        normalized = language.casefold().replace("_", "-")
        if normalized not in {"english", "en", "en-us", "en-gb"}:
            return False, f"language={language}"
        return True, f"language={language}"

    runtime_url = str(row.get("playback_or_download_url") or "").strip()
    try:
        from urllib.parse import urlparse
        path_parts = {part.casefold() for part in Path(urlparse(runtime_url).path).parts}
    except Exception:
        path_parts = set()
    language_segments = sorted(path_parts & NON_ENGLISH_ARCHIVE_LANGUAGE_SEGMENTS)
    if language_segments:
        return False, f"IF Archive language collection={language_segments[0]}"

    return True, "legacy catalog: no non-English language marker"


def load_rows(path: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, str]]]:
    from cf.build_cinterforge.common.input_csv import load_csv_workbook

    workbook = load_csv_workbook(path)
    if SHEET_NAME not in workbook.sheetnames:
        raise RuntimeError(f"missing sheet {SHEET_NAME}: {path}")
    raw = list(workbook[SHEET_NAME].iter_rows(values_only=True))
    headers = [str(value or "").strip() for value in raw[0]]
    required = {
        "query_title",
        "ifdb_title",
        "author",
        "genre",
        "playback_or_download_url",
        "file_name",
        "file_type",
        "image_thumbnail_url",
    }
    missing = required - set(headers)
    if missing:
        raise RuntimeError(f"IF workbook missing columns: {sorted(missing)}")
    rows: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for values in raw[1:]:
        row = {headers[i]: values[i] for i in range(min(len(headers), len(values))) if headers[i]}
        title = str(row.get("ifdb_title") or row.get("query_title") or "").strip()
        if not title:
            continue
        eligible, reason = _starter_pack_language_eligibility(row)
        if not eligible:
            excluded.append({"title": title, "reason": reason})
            continue
        rows.append(row)

    rights: dict[str, dict[str, Any]] = {}
    if "tier1_all_commercial_signals" in workbook.sheetnames:
        rights_raw = list(workbook["tier1_all_commercial_signals"].iter_rows(values_only=True))
        rights_headers = [str(value or "").strip() for value in rights_raw[0]]
        for values in rights_raw[1:]:
            item = {
                rights_headers[i]: values[i]
                for i in range(min(len(rights_headers), len(values)))
                if rights_headers[i]
            }
            key = str(item.get("ifdb_id") or "").strip()
            if key:
                rights[key] = item
    return rows, rights, excluded


def merge_registered_local_stories(repo: Path, rows: list[dict[str, Any]], *, source_ids: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """Add first-party/local-source stories declared by the IF story registry.

    The workbook remains the acquisition catalog for external titles.  A registered
    story may additionally declare repo-relative maintainer source/runtime paths;
    when both are present, that story participates in --update-data without being
    duplicated in the external-download spreadsheet.
    """
    from cf.ifserver.data.story_registry import story_specs

    def runtime_display_path(runtime: Path) -> str:
        """Describe a runtime using its owning source or shared Builds root."""
        resolved = runtime.resolve()
        shared_builds = builds_root(repo).resolve()
        if resolved.is_relative_to(shared_builds):
            return (Path("Builds") / resolved.relative_to(shared_builds)).as_posix()
        repository = repo.resolve()
        if resolved.is_relative_to(repository):
            return resolved.relative_to(repository).as_posix()
        raise RuntimeError(f"registered story runtime is outside source and Builds roots: {runtime}")

    merged = list(rows)
    existing_ids = {
        story_card_id(str(row.get("ifdb_title") or row.get("query_title") or "").strip())
        for row in merged
        if str(row.get("ifdb_title") or row.get("query_title") or "").strip()
    }
    for spec in story_specs():
        if spec.story_id in existing_ids or spec.story_id in source_ids:
            continue
        source_archive_rel = str(spec.maintainer_source_archive or "").strip()
        runtime_rel = str(spec.maintainer_runtime or "").strip()
        if not source_archive_rel and not runtime_rel:
            continue
        if not source_archive_rel or not runtime_rel:
            raise RuntimeError(
                f"{spec.alias}: registered maintainer story requires both maintainer_source_archive "
                "and maintainer_runtime"
            )
        def registered_build_path(value: str) -> Path:
            relative = Path(value)
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError(f"{spec.alias}: invalid registered maintainer path: {value}")
            if relative.parts and relative.parts[0] == "Projects":
                from cf.ifserver.data.project_paths import story_root
                authority = story_root().resolve()
                resolved = authority.joinpath(*relative.parts[1:]).resolve()
            elif relative.parts and relative.parts[0] == "Builds":
                authority = builds_root(repo).resolve()
                resolved = authority.joinpath(*relative.parts[1:]).resolve()
            else:
                authority = repo.resolve()
                resolved = (authority / relative).resolve()
            if not resolved.is_relative_to(authority):
                raise RuntimeError(f"{spec.alias}: registered maintainer path escapes authority root: {value}")
            return resolved

        source_candidates = [registered_build_path(source_archive_rel)]
        runtime_candidates = [registered_build_path(runtime_rel)]

        source_archive = next(
            (path for path in source_candidates if path.exists() and (path.is_file() or path.is_dir())),
            source_candidates[0],
        )
        runtime = next((path for path in runtime_candidates if path.is_file()), runtime_candidates[0])
        source_exists = source_archive.exists() and (source_archive.is_file() or source_archive.is_dir())
        runtime_exists = runtime.is_file()
        using_installed_product_runtime = False

        # A maintainer source archive is authoritative source input; its previous
        # compiler output is only one possible prebuilt runtime.  update-data is
        # allowed to rebuild that output, and a normal full product publish/setup
        # already stages the consumer runtime under the Starter Pack.  Do not
        # reject a perfectly valid maintainer checkout merely because the source
        # tree's Build/output.z* was cleaned.  Prefer the explicit maintainer
        # runtime when present, otherwise reuse the single staged product runtime
        # for this same STORY as the validated prebuilt/resume anchor.
        if source_exists and not runtime_exists:
            staged_story_dir = (
                builds_root(repo)
                / "InteractiveFiction"
                / "Intermediates"
                / "ProductStaging"
                / "Interactive Fiction Starter Pack"
                / "Products"
                / spec.story_id
                / "Story"
            )
            staged_candidates = sorted(
                (
                    path
                    for path in staged_story_dir.iterdir()
                    if path.is_file() and path.suffix.casefold() in Z_SUFFIXES
                ),
                key=lambda path: path.name.casefold(),
            ) if staged_story_dir.is_dir() else []
            if len(staged_candidates) == 1:
                runtime = staged_candidates[0]
                runtime_exists = True
                log(
                    f"{spec.alias}: maintainer compiler output is absent; using staged product runtime "
                    f"{runtime_display_path(runtime)} while rebuilding from {source_archive_rel}"
                )
            elif len(staged_candidates) > 1:
                raise RuntimeError(
                    f"{spec.alias}: maintainer compiler output is absent and staged product runtime is ambiguous: "
                    + ", ".join(str(path) for path in staged_candidates)
                )

        if not source_exists and not runtime_exists:
            # Consumer/teammate machines do not have maintainer-only source trees.
            # The published Starter Pack is the authoritative product input there.
            # If that product already contains exactly one runtime for this
            # registered story, keep the story in --update-data and reuse that
            # runtime without pretending the maintainer source is available.
            staged_story_dir = (
                builds_root(repo)
                / "InteractiveFiction"
                / "Intermediates"
                / "ProductStaging"
                / "Interactive Fiction Starter Pack"
                / "Products"
                / spec.story_id
                / "Story"
            )
            staged_candidates = sorted(
                (
                    path
                    for path in staged_story_dir.iterdir()
                    if path.is_file() and path.suffix.casefold() in Z_SUFFIXES
                ),
                key=lambda path: path.name.casefold(),
            ) if staged_story_dir.is_dir() else []
            if len(staged_candidates) == 1:
                runtime = staged_candidates[0]
                runtime_exists = True
                using_installed_product_runtime = True
                log(
                    f"{spec.alias}: maintainer source/runtime not staged; using installed Starter Pack runtime "
                    f"{runtime_display_path(runtime)}"
                )
            elif len(staged_candidates) > 1:
                raise RuntimeError(
                    f"{spec.alias}: maintainer source/runtime is absent and installed Starter Pack runtime is ambiguous: "
                    + ", ".join(str(path) for path in staged_candidates)
                )
            else:
                log(
                    f"{spec.alias}: registered maintainer story is not staged on this machine and no installed "
                    f"Starter Pack runtime is available; skipping ({source_archive_rel}, {runtime_rel})"
                )
                continue
        if source_exists and not runtime_exists:
            # Source-only project is handled by local project discovery below.
            continue
        if source_exists != runtime_exists and not using_installed_product_runtime:
            missing_label = "runtime" if source_exists else "source archive"
            missing_path = runtime if source_exists else source_archive
            raise RuntimeError(
                f"{spec.alias}: registered maintainer story is only partially staged; "
                f"missing {missing_label}: {missing_path}"
            )
        computed = story_card_id(spec.title)
        if computed != spec.story_id:
            raise RuntimeError(
                f"{spec.alias}: registered maintainer story ID mismatch; registry={spec.story_id} "
                f"computed={computed}. Fix the registry title/ID rather than silently changing identity."
            )
        merged.append(
            {
                "query_title": spec.title,
                "ifdb_title": spec.title,
                "author": spec.author or "CinterForge",
                "genre": spec.genre or "Interactive Fiction",
                "ifdb_tags": "Inform 7; local first-party source",
                "playback_or_download_url": runtime.as_uri(),
                "file_name": runtime.name,
                "file_type": runtime.suffix.lstrip("."),
                "image_thumbnail_url": "",
                "libfizmo_compatible": "yes",
                "inform_source_found": "yes" if source_exists else "no",
                "inform_source_file": (spec.maintainer_source_file or "story.ni") if source_exists else "",
                "inform_source_url": source_archive.as_uri() if source_exists else "",
                "inform_system": "Inform 7" if source_exists else "",
                "_catalog_source": "story_registry",
            }
        )
        existing_ids.add(spec.story_id)
        runtime_display = runtime_display_path(runtime)
        source_display = source_archive_rel if source_exists else "installed-product-runtime-only"
        log(
            f"registered local story: alias={spec.alias} story={spec.story_id} "
            f"runtime={runtime_display} source={source_display}"
        )
    return merged


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _zmachine_payload_from_blorb(path: Path) -> bytes:
    """Return the embedded ZCOD payload from a Blorb file."""
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"FORM" or data[8:12] != b"IFRS":
        raise RuntimeError(f"Z-machine validation failed: invalid Blorb FORM/IFRS container: {path}")

    form_size = int.from_bytes(data[4:8], "big")
    if form_size + 8 > len(data):
        raise RuntimeError(f"Z-machine validation failed: truncated Blorb container: {path}")

    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset:offset + 4]
        chunk_size = int.from_bytes(data[offset + 4:offset + 8], "big")
        payload_start = offset + 8
        payload_end = payload_start + chunk_size
        if payload_end > len(data):
            raise RuntimeError(f"Z-machine validation failed: truncated Blorb chunk in {path}")
        if chunk_id == b"ZCOD":
            if chunk_size < 64:
                raise RuntimeError(f"Z-machine validation failed: ZCOD chunk too small: {path}")
            return data[payload_start:payload_end]
        offset = payload_end + (chunk_size & 1)

    raise RuntimeError(f"Z-machine validation failed: Blorb contains no ZCOD executable: {path}")


def _zmachine_declared_file_length(header: bytes, actual_length: int) -> int:
    version = header[0]
    units = int.from_bytes(header[0x1A:0x1C], "big")
    if units == 0:
        return actual_length
    multiplier = 2 if version <= 3 else 4 if version <= 5 else 8
    return units * multiplier


def validate_zmachine(path: Path) -> dict[str, Any]:
    """Validate a story structurally enough to reject bogus compiler output.

    This is intentionally stronger than checking a filename/header byte.  It
    validates the VM version, declared length, required header table pointers,
    initial PC, static-memory boundary, and the standard story checksum when the
    compiler supplied one.  Runtime libfizmo execution remains the application
    integration test, but a source build cannot enter DLC packaging unless this
    structural Z-machine test passes.
    """
    if not path.is_file() or path.stat().st_size < 64:
        raise RuntimeError(f"Z-machine validation failed: file missing/too small: {path}")

    expected = path.suffix.casefold()
    payload = _zmachine_payload_from_blorb(path) if expected in (".zblorb", ".zlb") else path.read_bytes()
    if len(payload) < 64:
        raise RuntimeError(f"Z-machine validation failed: executable payload too small: {path}")
    header = payload[:64]
    version = header[0]
    if version < 1 or version > 8:
        raise RuntimeError(f"Z-machine validation failed: invalid header version {version}: {path}")

    if expected.startswith(".z") and expected not in (".zblorb", ".zlb") and len(expected) == 3:
        suffix_version = int(expected[-1])
        if suffix_version != version:
            raise RuntimeError(
                f"Z-machine validation failed: extension {expected} disagrees with header V{version}: {path}"
            )

    declared_length = _zmachine_declared_file_length(header, len(payload))
    if declared_length > len(payload):
        raise RuntimeError(
            f"Z-machine validation failed: header declares {declared_length} bytes but payload has {len(payload)}: {path}"
        )

    # Required addresses from the standard header. Zero/overflow here is a
    # reliable indication of truncated or non-story output.
    pointers = {
        "high_memory": int.from_bytes(header[0x04:0x06], "big"),
        "initial_pc": int.from_bytes(header[0x06:0x08], "big"),
        "dictionary": int.from_bytes(header[0x08:0x0A], "big"),
        "object_table": int.from_bytes(header[0x0A:0x0C], "big"),
        "globals": int.from_bytes(header[0x0C:0x0E], "big"),
        "static_memory": int.from_bytes(header[0x0E:0x10], "big"),
        "abbreviations": int.from_bytes(header[0x18:0x1A], "big"),
    }
    for name, address in pointers.items():
        if name == "abbreviations" and version < 2:
            continue
        if address <= 0 or address >= declared_length:
            raise RuntimeError(f"Z-machine validation failed: invalid {name} address 0x{address:04x}: {path}")
    if pointers["static_memory"] < 64 or pointers["static_memory"] > declared_length:
        raise RuntimeError(f"Z-machine validation failed: invalid static-memory boundary: {path}")
    if pointers["high_memory"] < pointers["static_memory"]:
        raise RuntimeError(f"Z-machine validation failed: high memory begins before static memory: {path}")

    checksum_expected = int.from_bytes(header[0x1C:0x1E], "big")
    checksum_actual = None
    checksum_ok = None
    if version >= 3 and checksum_expected:
        checksum_actual = sum(payload[0x40:declared_length]) & 0xFFFF
        checksum_ok = checksum_actual == checksum_expected
        if not checksum_ok:
            raise RuntimeError(
                f"Z-machine validation failed: checksum expected=0x{checksum_expected:04x} "
                f"actual=0x{checksum_actual:04x}: {path}"
            )

    return {
        "header_version": version,
        "bytes": path.stat().st_size,
        "executable_bytes": len(payload),
        "declared_executable_bytes": declared_length,
        "checksum_expected": checksum_expected,
        "checksum_actual": checksum_actual,
        "checksum_ok": checksum_ok,
        "header_pointers": pointers,
        "sha256": sha256(path),
        "test": "zmachine-structural-v2",
    }

def _find_executable(env_name: str, candidates: tuple[str, ...]) -> str | None:
    configured = os.environ.get(env_name, "").strip()
    if configured:
        path = shutil.which(configured) or (configured if Path(configured).is_file() else None)
        if not path:
            raise RuntimeError(f"{env_name} points to missing executable: {configured}")
        return str(path)

    local_bin = os.environ.get("CINTERFORGE_IF_TOOL_BIN", "").strip()
    if local_bin:
        root = Path(local_bin).expanduser()
        for candidate in candidates:
            names = [candidate]
            if os.name == "nt" and not candidate.casefold().endswith(".exe"):
                names.append(candidate + ".exe")
            for name in names:
                local = root / name
                if local.is_file():
                    return str(local)

    for candidate in candidates:
        path = shutil.which(candidate)
        if path:
            return path
    return None


def _smoke_test_zmachine_backend(path: Path, backend: str) -> dict[str, Any]:
    structural = validate_zmachine(path)
    backend = str(backend or "bocfel").strip().casefold()
    if backend == "bocfel":
        command = [
            sys.executable, str(SCRIPT_DIR / "bocfel_stdio.py"),
            "--story", str(path.resolve()), "--random-seed", "1",
        ]
        tester_name = "bocfel-wasm"
        label = "Bocfel WASM"
    elif backend in {"javascript", "js", "zmachine-js"}:
        # The production Z-machine is browser JavaScript.  update-data must not
        # invent a second JavaScript host (Node) merely to validate a story.
        # Validate the compiled story structurally here and require the exact
        # browser runtime modules that IFPlayer loads at run time.  Functional
        # execution remains owned by the embedded IFPlayer browser itself.
        runtime_root = if_browser_code_root(REPO_ROOT_DEFAULT) / "IFPlayer" / "Runtime"
        required_runtime_files = (
            runtime_root / "Engine" / "Session" / "CinterZMachineRuntime.js",
            runtime_root / "Libs" / "ZMachine" / "dist" / "index.js",
            runtime_root / "Libs" / "ZMachine" / "dist" / "core" / "ZMachine.js",
        )
        missing_runtime_files = [str(candidate) for candidate in required_runtime_files if not candidate.is_file()]
        if missing_runtime_files:
            raise RuntimeError(
                "Browser JavaScript Z-machine runtime is incomplete; missing: "
                + ", ".join(missing_runtime_files)
            )
        return {
            "status": "validated-browser-runtime",
            "tester": "zmachine-js-browser",
            "structural": structural,
            "runtime_files": [str(candidate) for candidate in required_runtime_files],
        }
    else:
        raise RuntimeError(f"unsupported Z-machine smoke-test backend: {backend!r}")

    log(f"{label} runtime test: " + " ".join(shlex.quote(part) for part in command))
    try:
        process = run_process(
            command,
            input="look\n",
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
            cwd=str(SERVER_DIR),
        )
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        output = str(raw)
        if not output.strip():
            raise RuntimeError(f"{label} runtime test timed out before producing output for {path}") from exc
        return {"status":"passed-live-timeout", "tester":tester_name, "command":command, "structural":structural, "output_tail":output[-2000:]}
    output = process.stdout or ""
    if process.returncode != 0:
        raise RuntimeError(f"{label} runtime test failed rc={process.returncode} for {path}: {output[-2000:]}")
    if not output.strip():
        raise RuntimeError(f"{label} runtime test produced no output for {path}")
    return {"status":"passed", "tester":tester_name, "command":command, "structural":structural, "output_tail":output[-2000:]}


def smoke_test_zmachine(path: Path, required: bool = False) -> dict[str, Any]:
    """Run the configured maintenance Z-machine smoke backend(s)."""
    mode = str(os.environ.get("CINTERFORGE_IF_ZMACHINE_BACKEND") or "javascript").strip().casefold()
    if mode == "both":
        return {
            "status": "passed",
            "tester": "bocfel-wasm+zmachine-js",
            "backends": {
                "bocfel": _smoke_test_zmachine_backend(path, "bocfel"),
                "javascript": _smoke_test_zmachine_backend(path, "javascript"),
            },
        }
    return _smoke_test_zmachine_backend(path, mode)


def compile_inform6(source: Path, output: Path) -> Path:
    compiler = _find_executable("CINTERFORGE_INFORM6", ("inform6", "inform"))
    if not compiler:
        raise RuntimeError(
            f"Inform 6 source requires compilation but no Inform 6 compiler was found: {source}. "
            "Install Inform 6 or set CINTERFORGE_INFORM6."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [compiler, "-v8"]
    # PunyInform games carry their matching library beside the authored .inf
    # source.  Prefer that exact staged dependency over any machine-global copy
    # so an Editor Build is reproducible from the acquired source package.
    local_library = source.parent / "lib"
    if (local_library / "puny.h").is_file():
        command.append(f"+include_path={local_library}")
    else:
        from cf.build_cinterforge.interactiveFiction.build_if_inform_toolchain import (
            INFORM6_LIBRARY_PATH, verify_inform6_library,
        )
        # Installed RuntimeEnv is authoritative; never borrow a library from
        # developer Builds when compiling in an installed application.
        packaged = os.environ.get("CINTERFORGE_IF_TOOLCHAIN_ROOT", "").strip()
        configured = os.environ.get("CINTERFORGE_IF_RUNTIME_ROOT", "").strip()
        if packaged:
            tools = Path(packaged).expanduser() / "Tools"
        elif configured:
            tools = Path(configured).expanduser()
        else:
            tools = builds_root(SERVER_DIR) / "InteractiveFiction/Tools"
        library = verify_inform6_library(tools / INFORM6_LIBRARY_PATH)
        # Preserve project-relative includes as well as the standard library.
        command.append(f"+include_path=.,{library}")
    command.extend([str(source), str(output)])
    log("compile Inform 6: " + " ".join(shlex.quote(part) for part in command))
    run_process(command, cwd=str(source.parent), check=True)
    validate_zmachine(output)
    return output


def compile_zil(source: Path, output: Path) -> Path:
    """Compile ZIL source to a runnable Z-machine story with ZILF.

    ZILF 1.x invokes ZAPF automatically and accepts an explicit final story
    filename. Older toolchains may leave a .zap file instead; when that happens
    use the separately installed ZAPF executable.
    """
    zilf = _find_executable("CINTERFORGE_ZILF", ("zilf", "zilf.exe"))
    if not zilf:
        raise RuntimeError(
            f"ZIL source requires compilation but ZILF was not found: {source}. "
            "Install ZILF or set CINTERFORGE_ZILF."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [zilf, str(source), str(output)]
    log("compile ZIL: " + " ".join(shlex.quote(part) for part in command))
    run_process(command, cwd=str(source.parent), check=True)

    if not output.is_file():
        # Pre-1.0 ZILF commonly emitted <stem>.zap and required a separate ZAPF
        # invocation. Support that authored toolchain contract without guessing
        # alternate game source or output names.
        zap_candidates = [source.with_suffix(".zap"), output.with_suffix(".zap")]
        zap = next((candidate for candidate in zap_candidates if candidate.is_file()), None)
        if zap is not None:
            zapf = _find_executable("CINTERFORGE_ZAPF", ("zapf", "zapf.exe"))
            if not zapf:
                raise RuntimeError(
                    f"ZILF produced {zap.name} but no ZAPF assembler was found. "
                    "Install ZAPF or set CINTERFORGE_ZAPF."
                )
            command = [zapf, str(zap), str(output)]
            log("assemble ZIL: " + " ".join(shlex.quote(part) for part in command))
            run_process(command, cwd=str(source.parent), check=True)

    if not output.is_file():
        nearby = sorted(source.parent.glob(source.stem + ".z[1-8]"), key=lambda path: path.stat().st_mtime, reverse=True)
        if nearby:
            shutil.copy2(nearby[0], output)
    if not output.is_file():
        raise RuntimeError(f"ZILF returned success but produced no Z-machine story for {source}")
    validate_zmachine(output)
    return output


def _find_inform7_project(source_root: Path) -> Path | None:
    if source_root.is_dir() and source_root.suffix.casefold() == ".inform":
        return source_root
    projects = (
        sorted(
            path
            for path in source_root.rglob("*.inform")
            if path.is_dir() and path.name.casefold() != "cinterforgesource.inform"
        )
        if source_root.is_dir()
        else []
    )
    return projects[0] if len(projects) == 1 else None


def _materialize_inform7_project(source_root: Path, source: Path) -> Path:
    """Wrap standalone authored Inform 7 source text as a standard project.

    IF Archive releases sometimes ship Inform 7 source as `source.txt` rather
    than a `.inform` directory or `story.ni`. The source text is preserved
    unchanged; this creates only the directory contract required by Inform.
    """
    project = source_root / "CinterForgeSource.inform"
    story = project / "Source" / "story.ni"
    story.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, story)
    return project


def _official_inform_installation() -> dict[str, Path] | None:
    """Locate an installed official Inform application/toolchain.

    Cinter setup stages/installs Inform for maintainer builds.  This resolver keeps
    the IF producer independent of shell PATH details and supports the standard
    macOS and Windows application layouts without creating a second user-facing
    compiler workflow.
    """
    configured = os.environ.get("CINTERFORGE_INFORM_HOME", "").strip()
    roots: list[Path] = []
    if configured:
        roots.append(Path(configured).expanduser())

    # Setup stages the maintainer toolchain in the external Builds sibling of
    # Cinter. Resolve it from the source checkout, not the process working directory.
    # Environment-provided storage roots remain valid for installed products.
    roots.append(builds_root(SERVER_DIR) / "InteractiveFiction" / "Tools" / "Inform7")
    for environment_name in ("CINTERFORGE_INSTALL_STORAGE_ROOT", "CINTERFORGE_STORAGE_ROOT"):
        environment_value = str(os.environ.get(environment_name, "") or "").strip()
        if environment_value:
            storage_root = Path(environment_value).expanduser()
            roots.append(storage_root / "Builds" / "InteractiveFiction" / "Tools" / "Inform7")
    if sys.platform == "darwin":
        roots.extend([Path("/Applications/Inform.app"), Path.home() / "Applications" / "Inform.app"])
    elif os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                roots.extend([Path(base) / "Inform", Path(base) / "Inform 7"])

    for root in roots:
        if not root.exists():
            continue
        # Producer Update Data copies the complete official Inform.app into
        # Builds/InteractiveFiction/Tools/Inform7.  The installed product copy no
        # longer has a .app suffix, but it intentionally retains the macOS app
        # bundle layout. Detect that layout structurally so a later Editor Build
        # can rediscover the compiler without setup-time environment variables.
        is_macos_inform_bundle = (root / "Contents" / "MacOS").is_dir()
        if root.suffix.casefold() == ".app" or is_macos_inform_bundle:
            macos = root / "Contents" / "MacOS"
            resources = root / "Contents" / "Resources"
            ni = next((p for p in (macos / "inform7", macos / "ni") if p.is_file()), None)
            inform6 = next((p for p in (macos / "inform6",) if p.is_file()), None)
            inblorb = next((p for p in (macos / "inblorb", macos / "cBlorb") if p.is_file()), None)
            internal = resources / "Internal"
            if ni and inform6 and internal.is_dir():
                result = {"root": root, "ni": ni, "inform6": inform6, "internal": internal}
                if inblorb:
                    result["inblorb"] = inblorb
                return result
        else:
            candidates = [root, root / "Compilers", root / "bin"]
            suffix = ".exe" if os.name == "nt" else ""
            ni = next((d / n for d in candidates for n in ("inform7" + suffix, "ni" + suffix) if (d / n).is_file()), None)
            inform6 = next((d / ("inform6" + suffix) for d in candidates if (d / ("inform6" + suffix)).is_file()), None)
            inblorb = next((d / n for d in candidates for n in ("inblorb" + suffix, "cBlorb" + suffix) if (d / n).is_file()), None)
            internal = next((d for d in (root / "Internal", root / "share" / "inform7" / "Internal") if d.is_dir()), None)
            if not ni:
                ni = next(iter(root.rglob("inform7" + suffix)), None) or next(iter(root.rglob("ni" + suffix)), None)
            if not inform6:
                inform6 = next(iter(root.rglob("inform6" + suffix)), None)
            if not inblorb:
                inblorb = next(iter(root.rglob("inblorb" + suffix)), None) or next(iter(root.rglob("cBlorb" + suffix)), None)
            if not internal:
                internal = next((d for d in root.rglob("Internal") if d.is_dir()), None)
            if ni and inform6 and internal:
                result = {"root": root, "ni": ni, "inform6": inform6, "internal": internal}
                if inblorb:
                    result["inblorb"] = inblorb
                return result
    return None


INFORM7_EXTENSION_INCLUDE_RE = re.compile(
    r"(?im)\bInclude\s+(?:version\s+(?P<version>\S+)\s+of\s+)?(?P<name>[^\n.]+?)\s+by\s+(?P<author>[^.\n]+)\."
)
INFORM7_EXTENSION_HEADER_RE = re.compile(
    r"(?im)^\s*(?:version\s+(?P<version>\S+)\s+of\s+)?(?P<name>.+?)\s+by\s+(?P<author>.+?)\s+begins\s+here\.\s*$"
)

# Approved Inform extension catalogs.  A catalog may pin a repository branch
# so historical and current extension versions can coexist in the resolver.
# This remains extension-agnostic: dependencies are selected solely by the
# exact identity requested by Inform source (name + author + optional version).
INFORM7_EXTENSION_REPOSITORIES = (
    ("archive", "https://github.com/i7/archive.git", None),
    ("extensions-10.1", "https://github.com/i7/extensions.git", "10.1"),
    ("extensions-11.0", "https://github.com/i7/extensions.git", "11.0"),
    ("zedlopez-extensions", "https://github.com/zedlopez/extensions.git", None),
)


def _inform7_required_extensions_from_file(path: Path) -> list[tuple[str, str, str]]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    found: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for match in INFORM7_EXTENSION_INCLUDE_RE.finditer(text):
        item = (
            match.group("name").strip(),
            match.group("author").strip(),
            (match.group("version") or "").strip(),
        )
        key = (item[0].casefold(), item[1].casefold(), item[2].casefold())
        if key not in seen:
            seen.add(key)
            found.append(item)
    return found


def _inform7_required_extensions(project: Path) -> list[tuple[str, str, str]]:
    return _inform7_required_extensions_from_file(project / "Source" / "story.ni")

def _inform7_project_extensions_dir(project: Path) -> Path:
    # Inform .inform projects use the sibling .materials/Extensions nest.
    # Keeping acquired dependencies project-local avoids modifying the user's
    # global Inform installation and makes the maintainer build reproducible.
    if project.name.casefold().endswith(".inform"):
        materials = project.with_name(project.name[:-7] + ".materials")
        return materials / "Extensions"
    return project / "Extensions"


def _extension_authored_identity(path: Path) -> tuple[str, str, str] | None:
    try:
        head = path.read_text(encoding="utf-8-sig", errors="replace")[:32768]
    except OSError:
        return None
    match = INFORM7_EXTENSION_HEADER_RE.search(head)
    if not match:
        return None
    return (
        match.group("name").strip(),
        match.group("author").strip(),
        (match.group("version") or "").strip(),
    )


def _extension_matches(path: Path, name: str, author: str, version: str) -> bool:
    identity = _extension_authored_identity(path)
    if identity is None:
        return False
    actual_name, actual_author, actual_version = identity
    if actual_name.casefold() != name.casefold() or actual_author.casefold() != author.casefold():
        return False
    return not version or actual_version.casefold() == version.casefold()


def _inform7_extension_installed(
    project: Path,
    name: str,
    author: str,
    version: str,
    install: dict[str, Path],
) -> Path | None:
    filename = name + ".i7x"
    candidates = [
        _inform7_project_extensions_dir(project) / author / filename,
        install["internal"] / "Extensions" / author / filename,
    ]
    for path in candidates:
        if path.is_file() and _extension_matches(path, name, author, version):
            return path
    return None


def _ensure_extension_repositories(source_root: Path) -> list[Path]:
    if os.environ.get("CINTERFORGE_IF_OFFLINE") == "1":
        root = builds_root(SERVER_DIR) / "InteractiveFiction" / "Tools" / "InformExtensions"
        # Setup or the project supplies the catalog; never clone/fetch during Debug.
        return [root / label for label, _, _ in INFORM7_EXTENSION_REPOSITORIES if (root / label).is_dir()]
    git = _find_executable("CINTERFORGE_GIT", ("git",))
    if not git:
        raise RuntimeError("Inform 7 extension acquisition requires git; run Cinter setup --update-data to install the maintainer toolchain")
    repo_root = builds_root(SERVER_DIR) / "InteractiveFiction" / "Tools" / "InformExtensions"
    roots: list[Path] = []
    for label, url, branch in INFORM7_EXTENSION_REPOSITORIES:
        target = repo_root / label
        if not (target / ".git").is_dir():
            target.parent.mkdir(parents=True, exist_ok=True)
            branch_label = f" branch={branch}" if branch else ""
            log(f"clone Inform 7 extension catalog: {url}{branch_label} -> {target}")
            command = [git, "clone", "--depth", "1"]
            if branch:
                command.extend(["--branch", branch, "--single-branch"])
            command.extend([url, str(target)])
            run_process(command, check=True)
        elif branch:
            # A pinned catalog directory must actually contain the requested
            # branch.  Fail loudly rather than silently searching stale data.
            current_branch = run_process(
                [git, "-C", str(target), "branch", "--show-current"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            if current_branch != branch:
                raise RuntimeError(
                    f"Inform 7 extension catalog {target} is on branch {current_branch!r}; expected {branch!r}"
                )
        roots.append(target)
    return roots


def _find_extension_in_repositories(
    roots: list[Path],
    name: str,
    author: str,
    version: str,
) -> Path | None:
    wanted_file = (name + ".i7x").casefold()
    path_matches: list[Path] = []
    header_matches: list[Path] = []
    for root in roots:
        for path in root.rglob("*.i7x"):
            if not _extension_matches(path, name, author, version):
                continue
            if path.name.casefold() == wanted_file and author.casefold() in {part.casefold() for part in path.parts}:
                path_matches.append(path)
            else:
                header_matches.append(path)
    if path_matches:
        return path_matches[0]
    if header_matches:
        return header_matches[0]
    return None


def _dependency_label(name: str, author: str, version: str) -> str:
    prefix = f"Version {version} of " if version else ""
    return f"{prefix}{name} by {author}"


def _install_inform7_dependencies(source_root: Path, project: Path, install: dict[str, Path]) -> None:
    direct = _inform7_required_extensions(project)
    if not direct:
        return
    log("Inform 7 extension dependencies: " + "; ".join(_dependency_label(*item) for item in direct))

    queue: list[tuple[str, str, str]] = list(direct)
    processed: set[tuple[str, str, str]] = set()
    all_required: dict[tuple[str, str, str], tuple[str, str, str]] = {
        (name.casefold(), author.casefold(), version.casefold()): (name, author, version)
        for name, author, version in direct
    }
    repositories: list[Path] | None = None
    unresolved: list[str] = []
    extension_root = _inform7_project_extensions_dir(project)

    while queue:
        name, author, version = queue.pop(0)
        key = (name.casefold(), author.casefold(), version.casefold())
        if key in processed:
            continue
        processed.add(key)

        project_copy = extension_root / author / f"{name}.i7x"
        installed = _inform7_extension_installed(project, name, author, version, install)
        if project_copy.is_file() and _extension_matches(project_copy, name, author, version):
            dependency_source = project_copy
        elif installed is not None:
            dependency_source = installed
        else:
            if repositories is None:
                repositories = _ensure_extension_repositories(source_root)
            source = _find_extension_in_repositories(repositories, name, author, version)
            if source is None:
                unresolved.append(_dependency_label(name, author, version))
                continue
            project_copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, project_copy)
            if not project_copy.is_file() or project_copy.stat().st_size == 0:
                raise RuntimeError(
                    f"Failed to stage Inform 7 extension dependency: {_dependency_label(name, author, version)} -> {project_copy}"
                )
            if not _extension_matches(project_copy, name, author, version):
                raise RuntimeError(
                    f"Staged Inform 7 extension does not match requested identity: {_dependency_label(name, author, version)} -> {project_copy}"
                )
            log(f"installed Inform 7 extension dependency: {_dependency_label(name, author, version)} -> {project_copy}")
            dependency_source = project_copy

        for child_name, child_author, child_version in _inform7_required_extensions_from_file(dependency_source):
            child_key = (child_name.casefold(), child_author.casefold(), child_version.casefold())
            if child_key not in all_required:
                all_required[child_key] = (child_name, child_author, child_version)
                log(
                    "Inform 7 transitive extension dependency: "
                    f"{_dependency_label(child_name, child_author, child_version)} "
                    f"(required by {_dependency_label(name, author, version)})"
                )
                queue.append((child_name, child_author, child_version))

    if unresolved:
        raise RuntimeError(
            "Inform 7 source requires extension dependency/dependencies that could not be resolved from the approved Inform extension catalogs: "
            + "; ".join(unresolved)
        )

    still_missing = [
        _dependency_label(name, author, version)
        for name, author, version in all_required.values()
        if _inform7_extension_installed(project, name, author, version, install) is None
    ]
    if still_missing:
        raise RuntimeError(
            "Inform 7 extension staging completed but dependencies are still not visible to the project: "
            + "; ".join(still_missing)
        )

def validate_glulx(path: Path) -> dict[str, Any]:
    """Check raw Glulx executable integrity, not story semantics or bytecode."""
    data = path.read_bytes()
    if len(data) < 36 or len(data) % 256 or data[:4] != b"Glul":
        raise RuntimeError(f"Glulx validation failed: invalid executable header/length: {path}")
    version, ramstart, extstart, endmem, stacksize, startfunc, decoding, checksum = struct.unpack_from(">8I", data, 4)
    if not (36 <= ramstart <= extstart == len(data) <= endmem and
            all(value % 256 == 0 for value in (ramstart, extstart, endmem, stacksize)) and
            stacksize > 0 and 36 <= startfunc < extstart and
            (decoding == 0 or 36 <= decoding < extstart)):
        raise RuntimeError(f"Glulx validation failed: invalid memory boundaries: {path}")
    actual = (sum(word[0] for word in struct.iter_unpack(">I", data)) - checksum) & 0xffffffff
    if actual != checksum:
        raise RuntimeError(f"Glulx validation failed: checksum mismatch: {path}")
    return {"header_version": version, "bytes": len(data), "sha256": sha256(path),
            "checksum_ok": True, "test": "glulx-structural-v1"}


def _inform7_report_signature(path: Path) -> tuple[int, int, int] | None:
    """Distinguish this compiler run's report from a previous build's report."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


class _Inform7ProblemReport(HTMLParser):
    """Render Inform's HTML problem report as readable console diagnostics."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"head", "script", "style"}:
            self.ignored += 1
        elif not self.ignored and tag in {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "pre"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"head", "script", "style"} and self.ignored:
            self.ignored -= 1
        elif not self.ignored and tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "pre"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.ignored:
            self.parts.append(data)

    def text(self) -> str:
        return "\n".join(line for raw in "".join(self.parts).splitlines()
                         if (line := " ".join(raw.split())))


def _translate_inform7_official(source_root: Path, project: Path, install: dict[str, Path], *, glulx: bool, release: bool) -> None:
    """Shared official translator invocation; no Inform 6 executable generation."""
    (project / "Build").mkdir(parents=True, exist_ok=True)
    command = [str(install["ni"]), "-internal", str(install["internal"]), "-project", str(project),
               "-format=Inform6/32" if glulx else "-format=Inform6/16"]
    if release:
        command.append("-release")
    log("compile Inform 7 translator: " + " ".join(shlex.quote(part) for part in command))
    report = project / "Build" / "Problems.html"
    previous_report = _inform7_report_signature(report)
    try:
        completed = run_process(command, cwd=str(project if release else source_root),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace", check=True)
    except subprocess.CalledProcessError as exc:
        diagnostics = []
        if exc.stdout and exc.stdout.strip():
            diagnostics.append("Inform 7 console output:\n" + exc.stdout.rstrip())
        else:
            diagnostics.append("Inform 7 produced no console output.")
        try:
            current_report = _inform7_report_signature(report)
            if current_report is not None and current_report != previous_report:
                parser = _Inform7ProblemReport()
                parser.feed(report.read_text(encoding="utf-8", errors="replace"))
                parser.close()
                problem_text = parser.text()
                diagnostics.append("Inform 7 Build/Problems.html:\n" +
                                   (problem_text or "Problem report contains no readable text."))
            else:
                diagnostics.append("Inform 7 produced no new Build/Problems.html.")
        except OSError as report_error:
            diagnostics.append(f"Cannot read Inform 7 problem report {report}: {report_error}")
        message = (f"Official Inform translator exited {exc.returncode} for {project}\n" +
                   "\n".join(diagnostics))
        # Read and report diagnostics while the temporary project still exists.
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        log(message.encode(encoding, errors="backslashreplace").decode(encoding))
        raise RuntimeError(message) from exc
    if completed.stdout and completed.stdout.strip():
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        log(completed.stdout.rstrip().encode(encoding, errors="backslashreplace").decode(encoding))
    if not (project / "Build" / "auto.inf").is_file():
        raise RuntimeError(f"Official Inform translator produced no Build/auto.inf for {project}")


def compile_inform7_world_model(project: Path, scratch_root: Path) -> dict[str, Any]:
    """Return compiler-world evidence without generating a game executable."""
    model, _, _ = _compile_inform7_source_snapshot(project, scratch_root)
    return model


def _copy_snapshot_extensions(project: Path, original: Path | None, target: Path) -> None:
    """Copy only authored local extensions into the isolated compiler snapshot."""
    if original:
        extensions = _inform7_project_extensions_dir(original)
        if extensions.is_dir():
            for extension in sorted(extensions.rglob("*.i7x")):
                if extension.name.startswith("._") or "__macosx" in {part.casefold() for part in extension.parts}:
                    continue
                if not extension.is_file() or not extension.resolve().is_relative_to(project / "Source"):
                    raise PermissionError(f"Extension escapes authored Source: {extension}")
                dest = _inform7_project_extensions_dir(target) / extension.relative_to(extensions)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(extension, dest)


def _check_prepared_extensions(target: Path, install: dict[str, Path]) -> None:
    """Walk the extension dependency closure using prepared inputs only."""
    queue = list(_inform7_required_extensions(target))
    visited = set()
    while queue:
        name, author, version = queue.pop()
        key = (name.casefold(), author.casefold(), version.casefold())
        if key in visited:
            continue
        visited.add(key)
        dependency = _inform7_extension_installed(target, name, author, version, install)
        if dependency is None:
            raise RuntimeError(f"Inform extension unavailable in prepared inputs: {_dependency_label(name, author, version)}")
        queue.extend(_inform7_required_extensions_from_file(dependency))


def _compile_inform7_source_snapshot(project: Path, scratch_root: Path, *, glulx_reference: bool = False) -> tuple[dict[str, Any], bytes | None, dict[str, Any] | None]:
    """Translate a fresh source snapshot and read its World index, never bytecode.

    The caller supplies a Builds-owned scratch root. No existing Index, Build,
    Story or Play data is copied. Dependencies must already exist (Setup owns
    acquisition). This is the compiler-world evidence seam, not an Agatha or
    whole-story acceptance gate; actions/rules/scenes still use source evidence.
    """
    from cf.ifserver.data.project_source import authoritative_ni_source
    from cf.ifserver.engine.source_topology import inform7_source_outline, inform7_world_index, resolve_inform7_world_index

    project = Path(project).resolve()
    source = authoritative_ni_source(project)
    if source is None:
        raise RuntimeError(f"No authoritative Inform 7 source: {project}")
    if not source.resolve().is_relative_to(project / "Source"):
        raise PermissionError("Inform source escapes project")
    install = _official_inform_installation()
    if not install:
        raise RuntimeError("Inform compiler unavailable; run the existing Setup acquisition")
    scratch_root = Path(scratch_root).resolve()
    if scratch_root.is_relative_to(project):
        raise PermissionError("Semantic translation scratch must be outside authored project")
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="inform-world-", dir=scratch_root) as tmp:
        work = Path(tmp)
        original = source.parent.parent if source.parent.name.casefold() == "source" and source.parent.parent.suffix.casefold() == ".inform" else None
        target = work / (original.name if original else "CinterForgeSource.inform")
        entry = target / "Source" / "story.ni"
        entry.parent.mkdir(parents=True)
        source_bytes = source.read_bytes()
        entry.write_bytes(source_bytes)
        _copy_snapshot_extensions(project, original, target)
        _check_prepared_extensions(target, install)
        outline = inform7_source_outline(source_bytes.decode("utf-8"))
        outline["source_entry"] = source.relative_to(project / "Source").as_posix()
        _translate_inform7_official(work, target, install, glulx=True, release=False)
        index = target / "Index" / "World.html"
        if not index.is_file() or not index.resolve().is_relative_to(target):
            raise RuntimeError("Fresh Inform translation produced no World index")
        if source.read_bytes() != source_bytes:
            raise RuntimeError("Inform source changed during translation; retry")
        model = resolve_inform7_world_index(outline, inform7_world_index(index.read_text(encoding="utf-8")))
        model["compiler_world"].update(fresh_translation=True, target="Inform6/32",
            identity_resolved=not model["compiler_world"]["diagnostics"],
            translator_sha256=sha256(install["ni"]))
        reference = None
        evidence = None
        if glulx_reference:
            # Complete the standard compiler pipeline using the very same
            # auto.inf produced above. This is independent reference gameplay,
            # never an input to semantic extraction or the native engine.
            output = target / "Build" / "reference.ulx"
            warning_root = scratch_root.parent.parent / "SourceStoryCompilerLogs" / project.name
            warning_root.mkdir(parents=True, exist_ok=True)
            # Logs are diagnostic artifacts, not deterministic candidate members.
            # Keep the full compiler output, including previously suppressed warnings.
            with tempfile.NamedTemporaryFile(prefix="inform6-", suffix=".log",
                                             dir=warning_root, delete=False) as warning_log:
                log(f"{project.name}: full Inform 6 diagnostics: {warning_log.name}")
                _compile_inform6_translated(target, output, install, glulx=True,
                                            release=False, diagnostics_stream=warning_log)
            evidence = validate_glulx(output)
            evidence.update(compiler_sha256=sha256(install["inform6"]), mode="debug", source_sha256=model["source_sha256"])
            reference = output.read_bytes()
            if hashlib.sha256(reference).hexdigest() != evidence["sha256"]:
                raise RuntimeError("Glulx reference changed during compilation; retry")
        if source.read_bytes() != source_bytes:
            raise RuntimeError("Inform source changed during compilation; retry")
        return model, reference, evidence


def compile_inform7_native_profile(project: Path, scratch_root: Path) -> dict[str, Any]:
    """Prepare an experimental native model with fresh compiler-world evidence.

    No game binary is read. This is not the production Build acceptance gate.
    """
    model = compile_inform7_world_model(project, scratch_root)
    return _native_profile_from_world_model(project, model)


def _native_profile_from_world_model(project: Path, model: dict[str, Any]) -> dict[str, Any]:
    from cf.ifserver.data.project_source import authoritative_ni_source
    from cf.ifserver.engine.native_game import compile_native_profile
    source = authoritative_ni_source(project)
    if source is None:
        raise RuntimeError("Inform source disappeared during native preparation")
    profile = compile_native_profile(source.read_bytes().decode("utf-8"), outline=model)
    profile["diagnostics"].extend(model["compiler_world"]["diagnostics"])
    return profile


def _candidate_json_bytes(value: Any) -> bytes:
    """Canonical JSON representation used for candidate and Test receipts."""
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode("utf-8")


def _write_source_record(path: Path, record: dict[str, Any]) -> None:
    """Atomically replace a selection or Test report, never candidate members."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="record-",
                                     delete=False) as pending:
        temporary = Path(pending.name)
        pending.write(_candidate_json_bytes(record))
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _commit_source_candidate(root: Path, payload: dict[str, bytes]) -> Path:
    """Publish an immutable complete candidate; never overwrite prior bytes."""
    identity = hashlib.sha256(payload["candidate.json"]).hexdigest()
    destination = root / identity
    def verify():
        if destination.is_symlink() or not destination.is_dir() or {
            p.name for p in destination.iterdir()
            if p.name.casefold() not in {".ds_store", "__macosx"} and not p.name.startswith("._")
        } != set(payload):
            raise RuntimeError(f"Invalid retained native candidate: {destination}")
        for name, data in payload.items():
            path = destination / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise RuntimeError(f"Retained native candidate integrity mismatch: {path}")
    if not destination.exists():
        with tempfile.TemporaryDirectory(prefix="candidate-", dir=root) as scratch:
            staged = Path(scratch) / "product"
            staged.mkdir()
            for name, data in payload.items():
                (staged / name).write_bytes(data)
            try:
                staged.rename(destination)
            except OSError:
                if not destination.is_dir():
                    raise
    verify()
    return destination


def prepare_inform7_build_candidate(repo: Path, project: Path) -> Path:
    """Generate one immutable, non-production semantic/native/reference candidate.

    Build owns translation and generation; execution belongs to Test. Never
    replace Story, Play, validation receipts, or authored overlays. No legacy
    binaries are opened. Retain unsupported profiles with explicit diagnostics
    for authoring, but do not mark them executable or release-certified.
    """
    from cf.ifserver.data.project_source import authoritative_ni_source, inspect_inform7_map, inform7_authored_input_sha256
    from cf.ifserver.engine.visualization import source_story_website_preview
    project = Path(project).resolve()
    root = (if_intermediates_root(repo) / "SourceStoryCandidates" / project.name).resolve()
    if root.is_relative_to(project):
        raise PermissionError("Candidate output must be outside authored project")
    root.mkdir(parents=True, exist_ok=True)
    input_digest = inform7_authored_input_sha256(project)
    try:
        contract = authored_walkthrough(project)
        if contract is not None:
            log(f"{project.name}: authored walkthrough ready ({contract['expected_commands']} commands); replay deferred to Test")
    except (OSError, ValueError) as exc:
        log(f"{project.name}: authored validation input needs attention: {exc}; replay deferred to Test")
    model, reference, glulx_evidence = _compile_inform7_source_snapshot(project, root, glulx_reference=True)
    if reference is None or glulx_evidence is None:
        raise RuntimeError("Missing fresh Glulx reference product")
    profile = _native_profile_from_world_model(project, model)
    # Consume the same fresh model used by the native engine, not a second
    # independent parse or a stale compiled object's identity.
    from cf.ifserver.engine.story_bindings import generated_semantics
    products = {"semantic.json": model, "native_game.json": profile, **generated_semantics(profile)}
    maps = [p for p in (authored_member(authored_root(project), 'map.json'), authored_member(authored_root(project), 'map/map.json')) if p.is_file()]
    from cf.ifserver.data.project_source import layout_map_overlay
    layout_path = authored_member(authored_root(project), 'layout.json')
    native_layout = (not maps and layout_path.is_file() and layout_map_overlay(json.loads(layout_path.read_text('utf-8'))))
    if maps or native_layout:
        products["reconciliation.json"] = inspect_inform7_map(project, outline=model)
    else:
        # An initial Lobby does not require a physical map to be playable.
        from cf.ifserver.engine.source_topology import reconcile_inform7_map
        products["reconciliation.json"] = reconcile_inform7_map(model, {"rooms": {}})
    source = authoritative_ni_source(project)
    if source is None or sha256(source) != model["source_sha256"]:
        raise RuntimeError("Inform source changed during candidate generation; retry")
    payload = {name: _candidate_json_bytes(value) for name, value in products.items()}
    payload["reference.ulx"] = reference
    payload.update(source_story_website_preview(project, model, profile))
    if inform7_authored_input_sha256(project) != input_digest:
        raise RuntimeError("Inform inputs changed during candidate generation; retry")
    # Separate provenance, behavioral coverage and integrity from acceptance.
    world_evidence_keys = (
        "fresh_translation", "target", "identity_resolved",
        "translator_sha256", "index_sha256",
    )
    receipt = {
        "schema": "cinterforge.inform7.build-candidate.v1",
        "authored_input_sha256": input_digest,
        "story_id": project.name,
        "source_entry": "Source/" + model["source_entry"],
        "source_sha256": model["source_sha256"],
        "compiler_world": {key: model["compiler_world"][key] for key in world_evidence_keys},
        "glulx_reference": glulx_evidence,
        "native_profile_supported": not profile["diagnostics"],
        "native_diagnostics": profile["diagnostics"],
        "production_certified": False,
        "execution_tested": False,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()},
    }
    payload["candidate.json"] = _candidate_json_bytes(receipt)
    destination = _commit_source_candidate(root, payload)
    log(f"{project.name}: source candidate {destination}; native diagnostics={len(profile['diagnostics'])}; production acceptance pending")
    return destination


def _compile_inform6_translated(
    project: Path, output: Path, install: dict[str, Path], *,
    glulx: bool, release: bool, diagnostics_stream=None,
) -> None:
    """Compile an already translated Inform project; do not read generated code."""
    auto_inf = project / "Build" / "auto.inf"
    output.parent.mkdir(parents=True, exist_ok=True)
    include_candidates = [
        install["root"] / "Contents" / "Resources" / "Library",
        install["root"] / "Library",
    ]
    include_root = next((p for p in include_candidates if p.is_dir()), None)
    # Match the native CraftU release compilation, including memory statistics.
    flags = ["-v8", "-wE2~S~D", "-z", "-s"] if release else ["-v8", "-wE2SD"]
    if glulx:
        flags[0] = "-G"
    if diagnostics_stream is not None:
        # Inform 6 -w suppresses warnings. Remove it for the source candidate
        # diagnostic build, preserving all other flags and legacy behavior.
        flags[1] = flags[1].replace("w", "", 1)
    if include_root:
        versions = sorted((p for p in include_root.iterdir() if p.is_dir()), reverse=True)
        include = versions[0] if versions else include_root
        flags.append(f"+include_path={include},.,../Source")

    command = [str(install["inform6"]), *flags, str(auto_inf), str(output)]
    log("compile Inform 7 via Inform 6: " + " ".join(shlex.quote(part) for part in command))
    capture = {} if diagnostics_stream is None else {
        "stdout": diagnostics_stream, "stderr": subprocess.STDOUT,
    }
    run_process(command, cwd=str(project), check=True, **capture)
    (validate_glulx if glulx else validate_zmachine)(output)



def _compile_inform7_official(source_root: Path, project: Path, output: Path, install: dict[str, Path], *, release: bool = False) -> Path:
    """Compile an Inform 7 project with the official app's command-line tools.

    Inform's Z-machine release pipeline is translator -> Inform 6 ``output.z8``
    -> Inblorb ``.zblorb``.  A requested .zblorb is therefore a release build;
    the Z8 is an intermediate and must never be promoted as the published
    CinterForge runtime.  Raw .z8 output remains supported for callers that
    explicitly request it. Production raw Z8 seeds must use the same release
    translator and compiler options as packaged stories; only packaging depends
    on the output suffix. Explicit debug/raw callers retain their existing mode.
    """
    build_dir = project / "Build"
    build_dir.mkdir(parents=True, exist_ok=True)
    _install_inform7_dependencies(source_root, project, install)
    # Explicit raw .ulx requests are the first Glulx compiler seam. The
    # production build still requests Z-code until runtime/solver acceptance.
    glulx = output.suffix.casefold() == ".ulx"
    validate = validate_glulx if glulx else validate_zmachine
    package_release = output.suffix.casefold() in {".zblorb", ".zlb"}
    release_build = release or package_release
    _translate_inform7_official(source_root, project, install, glulx=glulx, release=release_build)

    output.parent.mkdir(parents=True, exist_ok=True)
    i6_output = build_dir / "output.z8" if package_release else output
    _compile_inform6_translated(project, i6_output, install, glulx=glulx, release=release_build)

    if package_release:
        blurb = project / "Release.blurb"
        if not blurb.is_file():
            raise RuntimeError(f"Inform release translation produced no Release.blurb for {project}")
        inblorb = install.get("inblorb")
        if not inblorb or not inblorb.is_file():
            raise RuntimeError(
                f"Inform release build requires the official Inblorb packager, but it was not found in {install['root']}"
            )
        release_command = [str(inblorb), str(blurb), str(output)]
        log("package Inform 7 release via Inblorb: " + " ".join(shlex.quote(part) for part in release_command))
        run_process(release_command, cwd=str(project), check=True)
        if not output.is_file():
            raise RuntimeError(f"Inform Inblorb release did not produce expected output: {output}")
        validate(output)
    return output


def compile_inform7(source_root: Path, source_hint: Path | None, output: Path, *, release: bool = False) -> Path:
    # `inf7` is the supported convenience path for this build producer.  An
    # explicit command template can be supplied for installations that use the
    # official Inform toolchain directly.
    template = os.environ.get("CINTERFORGE_INFORM7_COMPILE", "").strip()
    source = source_hint if source_hint and source_hint.is_file() else None
    project = None
    if source is not None and source.name.casefold() == "story.ni":
        source_directory = source.parent
        candidate_project = source_directory.parent if source_directory.name.casefold() == "source" else None
        if candidate_project is not None and candidate_project.suffix.casefold() == ".inform":
            project = candidate_project
    if project is None:
        project = _find_inform7_project(source_root)
    if template:
        command_text = template.format(
            project=str(project or ""), source=str(source or ""), output=str(output), workdir=str(source_root)
        )
        command = shlex.split(command_text)
        log("compile Inform 7: " + command_text)
        run_process(command, cwd=str(source_root), check=True)
    else:
        inf7 = None if os.environ.get("CINTERFORGE_IF_TOOLCHAIN_ROOT") else _find_executable("CINTERFORGE_INF7", ("inf7",))
        target = project or source
        if target is None:
            raise RuntimeError(f"Could not locate an Inform 7 project/story.ni under {source_root}")
        release_output = release or output.suffix.casefold() in {".zblorb", ".zlb"}
        if inf7 and not release_output and output.suffix.casefold() != ".ulx":
            command = [inf7, "compile", "--format", "zcode", str(target)]
            log("compile Inform 7: " + " ".join(shlex.quote(part) for part in command))
            run_process(command, cwd=str(output.parent), check=True)
            candidates = sorted(output.parent.glob("*.z8"), key=lambda path: path.stat().st_mtime, reverse=True)
            if not candidates:
                candidates = sorted(source_root.rglob("*.z8"), key=lambda path: path.stat().st_mtime, reverse=True)
            if not candidates:
                raise RuntimeError(f"Inform 7 compiler returned success but produced no .z8 under {source_root}")
            shutil.copy2(candidates[0], output)
        else:
            install = _official_inform_installation()
            if not install:
                requirement = "official Inform/Inblorb release toolchain" if release_output else "official Inform installation or inf7 wrapper"
                raise RuntimeError(
                    f"Inform 7 source requires compilation but no {requirement} was found under {source_root}. "
                    "Run Cinter setup --update-data so Cinter can stage the maintainer IF toolchain, or set CINTERFORGE_INFORM7_COMPILE."
                )
            if project is None and source is not None:
                project = _materialize_inform7_project(output.parent, source)
                log(f"wrapped standalone Inform 7 source as project: {source} -> {project}")
            if project is None:
                raise RuntimeError(
                    f"Official Inform compilation requires a .inform project or standalone Inform 7 source under {source_root}."
                )
            _compile_inform7_official(source_root, project, output, install, release=release)
    if not output.is_file():
        raise RuntimeError(f"Inform 7 compilation did not produce expected output: {output}")
    (validate_glulx if output.suffix.casefold() == ".ulx" else validate_zmachine)(output)
    return output


def compile_ni_glulx(source_root: Path, source: Path, output: Path, *, release: bool = True) -> Path:
    """Compile a current .ni to raw Glulx without a Z-code fallback.

    This is the compile-only seam. It does not certify interpreter execution,
    solver compatibility, or a complete Story/Play product. Validate a fresh
    candidate before promoting it; preserve the previous output on failure.
    """
    source_root, source, output = Path(source_root), Path(source), Path(output)
    if source.suffix.casefold() != ".ni" or not source.is_file():
        raise RuntimeError(f"Glulx compilation requires an existing .ni source: {source}")
    if output.suffix.casefold() != ".ulx":
        raise RuntimeError(f"Inform 7 source requires a .ulx compile target: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="glulx-compile-", dir=output.parent) as scratch:
        candidate = Path(scratch) / output.name
        compile_inform7(source_root, source, candidate, release=release)
        validate_glulx(candidate)
        candidate.replace(output)
    return output


def source_kind(row: dict[str, Any], source_file: Path | None, extracted_files: list[Path]) -> str:
    """Identify the compiler from the authored source artifact, not broad game tags.

    IFDB tags often advertise *multiple* historical source releases for one game.
    Colossal Cave, for example, advertises both I6 and ZIL source even when the
    curated source URL points specifically at Advent.inf.  The concrete source
    filename therefore has priority; metadata is only a fallback when the
    downloaded artifact itself cannot identify the language.
    """
    def kind_for_name(name: str) -> str:
        value = str(name or "").strip().casefold()
        suffix = Path(value).suffix.casefold()
        if suffix == ".zil":
            return "zil"
        if suffix == ".inf":
            return "inform6"
        if suffix in (".ni", ".i7") or value.endswith(".inform"):
            return "inform7"
        if Path(value).name in TEXT_SOURCE_NAMES:
            return "text"
        return ""

    # 1. The exact source file selected from the download/repository is decisive.
    if source_file is not None:
        kind = kind_for_name(source_file.name)
        if kind and kind != "text":
            return kind

    # 2. The curated source-file hint is next.  It allows preflight to resolve
    #    Advent.inf as Inform 6 before anything has been downloaded.  Ignore
    #    non-source hints such as historical compiled-runtime filenames.
    kind = kind_for_name(str(row.get("inform_source_file") or ""))
    if kind and kind != "text":
        return kind

    # 3. If extraction produced exactly one source language, use it.  Multiple
    #    languages are deliberately not guessed here; authored metadata below
    #    must disambiguate them.
    extracted_kinds = {kind_for_name(path.name) for path in extracted_files}
    extracted_kinds.discard("")
    extracted_kinds.discard("text")
    if len(extracted_kinds) == 1:
        return next(iter(extracted_kinds))

    # 4. Only now use descriptive metadata/tags as a fallback.
    text = " ".join(
        str(row.get(key) or "")
        for key in ("inform_system", "inform_source_type", "ifdb_tags")
    ).casefold()
    if "inform 6" in text or "i6 source" in text:
        return "inform6"
    if "inform 7" in text or "i7 source" in text:
        return "inform7"
    if "zil source" in text or "z-machine implementation language" in text:
        return "zil"
    return ""


def preflight_toolchain(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Fail before acquisition when the curated catalog needs unavailable build tools.

    `--update-data` is a maintainer build, so silently skipping source compilation
    would create an unreproducible Starter payload.  Inspect the catalog first
    and require every compiler plus a Z-machine runtime tester needed by the
    currently curated rows.
    """
    required_kinds: set[str] = set()
    for row in rows:
        if str(row.get("inform_source_found") or "").strip().casefold() not in ("yes", "true", "1"):
            continue
        kind = source_kind(row, None, [])
        if kind:
            required_kinds.add(kind)

    resolved: dict[str, Any] = {"required_source_kinds": sorted(required_kinds)}
    missing: list[str] = []
    if "inform6" in required_kinds:
        compiler = _find_executable("CINTERFORGE_INFORM6", ("inform6", "inform"))
        resolved["inform6"] = compiler or ""
        if not compiler:
            missing.append("Inform 6 compiler (inform6 or CINTERFORGE_INFORM6)")
    if "inform7" in required_kinds:
        template = os.environ.get("CINTERFORGE_INFORM7_COMPILE", "").strip()
        compiler = _find_executable("CINTERFORGE_INF7", ("inf7",)) if not template else "command-template"
        official = _official_inform_installation() if not template and not compiler else None
        resolved["inform7"] = template or compiler or (str(official["root"]) if official else "")
        if not template and not compiler and not official:
            missing.append("Inform 7 compiler (official Inform app/toolchain, inf7, or CINTERFORGE_INFORM7_COMPILE)")
    if "zil" in required_kinds:
        # ZIL source is mined for authored world information, but CinterForge
        # never compiles it. A curated compiled Z-machine runtime is mandatory.
        resolved["zil"] = "source-analysis-only; existing compiled runtime required"

    zmachine_backend = str(os.environ.get("CINTERFORGE_IF_ZMACHINE_BACKEND") or "javascript").strip().casefold()
    runtime = ""
    if zmachine_backend in {"bocfel", "both"}:
        try:
            import py_mini_racer  # noqa: F401
            runtime = "bocfel-wasm/mini-racer"
        except ImportError:
            package = "mini-racer==0.14.1"
            print(f"[interactive_fiction] installing optional Bocfel WASM maintenance host: {package}")
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary", package],
                text=True,
                stdout=None,
                stderr=None,
                check=False,
            )
            if result.returncode == 0:
                importlib.invalidate_caches()
                try:
                    import py_mini_racer  # noqa: F401
                    runtime = "bocfel-wasm/mini-racer"
                except ImportError:
                    runtime = ""
        if required_kinds and not runtime:
            missing.append("Bocfel WASM maintenance host (requested explicitly)")
    else:
        runtime_root = if_browser_code_root(REPO_ROOT_DEFAULT) / "IFPlayer" / "Runtime"
        required_js = (
            runtime_root / "Engine" / "Session" / "CinterZMachineRuntime.js",
            runtime_root / "Libs" / "ZMachine" / "dist" / "index.js",
        )
        absent_js = [str(candidate) for candidate in required_js if not candidate.is_file()]
        if absent_js:
            missing.append("IFPlayer browser JavaScript Z-machine runtime: " + ", ".join(absent_js))
        else:
            runtime = "zmachine-js/browser"
    resolved["runtime_tester"] = runtime
    graphviz = _find_executable("CINTERFORGE_GRAPHVIZ_DOT", ("dot", "dot.exe"))
    if not graphviz:
        # Normal setup installs Graphviz into the product-owned IF runtime.
        # Resolve that bundle directly because setup-time environment exports
        # do not survive into a later Editor Build process.
        try:
            from cf.ifserver.engine.runtime_tools import resolve_graphviz_dot
            graphviz = resolve_graphviz_dot(required=False)
        except Exception:
            graphviz = None
    resolved["graphviz_dot"] = graphviz or ""
    if not graphviz:
        missing.append("Graphviz renderer (CinterForge IF runtime, dot, or CINTERFORGE_GRAPHVIZ_DOT)")
    if missing:
        raise RuntimeError(
            "Interactive Fiction source-build preflight failed before downloading data:\n  - "
            + "\n  - ".join(missing)
        )
    return resolved




def _find_pinned_resume_runtime(
    *,
    payload_root: Path,
    payload_graphs: Path,
    compiled_root: Path,
    card_id: str,
    prebuilt_runtime: Path | None = None,
) -> tuple[Path | None, str]:
    """Return the exact Z-machine binary required by an existing traversal save.

    Quetzal/Frotz save files are tied to the story release/serial/checksum.  A
    logically identical source rebuild may still produce a byte-different story
    file, so recompiling before resume can make every saved traversal state
    unrestorable.  The graph folder is the explicit traversal lifetime boundary:
    while it exists, normal update-data pins the exact runtime hash recorded by
    the checkpoint.  Deleting Graphs/<STORY-id> is the explicit clean-start
    operation.
    """
    graph_dir = payload_graphs / card_id
    session_path = graph_dir / "automated_traversal.json"
    canonical_path = graph_dir / "canonical_graph.json"
    if not session_path.is_file() and not canonical_path.is_file():
        return None, "no-checkpoint"

    saved_session: dict[str, Any] = {}
    saved_graph: dict[str, Any] = {}
    try:
        if session_path.is_file():
            blob = json.loads(session_path.read_text(encoding="utf-8"))
            if isinstance(blob, dict):
                saved_session = blob
        if canonical_path.is_file():
            blob = json.loads(canonical_path.read_text(encoding="utf-8"))
            if isinstance(blob, dict):
                saved_graph = blob
    except Exception as exc:
        return None, f"checkpoint-json-error:{type(exc).__name__}"

    story_ids = {
        str(value)
        for value in (saved_session.get("story_id"), saved_graph.get("story_id"))
        if str(value or "").strip()
    }
    if story_ids and story_ids != {card_id}:
        return None, f"checkpoint-story-mismatch:{sorted(story_ids)}"

    hashes = [
        str(saved_session.get("runtime_sha256") or "").strip(),
        str(saved_graph.get("runtime_sha256") or "").strip(),
    ]
    hashes = [value for value in hashes if value]
    if not hashes:
        return None, "checkpoint-has-no-runtime-sha256"
    if len(set(hashes)) != 1:
        return None, "checkpoint-runtime-hash-disagreement"
    wanted_sha = hashes[0]

    candidates: list[Path] = []
    story_dir = payload_root / "Stories" / card_id
    if story_dir.is_dir():
        candidates.extend(path for path in story_dir.iterdir() if path.is_file() and path.suffix.casefold() in Z_SUFFIXES)
    compiled_dir = compiled_root / card_id
    if compiled_dir.is_dir():
        candidates.extend(path for path in compiled_dir.iterdir() if path.is_file() and path.suffix.casefold() in Z_SUFFIXES)
    if prebuilt_runtime is not None and prebuilt_runtime.is_file() and prebuilt_runtime.suffix.casefold() in Z_SUFFIXES:
        candidates.append(prebuilt_runtime)

    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            if sha256(candidate) == wanted_sha:
                return candidate, f"checkpoint-runtime-sha256:{wanted_sha}"
        except OSError:
            continue
    return None, f"checkpoint-runtime-missing:{wanted_sha}"

def _is_source_repository_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.netloc.casefold()
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if host == "github.com" and len(parts) == 2 and "/blob/" not in parsed.path:
        return True
    return str(url or "").strip().endswith(".git")


def _clone_source_repository(url: str, destination: Path, force: bool) -> list[Path]:
    if os.environ.get("CINTERFORGE_IF_OFFLINE") == "1":
        if not destination.is_dir():
            raise RuntimeError(f"Retained IF source missing: {destination}; run Setup")
        force = False
    if force and destination.exists():
        shutil.rmtree(destination)
    if not destination.exists():
        git = _find_executable("CINTERFORGE_GIT", ("git",))
        if not git:
            raise RuntimeError(f"source repository requires git but git was not found: {url}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        command = [git, "clone", "--depth", "1", url, str(destination)]
        log("clone source: " + " ".join(shlex.quote(part) for part in command))
        run_process(command, check=True)
    files = [path for path in destination.rglob("*") if path.is_file() and ".git" not in path.parts]
    if not files:
        raise RuntimeError(f"source repository contains no files: {url}")
    return files


def _source_asset(row: dict[str, Any], source_dir: Path, force: bool) -> tuple[Path | None, list[Path]]:
    source_url = str(row.get("inform_source_url") or "").strip()
    source_name = str(row.get("inform_source_file") or "").strip()
    found = str(row.get("inform_source_found") or "").strip().casefold()
    if not source_url or found not in ("yes", "true", "1"):
        return None, []

    # Source URLs may be a direct file/archive or an authored source repository.
    # Preserve the exact source tree used for compilation so later Book builds
    # are reproducible instead of retaining only a convenient compiler entry file.
    source_download: Path | None = None
    extracted: list[Path] = []
    parsed_source = urllib.parse.urlsplit(source_url)
    local_source_dir: Path | None = None
    if parsed_source.scheme == "file":
        # Convert file: URLs with the platform URL-to-path implementation.
        # In particular, Windows file:///D:/... URLs must become D:\\... rather
        # than /D:/..., otherwise an Inform .inform project directory is missed
        # here and later handed to urlopen() as though it were a downloadable file.
        candidate = Path(urllib.request.url2pathname(parsed_source.path))
        if candidate.is_dir():
            local_source_dir = candidate

    if local_source_dir is not None:
        # A local Projects/<STORY-id>/Source tree is the mutable source authority.
        # Compile directly from that exact tree.  Never cache a second editable
        # copy under Builds/InteractiveFiction/Sources: that stale-copy behavior
        # allowed Story editor Save to succeed while Build silently compiled an
        # older story.ni.
        extracted = [path for path in local_source_dir.rglob("*") if path.is_file()]
    elif _is_source_repository_url(source_url):
        repo_name = Path(parsed_source.path.rstrip("/")).stem or "Repository"
        extracted = _clone_source_repository(source_url, source_dir / "Repository" / repo_name, force)
    else:
        parsed_name = Path(urllib.parse.unquote(parsed_source.path)).name
        filename = parsed_name or Path(source_name).name or "source.bin"
        source_download = download(source_url, source_dir / "Downloads" / filename, force)
        if source_download.name.casefold().endswith(ARCHIVE_SUFFIXES):
            extracted_root = source_dir / "Extracted"
            # Extraction is a derived view of one exact acquired package. Never
            # merge a new package over files left by an older package.
            if extracted_root.exists():
                shutil.rmtree(extracted_root)
            extracted = extract_archive(source_download, extracted_root)

    def select_requested_source(files: list[Path]) -> Path | None:
        requested_basename = Path(source_name).name.casefold() if source_name else ""
        if requested_basename:
            requested_suffix = Path(requested_basename).suffix.casefold()
            # A source-repository row may carry the name of an already-compiled
            # runtime filename. Never select a runtime binary as a compiler input
            # merely because its basename matches.
            if requested_suffix in SOURCE_SUFFIXES:
                for candidate in files:
                    if candidate.name.casefold() == requested_basename and candidate.suffix.casefold() in SOURCE_SUFFIXES:
                        return candidate
        # If metadata names an exact authored source file, absence of that file
        # is not permission to substitute some other lone .inf/.ni/.zil file from
        # the package. The exact declaration is an acquisition contract.
        if requested_basename and Path(requested_basename).suffix.casefold() in SOURCE_SUFFIXES:
            return None
        candidates = [
            path for path in files
            if path.suffix.casefold() in SOURCE_SUFFIXES or path.name.casefold() in TEXT_SOURCE_NAMES
        ]
        requested_stem = Path(source_name).stem.casefold() if source_name else ""
        stem_matches = [path for path in candidates if requested_stem and path.stem.casefold() == requested_stem]
        if len(stem_matches) == 1:
            return stem_matches[0]
        if len(candidates) == 1:
            return candidates[0]
        return None

    source_file = select_requested_source(extracted)

    # A cached HTTP archive may predate the current workbook declaration. If an
    # exact authored source file is declared but absent, reacquire that package
    # once from its authoritative URL rather than silently downgrading the story
    # to runtime-only. This is intentionally generic for every curated source row.
    requested_suffix = Path(source_name).suffix.casefold() if source_name else ""
    exact_source_declared = bool(source_name and requested_suffix in SOURCE_SUFFIXES)
    if source_file is None and exact_source_declared and source_download is not None and source_download.name.casefold().endswith(ARCHIVE_SUFFIXES) and not force:
        log(
            f"source package cache missing declared {Path(source_name).name}; "
            f"reacquiring {source_url}"
        )
        source_download = download(source_url, source_download, True)
        extracted_root = source_dir / "Extracted"
        if extracted_root.exists():
            shutil.rmtree(extracted_root)
        extracted = extract_archive(source_download, extracted_root)
        source_file = select_requested_source(extracted)

    if source_file is None and source_download is not None and source_download.suffix.casefold() in SOURCE_SUFFIXES:
        source_file = source_download

    if exact_source_declared and source_file is None:
        raise RuntimeError(
            f"declared Interactive Fiction source {Path(source_name).name!r} was not found after acquiring "
            f"{source_url}; refusing to silently stage this story as runtime-only"
        )

    if source_file is not None:
        log(f"source acquisition selected {source_file} from {source_url}")
    return source_file, extracted




def _installed_agatha_projects_root() -> Path:
    """Canonical editable project folders (the historical helper name is retained)."""
    from cf.ifserver.data.project_paths import story_root
    projects_root = story_root()
    if not projects_root.is_dir():
        raise RuntimeError(f"Interactive Fiction Projects directory not found: {projects_root}")
    return projects_root


def _assistant_story_ids(repo: Path) -> list[str]:
    """Discover installed Agatha STORY projects in persistent Steam storage."""
    projects_root = _installed_agatha_projects_root()
    story_ids: set[str] = set()
    for project in sorted(projects_root.iterdir(), key=lambda path: path.name.casefold()):
        if not project.is_dir() or not project.name.startswith("STORY-"):
            continue
        # Project folders use stable STORY identifiers, not Steam DLC suffixes.
        # An installed project has an authored Project manifest or Source tree.
        if not ((project / "Project" / "metaproject.json").is_file() or (project / "Source").is_dir()):
            raise RuntimeError(f"Installed STORY directory lacks project content: {project}")
        if project.name in story_ids:
            raise RuntimeError(f"Duplicate installed Agatha story identity: {project.name}")
        story_ids.add(project.name)

    if not story_ids:
        raise RuntimeError(f"No installed STORY-* projects found under {projects_root}")
    log(f"Agatha Assistant installed project authority: {projects_root} ({len(story_ids)} stories)")
    return sorted(story_ids, key=str.casefold)


def _assistant_series_is_non_runnable(repo: Path, story_id: str) -> bool:
    """Return True when an authored Assistant entry is a non-playable Series project.

    Series projects are first-class Agatha authoring projects, but they do not own
    a Z-machine runtime of their own.  Their constituent STORY projects remain the
    runnable product titles.  The Series manifest is the authority for this
    distinction; absence of a runtime is never used to guess that a project is a
    Series.
    """
    project = _installed_agatha_projects_root() / story_id
    manifest = project / "Project" / "metaproject.json"
    if not manifest.is_file():
        return False

    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Invalid authored IF project manifest {manifest}: {exc}") from exc

    if payload.get("schema") != "cinterforge.if.project.v1":
        raise RuntimeError(f"Invalid authored IF project manifest schema: {manifest}")
    if payload.get("project_type") != "Series":
        return False

    play = payload.get("play")
    return isinstance(play, dict) and play.get("enabled") is False


def _selected_assistant_story_ids(repo: Path, target_alias: str | None) -> list[str]:
    from cf.ifserver.data.project_paths import configured_build_project
    selected = configured_build_project()
    if selected is not None:
        from cf.ifserver.data.world_data import story_alias
        expected = story_alias(selected.name, selected.name[6:].replace("-", " "))
        if not target_alias or target_alias.strip().casefold() != expected.casefold():
            raise RuntimeError(f"Build selection does not match selected project: {selected}")
        return [selected.name]
    authored_ids = _assistant_story_ids(repo)
    if target_alias:
        # An Editor Build operates on one selected first-class story. Resolve
        # the requested launcher alias to its stable Story ID *before* we
        # validate Agatha's complete authored authority. This prevents an
        # unrelated Pack folder from participating in a targeted build merely
        # because it happens to use a STORY-* product identifier.
        from cf.ifserver.data.world_data import story_alias

        normalized_alias = target_alias.strip().casefold()
        matches = [sid for sid in authored_ids if normalized_alias == story_alias(sid, sid[6:].replace("-", " ")).casefold()]
        if len(matches) != 1:
            raise RuntimeError(f"Unknown or ambiguous authored Interactive Fiction story alias: {target_alias}")
        authored_ids = matches
    return authored_ids


def _select_assistant_story_rows(
    repo: Path,
    rows: list[dict[str, Any]],
    *,
    target_alias: str | None = None,
    source_ids: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    """Join optional acquisition metadata onto Agatha's authored story authority.

    Agatha's STORY-* folders determine membership.  The acquisition workbook can
    enrich an authored runnable Story, but it can never create membership.
    Non-runnable Series projects are valid authored Agatha entries and are omitted
    only from the runtime Starter Pack build because, by definition, they do not
    own a Z-machine runtime.
    """
    authored_ids = _selected_assistant_story_ids(repo, target_alias)
    rows_by_story_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        title = str(row.get("ifdb_title") or row.get("query_title") or "").strip()
        if not title:
            continue
        story_id = story_card_id(title)
        if story_id in rows_by_story_id:
            raise RuntimeError(f"duplicate acquisition metadata for authored story {story_id}")
        rows_by_story_id[story_id] = row

    selected: list[dict[str, Any]] = []
    skipped_series: list[str] = []

    for story_id in authored_ids:
        if story_id in source_ids:
            continue  # A verified source product has its own producer.
        from cf.ifserver.data.project_source import (
            authoritative_ni_source, require_glulx_pipeline,
        )
        project = _installed_agatha_projects_root() / story_id
        if _assistant_series_is_non_runnable(repo, story_id):
            skipped_series.append(story_id)
            log(
                f"authored Agatha Series is non-runnable and has no standalone runtime; "
                f"keeping Assistant membership but omitting runtime Starter Pack row: {story_id}"
            )
            continue

        ni_source = authoritative_ni_source(project)
        if ni_source is not None:
            require_glulx_pipeline(ni_source)
        row = rows_by_story_id.get(story_id)
        if row is not None:
            selected.append(row)
            continue

        project = _installed_agatha_projects_root() / story_id
        source_root = project / "Source"
        if not source_root.is_dir():
            raise RuntimeError(
                f"Agatha Assistant authored runnable story {story_id} has neither acquisition metadata "
                f"nor a local Project Source directory: {source_root}"
            )

        release_root = source_root / "Release"
        release_runtimes = sorted(
            (path for path in release_root.rglob("*") if path.is_file() and path.suffix.casefold() in Z_SUFFIXES),
            key=lambda path: path.as_posix().casefold(),
        ) if release_root.is_dir() else []
        runtime_candidates = release_runtimes or sorted(
            (path for path in source_root.rglob("*") if path.is_file() and path.suffix.casefold() in Z_SUFFIXES),
            key=lambda path: path.as_posix().casefold(),
        )
        if not runtime_candidates:
            from cf.ifserver.data.project_source import resolve_project_source
            source = resolve_project_source(project).source
            kind = source_kind({}, source, [])
            if kind not in {"inform6", "inform7"}:
                raise RuntimeError(f"{story_id}: source-only project requires an Inform source: {source}")
            # The compiler is the existing implementation, not a fabricated seed.
            title = story_id[len("STORY-"):].replace("-", " ")
            seed = builds_root(repo) / "InteractiveFiction" / "Compiled" / story_id / ("initial.z8")
            seed.parent.mkdir(parents=True, exist_ok=True)
            # Stage a candidate first so a failed compile cannot replace a prior game.
            with tempfile.TemporaryDirectory(prefix="source-only-", dir=seed.parent) as td:
                candidate = Path(td) / "initial.z8"
                if kind == "inform7":
                    compile_inform7(source_root, source, candidate, release=True)
                else:
                    compile_inform6(source, candidate)
                validate_zmachine(candidate)
                candidate.replace(seed)
            runtime_candidates = [seed]
        if len(runtime_candidates) != 1:
            detail = ", ".join(path.relative_to(_installed_agatha_projects_root()).as_posix() for path in runtime_candidates) or "none"
            raise RuntimeError(
                f"Agatha Assistant authored runnable story {story_id} has no acquisition metadata and requires "
                f"exactly one local Z-machine runtime under {source_root}; found {len(runtime_candidates)}: {detail}"
            )

        runtime = runtime_candidates[0].resolve()
        from cf.ifserver.data.project_source import resolve_project_source
        local_source = resolve_project_source(project).source
        local_kind = source_kind({}, local_source, []) if local_source else ""
        title = story_id[len("STORY-"):].replace("-", " ")
        if story_card_id(title) != story_id:
            raise RuntimeError(
                f"cannot derive stable title identity for authored story {story_id}; derived title={title!r}"
            )
        selected.append({
            "query_title": title,
            "ifdb_title": title,
            "author": "CinterForge",
            "genre": "Interactive Fiction",
            "ifdb_tags": "local authored source",
            "playback_or_download_url": runtime.as_uri(),
            "file_name": runtime.name,
            "file_type": runtime.suffix.lstrip("."),
            "image_thumbnail_url": "",
            "libfizmo_compatible": "yes",
            "inform_source_found": "yes" if local_source else "no",
            "inform_source_file": local_source.name if local_source else "",
            "inform_source_url": local_source.resolve().as_uri() if local_source else "",
            "inform_system": {"inform7": "Inform 7", "inform6": "Inform 6"}.get(local_kind, ""),
            "_catalog_source": "agatha_local_project",
        })
        log(
            f"authored local story without acquisition row: story={story_id} "
            f"runtime={runtime}"
        )

    ignored = sorted(set(rows_by_story_id) - set(authored_ids), key=str.casefold)
    if ignored:
        log(
            f"acquisition catalog entries not present in Agatha Assistant are not product titles: "
            f"count={len(ignored)}"
        )
    log(
        f"Agatha Assistant authored story authority: {len(authored_ids)} entries "
        f"from {_installed_agatha_projects_root()}; "
        f"runtime stories={len(selected)} non-runnable series={len(skipped_series)}"
    )
    return selected


def _source_candidate_projects(repo: Path, target_alias: str | None = None) -> list[Path]:
    """Select standalone Inform 7 projects by format, not by story name."""
    from cf.ifserver.data.project_source import authoritative_ni_source

    root = _installed_agatha_projects_root()
    return [root / story_id for story_id in _selected_assistant_story_ids(repo, target_alias)
            if not _assistant_series_is_non_runnable(repo, story_id)
            and authoritative_ni_source(root / story_id) is not None]


def _source_candidate_selection(repo: Path) -> Path:
    return if_intermediates_root(repo) / "SourceStorySelection.json"


def build_source_candidates(repo: Path, target_alias: str | None = None) -> dict[str, Path]:
    """Build the source lane and record its exact outputs for later Test.

    The selection is not a production catalog. A failed translation cannot
    replace the previous complete selection. Targeted builds do not overwrite
    the aggregate selection used by Test.
    """
    projects = _source_candidate_projects(repo, target_alias)
    candidates = {project.name: prepare_inform7_build_candidate(repo, project)
                  for project in projects}
    if target_alias is None and candidates:
        selection = _source_candidate_selection(repo)
        receipt = {
            "schema": "cinterforge.inform7.source-selection.v1",
            "candidates": {name: path.name for name, path in candidates.items()},
        }
        _write_source_record(selection, receipt)
    return candidates


def build(repo: Path, workbook: Path, force: bool = False, *,
          target_alias: str | None = None, explicit_rebuild: bool = False) -> None:
    """Build both formats into the existing catalog, with distinct producers."""
    candidates = build_source_candidates(repo, target_alias)
    from cf.ifserver.data.project_source import verified_source_candidate
    for sid, candidate in candidates.items():
        verified_source_candidate(_installed_agatha_projects_root() / sid, candidate)
    if candidates:
        _build_legacy_catalog(repo, workbook, force, target_alias=target_alias,
                              explicit_rebuild=explicit_rebuild, source_candidates=candidates)
    else:
        _build_legacy_catalog(repo, workbook, force, target_alias=target_alias,
                              explicit_rebuild=explicit_rebuild)


def authored_walkthrough(project: Path) -> dict[str, Any] | None:
    """Read the optional authored validation contract, without running the VM."""
    project = Path(project).resolve()
    manifest = authored_member(authored_root(project), 'validation.json')
    if not manifest.is_file():
        return None
    raw = manifest.read_bytes()
    data = json.loads(raw)
    if data == {}:
        return None  # Empty authoring template is not an acceptance claim.
    if not isinstance(data, dict) or data.get("schema") != "cinterforge.if.authored-solution.v1":
        raise ValueError(f"{manifest}: invalid authored validation schema")
    relative = Path(str(data.get("source") or ""))
    source = (project / relative).resolve()
    if (not relative.parts or relative.is_absolute() or ".." in relative.parts
            or not source.is_relative_to(authored_root(project)) or not source.is_file()):
        raise ValueError(f"{manifest}: expected a project-relative Data walkthrough file")
    commands_raw = source.read_bytes()
    commands = json.loads(commands_raw)
    count, score, seed = data.get("expected_commands"), data.get("expected_score"), data.get("random_seed", 1)
    markers = data.get("completion_markers", [])
    if (not isinstance(commands, list) or any(not isinstance(c, str) or not c.strip()
            or "\n" in c or "\r" in c for c in commands)
            or type(count) is not int or count < 1 or len(commands) != count
            or type(score) is not int or score < 0
            or type(seed) is not int or not 1 <= seed <= 2147483647
            or not isinstance(markers, list) or any(not isinstance(m, str) or not m.strip() for m in markers)
            or not markers):
        raise ValueError(f"{manifest}: invalid commands, count, score, seed or completion markers")
    return {"source": relative.as_posix(), "commands": commands, "expected_commands": count,
            "expected_score": score, "random_seed": seed, "completion_markers": markers,
            "validation_sha256": hashlib.sha256(raw).hexdigest(),
            "walkthrough_sha256": hashlib.sha256(commands_raw).hexdigest()}


def _authored_final_score(output: str) -> int | None:
    # Inform's final score report is explicit; never infer it from an arbitrary
    # number, inventory count, turn count, or authored completion message.
    pattern = (r"\b(?:you\s+(?:have\s+)?scored|(?:your\s+|total\s+)?score\s*(?:is|was|:|=|of))"
               r"\s*(-?\d+)\b")
    matches = re.findall(pattern, output, flags=re.IGNORECASE)
    return int(matches[-1]) if matches else None


def _test_authored_walkthrough(project: Path, candidate: Path, engine_root: Path,
                              contract: dict[str, Any], machine_factory) -> dict[str, Any]:
    """Independent deterministic reference replay. Reports even failed runs."""
    from cf.ifserver.data.project_paths import project_validation_root
    from cf.ifserver.maintenance.install import glulxe_wasm_install
    from cf.ifserver.data.project_source import read_inform7_candidate_receipt, verify_inform7_candidate_source
    receipt = read_inform7_candidate_receipt(candidate)
    report = {"schema": "cinterforge.inform7.authored-replay.v1", "candidate": candidate.name,
              "reference_sha256": receipt["files"]["reference.ulx"],
              "runtime_sha256": dict(glulxe_wasm_install.RUNTIME_SHA256),
              "contract": contract, "status": "failed", "startup": "", "steps": [],
              "observed_score": None, "production_certified": False}
    output_path = project_validation_root(project, source_backed=True) / candidate.name / "authored-replay.json"
    machine = None
    try:
        machine = machine_factory(candidate / "reference.ulx", engine_root,
                                  random_seed=contract["random_seed"])
        report["startup"] = machine.startup_output
        markers = [" ".join(m.casefold().split()) for m in contract["completion_markers"]]
        def normalized(value):
            return " ".join(str(value).casefold().split())
        if any(m in normalized(report["startup"]) for m in markers):
            raise RuntimeError("Completion marker already present before walkthrough")
        for index, command in enumerate(contract["commands"], 1):
            state = machine.submit(command)
            report["steps"].append({"index": index, "command": command, "reference": state})
            observed = normalized(state["output"])
            completed = all(m in observed for m in markers)
            if index < contract["expected_commands"] and (completed or state.get("finished")):
                raise RuntimeError(f"Walkthrough completed or terminated early at command {index}")
        final = report["steps"][-1]["reference"]["output"]
        final_normalized = normalized(final)
        if not all(m in final_normalized for m in markers):
            raise RuntimeError("Expected completion markers absent after final command")
        # The host returns a cumulative display buffer. Score evidence must
        # come from the completion response, not an earlier SCORE command.
        completion_start = max(final_normalized.rfind(m) for m in markers)
        report["observed_score"] = _authored_final_score(final_normalized[completion_start:])
        if report["observed_score"] != contract["expected_score"]:
            raise RuntimeError(f"Expected score {contract['expected_score']}, observed {report['observed_score']}")
        if authored_walkthrough(project) != contract:
            raise RuntimeError("Authored validation inputs changed during replay")
        verify_inform7_candidate_source(project, receipt)
        report["status"] = "passed"
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        try:
            if machine is not None:
                machine.close()
        finally:
            _write_source_record(output_path, report)
    return report


def test_source_candidates(repo: Path) -> dict[str, Any]:
    """Test the exact aggregate Build selection, not a newly extracted model.

    Replay a native winning route against Glulxe, checking the final authored
    victory message. This is bounded behavioral evidence, not full parity or
    production certification. No authored files or candidate bytes are changed.
    """
    from cf.ifserver.data.project_source import (
        read_inform7_candidate_member, verified_source_candidate,
        verify_inform7_candidate_source,
    )
    from cf.ifserver.engine.native_game import reference_command, solve_native_profile
    from cf.ifserver.engine.story_session import StoryProduct, StorySession
    from cf.ifserver.maintenance.install import glulxe_wasm_install
    from cf.runtime.if_runtime import GlulxeHeadless

    projects = _source_candidate_projects(repo)
    if not projects:
        return {}
    selection = json.loads(_source_candidate_selection(repo).read_bytes())
    selected = selection.get("candidates", {})
    if (selection.get("schema") != "cinterforge.inform7.source-selection.v1"
            or set(selected) != {project.name for project in projects}):
        raise RuntimeError("Source candidate selection is stale; run source candidate Build")
    engine_root = glulxe_wasm_install.runtime_root(builds_root(repo))
    glulxe_wasm_install.verify_local_runtime(engine_root)
    results = {}
    for project in projects:
        identity = selected[project.name]
        if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
            raise RuntimeError(f"Invalid source candidate identity: {identity!r}")
        candidate = if_intermediates_root(repo) / "SourceStoryCandidates" / project.name / identity
        receipt = verified_source_candidate(project, candidate)
        model = json.loads(read_inform7_candidate_member(candidate, receipt, "native_game.json"))
        reference = candidate / "reference.ulx"
        if validate_glulx(reference)["sha256"] != receipt["files"]["reference.ulx"]:
            raise RuntimeError(f"{project.name}: reference integrity mismatch")
        contract = authored_walkthrough(project)
        authored_report = None
        if contract is not None:
            authored_report = _test_authored_walkthrough(project, candidate, engine_root, contract, GlulxeHeadless)
            log(f"{project.name}: authored walkthrough PASS ({contract['expected_commands']} commands, score={authored_report['observed_score']})")
        if (not receipt["native_profile_supported"] or model["diagnostics"]
                or not receipt["compiler_world"]["identity_resolved"]):
            # Native execution is a separate acceptance gate. A reference-only
            # Test must never invent native success or a missing authored replay.
            report = {
                "schema": "cinterforge.inform7.source-test.v1",
                "candidate": identity,
                "native_solution": {"status": "unsupported", "diagnostics": model["diagnostics"],
                                    "identity_resolved": receipt["compiler_world"]["identity_resolved"]},
                "authored_replay": ({"status": authored_report["status"],
                                     "observed_score": authored_report["observed_score"],
                                     "validation_sha256": contract["validation_sha256"],
                                     "walkthrough_sha256": contract["walkthrough_sha256"]}
                                    if authored_report is not None else {"status": "not-authored"}),
                "glulxe_runtime_sha256": dict(glulxe_wasm_install.RUNTIME_SHA256),
                "production_certified": False,
                "scope": "reference-only authored replay; native coverage incomplete",
            }
            verify_inform7_candidate_source(project, receipt)
            report_root = if_intermediates_root(repo) / "SourceStoryTests" / project.name / identity
            _write_source_record(report_root / "replay.json", report)
            from cf.ifserver.data.project_paths import project_validation_root
            _write_source_record(project_validation_root(project, source_backed=True) / identity / "replay.json", report)
            results[project.name] = report
            log(f"{project.name}: native replay SKIPPED (unsupported or unresolved semantics); "
                f"authored reference replay={report['authored_replay']['status']}")
            continue
        solution = solve_native_profile(model)
        if solution["status"] != "won":
            raise RuntimeError(f"{project.name}: native winning route not established: {solution['status']}")
        product = StoryProduct(candidate, identity=identity, project=project)
        session = StorySession(product, player_id='acceptance-player', session_id='native-reference-replay', provisional=True)
        independent = StorySession(product, player_id='independent-player', session_id='native-reference-replay', provisional=True)
        initial = session.view()
        independent_initial = independent.snapshot()
        native = session.game
        route = solution["route"]
        commands = [reference_command(model, step) for step in route]
        if not commands:
            raise RuntimeError(f"{project.name}: startup-only victory replay not supported")
        machine = product.open_reference(engine_root)
        transcript = []
        startup = machine.startup_output
        try:
            for step, command in zip(route, commands):
                transition = session.act(**step)
                outcome = transition["result"]
                if not outcome['accepted']:
                    raise RuntimeError(f"{project.name}: native replay rejected {step!r}")
                reference_state = machine.submit(command)
                transcript.append({"command": command, "native": outcome,
                                   "reference": reference_state, "session": transition})
            # The authored final message is independent of standard Inform
            # score/formatting prose. Require its first appearance at the final
            # command; a cumulative transcript could otherwise hide an early win.
            expected = native.messages[-1] if native.messages else ""
            actual = transcript[-1]["reference"]["output"]
            earlier = [startup, *(row["reference"]["output"] for row in transcript[:-1])]

            def normalize(value: str) -> str:
                return " ".join(value.casefold().split())

            if (not native.state["won"] or not expected
                    or normalize(expected) not in normalize(actual)
                    or any(normalize(expected) in normalize(value) for value in earlier)):
                raise RuntimeError(f"{project.name}: reference replay did not show the native victory message at the final action: {expected!r}")
        finally:
            machine.close()
        final_session = session.snapshot()
        if independent.snapshot() != independent_initial:
            raise RuntimeError(f"{project.name}: independent session state changed")
        if not any(card['category'] == 'story' for card in final_session['earned_cards']):
            raise RuntimeError(f"{project.name}: missing Story completion reward")
        restored = StorySession(product, player_id='acceptance-player', session_id='native-reference-replay', provisional=True)
        restored.restore(final_session)
        if restored.snapshot() != final_session:
            raise RuntimeError(f"{project.name}: Story session restore mismatch")
        verify_inform7_candidate_source(project, receipt)
        report = {
            "schema": "cinterforge.inform7.source-test.v1",
            "candidate": identity,
            "native_solution": solution,
            "story_session": {"initial": initial, "final": session.view(), "independent": True, "restored": True},
            "reference_startup": startup,
            "reference_transcript": transcript,
            "reference_victory_message": expected,
            "glulxe_runtime_sha256": dict(glulxe_wasm_install.RUNTIME_SHA256),
            "production_certified": False,
            "scope": "bounded winning-route reference replay; not full parity",
        }
        if authored_report is not None:
            report["authored_replay"] = {"status": authored_report["status"],
                                         "observed_score": authored_report["observed_score"],
                                         "validation_sha256": contract["validation_sha256"],
                                         "walkthrough_sha256": contract["walkthrough_sha256"]}
        else:
            report["authored_replay"] = {"status": "not-authored"}
        report_root = if_intermediates_root(repo) / "SourceStoryTests" / project.name / identity
        _write_source_record(report_root / "replay.json", report)
        from cf.ifserver.data.project_paths import project_validation_root
        _write_source_record(project_validation_root(project, source_backed=True) / identity / "replay.json", report)
        results[project.name] = report
        log(f"{project.name}: bounded native/reference winning-route replay PASS; no production certification")
    return results


def _stage_source_catalog_item(repo: Path, payload_root: Path, candidate: Path,
                               acquisition: dict, rights: dict, index: int) -> dict:
    """Emit the current source executable through the ordinary Story catalog.

    Graph/semantic products are kept in the source candidate, not fabricated to
    fit the legacy graph schema. The Story packager joins this row to that exact
    candidate. Card artwork uses the existing authored thumbnail or cover path.
    """
    from cf.ifserver.data.project_source import verified_source_candidate
    from cf.ifserver.data.story_registry import BY_STORY_ID
    from cf.ifserver.data.world_data import story_alias
    from cf.io.CinterUCI import UCI, writeEXIF
    from cf.build_cinterforge.interactiveFiction.stage_if_story_products import _replace_generated_tree

    sid = candidate.parent.name
    project = _installed_agatha_projects_root() / sid
    receipt = verified_source_candidate(project, candidate)
    spec = BY_STORY_ID.get(sid)
    title = str(acquisition.get("ifdb_title") or acquisition.get("query_title") or
                (spec.title if spec else sid[6:].replace("-", " ")))
    alias = story_alias(sid, title)
    runtime_dir = payload_root / "Stories" / sid
    runtime_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="source-runtime-", dir=runtime_dir.parent) as tmp:
        pending = Path(tmp) / sid
        pending.mkdir()
        shutil.copy2(candidate / "reference.ulx", pending / "reference.ulx")
        _replace_generated_tree(pending, runtime_dir)
    runtime = runtime_dir / "reference.ulx"
    validation = validate_glulx(runtime)
    if validation["sha256"] != receipt["files"]["reference.ulx"]:
        raise RuntimeError(f"{sid}: staged reference digest mismatch")
    cover = payload_root / "Artwork" / f"{sid}.jpg"
    thumbnail = next((project / name for name in ("thumbnail.jpg", "thumbnail.png", "thumbnail.jpeg")
                      if (project / name).is_file()), None)
    retained = if_artwork_root() / f"{sid}.jpg"
    if thumbnail or retained.is_file():
        from PIL import Image
        with Image.open(thumbnail or retained) as image:
            image.convert("RGB").save(cover, format="JPEG", quality=92)
        cover_report = {"status": "authored" if thumbnail else "cached"}
    else:
        cover_report = download_cover(str(acquisition.get("image_thumbnail_url") or ""), cover, title)
    ifdb_id = str(acquisition.get("ifdb_id") or "")
    rights_row = rights.get(ifdb_id, {})
    metadata = {
        "schema": "cinterforge.story.v2", "card_type": "STORY", "story_id": sid,
        "alias": alias, "title": title, "author": str(acquisition.get("author") or (spec.author if spec else "") or "CinterForge"),
        "genre": str(acquisition.get("genre") or (spec.genre if spec else "") or "Interactive Fiction"),
        "tags": str(acquisition.get("ifdb_tags") or "Inform 7"), "ifdb_id": ifdb_id,
        "source_filename": Path(receipt["source_entry"]).name,
        "runtime_filename": runtime.name, "runtime_format": ".ulx", "interpreter": "glulxe",
        "source_candidate": candidate.name, "source_sha256": receipt["source_sha256"],
        "runtime_relative_path": runtime.relative_to(payload_root).as_posix(),
        "artwork_relative_path": cover.relative_to(payload_root).as_posix(),
        "cover_acquisition": cover_report, "source_compile_kind": "inform7",
        "source_compile_status": "compiled", "source_acquired": True,
        "source_compile_validation": validation, "runtime_validation": validation,
        "assistant_id": "agatha", "conversation_template": "CONV-STORY",
        "libfizmo_compatible": False, "license": str(rights_row.get("license_text") or ""),
        "license_url": str(rights_row.get("license_url") or ""),
        "rights_tier": str(rights_row.get("rights_tier") or ""),
        "commercial_use": str(rights_row.get("commercial_use") or rights_row.get("commercial_story_use") or ""),
    }
    uci = UCI("")
    uci.initialize_from_generated_card("CINTER", "STRY", datetime.now(timezone.utc).strftime("%Y%m%d"), slug(title, 8), str(index), "en")
    metadata["uci"] = uci.getCardUCIString()
    card = payload_root / "Cards" / f"{sid}.jpg"
    shutil.copy2(cover, card)
    writeEXIF(str(card), json.dumps(metadata, ensure_ascii=False), str(cover), str(runtime))
    template_output = builds_root(repo) / "Templates" / "Output"
    template_output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(card, template_output / card.name)
    log(f"{sid}: staged Glulx catalog runtime; source candidate={candidate.name}")
    return {**metadata, "card_relative_path": card.relative_to(payload_root).as_posix(),
            "runtime_payload": runtime.relative_to(payload_root).as_posix(),
            "sha256": validation["sha256"], "bytes": validation["bytes"]}


def _build_legacy_catalog(repo: Path, workbook: Path, force: bool = False, *,
                          target_alias: str | None = None, explicit_rebuild: bool = False,
                          source_candidates: dict[str, Path] | None = None) -> None:
    """Existing catalog and legacy producer, with a separate source-product lane."""
    source_candidates = source_candidates or {}
    source_ids = frozenset(source_candidates)
    rows, rights, excluded = load_rows(workbook)
    acquisition_by_id = {story_card_id(str(row.get("ifdb_title") or row.get("query_title") or "").strip()): row
                         for row in rows if row.get("ifdb_title") or row.get("query_title")}
    from cf.ifserver.data.project_paths import configured_build_project
    selected_project = configured_build_project()
    # A selected source-backed Story needs no maintainer runtime or source
    # archive belonging to other registered titles (especially Dracula).
    if not (selected_project is not None and selected_project.name in source_ids):
        rows = (merge_registered_local_stories(repo, rows, source_ids=source_ids)
                if source_ids else merge_registered_local_stories(repo, rows))
    rows = _select_assistant_story_rows(repo, rows, target_alias=target_alias, source_ids=source_ids)
    if not rows and not source_candidates:
        raise RuntimeError("Agatha Assistant has no authored STORY titles")
    for item in excluded:
        log(f"exclude non-English Starter Pack title: {item['title']} ({item['reason']})")
    if excluded:
        log(f"English Starter Pack eligibility: included={len(rows)} excluded={len(excluded)}")

    # A per-story Editor Build must preflight only the selected story.  The
    # global --update-data maintainer build still preflights the complete
    # catalog.  Requiring unrelated catalog compilers here (for example ZILF
    # while explicitly rebuilding the Inform 7 Dracula story) makes the Editor
    # Build depend on tools it will never invoke.
    preflight_rows = rows
    if target_alias and rows:
        from cf.ifserver.data.world_data import story_alias as _target_story_alias
        preflight_rows = [
            row for row in rows
            if _target_story_alias(
                story_card_id(str(row.get("ifdb_title") or row.get("query_title")).strip()),
                str(row.get("ifdb_title") or row.get("query_title")).strip(),
            ).casefold() == target_alias.casefold()
        ]
        if not preflight_rows:
            raise RuntimeError(f"Unknown or unstaged Interactive Fiction story alias: {target_alias}")

    if preflight_rows:
        toolchain = preflight_toolchain(preflight_rows)
        log("toolchain preflight: " + json.dumps(toolchain, sort_keys=True))
    log("IF graph maintenance mode: preserve compatible canonical graph/checkpoint; reconcile all derived graph/presentation output")

    # Card I/O is only needed after the maintainer toolchain preflight passes.
    # Keeping this import here also lets accidental standalone invocation fail at
    # the supported-entry-point guard before loading the full CinterForge runtime.
    from cf.io.CinterUCI import UCI, writeEXIF

    root = builds_root(repo) / "InteractiveFiction"
    downloads = root / "Downloads"
    from cf.ifserver.data.project_paths import story_root
    projects = story_root()
    artwork = if_artwork_root()
    extracted = root / "Extracted"
    compiled = root / "Compiled"
    manifest_dir = root / "Manifest"
    template_output = builds_root(repo) / "Templates" / "Output"

    # Interactive Fiction working data belongs with the rest of the IF producer
    # outputs.  Builds/DLC is reserved for finalized distributable artifacts created
    # by --update-dlcs; it must not be used as the setup/update-data workspace.
    payload_root = root / "Intermediates" / "ProductStaging" / STARTER_PAYLOAD_FOLDER
    builds_dlc_root = (builds_root(repo) / "DLC").resolve()
    resolved_payload_root = payload_root.resolve()
    if builds_dlc_root == resolved_payload_root or builds_dlc_root in resolved_payload_root.parents:
        raise RuntimeError(
            f"Interactive Fiction working payload must not be staged under Builds/DLC: {resolved_payload_root}"
        )
    log(f"working workspace: {resolved_payload_root}")

    # Remove the legacy generated workspace if an older producer left one behind.
    # This is generated build output only; authored templates and packaged DLC are
    # not touched.
    legacy_payload_root = builds_root(repo) / "Packs" / "Built" / STARTER_PAYLOAD_FOLDER
    if legacy_payload_root.exists():
        log(f"remove legacy IF workspace from Models: {legacy_payload_root}")
        shutil.rmtree(legacy_payload_root)
    payload_cards = payload_root / "Cards"
    payload_stories = payload_root / "Stories"
    payload_sources = payload_root / "Sources"
    payload_artwork = payload_root / "Artwork"
    payload_graphs = payload_root / "Graphs"

    # Graphviz WASM is a browser dependency of IFPlayer, not a runtime-installed
    # product.  The maintainer producer has already acquired/validated it under
    # Builds/InteractiveFiction/GraphViz.  Copy only its finished consumer files + manifest into
    # the Starter Pack so every installed IF product is self-contained.
    graphviz_product_source = graphviz_root(repo)
    graphviz_product_dest = payload_root / "Runtime" / "Shared" / "GraphvizWASM"
    graphviz_web_source = graphviz_product_source / "Web"
    graphviz_manifest_source = graphviz_product_source / "graphviz_wasm.json"
    if not graphviz_manifest_source.is_file() or not (graphviz_web_source / "package.json").is_file() or not any(graphviz_web_source.rglob("*.js")):
        raise RuntimeError(
            f"Maintainer --update-data did not produce complete Graphviz WASM browser files: {graphviz_product_source}"
        )
    if graphviz_product_dest.exists():
        shutil.rmtree(graphviz_product_dest)
    shutil.copytree(graphviz_web_source, graphviz_product_dest / "Web")
    shutil.copy2(graphviz_manifest_source, graphviz_product_dest / "graphviz_wasm.json")
    log(f"packaged Graphviz WASM browser runtime in Starter Pack: {graphviz_product_dest}")

    for directory in (
        downloads,
        projects,
        artwork,
        extracted,
        compiled,
        manifest_dir,
        template_output,
        payload_cards,
        payload_stories,
        payload_sources,
        payload_artwork,
        payload_graphs,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    # Copy the single checked-in IFPlayer settings domain into product data.
    # Runtime, setup/build validation, and the browser all consume the same JSON
    # policy plus CSV physical-binding defaults; no generated shadow input config.
    payload_settings = payload_root / runtime_value("settings_folder")
    if payload_settings.exists():
        shutil.rmtree(payload_settings)
    shutil.copytree(IFPLAYER_SETTINGS_DIR, payload_settings)

    from cf.ifserver.data.world_data import story_alias as _target_story_alias

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    now = datetime.now(timezone.utc)

    all_rows = list(rows)
    for index, row in enumerate(all_rows, 1):
        title = str(row.get("ifdb_title") or row.get("query_title")).strip()
        card_id = story_card_id(title)
        if target_alias:
            from cf.ifserver.data.world_data import story_alias as _target_story_alias
            if _target_story_alias(card_id, title).casefold() != target_alias.casefold():
                continue
        if card_id in seen:
            raise RuntimeError(f"duplicate STORY id: {card_id}")
        seen.add(card_id)

        runtime_url = str(row.get("playback_or_download_url") or "").strip()
        filename = str(row.get("file_name") or "").strip()
        image_url = str(row.get("image_thumbnail_url") or "").strip()
        if not runtime_url or not filename:
            raise RuntimeError(f"{title}: missing runtime URL or filename")

        retained = downloads / card_id / Path(filename).name
        from cf.ifserver.data.project_paths import project_semantic_root
        local_runtimes = sorted(p for p in project_semantic_root(projects / card_id).glob("*")
                                if p.is_file() and p.suffix.casefold() in Z_SUFFIXES)
        if (os.environ.get("CINTERFORGE_IF_OFFLINE") == "1" and explicit_rebuild
                and not retained.is_file() and len(local_runtimes) == 1 and not runtime_url.startswith("file:")):
            downloaded = local_runtimes[0]
        else:
            downloaded = (Path(urllib.request.url2pathname(urllib.parse.urlparse(runtime_url).path))
                          if row.get("_catalog_source") == "agatha_local_project" and runtime_url.startswith("file:")
                          else download(runtime_url, retained, force))
        runtime_payload = downloaded
        if downloaded.name.casefold().endswith(ARCHIVE_SUFFIXES):
            z_payload = extract_single_z(downloaded, extracted / card_id / "Runtime")
            if z_payload:
                runtime_payload = z_payload

        cover = artwork / f"{card_id}.jpg"
        cover_report = download_cover(image_url, cover, title, force)

        # --update-data is the authoritative Interactive Fiction world-build
        # step.  Acquire advertised source here so deterministic topology can be
        # derived from authored structure as well as verified solution replay.
        # Runtime Play/Solve must consume these generated assets rather than
        # rediscovering basic geography during play.
        declared_source_found = str(row.get("inform_source_found") or "").strip().casefold() in {"yes", "true", "1"}
        declared_source_file = str(row.get("inform_source_file") or "").strip()
        declared_source_url = str(row.get("inform_source_url") or "").strip()
        if declared_source_found:
            log(
                f"{card_id}: acquiring declared source file={declared_source_file!r} "
                f"url={declared_source_url!r}"
            )
            if not declared_source_file or not declared_source_url:
                raise RuntimeError(
                    f"{card_id}: workbook declares inform_source_found=yes but source metadata is incomplete: "
                    f"file={declared_source_file!r} url={declared_source_url!r}"
                )

        project = projects / card_id
        project_source_root = project / "Source"
        if project_source_root.is_dir():
            # Project Source is the mutable build authority. The workbook may say
            # where the source originally came from, but Build must never replace
            # or bypass the checked-in/edited Project source with a fresh download.
            from cf.ifserver.data.project_source import resolve_project_source
            resolved_project_source = resolve_project_source(project)
            source_file = resolved_project_source.source
            extracted_source_files = [
                path for path in project_source_root.rglob("*") if path.is_file()
            ]
            log(
                f"{card_id}: using authoritative Project Source "
                f"{source_file.relative_to(project_source_root)}"
            )
        else:
            source_file, extracted_source_files = _source_asset(
                row, project_source_root, force
            )
        if declared_source_found and (source_file is None or not source_file.is_file()):
            raise RuntimeError(
                f"{card_id}: workbook declares source {declared_source_file!r}, but Project/acquisition did not "
                f"produce that physical source file from {declared_source_url!r}; refusing source=none"
            )

        # Metadata such as IFDB tags may advertise that source exists somewhere,
        # but that is not the same thing as having an authored source artifact in
        # this curated build.  Compile only source that was actually acquired.
        # Otherwise keep the already-downloaded Z-machine runtime and record the
        # missing source as provenance instead of failing a playable title.
        located_source_files = [
            path for path in extracted_source_files
            if path.is_file() and (
                path.suffix.casefold() in SOURCE_SUFFIXES or path.name.casefold() in TEXT_SOURCE_NAMES
            )
        ]
        source_acquired = source_file is not None or bool(located_source_files)
        declared_kind = source_kind(row, None, [])
        kind = source_kind(row, source_file, extracted_source_files) if source_acquired else ""
        if declared_kind and not source_acquired:
            log(
                f"{card_id}: {declared_kind} source is advertised but no curated source artifact "
                "was acquired; retaining the validated existing Z-machine runtime"
            )

        # The source may have been acquired during this Build rather than being
        # present at catalog preflight. Never use a curated Z-code file or a
        # pinned graph checkpoint as a fallback for an authored .ni project.
        from cf.ifserver.data.project_source import authoritative_ni_source, require_glulx_pipeline
        ni_source = authoritative_ni_source(project)
        if ni_source is not None:
            require_glulx_pipeline(ni_source)
        if source_file is not None and source_file.is_file() and source_file.suffix.casefold() == ".ni":
            require_glulx_pipeline(source_file)

        # Keep the curated/prebuilt runtime available while source compilation is
        # attempted. Inform compilation is part of the future Book pipeline and
        # therefore remains mandatory. Historical ZIL repositories are different:
        # some canonical snapshots are explicitly not known to rebuild with ZILF.
        # For those, a failed ZIL rebuild may fall back only to a validated,
        # smoke-tested curated Z-machine runtime; source is still retained and the
        # failed rebuild is recorded in the manifest.
        prebuilt_runtime = runtime_payload
        prebuilt_validation: dict[str, Any] | None = None
        if prebuilt_runtime.suffix.casefold() in Z_SUFFIXES:
            try:
                prebuilt_validation = validate_zmachine(prebuilt_runtime)
            except Exception:
                prebuilt_validation = None

        graph_dir = payload_graphs / card_id
        from cf.ifserver.data.world_data import story_alias as _world_story_alias
        os.environ["CINTERFORGE_IF_STORY_ALIAS"] = _world_story_alias(card_id, title)
        os.environ["CINTERFORGE_IF_STORY_ID"] = card_id
        if explicit_rebuild or row.get("_catalog_source") == "agatha_local_project":
            pinned_runtime, pinned_reason = None, "explicit story Build requires fresh runtime"
        else:
            pinned_runtime, pinned_reason = _find_pinned_resume_runtime(
                payload_root=payload_root, payload_graphs=payload_graphs, compiled_root=compiled,
                card_id=card_id, prebuilt_runtime=prebuilt_runtime,
            )

        compiled_payload: Path | None = None
        compile_report: dict[str, Any] | None = None
        compile_status = "not-requested"
        compile_error = ""
        if pinned_runtime is not None:
            runtime_payload = pinned_runtime
            pinned_validation = validate_zmachine(runtime_payload)
            pinned_smoke = smoke_test_zmachine(runtime_payload, required=False)
            compile_status = "resume-pinned-existing-runtime"
            compile_report = {
                "status": compile_status,
                "reason": pinned_reason,
                "runtime_validation": pinned_validation,
                "runtime_smoke_test": pinned_smoke,
            }
            log(
                f"{card_id}: existing traversal checkpoint pins runtime "
                f"{runtime_payload} ({pinned_reason}); skipping source recompilation so VM saves remain restorable"
            )
        elif graph_dir.exists() and any(graph_dir.iterdir()):
            log(
                f"{card_id}: existing graph folder could not pin its checkpoint runtime "
                f"({pinned_reason}); a fresh runtime will be built and resume compatibility will be reported explicitly"
            )

        if kind and pinned_runtime is None:
            compiled_suffix = ".z3" if kind == "zil" else (".zblorb" if kind == "inform7" else ".z8")
            compiled_payload = compiled / card_id / f"{slug(title)}{compiled_suffix}"
            if kind == "zil":
                # ZIL is never compiled by the CinterForge story Build. The
                # authored source is retained/mined by source_topology while the
                # curated compiled game remains runtime authority for traversal,
                # solving, replay and validation.
                if prebuilt_validation is None:
                    raise RuntimeError(
                        f"{title}: ZIL source requires an existing valid compiled Z-machine runtime; "
                        "CinterForge does not compile ZIL"
                    )
                prebuilt_smoke = smoke_test_zmachine(prebuilt_runtime, required=True)
                runtime_payload = prebuilt_runtime
                compile_status = "zil-source-analysis-existing-runtime"
                compile_report = {
                    "status": compile_status,
                    "compiled_artifact_role": "existing-authoritative-runtime",
                    "authoritative_runtime": str(prebuilt_runtime),
                    "prebuilt_runtime_validation": prebuilt_validation,
                    "runtime_smoke_test": prebuilt_smoke,
                    "source_role": "world-data-analysis-only",
                }
                compiled_payload = None
                log(
                    f"{card_id}: ZIL source retained for world-data analysis; "
                    f"using existing compiled runtime {prebuilt_runtime.name}"
                )
            elif kind == "inform6":
                if source_file is None:
                    candidates = [path for path in extracted_source_files if path.suffix.casefold() == ".inf"]
                    if len(candidates) != 1:
                        raise RuntimeError(f"{title}: Inform 6 source is declared but a single .inf source could not be located")
                    source_file = candidates[0]
                compile_inform6(source_file, compiled_payload)
                compile_report = validate_zmachine(compiled_payload)
                compile_report["runtime_smoke_test"] = smoke_test_zmachine(compiled_payload, required=True)
                if explicit_rebuild or row.get("_catalog_source") == "agatha_local_project":
                    compile_status = "compiled-and-tested-authoritative"
                    compile_report["status"] = compile_status
                    compile_report["compiled_artifact_role"] = "authoritative-runtime"
                    runtime_payload = compiled_payload
                    compile_report["authoritative_runtime"] = str(compiled_payload)
                    log(f"{card_id}: explicit story Build selected freshly compiled runtime {compiled_payload.name}")
                else:
                    compile_status = "compiled-and-tested-analysis-only"
                    compile_report["status"] = compile_status
                    compile_report["compiled_artifact_role"] = "source-analysis-only"
                    if prebuilt_validation is not None:
                        runtime_payload = prebuilt_runtime
                        compile_report["authoritative_runtime"] = str(prebuilt_runtime)
                        log(
                            f"{card_id}: Inform 6 source rebuild validated as analysis-only; preserving curated runtime "
                            f"{prebuilt_runtime.name} for deterministic replay and IFPlayer"
                        )
                    else:
                        runtime_payload = compiled_payload
                        compile_report["authoritative_runtime"] = str(compiled_payload)
            elif kind == "inform7":
                source_root = project_source_root
                if source_file is None:
                    i7_candidates = [
                        path for path in extracted_source_files
                        if path.suffix.casefold() in {".ni", ".i7"} or path.name.casefold() in TEXT_SOURCE_NAMES
                    ]
                    if len(i7_candidates) == 1:
                        source_file = i7_candidates[0]
                try:
                    compile_inform7(source_root, source_file, compiled_payload)
                except (subprocess.CalledProcessError, RuntimeError) as exc:
                    compile_error = f"{type(exc).__name__}: {exc}"
                    if explicit_rebuild or row.get("_catalog_source") == "agatha_local_project" or prebuilt_validation is None:
                        raise RuntimeError(
                            f"{title}: Inform 7 compilation failed and no valid curated Z-machine runtime is available: "
                            f"{compile_error}"
                        ) from exc
                    prebuilt_smoke = smoke_test_zmachine(prebuilt_runtime, required=True)
                    compile_status = "failed-using-validated-prebuilt-runtime"
                    compile_report = {
                        "status": compile_status,
                        "error": compile_error,
                        "prebuilt_runtime_validation": prebuilt_validation,
                        "runtime_smoke_test": prebuilt_smoke,
                    }
                    runtime_payload = prebuilt_runtime
                    log(
                        f"{card_id}: Inform 7 rebuild failed with the installed compiler; "
                        f"using validated curated runtime {prebuilt_runtime.name} and retaining source "
                        f"({compile_error})"
                    )
                else:
                    compile_report = validate_zmachine(compiled_payload)
                    compile_report["runtime_smoke_test"] = smoke_test_zmachine(compiled_payload, required=True)
                    if explicit_rebuild or row.get("_catalog_source") == "agatha_local_project":
                        compile_status = "compiled-and-tested-authoritative"
                        compile_report["status"] = compile_status
                        compile_report["compiled_artifact_role"] = "authoritative-runtime"
                        runtime_payload = compiled_payload
                        compile_report["authoritative_runtime"] = str(compiled_payload)
                        log(f"{card_id}: explicit story Build selected freshly compiled runtime {compiled_payload.name}")
                    else:
                        compile_status = "compiled-and-tested-analysis-only"
                        compile_report["status"] = compile_status
                        compile_report["compiled_artifact_role"] = "source-analysis-only"
                        if prebuilt_validation is not None:
                            runtime_payload = prebuilt_runtime
                            compile_report["authoritative_runtime"] = str(prebuilt_runtime)
                            log(
                                f"{card_id}: source rebuild validated as analysis-only; preserving curated runtime "
                                f"{prebuilt_runtime.name} for deterministic replay and IFPlayer"
                            )
                        else:
                            runtime_payload = compiled_payload
                            compile_report["authoritative_runtime"] = str(compiled_payload)

        playable = runtime_payload.suffix.casefold() in Z_SUFFIXES
        if not playable:
            if str(row.get("libfizmo_compatible") or "").strip().casefold() == "yes":
                raise RuntimeError(f"{title}: marked libfizmo-compatible but produced {runtime_payload.name}")
            raise RuntimeError(f"{title}: no validated Z-machine runtime was produced ({runtime_payload})")
        runtime_validation = validate_zmachine(runtime_payload)

        ifdb_id = str(row.get("ifdb_id") or "").strip()
        rights_row = rights.get(ifdb_id, {})
        relative_runtime = Path("Stories") / card_id / runtime_payload.name
        staged_runtime = payload_root / relative_runtime
        staged_runtime.parent.mkdir(parents=True, exist_ok=True)

        # Local authored projects select a freshly compiled authoritative
        # runtime even during an aggregate build. Reconcile their graph lifetime
        # with that decision before replacing the staged runtime bytes.
        source_graph_changed = False
        if (compile_status == "compiled-and-tested-authoritative"
                and (explicit_rebuild or row.get("_catalog_source") == "agatha_local_project")):
            source_graph_changed = _retire_changed_source_graph(
                repo, graph_dir, runtime_payload, staged_runtime.parent, story_id=card_id,
            )

        # A staged STORY is required to contain exactly one Z-machine runtime.
        # The curated download filename/version can change between maintenance
        # runs (for example Advent.z5 replacing an older differently named
        # runtime).  Graph deletion intentionally removes the checkpoint that
        # would otherwise pin the old bytes, but it does not delete Stories/.
        # Without pruning here the obsolete runtime survives beside the new one
        # and deterministic Solution validation correctly rejects the ambiguous
        # story directory.  Keep only the runtime selected above.  This is safe
        # for resume as well: when a checkpoint pins a runtime, runtime_payload
        # is that exact pinned file and every other Z-machine file is stale.
        stale_staged_runtimes = sorted(
            (
                path
                for path in staged_runtime.parent.iterdir()
                if path.is_file()
                and path.suffix.casefold() in Z_SUFFIXES
                and path.resolve() != staged_runtime.resolve()
            ),
            key=lambda path: path.name.casefold(),
        )
        for stale_runtime in stale_staged_runtimes:
            log(f"{card_id}: removing stale staged runtime {stale_runtime.name}; selected {staged_runtime.name}")
            stale_runtime.unlink()

        # Resume-pinned runtimes can already be the staged runtime.  In that
        # case copying the file onto itself raises shutil.SameFileError and
        # aborts update-data before the graph builder can resume.  Preserve the
        # exact pinned bytes in place; only copy when source and destination
        # are genuinely different files.
        if runtime_payload.resolve() != staged_runtime.resolve():
            shutil.copy2(runtime_payload, staged_runtime)
        else:
            log(f"{card_id}: pinned runtime already staged; preserving in place for resume")

        staged_cover = payload_artwork / f"{card_id}.jpg"
        shutil.copy2(cover, staged_cover)

        resolved_graph_dir = graph_dir.resolve()
        if builds_dlc_root == resolved_graph_dir or builds_dlc_root in resolved_graph_dir.parents:
            raise RuntimeError(f"IF graph output escaped into Builds/DLC: {resolved_graph_dir}")
        # Graph exploration is durable producer state.  update-data may rebuild the
        # runtime, cards, artwork, and derived graph renderings, but it must never
        # erase an existing story graph/checkpoint before the graph builder has a
        # chance to validate and resume it.  A clean traversal is an explicit
        # maintainer action: delete this story's Graphs/<STORY-id> directory.
        graph_dir.mkdir(parents=True, exist_ok=True)
        log(f"{card_id}: graph output directory: {graph_dir}")
        # canonical_graph.json is durable producer state, but every presentation and
        # normalized topology product around it is derived output. Always run the
        # graph preparation/reconciliation pass during update-data. The graph engine
        # itself preserves a compatible canonical graph/checkpoint when
        # rebuild_for_runtime=False, then reapplies current source topology, static
        # semantics, normalization, and presentation generation. This repairs stale
        # generated products without throwing away durable traversal knowledge.
        pipeline_revision, prepare_canonical_if_graph = _load_if_graph_api()
        log(
            f"{card_id}: reconciling graph/presentation with graph pipeline {pipeline_revision}; "
            f"preserve_compatible_graph={'no' if explicit_rebuild or source_graph_changed else 'yes'}"
        )
        graph_report = prepare_canonical_if_graph(
            staged_runtime,
            graph_dir,
            story_id=card_id,
            title=title,
            rebuild_for_runtime=explicit_rebuild or source_graph_changed,
        )
        canonical_graph_path = graph_dir / "canonical_graph.json"
        if canonical_graph_path.is_file():
            canonical_graph = json.loads(canonical_graph_path.read_text(encoding="utf-8"))
            if isinstance(canonical_graph, dict):
                # update-data derives WorldData but must not rewrite the checked-in
                # Story/<STORY-id>/Data baseline.  Put generated snapshots under
                # Builds so a maintenance/build pass cannot dirty the source tree.
                world_datasets = normalize_with_authored(canonical_graph, write_canonical=False)
                generated_world_root = (builds_root(repo) / "InteractiveFiction" / "Intermediates" / "GeneratedWorldData" / card_id)
                generated_world_root.mkdir(parents=True, exist_ok=True)
                for world_kind, world_payload in world_datasets.items():
                    (generated_world_root / f"{world_kind}.json").write_text(
                        json.dumps(world_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                    )
                apply_to_graph(canonical_graph, world_datasets)
                canonical_graph_path.write_text(
                    json.dumps(canonical_graph, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                log(
                    f"{card_id}: world JSON normalized "
                    + " ".join(f"{kind}={len((payload.get('records') or {}))}" for kind, payload in world_datasets.items())
                )

        log(
            f"{card_id}: prepared IF graph states={graph_report['state_count']} "
            f"transitions={graph_report['transition_count']} "
            f"status={graph_report['exploration_status']} "
            f"game_completed={graph_report['game_completed']} "
            f"truncated={graph_report['truncated']} "
            f"z_objects={graph_report.get('static_object_count', 0)} "
            f"z_properties={graph_report.get('static_property_count', 0)} "
            f"structural_rooms={graph_report.get('structural_room_count', 0)} "
            f"structural_exits={graph_report.get('structural_exit_count', 0)} "
            f"learned_properties={len(graph_report.get('property_semantics', {}))}"
        )

        staged_source_paths: list[str] = []
        legacy_source_files: list[Path] = []
        if source_file and source_file.is_file():
            legacy_source_files.append(source_file)
        legacy_source_files.extend(path for path in extracted_source_files if path.is_file())
        if legacy_source_files:
            source_dest_root = payload_sources / card_id
            source_dest_root.mkdir(parents=True, exist_ok=True)
            source_seen: set[str] = set()
            source_card_root = (projects / card_id / "Source").resolve()
            for candidate in legacy_source_files:
                key = candidate.resolve().as_posix()
                if key in source_seen:
                    continue
                source_seen.add(key)
                try:
                    relative_source = candidate.resolve().relative_to(source_card_root)
                except ValueError:
                    relative_source = Path(candidate.name)
                if ".git" in relative_source.parts:
                    continue
                destination = source_dest_root / relative_source
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(candidate, destination)
                staged_source_paths.append(destination.relative_to(payload_root).as_posix())

        metadata = {
            "schema": "cinterforge.story.v2",
            "card_type": "STORY",
            "story_id": card_id,
            "alias": _target_story_alias(card_id, title),
            "title": title,
            "author": str(row.get("author") or ""),
            "genre": str(row.get("genre") or ""),
            "tags": str(row.get("ifdb_tags") or ""),
            "ifdb_id": ifdb_id,
            "source_url": runtime_url,
            "image_thumbnail_url": image_url,
                "cover_acquisition": cover_report,
            "source_filename": downloaded.name,
            "runtime_filename": staged_runtime.name,
            "runtime_format": staged_runtime.suffix.lower(),
            "runtime_relative_path": relative_runtime.as_posix(),
            "artwork_relative_path": staged_cover.relative_to(payload_root).as_posix(),
            "canonical_graph_relative_path": (graph_dir / "canonical_graph.json").relative_to(payload_root).as_posix(),
            "automated_traversal_relative_path": (graph_dir / "automated_traversal.json").relative_to(payload_root).as_posix(),
            "canonical_graph_texture_relative_path": (graph_dir / "canonical_graph.svg").relative_to(payload_root).as_posix(),
            "automated_traversal_texture_relative_path": (graph_dir / "automated_traversal.svg").relative_to(payload_root).as_posix(),
            # The deterministic atlas and model are populated by the Solution
            # acceptance stage immediately after STORY staging.  These stable
            # paths let downstream RAG/packaging consume one topology without
            # depending on the order in which producer metadata is serialized.
            "deterministic_atlas_relative_path": (graph_dir / "deterministic_atlas.json").relative_to(payload_root).as_posix(),
            "dungeon_map_relative_path": (graph_dir / "dungeon_map.json").relative_to(payload_root).as_posix(),
            "dungeon_map_svg_relative_path": (graph_dir / "dungeon_map.svg").relative_to(payload_root).as_posix(),
            "dungeon_map_gltf_relative_path": (graph_dir / "dungeon_map.gltf").relative_to(payload_root).as_posix(),
            "current_gltf_relative_path": (graph_dir / "SVG" / "current_gltf.gltf").relative_to(payload_root).as_posix(),
            "graph_analysis": {
                "state_count": graph_report["state_count"],
                "transition_count": graph_report["transition_count"],
                "truncated": graph_report["truncated"],
            },
            "inform_source_found": bool(legacy_source_files),
            "inform_source_declared": str(row.get("inform_source_found") or ""),
            "inform_source_files": staged_source_paths,
            "inform_source_url": str(row.get("inform_source_url") or ""),
            "inform_system": str(row.get("inform_system") or ""),
            "source_declared_kind": declared_kind,
            "source_acquired": source_acquired,
            "source_compile_kind": kind,
            "source_compile_status": compile_status,
            "source_compile_error": compile_error,
            "source_compile_validation": compile_report,
            "libfizmo_compatible": True,
            "assistant_id": "agatha",
            "conversation_template": "CONV-STORY",
            "license": str(rights_row.get("license_text") or ""),
            "license_url": str(rights_row.get("license_url") or ""),
            "rights_tier": str(rights_row.get("rights_tier") or ""),
            "commercial_use": str(rights_row.get("commercial_use") or rights_row.get("commercial_story_use") or ""),
            "runtime_validation": runtime_validation,
        }
        uci = UCI("")
        uci.initialize_from_generated_card("CINTER", "STRY", now.strftime("%Y%m%d"), slug(title, 8), str(index), "en")
        metadata["uci"] = uci.getCardUCIString()

        card = payload_cards / f"{card_id}.jpg"
        shutil.copy2(cover, card)
        writeEXIF(str(card), json.dumps(metadata, ensure_ascii=False), str(cover), str(staged_runtime))
        shutil.copy2(card, template_output / card.name)

        items.append(
            {
                **metadata,
                "card_relative_path": card.relative_to(payload_root).as_posix(),
                "runtime_payload": staged_runtime.relative_to(payload_root).as_posix(),
                "sha256": runtime_validation["sha256"],
                "bytes": runtime_validation["bytes"],
            }
        )
        log(
            f"STORY {index}/{len(rows)} {card_id} runtime={staged_runtime.name} "
            f"source={kind or 'none'} compile={compile_status} tested=V{runtime_validation['header_version']}"
        )

    if target_alias and not items and not source_candidates:
        raise RuntimeError(f"Unknown or unstaged Interactive Fiction story alias: {target_alias}")

    minecraft_plans: dict[str, str] = {}
    if items:
        # Fresh canonical graphs are now complete.  Generate the unified spatial
        # atlas before later asset-candidate/packaging stages.  This reads topology
        # but never writes back into canonical_graph.json.
        from .spatial_scene import generate_unified_scene, sync_frobozz_all_map
        if target_alias:
            staged_story_ids = {path.name for path in payload_graphs.iterdir() if path.is_dir() and path.name not in source_ids and (path / "canonical_graph.json").is_file()}
        else:
            staged_story_ids = {str(item.get("story_id") or "").strip() for item in items}
            staged_story_ids.discard("")
        default_scene_path, unified_scene_path = generate_unified_scene(
            payload_graphs,
            payload_root / "UnifiedScene",
            story_ids=staged_story_ids,
        )
        log(f"generated unified IFPlayer spatial atlas default={default_scene_path} editable={unified_scene_path}")
        unified_scene_payload = json.loads(unified_scene_path.read_text(encoding="utf-8"))
        frobozz_map_path, frobozz_added_rooms = sync_frobozz_all_map(unified_scene_payload)
        log(
            f"synchronized Frobozz authored map path={frobozz_map_path} "
            f"new_rooms={len(frobozz_added_rooms)}"
        )

        # Emit neutral Minecraft geometry plans from the *merged* editable scene.
        # These contain no Bedrock serialization; HopeSteam/MCBedrockWorld remains
        # the only world writer.  A story gets a plan whenever its graph exists, so
        # newly staged stories such as Dracula enter this path without a code branch.
        from cf.ifserver.data.story_registry import story_specs
        from .minecraft_spatial import write_spatial_plan
        minecraft_plan_root = payload_root / "MinecraftPlans"
        minecraft_plans: dict[str, str] = {}
        for story_spec in story_specs():
            graph_path = payload_graphs / story_spec.story_id / "canonical_graph.json"
            if story_spec.story_id in source_ids or story_spec.story_id not in staged_story_ids or not graph_path.is_file():
                continue
            plan_path = write_spatial_plan(
                unified_scene_path,
                story_spec.alias,
                minecraft_plan_root / f"{story_spec.alias}.json",
            )
            minecraft_plans[story_spec.alias] = plan_path.relative_to(payload_root).as_posix()
            log(f"generated IF->Minecraft spatial plan story={story_spec.alias} path={plan_path}")

    elif target_alias:
        prior = payload_root / "interactive_fiction.json"
        if prior.is_file():
            minecraft_plans = dict(json.loads(prior.read_text(encoding="utf-8")).get("minecraft_spatial_plans") or {})
    for sid, candidate in source_candidates.items():
        item = _stage_source_catalog_item(repo, payload_root, candidate,
                                          acquisition_by_id.get(sid, {}), rights, len(items) + 1)
        minecraft_plans.pop(item["alias"], None)  # Never advertise stale Z-machine geometry.
        items.append(item)

    if target_alias:
        prior_manifest_path = payload_root / "interactive_fiction.json"
        if prior_manifest_path.is_file():
            try:
                prior_items = list(json.loads(prior_manifest_path.read_text(encoding="utf-8")).get("items") or [])
            except Exception:
                prior_items = []
            replaced_ids = {str(item.get("story_id") or "") for item in items}
            items = [item for item in prior_items if str(item.get("story_id") or "") not in replaced_ids] + items
            items.sort(key=lambda item: str(item.get("story_id") or "").casefold())

    manifest = {
        "schema": "cinterforge.interactive_fiction.catalog.v2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "assistant_id": "agatha",
        "conversation_template": "CONV-STORY",
        "count": len(items),
        "story_cards": [item["story_id"] for item in items],
        "excluded_titles": excluded,
        "minecraft_spatial_plans": minecraft_plans,
        "items": items,
    }
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (manifest_dir / "interactive_fiction.json").write_text(manifest_text, encoding="utf-8")
    (payload_root / "interactive_fiction.json").write_text(manifest_text, encoding="utf-8")
    installer_manifest = update_starter_pack_installer_manifest(repo)
    log(
        f"complete stories={len(items)} payload={payload_root} "
        f"manifest={payload_root / 'interactive_fiction.json'} installer_manifest={installer_manifest}"
    )


def update_starter_pack_installer_manifest(repo_root: Path) -> Path:
    """Keep the installer manifest consistent without inventing obsolete IF Packs.

    Agatha's Pack sources are authored under CinterForgePlugins/Assistants.
    The old Interactive Fiction Assistant installer was removed from that
    catalog, so it must not be recreated from legacy staged template paths.
    Installer relationships for current Packs belong to their authored data.
    """
    manifest_path = builds_root(repo_root) / "Manifest" / "INSTALL-Mod.install.json"
    if not manifest_path.is_file():
        log("No generated installer manifest; current Assistant Packs own installer metadata")
        return manifest_path

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Invalid installer manifest {manifest_path}: {exc}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("installers"), list):
        raise RuntimeError(f"Installer manifest must contain installers: []: {manifest_path}")

    legacy_pack = "CinterForge - Interactive Fiction AI Assistant"
    installers = data["installers"]
    remaining = [
        entry for entry in installers
        if not (
            isinstance(entry, dict)
            and str(entry.get("pack_artifact") or entry.get("pack_name") or "").strip().casefold()
            == legacy_pack.casefold()
        )
    ]
    if len(remaining) != len(installers):
        data["installers"] = remaining
        manifest_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        log(f"Removed obsolete IF installer relationship from {manifest_path}")

    return manifest_path


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("CINTERFORGE_UPDATE_DATA_PIPELINE") != "1":
        raise RuntimeError(
            "update_interactive_fiction.py is an internal CinterForge data producer. "
            "Run it through ./Cinter setup/build/test runtimeenv <platform>"
        )

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT_DEFAULT)
    parser.add_argument("--input-family", type=Path)
    parser.add_argument("--force", action="store_true")
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument("--prepare-only", action="store_true", help="Internal Setup: acquire web tools, not story products.")
    phases.add_argument("--produce-only", action="store_true", help="Internal Build: use prepared tools and generate story products.")
    phases.add_argument("--acceptance-only", action="store_true", help="Internal Test: run the existing Code bridge acceptance.")
    phases.add_argument("--source-candidates-only", action="store_true", help="Internal Build: prepare only Inform 7 candidates.")
    phases.add_argument("--source-acceptance-only", action="store_true", help="Internal Test: replay the selected source candidates.")
    parser.add_argument("--linux", action="store_true", help="Run the Linux-portable IFPlayer maintainer slice used for CI/sandbox acceptance.")
    parser.add_argument(
        "--codeoss-override", "--skip-codeoss",
        dest="codeoss_override",
        action="store_true",
        help="Override Code - OSS maintenance for this run: do not bootstrap, refresh, or restage Code - OSS. Off by default.",
    )
    parser.add_argument(
        "--blockbench-override", "--skip-blockbench",
        dest="blockbench_override",
        action="store_true",
        help="Override Blockbench maintenance for this run: do not bootstrap, refresh, or restage Blockbench. Off by default.",
    )
    parser.add_argument(
        "--graphviz-wasm-override", "--skip-graphviz-wasm",
        dest="graphviz_wasm_override",
        action="store_true",
        help="Override Graphviz WASM maintenance for this run: do not refresh or restage the browser Graphviz runtime. Off by default.",
    )
    parser.add_argument(
        "--zmachine-backend",
        choices=("bocfel", "javascript", "both"),
        default="javascript",
        help="Maintenance story-test backend: IFPlayer browser JavaScript runtime (default), optional legacy Bocfel diagnostic backend, or both.",
    )
    parser.add_argument(
        "--bocfel-wasm-override", "--skip-bocfel-wasm",
        dest="bocfel_wasm_override",
        action="store_true",
        help="Override Bocfel WASM maintenance for this run: do not bootstrap, refresh, or restage the browser Z-machine runtime. Off by default.",
    )
    args = parser.parse_args(argv)
    repo = args.repo_root.expanduser().resolve()

    # The maintainer is a source-checkout producer, not a native app launch.
    # Supply its explicit Builds authority before IF project discovery; Debug
    # runtime storage otherwise requires an environment value from the host.
    # Never override a storage root supplied by the caller.
    if not (os.environ.get("CINTERFORGE_INSTALL_STORAGE_ROOT") or os.environ.get("CINTERFORGE_STORAGE_ROOT")):
        from cf.io.CinterIO import cinterforgeBuildsRootPath

        maintainer_builds_root = Path(cinterforgeBuildsRootPath(repo)).resolve()
        os.environ["CINTERFORGE_STORAGE_ROOT"] = str(maintainer_builds_root)
        log(f"IF maintainer Builds authority: {maintainer_builds_root}")

    if args.source_candidates_only:
        build_source_candidates(repo)
        return 0
    if args.source_acceptance_only:
        test_source_candidates(repo)
        return 0
    os.environ["CINTERFORGE_IF_ZMACHINE_BACKEND"] = args.zmachine_backend
    log(f"Z-machine maintenance test backend: {args.zmachine_backend}")
    if not args.produce_only and not args.acceptance_only:
        if args.blockbench_override:
            # Propagate the explicit maintainer bypass to presentation generation,
            # which also calls ensure_blockbench() while staging IFPlayer HTML.
            os.environ["CINTERFORGE_SKIP_BLOCKBENCH"] = "1"
        # Blockbench is part of the IFPlayer toolchain. update-data owns refreshing
        # the official Git checkout and staging its web build under Builds/InteractiveFiction/Blockbench.
        # Maintainers may explicitly bypass that optional presentation dependency
        # for offline/core-data work; normal update-data behavior is unchanged.
        if args.blockbench_override:
            log("Blockbench override enabled (--blockbench-override); bootstrap/refresh/staging disabled for this run.")
        else:
            ensure_blockbench(repo, refresh=True, force=args.force)
        if args.codeoss_override:
            log("Code - OSS override enabled (--codeoss-override); bootstrap/refresh/staging disabled for this run.")
        else:
            ensure_codeoss(repo, refresh=True, force=args.force)
        if args.graphviz_wasm_override:
            log("Graphviz WASM override enabled (--graphviz-wasm-override); bootstrap/refresh/staging disabled for this run.")
        else:
            ensure_graphviz_wasm(repo, refresh=True, force=args.force)
        if args.zmachine_backend in {"bocfel", "both"}:
            if args.bocfel_wasm_override:
                log("Bocfel WASM override enabled (--bocfel-wasm-override); bootstrap/refresh/staging disabled for this run.")
            else:
                ensure_bocfel_wasm(repo, refresh=True, force=args.force)
        else:
            # The default gameplay backend is independent of the complete
            # Bocfel package needed by traversal and web-tool distribution.
            if not (args.blockbench_override or args.codeoss_override or args.graphviz_wasm_override or args.bocfel_wasm_override):
                ensure_bocfel_wasm(repo, acquire_missing=True)
            else:
                log("Z-machine backend is JavaScript; Bocfel package preparation explicitly skipped.")

    if not args.prepare_only and not args.produce_only:
        # Deterministic acceptance is independent of producer refresh.  It validates
        # the staged workbench/extension, authoritative Python bridge, filesystem
        # adapter, compile diagnostics, and shared IF terminal/session without a
        # browser or @vscode/test-web dependency.
        acceptance = repo / "CinterForgeServer" / "cf" / "ifserver" / "maintenance" / "tests" / "code_bridge_acceptance.py"
        codeoss_build = Path(os.environ.get("CINTERFORGE_CODEOSS_ACCEPTANCE_BUILD") or (codeoss_root(repo) / "Web"))
        test_node = ensure_codeoss_test_node(repo)
        completed = subprocess.run(
            [sys.executable, str(acceptance), "--codeoss-build", str(codeoss_build), "--node", str(test_node)],
            cwd=str(repo), text=True,
        )
        if completed.returncode != 0:
            raise RuntimeError("Code - OSS / IFPlayer deterministic bridge acceptance failed")

    if args.linux or args.acceptance_only:
        log("IF acceptance complete: deterministic Code - OSS/IFPlayer bridge contract passed.")
        return 0

    if not args.produce_only:
        # Freeze the complete consumer-only web-tool set only after every enabled
        # producer has staged its Web tree. Full product publish uploads this exact
        # generated archive; normal setup installs it without Git/Node/npm/Source.
        if not args.blockbench_override and not args.codeoss_override and not args.graphviz_wasm_override and not args.bocfel_wasm_override:
            build_tools_dir = repo / "CinterForgeServer" / "cf" / "build_cinterforge"
            if str(build_tools_dir) not in sys.path:
                sys.path.insert(0, str(build_tools_dir))
            from cf.build_cinterforge.runtime.third_party_web_tools import prepare_archives
            web_tools_dir = if_intermediates_root(repo) / "Publish" / "ThirdPartyWebTools"
            prepared = prepare_archives(repo, web_tools_dir)
            log(
                "Third-party web runtime packages staged independently: "
                + ", ".join(f"{name}={item['archive']}" for name, item in sorted(prepared.items()))
            )
    if args.prepare_only:
        ensure_codeoss_test_node(repo)  # acquire only; do not execute acceptance
        log("IF dependency preparation complete; no story compiled or analyzed.")
        return 0
    from cf.build_cinterforge.common.input_csv import family_exists
    workbook = args.input_family or (repo / "CinterForgeServer" / "cf" / "build_cinterforge" / "input" / "Interactive Fiction.csv")
    if not family_exists(workbook):
        raise RuntimeError(f"IF CSV input family missing: {workbook}")
    build(repo, workbook, args.force)

    # Project source trees never receive generated/managed assets. Build-time update-data
    # validates and records authored managed-asset references, but does not require the
    # shared R2-backed Assets library to be mirrored on this maintainer machine. Physical
    # availability is the server/Player launch Asset Sync responsibility.
    from cf.ifserver.data.project_paths import validate_asset_references
    from cf.ifserver.data.story_registry import story_specs
    log("Asset presence policy=cloudflare_authority build_requires_local_assets=no")
    for spec in story_specs():
        from cf.ifserver.data.project_paths import project_root_for_story_id
        project = project_root_for_story_id(spec.story_id)
        if project.is_dir():
            closure = validate_asset_references(repo, spec.alias, require_present=False)
            log(
                f"{spec.story_id}: project asset references={len(closure['references'])} "
                f"local_missing={len(closure['missing'])} cloudflare_authority=yes"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
