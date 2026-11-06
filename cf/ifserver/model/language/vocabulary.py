# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# Loads and exposes the Interactive Fiction vocabulary data used by Agatha,
# parser-facing semantics, clue reasoning, and the Human-in-the-Loop browser.
#
# IMPORTANT ARCHITECTURE RULE:
#     Vocabulary DATA lives in cinter/ifplayer/data/semantic_language.json.  This Python file
#     is only the loader/access layer.  During an IF build the source JSON is
#     staged into the active STORY graph directory as semantic_language.json.  Agatha
#     loads that STORY copy on launch/resume, and Human-in-the-Loop edits are
#     written atomically back to the same staged file.
#
# Keeping language data outside Python is deliberate: the next evolution can
# replace the checked-in JSON producer with a spreadsheet without changing the
# semantic modules that consume named vocabulary globals.
# =============================================================================

"""File-backed Interactive Fiction vocabulary loader and access API.

The rest of the IF subsystem continues to import obvious names such as
``FOOD_ITEM_TERMS`` or ``LIGHT_ACTION_VERBS``.  Those names are installed from
JSON at module import, then rebound from the active STORY vocabulary file when a
solve launches.  Runtime edits therefore change both the persisted data and the
already-imported Python references without requiring a process restart.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
from typing import Any


_VOCABULARY_SCHEMA = "cinterforge-if-vocabulary"
_SOURCE_VOCABULARY_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "semantic_language.json"
_ACTIVE_VOCABULARY_PATH: Path = _SOURCE_VOCABULARY_PATH
_ACTIVE_DOCUMENT: dict[str, Any] = {}
_LOADED_VOCABULARY_NAMES: set[str] = set()
_VOCABULARY_LOCK = threading.RLock()


# Purpose: Return the checked-in vocabulary data asset used to seed STORY output.
def source_vocabulary_path() -> Path:
    """Handle source vocabulary path for this stage of the Interactive Fiction pipeline."""
    return _SOURCE_VOCABULARY_PATH


# Purpose: Return the vocabulary JSON currently backing the live Python globals.
def active_vocabulary_path() -> Path:
    """Handle active vocabulary path for this stage of the Interactive Fiction pipeline."""
    return Path(_ACTIVE_VOCABULARY_PATH)


# Purpose: Convert tagged JSON container values back to their Python container types.
def _decode_nested(value: Any) -> Any:
    """Handle decode nested for this stage of the Interactive Fiction pipeline."""
    if isinstance(value, list):
        return [_decode_nested(item) for item in value]
    if isinstance(value, dict):
        tag = str(value.get("type") or "")
        if tag in {"tuple", "set", "frozenset", "list"} and "items" in value:
            items = [_decode_nested(item) for item in list(value.get("items") or [])]
            if tag == "tuple":
                return tuple(items)
            if tag == "set":
                return set(items)
            if tag == "frozenset":
                return frozenset(items)
            return items
        return {str(key): _decode_nested(child) for key, child in value.items()}
    return value


# Purpose: Decode one top-level vocabulary record using its declared JSON type.
def _decode_record(record: dict[str, Any]) -> Any:
    """Handle decode record for this stage of the Interactive Fiction pipeline."""
    type_name = str(record.get("type") or "")
    value = _decode_nested(record.get("value"))
    if type_name == "tuple":
        return tuple(value or [])
    if type_name == "list":
        return list(value or [])
    if type_name == "set":
        return set(value or [])
    if type_name == "frozenset":
        return frozenset(value or [])
    if type_name == "dict":
        return dict(value or {})
    if type_name == "str":
        return str(value or "")
    if type_name == "int":
        return int(value or 0)
    if type_name == "float":
        return float(value or 0.0)
    if type_name == "bool":
        return bool(value)
    raise TypeError(f"Unsupported vocabulary record type: {type_name!r}")


# Purpose: Convert a Python value into JSON-safe nested data while preserving tuple/set identity.
def _encode_nested(value: Any) -> Any:
    """Handle encode nested for this stage of the Interactive Fiction pipeline."""
    if isinstance(value, tuple):
        return {"type": "tuple", "items": [_encode_nested(item) for item in value]}
    if isinstance(value, frozenset):
        return {"type": "frozenset", "items": [_encode_nested(item) for item in sorted(value, key=lambda item: str(item).casefold())]}
    if isinstance(value, set):
        return {"type": "set", "items": [_encode_nested(item) for item in sorted(value, key=lambda item: str(item).casefold())]}
    if isinstance(value, list):
        return [_encode_nested(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _encode_nested(child) for key, child in value.items()}
    return value


# Purpose: Encode one Python global back into the JSON representation declared by its record.
def _encode_record_value(value: Any, type_name: str) -> Any:
    """Handle encode record value for this stage of the Interactive Fiction pipeline."""
    if type_name in {"tuple", "list"}:
        return [_encode_nested(item) for item in list(value or [])]
    if type_name in {"set", "frozenset"}:
        return [_encode_nested(item) for item in sorted(value or [], key=lambda item: str(item).casefold())]
    if type_name == "dict":
        return {str(key): _encode_nested(child) for key, child in dict(value or {}).items()}
    return value


# Purpose: Validate and load one vocabulary JSON document without silently repairing bad data.
def _read_vocabulary_document(path: Path) -> dict[str, Any]:
    """Handle read vocabulary document for this stage of the Interactive Fiction pipeline."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError(f"Vocabulary root must be an object: {path}")
    if str(payload.get("schema") or "") != _VOCABULARY_SCHEMA:
        raise ValueError(f"Unexpected vocabulary schema in {path}: {payload.get('schema')!r}")
    groups = payload.get("groups")
    if not isinstance(groups, dict) or not groups:
        raise ValueError(f"Vocabulary has no groups: {path}")
    for name, record in groups.items():
        if not isinstance(name, str) or not name.isupper() or not isinstance(record, dict):
            raise ValueError(f"Invalid vocabulary group {name!r} in {path}")
        _decode_record(record)
    return payload


