#!/usr/bin/env python3
"""Dungeon-master Device: Table."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='table',
    name='Table',
    kind='teleport_fixture',
    aliases=('table',),
    provides=('transport', 'state_change'),
    accepts=('touch',),
    requires=(),
    relationships=(DeviceRelationship('transport', 'player', 'provides', 'touch table', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
