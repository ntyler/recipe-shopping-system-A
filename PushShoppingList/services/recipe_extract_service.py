import json
import os
import re
import html
import base64
import contextvars
import io
import hashlib
import mimetypes
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import FIRST_COMPLETED
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait
from dataclasses import asdict
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote
from urllib.parse import parse_qsl
from urllib.parse import parse_qs
from urllib.parse import unquote
from urllib.parse import urlencode
from urllib.parse import urljoin
from urllib.parse import urlparse
from urllib.parse import urlunparse

import openai
import requests
from bs4 import BeautifulSoup
from openai import OpenAI

try:
    from openai import APIConnectionError, APITimeoutError, RateLimitError, AuthenticationError, BadRequestError
except Exception:  # pragma: no cover
    class APIConnectionError(Exception):
        pass

    class APITimeoutError(Exception):
        pass

    class RateLimitError(Exception):
        pass

    class AuthenticationError(Exception):
        pass

    class BadRequestError(Exception):
        pass

from PushShoppingList.services import cloudflare_r2_storage
from PushShoppingList.services.ingredient_option_service import pdf_requirement_rows
from PushShoppingList.services.ingredient_unit_service import canonical_unit_alias_pattern
from PushShoppingList.services.ingredient_unit_service import normalize_fraction_text
from PushShoppingList.services.ingredient_unit_service import normalize_ingredient_unit_fields
from PushShoppingList.services.ingredient_unit_service import normalize_recipe_fraction_fields
from PushShoppingList.services.image_variant_service import ensure_webp_variants
from PushShoppingList.services.job_runtime_context import current_job_context
from PushShoppingList.services.job_runtime_context import current_job_id
from PushShoppingList.services.job_runtime_context import model_snapshot_for_env
from PushShoppingList.services.menu_mega_json_service import build_mega_menu_json
from PushShoppingList.services.menu_mega_json_service import default_nutrition_inference
from PushShoppingList.services.menu_mega_json_service import default_pdf_generation
from PushShoppingList.services.menu_mega_json_service import default_recipe_inference
from PushShoppingList.services.menu_mega_json_service import load_menu_mega_json_snapshot
from PushShoppingList.services.menu_mega_json_service import load_snapshot_index
from PushShoppingList.services.menu_mega_json_service import normalize_equipment_prediction_records
from PushShoppingList.services.menu_mega_json_service import save_menu_mega_json_snapshot
from PushShoppingList.services.menu_mega_json_service import unpack_mega_menu_json_to_sections
from PushShoppingList.services.menu_mega_json_service import update_mega_menu_json_with_cleanup
from PushShoppingList.services.menu_mega_json_service import update_menu_mega_json_snapshot
from PushShoppingList.services.openai_model_service import model_value_for_env
from PushShoppingList.services.openai_model_service import supports_custom_temperature
from PushShoppingList.services.openai_throttle_service import throttled_audio_transcription
from PushShoppingList.services import adaptive_menu_service as adaptive
from PushShoppingList.services.openai_throttle_service import throttled_chat_completion
from PushShoppingList.services.openai_usage_service import record_openai_usage
from PushShoppingList.services.purchase_mapping_service import apply_purchase_mapping_to_ingredient
from PushShoppingList.services.recipe_master_data_service import classify_ingredient_store_section
from PushShoppingList.services.recipe_master_data_service import resolve_ingredient_store_section
from PushShoppingList.services.storage_service import active_user_id
from PushShoppingList.services.storage_service import scoped_extractor_data_path
from PushShoppingList.services.storage_service import scoped_extractor_path
from PushShoppingList.services.user_account_service import current_public_user


BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BASE_DIR.parent

def _safe_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _safe_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def env_flag(name, default=False):
    value = os.getenv(name)
    if value is None or str(value).strip() == "":
        return bool(default)
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def is_job_cancelled_exception(exc):
    return exc.__class__.__name__ == "JobCancelled"


def run_cancellation_check(cancellation_check=None):
    if callable(cancellation_check):
        cancellation_check()


EXTRACTOR_FOLDER = scoped_extractor_path()
OUTPUT_FOLDER = scoped_extractor_data_path("output")
RAW_FOLDER = scoped_extractor_data_path("raw")
LOG_FOLDER = scoped_extractor_data_path("logs")
UPLOAD_FOLDER = scoped_extractor_data_path("uploads")
VIDEO_FOLDER = scoped_extractor_data_path("video")
PDF_FOLDER = scoped_extractor_data_path("pdf")

OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)
RAW_FOLDER.mkdir(parents=True, exist_ok=True)
LOG_FOLDER.mkdir(parents=True, exist_ok=True)
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
VIDEO_FOLDER.mkdir(parents=True, exist_ok=True)
PDF_FOLDER.mkdir(parents=True, exist_ok=True)

MODEL = os.getenv("OPENAI_RECIPE_MODEL", "gpt-4o-mini")
VISION_MODEL_DEFAULT = "gpt-5.5"
VISION_MODEL_FALLBACK = "gpt-4o-mini"
OPENAI_RECIPE_MODEL_DEFAULT = "gpt-4o-mini"
OPENAI_MENU_MODEL_DEFAULT = "gpt-5.5"
OPENAI_MENU_MODEL_ENV_VAR = "OPENAI_MENU_MODEL"
OPENAI_MENU_RECIPE_MODEL_DEFAULT = "gpt-5.5"
OPENAI_MENU_RECIPE_MODEL_ENV_VAR = "OPENAI_MENU_RECIPE_MODEL"
OPENAI_MENU_FAST_RECIPE_MODEL_DEFAULT = "gpt-4o-mini"
OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR = "OPENAI_MENU_FAST_RECIPE_MODEL"
OPENAI_MENU_CLEANUP_MODEL_DEFAULT = "gpt-4o-mini"
OPENAI_MENU_CLEANUP_MODEL_ENV_VAR = "OPENAI_MENU_CLEANUP_MODEL"
OPENAI_MENU_FAILED_ITEM_MODEL_DEFAULT = "gpt-5.4-mini"
OPENAI_MENU_FAILED_ITEM_MODEL_ENV_VAR = "OPENAI_MENU_FAILED_ITEM_MODEL"
OPENAI_PING_TEXT_MODEL = os.getenv("OPENAI_PING_TEXT_MODEL", "gpt-4o-mini")
MENU_RECIPE_CATEGORY_VALUES = {
    "APPETIZER",
    "SOUP",
    "SALAD",
    "MAIN",
    "SIDE",
    "DESSERT",
    "DRINK",
    "SAUCE",
    "CONDIMENT",
    "SUSHI",
    "NOODLE_DISH",
    "RICE_DISH",
    "CURRY",
    "STIR_FRY",
    "COMBO",
    "LUNCH_SPECIAL",
    "KIDS",
    "MISC",
}
MENU_RECIPE_COURSE_VALUES = {
    "appetizer",
    "soup",
    "salad",
    "entree",
    "side",
    "dessert",
    "drink",
    "sauce",
    "condiment",
    "combo",
    "unknown",
}
MENU_RECIPE_INGREDIENT_SECTION_VALUES = {
    "main",
    "protein",
    "vegetable",
    "starch",
    "noodle",
    "rice",
    "sauce",
    "broth",
    "seasoning",
    "garnish",
    "wrapper",
    "topping",
    "filling",
    "marinade",
    "batter",
    "drink",
    "dessert",
    "misc",
}
MENU_RECIPE_CATEGORY_METADATA_FIELDS = (
    "recipe_category",
    "recipe_subcategory",
    "recipe_course",
    "cuisine",
    "category_confidence",
    "category_prediction_reason",
    "category_review_required",
)
MENU_RECIPE_CATEGORY_PREDICTION_RULES = """
Category prediction:
- Predict category fields from menu section, item title, description, and restaurant/menu context only.
- Preserve source wording; do not add ingredients, nutrition, or instructions just to support a category.
- Return recipe_category as one of: APPETIZER, SOUP, SALAD, MAIN, SIDE, DESSERT, DRINK, SAUCE, CONDIMENT, SUSHI, NOODLE_DISH, RICE_DISH, CURRY, STIR_FRY, COMBO, LUNCH_SPECIAL, KIDS, MISC.
- Return recipe_course as one of: appetizer, soup, salad, entree, side, dessert, drink, sauce, condiment, combo, unknown.
- Return cuisine only when supported by restaurant/menu/title/description evidence; otherwise use Unknown.
- Preserve menu_section exactly as provided.
- Return category_confidence as high, medium, or low; set category_review_required true when confidence is low.
- Return category_prediction_reason as one short sentence.
- For each ingredient use section "main" for ordinary required items. Use optional, garnish, topping, sauce or substitute only when the recipe indicates that role. Store section is separate.
- For each equipment item, include category when clear: appliance, cookware, utensil, or prep.
""".strip()
MENU_ITEM_INFERENCE_WORKERS = _safe_int(
    os.getenv("MENU_ITEM_INFERENCE_WORKERS", "8"),
    8,
)
MAX_PARALLEL_MENU_AI_JOBS = _safe_int(
    os.getenv("MAX_PARALLEL_MENU_AI_JOBS", "3"),
    3,
)
VISION_REQUEST_TIMEOUT_SECONDS = _safe_int(
    os.getenv("OPENAI_VISION_REQUEST_TIMEOUT_SECONDS", "120"),
    120,
)
VISION_RETRY_DELAY_SECONDS = _safe_float(
    os.getenv("OPENAI_VISION_RETRY_DELAY_SECONDS", "0.75"),
    0.75,
)
VISION_MAX_RETRIES = _safe_int(
    os.getenv("OPENAI_VISION_MAX_RETRIES", "2"),
    2,
)
MENU_IMAGE_VISION_RETRYABLE_ERROR_CODES = {
    "OPENAI_CONNECTION_ERROR",
    "OPENAI_TIMEOUT",
    "OPENAI_RATE_LIMIT_ERROR",
    "OPENAI_EMPTY_RESPONSE",
    "AI_REQUEST_FAILED",
}
print(f"[Recipe AI] OPENAI_API_KEY present: {'yes' if bool(os.getenv('OPENAI_API_KEY')) else 'no'}")
print(f"[Recipe AI] Recipe model: {os.getenv('OPENAI_RECIPE_MODEL') or OPENAI_RECIPE_MODEL_DEFAULT}")
print(f"[Recipe AI] Menu model: {os.getenv('OPENAI_MENU_MODEL') or OPENAI_MENU_MODEL_DEFAULT}")
print(f"[Recipe AI] Menu recipe model: {os.getenv(OPENAI_MENU_RECIPE_MODEL_ENV_VAR) or OPENAI_MENU_RECIPE_MODEL_DEFAULT}")
print(f"[Recipe AI] Menu fast recipe model: {os.getenv(OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR) or OPENAI_MENU_FAST_RECIPE_MODEL_DEFAULT}")
print(f"[Recipe AI] Menu cleanup model: {os.getenv('OPENAI_MENU_CLEANUP_MODEL') or OPENAI_MENU_CLEANUP_MODEL_DEFAULT}")
print(f"[Recipe AI] Menu failed-item retry model: {os.getenv('OPENAI_MENU_FAILED_ITEM_MODEL') or OPENAI_MENU_FAILED_ITEM_MODEL_DEFAULT}")
print(f"[Recipe AI] Vision model: {os.getenv('OPENAI_VISION_MODEL') or VISION_MODEL_DEFAULT}")
MAX_PAGE_TEXT_CHARS = 35000
MAX_SOCIAL_VIDEO_PROMPT_CHARS = 12000
MAX_VIDEO_TRANSCRIPTION_SECONDS = int(os.getenv("MAX_VIDEO_TRANSCRIPTION_SECONDS", "180"))
MAX_VIDEO_AUDIO_BYTES = int(os.getenv("MAX_VIDEO_AUDIO_BYTES", str(24 * 1024 * 1024)))
MAX_SOCIAL_VIDEO_IMAGE_URLS = int(os.getenv("MAX_SOCIAL_VIDEO_IMAGE_URLS", "4"))
MAX_OPENAI_UPLOAD_IMAGE_SIDE = int(os.getenv("MAX_OPENAI_UPLOAD_IMAGE_SIDE", "2000"))
MAX_OPENAI_UPLOAD_IMAGE_BYTES = int(os.getenv("MAX_OPENAI_UPLOAD_IMAGE_BYTES", str(2 * 1024 * 1024)))
NORMALIZE_OPENAI_UPLOAD_IMAGE_BYTES = int(os.getenv("NORMALIZE_OPENAI_UPLOAD_IMAGE_BYTES", str(1024 * 1024)))
FOOD_IMAGE_INFERENCE_CONFIDENCE_THRESHOLD = float(
    os.getenv("FOOD_IMAGE_INFERENCE_CONFIDENCE_THRESHOLD", "0.75")
)
LOW_CONFIDENCE_FOOD_IMAGE_INFERENCE = float(
    os.getenv("LOW_CONFIDENCE_FOOD_IMAGE_INFERENCE", "0.55")
)
VISION_SUPPORTED_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
}
VISION_CONVERTIBLE_IMAGE_MIME_TYPES = {
    "image/mpo",
    "image/heic",
    "image/heif",
    "image/heic-sequence",
    "image/heif-sequence",
    "image/bmp",
    "image/x-ms-bmp",
    "image/tiff",
    "image/avif",
}
VISION_SUPPORTED_IMAGE_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
}
VISION_CONVERTIBLE_IMAGE_SUFFIXES = {
    ".mpo",
    ".heic",
    ".heif",
    ".bmp",
    ".tif",
    ".tiff",
    ".avif",
}

@dataclass
class OpenAIModelResolution:
    model: str
    source: str
    purpose: str


@dataclass
class VisionResult:
    ok: bool
    text: str = ""
    model_used: str = ""
    model_source: str = ""
    action_name: str = ""
    error_code: str = ""
    error_message: str = ""
    technical_message: str = ""
    exception_type: str = ""
    openai_error_code: str = ""
    openai_error_param: str = ""
    fallback_used: bool = False
    fallback_from_model: str = ""
    fallback_to_model: str = ""
    image_bytes: int = 0
    base64_length: int = 0
    temperature_included: bool = False
    debug: Optional[dict] = None

    def to_dict(self):
        payload = asdict(self)
        payload["model"] = self.model_used
        payload["action"] = self.action_name
        return payload


class VisionRequestError(RuntimeError):
    def __init__(self, result):
        self.result = result
        super().__init__(result.technical_message or result.error_message or result.error_code)


def resolve_openai_model(purpose="recipe", preferred_model=None, fallback=False):
    purpose = str(purpose or "recipe").strip().lower()
    preferred_model = str(preferred_model or "").strip()

    if fallback:
        return OpenAIModelResolution(
            model=VISION_MODEL_FALLBACK,
            source="fallback:gpt-4o-mini",
            purpose=purpose,
        )

    if preferred_model:
        return OpenAIModelResolution(
            model=preferred_model,
            source="preferred_model",
            purpose=purpose,
        )

    if purpose == "vision":
        snapshot = model_snapshot_for_env("OPENAI_VISION_MODEL")
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env("OPENAI_VISION_MODEL", VISION_MODEL_DEFAULT)
        if env_source != "default":
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:OPENAI_VISION_MODEL",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model=VISION_MODEL_DEFAULT,
            source="default:gpt-5.5",
            purpose=purpose,
        )

    if purpose == "menu":
        snapshot = model_snapshot_for_env("OPENAI_MENU_MODEL")
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env("OPENAI_MENU_MODEL", OPENAI_MENU_MODEL_DEFAULT)
        if env_source != "default":
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:OPENAI_MENU_MODEL",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model=OPENAI_MENU_MODEL_DEFAULT,
            source="default:gpt-5.5",
            purpose=purpose,
        )

    if purpose == "menu_recipe":
        snapshot = model_snapshot_for_env(OPENAI_MENU_RECIPE_MODEL_ENV_VAR)
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env(
            OPENAI_MENU_RECIPE_MODEL_ENV_VAR,
            OPENAI_MENU_RECIPE_MODEL_DEFAULT,
        )
        env_model = clean_recipe_text(env_model)
        if env_model:
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:{OPENAI_MENU_RECIPE_MODEL_ENV_VAR}",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model=OPENAI_MENU_RECIPE_MODEL_DEFAULT,
            source=f"default:{OPENAI_MENU_RECIPE_MODEL_DEFAULT}",
            purpose=purpose,
        )

    if purpose == "menu_fast_recipe":
        snapshot = model_snapshot_for_env(OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR)
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env(
            OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR,
            OPENAI_MENU_FAST_RECIPE_MODEL_DEFAULT,
        )
        env_model = clean_recipe_text(env_model)
        if env_model:
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:{OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR}",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model=OPENAI_MENU_FAST_RECIPE_MODEL_DEFAULT,
            source=f"default:{OPENAI_MENU_FAST_RECIPE_MODEL_DEFAULT}",
            purpose=purpose,
        )

    if purpose == "menu_cleanup":
        snapshot = model_snapshot_for_env(OPENAI_MENU_CLEANUP_MODEL_ENV_VAR)
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env(
            OPENAI_MENU_CLEANUP_MODEL_ENV_VAR,
            OPENAI_MENU_CLEANUP_MODEL_DEFAULT,
        )
        if env_source != "default":
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:{OPENAI_MENU_CLEANUP_MODEL_ENV_VAR}",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model=OPENAI_MENU_CLEANUP_MODEL_DEFAULT,
            source=f"default:{OPENAI_MENU_CLEANUP_MODEL_DEFAULT}",
            purpose=purpose,
        )

    if purpose == "menu_failed_item":
        snapshot = model_snapshot_for_env(OPENAI_MENU_FAILED_ITEM_MODEL_ENV_VAR)
        if snapshot:
            return OpenAIModelResolution(
                model=snapshot["model"],
                source=snapshot["source"],
                purpose=purpose,
            )
        env_model, env_source = model_value_for_env(
            OPENAI_MENU_FAILED_ITEM_MODEL_ENV_VAR,
            OPENAI_MENU_FAILED_ITEM_MODEL_DEFAULT,
        )
        env_model = clean_recipe_text(env_model)
        if env_model:
            return OpenAIModelResolution(
                model=env_model,
                source=f"{env_source}:{OPENAI_MENU_FAILED_ITEM_MODEL_ENV_VAR}",
                purpose=purpose,
            )
        return OpenAIModelResolution(
            model="",
            source="disabled",
            purpose=purpose,
        )

    snapshot = model_snapshot_for_env("OPENAI_RECIPE_MODEL")
    if snapshot:
        return OpenAIModelResolution(
            model=snapshot["model"],
            source=snapshot["source"],
            purpose=purpose,
        )

    env_model, env_source = model_value_for_env("OPENAI_RECIPE_MODEL", OPENAI_RECIPE_MODEL_DEFAULT)
    if env_source != "default":
        return OpenAIModelResolution(
            model=env_model,
            source=f"{env_source}:OPENAI_RECIPE_MODEL",
            purpose=purpose,
        )

    return OpenAIModelResolution(
        model=OPENAI_RECIPE_MODEL_DEFAULT,
        source="default:gpt-4o-mini",
        purpose=purpose,
    )


def resolve_vision_model():
    return resolve_openai_model("vision").model


def resolve_vision_model_source():
    return resolve_openai_model("vision").source


def resolve_recipe_model():
    return resolve_openai_model("recipe").model


def resolve_menu_model():
    return resolve_openai_model("menu").model


def resolve_menu_model_source():
    return resolve_openai_model("menu").source


def resolve_menu_cleanup_model():
    return resolve_openai_model("menu_cleanup").model


def resolve_menu_cleanup_model_source():
    return resolve_openai_model("menu_cleanup").source


OPENAI_UNSUPPORTED_PARAMETER_MESSAGE = (
    "The selected OpenAI model does not support one of the request settings. "
    "The app should remove that setting and retry."
)


def _coerce_openai_error_payload(value):
    if value is None:
        return None

    if isinstance(value, dict):
        return value

    if isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            return None
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {"message": candidate}

    try:
        if hasattr(value, "dict"):
            parsed = value.dict()
            if isinstance(parsed, dict):
                return parsed
    except Exception:
        pass

    return None


def get_openai_error_code_and_param(exc):
    if exc is None:
        return "", ""

    if isinstance(exc, VisionRequestError):
        result = exc.result
        return result.openai_error_code or result.error_code or "", result.openai_error_param or ""

    error_code = ""
    error_param = ""
    error_obj = _coerce_openai_error_payload(getattr(exc, "error", None))
    body_obj = _coerce_openai_error_payload(getattr(exc, "body", None))
    response_obj = getattr(exc, "response", None)

    if response_obj is not None:
        body_from_response = None
        if hasattr(response_obj, "json"):
            try:
                body_from_response = _coerce_openai_error_payload(response_obj.json())
            except Exception:
                body_from_response = None
        if body_from_response is None and hasattr(response_obj, "text"):
            body_from_response = _coerce_openai_error_payload(response_obj.text)
        if body_from_response:
            body_obj = body_from_response

    payloads = []
    if error_obj is not None:
        payloads.append(error_obj)
        nested_error = error_obj.get("error") if isinstance(error_obj, dict) else None
        if nested_error not in (None, error_obj) and isinstance(nested_error, dict):
            payloads.append(nested_error)
    if body_obj is not None and body_obj is not error_obj:
        payloads.append(body_obj)
        nested_error = body_obj.get("error") if isinstance(body_obj, dict) else None
        if nested_error not in (None, body_obj) and isinstance(nested_error, dict):
            payloads.append(nested_error)
    if body_obj is None and error_obj is not None:
        payloads.append(error_obj)
    if hasattr(exc, "response"):
        response_payload = _coerce_openai_error_payload(getattr(exc, "response", None))
        if response_payload:
            payloads.append(response_payload)

    checked_payloads = set()
    for payload in payloads:
        if not isinstance(payload, dict):
            continue

        payload_id = id(payload)
        if payload_id in checked_payloads:
            continue
        checked_payloads.add(payload_id)

        if not error_code:
            error_code = payload.get("code")
        if not error_param:
            error_param = payload.get("param")
        if not error_code:
            error_code = payload.get("error_code")
        if not error_param:
            error_param = payload.get("param_name")
        if not error_code:
            error_code = payload.get("type")

        if isinstance(payload.get("error"), dict):
            nested_payload = payload.get("error")
            if not error_code:
                error_code = nested_payload.get("code")
            if not error_param:
                error_param = nested_payload.get("param")
            if not error_code:
                error_code = nested_payload.get("type")

    if not error_code:
        error_code = (
            getattr(exc, "code", "")
            or getattr(exc, "status_code", "")
            or getattr(exc, "type", "")
            or ""
        )
    if not error_param:
        error_param = (
            getattr(exc, "param", "")
            or getattr(exc, "error_param", "")
            or getattr(exc, "field", "")
            or ""
        )

    return str(error_code or "").strip(), str(error_param or "").strip()


def is_openai_unsupported_temperature_error(exc, error_code="", error_param=""):
    exception_text = str(exc or "").strip().lower()
    lowered_error_param = str(error_param or "").strip().lower()
    lowered_error_code = str(error_code or "").strip().lower()

    if lowered_error_param == "temperature":
        return True
    if lowered_error_param.startswith("temperature."):
        return True
    if lowered_error_param.startswith("temperature:"):
        return True

    return (
        lowered_error_code in {"unsupported_parameter", "invalid_request_error"}
        and "temperature" in exception_text
        and (
            "unsupported" in exception_text
            or "does not support" in exception_text
            or "unsupported value" in exception_text
            or "does not accept" in exception_text
        )
    )


def build_openai_chat_payload(
    model,
    endpoint_name,
    messages,
    response_format=None,
    temperature=None,
    **extra_kwargs,
):
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is missing.")

    resolved_model = str(model or MODEL).strip() or MODEL
    supports_temperature = supports_custom_temperature(resolved_model)

    payload = {
        "model": resolved_model,
        "messages": messages,
    }
    if response_format is not None:
        payload["response_format"] = response_format
    payload.update(extra_kwargs)

    if temperature is not None and supports_temperature:
        payload["temperature"] = temperature

    print(
        f"[OpenAI] action={endpoint_name} "
        f"model={resolved_model} "
        f"temperature_included={supports_temperature and temperature is not None}"
    )
    return payload, bool(supports_temperature and temperature is not None), resolved_model
NON_RECIPE_FOOD_DISH_ERROR = "This upload does not appear to contain a recipe or recognizable food dish."
NO_READABLE_UPLOAD_TEXT_ERROR = "No readable recipe text was found in this uploaded file."
NO_WRITTEN_PHOTO_TEXT_ERROR = "No written recipe text was found in this photo."
FOOD_PHOTO_NO_RECIPE_TEXT_ERROR = (
    "This looks like a food photo, but no written recipe was found. "
    "Add a description or recipe notes to generate a shopping list."
)
FOOD_PHOTO_DESCRIPTION_ESTIMATED_NOTE = "Estimated from photo/description."
NO_UPLOAD_INGREDIENTS_ERROR = "No recipe ingredients were found in this uploaded file."
DEFAULT_YOUTUBE_AUDIO_PLAYER_CLIENTS = ("android",)
OPENAI_FILE_INPUT_MIME_TYPES = {
    "application/pdf",
}
WORD_DOCUMENT_MIME_TYPES = {
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
WORD_DOCUMENT_SUFFIXES = {
    ".doc",
    ".docx",
}
DEFAULT_RECIPE_SCALING_MULTIPLIERS = (
    {"label": "1/2x", "value": 0.5},
    {"label": "1x", "value": 1},
    {"label": "2x", "value": 2},
    {"label": "3x", "value": 3},
)
PDF_KIND_WEBPAGE_BACKUP = "webpage_backup"
PDF_KIND_GENERATED_RECIPE = "generated_recipe"
PDF_PAPER_WIDTH_IN = 8.5
PDF_MARGIN_TOP_IN = 0.65
PDF_MARGIN_BOTTOM_IN = 0.45
PDF_MARGIN_LEFT_IN = 0.45
PDF_MARGIN_RIGHT_IN = 0.45
PDF_BASE_SCALE = 0.92
PDF_MAX_CONTINUOUS_HEIGHT_IN = 200
PDF_MIN_CONTINUOUS_SCALE = 0.1
PDF_MIN_VALID_BYTES = 512
PDF_VALIDATION_VERSION = "generated_recipe_v2"
_PDF_FINALIZE_LOCKS = tuple(threading.RLock() for _ in range(32))
BROWSER_ERROR_TEXT_PATTERNS = (
    r"\b(?:net::)?err_[a-z0-9_]+\b",
    r"\byour file couldn['’]t be accessed\b",
    r"\bthis site can['’]t be reached\b",
    r"\byour connection is not private\b",
    r"\bthe webpage is not available\b",
    r"\bthere is no internet connection\b",
)
BROWSER_ERROR_DOCUMENT_MARKERS = (
    "chrome-error://chromewebdata",
    "id=\"main-frame-error\"",
    "class=\"neterror\"",
    "data-error-code=\"err_",
)
BROWSER_ERROR_COMPACT_CODES = {
    "ERRFILENOTFOUND": "ERR_FILE_NOT_FOUND",
    "ERRACCESSDENIED": "ERR_ACCESS_DENIED",
    "ERRNAMENOTRESOLVED": "ERR_NAME_NOT_RESOLVED",
    "ERRCONNECTIONREFUSED": "ERR_CONNECTION_REFUSED",
    "ERRCONNECTIONRESET": "ERR_CONNECTION_RESET",
    "ERRCONNECTIONCLOSED": "ERR_CONNECTION_CLOSED",
    "ERRINTERNETDISCONNECTED": "ERR_INTERNET_DISCONNECTED",
    "ERRTIMEDOUT": "ERR_TIMED_OUT",
    "ERRABORTED": "ERR_ABORTED",
    "ERRFAILED": "ERR_FAILED",
    "ERRBLOCKEDBYCLIENT": "ERR_BLOCKED_BY_CLIENT",
}
INGREDIENT_STORE_SECTIONS = {
    "produce": "PRODUCE",
    "beef": "MEAT & SEAFOOD",
    "chicken": "MEAT & SEAFOOD",
    "pork": "MEAT & SEAFOOD",
    "turkey": "MEAT & SEAFOOD",
    "fish": "MEAT & SEAFOOD",
    "shrimp": "MEAT & SEAFOOD",
    "salmon": "MEAT & SEAFOOD",
    "frozen": "FROZEN",
    "frozen peas": "FROZEN",
    "frozen raspberries": "FROZEN",
    "egg": "DAIRY & EGGS",
    "eggs": "DAIRY & EGGS",
    "yolk": "DAIRY & EGGS",
    "yolks": "DAIRY & EGGS",
    "milk": "DAIRY & EGGS",
    "butter": "DAIRY & EGGS",
    "yogurt": "DAIRY & EGGS",
    "cream": "DAIRY & EGGS",
    "cheese": "DAIRY & EGGS",
    "ricotta": "DAIRY & EGGS",
    "parmesan": "DAIRY & EGGS",
    "asparagus": "PRODUCE",
    "lemon": "PRODUCE",
    "garlic": "PRODUCE",
    "onion": "PRODUCE",
    "basil": "PRODUCE",
    "flour": "BAKING",
    "sugar": "BAKING",
    "confectioners sugar": "BAKING",
    "confectioners' sugar": "BAKING",
    "powdered sugar": "BAKING",
    "yeast": "BAKING",
    "baking powder": "BAKING",
    "baking soda": "BAKING",
    "chocolate chips": "BAKING",
    "chocolate": "BAKING",
    "cocoa powder": "BAKING",
    "dutch-processed cocoa powder": "BAKING",
    "cocoa butter": "BAKING",
    "corn syrup": "BAKING",
    "vanilla extract": "BAKING",
    "salt": "SPICES & SEASONINGS",
    "pepper": "SPICES & SEASONINGS",
    "cinnamon": "SPICES & SEASONINGS",
    "nutmeg": "SPICES & SEASONINGS",
    "paprika": "SPICES & SEASONINGS",
    "cumin": "SPICES & SEASONINGS",
    "oil": "OILS & VINEGARS",
    "vinegar": "OILS & VINEGARS",
    "clarified butter": "DAIRY & EGGS",
    "pasta": "PASTA, RICE & GRAINS",
    "pasta dough": "PASTA, RICE & GRAINS",
    "fresh pasta dough": "PASTA, RICE & GRAINS",
    "rice": "PASTA, RICE & GRAINS",
    "oats": "PASTA, RICE & GRAINS",
    "quinoa": "PASTA, RICE & GRAINS",
    "breadcrumbs": "PASTA, RICE & GRAINS",
    "sauce": "SAUCES & CONDIMENTS",
    "ketchup": "SAUCES & CONDIMENTS",
    "mustard": "SAUCES & CONDIMENTS",
}
STORE_SECTION_ORDER = {
    "PRODUCE": 1,
    "MEAT & SEAFOOD": 2,
    "DAIRY & EGGS": 3,
    "FROZEN": 4,
    "DRY GOODS": 5,
    "PASTA, RICE & GRAINS": 6,
    "BAKING": 7,
    "CANNED": 8,
    "SAUCES & CONDIMENTS": 9,
    "SNACKS": 10,
    "BEVERAGES": 11,
    "SPICES & SEASONINGS": 12,
    "OILS & VINEGARS": 13,
    "BAKERY": 14,
    "DELI": 15,
    "HOUSEHOLD": 16,
    "PERSONAL CARE": 17,
    "PET SUPPLIES": 18,
    "MISC": 19,
}
FRACTION_CHARS = "\u00bc\u00bd\u00be\u2150\u2151\u2152\u2153\u2154\u2155\u2156\u2157\u2158\u2159\u215a\u215b\u215c\u215d\u215e"
EQUIPMENT_INFERENCE_RULES = [
    ("oven", "appliance", [r"\bpreheat\b", r"\boven\b", r"\bbake\b"]),
    ("muffin tin", "cookware", [r"\bmuffin tins?\b", r"\bmuffin pans?\b", r"\bmuffin cups?\b"]),
    ("baking sheet", "cookware", [r"\bbaking sheets?\b", r"\bsheet pans?\b"]),
    ("mixing bowl", "prep", [r"\blarge bowl\b", r"\bmedium bowl\b", r"\bmixing bowl\b", r"\bin a bowl\b"]),
    ("whisk", "utensil", [r"\bwhisk\b"]),
    ("spatula", "utensil", [r"\bfold\b", r"\bspatula\b"]),
    ("cookie scoop", "utensil", [r"\bcookie scoop\b", r"\bscoop batter\b"]),
    ("wire rack", "prep", [r"\bwire rack\b"]),
    ("pot", "cookware", [r"\bboil\b", r"\bpot\b", r"\bpasta water\b"]),
    ("saucepan", "cookware", [r"\bsaucepan\b"]),
    ("skillet", "cookware", [r"\bskillet\b", r"\bfrying pan\b"]),
    ("knife", "prep", [r"\bcut\b", r"\bchop\b", r"\bslice\b", r"\bmince\b"]),
    ("cutting board", "prep", [r"\bcut\b", r"\bchop\b", r"\bslice\b", r"\bmince\b"]),
    ("rolling pin", "prep", [r"\broll(?:ed|ing)?\b", r"\brolling pin\b"]),
    ("pasta machine", "prep", [r"\bpasta machine\b", r"\bpasta roller\b", r"\bsetting\b"]),
    ("ravioli cutter", "prep", [r"\bravioli cutter\b", r"\bcut.*ravioli\b"]),
]
EQUIPMENT_PATTERNS_BY_NAME = {
    name: patterns
    for name, _category, patterns in EQUIPMENT_INFERENCE_RULES
}
PDF_PRINT_FIX_CSS = """
@media print {
  html,
  body {
    height: auto !important;
    margin: 0 !important;
    overflow: visible !important;
    padding-top: 0 !important;
    transform: none !important;
  }

  body {
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }

  [style*="position: fixed"],
  [style*="position:fixed"],
  [style*="position: sticky"],
  [style*="position:sticky"],
  .fixed,
  .sticky,
  .sticky-header,
  .site-header,
  .site-header-wrapper,
  .mob-menu-header-holder {
    position: static !important;
    top: auto !important;
    transform: none !important;
  }

  .wprm-recipe-notes-container,
  .wprm-recipe-notes {
    break-inside: avoid !important;
    page-break-inside: avoid !important;
  }

  .wprm-recipe-notes-container {
    margin-top: 18px !important;
    padding-top: 12px !important;
    border-top: 1px solid #263447 !important;
  }

  .wprm-recipe-notes-container .wprm-recipe-header,
  .wprm-recipe-notes-container h2,
  .wprm-recipe-notes-container h3,
  .wprm-recipe-notes-container h4 {
    margin: 0 0 10px 0 !important;
  }

  .wprm-recipe-notes-container ul,
  .wprm-recipe-notes-container ol,
  .wprm-recipe-notes ul,
  .wprm-recipe-notes ol {
    margin: 8px 0 14px 1.35em !important;
    padding: 0 !important;
  }

  .wprm-recipe-notes-container li,
  .wprm-recipe-notes li {
    margin: 0 0 6px 0 !important;
  }

  .wprm-recipe-notes-container li:empty,
  .wprm-recipe-notes li:empty {
    display: none !important;
  }
}
"""

client = None


def get_openai_client():
    global client

    if client is None:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"), timeout=45)

    return client


def openai_client_with_timeout(timeout_seconds, *, max_retries=None):
    try:
        timeout = max(5, min(120, int(timeout_seconds or 45)))
    except (TypeError, ValueError):
        timeout = 45
    try:
        options = {"timeout": timeout}
        if max_retries is not None:
            options["max_retries"] = max(0, int(max_retries))
        return get_openai_client().with_options(**options)
    except Exception:
        return get_openai_client()


def openai_vision_client():
    """Use the intended vision timeout and leave retries to the outer workflow."""
    return openai_client_with_timeout(
        VISION_REQUEST_TIMEOUT_SECONDS,
        max_retries=0,
    )


def build_vision_debug(uploaded_file_path="", filename="", mime_type=""):
    model_resolution = resolve_openai_model("vision")
    return {
        "file_path": str(uploaded_file_path or ""),
        "filename": str(filename or ""),
        "mime_type": str(mime_type or ""),
        "file_exists": False,
        "file_size": 0,
        "uploaded_file_size": 0,
        "openai_image_bytes": 0,
        "model": model_resolution.model,
        "model_source": model_resolution.source,
        "temperature_included": False,
        "fallback_used": False,
        "fallback_from_model": "",
        "fallback_to_model": "",
        "image_type_supported": False,
        "image_readable": False,
        "image_uploaded": False,
        "request_started": False,
        "request_completed": False,
        "vision_request_sent": False,
        "vision_response_received": False,
        "json_parse_success": False,
        "recipe_json_parsed": False,
        "ingredient_count": 0,
        "recipe_creation_success": False,
        "encoded_base64_length": 0,
        "error_code": "",
        "error_message": "",
        "failed_status": "",
        "openai_error_code": "",
        "openai_error_param": "",
        "exception_type": "",
        "exception_message": "",
        "vision_request": {},
        "vision_response": "",
        "recipe_json": None,
        "steps": [],
    }


def openai_runtime_diagnostics(debug_mode=None, reloader_mode=None):
    recipe_resolution = resolve_openai_model("recipe")
    menu_resolution = resolve_openai_model("menu")
    menu_recipe_resolution = resolve_openai_model("menu_recipe")
    menu_fast_recipe_resolution = resolve_openai_model("menu_fast_recipe")
    vision_resolution = resolve_openai_model("vision")
    return {
        "sys.executable": sys.executable,
        "sys.version": sys.version.replace("\n", " "),
        "os.getcwd": os.getcwd(),
        "openai.__version__": getattr(openai, "__version__", ""),
        "openai.__file__": getattr(openai, "__file__", ""),
        "OPENAI_API_KEY_present": "yes" if bool(os.getenv("OPENAI_API_KEY")) else "no",
        "OPENAI_RECIPE_MODEL": os.getenv("OPENAI_RECIPE_MODEL", ""),
        "OPENAI_MENU_MODEL": os.getenv("OPENAI_MENU_MODEL", ""),
        OPENAI_MENU_RECIPE_MODEL_ENV_VAR: os.getenv(OPENAI_MENU_RECIPE_MODEL_ENV_VAR, ""),
        OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR: os.getenv(OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR, ""),
        "OPENAI_VISION_MODEL": os.getenv("OPENAI_VISION_MODEL", ""),
        "resolved_recipe_model": recipe_resolution.model,
        "resolved_recipe_model_source": recipe_resolution.source,
        "resolved_menu_model": menu_resolution.model,
        "resolved_menu_model_source": menu_resolution.source,
        "resolved_menu_recipe_model": menu_recipe_resolution.model,
        "resolved_menu_recipe_model_source": menu_recipe_resolution.source,
        "resolved_menu_fast_recipe_model": menu_fast_recipe_resolution.model,
        "resolved_menu_fast_recipe_model_source": menu_fast_recipe_resolution.source,
        "resolved_vision_model": vision_resolution.model,
        "resolved_vision_model_source": vision_resolution.source,
        "flask_debug": bool(debug_mode) if debug_mode is not None else "",
        "flask_reloader": bool(reloader_mode) if reloader_mode is not None else "",
        "pid": os.getpid(),
    }


def log_openai_startup_diagnostics(debug_mode=None, reloader_mode=None):
    diagnostics = openai_runtime_diagnostics(debug_mode=debug_mode, reloader_mode=reloader_mode)
    print("[OpenAI Startup] diagnostics_begin")
    for key, value in diagnostics.items():
        print(f"[OpenAI Startup] {key} = {value}")
    print("[OpenAI Startup] diagnostics_end")
    return diagnostics


def log_vision_debug_step(debug, message, **details):
    if isinstance(debug, dict):
        step = {
            "message": message,
        }
        step.update({
            key: value
            for key, value in details.items()
            if value not in (None, "")
        })
        debug.setdefault("steps", []).append(step)

    suffix = ""
    if details:
        suffix = " " + " ".join(
            f"{key}={value!r}" for key, value in details.items() if value not in (None, "")
        )
    print(f"[Vision] {message}{suffix}")


def set_vision_debug_error(debug, error_code, error_message, failed_status=""):
    error_code = str(error_code or "VISION_FAILED").strip() or "VISION_FAILED"
    error_message = str(error_message or "Vision recipe generation failed.").strip()

    if isinstance(debug, dict):
        debug["error_code"] = error_code
        debug["error_message"] = error_message
        if failed_status:
            debug["failed_status"] = failed_status

    log_vision_debug_step(
        debug,
        "Failure",
        error_code=error_code,
        error_message=error_message,
        failed_status=failed_status,
    )
    return error_message


def classify_vision_ai_exception(exc):
    if isinstance(exc, adaptive.ExtractionError):
        return "IMPORT_REVIEW_REQUIRED", str(exc)
    if isinstance(exc, VisionRequestError):
        result = exc.result
        return result.error_code or "AI_REQUEST_FAILED", result.error_message or "Vision AI request failed."

    if not os.getenv("OPENAI_API_KEY"):
        return (
            "OPENAI_API_KEY_MISSING",
            "OPENAI_API_KEY is missing or invalid.",
        )

    error_code, error_param = get_openai_error_code_and_param(exc)
    lowered_error_code = str(error_code or "").lower().strip()
    lowered_error_param = str(error_param or "").lower().strip()
    lowered_exception = str(exc or "").strip().lower()
    lowered_exception_type = str(type(exc).__name__).lower()
    lowered_status_code = str(getattr(exc, "status_code", "")).lower()

    is_auth_error = (
        isinstance(exc, AuthenticationError)
        or lowered_error_code in {"invalid_api_key", "authentication_error"}
        or "authentication" in lowered_exception
        or "api key" in lowered_exception
        or lowered_status_code == "401"
    )
    if is_auth_error:
        return "OPENAI_API_KEY_MISSING", "OPENAI_API_KEY is missing or invalid."

    is_temperature_error = (
        lowered_error_param == "temperature"
        or lowered_error_param.startswith("temperature.")
        or lowered_error_param.startswith("temperature:")
        or (
            "unsupported value" in lowered_exception
            and "temperature" in lowered_exception
            and lowered_status_code in {"400", "422"}
        )
        or lowered_exception.startswith("unsupported value: 0")
        or lowered_exception.startswith("unsupported value: \"temperature\"")
        or (
            is_openai_unsupported_temperature_error(
                exc,
                error_code=lowered_error_code,
                error_param=lowered_error_param,
            )
        )
    )
    if is_temperature_error:
        return (
            "OPENAI_UNSUPPORTED_PARAMETER",
            OPENAI_UNSUPPORTED_PARAMETER_MESSAGE,
        )

    is_timeout_error = (
        isinstance(exc, APITimeoutError)
        or isinstance(exc, TimeoutError)
        or lowered_status_code == "408"
        or "timed out" in lowered_exception
        or "timeout" in lowered_exception
    )
    if is_timeout_error:
        return "OPENAI_TIMEOUT", "Vision AI request timed out."

    is_model_error = (
        lowered_error_code in {
            "model_not_found",
            "model_not_supported",
            "unsupported_model",
            "invalid_model",
            "model_not_available",
            "unsupported_value",
        }
        or (
            "model" in lowered_exception
            and (
                "not found" in lowered_exception
                or "does not exist" in lowered_exception
                or "does not support" in lowered_exception
            )
        )
        or (
            lowered_status_code in {"404", "400"}
            and "model" in lowered_exception
            and (
                "does not exist" in lowered_exception
                or "not found" in lowered_exception
            )
        )
    )

    if isinstance(exc, APIConnectionError):
        return "OPENAI_CONNECTION_ERROR", "Vision AI connection failed."

    if is_model_error:
        return "OPENAI_UNSUPPORTED_MODEL", "OpenAI request failed: unsupported model."

    if isinstance(exc, RateLimitError) or "rate limit" in lowered_exception:
        return "OPENAI_RATE_LIMIT_ERROR", "Vision API rate limit exceeded."

    if lowered_error_code in {"unsupported_parameter", "invalid_request_error"} and lowered_status_code in {"400", "422"}:
        if is_temperature_error:
            return (
                "OPENAI_UNSUPPORTED_PARAMETER",
                OPENAI_UNSUPPORTED_PARAMETER_MESSAGE,
            )
        return (
            "OPENAI_BAD_REQUEST",
            (
                "Vision AI request failed: "
                f"{str(exc or '').strip() or type(exc).__name__}"
            ),
        )

    if (
        "unsupported" in lowered_exception
        and "image" in lowered_exception
        and "payload" in lowered_exception
    ):
        return "OPENAI_INVALID_IMAGE_PAYLOAD", "OpenAI request failed: invalid image payload."

    if (
        "quota" in lowered_exception
        or "insufficient_quota" in lowered_exception
    ):
        return "API_QUOTA_EXCEEDED", "API quota exceeded."

    if lowered_status_code == "400" and lowered_error_param:
        return (
            "OPENAI_BAD_REQUEST",
            f"Vision AI request failed: invalid request parameter ({lowered_error_param}).",
        )

    if (
        "phone photo format" in lowered_exception
        or "most compatible" in lowered_exception
    ):
        return (
            "UNSUPPORTED_IMAGE_FORMAT",
            "This phone photo format could not be read. Upload JPEG or PNG, "
            "or change the phone camera format to Most Compatible.",
        )

    if (
        "unsupported" in lowered_exception
        and "image" in lowered_exception
        and "format" in lowered_exception
    ):
        return "UNSUPPORTED_IMAGE_FORMAT", "Unsupported image format."

    if "invalid_request_error" in lowered_exception_type:
        return "OPENAI_BAD_REQUEST", "Vision AI request failed: invalid request."

    return "AI_REQUEST_FAILED", f"Vision AI request failed: {lowered_exception or type(exc).__name__}"


def set_vision_debug_exception(debug, exc):
    exception_type = type(exc).__name__
    exception_message = str(exc or "").strip() or exception_type
    error_code, error_param = get_openai_error_code_and_param(exc)
    if isinstance(exc, VisionRequestError):
        exception_type = exc.result.exception_type or exception_type
        exception_message = exc.result.technical_message or exc.result.error_message or exception_message
    if isinstance(debug, dict):
        debug["exception_type"] = exception_type
        debug["exception_message"] = exception_message
        debug["openai_error_code"] = error_code
        debug["openai_error_param"] = error_param

    log_vision_debug_step(
        debug,
        "Vision exception",
        exception_type=exception_type,
        exception_message=exception_message,
        openai_error_code=error_code,
        openai_error_param=error_param,
    )
    print(f"[Vision] Exception type: {exception_type}")
    print(f"[Vision] Exception message: {exception_message}")
    print(f"[Vision] OpenAI error code: {error_code}")
    print(f"[Vision] OpenAI error param: {error_param}")
    return exception_type, exception_message


def _sanitized_filename_text(text):
    text = re.sub(r"https?://", "", str(text or ""))
    text = re.sub(r"www\.", "", text)
    text = re.sub(r"[^a-zA-Z0-9_-]+", "_", text)
    return text.strip("_") or "recipe"


def safe_filename(text):
    """Return the legacy deterministic filename used by saved records and R2 keys."""
    return _sanitized_filename_text(text)[:120]


def safe_unique_filename(text, max_length=120, hash_length=12):
    """Return a collision-resistant name for new local or temporary identities."""
    max_length = max(int(max_length or 120), 16)
    hash_length = min(max(int(hash_length or 12), 8), 32, max_length - 2)
    digest = hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:hash_length]
    suffix = f"_{digest}"
    prefix = _sanitized_filename_text(text)[: max_length - len(suffix)].rstrip("_")
    return f"{prefix or 'recipe'}{suffix}"


def legacy_recipe_identity_is_saved(recipe_url, output_folder=None):
    output_folder = Path(output_folder) if output_folder is not None else OUTPUT_FOLDER
    legacy_output_path = output_folder / f"{safe_filename(recipe_url)}.json"
    if not legacy_output_path.exists():
        return False

    try:
        payload = json.loads(legacy_output_path.read_text(encoding="utf-8"))
    except Exception:
        return False

    if not isinstance(payload, dict):
        return False
    expected = str(recipe_url or "").strip()
    saved_identities = (
        str(payload.get(key) or "").strip()
        for key in ("source_url", "url", "original_url")
    )
    return any(identity == expected for identity in saved_identities if identity)


def recipe_internal_filename(recipe_url, output_folder=None):
    """Resolve a compatible legacy name or a hashed name for a new long identity."""
    if len(_sanitized_filename_text(recipe_url)) <= 120:
        return safe_filename(recipe_url)
    if legacy_recipe_identity_is_saved(recipe_url, output_folder=output_folder):
        return safe_filename(recipe_url)
    return safe_unique_filename(recipe_url, max_length=80)


def recipe_output_json_path(recipe_url, output_folder=None):
    output_folder = Path(output_folder) if output_folder is not None else OUTPUT_FOLDER
    return output_folder / f"{recipe_internal_filename(recipe_url, output_folder=output_folder)}.json"


def legacy_recipe_archive_pdf_path(recipe_url):
    return PDF_FOLDER / f"{safe_filename(recipe_url)}.pdf"


def legacy_generated_recipe_pdf_path(recipe_url):
    return PDF_FOLDER / f"{safe_filename(recipe_url)}_generated_recipe.pdf"


def legacy_recipe_pdf_path(recipe_url, pdf_kind=PDF_KIND_WEBPAGE_BACKUP):
    return (
        legacy_generated_recipe_pdf_path(recipe_url)
        if pdf_kind == PDF_KIND_GENERATED_RECIPE
        else legacy_recipe_archive_pdf_path(recipe_url)
    )


def recipe_archive_pdf_path(recipe_url):
    return PDF_FOLDER / f"{recipe_internal_filename(recipe_url)}.pdf"


def generated_recipe_pdf_path(recipe_url):
    return PDF_FOLDER / f"{recipe_internal_filename(recipe_url)}_generated_recipe.pdf"


def recipe_pdf_path(recipe_url, pdf_kind=PDF_KIND_WEBPAGE_BACKUP):
    return (
        generated_recipe_pdf_path(recipe_url)
        if pdf_kind == PDF_KIND_GENERATED_RECIPE
        else recipe_archive_pdf_path(recipe_url)
    )


def recipe_archive_pdf_exists(recipe_url):
    return recipe_archive_pdf_path(recipe_url).exists()


def utc_iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


MENU_SOURCE_ITEM_QUERY_KEYS = {
    "menu_item",
    "menu_item_id",
    "menuidinput",
    "menuitemidinput",
    "ordertype",
}
MENU_SOURCE_PDF_MIN_ITEM_COUNT = 20
MENU_SOURCE_PDF_MATCH_LIMIT = 0
MENU_SOURCE_PDF_SHELL_MARKERS = (
    "Info",
    "Like",
    "Menu",
    "Today",
    "Terms and Privacy Policy",
    "Cartana LLC",
)
MENU_SOURCE_PDF_METADATA_FIELDS = (
    "menu_source_url",
    "menu_source_pdf_path",
    "menu_source_cloudflare_pdf_url",
    "menu_source_cloudflare_pdf_path",
    "menu_source_pdf_status",
    "menu_source_pdf_error",
    "source_pdf_path",
    "source_cloudflare_pdf_url",
    "source_cloudflare_pdf_path",
    "webpage_backup_pdf_path",
    "webpage_backup_pdf_url",
    "pdf_path",
    "cloudflare_pdf_url",
)
_MENU_SOURCE_PDF_LOCK = threading.RLock()
_MENU_SOURCE_PDF_CREATED_BY_JOB = {}


def _truthy_env(name):
    return str(os.getenv(name, "") or "").strip().lower() in {"1", "true", "yes", "on"}


def menu_source_query_key_is_item_specific(key):
    cleaned = str(key or "").strip().lower()
    return cleaned in MENU_SOURCE_ITEM_QUERY_KEYS


def canonical_menu_source_url(menu_url):
    menu_url = str(menu_url or "").strip()
    if not menu_url:
        return ""

    try:
        parsed = urlparse(menu_url)
    except ValueError:
        return menu_url.split("#", 1)[0].strip()

    path = parsed.path or ""
    if path.endswith("menuItem_home.action"):
        path = path.rsplit("/", 1)[0] + "/menu_home.action"

    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query or "", keep_blank_values=True)
        if not menu_source_query_key_is_item_specific(key)
    ]
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        path,
        parsed.params,
        urlencode(query_pairs, doseq=True),
        "",
    )).strip() or menu_url


def menu_source_pdf_public_url(upload_result):
    upload_result = upload_result if isinstance(upload_result, dict) else {}
    return str(
        upload_result.get("pdf_public_url")
        or upload_result.get("public_url")
        or upload_result.get("r2_public_url")
        or ""
    ).strip()


def menu_source_pdf_object_key(upload_result):
    upload_result = upload_result if isinstance(upload_result, dict) else {}
    return str(
        upload_result.get("object_key")
        or upload_result.get("r2_object_key")
        or ""
    ).strip()


def menu_source_pdf_metadata(
    menu_source_url,
    pdf_path="",
    upload_result=None,
    status="ready",
    error="",
    validation=None,
    item_count=0,
):
    menu_source_url = canonical_menu_source_url(menu_source_url)
    pdf_path_text = str(pdf_path or "").strip()
    public_url = menu_source_pdf_public_url(upload_result)
    object_key = menu_source_pdf_object_key(upload_result)
    status = str(status or "").strip() or ("ready" if pdf_path_text else "failed")
    metadata = {
        "ok": status == "ready",
        "success": status == "ready",
        "menu_source_url": menu_source_url,
        "source_url": menu_source_url,
        "menu_source_pdf_status": status,
        "menu_source_pdf_path": pdf_path_text if status == "ready" else "",
        "menu_source_cloudflare_pdf_url": public_url if status == "ready" else "",
        "menu_source_cloudflare_pdf_path": public_url if status == "ready" else "",
        "source_pdf_path": pdf_path_text if status == "ready" else "",
        "source_cloudflare_pdf_url": public_url if status == "ready" else "",
        "source_cloudflare_pdf_path": public_url if status == "ready" else "",
        "webpage_backup_pdf_path": pdf_path_text if status == "ready" else "",
        "webpage_backup_pdf_url": public_url if status == "ready" else "",
        "webpage_backup_pdf_object_key": object_key if status == "ready" else "",
        "pdf_path": pdf_path_text if status == "ready" else "",
        "cloudflare_pdf_url": public_url if status == "ready" else "",
        "pdf_kind": PDF_KIND_WEBPAGE_BACKUP,
        "item_count": int(item_count or 0),
        "validation": validation if isinstance(validation, dict) else {},
        "error": str(error or ""),
        "menu_source_pdf_error": str(error or ""),
    }
    if status == "ready":
        metadata["pdf"] = {
            PDF_KIND_WEBPAGE_BACKUP: {
                "local_path": pdf_path_text,
                "r2_object_key": object_key,
                "r2_public_url": public_url,
                "cloud_status": "uploaded" if public_url else "local_only",
            },
        }
    return metadata


def menu_source_pdf_metadata_from_result(result):
    result = result if isinstance(result, dict) else {}
    status = str(result.get("menu_source_pdf_status") or "").strip()
    path = str(
        result.get("menu_source_pdf_path")
        or result.get("source_pdf_path")
        or result.get("webpage_backup_pdf_path")
        or ""
    ).strip()
    public_url = str(
        result.get("menu_source_cloudflare_pdf_url")
        or result.get("source_cloudflare_pdf_url")
        or result.get("webpage_backup_pdf_url")
        or ""
    ).strip()
    if not status and not path and not public_url:
        return {}
    if not status:
        status = "ready" if path or public_url else "failed"
    return {
        "ok": status == "ready",
        "menu_source_url": canonical_menu_source_url(
            result.get("menu_source_url")
            or result.get("source_menu_url")
            or result.get("source_url")
            or ""
        ),
        "menu_source_pdf_status": status,
        "menu_source_pdf_path": path if status == "ready" else "",
        "menu_source_cloudflare_pdf_url": public_url if status == "ready" else "",
        "menu_source_cloudflare_pdf_path": public_url if status == "ready" else "",
        "source_pdf_path": path if status == "ready" else "",
        "source_cloudflare_pdf_url": public_url if status == "ready" else "",
        "source_cloudflare_pdf_path": public_url if status == "ready" else "",
        "webpage_backup_pdf_path": path if status == "ready" else "",
        "webpage_backup_pdf_url": public_url if status == "ready" else "",
        "pdf_path": path if status == "ready" else "",
        "cloudflare_pdf_url": public_url if status == "ready" else "",
        "error": str(result.get("menu_source_pdf_error") or result.get("error") or ""),
        "menu_source_pdf_error": str(result.get("menu_source_pdf_error") or ""),
    }


def recipe_is_menu_item_import(json_data):
    json_data = json_data if isinstance(json_data, dict) else {}
    source_type = str(json_data.get("source_type") or "").strip().lower()
    return bool(
        source_type in {"menu_item_inferred", "menu_item_stub"}
        or json_data.get("ai_inferred") and (json_data.get("source_menu_url") or json_data.get("menu_source_url"))
        or json_data.get("menu_item_name")
        or json_data.get("menu_item_id")
    )


def recipe_has_shared_menu_source_pdf(json_data):
    json_data = json_data if isinstance(json_data, dict) else {}
    return bool(
        str(json_data.get("menu_source_pdf_path") or "").strip()
        or str(json_data.get("menu_source_cloudflare_pdf_url") or "").strip()
        or str(json_data.get("menu_source_pdf_status") or "").strip() == "ready"
    )


def clear_source_pdf_metadata(json_data):
    if not isinstance(json_data, dict):
        return json_data
    for field in (
        "menu_source_pdf_path",
        "menu_source_cloudflare_pdf_url",
        "menu_source_cloudflare_pdf_path",
        "source_pdf_path",
        "source_cloudflare_pdf_url",
        "source_cloudflare_pdf_path",
        "webpage_backup_pdf_path",
        "webpage_backup_pdf_url",
        "webpage_backup_pdf_object_key",
        "webpage_backup_pdf_uploaded_at",
        "pdf_path",
        "cloudflare_pdf_url",
    ):
        json_data[field] = ""
    pdf_metadata = json_data.get("pdf") if isinstance(json_data.get("pdf"), dict) else {}
    if PDF_KIND_WEBPAGE_BACKUP in pdf_metadata:
        pdf_metadata.pop(PDF_KIND_WEBPAGE_BACKUP, None)
        json_data["pdf"] = pdf_metadata
    return json_data


def apply_menu_source_pdf_metadata(recipe, metadata):
    recipe = recipe if isinstance(recipe, dict) else {}
    metadata = menu_source_pdf_metadata_from_result(metadata)
    if not metadata:
        return recipe

    menu_source_url = canonical_menu_source_url(
        metadata.get("menu_source_url")
        or recipe.get("source_menu_url")
        or recipe.get("menu_source_url")
        or recipe.get("source_url")
        or ""
    )
    if menu_source_url:
        recipe["menu_source_url"] = menu_source_url
        recipe["source_menu_url"] = recipe.get("source_menu_url") or menu_source_url

    recipe["menu_source_pdf_status"] = metadata.get("menu_source_pdf_status", "")
    recipe["menu_source_pdf_error"] = metadata.get("menu_source_pdf_error", "")

    if metadata.get("menu_source_pdf_status") != "ready":
        clear_source_pdf_metadata(recipe)
        return recipe

    source_path = str(metadata.get("menu_source_pdf_path") or metadata.get("source_pdf_path") or "").strip()
    source_url = str(
        metadata.get("menu_source_cloudflare_pdf_url")
        or metadata.get("source_cloudflare_pdf_url")
        or ""
    ).strip()

    recipe["menu_source_pdf_path"] = source_path
    recipe["menu_source_cloudflare_pdf_url"] = source_url
    recipe["menu_source_cloudflare_pdf_path"] = source_url
    recipe["source_pdf_path"] = source_path
    recipe["source_cloudflare_pdf_url"] = source_url
    recipe["source_cloudflare_pdf_path"] = source_url
    recipe["webpage_backup_pdf_path"] = source_path
    recipe["webpage_backup_pdf_url"] = source_url
    recipe["pdf_path"] = source_path
    recipe["cloudflare_pdf_url"] = source_url

    source_metadata = recipe.get("source_metadata") if isinstance(recipe.get("source_metadata"), dict) else {}
    source_metadata.update({
        "menu_source_url": menu_source_url,
        "menu_source_pdf_path": source_path,
        "menu_source_cloudflare_pdf_url": source_url,
        "menu_source_pdf_status": "ready",
    })
    recipe["source_metadata"] = source_metadata

    pdf_metadata = recipe.get("pdf") if isinstance(recipe.get("pdf"), dict) else {}
    kind_metadata = pdf_metadata.get(PDF_KIND_WEBPAGE_BACKUP) if isinstance(pdf_metadata.get(PDF_KIND_WEBPAGE_BACKUP), dict) else {}
    kind_metadata.update({
        "local_path": source_path,
        "r2_public_url": source_url,
        "cloud_status": "uploaded" if source_url else "local_only",
    })
    if source_url:
        kind_metadata["cloudflare_r2"] = {
            "provider": "cloudflare_r2",
            "public_url": source_url,
            "cloud_status": "uploaded",
        }
    pdf_metadata[PDF_KIND_WEBPAGE_BACKUP] = kind_metadata
    recipe["pdf"] = pdf_metadata
    return recipe


def menu_source_pdf_expected_item_names(sections, limit=MENU_SOURCE_PDF_MATCH_LIMIT):
    names = []
    try:
        max_names = int(limit or 0)
    except (TypeError, ValueError):
        max_names = 0
    for item in flatten_menu_sections(sections):
        if not isinstance(item, dict):
            continue
        name = clean_recipe_text(
            item.get("item_name")
            or item.get("name")
            or item.get("title")
            or ""
        )
        if name and len(name) > 2 and name.lower() not in {value.lower() for value in names}:
            names.append(name)
        if max_names > 0 and len(names) >= max_names:
            break
    return names


def cloudflare_pdf_upload_is_usable(upload_result):
    return bool(upload_result and (upload_result.get("ok") or upload_result.get("code") == "duplicate_object"))


def pdf_metadata_field_prefix(pdf_kind):
    return (
        "generated_recipe_pdf"
        if pdf_kind == PDF_KIND_GENERATED_RECIPE
        else "webpage_backup_pdf"
    )


def attach_cloudflare_pdf_metadata(
    recipe_url,
    json_data,
    upload_result,
    pdf_path=None,
    pdf_kind=PDF_KIND_WEBPAGE_BACKUP,
):
    if not isinstance(json_data, dict):
        return json_data

    pdf_kind = PDF_KIND_GENERATED_RECIPE if pdf_kind == PDF_KIND_GENERATED_RECIPE else PDF_KIND_WEBPAGE_BACKUP
    local_path = str(pdf_path or recipe_pdf_path(recipe_url, pdf_kind))
    prefix = pdf_metadata_field_prefix(pdf_kind)

    json_data[f"{prefix}_path"] = local_path
    if pdf_kind == PDF_KIND_GENERATED_RECIPE:
        json_data["generated_pdf_path"] = local_path
        json_data["generated_cloudflare_pdf_path"] = str(json_data.get("generated_cloudflare_pdf_url") or "").strip()
    else:
        json_data["source_pdf_path"] = local_path
        json_data["source_cloudflare_pdf_path"] = str(json_data.get("source_cloudflare_pdf_url") or "").strip()
        json_data["pdf_path"] = local_path

    if not cloudflare_pdf_upload_is_usable(upload_result):
        print(
            "[recipe_pdf_fields] "
            f"action=extract_attach_local:{pdf_kind} "
            f"fields={{'source_url': {str(json_data.get('source_url') or recipe_url)!r}, "
            f"'source_pdf_path': {str(json_data.get('source_pdf_path') or '')!r}, "
            f"'source_cloudflare_pdf_url': {str(json_data.get('source_cloudflare_pdf_url') or '')!r}, "
            f"'generated_pdf_path': {str(json_data.get('generated_pdf_path') or '')!r}, "
            f"'generated_cloudflare_pdf_url': {str(json_data.get('generated_cloudflare_pdf_url') or '')!r}}}"
        )
        return json_data

    object_key = str(upload_result.get("object_key") or "").strip()
    public_url = str(upload_result.get("public_url") or "").strip()

    if not object_key or not public_url:
        return json_data

    pdf_metadata = json_data.get("pdf") if isinstance(json_data.get("pdf"), dict) else {}
    existing_kind_metadata = (
        pdf_metadata.get(pdf_kind)
        if isinstance(pdf_metadata.get(pdf_kind), dict)
        else {}
    )
    existing_r2_metadata = (
        existing_kind_metadata.get("cloudflare_r2")
        if isinstance(existing_kind_metadata.get("cloudflare_r2"), dict)
        else {}
    )
    duplicate_object = upload_result.get("code") == "duplicate_object"
    uploaded_at = str(upload_result.get("uploaded_at") or "").strip()
    if duplicate_object:
        uploaded_at = str(
            json_data.get(f"{prefix}_uploaded_at")
            or existing_kind_metadata.get("uploaded_at")
            or existing_r2_metadata.get("uploaded_at")
            or uploaded_at
            or ""
        ).strip()
    elif not uploaded_at:
        uploaded_at = utc_iso_now()
    bucket = str(
        upload_result.get("bucket")
        or existing_r2_metadata.get("bucket")
        or os.getenv("R2_BUCKET_NAME", "")
    ).strip()
    etag = str(upload_result.get("etag") or existing_kind_metadata.get("etag") or "").strip()
    sha256 = str(upload_result.get("sha256") or existing_kind_metadata.get("sha256") or "").strip().lower()
    try:
        size_bytes = max(int(upload_result.get("size_bytes") or existing_kind_metadata.get("size_bytes") or 0), 0)
    except (TypeError, ValueError):
        size_bytes = 0
    kind_metadata = {
        **(existing_kind_metadata if duplicate_object else {}),
        "local_path": local_path,
        "r2_object_key": object_key,
        "r2_public_url": public_url,
        "uploaded_at": uploaded_at,
        "cloud_status": "uploaded",
        "etag": etag,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "cloudflare_r2": {
            **(existing_r2_metadata if duplicate_object else {}),
            "provider": "cloudflare_r2",
            "bucket": bucket,
            "object_key": object_key,
            "public_url": public_url,
            "uploaded_at": uploaded_at,
            "cloud_status": "uploaded",
            "etag": etag,
            "sha256": sha256,
            "size_bytes": size_bytes,
        },
    }
    pdf_metadata[pdf_kind] = kind_metadata

    if pdf_kind == PDF_KIND_WEBPAGE_BACKUP:
        pdf_metadata["local_path"] = local_path
        pdf_metadata["r2_object_key"] = object_key
        pdf_metadata["r2_public_url"] = public_url
        pdf_metadata["uploaded_at"] = uploaded_at
        pdf_metadata["cloud_status"] = "uploaded"
        pdf_metadata["etag"] = etag
        pdf_metadata["sha256"] = sha256
        pdf_metadata["size_bytes"] = size_bytes
        pdf_metadata["cloudflare_r2"] = kind_metadata["cloudflare_r2"]

    json_data["pdf"] = pdf_metadata
    json_data[f"{prefix}_path"] = local_path
    json_data[f"{prefix}_url"] = public_url
    json_data[f"{prefix}_object_key"] = object_key
    json_data[f"{prefix}_uploaded_at"] = uploaded_at
    if pdf_kind == PDF_KIND_GENERATED_RECIPE:
        json_data["generated_pdf_path"] = local_path
        json_data["generated_cloudflare_pdf_url"] = public_url
        json_data["generated_cloudflare_pdf_path"] = public_url
    else:
        json_data["source_pdf_path"] = local_path
        json_data["source_cloudflare_pdf_url"] = public_url
        json_data["source_cloudflare_pdf_path"] = public_url
        json_data["pdf_path"] = local_path
        json_data["cloudflare_pdf_url"] = public_url

    print(
        "[recipe_pdf_fields] "
        f"action=extract_attach_cloudflare:{pdf_kind} "
        f"fields={{'source_url': {str(json_data.get('source_url') or recipe_url)!r}, "
        f"'source_pdf_path': {str(json_data.get('source_pdf_path') or '')!r}, "
        f"'source_cloudflare_pdf_url': {str(json_data.get('source_cloudflare_pdf_url') or '')!r}, "
        f"'generated_pdf_path': {str(json_data.get('generated_pdf_path') or '')!r}, "
        f"'generated_cloudflare_pdf_url': {str(json_data.get('generated_cloudflare_pdf_url') or '')!r}}}"
    )

    return json_data


def delete_local_pdf_after_cloudflare_upload(pdf_path):
    path = Path(pdf_path)

    if not cloudflare_r2_storage.delete_local_pdf_after_upload():
        return False

    try:
        path.unlink(missing_ok=True)
        return True
    except Exception as exc:
        print(f"Cloudflare R2 upload succeeded, but local PDF cleanup failed: {exc}")
        return False


def maybe_upload_recipe_archive_pdf_to_cloudflare(recipe_url, progress_callback=None):
    if not cloudflare_r2_storage.has_any_r2_config():
        return None

    pdf_path = recipe_archive_pdf_path(recipe_url)
    if not pdf_path.exists():
        return None

    if progress_callback:
        progress_callback(
            "uploading recipe PDF to Cloudflare...",
            "Saving the PDF archive to Cloudflare R2 and preparing a public link.",
        )

    object_key_path = (
        legacy_recipe_archive_pdf_path(recipe_url)
        if legacy_recipe_identity_is_saved(recipe_url)
        else pdf_path
    )
    stable_object_key = cloudflare_r2_storage.object_key_for_pdf(object_key_path)
    upload_result = cloudflare_r2_storage.upload_pdf(
        pdf_path,
        object_key=stable_object_key,
    )

    if upload_result.get("ok"):
        upload_result["fresh_upload"] = True
        upload_result["already_exists"] = False
        delete_local_pdf_after_cloudflare_upload(pdf_path)
        return upload_result

    if upload_result.get("code") == "duplicate_object":
        remote = cloudflare_r2_storage.head_pdf_object(
            upload_result.get("object_key") or stable_object_key
        )
        if remote.get("ok") and remote.get("exists"):
            upload_result.update({
                "bucket": remote.get("bucket", ""),
                "uploaded_at": remote.get("uploaded_at", ""),
                "etag": remote.get("etag", ""),
                "sha256": remote.get("sha256", ""),
                "size_bytes": remote.get("size_bytes", 0),
                "verified": True,
                "fresh_upload": False,
                "already_exists": True,
                "remote_metadata": remote,
            })
            return upload_result

        upload_result["code"] = "duplicate_verification_failed"
        upload_result["error"] = (
            remote.get("error")
            or "The existing Cloudflare R2 PDF could not be verified."
        )
        upload_result["remote_metadata"] = remote

    print(f"Cloudflare R2 recipe PDF upload failed: {upload_result.get('error', 'Unknown error')}")

    if progress_callback:
        progress_callback(
            "Cloudflare PDF upload failed - continuing recipe import...",
            upload_result.get("error", "The recipe was imported, but the PDF was not uploaded to Cloudflare."),
        )

    return upload_result


def clean_json_response(text):
    text = str(text or "").strip()
    text = text.replace("```json", "")
    text = text.replace("```", "")
    text = text.strip()

    start = text.find("{")
    end = text.rfind("}")

    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]

    text = text.replace("\r\n", " ").replace("\n", " ")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)

    return text.strip()


def default_recipe_scaling_options():
    return [dict(option) for option in DEFAULT_RECIPE_SCALING_MULTIPLIERS]


def parse_scaling_multiplier(value):
    if value is None:
        return None

    if isinstance(value, (int, float)):
        multiplier = float(value)
        return multiplier if multiplier > 0 else None

    text = html.unescape(str(value or "")).strip().lower()
    if not text:
        return None

    text = text.replace("×", "x")
    x_match = re.search(r"(\d+(?:\.\d+)?|\d+\s*/\s*\d+)\s*x\b", text)

    if x_match:
        text = x_match.group(1)
    else:
        text = text.rstrip("x").strip()

    text = re.sub(r"\s+", "", text)
    fraction_match = re.fullmatch(r"(\d+)/(\d+)", text)

    try:
        if fraction_match:
            denominator = float(fraction_match.group(2))
            if denominator == 0:
                return None
            multiplier = float(fraction_match.group(1)) / denominator
        else:
            multiplier = float(text)
    except ValueError:
        return None

    if multiplier <= 0:
        return None

    return multiplier


def scaling_multiplier_label(value):
    multiplier = parse_scaling_multiplier(value)

    if multiplier is None:
        return "1x"

    if abs(multiplier - 0.5) < 0.000001:
        return "1/2x"

    if float(multiplier).is_integer():
        return f"{int(multiplier)}x"

    return f"{multiplier:g}x"


def normalize_scaling_option(option):
    if isinstance(option, dict):
        raw_value = (
            option.get("value")
            if option.get("value") is not None
            else option.get("multiplier")
        )
        label = str(
            option.get("label")
            or option.get("text")
            or option.get("name")
            or ""
        ).strip()
    else:
        raw_value = option
        label = ""

    multiplier = parse_scaling_multiplier(raw_value)

    if multiplier is None and label:
        multiplier = parse_scaling_multiplier(label)

    if multiplier is None:
        return None

    return {
        "label": scaling_multiplier_label(multiplier),
        "value": multiplier,
    }


def normalize_scaling_options(options, default_to_common=True):
    normalized = {}

    for option in options or []:
        item = normalize_scaling_option(option)

        if not item:
            continue

        key = f"{item['value']:.6g}"
        normalized[key] = item

    if not normalized and default_to_common:
        return default_recipe_scaling_options()

    if normalized and "1" not in normalized:
        normalized["1"] = {"label": "1x", "value": 1}

    return sorted(normalized.values(), key=lambda item: item["value"])


def normalize_recipe_scaling_metadata(scaling=None, default_to_common=True):
    if not isinstance(scaling, dict):
        scaling = {}

    options = (
        scaling.get("available_multipliers")
        or scaling.get("multipliers")
        or scaling.get("scaling_multipliers")
        or []
    )
    normalized_options = normalize_scaling_options(options, default_to_common=default_to_common)

    if not normalized_options and not default_to_common:
        return None

    selected_multiplier = parse_scaling_multiplier(
        scaling.get("selected_multiplier")
        if scaling.get("selected_multiplier") is not None
        else scaling.get("scaling_multiplier")
    )
    base_multiplier = parse_scaling_multiplier(scaling.get("base_multiplier")) or 1

    option_values = [option["value"] for option in normalized_options]

    if selected_multiplier is None:
        selected_multiplier = 1 if 1 in option_values else (option_values[0] if option_values else 1)

    if normalized_options and not any(abs(option["value"] - selected_multiplier) < 0.000001 for option in normalized_options):
        normalized_options = sorted(
            [
                *normalized_options,
                {
                    "label": scaling_multiplier_label(selected_multiplier),
                    "value": selected_multiplier,
                },
            ],
            key=lambda item: item["value"],
        )

    return {
        "selected_multiplier": selected_multiplier,
        "base_multiplier": base_multiplier,
        "base_servings": str(scaling.get("base_servings") or "").strip(),
        "available_multipliers": normalized_options or default_recipe_scaling_options(),
    }


def recipe_scaling_from_data(json_data, default_to_common=True):
    if not isinstance(json_data, dict):
        return normalize_recipe_scaling_metadata(default_to_common=default_to_common)

    scaling = json_data.get("scaling")

    if isinstance(scaling, dict):
        raw_scaling = dict(scaling)
    else:
        raw_scaling = {}

    if json_data.get("scaling_multipliers") and not raw_scaling.get("available_multipliers"):
        raw_scaling["available_multipliers"] = json_data.get("scaling_multipliers")

    if json_data.get("scaling_multiplier") is not None and raw_scaling.get("selected_multiplier") is None:
        raw_scaling["selected_multiplier"] = json_data.get("scaling_multiplier")

    if json_data.get("servings") and not raw_scaling.get("base_servings"):
        raw_scaling["base_servings"] = json_data.get("servings")

    if not raw_scaling and not default_to_common:
        return None

    return normalize_recipe_scaling_metadata(raw_scaling, default_to_common=default_to_common)


def extract_recipe_scaling_from_html(html_text):
    html_text = str(html_text or "")

    if not html_text.strip():
        return None

    soup = BeautifulSoup(html_text, "html.parser")
    options = []
    selected_multiplier = None

    for element in soup.select("[data-multiplier]"):
        multiplier = parse_scaling_multiplier(element.get("data-multiplier"))

        if multiplier is None:
            multiplier = parse_scaling_multiplier(element.get_text(" ", strip=True))

        if multiplier is None:
            multiplier = parse_scaling_multiplier(element.get("aria-label"))

        if multiplier is None:
            continue

        options.append({
            "label": scaling_multiplier_label(multiplier),
            "value": multiplier,
        })

        classes = set(element.get("class") or [])
        if (
            "wprm-toggle-active" in classes
            or "active" in classes
            or str(element.get("aria-pressed") or "").lower() == "true"
            or str(element.get("aria-selected") or "").lower() == "true"
        ):
            selected_multiplier = multiplier

    if len(options) < 2:
        page_text = soup.get_text(" ", strip=True)
        multiplier_labels = re.findall(
            r"(?<![\w/])(?:\d+\s*/\s*\d+|\d+(?:\.\d+)?)\s*[x×]\b",
            page_text,
            flags=re.IGNORECASE,
        )
        options.extend({"label": label, "value": label} for label in multiplier_labels)

    normalized_options = normalize_scaling_options(options, default_to_common=False)

    if len(normalized_options) < 2:
        return None

    return normalize_recipe_scaling_metadata(
        {
            "available_multipliers": normalized_options,
            "selected_multiplier": selected_multiplier or 1,
        },
        default_to_common=False,
    )


def ensure_ingredient_base_quantities(json_data):
    if not isinstance(json_data, dict):
        return

    for item in json_data.get("ingredients", []):
        if not isinstance(item, dict):
            continue

        if item.get("base_quantity") in (None, "") and item.get("quantity") not in (None, ""):
            item["base_quantity"] = item.get("quantity")

        if item.get("base_unit") in (None, "") and item.get("unit") not in (None, ""):
            item["base_unit"] = item.get("unit")


def apply_recipe_scaling_metadata(json_data, html_text=None):
    if not isinstance(json_data, dict):
        return

    html_scaling = extract_recipe_scaling_from_html(html_text) if html_text else None
    scaling = html_scaling or recipe_scaling_from_data(json_data, default_to_common=True)

    if json_data.get("servings") and not scaling.get("base_servings"):
        scaling["base_servings"] = str(json_data.get("servings") or "").strip()

    json_data["scaling"] = scaling
    ensure_ingredient_base_quantities(json_data)


def extract_recipe_from_structured_data(recipe_url, html_text):
    soup = BeautifulSoup(html_text, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            payload = json.loads(tag.get_text(strip=True))
        except Exception:
            continue

        recipe = find_recipe_node(payload)

        if not recipe:
            continue

        ingredients = build_structured_ingredients(recipe.get("recipeIngredient", []))

        if not ingredients:
            continue

        instructions = build_structured_instructions(recipe.get("recipeInstructions", []))
        equipment = infer_equipment_from_instructions(instructions)
        add_equipment_used_to_instructions(instructions, equipment)

        json_data = {
            "source_url": recipe_url,
            "recipe_title": recipe.get("name"),
            "servings": normalize_servings(recipe.get("recipeYield")),
            **extract_recipe_info_metadata(recipe, page_text),
            "ingredients": ingredients,
            "equipment": equipment,
            "instructions": instructions,
            "nutrition": build_structured_nutrition(recipe.get("nutrition", {})),
        }
        cover_image = normalize_recipe_cover_image(
            recipe.get("image"),
            base_url=recipe_url,
            fallback_alt=recipe.get("name") or "",
            source="structured_data",
        )

        if cover_image:
            json_data["cover_image"] = cover_image

        apply_recipe_scaling_metadata(json_data, html_text)
        apply_recipe_cover_image_metadata(json_data, html_text, recipe_url)
        apply_recipe_note_metadata(json_data, html_text)

        return json_data

    return None


def find_recipe_node(payload):
    if isinstance(payload, dict):
        if node_has_recipe_type(payload):
            return payload

        graph = payload.get("@graph", [])

        if isinstance(graph, list):
            for node in graph:
                if isinstance(node, dict) and node_has_recipe_type(node):
                    return node

    if isinstance(payload, list):
        for node in payload:
            recipe = find_recipe_node(node)

            if recipe:
                return recipe

    return None


def node_has_recipe_type(node):
    node_type = node.get("@type")

    if isinstance(node_type, list):
        return "Recipe" in node_type

    return node_type == "Recipe"


def extract_recipe_info_metadata(recipe, page_text=""):
    recipe = recipe if isinstance(recipe, dict) else {}
    text_values = extract_recipe_info_from_text(page_text)

    return {
        "level": clean_recipe_info_value(
            recipe.get("recipeDifficulty")
            or recipe.get("difficulty")
            or recipe.get("level")
            or text_values.get("level")
        ),
        "total_time": clean_recipe_info_value(
            format_recipe_duration(recipe.get("totalTime"))
            or text_values.get("total_time")
        ),
        "prep_time": clean_recipe_info_value(
            format_recipe_duration(recipe.get("prepTime"))
            or text_values.get("prep_time")
        ),
        "inactive_time": clean_recipe_info_value(
            format_recipe_duration(recipe.get("inactiveTime"))
            or recipe.get("inactive_time")
            or text_values.get("inactive_time")
        ),
        "cook_time": clean_recipe_info_value(
            format_recipe_duration(recipe.get("cookTime"))
            or text_values.get("cook_time")
        ),
    }


def apply_recipe_info_metadata(json_data, html_text=None):
    if not isinstance(json_data, dict):
        return

    page_text = ""
    if html_text:
        page_text = BeautifulSoup(html_text, "html.parser").get_text(" ", strip=True)
    text_values = extract_recipe_info_from_text(page_text)

    for key in ("level", "total_time", "prep_time", "inactive_time", "cook_time"):
        if not str(json_data.get(key) or "").strip() and text_values.get(key):
            json_data[key] = text_values[key]

    apply_recipe_info_estimates(json_data)


RECIPE_INFO_ESTIMATE_DEFAULTS = {
    "servings": "4 servings",
    "level": "Easy",
    "total_time": "45 min",
    "prep_time": "15 min",
    "inactive_time": "0 min",
    "cook_time": "30 min",
}

RECIPE_INFO_ESTIMATE_ALIASES = {
    "servings": (
        "servings",
        "recipe_amount",
        "recipe_yield",
        "yield",
        "portions",
        "serves",
        "recipeYield",
    ),
    "level": ("level", "difficulty", "recipe_difficulty"),
    "total_time": ("total_time", "total", "recipe_total_time", "estimated_total_time"),
    "prep_time": ("prep_time", "prep", "recipe_prep_time", "hands_on_time"),
    "inactive_time": (
        "inactive_time",
        "inactive",
        "recipe_inactive_time",
        "rest_time",
        "waiting_time",
        "chill_time",
        "rise_time",
    ),
    "cook_time": ("cook_time", "cook", "recipe_cook_time", "cooking_time"),
}

RECIPE_INFO_EMPTY_VALUES = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "not specified",
    "unknown",
}


def apply_recipe_info_estimates(json_data):
    if not isinstance(json_data, dict) or not structured_recipe_data_is_usable(json_data):
        return

    for key, default in RECIPE_INFO_ESTIMATE_DEFAULTS.items():
        value = recipe_info_estimate_value(json_data, key)
        json_data[key] = value or default


def recipe_info_estimate_value(json_data, key):
    for alias in RECIPE_INFO_ESTIMATE_ALIASES.get(key, (key,)):
        if alias not in json_data:
            continue

        value = json_data.get(alias)
        if isinstance(value, bool) or value in (None, "", [], {}):
            continue

        if isinstance(value, (int, float)):
            if key == "servings":
                return f"{value:g} servings"
            if key.endswith("_time"):
                return f"{value:g} min"

        if isinstance(value, (list, dict)):
            continue

        cleaned = (
            clean_recipe_text(value)
            if key == "servings"
            else clean_recipe_info_value(value)
        )
        if cleaned.lower() not in RECIPE_INFO_EMPTY_VALUES:
            return cleaned

    return ""


def extract_recipe_info_from_text(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return {}

    fields = {
        "level": "Level",
        "total_time": "Total",
        "prep_time": "Prep",
        "inactive_time": "Inactive",
        "cook_time": "Cook",
    }
    stop_labels = r"Level|Total|Prep|Inactive|Cook|Yield|Nutrition Info|Save Recipe|Ingredients|Directions"
    result = {}

    for key, label in fields.items():
        match = re.search(
            rf"\b{re.escape(label)}:\s*(.*?)(?=\s+(?:{stop_labels})\b\s*:|"
            rf"\s+(?:Nutrition Info|Save Recipe|Ingredients|Directions)\b|$)",
            text,
            re.IGNORECASE,
        )
        if match:
            value = clean_recipe_info_value(match.group(1))
            if value:
                result[key] = value

    return result


def clean_recipe_info_value(value):
    value = str(value or "").strip()
    if not value:
        return ""

    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"\s+(?:Yield|Nutrition Info|Save Recipe|Ingredients|Directions)\b.*$", "", value, flags=re.I)
    return value.strip(" :-")


def format_recipe_duration(value):
    value = str(value or "").strip()
    if not value:
        return ""

    match = re.fullmatch(
        r"P(?:(?P<years>\d+(?:\.\d+)?)Y)?(?:(?P<months>\d+(?:\.\d+)?)M)?(?:(?P<days>\d+(?:\.\d+)?)D)?"
        r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<minutes>\d+(?:\.\d+)?)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?",
        value,
        re.IGNORECASE,
    )
    if not match:
        return clean_recipe_info_value(value)

    parts = []
    days = duration_number(match.group("days"))
    hours = duration_number(match.group("hours"))
    minutes = duration_number(match.group("minutes"))

    if days:
        parts.append(f"{days:g} day" + ("" if days == 1 else "s"))
    if hours:
        parts.append(f"{hours:g} hr")
    if minutes:
        parts.append(f"{minutes:g} min")

    return " ".join(parts)


def duration_number(value):
    if value is None:
        return 0

    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0

    return int(number) if number.is_integer() else number


def apply_recipe_cover_image_metadata(json_data, html_text=None, recipe_url="", fallback_alt=""):
    if not isinstance(json_data, dict):
        return

    fallback_alt = (
        str(fallback_alt or "").strip()
        or str(json_data.get("recipe_title") or "").strip()
        or "Recipe cover image"
    )
    cover_image = recipe_cover_image_from_data(
        json_data,
        base_url=recipe_url,
        fallback_alt=fallback_alt,
    )

    if not cover_image and html_text:
        cover_image = extract_recipe_cover_image_from_html(
            html_text,
            recipe_url,
            fallback_alt=fallback_alt,
        )

    if cover_image:
        if not cover_image.get("alt"):
            cover_image["alt"] = fallback_alt
        json_data["cover_image"] = cover_image


def apply_recipe_owner_metadata(json_data):
    """Stamp imported recipes with the active account without exposing secrets."""
    if not isinstance(json_data, dict):
        return

    user = current_public_user()

    if not user:
        json_data.pop("owner_user_id", None)
        json_data.pop("owner_username", None)
        return

    json_data["owner_user_id"] = user.get("user_id", "")
    json_data["owner_username"] = user.get("username", "")


def recipe_cover_image_from_data(json_data, base_url="", fallback_alt=""):
    if not isinstance(json_data, dict):
        return {}

    cover_image = normalize_recipe_cover_image(
        json_data.get("cover_image"),
        base_url=base_url,
        fallback_alt=fallback_alt,
    )

    if cover_image:
        return cover_image

    for key in ("image", "images", "image_url", "thumbnail", "thumbnail_url", "thumbnailUrl"):
        cover_image = normalize_recipe_cover_image(
            json_data.get(key),
            base_url=base_url,
            fallback_alt=fallback_alt,
            source="extracted_json",
        )

        if cover_image:
            return cover_image

    return {}


def extract_recipe_cover_image_from_html(html_text, base_url="", fallback_alt=""):
    if not str(html_text or "").strip():
        return {}

    soup = BeautifulSoup(html_text or "", "html.parser")

    for tag in soup.find_all("script", attrs={"type": re.compile(r"json", re.I)}):
        try:
            payload = json.loads(tag.get_text(strip=True))
        except Exception:
            continue

        recipe = find_recipe_node(payload)
        if recipe:
            cover_image = normalize_recipe_cover_image(
                recipe.get("image"),
                base_url=base_url,
                fallback_alt=recipe.get("name") or fallback_alt,
                source="structured_data",
            )

            if cover_image:
                return cover_image

        cover_image = find_cover_image_in_json(payload, base_url, fallback_alt)
        if cover_image:
            return cover_image

    metadata_selectors = [
        ('meta[property="og:image"]', "content"),
        ('meta[property="og:image:url"]', "content"),
        ('meta[property="og:image:secure_url"]', "content"),
        ('meta[name="twitter:image"]', "content"),
        ('meta[name="twitter:image:src"]', "content"),
        ('meta[property="slick:featured_image"]', "content"),
        ('link[rel="image_src"]', "href"),
    ]

    for selector, attribute in metadata_selectors:
        tag = soup.select_one(selector)
        value = tag.get(attribute) if tag else ""
        cover_image = normalize_recipe_cover_image(
            value,
            base_url=base_url,
            fallback_alt=fallback_alt,
            source="html_metadata",
        )

        if cover_image:
            return cover_image

    return {}


def find_cover_image_in_json(payload, base_url="", fallback_alt=""):
    if isinstance(payload, dict):
        for key in (
            "image",
            "images",
            "featured_image",
            "thumbnail",
            "thumbnail_url",
            "thumbnailUrl",
            "ogImage",
        ):
            cover_image = normalize_recipe_cover_image(
                payload.get(key),
                base_url=base_url,
                fallback_alt=payload.get("name") or payload.get("title") or fallback_alt,
                source="json_metadata",
            )

            if cover_image:
                return cover_image

        for value in payload.values():
            if isinstance(value, (dict, list)):
                cover_image = find_cover_image_in_json(value, base_url, fallback_alt)
                if cover_image:
                    return cover_image

    if isinstance(payload, list):
        for item in payload:
            cover_image = find_cover_image_in_json(item, base_url, fallback_alt)
            if cover_image:
                return cover_image

    return {}


def normalize_recipe_cover_image(value, base_url="", fallback_alt="", source=""):
    if value in (None, "", []):
        return {}

    if isinstance(value, list):
        candidates = [
            candidate
            for candidate in (
                normalize_recipe_cover_image(
                    item,
                    base_url=base_url,
                    fallback_alt=fallback_alt,
                    source=source,
                )
                for item in value
            )
            if candidate
        ]

        if not candidates:
            return {}

        return max(candidates, key=cover_image_score)

    if isinstance(value, dict):
        local_path = clean_cover_image_text(value.get("path"))
        if local_path:
            cover_image = {
                "path": local_path,
                "alt": clean_cover_image_text(value.get("alt")) or fallback_alt,
                "source": clean_cover_image_text(value.get("source")) or source or "local_file",
            }
            url = clean_cover_image_text(value.get("url"))
            mime_type = clean_cover_image_text(value.get("mime_type"))
            if url:
                cover_image["url"] = absolutize_cover_image_url(url, base_url)
            if mime_type:
                cover_image["mime_type"] = mime_type
            return cover_image

        image_value = first_cover_image_value(
            value,
            "url",
            "contentUrl",
            "content_url",
            "thumbnailUrl",
            "thumbnail_url",
            "src",
            "@id",
        )

        if image_value in (None, "") and value.get("image") is not value:
            image_value = value.get("image")

        cover_image = normalize_recipe_cover_image(
            image_value,
            base_url=base_url,
            fallback_alt=(
                clean_cover_image_text(value.get("alt"))
                or clean_cover_image_text(value.get("name"))
                or clean_cover_image_text(value.get("caption"))
                or fallback_alt
            ),
            source=clean_cover_image_text(value.get("source")) or source,
        )

        if not cover_image:
            return {}

        width = normalize_cover_image_dimension(value.get("width"))
        height = normalize_cover_image_dimension(value.get("height"))
        if width:
            cover_image["width"] = width
        if height:
            cover_image["height"] = height
        return cover_image

    url = absolutize_cover_image_url(clean_cover_image_text(value), base_url)

    if not cover_image_url_looks_usable(url):
        return {}

    cover_image = {
        "url": url,
        "alt": clean_cover_image_text(fallback_alt),
        "source": clean_cover_image_text(source) or "recipe",
    }
    return {key: item for key, item in cover_image.items() if item}


def first_cover_image_value(data, *keys):
    for key in keys:
        value = data.get(key)

        if value not in (None, "", []):
            return value

    return ""


def clean_cover_image_text(value):
    return re.sub(r"\s+", " ", str(value or "").strip())


def normalize_cover_image_dimension(value):
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None

    return number if number > 0 else None


def cover_image_score(cover_image):
    width = cover_image.get("width") or 0
    height = cover_image.get("height") or 0
    area = width * height if width and height else 0
    return (1 if cover_image.get("path") else 0, area, len(cover_image.get("url") or ""))


def absolutize_cover_image_url(url, base_url=""):
    url = str(url or "").strip()

    if not url:
        return ""

    if url.startswith("data:image/"):
        return url

    if base_url:
        return urljoin(base_url, url)

    return url


def cover_image_url_looks_usable(url):
    url = str(url or "").strip()

    if not url:
        return False

    if url.startswith("data:image/"):
        return True

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False

    path = parsed.path.lower()
    blocked_path_terms = (
        "favicon",
        "apple-touch-icon",
        "/avatar",
        "/profile",
        "/author",
        "/logo",
    )

    if any(term in path for term in blocked_path_terms):
        return False

    return not path.endswith(".svg")


def normalize_servings(recipe_yield):
    if isinstance(recipe_yield, list):
        return recipe_yield[0] if recipe_yield else None

    return recipe_yield


def build_structured_ingredients(raw_ingredients):
    ingredient_rows = []
    seen = set()

    for original_text in raw_ingredients or []:
        original_text = str(original_text or "").strip()
        parsed = parse_structured_ingredient_line(original_text)
        ingredient = parsed["ingredient"]
        key = normalize_ingredient_key(ingredient)

        if not ingredient or key in seen:
            continue

        store_section = classify_store_section(ingredient)
        ingredient_row = {
            "section": None,
            "original_text": original_text,
            "quantity": parsed["quantity"],
            "recipe_qty": parsed["quantity"],
            "unit": parsed["unit"],
            "ingredient": ingredient,
            "preparation": parsed["preparation"],
            "optional": "optional" in original_text.lower(),
            "store_section": store_section,
            "store_section_order": STORE_SECTION_ORDER[store_section],
            "substitutions": parsed.get("substitutions") or [],
        }
        normalize_ingredient_unit_fields(ingredient_row)
        ingredient_rows.append(ingredient_row)
        apply_purchase_mapping_to_ingredient(ingredient_row)
        seen.add(key)

    return ingredient_rows


def parse_structured_ingredient_line(original_text):
    text = clean_recipe_text(original_text)
    preparation = extract_preparation(text)
    text_without_prep = remove_preparation_text(text, preparation)
    quantity, unit, remainder = split_quantity_unit(text_without_prep)
    inline_form_choice = parse_inline_ingredient_form_choice(
        remainder or text_without_prep,
        quantity=quantity,
        unit=unit,
        original_text=text,
    )
    substitutions = []
    if inline_form_choice:
        ingredient = inline_form_choice["ingredient"]
        preparation = clean_preparation_text(
            ", ".join(
                part
                for part in (
                    inline_form_choice["primary_preparation"],
                    preparation,
                )
                if part
            )
        )
        substitutions = [inline_form_choice["substitution"]]
    else:
        ingredient = normalize_ingredient_for_shopping_list(remainder or text_without_prep)

    return {
        "quantity": quantity,
        "unit": unit,
        "ingredient": ingredient,
        "preparation": preparation,
        "substitutions": substitutions,
    }


INLINE_INGREDIENT_FORM_CHOICES = (
    "fresh",
    "frozen",
)


def parse_inline_ingredient_form_choice(value, quantity=None, unit=None, original_text=""):
    """Parse a choice between forms of one grocery item.

    A source line such as ``1 cup fresh or frozen corn`` describes one required
    ingredient, not two grocery items named "fresh" and "frozen corn". Keep the
    first form on the main row and expose the second form through the editor's
    existing Alternatives UI.
    """
    text = clean_recipe_text(value)
    if not text:
        return None

    form_pattern = "|".join(
        re.escape(choice)
        for choice in INLINE_INGREDIENT_FORM_CHOICES
    )
    match = re.match(
        rf"^(?P<primary>{form_pattern})\s+or\s+"
        rf"(?P<alternative>{form_pattern})\s+"
        rf"(?P<ingredient>.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None

    primary_preparation = clean_preparation_text(match.group("primary"))
    alternative_preparation = clean_preparation_text(match.group("alternative"))
    if (
        not primary_preparation
        or not alternative_preparation
        or primary_preparation == alternative_preparation
    ):
        return None

    ingredient = normalize_ingredient_for_shopping_list(match.group("ingredient"))
    if not ingredient or re.search(r"\s+or\s+", ingredient, flags=re.IGNORECASE):
        return None

    alternative_label = f"{alternative_preparation} {ingredient}".strip()
    alternative_slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        normalize_ingredient_key(alternative_label),
    ).strip("-")
    alternative_original_text = " ".join(
        clean_recipe_text(part)
        for part in (
            quantity,
            unit,
            alternative_preparation,
            ingredient,
        )
        if clean_recipe_text(part)
    )
    source_text = clean_recipe_text(original_text or text)

    return {
        "ingredient": ingredient,
        "primary_preparation": primary_preparation,
        "substitution": {
            "alternative_id": f"inline-form-{alternative_slug}",
            "alternative_order": 0,
            "alternative_component_order": 0,
            "alternative_label": alternative_label,
            "ingredient": ingredient,
            "quantity": clean_recipe_text(quantity),
            "unit": clean_recipe_text(unit),
            "preparation": alternative_preparation,
            "original_text": alternative_original_text,
            "source_note": source_text,
            "optional": True,
            "preferred": False,
            "confidence": "high",
            "inferred": False,
        },
    }


def split_quantity_unit(text):
    text = re.sub(r"\s+", " ", str(text or "").strip())
    text = re.sub(r"\s*[-–—]\s*", "-", text)

    fraction_pattern = f"[{FRACTION_CHARS}]"
    quantity_value_pattern = rf"(?:\d+\s+\d+/\d+|\d+(?:[./]\d+)?|{fraction_pattern})"
    quantity_pattern = rf"{quantity_value_pattern}(?:\s*(?:-|to)\s*{quantity_value_pattern})?"
    unit_pattern = canonical_unit_alias_pattern()

    match = re.match(
        rf"^(?P<quantity>{quantity_pattern})(?:\s*(?P<unit>{unit_pattern}))?\s+(?P<ingredient>.+)$",
        text,
        flags=re.IGNORECASE,
    )

    if not match:
        unit_first_match = re.match(
            rf"^(?P<unit>{unit_pattern})\s+(?P<ingredient>.+)$",
            text,
            flags=re.IGNORECASE,
        )

        if unit_first_match:
            return (
                "1",
                unit_first_match.group("unit").strip(),
                unit_first_match.group("ingredient").strip(),
            )

    if not match:
        return None, None, text

    unit = match.group("unit")

    return (
        match.group("quantity").strip(),
        unit.strip() if unit else None,
        match.group("ingredient").strip(),
    )


_LEADING_DESCRIPTORS = frozenset("""
    boneless skinless bone-in skin-on fresh ripe firm raw lean organic unsalted
    large medium small whole peeled seeded pitted dried frozen cooked uncooked
    finely thinly sliced chopped diced minced grated shredded softened
""".split())


def split_ingredient_preparation(text):
    """Keep coordinated adjectives together until we reach the grocery item."""
    parts = [part.strip() for part in text.split(",")]
    end = 0
    while end + 1 < len(parts) and parts[end + 1]:
        words = strip_leading_amount(parts[end]).lower().split()
        if not words or not all(word in _LEADING_DESCRIPTORS for word in words):
            break
        end += 1
    return ", ".join(parts[:end + 1]), ", ".join(parts[end + 1:])


def remove_preparation_text(text, preparation):
    if not preparation:
        return text

    text = re.sub(r"\([^)]*\)", " ", text)

    if "," in text:
        text, _ = split_ingredient_preparation(text)

    for phrase in str(preparation or "").split(","):
        phrase = phrase.strip()

        if phrase:
            text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text, flags=re.IGNORECASE)

    return re.sub(r"\s+", " ", text).strip()


def classify_store_section(ingredient):
    classified = classify_ingredient_store_section(ingredient)
    if classified:
        return classified

    normalized = normalize_ingredient_key(ingredient)
    normalized = normalized.replace("*", "")

    priority_keywords = (
        ("fresh pasta dough", "PASTA, RICE & GRAINS"),
        ("pasta dough", "PASTA, RICE & GRAINS"),
        ("cocoa butter", "BAKING"),
        ("cocoa powder", "BAKING"),
        ("dutch-processed cocoa powder", "BAKING"),
        ("semisweet chocolate", "BAKING"),
        ("chocolate", "BAKING"),
        ("corn syrup", "BAKING"),
        ("confectioners' sugar", "BAKING"),
        ("confectioners sugar", "BAKING"),
        ("powdered sugar", "BAKING"),
        ("salt and pepper", "SPICES & SEASONINGS"),
        ("tomato sauce", "SAUCES & CONDIMENTS"),
        ("clarified butter", "DAIRY & EGGS"),
        ("yolk", "DAIRY & EGGS"),
        ("greek yoghurt", "DAIRY & EGGS"),
        ("greek yogurt", "DAIRY & EGGS"),
        ("mozzarella", "DAIRY & EGGS"),
        ("cheddar", "DAIRY & EGGS"),
        ("pepperoni", "MEAT & SEAFOOD"),
        ("bread crumbs", "PASTA, RICE & GRAINS"),
        ("breadcrumbs", "PASTA, RICE & GRAINS"),
        ("bread", "BAKERY"),
        ("garlic powder", "SPICES & SEASONINGS"),
        ("onion powder", "SPICES & SEASONINGS"),
        ("italian herb seasoning", "SPICES & SEASONINGS"),
    )

    for keyword, section in priority_keywords:
        if re.search(rf"\b{re.escape(keyword)}s?\b", normalized):
            return section

    for keyword, section in INGREDIENT_STORE_SECTIONS.items():
        if re.search(rf"\b{re.escape(keyword)}s?\b", normalized):
            return section

    produce_words = (
        "basil",
        "lemon",
        "zest",
        "onion",
        "garlic",
        "tomato",
        "spinach",
        "parsley",
        "cilantro",
    )

    if any(re.search(rf"\b{word}s?\b", normalized) for word in produce_words):
        return "PRODUCE"

    return "MISC"


def extract_preparation(original_text):
    text = clean_recipe_text(original_text)
    usage_modifiers = [
        "to taste",
        "as desired",
        "for garnish",
        "for garnishing",
        "for serving",
        "sliced lengthways",
        "sliced lengthwise",
        "sliced",
        "chopped",
        "diced",
        "minced",
    ]
    ingredient, comma_tail = split_ingredient_preparation(text)
    lowered = ingredient.lower()
    matched_modifiers = []
    for modifier in sorted(usage_modifiers, key=len, reverse=True):
        if not re.search(rf"\b{re.escape(modifier)}\b", lowered):
            continue

        if any(modifier in existing for existing in matched_modifiers):
            continue

        matched_modifiers.append(modifier)

    parenthetical_matches = [
        match.strip()
        for match in re.findall(r"\(([^)]*)\)", text)
        if match.strip() and not re.search(r"\d", match)
    ]

    preparation_parts = []
    preparation_parts.extend(matched_modifiers)
    preparation_parts.extend(parenthetical_matches)

    if comma_tail and not comma_tail.lower().startswith("or "):
        preparation_parts.append(comma_tail)

    if preparation_parts:
        return clean_preparation_text(", ".join(preparation_parts))

    return None


def clean_preparation_text(text):
    value = clean_recipe_text(text).lower()
    replacements = {
        "mleted": "melted",
    }

    for bad_value, good_value in replacements.items():
        value = value.replace(bad_value, good_value)

    parts = []
    seen = set()

    for part in value.split(","):
        part = part.strip()

        if part and part not in seen:
            parts.append(part)
            seen.add(part)

    return ", ".join(parts).strip() or None


def clean_recipe_text(text):
    value = normalize_fraction_text(html.unescape(str(text or "")))
    return re.sub(r"\s+", " ", value).strip()


def build_structured_instructions(raw_instructions):
    flattened = flatten_instruction_nodes(raw_instructions)
    instructions = []

    for index, instruction in enumerate(flattened, start=1):
        instruction = clean_recipe_text(instruction)

        if instruction:
            instructions.append({
                "section": None,
                "step_number": index,
                "instruction": instruction,
                "temperature": None,
                "time": None,
                "equipment_used": [],
            })

    return instructions


def infer_equipment_from_instructions(instructions):
    inferred = {}

    for step in instructions or []:
        instruction = step.get("instruction", "") if isinstance(step, dict) else str(step or "")
        for equipment_name, category, patterns in EQUIPMENT_INFERENCE_RULES:
            if any(re.search(pattern, instruction, flags=re.IGNORECASE) for pattern in patterns):
                inferred[equipment_name] = {
                    "name": equipment_name,
                    "category": category,
                }

    return [
        inferred[name]
        for name in sorted(inferred)
    ]


def equipment_item_name(item):
    if isinstance(item, dict):
        return str(
            item.get("name")
            or item.get("equipment")
            or item.get("text")
            or ""
        ).strip()

    return str(item or "").strip()


def add_equipment_used_to_instructions(instructions, equipment):
    equipment_names = [
        name
        for name in (equipment_item_name(item) for item in equipment or [])
        if name
    ]

    for step in instructions or []:
        if not isinstance(step, dict):
            continue

        # A user's explicit selection (including none) takes precedence over
        # matches in the instruction text. Drop references to removed tools.
        if step.get("equipment_used_manual") is True and isinstance(step.get("equipment_used"), list):
            step["equipment_used"] = [name for name in equipment_names if name in step["equipment_used"]]
            continue

        instruction = step.get("instruction", "")
        used = []

        for equipment_name in equipment_names:
            patterns = EQUIPMENT_PATTERNS_BY_NAME.get(equipment_name, [])
            if any(re.search(pattern, instruction, flags=re.IGNORECASE) for pattern in patterns):
                used.append(equipment_name)

        step["equipment_used"] = used


def flatten_instruction_nodes(raw_instructions):
    if isinstance(raw_instructions, str):
        return [raw_instructions]

    if not isinstance(raw_instructions, list):
        return []

    instructions = []

    for item in raw_instructions:
        if isinstance(item, str):
            instructions.append(item)
        elif isinstance(item, dict):
            if item.get("@type") == "HowToSection":
                instructions.extend(flatten_instruction_nodes(item.get("itemListElement", [])))
            else:
                text = item.get("text") or item.get("name")
                if text:
                    instructions.append(text)

    return instructions


def build_structured_nutrition(nutrition):
    nutrition = nutrition or {}

    return {
        "serving_basis": "per serving" if nutrition.get("servingSize") else None,
        "calories": nutrition.get("calories"),
        "carbohydrates": nutrition.get("carbohydrateContent"),
        "protein": nutrition.get("proteinContent"),
        "fat": nutrition.get("fatContent"),
        "saturated_fat": nutrition.get("saturatedFatContent"),
        "polyunsaturated_fat": nutrition.get("polyunsaturatedFatContent"),
        "monounsaturated_fat": nutrition.get("monounsaturatedFatContent"),
        "trans_fat": nutrition.get("transFatContent"),
        "cholesterol": nutrition.get("cholesterolContent"),
        "sodium": nutrition.get("sodiumContent"),
        "potassium": nutrition.get("potassiumContent"),
        "fiber": nutrition.get("fiberContent"),
        "sugar": nutrition.get("sugarContent"),
        "vitamin_a": nutrition.get("vitaminAContent"),
        "vitamin_c": nutrition.get("vitaminCContent"),
        "calcium": nutrition.get("calciumContent"),
        "iron": nutrition.get("ironContent"),
        "other": [],
    }


def fetch_recipe_page(recipe_url, progress_callback=None):
    print(f"Fetching recipe page: {recipe_url}")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }

    html_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PAGE_HTML.html"

    try:
        response = requests.get(recipe_url, headers=headers, timeout=(8, 15))
        response.raise_for_status()
        html_text = response.text
        html_path.write_text(html_text, encoding="utf-8")
    except Exception as exc:
        if is_forbidden_response(exc) and os.getenv("DISABLE_BROWSER_RECIPE_FETCH") != "1":
            if progress_callback:
                progress_callback(
                    "website blocked direct download - trying browser fetch...",
                    "The site returned 403, so Chrome is opening the page to grab the HTML.",
                )

            try:
                html_text = fetch_recipe_page_with_browser(recipe_url)
                html_path.write_text(html_text, encoding="utf-8")
            except Exception as browser_exc:
                if html_path.exists() and os.getenv("DISABLE_RECIPE_HTML_CACHE_FALLBACK") != "1":
                    print(f"Browser fetch failed; using cached HTML: {html_path}")
                    html_text = html_path.read_text(encoding="utf-8")
                else:
                    raise RuntimeError(
                        "Website blocked automated download with 403 Forbidden, "
                        f"and browser fallback failed: {browser_exc}"
                    ) from browser_exc
        elif html_path.exists() and os.getenv("DISABLE_RECIPE_HTML_CACHE_FALLBACK") != "1":
            print(f"Live fetch failed; using cached HTML: {html_path}")
            html_text = html_path.read_text(encoding="utf-8")
        else:
            raise

    archive_recipe_page_pdf(
        recipe_url,
        html_text,
        html_path,
        progress_callback=progress_callback,
    )

    if progress_callback:
        progress_callback(
            "HTML downloaded - reading recipe card data...",
            "Reading structured recipe data from the webpage HTML.",
        )

    soup = BeautifulSoup(html_text, "html.parser")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    page_text = soup.get_text(" ", strip=True)
    page_text = re.sub(r"\s+", " ", page_text).strip()

    if len(page_text) > MAX_PAGE_TEXT_CHARS:
        page_text = page_text[:MAX_PAGE_TEXT_CHARS]

    raw_page_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PAGE_TEXT.txt"
    raw_page_path.write_text(page_text, encoding="utf-8")

    print(f"Loaded webpage text: {len(page_text)} characters")

    return html_text, page_text


def is_social_video_url(recipe_url):
    host = urlparse(str(recipe_url or "")).netloc.lower()
    return any(
        domain in host
        for domain in (
            "youtube.com",
            "youtu.be",
            "instagram.com",
        )
    )


def canonical_social_video_url(recipe_url):
    recipe_url = str(recipe_url or "").strip()
    parsed = urlparse(recipe_url)
    host = parsed.netloc.lower()

    if not parsed.scheme or not parsed.netloc:
        return recipe_url

    parts = [part for part in parsed.path.split("/") if part]

    if "instagram.com" in host and len(parts) >= 2 and parts[0].lower() in {"reel", "reels"}:
        return f"https://www.instagram.com/reel/{parts[1]}/"

    if "youtube.com" in host and len(parts) >= 2 and parts[0].lower() == "shorts":
        return f"https://www.youtube.com/shorts/{parts[1]}"

    if "youtu.be" in host and parts:
        return f"https://youtu.be/{parts[0]}"

    return recipe_url


def extract_recipe_from_social_video_url(recipe_url, progress_callback=None):
    recipe_url = canonical_social_video_url(recipe_url)

    if progress_callback:
        progress_callback(
            "reading social/video recipe text...",
            "Looking for title, caption, description, and transcript text.",
        )

    html_text, page_text = fetch_social_video_text(
        recipe_url,
        progress_callback=progress_callback,
    )
    cover_image = (
        extract_recipe_cover_image_from_html(html_text, recipe_url)
        or load_social_video_cover_image(recipe_url)
    )

    if not has_meaningful_social_video_text(page_text):
        fallback_result = extract_recipe_from_social_video_audio_images(
            recipe_url,
            page_text,
            cover_image=cover_image,
            progress_callback=progress_callback,
        )
        if fallback_result and fallback_result.get("ingredients"):
            return fallback_result

        return {
            "ok": False,
            "source_url": recipe_url,
            "error": "No public caption, description, or transcript text was found for that video URL.",
            "ingredients": [],
        }

    local_json_data = extract_recipe_from_social_video_text(recipe_url, page_text)
    if not isinstance(local_json_data, dict):
        local_json_data = {
            "source_url": recipe_url,
            "ingredients": [],
            "equipment": [],
            "instructions": [],
            "nutrition": empty_nutrition(),
        }

    if cover_image:
        local_json_data["cover_image"] = cover_image

    if structured_recipe_data_is_usable(local_json_data):
        if os.getenv("OPENAI_API_KEY") and social_video_result_needs_audio_image_enrichment(local_json_data):
            audio_image_result = extract_recipe_from_social_video_audio_images(
                recipe_url,
                page_text,
                cover_image=cover_image,
                progress_callback=progress_callback,
            )

            if audio_image_result and audio_image_result.get("ingredients"):
                return audio_image_result

        result_json_data = local_json_data
        extraction_method = "social_video_text"

        if os.getenv("OPENAI_API_KEY"):
            enriched_json_data = extract_video_recipe_pdf_data_with_openai(
                recipe_url,
                page_text,
                progress_callback=progress_callback,
            )

            if structured_recipe_data_is_usable(enriched_json_data):
                result_json_data = enriched_json_data
                extraction_method = "social_video_text_openai_estimates"

                if cover_image:
                    result_json_data["cover_image"] = cover_image

        archive_social_video_text_pdf(
            recipe_url,
            page_text,
            structured_recipe_data=result_json_data,
            prefer_openai=False,
            progress_callback=progress_callback,
        )
        save_extracted_recipe_json(recipe_url, result_json_data, source_text=page_text)

        if progress_callback:
            if extraction_method == "social_video_text_openai_estimates":
                progress_callback(
                    "video recipe estimates added.",
                    "ChatGPT filled missing recipe amount, timing, quantities, and nutrition where the video text supported estimates.",
                )
            else:
                progress_callback(
                    "recipe text parsed without OpenAI API fallback.",
                    "The public video description included ingredient and cooking-step sections.",
                )

        return build_extract_result(recipe_url, result_json_data, extraction_method)

    if not os.getenv("OPENAI_API_KEY"):
        archive_social_video_text_pdf(
            recipe_url,
            page_text,
            structured_recipe_data=local_json_data,
            progress_callback=progress_callback,
        )
        return {
            "ok": False,
            "source_url": recipe_url,
            "error": "Missing OPENAI_API_KEY environment variable.",
            "ingredients": [],
        }

    if progress_callback:
        progress_callback(
            "sending video text to OpenAI API...",
            "ChatGPT is extracting recipe details from the public video text.",
        )

    response_text = send_prompt_to_openai(
        build_social_video_prompt(recipe_url, page_text[:MAX_SOCIAL_VIDEO_PROMPT_CHARS])
    )
    raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_API_RESPONSE.txt"
    raw_api_path.write_text(response_text, encoding="utf-8")

    success, json_data = save_json_response(recipe_url, response_text, source_text=page_text)

    if not success or not json_data:
        fallback_result = extract_recipe_from_social_video_audio_images(
            recipe_url,
            page_text,
            cover_image=cover_image,
            progress_callback=progress_callback,
        )
        if fallback_result and fallback_result.get("ingredients"):
            return fallback_result

        archive_social_video_text_pdf(
            recipe_url,
            page_text,
            progress_callback=progress_callback,
        )
        return {
            "ok": False,
            "source_url": recipe_url,
            "error": "Invalid JSON returned by OpenAI.",
            "ingredients": [],
        }

    json_data["source_url"] = recipe_url
    if cover_image:
        json_data["cover_image"] = cover_image
    archive_social_video_text_pdf(
        recipe_url,
        page_text,
        structured_recipe_data=json_data,
        progress_callback=progress_callback,
    )
    result = build_extract_result(recipe_url, json_data, "social_video")

    if social_video_result_needs_audio_image_enrichment(json_data):
        audio_image_result = extract_recipe_from_social_video_audio_images(
            recipe_url,
            page_text,
            cover_image=cover_image,
            progress_callback=progress_callback,
        )

        if audio_image_result and audio_image_result.get("ingredients"):
            return audio_image_result

    if not result.get("ingredients"):
        fallback_result = extract_recipe_from_social_video_audio_images(
            recipe_url,
            page_text,
            cover_image=cover_image,
            progress_callback=progress_callback,
        )
        if fallback_result and fallback_result.get("ingredients"):
            return fallback_result

        return {
            "ok": False,
            "source_url": recipe_url,
            "error": "No ingredients were found in the public title, caption, description, or transcript text.",
            "ingredients": [],
            "raw": json_data,
            "extraction_method": "social_video",
        }

    save_extracted_recipe_json(recipe_url, json_data, source_text=page_text)
    return result


def fetch_social_video_text(recipe_url, progress_callback=None):
    recipe_url = canonical_social_video_url(recipe_url)
    raw_page_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_TEXT.txt"
    cached_page_text = load_cached_social_video_text(raw_page_path)

    if social_video_text_is_ready_for_extraction(recipe_url, cached_page_text):
        return "", cached_page_text

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    html_text = ""
    page_text = ""
    direct_error = None

    try:
        response = requests.get(recipe_url, headers=headers, timeout=(5, 10))
        response.raise_for_status()
        html_text = response.text
    except Exception as exc:
        if has_meaningful_social_video_text(cached_page_text):
            return "", cached_page_text
        direct_error = exc
    else:
        html_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_HTML.html"
        html_path.write_text(html_text, encoding="utf-8")
        page_text = build_social_video_page_text(recipe_url, html_text)

        if social_video_text_is_ready_for_extraction(recipe_url, page_text):
            raw_page_path.write_text(page_text, encoding="utf-8")
            return html_text, page_text

    instagram_result = fetch_instagram_embed_text(
        recipe_url,
        headers=headers,
        progress_callback=progress_callback,
    )

    if instagram_result and social_video_text_is_ready_for_extraction(recipe_url, instagram_result[1]):
        html_text, page_text = instagram_result
        raw_page_path.write_text(page_text, encoding="utf-8")
        return html_text, page_text

    downloader_result = fetch_social_video_text_with_downloader(
        recipe_url,
        progress_callback=progress_callback,
    )

    if downloader_result and has_meaningful_social_video_text(downloader_result[1]):
        html_text, page_text = downloader_result
        raw_page_path.write_text(page_text, encoding="utf-8")
        return html_text, page_text

    browser_result = fetch_social_video_text_with_browser(
        recipe_url,
        progress_callback=progress_callback,
    )

    if browser_result and social_video_text_is_ready_for_extraction(recipe_url, browser_result[1]):
        html_text, page_text = browser_result
        raw_page_path.write_text(page_text, encoding="utf-8")
        return html_text, page_text

    if direct_error:
        raise direct_error

    raw_page_path.write_text(page_text, encoding="utf-8")
    return html_text, page_text


def social_video_text_is_ready_for_extraction(recipe_url, page_text):
    if not has_meaningful_social_video_text(page_text):
        return False

    if re.search(r"\btranscript\s*:", str(page_text or ""), flags=re.IGNORECASE):
        return True

    local_json_data = extract_recipe_from_social_video_text(recipe_url, page_text)
    return structured_recipe_data_is_usable(local_json_data)


def build_social_video_page_text(recipe_url, html_text, include_visible_text=False):
    metadata = extract_social_metadata(html_text)

    try:
        transcript = extract_youtube_transcript(recipe_url, html_text)
    except Exception as exc:
        transcript = ""
        transcript_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_TRANSCRIPT_ERROR.txt"
        transcript_error_path.write_text(str(exc), encoding="utf-8")

    parts = [
        f"Title: {metadata.get('title')}" if metadata.get("title") else "",
        f"Description: {metadata.get('description')}" if metadata.get("description") else "",
        f"Transcript: {transcript}" if transcript else "",
    ]

    if include_visible_text:
        visible_text = extract_visible_social_page_text(html_text)

        if visible_text:
            parts.append(f"Visible text: {visible_text}")

    page_text = "\n\n".join(part for part in parts if part).strip()

    if len(page_text) > MAX_PAGE_TEXT_CHARS:
        page_text = page_text[:MAX_PAGE_TEXT_CHARS]

    return page_text


def fetch_instagram_embed_text(recipe_url, headers=None, progress_callback=None):
    embed_url = instagram_embed_url(recipe_url)

    if not embed_url:
        return None

    if progress_callback:
        progress_callback(
            "opening Instagram embed page...",
            "Trying Instagram's public embed page for caption text.",
        )

    try:
        response = requests.get(embed_url, headers=headers or {}, timeout=(5, 10))
        response.raise_for_status()
    except Exception:
        return None

    html_text = response.text

    if not html_text:
        return None

    html_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_INSTAGRAM_EMBED_HTML.html"
    html_path.write_text(html_text, encoding="utf-8")
    page_text = build_social_video_page_text(
        recipe_url,
        html_text,
        include_visible_text=True,
    )

    return html_text, page_text


def instagram_embed_url(recipe_url):
    parsed = urlparse(str(recipe_url or ""))
    host = parsed.netloc.lower()

    if "instagram.com" not in host:
        return None

    parts = [part for part in parsed.path.split("/") if part]

    if len(parts) < 2 or parts[0] not in {"p", "reel", "tv"}:
        return None

    return f"https://www.instagram.com/{parts[0]}/{parts[1]}/embed/captioned/"


def fetch_social_video_text_with_browser(recipe_url, progress_callback=None):
    if os.getenv("DISABLE_BROWSER_RECIPE_FETCH") == "1":
        return None

    if progress_callback:
        progress_callback(
            "opening video page in browser...",
            "The public video page is being opened like a normal webpage to read rendered text.",
        )

    for target_url in social_browser_candidate_urls(recipe_url):
        try:
            html_text = fetch_recipe_page_with_browser(target_url)
        except Exception:
            continue

        if not html_text:
            continue

        suffix = (
            "INSTAGRAM_EMBED_BROWSER_HTML"
            if target_url != recipe_url and instagram_embed_url(recipe_url) == target_url
            else "SOCIAL_BROWSER_HTML"
        )
        html_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_{suffix}.html"
        html_path.write_text(html_text, encoding="utf-8")
        page_text = build_social_video_page_text(
            recipe_url,
            html_text,
            include_visible_text=True,
        )

        if has_meaningful_social_video_text(page_text):
            return html_text, page_text

    return None


def social_browser_candidate_urls(recipe_url):
    urls = [recipe_url]
    embed_url = instagram_embed_url(recipe_url)

    if embed_url and embed_url not in urls:
        urls.append(embed_url)

    return urls


def fetch_social_video_text_with_downloader(recipe_url, progress_callback=None):
    if os.getenv("DISABLE_VIDEO_DOWNLOADER") == "1":
        return None

    if progress_callback:
        progress_callback(
            "checking video metadata with yt-dlp...",
            "Trying video captions, description, and audio when the public page text is unavailable.",
        )

    info = fetch_social_video_ytdlp_info(recipe_url)
    if not info:
        return None

    cover_image = (
        extract_recipe_cover_image_from_ytdlp_info(info)
        or extract_social_video_frame_cover_image(recipe_url, info)
    )
    save_social_video_cover_image(
        recipe_url,
        cover_image,
    )

    page_text = build_ytdlp_page_text(recipe_url, info)

    if has_meaningful_social_video_text(page_text):
        local_json_data = extract_recipe_from_social_video_text(recipe_url, page_text)

        if structured_recipe_data_is_usable(local_json_data):
            raw_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_YTDLP_TEXT.txt"
            raw_path.write_text(page_text, encoding="utf-8")
            return "", page_text

        transcript = transcribe_social_video_audio(
            recipe_url,
            info,
            progress_callback=progress_callback,
        )

        if transcript:
            page_text = append_social_transcript_text(page_text, transcript)

        raw_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_YTDLP_TEXT.txt"
        raw_path.write_text(page_text, encoding="utf-8")
        return "", page_text

    transcript = transcribe_social_video_audio(recipe_url, info, progress_callback=progress_callback)

    if not transcript:
        return None

    parts = [
        f"Title: {clean_recipe_text(info.get('title'))}" if info.get("title") else "",
        f"Description: {clean_recipe_text(info.get('description'))}" if info.get("description") else "",
        f"Transcript: {transcript}",
    ]
    page_text = "\n\n".join(part for part in parts if part).strip()

    if len(page_text) > MAX_PAGE_TEXT_CHARS:
        page_text = page_text[:MAX_PAGE_TEXT_CHARS]

    raw_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_YTDLP_TRANSCRIBED_TEXT.txt"
    raw_path.write_text(page_text, encoding="utf-8")
    return "", page_text


def fetch_social_video_ytdlp_info(recipe_url):
    if os.getenv("DISABLE_VIDEO_DOWNLOADER") == "1":
        return {}

    try:
        import yt_dlp
    except Exception as exc:
        write_social_downloader_error(recipe_url, f"yt-dlp is not installed: {exc}")
        return {}

    try:
        with yt_dlp.YoutubeDL(build_ytdlp_options(recipe_url, download=False)) as ydl:
            info = ydl.extract_info(recipe_url, download=False)
    except Exception as exc:
        write_social_downloader_error(recipe_url, exc)
        return {}

    return info if isinstance(info, dict) else {}


def append_social_transcript_text(page_text, transcript):
    transcript = clean_recipe_text(transcript)

    if not transcript:
        return page_text

    if "Transcript:" in str(page_text or ""):
        return page_text

    combined = f"{page_text}\n\nTranscript: {transcript}".strip()

    if len(combined) > MAX_PAGE_TEXT_CHARS:
        combined = combined[:MAX_PAGE_TEXT_CHARS]

    return combined


def extract_recipe_from_social_video_audio_images(recipe_url, page_text="", cover_image=None, progress_callback=None):
    if not os.getenv("OPENAI_API_KEY"):
        return None

    if progress_callback:
        progress_callback(
            "checking video audio and images with OpenAI...",
            "The app is combining audio transcription and video images to fill missing recipe details.",
        )

    context = build_social_video_audio_image_context(
        recipe_url,
        page_text=page_text,
        cover_image=cover_image,
        progress_callback=progress_callback,
    )
    image_urls = context.get("image_urls", [])
    combined_text = context.get("text", "")
    cover_image = context.get("cover_image") or cover_image

    if not combined_text and not image_urls:
        return None

    try:
        response_text = send_social_video_audio_image_prompt_to_openai(
            build_social_video_audio_image_prompt(recipe_url, combined_text),
            image_urls,
        )
    except Exception as exc:
        write_social_downloader_error(recipe_url, f"Social video audio/image OpenAI fallback failed: {exc}")
        return None

    raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_AUDIO_IMAGE_API_RESPONSE.txt"
    raw_api_path.write_text(response_text, encoding="utf-8")

    try:
        preview_data = json.loads(clean_json_response(response_text))
        if isinstance(preview_data, dict):
            archive_social_video_text_pdf(
                recipe_url,
                combined_text,
                structured_recipe_data=preview_data,
                progress_callback=progress_callback,
            )
    except Exception:
        pass

    success, json_data = save_json_response(recipe_url, response_text, source_text=combined_text)

    if not success or not isinstance(json_data, dict):
        return None

    if cover_image and not json_data.get("cover_image"):
        json_data["cover_image"] = cover_image

    json_data = complete_social_video_recipe_with_openai_if_needed(
        recipe_url,
        json_data,
        combined_text,
        image_urls,
        cover_image=cover_image,
        progress_callback=progress_callback,
    )

    result = build_extract_result(recipe_url, json_data, "social_video_audio_image")
    return result if result.get("ingredients") else None


def build_social_video_audio_image_context(recipe_url, page_text="", cover_image=None, progress_callback=None):
    info = fetch_social_video_ytdlp_info(recipe_url)
    cover_image = (
        cover_image
        or extract_recipe_cover_image_from_ytdlp_info(info)
        or extract_social_video_frame_cover_image(recipe_url, info)
    )
    if cover_image:
        save_social_video_cover_image(recipe_url, cover_image)

    image_urls = social_video_image_urls_from_info(info, cover_image=cover_image)
    text_parts = []
    page_text = clean_recipe_text(page_text)

    if page_text:
        text_parts.append(page_text)

    if info:
        info_text = build_ytdlp_page_text(recipe_url, info)
        if info_text and info_text not in text_parts:
            text_parts.append(info_text)

        transcript = transcribe_social_video_audio(
            recipe_url,
            info,
            progress_callback=progress_callback,
        )
        if transcript:
            text_parts.append(f"Audio transcript: {transcript}")

    combined_text = "\n\n".join(part for part in text_parts if part).strip()

    if len(combined_text) > MAX_PAGE_TEXT_CHARS:
        combined_text = combined_text[:MAX_PAGE_TEXT_CHARS]

    return {
        "text": combined_text,
        "image_urls": image_urls[:MAX_SOCIAL_VIDEO_IMAGE_URLS],
        "cover_image": cover_image,
    }


def social_video_image_urls_from_info(info, cover_image=None):
    candidates = []
    seen = set()

    def add_candidate(candidate):
        normalized = normalize_recipe_cover_image(
            candidate,
            fallback_alt=clean_recipe_text((info or {}).get("title") or "") or "Recipe video image",
            source="video_thumbnail",
        )
        url = social_video_openai_image_url(normalized)
        if not url or url in seen:
            return
        seen.add(url)
        normalized["openai_url"] = url
        candidates.append(normalized)

    add_candidate(cover_image)

    if isinstance(info, dict):
        add_candidate(info.get("thumbnail"))
        for item in info.get("thumbnails") or []:
            add_candidate(item)

    candidates = sorted(candidates, key=cover_image_score, reverse=True)
    return [candidate["openai_url"] for candidate in candidates if candidate.get("openai_url")]


def social_video_openai_image_url(cover_image):
    if not isinstance(cover_image, dict):
        return ""

    url = str(cover_image.get("url") or "").strip()
    if url.startswith(("http://", "https://", "data:image/")):
        return url

    image_path = recipe_cover_image_file_path(cover_image)
    if not image_path:
        return ""

    try:
        image_bytes = image_path.read_bytes()
    except Exception:
        return ""

    if not image_bytes or len(image_bytes) > 8 * 1024 * 1024:
        return ""

    mime_type = (
        clean_cover_image_text(cover_image.get("mime_type"))
        or mimetypes.guess_type(str(image_path))[0]
        or "image/jpeg"
    )
    return f"data:{mime_type};base64,{base64.b64encode(image_bytes).decode('ascii')}"


def build_ytdlp_options(recipe_url, download=False):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 15,
        "retries": 1,
        "fragment_retries": 1,
        "skip_download": not download,
    }
    cookie_file = os.getenv("YTDLP_COOKIES_FILE")
    cookies_from_browser = os.getenv("YTDLP_COOKIES_FROM_BROWSER")
    youtube_player_clients = ytdlp_youtube_player_clients(recipe_url, download=download)

    if cookie_file:
        options["cookiefile"] = cookie_file

    if cookies_from_browser:
        options["cookiesfrombrowser"] = tuple(
            part.strip()
            for part in cookies_from_browser.split(",")
            if part.strip()
        )

    if youtube_player_clients:
        options["extractor_args"] = {
            "youtube": {
                "player_client": youtube_player_clients,
            }
        }

    if download:
        options.update({
            "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
            "outtmpl": str(VIDEO_FOLDER / f"{safe_filename(recipe_url)}.%(ext)s"),
        })

    return options


def ytdlp_youtube_player_clients(recipe_url, download=False):
    if not is_youtube_url(recipe_url):
        return []

    configured_clients = os.getenv("YTDLP_YOUTUBE_PLAYER_CLIENTS")
    if configured_clients is not None:
        configured_clients = configured_clients.strip()
        if configured_clients.lower() in {"", "none", "off", "disabled"}:
            return []
        return [
            client.strip()
            for client in configured_clients.split(",")
            if client.strip()
        ]

    if download:
        return list(DEFAULT_YOUTUBE_AUDIO_PLAYER_CLIENTS)

    return []


def is_youtube_url(recipe_url):
    host = urlparse(recipe_url or "").netloc.lower()
    return "youtube.com" in host or "youtu.be" in host


def build_ytdlp_page_text(recipe_url, info):
    parts = []
    title = clean_recipe_text(info.get("title"))
    description = clean_recipe_text(info.get("description"))
    subtitle_text = extract_ytdlp_subtitle_text(recipe_url, info)

    if title:
        parts.append(f"Title: {title}")

    if description:
        parts.append(f"Description: {description}")

    if subtitle_text:
        parts.append(f"Transcript: {subtitle_text}")

    page_text = "\n\n".join(parts).strip()

    if len(page_text) > MAX_PAGE_TEXT_CHARS:
        page_text = page_text[:MAX_PAGE_TEXT_CHARS]

    return page_text


def extract_recipe_cover_image_from_ytdlp_info(info):
    if not isinstance(info, dict):
        return {}

    fallback_alt = clean_recipe_text(info.get("title") or "") or "Recipe video cover image"
    candidates = []
    thumbnail = normalize_recipe_cover_image(
        info.get("thumbnail"),
        fallback_alt=fallback_alt,
        source="video_thumbnail",
    )

    if thumbnail:
        candidates.append(thumbnail)

    for item in info.get("thumbnails") or []:
        cover_image = normalize_recipe_cover_image(
            item,
            fallback_alt=fallback_alt,
            source="video_thumbnail",
        )

        if cover_image:
            candidates.append(cover_image)

    if not candidates:
        return {}

    return max(candidates, key=cover_image_score)


def extract_social_video_frame_cover_image(recipe_url, info=None):
    if os.getenv("DISABLE_SOCIAL_VIDEO_FRAME_COVER") == "1":
        return {}

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {}

    video_path = download_social_video_frame_source(recipe_url)
    if not video_path:
        return {}

    frame_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_TITLE_FRAME.jpg"
    timestamp = social_video_cover_frame_timestamp(info)
    if not save_video_frame_image(ffmpeg, video_path, frame_path, timestamp):
        if not save_video_frame_image(ffmpeg, video_path, frame_path, 0):
            return {}

    try:
        relative_path = frame_path.resolve().relative_to(EXTRACTOR_FOLDER.resolve())
    except Exception:
        return {}

    fallback_alt = clean_recipe_text((info or {}).get("title") or "") or "Recipe video title image"
    return normalize_recipe_cover_image(
        {
            "path": str(relative_path).replace("\\", "/"),
            "mime_type": "image/jpeg",
            "alt": fallback_alt,
            "source": "video_frame",
        },
        base_url=recipe_url,
        fallback_alt=fallback_alt,
    )


def social_video_cover_frame_timestamp(info):
    duration = 0

    if isinstance(info, dict):
        try:
            duration = float(info.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0

    if duration <= 0:
        return 1

    return min(max(duration * 0.25, 1), 8)


def download_social_video_frame_source(recipe_url):
    try:
        import yt_dlp
    except Exception as exc:
        write_social_downloader_error(recipe_url, f"yt-dlp is not installed: {exc}")
        return None

    base_name = f"{safe_filename(recipe_url)}_frame_source"
    before = set(VIDEO_FOLDER.glob(f"{base_name}.*"))
    options = build_ytdlp_options(recipe_url, download=True)
    options.update({
        "format": (
            "bestvideo[height<=720][ext=mp4]/"
            "best[height<=720][ext=mp4]/"
            "bestvideo[height<=720]/best[height<=720]/best"
        ),
        "outtmpl": str(VIDEO_FOLDER / f"{base_name}.%(ext)s"),
    })

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.extract_info(recipe_url, download=True)
    except Exception as exc:
        write_social_downloader_error(recipe_url, exc)
        return None

    candidates = [
        path
        for path in VIDEO_FOLDER.glob(f"{base_name}.*")
        if path not in before and path.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}
    ]

    if not candidates:
        candidates = [
            path
            for path in VIDEO_FOLDER.glob(f"{base_name}.*")
            if path.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov"}
        ]

    if not candidates:
        return None

    return max(candidates, key=lambda path: path.stat().st_mtime)


def save_video_frame_image(ffmpeg, video_path, frame_path, timestamp):
    frame_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        completed = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-ss",
                f"{float(timestamp):.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(frame_path),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
    except Exception:
        return False

    return completed.returncode == 0 and frame_path.exists() and frame_path.stat().st_size > 0


def social_video_cover_image_path(recipe_url):
    return RAW_FOLDER / f"{safe_filename(recipe_url)}_COVER_IMAGE.json"


def save_social_video_cover_image(recipe_url, cover_image):
    if not cover_image:
        return

    social_video_cover_image_path(recipe_url).write_text(
        json.dumps(cover_image, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def load_social_video_cover_image(recipe_url):
    cover_path = social_video_cover_image_path(recipe_url)

    if not cover_path.exists():
        return {}

    try:
        return normalize_recipe_cover_image(json.loads(cover_path.read_text(encoding="utf-8")))
    except Exception:
        return {}


def extract_ytdlp_subtitle_text(recipe_url, info):
    tracks = info.get("subtitles") or {}
    automatic_tracks = info.get("automatic_captions") or {}
    track = choose_ytdlp_subtitle_track(tracks) or choose_ytdlp_subtitle_track(automatic_tracks)

    if not track:
        return ""

    for candidate in track:
        if not isinstance(candidate, dict):
            continue

        subtitle_url = candidate.get("url")

        if not subtitle_url:
            continue

        try:
            response = requests.get(subtitle_url, timeout=(5, 12))
            response.raise_for_status()
        except Exception:
            continue

        text = parse_subtitle_text(response.text, candidate.get("ext"))

        if text:
            raw_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_YTDLP_SUBTITLES.txt"
            raw_path.write_text(text, encoding="utf-8")
            return text

    return ""


def choose_ytdlp_subtitle_track(tracks):
    if not isinstance(tracks, dict) or not tracks:
        return None

    preferred_keys = [
        key
        for key in tracks
        if str(key).lower().startswith("en")
    ]
    key = preferred_keys[0] if preferred_keys else next(iter(tracks))
    track = tracks.get(key)

    return track if isinstance(track, list) else None


def parse_subtitle_text(raw_text, ext=None):
    text = str(raw_text or "")

    if str(ext or "").lower() == "json3":
        try:
            payload = json.loads(text)
        except Exception:
            payload = {}

        events = payload.get("events", []) if isinstance(payload, dict) else []
        lines = []

        for event in events:
            for segment in event.get("segs", []) if isinstance(event, dict) else []:
                value = segment.get("utf8") if isinstance(segment, dict) else ""

                if value:
                    lines.append(value)

        return clean_recipe_text(" ".join(lines))

    lines = []

    for line in text.splitlines():
        line = line.strip()

        if not line or line.upper() == "WEBVTT":
            continue

        if re.match(r"^\d+$", line):
            continue

        if "-->" in line:
            continue

        if line.startswith(("NOTE", "STYLE", "Kind:", "Language:")):
            continue

        line = re.sub(r"<[^>]+>", " ", line)
        lines.append(line)

    return clean_recipe_text(" ".join(lines))


def transcribe_social_video_audio(recipe_url, info, progress_callback=None):
    if not os.getenv("OPENAI_API_KEY"):
        return ""

    duration = info.get("duration")

    try:
        duration_seconds = float(duration or 0)
    except (TypeError, ValueError):
        duration_seconds = 0

    if duration_seconds and duration_seconds > MAX_VIDEO_TRANSCRIPTION_SECONDS:
        write_social_downloader_error(
            recipe_url,
            f"Skipping transcription because video is {duration_seconds} seconds.",
        )
        return ""

    if progress_callback:
        progress_callback(
            "downloading video audio for transcription...",
            "No usable caption text was found, so the video audio is being transcribed.",
        )

    audio_path = download_social_video_audio(recipe_url)

    if not audio_path:
        return ""

    try:
        if audio_path.stat().st_size > MAX_VIDEO_AUDIO_BYTES:
            write_social_downloader_error(
                recipe_url,
                f"Skipping transcription because audio is {audio_path.stat().st_size} bytes.",
            )
            return ""

        transcript = send_audio_transcription_to_openai(audio_path)
    except Exception as exc:
        write_social_downloader_error(recipe_url, exc)
        return ""

    transcript = clean_recipe_text(transcript)

    if transcript:
        raw_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_AUDIO_TRANSCRIPT.txt"
        raw_path.write_text(transcript, encoding="utf-8")

    return transcript


def download_social_video_audio(recipe_url):
    try:
        import yt_dlp
    except Exception as exc:
        write_social_downloader_error(recipe_url, f"yt-dlp is not installed: {exc}")
        return None

    before = set(VIDEO_FOLDER.glob(f"{safe_filename(recipe_url)}.*"))

    try:
        with yt_dlp.YoutubeDL(build_ytdlp_options(recipe_url, download=True)) as ydl:
            ydl.extract_info(recipe_url, download=True)
    except Exception as exc:
        write_social_downloader_error(recipe_url, exc)
        return None

    candidates = [
        path
        for path in VIDEO_FOLDER.glob(f"{safe_filename(recipe_url)}.*")
        if path not in before and path.suffix.lower() in {".mp3", ".m4a", ".wav", ".webm", ".mp4"}
    ]

    if not candidates:
        candidates = [
            path
            for path in VIDEO_FOLDER.glob(f"{safe_filename(recipe_url)}.*")
            if path.suffix.lower() in {".mp3", ".m4a", ".wav", ".webm", ".mp4"}
        ]

    if not candidates:
        return None

    return max(candidates, key=lambda path: path.stat().st_mtime)


def send_audio_transcription_to_openai(audio_path):
    with audio_path.open("rb") as audio_file:
        model, _model_source = model_value_for_env("OPENAI_TRANSCRIPTION_MODEL", "whisper-1")
        response = throttled_audio_transcription(
            get_openai_client(),
            {
                "model": model,
                "file": audio_file,
                "response_format": "text" if model == "whisper-1" else "json",
            },
            action_name="audio-transcription",
            model=model,
        )
        record_openai_usage(
            response,
            "audio-transcription",
            model=model,
        )

    if isinstance(response, dict):
        return str(response.get("text") or "")
    return str(getattr(response, "text", response) or "")


def write_social_downloader_error(recipe_url, error):
    error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_YTDLP_ERROR.txt"
    error_path.write_text(str(error), encoding="utf-8")


def extract_visible_social_page_text(html_text):
    soup = BeautifulSoup(html_text or "", "html.parser")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    page_text = soup.get_text(" ", strip=True)
    page_text = re.sub(r"\s+", " ", page_text).strip()

    if len(page_text) > MAX_SOCIAL_VIDEO_PROMPT_CHARS:
        page_text = page_text[:MAX_SOCIAL_VIDEO_PROMPT_CHARS]

    return page_text


def load_cached_social_video_text(raw_page_path):
    try:
        return raw_page_path.read_text(encoding="utf-8")
    except Exception:
        return ""


def extract_recipe_from_social_video_text(recipe_url, page_text):
    title = extract_social_text_label(page_text, "title")
    plain_text = social_video_plain_text(page_text)
    ingredient_lines = extract_social_ingredient_lines(plain_text)
    instruction_lines = extract_social_instruction_lines(plain_text)

    if not ingredient_lines:
        return None

    ingredients = build_structured_ingredients(ingredient_lines)
    instructions = build_social_video_instructions(instruction_lines)

    if not ingredients:
        return None

    equipment = infer_equipment_from_instructions(instructions)
    add_equipment_used_to_instructions(instructions, equipment)

    return {
        "source_url": recipe_url,
        "display_name": title,
        "recipe_title": title,
        "servings": None,
        "ingredients": ingredients,
        "equipment": equipment,
        "instructions": instructions,
        "nutrition": empty_nutrition(),
    }


def social_video_plain_text(page_text):
    text = str(page_text or "")
    text = re.sub(r"(?im)^\s*(title|description|transcript):\s*", "", text)
    text = re.sub(r"\s+", " ", clean_recipe_text(text))
    return text.strip()


def extract_social_text_label(page_text, label):
    pattern = rf"(?ims)^\s*{re.escape(label)}:\s*(.+?)(?=^\s*(?:title|description|transcript):|\Z)"
    match = re.search(pattern, str(page_text or ""))

    if not match:
        return None

    value = clean_recipe_text(match.group(1))
    return value or None


def extract_social_ingredient_lines(text):
    match = re.search(
        r"\bingredients?\b(?P<section>.+?)(?=\b(?:cooking\s+steps?|directions?|instructions?|method|macros?|nutrition|credit|ps\b|end\s+of)\b|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    if not match:
        return []

    section = clean_social_ingredient_section(match.group("section"))
    starts = [
        found.start()
        for found in re.finditer(
            social_ingredient_start_pattern(),
            section,
            flags=re.IGNORECASE,
        )
    ]

    if not starts:
        return split_social_ingredient_lines(section)

    lines = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(section)
        line = clean_social_ingredient_line(section[start:end])

        if line:
            lines.append(line)

    return lines


def clean_social_ingredient_section(section):
    section = re.sub(r"(?:â¸»|⸻|[•·|]+)", " ", str(section or ""))
    section = re.sub(
        r"\bIf using\b.+?\b(?:baking powder|baking soda|yeast)\b",
        " ",
        section,
        flags=re.IGNORECASE,
    )
    section = re.sub(r"\bIf using\b.+?(?=\s+\d|\s+[{}]|$)".format(FRACTION_CHARS), " ", section, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", section).strip(" :-")


def social_ingredient_start_pattern():
    quantity_pattern = rf"(?:\d+\s+\d+/\d+|\d+(?:[./]\d+)?|[{FRACTION_CHARS}])"
    unit_pattern = (
        r"cups?|c|teaspoons?|tsp\.?|tablespoons?|tbsp\.?|pounds?|lbs?\.?|"
        r"ounces?|oz\.?|grams?|g|kilograms?|kg|milliliters?|ml|liters?|l|"
        r"pinch|pinches|dash|dashes|cloves?|sticks?"
    )
    return rf"(?<!\w){quantity_pattern}(?:\s*(?:-|to)\s*{quantity_pattern})?\s*(?:{unit_pattern})?\b"


def split_social_ingredient_lines(section):
    return [
        clean_social_ingredient_line(line)
        for line in re.split(r"[\n;]+", section)
        if clean_social_ingredient_line(line)
    ]


def clean_social_ingredient_line(line):
    value = clean_recipe_text(line)
    value = re.sub(r"(?:â¸»|⸻)", " ", value)
    value = re.sub(r"\bregular or\s+(.+?)\s+works too\b", r"or \1", value, flags=re.IGNORECASE)
    value = re.sub(r"\boptional\b", " optional", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip(" ,.;:-")

    if not value or len(value) > 160:
        return ""

    return value


def extract_social_instruction_lines(text):
    match = re.search(
        r"\b(?:cooking\s+steps?|directions?|instructions?|method)\b(?P<section>.+?)(?=\b(?:macros?|nutrition|credit|ps\b|end\s+of)\b|$)",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    if not match:
        return []

    section = re.sub(r"(?:â¸»|⸻)", " ", match.group("section"))
    section = re.sub(r"\s+", " ", section).strip(" :-")
    matches = list(re.finditer(r"(?:^|\s)(\d+)\.\s+", section))

    if not matches:
        return [
            clean_recipe_text(line)
            for line in re.split(r"[\n;]+", section)
            if clean_recipe_text(line)
        ]

    lines = []
    for index, found in enumerate(matches):
        start = found.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(section)
        instruction = clean_recipe_text(section[start:end])

        if instruction:
            lines.append(instruction)

    return lines


def build_social_video_instructions(instruction_lines):
    return [
        {
            "section": None,
            "step_number": index,
            "instruction": instruction,
            "temperature": extract_instruction_temperature(instruction),
            "time": extract_instruction_time(instruction),
            "equipment_used": [],
        }
        for index, instruction in enumerate(instruction_lines, start=1)
    ]


def extract_instruction_temperature(instruction):
    match = re.search(r"\b\d{2,3}\s*(?:Â°|°)?\s*[CF]\b", instruction, flags=re.IGNORECASE)
    return match.group(0) if match else None


def extract_instruction_time(instruction):
    match = re.search(r"\b\d+(?:\s*(?:-|to)\s*\d+)?\s*(?:minutes?|mins?|hours?|hrs?)\b", instruction, flags=re.IGNORECASE)
    return match.group(0) if match else None


def empty_nutrition():
    return {
        "serving_basis": None,
        "calories": None,
        "carbohydrates": None,
        "protein": None,
        "fat": None,
        "saturated_fat": None,
        "polyunsaturated_fat": None,
        "monounsaturated_fat": None,
        "trans_fat": None,
        "cholesterol": None,
        "sodium": None,
        "potassium": None,
        "fiber": None,
        "sugar": None,
        "vitamin_a": None,
        "vitamin_c": None,
        "calcium": None,
        "iron": None,
        "other": [],
    }


def has_meaningful_social_video_text(page_text):
    text = clean_recipe_text(page_text)

    if not text:
        return False

    generic_values = {
        "instagram",
        "instagram photo",
        "instagram reel",
        "watch this instagram reel",
    }
    meaningful_lines = []

    for line in str(page_text or "").splitlines():
        value = clean_recipe_text(line)

        if not value:
            continue

        content = re.sub(
            r"^(title|description|transcript):\s*",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()

        if content.lower() in generic_values:
            continue

        meaningful_lines.append(content)

    meaningful_text = " ".join(meaningful_lines).strip()
    return len(meaningful_text) >= 40


def extract_social_metadata(html_text):
    soup = BeautifulSoup(html_text or "", "html.parser")

    def meta_content(*selectors):
        for selector in selectors:
            tag = soup.select_one(selector)
            value = tag.get("content") if tag else ""

            if value:
                return clean_recipe_text(value)

        return ""

    title = meta_content(
        'meta[property="og:title"]',
        'meta[name="twitter:title"]',
        'meta[name="title"]',
    )

    if not title and soup.title and soup.title.string:
        title = clean_recipe_text(soup.title.string)

    description = meta_content(
        'meta[property="og:description"]',
        'meta[name="twitter:description"]',
        'meta[name="description"]',
    )

    player_response = extract_youtube_player_response(html_text)

    if isinstance(player_response, dict) and player_response:
        video_details = player_response.get("videoDetails") or {}
        microformat = (
            player_response.get("microformat", {})
            .get("playerMicroformatRenderer", {})
        )

        youtube_title = clean_recipe_text(video_details.get("title") or "")
        microformat_title = youtube_json_text(microformat.get("title"))
        if youtube_title:
            title = youtube_title
        elif microformat_title:
            title = microformat_title

        description_candidates = [
            description,
            clean_recipe_text(video_details.get("shortDescription") or ""),
            youtube_json_text(microformat.get("description")),
        ]
        description = max(description_candidates, key=lambda value: len(value or ""))

    return {
        "title": title,
        "description": description,
    }


def youtube_json_text(value):
    if isinstance(value, str):
        return clean_recipe_text(value)

    if not isinstance(value, dict):
        return ""

    if value.get("simpleText"):
        return clean_recipe_text(value.get("simpleText"))

    runs = value.get("runs")
    if isinstance(runs, list):
        return clean_recipe_text(
            "".join(str(run.get("text") or "") for run in runs if isinstance(run, dict))
        )

    return ""


def extract_youtube_transcript(recipe_url, html_text):
    host = urlparse(recipe_url).netloc.lower()

    if "youtube.com" not in host and "youtu.be" not in host:
        return ""

    player_response = extract_youtube_player_response(html_text)
    caption_tracks = (
        player_response.get("captions", {})
        .get("playerCaptionsTracklistRenderer", {})
        .get("captionTracks", [])
        if isinstance(player_response, dict)
        else []
    )

    if not caption_tracks:
        return ""

    preferred_track = next(
        (
            track
            for track in caption_tracks
            if str(track.get("languageCode") or "").lower().startswith("en")
        ),
        caption_tracks[0],
    )
    base_url = preferred_track.get("baseUrl")

    if not base_url:
        return ""

    transcript_url = unquote(base_url)
    response = requests.get(transcript_url, timeout=(8, 15))
    response.raise_for_status()

    root = ET.fromstring(response.text)
    text_parts = [
        clean_recipe_text("".join(node.itertext()))
        for node in root.findall(".//text")
    ]

    return " ".join(part for part in text_parts if part)


def extract_youtube_player_response(html_text):
    patterns = [
        r"ytInitialPlayerResponse\s*=\s*(\{.+?\});",
        r'"ytInitialPlayerResponse"\s*:\s*(\{.+?\})\s*,\s*"',
    ]

    for pattern in patterns:
        match = re.search(pattern, html_text or "", flags=re.DOTALL)

        if not match:
            continue

        try:
            return json.loads(match.group(1))
        except Exception:
            continue

    return {}


def build_social_video_prompt(recipe_url, page_text):
    return build_prompt(
        recipe_url,
        f"""
This content came from a social/video recipe URL.

Extract the recipe from the public title, caption, description, and transcript text below.
Ignore comments, hashtags, creator bio text, channel promotions, subscribe reminders, and unrelated social media text.

Social/video text:
{page_text}
""",
        additional_rules=social_video_estimation_rules(),
    )


def build_social_video_audio_image_prompt(recipe_url, page_text):
    return build_prompt(
        recipe_url,
        f"""
This content came from a social/video recipe URL.

Text-only extraction did not find a complete recipe. Use the available audio transcript, public title/description/caption text, and attached video images/thumbnails together.

Extract a practical recipe only when the audio or images support it.
- Use audio/transcript details for ingredient quantities and steps when present.
- Use images to identify visible ingredients, dish type, cookware, and cooking state.
- If YouTube metadata is vague, generic, clickbait, or incomplete, use the audio and images to produce the recipe fields a user can cook from.
- Ignore comments, hashtags, channel promotions, creator bio text, and unrelated social media text.
- If the media still does not contain enough recipe information, return ingredients as [].

Social/video text and audio transcript:
{page_text}
""",
        additional_rules=social_video_estimation_rules(),
    )


def social_video_estimation_rules():
    return """
========================
SOCIAL / VIDEO ESTIMATION OVERRIDE
========================
These override rules apply only because this source is a social/video recipe.
- If the video, transcript, caption, title, description, thumbnail, or attached frames support the recipe but exact metadata is missing, estimate reasonable values instead of leaving them null.
- Fill display_name with a short, card-friendly recipe name inferred from the dish. Avoid generic YouTube titles such as "new way to make..." when the video reveals the actual dish.
- Fill recipe_title with a clear recipe title inferred from the dish, ingredients, audio, and visuals. Use the public title only when it is already descriptive.
- Fill servings with the recipe amount, yield, portions, or best practical estimate, such as "4 servings", "6 portions", or "1 9-inch pan".
- Fill level with an estimated difficulty such as "Easy", "Intermediate", or "Advanced".
- Fill total_time, prep_time, inactive_time, and cook_time with practical estimates using units, such as "45 min", "1 hr 15 min", or "0 min".
- Use inactive_time for waiting, resting, chilling, cooling, or rising time when implied by the food or method. Use "0 min" when none is implied.
- For visible or clearly mentioned ingredients, estimate quantity when the exact amount is not provided. Never invent a unit that is not supported by the source; leave unit null when absent.
- Do not leave quantity blank for visible or clearly mentioned ingredients. If the video only shows the ingredient visually, choose a practical home-cook amount that matches the recipe amount.
- Use a canonical unit only when the source supports one. Use null when the source has no unit.
- Mark optional true only for garnishes, toppings, substitutions, "to taste", "as desired", or clearly optional ingredients.
- If extracted instructions are missing, too terse, or only describe what is visible without enough cooking detail, create the likely missing steps needed to cook the recipe safely and clearly.
- Improve vague steps into useful cooking directions with inferred order, temperatures, times, pan/cookware cues, and doneness cues when supported by the audio, images, dish type, or common preparation.
- Keep instructions grounded in the video/audio evidence and the identified dish. Do not add unrelated steps or ingredients.
- Fill nutrition as an estimated per serving basis when nutrition is not provided. Set serving_basis to "per serving (estimated)" and fill common nutrition fields with values and units.
- Do not invent a recipe from unrelated media. If the source does not show or describe enough to identify the dish and core ingredients, return ingredients as [].
"""


def social_video_result_needs_audio_image_enrichment(json_data):
    if not isinstance(json_data, dict):
        return True

    for key in ("display_name", "recipe_title", "prep_time", "inactive_time"):
        if not clean_recipe_text(json_data.get(key) or ""):
            return True

    ingredients = json_data.get("ingredients", [])
    if isinstance(ingredients, list):
        for item in ingredients:
            if not isinstance(item, dict):
                continue

            if not clean_recipe_text(item.get("quantity") or ""):
                return True

    instructions = json_data.get("instructions", [])
    instruction_texts = [
        clean_recipe_text(item.get("instruction") if isinstance(item, dict) else item)
        for item in instructions
        if clean_recipe_text(item.get("instruction") if isinstance(item, dict) else item)
    ] if isinstance(instructions, list) else []

    if not instruction_texts:
        return True

    if len(instruction_texts) <= 2 and len(ingredients) >= 4:
        return True

    return any(len(text.split()) < 7 for text in instruction_texts)


def social_video_ingredient_amounts_need_prediction(json_data):
    if not isinstance(json_data, dict):
        return False

    ingredients = json_data.get("ingredients", [])
    if not isinstance(ingredients, list):
        return False

    for item in ingredients:
        if not isinstance(item, dict):
            continue

        ingredient_name = clean_recipe_text(item.get("ingredient") or item.get("original_text") or "")
        if not ingredient_name:
            continue

        preparation = clean_recipe_text(item.get("preparation") or "")
        if "to taste" in preparation.lower():
            continue

        if not clean_recipe_text(item.get("quantity") or ""):
            return True

    return False


def complete_social_video_recipe_with_openai_if_needed(
    recipe_url,
    json_data,
    page_text,
    image_urls,
    cover_image=None,
    progress_callback=None,
):
    if not social_video_ingredient_amounts_need_prediction(json_data):
        return json_data

    if not os.getenv("OPENAI_API_KEY"):
        return json_data

    if progress_callback:
        progress_callback(
            "estimating missing ingredient amounts...",
            "ChatGPT is using the video audio and images to fill blank ingredient quantities where practical.",
        )

    try:
        response_text = send_social_video_audio_image_prompt_to_openai(
            build_social_video_recipe_completion_prompt(recipe_url, page_text, json_data),
            image_urls,
        )
        raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_REPAIR_API_RESPONSE.txt"
        raw_api_path.write_text(response_text, encoding="utf-8")
        repaired_data = json.loads(clean_json_response(response_text))
    except Exception as exc:
        error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_REPAIR_API_ERROR.txt"
        error_path.write_text(str(exc), encoding="utf-8")
        return json_data

    if not structured_recipe_data_is_usable(repaired_data):
        return json_data

    repaired_data["source_url"] = recipe_url
    if cover_image and not recipe_cover_image_from_data(repaired_data, base_url=recipe_url):
        repaired_data["cover_image"] = cover_image

    normalize_extracted_recipe_identity(repaired_data)
    normalize_extracted_ingredient_fields(repaired_data, source_text=page_text)
    normalize_extracted_equipment_fields(repaired_data)
    apply_recipe_info_metadata(repaired_data)
    apply_recipe_scaling_metadata(repaired_data)
    apply_recipe_cover_image_metadata(repaired_data, recipe_url=recipe_url)
    apply_recipe_owner_metadata(repaired_data)
    save_extracted_recipe_json(recipe_url, repaired_data, source_text=page_text)
    return repaired_data


def build_social_video_recipe_completion_prompt(recipe_url, page_text, json_data):
    current_recipe_json = json.dumps(json_data, ensure_ascii=False, indent=2)
    return build_prompt(
        recipe_url,
        f"""
This content came from a social/video recipe URL.

The current recipe JSON was extracted from the video's metadata, audio transcript, thumbnails, and frames, but some ingredient quantities are still blank.

Repair the current recipe JSON using the social/video text, audio transcript, and attached images.
- Return the full recipe JSON, not just the changed fields.
- Preserve existing ingredients, equipment, instructions, nutrition, and recipe metadata unless a field is blank or clearly incomplete.
- For every visible or clearly mentioned ingredient with a blank quantity, estimate a practical home-cook quantity. Do not invent a unit; leave it null unless supported by the source.
- Set quantity, unit, base_quantity, base_unit, and recipe_qty consistently for each repaired ingredient.
- If a whole-count ingredient needs no measurement unit, use quantity like "1", "2", or "8" and unit null.
- If an ingredient is optional, keep optional true and still estimate an amount when the video supports it.
- Preserve or include cover_image when present in the current JSON.

Current recipe JSON:
{current_recipe_json}

Social/video text and audio transcript:
{page_text}
""",
        additional_rules=social_video_estimation_rules(),
    )


def is_forbidden_response(exc):
    response = getattr(exc, "response", None)
    return response is not None and response.status_code == 403


def is_chrome_driver_version_mismatch(exc):
    message = str(exc or "").strip().lower()
    return (
        "session not created" in message
        and "chromedriver only supports chrome version" in message
        and "current browser version is" in message
    )


def selenium_managed_chrome_service(force_refresh=False):
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.selenium_manager import SeleniumManager

    manager_args = [
        "--browser",
        "chrome",
        "--skip-driver-in-path",
    ]
    if force_refresh:
        manager_args.append("--clear-metadata")

    paths = SeleniumManager().binary_paths(manager_args)
    driver_path = str(paths.get("driver_path") or "").strip()
    if not driver_path:
        raise RuntimeError("Selenium Manager did not return a ChromeDriver path.")
    return Service(executable_path=driver_path)


def create_selenium_managed_chrome_driver(options):
    from selenium import webdriver

    try:
        service = selenium_managed_chrome_service()
        return webdriver.Chrome(service=service, options=options)
    except Exception as exc:
        if not is_chrome_driver_version_mismatch(exc):
            raise

        print(
            "[ChromeDriver] Version mismatch detected. "
            "Refreshing Selenium driver metadata and retrying once."
        )
        refreshed_service = selenium_managed_chrome_service(force_refresh=True)
        return webdriver.Chrome(service=refreshed_service, options=options)


def create_headless_chrome_driver(
    window_size="1365,900",
    prefer_undetected=True,
    page_load_strategy="eager",
    headless=True,
    user_data_dir=None,
):
    profile_path = None
    if user_data_dir:
        try:
            profile_path = Path(user_data_dir)
            profile_path.mkdir(parents=True, exist_ok=True)
        except Exception:
            profile_path = None

    if prefer_undetected:
        try:
            import undetected_chromedriver as uc

            options = uc.ChromeOptions()
            options.page_load_strategy = page_load_strategy
            if headless:
                options.add_argument("--headless=new")
            options.add_argument("--disable-gpu")
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument(f"--window-size={window_size}")
            if profile_path:
                options.add_argument(f"--user-data-dir={profile_path}")
                options.add_argument("--no-first-run")
                options.add_argument("--no-default-browser-check")
            if not headless:
                options.add_argument("--start-maximized")
            return uc.Chrome(options=options, use_subprocess=True)
        except Exception as exc:
            if is_chrome_driver_version_mismatch(exc):
                print(
                    "[ChromeDriver] Undetected ChromeDriver is stale. "
                    "Falling back to Selenium's managed driver."
                )

    from selenium.webdriver.chrome.options import Options

    options = Options()
    options.page_load_strategy = page_load_strategy
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument(f"--window-size={window_size}")
    if profile_path:
        options.add_argument(f"--user-data-dir={profile_path}")
        options.add_argument("--no-first-run")
        options.add_argument("--no-default-browser-check")
    if not headless:
        options.add_argument("--start-maximized")
    return create_selenium_managed_chrome_driver(options)


def wait_for_browser_document(driver, timeout_seconds=8):
    deadline = time.monotonic() + timeout_seconds

    while time.monotonic() < deadline:
        try:
            ready_state = driver.execute_script("return document.readyState")
            if ready_state == "complete":
                return
        except Exception:
            pass

        time.sleep(0.25)


def browser_error_page_details(page_source="", current_url="", title=""):
    page_source = str(page_source or "")
    current_url = str(current_url or "")
    title = str(title or "")
    combined_text = "\n".join((current_url, title, page_source))
    lowered = combined_text.lower()
    compact_upper = re.sub(r"[^A-Z0-9]+", "", combined_text.upper())
    marker = next(
        (candidate for candidate in BROWSER_ERROR_DOCUMENT_MARKERS if candidate in lowered),
        "",
    )
    pattern_match = next(
        (
            match
            for pattern in BROWSER_ERROR_TEXT_PATTERNS
            if (match := re.search(pattern, combined_text, flags=re.IGNORECASE))
        ),
        None,
    )
    code_match = re.search(r"\b(?:net::)?(err_[a-z0-9_]+)\b", combined_text, flags=re.IGNORECASE)
    compact_code_key = next(
        (candidate for candidate in BROWSER_ERROR_COMPACT_CODES if candidate in compact_upper),
        "",
    )
    compact_code = BROWSER_ERROR_COMPACT_CODES.get(compact_code_key, "")
    is_error = bool(marker or pattern_match or compact_code)
    return {
        "is_error": is_error,
        "marker": marker or (pattern_match.group(0) if pattern_match else "") or compact_code,
        "error_code": compact_code or (code_match.group(1).upper() if code_match else ""),
        "current_url": current_url,
        "title": title,
    }


def browser_page_load_error(driver):
    def attribute_value(name):
        try:
            return getattr(driver, name, "")
        except Exception:
            return ""

    return browser_error_page_details(
        page_source=attribute_value("page_source"),
        current_url=attribute_value("current_url"),
        title=attribute_value("title"),
    )


def ensure_browser_page_is_printable(driver, target=""):
    details = browser_page_load_error(driver)
    if not details.get("is_error"):
        return details

    error_code = details.get("error_code") or details.get("marker") or "browser load failure"
    raise RuntimeError(
        f"Chrome could not load the PDF source ({error_code})"
        + (f": {target}" if target else ".")
    )


def prepare_page_for_pdf_print(driver, *, preserve_source_styles=False):
    wait_for_browser_document(driver, timeout_seconds=20)

    if preserve_source_styles:
        # App-owned print documents already define their layout. The webpage
        # rescue stylesheet and position resets would change the live Print UI.
        driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        wait_for_pdf_page_stability(driver)
        return

    try:
        driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "screen"})
    except Exception:
        pass

    try:
        driver.execute_script(
            """
            const existing = document.getElementById("shopping-app-pdf-print-fix");
            if (!existing) {
                const style = document.createElement("style");
                style.id = "shopping-app-pdf-print-fix";
                style.textContent = arguments[0];
                document.head.appendChild(style);
            }

            for (const element of document.querySelectorAll("*")) {
                const position = window.getComputedStyle(element).position;
                if (position === "fixed" || position === "sticky") {
                    element.style.setProperty("position", "static", "important");
                    element.style.setProperty("top", "auto", "important");
                    element.style.setProperty("bottom", "auto", "important");
                    element.style.setProperty("transform", "none", "important");
                }
            }

            document.documentElement.style.setProperty("scroll-padding-top", "0", "important");
            document.body.style.setProperty("padding-top", "0", "important");
            window.scrollTo(0, 0);
            """,
            PDF_PRINT_FIX_CSS,
        )
        time.sleep(0.4)
    except Exception:
        pass

    promote_lazy_assets_in_browser(driver)
    wait_for_pdf_page_stability(driver)

    try:
        driver.execute_script("window.scrollTo(0, 0);")
        driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": "print"})
        time.sleep(0.7)
    except Exception:
        pass


def promote_lazy_assets_in_browser(driver):
    try:
        driver.execute_script(
            """
            const imageAttrs = [
                "data-src",
                "data-lazy-src",
                "data-original",
                "data-pin-media",
                "data-orig-file"
            ];
            const srcsetAttrs = ["data-srcset", "data-lazy-srcset"];

            for (const img of document.querySelectorAll("img")) {
                for (const attr of imageAttrs) {
                    const value = img.getAttribute(attr);
                    if (value && (!img.getAttribute("src") || img.getAttribute("src").startsWith("data:"))) {
                        img.setAttribute("src", value);
                        break;
                    }
                }

                for (const attr of srcsetAttrs) {
                    const value = img.getAttribute(attr);
                    if (value && !img.getAttribute("srcset")) {
                        img.setAttribute("srcset", value);
                        break;
                    }
                }

                img.setAttribute("loading", "eager");
                img.setAttribute("decoding", "sync");
            }

            for (const source of document.querySelectorAll("source")) {
                const srcset = source.getAttribute("data-srcset") || source.getAttribute("data-lazy-srcset");
                if (srcset && !source.getAttribute("srcset")) {
                    source.setAttribute("srcset", srcset);
                }
            }
            """
        )
    except Exception:
        pass


def wait_for_pdf_page_stability(driver, timeout_seconds=25):
    try:
        driver.set_script_timeout(timeout_seconds + 5)
        driver.execute_async_script(
            """
            const done = arguments[arguments.length - 1];
            const timeoutMs = arguments[0] * 1000;
            const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
            const pageHeight = () => Math.max(
                document.body ? document.body.scrollHeight : 0,
                document.documentElement ? document.documentElement.scrollHeight : 0
            );

            (async () => {
                const start = Date.now();
                let lastHeight = 0;
                let stableCount = 0;

                while (Date.now() - start < timeoutMs) {
                    const height = pageHeight();
                    const step = Math.max(320, Math.floor(window.innerHeight * 0.75));

                    for (let y = 0; y <= height; y += step) {
                        window.scrollTo(0, y);
                        await sleep(180);
                    }

                    if (document.fonts && document.fonts.ready) {
                        await Promise.race([document.fonts.ready, sleep(2500)]);
                    }

                    const images = Array.from(document.images || []);
                    await Promise.race([
                        Promise.all(images.map((img) => {
                            if (img.complete) {
                                return Promise.resolve();
                            }

                            return new Promise((resolve) => {
                                img.addEventListener("load", resolve, { once: true });
                                img.addEventListener("error", resolve, { once: true });
                            });
                        })),
                        sleep(5000)
                    ]);

                    const nextHeight = pageHeight();
                    if (Math.abs(nextHeight - lastHeight) < 8) {
                        stableCount += 1;
                    } else {
                        stableCount = 0;
                    }

                    lastHeight = nextHeight;

                    if (stableCount >= 1) {
                        break;
                    }

                    await sleep(350);
                }

                window.scrollTo(0, 0);
                done({
                    height: pageHeight(),
                    images: (document.images || []).length,
                    readyState: document.readyState
                });
            })().catch((error) => done({ error: String(error) }));
            """,
            timeout_seconds,
        )
    except Exception as exc:
        print(f"PDF render wait skipped after timeout/error: {exc}")


def write_pdf_source_html(recipe_url, html_text, *, preserve_source_styles=False):
    base_tag = f'<base href="{html.escape(str(recipe_url or ""), quote=True)}">'
    print_fix_tag = "" if preserve_source_styles else f'<style id="shopping-app-pdf-print-fix">{PDF_PRINT_FIX_CSS}</style>'
    source_html = sanitize_html_for_pdf_source(html_text)
    head_inserts = "\n".join(value for value in (base_tag, print_fix_tag) if value)

    if not re.search(r"<base\b", source_html, flags=re.IGNORECASE):
        if re.search(r"<head[^>]*>", source_html, flags=re.IGNORECASE):
            source_html = re.sub(
                r"(<head[^>]*>)",
                lambda match: f"{match.group(1)}\n{head_inserts}",
                source_html,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            source_html = f"{head_inserts}\n{source_html}"
    elif print_fix_tag and "shopping-app-pdf-print-fix" not in source_html:
        if re.search(r"<head[^>]*>", source_html, flags=re.IGNORECASE):
            source_html = re.sub(
                r"(<head[^>]*>)",
                lambda match: f"{match.group(1)}\n{print_fix_tag}",
                source_html,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            source_html = f"{print_fix_tag}\n{source_html}"

    temp_root = Path(
        os.getenv("RECIPE_PDF_TEMP_DIR", "").strip()
        or (Path(tempfile.gettempdir()) / "recipe-pdf")
    )
    temp_root.mkdir(parents=True, exist_ok=True)
    source_identity = safe_unique_filename(recipe_url, max_length=40, hash_length=12)
    source_path = temp_root / f"{source_identity}_{uuid.uuid4().hex[:12]}.html"
    try:
        source_path.write_text(source_html, encoding="utf-8")
    except Exception:
        remove_temporary_pdf_source(source_path)
        raise
    return source_path


def sanitize_html_for_pdf_source(html_text):
    source_html = str(html_text or "")

    try:
        soup = BeautifulSoup(source_html, "html.parser")

        for tag in soup(["script", "iframe"]):
            tag.decompose()

        for tag in soup.find_all(True):
            for attr_name in list(tag.attrs):
                if str(attr_name).lower().startswith("on"):
                    del tag.attrs[attr_name]

        remove_empty_recipe_note_list_items(soup)

        for img in soup.find_all("img"):
            promote_lazy_tag_attribute(
                img,
                "src",
                [
                    "data-src",
                    "data-lazy-src",
                    "data-original",
                    "data-pin-media",
                    "data-orig-file",
                ],
            )
            promote_lazy_tag_attribute(
                img,
                "srcset",
                [
                    "data-srcset",
                    "data-lazy-srcset",
                ],
            )
            img["loading"] = "eager"
            img["decoding"] = "sync"

        for source in soup.find_all("source"):
            promote_lazy_tag_attribute(
                source,
                "srcset",
                [
                    "data-srcset",
                    "data-lazy-srcset",
                ],
            )

        return str(soup)
    except Exception:
        return source_html


def remove_empty_recipe_note_list_items(soup):
    note_containers = soup.select(".wprm-recipe-notes-container, .wprm-recipe-notes")
    for container in note_containers:
        for item in container.find_all("li"):
            if clean_recipe_text(item.get_text(" ", strip=True)):
                continue
            item.decompose()


def extract_recipe_notes_from_html(html_text):
    if not html_text:
        return []

    try:
        soup = BeautifulSoup(str(html_text or ""), "html.parser")
    except Exception:
        return []

    containers = soup.select(
        ".wprm-recipe-notes-container, "
        ".wprm-recipe-notes, "
        "[class*='recipe-notes'], "
        "[id*='recipe-notes']"
    )
    sections = []

    for container in containers:
        lines = []
        for element in container.find_all(["h2", "h3", "h4", "li", "p"], recursive=True):
            text = clean_recipe_text(element.get_text(" ", strip=True))
            if text:
                lines.append(text)

        if not lines:
            text = container.get_text("\n", strip=True)
            lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]

        sections.extend(normalize_recipe_note_sections("\n".join(lines)))

    return consolidate_recipe_note_sections(sections)


def apply_recipe_note_metadata(json_data, html_text=None):
    if not isinstance(json_data, dict):
        return

    notes = normalize_recipe_note_sections(
        json_data.get("recipe_notes")
        or json_data.get("recipe_note_sections")
        or json_data.get("source_notes")
    )

    if not notes and html_text:
        notes = extract_recipe_notes_from_html(html_text)

    json_data["recipe_notes"] = notes


def promote_lazy_tag_attribute(tag, target_attr, source_attrs):
    current_value = str(tag.get(target_attr) or "").strip()

    if current_value and not current_value.startswith("data:"):
        return

    for source_attr in source_attrs:
        value = str(tag.get(source_attr) or "").strip()

        if value:
            tag[target_attr] = value
            return


def print_current_browser_page_to_pdf(driver, pdf_path, print_options=None):
    driver.execute_cdp_cmd("Page.enable", {})
    continuous = print_options is None
    print_options = dict(print_options) if print_options is not None else build_continuous_pdf_print_options(driver)
    pdf_bytes = b""
    page_count = None

    for attempt_number in range(1, 5):
        pdf_result = driver.execute_cdp_cmd(
            "Page.printToPDF",
            print_options,
        )
        pdf_bytes = base64.b64decode(pdf_result.get("data") or "")

        if len(pdf_bytes) < 1000:
            raise RuntimeError("Chrome returned an empty recipe PDF.")

        page_count = count_pdf_pages_from_bytes(pdf_bytes)
        if not continuous or page_count is None or page_count <= 1:
            break

        if attempt_number == 4:
            break

        print_options = continuous_pdf_retry_options(print_options, page_count)
        print(
            "PDF continuous retry: "
            f"pages={page_count} "
            f"height={print_options['paperHeight']:.2f}in "
            f"scale={print_options['scale']:.2f}"
        )

    pdf_path.write_bytes(pdf_bytes)

    if continuous and page_count and page_count > 1:
        print(f"PDF continuous warning: saved {page_count} pages after retry limit.")


def menu_source_detected_item_count_from_text(text):
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in str(text or "").splitlines()
    ]
    lines = [line for line in lines if line]
    price_lines = [
        line
        for line in lines
        if re.search(r"\$\s*\d+(?:\.\d{2})?", line)
    ]
    return len(price_lines)


def validate_menu_source_capture_text(
    text,
    expected_names=None,
    min_item_count=MENU_SOURCE_PDF_MIN_ITEM_COUNT,
    detected_item_count=0,
):
    expected_names = [
        clean_recipe_text(name)
        for name in (expected_names if isinstance(expected_names, list) else [])
        if clean_recipe_text(name)
    ]
    normalized_text = re.sub(r"\s+", " ", str(text or "")).strip()
    lowered = normalized_text.lower()
    matched_names = [
        name
        for name in expected_names
        if name.lower() in lowered
    ]
    detected_count = max(
        int(detected_item_count or 0),
        menu_source_detected_item_count_from_text(text),
        len(matched_names),
    )
    shell_marker_hits = [
        marker
        for marker in MENU_SOURCE_PDF_SHELL_MARKERS
        if marker.lower() in lowered
    ]
    has_expected_item = bool(expected_names and matched_names)
    has_enough_items = detected_count >= int(min_item_count or MENU_SOURCE_PDF_MIN_ITEM_COUNT)
    shell_only = bool(shell_marker_hits and not has_expected_item and not has_enough_items)
    ok = bool(has_expected_item or has_enough_items) and not shell_only
    return {
        "ok": ok,
        "matched_item_names": matched_names[:10],
        "matched_item_name_count": len(matched_names),
        "detected_item_count": detected_count,
        "min_item_count": int(min_item_count or MENU_SOURCE_PDF_MIN_ITEM_COUNT),
        "shell_marker_hits": shell_marker_hits,
        "shell_only": shell_only,
        "text_length": len(normalized_text),
    }


def browser_menu_source_snapshot(driver, expected_names=None):
    expected_names = expected_names if isinstance(expected_names, list) else []
    try:
        snapshot = driver.execute_script(
            """
            const expected = (arguments[0] || []).map((value) => String(value || "").toLowerCase());
            const body = document.body || document.documentElement;
            const text = body ? (body.innerText || body.textContent || "") : "";
            const lines = text.split(/\\n+/).map((line) => line.trim()).filter(Boolean);
            const priceLines = lines.filter((line) => /\\$\\s*\\d+(?:\\.\\d{2})?/.test(line));
            const matchedExpected = expected.filter((name) => name && text.toLowerCase().includes(name));
            const itemLikeTexts = new Set();
            for (const element of Array.from(document.querySelectorAll("*"))) {
                const classText = String(element.className || "").toLowerCase();
                const idText = String(element.id || "").toLowerCase();
                if (!classText.includes("menu") && !classText.includes("item") && !classText.includes("card") && !idText.includes("menu") && !idText.includes("item")) {
                    continue;
                }
                const value = String(element.innerText || "").trim();
                if (value.length >= 3 && value.length <= 500) {
                    itemLikeTexts.add(value);
                }
            }
            return {
                text,
                line_count: lines.length,
                price_line_count: priceLines.length,
                expected_match_count: matchedExpected.length,
                expected_matches: matchedExpected,
                item_like_count: itemLikeTexts.size,
                item_count: Math.max(priceLines.length, matchedExpected.length, itemLikeTexts.size),
                ready_state: document.readyState,
                scroll_height: Math.max(
                    document.body ? document.body.scrollHeight : 0,
                    document.documentElement ? document.documentElement.scrollHeight : 0
                )
            };
            """,
            expected_names,
        )
        return snapshot if isinstance(snapshot, dict) else {"text": ""}
    except Exception as exc:
        return {"text": "", "error": str(exc)}


def scroll_browser_page_for_menu_content(driver, full=False):
    try:
        driver.set_script_timeout(20 if full else 8)
        driver.execute_async_script(
            """
            const done = arguments[arguments.length - 1];
            const full = Boolean(arguments[0]);
            const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
            const pageHeight = () => Math.max(
                document.body ? document.body.scrollHeight : 0,
                document.documentElement ? document.documentElement.scrollHeight : 0
            );
            (async () => {
                const step = Math.max(360, Math.floor(window.innerHeight * 0.75));
                const passes = full ? 3 : 1;
                for (let pass = 0; pass < passes; pass += 1) {
                    const height = pageHeight();
                    for (let y = 0; y <= height; y += step) {
                        window.scrollTo(0, y);
                        await sleep(full ? 220 : 100);
                    }
                    window.scrollTo(0, Math.max(0, pageHeight() - window.innerHeight));
                    await sleep(full ? 450 : 180);
                }
                window.scrollTo(0, 0);
                done({ ok: true, height: pageHeight() });
            })().catch((error) => done({ ok: false, error: String(error) }));
            """,
            bool(full),
        )
    except Exception:
        try:
            driver.execute_script("window.scrollTo(0, document.body ? document.body.scrollHeight : 0);")
            time.sleep(0.5)
            driver.execute_script("window.scrollTo(0, 0);")
        except Exception:
            pass


def wait_for_menu_source_content(
    driver,
    expected_names=None,
    timeout_seconds=30,
    min_item_count=MENU_SOURCE_PDF_MIN_ITEM_COUNT,
    full_scroll=False,
):
    expected_names = expected_names if isinstance(expected_names, list) else []
    deadline = time.monotonic() + max(1, int(timeout_seconds or 30))
    last_validation = {}
    last_snapshot = {}
    scrolled = False

    while time.monotonic() < deadline:
        snapshot = browser_menu_source_snapshot(driver, expected_names)
        validation = validate_menu_source_capture_text(
            snapshot.get("text", ""),
            expected_names=expected_names,
            min_item_count=min_item_count,
            detected_item_count=snapshot.get("item_count") or 0,
        )
        last_snapshot = snapshot
        last_validation = validation
        if validation.get("ok"):
            return validation, snapshot

        if not scrolled or full_scroll:
            scroll_browser_page_for_menu_content(driver, full=full_scroll)
            scrolled = True
        time.sleep(0.45)

    return last_validation, last_snapshot


def validate_menu_source_pdf_file(pdf_path, html_text="", expected_names=None):
    expected_names = expected_names if isinstance(expected_names, list) else []
    pdf_text = ""
    pdf_error = ""
    try:
        if Path(pdf_path).exists():
            pdf_text = extract_text_from_pdf(pdf_path)
    except Exception as exc:
        pdf_error = str(exc)

    pdf_validation = validate_menu_source_capture_text(
        pdf_text,
        expected_names=expected_names,
    )
    html_validation = validate_menu_source_capture_text(
        html_text,
        expected_names=expected_names,
    )
    ok = bool(pdf_validation.get("ok"))
    return {
        "ok": ok,
        "pdf_text_length": len(pdf_text or ""),
        "pdf_error": pdf_error,
        "pdf_validation": pdf_validation,
        "html_validation": html_validation,
        "matched_item_names": (
            pdf_validation.get("matched_item_names")
            or html_validation.get("matched_item_names")
            or []
        ),
        "detected_item_count": max(
            int(pdf_validation.get("detected_item_count") or 0),
            int(html_validation.get("detected_item_count") or 0),
        ),
    }


def write_menu_source_page_pdf(menu_url, pdf_path, expected_names=None):
    driver = None
    expected_names = expected_names if isinstance(expected_names, list) else []
    last_error = ""
    last_validation = {}

    try:
        driver = create_headless_chrome_driver(
            window_size="1365,1600",
            prefer_undetected=False,
            page_load_strategy="normal",
        )
        driver.set_page_load_timeout(65)

        for attempt in range(1, 3):
            try:
                driver.get(menu_url)
            except Exception as exc:
                page_source = driver.page_source or ""
                if len(page_source) < 1000:
                    last_error = str(exc)
                    continue
                print("Menu source PDF page load timed out after partial load; validating current page.")

            wait_for_browser_document(driver, timeout_seconds=20 if attempt == 1 else 35)
            validation, snapshot = wait_for_menu_source_content(
                driver,
                expected_names=expected_names,
                timeout_seconds=24 if attempt == 1 else 55,
                min_item_count=MENU_SOURCE_PDF_MIN_ITEM_COUNT,
                full_scroll=attempt > 1,
            )
            last_validation = validation
            html_snapshot = driver.page_source or ""
            snapshot_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_SOURCE_PDF_ATTEMPT_{attempt}.html"
            try:
                snapshot_path.write_text(html_snapshot, encoding="utf-8")
            except Exception:
                pass

            if not validation.get("ok"):
                last_error = (
                    "Menu content did not appear before PDF capture "
                    f"(attempt={attempt}, matched={validation.get('matched_item_name_count')}, "
                    f"items={validation.get('detected_item_count')})."
                )
                continue

            prepare_page_for_pdf_print(driver)
            ensure_browser_page_is_printable(driver, menu_url)
            print_current_browser_page_to_pdf(driver, pdf_path)
            pdf_validation = validate_menu_source_pdf_file(
                pdf_path,
                html_text=html_snapshot,
                expected_names=expected_names,
            )
            last_validation = pdf_validation
            if pdf_validation.get("ok"):
                return {
                    "ok": True,
                    "pdf_path": str(pdf_path),
                    "attempt": attempt,
                    "validation": pdf_validation,
                    "browser_snapshot": snapshot,
                    "html_snapshot_path": str(snapshot_path),
                }

            try:
                Path(pdf_path).unlink(missing_ok=True)
            except Exception:
                pass
            last_error = (
                "Menu Source PDF validation failed "
                f"(attempt={attempt}, matched={pdf_validation.get('matched_item_names')}, "
                f"items={pdf_validation.get('detected_item_count')})."
            )

        return {
            "ok": False,
            "error": last_error or "Menu content was not captured in the Source PDF.",
            "validation": last_validation,
        }
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


def guard_menu_source_pdf_creation(menu_source_url):
    job_id = current_job_id()
    guard_key = job_id or f"url:{menu_source_url}"

    with _MENU_SOURCE_PDF_LOCK:
        existing_url = _MENU_SOURCE_PDF_CREATED_BY_JOB.get(guard_key)
        if existing_url and existing_url != menu_source_url:
            message = (
                "Menu import attempted to create more than one Source PDF "
                f"job_id={job_id or 'n/a'} first_url={existing_url} next_url={menu_source_url}"
            )
            print(f"[recipe_import] action=menu_source_pdf_duplicate_warning {message}")
            if _truthy_env("MENU_SOURCE_PDF_FAIL_ON_DUPLICATE"):
                raise RuntimeError(message)
        elif not existing_url:
            _MENU_SOURCE_PDF_CREATED_BY_JOB[guard_key] = menu_source_url


def create_menu_source_pdf(menu_url, sections=None, progress_callback=None, cancellation_check=None):
    menu_source_url = canonical_menu_source_url(menu_url)
    items = flatten_menu_sections(sections or [])
    item_count = len(items)
    expected_names = menu_source_pdf_expected_item_names(sections or [])

    print(
        "[recipe_import] action=menu_source_pdf_start "
        f"menu_source_url={menu_source_url} item_count={item_count}"
    )
    if progress_callback:
        progress_callback(
            "Creating menu Source PDF",
            f"Capturing one Source PDF for {item_count} menu item records.",
        )

    if not menu_source_url:
        error = "Menu Source PDF URL is required."
        print(f"[recipe_import] action=menu_source_pdf_failed error={error}")
        return menu_source_pdf_metadata("", status="failed", error=error, item_count=item_count)

    if os.getenv("DISABLE_RECIPE_PDF_ARCHIVE") == "1":
        error = "Source PDF archive is disabled by DISABLE_RECIPE_PDF_ARCHIVE=1."
        print(
            "[recipe_import] action=menu_source_pdf_failed "
            f"menu_source_url={menu_source_url} error={error}"
        )
        return menu_source_pdf_metadata(menu_source_url, status="skipped", error=error, item_count=item_count)

    try:
        run_cancellation_check(cancellation_check)
        guard_menu_source_pdf_creation(menu_source_url)
        pdf_path = recipe_archive_pdf_path(menu_source_url)
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            pdf_path.unlink(missing_ok=True)
        except Exception:
            pass

        capture_result = write_menu_source_page_pdf(
            menu_source_url,
            pdf_path,
            expected_names=expected_names,
        )
        run_cancellation_check(cancellation_check)
        if not capture_result.get("ok"):
            try:
                pdf_path.unlink(missing_ok=True)
            except Exception:
                pass
            error = capture_result.get("error") or "Menu Source PDF did not contain menu items."
            print(
                "[recipe_import] action=menu_source_pdf_failed "
                f"menu_source_url={menu_source_url} source_pdf_path= "
                f"source_cloudflare_pdf_url= item_count={item_count} error={error}"
            )
            return menu_source_pdf_metadata(
                menu_source_url,
                status="failed",
                error=error,
                validation=capture_result.get("validation"),
                item_count=item_count,
            )

        upload_result = maybe_upload_recipe_archive_pdf_to_cloudflare(menu_source_url)
        metadata = menu_source_pdf_metadata(
            menu_source_url,
            pdf_path=pdf_path,
            upload_result=upload_result,
            status="ready",
            validation=capture_result.get("validation"),
            item_count=item_count,
        )
        validation = capture_result.get("validation") if isinstance(capture_result.get("validation"), dict) else {}
        matched_names = validation.get("matched_item_names") if isinstance(validation.get("matched_item_names"), list) else []
        matched_names_text = ",".join(str(name) for name in matched_names[:8])
        print(
            "[recipe_import] action=menu_source_pdf_ready "
            f"menu_source_url={menu_source_url} "
            f"source_pdf_path={metadata.get('source_pdf_path') or ''} "
            f"source_cloudflare_pdf_url={metadata.get('source_cloudflare_pdf_url') or ''} "
            f"item_count={item_count} "
            f"detected_item_count={validation.get('detected_item_count') or 0} "
            f"matched_item_names={matched_names_text}"
        )
        return metadata
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        error = str(exc)
        print(
            "[recipe_import] action=menu_source_pdf_failed "
            f"menu_source_url={menu_source_url} source_pdf_path= "
            f"source_cloudflare_pdf_url= item_count={item_count} error={error}"
        )
        return menu_source_pdf_metadata(
            menu_source_url,
            status="failed",
            error=error,
            item_count=item_count,
        )


def normalize_pdf_evidence_text(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold()
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _pdf_evidence_phrase(value, max_words=16):
    normalized = normalize_pdf_evidence_text(value)
    words = normalized.split()
    if not words or len("".join(words)) < 3:
        return ""
    return " ".join(words[:max_words])


def pdf_evidence_is_present(evidence, normalized_pdf_text):
    """Match recipe evidence despite harmless PDF text-extraction word splits."""
    evidence = normalize_pdf_evidence_text(evidence)
    normalized_pdf_text = normalize_pdf_evidence_text(normalized_pdf_text)
    if not evidence:
        return False
    if evidence in normalized_pdf_text:
        return True

    # Chrome/PDF font positioning can make an extractor return ``T omato`` for
    # a visibly continuous word. Compact matching is limited to meaningful
    # phrases so short tokens do not create broad semantic false positives.
    compact_evidence = re.sub(r"[^a-z0-9]+", "", evidence)
    compact_pdf_text = re.sub(r"[^a-z0-9]+", "", normalized_pdf_text)
    return len(compact_evidence) >= 6 and compact_evidence in compact_pdf_text


def _recipe_pdf_expected_evidence(expected_recipe=None, expected_title=""):
    recipe = expected_recipe if isinstance(expected_recipe, dict) else {}
    if recipe.get("generated_pdf_settings"):
        # A combined list can omit the authored heading entirely. Verify against
        # the actual saved choice, never against every possible alternative.
        from PushShoppingList.services.recipe_pdf_settings import saved_settings
        from PushShoppingList.services.ingredient_option_service import resolve_ingredient_requirements
        settings = saved_settings(recipe)
        if settings and settings["ingredient_option_selections"]:
            choices = resolve_ingredient_requirements(recipe, settings["ingredient_option_selections"])
            if not choices["selection_needed"]:
                recipe = {**recipe, "ingredients": choices["items"]}
    title = (
        expected_title
        or recipe.get("recipe_title")
        or recipe.get("title")
        or recipe.get("name")
        or ""
    )
    title_evidence = _pdf_evidence_phrase(title, max_words=20)
    content_evidence = []

    for item in recipe.get("ingredients", []) if isinstance(recipe.get("ingredients"), list) else []:
        if isinstance(item, dict):
            value = item.get("ingredient") or item.get("name") or item.get("original_text")
        else:
            value = item
        phrase = _pdf_evidence_phrase(value, max_words=12)
        if phrase and phrase not in content_evidence:
            content_evidence.append(phrase)
        if len(content_evidence) >= 8:
            break

    ingredients = list(content_evidence)
    instructions = []
    for item in recipe.get("instructions", []) if isinstance(recipe.get("instructions"), list) else []:
        if isinstance(item, dict):
            value = item.get("instruction") or item.get("text")
        else:
            value = item
        phrase = _pdf_evidence_phrase(value, max_words=12)
        if phrase and phrase not in instructions:
            instructions.append(phrase)
        if phrase and phrase not in content_evidence:
            content_evidence.append(phrase)
        if len(content_evidence) >= 12:
            break

    if not content_evidence:
        for item in recipe.get("equipment", []) if isinstance(recipe.get("equipment"), list) else []:
            if isinstance(item, dict):
                value = item.get("name") or item.get("equipment") or item.get("text")
            else:
                value = item
            phrase = _pdf_evidence_phrase(value, max_words=8)
            if phrase and phrase not in content_evidence:
                content_evidence.append(phrase)
            if len(content_evidence) >= 4:
                break

    return {
        "title": title_evidence,
        "content": content_evidence,
        "ingredients": ingredients,
        "instructions": instructions,
    }


def _matches_saved_menu_export(recipe, pdf_text):
    """Match a complete older menu export when the saved record is now a stub."""
    if (recipe.get("recipe_status") != "stub" or recipe.get("ingredients") or recipe.get("instructions")
            or not recipe.get("menu_item_name") or not recipe.get("recipe_title")):
        return False
    url = str(recipe.get("source_url") or "")
    parsed = urlparse(url)
    item = parse_qs(parsed.query).get("menu_item", [])
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or len(item) != 1
            or not re.fullmatch(r"menu-item-\d+-.+", item[0])):
        return False
    # The original Chrome template sometimes splits words in URLs. Require
    # the full dish URL, not just the restaurant, title or menu position.
    lines = [line.strip() for line in pdf_text.splitlines() if line.strip()]
    if len(lines) < 10 or not lines[0].startswith("AI-Inferred ") or not lines[1].startswith("Source:"):
        return False
    if "".join(lines[1][len("Source:"):].split()) != url:
        return False
    name = next((line[len("MENU ITEM NAME"):].strip() for line in lines if line.startswith("MENU ITEM NAME")), "")

    def words(value):
        plain = "".join(ch for ch in unicodedata.normalize("NFKD", value) if not unicodedata.combining(ch))
        return normalize_pdf_evidence_text(plain).split()

    if not name or words(name) != words(item[0].split("-", 3)[3]):
        return False
    # Keep the dish name specific while allowing e.g. Papa/Papas and accents.
    title = words(lines[0][len("AI-Inferred "):])
    expected = words(str(recipe["recipe_title"]))
    if not expected or words(str(recipe["menu_item_name"])) != expected or len(title) < len(expected) or any(
            a != b and a != b + "s" for a, b in zip(expected, title)):
        return False
    if any(re.match(r"^(?:private |recipe |personal )?notes?\b", line, re.I) for line in lines):
        return False
    try:
        start = lines.index("Ingredients")
        end = lines.index("Instructions", start + 1)
    except ValueError:
        return False
    return (end >= start + 4 and lines[start + 1] == "AMOUNT INGREDIENT PREP"
            and any(re.match(r"^\d.*[a-zA-Z]{3}", line) for line in lines[start + 2:end])
            and any(re.match(r"^1\.\s+\w.{10}", line) for line in lines[end + 1:])
            and any(re.match(r"^2\.\s+\w.{10}", line) for line in lines[end + 1:]))


def validate_generated_recipe_pdf(
    pdf_path,
    expected_recipe=None,
    expected_title="",
    *,
    require_recipe_evidence=False,
    allow_menu_archive=False,
):
    """Validate PDF structure, browser errors, and intended-recipe evidence."""
    path = Path(pdf_path)
    result = {
        "ok": False,
        "error": "",
        "errors": [],
        "validation_version": PDF_VALIDATION_VERSION,
        "pdf_path": str(path),
        "sha256": "",
        "size_bytes": 0,
        "page_count": 0,
        "text_length": 0,
        "matched_evidence": [],
        "missing_evidence": [],
        "browser_error": False,
        "browser_error_code": "",
        "semantic_validation_required": bool(require_recipe_evidence),
    }

    try:
        pdf_bytes = path.read_bytes()
    except Exception as exc:
        result["errors"].append(f"PDF file could not be read: {exc}")
        result["error"] = result["errors"][0]
        return result

    result["size_bytes"] = len(pdf_bytes)
    result["sha256"] = hashlib.sha256(pdf_bytes).hexdigest()
    if len(pdf_bytes) < PDF_MIN_VALID_BYTES:
        result["errors"].append(
            f"PDF file is too small to be a complete browser rendering ({len(pdf_bytes)} bytes)."
        )

    if not pdf_bytes.startswith(b"%PDF-"):
        result["errors"].append("File does not have a PDF header.")

    pdf_text = ""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes), strict=False)
        result["page_count"] = len(reader.pages)
        if result["page_count"] < 1:
            result["errors"].append("PDF does not contain any pages.")
        pdf_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:
        result["errors"].append(f"PDF structure or text extraction failed: {exc}")

    result["text_length"] = len(pdf_text.strip())
    error_details = browser_error_page_details(page_source=pdf_text)
    # Only treat short, standalone error headings as failures, never isolated
    # words such as "access denied" in a recipe's instructions.
    compact = re.sub(r"[^a-z0-9]", "", pdf_text.lower())
    if len(compact) < 350 and compact.startswith(("404notfound", "error404notfound", "accessdenied", "403forbidden")):
        error_details = {"is_error": True, "error_code": "HTTP_ERROR_PAGE"}
    if error_details.get("is_error"):
        result["browser_error"] = True
        result["browser_error_code"] = error_details.get("error_code") or ""
        marker = result["browser_error_code"] or error_details.get("marker") or "browser error"
        result["errors"].append(f"PDF contains a Chrome/network error page ({marker}).")

    if (allow_menu_archive and require_recipe_evidence and not result["errors"]
            and _matches_saved_menu_export(expected_recipe or {}, pdf_text)):
        result.update(ok=True, menu_archive=True, matched_evidence=[
            "Menu item URL", "Menu item name", "Recipe title", "Ingredient table", "Numbered instructions",
        ])
        return result

    expected = _recipe_pdf_expected_evidence(expected_recipe, expected_title)
    normalized_pdf_text = normalize_pdf_evidence_text(pdf_text)
    title_evidence = expected.get("title") or ""
    content_evidence = expected.get("content") or []
    semantic_validation_requested = bool(title_evidence or content_evidence)

    if require_recipe_evidence and not title_evidence:
        result["errors"].append(
            "Generated recipe PDF validation requires a specific expected recipe title."
        )
    if require_recipe_evidence and not content_evidence:
        result["errors"].append(
            "Generated recipe PDF validation requires at least one expected ingredient, "
            "instruction, or equipment item."
        )

    if title_evidence:
        if pdf_evidence_is_present(title_evidence, normalized_pdf_text):
            result["matched_evidence"].append(title_evidence)
        else:
            result["missing_evidence"].append(title_evidence)
            result["errors"].append("PDF does not contain the expected recipe title.")

    matched_content = [
        evidence
        for evidence in content_evidence
        if pdf_evidence_is_present(evidence, normalized_pdf_text)
    ]
    result["matched_evidence"].extend(matched_content)
    if content_evidence and not matched_content:
        result["missing_evidence"].extend(content_evidence)
        result["errors"].append(
            "PDF does not contain any expected recipe ingredient, instruction, or equipment text."
        )

    if semantic_validation_requested and not normalize_pdf_evidence_text(pdf_text):
        result["errors"].append("PDF does not contain extractable recipe text.")

    result["ok"] = not result["errors"]
    result["error"] = result["errors"][0] if result["errors"] else ""
    return result


def count_pdf_pages_from_bytes(pdf_bytes):
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(pdf_bytes))
        return len(reader.pages)
    except Exception:
        return None


def continuous_pdf_retry_options(print_options, page_count):
    next_options = dict(print_options)
    current_height = max(float(next_options.get("paperHeight") or 11), 11)
    current_scale = max(float(next_options.get("scale") or PDF_BASE_SCALE), PDF_MIN_CONTINUOUS_SCALE)
    needed_height = current_height * max(page_count, 1)

    if needed_height <= PDF_MAX_CONTINUOUS_HEIGHT_IN:
        next_options["paperHeight"] = min(PDF_MAX_CONTINUOUS_HEIGHT_IN, needed_height + 0.5)
        return next_options

    scale_ratio = PDF_MAX_CONTINUOUS_HEIGHT_IN / needed_height
    next_options["paperHeight"] = PDF_MAX_CONTINUOUS_HEIGHT_IN
    next_options["scale"] = max(
        PDF_MIN_CONTINUOUS_SCALE,
        min(PDF_BASE_SCALE, current_scale * scale_ratio * 0.98),
    )
    return next_options


def build_continuous_pdf_print_options(driver):
    metrics = measure_pdf_document(driver)
    content_height_in = max(metrics.get("height_px", 0), 1) / 96
    vertical_margins = PDF_MARGIN_TOP_IN + PDF_MARGIN_BOTTOM_IN
    scale = PDF_BASE_SCALE
    page_height = (content_height_in * scale) + vertical_margins + 0.25

    if page_height > PDF_MAX_CONTINUOUS_HEIGHT_IN:
        available_height = max(PDF_MAX_CONTINUOUS_HEIGHT_IN - vertical_margins - 0.25, 1)
        scale = max(
            PDF_MIN_CONTINUOUS_SCALE,
            min(PDF_BASE_SCALE, available_height / content_height_in),
        )
        page_height = min(
            PDF_MAX_CONTINUOUS_HEIGHT_IN,
            (content_height_in * scale) + vertical_margins + 0.25,
        )

    page_height = max(11, page_height)
    print(f"PDF continuous page: height={page_height:.2f}in scale={scale:.2f}")

    return {
        "printBackground": True,
        "displayHeaderFooter": False,
        "preferCSSPageSize": False,
        "paperWidth": PDF_PAPER_WIDTH_IN,
        "paperHeight": page_height,
        "marginTop": PDF_MARGIN_TOP_IN,
        "marginBottom": PDF_MARGIN_BOTTOM_IN,
        "marginLeft": PDF_MARGIN_LEFT_IN,
        "marginRight": PDF_MARGIN_RIGHT_IN,
        "scale": scale,
    }


def measure_pdf_document(driver):
    try:
        metrics = driver.execute_script(
            """
            const body = document.body || {};
            const doc = document.documentElement || {};
            const height = Math.max(
                body.scrollHeight || 0,
                body.offsetHeight || 0,
                doc.clientHeight || 0,
                doc.scrollHeight || 0,
                doc.offsetHeight || 0
            );
            const width = Math.max(
                body.scrollWidth || 0,
                body.offsetWidth || 0,
                doc.clientWidth || 0,
                doc.scrollWidth || 0,
                doc.offsetWidth || 0
            );
            return { height_px: height, width_px: width };
            """
        )
    except Exception:
        return {"height_px": 11 * 96, "width_px": PDF_PAPER_WIDTH_IN * 96}

    return metrics if isinstance(metrics, dict) else {"height_px": 11 * 96, "width_px": PDF_PAPER_WIDTH_IN * 96}


def temporary_recipe_pdf_output_path(recipe_url, pdf_path):
    final_path = Path(pdf_path)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    identity = safe_unique_filename(recipe_url, max_length=32, hash_length=10)
    return final_path.parent / f".{identity}_{uuid.uuid4().hex[:12]}.pdf"


def finalize_validated_recipe_pdf(staging_pdf_path, pdf_path, attempts=6):
    staging_pdf_path = Path(staging_pdf_path)
    pdf_path = Path(pdf_path)
    attempts = max(int(attempts or 1), 1)
    lock_key = os.path.normcase(str(pdf_path.resolve())).encode("utf-8")
    finalize_lock = _PDF_FINALIZE_LOCKS[hashlib.sha256(lock_key).digest()[0] % len(_PDF_FINALIZE_LOCKS)]

    with finalize_lock:
        for attempt in range(1, attempts + 1):
            try:
                os.replace(staging_pdf_path, pdf_path)
                return pdf_path
            except PermissionError:
                if attempt >= attempts:
                    raise
                time.sleep(0.05 * attempt)


def write_recipe_page_pdf(
    recipe_url,
    html_text,
    html_path,
    pdf_path,
    expected_recipe=None,
    expected_title="",
    require_recipe_evidence=None,
    print_options=None,
    prepare_document=None,
    preserve_source_styles=False,
):
    """Print a page, optionally preparing trusted app-owned content after load.

    ``prepare_document`` is an internal callable supplied by the renderer, never
    a script or HTML accepted from the export request. External webpage callers
    keep the existing sanitization and layout-recovery behavior by default.
    """
    driver = None
    last_error = None
    source_path = None
    pdf_path = Path(pdf_path)
    staging_pdf_path = temporary_recipe_pdf_output_path(recipe_url, pdf_path)

    try:
        driver = create_headless_chrome_driver(
            window_size="1365,1400",
            prefer_undetected=False,
            page_load_strategy="normal",
        )
        driver.set_page_load_timeout(45)

        html_text = html_text or (
            html_path.read_text(encoding="utf-8") if html_path and html_path.exists() else ""
        )
        print_targets = []

        if html_text:
            source_path = (
                write_pdf_source_html(recipe_url, html_text, preserve_source_styles=True)
                if preserve_source_styles else write_pdf_source_html(recipe_url, html_text)
            )
            print_targets.append(source_path.resolve().as_uri())
        elif str(recipe_url or "").lower().startswith(("http://", "https://")):
            print_targets.append(recipe_url)

        if not print_targets:
            raise RuntimeError("No recipe HTML was available to print.")

        for target in print_targets:
            try:
                try:
                    driver.get(target)
                except Exception as exc:
                    # A large ``page_source`` is not evidence that navigation
                    # succeeded: Chrome's own network-error document can be
                    # sizeable and printable. Inspect it for a useful error,
                    # then fail closed for every navigation exception.
                    ensure_browser_page_is_printable(driver, target)
                    raise RuntimeError(
                        f"Browser navigation did not complete for PDF source {target}: {exc}"
                    ) from exc

                ensure_browser_page_is_printable(driver, target)
                if prepare_document is not None:
                    prepare_document(driver)
                if preserve_source_styles:
                    prepare_page_for_pdf_print(driver, preserve_source_styles=True)
                else:
                    prepare_page_for_pdf_print(driver)
                ensure_browser_page_is_printable(driver, target)
                if print_options is None:
                    print_current_browser_page_to_pdf(driver, staging_pdf_path)
                else:
                    print_current_browser_page_to_pdf(driver, staging_pdf_path, print_options=print_options)
                validation = validate_generated_recipe_pdf(
                    staging_pdf_path,
                    expected_recipe=expected_recipe,
                    expected_title=expected_title,
                    require_recipe_evidence=(
                        bool(expected_recipe is not None or expected_title)
                        if require_recipe_evidence is None
                        else bool(require_recipe_evidence)
                    ),
                )
                if not validation.get("ok"):
                    raise RuntimeError(
                        validation.get("error") or "Generated recipe PDF validation failed."
                    )
                finalize_validated_recipe_pdf(staging_pdf_path, pdf_path)
                return pdf_path
            except PermissionError:
                raise
            except Exception as exc:
                last_error = exc

        raise RuntimeError(f"Could not print recipe PDF: {last_error}") from last_error
    finally:
        remove_temporary_pdf_source(source_path)
        try:
            staging_pdf_path.unlink(missing_ok=True)
        except Exception:
            pass
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


def remove_temporary_pdf_source(source_path):
    if not source_path:
        return

    try:
        source_path.unlink(missing_ok=True)
    except Exception:
        pass


def archive_recipe_page_pdf(recipe_url, html_text, html_path, progress_callback=None):
    if os.getenv("DISABLE_RECIPE_PDF_ARCHIVE") == "1":
        return None

    pdf_path = recipe_archive_pdf_path(recipe_url)

    if progress_callback:
        progress_callback(
            "saving recipe page PDF archive...",
            "Converting the downloaded webpage into a PDF for long-term review.",
        )

    try:
        saved_path = write_recipe_page_pdf(recipe_url, html_text, html_path, pdf_path)
        print(f"Saved recipe PDF archive: {saved_path}")
        return saved_path
    except Exception as exc:
        error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PDF_ERROR.txt"
        error_path.write_text(str(exc), encoding="utf-8")
        print(f"Recipe PDF archive failed: {exc}")

        if progress_callback:
            progress_callback(
                "PDF archive failed - continuing ingredient extraction...",
                "Ingredients can still be extracted; the PDF error was saved with the raw extraction files.",
            )

    return None


def archive_uploaded_recipe_pdf(recipe_url, upload_path, mime_type, filename, page_text="", recipe_title=""):
    if os.getenv("DISABLE_RECIPE_PDF_ARCHIVE") == "1":
        return None

    pdf_path = recipe_archive_pdf_path(recipe_url)
    suffix = upload_file_suffix(filename, upload_path)

    try:
        if mime_type == "application/pdf" or suffix == ".pdf":
            shutil.copyfile(upload_path, pdf_path)
            print(f"Saved uploaded recipe PDF archive: {pdf_path}")
            return pdf_path

        if mime_type.startswith("image/"):
            html_text = build_upload_image_pdf_html(upload_path, mime_type, filename, recipe_title)
        elif suffix in {".html", ".htm"}:
            html_text = upload_path.read_text(encoding="utf-8", errors="ignore")
        else:
            text = page_text or extract_text_from_generic_document(upload_path, filename)
            if not text.strip():
                return None
            html_text = build_upload_text_pdf_html(text, filename, recipe_title)

        saved_path = write_recipe_page_pdf(recipe_url, html_text, None, pdf_path)
        print(f"Saved uploaded recipe PDF archive: {saved_path}")
        return saved_path
    except Exception as exc:
        error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PDF_ERROR.txt"
        error_path.write_text(str(exc), encoding="utf-8")
        print(f"Uploaded recipe PDF archive failed: {exc}")

    return None


def archive_social_video_text_pdf(
    recipe_url,
    page_text,
    structured_recipe_data=None,
    prefer_openai=False,
    progress_callback=None,
):
    if os.getenv("DISABLE_RECIPE_PDF_ARCHIVE") == "1":
        return None

    page_text = str(page_text or "").strip()

    if not page_text:
        return None

    pdf_path = recipe_archive_pdf_path(recipe_url)

    if progress_callback:
        progress_callback(
            "saving video recipe PDF archive...",
            "Creating a recipe-style PDF from the video caption, transcript, or audio transcription text.",
        )

    try:
        title = extract_social_text_label(page_text, "title") or "Video Recipe Text"
        recipe_data = build_video_pdf_recipe_data(
            recipe_url,
            page_text,
            structured_recipe_data=structured_recipe_data,
            prefer_openai=prefer_openai,
            progress_callback=progress_callback,
        )
        html_text = build_video_text_pdf_html(
            recipe_url,
            page_text,
            title,
            recipe_data=recipe_data,
        )
        saved_path = write_recipe_page_pdf(recipe_url, html_text, None, pdf_path)
        print(f"Saved video recipe PDF archive: {saved_path}")
        return saved_path
    except Exception as exc:
        error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PDF_ERROR.txt"
        error_path.write_text(str(exc), encoding="utf-8")
        print(f"Video recipe PDF archive failed: {exc}")

        if progress_callback:
            progress_callback(
                "video PDF archive failed - continuing ingredient extraction...",
                "Ingredients can still be extracted; the video PDF error was saved with the raw extraction files.",
            )

    return None


def build_video_pdf_recipe_data(
    recipe_url,
    page_text,
    structured_recipe_data=None,
    prefer_openai=False,
    progress_callback=None,
):
    if prefer_openai and os.getenv("OPENAI_API_KEY"):
        api_data = extract_video_recipe_pdf_data_with_openai(
            recipe_url,
            page_text,
            progress_callback=progress_callback,
        )

        if recipe_data_has_pdf_content(api_data):
            return api_data

    if recipe_data_has_pdf_content(structured_recipe_data):
        normalize_extracted_ingredient_fields(structured_recipe_data, source_text=page_text)
        normalize_extracted_equipment_fields(structured_recipe_data)
        return structured_recipe_data

    local_data = extract_recipe_from_social_video_text(recipe_url, page_text)

    if recipe_data_has_pdf_content(local_data):
        return local_data

    if os.getenv("OPENAI_API_KEY"):
        api_data = extract_video_recipe_pdf_data_with_openai(
            recipe_url,
            page_text,
            progress_callback=progress_callback,
        )

        if recipe_data_has_pdf_content(api_data):
            return api_data

    return structured_recipe_data if isinstance(structured_recipe_data, dict) else None


def extract_video_recipe_pdf_data_with_openai(recipe_url, page_text, progress_callback=None):
    if progress_callback:
        progress_callback(
            "formatting video recipe PDF with OpenAI...",
            "ChatGPT is turning the video text into recipe sections for the PDF.",
        )

    try:
        response_text = send_video_recipe_pdf_prompt_to_openai(
            build_video_recipe_pdf_prompt(
                recipe_url,
                page_text[:MAX_SOCIAL_VIDEO_PROMPT_CHARS],
            )
        )
        raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_PDF_API_RESPONSE.txt"
        raw_api_path.write_text(response_text, encoding="utf-8")

        json_data = json.loads(clean_json_response(response_text))
        json_data["source_url"] = recipe_url
        normalize_extracted_recipe_identity(json_data)
        normalize_extracted_ingredient_fields(json_data, source_text=page_text)
        normalize_extracted_equipment_fields(json_data)
        return json_data
    except Exception as exc:
        error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_SOCIAL_PDF_API_ERROR.txt"
        error_path.write_text(str(exc), encoding="utf-8")
        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
        final_error_code, final_error_message = classify_vision_ai_exception(exc)
        print(
            "[OpenAI] action=video-recipe-pdf-extraction "
            f"model={resolve_menu_model()} exception_type={type(exc).__name__} "
            f"openai_error_code={openai_error_code or 'n/a'} "
            f"openai_error_param={openai_error_param or 'n/a'} "
            f"final_error_code={final_error_code} "
            f"final_error_message={final_error_message}"
        )
        print(f"Video recipe PDF OpenAI formatting failed: {exc}")

    return None


def send_video_recipe_pdf_prompt_to_openai(prompt_text):
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        resolve_menu_model(),
        "video-recipe-pdf-extraction",
        [
            {
                "role": "system",
                "content": (
                    "You turn social/video cooking text into structured recipe JSON "
                    "with ingredients, equipment, and instructions. Return only valid JSON."
                ),
            },
            {
                "role": "user",
                "content": prompt_text,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action=video-recipe-pdf-extraction "
        f"model={resolved_model} temperature_included={temperature_included}"
    )
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name="video-recipe-pdf-extraction",
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, "video-recipe-pdf-extraction", model=resolved_model)

    return response.choices[0].message.content


def build_video_recipe_pdf_prompt(recipe_url, page_text):
    return build_prompt(
        recipe_url,
        f"""
This content came from a social/video recipe URL.

Create a clean recipe export from the public title, caption, description, and transcript text below.
The PDF will be built from your JSON, so prioritize complete recipe sections:
- display_name
- recipe_title
- servings / recipe amount
- level
- total_time
- prep_time
- inactive_time
- cook_time
- ingredients with quantity, unit, ingredient, and preparation split out
- equipment inferred from the recipe actions
- ordered instructions with temperatures, times, and equipment_used when present
- nutrition as an estimated per serving basis when exact nutrition is not provided

If the video text mentions an ingredient quantity in spoken instructions instead of a formal ingredient list, extract that quantity.
Ignore comments, hashtags, creator bio text, channel promotions, subscribe reminders, and unrelated social media text.

Social/video text:
{page_text}
""",
        additional_rules=social_video_estimation_rules(),
    )


def recipe_data_has_pdf_content(recipe_data):
    if not isinstance(recipe_data, dict):
        return False

    return any(
        isinstance(recipe_data.get(key), list) and bool(recipe_data.get(key))
        for key in ("ingredients", "equipment", "instructions")
    )


def build_video_text_pdf_html(recipe_url, page_text, recipe_title="", recipe_data=None):
    title_value = video_recipe_pdf_title(recipe_data, recipe_title)
    title = html.escape(title_value)
    source_url = html.escape(str(recipe_url or ""))
    body_html = format_video_recipe_data_for_pdf(recipe_data)
    title_image_html = format_video_recipe_title_image_for_pdf(recipe_data)

    if not body_html:
        body_html = format_labeled_text_for_pdf(page_text)

    return f"""
<!doctype html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title}</title>
    <style>
        body {{
            margin: 0;
            padding: 32px;
            font-family: Arial, sans-serif;
            color: #111;
            background: #fff;
            line-height: 1.42;
        }}
        h1 {{
            margin: 0 0 6px 0;
            font-size: 28px;
            line-height: 1.15;
        }}
        .source {{
            margin: 0 0 22px 0;
            color: #555;
            font-size: 12px;
            overflow-wrap: anywhere;
        }}
        .title-image {{
            margin: 0 0 22px 0;
            page-break-inside: avoid;
        }}
        .title-image img {{
            display: block;
            width: 100%;
            max-height: 320px;
            object-fit: cover;
            border-radius: 8px;
        }}
        h2 {{
            border-bottom: 1px solid #ddd;
            margin: 24px 0 10px 0;
            padding-bottom: 5px;
            font-size: 18px;
        }}
        h3 {{
            margin: 14px 0 6px 0;
            font-size: 14px;
            color: #333;
        }}
        .meta {{
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            margin: 0 0 18px 0;
        }}
        .meta span {{
            border: 1px solid #ddd;
            border-radius: 4px;
            padding: 4px 8px;
            font-size: 12px;
            color: #333;
        }}
        table {{
            border-collapse: collapse;
            width: 100%;
        }}
        th,
        td {{
            border-bottom: 1px solid #e4e4e4;
            padding: 7px 8px;
            text-align: left;
            vertical-align: top;
        }}
        th {{
            background: #f3f3f3;
            color: #333;
            font-size: 12px;
            text-transform: uppercase;
        }}
        .amount-cell {{
            width: 22%;
            white-space: nowrap;
        }}
        .section-row td {{
            background: #fafafa;
            color: #333;
            font-weight: 700;
            padding-top: 10px;
        }}
        .alternative-row td {{
            background: #fafafa;
            color: #444;
            font-size: 0.94em;
        }}
        .alternative-row td:nth-child(2) {{
            padding-left: 14px;
        }}
        .alternative-label {{
            color: #555;
            font-weight: 700;
            white-space: nowrap;
        }}
        ul,
        ol {{
            margin: 0;
            padding-left: 24px;
        }}
        li {{
            margin: 0 0 8px 0;
        }}
        .equipment-list {{
            padding-left: 20px;
        }}
        .equipment-category,
        .step-meta {{
            color: #666;
            font-size: 12px;
        }}
        pre {{
            margin: 0;
            white-space: pre-wrap;
            overflow-wrap: anywhere;
            font: inherit;
        }}
    </style>
</head>
<body>
    <h1>{title}</h1>
    <div class="source">Source: {source_url}</div>
    {title_image_html}
    {body_html}
</body>
</html>
"""


def video_recipe_pdf_title(recipe_data, fallback_title=""):
    if isinstance(recipe_data, dict):
        title = clean_recipe_text(recipe_data.get("recipe_title") or "")

        if title:
            return title

    return fallback_title or "Video Recipe"


def format_video_recipe_title_image_for_pdf(recipe_data):
    if not isinstance(recipe_data, dict):
        return ""

    cover_image = recipe_data.get("cover_image") or {}

    if not isinstance(cover_image, dict) or not cover_image:
        return ""

    src = recipe_pdf_cover_image_src(cover_image)

    if not src:
        return ""

    alt = clean_cover_image_text(
        cover_image.get("alt")
        or recipe_data.get("recipe_title")
        or "Recipe title image"
    )

    return (
        "<figure class=\"title-image\">"
        f"<img src=\"{html.escape(src, quote=True)}\" alt=\"{html.escape(alt, quote=True)}\">"
        "</figure>"
    )


def recipe_pdf_cover_image_src(cover_image):
    if not isinstance(cover_image, dict):
        return ""

    image_path = recipe_cover_image_file_path(cover_image)

    if image_path:
        mime_type = (
            clean_cover_image_text(cover_image.get("mime_type"))
            or mimetypes.guess_type(str(image_path))[0]
            or "image/jpeg"
        )

        try:
            image_data = base64.b64encode(image_path.read_bytes()).decode("ascii")
        except OSError:
            image_data = ""

        if image_data:
            return f"data:{mime_type};base64,{image_data}"

    for key in ("src", "url"):
        value = clean_cover_image_text(cover_image.get(key))

        if not value or value.startswith("/"):
            continue

        if value.startswith("data:image/") or cover_image_url_looks_usable(value):
            return value

    return ""


def format_video_recipe_data_for_pdf(recipe_data):
    if not recipe_data_has_pdf_content(recipe_data):
        return ""

    sections = []
    meta_html = format_video_recipe_meta_for_pdf(recipe_data)

    if meta_html:
        sections.append(meta_html)

    menu_metadata_html = format_recipe_menu_metadata_for_pdf(recipe_data)

    if menu_metadata_html:
        sections.append(menu_metadata_html)

    ingredients_html = format_video_recipe_ingredients_for_pdf(recipe_data.get("ingredients", []))

    if ingredients_html:
        sections.append(f"<h2>Ingredients</h2>{ingredients_html}")

    equipment_html = format_video_recipe_equipment_for_pdf(recipe_data.get("equipment", []))

    if equipment_html:
        sections.append(f"<h2>Equipment</h2>{equipment_html}")

    instructions_html = format_video_recipe_instructions_for_pdf(recipe_data.get("instructions", []))

    if instructions_html:
        sections.append(f"<h2>Instructions</h2>{instructions_html}")

    nutrition_html = format_video_recipe_nutrition_for_pdf(recipe_data.get("nutrition"))

    if nutrition_html:
        sections.append(f"<h2>Nutrition</h2>{nutrition_html}")

    return "\n".join(sections)


def clean_recipe_pdf_metadata_text(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(
            clean_recipe_pdf_metadata_text(item)
            for item in value
            if clean_recipe_pdf_metadata_text(item)
        )
    return clean_recipe_text(value)


def recipe_pdf_bool_text(value):
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value or "").strip().lower()
    if text in {"true", "1", "yes", "on"}:
        return "Yes"
    if text in {"false", "0", "no", "off"}:
        return "No"
    return ""


def first_recipe_pdf_metadata_text(*values):
    for value in values:
        text = clean_recipe_pdf_metadata_text(value)
        if text:
            return text
    return ""


def recipe_has_menu_metadata_for_pdf(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}

    if clean_recipe_text(recipe_data.get("source_type")).lower() == "menu_item_inferred":
        return True

    fields = (
        "restaurant_name",
        "restaurant_website_url",
        "source_menu_url",
        "menu_source_url",
        "restaurant_cuisine_tags",
        "restaurant_phone",
        "restaurant_address",
        "restaurant_hours_text",
        "restaurant_current_status",
        "restaurant_promotions",
        "menu_section",
        "menu_item_name",
        "menu_order_url",
        "menu_price",
        "menu_description",
    )
    if any(clean_recipe_pdf_metadata_text(recipe_data.get(field)) for field in fields):
        return True

    return bool(recipe_data.get("ai_inferred")) and any(
        clean_recipe_pdf_metadata_text(recipe_data.get(field))
        for field in ("restaurant_id", "menu_id", "menu_section_id", "menu_item_id")
    )


def format_recipe_pdf_metadata_table(rows):
    rendered_rows = []

    for label, value in rows:
        text = clean_recipe_pdf_metadata_text(value)
        if not text:
            continue
        rendered_rows.append(
            "<tr>"
            f"<th>{html.escape(label)}</th>"
            f"<td>{html.escape(text)}</td>"
            "</tr>"
        )

    if not rendered_rows:
        return ""

    return "<table class=\"metadata-table\">" + "".join(rendered_rows) + "</table>"


def format_recipe_menu_metadata_for_pdf(recipe_data):
    recipe_data = recipe_data if isinstance(recipe_data, dict) else {}

    if not recipe_has_menu_metadata_for_pdf(recipe_data):
        return ""

    restaurant_rows = [
        ("Restaurant Name", recipe_data.get("restaurant_name")),
        ("Restaurant Website", recipe_data.get("restaurant_website_url")),
        ("Source Menu URL", first_recipe_pdf_metadata_text(
            recipe_data.get("source_menu_url"),
            recipe_data.get("menu_source_url"),
            recipe_data.get("source_display_url"),
        )),
        ("Cuisine Tags", recipe_data.get("restaurant_cuisine_tags")),
        ("Phone", recipe_data.get("restaurant_phone")),
        ("Address", recipe_data.get("restaurant_address")),
        ("Hours", recipe_data.get("restaurant_hours_text")),
        ("Current Status", recipe_data.get("restaurant_current_status")),
        ("Rewards / Promotions", recipe_data.get("restaurant_promotions")),
        ("Online Payment Available", recipe_pdf_bool_text(recipe_data.get("restaurant_online_payment_available"))),
        ("Delivery Available", recipe_pdf_bool_text(recipe_data.get("restaurant_delivery_available"))),
    ]
    menu_item_rows = [
        ("Menu Section", recipe_data.get("menu_section")),
        ("Menu Item Name", recipe_data.get("menu_item_name")),
        ("Menu Order URL", first_recipe_pdf_metadata_text(
            recipe_data.get("menu_order_url"),
            recipe_data.get("deep_link_url"),
        )),
        ("Menu Price", recipe_data.get("menu_price")),
        ("Menu Description", recipe_data.get("menu_description")),
    ]
    restaurant_html = format_recipe_pdf_metadata_table(restaurant_rows)
    menu_item_html = format_recipe_pdf_metadata_table(menu_item_rows)
    blocks = []

    if restaurant_html:
        blocks.append(f"<h2>Restaurant / Menu Source Info</h2>{restaurant_html}")
    if menu_item_html:
        blocks.append(f"<h2>Menu Item Details</h2>{menu_item_html}")

    return "\n".join(blocks)


def format_video_recipe_meta_for_pdf(recipe_data):
    items = []
    fields = [
        ("servings", "Recipe Amount"),
        ("level", "Level"),
        ("total_time", "Total"),
        ("prep_time", "Prep"),
        ("inactive_time", "Inactive"),
        ("cook_time", "Cook"),
    ]

    for key, label in fields:
        value = clean_recipe_text(recipe_data.get(key) or "")

        if value:
            items.append(f"<span>{html.escape(label)}: {html.escape(value)}</span>")

    return f"<div class=\"meta\">{''.join(items)}</div>" if items else ""


def format_video_recipe_ingredients_for_pdf(ingredients):
    if not isinstance(ingredients, list) or not ingredients:
        return ""

    rows = []
    current_section = None

    for ingredient_index, item in enumerate(ingredients):
        if not isinstance(item, dict):
            value = clean_recipe_text(item)
            if value:
                rows.append(
                    "<tr>"
                    "<td class=\"amount-cell\"></td>"
                    f"<td>{html.escape(value)}</td>"
                    "<td></td>"
                    "</tr>"
                )
            continue

        section = clean_recipe_text(item.get("section") or "")

        if section and section != current_section:
            rows.append(
                "<tr class=\"section-row\">"
                f"<td colspan=\"3\">{html.escape(section)}</td>"
                "</tr>"
            )
            current_section = section

        for requirement_row in pdf_requirement_rows(item, ingredient_index):
            amount = clean_recipe_text(requirement_row.get("amount") or "")
            ingredient = clean_recipe_text(requirement_row.get("ingredient") or "")
            preparation = clean_recipe_text(requirement_row.get("preparation") or "")
            row_kind = clean_recipe_text(requirement_row.get("kind") or "ingredient")

            if row_kind == "ingredient":
                amount = format_video_ingredient_amount(item) or amount
                if item.get("optional") and preparation:
                    preparation = f"{preparation}; optional"
                elif item.get("optional"):
                    preparation = "optional"

            if not ingredient and not amount and not preparation:
                continue

            if row_kind == "alternative":
                alternative_label = clean_recipe_text(
                    requirement_row.get("label") or "Alternative"
                )
                rows.append(
                    "<tr class=\"alternative-row\">"
                    f"<td class=\"amount-cell\"><span class=\"alternative-label\">{html.escape(alternative_label)}:</span></td>"
                    f"<td colspan=\"2\">{html.escape(ingredient)}</td>"
                    "</tr>"
                )
            else:
                rows.append(
                    "<tr>"
                    f"<td class=\"amount-cell\">{html.escape(amount)}</td>"
                    f"<td>{html.escape(ingredient)}</td>"
                    f"<td>{html.escape(preparation)}</td>"
                    "</tr>"
                )

    if not rows:
        return ""

    return (
        "<table>"
        "<thead><tr><th>Amount</th><th>Ingredient</th><th>Prep</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table>"
    )


def format_video_ingredient_amount(item):
    quantity = clean_recipe_text(item.get("quantity") or "")
    unit = clean_recipe_text(item.get("unit") or "")

    if quantity and unit:
        return f"{quantity} {unit}"

    return quantity or unit


def format_video_recipe_equipment_for_pdf(equipment):
    if not isinstance(equipment, list) or not equipment:
        return ""

    items = []
    seen = set()

    for item in equipment:
        if isinstance(item, dict):
            name = clean_recipe_text(item.get("name") or "")
            category = clean_recipe_text(item.get("category") or "")
        else:
            name = clean_recipe_text(item)
            category = ""

        key = name.lower()

        if not name or key in seen:
            continue

        seen.add(key)
        category_html = (
            f" <span class=\"equipment-category\">({html.escape(category)})</span>"
            if category
            else ""
        )
        items.append(f"<li>{html.escape(name)}{category_html}</li>")

    return f"<ul class=\"equipment-list\">{''.join(items)}</ul>" if items else ""


def format_video_recipe_instructions_for_pdf(instructions):
    if not isinstance(instructions, list) or not instructions:
        return ""

    parts = []
    items = []
    current_section = None

    for fallback_number, item in enumerate(instructions, start=1):
        if isinstance(item, dict):
            section = clean_recipe_text(item.get("section") or "")
            instruction = clean_recipe_text(item.get("instruction") or "")
            metadata = format_video_instruction_metadata(item)
        else:
            section = ""
            instruction = clean_recipe_text(item)
            metadata = ""

        if not instruction:
            continue

        if section and section != current_section:
            if items:
                parts.append(f"<ol>{''.join(items)}</ol>")
                items = []
            parts.append(f"<h3>{html.escape(section)}</h3>")
            current_section = section

        items.append(
            "<li>"
            f"{html.escape(instruction)}"
            f"{metadata}"
            "</li>"
        )

    if items:
        parts.append(f"<ol>{''.join(items)}</ol>")

    return "\n".join(parts)


def format_video_instruction_metadata(item):
    values = []
    temperature = clean_recipe_text(item.get("temperature") or "")
    time_value = clean_recipe_text(item.get("time") or "")
    equipment_used = item.get("equipment_used") or []

    if temperature:
        values.append(f"Temp: {temperature}")

    if time_value:
        values.append(f"Time: {time_value}")

    if isinstance(equipment_used, list):
        equipment_text = ", ".join(
            clean_recipe_text(value)
            for value in equipment_used
            if clean_recipe_text(value)
        )

        if equipment_text:
            values.append(f"Uses: {equipment_text}")

    if not values:
        return ""

    return f"<div class=\"step-meta\">{' | '.join(html.escape(value) for value in values)}</div>"


def format_video_recipe_nutrition_for_pdf(nutrition):
    if not isinstance(nutrition, dict):
        return ""

    labels = [
        ("serving_basis", "Serving basis"),
        ("calories", "Calories"),
        ("carbohydrates", "Carbohydrates"),
        ("protein", "Protein"),
        ("fat", "Fat"),
        ("saturated_fat", "Saturated fat"),
        ("fiber", "Fiber"),
        ("sugar", "Sugar"),
        ("sodium", "Sodium"),
    ]
    rows = []

    for key, label in labels:
        value = clean_recipe_text(nutrition.get(key) or "")

        if value:
            rows.append(
                "<tr>"
                f"<td>{html.escape(label)}</td>"
                f"<td>{html.escape(value)}</td>"
                "</tr>"
            )

    other = nutrition.get("other") or []

    if isinstance(other, list):
        for item in other:
            if not isinstance(item, dict):
                continue

            name = clean_recipe_text(item.get("name") or "")
            value = clean_recipe_text(item.get("value") or "")

            if name and value:
                rows.append(
                    "<tr>"
                    f"<td>{html.escape(name)}</td>"
                    f"<td>{html.escape(value)}</td>"
                    "</tr>"
                )

    if not rows:
        return ""

    return f"<table><tbody>{''.join(rows)}</tbody></table>"


def format_labeled_text_for_pdf(page_text):
    sections = split_labeled_social_text(page_text)

    if not sections:
        return f"<pre>{html.escape(str(page_text or '').strip())}</pre>"

    return "\n".join(
        f"<h2>{html.escape(label)}</h2><pre>{html.escape(text)}</pre>"
        for label, text in sections
        if text
    )


def split_labeled_social_text(page_text):
    pattern = r"(?ims)^\s*(title|description|transcript|visible text):\s*(.*?)(?=^\s*(?:title|description|transcript|visible text):|\Z)"
    sections = []

    for match in re.finditer(pattern, str(page_text or "")):
        label = clean_recipe_text(match.group(1)).title()
        text = clean_recipe_text(match.group(2))

        if text:
            sections.append((label, text))

    return sections


def build_upload_image_pdf_html(upload_path, mime_type, filename, recipe_title=""):
    image_data = base64.b64encode(upload_path.read_bytes()).decode("ascii")
    title = html.escape(recipe_title or filename or "Uploaded Recipe")

    return f"""
<!doctype html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title}</title>
    <style>
        body {{
            margin: 0;
            padding: 24px;
            font-family: Arial, sans-serif;
            color: #111;
            background: #fff;
        }}
        h1 {{
            margin: 0 0 16px 0;
            font-size: 22px;
        }}
        img {{
            max-width: 100%;
            height: auto;
            display: block;
        }}
    </style>
</head>
<body>
    <h1>{title}</h1>
    <img src="data:{html.escape(mime_type)};base64,{image_data}" alt="{title}">
</body>
</html>
"""


def build_upload_text_pdf_html(page_text, filename, recipe_title=""):
    title = html.escape(recipe_title or filename or "Uploaded Recipe")
    text = html.escape(str(page_text or "").strip())

    return f"""
<!doctype html>
<html>
<head>
    <meta charset="utf-8">
    <title>{title}</title>
    <style>
        body {{
            margin: 0;
            padding: 32px;
            font-family: Arial, sans-serif;
            color: #111;
            background: #fff;
            line-height: 1.45;
        }}
        h1 {{
            margin: 0 0 18px 0;
            font-size: 24px;
        }}
        pre {{
            margin: 0;
            white-space: pre-wrap;
            overflow-wrap: anywhere;
            font: inherit;
        }}
    </style>
</head>
<body>
    <h1>{title}</h1>
    <pre>{text}</pre>
</body>
</html>
"""


def fetch_recipe_page_with_browser(recipe_url):
    driver = None

    try:
        driver = create_headless_chrome_driver()
        driver.set_page_load_timeout(18)

        try:
            driver.get(recipe_url)
        except Exception:
            html_text = driver.page_source or ""

            if len(html_text) > 1000:
                print("Browser fetch timed out after partial page load; using current HTML.")
                return html_text

            raise

        return driver.page_source or ""
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


def fetch_recipe_page_text(recipe_url):
    _, page_text = fetch_recipe_page(recipe_url)
    return page_text


# =========================================================
# PROMPT
# =========================================================
def build_prompt(recipe_url, page_text, additional_rules=""):
    additional_rules_text = str(additional_rules or "").strip()
    additional_rules_block = f"\n{additional_rules_text}\n" if additional_rules_text else ""

    return f"""
Extract the recipe information from this web page:

{recipe_url}

WEBPAGE TEXT:
{page_text}

Return ONLY valid JSON.

STRICT RULES:
- Do not include markdown.
- Do not include explanations.
- The final response must be valid JSON parsable by Python json.loads().
- Do not use trailing commas.
- Do not use smart quotes.
- Do not use comments.
- All string values must be wrapped in double quotes.
- Arrays and objects must have commas between every item.
- Use null if a value is missing or unknown.
- Preserve wording from the recipe when possible.
- Escape all newline characters inside JSON strings as \\n.
- Do NOT include raw line breaks inside JSON string values. Replace them with spaces.

========================
INGREDIENT RULES
========================
- ALWAYS split ingredients into: quantity, unit, ingredient, size, preparation, and notes.
- quantity and unit should only be null when truly absent from the recipe text.
- Unit must be one canonical singular value: teaspoon, tablespoon, fluid ounce, cup, pint, quart, gallon, milliliter, liter, ounce, pound, gram, kilogram, piece, clove, slice, sprig, stalk, bunch, head, leaf, package, packet, can, jar, bottle, box, bag, container, pinch, dash, drop, to taste, or as needed.
- Normalize aliases before returning JSON (for example tsp -> teaspoon, tbsp -> tablespoon, oz -> ounce, lb -> pound, g -> gram, kg -> kilogram, ml -> milliliter, l -> liter, pkg -> package).
- Never invent a unit when the source does not provide one.
- Put small, medium, large, and extra large in size, never in unit.
- Put preparation words such as whole, fresh, ripe, chopped, diced, minced, and sliced in preparation, never in unit.
- Preserve original_text exactly.
- Before returning JSON, re-read every original_text and verify quantity, unit, ingredient, size, preparation, and notes are split correctly.
- If original_text starts with a number, fraction, mixed fraction, or range, quantity must not be null.
- If original_text has a measurement word immediately after the quantity, unit must not be null.
- If original_text has text after a comma or a non-metric parenthetical such as "(melted)", "(chopped)", "(divided)", or "(room temperature)", preparation must not be null.
- The ingredient field must be the unique grocery item name only.
- Do NOT include quantity, unit, package size, metric conversion, or preparation in the ingredient field.
- Do NOT include words like "divided", "chopped", "melted", "shredded", "to taste", "as desired", "for garnish", or "optional" in the ingredient field.
- Put preparation words in preparation and other free-form qualifiers in notes.
- If an ingredient is optional, set optional = true.
- "pinch" and "pinches" are measurement units. Put them in unit, not ingredient.

- Preserve recipe usage modifiers in preparation:
  - "divided"
  - "room temperature"
  - "softened"
  - "cold"
  - "drained"
  - "rinsed"
  - "to taste"
  - "as desired"
  - "for garnish"

INGREDIENT CONFIDENCE RULES:
- Only extract ingredients that are explicitly present in the recipe.
- Do NOT infer missing ingredients from general cooking knowledge.
- Do NOT add water, oil, salt, or pepper unless explicitly mentioned.
- If uncertain whether something is an ingredient or instruction text, exclude it.
- Do not invent ingredient names. If an ingredient name is not present in the source text, set inferred = true and lower confidence instead of treating it as source-confirmed.
- For each ingredient object include original_text, parsed_name, normalized_name, quantity, unit, size, preparation, notes, confidence, inferred, warning, and food_review.
- original_text must preserve the source line. parsed_name is the grocery item parsed from original_text. normalized_name is the grocery-safe name used for shopping/master ingredient matching.
- Flag unusual generated ingredient names such as potato milk, chicken milk, beef milk, pork milk, onion milk, garlic milk, and pepper milk unless that exact phrase appears in the source text.
- Do not delete or silently replace suspicious ingredients. Keep the original ingredient text and add a food_review object with reason, confidence, and proposed correction options.
- For Huancaina-style recipes, suggested food_review corrections should prefer evaporated milk or milk over potato milk unless the source explicitly says potato milk.

IMPORTANT QUANTITY EXTRACTION RULES:
- ALWAYS attempt to extract quantity and unit.
- Do this for EVERY ingredient object, using original_text as the source of truth.
- If ingredient quantities appear anywhere in the page, including ingredient lists, instruction steps, notes, fillings, sauces, dough sections, headings, or recipe cards, extract them.
- NEVER discard quantities when they are present.
- Preserve fractional values exactly as strings.
- Preserve ranges exactly as strings.
- Preserve package sizes.
- Set base_quantity and base_unit to the ingredient quantity and unit at the recipe's default scale.
- If the page has recipe scale controls, base_quantity and base_unit should be the 1x/default quantities.

ALTERNATIVE INGREDIENT RULES:
- If one ingredient line gives a choice using "or", keep it as ONE ingredient object when the alternatives are substitutes for each other.
- Do NOT put the second alternative's quantity or unit inside the ingredient name.
- The ingredient field should contain only the alternative grocery item names joined by " OR ".
- Exception for two forms of the SAME grocery item: for "1 cup fresh or frozen corn", use ingredient = "corn", quantity = "1", unit = "cup", and preparation = "fresh". Add one substitutions entry for ingredient = "corn", quantity = "1", unit = "cup", and preparation = "frozen".
- Never return an ingredient name that begins with "OR".
- If the alternatives have different quantities or units, put the complete quantity choices in quantity and set unit to null.
- Preserve the full original line in original_text.
- Assign the store_section for the best primary grocery placement.
- If the source notes include a substitution tied to one specific ingredient, put the replacement grocery item in that ingredient object's substitutions array.
- substitutions must be ingredient-like objects with ingredient, quantity, unit, purchasable_item, store_section, optional, original_text, and preparation when known.
- Use source "Substitutions & Variations" bullets to populate matching ingredient substitutions, such as potatoes -> sweet potatoes or chicken broth -> vegetable broth.
- Do NOT put broad technique, serving, or storage notes in ingredient substitutions.

Examples:
- "1 egg"
  -> quantity = "1"
  -> unit = null
  -> ingredient = "egg"

- "125 g all-purpose flour"
  -> quantity = "125"
  -> unit = "gram"
  -> ingredient = "all-purpose flour"

- "4 Tablespoons unsalted butter, melted"
  -> quantity = "4"
  -> unit = "tablespoon"
  -> ingredient = "unsalted butter"
  -> preparation = "melted"

- "1 teaspoon vanilla extract"
  -> quantity = "1"
  -> unit = "teaspoon"
  -> ingredient = "vanilla extract"

- "salt and pepper to taste"
  -> quantity = null
  -> unit = null
  -> ingredient = "salt"
  -> preparation = "to taste"

- "Pinch ground nutmeg"
  -> quantity = "1"
  -> unit = "Pinch"
  -> ingredient = "ground nutmeg"
  -> preparation = null

- "Salt and pepper to taste (as desired)"
  -> quantity = null
  -> unit = null
  -> ingredient = "Salt and pepper"
  -> preparation = "to taste, as desired"

- "Parmesan and/or basil, for garnish"
  -> quantity = null
  -> unit = null
  -> ingredient = "Parmesan and/or basil"
  -> preparation = "for garnish"

- "Homemade Tomato Sauce, or sauce as desired, for serving"
  -> quantity = null
  -> unit = null
  -> ingredient = "Homemade Tomato Sauce"
  -> preparation = "or sauce as desired, for serving"

- "2 ounces cocoa butter or 1/4 cup vegetable oil"
  -> quantity = "2 ounces OR 1/4 cup"
  -> unit = null
  -> ingredient = "cocoa butter OR vegetable oil"
  -> preparation = null

- "1 cup butter or coconut oil, melted"
  -> quantity = "1"
  -> unit = "cup"
  -> ingredient = "butter OR coconut oil"
  -> preparation = "melted"

- If the webpage only contains instructions and no formal ingredient list:
  - infer ingredients from cooking steps
  - still extract quantities whenever they appear in the instructions

- If the same grocery item appears more than once because the page lists both US and metric measurements, keep only one ingredient object for that grocery item.
- Assign store_section and store_section_order.
- Use the grocery section that best matches the ingredient's real grocery store placement.
- Do NOT add ingredients that are not in the recipe.
- Combine duplicate ingredients when they clearly refer to the same grocery item.
- Keep the most complete quantity and preparation information.
- Do NOT create separate entries for metric conversions of the same ingredient.

- Convert unicode fractions into standard fraction strings:
  - "½" -> "1/2"
  - "¼" -> "1/4"
  - "¾" -> "3/4"

- Preserve mixed fractions exactly:
  - "1 1/2"
  - "2 3/4"

- Preserve quantity ranges exactly:
  - "2-4"
  - "3 to 5"

- If multiple units are shown for the same ingredient:
  - prefer the primary US measurement
  - ignore duplicate metric conversions when they refer to the same ingredient

FINAL INGREDIENT VALIDATION CHECK:
- For every item in ingredients:
  - Check original_text again.
  - If original_text = "1 egg", output quantity "1", unit null, ingredient "egg".
  - If original_text = "¼ cup plain yogurt", output quantity "1/4", unit "cup", ingredient "plain yogurt".
  - If original_text = "4 Tablespoons unsalted butter, melted", output quantity "4", unit "tablespoon", ingredient "unsalted butter", preparation "melted".
  - If original_text = "4 Tablespoons unsalted butter (melted)", output quantity "4", unit "tablespoon", ingredient "unsalted butter", preparation "melted".
  - If original_text = "2 ounces cocoa butter or 1/4 cup vegetable oil", output quantity "2 ounces OR 1/4 cup", unit null, ingredient "cocoa butter OR vegetable oil".
  - If any of these fields can be read from original_text, do not leave them null.

NORMALIZATION RULES:
- Singularize grocery ingredient names when appropriate.
  - "eggs" -> "egg"
  - "lemons" -> "lemon"
  - "limes" -> "lime"
  - "onions" -> "onion"
  - "tomatoes" -> "tomato"
  - "potatoes" -> "potato"
  - "carrots" -> "carrot"
- Apply singularization before duplicate detection so singular and plural forms do not both appear.

- Preserve branded or compound ingredient names exactly:
  - "cream of mushroom soup"
  - "soy sauce"
  - "olive oil"

- Do NOT over-normalize ingredient names.

CLASSIFICATION GUIDANCE:
- Eggs, milk, butter, yogurt, cream, cheese, and sour cream go in DAIRY & EGGS.
- Flour, sugar, brown sugar, powdered sugar, baking powder, baking soda, cocoa powder, chocolate chips, vanilla extract, and yeast go in BAKING.
- Salt, kosher salt, sea salt, black pepper, cinnamon, paprika, cumin, chili powder, garlic powder, onion powder, oregano, thyme, basil, and spice blends go in SPICES & SEASONINGS.
- Olive oil, vegetable oil, avocado oil, sesame oil, coconut oil, cooking spray, and vinegars go in OILS & VINEGARS.
- Pasta, noodles, rice, oats, quinoa, breadcrumbs, stuffing mix, and grains go in PASTA, RICE & GRAINS.
- Ketchup, mustard, mayonnaise, salsa, soy sauce, hot sauce, barbecue sauce, salad dressing, and marinades go in SAUCES & CONDIMENTS.
- Bread, buns, tortillas, bagels, rolls, croissants, and pastries go in BAKERY.
- Chips, crackers, popcorn, pretzels, granola bars, and cookies go in SNACKS.
- Frozen vegetables, frozen fruit, ice cream, frozen pizza, and frozen meals go in FROZEN.
- Fresh fruits, vegetables, herbs, and refrigerated produce go in PRODUCE.

STORE SECTIONS:
PRODUCE, MEAT & SEAFOOD, DAIRY & EGGS, FROZEN, DRY GOODS, PASTA, RICE & GRAINS, BAKING, CANNED, SAUCES & CONDIMENTS, SNACKS, BEVERAGES, SPICES & SEASONINGS, OILS & VINEGARS, BAKERY, DELI, HOUSEHOLD, PERSONAL CARE, PET SUPPLIES, MISC

ORDER:
PRODUCE = 1
MEAT & SEAFOOD = 2
DAIRY & EGGS = 3
FROZEN = 4
DRY GOODS = 5
PASTA, RICE & GRAINS = 6
BAKING = 7
CANNED = 8
SAUCES & CONDIMENTS = 9
SNACKS = 10
BEVERAGES = 11
SPICES & SEASONINGS = 12
OILS & VINEGARS = 13
BAKERY = 14
DELI = 15
HOUSEHOLD = 16
PERSONAL CARE = 17
PET SUPPLIES = 18
MISC = 19

========================
EQUIPMENT RULES
========================
- Extract ALL equipment/tools required to complete the recipe.
- You MUST infer equipment from the instructions when not explicitly listed.
- Before returning JSON, re-read every instruction and verify equipment includes all tools implied by the steps.
- Do not leave equipment empty when the instructions mention baking, boiling, mixing, whisking, cutting, rolling, draining, or cooling.

- Common inference examples:
  - "preheat oven" = oven
  - "bake on a sheet pan" = baking sheet
  - "cook in a skillet" = skillet
  - "boil water" = pot
  - "mix in a bowl" = mixing bowl
  - "whisk together" = whisk
  - "cut/chop" = knife, cutting board

- Include cooking tools, prep tools, cookware, and appliances.
- Use simple lowercase names.
- Remove duplicates.
- Do NOT include ingredients as equipment.
- If absolutely no equipment can be inferred, return an empty list [].
- Only include equipment that is actually used in the instructions.
- Always assign category using one of these exact values only: cookware, utensil, appliance, prep.
- Category mapping rules:
  - appliance: oven, microwave, stovetop, blender
  - cookware: skillet, pot, saucepan, baking sheet, dutch oven
  - utensil: whisk, spoon, spatula, tongs
  - prep: knife, cutting board, peeler, grater, mixing bowl

========================
COOKING INSTRUCTION RULES
========================
- Extract ONLY the actual cooking/preparation directions.
- Do NOT include intro text, serving suggestions, storage tips, FAQs, nutrition notes, comments, ads, or unrelated article text in instructions.
- Preserve the recipe's step order exactly.
- Each instruction must be one complete action step.
- Do NOT summarize the whole recipe into one paragraph.
- Do NOT invent missing steps.
- If the page has numbered instructions, use those numbers.
- If unnumbered, assign step_number in order starting at 1.
- Keep temperatures, times, pan sizes, ingredient amounts, and doneness cues exactly when present.
- Include prep steps such as chopping, boiling, draining, mixing, resting, baking, cooling, and serving only when they are part of the recipe directions.
- If instructions are split into sections such as "Make the sauce", "Cook the pasta", or "Assemble", preserve that section name.
- If no cooking instructions are found, return an empty list [].
- For each step, include "equipment_used" as a list of equipment names used in that step.

INSTRUCTION DEDUPE RULES:
- Remove duplicate instruction steps.
- Prefer the cleanest and most complete version of repeated instructions.
- Preserve original recipe order.

========================
RECIPE NOTE RULES
========================
- Extract helpful recipe notes separately in recipe_notes.
- Recipe notes include source sections such as "Notes", "Substitutions & Variations", "Storing & Reheating", "Top Tips", serving tips, make-ahead tips, or allergy/substitution guidance.
- When the source has "Substitutions & Variations", "Storing & Reheating", or "Top Tips", return those as separate recipe_notes entries with those exact headings.
- Do NOT collapse those sections into one generic "Notes" section.
- Do NOT put recipe notes into ingredients, equipment, or cooking instructions.
- Preserve note section headings and bullet wording when present.
- Drop empty note bullets and empty note sections.

========================
NUTRITION RULES
========================
- Extract nutritional information ONLY if it appears on the recipe page.
- Do NOT calculate, estimate, or invent nutrition values.
- Preserve the displayed value and unit when possible.
- Use null when a value is missing or unknown.
- If the page lists nutrition per serving, set serving_basis to "per serving".
- If the page lists nutrition for the full recipe, set serving_basis to "full recipe".
- If the serving basis is unclear, set serving_basis to null.
- Keep units inside value strings, such as "331 kcal", "15 g", "400 mg", or "20%".
- Put any nutrition item that does not fit the common fields into other.
- If no nutrition information is found, return nutrition with all fields as null and other as [].

========================
IMAGE RULES
========================
- If the page content includes a clear final recipe/product image URL, put it in cover_image.url.
- Prefer the finished dish or final baked/cooked product over logo, avatar, icon, step-by-step, or ingredient images.
- If no final recipe image URL is visible in the provided content, set cover_image values to null.

========================
RECIPE SCALING RULES
========================
- If the page displays recipe scale controls such as "1/2x", "1x", "2x", or "3x", capture them.
- Put the active/default value in scaling.selected_multiplier. This is usually 1.
- Put every available option in scaling.available_multipliers.
- Each scaling option must have:
  - label: the visible label, such as "1/2x" or "2x"
  - value: the numeric multiplier, such as 0.5 or 2
- If the page does not show scale controls, use these default options: 1/2x, 1x, 2x, 3x.

========================
RECIPE INFO RULES
========================
- Fill servings with the recipe amount, yield, portions, or best practical estimate, such as "4 servings", "6 portions", or "1 9-inch pan".
- Fill level with the displayed or estimated recipe difficulty, such as "Easy", "Intermediate", or "Advanced".
- Fill total_time, prep_time, inactive_time, and cook_time with displayed values when present, otherwise use practical estimates with units, such as "45 min", "1 hr 15 min", or "0 min".
- Use inactive_time for waiting, resting, chilling, cooling, or rising time when the recipe implies it. Use "0 min" when none is implied.
- Preserve displayed wording when available, such as "Intermediate", "1 hr 55 min", or "30 min".

{additional_rules_block}
========================
FINAL OUTPUT FORMAT
========================
{{
  "source_url": "{recipe_url}",
  "display_name": null,
  "recipe_title": null,
  "cover_image": {{
    "url": null,
    "alt": null,
    "source": null
  }},
  "servings": null,
  "level": null,
  "total_time": null,
  "prep_time": null,
  "inactive_time": null,
  "cook_time": null,
  "scaling": {{
    "selected_multiplier": 1,
    "base_multiplier": 1,
    "base_servings": null,
    "available_multipliers": [
      {{
        "label": "1/2x",
        "value": 0.5
      }},
      {{
        "label": "1x",
        "value": 1
      }},
      {{
        "label": "2x",
        "value": 2
      }},
      {{
        "label": "3x",
        "value": 3
      }}
    ]
  }},
  "ingredients": [
    {{
      "section": null,
      "original_text": null,
      "quantity": null,
      "unit": null,
      "base_quantity": null,
      "base_unit": null,
      "ingredient": null,
      "parsed_name": null,
      "normalized_name": null,
      "size": null,
      "preparation": null,
      "notes": null,
      "confidence": null,
      "inferred": false,
      "warning": null,
      "food_review": {{}},
      "substitutions": [
        {{
          "ingredient": null,
          "quantity": null,
          "unit": null,
          "purchasable_item": null,
          "store_section": null,
          "optional": true,
          "original_text": null,
          "preparation": null
        }}
      ],
      "optional": false,
      "store_section": null,
      "store_section_order": null
    }}
  ],
  "equipment": [
    {{
      "name": null,
      "category": null
    }}
  ],
  "instructions": [
    {{
      "section": null,
      "step_number": null,
      "instruction": null,
      "temperature": null,
      "time": null,
      "equipment_used": []
    }}
  ],
  "recipe_notes": [
    {{
      "heading": null,
      "items": []
    }}
  ],
  "nutrition": {{
    "serving_basis": null,
    "calories": null,
    "carbohydrates": null,
    "protein": null,
    "fat": null,
    "saturated_fat": null,
    "polyunsaturated_fat": null,
    "monounsaturated_fat": null,
    "trans_fat": null,
    "cholesterol": null,
    "sodium": null,
    "potassium": null,
    "fiber": null,
    "sugar": null,
    "vitamin_a": null,
    "vitamin_c": null,
    "calcium": null,
    "iron": null,
    "other": [
      {{
        "name": null,
        "value": null
      }}
    ]
  }}
}}
"""


def send_prompt_to_openai(prompt_text):
    messages = [
        {
            "role": "system",
            "content": "You extract recipe ingredients and return only valid JSON.",
        },
        {
            "role": "user",
            "content": prompt_text,
        },
    ]
    model_resolution = resolve_openai_model("menu")
    attempts = [model_resolution]
    if model_resolution.model != VISION_MODEL_FALLBACK:
        attempts.append(OpenAIModelResolution(
            model=VISION_MODEL_FALLBACK,
            source="fallback:gpt-4o-mini",
            purpose="menu",
        ))

    first_failure = None
    for attempt_index, attempt in enumerate(attempts):
        payload, temperature_included, resolved_model = build_openai_chat_payload(
            attempt.model,
            "recipe-text-extraction",
            messages,
            response_format={"type": "json_object"},
            temperature=0,
        )
        print(
            f"[OpenAI] action=recipe-text-extraction "
            f"model={resolved_model} model_source={attempt.source} "
            f"temperature_included={temperature_included}"
        )
        if attempt_index == 0 and adaptive.is_recipe_request():
            routed = adaptive.complete(get_openai_client, payload, "recipe-text-extraction", "recipe",
                                       throttled_chat_completion)
            if routed:
                return routed.text
        try:
            response = throttled_chat_completion(
                get_openai_client(),
                payload,
                action_name="recipe-text-extraction",
                model=resolved_model,
                kind="menu",
            )
            record_openai_usage(response, "recipe-text-extraction", model=resolved_model)
            return response.choices[0].message.content
        except Exception as exc:
            error_code, error_message = classify_vision_ai_exception(exc)
            openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
            print(
                "[OpenAI] action=recipe-text-extraction_exception "
                f"model={resolved_model} model_source={attempt.source} "
                f"exception_type={type(exc).__name__} str={str(exc)!r} repr={repr(exc)} "
                f"cause={repr(getattr(exc, '__cause__', None))} "
                f"context={repr(getattr(exc, '__context__', None))} "
                f"openai_error_code={openai_error_code or 'n/a'} "
                f"openai_error_param={openai_error_param or 'n/a'} "
                f"temperature_included={temperature_included} final_error_code={error_code}"
            )
            if (
                attempt_index == 0
                and len(attempts) > 1
                and error_code in {
                    "OPENAI_CONNECTION_ERROR",
                    "OPENAI_TIMEOUT",
                    "OPENAI_UNSUPPORTED_MODEL",
                    "OPENAI_UNSUPPORTED_PARAMETER",
                    "OPENAI_BAD_REQUEST",
                }
            ):
                first_failure = exc
                print(
                    "[OpenAI] RECIPE_MODEL_FALLBACK_USED "
                    f"from_model={resolved_model} to_model={VISION_MODEL_FALLBACK} "
                    f"reason={error_code}"
                )
                continue
            raise

    if first_failure is not None:
        raise first_failure

    raise RuntimeError("Recipe text extraction failed without an OpenAI response.")


def detect_image_mime_type(image_path, mime_type=""):
    resolved_mime = str(mime_type or "").split(";", 1)[0].strip().lower()
    if resolved_mime:
        return resolved_mime

    path = Path(image_path)
    extension_mime = mimetypes.guess_type(path.name or str(path))[0]
    if extension_mime:
        return extension_mime.lower()

    try:
        from PIL import Image
        ensure_heif_image_support()
        with Image.open(path) as image:
            if image.format:
                return f"image/{image.format.lower()}"
    except Exception:
        pass

    return "image/jpeg"


def ensure_heif_image_support():
    try:
        import pillow_heif
    except Exception:
        return False

    try:
        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


def image_mime_needs_openai_conversion(mime_type, image_path=None):
    normalized_mime = str(mime_type or "").split(";", 1)[0].strip().lower()
    if normalized_mime in VISION_SUPPORTED_IMAGE_MIME_TYPES:
        return False

    if normalized_mime in VISION_CONVERTIBLE_IMAGE_MIME_TYPES:
        return True

    suffix = Path(image_path).suffix.lower() if image_path else ""
    return suffix in VISION_CONVERTIBLE_IMAGE_SUFFIXES


def unsupported_phone_image_message(mime_type=""):
    normalized_mime = str(mime_type or "").split(";", 1)[0].strip().lower()
    if normalized_mime in {
        "image/heic",
        "image/heif",
        "image/heic-sequence",
        "image/heif-sequence",
    }:
        return (
            "This phone photo format could not be read. Upload JPEG or PNG, "
            "or change the phone camera format to Most Compatible."
        )

    return "Unsupported image format."


def normalize_image_bytes_for_openai(image_path, mime_type="", debug=None):
    upload_path = Path(image_path)
    original_bytes = upload_path.read_bytes()
    original_mime = str(mime_type or detect_image_mime_type(upload_path, "") or "").split(";", 1)[0].strip().lower()

    try:
        ensure_heif_image_support()
        from PIL import Image
        from PIL import ImageOps
    except Exception as exc:
        raise RuntimeError(f"Pillow image support is unavailable: {exc}") from exc

    try:
        with Image.open(io.BytesIO(original_bytes)) as image:
            original_format = str(image.format or "")
            mode_before = str(image.mode or "")
            size_before = tuple(image.size or (0, 0))
            max_dimension_before = max(size_before) if size_before else 0
            orientation = None
            try:
                orientation = image.getexif().get(274)
            except Exception:
                orientation = None
            transposed = ImageOps.exif_transpose(image)
            exif_transpose_applied = bool(
                orientation
                and int(orientation) not in {0, 1}
            )
            if transposed is not image:
                image = transposed

            if max(image.size or (0, 0)) > 1600:
                image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)

            if image.mode != "RGB":
                image = image.convert("RGB")

            mode_after = str(image.mode or "")
            size_after = tuple(image.size or (0, 0))
            max_dimension_after = max(size_after) if size_after else 0
            output = io.BytesIO()
            save_kwargs = {"format": "JPEG", "quality": 85}
            try:
                image.save(output, optimize=True, **save_kwargs)
            except Exception:
                output = io.BytesIO()
                image.save(output, **save_kwargs)
            normalized_bytes = output.getvalue()
    except Exception as exc:
        print(
            "[Vision] action=image_normalization_failed "
            f"file={str(upload_path)!r} original_mime={original_mime or 'unknown'} "
            f"original_bytes={len(original_bytes)} exception_type={type(exc).__name__} error={exc}"
        )
        raise RuntimeError(f"Image decode/conversion failed: {exc}") from exc

    details = {
        "original_format": original_format,
        "original_mime": original_mime or "application/octet-stream",
        "original_bytes": len(original_bytes),
        "output_format": "JPEG",
        "output_mime": "image/jpeg",
        "output_bytes": len(normalized_bytes),
        "image_mode_before": mode_before,
        "image_mode_after": mode_after,
        "exif_transpose_applied": bool(exif_transpose_applied),
        "max_dimension_before": max_dimension_before,
        "max_dimension_after": max_dimension_after,
    }
    if isinstance(debug, dict):
        debug.update(details)
        debug["mime_type"] = "image/jpeg"
        debug["openai_image_bytes"] = len(normalized_bytes)
    print(
        "[Vision] action=normalize_image_for_openai "
        f"original_format={original_format or 'unknown'} "
        f"original_mime={details['original_mime']} original_bytes={len(original_bytes)} "
        "output_format=JPEG output_mime=image/jpeg "
        f"output_bytes={len(normalized_bytes)} "
        f"image_mode_before={mode_before} image_mode_after={mode_after} "
        f"exif_transpose_applied={'yes' if exif_transpose_applied else 'no'} "
        f"max_dimension_before={max_dimension_before} max_dimension_after={max_dimension_after}"
    )
    return normalized_bytes, "image/jpeg", details


def prepare_image_bytes_for_openai(image_path, mime_type):
    image_bytes, output_mime, _details = normalize_image_bytes_for_openai(image_path, mime_type)
    return image_bytes, output_mime


def _openai_vision_result_from_exception(exc, action_name, model, model_source, image_bytes=0, base64_length=0, temperature_included=False, debug=None):
    openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
    error_code, error_message = classify_vision_ai_exception(exc)
    technical_message = str(exc or "").strip() or type(exc).__name__
    if isinstance(debug, dict):
        debug["error_code"] = error_code
        debug["error_message"] = error_message
        debug["technical_message"] = technical_message
        debug["exception_type"] = type(exc).__name__
        debug["exception_message"] = technical_message
        debug["openai_error_code"] = openai_error_code
        debug["openai_error_param"] = openai_error_param
        debug["request_completed"] = False
        debug["temperature_included"] = bool(temperature_included)

    print(
        "[Vision] action=openai_exception "
        f"action_name={action_name} model={model} model_source={model_source} "
        f"exception_type={type(exc).__name__} str={str(exc)!r} repr={repr(exc)} "
        f"cause={repr(getattr(exc, '__cause__', None))} "
        f"context={repr(getattr(exc, '__context__', None))} "
        f"openai_error_code={openai_error_code or 'n/a'} "
        f"openai_error_param={openai_error_param or 'n/a'} "
        f"image_bytes={image_bytes} base64_length={base64_length} "
        f"temperature_included={temperature_included} final_error_code={error_code}"
    )
    return VisionResult(
        ok=False,
        text="",
        model_used=model,
        model_source=model_source,
        action_name=action_name,
        error_code=error_code,
        error_message=error_message,
        technical_message=technical_message,
        exception_type=type(exc).__name__,
        openai_error_code=openai_error_code,
        openai_error_param=openai_error_param,
        image_bytes=image_bytes,
        base64_length=base64_length,
        temperature_included=bool(temperature_included),
        debug=debug if isinstance(debug, dict) else None,
    )


def _vision_failure_should_fallback(result):
    return result.error_code in {
        "OPENAI_CONNECTION_ERROR",
        "OPENAI_UNSUPPORTED_MODEL",
        "OPENAI_UNSUPPORTED_PARAMETER",
        "OPENAI_BAD_REQUEST",
        "OPENAI_INVALID_IMAGE_PAYLOAD",
    }


def call_openai_vision_image(
    image_path,
    prompt,
    action_name,
    preferred_model=None,
    debug=None,
):
    action_name = str(action_name or "vision").strip() or "vision"
    upload_path = Path(image_path)
    if isinstance(debug, dict):
        debug["action"] = action_name
        debug["file_path"] = str(upload_path)
        debug["filename"] = str(debug.get("filename") or upload_path.name)

    if not os.getenv("OPENAI_API_KEY"):
        result = VisionResult(
            ok=False,
            model_used=resolve_openai_model("vision", preferred_model).model,
            model_source=resolve_openai_model("vision", preferred_model).source,
            action_name=action_name,
            error_code="OPENAI_API_KEY_MISSING",
            error_message="OPENAI_API_KEY is missing or invalid.",
            technical_message="OPENAI_API_KEY is missing.",
            debug=debug if isinstance(debug, dict) else None,
        )
        if isinstance(debug, dict):
            debug["model"] = result.model_used
            debug["model_source"] = result.model_source
            debug["error_code"] = result.error_code
            debug["error_message"] = result.error_message
            debug["technical_message"] = result.technical_message
            debug["failed_status"] = "vision_request_sent"
        return result

    if not upload_path.is_file():
        result = VisionResult(
            ok=False,
            model_used=resolve_openai_model("vision", preferred_model).model,
            model_source=resolve_openai_model("vision", preferred_model).source,
            action_name=action_name,
            error_code="UPLOADED_FILE_MISSING",
            error_message="Uploaded image file does not exist.",
            technical_message=f"Missing file: {upload_path}",
            debug=debug if isinstance(debug, dict) else None,
        )
        if isinstance(debug, dict):
            debug["model"] = result.model_used
            debug["model_source"] = result.model_source
            debug["error_code"] = result.error_code
            debug["error_message"] = result.error_message
            debug["technical_message"] = result.technical_message
            debug["file_exists"] = False
            debug["failed_status"] = "image_uploaded"
        return result

    uploaded_file_size = upload_path.stat().st_size
    if isinstance(debug, dict):
        debug["file_exists"] = True
        debug["file_size"] = uploaded_file_size
        debug["uploaded_file_size"] = uploaded_file_size
        debug["image_uploaded"] = True

    try:
        image_bytes, output_mime, normalize_details = normalize_image_bytes_for_openai(
            upload_path,
            detect_image_mime_type(upload_path, ""),
            debug=debug,
        )
    except Exception as exc:
        result = _openai_vision_result_from_exception(
            exc,
            action_name,
            resolve_openai_model("vision", preferred_model).model,
            resolve_openai_model("vision", preferred_model).source,
            debug=debug,
        )
        result.error_code = "IMAGE_NORMALIZATION_FAILED"
        result.error_message = "Image decode/conversion failure."
        if isinstance(debug, dict):
            debug["error_code"] = result.error_code
            debug["error_message"] = result.error_message
            debug["failed_status"] = "image_uploaded"
        return result

    encoded_image = base64.b64encode(image_bytes).decode("ascii")
    base64_length = len(encoded_image)
    if isinstance(debug, dict):
        debug["mime_type"] = output_mime
        debug["openai_image_bytes"] = len(image_bytes)
        debug["encoded_base64_length"] = base64_length
        debug["vision_request"] = {
            "model": "",
            "model_source": "",
            "action": action_name,
            "filename": upload_path.name,
            "mime_type": output_mime,
            "prompt_length": len(str(prompt or "")),
            "data_url_prefix": "data:image/jpeg;base64,",
            **normalize_details,
        }

    attempts = [resolve_openai_model("vision", preferred_model)]
    if attempts[0].model != VISION_MODEL_FALLBACK:
        attempts.append(resolve_openai_model("vision", fallback=True))

    first_failure = None
    for attempt_index, model_resolution in enumerate(attempts):
        model = model_resolution.model
        model_source = model_resolution.source
        temperature_included = supports_custom_temperature(model)
        request_kwargs = {}
        if temperature_included:
            request_kwargs["temperature"] = 0
        if isinstance(debug, dict):
            debug["model"] = model
            debug["model_source"] = model_source
            debug["temperature_included"] = bool(temperature_included)
            debug["request_started"] = True
            debug["request_completed"] = False
            debug["vision_request_sent"] = True
            debug["failed_status"] = "vision_request_sent"
            debug["vision_request"]["model"] = model
            debug["vision_request"]["model_source"] = model_source
            debug["vision_request"]["temperature_included"] = bool(temperature_included)

        print(
            "[Vision] action=request_start "
            f"action_name={action_name} model={model} model_source={model_source} "
            f"temperature_included={temperature_included} "
            f"image_bytes={len(image_bytes)} base64_length={base64_length}"
        )
        try:
            vision_payload = {
                "model": model,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": str(prompt or "")},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/jpeg;base64," + encoded_image,
                            },
                        },
                    ],
                }],
                **request_kwargs,
            }
            profile = {"menu-image-extraction": "menu_recipes", "menu-image-fact-extraction": "facts",
                       "menu-url-image-section-extraction": "sections"}.get(action_name)
            if profile and attempt_index == 0:
                routed = adaptive.complete(openai_vision_client, vision_payload, action_name, profile,
                                           throttled_chat_completion, kind="vision")
                if routed:
                    if isinstance(debug, dict):
                        debug.update(model=routed.model, model_source="Smart Adaptive", request_completed=True,
                                     vision_response_received=True, failed_status="", fallback_used=routed.fallback_used)
                    return VisionResult(ok=True, text=routed.text, model_used=routed.model,
                                        model_source="Smart Adaptive", action_name=action_name,
                                        fallback_used=routed.fallback_used, image_bytes=len(image_bytes),
                                        base64_length=base64_length, debug=debug)
            response = throttled_chat_completion(
                openai_vision_client(),
                vision_payload,
                action_name=action_name,
                model=model,
                kind="vision",
            )
            text = str(response.choices[0].message.content or "")
            if not text.strip():
                empty_exc = RuntimeError("OpenAI returned an empty response.")
                result = _openai_vision_result_from_exception(
                    empty_exc,
                    action_name,
                    model,
                    model_source,
                    image_bytes=len(image_bytes),
                    base64_length=base64_length,
                    temperature_included=temperature_included,
                    debug=debug,
                )
                result.error_code = "OPENAI_EMPTY_RESPONSE"
                result.error_message = "OpenAI returned an empty response."
                if isinstance(debug, dict):
                    debug["error_code"] = result.error_code
                    debug["error_message"] = result.error_message
                return result

            record_openai_usage(response, action_name, model=model)
            if isinstance(debug, dict):
                debug["request_completed"] = True
                debug["vision_response_received"] = True
                debug["failed_status"] = ""
                debug["vision_response"] = text[:12000]

            result = VisionResult(
                ok=True,
                text=text,
                model_used=model,
                model_source=model_source,
                action_name=action_name,
                image_bytes=len(image_bytes),
                base64_length=base64_length,
                temperature_included=bool(temperature_included),
                debug=debug if isinstance(debug, dict) else None,
            )
            if attempt_index > 0 and first_failure is not None:
                result.fallback_used = True
                result.fallback_from_model = first_failure.model_used
                result.fallback_to_model = model
                if isinstance(debug, dict):
                    debug["fallback_used"] = True
                    debug["fallback_from_model"] = first_failure.model_used
                    debug["fallback_to_model"] = model
                print(
                    "[Vision] VISION_MODEL_FALLBACK_USED "
                    f"from_model={first_failure.model_used} to_model={model}"
                )
            print(
                "[Vision] action=request_success "
                f"action_name={action_name} model={model} model_source={model_source} "
                f"temperature_included={temperature_included}"
            )
            return result
        except adaptive.ExtractionError:
            raise
        except Exception as exc:
            if is_job_cancelled_exception(exc):
                raise
            result = _openai_vision_result_from_exception(
                exc,
                action_name,
                model,
                model_source,
                image_bytes=len(image_bytes),
                base64_length=base64_length,
                temperature_included=temperature_included,
                debug=debug,
            )
            if attempt_index == 0 and len(attempts) > 1 and _vision_failure_should_fallback(result):
                first_failure = result
                print(
                    "[Vision] VISION_MODEL_FALLBACK_USED "
                    f"from_model={model} to_model={VISION_MODEL_FALLBACK}"
                )
                if isinstance(debug, dict):
                    debug["fallback_used"] = True
                    debug["fallback_from_model"] = model
                    debug["fallback_to_model"] = VISION_MODEL_FALLBACK
                continue
            if first_failure is not None:
                result.fallback_used = True
                result.fallback_from_model = first_failure.model_used
                result.fallback_to_model = model
                if isinstance(debug, dict):
                    debug["fallback_used"] = True
                    debug["fallback_from_model"] = first_failure.model_used
                    debug["fallback_to_model"] = model
            return result


def send_image_prompt_to_openai(
    prompt_text,
    image_path,
    mime_type,
    model=None,
    request_timeout=None,
    max_retries=None,
    debug=None,
    action=None,
):
    debug_action = (
        str(debug.get("action") or action or "generate_recipe_from_image")
        if isinstance(debug, dict)
        else str(action or "generate_recipe_from_image")
    )
    result = call_openai_vision_image(
        image_path=str(image_path),
        prompt=prompt_text,
        action_name=debug_action,
        preferred_model=model,
        debug=debug,
    )
    if not result.ok:
        raise VisionRequestError(result)
    return result.text


def send_social_video_audio_image_prompt_to_openai(prompt_text, image_urls):
    content = [{"type": "text", "text": prompt_text}]

    for image_url in image_urls[:MAX_SOCIAL_VIDEO_IMAGE_URLS]:
        if not str(image_url or "").startswith(("http://", "https://", "data:image/")):
            continue
        content.append({
            "type": "image_url",
            "image_url": {
                "url": image_url,
            },
        })

    payload, temperature_included, resolved_model = build_openai_chat_payload(
        resolve_menu_model(),
        "social-video-audio-image-extraction",
        [
            {
                "role": "system",
                "content": (
                    "You extract recipes from social video audio transcripts and video images. "
                    "Return only valid JSON."
                ),
            },
            {
                "role": "user",
                "content": content,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action=social-video-audio-image-extraction "
        f"model={resolved_model} temperature_included={temperature_included}"
    )
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name="social-video-audio-image-extraction",
        model=resolved_model,
        kind="vision",
    )
    record_openai_usage(response, "social-video-audio-image-extraction", model=resolved_model)

    return response.choices[0].message.content


def send_file_prompt_to_openai(prompt_text, file_path, mime_type, filename):
    file_bytes = file_path.read_bytes()
    file_data = base64.b64encode(file_bytes).decode("ascii")

    payload, temperature_included, resolved_model = build_openai_chat_payload(
        resolve_menu_model(),
        "recipe-file-extraction",
        [
            {
                "role": "system",
                "content": "You extract recipe ingredients from recipe photos and documents and return only valid JSON.",
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "file",
                        "file": {
                            "filename": filename,
                            "file_data": f"data:{mime_type};base64,{file_data}",
                        },
                    },
                    {"type": "text", "text": prompt_text},
                ],
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action=recipe-file-extraction "
        f"model={resolved_model} temperature_included={temperature_included}"
    )
    if adaptive.is_recipe_request():
        routed = adaptive.complete(get_openai_client, payload, "recipe-file-extraction", "recipe", throttled_chat_completion)
        if routed:
            return routed.text
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name="recipe-file-extraction",
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, "recipe-file-extraction", model=resolved_model)

    return response.choices[0].message.content


def persist_recipe_output_document(recipe_url, json_data, *, json_path=None):
    """Persist full recipe JSON through the lazy durable compatibility boundary."""

    # recipe_edit_service imports extraction helpers at module initialization,
    # so this import must remain lazy to avoid a circular import.
    from PushShoppingList.services.recipe_edit_service import (
        save_recipe_output_to_path,
    )

    resolved_path = json_path or recipe_output_json_path(recipe_url)
    return save_recipe_output_to_path(resolved_path, json_data, url=recipe_url)


def save_json_response(recipe_url, response_text, html_text=None, source_text=None):
    cleaned = clean_json_response(response_text)

    base_name = recipe_internal_filename(recipe_url)
    json_path = OUTPUT_FOLDER / f"{base_name}.json"
    raw_path = RAW_FOLDER / f"{base_name}_RAW.txt"

    try:
        json_data = json.loads(cleaned)
        json_data["source_url"] = json_data.get("source_url") or recipe_url
        normalize_extracted_recipe_identity(json_data)
        normalize_extracted_ingredient_fields(json_data, source_text=source_text or html_text or "")
        normalize_extracted_equipment_fields(json_data)
        apply_recipe_info_metadata(json_data, html_text)
        apply_recipe_scaling_metadata(json_data, html_text)
        apply_recipe_cover_image_metadata(json_data, html_text, recipe_url)
        apply_recipe_note_metadata(json_data, html_text)
        apply_recipe_owner_metadata(json_data)
        upload_result = maybe_upload_recipe_archive_pdf_to_cloudflare(recipe_url)
        attach_cloudflare_pdf_metadata(
            recipe_url,
            json_data,
            upload_result,
            recipe_archive_pdf_path(recipe_url),
        )

        persist_recipe_output_document(
            recipe_url,
            json_data,
            json_path=json_path,
        )

        print(f"Saved JSON: {json_path}")

        return True, json_data

    except json.JSONDecodeError as exc:
        raw_path.write_text(response_text, encoding="utf-8")

        print(f"Invalid JSON. Saved raw response: {raw_path}")
        print(f"JSON error: {exc}")

        return False, None


def parse_json_text_response(recipe_url, response_text):
    cleaned = clean_json_response(response_text)

    if not cleaned:
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PARSE_ERROR.txt"
        raw_error_path.write_text(response_text, encoding="utf-8")
        return None, "The AI response was empty."

    try:
        json_data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PARSE_ERROR.txt"
        raw_error_path.write_text(response_text, encoding="utf-8")
        return None, f"Unable to parse AI response JSON: {exc}"

    if not isinstance(json_data, dict):
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_PARSE_ERROR.txt"
        raw_error_path.write_text(response_text, encoding="utf-8")
        return None, "The AI response was not a JSON object."

    return json_data, None


def build_normalized_import_object(
    source_type,
    source_name="",
    source_url="",
    uploaded_file_path="",
    extracted_text="",
    detected_food_photo=False,
    recipe_json=None,
    error_message="",
):
    return {
        "source_type": source_type,
        "source_name": source_name,
        "source_url": source_url,
        "uploaded_file_path": uploaded_file_path,
        "extracted_text": extracted_text,
        "detected_food_photo": bool(detected_food_photo),
        "recipe_json": recipe_json,
        "error_message": error_message,
    }


def upload_import_source_type(mime_type, filename, upload_path):
    suffix = upload_file_suffix(filename, upload_path)
    normalized_mime_type = str(mime_type or "").split(";", 1)[0].strip().lower()

    if (
        normalized_mime_type.startswith("image/")
        or suffix in VISION_SUPPORTED_IMAGE_SUFFIXES
        or suffix in VISION_CONVERTIBLE_IMAGE_SUFFIXES
    ):
        return "image"

    if normalized_mime_type == "application/pdf" or suffix == ".pdf":
        return "pdf"

    if normalized_mime_type.startswith("text/") or suffix in {".txt", ".md"}:
        return "text"

    return "document"


def upload_source_type_label(source_type):
    return {
        "url": "URL",
        "image": "Image",
        "pdf": "PDF",
        "document": "Document",
        "text": "Text",
    }.get(str(source_type or "").strip().lower(), "File")


def build_upload_failure_result(import_object, error_message, failed_step="extract", **extra):
    import_object = import_object if isinstance(import_object, dict) else {}
    import_object["error_message"] = error_message
    source_type = str(import_object.get("source_type") or "").strip().lower()
    default_model = resolve_vision_model() if source_type == "image" else resolve_menu_model()
    model_used = str(extra.pop("model_used", "")).strip() or str(default_model).strip() or str(MODEL)
    action = str(extra.pop("action", "read_text")).strip() or "read_text"
    error_code = str(extra.pop("error_code", "")).strip() or "OPENAI_REQUEST_FAILED"
    technical_message = str(extra.pop("technical_message", error_message) or error_message).strip()
    normalized_error_message = str(error_message or "").strip() or "Upload extraction failed."
    if normalized_error_message == error_code:
        normalized_error_message = f"{error_code}: {normalized_error_message}"
    debug_payload = extra.pop("debug", None)
    if not isinstance(debug_payload, dict):
        debug_payload = {}
    else:
        debug_payload = dict(debug_payload)
    debug_payload.setdefault("model", model_used)
    debug_payload.setdefault(
        "model_source",
        resolve_vision_model_source() if source_type == "image" else resolve_menu_model_source(),
    )
    debug_payload["action"] = action
    debug_payload["error_code"] = error_code
    debug_payload["error_message"] = normalized_error_message
    debug_payload["technical_message"] = technical_message

    print(
        "[recipe_import] action=upload_import_failed "
        f"source_type={import_object.get('source_type')} "
        f"source_name={str(import_object.get('source_name') or '')!r} "
        f"failed_step={failed_step} action={action} model={model_used} "
        f"final_error_code={error_code} error={error_message} "
        f"openai_error_code={debug_payload.get('openai_error_code') or 'n/a'} "
        f"openai_error_param={debug_payload.get('openai_error_param') or 'n/a'} "
        f"exception_type={debug_payload.get('exception_type') or 'n/a'}"
    )

    result = {
        "success": False,
        "ok": False,
        "error": normalized_error_message,
        "error_code": error_code,
        "error_message": normalized_error_message,
        "technical_message": technical_message,
        "failed_step": failed_step,
        "ingredients": [],
        "import_source": import_object,
        "source_type": import_object.get("source_type"),
        "source_type_label": upload_source_type_label(import_object.get("source_type")),
        "source_name": import_object.get("source_name"),
        "source_url": import_object.get("source_url"),
        "uploaded_file_path": import_object.get("uploaded_file_path"),
        "extracted_text": import_object.get("extracted_text") or "",
        "detected_food_photo": bool(import_object.get("detected_food_photo")),
        "model_used": model_used,
        "model": model_used,
        "model_source": debug_payload.get("model_source") or "",
        "action": action,
        "debug": debug_payload,
    }
    result.update(extra)
    return result


def parse_confidence(value):
    if isinstance(value, str):
        cleaned = value.strip().replace("%", "").strip()
        if not cleaned:
            return None
        value = cleaned

    try:
        value = float(value)
    except (TypeError, ValueError):
        return None

    if 0 <= value <= 1:
        return round(max(0.0, min(1.0, value)), 2)

    if 0 < value <= 100:
        return round(max(0.0, min(1.0, value / 100)), 2)

    return None


def normalize_confidence_level(value, default="medium"):
    if isinstance(value, str):
        candidate = value.strip().lower()
        if candidate in {"high", "medium", "low"}:
            return candidate

    parsed = parse_confidence(value)
    if parsed is None:
        return default

    if parsed >= 0.8:
        return "high"
    if parsed >= 0.55:
        return "medium"

    return "low"


FOOD_IMAGE_RECIPE_METADATA_DEFAULTS = {
    "servings": "4 servings",
    "level": "Easy",
    "total_time": "45 min",
    "prep_time": "15 min",
    "inactive_time": "0 min",
    "cook_time": "30 min",
}

FOOD_IMAGE_RECIPE_METADATA_ALIASES = {
    "servings": (
        "servings",
        "recipe_amount",
        "recipe_yield",
        "yield",
        "portions",
        "serves",
    ),
    "level": ("level", "difficulty", "recipe_difficulty"),
    "total_time": ("total_time", "total", "recipe_total_time", "estimated_total_time"),
    "prep_time": ("prep_time", "prep", "recipe_prep_time", "hands_on_time"),
    "inactive_time": (
        "inactive_time",
        "inactive",
        "recipe_inactive_time",
        "rest_time",
        "waiting_time",
        "chill_time",
        "rise_time",
    ),
    "cook_time": ("cook_time", "cook", "recipe_cook_time", "cooking_time"),
}

FOOD_IMAGE_EMPTY_RECIPE_INFO_VALUES = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "not specified",
    "unknown",
}


def normalize_food_image_recipe_metadata(json_data):
    if not isinstance(json_data, dict):
        return

    for key in FOOD_IMAGE_RECIPE_METADATA_DEFAULTS:
        value = food_image_recipe_metadata_value(json_data, key)
        json_data[key] = value or FOOD_IMAGE_RECIPE_METADATA_DEFAULTS[key]

    apply_recipe_scaling_metadata(json_data)


def food_image_recipe_metadata_value(json_data, key):
    for alias in FOOD_IMAGE_RECIPE_METADATA_ALIASES.get(key, (key,)):
        if alias not in json_data:
            continue

        value = json_data.get(alias)
        if isinstance(value, bool) or value in (None, "", [], {}):
            continue

        if isinstance(value, (int, float)):
            if key == "servings":
                return f"{value:g} servings"
            if key.endswith("_time"):
                return f"{value:g} min"

        if isinstance(value, (list, dict)):
            continue

        cleaned = (
            clean_recipe_text(value)
            if key == "servings"
            else clean_recipe_info_value(value)
        )
        if cleaned.lower() not in FOOD_IMAGE_EMPTY_RECIPE_INFO_VALUES:
            return cleaned

    return ""


def normalize_ingredient_candidates(raw_ingredients):
    rows = []
    seen = set()

    for item in raw_ingredients or []:
        if isinstance(item, str):
            row = {"original_text": clean_recipe_text(item)}
            parsed = parse_structured_ingredient_line(row["original_text"])
            row["quantity"] = row.get("quantity") or parsed["quantity"]
            row["unit"] = row.get("unit") or parsed["unit"]
            row["ingredient"] = row.get("ingredient") or parsed["ingredient"]
            row["preparation"] = ""
            row["optional"] = False
            rows.append(row)
            continue

        if not isinstance(item, dict):
            continue

        ingredient = clean_recipe_text(
            item.get("ingredient")
            or item.get("name")
            or item.get("original_text")
        )
        original_text = clean_recipe_text(item.get("original_text"))

        if not original_text and ingredient:
            pieces = [
                clean_recipe_text(item.get("quantity")),
                clean_recipe_text(item.get("unit")),
                ingredient,
                clean_recipe_text(item.get("preparation")),
            ]
            original_text = " ".join(part for part in pieces if part)

        if not ingredient and original_text:
            ingredient = parse_structured_ingredient_line(original_text)["ingredient"]

        if not ingredient:
            continue

        key = normalize_ingredient_key(ingredient)
        if not key or key in seen:
            continue

        row = {
            "original_text": original_text or ingredient,
            "quantity": item.get("quantity"),
            "unit": item.get("unit"),
            "ingredient": ingredient,
            "preparation": item.get("preparation"),
            "optional": bool(item.get("optional")),
            "section": item.get("section"),
            "store_section": item.get("store_section"),
        }

        rows.append(row)
        seen.add(key)

    if rows:
        normalize_extracted_ingredient_fields({"ingredients": rows})

    return rows


def normalize_vision_ingredient_candidates(raw_ingredients):
    rows = []

    for row in normalize_ingredient_candidates(raw_ingredients):
        if not isinstance(row, dict):
            continue

        original_text = clean_recipe_text(row.get("original_text") or "")
        parsed_line = parse_structured_ingredient_line(original_text)
        ingredient = clean_recipe_text(
            row.get("ingredient")
            or parsed_line.get("ingredient")
            or original_text
        )

        if not original_text:
            original_text = clean_recipe_text(
                " ".join(
                    part
                    for part in [
                        clean_recipe_text(row.get("quantity")),
                        clean_recipe_text(row.get("unit")),
                        ingredient,
                        clean_recipe_text(row.get("preparation")),
                    ]
                    if part
                )
            )

        rows.append({
            "section": clean_recipe_text(row.get("section") or ""),
            "original_text": original_text or ingredient,
            "quantity": clean_recipe_text(row.get("quantity") or ""),
            "unit": clean_recipe_text(row.get("unit") or ""),
            "ingredient": ingredient,
            "preparation": clean_recipe_text(row.get("preparation") or ""),
            "optional": bool(row.get("optional")),
            "estimated_from_image": bool(row.get("estimated_from_image", True)),
            "confidence": normalize_confidence_level(row.get("confidence"), default="medium"),
        })

    return rows


def normalize_recipe_text_list(value):
    if isinstance(value, list):
        rows = []

        for item in value:
            if isinstance(item, dict):
                text = clean_recipe_text(
                    item.get("text")
                    or item.get("instruction")
                    or item.get("step")
                    or item.get("name")
                    or item.get("note")
                )
            else:
                text = clean_recipe_text(item)

            if text:
                rows.append(text)

        return rows

    raw_text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    rows = [
        clean_recipe_text(part)
        for part in re.split(r"\n+", raw_text)
        if clean_recipe_text(part)
    ]
    if rows:
        return rows

    text = clean_recipe_text(value)
    return [text] if text else []


def normalize_recipe_note_items(value):
    if isinstance(value, list):
        rows = []
        for item in value:
            if isinstance(item, dict):
                text = clean_recipe_text(
                    item.get("text")
                    or item.get("note")
                    or item.get("item")
                    or item.get("content")
                    or item.get("description")
                )
            else:
                text = clean_recipe_text(item)
            if text:
                rows.append(text)
        return rows

    if isinstance(value, str):
        rows = [
            clean_recipe_text(part)
            for part in re.split(r"\n+", value.replace("\r\n", "\n").replace("\r", "\n"))
            if clean_recipe_text(part)
        ]
        return rows

    text = clean_recipe_text(value)
    return [text] if text else []


RECIPE_NOTE_HEADING_ALIASES = {
    "substitutions": "Substitutions & Variations",
    "substitution": "Substitutions & Variations",
    "substitutions variations": "Substitutions & Variations",
    "substitution variation": "Substitutions & Variations",
    "substitutions and variations": "Substitutions & Variations",
    "substitution and variation": "Substitutions & Variations",
    "variations": "Substitutions & Variations",
    "variation": "Substitutions & Variations",
    "storing": "Storing & Reheating",
    "storage": "Storing & Reheating",
    "reheating": "Storing & Reheating",
    "storing reheating": "Storing & Reheating",
    "storage reheating": "Storing & Reheating",
    "storing and reheating": "Storing & Reheating",
    "storage and reheating": "Storing & Reheating",
    "store reheat": "Storing & Reheating",
    "storing reheat": "Storing & Reheating",
    "store and reheat": "Storing & Reheating",
    "storing and reheat": "Storing & Reheating",
    "make ahead": "Storing & Reheating",
    "make ahead storage": "Storing & Reheating",
    "top tips": "Top Tips",
    "tips": "Top Tips",
    "recipe tips": "Top Tips",
    "expert tips": "Top Tips",
    "cooking tips": "Top Tips",
}
GENERIC_RECIPE_NOTE_HEADINGS = {
    "note",
    "notes",
    "recipe note",
    "recipe notes",
    "source note",
    "source notes",
}


def recipe_note_heading_key(value):
    text = clean_recipe_text(value).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def canonical_recipe_note_heading(value):
    text = clean_recipe_text(value).strip().rstrip(":").strip()
    if not text:
        return ""
    return RECIPE_NOTE_HEADING_ALIASES.get(recipe_note_heading_key(text), text)


def recipe_note_heading_is_generic(value):
    return recipe_note_heading_key(value) in GENERIC_RECIPE_NOTE_HEADINGS


def recipe_note_heading_from_line(line):
    text = clean_recipe_text(line).strip()
    if not text:
        return ""

    candidate_source = text.split(":", 1)[0] if ":" in text else text
    candidate = re.sub(r"^\s*[-*]\s+", "", candidate_source).strip()
    candidate = re.sub(r"^\s*\d+[.)]\s+", "", candidate).strip().rstrip(":").strip()
    key = recipe_note_heading_key(candidate)

    if key in RECIPE_NOTE_HEADING_ALIASES:
        return RECIPE_NOTE_HEADING_ALIASES[key]

    if key in GENERIC_RECIPE_NOTE_HEADINGS:
        return "Notes"

    if not text.endswith(":") or len(candidate) > 80:
        return ""

    return candidate


def clean_recipe_note_item_line(line):
    text = clean_recipe_text(line)
    text = re.sub(r"^\s*[-*]\s+", "", text).strip()
    text = re.sub(r"^\s*\d+[.)]\s+", "", text).strip()
    return text


def split_recipe_note_text_sections(value):
    raw_text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
    sections = []
    current_heading = ""
    current_items = []

    def flush_current():
        nonlocal current_heading, current_items
        if current_items:
            sections.append({
                "heading": canonical_recipe_note_heading(current_heading),
                "items": current_items,
            })
        current_heading = ""
        current_items = []

    for line in lines:
        heading = recipe_note_heading_from_line(line)
        if heading:
            inline_text = ""
            if ":" in line:
                _, inline_text = line.split(":", 1)
                inline_text = clean_recipe_note_item_line(inline_text)

            flush_current()
            current_heading = heading
            if inline_text:
                current_items.append(inline_text)
            continue

        item = clean_recipe_note_item_line(line)
        if item:
            current_items.append(item)

    flush_current()
    return consolidate_recipe_note_sections(sections)


def consolidate_recipe_note_sections(sections):
    rows = []
    by_key = {}

    for section in (sections if isinstance(sections, list) else []):
        if not isinstance(section, dict):
            continue

        heading = canonical_recipe_note_heading(section.get("heading") or "")

        items = normalize_recipe_note_items(section.get("items"))
        if not heading and not items:
            continue

        key = recipe_note_heading_key(heading) if heading else f"__plain_{len(rows)}"
        existing = by_key.get(key)

        if not existing:
            existing = {"heading": heading, "items": []}
            rows.append(existing)
            by_key[key] = existing

        seen = {recipe_note_heading_key(item) for item in existing["items"]}
        for item in items:
            item_key = recipe_note_heading_key(item)
            if item_key and item_key not in seen:
                existing["items"].append(item)
                seen.add(item_key)

    return [
        section
        for section in rows
        if section.get("heading") or section.get("items")
    ]


def normalize_recipe_note_sections(value, include_plain_strings=True):
    if isinstance(value, dict):
        nested_sections = value.get("sections") or value.get("recipe_notes")
        if isinstance(nested_sections, list):
            return normalize_recipe_note_sections(nested_sections, include_plain_strings=include_plain_strings)

        heading = clean_recipe_text(
            value.get("heading")
            or value.get("title")
            or value.get("section")
            or value.get("name")
        )
        items = []
        for key in ("items", "bullets", "points", "list"):
            items = normalize_recipe_note_items(value.get(key))
            if items:
                break

        if not items:
            items = normalize_recipe_note_items(
                value.get("text")
                or value.get("note")
                or value.get("content")
                or value.get("description")
            )

        if (not heading or recipe_note_heading_is_generic(heading)) and items:
            split_sections = split_recipe_note_text_sections("\n".join(items))
            if split_sections and any(section.get("heading") for section in split_sections):
                return split_sections

        return consolidate_recipe_note_sections([{"heading": heading, "items": items}])

    if isinstance(value, list):
        sections = []
        plain_items = []

        for item in value:
            if isinstance(item, dict):
                sections.extend(normalize_recipe_note_sections(item, include_plain_strings=True))
            elif include_plain_strings:
                plain_items.extend(normalize_recipe_note_items(item))

        if plain_items:
            split_sections = split_recipe_note_text_sections("\n".join(plain_items))
            sections.extend(split_sections or [{"heading": "", "items": plain_items}])

        return consolidate_recipe_note_sections(sections)

    if include_plain_strings:
        split_sections = split_recipe_note_text_sections(value)
        if split_sections:
            return split_sections

        items = normalize_recipe_note_items(value)
        return consolidate_recipe_note_sections([{"heading": "", "items": items}]) if items else []

    return []


def build_food_image_inference_prompt(recipe_url, filename, user_description=""):
    user_description = clean_recipe_text(user_description)
    user_description_hint = (
        "\nUser description:\n"
        f"\"{user_description}\"\n"
        "Use this description to resolve ambiguous ingredients and missing steps.\n"
        if user_description
        else ""
    )
    return f"""
Analyze this food photo and create a likely recipe.
Identify visible ingredients, estimate reasonable quantities, equipment, and instructions.
Return strict JSON only.
Mark every ingredient as estimated_from_image=true and include confidence notes.
Do not claim certainty.
{user_description_hint}

Return JSON with exactly this shape:
{{
  "recipe_name": "AI-Inferred recipe title",
  "recipe_title": "AI-Inferred recipe title",
  "display_name": "Short card-friendly title",
  "servings": null,
  "estimated_from_image": true,
  "confidence_notes": ["Visible ingredients are estimated from the image."],
  "level": "Easy",
  "ingredients": [
    {{
      "quantity": "1",
      "unit": "cup",
      "ingredient": "rice",
      "parsed_name": "rice",
      "normalized_name": "rice",
      "estimated_from_image": true,
      "confidence": "medium",
      "inferred": true,
      "warning": "",
      "food_review": {{}},
      "preparation": "",
      "optional": false,
      "section": "",
      "original_text": "1 cup rice"
    }}
  ],
  "visible_ingredients": ["rice", "onions", "olive oil"],
  "inferred_ingredients": ["rice", "onion", "salt", "pepper", "olive oil"],
  "equipment": ["large pan", "spatula"],
  "instructions": ["Cook ingredients.", "Adjust seasoning and serve."],
  "nutrition": {{
    "calories": "",
    "protein": "",
    "carbs": "",
    "fat": "",
    "fiber": "",
    "sodium": ""
  }},
  "extraction_confidence": 0.0,
  "extraction_mode": "image_estimate",
  "image_analysis_notes": "notes...",
  "shopping_list_items": ["rice", "onion", "olive oil"]
}}

Rules:
- If the image does not show food or a meal, return an empty ingredients array and explain that in image_analysis_notes.
- Use only clearly visible ingredients in visible_ingredients.
- Use grocery-store ingredients with quantities and sections.
- Include reasonable likely pantry staples in inferred_ingredients and ingredients only when needed for a plausible recipe.
- If a user description is provided, treat it as a high-priority hint for ingredient selection and method flow.
- Do not claim the result is exact; treat all inferred items as estimated.
- Do not invent unusual ingredient names. Mark non-visible or uncertain ingredients with inferred=true instead of source-confirmed confidence.
- Flag potato milk, chicken milk, beef milk, pork milk, onion milk, garlic milk, and pepper milk with a warning and food_review unless that exact phrase appears in the user description.
- Do not delete or silently replace suspicious ingredients. Keep the generated ingredient and add proposed food_review correction options.
- For Huancaina-style recipes, suggested food_review corrections should prefer evaporated milk or milk over potato milk unless the user description explicitly says potato milk.
- Do not claim ingredient amounts are exact; they should be treated as estimates.
- Include a confidence score between 0 and 1 in extraction_confidence.
- Return `confidence` per ingredient as one of: "high", "medium", or "low".
- Return valid JSON only.
"""


def infer_food_image_recipe(recipe_url, upload_path, mime_type, filename, user_description="", debug=None):
    model_resolution = resolve_openai_model("vision")
    vision_model = model_resolution.model
    prompt_text = build_food_image_inference_prompt(recipe_url, filename, user_description)
    if isinstance(debug, dict):
        debug.setdefault("action", "generate_recipe_from_image")
        debug["vision_request"] = {
            "model": str(vision_model),
            "model_source": model_resolution.source,
            "filename": str(filename or ""),
            "mime_type": str(mime_type or ""),
            "prompt_length": len(prompt_text),
            "prompt": prompt_text,
        }
        debug["model"] = str(vision_model)
        debug["model_source"] = model_resolution.source

    if not str(vision_model or "").strip():
        return None, set_vision_debug_error(
            debug,
            "OPENAI_API_KEY_MISSING",
            "OPENAI_API_KEY is missing or invalid.",
            failed_status="vision_request_sent",
        )

    if not os.getenv("OPENAI_API_KEY"):
        return None, set_vision_debug_error(
            debug,
            "OPENAI_API_KEY_MISSING",
            "OPENAI_API_KEY is missing or invalid.",
            failed_status="vision_request_sent",
        )

    if isinstance(debug, dict):
        debug["vision_request_sent"] = True
    log_vision_debug_step(debug, "Sending image to AI", model=vision_model, filename=filename, mime_type=mime_type)

    try:
        response_text = send_image_prompt_to_openai(
            prompt_text,
            upload_path,
            mime_type,
            model=vision_model,
            debug=debug,
        )
    except Exception as exc:
        error_code, error_message = classify_vision_ai_exception(exc)
        set_vision_debug_exception(debug, exc)
        print(
            "[Vision] action=recipe_image_inference_failed "
            f"model={vision_model} "
            f"error_code={error_code} "
            f"exception_type={type(exc).__name__}"
        )
        return None, set_vision_debug_error(
            debug,
            error_code,
            error_message,
            failed_status="vision_response_received",
        )

    response_text = str(response_text or "")
    response_length = len(response_text)
    if isinstance(debug, dict):
        debug["vision_response_received"] = bool(response_text.strip())
        debug["response_length"] = response_length
        debug["vision_response"] = response_text[:12000]
    log_vision_debug_step(debug, "AI response received", received=bool(response_text.strip()))
    log_vision_debug_step(debug, "Response length", response_length=response_length)

    if not response_text.strip():
        return None, set_vision_debug_error(
            debug,
            "OPENAI_EMPTY_RESPONSE",
            "AI returned empty response.",
            failed_status="vision_response_received",
        )

    parsed, parse_error = parse_json_text_response(recipe_url, response_text)
    if parse_error:
        if isinstance(debug, dict):
            debug["json_parse_success"] = False
            debug["recipe_json_parsed"] = False
        return None, set_vision_debug_error(
            debug,
            "VISION_RESPONSE_PARSE_FAILED",
            f"JSON parsing failed: {parse_error}",
            failed_status="json_parse_success",
        )

    parsed = parsed if isinstance(parsed, dict) else {}
    if isinstance(debug, dict):
        debug["json_parse_success"] = True
        debug["recipe_json_parsed"] = True
        debug["recipe_json"] = parsed
    log_vision_debug_step(debug, "JSON parse success")

    ingredient_candidates = (
        parsed.get("ingredients")
        or parsed.get("estimated_ingredients")
        or parsed.get("shopping_list_items")
        or []
    )
    ingredients = normalize_vision_ingredient_candidates(ingredient_candidates)
    visible = normalize_ingredient_candidates(parsed.get("visible_ingredients", []))
    inferred = normalize_ingredient_candidates(parsed.get("inferred_ingredients", []))
    parsed["ingredients"] = ingredients
    parsed["visible_ingredients"] = [row.get("ingredient") for row in visible if row.get("ingredient")]
    parsed["inferred_ingredients"] = [row.get("ingredient") for row in inferred if row.get("ingredient")]
    parsed["shopping_list_items"] = extract_ingredients_from_result({"ingredients": ingredients})
    if isinstance(debug, dict):
        debug["ingredient_count"] = len(ingredients)
    log_vision_debug_step(debug, "Ingredient count", ingredient_count=len(ingredients))

    parsed["equipment"] = normalize_recipe_text_list(parsed.get("equipment"))

    parsed["model_used"] = str(debug.get("model") if isinstance(debug, dict) else vision_model)
    parsed["model"] = str(debug.get("model") if isinstance(debug, dict) else vision_model)
    parsed["model_source"] = str(debug.get("model_source") if isinstance(debug, dict) else model_resolution.source)

    instructions = normalize_recipe_text_list(
        parsed.get("instructions")
        or parsed.get("steps")
        or parsed.get("method")
    )
    if ingredients and not instructions:
        instructions = [
            "Review the estimated ingredients from the food photo before cooking.",
            "Prepare the dish using the likely method for the visible meal, adjusting quantities and seasoning as needed.",
        ]
    parsed["instructions"] = instructions

    if not isinstance(parsed.get("nutrition"), dict):
        parsed["nutrition"] = {}
    nutrition_source = parsed["nutrition"]
    nutrition_serving_basis = clean_recipe_text(
        nutrition_source.get("serving_basis")
        or nutrition_source.get("basis")
        or nutrition_source.get("per")
        or ""
    )
    parsed["nutrition"] = {
        "serving_basis": nutrition_serving_basis,
        "calories": clean_recipe_text(nutrition_source.get("calories") or ""),
        "protein": clean_recipe_text(nutrition_source.get("protein") or ""),
        "carbs": clean_recipe_text(nutrition_source.get("carbs") or nutrition_source.get("carbohydrates") or ""),
        "fat": clean_recipe_text(nutrition_source.get("fat") or ""),
        "fiber": clean_recipe_text(nutrition_source.get("fiber") or ""),
        "sodium": clean_recipe_text(nutrition_source.get("sodium") or ""),
    }
    extraction_confidence = parse_confidence(parsed.get("extraction_confidence"))
    parsed["extraction_confidence"] = extraction_confidence if extraction_confidence is not None else 0.55

    has_user_description = bool(clean_recipe_text(user_description))
    extraction_mode = "manual_description" if has_user_description else "image_estimate"
    recipe_name = clean_recipe_text(
        parsed.get("recipe_name")
        or parsed.get("recipe_title")
        or parsed.get("display_name")
    )
    parsed["recipe_name"] = recipe_name or "Estimated recipe from photo"
    parsed["recipe_title"] = parsed["recipe_name"]
    parsed["display_name"] = parsed.get("display_name") or parsed["recipe_name"]
    servings_value = parsed.get("servings")
    if isinstance(servings_value, str):
        servings_value = servings_value.strip()
        if servings_value.lower() in {"", "none", "null", "n/a", "na"}:
            servings_value = None
    elif servings_value == "":
        servings_value = None
    parsed["servings"] = servings_value
    parsed["estimated_from_image"] = True
    parsed["source_type"] = (
        "image"
    )
    parsed["extraction_mode"] = extraction_mode
    parsed["ai_inferred"] = True
    estimated_note = (
        FOOD_PHOTO_DESCRIPTION_ESTIMATED_NOTE
        if has_user_description
        else "Estimated from food photo and should be reviewed before shopping."
    )
    confidence_notes = normalize_recipe_text_list(
        parsed.get("confidence_notes")
        or parsed.get("confidence")
        or parsed.get("notes")
    )
    parsed["confidence_notes"] = confidence_notes
    analysis_notes = clean_recipe_text(
        parsed.get("image_analysis_notes")
        or parsed.get("analysis_notes")
        or parsed.get("photo_analysis_notes")
    )
    parsed["image_analysis_notes"] = (
        " ".join(
            part
            for part in [
                analysis_notes,
                " ".join(confidence_notes),
                estimated_note,
            ]
            if part
        )
    ).strip()

    for ingredient in parsed.get("ingredients", []):
        if isinstance(ingredient, dict):
            ingredient["estimated_from_image"] = True
            ingredient["confidence"] = normalize_confidence_level(
                ingredient.get("confidence"),
                default="medium",
            )

    apply_recipe_info_metadata(parsed)

    return parsed, None


def generateRecipeFromImage(uploaded_file_path, user_description="", recipe_url="", filename="", mime_type="", debug=None):
    upload_path = Path(uploaded_file_path)
    resolved_url = (
        str(recipe_url).strip()
        if str(recipe_url).strip()
        else f"uploaded://{upload_path.name}"
    )
    resolved_filename = str(filename or upload_path.name)
    resolved_mime_type = normalize_upload_mime_type(mime_type, resolved_filename, upload_path)

    return infer_food_image_recipe(
        resolved_url,
        upload_path,
        resolved_mime_type,
        resolved_filename,
        user_description=user_description,
        debug=debug,
    )


SUSPICIOUS_INGREDIENT_PHRASES = (
    "potato milk",
    "chicken milk",
    "beef milk",
    "pork milk",
    "onion milk",
    "garlic milk",
    "pepper milk",
)
SUSPICIOUS_INGREDIENT_WARNING_TEMPLATE = (
    "Possible extraction issue: '{ingredient}' may have been incorrectly generated. "
    "Check the source recipe."
)
INGREDIENT_CONFIDENCE_VALUES = {"low", "medium", "high"}


def source_match_text(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def source_contains_exact_phrase(source_text, phrase):
    source = source_match_text(source_text)
    phrase = source_match_text(phrase)

    if not source or not phrase:
        return False

    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", source) is not None


def ingredient_name_variants_for_source_match(name):
    normalized = source_match_text(name)
    if not normalized:
        return []

    variants = {normalized}
    if normalized.endswith("ies") and len(normalized) > 3:
        variants.add(f"{normalized[:-3]}y")
    if normalized.endswith("es") and len(normalized) > 2:
        variants.add(normalized[:-2])
    if normalized.endswith("s") and len(normalized) > 1:
        variants.add(normalized[:-1])
    else:
        variants.add(f"{normalized}s")
    return [variant for variant in variants if variant]


def ingredient_name_present_in_source(name, source_text):
    normalized = source_match_text(name)
    source = source_match_text(source_text)

    if not normalized or not source:
        return False

    alternatives = re.split(r"\s+(?:or|and or|and)\s+", normalized)
    if len(alternatives) > 1:
        meaningful = [part for part in alternatives if part]
        return bool(meaningful) and all(
            ingredient_name_present_in_source(part, source)
            for part in meaningful
        )

    return any(
        source_contains_exact_phrase(source, variant)
        for variant in ingredient_name_variants_for_source_match(normalized)
    )


def _append_ingredient_source_part(parts, value):
    if isinstance(value, str):
        text = clean_recipe_text(value)
        if text:
            parts.append(text)
    elif isinstance(value, dict):
        for nested in value.values():
            _append_ingredient_source_part(parts, nested)
    elif isinstance(value, list):
        for nested in value:
            _append_ingredient_source_part(parts, nested)


def _ingredient_source_value_has_text(value):
    if isinstance(value, str):
        return bool(clean_recipe_text(value))
    if isinstance(value, dict):
        return any(_ingredient_source_value_has_text(nested) for nested in value.values())
    if isinstance(value, list):
        return any(_ingredient_source_value_has_text(nested) for nested in value)
    return bool(clean_recipe_text(value))


def ingredient_validation_source_text(json_data, source_text=""):
    json_data = json_data if isinstance(json_data, dict) else {}
    parts = []
    for value in (
        source_text,
        json_data.get("source_text"),
        json_data.get("page_text"),
        json_data.get("extracted_text"),
        json_data.get("html_text"),
        json_data.get("menu_description"),
        json_data.get("manual_description"),
        json_data.get("user_description"),
        json_data.get("menu_item_name"),
        json_data.get("menu_section"),
        json_data.get("recipe_title"),
        json_data.get("display_name"),
        json_data.get("visible_ingredients"),
    ):
        _append_ingredient_source_part(parts, value)
    return "\n".join(parts)


def ingredient_validation_has_source_body(json_data, source_text=""):
    json_data = json_data if isinstance(json_data, dict) else {}
    for value in (
        source_text,
        json_data.get("source_text"),
        json_data.get("page_text"),
        json_data.get("extracted_text"),
        json_data.get("html_text"),
        json_data.get("menu_description"),
        json_data.get("manual_description"),
        json_data.get("user_description"),
        json_data.get("visible_ingredients"),
    ):
        if _ingredient_source_value_has_text(value):
            return True
    return False


def ingredient_item_source_text(json_data, item, trusted_source_text, has_source_body=False):
    if clean_recipe_text(trusted_source_text) and has_source_body:
        return trusted_source_text

    json_data = json_data if isinstance(json_data, dict) else {}
    if bool(json_data.get("ai_inferred")):
        return trusted_source_text

    return "\n".join(
        part
        for part in (
            trusted_source_text,
            clean_recipe_text(item.get("original_text") or ""),
        )
        if clean_recipe_text(part)
    )


def recipe_is_huancaina_style(json_data):
    json_data = json_data if isinstance(json_data, dict) else {}
    context = " ".join(
        clean_recipe_text(json_data.get(field) or "")
        for field in (
            "recipe_title",
            "display_name",
            "menu_item_name",
            "menu_description",
            "source_name",
        )
    )
    return "huancaina" in source_match_text(context)


def suspicious_ingredient_phrase_for_values(*values):
    for value in values:
        for phrase in SUSPICIOUS_INGREDIENT_PHRASES:
            if source_contains_exact_phrase(value, phrase):
                return phrase
    return ""


def preferred_huancaina_milk_name(source_text):
    if ingredient_name_present_in_source("evaporated milk", source_text):
        return "evaporated milk"
    if ingredient_name_present_in_source("milk", source_text):
        return "milk"
    return "evaporated milk"


def suspicious_ingredient_proposed_names(phrase, json_data, source_text):
    phrase = source_match_text(phrase)

    if phrase == "potato milk" and recipe_is_huancaina_style(json_data):
        primary = preferred_huancaina_milk_name(source_text)
        names = [primary]
        for fallback in ("evaporated milk", "whole milk", "milk"):
            if fallback not in names:
                names.append(fallback)
        return names[:3]

    if phrase.endswith(" milk"):
        return ["milk"]

    return []


def suspicious_ingredient_warning(phrase):
    return SUSPICIOUS_INGREDIENT_WARNING_TEMPLATE.format(ingredient=phrase)


def suspicious_ingredient_review_reason(phrase, json_data):
    phrase = source_match_text(phrase)
    if phrase == "potato milk" and recipe_is_huancaina_style(json_data):
        return (
            "Potato milk is unusual for a Huancaina-style sauce and may be an "
            "extraction or normalization issue."
        )

    return (
        f"{phrase or 'This ingredient'} is an unusual ingredient name and may "
        "have been incorrectly generated."
    )


def suspicious_ingredient_review_option(name, item, reason):
    quantity = clean_recipe_text(item.get("quantity") or "")
    unit = clean_recipe_text(item.get("unit") or "")
    ingredient = normalize_ingredient_for_shopping_list(name)
    original_text = " ".join(part for part in (quantity, unit, ingredient) if part)

    return {
        "ingredient": ingredient,
        "purchasable_item": ingredient,
        "quantity": quantity,
        "unit": unit,
        "original_text": original_text or ingredient,
        "reason": reason,
        "confidence": "medium",
    }


def suspicious_ingredient_food_review(phrase, json_data, item, source_text):
    proposed_names = suspicious_ingredient_proposed_names(phrase, json_data, source_text)
    if recipe_is_huancaina_style(json_data):
        option_reason = "This is a realistic dairy ingredient for Huancaina-style sauce."
    else:
        option_reason = "This is a more common grocery-store ingredient for the same role."

    options = [
        suspicious_ingredient_review_option(name, item, option_reason)
        for name in proposed_names
        if source_match_text(name) != source_match_text(phrase)
    ]

    return {
        "needs_review": True,
        "kind": "suspicious_ingredient",
        "status": "open",
        "reason": suspicious_ingredient_review_reason(phrase, json_data),
        "prompt": "Review possible ingredient correction",
        "original_ingredient": clean_recipe_text(item.get("original_text") or item.get("ingredient") or phrase),
        "suspicious_phrase": source_match_text(phrase),
        "warning": suspicious_ingredient_warning(phrase),
        "confidence": "medium",
        "source": "suspicious_ingredient_validator",
        "options": options,
    }


def clear_suspicious_ingredient_review(item):
    review = item.get("food_review")
    if isinstance(review, dict) and review.get("kind") == "suspicious_ingredient":
        item.pop("food_review", None)


def suspicious_ingredient_review_is_resolved(item):
    review = item.get("food_review") if isinstance(item, dict) else None
    if not isinstance(review, dict):
        return False

    status = clean_recipe_text(review.get("status") or "").lower()
    return (
        review.get("kind") == "suspicious_ingredient"
        and status in {"accepted", "ignored", "reviewed"}
    )


def normalize_ingredient_confidence(value, inferred=False, suspicious=False):
    if suspicious:
        return "low"

    text = clean_recipe_text(value).lower()
    if text in INGREDIENT_CONFIDENCE_VALUES:
        return text

    try:
        score = float(value)
    except (TypeError, ValueError):
        score = None

    if score is not None:
        if score >= 0.8:
            return "high"
        if score >= 0.5:
            return "medium"
        return "low"

    return "medium" if inferred else "high"


def substitution_option_name(value):
    if isinstance(value, dict):
        return clean_recipe_text(
            value.get("ingredient")
            or value.get("name")
            or value.get("substitute")
            or value.get("option")
            or value.get("text")
            or value.get("label")
            or value.get("purchasable_item")
            or value.get("buy_as")
            or ""
        )

    return clean_recipe_text(value)


def split_substitution_option_names(value):
    text = clean_recipe_text(value)
    if not text:
        return []

    parts = [
        clean_recipe_text(part)
        for part in re.split(r"\s+or\s+|/", text, flags=re.IGNORECASE)
        if clean_recipe_text(part)
    ]
    return parts or [text]


SUBSTITUTION_ALTERNATIVE_COMPONENT_FIELDS = (
    "ingredients",
    "components",
    "replacements",
)


def flatten_ingredient_substitution_alternatives(value):
    """Flatten grouped substitution alternatives into the legacy row list."""
    if value in (None, "", []):
        return []

    if isinstance(value, str):
        options = re.split(r"[\r\n;]+", value)
    elif isinstance(value, list):
        options = value
    else:
        options = [value]

    flattened = []
    for alternative_index, option in enumerate(options):
        if not isinstance(option, dict):
            flattened.append(option)
            continue

        components = None
        for field in SUBSTITUTION_ALTERNATIVE_COMPONENT_FIELDS:
            if isinstance(option.get(field), list):
                components = option.get(field)
                break
        if components is None:
            flattened.append(option)
            continue

        alternative_order = option.get("alternative_order")
        if alternative_order in (None, ""):
            alternative_order = alternative_index
        alternative_id = clean_recipe_text(
            option.get("alternative_id")
            or option.get("group_id")
            or option.get("id")
            or option.get("substitution_id")
            or f"alternative-{alternative_index + 1}"
        )
        shared_metadata = {
            key: item_value
            for key, item_value in option.items()
            if key not in SUBSTITUTION_ALTERNATIVE_COMPONENT_FIELDS
        }

        for component_index, component in enumerate(components):
            component_data = component if isinstance(component, dict) else {"ingredient": component}
            component_order = component_data.get("alternative_component_order")
            if component_order in (None, ""):
                component_order = component_index
            flattened_row = {
                **shared_metadata,
                **component_data,
                "alternative_id": alternative_id,
                "alternative_order": alternative_order,
                "alternative_component_order": component_order,
            }
            for identity_field in ("id", "substitution_id"):
                if identity_field not in component_data:
                    flattened_row.pop(identity_field, None)
            flattened.append(flattened_row)

    return flattened


def normalize_substitution_option_row(option, parent_item=None, source_note=""):
    parent_item = parent_item if isinstance(parent_item, dict) else {}
    source_note = clean_recipe_text(source_note)
    raw_option = option if isinstance(option, dict) else {}
    # A recipe-authored bundle is a choice between ingredients. Its components
    # do not become optional guesses just because they appear under substitutions.
    declared = (raw_option.get("option_type") in ("original", "recipe_choice")
                or str(raw_option.get("recipe_authored") or "").strip().lower() in {"1", "true", "yes", "y", "on"})

    def option_bool(field, default=True):
        value = raw_option.get(field)
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}

    name = substitution_option_name(option)
    if not name:
        return []

    names = [name] if isinstance(option, dict) else split_substitution_option_names(name)
    rows = []
    for item_name in names:
        review_text = " ".join(
            clean_recipe_text(part)
            for part in (
                item_name,
                raw_option.get("purchasable_item") or raw_option.get("buy_as"),
                raw_option.get("original_text"),
                source_note,
            )
            if part
        )
        store_section_custom = str(raw_option.get("store_section_custom") or "").strip().lower() in {
            "1", "true", "yes", "y", "on",
        }
        custom_store_section = (
            clean_recipe_text(raw_option.get("store_section") or "")[:60]
            if store_section_custom
            else ""
        )
        if custom_store_section:
            store_section = custom_store_section
        else:
            store_section_custom = False
            store_section = resolve_ingredient_store_section(
                review_text,
                clean_recipe_text(raw_option.get("store_section") or ""),
                default="",
            )
            if store_section not in STORE_SECTION_ORDER:
                store_section = classify_store_section(review_text)
            if store_section not in STORE_SECTION_ORDER:
                store_section = parent_item.get("store_section") or "MISC"

        quantity = clean_recipe_text(raw_option.get("quantity") or "")
        unit = clean_recipe_text(raw_option.get("unit") or "")
        row = {
            "section": clean_recipe_text(raw_option.get("section") or parent_item.get("section") or ""),
            "original_text": clean_recipe_text(raw_option.get("original_text") or source_note or item_name),
            "quantity": quantity,
            "quantity_text": clean_recipe_text(raw_option.get("quantity_text") or ""),
            "recipe_qty": clean_recipe_text(raw_option.get("recipe_qty") or quantity),
            "unit": unit,
            "unit_id": clean_recipe_text(raw_option.get("unit_id") or ""),
            "unit_raw": clean_recipe_text(raw_option.get("unit_raw") or unit),
            "unit_review_required": str(raw_option.get("unit_review_required") or "").strip().lower()
            in {"1", "true", "yes", "y", "on"},
            "unit_review_value": clean_recipe_text(raw_option.get("unit_review_value") or ""),
            "unit_custom": str(raw_option.get("unit_custom") or "").strip().lower()
            in {"1", "true", "yes", "y", "on"},
            "base_quantity": clean_recipe_text(raw_option.get("base_quantity") or quantity),
            "base_unit": clean_recipe_text(raw_option.get("base_unit") or unit),
            "ingredient": item_name,
            "parsed_name": clean_recipe_text(raw_option.get("parsed_name") or item_name),
            "normalized_name": clean_recipe_text(raw_option.get("normalized_name") or normalize_ingredient_for_shopping_list(item_name)),
            "preparation": clean_recipe_text(
                raw_option.get("preparation")
                if "preparation" in raw_option
                else raw_option.get("notes") or raw_option.get("reason") or ""
            ),
            "size": clean_recipe_text(raw_option.get("size") or ""),
            "notes": clean_recipe_text(raw_option.get("notes") or ""),
            "confidence": clean_recipe_text(raw_option.get("confidence") or "medium"),
            "match_status": clean_recipe_text(
                raw_option.get("match_status")
                or raw_option.get("match_quality")
                or raw_option.get("quality")
                or ""
            ),
            "preferred": str(
                raw_option.get("preferred")
                or raw_option.get("is_preferred")
                or ""
            ).strip().lower() in {"1", "true", "yes", "y", "on"},
            "inferred": option_bool("inferred", default=not declared),
            "warning": clean_recipe_text(raw_option.get("warning") or ""),
            "food_review": raw_option.get("food_review") if isinstance(raw_option.get("food_review"), dict) else {},
            "optional": option_bool("optional", default=not declared),
            "store_section": store_section,
            "store_section_custom": store_section_custom,
            "store_section_order": STORE_SECTION_ORDER.get(store_section, STORE_SECTION_ORDER["MISC"]),
            "purchasable_item": clean_recipe_text(raw_option.get("purchasable_item") or raw_option.get("buy_as") or item_name),
            "buy_as": clean_recipe_text(raw_option.get("buy_as") or raw_option.get("purchasable_item") or item_name),
            "purchase_group": clean_recipe_text(raw_option.get("purchase_group") or ""),
            "source_note": clean_recipe_text(raw_option.get("source_note") or source_note),
            "ingredient_image_url": clean_recipe_text(
                raw_option.get("ingredient_image_url") or raw_option.get("image_url") or ""
            ),
            "ingredient_image_generated_at": clean_recipe_text(
                raw_option.get("ingredient_image_generated_at") or raw_option.get("image_generated_at") or ""
            ),
            "ingredient_image_prompt": clean_recipe_text(
                raw_option.get("ingredient_image_prompt") or raw_option.get("image_prompt") or ""
            ),
        }
        alternative_id = clean_recipe_text(raw_option.get("alternative_id") or "")
        if alternative_id:
            row["alternative_id"] = alternative_id
        for field in ("alternative_order", "alternative_component_order"):
            if raw_option.get(field) not in (None, ""):
                row[field] = raw_option.get(field)
        alternative_label = clean_recipe_text(raw_option.get("alternative_label") or "")
        if alternative_label:
            row["alternative_label"] = alternative_label
        option_type = clean_recipe_text(raw_option.get("option_type") or "")
        if option_type in {"original", "recipe_choice", "substitution", "custom"}:
            row["option_type"] = option_type
        row["recipe_authored"] = str(
            raw_option.get("recipe_authored") or ""
        ).strip().lower() in {"1", "true", "yes", "y", "on"}
        row["is_default"] = str(
            raw_option.get("is_default") or ""
        ).strip().lower() in {"1", "true", "yes", "y", "on"}
        normalize_ingredient_unit_fields(row)
        rows.append(row)

    return rows


def normalize_ingredient_substitutions(value, parent_item=None):
    rows = flatten_ingredient_substitution_alternatives(value)

    normalized = []
    seen = set()
    for option in rows:
        for row in normalize_substitution_option_row(option, parent_item=parent_item):
            ingredient_key = normalize_ingredient_key(row.get("ingredient"))
            alternative_id = clean_recipe_text(row.get("alternative_id") or "")
            # Authored bundles may intentionally repeat an ingredient with a
            # separate quantity or preparation. Their component positions are
            # distinct rows; only legacy unpositioned repeats are duplicates.
            key = (
                (
                    "grouped",
                    alternative_id,
                    str(row.get("alternative_component_order", "")),
                    ingredient_key,
                )
                if alternative_id
                else ("legacy", ingredient_key)
            )
            if not ingredient_key or key in seen:
                continue
            normalized.append(row)
            seen.add(key)

    return normalized


def repair_inline_form_choice_ingredient(item, parsed=None):
    """Repair a malformed inline form choice on an imported ingredient row."""
    if not isinstance(item, dict):
        return False

    raw_ingredient = clean_recipe_text(
        item.get("ingredient")
        or item.get("name")
        or item.get("parsed_name")
        or ""
    )
    if not inline_form_choice_ingredient_needs_repair(raw_ingredient):
        return False

    parsed = parsed if isinstance(parsed, dict) else parse_structured_ingredient_line(
        item.get("original_text") or ""
    )
    if not parsed.get("ingredient") or not parsed.get("substitutions"):
        return False

    item["ingredient"] = parsed["ingredient"]
    item["parsed_name"] = parsed["ingredient"]
    item["normalized_name"] = parsed["ingredient"]
    item["preparation"] = parsed["preparation"]
    for shopping_field in (
        "purchasable_item",
        "buy_as",
        "purchase_group",
    ):
        item[shopping_field] = parsed["ingredient"]

    existing_substitutions = (
        item.get("substitutions")
        or item.get("substitution_options")
        or item.get("alternatives")
        or []
    )
    existing_substitutions = flatten_ingredient_substitution_alternatives(
        existing_substitutions
    )
    existing_substitution_keys = {
        (
            normalize_ingredient_key(
                substitution_option_name(option)
            ),
            normalize_ingredient_key(
                option.get("preparation") if isinstance(option, dict) else ""
            ),
        )
        for option in existing_substitutions
    }
    item["substitutions"] = [
        *existing_substitutions,
        *[
            option
            for option in parsed["substitutions"]
            if (
                normalize_ingredient_key(
                    substitution_option_name(option)
                ),
                normalize_ingredient_key(option.get("preparation")),
            )
            not in existing_substitution_keys
        ],
    ]
    return True


def substitution_note_sections(recipe_notes):
    sections = normalize_recipe_note_sections(recipe_notes)
    rows = []
    for section in sections:
        heading_key = recipe_note_heading_key(section.get("heading"))
        if "substitution" not in heading_key and "variation" not in heading_key:
            continue
        rows.extend(
            clean_recipe_text(item)
            for item in (section.get("items") or [])
            if clean_recipe_text(item)
        )
    return rows


def clean_substitution_note_candidate(value):
    text = clean_recipe_text(value).strip(" .;")
    text = re.split(r"\s+(?:for|to|when|if|unless|because|as)\b", text, maxsplit=1, flags=re.IGNORECASE)[0]
    text = re.sub(r"^(?:a|an|the)\s+", "", text.strip(), flags=re.IGNORECASE)
    return clean_recipe_text(text).strip(" .;")


def substitution_note_candidates(note_text):
    text = clean_recipe_text(note_text)
    if not text:
        return []

    candidates = []
    prefix_match = re.match(r"^([A-Za-z][A-Za-z0-9 &'()/]+?)\s*[-:]\s*(.+)$", text)
    prefix_source = ""
    body = text
    if prefix_match:
        maybe_source = clean_substitution_note_candidate(prefix_match.group(1))
        maybe_body = clean_recipe_text(prefix_match.group(2))
        if re.match(r"^(use|replace|swap|substitute)\b", maybe_body, flags=re.IGNORECASE):
            prefix_source = maybe_source
            body = maybe_body

    replace_match = re.search(r"\breplace\s+(.+?)\s+with\s+(.+?)(?:[.;]|$)", body, flags=re.IGNORECASE)
    if replace_match:
        candidates.append({
            "source": clean_substitution_note_candidate(replace_match.group(1)),
            "replacement": clean_substitution_note_candidate(replace_match.group(2)),
            "note": text,
        })

    use_instead_match = re.search(
        r"\buse\s+(.+?)\s+(?:instead of|in place of)\s+(.+?)(?:[.;]|$)",
        body,
        flags=re.IGNORECASE,
    )
    if use_instead_match:
        candidates.append({
            "source": clean_substitution_note_candidate(use_instead_match.group(2)),
            "replacement": clean_substitution_note_candidate(use_instead_match.group(1)),
            "note": text,
        })

    swap_match = re.search(r"\bswap\s+(.+?)\s+for\s+(.+?)(?:[.;]|$)", body, flags=re.IGNORECASE)
    if swap_match:
        candidates.append({
            "source": clean_substitution_note_candidate(swap_match.group(1)),
            "replacement": clean_substitution_note_candidate(swap_match.group(2)),
            "note": text,
        })

    use_match = re.search(r"\buse\s+(.+?)(?:\s+instead\b|\s+for\b|[.;]|$)", body, flags=re.IGNORECASE)
    if use_match:
        candidates.append({
            "source": prefix_source,
            "replacement": clean_substitution_note_candidate(use_match.group(1)),
            "note": text,
        })

    return [
        candidate
        for candidate in candidates
        if candidate.get("replacement")
    ]


def ingredient_key_roots(value):
    roots = set()
    for word in normalize_ingredient_key(value).split():
        if not word:
            continue
        roots.add(word)
        if word.endswith("ies") and len(word) > 4:
            roots.add(f"{word[:-3]}y")
        if word.endswith("es") and len(word) > 4:
            roots.add(word[:-2])
        if word.endswith("s") and len(word) > 3:
            roots.add(word[:-1])
    return roots


def ingredient_substitution_match_score(item, source="", replacement=""):
    if not isinstance(item, dict):
        return 0

    source_key = normalize_ingredient_key(source)
    replacement_roots = ingredient_key_roots(replacement)
    best = 0
    for value in (
        item.get("ingredient"),
        item.get("purchasable_item"),
        item.get("buy_as"),
        item.get("parsed_name"),
        item.get("normalized_name"),
        item.get("original_text"),
    ):
        item_key = normalize_ingredient_key(value)
        if not item_key:
            continue
        if source_key:
            if source_key == item_key:
                best = max(best, 100)
            elif source_key in item_key or item_key in source_key:
                best = max(best, 80)
        elif replacement_roots and ingredient_key_roots(item_key) & replacement_roots:
            best = max(best, 55)

    return best


def apply_recipe_note_substitutions_to_ingredients(ingredients, recipe_notes):
    if not isinstance(ingredients, list):
        return ingredients

    for note in substitution_note_sections(recipe_notes):
        for candidate in substitution_note_candidates(note):
            replacement = candidate.get("replacement")
            if not replacement:
                continue

            match = max(
                (
                    (ingredient_substitution_match_score(item, candidate.get("source"), replacement), item)
                    for item in ingredients
                    if isinstance(item, dict)
                ),
                default=(0, None),
                key=lambda pair: pair[0],
            )
            if not match[1] or match[0] < 50:
                continue

            item = match[1]
            existing = normalize_ingredient_substitutions(item.get("substitutions"), parent_item=item)
            existing_keys = {
                normalize_ingredient_key(option.get("ingredient"))
                for option in existing
                if isinstance(option, dict)
            }
            for option in normalize_ingredient_substitutions(
                [{
                    "ingredient": replacement,
                    "purchasable_item": replacement,
                    "original_text": note,
                    "source_note": note,
                    "optional": True,
                    "inferred": True,
                }],
                parent_item=item,
            ):
                key = normalize_ingredient_key(option.get("ingredient"))
                if key and key not in existing_keys:
                    existing.append(option)
                    existing_keys.add(key)
            item["substitutions"] = existing

    return ingredients


def normalize_extracted_ingredient_fields(json_data, source_text="", *, preserve_blank_units=False):
    json_data = json_data if isinstance(json_data, dict) else {}
    normalize_recipe_fraction_fields(json_data)
    trusted_source_text = ingredient_validation_source_text(json_data, source_text)
    has_source_body = ingredient_validation_has_source_body(json_data, source_text)

    for item in json_data.get("ingredients", []):
        if not isinstance(item, dict):
            continue

        original_text = clean_recipe_text(item.get("original_text") or "")
        raw_ingredient = clean_recipe_text(
            item.get("ingredient")
            or item.get("name")
            or item.get("parsed_name")
            or ""
        )
        parsed = {
            "quantity": None,
            "unit": None,
            "ingredient": "",
            "preparation": "",
            "substitutions": [],
        }

        if not original_text:
            if item.get("base_quantity") in (None, "") and item.get("quantity") not in (None, ""):
                item["base_quantity"] = item.get("quantity")

            if item.get("base_unit") in (None, "") and item.get("unit") not in (None, ""):
                item["base_unit"] = item.get("unit")
        else:
            parsed = parse_structured_ingredient_line(original_text)

            if parsed["quantity"] and not item.get("quantity"):
                item["quantity"] = parsed["quantity"]

            # An editor can deliberately clear a unit while retaining the
            # original imported line for provenance.
            if parsed["unit"] and not (preserve_blank_units and "unit" in item and not item["unit"]):
                if not item.get("unit"):
                    item["unit"] = parsed["unit"]
                if not item.get("unit_raw"):
                    item["unit_raw"] = parsed["unit"]

            if parsed["preparation"] and not item.get("preparation"):
                item["preparation"] = parsed["preparation"]

            if parsed["ingredient"]:
                current_ingredient = normalize_ingredient_for_shopping_list(
                    item.get("ingredient") or original_text
                )

                if not current_ingredient or current_ingredient == normalize_ingredient_for_shopping_list(original_text):
                    item["ingredient"] = parsed["ingredient"]

            repair_inline_form_choice_ingredient(item, parsed=parsed)

        # Deterministic normalization is the final authority after source/AI
        # parsing. It never recalculates quantities or invents a missing unit.
        normalize_ingredient_unit_fields(item)

        parsed_name = clean_recipe_text(
            item.get("parsed_name")
            or item.get("ingredient")
            or parsed["ingredient"]
            or raw_ingredient
            or original_text
        )
        if parsed_name:
            item["parsed_name"] = parsed_name

        normalized_name = normalize_ingredient_for_shopping_list(
            item.get("ingredient") or parsed_name or original_text
        )
        suspicious_phrase = suspicious_ingredient_phrase_for_values(
            raw_ingredient,
            item.get("ingredient"),
            item.get("normalized_name"),
            item.get("purchasable_item"),
            item.get("buy_as"),
            parsed_name,
            original_text,
        )
        exact_suspicious_source = (
            bool(suspicious_phrase)
            and has_source_body
            and source_contains_exact_phrase(trusted_source_text, suspicious_phrase)
        )
        suspicious_review_resolved = suspicious_ingredient_review_is_resolved(item)
        is_suspicious = bool(
            suspicious_phrase
            and not exact_suspicious_source
            and not suspicious_review_resolved
        )

        if is_suspicious:
            item["warning"] = suspicious_ingredient_warning(suspicious_phrase)
            item["food_review"] = suspicious_ingredient_food_review(
                suspicious_phrase,
                json_data,
                item,
                trusted_source_text,
            )
        elif suspicious_review_resolved:
            item["warning"] = ""
        elif clean_recipe_text(item.get("warning") or "").startswith("Possible extraction issue:"):
            item["warning"] = ""
            clear_suspicious_ingredient_review(item)
        else:
            item["warning"] = clean_recipe_text(item.get("warning") or "")
            if exact_suspicious_source:
                clear_suspicious_ingredient_review(item)

        if normalized_name:
            item["normalized_name"] = normalized_name
            item["ingredient"] = item.get("ingredient") or normalized_name

        source_for_item = ingredient_item_source_text(
            json_data,
            item,
            trusted_source_text,
            has_source_body=has_source_body,
        )
        if suspicious_phrase:
            source_confirmed = bool(exact_suspicious_source)
        else:
            source_confirmed = ingredient_name_present_in_source(
                item.get("normalized_name") or item.get("ingredient") or parsed_name,
                source_for_item,
            )
        item["inferred"] = not source_confirmed
        item["confidence"] = normalize_ingredient_confidence(
            item.get("confidence"),
            inferred=item["inferred"],
            suspicious=is_suspicious,
        )

        if item.get("base_quantity") in (None, "") and item.get("quantity") not in (None, ""):
            item["base_quantity"] = item.get("quantity")

        if item.get("base_unit") in (None, "") and item.get("unit") not in (None, ""):
            item["base_unit"] = item.get("unit")

        apply_purchase_mapping_to_ingredient(item)
        item["substitutions"] = normalize_ingredient_substitutions(
            item.get("substitutions")
            or item.get("substitution_options")
            or item.get("alternatives"),
            parent_item=item,
        )
        store_section_text = " ".join(
            clean_recipe_text(part)
            for part in (
                item.get("ingredient"),
                item.get("parsed_name"),
                item.get("normalized_name"),
                item.get("purchasable_item") or item.get("buy_as"),
                original_text,
            )
            if part
        )
        store_section_custom = str(item.get("store_section_custom") or "").strip().lower() in {
            "1", "true", "yes", "y", "on",
        }
        custom_store_section = (
            clean_recipe_text(item.get("store_section") or "")[:60]
            if store_section_custom
            else ""
        )
        if custom_store_section:
            store_section = custom_store_section
        else:
            store_section_custom = False
            store_section = resolve_ingredient_store_section(
                store_section_text,
                item.get("store_section") or item.get("section"),
            )
        item["store_section"] = store_section
        item["store_section_custom"] = store_section_custom
        item["store_section_order"] = STORE_SECTION_ORDER.get(store_section, STORE_SECTION_ORDER["MISC"])

    apply_recipe_note_substitutions_to_ingredients(
        json_data.get("ingredients", []),
        json_data.get("recipe_notes")
        or json_data.get("recipe_note_sections")
        or json_data.get("source_notes")
        or [],
    )
    if not preserve_blank_units:
        from .ingredient_count_service import normalize_import_counts
        from .ingredient_role import normalize_import_types
        normalize_import_types(json_data)
        normalize_import_counts(json_data)


def normalize_extracted_recipe_identity(json_data):
    if not isinstance(json_data, dict):
        return

    display_name = clean_recipe_text(json_data.get("display_name") or "")
    recipe_title = clean_recipe_text(json_data.get("recipe_title") or "")

    if display_name and not recipe_title:
        json_data["recipe_title"] = display_name

    if recipe_title and not display_name:
        json_data["display_name"] = recipe_title


def normalize_extracted_equipment_fields(json_data, *, infer_missing=True):
    instructions = json_data.get("instructions", [])

    if not isinstance(instructions, list):
        return

    existing_equipment = json_data.get("equipment", [])

    if infer_missing and not existing_equipment:
        json_data["equipment"] = infer_equipment_from_instructions(instructions)

    add_equipment_used_to_instructions(instructions, json_data.get("equipment", []))
    # Structured equipment output is dark-launched.  The default path remains
    # the legacy flat list until the migration preview has been approved.
    from PushShoppingList.services.recipe_equipment_requirement_service import (
        add_structured_equipment_preview,
    )
    add_structured_equipment_preview(json_data)


def extract_ingredients_from_result(json_data):
    ingredients = []
    seen = set()

    for item in json_data.get("ingredients", []):
        if not isinstance(item, dict):
            continue

        value = normalize_ingredient_for_shopping_list(
            item.get("ingredient") or item.get("original_text")
        )

        key = normalize_ingredient_key(value)

        if value and key not in seen:
            ingredients.append(str(value).strip())
            seen.add(key)

    return ingredients


def structured_recipe_data_is_usable(json_data):
    if not isinstance(json_data, dict):
        return False

    return bool(json_data.get("ingredients")) and bool(json_data.get("instructions"))


def save_extracted_recipe_json(recipe_url, json_data, source_text=""):
    json_data["source_url"] = json_data.get("source_url") or recipe_url
    normalize_extracted_recipe_identity(json_data)
    normalize_extracted_ingredient_fields(json_data, source_text=source_text)
    normalize_extracted_equipment_fields(json_data)
    apply_recipe_info_metadata(json_data)
    apply_recipe_scaling_metadata(json_data)
    apply_recipe_cover_image_metadata(json_data, recipe_url=recipe_url)
    apply_recipe_note_metadata(json_data)
    apply_recipe_owner_metadata(json_data)

    if recipe_has_shared_menu_source_pdf(json_data):
        apply_menu_source_pdf_metadata(json_data, json_data)
    elif recipe_is_menu_item_import(json_data):
        clear_source_pdf_metadata(json_data)
        json_data.setdefault("menu_source_pdf_status", "not_attached")
    else:
        upload_result = maybe_upload_recipe_archive_pdf_to_cloudflare(recipe_url)
        attach_cloudflare_pdf_metadata(
            recipe_url,
            json_data,
            upload_result,
            recipe_archive_pdf_path(recipe_url),
        )

    json_path = persist_recipe_output_document(
        recipe_url,
        json_data,
    )
    return json_path


def normalized_menu_import_failure(recipe_url, recipe_name="", stage="", error=""):
    stage = clean_recipe_text(stage or "Import")
    error = clean_recipe_text(error or "This item failed during import.")
    return {
        "recipe_url": str(recipe_url or "").strip(),
        "recipe_name": clean_recipe_text(recipe_name or ""),
        "stage": stage,
        "error": error,
        "failed_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }


def apply_menu_import_failure_metadata(json_data, recipe_url, recipe_name="", stage="", error=""):
    json_data = json_data if isinstance(json_data, dict) else {}
    failure = normalized_menu_import_failure(recipe_url, recipe_name, stage, error)
    failure_stage = str(failure.get("stage") or "").strip().lower()
    existing_failures = json_data.get("menu_import_failures")
    if not isinstance(existing_failures, list):
        existing_failures = []
    failures = [
        item
        for item in existing_failures
        if isinstance(item, dict) and str(item.get("stage") or "").strip().lower() != failure_stage
    ]
    failures.append(failure)
    json_data["menu_import_failed"] = True
    json_data["menu_import_failures"] = failures
    json_data["menu_import_failure_stage"] = failure.get("stage", "")
    json_data["menu_import_failure_error"] = failure.get("error", "")
    json_data["menu_import_failure_at"] = failure.get("failed_at", "")
    return json_data


def clear_menu_import_failure_metadata(json_data):
    json_data = json_data if isinstance(json_data, dict) else {}
    json_data["menu_import_failed"] = False
    json_data["menu_import_failures"] = []
    json_data["menu_import_failure_stage"] = ""
    json_data["menu_import_failure_error"] = ""
    json_data["menu_import_failure_at"] = ""
    return json_data


def mark_menu_recipe_import_failure(recipe_url, recipe_name="", stage="", error=""):
    recipe_url = str(recipe_url or "").strip()
    if not recipe_url:
        return {"ok": False, "error": "Recipe URL is required."}

    json_path = recipe_output_json_path(recipe_url)
    try:
        json_data = json.loads(json_path.read_text(encoding="utf-8")) if json_path.exists() else {}
    except Exception:
        json_data = {}
    json_data["source_url"] = json_data.get("source_url") or recipe_url
    json_data.setdefault("recipe_title", clean_recipe_text(recipe_name or recipe_url))
    json_data.setdefault("display_name", clean_recipe_text(recipe_name or json_data.get("recipe_title") or recipe_url))
    json_data.setdefault("source_type", "menu_item_stub")
    json_data.setdefault("recipe_status", "stub")
    json_data.setdefault("needs_ai_recipe", True)
    apply_menu_import_failure_metadata(json_data, recipe_url, recipe_name, stage, error)
    save_extracted_recipe_json(recipe_url, json_data)
    return {"ok": True, "recipe_url": recipe_url}


@adaptive.track_extraction
def extract_menu_recipes_from_upload(file_storage):
    filename = Path(file_storage.filename or "uploaded-menu").name
    safe_name = f"{uuid.uuid4().hex}_{safe_filename(filename)}"
    upload_path = UPLOAD_FOLDER / safe_name
    file_storage.save(upload_path)

    recipe_url = f"uploaded-menu://{safe_name}"
    mime_type = (
        file_storage.mimetype
        or mimetypes.guess_type(str(upload_path))[0]
        or "application/octet-stream"
    )
    mime_type = normalize_upload_mime_type(mime_type, filename, upload_path)
    upload_suffix = upload_file_suffix(filename, upload_path)
    import_source_type = upload_import_source_type(mime_type, filename, upload_path)
    extracted_text = ""
    response_text = ""
    debug_payload = {
        "action": "menu-upload-extraction",
        "source_type": import_source_type,
        "filename": filename,
        "mime_type": mime_type,
        "model": resolve_menu_model(),
        "model_source": resolve_menu_model_source(),
    }

    try:
        if import_source_type == "image":
            vision_debug = build_vision_debug(uploaded_file_path=str(upload_path), filename=filename, mime_type=mime_type)
            vision_debug["action"] = "menu-image-extraction"
            vision_result = call_openai_vision_image(
                str(upload_path),
                build_menu_extraction_prompt(filename),
                "menu-image-extraction",
                preferred_model=resolve_menu_model(),
                debug=vision_debug,
            )
            debug_payload.update(vision_debug)
            if not vision_result.ok:
                return build_upload_failure_result(
                    build_normalized_import_object(
                        import_source_type,
                        source_name=filename,
                        source_url=recipe_url,
                        uploaded_file_path=str(upload_path),
                    ),
                    vision_result.error_message or "Unable to extract menu items from this image.",
                    failed_step="extract",
                    extraction_method="menu_extract",
                    action="menu-image-extraction",
                    error_code=vision_result.error_code or "OPENAI_REQUEST_FAILED",
                    technical_message=vision_result.technical_message or vision_result.error_message,
                    model_used=vision_result.model_used,
                    debug=debug_payload,
                )
            response_text = vision_result.text
            debug_payload["model"] = vision_result.model_used
            debug_payload["model_source"] = vision_result.model_source
        elif upload_is_word_document(mime_type, filename, upload_path):
            if upload_suffix == ".docx":
                try:
                    extracted_text = extract_text_from_generic_document(upload_path, filename)
                except Exception as exc:
                    extracted_text = ""
                    print(
                        "[recipe_import] action=menu_upload_word_text_failed "
                        f"file={filename!r} error={exc}"
                    )

            converted_pdf_path, extracted_text = convert_word_upload_to_pdf(
                recipe_url,
                upload_path,
                filename,
                page_text=extracted_text,
            )
            if extracted_text.strip():
                response_text = send_menu_extraction_prompt_to_openai(
                    build_menu_extraction_prompt(filename, extracted_text),
                    action_name="menu-document-text-extraction",
                )
            else:
                response_text = send_menu_file_prompt_to_openai(
                    build_menu_extraction_prompt(filename),
                    converted_pdf_path,
                    "application/pdf",
                    f"{Path(filename).stem or 'uploaded-menu'}.pdf",
                )
        elif import_source_type == "pdf":
            try:
                extracted_text = extract_text_from_pdf(upload_path)
            except Exception as exc:
                extracted_text = ""
                print(
                    "[recipe_import] action=menu_upload_pdf_text_failed "
                    f"file={filename!r} error={exc}"
                )
            if extracted_text.strip():
                response_text = send_menu_extraction_prompt_to_openai(
                    build_menu_extraction_prompt(filename, extracted_text),
                    action_name="menu-document-text-extraction",
                )
            elif upload_can_use_openai_file_input(mime_type, filename, upload_path):
                response_text = send_menu_file_prompt_to_openai(
                    build_menu_extraction_prompt(filename),
                    upload_path,
                    mime_type,
                    filename,
                )
            else:
                return build_upload_failure_result(
                    build_normalized_import_object(
                        import_source_type,
                        source_name=filename,
                        source_url=recipe_url,
                        uploaded_file_path=str(upload_path),
                    ),
                    NO_READABLE_UPLOAD_TEXT_ERROR,
                    failed_step="read",
                    extraction_method="menu_extract",
                    action="menu-upload-extraction",
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=NO_READABLE_UPLOAD_TEXT_ERROR,
                    debug=debug_payload,
                )
        else:
            extracted_text = extract_text_from_generic_document(upload_path, filename)
            if not extracted_text.strip():
                return build_upload_failure_result(
                    build_normalized_import_object(
                        import_source_type,
                        source_name=filename,
                        source_url=recipe_url,
                        uploaded_file_path=str(upload_path),
                    ),
                    NO_READABLE_UPLOAD_TEXT_ERROR,
                    failed_step="read",
                    extraction_method="menu_extract",
                    action="menu-upload-extraction",
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=NO_READABLE_UPLOAD_TEXT_ERROR,
                    debug=debug_payload,
                )
            response_text = send_menu_extraction_prompt_to_openai(
                build_menu_extraction_prompt(filename, extracted_text),
                action_name="menu-document-text-extraction",
            )

        raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_MENU_API_RESPONSE.txt"
        raw_api_path.write_text(response_text, encoding="utf-8")
        result = build_menu_extract_result(
            recipe_url,
            response_text,
            source_name=filename,
            source_type=f"menu_{import_source_type}",
            uploaded_file_path=str(upload_path),
            extracted_text=extracted_text,
            model_used=str(adaptive.accepted_model() or debug_payload.get("model") or resolve_menu_model()),
            model_source="Smart Adaptive" if adaptive.accepted_model() else str(debug_payload.get("model_source") or resolve_menu_model_source()),
            debug=debug_payload,
        )
        result["source_type_label"] = upload_source_type_label(import_source_type)
        result["source_name"] = filename
        result["uploaded_file_path"] = str(upload_path)
        result["extraction_method"] = "menu_extract"
        result["extraction_mode"] = "menu_extract"
        result["extraction_mode_label"] = "Menu Extract"
        return result
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_MENU_UPLOAD_ERROR.txt"
        raw_error_path.write_text(str(exc), encoding="utf-8")
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, error_param = get_openai_error_code_and_param(exc)
        print(
            "[recipe_import] action=menu_upload_extract_exception "
            f"source_type={import_source_type} model={resolve_menu_model()} "
            f"file={filename!r} error={exc}"
        )
        return build_upload_failure_result(
            build_normalized_import_object(
                import_source_type,
                source_name=filename,
                source_url=recipe_url,
                uploaded_file_path=str(upload_path),
                extracted_text=extracted_text,
            ),
            error_message or f"Menu upload extraction failed: {exc}",
            failed_step="extract",
            extraction_method="menu_extract",
            action="menu-upload-extraction",
            error_code=error_code,
            technical_message=str(exc),
            debug={
                **debug_payload,
                "openai_error_code": openai_error_code,
                "openai_error_param": error_param,
                "exception_type": type(exc).__name__,
                "exception_message": str(exc),
            },
        )


@adaptive.track_extraction
def extract_recipe_from_upload(file_storage, manual_description="", upload_mode="auto"):
    filename = Path(file_storage.filename or "uploaded-recipe").name
    safe_name = f"{uuid.uuid4().hex}_{safe_filename(filename)}"
    upload_path = UPLOAD_FOLDER / safe_name
    file_storage.save(upload_path)
    manual_description = clean_recipe_text(manual_description)
    requested_upload_mode = str(upload_mode or "auto").strip().lower()
    if requested_upload_mode not in {
        "auto",
        "read",
        "read_text",
        "vision",
        "manual",
        "manual_description",
        "retry",
    }:
        requested_upload_mode = "auto"
    if requested_upload_mode in {"read", "retry"}:
        requested_upload_mode = "read_text"
    if requested_upload_mode == "manual":
        requested_upload_mode = "manual_description"
    requested_upload_action = {
        "vision": "generate_recipe_from_image",
        "manual_description": "describe_recipe",
    }.get(requested_upload_mode, "read_text")

    recipe_url = f"uploaded://{safe_name}"
    mime_type = (
        file_storage.mimetype
        or mimetypes.guess_type(str(upload_path))[0]
        or "application/octet-stream"
    )
    mime_type = normalize_upload_mime_type(mime_type, filename, upload_path)
    upload_suffix = upload_file_suffix(filename, upload_path)
    import_source_type = upload_import_source_type(mime_type, filename, upload_path)
    import_object = build_normalized_import_object(
        import_source_type,
        source_name=filename,
        source_url=recipe_url,
        uploaded_file_path=str(upload_path),
    )
    page_text = ""
    extraction_method = "upload"
    response_text = ""
    json_data = None

    try:
        upload_path_for_review = upload_path
        mime_type_for_review = mime_type
        filename_for_review = filename

        if import_source_type == "image" and requested_upload_mode == "vision":
            print(
                "[recipe_import] action=upload_food_photo_image_estimate_start "
                f"source_type={import_source_type} file={filename!r} mode=image_estimate"
            )
            vision_debug = build_vision_debug(uploaded_file_path=str(upload_path), filename=filename)
            vision_debug["action"] = requested_upload_action
            inferred_json, inference_error = generateRecipeFromImage(
                upload_path,
                user_description="",
                recipe_url=recipe_url,
                filename=filename,
                mime_type=mime_type,
                debug=vision_debug,
            )

            if inference_error:
                print(
                    "[recipe_import] action=upload_food_photo_image_estimate_failed "
                    f"source_type={import_source_type} file={filename!r} mode=image_estimate "
                    f"error={inference_error}"
                )
                failure_message = (
                    str(inference_error or "").strip()
                    or "Unable to estimate this food photo."
                )
                technical_message = (
                    str(vision_debug.get("technical_message") or vision_debug.get("exception_message") or vision_debug.get("error_message") or "")
                    or failure_message
                )
                return build_upload_failure_result(
                    import_object,
                    failure_message,
                    failed_step="extract",
                    extraction_method="image_estimate",
                    action=requested_upload_action,
                    error_code=str(vision_debug.get("error_code") or "OPENAI_REQUEST_FAILED"),
                    technical_message=technical_message,
                    debug=vision_debug,
                )

            extraction_method = "image_estimate"
            json_data = inferred_json
            import_object["recipe_json"] = json_data
        elif import_source_type == "image" and requested_upload_mode == "manual_description":
            if not manual_description:
                return build_upload_failure_result(
                    import_object,
                    "Please add a description before generating from photo content.",
                    failed_step="manual_description",
                    extraction_method="manual_description",
                    action=requested_upload_action,
                )

            print(
                "[recipe_import] action=upload_food_photo_image_estimate_start "
                f"source_type={import_source_type} file={filename!r} mode=manual_description"
            )
            vision_debug = build_vision_debug(uploaded_file_path=str(upload_path), filename=filename)
            vision_debug["action"] = requested_upload_action
            inferred_json, inference_error = generateRecipeFromImage(
                upload_path,
                user_description=manual_description,
                recipe_url=recipe_url,
                filename=filename,
                mime_type=mime_type,
                debug=vision_debug,
            )

            if inference_error:
                print(
                    "[recipe_import] action=upload_food_photo_image_estimate_failed "
                    f"source_type={import_source_type} file={filename!r} mode=manual_description "
                    f"error={inference_error}"
                )
                failure_message = (
                    str(inference_error or "").strip()
                    or "Unable to estimate this food photo from the description."
                )
                technical_message = (
                    str(vision_debug.get("technical_message") or vision_debug.get("exception_message") or vision_debug.get("error_message") or "")
                    or failure_message
                )
                return build_upload_failure_result(
                    import_object,
                    failure_message,
                    failed_step="manual_description",
                    extraction_method="manual_description",
                    action=requested_upload_action,
                    error_code=str(vision_debug.get("error_code") or "OPENAI_REQUEST_FAILED"),
                    technical_message=technical_message,
                    debug=vision_debug,
                )

            extraction_method = "manual_description"
            json_data = inferred_json
            import_object["manual_description"] = manual_description
            import_object["recipe_json"] = json_data
        elif import_source_type == "image":
            try:
                page_text, detected_food_photo, contains_written_recipe, read_error = read_upload_image_text(
                    recipe_url,
                    upload_path,
                    mime_type,
                    filename,
                )
            except Exception as exc:
                error_code, error_message = classify_vision_ai_exception(exc)
                openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
                raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_IMAGE_READ_ERROR.txt"
                raw_error_path.write_text(str(exc), encoding="utf-8")
                print(
                    "[recipe_import] action=image_read_exception "
                    f"model={resolve_vision_model()} "
                    f"exception_type={type(exc).__name__} "
                    f"openai_error_code={openai_error_code or 'n/a'} "
                    f"openai_error_param={openai_error_param or 'n/a'} "
                    f"final_error_code={error_code}"
                )
                return build_upload_failure_result(
                    import_object,
                    error_message,
                    failed_step="read",
                    extraction_method="ocr_text",
                    action=requested_upload_action,
                    error_code=error_code,
                    technical_message=str(exc),
                    debug={
                        "error_code": error_code,
                        "model": resolve_vision_model(),
                        "action": requested_upload_action,
                        "openai_error_code": openai_error_code,
                        "openai_error_param": openai_error_param,
                        "exception_type": type(exc).__name__,
                        "exception_message": str(exc),
                    },
                )
            import_object["extracted_text"] = page_text
            import_object["detected_food_photo"] = detected_food_photo
            import_object["contains_written_recipe"] = bool(contains_written_recipe)

            extraction_method = "ocr_text"

            if not page_text.strip() or not contains_written_recipe:
                no_text_message = "No visible recipe text found."
                debug_payload = build_vision_debug(uploaded_file_path=str(upload_path), filename=filename, mime_type=mime_type)
                debug_payload.update({
                    "action": requested_upload_action,
                    "image_uploaded": True,
                    "vision_request_sent": True,
                    "vision_response_received": True,
                    "json_parse_success": True,
                    "recipe_creation_success": False,
                    "error_code": "NO_VISIBLE_RECIPE_TEXT",
                    "error_message": no_text_message,
                    "technical_message": NO_READABLE_UPLOAD_TEXT_ERROR,
                    "model": resolve_vision_model(),
                    "model_source": resolve_vision_model_source(),
                })
                return {
                    "success": True,
                    "ok": True,
                    "read_text_only": True,
                    "no_visible_recipe_text": True,
                    "error": "",
                    "error_code": "NO_VISIBLE_RECIPE_TEXT",
                    "error_message": no_text_message,
                    "technical_message": NO_READABLE_UPLOAD_TEXT_ERROR,
                    "failed_step": "",
                    "ingredients": [],
                    "import_source": import_object,
                    "source_type": import_source_type,
                    "source_type_label": upload_source_type_label(import_source_type),
                    "source_name": filename,
                    "source_url": recipe_url,
                    "uploaded_file_path": str(upload_path),
                    "extracted_text": page_text,
                    "detected_food_photo": bool(detected_food_photo),
                    "contains_written_recipe": bool(contains_written_recipe),
                    "extraction_method": extraction_method,
                    "extraction_mode": extraction_method,
                    "extraction_mode_label": "OCR",
                    "model_used": resolve_vision_model(),
                    "model": resolve_vision_model(),
                    "model_source": resolve_vision_model_source(),
                    "action": requested_upload_action,
                    "debug": debug_payload,
                    "available_actions": [
                        "read_text",
                        "describe_recipe",
                        "generate_recipe_from_image",
                    ],
                }

            prompt_text = build_prompt(
                recipe_url,
                page_text[:MAX_PAGE_TEXT_CHARS],
                "This text was read from an uploaded image. Extract only the written recipe content.",
            )
            response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)
        elif upload_is_word_document(mime_type, filename, upload_path):
            if upload_suffix == ".docx":
                try:
                    page_text = extract_text_from_generic_document(upload_path, filename)
                except Exception as exc:
                    page_text = ""
                    print(
                        "[recipe_import] action=upload_word_text_failed "
                        f"file={filename!r} error={exc}"
                    )

            converted_pdf_path, page_text = convert_word_upload_to_pdf(
                recipe_url,
                upload_path,
                filename,
                page_text=page_text,
            )
            extraction_filename = f"{Path(filename).stem or 'uploaded-recipe'}.pdf"
            upload_path_for_review = converted_pdf_path
            mime_type_for_review = "application/pdf"
            filename_for_review = extraction_filename
            extraction_method = "document_text"

            if page_text.strip():
                prompt_text = build_prompt(recipe_url, page_text[:MAX_PAGE_TEXT_CHARS])
                response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)
            else:
                prompt_text = build_upload_prompt(recipe_url, extraction_filename)
                response_text = adaptive.recipe_call(
                    send_file_prompt_to_openai,
                    prompt_text,
                    converted_pdf_path,
                    "application/pdf",
                    extraction_filename,
                )
            import_object["extracted_text"] = page_text
        elif import_source_type == "text":
            page_text = upload_path.read_text(encoding="utf-8", errors="ignore")
            import_object["extracted_text"] = page_text

            if not page_text.strip():
                return build_upload_failure_result(
                    import_object,
                    NO_READABLE_UPLOAD_TEXT_ERROR,
                    failed_step="read",
                    extraction_method="document_text",
                    action=requested_upload_action,
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=NO_READABLE_UPLOAD_TEXT_ERROR,
                )

            prompt_text = build_prompt(recipe_url, page_text[:MAX_PAGE_TEXT_CHARS])
            response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)
            extraction_method = "document_text"
        elif import_source_type == "pdf":
            try:
                page_text = extract_text_from_pdf(upload_path)
            except Exception as exc:
                page_text = ""
                print(
                    "[recipe_import] action=upload_pdf_text_failed "
                    f"file={filename!r} error={exc}"
                )
            import_object["extracted_text"] = page_text
            extraction_method = "document_text"

            if page_text.strip():
                prompt_text = build_prompt(recipe_url, page_text[:MAX_PAGE_TEXT_CHARS])
                response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)
            elif upload_can_use_openai_file_input(mime_type, filename, upload_path):
                prompt_text = build_upload_prompt(recipe_url, filename)
                response_text = adaptive.recipe_call(send_file_prompt_to_openai, prompt_text, upload_path, mime_type, filename)
            else:
                return build_upload_failure_result(
                    import_object,
                    NO_READABLE_UPLOAD_TEXT_ERROR,
                    failed_step="read",
                    extraction_method=extraction_method,
                    action=requested_upload_action,
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=NO_READABLE_UPLOAD_TEXT_ERROR,
                )
        else:
            page_text = extract_text_from_generic_document(upload_path, filename)
            import_object["extracted_text"] = page_text

            if not page_text.strip():
                return build_upload_failure_result(
                    import_object,
                    NO_READABLE_UPLOAD_TEXT_ERROR,
                    failed_step="read",
                    extraction_method="document_text",
                    action=requested_upload_action,
                )

            prompt_text = build_prompt(recipe_url, page_text[:MAX_PAGE_TEXT_CHARS])
            response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)
            extraction_method = "document_text"

        if json_data is None:
            json_data, parse_error = parse_json_text_response(recipe_url, response_text)
            if parse_error:
                if extraction_method in {"image_estimate", "manual_description"}:
                    return build_upload_failure_result(
                        import_object,
                        NO_UPLOAD_INGREDIENTS_ERROR,
                        failed_step="manual_description",
                        extraction_method=extraction_method,
                        action=requested_upload_action,
                        error_code="OPENAI_REQUEST_FAILED",
                        technical_message=parse_error,
                    )
                print(
                    "[recipe_import] action=upload_extract_parse_failed "
                    f"source_type={import_source_type} file={filename!r} error={parse_error}"
                )
                return build_upload_failure_result(
                    import_object,
                    NO_UPLOAD_INGREDIENTS_ERROR,
                    failed_step="extract",
                    extraction_method=extraction_method,
                    action=requested_upload_action,
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=parse_error,
                )

        import_object["recipe_json"] = json_data
        if not structured_recipe_data_is_usable(json_data):
            if extraction_method in {"image_estimate", "manual_description"}:
                return build_upload_failure_result(
                    import_object,
                    NO_UPLOAD_INGREDIENTS_ERROR,
                    failed_step="manual_description",
                    extraction_method=extraction_method,
                    action=requested_upload_action,
                    error_code="OPENAI_REQUEST_FAILED",
                    technical_message=NO_UPLOAD_INGREDIENTS_ERROR,
                )
            print(
                "[recipe_import] action=upload_extract_no_recipe_data "
                f"source_type={import_source_type} file={filename!r} "
                f"has_ingredients={bool(json_data.get('ingredients'))} "
                f"has_instructions={bool(json_data.get('instructions'))}"
            )
            return build_upload_failure_result(
                import_object,
                NO_UPLOAD_INGREDIENTS_ERROR,
                failed_step="extract",
                extraction_method=extraction_method,
                action=requested_upload_action,
            )

        if extraction_method in {"image_estimate", "manual_description"}:
            extraction_confidence = parse_confidence(json_data.get("extraction_confidence"))
            if extraction_confidence is None:
                extraction_confidence = 0.5
            json_data["extraction_confidence"] = extraction_confidence

            parsed_title = clean_recipe_text(
                json_data.get("recipe_title") or json_data.get("display_name") or ""
            )
            if extraction_method == "manual_description":
                json_data["recipe_title"] = (
                    f"Estimated from photo/description: {parsed_title}"
                    if parsed_title
                    else "Estimated from photo/description"
                )
                json_data["display_name"] = json_data["recipe_title"]
            elif extraction_method == "image_estimate":
                json_data["recipe_title"] = (
                    f"Estimated from food photo: {parsed_title}"
                    if parsed_title
                    else "Estimated from food photo"
                )
                json_data["display_name"] = json_data["recipe_title"]
            else:
                json_data["recipe_title"] = "Estimated recipe from food photo"
                json_data["display_name"] = "Estimated recipe from food photo"

            json_data["source_type"] = "image"
            json_data["extraction_mode"] = extraction_method
            json_data["ai_inferred"] = True
            json_data.setdefault("extracted_text", page_text)
            normalize_extracted_recipe_identity(json_data)
        else:
            title = determine_upload_recipe_title(
                recipe_url,
                upload_path_for_review,
                mime_type_for_review,
                filename_for_review,
                page_text,
            )
            if title:
                json_data["recipe_title"] = title
            json_data.setdefault("ai_inferred", False)
            json_data["source_type"] = (
                "photo_text" if extraction_method == "ocr_text" else "document_text"
            )
            if extraction_method == "ocr_text":
                json_data["extraction_mode"] = "ocr_text"

        json_data["import_source_type"] = import_source_type
        json_data["import_source_name"] = filename
        json_data["extracted_text"] = page_text
        json_data.setdefault("extraction_confidence", 0.90)

        json_data["source_url"] = recipe_url
        if json_data.get("ai_inferred") is None:
            json_data["ai_inferred"] = False

        cover_image = extract_recipe_cover_image_from_upload(
            upload_path,
            mime_type,
            filename,
            recipe_url,
            fallback_alt=json_data.get("recipe_title") or filename,
        )
        if cover_image:
            json_data["cover_image"] = cover_image
        if extraction_method not in {"image_estimate", "manual_description"}:
            merge_missing_upload_ingredients(
                recipe_url,
                json_data,
                upload_path_for_review,
                mime_type_for_review,
                filename_for_review,
                page_text,
            )

        json_data["extraction_method"] = extraction_method
        archive_uploaded_recipe_pdf(
            recipe_url,
            upload_path_for_review,
            mime_type_for_review,
            filename_for_review,
            page_text=page_text,
            recipe_title=json_data.get("recipe_title") or "",
        )
        save_extracted_recipe_json(recipe_url, json_data, source_text=page_text)

        result = build_extract_result(recipe_url, json_data, extraction_method)
        result["recipe_json"] = json_data
        import_object["recipe_json"] = json_data
        result["import_source"] = import_object
        result["source_type"] = import_source_type
        result["source_type_label"] = upload_source_type_label(import_source_type)
        result["source_name"] = filename
        result["uploaded_file_path"] = str(upload_path)
        result["extracted_text"] = page_text
        result["detected_food_photo"] = bool(import_object.get("detected_food_photo"))
        return result
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_UPLOAD_ERROR.txt"
        raw_error_path.write_text(str(exc), encoding="utf-8")
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, error_param = get_openai_error_code_and_param(exc)
        request_model = resolve_vision_model() if import_source_type == "image" else resolve_menu_model()
        print(
            "[recipe_import] action=upload_extract_exception "
            f"source_type={import_source_type} action={requested_upload_action} "
            f"model={request_model} file={filename!r} error={exc}"
        )
        print(
            f"[recipe_import] final_error_code={error_code} "
            f"final_error_message={error_message} "
            f"exception_type={type(exc).__name__} "
            f"openai_error_code={openai_error_code} "
            f"error_param={error_param}"
        )

        return build_upload_failure_result(
            import_object,
            error_message or f"Upload extraction failed: {exc}",
            failed_step="extract",
            extraction_method=extraction_method,
            action=requested_upload_action,
            error_code=error_code,
            technical_message=str(exc),
            debug={
                "model": resolve_vision_model() if import_source_type == "image" else resolve_menu_model(),
                "action": requested_upload_action,
                "openai_error_code": openai_error_code,
                "openai_error_param": error_param,
                "exception_type": type(exc).__name__,
                "exception_message": str(exc),
            },
        )


def upload_can_use_openai_file_input(mime_type, filename, upload_path):
    suffix = upload_file_suffix(filename, upload_path)

    if mime_type in OPENAI_FILE_INPUT_MIME_TYPES:
        return True

    return suffix == ".pdf"


def extract_recipe_cover_image_from_upload(upload_path, mime_type, filename, recipe_url, fallback_alt=""):
    if not str(mime_type or "").startswith("image/"):
        return {}

    try:
        relative_path = upload_path.resolve().relative_to(EXTRACTOR_FOLDER.resolve())
    except ValueError:
        return {}

    ensure_webp_variants(upload_path)

    return normalize_recipe_cover_image(
        {
            "path": str(relative_path).replace("\\", "/"),
            "mime_type": mime_type,
            "alt": fallback_alt or Path(filename or "Uploaded recipe").stem,
            "source": "uploaded_image",
        },
        base_url=recipe_url,
    )


def recipe_cover_image_file_path(cover_image):
    if not isinstance(cover_image, dict):
        return None

    stored_path = clean_cover_image_text(cover_image.get("path"))

    if not stored_path:
        return None

    candidate = Path(stored_path)

    if not candidate.is_absolute():
        candidate = EXTRACTOR_FOLDER / candidate

    try:
        candidate = candidate.resolve()
        base = EXTRACTOR_FOLDER.resolve()
    except Exception:
        return None

    if candidate != base and base not in candidate.parents:
        return None

    if not candidate.is_file():
        return None

    return candidate


def upload_is_word_document(mime_type, filename, upload_path):
    suffix = upload_file_suffix(filename, upload_path)
    normalized_mime_type = str(mime_type or "").split(";", 1)[0].strip().lower()

    return suffix in WORD_DOCUMENT_SUFFIXES or normalized_mime_type in WORD_DOCUMENT_MIME_TYPES


def convert_word_upload_to_pdf(recipe_url, upload_path, filename, page_text=""):
    pdf_path = UPLOAD_FOLDER / f"{upload_path.name}_converted.pdf"
    suffix = upload_file_suffix(filename, upload_path)

    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if convert_word_upload_with_libreoffice(upload_path, filename, pdf_path):
        return pdf_path, page_text

    if convert_word_upload_with_microsoft_word(upload_path, filename, pdf_path):
        return pdf_path, page_text

    if not page_text.strip() and suffix == ".docx":
        page_text = extract_text_from_generic_document(upload_path, filename)

    if not page_text.strip():
        raise RuntimeError(
            "Could not convert that Word document to PDF. Install Microsoft Word or LibreOffice, "
            "or upload a .docx file with readable text."
        )

    html_text = build_upload_text_pdf_html(
        page_text,
        filename,
        recipe_title=Path(filename or "Uploaded Recipe").stem,
    )
    saved_path = write_recipe_page_pdf(recipe_url, html_text, None, pdf_path)
    return saved_path, page_text


def convert_word_upload_with_libreoffice(upload_path, filename, pdf_path):
    converter = shutil.which("soffice") or shutil.which("libreoffice")

    if not converter:
        return False

    source_path, cleanup_source = prepare_word_conversion_source(upload_path, filename)
    expected_pdf_path = pdf_path.parent / f"{source_path.stem}.pdf"

    try:
        completed = subprocess.run(
            [
                converter,
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(pdf_path.parent),
                str(source_path),
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )

        if completed.returncode != 0 or not expected_pdf_path.exists():
            return False

        if expected_pdf_path.resolve() != pdf_path.resolve():
            pdf_path.unlink(missing_ok=True)
            expected_pdf_path.replace(pdf_path)

        return pdf_path.exists() and pdf_path.stat().st_size > 0
    except Exception:
        return False
    finally:
        if cleanup_source:
            source_path.unlink(missing_ok=True)


def convert_word_upload_with_microsoft_word(upload_path, filename, pdf_path):
    try:
        import win32com.client
    except Exception:
        return False

    source_path, cleanup_source = prepare_word_conversion_source(upload_path, filename)
    word_app = None
    document = None

    try:
        word_app = win32com.client.DispatchEx("Word.Application")
        word_app.Visible = False
        word_app.DisplayAlerts = 0
        document = word_app.Documents.Open(str(source_path.resolve()), ReadOnly=True)

        try:
            document.SaveAs2(str(pdf_path.resolve()), FileFormat=17)
        except AttributeError:
            document.SaveAs(str(pdf_path.resolve()), FileFormat=17)

        return pdf_path.exists() and pdf_path.stat().st_size > 0
    except Exception:
        return False
    finally:
        if document:
            try:
                document.Close(False)
            except Exception:
                pass

        if word_app:
            try:
                word_app.Quit()
            except Exception:
                pass

        if cleanup_source:
            source_path.unlink(missing_ok=True)


def prepare_word_conversion_source(upload_path, filename):
    suffix = upload_file_suffix(filename, upload_path)

    if upload_path.suffix.lower() == suffix:
        return upload_path, False

    source_path = upload_path.with_name(f"{upload_path.name}{suffix}")
    shutil.copyfile(upload_path, source_path)
    return source_path, True


def infer_safe_upload_suffix(value):
    name = Path(str(value or "")).name.lower()
    match = re.search(r"_(jpe?g|png|webp|gif|heic|heif|bmp|tiff?|avif|pdf|txt|md|docx?|html?)$", name)

    if not match:
        return ""

    suffix = match.group(1)
    if suffix == "jpeg":
        suffix = "jpg"
    return f".{suffix}"


def upload_image_mime_type_from_suffix(suffix):
    normalized_suffix = str(suffix or "").strip().lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".heic": "image/heic",
        ".heif": "image/heif",
        ".bmp": "image/bmp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
        ".avif": "image/avif",
    }.get(normalized_suffix, "")


def upload_file_suffix(filename, upload_path):
    return (
        Path(filename or "").suffix.lower()
        or upload_path.suffix.lower()
        or infer_safe_upload_suffix(filename)
        or infer_safe_upload_suffix(upload_path)
    )


def normalize_upload_mime_type(mime_type, filename, upload_path):
    guessed_type = mimetypes.guess_type(filename or str(upload_path))[0]
    if not guessed_type:
        suffix = upload_file_suffix(filename, upload_path)
        if suffix:
            guessed_type = (
                mimetypes.guess_type(f"uploaded{suffix}")[0]
                or upload_image_mime_type_from_suffix(suffix)
            )

    if not mime_type or mime_type == "application/octet-stream":
        return guessed_type or "application/octet-stream"

    return mime_type


def build_upload_prompt(recipe_url, filename):
    return build_prompt(
        recipe_url,
        f"""
This recipe was uploaded as an image or document named {filename}.

Read the visible recipe content from the uploaded file. Extract the recipe title, servings,
ingredients, equipment, instructions, and nutrition if visible.

If the upload is a grocery package, handwritten note, printed recipe card, cookbook page,
screenshot, or recipe photo, use only the visible text. Do not invent hidden ingredients.
""",
    )


def build_upload_image_text_prompt(filename):
    return f"""
Read this uploaded image named {filename}.

Return ONLY valid JSON in this shape:
{{
  "extracted_text": "all readable recipe text from the image, preserving line breaks where useful",
  "detected_food_photo": false,
  "contains_written_recipe": false
}}

Rules:
- Transcribe readable written text only.
- If the image shows prepared food or a meal, set detected_food_photo to true.
- If the image has ingredient lines, directions, recipe title text, cookbook text, or recipe-card text, set contains_written_recipe to true.
- If there is no readable written recipe text, set extracted_text to an empty string.
- Do not infer a recipe from the food image.
"""


def read_upload_image_text(recipe_url, upload_path, mime_type, filename):
    response_text = send_image_prompt_to_openai(
        build_upload_image_text_prompt(filename),
        upload_path,
        mime_type,
        action="read_text",
    )
    data, parse_error = parse_json_text_response(recipe_url, response_text)
    if parse_error:
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_IMAGE_READ_PARSE_ERROR.txt"
        raw_error_path.write_text(parse_error, encoding="utf-8")
        raw_response_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_IMAGE_READ_RESPONSE.txt"
        raw_response_path.write_text(response_text, encoding="utf-8")
        raise RuntimeError(f"Unable to parse image text response: {parse_error}")

    if not isinstance(data, dict):
        raise RuntimeError("Image text response was not a JSON object.")

    extracted_text = str(data.get("extracted_text") or "").strip()
    detected_food_photo = bool(data.get("detected_food_photo"))
    contains_written_recipe = bool(data.get("contains_written_recipe"))
    return extracted_text, detected_food_photo, contains_written_recipe, ""


def determine_upload_recipe_title(recipe_url, upload_path, mime_type, filename, page_text=""):
    prompt_text = build_upload_title_prompt(recipe_url, filename)

    try:
        if mime_type.startswith("image/"):
            response_text = send_image_prompt_to_openai(prompt_text, upload_path, mime_type)
        elif upload_can_use_openai_file_input(mime_type, filename, upload_path):
            response_text = send_file_prompt_to_openai(prompt_text, upload_path, mime_type, filename)
        elif page_text.strip():
            response_text = send_prompt_to_openai(
                build_upload_title_prompt(recipe_url, filename, page_text[:MAX_PAGE_TEXT_CHARS])
            )
        else:
            return ""

        data = json.loads(clean_json_response(response_text))
    except Exception as exc:
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_TITLE_ERROR.txt"
        raw_error_path.write_text(str(exc), encoding="utf-8")
        return ""

    return normalize_recipe_title(data.get("recipe_title") or data.get("title") or "")


def build_upload_title_prompt(recipe_url, filename, page_text=""):
    visible_text = f"\nReadable text:\n{page_text}\n" if page_text else ""

    return f"""
This recipe was uploaded as {filename}.

Read the entire uploaded document and determine the primary recipe title/name.

Rules:
- Use the title printed in the document when one is visible.
- Do not use the upload filename, random id, URL, or file extension as the title.
- If the document contains multiple recipes, choose the title that best matches the main ingredient list and instructions being extracted.
- Return null if no recipe title is visible or strongly implied.
{visible_text}
Return ONLY valid JSON in this shape:
{{
  "recipe_title": "Recipe title or null"
}}
"""


def normalize_recipe_title(value):
    title = re.sub(r"\s+", " ", str(value or "").strip())

    if not title or title.lower() in {"none", "null", "unknown", "untitled"}:
        return ""

    return title


def merge_missing_upload_ingredients(recipe_url, json_data, upload_path, mime_type, filename, page_text=""):
    raw_lines = audit_upload_ingredient_lines(
        recipe_url,
        upload_path,
        mime_type,
        filename,
        page_text,
    )

    if not raw_lines:
        return

    existing_keys = {
        normalize_ingredient_key(normalize_ingredient_for_shopping_list(
            item.get("ingredient") or item.get("original_text") or ""
        ))
        for item in json_data.get("ingredients", [])
        if isinstance(item, dict)
    }
    existing_original_keys = {
        normalize_ingredient_key(normalize_ingredient_for_shopping_list(
            item.get("original_text") or item.get("ingredient") or ""
        ))
        for item in json_data.get("ingredients", [])
        if isinstance(item, dict)
    }
    all_existing_keys = existing_keys | existing_original_keys
    missing_rows = []

    for row in build_structured_ingredients(raw_lines):
        key = normalize_ingredient_key(
            normalize_ingredient_for_shopping_list(row.get("ingredient") or row.get("original_text") or "")
        )

        if not key or ingredient_key_matches_existing(key, all_existing_keys):
            continue

        missing_rows.append(row)
        all_existing_keys.add(key)

    if missing_rows:
        json_data.setdefault("ingredients", []).extend(missing_rows)
        normalize_extracted_ingredient_fields(json_data)


def ingredient_key_matches_existing(candidate_key, existing_keys):
    if candidate_key in existing_keys:
        return True

    for existing_key in existing_keys:
        if candidate_key in alternative_ingredient_key_parts(existing_key):
            return True

        if existing_key in alternative_ingredient_key_parts(candidate_key):
            return True

    return False


def alternative_ingredient_key_parts(key):
    return {
        normalize_ingredient_key(part)
        for part in re.split(r"\s+or\s+", str(key or ""), flags=re.IGNORECASE)
        if normalize_ingredient_key(part)
    }


def audit_upload_ingredient_lines(recipe_url, upload_path, mime_type, filename, page_text=""):
    prompt_text = build_upload_ingredient_audit_prompt(recipe_url, filename)

    try:
        if mime_type.startswith("image/"):
            response_text = send_image_prompt_to_openai(prompt_text, upload_path, mime_type)
        elif upload_can_use_openai_file_input(mime_type, filename, upload_path):
            response_text = send_file_prompt_to_openai(prompt_text, upload_path, mime_type, filename)
        elif page_text.strip():
            response_text = send_prompt_to_openai(
                build_upload_ingredient_audit_prompt(recipe_url, filename, page_text[:MAX_PAGE_TEXT_CHARS])
            )
        else:
            return []

        data = json.loads(clean_json_response(response_text))
    except Exception as exc:
        raw_error_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_INGREDIENT_AUDIT_ERROR.txt"
        raw_error_path.write_text(str(exc), encoding="utf-8")
        return []

    ingredients = data.get("ingredients", [])

    if not isinstance(ingredients, list):
        return []

    return [
        str(item or "").strip()
        for item in ingredients
        if str(item or "").strip()
    ]


def build_upload_ingredient_audit_prompt(recipe_url, filename, page_text=""):
    visible_text = f"\nReadable text:\n{page_text}\n" if page_text else ""

    return f"""
This recipe was uploaded as {filename}.

Audit the uploaded recipe for visible ingredient lines only. Return every visible ingredient line exactly as written,
including ingredients that may need food-rule review such as corn syrup, food dyes, preservatives, or artificial ingredients.

Do not skip ingredients because they are unhealthy, optional, repeated, unusual, or visually separated from the main list.
Do not infer ingredients from instructions. Use only visible ingredient list lines.
{visible_text}
Return ONLY valid JSON in this shape:
{{
  "ingredients": [
    "1 cup Corn syrup"
  ]
}}
"""


def extract_text_from_pdf(upload_path, *, page_separator="\n"):
    try:
        from pypdf import PdfReader
    except Exception as exc:
        raise RuntimeError("PDF support requires pypdf to be installed.") from exc

    reader = PdfReader(str(upload_path))
    page_text = []

    for page in reader.pages:
        page_text.append(page.extract_text() or "")

    return page_separator.join(page_text)


def extract_text_from_generic_document(upload_path, filename=None):
    suffix = upload_file_suffix(filename, upload_path)

    if suffix == ".docx":
        return extract_text_from_docx(upload_path)

    text = upload_path.read_text(encoding="utf-8", errors="ignore")

    if suffix in {".html", ".htm"}:
        soup = BeautifulSoup(text, "html.parser")
        return soup.get_text("\n")

    if suffix == ".rtf":
        text = re.sub(r"\\'[0-9a-fA-F]{2}", " ", text)
        text = re.sub(r"[{}]", " ", text)
        text = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", text)

    return text


def extract_text_from_docx(upload_path):
    try:
        with zipfile.ZipFile(upload_path) as archive:
            xml_text = archive.read("word/document.xml")
    except Exception as exc:
        raise RuntimeError("Could not read text from that Word document.") from exc

    root = ET.fromstring(xml_text)
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs = []

    for paragraph in root.findall(".//w:p", namespace):
        text = "".join(
            node.text or ""
            for node in paragraph.findall(".//w:t", namespace)
        ).strip()

        if text:
            paragraphs.append(text)

    return "\n".join(paragraphs)


def build_extract_result(recipe_url, json_data, extraction_method):
    json_data = json_data if isinstance(json_data, dict) else {}
    ingredients = extract_ingredients_from_result(json_data)
    model_used = str(
        json_data.get("model_used")
        or json_data.get("model")
        or json_data.get("vision_request", {}).get("model")
        or resolve_menu_model()
    ).strip() or str(resolve_menu_model())

    return {
        "success": True,
        "ok": True,
        "source_url": recipe_url,
        "display_name": json_data.get("display_name") or json_data.get("recipe_title"),
        "recipe_title": json_data.get("recipe_title"),
        "cover_image": json_data.get("cover_image") or {},
        "servings": json_data.get("servings"),
        "level": json_data.get("level"),
        "total_time": json_data.get("total_time"),
        "prep_time": json_data.get("prep_time"),
        "inactive_time": json_data.get("inactive_time"),
        "cook_time": json_data.get("cook_time"),
        "scaling": json_data.get("scaling"),
        "ingredients": ingredients,
        "equipment": json_data.get("equipment", []),
        "instructions": json_data.get("instructions", []),
        "recipe_notes": normalize_recipe_note_sections(
            json_data.get("recipe_notes")
            or json_data.get("recipe_note_sections")
            or json_data.get("source_notes")
        ),
        "nutrition": json_data.get("nutrition", {}),
        "raw": json_data,
        "source_type": json_data.get("source_type") or extraction_method,
        "ai_inferred": bool(json_data.get("ai_inferred")),
        "extraction_confidence": json_data.get("extraction_confidence"),
        "confidence_notes": json_data.get("confidence_notes") or [],
        "image_analysis_notes": json_data.get("image_analysis_notes"),
        "visible_ingredients": json_data.get("visible_ingredients") or [],
        "inferred_ingredients": json_data.get("inferred_ingredients") or [],
        "menu_source_url": json_data.get("menu_source_url") or json_data.get("source_menu_url") or "",
        "menu_source_pdf_status": json_data.get("menu_source_pdf_status") or "",
        "menu_source_pdf_path": json_data.get("menu_source_pdf_path") or "",
        "menu_source_cloudflare_pdf_url": json_data.get("menu_source_cloudflare_pdf_url") or "",
        "source_pdf_path": json_data.get("source_pdf_path") or "",
        "source_cloudflare_pdf_url": json_data.get("source_cloudflare_pdf_url") or "",
        "source_cloudflare_pdf_path": json_data.get("source_cloudflare_pdf_path") or "",
        "webpage_backup_pdf_path": json_data.get("webpage_backup_pdf_path") or "",
        "webpage_backup_pdf_url": json_data.get("webpage_backup_pdf_url") or "",
        "extraction_method": extraction_method,
        "extraction_mode": json_data.get("extraction_mode") or extraction_method,
        "model_used": model_used,
        "debug": {
            "model": model_used,
        },
    }


def build_menu_extraction_prompt(source_label, page_text=""):
    page_text = str(page_text or "").strip()
    visible_text = (
        f"\nVisible menu text:\n{page_text[:MAX_PAGE_TEXT_CHARS]}\n"
        if page_text
        else "\nNo reliable text was extracted. Use visual/menu context if an image or file is provided.\n"
    )
    return f"""
You are extracting a restaurant menu and creating practical home-cooking recipes.

Source: {source_label}

Tasks:
1. Identify menu sections such as Appetizers, Salads, Entrees, Desserts, Drinks, or specials.
2. Identify each real menu item in those sections.
3. For every menu item, create one complete AI-inferred recipe using the app's existing recipe schema.

Rules:
- Use GPT-5.5-level reasoning to infer likely ingredients, equipment, and clear cooking steps.
- Preserve the restaurant menu item name as the recipe title.
- Include the menu section name on each recipe.
- Set source_type to "menu_item_inferred" on every recipe.
- Set ai_inferred to true on every recipe.
- Do not include prices, allergens, descriptions, ads, hours, navigation text, or restaurant policy text as recipes.
- Return only valid JSON.

Return this JSON shape:
{{
  "menu_sections": [
    {{
      "section_name": "Entrees",
      "items": [
        {{
          "item_name": "Chicken Marsala",
          "menu_description": "Menu description if present",
          "recipe": {{
            "display_name": "Chicken Marsala",
            "recipe_title": "Chicken Marsala",
            "recipe_amount": "1 batch",
            "servings": 4,
            "level": "Intermediate",
            "total_time": "45 minutes",
            "prep_time": "15 minutes",
            "inactive_time": "",
            "cook_time": "30 minutes",
            "source_type": "menu_item_inferred",
            "ai_inferred": true,
            "ingredients": [
              {{
                "quantity": "1",
                "unit": "pound",
                "ingredient": "chicken cutlets",
                "preparation": "pounded thin",
                "original_text": "1 pound chicken cutlets, pounded thin"
              }}
            ],
            "equipment": [
              {{"name": "large skillet"}}
            ],
            "instructions": [
              {{
                "step": 1,
                "instruction": "Season and sear the chicken until browned."
              }}
            ],
            "nutrition": {{
              "serving_basis": "estimated per serving",
              "calories": null,
              "protein": null,
              "carbohydrates": null,
              "fat": null
            }},
            "extraction_confidence": 0.65,
            "confidence_notes": [
              "AI-inferred from a restaurant menu item."
            ]
          }}
        }}
      ]
    }}
  ]
}}
{visible_text}
"""


def send_menu_extraction_prompt_to_openai(prompt_text, action_name="menu-extraction"):
    model_resolution = resolve_openai_model("menu")
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        model_resolution.model,
        action_name,
        [
            {
                "role": "system",
                "content": (
                    "You extract restaurant menus and infer recipe JSON. "
                    "Return only valid JSON."
                ),
            },
            {
                "role": "user",
                "content": prompt_text,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action={action_name} "
        f"model={resolved_model} model_source={model_resolution.source} "
        f"temperature_included={temperature_included}"
    )
    routed = adaptive.complete(get_openai_client, payload, action_name, "menu_recipes", throttled_chat_completion)
    if routed:
        return routed.text
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name=action_name,
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, action_name, model=resolved_model)
    return response.choices[0].message.content


def send_menu_file_prompt_to_openai(prompt_text, file_path, mime_type, filename, *, profile="menu_recipes"):
    file_bytes = Path(file_path).read_bytes()
    file_data = base64.b64encode(file_bytes).decode("ascii")
    model_resolution = resolve_openai_model("menu")
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        model_resolution.model,
        "menu-file-extraction",
        [
            {
                "role": "system",
                "content": (
                    "Extract visible menu facts only. Return only valid JSON." if profile == "facts"
                    else "Extract restaurant menus and infer recipe JSON. Return only valid JSON."
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "file",
                        "file": {
                            "filename": filename,
                            "file_data": f"data:{mime_type};base64,{file_data}",
                        },
                    },
                    {"type": "text", "text": prompt_text},
                ],
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        "[OpenAI] action=menu-file-extraction "
        f"model={resolved_model} model_source={model_resolution.source} "
        f"temperature_included={temperature_included}"
    )
    routed = adaptive.complete(get_openai_client, payload, "menu-file-extraction", profile, throttled_chat_completion)
    if routed:
        return routed.text
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name="menu-file-extraction",
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, "menu-file-extraction", model=resolved_model)
    return response.choices[0].message.content


def menu_item_recipe_model_resolution(mode=None):
    mode = str(mode or "").strip().lower()
    if mode == "fast":
        return resolve_openai_model("menu_fast_recipe")
    return resolve_openai_model("menu_recipe")


def menu_failed_item_model_resolution():
    return resolve_openai_model("menu_failed_item")


def menu_model_progress_label(model_resolution):
    model_resolution = model_resolution or menu_item_recipe_model_resolution()
    model = str(getattr(model_resolution, "model", "") or resolve_menu_model()).strip()
    env_var = (
        OPENAI_MENU_FAST_RECIPE_MODEL_ENV_VAR
        if getattr(model_resolution, "purpose", "") == "menu_fast_recipe"
        else OPENAI_MENU_RECIPE_MODEL_ENV_VAR
    )
    return f"{model} via {env_var}"


def menu_item_inference_progress_message(model_resolution, completed_items=None, total_items=None):
    message = f"Inferring recipes with {menu_model_progress_label(model_resolution)}"
    if completed_items is not None and total_items is not None:
        message += f" ({completed_items}/{total_items})"
    return message


def menu_item_inference_worker_count(total_items=None):
    configured = max(1, min(32, int(MENU_ITEM_INFERENCE_WORKERS or 1)))

    if total_items:
        return max(1, min(configured, int(total_items)))

    return configured


def menu_item_batch_size_defaults(model_name=None, mode=None):
    mode = str(mode or "").strip().lower()
    if model_name:
        model = clean_recipe_text(model_name).lower()
    else:
        model_resolution = menu_item_recipe_model_resolution(mode) if mode else menu_item_recipe_model_resolution()
        model = clean_recipe_text(model_resolution.model).lower()
    if mode == "fast":
        return 3, 6
    if model == "gpt-4o-mini":
        return 2, 4
    return 6, 12


def menu_item_batch_size_limits(mode=None, model_name=None):
    default_min, default_max = menu_item_batch_size_defaults(model_name=model_name, mode=mode)
    try:
        configured_max = int(os.getenv("MENU_ITEM_BATCH_INFERENCE_MAX_ITEMS") or default_max)
    except (TypeError, ValueError):
        configured_max = default_max
    try:
        configured_min = int(os.getenv("MENU_ITEM_BATCH_INFERENCE_MIN_ITEMS") or default_min)
    except (TypeError, ValueError):
        configured_min = default_min
    max_items = max(1, min(25, configured_max))
    min_items = max(1, min(max_items, configured_min))
    return min_items, max_items


def menu_item_batch_target_chars(model_name=None, mode=None):
    mode = str(mode or "").strip().lower()
    if model_name:
        model = clean_recipe_text(model_name).lower()
    else:
        model_resolution = menu_item_recipe_model_resolution(mode) if mode else menu_item_recipe_model_resolution()
        model = clean_recipe_text(model_resolution.model).lower()
    default_target = 9000 if mode == "fast" else 6500 if model == "gpt-4o-mini" else 9000
    try:
        return max(3000, int(os.getenv("MENU_ITEM_BATCH_INFERENCE_TARGET_CHARS") or default_target))
    except (TypeError, ValueError):
        return default_target


def menu_item_batch_openai_timeout_seconds():
    configured = (
        os.getenv("OPENAI_MENU_ENRICHMENT_TIMEOUT_SECONDS")
        or os.getenv("MENU_ITEM_BATCH_OPENAI_TIMEOUT_SECONDS")
        or "45"
    )
    return max(5, min(120, _safe_int(configured, 45)))


def menu_cleanup_openai_timeout_seconds():
    return max(5, min(120, _safe_int(os.getenv("MENU_CLEANUP_OPENAI_TIMEOUT_SECONDS", "25"), 25)))


def menu_failed_item_fallback_batch_size():
    return max(1, min(8, _safe_int(os.getenv("MENU_FAILED_ITEM_FALLBACK_BATCH_SIZE", "4"), 4)))


def menu_failed_item_fallback_max_items():
    return max(0, min(50, _safe_int(os.getenv("MENU_FAILED_ITEM_FALLBACK_MAX_ITEMS", "4"), 4)))


def menu_failed_item_fallback_enabled():
    return env_flag("MENU_FAILED_ITEM_FALLBACK_ENABLED", True)


MENU_ITEM_BATCH_SPLITTABLE_ERROR_CODES = {
    "OPENAI_TIMEOUT",
    "OPENAI_CONNECTION_ERROR",
}
MENU_ITEM_BATCH_RETRYABLE_ERROR_CODES = {
    *MENU_ITEM_BATCH_SPLITTABLE_ERROR_CODES,
    "OPENAI_RATE_LIMIT_ERROR",
}


def menu_page_request_headers():
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }


def fetch_menu_page_html(menu_url, cancellation_check=None, return_metadata=False):
    run_cancellation_check(cancellation_check)
    response = requests.get(
        menu_url,
        headers=menu_page_request_headers(),
        timeout=(8, 20),
        stream=True,
    )
    try:
        response.raise_for_status()
        chunks = []
        for chunk in response.iter_content(chunk_size=65536):
            run_cancellation_check(cancellation_check)
            if chunk:
                chunks.append(chunk)
        response._content = b"".join(chunks)
        if return_metadata:
            return response.text, {
                "final_url": str(response.url or menu_url),
                "http_status": response.status_code,
                "content_type": response.headers.get("content-type", ""),
                "fetched_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            }
        return response.text
    finally:
        response.close()


def menu_page_visible_text(html_text):
    soup = BeautifulSoup(html_text or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    page_text = soup.get_text(" ", strip=True)
    page_text = re.sub(r"\s+", " ", page_text).strip()
    return page_text[:MAX_PAGE_TEXT_CHARS]


def extract_menu_restaurant_metadata_from_html(menu_url, html_text, page_text=""):
    soup = BeautifulSoup(html_text or "", "html.parser")
    title_text = clean_recipe_text(soup.title.string if soup.title and soup.title.string else "")
    title_text = re.split(r"\s+[-|]\s+", title_text)[0] if title_text else ""
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    og_title = soup.find("meta", attrs={"property": "og:title"})
    visible = page_text or menu_page_visible_text(html_text)
    phone_match = re.search(r"(\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})", visible)
    address_match = re.search(
        r"(\d{2,6}\s+[^,]{3,80},\s*[A-Za-z .'-]+,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?)",
        visible,
    )
    parsed = urlparse(str(menu_url or ""))
    website = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    return {
        "restaurant_name": clean_recipe_text(
            (og_site.get("content") if og_site else "")
            or (og_title.get("content") if og_title else "")
            or title_text
            or "Restaurant Menu"
        ),
        "restaurant_website_url": website,
        "source_menu_url": str(menu_url or "").strip(),
        "phone": clean_recipe_text(phone_match.group(1)) if phone_match else "",
        "full_address": clean_recipe_text(address_match.group(1)) if address_match else "",
    }


def extract_cartana_restaurant_id(menu_url, html_text=""):
    parsed = urlparse(str(menu_url or ""))
    query = parse_qs(parsed.query or "")
    for key in ("resInput", "restaurantId", "resIdInput"):
        values = query.get(key)
        if values and str(values[0] or "").strip():
            return str(values[0]).strip()

    match = re.search(r"\bresInput\s*=\s*['\"]?([A-Za-z0-9_-]+)", str(html_text or ""))
    if match:
        return match.group(1).strip()

    match = re.search(r"showRestaurantObj\(['\"]([^'\"]+)['\"]\)", str(html_text or ""))
    if match:
        return match.group(1).strip()

    return ""


def cartana_menu_api_url(menu_url):
    parsed = urlparse(str(menu_url or ""))
    if not parsed.scheme or not parsed.netloc:
        return ""
    base_path = parsed.path.rsplit("/", 1)[0] + "/"
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        urljoin(base_path, "getRestaurantMenu_home.action"),
        "",
        "",
        "",
    ))


def cartana_id_from_candidates(prefix, *values):
    cleaned = [clean_recipe_text(value) for value in values if clean_recipe_text(value)]
    for value in cleaned:
        if value.upper().startswith(prefix):
            return value
    return ""


def cartana_menu_item_order_url(menu_url, menu_id="", menu_item_id=""):
    try:
        parsed = urlparse(str(menu_url or ""))
    except ValueError:
        return ""

    if not parsed.scheme or not parsed.netloc:
        return ""

    if not (parsed.path.endswith("menu_home.action") or parsed.path.endswith("menuItem_home.action")):
        return ""

    query = parse_qs(parsed.query or "")
    restaurant_id = clean_recipe_text((query.get("resInput") or [""])[0]) or extract_cartana_restaurant_id(menu_url)
    menu_id = cartana_id_from_candidates(
        "MEN",
        (query.get("menuIdInput") or [""])[0],
        menu_id,
    )
    menu_item_id = cartana_id_from_candidates(
        "MIT",
        (query.get("menuItemIdInput") or [""])[0],
        menu_item_id,
        (query.get("menu_item_id") or [""])[0],
    )
    if not restaurant_id or not menu_id or not menu_item_id:
        return ""

    base_path = parsed.path.rsplit("/", 1)[0] + "/"
    item_path = urljoin(base_path, "menuItem_home.action")
    query = urlencode({
        "resInput": restaurant_id,
        "menuIdInput": menu_id,
        "menuItemIdInput": menu_item_id,
        "orderType": "null",
    })
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        item_path,
        "",
        query,
        "",
    ))


def fetch_cartana_menu_payload(menu_url, html_text="", cancellation_check=None):
    run_cancellation_check(cancellation_check)
    restaurant_id = extract_cartana_restaurant_id(menu_url, html_text)
    api_url = cartana_menu_api_url(menu_url)
    if not restaurant_id or not api_url:
        return None, {
            "ok": False,
            "error": "Cartana menu endpoint or restaurant id was not found.",
            "restaurant_id": restaurant_id,
            "api_url": api_url,
        }

    headers = {
        **menu_page_request_headers(),
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": menu_url,
    }
    response = requests.post(
        api_url,
        data={"resInput": restaurant_id},
        headers=headers,
        timeout=(8, 30),
    )
    try:
        run_cancellation_check(cancellation_check)
        response.raise_for_status()
        payload = response.json()
        run_cancellation_check(cancellation_check)
        return payload, {
            "ok": True,
            "restaurant_id": restaurant_id,
            "api_url": api_url,
        }
    finally:
        response.close()


def clean_menu_price(value):
    if value in (None, ""):
        return ""
    try:
        return f"${float(value):.2f}"
    except (TypeError, ValueError):
        return clean_recipe_text(value)


def parse_cartana_menu_sections(payload, source_url):
    sections = []
    raw_sections = payload if isinstance(payload, list) else []

    for section_index, section in enumerate(raw_sections):
        if not isinstance(section, dict):
            continue

        menu_data = (
            section.get("menu", {}).get("menuData")
            if isinstance(section.get("menu"), dict)
            else {}
        )
        menu_data = menu_data if isinstance(menu_data, dict) else {}
        section_name = clean_recipe_text(
            menu_data.get("enMenuTitle")
            or menu_data.get("menuTitle")
            or section.get("section_name")
            or section.get("name")
            or f"Menu Section {section_index + 1}"
        )
        section_description = clean_recipe_text(
            menu_data.get("enMenuText")
            or menu_data.get("menuText")
            or ""
        )
        menu_id = clean_recipe_text(
            section.get("menu", {}).get("menuId")
            if isinstance(section.get("menu"), dict)
            else ""
        )
        items = []

        for item_index, item in enumerate(section.get("itemList") or []):
            if not isinstance(item, dict):
                continue

            item_data = item.get("menuItemData") if isinstance(item.get("menuItemData"), dict) else {}
            item_name = clean_recipe_text(
                item_data.get("enItemTitle")
                or item_data.get("itemTitle")
                or item.get("name")
                or item.get("title")
                or ""
            )
            if not item_name:
                continue

            description = clean_recipe_text(
                item_data.get("enItemText")
                or item_data.get("itemText")
                or item.get("description")
                or ""
            )
            price = clean_menu_price(item.get("price") or item_data.get("price"))
            menu_item_id = clean_recipe_text(item.get("menuItemId") or "")
            menu_order_url = cartana_menu_item_order_url(source_url, menu_id, menu_item_id)
            items.append({
                "item_name": item_name,
                "menu_section": section_name,
                "section_description": section_description,
                "description": description,
                "price": price,
                "source_url": source_url,
                "menu_item_id": menu_item_id,
                "menu_id": menu_id,
                "menu_order_url": menu_order_url,
                "deep_link_url": menu_order_url,
                "has_dish_photo": item_data.get("hasImage") in ("Y", True),
                "is_spicy": bool(item.get("isSpicy")),
                "is_veggie": bool(item.get("isVeggie")),
                "index": item_index,
            })

        if items:
            sections.append({
                "section_name": section_name,
                "description": section_description,
                "items": items,
            })

    return sections


def flatten_menu_sections(sections):
    return [
        item
        for section in (sections or [])
        if isinstance(section, dict)
        for item in (section.get("items") or [])
        if isinstance(item, dict)
    ]


def fromtherestaurant_item_order_url(source_url, form, item_id=""):
    form = form if form is not None else {}
    action = clean_recipe_text(form.get("action") if hasattr(form, "get") else "")
    if not action:
        return ""

    order_url = urljoin(source_url, action)
    item_id = clean_recipe_text(item_id)
    if not item_id:
        return order_url

    parsed = urlparse(order_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["iid"] = item_id
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        urlencode(query),
        parsed.fragment,
    ))


def fromtherestaurant_text_without(selector_root, remove_selector):
    if selector_root is None:
        return ""

    clone = BeautifulSoup(str(selector_root), "html.parser")
    for element in clone.select(remove_selector):
        element.decompose()
    return clean_recipe_text(clone.get_text(" ", strip=True))


def extract_fromtherestaurant_menu_sections_from_html(html_text, source_url):
    soup = BeautifulSoup(html_text or "", "html.parser")
    menu_wrap = soup.select_one(".menu-wrap")
    if not menu_wrap:
        return []

    sections = []
    category_nodes = menu_wrap.select(":scope > .menu-item.menu_toggle")
    if not category_nodes:
        category_nodes = menu_wrap.select(".menu-item.menu_toggle")

    for section_index, category in enumerate(category_nodes):
        heading = category.find(["h2", "h3", "h4"])
        section_name = fromtherestaurant_text_without(heading, ".items-in-category-qty")
        if not section_name:
            continue

        toggle_id = clean_recipe_text(category.get("data-toggle") or category.get("aria-controls") or "")
        expand = soup.find(id=toggle_id) if toggle_id else None
        if expand is None:
            expand = category.find_next_sibling(class_="menu-expand")
        if expand is None:
            continue

        items = []
        for item_index, form in enumerate(expand.select("form.fire_submit"), start=1):
            sub_item = form.select_one(".sub-item") or form
            heading = sub_item.find(["h4", "h3", "h2"])
            item_name = fromtherestaurant_text_without(heading, ".price")
            if not item_name:
                continue

            price_el = sub_item.select_one(".price")
            description_el = sub_item.find("p")
            item_id_input = form.find("input", attrs={"name": "iid"})
            item_id = clean_recipe_text(item_id_input.get("value") if item_id_input else "")
            price = clean_menu_price(price_el.get_text(" ", strip=True) if price_el else "")
            description = clean_recipe_text(description_el.get_text(" ", strip=True) if description_el else "")
            order_url = fromtherestaurant_item_order_url(source_url, form, item_id)
            raw_text = " | ".join(
                part
                for part in [section_name, item_name, description, price]
                if part
            )

            items.append({
                "item_name": item_name,
                "menu_section": section_name,
                "section_name": section_name,
                "description": description,
                "item_description": description,
                "price": price,
                "price_text": price,
                "source_url": source_url,
                "menu_order_url": order_url,
                "deep_link_url": order_url,
                "menu_item_id": item_id,
                "item_id": item_id,
                "section_id": clean_recipe_text(category.get("id") or toggle_id or f"section-{section_index + 1}"),
                "menu_section_id": clean_recipe_text(category.get("id") or toggle_id or f"section-{section_index + 1}"),
                "raw_text": raw_text,
                "display_order": item_index,
                "item_display_order": item_index,
            })

        if items:
            sections.append({
                "section_name": section_name,
                "description": "",
                "items": items,
                "display_order": section_index + 1,
            })

    return sections


def extract_structured_menu_items_from_html(html_text, source_url):
    soup = BeautifulSoup(html_text or "", "html.parser")
    sections = []

    fromtherestaurant_sections = extract_fromtherestaurant_menu_sections_from_html(html_text, source_url)
    if fromtherestaurant_sections:
        return fromtherestaurant_sections, "fromtherestaurant_html"

    for script in soup.find_all("script"):
        script_text = script.get_text("\n", strip=True)
        if "getRestaurantMenu_home.action" not in script_text:
            continue
        try:
            payload, _debug = fetch_cartana_menu_payload(source_url, html_text)
            parsed = parse_cartana_menu_sections(payload, source_url)
            if parsed:
                return parsed, "cartana_api"
        except Exception:
            continue

    current_section = None
    for element in soup.find_all(["h2", "h3", "h4", "strong", "b", "li", "div"]):
        text = clean_recipe_text(element.get_text(" ", strip=True))
        if not text or len(text) > 220:
            continue
        classes = " ".join(element.get("class") or []).lower()
        if element.name in {"h2", "h3", "h4"} or "menu-title" in classes or "category" in classes:
            current_section = {"section_name": text, "description": "", "items": []}
            sections.append(current_section)
            continue
        price_match = re.search(r"(?P<name>.+?)\s+\$?(?P<price>\d{1,3}(?:\.\d{2})?)$", text)
        if price_match and current_section is not None:
            current_section["items"].append({
                "item_name": clean_recipe_text(price_match.group("name")),
                "menu_section": current_section["section_name"],
                "description": "",
                "price": clean_menu_price(price_match.group("price")),
                "source_url": source_url,
            })

    sections = [
        section
        for section in sections
        if section.get("items")
    ]
    return sections, "html_heuristic" if sections else ""


def menu_image_vision_enabled():
    return env_flag("OPENAI_MENU_IMAGE_VISION_ENABLED", True)


def menu_image_candidate_limit():
    return max(1, min(20, _safe_int(os.getenv("OPENAI_MENU_IMAGE_MAX_CANDIDATES"), 8)))


def menu_image_max_bytes():
    return max(256_000, min(25_000_000, _safe_int(os.getenv("OPENAI_MENU_IMAGE_MAX_BYTES"), 12_000_000)))


def _first_srcset_url(srcset):
    for candidate in str(srcset or "").split(","):
        url = candidate.strip().split(" ", 1)[0].strip()
        if url:
            return url
    return ""


def _menu_image_dimensions_from_text(*values):
    text = " ".join(str(value or "") for value in values)
    match = re.search(r"(?<!\d)(?P<width>\d{2,5})[xX](?P<height>\d{2,5})(?!\d)", text)
    if not match:
        return 0, 0
    return int(match.group("width")), int(match.group("height"))


def _menu_image_candidate_context(img):
    parts = []
    for element in [img, *list(img.parents)[:4]]:
        if not getattr(element, "attrs", None):
            continue
        parts.extend(str(value or "") for value in (element.get("class") or []))
        parts.append(str(element.get("id") or ""))
    for heading in img.find_all_previous(["h1", "h2", "h3", "h4"], limit=2):
        parts.append(heading.get_text(" ", strip=True))
    return " ".join(part for part in parts if part)


def menu_image_candidates_from_html(html_text, source_url):
    soup = BeautifulSoup(html_text or "", "html.parser")
    candidates = []
    seen = set()
    source_lower = str(source_url or "").lower()

    for img in soup.find_all("img"):
        raw_src = (
            img.get("src")
            or img.get("data-src")
            or img.get("data-lazy-src")
            or img.get("data-original")
            or _first_srcset_url(img.get("srcset"))
            or _first_srcset_url(img.get("data-srcset"))
            or ""
        )
        raw_src = str(raw_src or "").strip()
        if not raw_src or raw_src.startswith("data:image/gif"):
            continue

        image_url = urljoin(source_url, raw_src)
        parsed = urlparse(image_url)
        if not parsed.scheme.startswith("http"):
            continue

        normalized = image_url.split("#", 1)[0]
        if normalized in seen:
            continue
        seen.add(normalized)

        alt = str(img.get("alt") or "")
        title = str(img.get("title") or "")
        width, height = _menu_image_dimensions_from_text(
            img.get("width"),
            img.get("height"),
            img.get("style"),
            raw_src,
            image_url,
        )
        context = _menu_image_candidate_context(img)
        haystack = " ".join([raw_src, image_url, alt, title, context]).lower()

        if any(term in haystack for term in ("logo", "favicon", "iconfont", "socicon", "sprite", "google-map")):
            continue
        if any(term in haystack for term in ("tracking", "analytics", "spacer")):
            continue

        score = 0
        if "menu" in source_lower:
            score += 2
        if any(term in haystack for term in ("menu", "documento", "a4", "gallery", "food", "dish", "restaurant")):
            score += 4
        if width and height:
            area = width * height
            if area >= 360_000:
                score += 3
            elif area >= 90_000:
                score += 1
        if Path(parsed.path).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            score += 1

        if score < 4:
            continue

        candidates.append({
            "url": normalized,
            "raw_src": raw_src,
            "alt": clean_recipe_text(alt),
            "title": clean_recipe_text(title),
            "width": width,
            "height": height,
            "score": score,
        })

    candidates.sort(key=lambda item: item.get("score") or 0, reverse=True)
    return candidates[:menu_image_candidate_limit()]


def download_menu_image_candidate(menu_url, candidate, index, cancellation_check=None):
    run_cancellation_check(cancellation_check)
    image_url = str(candidate.get("url") if isinstance(candidate, dict) else candidate or "").strip()
    if not image_url:
        raise ValueError("Menu image URL is missing.")

    response = requests.get(
        image_url,
        headers={
            **menu_page_request_headers(),
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            "Referer": menu_url,
        },
        timeout=(8, 30),
        stream=True,
    )
    try:
        response.raise_for_status()
        content_type = str(response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        if content_type and not content_type.startswith("image/"):
            raise ValueError(f"Menu image response was not an image: {content_type}")

        suffix = Path(urlparse(image_url).path).suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
            suffix = mimetypes.guess_extension(content_type) or ".jpg"
        image_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_IMAGE_{int(index):02d}{suffix}"
        max_bytes = menu_image_max_bytes()
        total = 0
        with image_path.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=65536):
                run_cancellation_check(cancellation_check)
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"Menu image is larger than {max_bytes} bytes.")
                handle.write(chunk)
        return str(image_path), {
            "url": image_url,
            "path": str(image_path),
            "content_type": content_type,
            "bytes": total,
        }
    finally:
        response.close()


def build_menu_image_sections_prompt(menu_url, image_url="", image_index=1, image_count=1):
    return f"""
Extract visible restaurant menu items from this menu image.

Menu page URL: {menu_url}
Image URL: {image_url}
Image {image_index} of {image_count}

Rules:
- Read only visible menu text in the image.
- Group items under the visible section/category heading when possible.
- Preserve menu item names exactly when readable.
- Preserve visible descriptions and prices when present.
- Include visible section/category headings even when no readable menu items are under that heading yet; use an empty items list for those sections.
- Do not create full recipes in this step.
- Do not include navigation, hours, address, contact info, ads, policies, social links, or decorative text as menu items.
- Return only valid JSON.

Return this JSON shape:
{{
  "menu_sections": [
    {{
      "section_name": "Ceviches",
      "items": [
        {{
          "item_name": "Ceviche Mixto",
          "description": "Visible menu description if present",
          "price": "$18.99"
        }}
      ]
    }}
  ]
}}
"""


def menu_sections_from_vision_payload(payload, source_url, image_url=""):
    payload = payload if isinstance(payload, dict) else {}
    raw_sections = payload.get("menu_sections") or payload.get("sections") or []
    if not isinstance(raw_sections, list):
        return []

    sections = []
    for section_index, section in enumerate(raw_sections):
        if not isinstance(section, dict):
            continue
        section_name = clean_recipe_text(
            section.get("section_name")
            or section.get("name")
            or section.get("title")
            or f"Menu Image Section {section_index + 1}"
        )
        items = []
        raw_items = section.get("items") or section.get("menu_items") or []
        if not isinstance(raw_items, list):
            continue
        for item_index, item in enumerate(raw_items):
            if not isinstance(item, dict):
                continue
            item_name = clean_recipe_text(
                item.get("item_name")
                or item.get("name")
                or item.get("title")
                or item.get("recipe_title")
                or ""
            )
            if not item_name:
                continue
            description = clean_recipe_text(
                item.get("description")
                or item.get("menu_description")
                or item.get("item_description")
                or ""
            )
            price = clean_recipe_text(item.get("price") or item.get("price_text") or "")
            items.append({
                "item_name": item_name,
                "menu_section": section_name,
                "section_name": section_name,
                "description": description,
                "item_description": description,
                "price": price,
                "price_text": price,
                "source_url": source_url,
                "image_url": image_url,
                "raw_text": " | ".join(part for part in [section_name, item_name, description, price] if part),
                "display_order": item_index + 1,
                "item_display_order": item_index + 1,
            })
        if items:
            sections.append({
                "section_name": section_name,
                "description": clean_recipe_text(section.get("description") or ""),
                "items": items,
                "image_url": image_url,
                "display_order": section_index + 1,
            })
        elif section_name:
            sections.append({
                "section_name": section_name,
                "description": clean_recipe_text(section.get("description") or ""),
                "items": [],
                "image_url": image_url,
                "display_order": section_index + 1,
            })
    return sections


def menu_image_vision_retry_config():
    max_retries = _safe_int(
        os.getenv(
            "OPENAI_MENU_IMAGE_VISION_MAX_RETRIES",
            os.getenv("OPENAI_VISION_MAX_RETRIES", str(VISION_MAX_RETRIES)),
        ),
        VISION_MAX_RETRIES,
    )
    retry_delay = _safe_float(
        os.getenv(
            "OPENAI_MENU_IMAGE_VISION_RETRY_DELAY_SECONDS",
            os.getenv("OPENAI_VISION_RETRY_DELAY_SECONDS", str(VISION_RETRY_DELAY_SECONDS)),
        ),
        VISION_RETRY_DELAY_SECONDS,
    )
    return max(0, min(max_retries, 5)), max(0.0, min(retry_delay, 10.0))


def menu_image_vision_result_can_retry(result):
    if not isinstance(result, VisionResult):
        return False
    return str(result.error_code or "").strip() in MENU_IMAGE_VISION_RETRYABLE_ERROR_CODES


def menu_image_partial_import_allowed():
    return env_flag("OPENAI_MENU_IMAGE_ALLOW_PARTIAL_IMPORT", False)


def menu_image_cache_fallback_enabled():
    return env_flag("OPENAI_MENU_IMAGE_USE_CACHE_ON_FAILURE", True)


def menu_image_debug_is_partial_failure(image_debug):
    image_debug = image_debug if isinstance(image_debug, dict) else {}
    if menu_image_partial_import_allowed():
        return False
    status = str(image_debug.get("status") or "").strip().lower()
    images_attempted = int(image_debug.get("images_attempted") or 0)
    images_succeeded = int(image_debug.get("images_succeeded") or 0)
    return status == "partial" and images_attempted > 1 and images_succeeded < images_attempted


def menu_image_failure_records_from_debug(image_debug):
    image_debug = image_debug if isinstance(image_debug, dict) else {}
    failures = []
    for error in image_debug.get("errors") or []:
        if not isinstance(error, dict):
            continue
        image_index = error.get("image_index") or error.get("index") or ""
        image_label = f"menu image {image_index}" if image_index else "menu image"
        error_message = clean_recipe_text(
            error.get("error_message")
            or error.get("technical_message")
            or "Menu image extraction failed."
        )
        failures.append({
            "item_name": image_label,
            "menu_section": "Menu image extraction",
            "image_index": image_index,
            "image_url": error.get("image_url", ""),
            "attempts": error.get("attempts") or 1,
            "error_code": error.get("error_code") or "MENU_IMAGE_EXTRACTION_FAILED",
            "error_message": error_message,
            "technical_message": error.get("technical_message") or error_message,
        })
    return failures


def menu_image_partial_error_message(diagnostics, failures=None):
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    failures = failures if isinstance(failures, list) else []
    attempted = int(diagnostics.get("menu_image_pages_attempted") or 0)
    succeeded = int(diagnostics.get("menu_image_pages_succeeded") or 0)
    found = int(diagnostics.get("menu_items_found") or 0)
    failed = len(failures)
    failed_text = (
        f", but {failed} image page{'' if failed == 1 else 's'} failed"
        if failed
        else ""
    )
    return (
        f"Only {succeeded} of {attempted} menu image page"
        f"{'' if attempted == 1 else 's'} could be read, so the import was stopped "
        "before saving a partial menu. "
        f"{found} menu item{'' if found == 1 else 's'} were found on successful pages"
        f"{failed_text}."
    )


def cached_menu_image_sections_from_raw_response(menu_url, image_url, image_index):
    raw_response_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_IMAGE_{image_index:02d}_VISION_RESPONSE.txt"
    if not raw_response_path.is_file():
        return [], {}
    try:
        payload = json.loads(clean_json_response(raw_response_path.read_text(encoding="utf-8")))
        sections = menu_sections_from_vision_payload(payload, menu_url, image_url=image_url)
    except Exception as exc:
        return [], {
            "source": "raw_response",
            "path": str(raw_response_path),
            "error": str(exc),
            "error_code": type(exc).__name__,
        }
    if not sections:
        return [], {}
    return sections, {
        "source": "raw_response",
        "path": str(raw_response_path),
        "sections_found": len(sections),
        "items_found": len(flatten_menu_sections(sections)),
    }


def cached_menu_image_sections_from_snapshots(menu_url, image_url, image_index=None, max_snapshots=25):
    source_url = canonical_menu_source_url(menu_url)
    target_image_url = clean_recipe_text(image_url)
    if not source_url or not target_image_url:
        return [], {}
    try:
        index_payload = load_snapshot_index()
    except Exception as exc:
        return [], {
            "source": "menu_mega_snapshot",
            "error": str(exc),
            "error_code": type(exc).__name__,
        }

    checked = 0
    for summary in index_payload.get("snapshots") or []:
        if not isinstance(summary, dict):
            continue
        snapshot_source_url = canonical_menu_source_url(
            summary.get("source_url")
            or summary.get("final_url")
            or ""
        )
        if snapshot_source_url != source_url:
            continue
        snapshot_id = clean_recipe_text(summary.get("id") or summary.get("snapshot_id") or "")
        if not snapshot_id:
            continue
        checked += 1
        if checked > max_snapshots:
            break
        record = load_menu_mega_json_snapshot(snapshot_id)
        if not isinstance(record, dict):
            continue
        snapshot_sections = unpack_mega_menu_json_to_sections(
            record.get("menu_mega_json") or {},
            snapshot_id=snapshot_id,
        )
        matched_sections = []
        for section in snapshot_sections:
            if not isinstance(section, dict):
                continue
            matched_items = [
                item
                for item in (section.get("items") or [])
                if isinstance(item, dict)
                and clean_recipe_text(item.get("image_url") or "") == target_image_url
            ]
            if matched_items:
                matched_sections.append({
                    **section,
                    "image_url": target_image_url,
                    "items": matched_items,
                })
        if matched_sections:
            return matched_sections, {
                "source": "menu_mega_snapshot",
                "snapshot_id": snapshot_id,
                "sections_found": len(matched_sections),
                "items_found": len(flatten_menu_sections(matched_sections)),
            }
    return [], {}


def cached_menu_image_section_options_for_candidate(menu_url, image_url, image_index):
    if not menu_image_cache_fallback_enabled():
        return []
    options = []
    for loader in (
        cached_menu_image_sections_from_raw_response,
        cached_menu_image_sections_from_snapshots,
    ):
        sections, cache_debug = loader(menu_url, image_url, image_index)
        if sections:
            cache_debug = {
                **cache_debug,
                "sections_found": len(sections),
                "items_found": len(flatten_menu_sections(sections)),
            }
            options.append((sections, cache_debug))
    return options


def cached_menu_image_sections_for_candidate(menu_url, image_url, image_index):
    options = cached_menu_image_section_options_for_candidate(menu_url, image_url, image_index)
    if not options:
        return [], {}
    return max(
        options,
        key=lambda option: (
            int(option[1].get("items_found") or 0),
            int(option[1].get("sections_found") or 0),
        ),
    )


def richer_cached_menu_image_sections_for_candidate(menu_url, image_url, image_index, current_sections):
    current_sections = current_sections if isinstance(current_sections, list) else []
    current_section_count = len(current_sections)
    current_item_count = len(flatten_menu_sections(current_sections))
    richer_options = []
    for sections, cache_debug in cached_menu_image_section_options_for_candidate(menu_url, image_url, image_index):
        cached_section_count = len(sections)
        cached_item_count = len(flatten_menu_sections(sections))
        if cached_item_count > current_item_count or (
            cached_item_count >= current_item_count
            and cached_section_count > current_section_count
        ):
            richer_options.append((sections, cache_debug))
    if not richer_options:
        return [], {}
    return max(
        richer_options,
        key=lambda option: (
            int(option[1].get("items_found") or 0),
            int(option[1].get("sections_found") or 0),
        ),
    )


def extract_menu_sections_from_image_candidates(menu_url, html_text, progress_callback=None, cancellation_check=None):
    debug = {
        "enabled": menu_image_vision_enabled(),
        "candidates_found": 0,
        "candidates": [],
        "images_attempted": 0,
        "images_succeeded": 0,
        "images_cached": 0,
        "items_found": 0,
        "status": "disabled" if not menu_image_vision_enabled() else "not_attempted",
        "errors": [],
    }
    if not debug["enabled"]:
        return [], debug

    candidates = menu_image_candidates_from_html(html_text, menu_url)
    debug["candidates_found"] = len(candidates)
    debug["candidates"] = [
        {
            "url": candidate.get("url", ""),
            "width": candidate.get("width", 0),
            "height": candidate.get("height", 0),
            "score": candidate.get("score", 0),
        }
        for candidate in candidates
    ]
    if not candidates:
        debug["status"] = "no_candidates"
        return [], debug

    max_retries, retry_delay = menu_image_vision_retry_config()
    debug["vision_max_retries"] = max_retries
    debug["vision_retry_delay_seconds"] = retry_delay

    sections = []
    image_count = len(candidates)
    for index, candidate in enumerate(candidates, start=1):
        run_cancellation_check(cancellation_check)
        image_url = candidate.get("url", "")
        if progress_callback:
            progress_callback(
                "Reading menu images",
                f"Extracting visible menu items from image {index} of {image_count}.",
            )
        try:
            image_path, image_debug = download_menu_image_candidate(
                menu_url,
                candidate,
                index,
                cancellation_check=cancellation_check,
            )
            candidate_debug = (
                debug["candidates"][index - 1]
                if 0 <= index - 1 < len(debug.get("candidates") or [])
                else {}
            )
            if isinstance(candidate_debug, dict):
                candidate_debug["download"] = image_debug
            debug["images_attempted"] += 1
            image_debug["vision_attempts"] = []
            vision_result = None
            for attempt_index in range(max_retries + 1):
                run_cancellation_check(cancellation_check)
                attempt_number = attempt_index + 1
                vision_debug = build_vision_debug(
                    uploaded_file_path=image_path,
                    filename=Path(image_path).name,
                    mime_type=image_debug.get("content_type", ""),
                )
                vision_debug["action"] = "menu-url-image-section-extraction"
                vision_debug["source_menu_url"] = menu_url
                vision_debug["image_url"] = image_url
                vision_debug["image_index"] = index
                vision_debug["image_count"] = image_count
                vision_debug["attempt"] = attempt_number
                vision_debug["max_attempts"] = max_retries + 1
                notify = (lambda message: progress_callback(message, None)) if progress_callback else None
                with adaptive.job_hooks(notify, cancellation_check):
                    vision_result = call_openai_vision_image(
                        image_path,
                        build_menu_image_sections_prompt(menu_url, image_url, index, image_count),
                        "menu-url-image-section-extraction",
                        preferred_model=resolve_menu_model(),
                        debug=vision_debug,
                    )
                attempt_record = vision_result.to_dict()
                if vision_result.model_source == "Smart Adaptive":
                    attempt_record.pop("text", None)
                attempt_record["attempt"] = attempt_number
                attempt_record["max_attempts"] = max_retries + 1
                image_debug["vision_attempts"].append(attempt_record)
                image_debug["vision"] = attempt_record
                if isinstance(candidate_debug, dict):
                    candidate_debug["vision_attempts"] = image_debug["vision_attempts"]
                    candidate_debug["vision"] = attempt_record
                if vision_result.ok:
                    break
                if attempt_index >= max_retries or not menu_image_vision_result_can_retry(vision_result):
                    break
                print(
                    "[Import Menu URL] stage=menu_image_vision_retry "
                    f"image_index={index} attempt={attempt_number} "
                    f"error_code={vision_result.error_code} delay_seconds={retry_delay}"
                )
                if retry_delay:
                    time.sleep(retry_delay)

            if not vision_result.ok:
                cached_sections, cache_debug = cached_menu_image_sections_for_candidate(
                    menu_url,
                    image_url,
                    index,
                )
                if cached_sections:
                    section_count = len(cached_sections)
                    item_count = len(flatten_menu_sections(cached_sections))
                    image_debug["cache"] = cache_debug
                    image_debug["sections_found"] = section_count
                    image_debug["items_found"] = item_count
                    image_debug["cached_response_used"] = True
                    if isinstance(candidate_debug, dict):
                        candidate_debug["cache"] = cache_debug
                        candidate_debug["sections_found"] = section_count
                        candidate_debug["items_found"] = item_count
                        candidate_debug["cached_response_used"] = True
                    sections.extend(cached_sections)
                    debug["images_succeeded"] += 1
                    debug["images_cached"] += 1
                    debug["items_found"] += item_count
                    debug["status"] = "ok"
                    print(
                        "[Import Menu URL] stage=menu_image_cache_used "
                        f"image_index={index} source={cache_debug.get('source', '')} "
                        f"sections={section_count} items={item_count}"
                    )
                    continue
                debug["errors"].append({
                    "image_index": index,
                    "image_url": image_url,
                    "attempts": len(image_debug.get("vision_attempts") or []),
                    "error_code": vision_result.error_code,
                    "error_message": vision_result.error_message,
                    "technical_message": vision_result.technical_message,
                })
                debug["status"] = "partial" if debug["items_found"] else (vision_result.error_code or "vision_failed")
                if vision_result.error_code == "OPENAI_API_KEY_MISSING":
                    break
                continue

            raw_response_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_IMAGE_{index:02d}_VISION_RESPONSE.txt"
            raw_response_path.write_text(vision_result.text, encoding="utf-8")
            payload = json.loads(clean_json_response(vision_result.text))
            image_sections = menu_sections_from_vision_payload(payload, menu_url, image_url=image_url)
            richer_cached_sections, richer_cache_debug = richer_cached_menu_image_sections_for_candidate(
                menu_url,
                image_url,
                index,
                image_sections,
            )
            if richer_cached_sections:
                image_debug["live_sections_found"] = len(image_sections)
                image_debug["live_items_found"] = len(flatten_menu_sections(image_sections))
                image_debug["cache"] = richer_cache_debug
                image_debug["cached_response_used"] = True
                image_debug["cache_replaced_live_response"] = True
                if isinstance(candidate_debug, dict):
                    candidate_debug["live_sections_found"] = image_debug["live_sections_found"]
                    candidate_debug["live_items_found"] = image_debug["live_items_found"]
                    candidate_debug["cache"] = richer_cache_debug
                    candidate_debug["cached_response_used"] = True
                    candidate_debug["cache_replaced_live_response"] = True
                image_sections = richer_cached_sections
                debug["images_cached"] += 1
                print(
                    "[Import Menu URL] stage=menu_image_richer_cache_used "
                    f"image_index={index} source={richer_cache_debug.get('source', '')} "
                    f"sections={len(image_sections)} items={len(flatten_menu_sections(image_sections))}"
                )
            section_count = len(image_sections)
            item_count = len(flatten_menu_sections(image_sections))
            image_debug["sections_found"] = section_count
            image_debug["items_found"] = item_count
            if isinstance(candidate_debug, dict):
                candidate_debug["sections_found"] = section_count
                candidate_debug["items_found"] = item_count
            if section_count:
                sections.extend(image_sections)
                debug["images_succeeded"] += 1
                debug["items_found"] += item_count
                debug["status"] = "ok"
        except Exception as exc:
            if is_job_cancelled_exception(exc) or isinstance(exc, adaptive.ExtractionError):
                raise
            debug["errors"].append({
                "image_url": image_url,
                "error_code": type(exc).__name__,
                "error_message": str(exc),
            })
            if debug["items_found"]:
                debug["status"] = "partial"
            elif debug["status"] in {"not_attempted", "ok"}:
                debug["status"] = "failed"

    if sections and debug["errors"]:
        debug["status"] = "partial"
    elif sections:
        debug["status"] = "ok"
    elif debug["status"] == "not_attempted":
        debug["status"] = "no_items"

    return sections, debug


def build_menu_item_recipe_prompt(menu_url, item, index, total):
    item = item if isinstance(item, dict) else {}
    predicted_equipment = normalize_equipment_prediction_records(item.get("predicted_equipment"))
    predicted_equipment_text = (
        ", ".join(
            clean_recipe_text(equipment.get("name") if isinstance(equipment, dict) else equipment)
            for equipment in predicted_equipment
            if clean_recipe_text(equipment.get("name") if isinstance(equipment, dict) else equipment)
        )
        if predicted_equipment
        else "None"
    )
    return f"""
Infer a practical home-cooking recipe from one restaurant menu item.

This is not the restaurant's exact recipe. Mark the result clearly as AI-inferred.

Menu source URL: {menu_url}
Menu item {index + 1} of {total}
Section/category: {item.get("menu_section") or ""}
Section description: {item.get("section_description") or ""}
Item name: {item.get("item_name") or ""}
Menu description: {item.get("description") or ""}
Price: {item.get("price") or ""}
Spicy flag: {item.get("is_spicy")}
Vegetarian flag: {item.get("is_veggie")}
Predicted equipment hint: {predicted_equipment_text}

Infer:
- servings
- serving basis
- ingredients with plausible restaurant-style quantities
- equipment
- instructions
- prep time and cook time when reasonable
- nutrition estimate if reasonable
- confidence notes when uncertain
- Use the predicted equipment hint only when it fits the inferred home-cooking recipe; revise or omit it when better equipment is implied.
- Mark each ingredient inferred=true unless the menu item title or description explicitly contains that ingredient name.
- Do not generate unusual ingredient names such as potato milk, chicken milk, beef milk, pork milk, onion milk, garlic milk, or pepper milk unless the exact phrase appears in the menu source text.
- If a suspicious ingredient appears, keep it in the recipe and add warning/food_review metadata rather than deleting or silently replacing it.
- For Huancaina-style dishes, food_review correction options should prefer evaporated milk or milk over potato milk unless the menu source text explicitly says potato milk.

Return ONLY valid JSON using this shape:
{{
  "recipe": {{
    "display_name": "{item.get("item_name") or "Menu Item"}",
    "recipe_title": "{item.get("item_name") or "Menu Item"}",
    "recipe_amount": "1 batch",
    "servings": 4,
    "level": "Intermediate",
    "total_time": "45 minutes",
    "prep_time": "15 minutes",
    "inactive_time": "",
    "cook_time": "30 minutes",
    "source_type": "menu_item_inferred",
    "ai_inferred": true,
    "ingredients": [
      {{
        "quantity": "1",
        "unit": "pound",
        "ingredient": "example ingredient",
        "parsed_name": "example ingredient",
        "normalized_name": "example ingredient",
        "preparation": "prepared",
        "original_text": "1 pound example ingredient, prepared",
        "confidence": "medium",
        "inferred": true,
        "warning": "",
        "food_review": {{}}
      }}
    ],
    "equipment": [
      {{"name": "large skillet"}}
    ],
    "instructions": [
      {{
        "step": 1,
        "instruction": "Cook the dish."
      }}
    ],
    "nutrition": {{
      "serving_basis": "per serving (estimated)",
      "calories": null,
      "protein": null,
      "carbohydrates": null,
      "fat": null
    }},
    "extraction_confidence": 0.6,
    "confidence_notes": [
      "AI-inferred from a restaurant menu item, not an exact restaurant recipe."
    ]
  }}
}}
"""


def send_menu_item_recipe_prompt_to_openai(prompt_text, action_name="menu-item-recipe-inference", user_id=None):
    model_resolution = menu_item_recipe_model_resolution()
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        model_resolution.model,
        action_name,
        [
            {
                "role": "system",
                "content": (
                    "You infer practical, clearly labeled AI-inferred recipes from restaurant menu items. "
                    "Return only valid JSON."
                ),
            },
            {
                "role": "user",
                "content": prompt_text,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action={action_name} "
        f"model={resolved_model} model_source={model_resolution.source} "
        f"temperature_included={temperature_included}"
    )
    response = throttled_chat_completion(
        get_openai_client(),
        payload,
        action_name=action_name,
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, action_name, model=resolved_model, user_id=user_id)
    return response.choices[0].message.content


def infer_menu_item_recipe(menu_url, item, index, total, user_id=None):
    model_resolution = menu_item_recipe_model_resolution()
    action_name = "menu-item-recipe-inference"
    try:
        response_text = send_menu_item_recipe_prompt_to_openai(
            build_menu_item_recipe_prompt(menu_url, item, index, total),
            action_name=action_name,
            user_id=user_id,
        )
        payload = json.loads(clean_json_response(response_text))
        recipe = payload.get("recipe") if isinstance(payload, dict) and isinstance(payload.get("recipe"), dict) else payload
        if not isinstance(recipe, dict):
            raise ValueError("Menu item inference did not return a recipe object.")
        return recipe, {
            "ok": True,
            "model": model_resolution.model,
            "model_source": model_resolution.source,
            "raw_response": response_text,
        }
    except Exception as exc:
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
        print(
            "[OpenAI] action=menu-item-recipe-inference_exception "
            f"item={item.get('item_name') if isinstance(item, dict) else ''!r} "
            f"model={model_resolution.model} model_source={model_resolution.source} "
            f"exception_type={type(exc).__name__} error={exc} "
            f"openai_error_code={openai_error_code or 'n/a'} "
            f"openai_error_param={openai_error_param or 'n/a'}"
        )
        return None, {
            "ok": False,
            "item_name": item.get("item_name") if isinstance(item, dict) else "",
            "menu_section": item.get("menu_section") if isinstance(item, dict) else "",
            "error_code": error_code,
            "error_message": error_message or str(exc),
            "technical_message": str(exc),
            "exception_type": type(exc).__name__,
            "openai_error_code": openai_error_code,
            "openai_error_param": openai_error_param,
            "model": model_resolution.model,
            "model_source": model_resolution.source,
        }


def infer_menu_item_recipe_for_worker(menu_url, item, index, total, user_id=None):
    try:
        return infer_menu_item_recipe(menu_url, item, index, total, user_id=user_id)
    except TypeError as exc:
        # Some tests monkeypatch infer_menu_item_recipe with the older 4-arg shape.
        if "user_id" not in str(exc):
            raise
        return infer_menu_item_recipe(menu_url, item, index, total)


def menu_item_id_for_batch(recipe_url, stub, fallback_index=0):
    stub = stub if isinstance(stub, dict) else {}
    metadata = stub.get("source_metadata") if isinstance(stub.get("source_metadata"), dict) else {}
    candidates = [
        stub.get("menu_item_id"),
        metadata.get("menu_item_id"),
        stub.get("item_id"),
        metadata.get("item_id"),
    ]
    for candidate in candidates:
        text = clean_recipe_text(candidate)
        if text:
            return text

    try:
        display_order = int(stub.get("display_order") or metadata.get("display_order") or 0)
    except (TypeError, ValueError):
        display_order = 0
    if display_order > 0:
        return f"menu-item-{display_order:03d}"

    return f"menu-item-{int(fallback_index or 0) + 1:03d}-{safe_filename(recipe_url or 'recipe')[:24]}"


def menu_item_name_is_blank_divider(value):
    text = clean_recipe_text(value)
    if not text:
        return True
    return bool(re.fullmatch(r"[-\u2010-\u2015_\s]+", text))


def menu_batch_item_from_stub(recipe_url, stub, fallback_index=0):
    stub = stub if isinstance(stub, dict) else {}
    item = menu_stub_item_from_recipe(stub)
    item["menu_item_id"] = menu_item_id_for_batch(recipe_url, stub, fallback_index)
    item["recipe_url"] = str(recipe_url or "").strip()
    item["source_menu_url"] = (
        str(stub.get("source_menu_url") or stub.get("menu_source_url") or item.get("source_url") or "").strip()
    )
    item["menu_order_url"] = str(stub.get("menu_order_url") or item.get("menu_order_url") or "").strip()
    item["deep_link_url"] = str(stub.get("deep_link_url") or item.get("deep_link_url") or item["menu_order_url"] or "").strip()
    return item


def compact_menu_batch_item(item):
    item = item if isinstance(item, dict) else {}
    return {
        "menu_item_id": clean_recipe_text(item.get("menu_item_id") or ""),
        "recipe_url": str(item.get("recipe_url") or "").strip(),
        "source_menu_url": str(item.get("source_menu_url") or item.get("source_url") or "").strip(),
        "menu_order_url": str(item.get("menu_order_url") or item.get("deep_link_url") or "").strip(),
        "deep_link_url": str(item.get("deep_link_url") or "").strip(),
        "section": clean_recipe_text(item.get("menu_section") or ""),
        "name": clean_recipe_text(item.get("item_name") or ""),
        "description": clean_recipe_text(item.get("description") or ""),
        "price": clean_recipe_text(item.get("price") or ""),
        "item_type": clean_recipe_text(item.get("item_type") or ""),
        "broad_category": clean_recipe_text(item.get("broad_category") or ""),
        "raw_text": clean_recipe_text(item.get("raw_text") or ""),
        "predicted_equipment": normalize_equipment_prediction_records(item.get("predicted_equipment")),
    }


def menu_inference_batches(entries, min_items=None, max_items=None, target_chars=None):
    default_min_items, default_max_items = menu_item_batch_size_limits()
    if max_items is None:
        max_items = default_max_items
    if min_items is None:
        min_items = min(default_min_items, max_items)
    max_items = max(1, min(50, int(max_items or default_max_items)))
    min_items = max(1, min(max_items, int(min_items or default_min_items)))
    target_chars = target_chars if target_chars is not None else menu_item_batch_target_chars()
    target_chars = max(3000, int(target_chars or menu_item_batch_target_chars()))
    batches = []
    current = []
    current_chars = 0

    for entry in entries or []:
        item = entry.get("menu_item") if isinstance(entry, dict) else {}
        item_chars = len(json.dumps(compact_menu_batch_item(item), ensure_ascii=False))
        should_split = (
            current
            and len(current) >= min_items
            and (
                len(current) >= max_items
                or current_chars + item_chars > target_chars
            )
        )
        if should_split:
            batches.append(current)
            current = []
            current_chars = 0

        current.append(entry)
        current_chars += item_chars

        if len(current) >= max_items:
            batches.append(current)
            current = []
            current_chars = 0

    if current:
        batches.append(current)

    return batches


def build_menu_item_recipe_batch_prompt(entries):
    from PushShoppingList.services.food_question_languages import LANGUAGES

    compact_items = [
        compact_menu_batch_item(entry.get("menu_item") if isinstance(entry, dict) else {})
        for entry in entries or []
    ]
    return f"""
Infer practical home-cooking recipe details from these restaurant menu items.

This is not the restaurant's exact recipe. Mark each result as AI-inferred.

Return ONLY valid JSON. The top-level object must be keyed by menu_item_id.

For each menu_item_id return:
- predicted_ingredients: array of ingredient objects with quantity, unit, ingredient, parsed_name, normalized_name, section, preparation, original_text, confidence, inferred, warning, food_review
- predicted_equipment: array of equipment objects with name
- predicted_instructions: array of instruction objects with step and instruction
- recipe_category: category enum string
- recipe_subcategory: short protein/style/detail string or empty string
- recipe_course: course enum string
- cuisine: cuisine string or Unknown
- inferred_menu_language: code from {", ".join(LANGUAGES)} only if the original menu text clearly
  establishes one language. Otherwise return null. Do not infer staff language from cuisine or a dish name.
- menu_section: exact source menu section
- category_confidence: high, medium, or low
- category_review_required: boolean
- category_prediction_reason: short string
- servings: number or short string
- prep_time: short string
- cook_time: short string
- total_time: short string
- difficulty_level: short string such as easy, medium, or hard
- confidence: number from 0 to 1
- notes: array of short strings explaining uncertainty

Rules:
- Use the existing predicted_equipment only when it fits the inferred recipe.
- Do not return nutrition estimates.
- Do not create PDFs.
- Write complete, ordered home-kitchen steps for the stated yield. Include practical amounts, times and doneness cues.
- Match the menu description, accompaniments and portion size. If the menu lists alternatives, use one consistent version and note the options.
- Check that each measured ingredient is used in the instructions and every ingredient in the steps is listed. For drinks, include the serving volume, ice and preparation method when applicable.
- Skip no items in the response; every provided menu_item_id must have one result.
- If an item is vague, return conservative plausible ingredients/instructions with lower confidence.
- Mark ingredients inferred=true unless the menu title or description explicitly contains that ingredient name.
- Do not generate unusual ingredient names such as potato milk, chicken milk, beef milk, pork milk, onion milk, garlic milk, or pepper milk unless the exact phrase appears in the menu item source text.
- If a suspicious ingredient appears, keep it in the recipe and add warning/food_review metadata rather than deleting or silently replacing it.
- For Huancaina-style dishes, food_review correction options should prefer evaporated milk or milk over potato milk unless the menu item source text explicitly says potato milk.

{MENU_RECIPE_CATEGORY_PREDICTION_RULES}

Menu items:
{json.dumps({"items": compact_items}, ensure_ascii=False)}
"""


def send_menu_item_recipe_batch_prompt_to_openai(
    prompt_text,
    action_name="menu-item-recipe-batch-inference",
    user_id=None,
    model_resolution=None,
):
    model_resolution = model_resolution or menu_item_recipe_model_resolution()
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        model_resolution.model,
        action_name,
        [
            {
                "role": "system",
                "content": (
                    "You infer practical, clearly labeled AI-inferred recipes from restaurant menu items. "
                    "Return only strict valid JSON keyed by menu_item_id."
                ),
            },
            {
                "role": "user",
                "content": prompt_text,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action={action_name} "
        f"model={resolved_model} model_source={model_resolution.source} "
        f"temperature_included={temperature_included} "
        f"timeout_seconds={menu_item_batch_openai_timeout_seconds()}"
    )
    response = throttled_chat_completion(
        openai_client_with_timeout(menu_item_batch_openai_timeout_seconds()),
        payload,
        action_name=action_name,
        model=resolved_model,
        kind="menu",
    )
    record_openai_usage(response, action_name, model=resolved_model, user_id=user_id)
    return response.choices[0].message.content


MENU_BATCH_INFERENCE_RESULT_FIELDS = {
    "predicted_ingredients",
    "ingredients",
    "predicted_equipment",
    "equipment",
    "predicted_instructions",
    "instructions",
    "recipe_category",
    "recipe_subcategory",
    "recipe_course",
    "cuisine",
    "servings",
    "prep_time",
    "cook_time",
    "total_time",
    "difficulty",
    "difficulty_level",
    "confidence",
    "notes",
}


def batch_inference_expected_item_ids(entries):
    ids = []
    for entry in entries or []:
        entry = entry if isinstance(entry, dict) else {}
        menu_item = entry.get("menu_item") if isinstance(entry.get("menu_item"), dict) else {}
        item_id = clean_recipe_text(menu_item.get("menu_item_id") or entry.get("menu_item_id") or "")
        if item_id:
            ids.append(item_id)
    return ids


def batch_inference_value_looks_like_result(value):
    return isinstance(value, dict) and any(key in value for key in MENU_BATCH_INFERENCE_RESULT_FIELDS)


def coerce_single_batch_inference_result(value, expected_ids):
    if len(expected_ids) != 1 or not isinstance(value, dict):
        return None

    if batch_inference_value_looks_like_result(value):
        result = dict(value)
        result.setdefault("menu_item_id", expected_ids[0])
        return result

    for key in ("recipe", "result", "inference", "recipe_inference", "menu_item_recipe"):
        nested = value.get(key)
        if isinstance(nested, dict) and batch_inference_value_looks_like_result(nested):
            result = dict(nested)
            result.setdefault("menu_item_id", expected_ids[0])
            return result

    dict_values = [nested for nested in value.values() if isinstance(nested, dict)]
    if len(dict_values) == 1 and batch_inference_value_looks_like_result(dict_values[0]):
        result = dict(dict_values[0])
        result.setdefault("menu_item_id", expected_ids[0])
        return result

    return None


def _coerce_batch_inference_payload(payload, entries=None):
    if not isinstance(payload, dict):
        return {}
    expected_ids = batch_inference_expected_item_ids(entries)
    candidates = payload.get("items") or payload.get("recipes") or payload.get("recipe_inference") or payload
    if isinstance(candidates, list):
        keyed = {}
        for item in candidates:
            if not isinstance(item, dict):
                continue
            item_id = clean_recipe_text(item.get("menu_item_id") or item.get("id") or "")
            if item_id:
                keyed[item_id] = item
        if not keyed and len(candidates) == 1:
            single = coerce_single_batch_inference_result(candidates[0], expected_ids)
            if single:
                keyed[expected_ids[0]] = single
        return keyed
    if isinstance(candidates, dict):
        single = coerce_single_batch_inference_result(candidates, expected_ids)
        if single:
            return {expected_ids[0]: single}

        keyed = {}
        for key, value in candidates.items():
            if not isinstance(value, dict):
                continue
            item_id = clean_recipe_text(value.get("menu_item_id") or value.get("id") or key)
            if item_id:
                keyed[item_id] = value
        if len(expected_ids) == 1 and expected_ids[0] not in keyed and len(keyed) == 1:
            only_value = next(iter(keyed.values()))
            single = coerce_single_batch_inference_result(only_value, expected_ids)
            if single:
                return {expected_ids[0]: single}
        return keyed
    return {}


def _run_menu_batch_cancellation_check(cancellation_check):
    if cancellation_check:
        cancellation_check()


def _sleep_with_menu_batch_cancellation(delay, cancellation_check=None):
    delay = max(0, float(delay or 0))
    if delay <= 0:
        _run_menu_batch_cancellation_check(cancellation_check)
        return

    if not cancellation_check:
        time.sleep(delay)
        return

    deadline = time.monotonic() + delay
    while True:
        _run_menu_batch_cancellation_check(cancellation_check)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.2, remaining))


def _infer_menu_item_recipe_batch_once(entries, user_id=None, model_resolution=None, cancellation_check=None):
    model_resolution = model_resolution or menu_item_recipe_model_resolution()
    action_name = "menu-item-recipe-batch-inference"
    context = current_job_context()
    job_id = current_job_id()
    batch_index = context.get("batch_index")
    batch_count = context.get("batch_count")
    batch_size = context.get("batch_size") or len(entries or [])
    try:
        _run_menu_batch_cancellation_check(cancellation_check)
        request_started = time.perf_counter()
        print(
            "[Menu Enrichment] "
            f"job_id={job_id or 'n/a'} stage=openai_batch_request_start "
            f"batch={batch_index or 'n/a'}/{batch_count or 'n/a'} size={batch_size} "
            f"model={model_resolution.model}"
        )
        response_text = send_menu_item_recipe_batch_prompt_to_openai(
            build_menu_item_recipe_batch_prompt(entries),
            action_name=action_name,
            user_id=user_id,
            model_resolution=model_resolution,
        )
        _run_menu_batch_cancellation_check(cancellation_check)
        request_elapsed = time.perf_counter() - request_started
        print(
            "[Menu Enrichment] "
            f"job_id={job_id or 'n/a'} stage=openai_batch_request "
            f"batch={batch_index or 'n/a'}/{batch_count or 'n/a'} size={batch_size} "
            f"model={model_resolution.model} elapsed={request_elapsed:.3f}s"
        )
        parse_started = time.perf_counter()
        payload = json.loads(clean_json_response(response_text))
        _run_menu_batch_cancellation_check(cancellation_check)
        items = _coerce_batch_inference_payload(payload, entries)
        if not items:
            raise ValueError("Menu batch inference did not return item results.")
        print(
            "[Menu Enrichment] "
            f"job_id={job_id or 'n/a'} stage=parse_batch "
            f"batch={batch_index or 'n/a'}/{batch_count or 'n/a'} "
            f"items={len(items)} elapsed={time.perf_counter() - parse_started:.3f}s"
        )
        return {
            "ok": True,
            "items": items,
            "model": model_resolution.model,
            "model_source": model_resolution.source,
            "raw_response": response_text,
        }
    except Exception as exc:
        _run_menu_batch_cancellation_check(cancellation_check)
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
        print(
            "[OpenAI] action=menu-item-recipe-batch-inference_exception "
            f"batch_size={len(entries or [])} "
            f"model={model_resolution.model} model_source={model_resolution.source} "
            f"exception_type={type(exc).__name__} error={exc} "
            f"openai_error_code={openai_error_code or 'n/a'} "
            f"openai_error_param={openai_error_param or 'n/a'}"
        )
        return {
            "ok": False,
            "items": {},
            "failures": {},
            "error_code": error_code,
            "error_message": error_message or str(exc),
            "technical_message": str(exc),
            "exception_type": type(exc).__name__,
            "openai_error_code": openai_error_code,
            "openai_error_param": openai_error_param,
            "model": model_resolution.model,
            "model_source": model_resolution.source,
        }


def menu_batch_entry_item_id(entry):
    entry = entry if isinstance(entry, dict) else {}
    menu_item = entry.get("menu_item") if isinstance(entry.get("menu_item"), dict) else {}
    return clean_recipe_text(menu_item.get("menu_item_id") or entry.get("menu_item_id") or "")


def menu_batch_entry_item_name(entry):
    entry = entry if isinstance(entry, dict) else {}
    menu_item = entry.get("menu_item") if isinstance(entry.get("menu_item"), dict) else {}
    stub = entry.get("stub") if isinstance(entry.get("stub"), dict) else {}
    return clean_recipe_text(
        menu_item.get("item_name")
        or stub.get("display_name")
        or stub.get("recipe_title")
        or entry.get("recipe_url")
        or menu_batch_entry_item_id(entry)
    )


def menu_batch_failure_map(entries, batch_result):
    batch_result = batch_result if isinstance(batch_result, dict) else {}
    items = batch_result.get("items") if isinstance(batch_result.get("items"), dict) else {}
    error = (
        batch_result.get("error_message")
        or batch_result.get("error")
        or batch_result.get("technical_message")
        or "Unable to infer this menu item batch."
    )
    failures = {}
    for entry in entries or []:
        item_id = menu_batch_entry_item_id(entry)
        if item_id and isinstance(items.get(item_id), dict):
            continue
        failures[item_id or str(len(failures) + 1)] = {
            "error": error,
            "error_code": batch_result.get("error_code", ""),
            "exception_type": batch_result.get("exception_type", ""),
            "model": batch_result.get("model", ""),
            "model_source": batch_result.get("model_source", ""),
        }
    return failures


def menu_batch_result_can_split(batch_result):
    batch_result = batch_result if isinstance(batch_result, dict) else {}
    error_code = clean_recipe_text(batch_result.get("error_code"))
    exception_type = clean_recipe_text(batch_result.get("exception_type")).lower()
    error_text = clean_recipe_text(
        batch_result.get("technical_message")
        or batch_result.get("error_message")
        or batch_result.get("error")
    ).lower()
    return bool(
        error_code in MENU_ITEM_BATCH_SPLITTABLE_ERROR_CODES
        or exception_type in {"apitimeouterror", "timeouterror", "apiconnectionerror"}
        or "timed out" in error_text
        or "timeout" in error_text
    )


def menu_batch_result_can_retry(batch_result):
    batch_result = batch_result if isinstance(batch_result, dict) else {}
    error_code = clean_recipe_text(batch_result.get("error_code"))
    exception_type = clean_recipe_text(batch_result.get("exception_type")).lower()
    error_text = clean_recipe_text(
        batch_result.get("technical_message")
        or batch_result.get("error_message")
        or batch_result.get("error")
    ).lower()
    return bool(
        menu_batch_result_can_split(batch_result)
        or error_code in MENU_ITEM_BATCH_RETRYABLE_ERROR_CODES
        or exception_type in {"ratelimiterror"}
        or "rate limit" in error_text
        or "temporarily unavailable" in error_text
    )


def menu_item_batch_retry_config():
    try:
        attempts = int(os.getenv("MENU_ITEM_BATCH_INFERENCE_RETRY_ATTEMPTS") or "1")
    except (TypeError, ValueError):
        attempts = 1
    try:
        base_delay = float(os.getenv("MENU_ITEM_BATCH_INFERENCE_RETRY_BACKOFF_SECONDS") or "0.5")
    except (TypeError, ValueError):
        base_delay = 0.5
    try:
        max_delay = float(os.getenv("MENU_ITEM_BATCH_INFERENCE_RETRY_MAX_BACKOFF_SECONDS") or "2")
    except (TypeError, ValueError):
        max_delay = 2
    attempts = max(1, min(5, attempts))
    base_delay = max(0, base_delay)
    max_delay = max(base_delay, max_delay)
    return attempts, base_delay, max_delay


def menu_item_batch_retry_delay(attempt_index, base_delay, max_delay):
    try:
        delay = float(base_delay) * (2 ** max(0, int(attempt_index) - 1))
    except (TypeError, ValueError):
        delay = 0
    return min(max(0, delay), max(0, float(max_delay or 0)))


def menu_item_batch_split_max_depth(model_resolution=None):
    is_fast = getattr(model_resolution, "purpose", "") == "menu_fast_recipe"
    env_name = (
        "MENU_FAST_RECIPE_BATCH_SPLIT_MAX_DEPTH"
        if is_fast
        else "MENU_ITEM_BATCH_INFERENCE_SPLIT_MAX_DEPTH"
    )
    default = 1 if is_fast else 4
    return max(0, min(8, _safe_int(os.getenv(env_name, str(default)), default)))


def call_infer_menu_item_recipe_batch_once(entries, user_id=None, model_resolution=None, cancellation_check=None):
    try:
        return _infer_menu_item_recipe_batch_once(
            entries,
            user_id=user_id,
            model_resolution=model_resolution,
            cancellation_check=cancellation_check,
        )
    except TypeError as exc:
        if "cancellation_check" in str(exc):
            try:
                return _infer_menu_item_recipe_batch_once(
                    entries,
                    user_id=user_id,
                    model_resolution=model_resolution,
                )
            except TypeError as fallback_exc:
                if "model_resolution" not in str(fallback_exc):
                    raise
                return _infer_menu_item_recipe_batch_once(entries, user_id=user_id)
        if "model_resolution" not in str(exc):
            raise
        # Some tests monkeypatch the older 2-arg shape.
        return _infer_menu_item_recipe_batch_once(entries, user_id=user_id)


def infer_menu_item_recipe_batch_once_with_retries(entries, user_id=None, model_resolution=None, cancellation_check=None):
    attempts, base_delay, max_delay = menu_item_batch_retry_config()
    last_result = {}
    for attempt_index in range(1, attempts + 1):
        _run_menu_batch_cancellation_check(cancellation_check)
        result = call_infer_menu_item_recipe_batch_once(
            entries,
            user_id=user_id,
            model_resolution=model_resolution,
            cancellation_check=cancellation_check,
        )
        _run_menu_batch_cancellation_check(cancellation_check)
        last_result = result
        if result.get("ok") or attempt_index >= attempts or not menu_batch_result_can_retry(result):
            return result

        delay = menu_item_batch_retry_delay(attempt_index, base_delay, max_delay)
        failed_names = [
            menu_batch_entry_item_name(entry)
            for entry in entries
            if menu_batch_entry_item_name(entry)
        ]
        print(
            "[OpenAI] action=menu-item-recipe-batch-inference_retry "
            f"batch_size={len(entries or [])} attempt={attempt_index} next_attempt={attempt_index + 1} "
            f"delay_seconds={delay:.2f} error_code={result.get('error_code') or 'n/a'} "
            f"exception_type={result.get('exception_type') or 'n/a'} "
            f"item_names={json.dumps(failed_names[:12], ensure_ascii=True)}"
        )
        if delay > 0:
            _sleep_with_menu_batch_cancellation(delay, cancellation_check)

    return last_result


def log_menu_item_batch_final_failures(entries, batch_result):
    batch_result = batch_result if isinstance(batch_result, dict) else {}
    result_items = batch_result.get("items") if isinstance(batch_result.get("items"), dict) else {}
    failure_names = []
    for entry in entries or []:
        item_id = menu_batch_entry_item_id(entry)
        if item_id and item_id in result_items:
            continue
        name = menu_batch_entry_item_name(entry)
        if name:
            failure_names.append(name)
    if not failure_names:
        return
    print(
        "[OpenAI] action=menu-item-recipe-batch-inference_final_failures "
        f"failed_count={len(failure_names)} "
        f"failed_item_names={json.dumps(failure_names[:40], ensure_ascii=True)} "
        f"error_code={batch_result.get('error_code') or 'n/a'} "
        f"exception_type={batch_result.get('exception_type') or 'n/a'} "
        f"model={batch_result.get('model') or ''}"
    )


def combine_menu_batch_results(results):
    combined_items = {}
    combined_failures = {}
    model = ""
    model_source = ""
    error_messages = []

    for result in results:
        result = result if isinstance(result, dict) else {}
        if not model:
            model = result.get("model", "")
        if not model_source:
            model_source = result.get("model_source", "")
        items = result.get("items") if isinstance(result.get("items"), dict) else {}
        combined_items.update(items)
        failures = result.get("failures") if isinstance(result.get("failures"), dict) else {}
        combined_failures.update(failures)
        if not result.get("ok"):
            error_messages.append(
                result.get("error_message")
                or result.get("error")
                or "Unable to infer part of this menu item batch."
            )

    for item_id in list(combined_failures.keys()):
        if item_id and item_id in combined_items:
            combined_failures.pop(item_id, None)

    return {
        "ok": not combined_failures,
        "items": combined_items,
        "failures": combined_failures,
        "error_message": "; ".join(dict.fromkeys(error_messages)),
        "model": model,
        "model_source": model_source,
    }


def mark_menu_batch_missing_items(entries, result):
    result = result if isinstance(result, dict) else {}
    items = result.get("items") if isinstance(result.get("items"), dict) else {}
    missing_entries = []
    for entry in entries or []:
        item_id = menu_batch_entry_item_id(entry)
        if item_id and item_id in items:
            continue
        missing_entries.append(entry)

    if not missing_entries:
        result.setdefault("failures", {})
        return result

    result["ok"] = False
    result.setdefault("error_code", "OPENAI_INCOMPLETE_RESPONSE")
    result.setdefault("error_message", "Menu batch inference did not return every requested item.")
    result["failures"] = menu_batch_failure_map(entries, result)
    return result


def menu_failed_item_fallback_is_available(primary_model_resolution=None):
    if not menu_failed_item_fallback_enabled():
        return False, OpenAIModelResolution("", "disabled:MENU_FAILED_ITEM_FALLBACK_ENABLED", "menu_failed_item")

    fallback_resolution = menu_failed_item_model_resolution()
    fallback_model = clean_recipe_text(getattr(fallback_resolution, "model", ""))
    if not fallback_model:
        return False, fallback_resolution

    primary_model = clean_recipe_text(
        getattr(primary_model_resolution, "model", "")
        or menu_item_recipe_model_resolution().model
    )
    if primary_model and fallback_model.lower() == primary_model.lower():
        return False, fallback_resolution

    return True, fallback_resolution


def menu_entries_for_failures(entries, failures):
    failures = failures if isinstance(failures, dict) else {}
    failed_ids = {clean_recipe_text(item_id) for item_id in failures.keys() if clean_recipe_text(item_id)}
    if not failed_ids:
        return []
    failed_entries = []
    for entry in entries or []:
        item_id = menu_batch_entry_item_id(entry)
        if item_id in failed_ids:
            failed_entries.append(entry)
    return failed_entries


def chunk_menu_entries(entries, chunk_size):
    chunk_size = max(1, int(chunk_size or 1))
    entries = [entry for entry in entries or [] if isinstance(entry, dict)]
    for index in range(0, len(entries), chunk_size):
        yield entries[index:index + chunk_size]


def retry_menu_batch_failures_with_fallback(entries, result, user_id=None, primary_model_resolution=None, cancellation_check=None):
    _run_menu_batch_cancellation_check(cancellation_check)
    result = result if isinstance(result, dict) else {}
    failures = result.get("failures") if isinstance(result.get("failures"), dict) else {}
    failed_entries = menu_entries_for_failures(entries, failures)
    if not failed_entries:
        return result

    fallback_available, fallback_resolution = menu_failed_item_fallback_is_available(primary_model_resolution)
    if not fallback_available:
        print(
            "[OpenAI] action=menu-item-recipe-failed-item-fallback_skipped "
            f"failed_count={len(failed_entries)} "
            f"primary_model={getattr(primary_model_resolution, 'model', '') or result.get('model') or ''} "
            f"fallback_model={getattr(fallback_resolution, 'model', '') or 'disabled'}"
        )
        return result

    max_items = menu_failed_item_fallback_max_items()
    if max_items and len(failed_entries) > max_items:
        print(
            "[OpenAI] action=menu-item-recipe-failed-item-fallback_skipped "
            f"failed_count={len(failed_entries)} "
            f"max_items={max_items} reason=too_many_failed_items "
            f"primary_model={getattr(primary_model_resolution, 'model', '') or result.get('model') or ''} "
            f"fallback_model={fallback_resolution.model}"
        )
        return result

    failed_names = [
        menu_batch_entry_item_name(entry)
        for entry in failed_entries
        if menu_batch_entry_item_name(entry)
    ]
    print(
        "[OpenAI] action=menu-item-recipe-failed-item-fallback_start "
        f"failed_count={len(failed_entries)} "
        f"primary_model={getattr(primary_model_resolution, 'model', '') or result.get('model') or ''} "
        f"fallback_model={fallback_resolution.model} fallback_source={fallback_resolution.source} "
        f"item_names={json.dumps(failed_names[:20], ensure_ascii=True)}"
    )

    fallback_results = []
    batch_size = menu_failed_item_fallback_batch_size()
    for fallback_index, fallback_entries in enumerate(chunk_menu_entries(failed_entries, batch_size), start=1):
        _run_menu_batch_cancellation_check(cancellation_check)
        print(
            "[OpenAI] action=menu-item-recipe-failed-item-fallback_batch_start "
            f"batch_index={fallback_index} batch_size={len(fallback_entries)} "
            f"fallback_model={fallback_resolution.model}"
        )
        fallback_results.append(
            infer_menu_item_recipe_batch(
                fallback_entries,
                user_id=user_id,
                _depth=1,
                model_resolution=fallback_resolution,
                allow_fallback=False,
                cancellation_check=cancellation_check,
            )
        )
        _run_menu_batch_cancellation_check(cancellation_check)

    fallback_combined = combine_menu_batch_results(fallback_results)
    merged = combine_menu_batch_results([result, fallback_combined])
    merged["fallback_used"] = True
    merged["fallback_model"] = fallback_resolution.model
    merged["fallback_model_source"] = fallback_resolution.source
    merged["primary_model"] = getattr(primary_model_resolution, "model", "") or result.get("model", "")
    print(
        "[OpenAI] action=menu-item-recipe-failed-item-fallback_ready "
        f"fallback_model={fallback_resolution.model} "
        f"resolved_count={len(fallback_combined.get('items') or {})} "
        f"remaining_failed_count={len(merged.get('failures') or {})}"
    )
    return merged


def infer_menu_item_recipe_batch(entries, user_id=None, _depth=0, model_resolution=None, allow_fallback=True, cancellation_check=None):
    entries = [entry for entry in entries or [] if isinstance(entry, dict)]
    model_resolution = model_resolution or menu_item_recipe_model_resolution()
    _run_menu_batch_cancellation_check(cancellation_check)
    if not entries:
        return {
            "ok": True,
            "items": {},
            "failures": {},
            "model": model_resolution.model,
            "model_source": model_resolution.source,
        }

    result = infer_menu_item_recipe_batch_once_with_retries(
        entries,
        user_id=user_id,
        model_resolution=model_resolution,
        cancellation_check=cancellation_check,
    )
    _run_menu_batch_cancellation_check(cancellation_check)
    result = mark_menu_batch_missing_items(entries, result)
    if not result.get("ok") and _depth == 0 and allow_fallback:
        _run_menu_batch_cancellation_check(cancellation_check)
        result = retry_menu_batch_failures_with_fallback(
            entries,
            result,
            user_id=user_id,
            primary_model_resolution=model_resolution,
            cancellation_check=cancellation_check,
        )
        if result.get("fallback_used"):
            if result.get("failures"):
                log_menu_item_batch_final_failures(entries, result)
            return result

    is_failed_item_fallback_run = getattr(model_resolution, "purpose", "") == "menu_failed_item"
    if result.get("ok") or len(entries) <= 1 or is_failed_item_fallback_run or not menu_batch_result_can_split(result):
        if not result.get("ok"):
            result["failures"] = menu_batch_failure_map(entries, result)
            if _depth == 0:
                log_menu_item_batch_final_failures(entries, result)
        else:
            result.setdefault("failures", {})
        return result

    split_max_depth = menu_item_batch_split_max_depth(model_resolution)
    if _depth >= split_max_depth:
        result["failures"] = menu_batch_failure_map(entries, result)
        failed_names = [
            menu_batch_entry_item_name(entry)
            for entry in entries
            if menu_batch_entry_item_name(entry)
        ]
        print(
            "[OpenAI] action=menu-item-recipe-batch-inference_batch_split_skipped "
            f"batch_size={len(entries)} depth={_depth} max_depth={split_max_depth} "
            f"reason=max_depth error_code={result.get('error_code') or 'n/a'} "
            f"exception_type={result.get('exception_type') or 'n/a'} "
            f"model={result.get('model') or getattr(model_resolution, 'model', '') or ''} "
            f"failed_item_names={json.dumps(failed_names[:20], ensure_ascii=True)}"
        )
        if _depth == 0:
            log_menu_item_batch_final_failures(entries, result)
        return result

    midpoint = max(1, len(entries) // 2)
    _run_menu_batch_cancellation_check(cancellation_check)
    print(
        "[OpenAI] action=menu-item-recipe-batch-inference_batch_split "
        f"batch_size={len(entries)} depth={_depth} max_depth={split_max_depth} "
        f"left_size={midpoint} right_size={len(entries) - midpoint} "
        f"error_code={result.get('error_code') or 'n/a'} "
        f"exception_type={result.get('exception_type') or 'n/a'} "
        f"model={result.get('model') or ''}"
    )
    left = infer_menu_item_recipe_batch(
        entries[:midpoint],
        user_id=user_id,
        _depth=_depth + 1,
        model_resolution=model_resolution,
        allow_fallback=allow_fallback,
        cancellation_check=cancellation_check,
    )
    _run_menu_batch_cancellation_check(cancellation_check)
    right = infer_menu_item_recipe_batch(
        entries[midpoint:],
        user_id=user_id,
        _depth=_depth + 1,
        model_resolution=model_resolution,
        allow_fallback=allow_fallback,
        cancellation_check=cancellation_check,
    )
    combined = combine_menu_batch_results([left, right])
    if _depth == 0 and combined.get("failures") and allow_fallback:
        _run_menu_batch_cancellation_check(cancellation_check)
        combined = retry_menu_batch_failures_with_fallback(
            entries,
            combined,
            user_id=user_id,
            primary_model_resolution=model_resolution,
            cancellation_check=cancellation_check,
        )
    if _depth == 0 and combined.get("failures"):
        log_menu_item_batch_final_failures(entries, combined)
    return combined


def menu_item_source_url(
    menu_url,
    title,
    index,
    *,
    menu_item_id="",
    menu_id="",
    menu_section_id="",
):
    base_url = str(menu_url or "").split("#", 1)[0].strip() or "menu-item://uploaded-menu"
    stable_item_id = clean_recipe_text(menu_item_id)
    stable_menu_id = clean_recipe_text(menu_id)
    stable_section_id = clean_recipe_text(menu_section_id)
    if stable_item_id:
        identity_pairs = [("menu_item_id", stable_item_id)]
        if stable_menu_id:
            identity_pairs.append(("menu_id", stable_menu_id))
        if stable_section_id:
            identity_pairs.append(("menu_section_id", stable_section_id))
    else:
        slug = safe_filename(title or f"menu item {index + 1}")[:90]
        identity_pairs = [("menu_item", f"menu-item-{index + 1}-{slug}")]

    parsed = urlparse(base_url)
    if parsed.scheme and parsed.netloc:
        query_pairs = parse_qsl(parsed.query or "", keep_blank_values=True)
        identity_keys = {key.casefold() for key, _value in identity_pairs}
        query_pairs = [
            (key, value)
            for key, value in query_pairs
            if key.casefold() not in identity_keys
        ]
        query_pairs.extend(identity_pairs)
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(query_pairs, doseq=True),
            "",
        ))
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}{urlencode(identity_pairs, doseq=True)}"


RESTAURANT_MENU_ITEM_TEXT_METADATA_FIELDS = (
    "restaurant_name",
    "restaurant_website_url",
    "source_menu_url",
    "restaurant_cuisine_tags",
    "restaurant_phone",
    "restaurant_address",
    "restaurant_hours_text",
    "restaurant_current_status",
    "restaurant_promotions",
)
RESTAURANT_MENU_ITEM_BOOL_METADATA_FIELDS = (
    "restaurant_online_payment_available",
    "restaurant_delivery_available",
)


def menu_item_restaurant_metadata(menu_item):
    menu_item = menu_item if isinstance(menu_item, dict) else {}
    metadata = {}
    for field in RESTAURANT_MENU_ITEM_TEXT_METADATA_FIELDS:
        value = clean_recipe_text(menu_item.get(field) or "")
        if value:
            metadata[field] = value
    for field in RESTAURANT_MENU_ITEM_BOOL_METADATA_FIELDS:
        value = menu_item.get(field)
        if value is not None:
            metadata[field] = value
    return metadata


def apply_menu_item_restaurant_metadata(recipe, menu_item):
    recipe = recipe if isinstance(recipe, dict) else {}
    metadata = menu_item_restaurant_metadata(menu_item)
    for field, value in metadata.items():
        if recipe.get(field) in (None, "", []):
            recipe[field] = value
    source_metadata = recipe.get("source_metadata") if isinstance(recipe.get("source_metadata"), dict) else {}
    recipe["source_metadata"] = {**source_metadata, **metadata}
    return recipe


def _iter_menu_recipe_entries(menu_payload):
    payload = menu_payload if isinstance(menu_payload, dict) else {}
    direct_recipes = payload.get("recipes")
    if isinstance(direct_recipes, list):
        for item in direct_recipes:
            if isinstance(item, dict):
                yield "", item.get("recipe_title") or item.get("display_name") or item.get("item_name") or "", item

    sections = payload.get("menu_sections") or payload.get("sections") or []
    if not isinstance(sections, list):
        return

    for section in sections:
        if not isinstance(section, dict):
            continue
        section_name = clean_recipe_text(
            section.get("section_name")
            or section.get("name")
            or section.get("title")
            or ""
        )
        items = section.get("items") or section.get("menu_items") or []
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            item_name = clean_recipe_text(
                item.get("item_name")
                or item.get("name")
                or item.get("title")
                or ""
            )
            recipe = item.get("recipe") if isinstance(item.get("recipe"), dict) else item
            yield section_name, item_name, recipe


def normalize_menu_item_recipe(recipe, menu_url, section_name, item_name, index, source_name=""):
    recipe = dict(recipe) if isinstance(recipe, dict) else {}
    title = clean_recipe_text(
        recipe.get("recipe_title")
        or recipe.get("display_name")
        or item_name
        or f"Menu Item {index + 1}"
    )
    recipe["recipe_title"] = title
    recipe["display_name"] = clean_recipe_text(recipe.get("display_name") or title)
    recipe["source_type"] = "menu_item_inferred"
    recipe["ai_inferred"] = True
    recipe["menu_source_url"] = str(menu_url or "").strip()
    menu_order_url = clean_recipe_text(recipe.get("menu_order_url") or recipe.get("deep_link_url") or "")
    recipe["menu_order_url"] = menu_order_url
    if menu_order_url and not recipe.get("deep_link_url"):
        recipe["deep_link_url"] = menu_order_url
    recipe["source_display_url"] = (
        recipe.get("source_display_url")
        or menu_order_url
        or str(menu_url or "").strip()
    )
    recipe["menu_section"] = clean_recipe_text(section_name)
    recipe["menu_item_name"] = clean_recipe_text(item_name or title)
    recipe["import_source_name"] = clean_recipe_text(source_name)
    recipe["extraction_method"] = "menu_extract"
    recipe["extraction_mode"] = "menu_extract"
    recipe.setdefault("extraction_confidence", 0.65)
    notes = recipe.get("confidence_notes")
    if not isinstance(notes, list):
        notes = []
    if not notes:
        notes = ["AI-inferred from a restaurant menu item."]
    recipe["confidence_notes"] = notes
    recipe_record_url = clean_recipe_text(recipe.get("recipe_record_url")) or menu_item_source_url(
        menu_url,
        title,
        index,
        menu_item_id=recipe.get("menu_item_id"),
        menu_id=recipe.get("menu_id"),
        menu_section_id=recipe.get("menu_section_id"),
    )
    recipe["recipe_record_url"] = recipe_record_url
    recipe["source_url"] = recipe_record_url
    normalize_extracted_recipe_identity(recipe)
    normalize_extracted_ingredient_fields(recipe)
    normalize_extracted_equipment_fields(recipe)
    return recipe


def attach_menu_item_metadata(recipe, menu_item):
    recipe = recipe if isinstance(recipe, dict) else {}
    menu_item = menu_item if isinstance(menu_item, dict) else {}
    description = clean_recipe_text(menu_item.get("description") or "")
    price = clean_recipe_text(menu_item.get("price") or "")
    section = clean_recipe_text(menu_item.get("menu_section") or "")
    source_menu_url = (
        menu_item.get("source_url")
        or menu_item.get("source_menu_url")
        or recipe.get("source_menu_url")
        or recipe.get("menu_source_url")
        or ""
    )
    raw_menu_order_url = clean_recipe_text(
        menu_item.get("menu_order_url")
        or menu_item.get("deep_link_url")
        or menu_item.get("item_url")
        or recipe.get("menu_order_url")
        or recipe.get("deep_link_url")
        or ""
    )
    menu_order_url = (
        cartana_menu_item_order_url(raw_menu_order_url, menu_item.get("menu_id"), menu_item.get("menu_item_id"))
        or raw_menu_order_url
    )
    if not menu_order_url:
        menu_order_url = menu_item_deep_link(
            source_menu_url,
            menu_item,
        )

    recipe["menu_section"] = recipe.get("menu_section") or section
    recipe["menu_item_name"] = recipe.get("menu_item_name") or clean_recipe_text(menu_item.get("item_name") or "")
    recipe["menu_description"] = description
    recipe["menu_price"] = price
    if menu_order_url:
        recipe["menu_order_url"] = (
            cartana_menu_item_order_url(
                recipe.get("menu_order_url"),
                menu_item.get("menu_id"),
                menu_item.get("menu_item_id"),
            )
            or recipe.get("menu_order_url")
            or menu_order_url
        )
        recipe["deep_link_url"] = (
            cartana_menu_item_order_url(
                recipe.get("deep_link_url"),
                menu_item.get("menu_id"),
                menu_item.get("menu_item_id"),
            )
            or recipe.get("deep_link_url")
            or menu_order_url
        )
    for metadata_field in ("restaurant_id", "menu_id", "menu_section_id", "menu_item_id"):
        metadata_value = clean_recipe_text(menu_item.get(metadata_field) or "")
        if metadata_value:
            recipe[metadata_field] = metadata_value
    recipe["source_metadata"] = {
        **(recipe.get("source_metadata") if isinstance(recipe.get("source_metadata"), dict) else {}),
        "source_type": "restaurant_menu",
        "menu_section": section,
        "menu_item_name": clean_recipe_text(menu_item.get("item_name") or ""),
        "description": description,
        "price": price,
        "menu_order_url": menu_order_url,
        "deep_link_url": menu_order_url,
        "menu_item_id": clean_recipe_text(menu_item.get("menu_item_id") or ""),
        "menu_id": clean_recipe_text(menu_item.get("menu_id") or ""),
        "restaurant_id": clean_recipe_text(menu_item.get("restaurant_id") or ""),
        "menu_section_id": clean_recipe_text(menu_item.get("menu_section_id") or ""),
        "parent_menu_snapshot_id": clean_recipe_text(menu_item.get("parent_menu_snapshot_id") or ""),
        "menu_mega_snapshot_id": clean_recipe_text(menu_item.get("parent_menu_snapshot_id") or ""),
    }
    apply_menu_item_restaurant_metadata(recipe, menu_item)

    if description or price:
        notes = recipe.get("confidence_notes")
        if not isinstance(notes, list):
            notes = []
        detail = "Menu details preserved: "
        detail_parts = []
        if description:
            detail_parts.append(f"description={description}")
        if price:
            detail_parts.append(f"price={price}")
        detail += "; ".join(detail_parts)
        if detail not in notes:
            notes.append(detail)
        recipe["confidence_notes"] = notes

    return recipe


def _normalize_menu_recipe_token(value, default=""):
    text = clean_recipe_text(value or "")
    if not text:
        return default
    return re.sub(r"[\s-]+", "_", text).strip("_")


def _normalize_menu_recipe_category(value):
    category = _normalize_menu_recipe_token(value).upper()
    return category if category in MENU_RECIPE_CATEGORY_VALUES else "MISC"


def _normalize_menu_recipe_course(value):
    course = _normalize_menu_recipe_token(value).lower()
    return course if course in MENU_RECIPE_COURSE_VALUES else "unknown"


def _normalize_menu_recipe_confidence(value):
    confidence = clean_recipe_text(value or "").lower()
    return confidence if confidence in {"high", "medium", "low"} else "low"


def _normalize_menu_recipe_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = clean_recipe_text(value).lower()
    if text in {"1", "true", "yes", "y", "review", "required"}:
        return True
    if text in {"0", "false", "no", "n", "none"}:
        return False
    return bool(default)


def _normalize_menu_ingredient_section(value):
    section = _normalize_menu_recipe_token(value).lower()
    return section if section in MENU_RECIPE_INGREDIENT_SECTION_VALUES else clean_recipe_text(value or "") or "main"


def _menu_recipe_category_metadata(inference, menu_item):
    inference = inference if isinstance(inference, dict) else {}
    menu_item = menu_item if isinstance(menu_item, dict) else {}
    confidence = _normalize_menu_recipe_confidence(inference.get("category_confidence"))
    metadata = {
        "recipe_category": _normalize_menu_recipe_category(inference.get("recipe_category")),
        "recipe_subcategory": clean_recipe_text(inference.get("recipe_subcategory") or ""),
        "recipe_course": _normalize_menu_recipe_course(inference.get("recipe_course")),
        "cuisine": clean_recipe_text(inference.get("cuisine") or "Unknown") or "Unknown",
        "category_confidence": confidence,
        "category_prediction_reason": clean_recipe_text(inference.get("category_prediction_reason") or ""),
        "category_review_required": _normalize_menu_recipe_bool(
            inference.get("category_review_required"),
            default=confidence == "low",
        ),
    }
    if not metadata["category_prediction_reason"]:
        item_name = clean_recipe_text(menu_item.get("item_name") or "")
        section = clean_recipe_text(menu_item.get("menu_section") or "")
        if item_name or section:
            metadata["category_prediction_reason"] = "Category inferred from menu item context."
    return metadata


def _normalize_predicted_ingredients(value):
    from .ingredient_role import explicit, is_optional
    rows = []
    source = value if isinstance(value, list) else []
    for item in source:
        if isinstance(item, dict):
            name = clean_recipe_text(item.get("ingredient") or item.get("name") or item.get("text") or item.get("original_text") or "")
            original_text = clean_recipe_text(item.get("original_text") or item.get("text") or name)
            if not name and not original_text:
                continue
            rows.append({
                **item,
                "quantity": clean_recipe_text(item.get("quantity") or ""),
                "unit": clean_recipe_text(item.get("unit") or ""),
                "ingredient": name or original_text,
                "preparation": clean_recipe_text(item.get("preparation") or ""),
                "original_text": original_text or name,
                "section": _normalize_menu_ingredient_section(explicit(item) or ("optional" if is_optional(item) else "main")),
            })
        else:
            text = clean_recipe_text(item)
            if text:
                rows.append({
                    "quantity": "",
                    "unit": "",
                    "ingredient": text,
                    "preparation": "",
                    "original_text": text,
                    "section": "main",
                })
    return rows


def _normalize_predicted_instructions(value):
    rows = []
    source = value if isinstance(value, list) else []
    for index, item in enumerate(source, start=1):
        if isinstance(item, dict):
            text = clean_recipe_text(
                item.get("instruction")
                or item.get("text")
                or item.get("step_text")
                or item.get("description")
                or ""
            )
            if not text:
                continue
            row = {**item, "instruction": text}
            row.setdefault("step", item.get("step_number") or index)
            rows.append(row)
        else:
            text = clean_recipe_text(item)
            if text:
                rows.append({"step": index, "instruction": text})
    return rows


def _normalize_inference_notes(value):
    if isinstance(value, str):
        value = [value]
    return [
        clean_recipe_text(item)
        for item in (value if isinstance(value, list) else [])
        if clean_recipe_text(item)
    ]


def _normalize_inference_confidence(value):
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, confidence))


def build_menu_batch_inference_result(recipe_url, stub, menu_item, inference, model="", model_source=""):
    recipe_url = str(recipe_url or "").strip()
    stub = stub if isinstance(stub, dict) else {}
    menu_item = menu_item if isinstance(menu_item, dict) else {}
    inference = inference if isinstance(inference, dict) else {}
    source_menu_url = str(
        stub.get("source_menu_url")
        or stub.get("menu_source_url")
        or menu_item.get("source_menu_url")
        or menu_item.get("source_url")
        or ""
    ).strip()
    item_name = clean_recipe_text(menu_item.get("item_name") or stub.get("menu_item_name") or stub.get("recipe_title") or "")
    menu_order_url = clean_recipe_text(
        stub.get("menu_order_url")
        or stub.get("deep_link_url")
        or menu_item.get("menu_order_url")
        or menu_item.get("deep_link_url")
        or ""
    )
    try:
        item_index = max(0, int(stub.get("display_order") or menu_item.get("display_order") or 1) - 1)
    except (TypeError, ValueError):
        item_index = 0

    ingredients = _normalize_predicted_ingredients(
        inference.get("predicted_ingredients")
        or inference.get("ingredients")
    )
    equipment = normalize_equipment_prediction_records(
        inference.get("predicted_equipment")
        or inference.get("equipment")
    )
    instructions = _normalize_predicted_instructions(
        inference.get("predicted_instructions")
        or inference.get("instructions")
    )
    notes = _normalize_inference_notes(inference.get("notes") or inference.get("confidence_notes"))
    confidence = _normalize_inference_confidence(inference.get("confidence"))
    prep_time = clean_recipe_text(inference.get("prep_time") or stub.get("prep_time") or "")
    cook_time = clean_recipe_text(inference.get("cook_time") or stub.get("cook_time") or "")
    total_time = clean_recipe_text(inference.get("total_time") or stub.get("total_time") or "")
    difficulty_level = clean_recipe_text(
        inference.get("difficulty_level")
        or inference.get("difficulty")
        or stub.get("level")
        or stub.get("difficulty_level")
        or ""
    )
    estimated_cost = clean_recipe_text(
        inference.get("estimated_cost")
        or inference.get("cost_estimate")
        or stub.get("estimated_cost")
        or ""
    )
    ai_provider = clean_recipe_text(inference.get("ai_provider") or inference.get("provider") or "")
    ollama_model = clean_recipe_text(inference.get("ollama_model") or "")
    category_metadata = _menu_recipe_category_metadata(inference, menu_item)
    from PushShoppingList.services.food_question_languages import LANGUAGES
    menu_language = clean_recipe_text(inference.get("inferred_menu_language") or "").lower()
    if menu_language in LANGUAGES:
        category_metadata["inferred_menu_language"] = menu_language

    recipe = {
        **stub,
        "display_name": clean_recipe_text(stub.get("display_name") or item_name or recipe_url),
        "recipe_title": clean_recipe_text(stub.get("recipe_title") or item_name or recipe_url),
        "recipe_amount": clean_recipe_text(stub.get("recipe_amount") or "1 batch"),
        "servings": inference.get("servings") or stub.get("servings") or None,
        "prep_time": prep_time,
        "cook_time": cook_time,
        "total_time": total_time,
        "level": difficulty_level or clean_recipe_text(stub.get("level") or ""),
        "estimated_cost": estimated_cost,
        "source_type": "menu_item_inferred",
        "ai_inferred": True,
        "needs_ai_recipe": False,
        "recipe_status": "generated",
        "ingredients": ingredients,
        "equipment": equipment,
        "instructions": instructions,
        "source_url": recipe_url,
        "recipe_record_url": recipe_url,
        "source_menu_url": source_menu_url,
        "menu_source_url": source_menu_url,
        "source_display_url": stub.get("source_display_url") or menu_order_url or source_menu_url,
        "menu_order_url": menu_order_url,
        "deep_link_url": menu_order_url,
        "menu_section": stub.get("menu_section") or menu_item.get("menu_section") or "",
        "section_name": stub.get("section_name") or menu_item.get("menu_section") or "",
        "menu_item_name": stub.get("menu_item_name") or item_name,
        "item_name": stub.get("item_name") or item_name,
        "menu_description": stub.get("menu_description") or menu_item.get("description") or "",
        "item_description": stub.get("item_description") or menu_item.get("description") or "",
        "description": stub.get("description") or menu_item.get("description") or "",
        "menu_price": stub.get("menu_price") or menu_item.get("price") or "",
        "price": stub.get("price") or menu_item.get("price") or "",
        "menu_item_id": menu_item.get("menu_item_id") or stub.get("menu_item_id") or "",
        "model": model or resolve_menu_model(),
        "model_used": model or resolve_menu_model(),
        "model_source": model_source or resolve_menu_model_source(),
        "extraction_confidence": confidence if confidence is not None else stub.get("extraction_confidence"),
        **category_metadata,
        "confidence_notes": notes or [
            "AI-inferred from a restaurant menu item, not an exact restaurant recipe.",
        ],
    }
    if ai_provider:
        recipe["ai_provider"] = ai_provider
    if ollama_model:
        recipe["ollama_model"] = ollama_model
    recipe = attach_menu_item_metadata(recipe, menu_item)
    recipe["recipe_record_url"] = recipe_url
    recipe["source_url"] = recipe_url
    recipe["recipe_inference"] = {
        **default_recipe_inference(),
        **(stub.get("recipe_inference") if isinstance(stub.get("recipe_inference"), dict) else {}),
        "status": "generated",
        "ingredients": ingredients,
        "equipment": equipment,
        "instructions": instructions,
        "servings": recipe.get("servings"),
        "prep_time": prep_time,
        "cook_time": cook_time,
        "total_time": total_time,
        "difficulty_level": difficulty_level,
        "estimated_cost": estimated_cost,
        "ai_provider": ai_provider or None,
        "ollama_model": ollama_model or None,
        "fallback_used": bool(inference.get("fallback_used")),
        "fallback_reason": clean_recipe_text(inference.get("fallback_reason") or ""),
        "confidence": confidence,
        "model": model or resolve_menu_model(),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "notes": notes,
        "category_metadata": category_metadata,
    }
    recipe["nutrition_inference"] = {
        **default_nutrition_inference(),
        **(stub.get("nutrition_inference") if isinstance(stub.get("nutrition_inference"), dict) else {}),
    }
    recipe["pdf_generation"] = {
        **default_pdf_generation(),
        **(stub.get("pdf_generation") if isinstance(stub.get("pdf_generation"), dict) else {}),
    }
    normalized = normalize_menu_item_recipe(
        recipe,
        source_menu_url,
        recipe.get("menu_section", ""),
        recipe.get("menu_item_name", ""),
        item_index,
        source_name=stub.get("import_source_name") or source_menu_url,
    )
    normalized["source_url"] = recipe_url
    normalized["recipe_record_url"] = recipe_url
    normalized["source_display_url"] = recipe.get("source_display_url") or source_menu_url
    normalized["menu_order_url"] = recipe.get("menu_order_url") or ""
    normalized["deep_link_url"] = recipe.get("deep_link_url") or recipe.get("menu_order_url") or ""
    normalized["needs_ai_recipe"] = False
    normalized["recipe_status"] = "generated"
    normalized["recipe_inference"] = recipe["recipe_inference"]
    normalized["nutrition_inference"] = recipe["nutrition_inference"]
    normalized["pdf_generation"] = recipe["pdf_generation"]
    clear_menu_import_failure_metadata(normalized)
    normalize_extracted_recipe_identity(normalized)
    normalize_extracted_ingredient_fields(normalized)
    normalize_extracted_equipment_fields(normalized)
    result = build_extract_result(recipe_url, normalized, "menu_batch_inference")
    result.update({
        "ok": True,
        "success": True,
        "source_url": recipe_url,
        "recipe_url": recipe_url,
        "source_menu_url": source_menu_url,
        "menu_source_url": source_menu_url,
        "menu_order_url": normalized.get("menu_order_url", ""),
        "deep_link_url": normalized.get("deep_link_url", ""),
        "menu_section": normalized.get("menu_section", ""),
        "menu_item_name": normalized.get("menu_item_name", ""),
        "menu_description": normalized.get("menu_description", ""),
        "menu_price": normalized.get("menu_price", ""),
        "menu_item_id": normalized.get("menu_item_id", ""),
        "source_type": "menu_item_inferred",
        "ai_inferred": True,
        "needs_ai_recipe": False,
        "recipe_status": "generated",
        "model": normalized.get("model", ""),
        "model_used": normalized.get("model_used", ""),
        "model_source": normalized.get("model_source", ""),
        "estimated_cost": normalized.get("estimated_cost", ""),
        "ai_provider": normalized.get("ai_provider", ""),
        "ollama_model": normalized.get("ollama_model", ""),
        "raw": normalized,
        "inference": inference,
        **{
            field: normalized.get(field)
            for field in MENU_RECIPE_CATEGORY_METADATA_FIELDS
        },
    })
    return result


def save_menu_batch_inference_results(results, cancellation_check=None):
    results = results if isinstance(results, list) else []
    statuses = []
    for result in results:
        if cancellation_check:
            cancellation_check()
        result = result if isinstance(result, dict) else {}
        recipe_url = str(result.get("recipe_url") or result.get("source_url") or "").strip()
        recipe_name = str(result.get("display_name") or result.get("recipe_title") or recipe_url).strip()
        raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
        if not recipe_url or not raw:
            statuses.append({
                "ok": False,
                "recipe_url": recipe_url,
                "recipe_name": recipe_name,
                "error": "Prepared menu recipe result is missing saved JSON data.",
            })
            continue
        try:
            json_path = save_extracted_recipe_json(recipe_url, raw)
        except Exception as exc:
            statuses.append({
                "ok": False,
                "recipe_url": recipe_url,
                "recipe_name": recipe_name,
                "error": str(exc) or "Unable to save predicted recipe.",
                "exception_type": type(exc).__name__,
            })
            continue
        statuses.append({
            "ok": True,
            "recipe_url": recipe_url,
            "recipe_name": recipe_name,
            "json_path": str(json_path),
            "result": result,
        })
        if cancellation_check:
            cancellation_check()
    return statuses


def apply_menu_batch_inference_to_stub(recipe_url, stub, menu_item, inference, model="", model_source=""):
    result = build_menu_batch_inference_result(
        recipe_url,
        stub,
        menu_item,
        inference,
        model=model,
        model_source=model_source,
    )
    save_statuses = save_menu_batch_inference_results([result])
    save_status = save_statuses[0] if save_statuses else {}
    if not save_status.get("ok"):
        return {
            "ok": False,
            "success": False,
            "source_url": result.get("source_url") or recipe_url,
            "recipe_url": result.get("recipe_url") or recipe_url,
            "display_name": result.get("display_name") or result.get("recipe_title") or recipe_url,
            "recipe_title": result.get("recipe_title") or result.get("display_name") or recipe_url,
            "error": save_status.get("error") or "Unable to save predicted recipe.",
        }
    return result


def menu_cleanup_enabled():
    return str(os.getenv("OPENAI_MENU_CLEANUP_ENABLED", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def menu_cleanup_model_resolution():
    return resolve_openai_model("menu_cleanup")


def compact_menu_items_for_cleanup(sections):
    compact_items = []
    display_order = 0

    for section in sections or []:
        if not isinstance(section, dict):
            continue
        section_name = clean_recipe_text(section.get("section_name") or "")
        for item in section.get("items") or []:
            if not isinstance(item, dict):
                continue
            compact_items.append({
                "index": display_order,
                "section_name": section_name or clean_recipe_text(item.get("menu_section") or ""),
                "item_name": clean_recipe_text(item.get("item_name") or ""),
                "item_description": clean_recipe_text(item.get("description") or item.get("item_description") or ""),
                "price": clean_recipe_text(item.get("price") or ""),
                "menu_item_id": clean_recipe_text(item.get("menu_item_id") or ""),
            })
            display_order += 1

    return compact_items


def build_menu_cleanup_prompt(sections):
    compact_items = compact_menu_items_for_cleanup(sections)
    return f"""
Normalize this restaurant menu item list. Do not create recipes.

Return only valid JSON with this shape:
{{
  "items": [
    {{
      "index": 0,
      "normalized_item_name": "Pad Thai",
      "normalized_section_name": "Noodles",
      "item_type": "food",
      "broad_category": "noodles",
      "duplicate_of_index": null,
      "should_create_recipe": true,
      "skip_reason": "",
      "predicted_equipment": [
        {{"name": "wok", "category": "cookware", "confidence": 0.7}}
      ]
    }}
  ]
}}

Rules:
- Classify item_type as food, drink, modifier, add-on, or unknown.
- Set should_create_recipe false for modifiers, add-ons, duplicated variants, policies, and non-menu text.
- For real food items, predict 1-6 likely home-cooking equipment records from only the item name, section, and menu description.
- Keep predicted_equipment broad and practical, such as skillet, wok, saucepan, mixing bowl, chef knife, baking sheet, blender, grill, or tongs.
- Return predicted_equipment [] for duplicate, modifier, add-on, policy, or non-menu items.
- Do not infer ingredients, instructions, nutrition, PDFs, or cooking steps.

Menu items:
{json.dumps({"items": compact_items}, ensure_ascii=False)}
"""


def send_menu_cleanup_prompt_to_openai(prompt_text, action_name="menu-cleanup"):
    model_resolution = menu_cleanup_model_resolution()
    payload, temperature_included, resolved_model = build_openai_chat_payload(
        model_resolution.model,
        action_name,
        [
            {
                "role": "system",
                "content": (
                    "You normalize restaurant menu item metadata and predict likely equipment. "
                    "Return only compact valid JSON and never generate recipes."
                ),
            },
            {
                "role": "user",
                "content": prompt_text,
            },
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    print(
        f"[OpenAI] action={action_name} "
        f"model={resolved_model} model_source={model_resolution.source} "
        f"temperature_included={temperature_included} "
        f"timeout_seconds={menu_cleanup_openai_timeout_seconds()}"
    )
    response = throttled_chat_completion(
        openai_client_with_timeout(menu_cleanup_openai_timeout_seconds()),
        payload,
        action_name=action_name,
        model=resolved_model,
        kind="menu_cleanup",
    )
    record_openai_usage(response, action_name, model=resolved_model)
    usage = getattr(response, "usage", None)
    usage_payload = {
        "prompt_tokens": getattr(usage, "prompt_tokens", None),
        "completion_tokens": getattr(usage, "completion_tokens", None),
        "total_tokens": getattr(usage, "total_tokens", None),
    }
    return response.choices[0].message.content, {
        "ok": True,
        "model": resolved_model,
        "model_source": model_resolution.source,
        "usage": {
            key: value
            for key, value in usage_payload.items()
            if value is not None
        },
        "raw_response": response.choices[0].message.content,
    }


def apply_menu_cleanup_to_sections(sections, cleanup_payload):
    cleanup_payload = cleanup_payload if isinstance(cleanup_payload, dict) else {}
    cleanup_items = cleanup_payload.get("items") if isinstance(cleanup_payload.get("items"), list) else []
    cleanup_by_index = {}

    for item in cleanup_items:
        if not isinstance(item, dict):
            continue
        try:
            cleanup_by_index[int(item.get("index"))] = item
        except (TypeError, ValueError):
            continue

    updated_sections = []
    display_order = 0

    for section in sections or []:
        if not isinstance(section, dict):
            continue
        next_section = {
            **section,
            "items": [],
        }
        for item in section.get("items") or []:
            if not isinstance(item, dict):
                continue
            cleanup = cleanup_by_index.get(display_order, {})
            normalized_section = clean_recipe_text(
                cleanup.get("normalized_section_name")
                or cleanup.get("section_name")
                or section.get("section_name")
                or item.get("menu_section")
                or ""
            )
            normalized_name = clean_recipe_text(
                cleanup.get("normalized_item_name")
                or cleanup.get("item_name")
                or item.get("item_name")
                or ""
            )
            predicted_equipment = normalize_equipment_prediction_records(
                cleanup.get("predicted_equipment")
                or cleanup.get("equipment")
            )
            recipe_inference = {
                **default_recipe_inference(),
                **(item.get("recipe_inference") if isinstance(item.get("recipe_inference"), dict) else {}),
            }
            if predicted_equipment:
                if recipe_inference.get("status") in (None, "", "not_generated"):
                    recipe_inference["status"] = "equipment_predicted"
                recipe_inference["equipment"] = predicted_equipment
                notes = recipe_inference.get("notes") if isinstance(recipe_inference.get("notes"), list) else []
                note = "Equipment predicted from menu item metadata during cleanup."
                if note not in notes:
                    notes.append(note)
                recipe_inference["notes"] = notes
            next_item = {
                **item,
                "display_order": display_order + 1,
                "menu_section": normalized_section,
                "section_name": normalized_section,
                "item_name": normalized_name,
                "original_item_name": clean_recipe_text(item.get("item_name") or ""),
                "original_section_name": clean_recipe_text(section.get("section_name") or item.get("menu_section") or ""),
                "item_type": clean_recipe_text(cleanup.get("item_type") or item.get("item_type") or "unknown").lower(),
                "broad_category": clean_recipe_text(cleanup.get("broad_category") or item.get("broad_category") or ""),
                "should_create_recipe": bool(cleanup.get("should_create_recipe", True)),
                "skip_reason": clean_recipe_text(cleanup.get("skip_reason") or ""),
                "predicted_equipment": predicted_equipment,
                "recipe_inference": recipe_inference,
            }
            if cleanup.get("duplicate_of_index") not in (None, ""):
                next_item["duplicate_of_index"] = cleanup.get("duplicate_of_index")
            next_section["items"].append(next_item)
            display_order += 1
        if next_section["items"]:
            next_section["section_name"] = clean_recipe_text(
                next_section["items"][0].get("menu_section")
                or next_section.get("section_name")
                or ""
            )
        updated_sections.append(next_section)

    return updated_sections


def maybe_cleanup_menu_sections(sections, progress_callback=None, cancellation_check=None):
    model_resolution = menu_cleanup_model_resolution()
    debug = {
        "enabled": menu_cleanup_enabled(),
        "model": model_resolution.model,
        "model_source": model_resolution.source,
        "openai_calls_used": 0,
        "estimated_token_usage": {},
    }

    if not debug["enabled"]:
        if progress_callback:
            progress_callback(
                "Optional AI cleanup",
                "Skipped. Set OPENAI_MENU_CLEANUP_ENABLED=true to run one low-cost cleanup call.",
            )
        return sections, debug

    run_cancellation_check(cancellation_check)
    if progress_callback:
        progress_callback(
            "Optional AI cleanup",
            (
                "Normalizing menu item names and predicting equipment with "
                f"{model_resolution.model} via {OPENAI_MENU_CLEANUP_MODEL_ENV_VAR}."
            ),
        )

    try:
        response_text, call_debug = send_menu_cleanup_prompt_to_openai(build_menu_cleanup_prompt(sections))
        payload = json.loads(clean_json_response(response_text))
        run_cancellation_check(cancellation_check)
        debug.update({
            **call_debug,
            "openai_calls_used": 1,
            "estimated_token_usage": call_debug.get("usage", {}),
        })
        return apply_menu_cleanup_to_sections(sections, payload), debug
    except Exception as exc:
        debug.update({
            "ok": False,
            "error": str(exc),
            "openai_calls_used": 1,
        })
        print(f"[recipe_import] action=menu_cleanup_failed error={exc}")
        return sections, debug


def menu_item_raw_text(item):
    item = item if isinstance(item, dict) else {}
    parts = [
        clean_recipe_text(item.get("menu_section") or item.get("section_name") or ""),
        clean_recipe_text(item.get("item_name") or ""),
        clean_recipe_text(item.get("description") or item.get("item_description") or ""),
        clean_recipe_text(item.get("price_text") or item.get("price") or ""),
    ]
    return " | ".join(part for part in parts if part)


def menu_item_deep_link(menu_url, item):
    item = item if isinstance(item, dict) else {}
    explicit = clean_recipe_text(item.get("menu_order_url") or item.get("deep_link_url") or item.get("item_url") or "")
    if explicit:
        return cartana_menu_item_order_url(explicit, item.get("menu_id"), item.get("menu_item_id")) or explicit
    item_id = clean_recipe_text(item.get("menu_item_id") or "")
    if not item_id:
        return ""
    cartana_order_url = cartana_menu_item_order_url(menu_url, item.get("menu_id"), item_id)
    if cartana_order_url:
        return cartana_order_url
    base_url = str(menu_url or "").split("#", 1)[0].strip()
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}menu_item_id={quote(item_id)}"


def normalize_menu_item_stub(menu_url, menu_item, index, source_name=""):
    menu_item = menu_item if isinstance(menu_item, dict) else {}
    title = clean_recipe_text(menu_item.get("item_name") or f"Menu Item {index + 1}")
    section_name = clean_recipe_text(menu_item.get("menu_section") or menu_item.get("section_name") or "")
    description = clean_recipe_text(menu_item.get("description") or menu_item.get("item_description") or "")
    price = clean_recipe_text(menu_item.get("price_text") or menu_item.get("price") or "")
    recipe_url = menu_item_source_url(
        menu_url,
        title,
        index,
        menu_item_id=menu_item.get("menu_item_id"),
        menu_id=menu_item.get("menu_id"),
        menu_section_id=menu_item.get("menu_section_id") or menu_item.get("section_id"),
    )
    deep_link_url = menu_item_deep_link(menu_url, menu_item)
    menu_order_url = clean_recipe_text(menu_item.get("menu_order_url") or deep_link_url)
    raw_text = clean_recipe_text(menu_item.get("raw_text") or menu_item_raw_text(menu_item))
    parent_snapshot_id = clean_recipe_text(
        menu_item.get("parent_menu_snapshot_id")
        or menu_item.get("menu_mega_snapshot_id")
        or menu_item.get("menu_snapshot_id")
        or ""
    )
    section_id = clean_recipe_text(menu_item.get("section_id") or menu_item.get("menu_section_id") or "")
    section_display_order = menu_item.get("section_display_order")
    item_display_order = menu_item.get("item_display_order") or menu_item.get("display_order") or index + 1
    source_recipe_inference = (
        menu_item.get("recipe_inference")
        if isinstance(menu_item.get("recipe_inference"), dict)
        else {}
    )
    predicted_equipment = normalize_equipment_prediction_records(
        menu_item.get("predicted_equipment")
        or source_recipe_inference.get("equipment")
    )
    recipe_inference = {
        **default_recipe_inference(),
        **source_recipe_inference,
    }
    if predicted_equipment:
        recipe_inference["equipment"] = predicted_equipment
        if recipe_inference.get("status") in (None, "", "not_generated"):
            recipe_inference["status"] = "equipment_predicted"
        notes = recipe_inference.get("notes") if isinstance(recipe_inference.get("notes"), list) else []
        note = "Equipment predicted from menu item metadata during cleanup."
        if note not in notes:
            notes.append(note)
        recipe_inference["notes"] = notes

    recipe = {
        "display_name": title,
        "recipe_title": title,
        "recipe_amount": "1 menu item",
        "servings": "",
        "level": "",
        "total_time": "",
        "prep_time": "",
        "inactive_time": "",
        "cook_time": "",
        "source_type": "menu_item_inferred",
        "source_import_type": "menu_url_import",
        "ai_inferred": True,
        "needs_ai_recipe": True,
        "recipe_status": "stub",
        "import_status": "imported_basic",
        "basic_import_status": "imported_basic",
        "ingredients": [],
        "equipment": predicted_equipment,
        "instructions": [],
        "nutrition": {},
        "recipe_inference": recipe_inference,
        "nutrition_inference": default_nutrition_inference(),
        "pdf_generation": default_pdf_generation(),
        "source_url": recipe_url,
        "recipe_record_url": recipe_url,
        "source_menu_url": str(menu_url or "").strip(),
        "menu_source_url": str(menu_url or "").strip(),
        "source_display_url": menu_order_url or str(menu_url or "").strip(),
        "menu_order_url": menu_order_url,
        "deep_link_url": deep_link_url,
        "menu_section": section_name,
        "section_name": section_name,
        "menu_item_name": title,
        "item_name": title,
        "menu_description": description,
        "item_description": description,
        "description": description,
        "menu_price": price,
        "price": price,
        "raw_text": raw_text,
        "raw_html": str(menu_item.get("raw_html") or ""),
        "display_order": int(menu_item.get("display_order") or index + 1),
        "section_id": section_id,
        "section_display_order": section_display_order,
        "item_display_order": item_display_order,
        "parent_menu_snapshot_id": parent_snapshot_id,
        "menu_mega_snapshot_id": parent_snapshot_id,
        "item_type": clean_recipe_text(menu_item.get("item_type") or "unknown").lower(),
        "broad_category": clean_recipe_text(menu_item.get("broad_category") or ""),
        "normalized_name": clean_recipe_text(menu_item.get("item_name") or title),
        "normalized_section_name": clean_recipe_text(menu_item.get("menu_section") or section_name),
        "original_item_name": clean_recipe_text(menu_item.get("original_item_name") or title),
        "original_section_name": clean_recipe_text(menu_item.get("original_section_name") or section_name),
        "duplicate_group_id": clean_recipe_text(menu_item.get("duplicate_group_id") or ""),
        "cleanup_confidence": menu_item.get("cleanup_confidence"),
        "cleanup_notes": menu_item.get("cleanup_notes") if isinstance(menu_item.get("cleanup_notes"), list) else [],
        "tags": menu_item.get("tags") if isinstance(menu_item.get("tags"), list) else [],
        "options": menu_item.get("options") if isinstance(menu_item.get("options"), list) else [],
        "modifiers": menu_item.get("modifiers") if isinstance(menu_item.get("modifiers"), list) else [],
        "image_url": clean_recipe_text(menu_item.get("image_url") or ""),
        "import_source_name": clean_recipe_text(source_name),
        "extraction_method": "menu_stub",
        "extraction_mode": "menu_stub",
        "extraction_confidence": None,
        "confidence_notes": [
            "Menu item imported as a lightweight AI-inferred shell. Recipe details not generated yet.",
        ],
    }
    apply_menu_item_restaurant_metadata(recipe, menu_item)

    for metadata_field in ("restaurant_id", "menu_id", "menu_section_id", "menu_item_id"):
        metadata_value = clean_recipe_text(menu_item.get(metadata_field) or "")
        if metadata_value:
            recipe[metadata_field] = metadata_value

    recipe["source_metadata"] = {
        **(recipe.get("source_metadata") if isinstance(recipe.get("source_metadata"), dict) else {}),
        "source_type": "restaurant_menu",
        "source_import_type": "menu_url_import",
        "source_url": recipe_url,
        "source_menu_url": str(menu_url or "").strip(),
        "menu_order_url": menu_order_url,
        "deep_link_url": deep_link_url,
        "menu_section": section_name,
        "menu_item_name": title,
        "description": description,
        "price": price,
        "raw_text": raw_text,
        "display_order": recipe["display_order"],
        "section_id": section_id,
        "section_display_order": section_display_order,
        "item_display_order": item_display_order,
        "parent_menu_snapshot_id": parent_snapshot_id,
        "menu_mega_snapshot_id": parent_snapshot_id,
        "menu_item_id": clean_recipe_text(menu_item.get("menu_item_id") or ""),
        "menu_id": clean_recipe_text(menu_item.get("menu_id") or ""),
        "restaurant_id": clean_recipe_text(menu_item.get("restaurant_id") or ""),
        "menu_section_id": clean_recipe_text(menu_item.get("menu_section_id") or ""),
        "item_type": recipe["item_type"],
        "broad_category": recipe["broad_category"],
        "normalized_name": recipe["normalized_name"],
        "normalized_section_name": recipe["normalized_section_name"],
        "original_item_name": recipe["original_item_name"],
        "original_section_name": recipe["original_section_name"],
        "duplicate_group_id": recipe["duplicate_group_id"],
        "cleanup_confidence": recipe["cleanup_confidence"],
        "cleanup_notes": recipe["cleanup_notes"],
        "predicted_equipment": predicted_equipment,
        "import_status": "imported_basic",
        "basic_import_status": "imported_basic",
        "tags": recipe["tags"],
        "options": recipe["options"],
        "modifiers": recipe["modifiers"],
        "image_url": recipe["image_url"],
    }
    normalize_extracted_recipe_identity(recipe)
    return recipe


def menu_item_should_skip_stub(item):
    item = item if isinstance(item, dict) else {}
    if menu_item_name_is_blank_divider(item.get("item_name") or item.get("name") or item.get("title") or ""):
        return True, "blank_divider"
    if item.get("duplicate_of_index") not in (None, ""):
        return True, "duplicate"
    if item.get("should_create_recipe") is False:
        return True, clean_recipe_text(item.get("skip_reason") or "not_recipe_item") or "not_recipe_item"
    return False, ""


def build_menu_stub_extract_result_from_items(
    source_url,
    sections,
    source_name="",
    source_type="menu_url",
    extracted_text="",
    diagnostics=None,
    progress_callback=None,
    cancellation_check=None,
    menu_snapshot=None,
    skip_cleanup=False,
    menu_source_pdf=None,
    persist_stubs=True,
):
    source_url = canonical_menu_source_url(source_url) or str(source_url or "").strip()
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    menu_source_pdf = menu_source_pdf_metadata_from_result(menu_source_pdf)
    menu_snapshot = menu_snapshot if isinstance(menu_snapshot, dict) else {}
    menu_snapshot_id = clean_recipe_text(
        menu_snapshot.get("id")
        or menu_snapshot.get("snapshot_id")
        or ""
    )
    diagnostics.update({
        "menu_sections_found": len(sections or []),
        "menu_items_found": len(flatten_menu_sections(sections)),
        "staged_import": True,
        "recipe_schema_found": False,
        "menu_mega_json_saved": bool(menu_snapshot_id),
        "menu_mega_snapshot_id": menu_snapshot_id,
        "parent_menu_snapshot_id": menu_snapshot_id,
        "item_records_unpacked": len(flatten_menu_sections(sections)),
        "menu_source_url": source_url,
        "menu_source_pdf_status": menu_source_pdf.get("menu_source_pdf_status", ""),
        "menu_source_pdf_path": menu_source_pdf.get("menu_source_pdf_path", ""),
        "menu_source_cloudflare_pdf_url": menu_source_pdf.get("menu_source_cloudflare_pdf_url", ""),
    })

    if not flatten_menu_sections(sections):
        message = (
            "No visible menu items were found. "
            + menu_diagnostics_message(diagnostics)
        )
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "staged_import": True,
            "recipes": [],
            "created_count": 0,
            "stubs_created": 0,
            "duplicates_skipped": 0,
            "menu_mega_json_saved": bool(menu_snapshot_id),
            "menu_mega_snapshot_id": menu_snapshot_id,
            "parent_menu_snapshot_id": menu_snapshot_id,
            "item_records_unpacked": diagnostics["item_records_unpacked"],
            "full_recipes_generated": 0,
            "nutrition_estimates_completed": 0,
            "pdfs_created": 0,
            "openai_calls_used": 0,
            "estimated_token_usage": {},
            "error": message,
            "error_code": "NO_MENU_ITEMS_FOUND",
            "error_message": message,
            "technical_message": menu_diagnostics_message(diagnostics),
            "debug": diagnostics,
            "menu_sections_found": 0,
            "menu_items_found": 0,
            "recipes_created": 0,
            "pdfs_generated": 0,
            "item_failures": [],
        }

    run_cancellation_check(cancellation_check)
    if skip_cleanup:
        cleaned_sections = sections
        cleanup_debug = {
            "enabled": False,
            "model": "",
            "model_source": "deterministic",
            "openai_calls_used": 0,
            "estimated_token_usage": {},
            "skipped_reason": "retry_unpack",
        }
    else:
        cleaned_sections, cleanup_debug = maybe_cleanup_menu_sections(
            sections,
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
        )
    diagnostics["menu_cleanup"] = cleanup_debug
    diagnostics["openai_calls_used"] = int(cleanup_debug.get("openai_calls_used") or 0)
    diagnostics["estimated_token_usage"] = cleanup_debug.get("estimated_token_usage") or {}

    if progress_callback:
        progress_callback(
            "Unpacking mega menu JSON into item JSON records",
            f"Preparing {len(flatten_menu_sections(cleaned_sections))} menu item records from the saved snapshot.",
        )

    skipped = []
    recipes = []
    stubs_created = 0

    for index, menu_item in enumerate(flatten_menu_sections(cleaned_sections)):
        run_cancellation_check(cancellation_check)
        skip, reason = menu_item_should_skip_stub(menu_item)
        if skip:
            skipped.append({
                "item_name": clean_recipe_text(menu_item.get("item_name") or ""),
                "menu_section": clean_recipe_text(menu_item.get("menu_section") or ""),
                "reason": reason,
            })
            continue

        stub = normalize_menu_item_stub(source_url, menu_item, index, source_name=source_name)
        apply_menu_source_pdf_metadata(stub, menu_source_pdf)
        recipe_url = stub["recipe_record_url"]
        # Background imports write only after commit checks for an existing recipe.
        if persist_stubs:
            save_extracted_recipe_json(recipe_url, stub)
        result = build_extract_result(recipe_url, stub, "menu_stub")
        apply_menu_source_pdf_metadata(result, menu_source_pdf)
        result.update({
            "ok": True,
            "success": True,
            "source_url": recipe_url,
            "source_menu_url": source_url,
            "menu_source_url": source_url,
            "source_display_url": stub.get("source_display_url") or source_url,
            "menu_order_url": stub.get("menu_order_url", ""),
            "deep_link_url": stub.get("deep_link_url", ""),
            "menu_section": stub.get("menu_section", ""),
            "menu_item_name": stub.get("menu_item_name", ""),
            "menu_description": stub.get("menu_description", ""),
            "menu_price": stub.get("menu_price", ""),
            "raw_text": stub.get("raw_text", ""),
            "raw_html": stub.get("raw_html", ""),
            "display_order": stub.get("display_order"),
            "section_id": stub.get("section_id", ""),
            "section_display_order": stub.get("section_display_order"),
            "item_display_order": stub.get("item_display_order"),
            "restaurant_id": stub.get("restaurant_id", ""),
            "menu_id": stub.get("menu_id", ""),
            "menu_section_id": stub.get("menu_section_id", ""),
            "menu_item_id": stub.get("menu_item_id", ""),
            "parent_menu_snapshot_id": stub.get("parent_menu_snapshot_id", ""),
            "menu_mega_snapshot_id": stub.get("menu_mega_snapshot_id", ""),
            "source_type": "menu_item_inferred",
            "source_import_type": "menu_url_import",
            "ai_inferred": True,
            "needs_ai_recipe": True,
            "recipe_status": "stub",
            "import_status": "imported_basic",
            "basic_import_status": "imported_basic",
            "recipe_inference": stub.get("recipe_inference", default_recipe_inference()),
            "nutrition_inference": stub.get("nutrition_inference", default_nutrition_inference()),
            "pdf_generation": stub.get("pdf_generation", default_pdf_generation()),
            "menu_source_url": source_url,
            "menu_source_pdf_status": stub.get("menu_source_pdf_status", ""),
            "menu_source_pdf_path": stub.get("menu_source_pdf_path", ""),
            "menu_source_cloudflare_pdf_url": stub.get("menu_source_cloudflare_pdf_url", ""),
            "source_pdf_path": stub.get("source_pdf_path", ""),
            "source_cloudflare_pdf_url": stub.get("source_cloudflare_pdf_url", ""),
            "model": "",
            "model_used": "",
            "model_source": "deterministic",
            "raw": stub,
        })
        recipes.append(result)
        stubs_created += 1

    if progress_callback:
        progress_callback(
            "Saving menu items",
            f"Created {stubs_created} lightweight menu item stubs.",
        )

    diagnostics["stubs_created"] = stubs_created
    diagnostics["duplicates_skipped"] = sum(1 for item in skipped if item.get("reason") == "duplicate")
    diagnostics["items_skipped"] = skipped
    diagnostics["menu_sections"] = [
        {
            "section_name": section.get("section_name", ""),
            "item_count": len(section.get("items") or []),
        }
        for section in cleaned_sections
        if isinstance(section, dict)
    ]
    image_failures = menu_image_failure_records_from_debug(
        diagnostics.get("menu_image_vision")
        if isinstance(diagnostics.get("menu_image_vision"), dict)
        else {}
    )

    if not recipes:
        message = "Menu items were found, but every item was skipped as a duplicate or non-recipe item."
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "staged_import": True,
            "recipes": [],
            "created_count": 0,
            "stubs_created": 0,
            "duplicates_skipped": diagnostics["duplicates_skipped"],
            "menu_mega_json_saved": bool(menu_snapshot_id),
            "menu_mega_snapshot_id": menu_snapshot_id,
            "parent_menu_snapshot_id": menu_snapshot_id,
            "item_records_unpacked": diagnostics["item_records_unpacked"],
            "full_recipes_generated": 0,
            "nutrition_estimates_completed": 0,
            "pdfs_created": 0,
            "openai_calls_used": diagnostics["openai_calls_used"],
            "estimated_token_usage": diagnostics["estimated_token_usage"],
            "error": message,
            "error_code": "NO_MENU_STUBS_CREATED",
            "error_message": message,
            "technical_message": menu_diagnostics_message(diagnostics, skipped),
            "raw_menu": {"menu_sections": cleaned_sections},
            "debug": diagnostics,
            "menu_sections_found": len(cleaned_sections or []),
            "menu_items_found": len(flatten_menu_sections(cleaned_sections)),
            "recipes_created": 0,
            "pdfs_generated": 0,
            "item_failures": [*skipped, *image_failures],
        }

    return {
        "ok": True,
        "success": True,
        "source_url": source_url,
        "source_name": source_name,
        "source_type": source_type,
        "extracted_text": extracted_text,
        "menu_extract": True,
        "staged_import": True,
        "menu_source_url": source_url,
        "menu_source_pdf_status": menu_source_pdf.get("menu_source_pdf_status", ""),
        "menu_source_pdf_path": menu_source_pdf.get("menu_source_pdf_path", ""),
        "menu_source_cloudflare_pdf_url": menu_source_pdf.get("menu_source_cloudflare_pdf_url", ""),
        "source_pdf_path": menu_source_pdf.get("source_pdf_path", ""),
        "source_cloudflare_pdf_url": menu_source_pdf.get("source_cloudflare_pdf_url", ""),
        "recipes": recipes,
        "created_count": len(recipes),
        "stubs_created": stubs_created,
        "duplicates_skipped": diagnostics["duplicates_skipped"],
        "menu_mega_json_saved": bool(menu_snapshot_id),
        "menu_mega_snapshot_id": menu_snapshot_id,
        "parent_menu_snapshot_id": menu_snapshot_id,
        "item_records_unpacked": diagnostics["item_records_unpacked"],
        "full_recipes_generated": 0,
        "nutrition_estimates_completed": 0,
        "pdfs_created": 0,
        "pdfs_generated": 0,
        "openai_calls_used": diagnostics["openai_calls_used"],
        "estimated_token_usage": diagnostics["estimated_token_usage"],
        "ingredients": [],
        "model": cleanup_debug.get("model", ""),
        "model_used": cleanup_debug.get("model", ""),
        "model_source": cleanup_debug.get("model_source", "deterministic"),
        "model_env_var": OPENAI_MENU_CLEANUP_MODEL_ENV_VAR if cleanup_debug.get("enabled") else "",
        "model_env_var_used": OPENAI_MENU_CLEANUP_MODEL_ENV_VAR if cleanup_debug.get("enabled") else "",
        "raw_menu": {"menu_sections": cleaned_sections},
        "debug": diagnostics,
        "menu_sections_found": len(cleaned_sections or []),
        "menu_items_found": len(flatten_menu_sections(cleaned_sections)),
        "recipes_created": len(recipes),
        "items_skipped": skipped,
        "item_failures": image_failures,
        "partial_failure": bool(image_failures),
        "diagnostics_message": menu_diagnostics_message(diagnostics, [*skipped, *image_failures]),
    }


def menu_stub_item_from_recipe(stub):
    stub = stub if isinstance(stub, dict) else {}
    metadata = stub.get("source_metadata") if isinstance(stub.get("source_metadata"), dict) else {}
    recipe_inference = stub.get("recipe_inference") if isinstance(stub.get("recipe_inference"), dict) else {}
    predicted_equipment = normalize_equipment_prediction_records(
        stub.get("equipment")
        or stub.get("predicted_equipment")
        or metadata.get("predicted_equipment")
        or recipe_inference.get("equipment")
    )
    item = {
        "item_name": stub.get("menu_item_name") or stub.get("item_name") or stub.get("recipe_title") or "",
        "menu_section": stub.get("menu_section") or stub.get("section_name") or metadata.get("menu_section") or "",
        "section_description": stub.get("section_description") or "",
        "description": stub.get("menu_description") or stub.get("item_description") or stub.get("description") or metadata.get("description") or "",
        "price": stub.get("menu_price") or stub.get("price") or metadata.get("price") or "",
        "source_url": stub.get("source_menu_url") or stub.get("menu_source_url") or "",
        "menu_order_url": stub.get("menu_order_url") or stub.get("deep_link_url") or metadata.get("menu_order_url") or metadata.get("deep_link_url") or "",
        "deep_link_url": stub.get("deep_link_url") or stub.get("menu_order_url") or metadata.get("deep_link_url") or metadata.get("menu_order_url") or "",
        "menu_item_id": stub.get("menu_item_id") or metadata.get("menu_item_id") or "",
        "menu_id": stub.get("menu_id") or metadata.get("menu_id") or "",
        "restaurant_id": stub.get("restaurant_id") or metadata.get("restaurant_id") or "",
        "menu_section_id": stub.get("menu_section_id") or metadata.get("menu_section_id") or "",
        "display_order": stub.get("display_order") or metadata.get("display_order") or 1,
        "item_type": stub.get("item_type") or metadata.get("item_type") or "unknown",
        "broad_category": stub.get("broad_category") or metadata.get("broad_category") or "",
        "raw_text": stub.get("raw_text") or metadata.get("raw_text") or "",
        "predicted_equipment": predicted_equipment,
        "parent_menu_snapshot_id": (
            stub.get("parent_menu_snapshot_id")
            or stub.get("menu_mega_snapshot_id")
            or metadata.get("parent_menu_snapshot_id")
            or metadata.get("menu_mega_snapshot_id")
            or ""
        ),
    }
    for field in RESTAURANT_MENU_ITEM_TEXT_METADATA_FIELDS:
        item[field] = stub.get(field) or metadata.get(field) or item.get(field) or ""
    for field in RESTAURANT_MENU_ITEM_BOOL_METADATA_FIELDS:
        if field in stub and stub.get(field) is not None:
            item[field] = stub.get(field)
        else:
            item[field] = metadata.get(field)

    return item


def generate_menu_recipe_from_stub(recipe_url, stub, user_id=None):
    recipe_url = str(recipe_url or "").strip()
    stub = stub if isinstance(stub, dict) else {}
    source_menu_url = str(
        stub.get("source_menu_url")
        or stub.get("menu_source_url")
        or stub.get("source_display_url")
        or stub.get("source_url")
        or ""
    ).strip()
    menu_item = menu_stub_item_from_recipe(stub)
    try:
        item_index = max(0, int(menu_item.get("display_order") or 1) - 1)
    except (TypeError, ValueError):
        item_index = 0

    recipe, inference = infer_menu_item_recipe_for_worker(
        source_menu_url,
        menu_item,
        item_index,
        1,
        user_id=user_id,
    )
    inference = inference if isinstance(inference, dict) else {}
    if not recipe:
        return {
            "ok": False,
            "success": False,
            "recipe_url": recipe_url,
            "error": inference.get("error_message") or "Unable to generate full recipe from menu stub.",
            "inference": inference,
        }

    recipe = attach_menu_item_metadata(recipe, menu_item)
    menu_order_url = clean_recipe_text(
        stub.get("menu_order_url")
        or stub.get("deep_link_url")
        or menu_item.get("menu_order_url")
        or menu_item.get("deep_link_url")
        or recipe.get("menu_order_url")
        or recipe.get("deep_link_url")
        or ""
    )
    menu_order_url = (
        cartana_menu_item_order_url(menu_order_url, menu_item.get("menu_id"), menu_item.get("menu_item_id"))
        or menu_order_url
    )
    normalized = normalize_menu_item_recipe(
        recipe,
        source_menu_url,
        menu_item.get("menu_section", ""),
        menu_item.get("item_name", ""),
        item_index,
        source_name=stub.get("import_source_name") or source_menu_url,
    )
    normalized.update({
        "source_url": recipe_url,
        "recipe_record_url": recipe_url,
        "source_menu_url": source_menu_url,
        "menu_source_url": source_menu_url,
        "source_display_url": stub.get("source_display_url") or menu_order_url or source_menu_url,
        "menu_order_url": menu_order_url,
        "deep_link_url": menu_order_url,
        "source_type": "menu_item_inferred",
        "ai_inferred": True,
        "needs_ai_recipe": False,
        "recipe_status": "generated",
        "display_order": stub.get("display_order") or normalized.get("display_order") or 1,
        "raw_text": stub.get("raw_text") or menu_item_raw_text(menu_item),
        "parent_menu_snapshot_id": menu_item.get("parent_menu_snapshot_id") or "",
        "menu_mega_snapshot_id": menu_item.get("parent_menu_snapshot_id") or "",
        "model": inference.get("model") or resolve_menu_model(),
        "model_used": inference.get("model") or resolve_menu_model(),
        "model_source": inference.get("model_source") or resolve_menu_model_source(),
    })
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    notes = normalized.get("confidence_notes")
    if not isinstance(notes, list):
        notes = []
    generation_note = "AI-inferred recipe generated lazily from a saved menu stub."
    if generation_note not in notes:
        notes.append(generation_note)
    normalized["confidence_notes"] = notes
    normalized["recipe_inference"] = {
        **default_recipe_inference(),
        "status": "generated",
        "ingredients": normalized.get("ingredients") if isinstance(normalized.get("ingredients"), list) else [],
        "equipment": normalized.get("equipment") if isinstance(normalized.get("equipment"), list) else [],
        "instructions": normalized.get("instructions") if isinstance(normalized.get("instructions"), list) else [],
        "servings": normalized.get("servings") or None,
        "confidence": normalized.get("extraction_confidence") or normalized.get("confidence") or None,
        "model": normalized.get("model_used") or resolve_menu_model(),
        "generated_at": generated_at,
        "notes": notes,
    }
    normalized["nutrition_inference"] = {
        **default_nutrition_inference(),
        **(stub.get("nutrition_inference") if isinstance(stub.get("nutrition_inference"), dict) else {}),
    }
    normalized["pdf_generation"] = {
        **default_pdf_generation(),
        **(stub.get("pdf_generation") if isinstance(stub.get("pdf_generation"), dict) else {}),
    }
    normalize_extracted_recipe_identity(normalized)
    normalize_extracted_ingredient_fields(normalized)
    normalize_extracted_equipment_fields(normalized)
    save_extracted_recipe_json(recipe_url, normalized)
    result = build_extract_result(recipe_url, normalized, "menu_stub_generation")
    result.update({
        "ok": True,
        "success": True,
        "source_url": recipe_url,
        "recipe_url": recipe_url,
        "source_menu_url": source_menu_url,
        "menu_source_url": source_menu_url,
        "menu_order_url": normalized.get("menu_order_url", ""),
        "deep_link_url": normalized.get("deep_link_url", ""),
        "menu_section": normalized.get("menu_section", ""),
        "menu_item_name": normalized.get("menu_item_name", ""),
        "menu_description": normalized.get("menu_description", ""),
        "menu_price": normalized.get("menu_price", ""),
        "source_type": "menu_item_inferred",
        "ai_inferred": True,
        "needs_ai_recipe": False,
        "recipe_status": "generated",
        "model": normalized.get("model", ""),
        "model_used": normalized.get("model_used", ""),
        "model_source": normalized.get("model_source", ""),
        "raw": normalized,
        "inference": inference,
    })
    return result


def build_menu_extract_result(
    source_url,
    response_text,
    source_name="",
    source_type="url",
    uploaded_file_path="",
    extracted_text="",
    model_used="",
    model_source="",
    debug=None,
):
    model_used = str(model_used or resolve_menu_model()).strip() or resolve_menu_model()
    model_source = str(model_source or resolve_menu_model_source()).strip() or resolve_menu_model_source()
    try:
        menu_payload = json.loads(clean_json_response(response_text))
    except Exception as exc:
        raw_error_path = RAW_FOLDER / f"{safe_filename(source_url)}_MENU_PARSE_ERROR.txt"
        raw_error_path.write_text(str(response_text or ""), encoding="utf-8")
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "uploaded_file_path": uploaded_file_path,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "recipes": [],
            "created_count": 0,
            "error": "Unable to parse menu extraction JSON.",
            "error_code": "VISION_RESPONSE_PARSE_FAILED",
            "error_message": "Unable to parse menu extraction JSON.",
            "technical_message": str(exc),
            "model": model_used,
            "model_used": model_used,
            "model_source": model_source,
            "debug": debug if isinstance(debug, dict) else {},
        }

    recipes = []
    for index, (section_name, item_name, recipe) in enumerate(_iter_menu_recipe_entries(menu_payload)):
        normalized = normalize_menu_item_recipe(
            recipe,
            source_url,
            section_name,
            item_name,
            index,
            source_name=source_name,
        )
        if not structured_recipe_data_is_usable(normalized):
            continue
        recipe_url = normalized.get("recipe_record_url") or menu_item_source_url(
            source_url,
            normalized.get("recipe_title"),
            index,
            menu_item_id=normalized.get("menu_item_id"),
            menu_id=normalized.get("menu_id"),
            menu_section_id=normalized.get("menu_section_id"),
        )
        save_extracted_recipe_json(recipe_url, normalized)
        result = build_extract_result(recipe_url, normalized, "menu_extract")
        result["source_url"] = recipe_url
        result["menu_source_url"] = source_url
        result["source_display_url"] = source_url
        result["menu_section"] = normalized.get("menu_section", "")
        result["menu_item_name"] = normalized.get("menu_item_name", "")
        result["source_type"] = "menu_item_inferred"
        result["ai_inferred"] = True
        result["model"] = model_used
        result["model_used"] = model_used
        result["model_source"] = model_source
        recipes.append(result)

    if not recipes:
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "uploaded_file_path": uploaded_file_path,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "recipes": [],
            "created_count": 0,
            "error": "No menu items with usable inferred recipes were found.",
            "error_code": "NO_MENU_ITEMS_FOUND",
            "error_message": "No menu items with usable inferred recipes were found.",
            "technical_message": "The menu extraction response did not contain usable recipe ingredients and instructions.",
            "model": model_used,
            "model_used": model_used,
            "model_source": model_source,
            "raw_menu": menu_payload,
            "debug": debug if isinstance(debug, dict) else {},
        }

    return {
        "ok": True,
        "success": True,
        "source_url": source_url,
        "source_name": source_name,
        "source_type": source_type,
        "uploaded_file_path": uploaded_file_path,
        "extracted_text": extracted_text,
        "menu_extract": True,
        "recipes": recipes,
        "created_count": len(recipes),
        "ingredients": [
            ingredient
            for recipe in recipes
            for ingredient in recipe.get("ingredients", [])
        ],
        "model": model_used,
        "model_used": model_used,
        "model_source": model_source,
        "raw_menu": menu_payload,
        "debug": debug if isinstance(debug, dict) else {},
    }


def menu_diagnostics_message(diagnostics, failures=None):
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    failures = failures if isinstance(failures, list) else []
    parts = [
        f"menu page fetched={'yes' if diagnostics.get('menu_page_fetched') else 'no'}",
        f"rendered={'yes' if diagnostics.get('rendered_page_used') else 'no'}",
        f"sections={int(diagnostics.get('menu_sections_found') or 0)}",
        f"items={int(diagnostics.get('menu_items_found') or 0)}",
        f"recipes_created={int(diagnostics.get('recipes_created') or 0)}",
    ]
    if failures:
        parts.append(f"failed_items={len(failures)}")
    if diagnostics.get("menu_fetch_error"):
        parts.append(f"fetch_error={diagnostics.get('menu_fetch_error')}")
    if diagnostics.get("menu_image_candidates_found") not in (None, ""):
        parts.append(f"image_candidates={int(diagnostics.get('menu_image_candidates_found') or 0)}")
    if diagnostics.get("menu_image_vision_status"):
        parts.append(f"image_vision={diagnostics.get('menu_image_vision_status')}")
    return "; ".join(parts)


def build_menu_extract_result_from_items(
    source_url,
    sections,
    source_name="",
    source_type="menu_url",
    extracted_text="",
    diagnostics=None,
    progress_callback=None,
    cancellation_check=None,
    menu_source_pdf=None,
):
    source_url = canonical_menu_source_url(source_url) or str(source_url or "").strip()
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    menu_source_pdf = menu_source_pdf_metadata_from_result(menu_source_pdf)
    menu_items = flatten_menu_sections(sections)
    model_resolution = menu_item_recipe_model_resolution()
    job_suffix = current_job_id()[:12]
    raw_response_prefix = safe_filename(source_url)
    if job_suffix:
        raw_response_prefix = f"{raw_response_prefix}_{job_suffix}"
    raw_response_path = RAW_FOLDER / f"{raw_response_prefix}_MENU_ITEM_API_RESPONSES.jsonl"
    failures = []
    recipes = []
    total_items = len(menu_items)

    diagnostics.update({
        "menu_sections_found": len(sections or []),
        "menu_items_found": total_items,
        "recipe_schema_found": False,
        "model": model_resolution.model,
        "model_source": model_resolution.source,
        "menu_source_url": source_url,
        "menu_source_pdf_status": menu_source_pdf.get("menu_source_pdf_status", ""),
        "menu_source_pdf_path": menu_source_pdf.get("menu_source_pdf_path", ""),
        "menu_source_cloudflare_pdf_url": menu_source_pdf.get("menu_source_cloudflare_pdf_url", ""),
    })

    if not total_items:
        message = (
            "No visible menu items were found. "
            + menu_diagnostics_message(diagnostics)
        )
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "recipes": [],
            "created_count": 0,
            "error": message,
            "error_code": "NO_MENU_ITEMS_FOUND",
            "error_message": message,
            "technical_message": menu_diagnostics_message(diagnostics),
            "model": model_resolution.model,
            "model_used": model_resolution.model,
            "model_source": model_resolution.source,
            "debug": diagnostics,
            "menu_sections_found": 0,
            "menu_items_found": 0,
            "recipes_created": 0,
            "pdfs_generated": 0,
            "item_failures": [],
        }

    worker_count = menu_item_inference_worker_count(total_items)
    usage_user_id = active_user_id()
    inference_results = [None] * total_items
    diagnostics["menu_item_inference_workers"] = worker_count

    def check_cancelled():
        run_cancellation_check(cancellation_check)

    check_cancelled()
    if progress_callback:
        progress_callback(
            menu_item_inference_progress_message(model_resolution),
            (
                f"Creating one AI-inferred recipe for each of {total_items} menu items "
                f"with up to {worker_count} running at once."
            ),
        )
    check_cancelled()

    def run_inference(index, menu_item):
        check_cancelled()
        recipe, inference = infer_menu_item_recipe_for_worker(
            source_url,
            menu_item,
            index,
            total_items,
            user_id=usage_user_id,
        )
        check_cancelled()
        return index, menu_item, recipe, inference

    def record_inference_result(index, menu_item, recipe, inference):
        inference = inference if isinstance(inference, dict) else {}
        inference_results[index] = {
            "index": index,
            "item": menu_item,
            "recipe": recipe,
            "inference": inference,
        }
        with raw_response_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "index": index,
                "item": menu_item,
                "ok": bool(inference.get("ok")),
                "response": inference.get("raw_response", ""),
                "error": inference if not inference.get("ok") else {},
            }, ensure_ascii=False) + "\n")

    raw_response_path.write_text("", encoding="utf-8")
    completed_items = 0

    if worker_count == 1:
        for index, menu_item in enumerate(menu_items):
            check_cancelled()
            index, menu_item, recipe, inference = run_inference(index, menu_item)
            completed_items += 1
            record_inference_result(index, menu_item, recipe, inference)
            if progress_callback:
                progress_callback(
                    menu_item_inference_progress_message(model_resolution, completed_items, total_items),
                    clean_recipe_text(
                        f"{menu_item.get('menu_section')}: {menu_item.get('item_name')}"
                    ),
                )
            check_cancelled()
    else:
        executor = ThreadPoolExecutor(max_workers=worker_count)
        future_map = {}
        next_index = 0

        def submit_next_batch():
            nonlocal next_index
            while next_index < total_items and len(future_map) < worker_count:
                check_cancelled()
                menu_item = menu_items[next_index]
                job_context = contextvars.copy_context()
                future_map[executor.submit(job_context.run, run_inference, next_index, menu_item)] = (next_index, menu_item)
                next_index += 1

        try:
            submit_next_batch()
            while future_map:
                check_cancelled()
                done, _pending = wait(
                    future_map,
                    timeout=0.5,
                    return_when=FIRST_COMPLETED,
                )
                if not done:
                    continue

                for future in done:
                    fallback_index, fallback_item = future_map.pop(future)
                    check_cancelled()
                    try:
                        index, menu_item, recipe, inference = future.result()
                    except Exception as exc:
                        if is_job_cancelled_exception(exc):
                            raise
                        index = fallback_index
                        menu_item = fallback_item
                        recipe = None
                        error_code, error_message = classify_vision_ai_exception(exc)
                        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
                        inference = {
                            "ok": False,
                            "item_name": menu_item.get("item_name") if isinstance(menu_item, dict) else "",
                            "menu_section": menu_item.get("menu_section") if isinstance(menu_item, dict) else "",
                            "error_code": error_code,
                            "error_message": error_message or str(exc),
                            "technical_message": str(exc),
                            "exception_type": type(exc).__name__,
                            "openai_error_code": openai_error_code,
                            "openai_error_param": openai_error_param,
                            "model": model_resolution.model,
                            "model_source": model_resolution.source,
                        }

                    check_cancelled()
                    completed_items += 1
                    record_inference_result(index, menu_item, recipe, inference)
                    if progress_callback:
                        progress_callback(
                            menu_item_inference_progress_message(model_resolution, completed_items, total_items),
                            clean_recipe_text(
                                f"{menu_item.get('menu_section')}: {menu_item.get('item_name')}"
                            ),
                        )
                    check_cancelled()

                submit_next_batch()
        except Exception as exc:
            for future in future_map:
                future.cancel()
            executor.shutdown(
                wait=not is_job_cancelled_exception(exc),
                cancel_futures=True,
            )
            raise
        else:
            executor.shutdown(wait=True)

    check_cancelled()
    for result in inference_results:
        check_cancelled()
        if not result:
            continue

        index = result["index"]
        menu_item = result["item"]
        recipe = result["recipe"]
        inference = result["inference"]

        if not recipe:
            failures.append(inference)
            continue

        recipe = attach_menu_item_metadata(recipe, menu_item)
        normalized = normalize_menu_item_recipe(
            recipe,
            source_url,
            menu_item.get("menu_section", ""),
            menu_item.get("item_name", ""),
            index,
            source_name=source_name,
        )
        normalized["model"] = model_resolution.model
        normalized["model_used"] = model_resolution.model
        normalized["model_source"] = model_resolution.source
        apply_menu_source_pdf_metadata(normalized, menu_source_pdf)

        if not structured_recipe_data_is_usable(normalized):
            failures.append({
                "ok": False,
                "item_name": menu_item.get("item_name", ""),
                "menu_section": menu_item.get("menu_section", ""),
                "error_code": "NO_USABLE_INFERRED_RECIPE",
                "error_message": "GPT returned a menu item recipe without usable ingredients and instructions.",
                "model": model_resolution.model,
                "model_source": model_resolution.source,
            })
            continue

        recipe_url = normalized.get("recipe_record_url") or menu_item_source_url(
            source_url,
            normalized.get("recipe_title"),
            index,
            menu_item_id=normalized.get("menu_item_id"),
            menu_id=normalized.get("menu_id"),
            menu_section_id=normalized.get("menu_section_id"),
        )
        save_extracted_recipe_json(recipe_url, normalized)
        result = build_extract_result(recipe_url, normalized, "menu_extract")
        apply_menu_source_pdf_metadata(result, menu_source_pdf)
        result.update({
            "source_url": recipe_url,
            "menu_source_url": source_url,
            "source_display_url": normalized.get("source_display_url") or source_url,
            "menu_order_url": normalized.get("menu_order_url", ""),
            "deep_link_url": normalized.get("deep_link_url", ""),
            "menu_section": normalized.get("menu_section", ""),
            "menu_item_name": normalized.get("menu_item_name", ""),
            "menu_description": normalized.get("menu_description", ""),
            "menu_price": normalized.get("menu_price", ""),
            "restaurant_id": normalized.get("restaurant_id", ""),
            "menu_id": normalized.get("menu_id", ""),
            "menu_section_id": normalized.get("menu_section_id", ""),
            "menu_item_id": normalized.get("menu_item_id", ""),
            "menu_source_pdf_status": normalized.get("menu_source_pdf_status", ""),
            "menu_source_pdf_path": normalized.get("menu_source_pdf_path", ""),
            "menu_source_cloudflare_pdf_url": normalized.get("menu_source_cloudflare_pdf_url", ""),
            "source_pdf_path": normalized.get("source_pdf_path", ""),
            "source_cloudflare_pdf_url": normalized.get("source_cloudflare_pdf_url", ""),
            "source_type": "menu_item_inferred",
            "ai_inferred": True,
            "model": model_resolution.model,
            "model_used": model_resolution.model,
            "model_source": model_resolution.source,
        })
        recipes.append(result)

    diagnostics["recipes_created"] = len(recipes)
    diagnostics["item_failures"] = failures
    diagnostics["menu_sections"] = [
        {
            "section_name": section.get("section_name", ""),
            "item_count": len(section.get("items") or []),
        }
        for section in sections
        if isinstance(section, dict)
    ]

    if not recipes:
        message = (
            "Menu items were found, but no usable inferred recipes were created. "
            + menu_diagnostics_message(diagnostics, failures)
        )
        return {
            "ok": False,
            "success": False,
            "source_url": source_url,
            "source_name": source_name,
            "source_type": source_type,
            "extracted_text": extracted_text,
            "menu_extract": True,
            "recipes": [],
            "created_count": 0,
            "error": message,
            "error_code": "NO_USABLE_MENU_RECIPES",
            "error_message": message,
            "technical_message": menu_diagnostics_message(diagnostics, failures),
            "model": model_resolution.model,
            "model_used": model_resolution.model,
            "model_source": model_resolution.source,
            "debug": diagnostics,
            "menu_sections_found": len(sections or []),
            "menu_items_found": total_items,
            "recipes_created": 0,
            "pdfs_generated": 0,
            "item_failures": failures,
        }

    return {
        "ok": True,
        "success": True,
        "source_url": source_url,
        "source_name": source_name,
        "source_type": source_type,
        "extracted_text": extracted_text,
        "menu_extract": True,
        "menu_source_url": source_url,
        "menu_source_pdf_status": menu_source_pdf.get("menu_source_pdf_status", ""),
        "menu_source_pdf_path": menu_source_pdf.get("menu_source_pdf_path", ""),
        "menu_source_cloudflare_pdf_url": menu_source_pdf.get("menu_source_cloudflare_pdf_url", ""),
        "source_pdf_path": menu_source_pdf.get("source_pdf_path", ""),
        "source_cloudflare_pdf_url": menu_source_pdf.get("source_cloudflare_pdf_url", ""),
        "recipes": recipes,
        "created_count": len(recipes),
        "ingredients": [
            ingredient
            for recipe in recipes
            for ingredient in recipe.get("ingredients", [])
        ],
        "model": model_resolution.model,
        "model_used": model_resolution.model,
        "model_source": model_resolution.source,
        "raw_menu": {"menu_sections": sections},
        "debug": diagnostics,
        "menu_sections_found": len(sections or []),
        "menu_items_found": total_items,
        "recipes_created": len(recipes),
        "pdfs_generated": 0,
        "item_failures": failures,
        "partial_failure": bool(failures),
        "diagnostics_message": menu_diagnostics_message(diagnostics, failures),
    }


def extract_menu_sections_from_url(menu_url, progress_callback=None, cancellation_check=None):
    menu_url = canonical_menu_source_url(menu_url)
    if not menu_url:
        return {
            "ok": False,
            "error": "Missing menu URL.",
            "sections": [],
            "diagnostics": {},
            "extracted_text": "",
        }

    started_at = time.perf_counter()
    try:
        def check_cancelled():
            run_cancellation_check(cancellation_check)

        def report(message, summary=None):
            check_cancelled()
            if progress_callback:
                progress_callback(message, summary)
            check_cancelled()

        diagnostics = {
            "menu_page_fetched": False,
            "rendered_page_used": False,
            "menu_fetch_error": "",
            "menu_extraction_source": "",
        }
        html_text = ""
        page_text = ""
        html_snapshot_path = ""
        page_fetch_metadata = {}
        sections = []

        report(
            "Fetching menu",
            "Opening the restaurant menu page.",
        )
        try:
            html_fetch_result = fetch_menu_page_html(
                menu_url,
                cancellation_check=check_cancelled,
                return_metadata=True,
            )
            if isinstance(html_fetch_result, tuple):
                html_text, page_fetch_metadata = html_fetch_result
            else:
                html_text = html_fetch_result
                page_fetch_metadata = {}
            check_cancelled()
            diagnostics["menu_page_fetched"] = True
            diagnostics.update({
                key: value
                for key, value in page_fetch_metadata.items()
                if key in {"final_url", "http_status", "content_type", "fetched_at"}
            })
            html_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_PAGE_HTML.html"
            html_path.write_text(html_text, encoding="utf-8")
            html_snapshot_path = str(html_path)
            diagnostics["html_snapshot_path"] = html_snapshot_path
            check_cancelled()
            page_text = menu_page_visible_text(html_text)
            (RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_PAGE_TEXT.txt").write_text(page_text, encoding="utf-8")
        except Exception as exc:
            if is_job_cancelled_exception(exc):
                raise
            diagnostics["menu_fetch_error"] = str(exc)
            print(f"[recipe_import] action=menu_page_fetch_failed url={menu_url} error={exc}")
        print(
            "[Import Menu URL] stage=fetch_html "
            f"elapsed={time.perf_counter() - started_at:.2f}s "
            f"http_status={diagnostics.get('http_status', '')} "
            f"content_type={diagnostics.get('content_type', '')}"
        )

        report(
            "Parsing menu",
            "Reading visible menu sections and items directly from the page.",
        )
        if html_text:
            try:
                payload, cartana_debug = fetch_cartana_menu_payload(
                    menu_url,
                    html_text,
                    cancellation_check=check_cancelled,
                )
                check_cancelled()
                diagnostics["cartana_menu_api"] = cartana_debug
                sections = parse_cartana_menu_sections(payload, menu_url)
                diagnostics["menu_extraction_source"] = "cartana_api" if sections else ""
            except Exception as exc:
                if is_job_cancelled_exception(exc):
                    raise
                diagnostics["cartana_menu_api"] = {
                    "ok": False,
                    "error": str(exc),
                }
                print(f"[recipe_import] action=cartana_menu_api_failed url={menu_url} error={exc}")

        check_cancelled()
        if not flatten_menu_sections(sections) and html_text:
            fallback_sections, fallback_source = extract_structured_menu_items_from_html(html_text, menu_url)
            if fallback_sections:
                sections = fallback_sections
                diagnostics["menu_extraction_source"] = fallback_source

        check_cancelled()
        if not flatten_menu_sections(sections) and os.getenv("DISABLE_BROWSER_RECIPE_FETCH") != "1":
            report(
                "Fetching menu",
                "The raw page did not expose menu items, so Chrome is rendering the menu.",
            )
            try:
                check_cancelled()
                rendered_html = fetch_recipe_page_with_browser(menu_url)
                check_cancelled()
                diagnostics["rendered_page_used"] = True
                diagnostics["menu_page_fetched"] = True
                rendered_html_path = RAW_FOLDER / f"{safe_filename(menu_url)}_MENU_RENDERED_HTML.html"
                rendered_html_path.write_text(rendered_html, encoding="utf-8")
                html_snapshot_path = str(rendered_html_path)
                diagnostics["html_snapshot_path"] = html_snapshot_path
                rendered_text = menu_page_visible_text(rendered_html)
                if rendered_text:
                    page_text = rendered_text
                sections, fallback_source = extract_structured_menu_items_from_html(rendered_html, menu_url)
                diagnostics["menu_extraction_source"] = fallback_source or diagnostics.get("menu_extraction_source", "")
                if rendered_html:
                    html_text = rendered_html
            except Exception as exc:
                if is_job_cancelled_exception(exc):
                    raise
                diagnostics["rendered_page_error"] = str(exc)
                print(f"[recipe_import] action=menu_rendered_fetch_failed url={menu_url} error={exc}")

        check_cancelled()
        if not flatten_menu_sections(sections) and html_text:
            report(
                "Reading menu images",
                "The page did not expose menu text, so AI vision is checking menu images.",
            )
            image_sections, image_debug = extract_menu_sections_from_image_candidates(
                menu_url,
                html_text,
                progress_callback=progress_callback,
                cancellation_check=check_cancelled,
            )
            diagnostics["menu_image_vision"] = image_debug
            diagnostics["menu_image_candidates_found"] = int(image_debug.get("candidates_found") or 0)
            diagnostics["menu_image_vision_status"] = image_debug.get("status") or ""
            diagnostics["menu_image_pages_attempted"] = int(image_debug.get("images_attempted") or 0)
            diagnostics["menu_image_pages_succeeded"] = int(image_debug.get("images_succeeded") or 0)
            diagnostics["menu_image_pages_cached"] = int(image_debug.get("images_cached") or 0)
            if image_sections:
                sections = image_sections
                diagnostics["menu_extraction_source"] = "menu_image_vision"

        check_cancelled()
        diagnostics["html_snapshot_path"] = html_snapshot_path
        diagnostics["restaurant"] = extract_menu_restaurant_metadata_from_html(menu_url, html_text, page_text)
        diagnostics["menu_sections_found"] = len(sections or [])
        diagnostics["menu_items_found"] = len(flatten_menu_sections(sections))
        print(
            "[Import Menu URL] stage=parse_menu "
            f"sections={len(sections or [])} "
            f"items={len(flatten_menu_sections(sections))} "
            f"elapsed={time.perf_counter() - started_at:.2f}s "
            f"source={diagnostics.get('menu_extraction_source', '')}"
        )
        image_debug = diagnostics.get("menu_image_vision") if isinstance(diagnostics.get("menu_image_vision"), dict) else {}
        if (
            diagnostics.get("menu_extraction_source") == "menu_image_vision"
            and menu_image_debug_is_partial_failure(image_debug)
        ):
            failures = menu_image_failure_records_from_debug(image_debug)
            message = menu_image_partial_error_message(diagnostics, failures)
            print(
                "[Import Menu URL] stage=parse_menu_partial_failed "
                f"sections={len(sections or [])} items={len(flatten_menu_sections(sections))} "
                f"image_pages_attempted={diagnostics.get('menu_image_pages_attempted', 0)} "
                f"image_pages_succeeded={diagnostics.get('menu_image_pages_succeeded', 0)}"
            )
            return {
                "ok": False,
                "success": False,
                "source_url": menu_url,
                "source_type": "menu_url",
                "menu_extract": True,
                "sections": [],
                "partial_sections": sections,
                "extracted_text": page_text,
                "html_text": html_text,
                "html_snapshot_path": html_snapshot_path,
                "diagnostics": diagnostics,
                "debug": diagnostics,
                "error": message,
                "error_code": "PARTIAL_MENU_IMAGE_EXTRACTION",
                "error_message": message,
                "technical_message": menu_diagnostics_message(diagnostics, failures),
                "item_failures": failures,
                "partial_failure": True,
            }
        return {
            "ok": True,
            "success": True,
            "source_url": menu_url,
            "source_type": "menu_url",
            "menu_extract": True,
            "sections": sections,
            "extracted_text": page_text,
            "html_text": html_text,
            "html_snapshot_path": html_snapshot_path,
            "diagnostics": diagnostics,
        }
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
        print(
            "[OpenAI] action=menu-url-section-extraction_exception "
            f"model={resolve_menu_model()} exception_type={type(exc).__name__} "
            f"openai_error_code={openai_error_code or 'n/a'} "
            f"openai_error_param={openai_error_param or 'n/a'} "
            f"final_error_code={error_code}"
        )
        return {
            "ok": False,
            "success": False,
            "source_url": menu_url,
            "source_type": "menu_url",
            "menu_extract": True,
            "sections": [],
            "extracted_text": "",
            "diagnostics": {},
            "error": error_message or str(exc),
            "error_code": error_code,
            "error_message": error_message or str(exc),
            "technical_message": str(exc),
            "exception_type": type(exc).__name__,
            "openai_error_code": openai_error_code,
            "openai_error_param": openai_error_param,
            "model": resolve_menu_model(),
            "model_used": resolve_menu_model(),
            "model_source": resolve_menu_model_source(),
        }


def _menu_url_error_result(menu_url, exc, staged_import=False):
    error_code, error_message = classify_vision_ai_exception(exc)
    openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
    print(
        "[OpenAI] action=menu-url-extraction_exception "
        f"model={resolve_menu_model()} exception_type={type(exc).__name__} "
        f"openai_error_code={openai_error_code or 'n/a'} "
        f"openai_error_param={openai_error_param or 'n/a'} "
        f"final_error_code={error_code}"
    )
    return {
        "ok": False,
        "success": False,
        "source_url": menu_url,
        "source_type": "menu_url",
        "menu_extract": True,
        "staged_import": bool(staged_import),
        "recipes": [],
        "created_count": 0,
        "stubs_created": 0,
        "duplicates_skipped": 0,
        "full_recipes_generated": 0,
        "nutrition_estimates_completed": 0,
        "pdfs_created": 0,
        "openai_calls_used": 0,
        "estimated_token_usage": {},
        "error": error_message or str(exc),
        "error_code": error_code,
        "error_message": error_message or str(exc),
        "technical_message": str(exc),
        "exception_type": type(exc).__name__,
        "openai_error_code": openai_error_code,
        "openai_error_param": openai_error_param,
        "model": resolve_menu_model(),
        "model_used": resolve_menu_model(),
        "model_source": resolve_menu_model_source(),
    }


def extract_menu_stubs_from_url(
    menu_url,
    progress_callback=None,
    cancellation_check=None,
    import_job_id="",
    cookbook_id="",
    cookbook_name="",
    create_source_pdf=True,
):
    menu_url = canonical_menu_source_url(menu_url)
    if not menu_url:
        return {
            "ok": False,
            "error": "Missing menu URL.",
            "recipes": [],
            "created_count": 0,
            "stubs_created": 0,
            "staged_import": True,
            "openai_calls_used": 0,
        }

    try:
        section_result = extract_menu_sections_from_url(
            menu_url,
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
        )
        if not section_result.get("ok"):
            return {
                **section_result,
                "recipes": [],
                "created_count": 0,
                "stubs_created": 0,
                "staged_import": True,
                "openai_calls_used": 0,
                "estimated_token_usage": {},
            }

        if progress_callback:
            progress_callback(
                "Building mega menu JSON",
                "Creating one canonical menu-level JSON snapshot from the deterministic extraction.",
            )
        mega_json = build_mega_menu_json(
            menu_url,
            section_result.get("sections") or [],
            extracted_text=section_result.get("extracted_text", ""),
            diagnostics=section_result.get("diagnostics") or {},
            html_text=section_result.get("html_text", ""),
            html_snapshot_path=section_result.get("html_snapshot_path", ""),
        )
        run_cancellation_check(cancellation_check)

        if progress_callback:
            progress_callback(
                "Saving mega menu JSON",
                "Persisting the full menu snapshot before creating item records.",
            )
        menu_snapshot = save_menu_mega_json_snapshot(
            mega_json,
            job_id=current_job_id(),
            import_job_id=import_job_id or current_job_id(),
            cookbook_id=cookbook_id,
            cookbook_name=cookbook_name,
            extraction_status="saved",
        )
        run_cancellation_check(cancellation_check)

        sections = unpack_mega_menu_json_to_sections(
            menu_snapshot.get("menu_mega_json") or mega_json,
            snapshot_id=menu_snapshot.get("id") or menu_snapshot.get("snapshot_id") or "",
        )
        if create_source_pdf:
            menu_source_pdf = create_menu_source_pdf(
                menu_url,
                sections,
                progress_callback=progress_callback,
                cancellation_check=cancellation_check,
            )
        else:
            menu_source_pdf = menu_source_pdf_metadata(
                menu_url,
                status="deferred",
                error="Menu Source PDF capture is deferred for the fast Import Menu URL path.",
                item_count=len(flatten_menu_sections(sections)),
            )
        run_cancellation_check(cancellation_check)

        result = build_menu_stub_extract_result_from_items(
            menu_url,
            sections,
            source_name=menu_url,
            source_type="menu_url",
            extracted_text=section_result.get("extracted_text", ""),
            diagnostics=section_result.get("diagnostics") or {},
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
            menu_snapshot=menu_snapshot,
            menu_source_pdf=menu_source_pdf,
            persist_stubs=not import_job_id,
        )
        # Keep photo availability outside AI cleanup, which can rename or reorder items.
        # Some restaurants publish dish photos without marking hasImage.
        # Only use item IDs supplied directly by the structured Cartana menu.
        photo_items = [item for section in section_result.get("sections") or []
                       for item in section.get("items") or []
                       if "has_dish_photo" in item and item.get("menu_id") and item.get("menu_item_id")]
        result["dish_photo_ids"] = [(item["menu_id"], item["menu_item_id"]) for item in photo_items]
        cleanup_debug = (
            result.get("debug", {}).get("menu_cleanup")
            if isinstance(result.get("debug"), dict)
            else {}
        )
        cleaned_sections = (
            result.get("raw_menu", {}).get("menu_sections")
            if isinstance(result.get("raw_menu"), dict)
            else None
        )
        if menu_snapshot.get("id") and isinstance(cleaned_sections, list):
            updated_mega_json = update_mega_menu_json_with_cleanup(
                menu_snapshot.get("menu_mega_json") or mega_json,
                cleaned_sections,
                cleanup_debug=cleanup_debug,
            )
            update_menu_mega_json_snapshot(
                menu_snapshot.get("id"),
                mega_json=updated_mega_json,
                extraction_status="saved",
                cookbook_id=cookbook_id,
                cookbook_name=cookbook_name,
                import_job_id=import_job_id or current_job_id(),
            )
        return result
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        return _menu_url_error_result(menu_url, exc, staged_import=True)


def extract_menu_recipes_from_url(menu_url, progress_callback=None, cancellation_check=None):
    menu_url = canonical_menu_source_url(menu_url)
    if not menu_url:
        return {
            "ok": False,
            "error": "Missing menu URL.",
            "recipes": [],
            "created_count": 0,
        }

    try:
        section_result = extract_menu_sections_from_url(
            menu_url,
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
        )
        if not section_result.get("ok"):
            return {
                **section_result,
                "recipes": [],
                "created_count": 0,
            }

        menu_source_pdf = create_menu_source_pdf(
            menu_url,
            section_result.get("sections") or [],
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
        )
        run_cancellation_check(cancellation_check)

        return build_menu_extract_result_from_items(
            menu_url,
            section_result.get("sections") or [],
            source_name=menu_url,
            source_type="menu_url",
            extracted_text=section_result.get("extracted_text", ""),
            diagnostics=section_result.get("diagnostics") or {},
            progress_callback=progress_callback,
            cancellation_check=cancellation_check,
            menu_source_pdf=menu_source_pdf,
        )
    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        return _menu_url_error_result(menu_url, exc, staged_import=False)


def normalize_ingredient_key(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def inline_form_choice_ingredient_needs_repair(value):
    key = normalize_ingredient_key(value)
    return bool(
        key.startswith("or ")
        or re.search(r"\s+or\s+", key, flags=re.IGNORECASE)
    )


def normalize_ingredient_for_shopping_list(text):
    value = clean_recipe_text(text)

    if not value:
        return ""

    value = (
        value.replace("Â", "")
        .replace("Ľ", "¼")
        .replace("˝", "½")
        .replace("ľ", "¾")
        .replace("â…›", "⅛")
    )
    value = re.sub(r"\([^)]*\)", " ", value)
    value = re.sub(r"\boptional\b", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip()

    alternative_value = normalize_alternative_shopping_ingredient(value)
    if alternative_value:
        return alternative_value

    value, _ = split_ingredient_preparation(value)

    alternative_value = normalize_alternative_shopping_ingredient(value)
    if alternative_value:
        return alternative_value

    quantity_pattern = rf"(?:\d+(?:[./]\d+)?|\d+\s+\d+/\d+|[{FRACTION_CHARS}])+"
    unit_pattern = (
        r"(?:cups?|c|teaspoons?|tsp\.?|tablespoons?|tbsp\.?|pounds?|lbs?\.?|"
        r"ounces?|oz\.?|grams?|g|kilograms?|kg|milliliters?|ml|liters?|l|"
        r"pinch|pinches|dash|dashes|cloves?|sticks?)"
    )

    value = re.sub(
        rf"^{quantity_pattern}(?:\s*(?:-|to)\s*{quantity_pattern})?\s+{unit_pattern}\b\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        rf"^{quantity_pattern}\s+",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        rf"^{unit_pattern}\b\s+",
        "",
        value,
        flags=re.IGNORECASE,
    )

    value = re.sub(r"\s+", " ", value).strip()
    value = canonicalize_shopping_ingredient(value)
    return singularize_shopping_ingredient(value)


def canonicalize_shopping_ingredient(value):
    value = re.sub(r"\s+", " ", str(value or "").strip())
    value = re.sub(r"^of\s+", "", value, flags=re.IGNORECASE)
    value = re.sub(r"^(?:bunch|bunches)\s+(?=\w)", "", value, flags=re.IGNORECASE)
    return value.strip()


def singularize_shopping_ingredient(value):
    normalized = normalize_ingredient_key(value)
    singular_names = {
        "eggs": "egg",
        "lemons": "lemon",
        "limes": "lime",
        "onions": "onion",
        "tomatoes": "tomato",
        "potatoes": "potato",
        "carrots": "carrot",
        "cloves": "clove",
    }

    return singular_names.get(normalized, value)


def normalize_alternative_shopping_ingredient(value):
    value = re.sub(r",\s+or\s+", " or ", str(value or "").strip(), flags=re.IGNORECASE)
    quantity_pattern = rf"(?:\d+(?:[./]\d+)?|\d+\s+\d+/\d+|[{FRACTION_CHARS}])+"
    unit_pattern = (
        r"(?:cups?|c|teaspoons?|tsp\.?|tablespoons?|tbsp\.?|pounds?|lbs?\.?|"
        r"ounces?|oz\.?|grams?|g|kilograms?|kg|milliliters?|ml|liters?|l|"
        r"pinch|pinches|dash|dashes|cloves?|sticks?)"
    )
    match = re.match(
        rf"^(?:{quantity_pattern}(?:\s*(?:-|to)\s*{quantity_pattern})?\s+{unit_pattern}\s+)?"
        rf"(?P<first>.+?)\s+or\s+"
        rf"(?:{quantity_pattern}(?:\s*(?:-|to)\s*{quantity_pattern})?\s+{unit_pattern}\s+)?"
        rf"(?P<second>.+)$",
        value,
        flags=re.IGNORECASE,
    )

    if not match:
        return ""

    first = strip_leading_amount(match.group("first"))
    second = strip_leading_amount(match.group("second"))

    if not first or not second:
        return ""

    return f"{first} OR {second}"


def strip_leading_amount(value):
    value = re.sub(r"\s+", " ", str(value or "").strip())
    quantity_pattern = rf"(?:\d+(?:[./]\d+)?|\d+\s+\d+/\d+|[{FRACTION_CHARS}])+"
    unit_pattern = (
        r"(?:cups?|c|teaspoons?|tsp\.?|tablespoons?|tbsp\.?|pounds?|lbs?\.?|"
        r"ounces?|oz\.?|grams?|g|kilograms?|kg|milliliters?|ml|liters?|l|"
        r"pinch|pinches|dash|dashes|cloves?|sticks?)"
    )

    value = re.sub(
        rf"^{quantity_pattern}(?:\s*(?:-|to)\s*{quantity_pattern})?\s+{unit_pattern}\b\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        rf"^{quantity_pattern}\s+",
        "",
        value,
        flags=re.IGNORECASE,
    )

    return value.strip()


@adaptive.track_extraction
def extract_recipe_from_url(recipe_url, progress_callback=None):
    recipe_url = str(recipe_url or "").strip()

    if not recipe_url:
        return {
            "ok": False,
            "error": "Missing recipe URL.",
            "ingredients": [],
        }

    try:
        def report(message, summary=None):
            if progress_callback:
                progress_callback(message, summary)

        print("\n==================================================")
        print("Recipe 1/1")
        print(recipe_url)
        print("==================================================")

        if is_social_video_url(recipe_url):
            return extract_recipe_from_social_video_url(recipe_url, progress_callback=report)

        report(
            "downloading webpage HTML...",
            "Opening the recipe URL and saving the page HTML.",
        )
        html_text, page_text = fetch_recipe_page(recipe_url, progress_callback=report)

        if not page_text:
            return {
                "ok": False,
                "source_url": recipe_url,
                "error": "No page text found.",
                "ingredients": [],
            }

        structured_json_data = extract_recipe_from_structured_data(recipe_url, html_text)

        force_openai = os.getenv("FORCE_OPENAI_RECIPE_EXTRACTION") == "1"

        if structured_recipe_data_is_usable(structured_json_data) and not force_openai:
            normalize_extracted_ingredient_fields(structured_json_data, source_text=page_text)
            normalize_extracted_equipment_fields(structured_json_data)
            save_extracted_recipe_json(recipe_url, structured_json_data, source_text=page_text)
            print("Structured recipe data found; using recipe card for fast extraction.")
            report(
                "recipe card found - extracted without OpenAI API fallback.",
                "Recipe-card HTML was enough to extract ingredients and instructions.",
            )
            return build_extract_result(recipe_url, structured_json_data, "structured_data")

        if structured_json_data:
            print("Structured recipe data found, but API extraction was forced.")

        if not os.getenv("OPENAI_API_KEY"):
            return {
                "ok": False,
                "source_url": recipe_url,
                "error": "Missing OPENAI_API_KEY environment variable.",
                "error_code": "OPENAI_API_KEY_MISSING",
                "error_message": "OPENAI_API_KEY is missing or invalid.",
                "technical_message": "Missing OPENAI_API_KEY environment variable.",
                "model": resolve_menu_model(),
                "model_used": resolve_menu_model(),
                "action": "read_text",
                "ingredients": [],
            }

        prompt_text = build_prompt(recipe_url, page_text)

        print("Sending to OpenAI API...")
        report(
            "sending webpage content to OpenAI API...",
            "No complete recipe card was found, so OpenAI is extracting from the page content.",
        )
        with adaptive.job_hooks(progress=report):
            response_text = adaptive.recipe_call(send_prompt_to_openai, prompt_text)

        raw_api_path = RAW_FOLDER / f"{safe_filename(recipe_url)}_API_RESPONSE.txt"
        raw_api_path.write_text(response_text, encoding="utf-8")

        success, json_data = save_json_response(
            recipe_url,
            response_text,
            html_text=html_text,
            source_text=page_text,
        )

        if not success or not json_data:
            return {
                "ok": False,
                "source_url": recipe_url,
                "error": "Invalid JSON returned by OpenAI.",
                "ingredients": [],
            }

        return build_extract_result(recipe_url, json_data, "openai")

    except Exception as exc:
        if is_job_cancelled_exception(exc):
            raise
        error_code, error_message = classify_vision_ai_exception(exc)
        openai_error_code, openai_error_param = get_openai_error_code_and_param(exc)
        print(
            "[OpenAI] action=recipe-text-extraction "
            f"model={resolve_menu_model()} exception_type={type(exc).__name__} "
            f"openai_error_code={openai_error_code or 'n/a'} "
            f"openai_error_param={openai_error_param or 'n/a'} "
            f"final_error_code={error_code}"
        )
        return {
            "ok": False,
            "source_url": recipe_url,
            "error": error_message or str(exc),
            "error_code": error_code,
            "error_message": error_message or str(exc),
            "technical_message": str(exc),
            "model": resolve_menu_model(),
            "model_used": resolve_menu_model(),
            "action": "read_text",
            "ingredients": [],
        }
