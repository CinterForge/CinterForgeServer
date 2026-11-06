# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Handles engine-side object discovery, object action candidates, inventory-aware interactions, and object evidence.
# It bridges raw VM observations with the reusable object/world semantics imported by the engine prelude.
# Object handling here supports exploration and puzzle solving but does not replace higher-level causal reasoning.
# =============================================================================

"""Interpret Interactive Fiction objects, inventories, capabilities, and object-centered actions used by exploration and puzzle solving.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Resolve a runtime/cache room label to a unique static canonical room id.
def _static_room_id_for_name(graph: dict[str, Any], room_name: str) -> str:
    """Resolve a runtime/cache room label to a unique static canonical room id."""
    normalized = re.sub(r"\s+", " ", str(room_name or "")).casefold().strip()
    matches = [
        str(node.get("id") or "")
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and node.get("semantic_role") == "room"
        and re.sub(r"\s+", " ", str(node.get("name") or "")).casefold().strip() == normalized
    ]
    return matches[0] if len(matches) == 1 else ""

# Purpose: Generate a small evidence-driven object plan for a blocked canonical exit.
def _object_smart_actions(
    graph: dict[str, Any],
    probe: dict[str, Any],
    edge: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Generate a small evidence-driven object plan for a blocked canonical exit.

    This is intentionally *not* a verb x noun sweep.  It uses the blocking
    response, visible objects, inventory, object roles/attributes, and the
    destination/portal metadata to choose a bounded set of plausible actions.
    Failed-action memory later suppresses repeats until meaningful state changes.
    """
    runtime = _edge_runtime_record(graph, edge)
    status = str(runtime.get("status") or "untried")
    response = str(runtime.get("last_response") or "")
    if status in {"untried", "verified"}:
        return [], []

    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get("id") or "")
    destination = next(
        (n for n in graph.get("nodes", []) if str(n.get("id") or "") == str(edge.get("to") or "")),
        None,
    )
    destination_name = _normalized_object_name(str((destination or {}).get("name") or ""))
    evidence_text = " ".join((
        response.casefold(),
        str(probe.get("observation") or "").casefold(),
        destination_name.casefold(),
    ))

    visible_nodes = _visible_structural_objects(graph, probe)
    inventory_names = _available_object_names(graph, probe)
    portable_nodes = _portable_structural_objects(graph)
    portable_by_name = {
        _normalized_object_name(str(node.get("name") or "")): node
        for node in portable_nodes
        if _normalized_object_name(str(node.get("name") or ""))
    }

    # Candidate objects are things carried now plus portable things visibly in
    # the boundary room.  This keeps prerequisite work local and bounded.
    candidates: list[tuple[int, str, dict[str, Any] | None, str]] = []
    seen_names: set[str] = set()

    # Purpose: Score candidate.
    def score_candidate(name: str, node: dict[str, Any] | None, origin: str) -> int:
        """Score candidate for solver ranking."""
        name_l = name.casefold()
        role = str((node or {}).get("semantic_role") or "object")
        attrs = {str(v).casefold() for v in (node or {}).get("attributes", [])}
        score = 0

        # Strongest signal: the game literally mentioned the object.
        tokens = [t for t in re.findall(r"[a-z][a-z0-9'-]*", name_l) if len(t) >= 3]
        score += sum(90 for token in tokens if token in evidence_text)
        if origin == "inventory":
            score += 20

        # Role/lexical affordances. These are generic IF concepts, not
        # story-specific solution knowledge.
        if role in {"device"}:
            score += 18
        if role in {"edible"}:
            score += 12
        if role == "container":
            score += 8
        if {"key", "keys"} & set(tokens) or "key" in name_l:
            score += 40 if any(w in evidence_text for w in LOCK_EVIDENCE_TERMS) else 10
        if any(w in name_l for w in LIQUID_TOOL_TERMS):
            score += 35 if any(w in evidence_text for w in LIQUID_PROBLEM_TERMS) else 10
        if any(w in name_l for w in FOOD_ITEM_TERMS):
            score += 35 if any(w in evidence_text for w in HUNGRY_CREATURE_TERMS) else 8
        if any(w in name_l for w in WEAPON_TOOL_TERMS):
            score += 30 if any(w in evidence_text for w in HOSTILE_CREATURE_TERMS) else 8
        if any(w in name_l for w in BIRD_CREATURE_TERMS):
            score += 30 if any(w in evidence_text for w in SNAKE_BLOCKER_TERMS) else 6
        if any(w in name_l for w in MAGIC_TOOL_TERMS):
            score += 24
        if "moved" in attrs:
            score += 4
        return score

    for inv in inventory_names:
        name = _normalized_object_name(inv)
        if not name or name in seen_names:
            continue
        node = portable_by_name.get(name)
        candidates.append((score_candidate(name, node, "inventory"), name, node, "inventory"))
        seen_names.add(name)

    portable_ids = {str(node.get("id") or "") for node in portable_nodes}
    for node in visible_nodes:
        if str(node.get("id") or "") not in portable_ids:
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name or name in seen_names:
            continue
        candidates.append((score_candidate(name, node, "room"), name, node, "room"))
        seen_names.add(name)

    # Cached/found objects are still available tools.  The object ledger is our
    # long-term memory: do not forget a useful key/bird/food/tool merely because
    # we intentionally stashed it elsewhere to manage carrying capacity.
    logistics = _ensure_logistics(graph, probe)
    ledger_location: dict[str, str] = {}
    contained_in: dict[str, str] = {}
    for rec in logistics.get("items", {}).values():
        status = str(rec.get("status") or "")
        if status not in {"cache", "found", "contained"}:
            continue
        name = _normalized_object_name(str(rec.get("name") or ""))
        location = str(rec.get("location") or "").strip()
        if not name or name in seen_names:
            continue
        node = portable_by_name.get(name)
        if status == "contained":
            container_name = _normalized_object_name(str(rec.get("container") or ""))
            if not container_name:
                continue
            origin = "contained"
            contained_in[name] = container_name
            # A contained object travels with its container. The location may
            # be inventory or a cache room.
            ledger_location[name] = location or "inventory"
        else:
            if not location:
                continue
            origin = "cache" if status == "cache" else "known_room"
            ledger_location[name] = location
        candidates.append((score_candidate(name, node, origin), name, node, origin))
        seen_names.add(name)

    candidates.sort(key=lambda item: (-item[0], item[1]))
    # Keep only a few most promising objects; a zero-score object is still worth
    # one generic USE/SHOW attempt in a genuine blocked boundary.
    candidates = candidates[:6]

    # Potential obstacle/recipient nouns come from visible structural objects
    # explicitly mentioned in the blocking response, plus a portal if known.
    target_names: list[str] = []
    for node in visible_nodes:
        role = str(node.get("semantic_role") or "")
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name or role == "room":
            continue
        tokens = [t for t in re.findall(r"[a-z][a-z0-9'-]*", name) if len(t) >= 3]
        if any(token in response.casefold() for token in tokens) or (
            role in {"character", "creature"} and any(token in str(probe.get("observation") or "").casefold() for token in tokens)
        ):
            target_names.append(name)

    objects_by_id = {str(n.get("id") or ""): n for n in graph.get("nodes", []) if n.get("type") == "object"}
    portal = objects_by_id.get(str(edge.get("via_portal") or ""))
    portal_name = _normalized_object_name(str((portal or {}).get("name") or ""))
    if portal_name and portal_name not in target_names:
        target_names.insert(0, portal_name)

    actions: list[str] = []
    plans: list[dict[str, Any]] = []

    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if command and command not in actions:
            actions.append(command)

    for score, name, node, origin in candidates:
        role = str((node or {}).get("semantic_role") or "object")
        name_l = name.casefold()

        # A useful remembered object may live in a cache/previous room.  Route
        # there only through runtime-proven navigation. Once there, TAKE it;
        # after that state change the same destination planner will route back
        # to this blocked boundary and continue the interaction.
        if origin in {"cache", "known_room", "contained"}:
            location = ledger_location.get(name, "")
            package = contained_in.get(name, "") if origin == "contained" else ""
            if origin == "contained" and location == "inventory":
                # The object is already available inside a carried package;
                # keep going and generate FREE/RELEASE/DROP/SHOW interactions.
                pass
            else:
                target_room_id = _static_room_id_for_name(graph, location)
                if target_room_id and target_room_id != room_id:
                    retrieval_path = _proven_room_path_actions(graph, room_id, target_room_id)
                    if retrieval_path:
                        add(retrieval_path[0])
                        plans.append({
                            "kind": "retrieve_object_package" if package else "retrieve_object_prerequisite",
                            "boundary_room": room_id,
                            "object": name,
                            "container": package or None,
                            "object_location": location,
                            "object_room_id": target_room_id,
                            "score": score,
                            "route": retrieval_path,
                        })
                        continue
                elif target_room_id == room_id:
                    add(f"take {package or name}")
                    if package:
                        # Once the package is carried, the contained object
                        # becomes available without separately taking it.
                        continue

        # If it is here but not carried, acquiring it is usually the first
        # sensible prerequisite experiment.
        if origin == "room":
            add(f"take {name}")

        # Every promising object gets a loose USE/DROP test.  Known-good
        # loaded-container forms are tested separately below.
        add(f"use {name}")
        add(f"drop {name}")

        # Keys and lock-like obstacles.
        if "key" in name_l:
            for target in target_names[:2]:
                add(f"unlock {target} with {name}")
                add(f"open {target} with {name}")

        # Liquids/containers: POUR/FILL are world-state changers, not just
        # inventory operations.
        if any(w in name_l for w in LIQUID_TOOL_TERMS) or role == "container":
            for target in target_names[:2]:
                add(f"pour {name} on {target}")
                add(f"use {name} on {target}")
            if role == "container":
                add(f"fill {name}")

        # Food is more useful as an interaction before being consumed.
        if role == "edible" or any(w in name_l for w in FOOD_ITEM_TERMS):
            for target in target_names[:2]:
                add(f"give {name} to {target}")
                add(f"throw {name} to {target}")
                add(f"use {name} on {target}")

        # Weapons/tools and generic carried puzzle objects.
        if any(w in name_l for w in ("axe", "sword", "knife", "weapon", "trident", "rod", "wand", "staff")):
            for target in target_names[:2]:
                add(f"use {name} on {target}")
                add(f"show {name} to {target}")
                add(f"throw {name} at {target}")
            if any(w in name_l for w in ("rod", "wand", "staff")):
                add(f"wave {name}")

        # Animals/creatures as puzzle objects often need release/show/drop
        # rather than random PUSH/PULL experimentation.
        if any(w in name_l for w in BIRD_CREATURE_TERMS):
            for target in target_names[:2]:
                add(f"show {name} to {target}")
                add(f"give {name} to {target}")
            add(f"free {name}")
            add(f"release {name}")
            add(f"drop {name}")

        # Bounded generic affordances for otherwise-promising items.
        if score > 0:
            for target in target_names[:1]:
                add(f"use {name} on {target}")
                add(f"show {name} to {target}")
            if role == "device":
                add(f"turn {name}")
                add(f"switch {name}")

        plans.append({
            "kind": "object_prerequisite_candidate",
            "boundary_room": room_id,
            "object": name,
            "origin": origin,
            "score": score,
            "role": role,
            "blocking_response": response[:500],
            "targets": target_names[:4],
        })

    pending_pkg = _pending_package_room_test_actions(graph, probe)
    for command in pending_pkg:
        add(command)
    if pending_pkg:
        plans.append({"kind": "continue_loaded_container_room_test"})

    package_actions, package_plans = _package_room_test_prepare_actions(
        graph, probe, [name for _, name, _, _ in candidates]
    )
    for command in package_actions:
        add(command)
    plans.extend(package_plans)

    # Keep this bounded. Failed-action memory suppresses inert loose/package
    # experiments until relevant state changes.
    return actions[:44], plans[:20]

