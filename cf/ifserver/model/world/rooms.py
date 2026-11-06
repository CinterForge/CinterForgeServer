# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines dynamic room semantics used during exploration and structural reasoning.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Dynamic room semantics for Interactive Fiction exploration.

This module does **not** pathfind and does **not** decide what command should be
executed next.  It annotates canonical rooms with a compact semantic role based
on evidence the crawler already owns.  The scheduler/pathfinder can use those
roles as a planning hint, and the SVG renderer can color rooms by role without
changing canonical topology.

Roles are deliberately dynamic.  A room may begin as ``ordinary``, become
``progression`` when a puzzle/portal/resource is discovered, then settle to
``hub`` or ``terminal`` after its useful work is exhausted.  ``edge`` is kept
narrow: it marks a discovered room with runtime-demonstrated blocking evidence
at a progression boundary. Merely having undiscovered geography or an
undiscovered object makes a room a blue progression frontier, not a red edge.
``maze`` and
``orphaned`` is currently a deliberately guarded diagnostic role for one
known structural/runtime mismatch.  It is not inferred generically yet.
``maze`` remains a topology description rather than a failure state.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

# These roles are presentation/planning metadata.  They do not replace the
# canonical room identity or the existing frontier/pathfinding implementation.
ROOM_ROLE_COLORS: dict[str, str] = {
    "ordinary": "#7e22ce",      # internal ordinary/discovered-room planning hint
    "edge": "#be185d",          # runtime-demonstrated blocked puzzle boundary
    "progression": "#2563eb",   # puzzle / discovery frontier
    "hub": "#0891b2",           # internal routing hint; never a displayed map class
    "maze": "#d97706",          # internal maze role / displayed geography flag
    "orphaned": "#64748b",      # guarded structural/runtime orphan diagnostic
    "terminal": "#475569",      # internal dead-end planning hint
    "completed": "#16a34a",     # explicitly exhausted/solved room evidence
}

# Map presentation is deliberately separate from the mutually-exclusive
# scheduler role above.  Fill answers the traversal question (visited,
# unvisited, edge, semantic frontier, completed); outline answers exceptional
# geography (maze/orphaned).  This keeps useful information from being erased
# merely because a room is also a hub or terminal internally.
ROOM_MAP_COLORS: dict[str, str] = {
    "unvisited": "#94a3b8",
    "visited": "#7e22ce",
    "edge": "#be185d",
    "frontier": "#2563eb",
    "completed": "#16a34a",
    "portal": "#16a34a",
    "maze": "#d97706",
    "orphaned": "#64748b",
}

# Semantic things that make a room worth returning to even when its geography
# is already known.  This intentionally includes the newly modular concepts.
PROGRESSION_OBJECT_ROLES = {
    "character", "plant", "liquid", "fluid", "currency", "portal", "portal_candidate",
    "device", "vehicle", "container", "treasure", "edible", "light",
}


# Process-local memoization for dynamic room-role classification. Traversal asks
# for these roles from several planning layers in the same material/knowledge
# generation; rebuilding the complete room/edge/object index on every candidate
# request can dominate the authoritative scheduler. The signature includes all
# mutable evidence consumed by classify_room_roles(), so any material/runtime,
# puzzle, constraint, topology, or observed-room change invalidates the cache.
_ROOM_ROLE_CACHE: dict[int, tuple[tuple[Any, ...], dict[str, dict[str, Any]]]] = {}


