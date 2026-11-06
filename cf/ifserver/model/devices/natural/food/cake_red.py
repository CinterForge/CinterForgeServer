#!/usr/bin/env python3
"""Dungeon-master Device: Red Cake."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='red_cake',
    name='Red Cake',
    kind='consumable_reagent',
    aliases=('red cake',),
    provides=('evaporation', 'transformation'),
    accepts=('liquid', 'pool'),
    requires=(),
    relationships=(DeviceRelationship('evaporation', 'pool', 'powers', 'throw red cake in pool', 'Zork II validated transcript'),) if True else (),
    evidence_policy='relationship',
    notes='',
)
