# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines the compact, vocabulary-backed semantic model used to represent
# Interactive Fiction puzzles.  This is the model Agatha reasons over and the UI
# displays.  Raw interpreter prose belongs in Session history; this module keeps
# only world goals, blockers, requirements, candidate actions, and relationships.
#
# The taxonomy is intentionally story-generic.  Colossal Cave and the Zork games
# exercise many of these mechanics, but there are no walkthroughs or title-
# specific solutions in this file.
# =============================================================================

"""Compact semantic puzzle model for Interactive Fiction."""

from __future__ import annotations

import hashlib
from typing import Any

from .language.vocabulary import (
    ACQUISITION_VERBS,
    CHARACTER_DIALOGUE_PROBE_VERBS,
    CHARACTER_DIRECT_PROBE_VERBS,
    COMBAT_VERBS,
    CONTAINER_DEPOSIT_VERBS,
    LIGHT_ACTION_VERBS,
    LIQUID_VERBS,
    OPEN_UNLOCK_VERBS,
    PLANT_WATERING_ACTION_VERBS,
    PORTAL_TRAVERSAL_VERBS,
    POWER_DEVICE_COMMAND_VERBS,
    READABLE_ACTION_VERBS,
    RELEASE_FREE_VERBS,
    TAKE_GET_VERBS,
    VALUE_PAYMENT_VERBS,
    VALUE_TRANSFER_VERBS,
)


PUZZLE_MODEL_SCHEMA = "cinterforge.if.puzzle-model.v1"

# Human-visible puzzle mechanic taxonomy.  A puzzle has one primary mechanic and
# may have several supporting mechanics.  The definitions are deliberately data-
# shaped so a later pass can move them beside semantic_language.json if desired.
PUZZLE_TYPE_DEFINITIONS: dict[str, dict[str, str]] = {
    "discovery": {
        "label": "Find Things",
        "description": "Find a room, object, character, or still-unknown connection.",
    },
    "traversal": {
        "label": "Get There",
        "description": "Reach or cross a location using a movement capability.",
    },
    "access": {
        "label": "Get Through",
        "description": "Open, unlock, enter, or otherwise gain access through a boundary.",
    },
    "illumination": {
        "label": "Need Light",
        "description": "Provide, remove, or change illumination required by the world.",
    },
    "power": {
        "label": "Turn It On",
        "description": "Supply or restore power to a device or powered capability.",
    },
    "acquisition": {
        "label": "Get Something",
        "description": "Obtain an object or resource needed for later work.",
    },
    "containment": {
        "label": "Put / Carry Things",
        "description": "Put, insert, remove, carry, or relocate an object between containers.",
    },
    "exchange": {
        "label": "Trade / Pay",
        "description": "Pay, trade, give, offer, or otherwise transfer value.",
    },
    "character": {
        "label": "Deal With Someone",
        "description": "Interact with, persuade, feed, free, distract, or bypass an actor.",
    },
    "device": {
        "label": "Use Something",
        "description": "Operate or manipulate a stateful mechanism.",
    },
    "resource": {
        "label": "Use Supplies",
        "description": "Acquire, transfer, consume, or apply a liquid or other expendable resource.",
    },
    "transformation": {
        "label": "Change Something",
        "description": "Change an object's or world's semantic state.",
    },
    "combat": {
        "label": "Fight / Danger",
        "description": "Defeat, avoid, survive, or neutralize a hostile obstacle.",
    },
    "information": {
        "label": "Learn Something",
        "description": "Read, ask, say, inspect, or learn information needed to proceed.",
    },
    "sequence": {
        "label": "Do Things in Order",
        "description": "Perform actions in an order or satisfy a state-dependent condition.",
    },
    "general": {
        "label": "Other Puzzle",
        "description": "A puzzle relationship not yet classified more specifically.",
    },
}


# Purpose: Normalize one value for semantic comparisons without retaining prose.
def _norm(value: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(value or "").split()).strip()


