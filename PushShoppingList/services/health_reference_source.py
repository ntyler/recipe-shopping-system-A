"""Read a public reference without ambient cookies, proxy settings or credentials."""
from datetime import datetime, timezone
from hashlib import sha256
import html
import http.client
import json
from ipaddress import ip_address, ip_network
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString

from PushShoppingList.services import condition_library as library


class ReviewError(Exception):
    def __init__(self, message, status="unavailable"):
        super().__init__(message)
        self.status = status


MAX_BYTES = 2_000_000
PUBLISHERS = {
    "niddk.nih.gov": "NIDDK", "nih.gov": "National Institutes of Health",
    "medlineplus.gov": "MedlinePlus", "cdc.gov": "CDC", "fda.gov": "FDA",
}
# Include special ranges misclassified by older Python ipaddress releases.
SPECIAL = tuple(map(ip_network, ("192.0.0.0/24", "64:ff9b::/96", "64:ff9b:1::/48",
                                 "2001::/23", "2002::/16", "3fff::/20", "5f00::/16")))


def _addresses(host):
    addresses = [ip_address(info[4][0]) for info in socket.getaddrinfo(
        host, 443, type=socket.SOCK_STREAM)]
    for addr in addresses:
        if (not addr.is_global or addr.is_multicast or addr.is_reserved or
                getattr(addr, "ipv4_mapped", None) or any(addr in net for net in SPECIAL)):
            raise ReviewError("The source resolved to a blocked address. Check the link.", "blocked")
    if not addresses:
        raise ReviewError("No public address found. Check the link and retry.")
    return sorted(addresses, key=lambda addr: addr.version)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Connect to the vetted IP directly, keeping the approved hostname for SNI and TLS.
        address = _addresses(self.host)[0]
        with socket.socket(socket.AF_INET if address.version == 4 else socket.AF_INET6) as sock:
            sock.settimeout(self.timeout)
            sock.connect((str(address), 443))
            self.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)


