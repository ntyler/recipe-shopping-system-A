"""Admit one AI Pantry pytest invocation before collecting its tests."""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sys

import pytest

import run_queue


LIMIT_ENV = run_queue.RUN_LIMIT_ENV
_admitted = ContextVar("pytest_run_admitted", default=False)


def use_controller_slot():
    """Mark a dedicated child of an already admitted offline test runner."""
    _admitted.set(True)


def _queue_dir():
    return run_queue.queue_directory("pytest")


def queue_status():
    return run_queue.queue_status(_queue_dir())


@contextmanager
def pytest_slot(label):
    with run_queue.run_slot(_queue_dir(), kind="Pytest run", label=label):
        # Browser helpers started as subprocesses cannot see the pytest fixture.
        key = run_queue.PYTEST_OWNER_ENV
        previous = os.environ.get(key)
        os.environ[key] = str(os.getpid())
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def _label(config):
    # Keep file names only. Node parameters and option values may contain private data.
    names = [Path(str(target).split("::", 1)[0]).name for target in config.args]
    names = [name for name in names if name.endswith(".py")]
    if not names:
        return "pytest"
    return names[0] if len(names) == 1 else f"{names[0]} (+{len(names) - 1} more)"


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Workers and nested pytest.main() calls share their controller's slot.
    if _admitted.get() or hasattr(config, "workerinput") or config.getoption("help", default=False):
        return

    # This also runs on collection errors, interrupted sessions and failed setup.
    stack = ExitStack()
    config.add_cleanup(stack.close)
    try:
        stack.enter_context(pytest_slot(_label(config)))
    except ValueError as exc:
        raise pytest.UsageError(str(exc)) from exc
    stack.callback(_admitted.reset, _admitted.set(True))


if __name__ == "__main__":
    if sys.argv[1:] != ["--status"]:
        sys.exit("Usage: python tests/pytest_queue.py --status")
    print(json.dumps(queue_status(), indent=2))
