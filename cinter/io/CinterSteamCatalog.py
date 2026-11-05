"""
Steam Catalog API endpoints for the Collection workspace.

Provides catalog data with local state overlay for Steam Stuff panel.
Catalog items appear in the gallery even when not downloaded, with visual
state indicating whether the local asset exists or is active.

Endpoints:
    GET     /api/v1/steam/catalog              - Get full catalog
    GET     /api/v1/steam/catalog/categories   - Get catalog categories
    GET     /api/v1/steam/catalog/items        - Get all catalog items
    GET     /api/v1/steam/catalog/items/{id}   - Get specific item
    GET     /api/v1/steam/local-state          - Get local state for all items
    PUT     /api/v1/steam/local-state/{id}     - Update local state for item
"""

import os
import json
from pathlib import Path
from cinter.io.CinterLog import print_log


def get_steam_catalog_path(base_dir=None):
    """Get the path to the Steam catalog JSON file."""
    if base_dir is None:
        base_dir = Path.home() / "CIIData" / "Steam"
    return base_dir / "catalog.json"


def get_steam_local_state_path(base_dir=None):
    """Get the path to the Steam local state JSON file."""
    if base_dir is None:
        base_dir = Path.home() / "CIIData" / "Steam"
    return base_dir / "local_state.json"


def get_steam_storage_path(base_dir=None):
    """Get the path to the Steam data directory."""
    if base_dir is None:
        base_dir = Path.home() / "CIIData" / "Steam"
    path = Path(base_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_catalog(base_dir=None):
    """Get the Steam catalog."""
    catalog_path = get_steam_catalog_path(base_dir)
    if not catalog_path.exists():
        return None
    try:
        with open(catalog_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print_log(f"[SteamCatalog] Failed to read catalog: {e}")
        return None


def get_catalog_categories(base_dir=None):
    """Get catalog categories."""
    catalog = get_catalog(base_dir)
    if not catalog:
        return {}
    return catalog.get("categories", {})


def get_catalog_items(base_dir=None):
    """Get all catalog items."""
    catalog = get_catalog(base_dir)
    if not catalog:
        return []
    items = []
    categories = catalog.get("categories", {})
    for cat_key, cat_data in categories.items():
        if "items" in cat_data:
            for item in cat_data["items"]:
                item["category"] = cat_key
                items.append(item)
    return items


def get_catalog_item(item_id, base_dir=None):
    """Get a specific catalog item by ID."""
    items = get_catalog_items(base_dir)
    for item in items:
        if item.get("id") == item_id:
            return item
    return None


def get_local_state(base_dir=None):
    """Get local state for all Steam items."""
    state_path = get_steam_local_state_path(base_dir)
    if not state_path.exists():
        return {}
    try:
        with open(state_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print_log(f"[SteamCatalog] Failed to read local state: {e}")
        return {}


def save_local_state(state, base_dir=None):
    """Save local state for Steam items."""
    state_path = get_steam_local_state_path(base_dir)
    try:
        with open(state_path, "w") as f:
            json.dump(state, f, indent=2)
        return True
    except IOError as e:
        print_log(f"[SteamCatalog] Failed to save local state: {e}")
        return False


def update_local_state(item_id, state, base_dir=None):
    """Update local state for a specific Steam item.
    
    States: not-owned, owned, downloaded, loaded, active
    """
    state_path = get_steam_local_state_path(base_dir)
    local_state = get_local_state(base_dir)
    local_state[item_id] = state
    if save_local_state(local_state, base_dir):
        print_log(f"[SteamCatalog] Updated state for {item_id}: {state}")
        return local_state[item_id]
    return None


def get_item_state(item_id, base_dir=None):
    """Get local state for a specific item."""
    local_state = get_local_state(base_dir)
    return local_state.get(item_id, "not-owned")


def is_item_downloaded(item_id, base_dir=None):
    """Check if item is downloaded."""
    state = get_item_state(item_id, base_dir)
    return state in ("downloaded", "loaded", "active")


def is_item_loaded(item_id, base_dir=None):
    """Check if item is loaded."""
    state = get_item_state(item_id, base_dir)
    return state in ("loaded", "active")


def is_item_active(item_id, base_dir=None):
    """Check if item is active."""
    return get_item_state(item_id, base_dir) == "active"
