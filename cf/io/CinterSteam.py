import argparse
import json
import os
import pathlib
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from sys import platform

import requests


STEAM_API_KEY = os.environ.get("STEAM_API_KEY")
STEAM_ID_64 = "76561198000000000"

STEAM_PUBLIC_API_BASE = "https://api.steampowered.com"
STEAM_PARTNER_API_BASE = "https://partner.steam-api.com"
DEFAULT_APPID = "4032160"


def print_log(message):
    try:
        from cf.io.CinterLog import print_log as real_print_log
        real_print_log(message)
    except Exception:
        print(message)


def get_steam_id_from_config_mac():
    import re

    try:
        steam_path_candidates = [
            pathlib.Path.home().joinpath("Library", "Application Support", "Steam"),
            pathlib.Path("/Applications/Steam.app/Contents/MacOS/Steam"),
        ]

        steam_path = None
        for path in steam_path_candidates:
            if path.exists():
                steam_path = path
                break

        if not steam_path:
            print_log("Steam installation path not found.")
            return "Steam installation path not found."

        steam_config = steam_path.joinpath("config", "config.vdf")

        if not steam_config.exists():
            print_log(f"Steam config file not found at: {steam_config}")
            return f"Steam config file not found at: {steam_config}"

        with open(steam_config, encoding="utf8", errors="ignore") as fp:
            config_content = fp.read()

        match = re.search(
            r'"Accounts"\s*\{\s*[^}]*?"SteamID"\s*?"(\d+)"',
            config_content,
            re.DOTALL,
        )

        if match:
            return match.group(1)

        print_log("SteamID not found in the config file.")
        return "SteamID not found in the config file."

    except Exception as e:
        print_log(f"An error occurred: {e}")
        return f"An error occurred: {e}"


async def geSteamUserInfo(steamID64):
    url = (
        "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"
        f"?key={STEAM_API_KEY}&steamids={steamID64}"
    )

    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()

        if (
            data
            and "response" in data
            and "players" in data["response"]
            and data["response"]["players"]
        ):
            player_info = data["response"]["players"][0]
            print_log(f"Steam ID: {player_info.get('steamid')}")
            print_log(f"Persona Name: {player_info.get('personaname')}")
            print_log(f"Profile URL: {player_info.get('profileurl')}")
            return player_info

        print_log("Player information not found.")
        return None

    except requests.exceptions.RequestException as e:
        print_log(f"Error making API request: {e}")
    except ValueError as e:
        print_log(f"Error parsing JSON response: {e}")

    return None


def base26_to_base10(base26_str):
    decimal_num = 0
    power = 0

    for char in reversed(base26_str):
        value = ord(char) - ord("A")
        decimal_num += value * (26 ** power)
        power += 1

    return decimal_num


def base10_to_base26(decimal_num):
    if decimal_num == 0:
        return "A"

    result = []

    while decimal_num > 0:
        remainder = decimal_num % 26
        result.append(chr(ord("A") + remainder))
        decimal_num //= 26

    return "".join(result[::-1])


def base36_to_base10(base26_str):
    decimal_num = 0
    power = 0

    for char in reversed(base26_str):
        value = ord(char) - ord("<")
        if value < 0:
            value = ord(char) - ord("2") + 31

        decimal_num += value * (39 ** power)
        power += 1

    return decimal_num


def base10_to_base36(decimal_num):
    if decimal_num == 0:
        return "A"

    result = []

    while decimal_num > 0:
        remainder = decimal_num % 39

        if remainder < 31:
            result.append(chr(ord("<") + remainder))
        else:
            result.append(chr(ord("2") + remainder - 31))

        decimal_num //= 39

    return "".join(result[::-1])


ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BASE = len(ALPHABET)


def encode_steam_id_6(num: int) -> str:
    if num < 0:
        raise ValueError("Number must be non-negative")

    chars = []

    for _ in range(6):
        chars.append(ALPHABET[num % BASE])
        num //= BASE

    if num != 0:
        raise ValueError("Number too large for 6 characters")

    return "".join(reversed(chars))


