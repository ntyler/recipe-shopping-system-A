import io
import sys

import pytest

import worker
from PushShoppingList.services.recipe_edit_service import log_recipe_category_inference


@pytest.mark.parametrize("errors", ["strict", "surrogateescape"])
def test_worker_can_log_menu_categories_to_a_windows_pipe(monkeypatch, errors):
    pipe = io.BytesIO()
    stream = io.TextIOWrapper(pipe, encoding="cp1252", errors=errors, write_through=True)
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", stream)
        worker.configure_worker_logging()
        log_recipe_category_inference("Café", "recipe_import:all", {}, {"category": "🥪 Lunch"}, ["category"])
    output = pipe.getvalue().decode("cp1252")
    assert "Café" in output
    assert r"\U0001f96a Lunch" in output