# Purpose: Drive traversal from the canonical found/unfound boundary.
def _constraint_directed_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Drive traversal from the canonical found/unfound boundary.

    The canonical graph chooses the *goal*: every structural edge leaving a
    found room is owed a runtime verification, with edges into unfound rooms
    first.  Runtime traversal supplies the mechanics and prerequisites.  When
    the current room is not itself on the boundary, route only through already
    found rooms to the nearest boundary source.
    """
    room = _static_room_for_probe(graph, probe)
    if not room:
        return [], []
    room_id = str(room.get("id") or "")
    objects_by_id = {str(n.get("id") or ""): n for n in graph.get("nodes", []) if n.get("type") == "object"}
    observed = _observed_static_room_ids(graph)
    inventory_phrases = [_normalized_object_name(x) for x in _inventory_object_phrases(str(probe.get("inventory_text") or ""))]
    observation = str(probe.get("observation") or "").casefold()
    plans: list[dict[str, Any]] = []
    actions: list[str] = []

    darkness_actions, darkness_plans = _darkness_recovery_actions(graph, probe)
    if darkness_actions:
        return darkness_actions, darkness_plans

    # Hybrid traversal normally leaves canonical destination planning dormant in
    # FAST mode.  One exception is an unresolved structural dynamic exit in the
    # *current exact room ID*.  That edge is explicit map debt and must be worked
    # before an already-proven retreat can carry Agatha away from it.  This is not
    # a game/room special case: it applies to any mapped runtime-resolved exit.
    destination_planner_enabled = bool(
        graph.setdefault("analysis", {}).get("destination_planner_active", False)
    )

    # Purpose: Add the requested value.
    def add(action: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        action = re.sub(r"\s+", " ", str(action or "")).strip()
        if action and action not in actions:
            actions.append(action)

    # Purpose: Add edge actions.
    def add_edge_actions(edge: dict[str, Any]) -> None:
        """Handle add edge actions for this stage of the Interactive Fiction pipeline."""
        direction = str(edge.get("action") or "").casefold().strip()
        if direction not in DIRECTIONS:
            return
        dynamic_unresolved = edge.get("type") == "structural_dynamic_exit" and not edge.get("resolved")
        destination_unfound = dynamic_unresolved or str(edge.get("to") or "") not in observed
        plan: dict[str, Any] = {
            "kind": "canonical_dynamic_exit" if dynamic_unresolved else ("canonical_boundary_exit" if destination_unfound else "canonical_unverified_exit"),
            "from": room_id,
            "to": None if dynamic_unresolved else str(edge.get("to") or ""),
            "direction": direction,
            "runtime_status": _structural_exit_status(graph, edge),
        }
        if dynamic_unresolved:
            plan["routine_address"] = edge.get("routine_address")
            plan["property_number"] = edge.get("property_number")
        portal = objects_by_id.get(str(edge.get("via_portal") or ""))
        if not portal:
            visible_portals = [
                obj for obj in _visible_structural_objects(graph, probe)
                if str(obj.get("semantic_role") or "").casefold() in {"portal", "portal_candidate"}
            ]
            if len(visible_portals) == 1:
                portal = visible_portals[0]
                plan["portal_inferred_from_room"] = True
        if portal:
            portal_name = _normalized_object_name(str(portal.get("name") or ""))
            attrs = set(portal.get("attributes") or [])
            key_name = _normalized_object_name(str(portal.get("key_name") or ""))
            plan.update({"portal": portal_name, "portal_attributes": sorted(attrs), "key": key_name or None})
            have_key = bool(key_name and any(
                key_name == item or key_name.endswith(" " + item) or item.endswith(" " + key_name)
                for item in inventory_phrases
            ))
            if ("locked" in observation or "locked" in attrs or "lockable" in attrs) and key_name:
                if have_key:
                    add(f"unlock {portal_name} with {key_name}")
                else:
                    key_num = int(portal.get("key_object_number") or 0)
                    key_room = _structural_parent_room(graph, key_num) if key_num else None
                    if key_room:
                        plan["key_room"] = str(key_room.get("id") or "")
                        if str(key_room.get("id") or "") == room_id:
                            add(f"take {key_name}")
                        else:
                            key_path = _proven_room_path_actions(graph, room_id, str(key_room.get("id") or ""))
                            plan["key_path"] = key_path
                            if key_path:
                                add(key_path[0])
            if not key_name and ("locked" in observation or "locked" in attrs or "lockable" in attrs):
                key_like_inventory = [
                    item for item in inventory_phrases
                    if re.search(r"\b(key|keys|keyring|key-ring)\b", item)
                ]
                for carried_key in key_like_inventory[:3]:
                    add(f"unlock {portal_name} with {carried_key}")
                add(f"unlock {portal_name}")
            if "open" not in observation or "closed" in observation or "shut" in observation:
                add(f"open {portal_name}")
        # The canonical destination name is useful parser evidence, especially
        # for games that expose a passage as ENTER <place> rather than accepting
        # the bare compass direction.  Generate a small, targeted family from
        # the destination room name instead of returning to broad verb \u00d7 noun
        # probing.  This only runs in PATHFINDER mode.
        destination_node = objects_by_id.get(str(edge.get("to") or ""))
        destination_name = _normalized_object_name(str((destination_node or {}).get("name") or ""))
        destination_phrase = re.sub(r"^(?:in|inside|at|on|outside|near|by|the)\s+", "", destination_name).strip()
        destination_words = [word for word in re.findall(r"[a-z0-9']+", destination_phrase) if word]
        destination_head = destination_words[-1] if destination_words else ""

        # First encounter: try the obvious traversal forms. After a real
        # blocked attempt, work likely object prerequisites *before* hammering
        # the same direction again.
        runtime_rec = _edge_runtime_record(graph, edge)
        runtime_status = str(runtime_rec.get("status") or "untried")
        if runtime_status not in {"untried", "verified"}:
            smart_actions, smart_plans = _object_smart_actions(graph, probe, edge)
            for smart_action in smart_actions:
                add(smart_action)
            plans.extend(smart_plans)

        add(direction)
        add("enter")
        add("go in")
        if destination_phrase:
            add(f"enter {destination_phrase}")
            add(f"go into {destination_phrase}")
            add(f"go in {destination_phrase}")
            add(f"examine {destination_phrase}")
        if destination_head:
            add(f"enter {destination_head}")
            if direction in {"north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest"}:
                add(f"enter {direction} {destination_head}")
                add(f"go into {direction} {destination_head}")

        # Direction modifiers are second attempts at the *same* canonical edge.
        add(f"crawl {direction}")
        add(f"climb {direction}")
        plans.append(plan)

    # A dynamic exit has no static destination until runtime resolves it, so it
    # cannot participate in the normal found/unfound-region ranking.  Service
    # unverified dynamic exits locally, by structural room ID, before routing to
    # any other destination.  Once runtime verifies/resolves the edge it drops
    # out naturally and ordinary navigation resumes.
    local_dynamic_exits = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") == "structural_dynamic_exit"
        and str(edge.get("from") or "") == room_id
        and str(edge.get("action") or "").casefold().strip() in DIRECTIONS
        and not edge.get("resolved")
        and _structural_exit_status(graph, edge) not in {"verified", "runtime_unconfirmed"}
    ]
    local_dynamic_exits.sort(key=lambda edge: (
        0 if _structural_exit_status(graph, edge) == "untried" else 1,
        str(edge.get("action") or ""),
    ))
    if local_dynamic_exits:
        for edge in local_dynamic_exits:
            add_edge_actions(edge)
        if actions:
            plans.append({
                "kind": "local_dynamic_exit_priority",
                "room_id": room_id,
                "edge_count": len(local_dynamic_exits),
            })
            return actions, plans

    if not destination_planner_enabled:
        return [], []

    # 0. A legitimate red/priority room is a committed gameplay destination.
    # Route through already-proven transit rooms without allowing local churn or
    # reverse exits to steal the turn.  For CCA this means Below the Grate ->
    # WEST -> Cobble Crawl -> WEST -> Debris Room when the critical work is
    # downstream; the rule itself is entirely generic.
    priority_destination = _choose_priority_room_destination(graph, room_id, observed)
    if priority_destination:
        plans.append({"kind": "priority_room_destination", **priority_destination})
        priority_route = list(priority_destination.get("route") or [])
        if priority_route:
            add(priority_route[0])
            return actions, plans

    # 1. Pick a canonical destination region first.  The planner explicitly
    # works the purple/gray boundary that unlocks the largest useful chunk of
    # unseen topology instead of simply wandering to the nearest untried edge.
    destination = _choose_canonical_exploration_destination(graph, room_id, observed)
    destination_edge: dict[str, Any] | None = None
    if destination:
        destination_key = str(destination.get("edge_key") or "")
        for edge in graph.get("edges", []):
            if edge.get("type") == "structural_exit" and _structural_exit_key(edge) == destination_key:
                destination_edge = edge
                break
        plans.append({
            "kind": "canonical_exploration_destination",
            **destination,
        })
        route = list(destination.get("route") or [])
        if route:
            # We know how to get to the boundary room. Do that first.
            add(route[0])
            return actions, plans
        if destination_edge is not None and str(destination.get("boundary_source_room") or "") == room_id:
            # We are at the chosen search site. Work this exit and its local
            # prerequisites before considering unrelated exits elsewhere.
            add_edge_actions(destination_edge)

    # 2. Exhaust every other unverified canonical exit from this room. Unfound
    # destinations outrank found destinations; untried outranks blocked.
    outgoing = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") in {"structural_exit", "structural_dynamic_exit"}
        and str(edge.get("from") or "") == room_id
        and str(edge.get("action") or "").casefold().strip() in DIRECTIONS
        and not (edge.get("type") == "structural_dynamic_exit" and edge.get("resolved"))
        and _structural_exit_status(graph, edge) != "verified"
    ]
    outgoing.sort(key=lambda edge: (
        0 if edge.get("type") == "structural_dynamic_exit" or str(edge.get("to") or "") not in observed else 1,
        0 if _structural_exit_status(graph, edge) == "untried" else 1,
        str(edge.get("action") or ""),
    ))
    for edge in outgoing:
        if destination_edge is not None and _structural_exit_key(edge) == _structural_exit_key(destination_edge):
            continue
        add_edge_actions(edge)

    # 3. If this room is locally exhausted, look globally at the canonical
    # found/unfound boundary and route to the nearest found room that touches
    # an unfound node.  The route itself may contain found rooms only.
    if not actions:
        candidates: list[tuple[int, str, dict[str, Any], list[str]]] = []
        for edge in _canonical_boundary_edges(graph, observed):
            src = str(edge.get("from") or "")
            path = _proven_room_path_actions(graph, room_id, src)
            if src == room_id:
                path = []
            if src != room_id and not path:
                continue
            candidates.append((len(path), src, edge, path))
        candidates.sort(key=lambda item: (item[0], item[1], str(item[2].get("action") or "")))
        if candidates:
            _, target_source, target_edge, path = candidates[0]
            if path:
                add(path[0])
            plans.append({
                "kind": "route_to_canonical_boundary",
                "target_source_room": target_source,
                "target_unfound_room": None if target_edge.get("type") == "structural_dynamic_exit" else str(target_edge.get("to") or ""),
                "target_dynamic_routine": target_edge.get("routine_address") if target_edge.get("type") == "structural_dynamic_exit" else None,
                "target_direction": str(target_edge.get("action") or ""),
                "path_through_found_rooms": path,
            })

    graph.setdefault("analysis", {})["canonical_boundary_count"] = len(_canonical_boundary_edges(graph, observed))
    graph["analysis"]["canonical_boundary_plans"] = plans[:32]
    return actions, plans

# Purpose: Whether a discovered state should be explored before the ordinary BFS frontier.
def _priority_state_action(action: str, probe: dict[str, Any], source: dict[str, Any]) -> bool:
    """Whether a discovered state should be explored before the ordinary BFS frontier."""
    head = str(action or "").split(" ", 1)[0].casefold()
    if _room_label(str(probe.get("observation") or "")) != _room_label(str(source.get("observation") or "")):
        return True
    return head in PRIORITY_STATE_ACTION_VERBS


# Purpose: Handle looks structural fixture name for this operation.
def _looks_structural_fixture_name(name: str) -> bool:
    """Handle looks structural fixture name for this stage of the Interactive Fiction pipeline."""
    return bool(re.search(
        STRUCTURAL_FIXTURE_NAME_PATTERN,
        str(name or "").casefold(),
    ))


# Purpose: Conservative static candidates for portable objects.
def _portable_structural_objects(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Conservative static candidates for portable objects.

    Visibility alone is not portability.  In particular, classic Inform
    binaries often expose architectural nouns as child objects with an
    ``open`` attribute, which previously polluted the inventory/object ledger.
    """
    excluded = {"room", "portal", "portal_candidate", "fixture", "character", "plant", "liquid", "supporter"}
    result = []
    for node in graph.get("nodes", []):
        if node.get("type") != "object":
            continue
        if _is_compiler_direction_object(node):
            continue
        role = str(node.get("semantic_role") or "object")
        if role in excluded:
            continue
        name = str(node.get("name") or "").strip()
        attrs = {str(v).casefold() for v in node.get("attributes", [])}
        if not name or _looks_structural_fixture_name(name) or attrs == {"open"} or "absent" in attrs:
            continue
        if role in {"container", "edible", "device"} or "moved" in attrs or not attrs:
            result.append(node)
    return result


# Purpose: Ensure logistics.
def _ensure_logistics(graph: dict[str, Any], probe: dict[str, Any] | None = None) -> dict[str, Any]:
    """Handle ensure logistics for this stage of the Interactive Fiction pipeline."""
    logistics = graph.setdefault("logistics", {
        "schema": "cinterforge.if.logistics.v9",
        "caches": [],
        "active_cache_id": None,
        "capacity_blocked": False,
        "items": {},
        "successful_command_count": 0,
    })
    # Upgrade v1 data in-place so old checkpoints remain readable.
    logistics["schema"] = "cinterforge.if.logistics.v9"
    logistics.setdefault("caches", [])
    logistics.setdefault("active_cache_id", None)
    logistics.setdefault("capacity_blocked", False)
    logistics.setdefault("items", {})
    logistics.setdefault("successful_command_count", 0)
    logistics.setdefault("containment_tests", {})
    logistics.setdefault("successful_containment_combinations", [])
    logistics.setdefault("container_configurations", {})
    logistics.setdefault("pending_containment_restore", None)
    logistics.setdefault("pending_package_room_test", None)
    logistics.setdefault("package_room_tests", {})
    logistics.setdefault("pending_room_object_test", None)
    logistics.setdefault("room_object_tests", {})
    # Acquisition evidence is state-local.  The semantic room graph is a
    # historical projection and must never imply that an object is visible in
    # every VM state that happens to share the same room label.
    logistics.setdefault("state_object_observations", {})
    # Parser alias learning is global because it describes accepted vocabulary,
    # not world state.  Rejected verbose descriptions are retired once the
    # interpreter tells us the noun phrase it actually understood.
    logistics.setdefault("acquisition_aliases", {})
    logistics.setdefault("retired_acquisition_aliases", {})
    # Generic dependency-directed traversal.  Blockers are learned from the
    # interpreter's own refusal text and remain story-agnostic.  They survive
    # checkpoints so later states can deliberately construct prerequisite
    # inventory/container configurations instead of returning to blind churn.
    logistics.setdefault("dependency_blockers", {})
    logistics.setdefault("dependency_progress", [])
    # Stateful puzzle chains may expose a new portable object as an
    # intermediate result (for example a machine dispensing a resource).
    # Keep that result as an acquisition obligation until it is actually
    # carried; ordinary geography must not make the solver walk away first.
    logistics.setdefault("pending_result_acquisitions", {})
    # Readable/explicit actor instructions are durable semantic evidence.  They
    # are intentionally stored independently from any particular blocked exit so
    # a clue can be read before or after the crawler first encounters the gate.
    logistics.setdefault("actor_clues", {})
    old_stash = logistics.pop("stash_room", None)
    old_stash_id = logistics.pop("stash_room_id", None)
    if old_stash and not logistics["caches"]:
        logistics["caches"].append({"cache_id": "cache_1", "room": old_stash, "room_id": old_stash_id or _semantic_room_id(old_stash), "status": "active", "created_reason": "upgraded_single_stash"})
        logistics["active_cache_id"] = "cache_1"
    if probe and not logistics["caches"]:
        room = _room_label(str(probe.get("observation") or ""))
        if room and room.casefold() not in {"darkness", "unknown location"}:
            logistics["caches"].append({"cache_id": "cache_1", "room": room, "room_id": _semantic_room_id(room), "status": "active", "created_reason": "initial_safe_room"})
            logistics["active_cache_id"] = "cache_1"
    return logistics