def decode_steam_id_6(s: str) -> int:
    if len(s) != 6:
        raise ValueError("Must be exactly 6 characters")

    num = 0

    for char in s:
        num = num * BASE + ALPHABET.index(char)

    return num


async def steam_id_command(cinter):
    print_log("steam_id_command")

    name, id64, id32, idhash = get_current_steam_id()

    if hasattr(cinter, "discord_context"):
        await cinter.discord_context.send(f"{cinter.machineName}: " + name)

    if hasattr(cinter, "httpRequest"):
        cinter.httpRequest.send_response(200)
        cinter.httpRequest.send_header("Content-type", "text/plain")
        cinter.httpRequest.end_headers()
        cinter.httpRequest.wfile.write(bytes(name, "utf-8"))

    return name


def steam_registry():
    import winreg

    try:
        key_path = r"Software\Valve\Steam\ActiveProcess"

        def try_open(root, wow_flag):
            try:
                access = winreg.KEY_READ | wow_flag
                return winreg.OpenKey(root, key_path, 0, access)
            except FileNotFoundError:
                return None

        key = (
            try_open(winreg.HKEY_CURRENT_USER, winreg.KEY_WOW64_64KEY)
            or try_open(winreg.HKEY_CURRENT_USER, winreg.KEY_WOW64_32KEY)
            or try_open(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY)
            or try_open(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)
        )

        if not key:
            print_log("Steam registry key not found in HKCU/HKLM (32/64). Is Steam running?")
            return "Steam User Not Found"

        try:
            active_user_id, reg_type = winreg.QueryValueEx(key, "ActiveUser")
        finally:
            winreg.CloseKey(key)

        steamid64_base = 76561197960265728
        steam_id_64 = steamid64_base + int(active_user_id)

        print_log(f"ActiveUser (AccountID): {active_user_id}")
        print_log(f"Steam ID (64-bit): {steam_id_64}")

        return str(steam_id_64)

    except Exception as e:
        print_log(f"An error occurred: {e}")
        return "Steam User Not Found"


def get_active_steam_id_from_loginusers():
    """Return the SteamID64 marked MostRecent in Steam loginusers.vdf.

    On macOS config.vdf can contain multiple account records and the previous
    implementation returned the first SteamID it encountered.  That made every
    local Steam account inherit the same six-character publisher id.  The
    loginusers MostRecent record is the account Steam currently considers
    active and is also the source used to resolve the matching PersonaName.
    """
    for path in _steam_loginusers_paths():
        try:
            if not path.exists():
                continue
            users = _parse_steam_loginusers_vdf(
                path.read_text(encoding="utf-8", errors="ignore")
            )
            recent = [
                steam_id
                for steam_id, data in users.items()
                if str(data.get("MostRecent") or "").strip() == "1"
            ]
            if len(recent) == 1:
                print_log(f"Steam active SteamID64 from loginusers.vdf: {recent[0]}")
                return recent[0]
            if len(recent) > 1:
                print_log(
                    "Steam loginusers.vdf contains multiple MostRecent accounts; "
                    "refusing to select an ambiguous publisher identity"
                )
                return ""
        except Exception as e:
            print_log(f"Steam active-user parse failed for {path}: {e}")
    return ""


def get_current_steam_id_number():
    try:
        if platform == "darwin":
            active_id = get_active_steam_id_from_loginusers()
            if active_id:
                return active_id
            print_log(
                "Steam active account unavailable from loginusers.vdf; "
                "falling back to legacy config.vdf lookup"
            )
            return get_steam_id_from_config_mac()

        return steam_registry()

    except Exception as e:
        return f"An error occurred: {e}"



