#!/usr/bin/env python3
"""Baseball Diamond Boss: probabilistic maze traversal after the diamond puzzle."""
from __future__ import annotations
from dataclasses import dataclass
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from ...core.base import DeviceDefinition


@dataclass(frozen=True)
class RuntimeMazeRule:
    name: str
    trigger_baseline_index: int
    trigger_command: str
    target_context_pattern: str
    probe_commands: tuple[str, ...]
    suppress_baseline_count: int = 0
    max_attempts: int = 128


DEFINITION = DeviceDefinition(
    device_id='baseball_diamond',
    name='Baseball Diamond',
    kind='navigation_control',
    aliases=('baseball diamond',),
    provides=('stochastic_navigation',),
    accepts=('movement',),
    evidence_policy="runtime",
    notes='Rule-driven navigation device whose probabilistic exits must be learned from observed outcomes.',
)


RUNTIME_DEFINITION = BossDefinition(
    boss_id="baseball_diamond",
    name="Baseball Diamond",
    category="stochastic_navigation",
    description="Oddly-Angled Room/Baseball Diamond lifecycle, including bounded probabilistic post-solve navigation until the true exit state is observed.",
    response_patterns=(r"\bOddly-Angled Room\b", r"\b(?:home plate|baseball|club)\b"),
)

_PROBES = ("west", "north", "east", "south", "ne", "nw", "se", "sw")


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    if not RUNTIME_DEFINITION.matches(command=context.command, response=context.text) and not context.active:
        return None
    candidates = context.candidates_matching(
        r"^\s*(?:west|north|east|south|ne|nw|se|sw)\s*$"
    )
    actions = tuple(dict.fromkeys((*candidates, *_PROBES)))
    return BossAdvice(
        boss_id=RUNTIME_DEFINITION.boss_id,
        actions=actions,
        repeatable_actions=actions,
        keep_active=True,
        reason_code="probabilistic_maze_search",
        priority=83,
    )
