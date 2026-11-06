#!/usr/bin/env python3
"""Dungeon-master Device: Demon."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='demon',
    name='Demon',
    kind='creature',
    aliases=('demon',),
    provides=('exchange',),
    accepts=('payment', 'value'),
    requires=(),
    relationships=(DeviceRelationship('payment', 'treasure', 'accepts', 'give {device} to demon', 'Zork II validated transcript'), DeviceRelationship('exchange', 'wand', 'provides', 'demon, give me wand', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
