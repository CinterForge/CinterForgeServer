# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Tracks puzzle lifecycle, discovery objectives, and solve traces.
# This module is part of the reasoning layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Puzzle lifecycle, discovery objective, and solve-trace bookkeeping.

There are no story walkthroughs here. Discovery is the primary objective.
Puzzles/constraints are learned relationships around places where discovery is
still owed. Every status transition remains durable so a puzzle that reopens and
is solved again can be compared with its previous solution.
"""
from __future__ import annotations
import hashlib
import json
import re
from typing import Any

# Purpose: Handle materially changed for this operation.
def materially_changed(events: set[str]) -> bool:
    """Handle materially changed for this stage of the Interactive Fiction pipeline."""
    return bool(events & {
        "player_location_changed","target_or_world_state_changed","inventory_changed",
        "portal_state_changed","blocker_removed","capability_gained"
    })

# Purpose: Handle norm for this operation.
def _norm(v: Any) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return re.sub(r"\s+", " ", str(v or "")).strip()

# Purpose: Return the newest material solve-trace step relevant to this puzzle room.
def _latest_material_result(graph: dict[str, Any], puzzle: dict[str, Any]) -> dict[str, Any]:
    """Return the newest material solve-trace step relevant to this puzzle room."""
    room_id = str(puzzle.get("source_room_id") or "")
    steps = (((graph.get("analysis") or {}).get("solve_trace") or {}).get("steps") or [])
    for step in reversed(steps):
        if room_id and room_id not in {
            str(step.get("source_room_id") or ""), str(step.get("target_room_id") or "")
        }:
            continue
        return {
            "action": _norm(step.get("action")),
            "response": _norm(step.get("response"))[:1200],
            "target_room_id": str(step.get("target_room_id") or ""),
            "target_room": str(step.get("target_room") or ""),
            "inventory_after": list(step.get("inventory_after") or []),
            "consequences": list(step.get("consequences") or []),
            "new_rooms": list(step.get("new_rooms") or []),
            "new_objects": list(step.get("new_objects") or []),
        }
    return {}


# Purpose: Handle solution result for this operation.
def _solution_result(graph: dict[str, Any], puzzle: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """Handle solution result for this stage of the Interactive Fiction pipeline."""
    return {
        "owed_before": list(rec.get("last_unsolved_owed_objective_ids") or []),
        "catalog_action": _norm(puzzle.get("action")),
        "catalog_evidence": _norm(puzzle.get("evidence"))[:1200],
        "material_result": _latest_material_result(graph, puzzle),
    }


# Purpose: Handle fingerprint solution for this operation.
def _fingerprint_solution(result: dict[str, Any]) -> str:
    """Handle fingerprint solution for this stage of the Interactive Fiction pipeline."""
    return hashlib.sha1(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]


# Purpose: Append durable open/solve/reopen transitions for logical puzzle identities.
def update_puzzle_lifecycle(graph: dict[str, Any], current: list[dict[str, Any]]) -> None:
    """Append durable open/solve/reopen transitions for logical puzzle identities.

    Each solve stores the material result that closed the puzzle. If the same
    puzzle reopens and is solved again, ``second_solution_different`` compares
    actual discovery/action/result evidence rather than only the display label.
    """
    analysis = graph.setdefault("analysis", {})
    ledger = analysis.setdefault("puzzle_lifecycle", {
        "schema": "cinterforge.if.puzzle-lifecycle.v2", "records": {}, "events": []
    })
    ledger["schema"] = "cinterforge.if.puzzle-lifecycle.v2"
    records = ledger.setdefault("records", {})
    now_by_id = {str(p.get("id") or ""): p for p in current if str(p.get("id") or "")}

    for pid, puzzle in now_by_id.items():
        status = str(puzzle.get("status") or "unsolved")
        rec = records.setdefault(pid, {
            "puzzle_id": pid, "name": str(puzzle.get("name") or pid),
            "first_status": status, "status": status, "solution_count": 0,
            "reopen_count": 0, "solution_fingerprints": [], "solution_results": [],
            "events": [],
        })
        rec.setdefault("solution_results", [])
        old = str(rec.get("status") or "")

        if status != "solved":
            rec["last_unsolved_owed_objective_ids"] = list(puzzle.get("owed_objective_ids") or [])
            rec["last_unsolved_blocks"] = str(puzzle.get("blocks") or "")

        if old != status:
            event_type = "status_changed"
            result = None
            if old == "solved" and status != "solved":
                event_type = "reopened"
                rec["reopen_count"] = int(rec.get("reopen_count") or 0) + 1
            elif old != "solved" and status == "solved":
                event_type = "solved"
                result = _solution_result(graph, puzzle, rec)
                fp = _fingerprint_solution(result)
                prior = list(rec.get("solution_fingerprints") or [])
                rec["solution_count"] = int(rec.get("solution_count") or 0) + 1
                rec["solution_fingerprints"] = prior + [fp]
                rec.setdefault("solution_results", []).append(result)
                rec["second_solution_different"] = bool(len(prior) >= 1 and fp != prior[-1])
            event = {
                "type": event_type, "from": old, "to": status,
                "action": puzzle.get("action"), "evidence": _norm(puzzle.get("evidence"))[:900],
            }
            if result is not None:
                event["solution_result"] = result
            rec.setdefault("events", []).append(event)
            ledger.setdefault("events", []).append({"puzzle_id": pid, **event})
        elif status == "solved" and int(rec.get("solution_count") or 0) == 0:
            result = _solution_result(graph, puzzle, rec)
            fp = _fingerprint_solution(result)
            rec["solution_count"] = 1
            rec["solution_fingerprints"] = [fp]
            rec.setdefault("solution_results", []).append(result)
            rec.setdefault("events", []).append({
                "type": "solved", "from": "unknown", "to": "solved",
                "action": puzzle.get("action"), "evidence": _norm(puzzle.get("evidence"))[:900],
                "solution_result": result,
            })
        rec["status"] = status
        rec["name"] = str(puzzle.get("name") or rec.get("name") or pid)


# Purpose: Preserve material execution evidence for later solve optimization.
def record_solve_trace(
    graph: dict[str, Any], *, source_room_id: str, source_room: str,
    target_room_id: str, target_room: str, action: str, response: str,
    source_state: str, target_state: str, inventory_before: list[str],
    inventory_after: list[str], consequences: set[str],
    new_rooms: list[str] | None = None, new_objects: list[str] | None = None
) -> None:
    """Preserve material execution evidence for later solve optimization.

    This is intentionally richer than a transcript: it stores the exact action,
    state transition, inventory pre/post conditions, semantic consequences, and
    discoveries needed to later build a short deterministic replay plan.
    """
    if not consequences and not new_rooms and not new_objects:
        return
    analysis = graph.setdefault("analysis", {})
    trace = analysis.setdefault("solve_trace", {
        "schema": "cinterforge.if.solve-trace.v1", "steps": []
    })
    step = {
        "source_state": source_state or None, "target_state": target_state or None,
        "source_room_id": source_room_id or None, "source_room": source_room,
        "target_room_id": target_room_id or None, "target_room": target_room,
        "action": _norm(action), "response": _norm(response)[:1200],
        "inventory_before": sorted({_norm(v) for v in inventory_before if _norm(v)}),
        "inventory_after": sorted({_norm(v) for v in inventory_after if _norm(v)}),
        "consequences": sorted(consequences),
        "new_rooms": list(new_rooms or []), "new_objects": list(new_objects or []),
    }
    # Exact duplicate transitions add no optimization information.
    steps = trace.setdefault("steps", [])
    key = (step["source_state"], step["action"], step["target_state"])
    if not any((s.get("source_state"), s.get("action"), s.get("target_state")) == key for s in steps[-500:]):
        steps.append(step)
