# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Two separate source readers: historical topology recovery for legacy stories,
# and the Inform 7 source/World-index model for native story authoring.
# The new reader never inspects a game executable. Legacy helpers remain intact.
# =============================================================================

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

_ZIL_DIRECTIONS = {
    "NORTH": "north", "SOUTH": "south", "EAST": "east", "WEST": "west",
    "NE": "northeast", "NW": "northwest", "SE": "southeast", "SW": "southwest",
    "UP": "up", "DOWN": "down", "IN": "in", "OUT": "out",
}


def _inform7_compiler_symbol_key(value: object) -> str:
    """Return one deterministic key for an Inform compiler identifier.

    Inform's generated I6 normally serializes possessives as ``_s_`` while
    runtime/debug object names can expose the same compiler identifier with a
    straight or curly apostrophe.  Normalize only that compiler punctuation
    boundary.  This is deliberately not human-name or fuzzy matching.
    """
    symbol = str(value or "").strip().casefold()
    symbol = symbol.replace("’", "'").replace("‘", "'")
    symbol = re.sub(r"(?<=\w)'s(?=_|$)", "_s", symbol)
    symbol = re.sub(r"(?<=\w)'(?=\w)", "_", symbol)
    return re.sub(r"_+", "_", symbol)


def _inform7_compiler_symbol_display_name(symbol: object) -> str:
    """Recover the ordinary Inform source spelling from a generated room symbol."""
    value = str(symbol or "").strip()
    value = re.sub(r"^I_", "", value, flags=re.IGNORECASE)
    value = re.sub(r"_U\d+$", "", value, flags=re.IGNORECASE)
    value = re.sub(r"_s_(?=[A-Za-z0-9])", "'s ", value)
    value = value.replace("_", " ")
    return re.sub(r"\s+", " ", value).strip()


def _inform7_symbol_matches_printed_name(symbol: object, printed_name: object) -> bool:
    """Return whether a human room label is compatible with one compiler symbol.

    Runtime probing can temporarily attach an observed object name to the wrong
    static object before exact Inform compiler identity is available.  Once a
    K1_room symbol has proven the object is a room, keep a prior matched room
    label only when it describes that same compiler identity.  This prevents
    doors, keys, containers, and duplicate observed labels from becoming room
    presentation names without relying on a story-specific room count.
    """
    compiler = _inform7_compiler_symbol_key(symbol)
    compiler = re.sub(r"^i_", "", compiler)
    compiler = re.sub(r"_u\d+$", "", compiler)
    compiler = compiler.replace("_s_", "s_")
    compiler_key = re.sub(r"[^a-z0-9]+", "", compiler)
    printed_key = re.sub(r"[^a-z0-9]+", "", str(printed_name or "").casefold())
    return bool(compiler_key and printed_key and compiler_key == printed_key)


def _zil_balanced_forms(text: str, kind: str) -> list[str]:
    """Return complete <KIND ...> ZIL forms while respecting quoted strings."""
    forms: list[str] = []
    pattern = re.compile(r"<" + re.escape(kind) + r"\s+", re.IGNORECASE)
    for match in pattern.finditer(text):
        start = match.start()
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "<":
                depth += 1
            elif char == ">":
                depth -= 1
                if depth == 0:
                    forms.append(text[start:index + 1])
                    break
    return forms


def _zil_source_model(source_root: Path) -> dict[str, Any]:
    """Parse the small source subset needed for authored topology recovery."""
    source_root = Path(source_root)
    texts: list[str] = []
    for path in sorted(source_root.rglob("*.zil")):
        if path.is_file():
            texts.append(path.read_text(encoding="utf-8", errors="ignore"))
    text = "\n".join(texts)
    rooms: dict[str, dict[str, Any]] = {}
    routines: dict[str, str] = {}
    objects: dict[str, dict[str, str | None]] = {}
    globals_: dict[str, list[str]] = {}

    for form in _zil_balanced_forms(text, "ROOM"):
        head = re.match(r"<ROOM\s+([^\s>]+)", form, re.IGNORECASE)
        if not head:
            continue
        symbol = head.group(1).upper()
        exits: list[dict[str, str]] = []
        for match in re.finditer(
            r"\((NORTH|SOUTH|EAST|WEST|NE|NW|SE|SW|UP|DOWN|IN|OUT)\s+"
            r"(TO|PER)\s+([^\s\)]+)", form, re.IGNORECASE,
        ):
            exits.append({
                "direction": _ZIL_DIRECTIONS[match.group(1).upper()],
                "kind": match.group(2).upper(),
                "target": match.group(3).lstrip(",").upper(),
            })
        action = re.search(r"\(ACTION\s+([^\s\)]+)", form, re.IGNORECASE)
        def _property_string(name: str) -> str:
            match = re.search(
                r"\(" + re.escape(name) + r"\s+\"((?:[^\"\\]|\\.)*)\"",
                form, re.IGNORECASE | re.DOTALL,
            )
            return match.group(1) if match else ""

        rooms[symbol] = {
            "exits": exits,
            "action": action.group(1).upper() if action else None,
            "desc": _property_string("DESC"),
            "ldesc": _property_string("LDESC"),
        }

    for form in _zil_balanced_forms(text, "ROUTINE"):
        head = re.match(r"<ROUTINE\s+([^\s\(>]+)", form, re.IGNORECASE)
        if head:
            routines[head.group(1).upper()] = form

    for form in _zil_balanced_forms(text, "OBJECT"):
        head = re.match(r"<OBJECT\s+([^\s>]+)", form, re.IGNORECASE)
        if not head:
            continue
        symbol = head.group(1).upper()
        parent = re.search(r"\(IN\s+([^\s\)]+)", form, re.IGNORECASE)
        action = re.search(r"\(ACTION\s+([^\s\)]+)", form, re.IGNORECASE)
        objects[symbol] = {
            "parent": parent.group(1).upper() if parent else None,
            "action": action.group(1).upper() if action else None,
        }

    for form in _zil_balanced_forms(text, "GLOBAL"):
        head = re.match(r"<GLOBAL\s+([^\s>]+)\s+(.*)>$", form, re.IGNORECASE | re.DOTALL)
        if not head:
            continue
        globals_[head.group(1).upper()] = re.findall(r"\b([A-Z][A-Z0-9-]*)\b", head.group(2).upper())

    return {"rooms": rooms, "routines": routines, "objects": objects, "globals": globals_}


def _zil_symbol_object_ids(source_root: Path) -> dict[str, str]:
    """Map ZIL symbols to the exact object numbers used by the compiled story.

    Historical Infocom repositories include a generated ``*dat.zap`` whose
    .OBJECT order is the final Z-machine object-table order.  The similarly
    named ``*_data.zap`` may be an intermediate ordering and must not be used.
    """
    candidates = [
        path for path in sorted(Path(source_root).rglob("*dat.zap"))
        if path.is_file() and not path.name.casefold().endswith("_data.zap")
    ]
    if not candidates:
        return {}
    # Prefer the file closest to the source root, then deterministic name order.
    candidates.sort(key=lambda path: (len(path.relative_to(source_root).parts), path.name.casefold()))
    mapping: dict[str, str] = {}
    object_number = 0
    for line in candidates[0].read_text(encoding="utf-8", errors="ignore").splitlines():
        match = re.match(r"\s*\.OBJECT\s+([^,\s]+)", line, re.IGNORECASE)
        if not match:
            continue
        object_number += 1
        mapping[match.group(1).upper()] = f"object:{object_number}"
    return mapping


def _runtime_artifact_candidates(root: Path) -> list[Path]:
    """Return supported compiled Z-machine runtime artifacts for exact hash matching."""
    root = Path(root)
    candidates = [
        path for path in root.rglob("*")
        if path.is_file() and (
            path.suffix.casefold() == ".zblorb"
            or re.fullmatch(r"\.z[1-8]", path.suffix.casefold()) is not None
        )
    ]
    return sorted(candidates)


def _source_tree_sha256(source_root: Path) -> str:
    """Hash Project Source with the exact same authority rules as SourceBuild."""
    # Do not maintain a second hashing recipe here. In particular, generated
    # CinterForgeSource.inform wrappers are excluded by project_source and must
    # therefore also be excluded while validating SourceBuild.json.
    from cf.ifserver.data.project_source import source_tree_sha256

    return source_tree_sha256(Path(source_root))


def _source_build_receipt_matches(source_root: Path, runtime_sha256: str) -> bool:
    """Validate a disposable SourceLaunch receipt for this exact Project Source/runtime."""
    source_root = Path(source_root).resolve()
    if source_root.name != "Source" or not source_root.parent.name.startswith("STORY-"):
        return False
    project = source_root.parent
    interactive_root = project.parent.parent
    receipt_path = interactive_root / "Intermediates" / "SourceLaunch" / project.name / "SourceBuild.json"
    if not receipt_path.is_file():
        return False
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return (
        str(receipt.get("story_id") or "") == project.name
        and str(receipt.get("runtime_sha256") or "").casefold() == str(runtime_sha256 or "").casefold().strip()
        and str(receipt.get("source_tree_sha256") or "").casefold() == _source_tree_sha256(source_root).casefold()
    )


def _source_matches_runtime(source_root: Path, runtime_sha256: str) -> tuple[bool, str | None]:
    """Require source's compiled Z-machine image to match execution truth exactly."""
    expected = str(runtime_sha256 or "").casefold().strip()
    if not expected:
        return False, None
    source_root = Path(source_root)
    if _source_build_receipt_matches(source_root, expected):
        return True, "Intermediates/SourceLaunch/SourceBuild.json"
    for path in _runtime_artifact_candidates(source_root):
        if not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest().casefold()
        if digest == expected:
            return True, path.relative_to(source_root).as_posix()

    # Current Inform build ownership deliberately separates compiler artifacts
    # (Sources/<story_id>) from the final runtime (Compiled/<story_id>).  The
    # source directory therefore may not contain its own final runtime artifact.  Admit only the
    # sibling runtime for the exact same story directory and only on byte hash.
    interactive_fiction_root = source_root.parent.parent
    if source_root.parent.name == "Sources" and interactive_fiction_root.name == "InteractiveFiction":
        compiled_root = interactive_fiction_root / "Compiled" / source_root.name
        if compiled_root.is_dir():
            for path in _runtime_artifact_candidates(compiled_root):
                if not path.is_file():
                    continue
                digest = hashlib.sha256(path.read_bytes()).hexdigest().casefold()
                if digest == expected:
                    return True, path.relative_to(interactive_fiction_root).as_posix()
    return False, None


