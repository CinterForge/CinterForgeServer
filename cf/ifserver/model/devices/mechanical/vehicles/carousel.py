#!/usr/bin/env python3
"""Carousel Boss: randomized exits whose destination must be observed."""
from __future__ import annotations
from dataclasses import dataclass
from ...core.boss_runtime import BossAdvice, BossDefinition, BossRuntimeContext
from ...core.base import DeviceDefinition


@dataclass(frozen=True)
class RuntimeCarouselRule:
    trigger_command: str
    target_room_pattern: str
    retry_command: str
    return_commands: tuple[tuple[str, str], ...]
    trigger_baseline_index: int | None = None
    trigger_context_pattern: str = ""
    carousel_room_pattern: str = r"(?im)^\s*Carousel Room\s*$"
    max_attempts: int = 64


DEFINITION = DeviceDefinition(
    device_id='carousel',
    name='Carousel',
    kind='vehicle',
    aliases=('carousel',),
    provides=('stochastic_navigation',),
    accepts=('movement',),
    evidence_policy="runtime",
    notes='Rotating transport/navigation device whose exits must be resolved from observed destinations.',
)


RUNTIME_DEFINITION = BossDefinition(
    boss_id="carousel",
    name="Carousel",
    category="stochastic_navigation",
    description="Randomized navigation that owns movement until the required destination is actually observed.",
    response_patterns=(r"(?im)^\s*Carousel Room\s*$", r"\bcarousel\b.{0,160}\b(?:spins?|rotates?|direction|exit)\b"),
)


def advise(context: BossRuntimeContext) -> BossAdvice | None:
    if not RUNTIME_DEFINITION.matches(command=context.command, response=context.text) and not context.active:
        return None
    movement = context.candidates_matching(
        r"^\s*(?:north|south|east|west|n|s|e|w|ne|nw|se|sw|up|down|u|d|in|out)\s*$"
    )
    if context.command_is(r"^\s*(?:north|south|east|west|n|s|e|w|ne|nw|se|sw|up|down|u|d|in|out)\s*$"):
        movement = (str(context.command).strip(), *movement)
    return BossAdvice(
        boss_id=RUNTIME_DEFINITION.boss_id,
        actions=movement[:8],
        repeatable_actions=movement[:8],
        keep_active=True,
        reason_code="randomized_exit_retry",
        priority=82,
    )
