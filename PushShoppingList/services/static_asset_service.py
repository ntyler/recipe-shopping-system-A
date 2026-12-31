"""Version and serve packaged UI assets independently of private workspace data."""

import gzip
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from flask import current_app, g, request, send_file
from werkzeug.utils import safe_join


TEXT_ASSETS = {".js", ".css", ".svg", ".json"}
ASSET_EXTENSIONS = TEXT_ASSETS | {".png", ".jpg", ".jpeg", ".webp", ".woff2"}
MAX_COMPRESS_SIZE = 4 * 1024 * 1024

# Fixed, public resources only. Keep relative URLs in the original directory
# and preserve the order of classic scripts and the stylesheet cascade.
RECIPE_BUNDLES = {
    "css/recipe-membership.bundle.css": ("recipe-membership", "recipe-library-plan"),
    "js/recipe-membership.bundle.js": ("recipe-membership", "recipe-library-plan", "recipe-collection-actions"),
    "css/workspace.bundle.css": ("shopping-workspace", "workspace-history", "pantry-shopping", "shopping-selection", "purchase-history", "price-comparison", "ingredient-classifications"),
    "js/shopping.bundle.js": (
        "notifications", "pantry-shopping", "shopping-totals", "shopping-estimates", "shopping-sections", "shopping-freehand",
        "shopping-freehand-view", "shopping-editor", "recipe-selection", "shopping-selection", "purchase-history", "shopping-workspace", "price-comparison", "ingredient-classifications",
        "edit-history", "workspace-history", "field-history",
    ),
    "js/app-catalogs.bundle.js": (
        "store-sections/StoreSectionColorMap", "store-sections/StoreSectionBadge",
        "store-sections/StoreSectionDisplay", "store-sections/StoreSectionEditor",
        "currency-data", "country-territory-catalog",
    ),
    "js/ingredient-tools.bundle.js": ("editor-utils", "ingredient-assessments", "food-label-scanner", "food-questions"),
    "css/recipe-preview.bundle.css": (
        "ingredient-choices", "recipe-preview", "food-rule-workspace", "package-scanner",
    ),
    "css/recipe-editor.bundle.css": (
        "recipe-edit-summary", "recipe-edit-sources", "recipe-preview-sources", "recipe-edit-cover-dialog",
    ),
    "css/recipe-display.bundle.css": (
        "light-mode", "light-mode-recipes", "light-mode-reference", "recipe-discovery",
        "food-questions", "food-label-scanner", "restaurant-editor",
    ),
    "js/recipe-preview.bundle.js": (
        "ingredient-choices", "meal-plan-schedule", "meal-plan-panel", "meal-plan-shopping",
        "planner-recipes", "planner-stream", "planner-views", "recipe-preview-renderer", "recipe-relationships", "recipe-related", "recipe-reading", "recipe-preview", "recipe-edit-guard",
        "restaurant-editor", "restaurant-autofill",
    ),
    "js/recipe-editor.bundle.js": (
        "recipe-ai-impact", "recipe-edit-summary", "recipe-ai-tool-help", "recipe-edit-sections",
        "recipe-edit-sources", "recipe-preview-sources", "edit-history", "recipe-edit-history",
        "recipe-edit-cover-dialog",
    ),
}


def accepts_gzip():
    return request.accept_encodings.best_match(["gzip", "identity"]) == "gzip"


@lru_cache(maxsize=512)
def _fingerprint(path, mtime_ns, size):
    return sha256(path.read_bytes()).hexdigest()[:24]


@lru_cache(maxsize=128)
def _compressed(path, version):
    return gzip.compress(path.read_bytes(), compresslevel=6, mtime=0)


