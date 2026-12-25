"""Local-only dependencies for the Phase 2F.2 standalone tools."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent

# Phase 2F.1 installs an offline audit hook before loading the manifest and
# compiles the exact allowlisted functions without importing the application.
sys.path.insert(0, str(BASE / "phase2f1"))
import isolated as frozen
import diagnostics as previous

exp = frozen.exp
worker = frozen.worker
require_schema = previous.conforms