def _steam_loginusers_paths():
    paths = []
    home = pathlib.Path.home()
    if platform == "darwin":
        paths.append(home / "Library" / "Application Support" / "Steam" / "config" / "loginusers.vdf")
    elif platform.startswith("win"):
        try:
            for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
                if root:
                    paths.append(pathlib.Path(root) / "Steam" / "config" / "loginusers.vdf")
        except Exception:
            pass
    else:
        paths.append(home / ".steam" / "steam" / "config" / "loginusers.vdf")
        paths.append(home / ".local" / "share" / "Steam" / "config" / "loginusers.vdf")
    return paths


def _parse_steam_loginusers_vdf(text):
    """Return loginusers.vdf user blocks keyed by SteamID64.

    The file is Valve KeyValues text, not strict JSON.  Keep this parser small
    and purpose-built so we do not accidentally treat AccountName as the visible
    PersonaName.
    """
    users = {}
    current_id = ""
    current = None
    depth = 0
    pending_id = ""
    key_value_re = re.compile(r'^\s*"(?P<key>[^"]+)"\s+"(?P<value>[^"]*)"')
    id_re = re.compile(r'^\s*"(?P<steamid>\d{15,20})"\s*$')

    for line in str(text or "").splitlines():
        id_match = id_re.match(line)
        if id_match:
            pending_id = id_match.group("steamid")
            continue

        stripped = line.strip()
        if stripped == "{":
            depth += 1
            if pending_id:
                current_id = pending_id
                current = {}
                pending_id = ""
            continue

        if stripped == "}":
            if current is not None and current_id and depth <= 2:
                users[current_id] = current
                current = None
                current_id = ""
            depth = max(depth - 1, 0)
            pending_id = ""
            continue

        if current is not None:
            kv = key_value_re.match(line)
            if kv:
                current[kv.group("key")] = kv.group("value")

    if current is not None and current_id:
        users[current_id] = current
    return users

