#!/usr/bin/env python3
"""Dungeon-master Device: Steel Box."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='steel_box',
    name='Steel Box',
    kind='container',
    aliases=('steel box',),
    provides=('containment', 'access'),
    accepts=('open',),
    requires=(),
    relationships=(DeviceRelationship('access', 'contents', 'provides', 'open steel box', 'Zork II validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
