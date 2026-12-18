"""Read a public reference without ambient cookies, proxy settings or credentials."""
from datetime import date, datetime, timezone
from hashlib import sha256
import http.client
from ipaddress import ip_address, ip_network
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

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


def fetch(url):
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
                return extract(url, body)
    except ReviewError:
        raise
    except (socket.timeout, TimeoutError):
        raise ReviewError("The reference timed out. Try again later.") from None
    except (ValueError, UnicodeError):
        raise ReviewError("Unapproved URL or redirect. Use a direct trusted HTTPS link.", "blocked") from None
    except (OSError, http.client.HTTPException):
        raise ReviewError("Could not securely reach the source. Check its address and retry.") from None
    raise ReviewError("Too many redirects or a slow source. Use a direct reference link.")


def _published(text):
    # "Updated", copyright years and retrieval times are not review dates.
    match = re.search(r"\b(?:last\s+|medically\s+)?reviewed(?:\s+on)?\s*[:\-]?\s*"
                      r"([A-Za-z]{3,9}\s+(?:\d{1,2},?\s+)?\d{4}|\d{4}(?:-\d\d){0,2})(?![\d/-])", text, re.I)
    if match:
        raw = match[1].replace(",", "")
        for fmt in ("%B %d %Y", "%b %d %Y", "%B %Y", "%b %Y", "%Y-%m-%d", "%Y-%m", "%Y"):
            try:
                value = datetime.strptime(raw, fmt).date()
                if value <= datetime.now(timezone.utc).date():
                    return value.isoformat()[:10 if "%d" in fmt else 7 if "%m" in fmt or " " in fmt else 4], match[0]
            except ValueError:
                continue
    return "", ""


def extract(url, body):
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script,style,noscript,svg,input,textarea,button,nav,aside,template,[hidden],[aria-hidden=true]"):
        node.decompose()
    heading = soup.find("h1") or soup.title
    title = " ".join(heading.stripped_strings) if heading else ""
    title = " ".join(title.split())
    published, excerpt = _published(" ".join(soup.get_text(" ", strip=True).split()))
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = " ".join(main.get_text(" ", strip=True).split())
    if len(text) < 80 or re.search(r"^(access denied|just a moment|page not found|captcha)", title, re.I):
        raise ReviewError("No readable article found. Check the link or choose a direct article.")
    host = urlsplit(url).hostname
    publisher = next(name for domain, name in PUBLISHERS.items() if host == domain or host.endswith("." + domain))
    return dict(url=url, title=title, publisher=publisher, host=host, source_date=published, date_evidence=excerpt,
                text=text[:24000], truncated=len(text) > 24000,
                source_hash=sha256("\n".join((url, title, published, text)).encode()).hexdigest())