# Purpose: Atomically persist the editable STORY vocabulary without exposing a partial JSON file.
def _write_vocabulary_document(path: Path, document: dict[str, Any]) -> None:
    """Handle write vocabulary document for this stage of the Interactive Fiction pipeline."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    text = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    try:
        with temp.open("w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# Purpose: Rebind modules that imported a vocabulary global directly before a live STORY reload/edit.
def _propagate_vocabulary_rebind(name: str, old_value: object, new_value: object) -> None:
    """Handle propagate vocabulary rebind for this stage of the Interactive Fiction pipeline."""
    package_prefix = __name__.split(".model.language.vocabulary", 1)[0]
    for module_name, module in list(sys.modules.items()):
        if not module_name or not module_name.startswith(package_prefix):
            continue
        namespace = getattr(module, "__dict__", None)
        if not isinstance(namespace, dict):
            continue
        if namespace.get(name) is old_value:
            namespace[name] = new_value


# Purpose: Install every JSON vocabulary group as a named Python global and optionally propagate rebinding.
def _install_document(document: dict[str, Any], path: Path, *, propagate: bool) -> None:
    """Handle install document for this stage of the Interactive Fiction pipeline."""
    global _ACTIVE_DOCUMENT, _ACTIVE_VOCABULARY_PATH, _LOADED_VOCABULARY_NAMES, __all__
    groups = dict(document.get("groups") or {})
    new_names = set(groups)
    old_names = set(_LOADED_VOCABULARY_NAMES)
    old_values = {name: globals().get(name) for name in old_names | new_names}

    for stale_name in sorted(old_names - new_names):
        globals().pop(stale_name, None)

    for name, record in groups.items():
        globals()[name] = _decode_record(record)

    _ACTIVE_DOCUMENT = document
    _ACTIVE_VOCABULARY_PATH = Path(path)
    _LOADED_VOCABULARY_NAMES = new_names

    if propagate:
        for name in sorted(new_names):
            old_value = old_values.get(name)
            new_value = globals()[name]
            if old_value is not new_value:
                _propagate_vocabulary_rebind(name, old_value, new_value)

    __all__ = sorted(new_names) + [
        "active_vocabulary_path",
        "add_vocabulary_term",
        "contains_any",
        "load_vocabulary",
        "source_vocabulary_path",
        "stage_parser_vocabulary",
        "stage_vocabulary_data",
        "vocabulary_groups",
        "words",
    ]


# Purpose: Load vocabulary from the source asset or an active STORY copy and expose its groups as globals.
def load_vocabulary(path: str | Path | None = None, *, propagate: bool = True) -> Path:
    """Load vocabulary from its authoritative persisted source."""
    target = Path(path) if path is not None else _SOURCE_VOCABULARY_PATH
    with _VOCABULARY_LOCK:
        document = _read_vocabulary_document(target)
        _install_document(document, target, propagate=propagate)
    return target


# Purpose: Merge newly shipped source groups/metadata into an existing STORY vocabulary while preserving human edits.
def _merge_source_and_story(source: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """Handle merge source and story for this stage of the Interactive Fiction pipeline."""
    source_groups = dict(source.get("groups") or {})
    story_groups = dict(story.get("groups") or {})
    merged = dict(source)
    merged_groups: dict[str, Any] = {}
    for name, source_record in source_groups.items():
        record = dict(source_record)
        prior = story_groups.get(name)
        if isinstance(prior, dict) and bool(source_record.get("editable")):
            # Human-editable value is STORY-owned after first staging.  Metadata,
            # descriptions, and derivation recipes continue to follow source.
            record["value"] = prior.get("value", source_record.get("value"))
        merged_groups[name] = record
    merged["groups"] = merged_groups
    return merged


# Purpose: Write the exact parser dictionary extracted from the active story image.
def stage_parser_vocabulary(graph: dict[str, Any], output_dir: str | Path) -> Path:
    """Persist one STORY-level parser vocabulary with no inferred or solver-added words."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_words = list((((graph.get("zmachine") or {}).get("dictionary_data") or {}).get("words") or []))
    if not raw_words:
        # Current canonical graphs store dictionary metadata at the top level node named dictionary.
        for node in list(graph.get("nodes") or []):
            if isinstance(node, dict) and node.get("id") == "dictionary":
                raw_words = list(node.get("words") or [])
                break
    words_exact = [str(word) for word in raw_words if str(word)]
    words = sorted(dict.fromkeys(words_exact), key=lambda item: item.casefold())
    expected = int(((graph.get("analysis") or {}).get("dictionary_word_count") or 0))
    if expected and len(words) != expected:
        raise RuntimeError(
            f"Parser vocabulary mismatch for {graph.get('story_id')}: extracted={len(words)} expected={expected}"
        )
    destination = output_dir / "vocabulary.json"
    payload = {"words": words}
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if not destination.exists() or destination.read_text(encoding="utf-8") != text:
        destination.write_text(text, encoding="utf-8")
    return destination