# Purpose: Handle inventory names for this operation.
def _inventory_names(probe: dict[str, Any]) -> list[str]:
    """Handle inventory names for this stage of the Interactive Fiction pipeline."""
    return [_normalized_object_name(v) for v in _inventory_object_phrases(str(probe.get("inventory_text") or "")) if _normalized_object_name(v)]


# Purpose: Handle name matches for this operation.
def _name_matches(a: str, b: str) -> bool:
    """Handle name matches for this stage of the Interactive Fiction pipeline."""
    a = _normalized_object_name(a); b = _normalized_object_name(b)
    return bool(a and b and (a == b or a.endswith(" " + b) or b.endswith(" " + a)))


# Purpose: Build the diagnostic Inventory column for a multi-state crawl.
def _known_inventory_display_items(graph: dict[str, Any], current_inventory_names: list[str]) -> list[dict[str, str]]:
    """Build the diagnostic Inventory column for a multi-state crawl.

    The setup crawler is a search over many restorable VM states, so there is
    no single global carried inventory. The live/current snapshot is still
    identified exactly, but the diagnostic Inventory column should also expose
    objects that are proven carried in another saved state because those are
    available capabilities the scheduler can deliberately route back to.

    Historical transcript fragments are not accepted. Every non-current row
    must map to a real structural non-room object and carry explicit acquisition
    or inventory evidence. This is the invariant that keeps ``road``, ``small``,
    ``set of``, etc. out of the display while retaining keys, lamp, bottle, bird,
    treasures and other real acquired capabilities.
    """
    current_names: list[str] = []
    for raw in current_inventory_names:
        name = _normalized_object_name(str(raw or ""))
        if name and all(not _name_matches(name, prior) for prior in current_names):
            current_names.append(name)

    display_names = list(current_names)
    ledger_records = list(((graph.get("logistics") or {}).get("items") or {}).values())
    structural_nonrooms = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") != "room"
    }
    known_records: list[dict[str, Any]] = []
    for rec in ledger_records:
        zid = str(rec.get("z_object_id") or "")
        if not zid or zid not in structural_nonrooms:
            continue
        if str(rec.get("acquisition_state") or "").casefold() == "proven_immobile":
            continue
        attempts = rec.get("acquisition_attempts") or []
        proven_carried = (
            str(rec.get("status") or "").casefold() == "inventory"
            or bool(rec.get("acquired"))
            or any(bool(attempt.get("acquired")) for attempt in attempts if isinstance(attempt, dict))
        )
        if not proven_carried:
            continue
        name = _normalized_object_name(str(rec.get("name") or structural_nonrooms[zid].get("name") or ""))
        if not name:
            continue
        if all(not _name_matches(name, prior) for prior in display_names):
            display_names.append(name)
        known_records.append(rec)

    items: list[dict[str, str]] = []
    for name in sorted(display_names, key=str.casefold):
        matching = [rec for rec in known_records if _name_matches(str(rec.get("name") or ""), name)]
        if not matching:
            matching = [rec for rec in ledger_records if _name_matches(str(rec.get("name") or ""), name)]
        rec = matching[0] if len(matching) == 1 else None
        object_id = str((rec or {}).get("z_object_id") or "")
        if not object_id:
            candidates = [
                str(oid) for oid, node in structural_nonrooms.items()
                if _name_matches(str(node.get("name") or ""), name)
            ]
            if len(candidates) == 1:
                object_id = candidates[0]
        role = _object_role_for_name(graph, name, ledger_record=rec)
        display_role = {"fluid": "liquid", "portal_candidate": "portal", "device": "fixture", "edible": "food"}.get(role, role)
        is_current = any(_name_matches(name, current) for current in current_names)
        items.append({
            "name": name,
            "object_id": object_id,
            "role": display_role,
            "role_label": OBJECT_TYPE_LABELS.get(display_role, display_role.title()),
            "color": object_type_color(display_role),
            "state": "current" if is_current else "known",
        })
    return items


# Purpose: Return exact room-visible nouns without carried inventory contamination.
def _presentation_room_visible_names(observation: dict[str, Any]) -> list[str]:
    """Return exact room-visible nouns without carried inventory contamination.

    ``state_object_observations.visible`` is intentionally broad traversal
    evidence and older/current checkpoints can contain nouns repeated from the
    inventory transcript.  That is useful to the crawler but is not valid
    evidence that the object is physically present in the room.  Presentation
    therefore subtracts every inventory alias before attaching an object label
    to an exact structural room.
    """
    inventory = [
        _normalized_object_name(str(name or ""))
        for name in observation.get("inventory", []) or []
    ]
    inventory = [name for name in inventory if name]
    visible: list[str] = []
    for raw_name in observation.get("visible", []) or []:
        name = _normalized_object_name(str(raw_name or ""))
        if not name:
            continue
        if any(_name_matches(name, carried) for carried in inventory):
            continue
        if all(not _name_matches(name, prior) for prior in visible):
            visible.append(name)
    return visible


# Purpose: Stable key for object visibility/inventory in one exact VM state.
def _state_object_observation_key(probe: dict[str, Any]) -> str:
    """Stable key for object visibility/inventory in one exact VM state."""
    return _room_test_signature(probe)


# Purpose: Record only objects actually visible/carried in this exact snapshot.
def _record_exact_state_objects(graph: dict[str, Any], probe: dict[str, Any]) -> dict[str, Any]:
    """Record only objects actually visible/carried in this exact snapshot.

    This deliberately does not consult semantic room ``contains`` edges.  Those
    edges aggregate historical observations across states and are suitable for
    visualization, not for deciding what TAKE may target after RESTORE.

    Runtime observation is also discovery evidence.  A character can be seen
    without ever becoming inventory (the classic bird/cage case), so discovery
    must not depend on a successful TAKE.  We record structurally matched
    portable objects and characters as ``found`` as soon as the interpreter
    actually exposes them.
    """
    logistics = _ensure_logistics(graph, probe)
    key = _state_object_observation_key(probe)
    visible: list[str] = []
    for name in _observed_action_target_names(graph, probe):
        name = _acquisition_target_name(name)
        if name and all(not _name_matches(name, prior) for prior in visible):
            visible.append(name)
    visible_structural = _visible_structural_objects(graph, probe)
    for node in visible_structural:
        name = _acquisition_target_name(str(node.get("name") or ""))
        if name and all(not _name_matches(name, prior) for prior in visible):
            visible.append(name)
    inventory = [name for name in _inventory_names(probe) if name]
    room = _room_label(str(probe.get("observation") or ""))
    room_id = str(probe.get("structural_room_id") or "").strip()
    rec = {
        "room": room,
        "structural_room_id": room_id or None,
        "signature": key,
        "visible": visible,
        "inventory": inventory,
    }
    logistics.setdefault("state_object_observations", {})[key] = rec

    # Keep the human-facing object ledger grounded in what the player has
    # actually seen.  Only structurally identifiable portable objects or
    # characters are promoted here; generic prose nouns such as road/forest do
    # not become runtime objects merely because the acquisition noun extractor
    # noticed them.
    items = logistics.setdefault("items", {})
    for node in visible_structural:
        role = str(node.get("semantic_role") or "object")
        node_id = str(node.get("id") or "")
        # Exact interpreter visibility is discovery evidence for every
        # human-facing structural entity. Portals, plants, liquids, vehicles,
        # fixtures and supporters are not necessarily portable, but they are
        # still primary "find every object" objectives. Acquisition logic remains
        # conservative elsewhere; this ledger answers only "has the player
        # actually seen it?"
        if role == "room":
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name:
            continue
        ledger_key = f"z:{node_id}" if node_id else f"name:{name.casefold()}"
        item = items.setdefault(ledger_key, {
            "name": name,
            "z_object_id": node_id or None,
            "semantic_role": role,
            "status": "found",
            "location": room,
        })
        item["name"] = name
        item["semantic_role"] = role
        if node_id:
            item["z_object_id"] = node_id
        if role == "container":
            item["is_container"] = True
        item["discovered"] = True
        item["observed_at"] = room
        item["last_observed_at"] = room
        if room_id:
            item["location_room_id"] = room_id
            item["last_observed_room_id"] = room_id
        item.setdefault("first_observed_state", key)
        item["last_observed_state"] = key
        if any(_name_matches(name, inv) for inv in inventory):
            item.update({"status": "inventory", "location": "inventory", "location_room_id": None, "container": None})
        elif item.get("status") not in {"inventory", "contained", "cache", "consumed", "destroyed"}:
            item.update({"status": "found", "location": room})
            if room_id:
                item["location_room_id"] = room_id

    _coalesce_item_ledger(graph)
    return rec


# Purpose: Return bounded parser-safe noun variants for a visible object.
def _acquisition_noun_variants(graph: dict[str, Any], name: str) -> list[str]:
    """Return bounded parser-safe noun variants for a visible object.

    Runtime prose often supplies an adjective-rich display phrase while an IF
    parser accepts only the head noun (for example ``small bottle`` ->
    ``bottle``).  A failed full-phrase TAKE must not permanently strand a
    portable prerequisite.  Keep the visible phrase first, then try only
    dictionary-backed suffix nouns; this is generic parser recovery rather than
    story vocabulary.
    """
    full = _acquisition_target_name(name)
    if not full:
        return []
    result = [full]
    dictionary = set(_dictionary_words(graph))
    words = re.findall(r"[a-z][a-z0-9'-]*", full.casefold())
    stop = {"of", "the", "a", "an", "some", "with", "in", "on"}
    for word in reversed(words):
        if word in stop or len(word) < 2:
            continue
        if dictionary and word not in dictionary:
            continue
        variant = _acquisition_target_name(word)
        if variant and all(variant.casefold() != prior.casefold() for prior in result):
            result.append(variant)
        # One parser noun fallback is enough; do not turn acquisition into a
        # combinatorial noun sweep.
        break
    return result


# Purpose: Return the parser-accepted acquisition noun, if one has been learned.
def _resolve_acquisition_alias(logistics: dict[str, Any], name: str) -> str:
    """Return the parser-accepted acquisition noun, if one has been learned."""
    name = _acquisition_target_name(name)
    if not name:
        return ""
    aliases = logistics.setdefault("acquisition_aliases", {})
    seen: set[str] = set()
    current = name
    while current and current.casefold() not in seen:
        seen.add(current.casefold())
        nxt = _acquisition_target_name(str(aliases.get(current.casefold()) or ""))
        if not nxt or _name_matches(nxt, current):
            break
        current = nxt
    return current


# Purpose: Retire a verbose TAKE/GET phrase when the parser reports a shorter noun.
def _learn_acquisition_alias_from_response(
    logistics: dict[str, Any], attempted_target: str, response: str
) -> str:
    """Retire a verbose TAKE/GET phrase when the parser reports a shorter noun."""
    attempted = _acquisition_target_name(attempted_target)
    if not attempted:
        return ""
    text = re.sub(r"\s+", " ", str(response or "")).strip()
    match = re.search(
        OBJECT_ACQUISITION_PARTIAL_UNDERSTANDING_PATTERN,
        text, flags=re.IGNORECASE,
    )
    if not match:
        return ""
    accepted = _acquisition_target_name(match.group(1))
    if not accepted:
        return ""
    # Even when the names partially overlap, the interpreter has explicitly
    # supplied the phrase it parsed. Prefer it on every later acquisition.
    if accepted.casefold() != attempted.casefold():
        logistics.setdefault("acquisition_aliases", {})[attempted.casefold()] = accepted
        logistics.setdefault("retired_acquisition_aliases", {})[attempted.casefold()] = {
            "replacement": accepted,
            "reason": "parser_partial_understanding",
        }
    return accepted


# Purpose: Learn TAKE noun -> inventory noun when acquisition adds exactly one item.
def _learn_successful_acquisition_inventory_alias(
    logistics: dict[str, Any], source_probe: dict[str, Any], target_probe: dict[str, Any], action: str
) -> str:
    """Learn TAKE noun -> inventory noun when acquisition adds exactly one item."""
    match = re.match(OBJECT_ACQUISITION_COMMAND_PATTERN, str(action or ""), flags=re.IGNORECASE)
    if not match:
        return ""
    attempted = _acquisition_target_name(match.group(1))
    if not attempted:
        return ""
    before = _inventory_names(source_probe)
    after = _inventory_names(target_probe)
    added = [
        item for item in after
        if item and not any(_name_matches(item, prior) for prior in before)
    ]
    unique: list[str] = []
    for item in added:
        if all(not _name_matches(item, prior) for prior in unique):
            unique.append(item)
    if len(unique) != 1:
        return ""
    accepted = _acquisition_target_name(unique[0])
    if accepted and accepted.casefold() != attempted.casefold():
        logistics.setdefault("acquisition_aliases", {})[attempted.casefold()] = accepted
        logistics.setdefault("retired_acquisition_aliases", {})[attempted.casefold()] = {
            "replacement": accepted,
            "reason": "successful_inventory_identity",
        }
    return accepted


