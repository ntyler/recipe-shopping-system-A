"""Drink prompts stay distinct from food, step, and equipment prompts."""
import pytest

from PushShoppingList.services import beverage_images
from PushShoppingList.services import recipe_edit_service as editor


@pytest.mark.parametrize("title, features", [
    ("Orange", ("orange", "glass")),
    ("Coconut Juice", ("coconut", "straw")),
    ("Bubble Tea", ("tapioca", "straw")),
    ("Vietnamese Ice Tea", ("amber", "ice cubes")),
    ("Thai Ice Tea", ("milk", "orange")),
    ("Hot Tea", ("steaming", "cup")),
    ("Vietnamese Hot Coffee", ("coffee", "steaming")),
    ("Diet Coke", ("cola", "ice")),
    ("Sprite", ("lemon", "lime")),
    ("MRP", ("glass", "beverage")),
])
def test_drink_cover_prompts(title, features):
    prompt = editor.build_recipe_cover_image_prompt({"menu_section": "Beverage"}, title).lower()
    assert all(word in prompt for word in features)
    assert "plated" not in prompt and "ready to eat" not in prompt
    assert "eye level" in prompt


@pytest.mark.parametrize("name", ["Green Tea Ice Cream", "Coffee Cake", "Orange Chicken", "Orange", "Milk Tea Pudding"])
def test_food_titles_keep_their_food_prompt(name):
    prompt = editor.build_recipe_cover_image_prompt({"menu_section": "Dessert"}, name)
    assert "plated and ready to eat" in prompt


def test_refill_description_disambiguates_an_opaque_menu_title():
    recipe = {"menu_section": "Beverage", "description": "Free Refill."}
    assert "fountain soda" in editor.build_recipe_cover_image_prompt(recipe, "MRP")
    assert "lemon" in editor.build_recipe_cover_image_prompt(recipe, "Sprite")


def test_drink_prompt_works_outside_menu_and_preserves_title_workflow(monkeypatch):
    prompt = editor.build_recipe_cover_image_prompt({}, "Iced Vanilla Latte")
    assert "ice cubes" in prompt
    assert "plating" not in editor.build_ollama_title_image_prompt_request({}, "Iced Vanilla Latte", prompt)
    monkeypatch.setenv("COMFYUI_TITLE_WORKFLOW_PATH", "my-title-workflow.json")
    monkeypatch.setenv("COMFYUI_TITLE_IMAGE_WIDTH", "640")
    monkeypatch.setenv("COMFYUI_NEGATIVE_PROMPT", "avoid lettering")
    purpose = beverage_images.PURPOSE
    assert editor.comfyui_workflow_path(purpose) == "my-title-workflow.json"
    workflow = editor.build_default_comfyui_title_workflow(prompt, "checkpoint", purpose)
    assert workflow["5"]["inputs"]["width"] == 640
    assert workflow["6"]["inputs"]["text"] == prompt
    negative = workflow["7"]["inputs"]["text"]
    assert "plate" in negative and "bowl" in negative and "avoid lettering" in negative
    assert editor.comfyui_negative_prompt_for_purpose() == "avoid lettering"


def test_drink_comfyui_sends_the_drink_prompt_without_food_polishing(monkeypatch):
    request = []
    monkeypatch.setattr(editor, "ensure_comfyui_available", lambda: None)
    monkeypatch.setattr(editor, "enhance_recipe_title_image_prompt_with_ollama",
                        lambda *args, **kwargs: pytest.fail("Unexpected second prompt"))
    monkeypatch.setattr(editor, "request_comfyui_image_bytes",
                        lambda prompt, image_purpose: request.append((prompt, image_purpose)) or b"png")
    data = {"section": "Cold Drinks"}
    prompt = editor.build_recipe_cover_image_prompt(data, "Orange")
    result = editor.generate_recipe_cover_image_bytes_for_provider("comfyui", data, "Orange", prompt)
    assert request == [(prompt, beverage_images.PURPOSE)]
    assert result == (b"png", "comfyui", "local_comfyui_image", False, prompt)
