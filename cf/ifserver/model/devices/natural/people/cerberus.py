#!/usr/bin/env python3
"""Dungeon-master Device: Cerberus."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='cerberus',
    name='Cerberus',
    kind='creature',
    aliases=('cerberus',),
    provides=(),
    accepts=('restraint', 'pacify'),
    requires=(),
    relationships=(DeviceRelationship('restraint', 'collar', 'accepts', 'put collar on cerberus', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