# Purpose: Return the first command word from a command-shaped string.
def _verb_head(value: Any) -> str:
    """Handle verb head for this stage of the Interactive Fiction pipeline."""
    text = _norm(value).casefold()
    return text.split(" ", 1)[0] if text else ""


# Purpose: Return a deterministic compact identifier for one model connection.
def _connection_id(*parts: Any) -> str:
    """Handle connection id for this stage of the Interactive Fiction pipeline."""
    basis = "|".join(_norm(part).casefold() for part in parts)
    return "connection:" + hashlib.sha1(basis.encode("utf-8", "ignore")).hexdigest()[:16]


# Purpose: Classify an action/relationship into one or more generic puzzle mechanics.
def classify_mechanics(
    *,
    verb: str = "",
    relations: list[str] | tuple[str, ...] | set[str] = (),
    concepts: list[str] | tuple[str, ...] | set[str] = (),
    target_role: str = "",
    puzzle_kind: str = "",
) -> list[str]:
    """Classify mechanics into the semantic category used by reasoning."""
    verb_l = _verb_head(verb)
    relation_set = {str(v).casefold().strip() for v in relations if str(v).strip()}
    concept_set = {str(v).casefold().strip() for v in concepts if str(v).strip()}
    role = str(target_role or "").casefold().strip()
    kind = str(puzzle_kind or "").casefold().strip()
    mechanics: list[str] = []

    # Purpose: Add one mechanic exactly once while preserving explanatory order.
    def add(name: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        if name in PUZZLE_TYPE_DEFINITIONS and name not in mechanics:
            mechanics.append(name)

    if "discovery" in kind:
        add("discovery")
    if "dark" in kind:
        add("illumination")
    if any(token in kind for token in ("character", "guard", "actor")):
        add("character")
    if any(token in kind for token in ("hazard", "combat", "hostile")):
        add("combat")
    if any(token in kind for token in ("conditional", "state-dependent", "prerequisite")):
        add("sequence")
    if verb_l in {str(v).casefold() for v in PORTAL_TRAVERSAL_VERBS} or "exit" in kind:
        add("traversal")
    if verb_l in {str(v).casefold() for v in OPEN_UNLOCK_VERBS} or "locked" in concept_set:
        add("access")
    if verb_l in {str(v).casefold() for v in LIGHT_ACTION_VERBS} or {"darkness", "light"} & concept_set:
        add("illumination")
    if (
        any(_verb_head(v) == verb_l for v in POWER_DEVICE_COMMAND_VERBS)
        or "power" in relation_set
        or {"battery", "batteries", "power"} & concept_set
    ):
        add("power")
    if verb_l in {str(v).casefold() for v in (*ACQUISITION_VERBS, *TAKE_GET_VERBS)}:
        add("acquisition")
    if verb_l in {str(v).casefold() for v in CONTAINER_DEPOSIT_VERBS}:
        add("containment")
    if verb_l in {str(v).casefold() for v in (*VALUE_PAYMENT_VERBS, *VALUE_TRANSFER_VERBS)} or "value" in relation_set:
        add("exchange")
    if (
        role == "character"
        or verb_l in {str(v).casefold() for v in (*CHARACTER_DIRECT_PROBE_VERBS, *CHARACTER_DIALOGUE_PROBE_VERBS, *RELEASE_FREE_VERBS)}
    ):
        add("character")
    if role == "device":
        add("device")
    if verb_l in {str(v).casefold() for v in LIQUID_VERBS} or verb_l in {str(v).casefold() for v in PLANT_WATERING_ACTION_VERBS}:
        add("resource")
    if verb_l in {str(v).casefold() for v in COMBAT_VERBS}:
        add("combat")
    if verb_l in {str(v).casefold() for v in READABLE_ACTION_VERBS}:
        add("information")
    if "blocks" in relation_set or "requires" in relation_set:
        add("sequence")
    if not mechanics:
        add("general")
    return mechanics


# Purpose: Choose the primary mechanic while keeping discovery as the puzzle goal when appropriate.
def _primary_mechanic(mechanics: list[str], puzzle_kind: str) -> str:
    """Handle primary mechanic for this stage of the Interactive Fiction pipeline."""
    if "discovery" in str(puzzle_kind or "").casefold() and "discovery" in mechanics:
        return "discovery"
    for preferred in (
        "exchange", "character", "access", "illumination", "power", "combat",
        "resource", "containment", "acquisition", "device", "information",
        "traversal", "transformation", "sequence", "discovery", "general",
    ):
        if preferred in mechanics:
            return preferred
    return "general"


# Purpose: Return a human goal string for one first-class puzzle without exposing graph implementation IDs.
def _puzzle_goal(puzzle: dict[str, Any]) -> str:
    """Handle puzzle goal for this stage of the Interactive Fiction pipeline."""
    location = _norm(puzzle.get("location")) or "this location"
    owed = [row for row in puzzle.get("owed_objectives", []) or [] if isinstance(row, dict)]
    if puzzle.get("_model_hypothesis"):
        target = _norm(puzzle.get("target")) or "this mechanism"
        return f"Understand and resolve {target}" + (f" at {location}" if location else "")
    if puzzle.get("_model_bypass"):
        action = _norm(puzzle.get("bypass_action") or puzzle.get("action"))
        target = _norm(puzzle.get("bypass_target") or puzzle.get("blocks")) or "new territory"
        blockers = [_norm(v) for v in puzzle.get("blockers", []) or [] if _norm(v)]
        subject = " / ".join(blockers) if blockers else "the blocker"
        return f"Bypassed {subject} via {action.upper()} to reach {target}" if action else f"Bypassed {subject} to reach {target}"
    if puzzle.get("_model_constraint"):
        action = _norm(puzzle.get("action"))
        blocked = _norm(puzzle.get("blocks"))
        blockers = [_norm(v) for v in puzzle.get("blockers", []) or [] if _norm(v)]
        kind = _norm(puzzle.get("kind")).casefold()
        if blockers:
            destination = blocked if blocked and blocked != action else "progress"
            action_label = action.upper() if action else "the blocked route"
            return f"Resolve {' / '.join(blockers)} blocking {action_label} toward {destination}"
        if "dark" in kind:
            return f"Satisfy the light/darkness condition at {location}"
        if action and blocked and blocked != action:
            return f"Make {action.upper()} reach {blocked}"
        if action:
            return f"Resolve the {action.upper()} condition at {location}"
        return f"Resolve the condition at {location}"
    if str(puzzle.get("kind") or "").casefold() == "discovery frontier":
        if len(owed) == 1:
            obj = owed[0]
            otype = _norm(obj.get("objective_type")) or "thing"
            name = _norm(obj.get("name") or obj.get("target")) or "unknown"
            if otype == "connection":
                action = _norm(obj.get("action"))
                return f"Discover where {action.upper()} leads from {location}" if action else f"Discover the unknown connection from {location}"
            if otype == "room":
                return f"Discover {name}"
            return f"Find {name} at {location}"
        return f"Complete discovery at {location}"
    blocked = _norm(puzzle.get("blocks"))
    action = _norm(puzzle.get("action"))
    if blocked and action:
        return f"Make {action.upper()} succeed from {location}"
    return _norm(puzzle.get("name")) or f"Solve the puzzle at {location}"


# Purpose: Convert one discovery objective into a compact world-model reference.
def _objective_ref(objective: dict[str, Any]) -> dict[str, Any]:
    """Handle objective ref for this stage of the Interactive Fiction pipeline."""
    return {
        "id": _norm(objective.get("id")) or None,
        "kind": _norm(objective.get("objective_type")) or "unknown",
        "name": _norm(objective.get("name") or objective.get("target")) or "unknown",
        "action": _norm(objective.get("action")) or None,
        "status": _norm(objective.get("status")) or "undiscovered",
    }


# Purpose: Build one compact runtime blocker connection for a puzzle constraint.
def _constraint_connection(puzzle: dict[str, Any], constraint: dict[str, Any]) -> dict[str, Any]:
    """Handle constraint connection for this stage of the Interactive Fiction pipeline."""
    blockers = [_norm(v) for v in constraint.get("blockers", []) or [] if _norm(v)]
    action = _norm(constraint.get("action") or constraint.get("blocked_action"))
    destination = _norm(constraint.get("blocks"))
    subject = " / ".join(blockers) if blockers else (_norm(constraint.get("kind")) or "boundary")
    relation = "BLOCKS"
    object_label = destination or (action.upper() if action else "progress")
    cid = _connection_id("runtime", puzzle.get("id"), subject, relation, object_label, action)
    mechanics = classify_mechanics(
        verb=action,
        relations=[relation],
        concepts=blockers,
        puzzle_kind=_norm(constraint.get("kind")),
    )
    return {
        "id": cid,
        "source": "Runtime",
        "kind": "constraint",
        "status": "confirmed",
        "subject": subject,
        "relation": relation,
        "object": object_label,
        "verb": action or None,
        "puzzle_ids": [_norm(puzzle.get("id"))],
        "mechanics": mechanics,
        "confidence": 100,
        "support_count": max(1, int(constraint.get("attempts") or 0)),
        "model_effect": f"{subject} prevents {action.upper() if action else 'progress'} at {_norm(puzzle.get('location')) or 'this location'}",
    }


# Purpose: Build a compact Game-derived connection from one semantic clue record.
def _clue_connection(
    clue: dict[str, Any],
    *,
    puzzle_ids: list[str],
    hypothesis_by_clue: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    """Handle clue connection for this stage of the Interactive Fiction pipeline."""
    clue_id = _norm(clue.get("id"))
    # A model edge must affect the model. Unattached semantic evidence can remain
    # in the tiny ingestion ledger, but it is not copied into puzzle_model until
    # it connects to a known puzzle/mechanism.
    if not puzzle_ids:
        return None
    # If Agatha already promoted this clue to a candidate action, the hypothesis
    # is the model-facing interpretation. Avoid showing a second near-duplicate
    # raw-clue row.
    if hypothesis_by_clue.get(clue_id):
        return None

    verbs = [_norm(v).casefold() for v in clue.get("verbs", []) or [] if _norm(v)]
    relations = [_norm(v).upper() for v in clue.get("relations", []) or [] if _norm(v)]
    nouns = [_norm(v) for v in clue.get("nouns", []) or [] if _norm(v)]
    concepts = [_norm(v).upper() for v in clue.get("concepts", []) or [] if _norm(v)]
    if not verbs and not relations and not clue.get("phrases"):
        return None

    subject = _norm(clue.get("source_object")) or (nouns[0] if nouns else "Game clue")
    relation = relations[0] if relations else ("SUGGESTS " + verbs[0].upper() if verbs else "SUGGESTS DIALOGUE")
    object_candidates = [noun for noun in nouns if noun.casefold() != subject.casefold()]
    object_label = object_candidates[0] if object_candidates else (_norm(clue.get("room")) or "world state")
    mechanics = classify_mechanics(
        verb=verbs[0] if verbs else "",
        relations=relations,
        concepts=concepts,
        puzzle_kind="",
    )
    confidence = min(95, 45 + min(30, int(clue.get("seen_count") or 1) * 5) + (15 if relations else 0))
    return {
        "id": _connection_id("game", clue_id, subject, relation, object_label),
        "source": "Game",
        "kind": "potential_connection",
        "status": "candidate",
        "subject": subject,
        "relation": relation,
        "object": object_label,
        "verb": verbs[0] if verbs else None,
        "puzzle_ids": puzzle_ids,
        "room_id": _norm(clue.get("room_id")) or None,
        "room": _norm(clue.get("room")) or None,
        "concepts": concepts[:12],
        "mechanics": mechanics,
        "confidence": confidence,
        "support_count": max(1, int(clue.get("seen_count") or 1)),
        "evidence_ref": clue_id or None,
        "model_effect": (
            f"May connect {subject} to {object_label} through {relation.replace('_', ' ').lower()}"
        ),
    }


# Purpose: Build Agatha's candidate-action connection from one compact clue hypothesis.
def _hypothesis_connection(hypothesis: dict[str, Any]) -> dict[str, Any]:
    """Handle hypothesis connection for this stage of the Interactive Fiction pipeline."""
    verb = _norm(hypothesis.get("verb")).casefold()
    target = _norm(hypothesis.get("target")) or "unknown target"
    required = [_norm(v) for v in hypothesis.get("required_terms", []) or [] if _norm(v)]
    puzzle_ids = [_norm(v) for v in hypothesis.get("puzzle_ids", []) or [] if _norm(v)]
    mechanics = classify_mechanics(
        verb=verb,
        concepts=required,
        target_role=_norm(hypothesis.get("target_role")),
    )
    status = _norm(hypothesis.get("status")) or "candidate"
    score = max(0, int(hypothesis.get("score") or 0))
    confidence = min(99, 50 + score // 8)
    object_label = target
    relation = "TRY"
    model_effect = f"Agatha thinks {verb.upper()} {target} may advance the puzzle"
    if required:
        model_effect += " using " + ", ".join(required)
    return {
        "id": _connection_id("agatha", hypothesis.get("id"), verb, target, ",".join(required)),
        "source": "Agatha",
        "evidence_source": "Game" if _norm(hypothesis.get("clue_id")) else None,
        "kind": "candidate_action",
        "status": status,
        "subject": target,
        "relation": relation,
        "object": verb.upper() if verb else "ACTION",
        "verb": verb or None,
        "required": required[:8],
        "puzzle_ids": puzzle_ids,
        "room_id": _norm(hypothesis.get("room_id")) or None,
        "room": _norm(hypothesis.get("room")) or None,
        "mechanics": mechanics,
        "confidence": confidence,
        "support_count": max(1, int(hypothesis.get("evidence_count") or 1)),
        "evidence_ref": _norm(hypothesis.get("clue_id")) or None,
        "model_effect": model_effect,
    }


# Purpose: Refresh the persisted compact puzzle graph from already-ingested semantic state.
def refresh_puzzle_model(graph: dict[str, Any]) -> dict[str, Any]:
    """Build the model Agatha and the UI should reason about.

    This function never reparses interpreter prose.  It consumes only compact
    first-class puzzles, constraints, semantic clue records, and already-promoted
    clue hypotheses.  Raw text remains outside this model.
    """
    analysis = graph.setdefault("analysis", {})
    room_names = {
        _norm(node.get("id")): (
            _norm(node.get("matched_room_name"))
            or _norm(node.get("name"))
        )
        for node in graph.get("nodes", []) or []
        if (
            isinstance(node, dict)
            and node.get("type") == "object"
            and str(node.get("semantic_role") or "") == "room"
            and _norm(node.get("id"))
        )
    }
    # Compiled room symbols can be internal labels such as ``(Dead_End_14)``.
    # Runtime state names are the game's human-facing room titles, so prefer one
    # whenever the structural name is missing or looks implementation-shaped.
    for node in graph.get("nodes", []) or []:
        if not isinstance(node, dict) or node.get("type") != "state":
            continue
        room_id = _norm(node.get("structural_room_id"))
        state_name = _norm(node.get("name"))
        current_name = room_names.get(room_id, "")
        if (
            room_id
            and state_name
            and (
                not current_name
                or (current_name.startswith("(") and current_name.endswith(")"))
                or "_" in current_name
            )
        ):
            room_names[room_id] = state_name
    first_class_rows = [
        dict(row) for row in graph.get("puzzles", []) or []
        if isinstance(row, dict) and _norm(row.get("id"))
    ]
    bypass_rows: list[dict[str, Any]] = []
    for row in first_class_rows:
        room_id = _norm(row.get("source_room_id"))
        if room_id in room_names:
            row["location"] = room_names[room_id]
        # Solved bypass progress is deliberately separate from the underlying
        # discovery goal and from the still-active blocker constraints. A player
        # may have reached new territory around a guard/hazard while exact exits
        # guarded by that entity remain unresolved.
        for route in row.get("bypass_routes", []) or []:
            if not isinstance(route, dict) or _norm(route.get("status")) != "solved":
                continue
            action = _norm(route.get("action"))
            target_id = _norm(route.get("target_room_id"))
            route_key = f"{_norm(row.get('id'))}|{action.casefold()}|{target_id}"
            bypass_rows.append({
                "id": "model:bypass:" + hashlib.sha1(route_key.encode("utf-8", "ignore")).hexdigest()[:16],
                "_model_bypass": True,
                "status": "solved",
                "kind": "blocker bypass",
                "source_room_id": room_id,
                "location": room_names.get(room_id, _norm(row.get("location"))),
                "action": action,
                "bypass_action": action,
                "bypass_target": _norm(route.get("target_room")) or room_names.get(target_id, target_id),
                "blocks": _norm(route.get("target_room")) or room_names.get(target_id, target_id),
                "blockers": [_norm(v) for v in route.get("blockers", []) or [] if _norm(v)],
                "constraints": [],
                "owed_objectives": [],
                "parent_puzzle_id": _norm(row.get("id")),
            })
    first_class_rows.extend(bypass_rows)
    # The catalog deliberately keeps runtime constraints separate from discovery
    # identities.  The semantic model can nevertheless expose meaningful,
    # pathfinder-relevant constraints as puzzle mechanics.  Diagnostic-only
    # compass failures remain excluded.
    constraint_rows: list[dict[str, Any]] = []
    for raw in [
        *(graph.get("unsolved_constraints", []) or []),
        *(graph.get("solved_constraints", []) or []),
    ]:
        if not isinstance(raw, dict) or not _norm(raw.get("id")):
            continue
        if str(raw.get("status") or "") != "solved" and not bool(raw.get("pathfinder_relevant")):
            continue
        row = dict(raw)
        room_id = _norm(row.get("source_room_id"))
        if room_id in room_names:
            row["location"] = room_names[room_id]
        row["id"] = "model:" + _norm(raw.get("id"))
        row["_model_constraint"] = True
        row["constraints"] = [dict(raw)]
        constraint_rows.append(row)

    hypotheses = [
        row for row in (((analysis.get("clue_hypotheses") or {}).get("records") or {}).values())
        if isinstance(row, dict)
    ]

    # Strong active hypotheses can describe real mechanisms even when no current
    # discovery frontier exists in that room (for example operating a machine or
    # changing a plant). Represent those as semantic puzzle nodes rather than
    # forcing them to disappear merely because room discovery is already solved.
    provisional_rows = first_class_rows + constraint_rows
    provisional_by_id = {_norm(row.get("id")): row for row in provisional_rows}
    unsolved_ids = {
        pid for pid, row in provisional_by_id.items()
        if _norm(row.get("status")) != "solved"
    }
    unsolved_rooms = {
        _norm(row.get("source_room_id"))
        for pid, row in provisional_by_id.items()
        if pid in unsolved_ids and _norm(row.get("source_room_id"))
    }
    synthetic_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for hypothesis in hypotheses:
        if _norm(hypothesis.get("status")) in {"retired", "shadowed"}:
            continue
        linked_unsolved = any(
            _norm(pid) in unsolved_ids
            for pid in hypothesis.get("puzzle_ids", []) or []
        )
        room_id = _norm(hypothesis.get("room_id"))
        if linked_unsolved or (room_id and room_id in unsolved_rooms):
            continue
        target = _norm(hypothesis.get("target")) or "unknown mechanism"
        key = (room_id, target.casefold())
        row = synthetic_by_key.get(key)
        if row is None:
            sid = "model:semantic:" + hashlib.sha1(
                f"{room_id}|{target.casefold()}".encode("utf-8", "ignore")
            ).hexdigest()[:16]
            row = {
                "id": sid,
                "_model_hypothesis": True,
                "status": "unsolved",
                "source_room_id": room_id or None,
                "location": room_names.get(room_id) or _norm(hypothesis.get("room")) or None,
                "kind": "semantic mechanism",
                "category": "other",
                "target": target,
                "hypothesis_ids": [],
                "constraints": [],
                "attempts": 0,
            }
            synthetic_by_key[key] = row
        hid = _norm(hypothesis.get("id"))
        if hid and hid not in row["hypothesis_ids"]:
            row["hypothesis_ids"].append(hid)
        row["attempts"] = max(int(row.get("attempts") or 0), int(hypothesis.get("attempts") or 0))

    puzzle_rows = provisional_rows + list(synthetic_by_key.values())
    puzzle_by_id = {_norm(row.get("id")): row for row in puzzle_rows}
    puzzle_ids_by_room: dict[str, list[str]] = {}
    for pid, row in puzzle_by_id.items():
        room_id = _norm(row.get("source_room_id"))
        if room_id:
            puzzle_ids_by_room.setdefault(room_id, []).append(pid)

    hypothesis_by_clue: dict[str, list[dict[str, Any]]] = {}
    for row in hypotheses:
        clue_id = _norm(row.get("clue_id"))
        if clue_id:
            hypothesis_by_clue.setdefault(clue_id, []).append(row)

    connections: dict[str, dict[str, Any]] = {}

    # Runtime constraints are confirmed model edges.
    for puzzle in puzzle_rows:
        for constraint in puzzle.get("constraints", []) or []:
            if not isinstance(constraint, dict):
                continue
            rec = _constraint_connection(puzzle, constraint)
            connections[rec["id"]] = rec

    # Game clues are candidate model edges. Same-room first-class puzzles are a
    # generic fallback when lexical linking has not yet attached the clue.
    clue_records = ((analysis.get("clue_memory") or {}).get("clues") or {})
    for clue in clue_records.values():
        if not isinstance(clue, dict):
            continue
        linked = [
            _norm(link.get("puzzle_id"))
            for link in clue.get("candidate_puzzles", []) or []
            if (
                isinstance(link, dict)
                and _norm(link.get("puzzle_id")) in puzzle_by_id
                and (
                    int(link.get("score") or 0) > 5
                    or any(str(reason).startswith("terms:") for reason in link.get("why", []) or [])
                )
            )
        ]
        rec = _clue_connection(
            clue,
            puzzle_ids=list(dict.fromkeys(linked)),
            hypothesis_by_clue=hypothesis_by_clue,
        )
        if rec is not None:
            connections[rec["id"]] = rec

    # Agatha hypotheses are higher-level interpretations of the Game evidence.
    for hypothesis in hypotheses:
        if _norm(hypothesis.get("status")) in {"retired", "shadowed"}:
            continue
        rec = _hypothesis_connection(hypothesis)
        if rec.get("room_id"):
            same_room_unsolved = [
                pid for pid in puzzle_ids_by_room.get(_norm(rec.get("room_id")), [])
                if _norm((puzzle_by_id.get(pid) or {}).get("status")) != "solved"
            ]
            rec["puzzle_ids"] = list(dict.fromkeys([
                *(rec.get("puzzle_ids") or []),
                *same_room_unsolved,
            ]))
        connections[rec["id"]] = rec

    connection_ids_by_puzzle: dict[str, list[str]] = {}
    for cid, rec in connections.items():
        for pid in rec.get("puzzle_ids", []) or []:
            if pid in puzzle_by_id:
                connection_ids_by_puzzle.setdefault(pid, []).append(cid)

    model_puzzles: dict[str, dict[str, Any]] = {}
    for pid, puzzle in puzzle_by_id.items():
        cids = connection_ids_by_puzzle.get(pid, [])
        related = [connections[cid] for cid in cids if cid in connections]
        mechanics: list[str] = []
        category = _norm(puzzle.get("category")).casefold()
        category_mechanic = {
            "access": "access",
            "darkness": "illumination",
            "prerequisite": "sequence",
            "character": "character",
            "hazard": "combat",
            "conditional": "sequence",
            "navigation": "traversal",
            "discovery": "discovery",
        }.get(category)
        if category_mechanic and category_mechanic not in mechanics:
            mechanics.append(category_mechanic)
        for name in classify_mechanics(
            verb=_norm(puzzle.get("action")),
            puzzle_kind=_norm(puzzle.get("kind")),
        ):
            if name not in mechanics:
                mechanics.append(name)
        for rec in related:
            for name in rec.get("mechanics", []) or []:
                if name not in mechanics:
                    mechanics.append(name)
        if len(mechanics) > 1 and "general" in mechanics:
            mechanics.remove("general")

        blockers = list(dict.fromkeys(
            _norm(value)
            for constraint in puzzle.get("constraints", []) or []
            if isinstance(constraint, dict)
            for value in constraint.get("blockers", []) or []
            if _norm(value)
        ))
        requirements = list(dict.fromkeys(
            _norm(value)
            for rec in related
            for value in rec.get("required", []) or []
            if _norm(value)
        ))
        candidates = [
            {
                "verb": rec.get("verb"),
                "target": rec.get("subject"),
                "required": list(rec.get("required") or []),
                "confidence": int(rec.get("confidence") or 0),
                "status": rec.get("status"),
                "source": rec.get("source"),
            }
            for rec in related
            if rec.get("kind") == "candidate_action"
        ]
        candidates.sort(key=lambda row: (-int(row.get("confidence") or 0), _norm(row.get("verb")), _norm(row.get("target"))))

        room_id = _norm(puzzle.get("source_room_id"))
        parent_puzzle_ids = [
            other_id for other_id, other in puzzle_by_id.items()
            if other_id != pid
            and not other.get("_model_constraint")
            and room_id
            and _norm(other.get("source_room_id")) == room_id
        ] if puzzle.get("_model_constraint") else []
        model_puzzles[pid] = {
            "id": pid,
            "status": _norm(puzzle.get("status")) or "unsolved",
            "goal": _puzzle_goal(puzzle),
            "room_id": room_id or None,
            "room": _norm(puzzle.get("location")) or None,
            "model_role": (
                "constraint" if puzzle.get("_model_constraint")
                else "progress" if puzzle.get("_model_bypass")
                else "mechanism" if puzzle.get("_model_hypothesis")
                else "goal"
            ),
            "parent_puzzle_ids": parent_puzzle_ids,
            "primary_type": _primary_mechanic(mechanics, _norm(puzzle.get("kind"))),
            "mechanics": mechanics,
            "world_goals": [_objective_ref(row) for row in puzzle.get("owed_objectives", []) or [] if isinstance(row, dict)],
            "blockers": blockers,
            "requirements": requirements,
            "candidate_actions": candidates[:12],
            "connection_ids": cids,
            "attempts": int(puzzle.get("attempts") or 0),
        }

    model = {
        "schema": PUZZLE_MODEL_SCHEMA,
        "types": PUZZLE_TYPE_DEFINITIONS,
        "puzzles": model_puzzles,
        "connections": connections,
        "counts": {
            "puzzles": len(model_puzzles),
            "unsolved": sum(1 for row in model_puzzles.values() if row["status"] != "solved"),
            "solved": sum(1 for row in model_puzzles.values() if row["status"] == "solved"),
            "connections": len(connections),
            "candidate_actions": sum(len(row.get("candidate_actions") or []) for row in model_puzzles.values()),
        },
    }
    analysis["puzzle_model"] = model
    return model


__all__ = [
    "PUZZLE_MODEL_SCHEMA",
    "PUZZLE_TYPE_DEFINITIONS",
    "classify_mechanics",
    "refresh_puzzle_model",
]
