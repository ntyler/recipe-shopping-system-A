"""Generate private draft images. Only the recipe save creates persistent artifacts."""

import base64
import hashlib
import io
from contextlib import contextmanager
from datetime import datetime, timezone

from flask import current_app
from itsdangerous import BadData, URLSafeSerializer
from PIL import Image

from PushShoppingList.services import recipe_edit_service as editor
from PushShoppingList.services import storage_service
from PushShoppingList.services.openai_model_health import model_configuration_error, provider_error
from PushShoppingList.services.artifact_ownership_service import remove_new_local_artifact_family
from PushShoppingList.services.recipe_preview_service import RecipePreviewError

ROWS = {"equipment": "equipment", "step": "instructions", "ingredient": "ingredients"}
PREFIX = "data:image/png;base64,"


def _signer():
    # The browser holds the bytes with the draft (including its Undo stack).
    # Sign the digest and target so no temporary file or public URL is needed.
    return URLSafeSerializer(current_app.secret_key, salt="recipe-preview-image-v1")


def _owner():
    user = storage_service.active_user_id()
    if not user or storage_service.active_guest_session_id():
        raise RecipePreviewError("Sign in to generate recipe images.", 403)
    return str(user)


def _text(value):
    return " ".join(str(value or "").split())


def _target(kind, item):
    if kind == "cover":
        return {}
    field = "instruction" if kind == "step" else kind
    name = _text(item.get(field) or item.get("text") or item.get("original_text"))
    if not name or len(name) > (6000 if kind == "step" else 300):
        raise RecipePreviewError(f"Enter a valid {field} before generating an image.", 422)
    target = {"name": name}
    if kind == "equipment":
        target["master"] = str(item.get("master_equipment_id") or "")
    return target


def _generate(kind, item, recipe, provider, position, allowance_exhausted, cover_prompt=None):
    title = _text(recipe.get("display_name") or recipe.get("recipe_title"))
    servings = _text(recipe.get("servings"))
    if kind == "cover":
        prompt = cover_prompt or editor.build_recipe_cover_image_prompt(recipe, title)
        try:
            return editor.generate_recipe_cover_image_bytes_for_provider(provider, recipe, title, prompt)
        except editor.TitleImageGenerationError:
            if (allowance_exhausted or provider != editor.TITLE_IMAGE_PROVIDER_COMFYUI
                    or editor.title_image_fallback_provider() != editor.TITLE_IMAGE_PROVIDER_OPENAI):
                raise
            return editor.generate_recipe_cover_image_with_openai(prompt), editor.TITLE_IMAGE_PROVIDER_OPENAI, "ai_generated_image", True, prompt
    if kind == "equipment":
        prompt = editor.build_recipe_equipment_image_prompt(title, servings, [], position, item["equipment"])
        purpose = "recipe equipment item image"
    elif kind == "step":
        ingredients = editor.recipe_step_image_prompt_ingredients(recipe.get("ingredients") or [])
        tools = editor.recipe_step_image_prompt_equipment(recipe.get("equipment") or [])
        prompt = editor.build_recipe_step_image_prompt(title, servings, ingredients, tools, position, item["instruction"])
        purpose = "recipe instruction step image"
    else:
        prompt = editor.build_recipe_ingredient_image_prompt(title, servings, position, item)
        purpose = "recipe ingredient image"
    if allowance_exhausted:
        # Local generation can continue without falling back to a paid provider.
        raw, used, fallback, resolved = editor.generate_recipe_detail_image_bytes_for_provider(
            provider, recipe, title, prompt, purpose,
        )
    else:
        raw, used, fallback, resolved = editor.generate_recipe_detail_image_bytes(
            recipe, title, prompt, purpose, provider=provider,
        )
    return raw, used, "ai_generated_image", fallback, resolved


def _png(raw):
    if not raw:
        raise RecipePreviewError("The image provider returned no image. Please retry.", 502)
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.width * image.height > 16_777_216:
                raise RecipePreviewError("The generated image is too large. Please retry.", 502)
            image.load()
            if image.format == "PNG":
                return raw
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, "PNG")
            return buffer.getvalue()
    except (OSError, Image.DecompressionBombError) as exc:
        raise RecipePreviewError("The generated image could not be opened. Please retry.", 502) from exc


