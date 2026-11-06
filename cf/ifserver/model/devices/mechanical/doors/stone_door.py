#!/usr/bin/env python3
"""Dungeon-master Device: Stone Door."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='stone_door',
    name='Stone Door',
    kind='boundary',
    aliases=('stone door',),
    provides=('access',),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('access', 'passage', 'provides', 'open stone door', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