def _asset(filename):
    # Exclude user uploads and generated files, which have separate policies.
    if not filename or not filename.startswith(("css/", "js/", "vendor/", "images/")):
        return None
    if ".." in filename.split("/") or "\\" in filename:
        return None
    joined = safe_join(current_app.static_folder, filename)
    if not joined:
        return None
    path = Path(joined)
    if path.suffix.lower() not in ASSET_EXTENSIONS:
        return None
    try:
        stat = path.stat()
        return path, stat, _fingerprint(path, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


@lru_cache(maxsize=12)
def _build_bundle(parts, is_script):
    separator = b"\n;\n" if is_script else b"\n"
    body = separator.join(path.read_bytes() for path, _ in parts)
    version = sha256(body).hexdigest()[:24]
    return version, body, gzip.compress(body, compresslevel=6, mtime=0)


def _bundle(filename):
    folder, extension = filename.split("/")[0], Path(filename).suffix
    parts = []
    for name in RECIPE_BUNDLES[filename]:
        asset = _asset(f"{folder}/{name}{extension}")
        if not asset:
            raise FileNotFoundError(name)
        path, _, fingerprint = asset
        parts.append((path, fingerprint))
    return _build_bundle(tuple(parts), extension == ".js")


def version_asset_url(endpoint, values):
    if endpoint == "static":
        if values.get("filename") in RECIPE_BUNDLES:
            values["v"] = _bundle(values["filename"])[0]
            return
        asset = _asset(values.get("filename"))
        if asset:
            # Many templates used the parent bundle's version for other files.
            values["v"] = asset[2]


def warm_startup_resources(app):
    """Compile the common shell once before serving, without rendering any user data."""
    with app.app_context():
        for name in (
            "public_auth.html", "index.html", "layouts/app_layout.html",
            "master_data.html", "layouts/master_workspace.html", "partials/master_batch.html",
            "includes/master_data_controls.html", "includes/master_data_tabs.html",
            "condition_library.html", "cuisine_categories.html",
            "restaurant_sources.html", "partials/restaurant_source_editor.html",
            "includes/app_shell_macros.html", "includes/app_header.html",
            "includes/app_sidebar.html", "includes/settings_navigation.html",
            "includes/app_navigation_sections.html", "includes/app_plan_promo.html",
            "includes/nutrition_macros.html",
            "includes/public_page_macros.html", "includes/public_theme_head.html",
            "includes/app_mobile_navigation.html", "includes/settings_initial_view.html",
            "sections/public_auth_card.html", "sections/rules_editor.html",
            "sections/feedback_support.html", "sections/home_address.html",
            "sections/job_activity.html", "sections/chatgpt_models.html",
            "sections/app_workspaces.html", "sections/settings_workspace.html",
            "sections/user_account.html", "sections/home_meals.html",
            "sections/current_recipe_url_log.html", "sections/mobile_cookbooks.html",
            "recipe_edit_page.html", "recipes.html", "cookbooks.html", "includes/cookbook_preload.html", "menus/library.html", "menus/library_body.html", "includes/recipe_title.html", "sections/recipe_discovery.html",
        ):
            app.jinja_env.get_template(name)
        for name in RECIPE_BUNDLES:
            _bundle(name)
        # Avoid compressing the flag sprite on the first recipe that uses it.
        for name in (
            "css/app.css", "js/app.js", "vendor/flag-icons/flags-4x3.svg",
            "css/recipe-reading.css", "js/recipe-discovery.js",
            "css/mobile-cookbooks.css", "css/mobile-recipes.css", "js/mobile-cookbooks.js", "js/mobile-recipes.js",
            "js/cookbook-collection.js", "js/menu-library.js", "css/menu-library.css", "css/recipe-library.css", "js/recipe-library.js", "css/recipe-pdfs.css", "js/recipe-pdfs.js",
            "js/recipe-preview-review.js", "js/food-rule-workspace.js", "js/package-scanner.js",
            "css/notifications.css", "css/personal-profiles.css", "js/personal-profiles.js",
            "js/interface-preferences.js", "js/device-sign-out.js", "js/cuisine-icon-visuals.js",
            "js/master-tables.js", "css/master-tables.css", "js/master-data.js",
            "js/restaurant-sources.js", "css/restaurant-sources.css",
            "js/master-data-navigation.js", "js/pdf-publication.js", "js/recipe-preview-position.js",
            "js/recipe-preview-picker.js", "js/recipe-preview-unit.js", "js/recipe-preview-edit-controls.js",
        ):
            asset = _asset(name)
            if asset and 1024 <= asset[1].st_size <= MAX_COMPRESS_SIZE:
                _compressed(asset[0], asset[2])
        # Parse the packaged symbols once, before the first tagged recipe.
        from .recipe_preview_service import preview_flag_symbols
        preview_flag_symbols()


def public_asset_response():
    filename = request.view_args.get("filename")
    if filename in RECIPE_BUNDLES:
        version, plain, compressed = _bundle(filename)
        compressible = True
        zipped = accepts_gzip() and not request.headers.get("Range")
        source = BytesIO(compressed if zipped else plain)
        modified = None
    else:
        asset = _asset(filename)
        if not asset:
            return None
        path, stat, version = asset
        compressible = path.suffix.lower() in TEXT_ASSETS and 1024 <= stat.st_size <= MAX_COMPRESS_SIZE
        zipped = compressible and accepts_gzip() and not request.headers.get("Range")
        source = BytesIO(_compressed(path, version)) if zipped else path
        modified = stat.st_mtime
    response = send_file(
        source, download_name=Path(filename).name, last_modified=modified,
        etag=version + ("-gzip" if zipped else ""), conditional=True,
    )
    if zipped:
        response.headers["Content-Encoding"] = "gzip"
    if compressible:
        response.vary.add("Accept-Encoding")
    if request.args.get("v") == version:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "no-cache"
    g.serving_public_asset = True
    return response
