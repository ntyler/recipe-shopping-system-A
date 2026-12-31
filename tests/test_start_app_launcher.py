from pathlib import Path

import app_runtime


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "start_app.bat"


def test_runtime_prefers_project_venv_unless_overridden(monkeypatch, tmp_path):
    project = tmp_path / "project" / "python.exe"
    monkeypatch.setattr(app_runtime, "PROJECT_PYTHON", project)
    monkeypatch.delenv("SHOPPING_APP_PYTHON_EXE", raising=False)
    assert app_runtime.required_python() == app_runtime.LEGACY_PYTHON
    project.parent.mkdir()
    project.touch()
    assert app_runtime.required_python() == project
    override = tmp_path / "other python.exe"
    monkeypatch.setenv("SHOPPING_APP_PYTHON_EXE", str(override))
    assert app_runtime.required_python() == override


def test_runtime_relaunches_once_and_respects_opt_out(monkeypatch, tmp_path):
    target = tmp_path / "python.exe"
    target.touch()
    monkeypatch.setenv("SHOPPING_APP_PYTHON_EXE", str(target))
    monkeypatch.delenv("SHOPPING_APP_ALLOW_ANY_PYTHON", raising=False)
    script = tmp_path / "worker.py"
    calls = []
    monkeypatch.setattr(app_runtime.os, "execv", lambda exe, args: calls.append((exe, args)))
    monkeypatch.setattr(app_runtime.sys, "argv", [str(script), "--example"])
    app_runtime.enforce_required_python_runtime(script)
    monkeypatch.setenv("SHOPPING_APP_ALLOW_ANY_PYTHON", "1")
    app_runtime.enforce_required_python_runtime(script)
    monkeypatch.delenv("SHOPPING_APP_ALLOW_ANY_PYTHON")
    monkeypatch.setattr(app_runtime.sys, "executable", str(target))
    app_runtime.enforce_required_python_runtime(script)
    assert calls == [(str(target), [str(target), str(script.resolve()), "--example"])]


def test_batch_prefers_project_before_legacy_python():
    script = LAUNCHER.read_text(encoding="utf-8")
    local = r'if not defined SHOPPING_APP_PYTHON_EXE if exist "%~dp0.venv\Scripts\python.exe"'
    legacy = r'if not defined SHOPPING_APP_PYTHON_EXE set "SHOPPING_APP_PYTHON_EXE=C:\Python39\python.exe"'
    assert script.index(local) < script.index(legacy) < script.index("call local_env.bat")


def test_launcher_can_skip_only_automatic_browser_opening():
    script = LAUNCHER.read_text(encoding="utf-8")
    normalized = script.replace("\r\n", "\n")

    load_setting = "call :load_user_env SHOPPING_APP_OPEN_BROWSER"
    load_local_env = "if exist local_env.bat call local_env.bat"
    false_guard = 'if /I "%SHOPPING_APP_OPEN_BROWSER%"=="false" goto :skip_open_browser'
    browser_command = "start http://127.0.0.1:%SHOPPING_APP_PORT%"
    skip_label = ":skip_open_browser"
    python_check = 'if not exist "%SHOPPING_APP_PYTHON_EXE%" ('
    python_start = '"%SHOPPING_APP_PYTHON_EXE%" app.py'

    assert normalized.count(browser_command) == 1
    assert normalized.count(false_guard) == 1
    assert normalized.count(skip_label) == 2  # guard target plus label definition
    assert normalized.index(load_setting) < normalized.index(load_local_env)
    assert normalized.index(load_local_env) < normalized.index(false_guard)
    assert normalized.index(false_guard) < normalized.index(browser_command)
    assert normalized.index(browser_command) < normalized.index("\n:skip_open_browser\n")
    assert normalized.index("\n:skip_open_browser\n") < normalized.index(python_check)
    assert normalized.index(python_check) < normalized.index(python_start)


def test_launcher_preserves_default_browser_and_python_start_paths():
    lines = [line.strip() for line in LAUNCHER.read_text(encoding="utf-8").splitlines()]

    guard_index = lines.index(
        'if /I "%SHOPPING_APP_OPEN_BROWSER%"=="false" goto :skip_open_browser'
    )
    browser_index = lines.index("start http://127.0.0.1:%SHOPPING_APP_PORT%")
    skip_index = lines.index(":skip_open_browser")
    python_index = lines.index('"%SHOPPING_APP_PYTHON_EXE%" app.py')

    # With the setting absent (the default), the exact-false jump is not taken,
    # so the existing browser command remains on the path to the Python start.
    assert guard_index + 1 == browser_index
    assert browser_index + 1 == skip_index
    assert skip_index < python_index
