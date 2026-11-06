# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Builds and maintains the live catalog of puzzle, object, exit, and discovery obligations.
# It translates accumulated graph/runtime evidence into actionable solver debt without owning VM execution.
# Traversal consumes this catalog to decide which unresolved world facts and blockers still require work.
# =============================================================================

"""Build and refresh the semantic catalog that connects structural story data, runtime discoveries, clues, and first-class puzzle records.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Handle dot escape for this operation.
def _dot_escape(value: Any) -> str:
    """Handle dot escape for this stage of the Interactive Fiction pipeline."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")



_STRUCTURAL_OBJECT_INDEX_CACHE: dict[int, tuple[int, int, dict[int, dict[str, Any]]]] = {}


# Purpose: Return a cached object-number index for the graph's stable structural nodes.
def _structural_object_number_index(graph: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Return a cached object-number index for the graph's stable structural nodes."""
    nodes = graph.get("nodes", [])
    key = id(graph)
    stamp = (id(nodes), len(nodes))
    cached = _STRUCTURAL_OBJECT_INDEX_CACHE.get(key)
    if cached is not None and cached[0] == stamp[0] and cached[1] == stamp[1]:
        return cached[2]
    by_number = {
        int(v.get("object_number")): v
        for v in nodes
        if v.get("type") == "object" and isinstance(v.get("object_number"), int)
    }
    _STRUCTURAL_OBJECT_INDEX_CACHE[key] = (stamp[0], stamp[1], by_number)
    return by_number


# Purpose: Return the nearest structural room containing *node*, if one is encoded.
def _structural_room_ancestor(graph: dict[str, Any], node: dict[str, Any]) -> dict[str, Any] | None:
    """Return the nearest structural room containing *node*, if one is encoded."""
    by_number = _structural_object_number_index(graph)
    current = node
    seen: set[int] = set()
    while isinstance(current.get("parent"), int) and int(current.get("parent") or 0) > 0:
        parent_number = int(current.get("parent") or 0)
        if parent_number in seen:
            break
        seen.add(parent_number)
        parent = by_number.get(parent_number)
        if not parent:
            break
        if str(parent.get("semantic_role") or "") == "room":
            return parent
        current = parent
    return None


# Purpose: Return human-facing portable objects with their canonical/origin rooms.
def _takeable_object_catalog(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return human-facing portable objects with their canonical/origin rooms.

    This deliberately excludes parser/runtime scaffolding and obvious scenery.
    A structural object is considered takeable when it lives beneath a room and
    either has a portable semantic role, has no immobility/scenery attributes,
    or has already appeared in the runtime item ledger.
    """
    logistics = graph.get("logistics", {})
    ledger = list((logistics.get("items") or {}).values())
    ledger_by_z = {str(v.get("z_object_id")): v for v in ledger if v.get("z_object_id")}
    catalog: list[dict[str, Any]] = []
    seen: set[str] = set()
    excluded_roles = {"room", "portal", "portal_candidate", "fixture", "character", "plant", "liquid", "supporter"}
    immobile_attrs = {"scenery"}
    for node in graph.get("nodes", []):
        if node.get("type") != "object":
            continue
        if _is_compiler_direction_object(node):
            continue
        role = str(node.get("semantic_role") or "object")
        if role in excluded_roles:
            continue
        name = re.sub(r"\s+", " ", str(node.get("name") or "")).strip()
        if not name or name.startswith("(") or name.casefold() in {"class", "object", "routine", "string", "compass", "selfclass"}:
            continue
        room = _structural_room_ancestor(graph, node)
        ledger_rec = ledger_by_z.get(str(node.get("id")))
        attrs = {str(v).casefold() for v in node.get("attributes", [])}
        portable_role = role in {"container", "edible", "device"}
        structural_fixture_name = _looks_structural_fixture_name(name)
        # Runtime possession is authoritative.  Before runtime evidence exists,
        # reject the compiler's common open-only scenery shape and names that
        # plainly describe architecture/location geometry.
        runtime_portable = bool(ledger_rec and str(ledger_rec.get("status") or "") in {
            "inventory", "contained", "cache", "consumed", "destroyed"
        })
        dynamic_absent = bool(attrs) and attrs <= {"absent"}
        looks_portable = (
            runtime_portable
            or portable_role
            or "moved" in attrs
            or dynamic_absent
            or (not attrs and not structural_fixture_name)
        )
        if not room or not looks_portable or ((attrs & immobile_attrs or attrs == {"open"} or structural_fixture_name) and not runtime_portable):
            continue
        key = str(node.get("id") or "") or _normalized_object_name(name)
        if key in seen:
            continue
        seen.add(key)
        room_name = str(room.get("matched_room_name") or room.get("name") or "Unknown location")
        catalog.append({
            "name": name,
            "z_object_id": node.get("id"),
            "origin_room": room_name,
            "origin_room_id": str(room.get("id") or "") or None,
            "semantic_role": role,
        })
    # Preserve runtime-only inventory names too; they are real even when static
    # object matching was imperfect. Canonical Z-object names win over parser
    # aliases with no stable Z id so transient descriptions cannot duplicate a
    # canonical object row.
    canonical_names = {
        _normalized_object_name(str(item.get("name") or "")).casefold()
        for item in catalog
        if _normalized_object_name(str(item.get("name") or ""))
    }
    for rec in ledger:
        name = _normalized_object_name(str(rec.get("name") or ""))
        if not name:
            continue
        zid = str(rec.get("z_object_id") or "")
        if not zid and name.casefold() in canonical_names:
            continue
        dedupe_key = zid or f"runtime:{name.casefold()}"
        if dedupe_key in seen:
            continue
        status = str(rec.get("status") or "")
        if status not in {"inventory", "contained", "cache", "consumed", "destroyed"}:
            continue
        seen.add(dedupe_key)
        canonical_names.add(name.casefold())
        catalog.append({
            "name": name,
            "z_object_id": rec.get("z_object_id"),
            "origin_room": str(rec.get("location") or "unknown"),
            "origin_room_id": None,
            "semantic_role": "object",
        })
    return sorted(catalog, key=lambda v: str(v.get("name") or "").casefold())



# Purpose: Return the authoritative first-class location list for the story.
def _location_catalog(
    graph: dict[str, Any],
    session: dict[str, Any] | None = None,
    *,
    semantic_full: dict[str, Any] | None = None,
    semantic_live: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return the authoritative first-class location list for the story.

    Structural object IDs, not printed room names, own discovery/current state.
    That distinction is required for any story with duplicate room titles.
    """
    semantic_full = semantic_full if semantic_full is not None else semantic_graph_view(graph, player_view=False)
    semantic_by_id = {
        str(node.get("id") or ""): node
        for node in semantic_full.get("nodes", [])
        if node.get("type") == "room" and str(node.get("id") or "")
    }

    discovered_ids: set[str] = set()
    current_id = ""
    if session:
        semantic_live = semantic_live if semantic_live is not None else semantic_graph_view(graph, session=session, player_view=True)
        discovered_ids = {
            str(node.get("id") or "")
            for node in semantic_live.get("nodes", [])
            if node.get("type") == "room" and str(node.get("id") or "")
        }
        current_id = str(semantic_live.get("current_room") or "")
    else:
        discovered_ids = {
            room_id for room_id, node in semantic_by_id.items()
            if int(node.get("state_count") or 0) > 0
        }

    locations: list[dict[str, Any]] = []
    structural_ids: set[str] = set()
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") != "room":
            continue
        room_id = str(node.get("id") or "")
        internal_label = _normalized_object_name(str(node.get("name") or ""))
        room_classes = {str(v).casefold().strip() for v in node.get("classes", []) or []}
        printed_name = _structural_room_printed_name(node)
        name = "Maze" if room_classes & {"mazeroom", "diffmazeroom"} else (printed_name or internal_label)
        if not room_id or not name:
            continue
        structural_ids.add(room_id)
        semantic = semantic_by_id.get(room_id, {})
        status = "current" if room_id == current_id else ("discovered" if room_id in discovered_ids else "unvisited")
        locations.append({
            "id": room_id,
            "name": name,
            "internal_label": internal_label if internal_label and internal_label.casefold() != name.casefold() else "",
            "type": "location",
            "status": status,
            "semantic_room_id": room_id,
            "z_object_id": node.get("id"),
            "structurally_recovered": bool(node.get("structurally_inferred_room") or node.get("structurally_identified_room")),
            "state_count": int(semantic.get("state_count") or 0),
        })

    for room_id, semantic in semantic_by_id.items():
        if room_id in structural_ids:
            continue
        name = _normalized_object_name(str(semantic.get("name") or ""))
        if not name:
            continue
        status = "current" if room_id == current_id else ("discovered" if room_id in discovered_ids else "unvisited")
        locations.append({
            "id": room_id,
            "name": name,
            "type": "location",
            "status": status,
            "semantic_room_id": room_id,
            "z_object_id": semantic.get("z_object_id"),
            "structurally_recovered": bool(semantic.get("structurally_recovered")),
            "state_count": int(semantic.get("state_count") or 0),
            "runtime_only": True,
        })

    return sorted(locations, key=lambda rec: (str(rec.get("name") or "").casefold(), str(rec.get("id") or "")))


# Purpose: Persist the location catalog beside nodes/edges in canonical JSON.
def _refresh_first_class_locations(
    graph: dict[str, Any],
    session: dict[str, Any] | None = None,
    *,
    semantic_full: dict[str, Any] | None = None,
    semantic_live: dict[str, Any] | None = None,
) -> None:
    """Persist the location catalog beside nodes/edges in canonical JSON."""
    graph["locations"] = _location_catalog(
        graph, session=session, semantic_full=semantic_full, semantic_live=semantic_live
    )
    graph.setdefault("analysis", {})["location_count"] = len(graph["locations"])



PUZZLE_DISPLAY_GROUPS = [
    ('discovery', 'Find Something'),
    ('access', 'Get Through'),
    ('darkness', 'Need Light'),
    ('prerequisite', 'Need Something First'),
    ('character', "Someone's in the Way"),
    ('hazard', 'Danger / Obstacle'),
    ('conditional', 'Special Way Through'),
    ('navigation', 'Find the Way'),
    ('other', 'Other Puzzle'),
]


# Purpose: Return (display category, pathfinder relevance) for puzzle evidence.
def _puzzle_category(kind: str, evidence: str, action: str = '') -> tuple[str, bool]:
    """Return (display category, pathfinder relevance) for puzzle evidence.

    The crawler sees many failed direction probes over a long run.  A bare
    "can't go that way" is useful diagnostic history, but it is not itself a
    puzzle and must not keep a room in the progression frontier forever.
    Concrete state requirements (locked/closed portals, darkness, guards,
    prerequisites, hazards, or a proven conditional destination) remain
    actionable and may influence pathfinding.
    """
    k = str(kind or '').casefold()
    e = re.sub(r'\s+', ' ', str(evidence or '')).casefold()
    a = str(action or '').casefold()
    if k == 'discovery frontier':
        return 'discovery', True
    if 'dark' in k or any(x in e for x in CATALOG_DARKNESS_PHRASES):
        return 'darkness', True
    if any(x in e for x in CATALOG_LOCKED_BLOCKER_PHRASES):
        return 'access', True
    if any(x in e for x in CATALOG_REQUIREMENT_PHRASES):
        return 'prerequisite', True
    if any(x in e for x in CATALOG_GUARDIAN_PHRASES):
        return 'character', True
    if any(x in e for x in CATALOG_BLOCKED_PASSAGE_PHRASES):
        return 'hazard', True
    if 'state-dependent' in k or 'dynamic exit' in k or 'conditional' in k:
        return 'conditional', True
    if any(x in e for x in NO_WAY_PHRASES) or a in DIRECTIONS:
        return 'navigation', False
    return 'other', False


# Purpose: Handle decorate puzzle for this operation.
def _decorate_puzzle(puzzle: dict[str, Any]) -> dict[str, Any]:
    """Handle decorate puzzle for this stage of the Interactive Fiction pipeline."""
    rec = dict(puzzle)
    category, relevant = _puzzle_category(
        str(rec.get('kind') or ''), str(rec.get('evidence') or ''), str(rec.get('action') or '')
    )
    rec['category'] = category
    rec['pathfinder_relevant'] = bool(relevant)
    return rec


# Purpose: Return primary find-everything objectives, separate from puzzle locations.
def _discovery_objective_catalog(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return primary find-everything objectives, separate from puzzle locations.

    Compiler structure may tell Agatha that a room/object/character exists, but
    only exact runtime observation marks it discovered.
    """
    observed_rooms = set(_observed_static_room_ids(graph))
    found_keys = _found_object_ledger_keys(graph)

    # Historical exact-state observations are discovery evidence even when an
    # older crawler version intentionally excluded fixed scenery/portals/plants
    # from the portable item ledger. Match only within the exact structural room
    # so repeated names elsewhere cannot create false discoveries.
    observed_names_by_room: dict[str, list[str]] = {}
    for observation in (((graph.get("logistics") or {}).get("state_object_observations") or {}).values()):
        room_id = str(observation.get("structural_room_id") or "").strip()
        if not room_id:
            continue
        bucket = observed_names_by_room.setdefault(room_id, [])
        for visible_name in _presentation_room_visible_names(observation):
            normalized = _normalized_object_name(str(visible_name or ""))
            if normalized and all(not _name_matches(normalized, prior) for prior in bucket):
                bucket.append(normalized)

    room_names = {
        str(node.get("id") or ""): _normalized_object_name(
            str(node.get("matched_room_name") or node.get("name") or "")
        )
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") == "room"
    }
    objectives: list[dict[str, Any]] = []
    for room_id, room_name in room_names.items():
        if not room_id or is_guarded_orphan_room(graph, room_id):
            continue
        found = room_id in observed_rooms
        objectives.append({
            "id": f"objective:room:{room_id}",
            "objective_type": "room",
            "kind": "discover room",
            "name": room_name or room_id,
            "room_id": room_id,
            "status": "discovered" if found else "undiscovered",
            "evidence": "runtime room observed" if found else "structural room not yet observed at runtime",
        })

    for item in _dashboard_object_catalog(graph, location_catalog=[]):
        object_id = str(item.get("z_object_id") or "").strip()
        object_name = _normalized_object_name(str(item.get("name") or "")).strip()
        origin_room_id = str(item.get("origin_room_id") or "").strip()
        if not object_id or not object_name or not origin_room_id:
            continue
        if is_guarded_orphan_room(graph, origin_room_id):
            continue
        role = str(item.get("physical_role") or item.get("semantic_role") or "object")
        tags = {str(v) for v in item.get("semantic_tags", []) or []}
        objective_type = "character" if (role == "character" or "character" in tags) else "object"
        found = object_id in found_keys or f"z:{object_id}" in found_keys
        if not found:
            found = any(
                _name_matches(object_name, observed_name)
                for observed_name in observed_names_by_room.get(origin_room_id, [])
            )
        objectives.append({
            "id": f"objective:{objective_type}:{object_id}",
            "objective_type": objective_type,
            "kind": f"discover {objective_type}",
            "name": object_name,
            "object_id": object_id,
            "origin_room_id": origin_room_id,
            "location": room_names.get(origin_room_id, str(item.get("origin_room") or origin_room_id)),
            "semantic_role": role,
            "status": "discovered" if found else "undiscovered",
            "evidence": "runtime entity observed" if found else "structural entity not yet observed at runtime",
        })
    return sorted(
        objectives,
        key=lambda r: (
            0 if r.get("status") == "undiscovered" else 1,
            str(r.get("objective_type") or ""),
            str(r.get("location") or r.get("name") or "").casefold(),
            str(r.get("name") or "").casefold(),
        ),
    )


# Purpose: Expose traversal's puzzle hypotheses as first-class diagnostic data.
def _puzzle_catalog(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose traversal's puzzle hypotheses as first-class diagnostic data.

    A failed direction probe is *not* automatically a puzzle. Runtime exit
    failures only become puzzle hypotheses when the response contains concrete
    obstruction/requirement evidence, when traversal recorded an explicit
    active constraint, or when a dynamic exit was runtime-resolved. Logical
    source/action duplicates are coalesced so one obstacle appears once.
    """
    room_names = {
        str(node.get("id") or ""): _normalized_object_name(str(node.get("matched_room_name") or node.get("name") or ""))
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") == "room"
    }
    runtime = graph.get("analysis", {}).get("structural_exit_runtime", {}) or {}

    # Runtime exit records can legitimately have an empty last_response when the
    # probe is reconstructed from a saved/specialist transition.  Preserve the
    # latest exact room prose as fallback evidence so a genuine blocked computed
    # exit still has human-readable puzzle context (bridge/troll, tight passage,
    # guard, etc.) instead of disappearing from the Unsolved panel.
    latest_room_observation: dict[str, str] = {}
    for state in graph.get("nodes", []) or []:
        if state.get("type") != "state":
            continue
        room_id = str(state.get("structural_room_id") or "")
        observation = re.sub(r"\s+", " ", str(state.get("observation") or "")).strip()
        if room_id and observation:
            latest_room_observation[room_id] = observation

    contains_by_from: dict[str, list[str]] = {}
    object_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", []) or []
        if node.get("type") == "object" and str(node.get("id") or "")
    }
    for edge in graph.get("edges", []) or []:
        if edge.get("type") == "contains":
            contains_by_from.setdefault(str(edge.get("from") or ""), []).append(str(edge.get("to") or ""))

    # Purpose: Name semantic blocker/portal entities actually mentioned by game prose.
    def blocker_labels_for_room(room_id: str, evidence: str) -> list[str]:
        """Name semantic blocker/portal entities actually mentioned by game prose."""
        text = re.sub(r"\s+", " ", str(evidence or "")).casefold()
        queue = list(contains_by_from.get(room_id, []))
        seen: set[str] = set()
        labels: list[tuple[int, str]] = []
        while queue:
            oid = queue.pop(0)
            if not oid or oid in seen:
                continue
            seen.add(oid)
            queue.extend(contains_by_from.get(oid, []))
            node = object_by_id.get(oid) or {}
            role = str(node.get("semantic_role") or "object")
            tags = {str(v) for v in node.get("semantic_tags", []) or []}
            if role not in {"character", "portal", "portal_candidate", "device", "vehicle", "fixture"} and not (tags & {"portal", "device", "character"}):
                continue
            name = _normalized_object_name(str(node.get("name") or ""))
            if not name:
                continue
            tokens = [t for t in re.findall(r"[a-z0-9'-]+", name.casefold()) if len(t) >= 3]
            if not any(re.search(rf"\b{re.escape(token)}\b", text) for token in tokens):
                continue
            priority = 0 if role == "character" else 1 if role in {"portal", "portal_candidate"} else 2
            labels.append((priority, name))
        labels.sort(key=lambda pair: (pair[0], pair[1].casefold()))
        result: list[str] = []
        for _priority, label in labels:
            if label not in result:
                result.append(label)
        return result[:4]

    # Resolve canonical direction targets once so every puzzle row can name
    # both the room containing the obstacle and, when applicable, the room the
    # blocked direction is trying to reach.  This keeps the diagnostic useful
    # even for active-constraint records that only store a source + direction.
    direction_targets: dict[tuple[str, str], str] = {}
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit":
            continue
        src = str(edge.get("from") or "")
        action = str(edge.get("action") or "").casefold().strip()
        dst = str(edge.get("to") or "")
        if src and action and dst:
            direction_targets[(src, action)] = room_names.get(dst, dst)

    # Purpose: Handle destination for for this operation.
    def destination_for(src: str, action: str, fallback: str = "") -> str:
        """Handle destination for for this stage of the Interactive Fiction pipeline."""
        canonical = _canonical_direction_from_action(action) or str(action or "").casefold().strip()
        return direction_targets.get((str(src or ""), canonical), fallback)

    # Purpose: Handle puzzle name for this operation.
    def puzzle_name(location: str, label: str, *, destination: str = "") -> str:
        """Handle puzzle name for this stage of the Interactive Fiction pipeline."""
        location = str(location or "?").strip() or "?"
        label = str(label or "puzzle").strip() or "puzzle"
        destination = str(destination or "").strip()
        if destination and destination != location:
            return f"{location}: {label} \u2192 {destination}"
        return f"{location}: {label}"

    # Purpose: Handle logical key for this operation.
    def logical_key(src: str, action: str, *, kind: str = "") -> tuple[str, str]:
        # Darkness is one missing capability at a location, even when several
        # compass probes rediscover it.  Keep edge-specific constraints inside
        # traversal, but present/count one first-class puzzle per source room.
        """Handle logical key for this stage of the Interactive Fiction pipeline."""
        if str(kind or "").casefold() == "darkness":
            return (str(src or ""), "<darkness-capability>")
        return (str(src or ""), str(action or "").casefold().strip())

    # Purpose: Return whether blocking evidence.
    def has_blocking_evidence(response: str) -> bool:
        """Return whether the supplied state has blocking evidence."""
        text = re.sub(r"\s+", " ", str(response or "")).casefold()
        if not text:
            return False
        # Concrete parser/world feedback that implies a state-dependent
        # obstacle or requirement. Generic room redisplay / no movement is
        # intentionally absent from this list.
        markers = BLOCKING_EVIDENCE_PHRASES
        return any(marker in text for marker in markers)

    # Primary discovery objectives are separate from puzzles. A puzzle is a
    # *place* where discovery is still owed: an undiscovered object/character in
    # that room, or a known connection from that room to an undiscovered room.
    objectives = _discovery_objective_catalog(graph)
    graph["discovery_objectives"] = objectives
    observed_room_ids = set(_observed_static_room_ids(graph))

    # One entry per logical source/action. Priority prevents a stale generic
    # runtime failure from appearing beside a stronger explicit or solved view.
    candidates: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}

    # Purpose: Handle offer for this operation.
    def offer(key: tuple[str, str], priority: int, puzzle: dict[str, Any]) -> None:
        """Handle offer for this stage of the Interactive Fiction pipeline."""
        prior = candidates.get(key)
        if prior is None or priority > prior[0]:
            candidates[key] = (priority, _decorate_puzzle(puzzle))

    owed_by_room: dict[str, list[dict[str, Any]]] = {}
    for objective in objectives:
        if str(objective.get("status") or "") != "undiscovered":
            continue
        if objective.get("objective_type") in {"object", "character"}:
            rid = str(objective.get("origin_room_id") or "")
            if rid in observed_room_ids:
                owed_by_room.setdefault(rid, []).append(objective)

    runtime_connection_proofs = {
        (str(row.get("source_room_id") or ""), str(row.get("objective_action") or "").casefold().strip())
        for row in (graph.get("analysis") or {}).get("runtime_connection_discovery_proofs", []) or []
        if isinstance(row, dict)
    }

    for edge in graph.get("edges", []):
        if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        if src not in observed_room_ids:
            continue
        if _structural_exit_status(graph, edge) == "runtime_unconfirmed":
            continue

        action = str(edge.get("action") or "")
        if (src, action.casefold().strip()) in runtime_connection_proofs:
            # Authoritative traversal already proved this source connection. The
            # destination may still need structural identity, but that is a new
            # discovery obligation rather than an unsolved source-edge puzzle.
            continue
        unresolved_connection = False
        target_name = ""
        target_room_id = ""
        if dst in room_names:
            if dst in observed_room_ids or is_guarded_orphan_room(graph, dst):
                continue
            unresolved_connection = True
            target_name = room_names.get(dst, dst)
            target_room_id = dst
        elif (
            edge.get("type") == "structural_dynamic_exit"
            or dst.startswith("exit-routine:")
        ):
            # A computed exit is discovery debt until runtime resolves where it
            # goes. This is the generic representation for bridges, guarded
            # canyons, ferries, magic transitions, etc. whose far side is not a
            # literal structural room edge yet.
            if bool(edge.get("resolved")) or bool(edge.get("runtime_resolved_dynamic_exit")):
                continue
            unresolved_connection = True
            target_name = "unknown destination"

        if not unresolved_connection:
            continue
        owed_by_room.setdefault(src, []).append({
            "id": f"objective:connection:{src}:{action}:{dst or '<dynamic>'}",
            "objective_type": "connection",
            "name": target_name,
            "target_room_id": target_room_id or None,
            "target": dst or None,
            "action": action,
            "status": "undiscovered",
        })

    for room_id, owed in owed_by_room.items():
        location = room_names.get(room_id, room_id)
        object_count = sum(1 for o in owed if o.get("objective_type") == "object")
        character_count = sum(1 for o in owed if o.get("objective_type") == "character")
        connection_count = sum(1 for o in owed if o.get("objective_type") == "connection")
        summary_parts = []
        if object_count: summary_parts.append(f"{object_count} object{'s' if object_count != 1 else ''}")
        if character_count: summary_parts.append(f"{character_count} character{'s' if character_count != 1 else ''}")
        if connection_count: summary_parts.append(f"{connection_count} undiscovered room connection{'s' if connection_count != 1 else ''}")
        offer((room_id, "<discovery-frontier>"), 45, {
            "id": f"puzzle:discovery:{room_id}",
            "name": puzzle_name(location, "discovery frontier"),
            "kind": "discovery frontier",
            "status": "unsolved",
            "source_room_id": room_id,
            "location": location,
            "blocks": ", ".join(summary_parts),
            "action": "<discover>",
            "attempts": 0,
            "evidence": "Discovery owed here: " + ", ".join(summary_parts),
            "owed_objective_ids": [str(o.get("id") or "") for o in owed],
            "owed_objectives": owed,
        })


    # If a discovery-frontier puzzle existed previously and all of its owed
    # objectives are now discovered, emit one solved row so lifecycle history
    # records the transition instead of having the puzzle silently disappear.
    lifecycle_records = (
        ((graph.get("analysis") or {}).get("puzzle_lifecycle") or {}).get("records") or {}
    )
    for prior_id, prior in lifecycle_records.items():
        if not str(prior_id).startswith("puzzle:discovery:"):
            continue
        room_id = str(prior_id).split("puzzle:discovery:", 1)[1]
        if not room_id or room_id in owed_by_room or room_id not in room_names:
            continue
        location = room_names.get(room_id, room_id)
        offer((room_id, "<discovery-frontier>"), 45, {
            "id": prior_id,
            "name": puzzle_name(location, "discovery frontier"),
            "kind": "discovery frontier",
            "status": "solved",
            "source_room_id": room_id,
            "location": location,
            "blocks": "",
            "action": "<discover>",
            "attempts": 0,
            "evidence": "All previously owed discovery objectives at this location are now discovered",
            "owed_objective_ids": [],
            "owed_objectives": [],
        })

    for edge_key, rec in runtime.items():
        status = str(rec.get("status") or "")
        attempts = int(rec.get("attempts") or 0)
        if status not in {"blocked_or_no_change", "state_dependent_or_divergent"}:
            continue
        src = str(rec.get("from") or "")
        dst = str(rec.get("to") or "")
        # Guarded orphan topology is diagnostic compiler/runtime disagreement,
        # not an actionable gameplay puzzle. Suppress both puzzles located in
        # the orphan and puzzles whose alleged blocked destination is the orphan.
        if is_guarded_orphan_room(graph, src) or is_guarded_orphan_room(graph, dst):
            continue
        direction = str(rec.get("direction") or rec.get("last_action") or "?")
        evidence = str(rec.get("last_response") or "").strip()
        computed_exit = dst.startswith("exit-routine:")
        if not evidence:
            evidence = latest_room_observation.get(src, "")
        # Ordinary same-state compass failures still are not puzzles. A blocked
        # computed exit is different: the Z8 scrape proves a real connection and
        # runtime proves it currently cannot traverse, so it is a first-class
        # blocked-boundary constraint even when the probe response itself was not
        # retained. Room prose supplies the clue context in that case.
        if status == "blocked_or_no_change" and not computed_exit and not has_blocking_evidence(evidence):
            continue
        key = logical_key(src, direction)
        location = room_names.get(src, src)
        blocked_destination = room_names.get(dst, "unknown destination" if computed_exit else dst)
        blocker_labels = blocker_labels_for_room(src, evidence)
        blocker_summary = " / ".join(blocker_labels)
        label = blocker_summary or ("blocked connection" if computed_exit else direction)
        offer(key, 20 if computed_exit and status == "blocked_or_no_change" else 10, {
            "id": f"exit:{src}:{direction}:{dst}",
            "name": puzzle_name(location, f"{label}: {direction}", destination=blocked_destination),
            "kind": "blocked exit" if status == "blocked_or_no_change" else "state-dependent exit",
            "status": "unsolved",
            "source_room_id": src,
            "location": location,
            "blocks": blocked_destination,
            "blockers": blocker_labels,
            "action": direction,
            "attempts": attempts,
            "evidence": evidence,
        })

    for constraint in graph.get("analysis", {}).get("active_constraints", []) or []:
        src = str(constraint.get("source_room_id") or "")
        action = str(constraint.get("blocked_action") or "?")
        if is_guarded_orphan_room(graph, src):
            continue
        blocked_destination_id = ""
        for candidate_edge in graph.get("edges", []):
            if (
                candidate_edge.get("type") == "structural_exit"
                and str(candidate_edge.get("from") or "") == src
                and str(candidate_edge.get("action") or "").casefold().strip() == action.casefold().strip()
            ):
                blocked_destination_id = str(candidate_edge.get("to") or "")
                break
        if blocked_destination_id and is_guarded_orphan_room(graph, blocked_destination_id):
            continue
        kind = str(constraint.get("kind") or "constraint")
        resolved = bool(constraint.get("resolved"))
        key = logical_key(src, action, kind=kind)
        location = room_names.get(src, str(constraint.get("source_room_name") or src))
        blocked_destination = destination_for(src, action)
        offer(key, 30, {
            "id": f"constraint:{kind}:{src}:{action}",
            "name": puzzle_name(location, f"{kind}: {action}", destination=blocked_destination),
            "kind": kind,
            "status": "solved" if resolved else "unsolved",
            "source_room_id": src,
            "location": location,
            "blocks": blocked_destination or action,
            "action": action,
            "attempts": int(constraint.get("attempts") or 0),
            "evidence": str(constraint.get("evidence") or constraint.get("response") or ""),
        })

    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit" or not edge.get("runtime_resolved_dynamic_exit"):
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        action = str(edge.get("action") or "?")
        key = logical_key(src, action)
        location = room_names.get(src, src)
        blocked_destination = room_names.get(dst, dst)
        offer(key, 40, {
            "id": f"dynamic:{src}:{action}:{dst}",
            "name": puzzle_name(location, f"dynamic exit: {action}", destination=blocked_destination),
            "kind": "dynamic exit",
            "status": "solved",
            "source_room_id": src,
            "location": location,
            "blocks": blocked_destination,
            "action": action,
            "attempts": 0,
            "evidence": "runtime destination resolved",
        })

    puzzles = [entry for _, entry in candidates.values()]
    return sorted(
        puzzles,
        key=lambda p: (
            0 if p.get("status") == "unsolved" else 1,
            str(p.get("location") or "").casefold(),
            str(p.get("name") or "").casefold(),
        ),
    )

# Purpose: Stable logical identity for the cumulative puzzle ledger.
def _puzzle_history_key(puzzle: dict[str, Any]) -> tuple[str, str]:
    """Stable logical identity for the cumulative puzzle ledger.

    Puzzle implementation records can change kind/id as runtime evidence gets
    stronger (for example, a blocked exit can later become an explicit
    constraint or a runtime-resolved dynamic exit).  The human puzzle is still
    the same source-location/action pair, so archive by that logical identity.
    """
    source = str(puzzle.get("source_room_id") or puzzle.get("location") or "").casefold().strip()
    if str(puzzle.get("category") or puzzle.get("kind") or "").casefold() in {"darkness", "darkness / light"}:
        return source, "<darkness-capability>"
    action = str(puzzle.get("action") or "").casefold().strip()
    canonical = _canonical_direction_from_action(action) or action
    return source, canonical


# Purpose: Return True for the display-level Darkness / Light puzzle family.
def _is_darkness_puzzle(puzzle: dict[str, Any]) -> bool:
    """Return True for the display-level Darkness / Light puzzle family."""
    return str(puzzle.get("category") or puzzle.get("kind") or "").casefold().strip() in {
        "darkness", "darkness / light"
    }


# Purpose: Collapse solved evidence into human-scale logical puzzle entries.
def _roll_up_solved_puzzles(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse solved evidence into human-scale logical puzzle entries.

    Traversal keeps edge/action/state evidence in its runtime constraint/history
    structures.  The solved-puzzle ledger is a presentation/history surface, so
    displaying every darkness observation as a separate solved puzzle only makes
    crawler evidence look like dozens of distinct puzzles.  Keep non-darkness
    puzzles at their existing logical source/action granularity, but represent
    solved Darkness / Light as one capability puzzle with a compact location
    summary.  Unsolved darkness is intentionally *not* rolled up globally: the
    pathfinder still needs to know which source rooms have an outstanding light
    requirement.
    """
    darkness: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for raw in rows:
        rec = _decorate_puzzle(raw)
        (darkness if _is_darkness_puzzle(rec) else others).append(rec)

    if darkness:
        locations = sorted({
            str(rec.get("location") or rec.get("source_room_id") or "").strip()
            for rec in darkness
            if str(rec.get("location") or rec.get("source_room_id") or "").strip()
        }, key=str.casefold)
        source_ids = sorted({
            str(rec.get("source_room_id") or "").strip()
            for rec in darkness if str(rec.get("source_room_id") or "").strip()
        })
        attempts = sum(int(rec.get("attempts") or 0) for rec in darkness)
        preview = ", ".join(locations[:6])
        if len(locations) > 6:
            preview += f", +{len(locations) - 6} more"
        evidence_count = sum(int(rec.get("evidence_count") or 1) for rec in darkness)
        aggregate = {
            "id": "solved:rollup:darkness-capability",
            "name": "Need Light",
            "kind": "darkness",
            "category": "darkness",
            "status": "solved",
            "pathfinder_relevant": False,
            "source_room_id": "",
            "source_room_ids": source_ids,
            "location": "Multiple locations" if len(locations) != 1 else locations[0],
            "locations": locations,
            "blocks": f"{len(locations)} location{'s' if len(locations) != 1 else ''}",
            "action": "",
            "attempts": attempts,
            "location_count": len(locations),
            "evidence_count": evidence_count,
            "evidence": (
                f"Resolved darkness/light evidence across {len(locations)} "
                f"location{'s' if len(locations) != 1 else ''}"
                + (f": {preview}" if preview else "")
            ),
        }
        others.append(aggregate)

    return sorted(
        others,
        key=lambda p: (
            str(p.get("category") or "").casefold(),
            str(p.get("location") or "").casefold(),
            str(p.get("name") or "").casefold(),
        ),
    )


# Purpose: Refresh primary discovery puzzles and supporting constraints.
def _refresh_first_class_puzzles(graph: dict[str, Any]) -> None:
    """Refresh primary discovery puzzles and supporting constraints.

    A Puzzle is a location where discovery is owed. Darkness, locks, guards,
    hazards and conditional exits are *constraints* that explain why/how that
    puzzle may be blocked; they remain first-class planner evidence but are not
    counted as separate puzzles.
    """
    # Semantic modules can expand between checkpoints. Re-annotate structural
    # objects non-destructively so a resumed graph immediately learns new tags
    # such as Readable without rebuilding the Z8 structural scrape.
    strong_animate_evidence = re.compile(
        r"\b(he|him|his|she|her|hers|who|someone|person|creature|animal|beast|monster|man|woman|boy|girl)\b",
        re.IGNORECASE,
    )
    for node in graph.get("nodes", []) or []:
        if not isinstance(node, dict) or node.get("type") != "object":
            continue
        annotate_node(node)
        # Repair the old static-actor false-positive on resume as well as on a
        # fresh scrape. Only heuristic promotions are eligible for demotion; an
        # explicit compiler actor class remains authoritative.
        if (
            str(node.get("semantic_role") or "") == "character"
            and node.get("character_static_evidence")
            and not node.get("character_class_evidence")
            and not is_character_text(str(node.get("name") or ""))
            and not strong_animate_evidence.search(str(node.get("character_static_evidence") or ""))
        ):
            node["semantic_role"] = "object"
            node["character_static_evidence_rejected"] = str(node.pop("character_static_evidence", ""))[:500]

    current = _puzzle_catalog(graph)
    puzzles = [
        dict(p) for p in current
        if str(p.get("kind") or "").casefold() == "discovery frontier"
    ]
    constraints = [
        dict(p) for p in current
        if str(p.get("kind") or "").casefold() != "discovery frontier"
    ]

    unsolved = sorted(
        [p for p in puzzles if str(p.get("status") or "") == "unsolved"],
        key=lambda p: (str(p.get("location") or "").casefold(), str(p.get("name") or "").casefold()),
    )
    solved = sorted(
        [p for p in puzzles if str(p.get("status") or "") == "solved"],
        key=lambda p: (str(p.get("location") or "").casefold(), str(p.get("name") or "").casefold()),
    )
    unsolved_constraints = sorted(
        [p for p in constraints if str(p.get("status") or "") == "unsolved"],
        key=lambda p: (str(p.get("location") or "").casefold(), str(p.get("name") or "").casefold()),
    )
    solved_constraints = sorted(
        [p for p in constraints if str(p.get("status") or "") == "solved"],
        key=lambda p: (str(p.get("location") or "").casefold(), str(p.get("name") or "").casefold()),
    )

    # Constraints explain a puzzle; they are not separate user-facing puzzle
    # identities. Attach every current blocker/conditional requirement to the
    # discovery puzzle at the same room so Unsolved tells the user *why* the red
    # square is blocked (for example rickety bridge / burly troll) instead of
    # showing only a generic "discovery frontier" row.
    constraints_by_room: dict[str, list[dict[str, Any]]] = {}
    for constraint in unsolved_constraints:
        rid = str(constraint.get("source_room_id") or "")
        if rid:
            constraints_by_room.setdefault(rid, []).append(constraint)
    # A blocker can remain physically unresolved even after Agatha has found a
    # legitimate route around it. Keep those as two distinct facts: the exact
    # blocked connections remain unsolved constraints, while a canonical move
    # from this room into newly discovered territory records solved bypass
    # progress. This prevents a UI goal such as "get past snake" from implying
    # that Agatha never reached anything beyond the obstacle.
    solve_steps = (((graph.get("analysis") or {}).get("solve_trace") or {}).get("steps") or [])
    for puzzle in unsolved:
        rid = str(puzzle.get("source_room_id") or "")
        attached = [dict(c) for c in constraints_by_room.get(rid, [])]
        puzzle["constraints"] = attached
        puzzle["blocker_names"] = list(dict.fromkeys(
            name
            for constraint in attached
            for name in (constraint.get("blockers") or [])
            if str(name).strip()
        ))
        puzzle["blocked_boundary"] = any(str(c.get("kind") or "") == "blocked exit" for c in attached)

        blocked_actions = {
            (_canonical_direction_from_action(str(c.get("action") or "")) or str(c.get("action") or "").casefold().strip())
            for c in attached
            if c.get("blockers")
        }
        bypass_routes: list[dict[str, Any]] = []
        if puzzle["blocker_names"] and blocked_actions:
            seen_bypass: set[tuple[str, str]] = set()
            for step in solve_steps:
                if not isinstance(step, dict) or str(step.get("source_room_id") or "") != rid:
                    continue
                action_raw = str(step.get("action") or "").strip()
                action = _canonical_direction_from_action(action_raw) or action_raw.casefold()
                target_id = str(step.get("target_room_id") or "").strip()
                if not action or action in blocked_actions or not target_id or target_id == rid:
                    continue
                # Only call this a bypass when the canonical move materially
                # expanded discovery. Ordinary exits back to already-known rooms
                # are not evidence that the obstacle was routed around.
                if not (step.get("new_rooms") or []):
                    continue
                key = (action, target_id)
                if key in seen_bypass:
                    continue
                seen_bypass.add(key)
                bypass_routes.append({
                    "status": "solved",
                    "action": action,
                    "target_room_id": target_id,
                    "target_room": str(step.get("target_room") or room_names.get(target_id, target_id)),
                    "blockers": list(puzzle["blocker_names"]),
                    "source_room_id": rid,
                    "source_room": str(puzzle.get("location") or room_names.get(rid, rid)),
                })
        puzzle["bypass_routes"] = bypass_routes
        puzzle["bypass_progress_status"] = "solved" if bypass_routes else "unresolved"

    graph["unsolved_puzzles"] = unsolved
    graph["solved_puzzles"] = solved
    graph["puzzles"] = unsolved + solved
    graph["unsolved_constraints"] = unsolved_constraints
    graph["solved_constraints"] = solved_constraints
    graph["constraints"] = unsolved_constraints + solved_constraints

    objectives = _discovery_objective_catalog(graph)
    graph["discovery_objectives"] = objectives
    analysis = graph.setdefault("analysis", {})
    analysis["discovery_objective_count"] = len(objectives)
    analysis["undiscovered_room_count"] = sum(
        1 for o in objectives if o.get("objective_type") == "room" and o.get("status") == "undiscovered"
    )
    analysis["undiscovered_object_count"] = sum(
        1 for o in objectives if o.get("objective_type") == "object" and o.get("status") == "undiscovered"
    )
    analysis["undiscovered_character_count"] = sum(
        1 for o in objectives if o.get("objective_type") == "character" and o.get("status") == "undiscovered"
    )
    analysis["unsolved_puzzle_count"] = len(unsolved)
    analysis["solved_puzzle_count"] = len(solved)
    analysis["puzzle_count"] = len(graph["puzzles"])
    analysis["unsolved_constraint_count"] = len(unsolved_constraints)
    analysis["solved_constraint_count"] = len(solved_constraints)
    analysis["constraint_count"] = len(graph["constraints"])

    update_puzzle_lifecycle(graph, graph["puzzles"])
    # Migrate already-owned runtime history before linking clues so a resumed
    # crawl can immediately use earlier responses instead of rediscovering them.
    hydrate_clues_from_graph_history(graph, set(KNOWN_INTERACTION_VERBS) | set(_dictionary_verbs(graph)))

    # Relinking every historical clue is O(clues \u00d7 objectives) and mature CCA
    # runs already own well over a thousand unique clue records. Recompute links
    # only when the unsolved puzzle/objective landscape changes. New clues link
    # themselves immediately in record_clue().
    clue_target_basis = [
        str(p.get("id") or "") + ":" + ",".join(str(v) for v in p.get("owed_objective_ids", []) or [])
        for p in graph.get("unsolved_puzzles", []) or []
    ] + [
        str(o.get("id") or "")
        for o in graph.get("discovery_objectives", []) or []
        if str(o.get("status") or "") == "undiscovered"
    ]
    clue_target_signature = hashlib.sha1(
        "|".join(sorted(clue_target_basis)).encode("utf-8", "ignore")
    ).hexdigest()[:20]
    if str(analysis.get("clue_link_target_signature") or "") != clue_target_signature:
        relink_all_clues(graph)
        analysis["clue_link_target_signature"] = clue_target_signature

    # Promote strong story-authored clue relationships into durable solver
    # hypotheses after puzzle links are current. Rebuild only when clue/objective
    # evidence changed; mature runs may own thousands of clues and checkpoint/UI
    # refresh must never rescan the entire clue corpus unnecessarily.
    hypothesis_records = (((analysis.get("clue_hypotheses") or {}).get("records")) or {})
    if analysis.get("clue_hypotheses_dirty") or not hypothesis_records:
        refresh_clue_hypotheses(graph, _dictionary_verbs(graph))

    # Materialize the compact semantic puzzle graph only after clue links and
    # Agatha's candidate hypotheses are current.  This is the model consumed by
    # the UI and other model-level reasoning; it never reparses interpreter prose.
    refresh_puzzle_model(graph)
    analysis["puzzle_model_schema"] = PUZZLE_MODEL_SCHEMA


# Purpose: Return every human-facing structural object with an explicit type.
def _dashboard_object_catalog(
    graph: dict[str, Any], *, location_catalog: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Return every human-facing structural object with an explicit type.

    Unlike traversal's takeable-object catalog, the dashboard is diagnostic: it
    must show fixtures, portals, supporters, characters/creatures, containers,
    and ordinary objects together so every visible object has one classification
    instead of requiring a separate character panel. Compiler scaffolding and
    room nodes are excluded.
    """
    catalog: list[dict[str, Any]] = []
    seen: set[str] = set()
    ignored_names = {"class", "object", "routine", "string", "compass", "selfclass"}

    # This catalog is used by dashboard/checkpoint publication and by critical
    # frontier recovery.  _structural_room_ancestor() historically rebuilt the
    # complete object-number index for every object, making one catalog pass
    # O(objects^2).  Build the immutable structural parent index once here.
    by_number = {
        int(v.get("object_number")): v
        for v in graph.get("nodes", [])
        if v.get("type") == "object" and isinstance(v.get("object_number"), int)
    }

    # Purpose: Handle catalog room ancestor for this operation.
    def catalog_room_ancestor(node: dict[str, Any]) -> dict[str, Any] | None:
        """Handle catalog room ancestor for this stage of the Interactive Fiction pipeline."""
        current = node
        seen_numbers: set[int] = set()
        while isinstance(current.get("parent"), int) and int(current.get("parent") or 0) > 0:
            parent_number = int(current.get("parent") or 0)
            if parent_number in seen_numbers:
                break
            seen_numbers.add(parent_number)
            parent = by_number.get(parent_number)
            if not parent:
                break
            if str(parent.get("semantic_role") or "") == "room":
                return parent
            current = parent
        return None

    for node in graph.get("nodes", []):
        if node.get("type") != "object":
            continue
        role = str(node.get("semantic_role") or "object")
        if role == "room":
            continue
        semantic_tags = [str(v) for v in node.get("semantic_tags", []) or [] if str(v)]
        display_role = "readable" if "readable" in semantic_tags else role
        name = re.sub(r"\s+", " ", str(node.get("name") or "")).strip()
        if not name or name.startswith("(") or name.casefold() in ignored_names:
            continue
        room = catalog_room_ancestor(node)
        room_name = str((room or {}).get("matched_room_name") or (room or {}).get("name") or "unknown")
        key = str(node.get("id") or "") or f"{role}:{name.casefold()}"
        if key in seen:
            continue
        seen.add(key)
        catalog.append({
            "name": name,
            "z_object_id": node.get("id"),
            "origin_room": room_name,
            "origin_room_id": (str(room.get("id") or "") or None) if room else None,
            "semantic_role": display_role,
            "physical_role": role,
            "semantic_tags": semantic_tags,
        })

    # Runtime-only objects are real too. Preserve them even when static matching
    # failed, while inheriting any recorded semantic classification. Location
    # identity is authoritative and must never leak back into the object list.
    locations_for_names = location_catalog if location_catalog is not None else _location_catalog(graph)
    location_names = {
        _normalized_object_name(str(loc.get("name") or "")).casefold()
        for loc in locations_for_names
        if _normalized_object_name(str(loc.get("name") or ""))
    }
    structural_names = {
        _normalized_object_name(str(item.get("name") or "")).casefold()
        for item in catalog
        if str(item.get("z_object_id") or "").strip()
        and _normalized_object_name(str(item.get("name") or ""))
    }
    for rec in ((graph.get("logistics") or {}).get("items") or {}).values():
        name = _normalized_object_name(str(rec.get("name") or ""))
        if name.casefold() in location_names:
            continue
        if not name:
            continue
        zid = str(rec.get("z_object_id") or "")
        if not zid and name.casefold() in structural_names:
            continue
        key = zid or f"runtime:{name.casefold()}"
        if key in seen:
            continue
        seen.add(key)
        runtime_tags = [str(v) for v in rec.get("semantic_tags", []) or [] if str(v)]
        runtime_role = str(rec.get("semantic_role") or "object")
        catalog.append({
            "name": name,
            "z_object_id": rec.get("z_object_id"),
            "origin_room": str(rec.get("location") or "unknown"),
            "origin_room_id": None,
            "semantic_role": "readable" if "readable" in runtime_tags else runtime_role,
            "physical_role": runtime_role,
            "semantic_tags": runtime_tags,
        })
    return sorted(catalog, key=lambda v: (str(v.get("semantic_role") or "object"), str(v.get("name") or "").casefold()))


# Purpose: Return (found, total) for the same human-facing object universe as the dashboard.
def _dashboard_object_progress(
    graph: dict[str, Any],
    *,
    location_catalog: list[dict[str, Any]] | None = None,
    object_catalog: list[dict[str, Any]] | None = None,
) -> tuple[int, int]:
    """Return (found, total) for the same human-facing object universe as the dashboard.

    Found includes any catalog object that has acquired a runtime logistics
    record/state (found, inventory, contained, cached, consumed, destroyed).
    Structural identity is used whenever available; runtime-only objects are
    counted by normalized parser name because they have no structural ID.

    Callers on hot paths may provide a precomputed ``object_catalog``.  The
    live one-second heartbeat uses this so status refreshes never rebuild the
    semantic/object catalog just to update the player/status overlay.
    """
    catalog = object_catalog if object_catalog is not None else _dashboard_object_catalog(
        graph, location_catalog=location_catalog
    )
    ledger = list(((graph.get("logistics") or {}).get("items") or {}).values())
    by_z = {
        str(rec.get("z_object_id") or "").strip(): rec
        for rec in ledger
        if str(rec.get("z_object_id") or "").strip()
    }
    runtime_names = {
        _normalized_object_name(str(rec.get("name") or "")).casefold()
        for rec in ledger
        if not str(rec.get("z_object_id") or "").strip()
        and _normalized_object_name(str(rec.get("name") or ""))
    }
    found = 0
    for item in catalog:
        zid = str(item.get("z_object_id") or "").strip()
        if zid:
            rec = by_z.get(zid)
            if rec is not None and str(rec.get("status") or "found").casefold() != "not_found":
                found += 1
            continue
        name = _normalized_object_name(str(item.get("name") or "")).casefold()
        if name and name in runtime_names:
            found += 1
    return found, len(catalog)


# Purpose: Cheap hot-path identity set for detecting newly discovered objects.
def _found_object_ledger_keys(graph: dict[str, Any]) -> set[str]:
    """Cheap hot-path identity set for detecting newly discovered objects.

    Unlike _dashboard_object_progress(), this does not rebuild the structural
    dashboard catalog.  It only inspects the already-maintained logistics ledger,
    so it is safe to call around every executed VM probe.
    """
    result: set[str] = set()
    for key, rec in (((graph.get("logistics") or {}).get("items") or {}).items()):
        if str(rec.get("status") or "found").casefold() == "not_found":
            continue
        zid = str(rec.get("z_object_id") or "").strip()
        if zid:
            result.add(f"z:{zid}")
            continue
        name = _normalized_object_name(str(rec.get("name") or "")).casefold()
        if name:
            result.add(f"name:{name}")
    return result

# Purpose: Return runtime object state without discarding exact room identity.
def _catalog_object_state(graph: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Return runtime object state without discarding exact room identity.

    Human-facing room titles are not unique in Interactive Fiction.  Repeated
    locations such as maze cells may all print the same short name while being
    distinct Z-machine room objects.  The logistics ledger records the exact
    ``location_room_id`` when runtime observation can prove it; presentation
    code must preserve that identifier rather than reconstructing identity from
    the printed room name.
    """
    ledger = list(((graph.get("logistics") or {}).get("items") or {}).values())
    rec = None
    zid = str(item.get("z_object_id") or "")
    if zid:
        # Structural object identity is authoritative.  Never allow a failed
        # exact-id lookup to fall through to a same-named object elsewhere;
        # repeated object names are legal just like repeated room titles.
        rec = next((v for v in ledger if str(v.get("z_object_id") or "") == zid), None)
    else:
        # Runtime-only objects have no structural id, so parser-name identity is
        # the only available key.  This fallback is intentionally unavailable
        # to structurally identified objects.
        rec = next((v for v in ledger if _name_matches(str(v.get("name") or ""), str(item.get("name") or ""))), None)
    if rec is None:
        return {
            "status": "not_found",
            "location": str(item.get("origin_room") or "not found"),
            "location_room_id": str(item.get("origin_room_id") or "") or None,
        }
    status = str(rec.get("status") or "found")
    location = str(rec.get("location") or item.get("origin_room") or "unknown")
    location_room_id = str(rec.get("location_room_id") or "").strip() or None
    if status == "contained":
        container = str(rec.get("container") or "container")
        location = f"inventory / {container}"
        location_room_id = None
    elif status == "cache":
        location = str(rec.get("location") or "cache")
    elif status in {"consumed", "destroyed"}:
        location = status
        location_room_id = None
    elif status == "inventory":
        location = "inventory"
        location_room_id = None
    return {"status": status, "location": location, "location_room_id": location_room_id}


# Purpose: Resolve the strongest known semantic role for a displayed object name.
def _object_role_for_name(graph: dict[str, Any], name: str, *, ledger_record: dict[str, Any] | None = None) -> str:
    """Resolve the strongest known semantic role for a displayed object name.

    Presentation must not invent a new identity.  Prefer the exact logistics
    ledger record when available, then a unique matching structural object.
    Runtime-only names fall back to the ledger role or generic ``object``.
    """
    if ledger_record is not None:
        role = str(ledger_record.get("semantic_role") or "").strip()
        if role and role != "room":
            return role
        zid = str(ledger_record.get("z_object_id") or "").strip()
        if zid:
            structural = next((node for node in graph.get("nodes", []) if str(node.get("id") or "") == zid), None)
            if structural is not None:
                role = str(structural.get("semantic_role") or "object")
                if role != "room":
                    return role
    normalized = _normalized_object_name(name)
    matches = [
        node for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and str(node.get("semantic_role") or "") != "room"
        and _name_matches(str(node.get("name") or ""), normalized)
    ]
    roles = {str(node.get("semantic_role") or "object") for node in matches}
    if len(roles) == 1:
        return next(iter(roles))
    return "object"


# Purpose: Handle object status color for this operation.
def _object_status_color(status: str) -> str:
    """Handle object status color for this stage of the Interactive Fiction pipeline."""
    status = str(status or "").casefold()
    if status in {"inventory", "contained"}:
        return "#1677ff"
    if status in {"found", "cache", "consumed", "destroyed"}:
        return "#16a34a"
    return "#707070"


# Purpose: Return stable human-facing room contents for map labels.
def _map_room_object_names(graph: dict[str, Any], room_name: str, room_id: str = "") -> list[str]:
    """Return stable human-facing room contents for map labels.

    Runtime logistics alone is insufficient for the map: fixed puzzle actors and
    fixtures never become portable inventory records, so they used to vanish
    from room labels even though they were present in the canonical structure.
    Merge runtime-resident items with direct structural children of the room.

    Structural roles are intentionally broad but bounded.  Characters/creatures,
    portals, containers, devices, edibles and fixtures are all gameplay-visible
    things worth exposing on the diagnostic map.  Generic compiler/object
    scaffolding remains excluded by the role/name filters and by requiring the
    object to be a direct child of the resolved room.
    """
    wanted_room = _normalized_object_name(room_name)
    if not wanted_room:
        return []

    ranked: list[tuple[int, str]] = []
    seen: set[str] = set()

    # A logical movable object may have both a canonical structural origin and
    # a runtime logistics record.  Runtime ownership is authoritative once we
    # have observed the object: it must render in exactly one place (its
    # current/last-known room), or in no room while carried/contained.  Keep a
    # name-index for the structural pass below so the canonical origin cannot
    # create a ghost copy after the object has moved.
    runtime_by_z: dict[str, dict[str, Any]] = {}
    runtime_name_only: dict[str, dict[str, Any]] = {}
    for rec in ((graph.get("logistics") or {}).get("items") or {}).values():
        name = _normalized_object_name(str(rec.get("name") or ""))
        key = name.casefold()
        zid = str(rec.get("z_object_id") or "").strip()
        if not name or not key:
            continue
        if zid:
            runtime_by_z[zid] = rec
            continue
        previous = runtime_name_only.get(key)
        # Runtime-only objects have no structural identity; parser name is the
        # only available key for them.
        if previous is None or (str(rec.get("location") or "") and not str(previous.get("location") or "")):
            runtime_name_only[key] = rec

    runtime_records = list(runtime_by_z.values()) + list(runtime_name_only.values())
    for rec in runtime_records:
        name = _normalized_object_name(str(rec.get("name") or ""))
        key = name.casefold()
        status = str(rec.get("status") or "").casefold()
        location = _normalized_object_name(str(rec.get("location") or ""))
        location_room_id = str(rec.get("location_room_id") or "").strip()
        if status not in {"found", "cache"}:
            continue
        if room_id and location_room_id:
            if location_room_id != str(room_id):
                continue
        elif location != wanted_room:
            continue
        elif room_id and not location_room_id:
            # Legacy name-only runtime evidence is ambiguous when several
            # structural rooms share the title. Do not smear it across them.
            same_title = [
                n for n in graph.get("nodes", [])
                if n.get("type") == "object" and n.get("semantic_role") == "room"
                and _normalized_object_name(str(n.get("matched_room_name") or n.get("name") or "")) == wanted_room
            ]
            if len(same_title) > 1:
                continue
        name = _normalized_object_name(str(rec.get("name") or ""))
        if not name or key in seen:
            continue
        seen.add(key)
        ranked.append((0, name))

    # Some puzzle fixtures are compiled as an ordinary ``object`` rather than
    # scenery/device/supporter. Do not globally expose every structural object
    # (that would surface compiler scaffolding). Instead, if the interpreter
    # actually exposed a noun in an exact runtime snapshot for this exact
    # structural room, allow the matching direct structural child to appear.
    # This keeps things such as vending machines visible without name-based
    # placement or cross-maze replication.
    observed_structural_ids: set[str] = set()
    if room_id:
        observed_names: list[str] = []
        for observation_rec in (((graph.get("logistics") or {}).get("state_object_observations") or {}).values()):
            if str(observation_rec.get("structural_room_id") or "").strip() != str(room_id):
                continue
            for observed_name in _presentation_room_visible_names(observation_rec):
                normalized = _normalized_object_name(str(observed_name or ""))
                if normalized and all(not _name_matches(normalized, prior) for prior in observed_names):
                    observed_names.append(normalized)
        if observed_names:
            for candidate in graph.get("nodes", []):
                if candidate.get("type") != "object" or candidate.get("semantic_role") == "room":
                    continue
                candidate_room = _structural_room_ancestor(graph, candidate)
                if str((candidate_room or {}).get("id") or "").strip() != str(room_id):
                    continue
                candidate_name = _normalized_object_name(str(candidate.get("name") or ""))
                if candidate_name and any(_name_matches(candidate_name, observed) for observed in observed_names):
                    candidate_id = str(candidate.get("id") or "").strip()
                    if candidate_id:
                        observed_structural_ids.add(candidate_id)

    role_priority = {
        "character": 1, "creature": 1,
        "portal": 2,
        "container": 3, "device": 3, "edible": 3,
        "fixture": 4,
        "object": 5,
    }
    ignored_names = {"class", "object", "routine", "string", "compass", "selfclass", "room"}
    for node in graph.get("nodes", []):
        if node.get("type") != "object":
            continue
        if _is_compiler_direction_object(node):
            continue
        role = str(node.get("semantic_role") or "object").casefold()
        if role not in role_priority:
            continue
        if role == "object" and str(node.get("id") or "").strip() not in observed_structural_ids:
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name or name.startswith("(") or name.casefold() in ignored_names:
            continue
        room = _structural_room_ancestor(graph, node)
        structural_room_id = str((room or {}).get("id") or "").strip()
        structural_room = _normalized_object_name(str((room or {}).get("matched_room_name") or (room or {}).get("name") or ""))
        if room_id:
            if structural_room_id != str(room_id):
                continue
        elif structural_room != wanted_room:
            continue
        key = name.casefold()
        if key in seen:
            continue

        # Repeated printed room titles (most visibly the CCA Maze rooms) are
        # never sufficient evidence for displaying structural contents.  The
        # static object tree can contain title-equivalent room/object ancestry
        # that is useful to traversal but visually misleading.  In such rooms,
        # render an object only after runtime has placed that exact structural
        # object in this exact structural room ID.  This is presentation-only;
        # traversal, puzzle solving, acquisition, and the canonical graph are
        # unchanged.
        if room_id:
            same_title_room_ids = {
                str(n.get("id") or "").strip()
                for n in graph.get("nodes", [])
                if n.get("type") == "object"
                and n.get("semantic_role") == "room"
                and _normalized_object_name(
                    str(n.get("matched_room_name") or n.get("name") or "")
                ) == wanted_room
            }
            same_title_room_ids.discard("")
            if len(same_title_room_ids) > 1:
                node_zid_for_repeat = str(node.get("id") or "").strip()
                repeat_runtime = runtime_by_z.get(node_zid_for_repeat) if node_zid_for_repeat else None
                if not repeat_runtime:
                    continue
                repeat_status = str(repeat_runtime.get("status") or "").casefold()
                repeat_room_id = str(repeat_runtime.get("location_room_id") or "").strip()
                if repeat_status not in {"found", "cache"} or repeat_room_id != str(room_id):
                    continue

        node_zid = str(node.get("id") or "").strip()
        runtime_rec = runtime_by_z.get(node_zid) if node_zid else None
        if runtime_rec is None and not node_zid:
            runtime_rec = runtime_name_only.get(key)
        if runtime_rec is not None:
            runtime_status = str(runtime_rec.get("status") or "").casefold()
            runtime_location = _normalized_object_name(str(runtime_rec.get("location") or ""))
            # Once runtime has observed this logical object, its structural
            # origin is only a fallback when runtime has no ownership/location
            # information at all.  If it moved elsewhere, is currently carried
            # or contained, was consumed/destroyed, or otherwise has a concrete
            # runtime status, suppress the canonical-origin label here.
            if runtime_status in {"inventory", "contained", "consumed", "destroyed"}:
                continue
            if runtime_location and runtime_location != wanted_room:
                continue
            if runtime_status in {"found", "cache"} and runtime_location == wanted_room:
                # It would already have been emitted by the authoritative
                # runtime pass above.  Be defensive if an alias slipped past.
                continue

        seen.add(key)
        ranked.append((role_priority[role], name))

    ranked.sort(key=lambda pair: (pair[0], pair[1].casefold()))
    return [name for _, name in ranked]


# Purpose: Route generated presentation artifacts into type-specific folders.
def _typed_media_path(output_base: Path, suffix: str) -> Path:
    """Route generated presentation artifacts into type-specific folders.

    Canonical/session JSON remains at the story root because it is machine state,
    not presentation media.  Presentation output is intentionally limited to the graph SVG plus
    HTML/JS/CSS and the live glTF. Traversal frame media preserves its TraversalFrames/ subfolder
    beneath the SVG directory.
    """
    suffix = suffix if suffix.startswith(".") else f".{suffix}"
    # All human-facing stage artifacts live together in SVG/.  This removes
    # the old HTML/ split and keeps ifplayer.html/ifplayer.js and
    # current_gltf.gltf literally beside the graph/property SVGs they present.
    folder = {".svg": "SVG", ".html": "SVG", ".js": "SVG", ".css": "SVG", ".gltf": "SVG"}.get(suffix.casefold())
    if not folder:
        return output_base.with_suffix(suffix)
    parent = output_base.parent
    if parent.name == "TraversalFrames":
        root = parent.parent
        rel = Path("TraversalFrames") / output_base.name
    else:
        root = parent
        rel = Path(output_base.name)
    target = root / folder / rel
    return target.with_suffix(suffix)
