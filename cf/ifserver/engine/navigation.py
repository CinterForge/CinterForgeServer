# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Owns navigation mechanics, route evidence, structural-neighbor handling, and movement-related helper logic.
# It helps the scheduler move between retained VM states and known/provisional room connections.
# Navigation decisions must respect exact runtime state while keeping room-level structural identity distinct.
# =============================================================================

"""Generate, rank, and validate navigation actions while preserving authoritative runtime state and structural topology evidence.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

from ..model.devices.mechanical.machines.magic_compass import (
    AUTHORITATIVE_STRUCTURAL_EDGE_BASES,
    is_magic_compass_room_id,
    magic_compass_family_room_ids,
    magic_compass_belief_token,
    magic_compass_candidates_for_observation,
    magic_compass_room_ids,
    magic_compass_transition_candidates,
)

# Purpose: Handle structural room by ID for this operation.
def _structural_room_by_id(graph: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    """Handle structural room by id for this stage of the Interactive Fiction pipeline."""
    wanted = str(room_id or "").strip()
    if not wanted:
        return None
    for node in graph.get("nodes", []):
        if (
            node.get("type") == "object"
            and node.get("semantic_role") == "room"
            and str(node.get("id") or "") == wanted
        ):
            return node
    return None


def _clear_magic_compass_runtime_memory(graph: dict[str, Any], room_id: str = "") -> int:
    """Discard learned runtime outcomes for guarded structural exits.

    Runtime success/failure belongs to a particular location hypothesis.  If that
    hypothesis is reopened, carrying those outcomes forward would poison ordinary
    pathfinding even though the compiler topology itself is still correct.
    """
    guarded = magic_compass_room_ids(graph)
    wanted = str(room_id or "").strip()
    table = (graph.get("analysis") or {}).get("structural_exit_runtime") or {}
    removed = 0
    for key in list(table):
        rec = table.get(key) or {}
        source_id = str(rec.get("from") or str(key).split("|", 1)[0]).strip()
        if source_id in guarded and (not wanted or source_id == wanted):
            table.pop(key, None)
            removed += 1
    return removed


def _magic_compass_observe_transition(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    target_probe: dict[str, Any],
    *,
    response: str = "",
) -> tuple[str, str]:
    """Apply Magic Compass identity evidence without altering pathfinding/topology.

    The returned pair is ``(resolved_target_room_id, transient_belief_token)``.
    A belief token is state identity only; it is never a room ID and never enters
    the structural map.
    """
    direction = _canonical_direction_from_action(action)
    failed = bool(response and _response_indicates_failure(response))
    source_exact = str(source_probe.get("structural_room_id") or "").strip()
    source_candidates = tuple(str(v) for v in (source_probe.get("magic_compass_candidates") or ()) if str(v))

    if source_exact and is_magic_compass_room_id(graph, source_exact):
        source_candidates = (source_exact,)
    elif not source_candidates:
        source_candidates = magic_compass_candidates_for_observation(
            graph, _probe_room_printed_name(source_probe), str(source_probe.get("observation") or ""),
            room_printed_name=_structural_room_printed_name,
            room_description=_structural_room_description_text,
        )

    if direction and source_candidates:
        compatible_sources, destinations = magic_compass_transition_candidates(
            graph, source_candidates, direction, failed=failed,
            target_printed_name="" if failed else _probe_room_printed_name(target_probe),
            room_printed_name=_structural_room_printed_name,
        )

        # A contradiction against one exact Magic Compass room means the *room
        # hypothesis* was wrong, not the compiler topology.  Re-open identity
        # immediately and apply this same observation to the complete compatible
        # family.  Previously we fell through to a fresh target observation here,
        # which discarded the very failure evidence that disproved the stale ID.
        if source_exact and is_magic_compass_room_id(graph, source_exact) and not compatible_sources:
            # The exact cell was wrong, but its compiler-proven guarded family
            # is still hard evidence.  Do not widen a MazeRoom hypothesis into
            # DiffmazeRoom merely because a revisited room prints only "Maze"
            # without its long description.
            reopened_candidates = magic_compass_family_room_ids(graph, source_exact)
            if not reopened_candidates:
                reopened_candidates = magic_compass_candidates_for_observation(
                    graph, _probe_room_printed_name(source_probe), str(source_probe.get("observation") or ""),
                    room_printed_name=_structural_room_printed_name,
                    room_description=_structural_room_description_text,
                )
            if reopened_candidates:
                compatible_sources, destinations = magic_compass_transition_candidates(
                    graph, reopened_candidates, direction, failed=failed,
                    target_printed_name="" if failed else _probe_room_printed_name(target_probe),
                    room_printed_name=_structural_room_printed_name,
                )
                source_probe.pop("structural_room_id", None)

        if compatible_sources:
            source_probe["magic_compass_candidates"] = list(compatible_sources)
            if len(compatible_sources) == 1:
                resolved_source = compatible_sources[0]
                source_probe["structural_room_id"] = resolved_source
                source_probe.pop("magic_compass_candidates", None)

            # A failed movement command leaves the VM in the same physical room.
            # Therefore the narrowed source identity is also the target identity.
            # Carrying that evidence across the failed-command child state is
            # essential: otherwise every blocked direction re-seeds the full Maze
            # candidate family and the Compass can never converge.
            if failed:
                if len(compatible_sources) == 1:
                    resolved_target = compatible_sources[0]
                    target_probe["structural_room_id"] = resolved_target
                    target_probe.pop("magic_compass_candidates", None)
                    return resolved_target, ""
                target_probe["magic_compass_candidates"] = list(compatible_sources)
                return "", magic_compass_belief_token(compatible_sources)

        if not failed and destinations:
            guarded_destinations = tuple(
                room_id for room_id in destinations if is_magic_compass_room_id(graph, room_id)
            )
            if len(destinations) == 1:
                resolved_target = destinations[0]
                target_probe["structural_room_id"] = resolved_target
                target_probe.pop("magic_compass_candidates", None)
                return resolved_target, ""
            if guarded_destinations and len(guarded_destinations) == len(destinations):
                target_probe["magic_compass_candidates"] = list(guarded_destinations)
                return "", magic_compass_belief_token(guarded_destinations)

    # Entry into a compiler-tagged ambiguous family (including a random routine
    # such as CCA's stalactite) has no exact destination yet.  Preserve the finite
    # candidate set as transient identity evidence until subsequent movement makes
    # it unique.
    if not failed and not str(target_probe.get("structural_room_id") or "").strip():
        target_candidates = magic_compass_candidates_for_observation(
            graph, _probe_room_printed_name(target_probe), str(target_probe.get("observation") or ""),
            room_printed_name=_structural_room_printed_name,
            room_description=_structural_room_description_text,
        )
        if target_candidates:
            if len(target_candidates) == 1:
                resolved_target = target_candidates[0]
                target_probe["structural_room_id"] = resolved_target
                return resolved_target, ""
            target_probe["magic_compass_candidates"] = list(target_candidates)
            return "", magic_compass_belief_token(target_candidates)
    return "", ""


def _apply_magic_compass_topology_guard(graph: dict[str, Any]) -> int:
    """Remove runtime-manufactured durable exits from structurally guarded rooms.

    The Magic Compass is deliberately a graph-memory rule, not a pathfinder.  The
    compiler/source topology remains intact.  Runtime-resolved or correlation-
    inferred structural exits whose *source* is a guarded room are discarded so
    observations can help locate Agatha without ever rewriting the fixed map.
    """
    guarded = magic_compass_room_ids(graph)
    if not guarded:
        return 0

    kept: list[dict[str, Any]] = []
    removed = 0
    for edge in graph.get("edges", []):
        source_id = str(edge.get("from") or "").strip()
        if edge.get("type") != "structural_exit" or source_id not in guarded:
            kept.append(edge)
            continue
        basis = str(edge.get("basis") or "").strip()
        runtime_manufactured = bool(
            edge.get("runtime_resolved_dynamic_exit")
            or edge.get("speculative")
            or basis == "z_property_object_reference"
            or basis == "runtime_resolved_dynamic_exit"
        )
        if runtime_manufactured and basis not in AUTHORITATIVE_STRUCTURAL_EDGE_BASES:
            removed += 1
            continue
        kept.append(edge)

    if removed:
        graph["edges"] = kept
    # Runtime outcome tables are hypotheses about exact source identity.  They are
    # cheap to rediscover and unsafe to persist across a guarded ambiguous region.
    removed_runtime = _clear_magic_compass_runtime_memory(graph)
    reset_dynamic = 0
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_dynamic_exit" or str(edge.get("from") or "") not in guarded:
            continue
        if edge.get("resolved") or edge.get("resolved_to"):
            edge["resolved"] = False
            for key in ("resolved_to", "resolved_to_name", "resolution_basis", "resolution_action", "resolution_response"):
                edge.pop(key, None)
            reset_dynamic += 1
    if removed or removed_runtime or reset_dynamic:
        analysis = graph.setdefault("analysis", {})
        analysis["magic_compass_discarded_runtime_edges"] = int(
            analysis.get("magic_compass_discarded_runtime_edges") or 0
        ) + removed
        analysis["magic_compass_discarded_runtime_outcomes"] = int(
            analysis.get("magic_compass_discarded_runtime_outcomes") or 0
        ) + removed_runtime
        analysis["magic_compass_reset_dynamic_exits"] = int(
            analysis.get("magic_compass_reset_dynamic_exits") or 0
        ) + reset_dynamic
    return removed + removed_runtime + reset_dynamic


# Purpose: Return the current player-visible room name for a saved/runtime state.
def _probe_room_printed_name(probe: dict[str, Any]) -> str:
    """Return the current player-visible room name for a saved/runtime state.

    Saved observations can contain a whole command transcript: the source room,
    the destination room, SAVE/RESTORE prompts, inventory, and later LOOK output.
    Parsing that entire blob with ``_room_label`` can therefore return an older
    room near the beginning of the transcript.  Runtime states already carry the
    parsed current room as ``label``/``name``; prefer that explicit field and use
    transcript parsing only as a bootstrap fallback.
    """
    stored = str(probe.get("label") or probe.get("name") or "").strip()
    if stored and stored.casefold() not in {"unknown", "unknown location"}:
        return _normalized_object_name(stored)
    observation = str(probe.get("observation") or "")
    if not observation:
        return ""
    parsed = _room_label(observation)
    if not parsed or parsed == "Unknown location":
        return ""
    return _normalized_object_name(parsed)


# Purpose: Return normalized player-visible descriptive prose for a structural room.
def _structural_room_description_text(room: dict[str, Any] | None) -> str:
    """Return normalized player-visible descriptive prose for a structural room.

    Inform room objects commonly store their long description as a packed string
    property.  This prose is valuable identity evidence when several physical
    rooms intentionally share the same printed short title.  Keep this generic:
    accept descriptive packed strings from room properties and prefer the longest
    useful candidate rather than relying on any story-specific property number.
    """
    if not room:
        return ""
    candidates: list[str] = []
    for prop in room.get("properties", []):
        for interpretation in prop.get("interpretations", []):
            if interpretation.get("kind") != "packed_string_candidate":
                continue
            text = re.sub(r"\s+", " ", str(interpretation.get("text") or "")).strip()
            if len(text) >= 12:
                candidates.append(text)
    if not candidates:
        return ""
    candidates.sort(key=len, reverse=True)
    # Preserve the exact game prose/capitalization for presentation.  Callers
    # that need normalized identity evidence can normalize it themselves.
    return candidates[0]


# Purpose: Resolve one same-title structural room from its runtime description.
def _description_identified_structural_room(
    graph: dict[str, Any],
    probe: dict[str, Any],
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Resolve one same-title structural room from its runtime description.

    A room title is not an identity: CCA, mazes, mirrored locations, and many
    other IF stories reuse titles.  If compiled structural prose for exactly one
    candidate appears in the runtime observation, that prose is stronger evidence
    than a stale propagated structural ID.  Ambiguous/no matches deliberately
    return None so transition ancestry can continue doing the disambiguation.
    """
    observation = re.sub(r"\s+", " ", str(probe.get("observation") or "")).casefold().strip()
    if not observation:
        return None
    room_name = _probe_room_printed_name(probe)
    if candidates is None:
        candidates = [
            node for node in graph.get("nodes", [])
            if node.get("type") == "object"
            and node.get("semantic_role") == "room"
            and (not room_name or _structural_room_printed_name(node) == room_name)
        ]
    matches: list[dict[str, Any]] = []
    for room in candidates:
        description = _structural_room_description_text(room)
        if description and description in observation:
            matches.append(room)
    return matches[0] if len(matches) == 1 else None


