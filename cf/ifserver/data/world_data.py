# =============================================================================
# CINTERFORGE IF FILE PURPOSE
# File-backed editable world metadata for Rooms, Objects, Puzzles, Grammar and
# Vocabulary. Structural IDs are the stable keys; code supplies bootstrap
# defaults only when authored JSON is absent or incomplete.
# =============================================================================
from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member, organized_source
from cf.ifserver.data.project_paths import authored_root

import json
import os
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath
from typing import Any

WORLD_DATA_SCHEMA = "cinterforge.ifplayer.world-data.v1"
ASSET_REFERENCE_VERSION = 2
WORLD_KINDS = ("rooms", "objects", "characters", "puzzles", "grammar", "vocabulary", "physics")


def _package_root() -> Path:
    # Server/data/world_data.py lives two levels below the IFPlayer package.
    # Canonical authored WorldData is owned by Story/, never by a legacy
    # ifplayer/data/ sibling.  Keep this root explicit so runtime edits cannot
    # silently recreate the retired tree after the IFPlayer reorganization.
    from .project_paths import story_root
    return story_root()


def story_alias(story_id: str = "", title: str = "") -> str:
    # The data-driven story registry is authoritative whenever this is a known
    # first-class IFPlayer title.  This keeps WorldData/asset assignment aliases
    # identical to launcher/runtime aliases (for example ``dracula``).
    try:
        from .story_registry import BY_STORY_ID
        spec = BY_STORY_ID.get(str(story_id or "").strip())
        if spec is not None:
            return spec.alias
    except Exception:
        pass
    text = f"{story_id} {title}".casefold()
    if "colossal" in text or "cave-adventure" in text or re.search(r"\bcca\b", text):
        return "cca"
    if "zork" in text:
        if re.search(r"(?:zork[^0-9]*(?:iii|3))", text): return "zork3"
        if re.search(r"(?:zork[^0-9]*(?:ii|2))", text): return "zork2"
        return "zork1"
    slug = re.sub(r"[^a-z0-9]+", "-", (story_id or title).casefold()).strip("-")
    return slug or "story"


def canonical_dir(alias: str) -> Path:
    from .project_paths import data_dir
    return data_dir(alias)


def editable_dir(alias: str, story_id: str = "") -> Path | None:
    """Resolve editable WorldData from the requested Project identity.

    The IFPlayer backend can host project-switch requests in one process.  A
    process-global environment binding therefore cannot decide which Project a
    request for ``alias`` belongs to; it is only a launch-time assertion/fallback.
    Resolve known Projects directly from their stable project identity first.
    """
    requested_story_id = str(story_id or "").strip()
    try:
        if requested_story_id:
            from .project_paths import project_root_for_story_id
            project = project_root_for_story_id(requested_story_id).resolve()
        else:
            from .project_paths import project_root
            project = project_root(alias).resolve()
        return authored_root(project)
    except (KeyError, ValueError):
        pass

    story_dir = os.environ.get("CINTERFORGE_IF_WORLD_DATA_DIR", "").strip()
    if story_dir:
        bound = Path(story_dir).expanduser().resolve()
        if bound.name == "Data":
            return bound
        return bound

    root = os.environ.get("CINTERFORGE_IF_WORLD_DATA_ROOT", "").strip()
    if not root:
        return None
    if not requested_story_id:
        raise KeyError(f"No IF project identity for alias {alias!r}")
    return authored_root(Path(root).expanduser() / requested_story_id)


CATALOG_FILES = {"rooms": "places.json", "objects": "things.json", "characters": "people.json"}


def canonical_catalog_path(root: Path, kind: str) -> Path | None:
    filename = CATALOG_FILES.get(kind)
    path = authored_member(root, filename) if filename else None
    return path if path is not None and path.is_file() else None


def _canonical_catalog_dataset(root: Path, kind: str) -> dict[str, Any] | None:
    path = canonical_catalog_path(root, kind)
    if path is None:
        return None
    legacy = authored_member(root, f"{kind}.json")
    if legacy.exists():
        raise ValueError(f"Multiple authored catalog candidates: {path}, {legacy}")
    from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
    rows = resolve_catalog(Path(root), path.stem, json.loads(path.read_text(encoding="utf-8")))
    if not isinstance(rows, list):
        raise ValueError(f"Expected canonical catalog array: {path}")
    world_path = authored_member(root, "world.json")
    world = json.loads(world_path.read_text(encoding="utf-8")) if world_path.exists() else {}
    if not isinstance(world, dict) or not isinstance(world.get("legacy_catalog_metadata", {}), dict):
        raise ValueError(f"Invalid catalog metadata: {world_path}")
    metadata = world.get("legacy_catalog_metadata", {}).get(kind, {})
    if not isinstance(metadata, dict):
        raise ValueError(f"Invalid catalog metadata for {kind}: {world_path}")
    payload = {"schema": WORLD_DATA_SCHEMA, "story_id": Path(root).parent.name,
               "story_alias": story_alias(Path(root).parent.name), "kind": kind,
               "categories": [], **deepcopy(metadata), "records": {}}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError(f"Invalid canonical catalog entry: {path}")
        stable = row["id"]
        # Even the compatibility editor uses stable keys. Old compiled IDs are
        # retained as provenance only, never matched against a regenerated graph.
        if stable in seen:
            raise ValueError(f"Duplicate canonical catalog entry: {path}: {stable}")
        seen.add(stable)
        payload["records"][stable] = dict(row)
    return payload


def write_catalog_dataset(root: Path, kind: str, payload: dict[str, Any]) -> str:
    """Write legacy asset edits back to the one authored catalog, when migrated.

    A bulk legacy graph save cannot drop canonical rows or invent numeric
    identities. Existing fields remain intact unless explicitly edited.
    """
    root = Path(root)
    path = canonical_catalog_path(root, kind)
    if path is None:
        return _write_world_data_json(authored_member(root, f"{kind}.json"), payload)
    authored = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(authored, list) and any(isinstance(row, dict) and 'entity' in row for row in authored):
        raise ValueError('Edit the portable entity.json or Story catalog directly; legacy bulk edits cannot flatten entity folders')
    existing = _canonical_catalog_dataset(root, kind)
    records = payload.get("records", {})
    if not isinstance(records, dict):
        raise ValueError(f"Invalid catalog records: {kind}")
    updated = []
    for stable, old in existing["records"].items():
        incoming = records.get(stable, {})
        if not isinstance(incoming, dict):
            raise ValueError(f"Invalid catalog edit: {stable}")
        if incoming.get("id", stable) != stable:
            raise ValueError(f"Conflicting stable catalog identity: {stable}")
        # Preserve the stable identity and the original opaque legacy binding.
        row = {**old, **incoming, "id": stable}
        if "legacy_id" in old:
            row["legacy_id"] = old["legacy_id"]
        updated.append(row)
    # New entities must be authored in the canonical JSON, not inferred from
    # compiled-object IDs supplied by an older graph editor.
    known = set(existing["records"])
    unknown = set(records) - known
    if unknown:
        raise ValueError(f"Unbound legacy catalog records; edit {path.name} directly: {sorted(unknown)}")
    world_path = authored_member(root, "world.json")
    world = json.loads(world_path.read_text(encoding="utf-8")) if world_path.exists() else {}
    if not isinstance(world, dict) or not isinstance(world.get("legacy_catalog_metadata", {}), dict):
        raise ValueError(f"Invalid catalog metadata: {world_path}")
    meta = world.setdefault("legacy_catalog_metadata", {})
    entry = deepcopy(meta.get(kind, {}))
    for key, value in payload.items():
        if key not in {"records", "unassigned"}:
            entry[key] = deepcopy(value)
    # Retain any parked legacy metadata, without treating it as active entities.
    if payload.get("unassigned"):
        entry.setdefault("unassigned", {}).update(deepcopy(payload["unassigned"]))
    meta[kind] = entry
    _write_world_data_json(world_path, world)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("[\n" + ",\n".join("  " + json.dumps(row, ensure_ascii=False) for row in updated) + "\n]\n", encoding="utf-8")
    tmp.replace(path)
    return str(path)


