"""Resolve account-specific store artwork from manual uploads or public websites."""
from dataclasses import dataclass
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
_ORIGINALS = scoped_extractor_data_path("store-logo-originals")
_UPLOAD_LIMIT = 5 * 1024 * 1024
_UPLOAD_FORMATS = ("PNG", "JPEG", "WEBP")
_UPLOAD_REF = re.compile(r"upload-[a-f0-9]{32}")
_HISTORY_LIMIT = 10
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


def crop_ref(store):
    crop = store.get("logo_crop")
    ref = crop.get("ref") if isinstance(crop, dict) else None
    return ref if isinstance(ref, str) and _UPLOAD_REF.fullmatch(ref) else None


def history(store):
    return store.get("logo_history", [])


def upload_refs(store):
    # Files can move between the current logo and its history without being copied.
    return {ref for version in (store, *history(store))
            for ref in (uploaded_ref(version), crop_ref(version)) if ref}


def history_entries(store):
    return [dict(id=v["id"], replaced_at=v["replaced_at"], cropped=bool(crop_ref(v)),
                 kind=v["kind"], remove=v["remove_logo_background"]) for v in history(store)]


def history_entry(store, version_id):
    return next((v for v in history(store) if v["id"] == version_id), None)


def history_image(version):
    if ref := crop_ref(version) or uploaded_ref(version):
        return _fit_saved_logo((_UPLOADS / (ref + ".png")).read_bytes(), uploaded=True)
    if site := website(version.get("logo_site")):
        return _fit_saved_logo((_CACHE / (_site_id(site) + ".png")).read_bytes(), uploaded=False)
    raise KeyError("No raster logo")


def archive_replacement(key, old, store):
    """Archive changes of artwork, excluding ordinary edits and reframing the same source."""
    from .store_settings_service import DEFAULT_STORES

    _, old_site, old_ref = next(logo_sources({key: old}), (key, None, None))
    _, new_site, new_ref = next(logo_sources({key: store}), (key, None, None))
    if old_ref == new_ref:
        return
    if uploaded_ref(old) and uploaded_ref(old) == uploaded_ref(store):
        return
    if not uploaded_ref(old) and not uploaded_ref(store) and key in DEFAULT_STORES:
        return
    version = dict(id=uuid4().hex, replaced_at=int(time.time()),
                   remove_logo_background=old.get("remove_logo_background", True))
    if uploaded_ref(old) or crop_ref(old):
        version["kind"] = "upload" if uploaded_ref(old) else "builtin"
        for field in ("logo_upload", "logo_crop"):
            if field in old:
                version[field] = old[field]
    elif old_site:
        # Positive website cache entries are immutable. Never fetch artwork on save.
        path = _CACHE / (old_ref + ".png")
        if not path.is_file() or not path.stat().st_size:
            return
        version.update(kind="website", logo_site=old_site)
    elif key in DEFAULT_STORES:
        version["kind"] = "builtin"
    else:
        return

    # Returning to automatic artwork should not show that same version as a previous logo.
    entries = [v for v in history(store) if not (
        (new_site and v.get("logo_site") == new_site) or
        (not new_ref and key in DEFAULT_STORES and v["kind"] == "builtin" and not crop_ref(v))
    )]
    store["logo_history"] = [version, *entries][:_HISTORY_LIMIT]


def restore_version(store, version_id):
    version = history_entry(store, version_id)
    if not version:
        raise ValueError("This logo is no longer in the store’s history. Reopen the store and try again.")
    try:
        if version["kind"] != "builtin" or crop_ref(version):
            thumbnail = history_image(version)
        if site := website(version.get("logo_site")):
            source = _CACHE / (_site_id(site) + ".original.png")
            original = source.read_bytes() if source.is_file() else thumbnail
        elif uploaded_ref(version) and not (_UPLOADS / (uploaded_ref(version) + ".png")).is_file():
            raise FileNotFoundError
    except (KeyError, OSError, ValueError):
        raise ValueError("That logo is unavailable. Choose another version.") from None
    store["logo_history"] = [v for v in history(store) if v["id"] != version_id]
    for field in ("logo_upload", "logo_crop"):
        store.pop(field, None)
        if field in version:
            store[field] = version[field]
    if site:
        # Pin a former website logo without changing today's shopping links.
        store["logo_upload"] = save_upload(thumbnail, original)
    store["remove_logo_background"] = version["remove_logo_background"]


