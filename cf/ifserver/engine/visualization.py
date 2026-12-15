# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Builds live Interactive Fiction visualization data, SVG/UI state, telemetry, and source-media references.
# Presentation is intentionally derived from canonical solver state and must not become an alternate source of truth.
# Frequent UI publication should remain lightweight enough that it does not stall authoritative gameplay.
# =============================================================================

"""Publish solver state as presentation-neutral JSON/SVG/glTF data and stage static browser assets without owning browser rendering logic.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member, organized_source
from cf.ifserver.data.project_paths import authored_root

from .process_launch import run_process

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any

# Purpose: Prepare the single presentation directory.
from cf.ifserver.engine.build_layout import if_browser_code_root

def _prepare_media_directories(output_dir: Path) -> None:
    """Prepare the single presentation directory.

    Canonical/session JSON remains at the story root.  Every stage-facing file
    (the graph SVG, HTML, JS, CSS and the one live glTF) is colocated in SVG/.  Old HTML/, GLTF/
    and DOT/ presentation trees are migration debris and are removed.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = output_dir / "SVG"
    stage_dir.mkdir(parents=True, exist_ok=True)

    for suffix in (".svg", ".html", ".js", ".css", ".gltf"):
        for src in list(output_dir.glob(f"*{suffix}")):
            if not src.is_file():
                continue
            dst = stage_dir / src.name
            if dst.exists():
                src.unlink()
            else:
                shutil.move(str(src), str(dst))

    legacy_frames = output_dir / "TraversalFrames"
    if legacy_frames.is_dir():
        for src in list(legacy_frames.glob("*.svg")):
            dst = stage_dir / "TraversalFrames" / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                src.unlink()
            else:
                shutil.move(str(src), str(dst))

    # Migrate any prior HTML stage files into SVG/, then remove the obsolete
    # directory.  Only current_gltf.gltf is retained from glTF presentation.
    legacy_html = output_dir / "HTML"
    if legacy_html.is_dir():
        for src in legacy_html.iterdir():
            if src.is_file() and src.suffix.casefold() in {".html", ".js", ".css"}:
                dst = stage_dir / src.name
                if not dst.exists():
                    shutil.move(str(src), str(dst))
        shutil.rmtree(legacy_html, ignore_errors=True)

    for stale_name in ("DOT", "GLTF"):
        stale = output_dir / stale_name
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
    for src in list(output_dir.glob("*.dot")):
        src.unlink(missing_ok=True)
    for stale_gltf in stage_dir.glob("*.gltf"):
        if stale_gltf.name != "current_gltf.gltf":
            stale_gltf.unlink(missing_ok=True)
    for stale_panel_svg in stage_dir.glob("ifplayer_*.svg"):
        stale_panel_svg.unlink(missing_ok=True)
    for stale_name in ("ifplayer_live.js", "ifplayer_panels.js", "current_movement.js"):
        (stage_dir / stale_name).unlink(missing_ok=True)


_CARD_OBJECT_TYPE_COLORS: dict[str, str] = {
    "character": "#e11d48",
    "plant": "#65a30d",
    "liquid": "#0891b2",
    "currency": "#d97706",
    "container": "#9333ea",
    "vehicle": "#0f766e",
    "portal": "#16a34a",
    "device": "#2563eb",
    "food": "#ea580c",
    "light": "#f59e0b",
    "readable": "#64748b",
    "tool": "#475569",
    "weapon": "#b91c1c",
    "wearable": "#c026d3",
    "treasure": "#ca8a04",
    "fixture": "#7c3aed",
    "supporter": "#4f46e5",
    "object": "#334155",
}

_CARD_AGENT_ACCENT = "#2563eb"
_CARD_ROOM_ACCENT = "#7e22ce"
_CARD_OBJECT_DEFAULT_ACCENT = "#d97706"


# Purpose: Return compact display title casing for card names without corrupting acronyms.
def _card_title_case(value: Any) -> str:
    """Return compact display title casing for card names without corrupting acronyms."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    minor = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of", "on", "or", "over", "per", "the", "to", "up", "via", "with"}
    parts = re.split(r"(\s+)", text)
    word_indexes = [i for i, part in enumerate(parts) if part and not part.isspace()]
    if not word_indexes:
        return text
    first, last = word_indexes[0], word_indexes[-1]
    out: list[str] = []
    for i, part in enumerate(parts):
        if not part or part.isspace():
            out.append(part)
            continue
        if (sum(1 for c in part if c.isupper()) >= 2) or "/" in part or "\\" in part:
            out.append(part)
            continue
        match = re.match(r"^([^A-Za-z0-9]*)(.*?)([^A-Za-z0-9]*)$", part)
        if not match:
            out.append(part)
            continue
        lead, core, trail = match.groups()
        if not core:
            out.append(part)
            continue
        low = core.casefold()
        if i not in {first, last} and low in minor:
            out.append(f"{lead}{low}{trail}")
        else:
            out.append(f"{lead}{low[:1].upper()}{low[1:]}{trail}")
    return "".join(out)


# Purpose: Handle card safe slug for this operation.
def _card_safe_slug(value: Any, *, fallback: str = "card") -> str:
    """Handle card safe slug for this stage of the Interactive Fiction pipeline."""
    text = _card_title_case(value)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    return slug[:120] or fallback


# Purpose: Handle card entity filename for this operation.
def _card_entity_filename(name: Any, entity_id: Any, *, fallback: str) -> str:
    """Handle card entity filename for this stage of the Interactive Fiction pipeline."""
    base = _card_safe_slug(name, fallback=fallback)
    suffix = _card_safe_slug(entity_id, fallback="") if str(entity_id or "").strip() else ""
    return f"{base}--{suffix}.png" if suffix else f"{base}.png"


# Purpose: Handle card object role for this operation.
def _card_object_role(value: Any) -> str:
    """Handle card object role for this stage of the Interactive Fiction pipeline."""
    role = str(value or "object").strip().casefold().replace(" ", "_") or "object"
    return role if role in _CARD_OBJECT_TYPE_COLORS else "object"


# Purpose: Return a URL usable from SVG/ifplayer.html.
def _card_media_rel(path: Path, output_dir: Path) -> str:
    """Return a URL usable from SVG/ifplayer.html."""
    return "../" + path.relative_to(output_dir).as_posix()


# Purpose: Load card font.
def _load_card_font(size: int, *, bold: bool = False):
    """Handle load card font for this stage of the Interactive Fiction pipeline."""
    try:
        from PIL import ImageFont
        candidates = (
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        for candidate in candidates:
            if Path(candidate).is_file():
                return ImageFont.truetype(candidate, size=size)
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()
    except Exception as exc:
        raise RuntimeError(f"Pillow is required for Interactive Fiction card media: {exc}") from exc


# Purpose: Write one stable square placeholder thumbnail, but never overwrite existing art.
def _write_placeholder_thumbnail(path: Path, *, title: str, fill: str, size: int = 512) -> None:
    """Write one stable square placeholder thumbnail, but never overwrite existing art."""
    if path.is_file():
        return
    try:
        from PIL import Image, ImageDraw
    except Exception as exc:
        raise RuntimeError(f"Pillow is required for Interactive Fiction thumbnails: {exc}") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (size, size), fill)
    draw = ImageDraw.Draw(image)
    font = _load_card_font(42, bold=True)
    display = _card_title_case(title) or "Unknown"
    words = display.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), trial, font=font)
        if current and (bbox[2] - bbox[0]) > size - 56:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    lines = lines[:3] or ["Unknown"]
    rgb = tuple(int(fill[i:i+2], 16) for i in (1, 3, 5)) if re.fullmatch(r"#[0-9a-fA-F]{6}", fill) else (71, 85, 105)
    header = tuple(max(0, int(c * 0.38)) for c in rgb)
    header_h = min(size, 36 + 56 * len(lines))
    draw.rectangle((0, 0, size, header_h), fill=header)
    y = 20
    for line in lines:
        draw.text((26, y), line, font=font, fill="#ffffff")
        y += 54
    # Multiple live/status writers may render the same thumbnail concurrently.
    # A fixed ``.tmp`` sibling lets one writer rename another writer's temp
    # file out from under it.  Use a unique temp file in the destination
    # directory so the final os.replace remains atomic without cross-writer
    # collisions.
    import tempfile
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        image.save(tmp, format="PNG", optimize=True)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# Purpose: Handle card room catalog for this operation.
def _card_room_catalog(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Handle card room catalog for this stage of the Interactive Fiction pipeline."""
    objective_by_room = {
        str(row.get("room_id") or ""): row
        for row in graph.get("discovery_objectives", []) or []
        if isinstance(row, dict) and str(row.get("objective_type") or "").casefold() == "room"
    }
    unsolved_by_room: dict[str, int] = {}
    for puzzle in graph.get("puzzles", []) or []:
        if not isinstance(puzzle, dict) or str(puzzle.get("status") or "").casefold() == "solved":
            continue
        rid = str(puzzle.get("location_room_id") or puzzle.get("source_room_id") or puzzle.get("room_id") or "").strip()
        if rid:
            unsolved_by_room[rid] = unsolved_by_room.get(rid, 0) + 1
    exits_by_room: dict[str, int] = {}
    for edge in graph.get("edges", []) or []:
        if not isinstance(edge, dict) or edge.get("type") not in {"structural_exit", "structural_dynamic_exit", "structural_procedural_bridge"}:
            continue
        rid = str(edge.get("from") or "").strip()
        if rid:
            exits_by_room[rid] = exits_by_room.get(rid, 0) + 1
    contents_by_room: dict[str, int] = {}
    logistics = ((graph.get("logistics") or {}).get("items") or {})
    for rec in (logistics.values() if isinstance(logistics, dict) else []):
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("location_room_id") or "").strip()
        state = str(rec.get("status") or "found").casefold()
        if rid and state not in {"inventory", "contained", "cache", "consumed", "destroyed"}:
            contents_by_room[rid] = contents_by_room.get(rid, 0) + 1
    rooms: list[dict[str, Any]] = []
    for node in graph.get("nodes", []) or []:
        if not isinstance(node, dict) or str(node.get("semantic_role") or "").casefold() != "room":
            continue
        rid = str(node.get("id") or "").strip()
        if not rid:
            continue
        objective = objective_by_room.get(rid) or {}
        status = str(objective.get("status") or ("discovered" if rid in {str(r.get("id") or "") for r in graph.get("locations", []) or [] if isinstance(r, dict)} else "undiscovered")).casefold()
        fill = ROOM_MAP_COLORS.get("visited" if status == "discovered" else "unvisited", "#64748b")
        if unsolved_by_room.get(rid):
            fill = ROOM_MAP_COLORS.get("frontier", "#2563eb")
        rooms.append({
            "id": rid,
            "name": str(objective.get("name") or node.get("name") or rid),
            "status": status,
            "fill": fill,
            "contents": int(contents_by_room.get(rid) or 0),
            "exits": int(exits_by_room.get(rid) or 0),
            "puzzles": int(unsolved_by_room.get(rid) or 0),
        })
    rooms.sort(key=lambda row: _card_title_case(row.get("name")))
    return rooms


