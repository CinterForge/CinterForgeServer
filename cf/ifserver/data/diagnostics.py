# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Provides shared diagnostic helpers so IF logging and debug output remain consistent.
# This module is part of the data layer and keeps that responsibility separate from authoritative VM orchestration.
# Changes here should preserve generic Interactive Fiction behavior and keep canonical graph/runtime evidence authoritative.
# =============================================================================

"""Shared diagnostics helpers for consistent IF subsystem logging."""
# Purpose: Format ms.
def format_ms(value:float)->str:
    """Handle format ms for this stage of the Interactive Fiction pipeline."""
    return f"{float(value):.1f}ms"