# Purpose: Persist acquisition evidence together with the exact inventory context.
def _record_acquisition_evidence(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    response: str,
    *,
    target_probe: dict[str, Any] | None = None,
    outcome: str = "blocked_or_conditional",
) -> None:
    """Persist acquisition evidence together with the exact inventory context.

    Conditional object puzzles are often defined by *what else is being carried*
    at the moment of interaction.  A bare failure string is insufficient: the
    same command may succeed with a cage and fail while carrying a rod/weapon.
    Every TAKE/GET/CATCH attempt therefore records the source inventory and the
    source state signature, while keeping discovery independent from acquisition.
    """
    match = re.match(OBJECT_ACQUISITION_CONTEXT_PATTERN, str(action or ""), flags=re.IGNORECASE)
    if not match:
        return
    target = _acquisition_target_name(match.group(1))
    if not target:
        return

    logistics = _ensure_logistics(graph, source_probe)
    room = _room_label(str(source_probe.get("observation") or ""))
    room_id = str(source_probe.get("structural_room_id") or "").strip()
    source_sig = _room_test_signature(source_probe)
    inventory_before = sorted({name for name in _inventory_names(source_probe) if name}, key=str.casefold)
    inventory_after = sorted({name for name in _inventory_names(target_probe or source_probe) if name}, key=str.casefold)
    acquired = any(_name_matches(target, name) for name in inventory_after) and not any(
        _name_matches(target, name) for name in inventory_before
    )

    # Prefer a stable Z-object identity when the observed noun can be matched.
    structural_matches = [
        node for node in _visible_structural_objects(graph, source_probe)
        if _name_matches(str(node.get("name") or ""), target)
    ]
    structural = structural_matches[0] if len(structural_matches) == 1 else None
    node_id = str((structural or {}).get("id") or "")

    items = logistics.setdefault("items", {})
    rec = None
    if node_id:
        rec = items.get(f"z:{node_id}")
    else:
        rec = next((
            r for r in items.values()
            if not str(r.get("z_object_id") or "")
            and _name_matches(str(r.get("name") or ""), target)
        ), None)
    if rec is None:
        key = f"z:{node_id}" if node_id else f"name:{target.casefold()}"
        rec = items.setdefault(key, {
            "name": _normalized_object_name(str((structural or {}).get("name") or target)),
            "z_object_id": node_id or None,
            "status": "found",
            "location": room,
        })

    rec["discovered"] = True
    rec.setdefault("observed_at", room)
    rec["last_observed_at"] = room
    if room_id:
        rec["location_room_id"] = room_id
        rec["last_observed_room_id"] = room_id
    rec["interacted"] = True
    rec["acquisition_attempted"] = True
    rec["acquisition_response"] = re.sub(r"\s+", " ", str(response or "")).strip()[:1000]
    rec["inventory_at_acquisition_attempt"] = inventory_before
    rec["inventory_after_acquisition_attempt"] = inventory_after
    rec["acquisition_attempt_state"] = source_sig
    rec["acquired"] = bool(acquired)

    # Interpreter refusals are durable object evidence, not merely failed
    # commands in one VM snapshot. Without retaining this classification the
    # crawler rediscovers the same fixture in every nearby state and repeatedly
    # owes it TAKE/GET again (fixed grates, cobbles, depressions, scenery, ...).
    response_lower = str(response or "").casefold()

    # Runtime parser responses are stronger human-facing type evidence than a
    # raw compiler attribute label. In particular, CCA uses parser attributes
    # in ways that make a blind ``animate => character`` mapping classify
    # things such as vegetation/mechanisms as people while missing actual
    # creatures. Learn the displayed type from what the game itself says.
    character_tokens = CHARACTER_REJECTION_PHRASES
    learned_role = ""
    learned_character_kind = ""
    if any(token in response_lower for token in character_tokens) and not is_currency_text(str(target or "")):
        learned_role = "character"
    target_identity = " ".join((
        str(target or ""),
        str((structural or {}).get("name") or ""),
        response_lower,
    ))
    environmental_actor_nouns = re.compile(ENVIRONMENTAL_ACTOR_NOUN_PATTERN, re.IGNORECASE)
    environmental_actor_behavior = re.compile(ENVIRONMENTAL_ACTOR_BEHAVIOR_PATTERN, re.IGNORECASE)
    if environmental_actor_nouns.search(target_identity) and environmental_actor_behavior.search(response_lower):
        learned_role = "plant"
        learned_character_kind = ""
    if learned_role:
        rec["semantic_role"] = learned_role
        rec["type_evidence"] = "runtime_parser_response"
        if learned_character_kind:
            rec["character_kind"] = learned_character_kind
        if structural is not None:
            structural["semantic_role"] = learned_role
            if learned_character_kind:
                structural["character_kind"] = learned_character_kind
            structural["runtime_type_evidence"] = rec["acquisition_response"][:500]

    immobile_tokens = OBJECT_IMMOBILITY_RESPONSE_PHRASES
    destructive_take_tokens = OBJECT_CRUMBLE_PHRASES
    nonreferable_tokens = OBJECT_NOT_REFERABLE_PHRASES
    already_possessed = any(
        re.search(pattern, response_lower, flags=re.IGNORECASE | re.DOTALL)
        for pattern in OBJECT_POSSESSION_RESPONSE_PATTERNS
    )
    if acquired:
        acquisition_state = "acquired"
    elif already_possessed:
        # An authoritative parser answer that the target is already held is
        # stronger ownership evidence than a flat inventory-name comparison.
        # Classic IF commonly nests a captured creature inside a carried cage or
        # other container, so the child may not be represented as a top-level
        # inventory noun in every probe.  Treat this as completed acquisition
        # without moving the object or inventing a story-specific container.
        acquisition_state = "already_possessed"
        rec["acquired"] = True
        rec["acquisition_terminal"] = True
        rec["possession_evidence"] = rec["acquisition_response"][:500]
    elif any(token in response_lower for token in immobile_tokens):
        acquisition_state = "proven_immobile"
        rec["portable"] = False
        rec["acquisition_terminal"] = True
        current_role = str(rec.get("semantic_role") or (structural or {}).get("semantic_role") or "object")
        if current_role not in {"portal", "portal_candidate", "container", "supporter", "character"}:
            rec["semantic_role"] = "fixture"
            rec["type_evidence"] = "runtime_immobility_response"
            if structural is not None:
                structural["semantic_role"] = "fixture"
                structural["runtime_type_evidence"] = rec["acquisition_response"][:500]
    elif any(token in response_lower for token in destructive_take_tokens):
        # The TAKE itself destroys/consumes the visible material instead of
        # producing a portable inventory object. Repeating TAKE across old saved
        # states cannot add capability, so it is terminal acquisition evidence.
        acquisition_state = "proven_destructive_take"
        rec["portable"] = False
        rec["acquisition_terminal"] = True
        rec["take_effect"] = "destroyed_or_consumed"
    elif any(token in response_lower for token in nonreferable_tokens):
        acquisition_state = "proven_scenery"
        rec["portable"] = False
        rec["acquisition_terminal"] = True
        current_role = str(rec.get("semantic_role") or (structural or {}).get("semantic_role") or "object")
        if current_role not in {"portal", "portal_candidate", "container", "supporter", "character"}:
            rec["semantic_role"] = "fixture"
            rec["type_evidence"] = "runtime_scenery_response"
            if structural is not None:
                structural["semantic_role"] = "fixture"
                structural["runtime_type_evidence"] = rec["acquisition_response"][:500]
    else:
        acquisition_state = str(outcome or "blocked_or_conditional")
    rec["acquisition_state"] = acquisition_state
    rec.setdefault("acquisition_attempts", []).append({
        "state": source_sig,
        "room": room,
        "action": re.sub(r"\s+", " ", str(action or "")).strip(),
        "response": rec["acquisition_response"],
        "inventory_before": inventory_before,
        "inventory_after": inventory_after,
        "acquired": bool(acquired),
        "outcome": rec["acquisition_state"],
    })
    # Keep bounded historical evidence while preserving enough alternate-state
    # attempts for later prerequisite/constraint inference.
    rec["acquisition_attempts"] = rec["acquisition_attempts"][-32:]
    if acquired or acquisition_state == "already_possessed":
        # Preserve a known contained status/container relation if another part of
        # the runtime has already established it; otherwise possession itself is
        # enough to satisfy acquisition ownership.
        if str(rec.get("status") or "").casefold() == "contained":
            rec["location_room_id"] = None
        else:
            rec.update({"status": "inventory", "location": "inventory", "location_room_id": None})
            if acquired:
                rec["container"] = None
    elif rec.get("status") not in {"inventory", "contained", "cache", "consumed", "destroyed"}:
        rec.update({"status": "found", "location": room})
        if room_id:
            rec["location_room_id"] = room_id
    _coalesce_item_ledger(graph)


# Purpose: Handle cache for room for this operation.
def _cache_for_room(logistics: dict[str, Any], room: str) -> dict[str, Any] | None:
    """Handle cache for room for this stage of the Interactive Fiction pipeline."""
    return next((c for c in logistics.get("caches", []) if str(c.get("room") or "") == room), None)


# Purpose: Handle active cache for this operation.
def _active_cache(logistics: dict[str, Any]) -> dict[str, Any] | None:
    """Handle active cache for this stage of the Interactive Fiction pipeline."""
    cid = logistics.get("active_cache_id")
    return next((c for c in logistics.get("caches", []) if c.get("cache_id") == cid), None)


# Purpose: Create cache.
def _create_cache(logistics: dict[str, Any], room: str, reason: str) -> dict[str, Any]:
    """Handle create cache for this stage of the Interactive Fiction pipeline."""
    existing = _cache_for_room(logistics, room)
    if existing:
        logistics["active_cache_id"] = existing["cache_id"]
        existing["status"] = "active"
        return existing
    cache = {"cache_id": f"cache_{len(logistics.get('caches', [])) + 1}", "room": room, "room_id": _semantic_room_id(room), "status": "active", "created_reason": reason}
    logistics.setdefault("caches", []).append(cache)
    logistics["active_cache_id"] = cache["cache_id"]
    return cache



# Purpose: Merge aliases/transient descriptions onto one authoritative object record.
def _coalesce_item_ledger(graph: dict[str, Any]) -> None:
    """Merge aliases/transient descriptions onto one authoritative object record.

    Z object id is the primary identity whenever available. Runtime-only objects
    fall back to the canonicalized parser name. This also upgrades old
    checkpoints that already contain duplicate state-description rows.
    """
    logistics = _ensure_logistics(graph)
    old_items = logistics.setdefault("items", {})
    if not old_items:
        return

    static_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
    }
    # Runtime parser aliases should collapse back onto the single structural
    # object whenever that mapping is unambiguous.  This repairs old checkpoint
    # rows such as ``small`` beside ``small bottle`` or ``keys`` beside
    # ``set of keys`` instead of displaying aliases as separate game objects.
    static_nonroom = [
        node for node in static_by_id.values()
        if str(node.get("semantic_role") or "") != "room"
        and _normalized_object_name(str(node.get("name") or ""))
    ]
    merged: dict[str, dict[str, Any]] = {}

    # Purpose: Handle rank status for this operation.
    def rank_status(status: str) -> int:
        """Handle rank status for this stage of the Interactive Fiction pipeline."""
        return {
            "inventory": 7, "contained": 6, "cache": 5, "found": 4,
            "consumed": 3, "destroyed": 3, "not_found": 1,
        }.get(str(status or ""), 0)

    for rec in list(old_items.values()):
        zid = str(rec.get("z_object_id") or "").strip()
        static = static_by_id.get(zid)
        # Old checkpoints may already contain parser CompassDirection objects
        # (east/west/etc.) as if they were room items.  They are compiler grammar
        # infrastructure, never inventory/world entities; garbage-collect them
        # during the normal ledger normalization pass.
        if static is not None and _is_compiler_direction_object(static):
            continue
        raw_name = str((static or {}).get("name") or rec.get("name") or "")
        runtime_name = _normalized_object_name(raw_name)

        # Repair old parser aliases by attaching them to a unique structural
        # object.  Structural identity is preferable to retaining parser-token
        # fragments as independent ledger rows.
        if static is None and runtime_name:
            alias_matches = [
                node for node in static_nonroom
                if not _is_compiler_direction_object(node)
                and _name_matches(runtime_name, str(node.get("name") or ""))
            ]
            if len(alias_matches) == 1:
                static = alias_matches[0]
                zid = str(static.get("id") or "").strip()
                raw_name = str(static.get("name") or runtime_name)

        # Repair old checkpoints polluted by compact/wrapped inventory parsing.
        # A runtime-only list, terminal/prose fragment, dangling preposition, or
        # bare adjective is not an object.  Legitimate one-word objects are
        # retained unless they match one of these unmistakable fragment shapes.
        if static is None:
            if len(_split_inventory_list(raw_name)) > 1:
                continue
            folded = runtime_name.casefold()
            words = folded.split()
            if (
                re.search(r"[?!;:]", raw_name)
                or folded in OBJECT_NAME_NOISE_WORDS
                or folded.endswith((" of", " with", " in", " on", " inside", " outside"))
                or (words and words[-1] in OBJECT_NAME_RELATION_WORDS)
            ):
                continue
            # A one-word runtime-only row that is merely a token from a known
            # multi-word room title is old location/parser cruft (for example
            # ``road`` from ``At End Of Road``). Structural objects are exempt.
            if len(words) == 1:
                token = words[0]
                for loc in graph.get("locations", []) or []:
                    loc_words = set(re.findall(r"[a-z0-9]+", str(loc.get("name") or "").casefold()))
                    if len(loc_words) > 1 and token in loc_words:
                        runtime_name = ""
                        break
                if not runtime_name:
                    continue
        canonical_name = _normalized_object_name(raw_name)
        if not canonical_name:
            continue
        key = f"z:{zid}" if zid else f"name:{canonical_name}"
        incoming = dict(rec)
        incoming["name"] = canonical_name
        if static is not None:
            incoming["z_object_id"] = zid
            static_role = str(static.get("semantic_role") or "object")
            if static_role and static_role != "room":
                incoming["semantic_role"] = static_role
            if static_role == "container":
                incoming["is_container"] = True

        existing = merged.get(key)
        if existing is None:
            merged[key] = incoming
            continue

        # Preserve the strongest current-location status and all learned flags.
        if rank_status(incoming.get("status")) > rank_status(existing.get("status")):
            strong, weak = incoming, existing
        else:
            strong, weak = existing, incoming
        combined = dict(weak)
        combined.update(strong)
        combined["name"] = canonical_name
        if zid:
            combined["z_object_id"] = zid
        combined["is_container"] = bool(existing.get("is_container") or incoming.get("is_container"))
        combined["treasure"] = bool(existing.get("treasure") or incoming.get("treasure"))
        merged[key] = combined

    logistics["items"] = merged

