#!/usr/bin/env python3
"""Dungeon-master Device: Basket."""
from ...core.base import DeviceDefinition, DeviceRequirement, DeviceRelationship

DEFINITION = DeviceDefinition(
    device_id='basket',
    name='Basket',
    kind='container_lift',
    aliases=('basket', 'the basket'),
    provides=('containment', 'transport'),
    accepts=('device', 'material'),
    requires=(),
    relationships=(DeviceRelationship('containment', 'tools/coal', 'holds', 'put {item} in basket', 'Zork I validated transcript'), DeviceRelationship('transport', 'items', 'moves', 'lower/raise basket', 'Zork I validated transcript')),
    evidence_policy='semantic',
    notes='',
)
