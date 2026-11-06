# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Tracks portal semantics and durable open/closed/locked state evidence.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Portal semantics and durable portal-state memory."""
from __future__ import annotations
import re
from typing import Any
from ..language.vocabulary import (
    PORTAL_ACTION_VERBS,
    PORTAL_BLOCKED_PHRASES,
    PORTAL_CLOSED_STATE_PATTERN,
    PORTAL_FAILURE_PHRASES,
    PORTAL_LOCKED_STATE_PATTERN,
    PORTAL_NOUNS,
    PORTAL_OPEN_STATE_PATTERN,
    PORTAL_TRAVERSAL_VERBS,
    PORTAL_WITH_ITEM_PATTERN,
    contains_any,
)

# Purpose: Return whether portal text.
def is_portal_text(text):
    """Return whether portal text applies to the supplied value."""
    return contains_any(text, PORTAL_NOUNS)

# Purpose: Handle actions for this operation.
def actions(name, supported):
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    return [f"{verb} {name}" for verb in PORTAL_ACTION_VERBS if supported(verb)]

# Purpose: Handle norm for this operation.
def _norm(v: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\s+", " ", str(v or "")).strip()

# Purpose: Track known portal state, required items, and successful commands.
def record_portal_evidence(
    graph: dict[str, Any], *, room_id: str, room_name: str, state: str,
    action: str, response: str, observation: str, visible_nodes: list[dict[str, Any]]
) -> None:
    """Track known portal state, required items, and successful commands."""
    analysis = graph.setdefault("analysis", {})
    memory = analysis.setdefault("portal_memory", {
        "schema": "cinterforge.if.portals.v1", "portals": {}
    })
    action_n = _norm(action)
    response_n = _norm(response)
    combined = f"{response_n} {_norm(observation)}".casefold()

    candidates = []
    for node in visible_nodes:
        role = str(node.get("semantic_role") or "")
        tags = {str(v) for v in node.get("semantic_tags", []) or []}
        if role in {"portal","portal_candidate"} or "portal" in tags or is_portal_text(str(node.get("name") or "")):
            name = _norm(node.get("name"))
            if name:
                candidates.append((str(node.get("id") or ""), name))
    # If action names a portal-like noun, preserve it even if structural matching is incomplete.
    for noun in PORTAL_NOUNS:
        if re.search(rf"\b{re.escape(noun)}\b", action_n.casefold()) or re.search(rf"\b{re.escape(noun)}\b", combined):
            if not any(noun == n.casefold() for _, n in candidates):
                candidates.append(("", noun))

    for portal_id, name in candidates[:8]:
        key = portal_id or f"{room_id}:{name.casefold()}"
        rec = memory.setdefault("portals", {}).setdefault(key, {
            "portal_id": portal_id or None, "name": name, "room_id": room_id or None,
            "room": room_name, "open": "unknown", "locked": "unknown",
            "passable": "unknown", "required_items": [], "open_commands": [],
            "unlock_commands": [], "traversal_commands": [], "evidence": [],
        })
        low = combined
        if re.search(PORTAL_OPEN_STATE_PATTERN, low):
            rec["open"] = "open"
        if re.search(PORTAL_CLOSED_STATE_PATTERN, low) or "tightly closed" in low:
            rec["open"] = "closed"
        if "locked" in low and "unlocked" not in low:
            rec["locked"] = "locked"
        if "unlocked" in low or "not locked" in low:
            rec["locked"] = "unlocked"
        if any(p in low for p in PORTAL_BLOCKED_PHRASES):
            rec["passable"] = "blocked"

        head = action_n.casefold().split(" ",1)[0] if action_n else ""
        response_low = response_n.casefold()
        failed = any(p in response_low for p in PORTAL_FAILURE_PHRASES) or bool(re.search(PORTAL_LOCKED_STATE_PATTERN, response_low))
        if head == "open" and not failed:
            rec["open"] = "open"
            if action_n not in rec["open_commands"]: rec["open_commands"].append(action_n)
        elif head == "close" and not failed:
            rec["open"] = "closed"
        elif head == "unlock" and not failed:
            rec["locked"] = "unlocked"
            if action_n not in rec["unlock_commands"]: rec["unlock_commands"].append(action_n)
        elif head == "lock" and not failed:
            rec["locked"] = "locked"

        if head in PORTAL_TRAVERSAL_VERBS and not failed:
            rec["passable"] = "passable"
            if action_n not in rec["traversal_commands"]: rec["traversal_commands"].append(action_n)

        with_item = re.search(PORTAL_WITH_ITEM_PATTERN, action_n, flags=re.I)
        if with_item and not failed:
            item = _norm(with_item.group(1))
            if item and item not in rec["required_items"]:
                rec["required_items"].append(item)

        rec.setdefault("evidence", []).append({
            "state": state, "action": action_n, "response": response_n[:700],
        })
        if len(rec["evidence"]) > 40: del rec["evidence"][:-40]
