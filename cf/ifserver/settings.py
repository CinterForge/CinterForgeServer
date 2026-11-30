"""Single authoritative IFPlayer settings loader.

The checked-in ``settings`` directory is the single IFPlayer settings domain.
``ifplayer_settings.json`` owns presentation/runtime policy and the sole default
physical keyboard/mouse binding table. The directory is copied intact into staged
IFPlayer runtime content so source, build, packaged, and browser code consume the
same settings instead of parallel constants/manifests.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

# The web runtime owns the settings. Source checkouts read it there; embedded
# Python receives a build-staged copy from that exact file.
from cf.ifserver.engine.build_layout import if_browser_code_root

_CINTER_ROOT = Path(__file__).resolve().parent.parent
_SOURCE_SETTINGS = (
    if_browser_code_root() / "IFPlayer" / "Runtime" / "Engine" / "settings" / "ifplayer_settings.json"
)
_PACKAGED_SETTINGS = _CINTER_ROOT / "Runtime" / "Engine" / "Settings" / "ifplayer_settings.json"
SETTINGS_PATH = _SOURCE_SETTINGS if (_CINTER_ROOT.parent.name == "CinterForgeServer") else _PACKAGED_SETTINGS
SETTINGS_DIR = SETTINGS_PATH.parent
SCHEMA = "cinterforge.if.settings.v3"


@lru_cache(maxsize=1)
def load_settings() -> dict[str, Any]:
    payload = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise RuntimeError(f"Invalid IFPlayer settings schema: {SETTINGS_PATH}")
    runtime = payload.get("runtime")
    input_settings = payload.get("input")
    if not isinstance(runtime, dict):
        raise RuntimeError(f"IFPlayer settings are missing runtime configuration: {SETTINGS_PATH}")
    if not isinstance(input_settings, dict):
        raise RuntimeError(f"IFPlayer settings are missing input configuration: {SETTINGS_PATH}")
    modes = input_settings.get("modes")
    if not isinstance(modes, dict) or not modes:
        raise RuntimeError(f"IFPlayer input modes are missing: {SETTINGS_PATH}")
    for mode_name in ("walk",):
        actions = modes.get(mode_name)
        if not isinstance(actions, dict) or not actions:
            raise RuntimeError(f"IFPlayer input mode {mode_name!r} is invalid: {SETTINGS_PATH}")
        for action_name, binding in actions.items():
            if not str(action_name).strip() or not isinstance(binding, dict):
                raise RuntimeError(f"IFPlayer input binding is invalid in {mode_name!r}: {SETTINGS_PATH}")
            if not isinstance(binding.get("key", ""), str) or not isinstance(binding.get("mouse", "none"), str):
                raise RuntimeError(f"IFPlayer input binding {mode_name}/{action_name} is invalid: {SETTINGS_PATH}")
    for key in ("starter_pack_folder", "catalog_file", "stories_folder", "graphs_folder", "settings_folder"):
        if not str(runtime.get(key) or "").strip():
            raise RuntimeError(f"IFPlayer runtime setting {key!r} is missing: {SETTINGS_PATH}")
    suffixes = runtime.get("zmachine_suffixes")
    if not isinstance(suffixes, list) or not suffixes:
        raise RuntimeError(f"IFPlayer runtime setting 'zmachine_suffixes' is invalid: {SETTINGS_PATH}")
    return payload


def runtime_settings() -> dict[str, Any]:
    return dict(load_settings()["runtime"])


def runtime_value(name: str) -> str:
    value = str(load_settings()["runtime"].get(name) or "").strip()
    if not value:
        raise RuntimeError(f"IFPlayer runtime setting {name!r} is empty: {SETTINGS_PATH}")
    return value


def zmachine_suffixes() -> frozenset[str]:
    return frozenset(str(value).casefold() for value in load_settings()["runtime"]["zmachine_suffixes"])

