# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Generates clue-driven dialogue and spoken-command semantics.
# This module is part of the language layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Clue-driven dialogue semantics.

Dialogue is never generated as an unrestricted verb/noun matrix. Candidate
phrases must come from recorded game text and be grounded to the current room,
visible objects, a linked puzzle, or a visible character.
"""
from __future__ import annotations
import re
from typing import Any

# Purpose: Handle actions for this operation.
def actions(candidates: list[dict[str, Any]], supported) -> tuple[list[str], list[dict[str, Any]]]:
    """Handle actions for this stage of the Interactive Fiction pipeline."""
    commands: list[str] = []
    plans: list[dict[str, Any]] = []

    # Purpose: Add the requested value.
    def add(command: str) -> None:
        """Handle add for this stage of the Interactive Fiction pipeline."""
        command = " ".join(str(command or "").split())
        if command and command not in commands:
            commands.append(command)

    for rec in candidates[:8]:
        phrase = str(rec.get("phrase") or "").strip()
        if not phrase:
            continue

        # Classic IF incantations are often a sequence of zero-object parser
        # commands rather than SAY <phrase>. Preserve the authored order when
        # every word is independently parser-supported.
        phrase_words = [word.casefold() for word in re.findall(r"[A-Za-z][A-Za-z'-]*", phrase)]
        # A one-word authored incantation can itself be a parser verb (XYZZY,
        # PLUGH, etc.).  Treat it exactly like a multi-word chant when the
        # story's own grammar says the bare word is executable.  We do not add
        # arbitrary vocabulary: both the clue extractor and parser grammar must
        # independently support the command.
        if len(phrase_words) == 1 and supported(phrase_words[0]):
            add(phrase_words[0])
        elif 2 <= len(phrase_words) <= 8 and all(supported(word) for word in phrase_words):
            for word in phrase_words:
                add(word)

        # SAY remains available for games whose grammar accepts spoken phrases.
        if supported("say"):
            add(f"say {phrase}")
        elif supported("speak"):
            add(f"speak {phrase}")

        # Character-directed dialogue remains equally clue-driven. Do not emit
        # ASK/TELL for every visible actor; only actors grounded by the clue.
        for character in rec.get("characters", [])[:3]:
            if supported("tell"):
                add(f"tell {character} {phrase}")
            if supported("say"):
                add(f"say {phrase} to {character}")
            if supported("ask"):
                add(f"ask {character} about {phrase}")

        plans.append({
            "kind": "clue_driven_dialogue",
            "phrase": phrase,
            "characters": list(rec.get("characters", [])[:3]),
            "clue_id": rec.get("clue_id"),
            "reasons": list(rec.get("reasons", [])),
        })

    return commands[:18], plans[:12]
