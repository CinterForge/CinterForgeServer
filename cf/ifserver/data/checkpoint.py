# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides checkpoint boundary helpers while native resume validation remains owned by the engine.
# This module is part of the data layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Checkpoint helper boundary. Full native-resume validation remains behavior-preserved in engine during extraction."""
# Purpose: Handle clamp service start for this operation.
def clamp_service_start(service_start:int,attempt_count:int)->int:
    """Handle clamp service start for this stage of the Interactive Fiction pipeline."""
    return max(0,min(int(service_start or 0),int(attempt_count or 0)))
