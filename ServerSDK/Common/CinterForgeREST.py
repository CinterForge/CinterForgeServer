"""Versioned REST dispatcher, independent of the application HTTP listener.

The embedding host authenticates requests and supplies authorized operations.
Native command submission and extension execution never bypass that boundary.
"""
from .CinterForgeExtensions import ExtensionRegistry
from .Endpoints import Capabilities, Commands, OpenAPI, ReloadExtensions

PREFIX = '/api/v1'
ENDPOINTS = {(m.METHOD, m.PATH): m for m in (Capabilities, Commands, OpenAPI, ReloadExtensions)}


class RestAPI(ExtensionRegistry):
    def __init__(self, capabilities, command, *, selected_world=None, approvals=None):
        super().__init__(selected_world=selected_world, approvals=approvals)
        self.capabilities = capabilities
        self.command = command

    def dispatch(self, method, path, payload):
        if not isinstance(path, str) or not path.startswith(PREFIX + '/'):
            return 404, {'error': 'Unknown REST operation'}
        key = (method, path.removeprefix(PREFIX))
        endpoint = ENDPOINTS.get(key)
        if endpoint is not None:
            return endpoint.STATUS, endpoint.handle(self, payload)
        for routes in self.active_extensions().values():
            if key in routes:
                return 200, routes[key][0](payload)
        return 404, {'error': 'Unknown REST operation'}

    def openapi(self):
        def operation(summary, status='200', request=None, response=None):
            result = {'summary': summary, 'responses': {
                status: {'description': 'Success', 'content': {'application/json': {'schema': response or {}}}},
                '400': {'description': 'Invalid request'}, '403': {'description': 'Owner authorization required'},
                '409': {'description': 'Operation unavailable'}}}
            if request is not None:
                result['requestBody'] = {'required': True, 'content': {'application/json': {'schema': request}}}
            return result
        paths = {}
        for (method, path), endpoint in ENDPOINTS.items():
            paths.setdefault(path, {})[method.lower()] = operation(
                endpoint.SUMMARY, str(endpoint.STATUS), endpoint.REQUEST)
        for routes in self.active_extensions().values():
            for (method, path), (_, summary, request, response) in routes.items():
                paths.setdefault(path, {})[method.lower()] = operation(summary, request=request, response=response)
        return {'openapi': '3.1.0', 'info': {'title': 'CinterForge Runtime API', 'version': '1.0.0'},
                'servers': [{'url': PREFIX}], 'paths': paths}