def _local_steam_users():
    """Read Steam's existing client metadata; do not expose private login names."""
    for path in _steam_loginusers_paths():
        try:
            if path.is_file() and path.stat().st_size <= 4 * 1024 * 1024:
                yield _parse_steam_loginusers_vdf(path.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            # A client cache is optional; never block an account response.
            continue


def local_linked_steam_profiles(snapshot):
    """Decorate a successful private account snapshot with exact local matches.

    A cached PersonaName is presentation only, not provider authentication,
    ownership, a saved identity claim, or proof of current Steam sign-in.
    Do not infer names from the active/most recent account, AccountName,
    environment overrides, machine name, or an unmatched cache entry.
    """
    identities = snapshot.get("connected_identities", ()) if isinstance(snapshot, dict) else ()
    if not isinstance(identities, list):
        return False
    missing = {}
    for identity in identities:
        if not isinstance(identity, dict) or identity.get("provider") != "steam" or identity.get("name"):
            continue
        subject = identity.get("reference")
        if isinstance(subject, str) and re.fullmatch(r"[0-9]{15,20}", subject):
            missing[subject] = identity
    changed = False
    if missing:
        for users in _local_steam_users():
            for subject in tuple(missing):
                name = users.get(subject, {}).get("PersonaName", "")
                name = "".join(c for c in name if c.isprintable()).strip()[:254]
                if name:
                    missing[subject]["name"] = name
                    missing[subject]["name_source"] = "local_steam_client"
                    del missing[subject]
                    changed = True
            if not missing:
                break
    return changed


async def resolve_linked_steam_profiles(snapshot):
    """Resolve display metadata without repeating OpenID or changing ownership.

    Called only in the existing Server-owned native runtime. The account
    snapshot has already been authenticated by the account authority. A local
    exact match is sufficient; otherwise reuse the existing Web API resolver
    with the existing private developer credential. Never use AccountName.
    """
    import asyncio
    from cf.hosted.federation import Federation, FederationCore, developer_credentials
    changed = await asyncio.to_thread(local_linked_steam_profiles, snapshot)
    missing = [identity for identity in snapshot.get("connected_identities", [])
               if isinstance(identity, dict) and identity.get("provider") == "steam"
               and not identity.get("name") and isinstance(identity.get("reference"), str)
               and re.fullmatch(r"[0-9]{17}", identity["reference"])]
    if not missing:
        return changed
    resolver = FederationCore(None, None, developer_credentials(), Federation.native_http)
    # A single bounded batch instead of separate calls per connected account.
    # Stay inside the existing account-client request deadline.
    subjects = [identity['reference'] for identity in missing]
    try:
        results = await asyncio.wait_for(resolver.steam_profiles(subjects[:100]), timeout=8)
    except asyncio.TimeoutError:
        results = {}
    for identity in missing:
        name, status = results.get(identity['reference'], ('', 'unavailable'))
        if name:
            identity['name'] = name
            identity['name_source'] = 'steam_web_api'
        else:
            identity['name_status'] = status
        changed = True
    return changed


def get_visible_steam_persona_name(steam_id_64=""):
    """Return Steam's visible PersonaName from loginusers.vdf.

    SteamAppUser is the internal account/login name (for example cinter_ai).
    The CinterForge Cards folder convention requires the visible Steam name
    shown to users (for example CinterAI), so AccountName is never used for the
    Cards/<Steam Visible Name> (<Publisher6>) folder.
    """
    wanted = str(steam_id_64 or "").strip()
    fallback = ""
    for users in _local_steam_users():
        if wanted and wanted in users:
            persona = str(users[wanted].get("PersonaName") or "").strip()
            if persona:
                print_log(f"Steam visible PersonaName: {persona}")
                return persona
        for _steamid, data in users.items():
            persona = str(data.get("PersonaName") or "").strip()
            if not persona:
                continue
            if not fallback or str(data.get("MostRecent") or "") == "1":
                fallback = persona
    if fallback:
        print_log(f"Steam visible PersonaName fallback: {fallback}")
        return fallback
    env_user = os.environ.get("SteamPersonaName") or os.environ.get("CINTERFORGE_STEAM_VISIBLE_NAME") or ""
    if env_user:
        print_log("Steam visible PersonaName unavailable in loginusers.vdf; using explicit visible-name environment override")
        return env_user
    print_log("Steam visible PersonaName unavailable; refusing to use SteamAppUser account name for display folder")
    return socket.gethostname()

def get_current_steam_user(steam_id_64=""):
    try:
        print_log(f"Platform: {platform}")
        return get_visible_steam_persona_name(steam_id_64)
    except Exception as e:
        print_log(f"An error occurred: {e}")
    return socket.gethostname()


def get_current_steam_id():
    try:
        steam_id_64 = get_current_steam_id_number()
        persona_name = get_current_steam_user(steam_id_64)
        if not steam_id_64 or not str(steam_id_64).isdigit():
            print_log(f"Steam ID not available: {steam_id_64}")
            return persona_name, "0", 0, ""

        print_log(f"Steam ID (64-bit): {steam_id_64}")

        steamid64_base = 76561197960265728
        steam_id_short = int(steam_id_64) - int(steamid64_base)
        print_log(f"Steam ID (Small): {steam_id_short}")

        steam_id_hashed = encode_steam_id_6(steam_id_short)
        steam_id_recovered = decode_steam_id_6(steam_id_hashed)
        print_log(f"Steam ID (Hashed,Recovered): {steam_id_hashed}, {steam_id_recovered}")

        return persona_name, steam_id_64, steam_id_short, steam_id_hashed

    except Exception as e:
        print_log(f"An error occurred: {e}")

    return socket.gethostname(), 0, 0, ""


def http_get_json(url: str, params: dict) -> dict:
    full_url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        full_url,
        headers={
            "User-Agent": "CinderforgeWorkshopTest/1.0",
            "Accept": "application/json",
        },
        method="GET",
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body)


def http_post_json(url: str, form: dict) -> dict:
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            "User-Agent": "CinderforgeWorkshopTest/1.0",
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body)


