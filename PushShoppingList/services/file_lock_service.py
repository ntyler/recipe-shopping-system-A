import contextlib
import os
import time
from pathlib import Path

from PushShoppingList.services.storage_service import workspace_data_root


DEFAULT_LOCK_TIMEOUT_SECONDS = 300
DEFAULT_STALE_LOCK_SECONDS = 30 * 60


class WorkspaceLockTimeout(TimeoutError):
    pass


def _lock_timeout_seconds():
    try:
        return max(1, int(os.getenv("WORKSPACE_WRITE_LOCK_TIMEOUT_SECONDS", str(DEFAULT_LOCK_TIMEOUT_SECONDS))))
    except (TypeError, ValueError):
        return DEFAULT_LOCK_TIMEOUT_SECONDS


def _stale_lock_seconds():
    try:
        return max(30, int(os.getenv("WORKSPACE_WRITE_LOCK_STALE_SECONDS", str(DEFAULT_STALE_LOCK_SECONDS))))
    except (TypeError, ValueError):
        return DEFAULT_STALE_LOCK_SECONDS


def _lock_root():
    root = workspace_data_root() / ".locks"
    root.mkdir(parents=True, exist_ok=True)
    return root


@contextlib.contextmanager
def process_lock(path, timeout_seconds=2):
    """An OS-owned lock releases immediately if a local writer is interrupted."""
    from .user_account_service import _try_lock_file, _unlock_file

    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_seconds
    with path.open("a+b") as handle:
        while not _try_lock_file(handle):
            if time.monotonic() >= deadline:
                raise WorkspaceLockTimeout("Another worker is still processing this request.")
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock_file(handle)


@contextlib.contextmanager
def workspace_write_lock(name="imports", timeout_seconds=None, *, lock_root=None):
    lock_name = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in str(name or "imports"))
    root = _lock_root() if lock_root is None else Path(lock_root)
    root.mkdir(parents=True, exist_ok=True)
    lock_dir = root / f"{lock_name}.lock"
    owner_path = lock_dir / "owner.txt"
    timeout = _lock_timeout_seconds() if timeout_seconds is None else max(1, int(timeout_seconds))
    if lock_name == "pdf-publication":
        with process_lock(root / "pdf-publication.guard", timeout):
            yield root
        return
    stale_after = _stale_lock_seconds()
    owner = f"pid={os.getpid()} time={time.time():.3f}"
    started = time.monotonic()
    acquired = False

    while not acquired:
        try:
            lock_dir.mkdir()
            owner_path.write_text(owner, encoding="utf-8")
            acquired = True
            break
        except FileExistsError:
            try:
                age = time.time() - lock_dir.stat().st_mtime
            except OSError:
                age = 0
            if age > stale_after:
                try:
                    owner_path.unlink(missing_ok=True)
                    lock_dir.rmdir()
                    continue
                except OSError:
                    pass
            if time.monotonic() - started > timeout:
                raise WorkspaceLockTimeout(f"Timed out waiting for workspace write lock: {lock_name}")
            time.sleep(0.1)

    try:
        yield Path(lock_dir)
    finally:
        if acquired:
            try:
                owner_path.unlink(missing_ok=True)
                lock_dir.rmdir()
            except OSError:
                pass
