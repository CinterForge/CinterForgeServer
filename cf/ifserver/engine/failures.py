# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Classifies command and VM failures so the traversal scheduler can recover without hiding real errors.
# It centralizes retry/rejection semantics used by authoritative traversal and speculative probing.
# Failure handling here must preserve diagnosability and must not manufacture puzzle progress.
# =============================================================================

"""Classify interpreter failures and runtime evidence so traversal can distinguish blocked actions from useful semantic progress.

Architecture notes:
- Canonical solver/runtime state remains the source of truth.
- Persisted references should remain portable and relative to the story output tree.
- Presentation data may describe state but must never become a second mutable model.
- Authoritative VM mutation stays on the designated single-writer traversal path.
"""

from __future__ import annotations

# Purpose: Collapse only parser-proven/common command synonyms for semantic memory.
def _normalized_action_family(action: str) -> str:
    """Collapse only parser-proven/common command synonyms for semantic memory.

    TAKE/GET are the one deliberately universal family used here.  Parser
    rejection is never stored under this family key, so a title that accepts
    only one spelling still gets the alternate spelling tested.
    """
    normalized = re.sub(r"\s+", " ", str(action or "").casefold()).strip()
    match = re.match(FAILURE_ACQUISITION_FAMILY_PATTERN, normalized)
    if match:
        return f"take {match.group(2)}"
    return normalized


# Purpose: Compact visible-room context, excluding transcript/move-count churn.
def _failure_observation_context(probe: dict[str, Any]) -> str:
    """Compact visible-room context, excluding transcript/move-count churn."""
    observation = str(probe.get("observation") or "")
    room = _room_label(observation)
    visible = _extract_last_look(observation) or _current_room_observation(observation, room)
    visible = re.sub(r"\bScore:\s*-?\d+\b", " ", visible, flags=re.IGNORECASE)
    visible = re.sub(r"\bMoves?:\s*\d+\b", " ", visible, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", visible.casefold()).strip()


# Purpose: Semantic context for suppressing already-useless object actions.
def _failed_action_context_key(
    probe: dict[str, Any],
    action: str,
    *,
    stable: bool = False,
) -> str:
    """Semantic context for suppressing already-useless object actions.

    Exact failures include inventory. Stable interpreter refusals intentionally
    do not: picking up an unrelated object must not resurrect TAKE SCENERY or
    TAKE CREATURE across hundreds of otherwise-equivalent VM states.
    """
    room = _room_label(str(probe.get("observation") or "")).casefold().strip()
    observation = _failure_observation_context(probe)
    # Repeated-title worlds (mazes, canyons, mirrored areas) can expose distinct
    # physical rooms with byte-identical LOOK text and inventory.  A failure in
    # one of those rooms must never suppress the same command in another exact
    # structural room.  In particular, suppressing a movement command this way
    # can falsely satisfy the unvisited-neighbor geographic gate without ever
    # sending the owed exit to the interpreter.  Include structural identity in
    # both exact and stable failure contexts whenever it is known.  Unknown
    # identity deliberately remains a separate bucket rather than borrowing a
    # failure from a resolved room.
    structural_room_id = str(probe.get("structural_room_id") or "").strip() or "<unresolved>"
    normalized_action = _normalized_action_family(action) if stable else re.sub(
        r"\s+", " ", str(action or "").casefold()
    ).strip()
    parts = [
        "stable" if stable else "exact",
        structural_room_id,
        room,
        observation,
        normalized_action,
    ]
    if not stable:
        inventory = "|".join(sorted(_normalized_object_name(v) for v in _inventory_names(probe) if v))
        parts.insert(3, inventory)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


# Purpose: Handle stable failure response for this operation.
def _stable_failure_response(outcome: str, response: str) -> bool:
    """Handle stable failure response for this stage of the Interactive Fiction pipeline."""
    if str(outcome) == "parser_rejected":
        return False
    text = re.sub(r"\s+", " ", str(response or "").casefold()).strip()
    stable_tokens = PORTABILITY_FAILURE_PHRASES
    return any(token in text for token in stable_tokens)


# Purpose: Handle failed action is repeat for this operation.
def _failed_action_is_repeat(
    failed_actions: dict[str, dict[str, Any]],
    probe: dict[str, Any],
    action: str,
    *,
    stable_only: bool = False,
) -> bool:
    """Handle failed action is repeat for this stage of the Interactive Fiction pipeline."""
    if _failed_action_context_key(probe, action, stable=True) in failed_actions:
        return True
    return (not stable_only) and _failed_action_context_key(probe, action, stable=False) in failed_actions


# Purpose: Handle remember failed action for this operation.
def _remember_failed_action(
    failed_actions: dict[str, dict[str, Any]],
    probe: dict[str, Any],
    action: str,
    *,
    outcome: str,
    response: str,
) -> None:
    """Handle remember failed action for this stage of the Interactive Fiction pipeline."""
    record = {
        "room": _room_label(str(probe.get("observation") or "")),
        "action": str(action),
        "action_family": _normalized_action_family(action),
        "outcome": str(outcome),
        "response": str(response or "")[:1000],
        "inventory": str(probe.get("inventory_text") or ""),
    }
    failed_actions[_failed_action_context_key(probe, action, stable=False)] = dict(record)
    if _stable_failure_response(outcome, response):
        stable_record = dict(record)
        stable_record["stable_across_inventory"] = True
        failed_actions[_failed_action_context_key(probe, action, stable=True)] = stable_record
