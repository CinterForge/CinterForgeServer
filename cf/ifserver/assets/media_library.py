"""Indexed SVG/audio provider search and selected asset acquisition."""
import base64
import json
from urllib.parse import urlencode
from urllib.request import Request
import mimetypes
import os
import shutil
import sqlite3
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

PROVIDERS = {'openclipart', 'kenney', 'incompetech', 'heroicons', 'lucide', 'freesound'}
SCHEMA = 'cinterforge.media-search-index.v2'


def _index_path(provider):
    if provider not in PROVIDERS:
        raise ValueError(f'Unknown media provider: {provider}')
    override = os.environ.get(f'CINTERFORGE_{provider.upper()}_INDEX', '').strip()
    if override:
        return Path(override).expanduser()
    from .asset_library import _install_roots, _external_builds_root
    folder = {'openclipart':'OpenclipartSearch','kenney':'KenneySearch','incompetech':'IncompetechSearch','heroicons':'HeroiconsSearch','lucide':'LucideSearch'}[provider]
    filename = f'{provider}_index.db'
    builds_root = _external_builds_root()
    for root in _install_roots():
        # The development Builds root already contains Media. Only installed
        # product roots may contain an additional Builds directory.
        candidates = [root / 'Media' / folder / filename]
        if root != builds_root:
            candidates.append(root / 'Builds' / 'Media' / folder / filename)
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return builds_root / 'Media' / folder / filename


def _connect(provider):
    path = _index_path(provider)
    if not path.is_file():
        raise FileNotFoundError(f'Media index not installed: {path}. Run --update-data.')
    connection = sqlite3.connect(f'file:{path.resolve().as_posix()}?mode=ro', uri=True)
    meta = dict(connection.execute('SELECT key,value FROM meta'))
    if meta.get('schema') != SCHEMA or meta.get('provider') != provider or meta.get('complete') != '1':
        connection.close()
        raise ValueError(f'Unsupported/incomplete {provider} media index')
    connection.row_factory = sqlite3.Row
    return connection


def search(provider, query='', limit=50, offset=0):
    if provider not in PROVIDERS:
        raise ValueError(f'Unknown media provider: {provider}')
    if provider == "freesound":
        return _search_freesound(query, limit, offset)
    with _connect(provider) as connection:
        term = '%' + str(query).strip().replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        where = "title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\'"
        params = (term,term)
        total = connection.execute(f'SELECT COUNT(*) FROM assets WHERE {where}', params).fetchone()[0]
        rows = connection.execute(f'SELECT id,title,description,mime_type,license,creator,source_url FROM assets WHERE {where} ORDER BY title LIMIT ? OFFSET ?', (*params,limit,offset)).fetchall()
    results=[dict(row) for row in rows]
    for row in results: row['provider']=provider
    return {'total':total,'offset':offset,'limit':limit,'results':results}


def _record(provider, identifier):
    if provider not in PROVIDERS:
        raise ValueError(f'Unknown media provider: {provider}')
    if provider == "freesound":
        return _freesound_record(identifier)
    with _connect(provider) as connection:
        row = connection.execute('SELECT * FROM assets WHERE id=?', (identifier,)).fetchone()
    if row is None:
        raise FileNotFoundError(f'Media asset not indexed: {provider}/{identifier}')
    record=dict(row); record['provider']=provider; return record


def _read_media(record):
    local = record['local_path']
    if local:
        provider = record['provider']
        if provider not in ('openclipart', 'kenney', 'heroicons', 'lucide'):
            raise ValueError('Unexpected local media provider')
        relative = Path(local)
        if relative.is_absolute() or '..' in relative.parts or not relative.parts:
            raise ValueError('Unsafe indexed media path')
        from .asset_library import _install_roots, _external_builds_root

        builds_root = _external_builds_root()
        cache_folder = provider.title()
        candidates = []
        for root in _install_roots():
            candidates.append(root / 'Media' / cache_folder / relative)
            candidates.append(
                root / 'Intermediates' / 'Media' / cache_folder / 'Assets' / relative
            )
            if root != builds_root:
                candidates.append(root / 'Builds' / 'Media' / cache_folder / relative)
                candidates.append(
                    root / 'Builds' / 'Intermediates' / 'Media'
                    / cache_folder / 'Assets' / relative
                )
        path = next((candidate for candidate in candidates if candidate.is_file()), candidates[0])
        if not path.is_file():
            raise FileNotFoundError(f'Indexed local media missing: {path}')
        return path.read_bytes()
    if record.get('provider') == 'openclipart' and str(record.get('svg') or '').strip():
        return str(record['svg']).encode('utf-8')

    url = str(record['url'] or '')

    parsed = urlparse(url)
    if (
        parsed.scheme != 'https'
        or parsed.hostname != 'incompetech.com'
        or not parsed.path.startswith('/music/royalty-free/mp3-royaltyfree/')
    ):
        raise ValueError('Media URL is outside the approved media origins')

    with urlopen(url, timeout=45) as response:
        return response.read(40 * 1024 * 1024 + 1)


