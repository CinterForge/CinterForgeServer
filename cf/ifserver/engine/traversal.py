# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Compatibility loader for the physically separated traversal implementation.
# core.py still executes this file in the historical shared engine namespace;
# traversal components are assembled in original definition order and compiled
# as one source unit so traverse_zmachine retains its closure semantics.
# =============================================================================

from pathlib import Path as _TraversalLoaderPath

_TRAVERSAL_PARTS = (
    "orchestrator.py",
    "ownership.py",
    "presentation.py",
    "frontier.py",
    "pathfinding.py",
    "specialists.py",
    "guidance.py",
    "execution.py",
)

def _load_traversal_components() -> None:
    root = _TraversalLoaderPath(__file__).resolve().parent / "traversal"
    chunks: list[str] = []
    for part in _TRAVERSAL_PARTS:
        path = root / part
        component_namespace: dict[str, object] = {}
        exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), component_namespace, component_namespace)
        chunk = component_namespace.get("SOURCE")
        if not isinstance(chunk, str):
            raise RuntimeError(f"Traversal component did not provide SOURCE: {path}")
        chunks.append(chunk)
    source = "".join(chunks)
    exec(compile(source, str(root / "<assembled-traversal>"), "exec"), globals(), globals())

_load_traversal_components()
del _load_traversal_components
