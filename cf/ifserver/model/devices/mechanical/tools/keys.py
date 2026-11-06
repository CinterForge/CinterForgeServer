#!/usr/bin/env python3
"""Dungeon-master Device: Keys."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='keys',
    name='Keys',
    kind='tool',
    aliases=('keys', 'set of keys', 'key', 'gold key'),
    provides=('unlock', 'actuation'),
    accepts=(),
    requires=(),
    relationships=(DeviceRelationship('unlock', 'lockable boundary', 'provides', 'unlock {target} with {device}', 'CCA/Zork validated transcripts; concrete target must be structurally/runtime matched'),),
    evidence_policy='relationship',
    notes='Unlock capability is target-bound; never infer that an arbitrary key fits an arbitrary lock.',
)