# Purpose: Update item ledger.
def _update_item_ledger(graph: dict[str, Any], probe: dict[str, Any]) -> None:
    """Handle update item ledger for this stage of the Interactive Fiction pipeline."""
    logistics = _ensure_logistics(graph, probe)
    _coalesce_item_ledger(graph)
    items = logistics.setdefault("items", {})
    room_name = _room_label(str(probe.get("observation") or ""))
    room_id = str(probe.get("structural_room_id") or "").strip()
    inventory = _inventory_names(probe)
    visible = _visible_structural_objects(graph, probe)
    portable_ids = {str(n.get("id")) for n in _portable_structural_objects(graph)}
    for node in visible:
        if str(node.get("id")) not in portable_ids:
            continue
        name = str(node.get("name") or "").strip()
        if not name:
            continue
        canonical_name = _normalized_object_name(name)
        if not canonical_name:
            continue
        key = f"z:{node.get('id')}"
        rec = items.setdefault(key, {
            "name": canonical_name,
            "z_object_id": node.get("id"),
            "status": "found",
            "location": room_name,
        })
        rec["name"] = canonical_name
        if str(node.get("semantic_role") or "") == "container":
            rec["is_container"] = True
        if any(_name_matches(name, inv) for inv in inventory):
            rec.update({"status": "inventory", "location": "inventory", "location_room_id": None, "container": None})
        elif rec.get("status") not in {"cache", "contained", "consumed", "destroyed"}:
            rec.update({"status": "found", "location": room_name})
            if room_id:
                rec["location_room_id"] = room_id
    for inv in inventory:
        matching = next((r for r in items.values() if _name_matches(str(r.get("name") or ""), inv)), None)
        if matching:
            if matching.get("status") != "contained":
                matching.update({"status": "inventory", "location": "inventory"})
        else:
            canonical_inv = _normalized_object_name(inv)
            if not canonical_inv:
                continue
            structural_matches = [
                node for node in graph.get("nodes", [])
                if node.get("type") == "object"
                and _name_matches(str(node.get("name") or ""), canonical_inv)
            ]
            structural = structural_matches[0] if len(structural_matches) == 1 else None
            zid = str((structural or {}).get("id") or "")
            key = f"z:{zid}" if zid else f"name:{canonical_inv}"
            items[key] = {
                "name": _normalized_object_name(str((structural or {}).get("name") or canonical_inv)),
                "status": "inventory",
                "location": "inventory",
                "z_object_id": zid or None,
                "is_container": bool(
                    structural is not None
                    and str(structural.get("semantic_role") or "") == "container"
                ),
            }

    _coalesce_item_ledger(graph)


