#!/usr/bin/env python3
"""Dungeon-master Device: Clam."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='clam',
    name='Clam',
    kind='container_creature',
    aliases=('clam', 'giant clam'),
    provides=('containment',),
    accepts=('force',),
    requires=(),
    relationships=(DeviceRelationship('force', 'trident', 'accepts', 'open clam with trident', 'CCA validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
