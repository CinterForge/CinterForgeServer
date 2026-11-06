#!/usr/bin/env python3
"""Dungeon-master Device: Trident."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='trident',
    name='Trident',
    kind='tool_weapon',
    aliases=('trident',),
    provides=('force', 'actuation'),
    accepts=('container', 'shell'),
    requires=(),
    relationships=(DeviceRelationship('force', 'clam', 'provides', 'open clam with trident', 'CCA validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