# Purpose: Handle norm for this operation.
def _norm(value: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


# Purpose: Handle runtime exit status for this operation.
def _runtime_exit_status(graph: dict[str, Any], edge: dict[str, Any]) -> str:
    """Handle runtime exit status for this stage of the Interactive Fiction pipeline."""
    key = "|".join((
        str(edge.get("from") or ""),
        str(edge.get("action") or "").casefold().strip(),
        str(edge.get("to") or ""),
    ))
    rec = (((graph.get("analysis") or {}).get("structural_exit_runtime") or {}).get(key) or {})
    if bool(rec.get("runtime_unconfirmed")):
        return "runtime_unconfirmed"
    return str(rec.get("status") or "untried")


# Purpose: Return whether *room_id* is the currently guarded structural orphan.
def is_guarded_orphan_room(graph: dict[str, Any], room_id: str) -> bool:
    """Return whether *room_id* is the currently guarded structural orphan.

    This remains intentionally narrow until a safe generic orphan signature is
    proven.  Keeping the predicate public lets the scheduler/pathfinder exclude
    the same node from completion pressure instead of only coloring it orphaned.
    """
    # This temporary diagnostic guard applies to one exact structural ID.
    # Reject every other room before scanning the graph; this predicate is used
    # in pathfinding/role loops and the old ordering rebuilt the complete room
    # index for virtually every ordinary edge.
    if str(room_id or "") != "object:47":
        return False
    rooms = {str(n.get("id") or ""): n for n in graph.get("nodes", []) if n.get("semantic_role") == "room"}
    room = rooms.get(str(room_id or ""))
    if room is None:
        return False
    if _norm(room.get("name")) != "in forest":
        return False
    return sum(1 for candidate in rooms.values() if _norm(candidate.get("name")) == "in forest") >= 2


# Purpose: Recompute semantic room roles from current canonical/runtime evidence.
def classify_room_roles(graph: dict[str, Any], observed: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Recompute semantic room roles from current canonical/runtime evidence.

    The result is also persisted under ``graph['analysis']['room_roles']`` so
    checkpoints and diagnostics can explain why a room was colored/prioritized
    a certain way.  Re-running this function is intentional and cheap relative
    to traversal/Graphviz; roles should change as puzzles, exits and objects are
    learned.
    """
    observed = set(observed or ())
    analysis = graph.setdefault("analysis", {})
    runtime_exit = analysis.get("structural_exit_runtime") or {}
    runtime_signature = hash(tuple(sorted(
        (
            str(key),
            str((value or {}).get("status") or ""),
            bool((value or {}).get("runtime_unconfirmed")),
            int((value or {}).get("attempts") or 0),
            str((value or {}).get("actual_target") or ""),
            str((value or {}).get("actual_target_name") or ""),
        )
        for key, value in runtime_exit.items()
        if isinstance(value, dict)
    )))
    puzzle_signature = hash(tuple(sorted(
        (
            str(puzzle.get("id") or ""),
            str(puzzle.get("status") or ""),
            str(puzzle.get("location_room_id") or puzzle.get("source_room_id") or puzzle.get("room_id") or ""),
            bool(puzzle.get("pathfinder_relevant", True)),
        )
        for puzzle in (graph.get("puzzles") or [])
        if isinstance(puzzle, dict)
    )))
    constraint_signature = hash(tuple(sorted(
        (
            str(constraint.get("id") or ""),
            str(constraint.get("status") or ""),
            str(constraint.get("category") or ""),
            str(constraint.get("kind") or ""),
            str(constraint.get("blocks") or ""),
            str(constraint.get("location_room_id") or constraint.get("source_room_id") or constraint.get("room_id") or ""),
            bool(constraint.get("pathfinder_relevant", True)),
        )
        for constraint in (graph.get("unsolved_constraints") or [])
        if isinstance(constraint, dict)
    )))
    cache_signature: tuple[Any, ...] = (
        tuple(sorted(observed)),
        int(analysis.get("material_progress_generation") or 0),
        int(analysis.get("knowledge_generation") or 0),
        len(graph.get("nodes") or ()),
        len(graph.get("edges") or ()),
        runtime_signature,
        puzzle_signature,
        constraint_signature,
    )
    cached = _ROOM_ROLE_CACHE.get(id(graph))
    if cached is not None and cached[0] == cache_signature:
        return cached[1]

    rooms = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and str(node.get("semantic_role") or "") == "room"
        and str(node.get("id") or "")
    }
    name_counts = Counter(_norm(node.get("name")) for node in rooms.values() if _norm(node.get("name")))

    outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph.get("edges", []):
        if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        if src in rooms:
            outgoing[src].append(edge)
        if dst in rooms:
            incoming[dst].append(edge)

    # Parent-room metadata is populated by the structural analyzer for most
    # games.  Use it as a planning hint only; runtime observations remain the
    # authority for actual presence/location.
    child_roles: dict[str, set[str]] = defaultdict(set)
    child_names: dict[str, list[str]] = defaultdict(list)
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") == "room":
            continue
        parent_id = str(node.get("parent_room_id") or node.get("origin_room_id") or "")
        if not parent_id:
            raw_parent = int(node.get("parent") or 0)
            candidate_parent = f"object:{raw_parent}" if raw_parent else ""
            if candidate_parent in rooms:
                parent_id = candidate_parent
        if not parent_id:
            continue
        roles_for_child = {str(node.get("semantic_role") or "object")}
        roles_for_child.update(str(tag) for tag in node.get("semantic_tags", []) or [] if str(tag))
        child_roles[parent_id].update(roles_for_child)
        if str(node.get("name") or "").strip():
            child_names[parent_id].append(str(node.get("name") or "").strip())

    unresolved_puzzles: dict[str, int] = defaultdict(int)
    unresolved_progression_puzzles: dict[str, int] = defaultdict(int)
    unresolved_blocking_constraints: dict[str, int] = defaultdict(int)

    # Puzzles are discovery locations only.
    for puzzle in graph.get("puzzles", []) or []:
        rid = str(puzzle.get("location_room_id") or puzzle.get("source_room_id") or puzzle.get("room_id") or "")
        status = _norm(puzzle.get("status"))
        if not rid or status in {"solved", "completed", "resolved", "exhausted"}:
            continue
        unresolved_puzzles[rid] += 1
        if bool(puzzle.get("pathfinder_relevant", True)):
            unresolved_progression_puzzles[rid] += 1

    # Constraints explain why a puzzle is blocked. Only concrete blocking
    # constraint categories are allowed to promote a room to red EDGE.
    for constraint in graph.get("unsolved_constraints", []) or []:
        rid = str(constraint.get("location_room_id") or constraint.get("source_room_id") or constraint.get("room_id") or "")
        if not rid or not bool(constraint.get("pathfinder_relevant", True)):
            continue
        category = _norm(constraint.get("category"))
        if category in {"access", "character", "hazard", "conditional"}:
            unresolved_blocking_constraints[rid] += 1

    roles: dict[str, dict[str, Any]] = {}
    for rid, room in rooms.items():
        reasons: list[str] = []
        outs = outgoing.get(rid, [])
        structural_degree = len({str(e.get("to") or "") for e in outs if str(e.get("to") or "")})
        self_loops = sum(1 for e in outs if str(e.get("to") or "") == rid)
        statuses = [_runtime_exit_status(graph, e) for e in outs if e.get("type") == "structural_exit"]
        untried_exits = sum(1 for s in statuses if s == "untried")
        unconfirmed_exits = sum(1 for s in statuses if s == "runtime_unconfirmed")
        unique_roles = child_roles.get(rid, set())
        progression_roles = unique_roles & PROGRESSION_OBJECT_ROLES
        has_progression_object = bool(progression_roles)
        portal_device_only = bool(progression_roles) and progression_roles <= {
            "portal", "portal_candidate", "device", "fixture",
        }
        proven_portal_passage = any(
            edge.get("type") == "structural_exit"
            and _runtime_exit_status(graph, edge) == "verified"
            and str(edge.get("to") or "") in observed
            for edge in outs
        )
        puzzle_count = unresolved_puzzles.get(rid, 0)
        progression_puzzle_count = unresolved_progression_puzzles.get(rid, 0)
        if portal_device_only and proven_portal_passage and progression_puzzle_count == 0:
            has_progression_object = False
        repeated_title_count = name_counts.get(_norm(room.get("name")), 0)
        duplicated_title = repeated_title_count > 1
        same_name_targets = 0
        for edge in outs:
            dst = rooms.get(str(edge.get("to") or ""))
            if dst and _norm(dst.get("name")) == _norm(room.get("name")):
                same_name_targets += 1

        # Maze is an identity classification, not a geography keyword. Prefer
        # compiler/source structure when available: MazeRoom/DiffmazeRoom encode
        # distinct structural objects whose player-visible short names differ
        # from their internal identities (for example Alike_Maze_1 -> "Maze").
        # Ordinary named canyons such as Sloping E/W Canyon remain ordinary.
        room_classes = {str(v).casefold().strip() for v in room.get("classes", []) or []}
        explicit_maze_class = bool(room_classes & {"mazeroom", "diffmazeroom"})
        # Repeated room titles alone are common outside mazes (Forest, Secret
        # Canyon, etc.). Generic topology fallback therefore requires a *family*
        # of at least three same-title rooms plus an actual same-title/self-loop
        # connection. Compiler MazeRoom/DiffmazeRoom evidence remains decisive.
        topology_maze = bool(
            repeated_title_count >= 3
            and (self_loops > 0 or same_name_targets > 0)
        )

        # Runtime-randomized navigation is another form of Maze geography, but
        # ``state_dependent_or_divergent`` by itself is *not* enough evidence.
        # Structural-room identity can legitimately be ambiguous (for example,
        # two distinct structural Forest objects with the same printed title),
        # and a single probe can then be recorded as divergent even though the
        # player experienced completely ordinary deterministic movement.  Treating
        # that bookkeeping mismatch as a Maze incorrectly deploys Help Exploring
        # in ordinary geography and can pull specialists away from real puzzles.
        #
        # Require repeated runtime evidence (at least two attempts) on at least
        # two distinct directional exits *and* require that the observed runtime
        # destination be semantically different from the structural destination.
        # This keeps same-title structural aliases such as Forest out of the Maze
        # category while retaining randomized hubs such as Bedquilt, whose runtime
        # exits repeatedly land in genuinely different named rooms.
        runtime_divergent_directions: set[str] = set()
        for edge in outs:
            if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            direction = _norm(edge.get("action"))
            if not direction:
                continue
            edge_key = "|".join((
                str(edge.get("from") or ""),
                str(edge.get("action") or "").casefold().strip(),
                str(edge.get("to") or ""),
            ))
            runtime_rec = runtime_exit.get(edge_key) or {}
            if str(runtime_rec.get("status") or "") != "state_dependent_or_divergent":
                continue
            if int(runtime_rec.get("attempts") or 0) < 2:
                continue

            expected_room = rooms.get(str(edge.get("to") or "")) or {}
            expected_name = _norm(expected_room.get("name"))
            actual_name = _norm(runtime_rec.get("actual_target_name"))
            actual_target_id = str(runtime_rec.get("actual_target") or "")
            if not actual_name and actual_target_id:
                actual_name = _norm((rooms.get(actual_target_id) or {}).get("name"))

            # A different structural object with the same printed room name is
            # identity ambiguity, not randomized navigation.  Count only a real
            # semantic destination mismatch.  If names are unavailable, fall back
            # to distinct concrete IDs rather than guessing from status alone.
            semantic_destination_mismatch = bool(
                expected_name and actual_name and expected_name != actual_name
            )
            if not semantic_destination_mismatch and not (expected_name or actual_name):
                semantic_destination_mismatch = bool(
                    actual_target_id
                    and str(edge.get("to") or "")
                    and actual_target_id != str(edge.get("to") or "")
                )
            if semantic_destination_mismatch:
                runtime_divergent_directions.add(direction)
        runtime_randomized_navigation = len(runtime_divergent_directions) >= 2

        # Some games explicitly describe random navigation in room prose before
        # enough runtime samples exist to prove divergent exits statistically.
        # Treat that as first-class semantic Maze evidence when the room text says
        # movement/exploration is random.  This remains generic: no title, room ID,
        # story name, or CCA-specific noun is consulted.
        structural_text_parts: list[str] = []
        for prop in room.get("properties", []) or []:
            for interp in prop.get("interpretations", []) or []:
                text = str(interp.get("text") or "").strip()
                if text:
                    structural_text_parts.append(text)
        structural_text = " ".join(structural_text_parts).casefold()
        semantic_randomized_navigation = bool(
            structural_text
            and re.search(r"\b(?:at random|randomly|random)\b", structural_text)
            and re.search(
                r"\b(?:explor|move|movement|direction|exit|north|south|east|west|up|down)\w*\b",
                structural_text,
            )
        )

        maze_like = bool(
            explicit_maze_class
            or topology_maze
            or runtime_randomized_navigation
            or semantic_randomized_navigation
        )

        # Structural edge bookkeeping below remains generic.  The temporary
        # Orphaned classification itself is *not* inferred from these statuses.
        known_unexplored_exits = 0
        for edge in outs:
            if edge.get("type") != "structural_exit":
                continue
            runtime_status = _runtime_exit_status(graph, edge)
            dst_id = str(edge.get("to") or "")
            dst = rooms.get(dst_id)
            # Self-loops and equivalent-title topology describe repeated maze geography;
            # they are not the high-value "edge room" frontier requested by
            # pathfinding. Bounded runtime-unconfirmed exits are likewise no
            # longer actionable geography.
            equivalent_geography = (
                dst_id == rid
                or (dst is not None and _norm(dst.get("name")) == _norm(room.get("name")))
            )
            # EDGE is deliberately broader than literal "untried": a known
            # structural destination can currently be blocked by darkness or a
            # puzzle and still be exactly the room we need to revisit. The
            # destination must remain unobserved, and a runtime-unconfirmed edge
            # never qualifies. A *verified* transition still qualifies until its
            # destination is actually observed; transition verification and room
            # observation are deliberately separate facts.
            if (
                rid in observed
                and dst_id in rooms
                and dst_id not in observed
                and runtime_status != "runtime_unconfirmed"
                and not equivalent_geography
                and not is_guarded_orphan_room(graph, dst_id)
            ):
                known_unexplored_exits += 1


        # Orphaned is intentionally a hard-guarded diagnostic classification
        # for the one known duplicate Forest structural node.  It precedes all
        # generic room roles so unrelated progression/maze heuristics cannot
        # accidentally pull that diagnostic node back into completion pressure.
        # Semantic roles and unresolved constraints remain useful planner
        # evidence, but they do not paint a room red by themselves. Red requires
        # direct runtime-demonstrated blocked traversal below.
        hard_progression_roles = progression_roles & {
            "character", "portal", "portal_candidate", "device", "vehicle",
        }

        # Do not require structural child-object attribution to recognize a hard
        # boundary.  Conditional/computed exits are themselves authoritative
        # evidence that this discovered room owns unresolved geography.  In CCA
        # the chasm NE transition is represented as a pathfinder-relevant
        # state-dependent exit whose destination is an exit routine; requiring
        # the troll/bridge object to also be attributed to the room made the map
        # color depend on fragile object-parent metadata and could leave the SW
        # chasm blue instead of EDGE.
        unresolved_exit_boundary = False
        for puzzle in graph.get("unsolved_constraints", []) or []:
            puzzle_rid = str(
                puzzle.get("location_room_id")
                or puzzle.get("source_room_id")
                or puzzle.get("room_id")
                or ""
            )
            if puzzle_rid != rid or not bool(puzzle.get("pathfinder_relevant", True)):
                continue
            puzzle_status = _norm(puzzle.get("status"))
            if puzzle_status in {"solved", "completed", "resolved", "exhausted"}:
                continue
            puzzle_kind = _norm(puzzle.get("kind"))
            puzzle_blocks = _norm(puzzle.get("blocks"))
            if (
                "exit" in puzzle_kind
                or puzzle_blocks.startswith("exit-routine:")
                or puzzle_blocks.startswith("exit routine:")
            ):
                unresolved_exit_boundary = True
                break

        blocking_puzzle_count = unresolved_blocking_constraints.get(rid, 0)

        # A computed/conditional exit that the VM has actually attempted and
        # returned to the same room is direct runtime evidence of a progression
        # boundary.  This is the generic signal for crossings such as CCA's
        # troll bridge and dragon canyon.  Same-room maze loops and ordinary
        # undiscovered structural neighbors do not qualify.
        demonstrated_conditional_block = False
        for edge in outs:
            if edge.get("type") not in {"structural_exit", "structural_dynamic_exit"}:
                continue
            dst_id = str(edge.get("to") or "")
            if not dst_id.startswith("exit-routine:"):
                continue
            if _runtime_exit_status(graph, edge) == "blocked_or_no_change":
                demonstrated_conditional_block = True
                break

        # Red is deliberately narrower than "has a puzzle". It means the VM
        # has *demonstrated* that traversal through a real computed connection is
        # currently blocked. Unresolved conditional/random exits, darkness debt,
        # object debt and inferred blockers stay blue until an actual traversal
        # attempt proves the boundary. This keeps map color and the attached
        # blocked-boundary constraint in the Unsolved panel in exact agreement.
        known_puzzle_here = bool(progression_puzzle_count > 0)
        unresolved_interaction_boundary = bool(
            rid in observed
            and known_puzzle_here
            and demonstrated_conditional_block
        )

        if is_guarded_orphan_room(graph, rid):
            role = "orphaned"
            reasons.append("temporary_guard:object:47:in_forest")
        elif unresolved_interaction_boundary:
            # EDGE is intentionally rare: runtime evidence says progression is
            # blocked here.  Unvisited neighboring rooms and discovery puzzles
            # remain blue progression/frontier work.
            role = "edge"
            boundary_evidence = ["runtime_blocked_conditional_exit"]
            reasons.append(
                "runtime_progression_boundary="
                + ",".join(boundary_evidence or ["blocking_puzzle"])
            )
        elif progression_puzzle_count or has_progression_object or untried_exits or known_unexplored_exits:
            role = "progression"
            if progression_puzzle_count:
                reasons.append(f"unresolved_puzzles={progression_puzzle_count}")
            if has_progression_object:
                reasons.append("semantic_content=" + ",".join(sorted(progression_roles)))
            elif portal_device_only and proven_portal_passage and progression_puzzle_count == 0:
                reasons.append("portal_passage_proven")
            if untried_exits:
                reasons.append(f"untried_exits={untried_exits}")
            if known_unexplored_exits:
                reasons.append(f"known_unexplored_exits={known_unexplored_exits}")
        else:
            if maze_like:
                role = "maze"
                if explicit_maze_class:
                    reasons.append("explicit_maze_room_class")
                elif runtime_randomized_navigation:
                    reasons.append(
                        "runtime_randomized_navigation="
                        + ",".join(sorted(runtime_divergent_directions))
                    )
                else:
                    reasons.append("repeated_title_or_self_loop_topology")
            elif structural_degree >= 4:
                role = "hub"
                reasons.append(f"degree={structural_degree}")
            elif structural_degree <= 1 and rid in observed:
                role = "terminal"
                reasons.append(f"degree={structural_degree}")
            else:
                role = "ordinary"

        roles[rid] = {
            "role": role,
            "color": ROOM_ROLE_COLORS[role],
            "reasons": reasons,
            "structural_degree": structural_degree,
            "self_loops": self_loops,
            "untried_exits": untried_exits,
            "known_unexplored_exits": known_unexplored_exits,
            "unresolved_interaction_boundary": unresolved_interaction_boundary,
            "unresolved_exit_boundary": unresolved_exit_boundary,
            "runtime_unconfirmed_exits": unconfirmed_exits,
            "semantic_roles": sorted(unique_roles),
            "unresolved_puzzles": puzzle_count,
            "progression_puzzles": progression_puzzle_count,
            "observed": rid in observed,
            # These are orthogonal presentation flags.  They deliberately
            # survive even when the scheduler role is edge/progression/etc.
            # A Maze containing a useful actor therefore remains visibly a
            # Maze while its fill can still say "semantic frontier".
            "maze_like": bool(maze_like),
            "runtime_randomized_navigation": bool(runtime_randomized_navigation),
            "semantic_randomized_navigation": bool(semantic_randomized_navigation),
            "runtime_divergent_directions": sorted(runtime_divergent_directions),
            "orphaned_flag": bool(is_guarded_orphan_room(graph, rid)),
        }

    analysis["room_roles"] = roles
    _ROOM_ROLE_CACHE[id(graph)] = (cache_signature, roles)
    return roles


# Purpose: Handle room role for this operation.
def room_role(graph: dict[str, Any], room_id: str, observed: set[str] | None = None) -> dict[str, Any]:
    """Handle room role for this stage of the Interactive Fiction pipeline."""
    roles = classify_room_roles(graph, observed=observed)
    return roles.get(str(room_id or ""), {"role": "ordinary", "color": ROOM_ROLE_COLORS["ordinary"], "reasons": []})
