"""Fetch public sources without credentials, browser automation, or model APIs."""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser

API = "https://api.fxtwitter.com/2/profile/{handle}/statuses"
MAX_BODY = 12_000_000
QUOTA = re.compile(r"\b(?:quotas?|rate[- ]limits?|usage(?:[- ]limits?|[- ]allowances?)?|allowances?|credits?|(?:weekly|daily|session|five.hour|5.hour|baseline|model|compute.based|message|prompt|request) limits?)\b", re.I)
RESET = re.compile(r"\b(?:resets?|resetting|refill(?:s|ed|ing)?|replenish(?:es|ed|ing)?|refresh(?:es|ed|ing)?)\b", re.I)
POLICY = re.compile(r"\b(?:plans?|tiers?|pricing|limits?|allotment|allocations?|hours?|weekly|daily|capacity)\b", re.I)
ALLOWED_HOSTS = {"api.fxtwitter.com", "learn.chatgpt.com", "chatgpt.com", "help.openai.com", "antigravity.google", "support.google.com"}

@dataclass(frozen=True)
class Source:
    id: str
    kind: str
    product: str
    name: str
    url: str = ""
    handle: str = ""
    fallback_url: str = ""

@dataclass(frozen=True)
class Item:
    key: str
    text: str
    url: str
    date: str = ""