# Purpose: Return the exact human-facing object catalog used by the World/Object UI.
def _card_object_catalog(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the exact human-facing object catalog used by the World/Object UI."""
    try:
        dashboard = _dashboard_object_catalog(graph, location_catalog=list(graph.get("locations") or []))
    except Exception:
        dashboard = []
    objectives = {
        str(row.get("object_id") or ""): row
        for row in graph.get("discovery_objectives", []) or []
        if isinstance(row, dict) and str(row.get("objective_type") or "").casefold() in {"object", "character"}
    }
    logistics = ((graph.get("logistics") or {}).get("items") or {})
    logistics_rows = list(logistics.values()) if isinstance(logistics, dict) else []
    result: list[dict[str, Any]] = []
    for row in dashboard or []:
        if not isinstance(row, dict):
            continue
        oid = str(row.get("z_object_id") or row.get("object_id") or "").strip()
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        role = _card_object_role(row.get("physical_role") or row.get("semantic_role") or "object")
        objective = objectives.get(oid) or {}
        matching = next((rec for rec in logistics_rows if isinstance(rec, dict) and str(rec.get("z_object_id") or "") == oid), None)
        if matching is None:
            matching = next((rec for rec in logistics_rows if isinstance(rec, dict) and _name_matches(str(rec.get("name") or ""), name)), None)
        status = str((matching or {}).get("status") or objective.get("status") or "known")
        known = bool((matching or {}).get("discovered", False)) or str(objective.get("status") or "").casefold() == "discovered"
        result.append({
            "id": oid or f"name:{name.casefold()}",
            "name": name,
            "role": role,
            "status": status,
            "location": str((matching or {}).get("location") or row.get("origin_room") or objective.get("location") or ""),
            "known": known,
        })
    return sorted(result, key=lambda row: (_card_object_role(row.get("role")), _card_title_case(row.get("name"))))


# Purpose: Handle thumbnail agent path for this operation.
def _thumbnail_agent_path(output_dir: Path, name: str) -> Path:
    """Handle thumbnail agent path for this stage of the Interactive Fiction pipeline."""
    return output_dir / "Thumbnails" / "Agents" / f"{_card_safe_slug(name, fallback='agent').casefold()}.png"


# Purpose: Handle thumbnail room path for this operation.
def _thumbnail_room_path(output_dir: Path, room_id: str, room_name: str) -> Path:
    """Handle thumbnail room path for this stage of the Interactive Fiction pipeline."""
    return output_dir / "Thumbnails" / "Rooms" / _card_entity_filename(room_name, room_id, fallback="room")


# Purpose: Handle thumbnail object path for this operation.
def _thumbnail_object_path(output_dir: Path, *, name: str, role: str, object_id: str = "") -> Path:
    """Handle thumbnail object path for this stage of the Interactive Fiction pipeline."""
    role = _card_object_role(role)
    return output_dir / "Thumbnails" / "Objects" / _card_title_case(role).replace(" ", "_") / _card_entity_filename(name, object_id, fallback="object")


# Purpose: Resolve the authoritative IFPlayer browser source after the server/web split.
def _ifplayer_web_root() -> Path:
    """Return the maintained web application IFPlayer tree, not the server package."""
    repo_root = Path(__file__).resolve().parents[4]
    root = if_browser_code_root(repo_root) / "IFPlayer"
    if not (root / "ifplayer.html").is_file():
        raise FileNotFoundError(f"Authoritative IFPlayer web source missing: {root}")
    return root


# Purpose: Return the checked-in thumbnail-atlas directory beside IF assets.
def _source_thumbnail_root() -> Path:
    """Return the checked-in thumbnail-atlas directory beside IF assets."""
    return _ifplayer_web_root() / "Media" / "thumbnails"


# Purpose: Handle thumbnail atlas manifest path for this operation.
def _thumbnail_atlas_manifest_path() -> Path:
    """Handle thumbnail atlas manifest path for this stage of the Interactive Fiction pipeline."""
    return _source_thumbnail_root() / "thumbnail_grid_manifest.json"


# Purpose: Hash decoded pixels so unchanged cells are never rewritten to staging.
def _thumbnail_cell_hash(image: Any) -> str:
    """Hash decoded pixels so unchanged cells are never rewritten to staging."""
    digest = hashlib.sha256()
    digest.update(str(image.mode).encode("utf-8"))
    digest.update(struct.pack(">II", int(image.width), int(image.height)))
    digest.update(image.tobytes())
    return digest.hexdigest()


# Purpose: Load thumbnail source hashes.
def _load_thumbnail_source_hashes(output_dir: Path) -> dict[str, str]:
    """Handle load thumbnail source hashes for this stage of the Interactive Fiction pipeline."""
    path = output_dir / "Thumbnails" / ".source_grid_cells.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


# Purpose: Write thumbnail source hashes.
def _write_thumbnail_source_hashes(output_dir: Path, hashes: dict[str, str]) -> None:
    """Handle write thumbnail source hashes for this stage of the Interactive Fiction pipeline."""
    path = output_dir / "Thumbnails" / ".source_grid_cells.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(path, dict(sorted(hashes.items())))


# Purpose: Handle safe thumbnail manifest relative path for this operation.
def _safe_thumbnail_manifest_relative_path(value: Any) -> Path:
    """Handle safe thumbnail manifest relative path for this stage of the Interactive Fiction pipeline."""
    text = str(value or "").strip().replace("\\", "/")
    rel = Path(text)
    if not text or rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"Invalid thumbnail atlas destination path: {value!r}")
    if not rel.parts or rel.parts[0] not in {"Agents", "Rooms", "Objects"}:
        raise ValueError(f"Thumbnail atlas destination must begin Agents/, Rooms/, or Objects/: {text}")
    if rel.suffix.casefold() != ".png":
        raise ValueError(f"Thumbnail atlas destination must be a PNG: {text}")
    return rel



_THUMBNAIL_ATLAS_PROCESSING_REVISION = "v523-rgb-128"


# Purpose: Normalize one atlas cell to the canonical 128x128 RGB runtime thumbnail.
def _prepare_thumbnail_atlas_cell(crop: Any, manifest: dict[str, Any]) -> Any:
    """Normalize one atlas cell to the canonical 128x128 RGB runtime thumbnail.

    Atlas artwork is preserved as-authored: no color keying, transparency,
    background removal, or other pixel interpretation is performed.
    """
    from PIL import Image
    processing = manifest.get("processing") if isinstance(manifest.get("processing"), dict) else {}
    target = processing.get("resize_to") if isinstance(processing.get("resize_to"), dict) else {}
    width = int(target.get("width") or 128)
    height = int(target.get("height") or 128)
    if width != height or width <= 0:
        raise RuntimeError(f"Interactive Fiction runtime thumbnail size must be positive and square: {width}x{height}")

    rgb = crop.convert("RGB")
    if rgb.size != (width, height):
        rgb = rgb.resize((width, height), Image.Resampling.LANCZOS)
    return rgb


# Purpose: Chop the checked-in atlas into runtime PNGs, writing missing cells only.
def _stage_thumbnail_atlas(output_dir: Path) -> dict[str, int]:
    """Chop the checked-in atlas into runtime PNGs, writing missing cells only.

    Source contract::

        cinter/ifplayer/media/thumbnails/thumbnail_grid.png
        cinter/ifplayer/media/thumbnails/thumbnail_grid_manifest.json

    Each manifest entry supplies ``source_thumbnail`` (the runtime-relative path
    below ``Thumbnails``) and an exact ``crop_rect``.  The atlas is read-only.
    On every startup we hash decoded pixels for each cell.  A staged PNG is
    rewritten only when that cell changed or its destination is missing.  This
    lets one atlas replace hundreds of checked-in PNG files without touching
    unchanged runtime media.
    """
    manifest_path = _thumbnail_atlas_manifest_path()
    if not manifest_path.is_file():
        return {"atlas_entries": 0, "atlas_updated": 0, "atlas_unchanged": 0}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Invalid Interactive Fiction thumbnail atlas manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError(f"Interactive Fiction thumbnail atlas manifest must be an object: {manifest_path}")
    entries = manifest.get("entries")
    if not isinstance(entries, list):
        raise RuntimeError(f"Interactive Fiction thumbnail atlas manifest has no entries array: {manifest_path}")

    grid_name = str(manifest.get("grid_image") or "thumbnail_grid.png").strip() or "thumbnail_grid.png"
    grid_rel = Path(grid_name)
    if grid_rel.is_absolute() or ".." in grid_rel.parts:
        raise RuntimeError(f"Invalid Interactive Fiction thumbnail grid path: {grid_name!r}")
    grid_path = manifest_path.parent / grid_rel
    if not grid_path.is_file():
        raise FileNotFoundError(f"Interactive Fiction thumbnail atlas image is missing: {grid_path}")

    try:
        from PIL import Image
    except Exception as exc:
        raise RuntimeError(f"Pillow is required for Interactive Fiction thumbnail atlas extraction: {exc}") from exc

    hashes = _load_thumbnail_source_hashes(output_dir)
    hashes_before = dict(hashes)
    updated = 0
    unchanged = 0
    seen: set[str] = set()
    stage_root = output_dir / "Thumbnails"

    with Image.open(grid_path) as opened:
        atlas = opened.convert("RGB")
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise RuntimeError(f"Thumbnail atlas entry {index} is not an object")
            rel = _safe_thumbnail_manifest_relative_path(entry.get("source_thumbnail"))
            key = rel.as_posix()
            if key in seen:
                raise RuntimeError(f"Duplicate thumbnail atlas destination: {key}")
            seen.add(key)

            rect = entry.get("crop_rect")
            if not isinstance(rect, dict):
                raise RuntimeError(f"Thumbnail atlas entry {index} has no crop_rect: {key}")
            try:
                x = int(rect.get("x"))
                y = int(rect.get("y"))
                width = int(rect.get("width"))
                height = int(rect.get("height"))
            except Exception as exc:
                raise RuntimeError(f"Invalid crop_rect in thumbnail atlas entry {index}: {key}") from exc
            if width <= 0 or height <= 0 or x < 0 or y < 0 or x + width > atlas.width or y + height > atlas.height:
                raise RuntimeError(
                    f"Thumbnail atlas crop is outside {atlas.width}x{atlas.height}: {key} "
                    f"x={x} y={y} width={width} height={height}"
                )
            if width != height:
                raise RuntimeError(
                    f"Interactive Fiction thumbnail atlas cells must be square so the same art can be "
                    f"used by rotated card layouts: {key} width={width} height={height}"
                )

            crop = atlas.crop((x, y, x + width, y + height))
            prepared = _prepare_thumbnail_atlas_cell(crop, manifest)
            digest = hashlib.sha256()
            digest.update(_THUMBNAIL_ATLAS_PROCESSING_REVISION.encode("utf-8"))
            digest.update(_thumbnail_cell_hash(prepared).encode("ascii"))
            cell_hash = digest.hexdigest()
            dst = stage_root / rel
            if dst.is_file():
                # Launch-time atlas extraction is strictly missing-only.
                # Existing runtime thumbnails may have been replaced or edited
                # deliberately, so startup must never overwrite them just
                # because the checked-in atlas or processing revision changed.
                unchanged += 1
                continue

            dst.parent.mkdir(parents=True, exist_ok=True)
            # Multiple presentation publishers may initialize the same atlas
            # concurrently.  A fixed temporary filename lets one publisher move
            # another publisher's file out from under it.  Give every writer a
            # process/thread-local temporary path, then publish with one atomic
            # replace so the destination is either absent or complete.
            tmp = dst.with_name(
                f".{dst.name}.{os.getpid()}.{threading.get_ident()}.atlas.tmp"
            )
            try:
                prepared.save(tmp, format="PNG", optimize=True)
                os.replace(tmp, dst)
            finally:
                tmp.unlink(missing_ok=True)
            hashes[key] = cell_hash
            updated += 1

    if hashes != hashes_before:
        _write_thumbnail_source_hashes(output_dir, hashes)
    return {"atlas_entries": len(entries), "atlas_updated": updated, "atlas_unchanged": unchanged}


# Purpose: Make the authored Player/agent portraits authoritative over atlas cells.
def _stage_authoritative_agent_portrait(output_dir: Path, name: str) -> bool:
    """Synchronize one checked-in agent portrait into the runtime thumbnail tree.

    The thumbnail atlas is useful for bulk room/object staging, but Agent identity
    artwork is explicitly authored in ``Media/agents``.  Those files are the
    authority and therefore overwrite an atlas-extracted Agent cell when the bytes
    differ.  A byte comparison avoids touching the runtime file on every heartbeat
    or presentation refresh when it is already current.
    """
    dst = _thumbnail_agent_path(output_dir, name)
    source = _ifplayer_web_root() / "Media" / "agents" / f"{name.casefold()}.png"
    if not source.is_file():
        raise FileNotFoundError(f"Interactive Fiction agent thumbnail missing for {name}: {source}")
    if dst.is_file() and source.read_bytes() == dst.read_bytes():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dst)
    return True


# Purpose: Stage the atlas, then enforce authored Agent portraits and missing fallbacks.
def _initialize_card_thumbnails(output_dir: Path, graph: dict[str, Any]) -> dict[str, int]:
    """Build the runtime thumbnail tree with explicit source authority.

    The atlas is extracted first for bulk content.  The checked-in portraits
    under ``Media/agents`` are then synchronized *over* any Agent atlas cells so
    Player, Agatha, Perot, Holmes, and Watson always use their authored identity artwork.
    Room/object placeholders remain missing-only and never overwrite real art.
    """
    atlas_counts = _stage_thumbnail_atlas(output_dir)
    created = {
        "agents": 0,
        "rooms": 0,
        "objects": 0,
        "copied": int(atlas_counts["atlas_updated"]),
        "generated": 0,
        **atlas_counts,
    }

    for name in ("Player", "Agatha", "Perot", "Holmes", "Watson"):
        if _stage_authoritative_agent_portrait(output_dir, name):
            created["agents"] += 1
            created["copied"] += 1

    for room in _card_room_catalog(graph):
        dst = _thumbnail_room_path(output_dir, str(room.get("id") or ""), str(room.get("name") or "Unknown"))
        if not dst.is_file():
            _write_placeholder_thumbnail(
                dst,
                title=str(room.get("name") or "Unknown"),
                fill=str(room.get("fill") or "#64748b"),
            )
            created["rooms"] += 1
            created["generated"] += 1

    for obj in _card_object_catalog(graph):
        role = _card_object_role(obj.get("role"))
        dst = _thumbnail_object_path(
            output_dir,
            name=str(obj.get("name") or "Object"),
            role=role,
            object_id=str(obj.get("id") or ""),
        )
        if not dst.is_file():
            _write_placeholder_thumbnail(dst, title=str(obj.get("name") or "Object"), fill=_CARD_OBJECT_TYPE_COLORS[role])
            created["objects"] += 1
            created["generated"] += 1

    return created

# Purpose: Return the guaranteed launch thumbnail for one room, creating only if missing.
def _room_card_art_png(output_dir: Path, room_card: dict[str, Any]) -> str:
    """Return the guaranteed launch thumbnail for one room, creating only if missing."""
    room_id = str(room_card.get("room_id") or "unknown").strip() or "unknown"
    room_name = str(room_card.get("name") or "Unknown").strip() or "Unknown"
    fill = str(room_card.get("fill") or "#64748b").strip() or "#64748b"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", fill):
        fill = "#64748b"
    path = _thumbnail_room_path(output_dir, room_id, room_name)
    _write_placeholder_thumbnail(path, title=room_name, fill=fill)
    return _card_media_rel(path, output_dir)


# Purpose: Handle object card art png for this operation.
def _object_card_art_png(output_dir: Path, item: dict[str, Any]) -> str:
    """Handle object card art png for this stage of the Interactive Fiction pipeline."""
    name = str(item.get("name") or "Object").strip() or "Object"
    role = _card_object_role(item.get("role") or item.get("semantic_role"))
    object_id = str(item.get("object_id") or item.get("z_object_id") or "").strip()
    path = _thumbnail_object_path(output_dir, name=name, role=role, object_id=object_id)
    _write_placeholder_thumbnail(path, title=name, fill=_CARD_OBJECT_TYPE_COLORS[role])
    return _card_media_rel(path, output_dir)


# Purpose: Handle fit pil text for this operation.
def _fit_pil_text(draw: Any, text: str, *, max_width: int, start_size: int, min_size: int, bold: bool = True):
    """Handle fit pil text for this stage of the Interactive Fiction pipeline."""
    size = start_size
    while size > min_size:
        font = _load_card_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=font)
        if bbox[2] - bbox[0] <= max_width:
            return font
        size -= 1
    return _load_card_font(min_size, bold=bold)


# Purpose: Render one 1024x645 card from the same title/three-property presentation contract as the UI.
def _render_full_card_png(
    path: Path,
    *,
    thumbnail: Path,
    title: str,
    properties: list[tuple[str, Any]],
    accent: str,
    dark: bool,
) -> None:
    """Render one 1024x645 card from the same title/three-property presentation contract as the UI."""
    try:
        from PIL import Image, ImageDraw
    except Exception as exc:
        raise RuntimeError(f"Pillow is required for Interactive Fiction card exports: {exc}") from exc
    width, height = 1024, 645
    bg = "#050505" if dark else "#ffffff"
    fg = "#ffffff" if dark else "#111111"
    title_fg = bg
    image = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(image)
    border = 12
    art_w = 300
    if thumbnail.is_file():
        with Image.open(thumbnail) as src:
            src = src.convert("RGBA")
            art_h = height - 2 * border
            scale = min(art_w / src.width, art_h / src.height)
            resized = src.resize(
                (max(1, int(round(src.width * scale))), max(1, int(round(src.height * scale)))),
                Image.Resampling.LANCZOS,
            )
            left = border + max(0, (art_w - resized.width) // 2)
            top = border + max(0, (art_h - resized.height) // 2)
            image_rgba = image.convert("RGBA")
            image_rgba.alpha_composite(resized, (left, top))
            image = image_rgba.convert("RGB")
            draw = ImageDraw.Draw(image)
    copy_x = border + art_w
    copy_right = width - border
    copy_w = copy_right - copy_x
    stroke = 8
    draw.line((copy_x, border, copy_right, border), fill=accent, width=stroke)
    draw.line((copy_right, border, copy_right, height - border), fill=accent, width=stroke)
    draw.line((copy_right, height - border, copy_x, height - border), fill=accent, width=stroke)
    title_h = 112
    draw.rectangle((copy_x, border, copy_right, border + title_h), fill=accent)
    title_text = _card_title_case(title) or "Untitled"
    title_font = _fit_pil_text(draw, title_text, max_width=copy_w - 44, start_size=54, min_size=24)
    tb = draw.textbbox((0, 0), title_text, font=title_font)
    ty = border + (title_h - (tb[3] - tb[1])) // 2 - tb[1]
    draw.text((copy_x + 22, ty), title_text, font=title_font, fill=title_fg)
    rows = list(properties[:3])
    while len(rows) < 3:
        rows.append(("", ""))
    prop_top = border + title_h
    row_h = (height - border - prop_top) / 3.0
    label_font = _load_card_font(25, bold=True)
    for index, (label, value) in enumerate(rows):
        y0 = int(prop_top + index * row_h)
        y1 = int(prop_top + (index + 1) * row_h)
        if index:
            draw.line((copy_x, y0, copy_right, y0), fill=accent, width=2)
        label_text = _card_title_case(label).upper() if label else ""
        value_text = _card_title_case(value) if value not in (None, "") else "\u2014"
        draw.text((copy_x + 24, y0 + 26), label_text, font=label_font, fill=accent)
        value_font = _fit_pil_text(draw, value_text, max_width=copy_w - 210, start_size=34, min_size=18)
        vb = draw.textbbox((0, 0), value_text, font=value_font)
        vx = copy_right - 24 - (vb[2] - vb[0])
        vy = y0 + (y1 - y0 - (vb[3] - vb[1])) // 2 - vb[1]
        draw.text((vx, vy), value_text, font=value_font, fill=fg)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    image.save(tmp, format="PNG", optimize=True)
    os.replace(tmp, path)


# Purpose: Render full card PNGs for every known Agent, Room and Object while traversal is paused.
def _generate_card_exports(
    output_dir: Path,
    graph: dict[str, Any],
    live_payload: dict[str, Any],
    *,
    dark: bool,
    cards_root: Path | None = None,
) -> dict[str, Any]:
    """Render full card PNGs for every known Agent, Room and Object while traversal is paused.

    ``output_dir`` remains the authoritative STORY tree used to resolve staged
    thumbnails.  ``cards_root`` optionally redirects only the rendered card
    products, allowing immutable timestamped export bundles without mutating the
    live thumbnail/source-media layout.
    """
    _initialize_card_thumbnails(output_dir, graph)
    counts = {"agents": 0, "rooms": 0, "objects": 0}
    live_agents = {
        str(row.get("name") or ""): row
        for row in live_payload.get("character_inventories", []) or []
        if isinstance(row, dict)
    }
    cards_root = cards_root or (output_dir / "Cards")
    for name in ("Player", "Agatha", "Perot", "Holmes", "Watson"):
        row = live_agents.get(name) or {}
        driver = row.get("driver") if isinstance(row.get("driver"), dict) else {}
        thumb = _thumbnail_agent_path(output_dir, name)
        dst = cards_root / "Agents" / f"{_card_safe_slug(name)}.png"
        _render_full_card_png(dst, thumbnail=thumb, title=name, properties=[
            ("State", driver.get("state") or "Waiting"),
            ("Mission", driver.get("mission") or "Awaiting Assignment"),
            ("Focus", driver.get("focus") or "Awaiting Useful Mission"),
        ], accent=_CARD_AGENT_ACCENT, dark=dark)
        counts["agents"] += 1
    for room in _card_room_catalog(graph):
        rid, name = str(room.get("id") or ""), str(room.get("name") or "Unknown")
        thumb = _thumbnail_room_path(output_dir, rid, name)
        dst = cards_root / "Rooms" / _card_entity_filename(name, rid, fallback="room")
        _render_full_card_png(dst, thumbnail=thumb, title=name, properties=[
            ("Contents", int(room.get("contents") or 0)),
            ("Exits", int(room.get("exits") or 0)),
            ("Puzzles", int(room.get("puzzles") or 0)),
        ], accent=_CARD_ROOM_ACCENT, dark=dark)
        counts["rooms"] += 1
    for obj in _card_object_catalog(graph):
        role = _card_object_role(obj.get("role"))
        name, oid = str(obj.get("name") or "Object"), str(obj.get("id") or "")
        thumb = _thumbnail_object_path(output_dir, name=name, role=role, object_id=oid)
        role_folder = _card_title_case(role).replace(" ", "_")
        dst = cards_root / "Objects" / role_folder / _card_entity_filename(name, oid, fallback="object")
        _render_full_card_png(dst, thumbnail=thumb, title=name, properties=[
            ("Type", _card_title_case(role)),
            ("Status", obj.get("status") or "Known"),
            ("Change", "Known" if obj.get("known") else "Undiscovered"),
        ], accent=_CARD_OBJECT_TYPE_COLORS[role], dark=dark)
        counts["objects"] += 1
    return {"counts": counts, "root": str(cards_root)}


# Purpose: Atomically publish the tiny browser heartbeat payload.
def _write_ifplayer_live_js(output_dir: Path, payload: dict[str, Any]) -> Path:
    """Publish the browser heartbeat as data, never generated JavaScript."""
    for row in payload.get("character_inventories") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if name:
            row["thumbnail"] = _card_media_rel(_thumbnail_agent_path(output_dir, name), output_dir)
        room_card = row.get("room_card")
        if isinstance(room_card, dict):
            room_card["thumbnail"] = _room_card_art_png(output_dir, room_card)
        for item in row.get("inventory_items") or []:
            if isinstance(item, dict):
                item["thumbnail"] = _object_card_art_png(output_dir, item)
    path = _typed_media_path(output_dir / "ifplayer", ".html").parent / "ifplayer_live.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(path, payload)
    return path



# Purpose: Atomically publish the tiny high-frequency player movement event feed.
def _write_current_movement_js(output_dir: Path, events: list[dict[str, Any]]) -> Path:
    """Publish high-frequency movement as JSON consumed by the static viewer."""
    path = _typed_media_path(output_dir / "ifplayer", ".html").parent / "current_movement.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(path, events[-32:])
    return path



# Purpose: Publish the viewer stylesheet beside the HTML stage artifact.
def _write_ifplayer_css(output_dir: Path) -> Path:
    """Publish the viewer stylesheet beside the HTML stage artifact."""
    source = _ifplayer_web_root() / "Style" / "ifplayer.css"
    path = _typed_media_path(output_dir / "ifplayer", ".css")
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text_atomic(path, source.read_text(encoding="utf-8"))
    return path


# Purpose: Return the already-initialized runtime Agent thumbnail directory.
def _write_agent_portraits(output_dir: Path) -> Path:
    """Return the already-initialized runtime Agent thumbnail directory.

    ``_initialize_card_thumbnails`` runs before viewer generation and synchronizes
    the four authoritative ``Media/agents`` portraits into ``Thumbnails/Agents``.
    This helper therefore only returns the already-prepared destination. Keeping
    the copy in one initialization path guarantees that atlas extraction can never
    silently replace an Agent's authored portrait later in the same startup.
    """
    stage_dir = output_dir / "Thumbnails" / "Agents"
    stage_dir.mkdir(parents=True, exist_ok=True)
    source_dir = _ifplayer_web_root() / "Media" / "agents"
    for portrait_name in ("player.png", "agatha.png", "holmes.png", "perot.png", "watson.png"):
        source = source_dir / portrait_name
        if not source.is_file():
            raise FileNotFoundError(f"Interactive Fiction Agent portrait missing: {source}")
        shutil.copy2(source, stage_dir / portrait_name)
    return stage_dir


# Purpose: Stage the six procedural-room textures beside the live IF viewer.
def _write_environment_textures(output_dir: Path) -> Path:
    """Stage the six procedural-room textures beside the live IF viewer.

    The environment is presentation-only Babylon geometry.  Keeping these
    textures outside the glTF is deliberate: the canonical map/glTF geometry
    remains untouched and the room shell can be replaced independently.
    """
    source_dir = _ifplayer_web_root() / "Media" / "environment"
    stage_dir = _typed_media_path(output_dir / "ifplayer", ".html").parent / "environment_textures"
    stage_dir.mkdir(parents=True, exist_ok=True)
    expected = ("left", "right", "front", "back", "ceiling", "floor")
    for face in expected:
        source = source_dir / f"if_environment_{face}.png"
        if not source.is_file():
            raise FileNotFoundError(f"Interactive Fiction environment texture missing: {source}")
        shutil.copy2(source, stage_dir / source.name)
    return stage_dir



# Purpose: Return the canonical SVG path for one detachable live-view panel.
def _panel_media_path(output_dir: Path, panel_name: str) -> Path:
    """Return the canonical SVG path for one detachable live-view panel."""
    return _typed_media_path(output_dir / f"ifplayer_{panel_name}", ".svg")


# Purpose: Create a solid white, independently scalable SVG panel.
def _new_panel_svg(*, width: float, height: float, title: str) -> tuple[ET.Element, float]:
    """Create a solid white, independently scalable SVG panel.

    Side panels intentionally have their own viewBox and background rather than
    sharing the graph SVG.  This lets the browser reserve an honest rectangular
    graph viewport; fitting/resetting the map can then use only the exposed map
    rectangle and never compensate for overlapping UI.
    """
    svg = ET.Element('{http://www.w3.org/2000/svg}svg', {
        'width': f'{width:.0f}', 'height': f'{height:.0f}',
        'viewBox': f'0 0 {width:.2f} {height:.2f}',
        'preserveAspectRatio': 'xMinYMin meet',
    })
    ET.SubElement(svg, '{http://www.w3.org/2000/svg}rect', {
        'x':'0','y':'0','width':str(width),'height':str(height),'fill':'#ffffff'
    })
    ET.SubElement(svg, '{http://www.w3.org/2000/svg}text', {
        'x':'28','y':'44','font-family':'Helvetica,sans-Serif','font-size':'30',
        'font-weight':'bold','fill':'#111111'
    }).text = title
    ET.SubElement(svg, '{http://www.w3.org/2000/svg}line', {
        'x1':'28','y1':'58','x2':str(width-28),'y2':'58','stroke':'#cbd5e1','stroke-width':'2'
    })
    return svg, 90.0


# Purpose: Write panel SVG.
def _write_panel_svg(path: Path, root: ET.Element) -> Path:
    """Handle write panel svg for this stage of the Interactive Fiction pipeline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ET.tostring(root, encoding='unicode', xml_declaration=False)
    _write_text_atomic(path, '<?xml version="1.0" encoding="utf-8"?>\n' + text)
    return path


# Purpose: Word-wrap presentation prose deterministically for compact SVG panels.
def _panel_wrap(value: str, max_chars: int = 58) -> list[str]:
    """Word-wrap presentation prose deterministically for compact SVG panels."""
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    if not text:
        return ['\u2014']
    words = text.split(' ')
    out: list[str] = []
    line = ''
    for word in words:
        candidate = word if not line else f'{line} {word}'
        if len(candidate) <= max_chars or not line:
            line = candidate
        else:
            out.append(line)
            line = word
    if line:
        out.append(line)
    return out or ['\u2014']


# Purpose: Publish panel 1: known carried capabilities grouped by semantic type.
def _write_ifplayer_inventory_svg(output_dir: Path, inventory_items: list[dict[str, Any]] | list[str]) -> Path:
    """Publish panel 1: known carried capabilities grouped by semantic type.

    Inventory is intentionally authored at nearly the same intrinsic-to-CSS
    scale as the Status panel so both side columns have comparable readable
    typography.  The object legend is anchored to the bottom of the SVG rather
    than following the final inventory row; this keeps the column visually
    stable as carried capabilities grow and shrink.
    """
    role_order = ['character','plant','liquid','currency','container','vehicle','portal','food','light','tool','weapon','wearable','treasure','fixture','supporter','object']
    groups: dict[str, list[dict[str, str]]] = {}
    seen: set[str] = set()
    for raw in inventory_items or []:
        if isinstance(raw, dict):
            name = _normalized_object_name(str(raw.get('name') or ''))
            role = str(raw.get('role') or 'object')
            state = str(raw.get('state') or 'known')
        else:
            name = _normalized_object_name(str(raw or ''))
            role, state = 'object', 'known'
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        role = {'fluid':'liquid','portal_candidate':'portal','edible':'food'}.get(role, role)
        if role not in role_order:
            role = 'object'
        groups.setdefault(role, []).append({'name':name,'state':state})

    shown_roles = [r for r in role_order if r in groups] or ['object']
    width = 450.0
    minimum_height = 1000.0
    root, y = _new_panel_svg(width=width, height=minimum_height, title='Inventory')
    right = width - 20.0

    for role in shown_roles:
        rows = groups.get(role, [])
        if not rows:
            continue
        color = object_type_color(role)
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'22','font-weight':'bold','fill':color}).text=OBJECT_TYPE_LABELS.get(role, role.title())
        ET.SubElement(root,'{http://www.w3.org/2000/svg}line',{'x1':'20','y1':str(y+7),'x2':str(right),'y2':str(y+7),'stroke':color,'stroke-width':'1.5','opacity':'.45'})
        y += 24
        rows.sort(key=lambda row: (0 if row['state']=='current' else 1, row['name'].casefold()))
        for row in rows:
            current = row['state'] == 'current'
            ET.SubElement(root,'{http://www.w3.org/2000/svg}circle',{'cx':'29','cy':str(y-7),'r':'6','fill':color if current else '#ffffff','stroke':color,'stroke-width':'2'})
            ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'44','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'23','font-weight':'bold' if current else 'normal','fill':color}).text=row['name']
            ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':str(right),'y':str(y),'text-anchor':'end','font-family':'Helvetica,sans-Serif','font-size':'15','fill':color}).text='current' if current else 'saved'
            y += 23
        y += 4

    # Use exactly the same legend typography/spacing as the Room Types legend.
    legend_row = 24.0
    legend_height = 40.0 + legend_row * len(shown_roles)
    final_height = max(minimum_height, y + 24.0 + legend_height)
    root.set('height', f'{final_height:.0f}')
    root.set('viewBox', f'0 0 {width:.2f} {final_height:.2f}')
    if len(root):
        root[0].set('height', str(final_height))
    legend_y = final_height - legend_height
    ET.SubElement(root,'{http://www.w3.org/2000/svg}line',{'x1':'20','y1':str(legend_y),'x2':str(right),'y2':str(legend_y),'stroke':'#cbd5e1','stroke-width':'2'})
    legend_y += 26
    ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(legend_y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#1677ff'}).text='OBJECT TYPES'
    legend_y += 24
    for role in shown_roles:
        color = object_type_color(role)
        ET.SubElement(root,'{http://www.w3.org/2000/svg}rect',{'x':'25','y':str(legend_y-16),'width':'16','height':'16','rx':'3','fill':color})
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'53','y':str(legend_y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':color}).text=OBJECT_TYPE_LABELS.get(role, role.title())
        legend_y += legend_row
    return _write_panel_svg(_panel_media_path(output_dir,'inventory'), root)

# Purpose: Publish panel 0: readable one-column current-room status.
def _write_ifplayer_status_svg(
    output_dir: Path,
    status: dict[str, Any],
    *,
    command: str = '',
    response: str = '',
    current_location: str = '',
    current_room_role: str = 'ordinary',
    current_room_flags: list[str] | None = None,
    room_contents: list[str] | None = None,
    known_exits: list[str] | None = None,
    known_puzzles: list[str] | None = None,
) -> Path:
    """Publish panel 0: readable one-column current-room status.

    The panel is authored to the aspect ratio of the right World column,
    which prevents object-fit scaling from shrinking text into unreadability.
    The Room Types legend is bottom-anchored and deliberately uses the same
    font sizes, swatches, and row spacing as Inventory's Object Types legend.
    """
    role_order = ['edge','frontier','visited','unvisited','completed','maze','orphaned']
    role_labels = {'edge':'Blocked puzzle boundary','frontier':'Puzzle / discovery frontier','visited':'Visited','unvisited':'Unvisited','completed':'Completed','maze':'Maze outline','orphaned':'Orphaned outline'}
    metrics = [
        ('Current Location', current_location or status.get('current_location') or 'Unknown'),
        ('Map State', ('Blocked puzzle boundary' if current_room_role == 'edge' else ('Puzzle / discovery frontier' if current_room_role == 'progression' else ('Completed' if current_room_role == 'completed' else 'Visited')))),
        ('Room Flags', ', '.join(current_room_flags or []) or '\u2014'),
        ('Attempted actions', status.get('attempted_actions', 0)),
        ('Traversal states', status.get('state_count', 0)),
        ('Transitions', status.get('transition_count', 0)),
        ('Traversed rooms', status.get('traversed_rooms', '0 / 0')),
        ('Frontier', status.get('frontier', 0)),
        ('Fallback', status.get('fallback', 0)),
        ('Attempts since new room', status.get('attempts_since_room', 0)),
        ('Max depth', status.get('max_depth', 0)),
    ]
    room_sections = [
        ('Current Room Contents', list(room_contents or [])),
        ('Current Room Known Exits', list(known_exits or [])),
        ('Current Room Known Puzzles', list(known_puzzles or [])),
    ]
    # Right-column authoring width is intentionally much narrower than v230's
    # 1120-unit canvas.  At the browser's ~390px column width this keeps text
    # around normal UI size instead of scaling it to 6-8px.
    width = 650.0
    minimum_height = 860.0
    command_lines = _panel_wrap(command, 48)[:4]
    response_lines = _panel_wrap(response, 52)[:28]
    root, y = _new_panel_svg(width=width, height=minimum_height, title='Status')
    right = width - 20.0
    stagnation = str(status.get('stagnation') or 'normal').lower()
    exploration = str(status.get('exploration_status') or 'running').upper()
    color = '#b91c1c' if stagnation == 'critical' else ('#b45309' if stagnation == 'directed' else '#138a36')
    ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'24','font-weight':'bold','fill':color}).text=f'{exploration} / {stagnation.upper()} STAGNATION'
    y += 31
    for label, value in metrics:
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#475569'}).text=f'{label}:'
        value_color = (ROOM_MAP_COLORS.get('edge') if current_room_role == 'edge' else ROOM_MAP_COLORS.get('frontier') if current_room_role == 'progression' else ROOM_MAP_COLORS.get('completed') if current_room_role == 'completed' else ROOM_MAP_COLORS.get('visited')) if label == 'Map State' else '#111111'
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':str(right),'y':str(y),'text-anchor':'end','font-family':'Helvetica,sans-Serif','font-size':'22','font-weight':'bold','fill':value_color}).text=str(value)
        y += 23
    for section_title, values in room_sections:
        y += 4
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#1677ff'}).text=section_title.upper()
        y += 21
        values = values or ['\u2014 none known \u2014']
        for value in values[:16]:
            for line in _panel_wrap(value, 50)[:3]:
                ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'38','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','fill':'#334155'}).text=f'\u2022 {line}'
                y += 19
    y += 6
    ET.SubElement(root,'{http://www.w3.org/2000/svg}line',{'x1':'20','y1':str(y),'x2':str(right),'y2':str(y),'stroke':'#cbd5e1','stroke-width':'2'})
    y += 22
    ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#475569'}).text='LAST COMMAND'
    y += 21
    for line in command_lines:
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'38','y':str(y),'font-family':'Menlo,monospace','font-size':'20','fill':'#111111'}).text=line
        y += 19
    y += 4
    ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#475569'}).text='LAST RESPONSE'
    y += 21
    for line in response_lines:
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'38','y':str(y),'font-family':'Helvetica,sans-Serif','font-size':'20','fill':'#111111'}).text=line
        y += 19

    legend_row = 24.0
    legend_height = 40.0 + legend_row * len(role_order)
    final_height = max(minimum_height, y + 26.0 + legend_height)
    root.set('height', f'{final_height:.0f}')
    root.set('viewBox', f'0 0 {width:.2f} {final_height:.2f}')
    if len(root):
        root[0].set('height', str(final_height))
    legend_y = final_height - legend_height
    ET.SubElement(root,'{http://www.w3.org/2000/svg}line',{'x1':'20','y1':str(legend_y),'x2':str(right),'y2':str(legend_y),'stroke':'#cbd5e1','stroke-width':'2'})
    legend_y += 26
    ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'20','y':str(legend_y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':'#1677ff'}).text='MAP STATE / FLAGS'
    legend_y += 24
    for role in role_order:
        role_color = ROOM_MAP_COLORS.get(role, ROOM_MAP_COLORS.get('visited','#7e22ce'))
        ET.SubElement(root,'{http://www.w3.org/2000/svg}rect',{'x':'25','y':str(legend_y-16),'width':'16','height':'16','rx':'3','fill':role_color})
        ET.SubElement(root,'{http://www.w3.org/2000/svg}text',{'x':'53','y':str(legend_y),'font-family':'Helvetica,sans-Serif','font-size':'20','font-weight':'bold','fill':role_color}).text=role_labels[role]
        legend_y += legend_row
    return _write_panel_svg(_panel_media_path(output_dir,'status'), root)

# Purpose: Stable filename-safe key used by property subtype SVGs.
def _panel_slug(value: str) -> str:
    """Stable filename-safe key used by property subtype SVGs."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")
    return slug or "other"


# Purpose: Choose enough columns to keep a subtype sheet close to panel aspect.
def _adaptive_panel_columns(
    rows: list[dict[str, Any]],
    *,
    monospace: bool = False,
    target_rows: int = 30,
    max_columns: int = 10,
) -> tuple[int, int]:
    """Choose enough columns to keep a subtype sheet close to panel aspect.

    The World viewport is much wider relative to its usable height than a
    traditional ledger.  Earlier renderers capped themselves at three columns,
    which meant large Object and Grammar categories simply made an extremely
    tall SVG.  Browser ``object-fit: contain`` then shrank the entire document
    until the text was unreadable.

    This routine instead estimates *displayed* row units (including wrapping)
    for each candidate column count and keeps increasing the count until the
    busiest column is roughly ``target_rows`` lines high.  The returned wrap
    width is the one used by the renderer, keeping estimation and rendering in
    lock-step.  A generous ten-column safety ceiling prevents malformed data
    from creating an unbounded SVG while still allowing very large grammar
    groups to remain panel-shaped.
    """
    if not rows:
        return 1, 54

    width = 650.0
    margin = 20.0
    gutter = 18.0
    char_unit = 10.8 if monospace else 10.0

    # Purpose: Handle wrap capacity for this operation.
    def wrap_capacity(columns: int) -> int:
        """Handle wrap capacity for this stage of the Interactive Fiction pipeline."""
        col_width = (width - margin * 2.0 - gutter * (columns - 1)) / columns
        return max(4, int(col_width / char_unit))

    # Purpose: Handle row units for this operation.
    def row_units(row: dict[str, Any], chars: int) -> int:
        """Handle row units for this stage of the Interactive Fiction pipeline."""
        primary = _panel_wrap(str(row.get('primary') or ''), chars) or ['']
        secondary = _panel_wrap(str(row.get('secondary') or ''), max(4, chars - 3)) if row.get('secondary') else []
        # State is rendered as its own line.  Count all visible lines rather
        # than merely item count so long grammar/object labels cannot secretly
        # recreate the old tall-panel problem.
        return max(1, min(3, len(primary))) + min(2, len(secondary)) + (1 if row.get('state') else 0)

    minimum = max(1, math.ceil(len(rows) / max(1, target_rows)))
    for columns in range(minimum, max_columns + 1):
        chars = wrap_capacity(columns)
        units = [row_units(row, chars) for row in rows]
        # Greedy balancing approximates the final packing and is more accurate
        # than ceil(total/columns) for a mixture of short and wrapped rows.
        loads = [0] * columns
        for unit in sorted(units, reverse=True):
            idx = min(range(columns), key=lambda i: loads[i])
            loads[idx] += unit
        if max(loads or [0]) <= target_rows:
            return columns, chars
    return max_columns, wrap_capacity(max_columns)


# Purpose: Render one subtype sheet in the same aspect family as World.
def _write_subtype_list_svg(
    path: Path,
    *,
    title: str,
    rows: list[dict[str, Any]],
    color: str,
    empty_text: str = "\u2014 none \u2014",
    monospace: bool = False,
) -> Path:
    """Render one subtype sheet in the same aspect family as World.

    All subtype panels use this single renderer.  The canvas remains 650x820,
    close to the browser World viewport, while columns are added as needed
    to keep list height near 30 displayed rows.  This prevents ``contain`` from
    shrinking a tall SVG into microscopic text and makes Rooms, Objects,
    Grammar, Solved, and Unsolved behave consistently.
    """
    source_rows = list(rows) if rows else [{"primary": empty_text}]
    columns, wrap_chars = _adaptive_panel_columns(source_rows, monospace=monospace)
    width = 650.0
    height = 820.0
    margin = 20.0
    gutter = 18.0
    col_width = (width - margin * 2.0 - gutter * (columns - 1)) / columns

    packed: list[tuple[dict[str, Any], list[str], list[str], int]] = []
    for row in source_rows:
        primary = (_panel_wrap(str(row.get("primary") or ""), wrap_chars) or [""])[:3]
        secondary = (_panel_wrap(str(row.get("secondary") or ""), max(4, wrap_chars - 3)) if row.get("secondary") else [])[:2]
        units = max(1, len(primary)) + len(secondary) + (1 if row.get('state') else 0)
        packed.append((row, primary, secondary, units))

    # Pack contiguous source ranges so alphabetical/semantic ordering remains
    # readable down each column.  A visual-unit target keeps the columns close
    # in height without the confusing round-robin ordering used by an ordinary
    # load balancer.
    chunks: list[list[tuple[int, dict[str, Any], list[str], list[str], int]]] = [[] for _ in range(columns)]
    total_units = sum(item[3] for item in packed)
    target_units = max(1, math.ceil(total_units / columns))
    loads = [0] * columns
    ci = 0
    for index, (row, primary, secondary, units) in enumerate(packed):
        items_left = len(packed) - index
        cols_left = columns - ci
        if ci < columns - 1 and chunks[ci] and loads[ci] + units > target_units and items_left >= cols_left:
            ci += 1
        chunks[ci].append((index, row, primary, secondary, units))
        loads[ci] += units

    header_h = 58.0
    usable_h = height - header_h - 24.0
    max_units = max(loads or [1])
    # Keep typography readable but fit the worst column into the fixed canvas.
    # 24 SVG units maps to approximately the same visual size as the current
    # status sheet in the browser at normal window dimensions.
    unit_h = min(25.0, usable_h / max(1, max_units))
    primary_font = max(13.0, min(21.0, unit_h * 0.82))
    secondary_font = max(11.0, primary_font * 0.76)
    state_font = max(10.0, primary_font * 0.70)
    bullet_r = max(3.0, min(6.0, primary_font * 0.28))

    root, _ = _new_panel_svg(width=width, height=height, title=title)

    defs = ET.SubElement(root, '{http://www.w3.org/2000/svg}defs')
    column_groups: list[ET.Element] = []
    for clip_i in range(columns):
        clip_x = margin + clip_i * (col_width + gutter)
        clip = ET.SubElement(defs, '{http://www.w3.org/2000/svg}clipPath', {'id': f'panel-col-clip-{clip_i}'})
        ET.SubElement(clip, '{http://www.w3.org/2000/svg}rect', {
            'x': f'{clip_x:.1f}', 'y': f'{header_h:.1f}',
            'width': f'{col_width:.1f}', 'height': f'{height - header_h:.1f}',
        })
        column_groups.append(ET.SubElement(root, '{http://www.w3.org/2000/svg}g', {
            'clip-path': f'url(#panel-col-clip-{clip_i})'
        }))

    for ci, chunk in enumerate(chunks):
        x = margin + ci * (col_width + gutter)
        y = header_h + primary_font
        draw_root = column_groups[ci]
        for _, row, primary_lines, secondary_lines, _ in chunk:
            state = str(row.get("state") or "")
            ET.SubElement(draw_root, '{http://www.w3.org/2000/svg}circle', {
                'cx': f'{x + bullet_r:.1f}', 'cy': f'{y - primary_font * 0.30:.1f}', 'r': f'{bullet_r:.1f}',
                'fill': color if state not in {'unvisited','not_found'} else '#ffffff',
                'stroke': color, 'stroke-width': '1.6',
            })
            ty = y
            for li, line in enumerate(primary_lines):
                ET.SubElement(draw_root, '{http://www.w3.org/2000/svg}text', {
                    'x': f'{x + bullet_r * 2 + 6:.1f}', 'y': f'{ty:.1f}',
                    'font-family': 'Menlo,monospace' if monospace else 'Helvetica,sans-Serif',
                    'font-size': f'{primary_font:.1f}',
                    'font-weight': 'bold' if li == 0 else 'normal', 'fill': color,
                }).text = line
                ty += unit_h
            for line in secondary_lines:
                ET.SubElement(draw_root, '{http://www.w3.org/2000/svg}text', {
                    'x': f'{x + bullet_r * 2 + 6:.1f}', 'y': f'{ty:.1f}',
                    'font-family': 'Helvetica,sans-Serif', 'font-size': f'{secondary_font:.1f}', 'fill': '#475569',
                }).text = line
                ty += unit_h
            if state:
                ET.SubElement(draw_root, '{http://www.w3.org/2000/svg}text', {
                    'x': f'{x + bullet_r * 2 + 6:.1f}', 'y': f'{ty:.1f}',
                    'font-family': 'Helvetica,sans-Serif', 'font-size': f'{state_font:.1f}', 'font-weight': 'bold', 'fill': color,
                }).text = state
                ty += unit_h
            y = ty + max(3.0, unit_h * 0.24)
    return _write_panel_svg(path, root)


# Purpose: Handle room panel groups for this operation.
def _room_panel_groups(graph: dict[str, Any], session: dict[str, Any] | None) -> tuple[list[str], dict[str, str], dict[str, list[dict[str, Any]]]]:
    """Handle room panel groups for this stage of the Interactive Fiction pipeline."""
    semantic_full = semantic_graph_view(graph, player_view=False)
    semantic_live = semantic_graph_view(graph, session=session, player_view=True) if session else {'nodes': [], 'edges': [], 'current_room': None}
    rows = _location_catalog(graph, session=session, semantic_full=semantic_full, semantic_live=semantic_live)
    observed = {str(n.get('id') or '') for n in semantic_live.get('nodes', []) if n.get('type') == 'room'}
    roles = classify_room_roles(graph, observed=observed)
    order = ['portal', 'edge', 'frontier', 'maze', 'orphaned', 'completed', 'visited', 'unvisited']
    labels = {
        'portal': 'Portal', 'edge': 'Blocked puzzle boundary', 'frontier': 'Puzzle / discovery frontier', 'maze': 'Maze',
        'orphaned': 'Orphaned', 'completed': 'Completed', 'visited': 'Visited', 'unvisited': 'Unvisited',
    }
    grouped: dict[str, list[dict[str, Any]]] = {r: [] for r in order}
    for row in rows:
        rid = str(row.get('id') or row.get('room_id') or '')
        info = roles.get(rid) or {}
        state = str(row.get('status') or 'unvisited')
        role = str(info.get('role') or 'ordinary')
        flags = []
        if bool(info.get('maze_like')) or role == 'maze':
            flags.append('Maze')
        if bool(info.get('orphaned_flag')) or role == 'orphaned':
            flags.append('Orphaned')
        if bool(info.get('portal_room')):
            flags.append('Portal')
        if 'Orphaned' in flags:
            display = 'orphaned'
        elif 'Portal' in flags:
            display = 'portal'
        elif 'Maze' in flags:
            # Maze/canyon is first-class geography. Keep these rooms together
            # in the Maze sub-tab even when their current scheduler role is an
            # unexplored edge or semantic frontier.
            display = 'maze'
        elif role == 'edge':
            display = 'edge'
        elif role == 'progression':
            display = 'frontier'
        elif role == 'completed':
            display = 'completed'
        else:
            display = 'unvisited' if state == 'unvisited' else 'visited'
        row = dict(row)
        row['_map_flags'] = flags
        grouped.setdefault(display, []).append(row)
    return order, labels, grouped


# Purpose: Publish Rooms as one SVG per traversal/geography subtype.
def _write_ifplayer_rooms_svg(graph: dict[str, Any], session: dict[str, Any] | None, output_dir: Path) -> tuple[Path, list[dict[str, str]]]:
    """Publish Rooms as one SVG per traversal/geography subtype.

    ``ifplayer_rooms.svg`` remains as a compatibility alias containing the
    first visible subtype, while the viewer uses the per-subtype files.
    """
    order, labels, grouped = _room_panel_groups(graph, session)
    state_priority = {'current': 0, 'discovered': 1, 'unvisited': 9}
    panels: list[dict[str, str]] = []
    first_path: Path | None = None
    for display in order:
        section = grouped.get(display) or []
        if not section:
            continue
        section.sort(key=lambda row: (state_priority.get(str(row.get('status') or 'unvisited'), 7), str(row.get('name') or '').casefold()))
        panel_rows = []
        for row in section:
            flags = row.get('_map_flags') or []
            internal_label = str(row.get('internal_label') or '').strip()
            secondary = f"ID: {row.get('id') or row.get('room_id') or '?'}"
            if internal_label:
                secondary = f"{internal_label} \u00b7 {secondary}"
            if flags:
                secondary += f" \u00b7 {', '.join(flags)}"
            panel_rows.append({'primary': str(row.get('name') or 'Unknown'), 'secondary': secondary, 'state': str(row.get('status') or '')})
        key = _panel_slug(display)
        path = output_dir / 'SVG' / f'ifplayer_rooms_{key}.svg'
        _write_subtype_list_svg(path, title=f"Rooms \u00b7 {labels[display]}", rows=panel_rows, color=ROOM_MAP_COLORS.get(display, ROOM_MAP_COLORS['visited']))
        panels.append({'key': key, 'label': labels[display], 'file': f'{path.name}'})
        if first_path is None:
            first_path = path
    if first_path is None:
        first_path = output_dir / 'SVG' / 'ifplayer_rooms_empty.svg'
        _write_subtype_list_svg(first_path, title='Rooms', rows=[], color=ROOM_MAP_COLORS['visited'])
        panels.append({'key': 'empty', 'label': 'Rooms', 'file': f'{first_path.name}'})
    compat = _panel_media_path(output_dir, 'rooms')
    compat.write_bytes(first_path.read_bytes())
    return compat, panels


# Purpose: Handle object panel groups for this operation.
def _object_panel_groups(graph: dict[str, Any]) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    """Handle object panel groups for this stage of the Interactive Fiction pipeline."""
    _coalesce_item_ledger(graph)
    catalog = _dashboard_object_catalog(graph)
    logistics = _ensure_logistics(graph)
    by_z = {str(r.get('z_object_id') or ''): r for r in logistics.get('items', {}).values() if str(r.get('z_object_id') or '')}
    authored_object_data = ((graph.get('world_data') or {}).get('objects') or {})
    authored_category_order = [str(row.get('id') or '') for row in authored_object_data.get('categories', []) or [] if isinstance(row, dict) and str(row.get('id') or '')]
    role_order = authored_category_order or ['character', 'plant', 'liquid', 'currency', 'container', 'vehicle', 'portal', 'device', 'food', 'light', 'readable', 'tool', 'weapon', 'wearable', 'treasure', 'fixture', 'supporter', 'object']
    alias = {'fluid': 'liquid', 'portal_candidate': 'portal', 'edible': 'food'}
    groups = {r: [] for r in role_order}
    seen: set[str] = set()
    for item in catalog:
        name = _normalized_object_name(str(item.get('name') or ''))
        if not name:
            continue
        zid = str(item.get('z_object_id') or '').strip()
        identity = zid or f"runtime:{name.casefold()}:{str(item.get('origin_room') or '').casefold()}"
        if identity in seen:
            continue
        seen.add(identity)
        rec = by_z.get(zid)
        state = _catalog_object_state(graph, item)
        authored_objects = (((graph.get('world_data') or {}).get('objects') or {}).get('records') or {})
        authored = authored_objects.get(zid) if zid else None
        authored_role = str((authored or {}).get('category') or '') if isinstance(authored, dict) else ''
        primary = alias.get(authored_role or str((rec or {}).get('semantic_role') or item.get('semantic_role') or 'object'), 'object')
        tags = {
            alias.get(str(tag), str(tag))
            for tag in [*((rec or {}).get('semantic_tags', []) or []), *(item.get('semantic_tags', []) or [])]
            if str(tag)
        }
        roles = [primary] + [role for role in role_order if role in tags and role != primary]
        if primary not in groups:
            roles[0] = 'object'
        for role in dict.fromkeys(roles):
            if role not in groups:
                continue
            groups[role].append({
                'id': zid,
                'z_object_id': zid,
                'name': name,
                'status': str(state.get('status') or 'not_found'),
                'location': str(state.get('location') or ''),
            })
    return role_order, groups


# Purpose: Publish Objects as one SVG for every non-empty semantic subtype.
def _write_ifplayer_objects_svg(graph: dict[str, Any], output_dir: Path) -> tuple[Path, list[dict[str, str]]]:
    """Publish Objects as one SVG for every non-empty semantic subtype."""
    role_order, groups = _object_panel_groups(graph)
    priority = {'inventory': 0, 'contained': 1, 'found': 2, 'cache': 3, 'consumed': 4, 'destroyed': 5, 'not_found': 9}
    panels: list[dict[str, str]] = []
    first_path: Path | None = None
    for role in role_order:
        rows = groups.get(role) or []
        if not rows:
            continue
        rows.sort(key=lambda row: (priority.get(row['status'], 7), row['name'].casefold()))
        panel_rows = []
        for row in rows:
            secondary = row['location'] if row['location'] else ''
            panel_rows.append({'primary': row['name'], 'secondary': secondary, 'state': row['status']})
        key = _panel_slug(role)
        path = output_dir / 'SVG' / f'ifplayer_objects_{key}.svg'
        _write_subtype_list_svg(path, title=f"Objects \u00b7 {OBJECT_TYPE_LABELS.get(role, role.title())}", rows=panel_rows, color=object_type_color(role))
        panels.append({'key': key, 'label': OBJECT_TYPE_LABELS.get(role, role.title()), 'file': f'{path.name}'})
        if first_path is None:
            first_path = path
    if first_path is None:
        first_path = output_dir / 'SVG' / 'ifplayer_objects_empty.svg'
        _write_subtype_list_svg(first_path, title='Objects', rows=[], color=object_type_color('object'))
        panels.append({'key': 'empty', 'label': 'Objects', 'file': f'{first_path.name}'})
    compat = _panel_media_path(output_dir, 'objects')
    compat.write_bytes(first_path.read_bytes())
    return compat, panels


# Purpose: Handle puzzle panel groups for this operation.
def _puzzle_panel_groups(graph: dict[str, Any], *, solved: bool) -> dict[str, list[dict[str, Any]]]:
    """Handle puzzle panel groups for this stage of the Interactive Fiction pipeline."""
    key = 'solved_puzzles' if solved else 'unsolved_puzzles'
    groups = {group_key: [] for group_key, _ in PUZZLE_DISPLAY_GROUPS}
    for raw in graph.get(key, []) or []:
        if not isinstance(raw, dict):
            continue
        row = _decorate_puzzle(raw)
        category = str(row.get('category') or 'other')
        if category not in groups:
            category = 'other'
        groups[category].append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: (
            0 if row.get('pathfinder_relevant') else 1,
            str(row.get('location') or '').casefold(),
            str(row.get('name') or '').casefold(),
        ))
    return groups


# Purpose: Publish categorized puzzle SVGs plus a compatibility first panel.
def _write_ifplayer_puzzles_svg(graph: dict[str, Any], output_dir: Path, *, solved: bool) -> tuple[Path, list[dict[str, str]]]:
    """Publish categorized puzzle SVGs plus a compatibility first panel."""
    groups = _puzzle_panel_groups(graph, solved=solved)
    panels: list[dict[str, str]] = []
    first_path: Path | None = None
    base = 'solved' if solved else 'unsolved'
    for category, label in PUZZLE_DISPLAY_GROUPS:
        rows = groups.get(category) or []
        if not rows:
            continue
        panel_rows: list[dict[str, str]] = []
        for row in rows:
            state = 'pathfinder' if row.get('pathfinder_relevant') else 'diagnostic'
            detail_parts = [str(row.get('kind') or 'puzzle')]
            if row.get('blocks'):
                detail_parts.append(f"blocks: {row.get('blocks')}")
            for constraint in [c for c in row.get('constraints', []) or [] if isinstance(c, dict)][:4]:
                blockers = [str(v) for v in constraint.get('blockers', []) or [] if str(v).strip()]
                action = str(constraint.get('action') or '').strip()
                if blockers:
                    detail_parts.append('blocked by ' + ' / '.join(blockers) + (f' via {action}' if action else ''))
            if int(row.get('attempts') or 0):
                detail_parts.append(f"tried {int(row.get('attempts') or 0)}")
            if solved and int(row.get('evidence_count') or 0) > 1:
                detail_parts.append(f"{int(row.get('evidence_count') or 0)} evidence records")
            panel_rows.append({
                'primary': str(row.get('name') or row.get('kind') or 'Puzzle'),
                'secondary': ' \u00b7 '.join(detail_parts),
                'state': state,
            })
        path = output_dir / 'SVG' / f'ifplayer_{base}_puzzles_{_panel_slug(category)}.svg'
        color = '#138a36' if solved else ('#b45309' if any(r.get('pathfinder_relevant') for r in rows) else '#64748b')
        _write_subtype_list_svg(path, title=f"{'Solved' if solved else 'Unsolved'} \u00b7 {label}", rows=panel_rows, color=color)
        panels.append({'key': category, 'label': label, 'file': f'{path.name}'})
        if first_path is None:
            first_path = path
    if first_path is None:
        first_path = output_dir / 'SVG' / f'ifplayer_{base}_puzzles_empty.svg'
        _write_subtype_list_svg(first_path, title='Solved' if solved else 'Unsolved', rows=[], color='#64748b', empty_text='\u2014 none \u2014')
        panels.append({'key': 'empty', 'label': 'None', 'file': f'{first_path.name}'})
    compat = _panel_media_path(output_dir, f'{base}_puzzles')
    compat.write_bytes(first_path.read_bytes())
    return compat, panels


_GRAMMAR_DISPLAY_GROUPS = [
    ('movement', 'Movement'),
    ('inventory', 'Inventory / Carry'),
    ('placement', 'Placement / Containment'),
    ('mechanical', 'Mechanical / World'),
    ('characters', 'Characters / Conversation'),
    ('combat', 'Combat'),
    ('resources', 'Food / Fluid / Light'),
    ('perception', 'Perception / Information'),
    ('meta', 'Game / Meta'),
    ('other', 'Other'),
]


# Purpose: Classify recovered grammar for display without changing parser semantics.
def _grammar_display_group(verb: str, form: str) -> str:
    """Classify recovered grammar for display without changing parser semantics."""
    head = str(verb or '').casefold().split('/', 1)[0].strip()
    form_words = set(re.findall(r"[a-z]+", str(form or '').casefold()))
    if head in GRAMMAR_MOVEMENT_VERBS:
        return 'movement'
    if head in GRAMMAR_INVENTORY_VERBS:
        return 'inventory'
    if head in GRAMMAR_PLACEMENT_VERBS or (head in GRAMMAR_PLACEMENT_MOVEMENT_VERBS and form_words.intersection(GRAMMAR_PLACEMENT_PREPOSITIONS)):
        return 'placement'
    if head in GRAMMAR_MECHANICAL_VERBS:
        return 'mechanical'
    if head in GRAMMAR_CHARACTER_VERBS:
        return 'characters'
    if head in GRAMMAR_COMBAT_VERBS:
        return 'combat'
    if head in GRAMMAR_RESOURCE_VERBS:
        return 'resources'
    if head in GRAMMAR_PERCEPTION_VERBS:
        return 'perception'
    if head in GRAMMAR_META_VERBS:
        return 'meta'
    return 'other'

# Purpose: Handle grammar panel groups for this operation.
def _grammar_panel_groups(graph: dict[str, Any]) -> dict[str, list[str]]:
    """Handle grammar panel groups for this stage of the Interactive Fiction pipeline."""
    groups = {key: [] for key, _ in _GRAMMAR_DISPLAY_GROUPS}
    grammar_node = next((n for n in graph.get('nodes', []) if n.get('type') == 'parser_grammar'), None)
    if not grammar_node:
        return groups
    for rec in grammar_node.get('verbs', []):
        aliases = [str(v) for v in rec.get('aliases', []) if str(v).strip()]
        if not aliases:
            continue
        verb = '/'.join(aliases[:4])
        forms = []
        for line in rec.get('lines', []):
            for form in line.get('forms', []):
                form = str(form or '').strip()
                if form and form not in forms:
                    forms.append(form)
        if forms:
            for form in forms:
                row = f'{verb} {form}'.strip()
                authored_records = ((((graph.get('world_data') or {}).get('grammar') or {}).get('records') or {}))
                authored_by_name = {str(v.get('name') or ''): v for v in authored_records.values() if isinstance(v, dict)}
                category = str((authored_by_name.get(row) or {}).get('category') or _grammar_display_group(verb, form))
                groups.setdefault(category, []).append(row)
        else:
            authored_records = ((((graph.get('world_data') or {}).get('grammar') or {}).get('records') or {}))
            authored_by_name = {str(v.get('name') or ''): v for v in authored_records.values() if isinstance(v, dict)}
            category = str((authored_by_name.get(verb) or {}).get('category') or _grammar_display_group(verb, ''))
            groups.setdefault(category, []).append(verb)
    for values in groups.values():
        values.sort(key=str.casefold)
    return groups


# Purpose: Publish Grammar in compact semantic display families.
def _write_ifplayer_grammar_svg(graph: dict[str, Any], output_dir: Path) -> tuple[Path, list[dict[str, str]]]:
    """Publish Grammar in compact semantic display families.

    These families are presentation-only; recovered parser grammar itself is not
    altered and traversal continues to consume the raw binary-derived records.
    """
    groups = _grammar_panel_groups(graph)
    panels: list[dict[str, str]] = []
    first_path: Path | None = None
    for key, label in _GRAMMAR_DISPLAY_GROUPS:
        values = groups.get(key) or []
        if not values:
            continue
        panel_rows = [{'primary': value} for value in values]
        path = output_dir / 'SVG' / f'ifplayer_grammar_{key}.svg'
        _write_subtype_list_svg(path, title=f'Grammar \u00b7 {label}', rows=panel_rows, color='#334155', monospace=True)
        panels.append({'key': key, 'label': label, 'file': f'{path.name}'})
        if first_path is None:
            first_path = path
    if first_path is None:
        first_path = output_dir / 'SVG' / 'ifplayer_grammar_empty.svg'
        _write_subtype_list_svg(first_path, title='Grammar', rows=[], color='#334155', monospace=True, empty_text='\u2014 no parser grammar recovered \u2014')
        panels.append({'key': 'empty', 'label': 'Grammar', 'file': f'{first_path.name}'})
    compat = _panel_media_path(output_dir, 'grammar')
    compat.write_bytes(first_path.read_bytes())
    return compat, panels


# Purpose: Publish subtype metadata for embedding into the single stage HTML.
def _write_property_panel_manifest(output_dir: Path, manifest: dict[str, list[dict[str, str]]]) -> Path:
    """Publish subtype metadata for embedding into the single stage HTML."""
    path = output_dir / 'ifplayer_panels.json'
    _write_json_atomic(path, manifest)
    stale = output_dir / 'SVG' / 'ifplayer_panels.js'
    stale.unlink(missing_ok=True)
    return path

# Purpose: Extract only the graph group from the compatibility dashboard SVG.
def _extract_graph_svg_from_dashboard(composite_svg: Path, target_svg: Path) -> Path:
    """Extract only the graph group from the compatibility dashboard SVG."""
    ET.register_namespace('', 'http://www.w3.org/2000/svg')
    tree=ET.parse(composite_svg)
    root=tree.getroot(); ns={'svg':'http://www.w3.org/2000/svg'}
    graph_holder=None
    for group in root.findall('svg:g',ns):
        if group.get('id')=='cinterforge-graph-view': graph_holder=group; break
    if graph_holder is None:
        for group in root.findall('svg:g',ns):
            if 'scale(2.0)' in str(group.get('transform') or ''): graph_holder=group; break
    if graph_holder is None: raise RuntimeError(f'Cannot isolate graph surface from dashboard SVG: {composite_svg}')
    vb=[float(v) for v in (root.get('viewBox') or '0 0 1200 800').split()]
    transform=str(graph_holder.get('transform') or '')
    match=re.search(r'translate\(([-0-9.]+),([-0-9.]+)\)\s*scale\(([-0-9.]+)\)',transform)
    if not match: raise RuntimeError(f'Cannot parse graph wrapper transform in {composite_svg}: {transform}')
    x=float(match.group(1)); y=float(match.group(2)); scale=float(match.group(3))
    # The compatibility dashboard can be many times taller than the graph because
    # its legacy ledgers grow with rooms/objects/puzzles.  Never derive the live
    # graph surface from the dashboard viewBox: doing so makes reset fit thousands
    # of pixels of empty ledger height and shrinks the actual map to a strip.
    # New dashboards carry the exact original Graphviz viewBox on the holder.
    try:
        graph_vb = [float(v) for v in str(graph_holder.get('data-graph-viewbox') or '').split()]
    except ValueError:
        graph_vb = []
    if len(graph_vb) != 4:
        # Compatibility fallback for a pre-v229 dashboard: the child Graphviz
        # graph's background polygon is its authoritative layout rectangle.
        graph_group = graph_holder.find('svg:g[@class="graph"]', ns)
        polygon = graph_group.find('svg:polygon', ns) if graph_group is not None else None
        points = str(polygon.get('points') or '') if polygon is not None else ''
        coords = []
        for token in points.split():
            if ',' not in token:
                continue
            try:
                px, py = token.split(',', 1); coords.append((float(px), float(py)))
            except ValueError:
                pass
        if coords:
            xs=[pt[0] for pt in coords]; ys=[pt[1] for pt in coords]
            graph_vb=[min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)]
        else:
            raise RuntimeError(f'Cannot recover graph bounds from dashboard SVG: {composite_svg}')
    gx,gy,gw,gh=graph_vb
    # Preserve the holder transform but crop exactly to its transformed graph
    # rectangle.  The resulting viewBox is what browser reset/zoom uses.
    ox=x + gx*scale; oy=y + gy*scale; w=max(100.0,gw*scale); h=max(100.0,gh*scale)
    out=ET.Element('{http://www.w3.org/2000/svg}svg',{'width':f'{w:.0f}','height':f'{h:.0f}','viewBox':f'{ox:.2f} {oy:.2f} {w:.2f} {h:.2f}','preserveAspectRatio':'xMidYMid meet'})
    ET.SubElement(out,'{http://www.w3.org/2000/svg}rect',{'x':str(ox),'y':str(oy),'width':str(w),'height':str(h),'fill':'white'})
    import copy
    detached = copy.deepcopy(graph_holder)
    # The detached browser graph owns live expedition markers in HTML so their
    # screen size stays constant while the SVG zooms.  The compatibility dashboard
    # still contains its historical embedded Agatha marker; copying that marker
    # into ifplayer.svg produced the visible "big + small Agatha" duplicate.
    # Strip every embedded live-player group from the detached graph and let the
    # one live overlay render Agatha + the three specialists uniformly.
    for parent in detached.iter():
        for child in list(parent):
            if child.get('id') == 'cinterforge-player-state':
                parent.remove(child)
    out.append(detached); target_svg.parent.mkdir(parents=True,exist_ok=True)
    return _write_panel_svg(target_svg,out)


# Purpose: Build theme-neutral panel data for the HTML/JS viewer.
def _panel_rows_payload(graph: dict[str, Any], session: dict[str, Any] | None) -> dict[str, Any]:
    """Build theme-neutral panel data for the HTML/JS viewer."""
    panels: dict[str, Any] = {}

    order, labels, grouped = _room_panel_groups(graph, session)
    state_priority = {"current": 0, "discovered": 1, "unvisited": 9}
    room_payload: list[dict[str, Any]] = []
    for display in order:
        section = list(grouped.get(display) or [])
        if not section:
            continue
        section.sort(key=lambda row: (state_priority.get(str(row.get("status") or "unvisited"), 7), str(row.get("name") or "").casefold()))
        rows = []
        for row in section:
            flags = row.get("_map_flags") or []
            internal_label = str(row.get("internal_label") or "").strip()
            secondary = f"ID: {row.get('id') or row.get('room_id') or '?'}"
            if internal_label:
                secondary = f"{internal_label} \u00b7 {secondary}"
            if flags:
                secondary += f" \u00b7 {', '.join(flags)}"
            rows.append({"primary": str(row.get("name") or "Unknown"), "secondary": secondary, "state": str(row.get("status") or "")})
        room_payload.append({"key": _panel_slug(display), "label": labels[display], "color": ROOM_MAP_COLORS.get(display, ROOM_MAP_COLORS["visited"]), "rows": rows})
    panels["rooms"] = room_payload or [{"key": "empty", "label": "Rooms", "color": ROOM_MAP_COLORS["visited"], "rows": []}]

    role_order, groups = _object_panel_groups(graph)
    priority = {"inventory": 0, "contained": 1, "found": 2, "cache": 3, "consumed": 4, "destroyed": 5, "not_found": 9}
    object_payload: list[dict[str, Any]] = []
    for role in role_order:
        rows = list(groups.get(role) or [])
        if not rows:
            continue
        rows.sort(key=lambda row: (priority.get(str(row.get("status") or ""), 7), str(row.get("name") or "").casefold()))
        authored_labels = {str(row.get("id") or ""): str(row.get("name") or row.get("id") or "") for row in (((graph.get("world_data") or {}).get("objects") or {}).get("categories") or []) if isinstance(row, dict)}
        object_payload.append({
            "key": _panel_slug(role),
            "label": authored_labels.get(role) or OBJECT_TYPE_LABELS.get(role, role.title()),
            "color": object_type_color(role),
            "rows": [{"id": str(row.get("id") or row.get("z_object_id") or ""), "primary": str(row.get("name") or ""), "secondary": str(row.get("location") or ""), "state": str(row.get("status") or ""), "category": role} for row in rows],
        })
    panels["objects"] = object_payload or [{"key": "empty", "label": "Objects", "color": object_type_color("object"), "rows": []}]

    # Game Saves is a first-class view of Agatha's *currently runnable* durable
    # VM checkpoints.  Do not enumerate specialist branch saves or retired cold
    # files here: those are forensic/recovery material, not places Agatha can
    # presently choose as authoritative solve/exploration anchors.
    resume = (session or {}).get("resume") if isinstance(session, dict) else None
    resume = resume if isinstance(resume, dict) else {}
    saved_states = resume.get("states") if isinstance(resume.get("states"), dict) else {}
    active_sig = str(resume.get("active_state_signature") or "")
    material_sig = str(resume.get("material_anchor_signature") or "")
    queue_set = {str(v) for v in resume.get("queue", []) or []}
    fallback_set = {str(v) for v in resume.get("fallback_queue", []) or []}

    # Reuse the already-built Rooms catalog so Game Saves reports the same
    # human room names the operator sees elsewhere instead of compiler labels
    # such as ``(Dead_End_14)`` whenever a friendlier runtime name is known.
    room_name_by_id: dict[str, str] = {}
    for section_rows in grouped.values():
        for room_row in section_rows or []:
            room_id = str(room_row.get("id") or room_row.get("room_id") or "").strip()
            room_name = str(room_row.get("name") or "").strip()
            if room_id and room_name:
                room_name_by_id[room_id] = room_name
    for node in graph.get("nodes", []) or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        if not node_id or node_id in room_name_by_id:
            continue
        name = str(node.get("name") or node.get("label") or "").strip()
        if name:
            room_name_by_id[node_id] = name

    save_groups: dict[str, list[dict[str, str]]] = {
        "current": [], "anchor": [], "frontier": [], "fallback": [], "recovery": [],
    }
    for sig, state in saved_states.items():
        if not isinstance(state, dict):
            continue
        sig = str(sig)
        room_id = str(state.get("structural_room_id") or "").strip()
        room_name = room_name_by_id.get(room_id) or str(state.get("label") or "").strip() or room_id or "Unresolved location"
        path = list(state.get("path") or [])
        snapshot = str(state.get("snapshot") or f"{sig}.sav")
        if sig == active_sig:
            role_key, role_label = "current", "CURRENT"
        elif sig == material_sig:
            role_key, role_label = "anchor", "MATERIAL ANCHOR"
        elif sig in queue_set:
            role_key, role_label = "frontier", "FRONTIER"
        elif sig in fallback_set:
            role_key, role_label = "fallback", "FALLBACK"
        else:
            role_key, role_label = "recovery", "RECOVERY"
        secondary_parts = [f"depth {len(path)}", snapshot]
        if room_id:
            secondary_parts.append(room_id)
        save_groups[role_key].append({
            "primary": room_name,
            "secondary": " \u00b7 ".join(secondary_parts),
            "state": role_label,
            "save_id": sig,
            "action": "copy_agatha_to_player",
        })
    for rows in save_groups.values():
        rows.sort(key=lambda row: (str(row.get("primary") or "").casefold(), str(row.get("secondary") or "").casefold()))
    save_group_labels = [
        ("current", "Current", "#2675c9"),
        ("anchor", "Material Anchor", "#7e22ce"),
        ("frontier", "Frontier", "#138a36"),
        ("fallback", "Fallback", "#b45309"),
        ("recovery", "Recovery", "#64748b"),
    ]
    # Default Game Saves to an aggregate view.  Previously the first subtab was
    # Current (1), which made a healthy 50-100-state Agatha frontier look like
    # she owned only one save.  Keep role-specific subtabs after All.
    all_save_rows = [row for key, _label, _color in save_group_labels for row in save_groups[key]]
    all_save_rows.sort(key=lambda row: (str(row.get("primary") or "").casefold(), str(row.get("secondary") or "").casefold()))
    save_payload = ([{
        "key": "all", "label": f"All ({len(all_save_rows)})", "color": "#334155", "rows": all_save_rows,
    }] if all_save_rows else []) + [
        {"key": key, "label": f"{label} ({len(save_groups[key])})", "color": color, "rows": save_groups[key]}
        for key, label, color in save_group_labels
        if save_groups[key]
    ]
    panels["saves"] = save_payload or [{"key": "empty", "label": "Agatha (0)", "color": "#64748b", "rows": []}]

    # The Puzzle panel exposes the compact semantic model, not the evidence
    # corpus that produced it.  Rebuild cheaply from already-ingested structured
    # state so startup/resume viewers always reflect the current model.
    puzzle_model = refresh_puzzle_model(graph)
    model_puzzles = puzzle_model.get("puzzles") or {}
    authored_puzzles = ((((graph.get("world_data") or {}).get("puzzles") or {}).get("records") or {}))
    for puzzle_id, puzzle_rec in model_puzzles.items():
        if isinstance(puzzle_rec, dict):
            puzzle_rec.setdefault("id", str(puzzle_id))
    for puzzle_id, authored in authored_puzzles.items():
        if puzzle_id in model_puzzles and isinstance(authored, dict) and authored.get("category"):
            model_puzzles[puzzle_id]["primary_type"] = str(authored["category"])
        if puzzle_id in model_puzzles and isinstance(authored, dict) and authored.get("name"):
            model_puzzles[puzzle_id]["goal"] = str(authored["name"])
    model_connections = puzzle_model.get("connections") or {}
    type_defs = puzzle_model.get("types") or PUZZLE_TYPE_DEFINITIONS

    # Purpose: Present one semantic puzzle as goal + world/model connections.
    def puzzle_model_row(rec: dict[str, Any]) -> dict[str, str]:
        """Handle puzzle model row for this stage of the Interactive Fiction pipeline."""
        primary_type = str(rec.get("primary_type") or "general")
        type_label = str((type_defs.get(primary_type) or {}).get("label") or primary_type.title())
        details = [type_label]
        if rec.get("room"):
            details.append(str(rec.get("room")))
        world_goals = [
            row for row in rec.get("world_goals", []) or []
            if isinstance(row, dict)
        ]
        if world_goals:
            goals = []
            for goal in world_goals[:5]:
                kind = str(goal.get("kind") or "thing")
                name = str(goal.get("name") or "unknown")
                action = str(goal.get("action") or "").strip()
                label = f"{kind}: {name}"
                if action:
                    label += f" via {action.upper()}"
                goals.append(label)
            details.append("world: " + "; ".join(goals))
        blockers = [str(v) for v in rec.get("blockers", []) or [] if str(v).strip()]
        if blockers:
            details.append("blocked by " + " / ".join(blockers))
        requirements = [str(v) for v in rec.get("requirements", []) or [] if str(v).strip()]
        if requirements:
            details.append("needs " + ", ".join(requirements))
        candidates = [
            row for row in rec.get("candidate_actions", []) or []
            if isinstance(row, dict)
        ]
        if candidates:
            labels = []
            for candidate in candidates[:4]:
                verb = str(candidate.get("verb") or "").upper()
                target = str(candidate.get("target") or "")
                confidence = int(candidate.get("confidence") or 0)
                required = [str(v) for v in candidate.get("required", []) or [] if str(v).strip()]
                label = f"{verb} {target}".strip()
                if required:
                    label += " with " + ", ".join(required[:3])
                if confidence:
                    label += f" ({confidence}%)"
                labels.append(label)
            details.append("candidates: " + "; ".join(labels))
        if int(rec.get("attempts") or 0):
            details.append(f"tried {int(rec.get('attempts') or 0)}")
        mechanics = [
            str((type_defs.get(name) or {}).get("label") or name.title())
            for name in rec.get("mechanics", []) or []
            if str(name).strip()
        ]
        state = str(rec.get("status") or "unsolved").upper()
        if mechanics:
            state += " \u00b7 " + " / ".join(mechanics[:4])
        return {
            "id": str(rec.get("id") or rec.get("puzzle_id") or ""),
            "primary": str(rec.get("goal") or "Puzzle"),
            "secondary": " \u00b7 ".join(details),
            "state": state,
            "category": primary_type,
        }

    # Purpose: Present one candidate/confirmed model edge without raw clue prose.
    def puzzle_connection_row(rec: dict[str, Any]) -> dict[str, str]:
        """Handle puzzle connection row for this stage of the Interactive Fiction pipeline."""
        subject = str(rec.get("subject") or "Unknown")
        relation = str(rec.get("relation") or "CONNECTED TO").replace("_", " ")
        object_label = str(rec.get("object") or "world state")
        if rec.get("kind") == "candidate_action" and rec.get("verb"):
            primary = f"{str(rec.get('verb')).upper()} \u2192 {subject}"
        else:
            primary = f"{subject}  \u2014 {relation} \u2192  {object_label}"
        details = []
        source = str(rec.get("source") or "Model")
        evidence_source = str(rec.get("evidence_source") or "").strip()
        if source == "Agatha" and evidence_source:
            details.append(f"{evidence_source} evidence \u2192 Agatha interpretation")
        else:
            details.append(f"from {source}")
        impacted = []
        for pid in rec.get("puzzle_ids", []) or []:
            puzzle = model_puzzles.get(str(pid))
            if isinstance(puzzle, dict):
                goal = str(puzzle.get("goal") or "")
                if goal and goal not in impacted:
                    impacted.append(goal)
        if impacted:
            details.append("affects " + "; ".join(impacted[:4]))
        mechanics = [
            str((type_defs.get(name) or {}).get("label") or str(name).title())
            for name in rec.get("mechanics", []) or []
            if str(name).strip()
        ]
        if mechanics:
            details.append("model: " + " / ".join(mechanics[:4]))
        effect = str(rec.get("model_effect") or "").strip()
        if effect:
            details.append(effect)
        confidence = int(rec.get("confidence") or 0)
        if confidence:
            details.append(f"confidence {confidence}%")
        support = int(rec.get("support_count") or 0)
        if support > 1:
            details.append(f"supported {support}\u00d7")
        return {
            "primary": primary,
            "secondary": " \u00b7 ".join(details),
            "state": str(rec.get("status") or "candidate").upper(),
        }

    unsolved_model = [
        row for row in model_puzzles.values()
        if isinstance(row, dict) and str(row.get("status") or "") != "solved"
    ]
    solved_model = [
        row for row in model_puzzles.values()
        if isinstance(row, dict) and str(row.get("status") or "") == "solved"
    ]
    unsolved_model.sort(key=lambda row: (
        0 if row.get("model_role") == "goal" else 1,
        str(row.get("room") or "").casefold(),
        str(row.get("goal") or "").casefold(),
    ))
    solved_model.sort(key=lambda row: (
        0 if row.get("model_role") == "goal" else 1,
        str(row.get("room") or "").casefold(),
        str(row.get("goal") or "").casefold(),
    ))

    # "Clues" are now represented as connections.  Only relationships that
    # actually affect a current/known puzzle are displayed.  Unattached evidence
    # stays out of the model UI until it gains a model impact.
    connection_model = [
        row for row in model_connections.values()
        if isinstance(row, dict) and (row.get("puzzle_ids") or row.get("kind") == "candidate_action")
    ]
    connection_model.sort(key=lambda row: (
        0 if row.get("kind") == "candidate_action" else 1,
        -int(row.get("confidence") or 0),
        str(row.get("subject") or "").casefold(),
        str(row.get("relation") or "").casefold(),
    ))

    solution_rows = []
    for chain in ((graph.get("analysis") or {}).get("story_solutions") or []):
        if not isinstance(chain, dict):
            continue
        solution_rows.append({
            "primary": f"{chain.get('id', '')} \u00b7 {chain.get('goal', '')}",
            "steps": [
                {
                    "id": str(step.get("id") or ""),
                    "when": str(step.get("when") or ""),
                    "do": str(step.get("do") or ""),
                    "requires": [str(value) for value in (step.get("requires") or [])],
                }
                for step in (chain.get("steps") or []) if isinstance(step, dict)
            ],
        })
    panels["solutions"] = [{"key": "solution", "label": "", "color": "#334155", "rows": solution_rows}]

    panels["puzzles"] = [
        {
            "key": "unsolved",
            "label": f"Unsolved ({len(unsolved_model)})",
            "color": "#b45309",
            "rows": [puzzle_model_row(row) for row in unsolved_model],
        },
        {
            "key": "solved",
            "label": f"Solved ({len(solved_model)})",
            "color": "#138a36",
            "rows": [puzzle_model_row(row) for row in solved_model],
        },
        {
            "key": "connections",
            "label": f"Connections ({len(connection_model)})",
            "color": "#0ea5e9",
            "rows": [puzzle_connection_row(row) for row in connection_model[:200]],
        },
    ]

    grammar_groups = _grammar_panel_groups(graph)
    grammar_payload = []
    for key, label in _GRAMMAR_DISPLAY_GROUPS:
        values = grammar_groups.get(key) or []
        if values:
            grammar_authored = ((((graph.get("world_data") or {}).get("grammar") or {}).get("records") or {}))
            grammar_by_name = {str(rec.get("name") or ""): (rid, rec) for rid, rec in grammar_authored.items() if isinstance(rec, dict)}
            grammar_payload.append({"key": key, "label": label, "color": "#334155", "monospace": True, "rows": [{"id": str((grammar_by_name.get(value) or ("", {}))[0]), "primary": value, "category": key} for value in values]})
    panels["grammar"] = grammar_payload or [{"key": "empty", "label": "Grammar", "color": "#334155", "monospace": True, "rows": []}]
    return panels


# Purpose: Reconcile transient presentation state with the durable native scheduler ledger.
def _panel_session_with_durable_resume(session: dict[str, Any] | None, output_dir: Path) -> dict[str, Any] | None:
    """Return panel session data whose save inventory comes from the durable resume ledger.

    The live/presentation session is deliberately compact and, during startup, may
    contain only the currently displayed VM state.  Game Saves must instead show
    the authoritative scheduler checkpoints that Agatha can actually restore.
    ``traversal_resume.json`` is that durable source of truth.  Merge its ``resume``
    payload underneath the live session so current-node/player information remains
    immediate while save coverage is never accidentally rendered as ``Agatha (0)``.
    """
    live = dict(session or {}) if isinstance(session, dict) else {}
    resume_path = output_dir / "traversal_resume.json"
    if not resume_path.is_file():
        return live or session
    try:
        durable_document = json.loads(resume_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return live or session
    durable_resume = durable_document.get("resume") if isinstance(durable_document, dict) else None
    if not isinstance(durable_resume, dict):
        return live or session

    transient_resume = live.get("resume") if isinstance(live.get("resume"), dict) else {}
    merged_resume = dict(durable_resume)
    # Live scalar ownership can be newer than the last disk checkpoint.  Keep it
    # when present, but never let a thin live ``states``/queue collection erase
    # the complete durable save inventory used by the Game Saves panel.
    for key, value in transient_resume.items():
        if key in {"states", "inactive_states", "queue", "fallback_queue"}:
            continue
        merged_resume[key] = value
    live["resume"] = merged_resume
    return live


# Purpose: Publish static panel data as JavaScript beside the stage HTML.
def _write_ifplayer_panels_js(graph: dict[str, Any], session: dict[str, Any] | None, output_dir: Path) -> Path:
    """Publish static World-panel data as JSON; the browser owns rendering."""
    path = _typed_media_path(output_dir / "ifplayer", ".html").parent / "ifplayer_panels.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    panel_session = _panel_session_with_durable_resume(session, output_dir)
    _write_json_atomic(path, _panel_rows_payload(graph, panel_session))
    return path



# Purpose: Refresh HTML/JS property data; no auxiliary panel SVGs are produced.
def _publish_ifplayer_static_panels(graph: dict[str, Any], session: dict[str, Any] | None, output_dir: Path) -> None:
    """Refresh HTML/JS property data; no auxiliary panel SVGs are produced."""
    _write_ifplayer_panels_js(graph, session, output_dir)
    stage_dir = output_dir / "SVG"
    for stale in stage_dir.glob("ifplayer_*.svg"):
        stale.unlink(missing_ok=True)


# Purpose: Write the HTML/JS/CSS viewer around the single structural graph SVG.
def _write_ifplayer_html(output_dir: Path, *, major_revision: int = 0, story_title: str = "Interactive Fiction") -> Path:
    """Stage the organized IFPlayer browser closure from its authoritative source tree."""
    ifplayer_root = _ifplayer_web_root()
    stage_dir = _typed_media_path(output_dir / "ifplayer", ".html").parent
    stage_dir.mkdir(parents=True, exist_ok=True)
    ready_marker = stage_dir / ".ifplayer-presentation-ready"
    ready_marker.unlink(missing_ok=True)
    # Per-story presentation may carry the browser implementation closure, but
    # it must NEVER copy the repository-wide Story tree beneath Story/SVG.
    # Doing so creates Story/<story>/Story/SVG/Story/<story>/... recursion when
    # another story render walks that copied tree.  Story data is published by
    # the story/product staging paths, not by the presentation closure.
    presentation_dirs = ("Runtime", "Style", "Media", "Authoring")
    if "Story" in presentation_dirs:
        raise RuntimeError("per-story IFPlayer presentation must not include the global Story tree")
    for name in presentation_dirs:
        source = ifplayer_root / name
        if not source.is_dir():
            raise FileNotFoundError(f"Interactive Fiction organized source directory missing: {source}")
        destination = stage_dir / name
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    for name in ("ifplayer.html", "ifeditor.html"):
        source = ifplayer_root / name
        if not source.is_file():
            raise FileNotFoundError(f"Interactive Fiction organized entry point missing: {source}")
        shutil.copy2(source, stage_dir / name)
    # Preserve the historical output-root entry for callers that open output_dir/ifplayer.html.
    shutil.copy2(ifplayer_root / "ifplayer.html", output_dir / "ifplayer.html")
    ready_marker.write_text("ready\n", encoding="utf-8")
    _write_json_atomic(stage_dir / "ifplayer_runtime.json", {
        "schema": "cinterforge.if.presentation-runtime.v1",
        "story_title": str(story_title or "Interactive Fiction"),
        "major_revision": int(major_revision),
        "pipeline_revision": str(PIPELINE_REVISION),
    })
    _write_agent_portraits(output_dir)
    _write_environment_textures(output_dir)
    return stage_dir / "ifplayer.html"



PLAYER_STATE_BEGIN = "CINTERFORGE_PLAYER_STATE_BEGIN"
PLAYER_STATE_END = "CINTERFORGE_PLAYER_STATE_END"
LIVE_STATUS_BEGIN = "CINTERFORGE_LIVE_STATUS_BEGIN"
LIVE_STATUS_END = "CINTERFORGE_LIVE_STATUS_END"



# Purpose: Handle SVG room anchor for this operation.
def _svg_room_anchor(container: ET.Element, room_id: str, ns: dict[str, str]) -> tuple[float, float] | None:
    """Handle svg room anchor for this stage of the Interactive Fiction pipeline."""
    if not room_id:
        return None
    for group in container.findall('.//svg:g[@class="node"]', ns):
        title = group.find('svg:title', ns)
        if title is None or str(title.text or "") != room_id:
            continue
        text = group.find('svg:text', ns)
        if text is None:
            return None
        try:
            return float(text.get('x', '0')), float(text.get('y', '0'))
        except (TypeError, ValueError):
            return None
    return None


# Purpose: Handle player state group for this operation.
def _player_state_group(current_node: str, current_room: str, anchor: tuple[float, float] | None) -> ET.Element:
    """Handle player state group for this stage of the Interactive Fiction pipeline."""
    svg_ns = 'http://www.w3.org/2000/svg'
    attrs = {
        'id': 'cinterforge-player-state',
        'data-current-state': str(current_node or ''),
        'data-current-room': str(current_room or ''),
        'data-updated-at': datetime.now(timezone.utc).isoformat(),
        'pointer-events': 'none',
    }
    group = ET.Element(f'{{{svg_ns}}}g', attrs)
    if anchor is None:
        group.set('data-location-status', 'unmapped')
        return group
    x, y = anchor
    group.set('data-location-status', 'mapped')
    ET.SubElement(group, f'{{{svg_ns}}}circle', {
        'cx': str(x), 'cy': str(y - 22.0), 'r': '7.5',
        'fill': '#1677ff', 'stroke': '#ffffff', 'stroke-width': '2.0',
    })
    label = ET.SubElement(group, f'{{{svg_ns}}}text', {
        'x': str(x), 'y': str(y - 34.0), 'text-anchor': 'middle',
        'font-family': 'Helvetica,sans-Serif', 'font-size': '13',
        'font-weight': 'bold', 'fill': '#1677ff', 'stroke': '#ffffff',
        'stroke-width': '3', 'paint-order': 'stroke',
    })
    label.text = '\u25b6 AGATHA'
    return group


# Purpose: Handle player state region xml for this operation.
def _player_state_region_xml(current_node: str, current_room: str, anchor: tuple[float, float] | None) -> str:
    """Handle player state region xml for this stage of the Interactive Fiction pipeline."""
    group = _player_state_group(current_node, current_room, anchor)
    fragment = ET.tostring(group, encoding='unicode')
    return f'<!-- {PLAYER_STATE_BEGIN} -->{fragment}<!-- {PLAYER_STATE_END} -->'


# Purpose: Build the heartbeat-owned Explorer Status overlay.
def _live_status_group(status: dict[str, Any], geometry: dict[str, float]) -> ET.Element:
    """Build the heartbeat-owned Explorer Status overlay.

    This is deliberately presentation-only.  It consumes already-maintained
    traversal counters and the currently serviced VM state; it does not rebuild
    semantic topology, run Graphviz, or recalculate dungeon geometry.
    """
    svg_ns = 'http://www.w3.org/2000/svg'
    x = float(geometry.get('x') or 0.0)
    y = float(geometry.get('y') or 0.0)
    w = float(geometry.get('w') or 0.0)
    h = float(geometry.get('h') or 0.0)
    scale = float(geometry.get('scale') or 1.0)
    if w <= 0 or h <= 0 or scale <= 0:
        raise RuntimeError(f"Live Explorer Status geometry is invalid: {geometry}")

    attrs = {
        'id': 'cinterforge-live-status',
        'data-updated-at': datetime.now(timezone.utc).isoformat(),
        'data-panel-x': str(x),
        'data-panel-y': str(y),
        'data-panel-w': str(w),
        'data-panel-h': str(h),
        'data-ui-scale': str(scale),
        'pointer-events': 'none',
    }
    group = ET.Element(f'{{{svg_ns}}}g', attrs)
    # Cover only the live summary area.  The command/response transcript below
    # it remains on the normal major-render schedule.
    live_h = min(h, 332.0 * scale)
    ET.SubElement(group, f'{{{svg_ns}}}rect', {
        'x': str(x), 'y': str(y), 'width': str(w), 'height': str(live_h),
        'rx': str(18.0 * scale), 'fill': '#f8fafc', 'stroke': '#cbd5e1',
        'stroke-width': str(2.0 * scale),
    })
    ET.SubElement(group, f'{{{svg_ns}}}text', {
        'x': str(x + 28.0 * scale), 'y': str(y + 52.0 * scale),
        'font-family': 'Helvetica,sans-Serif', 'font-size': str(30.0 * scale),
        'font-weight': 'bold', 'fill': '#111111',
    }).text = 'Explorer Status'

    ET.SubElement(group, f'{{{svg_ns}}}text', {
        'x': str(x + 28.0 * scale), 'y': str(y + 96.0 * scale),
        'font-family': 'Helvetica,sans-Serif', 'font-size': str(22.0 * scale),
        'font-weight': 'bold', 'fill': '#475569',
    }).text = 'Current Location:'
    ET.SubElement(group, f'{{{svg_ns}}}text', {
        'x': str(x + 498.0 * scale), 'y': str(y + 96.0 * scale),
        'font-family': 'Helvetica,sans-Serif', 'font-size': str(24.0 * scale),
        'font-weight': 'bold', 'fill': '#111111',
        'data-live-value': 'current_location',
    }).text = str(status.get('current_location') or 'Unknown')

    metrics = [
        ('objects_found', 'Objects found', status.get('objects_found') or '0 / 0'),
        ('attempted_actions', 'Attempted actions', int(status.get('attempted_actions') or 0)),
        ('state_count', 'Traversal states', int(status.get('state_count') or 0)),
        ('transition_count', 'Transitions', int(status.get('transition_count') or 0)),
        ('traversed_rooms', 'Traversed rooms', status.get('traversed_rooms') or '0 / 0'),
        ('frontier_fallback', 'Frontier / fallback', f"{int(status.get('frontier') or 0)} / {int(status.get('fallback') or 0)}"),
        ('attempts_since_room', 'Attempts since new room', int(status.get('attempts_since_room') or 0)),
        ('max_depth', 'Max depth', int(status.get('max_depth') or 0)),
    ]
    metric_y = y + 146.0 * scale
    left_x = x + 28.0 * scale
    right_x = x + 940.0 * scale
    for index, (key, label, value) in enumerate(metrics):
        col_x = left_x if index < 4 else right_x
        row_index = index if index < 4 else index - 4
        yy = metric_y + row_index * 52.0 * scale
        ET.SubElement(group, f'{{{svg_ns}}}text', {
            'x': str(col_x), 'y': str(yy), 'font-family': 'Helvetica,sans-Serif',
            'font-size': str(22.0 * scale), 'font-weight': 'bold', 'fill': '#475569',
        }).text = f'{label}:'
        ET.SubElement(group, f'{{{svg_ns}}}text', {
            'x': str(col_x + 470.0 * scale), 'y': str(yy), 'font-family': 'Helvetica,sans-Serif',
            'font-size': str(24.0 * scale), 'font-weight': 'bold', 'fill': '#111111',
            'data-live-value': key,
        }).text = str(value)
    return group


# Purpose: Handle live status region xml for this operation.
def _live_status_region_xml(status: dict[str, Any], geometry: dict[str, float]) -> str:
    """Handle live status region xml for this stage of the Interactive Fiction pipeline."""
    fragment = ET.tostring(_live_status_group(status, geometry), encoding='unicode')
    return f'<!-- {LIVE_STATUS_BEGIN} -->{fragment}<!-- {LIVE_STATUS_END} -->'


# Purpose: Handle live status geometry for this operation.
def _live_status_geometry(root: ET.Element) -> dict[str, float] | None:
    """Handle live status geometry for this stage of the Interactive Fiction pipeline."""
    for elem in root.iter():
        if str(elem.get('id') or '') != 'cinterforge-live-status':
            continue
        try:
            return {
                'x': float(elem.get('data-panel-x') or 0.0),
                'y': float(elem.get('data-panel-y') or 0.0),
                'w': float(elem.get('data-panel-w') or 0.0),
                'h': float(elem.get('data-panel-h') or 0.0),
                'scale': float(elem.get('data-ui-scale') or 1.0),
            }
        except (TypeError, ValueError):
            return None
    return None


# Purpose: Atomically refresh heartbeat-owned player/status and room-role styling.
def _update_ifplayer_svg_player_location(
    current_node: str,
    current_room: str,
    target_svg_path: Path,
    *,
    status: dict[str, Any] | None = None,
    room_roles: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Atomically refresh heartbeat-owned player/status and room-role styling.

    Role recoloring is deliberately presentation-only and reuses the existing
    Graphviz geometry.  This lets the one-second heartbeat reflect a room that
    has just changed semantic type without triggering canonical derivation or a
    Graphviz layout pass.
    """
    if not target_svg_path.is_file():
        raise RuntimeError(f"Live player SVG target is missing: {target_svg_path}")
    original = target_svg_path.read_text(encoding='utf-8')
    try:
        root = ET.fromstring(original)
    except ET.ParseError as exc:
        raise RuntimeError(f"Live player SVG is malformed: {target_svg_path}: {exc}") from exc
    ns = {'svg': 'http://www.w3.org/2000/svg'}

    anchor = _svg_room_anchor(root, str(current_room or ''), ns)
    player_replacement = _player_state_region_xml(str(current_node or ''), str(current_room or ''), anchor)
    player_pattern = re.compile(
        rf'<!--\s*{re.escape(PLAYER_STATE_BEGIN)}\s*-->.*?<!--\s*{re.escape(PLAYER_STATE_END)}\s*-->',
        flags=re.DOTALL,
    )
    updated, count = player_pattern.subn(player_replacement, original, count=1)
    if count != 1:
        raise RuntimeError(
            f"Live player SVG has no unique dynamic player section: {target_svg_path} count={count}"
        )

    if status is not None:
        geometry = _live_status_geometry(root)
        if geometry is None:
            raise RuntimeError(f"Live SVG has no valid Explorer Status dynamic section: {target_svg_path}")
        status_replacement = _live_status_region_xml(status, geometry)
        status_pattern = re.compile(
            rf'<!--\s*{re.escape(LIVE_STATUS_BEGIN)}\s*-->.*?<!--\s*{re.escape(LIVE_STATUS_END)}\s*-->',
            flags=re.DOTALL,
        )
        updated, status_count = status_pattern.subn(status_replacement, updated, count=1)
        if status_count != 1:
            raise RuntimeError(
                f"Live SVG has no unique dynamic Explorer Status section: {target_svg_path} count={status_count}"
            )
    if room_roles:
        # Apply role colors *after* replacing the heartbeat-owned string
        # regions.  Earlier code mutated the initially parsed XML tree and then
        # wrote the original string with only player/status substitutions, which
        # silently discarded the recolor.  Parse once more with comments kept so
        # the heartbeat markers survive serialization.
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        role_root = ET.fromstring(updated, parser=parser)
        role_ns = {'svg': 'http://www.w3.org/2000/svg'}
        for group in role_root.findall('.//svg:g[@class="node"]', role_ns):
            title = group.find('svg:title', role_ns)
            room_id = str((title.text if title is not None else '') or '')
            info = room_roles.get(room_id)
            if not info:
                continue
            role_name = str(info.get('role') or 'ordinary')
            is_orphaned = bool(info.get('orphaned_flag')) or role_name == 'orphaned'
            is_portal = bool(info.get('portal_room')) or str(group.get('data-room-portal') or '').casefold() == 'true'
            is_maze = bool(info.get('maze_like')) or role_name == 'maze'
            # Fill and border carry independent information.  Fill is always the
            # traversal/map state (unvisited/visited/edge/frontier/completed).
            # Maze, portal, and orphan identity lives in the border so a special
            # geography room can still visibly be red/blue/green as gameplay
            # state changes.
            # Recompute map state from the *current* semantic role. Never reuse
            # data-map-state from an older full render: that attribute can contain
            # a stale EDGE classification and was the reason red rooms lingered
            # on screen after the classifier had already changed.
            discovered = str(group.get('data-room-discovered') or '').casefold() == 'true'
            if discovered and role_name == 'edge':
                map_state = 'edge'
            elif discovered and role_name == 'progression':
                map_state = 'frontier'
            elif discovered and role_name == 'completed':
                map_state = 'completed'
            elif discovered:
                map_state = 'visited'
            else:
                map_state = 'unvisited'
            map_color = ROOM_MAP_COLORS.get(map_state, ROOM_MAP_COLORS['unvisited'])
            group.set('data-map-state', map_state)
            if is_orphaned:
                stroke_color, stroke_width, dash = ROOM_MAP_COLORS['orphaned'], '4.0', '8,5'
            elif is_portal:
                stroke_color, stroke_width, dash = ROOM_MAP_COLORS['portal'], '4.2', ''
            elif is_maze:
                stroke_color, stroke_width, dash = ROOM_MAP_COLORS['maze'], '3.2', '6,4'
            else:
                stroke_color, stroke_width, dash = map_color, '1.8', ''
            group.set('data-room-role', role_name)
            group.set('data-room-portal', 'true' if is_portal else 'false')
            shapes = list(group.findall('svg:polygon', role_ns)) + list(group.findall('svg:ellipse', role_ns)) + list(group.findall('svg:path', role_ns))
            for shape in shapes:
                shape.set('stroke', stroke_color)
                shape.set('stroke-width', stroke_width)
                if dash:
                    shape.set('stroke-dasharray', dash)
                else:
                    shape.attrib.pop('stroke-dasharray', None)
                shape.set('fill', map_color)
                shape.set('fill-opacity', '1')
        updated = ET.tostring(role_root, encoding='unicode')
    _write_text_atomic(target_svg_path, updated)


# Purpose: Update live player location with no graph/layout/media regeneration.
def _update_ifplayer_svg_player(graph: dict[str, Any], session: dict[str, Any], target_svg_path: Path) -> None:
    """Update live player location with no graph/layout/media regeneration.

    Semantic room lookup is performed only when the active VM state changes.
    The once-per-second heartbeat uses the cached node/room identifiers and the
    already-rendered SVG geometry directly.
    """
    semantic_live = semantic_graph_view(graph, session=session, player_view=True)
    _update_ifplayer_svg_player_location(
        str(session.get('current_node') or ''),
        str(semantic_live.get('current_room') or ''),
        target_svg_path,
    )


# Purpose: Colorize the canonical Graphviz SVG without changing its layout.
def _write_state_dashboard_svg(
    graph: dict[str, Any],
    session: dict[str, Any] | None,
    canonical_svg_path: Path,
    target_svg_path: Path,
    *,
    command: str = "",
    response: str = "",
    semantic_full: dict[str, Any] | None = None,
    semantic_live: dict[str, Any] | None = None,
    location_rows: list[dict[str, Any]] | None = None,
) -> Path:
    """Colorize the canonical Graphviz SVG without changing its layout.

    The Graphviz SVG is the geometry source.  We mutate only presentation, then
    compose a command/response header and object ledger to its left.
    """
    if not canonical_svg_path.is_file():
        # Graphviz publication and the one-second live presentation heartbeat run
        # independently.  A refresh can therefore observe the tiny replacement
        # window before the newly rendered canonical SVG is visible.  Presentation
        # is downstream of solver execution: wait briefly for the publisher, then
        # preserve the last dashboard frame rather than terminating traversal.
        for _canonical_svg_wait in range(20):
            time.sleep(0.025)
            if canonical_svg_path.is_file():
                break
        if not canonical_svg_path.is_file():
            if target_svg_path.is_file():
                return target_svg_path
            print(
                f"[interactive_fiction] deferred dashboard SVG refresh "
                f"canonical={canonical_svg_path} target={target_svg_path}",
                flush=True,
            )
            return target_svg_path
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    tree = ET.parse(canonical_svg_path)
    root = tree.getroot()
    ns = {"svg": "http://www.w3.org/2000/svg"}
    semantic_full = semantic_full if semantic_full is not None else semantic_graph_view(graph, player_view=False)
    semantic_live = (
        semantic_live if semantic_live is not None
        else semantic_graph_view(graph, session=session, player_view=True) if session
        else {"nodes": [], "edges": [], "current_room": None}
    )
    if location_rows is None:
        location_rows = _location_catalog(
            graph, session=session, semantic_full=semantic_full, semantic_live=semantic_live if session else None
        )
    # Graph visitation is durable traversal history, not merely the compacted
    # set of VM states retained by the current resume session.  Resume recovery
    # intentionally bounds session["visited_nodes"] to a tiny hot set; using the
    # player-view projection alone therefore made previously traversed rooms
    # turn back into visually-unvisited nodes after restart.  The canonical
    # state history already carries exact structural_room_id evidence, and the
    # same helper is used by the status panel and pathfinder.  Use that durable
    # authority for graph coloring, then union the live projection so the current
    # room paints immediately even before the next checkpoint.
    found_rooms = set(_observed_static_room_ids(graph))
    found_rooms.update(
        str(v.get("id") or "")
        for v in semantic_live.get("nodes", [])
        if v.get("type") == "room" and str(v.get("id") or "")
    )
    current_room = str(semantic_live.get("current_room") or "")
    if current_room:
        found_rooms.add(current_room)
    found_edges = {(str(e.get("from") or ""), str(e.get("to") or "")) for e in semantic_live.get("edges", []) if e.get("type") == "exit"}
    found_edges |= {(b, a) for a, b in list(found_edges)}
    room_names = {str(v.get("id") or ""): str(v.get("name") or "") for v in semantic_full.get("nodes", []) if v.get("type") == "room"}
    catalog = _dashboard_object_catalog(graph)
    # Do not key structural objects globally by printed name.  Different Z
    # objects may legally share the same display name, and doing so fans one
    # object's runtime location into every same-named structural row.  Resolve
    # canonical Graphviz rows within their exact origin room instead.
    catalog_state_by_z = {
        str(v.get("z_object_id") or ""): _catalog_object_state(graph, v)
        for v in catalog
        if str(v.get("z_object_id") or "")
    }

    # Runtime room placement is separate from canonical origin.  Static
    # Graphviz object rows are geometry placeholders only.  Never rebuild a
    # runtime room identity from its printed title: same-named rooms are common
    # in mazes and other repeated-location structures.
    room_ids_by_printed_name: dict[str, list[str]] = {}
    for rid, printed_name in room_names.items():
        key = _normalized_object_name(printed_name).casefold()
        if key:
            room_ids_by_printed_name.setdefault(key, []).append(rid)

    room_items: dict[str, list[dict[str, Any]]] = {}
    for item in catalog:
        rid = str(item.get("origin_room_id") or "")
        if rid:
            room_items.setdefault(rid, []).append(item)

    # Exact runtime observations are the only safe presentation authority for
    # structural object rows in repeated-title rooms.  A canonical object may
    # have a structural origin, but that is not evidence that it is currently
    # visible in every room that happens to print the same title (for example,
    # a maze).  Keep observations keyed by exact structural room ID.
    exact_observed_names_by_room: dict[str, list[str]] = {}
    for observation in (((graph.get("logistics") or {}).get("state_object_observations") or {}).values()):
        observation_room_id = str(observation.get("structural_room_id") or "").strip()
        if not observation_room_id:
            continue
        bucket = exact_observed_names_by_room.setdefault(observation_room_id, [])
        for observed_name in _presentation_room_visible_names(observation):
            normalized = _normalized_object_name(str(observed_name or ""))
            if normalized and all(not _name_matches(normalized, prior) for prior in bucket):
                bucket.append(normalized)

    # Last-known runtime placement is the best map authority for movable
    # semantic actors/resources.  Build a room->role index so badges show where
    # Characters/Plants/Fluids/etc. are now known to be, rather than only where
    # the compiler originally parented them.
    runtime_semantic_roles_by_room: dict[str, set[str]] = defaultdict(set)
    for item in catalog:
        state = _catalog_object_state(graph, item)
        location_room_id = str(state.get('location_room_id') or '').strip()
        if not location_room_id:
            continue
        role = str(item.get('semantic_role') or _object_role_for_name(graph, str(item.get('name') or '')) or 'object')
        role = {'fluid':'liquid','portal_candidate':'portal','edible':'food'}.get(role, role)
        if role in {'character','plant','liquid','currency','container','vehicle','portal','device','food','light','fixture'}:
            runtime_semantic_roles_by_room[location_room_id].add(role)

    # Recompute room semantics every time the dashboard is written.  The role
    # therefore changes color immediately when newly learned evidence turns an
    # ordinary room into a progression edge, maze, hub, terminal, or orphaned.
    room_roles = classify_room_roles(graph, observed=found_rooms)
    portal_regions = _derive_portal_region_graph(graph)
    portal_room_ids = set(str(v) for v in portal_regions.get("portal_room_ids", []))
    portal_pairs = {
        (str(edge.get("from_room") or ""), str(edge.get("to_room") or ""))
        for edge in portal_regions.get("edges", [])
    }
    portal_pairs |= {(b, a) for a, b in list(portal_pairs)}

    # Recolor nodes and attach object status text beneath the room name.
    for group in root.findall('.//svg:g[@class="node"]', ns):
        title = group.find('svg:title', ns)
        node_id = (title.text or "") if title is not None else ""
        if not node_id:
            continue
        role_info = room_roles.get(node_id) or {"role": "ordinary", "color": ROOM_ROLE_COLORS["ordinary"]}
        role_name = str(role_info.get("role") or "ordinary")
        discovered_room = node_id in found_rooms
        is_maze = bool(role_info.get("maze_like")) or role_name == "maze"
        is_orphaned = bool(role_info.get("orphaned_flag")) or role_name == "orphaned"
        is_portal_room = bool(role_info.get("portal_room")) or node_id in portal_room_ids

        # Map fill communicates traversal state only. Hub/terminal are internal
        # planner hints and are intentionally rendered as ordinary visited rooms.
        if discovered_room and role_name == "edge":
            map_state = "edge"
        elif discovered_room and role_name == "progression":
            map_state = "frontier"
        elif discovered_room and role_name == "completed":
            map_state = "completed"
        elif discovered_room:
            map_state = "visited"
        else:
            map_state = "unvisited"
        fill_color = ROOM_MAP_COLORS[map_state]
        room_text = "#ffffff" if discovered_room and map_state in {"visited","edge","frontier","completed"} else "#475569"
        # The Graph and Map State legend promise a visible color for every room
        # state, including Unvisited.  Fill therefore always communicates the
        # current traversal state.  Special geography is orthogonal and appears
        # only in the outline below.
        fill = fill_color
        fill_opacity = "1"

        # Maze, Portal and Orphaned are orthogonal geography flags. Their outline
        # never steals the fill that tells us whether the room is
        # visited/edge/frontier/completed.
        if is_orphaned:
            stroke = ROOM_MAP_COLORS["orphaned"]
            stroke_width = "4.0"
            dash = "8,5"
        elif is_portal_room:
            # Portal identity is carried by the outline; the fill remains free
            # to show EDGE/frontier/completed state.
            stroke = ROOM_MAP_COLORS["portal"]
            stroke_width = "4.2"
            dash = ""
        elif is_maze:
            stroke = ROOM_MAP_COLORS["maze"]
            stroke_width = "3.2"
            dash = "6,4"
        else:
            stroke = fill_color if discovered_room else ROOM_MAP_COLORS["unvisited"]
            stroke_width = "1.8"
            dash = ""

        group.set("data-room-role", role_name)
        group.set("data-map-state", map_state)
        group.set("data-room-maze", "true" if is_maze else "false")
        group.set("data-room-orphaned", "true" if is_orphaned else "false")
        group.set("data-room-portal", "true" if is_portal_room else "false")
        group.set("data-room-discovered", "true" if discovered_room else "false")

        # Portal rooms are deliberately larger and a different shape. Graphviz
        # normally gives rooms an ellipse; replace that presentation geometry
        # with a 12-sided portal plate 28% larger while leaving text/layout
        # coordinates untouched.
        if is_portal_room:
            ellipse = group.find('svg:ellipse', ns)
            if ellipse is not None:
                cx = float(ellipse.get('cx') or 0.0)
                cy = float(ellipse.get('cy') or 0.0)
                rx = float(ellipse.get('rx') or 1.0) * 1.28
                ry = float(ellipse.get('ry') or 1.0) * 1.28
                points = []
                for k in range(12):
                    angle = (2.0 * math.pi * k / 12.0)
                    points.append(f"{cx + math.cos(angle)*rx:.3f},{cy + math.sin(angle)*ry:.3f}")
                plate = ET.Element("{http://www.w3.org/2000/svg}polygon", {"points": " ".join(points)})
                children = list(group)
                insert_index = children.index(ellipse)
                group.remove(ellipse)
                group.insert(insert_index, plate)
            else:
                polygon = group.find('svg:polygon', ns)
                if polygon is not None:
                    pts = []
                    for token in str(polygon.get('points') or '').split():
                        if ',' not in token:
                            continue
                        xraw, yraw = token.split(',', 1)
                        try:
                            pts.append((float(xraw), float(yraw)))
                        except ValueError:
                            pass
                    if pts:
                        cx = sum(x for x, _ in pts) / len(pts)
                        cy = sum(y for _, y in pts) / len(pts)
                        polygon.set('points', ' '.join(
                            f"{cx + (x-cx)*1.28:.3f},{cy + (y-cy)*1.28:.3f}"
                            for x, y in pts
                        ))
        for shape in list(group.findall('svg:polygon', ns)) + list(group.findall('svg:ellipse', ns)) + list(group.findall('svg:path', ns)):
            shape.set('fill', fill)
            shape.set('fill-opacity', fill_opacity)
            shape.set('stroke', stroke)
            shape.set('stroke-width', stroke_width)
            if dash:
                shape.set('stroke-dasharray', dash)
            else:
                shape.attrib.pop('stroke-dasharray', None)
        texts = group.findall('svg:text', ns)
        for index, text in enumerate(texts):
            raw_text = re.sub(r"^\s*[\u2022\u00b7]\s*", "", str(text.text or "")).strip()
            if index == 0:
                text.set('fill', room_text)
                text.set('font-weight', 'normal')
            else:
                # Structural IDs are metadata, not object rows.  Keep them as
                # readable as the room title on discovered/current purple nodes.
                if raw_text.startswith('ID:'):
                    # Structural room IDs are part of the room heading, not an
                    # object-status row. On discovered purple rooms they must
                    # use the same high-contrast white as the title.
                    text.set('fill', room_text)
                    text.set('font-weight', 'normal')
                    continue

                canonical_name = _normalized_object_name(raw_text)
                room_candidates = [
                    candidate for candidate in room_items.get(node_id, [])
                    if _name_matches(str(candidate.get('name') or ''), canonical_name)
                ]
                item = room_candidates[0] if len(room_candidates) == 1 else None
                zid = str((item or {}).get('z_object_id') or '')
                state = catalog_state_by_z.get(zid, {'status': 'not_found', 'location': '', 'location_room_id': None})
                status = str(state.get('status') or 'not_found')
                location = str(state.get('location') or '')
                location_room_id = str(state.get('location_room_id') or '').strip()
                origin_room_id = str((item or {}).get('origin_room_id') or '')

                # The row exists because Graphviz laid out the canonical origin.
                # For a uniquely named room, that remains useful neutral
                # pre-discovery context.  For repeated printed titles, however,
                # structural origin is not sufficient presentation evidence: it
                # used to smear gray object rows across every same-named room.
                # In that case require either exact runtime placement or an
                # exact-room observation keyed by structural room ID.
                printed_key = _normalized_object_name(room_names.get(node_id, '')).casefold()
                matching_room_ids = room_ids_by_printed_name.get(printed_key, [])
                repeated_title = len(matching_room_ids) > 1
                observed_here = any(
                    _name_matches(canonical_name, observed_name)
                    for observed_name in exact_observed_names_by_room.get(node_id, [])
                )
                present_here = status == 'not_found' and (not repeated_title or observed_here)
                display_status = 'found' if status == 'not_found' and observed_here else status
                if status in {'found', 'cache'}:
                    if location_room_id:
                        present_here = location_room_id == node_id
                    elif location and not repeated_title:
                        matching_ids = room_ids_by_printed_name.get(
                            _normalized_object_name(location).casefold(), []
                        )
                        present_here = len(matching_ids) == 1 and matching_ids[0] == node_id
                    else:
                        present_here = False
                if present_here:
                    text.text = raw_text
                    item_role = str((item or {}).get('semantic_role') or _object_role_for_name(graph, canonical_name))
                    text.set('fill', object_type_color(item_role))
                    if item_role == 'character':
                        try:
                            tx = float(text.get('x', '0')); ty = float(text.get('y', '0'))
                            font_size = float(text.get('font-size', '12'))
                            width = max(34.0, len(raw_text) * font_size * 0.62 + 12.0)
                            rect = ET.Element('{http://www.w3.org/2000/svg}rect', {
                                'x': f'{tx-width/2:.1f}', 'y': f'{ty-font_size*.86:.1f}',
                                'width': f'{width:.1f}', 'height': f'{font_size*1.18:.1f}',
                                'rx': '3', 'ry': '3', 'class': 'character-label-background',
                            })
                            group.insert(list(group).index(text), rect)
                        except (TypeError, ValueError):
                            pass

        # Compact semantic badges use the same colors as Inventory/Objects.
        # They make important actors/resources visible even when the graph is
        # zoomed out far enough that individual object labels are unreadable.
        semantic_roles = []
        badge_role_source = list(role_info.get('semantic_roles') or []) + sorted(runtime_semantic_roles_by_room.get(node_id, set()))
        for raw_role in badge_role_source:
            normalized_role = {'fluid':'liquid','portal_candidate':'portal','edible':'food'}.get(str(raw_role), str(raw_role))
            if normalized_role in {'character','plant','liquid','currency','container','vehicle','portal','device','food','light','fixture'} and normalized_role not in semantic_roles:
                semantic_roles.append(normalized_role)
        if semantic_roles:
            polygon = group.find('svg:polygon', ns)
            if polygon is not None and polygon.get('points'):
                coords=[]
                for token in polygon.get('points','').split():
                    try:
                        x_s,y_s=token.split(',',1); coords.append((float(x_s),float(y_s)))
                    except Exception:
                        pass
                if coords:
                    max_x=max(x for x,_ in coords); min_y=min(y for _,y in coords)
                    badge_y=min_y + 8.0
                    for badge_index, semantic_role in enumerate(semantic_roles[:6]):
                        badge_x=max_x - 8.0 - badge_index*13.0
                        ET.SubElement(group,'{http://www.w3.org/2000/svg}circle',{'cx':f'{badge_x:.1f}','cy':f'{badge_y:.1f}','r':'5.5','fill':object_type_color(semantic_role),'stroke':'#ffffff','stroke-width':'1.2','class':'semantic-badge','data-object-role':semantic_role})
                else:
                    # Keep the SVG geometry slot but remove the false location
                    # claim. Current location is shown in the sidebar and, for
                    # another room, by a live overlay on that destination node.
                    text.text = ''
                    text.set('fill', 'none')
                text.set('font-weight', 'normal')
        # The finalized dungeon-map room contents are authoritative for what
        # must be visible in the rendered room box.  Canonical Graphviz geometry
        # only reserves rows for the takeable-object catalog, so fixed actors,
        # fixtures, and even discovered characters at their original room can
        # otherwise be absent from the node despite already appearing in
        # dungeon_map.json.  Append every desired room-content name that is not
        # already visibly represented by a canonical Graphviz text row.  This
        # preserves the fixed layout while making the rendered room contents
        # exactly follow the same source used by dungeon_map.json.
        visible_names: set[str] = set()
        for text in texts[1:]:
            rendered_name = _normalized_object_name(
                re.sub(r"^\s*[\u2022\u00b7]\s*", "", str(text.text or "")).strip()
            )
            if rendered_name:
                visible_names.add(rendered_name.casefold())

        desired_room_name = room_names.get(node_id, "")
        missing_here: list[tuple[str, dict[str, str]]] = []
        for desired_name in _map_room_object_names(graph, desired_room_name, node_id):
            canonical_name = _normalized_object_name(desired_name)
            key = canonical_name.casefold()
            if not canonical_name or key in visible_names:
                continue
            exact_candidates = [
                candidate for candidate in room_items.get(node_id, [])
                if _name_matches(str(candidate.get("name") or ""), canonical_name)
            ]
            exact_item = exact_candidates[0] if len(exact_candidates) == 1 else None
            exact_zid = str((exact_item or {}).get("z_object_id") or "")
            state = catalog_state_by_z.get(exact_zid) if exact_zid else None
            if state is None:
                observed_here = any(
                    _name_matches(canonical_name, observed_name)
                    for observed_name in exact_observed_names_by_room.get(node_id, [])
                )
                printed_key = _normalized_object_name(desired_room_name).casefold()
                repeated_title = len(room_ids_by_printed_name.get(printed_key, [])) > 1
                if repeated_title and not observed_here:
                    # Never create a gray structural-only object claim in a
                    # repeated-title room.  Exact runtime evidence must identify
                    # which structural room actually contains it.
                    continue
                state = {
                    "status": "found" if observed_here else "not_found",
                    "location": desired_room_name,
                    "location_room_id": node_id if observed_here else None,
                }
            missing_here.append((canonical_name, state))
            visible_names.add(key)

        if texts and missing_here:
            anchor = texts[-1]
            try:
                x = float(anchor.get('x', texts[0].get('x', '0')))
                y = float(anchor.get('y', texts[0].get('y', '0')))
            except ValueError:
                x = y = 0.0
            for offset, (live_name, live_state) in enumerate(missing_here, start=1):
                moved_text = ET.SubElement(group, '{http://www.w3.org/2000/svg}text', {
                    'x': str(x),
                    'y': str(y + 15 * offset),
                    'text-anchor': 'middle',
                    'font-family': 'Helvetica,sans-Serif',
                    'font-size': '12',
                    'fill': _object_status_color(live_state.get('status', 'not_found')),
                })
                moved_text.text = f'\u2022 {live_name}'
                live_role = str(_object_role_for_name(graph, live_name) or 'object')
                if live_role == 'character':
                    font_size = 12.0
                    width = max(34.0, len(live_name) * font_size * 0.62 + 18.0)
                    rect = ET.Element('{http://www.w3.org/2000/svg}rect', {
                        'x': f'{x-width/2:.1f}', 'y': f'{(y + 15 * offset)-font_size*.86:.1f}',
                        'width': f'{width:.1f}', 'height': f'{font_size*1.18:.1f}',
                        'rx': '3', 'ry': '3', 'class': 'character-label-background',
                    })
                    group.insert(list(group).index(moved_text), rect)

        # Final presentation-level guard: canonical Graphviz rows and the
        # authoritative room-content overlay are independent render sources.
        # They may occasionally both claim the same logical object (for
        # example, a container that already had a preallocated canonical row).
        # The graph/logistics model still contains one object; suppress duplicate
        # visible labels after composition so a logical room item renders once.
        rendered_object_names: set[str] = set()
        for index, text in enumerate(group.findall('svg:text', ns)):
            if index == 0:
                continue
            raw_label = re.sub(r"^\s*[\u2022\u00b7]\s*", "", str(text.text or "")).strip()
            object_key = _normalized_object_name(raw_label).casefold()
            if not object_key:
                continue
            if object_key in rendered_object_names:
                text.text = ''
                text.set('fill', 'none')
                continue
            rendered_object_names.add(object_key)

    # Recolor connections while preserving Graphviz paths and arrow geometry.
    for group in root.findall('.//svg:g[@class="edge"]', ns):
        title = group.find('svg:title', ns)
        edge_title = (title.text or "") if title is not None else ""
        parts = edge_title.split('->', 1)
        is_found = len(parts) == 2 and (parts[0], parts[1]) in found_edges
        is_portal_connection = len(parts) == 2 and (parts[0], parts[1]) in portal_pairs
        color = ROOM_MAP_COLORS["portal"] if is_portal_connection else ('#7e22ce' if is_found else '#707070')
        group.set("data-portal-connection", "true" if is_portal_connection else "false")
        for elem in list(group.findall('svg:path', ns)) + list(group.findall('svg:polygon', ns)) + list(group.findall('svg:polyline', ns)):
            elem.set('stroke', color)
            if elem.tag.endswith('polygon'):
                elem.set('fill', color)
        for text in group.findall('svg:text', ns):
            text.set('fill', color)

    # Read Graphviz viewBox, then wrap its graph to the right of a live object ledger.
    vb = [float(v) for v in (root.get('viewBox') or '0 0 1000 1000').split()]
    _, _, graph_w, graph_h = vb
    # Live dashboard typography is intentionally oversized for inspection on
    # high-resolution displays. Keep every list/header/prompt font at 4x the
    # previous dashboard size and scale the sidebar geometry with it so columns
    # do not collide or clip. The graph geometry itself remains unchanged.
    ui_scale = 4.0
    # Command/response live exclusively inside Explorer Status; keep only a
    # small top margin instead of reserving a transcript header band.
    header_h = 28.0 * ui_scale
    grammar_w = 1180.0 * ui_scale
    ledger_w = 1880.0 * ui_scale
    # Locations and Objects are parallel ledgers. Keeping them side-by-side
    # prevents the complete structural location catalog from adding its full
    # height above the object catalog.
    locations_w = ledger_w
    objects_w = ledger_w
    puzzles_w = ledger_w
    sidebar_w = grammar_w + locations_w + objects_w + puzzles_w
    row_h = 42.0 * ui_scale

    _coalesce_item_ledger(graph)
    logistics = _ensure_logistics(graph)
    item_records = list(logistics.get("items", {}).values())

    # The sidebar is the union of the full canonical Z-derived takeable catalog
    # and runtime-only objects.  Unfound canonical objects must remain visible.
    ledger_by_z = {
        str(rec.get("z_object_id") or ""): rec
        for rec in item_records if rec.get("z_object_id")
    }
    display_records: list[dict[str, Any]] = []
    seen_display: set[str] = set()
    seen_display_zids: set[str] = set()

    for item in catalog:
        name = _normalized_object_name(str(item.get("name") or ""))
        if not name:
            continue
        item_zid = str(item.get("z_object_id") or "")
        rec = ledger_by_z.get(item_zid) if item_zid else None
        if rec is None and not item_zid:
            rec = next(
                (
                    r for r in item_records
                    if not str(r.get("z_object_id") or "")
                    and _name_matches(str(r.get("name") or ""), name)
                ),
                None,
            )
        if rec is None:
            state = _catalog_object_state(graph, item)
            rec = {
                "name": name,
                "z_object_id": item.get("z_object_id"),
                "status": state.get("status", "not_found"),
                "location": state.get("location") or item.get("origin_room") or "not found",
                "is_container": str(item.get("semantic_role") or "") == "container",
            }
        else:
            rec = dict(rec)
            if str(item.get("semantic_role") or "") == "container":
                rec["is_container"] = True
        key = name.casefold()
        zid = str(rec.get("z_object_id") or item.get("z_object_id") or "")
        if key not in seen_display and (not zid or zid not in seen_display_zids):
            seen_display.add(key)
            if zid:
                seen_display_zids.add(zid)
            display_records.append(rec)

    for rec in item_records:
        name = _normalized_object_name(str(rec.get("name") or ""))
        zid = str(rec.get("z_object_id") or "")
        if name and name.casefold() not in seen_display and (not zid or zid not in seen_display_zids):
            seen_display.add(name.casefold())
            if zid:
                seen_display_zids.add(zid)
            display_records.append(dict(rec))

    structural_role_by_z = {
        str(node.get("id") or ""): str(node.get("semantic_role") or "object")
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("id") or "")
    }

    # Purpose: Record role.
    def record_role(rec: dict[str, Any]) -> str:
        """Record role as durable semantic/runtime evidence."""
        explicit = str(rec.get("semantic_role") or "")
        if explicit:
            return explicit
        return structural_role_by_z.get(str(rec.get("z_object_id") or ""), "object")

    # Locations are a first-class world list, separate from objects. Structural
    # Z rooms are authoritative; runtime discoveries only update their state.
    # Reuse the location projection computed above; rebuilding it would repeat
    # both full and player semantic graph scans during every major render.
    # Use the persisted split ledger rather than regenerating a transient list.
    # Solved rows are cumulative and therefore must survive after their live
    # obstruction evidence disappears.
    unsolved_puzzle_rows = [dict(p) for p in graph.get("unsolved_puzzles", []) or [] if isinstance(p, dict)]
    solved_puzzle_rows = [dict(p) for p in graph.get("solved_puzzles", []) or [] if isinstance(p, dict)]
    if not unsolved_puzzle_rows and not solved_puzzle_rows:
        _refresh_first_class_puzzles(graph)
        unsolved_puzzle_rows = [dict(p) for p in graph.get("unsolved_puzzles", []) or [] if isinstance(p, dict)]
        solved_puzzle_rows = [dict(p) for p in graph.get("solved_puzzles", []) or [] if isinstance(p, dict)]
    puzzle_rows = unsolved_puzzle_rows + solved_puzzle_rows

    # Puzzle names can be substantially longer now that they include both the
    # source location and blocked destination. Wrap them inside the NAME column
    # instead of allowing the text to run underneath TYPE / STATE. The same
    # wrapped-line count drives row height, so wrapped names never collide with
    # the following puzzle row.
    # Purpose: Handle puzzle name lines for this operation.
    def puzzle_name_lines(value: str) -> list[str]:
        """Handle puzzle name lines for this stage of the Interactive Fiction pipeline."""
        text = re.sub(r"\s+", " ", str(value or "")).strip()
        if not text:
            return [""]
        # NAME spans x=54..720 at 30*ui_scale. Helvetica's average glyph is
        # roughly 0.52em; 40 characters is a conservative visual fit.
        max_chars = 40
        words = text.split(" ")
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if len(candidate) <= max_chars or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
        return lines or [text]

    unsolved_puzzle_display_rows = [(puzzle, puzzle_name_lines(str(puzzle.get("name") or ""))) for puzzle in unsolved_puzzle_rows]
    solved_puzzle_display_rows = [(puzzle, puzzle_name_lines(str(puzzle.get("name") or ""))) for puzzle in solved_puzzle_rows]
    puzzle_display_rows = unsolved_puzzle_display_rows + solved_puzzle_display_rows

    # One object ledger, one type column. Containers, characters, fixtures,
    # portals, supporters, devices, food, and ordinary objects are all rows in
    # this single list; TYPE is the classification. Container contents remain
    # visible as state detail rather than requiring a second container panel.
    location_name_keys = {str(loc.get("name") or "").casefold() for loc in location_rows}
    object_rows: list[tuple[dict[str, Any], list[str]]] = []
    for rec in display_records:
        name = _normalized_object_name(str(rec.get("name") or ""))
        if not name or name.casefold() in location_name_keys or record_role(rec) == "room":
            continue
        contents = [
            _normalized_object_name(str(child.get("name") or ""))
            for child in item_records
            if child.get("status") == "contained"
            and _name_matches(str(child.get("container") or ""), name)
        ]
        object_rows.append((rec, contents))

    # Render room/object ledgers as semantic sections rather than one enormous
    # mixed table.  The type order mirrors the legends, while state priority is
    # local to each section: things the player currently carries are first,
    # followed by other known/found things, then historical/exhausted states,
    # with structurally known-but-unseen entries last.  This changes only the
    # diagnostic presentation order; the logistics ledger and scheduler retain
    # their existing identities and priorities.
    object_type_order = [
        "character", "plant", "liquid", "currency", "container", "vehicle", "portal",
        "food", "light", "readable", "tool", "weapon", "wearable", "treasure",
        "fixture", "supporter", "object",
    ]
    object_role_alias = {
        "fluid": "liquid", "portal_candidate": "portal", "device": "fixture",
        "edible": "food",
    }
    object_state_priority = {
        "inventory": 0, "contained": 1, "found": 2, "cache": 3,
        "consumed": 4, "destroyed": 5, "not_found": 9,
    }

    # Purpose: Handle display object role for this operation.
    def display_object_role(rec: dict[str, Any]) -> str:
        """Handle display object role for this stage of the Interactive Fiction pipeline."""
        role = str(record_role(rec) or "object")
        return object_role_alias.get(role, role if role in object_type_order else "object")

    object_sections: list[tuple[str, list[tuple[dict[str, Any], list[str]]]]] = []
    for role in object_type_order:
        rows = [row for row in object_rows if display_object_role(row[0]) == role]
        if not rows:
            continue
        rows.sort(key=lambda row: (
            object_state_priority.get(str(row[0].get("status") or "not_found"), 7),
            str(row[0].get("name") or "").casefold(),
        ))
        object_sections.append((role, rows))

    room_role_order = ["edge", "progression", "maze", "orphaned", "terminal", "ordinary", "completed", "hub"]
    room_state_priority = {"current": 0, "discovered": 1, "unvisited": 9}
    location_sections: list[tuple[str, list[dict[str, Any]]]] = []
    for role in room_role_order:
        rows = [
            loc for loc in location_rows
            if str((room_roles.get(str(loc.get("id") or loc.get("room_id") or "")) or {}).get("role") or "ordinary") == role
        ]
        if not rows:
            continue
        rows.sort(key=lambda loc: (
            room_state_priority.get(str(loc.get("status") or "unvisited"), 7),
            str(loc.get("name") or "").casefold(),
        ))
        location_sections.append((role, rows))

    grammar_rows: list[str] = []
    grammar_node = next((node for node in graph.get("nodes", []) if node.get("type") == "parser_grammar"), None)
    if grammar_node:
        for verb_rec in grammar_node.get("verbs", []):
            aliases = [str(v) for v in verb_rec.get("aliases", []) if str(v).strip()]
            if not aliases:
                continue
            verb_label = "/".join(aliases[:4])
            forms: list[str] = []
            for line in verb_rec.get("lines", []):
                for form in line.get("forms", []):
                    form = str(form or "").strip()
                    if form and form not in forms:
                        forms.append(form)
            if forms:
                for form in forms:
                    grammar_rows.append(f"{verb_label} {form}".strip())
            else:
                grammar_rows.append(verb_label)

    section_gap = 58.0 * ui_scale
    semantic_section_header_h = 54.0 * ui_scale
    locations_h = 94.0 * ui_scale + max(1, len(location_rows)) * row_h + len(location_sections) * semantic_section_header_h
    objects_h = 94.0 * ui_scale + max(1, len(object_rows)) * row_h + len(object_sections) * semantic_section_header_h
    explorer_status_h = 690.0 * ui_scale
    unsolved_puzzle_rows_h = sum(max(row_h, len(lines) * 36.0 * ui_scale) for _, lines in unsolved_puzzle_display_rows)
    solved_puzzle_rows_h = sum(max(row_h, len(lines) * 36.0 * ui_scale) for _, lines in solved_puzzle_display_rows)
    puzzle_section_headers_h = 2 * (112.0 * ui_scale)
    puzzle_sections_h = max(row_h, unsolved_puzzle_rows_h) + max(row_h, solved_puzzle_rows_h) + puzzle_section_headers_h
    puzzles_h = explorer_status_h + puzzle_sections_h
    # Locations and Objects are independent semantic ledgers. Successful
    # containment combinations remain persisted for crawler reasoning, but are
    # intentionally not rendered: that diagnostic list grows without bound and
    # is not useful in the live dashboard once compatibility has been learned.
    ledger_h = max(locations_h, objects_h, puzzles_h)
    grammar_h = 74.0 * ui_scale + max(1, len(grammar_rows)) * (34.0 * ui_scale)
    # The topology itself is intentionally rendered at 2x visual size inside
    # the dashboard.  This scales only the live presentation wrapper; the
    # canonical Graphviz layout and coordinates remain unchanged.
    graph_visual_scale = 2.0
    scaled_graph_w = graph_w * graph_visual_scale
    scaled_graph_h = graph_h * graph_visual_scale
    content_h = max(scaled_graph_h, ledger_h, grammar_h)
    dashboard_w = sidebar_w + scaled_graph_w
    dashboard_h = header_h + content_h

    dashboard = ET.Element('{http://www.w3.org/2000/svg}svg', {
        'width': f'{dashboard_w:.0f}pt', 'height': f'{dashboard_h:.0f}pt',
        'viewBox': f'0 0 {dashboard_w:.2f} {dashboard_h:.2f}',
    })
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}rect', {'x':'0','y':'0','width':str(dashboard_w),'height':str(dashboard_h),'fill':'white'})
    # Grammar column: parser grammar recovered directly from the story file.
    # This is intentionally the left-most vertical column so the grammar is
    # visible alongside every live traversal frame, not hidden in JSON.
    grammar_x = 28.0 * ui_scale
    grammar_y = header_h + 38.0 * ui_scale
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(grammar_x),'y':str(grammar_y),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(30*ui_scale),'font-weight':'bold','fill':'#111111'}).text = 'Grammar:'
    grammar_y += 44.0 * ui_scale
    if not grammar_rows:
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(grammar_x + 26 * ui_scale),'y':str(grammar_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(25*ui_scale),'fill':'#707070'}).text = '\u2014 no parser grammar recovered \u2014'
    else:
        for grammar_line in grammar_rows:
            display = grammar_line if len(grammar_line) <= 78 else grammar_line[:77] + '\u2026'
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(grammar_x + 26 * ui_scale),'y':str(grammar_y),'font-family':'Menlo,monospace',
                           'font-size':str(22*ui_scale),'fill':'#333333'}).text = display
            grammar_y += 34.0 * ui_scale
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                  {'x1':str(grammar_w - 18 * ui_scale),'y1':str(header_h),'x2':str(grammar_w - 18 * ui_scale),
                   'y2':str(dashboard_h),'stroke':'#d0d0d0','stroke-width':str(2*ui_scale)})

    # Locations and Objects sit side-by-side beneath the header. Each ledger is
    # divided into semantic-type sections and each section is sorted by state.
    # Successful containment combinations are deliberately omitted from the
    # dashboard; they remain available to crawler reasoning in the checkpoint.
    locations_x = grammar_w
    objects_x = grammar_w + locations_w
    puzzles_x = grammar_w + locations_w + objects_w
    locations_y = header_h + 38 * ui_scale
    objects_y = header_h + 38 * ui_scale
    puzzles_y = header_h + 38 * ui_scale

    # Purpose: Handle state for record for this operation.
    def state_for_record(rec: dict[str, Any]) -> tuple[str, str]:
        """Handle state for record for this stage of the Interactive Fiction pipeline."""
        status = str(rec.get('status') or 'not_found')
        location = str(rec.get('location') or '')
        if status == 'contained':
            location = f"in: {rec.get('container') or 'container'}"
        return status, location

    # Locations column. Rooms are grouped by their current dynamic semantic
    # role. A role may change while the crawl runs; the next major render moves
    # the row into the corresponding section, while heartbeat recoloring updates
    # the graph node itself between major renders. Within each role, current
    # comes first, then discovered, then unvisited.
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(locations_x + 28 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(30*ui_scale),'font-weight':'bold','fill':'#111111'}).text = 'Locations:'
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(locations_x + 1080 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#1677ff'}).text = 'STATE'
    locations_y += 78 * ui_scale
    room_role_labels = {
        'edge': 'Edge / unexplored exit',
        'progression': 'Progression', 'hub': 'Visited', 'maze': 'Maze',
        'orphaned': 'Orphaned', 'terminal': 'Terminal',
        'ordinary': 'Ordinary', 'completed': 'Completed',
    }
    if not location_sections:
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(locations_x + 54 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(27*ui_scale),'fill':'#707070'}).text = '\u2014'
        locations_y += row_h
    else:
        for section_role, section_rows in location_sections:
            section_color = ROOM_ROLE_COLORS.get(section_role, ROOM_ROLE_COLORS['ordinary'])
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(locations_x + 28 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(25*ui_scale),'font-weight':'bold','fill':section_color}).text = room_role_labels.get(section_role, section_role.title())
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                          {'x1':str(locations_x + 28 * ui_scale),'y1':str(locations_y + 10 * ui_scale),
                           'x2':str(locations_x + locations_w - 50 * ui_scale),'y2':str(locations_y + 10 * ui_scale),
                           'stroke':section_color,'stroke-width':str(1.5*ui_scale),'opacity':'0.45'})
            locations_y += semantic_section_header_h
            for loc in section_rows:
                status = str(loc.get('status') or 'unvisited')
                location_id = str(loc.get('id') or loc.get('room_id') or '')
                role_info = room_roles.get(location_id) or {'role': 'ordinary', 'color': ROOM_ROLE_COLORS['ordinary']}
                color = str(role_info.get('color') or ROOM_ROLE_COLORS['ordinary'])
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}circle',
                              {'cx':str(locations_x + 34 * ui_scale),'cy':str(locations_y - 8 * ui_scale),'r':str(8*ui_scale),'fill':color})
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                              {'x':str(locations_x + 54 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                               'font-size':str(30*ui_scale),'fill':color}).text = str(loc.get('name') or '')
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                              {'x':str(locations_x + 1080 * ui_scale),'y':str(locations_y),'font-family':'Helvetica,sans-Serif',
                               'font-size':str(28*ui_scale),'fill':color}).text = status
                locations_y += row_h

    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                  {'x1':str(objects_x - 18 * ui_scale),'y1':str(header_h),'x2':str(objects_x - 18 * ui_scale),
                   'y2':str(dashboard_h),'stroke':'#d0d0d0','stroke-width':str(2*ui_scale)})

    # Objects column. Objects are grouped by semantic type and sorted by state
    # within each section: carried inventory first, then contained/found items,
    # historical terminal states, and finally structurally known-but-unseen
    # objects. This is presentation-only; scheduler ordering is unchanged.
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(objects_x + 28 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(30*ui_scale),'font-weight':'bold','fill':'#111111'}).text = 'Objects:'
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(objects_x + 1080 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#1677ff'}).text = 'LOCATION / STATE'
    objects_y += 78 * ui_scale
    if not object_sections:
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(objects_x + 54 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(27*ui_scale),'fill':'#707070'}).text = '\u2014'
        objects_y += row_h
    else:
        for section_role, section_rows in object_sections:
            section_color = object_type_color(section_role)
            section_label = OBJECT_TYPE_LABELS.get(section_role, section_role.title())
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(objects_x + 28 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(25*ui_scale),'font-weight':'bold','fill':section_color}).text = section_label
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                          {'x1':str(objects_x + 28 * ui_scale),'y1':str(objects_y + 10 * ui_scale),
                           'x2':str(objects_x + objects_w - 50 * ui_scale),'y2':str(objects_y + 10 * ui_scale),
                           'stroke':section_color,'stroke-width':str(1.5*ui_scale),'opacity':'0.45'})
            objects_y += semantic_section_header_h
            for rec, contents in section_rows:
                status, location = state_for_record(rec)
                role = display_object_role(rec)
                color = object_type_color(role)
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}circle',
                              {'cx':str(objects_x + 34 * ui_scale),'cy':str(objects_y - 8 * ui_scale),'r':str(8*ui_scale),'fill':color})
                label = str(rec.get('name') or '')
                if contents:
                    label += f"  [{len(contents)}]"
                    content_label = ", ".join(contents[:4])
                    if len(contents) > 4:
                        content_label += f" +{len(contents)-4}"
                    location = f"{location} / contains: {content_label}" if location else f"contains: {content_label}"
                # Keep explicit status visible even when location is blank. It
                # makes the per-section state sorting inspectable at a glance.
                state_text = status if not location else f"{status} / {location}"
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                              {'x':str(objects_x + 54 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                               'font-size':str(30*ui_scale),'fill':color}).text = label
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                              {'x':str(objects_x + 1080 * ui_scale),'y':str(objects_y),'font-family':'Helvetica,sans-Serif',
                               'font-size':str(28*ui_scale),'fill':color}).text = state_text
                objects_y += row_h

    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                  {'x1':str(puzzles_x - 18 * ui_scale),'y1':str(header_h),'x2':str(puzzles_x - 18 * ui_scale),
                   'y2':str(dashboard_h),'stroke':'#d0d0d0','stroke-width':str(2*ui_scale)})

    # Fixed-size Explorer Status dashboard. This intentionally does not grow
    # with the puzzle list: it is a compact live summary of traversal health and
    # progress, anchored at the top of the Puzzles column.
    analysis = graph.get('analysis', {}) or {}
    static_locations = int(analysis.get('location_count') or analysis.get('structural_room_count') or 0)
    structural_room_ids = {
        str(node.get('id') or '')
        for node in graph.get('nodes', [])
        if node.get('type') == 'object' and node.get('semantic_role') == 'room' and str(node.get('id') or '')
    }
    if structural_room_ids:
        traversed_rooms = len(_observed_static_room_ids(graph) & structural_room_ids)
    else:
        traversed_rooms = len({
            str(node.get('id') or '') for node in semantic_live.get('nodes', [])
            if node.get('type') == 'room' and str(node.get('id') or '')
        })
    puzzle_count = int(analysis.get('puzzle_count') or len(puzzle_rows))
    unsolved_puzzles = int(analysis.get('unsolved_puzzle_count') or len(unsolved_puzzle_rows))
    solved_puzzles = int(analysis.get('solved_puzzle_count') or len(solved_puzzle_rows))
    current_location = room_names.get(current_room) or current_room or 'Unknown'
    explorer_metrics = [
        ('Current Location', current_location),
        ('Attempted actions', int(analysis.get('traversal_attempted_action_count') or 0)),
        ('Traversal states', int(analysis.get('traversal_state_count') or 0)),
        ('Transitions', int(analysis.get('traversal_transition_count') or 0)),
        ('Traversed rooms', f"{traversed_rooms} / {static_locations}"),
        ('Puzzles', f"{unsolved_puzzles} unsolved / {solved_puzzles} solved"),
        ('Dynamic exits resolved', int(analysis.get('runtime_resolved_dynamic_exit_count') or 0)),
        ('Attempts since new room', int(analysis.get('attempts_since_last_room') or 0)),
    ]
    stagnation = str(analysis.get('stagnation_level') or 'normal').lower()
    exploration_status = str(analysis.get('exploration_status') or 'running').lower()
    status_color = '#b91c1c' if stagnation == 'critical' else ('#b45309' if stagnation == 'directed' else '#138a36')
    status_label = f"{exploration_status.upper()} / {stagnation.upper()} STAGNATION"
    panel_x = puzzles_x + 28 * ui_scale
    panel_y = puzzles_y - 18 * ui_scale
    panel_w = puzzles_w - 56 * ui_scale
    panel_h = explorer_status_h - 34 * ui_scale
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}rect',
                  {'x':str(panel_x),'y':str(panel_y),'width':str(panel_w),'height':str(panel_h),
                   'rx':str(18*ui_scale),'fill':'#f8fafc','stroke':'#cbd5e1','stroke-width':str(2*ui_scale)})
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(panel_x + 28 * ui_scale),'y':str(panel_y + 52 * ui_scale),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(30*ui_scale),'font-weight':'bold','fill':'#111111'}).text = 'Explorer Status'
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                  {'x':str(panel_x + 28 * ui_scale),'y':str(panel_y + 96 * ui_scale),'font-family':'Helvetica,sans-Serif',
                   'font-size':str(24*ui_scale),'font-weight':'bold','fill':status_color}).text = status_label
    metric_y = panel_y + 146 * ui_scale
    metric_left_x = panel_x + 28 * ui_scale
    metric_right_x = panel_x + 940 * ui_scale
    for index, (label, value) in enumerate(explorer_metrics):
        col_x = metric_left_x if index < 4 else metric_right_x
        row_index = index if index < 4 else index - 4
        y = metric_y + row_index * 52 * ui_scale
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(col_x),'y':str(y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#475569'}).text = f"{label}:"
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(col_x + 470 * ui_scale),'y':str(y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(24*ui_scale),'font-weight':'bold','fill':'#111111'}).text = str(value)

    # The live command/response exists only inside Explorer Status. Render a
    # compact presentation transcript: strip repeated Frotz score/prompt chrome,
    # preserve meaningful parenthetical/parser lines, wrap to width, deduplicate
    # consecutive text, and hard-cap lines so the fixed panel can never collide
    # with the Puzzles section below it.
    # Purpose: Handle status wrapped lines for this operation.
    def status_wrapped_lines(value: str, max_width: float, max_lines: int, *, response_mode: bool = False) -> list[str]:
        """Handle status wrapped lines for this stage of the Interactive Fiction pipeline."""
        raw = str(value or '').replace('\r\n', '\n').replace('\r', '\n').strip()
        if not raw:
            return ['\u2014']

        if response_mode:
            raw = re.sub(r'\s+>\s+', '\n', raw)
            cleaned_parts: list[str] = []
            score_prefix = re.compile(VISUALIZATION_SCORE_MOVES_PREFIX_PATTERN, re.IGNORECASE)
            for part in raw.split('\n'):
                part = re.sub(r'[ \t]+', ' ', part).strip().lstrip('>').strip()
                if not part:
                    continue
                # Each Frotz chunk may begin with "Room Score: N Moves: N".
                # Remove only that status prefix; keep the actual game prose.
                part = score_prefix.sub('', part, count=1).strip()
                if not part:
                    continue
                # Avoid a duplicated room title directly before normal room prose.
                if current_location and part.casefold().startswith(current_location.casefold() + ' '):
                    remainder = part[len(current_location):].strip()
                    if remainder:
                        cleaned_parts.append(current_location)
                        part = remainder
                cleaned_parts.append(part)
            # Interpreter prompts/newlines are parsing structure, not desired
            # presentation carriage returns. Flatten the cleaned response into one
            # paragraph; the SVG-width wrapper below owns all visual line breaks.
            logical_lines = [' '.join(cleaned_parts)] if cleaned_parts else []
        else:
            logical_lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in raw.split('\n') if line.strip()]

        # Exact adjacent duplication is presentation noise.
        deduped: list[str] = []
        for line in logical_lines:
            if not deduped or line.casefold() != deduped[-1].casefold():
                deduped.append(line)

        # Wrap against SVG-space width, not a guessed character count.  The
        # previous fixed average-character estimate was conservative enough to
        # wrap responses around the middle of the Explorer Status panel.  A
        # lightweight Helvetica width estimate lets normal prose consume the
        # entire available row while retaining deterministic pure-SVG output.
        font_size = 22.0 * ui_scale

        # Purpose: Handle estimated text width for this operation.
        def estimated_text_width(text: str) -> float:
            """Handle estimated text width for this stage of the Interactive Fiction pipeline."""
            units = 0.0
            for ch in text:
                if ch.isspace():
                    units += 0.28
                elif ch in "ilI|!.,:;'`":
                    units += 0.26
                elif ch in "mwMW@#%&":
                    units += 0.82
                elif ch.isupper():
                    units += 0.62
                elif ch.isdigit():
                    units += 0.55
                else:
                    units += 0.50
            return units * font_size

        lines: list[str] = []
        truncated = False
        for logical in deduped:
            words = logical.split(' ')
            line = ''
            for word in words:
                candidate = word if not line else f"{line} {word}"
                if estimated_text_width(candidate) <= max_width:
                    line = candidate
                    continue
                if line:
                    lines.append(line)
                    if len(lines) >= max_lines:
                        truncated = True
                        break
                # A single pathological token can exceed the row. Keep it as a
                # unit rather than silently losing text; ordinary IF prose does
                # not contain such tokens.
                line = word
            if truncated:
                break
            if line:
                lines.append(line)
                if len(lines) >= max_lines and logical != deduped[-1]:
                    truncated = True
                    break

        lines = lines[:max_lines] or ['\u2014']
        if truncated:
            lines[-1] = lines[-1].rstrip(' .\u2026') + '\u2026'
        return lines

    transcript_y = panel_y + 374 * ui_scale
    transcript_x = panel_x + 28 * ui_scale
    transcript_w = panel_w - 56 * ui_scale
    ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}line',
                  {'x1':str(transcript_x),'y1':str(transcript_y - 28 * ui_scale),
                   'x2':str(transcript_x + transcript_w),'y2':str(transcript_y - 28 * ui_scale),
                   'stroke':'#cbd5e1','stroke-width':str(2*ui_scale)})
    for label, value, line_count, response_mode in [
        ('Last Command', command, 1, False),
        ('Last Response', response, 5, True),
    ]:
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(transcript_x),'y':str(transcript_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#475569'}).text = f"{label}:"
        transcript_y += 34 * ui_scale
        # Use the complete drawable width of Explorer Status.  Wrapping is done
        # in SVG units by status_wrapped_lines(), so there is no half-panel
        # character-count approximation.
        transcript_line_width = max(200.0 * ui_scale, transcript_w - 18 * ui_scale)
        for line in status_wrapped_lines(value, transcript_line_width, line_count, response_mode=response_mode):
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(transcript_x + 18 * ui_scale),'y':str(transcript_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(22*ui_scale),'fill':'#111111'}).text = line
            transcript_y += 30 * ui_scale
        transcript_y += 14 * ui_scale

    # The upper Explorer Status summary is heartbeat-owned.  Major renders still
    # create the complete dashboard exactly as before; this overlay gives the
    # one-second writer a deterministic root-level region that can be replaced
    # atomically without touching Graphviz geometry, puzzle lists, or ledgers.
    resume_status = dict((session or {}).get('resume') or {})
    live_status_payload = {
        'current_location': current_location,
        'attempted_actions': int(analysis.get('traversal_attempted_action_count') or resume_status.get('attempt_count') or 0),
        'state_count': int(analysis.get('traversal_state_count') or len(resume_status.get('states') or {})),
        'transition_count': int(analysis.get('traversal_transition_count') or len(resume_status.get('transition_keys') or [])),
        'traversed_rooms': f"{traversed_rooms} / {static_locations}",
        'frontier': len(resume_status.get('queue') or []),
        'fallback': len(resume_status.get('fallback_queue') or []),
        'attempts_since_room': int(analysis.get('attempts_since_last_room') or resume_status.get('attempts_since_last_room') or 0),
        'max_depth': int(resume_status.get('max_depth') or 0),
        'stagnation': stagnation,
        'exploration_status': exploration_status,
    }
    live_status_geometry = {
        'x': panel_x, 'y': panel_y, 'w': panel_w, 'h': panel_h, 'scale': ui_scale,
    }
    dashboard.append(ET.Comment(f' {LIVE_STATUS_BEGIN} '))
    dashboard.append(_live_status_group(live_status_payload, live_status_geometry))
    dashboard.append(ET.Comment(f' {LIVE_STATUS_END} '))

    puzzles_y += explorer_status_h

    # Puzzles column: two explicit ledgers. Unsolved is the current working set;
    # Solved History is cumulative and never shrinks unless the story graph
    # folder itself is deliberately deleted for a clean start.
    # Purpose: Render puzzle section.
    def render_puzzle_section(title: str, rows: list[tuple[dict[str, Any], list[str]]], *, solved_section: bool) -> None:
        """Render puzzle section from presentation data without changing solver state."""
        nonlocal puzzles_y
        heading_color = '#138a36' if solved_section else '#b45309'
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(puzzles_x + 28 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(30*ui_scale),'font-weight':'bold','fill':heading_color}).text = f"{title} ({len(rows)})"
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(puzzles_x + 760 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#1677ff'}).text = 'TYPE / STATE'
        ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                      {'x':str(puzzles_x + 1180 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                       'font-size':str(22*ui_scale),'font-weight':'bold','fill':'#1677ff'}).text = 'BLOCKS / EVIDENCE'
        puzzles_y += 78 * ui_scale
        if not rows:
            empty_text = '\u2014 none solved yet \u2014' if solved_section else '\u2014 no unsolved puzzle evidence \u2014'
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(puzzles_x + 54 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(27*ui_scale),'fill':'#707070'}).text = empty_text
            puzzles_y += row_h
            return
        for puzzle, name_lines in rows:
            solved = str(puzzle.get('status') or '') == 'solved'
            color = '#138a36' if solved else '#b45309'
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}circle',
                          {'cx':str(puzzles_x + 34 * ui_scale),'cy':str(puzzles_y - 8 * ui_scale),'r':str(8*ui_scale),'fill':color})
            for line_index, name_line in enumerate(name_lines):
                ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                              {'x':str(puzzles_x + 54 * ui_scale),
                               'y':str(puzzles_y + line_index * 36 * ui_scale),
                               'font-family':'Helvetica,sans-Serif',
                               'font-size':str(30*ui_scale),'fill':color}).text = name_line
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(puzzles_x + 760 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(25*ui_scale),'font-weight':'bold','fill':color}).text = f"{puzzle.get('kind') or 'puzzle'} / {puzzle.get('status') or '?'}"
            evidence = str(puzzle.get('evidence') or '').replace('\n', ' ').strip()
            detail = f"blocks: {puzzle.get('blocks') or '?'}"
            if puzzle.get('attempts'):
                detail += f" \u00b7 tried {puzzle.get('attempts')}"
            if evidence:
                ellipsis = "\u2026" if len(evidence) > 72 else ""
                detail += f" \u00b7 {evidence[:72]}{ellipsis}"
            ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}text',
                          {'x':str(puzzles_x + 1180 * ui_scale),'y':str(puzzles_y),'font-family':'Helvetica,sans-Serif',
                           'font-size':str(26*ui_scale),'fill':color}).text = detail
            puzzles_y += max(row_h, len(name_lines) * 36 * ui_scale)

    render_puzzle_section('Unsolved Puzzles', unsolved_puzzle_display_rows, solved_section=False)
    puzzles_y += 34 * ui_scale
    render_puzzle_section('Solved History', solved_puzzle_display_rows, solved_section=True)

    graph_holder = ET.SubElement(dashboard, '{http://www.w3.org/2000/svg}g', {
        'id':'cinterforge-graph-view',
        'transform': f'translate({sidebar_w},{header_h}) scale({graph_visual_scale})',
        # Persist the source Graphviz geometry so the detached live graph can be
        # cropped independently of arbitrarily tall compatibility ledgers.
        'data-graph-viewbox': ' '.join(str(v) for v in vb),
    })
    graph_group = root.find('svg:g[@class="graph"]', ns)
    if graph_group is None:
        # Compatibility with product bundles produced while SVG/ifplayer.svg was
        # selected as the frozen world surface.  That graph-only export keeps the
        # original Graphviz <g class="graph"> nested inside the
        # cinterforge-graph-view wrapper.  Runtime must accept that already-frozen
        # geometry rather than invoking Graphviz or failing during app launch.
        graph_group = root.find('.//svg:g[@class="graph"]', ns)
    if graph_group is None:
        raise RuntimeError(f'Canonical Graphviz SVG contains no graph group: {canonical_svg_path}')
    current_node = str((session or {}).get('current_node') or '')
    player_anchor = _svg_room_anchor(graph_group, current_room, ns)
    graph_group.append(ET.Comment(f' {PLAYER_STATE_BEGIN} '))
    graph_group.append(_player_state_group(current_node, current_room, player_anchor))
    graph_group.append(ET.Comment(f' {PLAYER_STATE_END} '))
    graph_holder.append(graph_group)
    target_svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_text = ET.tostring(dashboard, encoding='unicode', xml_declaration=False)
    _write_text_atomic(target_svg_path, '<?xml version="1.0" encoding="utf-8"?>\n' + svg_text)
    return target_svg_path

