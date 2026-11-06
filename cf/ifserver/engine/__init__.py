# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Exposes the assembled Interactive Fiction engine package API.
# The implementation is loaded by engine.core from ordered source parts that share the mature engine namespace.
# Most code outside the IF package should import cinter.ifserver.main instead of this compatibility facade.
# =============================================================================

"""CinterForge Interactive Fiction engine package.

Public compatibility facade for the refactored engine subsystems.
"""
from . import core as _core

for _name, _value in vars(_core).items():
    if not _name.startswith("__"):
        globals()[_name] = _value

__all__ = [name for name in globals() if not name.startswith("__") and name not in {"_core", "_name", "_value"}]
