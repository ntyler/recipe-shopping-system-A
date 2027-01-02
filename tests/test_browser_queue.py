"""Exercise the browser queue without touching other pytest runs or launching Chrome."""

from contextlib import ExitStack
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

import browser_queue as queue
import pytest_queue
import run_queue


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
def private_runs(tmp_path, monkeypatch):
    # Simulate independent launches even inside the real outer pytest run.
    directory = tmp_path / "pytest"
    monkeypatch.setattr(run_queue, "queue_directory", lambda name: tmp_path / name)
    monkeypatch.delenv(run_queue.PYTEST_OWNER_ENV, raising=False)
    monkeypatch.delenv(run_queue.RUN_LIMIT_ENV, raising=False)
    yield directory
    assert not run_queue.queue_status(directory)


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


def test_shared_runner_waits_before_startup_and_releases_after_timeout(
    tmp_path, monkeypatch, launch, private_runs,
):
    import test_ingredient_image_lightbox as runner

    # Exercise the standalone runner, outside a pytest case's shared reservation.
    monkeypatch.setattr(queue, "_test_reservation", None)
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
        assert kwargs["env"][queue.PARENT_ENV] == str(os.getpid())
        raise subprocess.TimeoutExpired("browser", 17)

    # Exercise real test server startup without launching an actual browser.
    monkeypatch.setattr(run_queue, "time", SimpleNamespace(sleep=on_wait))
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
                patch.setattr(run_queue.time, "sleep", cancel)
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


