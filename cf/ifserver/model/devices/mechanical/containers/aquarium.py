#!/usr/bin/env python3
"""Dungeon-master Device: Aquarium."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='aquarium',
    name='Aquarium',
    kind='breakable_container',
    aliases=('aquarium',),
    provides=('containment',),
    accepts=('force', 'impact'),
    requires=(),
    relationships=(DeviceRelationship('force', 'sword', 'accepts', 'throw sword at aquarium', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
