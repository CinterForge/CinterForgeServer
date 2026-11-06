# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines currency/value semantics for spendable, tradable, or exchangeable objects.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Currency/value semantics for spendable, tradable, or exchangeable objects.

Currency is a presentation/affordance role for Treasure/Value rather than a
separate solver value class. Recognition is lexical and story-agnostic: coins,
money, credits, bullion, nuggets, tokens, notes, and related forms are
candidates. The presentation role may remain ``currency`` while planning treats
the object exactly as Treasure/Value.
"""
from __future__ import annotations
from ..language.vocabulary import CURRENCY_ACTION_VERBS, CURRENCY_NOUNS, contains_any


# Purpose: Return whether currency text.
def is_currency_text(text: str) -> bool:
    """Return whether currency text applies to the supplied value."""
    return contains_any(text, CURRENCY_NOUNS)


# Purpose: Promote a stable currency/value name to semantic_role='currency'.
def classify_node(node: dict) -> bool:
    """Promote a stable currency/value name to semantic_role='currency'."""
    name = str(node.get("name") or "")
    if not is_currency_text(name):
        return False
    role = str(node.get("semantic_role") or "object")
    if role in {"room", "portal", "portal_candidate", "container", "supporter", "plant", "liquid"}:
        return False
    node["semantic_role"] = "currency"
    node["currency_evidence"] = "lexical_name"
    return True


# Purpose: Generate ordinary parser-supported currency/value interactions.
def actions(name: str, supported) -> list[str]:
    """Generate ordinary parser-supported currency/value interactions."""
    out: list[str] = []
    for verb in CURRENCY_ACTION_VERBS:
        if supported(verb):
            cmd = f"{verb} {name}"
            if cmd not in out:
                out.append(cmd)
    return out


# Purpose: Return whether text denotes a generic payment/value resource.
def is_value_text(text: str) -> bool:
    """Return whether text denotes a generic payment/value resource.

    Currency and Treasure may remain separate presentation roles, but the solver
    treats them as the same Treasure/Value capability.
    """
    from .treasure import is_treasure_text
    return bool(is_currency_text(text) or is_treasure_text(text))
