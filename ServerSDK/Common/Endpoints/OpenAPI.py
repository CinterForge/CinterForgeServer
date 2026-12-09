"""GET /openapi.json: return documentation of the active registry."""
METHOD = 'GET'
PATH = '/openapi.json'
SUMMARY = 'Read this API specification'
STATUS = 200
REQUEST = None


def handle(api, payload):
    return api.openapi()