def logo_sources(stores):
    from .store_settings_service import DEFAULT_STORES

    # Resolve older records on read. Only the image endpoint contacts a store.
    for key, store in stores.items():
        if not isinstance(store, dict):
            continue
        if ref := crop_ref(store) or uploaded_ref(store):
            yield key, None, ref
            continue
        if key in DEFAULT_STORES:
            continue
        site = website(store.get("logo_site")) or store_website(store, store.get("homepage_url"))
        if site:
            yield key, site, _site_id(site)


def logo_catalog(stores):
    sources = {}
    removal = {}
    crops = {}
    counts = {}
    for key, _, ref in logo_sources(stores):
        sources[key] = ref
    for key, store in stores.items():
        if not isinstance(store, dict):
            continue
        if isinstance(store.get("remove_logo_background"), bool):
            removal[key] = store["remove_logo_background"]
        if history(store):
            counts[key] = len(history(store))
        if crop_ref(store):
            crop = store["logo_crop"]
            crops[key] = dict(zoom=crop["zoom"], x=crop["x"], y=crop["y"],
                              builtin=not uploaded_ref(store))
        # The same website can supply two stores with different display settings.
        # For receipts with only a label, use the same owner as the artwork.
        name = str(store.get("label") or "").strip().lower()
        if name and name not in stores and key in sources and name not in sources:
            sources[name] = sources[key]
            if key in removal:
                removal[name] = removal[key]
    return dict(logos=sources, logo_background_removal=removal, logo_crops=crops, logo_history_counts=counts)


def read_logo(stores, ref):
    # Only use a validated reference from the current account, never a URL path component.
    for _, site, token in logo_sources(stores):
        if token == ref:
            png = cached_logo(site) if site else (_UPLOADS / (token + ".png")).read_bytes()
            return _fit_saved_logo(png, uploaded=not site) if png else png
    raise KeyError(ref)


def read_original(stores, ref):
    """Resolve the editor source from the active display token in this account."""
    for key, site, token in logo_sources(stores):
        if ref != token:
            continue
        if site:
            source = _CACHE / (token + ".original.png")
            fallback = _CACHE / (token + ".png")
        elif base := uploaded_ref(stores[key]):
            source = _ORIGINALS / (base + ".png")
            fallback = _UPLOADS / (base + ".png")
        else:
            break  # The original is a bundled SVG.
        # Pre-existing uploads and cached sites have only a display copy.
        return (source if source.is_file() else fallback).read_bytes()
    raise KeyError(ref)


def prepare_upload(file, *, original=False, cropped=False):
    if not file:
        return None
    data = file.read(_UPLOAD_LIMIT + 1)
    if len(data) > _UPLOAD_LIMIT:
        raise ValueError("Choose a logo that’s 5 MB or smaller.")
    try:
        png = _thumbnail(data, formats=_UPLOAD_FORMATS, cropped=cropped, original=original)
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError, IndexError, OverflowError):
        png = None
    if not png:
        raise ValueError("Choose a valid PNG, JPG or WebP logo at least 12 pixels on each side and up to 6 megapixels.")
    return png


@dataclass
class LogoEdit:
    history_id: str = ""
    original: bytes | None = None
    frame: bytes | None = None
    position: dict | None = None
    base: str = ""
    restore: bool = False
    reset: bool = False
    legacy_crop: bool = False


