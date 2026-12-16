"""Unauthenticated public subscriptions. No redirects, cookies or credentials."""

from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPSConnection
from ipaddress import ip_address
import socket
import ssl
from urllib.parse import urlsplit
from xml.etree import ElementTree
from app.habitat_feed import require

SOURCES = ("feed", "page")


def address(url):
    u = urlsplit(url)
    require(
        url.isascii()
        and url.isprintable()
        and "\\" not in url
        and " " not in url
        and u.scheme == "https"
        and u.hostname
        and "." in u.hostname
        and u.username is None
        and u.port in (None, 443)
        and not u.fragment
    )
    return u


def download(url):
    u = address(url)
    host = u.hostname
    records = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    ip = ip_address(records[0][4][0])
    require(
        ip.version == 4 and ip.is_global and not ip.is_multicast and not ip.is_reserved
    )
    # Pin the validated address while retaining TLS identity and Host.
    conn = HTTPSConnection(host, timeout=12)
    with socket.create_connection((str(ip), 443), 12) as raw:
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
            conn.sock = tls
            try:
                conn.request(
                    "GET",
                    (u.path or "/") + ("?" + u.query if u.query else ""),
                    headers={
                        "User-Agent": "AlmostReasonable/1.0",
                        "Accept-Encoding": "identity",
                    },
                )
                res = conn.getresponse()
                require(res.status == 200)
                body = res.read(1048577)
                require(len(body) <= 1048576)
                return body
            finally:
                conn.close()


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = False
        self.words = []

    def handle_starttag(self, tag, attrs):
        self.skip = tag in ("script", "style")

    def handle_endtag(self, tag):
        self.skip = False

    def handle_data(self, data):
        if not self.skip:
            self.words.extend(data.split())


def clean(text):
    p = Text()
    p.feed(text)
    p.close()
    return " ".join(p.words)


def read(kind, url):
    body = download(url).decode("utf-8-sig")
    if kind == "page":
        text = clean(body)
        return [entry(url, text) | dict(document=text)]
    require(
        "<!DOCTYPE" not in body.upper()
        and "<!ENTITY" not in body.upper()
        and "\x00" not in body
    )
    root = ElementTree.fromstring(body)
    rows = []
    for node in root.iter():
        if node.tag.split("}")[-1] in ("item", "entry"):
            fields = {
                e.tag.split("}")[-1]: e.get("href") or "".join(e.itertext())
                for e in node
            }
            rows.append(
                entry(
                    fields.get("link") or url,
                    clean(
                        " ".join(
                            fields.get(k, "")
                            for k in ("title", "summary", "description", "content")
                        )
                    ),
                )
            )
    return rows[:30]


def entry(link, text):
    return dict(
        id=str(int(sha256((link + "\n" + text).encode()).hexdigest()[:15], 16)),
        permalink=link[:512],
        text=text[:4096],
    )
