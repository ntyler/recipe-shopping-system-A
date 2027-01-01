"""FIFO admission shared by pytest, standalone browser scenarios and QA scripts."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import run_queue


LIMIT_ENV = "AI_PANTRY_BROWSER_TEST_LIMIT"
PARENT_ENV = "AI_PANTRY_BROWSER_QUEUE_PARENT"


def _queue_dir():
    return run_queue.queue_directory("browser-tests")


def queue_status():
    return run_queue.queue_status(_queue_dir())


@contextmanager
def browser_slot(label=None):
    """Reserve capacity before starting a test server, browser or scenario timeout."""
    # Omit parameters, options, URLs, cookies and the rest of the command line.
    current = os.environ.get("PYTEST_CURRENT_TEST", "").split("[")[0].split(" (")[0]
    label = label or current or Path(sys.argv[0]).name or "Python"
    with run_queue.reserve(_queue_dir(), limit_env=LIMIT_ENV, kind="Browser test", label=label):
        yield


class BrowserReservation:
    """One pytest case may launch a client and render PDFs on Flask threads."""

    def __init__(self, stack):
        self.stack = stack
        self.lock = threading.Lock()
        self.reserved = False

    def reserve(self, label=None):
        with self.lock:
            if not self.reserved:
                self.stack.enter_context(browser_slot(label))
                self.reserved = True


_test_reservation = None


@contextmanager
def browser_scenario(label=None):
    """Share one reservation within a pytest case, including server threads."""
    if _test_reservation is None:
        with browser_slot(label):
            yield
    else:
        _test_reservation.reserve(label)
        yield


def browser_env():
    """Pass admission to the immediate Node child without changing the global environment."""
    # Inline scenarios (node -e) resolve relative imports from the current directory.
    gate = Path(__file__).resolve().parent / "browser" / "queued_playwright.cjs"
    return {**os.environ, PARENT_ENV: str(os.getpid()), "AI_PANTRY_BROWSER_GATE": str(gate)}


def run_browser_command(args, **options):
    """Run a one-off browser check. Its timeout starts only after admission."""
    label = Path(args[0]).name
    if len(args) > 1 and str(args[1]).endswith((".js", ".mjs", ".cjs", ".py")):
        label = Path(args[1]).name
    with browser_scenario(label):
        return subprocess.run(args, env=browser_env(), **options)


def main(args):
    if args == ["--status"]:
        print(json.dumps(queue_status(), indent=2))
        return 0
    if args[:1] == ["--"]:
        args = args[1:]
    if not args:
        sys.exit("Usage: browser_queue.py --status | -- COMMAND [ARG ...]")
    return run_browser_command(args).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
