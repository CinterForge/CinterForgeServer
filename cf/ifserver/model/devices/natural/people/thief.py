#!/usr/bin/env python3
"""Thief Boss: stochastic theft plus actor-specific combat when observed."""
from __future__ import annotations
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from .rogue import advise_combat

DEFINITION = BossDefinition(
    boss_id="thief",
    name="Thief",
    category="actor_inventory_combat",
    description=(
        "Observed thief/pirate lifecycle: own stochastic theft and relocation, "
        "and reuse the shared Rogue variable-length combat controller when the "
        "actor is observed fighting."
    ),
    response_patterns=(
        # Actor presence is enough to give the specific Boss first ownership.
        # Advice below distinguishes a passive/theft encounter from combat using
        # the interpreter's actual response rather than a story/title switch.
        r"\b(?:thief|pirate)\b",
    ),
    command_patterns=(r"^\s*(?:attack|kill|fight)\b.*\bthief\b",),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    actor_seen = bool(re.search(r"\b(?:thief|pirate)\b", text, flags=re.IGNORECASE))
    if not actor_seen and not context.active:
        return None

    theft_seen = bool(re.search(
        r"\b(?:steal|stole|stolen|snatch|snatched|takes?|taken|rob|robbed|pilfer)\w*\b",
        text,
        flags=re.IGNORECASE,
    ))
    combat_seen = bool(re.search(
        r"\b(?:attack|attacks|attacked|strike|strikes|struck|fight|fighting|wound|wounded|"
        r"unconscious|dead|defeated|dies|killed)\w*\b",
        text,
        flags=re.IGNORECASE,
    )) or context.command_is(r"^\s*(?:attack|kill|fight)\b")

    # A fighting thief uses exactly the same bounded observation-driven combat
    # engine as the generic Rogue Boss, but Thief remains the lifecycle owner.
    if combat_seen:
        combat = advise_combat(
            context,
            boss_id=DEFINITION.boss_id,
            actor_pattern=r"thief",
            priority=92,
        )
        if combat is not None:
            return combat

    # A pirate/thief theft event is an inventory-repair obligation, not license
    # to invent combat. Prefer grounded recovery/acquisition actions and stay
    # active until ordinary state evidence no longer needs intervention.
    if theft_seen:
        candidates = context.candidates_matching(r"\b(?:take|get|recover)\b")
        return BossAdvice(
            boss_id=DEFINITION.boss_id,
            actions=candidates[:3],
            keep_active=bool(candidates),
            reason_code="stolen_inventory_recovery",
            priority=82,
        )

    # Presence alone claims actor ownership so generic Rogue does not race this
    # specific Boss. Candidate combat commands, when available, can engage; a
    # passive pirate encounter simply remains observational until theft occurs.
    candidates = context.candidates_matching(r"^\s*(?:attack|kill|fight)\b.*\bthief\b")
    return BossAdvice(
        boss_id=DEFINITION.boss_id,
        actions=candidates[:2],
        repeatable_actions=candidates[:2],
        keep_active=True,
        reason_code="thief_observed" if candidates else "actor_observed",
        priority=90,
    )
