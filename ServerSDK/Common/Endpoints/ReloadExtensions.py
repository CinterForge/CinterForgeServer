"""POST /extensions/reload: reload only the operator-approved extension set."""
METHOD = 'POST'
PATH = '/extensions/reload'
SUMMARY = 'Reload locally approved Python extension routes'
STATUS = 200
REQUEST = {'type': 'object', 'additionalProperties': False}


def handle(api, payload):
    if payload != {}:
        raise ValueError('Expected empty JSON object')
    return api.load_approved()
