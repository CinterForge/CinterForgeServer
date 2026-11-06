# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Recovers static Z-machine structure, parser evidence, rooms, objects, and structural relationships.
# Static analysis gives Agatha useful world evidence before runtime exploration and complements authoritative observations.
# Recovered structure is evidence only; runtime traversal remains responsible for proving executable game transitions.
# =============================================================================

"""Provide low-level Z-machine story inspection and interpreter helpers used by structural extraction and runtime traversal.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Handle sha256 bytes for this operation.
def _sha256_bytes(data: bytes) -> str:
    """Handle sha256 bytes for this stage of the Interactive Fiction pipeline."""
    return hashlib.sha256(data).hexdigest()


# Purpose: Handle sha256 file for this operation.
def _sha256_file(path: Path) -> str:
    """Handle sha256 file for this stage of the Interactive Fiction pipeline."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Purpose: Handle u16 for this operation.
def _u16(data: bytes, offset: int) -> int:
    """Handle u16 for this stage of the Interactive Fiction pipeline."""
    if offset < 0 or offset + 2 > len(data):
        return 0
    return struct.unpack_from(">H", data, offset)[0]


# Purpose: Return raw Z-code from a plain story or IFRS Blorb container.
def extract_zcode_bytes(path: Path) -> bytes:
    """Return raw Z-code from a plain story or IFRS Blorb container."""
    data = path.read_bytes()
    if data[:4] != b"FORM":
        if data and 1 <= data[0] <= 8:
            return data
        raise RuntimeError(f"not a Z-machine story or IFRS Blorb: {path}")
    if len(data) < 12 or data[8:12] != b"IFRS":
        raise RuntimeError(f"Blorb is not an IFRS story container: {path}")
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset:offset + 4]
        size = struct.unpack_from(">I", data, offset + 4)[0]
        start = offset + 8
        end = start + size
        if end > len(data):
            raise RuntimeError(f"truncated Blorb chunk in {path}")
        if chunk_id == b"ZCOD":
            story = data[start:end]
            if story and 1 <= story[0] <= 8:
                return story
            raise RuntimeError(f"invalid ZCOD chunk in {path}")
        offset = end + (size & 1)
    raise RuntimeError(f"IFRS Blorb contains no ZCOD chunk: {path}")


# Purpose: Handle alphabet for this operation.
def _alphabet(version: int) -> tuple[str, str, str]:
    """Handle alphabet for this stage of the Interactive Fiction pipeline."""
    a0 = "abcdefghijklmnopqrstuvwxyz"
    a1 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    a2 = " \n0123456789.,!?_#'\"/\\-:()"
    return a0, a1, a2


# Purpose: Decode zstring.
def _decode_zstring(data: bytes, address: int, version: int, abbreviations: int, *, max_words: int | None = None, depth: int = 0) -> tuple[str, int]:
    """Handle decode zstring for this stage of the Interactive Fiction pipeline."""
    if depth > 4 or address < 0 or address + 2 > len(data):
        return "", address
    zchars: list[int] = []
    pos = address
    words = 0
    while pos + 2 <= len(data):
        word = _u16(data, pos)
        pos += 2
        words += 1
        zchars.extend(((word >> 10) & 31, (word >> 5) & 31, word & 31))
        if word & 0x8000 or (max_words is not None and words >= max_words):
            break
    a0, a1, a2 = _alphabet(version)
    alphabets = (a0, a1, a2)
    out: list[str] = []
    alphabet = 0
    shift_once: int | None = None
    i = 0
    while i < len(zchars):
        z = zchars[i]
        i += 1
        if z == 0:
            out.append(" ")
            alphabet = 0
            continue
        if version >= 3 and z in (1, 2, 3):
            if i >= len(zchars):
                break
            abbr_index = 32 * (z - 1) + zchars[i]
            i += 1
            entry = abbreviations + abbr_index * 2
            packed = _u16(data, entry)
            text, _ = _decode_zstring(data, packed * 2, version, abbreviations, depth=depth + 1)
            out.append(text)
            alphabet = 0
            continue
        if z == 4:
            shift_once = 1
            continue
        if z == 5:
            shift_once = 2
            continue
        selected = shift_once if shift_once is not None else alphabet
        shift_once = None
        if selected == 2 and z == 6 and i + 1 < len(zchars):
            code = (zchars[i] << 5) | zchars[i + 1]
            i += 2
            if code == 13:
                out.append("\n")
            elif 32 <= code <= 126:
                out.append(chr(code))
            else:
                out.append("?")
            alphabet = 0
            continue
        idx = z - 6
        chars = alphabets[selected]
        if 0 <= idx < len(chars):
            out.append(chars[idx])
        alphabet = 0
    return "".join(out).replace("\x00", "").strip(), pos



# Standard Inform 6 library attributes are compiler-assigned in declaration
# order.  We only attach these semantic names when the dictionary carries the
# characteristic Inform parser metadata; raw attribute numbers are always kept.
_INFORM6_ATTRIBUTE_NAMES = (
    "absent", "animate", "clothing", "concealed", "container", "door",
    "edible", "enterable", "female", "general", "light", "lockable",
    "locked", "male", "moved", "neuter", "on", "open", "openable",
    "pluralname", "proper", "scenery", "scored", "static", "supporter",
    "switchable", "talkable", "transparent", "visited", "workflag", "worn",
)

# Purpose: Handle object attribute numbers for this operation.
def _object_attribute_numbers(data: bytes, entry: int, version: int) -> list[int]:
    """Handle object attribute numbers for this stage of the Interactive Fiction pipeline."""
    count = 32 if version <= 3 else 48
    raw = data[entry:entry + (4 if version <= 3 else 6)]
    result: list[int] = []
    for number in range(count):
        byte_index, bit_index = divmod(number, 8)
        if byte_index < len(raw) and raw[byte_index] & (0x80 >> bit_index):
            result.append(number)
    return result

# Purpose: Parse object properties.
def _parse_object_properties(data: bytes, prop_ptr: int, version: int) -> list[dict[str, Any]]:
    """Handle parse object properties for this stage of the Interactive Fiction pipeline."""
    if not (0 < prop_ptr < len(data)):
        return []
    name_words = data[prop_ptr]
    cursor = prop_ptr + 1 + name_words * 2
    props: list[dict[str, Any]] = []
    seen = 0
    while cursor < len(data) and seen < 128:
        first = data[cursor]
        if first == 0:
            break
        cursor += 1
        if version <= 3:
            number = first & 0x1F
            size = ((first >> 5) & 0x07) + 1
        else:
            number = first & 0x3F
            if first & 0x80:
                if cursor >= len(data):
                    break
                second = data[cursor]
                cursor += 1
                size = second & 0x3F
                if size == 0:
                    size = 64
            else:
                size = 2 if (first & 0x40) else 1
        if number == 0 or cursor + size > len(data):
            break
        raw = data[cursor:cursor + size]
        item: dict[str, Any] = {
            "number": number, "size": size, "address": cursor, "hex": raw.hex(),
        }
        if size == 1:
            item["value"] = raw[0]
        elif size == 2:
            item["value"] = struct.unpack(">H", raw)[0]
        else:
            item["words"] = [struct.unpack_from(">H", raw, i)[0] for i in range(0, size - 1, 2)]
        props.append(item)
        cursor += size
        seen += 1
    return props



