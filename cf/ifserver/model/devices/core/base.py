#!/usr/bin/env python3
"""Shared Device primitives for capability-driven Interactive Fiction puzzle solving."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


# Increment this when the shared Device card contract changes.  Keeping the
# schema marker beside the dataclasses makes partial/stale patch installs fail
# visibly during import rather than much later in puzzle execution. Version 3
# is the first contract shipped with Puzzle Device reservation end-to-end.
TOOLKIT_SCHEMA_VERSION = 3


@dataclass(frozen=True)
class DeviceRequirement:
    """One capability/device prerequisite for making another Device usable."""
    capability: str
    target: str = ""
    reason: str = ""


@dataclass(frozen=True)
class DeviceRelationship:
    """Explicit, evidence-backed relationship between two puzzle Devices."""
    capability: str
    target: str = ""
    relation: str = "provides"
    command_shape: str = ""
    evidence: str = ""


@dataclass(frozen=True)
class DeviceDefinition:
    """Dungeon-master description of one reusable puzzle Device archetype.

    A source module exists per Device so the relationships are inspectable and
    editable instead of disappearing into title-specific solver code.  Aliases
    identify observed parser nouns; they are not by themselves permission to
    invent a capability when ``evidence_policy`` requires a structural/runtime
    relationship.
    """
    device_id: str
    name: str
    kind: str = "device"
    aliases: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    accepts: tuple[str, ...] = ()
    requires: tuple[DeviceRequirement, ...] = ()
    relationships: tuple[DeviceRelationship, ...] = ()
    evidence_policy: str = "semantic"
    notes: str = ""


@dataclass(frozen=True)
class DeviceProfile:
    """A concrete world thing projected into puzzle-relevant capabilities."""
    name: str
    kind: str = "device"
    provides: tuple[str, ...] = ()
    requires: tuple[DeviceRequirement, ...] = ()
    accepts: tuple[str, ...] = ()
    state: Mapping[str, Any] = field(default_factory=dict)
    evidence: tuple[Mapping[str, Any], ...] = ()

    def provides_capability(self, capability: str) -> bool:
        wanted = str(capability or "").strip().casefold()
        return any(str(value).casefold() == wanted for value in self.provides)


__all__ = [
    "TOOLKIT_SCHEMA_VERSION",
    "DeviceRequirement",
    "DeviceRelationship",
    "DeviceDefinition",
    "DeviceProfile",
]
