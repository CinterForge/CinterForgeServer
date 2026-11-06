# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines treasure/value vocabulary and generic score/deposit obligation semantics.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Treasure/value vocabulary and generic score-deposit semantics.

Treasure and Value are the same solver capability.  Currency is a presentation
/ affordance label for treasure that a parser or game can spend or exchange, not
a separate planning class.  A treasure may also carry learned score, deposit,
consumption, or recoverability properties; those properties influence planning
preference but never make spending categorically illegal.
"""
from __future__ import annotations

from ..language.vocabulary import TREASURE_NOUNS

# Purpose: Return whether treasure text.
def is_treasure_text(text: str) -> bool:
    """Return whether treasure text applies to the supplied value."""
    words=set(str(text or "").casefold().replace("-"," ").split())
    return bool(words & TREASURE_NOUNS)

# Purpose: Return ``unresolved``/``fulfilled``/``none`` for one inventory item.
def treasure_score_obligation(rec: dict | None, *, lexical_treasure: bool=False) -> str:
    """Return ``unresolved``/``fulfilled``/``none`` for one inventory item.

    Lexically or structurally identified treasure starts unresolved. Runtime
    score-delta evidence can fulfill it. A later negative score delta caused by
    removing the item from its scoring destination reopens the obligation.
    """
    rec = rec or {}
    explicit = str(rec.get("score_obligation") or "").casefold().strip()
    if explicit in {"unresolved", "fulfilled"}:
        return explicit
    if bool(rec.get("score_deposited")):
        return "fulfilled"
    if lexical_treasure or bool(rec.get("treasure")):
        return "unresolved"
    return "none"

# Purpose: Whether this Treasure/Value is known low-risk to consume.
def treasure_safe_to_spend(rec: dict | None, *, lexical_treasure: bool=False) -> bool:
    """Whether this Treasure/Value is known low-risk to consume.

    False means "prefer another equivalent value if available", not "forbid
    spending".  Some games require valuable objects to be consumed.
    """
    rec = rec or {}
    if bool(rec.get("recoverable")) or bool(rec.get("renewable")):
        return True
    return treasure_score_obligation(rec, lexical_treasure=lexical_treasure) != "unresolved"
