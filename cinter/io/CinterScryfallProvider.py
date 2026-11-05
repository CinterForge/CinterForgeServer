"""Scryfall metadata provider for virtual card enrichment.

This provider is intentionally separate from registry generation. Local
registry metadata remains the primary source; Scryfall is consulted only when
an import needs additional virtual-card fields.
"""

import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import quote

import requests

from cinter.io.CinterLog import print_log


SCRYFALL_API_BASE = "https://api.scryfall.com"
SCRYFALL_USER_AGENT = "CinterForge/virtual-card-metadata (Scryfall provider)"
SCRYFALL_MIN_INTERVAL_SECONDS = 0.12
_request_lock = threading.Lock()
_last_request_at = 0.0


def _cache_path(base_dir=None):
    if base_dir is None:
        from cinter.io.CinterFileIO import cinterforgeDocumentsPath
        base_dir = Path(cinterforgeDocumentsPath()) / "MetadataProviders" / "Scryfall"
    path = Path(base_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path / "card-cache.json"


def _load_cache(base_dir=None):
    path = _cache_path(base_dir)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save_cache(cache, base_dir=None):
    path = _cache_path(base_dir)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(cache, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def _request_card(set_code, collector_number, session=None):
    global _last_request_at
    set_code = quote(str(set_code or "").strip().lower(), safe="")
    collector_number = quote(str(collector_number or "").strip(), safe="")
    if not set_code or not collector_number:
        return {"ok": False, "error": "set_code and collector_number are required"}
    url = SCRYFALL_API_BASE + "/cards/" + set_code + "/" + collector_number
    with _request_lock:
        delay = SCRYFALL_MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request_at)
        if delay > 0:
            time.sleep(delay)
        try:
            response = (session or requests).get(
                url,
                headers={
                    "User-Agent": SCRYFALL_USER_AGENT,
                    "Accept": "application/json;q=0.9,*/*;q=0.8",
                },
                timeout=20,
            )
            _last_request_at = time.monotonic()
        except requests.RequestException as error:
            return {"ok": False, "retryable": True, "error": str(error), "url": url}
    if response.status_code != 200:
        return {
            "ok": False,
            "retryable": response.status_code in (408, 429, 500, 502, 503, 504),
            "status": response.status_code,
            "error": "Scryfall returned HTTP " + str(response.status_code),
            "url": url,
        }
    try:
        record = response.json()
    except ValueError as error:
        return {"ok": False, "error": "Scryfall returned invalid JSON: " + str(error), "url": url}
    return {"ok": True, "record": record, "url": url}


def normalize_card_record(record, requested=None):
    """Return Brewery-friendly data while retaining the complete source record."""
    record = record if isinstance(record, dict) else {}
    requested = requested if isinstance(requested, dict) else {}
    metadata = dict(record)
    metadata["provider"] = "scryfall"
    metadata["provider_retrieved_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return {
        "ok": bool(record),
        "provider": "scryfall",
        "identity": {
            "name": record.get("name") or requested.get("name") or "",
            "set_code": record.get("set") or requested.get("set_code") or "",
            "collector_number": record.get("collector_number") or requested.get("collector_number") or "",
            "language": record.get("lang") or requested.get("language") or "",
        },
        "gameplay": {
            key: record.get(key)
            for key in (
                "type_line", "oracle_text", "mana_cost", "cmc", "colors",
                "color_identity", "keywords", "legalities", "power",
                "toughness", "produced_mana", "card_faces", "layout", "rarity",
            )
            if key in record
        },
        "visual": {
            "image_large": record.get("image_uris", {}).get("large") if isinstance(record.get("image_uris"), dict) else record.get("image_large"),
            "image_normal": record.get("image_uris", {}).get("normal") if isinstance(record.get("image_uris"), dict) else record.get("image_normal"),
            "image_art_crop": record.get("image_uris", {}).get("art_crop") if isinstance(record.get("image_uris"), dict) else record.get("image_art_crop"),
        },
        "source_metadata": metadata,
    }


def enrich_card(set_code, collector_number, requested=None, base_dir=None):
    """Get one Scryfall card, using the local provider cache first."""
    cache_key = str(set_code or "").strip().lower() + ":" + str(collector_number or "").strip().lower()
    cache = _load_cache(base_dir)
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and isinstance(cached.get("record"), dict):
        result = normalize_card_record(cached["record"], requested)
        result["cache"] = "hit"
        return result
    result = _request_card(set_code, collector_number)
    if not result.get("ok"):
        return result
    cache[cache_key] = {"record": result["record"], "retrieved_at": time.time()}
    try:
        _save_cache(cache, base_dir)
    except OSError as error:
        print_log("[ScryfallProvider] cache save failed: " + str(error))
    normalized = normalize_card_record(result["record"], requested)
    normalized["cache"] = "miss"
    return normalized


def enrich_cards(cards, base_dir=None):
    """Enrich unique set/collector requests without duplicate API calls."""
    results = []
    for request in cards if isinstance(cards, list) else []:
        if not isinstance(request, dict):
            continue
        result = enrich_card(request.get("set_code"), request.get("collector_number"), request, base_dir)
        result["request"] = request
        results.append(result)
    return results
