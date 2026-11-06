#!/usr/bin/env python3
"""Rogue Boss: generic variable-length combat controlled by observed state."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimeCombatRule:
    """Bounded reactive combat episode shared by replay and live runtimes."""

    trigger_command: str
    attack_command: str
    victory_pattern: str
    recovery_responses: tuple[tuple[str, tuple[str, ...]], ...] = ()
    engagement_pattern: str = ""
    seek_command: str = ""
    trigger_baseline_index: int | None = None
    max_seek_rounds: int = 64
    max_rounds: int = 20
    suppress_baseline_count: int = 0


DEFINITION = BossDefinition(
    boss_id="rogue",
    name="Rogue",
    category="actor_combat",
    description="Variable-length combat: detect engagement, attack, observe, recover required equipment, repeat, and release only on actual victory.",
    response_patterns=(
        r"\b(?:troll|attacker|opponent|rogue)\b.{0,220}\b(?:wounded|unconscious|dead|defeated|attacks?|strikes?)\b",
    ),
    command_patterns=(r"^\s*(?:attack|kill|fight)\b",),
)


def advise_combat(
    context: BossRuntimeContext,
    *,
    boss_id: str,
    actor_pattern: str,
    priority: int = 88,
) -> BossAdvice | None:
    """Return reusable observation-driven variable-length combat advice.

    Specific actor Bosses (for example Thief or Hooded Figure) may own actor
    identity while sharing this combat lifecycle.  The helper never needs a
    walkthrough PC or VM save: it reacts only to current parser traffic and the
    candidate commands already grounded by the ordinary semantic layer.
    """
    text = context.text
    actor_seen = bool(re.search(actor_pattern, text, flags=re.IGNORECASE | re.MULTILINE | re.DOTALL))
    combat_seen = bool(re.search(
        r"\b(?:attack|attacks|attacked|strike|strikes|struck|fight|fighting|wound|wounded|"
        r"unconscious|dead|defeated|dies|killed)\w*\b",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    ))
    combat_command = context.command_is(r"^\s*(?:attack|kill|fight)\b")
    if not context.active and not (actor_seen and (combat_seen or combat_command)):
        return None

    if actor_seen and re.search(
        r"\b(?:dead|defeated|unconscious|knocked\s+out|incapacitated|dies|killed|vanishes|disappears)\b",
        text,
        flags=re.IGNORECASE | re.MULTILINE,
    ):
        return BossAdvice(boss_id=boss_id, resolved=True, reason_code="combat_victory", priority=priority)

    # If an attack just produced a non-victory combat response, repeat that exact
    # parser-supported command.  This preserves weapon/direct-object wording that
    # the story already accepted (e.g. KILL THIEF WITH KNIFE).
    if combat_command:
        action = str(context.command).strip()
        return BossAdvice(
            boss_id=boss_id,
            actions=(action,),
            repeatable_actions=(action,),
            keep_active=True,
            reason_code="continue_observed_combat",
            priority=priority,
        )

    actor_candidates = context.candidates_matching(
        rf"^\s*(?:attack|kill|fight)\b.*(?:{actor_pattern})"
    )
    candidates = actor_candidates or context.candidates_matching(r"^\s*(?:attack|kill|fight)\b")
    return BossAdvice(
        boss_id=boss_id,
        actions=candidates[:2],
        repeatable_actions=candidates[:2],
        keep_active=True,
        reason_code="engaged_combat" if candidates else "combat_action_needed",
        priority=priority,
    )


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    return advise_combat(
        context,
        boss_id=DEFINITION.boss_id,
        actor_pattern=r"(?:troll|attacker|opponent|rogue)",
        priority=88,
    )
