#
# CinterCore.py
# Copyright 2025 CinterForge, Inc.
#
# Runs until user sleeps her
#

import os
import json
import re
import base64
import time
import urllib.parse
import urllib.request

from cf.ifserver.engine.process_launch import launch_process
import ssl
import asyncio
import socket
import subprocess
import sys
import threading
from pathlib import Path

# from pynput import keyboard

from datetime import datetime
from cf.io.CinterFileIO import handleUCI3DRequest
from cf.io.CinterFileIO import handleFileRequest
from cf.io.CinterFileIO import openFolder
from cf.io.CinterFileIO import handleUCIImageRequest
from cf.io.CinterFileIO import handleUCIImageRequestDemo
from cf.io.CinterFileIO import handleAIStepRequest
from cf.io.CinterFileIO import handleDLProgressRequest
from cf.io.CinterFileIO import handleGalleryRequest
from cf.io.CinterFileIO import initializePhotoshopPlugin
from cf.io.CinterFileIO import getDirectoryListing
from cf.io.CinterFileIO import initializeServer
from cf.io.CinterFileIO import cinterforgeDocumentsPath
from cf.io.CinterFileIO import cinterforgeInstallStorageRootPath
from cf.io.CinterFileIO import cinterforgeProgressPath
from cf.io.CinterLog import print_log

from cf.scheduling import api as jobs_api
from cf.io.CinterSession import CinterSession


# Task submission system - off for now
LONG_TASKS = {"image"}  # "title","chat","think","summarize","prompt" ...



# IFPlayer is hosted by the existing CinterForge HTTP listener. There is no
# separate IFPlayer process, listener, or fixed-port browser origin.
_IFPLAYER_LAUNCH_LOCK = threading.Lock()

# Creative Suite is a local-only companion UI used by Experience Forge.
_CREATIVE_SUITE_PROCESS_LOCK = threading.RLock()
_CREATIVE_SUITE_PROCESS = None
_CREATIVE_SUITE_PORT = 8090


def _ifplayer_embedded_viewer_url() -> str:
    """Use the existing application origin; never create another port."""
    return "/Code/IFPlayer/ifeditor.html"


def _ifplayer_start(mode: str) -> dict:
    """Stage a project in the already-running embedded IFPlayer host."""
    from cf.ifserver.engine import embedded_http

    alias = "dracula" if mode == "dracula" else "frobozz"
    result = embedded_http._select(alias)
    return {
        "ok": True,
        "active": True,
        "ready": True,
        "reused": not result["reload"],
        "mode": mode,
        "viewerUrl": _ifplayer_embedded_viewer_url(),
    }


def _ifplayer_legacy_inventory() -> dict:
    """Return the legacy /interactive-fiction/list shape from IFPlayer's Starter Pack.

    The native libfizmo inventory was removed on Windows, but Cinter's bootstrap still
    asks for this inventory before enabling its Interactive Fiction surface.  Keep the
    transport contract alive by enumerating the same packaged story payload that
    IFPlayer owns; execution itself remains IFPlayer, not the obsolete native VM.
    """
    starter_root = (
        Path(cinterforgeInstallStorageRootPath()).resolve()
        / "InteractiveFiction"
        / "Interactive Fiction Starter Pack"
    )
    stories_root = starter_root / "Stories"
    rows = []
    supported = {".zblorb", ".zlb", ".z1", ".z2", ".z3", ".z4", ".z5", ".z6", ".z7", ".z8"}

    if stories_root.is_dir():
        for path in sorted(stories_root.rglob("*")):
            if not path.is_file() or path.suffix.casefold() not in supported:
                continue
            rel = path.relative_to(stories_root)
            parent_parts = list(rel.parent.parts)
            title = path.stem.replace("_", " ").replace("-", " ")
            title = " ".join(word[:1].upper() + word[1:] for word in title.split())
            rows.append({
                "id": rel.as_posix(),
                "title": title,
                "category": parent_parts[0] if parent_parts else "Interactive Fiction",
                "subfolder": " / ".join(parent_parts[1:]) if len(parent_parts) > 1 else "",
                "format": path.suffix[1:].upper(),
                "has_autosave": False,
            })

    root_ready = stories_root.is_dir()
    success = root_ready and bool(rows)
    error = ""
    if not root_ready:
        error = f"Interactive Fiction packaged Stories root is missing: {stories_root}"
    elif not rows:
        error = f"Interactive Fiction packaged Stories root contains no supported stories: {stories_root}"
    print_log(f"[IFPlayer] legacy inventory bridge root={stories_root} stories={len(rows)} success={success}")
    return {
        "success": success,
        "root": str(stories_root) if root_ready else "",
        "stories": rows,
        "error": error,
    }

def _ifplayer_status() -> dict:
    """Report the actual embedded project, not an obsolete child process."""
    from cf.ifserver.engine import embedded_http

    with embedded_http._LOCK:
        host = embedded_http._ACTIVE
        active = host is not None
        alias = host.ifplayer_project_alias if active else ""
    status = {"ok": True, "active": active, "ready": active, "mode": alias}
    if active:
        status["viewerUrl"] = _ifplayer_embedded_viewer_url()
    return status


