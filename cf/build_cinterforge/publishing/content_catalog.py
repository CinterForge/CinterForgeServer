"""Shared channel destinations and public Content Catalog presentation.

Only the owner of each content family writes its catalog. The landing page
links to the existing catalogs; it never mirrors their assets or world saves.
"""
from __future__ import annotations

import json
from html import escape

from . import cloudflare_r2_sync as r2


def destination(channel: str) -> dict:
    if channel not in ('internal', 'beta', 'release'):
        raise ValueError(f'Invalid content channel: {channel}')
    suffix = '/beta' if channel == 'beta' else ''
    return {
        'bucket': 'cdn-assets-dev' if channel == 'internal' else 'cinterforge',
        'domain': 'https://cdn-dev.ucreg.io' if channel == 'internal' else 'https://cinterforge.ucreg.io',
        'root': 'beta/index.html' if suffix else 'index.html',
        'games': 'interactive-fiction/sites' + suffix,
        'worlds': 'CinterForgeCraftMaster/Worlds' + suffix,
    }


def read_games(cfg: dict, route: dict) -> tuple[dict, str | None]:
    key = route['games'] + '/catalog.json'
    try:
        _, headers, data = r2._request(cfg, 'GET', key)
    except RuntimeError as error:
        if 'failed: HTTP 404:' not in str(error):
            raise
        return {}, None
    document = json.loads(data)
    if document.get('schema') != 'cinterforge.story.sites.v1' or not isinstance(document.get('games'), dict):
        raise RuntimeError(f'Invalid Story catalog: {key}')
    etag = next((v for k, v in headers.items() if k.lower() == 'etag'), None)
    if not etag:
        raise RuntimeError(f'Missing Story catalog revision: {key}')
    return document['games'], etag


def write_games(cfg: dict, route: dict, games: dict, etag: str | None) -> None:
    data = json.dumps({'schema': 'cinterforge.story.sites.v1', 'games': games},
                      ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8') + b'\n'
    headers = {'content-type': 'application/json', 'cache-control': 'no-cache'}
    headers['If-Match' if etag else 'If-None-Match'] = etag or '*'
    r2._request(cfg, 'PUT', route['games'] + '/catalog.json', body=data, headers=headers)


def write_landing(cfg: dict, channel: str, route: dict) -> None:
    # Asset transport's existing prefix convention: provider prefix + assets,
    # with beta isolated. No additional asset copies or catalog ownership.
    base = cfg.get('object_prefix', '').strip('/')
    assets = base if base == 'assets' or base.endswith('/assets') else '/'.join(filter(None, (base, 'assets')))
    assets = '/' + assets + ('/beta' if channel == 'beta' else '') + '/'
    games = '/' + route['games'] + '/catalog.json'
    worlds = '/' + route['worlds'] + '/catalog.json'
    page = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CinterForge Content — {escape(channel.title())}</title>
<style>body{{font:16px system-ui;max-width:850px;margin:4rem auto;padding:0 1.5rem;color:#ddd;background:#16191e}}a{{color:#90caff}}h1{{color:#fff}}li{{margin:.6rem 0}}section{{border-top:1px solid #444;padding:1rem 0}}</style>
</head>
<body>
<h1>CinterForge Content</h1>
<p>{escape(channel.title())} channel</p>
<section><h2>Games</h2><ul id="games"><li>Loading games…</li></ul></section>
<section><h2>Assets &amp; Packs</h2><a href="{escape(assets, quote=True)}index.html">Browse published Assets and Packs</a></section>
<section><h2>Worlds</h2><ul id="worlds"><li>Loading worlds…</li></ul><a href="{escape(worlds, quote=True)}">World catalog</a></section>
<script>
const sources = {{games:{json.dumps(games)}, worlds:{json.dumps(worlds)}}};
async function show(kind) {{
  const list = document.getElementById(kind);
  try {{
    const response = await fetch(sources[kind], {{cache:'no-cache'}});
    if (!response.ok) throw Error('HTTP ' + response.status);
    const data = await response.json();
    list.replaceChildren();
    for (const [id, entry] of Object.entries(data[kind] || {{}})) {{
      const li = document.createElement('li');
      if (kind === 'games' && /^STORY-[A-Za-z0-9_-]+$/.test(id) && entry.site === sources.games.replace('catalog.json', id + '/index.html')) {{
        const a = document.createElement('a'); a.href = entry.site; a.textContent = entry.title || id; li.append(a);
      }} else {{ li.textContent = entry.title || id; }}
      list.append(li);
    }}
    if (!list.children.length) list.textContent = 'Nothing published yet.';
  }} catch (error) {{ list.textContent = 'Catalog unavailable: ' + error.message; }}
}}
show('games'); show('worlds');
</script>
</body>
</html>
'''
    r2._request(cfg, 'PUT', route['root'], body=page.encode('utf-8'),
                headers={'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-cache'})