def call_ipublishedfileservice_getdetails(
    api_base: str,
    api_key: str,
    publishedfileid: str,
) -> dict:
    url = f"{api_base}/IPublishedFileService/GetDetails/v1/"

    input_json = {
        "publishedfileids": [publishedfileid],
        "includetags": True,
        "includevotes": True,
        "includechildren": True,
        "includeadditionalpreviews": True,
    }

    params = {
        "key": api_key,
        "format": "json",
        "input_json": json.dumps(input_json),
    }

    return http_get_json(url, params)


def call_getpublishedfiledetails(
    api_base: str,
    publishedfileid: str,
) -> dict:
    url = f"{api_base}/ISteamRemoteStorage/GetPublishedFileDetails/v1/"

    form = {
        "itemcount": "1",
        "publishedfileids[0]": publishedfileid,
        "format": "json",
    }

    return http_post_json(url, form)


def call_get_ugc_file_details(
    api_base: str,
    api_key: str,
    appid: str,
    ugcid: str,
    steamid: str | None = None,
) -> dict:
    url = f"{api_base}/ISteamRemoteStorage/GetUGCFileDetails/v1/"

    params = {
        "key": api_key,
        "appid": appid,
        "ugcid": ugcid,
        "format": "json",
    }

    if steamid:
        params["steamid"] = steamid

    return http_get_json(url, params)


def extract_first_published_file_item(data: dict) -> dict | None:
    return (
        data.get("response", {})
        .get("publishedfiledetails", [None])[0]
    )


def summarize_published_file_item(source: str, api_base: str, item: dict | None) -> dict:
    if not item:
        return {
            "source": source,
            "api_base": api_base,
            "found": False,
            "file_url_present": False,
            "reason": "No publishedfiledetails[0] found",
        }

    return {
        "source": source,
        "api_base": api_base,
        "found": True,
        "result": item.get("result"),
        "publishedfileid": item.get("publishedfileid"),
        "consumer_app_id": item.get("consumer_app_id"),
        "creator_app_id": item.get("creator_app_id"),
        "title": item.get("title"),
        "visibility": item.get("visibility"),
        "file_size": item.get("file_size"),
        "filename": item.get("filename") or "",
        "hcontent_file": item.get("hcontent_file") or "",
        "hcontent_preview": item.get("hcontent_preview") or "",
        "preview_url_present": bool(item.get("preview_url")),
        "file_url_present": bool(item.get("file_url")),
        "file_url": item.get("file_url") or "",
        "preview_url": item.get("preview_url") or "",
    }


def find_http_url_recursive(value) -> str:
    if isinstance(value, str):
        if value.startswith("http://") or value.startswith("https://"):
            return value
        return ""

    if isinstance(value, dict):
        preferred_keys = [
            "url",
            "file_url",
            "download_url",
            "preview_url",
            "filename",
        ]

        for key in preferred_keys:
            found = find_http_url_recursive(value.get(key))
            if found:
                return found

        for nested in value.values():
            found = find_http_url_recursive(nested)
            if found:
                return found

    if isinstance(value, list):
        for nested in value:
            found = find_http_url_recursive(nested)
            if found:
                return found

    return ""


def summarize_ugc_file_details(source: str, api_base: str, data: dict) -> dict:
    response = data.get("response", data)
    found_url = find_http_url_recursive(response)

    if isinstance(response, dict):
        result = response.get("result")
        appid = response.get("appid")
        ugcid = response.get("ugcid")
        file_size = response.get("file_size") or response.get("size")
        raw_response_keys = sorted(response.keys())
    else:
        result = None
        appid = None
        ugcid = None
        file_size = None
        raw_response_keys = []

    return {
        "source": source,
        "api_base": api_base,
        "found": bool(response),
        "result": result,
        "appid": appid,
        "ugcid": ugcid,
        "file_size": file_size,
        "file_url_present": bool(found_url),
        "file_url": found_url,
        "raw_response_keys": raw_response_keys,
        "raw": data,
    }