# ------------------------------------------------------------
# Minecraft helpers
# ------------------------------------------------------------
def _mc_load_name_cache(cache_path: str) -> dict:
    data = _mc_read_json_file(cache_path, {})
    if not isinstance(data, dict):
        data = {}
    if "profiles_by_uuid" not in data or not isinstance(data["profiles_by_uuid"], dict):
        data["profiles_by_uuid"] = {}
    if "profiles_by_name" not in data or not isinstance(data["profiles_by_name"], dict):
        data["profiles_by_name"] = {}
    if "lookup_failures_by_name" not in data or not isinstance(data["lookup_failures_by_name"], dict):
        data["lookup_failures_by_name"] = {}
    return data


def _mc_save_name_cache(cache_path: str, cache: dict):
    _mc_write_json_file(cache_path, cache)


def _mc_cache_profile_by_name(cache_path: str, profile: dict):
    cache = _mc_load_name_cache(cache_path)

    name_key = (profile.get("name", "") or "").strip().lower()
    uuid_key = profile.get("uuid", "") or ""

    if uuid_key:
        cache["profiles_by_uuid"][uuid_key] = profile
    if name_key:
        cache["profiles_by_name"][name_key] = profile
        cache["lookup_failures_by_name"].pop(name_key, None)

    _mc_save_name_cache(cache_path, cache)

def _mc_safe_name(name: str) -> str:
    if not name:
        return "Unknown"
    out = []
    for ch in name:
        if ch.isalnum() or ch in "._-":
            out.append(ch)
        else:
            out.append("_")
    s = "".join(out).strip("._ ")
    return s or "Unknown"


def _mc_ensure_parent_dir(path: str):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)


def _mc_read_json_file(path: str, default):
    try:
        if not path or not os.path.exists(path):
            return default
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _mc_write_json_file(path: str, data):
    _mc_ensure_parent_dir(path)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
    os.replace(tmp_path, path)


def _mc_uuid_nodash(uuid_str: str) -> str:
    return (uuid_str or "").replace("-", "").strip().lower()


def _mc_uuid_dashed(uuid_str: str) -> str:
    s = _mc_uuid_nodash(uuid_str)
    if len(s) != 32:
        return ""
    return f"{s[0:8]}-{s[8:12]}-{s[12:16]}-{s[16:20]}-{s[20:32]}"


def _mc_normalize_uuid(uuid_str: str) -> str:
    s = _mc_uuid_nodash(uuid_str)
    if len(s) != 32:
        return ""
    if not all(c in "0123456789abcdef" for c in s):
        return ""
    return s

def _mc_uuid_version(uuid_str: str) -> int:
    s = _mc_uuid_nodash(uuid_str)
    if len(s) != 32:
        return 0
    try:
        return int(s[12], 16)
    except Exception:
        return 0


def _mc_is_probably_online_java_uuid(uuid_str: str) -> bool:
    """
    Mojang account UUIDs are typically version 4.
    Offline / derived UUIDs are often version 3 or 5.
    """
    v = _mc_uuid_version(uuid_str)
    return v == 4


def _mc_log(msg: str):
    try:
        print_log(msg)
    except Exception:
        print(msg)

def _mc_extract_texture_hash_from_url(url: str) -> str:
    if not url:
        return ""
    tail = url.rstrip("/").split("/")[-1].strip().lower()
    if len(tail) >= 20 and all(c in "0123456789abcdef" for c in tail):
        return tail
    return ""


def _mc_load_user_data_cache(cache_path: str) -> dict:
    data = _mc_read_json_file(cache_path, {"profiles": {}})
    if not isinstance(data, dict):
        data = {"profiles": {}}
    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        data["profiles"] = {}
    return data


def _mc_save_user_data_cache(cache_path: str, cache_obj: dict):
    if "profiles" not in cache_obj or not isinstance(cache_obj["profiles"], dict):
        cache_obj["profiles"] = {}
    _mc_write_json_file(cache_path, cache_obj)

def _mc_http_get_json(url: str, timeout: int = 20):
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "CinterForge/1.0",
            "Accept": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw_bytes = resp.read()
            raw = raw_bytes.decode("utf-8", errors="replace")
            if not raw.strip():
                raise ValueError(f"Empty response body from {url}")
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        raise RuntimeError(f"HTTP {e.code} for {url}: {body[:400]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"URL error for {url}: {e}")


def _mc_http_download_file(url: str, output_path: str, timeout: int = 30) -> int:
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "CinterForge/1.0",
            "Accept": "*/*",
        },
    )
    _mc_ensure_parent_dir(output_path)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        data = resp.read()
    with open(output_path, "wb") as f:
        f.write(data)
    return len(data)


