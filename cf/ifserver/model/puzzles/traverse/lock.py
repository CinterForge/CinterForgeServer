#!/usr/bin/env python3
"""Lock puzzle: establish access through a lockable boundary with its matching key/tool."""
from __future__ import annotations

import re
from ..base import PuzzleAdvice, PuzzleDefinition, PuzzleRuntimeContext, clean_actions
from ...devices.core.capabilities import ACCESS, UNLOCK

DEFINITION = PuzzleDefinition(
    puzzle_id="lock",
    name="Locked",
    category="Getting Past Things",
    description="Unlock and open a lockable boundary with its matching known key or tool, then retry the blocked traversal.",
    required_capabilities=(UNLOCK, ACCESS),
)


def _carried(name: str, inventory: tuple[str, ...]) -> bool:
    needle = re.sub(r"\s+", " ", name).strip().casefold()
    return any(needle == re.sub(r"\s+", " ", item).strip().casefold() for item in inventory)


def advise(context: PuzzleRuntimeContext) -> PuzzleAdvice | None:
    state = dict(context.runtime_state or {})
    lock_facts = [dict(f) for f in context.facts if str(f.get("kind") or "") == "lock"]
    prior_portal = str(state.get("portal_id") or "")
    fact = next((f for f in lock_facts if str(f.get("portal_id") or "") == prior_portal), None) if prior_portal else None
    if fact is None:
        fact = lock_facts[0] if lock_facts else {}
    target = str(state.get("target") or fact.get("target") or "").strip()
    key = str(state.get("key") or fact.get("key") or "").strip()
    blocked_action = str(state.get("blocked_action") or fact.get("blocked_action") or "").strip()
    if not target:
        return None

    command = re.sub(r"\s+", " ", context.command).strip()
    response = context.response.casefold()
    active = bool(context.active or state.get("active"))
    portal_id = str(fact.get("portal_id") or state.get("portal_id") or "").strip()
    boundary_room_id = str(state.get("boundary_room_id") or fact.get("room_id") or "").strip()
    current_room_id = str(context.current_room_id or "").strip()
    # Unknown room identity must never be treated as "at the boundary".  Doing
    # so lets a persistent Lock lifecycle issue UNLOCK/OPEN remotely after a
    # specialist has travelled away to fetch its key.
    at_boundary = (
        not boundary_room_id
        or (bool(current_room_id) and current_room_id == boundary_room_id)
    )
    updates = {
        "target": target, "key": key, "blocked_action": blocked_action,
        "portal_id": portal_id, "boundary_room_id": boundary_room_id,
    }
    # A structural lock fact is permanent knowledge, while a Lock lifecycle is
    # episodic.  Once this portal was solved, do not let the permanent fact wake
    # the Puzzle on every later command.  It may wake again only when the exact
    # originally blocked traversal is tried and the interpreter reports that the
    # boundary is blocked/locked again (for example, a door that re-closes while
    # the player is away).  The blocked test is computed just below.

    # An active boundary lifecycle must not seize unrelated movement merely
    # because the player is standing in a room connected to the same portal.
    # Transit callers provide the exact proposed movement as candidate_actions.
    # Keep the Lock reservation alive, but offer no local manipulation unless
    # this turn is actually trying the blocked boundary action (or is already
    # feeding back a Lock command/result).  Without this scope guard, solving a
    # grate/door from one side can make the persistent Lock intercept WEST, EAST,
    # or any other independent exit from the adjacent room forever.
    candidate_keys = {
        re.sub(r"\s+", " ", str(value or "")).strip().casefold()
        for value in context.candidate_actions if str(value or "").strip()
    }
    if (
        active and blocked_action and candidate_keys
        and not command and not context.response
        and blocked_action.casefold() not in candidate_keys
    ):
        return PuzzleAdvice(
            DEFINITION.puzzle_id, keep_active=True, reason_code="unrelated_boundary_action",
            state_updates=updates, priority=10, reserved_devices=((key,) if key else ()),
        )

    blocked = bool(re.search(r"\b(?:locked|closed|unable to (?:descend|enter|pass|go)|cannot (?:descend|enter|pass|go)|can't (?:descend|enter|pass|go))\b", response))
    unlock_command = command.casefold().startswith("unlock ")
    open_command = command.casefold().startswith("open ")
    if state.get("resolved") and portal_id and portal_id == prior_portal:
        retrigger = bool(
            blocked_action and command.casefold() == blocked_action.casefold() and blocked
        )
        if not retrigger:
            return None
        # Start a fresh lifecycle for the same dynamic boundary.
        state.pop("resolved", None)
        updates["phase"] = "locked"
        active = True


    # Runtime observation is authoritative over a stale lifecycle ledger.  A
    # branch promotion/resume may land on the far side of a boundary after the
    # opening command was executed on the adopted VM lineage, while the semantic
    # Puzzle ledger still reflects the pre-promotion phase.  If LOOK itself says
    # the known lockable target is open, retire Lock immediately rather than
    # routing back for a key that the canonical VM no longer needs.
    observation = re.sub(r"\s+", " ", str(context.observation or "")).casefold()
    target_key = re.sub(r"\s+", " ", target).strip().casefold()
    observed_open = bool(
        target_key and (
            f"{target_key} stands open" in observation
            or f"{target_key} is open" in observation
            or f"{target_key} is already open" in observation
        )
    )
    if active and observed_open and not command and not context.response:
        updates["phase"] = "open"
        return PuzzleAdvice(
            DEFINITION.puzzle_id, resolved=True, reason_code="boundary_observed_open",
            state_updates=updates, priority=99,
        )

    # OPEN is the capability-establishing step for a Lock Puzzle.  Once that
    # phase has been confirmed, seeing the actor in a different structural room
    # is sufficient to retire the lifecycle: access through the boundary has been
    # established, and a stale private/canonical ledger must not drag the actor
    # back or intercept unrelated exits from elsewhere.
    if (
        active
        and str(state.get("phase") or "").casefold() == "open"
        and boundary_room_id and current_room_id and current_room_id != boundary_room_id
        and not command and not context.response
    ):
        return PuzzleAdvice(
            DEFINITION.puzzle_id, resolved=True, reason_code="access_established_away_from_boundary",
            state_updates=updates, priority=98,
        )

    if active and blocked_action and command.casefold() == blocked_action.casefold() and not blocked:
        return PuzzleAdvice(DEFINITION.puzzle_id, resolved=True, reason_code="blocked_traversal_succeeded", state_updates=updates, priority=96)

    if unlock_command:
        if re.search(r"\b(?:unlock|unlocked|already unlocked|not locked)\b", response) and not re.search(r"\b(?:can't|cannot|unable|doesn't|does not|won't|will not)\b", response):
            updates["phase"] = "unlocked"
            return PuzzleAdvice(DEFINITION.puzzle_id, actions=(f"open {target}",), keep_active=True, reason_code="unlock_confirmed", state_updates=updates, priority=96, reserved_devices=((key,) if key else ()))
        # Even parsers with terse success text commonly change OPEN behavior; probe OPEN next.
        if not re.search(r"\b(?:don't understand|only understood|not carrying|don't have|doesn't fit|wrong key)\b", response):
            updates["phase"] = "unlock_attempted"
            return PuzzleAdvice(DEFINITION.puzzle_id, actions=(f"open {target}",), keep_active=True, reason_code="verify_unlock_by_open", state_updates=updates, priority=95, reserved_devices=((key,) if key else ()))

    if open_command:
        if re.search(r"\b(?:open|opened|already open)\b", response) and not re.search(r"\b(?:locked|can't|cannot|unable)\b", response):
            updates["phase"] = "open"
            actions = (blocked_action,) if blocked_action else ()
            return PuzzleAdvice(DEFINITION.puzzle_id, actions=actions, keep_active=bool(actions), resolved=not bool(actions), reason_code="boundary_open", state_updates=updates, priority=97, reserved_devices=((key,) if key and actions else ()))
        if "locked" in response and key and _carried(key, context.inventory):
            updates["phase"] = "locked"
            return PuzzleAdvice(DEFINITION.puzzle_id, actions=(f"unlock {target} with {key}",), keep_active=True, reason_code="open_reports_locked", state_updates=updates, priority=97, reserved_devices=(key,))

    # Preserve the ordered Lock lifecycle across the idle ownership pass between
    # interpreter commands.  A successful UNLOCK response stores phase=unlocked;
    # rebuilding from the generic "matching key" rule on the next heartbeat would
    # otherwise restart at UNLOCK forever.  Likewise, once OPEN is confirmed, the
    # only remaining Lock-owned command is the originally blocked traversal.
    phase = str(state.get("phase") or "").strip().casefold()
    if active and at_boundary and not command and not context.response:
        if phase in {"unlocked", "unlock_attempted"}:
            return PuzzleAdvice(
                DEFINITION.puzzle_id, actions=(f"open {target}",), keep_active=True,
                reason_code="continue_after_unlock", state_updates=updates, priority=98,
                reserved_devices=((key,) if key else ()),
            )
        if phase == "open":
            actions = (blocked_action,) if blocked_action else ()
            return PuzzleAdvice(
                DEFINITION.puzzle_id, actions=actions, keep_active=bool(actions),
                resolved=not bool(actions), reason_code="continue_through_open_boundary",
                state_updates=updates, priority=98,
                reserved_devices=((key,) if key and actions else ()),
            )

    # A structural lock/key relationship is authoritative story data.  When the
    # matching key is physically carried, take ownership before broad USE probing.
    if key and _carried(key, context.inventory):
        updates["active"] = True
        if not at_boundary:
            return PuzzleAdvice(
                DEFINITION.puzzle_id, keep_active=True, reason_code="return_to_lock_boundary",
                state_updates=updates, priority=90, reserved_devices=(key,),
            )
        if blocked or active or fact:
            return PuzzleAdvice(
                DEFINITION.puzzle_id,
                actions=clean_actions((f"unlock {target} with {key}", f"open {target}")),
                keep_active=True,
                reason_code="matching_key_available",
                state_updates=updates,
                priority=94,
                reserved_devices=(key,),
            )

    # The structural portal/key relationship is enough to establish the Puzzle
    # obligation before the first failed traversal.  This is important because
    # the required Device may live elsewhere: once the boundary is discovered,
    # reserve that Device globally so ordinary service cannot drop/cycle it while
    # pathfinding acquires and returns it.
    if blocked or active or fact:
        updates["active"] = True
        return PuzzleAdvice(
            DEFINITION.puzzle_id, keep_active=True,
            reason_code="matching_key_required", state_updates=updates, priority=40,
            reserved_devices=((key,) if key else ()),
        )
    return None
