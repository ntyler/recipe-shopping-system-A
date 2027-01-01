"""Exercise the browser queue without touching other pytest runs or launching Chrome."""

from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import browser_queue as queue


# Use independent interpreters, as in two terminals or pytest workers.
WORKER = """
import os, sys
from pathlib import Path
import browser_queue as queue

queue._queue_dir = lambda: Path(sys.argv[1])
with queue.browser_slot():
    print("started", flush=True)
    if sys.stdin.readline().strip() == "crash":
        os._exit(17)
"""


@pytest.fixture
def launch(tmp_path):
    children = []
    with ExitStack() as stack:
        def start(name, limit=None):
            env = os.environ.copy()
            env.pop(queue.LIMIT_ENV, None)
            if limit is not None:
                env[queue.LIMIT_ENV] = str(limit)
            log = tmp_path / f"{name}.log"
            output = stack.enter_context(log.open("w"))
            child = stack.enter_context(subprocess.Popen(
                [sys.executable, "-u", "-c", WORKER, str(tmp_path / "queue")],
                cwd=Path(__file__).parent, env=env, stdin=subprocess.PIPE,
                stdout=output, stderr=subprocess.STDOUT, text=True,
            ))
            children.append(child)

            def expect(message):
                deadline = time.monotonic() + 45
                while message not in log.read_text():
                    if child.poll() is not None or time.monotonic() >= deadline:
                        pytest.fail(f"{name} expected {message}: {log.read_text()}")
                    time.sleep(0.05)

            def finish(action="done"):
                child.stdin.write(action + "\n")
                child.stdin.flush()
                assert child.wait(timeout=45) == (17 if action == "crash" else 0)

            return expect, finish, log

        yield start
        # Signal every worker before waiting for any, even on assertion failure.
        for child in children:
            child.stdin.close()


def test_independent_runs_wait_in_submission_order(launch):
    first, release_first, _ = launch("first")
    first("started")
    second, release_second, second_log = launch("second")
    second("queued")
    third, release_third, third_log = launch("third")
    third("2 ahead")
    assert "started" not in second_log.read_text()
    release_first()
    second("started")
    assert "started" not in third_log.read_text()
    release_second()
    third("started")
    release_third()


def test_configured_capacity_and_crash_recovery(launch):
    first, release_first, _ = launch("first", 2)
    first("started")
    second, release_second, _ = launch("second", 2)
    second("started")
    third, release_third, _ = launch("third", 2)
    third("queued")
    release_second("crash")
    third("started")
    release_first()
    release_third()


def test_larger_limit_does_not_bypass_existing_job(launch):
    first, release_first, _ = launch("first")
    first("started")
    second, release_second, _ = launch("second", 3)
    second("queued")
    release_first()
    second("started")
    release_second()


def test_shared_runner_waits_before_startup_and_releases_after_timeout(tmp_path, monkeypatch, launch):
    import test_ingredient_image_lightbox as runner

    directory = tmp_path / "queue"
    monkeypatch.setattr(queue, "_queue_dir", lambda: directory)
    monkeypatch.delenv(queue.LIMIT_ENV, raising=False)
    first, release, _ = launch("holder")
    first("started")
    events = []

    def on_wait(_):
        assert not events
        events.append("queued")
        release()

    make_server = runner.make_server

    def start_server(*args, **kwargs):
        events.append("server")
        return make_server(*args, **kwargs)

    def run(*args, **kwargs):
        events.append("browser")
        assert kwargs["timeout"] == 17
        raise subprocess.TimeoutExpired("browser", 17)

    # Exercise real test server startup without launching an actual browser.
    monkeypatch.setattr(queue, "time", SimpleNamespace(sleep=on_wait))
    monkeypatch.setattr(runner, "make_server", start_server)
    monkeypatch.setattr(runner, "playwright_runtime", lambda: ("node", "playwright"))
    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=run))
    with pytest.raises(subprocess.TimeoutExpired):
        runner.run_browser(lambda *_: [], "", {}, timeout=17)
    assert events == ["queued", "server", "browser"]
    assert not list(directory.glob("*.ticket"))


def test_failure_and_cancelled_waiter_release_tickets(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "_queue_dir", lambda: tmp_path)
    monkeypatch.delenv(queue.LIMIT_ENV, raising=False)

    def cancel(_):
        raise KeyboardInterrupt

    with pytest.raises(subprocess.TimeoutExpired):
        with queue.browser_slot():
            with monkeypatch.context() as patch:
                patch.setattr(queue.time, "sleep", cancel)
                with pytest.raises(KeyboardInterrupt), queue.browser_slot():
                    pytest.fail("Waiting browser started early")
            assert len(list(tmp_path.glob("*.ticket"))) == 1
            raise subprocess.TimeoutExpired("browser", 1)
    assert not list(tmp_path.glob("*.ticket"))


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_invalid_limit_never_launches_a_browser(monkeypatch, value):
    monkeypatch.setenv(queue.LIMIT_ENV, value)
    with pytest.raises(ValueError, match=queue.LIMIT_ENV), queue.browser_slot():
        pytest.fail("Invalid capacity was accepted")