def _mc_decode_profile_textures(raw_profile: dict) -> dict:
    result = {
        "skin_url": "",
        "skin_hash": "",
        "model": "",
    }

    props = raw_profile.get("properties", [])
    if not isinstance(props, list):
        return result

    textures_value = ""
    for p in props:
        if not isinstance(p, dict):
            continue
        if p.get("name") == "textures" and isinstance(p.get("value"), str):
            textures_value = p["value"]
            break

    if not textures_value:
        return result

    decoded = base64.b64decode(textures_value).decode("utf-8", errors="replace")
    textures_json = json.loads(decoded)

    textures = textures_json.get("textures", {})
    if not isinstance(textures, dict):
        return result

    skin = textures.get("SKIN", {})
    if not isinstance(skin, dict):
        return result

    skin_url = skin.get("url", "") or ""
    model = ""
    metadata = skin.get("metadata", {})
    if isinstance(metadata, dict):
        model = metadata.get("model", "") or ""

    result["skin_url"] = skin_url
    result["skin_hash"] = _mc_extract_texture_hash_from_url(skin_url)
    result["model"] = model
    return result


def _mc_lookup_player_name(player_name: str, cache_path: str = "") -> dict:
    player_name = (player_name or "").strip()
    if not player_name:
        return {"ok": False, "error": "missing_player_name"}

    name_key = player_name.lower()

    cache = _mc_load_name_cache(cache_path) if cache_path else {
        "profiles_by_uuid": {},
        "profiles_by_name": {},
        "lookup_failures_by_name": {},
    }

    if name_key in cache["profiles_by_name"]:
        return {
            "ok": True,
            "cached": True,
            "profile": cache["profiles_by_name"][name_key],
        }

    if name_key in cache["lookup_failures_by_name"]:
        return {
            "ok": False,
            "cached": True,
            "error": cache["lookup_failures_by_name"][name_key].get("error", "cached_lookup_failure"),
        }

    try:
        profile = _mc_fetch_profile_from_mojang(player_name)
    except Exception as e:
        err = str(e)
        if cache_path:
            cache["lookup_failures_by_name"][name_key] = {
                "error": err,
                "checked_at": int(time.time()),
            }
            _mc_save_name_cache(cache_path, cache)
        return {"ok": False, "error": err}

    if cache_path:
        _mc_cache_profile_by_name(cache_path, profile)

    return {
        "ok": True,
        "cached": False,
        "profile": profile,
    }
def _mc_extract_names_from_log_text(text: str) -> list[str]:
    found = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        marker = " joined the game"
        pos = line.find(marker)
        if pos != -1:
            candidate = line[:pos]
            last_space = candidate.rfind(" ")
            if last_space != -1:
                candidate = candidate[last_space + 1:]
            candidate = candidate.strip("[]():,.- \t\r\n")
            if candidate and len(candidate) <= 32:
                found.add(candidate)

        marker2 = "UUID of player "
        pos2 = line.find(marker2)
        if pos2 != -1:
            start = pos2 + len(marker2)
            is_pos = line.find(" is ", start)
            if is_pos != -1:
                candidate = line[start:is_pos].strip()
                if candidate and len(candidate) <= 32:
                    found.add(candidate)

    return sorted(found)
def _mc_resolve_log_names(log_player_names: list[str], cache_path: str) -> dict:
    resolved = []
    failed = []

    for name in sorted(set(n for n in log_player_names if n)):
        result = _mc_lookup_player_name(name, cache_path=cache_path)
        if result.get("ok"):
            resolved.append(result["profile"])
        else:
            failed.append({
                "name": name,
                "error": result.get("error", "lookup_failed"),
                "cached": result.get("cached", False),
            })

    return {
        "ok": True,
        "resolved": resolved,
        "failed": failed,
    }
def _mc_resolve_names_from_logs_only(
    log_names: list[str],
    cache_path: str,
) -> dict:
    result = _mc_resolve_log_names(log_names, cache_path=cache_path)
    cache = _mc_load_name_cache(cache_path)

    return {
        "ok": True,
        "names_seen": len(set(log_names)),
        "resolved_count": len(result["resolved"]),
        "failed_count": len(result["failed"]),
        "resolved": result["resolved"],
        "failed": result["failed"],
        "cached_profile_count": len(cache["profiles_by_name"]),
    }
