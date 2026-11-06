"""Shared Device/capability abstraction for deterministic IF puzzle composition."""
from .core.base import (
    TOOLKIT_SCHEMA_VERSION,
    DeviceDefinition,
    DeviceProfile,
    DeviceRelationship,
    DeviceRequirement,
)

if TOOLKIT_SCHEMA_VERSION < 3:
    raise ImportError(
        "Interactive Fiction Device toolkit base.py is stale; "
        "install the matching Dungeon Master toolkit core files together."
    )
from .core.catalog import CHARACTER_CARD_DEFINITIONS, DEVICE_DEFINITIONS, PHYSICAL_DEVICE_DEFINITIONS, get_device_definition
from .registry import profile_from_node, profiles_from_graph, providers, relationship_actions
from .core.toolkit import audit_toolkit
from .core import capabilities

__all__ = [
    "TOOLKIT_SCHEMA_VERSION", "DeviceDefinition", "DeviceProfile", "DeviceRelationship", "DeviceRequirement",
    "DEVICE_DEFINITIONS", "PHYSICAL_DEVICE_DEFINITIONS", "CHARACTER_CARD_DEFINITIONS", "get_device_definition", "profile_from_node",
    "profiles_from_graph", "providers", "relationship_actions", "audit_toolkit",
    "capabilities",
]
