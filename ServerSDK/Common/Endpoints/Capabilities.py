"""GET /capabilities: report host-supplied capability data."""
METHOD = 'GET'
PATH = '/capabilities'
SUMMARY = 'Report current server capability and status'
STATUS = 200
REQUEST = None


def handle(api, payload):
    return api.capabilities()