def _source_routine_facts(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rooms = set(model["rooms"])
    routines: dict[str, str] = model["routines"]
    globals_: dict[str, list[str]] = model["globals"]
    room_tables = {
        name: [token for token in values if token in rooms or token.startswith("P?")]
        for name, values in globals_.items()
    }
    room_tables = {name: values for name, values in room_tables.items() if any(v in rooms for v in values)}
    facts: dict[str, dict[str, Any]] = {}
    for name, body in routines.items():
        upper = body.upper()
        calls = {
            called for called in re.findall(r"<([A-Z][A-Z0-9-]*)\b", upper)
            if called in routines and called != name
        }
        explicit_moves: set[str] = set()
        for pattern in (
            r"<(?:GOTO|TGOTO)\s+,?([A-Z][A-Z0-9-]*)",
            r"<SETG\s+HERE\s+,?([A-Z][A-Z0-9-]*)",
        ):
            for match in re.finditer(pattern, upper):
                if match.group(1) in rooms:
                    explicit_moves.add(match.group(1))
        table_refs = {
            table_name for table_name in room_tables
            if re.search(r"," + re.escape(table_name) + r"\b", upper)
        }
        comma_room_refs = {
            room for room in rooms if re.search(r"," + re.escape(room) + r"\b", upper)
        }
        lkp_tables = {
            table_name for table_name in room_tables
            if "<LKP" in upper and re.search(r"," + re.escape(table_name) + r"\b", upper)
        }
        facts[name] = {
            "calls": calls,
            "explicit_moves": explicit_moves,
            "table_refs": table_refs,
            "comma_room_refs": comma_room_refs,
            "lkp_tables": lkp_tables,
        }
    facts["__room_tables__"] = room_tables
    return facts


def _routine_destination_closure(
    routine_name: str | None,
    facts: dict[str, dict[str, Any]],
    *,
    max_depth: int,
    include_table_rooms: bool = True,
) -> set[str]:
    if not routine_name or routine_name not in facts:
        return set()
    room_tables = facts.get("__room_tables__", {})
    destinations: set[str] = set()
    seen: set[str] = set()
    pending: list[tuple[str, int]] = [(routine_name, 0)]
    while pending:
        current, depth = pending.pop()
        if current in seen or depth > max_depth or current not in facts:
            continue
        seen.add(current)
        fact = facts[current]
        destinations.update(fact.get("explicit_moves", set()))
        if include_table_rooms:
            for table_name in fact.get("table_refs", set()):
                destinations.update(token for token in room_tables.get(table_name, []) if token in model_rooms_from_facts(facts))
        if depth < max_depth:
            pending.extend((called, depth + 1) for called in fact.get("calls", set()))
    return destinations


def model_rooms_from_facts(facts: dict[str, dict[str, Any]]) -> set[str]:
    """Return room symbols present in parsed table payloads/movement facts."""
    rooms: set[str] = set()
    for values in facts.get("__room_tables__", {}).values():
        rooms.update(token for token in values if not token.startswith("P?"))
    for name, fact in facts.items():
        if name == "__room_tables__":
            continue
        rooms.update(fact.get("explicit_moves", set()))
        rooms.update(fact.get("comma_room_refs", set()))
    return rooms



def _authoritative_inform7_source_files(source_root: Path) -> list[Path]:
    """Return only the maintained Inform 7 source selected for this Project.

    Project/Source may contain acquired archives, old extracted copies, or compiler
    wrappers.  Topology must inspect the same maintained entry point selected by
    the Project source resolver, never every ``*.ni`` recursively.
    """
    source_root = Path(source_root).resolve()
    try:
        from cf.ifserver.data.project_source import resolve_project_source

        if source_root.name == "Source" and source_root.parent.name.startswith("STORY-"):
            resolved = resolve_project_source(source_root.parent)
            if resolved.kind == "inform7" and resolved.source.is_file():
                return [resolved.source]
    except (ImportError, RuntimeError, OSError):
        pass

    # Non-Project callers (including focused tests) still receive deterministic
    # Inform source, but generated compiler wrappers are never source authority.
    return [
        path
        for path in sorted(source_root.rglob("*.ni"))
        if path.is_file()
        and "Index" not in path.parts
        and "cinterforgesource.inform" not in {part.casefold() for part in path.parts}
    ]


def _authoritative_inform7_compiler_roots(source_root: Path) -> list[Path]:
    """Return compiler-artifact roots belonging to the maintained Inform project.

    The official compiler writes Build/Index material beside the ``.inform``
    project.  Restricting artifact lookup to that project prevents an older
    Extracted/Local/CinterForgeSource copy from mapping current runtime object IDs.
    """
    files = _authoritative_inform7_source_files(source_root)
    roots: list[Path] = []
    for source in files:
        if source.name.casefold() != "story.ni":
            continue
        source_dir = source.parent
        project = source_dir.parent if source_dir.name.casefold() == "source" else None
        if project is not None and project.suffix.casefold() == ".inform":
            roots.append(project)
    return roots or [Path(source_root)]

def _inform7_generated_topology(
    source_root: Path,
    room_ids: set[str],
    graph_nodes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Recover authored Inform 7 map topology from compiler-generated artifacts.

    Inform 7's Z-machine backend emits ``Build/auto.inf`` with a dense
    ``Map_Storage`` table indexed by room and direction, plus ``gameinfo.dbg``
    containing the exact compiler-symbol -> Z-machine object-number mapping.
    These are compiler truth, not source-language guesses.
    """
    compiler_roots = _authoritative_inform7_compiler_roots(source_root)
    auto_candidates = sorted(
        path for root in compiler_roots for path in root.rglob("auto.inf") if path.is_file()
    )
    dbg_candidates = sorted(
        path for root in compiler_roots for path in root.rglob("gameinfo.dbg") if path.is_file()
    )
    if not auto_candidates:
        return {"available": False, "reason": "inform7_generated_map_artifacts_missing", "edges": []}

    auto_path = auto_candidates[0]
    dbg_path = dbg_candidates[0] if dbg_candidates else None
    text = auto_path.read_text(encoding="utf-8", errors="ignore")

    count_match = re.search(r"\bConstant\s+No_Directions\s*=\s*(\d+)\s*;", text)
    if not count_match:
        return {"available": False, "reason": "inform7_no_directions_missing", "edges": []}
    direction_count = int(count_match.group(1))
    if direction_count <= 0:
        return {"available": False, "reason": "inform7_no_directions_invalid", "edges": []}

    direction_by_index: dict[int, str] = {}
    for block_match in re.finditer(r"K3_direction\s+([^\s]+).*?\n;", text, re.DOTALL):
        block = block_match.group(0)
        index_match = re.search(r"\bwith\s+IK3_Count\s+(\d+)", block)
        name_match = re.search(r"\bwith\s+name\s+'([^']+)'", block)
        if not index_match or not name_match:
            continue
        name = name_match.group(1).casefold().strip()
        canonical = {"inside": "in", "outside": "out"}.get(name, name)
        direction_by_index[int(index_match.group(1))] = canonical
    if len(direction_by_index) != direction_count:
        return {
            "available": False,
            "reason": "inform7_direction_index_incomplete",
            "direction_count": direction_count,
            "mapped_direction_count": len(direction_by_index),
            "edges": [],
        }

    room_index: dict[int, str] = {}
    for block_match in re.finditer(r"K1_room\s+([^\s]+).*?\n;", text, re.DOTALL):
        block = block_match.group(0)
        index_match = re.search(r"\bwith\s+IK1_Count\s+(\d+)", block)
        if index_match:
            room_index[int(index_match.group(1))] = block_match.group(1)
    if not room_index:
        return {"available": False, "reason": "inform7_room_index_missing", "edges": []}

    storage_match = re.search(r"Array\s+Map_Storage\s+-->\s*\[(.*?)\]\s*;", text, re.DOTALL)
    if not storage_match:
        return {"available": False, "reason": "inform7_map_storage_missing", "edges": []}
    storage = [token.strip() for token in storage_match.group(1).split(";") if token.strip()]
    required = (max(room_index) + 1) * direction_count
    if len(storage) < required:
        return {
            "available": False,
            "reason": "inform7_map_storage_truncated",
            "storage_entries": len(storage),
            "required_entries": required,
            "edges": [],
        }

    symbol_ids: dict[str, str] = {}
    debug_map_error = ""
    if dbg_path is not None:
        try:
            root = ET.parse(dbg_path).getroot()
            for node in root.findall("object"):
                symbol = str(node.findtext("identifier") or "").strip()
                value = str(node.findtext("value") or "").strip()
                if not symbol or not value:
                    continue
                try:
                    object_number = int(value)
                except ValueError:
                    continue
                symbol_ids[symbol] = f"object:{object_number}"
        except (ET.ParseError, OSError) as exc:
            debug_map_error = str(exc)

    room_symbols = set(room_index.values())
    room_symbols_by_key: dict[str, list[str]] = {}
    for room_symbol in room_symbols:
        room_symbols_by_key.setdefault(_inform7_compiler_symbol_key(room_symbol), []).append(room_symbol)

    # Current Inform 7 Z-machine builds expose the compiler object symbol as the
    # object's static short name, e.g. ``(I_gatehouse_exterior_U1)``.  Resolve
    # that compiler identity directly.  Do not require the object to have
    # already survived heuristic room classification: K1_room is the authority
    # that tells us it is a room.
    for node in graph_nodes or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        if not node_id:
            continue
        runtime_name = str(node.get("name") or "").strip()
        if not (runtime_name.startswith("(") and runtime_name.endswith(")")):
            continue
        runtime_symbol = runtime_name[1:-1].strip()
        matches = room_symbols_by_key.get(_inform7_compiler_symbol_key(runtime_symbol), [])
        if len(matches) == 1:
            symbol_ids[matches[0]] = node_id

    # Once compiler identity has established the complete room set, topology
    # must use that set rather than the earlier heuristic subset.
    authoritative_room_ids = {node_id for symbol, node_id in symbol_ids.items() if symbol in room_symbols}
    if authoritative_room_ids:
        room_ids = authoritative_room_ids
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    door_occurrences: dict[str, list[tuple[str, str]]] = {}

    def add_direct(src_symbol: str, dst_symbol: str, action: str, basis: str, *, door_symbol: str = "") -> None:
        src = symbol_ids.get(src_symbol)
        dst = symbol_ids.get(dst_symbol)
        if not src or not dst or src == dst or src not in room_ids or dst not in room_ids:
            return
        key = (src, dst, action)
        edges.setdefault(key, {
            "type": "structural_exit",
            "from": src,
            "to": dst,
            "action": action,
            "basis": basis,
            "speculative": False,
            "source_topology": True,
            "source_from_symbol": src_symbol,
            "source_to_symbol": dst_symbol,
            **({"via_portal": door_symbol, "portal_required": True} if door_symbol else {}),
        })

    for room_slot, src_symbol in sorted(room_index.items()):
        for direction_slot in range(direction_count):
            token = storage[room_slot * direction_count + direction_slot]
            if token in {"0", "NULL", "nothing"}:
                continue
            action = direction_by_index[direction_slot]
            if token in room_symbols:
                add_direct(src_symbol, token, action, "matching_inform7_generated_map_storage")
            else:
                door_occurrences.setdefault(token, []).append((src_symbol, action))

    # Inform stores a door object in each adjoining room's Map_Storage slot.
    # Pair those compiler-authored occurrences to recover the room-to-room edge
    # while retaining the door symbol as portal evidence.
    for door_symbol, occurrences in door_occurrences.items():
        unique_rooms: list[tuple[str, str]] = []
        seen_rooms: set[str] = set()
        for room_symbol, action in occurrences:
            if room_symbol in seen_rooms:
                continue
            seen_rooms.add(room_symbol)
            unique_rooms.append((room_symbol, action))
        if len(unique_rooms) != 2:
            continue
        (a_room, a_action), (b_room, b_action) = unique_rooms
        add_direct(a_room, b_room, a_action, "matching_inform7_generated_map_storage_door", door_symbol=door_symbol)
        add_direct(b_room, a_room, b_action, "matching_inform7_generated_map_storage_door", door_symbol=door_symbol)

    mapped_rooms = sum(1 for symbol in room_symbols if symbol_ids.get(symbol) in room_ids)
    return {
        "available": True,
        "source_format": "inform7-generated-map",
        "source_room_count": len(room_symbols),
        "mapped_source_room_count": mapped_rooms,
        "symbol_object_count": len(symbol_ids),
        "direction_count": direction_count,
        "edge_count": len(edges),
        "auto_inf_relative_path": auto_path.relative_to(source_root).as_posix(),
        "gameinfo_dbg_relative_path": (dbg_path.relative_to(source_root).as_posix() if dbg_path else ""),
        "debug_map_error": debug_map_error,
        "edges": list(edges.values()),
    }


def _matching_source_root(payload_root: Path, story_id: str, runtime_sha256: str) -> Path | None:
    """Find the exact source tree whose compiled Z-machine bytes match runtime.

    Prefer the packaged story source path. For newly introduced stories, also
    search the producer-owned sibling Sources tree by hash rather than by title
    or folder naming convention.
    """
    direct = payload_root / "Sources" / story_id
    if direct.is_dir() and _source_matches_runtime(direct, runtime_sha256)[0]:
        return direct
    source_roots = [payload_root.parent / "Sources"]
    # Generated graph products live below
    # Builds/InteractiveFiction/Intermediates/ProductStaging/<pack>, while the
    # freshly compiled runtime is owned by Builds/InteractiveFiction/Compiled and
    # its compiler artifacts are owned by Builds/InteractiveFiction/Sources.
    # The source tree itself does not contain the final runtime artifact, so it cannot prove
    # the runtime hash on its own.  Prove the sibling Compiled/<story_id> runtime
    # first, then admit only the same story_id's Sources tree.
    for ancestor in (payload_root, *payload_root.parents):
        if ancestor.name == "InteractiveFiction":
            sources_owner = ancestor / "Sources"
            compiled_owner = ancestor / "Compiled" / story_id
            project_source = ancestor / "Projects" / story_id / "Source"
            source_candidate = sources_owner / story_id

            # Projects/<STORY>/Source is now the mutable source authority and owns
            # the released runtime produced from that source.  GeneratedGraphs lives
            # below Intermediates, so deriving source ownership from output_dir (or
            # requiring the retired top-level Compiled tree) loses exact authored
            # topology on first launch.  Admit the Project source only when its own
            # compiled/released runtime proves the exact runtime hash.
            if project_source.is_dir() and _source_matches_runtime(
                project_source, runtime_sha256
            )[0]:
                return project_source

            if compiled_owner.is_dir():
                compiled_matches = any(
                    hashlib.sha256(path.read_bytes()).hexdigest().casefold() == str(runtime_sha256 or "").casefold().strip()
                    for path in _runtime_artifact_candidates(compiled_owner)
                )
                # Projects is the mutable source authority. Once this story's
                # freshly compiled runtime proves identity, topology must inspect
                # that exact project source rather than a stale acquired cache.
                if compiled_matches and project_source.is_dir():
                    return project_source
                if compiled_matches and source_candidate.is_dir():
                    return source_candidate
            source_roots.append(sources_owner)
            break
    for producer_sources in source_roots:
        if producer_sources.is_dir():
            for candidate in sorted(path for path in producer_sources.iterdir() if path.is_dir()):
                if _source_matches_runtime(candidate, runtime_sha256)[0]:
                    return candidate
    if direct.is_dir():
        return direct
    return None



def _normalized_source_text(value: Any) -> str:
    """Normalize authored/runtime prose for exact-source identity correlation."""
    return "".join(ch for ch in str(value or "").casefold() if ch.isalnum())


def _runtime_object_string_candidates(node: dict[str, Any]) -> list[str]:
    """Return decoded runtime strings carried by one Z-machine object."""
    values = [str(node.get("name") or "")]
    for prop in node.get("properties", []):
        if not isinstance(prop, dict):
            continue
        for interpretation in prop.get("interpretations", []) if isinstance(prop.get("interpretations"), list) else []:
            if isinstance(interpretation, dict) and interpretation.get("kind") == "packed_string_candidate":
                text = str(interpretation.get("text") or "").strip()
                if text:
                    values.append(text)
    return values


def _zil_room_symbol_object_ids(
    source_root: Path,
    model: dict[str, Any],
    graph_nodes: list[dict[str, Any]],
) -> dict[str, str]:
    """Map authored ZIL room symbols to runtime object IDs without guessing.

    Prefer compiler-generated ``*dat.zap`` object order when available.  Older
    preserved Infocom source trees often omit that generated file; for those,
    correlate authored room DESC/LDESC strings with decoded strings from the
    *exact matching compiled runtime*.  Duplicate printed room names are accepted
    only when LDESC evidence uniquely distinguishes the runtime object.
    """
    direct = _zil_symbol_object_ids(source_root)
    if direct:
        return direct

    objects = [
        node for node in graph_nodes
        if isinstance(node, dict) and str(node.get("type") or "") == "object"
    ]
    by_name: dict[str, list[dict[str, Any]]] = {}
    normalized_strings: dict[str, list[str]] = {}
    for node in objects:
        node_id = str(node.get("id") or "")
        key = _normalized_source_text(node.get("name"))
        if key:
            by_name.setdefault(key, []).append(node)
        normalized_strings[node_id] = [
            normalized for normalized in
            (_normalized_source_text(value) for value in _runtime_object_string_candidates(node))
            if normalized
        ]

    mapping: dict[str, str] = {}
    claimed: set[str] = set()
    unresolved: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    for symbol, room in model.get("rooms", {}).items():
        candidates = by_name.get(_normalized_source_text(room.get("desc")), [])
        if len(candidates) == 1:
            node_id = str(candidates[0].get("id") or "")
            if node_id and node_id not in claimed:
                mapping[symbol] = node_id
                claimed.add(node_id)
                continue
        unresolved.append((symbol, room, candidates))

    # Resolve duplicate printed names only from distinctive authored long prose.
    # Decoder strings can be truncated, so a substantial exact normalized prefix
    # is sufficient; ties remain unresolved rather than guessed.
    for symbol, room, candidates in unresolved:
        source_long = _normalized_source_text(room.get("ldesc"))
        if len(source_long) < 24 or not candidates:
            continue
        scored: list[tuple[int, str]] = []
        for node in candidates:
            node_id = str(node.get("id") or "")
            if not node_id or node_id in claimed:
                continue
            best = 0
            for runtime_text in normalized_strings.get(node_id, []):
                limit = min(len(source_long), len(runtime_text))
                common = 0
                while common < limit and source_long[common] == runtime_text[common]:
                    common += 1
                best = max(best, common)
            if best >= 24:
                scored.append((best, node_id))
        scored.sort(reverse=True)
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            mapping[symbol] = scored[0][1]
            claimed.add(scored[0][1])
    return mapping


def _inform7_room_symbol_object_ids(
    source_root: Path,
    graph_nodes: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Map compiler-authored Inform 7 room symbols to exact Z-machine object IDs.

    ``auto.inf`` declares every K1_room symbol. Modern Inform runtimes preserve
    that exact compiler symbol as the object's static short name; older toolchains
    may also provide ``gameinfo.dbg``. Both forms are compiler identity, so this
    mapping remains deterministic even when printed room names are duplicated.
    """
    compiler_roots = _authoritative_inform7_compiler_roots(source_root)
    auto_candidates = sorted(
        path for root in compiler_roots for path in root.rglob("auto.inf") if path.is_file()
    )
    dbg_candidates = sorted(
        path for root in compiler_roots for path in root.rglob("gameinfo.dbg") if path.is_file()
    )
    if not auto_candidates:
        return {}
    text = auto_candidates[0].read_text(encoding="utf-8", errors="ignore")
    room_symbols = {
        match.group(1)
        for match in re.finditer(r"K1_room\s+([^\s]+).*?\n;", text, re.DOTALL)
    }
    if not room_symbols:
        return {}

    result: dict[str, str] = {}

    room_symbol_by_key: dict[str, list[str]] = {}
    for room_symbol in room_symbols:
        room_symbol_by_key.setdefault(_inform7_compiler_symbol_key(room_symbol), []).append(room_symbol)

    # Modern Inform Z-machine builds preserve the compiler symbol as the
    # object's static short name. Resolve it directly.  Apostrophes are the one
    # representation boundary Inform changes between authored/generated forms,
    # so compare canonical compiler-symbol spellings and require uniqueness.
    for node in graph_nodes or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        runtime_name = str(node.get("name") or "").strip()
        if not node_id or not (runtime_name.startswith("(") and runtime_name.endswith(")")):
            continue
        runtime_symbol = runtime_name[1:-1].strip()
        matches = room_symbol_by_key.get(_inform7_compiler_symbol_key(runtime_symbol), [])
        if len(matches) == 1:
            result[matches[0]] = node_id

    # Older Inform toolchains may provide gameinfo.dbg instead.  Use it only to
    # fill symbols not already proven directly by the runtime object table.
    if dbg_candidates:
        try:
            root = ET.parse(dbg_candidates[0]).getroot()
        except (ET.ParseError, OSError):
            root = None
        if root is not None:
            for node in root.findall("object"):
                symbol = str(node.findtext("identifier") or "").strip()
                if symbol not in room_symbols or symbol in result:
                    continue
                value = str(node.findtext("value") or "").strip()
                try:
                    number = int(value)
                except ValueError:
                    continue
                result[symbol] = f"object:{number}"
    return result


def _authoritative_inform6_source_files(source_root: Path, graph_nodes: list[dict[str, Any]]) -> list[Path]:
    """Select the Inform 6 game source that produced the current graph.

    Source bundles such as PunyInform contain demos and test games beside the
    requested game. Prefer the .inf whose ``Constant Story`` title matches the
    compiled graph's game node. Fall back to the available source set when the
    bundle does not expose a Story constant.
    """
    source_files = sorted(Path(source_root).rglob("*.inf"))
    if len(source_files) <= 1:
        return source_files

    def normalize(value: Any) -> str:
        return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())

    game_titles = {
        normalize(node.get("name"))
        for node in graph_nodes
        if isinstance(node, dict) and str(node.get("id") or "") == "game"
    }
    game_titles.discard("")
    if not game_titles:
        return source_files

    matches: list[Path] = []
    story_pattern = re.compile(r'(?im)^\s*Constant\s+Story\s+"([^"\n]+)"\s*;')
    for path in source_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        match = story_pattern.search(text)
        if match and normalize(match.group(1)) in game_titles:
            matches.append(path)
    return matches or source_files


def _inform6_room_symbol_object_ids(source_root: Path, graph_nodes: list[dict[str, Any]]) -> dict[str, str]:
    """Map classic Inform 6/PunyInform Object-style rooms onto compiled nodes.

    Inform 6 does not require a Room class. A room is structurally established
    here by having at least one authored directional ``*_to`` property. Mapping
    to the exact compiled graph is then by the declaration's printed name.
    """
    source_files = _authoritative_inform6_source_files(source_root, graph_nodes)
    if not source_files:
        return {}
    source_text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in source_files)
    declaration = re.compile(
        r'(?m)^\s*(Room|Object|[A-Z][A-Za-z_0-9]*)\s+([A-Za-z_][A-Za-z_0-9]*)\s+"([^"\n]*)"'
    )
    declarations = list(declaration.finditer(source_text))
    if not declarations:
        return {}

    def normalize(value: Any) -> str:
        return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())

    nodes_by_name: dict[str, list[str]] = {}
    for node in graph_nodes:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "")
        name = normalize(node.get("name"))
        if node_id and name:
            nodes_by_name.setdefault(name, []).append(node_id)

    direction_property = re.compile(
        r"\b(?:n|s|e|w|ne|nw|se|sw|u|d|in|out)_to\s+",
        re.IGNORECASE,
    )
    result: dict[str, str] = {}
    for index, match in enumerate(declarations):
        declaration_end = declarations[index + 1].start() if index + 1 < len(declarations) else len(source_text)
        block = source_text[match.end():declaration_end]
        if match.group(1).casefold() != "room" and not direction_property.search(block):
            continue
        candidates = nodes_by_name.get(normalize(match.group(3)), [])
        if len(candidates) == 1:
            result[match.group(2)] = candidates[0]
    return result