# Purpose: Return True when a semantic room is not backed by a structural room ID.
def _nonstructural_semantic_room(graph: dict[str, Any], node: dict[str, Any]) -> bool:
    """Return True when a semantic room is not backed by a structural room ID.

    When structural room recovery is available, physical map nodes are exactly
    those recovered structural rooms. Runtime/name-derived locations remain raw
    evidence only and must never become rendered rooms.
    """
    if node.get("type") != "room":
        return False
    structural_ids = {
        str(room.get("id") or "").strip()
        for room in graph.get("nodes", [])
        if room.get("type") == "object"
        and str(room.get("semantic_role") or "") == "room"
        and str(room.get("id") or "").strip()
    }
    if not structural_ids:
        return False
    node_id = str(node.get("id") or "").strip()
    z_id = str(node.get("z_object_id") or "").strip()
    return node_id not in structural_ids and z_id not in structural_ids


# Purpose: Room-only canonical DOT used for the one authoritative Graphviz layout.
def _canonical_room_dot(graph: dict[str, Any]) -> str:
    """Room-only canonical DOT used for the one authoritative Graphviz layout.

    Every takeable structural object is included in its origin room label from
    the beginning so node geometry never changes as traversal discovers it.
    Runtime frames only recolor these existing SVG text rows.
    """
    semantic = semantic_graph_view(graph, player_view=False)
    rendered_rooms = [
        n for n in semantic.get("nodes", [])
        if n.get("type") == "room" and not _nonstructural_semantic_room(graph, n)
    ]
    room_ids = {str(n.get("id") or "") for n in rendered_rooms}
    by_room: dict[str, list[str]] = {}
    for item in _takeable_object_catalog(graph):
        rid = str(item.get("origin_room_id") or "")
        name = str(item.get("name") or "").strip()
        if rid and name:
            by_room.setdefault(rid, []).append(name)
    lines = [
        "digraph CinterForgeIF {",
        '  graph [overlap=false, splines=true, outputorder=edgesfirst, ranksep=1.0, nodesep=0.55];',
        '  node [shape=box, fontname=Helvetica];',
        '  edge [fontname=Helvetica];',
    ]
    for node in rendered_rooms:
        node_id = str(node.get("id") or "")
        display_name = str(node.get("name") or node_id)
        if node_id.startswith("object:"):
            display_name += "\nID: " + node_id
        for object_name in by_room.get(node_id, []):
            display_name += "\n\u2022 " + object_name
        lines.append(f'  "{_dot_escape(node_id)}" [label="{_dot_escape(display_name)}"];')
    # Rendering invariant: one visible connection per unordered room pair.
    # Preserve directionality with arrowheads rather than parallel edges:
    # one-way A -> B renders one arrow; if B -> A also exists, the same single
    # connector renders arrowheads at both ends. Parser/action aliases remain
    # in canonical JSON evidence and never create extra visual connectors.
    pair_directions: dict[tuple[str, str], set[tuple[str, str]]] = {}
    pair_order: list[tuple[str, str]] = []
    for edge in semantic.get("edges", []):
        source, target = str(edge.get("from") or ""), str(edge.get("to") or "")
        if edge.get("type") != "exit" or source not in room_ids or target not in room_ids:
            continue
        if source == target:
            pair = (source, target)
        else:
            pair = tuple(sorted((source, target)))
        if pair not in pair_directions:
            pair_directions[pair] = set()
            pair_order.append(pair)
        pair_directions[pair].add((source, target))
    for pair in pair_order:
        directions = pair_directions[pair]
        if pair[0] == pair[1]:
            source = target = pair[0]
            lines.append(f'  "{_dot_escape(source)}" -> "{_dot_escape(target)}";')
            continue
        a, b = pair
        ab = (a, b) in directions
        ba = (b, a) in directions
        if ab and ba:
            lines.append(f'  "{_dot_escape(a)}" -> "{_dot_escape(b)}" [dir=both];')
        elif ab:
            lines.append(f'  "{_dot_escape(a)}" -> "{_dot_escape(b)}";')
        else:
            lines.append(f'  "{_dot_escape(b)}" -> "{_dot_escape(a)}";')
    lines.append("}")
    return "\n".join(lines) + "\n"


