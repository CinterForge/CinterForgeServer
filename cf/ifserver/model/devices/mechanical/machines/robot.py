#!/usr/bin/env python3
"""Dungeon-master Device: Robot."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='robot',
    name='Robot',
    kind='creature_helper',
    aliases=('robot',),
    provides=('force', 'actuation'),
    accepts=('command',),
    requires=(),
    relationships=(DeviceRelationship('force', 'cage', 'provides', 'robot, lift cage', 'Zork II validated transcript'), DeviceRelationship('actuation', 'triangular button', 'provides', 'robot, push triangular button', 'Zork II validated transcript')),
    evidence_policy='relationship',
    notes='',
)