# Purpose: Handle packed address for this operation.
def _packed_address(value: int, version: int, *, kind: str, routines_offset: int = 0, strings_offset: int = 0) -> int:
    """Handle packed address for this stage of the Interactive Fiction pipeline."""
    if value <= 0:
        return 0
    if version <= 3:
        return value * 2
    if version <= 5:
        return value * 4
    if version in (6, 7):
        return value * 4 + (routines_offset if kind == "routine" else strings_offset) * 8
    return value * 8


# Purpose: Handle property scalar values for this operation.
def _property_scalar_values(prop: dict[str, Any]) -> list[int]:
    """Handle property scalar values for this stage of the Interactive Fiction pipeline."""
    if "value" in prop:
        return [int(prop["value"])]
    return [int(v) for v in prop.get("words", [])]


# Purpose: Handle decorate property interpretations for this operation.
def _decorate_property_interpretations(
    prop: dict[str, Any], *, data: bytes, version: int, object_count: int,
    high_memory: int, abbreviations: int, routines_offset: int, strings_offset: int,
) -> None:
    """Handle decorate property interpretations for this stage of the Interactive Fiction pipeline."""
    interpretations: list[dict[str, Any]] = []
    for value in _property_scalar_values(prop):
        if 1 <= value <= object_count:
            interpretations.append({"kind": "object_reference", "object_number": value})

        raddr = _packed_address(value, version, kind="routine", routines_offset=routines_offset, strings_offset=strings_offset)
        if high_memory <= raddr < len(data):
            local_count = data[raddr] if raddr < len(data) else 255
            if local_count <= 15:
                interpretations.append({"kind": "packed_routine_candidate", "packed": value, "address": raddr})

        saddr = _packed_address(value, version, kind="string", routines_offset=routines_offset, strings_offset=strings_offset)
        if 0 < saddr < len(data) - 1:
            try:
                text, _ = _decode_zstring(data, saddr, version, abbreviations, max_words=24)
            except Exception:
                text = ""
            printable = sum(ch.isprintable() for ch in text)
            if len(text) >= 3 and printable >= max(3, int(len(text) * 0.85)):
                interpretations.append({"kind": "packed_string_candidate", "packed": value, "address": saddr, "text": text[:240]})
    if interpretations:
        prop["interpretations"] = interpretations


# Purpose: Canonical human/object name, excluding transient parser state prose.
def _normalized_object_name(value: str) -> str:
    """Canonical human/object name, excluding transient parser state prose."""
    # Classic Z-machine object short names can lose the separating space after
    # a preposition while still retaining an uppercase word boundary (for
    # example ``West ofHouse``).  Runtime room headings use normal prose
    # spacing, so repair that compiler/string-table presentation artifact before
    # case-folding.  Keep the rule lexical and generic rather than naming any
    # story or room: it only separates a common preposition immediately followed
    # by an uppercase word.
    raw = str(value or "")
    raw = re.sub(
        r"\b(of|to|in|on|at|by|from|with|into|onto)(?=[A-Z])",
        r"\1 ",
        raw,
    )
    value = re.sub(r"\s+", " ", raw.casefold()).strip()
    value = re.sub(r"^(?:a|an|the)\s+", "", value)

    # Inform/Frotz commonly appends transient inventory annotations such as:
    #   wicker cage (which is open)
    #   wicker cage (which is open but empty)
    #   brass lantern (providing light)
    # Those describe the current object state; they are never object identity.
    transient = re.compile(
        STATIC_TRANSIENT_INVENTORY_ANNOTATION_PATTERN,
        flags=re.IGNORECASE,
    )
    while transient.search(value):
        value = transient.sub("", value).strip()

    # Parser/null inventory placeholders are not game objects.
    if value in EMPTY_INVENTORY_TEXTS:
        return ""
    return value


# Purpose: Return a parser-safe noun phrase for TAKE/GET and object targeting.
def _acquisition_target_name(value: str) -> str:
    """Return a parser-safe noun phrase for TAKE/GET and object targeting."""
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    # Runtime/graph labels frequently append current-state prose in parentheses.
    # That prose is useful for display, never for parser commands.
    value = value.split("(", 1)[0].strip()
    value = value.rstrip(" )]}.,:;!?").strip()
    value = re.sub(r"^(?:a|an|the|some)\s+", "", value, flags=re.IGNORECASE)
    if not value:
        return ""
    lowered = value.casefold()
    # Reject sentence/scenery fragments that leaked from room prose into the
    # semantic object layer.  Keep this shape-based rather than story-specific.
    if re.search(r"[.!?;:]", value) or len(value) > 64 or len(value.split()) > 7:
        return ""
    if any(phrase in lowered for phrase in STATIC_OBJECT_NAME_SCENERY_FRAGMENTS):
        return ""
    return _normalized_object_name(value)


