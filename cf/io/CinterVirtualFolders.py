"""
Virtual Folder Manifest helpers for the Collection workspace.

Provides CRUD operations for virtual folder manifests (TCG decks, favorites,
albums, wishlists) stored as JSON under the CinterForge runtime storage root.

HTTP routes are registered in CinterHTTP.py:
    GET    /api/v1/virtual-folders          - List all manifest IDs
    GET    /api/v1/virtual-folders/{id}     - Get manifest by ID
    POST   /api/v1/virtual-folders          - Create/update manifest
    POST   /api/v1/virtual-folders/{id}/cards  - Add card to manifest
"""

import os
import json
from pathlib import Path
from datetime import datetime, timezone
from cf.io.CinterLog import print_log


def get_virtual_folder_storage_path(base_dir=None):
    """Get the path to the virtual folders JSON storage directory."""
    if base_dir is None:
        native_root = os.environ.get("CINTERFORGE_DESKTOP_USER_DATA_ROOT")
        if native_root:
            from cf.io.CinterIO import application_root
            base_dir = application_root(native_root) / "Collections"
        else:
            from cf.io.CinterFileIO import cinterforgeDocumentsPath
            base_dir = Path(cinterforgeDocumentsPath()) / "Collections"
    path = Path(base_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _manifest_path_for_id(manifest_id, base_dir=None):
    """Resolve a safe nested manifest id to a JSON path under storage."""
    raw = str(manifest_id or "").strip().replace("\\", "/")
    raw = raw[:-5] if raw.lower().endswith(".json") else raw
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    if not parts:
        raise ValueError("manifest id is required")
    for part in parts:
        if part == "." or part == ".." or "/" in part or "\\" in part:
            raise ValueError(f"invalid manifest path segment: {part!r}")
    storage = get_virtual_folder_storage_path(base_dir)
    manifest_path = storage.joinpath(*parts).with_suffix(".json")
    storage_resolved = storage.resolve()
    if manifest_path.exists():
        path_resolved = manifest_path.resolve()
    else:
        path_resolved = manifest_path.parent.resolve() / manifest_path.name
    if storage_resolved not in path_resolved.parents and path_resolved != storage_resolved:
        raise ValueError("manifest path escaped virtual folder storage")
    return manifest_path


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _card_ref_count(card_ref):
    try:
        count = int(card_ref.get("count", 1) or 1)
        return count if count > 0 else 1
    except Exception:
        return 1


def list_virtual_folders(base_dir=None):
    """List all virtual folder manifest IDs."""
    storage = get_virtual_folder_storage_path(base_dir)
    manifests = []
    for f in storage.rglob("*.json"):
        manifests.append(str(f.relative_to(storage).with_suffix("")).replace(os.sep, "/"))
    return sorted(manifests)


def get_virtual_folder(manifest_id, base_dir=None):
    """Get a virtual folder manifest by ID."""
    manifest_path = _manifest_path_for_id(manifest_id, base_dir)
    if not manifest_path.exists():
        return None
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        return manifest
    except (json.JSONDecodeError, IOError) as e:
        print_log(f"[VirtualFolder] Failed to read manifest {manifest_id}: {e}")
        return None


def save_virtual_folder(manifest_id, manifest_data, base_dir=None):
    """Save or update a virtual folder manifest."""
    if not isinstance(manifest_data, dict):
        return None
    manifest_path = _manifest_path_for_id(manifest_id, base_dir)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Ensure manifest has required fields
    if "id" not in manifest_data:
        manifest_data["id"] = manifest_id
    if not isinstance(manifest_data.get("metadata"), dict):
        manifest_data["metadata"] = {}
    manifest_data["metadata"]["modified"] = _now_iso()
    if "created" not in manifest_data.get("metadata", {}):
        manifest_data["metadata"]["created"] = _now_iso()
    
    try:
        tmp_path = manifest_path.with_suffix(manifest_path.suffix + ".tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(manifest_data, f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp_path, manifest_path)
        print_log(f"[VirtualFolder] Saved manifest {manifest_id}")
        return manifest_data
    except IOError as e:
        print_log(f"[VirtualFolder] Failed to save manifest {manifest_id}: {e}")
        return None


def delete_virtual_folder(manifest_id, base_dir=None):
    """Delete a virtual folder manifest."""
    manifest_path = _manifest_path_for_id(manifest_id, base_dir)
    if manifest_path.exists():
        try:
            manifest_path.unlink()
            print_log(f"[VirtualFolder] Deleted manifest {manifest_id}")
            return True
        except IOError as e:
            print_log(f"[VirtualFolder] Failed to delete manifest {manifest_id}: {e}")
            return False
    return False


def add_card_to_manifest(manifest_id, card_ref, base_dir=None):
    """Add a card to a virtual folder manifest."""
    manifest = get_virtual_folder(manifest_id, base_dir)
    if not manifest:
        manifest = {
            "id": manifest_id,
            "name": str(manifest_id).split("/")[-2] if "/" in str(manifest_id) else str(manifest_id),
            "kind": "collection",
            "cards": [],
            "metadata": {},
        }
    
    manifest.setdefault("cards", [])
    source = str(card_ref.get("source") or card_ref.get("source_kind") or "reference").strip() or "reference"
    uci = str(card_ref.get("uci") or "").strip()
    if not uci:
        return None
    count = _card_ref_count(card_ref)
    for index, existing in enumerate(manifest["cards"]):
        if existing.get("uci") == uci and (existing.get("source") or existing.get("source_kind") or "reference") == source:
            duplicate_policy = str(card_ref.get("duplicate_policy") or "").strip().lower()
            if duplicate_policy == "preserve":
                existing["count"] = _card_ref_count(existing)
            else:
                existing["count"] = _card_ref_count(existing) + count
            existing["position"] = existing.get("position", index)
            if "snapshot" in card_ref:
                existing["snapshot"] = card_ref.get("snapshot")
            if "publisher_code" in card_ref:
                existing["publisher_code"] = card_ref.get("publisher_code")
            saved = save_virtual_folder(manifest_id, manifest, base_dir)
            return existing if saved else None
    card = {
        "uci": uci,
        "source": source,
        "count": count,
        "position": len(manifest["cards"])
    }
    for key in ("publisher_code", "game", "role", "snapshot"):
        if key in card_ref:
            card[key] = card_ref.get(key)
    manifest["cards"].append(card)
    manifest["metadata"]["modified"] = _now_iso()
    
    if save_virtual_folder(manifest_id, manifest, base_dir):
        return card
    return None


def update_card_metadata_in_manifest(manifest_id, updates, base_dir=None):
    """Merge compact metadata into existing card snapshots by UCI."""
    manifest = get_virtual_folder(manifest_id, base_dir)
    if not manifest or not isinstance(updates, list):
        return None
    cards = manifest.get("cards") if isinstance(manifest.get("cards"), list) else []
    by_uci = {}
    for update in updates:
        if not isinstance(update, dict):
            continue
        uci = str(update.get("uci") or "").strip()
        metadata = update.get("metadata")
        if uci and isinstance(metadata, dict):
            by_uci[uci] = metadata
    updated = 0
    for ref in cards:
        if not isinstance(ref, dict):
            continue
        uci = str(ref.get("uci") or "").strip()
        metadata = by_uci.get(uci)
        if not metadata:
            continue
        snapshot = ref.get("snapshot") if isinstance(ref.get("snapshot"), dict) else {}
        existing = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), dict) else {}
        merged = dict(existing)
        merged.update(metadata)
        snapshot["metadata"] = merged
        provenance = snapshot.get("provenance") if isinstance(snapshot.get("provenance"), dict) else {}
        provenance.update({"source": "registry-scryfall-compact", "uci": uci})
        snapshot["provenance"] = provenance
        ref["snapshot"] = snapshot
        updated += 1
    if not updated:
        return {"manifest": manifest, "updated": 0}
    saved = save_virtual_folder(manifest_id, manifest, base_dir)
    return {"manifest": saved, "updated": updated} if saved else None


def remove_card_from_manifest(manifest_id, index, base_dir=None):
    """Remove a card from a virtual folder manifest by index."""
    manifest = get_virtual_folder(manifest_id, base_dir)
    if not manifest or "cards" not in manifest:
        return False
    
    if index < 0 or index >= len(manifest["cards"]):
        return False
    
    manifest["cards"].pop(index)
    # Reindex remaining cards
    for i in range(index, len(manifest["cards"])):
        manifest["cards"][i]["position"] = i
    manifest["metadata"]["modified"] = _now_iso()
    
    if save_virtual_folder(manifest_id, manifest, base_dir):
        return True
    return False


def get_card_count(manifest_id, base_dir=None):
    """Get the number of cards in a virtual folder manifest."""
    manifest = get_virtual_folder(manifest_id, base_dir)
    if not manifest:
        return 0
    return len(manifest.get("cards", []))
