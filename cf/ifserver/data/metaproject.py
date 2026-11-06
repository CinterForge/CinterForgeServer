"""CinterForge IF Series composition metadata.

A Series groups independent Story projects. Membership never changes Story storage:
each Story continues to own its own Source/Data/Story/Game and authored WorldData.
"""
from __future__ import annotations
import json
from pathlib import Path
from .project_paths import frobozz_project_root
from .story_registry import BY_STORY_ID, StorySpec

SCHEMA = "cinterforge.if.project.v1"
PROJECT_TYPE_STORY = "Story"
PROJECT_TYPE_SERIES = "Series"


def manifest_path(project_root: Path | None = None) -> Path:
    root = Path(project_root or frobozz_project_root())
    return root / "Project" / "metaproject.json"


def load_metaproject(project_root: Path | None = None) -> dict:
    path = manifest_path(project_root)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise RuntimeError(f"Invalid IF project manifest: {path}")
    if payload.get("project_type") != PROJECT_TYPE_SERIES:
        raise RuntimeError(f"IF composition project must have type Series: {path}")
    stories = payload.get("stories")
    if not isinstance(stories, list) or not stories:
        raise RuntimeError(f"IF Series has no constituent Stories: {path}")
    seen: set[str] = set()
    for index, row in enumerate(stories):
        if not isinstance(row, dict):
            raise RuntimeError(f"IF Series Story {index} is not an object: {path}")
        story_id = str(row.get("story_id") or "").strip()
        alias = str(row.get("alias") or "").strip().casefold()
        spec = BY_STORY_ID.get(story_id)
        if spec is None:
            raise RuntimeError(f"IF Series references unknown Story {story_id!r}: {path}")
        if alias != spec.alias:
            raise RuntimeError(f"IF Series alias mismatch for {story_id}: {alias!r} != {spec.alias!r}")
        if story_id in seen:
            raise RuntimeError(f"IF Series repeats constituent Story {story_id}: {path}")
        seen.add(story_id)
    return payload


def constituent_specs(project_root: Path | None = None) -> tuple[StorySpec, ...]:
    payload = load_metaproject(project_root)
    return tuple(BY_STORY_ID[str(row["story_id"])] for row in payload["stories"])


def constituent_aliases(project_root: Path | None = None) -> tuple[str, ...]:
    return tuple(spec.alias for spec in constituent_specs(project_root))
