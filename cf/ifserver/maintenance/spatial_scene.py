"""Unified spatial atlas generation for IFPlayer.

Topology remains authoritative in each story's canonical_graph.json.  This
module derives only presentation coordinates and connector references, then
merges those generated defaults with persistent authored spatial overrides.
"""
from __future__ import annotations

from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from cf.ifserver.data.project_paths import data_dir, frobozz_data_dir
from typing import Any

from cf.ifserver.data.metaproject import constituent_aliases
from cf.ifserver.data.story_registry import story_specs

SCHEMA = "cinterforge.ifplayer.unified-scene.v1"
# UnifiedScene is the shared single-story spatial source and Minecraft-export input.
# Frobozz simulation membership is filtered separately in ifplayer.py and uses
# frobozz_map.json for its merged map, so do not exclude registered stories here.
STORIES = story_specs()
DEFAULT_GAME_OFFSETS = {spec.alias: list(spec.default_game_offset) for spec in STORIES}
STORY_ALIASES = {spec.story_id: spec.alias for spec in STORIES}
PRIMARY_AGENTS = {spec.alias: spec.primary_agent for spec in STORIES}



STORY_MAP_SCHEMA = "cinterforge.ifplayer.story-map-overrides.v1"


def _story_override_path(alias: str) -> Path:
    return authored_member(data_dir(alias), 'map.json')


def _legacy_frobozz_override() -> dict[str, Any] | None:
    path = frobozz_data_dir() / "map" / "map.json"
    if not path.is_file():
        return None
    return _json(path)


def _story_override_from_scene(scene: dict[str, Any], alias: str) -> dict[str, Any]:
    rooms: dict[str, Any] = {}
    for canonical_id, row in (scene.get("rooms") or {}).items():
        if not isinstance(row, dict) or str(row.get("game") or "") != alias:
            continue
        room_id = str(row.get("canonical_room_id") or "").strip()
        if not room_id:
            continue
        rooms[room_id] = {
            "id": room_id,
            "localXYZ": [float(v) for v in row.get("localXYZ", [0, 0, 0])],
            "groups": [str(v) for v in (row.get("groups") or [])],
            "asset_ref": str(row.get("asset_ref") or ""),
        }
    groups: dict[str, Any] = {}
    for group_id, row in (scene.get("groups") or {}).items():
        if not isinstance(row, dict) or str(row.get("game") or "") != alias:
            continue
        groups[group_id] = {
            "id": group_id,
            "name": str(row.get("name") or group_id),
            "offset": [float(v) for v in row.get("offset", [0, 0, 0])],
        }
    return {
        "schema": STORY_MAP_SCHEMA,
        "story": alias,
        "rooms": rooms,
        "groups": groups,
    }


def _story_override_from_legacy(scene: dict[str, Any], alias: str, legacy: dict[str, Any]) -> dict[str, Any] | None:
    rooms: dict[str, Any] = {}
    for row in (legacy.get("rooms") or {}).values():
        if not isinstance(row, dict) or str(row.get("game") or "") != alias:
            continue
        room_id = str(row.get("canonical_room_id") or "").strip()
        if not room_id:
            continue
        rooms[room_id] = {
            "id": room_id,
            "localXYZ": [float(v) for v in row.get("localXYZ", [0, 0, 0])],
            "groups": [str(v) for v in (row.get("groups") or [])],
            "asset_ref": str(row.get("asset_ref") or ""),
        }
    if not rooms:
        return None
    groups: dict[str, Any] = {}
    for group_id, row in (legacy.get("groups") or {}).items():
        if not isinstance(row, dict) or str(row.get("game") or "") != alias:
            continue
        groups[group_id] = {
            "id": group_id,
            "name": str(row.get("name") or group_id),
            "offset": [float(v) for v in row.get("offset", [0, 0, 0])],
        }
    return {
        "schema": STORY_MAP_SCHEMA,
        "story": alias,
        "rooms": rooms,
        "groups": groups,
        "migrated_from": "frobozz/map/map.json",
    }