# Purpose: Resolve the exact structural room for a runtime state when possible.
def _static_room_for_probe(graph: dict[str, Any], probe: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve the exact structural room for a runtime state when possible.

    Printed room titles are not identities.  Many IF stories deliberately use
    the same visible title for multiple locations (mazes are the classic case),
    while the compiler may expose distinct internal room objects such as
    parenthesized/underscored names.  Once traversal has proven an exact static
    room through a structural transition, preserve that identity on the saved
    state and prefer it over title matching.  Title matching remains a safe
    bootstrap only when it resolves to exactly one structural room.
    """
    exact_id = str(probe.get("structural_room_id") or "").strip()
    # Structural room/object ID is canonical location identity. Once a state has
    # one, never re-identify it from player-visible prose. Repeated titles are
    # display text only and may describe many distinct physical rooms.
    if exact_id:
        exact = _structural_room_by_id(graph, exact_id)
        if exact is not None:
            return exact

    room_name = _probe_room_printed_name(probe)
    matches = [
        node for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and node.get("semantic_role") == "room"
        and room_name
        and _structural_room_printed_name(node) == room_name
    ]

    # Description evidence can correct a stale exact ID when duplicate-title
    # rooms exist.  This must run before trusting the persisted ID: otherwise one
    # bad propagation becomes permanent because both physical rooms print the
    # same title.
    described = _description_identified_structural_room(graph, probe, matches) if len(matches) > 1 else None
    if described is not None:
        return described

    if not room_name:
        return None
    return matches[0] if len(matches) == 1 else None


# Purpose: Carry exact static location identity across a proven movement edge.
def _propagated_structural_room_id(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    target_probe: dict[str, Any],
) -> str:
    """Carry exact static location identity across a proven movement edge.

    This is intentionally story-agnostic.  It uses only the recovered structural
    room graph plus the runtime action.  If the target's printed title uniquely
    identifies a static room, that direct observation wins.  Otherwise a known
    source room and matching structural direction identify the destination,
    allowing same-title rooms and compiler-internal room names to remain distinct.
    """
    direct = _static_room_for_probe(graph, target_probe)
    if direct is not None:
        return str(direct.get("id") or "")

    source_exact_id = str(source_probe.get("structural_room_id") or "").strip()
    source_room = _structural_room_by_id(graph, source_exact_id) if source_exact_id else None
    if source_room is None:
        source_room = _static_room_for_probe(graph, source_probe)
    direction = _canonical_direction_from_action(action)
    if source_room is None:
        return ""

    # State-changing commands do not necessarily move the player.  In duplicate-
    # title locations (mazes are the common example), LOOK + inventory can change
    # after TAKE/DROP/PUT/FEED/etc. while the player remains in the exact same
    # structural room.  Previously those child states lost structural_room_id
    # because only directional transitions propagated location identity.  Once
    # that happened, the live marker became unmapped and later movement from that
    # state could no longer be structurally resolved.
    #
    # Preserve the source structural ID for commands that are not directional and
    # whose resulting printed room is unchanged, except for verbs that can move a
    # player without being a compass direction.  This is story-agnostic and keeps
    # teleport/enter/climb-style commands eligible for independent resolution.
    if not direction:
        action_words = re.findall(r"[a-z]+", str(action or "").casefold())
        head = action_words[0] if action_words else ""
        noncompass_movement_verbs = NONCOMPASS_MOVEMENT_VERBS
        source_name = _structural_room_printed_name(source_room)
        target_name = _probe_room_printed_name(target_probe)
        if head not in noncompass_movement_verbs and source_name and target_name == source_name:
            return str(source_room.get("id") or "")

        # Non-compass traversal commands such as CLIMB/ENTER can be the parser
        # spelling for a structural direction.  If runtime has already resolved
        # the source room's one routine-backed exit, reuse that learned map edge
        # exactly as ordinary compass navigation would.  Printed room names are
        # not used as identity here.
        if head in noncompass_movement_verbs:
            movement_response = str(
                target_probe.get("action_response")
                or target_probe.get("raw_action_response")
                or ""
            )
            if movement_response and _response_indicates_failure(movement_response):
                return str(source_room.get("id") or "")
            source_id = str(source_room.get("id") or "")
            resolved = [
                edge for edge in graph.get("edges", [])
                if edge.get("type") == "structural_dynamic_exit"
                and str(edge.get("from") or "") == source_id
                and bool(edge.get("resolved"))
                and _structural_room_by_id(graph, str(edge.get("resolved_to") or "")) is not None
            ]
            if len(resolved) == 1:
                return str(resolved[0].get("resolved_to") or "")
        return ""

    source_id = str(source_room.get("id") or "")

    # A rejected compass move is also exact location evidence: the VM did not
    # cross an exit, so the actor remains in the source structural room.  This
    # matters whenever several static rooms share the same printed title (mazes
    # and forest families are common examples), because title matching cannot
    # recover the exact room after the failed move.  Failure prose is authoritative
    # runtime evidence and therefore wins over any compiled/static exit candidate.
    movement_response = str(
        target_probe.get("action_response")
        or target_probe.get("raw_action_response")
        or ""
    )
    if movement_response and _response_indicates_failure(movement_response):
        return source_id

    matches = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") == "structural_exit"
        and str(edge.get("from") or "") == source_id
        and str(edge.get("action") or "").casefold().strip() == direction
        and _structural_room_by_id(graph, str(edge.get("to") or "")) is not None
    ]
    if len(matches) > 1:
        # Direction alone can be ambiguous in recovered compiler structure.
        # Runtime prose is additional evidence: narrow candidates to structural
        # destinations whose printed title matches the room actually entered.
        # This is especially important for same-title maze families because it
        # preserves exact object IDs without ever treating the title as identity.
        target_name = _probe_room_printed_name(target_probe)
        if target_name:
            narrowed = []
            for edge in matches:
                room = _structural_room_by_id(graph, str(edge.get("to") or ""))
                if _structural_room_printed_name(room) == target_name:
                    narrowed.append(edge)
            if len(narrowed) == 1:
                matches = narrowed
    if len(matches) != 1:
        return ""

    # A unique structural edge is normally authoritative, including between
    # duplicate-title rooms.  But the runtime can also prove that a recovered
    # static edge is wrong: if the mapped destination's *player-visible* room
    # title is different from the title the VM actually entered, do not stamp
    # that contradictory object ID onto the state.  Leave the destination
    # unresolved so ordinary runtime exit reconciliation can identify it from
    # subsequent movement evidence.  Same-title rooms (for example maze cells)
    # are unaffected because their printed titles agree.
    mapped_room = _structural_room_by_id(graph, str(matches[0].get("to") or ""))
    mapped_name = _structural_room_printed_name(mapped_room)
    target_name = _probe_room_printed_name(target_probe)
    target_name_obscured = target_name.casefold() in {"darkness", "unknown location"}
    if (
        mapped_name
        and target_name
        and not target_name_obscured
        and mapped_name != target_name
    ):
        return ""

    # Runtime established that movement succeeded, and the one compatible
    # structural edge agrees with the observed destination title (or the title
    # is unavailable/obscured). Preserve its exact room/object ID.
    return str(matches[0].get("to") or "")


# Purpose: Keep semantically identical states distinct when they occupy distinct rooms.
def _structuralized_state_signature(base_signature: str, structural_room_id: str) -> str:
    """Keep semantically identical states distinct when they occupy distinct rooms.

    Duplicate printed room titles are common in mazes.  LOOK + inventory alone
    therefore cannot be the complete traversal identity once the structural graph
    proves an exact room object.  Salt the visible-semantic signature with that
    exact room ID so two maze cells cannot collapse onto one VM snapshot/state.
    """
    base = str(base_signature or "").strip()
    room_id = str(structural_room_id or "").strip()
    if not base or not room_id:
        return base
    return hashlib.sha256(f"{base}|structural-room:{room_id}".encode("utf-8")).hexdigest()[:16]


# Purpose: Handle structural room printed name for this operation.
def _structural_room_printed_name(room: dict[str, Any] | None) -> str:
    """Handle structural room printed name for this stage of the Interactive Fiction pipeline."""
    if not room:
        return ""
    matched = str(room.get("matched_room_name") or "").strip()
    # Inform room objects normally expose their player-visible short name in
    # property 46. Prefer that over internal/matched structural labels such as
    # (alike_maze_6), which identify the cell but are not what the player sees.
    for prop in room.get("properties", []):
        if int(prop.get("number") or 0) != 46:
            continue
        for interpretation in prop.get("interpretations", []):
            text = str(interpretation.get("text") or "").strip()
            if text:
                return _normalized_object_name(text)
    if matched and not (matched.startswith("(") and matched.endswith(")")):
        return _normalized_object_name(matched)
    return _normalized_object_name(str(room.get("name") or matched or ""))


# Purpose: Find old movement attempts whose target was collapsed onto the wrong room.
def _collapsed_structural_transition_attempts(graph: dict[str, Any]) -> set[tuple[str, str]]:
    """Find old movement attempts whose target was collapsed onto the wrong room.

    v142 could attach exact room IDs after probing, but its state signature was
    still based only on visible semantics.  In same-title mazes that allowed a
    newly reached structural room to reuse an older state/snapshot from another
    cell.  On resume, replay only those contradictory structural movements so
    v143 can create correctly room-qualified states; preserve all other work.
    """
    nodes = {str(n.get("id") or ""): n for n in graph.get("nodes", []) if n.get("id")}
    retry: set[tuple[str, str]] = set()
    for edge in graph.get("edges", []):
        if edge.get("type") != "transition":
            continue
        source = nodes.get(str(edge.get("from") or ""))
        target = nodes.get(str(edge.get("to") or ""))
        if not source or not target or source.get("type") != "state" or target.get("type") != "state":
            continue
        source_room_id = str(source.get("structural_room_id") or "").strip()
        direction = _canonical_direction_from_action(str(edge.get("action") or ""))
        if not source_room_id or not direction:
            continue
        expected = [
            e for e in graph.get("edges", [])
            if e.get("type") == "structural_exit"
            and str(e.get("from") or "") == source_room_id
            and str(e.get("action") or "").casefold().strip() == direction
            and _structural_room_by_id(graph, str(e.get("to") or "")) is not None
        ]
        if len(expected) != 1:
            continue
        expected_id = str(expected[0].get("to") or "")
        expected_room = _structural_room_by_id(graph, expected_id)
        expected_printed = _structural_room_printed_name(expected_room)
        # Only reopen the historical attempt when the destination belongs to an
        # actually ambiguous printed-name family.  Conditional exits elsewhere
        # may legitimately route somewhere other than their static candidate and
        # must not be churned merely because runtime state differs.
        if not expected_printed:
            continue
        same_printed = [
            n for n in graph.get("nodes", [])
            if n.get("type") == "object"
            and n.get("semantic_role") == "room"
            and _structural_room_printed_name(n) == expected_printed
        ]
        if len(same_printed) < 2:
            continue
        target_printed = _probe_room_printed_name(target)
        if target_printed != expected_printed:
            continue
        target_id = str(target.get("structural_room_id") or "").strip()
        if target_id != expected_id:
            retry.add((str(source.get("id") or ""), str(edge.get("action") or "")))
    return retry


# Purpose: Recover exact structural room IDs for existing traversal states.
def _backfill_structural_room_ids(
    graph: dict[str, Any],
    states: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Recover exact structural room IDs for existing traversal states.

    Seed states whose printed title uniquely matches a structural room, then
    propagate identity over already-recorded runtime transitions.  Repeating to
    a fixed point lets an old checkpoint recover a whole chain of duplicate-name
    rooms without replaying the story from scratch.
    """
    # Old checkpoints may contain runtime-manufactured exits from a guarded
    # ambiguous room.  Purge those before any state identity is backfilled so a
    # stale speculative edge cannot self-confirm a bad room ID on resume.
    _apply_magic_compass_topology_guard(graph)

    state_nodes = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "state" and str(node.get("id") or "")
    }
    runtime_by_id: dict[str, dict[str, Any]] = {}
    if states is not None:
        runtime_by_id = {
            str(state.get("id") or f"state:{sig}"): state
            for sig, state in states.items()
            if isinstance(state, dict)
        }

    changed = 0
    for state_id, node in state_nodes.items():
        runtime = runtime_by_id.get(state_id)
        existing = str((runtime or {}).get("structural_room_id") or node.get("structural_room_id") or "").strip()
        if existing:
            existing_room = _structural_room_by_id(graph, existing)
            observed_name = _probe_room_printed_name(runtime or node)
            structural_name = _structural_room_printed_name(existing_room)
            same_title_candidates = [
                candidate for candidate in graph.get("nodes", [])
                if candidate.get("type") == "object"
                and candidate.get("semantic_role") == "room"
                and observed_name
                and _structural_room_printed_name(candidate) == observed_name
            ]
            described_room = (
                _description_identified_structural_room(graph, runtime or node, same_title_candidates)
                if len(same_title_candidates) > 1 else None
            )
            described_id = str((described_room or {}).get("id") or "").strip()
            observed_name_obscured = observed_name.casefold() in {"darkness", "unknown location"}
            if existing_room is not None and (
                described_id == existing
                or (
                    not described_id
                    and (
                        observed_name_obscured
                        or not observed_name
                        or not structural_name
                        or observed_name == structural_name
                    )
                )
            ):
                node["structural_room_id"] = existing
                if runtime is not None:
                    runtime["structural_room_id"] = existing
                continue

            # An existing ID is not authoritative merely because the referenced
            # structural object exists.  Runtime long-description evidence can
            # distinguish duplicate-title physical rooms and overrides a stale
            # propagated ID; a different printed title remains contradictory too.
            node.pop("structural_room_id", None)
            if runtime is not None:
                runtime.pop("structural_room_id", None)
            changed += 1
        probe = runtime or {
            "observation": str(node.get("observation") or ""),
            "structural_room_id": node.get("structural_room_id"),
        }
        direct = _static_room_for_probe(graph, probe)
        if direct is not None:
            room_id = str(direct.get("id") or "")
            if room_id:
                node["structural_room_id"] = room_id
                if runtime is not None:
                    runtime["structural_room_id"] = room_id
                changed += 1

    progress = True
    while progress:
        progress = False
        for edge in graph.get("edges", []):
            if edge.get("type") != "transition":
                continue
            source_id = str(edge.get("from") or "")
            target_id = str(edge.get("to") or "")
            source_node = state_nodes.get(source_id)
            target_node = state_nodes.get(target_id)
            if source_node is None or target_node is None:
                continue
            target_runtime = runtime_by_id.get(target_id)
            if str((target_runtime or {}).get("structural_room_id") or target_node.get("structural_room_id") or "").strip():
                continue
            source_probe = runtime_by_id.get(source_id) or source_node
            target_probe = target_runtime or target_node
            room_id = _propagated_structural_room_id(
                graph, source_probe, str(edge.get("action") or ""), target_probe
            )
            if not room_id:
                continue
            target_node["structural_room_id"] = room_id
            if target_runtime is not None:
                target_runtime["structural_room_id"] = room_id
            changed += 1
            progress = True
    return changed


# Purpose: Return structural room IDs that traversal has actually occupied.
def _observed_static_room_ids(graph: dict[str, Any]) -> set[str]:
    """Return structural room IDs that traversal has actually occupied.

    Exact per-state structural identity wins.  For older/unidentified states, a
    printed title counts only when it uniquely names one structural room.  Never
    mark every same-title room as visited: doing so erases mazes and other
    intentionally duplicated location labels from the found/unfound frontier.

    This function is on the stagnation/PATHFINDER hot path.  Build the structural
    room indexes once per call instead of rescanning every graph node for every
    saved state.  The result is identical, but runtime is O(nodes + states)
    rather than O(states * nodes) as the crawl history grows.
    """
    structural_room_ids: set[str] = set()
    printed_name_to_ids: dict[str, list[str]] = {}
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") != "room":
            continue
        room_id = str(node.get("id") or "").strip()
        if not room_id:
            continue
        structural_room_ids.add(room_id)
        printed_name = _structural_room_printed_name(node)
        if printed_name:
            printed_name_to_ids.setdefault(printed_name, []).append(room_id)

    observed: set[str] = set()
    for state in graph.get("nodes", []):
        if state.get("type") != "state":
            continue
        exact = str(state.get("structural_room_id") or "").strip()
        if exact and exact in structural_room_ids:
            observed.add(exact)
            continue
        room_name = _normalized_object_name(_room_label(str(state.get("observation") or "")))
        if not room_name:
            continue
        matches = printed_name_to_ids.get(room_name, [])
        if len(matches) == 1:
            observed.add(matches[0])
    return observed



# Purpose: Return the movement direction that would immediately undo this state's arrival.
def _arrival_reverse_direction(probe: dict[str, Any]) -> str | None:
    """Return the movement direction that would immediately undo this state's arrival.

    Frontier traversal branches from saved snapshots, so a newly reached room can
    otherwise treat the exact inverse of the arrival move as a shiny unseen exit.
    That creates wasteful pairs such as ``down`` immediately followed by ``up``.
    The inverse is not forbidden; callers merely defer it behind other available
    movement choices.
    """
    arrival = _canonical_direction_from_action(str(probe.get("arrival_action") or ""))
    inverse = {
        "north": "south", "south": "north",
        "east": "west", "west": "east",
        "northeast": "southwest", "southwest": "northeast",
        "northwest": "southeast", "southeast": "northwest",
        "up": "down", "down": "up",
        "in": "out", "out": "in",
    }
    return inverse.get(arrival or "")


# Purpose: Move the arrival inverse to the end when another direction is available.
def _defer_immediate_reverse(probe: dict[str, Any], directions: list[str]) -> list[str]:
    """Move the arrival inverse to the end when another direction is available."""
    reverse = _arrival_reverse_direction(probe)
    if not reverse or reverse not in directions or len(directions) < 2:
        return directions
    return [d for d in directions if d != reverse] + [reverse]


# Purpose: Rotate movement directions deterministically for fair frontier probing.
def _fair_direction_order(probe: dict[str, Any], directions: list[str] | tuple[str, ...]) -> list[str]:
    """Rotate movement directions deterministically for fair frontier probing.

    A single global compass order creates a systematic traversal bias: every
    room tries the same direction first.  Rotate the available directions by a
    stable hash of the semantic room plus exact world-state signature.  The
    traversal remains reproducible, while different rooms (and materially
    changed states in the same room) naturally start at different compass
    positions.
    """
    ordered: list[str] = []
    for value in directions:
        direction = str(value or "").casefold().strip()
        if direction in DIRECTIONS and direction not in ordered:
            ordered.append(direction)
    if len(ordered) < 2:
        return ordered
    room = _room_label(str(probe.get("observation") or "")).casefold().strip()
    state = str(probe.get("signature") or "").casefold().strip()
    digest = hashlib.sha256(f"{room}\n{state}".encode("utf-8")).digest()
    offset = int.from_bytes(digest[:4], "big") % len(ordered)
    return ordered[offset:] + ordered[:offset]


