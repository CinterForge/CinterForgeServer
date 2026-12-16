"""Native CinterForge storage paths for standalone ServerSDK hosting tools."""
import os
import platform
from pathlib import Path

def application_root(explicit=None, *, create=False):
    """Resolve the one native per-user CinterForge root, without Steam discovery."""
    value = explicit or os.environ.get('CINTERFORGE_ROOT')
    if value:
        root = Path(value).expanduser()
    else:
        system = platform.system()
        home = Path.home()
        if system != 'Windows':
            import pwd
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        if system == 'Darwin':
            root = home / 'Library/Application Support/CinterForge'
        elif system == 'Windows':
            root = Path(os.environ.get('LOCALAPPDATA') or home / 'AppData/Local') / 'CinterForge'
        else:
            base = Path(os.environ.get('XDG_DATA_HOME') or home / '.local/share')
            root = base / 'CinterForge'
    if not root.is_absolute() or root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError(f'Unsafe CinterForge application root: {root}')
    if any(part.casefold() == 'steamapps' for part in root.resolve().parts):
        raise ValueError(f'CinterForge root cannot be inside Steam: {root}')
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root.resolve()