def test_private_temp_cannot_split_the_queue(monkeypatch, tmp_path):
    original = queue._queue_dir()
    monkeypatch.setenv("TEMP", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(run_queue.tempfile, "tempdir", str(tmp_path))
    assert queue._queue_dir() == original


def test_status_omits_parameters_and_preserves_older_tickets(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "_queue_dir", lambda: tmp_path)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_preview.py::test_print[private] (call)")
    with queue.browser_slot():
        legacy = tmp_path / "00000000000000000002-1.ticket"
        legacy.touch()
        assert queue.queue_status() == [
            {"ticket": 1, "pid": os.getpid(), "state": "running",
             "test": "tests/test_preview.py::test_print"},
            {"ticket": 2, "state": "legacy"},
        ]
        assert legacy.exists()


def test_server_thread_and_browser_share_one_case(tmp_path, monkeypatch, browser_reservation):
    from PushShoppingList.services import recipe_extract_service as extract

    monkeypatch.setattr(queue, "_queue_dir", lambda: tmp_path)
    calls = []

    def fake_driver(options):
        calls.append(queue.queue_status())

    monkeypatch.setattr(extract, "create_selenium_managed_chrome_driver", fake_driver)
    assert not browser_reservation.reserved
    # Simulate a Flask endpoint invoked with no Playwright client.
    extract.create_headless_chrome_driver(prefer_undetected=False)
    assert browser_reservation.reserved
    with queue.browser_scenario():
        worker = threading.Thread(target=extract.create_headless_chrome_driver,
                                  kwargs={"prefer_undetected": False})
        worker.start()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert len(calls) == 2 and calls[0] == calls[1]
    assert len(calls[0]) == 1 and calls[0][0]["state"] == "running"


def test_direct_node_joins_python_queue_once(tmp_path, launch, monkeypatch, private_runs):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required")
    # Run the real Node gate with a tiny fake module and a private queue.
    tests = Path(__file__).resolve().parent
    folder = tmp_path / "browser"
    folder.mkdir()
    shutil.copy(tests / "browser" / "queued_playwright.cjs", folder)
    (tmp_path / "browser_queue.py").write_text(
        f"import sys\nsys.path.insert(0, {str(tests)!r})\n"
        "import browser_queue as q\nfrom pathlib import Path\n"
        "q._queue_dir = lambda: Path(__file__).parent / 'queue'\n"
        "q.run_queue.queue_directory = lambda name: Path(__file__).parent / 'pytest'\n"
        "sys.exit(q.main(sys.argv[1:]))\n"
    )
    scenario = folder / "example.cjs"
    scenario.write_text(
        "const fs = require('./queued_playwright.cjs')(process.argv[1]);\n"
        "console.log(fs.readFileSync(0, 'utf8')); process.exitCode = 7;\n"
    )
    monkeypatch.setattr(queue, "_queue_dir", lambda: tmp_path / "queue")
    monkeypatch.setenv(queue.PARENT_ENV, "999999999")  # stale inherited marker
    monkeypatch.delenv(queue.LIMIT_ENV, raising=False)
    first, release, _ = launch("older-browser")
    first("started")

    def wait_for_pair(directory):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and child.poll() is None:
            rows = run_queue.queue_status(directory)
            if [row["state"] for row in rows] == ["running", "waiting"]:
                return rows
            time.sleep(0.05)
        pytest.fail(f"Expected one running and one waiting in {directory}")

    with ExitStack() as stack, ExitStack() as holder:
        holder.enter_context(pytest_queue.pytest_slot("collecting"))
        env = dict(os.environ, AI_PANTRY_PYTEST_OWNER="999999999")
        child = stack.enter_context(subprocess.Popen(
            [node, str(scenario), "node:fs"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        ))
        try:
            rows = wait_for_pair(private_runs)
            assert [r["test"] for r in rows] == ["collecting", "Browser - example.cjs"]
            assert len(queue.queue_status()) == 1
            holder.close()
            browser = wait_for_pair(queue._queue_dir())[1]
            assert browser["test"] == "example.cjs"
            assert browser["pid"] == rows[1]["pid"]
            assert [r["state"] for r in pytest_queue.queue_status()] == ["running"]
        finally:
            release()
        out, err = child.communicate("input survives the wait", timeout=30)
        assert child.returncode == 7, err
        assert out.strip() == "input survives the wait"
    assert not queue.queue_status()


def _browser_child(tmp_path):
    code = """
from pathlib import Path
import browser_queue as q, sys
q.run_queue.queue_directory = lambda name: Path(sys.argv[1]) / name
with q.browser_scenario("child"):
    assert len(q.queue_status()) == 1
    rows = q.run_queue.queue_status(Path(sys.argv[1]) / "pytest")
    assert len(rows) == 1
    print(rows[0]["test"])
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)], cwd=Path(__file__).parent,
        text=True, capture_output=True, timeout=20, check=True,
    )
    return result.stdout.strip()


def test_browser_subprocess_reuses_active_controller(tmp_path, monkeypatch, private_runs):
    monkeypatch.setenv(run_queue.PYTEST_OWNER_ENV, "previous")
    with pytest_queue.pytest_slot("controller"):
        assert _browser_child(tmp_path) == "controller"
    assert os.environ[run_queue.PYTEST_OWNER_ENV] == "previous"


def test_crashed_controller_cannot_lend_an_unlocked_ticket(tmp_path, monkeypatch, private_runs):
    monkeypatch.setenv(run_queue.PYTEST_OWNER_ENV, "1234")
    private_runs.mkdir()
    abandoned = private_runs / "00000000000000000001-1.ticket"
    abandoned.write_bytes(b'\x00{"pid":1234,"state":"running","test":"old"}')
    assert _browser_child(tmp_path) == "Browser - child"
    assert not queue.queue_status()


def test_one_off_command_returns_its_exit_code_and_cleans_up(tmp_path, monkeypatch, private_runs):
    monkeypatch.setattr(queue, "_queue_dir", lambda: tmp_path)
    monkeypatch.setattr(queue, "_test_reservation", None)
    result = queue.run_browser_command(
        [sys.executable, "-c", "import os,sys; print(os.environ['AI_PANTRY_BROWSER_QUEUE_PARENT']); sys.exit(3)"],
        text=True, capture_output=True, timeout=20,
    )
    assert int(result.stdout) == os.getpid()
    assert result.returncode == 3
    assert not queue.queue_status()


def test_repository_browser_launchers_use_the_queue():
    """Catch new direct Playwright imports and inline browser subprocesses."""
    root = Path(__file__).resolve().parents[1]
    launch = re.compile(r"\.(?:launch|launchPersistentContext|launch_persistent_context)\s*\(")
    bypass = []
    for directory in ("tests", "scripts", "tools"):
        for path in (root / directory).rglob("*"):
            if path.suffix not in {".cjs", ".mjs", ".js", ".py"} or "node_modules" in path.parts:
                continue
            source = path.read_text(encoding="utf-8-sig")
            if path.suffix == ".py":
                if not (launch.search(source) or "AI_PANTRY_PLAYWRIGHT_MODULE" in source
                        or re.search(r"webdriver\.(?:Chrome|Edge|Firefox)\s*\(", source)):
                    continue
                if "run_browser_command(" in source or "@browser_scenario()" in source:
                    continue
                if "run_browser(" in source and "subprocess.run(" not in source:
                    continue
            elif not launch.search(source) or "queued_playwright.cjs" in source:
                continue
            bypass.append(str(path.relative_to(root)))
    assert not bypass, f"Use the queued browser helpers in {bypass}"
