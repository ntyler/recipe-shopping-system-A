"""Bounded, credential-free reads of public restaurant menus. No model or browser calls."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
import re
import threading
import time
from urllib.parse import quote, urljoin, urlsplit, urlencode
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from . import menu_service_hours as hours, menu_store_service as store
from . import recipe_extract_service as extract
from .health_reference_source import _PinnedHTTPS, ReviewError

AGENT = "AIPantryMenuMonitor"
MAX_BYTES = 6_000_000
MAX_DISHES = 800
_LOCK = threading.Lock()
_NEXT = {}


class Unavailable(Exception):
    pass


def address(value):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\\\x00-\x1f]", value):
        raise ValueError("Enter a public HTTPS menu link.")
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        if (parts.scheme not in ("https", "http") or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", host)
                or host.endswith((".internal", ".local", ".localhost", ".home", ".lan"))):
            raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError("Use a public HTTPS menu link without credentials or custom ports.") from None
    return "https://" + host + quote(parts.path or "/", safe="/-._~%:@!$&'()*+,=") + (
        "?" + quote(parts.query, safe="=&%:;,+?/") if parts.query else "")


def _request(url, deadline, *, form=None, robots=False):
    parts = urlsplit(url)
    conn = _PinnedHTTPS(parts.hostname, timeout=7)
    headers = {"User-Agent": AGENT + "/1.0", "Accept-Encoding": "identity"}
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        path = parts.path + (("?" + parts.query) if parts.query else "")
        conn.request("POST" if form else "GET", path, body=form, headers=headers)
        with conn.getresponse() as response:
            if response.status in (301, 302, 303, 307, 308):
                return address(urljoin(url, response.getheader("Location") or "")), None
            if robots and response.status in (404, 410):
                return url, b""
            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise Unavailable(f"HTTP {response.status}. The site did not return a readable public page.")
            limit = 512000 if robots else MAX_BYTES
            body = bytearray()
            while len(body) <= limit:
                if time.monotonic() > deadline:
                    raise TimeoutError
                chunk = response.read1(65536)
                if not chunk:
                    return url, bytes(body)
                body.extend(chunk)
            raise Unavailable("Source too large. Use a direct menu page or a PDF under 6 MB.")
    finally:
        conn.close()


def _read(url, deadline, rules, form=None):
    for _ in range(5):
        if time.monotonic() >= deadline:
            raise TimeoutError
        url = address(url)
        host = urlsplit(url).hostname
        if host not in rules:
            robot = RobotFileParser()
            path = f"https://{host}/robots.txt"
            for _ in range(4):
                path, data = _request(path, deadline, robots=True)
                if data is not None:
                    break
            if data is None:
                raise Unavailable("Could not verify the website’s access rules.")
            robot.parse(data.decode("utf-8", "replace").splitlines())
            rules[host] = robot
        robot = rules[host]
        if not robot.can_fetch(AGENT, url):
            raise Unavailable("The site does not allow automatic checks on this page.")
        rate = robot.request_rate(AGENT)
        delay = max(1, robot.crawl_delay(AGENT) or 0, rate.seconds / max(1,rate.requests) if rate else 0)
        with _LOCK:
            now = time.monotonic()
            start = max(now, _NEXT.get(host, 0))
            if start >= deadline:
                raise Unavailable("This website needs more time between checks. Try later.")
            _NEXT[host] = start + delay
            if len(_NEXT) > 500:
                for key in [k for k, v in _NEXT.items() if v < now]:
                    del _NEXT[key]
        if start > now:
            time.sleep(start-now)
        url, body = _request(url, deadline, form=form)
        if body is not None:
            return url, body
        form = None
    raise Unavailable("Too many redirects. Use the final menu link.")


def _json_menu(soup):
    groups = defaultdict(list)

    def visit(obj, section="Menu", depth=0):
        if depth > 15:
            return
        if isinstance(obj, list):
            for entry in obj:
                visit(entry, section, depth+1)
        elif isinstance(obj, dict):
            kind = str(obj.get("@type", ""))
            if "MenuItem" in kind and obj.get("name"):
                offer = obj.get("offers") or {}
                if isinstance(offer, list):
                    offer = offer[0] if offer else {}
                price = offer.get("price",obj.get("price")) if isinstance(offer, dict) else None
                if price is not None and offer.get("priceCurrency") not in (None, "USD"):
                    price = str(offer["priceCurrency"]) + " " + str(price)
                groups[section].append(dict(item_name=obj["name"], menu_price=price,
                                            menu_description=obj.get("description")))
                return
            if "MenuSection" in kind:
                section = store.clean_text(obj.get("name")) or section
            for child in obj.values():
                if isinstance(child, (dict,list)):
                    visit(child, section, depth+1)
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            visit(json.loads(tag.get_text()))
        except (ValueError, RecursionError):
            continue
    return [dict(section_name=name, items=items) for name, items in groups.items()]


_PRICE_LINE = re.compile(r"^(.{1,105}?)\s*([€£$]\s*\d{1,4}(?:\.\d{1,2})?|\d{1,3}\.\d{2})$")


def _lines(text):
    parts = defaultdict(list)
    group = "Menu"
    for raw in text.splitlines():
        line = store.clean_text(raw)
        match = _PRICE_LINE.fullmatch(line)
        if match:
            name = match[1].strip(" .·-–…")
            if name and any(c.isalpha() for c in name):
                parts[group].append(dict(item_name=name, menu_price=match[2]))
        elif 1 < len(line) <= 55 and (line.isupper() or hours.MEAL.search(line) or
                                     re.fullmatch(r"(?i)appetizers|starters|desserts|drinks|sides|entrees|mains",line)):
            group = line
    return [dict(section_name=k, items=v) for k,v in parts.items()]


def _html(soup, url):
    if soup.select_one(".menu-wrap"):
        provider = extract.extract_fromtherestaurant_menu_sections_from_html(str(soup), url)
        if provider:
            return provider
    groups = defaultdict(list)
    for node in soup.select('[itemtype$="/MenuItem"], .menu-item, .menu_item, .dish, [data-menu-item]'):
        def field(selector):
            child = node.select_one(selector)
            return store.clean_text(child.get("content") or child.get_text(" ", strip=True)) if child else ""
        name = field('[itemprop="name"], .name, .menu-item-name, .dish-name, h3, h4, strong')
        price = field('[itemprop="price"], .price, .menu-item-price, .dish-price')
        desc = field('[itemprop="description"], .description, .menu-item-description, p')
        if name and (price or desc):
            heading = node.find_previous("h2") or node.find_previous("h3")
            group = store.clean_text(heading.get_text(" ", strip=True)) if heading else "Menu"
            groups[group].append(dict(item_name=name,menu_price=price,menu_description=desc))
    if groups:
        return [dict(section_name=k,items=v) for k,v in groups.items()]
    # Scripts are removed first so the legacy parser cannot make its own requests.
    for tag in soup(["script", "noscript", "style", "svg"]):
        tag.decompose()
    clean = str(soup).replace("getRestaurantMenu_home.action", "")
    return extract.extract_structured_menu_items_from_html(clean, url)[0]


def parse(url, body, deadline, rules, *, follow=True):
    pdf = body.startswith(b"%PDF-")
    if pdf:
        try:
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(body))
            if len(reader.pages) > 40:
                raise Unavailable("Choose a menu PDF with at most 40 pages.")
            text = "\f".join(page.extract_text() or "" for page in reader.pages)
        except Unavailable:
            raise
        except Exception:
            raise Unavailable("Could not read this menu PDF. Choose a searchable PDF.") from None
        sections, method = _lines(text), "PDF text"
    else:
        soup = BeautifulSoup(body, "html.parser")
        text = soup.get_text("\n", strip=True)
        candidates = [(a.get("href"),a.get_text(" ",strip=True)) for a in soup.select("a[href]")] if follow else []
        for tag in soup(["nav","footer"]):
            tag.decompose()
        sections, method = _json_menu(soup), "Structured menu"
        if not sections and soup.find(string=lambda s: s and "getRestaurantMenu_home.action" in s):
            code = extract.extract_cartana_restaurant_id(url, str(soup))
            if code and "cartana" in urlsplit(url).hostname.split("."):
                api = extract.cartana_menu_api_url(url)
                _, raw = _read(api, deadline, rules, urlencode({"resInput":code}))
                sections = extract.parse_cartana_menu_sections(json.loads(raw), url)
        if not sections:
            sections, method = _html(soup, url), "Menu page"
        if not sections:
            sections, method = _lines(text), "Page text"
        if not sections and follow:
            links = set()
            for href,label in candidates:
                try:
                    link = address(urljoin(url, href))
                except ValueError:
                    continue
                if (urlsplit(link).hostname == urlsplit(url).hostname and link != url and
                        re.search(r"\bmenus?\b", label + " " + urlsplit(link).path, re.I)):
                    links.add(link)
            if len(links) == 1:
                return parse(*_read(links.pop(),deadline,rules),deadline,rules,follow=False)
    normalized = []
    total = 0
    for section in sections:
        items = []
        for row in section.get("items", []):
            name = store.clean_text(row.get("item_name") or row.get("name"))
            if not name:
                continue
            price = row.get("menu_price") if row.get("menu_price") is not None else row.get("price")
            items.append(dict(item_name=name[:200], menu_price=(store.normalize_price(price) or "")[:60],
                              menu_description=store.clean_text(row.get("menu_description") or row.get("description"))[:1200]))
        if items:
            total += len(items)
            normalized.append(dict(section_name=store.clean_text(section.get("section_name"))[:160] or "Menu",items=items))
    evidence = hours.import_evidence(dict(extracted_text=text, source_input_type="menu_pdf" if pdf else "menu_url"))
    if not total and any(r["start"] and r["end"] for r in hours.detect(dict(id="source",service_evidence=evidence),[])):
        method = "Hours only"
    elif not total or total > MAX_DISHES:
        raise Unavailable("No complete menu found. Try a direct public menu link or a searchable PDF with up to 800 dishes.")
    return dict(sections=normalized, evidence=evidence, url=url, method=method)


def fetch(url, cached):
    deadline, rules = time.monotonic()+32, {}
    try:
        final, body = _read(url, deadline, rules)
        digest = sha256(body).hexdigest()
        if cached and cached.get("hash")==digest and final==cached["url"] and cached["method"]!="Structured menu":
            return cached
        page = parse(final,body,deadline,rules)
        return dict(page, hash=digest)
    except ReviewError as exc:
        raise Unavailable(str(exc)) from None
    except (ValueError, OSError, TimeoutError):
        raise Unavailable("Cannot reach this public menu securely. Check the link or try later.") from None
