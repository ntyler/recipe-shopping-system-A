# AI Pantry tests

Run pytest normally. Pytest and standalone browser checks share one run slot by default. A queued process starts automatically when its turn arrives. Inspect it with `python tests/pytest_queue.py --status` and leave other jobs and tickets in place.

## Browser tests

Use the shared browser queue for every automated browser check, including temporary QA scripts and screenshots.

- Run pytest normally. Use the shared `run_browser` helper and `tests/browser/queued_playwright.cjs` for new scenarios.
- For a standalone script that starts a browser itself, run `python tests/browser_queue.py -- node path/to/script.mjs` from the repository root, or use `run_browser_command` from `tests/browser_queue.py` in Python. Wrap the actual browser launch only once.
- A standalone check joins the browser queue after run admission. Inspect browser slots with `python tests/browser_queue.py --status`. Leave running jobs and their tickets alone.

See “Automated browser tests” in README.md for the helper interfaces.
