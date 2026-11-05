"""
Vault Aggregate API endpoints for the Collection workspace.

Provides aggregate views for the Vault panel with digital twin membership,
per-card valuation, total collection value computation, and drilldown rows
by card type, source, collection, or physical storage location.

Endpoints:
    GET     /api/v1/vault/cards              - Get all cards
    POST    /api/v1/vault/cards              - Add/update card
    PUT     /api/v1/vault/cards/{id}         - Update card
    DELETE  /api/v1/vault/cards/{id}         - Remove card
    GET     /api/v1/vault/cards/{id}/twin    - Get digital twin info
    POST    /api/v1/vault/cards/{id}/twin    - Create/update digital twin
    GET     /api/v1/vault/valuations         - Get all valuations
    PUT     /api/v1/vault/valuations/{id}    - Update valuation
    GET     /api/v1/vault/summary            - Get aggregate summary (total value, counts)
    GET     /api/v1/vault/drilldown          - Get drilldown rows by grouping type
"""

import os
import json
from pathlib import Path
from datetime import datetime, timezone
from cinter.io.CinterLog import print_log


def get_vault_storage_path(base_dir=None):
    """Get the path to the Vault data directory."""
    if base_dir is None:
        base_dir = Path.home() / "CIIData" / "Vault"
    path = Path(base_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_cards_path(base_dir=None):
    """Get the path to the cards JSON file."""
    return get_vault_storage_path(base_dir) / "cards.json"


def get_valuations_path(base_dir=None):
    """Get the path to the valuations JSON file."""
    return get_vault_storage_path(base_dir) / "valuations.json"


def get_cards(base_dir=None):
    """Get all vault cards."""
    cards_path = get_cards_path(base_dir)
    if not cards_path.exists():
        return []
    try:
        with open(cards_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print_log(f"[VaultAggregate] Failed to read cards: {e}")
        return []


def save_cards(cards, base_dir=None):
    """Save vault cards."""
    cards_path = get_cards_path(base_dir)
    try:
        with open(cards_path, "w") as f:
            json.dump(cards, f, indent=2)
        return True
    except IOError as e:
        print_log(f"[VaultAggregate] Failed to save cards: {e}")
        return False


def get_card(card_id, base_dir=None):
    """Get a specific card by ID."""
    cards = get_cards(base_dir)
    for card in cards:
        if card.get("id") == card_id:
            return card
    return None


def update_card(card_id, card_data, base_dir=None):
    """Update or add a card."""
    cards = get_cards(base_dir)
    for i, card in enumerate(cards):
        if card.get("id") == card_id:
            cards[i].update(card_data)
            cards[i]["modified"] = datetime.now(timezone.utc).isoformat()
            if save_cards(cards, base_dir):
                return cards[i]
            return None
    card_data["id"] = card_id
    card_data["created"] = datetime.now(timezone.utc).isoformat()
    card_data["modified"] = datetime.now(timezone.utc).isoformat()
    cards.append(card_data)
    if save_cards(cards, base_dir):
        return card_data
    return None


def delete_card(card_id, base_dir=None):
    """Delete a card."""
    cards = get_cards(base_dir)
    new_cards = [c for c in cards if c.get("id") != card_id]
    if len(new_cards) == len(cards):
        return False
    if save_cards(new_cards, base_dir):
        return True
    return False


def get_valuations(base_dir=None):
    """Get all valuations."""
    valuations_path = get_valuations_path(base_dir)
    if not valuations_path.exists():
        return {}
    try:
        with open(valuations_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        print_log(f"[VaultAggregate] Failed to read valuations: {e}")
        return {}


def save_valuations(valuations, base_dir=None):
    """Save valuations."""
    valuations_path = get_valuations_path(base_dir)
    try:
        with open(valuations_path, "w") as f:
            json.dump(valuations, f, indent=2)
        return True
    except IOError as e:
        print_log(f"[VaultAggregate] Failed to save valuations: {e}")
        return False


def update_valuation(card_id, valuation, base_dir=None):
    """Update valuation for a card."""
    valuations = get_valuations(base_dir)
    valuations[card_id] = valuation
    if save_valuations(valuations, base_dir):
        return valuation
    return None


def get_card_valuation(card_id, base_dir=None):
    """Get valuation for a specific card."""
    valuations = get_valuations(base_dir)
    return valuations.get(card_id)


def get_summary(base_dir=None):
    """Get aggregate summary: total value, card counts, digital twin stats."""
    cards = get_cards(base_dir)
    valuations = get_valuations(base_dir)
    
    total_value = 0
    card_count = len(cards)
    twin_count = 0
    no_twin_count = 0
    type_map = {}
    source_map = {}
    collection_map = {}
    storage_map = {}
    
    for card in cards:
        # Compute value
        value = card.get("value", 0)
        if isinstance(value, str):
            value = float(value.replace(",", "").replace("$", "")) if value else 0
        total_value += value
        
        # Digital twin stats
        if card.get("hasDigitalTwin"):
            twin_count += 1
        else:
            no_twin_count += 1
        
        # Group by type
        card_type = card.get("type", "unknown")
        if card_type not in type_map:
            type_map[card_type] = {"type": card_type, "count": 0, "totalValue": 0}
        type_map[card_type]["count"] += 1
        type_map[card_type]["totalValue"] += value
        
        # Group by source
        source = card.get("source", "unknown")
        if source not in source_map:
            source_map[source] = {"source": source, "count": 0, "totalValue": 0}
        source_map[source]["count"] += 1
        source_map[source]["totalValue"] += value
        
        # Group by collection
        collection = card.get("collection", "uncategorized")
        if collection not in collection_map:
            collection_map[collection] = {"collection": collection, "count": 0, "totalValue": 0}
        collection_map[collection]["count"] += 1
        collection_map[collection]["totalValue"] += value
        
        # Group by storage
        storage = card.get("storageLocation", "unknown")
        if storage not in storage_map:
            storage_map[storage] = {"storage": storage, "count": 0, "totalValue": 0}
        storage_map[storage]["count"] += 1
        storage_map[storage]["totalValue"] += value
    
    return {
        "totalValue": total_value,
        "cardCount": card_count,
        "digitalTwinCount": twin_count,
        "noDigitalTwinCount": no_twin_count,
        "byType": list(type_map.values()),
        "bySource": list(source_map.values()),
        "byCollection": list(collection_map.values()),
        "byStorage": list(storage_map.values())
    }


def get_drilldown(group_type, base_dir=None):
    """Get drilldown rows for a grouping type.
    
    group_type: "byType", "bySource", "byCollection", "byStorage"
    """
    summary = get_summary(base_dir)
    return summary.get(group_type, [])
