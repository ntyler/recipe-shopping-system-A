"""Resolve account-specific store artwork from manual uploads or public websites."""
from hashlib import sha256
import http.client
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from bs4 import BeautifulSoup
from PIL import Image, ImageChops, ImageOps

# Share the existing public-address checks and DNS-pinned TLS transport.
from .health_reference_source import _PinnedHTTPS, ReviewError
from .storage_service import scoped_extractor_data_path


_CACHE = scoped_extractor_data_path("store-logos")
_UPLOADS = scoped_extractor_data_path("store-logo-uploads")
_UPLOAD_LIMIT = 5 * 1024 * 1024
_UPLOAD_FORMATS = ("PNG", "JPEG", "WEBP")
_UPLOAD_REF = re.compile(r"upload-[a-f0-9]{32}")
_LOCKS = [threading.Lock() for _ in range(16)]
_MISS_TTL = 24 * 60 * 60
_MAX_BYTES = 1_500_000


def _host(parts):
    if (parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None
            or parts.port not in (None, 443 if parts.scheme == "https" else 80)):
        return ""
    host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if (len(host) > 253 or "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)
            or host.endswith((".localhost", ".local", ".internal", ".invalid", ".test", ".example"))
            or not re.search(r"[a-z]", host.split(".")[-1])):
        return ""
    return host


def website(value):
    """Discard paths, searches and fragments. Even an HTTP shopping link uses HTTPS for artwork."""
    try:
        raw = str(value or "").strip()
        if "\\" in raw or any(ord(c) < 32 for c in raw):
            return ""
        host = _host(urlsplit(raw))
        return "https://" + host if host else ""
    except ValueError:
        return ""


def _site_id(site):
    return sha256(site.encode("ascii")).hexdigest()[:32]


def store_website(store, homepage_url):
    return website(homepage_url) or website(store.get("url")) or website(store.get("urlStoreSelector"))


def uploaded_ref(store):
    ref = store.get("logo_upload")
    return ref if isinstance(ref, str) and _UPLOAD_REF.fullmatch(ref) else None


def logo_sources(stores):
    from .store_settings_service import DEFAULT_STORES

    # Resolve older records on read. Only the image endpoint contacts a store.
    for key, store in stores.items():
        if not isinstance(store, dict):
            continue
        if ref := uploaded_ref(store):
            yield key, None, ref
            continue
        if key in DEFAULT_STORES:
            continue
        site = website(store.get("logo_site")) or store_website(store, store.get("homepage_url"))
        if site:
            yield key, site, _site_id(site)


def logo_catalog(stores):
    sources = {}
    for key, _, ref in logo_sources(stores):
        sources[key] = ref
        # Receipts and purchase history sometimes retain only a display name.
        name = str(stores[key].get("label") or "").strip().lower()
        if name and name not in stores:
            sources.setdefault(name, ref)
    return sources


def read_logo(stores, ref):
    # Only use a validated reference from the current account, never a URL path component.
    for _, site, token in logo_sources(stores):
        if token == ref:
            png = cached_logo(site) if site else (_UPLOADS / (token + ".png")).read_bytes()
            return _fit_saved_logo(png, uploaded=not site) if png else png
    raise KeyError(ref)


def prepare_upload(file, *, cropped=False):
    if not file:
        return None
    data = file.read(_UPLOAD_LIMIT + 1)
    if len(data) > _UPLOAD_LIMIT:
        raise ValueError("Choose a logo that’s 5 MB or smaller.")
    try:
        png = _thumbnail(data, formats=_UPLOAD_FORMATS, cropped=cropped)
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, IndexError, OverflowError):
        png = None
    if not png:
        raise ValueError("Choose a valid PNG, JPG or WebP logo at least 12 pixels on each side and up to 6 megapixels.")
    return png


def save_upload(png):
    ref = "upload-" + uuid4().hex
    path = _UPLOADS / (ref + ".png")
    try:
        path.write_bytes(png)
    except OSError:
        discard_upload(ref)
        raise
    return ref


def discard_upload(ref):
    if not ref or not _UPLOAD_REF.fullmatch(ref):
        return
    try:
        (_UPLOADS / (ref + ".png")).unlink(missing_ok=True)
    except OSError:
        # The reference is already revoked. Cleanup must not turn a completed save into a failed one.
        logging.getLogger(__name__).warning("Could not remove an unused store logo.", exc_info=True)


def _read(url, deadline, *, page=False):
    """Follow a short redirect chain, pinning every TLS connection to a vetted public IP."""
    for _ in range(4):
        parts = urlsplit(url)
        host = _host(parts)
        remaining = deadline - time.monotonic()
        if not host or parts.scheme != "https" or remaining <= 0 or len(url) > 4096 or "\\" in url:
            return None
        conn = _PinnedHTTPS(host, timeout=min(3, remaining))
        try:
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            conn.request("GET", path, headers={
                "User-Agent": "AIPantry-StoreLogo/1.0",
                "Accept": "text/html,application/xhtml+xml" if page else "image/*",
            })
            with conn.getresponse() as response:
                if response.status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location")
                    if not location:
                        return None
                    url = urljoin(url, location)
                    continue
                if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                    return None
                mime = response.headers.get_content_type()
                if page and mime not in ("text/html", "application/xhtml+xml"):
                    return None
                if not page and not (mime.startswith("image/") or mime == "application/octet-stream"):
                    return None
                body = bytearray()
                while len(body) < _MAX_BYTES and time.monotonic() < deadline:
                    chunk = response.read1(min(32768, _MAX_BYTES - len(body)))
                    if not chunk:
                        return url, bytes(body)
                    body.extend(chunk)
                # A long page's head is still useful. Never decode a truncated image.
                return (url, bytes(body)) if page and body else None
        finally:
            conn.close()
    return None