def clean(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()

def norm(text: str) -> str:
    return clean(text).casefold()

def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def approved(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and p.hostname in ALLOWED_HOSTS and p.username is None and p.password is None and p.port in (None, 443)

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not approved(newurl):
            raise ValueError("unexpected redirect host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch_bytes(url: str, accept: str = "text/html,application/xhtml+xml,application/xml,application/rss+xml") -> bytes:
    if not approved(url):
        raise ValueError("unexpected source host")
    opener = urllib.request.build_opener(SafeRedirect())
    req = urllib.request.Request(url, headers={"User-Agent":"AI-Quota-Monitor/2.0", "Accept":accept, "Accept-Language":"en-US,en;q=0.9"})
    # One bounded retry for transient networking errors; no retries for forbidden pages.
    for attempt in range(2):
        try:
            with opener.open(req, timeout=15) as response:
                raw = response.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY or not raw:
                raise ValueError("empty or oversized response")
            return raw
        except urllib.error.HTTPError as exc:
            if attempt or exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                raise
            retry = exc.headers.get("Retry-After")
            if retry:
                try:
                    delay = int(retry)
                except ValueError:
                    try:
                        delay = int((email.utils.parsedate_to_datetime(retry) - dt.datetime.now(dt.timezone.utc)).total_seconds())
                    except (TypeError, ValueError, OverflowError):
                        raise exc
                if delay > 10:
                    raise
                time.sleep(max(1, delay))
            else:
                time.sleep(2)
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt:
                raise
            time.sleep(2)
    raise RuntimeError("unreachable")

def date_string(post: dict) -> str:
    for key in ("created_timestamp", "created_at"):
        value = post.get(key)
        try:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return email.utils.format_datetime(dt.datetime.fromtimestamp(value / 1000 if value >= 1_000_000_000_000 else value, dt.timezone.utc))
            if isinstance(value, str):
                try:
                    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    parsed = email.utils.parsedate_to_datetime(value)
                if parsed and parsed.tzinfo:
                    return email.utils.format_datetime(parsed)
        except (ValueError, TypeError, OSError, OverflowError):
            pass
    return ""

def fetch_timeline(source: Source) -> list[Item]:
    base = API.format(handle=urllib.parse.quote(source.handle, safe=""))
    # FxTwitter's documented with_replies uses an alternate upstream timeline.
    # Try its ordinary/default-size timeline when the alternate path returns 400/404 or an upstream 5xx.
    queries = ("count=100&with_replies=1", "count=20&with_replies=1", "count=20")
    for i, query in enumerate(queries):
        try:
            payload = json.loads(fetch_bytes(base + "?" + query, "application/json"))
            if i == 2:
                print(f"::warning::{source.name}：回复时间线暂不可用，本次仅检查主帖。")
            elif i == 1:
                print(f"{source.name}：使用默认长度的含回复时间线。")
            break
        except urllib.error.HTTPError as exc:
            if i == len(queries)-1 or exc.code not in {400,404,500,502,503,504}:
                raise
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("unexpected timeline response")
    out = {}
    for entry in payload["results"]:
        if not isinstance(entry, dict):
            continue
        p = entry.get("status", entry)
        if not isinstance(p, dict):
            continue
        author = p.get("author") or p.get("user") or {}
        if not isinstance(author, dict) or str(author.get("screen_name", "")).lower() != source.handle.lower():
            continue
        pid, text = str(p.get("id") or p.get("id_str") or ""), p.get("text")
        if pid.isdecimal() and isinstance(text, str) and text.strip():
            out[pid] = Item(pid, text.strip()[:3500], f"https://x.com/{source.handle}/status/{pid}", date_string(p))
    if not out:
        raise ValueError("no verifiable public posts")
    return list(out.values())

@dataclass(frozen=True)
class Block:
    tag: str
    text: str

class PageParser(HTMLParser):
    """Extract visible block text and table rows while ignoring menus and scripts."""
    IGNORE = {"script","style","noscript","svg","head","nav","footer","aside","dialog","template"}
    VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    BOUND = {"main","article","section","div","p","li","ul","ol","h1","h2","h3","h4","h5","h6","table","tr","blockquote","dt","dd"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.buf = []
        self.blocks = []
        self.primary = []
        self.links = []
        self.link = None
        self.link_buf = []
        self.block_tag = ""
    def skipped(self):
        return any(node[1] for node in self.stack)
    def in_primary(self):
        return any(node[0] in {"main","article"} or node[2] for node in self.stack)
    def in_row(self):
        return any(node[0] == "tr" for node in self.stack)
    def flush(self):
        value = clean("".join(self.buf))
        self.buf.clear()
        if value and not self.skipped():
            block = Block(self.block_tag, value)
            self.blocks.append(block)
            if self.in_primary():
                self.primary.append(block)
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        ignore = tag in self.IGNORE or "hidden" in a or a.get("aria-hidden") == "true" or a.get("role") in {"navigation","dialog","search"}
        if not self.skipped() and not ignore:
            if tag == "tr" or (tag in self.BOUND and not self.in_row()):
                self.flush()
                self.block_tag = tag
            elif tag in {"td","th"}:
                self.buf.append(" | ")
            elif tag == "br":
                self.buf.append(" ")
            if tag == "a" and a.get("href"):
                self.link, self.link_buf = a["href"], []
        if tag not in self.VOID:
            self.stack.append((tag, ignore, a.get("role") == "main"))
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                if not self.skipped():
                    if tag == "a" and self.link:
                        title = clean("".join(self.link_buf))
                        if title:
                            self.links.append((self.link, title))
                        self.link, self.link_buf = None, []
                    if tag == "tr" or (tag in self.BOUND and not self.in_row()):
                        self.flush()
                self.stack = self.stack[:i]
                self.block_tag = "tr" if self.in_row() else next((x[0] for x in reversed(self.stack) if x[0] in self.BOUND), "")
                break
    def handle_data(self, data):
        if not self.skipped():
            self.buf.append(data)
            if self.link:
                self.link_buf.append(data)
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

def parse_page(raw: bytes) -> PageParser:
    parser = PageParser()
    parser.feed(raw.decode("utf-8", "replace"))
    parser.close()
    parser.flush()
    blocks = parser.primary if len(parser.primary) >= 5 else parser.blocks
    if len(blocks) < 3 or sum(len(b.text) for b in blocks) < 100:
        raise ValueError("page has no usable visible content (possibly JavaScript or a challenge)")
    return parser

def content_blocks(parser: PageParser) -> list[Block]:
    return parser.primary if len(parser.primary) >= 5 else parser.blocks

def policy_items(source: Source, blocks: list[Block]) -> list[Item]:
    result = {}
    scope = False
    for b in blocks:
        t = b.text
        if b.tag in {"h1","h2","h3","h4","h5","h6"}:
            scope = bool(QUOTA.search(t) or re.search(r"\b(?:usage|baseline quota|model quota|personal plans)\b", t, re.I))
        relevant = QUOTA.search(t) and (len(t) >= 20 or b.tag == "tr")
        numeric = scope and b.tag in {"tr","li","p"} and bool(re.search(r"\d", t)) and bool(POLICY.search(t) or b.tag == "tr")
        if (relevant or numeric) and len(t) <= 2500:
            k = digest(norm(t))
            result[k] = Item(k, t, source.url)
    if not result:
        raise ValueError("official policy page contains no quota-related text")
    return list(result.values())

def news_items(source: Source, blocks: list[Block]) -> list[Item]:
    result = {}
    for b in blocks:
        text = b.text
        if len(text) >= 10 and (QUOTA.search(text) or RESET.search(text)):
            k = digest(norm(text))
            result[k] = Item(k, text[:3200], source.url)
    # Zero matched passages is legitimate when a changelog contains only unrelated updates.
    return list(result.values())

def article_url(url: str, base: str) -> str:
    p = urllib.parse.urlsplit(urllib.parse.urljoin(base, url))
    if p.scheme != "https" or p.hostname != "antigravity.google" or not p.path.startswith("/blog/") or p.path in {"/blog/", "/blog/rss.xml"} or p.path.startswith(("/blog/category/","/blog/tag/")):
        return ""
    return urllib.parse.urlunsplit(("https","antigravity.google",p.path.rstrip("/") + "/","",""))

def plain_html(value: str) -> str:
    p = PageParser()
    p.feed(value)
    p.close()
    p.flush()
    return clean(" ".join(x.text for x in p.blocks))

def rss_items(source: Source, raw: bytes) -> list[Item]:
    root = ET.fromstring(raw)
    entries = root.findall(".//item") or root.findall(".//{*}entry")
    result = {}
    for entry in entries[:40]:
        title = entry.findtext("title") or entry.findtext("{*}title") or ""
        desc = entry.findtext("description") or entry.findtext("{*}summary") or entry.findtext("{*}content") or ""
        link = entry.findtext("link") or entry.findtext("{*}link") or ""
        if not link:
            el = entry.find("{*}link")
            if el is not None:
                link = el.get("href", "")
        url = article_url(link, source.url)
        if not url or not title:
            continue
        text = clean(plain_html(title) + " " + plain_html(desc))
        date = entry.findtext("pubDate") or entry.findtext("{*}published") or entry.findtext("{*}updated") or ""
        result[url] = Item(digest(url), text[:3500], url, date_string({"created_at":date}))
    if not result:
        raise ValueError("RSS contains no usable entries")
    return list(result.values())

def blog_fallback(source: Source) -> list[Item]:
    page = parse_page(fetch_bytes(source.fallback_url))
    result = {}
    for href, title in page.links:
        url = article_url(href, source.fallback_url)
        if url and len(title) >= 12 and title.lower() != "read blog":
            result[url] = Item(digest(url), title, url)
    if not result:
        raise ValueError("blog index contains no article links")
    # The official RSS feed is preferred; the fallback checks only visible headlines.
    print(f"{source.name}：使用博客标题备用来源。")
    return list(result.values())[:40]

def fetch_source(source: Source) -> list[Item]:
    if source.kind == "social":
        return fetch_timeline(source)
    if source.kind == "rss":
        try:
            return rss_items(source, fetch_bytes(source.url, "application/rss+xml,application/atom+xml,application/xml,text/xml"))
        except (OSError, ValueError, ET.ParseError):
            if not source.fallback_url:
                raise
            return blog_fallback(source)
    blocks = content_blocks(parse_page(fetch_bytes(source.url)))
    visible = " ".join(b.text for b in blocks)
    if source.kind == "policy":
        if not re.search(r"\b(?:quotas?|usage[- ]limits?|rate[- ]limits?)\b", visible, re.I):
            raise ValueError("policy content sentinel missing")
        return policy_items(source, blocks)
    if not re.search(r"\b(?:changelog|release notes)\b", visible, re.I) or not re.search(r"\b(?:20\d{2}|\d+\.\d+\.\d+)\b", visible):
        raise ValueError("changelog content sentinel missing")
    return news_items(source, blocks)
