"""Data-driven IFPlayer story registry.

The registry is deliberately small and product-facing: launcher aliases, stable
story IDs, primary agents, and unified-scene placement live in JSON instead of
being duplicated across launcher and maintenance modules.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable

REGISTRY_PATH = Path(__file__).with_name("story_registry.json")
SCHEMA = "cinterforge.ifplayer.story-registry.v1"


@dataclass(frozen=True)
class StorySpec:
    alias: str
    story_id: str
    title: str
    primary_agent: str
    default_game_offset: tuple[float, float, float]
    maintainer_source_archive: str = ""
    maintainer_runtime: str = ""
    maintainer_source_file: str = ""
    author: str = ""
    genre: str = ""


def load_story_specs(path: Path = REGISTRY_PATH) -> tuple[StorySpec, ...]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise RuntimeError(f"Invalid IFPlayer story registry schema: {path}")
    raw_stories = payload.get("stories")
    if not isinstance(raw_stories, list) or not raw_stories:
        raise RuntimeError(f"IFPlayer story registry has no stories: {path}")

    seen_aliases: set[str] = set()
    seen_story_ids: set[str] = set()
    specs: list[StorySpec] = []
    for index, raw in enumerate(raw_stories):
        if not isinstance(raw, dict):
            raise RuntimeError(f"IFPlayer story registry entry {index} is not an object: {path}")
        alias = str(raw.get("alias") or "").strip().casefold()
        story_id = str(raw.get("story_id") or "").strip()
        title = str(raw.get("title") or "").strip()
        primary_agent = str(raw.get("primary_agent") or "").strip()
        offset = raw.get("default_game_offset")
        if not alias or not story_id or not title or not primary_agent:
            raise RuntimeError(f"IFPlayer story registry entry {index} is incomplete: {path}")
        if alias in {"frobozz", "all"}:
            raise RuntimeError("'frobozz' is reserved for the IFPlayer composite supervisor ('all' is its legacy alias)")
        if alias in seen_aliases:
            raise RuntimeError(f"Duplicate IFPlayer story alias {alias!r}: {path}")
        if story_id in seen_story_ids:
            raise RuntimeError(f"Duplicate IFPlayer story ID {story_id!r}: {path}")
        if not isinstance(offset, list) or len(offset) != 3:
            raise RuntimeError(f"IFPlayer story {alias!r} requires a 3-value default_game_offset")
        try:
            xyz = tuple(float(value) for value in offset)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"IFPlayer story {alias!r} has invalid default_game_offset: {offset!r}") from exc
        specs.append(
            StorySpec(
                alias=alias,
                story_id=story_id,
                title=title,
                primary_agent=primary_agent,
                default_game_offset=xyz,
                maintainer_source_archive=str(raw.get("maintainer_source_archive") or "").strip(),
                maintainer_runtime=str(raw.get("maintainer_runtime") or "").strip(),
                maintainer_source_file=str(raw.get("maintainer_source_file") or "").strip(),
                author=str(raw.get("author") or "").strip(),
                genre=str(raw.get("genre") or "").strip(),
            )
        )
        seen_aliases.add(alias)
        seen_story_ids.add(story_id)
    return tuple(specs)


STORIES = load_story_specs()
BY_ALIAS = {spec.alias: spec for spec in STORIES}
BY_STORY_ID = {spec.story_id: spec for spec in STORIES}


def story_specs() -> tuple[StorySpec, ...]:
    return STORIES


def aliases(specs: Iterable[StorySpec] = STORIES) -> tuple[str, ...]:
    return tuple(spec.alias for spec in specs)