def preview(provider, identifier):
    record = _record(provider,identifier)
    data = _freesound_preview(record) if provider == "freesound" else _read_media(record)
    if len(data) > 40 * 1024 * 1024:
        raise ValueError('Preview exceeds 40 MB limit')
    return {'mime_type':record['mime_type'],'data_base64':base64.b64encode(data).decode('ascii'), 'license':record['license'],'creator':record['creator']}


def download(provider, identifier):
    if provider == "freesound":
        raise PermissionError("Freesound original download requires user OAuth authorization. Open the sound source URL to download under its license.")
    record = _record(provider,identifier)
    data = _read_media(record)
    if len(data) > 40 * 1024 * 1024:
        raise ValueError('Media download exceeds 40 MB limit')
    from .asset_library import _storage_root
    extension = {'image/svg+xml':'.svg','audio/ogg':'.ogg','audio/wav':'.wav','audio/mpeg':'.mp3'}[record['mime_type']]
    import hashlib
    filename = hashlib.sha256(f'{provider}:{identifier}'.encode()).hexdigest()[:24] + extension
    destination = _storage_root() / 'Media' / provider / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    attribution = destination.with_suffix('.json')
    import json
    attribution.write_text(json.dumps({key:record[key] for key in ('provider','id','title','license','creator','source_url')},indent=2) + '\n',encoding='utf-8')
    return {'path':str(destination),'metadata_path':str(attribution),'license':record['license']}


# Freesound is searched live. No scraped catalog or redistributed sound database.
FREESOUND_API = "https://freesound.org/apiv2"
FREESOUND_LICENSES = {"https://creativecommons.org/publicdomain/zero/1.0/": "CC0-1.0", "https://creativecommons.org/licenses/by/4.0/": "CC-BY-4.0", "http://creativecommons.org/publicdomain/zero/1.0/": "CC0-1.0", "http://creativecommons.org/licenses/by/4.0/": "CC-BY-4.0", "https://creativecommons.org/licenses/by/3.0/": "CC-BY-3.0", "http://creativecommons.org/licenses/by/3.0/": "CC-BY-3.0"}


def _freesound_api(endpoint, parameters=None):
    token = os.environ.get("CINTERFORGE_FREESOUND_API_KEY", "").strip()
    if not token:
        raise RuntimeError("Freesound live search requires CINTERFORGE_FREESOUND_API_KEY. Request an API key from Freesound and configure it locally.")
    url = FREESOUND_API + endpoint
    if parameters:
        url += "?" + urlencode(parameters)
    request = Request(url, headers={"Authorization": "Token " + token, "User-Agent": "CinterForge/1.0"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def _freesound_normalize(sound):
    license_url = str(sound.get("license") or "")
    license_name = FREESOUND_LICENSES.get(license_url.rstrip("/") + "/")
    if license_name is None:
        return None
    return {"id": str(sound["id"]), "title": str(sound.get("name") or ""), "description": str(sound.get("description") or ""), "mime_type": "audio/mpeg", "license": license_name, "creator": str(sound.get("username") or ""), "source_url": str(sound.get("url") or f'https://freesound.org/s/{sound["id"]}/'), "provider": "freesound", "previews": sound.get("previews") or {}}


def _search_freesound(query, limit, offset):
    if not str(query).strip():
        return {"total": 0, "offset": 0, "limit": limit, "results": []}
    page_size = max(1, min(150, int(limit)))
    if offset % page_size:
        raise ValueError("Freesound offset must align with page size")
    response = _freesound_api("/search/", {"query": query, "filter": 'license:("Creative Commons 0" OR "Attribution")', "fields": "id,name,description,username,license,url,previews", "page": offset // page_size + 1, "page_size": page_size})
    results = [normalized for item in response.get("results", []) if (normalized := _freesound_normalize(item))]
    return {"total": int(response.get("count", len(results))), "offset": offset, "limit": page_size, "results": results}


def _freesound_record(identifier):
    if not str(identifier).isdigit():
        raise ValueError("Invalid Freesound sound ID")
    record = _freesound_normalize(_freesound_api(f"/sounds/{identifier}/", {"fields": "id,name,description,username,license,url,previews"}))
    if record is None:
        raise PermissionError("Freesound sound license is not CC0 or CC BY")
    return record


def _freesound_preview(record):
    url = record["previews"].get("preview-hq-mp3") or record["previews"].get("preview-lq-mp3")
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not (parsed.hostname == "freesound.org" or parsed.hostname.endswith(".freesound.org")):
        raise ValueError("Unexpected Freesound preview origin")
    with urlopen(url, timeout=30) as response:
        return response.read(40 * 1024 * 1024 + 1)
