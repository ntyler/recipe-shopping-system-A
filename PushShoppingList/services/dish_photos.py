"""Restaurant-provided photos matched to stable menu item identifiers."""
from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

import requests
from PIL import Image
from werkzeug.datastructures import FileStorage


def photo_link(recipe_url, available):
    parsed = urlsplit(recipe_url)
    if parsed.scheme != "https" or not parsed.path.endswith("/menu_home.action"):
        return ""
    query = parse_qs(parsed.query)
    restaurant, menu, item = (query.get(k, [""])[0] for k in ("resInput", "menu_id", "menu_item_id"))
    if (menu, item) not in available:
        return ""
    key = f"{menu}_{item}_{restaurant}"
    if not re.fullmatch(r"MEN\d+_MIT\d+_RES\d+", key):
        return ""
    # Same public endpoint and identifier order used on Cartana's dish detail page.
    path = parsed.path.rsplit("/", 1)[0] + "/fileDownloadAction.action"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "fileID=" + key, ""))


def download(link, *, client=requests):
    from .restaurant_details_fetch_service import _public_http_url

    limit = 8 * 1024 * 1024
    with client.get(_public_http_url(link), timeout=(4, 9), stream=True, allow_redirects=False) as response:
        if response.status_code != 200 or not response.headers.get("Content-Type", "").lower().startswith("image/"):
            return None
        data = bytearray()
        for part in response.iter_content(65536):
            data.extend(part)
            if len(data) > limit:
                return None
        return bytes(data)


def save_photo(recipe_url, data):
    from . import recipe_edit_service as edit
    from .file_lock_service import workspace_write_lock

    if not data:
        return False
    with Image.open(BytesIO(data)) as image:
        if image.format not in ("JPEG", "PNG", "WEBP") or min(image.size) < 80 or image.width * image.height > 24000000:
            return False
        mime = image.get_format_mimetype()
        suffix = image.format.lower()
        image.verify()
    with workspace_write_lock("recipe-imports"):
        record = edit.load_recipe_output(recipe_url)
        if not record or record.get("source_url") != recipe_url or record.get("cover_image"):
            return False
        meta = edit.load_recipe_ingredients().get(edit.normalize_recipe_url_key(recipe_url)) or {}
        if meta.get("cover_image"):
            return False
        file = FileStorage(stream=BytesIO(data), filename="restaurant-dish." + suffix, content_type=mime)
        return bool(edit.save_recipe_cover_image_upload(recipe_url, file, restaurant_photo=True).get("ok"))


def import_photos(job_id, urls, available):
    from . import job_service as jobs
    from .job_tasks import ensure_not_cancelled

    matches = [(url, photo_link(url, available)) for url in urls] if available else []
    matches = [(url, link) for url, link in matches if link]
    count = 0
    # The same restaurant hosts all photos in one menu. Reuse its connection.
    errors = 0
    with requests.Session() as client:
        for index, (url, link) in enumerate(matches, 1):
            ensure_not_cancelled(job_id)
            jobs.update_job_progress(job_id, current_step=f"Checking restaurant photos · {index} of {len(matches)}")
            try:
                data = download(link, client=client)
                ensure_not_cancelled(job_id)
                if save_photo(url, data):
                    count += 1
                errors = 0
            except (ValueError, OSError, requests.RequestException, RuntimeError, Image.DecompressionBombError):
                errors += 1
                if errors == 3:
                    jobs.append_job_warning(job_id, "Restaurant photos are temporarily unavailable.")
                    break
    return count