def promote_matching_source_rooms(
    graph: dict[str, Any],
    output_dir: Path,
    *,
    runtime_sha256: str,
) -> dict[str, Any]:
    """Promote exact-runtime-matching source-authored rooms before replay inference."""
    story_id = str(graph.get("story_id") or "")
    payload_root = Path(output_dir).parent.parent
    source_root = _matching_source_root(payload_root, story_id, runtime_sha256)
    if source_root is None or not source_root.is_dir():
        return {"available": False, "reason": "matching_source_directory_missing", "promoted_room_count": 0}
    matched, compiled_relative = _source_matches_runtime(source_root, runtime_sha256)
    if not matched:
        return {"available": False, "reason": "source_compiled_runtime_hash_mismatch_or_missing", "promoted_room_count": 0}

    # Inform 7 has exact symbol/object IDs in gameinfo.dbg.  ZIL source trees may
    # instead require exact-runtime string correlation when generated dat.zap is
    # absent.
    model = _zil_source_model(source_root)
    source_format = "zil"
    source_rooms = model.get("rooms", {})
    if source_rooms:
        symbol_ids = _zil_room_symbol_object_ids(source_root, model, list(graph.get("nodes", [])))
    else:
        # Inform 7 compiler artifacts provide exact room/object identity without
        # relying on printed names or replay visitation.  This makes source-authored
        # structure the bootstrap authority for CinterForge-authored Inform games.
        symbol_ids = _inform7_room_symbol_object_ids(source_root, list(graph.get("nodes", [])))
        source_rooms = {symbol: {} for symbol in symbol_ids}
        source_format = "inform7-generated-map" if symbol_ids else "non_zil_or_no_inform7_rooms"
        if not source_rooms:
            # Classic Inform 6 and PunyInform often declare rooms as ordinary
            # Object declarations. Direction-bearing source objects are exact
            # structural room evidence for the runtime compiled from this source.
            symbol_ids = _inform6_room_symbol_object_ids(source_root, list(graph.get("nodes", [])))
            source_rooms = {symbol: {} for symbol in symbol_ids}
            if symbol_ids:
                source_format = "inform6-authored"
            else:
                return {
                    "available": True,
                    "runtime_match": True,
                    "compiled_runtime_relative_path": compiled_relative,
                    "source_format": source_format,
                    "promoted_room_count": 0,
                }
    nodes_by_id = {str(node.get("id") or ""): node for node in graph.get("nodes", []) if isinstance(node, dict)}

    # K1_room is the compiler's exact room-kind catalog for this exact Inform 7
    # runtime.  Once available it outranks heuristic Z-machine room inference in
    # both directions: promote every K1_room object and remove room classification
    # from objects the compiler says are not rooms.  Without this, an equal-sized
    # heuristic set can contain the wrong objects, causing valid Map_Storage exits
    # to disappear even though the reported room count looks correct.
    demoted = 0
    if source_format == "inform7-generated-map":
        exact_room_ids = {str(node_id) for node_id in symbol_ids.values() if node_id}
        for node_id, node in nodes_by_id.items():
            if node_id in exact_room_ids:
                continue
            if str(node.get("semantic_role") or "") != "room" and not bool(node.get("structurally_inferred_room")):
                continue
            node["semantic_role"] = "object"
            node.pop("structurally_inferred_room", None)
            node.pop("room_inference_basis", None)
            node["source_room_exclusion_basis"] = "exact_runtime_matching_inform7_k1_room_catalog"
            demoted += 1

    promoted = 0
    already_rooms = 0
    for symbol in source_rooms:
        node_id = symbol_ids.get(symbol)
        node = nodes_by_id.get(str(node_id or ""))
        if not node:
            continue
        node["source_room_symbol"] = symbol
        if source_format == "inform6-authored":
            node["source_room_name"] = str(node.get("name") or symbol)
        else:
            node["source_room_name"] = _inform7_compiler_symbol_display_name(symbol)

        # A heuristic traversal pass may have attached the printed name of a
        # visible object (door, key, container, etc.) to this static object before
        # exact K1_room identity was known.  That label is presentation evidence,
        # not identity.  Discard it unless it agrees with the compiler room symbol.
        matched_room_name = str(node.get("matched_room_name") or "").strip()
        if source_format != "inform6-authored" and matched_room_name and not _inform7_symbol_matches_printed_name(symbol, matched_room_name):
            node["discarded_heuristic_room_name"] = matched_room_name
            node["matched_room_name"] = _inform7_compiler_symbol_display_name(symbol)

        if str(node.get("semantic_role") or "") == "room" or bool(node.get("structurally_inferred_room")):
            already_rooms += 1
            node["room_inference_basis"] = (
                "exact_runtime_matching_authored_zil_room" if source_format == "zil"
                else "exact_runtime_matching_authored_inform6_room" if source_format == "inform6-authored"
                else "exact_runtime_matching_authored_inform7_room"
            )
            continue
        node["semantic_role"] = "room"
        node["structurally_inferred_room"] = True
        node["room_inference_basis"] = (
            "exact_runtime_matching_authored_zil_room" if source_format == "zil"
            else "exact_runtime_matching_authored_inform6_room" if source_format == "inform6-authored"
            else "exact_runtime_matching_authored_inform7_room"
        )
        promoted += 1
    return {
        "available": True,
        "runtime_match": True,
        "compiled_runtime_relative_path": compiled_relative,
        "source_format": source_format,
        "source_room_count": len(source_rooms),
        "mapped_source_room_count": len(symbol_ids),
        "promoted_room_count": promoted,
        "already_room_count": already_rooms,
        "demoted_non_room_count": demoted,
    }


