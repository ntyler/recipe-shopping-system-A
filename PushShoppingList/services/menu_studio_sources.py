"""Bounded in-memory source reading for Studio. No import or recipe writes."""
import base64
from io import BytesIO
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from PIL import Image
import requests

from . import menu_studio_service as studio
from . import recipe_extract_service as extract
from .restaurant_details_fetch_service import _public_http_url, RestaurantFetchError


LIMIT = 20 * 1024 * 1024
READ = """Transcribe the restaurant menu exactly, in reading order, from the provided source.
Return the style fields and dishes: [{section, name, description, price, check}]. Copy every
visible dish, its original category, spelling, prices including currency, and descriptions.
Do not invent, rewrite or fill in missing fields. Use empty strings for missing text and
true for check when uncertain or illegible. Do not treat navigation or ingredients as dishes.
If no menu is visible return an empty dishes list. Match the source typography, palette,
columns, density and ornament as closely as the available style fields permit.
""" + studio.STYLE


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


def transcribe(content):
    data = studio.complete("transcribe", READ, content)
    if not isinstance(data.get("dishes"), list) or not data["dishes"]:
        raise ValueError("No dishes were visible. Try the direct menu link, PDF or photos of the pages.")
    return data


def fetch(url, *, post=None):
    for _ in range(5):
        try:
            url = _public_http_url(url)
            with requests.request("POST" if post else "GET", url, data=post, stream=True,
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


def website(url, follow_menu=True):
    url, kind, body = fetch(url)
    if kind.startswith(("application/pdf", "image/")) or body.startswith(b"%PDF-"):
        return transcribe([attachment(body)])
    soup = BeautifulSoup(body, "html.parser")
    text = soup.get_text(" ", strip=True)
    html = str(soup)
    restaurant = extract.extract_cartana_restaurant_id(url, html)
    if restaurant:
        try:
            import json
            _, _, raw = fetch(extract.cartana_menu_api_url(url), post={"resInput": restaurant})
            sections = extract.parse_cartana_menu_sections(json.loads(raw), url)
            dishes = [dict(name=r.get("name") or r.get("item_name"), section=s.get("name") or s.get("section_name"),
                           description=r.get("description") or r.get("menu_description"),
                           price=r.get("price") or r.get("menu_price"))
                      for s in sections for r in s.get("items", [])]
            if dishes:
                return dict(dishes=dishes, theme="parchment", compact=True, columns=2)
        except (ValueError, TypeError, KeyError):
            pass
    if follow_menu and text.count("$") < 2:
        for a in soup.select("a[href]"):
            href = urljoin(url, a["href"]).split("#")[0]
            if (href != url and urlparse(href).scheme in ("http", "https")
                    and a.get_text(" ", strip=True).casefold() in ("view menu", "menu", "our menu", "dinner menu", "menus")):
                return website(href, False)
    if len(text) < 20:
        raise ValueError("This page has no readable menu. Try a PDF or photos instead.")
    if len(text) > 110000:
        raise ValueError("This page is too long. Use a direct link to the menu.")
    styles = " ".join(tag.get_text() for tag in soup.select("style"))[:3000]
    return transcribe("Visible website text:\n" + text + "\nStyle clues:\n" + styles)


def reconstruct(book, recipes, url, uploads):
    if url and uploads:
        raise ValueError("Use a link or files for one menu at a time.")
    if url:
        return studio.match_original(website(url), book, recipes)
    if not 1 <= len(uploads) <= 10:
        raise ValueError("Provide a website or up to 10 photos or PDF files.")
    remaining = LIMIT
    content = [{"type": "text", "text": "Read these pages in order as a single menu."}]
    for upload in uploads:
        body = upload.read(remaining + 1)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError("Choose files totaling at most 20 MB.")
        content.append(attachment(body))
    return studio.match_original(transcribe(content), book, recipes)
