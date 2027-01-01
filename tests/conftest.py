"""Repository-wide deterministic Flask session configuration for tests."""

from contextlib import ExitStack
from functools import wraps
import os

import pytest

import browser_queue
from pytest_queue import pytest_configure

os.environ["SHOPPING_APP_ENV"] = "testing"
# Keep imports and ranking tests offline even if the shell or .env has a real key.
# Tests exercising the provider install their own stub key and client.
os.environ["OPENAI_API_KEY"] = ""
os.environ["SHOPPING_APP_SECRET_KEY"] = (
    "tests-only-deterministic-session-signing-key-2026-08-04"
)


@pytest.fixture
def firebase_web_config_stub(monkeypatch):
    """Pair the browser's mocked Firebase SDK with a local test configuration."""
    from PushShoppingList.routes import main_routes

    monkeypatch.setattr(main_routes, "firebase_web_config", lambda: {
        "appId": "test", "apiKey": "test", "authDomain": "example.test", "projectId": "test",
    })


@pytest.fixture(autouse=True)
def isolate_recipe_master_database(monkeypatch, tmp_path):
    """Never let a test touch the live recipe master SQLite database."""
    from PushShoppingList.services import recipe_master_data_service

    monkeypatch.delenv("SHOPPING_APP_RECIPE_MASTER_DB", raising=False)
    monkeypatch.setattr(
        recipe_master_data_service,
        "RECIPE_MASTER_DB_PATH",
        tmp_path / "recipe_master.sqlite3",
    )


@pytest.fixture(autouse=True)
def browser_reservation(monkeypatch):
    # Some Flask endpoints render thumbnails or PDFs through Selenium even
    # when the test uses only a Flask test client. Reserve on first use.
    from PushShoppingList.services import recipe_extract_service as extract

    with ExitStack() as stack:
        reservation = browser_queue.BrowserReservation(stack)
        monkeypatch.setattr(browser_queue, "_test_reservation", reservation)
        create_driver = extract.create_headless_chrome_driver

        @wraps(create_driver)
        def queued_driver(*args, **kwargs):
            reservation.reserve()
            return create_driver(*args, **kwargs)

        monkeypatch.setattr(extract, "create_headless_chrome_driver", queued_driver)
        yield reservation