def _candidates(url, html):
    soup = BeautifulSoup(html.decode("utf-8", errors="replace"), "html.parser")
    for script in soup.find_all("script", type="application/ld+json", limit=10):
        try:
            data = json.loads(script.string or "")
        except (ValueError, RecursionError):
            continue
        nodes = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            nodes.extend(data["@graph"])
        for node in nodes[:100]:
            if not isinstance(node, dict):
                continue
            logo = node.get("logo")
            if isinstance(logo, dict):
                logo = logo.get("url") or logo.get("contentUrl")
            if isinstance(logo, str) and logo:
                yield urljoin(url, logo)
    for tag in soup.select('meta[itemprop="logo"][content], meta[property="og:logo"][content]'):
        yield urljoin(url, tag["content"])
    for img in soup.find_all("img", src=True, limit=24):
        description = " ".join(str(img.get(k, "")) for k in ("src", "alt", "id", "class", "itemprop"))
        if "logo" in description.lower() and not img.find_parent("footer"):
            yield urljoin(url, img["src"])
    icons = []
    for link in soup.find_all("link", href=True, rel=True, limit=200):
        rel = {r.lower() for r in link["rel"]}
        if not rel.intersection({"apple-touch-icon", "apple-touch-icon-precomposed", "icon"}):
            continue
        sizes = re.findall(r"\b(\d{1,4})x\d+\b", str(link.get("sizes", "")), re.I)
        size = max(map(int, sizes), default=180 if "icon" not in rel else 16)
        icons.append((size, urljoin(url, link["href"])))
    for _, icon in sorted(icons, key=lambda item: -item[0]):
        yield icon


def _trim_margins(pixels):
    """Remove empty outer rows and columns. Never erase pixels inside the artwork."""
    alpha = pixels.getchannel("A")
    box = alpha.point(lambda value: 255 if value > 8 else 0).getbbox()
    if not box:
        return pixels
    # Only treat white as paper on an opaque rectangle. White artwork on transparent
    # backgrounds, outlines, counters and light lettering must survive intact.
    if alpha.crop(box).getextrema()[0] >= 248:
        r, g, b = pixels.crop(box).convert("RGB").split()
        darkest = ImageChops.darker(r, ImageChops.darker(g, b))
        ink = darkest.point(lambda value: 255 if value < 248 else 0).getbbox()
        if ink and ink[2] - ink[0] >= 2 and ink[3] - ink[1] >= 2:
            box = (box[0] + ink[0], box[1] + ink[1], box[0] + ink[2], box[1] + ink[3])
    if box == (0, 0, *pixels.size):
        return pixels
    return pixels.crop(box)


def _png(pixels):
    out = BytesIO()
    pixels.save(out, format="PNG")
    return out.getvalue()


def _fit_saved_logo(png, *, uploaded):
    # Older website caches and uploads predate trimming. Adapt them on read, keeping
    # the original files intact. The crop editor exports a fixed 256 × 150 frame.
    with Image.open(BytesIO(png), formats=("PNG",)) as image:
        if uploaded and image.size == (256, 150):
            return png
        pixels = image.convert("RGBA")
        trimmed = _trim_margins(pixels)
        return png if trimmed is pixels else _png(trimmed)


def _thumbnail(payload, *, formats=("PNG", "JPEG", "WEBP", "ICO", "GIF"), cropped=False):
    # Only decoded pixels survive. Never serve a remote SVG, HTML, or metadata.
    with Image.open(BytesIO(payload), formats=formats) as image:
        if min(image.size) < 12 or image.width * image.height > 6_000_000:
            return None
        pixels = ImageOps.exif_transpose(image).convert("RGBA")
        pixels.info.clear()
        if not pixels.getbbox():
            return None
        # Trim before shrinking so a small mark on a large white page stays sharp.
        if not (cropped and pixels.size == (256, 150)):
            pixels = _trim_margins(pixels)
        pixels.thumbnail((256, 192), Image.Resampling.LANCZOS)
        return _png(pixels)


def discover(site):
    deadline = time.monotonic() + 9
    errors = (OSError, ValueError, http.client.HTTPException, ReviewError)
    image_errors = errors + (Image.DecompressionBombError, SyntaxError, IndexError, OverflowError)
    try:
        page = _read(site + "/", deadline, page=True)
    except errors:
        page = None
    url, html = page or (site + "/", b"")
    try:
        candidates = list(dict.fromkeys(u for u in _candidates(url, html)
                                        if not urlsplit(u).path.lower().endswith(".svg")))[:4]
    except (ValueError, RecursionError):
        candidates = []
    for candidate in dict.fromkeys([*candidates, urljoin(url, "/favicon.ico")]):
        if time.monotonic() >= deadline:
            break
        try:
            result = _read(candidate, deadline)
            if result and (png := _thumbnail(result[1])):
                return png
        except image_errors:
            continue
    return b""


def cached_logo(site):
    """Cache by account and origin, including short-lived misses for sites without artwork."""
    ref = _site_id(site)
    path = Path(_CACHE) / (ref + ".png")
    with _LOCKS[int(ref[0], 16)]:
        try:
            stat = path.stat()
            if stat.st_size or time.time() - stat.st_mtime < _MISS_TTL:
                return path.read_bytes()
        except FileNotFoundError:
            pass
        png = discover(site)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(png)
        try:
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return png
