"""Build a single browser-worker entry point for the CinterForge Code extension.

VS Code web extension workers cannot fetch and evaluate separate source modules
through vscode.workspace.fs during activation. Keep the readable source split,
but publish one deterministic classic CommonJS entry point instead.
"""
import json
import shutil
import hashlib
from pathlib import Path


SCRIPT_PATHS = (
    'runtime/ControlTransport.js',
    'runtime/BinaryEncoding.js',
    'filesystem/CinterForgeFileSystemProvider.js',
    'filesystem/WorkspaceSearch.js',
    'terminals/ZMachineTerminal.js',
    'terminals/JavaScriptConsoleTerminal.js',
    'terminals/NativeTerminal.js',
    'terminals/TerminalManager.js',
    'editor/StoryLanguage.js',
    'editor/StoryEditor.js',
    'editor/StoryWorkspace.js',
    'editor/LayoutPreview.js',
    'editor/ThemeManager.js',
    'build/InformCompiler.js',
    'build/StoryBuilder.js',
    'ui/CodeUIBridge.js',
    'acceptance/AcceptanceAPI.js',
)


def validate_extension_manifest(source: Path) -> dict:
    """Validate the authored extension's resource closure before staging.

    The browser bundle alone cannot establish that VS Code can load its
    language configuration, TextMate grammars or localization catalog.
    """
    source = Path(source).resolve()
    manifest = json.loads((source / 'package.json').read_text(encoding='utf-8'))

    def resource(relative, *, json_object=False):
        if not isinstance(relative, str) or not relative:
            raise ValueError('Missing Code-OSS extension resource path in package.json')
        path = Path(relative)
        if path.is_absolute() or '..' in path.parts or any(part.startswith('.') for part in path.parts):
            raise ValueError(f'Unsafe Code-OSS extension resource path: {relative}')
        target = source / path
        if not target.resolve().is_relative_to(source) or not target.is_file():
            raise FileNotFoundError(f'Missing Code-OSS extension resource: {relative} ({source})')
        if json_object:
            try:
                value = json.loads(target.read_text(encoding='utf-8'))
            except (ValueError, UnicodeError) as exc:
                raise ValueError(f'Invalid Code-OSS extension JSON resource: {relative}') from exc
            if not isinstance(value, dict):
                raise ValueError(f'Code-OSS extension JSON resource must be an object: {relative}')

    resource(manifest.get('browser'))
    resource('package.nls.json', json_object=True)
    contributes = manifest.get('contributes', {})
    for language in contributes.get('languages', []):
        if 'configuration' in language:
            resource(language['configuration'], json_object=True)
    for grammar in contributes.get('grammars', []):
        resource(grammar.get('path'), json_object=True)
    return manifest


def render_extension_bundle(extension_directory: Path) -> str:
    """Return exactly the worker source the producer will stage, without writes.

    Setup compares this against the installed Web product so that a source-only
    Code-OSS fix cannot be bypassed by a structurally valid, stale build.
    """
    extension_directory = Path(extension_directory)
    validate_extension_manifest(extension_directory)
    entry = (extension_directory / 'extension.js').read_text(encoding='utf-8')
    begin = entry.index('const classicScriptPaths = [')
    import re
    declared = entry[begin:entry.index('];', begin)]
    if tuple(re.findall(r"'([^']+\.js)'", declared)) != SCRIPT_PATHS:
        raise RuntimeError('Code-OSS extension module inventory differs from the worker bootstrap')
    # Preserve the async modifier: the coordinator awaits the host workspace and
    # applies its theme before creating the initial Code-OSS terminal instances.
    # Matching only `function ...` starts *inside* `async function ...` and
    # silently produces an invalid browser extension with `await` in a sync body.
    coordinator = 'async function activateCoordinator(context) {'
    if entry.count(coordinator) != 1:
        raise RuntimeError('Code-OSS asynchronous coordinator entry point changed')
    end = entry.index(coordinator, begin)
    if entry.count('await loadClassicScripts(context);') != 1:
        raise RuntimeError('Code-OSS extension activation bootstrap changed')

    sections = []
    for relative_path in SCRIPT_PATHS:
        source_path = extension_directory / relative_path
        source = source_path.read_text(encoding='utf-8')
        sections.append(f'\n// --- {relative_path} ---\n{source}\n')

    return (
        entry[:begin]
        + '\n'.join(sections)
        + '\n'
        + entry[end:]
    ).replace('await loadClassicScripts(context);', '// Subsystems are included in this worker entry point.')


def build_extension_bundle(extension_directory: Path) -> Path:
    extension_directory = Path(extension_directory)
    bundle = render_extension_bundle(extension_directory)
    target = extension_directory / 'extension.bundle.js'
    target.write_text(bundle, encoding='utf-8')

    manifest_path = extension_directory / 'package.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    manifest['browser'] = './extension.bundle.js'
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return target




def authored_extension() -> Path:
    """The sole authored extension in the Server resource tree."""
    return Path(__file__).resolve().parents[1] / 'resources/Code/IFPlayer/Authoring/codeoss_extension'


def source_files(source: Path):
    return sorted(p for p in source.rglob('*') if p.is_file() and
                  not any(part.startswith('.') or part in ('__pycache__', '__MACOSX')
                          for part in p.relative_to(source).parts) and
                  p.name != 'extension.bundle.js' and p.suffix != '.pyc')


def extension_fingerprint(source: Path) -> str:
    """Bind generated extension bytes to the authored inputs and bundler."""
    source = Path(source)
    if not (source / 'package.json').is_file() or not (source / 'extension.js').is_file():
        raise FileNotFoundError(f'Missing Server-owned Code-OSS extension: {source}')
    validate_extension_manifest(source)
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in source_files(source):
        digest.update(path.relative_to(source).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def stage_extension(source: Path, target: Path) -> Path:
    """Stage the same authored extension for each existing host product."""
    source, target = Path(source), Path(target)
    if not (source / 'package.json').is_file() or not (source / 'extension.js').is_file():
        raise FileNotFoundError(f'Missing Server-owned Code-OSS extension: {source}')
    if source.resolve() == target.resolve() or target.resolve().is_relative_to(source.resolve()):
        raise ValueError('Code-OSS extension staging must not modify authored source')
    # Validate the complete worker before replacing a previous staged extension.
    render_extension_bundle(source)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for path in source_files(source):
        destination = target / path.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return build_extension_bundle(target)
