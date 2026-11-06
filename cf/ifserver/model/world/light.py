# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Tracks portable/environmental illumination semantics and durable light-state evidence.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Portable/environmental illumination semantics and durable state memory."""
from __future__ import annotations
import re
from typing import Any
from ..language.vocabulary import (
    DARKNESS_PHRASES,
    DARKNESS_REQUIRED_PHRASES,
    DEAD_BATTERY_PHRASES,
    DEPLETED_FUEL_PHRASES,
    ILLUMINATION_EVIDENCE_TERMS,
    LIGHT_ACTION_VERBS,
    LIGHT_ACTIVATION_OPERATIONS,
    LIGHT_COMMAND_PREFIXES,
    LIGHT_FAILURE_PHRASES,
    LIGHT_NOUNS,
    LIGHT_SOURCE_COMMAND_PATTERN,
    LIGHT_SOURCE_OPERATION_VERBS,
    LIGHT_DEPENDENCY_PATTERN_TEMPLATES,
    LIGHT_OFF_OPERATIONS,
    LIGHT_ON_OPERATIONS,
    contains_any,
)

# Purpose: Return whether light text.
def is_light_text(text: str) -> bool:
    """Return whether light text applies to the supplied value."""
    return contains_any(text, LIGHT_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name: str, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in LIGHT_ACTION_VERBS if supported(verb)]

