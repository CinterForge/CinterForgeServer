#!/usr/bin/env python3
"""Dungeon-master Device: Pool."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='pool',
    name='Pool',
    kind='environment_device',
    aliases=('pool',),
    provides=('containment',),
    accepts=('evaporation', 'reagent'),
    requires=(),
    relationships=(DeviceRelationship('evaporation', 'red cake', 'accepts', 'throw red cake in pool', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