def _read(path: Path) -> dict[str, Any] | None:
    if path.stem in CATALOG_FILES and path.suffix == ".json":
        base = path.parent.parent if path.parent.name == "Story" and organized_source(path.parent.parent) else path.parent
        canonical = _canonical_catalog_dataset(base, path.stem)
        if canonical is not None:
            return canonical
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def load_dataset(alias: str, kind: str, *, story_id: str = "") -> dict[str, Any] | None:
    if kind not in WORLD_KINDS:
        raise ValueError(kind)
    # Graph maintenance has the stable STORY-id even when the Project has not
    # been materialized yet. Do not require alias discovery for that case.
    if story_id:
        from .project_paths import project_root_for_story_id
        source = authored_member(authored_root(project_root_for_story_id(story_id)), f"{kind}.json")
        payload = _read(source)
        if payload is not None:
            _reconcile_legacy_asset_provenance(payload, source)
        return payload
    editable = editable_dir(alias)
    if editable:
        source = authored_member(editable, f"{kind}.json")
        payload = _read(source)
        if payload is not None:
            _reconcile_legacy_asset_provenance(payload, source)
            return payload
    source = authored_member(canonical_dir(alias), f"{kind}.json")
    payload = _read(source)
    if payload is not None:
        _reconcile_legacy_asset_provenance(payload, source)
    return payload


def _description(node: dict[str, Any]) -> str:
    candidates: list[str] = []
    for key in ("description", "long_description", "observation"):
        value = str(node.get(key) or "").strip()
        if value: candidates.append(value)
    for prop in node.get("properties", []) or []:
        if not isinstance(prop, dict): continue
        value = str(prop.get("packed_string_candidate") or prop.get("text") or "").strip()
        if value: candidates.append(value)
    return max(candidates, key=len, default="")


def _merge_record(generated: dict[str, Any], authored: dict[str, Any] | None) -> dict[str, Any]:
    result = dict(generated)
    if authored:
        # Authored fields always win, including deliberate empty strings.
        result.update(authored)
    return result


def _category_defs(defaults: list[tuple[str, str]]) -> list[dict[str, Any]]:
    return [{"id": key, "name": label} for key, label in defaults]


def _grammar_category(verb: str, form: str) -> str:
    head = str(verb or "").casefold().split("/", 1)[0].strip()
    words = set(re.findall(r"[a-z]+", str(form or "").casefold()))
    movement = {"north","south","east","west","northeast","northwest","southeast","southwest","up","down","in","out","go","enter","exit","climb","walk","run"}
    inventory = {"take","get","drop","inventory","i","carry","remove"}
    placement = {"put","insert","place","throw","give","pour"}
    mechanical = {"open","close","lock","unlock","turn","switch","push","pull","press","move"}
    characters = {"ask","tell","talk","say","answer","show","give"}
    combat = {"attack","kill","fight","hit","strike","cut"}
    resources = {"eat","drink","burn","light","extinguish","wear","remove"}
    perception = {"look","examine","x","read","search","listen","smell"}
    meta = {"save","restore","restart","quit","score","brief","verbose","diagnostic"}
    if head in movement: return "movement"
    if head in inventory: return "inventory"
    if head in placement or words.intersection({"in","into","on","onto","under","through"}) and head in {"put","place","insert","throw"}: return "placement"
    if head in mechanical: return "mechanical"
    if head in characters: return "characters"
    if head in combat: return "combat"
    if head in resources: return "resources"
    if head in perception: return "perception"
    if head in meta: return "meta"
    return "other"




def _editor_display_name(node: dict[str, Any]) -> str:
    """Return a useful authored name for World Editor entity lists.

    Inform 7 Z-machine debug symbols are stable IDs but poor UI labels.  For
    source-authored ``(I_*_U1)`` symbols, derive the human label mechanically
    without story-specific names.
    """
    raw = str(node.get("printed_name") or node.get("display_name") or node.get("name") or node.get("id") or "").strip()
    if raw == "(selfobj)" and str(node.get("semantic_role") or "") == "character":
        return "Player"
    match = re.fullmatch(r"\(I_(.+)_U\d+\)", raw)
    if match:
        text = match.group(1)
        text = re.sub(r"_s(?=_|$)", "'s", text)
        text = text.replace("_", " ")
        return " ".join(word.capitalize() for word in text.split())
    return raw


def _inform7_authored_entity(node: dict[str, Any], inform7_graph: bool) -> bool:
    """Hide Inform compiler/runtime scaffolding from editable entity lists.

    ``K2_thing`` is the compiler-level distinction we need here: it survives
    WorldData display-name overrides, unlike the original ``(I_*_U1)`` debug
    symbol.  Rooms and people are retained independently because rooms are not
    things and a source-derived character role may already have been promoted.
    """
    if not inform7_graph:
        return True
    role = str(node.get("semantic_role") or "")
    classes = {str(value) for value in node.get("classes", []) or []}
    if role in {"room", "character"}:
        return True
    if "K3_direction" in classes:
        return False
    if "K2_thing" in classes:
        return True
    name = str(node.get("name") or "")
    return bool(re.fullmatch(r"\(I_.+_U\d+\)", name))

