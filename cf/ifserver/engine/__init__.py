# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Compatibility facade for the assembled Interactive Fiction engine.
# Maintenance/build helpers must be importable without starting the game engine.
# =============================================================================
"""CinterForge Interactive Fiction engine package.

The complete game engine is assembled by :mod:`.core`, but importing a small
maintenance helper such as ``engine.build_layout`` or ``engine.process_launch``
must *not* initialize it.  WebApp Setup uses those helpers to compile and stage
CodeOSS and Voxel without loading a running IF game or native services.

Legacy attribute access to the assembled engine is preserved on demand.
"""
from __future__ import annotations

from importlib import import_module
from pathlib import Path


def __getattr__(name: str):
    if name.startswith('_'):
        raise AttributeError(name)
    # Python's ``from package import submodule`` checks attributes before
    # importing the submodule.  Import submodules directly, not through the
    # full core namespace.  No broad exception handler: broken modules fail.
    if name.isidentifier() and (Path(__file__).parent / (name + '.py')).is_file():
        module = import_module('.' + name, __name__)
        globals()[name] = module
        return module
    core = import_module('.core', __name__)
    try:
        value = getattr(core, name)
    except AttributeError:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}') from None
    globals()[name] = value
    return value


def __dir__():
    # Attribute discovery may request the full engine; ordinary import does not.
    core = import_module('.core', __name__)
    return sorted(set(globals()) | {n for n in vars(core) if not n.startswith('__')})