def generate_preview_image(kind, item, recipe, provider, position, usage, *, cover_prompt=None):
    """Use the same provider, paid fallback rules and validation for all draft images."""
    from .entitlement_service import ai_exhausted
    allowance_exhausted = ai_exhausted(usage)
    if allowance_exhausted and provider != editor.TITLE_IMAGE_PROVIDER_COMFYUI:
        raise RecipePreviewError("Your AI allowance is exhausted. Check Usage & Billing before retrying.", 429)
    try:
        raw, used, source, fallback, prompt = _generate(
            kind, item, recipe, provider, position, allowance_exhausted, cover_prompt,
        )
    except TimeoutError as exc:
        raise RecipePreviewError("Image generation timed out. Please retry.", 504) from exc
    except editor.TitleImageGenerationError as exc:
        raise RecipePreviewError(exc.user_message, 503) from exc
    except Exception as exc:
        message, status = provider_error(exc)
        current_app.logger.warning("Recipe image request failed (%s)", type(exc).__name__)
        raise RecipePreviewError(message, status, model_settings=model_configuration_error(exc)) from exc
    return _png(raw), used, source, fallback, prompt


def generate_candidate(data, usage):
    owner = _owner()
    kind = data.get("kind")
    if kind not in ("cover", "step", "ingredient", "equipment"):
        raise RecipePreviewError("Choose a supported recipe image.")
    url = str(data.get("url") or "").strip()
    recipe = editor.load_recipe_output(url) if url else None
    if not recipe:
        raise RecipePreviewError("The recipe could not be found.", 404)
    item = data.get("item") or {}
    position = data.get("position", 1)
    if not isinstance(item, dict) or type(position) is not int or position < 1:
        raise RecipePreviewError("Invalid recipe image target.")
    target = _target(kind, item)
    if kind != "cover":
        item = {**item, ("instruction" if kind == "step" else kind): target["name"]}
    draft = data.get("context")
    if isinstance(draft, dict):
        recipe = {**recipe, **{key: draft[key] for key in ("display_name", "servings", "description", "ingredients", "equipment")
                                if key in draft and isinstance(draft[key], (str, list))}}
    provider = editor.title_image_provider_from_payload(data)
    image, used, source, fallback, prompt = generate_preview_image(kind, item, recipe, provider, position, usage)
    proof = _signer().dumps({
        "owner": owner, "url": url, "kind": kind, "target": target,
        "sha256": hashlib.sha256(image).hexdigest(), "provider": used, "source": source,
        "fallback": fallback, "prompt": prompt, "generated_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"ok": True, "image": PREFIX + base64.b64encode(image).decode("ascii"), "proof": proof}


def _verified_entries(changes, original_url, recipe):
    if not isinstance(changes, list):
        raise RecipePreviewError("Invalid image changes.", 422)
    seen = set()
    for change in changes:
        try:
            meta = _signer().loads(change["proof"])
            index = change["index"]
            src = change["image"]
            if not src.startswith(PREFIX) or type(index) is not int or index < 0:
                raise ValueError
            raw = base64.b64decode(src[len(PREFIX):], validate=True)
            kind = meta["kind"]
            row = recipe[ROWS[kind]][index] if kind != "cover" else recipe
        except (BadData, AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise RecipePreviewError("This generated image is unavailable. Generate it again.", 422) from exc
        if meta["owner"] != _owner() or meta["url"] != original_url or meta["sha256"] != hashlib.sha256(raw).hexdigest():
            raise RecipePreviewError("This image does not belong to this recipe.", 403)
        if ((kind, index) in seen or (kind == "cover" and index) or _target(kind, row) != meta["target"]):
            raise RecipePreviewError("The image target has changed. Review the image before saving.", 409)
        seen.add((kind, index))
        yield kind, index, row, raw, meta


@contextmanager
def stage_candidates(changes, original_url, recipe_url, recipe):
    paths = []
    try:
        for kind, index, row, raw, meta in _verified_entries(changes, original_url, recipe):
            if kind == "cover":
                path = editor.prepare_generated_recipe_cover_image(
                    recipe_url, recipe, raw, recipe.get("display_name") or recipe.get("recipe_title"),
                    meta["source"], meta["provider"], meta["fallback"], meta["prompt"],
                )
                if not path:
                    raise OSError("Could not prepare the recipe cover")
            else:
                writer = {"step": editor.save_recipe_step_image_file, "ingredient": editor.save_recipe_ingredient_image_file,
                          "equipment": editor.save_recipe_equipment_image_file}[kind]
                path = writer(recipe_url, index + 1, raw)
                row.update({
                    f"{kind}_image_url": path, f"{kind}_image_source": meta["source"],
                    f"{kind}_image_generated_at": meta["generated_at"], f"{kind}_image_prompt": meta["prompt"],
                })
            paths.append(path)
        yield paths
    except Exception:
        for path in paths:
            remove_new_local_artifact_family(path)
        raise