def _repair_obsolete_flat_override(
    scene: dict[str, Any], alias: str, payload: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """Repair the old 2D seed format when a fresh 3D layout now exists.

    An early story-map generator persisted Graphviz-style coordinates with every
    room on Y=0.  Once that file existed it became authoritative forever, masking
    the later dungeon_map 3D layout on every update-data run.  Detect that exact
    contradiction generically: a flat override over a genuinely multi-level
    generated scene.  Replace only spatial coordinates; keep authored grouping
    and asset assignments intact.
    """
    override_rooms = payload.get("rooms") or {}
    if not isinstance(override_rooms, dict) or not override_rooms:
        return payload, False

    generated: dict[str, list[float]] = {}
    for row in (scene.get("rooms") or {}).values():
        if not isinstance(row, dict) or str(row.get("game") or "") != alias:
            continue
        room_id = str(row.get("canonical_room_id") or "").strip()
        xyz = row.get("localXYZ")
        if room_id and isinstance(xyz, list) and len(xyz) == 3:
            generated[room_id] = [float(v) for v in xyz]
    if not generated:
        return payload, False

    generated_levels = {round(xyz[1], 6) for xyz in generated.values()}
    override_levels = {
        round(float(row["localXYZ"][1]), 6)
        for row in override_rooms.values()
        if isinstance(row, dict)
        and isinstance(row.get("localXYZ"), list)
        and len(row["localXYZ"]) == 3
    }
    if len(generated_levels) <= 1 or len(override_levels) > 1:
        return payload, False

    overlap = set(generated).intersection(str(room_id) for room_id in override_rooms)
    if len(overlap) < 2:
        return payload, False

    repaired = json.loads(json.dumps(payload))
    for room_id in overlap:
        row = repaired["rooms"].get(room_id)
        if isinstance(row, dict):
            row["localXYZ"] = list(generated[room_id])
    repaired["repaired_obsolete_flat_layout"] = True
    return repaired, True


def _append_missing_story_override_entries(
    scene: dict[str, Any], alias: str, payload: dict[str, Any]
) -> tuple[dict[str, Any], list[str], list[str]]:
    """Append generated records that do not yet exist in an authored story map.

    Existing authored room/group dictionaries are intentionally never merged,
    normalized, or rewritten field-by-field here.  ``map.json`` is the editing
    authority: update-data may discover new canonical rooms, but it must not
    disturb coordinates, grouping, assets, or any future authored metadata on
    records that Kevin/Pete already edited.
    """
    generated = _story_override_from_scene(scene, alias)
    rooms = payload.get("rooms")
    groups = payload.get("groups")
    if not isinstance(rooms, dict):
        raise RuntimeError(f"Story map override {alias!r} has invalid rooms object")
    if not isinstance(groups, dict):
        raise RuntimeError(f"Story map override {alias!r} has invalid groups object")

    missing_rooms = [room_id for room_id in generated["rooms"] if room_id not in rooms]
    missing_groups = [group_id for group_id in generated["groups"] if group_id not in groups]
    if not missing_rooms and not missing_groups:
        return payload, [], []

    updated = json.loads(json.dumps(payload))
    for room_id in missing_rooms:
        updated["rooms"][room_id] = json.loads(json.dumps(generated["rooms"][room_id]))
    for group_id in missing_groups:
        updated["groups"][group_id] = json.loads(json.dumps(generated["groups"][group_id]))
    return updated, missing_rooms, missing_groups


def ensure_story_override(scene: dict[str, Any], alias: str) -> tuple[dict[str, Any], Path | None]:
    path = _story_override_path(alias)
    if path.is_file():
        payload = _json(path)
        if payload.get("schema") != STORY_MAP_SCHEMA:
            raise RuntimeError(f"Unsupported story map override schema in {path}: {payload.get('schema')!r}")
        if str(payload.get("story") or "") != alias:
            raise RuntimeError(f"Story map override identity mismatch in {path}: expected {alias!r}")

        # Existing authored map records are immutable to update-data.  Only append
        # canonical rooms/groups that were discovered after this map was edited.
        payload, missing_rooms, missing_groups = _append_missing_story_override_entries(scene, alias, payload)
        if missing_rooms or missing_groups:
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            return payload, path
        return payload, None

    legacy = _legacy_frobozz_override()
    if legacy is not None:
        migrated = _story_override_from_legacy(scene, alias, legacy)
        if migrated is not None:
            # Legacy Frobozz maps remain authoritative for every room they already
            # contain.  If a fresh canonical graph recovers additional rooms,
            # materialize a per-story override containing the legacy authored rows
            # plus only those newly discovered defaults.  This prevents update-data
            # from either losing the new rooms or rewriting Kevin/Pete's existing
            # Frobozz edits.  Stories with no newly discovered rooms continue to
            # use the legacy override without creating duplicate source files.
            migrated, missing_rooms, missing_groups = _append_missing_story_override_entries(scene, alias, migrated)
            if missing_rooms or missing_groups:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(migrated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                return migrated, path
            return migrated, None

    payload = _story_override_from_scene(scene, alias)
    if not payload["rooms"]:
        raise RuntimeError(f"Cannot create story map override for {alias!r}: generated scene has no rooms")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload, path


def apply_story_overrides(scene: dict[str, Any]) -> tuple[dict[str, Any], list[Path]]:
    merged = json.loads(json.dumps(scene))
    created: list[Path] = []
    aliases = sorted(str(alias) for alias in (merged.get("games") or {}).keys())
    for alias in aliases:
        override, created_path = ensure_story_override(merged, alias)
        if created_path is not None:
            created.append(created_path)
        override_rooms = override.get("rooms") or {}
        for canonical_id, room in (merged.get("rooms") or {}).items():
            if not isinstance(room, dict) or str(room.get("game") or "") != alias:
                continue
            room_id = str(room.get("canonical_room_id") or "").strip()
            authored = override_rooms.get(room_id) if isinstance(override_rooms, dict) else None
            if not isinstance(authored, dict):
                # An older checked-in map can legitimately predate newly recovered
                # canonical rooms.  No override exists for that room yet, so keep
                # the freshly generated default instead of discarding the room or
                # failing the whole producer.
                room["layout_override"] = "generated_default_no_override"
                continue
            xyz = authored.get("localXYZ")
            if not isinstance(xyz, list) or len(xyz) != 3:
                raise RuntimeError(f"Story map override {alias!r} room {room_id!r} has invalid localXYZ")
            room["localXYZ"] = [float(v) for v in xyz]
            if isinstance(authored.get("groups"), list):
                room["groups"] = [str(v) for v in authored["groups"]]
            room["asset_ref"] = str(authored.get("asset_ref") or room.get("asset_ref") or "")
            room["layout_override"] = "story_map"
        override_groups = override.get("groups") or {}
        if isinstance(override_groups, dict):
            for group_id, authored in override_groups.items():
                if not isinstance(authored, dict):
                    continue
                group = merged.setdefault("groups", {}).setdefault(group_id, {"id": group_id, "game": alias})
                xyz = authored.get("offset")
                if isinstance(xyz, list) and len(xyz) == 3:
                    group["offset"] = [float(v) for v in xyz]
                if str(authored.get("name") or "").strip():
                    group["name"] = str(authored["name"])
    merged["story_map_overrides_applied"] = True
    return merged, created



def sync_frobozz_all_map(scene: dict[str, Any], map_path: Path | None = None) -> tuple[Path, list[str]]:
    """Append newly discovered Frobozz rooms/connectors to the authored Frobozz map.

    Existing records are editor-owned and are never rewritten.  New rooms are
    placed on the existing data-defined semantic floor lattice by matching their
    generated 3D position to nearby authored rooms in the same game.
    """
    if map_path is None:
        map_path = frobozz_data_dir() / "map" / "map.json"
    map_path = Path(map_path)
    if not map_path.is_file():
        raise RuntimeError(f"Frobozz Frobozz map is missing: {map_path}")
    authored = _json(map_path)
    rooms = authored.get("rooms")
    if not isinstance(rooms, dict):
        raise RuntimeError(f"Frobozz Frobozz map rooms must be a dictionary: {map_path}")

    hosted_aliases = set(constituent_aliases())
    cs = authored.setdefault("coordinateSystem", {})
    configured_levels = [
        float(value) for value in (cs.get("sharedFloorLevels") or [])
        if isinstance(value, (int, float))
    ]
    if configured_levels:
        levels = list(dict.fromkeys(configured_levels))
    else:
        levels = sorted({
            float(row.get("floorY") if row.get("floorY") is not None else (row.get("localXYZ") or [0, 0, 0])[1])
            for row in rooms.values()
            if isinstance(row, dict) and str(row.get("game") or "") in hosted_aliases
        }, reverse=True)
    if not levels:
        raise RuntimeError(f"Frobozz Frobozz map has no semantic floor data: {map_path}")
    cs["sharedFloorLevels"] = levels
    cs["sharedFloorCount"] = len(levels)

    cell = float(cs.get("checkerCellSize") or 16)
    origin = cs.get("checkerCellCenterOriginXZ") or [cell / 2.0, cell / 2.0]
    ox, oz = float(origin[0]), float(origin[1])

    existing_by_alias: dict[str, list[dict[str, Any]]] = {alias: [] for alias in hosted_aliases}
    existing_ids: dict[str, set[str]] = {alias: set() for alias in hosted_aliases}
    occupied: set[tuple[str, float, int, int]] = set()
    story_label: dict[str, str] = {}
    for row in rooms.values():
        if not isinstance(row, dict):
            continue
        alias = str(row.get("game") or "")
        if alias not in hosted_aliases:
            continue
        room_id = str(row.get("canonical_room_id") or "")
        if room_id:
            existing_ids[alias].add(room_id)
        story_label.setdefault(alias, str(row.get("story") or alias))
        xyz = row.get("localXYZ") or [0, 0, 0]
        if not isinstance(xyz, list) or len(xyz) < 3:
            continue
        floor_y = float(row.get("floorY") if row.get("floorY") is not None else xyz[1])
        checker = row.get("checkerCell")
        if isinstance(checker, list) and len(checker) >= 2:
            cx, cz = int(checker[0]), int(checker[1])
        else:
            cx, cz = round((float(xyz[0]) - ox) / cell), round((float(xyz[2]) - oz) / cell)
        occupied.add((alias, floor_y, cx, cz))
        existing_by_alias[alias].append(row)

    generated_rooms = scene.get("rooms") or {}
    if not isinstance(generated_rooms, dict):
        raise RuntimeError("Unified scene rooms must be a dictionary")

    # Generated positions for overlap rooms let us map a newly discovered room
    # onto the existing authored All lattice without inventing a floor count.
    generated_by_alias_id: dict[tuple[str, str], dict[str, Any]] = {}
    for row in generated_rooms.values():
        if not isinstance(row, dict):
            continue
        alias = str(row.get("game") or "")
        room_id = str(row.get("canonical_room_id") or "")
        if alias in hosted_aliases and room_id:
            generated_by_alias_id[(alias, room_id)] = row

    added: list[str] = []
    canonical_key_for: dict[tuple[str, str], str] = {}
    for key, row in rooms.items():
        if isinstance(row, dict):
            canonical_key_for[(str(row.get("game") or ""), str(row.get("canonical_room_id") or ""))] = str(key)

    def free_cell(alias: str, floor_y: float, cx: int, cz: int) -> tuple[int, int]:
        if (alias, floor_y, cx, cz) not in occupied:
            return cx, cz
        for radius in range(1, 64):
            candidates: list[tuple[int, int]] = []
            for dx in range(-radius, radius + 1):
                candidates.extend(((cx + dx, cz - radius), (cx + dx, cz + radius)))
            for dz in range(-radius + 1, radius):
                candidates.extend(((cx - radius, cz + dz), (cx + radius, cz + dz)))
            for candidate in candidates:
                if (alias, floor_y, candidate[0], candidate[1]) not in occupied:
                    return candidate
        raise RuntimeError(f"No free Frobozz checker cell near {alias}:{cx},{cz} floor={floor_y}")

    for (alias, room_id), generated in sorted(generated_by_alias_id.items()):
        if room_id in existing_ids.get(alias, set()):
            continue
        anchors = []
        gxyz = generated.get("localXYZ") or [0, 0, 0]
        for authored_row in existing_by_alias.get(alias, []):
            aid = str(authored_row.get("canonical_room_id") or "")
            grow = generated_by_alias_id.get((alias, aid))
            if not grow:
                continue
            axyz = grow.get("localXYZ") or [0, 0, 0]
            distance = (float(gxyz[0])-float(axyz[0]))**2 + (float(gxyz[1])-float(axyz[1]))**2 + (float(gxyz[2])-float(axyz[2]))**2
            anchors.append((distance, authored_row, axyz))
        if not anchors:
            raise RuntimeError(f"Cannot place new Frobozz room {alias}:{room_id}: no authored overlap anchor")
        _distance, anchor, anchor_generated_xyz = min(anchors, key=lambda item: item[0])
        anchor_xyz = anchor.get("localXYZ") or [0, 0, 0]
        floor_y = float(anchor.get("floorY") if anchor.get("floorY") is not None else anchor_xyz[1])
        floor_index = min(range(len(levels)), key=lambda index: abs(float(levels[index]) - floor_y))
        floor_y = float(levels[floor_index])
        checker = anchor.get("checkerCell")
        if isinstance(checker, list) and len(checker) >= 2:
            acx, acz = int(checker[0]), int(checker[1])
        else:
            acx, acz = round((float(anchor_xyz[0]) - ox) / cell), round((float(anchor_xyz[2]) - oz) / cell)
        dx = float(gxyz[0]) - float(anchor_generated_xyz[0])
        dz = float(gxyz[2]) - float(anchor_generated_xyz[2])
        preferred_x = acx + (1 if dx > 0.001 else -1 if dx < -0.001 else 0)
        preferred_z = acz + (1 if dz > 0.001 else -1 if dz < -0.001 else 0)
        cx, cz = free_cell(alias, floor_y, preferred_x, preferred_z)
        occupied.add((alias, floor_y, cx, cz))
        target = [ox + cx * cell, floor_y, oz + cz * cell]
        story = story_label.get(alias, alias)
        key = f"{story}:{room_id}"
        groups = [str(value) for value in (anchor.get("groups") or [])]
        rooms[key] = {
            "id": key,
            "game": alias,
            "story": story,
            "canonical_room_id": room_id,
            "name": str(generated.get("name") or room_id),
            "region": "",
            "zone": "",
            "surface": bool(anchor.get("surface")),
            "baseXYZ": target[:],
            "localXYZ": target[:],
            "floorIndex": floor_index,
            "floorY": floor_y,
            "checkerCell": [cx, cz],
            "groups": groups,
            "generated_from_unified_scene": True,
        }
        existing_ids.setdefault(alias, set()).add(room_id)
        existing_by_alias.setdefault(alias, []).append(rooms[key])
        canonical_key_for[(alias, room_id)] = key
        added.append(key)

    if added:
        connectors = authored.setdefault("connectors", [])
        if not isinstance(connectors, list):
            raise RuntimeError(f"Frobozz Frobozz connectors must be a list: {map_path}")
        existing_edges = {
            (str(row.get("from") or ""), str(row.get("to") or ""), str(row.get("action") or ""))
            for row in connectors if isinstance(row, dict)
        }
        added_set = set(added)
        for edge in scene.get("connectors") or []:
            if not isinstance(edge, dict):
                continue
            alias = str(edge.get("game") or "")
            if alias not in hosted_aliases:
                continue
            src = str(edge.get("from") or ""); dst = str(edge.get("to") or "")
            src_id = src.split(":", 1)[1] if ":" in src else src
            dst_id = dst.split(":", 1)[1] if ":" in dst else dst
            a = canonical_key_for.get((alias, src_id)); b = canonical_key_for.get((alias, dst_id))
            if not a or not b or (a not in added_set and b not in added_set):
                continue
            action = str(edge.get("action") or "")
            identity = (a, b, action)
            if identity in existing_edges:
                continue
            connectors.append({
                "id": f"{story_label.get(alias, alias)}:generated:{len(connectors)}",
                "game": alias, "story": story_label.get(alias, alias),
                "from": a, "to": b, "action": action,
                "portal": False, "original": False, "generated_from_unified_scene": True,
            })
            existing_edges.add(identity)

        map_path.write_text(json.dumps(authored, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return map_path, added

def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected JSON object: {path}")
    return value


def _description(node: dict[str, Any]) -> str:
    for prop in node.get("properties") or []:
        if not isinstance(prop, dict) or int(prop.get("number") or -1) != 13:
            continue
        for interpretation in prop.get("interpretations") or []:
            if isinstance(interpretation, dict) and str(interpretation.get("text") or "").strip():
                return str(interpretation["text"]).strip()
    return ""


def _room_nodes(graph: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rooms: dict[str, dict[str, Any]] = {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if str(node.get("semantic_role") or "").casefold() != "room":
            continue
        room_id = str(node.get("id") or "").strip()
        if room_id:
            rooms[room_id] = node
    return rooms




def _dungeon_positions(graph_dir: Path) -> dict[str, list[float]]:
    """Return the exact room centers used by the generated dungeon glTF.

    dungeon_map.json is the existing 3D topology/layout product.  Using its
    coordinates here keeps the editable unified scene aligned with the glTF and
    preserves real floor separation.  Graphviz remains only a fallback for
    older story products that do not yet have a dungeon map.
    """
    path = graph_dir / "dungeon_map.json"
    if not path.is_file():
        return {}
    dungeon = _json(path)
    rows = [row for row in (dungeon.get("rooms") or []) if isinstance(row, dict)]
    if not rows:
        return {}
    room_width = 6.0
    portal_room_scale = 1.30
    largest_room_footprint = room_width * (
        portal_room_scale if any(str(row.get("map_state") or "") == "portal" for row in rows) else 1.0
    )
    floor_distance = largest_room_footprint * 8.0
    grid_cell_size = largest_room_footprint * 1.50
    all_x = [float((row.get("position") or [0, 0, 0])[0]) for row in rows]
    all_z = [float((row.get("position") or [0, 0, 0])[2]) for row in rows]
    center_x = (min(all_x) + max(all_x)) * 0.5
    center_z = (min(all_z) + max(all_z)) * 0.5
    packed: dict[str, list[float]] = {}
    for row in rows:
        room_id = str(row.get("id") or "").strip()
        pos = row.get("position") or [0, 0, 0]
        if not room_id or not isinstance(pos, list) or len(pos) < 3:
            continue
        layer = int(row.get("layer") if row.get("layer") is not None else pos[1])
        packed[room_id] = [
            round((float(pos[0]) - center_x) * grid_cell_size, 4),
            round(float(layer) * floor_distance, 4),
            round((float(pos[2]) - center_z) * grid_cell_size, 4),
        ]
    return packed

def _game_group(alias: str, title: str, rooms: list[str]) -> dict[str, Any]:
    return {
        "id": f"game:{alias}",
        "name": title,
        "game": alias,
        "offset": list(DEFAULT_GAME_OFFSETS.get(alias, [0.0, 0.0, 0.0])),
        "members": sorted(rooms),
        "generated": True,
    }


def generate_default(graph_root: Path, story_ids: set[str] | None = None) -> dict[str, Any]:
    room_rows: dict[str, dict[str, Any]] = {}
    connectors: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}
    games: dict[str, dict[str, Any]] = {}
    source_hashes: dict[str, str] = {}

    included_story_ids = set(story_ids) if story_ids is not None else None
    for story_id, alias in STORY_ALIASES.items():
        if included_story_ids is not None and story_id not in included_story_ids:
            continue
        graph_path = graph_root / story_id / "canonical_graph.json"
        if not graph_path.is_file():
            raise RuntimeError(f"Unified IFPlayer scene requires fresh canonical graph: {graph_path}")
        graph = _json(graph_path)
        title = str(graph.get("title") or story_id)
        source_hashes[alias] = hashlib.sha256(graph_path.read_bytes()).hexdigest()
        positions = ((graph.get("graphviz_layout") or {}).get("positions") or {})
        dungeon_positions = _dungeon_positions(graph_path.parent)
        rooms = _room_nodes(graph)
        canonical_ids: list[str] = []
        for room_id, node in rooms.items():
            canonical_id = f"{alias}:{room_id}"
            canonical_ids.append(canonical_id)
            local_xyz = dungeon_positions.get(room_id)
            layout_basis = "dungeon_map_3d"
            if local_xyz is None:
                xy = positions.get(room_id) if isinstance(positions, dict) else None
                if not isinstance(xy, (list, tuple)) or len(xy) < 2:
                    xy = [0.0, 0.0]
                local_xyz = [round(float(xy[0]) * 3.0, 4), 0.0, round(float(xy[1]) * 3.0, 4)]
                layout_basis = "graphviz_2d_fallback"
            room_rows[canonical_id] = {
                "id": canonical_id,
                "canonical_room_id": room_id,
                "game": alias,
                "story_id": story_id,
                "name": str(node.get("name") or room_id),
                "description": _description(node),
                "localXYZ": local_xyz,
                "groups": [f"game:{alias}"],
                "asset_ref": "",
                "generated_layout_basis": layout_basis,
            }
        groups[f"game:{alias}"] = _game_group(alias, title, canonical_ids)
        games[alias] = {"story_id": story_id, "title": title, "primary_agent": PRIMARY_AGENTS[alias]}

        room_ids = set(rooms)
        for index, edge in enumerate(graph.get("edges") or []):
            if not isinstance(edge, dict) or str(edge.get("type") or "") != "structural_exit":
                continue
            source = str(edge.get("from") or "")
            target = str(edge.get("to") or "")
            if source not in room_ids or target not in room_ids:
                continue
            connectors.append({
                "id": f"{alias}:edge:{index}",
                "game": alias,
                "from": f"{alias}:{source}",
                "to": f"{alias}:{target}",
                "action": str(edge.get("action") or ""),
                "basis": str(edge.get("basis") or ""),
                "speculative": bool(edge.get("speculative")),
            })

    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coordinate_system": {"axes": "Babylon XYZ", "world_position": "room.localXYZ + sum(group.offset)"},
        "source_graph_sha256": source_hashes,
        "games": games,
        "rooms": room_rows,
        "groups": groups,
        "connectors": connectors,
    }


def merge_authored(default_scene: dict[str, Any], existing: dict[str, Any] | None) -> dict[str, Any]:
    """Refresh generated scene metadata without rewriting editor-owned records.

    ``unified_scene.json`` is persistent editor data.  update-data is allowed to
    discover and append new canonical rooms/groups/connectors, but any record
    that already exists is opaque authored state: coordinates, memberships,
    offsets, connector edits, and future editor fields must survive byte-for-data.

    The previous implementation rebuilt from ``default_scene`` and copied back
    only a small whitelist (room localXYZ/groups/asset_ref and group offset/name).
    That made schema growth destructive and could silently erase Kevin/Pete's
    authored group/member metadata during an update-data merge.
    """
    if not existing or existing.get("schema") != SCHEMA:
        return default_scene

    merged = json.loads(json.dumps(existing))

    # Refresh generated top-level metadata, but never replace the editor-owned
    # collections below.  Unknown authored top-level fields are preserved.
    for key, value in default_scene.items():
        if key in {"rooms", "groups", "connectors"}:
            continue
        merged[key] = json.loads(json.dumps(value))

    rooms = merged.setdefault("rooms", {})
    groups = merged.setdefault("groups", {})
    connectors = merged.setdefault("connectors", [])
    if not isinstance(rooms, dict) or not isinstance(groups, dict) or not isinstance(connectors, list):
        raise RuntimeError("Existing unified scene has invalid rooms/groups/connectors containers")

    default_rooms = default_scene.get("rooms") or {}
    default_groups = default_scene.get("groups") or {}
    default_connectors = default_scene.get("connectors") or []
    if not isinstance(default_rooms, dict) or not isinstance(default_groups, dict) or not isinstance(default_connectors, list):
        raise RuntimeError("Generated unified scene has invalid rooms/groups/connectors containers")

    # Append only. Existing dictionaries remain completely untouched, including
    # fields this version of the generator does not know about yet.
    for room_id, room in default_rooms.items():
        if room_id not in rooms:
            rooms[room_id] = json.loads(json.dumps(room))
    for group_id, group in default_groups.items():
        if group_id not in groups:
            groups[group_id] = json.loads(json.dumps(group))

    existing_connector_ids = {
        str(row.get("id") or "")
        for row in connectors
        if isinstance(row, dict) and str(row.get("id") or "")
    }
    for connector in default_connectors:
        if not isinstance(connector, dict):
            continue
        connector_id = str(connector.get("id") or "")
        if connector_id and connector_id in existing_connector_ids:
            continue
        connectors.append(json.loads(json.dumps(connector)))
        if connector_id:
            existing_connector_ids.add(connector_id)

    merged["authored_merge"] = True
    return merged


def generate_unified_scene(
    graph_root: Path,
    output_root: Path,
    story_ids: set[str] | None = None,
) -> tuple[Path, Path]:
    output_root.mkdir(parents=True, exist_ok=True)
    default_path = output_root / "default_unified_scene.json"
    scene_path = output_root / "unified_scene.json"
    default_scene = generate_default(graph_root, story_ids=story_ids)
    existing = _json(scene_path) if scene_path.is_file() else None

    # IMPORTANT: validate/migrate persistent story-map overrides against the
    # freshly generated canonical 3D scene BEFORE merging the prior generated
    # UnifiedScene.  The old order merged stale UnifiedScene coordinates first;
    # an obsolete all-Y=0 scene could therefore make the canonical candidate
    # look flat too, preventing _repair_obsolete_flat_override() from detecting
    # the contradiction.  Story map files are the spatial authoring authority,
    # while UnifiedScene is a generated product/cache.
    repaired_defaults, _created = apply_story_overrides(default_scene)

    # Preserve non-spatial authored/generated compatibility data from the prior
    # UnifiedScene, then re-apply the checked-in story maps last so stale cached
    # room coordinates can never override the authoritative per-story maps.
    merged = merge_authored(repaired_defaults, existing)
    merged, _created_after_merge = apply_story_overrides(merged)
    _created.extend(path for path in _created_after_merge if path not in _created)
    default_path.write_text(json.dumps(default_scene, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    scene_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return default_path, scene_path