def _mc_fetch_profile_from_mojang(uuid_or_name: str) -> dict:
    """
    Accepts either UUID or player name.

    Returns:
      {
        "uuid": dashed_uuid,
        "uuid_nodash": nodash_uuid,
        "name": current_name,
        "skin_url": ...,
        "skin_hash": ...,
        "model": ...,
        "fetched_at": ...,
        "raw_profile": {...}
      }
    """
    token = (uuid_or_name or "").strip()
    if not token:
        raise ValueError("Missing uuid_or_name")

    nodash = _mc_uuid_nodash(token)

    # UUID path
    if len(nodash) == 32 and all(c in "0123456789abcdef" for c in nodash):
        version = _mc_uuid_version(nodash)

        if not _mc_is_probably_online_java_uuid(nodash):
            raise ValueError(
                f"UUID { _mc_uuid_dashed(nodash) } is version {version}, "
                f"not a live Mojang profile UUID"
            )

        profile_url = f"https://sessionserver.mojang.com/session/minecraft/profile/{nodash}"
        _mc_log(f"MCProfileLookup live uuid url={profile_url}")
        raw_profile = _mc_http_get_json(profile_url)
        current_uuid_nodash = raw_profile.get("id", nodash)
        current_name = raw_profile.get("name", "") or ""

    else:
        # Name -> UUID -> profile
        name_url = f"https://api.minecraftservices.com/minecraft/profile/lookup/name/{urllib.parse.quote(token)}"
        _mc_log(f"MCProfileLookup live name url={name_url}")
        name_lookup = _mc_http_get_json(name_url)

        current_uuid_nodash = name_lookup.get("id", "") or ""
        current_name = name_lookup.get("name", "") or token

        if not current_uuid_nodash:
            raise ValueError("Could not resolve player name to UUID")

        profile_url = f"https://sessionserver.mojang.com/session/minecraft/profile/{current_uuid_nodash}"
        _mc_log(f"MCProfileLookup live profile url={profile_url}")
        raw_profile = _mc_http_get_json(profile_url)

    tex = _mc_decode_profile_textures(raw_profile)
    dashed = _mc_uuid_dashed(current_uuid_nodash)

    return {
        "uuid": dashed,
        "uuid_nodash": current_uuid_nodash.lower(),
        "name": raw_profile.get("name", current_name) or current_name,
        "skin_url": tex["skin_url"],
        "skin_hash": tex["skin_hash"],
        "model": tex["model"],
        "fetched_at": int(time.time()),
        "raw_profile": raw_profile,
    }


def _mc_cache_profile(cache_path: str, profile: dict):
    cache = _mc_load_user_data_cache(cache_path)
    profiles = cache["profiles"]

    key = profile.get("uuid", "") or _mc_uuid_dashed(profile.get("uuid_nodash", ""))
    if not key:
        return

    profiles[key] = profile
    _mc_save_user_data_cache(cache_path, cache)


def _mc_profile_lookup(uuid: str = "", player_name: str = "", cache_path: str = "") -> dict:
    key = uuid or player_name
    if not key:
        return {"ok": False, "error": "Missing uuid or player_name"}

    cache = _mc_load_user_data_cache(cache_path) if cache_path else {"profiles": {}, "failures": {}}
    if "profiles" not in cache or not isinstance(cache["profiles"], dict):
        cache["profiles"] = {}
    if "failures" not in cache or not isinstance(cache["failures"], dict):
        cache["failures"] = {}

    profiles = cache["profiles"]
    failures = cache["failures"]

    # Cache hit by uuid
    if uuid:
        dashed = _mc_uuid_dashed(uuid)
        if dashed and dashed in profiles:
            return {"ok": True, "cached": True, "profile": profiles[dashed]}
        if dashed and dashed in failures:
            return {"ok": False, "cached": True, "error": failures[dashed]}

    # Cache hit by name
    if player_name:
        lowered = player_name.lower()
        for _, p in profiles.items():
            if isinstance(p, dict) and (p.get("name", "").lower() == lowered):
                return {"ok": True, "cached": True, "profile": p}

    try:
        profile = _mc_fetch_profile_from_mojang(key)
    except Exception as e:
        err = str(e)

        # cache failures by uuid when possible
        if cache_path:
            if uuid:
                dashed = _mc_uuid_dashed(uuid)
                if dashed:
                    failures[dashed] = err
            _mc_save_user_data_cache(cache_path, cache)

        return {"ok": False, "error": err}

    if cache_path:
        _mc_cache_profile(cache_path, profile)

    return {"ok": True, "cached": False, "profile": profile}


def _mc_download_skin(
    url: str = "",
    output_path: str = "",
    player_name: str = "",
    texture_name: str = "",
) -> dict:
    if not url:
        return {"ok": False, "error": "Missing url"}

    if not output_path:
        safe_player = _mc_safe_name(player_name or "Unknown")
        tex = texture_name or _mc_extract_texture_hash_from_url(url)
        if tex:
            file_name = f"{tex}.png"
        else:
            file_name = f"{safe_player}_{time.strftime('%Y%m%d_%H%M%S')}.png"
        output_path = os.path.join(safe_player, file_name)

    _mc_ensure_parent_dir(output_path)
    num_bytes = _mc_http_download_file(url, output_path)

    return {
        "ok": True,
        "url": url,
        "output_path": output_path,
        "bytes": num_bytes,
    }


