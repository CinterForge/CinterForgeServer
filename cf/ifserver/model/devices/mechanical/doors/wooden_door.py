#!/usr/bin/env python3
"""Dungeon-master Device: Wooden Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='wooden_door',
    name='Wooden Door',
    kind='boundary',
    aliases=('wooden door',),
    provides=('access',),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('access', 'passage', 'provides', 'open wooden door', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
