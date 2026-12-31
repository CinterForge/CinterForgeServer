"""Canonical public Registry archive and Card image origin policy."""
from urllib.parse import urlsplit, unquote, parse_qsl
from cf.hosted.ucreg_core import RegistryError

PUBLIC_REGISTRY_URL = 'https://regzips.ucreg.io/reg/Cards.zip'
PUBLIC_REGISTRY_LIMIT = 128 * 1024 * 1024
PUBLIC_IMAGE_LIMIT = 12 * 1024 * 1024
PUBLIC_IMAGE_HOSTS = frozenset(('ucreg.io', 'cards.scryfall.io', 'c1.scryfall.com',
                               'images.pokemontcg.io', 'images.ygoprodeck.com'))


def public_image_url(raw):
    # Only the known public card-image origins, never a generic URL proxy.
    try:
        parts = urlsplit(raw)
        if (not raw or len(raw) > 4096 or any(ord(c) < 33 for c in raw) or '\\' in raw
                or parts.scheme != 'https' or parts.hostname not in PUBLIC_IMAGE_HOSTS
                or parts.netloc != parts.hostname or parts.fragment):
            raise ValueError('invalid origin')
        if parts.hostname == 'ucreg.io':
            path = unquote(parts.path)
            prefix = '/reg/cards/'
            name = path[len(prefix):]
            if not path.startswith(prefix) or not name or '/' in name or '\\' in name or not name.lower().endswith(('.jpg','.jpeg','.png','.webp','.gif')):
                raise ValueError('not a public card path')
        return raw
    except ValueError as exc:
        raise RegistryError('Invalid public Card image URL', 400) from exc

PUBLIC_REGISTRY_ROUTES = frozenset(('/api/universe/public-registry', '/api/universe/public-image'))
PUBLIC_IMAGE_TYPES = frozenset(('image/jpeg', 'image/png', 'image/webp', 'image/gif'))


def public_registry_target(method, url, origin):
    """Return the fixed published archive or a validated public image URL."""
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc != urlsplit(origin).netloc or parts.fragment:
        raise RegistryError('Not found', 404)
    if parts.path == '/api/universe/public-registry':
        if method not in ('GET', 'HEAD') or parts.query:
            raise RegistryError('Unsupported public Registry request', 400)
        return PUBLIC_REGISTRY_URL, False
    if parts.path == '/api/universe/public-image':
        try:
            query = parse_qsl(parts.query, strict_parsing=True, max_num_fields=1)
        except ValueError:
            query = []
        if method != 'GET' or len(query) != 1 or query[0][0] != 'url':
            raise RegistryError('Unsupported public Card image request', 400)
        return public_image_url(query[0][1]), True
    raise RegistryError('Not found', 404)


def public_image_valid(mime, payload):
    return ((mime == 'image/jpeg' and payload.startswith(b'\xff\xd8\xff')) or
            (mime == 'image/png' and payload.startswith(b'\x89PNG\r\n\x1a\n')) or
            (mime == 'image/webp' and payload.startswith(b'RIFF') and payload[8:12] == b'WEBP') or
            (mime == 'image/gif' and payload[:6] in (b'GIF87a', b'GIF89a')))


def public_archive_length(value):
    # The fixed published archive is streamed, not accumulated in the Worker.
    # Refuse an unbounded or oversized upstream HTTP body.
    if not value or not value.isascii() or not value.isdigit() or len(value) > 10:
        raise RegistryError('Public Registry archive has no valid Content-Length', 503)
    length = int(value)
    if not 4 <= length <= PUBLIC_REGISTRY_LIMIT:
        raise RegistryError('Public Registry archive has an invalid size', 503)
    return length
