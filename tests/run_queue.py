"""Cross-process FIFO tickets for local test runs and browser scenarios."""

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import time


RUN_LIMIT_ENV = "AI_PANTRY_PYTEST_LIMIT"
PYTEST_OWNER_ENV = "AI_PANTRY_PYTEST_OWNER"


def queue_directory(name):
    # A worker with a private TEMP/TMPDIR still competes for this user's CPU.
    # Keep the original directory on standard installs so upgrades join live runs.
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "Temp" / f"ai-pantry-{name}-local"
    user = os.getuid() if hasattr(os, "getuid") else "local"
    base = Path("/tmp") if os.name == "posix" else Path(tempfile.gettempdir())
    return base / f"ai-pantry-{name}-{user}"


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


def _describe(owner, state, label):
    # Byte zero is locked on Windows. Never read or write it for diagnostics.
    owner.seek(1)
    owner.write(json.dumps({"pid": os.getpid(), "state": state, "test": label}).encode())
    owner.truncate()
    owner.flush()


def queue_status(directory, *, live_only=False):
    """Inspect the queue without reaping or modifying another run's tickets."""
    if not directory.exists():
        return []
    rows = []
    with _guard(directory):
        for ticket in sorted(directory.glob("*.ticket")):
            with ticket.open("r+b" if live_only else "rb") as stream:
                # A crashed controller may have left a 'running' row on disk.
                # Successful acquisition means no process still owns the slot.
                if live_only and _try_lock(stream):
                    continue
                stream.seek(1)
                data = stream.read()
            try:
                row = json.loads(data) if data else {"state": "legacy"}
            except ValueError:
                row = {"state": "unknown"}
            rows.append({"ticket": int(ticket.stem.split("-")[0]), **row})
    return rows


def run_slot(directory, *, kind, label):
    """Use the existing pytest FIFO for all top-level test jobs."""
    return reserve(directory, limit_env=RUN_LIMIT_ENV, kind=kind, label=label)


def _poll_delay(ahead, capacity):
    # Keep the next handoff fast. Jobs farther back need fewer lock/file probes.
    return min(1.25, 0.25 * max(1, ahead - capacity + 1))


@contextmanager
def reserve(directory, *, limit_env, kind, label):
    """Reserve one place, releasing it on normal exit, error or cancellation."""
    try:
        limit = int(os.environ.get(limit_env, "1"))
        if limit < 1:
            raise ValueError
    except ValueError:
        raise ValueError(f"{limit_env} must be a positive integer") from None

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _guard(directory):
        ahead = sorted(directory.glob("*.ticket"))
        sequence = int(ahead[-1].stem.split("-")[0]) + 1 if ahead else 1
        ticket = directory / f"{sequence:020d}-{limit}.ticket"
        owner = ticket.open("x+b")
        try:
            if not _try_lock(owner):
                raise RuntimeError(f"Could not lock new {kind} ticket {ticket}")
            _describe(owner, "waiting" if ahead else "running", label)
        except BaseException:
            owner.close()
            ticket.unlink()
            raise

    try:
        if not ahead:
            yield
            return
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
                print(f"{kind} queued ({len(ahead)} ahead, limit {capacity})",
                      file=sys.stderr, flush=True)
                waiting = True
            time.sleep(_poll_delay(len(ahead), capacity))
        with _guard(directory):
            _describe(owner, "running", label)
        yield
    finally:
        with _guard(directory):
            owner.close()
            ticket.unlink()
