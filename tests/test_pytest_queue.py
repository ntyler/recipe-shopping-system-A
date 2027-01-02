"""Exercise real pytest invocations against an isolated queue, never the live one."""

from contextlib import ExitStack
from contextvars import Context
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import browser_queue
import pytest_queue
import run_queue


@pytest.fixture
def private_queue(tmp_path, monkeypatch):
    queue_dir = tmp_path / "tickets"
    monkeypatch.setattr(pytest_queue, "_queue_dir", lambda: queue_dir)
    monkeypatch.delenv(pytest_queue.LIMIT_ENV, raising=False)
    return queue_dir


def test_new_sessions_wait_before_collection_and_release_on_error(tmp_path, private_queue):
    # Use the same hook as tests/conftest.py, without importing the Flask fixtures.
    tests = Path(__file__).resolve().parent
    (tmp_path / "conftest.py").write_text(
        f"import sys\nsys.path.insert(0, {str(tests)!r})\n"
        "from pathlib import Path\nimport pytest_queue\n"
        "from pytest_queue import pytest_configure\n"
        "pytest_queue._queue_dir = lambda: Path(__file__).parent / 'tickets'\n"
    )
    (tmp_path / "test_probe.py").write_text(
        "import os, time\nfrom pathlib import Path\n"
        "name = os.environ['PROBE_NAME']\n"
        "Path(name + '.collected').touch()\n"
        "if name == 'broken': raise RuntimeError('expected collection failure')\n"
        "def test_probe():\n"
        "    deadline = time.monotonic() + 60\n"
        "    while not Path(name + '.release').exists():\n"
        "        assert time.monotonic() < deadline\n"
        "        time.sleep(0.05)\n"
    )

    def wait_for(condition, process, log):
        deadline = time.monotonic() + 45
        while not condition():
            if process.poll() is not None or time.monotonic() >= deadline:
                pytest.fail(log.read_text())
            time.sleep(0.05)

    # Release all probes before waiting for any child if an assertion fails.
    with ExitStack() as stack, ExitStack() as releases:
        def start(name):
            env = dict(os.environ, PROBE_NAME=name, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
            for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_CURRENT_TEST"):
                env.pop(key, None)
            log = tmp_path / (name + ".log")
            out = stack.enter_context(log.open("w"))
            process = stack.enter_context(subprocess.Popen(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_probe.py"],
                cwd=tmp_path, env=env, stdout=out, stderr=subprocess.STDOUT,
            ))
            releases.callback((tmp_path / (name + ".release")).touch)
            return process, log

        first, first_log = start("first")
        wait_for((tmp_path / "first.collected").exists, first, first_log)
        broken, broken_log = start("broken")
        wait_for(lambda: "Pytest run queued" in broken_log.read_text(), broken, broken_log)
        last, last_log = start("last")
        wait_for(lambda: "2 ahead" in last_log.read_text(), last, last_log)

        assert [row["state"] for row in pytest_queue.queue_status()] == ["running", "waiting", "waiting"]
        assert not (tmp_path / "broken.collected").exists()
        assert not (tmp_path / "last.collected").exists()
        (tmp_path / "first.release").touch()
        assert first.wait(timeout=45) == 0
        assert broken.wait(timeout=45) == pytest.ExitCode.INTERRUPTED
        assert "expected collection failure" in broken_log.read_text()
        wait_for((tmp_path / "last.collected").exists, last, last_log)
        assert [row["state"] for row in pytest_queue.queue_status()] == ["running"]
        (tmp_path / "last.release").touch()
        assert last.wait(timeout=45) == 0
    assert not pytest_queue.queue_status()


def test_configured_capacity_is_independent_of_the_browser_queue(tmp_path, monkeypatch, private_queue):
    monkeypatch.setattr(browser_queue, "_queue_dir", lambda: tmp_path / "browsers")
    monkeypatch.setenv(pytest_queue.LIMIT_ENV, "2")
    with pytest_queue.pytest_slot("first"), pytest_queue.pytest_slot("second"):
        with browser_queue.browser_slot("client"):
            assert [row["test"] for row in pytest_queue.queue_status()] == ["first", "second"]
            assert [row["test"] for row in browser_queue.queue_status()] == ["client"]
    assert not pytest_queue.queue_status() and not browser_queue.queue_status()


def test_waiters_back_off_without_slowing_the_front_of_the_queue():
    assert run_queue._poll_delay(1, 1) == run_queue._poll_delay(2, 2) == 0.25
    assert run_queue._poll_delay(2, 1) == 0.5
    assert run_queue._poll_delay(12, 1) == 1.25


def test_xdist_worker_uses_the_controller_ticket(private_queue):
    Context().run(pytest_queue.pytest_configure, SimpleNamespace(workerinput={"workerid": "gw0"}))
    assert not private_queue.exists()


def test_label_omits_arguments_and_parameters():
    config = SimpleNamespace(args=["dir/test_one.py::test_case[private]", "dir/test_two.py"])
    assert pytest_queue._label(config) == "test_one.py (+1 more)"


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_invalid_run_limit_is_a_usage_error(value, private_queue, monkeypatch):
    monkeypatch.setenv(pytest_queue.LIMIT_ENV, value)
    with ExitStack() as stack:
        config = SimpleNamespace(args=[], add_cleanup=stack.callback, getoption=lambda *a, **kw: False)
        with pytest.raises(pytest.UsageError, match=pytest_queue.LIMIT_ENV):
            Context().run(pytest_queue.pytest_configure, config)
    assert not private_queue.exists()
