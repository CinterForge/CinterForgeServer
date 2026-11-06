#!/usr/bin/env python3
"""Princess Boss: Zork II autonomous escort / garden-daemon lifecycle."""
from __future__ import annotations
from dataclasses import dataclass
import re
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext


@dataclass(frozen=True)
class RuntimePrincessRule:
    trigger_command: str = "kiss princess"
    activation_pattern: str = r"(?is)thank you for rescuing me from that horrid worm"
    release_pattern: str = r"(?is)(?:princess.{0,500}(?:gold(?:en)? key|rose)|(?:gold(?:en)? key|rose).{0,500}princess)"
    # The verified ZWalker stream deliberately spends this turn with EAST while
    # the princess/unicorn daemon advances.  Depending on interpreter RNG/timing,
    # the player may already be in Formal Garden, where EAST is intentionally a
    # rejected turn.  That rejection is daemon progress, not route divergence.
    nonfatal_probe_baseline_index: int = 120
    nonfatal_probe_command: str = "east"
    nonfatal_probe_pattern: str = r"(?is)you can't go that way"


DEFINITION = BossDefinition(
    boss_id="princess",
    name="Princess",
    category="autonomous_agent",
    description="Autonomous princess/unicorn escort daemon; owns timing-only probe turns until the garden reward state is observed.",
    response_patterns=(
        r"\bprincess\b",
        r"\bsecret passage\b",
        r"\bunicorn\b",
    ),
    command_patterns=(r"^\s*(?:kiss princess|wait)\s*$",),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    text = context.text
    if not DEFINITION.matches(command=context.command, response=text) and not context.active:
        return None
    if re.search(r"(?is)(?:princess.{0,500}(?:gold(?:en)? key|rose)|(?:gold(?:en)? key|rose).{0,500}princess)", text):
        return BossAdvice(boss_id=DEFINITION.boss_id, resolved=True, reason_code="garden_reward_observed", priority=82)
    return BossAdvice(
        boss_id=DEFINITION.boss_id,
        keep_active=True,
        reason_code="escort_daemon_active",
        priority=82,
    )