# Purpose: Stage the checked-in vocabulary data beside a STORY graph, preserving prior human additions on resume.
def stage_vocabulary_data(output_dir: str | Path) -> Path:
    """Handle stage vocabulary data for this stage of the Interactive Fiction pipeline."""
    output_dir = Path(output_dir)
    destination = output_dir / "semantic_language.json"
    source_document = _read_vocabulary_document(_SOURCE_VOCABULARY_PATH)
    output_dir.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        shutil.copy2(_SOURCE_VOCABULARY_PATH, destination)
        return destination

    story_document = _read_vocabulary_document(destination)
    merged = _merge_source_and_story(source_document, story_document)
    if merged != story_document:
        _write_vocabulary_document(destination, merged)
    return destination


# Purpose: Recompute data-defined derived groups after one or more editable source groups change.
def _refresh_dependent_vocabulary(changed_names: set[str]) -> list[str]:
    """Handle refresh dependent vocabulary for this stage of the Interactive Fiction pipeline."""
    groups = dict(_ACTIVE_DOCUMENT.get("groups") or {})
    changed = {str(name) for name in changed_names}
    refreshed: list[str] = []
    made_progress = True
    while made_progress:
        made_progress = False
        for name, record in groups.items():
            if name in changed:
                continue
            dependencies = {str(item) for item in list(record.get("derived_from") or [])}
            expression = str(record.get("expression") or "").strip()
            if not expression or not dependencies.intersection(changed):
                continue
            old_value = globals().get(name)
            try:
                new_value = eval(expression, {**globals(), "re": re}, globals())
            except Exception as exc:
                raise RuntimeError(f"Failed to rebuild derived vocabulary group {name}: {exc}") from exc
            globals()[name] = new_value
            record["value"] = _encode_record_value(new_value, str(record.get("type") or ""))
            _propagate_vocabulary_rebind(name, old_value, new_value)
            changed.add(name)
            refreshed.append(name)
            made_progress = True
    return refreshed


# Purpose: Tokenize semantic evidence conservatively for vocabulary membership.
def words(text: str) -> set[str]:
    """Handle words for this stage of the Interactive Fiction pipeline."""
    return set(re.findall(r"[a-z0-9']+", str(text or "").casefold()))