def generate_datasets(graph: dict[str, Any]) -> dict[str, dict[str, Any]]:
    story_id = str(graph.get("story_id") or "")
    title = str(graph.get("title") or graph.get("story_title") or "")
    alias = story_alias(story_id, title)
    nodes = [n for n in graph.get("nodes", []) or [] if isinstance(n, dict)]
    inform7_graph = any(str(n.get("name") or "") == "K1_room" for n in nodes if n.get("type") == "object")

    room_categories = [
        ("surface", "Surface"), ("underground", "Underground"), ("maze", "Maze"),
        ("portal", "Portal"), ("frontier", "Frontier"), ("other", "Other"),
    ]
    object_categories = [
        ("terrain", "Terrain"), ("character", "Character"), ("plant", "Plant"), ("liquid", "Liquid / Fluid"),
        ("currency", "Currency / Value"), ("container", "Container"), ("vehicle", "Vehicle"),
        ("portal", "Portal"), ("device", "Device"), ("food", "Food"), ("light", "Light"),
        ("readable", "Readable"), ("tool", "Tool"), ("weapon", "Weapon"),
        ("wearable", "Wearable"), ("treasure", "Treasure"), ("fixture", "Fixture / Device"),
        ("supporter", "Supporter"), ("object", "Object"),
    ]

    room_records: dict[str, Any] = {}
    object_records: dict[str, Any] = {}
    character_records: dict[str, Any] = {}
    for node in nodes:
        if node.get("type") != "object":
            continue
        if not _inform7_authored_entity(node, inform7_graph):
            continue
        sid = str(node.get("id") or "").strip()
        if not sid: continue
        role = str(node.get("semantic_role") or "object")
        classes = {str(value) for value in node.get("classes", []) or []}
        is_character = role == "character" or "K8_person" in classes
        common = {
            "id": sid,
            "name": _editor_display_name(node),
            "description": _description(node),
            "image": str(node.get("image") or node.get("thumbnail") or ""),
            "asset3d": str(node.get("asset3d") or node.get("asset") or ""),
            "assets": deepcopy(node.get("assets") if isinstance(node.get("assets"), list) else []),
        }
        if role == "room":
            classes = {str(v).casefold() for v in node.get("classes", []) or []}
            name_cf = str(node.get("name") or "").casefold()
            if "maze" in " ".join(classes) or "maze" in name_cf: category = "maze"
            elif bool(node.get("surface")): category = "surface"
            else: category = "underground"
            common["category"] = category
            common["internal_name"] = str(node.get("name") or "")
            room_records[sid] = common
        else:
            category = role if role in {k for k, _ in object_categories} else "object"
            common["category"] = category
            common["tags"] = [str(v) for v in node.get("semantic_tags", []) or []]
            if is_character:
                common["category"] = "character"
                character_records[sid] = common
            else:
                object_records[sid] = common

    puzzle_records: dict[str, Any] = {}
    puzzle_categories: dict[str, str] = {}
    try:
        from ..model.puzzle import refresh_puzzle_model, PUZZLE_TYPE_DEFINITIONS
        model = refresh_puzzle_model(deepcopy(graph))
        defs = model.get("types") or PUZZLE_TYPE_DEFINITIONS
        puzzle_categories = {str(k): str((v or {}).get("label") or str(k).title()) for k, v in defs.items() if isinstance(v, dict)}
        for pid, rec in (model.get("puzzles") or {}).items():
            if not isinstance(rec, dict): continue
            sid = str(pid)
            puzzle_records[sid] = {
                "id": sid,
                "name": str(rec.get("goal") or rec.get("name") or sid),
                "description": str(rec.get("description") or rec.get("goal") or ""),
                "category": str(rec.get("primary_type") or "general"),
                "room_id": str(rec.get("room_id") or rec.get("room") or ""),
            }
    except Exception:
        pass

    grammar_records: dict[str, Any] = {}
    grammar_categories = {
        "movement":"Movement", "inventory":"Inventory", "placement":"Placement", "mechanical":"Mechanical",
        "characters":"Characters", "combat":"Combat", "resources":"Resources", "perception":"Perception", "meta":"Meta", "other":"Other",
    }
    try:
        grammar_node = next((n for n in nodes if n.get("type") == "parser_grammar"), None)
        if grammar_node:
            seq = 0
            for rec in grammar_node.get("verbs", []) or []:
                aliases = [str(v) for v in rec.get("aliases", []) or [] if str(v).strip()]
                if not aliases: continue
                verb = "/".join(aliases[:4])
                forms: list[str] = []
                for line in rec.get("lines", []) or []:
                    if not isinstance(line, dict): continue
                    for form in line.get("forms", []) or []:
                        form = str(form or "").strip()
                        if form and form not in forms: forms.append(form)
                for form in forms or [""]:
                    seq += 1
                    sid = f"grammar:{seq:04d}"
                    text = f"{verb} {form}".strip()
                    grammar_records[sid] = {"id": sid, "name": text, "description": "", "category": _grammar_category(verb, form), "verb": verb, "form": form}
    except Exception:
        pass

    vocab_records: dict[str, Any] = {}
    vocab_categories = {"verb":"Verb", "noun":"Noun", "preposition":"Preposition", "word":"Word"}
    vocab_node = next((n for n in nodes if n.get("type") == "vocabulary"), None)
    if vocab_node:
        entry_by_word = {str(e.get("word") or ""): e for e in vocab_node.get("entries", []) or [] if isinstance(e, dict)}
        for word in vocab_node.get("words", []) or []:
            word = str(word).strip()
            if not word: continue
            entry = entry_by_word.get(word, {})
            category = "verb" if entry.get("verb_number") else "noun" if entry.get("noun") else "preposition" if entry.get("preposition") else "word"
            sid = f"vocab:{word.casefold()}"
            vocab_records[sid] = {"id": sid, "name": word, "description": "", "category": category}

    base = {"schema": WORLD_DATA_SCHEMA, "story_id": story_id, "title": title, "story_alias": alias}
    return {
        "rooms": {**base, "kind":"rooms", "categories":_category_defs(room_categories), "records":room_records},
        "objects": {**base, "kind":"objects", "categories":_category_defs([(k, v) for k, v in object_categories if k != "character"]), "records":object_records},
        "characters": {**base, "kind":"characters", "categories":[{"id":"character","name":"Character"}], "records":character_records},
        "puzzles": {**base, "kind":"puzzles", "categories":[{"id":k,"name":v} for k,v in sorted(puzzle_categories.items())], "records":puzzle_records},
        "grammar": {**base, "kind":"grammar", "categories":[{"id":k,"name":v} for k,v in grammar_categories.items()], "records":grammar_records},
        "vocabulary": {**base, "kind":"vocabulary", "categories":[{"id":k,"name":v} for k,v in vocab_categories.items()], "records":vocab_records},
        "physics": {**base, "kind":"physics", "settings": {
            "walkSpeed": 2.0,
            "sprintMultiplier": 1.5,
            "groundAcceleration": 18.0,
            "groundDeceleration": 24.0,
            "airControl": 0.35,
            "jumpVelocity": 8.4,
            "flightVerticalSpeed": 3.0,
            "lookSpeed": 1.0,
            "animationSpeed": 1.0
        }},
    }


def normalize_with_authored(graph: dict[str, Any], *, write_canonical: bool = False) -> dict[str, dict[str, Any]]:
    generated = generate_datasets(graph)
    alias = generated["rooms"]["story_alias"]
    story_id = str(generated["rooms"].get("story_id") or "").strip()
    result: dict[str, dict[str, Any]] = {}
    for kind in WORLD_KINDS:
        authored = load_dataset(alias, kind, story_id=story_id)
        payload = deepcopy(generated[kind])
        if authored:
            authored_categories = authored.get("categories")
            if isinstance(authored_categories, list):
                payload["categories"] = authored_categories
                # Terrain is a first-class world-object category.  Older authored
                # datasets predate it; migrate them without disturbing their order.
                if kind == "objects" and not any(isinstance(v, dict) and str(v.get("id") or "") == "terrain" for v in payload["categories"]):
                    payload["categories"] = [{"id":"terrain","name":"Terrain"}, *payload["categories"]]
            # Record-bearing datasets merge authored records. Physics is a settings-only
            # dataset and intentionally has no records member. An authored physics.json
            # must therefore never enter the record merge path.
            if isinstance(payload.get("records"), dict):
                authored_records = authored.get("records") if isinstance(authored.get("records"), dict) else {}
                authored_unassigned = authored.get("unassigned") if isinstance(authored.get("unassigned"), dict) else {}

                # A successful structural build owns entity existence. Authored
                # WorldData owns presentation state for entities that still exist.
                # If a previously removed entity returns with the same canonical ID,
                # restore its parked authored state automatically.
                active_records: dict[str, Any] = {}
                restored_ids: set[str] = set()
                for rid, generated_record in payload["records"].items():
                    authored_record = authored_records.get(rid)
                    if not isinstance(authored_record, dict):
                        authored_record = authored_unassigned.get(rid)
                        if isinstance(authored_record, dict):
                            restored_ids.add(rid)
                    active_records[rid] = _merge_record(
                        generated_record,
                        authored_record if isinstance(authored_record, dict) else None,
                    )
                payload["records"] = active_records

                # Do not leave removed Story entities active as ghosts. Park their
                # authored state instead. The underlying UCI assets remain in the
                # independent Local Assets library and can be assigned elsewhere.
                unassigned_records: dict[str, Any] = {
                    rid: deepcopy(record)
                    for rid, record in authored_unassigned.items()
                    if isinstance(record, dict) and rid not in restored_ids
                }
                for rid, record in authored_records.items():
                    if rid not in active_records and isinstance(record, dict):
                        unassigned_records[rid] = deepcopy(record)

                # Only structural entity datasets expose Unassigned. Other record
                # datasets (puzzles/grammar/vocabulary) retain their generated model.
                if kind in {"rooms", "objects", "characters"}:
                    payload["unassigned"] = unassigned_records
        if kind == "physics" and authored and isinstance(authored.get("settings"), dict):
            payload["settings"].update({k: v for k, v in authored["settings"].items() if isinstance(v, (int, float))})
        # Preserve durable per-asset recovery metadata.  It belongs to WorldData,
        # not to the optional local cache, and must survive graph regeneration.
        if authored and isinstance(authored.get("asset_provenance"), dict):
            payload["asset_provenance"] = deepcopy(authored["asset_provenance"])
        # The World Browser consumes /world-data. Classify the payload returned by
        # that endpoint directly so Terrain does not depend on opening Assets/Build.
        if kind == "objects":
            payload, _ = _classify_terrain_payload(payload)
        result[kind] = payload
        if write_canonical:
            from .project_paths import project_root_for_story_id
            base = authored_root(project_root_for_story_id(story_id)) if story_id else canonical_dir(alias)
            path = authored_member(base, f"{kind}.json")
            if not organized_source(base) and canonical_catalog_path(base, kind) is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8")
    return result


