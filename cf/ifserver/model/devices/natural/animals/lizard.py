#!/usr/bin/env python3
"""Dungeon-master Device: Guardian Lizard."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='lizard',
    name='Guardian Lizard',
    kind='creature',
    aliases=('lizard', 'guardian', 'lizard head'),
    provides=(),
    accepts=('pacify', 'food'),
    requires=(),
    relationships=(DeviceRelationship('pacify', 'candies', 'accepts', 'give candies to lizard', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