_I7_DIRECTION_INVERSE = {
    "north":"south", "south":"north", "east":"west", "west":"east",
    "northeast":"southwest", "southwest":"northeast",
    "northwest":"southeast", "southeast":"northwest",
    "above":"down", "below":"up", "up":"down", "down":"up",
}


def _mask_inform7_comments(text: str) -> tuple[str, bool, bool]:
    """Return offset-preserving source, generated marker, and unfinished-text flag."""
    # Mask comments without changing source offsets. Brackets in strings are
    # Inform substitutions, not comments. Nested comments are legal.
    chars = list(text)
    depth = 0
    quoted = False
    generated = False
    comment_start = None
    for pos, char in enumerate(text):
        if depth:
            if char == '[':
                depth += 1
            elif char == ']':
                depth -= 1
                if depth == 0 and text[comment_start + 1:pos].strip().casefold() == 'cinterforge: generated source':
                    generated = True
            if char != '\n':
                chars[pos] = ' '
        elif char == '"':
            quoted = not quoted
        elif char == '[' and not quoted:
            comment_start = pos
            depth = 1
            chars[pos] = ' '
    return ''.join(chars), generated, bool(depth or quoted)


def _scan_inform7_declarations(text, masked, span, issue):
    """Separate top-level declarations, headings and rule bodies with source spans."""
    # Parse only non-indented declarations. A colon starts a rule body; its
    # statements are not initial-world assertions. Table rows and embedded I6
    # are deliberately opaque. Preserve offsets for editor navigation.
    statements: list[tuple[str, dict[str, int]]] = []
    headings: list[dict[str, Any]] = []
    title = None
    rules: list[dict[str, Any]] = []
    start: int | None = None
    offset = 0
    table = False
    embedded = False
    heading_pattern = re.compile(r'(?i)^(volume|book|part|chapter|section)\s+(.+)$')
    for line in masked.splitlines(keepends=True):
        stripped = line.strip()
        if not stripped:
            table = False
            offset += len(line)
            continue
        # An embedded I6 block can contain arbitrary unindented punctuation.
        if embedded or stripped.startswith('(-') or stripped.casefold().startswith('include (-'):
            embedded = '-)' not in stripped
            offset += len(line)
            continue
        if table or re.match(r'(?i)^table\s+of\b', stripped):
            if not table:
                issue('opaque-table', 'Table requires compiler semantic analysis', span(offset, offset + len(line)))
            table = True
            offset += len(line)
            continue
        if start is None and line[0].isspace():
            offset += len(line)
            continue
        heading = heading_pattern.fullmatch(stripped)
        if start is None and heading:
            headings.append({'level': heading[1].casefold(), 'name': heading[2], 'span': span(offset, offset + len(line))})
            offset += len(line)
            continue
        if start is None and (title_match := re.fullmatch(r'"([^"\n]*)"(?:\s+by\s+(.+))?', stripped, re.I)):
            if title is None and not statements:
                title = {'title': title_match[1], 'author': title_match[2]}
            offset += len(line)
            continue
        if start is None:
            start = offset + len(line) - len(line.lstrip())
        # Rescan pending multiline declaration from its start so punctuation
        # in quotes on previous lines cannot be mistaken for a terminator.
        end = offset + len(line)
        cursor = start
        for token in re.finditer(r'"[^"\n]*(?:\n[^"\n]*)*"|"|[.:]', masked[start:end]):
            value = token.group()
            if value == '"':
                break  # unfinished string: wait for a later line
            if value.startswith('"'):
                quote_end = start + token.end()
                # Inform accepts the sentence's period inside a final quoted
                # description. Do not concatenate the next declaration with it.
                if value[-2:-1] in {'.', '!', '?'} and not masked[quote_end:end].strip():
                    candidate = masked[cursor:quote_end].strip()
                    first = cursor + len(masked[cursor:quote_end]) - len(masked[cursor:quote_end].lstrip())
                    if candidate:
                        statements.append((candidate, span(first, quote_end)))
                    cursor = quote_end
                continue
            pos = start + token.start()
            candidate = masked[cursor:pos].strip()
            if not candidate:
                cursor = pos + 1
                continue
            first = cursor + len(masked[cursor:pos]) - len(masked[cursor:pos].lstrip())
            where = span(first, pos + 1)
            if value == ':':
                body_end = end
                for body_line in masked[end:].splitlines(keepends=True):
                    if body_line.strip() and not body_line[0].isspace():
                        break
                    body_end += len(body_line)
                rules.append({'header': candidate, 'span': where,
                              'body': text[pos + 1:body_end].strip(),
                              'body_span': span(pos + 1, body_end)})
                cursor = end
                break
            # Normalize grammar whitespace only, never literal text.
            normalized = re.sub(r'"[^"]*"|\s+', lambda m: m.group() if m.group().startswith('"') else ' ', candidate)
            statements.append((normalized, where))
            cursor = pos + 1
        remainder = masked[cursor:end]
        start = cursor + len(remainder) - len(remainder.lstrip()) if remainder.strip() else None
        offset = end
    if start is not None:
        issue('incomplete-declaration', 'Unterminated top-level declaration', span(start, len(text)))
    return statements, headings, title, rules