def _mc_download_profile_skin(
    uuid: str = "",
    player_name: str = "",
    skins_root: str = "",
    cache_path: str = "",
) -> dict:
    lookup = _mc_profile_lookup(uuid=uuid, player_name=player_name, cache_path=cache_path)
    if not lookup.get("ok"):
        return lookup

    profile = lookup.get("profile", {})
    name = profile.get("name", "") or player_name or "Unknown"
    safe_name = _mc_safe_name(name)
    skin_url = profile.get("skin_url", "") or ""
    texture_name = profile.get("skin_hash", "") or ""

    if not skin_url:
        return {"ok": False, "error": "Profile has no skin_url", "profile": profile}

    if texture_name:
        file_name = f"{texture_name}.png"
    else:
        file_name = f"{safe_name}_{time.strftime('%Y%m%d_%H%M%S')}.png"

    output_path = os.path.join(skins_root, safe_name, file_name)
    dl = _mc_download_skin(
        url=skin_url,
        output_path=output_path,
        player_name=name,
        texture_name=texture_name,
    )

    if not dl.get("ok"):
        return dl

    return {
        "ok": True,
        "cached": lookup.get("cached", False),
        "profile": profile,
        "output_path": output_path,
    }


def _mc_default_craftmaster_root() -> str:
    return os.path.join(cinterforgeDocumentsPath(), "Data", "CraftMaster")


def _mc_default_skins_root() -> str:
    return os.path.join(_mc_default_craftmaster_root(), "Skins")


def _mc_default_players_json() -> str:
    return os.path.join(_mc_default_craftmaster_root(), "Players.json")


def _mc_default_user_data_json() -> str:
    return os.path.join(_mc_default_skins_root(), "UserData.json")


def _mc_build_skin_library(
    players_json_path: str = "",
    skins_root: str = "",
    cache_path: str = "",
    local_user_name: str = "FalcoWhitewolf",
) -> dict:
    players_json_path = players_json_path or _mc_default_players_json()
    skins_root = skins_root or _mc_default_skins_root()
    cache_path = cache_path or _mc_default_user_data_json()

    data = _mc_read_json_file(players_json_path, {})
    if not isinstance(data, dict):
        return {"ok": False, "error": "Invalid Players.json"}

    players = data.get("players", [])
    if not isinstance(players, list):
        players = []

    os.makedirs(skins_root, exist_ok=True)

    resolved = 0
    downloaded = 0
    failed = []
    output_profiles = []

    for p in players:
        if not isinstance(p, dict):
            continue

        uuid = p.get("uuid", "") or ""
        names = p.get("names", []) or []
        player_name = names[0] if isinstance(names, list) and names else ""

        if not uuid and not player_name:
            continue

        lookup = _mc_profile_lookup(uuid=uuid, player_name=player_name, cache_path=cache_path)
        if not lookup.get("ok"):
            failed.append({
                "uuid": uuid,
                "player_name": player_name,
                "error": lookup.get("error", "lookup_failed"),
            })
            continue

        profile = lookup.get("profile", {})
        resolved += 1
        output_profiles.append(profile)

        download_result = _mc_download_profile_skin(
            uuid=profile.get("uuid", "") or uuid,
            player_name=profile.get("name", "") or player_name,
            skins_root=skins_root,
            cache_path=cache_path,
        )

        if download_result.get("ok"):
            downloaded += 1
        else:
            failed.append({
                "uuid": profile.get("uuid", "") or uuid,
                "player_name": profile.get("name", "") or player_name,
                "error": download_result.get("error", "download_failed"),
            })

    result = {
        "ok": True,
        "players_json_path": players_json_path,
        "skins_root": skins_root,
        "cache_path": cache_path,
        "profiles_resolved": resolved,
        "skins_downloaded": downloaded,
        "failed": failed,
        "profiles": output_profiles,
    }

    library_path = os.path.join(skins_root, "SkinLibrary.json")
    _mc_write_json_file(library_path, result)
    result["library_path"] = library_path
    return result


# ------------------------------------------------------------
# Main dispatching
# ------------------------------------------------------------

