#!/usr/bin/env python3
"""Dungeon-master Device: Railing."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='railing',
    name='Railing',
    kind='anchor',
    aliases=('railing',),
    provides=('anchor',),
    accepts=('tether',),
    requires=(),
    relationships=(DeviceRelationship('anchor', 'rope', 'accepts', 'tie rope to railing', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
