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


def version_asset_url(endpoint, values):
    if endpoint == "static":
        asset = _asset(values.get("filename"))
        if asset:
            # Many templates used the parent bundle's version for other files.
            values["v"] = asset[2]


def warm_startup_resources(app):
    """Compile the common shell once before serving, without rendering any user data."""
    with app.app_context():
        for name in (
            "public_auth.html", "index.html", "layouts/app_layout.html",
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
            "recipe_edit_page.html", "includes/recipe_title.html", "sections/recipe_discovery.html",
        ):
            app.jinja_env.get_template(name)
        for name in ("css/app.css", "js/app.js"):
            asset = _asset(name)
            if asset:
                _compressed(asset[0], asset[2])


def public_asset_response():
    asset = _asset(request.view_args.get("filename"))
    if not asset:
        return None
    path, stat, version = asset
    compressible = path.suffix.lower() in TEXT_ASSETS and 1024 <= stat.st_size <= MAX_COMPRESS_SIZE
    if compressible and accepts_gzip() and not request.headers.get("Range"):
        body = _compressed(path, version)
        response = send_file(
            BytesIO(body), download_name=path.name, last_modified=stat.st_mtime,
            etag=version + "-gzip", conditional=True,
        )
        response.headers["Content-Encoding"] = "gzip"
    else:
        response = send_file(path, etag=version, conditional=True)
    if compressible:
        response.vary.add("Accept-Encoding")
    if request.args.get("v") == version:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "no-cache"
    g.serving_public_asset = True
    return response