# Purpose: Return structurally-known objects in the exact current room not yet observed.
def _undiscovered_structural_object_frontier(graph: dict[str, Any], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Return structurally-known objects in the exact current room not yet observed.

    Structural room identity is mandatory.  Printed room names are never used
    for placement, so repeated-title mazes/canyons cannot leak objects between
    rooms.  The object table is treated as discovery guidance: a human-facing
    structural object physically beneath the current room remains frontier work
    until runtime observation/ledger evidence proves that specific object has
    been encountered.
    """
    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get("id") or "").strip()
    if not room_id:
        return []

    logistics = _ensure_logistics(graph, probe)
    discovered_ids = {
        str(rec.get("z_object_id") or "").strip()
        for rec in (logistics.get("items") or {}).values()
        if rec.get("discovered") and str(rec.get("z_object_id") or "").strip()
    }
    # Exact-state observations are equally authoritative even for fixtures and
    # other non-portable objects that are intentionally not promoted into the
    # portable-item ledger.
    observed_names = [
        _normalized_object_name(str(v or ""))
        for v in (_record_exact_state_objects(graph, probe).get("visible") or [])
        if _normalized_object_name(str(v or ""))
    ]

    ignored_names = {"class", "object", "routine", "string", "compass", "selfclass"}
    # Resolve containment ancestry with one object-number index for this whole
    # frontier calculation.  _structural_room_ancestor() intentionally remains
    # general-purpose, but calling it once per object rebuilt the same index
    # hundreds of times on every candidate-generation pass.
    by_number = {
        int(value.get("object_number")): value
        for value in graph.get("nodes", [])
        if value.get("type") == "object" and isinstance(value.get("object_number"), int)
    }

    # Purpose: Handle room ancestor for this operation.
    def room_ancestor(node: dict[str, Any]) -> dict[str, Any] | None:
        """Handle room ancestor for this stage of the Interactive Fiction pipeline."""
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

    out: list[dict[str, Any]] = []
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or str(node.get("semantic_role") or "") == "room":
            continue
        node_id = str(node.get("id") or "").strip()
        name = _normalized_object_name(str(node.get("name") or ""))
        if not node_id or not name or name.startswith("(") or name.casefold() in ignored_names:
            continue
        ancestor = room_ancestor(node)
        if str((ancestor or {}).get("id") or "").strip() != room_id:
            continue
        if node_id in discovered_ids:
            continue
        if any(_name_matches(name, observed) for observed in observed_names):
            continue
        # Suppress raw compiler scaffolding/architectural pseudo-objects while
        # retaining ordinary objects, fixtures, devices, containers, portals,
        # supporters, and characters as legitimate discovery targets.
        if _looks_structural_fixture_name(name) and str(node.get("semantic_role") or "object") == "object":
            continue
        out.append({
            "id": node_id,
            "name": name,
            "semantic_role": str(node.get("semantic_role") or "object"),
            "room_id": room_id,
        })
    return sorted(out, key=lambda v: (str(v.get("semantic_role") or "object"), str(v.get("name") or "").casefold()))


# Purpose: Parser probes for room-local objects that are still undiscovered.
def _undiscovered_structural_object_actions(
    graph: dict[str, Any],
    probe: dict[str, Any],
    frontier: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Parser probes for room-local objects that are still undiscovered.

    Callers that already computed the exact frontier may pass it through.  This
    avoids repeating the structural containment walk while preserving the same
    command generation and ordering.
    """
    actions: list[str] = []
    dictionary = set(_dictionary_words(graph))
    if frontier is None:
        frontier = _undiscovered_structural_object_frontier(graph, probe)
    for item in frontier:
        full = _acquisition_target_name(str(item.get("name") or ""))
        if not full:
            continue
        nouns = [full]
        words = re.findall(r"[a-z][a-z0-9'-]*", full.casefold())
        for word in reversed(words):
            if len(word) >= 3 and (not dictionary or word in dictionary):
                if word not in nouns:
                    nouns.append(word)
                break
        for noun in nouns:
            for command in (f"examine {noun}", f"look at {noun}"):
                if command not in actions:
                    actions.append(command)
    return actions


# Purpose: Return (unvisited, visited) structural movement actions for this room.
def _static_room_direction_frontiers(
    graph: dict[str, Any],
    probe: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Return (unvisited, visited) structural movement actions for this room.

    This is used for traversal scheduling, not topology inference.  Unvisited
    canonical neighbors must get a chance before exhaustive object-state
    experimentation can create an endless chain of new interpreter states.
    """
    room = _static_room_for_probe(graph, probe)
    if not room:
        return [], []

    observed_static_ids = _observed_static_room_ids(graph)
    room_id = str(room.get("id") or "")
    unvisited: list[str] = []
    visited: list[str] = []

    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit" or str(edge.get("from") or "") != room_id:
            continue
        direction = str(edge.get("action") or "").casefold().strip()
        if direction not in DIRECTIONS:
            continue
        bucket = visited if str(edge.get("to") or "") in observed_static_ids else unvisited
        if direction not in bucket:
            bucket.append(direction)

    unvisited_ordered = _fair_direction_order(probe, unvisited)
    visited_ordered = _fair_direction_order(probe, visited)

    # Do not let novelty immediately undo the move that reached this snapshot.
    # If the inverse arrival edge is technically unseen, defer it behind every
    # other structural direction rather than granting it the unseen-exit fast
    # lane.  It remains available after the alternatives have had their turn.
    reverse = _arrival_reverse_direction(probe)
    all_other = [d for d in (unvisited_ordered + visited_ordered) if d != reverse]
    if reverse and reverse in unvisited_ordered and all_other:
        unvisited_ordered = [d for d in unvisited_ordered if d != reverse]
        visited_ordered = [d for d in visited_ordered if d != reverse] + [reverse]
    elif reverse and reverse in visited_ordered and all_other:
        visited_ordered = _defer_immediate_reverse(probe, visited_ordered)
    return unvisited_ordered, visited_ordered

# Purpose: Directions from this exact structural room whose structural target is unseen.
def _unvisited_structural_direction_obligations(
    graph: dict[str, Any],
    probe: dict[str, Any],
    observed_static_ids: set[str] | None = None,
) -> list[str]:
    """Directions from this exact structural room whose structural target is unseen.

    This is stronger than generic direction coverage. A direction may already
    have produced *some* runtime transition from the room while the particular
    canonical neighbor on that structural edge is still undiscovered. Such an
    edge remains a geographic obligation until its exact destination room has
    been observed. Printed room titles are never used for this decision.
    """
    room = _static_room_for_probe(graph, probe)
    if not room:
        return []
    room_id = str(room.get("id") or "").strip()
    if not room_id:
        return []
    observed_static_ids = (
        set(observed_static_ids)
        if observed_static_ids is not None
        else _observed_static_room_ids(graph)
    )
    obligations: list[str] = []
    for edge in graph.get("edges", []):
        edge_type = str(edge.get("type") or "")
        if edge_type not in {"structural_exit", "structural_dynamic_exit"} or str(edge.get("from") or "") != room_id:
            continue
        destination_id = str(edge.get("to") or "").strip()
        direction = str(edge.get("action") or "").casefold().strip()
        if direction not in DIRECTIONS:
            continue

        # Routine-backed exits are canonical exploration debt even before their
        # destination is known.  Executing the direction is how the interpreter
        # resolves that topology.  Once runtime has resolved the dynamic edge,
        # the ordinary structural_exit produced from the observation owns the
        # destination-specific obligation instead.
        if edge_type == "structural_dynamic_exit":
            if bool(edge.get("resolved")):
                continue
            if _structural_exit_status(graph, edge) == "runtime_unconfirmed":
                continue
            if direction not in obligations:
                obligations.append(direction)
            continue

        if not destination_id or destination_id in observed_static_ids:
            continue
        # A deliberately orphaned structural node is diagnostic topology, not
        # playable completion pressure.  The renderer and pathfinder must agree.
        if is_guarded_orphan_room(graph, destination_id):
            continue
        if _structural_exit_status(graph, edge) == "runtime_unconfirmed":
            continue
        # A verified edge whose exact target is unseen is internally inconsistent
        # evidence; keep it owed rather than silently declaring geography closed.
        if direction not in obligations:
            obligations.append(direction)
    return _defer_immediate_reverse(probe, _fair_direction_order(probe, obligations))


# Purpose: Handle static room direction actions for this operation.
def _static_room_direction_actions(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Handle static room direction actions for this stage of the Interactive Fiction pipeline."""
    room = _static_room_for_probe(graph, probe)
    if not room:
        return []
    direction_properties = {
        int(number): str(direction)
        for number, direction in (graph.get("analysis", {}).get("static_direction_properties") or {}).items()
        if str(number).isdigit()
    }

    # Prefer structural exits that lead to rooms traversal has not observed yet.
    # The compiled Z world graph is the navigation plan; already visited loops
    # are still retained, but they should never outrank an unexplored neighbor.
    observed_static_ids = _observed_static_room_ids(graph)
    unvisited: list[str] = []
    visited: list[str] = []
    excluded_structural_directions: set[str] = set()
    room_id = str(room.get("id") or "")
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit" or str(edge.get("from") or "") != room_id:
            continue
        direction = str(edge.get("action") or "").casefold().strip()
        if direction not in DIRECTIONS:
            continue
        destination_id = str(edge.get("to") or "").strip()
        # The guarded orphan is canonical diagnostic topology, not playable
        # geography. Likewise, an edge retired after bounded direct VM attempts
        # must not re-enter generic static-direction probing through this path.
        if is_guarded_orphan_room(graph, destination_id) or _structural_exit_status(graph, edge) == "runtime_unconfirmed":
            excluded_structural_directions.add(direction)
            continue
        bucket = visited if destination_id in observed_static_ids else unvisited
        if direction not in bucket:
            bucket.append(direction)

    extra: list[str] = []
    known = set(unvisited) | set(visited) | set(excluded_structural_directions)
    for prop in room.get("properties", []):
        direction = direction_properties.get(int(prop.get("number") or 0))
        if direction and direction not in known and direction not in extra:
            extra.append(direction)
    # Preserve the important scheduling class boundary: unseen structural
    # neighbors always outrank visited loops. Fairness only rotates directions
    # *within* each class, never across it.
    ordered = (
        _fair_direction_order(probe, unvisited)
        + _fair_direction_order(probe, visited)
        + _fair_direction_order(probe, extra)
    )
    return _defer_immediate_reverse(probe, ordered)



# Purpose: Collapse structural rooms into regions separated by portal crossings.
def _derive_portal_region_graph(graph: dict[str, Any]) -> dict[str, Any]:
    """Collapse structural rooms into regions separated by portal crossings.

    Portal crossings come from three structural/runtime sources: an exit that
    explicitly carries ``via_portal``; a portal object whose compiler metadata
    names both endpoint rooms; or a runtime-proven action-gated room transition.
    Merely containing a device-like object still does not split geography. This
    graph gives pathfinding a stable notion of which side of each portal a saved
    state belongs to.
    """
    rooms = {
        str(node.get("id") or "")
        for node in graph.get("nodes", [])
        if node.get("type") == "object"
        and str(node.get("semantic_role") or "") == "room"
        and str(node.get("id") or "")
    }
    adjacency: dict[str, set[str]] = defaultdict(set)
    portal_edges: list[dict[str, Any]] = []
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit":
            continue
        src, dst = str(edge.get("from") or ""), str(edge.get("to") or "")
        if src not in rooms or dst not in rooms:
            continue
        portal_id = str(edge.get("via_portal") or edge.get("portal_id") or "").strip()
        portal_required = bool(portal_id or edge.get("portal_required"))
        if portal_required and bool(edge.get("runtime_action_gated")):
            # A later verified ordinary-direction route for the same room pair
            # proves that this command was only an alias, not a required gate.
            has_verified_direct_alternative = any(
                other.get("type") == "structural_exit"
                and not bool(other.get("runtime_action_gated"))
                and str(other.get("from") or "") == src
                and str(other.get("to") or "") == dst
                and str(other.get("action") or "").casefold().strip() in DIRECTIONS
                and _structural_exit_status(graph, other) == "verified"
                for other in graph.get("edges", []) or []
            )
            if has_verified_direct_alternative:
                portal_required = False
        if portal_required:
            portal_edges.append({
                "from_room": src,
                "to_room": dst,
                "action": str(edge.get("action") or ""),
                "portal_id": portal_id or f"action-gate:{src}:{dst}",
                "portal_name": str(edge.get("portal_name") or edge.get("action") or ""),
                "portal_basis": str(edge.get("portal_basis") or edge.get("basis") or ""),
            })
            continue
        if _structural_exit_status(graph, edge) == "runtime_unconfirmed":
            continue
        adjacency[src].add(dst)
        adjacency[dst].add(src)

    # Some Inform portal/door objects directly name both structural endpoint
    # rooms even when neither room's direction property points at the portal
    # object. That metadata is stronger than a name heuristic and must create a
    # portal boundary in its own right (bridges are a common example).
    existing_portal_pairs = {
        (str(item.get("from_room") or ""), str(item.get("to_room") or ""), str(item.get("portal_id") or ""))
        for item in portal_edges
    }
    for node in graph.get("nodes", []) or []:
        if node.get("type") != "object" or str(node.get("semantic_role") or "").casefold() != "portal":
            continue
        portal_id = str(node.get("id") or "").strip()
        connected = [f"object:{int(v)}" for v in (node.get("connected_rooms") or []) if str(v).isdigit()]
        connected = [rid for rid in connected if rid in rooms]
        if len(connected) != 2:
            continue
        a, b = connected
        pname = str(node.get("name") or "")
        for src, dst in ((a, b), (b, a)):
            key = (src, dst, portal_id)
            if key in existing_portal_pairs:
                continue
            portal_edges.append({
                "from_room": src,
                "to_room": dst,
                "action": f"cross {pname}".strip(),
                "portal_id": portal_id,
                "portal_name": pname,
                "portal_basis": "portal_object_connected_rooms",
            })
            existing_portal_pairs.add(key)
            # If a normal structural edge also linked these rooms, it must not
            # keep the regions merged; the portal metadata says the gateway is
            # the required connection.
            adjacency[src].discard(dst)
            adjacency[dst].discard(src)

    room_region: dict[str, str] = {}
    regions: list[dict[str, Any]] = []
    remaining = set(rooms)
    region_index = 0
    while remaining:
        seed = min(remaining)
        remaining.remove(seed)
        component = {seed}
        todo = [seed]
        while todo:
            cur = todo.pop()
            for nxt in adjacency.get(cur, ()):
                if nxt in remaining:
                    remaining.remove(nxt)
                    component.add(nxt)
                    todo.append(nxt)
        region_id = f"portal-region:{region_index}"
        region_index += 1
        for rid in component:
            room_region[rid] = region_id
        regions.append({"id": region_id, "rooms": sorted(component)})

    region_edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for edge in portal_edges:
        region_a = room_region.get(edge["from_room"], "")
        region_b = room_region.get(edge["to_room"], "")
        key = (
            region_a, region_b, edge["portal_id"],
            edge["from_room"], edge["to_room"],
        )
        if not region_a or not region_b or key in seen:
            continue
        seen.add(key)
        region_edges.append({
            "from": region_a,
            "to": region_b,
            **edge,
        })

    observed_rooms = _observed_static_room_ids(graph)
    for region in regions:
        member_ids = set(str(v) for v in region.get("rooms", []))
        observed_count = len(member_ids & observed_rooms)
        region["observed_rooms"] = observed_count
        region["unobserved_rooms"] = max(0, len(member_ids) - observed_count)

    # A portal-required structural connection makes both endpoint rooms portal
    # boundary rooms for region topology/presentation.  The room-role analyzer
    # still records the exact outgoing portal exits separately.
    portal_room_ids = {
        room_id
        for edge in portal_edges
        for room_id in (edge["from_room"], edge["to_room"])
        if room_id
    }

    payload = {
        "schema": "cinterforge.if.portal_regions.v1",
        "regions": regions,
        "edges": region_edges,
        "room_region": room_region,
        "portal_room_ids": sorted(portal_room_ids),
        "portal_edge_count": len(portal_edges),
    }
    graph.setdefault("analysis", {})["portal_regions"] = payload
    return payload


# Purpose: Return unresolved-room counts for every portal-separated region.
def _nonportal_unseen_region_scores(
    graph: dict[str, Any],
    observed: set[str] | None = None,
) -> dict[str, int]:
    """Return unresolved-room counts for every portal-separated region."""
    observed = set(observed or _observed_static_room_ids(graph))
    portal_regions = _derive_portal_region_graph(graph)
    unseen_playable = {
        rid for rid in portal_regions.get("room_region", {})
        if rid not in observed and not is_guarded_orphan_room(graph, rid)
    }
    scores: dict[str, int] = {}
    for region in portal_regions.get("regions", []):
        component = set(str(rid) for rid in region.get("rooms", []))
        score = len(component & unseen_playable)
        for rid in component:
            scores[rid] = score
    return scores

# Purpose: Compatibility wrapper for callers that need one room's component score.
def _nonportal_unseen_region_score(
    graph: dict[str, Any],
    room_id: str,
    observed: set[str] | None = None,
) -> int:
    """Compatibility wrapper for callers that need one room's component score."""
    return int(_nonportal_unseen_region_scores(graph, observed).get(str(room_id or ""), 0))


# Purpose: Score portal boundary rooms by unresolved geography on the far side.
def _portal_destination_opportunity_scores(
    graph: dict[str, Any],
    observed: set[str] | None = None,
) -> dict[str, int]:
    """Score portal boundary rooms by unresolved geography on the far side.

    Region membership alone undervalues the exact near-side state that can cross
    into a large still-unseen region: that state belongs to the already explored
    region until the crossing succeeds.  Project the destination region's unseen
    count back onto each directed portal boundary room so the scheduler commits
    to the gateway that can actually reach the highest-value geography.
    """
    observed = set(observed or _observed_static_room_ids(graph))
    portal_regions = _derive_portal_region_graph(graph)
    unseen_by_region: dict[str, int] = {}
    for region in portal_regions.get("regions", []):
        members = {str(rid) for rid in region.get("rooms", [])}
        unseen_by_region[str(region.get("id") or "")] = sum(
            1 for rid in members
            if rid not in observed and not is_guarded_orphan_room(graph, rid)
        )
    scores: dict[str, int] = {}
    for edge in portal_regions.get("edges", []):
        source_room = str(edge.get("from_room") or "")
        destination_region = str(edge.get("to") or "")
        score = int(unseen_by_region.get(destination_region, 0))
        if source_room and score > scores.get(source_room, 0):
            scores[source_room] = score
    return scores


# Purpose: Handle structural parent room for this operation.
def _structural_parent_room(graph: dict[str, Any], object_number: int) -> dict[str, Any] | None:
    """Handle structural parent room for this stage of the Interactive Fiction pipeline."""
    objects = _static_objects_by_number(graph)
    seen: set[int] = set()
    current = objects.get(int(object_number or 0))
    while current:
        number = int(current.get("object_number") or 0)
        if not number or number in seen:
            break
        seen.add(number)
        if current.get("semantic_role") == "room":
            return current
        parent = int(current.get("parent") or 0)
        if not parent:
            break
        current = objects.get(parent)
    return None


# Purpose: Return the canonical compass direction represented by an action.
def _canonical_direction_from_action(action: str) -> str | None:
    """Return the canonical compass direction represented by an action.

    Modified movement commands such as ``crawl west`` still verify the west
    structural edge; parser/action modifiers are runtime mechanics, not new
    topology.
    """
    aliases = {
        "n": "north", "s": "south", "e": "east", "w": "west",
        "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
        "u": "up", "d": "down",
    }
    words = re.findall(r"[a-z]+", str(action or "").casefold())
    if not words:
        return None
    first_direction = aliases.get(words[0], words[0])
    if first_direction in DIRECTIONS:
        return first_direction
    # A direction word embedded in an object-manipulation command (for example
    # ``put down food``) is not movement.  Only movement-like verbs may carry a
    # later direction token such as ``crawl west`` or ``climb down``.
    movement_verbs = DIRECTION_BEARING_MOVEMENT_VERBS
    if words[0] not in movement_verbs:
        return None
    for word in reversed(words[1:]):
        direction = aliases.get(word, word)
        if direction in DIRECTIONS:
            return direction
    return None


# Purpose: Handle structural exit runtime table for this operation.
def _structural_exit_runtime_table(graph: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Handle structural exit runtime table for this stage of the Interactive Fiction pipeline."""
    return graph.setdefault("analysis", {}).setdefault("structural_exit_runtime", {})


# Purpose: Handle structural exit key for this operation.
def _structural_exit_key(edge: dict[str, Any]) -> str:
    """Handle structural exit key for this stage of the Interactive Fiction pipeline."""
    return "|".join((
        str(edge.get("from") or ""),
        str(edge.get("action") or "").casefold().strip(),
        str(edge.get("to") or ""),
    ))


# Purpose: Handle structural exit status for this operation.
def _structural_exit_status(graph: dict[str, Any], edge: dict[str, Any]) -> str:
    """Handle structural exit status for this stage of the Interactive Fiction pipeline."""
    rec = _structural_exit_runtime_table(graph).get(_structural_exit_key(edge), {})
    if bool(rec.get("runtime_unconfirmed")):
        return "runtime_unconfirmed"
    return str(rec.get("status") or "untried")


# Purpose: Record one genuine direct try of a divergent compiled exit.
def _register_unreproduced_structural_direct_attempt(
    graph: dict[str, Any],
    edge: dict[str, Any],
    source_state_id: str,
) -> tuple[int, bool]:
    """Record one genuine direct try of a divergent compiled exit.

    Some compiled exits are state-dependent/random at runtime.  Keep their exact
    destination owed across distinct VM snapshots, but do not let an
    unreproducible compiled edge monopolize traversal forever.  Only direct
    structural-direction probes that actually reached the interpreter call this
    helper, and only divergent/no-explicit-blocker results are eligible.

    Returns ``(distinct_direct_attempts, newly_runtime_unconfirmed)``.
    """
    table = _structural_exit_runtime_table(graph)
    key = _structural_exit_key(edge)
    rec = table.setdefault(key, {
        "from": str(edge.get("from") or ""),
        "to": str(edge.get("to") or ""),
        "direction": str(edge.get("action") or ""),
        "attempts": 0,
    })
    states = rec.setdefault("direct_obligation_state_ids", [])
    state_id = str(source_state_id or "").strip()
    if state_id and state_id not in states:
        states.append(state_id)
        # Keep persisted diagnostic state bounded while retaining more than the
        # threshold needed for validation/debugging.
        if len(states) > STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT * 2:
            del states[:-STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT * 2]
    distinct = len(states)
    rec["direct_obligation_attempts"] = distinct
    rec["direct_obligation_limit"] = STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT

    # Distinct VM snapshots are the strongest evidence that a compiled exit is
    # not reproducible, but they cannot be the *only* bound.  A scheduler may
    # legitimately revisit the same semantic/material VM state while trying to
    # satisfy a hard structural obligation.  If the exit keeps producing no
    # room progress from that state, requiring 12 distinct state IDs means the
    # obligation can survive forever.  Count every genuine direct interpreter
    # attempt handled here as a second, hard safety bound.  Seed from the
    # persisted runtime attempt count so old pathological records (for example
    # 100+ identical no-change probes) retire immediately after upgrade.
    previous_total = int(rec.get("direct_obligation_total_attempts") or 0)
    persisted_runtime_attempts = int(rec.get("attempts") or 0)
    direct_total = max(previous_total, persisted_runtime_attempts) + 1
    rec["direct_obligation_total_attempts"] = direct_total

    newly_unconfirmed = False
    if (
        distinct >= STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT
        or direct_total >= STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT
    ) and not bool(rec.get("runtime_unconfirmed")):
        rec["runtime_unconfirmed"] = True
        if distinct >= STRUCTURAL_RUNTIME_UNCONFIRMED_DIRECT_LIMIT:
            reason = "compiled_destination_not_reproduced_after_distinct_direct_vm_states"
            at_attempts = distinct
        else:
            reason = "compiled_destination_not_reproduced_after_bounded_direct_attempts"
            at_attempts = direct_total
        rec["runtime_unconfirmed_reason"] = reason
        rec["runtime_unconfirmed_at_attempts"] = at_attempts
        rec["runtime_unconfirmed_distinct_states"] = distinct
        rec["runtime_unconfirmed_total_direct_attempts"] = direct_total
        newly_unconfirmed = True
    return distinct, newly_unconfirmed


# Purpose: Handle structural edge for probe action for this operation.
def _structural_edge_for_probe_action(graph: dict[str, Any], probe: dict[str, Any], action: str) -> dict[str, Any] | None:
    """Handle structural edge for probe action for this stage of the Interactive Fiction pipeline."""
    room = _static_room_for_probe(graph, probe)
    if not room:
        return None
    direction = _canonical_direction_from_action(action)
    room_id = str(room.get("id") or "")
    if not direction:
        # Some parsers express a structural direction through a traversal verb
        # (for example CLIMB <fixture>).  When the exact source room has one and
        # only one unresolved routine-backed exit, that map edge is the only
        # structural movement candidate for the command.  Associate the runtime
        # transition with that edge so its destination can be learned normally.
        words = re.findall(r"[a-z]+", str(action or "").casefold())
        head = words[0] if words else ""
        if head not in NONCOMPASS_MOVEMENT_VERBS:
            return None
        dynamics = [
            edge for edge in graph.get("edges", [])
            if edge.get("type") == "structural_dynamic_exit"
            and str(edge.get("from") or "") == room_id
            and not bool(edge.get("resolved"))
        ]
        return dynamics[0] if len(dynamics) == 1 else None
    matches = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") in {"structural_exit", "structural_dynamic_exit"}
        and str(edge.get("from") or "") == room_id
        and str(edge.get("action") or "").casefold().strip() == direction
    ]
    if not matches:
        return None
    # A resolved direct edge outranks its retained routine-backed provenance
    # edge.  Otherwise prefer the unresolved dynamic edge so a successful
    # runtime probe can resolve it.
    direct = [edge for edge in matches if edge.get("type") == "structural_exit"]
    if direct:
        return direct[0]
    dynamic = [edge for edge in matches if not edge.get("resolved")]
    return (dynamic or matches)[0]


# Purpose: Mark structural edge attempt.
def _mark_structural_edge_attempt(
    graph: dict[str, Any],
    edge: dict[str, Any],
    action: str,
    *,
    status: str,
    response: str = "",
    target_probe: dict[str, Any] | None = None,
) -> None:
    """Handle mark structural edge attempt for this stage of the Interactive Fiction pipeline."""
    table = _structural_exit_runtime_table(graph)
    key = _structural_exit_key(edge)
    rec = table.setdefault(key, {
        "from": str(edge.get("from") or ""),
        "to": str(edge.get("to") or ""),
        "direction": str(edge.get("action") or ""),
        "attempts": 0,
    })
    rec["attempts"] = int(rec.get("attempts") or 0) + 1
    rec["status"] = status
    rec["last_action"] = action
    rec["last_response"] = str(response or "")[:1000]
    if target_probe is not None:
        target_room = _static_room_for_probe(graph, target_probe)
        rec["actual_target"] = str((target_room or {}).get("id") or "")
        rec["actual_target_name"] = str((target_room or {}).get("name") or _room_label(str(target_probe.get("observation") or "")))


# Purpose: Remember a dynamic structural transition whose exact destination room is not identified yet.
def _remember_pending_dynamic_structural_exit(
    graph: dict[str, Any],
    edge: dict[str, Any],
    source_probe: dict[str, Any],
    target_probe: dict[str, Any],
    *,
    action: str,
    response: str = "",
) -> None:
    """Remember a successful routine-backed transition until map evidence identifies its target.

    The runtime state signature is only a rendezvous key; it is never treated as
    a room identity.  Once later navigation evidence identifies that saved state
    as an exact structural room object, the pending edge is promoted into the
    canonical structural map.
    """
    target_signature = str(target_probe.get("signature") or "").strip()
    source_room = _static_room_for_probe(graph, source_probe)
    source_id = str((source_room or {}).get("id") or "")
    if not target_signature or not source_id or edge.get("type") != "structural_dynamic_exit":
        return
    pending = graph.setdefault("analysis", {}).setdefault("pending_dynamic_exit_targets", [])
    routine_address = edge.get("routine_address")
    edge_action = str(edge.get("action") or "").casefold().strip()
    for rec in pending:
        if (
            str(rec.get("target_signature") or "") == target_signature
            and str(rec.get("from") or "") == source_id
            and str(rec.get("edge_action") or "") == edge_action
        ):
            rec.update({
                "command": str(action or ""),
                "response": str(response or "")[:1000],
                "routine_address": routine_address,
                "resolved": False,
            })
            return
    pending.append({
        "target_signature": target_signature,
        "from": source_id,
        "edge_action": edge_action,
        "routine_address": routine_address,
        "command": str(action or ""),
        "response": str(response or "")[:1000],
        "resolved": False,
    })


# Purpose: Reconcile a duplicate-title runtime state to one exact structural room using the existing map.
def _reconcile_structural_room_from_exit_evidence(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    target_probe: dict[str, Any],
    *,
    response: str = "",
) -> tuple[str, dict[str, Any] | None, bool]:
    """Identify an unresolved room from its observed exits, then update a pending dynamic map edge.

    This is intentionally not a maze subsystem or a persistent belief state.
    It is ordinary map reconciliation: when several structural rooms print the
    same title, compare the runtime-proven exit behavior of this exact saved
    state with those already-recovered room objects.  Commit only when exactly
    one structural room matches all evidence.
    """
    exact = str(source_probe.get("structural_room_id") or "").strip()
    direction = _canonical_direction_from_action(action)
    failed = bool(response and _response_indicates_failure(response))

    if exact and _structural_room_by_id(graph, exact) is not None:
        # Magic Compass identity is resolved immediately before this generic
        # duplicate-title reconciler.  Never run a second, title-only identity
        # system over the same guarded room: CCA has two independent compiler
        # families that both print "Maze", and the generic matcher can otherwise
        # widen a proven MazeRoom family back into MazeRoom+DiffmazeRoom.
        if is_magic_compass_room_id(graph, exact):
            return exact, None, False
        return exact, None, False

    # An unresolved guarded state already carries the Compass' finite candidate
    # set.  It is deliberately not eligible for ordinary duplicate-title
    # reconciliation; the Compass alone owns narrowing and continuity until one
    # exact structural room remains.
    if source_probe.get("magic_compass_candidates"):
        return "", None, False

    source_title = _probe_room_printed_name(source_probe)
    if not direction or not source_title:
        return "", None, False
    candidates = [
        room for room in graph.get("nodes", [])
        if room.get("type") == "object"
        and room.get("semantic_role") == "room"
        and _structural_room_printed_name(room) == source_title
    ]
    if len(candidates) < 2:
        return "", None, False

    target_title = _probe_room_printed_name(target_probe)
    evidence_table = graph.setdefault("analysis", {}).setdefault("runtime_room_exit_identity_evidence", {})
    state_key = str(source_probe.get("signature") or "").strip()
    if not state_key:
        return "", None, False
    rec = evidence_table.setdefault(state_key, {
        "printed_room": source_title,
        "evidence": [],
        "resolved_room_id": "",
    })
    evidence_row = {
        "direction": direction,
        "outcome": "failed" if failed else "moved",
        "target_printed_room": "" if failed else target_title,
    }
    if evidence_row not in rec["evidence"]:
        rec["evidence"].append(evidence_row)

    def hard_edges(room_id: str, wanted_direction: str) -> list[dict[str, Any]]:
        return [
            edge for edge in graph.get("edges", [])
            if edge.get("type") == "structural_exit"
            and str(edge.get("from") or "") == room_id
            and str(edge.get("action") or "").casefold().strip() == wanted_direction
            # Room-identity reconciliation must use the compiler-decoded
            # direction topology, not traversal-correlated object-reference
            # guesses.  The latter are useful only as a fallback when compiler
            # semantics are unknown; using them here can make a guessed edge
            # self-confirm a wrong identity in duplicate-title rooms.
            and str(edge.get("basis") or "") in {"z_room_property", "z_room_property_via_portal", "z_portal_reverse_connection"}
            and _structural_room_by_id(graph, str(edge.get("to") or "")) is not None
        ]

    matching: list[dict[str, Any]] = []
    for room in candidates:
        room_id = str(room.get("id") or "")
        compatible = True
        for observed in rec.get("evidence", []):
            observed_direction = str(observed.get("direction") or "")
            exits = hard_edges(room_id, observed_direction)
            if observed.get("outcome") == "failed":
                # Only direct object-reference exits are strong enough to make a
                # failed runtime move contradictory. Routine-backed/conditional
                # exits are intentionally excluded by hard_edges().
                if exits:
                    compatible = False
                    break
                continue
            observed_target_title = str(observed.get("target_printed_room") or "")
            if not exits:
                compatible = False
                break
            if observed_target_title:
                destination_titles = {
                    _structural_room_printed_name(_structural_room_by_id(graph, str(edge.get("to") or "")))
                    for edge in exits
                }
                if observed_target_title not in destination_titles:
                    compatible = False
                    break
        if compatible:
            matching.append(room)

    if len(matching) != 1:
        rec["candidate_room_ids"] = [str(room.get("id") or "") for room in matching]
        return "", None, False

    resolved_id = str(matching[0].get("id") or "")
    source_probe["structural_room_id"] = resolved_id
    rec["resolved_room_id"] = resolved_id
    rec["candidate_room_ids"] = [resolved_id]
    rec["resolution_basis"] = "runtime_exit_profile_matches_structural_map"

    promoted: dict[str, Any] | None = None
    topology_changed = False
    for pending in graph.setdefault("analysis", {}).setdefault("pending_dynamic_exit_targets", []):
        if bool(pending.get("resolved")) or str(pending.get("target_signature") or "") != state_key:
            continue
        dynamic = next((
            edge for edge in graph.get("edges", [])
            if edge.get("type") == "structural_dynamic_exit"
            and str(edge.get("from") or "") == str(pending.get("from") or "")
            and str(edge.get("action") or "").casefold().strip() == str(pending.get("edge_action") or "")
            and (
                pending.get("routine_address") is None
                or edge.get("routine_address") == pending.get("routine_address")
            )
        ), None)
        if dynamic is None:
            continue
        if (
            is_magic_compass_room_id(graph, str(dynamic.get("from") or ""))
            or is_magic_compass_room_id(graph, resolved_id)
        ):
            # A routine-backed transition touching a Magic Compass room is runtime
            # location evidence, not a durable direct edge.  CCA's stalactite is
            # the canonical example: its down routine randomly returns one of
            # several MazeRoom objects.  Freezing the first observed destination
            # into the map makes every later entry look like a topology failure.
            pending["resolved"] = True
            pending["resolved_to"] = resolved_id
            pending["transient_only"] = True
            break
        dynamic["resolved"] = True
        dynamic["resolved_to"] = resolved_id
        dynamic["resolved_to_name"] = str(matching[0].get("name") or "")
        dynamic["resolution_basis"] = "runtime_exit_profile_matches_structural_map"
        dynamic["resolution_action"] = str(pending.get("command") or "")
        dynamic["resolution_response"] = str(pending.get("response") or "")[:1000]
        direct = next((
            edge for edge in graph.get("edges", [])
            if edge.get("type") == "structural_exit"
            and str(edge.get("from") or "") == str(dynamic.get("from") or "")
            and str(edge.get("to") or "") == resolved_id
            and str(edge.get("action") or "").casefold().strip() == str(dynamic.get("action") or "").casefold().strip()
        ), None)
        if direct is None:
            direct = {
                "from": str(dynamic.get("from") or ""),
                "to": resolved_id,
                "type": "structural_exit",
                "speculative": True,
                "action": str(dynamic.get("action") or ""),
                "property_number": dynamic.get("property_number"),
                "routine_address": dynamic.get("routine_address"),
                "basis": "runtime_resolved_dynamic_exit",
                "runtime_resolved_dynamic_exit": True,
                "dynamic_edge_provenance": _structural_exit_key(dynamic),
            }
            graph.setdefault("edges", []).append(direct)
            topology_changed = True
        promoted = direct
        pending["resolved"] = True
        pending["resolved_to"] = resolved_id
        break

    if promoted is not None:
        graph.setdefault("analysis", {})["runtime_resolved_dynamic_exit_count"] = sum(
            1 for edge in graph.get("edges", [])
            if edge.get("type") == "structural_exit" and edge.get("runtime_resolved_dynamic_exit")
        )
    return resolved_id, promoted, topology_changed


# Purpose: Promote a proven routine-backed exit into canonical room topology.
def _resolve_dynamic_structural_exit(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    target_probe: dict[str, Any],
    *,
    response: str = "",
) -> tuple[dict[str, Any] | None, bool]:
    """Promote a proven routine-backed exit into canonical room topology.

    The original ``structural_dynamic_exit`` remains in the raw graph as
    provenance, but gains ``resolved_to`` metadata.  A normal
    ``structural_exit`` is added for planners/renderers so future traversal
    treats the learned destination exactly like a statically decoded exit.
    """
    source_room = _static_room_for_probe(graph, source_probe)
    target_room = _static_room_for_probe(graph, target_probe)
    if not source_room or not target_room:
        return None, False
    source_id = str(source_room.get("id") or "")
    direction = _canonical_direction_from_action(action)
    if not direction:
        words = re.findall(r"[a-z]+", str(action or "").casefold())
        head = words[0] if words else ""
        dynamics = [
            edge for edge in graph.get("edges", [])
            if edge.get("type") == "structural_dynamic_exit"
            and str(edge.get("from") or "") == source_id
            and not bool(edge.get("resolved"))
        ]
        if head in NONCOMPASS_MOVEMENT_VERBS and len(dynamics) == 1:
            direction = str(dynamics[0].get("action") or "").casefold().strip()
    if not direction:
        return None, False
    target_id = str(target_room.get("id") or "")
    if not source_id or not target_id or source_id == target_id:
        return None, False

    # The Magic Compass guards memory, not movement.  A successful runtime move
    # from one of its rooms is usable as immediate state evidence, but it may not
    # resolve or manufacture durable outbound topology.
    if is_magic_compass_room_id(graph, source_id):
        return None, False

    dynamics = [
        edge for edge in graph.get("edges", [])
        if edge.get("type") == "structural_dynamic_exit"
        and str(edge.get("from") or "") == source_id
        and str(edge.get("action") or "").casefold().strip() == direction
    ]
    if not dynamics:
        return None, False

    # Do not collapse a routine-backed entry into a Magic Compass family onto
    # whichever exact room happened to be observed first.  The structural routine
    # remains the durable edge; this execution's exact target belongs only to the
    # runtime state.
    if is_magic_compass_room_id(graph, target_id):
        return None, False

    dynamic = next((edge for edge in dynamics if not edge.get("resolved")), dynamics[0])
    dynamic["resolved"] = True
    dynamic["resolved_to"] = target_id
    dynamic["resolved_to_name"] = str(target_room.get("name") or "")
    dynamic["resolution_basis"] = "runtime_proven_transition"
    dynamic["resolution_action"] = action
    dynamic["resolution_response"] = str(response or "")[:1000]

    for edge in graph.get("edges", []):
        if (edge.get("type") == "structural_exit"
                and str(edge.get("from") or "") == source_id
                and str(edge.get("to") or "") == target_id
                and str(edge.get("action") or "").casefold().strip() == direction):
            edge.setdefault("runtime_resolved_dynamic_exit", True)
            edge.setdefault("routine_address", dynamic.get("routine_address"))
            return edge, False

    promoted = {
        "from": source_id,
        "to": target_id,
        "type": "structural_exit",
        "action": direction,
        "speculative": True,
        "property_number": dynamic.get("property_number"),
        "routine_address": dynamic.get("routine_address"),
        "basis": "runtime_resolved_dynamic_exit",
        "runtime_resolved_dynamic_exit": True,
        "dynamic_edge_provenance": _structural_exit_key(dynamic),
    }
    graph.setdefault("edges", []).append(promoted)
    graph.setdefault("analysis", {})["runtime_resolved_dynamic_exit_count"] = sum(
        1 for edge in graph.get("edges", [])
        if edge.get("type") == "structural_exit" and edge.get("runtime_resolved_dynamic_exit")
    )
    return promoted, True


# Purpose: Mark structural exit attempt.
def _mark_structural_exit_attempt(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    action: str,
    *,
    status: str,
    response: str = "",
    target_probe: dict[str, Any] | None = None,
) -> None:
    """Handle mark structural exit attempt for this stage of the Interactive Fiction pipeline."""
    edge = _structural_edge_for_probe_action(graph, source_probe, action)
    if not edge:
        return
    _mark_structural_edge_attempt(
        graph, edge, action, status=status, response=response, target_probe=target_probe
    )


# Purpose: Shortest structural route constrained entirely to already-found rooms.
def _observed_structural_path_actions(
    graph: dict[str, Any], start_room_id: str, target_room_id: str, observed: set[str]
) -> list[str]:
    """Shortest structural route constrained entirely to already-found rooms.

    This is the critical anti-teleport invariant for canonical frontier
    planning: the planner may use the full graph to choose a boundary target,
    but it may not route *through* an unfound room to reach that boundary.
    """
    if not start_room_id or not target_room_id or start_room_id == target_room_id:
        return []
    if start_room_id not in observed or target_room_id not in observed:
        return []
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit":
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        action = str(edge.get("action") or "").casefold().strip()
        if src not in observed or dst not in observed or action not in DIRECTIONS:
            continue
        adjacency.setdefault(src, []).append((dst, action))
    q: deque[tuple[str, list[str]]] = deque([(start_room_id, [])])
    seen = {start_room_id}
    while q:
        room_id, actions = q.popleft()
        for nxt, action in adjacency.get(room_id, []):
            if nxt in seen:
                continue
            path = actions + [action]
            if nxt == target_room_id:
                return path
            seen.add(nxt)
            q.append((nxt, path))
    return []


# Purpose: Return True only for ordinary compass/in/out navigation commands.
def _is_plain_direction_command(action: str) -> bool:
    """Return True only for ordinary compass/in/out navigation commands.

    A command such as ``west`` or ``go west`` is ordinary navigation.  A
    command such as ``crawl west``, ``enter grate`` or ``cross bridge`` is not:
    even when it contains a direction word, it expresses an action-gated
    traversal and must remain distinguishable from the compass edge.
    """
    words = re.findall(r"[a-z]+", str(action or "").casefold())
    aliases = {
        "n": "north", "s": "south", "e": "east", "w": "west",
        "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
        "u": "up", "d": "down",
    }
    if len(words) == 1:
        return aliases.get(words[0], words[0]) in DIRECTIONS
    if len(words) == 2 and words[0] == "go":
        return aliases.get(words[1], words[1]) in DIRECTIONS
    return False


# Purpose: Conservatively identify commands whose purpose is room traversal.
def _looks_like_action_gated_navigation(action: str) -> bool:
    """Conservatively identify commands whose purpose is room traversal.

    This deliberately excludes arbitrary puzzle verbs that happen to cause a
    room change as a side effect.  Runtime proof plus a movement verb is the
    evidence used to promote a non-compass transition into portal topology.
    """
    words = re.findall(r"[a-z]+", str(action or "").casefold())
    if not words or _is_plain_direction_command(action):
        return False
    return words[0] in MOVEMENT_ACTION_VERBS


# Purpose: Promote a proven non-compass traversal into structural portal topology.
def _remember_runtime_action_gated_portal_edge(
    graph: dict[str, Any], src: str, dst: str, command: str
) -> bool:
    """Promote a proven non-compass traversal into structural portal topology.

    We only do this when there is no *verified ordinary direction* already
    proving the same room pair.  This prevents aliases such as ``go road`` or
    ``enter building`` from inventing portal boundaries when normal navigation
    already traverses the same connection.  If the direct edge is merely
    compiled/untried, the runtime action edge is retained as action-gated
    evidence; later verification of the ordinary edge can make derivation treat
    the pair as non-portal.
    """
    command = re.sub(r"\s+", " ", str(command or "")).strip()
    if not src or not dst or src == dst or not _looks_like_action_gated_navigation(command):
        return False

    for edge in graph.get("edges", []) or []:
        if edge.get("type") != "structural_exit":
            continue
        if str(edge.get("from") or "") != src or str(edge.get("to") or "") != dst:
            continue
        if bool(edge.get("runtime_action_gated")):
            continue
        direct_action = str(edge.get("action") or "").casefold().strip()
        if direct_action in DIRECTIONS and _structural_exit_status(graph, edge) == "verified":
            return False

    existing = next((
        edge for edge in graph.get("edges", []) or []
        if edge.get("type") == "structural_exit"
        and str(edge.get("from") or "") == src
        and str(edge.get("to") or "") == dst
        and bool(edge.get("runtime_action_gated"))
    ), None)
    if existing is not None:
        variants = existing.setdefault("action_variants", [])
        if command not in variants:
            variants.append(command)
        existing["verified_count"] = int(existing.get("verified_count") or 1) + 1
        return False

    graph.setdefault("edges", []).append({
        "from": src,
        "to": dst,
        "type": "structural_exit",
        "action": command,
        "basis": "runtime_action_gated_transition",
        "runtime_action_gated": True,
        "portal_required": True,
        "portal_basis": "runtime_proven_non_compass_navigation",
        "portal_id": f"action-gate:{src}:{dst}",
        "portal_name": command,
        "action_variants": [command],
        "verified_count": 1,
    })
    return True


# Purpose: Persist one runtime-proven room-to-room navigation hop.
def _remember_proven_room_transition(
    graph: dict[str, Any],
    source_probe: dict[str, Any],
    target_probe: dict[str, Any],
    *,
    action: str,
    source_state_id: str,
    target_state_id: str,
) -> None:
    """Persist one runtime-proven room-to-room navigation hop.

    Static/Z-machine topology tells us where an exit *may* lead.  This table is
    deliberately stricter: entries exist only after the interpreter has
    successfully executed the command from an exact saved state.  It is the
    crawler's reusable memory for how to get back to already reached rooms.
    """
    src_room = _static_room_for_probe(graph, source_probe)
    dst_room = _static_room_for_probe(graph, target_probe)
    src = str((src_room or {}).get("id") or "")
    dst = str((dst_room or {}).get("id") or "")
    command = re.sub(r"\s+", " ", str(action or "")).strip()
    if not src or not dst or src == dst or not command:
        return
    topology_changed = _remember_runtime_action_gated_portal_edge(graph, src, dst, command)
    if topology_changed:
        graph.setdefault("analysis", {})["runtime_action_gated_portal_count"] = sum(
            1 for edge in graph.get("edges", []) or []
            if edge.get("type") == "structural_exit" and bool(edge.get("runtime_action_gated"))
        )
    routes = graph.setdefault("analysis", {}).setdefault("proven_room_routes", [])
    inventory_before = sorted(_normalized_object_name(x) for x in _inventory_object_phrases(str(source_probe.get("inventory_text") or "")))
    inventory_after = sorted(_normalized_object_name(x) for x in _inventory_object_phrases(str(target_probe.get("inventory_text") or "")))
    for rec in routes:
        if rec.get("from") == src and rec.get("to") == dst and rec.get("command") == command:
            rec.update({
                "source_state_id": source_state_id,
                "target_state_id": target_state_id,
                "inventory_before": inventory_before,
                "inventory_after": inventory_after,
                "verified_count": int(rec.get("verified_count") or 1) + 1,
            })
            return
    routes.append({
        "from": src,
        "to": dst,
        "command": command,
        "source_state_id": source_state_id,
        "target_state_id": target_state_id,
        "inventory_before": inventory_before,
        "inventory_after": inventory_after,
        "verified_count": 1,
    })


# Purpose: Canonical directions already proven to leave this room successfully.
def _proven_successful_room_directions(graph: dict[str, Any], probe: dict[str, Any]) -> set[str]:
    """Canonical directions already proven to leave this room successfully.

    Direction coverage is a discovery obligation, not a navigation replay
    obligation. Once a canonical direction has produced a proven room-to-room
    transition from this room, later saved states in the same room do not need
    to spend their pre-puzzle direction gate replaying it. Directions that have
    only failed remain unresolved and therefore remain eligible in every *new*
    saved VM state for the room, where changed inventory/puzzle state may make
    them work.
    """
    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get("id") or "")
    if not room_id:
        return set()
    result: set[str] = set()
    for rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
        if str(rec.get("from") or "") != room_id:
            continue
        direction = _canonical_direction_from_action(str(rec.get("command") or ""))
        if direction in DIRECTIONS:
            result.add(direction)
    return result


# Purpose: Shortest route using only interpreter-proven room transitions.
def _proven_room_path_actions(graph: dict[str, Any], start_room_id: str, target_room_id: str) -> list[str]:
    """Shortest route using only interpreter-proven room transitions."""
    if not start_room_id or not target_room_id or start_room_id == target_room_id:
        return []
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for rec in graph.get("analysis", {}).get("proven_room_routes", []):
        src = str(rec.get("from") or "")
        dst = str(rec.get("to") or "")
        command = re.sub(r"\s+", " ", str(rec.get("command") or "")).strip()
        if src and dst and command:
            adjacency.setdefault(src, []).append((dst, command))
    return bfs_actions(start_room_id, target_room_id, adjacency)


# Purpose: Canonical work crossing the found/unfound boundary.
def _canonical_boundary_edges(graph: dict[str, Any], observed: set[str]) -> list[dict[str, Any]]:
    """Canonical work crossing the found/unfound boundary.

    Unresolved routine-backed exits are boundary work even though their
    destination is not known yet: their source room is proven reachable and
    executing that canonical direction is precisely how the destination is
    learned.
    """
    result = []
    for edge in graph.get("edges", []):
        etype = str(edge.get("type") or "")
        if etype not in {"structural_exit", "structural_dynamic_exit"}:
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        direction = str(edge.get("action") or "").casefold().strip()
        if src not in observed or direction not in DIRECTIONS:
            continue
        if etype == "structural_dynamic_exit":
            if not edge.get("resolved"):
                result.append(edge)
        elif dst not in observed:
            # runtime_unconfirmed is a terminal *planning* state, not deletion.
            # Keep the edge/node in canonical output and diagnostics, but do not
            # advertise it as actionable found/unfound boundary work after the
            # bounded direct-runtime proof failed.
            if _structural_exit_status(graph, edge) != "runtime_unconfirmed":
                result.append(edge)
    return result


# Purpose: Return the first-direction candidates on the shortest structural path.
def _structural_path_actions(graph: dict[str, Any], start_room_id: str, target_room_id: str) -> list[str]:
    """Return the first-direction candidates on the shortest structural path."""
    if not start_room_id or not target_room_id or start_room_id == target_room_id:
        return []
    adjacency: dict[str, list[tuple[str, str]]] = {}
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit":
            continue
        action = str(edge.get("action") or "").casefold().strip()
        if action not in DIRECTIONS:
            continue
        adjacency.setdefault(str(edge.get("from") or ""), []).append((str(edge.get("to") or ""), action))
    return bfs_actions(start_room_id, target_room_id, adjacency)


# Purpose: Return Z objects that are plausible portable light sources.
def _structural_light_sources(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return Z objects that are plausible portable light sources.

    Do not trust one compiler attribute in isolation: classic Inform games can
    represent a lamp with custom class/attribute behavior.  Use the Z object's
    short name plus embedded printable property strings as structural evidence.
    """
    results: list[tuple[int, dict[str, Any]]] = []
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        texts: list[str] = []
        for prop in node.get("properties", []):
            for item in prop.get("interpretations", []):
                if item.get("kind") == "packed_string_candidate" and item.get("text"):
                    texts.append(str(item.get("text")))
        evidence = (name + " " + " ".join(texts)).casefold()
        score = 0
        if any(word in name for word in NAVIGATION_LIGHT_SOURCE_NOUNS):
            score += 10
        if re.search(STATIC_LIGHT_EVIDENCE_PATTERN, evidence):
            score += 4
        attrs = set(node.get("attributes") or [])
        if "light" in attrs or "switchable" in attrs:
            score += 4
        # A bare compiler ``light`` attribute is not enough by itself. Some
        # story binaries reuse/encode attributes in ways that make doors and
        # treasures look luminous. Require lexical/prose evidence or runtime
        # portability before treating the object as a navigation light source.
        if score >= 8 or bool(node.get("runtime_portable_proven")) and score:
            parent_room = _structural_parent_room(graph, int(node.get("object_number") or 0))
            copy = dict(node)
            copy["light_source_score"] = score
            copy["parent_room_id"] = str((parent_room or {}).get("id") or "")
            results.append((score, copy))
    results.sort(key=lambda pair: (-pair[0], int(pair[1].get("object_number") or 0)))
    return [node for _, node in results]


# Purpose: Merge structural and runtime evidence into generic portable-light profiles.
def _light_capability_profiles(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Return evidence-backed light providers without assuming a particular noun.

    Static story structure tells us where candidate objects originate; runtime
    illumination/power memory tells us whether a source is active, depleted, or
    dependency-bound.  Runtime inventory evidence is authoritative for
    portability, even when the compiler initially classified the object as a
    fixture/device.
    """
    illumination = ((graph.get("analysis") or {}).get("illumination_memory") or {}).get("sources") or {}
    power = ((graph.get("analysis") or {}).get("power_memory") or {}).get("devices") or {}
    logistics = (graph.get("logistics") or {}).get("items") or {}
    structural = _structural_light_sources(graph)
    profiles: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(name: str, base: dict[str, Any] | None = None) -> None:
        normalized = _normalized_object_name(name)
        key = normalized.casefold()
        if not normalized or key in seen:
            return
        seen.add(key)
        light_memory = next((dict(v) for k, v in illumination.items() if _name_matches(str(v.get("name") or k), normalized)), {})
        power_memory = next((dict(v) for k, v in power.items() if _name_matches(str(v.get("name") or k), normalized)), {})
        ledger = next((dict(v) for v in logistics.values() if _name_matches(str(v.get("name") or ""), normalized)), {})
        profile = dict(base or {})
        profile.update({
            "name": normalized,
            "state": str(light_memory.get("state") or "unknown"),
            "powered": str(light_memory.get("powered") or power_memory.get("power_state") or "unknown"),
            "fuel_state": str(light_memory.get("fuel_state") or "unknown"),
            "required_items": list(dict.fromkeys([
                *[str(v) for v in light_memory.get("required_items", []) or [] if str(v)],
                *[str(v) for v in power_memory.get("required_power_items", []) or [] if str(v)],
            ])),
            "required_power_capabilities": list(power_memory.get("required_power_capabilities", []) or []),
            "activation_commands": list(light_memory.get("activation_commands", []) or []),
            "runtime_portable": bool(ledger.get("portable") is True or ledger.get("status") in {"inventory", "contained", "cache"}),
            "provides_light": bool(light_memory.get("provides_light", True)),
        })
        profiles.append(profile)

    for row in structural:
        add(str(row.get("name") or ""), row)
    for key, row in illumination.items():
        name = str(row.get("name") or key)
        evidence_text = " ".join(str(ev.get("response") or "") for ev in row.get("evidence", []) or []).casefold()
        runtime_confirmed = (
            str(row.get("state") or "").casefold() in {"lit", "unlit"}
            or any(term in evidence_text for term in ILLUMINATION_EVIDENCE_TERMS)
            or any(word in name.casefold() for word in LIGHT_NOUNS)
        )
        if runtime_confirmed:
            add(name)
    profiles.sort(key=lambda row: (-int(row.get("light_source_score") or 0), str(row.get("name") or "").casefold()))
    return profiles


# Purpose: Score how usable the exact state's carried illumination capability is.
def _probe_light_capability_score(graph: dict[str, Any], probe: dict[str, Any]) -> int:
    """Return 0..4 for absent, depleted, usable, activated carried light."""
    inventory = [_normalized_object_name(x) for x in _inventory_object_phrases(str(probe.get("inventory_text") or ""))]
    if not inventory:
        return 0
    raw_inventory = re.sub(r"\s+", " ", str(probe.get("inventory_text") or "")).casefold()
    best = 0
    for source in _light_capability_profiles(graph):
        name = _normalized_object_name(str(source.get("name") or ""))
        if not name or not any(_name_matches(name, item) for item in inventory):
            continue
        powered = str(source.get("powered") or "unknown").casefold()
        fuel = str(source.get("fuel_state") or "unknown").casefold()
        score = 1 if powered == "depleted" or fuel == "depleted" else 2
        if str(source.get("state") or "").casefold() == "lit":
            score = max(score, 4)
        elif name.casefold() in raw_inventory:
            pos = raw_inventory.find(name.casefold())
            window = raw_inventory[pos:pos + len(name) + 120]
            if any(marker in window for marker in LIT_STATE_PHRASES) or re.search(r"\b(lit|on)\b", window):
                score = max(score, 4)
        best = max(best, score)
    return best


# Purpose: Whether discovered world evidence says portable light remains strategically relevant.
def _portable_light_still_needed(graph: dict[str, Any]) -> bool:
    """Return True once darkness/light-gated exploration is known to exist."""
    analysis = graph.get("analysis") or {}
    if any(
        str(row.get("kind") or "") == "darkness" and not bool(row.get("resolved"))
        for row in analysis.get("active_constraints", []) or []
    ):
        return True
    mission = analysis.get("darkness_recovery_mission") or {}
    if str(mission.get("status") or "") == "active":
        return True
    rooms = ((analysis.get("illumination_memory") or {}).get("rooms") or {}).values()
    return any(str(row.get("requirement") or "") in {"requires_light", "state_dependent"} for row in rooms)


# Purpose: Return parser-safe activation and resource-restoration actions for a carried light.
def _carried_light_readiness_actions(graph: dict[str, Any], probe: dict[str, Any], source: dict[str, Any]) -> list[str]:
    """Build generic activation/replenishment actions from learned capabilities."""
    name = _normalized_object_name(str(source.get("name") or ""))
    if not name:
        return []
    inventory = [_normalized_object_name(v) for v in _inventory_names(probe)]
    actions: list[str] = []

    def add(command: str) -> None:
        command = re.sub(r"\s+", " ", str(command or "")).strip()
        if command and command not in actions:
            actions.append(command)

    # Learned successful commands are strongest evidence.
    for command in source.get("activation_commands", []) or []:
        add(str(command))

    # Power memory can supply battery replacement actions without knowing the
    # story's lamp/flashlight noun in advance.
    power_actions, _ = powered_device_actions(graph, inventory, lambda verb: _verb_is_supported(graph, verb))
    for command in power_actions:
        if name.casefold() in command.casefold():
            add(command)

    # Runtime-learned dependencies (oil, matches, batteries, fuel, etc.) are
    # attempted with a small parser-safe family rather than a noun-specific rule.
    for required in source.get("required_items", []) or []:
        required_name = _normalized_object_name(str(required))
        if not required_name or not any(_name_matches(required_name, item) for item in inventory):
            continue
        for head, command in (
            ("put", f"put {required_name} in {name}"),
            ("use", f"use {required_name} on {name}"),
            ("fill", f"fill {name} with {required_name}"),
        ):
            if _verb_is_supported(graph, head):
                add(command)

    for head, command in (
        ("turn", f"turn on {name}"),
        ("switch", f"switch on {name}"),
        ("light", f"light {name}"),
        ("ignite", f"ignite {name}"),
        ("use", f"use {name}"),
    ):
        if _verb_is_supported(graph, head):
            add(command)
    return actions[:12]


# Purpose: Return True once the interpreter has ever traversed this blocked edge.
def _darkness_constraint_has_proven_success(graph: dict[str, Any], constraint: dict[str, Any]) -> bool:
    """Return True once the interpreter has ever traversed this blocked edge.

    Darkness is state/capability evidence, not permanent topology.  Saved VM
    snapshots may preserve an old unlit version of a room long after another
    snapshot successfully crossed the same edge with a lamp.  A proven
    room-to-room transition therefore retires the old global darkness puzzle
    while the exact old snapshot remains free to rediscover darkness locally.
    """
    src = str(constraint.get("source_room_id") or "").strip()
    blocked = _canonical_direction_from_action(str(constraint.get("blocked_action") or ""))
    if not src or blocked not in DIRECTIONS:
        return False
    for rec in graph.get("analysis", {}).get("proven_room_routes", []) or []:
        if str(rec.get("from") or "").strip() != src:
            continue
        if _canonical_direction_from_action(str(rec.get("command") or "")) == blocked:
            return True
    return False


# Purpose: Whether this exact saved VM state is carrying a known light source.
def _probe_has_portable_light(graph: dict[str, Any], probe: dict[str, Any]) -> bool:
    """Whether this exact saved VM state is carrying a known light source."""
    inventory = [_normalized_object_name(x) for x in _inventory_object_phrases(str(probe.get("inventory_text") or ""))]
    if not inventory:
        return False
    for source in _light_capability_profiles(graph):
        light_name = _normalized_object_name(str(source.get("name") or ""))
        if light_name and any(_name_matches(light_name, item) for item in inventory):
            return True
    return False


# Purpose: Return carried light sources that the interpreter says are active now.
def _probe_active_portable_light_names(graph: dict[str, Any], probe: dict[str, Any]) -> list[str]:
    """Return carried light sources that the interpreter says are active now.

    This is deliberately stricter than merely carrying a lamp.  Inverse-state
    exploration should only extinguish/drop a capability that is demonstrably
    active in this exact VM snapshot.
    """
    raw = re.sub(r"\s+", " ", str(probe.get("inventory_text") or "")).casefold()
    if not raw:
        return []
    active_markers = LIT_STATE_PHRASES
    results: list[str] = []
    for source in _light_capability_profiles(graph):
        name = _normalized_object_name(str(source.get("name") or ""))
        if not name or name not in raw:
            continue
        pos = raw.find(name)
        window = raw[pos:pos + len(name) + 100] if pos >= 0 else ""
        if any(marker in window for marker in active_markers) or re.search(r"\blit\b", window):
            if name not in results:
                results.append(name)
    return results


# Purpose: Return parser-supported actions that suppress currently active portable light.
def _light_suppression_actions_for_probe(
    graph: dict[str, Any], probe: dict[str, Any]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Return bounded, evidence-grounded ways to suppress active carried light.

    This helper does not decide *whether* darkness is required.  That decision
    belongs to illumination evidence / the Lightness Puzzle.  Keeping command
    construction separate prevents generic dynamic exits from inventing a
    darkness hypothesis simply because a lamp happens to be lit.
    """
    active_lights = _probe_active_portable_light_names(graph, probe)
    if not active_lights:
        return [], []

    def recognized(head: str) -> bool:
        return _verb_is_supported(graph, head)

    actions: list[str] = []
    plans: list[dict[str, Any]] = []
    for light_name in active_lights[:2]:
        candidates: list[str] = []
        if recognized("turn"):
            candidates.append(f"turn off {light_name}")
        if recognized("extinguish"):
            candidates.append(f"extinguish {light_name}")
        if recognized("switch"):
            candidates.append(f"switch off {light_name}")
        # DROP is deliberately last: reversible state changes are preferable to
        # changing inventory topology, but dropping remains a generic fallback
        # for light sources that cannot be switched/extinguished.
        if recognized("drop"):
            candidates.append(f"drop {light_name}")
        for command in candidates:
            if command not in actions:
                actions.append(command)
        plans.append({"kind": "suppress_light", "light": light_name})
    return actions[:8], plans[:4]


# Purpose: Probe whether an active light capability is causing a divergent exit.
def _divergent_light_suppression_actions(
    graph: dict[str, Any], probe: dict[str, Any], owed_directions: list[str]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Probe whether an active light capability is causing a divergent exit.

    A compiled/static exit that repeatedly reaches a different room is direct
    evidence of a hidden state precondition.  When this exact state is visibly
    carrying an active light source, try the inverse capability before generic
    WAIT/RNG churn: switch it off, extinguish it, then leave it behind.  Every
    action is bounded by the traversal's normal per-state attempted-action
    memory, so this adds no unbounded verb/object cross product.
    """
    divergent: list[dict[str, Any]] = []
    for direction in owed_directions:
        edge = _structural_edge_for_probe_action(graph, probe, direction)
        if edge is None or _structural_exit_status(graph, edge) != "state_dependent_or_divergent":
            continue
        divergent.append(edge)
    if not divergent:
        return [], []

    # Do not infer "maybe this exit requires darkness" merely because a dynamic
    # or state-dependent exit diverged while a lamp happened to be on.  That
    # correlation caused ordinary lit cave traversal to repeatedly switch the
    # player's lamp off and manufacture a false Darkness/"not darkness" loop.
    # Inverse-light probing is justified only after the semantic world model has
    # learned positive evidence that this room (or the expected destination)
    # requires darkness.  This remains story-agnostic: the evidence comes from
    # observed illumination semantics, not room names or game-specific IDs.
    illumination_rooms = ((graph.get("analysis") or {}).get("illumination_memory") or {}).get("rooms") or {}
    source_room = _static_room_for_probe(graph, probe) or {}
    source_room_id = str(source_room.get("id") or (probe or {}).get("structural_room_id") or "").strip()
    relevant_room_ids = {source_room_id} if source_room_id else set()
    relevant_room_ids.update(str(edge.get("to") or "").strip() for edge in divergent if str(edge.get("to") or "").strip())
    inverse_light_evidenced = any(
        str((illumination_rooms.get(room_id) or {}).get("requirement") or "").casefold() == "requires_dark"
        for room_id in relevant_room_ids
    )
    if not inverse_light_evidenced:
        return [], []

    actions, base_plans = _light_suppression_actions_for_probe(graph, probe)
    plans = []
    for plan in base_plans:
        plans.append({
            **dict(plan),
            "kind": "inverse_light_capability_probe",
            "owed_directions": list(owed_directions),
            "expected_targets": [str(edge.get("to") or "") for edge in divergent],
        })
    return actions[:8], plans[:4]


# Purpose: Score exact states that are ready to cross an unseen portal boundary.
def _portal_boundary_capability_score(graph: dict[str, Any], probe: dict[str, Any]) -> int:
    """Score exact states that are ready to cross an unseen portal boundary.

    This does not invent portal state.  It rewards only evidence already present
    in the exact VM state: the portal is visibly open/unlocked, or the proven key
    is currently carried.  This makes an unlocked grate state dominate an
    otherwise-equivalent closed/no-key snapshot without hard-coding any story.
    """
    room = _static_room_for_probe(graph, probe)
    if not room:
        return 0
    room_id = str(room.get("id") or "")
    observed = _observed_static_room_ids(graph)
    objects_by_id = {str(n.get("id") or ""): n for n in graph.get("nodes", []) if n.get("type") == "object"}
    inventory = [_normalized_object_name(x) for x in _inventory_object_phrases(str(probe.get("inventory_text") or ""))]
    observation = str(probe.get("observation") or "").casefold()
    best = 0
    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit" or str(edge.get("from") or "") != room_id:
            continue
        dst = str(edge.get("to") or "")
        if not dst or dst in observed or is_guarded_orphan_room(graph, dst):
            continue
        portal = objects_by_id.get(str(edge.get("via_portal") or ""))
        if not portal:
            continue
        score = 20
        pname = _normalized_object_name(str(portal.get("name") or ""))
        key = _normalized_object_name(str(portal.get("key_name") or ""))
        if pname and pname in observation and re.search(PORTAL_OPEN_OR_UNLOCKED_PATTERN, observation):
            score += 120
        if key and any(key == item or key.endswith(" " + item) or item.endswith(" " + key) for item in inventory):
            score += 90
        best = max(best, score)
    return best


# Purpose: Detect material global-world phase changes from runtime evidence.
def _world_phase_transition(source: dict[str, Any], target: dict[str, Any], response: str = "") -> tuple[bool, str]:
    """Detect material global-world phase changes from runtime evidence.

    Score changes are generic progression evidence.  A small vocabulary of
    explicit phase-transition prose catches games that announce closing/endgame
    without changing score on the announcing turn.  Room changes alone are not
    phase changes.
    """
    before_score, after_score = _probe_score(source), _probe_score(target)
    if before_score is not None and after_score is not None and after_score != before_score:
        return True, f"score:{before_score}->{after_score}"
    before = (str(source.get("observation") or "") + " " + str(source.get("response") or "")).casefold()
    after = (str(target.get("observation") or "") + " " + str(response or "")).casefold()
    markers = (
        "cave closing", "cave is closing", "closing time", "closed forever",
        "endgame", "final phase", "repository", "treasures are safe",
    )
    gained = [m for m in markers if m in after and m not in before]
    return (True, "marker:" + gained[0]) if gained else (False, "")


# Purpose: Reopen old negative structural evidence after global progression.
def _reactivate_phase_sensitive_structural_edges(graph: dict[str, Any], reason: str) -> int:
    """Reopen old negative structural evidence after global progression.

    A world phase can make an exit valid that was impossible in every earlier
    state.  Verified edges remain verified; only negative/unconfirmed evidence
    is cleared so the normal structural-obligation machinery can retest it.
    """
    reopened = 0
    for rec in _structural_exit_runtime_table(graph).values():
        if str(rec.get("status") or "") == "verified":
            continue
        if rec.get("runtime_unconfirmed") or str(rec.get("status") or "") in {"state_dependent_or_divergent", "blocked"}:
            rec.pop("runtime_unconfirmed", None)
            rec.pop("runtime_unconfirmed_reason", None)
            rec.pop("runtime_unconfirmed_at_attempts", None)
            rec["direct_obligation_state_ids"] = []
            rec["direct_obligation_attempts"] = 0
            rec["status"] = "untried"
            rec["phase_reactivated_reason"] = reason
            reopened += 1
    if reopened:
        analysis = graph.setdefault("analysis", {})
        analysis["world_phase_edge_reactivations"] = int(analysis.get("world_phase_edge_reactivations") or 0) + reopened
    return reopened


# Purpose: Return a durable portal-action key only for a *real portal target*.
def _persistent_portal_fact_key(graph: dict[str, Any], probe: dict[str, Any], action: str) -> str:
    """Return a durable portal-action key only for a *real portal target*.

    Earlier code keyed every OPEN/UNLOCK command by room, so parser noise such
    as ``open streambed`` or ``open water`` inside a room that happened to have
    portal topology was incorrectly promoted as ``portal_state_changed``.  The
    action must now directly name a visible structural portal (full name or its
    unambiguous head noun).  This keeps material generations tied to actual
    portal manipulation instead of arbitrary scenery/object probing.
    """
    room = _static_room_for_probe(graph, probe)
    room_id = str((room or {}).get("id") or "")
    normalized = re.sub(r"\s+", " ", str(action or "").casefold()).strip()
    if not room_id or not normalized:
        return ""
    head, _, rest = normalized.partition(" ")
    if head not in OPEN_UNLOCK_VERBS or not rest:
        return ""
    target = re.split(r"\s+(?:with|using)\s+", rest, maxsplit=1)[0].strip()
    if not target:
        return ""
    matches: list[dict[str, Any]] = []
    for obj in _visible_structural_objects(graph, probe):
        if str(obj.get("semantic_role") or "").casefold() not in {"portal", "portal_candidate"}:
            continue
        name = _normalized_object_name(str(obj.get("name") or ""))
        if not name:
            continue
        words = [w for w in re.findall(r"[a-z0-9']+", name) if w]
        aliases = {name}
        if words:
            aliases.add(words[-1])
        if target in aliases or any(target == a or name.endswith(" " + target) or target.endswith(" " + name) for a in aliases):
            matches.append(obj)
    if len(matches) != 1:
        return ""
    portal_id = str(matches[0].get("id") or matches[0].get("object_number") or "")
    return f"{room_id}|{portal_id}|{normalized}"


# Purpose: Return a stable room identity for local capability obligations.
def _runtime_room_capability_id(graph: dict[str, Any], probe: dict[str, Any]) -> str:
    """Return structural room identity when known, otherwise semantic runtime identity.

    Early Z-machine binaries do not always expose enough object-table structure
    for the static parser to classify room objects. Capability puzzles such as
    Darkness still need a local room key; an empty string makes recovery global
    and prevents the planner from returning to the correct boundary. Printed
    semantic room identity is used only when exact structural identity is absent.
    """
    room = _static_room_for_probe(graph, probe)
    structural = str((room or {}).get("id") or probe.get("structural_room_id") or "").strip()
    if structural:
        return structural
    printed = _probe_room_printed_name(probe)
    return _semantic_room_id(printed) if printed else ""


# Purpose: Return unresolved darkness for the room currently being serviced.
def _active_darkness_constraint(
    graph: dict[str, Any], source_room_id: str = ""
) -> dict[str, Any] | None:
    """Return unresolved darkness for the room currently being serviced.

    Older code returned the first unresolved darkness constraint anywhere in the
    story.  With many parallel saved states that made a dark edge in one room
    hijack traversal in completely unrelated rooms.  Darkness recovery is now a
    local capability obligation.
    """
    constraints = graph.setdefault("analysis", {}).setdefault("active_constraints", [])
    wanted = str(source_room_id or "").strip()
    for item in constraints:
        if item.get("kind") != "darkness" or item.get("resolved"):
            continue
        # Darkness is exact-state capability evidence. A different saved VM state
        # may already have crossed this structural edge with a working light, but
        # that historical success must never erase darkness observed in *this*
        # state. The constraint is retired only when the current authoritative
        # lineage actually retries the blocked action successfully.
        if wanted and str(item.get("source_room_id") or "").strip() != wanted:
            continue
        return item
    return None


# Purpose: Handle remember darkness constraint for this operation.
def _remember_darkness_constraint(graph: dict[str, Any], source: dict[str, Any], action: str) -> dict[str, Any]:
    """Handle remember darkness constraint for this stage of the Interactive Fiction pipeline."""
    room = _static_room_for_probe(graph, source)
    room_id = _runtime_room_capability_id(graph, source)
    constraints = graph.setdefault("analysis", {}).setdefault("active_constraints", [])
    for item in constraints:
        if item.get("kind") == "darkness" and item.get("source_room_id") == room_id and item.get("blocked_action") == action:
            # Saved VM states legitimately preserve older "no light" worlds.
            # Once this exact structural edge has been traversed successfully
            # with light, seeing darkness again in an old snapshot is historical
            # state evidence, not a newly-unsolved global puzzle.  Keep the
            # solved constraint solved and only count the recurrence.
            item["observations"] = int(item.get("observations") or 1) + 1
            if not item.get("resolved"):
                item["resolved"] = False
            graph.setdefault("analysis", {})["darkness_recovery_mission"] = {
                "status": "active",
                "source_room_id": room_id,
                "source_room_name": str(item.get("source_room_name") or ""),
                "blocked_action": action,
            }
            return item
    item = {
        "kind": "darkness",
        "source_room_id": room_id,
        "source_room_name": str((room or {}).get("name") or _room_label(str(source.get("observation") or ""))),
        "blocked_action": action,
        "resolved": False,
        "observations": 1,
    }
    constraints.append(item)
    graph.setdefault("analysis", {})["darkness_recovery_mission"] = {
        "status": "active",
        "source_room_id": room_id,
        "source_room_name": str(item.get("source_room_name") or ""),
        "blocked_action": action,
    }
    return item


# Purpose: Locate a structurally known dependency object by its human name.
def _structural_item_room_id_by_name(graph: dict[str, Any], name: str) -> str:
    """Return the structural parent room for a named portable dependency."""
    wanted = _normalized_object_name(name)
    if not wanted:
        return ""
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        candidate = _normalized_object_name(str(node.get("name") or ""))
        if not candidate or not _name_matches(wanted, candidate):
            continue
        parent = _structural_parent_room(graph, int(node.get("object_number") or 0))
        room_id = str((parent or {}).get("id") or "")
        if room_id:
            return room_id
    return ""


# Purpose: Locate a structurally known item that satisfies a learned power capability.
def _structural_item_for_power_capability(graph: dict[str, Any], capability: str) -> tuple[str, str]:
    """Return (item name, room id) for a generic learned power requirement."""
    capability = _normalized_object_name(capability)
    if not capability:
        return "", ""
    matches: list[tuple[str, str]] = []
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name:
            continue
        satisfies = battery_like(name) if capability.casefold() == "battery" else (capability.casefold() in name.casefold())
        if not satisfies:
            continue
        parent = _structural_parent_room(graph, int(node.get("object_number") or 0))
        room_id = str((parent or {}).get("id") or "")
        if room_id:
            matches.append((name, room_id))
    return matches[0] if matches else ("", "")


# Purpose: Plan acquisition/activation of a light source for a *local* dark edge.
def _darkness_recovery_actions(graph: dict[str, Any], probe: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Plan acquisition/activation of a light source for a *local* dark edge."""
    room = _static_room_for_probe(graph, probe)
    room_id = _runtime_room_capability_id(graph, probe)
    if not room_id:
        return [], []
    analysis = graph.setdefault("analysis", {})
    constraint = _active_darkness_constraint(graph, room_id)
    if not constraint:
        # Once darkness starts a recovery mission, the capability plan must stay
        # active while the agent travels away to fetch/prepare a light source.
        # The mission carries only the originating dark edge; VM state remains
        # entirely in the normal saved-state lineage.
        mission = analysis.get("darkness_recovery_mission") or {}
        if str(mission.get("status") or "") == "active":
            source_id = str(mission.get("source_room_id") or "")
            blocked_action = str(mission.get("blocked_action") or "")
            constraint = next((
                row for row in analysis.get("active_constraints", []) or []
                if str(row.get("kind") or "") == "darkness"
                and not bool(row.get("resolved"))
                and str(row.get("source_room_id") or "") == source_id
                and str(row.get("blocked_action") or "") == blocked_action
            ), None)
    if not constraint:
        return [], []
    inventory = [_normalized_object_name(x) for x in _inventory_object_phrases(str(probe.get("inventory_text") or ""))]
    sources = _light_capability_profiles(graph)
    if not sources:
        return [], [{"kind": "darkness", "status": "no_structural_light_source", **constraint}]

    # Purpose: Return whether item.
    def has_item(name: str) -> bool:
        """Return whether the supplied state has item."""
        return any(name == item or name.endswith(" " + item) or item.endswith(" " + name) for item in inventory)

    # Prefer a carried source. Otherwise prefer one the interpreter says is
    # visible in this exact room before falling back to static confidence.
    visible_names = [
        _normalized_object_name(name)
        for name in _observed_objects(
            str(probe.get("observation") or ""), _probe_room_printed_name(probe)
        )
        if _normalized_object_name(name)
    ]
    carried_light = next((
        obj for obj in sources
        if has_item(_normalized_object_name(str(obj.get("name") or "")))
    ), None)
    visible_light = next((
        obj for obj in sources
        if any(
            _name_matches(_normalized_object_name(str(obj.get("name") or "")), visible)
            or _name_matches(visible, _normalized_object_name(str(obj.get("name") or "")))
            for visible in visible_names
        )
    ), None)
    light = carried_light or visible_light or sources[0]
    light_name = _normalized_object_name(str(light.get("name") or ""))
    light_room_id = str(light.get("parent_room_id") or "")
    actions: list[str] = []
    plan = {
        "kind": "recover_from_darkness",
        "blocked_source_room": constraint.get("source_room_id"),
        "blocked_action": constraint.get("blocked_action"),
        "light_object": str(light.get("id") or ""),
        "light_name": light_name,
        "light_room": light_room_id,
    }

    if has_item(light_name):
        # Activation and replenishment are capability-driven. A lantern, torch,
        # flashlight, candle, magic light, or future source follows the same path;
        # learned battery/fuel/tool dependencies are tried before the blocked edge.
        # If runtime evidence says the source needs batteries/fuel/oil/matches/etc.
        # and that dependency is not carried, route to the dependency first rather
        # than repeatedly trying to activate a depleted source in place.
        missing_dependency = next((
            _normalized_object_name(str(required))
            for required in light.get("required_items", []) or []
            if _normalized_object_name(str(required)) and not has_item(_normalized_object_name(str(required)))
        ), "")
        dependency_room = _structural_item_room_id_by_name(graph, missing_dependency) if missing_dependency else ""
        if not missing_dependency:
            # Power evidence may know only the capability (for example battery)
            # before the runtime has named the exact replacement object. Resolve
            # that capability through the structural object graph instead of
            # hard-coding a particular lamp/battery pair.
            for capability in light.get("required_power_capabilities", []) or []:
                candidate_name, candidate_room = _structural_item_for_power_capability(graph, str(capability))
                if candidate_name and not has_item(candidate_name):
                    missing_dependency, dependency_room = candidate_name, candidate_room
                    plan["missing_power_capability"] = str(capability)
                    break
        if missing_dependency:
            plan["missing_dependency"] = missing_dependency
            plan["dependency_room"] = dependency_room
            if dependency_room and room_id == dependency_room:
                actions.extend([f"take {missing_dependency}", f"get {missing_dependency}"])
            elif dependency_room:
                path = _proven_room_path_actions(graph, room_id, dependency_room) or _structural_path_actions(graph, room_id, dependency_room)
                plan["dependency_path"] = path
                if path:
                    actions.append(path[0])
        # Do not keep reissuing activation commands once this exact VM snapshot
        # already proves that the carried source is active.  Light readiness is
        # a state transition, not a perpetual parser obligation: after activation
        # succeeds, transport/retry owns the next turn.
        active_light_names = _probe_active_portable_light_names(graph, probe)
        light_is_active = any(
            _name_matches(light_name, active_name) or _name_matches(active_name, light_name)
            for active_name in active_light_names
        )
        if not actions and not light_is_active:
            actions.extend(_carried_light_readiness_actions(graph, probe, light))
        blocked_room = str(constraint.get("source_room_id") or "")
        if room_id == blocked_room:
            actions.append(str(constraint.get("blocked_action") or ""))
        else:
            path = _proven_room_path_actions(graph, room_id, blocked_room) or _structural_path_actions(graph, room_id, blocked_room)
            plan["return_path"] = path
            if path:
                actions.append(path[0])
    else:
        if room_id == light_room_id:
            actions.extend([f"take {light_name}", f"get {light_name}"])
            # Once acquisition succeeds the next scheduler state will use the
            # generic carried-source readiness planner above.
        else:
            path = _proven_room_path_actions(graph, room_id, light_room_id) or _structural_path_actions(graph, room_id, light_room_id)
            plan["light_path"] = path
            if path:
                actions.append(path[0])

    deduped: list[str] = []
    for action in actions:
        action = re.sub(r"\s+", " ", action).strip()
        if action and action not in deduped:
            deduped.append(action)
    return deduped, [plan]



# Purpose: Partition the still-unseen canonical room graph into connected regions.
def _canonical_unfound_regions(graph: dict[str, Any], observed: set[str]) -> list[dict[str, Any]]:
    """Partition the still-unseen canonical room graph into connected regions.

    Connectivity is treated as undirected for planning purposes: the point is
    to estimate how much gray topology lies beyond a boundary, not to claim a
    runtime-proven route through it.
    """
    room_ids = {
        str(node.get("id") or "")
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and node.get("semantic_role") == "room"
    }
    unfound = {room_id for room_id in room_ids if room_id and room_id not in observed}
    adjacency: dict[str, set[str]] = {room_id: set() for room_id in unfound}
    full_degree: dict[str, int] = {room_id: 0 for room_id in room_ids if room_id}
    boundary_by_target: dict[str, list[dict[str, Any]]] = {}

    for edge in graph.get("edges", []):
        if edge.get("type") != "structural_exit":
            continue
        src = str(edge.get("from") or "")
        dst = str(edge.get("to") or "")
        action = str(edge.get("action") or "").casefold().strip()
        if not src or not dst or action not in DIRECTIONS:
            continue
        if src in full_degree:
            full_degree[src] += 1
        if dst in full_degree:
            full_degree[dst] += 1
        if src in unfound and dst in unfound:
            adjacency[src].add(dst)
            adjacency[dst].add(src)
        if src in observed and dst in unfound:
            # A compiled edge that repeatedly failed to reproduce at runtime is
            # retained as structural evidence, but it is no longer actionable
            # frontier work.  Earlier revisions filtered it from the local hard
            # obligation while accidentally leaving it in the global gray-region
            # planner; that could route the crawler back to an intentional
            # illusion/randomized room forever (CCA's duplicate surface Forest is
            # the canonical example).
            if _structural_exit_status(graph, edge) != "runtime_unconfirmed":
                boundary_by_target.setdefault(dst, []).append(edge)

    # Count plausible portable objects by structural parent room. This is only
    # a planning bonus; runtime evidence remains authoritative for portability.
    object_count_by_room: dict[str, int] = {}
    for node in graph.get("nodes", []):
        if node.get("type") != "object" or node.get("semantic_role") == "room":
            continue
        name = _normalized_object_name(str(node.get("name") or ""))
        if not name or _looks_structural_fixture_name(name):
            continue
        obj_num = int(node.get("object_number") or 0)
        parent = _structural_parent_room(graph, obj_num) if obj_num else None
        parent_id = str((parent or {}).get("id") or "")
        if parent_id in unfound:
            object_count_by_room[parent_id] = object_count_by_room.get(parent_id, 0) + 1

    regions: list[dict[str, Any]] = []
    seen: set[str] = set()
    room_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and node.get("semantic_role") == "room"
    }
    for seed in sorted(unfound):
        if seed in seen:
            continue
        q = deque([seed])
        seen.add(seed)
        members: list[str] = []
        while q:
            room_id = q.popleft()
            members.append(room_id)
            for nxt in adjacency.get(room_id, set()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)

        boundary_edges: list[dict[str, Any]] = []
        for room_id in members:
            boundary_edges.extend(boundary_by_target.get(room_id, []))
        object_count = sum(object_count_by_room.get(room_id, 0) for room_id in members)
        dead_end_count = sum(1 for room_id in members if full_degree.get(room_id, 0) <= 1)
        names = [str(room_by_id.get(room_id, {}).get("name") or room_id) for room_id in members]
        regions.append({
            "room_ids": members,
            "room_names": names,
            "size": len(members),
            "boundary_edges": boundary_edges,
            "boundary_count": len(boundary_edges),
            "object_count": object_count,
            "dead_end_count": dead_end_count,
        })
    return regions


# Purpose: Choose a persistent gray-region destination from the canonical map.
def _choose_canonical_exploration_destination(
    graph: dict[str, Any],
    current_room_id: str,
    observed: set[str],
) -> dict[str, Any] | None:
    """Choose a persistent gray-region destination from the canonical map.

    The goal is not merely the nearest gray node. Prefer boundaries that unlock
    large unexplored regions, especially regions with objects, and strongly
    de-prioritize isolated objectless dead ends. Only a boundary source that is
    reachable through runtime-proven purple routes is eligible.
    """
    analysis = graph.setdefault("analysis", {})
    room_roles = classify_room_roles(graph, observed=observed)
    regions = _canonical_unfound_regions(graph, observed)
    room_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and node.get("semantic_role") == "room"
    }

    candidates: list[dict[str, Any]] = []
    for region_index, region in enumerate(regions):
        for edge in region.get("boundary_edges", []):
            src = str(edge.get("from") or "")
            dst = str(edge.get("to") or "")
            if src == current_room_id:
                route: list[str] = []
            else:
                route = _proven_room_path_actions(graph, current_room_id, src)
                if not route:
                    continue
            status = _structural_exit_status(graph, edge)
            if status == "runtime_unconfirmed":
                continue
            destination_role = str((room_roles.get(dst) or {}).get("role") or "ordinary")
            boundary_source_role = str((room_roles.get(src) or {}).get("role") or "ordinary")
            # Orphaned rooms remain canonical evidence but are never a
            # reason to keep the global completion frontier alive.  If later
            # evidence discovers a puzzle/object/exit, dynamic classification
            # promotes the room and it becomes eligible again automatically.
            if destination_role == "orphaned":
                continue
            isolated_dead_end = (
                int(region.get("size") or 0) == 1
                and int(region.get("dead_end_count") or 0) == 1
                and int(region.get("object_count") or 0) == 0
            )
            role_bonus = {
                "edge": 9000, "progression": 5000, "hub": 400, "maze": -300,
                "terminal": -450, "ordinary": 0, "completed": -800,
            }.get(destination_role, 0)
            # EDGE is fundamentally a property of the *discovered boundary
            # source*, not the gray destination. Give that room the strongest
            # routing bonus so Plover/Mirror-Canyon-style known unexplored exits
            # beat generic gray-region cleanup.
            if boundary_source_role == "edge":
                role_bonus += 12000
            # Progression value now outranks exhaustive map closure. Large gray
            # regions still matter, but only after semantic gameplay obligations.
            score = (
                role_bonus
                + int(region.get("size") or 0) * 1000
                + int(region.get("object_count") or 0) * 120
                + int(region.get("boundary_count") or 0) * 25
                + (80 if status == "untried" else 0)
                - len(route) * 20
                + (140 if isolated_dead_end and status == "untried" else 0)
            )
            candidates.append({
                "region_index": region_index,
                "score": score,
                "region_size": int(region.get("size") or 0),
                "region_object_count": int(region.get("object_count") or 0),
                "region_dead_end_count": int(region.get("dead_end_count") or 0),
                "boundary_source_room": src,
                "boundary_source_name": str(room_by_id.get(src, {}).get("name") or src),
                "destination_room": dst,
                "destination_name": str(room_by_id.get(dst, {}).get("name") or dst),
                "direction": str(edge.get("action") or "").casefold().strip(),
                "runtime_status": status,
                "room_role": destination_role,
                "boundary_source_role": boundary_source_role,
                "route": route,
                "edge_key": _structural_exit_key(edge),
                "mode": "look_for_exits_and_objects",
            })

    candidates.sort(key=lambda item: (-int(item["score"]), len(item["route"]), item["destination_name"]))
    analysis["canonical_unfound_region_count"] = len(regions)
    analysis["canonical_destination_candidates"] = candidates[:32]

    if not candidates:
        analysis["current_exploration_destination"] = None
        return None

    # Preserve the existing destination while it remains a valid candidate.
    # This prevents the crawler from changing its mind every time one unrelated
    # state is discovered elsewhere.
    previous = analysis.get("current_exploration_destination")
    if isinstance(previous, dict):
        previous_key = str(previous.get("edge_key") or "")
        for candidate in candidates:
            if str(candidate.get("edge_key") or "") == previous_key:
                analysis["current_exploration_destination"] = candidate
                return candidate

    chosen = candidates[0]
    analysis["current_exploration_destination"] = chosen
    return chosen


# Purpose: Choose a legitimate discovered EDGE room and commit to its proven route.
def _choose_priority_room_destination(
    graph: dict[str, Any],
    current_room_id: str,
    observed: set[str],
) -> dict[str, Any] | None:
    """Choose a legitimate discovered EDGE room and commit to its proven route.

    This is deliberately separate from gray-region exploration.  A red room can
    represent an unresolved runtime/semantic blocker even when every transit room
    between the player and that blocker has already been visited.  Without this
    layer, ordinary local probing can turn around in those transit rooms.
    """
    analysis = graph.setdefault("analysis", {})
    roles = classify_room_roles(graph, observed=observed)
    room_by_id = {
        str(node.get("id") or ""): node
        for node in graph.get("nodes", [])
        if node.get("type") == "object" and node.get("semantic_role") == "room"
    }

    candidates: list[dict[str, Any]] = []
    for rid, info in roles.items():
        if rid not in observed or str(info.get("role") or "") != "edge":
            continue
        if is_guarded_orphan_room(graph, rid):
            continue
        # Only actual unresolved boundary evidence qualifies.  This intentionally
        # excludes ordinary computed exits that were the source of surface churn.
        known_unexplored = int(info.get("known_unexplored_exits") or 0)
        interaction = bool(info.get("unresolved_interaction_boundary"))
        if not known_unexplored and not interaction:
            continue
        route = [] if rid == current_room_id else _proven_room_path_actions(graph, current_room_id, rid)
        if rid != current_room_id and not route:
            continue
        score = (
            (20000 if interaction else 0)
            + known_unexplored * 15000
            - len(route) * 25
        )
        candidates.append({
            "room_id": rid,
            "room_name": str(room_by_id.get(rid, {}).get("name") or rid),
            "route": route,
            "score": score,
            "interaction_boundary": interaction,
            "known_unexplored_exits": known_unexplored,
        })

    candidates.sort(key=lambda item: (-int(item["score"]), len(item["route"]), item["room_name"]))
    analysis["priority_room_destination_candidates"] = candidates[:32]
    if not candidates:
        analysis["current_priority_room_destination"] = None
        return None

    previous = analysis.get("current_priority_room_destination")
    if isinstance(previous, dict):
        previous_room = str(previous.get("room_id") or "")
        for candidate in candidates:
            if str(candidate.get("room_id") or "") == previous_room:
                analysis["current_priority_room_destination"] = candidate
                return candidate

    chosen = candidates[0]
    analysis["current_priority_room_destination"] = chosen
    return chosen


# Purpose: Handle edge runtime record for this operation.
def _edge_runtime_record(graph: dict[str, Any], edge: dict[str, Any]) -> dict[str, Any]:
    """Handle edge runtime record for this stage of the Interactive Fiction pipeline."""
    return _structural_exit_runtime_table(graph).get(_structural_exit_key(edge), {})
