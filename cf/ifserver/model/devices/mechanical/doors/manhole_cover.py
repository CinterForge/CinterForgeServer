#!/usr/bin/env python3
"""Dungeon-master Device: Manhole Cover."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='manhole_cover',
    name='Manhole Cover',
    kind='boundary',
    aliases=('manhole cover',),
    provides=('access',),
    accepts=('force', 'raise'),
    requires=(),
    relationships=(DeviceRelationship('access', 'manhole', 'provides', 'raise manhole cover', 'Zork III validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