async def HandleCinterCommand(cinter):
    ctx = None
    if hasattr(cinter, "discord_context"):
        ctx = cinter.discord_context

    machine_name = cinter.machineName
    if ctx is not None:
        user_name = ctx.author.display_name
    else:
        user_name = machine_name

    if "?" in cinter.commandString and ".pff" not in cinter.commandString:
        questionIndex = cinter.commandString.index("?")
    else:
        await handleFileRequest(cinter)
        return True

    command = cinter.commandString[0:questionIndex]
    if command.startswith("/"):
        command = command[1:]

    commandContainsMachineName = machine_name in cinter.commandString
    should_respond = commandContainsMachineName
    if should_respond is False and hasattr(cinter, "discord_command") and cinter.discord_command is True:
        return False

    try:
        # Initialize server - request for app_mode.json
        if "app_mode.json" in command:
            await initializeServer(cinter)
            return True
        elif command == "ps_plugin":
            initializePhotoshopPlugin(cinter)
            return True

        # Text Gen
        elif command == "summarize":
            from cf.ai.CinterSpeak import handleSummarizeCommand

            await handleSummarizeCommand(cinter, user_name)
            return True
        elif command == "chat":
            from cf.ai.CinterSpeak import handleTextChatCommand

            await handleTextChatCommand(cinter, user_name)
            return True
        elif command == "think":
            from cf.ai.CinterSpeak import handleTextThinkCommand

            await handleTextThinkCommand(cinter, user_name)
            return True
        elif command == "title":
            from cf.ai.CinterSpeak import handleTitleCommand

            await handleTitleCommand(cinter, user_name)
            return True
        elif command == "prompt":
            from cf.ai.CinterSpeak import generate_prompts

            cinter.steam_id = await generate_prompts(cinter)
            return True

        # Discord
        elif command == "discord_disconnect":
            from cf.io.CinterDiscord import disconnect_from_discord

            await disconnect_from_discord(cinter, user_name)
            return True
        elif command == "discord_connect":
            from cf.io.CinterDiscord import connect_to_discord

            connect_to_discord(cinter, user_name)
            return True
        elif command == "discord_status":
            from cf.io.CinterDiscord import discord_status

            await discord_status(cinter, user_name)
            return True

        # Image Gen
        elif command == "image":
            from cf.ai.CinterDraw import handleImageWebCommand

            await handleImageWebCommand(cinter, user_name)
            return True
        elif command == "aistep":
            handleAIStepRequest(cinter)
            return True
        elif command == "ai":
            from cf.ai.CinterDraw import handleAIImageRequest

            handleAIImageRequest(cinter)
            return True
        elif command == "dlprogress":
            handleDLProgressRequest(cinter)
            return True
        elif command == "cancel":
            from cf.ai.CinterDraw import handleCancelRequest

            handleCancelRequest(cinter)
            return True

        # Card Templates
        elif command == "psd_json":
            from cf.imaging.cinter_psd import psd_to_json_command

            psd_to_json_command(cinter)
            return True

        # Gallery and File I/O
        elif command == "gallery":
            handleGalleryRequest(cinter)
            return True
        elif command == "dir":
            getDirectoryListing(cinter)
            return True
        elif command == "of":
            await openFolder(cinter)
            return True
        elif command == "c":
            handleUCIImageRequest(cinter)
            return True
        elif command == "g":
            handleUCI3DRequest(cinter)
            return True
        elif command == "d":
            handleUCIImageRequestDemo(cinter)
            return True
        elif command in {"user", "data", "automation"}:
            await handleFileRequest(cinter)
            return True
        else:
            cinter.commandString = command
            await handleFileRequest(cinter)
            return True

    except Exception as e:
        print_log(f"[CinterDispatcher] {command}: {e!r}")
        raise
    return False


def BridgePoll(command_string: str) -> str:
    """
    Bridge entrypoint called from C++.
    Uses the same dispatcher (HandleCinterCommand) as HTTP, but runs in non-blocking poll mode.
    Returns a JSON string: {"ok":true, ...}
    """
    cinter = CinterSession(HandleCinterCommand)

    cinter.commandString = command_string or ""
    cinter.httpRequest = None
    cinter.bridge_poll = True
    cinter.bridge = {"ok": True}

    async def _run():
        await HandleCinterCommand(cinter)
        return cinter.bridge

    try:
        result = asyncio.run(_run())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(_run())
        finally:
            loop.close()

    return json.dumps(result)


class _BridgeWFile:
    def __init__(self, parent):
        self._p = parent

    def write(self, b):
        if b is None:
            return
        if isinstance(b, str):
            b = b.encode("utf-8", errors="replace")
        self._p._body.extend(b)


class BridgeHttpRequest:
    def __init__(self):
        self.status = 200
        self.headers = {}
        self._body = bytearray()
        self.wfile = _BridgeWFile(self)

    def send_response(self, code):
        self.status = int(code)

    def send_header(self, k, v):
        self.headers[str(k).lower()] = str(v)

    def end_headers(self):
        pass

    def to_bridge_result(self):
        ctype = self.headers.get("content-type", "application/octet-stream")
        body_bytes = bytes(self._body)

        if ctype.startswith("text/") or "json" in ctype:
            try:
                text = body_bytes.decode("utf-8", errors="replace")
            except Exception:
                text = ""
            return {
                "ok": self.status < 400,
                "mime": ctype,
                "text": text,
                "status": self.status,
            }

        b64 = base64.b64encode(body_bytes).decode("ascii")
        return {
            "ok": self.status < 400,
            "mime": ctype,
            "b64": b64,
            "status": self.status,
        }


def _parse_command_name(command_string: str) -> str:
    """
    Returns command name before '?' and strips leading '/'.
    Example: '/title?x=1' -> 'title'
    """
    s = (command_string or "").strip()
    if not s:
        return ""
    if "?" in s and ".pff" not in s:
        cmd = s.split("?", 1)[0]
    else:
        cmd = s
    if cmd.startswith("/"):
        cmd = cmd[1:]
    return cmd


def _parse_query_params(command_string: str) -> dict:
    """
    Basic query parsing for commands like:
      job_get?job_id=abc
    """
    s = command_string or ""
    if "?" not in s:
        return {}

    qs = s.split("?", 1)[1]
    out = {}
    for part in qs.split("&"):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
        else:
            k, v = part, ""
        out[urllib.parse.unquote_plus(k)] = urllib.parse.unquote_plus(v)
    return out


