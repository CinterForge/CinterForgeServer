# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Compares inventory states and reasons about involuntary loss and recovery obligations.
# This module is part of the world layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Inventory comparison and involuntary-loss reasoning helpers."""
from __future__ import annotations

from ..language.vocabulary import INVENTORY_REMOVAL_ACTION_VERBS

import re


# Purpose: Handle norm for this operation.
def _norm(value: str) -> str:
    """Handle norm for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(value or "").casefold().replace("-", " ").split())


# Purpose: Handle inventory changed for this operation.
def inventory_changed(before:str,after:str)->bool:
    """Handle inventory changed for this stage of the Interactive Fiction pipeline."""
    return " ".join(str(before or "").split()) != " ".join(str(after or "").split())


# Purpose: Return normalized-before names no longer represented after the command.
def removed_items(before: list[str], after: list[str]) -> list[str]:
    """Return normalized-before names no longer represented after the command."""
    after_norm = [_norm(v) for v in after if _norm(v)]
    removed=[]
    for item in before:
        name=_norm(item)
        if not name:
            continue
        if not any(name == other or name in other or other in name for other in after_norm):
            removed.append(" ".join(str(item).split()))
    return removed


# Purpose: Whether *action* deliberately transfers/consumes the named carried item.
def action_intends_inventory_removal(action: str, item: str) -> bool:
    """Whether *action* deliberately transfers/consumes the named carried item."""
    command=_norm(action)
    name=_norm(item)
    if not command or not name:
        return False
    head=(command.split() or [""])[0]
    if head not in INVENTORY_REMOVAL_ACTION_VERBS:
        return False
    # Require the removed item's name (or a stable significant token) to occur
    # in the command. This prevents a thief event during an unrelated GIVE from
    # being misclassified as intentional loss of every carried object.
    if name in command:
        return True
    significant=[w for w in name.split() if len(w) > 2]
    return bool(significant and any(re.search(rf"\b{re.escape(w)}\b", command) for w in significant))


# Purpose: Find carried items that disappeared without the submitted command doing it.
def unexpected_inventory_losses(before: list[str], after: list[str], action: str) -> list[str]:
    """Find carried items that disappeared without the submitted command doing it."""
    return [item for item in removed_items(before, after) if not action_intends_inventory_removal(action, item)]
