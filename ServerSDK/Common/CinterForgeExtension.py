"""Public trusted extension route declaration contract."""
import re

NAME = re.compile(r'[a-z][a-z0-9_-]{0,63}\Z')
PATH = re.compile(r'(?:/[a-z][a-z0-9_-]{0,63})+\Z')


class Extension:
    """Declare a namespaced API extension; trusted host registers it explicitly."""
    def __init__(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError('Invalid extension name')
        self.name = name
        self.routes = {}

    def route(self, method, path, *, summary, request_schema=None, response_schema=None):
        if method not in ('GET', 'POST') or not isinstance(path, str) or not PATH.fullmatch(path):
            raise ValueError('Invalid extension route')
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError('A route summary is required')
        key = (method, '/extensions/' + self.name + path)
        def decorate(handler):
            if key in self.routes or not callable(handler):
                raise ValueError('Duplicate or invalid extension handler')
            self.routes[key] = (handler, summary, request_schema, response_schema)
            return handler
        return decorate

    def get(self, path, **docs):
        return self.route('GET', path, **docs)

    def post(self, path, **docs):
        return self.route('POST', path, **docs)