def prepare_edit(files, form):
    """A new crop includes its source file once. Subsequent crops reuse the saved source."""
    file = files.get("store_logo")
    source = files.get("store_logo_original")
    edit = LogoEdit(base=form.get("logo_base", ""), restore=form.get("restore_logo") == "1",
                    reset=form.get("reset_logo") == "1")
    if version_id := form.get("logo_history_id"):
        if file or source or edit.reset or edit.restore or form.get("logo_position") or not edit.base:
            raise ValueError("Choose a single logo to restore.")
        edit.history_id = version_id
        return edit
    if form.get("logo_position"):
        try:
            position = json.loads(form["logo_position"])
            x, y, zoom = (float(position[k]) for k in ("x", "y", "zoom"))
            if not (-640 <= x <= 640 and -375 <= y <= 375 and 50 <= zoom <= 500):
                raise ValueError
        except (ValueError, TypeError, KeyError, OverflowError):
            raise ValueError("Choose a valid logo crop.") from None
        if not file or bool(source) == bool(edit.base) or edit.restore or edit.reset:
            raise ValueError("Choose an original logo before applying a crop.")
        edit.position = dict(x=x, y=y, zoom=zoom)
        edit.frame = prepare_upload(file, cropped=True)
        with Image.open(BytesIO(edit.frame)) as frame:
            if frame.size != (256, 150):
                raise ValueError("Apply the logo crop again.")
        edit.original = prepare_upload(source, original=True)
    elif source or (edit.restore and (not edit.base or file or edit.reset)):
        raise ValueError("Choose a single logo to save.")
    elif file:
        edit.original = prepare_upload(file, original=True)
        # Older clients submit a single already-cropped image.
        edit.legacy_crop = form.get("logo_cropped") == "1"
    return edit


def apply_edit(key, store, edit):
    """Keep the uncropped upload immutable. Only the display frame changes on recrop."""
    if not edit:
        return
    if edit.base:
        _, site, active = next(logo_sources({key: store}), (key, None, "builtin"))
        if active != edit.base or (edit.restore and not crop_ref(store)):
            raise ValueError("The logo changed. Reopen the store and try again.")
        if edit.history_id:
            return restore_version(store, edit.history_id)
        if site and edit.frame:
            # Pin the website artwork being edited, even if the store link changes later.
            try:
                edit.original = read_original({key: store}, active)
            except OSError:
                raise ValueError("Reopen the store to load the original logo.") from None
    if edit.reset or edit.restore or edit.original:
        store.pop("logo_crop", None)
    if edit.reset:
        store.pop("logo_upload", None)
    elif edit.original:
        thumb = _thumbnail(edit.original, cropped=edit.legacy_crop)
        store["logo_upload"] = save_upload(thumb, edit.original)
    if edit.frame:
        store["logo_crop"] = dict(edit.position, ref=save_upload(edit.frame))


def save_upload(png, original=None):
    ref = "upload-" + uuid4().hex
    path = _UPLOADS / (ref + ".png")
    try:
        path.write_bytes(png)
        if original:
            (_ORIGINALS / (ref + ".png")).write_bytes(original)
    except OSError:
        discard_upload(ref)
        raise
    return ref


def discard_upload(ref):
    if not ref or not _UPLOAD_REF.fullmatch(ref):
        return
    try:
        (_UPLOADS / (ref + ".png")).unlink(missing_ok=True)
        (_ORIGINALS / (ref + ".png")).unlink(missing_ok=True)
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


def _thumbnail(payload, *, formats=("PNG", "JPEG", "WEBP", "ICO", "GIF"), cropped=False, original=False):
    # Only decoded pixels survive. Never serve a remote SVG, HTML, or metadata.
    with Image.open(BytesIO(payload), formats=formats) as image:
        if min(image.size) < 12 or image.width * image.height > 6_000_000:
            return None
        pixels = ImageOps.exif_transpose(image).convert("RGBA")
        pixels.info.clear()
        if not pixels.getbbox():
            return None
        if original:
            return _png(pixels)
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
            if result and (png := _thumbnail(result[1], original=True)):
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
        original = discover(site)
        png = _thumbnail(original) if original else b""
        if original:
            (_CACHE / (ref + ".original.png")).write_bytes(original)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(png)
        try:
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return png
