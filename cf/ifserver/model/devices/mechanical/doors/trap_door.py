#!/usr/bin/env python3
"""Dungeon-master Device: Trap Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='trap_door',
    name='Trap Door',
    kind='boundary',
    aliases=('trap door',),
    provides=('access',),
    accepts=('open', 'close'),
    requires=(),
    relationships=(DeviceRelationship('access', 'vertical passage', 'provides', 'open trap door', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
