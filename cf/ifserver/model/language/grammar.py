# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines parser-grammar helpers used to turn semantic actions into legal command forms.
# This module is part of the language layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Parser-grammar boundary for semantic command generation.

Concept modules propose plausible intents, but only parser-supported verb heads
should enter the expensive traversal frontier. This is the guard that prevents
semantic vocabulary from recreating the old combinatorial garbage grammar.
"""
from __future__ import annotations

# Purpose: Handle verb supported for this operation.
def verb_supported(verb: str, dictionary: set[str], parser_verbs: set[str]) -> bool:
    """Handle verb supported for this stage of the Interactive Fiction pipeline."""
    head=str(verb or "").split()[0].casefold()
    return bool(head) and (not dictionary or head in dictionary or head in parser_verbs)

# Purpose: Handle dedupe for this operation.
def dedupe(commands):
    """Handle dedupe for this stage of the Interactive Fiction pipeline."""
    out=[]; seen=set()
    for command in commands:
        command=" ".join(str(command or "").split())
        if command and command not in seen:
            seen.add(command); out.append(command)
    return out