# Purpose: Match either whole multi-word phrases or individual normalized tokens.
def contains_any(text: str, vocabulary: Any) -> bool:
    """Handle contains any for this stage of the Interactive Fiction pipeline."""
    normalized = " ".join(str(text or "").casefold().split())
    token_set = words(normalized)
    for item in vocabulary or ():
        term = " ".join(str(item or "").casefold().split())
        if not term:
            continue
        if " " in term:
            if term in normalized:
                return True
        elif term in token_set:
            return True
    return False


# Purpose: Return browser-ready rows from the active file-backed vocabulary document.
def vocabulary_groups() -> dict[str, dict[str, object]]:
    """Handle vocabulary groups for this stage of the Interactive Fiction pipeline."""
    with _VOCABULARY_LOCK:
        rows: dict[str, dict[str, object]] = {}
        for name, record in sorted(dict(_ACTIVE_DOCUMENT.get("groups") or {}).items()):
            value = globals().get(name, _decode_record(record))
            editable = bool(record.get("editable"))
            type_name = str(record.get("type") or "")
            if isinstance(value, (tuple, list, set, frozenset)):
                items = sorted(dict.fromkeys(str(item) for item in value), key=lambda item: item.casefold())
                kind = "set" if isinstance(value, (set, frozenset)) else "list"
            elif isinstance(value, dict):
                items = [f"{key}: {value[key]}" for key in sorted(value, key=lambda item: str(item).casefold())]
                kind = "mapping"
            elif isinstance(value, str):
                items = [value]
                kind = "pattern" if ("PATTERN" in name or value.startswith("^") or "(?:" in value) else "text"
            else:
                continue
            rows[name] = {
                "name": name,
                "kind": kind,
                "editable": editable,
                "items": items,
                "count": len(items),
                "description": str(record.get("description") or ""),
                "section": str(record.get("section") or ""),
                "source": str(_ACTIVE_VOCABULARY_PATH.name),
            }
        return rows


# Purpose: Add one term to an editable group, rebuild dependents, and atomically save the active STORY vocabulary.
def add_vocabulary_term(group_name: str, term: str) -> dict[str, object]:
    """Handle add vocabulary term for this stage of the Interactive Fiction pipeline."""
    name = str(group_name or "").strip().upper()
    clean = " ".join(str(term or "").split()).strip()
    with _VOCABULARY_LOCK:
        groups = dict(_ACTIVE_DOCUMENT.get("groups") or {})
        record = groups.get(name)
        if not isinstance(record, dict):
            raise KeyError(f"unknown vocabulary group: {group_name}")
        if not bool(record.get("editable")):
            raise TypeError(f"vocabulary group {name} is read-only")
        if not clean:
            raise ValueError("vocabulary term must not be empty")

        old_value = globals().get(name, _decode_record(record))
        if not isinstance(old_value, (tuple, list, set, frozenset)) or not all(isinstance(item, str) for item in old_value):
            raise TypeError(f"vocabulary group {name} is not an editable string collection")
        existing = list(old_value)
        if any(str(item).casefold() == clean.casefold() for item in existing):
            return {
                "group": name, "term": clean, "added": False, "count": len(existing),
                "path": str(_ACTIVE_VOCABULARY_PATH.name),
            }

        if isinstance(old_value, tuple):
            new_value: Any = tuple(existing + [clean])
        elif isinstance(old_value, list):
            new_value = list(existing) + [clean]
        elif isinstance(old_value, frozenset):
            new_value = frozenset(set(old_value) | {clean})
        else:
            new_value = set(old_value) | {clean}

        globals()[name] = new_value
        record["value"] = _encode_record_value(new_value, str(record.get("type") or ""))
        _propagate_vocabulary_rebind(name, old_value, new_value)
        refreshed = _refresh_dependent_vocabulary({name})
        _write_vocabulary_document(_ACTIVE_VOCABULARY_PATH, _ACTIVE_DOCUMENT)
        return {
            "group": name,
            "term": clean,
            "added": True,
            "count": len(new_value),
            "refreshed": refreshed,
            "path": str(_ACTIVE_VOCABULARY_PATH.name),
        }


# Load the checked-in data asset immediately so explicit imports performed while
# assembling the engine have values.  traverse_zmachine() later switches the
# module to the staged STORY copy and propagates those live values everywhere.
load_vocabulary(_SOURCE_VOCABULARY_PATH, propagate=False)
