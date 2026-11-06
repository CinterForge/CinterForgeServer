#!/usr/bin/env python3
"""Dungeon-master Device: Button."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='button',
    name='Button',
    kind='actuator',
    aliases=('button', 'yellow button', 'triangular button'),
    provides=('actuation',),
    accepts=('press', 'push'),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'machine/world state', 'provides', 'push/press button', 'Zork I/II/III validated transcripts'),),
    evidence_policy='semantic',
    notes='',
)