def _job_root_debug():
    from cf.scheduling import api as jobs_api
    return json.dumps({"ok": True, "job_root": str(jobs_api._root())})


def _clear_progress_images_for_new_image_job(reason: str = "image-job") -> int:
    """Clear fixed progress image names before queuing a new image job.

    Desktop/native cinter.command returns quickly and the UI immediately polls
    Progress/Images/step_0000.jpg and current_image.  Those names must not be
    left over from a prior depth/upscale/SD run.
    """
    removed = 0
    try:
        import shutil
        from cf.io.CinterFileIO import cinterforgeProgressImagesPath
        root = cinterforgeProgressImagesPath()
        os.makedirs(root, exist_ok=True)
        for name in os.listdir(root):
            path = os.path.join(root, name)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                removed += 1
            except FileNotFoundError:
                pass
            except Exception as exc:
                print_log(f"[progress-cleanup] failed removing {path}: {exc!r}")
        print_log(f"[progress-cleanup] cleared Progress/Images before {reason}: removed={removed}")
    except Exception as exc:
        print_log(f"[progress-cleanup] failed before {reason}: {exc!r}")
    return removed


def _image_payload_from_command_string(command_string: str) -> dict:
    text = str(command_string or "").strip()
    if text.startswith("/image?"):
        raw = text[len("/image?"):]
    elif text.startswith("image?"):
        raw = text[len("image?"):]
    else:
        return {}
    try:
        return json.loads(urllib.parse.unquote_plus(raw))
    except Exception:
        return {}


def _mark_active_progress_token_for_image_job(command_string: str, form: dict | None = None) -> str:
    token = ""
    try:
        data = _image_payload_from_command_string(command_string)
        token = str((form or {}).get("progress_run_token") or data.get("progress_run_token") or data.get("image_job_token") or "").strip()
        if token:
            from cf.io.CinterFileIO import cinterforgeProgressImagesPath
            root = cinterforgeProgressImagesPath()
            os.makedirs(root, exist_ok=True)
            token_path = os.path.join(root, "active_image_job.token")
            tmp_path = token_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(token)
            os.replace(tmp_path, token_path)
            print_log(f"[progress-cleanup] active image token set: {token}")
    except Exception as exc:
        print_log(f"[progress-cleanup] failed setting active image token: {exc!r}")
    return token


def _creative_suite_status() -> dict:
    from cf.io.CreativeSuiteRoutes import status
    return status()


def _creative_suite_start() -> dict:
    """Creative Suite is served by Cinter's existing HTTP listener."""
    from cf.io.CreativeSuiteRoutes import load_suite, status
    load_suite()
    return status()


