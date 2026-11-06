#!/usr/bin/env python3
"""Dungeon-master Device: Cell Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='cell_door',
    name='Cell Door',
    kind='boundary',
    aliases=('cell door',),
    provides=('access',),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('access', 'cell', 'provides', 'open cell door', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
