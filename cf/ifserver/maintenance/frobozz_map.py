"""Build the editable IFPlayer spatial override for the merged Frobozz GLB.

The source GLB is immutable. ``Story/STORY-Frobozz/Data/map/map.json`` is the authoritative
initial spatial presentation state: it aligns the four games to one shared
checker lattice, derives its semantic floors from the authored map data,
and keeps every room center on the center of a checker cell.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from cinter.ifserver.data.project_paths import data_dir, frobozz_data_dir
from typing import Any

STORY_ALIAS = {"CCA": "cca", "Zork I": "zork1", "Zork II": "zork2", "Zork III": "zork3"}
STORY_ORDER = ("CCA", "Zork I", "Zork II", "Zork III")
CHECKER_CELL = 16
CHECKER_ORIGIN = CHECKER_CELL // 2
HORIZONTAL_SCALE = 1.640625
# Use one square checker cell per authored lattice step in both horizontal axes.
# Room centers therefore stay on the exact centers of a square X/Z checker grid.
ROOM_CELL_STRIDE_X = 1
ROOM_CELL_STRIDE_Z = 1
SHARED_FLOOR_SPACING = 28
SHARED_GROUND_Y = 320
PACK_GAP_CELLS = 2
PACK_MARGIN_CELLS = 2

# These are gameplay/startup landmarks retained as documentation.  Vertical
# normalization itself uses the authored surface datum (Y=1) for every game so
# the actual ground planes align before per-game depth scaling is applied.
ANCHORS = {
    "CCA": ("CCA", "object:29", "CCA start"),
    "Zork I": ("Zork I", "object:64", "Zork I start"),
    "Zork II": ("Zork II", "object:51", "Zork II start"),
    "Zork III": ("Zork II", "object:16", "Gazebo datum"),
}
GROUP_NAMES = {
    "cca-above": "CCA Above Ground", "cca-below": "CCA Below Ground",
    "zork1-above": "Zork I Above Ground", "zork1-below": "Zork I Below Ground",
    "zork2-above": "Zork II Above Ground", "zork2-below": "Zork II Below Ground",
    "zork3-above": "Zork III Above Ground", "zork3-below": "Zork III Below Ground",
}


def _glb_json(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise RuntimeError(f"Invalid GLB: {path}")
    offset = 12
    while offset < len(data):
        length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        payload = data[offset:offset + length]
        offset += length
        if chunk_type == 0x4E4F534A:
            return json.loads(payload.decode("utf-8").rstrip(" \t\r\n\0"))
    raise RuntimeError(f"GLB has no JSON chunk: {path}")


def _room_centers_from_glb(path: Path) -> dict[tuple[str, str], list[float]]:
    doc = _glb_json(path)
    accessors = doc.get("accessors") or []
    meshes = doc.get("meshes") or []
    result: dict[tuple[str, str], list[float]] = {}
    for node in doc.get("nodes") or []:
        name = str(node.get("name") or "")
        if not name.startswith("room:"):
            continue
        try:
            _, story, room_id = name.split(":", 2)
            mesh = meshes[int(node["mesh"])]
            primitive = (mesh.get("primitives") or [])[0]
            accessor = accessors[int((primitive.get("attributes") or {})["POSITION"])]
            lo, hi = accessor["min"], accessor["max"]
            result[(story, room_id)] = [(float(lo[i]) + float(hi[i])) * 0.5 for i in range(3)]
        except Exception as exc:
            raise RuntimeError(f"Cannot read room center from GLB node {name!r}: {exc}") from exc
    return result


def _surface_datum(story: str, metadata: dict[tuple[str, str], dict[str, Any]], centers: dict[tuple[str, str], list[float]]) -> float:
    ys = [centers[key][1] for key, row in metadata.items() if key[0] == story and bool(row.get("surface"))]
    if not ys:
        raise RuntimeError(f"No surface rooms available for {story}")
    ys.sort()
    return float(ys[len(ys) // 2])


def _authored_floor_model(map_dir: Path, centers: dict[tuple[str, str], list[float]]) -> tuple[list[float], dict[tuple[str, str], float]]:
    """Return semantic floor levels/assignments from the authored Frobozz map.

    Floor count is product data, not a generator constant.  Existing map.json is
    the authority because it is what Pete/Kevin edit.  A newly recovered room
    inherits the semantic floor of the nearest authored room in the same story
    using source-GLB Y only as the matching signal.
    """
    path = Path(map_dir) / "map.json"
    if not path.is_file():
        raise RuntimeError(f"Frobozz floor model requires authored map data: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("rooms") or {}
    if not isinstance(rows, dict) or not rows:
        raise RuntimeError(f"Frobozz floor model has no authored rooms: {path}")

    authored: dict[tuple[str, str], float] = {}
    for row in rows.values():
        if not isinstance(row, dict):
            continue
        story = str(row.get("story") or "").strip()
        room_id = str(row.get("canonical_room_id") or "").strip()
        xyz = row.get("localXYZ")
        floor_y = row.get("floorY")
        if floor_y is None and isinstance(xyz, list) and len(xyz) >= 2:
            floor_y = xyz[1]
        try:
            y = float(floor_y)
        except (TypeError, ValueError):
            continue
        if story and room_id:
            authored[(story, room_id)] = y
    if not authored:
        raise RuntimeError(f"Frobozz floor model has no authored semantic floors: {path}")

    configured = ((payload.get("coordinateSystem") or {}).get("sharedFloorLevels") or [])
    levels = [float(value) for value in configured if isinstance(value, (int, float))]
    if not levels:
        levels = sorted(set(authored.values()), reverse=True)
    else:
        levels = list(dict.fromkeys(levels))
    if not levels:
        raise RuntimeError(f"Frobozz floor model resolved zero levels: {path}")

    # Extend only genuinely new rooms. Existing authored room/floor assignments
    # are never recomputed.
    for key, xyz in centers.items():
        if key in authored:
            continue
        story = key[0]
        candidates = [
            (abs(float(centers[other][1]) - float(xyz[1])), floor_y)
            for other, floor_y in authored.items()
            if other[0] == story and other in centers
        ]
        if not candidates:
            raise RuntimeError(f"Cannot derive Frobozz floor for new room {story}:{key[1]}: no authored rooms for story")
        authored[key] = min(candidates, key=lambda row: row[0])[1]
    return levels, authored


def _story_lattice(centers: dict[tuple[str, str], list[float]], story: str) -> dict[str, tuple[int, int]]:
    pts = [(room_id, xyz) for (s, room_id), xyz in centers.items() if s == story]
    xs = [xyz[0] for _, xyz in pts]
    zs = [xyz[2] for _, xyz in pts]
    cx = (min(xs) + max(xs)) * 0.5
    cz = (min(zs) + max(zs)) * 0.5
    return {
        room_id: (
            int(round((xyz[0] - cx) * HORIZONTAL_SCALE / CHECKER_CELL)) * ROOM_CELL_STRIDE_X,
            int(round((xyz[2] - cz) * HORIZONTAL_SCALE / CHECKER_CELL)) * ROOM_CELL_STRIDE_Z,
        )
        for room_id, xyz in pts
    }


def _pack_lattices(local: dict[str, dict[str, tuple[int, int]]]) -> tuple[dict[str, tuple[int, int]], dict[str, dict[str, int]]]:
    bounds: dict[str, tuple[int, int, int, int]] = {}
    for story, rows in local.items():
        xs = [p[0] for p in rows.values()]
        zs = [p[1] for p in rows.values()]
        bounds[story] = (min(xs), max(xs), min(zs), max(zs))

    def span(story: str) -> tuple[int, int]:
        a, b, c, d = bounds[story]
        return b - a + 1, d - c + 1

    w_cca, h_cca = span("CCA")
    w_z1, h_z1 = span("Zork I")
    w_z2, h_z2 = span("Zork II")
    w_z3, h_z3 = span("Zork III")
    col0 = max(w_cca, w_z2)
    col1 = max(w_z1, w_z3)
    row0 = max(h_cca, h_z1)
    row1 = max(h_z2, h_z3)
    # Preserve each game's authored X/Z proportions and make the *atlas* square
    # by spreading the two game columns apart.  This avoids distorting rooms or
    # connector geometry while baking a broad, readable layout directly into
    # map.json.  The outer occupied cell rectangle is square (or within one
    # lattice cell when integer rounding makes exact equality impossible).
    total_depth = row0 + PACK_GAP_CELLS + row1
    horizontal_gap = max(PACK_GAP_CELLS, total_depth - col0 - col1)
    left_x = PACK_MARGIN_CELLS
    right_x = PACK_MARGIN_CELLS + col0 + horizontal_gap
    top_z = PACK_MARGIN_CELLS
    bottom_z = PACK_MARGIN_CELLS + row0 + PACK_GAP_CELLS
    # Center each story inside its quadrant instead of pinning it to the
    # quadrant's top-left.  Combined with the skipped checker columns this
    # gives each world breathing room while preserving its authored topology.
    starts = {
        "CCA": (left_x + (col0 - w_cca)//2, top_z + (row0 - h_cca)//2),
        "Zork I": (right_x + (col1 - w_z1)//2, top_z + (row0 - h_z1)//2),
        "Zork II": (left_x + (col0 - w_z2)//2, bottom_z + (row1 - h_z2)//2),
        "Zork III": (right_x + (col1 - w_z3)//2, bottom_z + (row1 - h_z3)//2),
    }
    offsets: dict[str, tuple[int, int]] = {}
    layout: dict[str, dict[str, int]] = {}
    for story in STORY_ORDER:
        minx, maxx, minz, maxz = bounds[story]
        sx, sz = starts[story]
        offsets[story] = (sx - minx, sz - minz)
        w, h = span(story)
        layout[story] = {"startCellX": sx, "startCellZ": sz, "widthCells": w, "depthCells": h}
    return offsets, layout


def build_override(map_dir: Path) -> dict[str, Any]:
    map_dir = Path(map_dir)
    glb_path = map_dir / "map.glb"
    source_path = map_dir / "map_source.json"
    if not source_path.is_file():
        legacy = map_dir / "map.json"
        if not legacy.is_file():
            raise RuntimeError("Missing source map metadata")
        source_path.write_bytes(legacy.read_bytes())
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source_rooms = source.get("rooms") or []
    centers = _room_centers_from_glb(glb_path)
    metadata = {(str(r.get("story") or ""), str(r.get("id") or "")): r for r in source_rooms}
    if set(metadata) != set(centers):
        missing_glb = sorted(set(metadata) - set(centers))[:10]
        missing_meta = sorted(set(centers) - set(metadata))[:10]
        raise RuntimeError(f"Room identity mismatch metadata/glb missing_glb={missing_glb} missing_meta={missing_meta}")

    ground_source_y = {story: _surface_datum(story, metadata, centers) for story in STORY_ORDER}
    deepest_source_y = {
        story: min(xyz[1] for (s, _), xyz in centers.items() if s == story)
        for story in STORY_ORDER
    }
    authored_floor_levels, authored_floor_y = _authored_floor_model(map_dir, centers)
    authored_span = max(authored_floor_levels) - min(authored_floor_levels) if len(authored_floor_levels) > 1 else 0.0
    vertical_scale = {
        story: authored_span / max(1e-9, ground_source_y[story] - deepest_source_y[story])
        for story in STORY_ORDER
    }

    local_lattices = {story: _story_lattice(centers, story) for story in STORY_ORDER}
    lattice_offsets, packed_layout = _pack_lattices(local_lattices)

    groups: dict[str, Any] = {}
    for gid, name in GROUP_NAMES.items():
        alias = gid.rsplit("-", 1)[0]
        story = next(k for k, v in STORY_ALIAS.items() if v == alias)
        groups[gid] = {"id": gid, "name": name, "game": alias, "story": story, "offset": [0, 0, 0]}

    anchor_rows: dict[str, dict[str, Any]] = {}
    for story, (anchor_story, room_id, label) in ANCHORS.items():
        xyz = centers.get((anchor_story, room_id))
        anchor_rows[story] = {
            "label": label,
            "sourceStory": anchor_story,
            "roomId": room_id,
            "sourceXYZ": [round(v, 6) for v in xyz] if xyz else [],
        }

    # Semantic floors come directly from the authored map.  The generator never
    # invents a fixed floor count; newly recovered rooms inherit a floor from
    # nearby authored rooms in the same story.
    floor_index_by_y = {float(y): index for index, y in enumerate(authored_floor_levels)}
    raw_floor_index = {key: floor_index_by_y[float(authored_floor_y[key])] for key in centers}
    occupied_raw_floors = list(range(len(authored_floor_levels)))
    compact_floor_index = {index: index for index in occupied_raw_floors}

    out_rooms: dict[str, Any] = {}
    occupied_same_floor: set[tuple[str, int, int, int]] = set()
    collision_count = 0
    for (story, room_id), glb_xyz in sorted(centers.items()):
        alias = STORY_ALIAS[story]
        source_floor_index = raw_floor_index[(story, room_id)]
        floor_index = compact_floor_index[source_floor_index]
        floor_y = authored_floor_levels[floor_index]
        lix, liz = local_lattices[story][room_id]
        ox, oz = lattice_offsets[story]
        cell_x, cell_z = lix + ox, liz + oz
        # Preserve authored overlap when rooms are on different floors. If two
        # rooms collapse onto the same checker cell on the same floor, move the
        # later room to the nearest free lattice cell so each room owns a cell.
        claim = (story, floor_index, cell_x, cell_z)
        if claim in occupied_same_floor:
            collision_count += 1
            found = None
            for radius in range(1, 12):
                candidates = []
                for dx in range(-radius, radius + 1):
                    for dz in (-radius, radius):
                        candidates.append((cell_x + dx, cell_z + dz))
                for dz in range(-radius + 1, radius):
                    for dx in (-radius, radius):
                        candidates.append((cell_x + dx, cell_z + dz))
                found = next((p for p in candidates if (story, floor_index, p[0], p[1]) not in occupied_same_floor), None)
                if found:
                    cell_x, cell_z = found
                    claim = (story, floor_index, cell_x, cell_z)
                    break
            if found is None:
                raise RuntimeError(f"Could not resolve checker-cell collision for {story}:{room_id}")
        occupied_same_floor.add(claim)
        target = [CHECKER_ORIGIN + cell_x * CHECKER_CELL, floor_y, CHECKER_ORIGIN + cell_z * CHECKER_CELL]
        if not all(0 <= value <= 1000 for value in target):
            raise RuntimeError(f"Normalized coordinate outside 1000 cube for {story}:{room_id}: {target}")
        src = metadata[(story, room_id)]
        key = f"{story}:{room_id}"
        gid = f"{alias}-{'above' if floor_index == 0 else 'below'}"
        out_rooms[key] = {
            "id": key,
            "game": alias,
            "story": story,
            "canonical_room_id": room_id,
            "name": str(src.get("name") or room_id),
            "region": str(src.get("region") or ""),
            "zone": str(src.get("zone") or ""),
            "surface": bool(src.get("surface")),
            "gltfXYZ": [round(v, 6) for v in glb_xyz],
            "baseXYZ": target[:],
            "localXYZ": target[:],
            "floorIndex": floor_index,
            "floorY": floor_y,
            "checkerCell": [cell_x, cell_z],
            "groups": [gid],
        }

    connectors: list[dict[str, Any]] = []
    for i, edge in enumerate(source.get("connectors") or []):
        story = str(edge.get("story") or "")
        a, b = str(edge.get("from") or ""), str(edge.get("to") or "")
        if (story, a) not in centers or (story, b) not in centers:
            continue
        connectors.append({
            "id": f"{story}:{i}", "game": STORY_ALIAS[story], "story": story,
            "from": f"{story}:{a}", "to": f"{story}:{b}",
            "action": str(edge.get("action") or edge.get("direction") or ""),
            "portal": bool(edge.get("portal")), "original": bool(edge.get("original", True)),
        })

    occupied_floor_count = len(occupied_raw_floors)
    floor_levels = list(authored_floor_levels)
    story_scale = {
        STORY_ALIAS[story]: [HORIZONTAL_SCALE, vertical_scale[story], HORIZONTAL_SCALE]
        for story in STORY_ORDER
    }
    payload = {
        "schema": "cinterforge.ifplayer.frobozz-map-overrides.v2",
        "model": "map.glb",
        "coordinateSystem": {
            "handedness": "right", "upAxis": "Y", "cube": [1000, 1000, 1000],
            "integerCoordinates": True, "rounding": "nearest integer",
            "uniformScale": HORIZONTAL_SCALE,
            "storyScaleXYZ": story_scale,
            "sharedGroundY": SHARED_GROUND_Y,
            "sharedFloorCount": occupied_floor_count,
            "sharedFloorSpacing": (abs(floor_levels[0] - floor_levels[1]) if len(floor_levels) > 1 else SHARED_FLOOR_SPACING),
            "sharedFloorLevels": floor_levels,
            "checkerCellSize": CHECKER_CELL,
            "checkerCellCenterOriginXZ": [CHECKER_ORIGIN, CHECKER_ORIGIN],
            "roomCellStrideXZ": [ROOM_CELL_STRIDE_X, ROOM_CELL_STRIDE_Z],
        },
        "layout": {
            "mode": "shared-checker-lattice",
            "packing": packed_layout,
            "anchors": anchor_rows,
            "groundSourceY": {story: round(ground_source_y[story], 6) for story in STORY_ORDER},
            "deepestSourceY": {story: round(deepest_source_y[story], 6) for story in STORY_ORDER},
            "verticalScale": {story: vertical_scale[story] for story in STORY_ORDER},
            "sameFloorCellCollisionsResolved": collision_count,
            "sourceFloorIndices": occupied_raw_floors,
            "compactedFloorIndex": {str(raw): compact_floor_index[raw] for raw in occupied_raw_floors},
        },
        "groups": groups,
        "rooms": out_rooms,
        "connectors": connectors,
    }
    return payload


def reset_override(map_dir: Path) -> Path:
    map_dir = Path(map_dir)
    payload = build_override(map_dir)
    target = map_dir / "map.json"
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    here = frobozz_data_dir() / "map"
    path = reset_override(here)
    print(path)
