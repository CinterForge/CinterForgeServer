#!/usr/bin/env python3
"""Audit helpers for the Interactive Fiction Dungeon Master's toolkit.

A toolkit build is healthy when every registered Puzzle capability can be
satisfied by at least one explicit Device definition or relationship and every
Device/Puzzle card has a unique source identity.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

from .catalog import DEVICE_DEFINITIONS


def audit_toolkit() -> dict[str, Any]:
    puzzle_registry = importlib.import_module("cinter.ifserver.model.puzzles.registry")
    puzzles = tuple(puzzle_registry.PUZZLE_DEFINITIONS)

    device_ids = [d.device_id for d in DEVICE_DEFINITIONS]
    puzzle_ids = [p.puzzle_id for p in puzzles]
    provider_caps: dict[str, list[str]] = {}
    relationship_caps: dict[str, list[str]] = {}
    for definition in DEVICE_DEFINITIONS:
        for capability in definition.provides:
            provider_caps.setdefault(capability, []).append(definition.device_id)
        for relation in definition.relationships:
            relationship_caps.setdefault(relation.capability, []).append(definition.device_id)

    required: dict[str, list[str]] = {}
    for puzzle in puzzles:
        caps = list(puzzle.required_capabilities)
        caps.extend(req.capability for req in puzzle.device_requirements)
        required[puzzle.puzzle_id] = sorted({str(v) for v in caps if str(v)})

    missing: dict[str, list[str]] = {}
    for puzzle_id, caps in required.items():
        absent = [cap for cap in caps if cap not in provider_caps and cap not in relationship_caps]
        if absent:
            missing[puzzle_id] = absent

    duplicate_device_ids = sorted({x for x in device_ids if device_ids.count(x) > 1})
    duplicate_puzzle_ids = sorted({x for x in puzzle_ids if puzzle_ids.count(x) > 1})

    taxonomy_path = Path(__file__).with_name("validated_taxonomy.json")
    taxonomy = json.loads(taxonomy_path.read_text(encoding="utf-8")) if taxonomy_path.is_file() else {}
    alias_sets = [
        {definition.name.casefold(), *(alias.casefold() for alias in definition.aliases)}
        for definition in DEVICE_DEFINITIONS
    ]
    unmapped_validated_providers: list[str] = []
    for row in taxonomy.get("evidence", []) or []:
        provider = str(row.get("provider") or "").strip().casefold()
        if not provider:
            continue
        matched = any(
            provider in aliases
            or any(provider == alias or provider.endswith(" " + alias) or alias.endswith(" " + provider) for alias in aliases)
            for aliases in alias_sets
        )
        if not matched and provider not in unmapped_validated_providers:
            unmapped_validated_providers.append(provider)

    return {
        "schema": "cinterforge.if.dungeon-master-toolkit-audit.v1",
        "device_count": len(DEVICE_DEFINITIONS),
        "puzzle_count": len(puzzles),
        "duplicate_device_ids": duplicate_device_ids,
        "duplicate_puzzle_ids": duplicate_puzzle_ids,
        "missing_puzzle_capability_providers": missing,
        "all_puzzle_capabilities_have_provider": not missing,
        "all_ids_unique": not duplicate_device_ids and not duplicate_puzzle_ids,
        "validated_evidence_count": len(taxonomy.get("evidence", []) or []),
        "validated_capability_count": len(taxonomy.get("capabilities", []) or []),
        "unmapped_validated_providers": sorted(unmapped_validated_providers),
        "all_validated_providers_have_device_card": not unmapped_validated_providers,
    }


__all__ = ["audit_toolkit"]
