"""Generic IFPlayer spatial-plan generation for Minecraft gray-box export.

This module deliberately stops at geometry.  It consumes the final authored
IFPlayer unified scene and emits block-space rooms/corridors with stable room
IDs.  Bedrock serialization remains the responsibility of MCBedrockWorld.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

SCHEMA = "cinterforge.if.minecraft-spatial-plan.v1"


@dataclass(frozen=True)
class ExportOptions:
    block_scale: float = 1.0
    room_half_size: int = 4
    room_height: int = 5
    corridor_half_width: int = 1
    corridor_height: int = 3
    padding: int = 16
    base_y: int = 16


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected JSON object: {path}")
    return value


def _float3(value: Any, *, label: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise RuntimeError(f"{label} must contain exactly three numbers")
    try:
        return (float(value[0]), float(value[1]), float(value[2]))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"{label} contains a non-numeric coordinate: {value!r}") from exc


def _world_position(room: dict[str, Any], groups: dict[str, Any]) -> tuple[float, float, float]:
    x, y, z = _float3(room.get("localXYZ"), label=f"room {room.get('id')!r} localXYZ")
    for group_id in room.get("groups") or []:
        group = groups.get(str(group_id)) if isinstance(groups, dict) else None
        if not isinstance(group, dict):
            raise RuntimeError(f"Room {room.get('id')!r} references missing group {group_id!r}")
        ox, oy, oz = _float3(group.get("offset"), label=f"group {group_id!r} offset")
        x += ox
        y += oy
        z += oz
    return (x, y, z)


def _bounds(cx: int, floor_y: int, cz: int, half: int, height: int) -> dict[str, list[int]]:
    return {
        "min": [cx - half, floor_y, cz - half],
        "max": [cx + half, floor_y + height, cz + half],
    }


def _segment_bounds(a: tuple[int, int, int], b: tuple[int, int, int], *, half_width: int, height: int) -> dict[str, list[int]]:
    ax, ay, az = a
    bx, by, bz = b
    min_y = min(ay, by)
    max_y = max(ay, by)
    if ax != bx and az == bz and ay == by:
        return {
            "min": [min(ax, bx), ay, az - half_width],
            "max": [max(ax, bx), ay + height, az + half_width],
        }
    if az != bz and ax == bx and ay == by:
        return {
            "min": [ax - half_width, ay, min(az, bz)],
            "max": [ax + half_width, ay + height, max(az, bz)],
        }
    if ay != by and ax == bx and az == bz:
        return {
            "min": [ax - half_width, min_y, az - half_width],
            "max": [ax + half_width, max_y + height, az + half_width],
        }
    raise RuntimeError(f"Minecraft corridor segment must be axis-aligned: {a!r} -> {b!r}")


def _connection_segments(
    source: tuple[int, int, int],
    target: tuple[int, int, int],
    *,
    half_width: int,
    height: int,
) -> tuple[str, list[dict[str, list[int]]]]:
    sx, sy, sz = source
    tx, ty, tz = target
    if sy != ty:
        # Keep vertical topology explicit: horizontal leg at the source level,
        # vertical shaft, then horizontal leg at the target level.  This is a
        # geometry contract; the Bedrock writer can later replace shafts with
        # stairs/ladders without changing topology.
        pivot_x, pivot_z = tx, sz
        points = [(sx, sy, sz), (pivot_x, sy, pivot_z), (pivot_x, ty, pivot_z), (tx, ty, tz)]
        kind = "vertical"
    else:
        # Stable Manhattan route.  X first, then Z.  A later collision router
        # can replace this without changing the plan schema.
        points = [(sx, sy, sz), (tx, sy, sz), (tx, ty, tz)]
        kind = "horizontal"

    segments: list[dict[str, list[int]]] = []
    for a, b in zip(points, points[1:]):
        if a == b:
            continue
        segments.append(_segment_bounds(a, b, half_width=half_width, height=height))
    return kind, segments


def build_spatial_plan(
    scene: dict[str, Any],
    story_alias: str,
    *,
    options: ExportOptions = ExportOptions(),
) -> dict[str, Any]:
    if scene.get("schema") != "cinterforge.ifplayer.unified-scene.v1":
        raise RuntimeError("Minecraft export requires cinterforge.ifplayer.unified-scene.v1")
    story_alias = str(story_alias or "").strip().casefold()
    games = scene.get("games") or {}
    game = games.get(story_alias) if isinstance(games, dict) else None
    if not isinstance(game, dict):
        raise RuntimeError(f"Unified scene has no story alias {story_alias!r}")

    groups = scene.get("groups") or {}
    scene_rooms = scene.get("rooms") or {}
    if not isinstance(scene_rooms, dict):
        raise RuntimeError("Unified scene rooms must be an object")

    selected: list[tuple[str, dict[str, Any], tuple[float, float, float]]] = []
    for room_id, room in scene_rooms.items():
        if not isinstance(room, dict) or str(room.get("game") or "").casefold() != story_alias:
            continue
        selected.append((str(room_id), room, _world_position(room, groups)))
    if not selected:
        raise RuntimeError(f"Unified scene contains no rooms for {story_alias!r}")

    scale = float(options.block_scale)
    if not math.isfinite(scale) or scale <= 0:
        raise RuntimeError("Minecraft block_scale must be finite and greater than zero")

    raw = {
        room_id: (
            int(round(world[0] * scale)),
            int(round(world[1] * scale)),
            int(round(world[2] * scale)),
        )
        for room_id, _room, world in selected
    }
    min_x = min(v[0] for v in raw.values())
    min_y = min(v[1] for v in raw.values())
    min_z = min(v[2] for v in raw.values())

    centers: dict[str, tuple[int, int, int]] = {}
    for room_id, value in raw.items():
        centers[room_id] = (
            value[0] - min_x + options.padding,
            value[1] - min_y + options.base_y,
            value[2] - min_z + options.padding,
        )

    rooms: list[dict[str, Any]] = []
    for room_id, room, _world in sorted(selected, key=lambda item: item[0]):
        cx, cy, cz = centers[room_id]
        rooms.append(
            {
                "id": room_id,
                "canonical_room_id": str(room.get("canonical_room_id") or ""),
                "name": str(room.get("name") or room_id),
                "center": [cx, cy, cz],
                "bounds": _bounds(cx, cy, cz, options.room_half_size, options.room_height),
                "asset_ref": str(room.get("asset_ref") or ""),
            }
        )

    selected_ids = set(centers)
    connections: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for connector in scene.get("connectors") or []:
        if not isinstance(connector, dict) or str(connector.get("game") or "").casefold() != story_alias:
            continue
        source = str(connector.get("from") or "")
        target = str(connector.get("to") or "")
        if source not in selected_ids or target not in selected_ids or source == target:
            continue
        pair = tuple(sorted((source, target)))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        kind, segments = _connection_segments(
            centers[source], centers[target],
            half_width=options.corridor_half_width,
            height=options.corridor_height,
        )
        connections.append(
            {
                "id": str(connector.get("id") or f"{story_alias}:connection:{len(connections)}"),
                "from": source,
                "to": target,
                "kind": kind,
                "action": str(connector.get("action") or ""),
                "basis": str(connector.get("basis") or ""),
                "speculative": bool(connector.get("speculative")),
                "segments": segments,
            }
        )

    # First room in stable-ID order is deterministic until the graph exposes a
    # dedicated start-room marker.  Consumers can override this field later.
    spawn_room = rooms[0]
    spawn = list(spawn_room["center"])
    spawn[1] += 1

    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_alias": story_alias,
        "story_id": str(game.get("story_id") or ""),
        "title": str(game.get("title") or story_alias),
        "coordinate_system": {
            "source": "IFPlayer final authored Babylon XYZ",
            "target": "Minecraft XYZ blocks",
            "block_scale": scale,
            "normalization": "translate selected story minimum XYZ to padding/base_y",
        },
        "world": {
            "name": f"CinterForge - {str(game.get('title') or story_alias)}",
            "spawn_room": spawn_room["id"],
            "spawn": spawn,
        },
        "geometry": {
            "room_half_size": options.room_half_size,
            "room_height": options.room_height,
            "corridor_half_width": options.corridor_half_width,
            "corridor_height": options.corridor_height,
        },
        "rooms": rooms,
        "connections": connections,
    }


def write_spatial_plan(
    scene_path: Path,
    story_alias: str,
    output_path: Path,
    *,
    options: ExportOptions = ExportOptions(),
) -> Path:
    scene = _load(scene_path)
    plan = build_spatial_plan(scene, story_alias, options=options)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output_path