# Purpose: Return graph objects whose canonical origin-room is the current room.
def _structural_objects_in_current_room(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Return graph objects whose canonical origin-room is the current room.

    Use the same semantic room identity used by the canonical graph/object
    display. Earlier revisions first resolved the runtime probe back to one
    static room object number. That can fail or select the wrong duplicate
    static room even while the canonical graph visibly lists an object beneath
    the correct room. Acquisition follows the canonical graph the user sees.
    """
    current_room = _static_room_for_probe(graph, probe)
    current_room_id = str((current_room or {}).get("id") or "").strip()
    # Static object ancestry is safe only when the runtime location resolves to
    # an exact (or uniquely named) structural room.  With duplicate titles,
    # guessing from the printed label can make objects appear in the wrong room.
    if not current_room_id:
        return []

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        name = re.sub(r"\s+", " ", str(node.get("name") or "")).strip()
        if not name or re.fullmatch(r"Object \d+", name):
            continue
        room = catalog_room_ancestor(node)
        if not room:
            continue
        if str(room.get("id") or "").strip() != current_room_id:
            continue
        key = str(node.get("id") or "") or f"{node.get('object_number')}:{_normalized_object_name(name)}"
        if key in seen:
            continue
        seen.add(key)
        result.append(node)
    return result


# Purpose: Return the exact room->object relationship used by the semantic graph UI.
def _semantic_objects_in_current_room(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the exact room->object relationship used by the semantic graph UI.

    This is intentionally the same source of truth the renderer consumes.  If
    the graph displays an object beneath the current semantic room through a
    ``contains`` edge, traversal owes that object an acquisition attempt before
    movement.  Do not reconstruct room membership through static parent chains
    here; that was the source of the UI/traversal disagreement.
    """
    room_id, _ = _semantic_room_identity_for_state(graph, probe)
    if not room_id:
        return []
    semantic = semantic_graph_view(graph, player_view=False)
    nodes_by_id = {str(node.get("id") or ""): node for node in semantic.get("nodes", [])}
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for edge in semantic.get("edges", []):
        if edge.get("type") != "contains" or str(edge.get("from") or "") != room_id:
            continue
        obj = nodes_by_id.get(str(edge.get("to") or ""))
        if not obj or obj.get("type") != "object":
            continue
        name = _normalized_object_name(str(obj.get("name") or ""))
        if not name:
            continue
        key = str(obj.get("z_object_id") or obj.get("id") or name.casefold())
        if key in seen:
            continue
        seen.add(key)
        result.append(obj)
    return result

# Purpose: Attempt to collect every runtime-visible object unless it is clearly structural.
def _item_take_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Attempt to collect every runtime-visible object unless it is clearly structural.

    Runtime visibility is authoritative. Static Z-machine attributes such as
    ``static`` or ``absent`` are useful hints, but they cannot veto a TAKE
    attempt once the interpreter visibly presents an object. This is important
    for games whose compiler uses those attributes dynamically or unusually.
    """
    _update_item_ledger(graph, probe)
    logistics = _ensure_logistics(graph, probe)
    room = _room_label(str(probe.get("observation") or ""))
    inventory = _inventory_names(probe)
    actions: list[str] = []

    # Purpose: Add take.
    def add_take(name: str) -> None:
        """Handle add take for this stage of the Interactive Fiction pipeline."""
        name = _resolve_acquisition_alias(logistics, name)
        if not name or any(_name_matches(name, inv) for inv in inventory):
            return
        command = f"take {name}"
        if command not in actions:
            actions.append(command)

    # Acquisition is state-grounded: a historical ledger entry or semantic
    # room->object edge is not evidence that the object exists in this restored
    # snapshot.  Only this state's LOOK/inventory may schedule TAKE.
    state_objects = _record_exact_state_objects(graph, probe)

    for name in state_objects.get("visible", []):
        add_take(name)

    # Runtime visibility remains a source for dynamic/runtime-only
    # objects and unusual compiler layouts.
    for node in _visible_structural_objects(graph, probe):
        name = str(node.get("name") or "").strip()
        if name and not re.fullmatch(r"Object \d+", name):
            add_take(name)

    # The semantic graph can contain conservative observation-only objects that
    # have no structural Z-object match. If we draw them, gameplay owes them one
    # acquisition probe too. Fixed scenery will simply reject TAKE once in this
    # exact VM state; genuinely portable runtime-only objects become inventory.
    for name in _observed_action_target_names(graph, probe):
        add_take(name)

    return actions

# Purpose: Handle semantic path actions for this operation.
def _semantic_path_actions(graph: dict[str, Any], from_room: str, to_room: str) -> list[str]:
    """Handle semantic path actions for this stage of the Interactive Fiction pipeline."""
    semantic = semantic_graph_view(graph)
    start = _semantic_room_id(from_room); goal = _semantic_room_id(to_room)
    adj: dict[str, list[tuple[str, str]]] = {}
    for edge in semantic.get("edges", []):
        if edge.get("type") != "exit":
            continue
        action = str(edge.get("action") or "").strip()
        if not action:
            continue
        adj.setdefault(str(edge.get("from")), []).append((str(edge.get("to")), action))
    q=deque([(start, [])]); seen={start}
    while q:
        node, path = q.popleft()
        if node == goal:
            return path
        for nxt, action in adj.get(node, []):
            if nxt in seen: continue
            seen.add(nxt); q.append((nxt, path+[action]))
    return []


# Purpose: Handle carried container names for this operation.
def _carried_container_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Handle carried container names for this stage of the Interactive Fiction pipeline."""
    inventory = _inventory_names(probe)
    result: list[str] = []
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") != "container":
            continue
        name = str(node.get("name") or "").strip()
        if name and any(_name_matches(name, inv) for inv in inventory):
            result.append(name)
    return result



# Purpose: Best-effort score extraction from Frotz status/output.
def _probe_score(probe: dict[str, Any]) -> int | None:
    """Best-effort current-score extraction from status or story-authored SCORE output."""
    blob = "\n".join((
        str(probe.get("observation") or ""),
        str(probe.get("raw_tail") or ""),
        str(probe.get("action_response") or ""),
        str(probe.get("raw_action_response") or ""),
    ))
    patterns = (
        r"\bScore:\s*(-?\d+)\b",
        r"\bscored\s+(-?\d+)\s+out\s+of\b",
        r"\bscore\s+(?:is|of)\s+(-?\d+)\b",
    )
    for pattern in patterns:
        matches = re.findall(pattern, blob, flags=re.IGNORECASE)
        if matches:
            return int(matches[-1])
    return None


def _probe_score_rank(probe: dict[str, Any]) -> str | None:
    """Extract a story-authored score/rank label when SCORE discloses one.

    Interactive-fiction games use many labels (for example novice/adventurer/
    master).  Preserve the game's own wording rather than encoding any title.
    """
    blob = "\n".join((
        str(probe.get("observation") or ""),
        str(probe.get("raw_tail") or ""),
        str(probe.get("action_response") or ""),
        str(probe.get("raw_action_response") or ""),
    ))
    normalized = blob.replace("\\n", " ").replace("\r", " ").replace("\n", " ")
    patterns = (
        r"\brank\s+of\s+([^.!?\r\n]+)",
        r"\brank(?:ed)?\s+(?:as|is)\s+([^.!?\r\n]+)",
    )
    for pattern in patterns:
        matches = re.findall(pattern, normalized, flags=re.IGNORECASE)
        if not matches:
            continue
        value = " ".join(str(matches[-1]).split()).strip(" .,:;-\t")
        if value:
            return value
    return None


# Purpose: Best-effort maximum-score extraction from story-authored SCORE output.
def _probe_score_max(probe: dict[str, Any]) -> int | None:
    """Return the game's disclosed maximum score when present.

    The wording is vocabulary-backed because different Inform/Z-machine games
    phrase score ceilings differently.  Status bars normally expose only the
    current score; the SCORE command often supplies the completion target.
    """
    blob = "\n".join((
        str(probe.get("observation") or ""),
        str(probe.get("raw_tail") or ""),
        str(probe.get("action_response") or ""),
        str(probe.get("raw_action_response") or ""),
    ))
    for pattern in SCORE_MAXIMUM_PATTERNS:
        matches = re.findall(str(pattern), blob, flags=re.IGNORECASE)
        if not matches:
            continue
        value = matches[-1]
        if isinstance(value, tuple):
            value = next((part for part in value if str(part).strip()), "")
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


# Purpose: Handle inventory capacity target for this operation.
def _inventory_capacity_target(logistics: dict[str, Any]) -> int | None:
    """Handle inventory capacity target for this stage of the Interactive Fiction pipeline."""
    learned = int(logistics.get("learned_capacity") or 0)
    if learned <= 0:
        return None
    # Keep roughly one third of demonstrated carrying capacity free for newly
    # discovered objects and transient puzzle requirements.
    return max(1, int(math.floor(learned * 0.65)))


# Purpose: Higher means keep loose/nearby; lower means safe to cache.
def _working_item_priority(graph: dict[str, Any], name: str, rec: dict[str, Any]) -> int:
    """Higher means keep loose/nearby; lower means safe to cache."""
    value = _normalized_object_name(name)
    lower = value.casefold()
    score = 0
    if rec.get("is_container"):
        # Containers multiply effective carrying capacity and can participate
        # in puzzle states. Prefer holding them over ordinary reserve objects.
        score += 140
    if any(tok in lower for tok in LIGHT_CAPABILITY_NOUNS):
        score += 100
    if "key" in lower:
        score += 70
    if rec.get("active_puzzle_tool"):
        score += 90
    if rec.get("contains_puzzle_object"):
        score += 80
    if rec.get("treasure"):
        score -= 80
    if rec.get("status") == "contained":
        score += 20
    return score



# Purpose: Containers currently available to the player, including nested ones.
def _known_container_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Containers currently available to the player, including nested ones."""
    inventory = _inventory_names(probe)
    logistics = _ensure_logistics(graph, probe)
    structural = {
        _normalized_object_name(str(node.get("name") or "")): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") == "container"
    }
    result: list[str] = []

    # Purpose: Add the requested value.
    def add(name: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        name = _normalized_object_name(name)
        if name and name not in result:
            result.append(name)

    for name in inventory:
        node = structural.get(_normalized_object_name(name))
        rec = next((r for r in logistics.get("items", {}).values()
                    if _name_matches(str(r.get("name") or ""), name)), None)
        if node is not None or (rec and rec.get("is_container")):
            add(name)

    # A contained container remains addressable if its outermost container is
    # currently carried.
    changed = True
    while changed:
        changed = False
        for rec in logistics.get("items", {}).values():
            if not rec.get("is_container"):
                continue
            if rec.get("status") != "contained":
                continue
            outer = _normalized_object_name(str(rec.get("container") or ""))
            if any(_name_matches(outer, carried) for carried in inventory + result):
                before = len(result)
                add(str(rec.get("name") or ""))
                changed |= len(result) != before
    return result


# Purpose: All addressable objects carried directly or inside carried containers.
def _available_object_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """All addressable objects carried directly or inside carried containers."""
    logistics = _ensure_logistics(graph, probe)
    direct = [_normalized_object_name(v) for v in _inventory_names(probe)]
    result = [v for v in direct if v]

    # Purpose: Add the requested value.
    def add(name: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        name = _normalized_object_name(name)
        if name and name not in result:
            result.append(name)

    # Walk containment outward-to-inward. Anything whose parent container is
    # already available is itself available to parser/object reasoning.
    changed = True
    while changed:
        changed = False
        for rec in logistics.get("items", {}).values():
            if rec.get("status") != "contained":
                continue
            container = _normalized_object_name(str(rec.get("container") or ""))
            if any(_name_matches(container, available) for available in result):
                before = len(result)
                add(str(rec.get("name") or ""))
                changed |= len(result) != before
    return result


# Purpose: Handle containment pair key for this operation.
def _containment_pair_key(object_name: str, container_name: str) -> str:
    """Handle containment pair key for this stage of the Interactive Fiction pipeline."""
    payload = f"{_normalized_object_name(object_name).casefold()}|{_normalized_object_name(container_name).casefold()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


# Purpose: Handle containment configuration ID for this operation.
def _containment_configuration_id(logistics: dict[str, Any], container_name: str) -> str:
    """Handle containment configuration id for this stage of the Interactive Fiction pipeline."""
    contents = sorted(
        _normalized_object_name(str(rec.get("name") or ""))
        for rec in logistics.get("items", {}).values()
        if rec.get("status") == "contained"
        and _name_matches(str(rec.get("container") or ""), container_name)
    )
    payload = "|".join([_normalized_object_name(container_name)] + contents)
    return "combo:" + hashlib.sha256(payload.casefold().encode("utf-8")).hexdigest()[:16]


# Purpose: Record containment success.
def _record_containment_success(
    logistics: dict[str, Any],
    object_name: str,
    container_name: str,
) -> None:
    """Handle record containment success for this stage of the Interactive Fiction pipeline."""
    tests = logistics.setdefault("containment_tests", {})
    key = _containment_pair_key(object_name, container_name)
    tests[key] = {
        "object": _normalized_object_name(object_name),
        "container": _normalized_object_name(container_name),
        "status": "fits",
    }
    combos = logistics.setdefault("successful_containment_combinations", [])
    if not any(
        _name_matches(str(v.get("object") or ""), object_name)
        and _name_matches(str(v.get("container") or ""), container_name)
        for v in combos
    ):
        combos.append({
            "id": key,
            "object": _normalized_object_name(object_name),
            "container": _normalized_object_name(container_name),
            "status": "fits",
        })
    configs = logistics.setdefault("container_configurations", {})
    cid = _containment_configuration_id(logistics, container_name)
    configs[cid] = {
        "id": cid,
        "container": _normalized_object_name(container_name),
        "contents": sorted(
            _normalized_object_name(str(rec.get("name") or ""))
            for rec in logistics.get("items", {}).values()
            if rec.get("status") == "contained"
            and _name_matches(str(rec.get("container") or ""), container_name)
        ),
    }


# Purpose: Incrementally learn object/container compatibility without changing packing.
def _containment_learning_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Incrementally learn object/container compatibility without changing packing.

    Compatibility tests are transactional.  PUT A IN B is only a temporary
    experiment: after success the pair is recorded as FITS, then A is removed
    again before any other pair is tested.  Actual long-lived packing remains a
    separate logistics decision.
    """
    logistics = _ensure_logistics(graph, probe)
    pending = logistics.get("pending_containment_restore")
    if isinstance(pending, dict):
        obj = _normalized_object_name(str(pending.get("object") or ""))
        container = _normalized_object_name(str(pending.get("container") or ""))
        if obj and container:
            # Try the most explicit syntax first, then common parser variants.
            return [
                f"take {obj} from {container}",
                f"remove {obj} from {container}",
                f"take {obj}",
            ]
        logistics["pending_containment_restore"] = None

    # When carrying capacity is genuinely blocked, containment commands belong
    # to logistics packing, not compatibility experimentation.
    if logistics.get("capacity_blocked"):
        return []

    objects = _available_object_names(graph, probe)
    containers = _known_container_names(graph, probe)
    tests = logistics.setdefault("containment_tests", {})
    actions: list[str] = []

    # Event semantics:
    #   new container -> test every currently available object against it;
    #   new object    -> test it against every currently available container.
    # The persistent FITS/REJECTED table means this loop emits only newly
    # exposed pairs, even though it is recomputed from current availability.
    for container in containers:
        for obj in objects:
            if _name_matches(obj, container):
                continue
            # Do not try to create an obvious direct containment cycle.
            parent = next(
                (
                    str(rec.get("container") or "")
                    for rec in logistics.get("items", {}).values()
                    if _name_matches(str(rec.get("name") or ""), container)
                    and rec.get("status") == "contained"
                ),
                "",
            )
            if parent and _name_matches(parent, obj):
                continue
            key = _containment_pair_key(obj, container)
            status = str((tests.get(key) or {}).get("status") or "")
            if status in {"fits", "rejected"}:
                continue
            command = f"put {obj} in {container}"
            if command not in actions:
                actions.append(command)
    return actions


# Purpose: Return whether containment compatibility probe.
def _is_containment_compatibility_probe(graph: dict[str, Any], probe: dict[str, Any], action: str) -> bool:
    """Handle is containment compatibility probe for this stage of the Interactive Fiction pipeline."""
    normalized = re.sub(r"\s+", " ", str(action or "")).casefold().strip()
    if not normalized.startswith(INSERT_COMMAND_PREFIXES):
        return False
    return any(
        normalized == re.sub(r"\s+", " ", candidate).casefold().strip()
        for candidate in _containment_learning_actions(graph, probe)
    )


# Purpose: Handle containment restore action parts for this operation.
def _containment_restore_action_parts(action: str) -> tuple[str, str] | None:
    """Handle containment restore action parts for this stage of the Interactive Fiction pipeline."""
    action = re.sub(r"\s+", " ", str(action or "")).strip()
    patterns = TAKE_FROM_PATTERNS
    for index, pattern in enumerate(patterns):
        match = re.match(pattern, action, flags=re.IGNORECASE)
        if not match:
            continue
        if index == 0:
            return _normalized_object_name(match.group(1)), _normalized_object_name(match.group(2))
        return _normalized_object_name(match.group(1)), ""
    return None



# Purpose: Handle room object test key for this operation.
def _room_object_test_key(room_name: str, object_name: str, room_signature: str = "") -> str:
    """Handle room object test key for this stage of the Interactive Fiction pipeline."""
    payload = "|".join((
        re.sub(r"\s+", " ", str(room_name or "")).casefold().strip(),
        _normalized_object_name(object_name).casefold(),
        str(room_signature or "").casefold().strip(),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


# Purpose: Handle contained parent for object for this operation.
def _contained_parent_for_object(logistics: dict[str, Any], object_name: str) -> str:
    """Handle contained parent for object for this stage of the Interactive Fiction pipeline."""
    rec = next(
        (
            r for r in logistics.get("items", {}).values()
            if _name_matches(str(r.get("name") or ""), object_name)
        ),
        None,
    )
    if rec and rec.get("status") == "contained":
        return _normalized_object_name(str(rec.get("container") or ""))
    return ""


# Purpose: Exact game-state identity for room/object testing.
def _room_test_signature(probe: dict[str, Any]) -> str:
    """Exact game-state identity for room/object testing.

    Object tests are intentionally repeated for every distinct interpreter
    state, even when the room description is identical. Puzzle progress may be
    hidden in flags, counters, object properties, inventory contents, or other
    state that prose alone does not expose. This is what allows productive
    interactions to be retried after the world changes (for example, watering
    the same plant again after refilling a container).
    """
    signature = str(probe.get("signature") or "").strip()
    if signature:
        return signature
    # Fallback only for probes created outside normal traversal.
    basis = "\n".join((
        re.sub(r"\s+", " ", str(probe.get("observation") or "")).casefold().strip(),
        re.sub(r"\s+", " ", str(probe.get("inventory_text") or "")).casefold().strip(),
    ))
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


# Purpose: Ensure room object test record.
def _ensure_room_object_test_record(
    logistics: dict[str, Any],
    *,
    room: str,
    room_signature: str,
    object_name: str,
    restore_container: str = "",
) -> tuple[str, dict[str, Any]]:
    """Handle ensure room object test record for this stage of the Interactive Fiction pipeline."""
    key = _room_object_test_key(room, object_name, room_signature)
    tests = logistics.setdefault("room_object_tests", {})
    rec = tests.setdefault(key, {
        "room": room,
        "room_signature": room_signature,
        "object": _normalized_object_name(object_name),
        "restore_container": _normalized_object_name(restore_container) or None,
        "status": "pending",
        "operations": {
            "extract": "not_needed" if not restore_container else "pending",
            "use": "pending",
            "drop": "pending",
            "pickup": "pending",
            "restore": "not_needed" if not restore_container else "pending",
        },
    })
    return key, rec


# Purpose: Handle pending room object test actions for this operation.
def _pending_room_object_test_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Handle pending room object test actions for this stage of the Interactive Fiction pipeline."""
    logistics = _ensure_logistics(graph, probe)
    pending = logistics.get("pending_room_object_test")
    if not isinstance(pending, dict):
        return []

    obj = _normalized_object_name(str(pending.get("object") or ""))
    parent = _normalized_object_name(str(pending.get("restore_container") or ""))
    stage = str(pending.get("stage") or "")
    if not obj:
        logistics["pending_room_object_test"] = None
        return []

    if stage == "extract":
        return [
            f"take {obj} from {parent}",
            f"remove {obj} from {parent}",
            f"take {obj}",
        ]
    if stage == "use":
        return [f"use {obj}", f"drop {obj}"]
    if stage == "drop":
        return [f"drop {obj}"]
    if stage == "pickup":
        return [f"take {obj}", f"get {obj}"]
    if stage == "restore":
        return [f"put {obj} in {parent}", f"insert {obj} into {parent}"] if parent else []
    return []


# Purpose: Start the next untested object in this exact room/game-state.
def _start_next_room_object_test(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Start the next untested object in this exact room/game-state."""
    logistics = _ensure_logistics(graph, probe)
    if logistics.get("pending_room_object_test"):
        return _pending_room_object_test_actions(graph, probe)
    if logistics.get("pending_containment_restore") or logistics.get("pending_package_room_test"):
        return []

    room = _room_label(str(probe.get("observation") or ""))
    if not room or room.casefold() in {"darkness", "unknown location"}:
        return []
    room_sig = _room_test_signature(probe)

    for obj in _available_object_names(graph, probe):
        obj = _normalized_object_name(obj)
        if not obj:
            continue
        parent = _contained_parent_for_object(logistics, obj)
        key, rec = _ensure_room_object_test_record(
            logistics,
            room=room,
            room_signature=room_sig,
            object_name=obj,
            restore_container=parent,
        )
        if str(rec.get("status") or "") == "completed":
            continue
        stage = "extract" if parent else "use"
        rec["status"] = "in_progress"
        logistics["pending_room_object_test"] = {
            "key": key,
            "room": room,
            "room_signature": room_sig,
            "object": obj,
            "restore_container": parent or None,
            "stage": stage,
        }
        return _pending_room_object_test_actions(graph, probe)
    return []


# Purpose: Handle room object test operation for this operation.
def _room_object_test_operation(
    logistics: dict[str, Any],
    pending: dict[str, Any],
    operation: str,
    result: str,
    response: str = "",
) -> None:
    """Handle room object test operation for this stage of the Interactive Fiction pipeline."""
    key = str(pending.get("key") or "")
    if not key:
        return
    rec = logistics.setdefault("room_object_tests", {}).setdefault(key, {})
    ops = rec.setdefault("operations", {})
    ops[operation] = result
    if response:
        rec.setdefault("responses", {})[operation] = str(response)[:500]


# Purpose: Handle complete room object test for this operation.
def _complete_room_object_test(logistics: dict[str, Any], pending: dict[str, Any]) -> None:
    """Handle complete room object test for this stage of the Interactive Fiction pipeline."""
    key = str(pending.get("key") or "")
    if key:
        rec = logistics.setdefault("room_object_tests", {}).setdefault(key, {})
        rec["status"] = "completed"
    logistics["pending_room_object_test"] = None


# Purpose: Handle advance room object test after success for this operation.
def _advance_room_object_test_after_success(
    logistics: dict[str, Any],
    action: str,
    response: str = "",
) -> None:
    """Handle advance room object test after success for this stage of the Interactive Fiction pipeline."""
    pending = logistics.get("pending_room_object_test")
    if not isinstance(pending, dict):
        return

    obj = _normalized_object_name(str(pending.get("object") or ""))
    parent = _normalized_object_name(str(pending.get("restore_container") or ""))
    stage = str(pending.get("stage") or "")
    action_norm = re.sub(r"\s+", " ", str(action or "")).casefold().strip()

    if stage == "extract":
        parts = _containment_restore_action_parts(action)
        if parts and _name_matches(parts[0], obj) and (
            not parts[1] or _name_matches(parts[1], parent)
        ):
            _room_object_test_operation(logistics, pending, "extract", "success", response)
            pending["stage"] = "use"
            return

    if stage == "use" and action_norm == f"use {obj}".casefold():
        _room_object_test_operation(logistics, pending, "use", "success", response)
        pending["stage"] = "drop"
        return

    if stage in ROOM_OBJECT_TEST_USE_DROP_VERBS and action_norm == f"drop {obj}".casefold():
        if stage == "use":
            _room_object_test_operation(logistics, pending, "use", "no_change_or_skipped")
        _room_object_test_operation(logistics, pending, "drop", "success", response)
        pending["stage"] = "pickup"
        return

    if stage == "pickup" and action_norm in {f"take {obj}".casefold(), f"get {obj}".casefold()}:
        _room_object_test_operation(logistics, pending, "pickup", "success", response)
        if parent:
            pending["stage"] = "restore"
        else:
            _complete_room_object_test(logistics, pending)
        return

    if stage == "restore" and parent:
        m = re.match(CONTAINMENT_INSERT_COMMAND_PATTERN, action, flags=re.IGNORECASE)
        if m and _name_matches(m.group(1), obj) and _name_matches(m.group(2), parent):
            _room_object_test_operation(logistics, pending, "restore", "success", response)
            _complete_room_object_test(logistics, pending)


# Purpose: Record failed/inert room-object operations without losing test progress.
def _record_room_object_test_failure(
    logistics: dict[str, Any],
    action: str,
    response: str,
) -> None:
    """Record failed/inert room-object operations without losing test progress."""
    pending = logistics.get("pending_room_object_test")
    if not isinstance(pending, dict):
        return
    obj = _normalized_object_name(str(pending.get("object") or ""))
    parent = _normalized_object_name(str(pending.get("restore_container") or ""))
    stage = str(pending.get("stage") or "")
    action_norm = re.sub(r"\s+", " ", str(action or "")).casefold().strip()

    if stage == "use" and action_norm == f"use {obj}".casefold():
        _room_object_test_operation(logistics, pending, "use", "failed_or_no_change", response)
        pending["stage"] = "drop"
    elif stage == "drop" and action_norm == f"drop {obj}".casefold():
        _room_object_test_operation(logistics, pending, "drop", "failed_or_no_change", response)
        # If DROP didn't change state, nothing needs picking back up.
        if parent:
            pending["stage"] = "restore"
        else:
            _room_object_test_operation(logistics, pending, "pickup", "not_needed")
            _complete_room_object_test(logistics, pending)
    elif stage == "extract" and parent and any(action_norm.startswith(prefix) for prefix in REMOVE_COMMAND_PREFIXES):
        # Try alternate extraction syntax before giving up. failed-action memory
        # suppresses the exact command; the focused tier contains the alternates.
        _room_object_test_operation(logistics, pending, "extract", "partial_failure", response)
    elif stage == "pickup" and action_norm in {f"take {obj}".casefold(), f"get {obj}".casefold()}:
        _room_object_test_operation(logistics, pending, "pickup", "failed", response)
    elif stage == "restore" and parent and action_norm.startswith(INSERT_COMMAND_PREFIXES):
        _room_object_test_operation(logistics, pending, "restore", "partial_failure", response)

# Purpose: Handle package room test key for this operation.
def _package_room_test_key(room_name: str, object_name: str, container_name: str) -> str:
    """Handle package room test key for this stage of the Interactive Fiction pipeline."""
    payload = "|".join((
        re.sub(r"\s+", " ", str(room_name or "")).casefold().strip(),
        _normalized_object_name(object_name).casefold(),
        _normalized_object_name(container_name).casefold(),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


# Purpose: Handle known fit containers for object for this operation.
def _known_fit_containers_for_object(
    logistics: dict[str, Any],
    object_name: str,
    carried_containers: list[str],
) -> list[str]:
    """Handle known fit containers for object for this stage of the Interactive Fiction pipeline."""
    result: list[str] = []
    for combo in logistics.get("successful_containment_combinations", []):
        if str(combo.get("status") or "") != "fits":
            continue
        if not _name_matches(str(combo.get("object") or ""), object_name):
            continue
        container = _normalized_object_name(str(combo.get("container") or ""))
        if container and any(_name_matches(container, c) for c in carried_containers):
            if container not in result:
                result.append(container)
    return result


# Purpose: Handle pending package room test actions for this operation.
def _pending_package_room_test_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Handle pending package room test actions for this stage of the Interactive Fiction pipeline."""
    logistics = _ensure_logistics(graph, probe)
    pending = logistics.get("pending_package_room_test")
    if not isinstance(pending, dict):
        return []
    obj = _normalized_object_name(str(pending.get("object") or ""))
    container = _normalized_object_name(str(pending.get("container") or ""))
    stage = str(pending.get("stage") or "")
    if not obj or not container:
        logistics["pending_package_room_test"] = None
        return []
    if stage == "loaded":
        return [f"use {container}", f"drop {container}"]
    if stage == "dropped":
        return [f"take {container}"]
    if stage == "retrieved":
        return [
            f"take {obj} from {container}",
            f"remove {obj} from {container}",
            f"take {obj}",
        ]
    return []


# Purpose: Test known-good container configurations as puzzle tools in this room.
def _package_room_test_prepare_actions(
    graph: dict[str, Any],
    probe: dict[str, Any],
    object_names: list[str],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Test known-good container configurations as puzzle tools in this room."""
    logistics = _ensure_logistics(graph, probe)
    if logistics.get("pending_package_room_test") or logistics.get("pending_containment_restore"):
        return [], []
    room_name = _room_label(str(probe.get("observation") or ""))
    carried_containers = _known_container_names(graph, probe)
    tests = logistics.setdefault("package_room_tests", {})
    actions: list[str] = []
    plans: list[dict[str, Any]] = []
    for obj in object_names:
        for container in _known_fit_containers_for_object(logistics, obj, carried_containers):
            key = _package_room_test_key(room_name, obj, container)
            if str((tests.get(key) or {}).get("status") or "") in {"in_progress", "completed"}:
                continue
            command = f"put {obj} in {container}"
            if command not in actions:
                actions.append(command)
                plans.append({
                    "kind": "prepare_loaded_container_room_test",
                    "room": room_name,
                    "object": obj,
                    "container": container,
                    "test_key": key,
                })
    return actions[:12], plans[:12]

# Purpose: Handle container contents for this operation.
def _container_contents(logistics: dict[str, Any], container_name: str) -> list[dict[str, Any]]:
    """Handle container contents for this stage of the Interactive Fiction pipeline."""
    result = []
    for rec in logistics.get("items", {}).values():
        if rec.get("status") == "contained" and _name_matches(str(rec.get("container") or ""), container_name):
            result.append(rec)
    return result


# Purpose: Proactively unload reserve/treasure items after capacity has been learned.
def _working_set_cache_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Proactively unload reserve/treasure items after capacity has been learned."""
    logistics = _ensure_logistics(graph, probe)
    inventory = _inventory_names(probe)
    target = _inventory_capacity_target(logistics)

    # Before the game tells us its carrying limit, do not guess.  The first
    # genuine capacity failure teaches the limit.
    treasures_loose = []
    for item in inventory:
        rec = next((r for r in logistics.get("items", {}).values()
                    if _name_matches(str(r.get("name") or ""), item)), None)
        if rec and rec.get("treasure"):
            treasures_loose.append(item)

    if target is None and not treasures_loose:
        return []
    if target is not None and len(inventory) <= target and not treasures_loose:
        return []

    room = _room_label(str(probe.get("observation") or ""))
    cache, path = _nearest_reachable_cache(graph, room, logistics)
    if cache is None:
        # Only create another cache when an old one cannot be reached and
        # returned from using proven routes.
        if room and room.casefold() not in {"darkness", "unknown location"}:
            cache = _create_cache(logistics, room, "working_set_over_target")
            path = []
        else:
            return []
    logistics["active_cache_id"] = cache.get("cache_id")
    if path:
        return path[:1]

    candidates: list[tuple[int, str]] = []
    for item in inventory:
        rec = next((r for r in logistics.get("items", {}).values()
                    if _name_matches(str(r.get("name") or ""), item)), None) or {"name": item}
        # Do not drop a container package whose contents are currently marked
        # as an active puzzle tool.
        contents = _container_contents(logistics, item)
        if any(child.get("active_puzzle_tool") for child in contents):
            rec = dict(rec)
            rec["contains_puzzle_object"] = True
        candidates.append((_working_item_priority(graph, item, rec), item))

    candidates.sort(key=lambda pair: (pair[0], pair[1]))
    if candidates:
        return [f"drop {candidates[0][1]}"]
    return []

# Purpose: Keep carried containers filled before external caching is considered.
def _container_pack_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Keep carried containers filled before external caching is considered."""
    logistics = _ensure_logistics(graph, probe)
    containers = _carried_container_names(graph, probe)
    if not containers:
        return []
    inventory = _inventory_names(probe)
    protected = {c.casefold() for c in containers}
    # Pack ordinary carried objects first; keep a light source and current keys loose
    # until necessary so traversal commands remain robust across interpreters.
    priority_hold = ESSENTIAL_PORTABLE_NOUNS
    candidates = [i for i in inventory if i.casefold() not in protected and not any(t in i.casefold() for t in priority_hold)]
    candidates += [i for i in inventory if i.casefold() not in protected and i not in candidates]
    for container in containers:
        for item in candidates:
            if _name_matches(item, container):
                continue
            return [f"put {item} in {container}"]
    return []


# Purpose: Handle nearest reachable cache for this operation.
def _nearest_reachable_cache(graph: dict[str, Any], room: str, logistics: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """Handle nearest reachable cache for this stage of the Interactive Fiction pipeline."""
    best_cache = None; best_path: list[str] = []
    for cache in logistics.get("caches", []):
        cache_room = str(cache.get("room") or "")
        if not cache_room:
            continue
        if cache_room == room:
            return cache, []
        path = _semantic_path_actions(graph, room, cache_room)
        return_path = _semantic_path_actions(graph, cache_room, room)
        # A logistics cache must be safely reversible using already proven
        # ordinary traversal; otherwise crossing a one-way boundary could
        # strand the solver merely to unload inventory.
        if path and return_path and (best_cache is None or len(path) < len(best_path)):
            best_cache, best_path = cache, path
    return best_cache, best_path


# Purpose: Handle logistics actions for this operation.
def _logistics_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Handle logistics actions for this stage of the Interactive Fiction pipeline."""
    logistics = _ensure_logistics(graph, probe)

    # Containers are no longer filled indiscriminately. They may themselves be
    # puzzle objects. Use them for explicit containment/capture, or as an
    # emergency overflow tactic only after the game proves capacity is full.
    if logistics.get("capacity_blocked"):
        packed = _container_pack_actions(graph, probe)
        if packed:
            return packed

    proactive = _working_set_cache_actions(graph, probe)
    if proactive:
        return proactive

    if not logistics.get("capacity_blocked"):
        return []

    room = _room_label(str(probe.get("observation") or ""))
    cache, path = _nearest_reachable_cache(graph, room, logistics)
    if cache is None:
        if room and room.casefold() not in {"darkness", "unknown location"}:
            cache = _create_cache(logistics, room, "existing_caches_unreachable")
            path = []
        else:
            return []
    logistics["active_cache_id"] = cache.get("cache_id")
    if path:
        return path[:1]

    inventory = _inventory_names(probe)
    ranked = []
    for item in inventory:
        rec = next((r for r in logistics.get("items", {}).values()
                    if _name_matches(str(r.get("name") or ""), item)), None) or {"name": item}
        ranked.append((_working_item_priority(graph, item, rec), item))
    ranked.sort(key=lambda pair: (pair[0], pair[1]))
    return [f"drop {ranked[0][1]}"] if ranked else []


# Purpose: Capture user-visible output for a successful action.
def _capture_success_response(runtime: Path, source: dict[str, Any], action: str, probe: dict[str, Any]) -> str:
    """Capture user-visible output for a successful action.

    Prefer the response from the mutation probe.  If Frotz did not mark the
    input echo, replay only this one already-proven action from the source save
    and conservatively strip interpreter/quit boilerplate.  This extra replay
    is performed only for successful actions, never speculative probes.
    """
    direct=_normalize_single_turn_response(
        str(probe.get("action_response") or ""),
        current_room=str(probe.get("label") or ""),
    )
    if direct:
        return direct
    try:
        raw=_run_commands(runtime,[action],restore_snapshot=Path(str(source["snapshot"])))
        cleaned=_clean_probe_text(raw)
        lines=[ln for ln in cleaned.splitlines() if ln.strip()]
        # Remove obvious interpreter quit dialogue and startup banner/history.
        bad=GAME_TERMINAL_RESPONSE_PHRASES
        lines=[ln for ln in lines if not any(t in ln.casefold() for t in bad)]
        source_obs=str(source.get("observation") or "").strip()
        src_lines=[ln.strip() for ln in source_obs.splitlines() if ln.strip()]
        # Find the last complete occurrence of the source room observation and
        # keep what follows; that is the action's response.
        start=0
        if src_lines:
            first=src_lines[0].casefold()
            for i,ln in enumerate(lines):
                if ln.strip().casefold()==first:
                    start=i+1
            # Drop additional lines matching source description prefix.
            j=start
            for expected in src_lines[1:]:
                if j<len(lines) and lines[j].strip().casefold()==expected.casefold(): j+=1
                else: break
            start=j
        text=_normalize_single_turn_response(
            "\n".join(lines[start:]),
            current_room=str(probe.get("label") or ""),
        )
        if text:
            return text
    except Exception:
        pass
    # Never emit a bare command: post-action observation is a truthful fallback
    # for movement/state-changing commands when the interpreter suppresses echo.
    return _normalize_single_turn_response(
        str(probe.get("observation") or ""),
        current_room=str(probe.get("label") or ""),
    )

# Purpose: Handle response indicates failure for this operation.
def _response_indicates_failure(response: str) -> bool:
    """Handle response indicates failure for this stage of the Interactive Fiction pipeline."""
    text=re.sub(r"\s+"," ",str(response or "").casefold()).strip()
    if not text: return True
    failure_phrases=NO_PROGRESS_RESPONSE_PHRASES
    return any(p in text for p in failure_phrases)

# Purpose: Record successful command.
def _record_successful_command(output_dir: Path, graph: dict[str, Any], session: dict[str, Any], *, action: str, response: str, source_room: str, target_room: str, sequence: int) -> None:
    """Handle record successful command for this stage of the Interactive Fiction pipeline."""
    response=response.strip()
    if not response or _response_indicates_failure(response):
        return
    logistics = graph.setdefault("logistics", {})
    logistics["successful_command_count"] = int(logistics.get("successful_command_count", 0)) + 1
    entry = {"sequence": sequence, "command": action, "response": response.strip(), "from_room": source_room, "to_room": target_room}
    session.setdefault("successful_commands", []).append(entry)
    path = output_dir / "successful_transcript.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    text_path = output_dir / "successful_transcript.txt"
    with text_path.open("a", encoding="utf-8") as f:
        f.write(f"> {action}\n")
        if response.strip():
            f.write(response.strip() + "\n")
        f.write("\n")

# Purpose: Extract child->container relationships from exact VM inventory prose.
def _inventory_containment_pairs(probe: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract child->container relationships from exact VM inventory prose.

    Interpreter inventory output may wrap a parenthesized containment annotation
    across physical lines.  Flatten presentation whitespace before parsing so a
    restored state does not lose containment merely because Frotz wrapped it.
    """
    text = str(probe.get("inventory_text") or "")
    if not text:
        return []
    pairs: list[tuple[str, str]] = []

    # Purpose: Add the requested value.
    def add(child: str, parent: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        child = _normalized_object_name(child)
        parent = _normalized_object_name(parent)
        if not child or not parent or _name_matches(child, parent):
            return
        pair = (child, parent)
        if pair not in pairs:
            pairs.append(pair)

    flat = re.sub(r"\s+", " ", text).strip()
    # The parent is bounded by an inventory separator/heading and the opening
    # parenthesis; the annotation grammar is bounded by its closing parenthesis.
    annotation_re = re.compile(
        r"(?:^|[.;:]\s+|\bcarrying:?\s+)"
        r"(?:a|an|the|some)?\s*([^();:]{1,80}?)\s*\("
        r"((?:which\s+)?contains?\s+[^()]{1,160}|"
        r"(?:which\s+)?has\s+[^()]{1,160}?\s+(?:inside|in it)|"
        r"(?:inside|containing)\s+[^()]{1,160}|"
        r"(?:in which (?:is|are)|with)\s+[^()]{1,160})\)",
        flags=re.IGNORECASE,
    )
    for parent_match in annotation_re.finditer(flat):
        parent = parent_match.group(1).strip(" .;:")
        annotation = parent_match.group(2).strip()
        child_text = ""
        for pattern in (
            r"^(?:which\s+)?contains?\s+(.+)$",
            r"^(?:which\s+)?has\s+(.+?)\s+(?:inside|in it)$",
            r"^(?:inside|containing)\s+(.+)$",
            r"^(?:in which (?:is|are)|with)\s+(.+)$",
        ):
            match = re.match(pattern, annotation, flags=re.IGNORECASE)
            if match:
                child_text = match.group(1).strip()
                break
        child_text = re.sub(r"^(?:a|an|the|some)\s+", "", child_text, flags=re.IGNORECASE)
        for child in re.split(r"\s*(?:,|\band\b)\s*", child_text, flags=re.IGNORECASE):
            child = child.strip(" .;:")
            if child:
                add(child, parent)

    # Simple line form used by other interpreters; add() deduplicates it.
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        match = re.match(r"^(?:a|an|the|some)?\s*(.+?)\s*\((?:which\s+)?contains?\s+(.+)\)\s*$", line, flags=re.IGNORECASE)
        if match:
            add(match.group(2).strip(" .;:"), match.group(1).strip(" .;:"))
    return pairs

# Purpose: Return contained puzzle-payload capabilities true in this exact snapshot.
def _exact_state_contained_actors(graph: dict[str, Any], probe: dict[str, Any]) -> list[tuple[str, str]]:
    """Return contained puzzle-payload capabilities true in this exact snapshot.

    Exact VM containment is stronger evidence than static actor classification:
    some compilers represent a portable/caged creature as an ordinary object.
    """
    logistics = _ensure_logistics(graph, probe)
    role_by_name = {
        _normalized_object_name(str(node.get("name") or "")): str(node.get("semantic_role") or "object")
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
    }
    pairs: list[tuple[str, str]] = []

    # Purpose: Add the requested value.
    def add(child: str, parent: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        child = _normalized_object_name(child)
        parent = _normalized_object_name(parent)
        if not child or not parent:
            return
        # Prefer a stable structural name, but do not require CHARACTER role.
        # Portable puzzle actors can compile as ordinary objects while contained.
        structural_name = next((name for name in role_by_name if _name_matches(name, child)), "")
        stable_child = structural_name or child
        pair = (stable_child, parent)
        if pair not in pairs:
            pairs.append(pair)

    # Exact interpreter observation wins.
    for child, parent in _inventory_containment_pairs(probe):
        add(child, parent)

    # Historical ledger remains useful when the interpreter omits child detail,
    # but only when the parent container is actually present in this snapshot.
    inventory_names = _inventory_names(probe)
    for rec in logistics.get("items", {}).values():
        if str(rec.get("status") or "") != "contained":
            continue
        parent = _normalized_object_name(str(rec.get("container") or ""))
        if parent and any(_name_matches(parent, inv) for inv in inventory_names):
            add(str(rec.get("name") or ""), parent)

    # Reconcile exact-state evidence back into the ledger so later scheduling,
    # visualization, and checkpointing learn what the VM itself proved.
    for child, parent in pairs:
        matching = next((rec for rec in logistics.get("items", {}).values()
                         if _name_matches(str(rec.get("name") or ""), child)), None)
        if matching is not None:
            matching.update({"status": "contained", "location": "inventory", "container": parent, "cache_id": None})
    return pairs


# Purpose: Prioritize an exact contained payload when another actor is visible.
def _contained_animate_blocker_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Prioritize an exact contained payload when another actor is visible.

    A carried container with a known child is a materially different capability
    state.  When another character/blocker is visible, exposing or applying that
    payload outranks generic inventory permutations.  No story names are used.
    """
    logistics = _ensure_logistics(graph, probe)
    visible = _visible_structural_objects(graph, probe)
    visible_actors = [
        _normalized_object_name(str(node.get("name") or ""))
        for node in visible
        if str(node.get("semantic_role") or "") == "character"
        and _normalized_object_name(str(node.get("name") or ""))
    ]
    if not visible_actors:
        return []

    role_by_name = {
        _normalized_object_name(str(node.get("name") or "")): str(node.get("semantic_role") or "object")
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
    }
    dictionary = set(_dictionary_words(graph))
    parser_verbs = _dictionary_verbs(graph)
    # Purpose: Handle recognized for this operation.
    def recognized(verb: str) -> bool:
        """Handle recognized for this stage of the Interactive Fiction pipeline."""
        head = verb.split()[0].casefold()
        if head not in KNOWN_INTERACTION_VERBS:
            return False
        return _verb_is_supported(graph, head)

    actions: list[str] = []
    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if command and command not in actions:
            actions.append(command)

    for item, parent in _exact_state_contained_actors(graph, probe):
        if not item or not parent:
            continue
        # Release/open forms first: they transform the loaded-container capability
        # into an actor present in the blocker room.  DROP remains useful for
        # parsers that treat a contained actor as an addressable carried object.
        if recognized("release"): add(f"release {item}")
        if recognized("free"): add(f"free {item}")
        if recognized("open"): add(f"open {parent}")
        if recognized("drop"): add(f"drop {item}")
        if recognized("remove"): add(f"remove {item} from {parent}")
        if recognized("take"): add(f"take {item} from {parent}")
        for actor in visible_actors[:4]:
            if _name_matches(actor, item):
                continue
            if recognized("show"): add(f"show {item} to {actor}")
            if recognized("give"): add(f"give {item} to {actor}")
            if recognized("use"): add(f"use {item} on {actor}")
            if recognized("throw"): add(f"throw {item} at {actor}")
    return actions


# Purpose: Return ``(resource, target)`` for a likely liquid-consuming application.
def _fluid_application_parts(graph: dict[str, Any], probe: dict[str, Any], action: str) -> tuple[str, str] | None:
    """Return ``(resource, target)`` for a likely liquid-consuming application.

    This intentionally recognizes *application* rather than acquisition.  A
    resource verb such as WATER/OIL implicitly uses the currently carried
    liquid, while POUR/EMPTY/USE is considered fluid-related only when its left
    operand is a known vessel or liquid.  The result is used solely for
    anti-churn learning; it never invents a puzzle solution.
    """
    text = re.sub(r"\s+", " ", str(action or "")).strip()
    if not text:
        return None
    direct = re.match(OBJECT_FLUID_DIRECT_APPLICATION_PATTERN, text, flags=re.IGNORECASE)
    if direct:
        return direct.group(1).casefold(), _normalized_object_name(direct.group(2))
    transitive = re.match(OBJECT_FLUID_TRANSITIVE_APPLICATION_PATTERN, text, flags=re.IGNORECASE)
    if not transitive:
        return None
    resource = _normalized_object_name(transitive.group(2))
    target = _normalized_object_name(transitive.group(3))
    if not resource or not target:
        return None
    available = _available_object_names(graph, probe)
    resource_is_known = is_vessel_text(resource) or is_liquid_text(resource)
    if not resource_is_known:
        for item in available:
            if _name_matches(item, resource) and (is_vessel_text(item) or is_liquid_text(item)):
                resource_is_known = True
                break
    return (resource, target) if resource_is_known else None


# Purpose: Return the semantic role of the visible target, if structurally known.
def _fluid_application_target_role(graph: dict[str, Any], probe: dict[str, Any], target_name: str) -> str:
    """Return the semantic role of the visible target, if structurally known."""
    target_name = _normalized_object_name(target_name)
    for node in _visible_structural_objects(graph, probe):
        name = _normalized_object_name(str(node.get("name") or ""))
        if name and (_name_matches(name, target_name) or _name_matches(target_name, name)):
            return str(node.get("semantic_role") or "object")
    return "object"


# Purpose: Stable world-state key for one demonstrated useless fluid application.
def _ineffective_fluid_application_key(graph: dict[str, Any], probe: dict[str, Any], action: str) -> str:
    """Stable world-state key for one demonstrated useless fluid application.

    Inventory is deliberately excluded.  Refilling a bottle must not resurrect
    WATER KEYS on the same unchanged keys/room state.  Conversely, a world-state
    change changes the LOOK-context key and makes the interaction eligible again.
    Plants are never stored here: repeated resource delivery is a first-class
    Plant behavior and may legitimately need several refill/return cycles.
    """
    parts = _fluid_application_parts(graph, probe, action)
    if not parts:
        return ""
    _resource, target = parts
    if _fluid_application_target_role(graph, probe, target) == "plant":
        return ""
    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get("id") or _room_label(str(probe.get("observation") or ""))).casefold().strip()
    world = _failure_observation_context(probe)
    normalized_action = re.sub(r"\s+", " ", str(action or "").casefold()).strip()
    payload = "|".join((room_id, world, normalized_action))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


# Purpose: Handle fluid application known ineffective for this operation.
def _fluid_application_known_ineffective(graph: dict[str, Any], probe: dict[str, Any], action: str) -> bool:
    """Handle fluid application known ineffective for this stage of the Interactive Fiction pipeline."""
    key = _ineffective_fluid_application_key(graph, probe, action)
    if not key:
        return False
    return key in graph.setdefault("analysis", {}).setdefault("ineffective_fluid_applications", {})


# Purpose: Learn a refill-loop breaker from demonstrated consumption-only behavior.
def _record_ineffective_fluid_application(
    graph: dict[str, Any], source: dict[str, Any], action: str, response: str
) -> bool:
    """Learn a refill-loop breaker from demonstrated consumption-only behavior.

    A non-Plant fluid action is learned as ineffective only when it changed
    inventory but did not change visible world/location state or score.  This is
    exactly the pathological cycle where a bottle is emptied onto an irrelevant
    target, refill creates a fresh VM state, and exhaustive probing wastes it
    again.  The learning is scoped to the same visible world state, so a later
    portal/object state change automatically re-enables testing.
    """
    key = _ineffective_fluid_application_key(graph, source, action)
    if not key:
        return False
    table = graph.setdefault("analysis", {}).setdefault("ineffective_fluid_applications", {})
    if key in table:
        return False
    parts = _fluid_application_parts(graph, source, action)
    if not parts:
        return False
    resource, target = parts
    table[key] = {
        "action": re.sub(r"\s+", " ", str(action or "")).strip(),
        "resource": resource,
        "target": target,
        "structural_room_id": str(( _static_room_for_probe(graph, source) or {}).get("id") or ""),
        "world_context": _failure_observation_context(source)[:1000],
        "reason": "fluid_consumed_inventory_only_without_world_or_score_change",
        "response": re.sub(r"\s+", " ", str(response or "")).strip()[:500],
    }
    return True