# Purpose: Handle static objects by number for this operation.
def _static_objects_by_number(graph: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Handle static objects by number for this stage of the Interactive Fiction pipeline."""
    return {int(n.get("object_number")): n for n in graph.get("nodes", []) if n.get("type") == "object" and n.get("object_number")}


# Purpose: Handle static room matches from traversal for this operation.
def _static_room_matches_from_traversal(graph: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Handle static room matches from traversal for this stage of the Interactive Fiction pipeline."""
    objects = [n for n in graph.get("nodes", []) if n.get("type") == "object"]
    by_name: dict[str, list[dict[str, Any]]] = {}
    for obj in objects:
        name = _normalized_object_name(str(obj.get("name") or ""))
        if name and not re.fullmatch(r"object \d+", name):
            by_name.setdefault(name, []).append(obj)
    matches: dict[str, dict[str, Any]] = {}
    for node in graph.get("nodes", []):
        if node.get("type") != "state":
            continue
        room = _room_label(str(node.get("observation") or ""))
        key = _normalized_object_name(room)
        candidates = by_name.get(key, [])
        if len(candidates) == 1:
            matches[room] = candidates[0]
    return matches


# Purpose: Promote botanical world entities into the first-class Plant concept.
def _promote_environmental_character_actors(graph: dict[str, Any]) -> int:
    """Promote botanical world entities into the first-class Plant concept.

    Historical versions represented stateful plants as a ``character`` subtype
    solely to borrow character revisit scheduling.  The modular IF model keeps
    ontology and scheduling separate: plants remain ``semantic_role=plant`` and
    the scheduler treats Plant and Character as Actor-priority roles.  Lexical
    evidence is broad by design; runtime state-change evidence determines when
    a particular plant becomes an important revisit target.
    """
    promoted = 0
    for node in graph.get("nodes", []):
        if node.get("type") != "object":
            continue
        before = str(node.get("semantic_role") or "object")
        annotate_node(node)
        classify_currency_node(node)
        classify_plant_node(node)
        classify_liquid_node(node)
        annotate_vessel_node(node)
        after = str(node.get("semantic_role") or "object")
        if after != before:
            promoted += 1
        if after == "plant":
            node.setdefault("actor_semantics", "stateful_revisit_candidate")
    return promoted


# Purpose: Infer compiler property semantics from the Z file + observed behavior only.
def enrich_zstructure_from_traversal(graph: dict[str, Any]) -> None:
    """Infer compiler property semantics from the Z file + observed behavior only.

    No source/compiler symbol table is required. Directional property numbers are
    learned by correlating successful runtime moves with raw object-reference
    property values on the matched static room objects. The learned property
    numbers are then applied to every static room, allowing undiscovered room
    links to be recovered structurally.
    """
    objects = _static_objects_by_number(graph)
    room_matches = _static_room_matches_from_traversal(graph)
    if not room_matches:
        return

    for room, obj in room_matches.items():
        obj["semantic_role"] = "room"
        # Exact source/compiler room identity is stronger than an observed runtime
        # label. Runtime correlation may add traversal evidence, but it must not
        # rename a compiler-proven room to a visible door, key, container, or a
        # duplicate room title observed while traversal state was unresolved.
        if not str(obj.get("source_room_symbol") or "").strip():
            obj["matched_room_name"] = room

    # Original Infocom Z3 games predate Inform's Room/CompassDirection class
    # conventions.  Their static object tables can therefore begin with zero
    # class-detectable rooms even though the locations form a very strong
    # structural cohort: runtime-confirmed rooms are siblings beneath one
    # compiler-owned parent and those siblings densely reference one another in
    # their properties.  Once runtime gives us at least one exact room seed, use
    # that structural evidence to recover the sibling location cohort.  This is
    # deliberately data-driven (parentage + mutual object references), not a
    # Zork/title special case.  It gives the normal pathfinder undiscovered room
    # debt instead of declaring a fixed point after the first few runtime rooms.
    confirmed_parents = {
        int(obj.get("parent") or 0) for obj in room_matches.values()
        if int(obj.get("parent") or 0) > 0
    }
    cohort_recovered = 0
    for parent_number in sorted(confirmed_parents):
        siblings = [
            obj for obj in objects.values()
            if int(obj.get("parent") or 0) == parent_number
        ]
        # A tiny sibling set is ordinary containment, not evidence of a global
        # location table.  Classic Infocom room cohorts are large.
        if len(siblings) < 8:
            continue
        sibling_numbers = {int(obj.get("object_number") or 0) for obj in siblings}
        mutually_linked: list[dict[str, Any]] = []
        for candidate in siblings:
            candidate_number = int(candidate.get("object_number") or 0)
            linked = False
            for prop in candidate.get("properties", []):
                if any(
                    value in sibling_numbers and value != candidate_number
                    for value in _property_scalar_values(prop)
                ):
                    linked = True
                    break
            if linked:
                mutually_linked.append(candidate)
        # Require the parent cohort itself to look like a location graph rather
        # than a miscellaneous object collection.
        if len(mutually_linked) < max(6, int(len(siblings) * 0.60)):
            continue
        for candidate in mutually_linked:
            if str(candidate.get("semantic_role") or "") != "room":
                candidate["semantic_role"] = "room"
                candidate["structurally_inferred_room"] = True
                candidate["room_inference_basis"] = "runtime_room_parent_mutual_reference_cohort"
                cohort_recovered += 1
    if cohort_recovered:
        graph.setdefault("analysis", {})["runtime_seeded_room_cohort_recovered"] = int(
            graph.setdefault("analysis", {}).get("runtime_seeded_room_cohort_recovered") or 0
        ) + cohort_recovered

    state_room: dict[str, str] = {}
    for node in graph.get("nodes", []):
        if node.get("type") == "state":
            state_room[str(node.get("id"))] = _room_label(str(node.get("observation") or ""))

    evidence: dict[tuple[int, str], int] = {}
    conflicts: dict[int, set[str]] = {}
    for edge in graph.get("edges", []):
        if edge.get("type") != "transition":
            continue
        direction = _action_direction(str(edge.get("action") or ""))
        if not direction:
            continue
        src_room = state_room.get(str(edge.get("from") or ""))
        dst_room = state_room.get(str(edge.get("to") or ""))
        if not src_room or not dst_room or src_room == dst_room:
            continue
        src_obj = room_matches.get(src_room)
        dst_obj = room_matches.get(dst_room)
        if not src_obj or not dst_obj:
            continue
        dst_num = int(dst_obj.get("object_number") or 0)
        for prop in src_obj.get("properties", []):
            if dst_num in _property_scalar_values(prop):
                number = int(prop.get("number") or 0)
                evidence[(number, direction)] = evidence.get((number, direction), 0) + 1
                conflicts.setdefault(number, set()).add(direction)

    learned: dict[int, str] = {}
    for (number, direction), count in sorted(evidence.items(), key=lambda kv: (-kv[1], kv[0])):
        if number in learned:
            continue
        dirs = conflicts.get(number, set())
        if len(dirs) == 1:
            learned[number] = direction

    analysis = graph.setdefault("analysis", {})
    property_semantics: dict[str, Any] = dict(analysis.get("property_semantics") or {})
    for number, direction in learned.items():
        if str(number) in property_semantics:
            property_semantics[str(number)].setdefault("runtime_confirmations", 0)
            property_semantics[str(number)]["runtime_confirmations"] += evidence.get((number, direction), 0)
            continue
        property_semantics[str(number)] = {
            "meaning": f"{direction}_to", "kind": "room_exit",
            "direction": direction, "evidence_count": evidence.get((number, direction), 0),
            "basis": "runtime_transition_correlated_with_z_object_reference",
        }

    # Propagate room identity through learned directional properties.
    room_numbers = {
        int(obj.get("object_number")) for obj in objects.values()
        if obj.get("semantic_role") == "room"
    }
    room_numbers.update(int(obj.get("object_number")) for obj in room_matches.values())
    changed = True
    while changed:
        changed = False
        for obj_num in list(room_numbers):
            obj = objects.get(obj_num)
            if not obj:
                continue
            for prop in obj.get("properties", []):
                direction = learned.get(int(prop.get("number") or 0))
                if not direction:
                    continue
                for value in _property_scalar_values(prop):
                    if value in objects and value not in room_numbers:
                        target = objects[value]
                        target["semantic_role"] = "room"
                        target["structurally_inferred_room"] = True
                        room_numbers.add(value)
                        changed = True

    existing_structural = {(str(e.get("from")), str(e.get("to")), str(e.get("action"))) for e in graph.get("edges", []) if e.get("type") == "structural_exit"}
    structural_count = 0
    for obj_num in sorted(room_numbers):
        obj = objects.get(obj_num)
        if not obj:
            continue
        for prop in obj.get("properties", []):
            pnum = int(prop.get("number") or 0)
            direction = learned.get(pnum)
            if not direction:
                continue

            # Runtime correlation is a fallback for unknown compiler property
            # semantics; it must never contradict a direction property that the
            # Z-machine structure has already decoded authoritatively.  A
            # coincidental object reference can otherwise teach (for example)
            # that an UP property means WEST, then manufacture false room exits
            # for every room sharing that property number.  Duplicate-title
            # regions make that contamination especially damaging because the
            # false edges can then appear to confirm a wrong room identity.
            existing_semantic = property_semantics.get(str(pnum)) or {}
            existing_direction = str(existing_semantic.get("direction") or "").casefold().strip()
            if (
                str(existing_semantic.get("kind") or "") == "room_exit"
                and existing_direction
                and existing_direction != direction
            ):
                continue

            prop["inferred_semantic"] = f"{direction}_to"
            for value in _property_scalar_values(prop):
                if value not in room_numbers:
                    continue
                key = (str(obj.get("id")), f"object:{value}", direction)
                if key not in existing_structural:
                    graph.setdefault("edges", []).append({
                        "from": obj.get("id"), "to": f"object:{value}",
                        "type": "structural_exit", "action": direction,
                        "property_number": pnum,
                        "basis": "z_property_object_reference",
                        # This edge exists only because runtime correlation inferred
                        # a property meaning.  It is evidence, not compiler truth.
                        # Keep that provenance explicit so graph-memory guards can
                        # discard it when stronger structural information arrives.
                        "speculative": True,
                    })
                    existing_structural.add(key)
                    structural_count += 1

    # Door/portal object references are useful even when the exact Inform
    # property name is unknowable. Classify them by the referenced object role.
    portal_refs = 0
    key_refs = 0
    for obj in objects.values():
        if str(obj.get("semantic_role")) not in {"portal", "portal_candidate"}:
            continue
        attrs = set(obj.get("attributes") or [])
        for prop in obj.get("properties", []):
            inferred: list[dict[str, Any]] = []
            for value in _property_scalar_values(prop):
                target = objects.get(value)
                if not target:
                    continue
                if value in room_numbers:
                    inferred.append({"kind": "portal_room_reference", "object_number": value, "room": target.get("name")})
                    portal_refs += 1
                elif "lockable" in attrs or "locked" in attrs:
                    t_role = str(target.get("semantic_role") or "object")
                    if t_role not in {"room", "portal", "container", "supporter", "character", "fixture"}:
                        inferred.append({"kind": "possible_key_reference", "object_number": value, "object": target.get("name")})
                        key_refs += 1
            if inferred:
                prop.setdefault("semantic_interpretations", []).extend(inferred)

    analysis["property_semantics"] = property_semantics
    analysis["structural_room_count"] = len(room_numbers)
    analysis["structural_exit_count"] = sum(1 for e in graph.get("edges", []) if e.get("type") == "structural_exit")
    analysis["portal_room_reference_count"] = max(int(analysis.get("portal_room_reference_count", 0)), portal_refs)
    analysis["possible_key_reference_count"] = max(int(analysis.get("possible_key_reference_count", 0)), key_refs)


# Purpose: Recover high-level world structure from the compiled Z file itself.
def _infer_static_z_semantics(graph: dict[str, Any]) -> None:
    """Recover high-level world structure from the compiled Z file itself.

    This pass deliberately uses only structures embedded in the Z-machine
    story: object names/hierarchy, class references, attributes, properties,
    and compiler-created compass objects.  No Inform source or compiler symbol
    output is required.
    """
    objects = _static_objects_by_number(graph)
    if not objects:
        return

    analysis = graph.setdefault("analysis", {})

    # Discover compiler class definitions from the object hierarchy. Inform
    # emits a Class root object and class-definition children (Room,
    # Aboveground, Scenic, ...). Rather than assuming a property number for
    # class membership, learn the property that most consistently references
    # those class objects.
    class_roots = [
        obj for obj in objects.values()
        if _normalized_object_name(str(obj.get("name") or "")) == "class"
    ]
    class_ids: set[int] = set()
    if class_roots:
        root_ids = {int(obj["object_number"]) for obj in class_roots}
        class_ids = {
            num for num, obj in objects.items()
            if int(obj.get("parent") or 0) in root_ids
        }
        for num in root_ids:
            class_ids.add(num)

    class_property_scores: dict[int, int] = {}
    if class_ids:
        for num, obj in objects.items():
            if num in class_ids:
                continue
            for prop in obj.get("properties", []):
                hits = sum(1 for value in _property_scalar_values(prop) if value in class_ids)
                if hits:
                    pnum = int(prop.get("number") or 0)
                    class_property_scores[pnum] = class_property_scores.get(pnum, 0) + hits

    class_property_number = max(class_property_scores, key=class_property_scores.get) if class_property_scores else 0
    class_names = {num: str(objects[num].get("name") or f"Object {num}") for num in class_ids if num in objects}
    if class_property_number:
        for obj in objects.values():
            memberships: list[int] = []
            for prop in obj.get("properties", []):
                if int(prop.get("number") or 0) != class_property_number:
                    continue
                memberships.extend(value for value in _property_scalar_values(prop) if value in class_ids)
            if memberships:
                obj["class_memberships"] = sorted(set(memberships))
                obj["classes"] = [class_names[n] for n in sorted(set(memberships))]

    room_class_ids = {
        num for num, name in class_names.items()
        if _normalized_object_name(name) in {"room", "location"}
        or _normalized_object_name(name).endswith("room")
    }
    # Preserve rooms already proven by authoritative runtime/traversal evidence.
    # Classic v3 Infocom stories may not expose Inform-style Room classes at
    # all, so resetting this set to empty here destroys the stronger runtime
    # classification produced by enrich_zstructure_from_traversal().
    room_numbers: set[int] = {
        num for num, obj in objects.items()
        if str(obj.get("semantic_role") or "") == "room"
    }
    if room_class_ids:
        for num, obj in objects.items():
            if set(obj.get("class_memberships") or []) & room_class_ids:
                obj["semantic_role"] = "room"
                obj["structurally_identified_room"] = True
                room_numbers.add(num)

    # Compiler class membership is stronger semantic evidence than a missing or
    # compiler-specific animate attribute number.  Promote objects whose actual
    # Z-machine class names identify an actor/creature.  This stays story-agnostic:
    # the labels come from the compiled game itself rather than a hard-coded list
    # of CCA object names.  Never override rooms, doors, or structural containers.
    actor_class_tokens = {
        "actor", "character", "creature", "person", "people", "npc",
        "animal", "monster", "human", "man", "woman", "male", "female",
    }
    for obj in objects.values():
        if str(obj.get("semantic_role") or "object") in {"room", "portal", "portal_candidate", "container", "supporter"}:
            continue
        class_labels = [
            _normalized_object_name(str(label or ""))
            for label in obj.get("classes", [])
            if str(label or "").strip()
        ]
        actor_classes = [
            label for label in class_labels
            if any(token in set(re.findall(r"[a-z0-9]+", label.casefold())) for token in actor_class_tokens)
        ]
        if actor_classes:
            obj["semantic_role"] = "character"
            obj["character_class_evidence"] = actor_classes

    # Some compiled stories do not put every NPC/creature into an explicit actor
    # class.  Use strong agentive language from the object's own packed property
    # strings as a second, story-agnostic semantic signal.  Require both an
    # agentive behavior phrase and animate pronoun/person evidence so ordinary
    # scenery text such as "a bridge stands..." is not promoted accidentally.
    agentive_verbs = re.compile(STATIC_AGENTIVE_BEHAVIOR_PATTERN, re.IGNORECASE)
    # Singular/explicit animate evidence only. Generic plural pronouns such as
    # THEY/THEIR are also normal references to inanimate plural objects (for
    # example batteries), and combining them with quoted environmental speech
    # previously promoted those objects to Character.
    animate_evidence = re.compile(STATIC_ANIMATE_EVIDENCE_PATTERN, re.IGNORECASE)
    for obj in objects.values():
        if str(obj.get("semantic_role") or "object") in {
            "room", "portal", "portal_candidate", "container", "supporter", "character"
        }:
            continue
        property_texts: list[str] = []
        for prop in obj.get("properties", []):
            for interpretation in prop.get("interpretations", []):
                if interpretation.get("kind") == "packed_string_candidate" and interpretation.get("text"):
                    property_texts.append(str(interpretation.get("text")))
        evidence_text = " ".join(property_texts)
        if evidence_text and agentive_verbs.search(evidence_text) and animate_evidence.search(evidence_text):
            obj["semantic_role"] = "character"
            obj["character_static_evidence"] = re.sub(r"\s+", " ", evidence_text).strip()[:500]

    # Classify first-class semantic resources after compiler actor inference.
    # Plants are deliberately NOT characters; both roles participate in the
    # generic Actor revisit scheduler.  Liquids start as environmental Liquid
    # candidates and can later become proven carried Fluid capabilities.
    for obj in objects.values():
        # Non-destructive tags retain useful overlapping concepts (for example,
        # a lantern can be both a generic object and a light source) while the
        # stronger semantic_role continues to drive legacy crawler behavior.
        annotate_node(obj)
        classify_currency_node(obj)
        classify_plant_node(obj)
        classify_liquid_node(obj)
        annotate_vessel_node(obj)

    # Recover direction property semantics from compiler-created compass
    # objects. Inform's compiled world contains objects named (n_obj),
    # (s_obj), etc. Some story files also align the corresponding room-exit
    # property number with that direction object's object number. We accept
    # that mapping only when the relationship is strongly supported by the
    # room table itself (all four cardinals present and used by rooms).
    direction_aliases = {
        "n": "north", "s": "south", "e": "east", "w": "west",
        "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
        "u": "up", "d": "down", "in": "in", "out": "out",
    }
    direction_objects: dict[str, int] = {}
    # Inform compilers expose compass objects in more than one perfectly valid
    # shape. Some library generations name them ``(n_obj)``, while others
    # retain human names such as ``north``, ``up above``, ``ground``,
    # ``inside``, and ``outside``. The compiler's CompassDirection class is
    # authoritative evidence that these are direction objects; do not require
    # one library generation's private object-name spelling.
    compass_class_ids = {
        class_id for class_id, class_name in class_names.items()
        if _normalized_object_name(class_name) in {
            "compassdirection", "compass direction", "direction"
        }
    }
    compiled_direction_names = {
        "north": "north", "south": "south", "east": "east", "west": "west",
        "northeast": "northeast", "northwest": "northwest",
        "southeast": "southeast", "southwest": "southwest",
        "up": "up", "up above": "up", "above": "up",
        "down": "down", "ground": "down", "below": "down",
        "in": "in", "inside": "in",
        "out": "out", "outside": "out",
    }
    for num, obj in objects.items():
        name = _normalized_object_name(str(obj.get("name") or ""))
        match = re.fullmatch(r"\(?\s*(n|s|e|w|ne|nw|se|sw|u|d|in|out)_obj\s*\)?", name)
        if match:
            direction_objects[direction_aliases[match.group(1)]] = num
            continue
        if compass_class_ids and set(obj.get("class_memberships") or []) & compass_class_ids:
            direction = compiled_direction_names.get(name)
            if direction:
                direction_objects[direction] = num

    room_property_presence: dict[int, int] = {}
    for num in room_numbers:
        for prop in objects[num].get("properties", []):
            pnum = int(prop.get("number") or 0)
            room_property_presence[pnum] = room_property_presence.get(pnum, 0) + 1

    static_direction_properties: dict[int, str] = {}
    cardinal_ok = all(
        direction in direction_objects and room_property_presence.get(direction_objects[direction], 0) > 0
        for direction in ("north", "south", "east", "west")
    )
    if cardinal_ok:
        for direction, object_number in direction_objects.items():
            if room_property_presence.get(object_number, 0) > 0:
                static_direction_properties[object_number] = direction

    property_semantics = analysis.setdefault("property_semantics", {})
    for pnum, direction in static_direction_properties.items():
        property_semantics.setdefault(str(pnum), {
            "meaning": f"{direction}_to",
            "kind": "room_exit",
            "direction": direction,
            "evidence_count": room_property_presence.get(pnum, 0),
            "basis": "z_compass_object_and_room_property_correlation",
            "confidence": "high",
        })

    inverse_direction = {
        "north": "south", "south": "north", "east": "west", "west": "east",
        "northeast": "southwest", "southwest": "northeast",
        "northwest": "southeast", "southeast": "northwest",
        "up": "down", "down": "up", "in": "out", "out": "in",
    }

    # First discover portal-to-room relationships directly from door object
    # properties. A door property containing multiple known Room instances is
    # strong structural evidence that the portal joins those rooms.
    portal_rooms: dict[int, list[int]] = {}
    portal_room_property_count = 0
    for num, obj in objects.items():
        if not _is_stateful_portal_object(obj):
            continue
        best_rooms: list[int] = []
        best_prop: dict[str, Any] | None = None
        for prop in obj.get("properties", []):
            refs = [value for value in _property_scalar_values(prop) if value in room_numbers]
            refs = list(dict.fromkeys(refs))
            if len(refs) > len(best_rooms):
                best_rooms, best_prop = refs, prop
        if len(best_rooms) >= 2 and best_prop is not None:
            portal_rooms[num] = best_rooms
            obj["connected_rooms"] = best_rooms
            obj["connected_room_names"] = [objects[r].get("name") for r in best_rooms]
            best_prop["inferred_semantic"] = "portal_rooms"
            best_prop.setdefault("semantic_interpretations", []).append({
                "kind": "portal_rooms", "room_object_numbers": best_rooms,
                "basis": "z_door_property_references_multiple_room_instances",
            })
            portal_room_property_count += 1

    # For lockable portals, identify a likely key only when there is exactly
    # one unambiguous direct reference to an ordinary portable object outside
    # room/class/direction/portal infrastructure.
    possible_key_reference_count = 0
    infrastructure = set(room_numbers) | class_ids | set(direction_objects.values()) | set(portal_rooms.keys())
    for num, obj in objects.items():
        attrs = set(obj.get("attributes") or [])
        if not _is_stateful_portal_object(obj) or not ({"lockable", "locked"} & attrs):
            continue
        candidates: list[tuple[dict[str, Any], int]] = []
        for prop in obj.get("properties", []):
            if int(prop.get("number") or 0) == 1:  # parser-name words, not object references
                continue
            for value in _property_scalar_values(prop):
                target = objects.get(value)
                if not target or value in infrastructure:
                    continue
                target_attrs = set(target.get("attributes") or [])
                target_role = str(target.get("semantic_role") or "object")
                if target_role in {"room", "portal", "container", "supporter", "character", "fixture"}:
                    continue
                if {"static", "scenery"} & target_attrs:
                    continue
                candidates.append((prop, value))
        unique = {(int(prop.get("number") or 0), value) for prop, value in candidates}
        if len(unique) == 1:
            pnum, value = next(iter(unique))
            prop = next(p for p in obj.get("properties", []) if int(p.get("number") or 0) == pnum)
            obj["key_object_number"] = value
            obj["key_name"] = objects[value].get("name")
            prop["inferred_semantic"] = "with_key"
            prop.setdefault("semantic_interpretations", []).append({
                "kind": "key_reference", "object_number": value,
                "object": objects[value].get("name"),
                "basis": "unique_lockable_portal_object_reference",
            })
            property_semantics.setdefault(str(pnum), {
                "meaning": "with_key", "kind": "portal_key",
                "basis": "unique_lockable_portal_object_reference",
                "confidence": "high",
            })
            possible_key_reference_count += 1

    # Emit direct room exits and door-mediated exits immediately, before any
    # runtime traversal. Routine-valued exits are retained as unresolved hints
    # in the raw property record and may later be confirmed by traversal.
    existing = {(str(e.get("from")), str(e.get("to")), str(e.get("action"))) for e in graph.get("edges", []) if e.get("type") == "structural_exit"}
    existing_dynamic = {(str(e.get("from")), str(e.get("action")), int(e.get("property_number") or 0)) for e in graph.get("edges", []) if e.get("type") == "structural_dynamic_exit"}
    routine_node_ids = {str(n.get("id")) for n in graph.get("nodes", []) if n.get("type") == "exit_routine"}
    structural_exit_count = 0
    dynamic_exit_count = 0
    for room_num in sorted(room_numbers):
        room = objects[room_num]
        for prop in room.get("properties", []):
            pnum = int(prop.get("number") or 0)
            direction = static_direction_properties.get(pnum)
            if not direction:
                continue
            prop["inferred_semantic"] = f"{direction}_to"
            for value in _property_scalar_values(prop):
                target_room = value if value in room_numbers else None
                via_portal = None
                if value in portal_rooms:
                    via_portal = value
                    others = [r for r in portal_rooms[value] if r != room_num]
                    if len(others) == 1:
                        target_room = others[0]
                if target_room is None:
                    routines = [
                        item for item in prop.get("interpretations", [])
                        if item.get("kind") == "packed_routine_candidate"
                    ]
                    if routines:
                        routine = routines[0]
                        address = int(routine.get("address") or 0)
                        routine_id = f"exit-routine:{address}" if address else f"exit-routine:{room_num}:{pnum}:{direction}"
                        if routine_id not in routine_node_ids:
                            graph.setdefault("nodes", []).append({
                                "id": routine_id,
                                "type": "exit_routine",
                                "name": f"{direction} exit routine",
                                "routine_address": address or None,
                                "packed_routine": routine.get("packed"),
                                "dynamic": True,
                            })
                            routine_node_ids.add(routine_id)
                        dkey = (f"object:{room_num}", direction, pnum)
                        if dkey not in existing_dynamic:
                            graph.setdefault("edges", []).append({
                                "from": f"object:{room_num}",
                                "to": routine_id,
                                "type": "structural_dynamic_exit",
                                "action": direction,
                                "property_number": pnum,
                                "routine_address": address or None,
                                "basis": "z_room_property_packed_routine",
                                "resolved": False,
                            })
                            existing_dynamic.add(dkey)
                            dynamic_exit_count += 1
                        prop.setdefault("semantic_interpretations", []).append({
                            "kind": "dynamic_exit_routine",
                            "direction": direction,
                            "routine_address": address or None,
                            "basis": "z_room_property_packed_routine",
                        })
                    continue
                key = (f"object:{room_num}", f"object:{target_room}", direction)
                if key in existing:
                    continue
                edge = {
                    "from": f"object:{room_num}", "to": f"object:{target_room}",
                    "type": "structural_exit", "action": direction,
                    "property_number": pnum, "basis": "z_room_property",
                }
                if via_portal:
                    edge["via_portal"] = f"object:{via_portal}"
                    edge["portal_name"] = objects[via_portal].get("name")
                graph.setdefault("edges", []).append(edge)
                existing.add(key)
                structural_exit_count += 1

    # If a portal itself names two rooms and one side points to that portal via
    # a directional property, derive the reverse connector as well. This
    # recovers cases such as a locked grate where one side uses a routine for
    # the conditional exit and the other side directly references the door.
    for portal_num, rooms in portal_rooms.items():
        if len(rooms) != 2:
            continue
        for room_num in rooms:
            room = objects[room_num]
            for prop in room.get("properties", []):
                direction = static_direction_properties.get(int(prop.get("number") or 0))
                if not direction or portal_num not in _property_scalar_values(prop):
                    continue
                other = rooms[0] if rooms[1] == room_num else rooms[1]
                key = (f"object:{room_num}", f"object:{other}", direction)
                if key not in existing:
                    graph.setdefault("edges", []).append({
                        "from": f"object:{room_num}", "to": f"object:{other}",
                        "type": "structural_exit", "action": direction,
                        "property_number": int(prop.get("number") or 0),
                        "basis": "z_room_property_via_portal",
                        "via_portal": f"object:{portal_num}",
                        "portal_name": objects[portal_num].get("name"),
                    })
                    existing.add(key)
                    structural_exit_count += 1
                reverse = inverse_direction.get(direction)
                if reverse:
                    reverse_key = (f"object:{other}", f"object:{room_num}", reverse)
                    if reverse_key not in existing:
                        graph.setdefault("edges", []).append({
                            "from": f"object:{other}", "to": f"object:{room_num}",
                            "type": "structural_exit", "action": reverse,
                            "basis": "z_portal_reverse_connection",
                            "via_portal": f"object:{portal_num}",
                            "portal_name": objects[portal_num].get("name"),
                        })
                        existing.add(reverse_key)
                        structural_exit_count += 1

    analysis["class_root_count"] = len(class_roots)
    analysis["class_definition_count"] = len(class_ids)
    analysis["class_membership_property"] = class_property_number or None
    analysis["room_class_object_numbers"] = sorted(room_class_ids)
    analysis["structural_room_count"] = len(room_numbers)
    analysis["direction_objects"] = {direction: num for direction, num in sorted(direction_objects.items())}
    analysis["static_direction_properties"] = {str(p): d for p, d in sorted(static_direction_properties.items())}
    analysis["portal_room_reference_count"] = portal_room_property_count
    analysis["possible_key_reference_count"] = possible_key_reference_count
    # Report the complete structural topology, not merely edges newly emitted
    # by this invocation.  This makes the inference pass safe to rerun when an
    # existing canonical graph is resumed or repaired after a newer compiler-
    # shape recognizer becomes available.
    analysis["structural_exit_count"] = sum(
        1 for edge in graph.get("edges", []) if edge.get("type") == "structural_exit"
    )
    analysis["dynamic_exit_count"] = sum(
        1 for edge in graph.get("edges", []) if edge.get("type") == "structural_dynamic_exit"
    )

# Purpose: Return whether structural evidence proves a real stateful gateway.
def _is_stateful_portal_object(node: dict[str, Any]) -> bool:
    """Return whether structural evidence proves a real stateful gateway.

    Lexical scenery such as a passage, pit, staircase, arch, or bridge can be
    useful portal *candidates* for interaction, but it must not split the map
    into portal regions or receive the permanent green portal border merely
    because of its noun.  Strong portal identity requires compiler/runtime
    state: Inform door/openable/lockable attributes or an explicit portal role.
    """
    attrs = {str(v).casefold().strip() for v in node.get("attributes", []) or []}
    role = str(node.get("semantic_role") or "").casefold().strip()
    return bool(
        role == "portal"
        or attrs & {"door", "openable", "lockable", "locked"}
    )


# Purpose: Handle semantic role from attributes for this operation.
def _semantic_role_from_attributes(attrs: set[str], name: str = "") -> str:
    """Handle semantic role from attributes for this stage of the Interactive Fiction pipeline."""
    lower = name.casefold()
    if "door" in attrs:
        return "portal"
    if "container" in attrs:
        return "container"
    if "supporter" in attrs:
        return "supporter"
    # ``animate`` is useful parser metadata, but it is not by itself a safe
    # human-facing CHARACTER classification. Inform stories may repurpose or
    # story-declare attributes before the library set, and some games mark
    # non-character mechanisms animate to obtain parser behavior. Promote to
    # character only from compiler class evidence or runtime interaction
    # evidence (see _record_acquisition_evidence).
    if "edible" in attrs:
        return "edible"
    if "clothing" in attrs:
        return "wearable"
    if "switchable" in attrs or "light" in attrs:
        return "device"
    if "scenery" in attrs or "static" in attrs:
        if any(word in lower for word in ("window", "gate", "grate", "hatch", "arch", "passage", "door")):
            return "portal_candidate"
        return "fixture"
    return "object"

# Purpose: Recover Inform GV2 verb grammar directly from a Z-machine story file.
def _inform_gv2_grammar(
    data: bytes,
    *,
    static_memory: int,
    dictionary: int,
    dictionary_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Recover Inform GV2 verb grammar directly from a Z-machine story file.

    Inform stores the grammar-table pointer array at the beginning of static
    memory. Dictionary ``dict_par2`` values identify the Inform verb number,
    counting down from 255; aliases share that number. GV2 grammar lines then
    contain typed 3-byte tokens, including literal preposition dictionary
    addresses. This lets traversal use the parser's real command shapes instead
    of inventing an ever-growing hard-coded verb list.

    The table is compiler-private rather than part of the Z-machine standard,
    so this function is deliberately strict: if the candidate table does not
    validate as GV2, it returns an empty result rather than guessing.
    """
    verb_entries = [
        entry for entry in dictionary_entries
        if int(entry.get("verb_number") or 0) > 0
    ]
    if not verb_entries or not (0 < static_memory < dictionary <= len(data)):
        return {}

    by_index: dict[int, list[str]] = {}
    for entry in verb_entries:
        verb_number = int(entry.get("verb_number") or 0)
        index = 255 - verb_number
        if not 0 <= index < 256:
            continue
        word = str(entry.get("word") or "").casefold().strip()
        if word and word not in by_index.setdefault(index, []):
            by_index[index].append(word)
    if not by_index:
        return {}

    verb_count = max(by_index) + 1
    pointer_table_end = static_memory + verb_count * 2
    if pointer_table_end > dictionary:
        return {}

    address_to_word = {
        int(entry.get("address") or 0): str(entry.get("word") or "").casefold().strip()
        for entry in dictionary_entries
        if int(entry.get("address") or 0) > 0 and str(entry.get("word") or "").strip()
    }
    elementary = {
        0: "noun", 1: "held", 2: "multi", 3: "multiheld",
        4: "multiexcept", 5: "multiinside", 6: "creature",
        7: "special", 8: "number", 9: "topic",
    }

    # Purpose: Handle token display for this operation.
    def token_display(token: dict[str, Any]) -> str:
        """Handle token display for this stage of the Interactive Fiction pipeline."""
        kind = str(token.get("kind") or "")
        if kind == "preposition":
            return str(token.get("word") or "")
        if kind == "elementary":
            return f"<{token.get('name')}>"
        if kind == "attribute":
            return f"<attribute:{token.get('data')}>"
        if kind == "routine_filter":
            return "<noun-filter>"
        if kind == "scope":
            return "<scope>"
        if kind == "gpr":
            return "<parser-token>"
        return "<token>"

    # Purpose: Handle token variants for this operation.
    def token_variants(tokens: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        # Inform marks the first token in an alternatives chain with 2 and
        # subsequent alternatives with 1 in the token's alternative bits.
        """Handle token variants for this stage of the Interactive Fiction pipeline."""
        variants: list[list[dict[str, Any]]] = [[]]
        i = 0
        while i < len(tokens):
            token = tokens[i]
            alt = int(token.get("alternative") or 0)
            if alt == 2:
                choices = [token]
                i += 1
                while i < len(tokens) and int(tokens[i].get("alternative") or 0) == 1:
                    choices.append(tokens[i])
                    i += 1
                variants = [prefix + [choice] for prefix in variants for choice in choices]
                continue
            variants = [prefix + [token] for prefix in variants]
            i += 1
        return variants

    grammars: list[dict[str, Any]] = []
    valid_tables = 0
    for index in range(verb_count):
        ptr = _u16(data, static_memory + index * 2)
        if not (pointer_table_end <= ptr < dictionary):
            # A missing/invalid pointer in the span means this is not an Inform
            # GV2 pointer array; do not manufacture parser metadata.
            return {}
        line_count = data[ptr]
        if line_count > 64:
            return {}
        cursor = ptr + 1
        lines: list[dict[str, Any]] = []
        for _line_index in range(line_count):
            if cursor + 2 > dictionary:
                return {}
            action_flags = _u16(data, cursor)
            cursor += 2
            tokens: list[dict[str, Any]] = []
            for _ in range(31):
                if cursor >= dictionary:
                    return {}
                token_type = data[cursor]
                cursor += 1
                if token_type == 15:  # ENDIT_TOKEN
                    break
                if cursor + 2 > dictionary:
                    return {}
                token_data = _u16(data, cursor)
                cursor += 2
                kind_id = token_type & 0x0F
                alternative = (token_type >> 4) & 0x03
                data_kind = (token_type >> 6) & 0x03
                token: dict[str, Any] = {
                    "raw_type": token_type,
                    "type": kind_id,
                    "alternative": alternative,
                    "data_kind": data_kind,
                    "data": token_data,
                }
                if kind_id == 1:
                    token.update({"kind": "elementary", "name": elementary.get(token_data, f"elementary-{token_data}")})
                elif kind_id == 2:
                    word = address_to_word.get(token_data, "")
                    if not word:
                        return {}
                    token.update({"kind": "preposition", "word": word})
                elif kind_id == 3:
                    token["kind"] = "routine_filter"
                elif kind_id == 4:
                    token["kind"] = "attribute"
                elif kind_id == 5:
                    token["kind"] = "scope"
                elif kind_id == 6:
                    token["kind"] = "gpr"
                else:
                    return {}
                tokens.append(token)
            else:
                return {}
            forms = [
                " ".join(token_display(tok) for tok in variant).strip()
                for variant in token_variants(tokens)
            ]
            lines.append({
                "action_number": action_flags & 0x03FF,
                "reverse": bool(action_flags & 0x0400),
                "tokens": tokens,
                "forms": list(dict.fromkeys(form for form in forms if form)),
            })
        aliases = sorted(by_index.get(index, []))
        grammars.append({
            "verb_index": index,
            "verb_number": 255 - index,
            "aliases": aliases,
            "table_address": ptr,
            "lines": lines,
        })
        valid_tables += 1

    if not valid_tables:
        return {}
    return {
        "format": "inform-gv2",
        "address": static_memory,
        "verb_count": verb_count,
        "verbs": grammars,
    }


# Purpose: Handle static zmachine graph for this operation.
def static_zmachine_graph(runtime: Path, story_id: str, title: str) -> dict[str, Any]:
    """Handle static zmachine graph for this stage of the Interactive Fiction pipeline."""
    data = extract_zcode_bytes(runtime)
    version = data[0]
    if not 1 <= version <= 8:
        raise RuntimeError(f"unsupported Z-machine version {version}: {runtime}")
    dictionary = _u16(data, 0x08)
    object_table = _u16(data, 0x0A)
    globals_table = _u16(data, 0x0C)
    static_memory = _u16(data, 0x0E)
    abbreviations = _u16(data, 0x18) if version >= 2 else 0
    routines_offset = _u16(data, 0x28) if version in (6, 7) else 0
    strings_offset = _u16(data, 0x2A) if version in (6, 7) else 0
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    nodes.append({"id": "game", "type": "game", "name": title, "story_id": story_id})

    dictionary_words: list[str] = []
    dictionary_entries: list[dict[str, Any]] = []
    if 0 < dictionary < len(data):
        count_sep = data[dictionary]
        cursor = dictionary + 1 + count_sep
        if cursor + 3 <= len(data):
            entry_length = data[cursor]
            count = _u16(data, cursor + 1)
            cursor += 3
            encoded_words = 2 if version <= 3 else 3
            encoded_bytes = encoded_words * 2
            for index in range(min(count, 8192)):
                entry = cursor + index * entry_length
                if entry + encoded_bytes > len(data):
                    break
                word, _ = _decode_zstring(data, entry, version, abbreviations, max_words=encoded_words)
                word = re.sub(r"\s+", " ", word).strip()
                if not word:
                    continue
                if word not in dictionary_words:
                    dictionary_words.append(word)
                # Inform Z-code dictionaries store parser metadata immediately
                # after the encoded word. dict_par1 bit 7 marks nouns and
                # dict_par2 is non-zero for verbs. Other compilers may leave
                # these fields zero or use them differently, so they are hints
                # rather than a requirement for traversal.
                par1 = data[entry + encoded_bytes] if entry_length > encoded_bytes and entry + encoded_bytes < len(data) else 0
                par2 = data[entry + encoded_bytes + 1] if entry_length > encoded_bytes + 1 and entry + encoded_bytes + 1 < len(data) else 0
                dictionary_entries.append({
                    "word": word,
                    "address": entry,
                    "flags": int(par1),
                    "verb": bool(par1 & 0x01) or bool(par2),
                    "meta": bool(par1 & 0x02),
                    "plural": bool(par1 & 0x04),
                    "preposition": bool(par1 & 0x08),
                    "noun": bool(par1 & 0x80),
                    "verb_number": int(par2),
                    "preposition_number": int(data[entry + encoded_bytes + 2]) if entry_length > encoded_bytes + 2 and entry + encoded_bytes + 2 < len(data) else 0,
                })
    if dictionary_words:
        nodes.append({
            "id": "dictionary",
            "type": "vocabulary",
            "name": "Parser vocabulary",
            "words": dictionary_words,
            "entries": dictionary_entries,
            "verbs": sorted({entry["word"] for entry in dictionary_entries if entry.get("verb_number")}),
            "nouns": sorted({entry["word"] for entry in dictionary_entries if entry.get("noun")}),
        })
        edges.append({"from": "game", "to": "dictionary", "type": "has_vocabulary"})

    inform_parser_metadata = bool(dictionary_entries) and any(e.get("noun") for e in dictionary_entries) and any(e.get("verb_number") for e in dictionary_entries)
    parser_grammar = _inform_gv2_grammar(
        data, static_memory=static_memory, dictionary=dictionary,
        dictionary_entries=dictionary_entries,
    ) if inform_parser_metadata else {}
    if parser_grammar:
        for node in nodes:
            if node.get("type") == "vocabulary":
                node["grammar"] = parser_grammar
                break
        edges.append({"from": "dictionary", "to": "grammar", "type": "defines_grammar"})
        nodes.append({
            "id": "grammar",
            "type": "parser_grammar",
            "name": "Inform parser grammar",
            **parser_grammar,
        })

    defaults_size = 62 if version <= 3 else 126
    entry_size = 9 if version <= 3 else 14
    entries_start = object_table + defaults_size
    # The object entries end immediately before the first property table, but
    # blindly scanning beyond the object table is unsafe: bytes in property/code
    # memory can look like valid 16-bit property pointers and collapse the count
    # to zero.  Derive a bounded candidate count from object #1's property
    # pointer, then solve to a self-consistent prefix.  A valid object prefix
    # must keep every property-table pointer at/after the end of that prefix and
    # every parent/sibling/child reference within the prefix.
    max_entries_by_file = max(0, (len(data) - entries_start) // entry_size)
    first_prop_offset = entries_start + (7 if version <= 3 else 12)
    first_prop_ptr = _u16(data, first_prop_offset) if first_prop_offset + 1 < len(data) else 0
    object_count = 0
    if entries_start < first_prop_ptr < len(data):
        candidate = min(max_entries_by_file, max(0, (first_prop_ptr - entries_start) // entry_size))
        while candidate > 0:
            property_offsets: list[int] = []
            max_reference = 0
            valid_prefix = True
            for index in range(candidate):
                entry = entries_start + index * entry_size
                prop_ptr_offset = entry + (7 if version <= 3 else 12)
                ptr = _u16(data, prop_ptr_offset)
                if not (entries_start < ptr < len(data)):
                    valid_prefix = False
                    break
                property_offsets.append(ptr)
                if version <= 3:
                    refs = (data[entry + 4], data[entry + 5], data[entry + 6])
                else:
                    refs = (_u16(data, entry + 6), _u16(data, entry + 8), _u16(data, entry + 10))
                max_reference = max(max_reference, *refs)
            if not valid_prefix or not property_offsets:
                candidate -= 1
                continue
            property_start = min(property_offsets)
            solved = min(candidate, max(0, (property_start - entries_start) // entry_size))
            if max_reference > solved:
                # The prefix cannot be shorter than an object reference it
                # contains. If the first property pointer permits that many
                # entries, grow to the referenced object and iterate again.
                permitted = min(max_entries_by_file, max(0, (first_prop_ptr - entries_start) // entry_size))
                if max_reference <= permitted and max_reference != candidate:
                    candidate = max_reference
                    continue
                solved = 0
            if solved == candidate:
                object_count = solved
                break
            candidate = solved
    for index in range(1, object_count + 1):
        entry = entries_start + (index - 1) * entry_size
        if version <= 3:
            parent, sibling, child = data[entry + 4], data[entry + 5], data[entry + 6]
            prop_ptr = _u16(data, entry + 7)
        else:
            parent, sibling, child = _u16(data, entry + 6), _u16(data, entry + 8), _u16(data, entry + 10)
            prop_ptr = _u16(data, entry + 12)
        name = f"Object {index}"
        if 0 < prop_ptr < len(data):
            words = data[prop_ptr]
            if words:
                decoded, _ = _decode_zstring(data, prop_ptr + 1, version, abbreviations, max_words=words)
                if decoded:
                    name = decoded
        attribute_numbers = _object_attribute_numbers(data, entry, version)
        attribute_names = [
            _INFORM6_ATTRIBUTE_NAMES[n] for n in attribute_numbers
            if inform_parser_metadata and 0 <= n < len(_INFORM6_ATTRIBUTE_NAMES)
        ]
        properties = _parse_object_properties(data, prop_ptr, version)
        for prop in properties:
            _decorate_property_interpretations(
                prop, data=data, version=version, object_count=object_count,
                high_memory=_u16(data, 0x04), abbreviations=abbreviations,
                routines_offset=routines_offset, strings_offset=strings_offset,
            )
        semantic_role = _semantic_role_from_attributes(set(attribute_names), name)
        node_id = f"object:{index}"
        nodes.append({
            "id": node_id, "type": "object", "name": name, "object_number": index,
            "parent": parent, "sibling": sibling, "child": child,
            "attributes_raw": attribute_numbers, "attributes": attribute_names,
            "properties": properties, "semantic_role": semantic_role,
        })
        edges.append({"from": "game", "to": node_id, "type": "contains_object_definition"})
        if parent:
            edges.append({"from": f"object:{parent}", "to": node_id, "type": "contains"})

    graph = {
        "schema": SCHEMA_CANONICAL,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "story_id": story_id,
        "title": title,
        "runtime": runtime.name,
        "runtime_sha256": _sha256_file(runtime),
        "zcode_sha256": _sha256_bytes(data),
        "zmachine": {
            "version": version,
            "release": _u16(data, 0x02),
            "high_memory": _u16(data, 0x04),
            "initial_pc": _u16(data, 0x06),
            "dictionary": dictionary,
            "object_table": object_table,
            "globals_table": globals_table,
            "static_memory": static_memory,
            "abbreviations": abbreviations,
            "routines_offset": routines_offset,
            "strings_offset": strings_offset,
            "serial": data[0x12:0x18].decode("ascii", errors="replace"),
        },
        "nodes": nodes,
        "edges": edges,
        "analysis": {"static_object_count": object_count, "dictionary_word_count": len(dictionary_words), "inform_parser_metadata": inform_parser_metadata, "parser_grammar_format": str(parser_grammar.get("format") or ""), "parser_grammar_verb_count": int(parser_grammar.get("verb_count") or 0), "static_property_count": sum(len(n.get("properties", [])) for n in nodes if n.get("type") == "object")},
    }
    _infer_static_z_semantics(graph)
    return graph
