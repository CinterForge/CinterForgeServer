# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Defines the Z-machine runtime boundary used by higher-level engine execution code.
# This module is part of the data layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Z-machine runtime boundary. Process execution remains in engine during behavior-preserving extraction."""
DEFAULT_TIMEOUT_SECONDS=12