def apply_to_graph(graph: dict[str, Any], datasets: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    datasets = deepcopy(datasets) if datasets is not None else normalize_with_authored(graph)
    # WorldData is authoritative for assignments.  Never mutate it according to
    # presence/absence/default-version state in the optional local asset cache.
    room_records = datasets.get("rooms", {}).get("records", {})
    object_records = datasets.get("objects", {}).get("records", {})
    character_records = datasets.get("characters", {}).get("records", {})
    for node in graph.get("nodes", []) or []:
        if not isinstance(node, dict) or node.get("type") != "object": continue
        sid = str(node.get("id") or "")
        role = str(node.get("semantic_role") or "")
        rec = room_records.get(sid) if role == "room" else character_records.get(sid) if role == "character" else object_records.get(sid)
        if not isinstance(rec, dict): continue
        for field in ("name", "description", "image", "asset3d", "assets"):
            if field in rec: node[field] = rec[field]
        if rec.get("category") and str(node.get("semantic_role") or "") != "room":
            node["semantic_role"] = str(rec["category"])
    graph["world_data"] = {kind: payload for kind, payload in datasets.items()}
    return graph


def _write_world_data_json(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return str(path)


def save_editable_dataset(alias: str, kind: str, payload: dict[str, Any]) -> str:
    """Save authored WorldData directly to the one persistent working copy."""
    if kind not in WORLD_KINDS:
        raise ValueError(kind)
    if not isinstance(payload, dict):
        raise TypeError(f"{kind} payload must be a dictionary")
    ref_version = payload.get("asset_reference_version", 1)
    if not isinstance(ref_version, int) or isinstance(ref_version, bool) or ref_version < 1 or ref_version > ASSET_REFERENCE_VERSION:
        raise ValueError(f"unsupported asset_reference_version: {ref_version!r}")
    _normalize_managed_asset_paths(payload)
    payload["asset_reference_version"] = ASSET_REFERENCE_VERSION

    working_root = editable_dir(alias)
    if working_root is None:
        raise RuntimeError(f"No persistent WorldData directory is bound for {alias!r}")
    return write_catalog_dataset(working_root, kind, payload)


def save_auxiliary(alias: str, name: str, payload: dict[str, Any]) -> str:
    """Save map/map_shell directly to the one persistent working copy."""
    if name not in {"map", "map_shell"}:
        raise ValueError(name)
    if not isinstance(payload, dict):
        raise TypeError(f"{name} payload must be a dictionary")
    working_root = editable_dir(alias)
    if working_root is None:
        raise RuntimeError(f"No persistent WorldData directory is bound for {alias!r}")
    working_path = authored_member(working_root, f"{name}.json")
    return _write_world_data_json(working_path, payload)


def save_editable(alias: str, datasets: dict[str, Any]) -> list[str]:
    written: list[str] = []
    for kind in WORLD_KINDS:
        payload = datasets.get(kind)
        if not isinstance(payload, dict):
            continue
        written.append(save_editable_dataset(alias, kind, payload))
    return written



def _assignment_token(text: str) -> str:
    """Normalize a room/object name to the logical Builds/Assets folder key."""
    value = str(text or "").strip()
    previous = None
    while value != previous:
        previous = value
        value = re.sub(r"\([^()]*\)", " ", value)
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return value.casefold()


def _legacy_original_download_url(version: dict[str, Any]) -> str:
    """Return a retained upstream download/source URL without guessing.

    This is migration-only: WorldData becomes the durable recovery record before
    the legacy local Assets tree is retired.  A viewer page is not treated as a
    download URL unless it is the only source URI the old manifest retained.
    """
    metadata = version.get("metadata") if isinstance(version.get("metadata"), dict) else {}
    candidates = []
    for container in (version, metadata):
        for key in ("original_download_url", "download_url", "downloadUrl", "source_uri", "source_url", "sourceUrl", "url"):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                candidates.append(value.strip())
    return next((value for value in candidates if value.startswith(("http://", "https://"))), "")


def _legacy_asset_provenance_for_path(path: str) -> dict[str, Any] | None:
    """Legacy migration never consults local asset bytes/manifests."""
    return None
def _legacy_local_asset_for_reference(path: str) -> Path | None:
    """Retired: normal/legacy asset references resolve through Cloudflare."""
    return None
def _world_asset_reference(value: Any) -> str:
    """Return the canonical relative shared-Asset path, or an empty string.

    Managed asset identity is bucket-independent. Legacy Builds/Assets prefixes
    are accepted on read for migration, but every subsequent write is relative.
    Provider/source URLs are provenance and are deliberately not asset identity.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip().replace("\\", "/")
    # Accept legacy machine-specific paths on read, but collapse them immediately
    # to the portable identity after the final Assets boundary.
    # This does not read the filesystem.
    marker = "/Assets/"
    if marker in text:
        text = text.split(marker, 1)[1]
    else:
        for prefix in ("<builds>/Assets/", "Builds/Assets/", "/Assets/", "Assets/"):
            if text.startswith(prefix):
                text = text[len(prefix):]
                break
    if not text or re.match(r"^(?:https?:|file:|blob:|data:)", text, re.I):
        return ""
    text = text.lstrip("/")
    if not text or ".." in Path(text).parts:
        return ""
    # Bare relative strings are asset identities only when they name a supported
    # managed asset file. This prevents ordinary WorldData strings/IDs from being
    # mistaken for assets now that the storage prefix is intentionally gone.
    if Path(text).suffix.casefold() not in {
        ".glb", ".gltf", ".fbx", ".bvh", ".obj", ".usd", ".usda", ".usdc", ".usdz",
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ktx", ".ktx2", ".hdr", ".exr",
        ".wav", ".mp3", ".ogg", ".m4a", ".json", ".bin", ".wasm"
    }:
        return ""
    return text


def _collect_world_asset_references(value: Any, out: set[str] | None = None) -> set[str]:
    """Walk the complete WorldData JSON shape and collect every shared Asset path.

    WorldData has evolved beyond the original records[].assets schema.  Migration
    must therefore discover references structurally, not by assuming which field
    contains them.  The provenance table itself is skipped to avoid self-counting.
    """
    if out is None:
        out = set()
    if isinstance(value, str):
        ref = _world_asset_reference(value)
        if ref:
            out.add(ref)
    elif isinstance(value, list):
        for child in value:
            _collect_world_asset_references(child, out)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key == "asset_provenance":
                continue
            _collect_world_asset_references(child, out)
    return out


def _entry_provenance(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    table = payload.get("asset_provenance")
    if not isinstance(table, dict):
        table = {}
        payload["asset_provenance"] = table
    # Normalize old/bare keys without discarding anything we already know.
    normalized: dict[str, dict[str, Any]] = {}
    for key, value in list(table.items()):
        ref = _world_asset_reference(key)
        if ref and isinstance(value, dict):
            normalized.setdefault(ref, {}).update(value)
    if normalized != table:
        payload["asset_provenance"] = normalized
        table = normalized
    return table


def _normalize_managed_asset_paths(value: Any) -> int:
    """Rewrite managed asset identity fields to bucket-independent relative paths.

    Provenance URLs (original_download_url/source_url) are intentionally untouched:
    they identify upstream recovery sources, not CinterForge asset storage.
    """
    changed = 0
    if isinstance(value, dict):
        # asset_provenance is keyed by asset identity, so normalize its keys.
        table = value.get("asset_provenance")
        if isinstance(table, dict):
            normalized = {}
            for key, row in table.items():
                ref = _world_asset_reference(key)
                normalized[ref or key] = row
            if normalized != table:
                value["asset_provenance"] = normalized
                changed += 1
        for key, child in list(value.items()):
            if key in {"asset3d", "asset_path"} and isinstance(child, str):
                ref = _world_asset_reference(child)
                if ref and ref != child:
                    value[key] = ref; changed += 1
            elif key == "path" and isinstance(child, str):
                # Only rewrite paths that are recognizable managed asset refs.
                ref = _world_asset_reference(child)
                if ref and ref != child:
                    value[key] = ref; changed += 1
            elif key != "asset_provenance":
                changed += _normalize_managed_asset_paths(child)
    elif isinstance(value, list):
        for child in value:
            changed += _normalize_managed_asset_paths(child)
    return changed


def _reconcile_legacy_asset_provenance(payload: dict[str, Any], source_path: Path | None = None) -> int:
    """Fill WorldData provenance for *every* shared Asset reference.

    The durable top-level ``asset_provenance`` table is keyed by canonical
    portable asset path.  It survives removal of the legacy local Assets tree
    and covers references wherever they occur in WorldData, not only asset3d or
    records[].assets.  Existing known provenance always wins.
    """
    changed = _normalize_managed_asset_paths(payload)
    refs = _collect_world_asset_references(payload)
    table = _entry_provenance(payload)

    # Preserve provenance already attached to legacy records[].assets entries.
    records = payload.get("records") if isinstance(payload.get("records"), dict) else {}
    for record in records.values():
        if not isinstance(record, dict):
            continue
        for entry in (record.get("assets") or []):
            if not isinstance(entry, dict):
                continue
            ref = _world_asset_reference(entry.get("path"))
            if not ref:
                continue
            refs.add(ref)
            row = table.setdefault(ref, {})
            for key in ("original_download_url", "provider", "source_asset_id", "creator", "license", "source_url"):
                value = entry.get(key)
                if value not in (None, "", [], {}) and not row.get(key):
                    row[key] = value
                    changed += 1

    for ref in sorted(refs):
        row = table.setdefault(ref, {})
        current = str(row.get("original_download_url") or "").strip()
        if not current:
            row["original_download_url"] = "<unknown>"
            current = "<unknown>"
            changed += 1
        # Normal editor/runtime asset resolution is Cloudflare-only.  Do not consult
        # Builds/Assets here, even for legacy provenance recovery.
        # Legacy absolute managed references are normalized to their portable key
        # above; provenance already persisted in WorldData is retained as metadata.

    # Keep legacy per-assignment entries useful during the transition, but make
    # the top-level table the authoritative durable recovery record.
    for record in records.values():
        if not isinstance(record, dict):
            continue
        asset3d = _world_asset_reference(record.get("asset3d"))
        assets = [v for v in (record.get("assets") or []) if isinstance(v, dict)]
        if asset3d and not any(_world_asset_reference(v.get("path")) == asset3d for v in assets):
            assets.append({"kind": "3d", "path": asset3d, "primary": True})
            record["assets"] = assets
            changed += 1
        for entry in assets:
            ref = _world_asset_reference(entry.get("path"))
            row = table.get(ref) if ref else None
            if not isinstance(row, dict):
                continue
            for key, value in row.items():
                if key == "original_download_url" or (value not in ("", None, [], {}) and not entry.get(key)):
                    if entry.get(key) != value:
                        entry[key] = value
                        changed += 1

    # Legacy v1/unversioned data is migration INPUT only.  Loading/opening a
    # project may normalize it in memory so the editor can use portable Cloudflare
    # identities, but it must never rewrite WorldData as a read side effect.
    # save_editable_dataset() is the intentional write boundary that emits v2.
    return changed


def _recover_missing_assignments_from_legacy_assets(payload: dict[str, Any], *, source_path: Path) -> int:
    """Retired local-library recovery. v1 migration only normalizes references already present."""
    return 0
def _count_unknown_provenance_fields(value: Any) -> int:
    """Count persisted provenance fields that still explicitly say <unknown>.

    This is deliberately broader than distinct asset-reference accounting. Older
    WorldData can retain provenance on nested assignment/legacy records that are
    not themselves canonical path keys. Project-open diagnostics must not report
    a clean migration while any such persisted provenance is still unresolved.
    """
    if isinstance(value, dict):
        count = 1 if str(value.get("original_download_url") or "").strip() == "<unknown>" else 0
        return count + sum(_count_unknown_provenance_fields(child) for key, child in value.items() if key != "original_download_url")
    if isinstance(value, list):
        return sum(_count_unknown_provenance_fields(child) for child in value)
    return 0


def reconcile_loaded_world_data_provenance(alias: str) -> dict[str, Any]:
    """Harvest legacy provenance across *every JSON file* in story WorldData.

    WorldData contains more than the six editor datasets (for example map shell,
    placement/runtime state and collaboration-owned files).  Those files can own
    model references too, so limiting migration to WORLD_KINDS loses assets.
    """
    root = editable_dir(alias) or canonical_dir(alias)
    total = known = recovered = unknown = changed_files = unresolved_fields = 0
    changed_paths: list[str] = []
    seen: set[str] = set()
    if not root.is_dir():
        print(f"[asset-provenance] complete story={alias} total=0 known=0 recovered=0 unknown=0 changed_files=0", flush=True)
        return {"story": alias, "total": 0, "known": 0, "recovered": 0, "unknown": 0, "changed_files": 0, "changed_paths": []}

    for source in sorted(root.rglob("*.json")):
        kind = next((k for k, name in CATALOG_FILES.items() if source == authored_member(root, name)), None)
        payload = _canonical_catalog_dataset(root, kind) if kind else _read(source)
        if payload is None:
            continue
        label = source.relative_to(root).as_posix()
        # Missing-assignment recovery is valid only for records the Assets UI can
        # actually assign.  Generic WorldData JSON (especially vocabulary/grammar)
        # may contain names that happen to match managed assets; treating those as
        # assignments manufactures references during project-open.  Provenance
        # harvesting still walks every JSON file below.
        # Project-open must never scan the local Assets tree.  Missing assignments
        # remain missing; the Cloudflare catalog is the authority for normal assets.
        assignment_changes = 0
        refs_before = _collect_world_asset_references(payload)
        table_before = payload.get("asset_provenance") if isinstance(payload.get("asset_provenance"), dict) else {}
        before = {ref: str((table_before.get(ref) or {}).get("original_download_url") or "<unknown>").strip() or "<unknown>" for ref in refs_before}

        changes = assignment_changes + _reconcile_legacy_asset_provenance(payload, source)
        if changes:
            changed_files += 1
            changed_paths.append(source.as_posix())

        unresolved_fields += _count_unknown_provenance_fields(payload)
        refs_after = _collect_world_asset_references(payload)
        table = payload.get("asset_provenance") if isinstance(payload.get("asset_provenance"), dict) else {}
        for ref in sorted(refs_after):
            if ref in seen:
                continue
            seen.add(ref)
            total += 1
            row = table.get(ref) if isinstance(table.get(ref), dict) else {}
            current = str(row.get("original_download_url") or "<unknown>").strip() or "<unknown>"
            previous = before.get(ref, "<unknown>")
            if current != "<unknown>":
                known += 1
                if previous == "<unknown>":
                    recovered += 1
                    print(f"[asset-provenance] recovered story={alias} file={label} asset={ref!r} origin={current!r}", flush=True)
            else:
                unknown += 1
                print(f"[asset-provenance] unknown story={alias} file={label} asset={ref!r}", flush=True)

    print(f"[asset-provenance] complete story={alias} total={total} known={known} recovered={recovered} unknown={unknown} unresolved_fields={unresolved_fields} changed_files={changed_files}", flush=True)
    return {"story": alias, "total": total, "known": known, "recovered": recovered, "unknown": unknown,
            "unresolved_fields": unresolved_fields, "changed_files": changed_files, "changed_paths": changed_paths}


def _reconcile_record_assets(record: dict[str, Any], *, root: Path, by_token: dict[str, list[dict[str, str]]], by_folder: dict[str, dict[str, str]], context: str) -> dict[str, int]:
    from ..assets import asset_management as am

    stats = {"records": 1, "auto_assigned": 0, "advanced": 0, "removed": 0, "ambiguous": 0}

    def normalize_existing(entry: dict[str, Any]) -> dict[str, Any] | None:
        path = str(entry.get("path") or "").strip().replace("\\", "/")
        if not path:
            stats["removed"] += 1
            return None
        builds_prefix = "Builds/Assets/"
        virtual_prefix = "<builds>/Assets/"
        if path.startswith(virtual_prefix):
            relative = path[len(virtual_prefix):]
        elif path.startswith(builds_prefix):
            relative = path[len(builds_prefix):]
        else:
            relative = path
        candidate = (root / relative).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            stats["removed"] += 1
            am.log(f"assignment-reconcile-remove context={context} path={path!r} reason=outside-assets-root")
            return None
        if candidate.is_file():
            out = dict(entry); out["path"] = relative
            return out
        folder_rel = Path(relative).parent.as_posix().casefold()
        replacement = by_folder.get(folder_rel)
        if replacement is not None:
            out = dict(entry)
            old = path
            out["path"] = replacement["path"]
            if not str(out.get("kind") or "").strip():
                out["kind"] = replacement["kind"]
            stats["advanced"] += 1
            am.log(f"assignment-reconcile-advance context={context} old={old!r} new={out['path']!r}")
            return out
        # Do not destroy a collaborator-authored assignment merely because its
        # managed Asset dependency has not arrived yet. Keep the exact reference
        # pending so the next collaboration pull can satisfy it; removing it here
        # made transient transfer ordering permanently erase shared assignments.
        out = dict(entry)
        out["path"] = relative
        out.pop("pending_asset", None)
        out.setdefault("original_download_url", "<unknown>")
        am.log(f"assignment-reconcile-remote context={context} path={path!r} local_cache=absent")
        return out

    assets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw in record.get("assets", []) or []:
        if not isinstance(raw, dict):
            continue
        item = normalize_existing(raw)
        if item is None:
            continue
        key = (str(item.get("path") or ""), str(item.get("kind") or "").casefold())
        if key in seen:
            continue
        seen.add(key); assets.append(item)

    token = _assignment_token(str(record.get("name") or record.get("id") or ""))
    exact = list(by_token.get(token, [])) if token else []
    threed = [v for v in exact if v["kind"] in DEFAULT_3D_KINDS]

    current3d = str(record.get("asset3d") or "").strip().replace("\\", "/")
    if current3d:
        original3d = current3d
        probe = normalize_existing({"path": current3d, "kind": "3d", "primary": True})
        current3d = str((probe or {}).get("path") or "")
        # An explicit authored assignment is authoritative while its exact file
        # still exists.  normalize_existing() above already advances only a
        # missing file to the managed folder's current default.  Do not replace
        # a valid collaborator-authored version merely because manifest.default_version
        # points at a different sibling version.
    if not current3d:
        existing_primary = next((v for v in assets if str(v.get("kind") or "").casefold() in DEFAULT_3D_KINDS and bool(v.get("primary"))), None)
        if existing_primary:
            current3d = str(existing_primary.get("path") or "")
    if not current3d:
        if len(threed) == 1:
            chosen = threed[0]
            current3d = chosen["path"]
            key = (chosen["path"], chosen["kind"])
            if key not in seen:
                assets.append({"kind": chosen["kind"], "path": chosen["path"], "label": chosen["label"], "primary": True})
                seen.add(key)
            stats["auto_assigned"] += 1
            if os.environ.get('CINTERFORGE_DEBUG_ASSIGNMENT_RECONCILE') == '1':
                am.log(f"assignment-reconcile-auto context={context} kind={chosen['kind']} path={chosen['path']}")
        elif len(threed) > 1:
            stats["ambiguous"] += 1
            am.log(f"assignment-reconcile-ambiguous context={context} logical={token!r} candidates={[v['folder'] for v in threed]!r}")

    for item in assets:
        if str(item.get("kind") or "").casefold() in DEFAULT_3D_KINDS:
            item["primary"] = bool(current3d and str(item.get("path") or "") == current3d)
    if current3d and not any(str(v.get("path") or "") == current3d for v in assets):
        replacement = next((v for v in threed if v["path"] == current3d), None)
        if replacement:
            assets.append({"kind": replacement["kind"], "path": replacement["path"], "label": replacement["label"], "primary": True})

    for support_kind in ("image", "animation"):
        candidates = [v for v in exact if v["kind"] == support_kind]
        existing = [v for v in assets if str(v.get("kind") or "").casefold() == support_kind]
        if not existing and len(candidates) == 1:
            chosen = candidates[0]
            assets.append({"kind": chosen["kind"], "path": chosen["path"], "label": chosen["label"], "primary": support_kind == "image"})
            stats["auto_assigned"] += 1
            if support_kind == "image":
                record["image"] = chosen["path"]
            if os.environ.get('CINTERFORGE_DEBUG_ASSIGNMENT_RECONCILE') == '1':
                am.log(f"assignment-reconcile-auto context={context} kind={chosen['kind']} path={chosen['path']}")
        elif not existing and len(candidates) > 1:
            stats["ambiguous"] += 1
            am.log(f"assignment-reconcile-ambiguous context={context} logical={token!r} kind={support_kind} candidates={[v['folder'] for v in candidates]!r}")

    current_image = str(record.get("image") or "").strip().replace("\\", "/")
    if current_image:
        probe = normalize_existing({"path": current_image, "kind": "image", "primary": True})
        record["image"] = str((probe or {}).get("path") or "")
    elif not any(str(v.get("kind") or "").casefold() == "image" for v in assets):
        record["image"] = ""

    record["asset3d"] = current3d
    record["assets"] = assets
    return stats


def reconcile_assignment_datasets(datasets: dict[str, dict[str, Any]], *, _asset_index=None) -> dict[str, int]:
    """Compatibility no-op: WorldData, never the local cache, owns assignments.

    Older code reconciled records against Builds/Assets and
    could auto-assign, advance, or remove collaborator-authored references.  That
    made cache state destructive.  Keep the API while making it data-preserving.
    """
    records = 0
    for kind in ("rooms", "objects", "characters"):
        payload = datasets.get(kind)
        table = payload.get("records") if isinstance(payload, dict) else None
        if isinstance(table, dict):
            records += sum(1 for value in table.values() if isinstance(value, dict))
    return {"records": records, "auto_assigned": 0, "advanced": 0, "removed": 0, "ambiguous": 0}


ASSIGNMENT_DATASET_SCHEMA = "cinterforge.if.asset-assignment.v1"


def available_assignment_datasets(active_alias: str | None = None) -> list[dict[str, Any]]:
    """Return authored Rooms + Objects + Characters for the Assets assignment workspace.

    When an active story is supplied, return only that story.  Runtime editable
    WorldData is process-global by design, so enumerating unrelated projects while
    it is bound would otherwise let the active story data masquerade as another
    project (the observed Devours -> Dracula Assets leak).
    """
    rows: list[dict[str, Any]] = []
    series_aliases: set[str] = set()
    series_project = None
    if active_alias:
        from .project_paths import project_root
        try:
            candidate = project_root(str(active_alias))
        except (KeyError, ValueError):
            candidate = None
        if candidate is not None and (candidate / "Project" / "metaproject.json").is_file():
            from .metaproject import constituent_aliases
            aliases = tuple(constituent_aliases(candidate))
            series_aliases = set(aliases)
            projects = [project_root(alias) for alias in aliases]
            projects = [project for project in projects if (authored_root(project)).is_dir()]
            series_project = candidate
    if series_project is not None:
        pass
    elif active_alias:
        try:
            from .project_paths import project_root
            active_project = project_root(str(active_alias))
        except (KeyError, ValueError):
            projects = []
        else:
            projects = [active_project] if (authored_root(active_project)).is_dir() else []
    else:
        projects = sorted(
            (p for p in _package_root().glob("STORY-*") if authored_root(p).is_dir()),
            key=lambda value: value.name.casefold(),
        )
    for project in projects:
        probe = _read(authored_member(authored_root(project), "objects.json")) or _read(authored_member(authored_root(project), "rooms.json")) or _read(authored_member(authored_root(project), "characters.json")) or {}
        alias = str(probe.get("story_alias") or "").strip()
        if not alias:
            try:
                from .story_registry import BY_STORY_ID
                spec = BY_STORY_ID.get(project.name)
                alias = spec.alias if spec is not None else "story-" + re.sub(r"[^a-z0-9]+", "-", project.name[6:].casefold()).strip("-")
            except Exception:
                alias = "story-" + re.sub(r"[^a-z0-9]+", "-", project.name[6:].casefold()).strip("-")
        if alias in series_aliases:
            # Every Story in a Series keeps its own authoritative WorldData.
            # The Series is a composition surface, never a replacement data owner.
            objects = _read(authored_member(authored_root(project), "objects.json"))
            rooms = _read(authored_member(authored_root(project), "rooms.json"))
            characters = _read(authored_member(authored_root(project), "characters.json"))
        else:
            objects = load_dataset(alias, "objects")
            rooms = load_dataset(alias, "rooms")
            characters = load_dataset(alias, "characters")
        if not any(isinstance(v, dict) for v in (objects, rooms, characters)):
            continue
        base = next(v for v in (objects, rooms, characters) if isinstance(v, dict))
        bundle = {
            "objects": deepcopy(objects) if isinstance(objects, dict) else {},
            "rooms": deepcopy(rooms) if isinstance(rooms, dict) else {},
            "characters": deepcopy(characters) if isinstance(characters, dict) else {},
        }
        objects = bundle["objects"]; rooms = bundle["rooms"]; characters = bundle["characters"]
        object_records = objects.get("records") if isinstance(objects, dict) and isinstance(objects.get("records"), dict) else {}
        room_records = rooms.get("records") if isinstance(rooms, dict) and isinstance(rooms.get("records"), dict) else {}
        character_records = characters.get("records") if isinstance(characters, dict) and isinstance(characters.get("records"), dict) else {}
        def normalized(records: dict[str, Any]) -> list[dict[str, Any]]:
            result=[]
            for rid, rec in sorted(records.items(), key=lambda item:(str((item[1] or {}).get("name") or "").casefold(), item[0])):
                if not isinstance(rec, dict):
                    continue
                row=dict(rec); row.setdefault("id", str(rid)); row["assets"] = [dict(v) for v in row.get("assets", []) if isinstance(v, dict)]
                result.append(row)
            return result
        rows.append({
            "schema": ASSIGNMENT_DATASET_SCHEMA,
            "alias": alias,
            "story_id": str(base.get("story_id") or ""),
            "title": str(base.get("title") or project.name[6:].replace("-", " ")),
            "object_count": len(object_records),
            "room_count": len(room_records),
            "character_count": len(character_records),
            "objects": normalized(object_records),
            "rooms": normalized(room_records),
            "characters": normalized(character_records),
        })
    return rows


def available_object_datasets() -> list[dict[str, Any]]:
    """Backward-compatible object-only assignment payload."""
    return [{k:v for k,v in game.items() if k != "rooms"} for game in available_assignment_datasets()]


def _asset_ref(path: str) -> str:
    value = str(path or "").strip().replace("\\", "/")
    if re.match(r"^(?:https?:|file:|blob:|data:)", value, re.I) or re.match(r"^[A-Za-z]:/", value):
        raise ValueError("managed asset path must be relative")
    for prefix in ("<builds>/Assets/", "Builds/Assets/", "/Assets/", "Assets/"):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    value = value.lstrip("/")
    if value and ".." in Path(value).parts:
        raise ValueError("managed asset path may not escape the asset root")
    return value


def _write_record(alias: str, kind: str, node_id: str, mutate, *, story_id: str = "") -> dict[str, Any]:
    """Mutate the active WorldData record without making source/cache state authoritative.

    During an editor session the synchronized Runtime/.../WorldData file is the
    authority and is the only copy written.  Canonical Story/Data is a bootstrap
    source used only when no editable WorldData is bound.
    """
    if kind not in {"objects", "rooms", "characters"}:
        raise ValueError("kind must be objects, rooms, or characters")
    editable = editable_dir(alias, story_id)
    if editable is None:
        raise RuntimeError(
            f"No synchronized WorldData directory is bound for {alias!r}; refusing to write project/source Data"
        )
    target = authored_member(editable, f"{kind}.json")
    payload = _read(target)
    if not isinstance(payload, dict):
        # Canonical Story/Data is bootstrap input only.  It may seed a newly bound
        # WorldData file, but it is never a mutation target.
        if story_id:
            from .project_paths import project_root_for_story_id
            bootstrap_dir = authored_root(project_root_for_story_id(story_id))
        else:
            bootstrap_dir = canonical_dir(alias)
        payload = _read(authored_member(bootstrap_dir, f"{kind}.json"))
    if not isinstance(payload, dict):
        raise FileNotFoundError(target)
    records = payload.get("records") if isinstance(payload.get("records"), dict) else {}
    record = records.get(node_id)
    if not isinstance(record, dict) and canonical_catalog_path(editable, kind) is not None:
        # Explicit legacy editor requests may resolve the exact retained old ID.
        # Never use this alias during graph reconciliation or bulk writes.
        aliases = [row for row in records.values() if isinstance(row, dict) and row.get("legacy_id") == node_id]
        if len(aliases) == 1:
            record = aliases[0]
    if not isinstance(record, dict):
        raise KeyError(f"Unknown IF {kind[:-1]} {node_id!r} for {alias}")
    mutate(record)
    payload["records"] = records
    write_catalog_dataset(editable, kind, payload)

    # Saving authored WorldData is local-only. Do not register or publish a
    # collaboration change here; explicit Push/Sync owns local -> Cloudflare.
    return dict(record)


DEFAULT_3D_KINDS = {"3d", "object", "model", "character", "animated", "animated3d"}
IMAGE_KINDS = {"image", "thumbnail"}

def add_asset_assignment(alias: str, kind: str, node_id: str, asset_path: str, asset_kind: str, *, label: str = "", primary: bool = False, provenance: dict[str, Any] | None = None, story_id: str = "") -> dict[str, Any]:
    """Attach a saved asset to a room/object.

    Rooms and game objects share the same model: exactly one selected/default 3D
    representation when any 3D assignments exist, plus any number of supporting
    images, animations, and additional models/characters. ``asset3d`` remains the
    compatibility field for the selected/default 3D assignment.
    """
    alias=str(alias or "").strip(); node_id=str(node_id or "").strip(); kind=str(kind or "").strip().casefold()
    path=_asset_ref(asset_path); asset_kind=str(asset_kind or "asset").strip().casefold() or "asset"
    if not alias or not node_id or not path:
        raise ValueError("alias, node_id and asset_path are required")
    def mutate(record: dict[str, Any]) -> None:
        assets=[dict(v) for v in record.get("assets", []) if isinstance(v, dict)]
        existing=next((v for v in assets if str(v.get("path") or "") == path and str(v.get("kind") or "").casefold() == asset_kind), None)
        make_default = asset_kind in DEFAULT_3D_KINDS and (bool(primary) or not str(record.get("asset3d") or "").strip())
        if existing is None:
            existing={"kind":asset_kind,"path":path,"label":str(label or "").strip()}
            assets.append(existing)
        elif label:
            existing["label"] = str(label).strip()
        prov = dict(provenance or {})
        for key in ("original_download_url","provider","source_asset_id","creator","license","source_url"):
            value=prov.get(key)
            if value not in (None,"",[],{}) and (key=="original_download_url" or not existing.get(key)):
                existing[key]=value
        existing.setdefault("original_download_url","<unknown>")
        if asset_kind in DEFAULT_3D_KINDS:
            if make_default:
                for v in assets:
                    if str(v.get("kind") or "").casefold() in DEFAULT_3D_KINDS:
                        v["primary"] = (v is existing)
                record["asset3d"] = path
            else:
                existing["primary"] = str(record.get("asset3d") or "") == path
        else:
            existing["primary"] = bool(primary)
            if primary:
                for v in assets:
                    if v is not existing and str(v.get("kind") or "").casefold() == asset_kind:
                        v["primary"] = False
        record["assets"] = assets
        if asset_kind in IMAGE_KINDS and (primary or not str(record.get("image") or "")):
            record["image"] = path
    return _write_record(alias, kind, node_id, mutate, story_id=story_id)


def remove_asset_assignment(alias: str, kind: str, node_id: str, asset_path: str, asset_kind: str = "", *, story_id: str = "") -> dict[str, Any]:
    path=_asset_ref(asset_path); requested=str(asset_kind or "").strip().casefold()
    def mutate(record: dict[str, Any]) -> None:
        old=[dict(v) for v in record.get("assets", []) if isinstance(v, dict)]
        kept=[v for v in old if not (str(v.get("path") or "") == path and (not requested or str(v.get("kind") or "").casefold() == requested))]
        record["assets"] = kept
        if str(record.get("asset3d") or "") == path:
            replacement=next((v for v in kept if str(v.get("kind") or "").casefold() in DEFAULT_3D_KINDS and v.get("primary")), None)
            if replacement is None:
                replacement=next((v for v in kept if str(v.get("kind") or "").casefold() in DEFAULT_3D_KINDS), None)
            replacement_path=str((replacement or {}).get("path") or "")
            for v in kept:
                if str(v.get("kind") or "").casefold() in DEFAULT_3D_KINDS:
                    v["primary"] = str(v.get("path") or "") == replacement_path
            record["asset3d"] = replacement_path
        if str(record.get("image") or "") == path:
            replacement=next((str(v.get("path") or "") for v in kept if str(v.get("kind") or "").casefold() in IMAGE_KINDS and v.get("primary")), "")
            record["image"] = replacement
    return _write_record(str(alias or "").strip(), str(kind or "").strip().casefold(), str(node_id or "").strip(), mutate, story_id=story_id)

def set_object_asset(alias: str, object_id: str, asset3d: str) -> dict[str, Any]:
    """Backward-compatible setter for the primary 3D asset."""
    value=_asset_ref(asset3d) if str(asset3d or "").strip() else ""
    if not value:
        def clear(record): record["asset3d"] = ""
        return _write_record(str(alias or "").strip(), "objects", str(object_id or "").strip(), clear)
    return add_asset_assignment(alias, "objects", object_id, value, "3d", primary=True)

def _classify_terrain_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Preserve explicit per-object Terrain classification without name inference.

    Terrain membership is authored WorldData.  Asset names such as Gate, Tower,
    House, Wall, or Castle must never change category implicitly because adding or
    reassigning a 3D asset must not change which objects participate in Terrain.
    Each explicitly categorized Terrain object owns its own transform.
    """
    if not isinstance(payload, dict):
        return payload, False
    categories = payload.get("categories") if isinstance(payload.get("categories"), list) else []
    changed = False
    if not any(isinstance(value, dict) and str(value.get("id") or "") == "terrain" for value in categories):
        categories.insert(0, {"id": "terrain", "name": "Terrain"})
        changed = True
    payload["categories"] = categories
    return payload, changed

def migrate_terrain_categories(alias: str) -> dict[str, Any]:
    """Persist the same generic Terrain classification returned by /world-data."""
    base=canonical_dir(alias); path=authored_member(base, "objects.json"); payload=_read(path)
    if not isinstance(payload,dict): return {}
    payload, changed=_classify_terrain_payload(payload)
    if changed:
        write_catalog_dataset(base, "objects", payload)
        root=editable_dir(alias)
        if root and root != base:
            write_catalog_dataset(root, "objects", payload)
    return payload