# Purpose: Handle norm for this operation.
def _norm(text: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\s+", " ", str(text or "")).strip()

# Purpose: Learn room illumination requirements and light-source state from evidence.
def record_illumination_evidence(
    graph: dict[str, Any], *, room_id: str, room_name: str, action: str,
    response: str, observation: str, state: str, inventory_names: list[str] | None = None
) -> None:
    """Learn room illumination requirements and light-source state from evidence."""
    analysis = graph.setdefault("analysis", {})
    memory = analysis.setdefault("illumination_memory", {
        "schema": "cinterforge.if.illumination.v1", "rooms": {}, "sources": {}
    })
    text = _norm(" ".join((response, observation))).casefold()
    inventory_names = [_norm(v) for v in (inventory_names or []) if _norm(v)]
    room = memory.setdefault("rooms", {}).setdefault(room_id or room_name or "unknown", {
        "room_id": room_id or None, "room": room_name, "requirement": "unknown",
        "evidence": [], "observed_light_states": [],
    })

    active_carried_sources = []
    for source in (memory.get("sources") or {}).values():
        source_name = _norm(source.get("name"))
        if (
            source_name
            and str(source.get("state") or "") == "lit"
            and any(source_name.casefold() == item.casefold() for item in inventory_names)
        ):
            active_carried_sources.append(source_name)
    context = "portable_light_active" if active_carried_sources else "no_known_portable_light"
    if context not in room.setdefault("observed_light_states", []):
        room["observed_light_states"].append(context)

    requirement = None
    if any(p in text for p in DARKNESS_PHRASES):
        requirement = "requires_light"
    if any(p in text for p in DARKNESS_REQUIRED_PHRASES):
        requirement = "requires_dark"
    # A successful room observation with no darkness evidence and no active
    # carried light source proves that this state does not require portable
    # illumination. If later evidence contradicts that, retain state_dependent.
    action_head = _norm(action).casefold()
    manipulating_light = any(
        action_head.startswith(prefix)
        for prefix in LIGHT_COMMAND_PREFIXES
    )
    if (
        requirement is None
        and observation
        and context == "no_known_portable_light"
        and not manipulating_light
    ):
        requirement = "indifferent"

    if requirement:
        prior = str(room.get("requirement") or "unknown")
        if prior == "unknown" or prior == requirement:
            room["requirement"] = requirement
        elif prior != requirement:
            room["requirement"] = "state_dependent"
        sample = {"state": state, "action": action, "response": _norm(response)[:700], "requirement": requirement}
        evidence = room.setdefault("evidence", [])
        if sample not in evidence[-16:]:
            evidence.append(sample)
            if len(evidence) > 32: del evidence[:-32]

    # Light-source state is learned from the command plus response. This is
    # capability memory, not a guarantee that the source remains usable forever.
    action_norm = _norm(action)
    m = re.match(LIGHT_SOURCE_COMMAND_PATTERN, action_norm, flags=re.I)
    if m:
        # The vocabulary pattern historically captures only the source name
        # (for example ``use lamp`` -> ``lamp``).  Older semantic code assumed
        # the operation was also captured and unconditionally read group(2),
        # which crashes traversal as soon as any light-shaped command matches.
        # Derive the command head from the authoritative operation vocabulary so
        # both the existing one-group STORY vocabulary and any future two-group
        # pattern remain valid.
        if (m.lastindex or 0) >= 2:
            operation, name = m.group(1).casefold(), m.group(2).strip()
        else:
            name = m.group(1).strip()
            action_low = action_norm.casefold()
            operation = next((
                verb.casefold()
                for verb in sorted(LIGHT_SOURCE_OPERATION_VERBS, key=len, reverse=True)
                if action_low == verb.casefold() or action_low.startswith(verb.casefold() + " ")
            ), "")
            if not operation:
                # A matched light-source command without a recognized operation
                # indicates inconsistent vocabulary data.  Ignore it as light
                # state evidence rather than terminating the whole solver.
                return
        source = memory.setdefault("sources", {}).setdefault(name.casefold(), {
            "name": name, "provides_light": True, "state": "unknown",
            "powered": "unknown", "fuel_state": "unknown", "required_items": [],
            "activation_commands": [], "state_history": [], "evidence": [],
        })
        response_l = _norm(response).casefold()
        failed = any(p in response_l for p in LIGHT_FAILURE_PHRASES)
        if not failed:
            if operation in LIGHT_ON_OPERATIONS:
                source["state"] = "lit"
            elif operation in LIGHT_OFF_OPERATIONS:
                source["state"] = "unlit"
        if any(p in response_l for p in DEAD_BATTERY_PHRASES):
            source["powered"] = "depleted"
        if any(p in response_l for p in DEPLETED_FUEL_PHRASES):
            source["fuel_state"] = "depleted"
        if not failed and operation in LIGHT_ACTIVATION_OPERATIONS:
            if action not in source.setdefault("activation_commands", []):
                source["activation_commands"].append(action)
        source.setdefault("state_history", []).append({
            "state": state, "room_id": room_id or None, "action": action,
            "light_state": source.get("state"), "powered": source.get("powered"),
            "fuel_state": source.get("fuel_state"),
        })
        if len(source["state_history"]) > 48: del source["state_history"][:-48]
        source.setdefault("evidence", []).append({
            "state": state, "room_id": room_id or None, "action": action,
            "response": _norm(response)[:700]
        })
        if len(source["evidence"]) > 32: del source["evidence"][:-32]

    # Successful item-on-light-source operations preserve dependencies such as
    # batteries, oil, fuel, matches, or another enabling tool. We learn only
    # from a non-refusal response and an already known light-source noun.
    action_n = _norm(action)
    response_low = _norm(response).casefold()
    failed_dependency = any(p in response_low for p in LIGHT_FAILURE_PHRASES)
    if not failed_dependency:
        for source_key, source in (memory.get("sources") or {}).items():
            source_name = _norm(source.get("name"))
            if not source_name or source_name.casefold() not in action_n.casefold():
                continue
            escaped_source = re.escape(source_name)
            patterns = tuple(
                template.format(source=escaped_source)
                for template in LIGHT_DEPENDENCY_PATTERN_TEMPLATES
            )
            for pattern in patterns:
                match = re.match(pattern, action_n, flags=re.I)
                if not match:
                    continue
                item = _norm(match.group(1))
                if item and item not in source.setdefault("required_items", []):
                    source["required_items"].append(item)
                if action_n and action_n not in source.setdefault("activation_commands", []):
                    source["activation_commands"].append(action_n)
                break

    # Explicit prose can establish a source even before it is manipulated.
    if any(word in text for word in LIGHT_NOUNS) and any(p in text for p in ILLUMINATION_EVIDENCE_TERMS):
        for noun in LIGHT_NOUNS:
            if noun in text:
                source = memory.setdefault("sources", {}).setdefault(noun, {
                    "name": noun, "provides_light": True, "state": "unknown",
                    "powered": "unknown", "fuel_state": "unknown", "required_items": [],
                    "activation_commands": [], "state_history": [], "evidence": [],
                })
                break
