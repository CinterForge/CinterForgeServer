#!/usr/bin/env python3
"""Dungeon-master Device: Colored Buttons."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='colored_buttons',
    name='Colored Buttons',
    kind='control_bank',
    aliases=('yellow button', 'blue button', 'brown button', 'red button'),
    provides=('actuation',),
    accepts=('press',),
    requires=(),
    relationships=(DeviceRelationship('actuation', 'dam/control system', 'provides', 'press yellow button', 'Zork I validated transcript'),) if True else (),
    evidence_policy='runtime',
    notes='',
)