def _request(url, deadline):
    parts = urlsplit(url)
    conn = _PinnedHTTPS(parts.hostname, timeout=7)
    try:
        conn.request("GET", parts.path, headers={"Accept": "text/html, text/plain",
                                               "User-Agent": "AIPantry-ReferenceCheck/1.0"})
        with conn.getresponse() as response:
            if response.status in (301, 302, 303, 307, 308):
                return urljoin(url, response.getheader("Location") or ""), None
            if response.status != 200:
                status = "broken" if response.status in (404, 410) else "unavailable"
                raise ReviewError(f"HTTP {response.status}. Check the source link or retry later.", status)
            if (response.headers.get_content_type() not in ("text/html", "text/plain", "application/xhtml+xml")
                    or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                raise ReviewError("Use a readable, uncompressed HTML or plain text page.")
            data = bytearray()
            while len(data) <= MAX_BYTES:
                if time.monotonic() > deadline:
                    raise TimeoutError
                chunk = response.read1(32768)
                if not chunk:
                    return url, bytes(data)
                data.extend(chunk)
            raise ReviewError("Page exceeds the 2 MB limit. Choose a shorter reference.")
    finally:
        conn.close()


def fetch(url, include_links=False):
    deadline = time.monotonic() + 20
    seen = set()
    try:
        for _ in range(5):
            library._url(url)
            if url in seen or time.monotonic() > deadline:
                break
            seen.add(url)
            url, body = _request(url, deadline)
            if body is not None:
                page = extract(url, body)
                links = _index_links(url, body)
                page["related_links"] = related_links(url, links)
                if include_links:
                    page["links"] = links
                return page
    except ReviewError:
        raise
    except (socket.timeout, TimeoutError):
        raise ReviewError("The reference timed out. Try again later.") from None
    except (ValueError, UnicodeError):
        raise ReviewError("Unapproved URL or redirect. Use a direct trusted HTTPS link.", "blocked") from None
    except (OSError, http.client.HTTPException):
        raise ReviewError("Could not securely reach the source. Check its address and retry.") from None
    raise ReviewError("Too many redirects or a slow source. Use a direct reference link.")


def _soup(body):
    # Charset guessing on short UTF-8 documents can corrupt mathematical comparators.
    if isinstance(body, bytes):
        try:
            body = body.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    return BeautifulSoup(body, "html.parser")


def related_links(url, links):
    """Keep one hop of topic-specific article links. Never treat link text as evidence."""
    origin = urlsplit(url)
    sections = ("definition", "facts", "overview", "symptoms", "causes", "diagnosis",
                "treatment", "eating", "diet", "nutrition", "allergy", "allergies")
    found = []
    for target, label in links.items():
        dest = urlsplit(target)
        if (dest.hostname != origin.hostname or dest.query or dest.path.rstrip("/") == origin.path.rstrip("/")
                or re.search(r"\.(?:pdf|docx?|zip|mp4)$", dest.path, re.I)):
            continue
        words = re.findall(r"\w+", (dest.path.split("/")[-1] + " " + label).lower())
        rank = next((i for i, section in enumerate(sections) if section in words), None)
        if rank is not None:
            same_topic = dest.path.startswith(origin.path.rstrip("/") + "/")
            found.append((not same_topic, rank, target))
    return [target for _, _, target in sorted(found)[:12]]


def _index_links(url, body):
    """Only retain approved, direct public links."""
    soup = _soup(body)
    main = soup.find("main") or soup.find("article") or soup
    links = {}
    for anchor in main.find_all("a", href=True, limit=4000):
        try:
            target = library._url(urljoin(url, anchor["href"].split("#")[0]))
        except ValueError:
            continue
        if target != url:
            links[target] = anchor.get_text(" ", strip=True)[:200]
    return links


FIELDS = {"title": 160, "publisher": 100, "source_date": 10}
REVIEWED = re.compile(
    r"\b(?:(?:last\s+)?(?:medically\s+)?reviewed(?:\s+on)?|medical review date|date reviewed|"
    r"last review date|review date)\s*[:\-]?\s*"
    r"([A-Za-z]{3,9}\s+(?:\d{1,2},?\s+)?\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|"
    r"\d{4}(?:-\d{2}){0,2})(?![\w/-])", re.I)
BRANDING = re.compile(
    r"\s+(?:[-–—|·])\s+(?:NIDDK|NIH|CDC|FDA|MedlinePlus|National Institutes of Health|"
    r"National Institute of Diabetes and Digestive and Kidney Diseases|Centers for Disease Control and Prevention|"
    r"(?:U\.S\. )?Food and Drug Administration)$", re.I)


def normalize(text):
    # Keep the actual words and their order intact when comparing excerpts.
    return " ".join(html.unescape(text).translate(str.maketrans("‘’“”–—\u2011", "''\"\"---")).split())


def _date(raw):
    for fmt in ("%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y", "%B %Y", "%b %Y",
                "%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            value = datetime.strptime(raw.replace(",", ""), fmt).date()
            if value <= datetime.now(timezone.utc).date():
                return value.isoformat()[:10 if "%d" in fmt else 4 if fmt == "%Y" else 7]
        except ValueError:
            continue
    return ""


def _review_labels(text):
    # Neither a modification timestamp nor the year in a footer is a review date.
    return {value: m[0] for m in REVIEWED.finditer(normalize(text)) if (value := _date(m[1]))}


def _published(text):
    matches = _review_labels(text)
    return next(iter(matches.items())) if len(matches) == 1 else ("", "")


def _structured(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except (ValueError, RecursionError):
            continue
        for obj in data if isinstance(data, list) else [data]:
            if not isinstance(obj, dict):
                continue
            graph = obj.get("@graph")
            for item in graph if isinstance(graph, list) else [obj]:
                if not isinstance(item, dict):
                    continue
                kind = item.get("@type", "Article")
                if any(t in ("Article", "MedicalWebPage", "WebPage", "NewsArticle", "Report")
                       for t in (kind if isinstance(kind, list) else [kind])):
                    yield item


def _clean(value, field):
    if isinstance(value, str):
        try:
            return library._text(" ".join(value.split()), FIELDS[field])
        except ValueError:
            pass
    return ""


def _metadata(soup, main, host, structured):
    meta = {str(tag.get("property") or tag.get("name") or tag.get("itemprop")).lower(): tag["content"]
            for tag in soup.select("meta[content]")}
    heading = main.find("h1") or soup.find("h1")
    titles = [("Article heading", heading.get_text(" ", strip=True) if heading else "")]
    titles.extend(("Structured headline", obj.get("headline") or obj.get("name")) for obj in structured)
    titles.extend([("Open Graph title", meta.get("og:title")),
                   ("Page title", soup.title.get_text(" ", strip=True) if soup.title else "")])
    detected = {}
    for method, value in titles:
        if not isinstance(value, str):
            continue
        title = _clean(BRANDING.sub("", value.strip()), "title")
        if title and title.lower() not in ("home", "health information", "untitled"):
            detected["title"] = dict(value=title, method=method, evidence=value.strip()[:200])
            break

    organization = next(name for domain, name in PUBLISHERS.items() if host == domain or host.endswith("." + domain))
    publisher = dict(value=organization, method="Verified domain", evidence=host)
    # Keep the more specific institute when the upstream metadata just says NIH.
    if organization == "National Institutes of Health":
        for item in [obj.get("publisher") for obj in structured] + [meta.get("publisher"), meta.get("og:site_name")]:
            value = _clean(item.get("name") if isinstance(item, dict) else item, "publisher")
            if value:
                publisher = dict(value=value, method="Publisher metadata", evidence=value)
                break
    detected["publisher"] = publisher

    dates = [obj.get("lastReviewed") for obj in structured] + [meta.get("lastreviewed"), meta.get("date.reviewed")]
    for tag in soup.select('[itemprop="lastReviewed"]'):
        dates.append(tag.get("datetime") or tag.get("content") or tag.get_text(strip=True))
    candidates = {}
    for raw in dates:
        if isinstance(raw, str):
            raw = raw.strip()
            value = _date(re.sub(r"(?<=\d)T\d\d:\d\d[:.\dZ+-]*$", "", raw))
            if value:
                candidates[value] = ("Structured review date", "lastReviewed · " + raw[:60])
    labels = _review_labels(soup.get_text(" ", strip=True))
    for value, evidence in labels.items():
        candidates[value] = ("Review label", evidence)
    # Some CMSs encode "October 2020" as an internal first-of-month timestamp.
    # Prefer the visible precision and abstain when sources disagree.
    precise = max(candidates, key=len, default="")
    if precise and all(precise.startswith(day) for day in candidates):
        value = min(labels or candidates, key=len)
        method, evidence = candidates[value]
        detected["source_date"] = dict(value=value, method=method, evidence=evidence)
    return detected


def metadata(page, info):
    details, suggestions = {}, []
    for field in FIELDS:
        match = page["detected"].get(field)
        if not match:
            details[field] = dict(state="missing", explanation={
                "title": "No unambiguous article title was found.",
                "publisher": "The publisher could not be identified.",
                "source_date": "No clear source review date was found. Publication and update dates are different.",
            }[field])
            continue
        current = info.get(field) or ""
        same = normalize(current).casefold() == normalize(match["value"]).casefold()
        state = "verified" if same else "conflict" if current else "proposed"
        details[field] = dict(match, state=state)
        if not same:
            suggestions.append(dict(field=field, **details[field]))
    count = len(page["detected"])
    return dict(metadata=details, metadata_status="complete" if count == len(FIELDS) else "partial" if count else "missing",
                suggestions=suggestions)


TEXT_LIMIT = 24000
MAX_PASSAGES = 256
# The larger local index is never the model input. Keep the same transport limit.
DIETARY_TEXT_LIMIT = 180000
DIETARY_PASSAGES = 1800
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "li", "tr", "dt", "dd", "caption", "blockquote", "figcaption",
                     "div", "section", "header", "footer", "article", "main", "body"}


def _blocks(main):
    # Group adjacent inline nodes once. Keep nested lists in order and table cells together.
    owner, parts = None, []
    for node in main.descendants:
        if isinstance(node, Comment):
            continue
        if not isinstance(node, NavigableString):
            if node.name == "br" and parts:
                parts.append("\n")
            continue
        if not node.strip() and not parts:
            continue
        block = node.find_parent(BLOCKS) or main
        if owner is not block:
            if owner is not None and parts:
                yield owner, "".join(parts)
            owner, parts = block, []
        if block.name == "tr" and parts:
            parts.append(" ")
        parts.append(str(node))
    if parts:
        yield owner, "".join(parts)


def _chunks(text):
    # Prefer whole paragraphs. Split long ones only at sentence boundaries,
    # keeping short follow-up qualifications next to the preceding statement.
    if len(text) <= 800:
        yield text
        return
    start = 0
    for boundary in re.finditer(r'(?<=[.!?])\s+(?=[A-Z])', text):
        if boundary.start() - start >= 480 and len(text) - boundary.end() >= 200:
            yield text[start:boundary.start()]
            start = boundary.end()
    yield text[start:]


def _passages(main, title, text_limit=TEXT_LIMIT, passage_limit=MAX_PASSAGES):
    records, section, used = [], "", 0
    if title and not main.find("h1"):
        records.append(dict(text=title, section="", kind="title"))
        used = len(title) + 1
    truncated = False
    positions = {}
    for owner, block in _blocks(main):
        kind = owner.name or "p"
        # Only an actual preceding sibling can introduce these list or table rows.
        # Position links are part of the document fingerprint.
        context = {}
        if kind in ("li", "tr"):
            group = owner.find_parent(["ul", "ol", "table"])
            if group:
                intro = group.find_previous_sibling()
                if intro and id(intro) in positions and intro.name in ("p", "div", "section"):
                    context["introduced_by"] = positions[id(intro)]
        for line in re.split(r"\n\s*\n", block):
            text = " ".join(line.split())
            if not text or (records and records[-1]["kind"] == "title" and text == title):
                continue
            heading = kind in HEADINGS
            for part in _chunks(text):
                if len(records) >= passage_limit or used + len(part) > text_limit:
                    return records, True
                # Do not split or retain an unbounded run of unpunctuated text.
                if len(part) > 2000:
                    truncated = True
                    continue
                records.append(dict(text=part, section="" if heading else section, kind=kind, **context))
                positions[id(owner)] = f"P{len(records):03d}"
                used += len(part) + 1
            if heading:
                section = text[:160]
    return records, truncated


def extract(url, body):
    soup = _soup(body)
    structured = list(_structured(soup))
    for node in soup.select("script,style,noscript,svg,input,textarea,button,nav,aside,template,[hidden],[aria-hidden=true],"
                            "[role=navigation],.breadcrumb,.breadcrumbs,.dk-breadcrumbs,.dk-language-dropdown"):
        node.decompose()
    host = urlsplit(url).hostname
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = " ".join(main.get_text(" ", strip=True).split())
    detected = _metadata(soup, main, host, structured)
    title = detected.get("title", {}).get("value", "")
    if not text or any(re.search(r"^(access denied|just a moment|page not found|captcha|checking your browser|"
                                 r"verify (?:that )?you(?:'re| are) human|security check|robot check|recaptcha|"
                                 r"enable javascript and cookies)", part, re.I) for part in (title, text)):
        raise ReviewError("No readable article found. Check the link or choose a direct article.")
    reviewed = detected.get("source_date", {})
    blocks, truncated = _passages(main, title)
    extended = None
    if (truncated or len(text) > TEXT_LIMIT) and len(text) <= DIETARY_TEXT_LIMIT:
        full, incomplete = _passages(main, title, DIETARY_TEXT_LIMIT, DIETARY_PASSAGES)
        if not incomplete and full[:len(blocks)] == blocks:
            extended = full
    # Include the full article and segmentation so an ID cannot silently change meaning.
    digest = sha256(json.dumps([url, title, detected["publisher"]["value"], reviewed.get("value", ""),
                                text, extended or blocks], ensure_ascii=False).encode()).hexdigest()
    # A long PMC bibliography can overflow the model window even when the
    # complete article fits. Only shorten a fully indexed document, and only
    # when every remaining block has its original position and content.
    if host == "pmc.ncbi.nlm.nih.gov" and extended and main.select_one("article section.ref-list"):
        for node in main.select("article section.ref-list, article footer.courtesy-note"):
            node.decompose()
        body_text = " ".join(main.get_text(" ", strip=True).split())
        body_blocks, incomplete = _passages(main, title)
        if (body_blocks and not incomplete and len(body_text) <= TEXT_LIMIT
                and body_blocks == extended[:len(body_blocks)]):
            text, blocks, truncated = body_text, body_blocks, False
    passages = {f"P{i:03d}": dict(block, position=i, url=url, source_hash=digest)
                for i, block in enumerate(blocks, 1)}
    # Weak headings require a separate AI check before they can be proposed.
    candidates = []
    if not title:
        for node in main.select("h2, [role=heading], header strong")[:4]:
            candidate = _clean(node.get_text(" ", strip=True), "title")
            if candidate and candidate not in candidates and candidate in text[:TEXT_LIMIT]:
                candidates.append(candidate)
    # Lists of links are useful for discovery, but cannot establish clinical claims.
    navigation_only = bool(main.find("a")) and not any(
        node.strip() for node in main.find_all(string=True) if not isinstance(node, Comment)
        and not node.find_parent(["a", *HEADINGS]) and re.search(r"\w", node))
    result = dict(url=url, title=title, publisher=detected["publisher"]["value"], host=host, detected=detected,
                navigation_only=navigation_only,
                source_date=reviewed.get("value", ""), date_evidence=reviewed.get("evidence", ""),
                title_candidates=candidates, text=text[:TEXT_LIMIT], truncated=truncated or len(text) > TEXT_LIMIT,
                source_hash=digest, passages=passages)
    if extended:
        result["dietary_index"] = extended
    return result


def dietary_view(page):
    """Expose complete, indexed articles for local dietary checks and approval replay only."""
    if not page.get("dietary_index"):
        return page
    result = dict(page)
    blocks = result.pop("dietary_index")
    result["passages"] = {f"P{i:03d}":dict(b, position=i, url=page["url"], source_hash=page["source_hash"])
                          for i,b in enumerate(blocks, 1)}
    result.update(truncated=False, text="\n".join(b["text"] for b in blocks))
    return result
