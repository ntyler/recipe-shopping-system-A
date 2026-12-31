"""Choose the Windows app interpreter before importing application dependencies."""

import os
import sys
from pathlib import Path


PROJECT_PYTHON = Path(__file__).resolve().parent / ".venv" / "Scripts" / "python.exe"
LEGACY_PYTHON = Path(r"C:\Python39\python.exe")


def required_python():
    override = os.getenv("SHOPPING_APP_PYTHON_EXE")
    if override:
        return Path(override)
    return PROJECT_PYTHON if PROJECT_PYTHON.is_file() else LEGACY_PYTHON


def enforce_required_python_runtime(script):
    if os.getenv("SHOPPING_APP_ALLOW_ANY_PYTHON", "").strip().lower() in {"1", "true", "yes"}:
        return

    target = required_python()
    if not target.is_file():
        raise SystemExit(f"Required Python executable not found: {target}")
    if Path(sys.executable).resolve() == target.resolve():
        return

    print(f"[startup] Re-executing {Path(script).name} with required Python: {target}", flush=True)
    os.execv(str(target), [str(target), str(Path(script).resolve()), *sys.argv[1:]])
