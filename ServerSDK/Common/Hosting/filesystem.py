"""Shared cleanup for caller-owned generated output, never authoritative data."""
from contextlib import contextmanager
import errno
from pathlib import Path
import shutil
import tempfile
import time


def remove_generated_tree(path, *, report=print, validate=None):
    """Remove a quiescent disposable tree; reconcile bounded directory races.

    Callers must have exclusive ownership and must not pass a live or sole
    recovery copy. A root symlink is unlinked, never traversed. Permission,
    I/O and persistent errors remain failures with the actual path.
    """
    path = Path(path)
    for attempt in range(4):
        try:
            if validate is not None:
                validate(path)
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            if path.exists() or path.is_symlink():
                raise OSError(errno.ENOTEMPTY, 'Generated output reappeared', str(path))
        except OSError as error:
            if error.errno == errno.ENOENT and not (path.exists() or path.is_symlink()):
                return
            if attempt == 3 or error.errno not in (errno.ENOTEMPTY, errno.EBUSY, errno.ENOENT):
                error.add_note(f'Generated tree cleanup failed: {path}')
                raise
            time.sleep(0.05 * (2 ** attempt))
        else:
            if attempt:
                report(f'[Cinter filesystem] Reconciled transient cleanup: {path}')
            return


@contextmanager
def generated_scratch(*, dir, prefix, report=print):
    """Create and dispose of one private workspace, preserving primary errors."""
    path = Path(tempfile.mkdtemp(dir=dir, prefix=prefix))
    try:
        yield str(path)
    except BaseException as error:
        try:
            remove_generated_tree(path, report=report)
        except OSError as cleanup_error:
            error.add_note(f'Generated scratch cleanup also failed: {path}: {cleanup_error}')
            report(f'[Cinter filesystem] Scratch cleanup also failed: {path}: {cleanup_error}')
        raise
    else:
        remove_generated_tree(path, report=report)
