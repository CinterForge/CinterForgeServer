"""POST /commands: validate the submission envelope; host enforces authority."""
METHOD = 'POST'
PATH = '/commands'
SUMMARY = 'Submit a native or canonical Java command'
STATUS = 202
REQUEST = {'type': 'object', 'required': ['edition', 'world', 'command'], 'additionalProperties': False,
           'properties': {'edition': {'enum': ['java', 'bedrock']}, 'world': {'type': 'string'},
                          'command': {'type': 'string'}, 'language': {'enum': ['java', 'native'], 'default': 'native'}}}


def handle(api, payload):
    if (not isinstance(payload, dict) or not {'edition', 'world', 'command'} <= payload.keys()
            or payload.keys() - {'edition', 'world', 'command', 'language'}
            or any(not isinstance(v, str) for v in payload.values())):
        raise ValueError('Expected edition, world, command and optional language')
    return api.command(payload)