# Purpose: Run Graphviz dot once and persist its room positions for every later view.
def _compute_canonical_graphviz_layout(graph: dict[str, Any]) -> dict[str, Any]:
    """Run Graphviz dot once and persist its room positions for every later view."""
    import re
    dot = resolve_graphviz_dot(required=True)
    dot_text = _canonical_room_dot(graph)
    proc = run_process([dot, "-Tplain"], input=dot_text, text=True, encoding="utf-8", capture_output=True, check=True, env=runtime_tool_environment(dot))
    positions: dict[str, list[float]] = {}
    # Graphviz plain output can legally contain labels ending in a literal
    # backslash.  Parsing the *entire* record with shlex therefore makes room
    # placement depend on label escaping even though we only need the node id
    # and x/y prefix.  Parse just that stable prefix instead.  CinterForge's
    # canonical node ids are token-safe (object:123/state:...), so label text
    # later in the record cannot poison the layout import.
    node_prefix = re.compile(
        r"^node\s+(\S+)\s+([-+0-9.eE]+)\s+([-+0-9.eE]+)(?:\s|$)"
    )
    for raw in proc.stdout.splitlines():
        match = node_prefix.match(raw)
        if not match:
            continue
        try:
            positions[str(match.group(1)).strip('\"')] = [
                float(match.group(2)), float(match.group(3))
            ]
        except ValueError:
            continue
    if not positions:
        # Some Z-machine stories expose no statically recoverable room objects
        # even though runtime traversal can discover their room graph normally.
        # An empty room-only DOT graph is therefore a valid bootstrap state, not
        # a Graphviz failure.  Persist an empty canonical layout and let the
        # existing dynamic-exit refresh rebuild it as soon as traversal learns
        # real room topology.
        semantic_room_count = sum(
            1 for node in semantic_graph_view(graph, player_view=False).get("nodes", [])
            if node.get("type") == "room"
        )
        if semantic_room_count == 0:
            return {
                "engine": "dot",
                "coordinate_units": "graphviz_inches",
                "positions": {},
                "node_count": 0,
                "bootstrap_empty": True,
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }
        raise RuntimeError(
            f"Graphviz canonical layout produced no room positions for {semantic_room_count} semantic rooms"
        )
    return {
        "engine": "dot",
        "coordinate_units": "graphviz_inches",
        "positions": positions,
        "node_count": len(positions),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# Purpose: Handle shared graphviz positions for this operation.
def _shared_graphviz_positions(graph: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """Handle shared graphviz positions for this stage of the Interactive Fiction pipeline."""
    layout = graph.get("graphviz_layout") or {}
    result: dict[str, tuple[float, float]] = {}
    for nid, pos in (layout.get("positions") or {}).items():
        if isinstance(pos, (list, tuple)) and len(pos) >= 2:
            result[str(nid)] = (float(pos[0]), float(pos[1]))
    return result


# Purpose: Render room topology only; traversal is a strict subset of canonical positions.
def graph_to_dot(graph: dict[str, Any], *, session: dict[str, Any] | None = None, player_view: bool = False) -> str:
    """Render room topology only; traversal is a strict subset of canonical positions."""
    semantic = semantic_graph_view(graph, session=session, player_view=player_view)
    current_room = str(semantic.get("current_room") or "")
    positions = _shared_graphviz_positions(graph)
    canonical_room_ids = set(positions)
    visible_room_ids = {
        str(n.get("id") or "") for n in semantic.get("nodes", [])
        if n.get("type") == "room" and not _nonstructural_semantic_room(graph, n)
    }
    if player_view:
        visible_room_ids &= canonical_room_ids
    elif canonical_room_ids:
        visible_room_ids = canonical_room_ids
    logistics = graph.get("logistics", {})
    inventory = []
    if session:
        for v in session.get("inventory", []):
            if str(v).strip():
                inventory.append(str(v).strip())
    lines = [
        "digraph CinterForgeIF {",
        '  graph [layout=neato, overlap=false, splines=true, outputorder=edgesfirst];',
        '  node [shape=box, fontname=Helvetica, pin=true];',
        '  edge [fontname=Helvetica];',
    ]
    for node in semantic.get("nodes", []):
        if node.get("type") != "room":
            continue
        node_id = str(node.get("id") or "")
        if node_id not in visible_room_ids or node_id not in positions:
            continue
        display_name = str(node.get("name") or node_id)
        cache = _cache_for_room(logistics, display_name)
        room_items = _map_room_object_names(graph, display_name, node_id)
        if cache is not None:
            display_name += f"\\n[{str(cache.get('cache_id') or 'cache').upper()}]"
        if room_items:
            display_name += "\\nItems: " + ", ".join(room_items[:8])
        if node_id == current_room and inventory:
            display_name += "\\nInventory: " + ", ".join(inventory[:8])
        px, py = positions[node_id]
        attrs = [f'label="{_dot_escape(display_name)}"', f'pos="{px:.6f},{py:.6f}!"']
        if node_id == current_room:
            attrs += ["shape=doubleoctagon", "penwidth=3"]
        lines.append(f'  "{_dot_escape(node_id)}" [{", ".join(attrs)}];')
    # Apply the exact same single-connector invariant to the live/player view.
    # Each unordered room pair is drawn once; arrowheads encode whether travel
    # is known in one direction or both. This is visual-only deduplication and
    # does not remove any semantic/traversal edge evidence.
    pair_directions: dict[tuple[str, str], set[tuple[str, str]]] = {}
    pair_order: list[tuple[str, str]] = []
    for edge in semantic.get("edges", []):
        source, target = str(edge.get("from") or ""), str(edge.get("to") or "")
        if edge.get("type") != "exit" or source not in visible_room_ids or target not in visible_room_ids:
            continue
        if source not in positions or target not in positions:
            continue
        if source == target:
            pair = (source, target)
        else:
            pair = tuple(sorted((source, target)))
        if pair not in pair_directions:
            pair_directions[pair] = set()
            pair_order.append(pair)
        pair_directions[pair].add((source, target))
    for pair in pair_order:
        directions = pair_directions[pair]
        if pair[0] == pair[1]:
            source = target = pair[0]
            lines.append(f'  "{_dot_escape(source)}" -> "{_dot_escape(target)}";')
            continue
        a, b = pair
        ab = (a, b) in directions
        ba = (b, a) in directions
        if ab and ba:
            lines.append(f'  "{_dot_escape(a)}" -> "{_dot_escape(b)}" [dir=both];')
        elif ab:
            lines.append(f'  "{_dot_escape(a)}" -> "{_dot_escape(b)}";')
        else:
            lines.append(f'  "{_dot_escape(b)}" -> "{_dot_escape(a)}";')
    lines.append("}")
    return "\n".join(lines) + "\n"


# Purpose: Render Graphviz directly to SVG without persisting intermediary DOT.
def render_graphviz(dot_text: str, output_base: Path, *, canonical_layout: bool = False) -> dict[str, str]:
    """Render Graphviz directly to SVG without persisting intermediary DOT."""
    dot = resolve_graphviz_dot(required=False)
    if not dot:
        raise RuntimeError("Graphviz 'dot' is required to render IF graphs")
    target = _typed_media_path(output_base, ".svg")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Multiple presentation/checkpoint publishers may render the same graph in
    # one process. A fixed .tmp path lets one publisher unlink or replace another
    # publisher's output. Render to a unique sibling and publish atomically.
    temp_target = target.with_name(
        f".{target.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    )
    engine = dot if canonical_layout else (resolve_graphviz_neato(required=False) or dot)
    args = [engine]
    if not canonical_layout:
        args.append("-n2")
    args.extend(["-Tsvg", "-o", str(temp_target)])
    try:
        run_process(args, input=dot_text, text=True, encoding="utf-8", check=True, env=runtime_tool_environment(engine))
        os.replace(temp_target, target)
    finally:
        temp_target.unlink(missing_ok=True)
    return {"svg": str(target)}


def source_story_website_preview(project: Path, semantic: dict[str, Any], profile: dict[str, Any]) -> dict[str, bytes]:
    """Render the shared candidate, never a second Inform parser or a public site.

    A sectioned private authoring directory is part of the immutable candidate.
    Preserve existing authored site/media and link to that site when staged.
    This is not the public Website/Publish pipeline.
    """
    from html import escape

    project = Path(project).resolve()
    data = authored_root(project)
    if not data.resolve().is_relative_to(project):
        raise PermissionError('Website Data escapes authored project')
    if semantic['source_sha256'] != profile['source_sha256']:
        raise ValueError('Website semantic/native source mismatch')

    def read(path):
        if not path.resolve().is_relative_to(data.resolve()):
            raise PermissionError('Website input escapes authored Data')
        return path.read_bytes()

    config_path = authored_member(data, 'website.json')
    config = json.loads(read(config_path)) if config_path.is_file() else {}
    if not isinstance(config, dict):
        raise ValueError('website.json must be an object')
    labels = config.get('labels', {})
    visibility = config.get('visibility', {})
    if not isinstance(labels, dict) or not isinstance(visibility, dict):
        raise ValueError('Website labels and visibility must be objects')
    if any(not isinstance(v, str) for v in labels.values()) or any(type(v) is not bool for v in visibility.values()):
        raise ValueError('Website labels must be strings and visibility booleans')
    title = str(config.get('title') or semantic['metadata'].get('title') or project.name)
    subtitle = str(config.get('subtitle') or 'Story directory')
    home = config.get('home', {})
    if not isinstance(home, dict):
        raise ValueError('Website home must be an object')

    def text(value):
        return escape(str(value if value is not None else ''), quote=True)

    def article(name, description='', details=''):
        return (f'<article class="school-card"><details><summary><strong>{text(name)}</strong></summary>'
                + (f'<p>{text(description)}</p>' if description else '')
                + (f'<pre>{text(details)}</pre>' if details else '') + '</details></article>')

    sections = {}
    for name, category, old_name in [('people','person','characters'), ('places','room','rooms'), ('things','thing','objects')]:
        files = [p for p in (authored_member(data, f'{name}.json'), authored_member(data, f'{old_name}.json')) if p.is_file()]
        if len(files) > 1:
            raise ValueError(f'Ambiguous website catalog: {name}')
        catalog = json.loads(read(files[0])) if files else []
        if files and files[0].stem == name:
            from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
            catalog = resolve_catalog(data, name, catalog)
        if isinstance(catalog, dict) and isinstance(catalog.get('records'), dict):
            catalog = list(catalog['records'].values())
        if not isinstance(catalog, list):
            raise ValueError(f'Website catalog must contain records: {name}')
        # Only stable identifiers are joined. Legacy compiler numbers and
        # similar display names never become authoritative identity matches.
        records = {}
        for item in catalog:
            if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                continue
            from .story_bindings import catalog_identity
            ident = catalog_identity(item, files[0].stem if files else name)
            if ident in records:
                raise ValueError(f'Duplicate website catalog identity: {ident}')
            records[ident] = item
        rows = []
        for entity in semantic['entities']:
            if entity['category'] != category:
                continue
            props = entity.get('properties', {})
            overlay = records.get(entity.get('key'), {})
            label = overlay.get('name') or props.get('printed name', {}).get('value') or entity['name']
            description = overlay.get('biography-text') or overlay.get('description') or props.get('description', {}).get('value') or ''
            rows.append(article(label, description, entity.get('key') or 'Unresolved identity'))
        if name == 'things':
            keys = {e.get('key') for e in semantic['entities']}
            for ident, overlay in sorted(records.items()):
                if ident not in keys and overlay.get('runtime_representation') == 'external-only':
                    rows.append(article(overlay.get('name', ident), overlay.get('description', ''), 'External catalog · ' + ident))
        sections[name] = rows
    sections['actions'] = [article(a['name'], a['definition']) for a in semantic['actions']]
    sections['rules'] = [article(r['header'], details=r['body']) for r in semantic['rules']]
    transitions = semantic.get('scene_transitions', [])
    sections['scenes'] = [article(s['name'], 'Recurring' if s['recurring'] else 'Scene',
                                '\n'.join(t['event'] + ' when ' + t['condition'] for t in transitions
                                          if t['scene'].casefold() == s['name'].casefold())) for s in semantic['scenes']]
    sections['tests'] = [article(t['name'], details=t['commands']) for t in semantic['tests']]
    sections['scoring'] = [article('Maximum score', str(profile['max_score']) if profile.get('max_score') is not None else 'Not declared')]
    # Include only sections requested for this private preview; absence of
    # visibility configuration does not confer permission to publish spoilers.
    visible = {k:v for k,v in sections.items() if visibility.get(k, True)}
    nav = '<a href="#home">Home</a>' + ''.join(f'<a href="#{k}">{text(labels.get(k,k.title()))}</a>' for k in visible)
    authored_site = data / 'craftu/index.html'
    site_link = ('<p><a href="data/craftu/index.html">Open the authored CraftMaster University website</a></p>'
                 if authored_site.is_file() and authored_site.resolve().is_relative_to(data.resolve()) else '')
    content = ''.join(f'<section id="{k}" class="cf-site-section" hidden><h2>{text(labels.get(k,k.title()))} · {len(rows)}</h2>'
                      + '<label>Search <input type="search" data-directory-search></label>'
                      + ('<div class="schoolgrid">' + ''.join(rows) + '</div>' if rows else '<p>No declarations.</p>')
                      + '</section>' for k,rows in visible.items())
    navigation_script = """<script>(function(){
const sections=[...document.querySelectorAll('.cf-site-section')], links=[...document.querySelectorAll('.topnav a')];
function display(){const id=location.hash.slice(1), section=sections.find(s=>s.id===id)||sections[0];
sections.forEach(s=>s.hidden=s!==section);links.forEach(a=>{if(a.hash==='#'+section.id)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});window.scrollTo(0,0);}
for(const input of document.querySelectorAll('[data-directory-search]'))input.addEventListener('input',()=>{const q=input.value.trim().toLowerCase();for(const card of input.closest('section').querySelectorAll('article'))card.hidden=!card.textContent.toLowerCase().includes(q);});
window.addEventListener('hashchange',display);display();})();</script>"""
    html = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="robots" content="noindex,nofollow">'
            f'<title>{text(title)}</title><link rel="stylesheet" href="website.css"></head><body>'
            f'<header><div class="masthead"><span class="brand">{text(title)}<small>{text(subtitle)}</small></span></div>'
            f'<nav class="topnav" aria-label="Sections">{nav}</nav></header><main>'
            '<p class="eyebrow">Private authoring preview · not a published website</p>'
            f'<section class="cf-site-section" id="home"><h1>{text(home.get("heading") or title)}</h1><p class="lead">{text(home.get("description") or semantic["metadata"].get("description") or "")}</p>{site_link}</section>'
            f'{content}</main><footer>Source {text(semantic["source_sha256"])} · Experimental semantic candidate</footer>{navigation_script}</body></html>')
    theme_paths = [authored_member(data, 'WebsiteTheme/style.css'), data / 'craftu/style.css']
    theme = next((p for p in theme_paths if p.is_file()), None)
    css = read(theme) if theme else b'body{font:16px/1.5 system-ui,sans-serif;margin:0;color:#243640;background:#f7f8f7}header{background:#243640;color:white;padding:1rem}header a{color:white;margin-right:1rem}main,footer,.masthead,.topnav{max-width:70rem;margin:auto;padding:1rem}section{margin:2rem 0}.schoolgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:1rem}.school-card{background:white;border:1px solid #d5d9dc;padding:1rem}small{display:block}'
    css += b'\n[hidden]{display:none!important}pre{white-space:pre-wrap;overflow-wrap:anywhere}footer{overflow-wrap:anywhere}.topnav a[aria-current=page]{font-weight:bold;text-decoration:underline}.school-card summary{cursor:pointer}.cf-site-section input{font:inherit;max-width:100%;margin-bottom:1rem}\n'
    return {'website.html':html.encode('utf-8'), 'website.css':css}


def build_source_story_site(project: Path, semantic: dict[str, Any], profile: dict[str, Any],
                            *, assets_root: Path | None = None, preview_output: Path | None = None) -> dict[str, Any]:
    """Generate the portable public presentation from the verified Build model.

    The caller verifies the sealed semantic candidate. This is a separate
    generated product, not a change to the candidate or playable closure.
    Only stable IDs join authored catalogs; absent resources are diagnostics.
    """
    from html import escape
    from urllib.parse import quote, urlsplit
    import base64
    from cf.build_cinterforge.interactiveFiction.stage_if_story_products import site_build_workspace
    import textwrap
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    project = Path(project).resolve()
    data = authored_root(project)
    if not data.is_dir() or not data.resolve().is_relative_to(project):
        raise ValueError('Missing or unsafe authored Data directory')
    if semantic['source_sha256'] != profile['source_sha256']:
        raise ValueError('Website semantic/native source mismatch')
    config_path = authored_member(data, 'website.json')
    if config_path.is_file() and not config_path.resolve().is_relative_to(data.resolve()):
        raise PermissionError('Website configuration escapes authored Data')
    config = json.loads(config_path.read_text('utf-8')) if config_path.is_file() else {}
    labels = {key: config.get('labels', {}).get(key, key.title()) for key in ('people', 'places', 'things')}
    visible = [key for key in labels if preview_output is not None or config.get('visibility', {}).get(key, True)]
    title = str(config.get('title') or semantic['metadata'].get('title') or project.name)
    home = config.get('home', {})
    description = str(home.get('description') or semantic['metadata'].get('description') or '')
    diagnostics: list[dict[str, str]] = []
    output = Path(preview_output).absolute() if preview_output is not None else project / 'Site'
    if preview_output is not None:
        # Private authoring render: never replace the published product.
        if output.name != 'Site' or output.resolve().is_relative_to(project) or any(p.is_symlink() for p in (output, *output.parents)):
            raise PermissionError('Unsafe private Site preview destination')
        output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink():
        raise PermissionError('Site output cannot be a symbolic link')
    if output.exists() and not output.is_dir():
        raise ValueError('Site output must be a directory')
    asset_root = Path(assets_root).resolve() if assets_root is not None else None

    def safe_file(path: Path, root: Path) -> bool:
        return (path.is_file() and path.resolve().is_relative_to(root.resolve())
                and not any(part == '.DS_Store' or part.startswith('._') or part == '__MACOSX'
                            for part in path.relative_to(root).parts))

    def authored_resource(path: Path) -> bool:
        # Source-only projects place generated copies under Source/Intermediates.
        # Neither those copies nor aliases into them are authored inputs.
        root = data.resolve()
        resolved = path.resolve()
        return (resolved.is_relative_to(root)
                and all('Intermediates' not in relative.parts for relative in
                        (path.relative_to(data), resolved.relative_to(root))))

    def resolve_image(ref: Any) -> Path | None:
        if not isinstance(ref, str) or not ref.strip():
            return None
        ref = ref.strip().replace('\\', '/')
        if ref.startswith(('Data/', 'Source/')):
            ref = ref.split('/',1)[1]
        candidates = [(data, ref)]
        if asset_root is not None:
            for prefix in ('<builds>/Assets/', 'Builds/Assets/', '/Assets/', 'Assets/'):
                if ref.startswith(prefix):
                    candidates = [(asset_root, ref[len(prefix):])]
                    break
            else:
                candidates.append((asset_root, ref))
        for root, relative in candidates:
            p = Path(relative)
            if (p.is_absolute() or '..' in p.parts or ':' in relative or
                    p.suffix.casefold() not in {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.ico'}):
                continue
            if safe_file(root / p, root):
                return root / p
        return None

    def html(value: Any) -> str:
        return escape(str(value if value is not None else ''), quote=True)

    def page_id(identity: str) -> str:
        # Portable names, including old compiler IDs containing colons. The
        # original ID remains in the page and index, never rewritten as identity.
        if re.fullmatch(r'[a-z0-9][a-z0-9_-]*', identity) and identity not in {'con', 'nul', 'prn', 'aux', *(f'com{i}' for i in range(1,10)), *(f'lpt{i}' for i in range(1,10))}:
            return identity
        return 'id-' + hashlib.sha256(identity.encode()).hexdigest()[:24]

    from tempfile import TemporaryDirectory
    scratch_context = (TemporaryDirectory(prefix="Site-preview-", dir=output.parent)
                       if preview_output is not None else site_build_workspace(project))
    with scratch_context as scratch:
        site = Path(scratch) / 'Site'
        site.mkdir()
        def write(name: str, value: str) -> None:
            target = site / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(value.rstrip() + '\n', encoding='utf-8')

        def write_json(name: str, value: Any) -> None:
            write(name, json.dumps(value, ensure_ascii=False, indent=2))

        def copy_image(ref: Any) -> str:
            src = resolve_image(ref)
            if src is None:
                return ''
            # Content identity deduplicates common inventory icons and prevents
            # collisions when two source assets have the same filename.
            dest = 'media/images/' + hashlib.sha256(src.read_bytes()).hexdigest() + src.suffix.lower()
            target = site / dest
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
            return dest

        # Discover the existing authored artwork registry (including legacy
        # theme placement) without hardcoding a project name. Do not guess
        # matches by printed name or compiler number.
        registries = [p for p in sorted(data.rglob('item-artwork.json')) if authored_resource(p) and safe_file(p, data)]
        if len(registries) > 1:
            raise ValueError('Ambiguous authored item-artwork.json registries')
        registry = registries[0] if registries else None
        artwork = json.loads(registry.read_text('utf-8')).get('records', {}) if registry else {}
        rows: dict[str, list[dict[str, Any]]] = {}
        for group, category, legacy in [('people', 'person', 'characters'), ('places', 'room', 'rooms'), ('things', 'thing', 'objects')]:
            catalogs = [authored_member(data, name) for name in (group + '.json', legacy + '.json') if authored_member(data, name).is_file()]
            if len(catalogs) > 1:
                raise ValueError(f'Ambiguous website catalog: {group}')
            if catalogs and not safe_file(catalogs[0], data):
                raise PermissionError(f'Website catalog escapes Data: {group}')
            raw = json.loads(catalogs[0].read_text('utf-8')) if catalogs else []
            if catalogs and catalogs[0].stem == group:
                from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
                raw = resolve_catalog(data, group, raw)
            if isinstance(raw, dict):
                raw = list(raw.get('records', {}).values())
            records = {}
            for item in raw:
                if not isinstance(item, dict) or not isinstance(item.get('id'), str):
                    continue
                from .story_bindings import catalog_identity
                identity = catalog_identity(item, catalogs[0].stem if catalogs else group)
                if identity in records:
                    raise ValueError(f'Duplicate website catalog identity: {identity}')
                records[identity] = item
            entries = []
            used = set()
            for entity in semantic['entities']:
                if entity['category'] != category:
                    continue
                identity = entity.get('key')
                if not identity:
                    diagnostics.append({'category': group, 'id': entity['name'], 'issue': 'Missing stable semantic key'})
                    continue
                if identity in used:
                    raise ValueError(f'Duplicate semantic identity in {group}: {identity}')
                used.add(identity)
                props = entity.get('properties', {})
                item = records.get(identity, {})
                if identity not in records:
                    diagnostics.append({'category': group, 'id': identity, 'issue': 'Missing authored catalog record'})
                entries.append((identity, item, item.get('name') or props.get('printed name', {}).get('value') or entity['name'],
                                item.get('biography-text') or item.get('description') or props.get('description', {}).get('value') or ''))
            for identity, item in sorted(records.items()):
                if identity in used:
                    continue
                if item.get('runtime_representation') == 'external-only':
                    entries.append((identity, item, item.get('name') or identity, item.get('description') or ''))
                else:
                    diagnostics.append({'category': group, 'id': identity, 'issue': 'Authored catalog ID has no stable semantic binding'})
            result = []
            for identity, item, name, detail in entries:
                if identity in artwork and 'item_artwork' in item:
                    raise ValueError('Duplicate Story item artwork: '+identity)
                art = item.get('item_artwork', artwork.get(identity, {}))
                refs = [item.get('portrait'), item.get('image'), item.get('thumbnail'), art.get('texture')]
                for asset in (item.get('assets') or []):
                    if isinstance(asset, dict):
                        refs.extend(asset.get(k) for k in ('thumbnail', 'image', 'path', 'asset_path'))
                image = next((path for ref in refs if (path := copy_image(ref))), '')
                if not image and group == 'people' and asset_root is not None and asset_root.is_dir():
                    # The shared asset manager owns UCI lookup and thumbnail
                    # representation selection. Never guess from a person's name.
                    ucis = [item.get(k) for k in ('character-asset', 'asset3d_uci', 'asset_ref', 'asset3d')]
                    ucis.extend(asset.get('uci') for asset in (item.get('assets') or []) if isinstance(asset, dict))
                    for uci in ucis:
                        if not isinstance(uci, str) or not re.fullmatch(r'CINTERASST[A-Za-z0-9#_-]{5,90}', uci):
                            continue
                        from cf.ifserver.assets.asset_management import resolve_uci_asset
                        try:
                            resolved = resolve_uci_asset(uci)
                        except (FileNotFoundError, ValueError, RuntimeError):
                            continue
                        image = copy_image(resolved.get('solid_thumbnail')) or copy_image(resolved.get('block_thumbnail'))
                        if image:
                            break
                if group == 'people':
                    if not image:
                        diagnostics.append({'category': group, 'id': identity, 'issue': 'Missing resolved portrait'})
                    elif item.get('portrait_placeholder') is True:
                        diagnostics.append({'category': group, 'id': identity, 'issue': 'Placeholder portrait; replace with authored artwork'})
                result.append({'id': identity, 'page': f'{group}/{page_id(identity)}.html', 'name': name,
                               'description': detail, 'image': image, 'location': item.get('initial_location_id'),
                               'seller': item.get('seller_id'), 'workstation': item.get('workstation_id'),
                               'merchandise': item.get('merchandise_ids') or [], 'reference_url': item.get('reference_url'),
                               'model': identity if identity in artwork else '',
                               'inventory_icon': copy_image(art.get('texture')) if art.get('java_item') and art.get('bedrock_item') else '',
                               'card': item.get('card', {})})
            if len({r['page'].casefold() for r in result}) != len(result):
                raise ValueError(f'Website page identity collision: {group}')
            rows[group] = sorted(result, key=lambda item: (str(item['name']).casefold(), item['id']))

        logo, icon = (copy_image(config.get(key)) for key in ('logo', 'icon'))
        for key, value in [('logo', logo), ('icon', icon)]:
            if config.get(key) and not value:
                diagnostics.append({'category': 'branding', 'id': key, 'issue': 'Configured image could not be resolved'})
        if not logo:
            default_logo = if_browser_code_root() / 'IFPlayer/Media/cinterforge-logo.png'
            if default_logo.is_file():
                logo = 'media/default-logo.png'
                (site / logo).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(default_logo, site / logo)
        if not icon:
            icon = logo
        cover = resolve_image(config.get('preview_image'))
        if config.get('preview_image') and cover is None:
            diagnostics.append({'category': 'branding', 'id': 'preview_image', 'issue': 'Configured preview image could not be resolved'})
        preview = site / 'media/preview.png'
        preview.parent.mkdir(parents=True, exist_ok=True)
        if cover and cover.suffix.lower() == '.svg':
            diagnostics.append({'category': 'branding', 'id': 'preview_image', 'issue': 'SVG social cover requires raster artwork; default card generated'})
            cover = None
        if cover:
            with Image.open(cover) as source:
                card = ImageOps.fit(source.convert('RGB'), (1200, 630), method=Image.Resampling.LANCZOS)
        else:
            card = Image.new('RGB', (1200, 630), '#162e3e')
            draw = ImageDraw.Draw(card)
            try:
                large, small = ImageFont.truetype('DejaVuSans.ttf', 65), ImageFont.truetype('DejaVuSans.ttf', 29)
            except OSError:
                large, small = ImageFont.load_default(size=65), ImageFont.load_default(size=29)
            if logo and (site / logo).suffix != '.svg':
                with Image.open(site / logo) as source:
                    mark = ImageOps.contain(source.convert('RGBA'), (150, 110))
                    card.paste(mark, (64, 46), mark)
            draw.rectangle((64, 193, 1136, 199), fill='#b89b60')
            draw.multiline_text((64, 233), '\n'.join(textwrap.wrap(title, width=27)[:3]), font=large, fill='white', spacing=12)
            draw.multiline_text((66, 492), '\n'.join(textwrap.wrap(description, width=72)[:3]), font=small, fill='#e0e7e6', spacing=8)
        card.save(preview, format='PNG')

        def format_css(css: str) -> str:
            # Add whitespace only at top-level CSS token boundaries; never
            # split strings, comments, URLs, attribute selectors or functions.
            lines, pending = [], []
            level, parens, brackets, i = 0, 0, 0, 0
            quote_char = None
            def flush():
                line = ''.join(pending).strip()
                if line:
                    lines.append('  ' * level + line)
                pending.clear()
            while i < len(css):
                ch = css[i]
                if ch == '\\' and i + 1 < len(css):
                    pending.append(css[i:i+2]); i += 2; continue
                if quote_char:
                    pending.append(ch)
                    if ch == quote_char:
                        quote_char = None
                elif css.startswith('/*', i):
                    end = css.find('*/', i + 2)
                    if end < 0:
                        return css
                    pending.append(css[i:end+2]); i = end + 2; continue
                elif ch in ('"', "'"):
                    quote_char = ch; pending.append(ch)
                elif ch == '(':
                    parens += 1; pending.append(ch)
                elif ch == ')':
                    parens -= 1; pending.append(ch)
                elif ch == '[':
                    brackets += 1; pending.append(ch)
                elif ch == ']':
                    brackets -= 1; pending.append(ch)
                elif not parens and not brackets and ch == '{':
                    pending.append(' {'); flush(); level += 1
                elif not parens and not brackets and ch == ';':
                    pending.append(';'); flush()
                elif not parens and not brackets and ch == '}':
                    flush(); level = max(0, level - 1); lines.append('  ' * level + '}')
                else:
                    pending.append(ch)
                i += 1
            flush()
            return '\n'.join(lines) + '\n'

        # Preserve authored theme resources and relative paths. Format only
        # the generated CSS copy; never modify the original theme.
        theme = authored_member(data, 'WebsiteTheme')
        if theme.is_dir():
            for src in sorted(theme.rglob('*')):
                if safe_file(src, theme) and src.suffix.lower() in {'.css', '.js', '.png', '.jpg', '.jpeg', '.webp', '.svg', '.gif', '.ico', '.woff', '.woff2', '.ttf', '.otf'}:
                    dest = site / 'media/theme' / src.relative_to(theme)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if src.suffix.lower() == '.css':
                        dest.write_text(format_css(src.read_text('utf-8')), encoding='utf-8')
                    else:
                        shutil.copy2(src, dest)
        theme_css = (site / 'media/theme/style.css').is_file()
        card_types = {'people':'person', 'places':'place', 'things':'thing', 'story':'story'}
        cards_enabled = bool(config.get('cards', {}).get('enabled'))
        cards_css = site / 'media/theme/css/card-frames.css'
        if cards_enabled and (not cards_css.is_file() or any(
                not (site / 'media/theme/cards' / (kind.title()+'Card.png')).is_file()
                for kind in card_types.values())):
            raise ValueError('Enabled Cards require shared frame CSS and all four frame assets in WebsiteTheme')

        def entity_card(group, name, image, points, *, prefix='', completion=False):
            kind = card_types[group]
            if type(points) is not int or points < 0:
                raise ValueError('Invalid Card point value: '+str(name))
            label = 'Completion reward' if completion else str(points)+' point'+('' if points == 1 else 's')
            media = f'<img src="{prefix}{html(image)}" alt="">' if image else ''
            return (f'<article class="cf-card cf-card--{kind}" data-card-kind="{kind}">'
                    f'<div class="cf-card__media">{media}</div>'
                    f'<div class="cf-card__details"><strong>{html(name)}</strong><small>{html(kind.title())}</small></div>'
                    f'<div class="cf-card__actions"><span class="cf-card__action-note">{html(label)}</span></div>'
                    '</article>')
        write('style.css', '''body { margin: 0; font: 16px/1.6 system-ui, sans-serif; color: #243640; background: #f7f8f7; }
header { background: #243640; color: white; }
.masthead, .topnav, main, footer { max-width: 72rem; margin: auto; padding: 1rem; }
.brand { display: flex; align-items: center; gap: 1rem; color: white; font-size: 1.6rem; }
.brand img { width: 64px; height: 64px; object-fit: contain; }
.topnav { display: flex; flex-wrap: wrap; gap: 1rem; }
.topnav a { color: white; }
.directory-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr)); gap: 1rem; }
.directory-card { border: 1px solid #d5d9dc; border-radius: .4rem; background: white; padding: 1rem; overflow-wrap: anywhere; }
.directory-card img { width: 72px; height: 72px; object-fit: contain; }
.profile-image { max-width: 220px; max-height: 260px; object-fit: contain; }
input, select, button { font: inherit; max-width: 100%; }
.talk-panel { border: 1px solid #d5d9dc; border-radius: .4rem; padding: 1rem; margin: 1rem 0; }
.talk-log { max-height: 18rem; overflow-y: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.talk-panel form { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; }
.talk-panel input { flex: 1; min-width: 8rem; }
.site-map { display: block; width: 100%; height: auto; background: white; border: 1px solid #d5d9dc; }
.site-map text { font-size: 12px; fill: #243640; }
.site-map circle { fill: #367c92; stroke: white; stroke-width: 1.5px; }
.site-map a:hover circle, .site-map a:focus circle { fill: #ad5900; stroke: #243640; }
.portfolio-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr)); gap: 1rem; }
.portfolio-grid figure { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.portfolio-grid img { width: 100%; aspect-ratio: 1; object-fit: cover; }
.play-game { display: inline-block; padding: .6rem 1rem; color: white; background: #243640; border-radius: .4rem; }
.game-frame { width: 100%; height: 75vh; min-height: 420px; border: 0; }
[hidden] { display: none !important; }
#model-canvas { width: 100%; height: clamp(280px, 55vh, 560px); touch-action: none; background: #172331; }
#model-fallback { max-width: 192px; max-height: 192px; image-rendering: pixelated; }
''')
        write('site.js', '''"use strict";
for (const input of document.querySelectorAll("[data-directory-search]")) {
    input.addEventListener("input", () => {
        const query = input.value.trim().toLowerCase();
        for (const card of document.querySelectorAll(".directory-card")) {
            card.hidden = !card.textContent.toLowerCase().includes(query);
        }
    });
}
for (const panel of document.querySelectorAll("[data-talk-character]")) {
    const open = panel.querySelector("[data-talk-open]");
    const form = panel.querySelector("form");
    const input = form.querySelector("input");
    const send = form.querySelector("button[type=submit]");
    const close = panel.querySelector("[data-talk-close]");
    const log = panel.querySelector("[data-talk-log]");
    const status = panel.querySelector("[data-talk-status]");
    const parts = location.pathname.split("/");
    const endpoint = parts[1] === "code" && parts[2] === "preview" && /^[a-f0-9]{48}$/.test(parts[3])
        ? parts.slice(0, 4).join("/") + "/talk" : null;
    let session = null;
    let busy = false;
    function append(who, message) {
        const line = document.createElement("p");
        line.textContent = who + ": " + message;
        log.append(line);
        log.scrollTop = log.scrollHeight;
    }
    async function request(operation, message) {
        const response = await fetch(endpoint, {
            method: "POST",
            credentials: "omit",
            headers: {"Content-Type": "text/plain;charset=UTF-8"},
            body: JSON.stringify({operation, character: panel.dataset.talkCharacter, session, message})
        });
        const result = await response.json();
        if (!response.ok || !result.ok) throw new Error(result.error || "Talk service unavailable");
        return result;
    }
    open.addEventListener("click", async () => {
        if (busy || session) return;
        if (!endpoint) {
            status.textContent = "Live conversation requires a connected CinterForge service. Open this Site in Terminal for local Talk.";
            return;
        }
        busy = true;
        open.disabled = true;
        status.textContent = "Opening conversation…";
        try {
            session = (await request("open")).session;
            form.hidden = false;
            close.hidden = false;
            log.replaceChildren();
            status.textContent = "Local story preview — no live game session attached.";
            input.focus();
        } catch (error) {
            status.textContent = error.message;
            open.disabled = false;
        } finally { busy = false; }
    });
    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!session || busy || !message) return;
        busy = true;
        send.disabled = true;
        close.disabled = true;
        append("You", message);
        input.value = "";
        try {
            append(panel.dataset.talkName, (await request("reply", message)).reply);
        } catch (error) {
            status.textContent = error.message + " — close and reopen Talk to reset.";
        } finally {
            busy = false;
            send.disabled = false;
            close.disabled = false;
            input.focus();
        }
    });
    close.addEventListener("click", async () => {
        if (!session || busy) return;
        busy = true;
        close.disabled = true;
        try { await request("close"); } catch (_) { /* expired session */ }
        finally {
            session = null;
            busy = false;
            close.disabled = false;
            close.hidden = true;
            form.hidden = true;
            open.disabled = false;
            status.textContent = "Conversation closed. Reopen to load edited dialogue.";
        }
    });
    addEventListener("pagehide", () => {
        if (session && endpoint && navigator.sendBeacon) navigator.sendBeacon(endpoint, JSON.stringify({
            operation: "close", character: panel.dataset.talkCharacter, session
        }));
    });
}
''')
        # Reuse the project's existing Java model reader, not a second geometry
        # interpreter. Its resource root and offline index are generated here.
        model_rows = []
        loader = registry.parent / 'minecraft-model.js' if registry else None
        vendor = registry.parent / 'vendor/babylon/9.26.1' if registry else None
        pack_roots = [p.parent for p in data.rglob('assets') if authored_resource(p) and p.is_dir() and any((namespace / 'models').is_dir() for namespace in p.iterdir() if namespace.is_dir())]
        has_models = bool(artwork and loader and safe_file(loader, data) and vendor and safe_file(vendor / 'babylon.js', data) and len(pack_roots) == 1)
        if has_models:
            pack = pack_roots[0]
            offline = {'models': {}, 'textures': {}}
            for src in sorted((pack / 'assets').rglob('*')):
                if not safe_file(src, pack):
                    continue
                relative = src.relative_to(pack).as_posix()
                if src.suffix.lower() == '.json' and any(p in src.parts for p in ('items', 'models')):
                    offline['models'][relative] = json.loads(src.read_text('utf-8'))
                    write_json('media/java/' + relative, offline['models'][relative])
                elif src.suffix.lower() == '.png' and 'textures' in src.parts:
                    offline['textures'][relative] = 'data:image/png;base64,' + base64.b64encode(src.read_bytes()).decode('ascii')
                    dest = site / 'media/java' / relative
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dest)
            for identity, item in sorted(artwork.items(), key=lambda pair: (str(pair[1].get('name', '')).casefold(), pair[0])):
                model = (item.get('java_standin') or {}).get('placed_model') or item.get('workstation_model') or item.get('java_model')
                model_rows.append({'id': identity, 'name': item.get('name', identity), 'model': model,
                                   'image': copy_image(item.get('texture')), 'native_model': item.get('minecraft_id') if str(item.get('minecraft_id') or '').startswith('minecraft:') else None})
            write('model-assets.js', 'globalThis.CraftUOffline = ' + json.dumps(offline, indent=2, ensure_ascii=False) + ';\n'
                  + 'globalThis.CinterForgeSiteModels = ' + json.dumps(model_rows, indent=2, ensure_ascii=False) + ';')
            for name in ('babylon.js', 'LICENSE.txt', 'manifest.json'):
                if safe_file(vendor / name, data):
                    shutil.copy2(vendor / name, site / ('media/java/' + name))
            shutil.copy2(loader, site / 'media/java/minecraft-model.js')
            write('models.js', '''"use strict";
(async function () {
    const canvas = document.getElementById("model-canvas");
    const fallback = document.getElementById("model-fallback");
    const status = document.getElementById("model-status");
    const select = document.getElementById("model-select");
    const records = new Map(CinterForgeSiteModels.map(row => [row.id, row]));
    const search = document.getElementById("model-search");
    function options(keep) {
        const query = search.value.trim().toLowerCase();
        select.replaceChildren();
        for (const row of records.values()) {
            if ((row.name + " " + row.id).toLowerCase().includes(query)) select.add(new Option(row.name, row.id));
        }
        if ([...select.options].some(option => option.value === keep)) select.value = keep;
    }
    const requested = new URLSearchParams(location.search).get("item");
    options(records.has(requested) ? requested : CinterForgeSiteModels.find(row => row.model)?.id);
    let engine, scene, camera, shape, generation = 0, spin = false;
    function reset() {
        if (!camera || !shape) return;
        const bounds = shape.getHierarchyBoundingVectors(true);
        camera.setTarget(bounds.min.add(bounds.max).scale(.5));
        camera.alpha = -Math.PI / 3;
        camera.beta = Math.PI / 2.7;
        camera.radius = Math.max(1, bounds.max.subtract(bounds.min).length() * 1.7);
    }
    document.getElementById("model-reset").addEventListener("click", reset);
    document.getElementById("model-spin").addEventListener("click", event => {
        spin = !spin;
        event.currentTarget.setAttribute("aria-pressed", String(spin));
    });
    const loader = new CraftUJavaModels("media/java/");
    document.getElementById("model-local").addEventListener("change", event => {
        const count = loader.setLocal(event.target.files);
        document.getElementById("model-local-status").textContent = count + " local Java assets indexed.";
        load();
    });
    function illustration(row, message) {
        canvas.hidden = true;
        fallback.hidden = !row.image;
        if (row.image) { fallback.src = row.image; fallback.alt = row.name; }
        status.textContent = row.name + " — " + message;
    }
    async function load() {
        const ticket = ++generation;
        if (scene) { scene.dispose(); scene = null; }
        camera = shape = null;
        const row = records.get(select.value);
        if (!row) { status.textContent = "No matching models."; canvas.hidden = fallback.hidden = true; return; }
        const modelId = row.model || (loader.local.size ? row.native_model : null);
        if (!modelId) { illustration(row, "Inventory illustration; no Java model supplied."); return; }
        let next;
        try {
            if (!engine) {
                if (!globalThis.BABYLON || BABYLON.Engine.Version !== "9.26.1") throw Error("Pinned Babylon runtime unavailable");
                engine = new BABYLON.Engine(canvas, true);
                engine.runRenderLoop(() => {
                    if (scene && camera) {
                        if (spin) camera.alpha += engine.getDeltaTime() * .00045;
                        scene.render();
                    }
                });
            }
            fallback.hidden = true;
            canvas.hidden = false;
            status.textContent = "Loading " + row.name + "…";
            const model = await loader.resolveItem(modelId);
            if (ticket !== generation) return;
            next = new BABYLON.Scene(engine);
            next.useRightHandedSystem = true;
            const nextCamera = new BABYLON.ArcRotateCamera("orbit", -Math.PI / 3, Math.PI / 2.7, 4, BABYLON.Vector3.Zero(), next);
            nextCamera.attachControl(canvas, true);
            nextCamera.minZ = .01;
            const light = new BABYLON.HemisphericLight("sky", new BABYLON.Vector3(.5, 1, -.4), next);
            light.intensity = 1.15;
            const nextShape = await loader.mesh(next, model);
            if (ticket !== generation) { next.dispose(); return; }
            scene = next;
            camera = nextCamera;
            shape = nextShape;
            reset();
            engine.resize();
            status.textContent = row.name + " — " + shape.getChildMeshes().length + " rendered faces";
        } catch (error) {
            if (next) next.dispose();
            if (ticket === generation) illustration(row, "Model unavailable: " + error.message);
        }
    }
    select.addEventListener("change", load);
    search.addEventListener("input", () => {
        const before = select.value;
        options(before);
        if (before !== select.value) load();
    });
    window.addEventListener("resize", () => engine?.resize());
    window.addEventListener("pagehide", () => { generation++; scene?.dispose(); engine?.dispose(); });
    await load();
})();
''')
        elif artwork:
            diagnostics.append({'category': 'models', 'id': 'java', 'issue': 'Missing or ambiguous authored model reader, Babylon bundle or resource pack'})

        def page(name: str, heading: str, content: list[str], *, scripts: tuple[str, ...] = ()) -> None:
            prefix = '../' if '/' in name else ''
            full_title = title if name == 'index.html' else heading + ' | ' + title
            public_url = str(config.get('url') or '').rstrip('/')
            if urlsplit(public_url).scheme not in ('https', 'http'):
                public_url = ''
            image_url = public_url + '/media/preview.png' if public_url else prefix + 'media/preview.png'
            lines = ['<!doctype html>', '<html lang="en">', '<head>', '  <meta charset="utf-8">',
                     '  <meta name="viewport" content="width=device-width, initial-scale=1">',
                     f'  <title>{html(full_title)}</title>', f'  <meta name="description" content="{html(description)}">',
                     f'  <meta property="og:title" content="{html(full_title)}">',
                     f'  <meta property="og:description" content="{html(description)}">',
                     f'  <meta property="og:image" content="{html(image_url)}">',
                     '  <meta property="og:image:width" content="1200">', '  <meta property="og:image:height" content="630">',
                     f'  <link rel="stylesheet" href="{prefix}style.css">']
            if public_url:
                lines.append(f'  <meta property="og:url" content="{html(public_url + "/" + name)}">')
            if theme_css:
                lines.append(f'  <link rel="stylesheet" href="{prefix}media/theme/style.css">')
            if cards_enabled:
                lines.append(f'  <link rel="stylesheet" href="{prefix}media/theme/css/card-frames.css">')
            if icon:
                lines.append(f'  <link rel="icon" href="{prefix}{icon}">')
            for script in ('site.js', *scripts):
                lines.append(f'  <script src="{prefix}{script}" defer></script>')
            lines += ['</head>', '<body>', '  <header>', '    <div class="masthead">',
                      f'      <a class="brand" href="{prefix}index.html">']
            if logo:
                lines.append(f'        <img src="{prefix}{logo}" alt="">')
            lines += [f'        <span>{html(title)}</span>', '      </a>', '    </div>', '    <nav class="topnav" aria-label="Primary">',
                      f'      <a href="{prefix}index.html">Home</a>']
            lines += [f'      <a href="{prefix}{key}.html">{html(labels[key])}</a>' for key in visible]
            lines.append(f'      <a href="{prefix}map.html">Map</a>')
            if has_models:
                lines.append(f'      <a href="{prefix}models.html">Java models</a>')
            lines.append(f'      <a href="{prefix}portfolio.html">Portfolio</a>')
            lines += ['    </nav>', '  </header>', '  <main>', f'    <h1>{html(heading)}</h1>', *content,
                      '  </main>', '  <footer>', f'    <p>{html(title)}</p>', '  </footer>', '</body>', '</html>']
            write(name, '\n'.join(lines))

        audio_ref = config.get('audio', 'Media/Sounds/Welcome.mp3' if organized_source(data) else 'Sounds/Atlas.mp3')
        audio = ''
        if audio_ref:
            if not isinstance(audio_ref, str):
                raise ValueError('Website audio must be a Data-relative MP3 path')
            relative = Path(audio_ref)
            if relative.is_absolute() or '..' in relative.parts or relative.suffix.lower() != '.mp3' or '\\' in audio_ref or ':' in audio_ref:
                raise ValueError('Unsafe website audio path')
            source = data / relative
            if safe_file(source, data) and source.stat().st_size:
                audio = 'media/Atlas.mp3'
                shutil.copy2(source, site / audio)
            elif 'audio' in config:
                diagnostics.append({'category':'audio','id':'atlas','issue':'Configured MP3 is missing'})
        landing = [f'    <p class="lead">{html(description)}</p>',
                   '    <p><a class="play-game" href="play.html">Play Game</a></p>']
        if audio:
            landing += ['    <p>World music</p>',
                        f'    <audio controls preload="none" src="{audio}">World music requires an audio-capable browser.</audio>']
        if cards_enabled and config['cards'].get('completion_reward'):
            landing += ['    <h2>Story Card</h2>', '    <p>Unlocked by winning the story.</p>',
                        entity_card('story', title, logo, 0, completion=True)]
        world_path = authored_member(data, 'world.json')
        if world_path.is_file():
            if not safe_file(world_path, data):
                raise PermissionError('Unsafe world.json')
            world = json.loads(world_path.read_text('utf-8-sig'))
            if not isinstance(world, dict):
                raise ValueError('world.json must be an object')
            def world_label(key):
                return key.replace('_', ' ').replace('-', ' ').capitalize()
            def world_value(value):
                if isinstance(value, dict):
                    return '<dl>' + ''.join('<dt>' + html(world_label(k)) + '</dt><dd>' + world_value(v) + '</dd>' for k,v in value.items()) + '</dl>'
                if isinstance(value, list):
                    return '<ul>' + ''.join('<li>' + world_value(v) + '</li>' for v in value) + '</ul>'
                if isinstance(value, bool):
                    return 'Yes' if value else 'No'
                return html(value)
            currency = world.get('currency')
            if isinstance(currency, dict):
                coin = copy_image(currency.get('icon'))
                landing.append('    <h2>Currency</h2>')
                if coin:
                    landing.append(f'    <img src="{html(coin)}" alt="{html(currency.get("name", "Currency"))}" width="48" height="48">')
                landing.append(world_value({k:v for k,v in currency.items() if k != 'icon'}))
            settings = {k:v for k,v in world.items() if k not in ('schema', 'story_id', 'source', 'coordinate_convention') and not (k == 'currency' and isinstance(currency, dict))}
            if settings:
                landing.extend(['    <h2>World</h2>', world_value(settings)])
        page('index.html', home.get('heading') or title, landing)
        page('play.html', 'Play Game', ['    <p data-game-pending>Game will be available after the playable pack is built.</p>'])
        index = {key: {r['id']: r for r in rows[key]} for key in rows}
        for group in visible:
            listing = ['    <label>Search <input type="search" data-directory-search></label>', '    <div class="directory-grid">']
            for row in rows[group]:
                listing += ['      <article class="directory-card">']
                if row['image']:
                    listing.append(f'        <img src="{row["image"]}" alt="">')
                listing += [f'        <h2><a href="{row["page"]}">{html(row["name"])}</a></h2>', '      </article>']
                body = [f'    <p><a href="../{group}.html">{html(labels[group])}</a></p>']
                if cards_enabled:
                    body.append(entity_card(group, row['name'], row['image'], row['card'].get('points', 0), prefix='../'))
                elif row['image']:
                    body.append(f'    <img class="profile-image" src="../{row["image"]}" alt="{html(row["name"])}">')
                body += [f'    <p>{html(row["description"])}</p>']
                for target_group, key in [('places', 'location'), ('people', 'seller'), ('things', 'workstation')]:
                    linked = index[target_group].get(row[key])
                    if linked and target_group in visible:
                        body.append(f'    <p>{key.title()}: <a href="../{linked["page"]}">{html(linked["name"])}</a></p>')
                merchandise = [index['things'][key] for key in row['merchandise'] if key in index['things']] if 'things' in visible else []
                if merchandise:
                    body += [f'    <h2>{html(labels["things"])}</h2>', '    <ul>']
                    body += [f'      <li><a href="../{item["page"]}">{html(item["name"])}</a></li>' for item in merchandise]
                    body.append('    </ul>')
                if row['reference_url'] and urlsplit(str(row['reference_url'])).scheme in ('https', 'http'):
                    body.append(f'    <p><a href="{html(row["reference_url"])}">Reference</a></p>')
                if row['inventory_icon']:
                    body.append(f'    <p><img src="../{row["inventory_icon"]}" width="64" height="64" alt="Minecraft item artwork"> Minecraft item</p>')
                if has_models and row['model']:
                    body.append(f'    <p><a href="../models.html?item={quote(row["model"], safe="")}">View Java model</a></p>')
                if preview_output is None and group == 'people' and row['id'] != profile.get('player') and any(
                        e.get('key') == row['id'] and e.get('category') == 'person' for e in semantic['entities']):
                    body += [f'    <section class="talk-panel" data-talk-character="{html(row["id"])}" data-talk-name="{html(row["name"])}">',
                             '      <h2>Conversation</h2>',
                             '      <button type="button" data-talk-open>Talk</button>',
                             '      <button type="button" data-talk-close hidden>Close conversation</button>',
                             '      <p data-talk-status role="status"></p>',
                             '      <div class="talk-log" data-talk-log role="log" aria-live="polite"></div>',
                             '      <form hidden>',
                             '        <label>Message <input required maxlength="4096" autocomplete="off"></label>',
                             '        <button type="submit">Send</button>', '      </form>', '    </section>']
                page(row['page'], row['name'], body)
            listing.append('    </div>')
            page(group + '.html', labels[group], listing)
        if has_models:
            page('models.html', 'Java models', ['    <label>Search <input type="search" id="model-search"></label>', '    <label>Catalog item <select id="model-select"></select></label>',
                 '    <canvas id="model-canvas" aria-label="Java model; drag to orbit, scroll to zoom" tabindex="0"></canvas>',
                 '    <img id="model-fallback" hidden alt="">',
                 '    <div class="model-controls">',
                 '      <button id="model-reset" type="button">Reset view</button>',
                 '      <button id="model-spin" type="button" aria-pressed="false">Auto rotate</button>', '    </div>',
                 '    <p id="model-status" role="status">Loading models…</p>',
                 '    <details>', '      <summary>Optional native Java assets</summary>',
                 '      <p>Select extracted Java assets to resolve missing vanilla model parents and textures. Files stay in this browser.</p>',
                 '      <label>Java assets <input id="model-local" type="file" webkitdirectory multiple></label>',
                 '      <p id="model-local-status"></p>', '    </details>'],
                 scripts=('media/java/babylon.js', 'model-assets.js', 'media/java/minecraft-model.js', 'models.js'))
        # Legacy map overrides remain supported; native Stories can use their
        # layout anchors directly for the logical view without a duplicate map.
        # Never use object numbers or infer a missing location from its name.
        def authored_json(name):
            path = authored_member(data, name)
            if not path.exists():
                return {}
            if not safe_file(path, data):
                raise PermissionError('Unsafe authored site input: ' + name)
            value = json.loads(path.read_text('utf-8'))
            if not isinstance(value, dict):
                raise ValueError('Expected object in ' + name)
            return value

        def xyz(value):
            return (isinstance(value, list) and len(value) == 3 and
                    all(type(v) in (int, float) and math.isfinite(v) for v in value))

        logical = authored_json('map.json')
        layout = authored_json('layout.json')
        if not (authored_member(data, 'map.json')).exists():
            if (authored_member(data, 'map/map.json')).is_file():
                logical = authored_json('map/map.json')
            else:
                from cf.ifserver.data.project_source import layout_map_overlay
                logical = layout_map_overlay(layout)
        map_nodes = []
        placed = []
        map_by_id = {}
        for node_id, node in (logical.get('rooms') or {}).items():
            if not isinstance(node, dict):
                continue
            key = node.get('location_id') or node_id
            if key not in index['places']:
                diagnostics.append({'category': 'map', 'id': str(key), 'issue': 'No matching stable place ID'})
                continue
            map_by_id.setdefault(key, []).append(node)
        for key, row in index['places'].items():
            nodes = map_by_id.get(key, [])
            if len(nodes) != 1 or not xyz(nodes[0].get('localXYZ')):
                diagnostics.append({'category': 'map', 'id': key, 'issue': 'No unique authored logical map position'})
                continue
            node = nodes[0]
            coords = list(node['localXYZ'])
            groups = logical.get('groups') or {}
            valid = True
            for group in dict.fromkeys(node.get('groups') or []):
                offset = groups.get(group, {}).get('offset')
                if not xyz(offset):
                    valid = False
                    break
                coords = [a + b for a, b in zip(coords, offset)]
            if not valid:
                diagnostics.append({'category': 'map', 'id': key, 'issue': 'Unresolved logical group offset'})
                continue
            # Honor an explicit authored map frame; absent metadata retains the
            # existing spatial_scene Babylon XYZ convention, not world.json's
            # unrelated engine-wide IF coordinate declaration.
            frame = logical.get('coordinate_system') or {}
            axes = frame.get('axes', 'Babylon XYZ') if isinstance(frame, dict) else str(frame)
            if axes.casefold() in ('if xyz', 'if x east, y north, z up'):
                coords = [coords[0], coords[2], -coords[1]]
            elif axes.casefold() not in ('babylon xyz', 'minecraft xyz'):
                diagnostics.append({'category': 'map', 'id': key, 'issue': 'Unsupported logical map coordinate frame: ' + axes})
                continue
            map_nodes.append({'id': key, 'name': row['name'], 'page': row['page'] if 'places' in visible else '', 'xyz': coords})
        for group in ('places', 'people', 'things'):
            for key, record in (layout.get(group) or {}).items():
                if not isinstance(record, dict) or not xyz(record.get('anchor')):
                    continue
                row = index[group].get(key, {})
                placed.append({'id': key, 'name': row.get('name', key), 'page': row.get('page', '') if group in visible else '',
                               'xyz': record['anchor'], 'category': group})

        def map_section(heading, nodes, *, edges=None):
            lines = [f'    <h2>{html(heading)}</h2>']
            if not nodes:
                return lines + ['    <p>No authored positions available.</p>']
            min_x, max_x = min(n['xyz'][0] for n in nodes), max(n['xyz'][0] for n in nodes)
            min_z, max_z = min(n['xyz'][2] for n in nodes), max(n['xyz'][2] for n in nodes)
            scale = min(900 / max(1, max_x - min_x), 540 / max(1, max_z - min_z))
            def point(n):
                return 50 + (n['xyz'][0] - min_x) * scale, 50 + (n['xyz'][2] - min_z) * scale
            lines += ['    <svg class="site-map" viewBox="0 0 1000 640" role="group" aria-label="' + html(heading) + '">']
            by_id = {n['id']: n for n in nodes}
            if edges:
                for key, exits in sorted(edges.items()):
                    if key not in by_id or not isinstance(exits, dict):
                        continue
                    for direction, destination in sorted(exits.items()):
                        if not isinstance(destination, str) or destination not in by_id:
                            continue
                        x1, z1 = point(by_id[key]); x2, z2 = point(by_id[destination])
                        lines.append(f'      <line x1="{x1:.2f}" y1="{z1:.2f}" x2="{x2:.2f}" y2="{z2:.2f}" stroke="#9aaeb7"><title>{html(direction)}</title></line>')
            for node in nodes:
                x, z = point(node)
                label = f'{node["name"]} · {node["xyz"]}'
                tag = 'a' if node['page'] else 'g'
                link = ' href="' + html(node['page']) + '"' if node['page'] else ''
                lines += [f'      <{tag}{link}>', f'        <title>{html(label)}</title>',
                          f'        <circle cx="{x:.2f}" cy="{z:.2f}" r="5"/>',
                          f'      </{tag}>']
            lines += ['    </svg>', '    <details>', '      <summary>Coordinates and locations</summary>', '      <ul>']
            for node in nodes:
                label = html(node['name'])
                if node['page']:
                    label = f'<a href="{html(node["page"])}">{label}</a>'
                lines.append(f'        <li>{label} — {html(node["xyz"])}</li>')
            return lines + ['      </ul>', '    </details>']

        page('map.html', 'Map', map_section('Logical room map (XZ plan)', map_nodes, edges=profile.get('edges')) +
             map_section('Physical layout anchors (Minecraft XZ plan)', placed))
        write_json('map.json', {'logical': map_nodes, 'physical': placed})

        # The existing photo catalog owns images and photographer attribution.
        # Publish only explicitly catalogued bytes, never sweep a whole folder.
        # A static Site is a snapshot; live world galleries stay in CraftMaster.
        galleries = [p for p in sorted(data.rglob('portfolio/photos.json')) if authored_resource(p) and safe_file(p, data)]
        if len(galleries) > 1:
            raise ValueError('Ambiguous authored portfolio catalogs')
        photos = []
        if galleries:
            gallery = galleries[0]
            manifest = json.loads(gallery.read_text('utf-8'))
            for record in manifest.get('photos', []):
                if not isinstance(record, dict):
                    continue
                name, identity = record.get('file'), record.get('id')
                if not isinstance(name, str) or not re.fullmatch(r'[0-9a-f]{64}\.(?:png|jpg|webp|gif)', name) or identity != name.split('.')[0]:
                    diagnostics.append({'category': 'portfolio', 'id': str(identity), 'issue': 'Invalid photo identity or filename'})
                    continue
                src = gallery.parent / 'images' / name
                if not safe_file(src, gallery.parent) or hashlib.sha256(src.read_bytes()).hexdigest() != identity:
                    diagnostics.append({'category': 'portfolio', 'id': identity, 'issue': 'Missing or mismatched catalogued photo'})
                    continue
                image = copy_image(src.relative_to(data).as_posix())
                if image:
                    photos.append({'id': identity, 'image': image, 'caption': record.get('caption') or '',
                                   'photographers': record.get('photographers') or [], 'added': record.get('added') or ''})
        portfolio = ['    <p>Photographs included in this story build.</p>', '    <div class="portfolio-grid">']
        for photo in photos:
            portfolio += ['      <figure>', f'        <a href="{html(photo["image"])}">',
                          f'          <img loading="lazy" src="{html(photo["image"])}" alt="{html(photo["caption"] or "World photograph")}">',
                          '        </a>', f'        <figcaption>{html(photo["caption"])}',
                          f'          <small>{html(", ".join(map(str, photo["photographers"])))}</small>',
                          '        </figcaption>', '      </figure>']
        if not photos:
            portfolio.append('      <p>No photographs in the authored project collection yet.</p>')
        portfolio.append('    </div>')
        page('portfolio.html', 'Portfolio', portfolio)
        write_json('portfolio.json', {'photos': photos})
        write_json('site-manifest.json', {'schema': 'cinterforge.story.site.v1', 'source_sha256': semantic['source_sha256'],
                   'title': title, 'labels': labels, 'logo': logo, 'icon': icon, 'preview_image': 'media/preview.png', 'audio': audio, 'game_entry': '',
                   'counts': {key: len(rows[key]) for key in visible}, 'logical_map_nodes': len(map_nodes), 'physical_map_anchors': len(placed), 'portfolio_photos': len(photos), 'java_catalog_entries': len(model_rows), 'java_model_bindings': sum(bool(row['model']) for row in model_rows), 'diagnostics': diagnostics})
        # Replace the generated directory only after the entire new closure is
        # ready. Never delete Data or the old output on a failed generation.
        backup = Path(scratch) / 'previous-Site'
        if output.exists():
            output.rename(backup)
        try:
            site.rename(output)
        except BaseException:
            if backup.exists():
                backup.rename(output)
            raise
    return {'path': str(output), **({'pages': {key: {r['id']: r['page'] for r in rows[key]} for key in visible}} if preview_output is not None else {}), 'counts': {key: len(rows[key]) for key in visible},
            'logical_map_nodes': len(map_nodes), 'physical_map_anchors': len(placed), 'portfolio_photos': len(photos),
            'java_catalog_entries': len(model_rows), 'java_model_bindings': sum(bool(row['model']) for row in model_rows), 'diagnostics': len(diagnostics)}
