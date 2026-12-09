"""Trusted extension registry and exact-source approval lifecycle."""
import hashlib
import json
from pathlib import Path
import re
from .CinterForgeExtension import Extension, NAME


class ExtensionRegistry:
    def __init__(self, *, selected_world=None, approvals=None):
        self.selected_world = selected_world or (lambda: None)
        self.approvals = Path(approvals) if approvals else None
        self.approved = {}
        self.extensions = {}

    def extension(self, name):
        return Extension(name)

    def register(self, extension):
        """Trusted host only. Duplicate namespaces cannot replace existing APIs."""
        if (not isinstance(extension, Extension) or extension.name in self.extensions
                or any(extension.name in group for group in self.approved.values())):
            raise ValueError('Invalid or duplicate extension')
        self.extensions[extension.name] = dict(extension.routes)

    @staticmethod
    def _read_approved_file(path, limit):
        if (not path.is_absolute() or not path.is_file()
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise ValueError('Extension approval requires an absolute, regular, unlinked file')
        with path.open('rb') as stream:
            content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError('Extension approval file exceeds size limit')
        return content

    def load_approved(self):
        """Load only locally approved exact source bytes; replace routes as a unit.

        This is trusted in-process Python, NOT a sandbox. The operator approves
        code and its imports outside HTTP. No request supplies source or paths.
        Failed reloads preserve the previous registry, not Python side effects.
        """
        if self.approvals is None:
            raise RuntimeError('No local REST extension approval file configured')
        doc = json.loads(self._read_approved_file(self.approvals, 65536))
        if (not isinstance(doc, dict) or set(doc) != {'schema', 'extensions'}
                or doc['schema'] != 'cinterforge.rest-extensions.v1'
                or not isinstance(doc['extensions'], list) or len(doc['extensions']) > 32):
            raise ValueError('Invalid REST extension approval file')
        checked = []
        seen = set()
        # Check the complete approval set before executing any Python.
        for record in doc['extensions']:
            if (not isinstance(record, dict) or set(record) != {'world','name','path','sha256'}
                    or any(not isinstance(v, str) for v in record.values())
                    or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', record['world'])
                    or not NAME.fullmatch(record['name'])
                    or not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])):
                raise ValueError('Invalid REST extension approval entry')
            world, name = record['world'], record['name']
            if (world, name) in seen or name in self.extensions:
                raise ValueError('Duplicate REST extension namespace')
            seen.add((world, name))
            path = Path(record['path'])
            if path.suffix != '.py':
                raise ValueError('Approved extension must be a Python source file')
            content = self._read_approved_file(path, 256 * 1024)
            if hashlib.sha256(content).hexdigest() != record['sha256']:
                raise ValueError('REST extension source hash mismatch: '+name)
            checked.append((world, name, path, compile(content, str(path), 'exec')))
        pending = {}
        for world, name, path, code in checked:
            extension = Extension(name)
            namespace = {'__name__': 'cinterforge_extension_'+name, '__file__': str(path)}
            exec(code, namespace)
            configure = namespace.get('configure')
            if not callable(configure):
                raise ValueError('Missing configure(extension): '+name)
            configure(extension)
            if not extension.routes or len(extension.routes) > 64:
                raise ValueError('Expected 1–64 extension routes: '+name)
            pending.setdefault(world, {})[name] = dict(extension.routes)
        self.approved = pending
        return {'loaded': len(checked)}

    def active_extensions(self):
        return {**self.extensions, **self.approved.get(self.selected_world(), {})}

