"""FIFO admission for local browser tests across independent pytest processes."""

from contextlib import contextmanager
import errno
import os
from pathlib import Path
import sys
import tempfile
import time


LIMIT_ENV = "AI_PANTRY_BROWSER_TEST_LIMIT"


def _queue_dir():
    # Share a queue across checkouts and workers, independent of pytest's tmp_path.
    user = os.getuid() if hasattr(os, "getuid") else "local"
    return Path(tempfile.gettempdir()) / f"ai-pantry-browser-tests-{user}"


def _try_lock(handle):
    """The kernel releases ownership on close or process death, even after a crash."""
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True


@contextmanager
def _guard(directory):
    # Only serialize bookkeeping. Never sleep for a slot or run a test under this lock.
    with (directory / "queue.lock").open("a+b") as handle:
        while not _try_lock(handle):
            time.sleep(0.05)
        yield


def _still_present(ticket):
    try:
        with ticket.open("r+b") as handle:
            if not _try_lock(handle):
                return True
    except FileNotFoundError:
        return False
    # The owner crashed or was cancelled. A long-running live test keeps its lock.
    ticket.unlink()
    return False


@contextmanager
def browser_slot():
    """Reserve capacity before starting a test server, browser or scenario timeout."""
    try:
        limit = int(os.environ.get(LIMIT_ENV, "1"))
        if limit < 1:
            raise ValueError
    except ValueError:
        raise ValueError(f"{LIMIT_ENV} must be a positive integer") from None

    directory = _queue_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _guard(directory):
        ahead = sorted(directory.glob("*.ticket"))
        sequence = int(ahead[-1].stem.split("-")[0]) + 1 if ahead else 1
        ticket = directory / f"{sequence:020d}-{limit}.ticket"
        owner = ticket.open("x+b")
        if not _try_lock(owner):
            owner.close()
            raise RuntimeError(f"Could not lock new browser test ticket {ticket}")

    try:
        waiting = False
        capacity = limit
        while ahead:
            with _guard(directory):
                # At the default limit only the oldest live ticket matters. Avoid
                # probing every waiting process on every poll of a long queue.
                if waiting and limit == 1 and _still_present(ahead[0]):
                    continue_waiting = True
                else:
                    ahead = [path for path in ahead if _still_present(path)]
                    # A new shell cannot bypass an earlier job's lower limit.
                    capacity = min([limit] + [int(path.stem.split("-")[1]) for path in ahead])
                    continue_waiting = len(ahead) >= capacity
            if not continue_waiting:
                break
            if not waiting:
                print(f"Browser test queued ({len(ahead)} ahead, limit {capacity})",
                      file=sys.stderr, flush=True)
                waiting = True
            time.sleep(0.25)
        yield
    finally:
        with _guard(directory):
            owner.close()
            ticket.unlink()
