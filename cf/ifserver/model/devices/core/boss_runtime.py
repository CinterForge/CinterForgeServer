#!/usr/bin/env python3
"""Shared primitives for Interactive Fiction Boss mechanics.

A Boss is a reusable class of nondeterminism that can temporarily own parser
input around an otherwise deterministic plan.  The definitions in this package
are intentionally story-agnostic: setup/proving tools and the live ifplayer
runtime import the same source instead of maintaining separate descriptions of
combat, random navigation, timed world events, inventory staging, and similar
mechanics.

The live runtime interface is deliberately save-file independent.  Bosses are
fed only the parser traffic and semantic state the traversal engine already
knows (latest command/response, room observation, inventory, and optional
candidate actions).  A Boss may therefore recognize a mechanic and recommend a
bounded next command without requiring a pre-authored walkthrough checkpoint or
story-specific Quetzal save.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class BossDefinition:
    """Declarative identity/detection metadata shared by build and live runtime."""

    boss_id: str
    name: str
    category: str
    description: str
    response_patterns: tuple[str, ...] = ()
    command_patterns: tuple[str, ...] = ()

    def matches(self, *, command: str = "", response: str = "") -> bool:
        """Return True when observed parser traffic provides evidence for this Boss."""
        command_text = str(command or "")
        response_text = str(response or "")
        response_match = any(
            re.search(pattern, response_text, flags=re.IGNORECASE | re.MULTILINE | re.DOTALL)
            for pattern in self.response_patterns
        )
        command_match = any(
            re.search(pattern, command_text, flags=re.IGNORECASE | re.MULTILINE)
            for pattern in self.command_patterns
        )
        if self.response_patterns and self.command_patterns:
            return response_match or command_match
        if self.response_patterns:
            return response_match
        return command_match


@dataclass(frozen=True)
class BossRuntimeContext:
    """Observation-only input supplied to a Boss by live traversal.

    ``runtime_state`` is persisted by the traversal controller as ordinary graph
    analysis data.  It contains lifecycle breadcrumbs such as the command that
    first activated the Boss and its bounded intervention count; it is not a VM
    save and must never be treated as one.
    """

    command: str = ""
    response: str = ""
    observation: str = ""
    inventory: tuple[str, ...] = ()
    candidate_actions: tuple[str, ...] = ()
    active: bool = False
    runtime_state: Mapping[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(
            value for value in (
                str(self.response or ""),
                str(self.observation or ""),
            ) if value
        )

    def has(self, pattern: str) -> bool:
        return bool(re.search(pattern, self.text, flags=re.IGNORECASE | re.MULTILINE | re.DOTALL))

    def command_is(self, pattern: str) -> bool:
        return bool(re.search(pattern, str(self.command or ""), flags=re.IGNORECASE | re.MULTILINE))

    def candidates_matching(self, pattern: str) -> tuple[str, ...]:
        return tuple(
            action for action in self.candidate_actions
            if re.search(pattern, str(action or ""), flags=re.IGNORECASE | re.MULTILINE)
        )


@dataclass(frozen=True)
class BossAdvice:
    """One Boss's bounded live-runtime recommendation.

    ``repeatable_actions`` identifies commands whose hidden turn/RNG state must
    advance even if LOOK/inventory remain semantically identical.  The traversal
    engine uses that signal to preserve the authoritative child VM state rather
    than replaying the same parent forever.
    """

    boss_id: str
    actions: tuple[str, ...] = ()
    repeatable_actions: tuple[str, ...] = ()
    keep_active: bool = False
    resolved: bool = False
    reason_code: str = ""
    priority: int = 50


def clean_actions(actions: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Normalize and deduplicate parser commands while preserving order."""
    result: list[str] = []
    seen: set[str] = set()
    for value in actions:
        action = re.sub(r"\s+", " ", str(value or "")).strip()
        key = action.casefold()
        if not action or key in seen:
            continue
        seen.add(key)
        result.append(action)
    return tuple(result)
