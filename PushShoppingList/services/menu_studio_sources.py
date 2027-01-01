"""Bounded in-memory source reading for Studio. No import or recipe writes."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import re
from io import BytesIO
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from PIL import Image
import requests

from . import menu_studio_service as studio
from . import menu_brand_service as branding
from . import menu_identity as identity
from . import recipe_extract_service as extract
from .restaurant_details_fetch_service import _public_http_url, RestaurantFetchError


LIMIT = 20 * 1024 * 1024
READ = """Transcribe the restaurant menu exactly, in reading order, from the provided source.
Return sectionDetails: [{name: exact section name, note: printed ordering or service notes}],
and dishes: [{section, name, code, spicy, breakBefore, description, price, check}].
Keep each printed item code or prefix separate from the name. Use empty code if absent.
Set spicy true only for explicit chili icons or spice markings, never inferred from names.
Set breakBefore true for the first dish after a divider within a section. Skip empty dividers.
For category photos in the first page of an uploaded file, include an optional imageBox in
the matching sectionDetails entry, normalized like bannerBox. Never include the surrounding text.
Copy every
visible dish, its original category, spelling, prices including currency, and descriptions.
Do not invent, rewrite or fill in missing fields. Use empty strings for missing text and
true for check when uncertain or illegible. Do not treat navigation or ingredients as dishes.
If no menu is visible return an empty dishes list. Match the source typography, palette,
columns, density and ornament as closely as the original.
""" + branding.FILE_DESIGN


def attachment(content):
    if content.startswith(b"%PDF-"):
        kind = "application/pdf"
    else:
        try:
            with Image.open(BytesIO(content)) as image:
                if image.format not in ("JPEG", "PNG", "WEBP") or image.width * image.height > 32000000:
                    raise ValueError("Use a JPEG, PNG or WebP photo under 32 megapixels.")
                kind = Image.MIME[image.format]
                image.verify()
        except (Image.DecompressionBombError, OSError, SyntaxError, KeyError):
            raise ValueError("Choose a readable menu photo or PDF.") from None
    encoded = "data:" + kind + ";base64," + base64.b64encode(content).decode("ascii")
    if kind == "application/pdf":
        return {"type": "file", "file": {"filename": "menu.pdf", "file_data": encoded}}
    return {"type": "image_url", "image_url": {"url": encoded, "detail": "high"}}


def transcribe(content, first=None, design_only=False):
    if design_only:
        data = studio.complete("branding", branding.FILE_DESIGN + " Return design only. Omit dishes.", content)
    else:
        data = studio.complete("transcribe", READ, content)
    if first:
        identity.apply_profile(data, branding.file_profile(data, first))
    if not design_only:
        for i, section in enumerate(data.get("sectionDetails") or []):
            if isinstance(section, dict):
                box = section.get("imageBox")
                section["image"] = identity.image_data(first, banner=True, box=box) if first and box and i < 8 else ""
    if design_only:
        return data
    if not isinstance(data.get("dishes"), list) or not data["dishes"]:
        raise ValueError("No dishes were visible. Try the direct menu link, PDF or photos of the pages.")
    return data


def fetch(url, *, post=None):
    for _ in range(5):
        try:
            url = _public_http_url(url)
            with requests.request("POST" if post is not None else "GET", url, data=post, stream=True,
                                  headers=extract.menu_page_request_headers(), allow_redirects=False,
                                  timeout=(6, 18)) as response:
                if response.is_redirect and not post:
                    url = urljoin(url, response.headers["Location"])
                    continue
                response.raise_for_status()
                body = bytearray()
                for block in response.iter_content(65536):
                    body.extend(block)
                    if len(body) > LIMIT:
                        raise ValueError("The source exceeds 20 MB. Upload fewer pages at a time.")
                return url, response.headers.get("Content-Type", "").lower(), bytes(body)
        except RestaurantFetchError as exc:
            raise ValueError(str(exc)) from None
        except requests.RequestException:
            raise ValueError("Could not read this website. Try a direct menu URL or upload a copy.") from None
    raise ValueError("Too many redirects. Use the direct menu link.")


def cartana_content(payload, url, restaurant, html):
    """Keep ordering labels and section art outside the recipe name and description."""
    sections = extract.parse_cartana_menu_sections(payload, url)
    labels = {item.get("menuItemId"): (item.get("menuItemData") or {}).get("itemLabel")
              for section in payload for item in section.get("itemList") or [] if item.get("menuItemId")}
    dishes, details, photos = [], [], []
    for section in sections:
        items = section["items"]
        name = section["section_name"]
        detail = dict(name=name, note=section.get("description") or "")
        details.append(detail)
        mid = items[0].get("menu_id") if items else ""
        if (len(photos) < 32 and "fileDownloadAction.action?fileID=" in html
                and re.fullmatch(r"MEN[0-9]+", mid or "") and re.fullmatch(r"RES[0-9]+", restaurant)):
            photos.append((detail, urljoin(url, f"fileDownloadAction.action?fileID={mid}_{restaurant}")))
        for row in items:
            dishes.append(dict(name=row["item_name"], section=name, code=labels.get(row.get("menu_item_id")),
                               spicy=row.get("is_spicy", False), description=row["description"], price=row["price"]))

    # The source includes the same optional photo slot even for sections with no photo.
    # Fetch only restaurant-hosted slots. Never use a model-provided URL.
    def photo(path):
        try:
            _, kind, content = fetch(path)
            if kind.startswith("image/") and len(content) <= 4 * 1024 * 1024:
                return identity.image_data(content, banner=True)
        except ValueError:
            pass
        return ""

    if photos:
        remaining = 6_000_000
        with ThreadPoolExecutor(max_workers=4) as pool:
            for (detail, _), image in zip(photos, pool.map(photo, [path for _, path in photos])):
                if image and len(image) <= remaining:
                    detail["image"] = image
                    remaining -= len(image)
    return dishes, [d for d in details if d["note"] or d.get("image")]


def website(url, follow_menu=True, *, design_only=False, redirects=0):
    url, kind, body = fetch(url)
    if kind.startswith(("application/pdf", "image/")) or body.startswith(b"%PDF-"):
        return transcribe([attachment(body)], body, design_only)
    soup = BeautifulSoup(body, "html.parser")
    text = soup.get_text(" ", strip=True)
    html = str(soup)
    refresh = soup.find("meta", attrs={"http-equiv": lambda v: v and v.lower() == "refresh"})
    if refresh and redirects < 2:
        target = re.search(r"url\s*=\s*([^;]+)", refresh.get("content", ""), re.I)
        if target:
            return website(urljoin(url, target[1].strip(" '\"")), follow_menu,
                           design_only=design_only, redirects=redirects+1)
    restaurant = extract.extract_cartana_restaurant_id(url, html)
    if not restaurant and "T1/js/common.js" in html and "index_home.action" in url:
        info = json.loads(fetch(urljoin(url, "getCompanyInfo_home.action"), post={"pageType": "D"})[2])
        locations = info.get("restaurantList", [])
        if len(locations) == 1 and re.fullmatch(r"RES\d+", locations[0].get("restaurantId", "")):
            return website(urljoin(url, "menu_home.action?resInput=" + locations[0]["restaurantId"]),
                           False, design_only=design_only)
    dishes, details = [], []
    if restaurant and not design_only:
        try:
            _, _, raw = fetch(extract.cartana_menu_api_url(url), post={"resInput": restaurant})
            dishes, details = cartana_content(json.loads(raw), url, restaurant, html)
        except (ValueError, TypeError, KeyError):
            pass
    if not dishes and follow_menu and text.count("$") < 2:
        for a in soup.select("a[href]"):
            href = urljoin(url, a["href"]).split("#")[0]
            if (href != url and urlparse(href).scheme in ("http", "https")
                    and a.get_text(" ", strip=True).casefold() in ("view menu", "menu", "our menu", "dinner menu", "menus")):
                return website(href, False, design_only=design_only)
    if design_only or dishes:
        analysis = branding.analyze_website(fetch, url, soup, restaurant, dishes)
        return identity.apply_profile(dict(analysis, dishes=dishes, sectionDetails=details), analysis["brand"])
    if len(text) < 20:
        raise ValueError("This page has no readable menu. Try a PDF or photos instead.")
    if len(text) > 110000:
        raise ValueError("This page is too long. Use a direct link to the menu.")
    styles = " ".join(tag.get_text() for tag in soup.select("style"))[:3000]
    data = transcribe("Visible website text:\n" + text + "\nStyle clues:\n" + styles)
    if soup.select_one("link[rel~=stylesheet], img[src], style"):
        analysis = branding.analyze_website(fetch, url, soup, restaurant, data["dishes"])
        return identity.apply_profile(data, analysis["brand"])
    if isinstance(data.get("brand"), dict) and data["brand"]:
        identity.apply_profile(data, identity.profile(data["brand"]))
    return data


def read_reference(url, uploads, *, design_only=False):
    if url and uploads:
        raise ValueError("Use a link or files for one menu at a time.")
    if url:
        return website(url, design_only=design_only)
    if not 1 <= len(uploads) <= 10:
        raise ValueError("Provide a website or up to 10 photos or PDF files.")
    remaining = LIMIT
    content = [{"type": "text", "text": "Read these pages in order as a single menu."}]
    first = None
    for upload in uploads:
        body = upload.read(remaining + 1)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError("Choose files totaling at most 20 MB.")
        if first is None:
            first = body
        content.append(attachment(body))
    return transcribe(content, first, design_only)


def reconstruct(book, recipes, url, uploads):
    return studio.match_original(read_reference(url, uploads), book, recipes)