def HandleCinterCommandFromCpp(command_string: str, form_json: str = "") -> str:
    import json
    import asyncio

    from cf.scheduling import api as jobs_api

    cmd = _parse_command_name(command_string)
    params = _parse_query_params(command_string)

    # ------------------------------------------------------------
    # Creative Suite / Experience Forge bridge
    # ------------------------------------------------------------
    if cmd == "creative-suite/start":
        try:
            return json.dumps(_creative_suite_start())
        except Exception as exc:
            print_log(f"[CreativeSuite] launch failed: {exc!r}")
            return json.dumps({"ok": False, "ready": False, "error": str(exc)})

    if cmd == "creative-suite/status":
        return json.dumps(_creative_suite_status())

    # ------------------------------------------------------------
    # IFPlayer developer/runtime bridge
    # ------------------------------------------------------------
    # This is intentionally separate from the older libfizmo
    # /interactive-fiction/* transport implemented by the native host. IFPlayer
    # is the newer multi-agent world/editor runtime and owns its own processes,
    # control ports, presentation, and shutdown lifecycle.
    if cmd == "ifplayer/start":
        mode = str(params.get("mode") or "all").strip().casefold()
        if mode not in {"all", "frobozz", "dracula"}:
            return json.dumps({"ok": False, "error": f"Unsupported IFPlayer launch mode: {mode}"})
        try:
            # Serialize project staging on the single embedded host.
            with _IFPLAYER_LAUNCH_LOCK:
                return json.dumps(_ifplayer_start(mode))
        except Exception as exc:
            print_log(f"[IFPlayer] launch failed: {exc!r}")
            return json.dumps({"ok": False, "active": False, "mode": "all", "error": str(exc)})

    if cmd == "ifplayer/status":
        try:
            return json.dumps(_ifplayer_status())
        except Exception as exc:
            return json.dumps({"ok": False, "active": False, "mode": "all", "error": str(exc)})

    # Cinter's older bootstrap still calls /interactive-fiction/list even though
    # Windows no longer embeds libfizmo.  Preserve that inventory contract, but
    # source it from IFPlayer's packaged Starter Pack.  Runtime execution remains
    # under the ifplayer/* bridge above.
    if cmd == "interactive-fiction/list":
        try:
            return json.dumps(_ifplayer_legacy_inventory())
        except Exception as exc:
            print_log(f"[IFPlayer] legacy inventory bridge failed: {exc!r}")
            return json.dumps({"success": False, "root": "", "stories": [], "error": str(exc)})

    if cmd == "interactive-fiction/status":
        try:
            status = _ifplayer_status()
            return json.dumps({
                "success": True,
                "running": bool(status.get("active")),
                "active": bool(status.get("active")),
                "ready": bool(status.get("ready")),
                "viewerUrl": status.get("viewerUrl", ""),
            })
        except Exception as exc:
            return json.dumps({"success": False, "running": False, "error": str(exc)})

    # ------------------------------------------------------------
    # Minecraft profile / skin utilities
    # ------------------------------------------------------------
    if cmd == "user":
        op = params.get("op", "")
        
        if op == "mc_lookup_player_name":
            player_name = params.get("player_name", "")
            cache_path = params.get("cache_path", "")
            try:
                return json.dumps(_mc_lookup_player_name(
                    player_name=player_name,
                    cache_path=cache_path,
                ))
            except Exception as e:
                return json.dumps({"ok": False, "error": str(e)})

        if op == "mc_profile_lookup":
            uuid = params.get("uuid", "")
            player_name = params.get("player_name", "")
            cache_path = params.get("cache_path", "")
            try:
                result = _mc_profile_lookup(
                    uuid=uuid,
                    player_name=player_name,
                    cache_path=cache_path,
                )
                _mc_log(
                    f"MCProfileLookup py uuid={uuid} player_name={player_name} "
                    f"cache={cache_path} ok={result.get('ok')} cached={result.get('cached', False)} "
                    f"error={result.get('error', '')}"
                )
                return json.dumps(result)
            except Exception as e:
                _mc_log(f"MCProfileLookup py exception uuid={uuid} player_name={player_name} error={e}")
                return json.dumps({"ok": False, "error": str(e)})

        if op == "mc_download_skin":
            url = params.get("url", "")
            output_path = params.get("output_path", "")
            player_name = params.get("player_name", "")
            texture_name = params.get("texture_name", "")
            try:
                return json.dumps(
                    _mc_download_skin(
                        url=url,
                        output_path=output_path,
                        player_name=player_name,
                        texture_name=texture_name,
                    )
                )
            except Exception as e:
                return json.dumps({"ok": False, "error": str(e)})

        if op == "mc_download_profile_skin":
            uuid = params.get("uuid", "")
            player_name = params.get("player_name", "")
            skins_root = params.get("skins_root", "")
            cache_path = params.get("cache_path", "")
            try:
                return json.dumps(
                    _mc_download_profile_skin(
                        uuid=uuid,
                        player_name=player_name,
                        skins_root=skins_root,
                        cache_path=cache_path,
                    )
                )
            except Exception as e:
                return json.dumps({"ok": False, "error": str(e)})

        if op == "mc_build_player_skin_library":
            players_json_path = params.get("players_json_path", "")
            skins_root = params.get("skins_root", "")
            cache_path = params.get("cache_path", "")
            local_user_name = params.get("local_user_name", "FalcoWhitewolf")
            try:
                return json.dumps(
                    _mc_build_skin_library(
                        players_json_path=players_json_path,
                        skins_root=skins_root,
                        cache_path=cache_path,
                        local_user_name=local_user_name,
                    )
                )
            except Exception as e:
                return json.dumps({"ok": False, "error": str(e)})

    # ------------------------------------------------------------
    # Job control commands (polled from C++)
    # ------------------------------------------------------------
    if cmd == "job_root":
        return _job_root_debug()

    if cmd == "job_get":
        job_id = params.get("job_id", "")
        return json.dumps(jobs_api.get(job_id))

    if cmd == "job_cancel":
        job_id = params.get("job_id", "")
        return json.dumps(jobs_api.cancel(job_id))

    # ------------------------------------------------------------
    # Submit long-running tasks immediately
    # ------------------------------------------------------------
    form = {}
    if form_json:
        try:
            form = json.loads(form_json)
        except Exception:
            form = {}

    if cmd in LONG_TASKS:
        if cmd == "image":
            _clear_progress_images_for_new_image_job("native image submit")
            _mark_active_progress_token_for_image_job(command_string or "", form)
        payload = {
            "commandString": command_string or "",
            "form": form,
            "machineName": "",
        }
        return json.dumps(jobs_api.submit(task=cmd, payload=payload))

    # ------------------------------------------------------------
    # Otherwise: run existing dispatch path
    # ------------------------------------------------------------
    cinter = CinterSession(HandleCinterCommand)
    cinter.commandString = command_string or ""

    bridge_http = BridgeHttpRequest()
    cinter.httpRequest = bridge_http
    cinter.machineName = ""
    cinter.form = form

    async def _run():
        await HandleCinterCommand(cinter)
        return True

    try:
        asyncio.run(_run())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(_run())
        finally:
            loop.close()

    return json.dumps(bridge_http.to_bridge_result())