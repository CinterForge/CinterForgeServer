#!/usr/bin/env python3
"""Dungeon-master Device: Gazebo."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='gazebo',
    name='Gazebo',
    kind='enterable_fixture',
    aliases=('gazebo',),
    provides=('positioning', 'access'),
    accepts=('player',),
    requires=(),
    relationships=(),
    evidence_policy='runtime',
    notes='',
)
