#!/usr/bin/env python3
"""Dungeon-master Device: Plant / Beanstalk."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='plant',
    name='Plant / Beanstalk',
    kind='plant',
    aliases=('plant', 'beanstalk', 'giant plant'),
    provides=('climbable',),
    accepts=('growth', 'water'),
    requires=(DeviceRequirement('growth', 'water', 'requires water to grow'),),
    relationships=(DeviceRelationship('climbable', 'vertical passage', 'provides', 'climb beanstalk', 'CCA validated transcript'),),
    evidence_policy='relationship',
    notes='',
)
