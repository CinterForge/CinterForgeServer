#!/usr/bin/env python3
"""Mine validated parser transcripts for reusable Device/capability evidence.

The miner is deliberately evidence-only.  It extracts relationships from commands
that the actual VM accepted and from the immediate observed result.  The output is
used to audit the Dungeon Master's Device/Puzzle toolkit; it is not a walkthrough
and it never grants a runtime capability merely because another title used the same
noun.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

_ENTRY = re.compile(r"(?m)^===\s+(\d+).*?>\s+(.*?)\s+===\s*$")
_FAILURE = re.compile(
    r"\b(?:don't understand|didn't understand|not a verb|can't|cannot|unable to|you don't have|isn't one i recognize|not something you can)\b",
    re.IGNORECASE,
)


def parse_transcript(path: str | Path) -> list[dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    matches = list(_ENTRY.finditer(text))
    rows: list[dict[str, Any]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        rows.append({
            "step": int(match.group(1)),
            "command": " ".join(match.group(2).split()),
            "result": " ".join(text[match.end():end].split()),
        })
    return rows


def _clean(value: str) -> str:
    return " ".join(str(value or "").strip(" .").split())


def _relation(command: str, result: str) -> list[dict[str, str]]:
    raw = _clean(command)
    compound = [part.strip() for part in re.split(r"\.\s*", raw) if part.strip()]
    if len(compound) > 1:
        merged: list[dict[str, str]] = []
        for part in compound:
            for relation in _relation(part, result):
                if relation not in merged:
                    merged.append(relation)
        return merged
    c = raw.casefold()
    r = _clean(result).casefold()
    if not c or _FAILURE.search(r):
        return []
    out: list[dict[str, str]] = []

    def add(provider: str, capability: str, consumer: str = "", relation: str = "provides") -> None:
        provider = _clean(provider)
        consumer = _clean(consumer)
        if not provider:
            return
        row = {"provider": provider, "capability": capability, "consumer": consumer, "relation": relation}
        if row not in out:
            out.append(row)

    # Access / locks / ordinary boundaries.
    m = re.match(r"unlock\s+(.+?)\s+with\s+(.+?)(?:\.\s*.*)?$", c)
    if m and "unlock" in r:
        add(m.group(2), "unlock", m.group(1))
        add(m.group(1), "access", relation="accepts")
    m = re.match(r"open\s+(.+)$", c)
    if m and any(v in r for v in ("open", "opens", "opened", "reveal")):
        add(m.group(1), "access")
    m = re.match(r"enter\s+(.+)$", c)
    if m and not _FAILURE.search(r):
        add(m.group(1), "transport", "player")
    m = re.match(r"raise\s+(manhole cover)$", c)
    if m:
        add(m.group(1), "access")

    # Light / power / ignition.
    m = re.match(r"light\s+(.+?)\s+with\s+(.+)$", c)
    if m and any(v in r for v in ("lit", "burn", "flame", "light")):
        add(m.group(1), "light")
        add(m.group(2), "ignition", m.group(1), "powers")
    else:
        m = re.match(r"(?:turn on|light|ignite)\s+(.+)$", c)
        if m and any(v in r for v in ("on", "switch", "lit", "burn", "light")):
            add(m.group(1), "light")
    m = re.match(r"burn\s+(.+?)\s+with\s+(.+)$", c)
    if m and any(v in r for v in ("burn", "inflated", "explod", "flame", "fire")):
        add(m.group(2), "ignition", m.group(1), "powers")
        add(m.group(1), "power")

    # Containers, liquids, capture, and placement.
    m = re.match(r"fill\s+(.+)$", c)
    if m and "full of" in r:
        container = m.group(1)
        add(container, "fluid_transport")
        fluid = re.search(r"full of\s+([a-z][a-z -]{0,30}?)(?:[.!]|$)", r)
        if fluid:
            add(container, "containment", fluid.group(1))
    m = re.match(r"put\s+(.+?)\s+in\s+(.+)$", c)
    if m:
        add(m.group(2), "containment", m.group(1))
    m = re.match(r"put\s+(.+?)\s+(?:on|under)\s+(.+)$", c)
    if m:
        add(m.group(1), "placement", m.group(2))
        add(m.group(2), "placement_target", m.group(1), "accepts")
    if c in {"get bird", "take bird", "catch bird"} and "wicker cage" in r:
        add("wicker cage", "containment", "bird")
        add("wicker cage", "capture", "bird")

    # Growth, climb, and environmental transformations.
    m = re.match(r"water\s+(.+)$", c)
    if m and any(v in r for v in ("growth", "grows", "beanstalk", "plant")):
        add("water", "growth", m.group(1), "powers")
    m = re.match(r"climb\s+(.+)$", c)
    if m and any(v in r for v in ("clamber", "through the hole", "top", "climb")):
        add(m.group(1), "climbable")
    if c == "pour water in bucket" and "bucket" in r:
        add("water", "power", "bucket", "powers")
    if c == "throw red cake in pool" and "pool evaporates" in r:
        add("red cake", "evaporation", "pool", "powers")
        add("red cake", "transformation", "pool", "powers")
    m = re.match(r"eat\s+(.+cake)$", c)
    if m and any(v in r for v in ("larger", "smaller", "size", "room around you")):
        add(m.group(1), "size_change", "player", "powers")
        add(m.group(1), "transformation", "player", "powers")
    m = re.match(r"oil\s+(.+)$", c)
    if m and any(v in r for v in ("freed", "hinge", "move")):
        add("oil", "lubrication", m.group(1), "powers")

    # Creature blockers / combat / exchange.
    if c in {"drop bird", "release bird"} and "snake" in r and any(v in r for v in ("away", "drives", "attacks")):
        add("bird", "remove_blocker", "snake")
    m = re.match(r"(?:give|throw)\s+(.+?)\s+(?:to|at)\s+(.+)$", c)
    if m:
        target = m.group(2)
        if any(v in r for v in ("quiet", "sleep", "scurries away", "greedily", "eats", "accepts", "tame", "stops to admire")):
            add(m.group(1), "pacify", target, "powers")
        if target in {"demon", "thief", "troll"} or "accept" in r:
            add(m.group(1), "payment", target)
    m = re.match(r"(?:attack|kill)\s+(.+?)\s+with\s+(.+)$", c)
    if m:
        add(m.group(2), "combat", m.group(1))
    if c in {"kill dragon", "attack dragon"} and "bare hands" in r:
        add("bare hands", "combat", "dragon")
    if c in {"yes", "y"} and "bare hands" in r and "vanquished" in r:
        add("bare hands", "combat", "dragon")
    if c == "put collar on cerberus":
        add("collar", "restraint", "cerberus")
        add("collar", "pacify", "cerberus")
    if c.startswith("demon,") and "wand" in c and "wand" in r:
        add("demon", "exchange", "wand")

    # Tools / mechanisms / machine state.
    m = re.match(r"turn\s+bolt\s+with\s+(.+)$", c)
    if m:
        add(m.group(1), "actuation", "bolt")
    m = re.match(r"turn\s+switch\s+with\s+(.+)$", c)
    if m:
        add(m.group(1), "actuation", "switch")
    m = re.match(r"(?:press|push)\s+(.+button)$", c)
    if m:
        add(m.group(1), "actuation")
    m = re.match(r"turn\s+dial\s+to\s+(.+)$", c)
    if m:
        add("dial", "selection", m.group(1))
    m = re.match(r"(?:raise|lower)\s+(short pole)$", c)
    if m:
        add(m.group(1), "state_gate")
    m = re.match(r"push\s+(.+wall)$", c)
    if m:
        add(m.group(1), "movement")
        add(m.group(1), "state_change")
    m = re.match(r"(?:push|move)\s+(gold(?:en)? machine)\s+(.+)$", c)
    if m:
        add(m.group(1), "movement")
    if c.startswith("robot,"):
        add("robot", "coordination")
        if "button" in c:
            add("robot", "actuation", "triangular button")
        if any(v in c for v in ("lift", "push", "move")):
            add("robot", "force")
    if c.startswith("master,"):
        add("dungeon master", "coordination")
        add("dungeon master", "actuation")

    # Force, pressure, tether, indirect retrieval.
    m = re.match(r"open\s+(.+?)\s+with\s+(.+)$", c)
    if m:
        add(m.group(2), "force", m.group(1))
    if c == "throw sword at aquarium":
        add("sword", "force", "aquarium")
    m = re.match(r"inflate\s+(.+?)\s+with\s+(.+)$", c)
    if m:
        add(m.group(2), "pressurization", m.group(1), "powers")
    m = re.match(r"tie\s+(.+?)\s+to\s+(.+)$", c)
    if m:
        add(m.group(1), "tether", m.group(2))
        add(m.group(2), "anchor", m.group(1), "accepts")
    if c == "put mat under door":
        add("mat", "catch", "key")
    if c == "put opener in keyhole":
        add("opener", "probe", "keyhole")
    m = re.match(r"dig\s+(.+?)\s+with\s+(.+)$", c)
    if m:
        add(m.group(2), "digging", m.group(1))

    # Read/ritual/reveal/magic.
    m = re.match(r"read\s+(.+)$", c)
    if m:
        add(m.group(1), "knowledge", "player")
    if c == "ring bell":
        add("bell", "ritual")
        add("bell", "sound")
    if c == "wind canary" and any(v in r for v in ("bauble", "song", "sings", "chirp")):
        add("canary", "reveal", "bauble")
    m = re.match(r"wave\s+(.+?)(?:\s+at\s+(.+))?$", c)
    if m:
        target = m.group(2) or "world"
        cap = "transformation" if target != "world" else "reveal"
        add(m.group(1), cap, target)

    # Transport machinery / boats / balloon fuel.
    if c == "put coal in machine":
        add("machine", "containment", "coal")
        add("coal", "material", "machine")
    if c == "burn newspaper with match" and any(v in r for v in ("inflated", "balloon", "receptacle")):
        add("newspaper", "power", "balloon", "powers")
        add("match", "ignition", "newspaper", "powers")
    if c in {"lower basket", "raise basket"}:
        add("basket", "transport")
    if c == "touch table":
        add("table", "transport", "player")
    if c == "sit on seat":
        add("seat", "positioning", "player")
    if c == "push button" and "machine" in r:
        add("button", "actuation", "machine")

    return out


def mine(transcript_paths: Iterable[str | Path]) -> dict[str, Any]:
    evidence: list[dict[str, Any]] = []
    capabilities: set[str] = set()
    stories: dict[str, dict[str, Any]] = {}
    for path in transcript_paths:
        p = Path(path)
        story = p.parent.name
        rows = parse_transcript(p)
        heads: set[str] = set()
        for row in rows:
            head = re.split(r"[ ,.]+", row["command"].casefold().strip(), maxsplit=1)[0]
            if head:
                heads.add(head)
            for relation in _relation(row["command"], row["result"]):
                capabilities.add(relation["capability"])
                evidence.append({
                    "story": story,
                    "step": row["step"],
                    "command": row["command"],
                    "result_excerpt": row["result"][:360],
                    **relation,
                })
        stories[story] = {
            "validated_transcript_steps": len(rows),
            "observed_parser_command_heads": sorted(heads),
            "vocabulary_basis": "validated successful parser commands/transcript; exact parser vocabulary may be supplied separately",
        }
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for row in evidence:
        key = (
            str(row.get("story")), str(row.get("provider")), str(row.get("capability")),
            str(row.get("consumer")), str(row.get("relation")),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return {
        "schema": "cinterforge.if.devices.mined.v2",
        "principle": "Puzzle requires capability; Device provides capability; Device may require another Device/resource.",
        "capabilities": sorted(capabilities),
        "stories": stories,
        "evidence": deduped,
    }


def write_catalog(transcript_paths: Iterable[str | Path], output_path: str | Path) -> dict[str, Any]:
    catalog = mine(transcript_paths)
    Path(output_path).write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return catalog