def inform7_source_outline(text: str) -> dict[str, Any]:
    """Read the supported declarative Inform 7 profile without a story binary.

    This is provisional source evidence, not a compiler or a solver. All
    identities are source-local unless an explicit authored key is supplied.
    Physical overlays remain independent inputs; no JSON or executable access.
    """
    masked, generated, incomplete = _mask_inform7_comments(text)
    diagnostics: list[dict[str, Any]] = []
    def span(start: int, end: int) -> dict[str, int]:
        return {'start': start, 'end': end, 'line': text.count('\n', 0, start) + 1,
                'column': start - text.rfind('\n', 0, start)}
    def issue(code: str, message: str, where: dict[str, int]) -> None:
        diagnostics.append({'code': code, 'message': message, 'span': where})
    if incomplete:
        issue('incomplete-text', 'Unclosed comment or quoted text', span(0, len(text)))

    statements, headings, title, rules = _scan_inform7_declarations(text, masked, span, issue)

    def name(value: str) -> str:
        return re.sub(r'^the\s+', '', value.strip(), flags=re.I)
    def key(value: str) -> str:
        return name(value).casefold()
    kinds = {'room': None, 'person': None, 'thing': None, 'man': 'person', 'woman': 'person',
             'animal': 'person', 'container': 'thing', 'supporter': 'thing', 'door': 'thing',
             'device': 'thing', 'vehicle': 'thing', 'backdrop': 'thing', 'region': None}
    for statement, where in statements:
        match = re.fullmatch(r'(?i)(?:a|an) (.+?) is a kind of (?:a |an )?(.+)', statement)
        if match:
            child, parent = map(key, match.groups())
            if child in kinds and kinds[child] != parent:
                issue('kind-conflict', statement, where)
            else:
                kinds[child] = parent
    def category(kind: str) -> str | None:
        seen = set()
        while kind not in seen:
            if kind in {'room', 'person', 'thing', 'region'}:
                return kind
            seen.add(kind)
            parent = kinds.get(kind)
            if parent is None:
                break
            kind = parent
        return None

    entities: dict[str, dict[str, Any]] = {}
    properties = []
    placements = []
    directions = []
    actions = []
    scenes = []
    scene_transitions = []
    tests = []
    start_room = None
    player_name = None
    door_sides = []
    initial_assertions = []
    metadata = dict(title or {})
    kind_defaults = []
    grammar = []
    keyed_things = {key(m[1]) for statement, _ in statements
                    if (m := re.fullmatch(r'(?i)(?:the )?thing-key of (.+?) is "[^"]+"', statement))}
    for statement, where in statements:
        if (maximum := re.fullmatch(r'(?i)the maximum score is (\d+)', statement)):
            metadata['maximum_score'] = int(maximum[1])
            continue
        if (default := re.fullmatch(r'(?i)(?:a|an) (.+?) is usually (.+)', statement)):
            kind_defaults.append({'kind': key(default[1]), 'state': key(default[2]), 'span': where})
            continue
        match = re.fullmatch(r'(?i)the story (headline|genre|description) is "(.*)"', statement)
        if match:
            metadata[match[1].casefold()] = match[2]
            continue
        match = re.fullmatch(r'(?i)(?:the )?player is (?!in |a |an )(.+)', statement)
        if match:
            player_name = name(match[1])
            continue
        match = re.fullmatch(r'(?i)(.+?) is (north|south|east|west|northeast|northwest|southeast|southwest|above|below|up|down)(?: of| from)? (.+?) and (north|south|east|west|northeast|northwest|southeast|southwest|above|below|up|down)(?: of| from)? (.+)', statement)
        if match:
            door_sides.append((*match.groups(), where))
            continue
        match = re.fullmatch(r'(?i)(.+?) are (animals|scenery) in (.+)', statement)
        if match:
            subject, kind, parent = match.groups()
            cat = 'person' if kind.casefold() == 'animals' else 'thing'
            entities[key(subject)] = {'name': name(subject), 'kind': kind.casefold(), 'category': cat,
                                      'key': None, 'properties': {}, 'span': where}
            placements.append((name(subject), 'in', name(parent), where))
            continue
        match = re.fullmatch(r'(?i)(.+?) are (in|on|carried by|worn by|part of) (.+)', statement)
        if match and key(match[1]) in keyed_things:
            subject, relation, parent = match.groups()
            entities[key(subject)] = {'name': name(subject), 'kind': 'thing', 'category': 'thing',
                                      'key': None, 'properties': {}, 'span': where}
            placements.append((name(subject), relation.casefold(), name(parent), where))
            continue
        if re.fullmatch(r'(?i)(?:a|an) .+? is a kind of .+', statement):
            continue
        match = re.fullmatch(r'(?i)(?:the )?player is in (.+)', statement)
        if match:
            if start_room is not None and key(start_room['room']) != key(match[1]):
                issue('conflicting-start', statement, where)
            start_room = {'room': name(match[1]), 'span': where}
            continue
        match = re.fullmatch(r'(?i)understand ("[^"]+"(?:\s+or\s+"[^"]+")*) as (.+)', statement)
        if match:
            grammar.append({'patterns': re.findall(r'"([^"]+)"', match[1]), 'target': name(match[2]), 'span': where})
            continue
        match = re.fullmatch(r'(?i)(.+?) is an? action (.+)', statement)
        if match:
            actions.append({'name': name(match[1]), 'definition': match[2], 'span': where})
            continue
        match = re.fullmatch(r'(?i)(.+?) is an? (recurring )?scene', statement)
        if match:
            scenes.append({'name': name(match[1]), 'recurring': bool(match[2]), 'span': where})
            continue
        # Named endings and alternative transition syntax must not vanish
        # from executable coverage just because the outline is provisional.
        if re.fullmatch(r'(?i)(.+?) ends (?!when\b).+ when .+', statement):
            issue('unsupported-scene-transition', statement, where)
            continue
        match = re.fullmatch(r'(?i)(.+?) (begins|ends) when (.+)', statement)
        if match:
            scene_transitions.append({'scene': name(match[1]), 'event': match[2].casefold(),
                                      'condition': match[3], 'span': where})
            continue
        match = re.fullmatch(r'(?i)test (.+?) with "(.*)"', statement)
        if match:
            tests.append({'name': match[1], 'commands': match[2], 'span': where})
            continue
        match = re.fullmatch(r'(?i)(?:the )?([\w-]+(?: name)?) of (.+?) is (.+)', statement)
        if match:
            properties.append((match[1].casefold(), name(match[2]), match[3], where))
            continue
        match = re.fullmatch(r'(?i)(.+?) is (north|south|east|west|northeast|northwest|southeast|southwest|above|below|up|down|inside|outside|in|out)(?: of| from)? (.+)', statement)
        if match:
            directions.append((name(match[1]), match[2].casefold(), name(match[3]), where))
            continue
        match = re.fullmatch(r'(?i)(.+?) is an? (.+?)(?: (in|on|carried by|worn by|part of) (.+))?', statement)
        if match:
            subject, kind, relation, parent = match.groups()
            if re.match(r'(?i)^(?:a|an|every|some|each)\s+', subject):
                continue
            kind = key(kind)
            cat = category(kind)
            if cat:
                identity = key(subject)
                if identity in entities:
                    issue('duplicate-declaration', statement, where)
                    continue
                entities[identity] = {'name': name(subject), 'kind': kind, 'category': cat,
                                      'key': None, 'properties': {}, 'span': where}
                if relation:
                    placements.append((name(subject), relation.casefold(), name(parent), where))
                continue
        match = re.fullmatch(r'(?i)(.+?) is (in|on|carried by|worn by|part of) (.+)', statement)
        if match:
            placements.append((name(match[1]), match[2].casefold(), name(match[3]), where))
            continue
        match = re.fullmatch(r'(?i)(.+?) is (canonical|inferred|lockable|locked|unlocked|open|closed|openable|fixed in place)(?: and (canonical|inferred|lockable|locked|unlocked|open|closed|openable|fixed in place))?', statement)
        if match:
            initial_assertions.append({'subject': name(match[1]), 'states': [v.casefold() for v in match.groups()[1:] if v], 'span': where})
            continue
        match = re.fullmatch(r'(?i)(.+?) unlocks (.+)', statement)
        if match:
            placements.append((name(match[1]), 'unlocks', name(match[2]), where))
            continue
        # Keep unsupported constructs as evidence rather than guessing. Shared
        # kind/property declarations, grammar, rules and options are not errors.
        if not re.match(r'(?i)^(use |understand |include |(?:a|an|the) .+ (?:has|can be|is usually) |the maximum score is )', statement):
            issue('unresolved-declaration', statement, where)

    # Second pass: resolve property assignments after all declarations exist.
    # Stable keys are authored, globally unique, and never compiler object IDs.
    seen_keys = {}
    for prop, subject, raw, where in properties:
        entity = entities.get(key(player_name if key(subject) == 'player' and player_name else subject))
        if entity is None:
            issue('unresolved-property-subject', subject, where)
            continue
        if prop in entity['properties']:
            issue('duplicate-property', f'{subject}: {prop}', where)
            continue
        literal: Any = raw
        if re.fullmatch(r'"[^"\n]*"', raw):
            literal = raw[1:-1]
        elif re.fullmatch(r'-?\d+', raw):
            literal = int(raw)
        entity['properties'][prop] = {'value': literal, 'span': where}
        if prop in {'location-key', 'character-key', 'thing-key'}:
            if not raw.startswith('"') or not raw.endswith('"') or not isinstance(literal, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', literal):
                issue('invalid-key', f'{subject}: {literal}', where)
                continue
            if literal in seen_keys or entity['key'] is not None:
                issue('duplicate-key', literal, where)
                continue
            seen_keys[literal] = subject
            entity['key'] = literal
    for entity in entities.values():
        if entity['key'] is None:
            issue('missing-key', entity['name'], entity['span'])
    # Third pass: resolve references to stable identities, retaining diagnostics
    # for incomplete or conflicting declarations.
    edges = []
    exit_targets: dict[tuple[str, str], str] = {}
    for child, direction, parent, where in directions:
        if not all(entities.get(key(n), {}).get('category') == 'room' for n in (child, parent)):
            issue('unresolved-direction', f'{child} {direction} {parent}', where)
            continue
        normalized = {'above': 'up', 'below': 'down', 'inside': 'in', 'outside': 'out'}.get(direction, direction)
        slot = (key(parent), normalized)
        if slot in exit_targets:
            issue('conflicting-exit' if exit_targets[slot] != key(child) else 'duplicate-exit',
                  f'{parent} {normalized} {child}', where)
            continue
        exit_targets[slot] = key(child)
        edges.append({'from': entities[key(parent)]['name'], 'to': entities[key(child)]['name'],
                      'from_key': entities[key(parent)]['key'], 'to_key': entities[key(child)]['key'],
                      'direction': normalized, 'basis': 'authored', 'span': where})
    portals = []
    opposites = {'north':'south', 'south':'north', 'east':'west', 'west':'east',
                 'northeast':'southwest', 'southwest':'northeast', 'northwest':'southeast',
                 'southeast':'northwest', 'up':'down', 'down':'up', 'above':'below', 'below':'above'}
    for door, direction_a, room_a, direction_b, room_b, where in door_sides:
        d, a, b = (entities.get(key(n)) for n in (door, room_a, room_b))
        direction_a, direction_b = direction_a.casefold(), direction_b.casefold()
        if not d or d['kind'] != 'door' or not a or not b or a['category'] != 'room' or b['category'] != 'room' or opposites.get(direction_a) != direction_b:
            issue('unresolved-door', f'{door}: {room_a}, {room_b}', where)
            continue
        portals.append({'name': d['name'], 'key': d['key'], 'sides': [{'room': a['name'], 'room_key': a['key'], 'direction': direction_a}, {'room': b['name'], 'room_key': b['key'], 'direction': direction_b}], 'span': where})
    relations = []
    for subject, relation, parent, where in placements:
        if player_name and key(parent) == 'player':
            parent = player_name
        if not player_name and key(parent) == 'player' and key(subject) in entities and relation in ('carried by', 'worn by'):
            relations.append({'from': entities[key(subject)]['name'], 'to': 'player',
                              'from_key': entities[key(subject)]['key'], 'to_key': '@player',
                              'relation': relation, 'basis': 'authored', 'span': where})
            continue
        if key(subject) not in entities or key(parent) not in entities:
            issue('unresolved-placement', f'{subject} {relation} {parent}', where)
            continue
        relations.append({'from': entities[key(subject)]['name'], 'to': entities[key(parent)]['name'],
                          'from_key': entities[key(subject)]['key'], 'to_key': entities[key(parent)]['key'],
                          'relation': relation, 'basis': 'authored', 'span': where})
    if start_room and entities.get(key(start_room['room']), {}).get('category') != 'room':
        issue('unresolved-start', start_room['room'], start_room['span'])
    return {'schema': 'cinterforge.inform7.source-outline.v1', 'evidence': 'provisional-authored-source',
            'compiler_resolved': False, 'source_mode': 'generated' if generated else 'authored',
            'source_editable': not generated, 'source_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
            'entities': list(entities.values()), 'exits': edges, 'placements': relations, 'start': start_room,
            'headings': headings, 'actions': actions, 'rules': rules, 'scenes': scenes, 'scene_transitions': scene_transitions, 'tests': tests,
            'portals': portals, 'player': player_name, 'metadata': metadata, 'grammar': grammar,
            'initial_assertions': initial_assertions, 'kind_defaults': kind_defaults, 'diagnostics': diagnostics}




def inform7_world_index(html_text: str) -> dict[str, Any]:
    """Read Inform 10.1's World index, not auto.inf, gameinfo.dbg or bytecode.

    This is a reader for the pinned compiler's HTML output. It reports what the
    index contains; callers must establish freshness separately. Repeated door
    records are merged, and missing authored identities are never guessed.
    """
    import html

    def plain(markup: str) -> str:
        return ' '.join(html.unescape(re.sub(r'<[^>]*>', '', markup)).split())

    records: dict[tuple[str, str], dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    current = None
    for paragraph in re.finditer(r'<p\s+class="(tightin1|hangingin1)"[^>]*>(.*?)</p>', html_text, re.S | re.I):
        style, markup = paragraph.groups()
        value = plain(markup)
        # A World-index object starts with a kind hierarchy followed by its
        # bold canonical name. The following paragraphs are its properties.
        header = re.fullmatch(r'(room|thing)(?:\s*>\s*[^>]+)*\s*>\s*(.+)', value)
        if style == 'tightin1' and header and re.search(r'<b>.*?</b>\s*$', markup, re.S | re.I):
            names = value.split(' > ')
            if len(names) < 2:
                current = None
                continue
            name = names[-1]
            kinds = names[:-1]
            category = 'room' if kinds[0] == 'room' else 'person' if 'person' in kinds else 'thing'
            line = re.search(r'href="source:story\.ni#line(\d+)"', markup)
            record_key = (category, name.casefold())
            current = records.setdefault(record_key, {'name':name, 'category':category,
                'kind':kinds[-1], 'kind_path':kinds, 'key':None, 'properties':{},
                'source_line':int(line[1]) if line else None, 'exits':[]})
            if current['kind_path'] != kinds:
                diagnostics.append({'code':'index-kind-conflict','message':name})
            continue
        if current is None:
            continue
        if style == 'hangingin1':
            prop = re.match(r'^([^:]+):\s*<span\s+class="indexdullblue"[^>]*>(.*?)</span>', markup, re.S | re.I)
            if prop:
                label, literal = plain(prop[1]), plain(prop[2])
                if literal.startswith('"') and literal.endswith('"'):
                    literal = literal[1:-1]
                old = current['properties'].get(label)
                if old is not None and old != literal:
                    diagnostics.append({'code':'index-property-conflict','message':f'{current["name"]}: {label}'})
                else:
                    current['properties'][label] = literal
        elif style == 'tightin1' and value.startswith('initial location:'):
            location = value.removeprefix('initial location:').strip()
            old = current.get('initial_location')
            if old is not None and old != location:
                diagnostics.append({'code':'index-location-conflict','message':current['name']})
            else:
                current['initial_location'] = location
        elif style == 'tightin1' and current['category'] == 'room':
            exit_match = re.fullmatch(r'(north|south|east|west|northeast|northwest|southeast|southwest|up|down|inside|outside|in|out) to (.+?)(?: via (.+))?', value, re.I)
            if exit_match:
                direction, target, portal = exit_match.groups()
                edge = {'direction':{'inside':'in','outside':'out'}.get(direction.casefold(),direction.casefold()), 'target':target, 'portal':portal}
                if edge not in current['exits']:
                    current['exits'].append(edge)
    for row in records.values():
        prop = {'room':'location-key','person':'character-key','thing':'thing-key'}[row['category']]
        literal = row['properties'].get(prop)
        if isinstance(literal, str) and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', literal):
            row['key'] = literal
    if not any(row['category'] == 'room' for row in records.values()):
        raise ValueError('Inform World index contains no recognized room records')
    return {'entities':list(records.values()), 'diagnostics':diagnostics,
            'index_sha256':hashlib.sha256(html_text.encode('utf-8')).hexdigest()}


def resolve_inform7_world_index(outline: dict[str, Any], index: dict[str, Any]) -> dict[str, Any]:
    """Join compiler World records to source identities without object numbers.

    The result is candidate evidence; only a successful fresh compiler run may
    mark the world resolved. Source actions/rules/scenes remain source evidence.
    """
    from copy import deepcopy
    result = deepcopy(outline)
    diagnostics = list(index['diagnostics'])
    keyed: dict[str, list[dict]] = {}
    for row in index['entities']:
        if row['key']:
            keyed.setdefault(row['key'], []).append(row)
    authored = {e['key']:e for e in outline['entities'] if e.get('key')}
    if len(authored) != len(outline['entities']):
        diagnostics.append({'code':'source-identity-incomplete','message':'Every authored entity must have a unique stable key'})
    # The standard Inform player is an engine object, not an authored entity.
    # Do not suppress a user-authored player with an explicit key.
    unkeyed = [r for r in index['entities'] if not r['key'] and not
               (r['category']=='person' and r['name'].casefold()=='yourself' and
                not any(e['name'].casefold()=='yourself' for e in outline['entities']))]
    for row in unkeyed:
        diagnostics.append({'code':'compiler-missing-key','message':row['name']})
    for key, rows in keyed.items():
        if len(rows) != 1:
            diagnostics.append({'code':'compiler-duplicate-key','message':key})
        elif key not in authored:
            diagnostics.append({'code':'compiler-only-key','message':key})
    for entity in result['entities']:
        matches = keyed.get(entity.get('key'), [])
        if len(matches) != 1 or matches[0]['category'] != entity['category']:
            diagnostics.append({'code':'compiler-identity-unresolved','message':entity['name']})
            continue
        entity['compiler'] = matches[0]
    names: dict[str, list[dict]] = {}
    for row in index['entities']:
        if row['key'] and row['category'] == 'room':
            names.setdefault(row['name'].casefold(), []).append(row)
    exits = []
    for row in index['entities']:
        if row['category'] != 'room' or not row['key']:
            continue
        for edge in row['exits']:
            targets = names.get(edge['target'].casefold(), [])
            if len(targets) != 1:
                diagnostics.append({'code':'compiler-exit-unresolved','message':f'{row["name"]} {edge["direction"]} {edge["target"]}'})
                continue
            exits.append({'from_key':row['key'],'to_key':targets[0]['key'],
                          'from':row['name'],'to':targets[0]['name'],
                          'direction':edge['direction'],'portal':edge['portal'],
                          'basis':'inform-world-index'})
    result['compiler_world'] = {'index_sha256':index['index_sha256'], 'entities':index['entities'],
                                'exits':exits, 'diagnostics':diagnostics}
    result['compiler_resolved'] = False
    return result


def reconcile_inform7_map(outline: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Compare authored room identities with map.json, without changing either.

    Compiler object numbers are opaque overlay keys, never source identities.
    A missing match is provisional until compiler semantics are resolved.
    """
    rooms = overlay.get('rooms')
    if not isinstance(rooms, dict):
        raise ValueError('map.json rooms must be an object')
    entities = [e for e in outline.get('entities', []) if e.get('category') == 'room']
    by_key: dict[str, list] = {}
    by_location: dict[str, list] = {}
    by_name: dict[str, list] = {}
    def label_key(value: str) -> str:
        return ' '.join(value.casefold().replace('’', "'").replace('-', ' ').split())
    for entity in entities:
        printed = entity.get('properties', {}).get('printed name', {}).get('value')
        for label in {entity['name'], printed or entity['name']}:
            by_name.setdefault(label_key(label), [])
            if entity not in by_name[label_key(label)]:
                by_name[label_key(label)].append(entity)
    composition = outline.get('composition') or {}
    members = {row['alias']: row['story_id'] for row in composition.get('members', [])}
    for e in entities:
        if e.get('key'):
            by_key.setdefault(e['key'], []).append(e)
    for map_key, node in rooms.items():
        if isinstance(node, dict) and isinstance(node.get('location_id'), str) and node['location_id']:
            by_location.setdefault(node['location_id'], []).append(map_key)
    conflicts = {d.get('message') for d in outline.get('diagnostics', []) if d.get('code') == 'duplicate-key'}
    results = []
    for map_key, node in rooms.items():
        node = node if isinstance(node, dict) else {}
        key = node.get('location_id')
        key = key if isinstance(key, str) and key else None
        candidates = by_key.get(key, [])
        coord = node.get('localXYZ')
        valid = isinstance(coord, list) and len(coord) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in coord)
        member = members.get(node.get('game'))
        if member or not key or key in conflicts or len(candidates) > 1 or len(by_location.get(key, [])) > 1:
            status = 'ambiguous'
        elif not candidates:
            status = 'map-only' if outline.get('compiler_resolved') else 'unconfirmed-map-only'
        else:
            status = 'matched' if valid else 'unplaced'
        row = {'status': status, 'location_id': key, 'map_key': map_key,
               'name': node.get('name') or map_key, 'xyz': coord if valid else None,
               'source': candidates[0] if len(candidates) == 1 and status != 'ambiguous' else None}
        if member:
            row['constituent_story_id'] = member
            row['reason'] = 'constituent-semantic-output-required'
        elif not key and isinstance(node.get('name'), str):
            suggested = by_name.get(label_key(node['name']), [])
            if len(suggested) == 1 and suggested[0].get('key') not in conflicts and suggested[0].get('key'):
                row['suggested_location_id'] = suggested[0]['key']
                row['reason'] = 'exact-name-suggestion-not-confirmed-identity'
        results.append(row)
    for e in entities:
        key = e.get('key')
        if not key or key not in by_location:
            results.append({'status': 'unplaced' if key else 'ambiguous',
                            'location_id': key, 'map_key': None, 'name': e['name'],
                            'xyz': None, 'source': e})
    return {'schema': 'cinterforge.inform7.map-reconciliation.v1',
            'compiler_resolved': bool(outline.get('compiler_resolved')),
            'source_mode': outline.get('source_mode', 'authored'),
            'source_editable': outline.get('source_editable', True),
            'coordinate_frame': 'project-local XYZ (excludes global scene group offsets)',
            'composition': composition or None, 'nodes': results}


def reconcile_inform7_inventory(outline: dict[str, Any], rows: list, category: str) -> dict[str, Any]:
    """Compare existing authored entity catalogs by stable IDs only.

    External-only merchandise is deliberately outside the Inform world. A
    provisional outline cannot establish that a catalog record is obsolete.
    """
    if category not in {'room', 'person', 'thing'} or not isinstance(rows, list):
        raise ValueError('Expected a room/person/thing catalog array')
    entities = [e for e in outline.get('entities', []) if e.get('category') == category]
    conflicts = {d.get('message') for d in outline.get('diagnostics', []) if d.get('code') == 'duplicate-key'}
    by_key = {}
    for entity in entities:
        if entity.get('key'):
            by_key.setdefault(entity['key'], []).append(entity)
    catalog_keys = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id']:
            catalog_keys[row['id']] = catalog_keys.get(row['id'], 0) + 1
    results = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Catalog entries must be objects')
        key = row.get('id')
        key = key if isinstance(key, str) and key else None
        candidates = by_key.get(key, [])
        if not key or re.fullmatch(r'(?i)object:\d+', key) or key in conflicts or catalog_keys[key] != 1 or len(candidates) > 1:
            status = 'ambiguous'
        elif row.get('runtime_representation') == 'external-only':
            status = 'external-only' if not candidates else 'external-conflict'
        elif candidates:
            status = 'matched'
        else:
            status = 'catalog-only' if outline.get('compiler_resolved') else 'unconfirmed-catalog-only'
        results.append({'id': key, 'name': row.get('name') or key or '(unnamed)', 'status': status})
    for entity in entities:
        key = entity.get('key')
        if not key or key not in catalog_keys:
            results.append({'id': key, 'name': entity['name'], 'status': 'story-only' if key else 'ambiguous',
                            'source_line': entity.get('span', {}).get('line')})
    counts = {}
    for result in results:
        status = result['status']
        counts[status] = counts.get(status, 0) + 1
    return {'counts': counts, 'issues': [r for r in results if r['status'] not in {'matched', 'external-only'}]}


def _inform7_cinterforge_export_topology(source_root: Path, room_ids: set[str], graph_nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Recover explicit CinterForge ROOM/EDGE export topology from Inform source.

    CinterForge-authored Inform projects can expose stable ``ROOM|...`` and
    ``EDGE|...`` records through their ``exportdata`` action.  Those records are
    authored structural data, not inferred geometry, and are therefore the most
    direct source representation available before executing the game.  Resolve
    their stable room keys through the accompanying ROOM display names and then
    onto the exact compiled graph's room objects.
    """
    source_files = _authoritative_inform7_source_files(source_root)
    if not source_files:
        return {"available": False, "reason": "inform7_source_missing", "edges": []}

    text = "\n".join(path.read_text(encoding="utf-8", errors="ignore") for path in source_files)

    def normalize_name(value: Any) -> str:
        return "".join(character for character in str(value or "").casefold() if character.isalnum())

    room_ids_by_name: dict[str, list[str]] = {}
    for node in graph_nodes:
        if not isinstance(node, dict):
            continue
        graph_room_id = str(node.get("id") or "")
        if graph_room_id not in room_ids:
            continue
        key = normalize_name(node.get("name"))
        if key:
            room_ids_by_name.setdefault(key, []).append(graph_room_id)

    exported_room_names: dict[str, str] = {}
    for match in re.finditer(r'(?m)^\s*say\s+"ROOM\|([^|"\r\n]+)\|([^|"\r\n]+)\|', text, re.IGNORECASE):
        stable_id = match.group(1).strip().casefold()
        display_name = match.group(2).strip()
        # Duplicate stable IDs are malformed export data.  Keep the first mapping
        # rather than silently redirecting existing EDGE records to a later room.
        exported_room_names.setdefault(stable_id, display_name)

    def graph_room_id(stable_id: str) -> str | None:
        display_name = exported_room_names.get(stable_id.casefold().strip())
        if not display_name:
            return None
        matches = room_ids_by_name.get(normalize_name(display_name), [])
        return matches[0] if len(matches) == 1 else None

    inverse = {
        "north": "south", "south": "north", "east": "west", "west": "east",
        "northeast": "southwest", "southwest": "northeast",
        "northwest": "southeast", "southeast": "northwest",
        "up": "down", "down": "up", "in": "out", "out": "in",
    }
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add_edge(source_id: str, target_id: str, action: str, portal: str = "") -> None:
        source_graph_id = graph_room_id(source_id)
        target_graph_id = graph_room_id(target_id)
        action = action.casefold().strip()
        if not source_graph_id or not target_graph_id or source_graph_id == target_graph_id or not action:
            return
        key = (source_graph_id, target_graph_id, action)
        edges.setdefault(key, {
            "type": "structural_exit",
            "from": source_graph_id,
            "to": target_graph_id,
            "action": action,
            "basis": "matching_inform7_cinterforge_export_edge",
            "speculative": False,
            "source_topology": True,
            "source_from_key": source_id,
            "source_to_key": target_id,
            **({"via_portal": portal, "portal_required": True} if portal else {}),
        })

    edge_pattern = re.compile(
        r'(?m)^\s*say\s+"EDGE\|([^|"\r\n]+)\|([^|"\r\n]+)\|([^|"\r\n\[]+?)(?:\|([^|"\r\n\[]+))?\[line break\]"\s*;',
        re.IGNORECASE,
    )
    for match in edge_pattern.finditer(text):
        source_key = match.group(1).strip().casefold()
        action = match.group(2).strip().casefold()
        target_key = match.group(3).strip().casefold()
        portal = (match.group(4) or "").strip().casefold()
        add_edge(source_key, target_key, action, portal)
        reverse_action = inverse.get(action)
        if reverse_action:
            add_edge(target_key, source_key, reverse_action, portal)

    return {
        "available": bool(edges),
        "runtime_match": True,
        "reason": "matching_inform7_cinterforge_export",
        "source_room_key_count": len(exported_room_names),
        "edge_count": len(edges),
        "edges": list(edges.values()),
    }


def _inform7_authored_topology(source_root: Path, room_ids: set[str], graph_nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Recover direct Inform 7 room relations from exact matching authored source.

    Parse sentence-sized declarations rather than line-sized declarations. Inform
    source commonly places several sentences on one physical line; the old regex
    could therefore absorb an earlier ``X is a room.`` sentence into the subject
    of the following directional sentence and fail room identity completely.
    """
    source_files = _authoritative_inform7_source_files(source_root)
    if not source_files:
        return {"available": False, "reason": "inform7_source_missing", "edges": []}

    text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in source_files
    )

    def normalize_name(value: Any) -> str:
        return "".join(character for character in str(value or "").casefold() if character.isalnum())

    room_ids_by_name: dict[str, list[str]] = {}
    for node in graph_nodes:
        if not isinstance(node, dict):
            continue
        room_id = str(node.get("id") or "")
        if room_id not in room_ids:
            continue
        key = normalize_name(node.get("name"))
        if key:
            room_ids_by_name.setdefault(key, []).append(room_id)

    def room_id(name: str) -> str | None:
        matches = room_ids_by_name.get(normalize_name(name), [])
        return matches[0] if len(matches) == 1 else None

    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add_edge(from_name: str, to_name: str, direction: str, basis: str) -> None:
        source_id = room_id(from_name)
        target_id = room_id(to_name)
        if not source_id or not target_id or source_id == target_id:
            return
        key = (source_id, target_id, direction)
        edges.setdefault(
            key,
            {
                "type": "structural_exit",
                "from": source_id,
                "to": target_id,
                "action": direction,
                "basis": basis,
                "speculative": False,
                "source_topology": True,
            },
        )

    directions = "north|south|east|west|northeast|northwest|southeast|southwest|above|below"
    name = r"[^.\n]+?"

    # Sentence-local matching is intentional. Multiple Inform declarations may be
    # written on one line, e.g. ``The Hall is a room. The Kitchen is east of the
    # Hall.``. Never allow the subject to cross the preceding period.
    direct = re.compile(
        rf"(?i)(?:^|[.])\s*(?:the\s+)?({name})\s+is\s+({directions})\s+of\s+(?:the\s+)?({name})\s*\.",
        re.MULTILINE,
    )
    vertical = re.compile(
        rf"(?i)(?:^|[.])\s*(?:the\s+)?({name})\s+is\s+(up|down)\s+from\s+(?:the\s+)?({name})\s*\.",
        re.MULTILINE,
    )

    for matcher in (direct, vertical):
        for match in matcher.finditer(text):
            child, direction, parent = (value.strip() for value in match.groups())
            direction = direction.casefold()
            if " door" in child.casefold() or child.casefold().endswith("door"):
                continue
            add_edge(parent, child, direction, "matching_inform7_source_direct_relation")
            inverse = _I7_DIRECTION_INVERSE.get(direction)
            if inverse:
                add_edge(child, parent, inverse, "matching_inform7_source_direct_relation")

    # Previously-declared doors can be positioned between two rooms in a separate
    # sentence: ``Outer Gate is east of A and west of B.``
    compound = re.compile(
        rf"(?i)(?:^|[.])\s*(?:the\s+)?({name})\s+is\s+({directions})\s+of\s+(?:the\s+)?({name})"
        rf"\s+and\s+({directions})\s+of\s+(?:the\s+)?({name})\s*\.",
        re.MULTILINE,
    )
    for match in compound.finditer(text):
        subject, direction_a, room_a, direction_b, room_b = (
            value.strip() for value in match.groups()
        )
        if room_id(subject) is not None:
            continue
        if room_id(room_a) is None or room_id(room_b) is None:
            continue
        direction_a = direction_a.casefold()
        direction_b = direction_b.casefold()
        if _I7_DIRECTION_INVERSE.get(direction_a) != direction_b:
            continue
        add_edge(room_a, room_b, direction_a, "matching_inform7_source_portal_relation")
        add_edge(room_b, room_a, direction_b, "matching_inform7_source_portal_relation")

    # Door declaration and placement may also share a physical line with other
    # sentences. Keep the match bounded to the two door sentences themselves.
    door = re.compile(
        rf"(?i)(?:^|[.])\s*(?:the\s+)?({name})\s+is\s+(?:a\s+)?(?:lockable\s+)?door\."
        rf"\s*it\s+is\s+({directions})\s+of\s+(?:the\s+)?({name})\s+and\s+"
        rf"({directions})\s+of\s+(?:the\s+)?({name})\s*\.",
        re.MULTILINE,
    )
    for match in door.finditer(text):
        _door_name, direction_a, room_a, direction_b, room_b = (
            value.strip() for value in match.groups()
        )
        direction_a = direction_a.casefold()
        direction_b = direction_b.casefold()
        if _I7_DIRECTION_INVERSE.get(direction_a) != direction_b:
            continue
        add_edge(room_a, room_b, direction_a, "matching_inform7_source_door_relation")
        add_edge(room_b, room_a, direction_b, "matching_inform7_source_door_relation")

    return {
        "available": bool(edges),
        "runtime_match": True,
        "reason": "matching_inform7_authored_source",
        "edges": list(edges.values()),
        "edge_count": len(edges),
    }


def _inform6_authored_topology(
    source_root: Path,
    room_ids: set[str],
    graph_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Extract literal Inform 6 room exits, including room-to-room door routines.

    This parser deliberately accepts only source-declared room symbols and
    explicit destination symbols. It never infers a passage from proximity.
    """
    source_files = _authoritative_inform6_source_files(source_root, graph_nodes)
    if not source_files:
        return {"available": False, "reason": "inform6_source_missing", "edges": []}

    source_text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in source_files)
    declaration = re.compile(
        r'(?m)^\s*(Room|Object|[A-Z][A-Za-z_0-9]*)\s+([A-Za-z_][A-Za-z_0-9]*)\s+"([^"\n]*)"'
    )
    declarations = list(declaration.finditer(source_text))
    # Inform 6 has no required ``Room`` declaration keyword. Classic Inform and
    # PunyInform commonly declare rooms as ordinary ``Object`` declarations.
    # Treat an authored object as a room when its own declaration carries a
    # directional exit property. This is structural source evidence and avoids
    # guessing from object names or runtime proximity.
    explicit_room_symbols = {
        match.group(2)
        for match in declarations
        if match.group(1).casefold() == "room"
    }

    declaration_blocks: dict[str, str] = {}
    for index, match in enumerate(declarations):
        declaration_end = declarations[index + 1].start() if index + 1 < len(declarations) else len(source_text)
        declaration_blocks[match.group(2)] = source_text[match.end():declaration_end]

    direction_property = re.compile(
        r"\b(?:n|s|e|w|ne|nw|se|sw|u|d|in|out)_to\s+",
        re.IGNORECASE,
    )
    directional_room_symbols = {
        symbol
        for symbol, block in declaration_blocks.items()
        if direction_property.search(block)
    }
    room_source_symbols = explicit_room_symbols | directional_room_symbols
    if not room_source_symbols:
        return {"available": False, "reason": "inform6_room_declarations_missing", "edges": []}
    room_declarations = [match for match in declarations if match.group(2) in room_source_symbols]

    def normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.casefold())

    nodes_by_name: dict[str, list[str]] = {}
    for node in graph_nodes:
        node_id = str(node.get("id") or "")
        if node_id not in room_ids:
            continue
        for name in (node.get("source_room_name"), node.get("matched_room_name"), node.get("name")):
            key = normalize(str(name or ""))
            if key:
                values = nodes_by_name.setdefault(key, [])
                if node_id not in values:
                    values.append(node_id)

    room_symbols: dict[str, str] = {}
    for match in room_declarations:
        candidates = nodes_by_name.get(normalize(match.group(3)), [])
        if len(candidates) == 1:
            room_symbols[match.group(2)] = candidates[0]

    # Reuse the declaration spans collected while identifying classic Inform 6
    # Object-style rooms. Property routines can contain nested semicolons; the
    # final ``has ...;`` line terminates the declaration.
    blocks = declaration_blocks

    # A source room can reference a Door whose door_to routine is deliberately
    # procedural.  Some Inform 6 games implement that routine through game-state
    # helpers rather than literal ``return room_symbol`` statements.  Preserve
    # the authored topology anyway when the Door itself is referenced by exactly
    # two rooms: those two room declarations are the door's structural endpoints.
    door_references: dict[str, list[tuple[str, str]]] = {}
    for room_symbol in room_symbols:
        room_block = blocks.get(room_symbol, "")
        for reference in re.finditer(
            r"\b(n|s|e|w|ne|nw|se|sw|u|d|in|out)_to\s+"
            r"([A-Za-z_][A-Za-z_0-9]*)\s*[,;]",
            room_block,
        ):
            target_symbol = reference.group(2)
            if target_symbol not in room_symbols:
                door_references.setdefault(target_symbol, []).append(
                    (room_symbol, reference.group(1))
                )

    doors: dict[str, dict[str, str]] = {}
    for symbol, block in blocks.items():
        direct = re.search(r"\bdoor_to\s+([A-Za-z_][A-Za-z_0-9]*)\s*[,;]", block)
        destinations: dict[str, str] = {}
        if direct and direct.group(1) in room_symbols:
            destinations["*"] = direct.group(1)
        routine = re.search(r"\bdoor_to\s+\[;(.*?)\]", block, re.DOTALL)
        if routine:
            for match in re.finditer(
                r"if\s*\(\s*self\s+in\s+([A-Za-z_][A-Za-z_0-9]*)\s*\)"
                r"\s*return\s+([A-Za-z_][A-Za-z_0-9]*)\s*;",
                routine.group(1), re.IGNORECASE,
            ):
                if match.group(1) in room_symbols and match.group(2) in room_symbols:
                    destinations[match.group(1)] = match.group(2)
        # If the procedural door_to body does not expose literal destinations,
        # two authored room exit properties naming the same Door still provide
        # exact endpoint identity.  This is structural evidence, not a proximity
        # guess, and covers stateful doors whose runtime routine returns true or
        # computes its destination indirectly.
        references = door_references.get(symbol, [])
        endpoint_rooms = []
        for room_symbol, _direction in references:
            if room_symbol not in endpoint_rooms:
                endpoint_rooms.append(room_symbol)
        if len(endpoint_rooms) == 2:
            first_room, second_room = endpoint_rooms
            destinations.setdefault(first_room, second_room)
            destinations.setdefault(second_room, first_room)

        if destinations:
            doors[symbol] = destinations

    directions = {
        "n": "north", "s": "south", "e": "east", "w": "west",
        "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
        "u": "up", "d": "down", "in": "in", "out": "out",
    }
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    for symbol, source_id in room_symbols.items():
        block = blocks.get(symbol, "")
        for match in re.finditer(
            r"\b(n|s|e|w|ne|nw|se|sw|u|d|in|out)_to\s+"
            r"([A-Za-z_][A-Za-z_0-9]*)\s*[,;]", block,
        ):
            direction = directions[match.group(1)]
            target_symbol = match.group(2)
            if target_symbol in room_symbols:
                destination = target_symbol
            else:
                destination = doors.get(target_symbol, {}).get(symbol) or doors.get(target_symbol, {}).get("*")
            if not destination or destination == symbol:
                continue
            target_id = room_symbols[destination]
            key = (source_id, target_id, direction)
            edges[key] = {
                "type": "structural_exit",
                "from": source_id,
                "to": target_id,
                "action": direction,
                "basis": "matching_inform6_source_literal_exit",
            }

    return {
        "available": True,
        "source_format": "inform6-authored",
        "mapped_source_room_count": len(room_symbols),
        "edge_count": len(edges),
        "edges": list(edges.values()),
    }


def source_topology_edges(
    source_root: Path,
    *,
    runtime_sha256: str,
    room_ids: set[str],
    graph_nodes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Recover evidence-backed direct and procedural structural edges from ZIL."""
    source_root = Path(source_root)
    matched, compiled_relative = _source_matches_runtime(source_root, runtime_sha256)
    if not matched:
        return {
            "available": False,
            "runtime_match": False,
            "reason": "source_compiled_runtime_hash_mismatch_or_missing",
            "edges": [],
        }

    # Inform 6 source is an independent authored topology authority. Direct
    # room exits and explicit door-to-room routines are recoverable even when
    # compiler property inference cannot resolve the door object as a room.
    inform6_report = _inform6_authored_topology(source_root, room_ids, graph_nodes or [])
    if inform6_report.get("available"):
        return {
            **inform6_report,
            "runtime_match": True,
            "compiled_runtime_relative_path": compiled_relative,
        }

    # Inform 7 gives us two independent pieces of exact build-time evidence:
    # compiler Map_Storage and the authored .ni relations that produced this exact
    # runtime.  Do not let an empty-but-readable Map_Storage report suppress the
    # authored topology.  This happened with Dracula: compiler artifacts were
    # present, so the generated report was marked available, but it contained zero
    # usable room edges.
    inform7_report = _inform7_generated_topology(source_root, room_ids, graph_nodes or [])
    exported_inform7 = _inform7_cinterforge_export_topology(source_root, room_ids, graph_nodes or [])
    authored_inform7 = _inform7_authored_topology(source_root, room_ids, graph_nodes or [])

    inform7_edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    for report in (inform7_report, exported_inform7, authored_inform7):
        for edge in report.get("edges", []) if isinstance(report, dict) else []:
            if not isinstance(edge, dict):
                continue
            key = (
                str(edge.get("from") or ""),
                str(edge.get("to") or ""),
                str(edge.get("action") or "").casefold().strip(),
            )
            if all(key):
                inform7_edges.setdefault(key, edge)

    if inform7_edges:
        return {
            "available": True,
            "runtime_match": True,
            "compiled_runtime_relative_path": compiled_relative,
            "source_format": "inform7-generated-and-authored",
            "generated_map_available": bool(inform7_report.get("available")),
            "generated_map_edge_count": int(inform7_report.get("edge_count") or 0),
            "cinterforge_export_available": bool(exported_inform7.get("available")),
            "cinterforge_export_edge_count": int(exported_inform7.get("edge_count") or 0),
            "authored_source_available": bool(authored_inform7.get("available")),
            "authored_source_edge_count": int(authored_inform7.get("edge_count") or 0),
            "edge_count": len(inform7_edges),
            "edges": list(inform7_edges.values()),
        }

    # If this is recognizably an Inform 7 source tree, report the empty result
    # explicitly instead of falling through into the unrelated ZIL parser.
    if inform7_report.get("available") or authored_inform7.get("reason") != "inform7_source_missing":
        return {
            "available": True,
            "runtime_match": True,
            "compiled_runtime_relative_path": compiled_relative,
            "source_format": "inform7-generated-and-authored",
            "generated_map_available": bool(inform7_report.get("available")),
            "generated_map_edge_count": int(inform7_report.get("edge_count") or 0),
            "cinterforge_export_available": bool(exported_inform7.get("available")),
            "cinterforge_export_edge_count": int(exported_inform7.get("edge_count") or 0),
            "authored_source_available": bool(authored_inform7.get("available")),
            "authored_source_edge_count": int(authored_inform7.get("edge_count") or 0),
            "edge_count": 0,
            "edges": [],
            "reason": "inform7_topology_contains_no_mapped_edges",
        }

    model = _zil_source_model(source_root)
    rooms: dict[str, dict[str, Any]] = model["rooms"]
    routines: dict[str, str] = model["routines"]
    objects: dict[str, dict[str, str | None]] = model["objects"]
    symbol_ids = _zil_room_symbol_object_ids(source_root, model, graph_nodes or [])
    facts = _source_routine_facts(model)
    room_symbols = set(rooms)
    room_tables = facts.get("__room_tables__", {})
    edges: dict[tuple[str, str, str, str], dict[str, Any]] = {}

    def add_edge(src_symbol: str, dst_symbol: str, *, edge_type: str, action: str, basis: str, source_routine: str | None = None) -> None:
        src = symbol_ids.get(src_symbol)
        dst = symbol_ids.get(dst_symbol)
        if not src or not dst or src == dst or src not in room_ids or dst not in room_ids:
            return
        key = (edge_type, src, dst, action)
        edges.setdefault(key, {
            "type": edge_type,
            "from": src,
            "to": dst,
            "action": action,
            "basis": basis,
            "speculative": False,
            "source_topology": True,
            "source_from_symbol": src_symbol,
            "source_to_symbol": dst_symbol,
            **({"source_routine": source_routine} if source_routine else {}),
            **({"solver_traversable": False} if edge_type == "structural_procedural_bridge" else {}),
        })

    # Authored direct room declarations are stronger topology evidence than
    # inferred property-number semantics and preserve their exact source symbol.
    for src_symbol, room in rooms.items():
        for exit_ in room.get("exits", []):
            target = str(exit_.get("target") or "")
            direction = str(exit_.get("direction") or "")
            if exit_.get("kind") == "TO" and target in room_symbols:
                add_edge(
                    src_symbol, target, edge_type="structural_exit", action=direction,
                    basis="matching_zil_source_direct_exit",
                )
                continue
            if exit_.get("kind") != "PER" or target not in routines:
                continue
            # A PER routine computes the destination.  Constant room values in
            # that routine are candidates selected by the routine itself; these
            # are topology evidence, but remain non-routable until runtime learns
            # the mechanic/state needed to choose one.
            destinations = _routine_destination_closure(target, facts, max_depth=1)
            destinations.update(facts[target].get("comma_room_refs", set()))
            for dst_symbol in destinations:
                add_edge(
                    src_symbol, dst_symbol, edge_type="structural_procedural_bridge",
                    action="procedural", basis="matching_zil_source_per_exit",
                    source_routine=target,
                )

    # Room ACTION routines can move HERE directly (the Zork II cage) or select
    # destinations from source tables (the Bank curtain state machine).
    for src_symbol, room in rooms.items():
        action_routine = room.get("action")
        for dst_symbol in _routine_destination_closure(action_routine, facts, max_depth=2):
            add_edge(
                src_symbol, dst_symbol, edge_type="structural_procedural_bridge",
                action="procedural", basis="matching_zil_source_room_action",
                source_routine=str(action_routine) if action_routine else None,
            )

    def containing_room(object_symbol: str) -> str | None:
        current = objects.get(object_symbol, {}).get("parent")
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            if current in rooms:
                return current
            current = objects.get(current, {}).get("parent")
        return None

    # Device/object actions can be the actual traversal mechanism.  Follow only
    # explicit movement and source-table destinations through a shallow call
    # closure; ordinary object references do not become graph edges.
    for object_symbol, obj in objects.items():
        src_symbol = containing_room(object_symbol)
        action_routine = obj.get("action")
        if not src_symbol or not action_routine:
            continue
        for dst_symbol in _routine_destination_closure(action_routine, facts, max_depth=3):
            add_edge(
                src_symbol, dst_symbol, edge_type="structural_procedural_bridge",
                action="procedural", basis="matching_zil_source_object_action",
                source_routine=action_routine,
            )

    # LKP tables encode source-declared state transitions as key/value pairs.
    # This closes vehicles such as Zork II's balloon without guessing geometry.
    used_lkp_tables: set[str] = set()
    for name, fact in facts.items():
        if name != "__room_tables__":
            used_lkp_tables.update(fact.get("lkp_tables", set()))
    for table_name in sorted(used_lkp_tables):
        values = room_tables.get(table_name, [])
        for index in range(0, len(values) - 1, 2):
            src_symbol, dst_symbol = values[index], values[index + 1]
            if src_symbol in room_symbols and dst_symbol in room_symbols:
                add_edge(
                    src_symbol, dst_symbol, edge_type="structural_procedural_bridge",
                    action="procedural", basis="matching_zil_source_lookup_table",
                    source_routine=table_name,
                )

    mapped_rooms = sum(1 for symbol in rooms if symbol_ids.get(symbol) in room_ids)
    return {
        "available": True,
        "runtime_match": True,
        "compiled_runtime_relative_path": compiled_relative,
        "source_room_count": len(rooms),
        "mapped_source_room_count": mapped_rooms,
        "symbol_object_count": len(symbol_ids),
        "edge_count": len(edges),
        "edges": list(edges.values()),
    }


def merge_matching_source_topology(
    graph: dict[str, Any],
    output_dir: Path,
    *,
    runtime_sha256: str,
) -> dict[str, Any]:
    """Merge exact-runtime-matching ZIL topology into a canonical graph."""
    story_id = str(graph.get("story_id") or "")
    payload_root = Path(output_dir).parent.parent
    source_root = _matching_source_root(payload_root, story_id, runtime_sha256)
    if source_root is None or not source_root.is_dir():
        return {"available": False, "reason": "matching_source_directory_missing", "edge_count": 0}
    promotion_report = promote_matching_source_rooms(
        graph, output_dir, runtime_sha256=runtime_sha256,
    )
    room_ids = {
        str(node.get("id")) for node in graph.get("nodes", [])
        if isinstance(node, dict) and (
            str(node.get("semantic_role") or "") == "room"
            or bool(node.get("structurally_inferred_room"))
            or str(node.get("type") or "") == "room"
        )
    }
    report = source_topology_edges(
        source_root, runtime_sha256=runtime_sha256, room_ids=room_ids,
        graph_nodes=list(graph.get("nodes", [])),
    )
    if not report.get("available"):
        return report
    source_direct = [
        edge for edge in report.get("edges", [])
        if isinstance(edge, dict) and str(edge.get("type") or "") == "structural_exit"
    ]
    source_actions_by_pair: dict[tuple[str, str], set[str]] = {}
    source_targets_by_action: dict[tuple[str, str], set[str]] = {}
    for edge in source_direct:
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        action = str(edge.get("action") or "").casefold().strip()
        source_actions_by_pair.setdefault((src, dst), set()).add(action)
        source_targets_by_action.setdefault((src, action), set()).add(dst)

    # Exact-runtime-matching authored source outranks property-direction inference.
    # Remove only replay-property edges that conflict with a direct authored exit;
    # runtime-proven and independently sourced edges remain untouched.
    retained_edges: list[dict[str, Any]] = []
    removed_conflicts = 0
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict):
            retained_edges.append(edge)
            continue
        if (
            str(edge.get("type") or "") == "structural_exit"
            and str(edge.get("basis") or "") == "verified_solution_replay_property_correlation"
        ):
            src = str(edge.get("from") or "")
            dst = str(edge.get("to") or "")
            action = str(edge.get("action") or "").casefold().strip()
            pair_actions = source_actions_by_pair.get((src, dst))
            action_targets = source_targets_by_action.get((src, action))
            if (pair_actions and action not in pair_actions) or (action_targets and dst not in action_targets):
                removed_conflicts += 1
                continue
        retained_edges.append(edge)
    graph["edges"] = retained_edges

    existing = {
        (
            str(edge.get("type") or ""), str(edge.get("from") or ""),
            str(edge.get("to") or ""), str(edge.get("action") or ""),
        )
        for edge in graph.get("edges", []) if isinstance(edge, dict)
    }
    merged = 0
    for edge in report.get("edges", []):
        key = (str(edge["type"]), str(edge["from"]), str(edge["to"]), str(edge["action"]))
        if key in existing:
            continue
        graph.setdefault("edges", []).append(edge)
        existing.add(key)
        merged += 1
    report = dict(report)
    report["merged_edge_count"] = merged
    report["removed_conflicting_inferred_edge_count"] = removed_conflicts
    report["source_room_promotion"] = promotion_report
    # Diagnostic provenance must never make a valid topology merge fail.  The
    # authoritative compiler source tree normally lives beside Intermediates,
    # not beneath ProductStaging, so Path.relative_to() is not generally valid.
    # Store a portable relative diagnostic path when possible; topology ownership
    # and runtime matching were already proven above and do not depend on this.
    try:
        report["source_root_relative_path"] = os.path.relpath(source_root, payload_root).replace(os.sep, "/")
    except (OSError, ValueError):
        report["source_root_relative_path"] = source_root.as_posix()
    return report
