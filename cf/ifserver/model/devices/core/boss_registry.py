#!/usr/bin/env python3
"""Runtime-policy registry for Devices that temporarily own parser control.

"Boss" is a runtime behavior of a Device/card, not a separate world-object
ontology.  The concrete modules therefore live in their ordinary Device
categories while this registry provides the compatibility/runtime view used by
traversal.
"""
from __future__ import annotations

from .boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext, clean_actions
from ..mechanical.vehicles import balloon_boss
from ..mechanical.containers import bank as bank_boss
from ..mechanical.machines import baseball_diamond as baseball_diamond_boss
from ..mechanical.vehicles import carousel as carousel_boss
from ..natural.people import dwarf as dwarf_boss, ghost as ghost_boss, hooded_figure as hooded_figure_boss, rogue as rogue_boss, thief as thief_boss, wizard as wizard_boss
from ..natural.people import robot as robot_boss
from ..natural.people import old_man as old_man_boss
from ..natural.people import princess as princess_boss
from ..natural.nature import earthquake as earthquake_boss


def _runtime_definition(module):
    return getattr(module, "RUNTIME_DEFINITION", getattr(module, "DEFINITION", None))


BOSS_MODULES = (
    dwarf_boss,
    thief_boss,
    rogue_boss,
    carousel_boss,
    wizard_boss,
    robot_boss,
    princess_boss,
    balloon_boss,
    bank_boss,
    baseball_diamond_boss,
    ghost_boss,
    hooded_figure_boss,
    old_man_boss,
    earthquake_boss,
)
BOSS_DEFINITIONS: tuple[BossDefinition, ...] = tuple(_runtime_definition(module) for module in BOSS_MODULES)
_BOSS_BY_ID = {definition.boss_id: definition for definition in BOSS_DEFINITIONS}


def get_boss_definition(boss_id: str) -> BossDefinition | None:
    return _BOSS_BY_ID.get(str(boss_id or "").strip().casefold())


def detect_bosses(*, command: str = "", response: str = "") -> tuple[BossDefinition, ...]:
    return tuple(d for d in BOSS_DEFINITIONS if d.matches(command=command, response=response))


def advise_bosses(context: BossRuntimeContext, *, active_boss_ids: tuple[str, ...] = ()) -> tuple[BossAdvice, ...]:
    detected_ids = {d.boss_id for d in detect_bosses(command=context.command, response=context.text)}
    eligible_ids = detected_ids | {str(v or "").strip().casefold() for v in active_boss_ids if str(v or "").strip()}
    rows: list[BossAdvice] = []
    for module in BOSS_MODULES:
        boss_id = _runtime_definition(module).boss_id
        if boss_id not in eligible_ids:
            continue
        boss_context = BossRuntimeContext(
            command=context.command,
            response=context.response,
            observation=context.observation,
            inventory=context.inventory,
            candidate_actions=context.candidate_actions,
            active=boss_id in active_boss_ids,
            runtime_state=(
                context.runtime_state.get(boss_id, {})
                if isinstance(context.runtime_state.get(boss_id), dict)
                else (context.runtime_state if str(context.runtime_state.get("boss_id") or "") == boss_id else {})
            ),
        )
        advisor = getattr(module, "advise", None)
        if advisor is None:
            continue
        advice = advisor(boss_context)
        if advice is None:
            continue
        rows.append(BossAdvice(
            boss_id=advice.boss_id,
            actions=clean_actions(list(advice.actions)),
            repeatable_actions=clean_actions(list(advice.repeatable_actions)),
            keep_active=bool(advice.keep_active),
            resolved=bool(advice.resolved),
            reason_code=str(advice.reason_code or ""),
            priority=int(advice.priority),
        ))
    rows.sort(key=lambda row: (-int(row.priority), row.boss_id))
    return tuple(rows)