def test_download_head_or_range(file_url: str) -> dict:
    req = urllib.request.Request(
        file_url,
        headers={
            "User-Agent": "CinderforgeWorkshopTest/1.0",
            "Range": "bytes=0-1023",
        },
        method="GET",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read(1024)
            return {
                "download_test": "ok",
                "status": resp.status,
                "content_type": resp.headers.get("Content-Type"),
                "content_length": resp.headers.get("Content-Length"),
                "content_range": resp.headers.get("Content-Range"),
                "bytes_read": len(data),
            }
    except urllib.error.HTTPError as e:
        return {
            "download_test": "http_error",
            "status": e.code,
            "message": str(e),
        }
    except Exception as e:
        return {
            "download_test": "error",
            "message": str(e),
        }


def maybe_probe_download(summary: dict, download_test: bool) -> None:
    if not download_test:
        return

    file_url = summary.get("file_url")
    if file_url:
        summary["direct_download_probe"] = test_download_head_or_range(file_url)


def add_http_error_result(
    results: list,
    source: str,
    api_base: str,
    error: urllib.error.HTTPError,
    extra: dict | None = None,
) -> None:
    body = ""
    try:
        body = error.read().decode("utf-8", errors="replace")
    except Exception:
        body = ""

    result = {
        "source": source,
        "api_base": api_base,
        "error": f"HTTP Error {error.code}: {error.reason}",
    }

    if body:
        result["error_body"] = body[:1000]

    if extra:
        result.update(extra)

    results.append(result)


def run_workshop_file_url_test():
    parser = argparse.ArgumentParser(
        description="Test whether Steam returns a direct file_url for a Workshop item."
    )

    parser.add_argument(
        "publishedfileid",
        help="Steam Workshop publishedfileid to test.",
    )

    parser.add_argument(
        "--key",
        default=os.environ.get("STEAM_API_KEY"),
        help="Steam Web API key. Or set STEAM_API_KEY env var.",
    )

    parser.add_argument(
        "--appid",
        default=DEFAULT_APPID,
        help=f"Steam appid. Default is {DEFAULT_APPID}.",
    )

    parser.add_argument(
        "--ugcid",
        default=None,
        help="UGC file id to test. If omitted, script uses hcontent_file when available.",
    )

    parser.add_argument(
        "--steamid",
        default=None,
        help="Optional owner SteamID64 for GetUGCFileDetails.",
    )

    parser.add_argument(
        "--download-test",
        "--download_test",
        dest="download_test",
        action="store_true",
        help="Try a tiny ranged GET against file_url if one is returned.",
    )

    parser.add_argument(
        "--raw",
        action="store_true",
        help="Print raw Steam responses.",
    )

    parser.add_argument(
        "--partner-only",
        action="store_true",
        help="Only test partner.steam-api.com endpoints.",
    )

    parser.add_argument(
        "--public-only",
        action="store_true",
        help="Only test api.steampowered.com endpoints.",
    )

    args = parser.parse_args()

    if not args.publishedfileid.isdigit():
        print("ERROR: publishedfileid must be numeric", file=sys.stderr)
        sys.exit(2)

    if args.partner_only and args.public_only:
        print("ERROR: use only one of --partner-only or --public-only", file=sys.stderr)
        sys.exit(2)

    if args.partner_only:
        api_bases = [STEAM_PARTNER_API_BASE]
    elif args.public_only:
        api_bases = [STEAM_PUBLIC_API_BASE]
    else:
        api_bases = [STEAM_PUBLIC_API_BASE, STEAM_PARTNER_API_BASE]

    results = []
    discovered_hcontent_file = ""
    discovered_hcontent_preview = ""

    for api_base in api_bases:
        if args.key:
            try:
                data = call_ipublishedfileservice_getdetails(
                    api_base=api_base,
                    api_key=args.key,
                    publishedfileid=args.publishedfileid,
                )
                item = extract_first_published_file_item(data)
                summary = summarize_published_file_item(
                    "IPublishedFileService/GetDetails",
                    api_base,
                    item,
                )

                if item:
                    discovered_hcontent_file = discovered_hcontent_file or str(
                        item.get("hcontent_file") or ""
                    )
                    discovered_hcontent_preview = discovered_hcontent_preview or str(
                        item.get("hcontent_preview") or ""
                    )

                if args.raw:
                    summary["raw"] = data

                maybe_probe_download(summary, args.download_test)
                results.append(summary)

            except urllib.error.HTTPError as e:
                add_http_error_result(
                    results,
                    "IPublishedFileService/GetDetails",
                    api_base,
                    e,
                )
            except Exception as e:
                results.append({
                    "source": "IPublishedFileService/GetDetails",
                    "api_base": api_base,
                    "error": str(e),
                })
        else:
            results.append({
                "source": "IPublishedFileService/GetDetails",
                "api_base": api_base,
                "skipped": True,
                "reason": "No STEAM_API_KEY env var or --key provided",
            })

        try:
            data = call_getpublishedfiledetails(
                api_base=api_base,
                publishedfileid=args.publishedfileid,
            )
            item = extract_first_published_file_item(data)
            summary = summarize_published_file_item(
                "ISteamRemoteStorage/GetPublishedFileDetails",
                api_base,
                item,
            )

            if item:
                discovered_hcontent_file = discovered_hcontent_file or str(
                    item.get("hcontent_file") or ""
                )
                discovered_hcontent_preview = discovered_hcontent_preview or str(
                    item.get("hcontent_preview") or ""
                )

            if args.raw:
                summary["raw"] = data

            maybe_probe_download(summary, args.download_test)
            results.append(summary)

        except urllib.error.HTTPError as e:
            add_http_error_result(
                results,
                "ISteamRemoteStorage/GetPublishedFileDetails",
                api_base,
                e,
            )
        except Exception as e:
            results.append({
                "source": "ISteamRemoteStorage/GetPublishedFileDetails",
                "api_base": api_base,
                "error": str(e),
            })

    ugcid_to_test = args.ugcid or discovered_hcontent_file or args.publishedfileid

    for api_base in api_bases:
        if args.key:
            try:
                data = call_get_ugc_file_details(
                    api_base=api_base,
                    api_key=args.key,
                    appid=args.appid,
                    ugcid=ugcid_to_test,
                    steamid=args.steamid,
                )

                summary = summarize_ugc_file_details(
                    "ISteamRemoteStorage/GetUGCFileDetails",
                    api_base,
                    data,
                )
                summary["ugcid_input"] = ugcid_to_test

                maybe_probe_download(summary, args.download_test)
                results.append(summary)

            except urllib.error.HTTPError as e:
                add_http_error_result(
                    results,
                    "ISteamRemoteStorage/GetUGCFileDetails",
                    api_base,
                    e,
                    extra={"ugcid_input": ugcid_to_test},
                )
            except Exception as e:
                results.append({
                    "source": "ISteamRemoteStorage/GetUGCFileDetails",
                    "api_base": api_base,
                    "ugcid_input": ugcid_to_test,
                    "error": str(e),
                })
        else:
            results.append({
                "source": "ISteamRemoteStorage/GetUGCFileDetails",
                "api_base": api_base,
                "ugcid_input": ugcid_to_test,
                "skipped": True,
                "reason": "No STEAM_API_KEY env var or --key provided",
            })

    print(json.dumps({
        "publishedfileid": args.publishedfileid,
        "appid": args.appid,
        "ugcid_tested": ugcid_to_test,
        "discovered_hcontent_file": discovered_hcontent_file,
        "discovered_hcontent_preview": discovered_hcontent_preview,
        "tested_api_bases": api_bases,
        "any_file_url_found": any(r.get("file_url_present") for r in results),
        "results": results,
    }, indent=2))


if __name__ == "__main__":
    run_workshop_file_url_test()