#!/usr/bin/env python3
"""Signal Brief Lite: a local personal information briefing MCP plugin.

Zero third-party dependencies (Python standard library only).

What it does
------------
* Reads RSS 2.0 / Atom feeds from a JSON feed list or an OPML file and/or
  feeds registered via ``add_feed`` (stored in SQLite).
* Fetches feeds with ``urllib`` (timeout, User-Agent, response size cap);
  a failing source never blocks the others — its error is recorded.
* Stores deduplicated items in SQLite. Dedup uses normalized links, the
  normalized-title SHA-256 within the same UTC day, and a simple
  bigram/word-token Jaccard similarity for near-duplicate titles
  (threshold 0.70, at least 3 tokens on each side, same UTC day).
* Produces a Markdown briefing from stored items. It never calls an LLM and
  never fetches article full text: summaries are the cleaned/truncated
  descriptions provided by the feeds themselves.
* Builds a daily hot-topic ranking (``hot_topics``) from stored titles using
  only stdlib heuristics: English words/adjacent word pairs, 2-4 character
  CJK n-grams with stop-word/particle filtering, title grouping and
  multi-source counts, ranked by mentions, source diversity and freshness.
* Keeps a watched-topic list (SQLite ``topics`` table) and reports matches
  for one topic or every watched topic (counts, source distribution,
  representative items, by-day buckets and a timeline) via ``track_topic``.
* Exposes both an MCP stdio server (newline-delimited JSON-RPC 2.0) and a
  CLI (serve / add-feed / list-feeds / refresh / list / search / brief /
  stats / hot-topics / add-topic / remove-topic / list-topics /
  track-topic).

Inspired by ChengTang1205/signal-brief (https://github.com/ChengTang1205/signal-brief)
and its RSS aggregation + dedup + briefing + MCP idea. This is an independent
Python implementation; no source code or README text was copied.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import http.client
import json
import os
import re
import socket
import sqlite3
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__version__ = "0.2.0"
SERVER_NAME = "signal-brief-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

DEFAULT_DB_RELATIVE = os.path.join(".signal-brief", "signals.sqlite3")
DEFAULT_FEEDS_RELATIVE = os.path.join(".signal-brief", "feeds.json")
USER_AGENT = "SignalBriefLite/0.2.0 (local RSS/Atom briefing reader; Python urllib)"
DEFAULT_TIMEOUT = 15.0
MAX_TIMEOUT = 120.0
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_FEEDS_FILE_BYTES = 1024 * 1024
SUMMARY_MAX_CHARS = 600
TITLE_MAX_CHARS = 300
JACCARD_THRESHOLD = 0.70
JACCARD_MIN_TOKENS = 3
DEFAULT_UNCATEGORIZED = "未分类"

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 500
DEFAULT_SEARCH_LIMIT = 20
MAX_SEARCH_LIMIT = 200
DEFAULT_BRIEF_HOURS = 24
DEFAULT_BRIEF_LIMIT = 10
MAX_BRIEF_LIMIT = 100
MAX_BRIEF_HOURS = 24 * 365

DEFAULT_HOT_HOURS = 24
DEFAULT_HOT_LIMIT = 10
MAX_HOT_LIMIT = 50
DEFAULT_HOT_MIN_COUNT = 2
DEFAULT_HOT_MIN_SOURCES = 2
MAX_HOT_MIN_COUNT = 1000
MAX_HOT_MIN_SOURCES = 500
HOT_REP_LIMIT = 2

DEFAULT_TOPIC_HOURS = 24
TOPIC_MAX_CHARS = 80
TOPIC_REP_LIMIT = 3
TOPIC_TIMELINE_LIMIT = 50

TRACKING_PARAMS = frozenset(
    {
        "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid",
        "mc_cid", "mc_eid", "igshid", "yclid", "_hsenc", "_hsmi",
        "mkt_tok", "spm", "scm", "ref_src", "ref_url",
    }
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
WORD_RE = re.compile(r"[a-z0-9]+")
EN_TOPIC_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-_+][A-Za-z0-9]+)*")
WS_RE = re.compile(r"\s+")
INT_RE = re.compile(r"^[+-]?\d+$")
DURATION_RE = re.compile(r"^(\d+)([hdw])$", re.IGNORECASE)

BLOCK_TAGS = frozenset(
    {
        "p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "table",
        "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
        "section", "article", "header", "footer", "hr",
    }
)

# Stop words / glue words for the dependency-free hot-topic heuristic.
# These are deliberately generic news words, not names of topics people
# usually want to track (so e.g. "AI", "company"/"公司", "launch"/"发布",
# "report"/"报告" never become a hot topic on their own).
HOT_EN_STOPWORDS = frozenset(
    """
    a an the and or but if then than so such as at by for from in into of on
    onto over after before under about above across against along among around
    behind below beneath beside between beyond during through throughout to
    toward towards up upon with within without per via vs is am are was were
    be been being do does did done has have had having will would shall should
    can could may might must not no nor only own same too very just also even
    still yet ever never again once here there when where why how what which
    who whom whose this that these those it its itself he him his himself she
    her hers herself they them their theirs themselves we us our ours
    ourselves you your yours yourself yourselves i me my mine myself all any
    both each every few many much more most other others some one two three
    first second third new news latest update updates updated today yesterday
    tomorrow week weekly month monthly year yearly day daily report reports
    reported reporting say says said according announce announces announced
    launch launches launched release releases released introduce introduces
    introduced unveil unveils unveiled show shows showed shown plan plans
    planned make makes made get gets got give gives given take takes taken
    come comes came go goes went use uses used using find finds found call
    calls called help helps helped set sets add adds added see sees seen look
    looks need needs want wants like know knows think thinks time times way
    ways thing things people person company companies firm firms startup
    startups ai tech technology technologies business businesses world global
    international national local government state states country countries
    market markets industry industries sector sectors video videos photo
    photos live breaking exclusive opinion analysis review guide watch read
    """.split()
)

# Multi-character CJK news / function words. Matching characters are blocked
# (not just whole candidates) before n-grams are generated, so a title such
# as "苹果发布新品手机" yields "苹果" and "新品/手机/新品手机", never "果发".
HOT_CJK_STOPWORDS = (
    "公司", "企业", "集团", "平台", "官方", "网友", "用户", "记者", "编辑",
    "来源", "消息", "新闻", "报道", "快讯", "独家", "热点", "关注", "评论",
    "分析", "观察", "解读", "报告", "发布", "宣布", "推出", "上市", "最新",
    "今日", "今天", "昨日", "昨天", "本周", "上周", "今年", "去年", "明年",
    "目前", "近日", "日前", "以及", "表示", "显示", "透露", "认为", "指出",
    "强调", "介绍", "综合", "转载", "编译", "专题", "系列", "视频", "图片",
    "直播", "研究人员", "数据显示", "专家表示", "有关",
)

HOT_CJK_PARTICLE_CHARS = frozenset(
    "的了和与及在是为将已被把从到等也都就而并或于之其这那有无不吗呢啊吧着"
    "过得地很更最又还再只才让给向往由以因但却是虽然如若则即且"
)


class SignalBriefError(ValueError):
    """A user-facing validation or tool-execution error."""


class FeedFetchError(SignalBriefError):
    """A network/decoding error while fetching one feed."""


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return fmt_datetime(datetime.now(timezone.utc))


def fmt_datetime(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _iso_candidate(value: str) -> str:
    if value.endswith("Z") or value.endswith("z"):
        return value[:-1] + "+00:00"
    return value


def normalize_iso(value: Any, field: str = "timestamp") -> str:
    """Validate an ISO-8601 date/datetime and normalize it to UTC ``...Z``.

    Naive values are interpreted as UTC; date-only values mean midnight UTC.
    """
    if not isinstance(value, str):
        raise SignalBriefError(f"{field} must be an ISO-8601 string")
    raw = value.strip()
    if not raw:
        raise SignalBriefError(f"{field} must not be empty")
    try:
        dt = datetime.fromisoformat(_iso_candidate(raw))
    except ValueError as exc:
        raise SignalBriefError(
            f"{field} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return fmt_datetime(dt)
    except (OverflowError, ValueError) as exc:
        raise SignalBriefError(f"{field} is out of range: {value!r}") from exc


def parse_since(value: Any, now_dt: Optional[datetime] = None) -> Optional[str]:
    """Parse ``since``: relative ``24h`` / ``7d`` / ``2w`` or ISO-8601."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise SignalBriefError("since must be a string")
    text = value.strip()
    if not text:
        return None
    match = DURATION_RE.match(text)
    if match:
        number = int(match.group(1))
        if number <= 0:
            raise SignalBriefError("since duration must be positive")
        unit = match.group(2).lower()
        if unit == "h":
            delta = timedelta(hours=number)
        elif unit == "d":
            delta = timedelta(days=number)
        else:
            delta = timedelta(weeks=number)
        base = now_dt if now_dt is not None else datetime.now(timezone.utc)
        return fmt_datetime(base - delta)
    return normalize_iso(text, "since")


def parse_date(value: Any) -> Optional[str]:
    """Parse an RSS (RFC 822) or Atom (ISO-8601) date into UTC ``...Z``."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    dt: Optional[datetime] = None
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(_iso_candidate(text))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return fmt_datetime(dt)
    except (OverflowError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Normalization / dedup helpers
# ---------------------------------------------------------------------------


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_link(link: Optional[str]) -> str:
    """Normalize a link for dedup.

    Lowercases scheme/host, drops ``www.``, default ports, fragments, tracking
    query parameters (``utm_*`` and common click ids), trailing slashes and
    sorts the remaining query parameters. Path case is preserved.
    """
    raw = (link or "").strip()
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        try:
            port = parts.port
        except ValueError:
            port = None
    except ValueError:
        return raw
    if scheme not in ("http", "https") or not host:
        return raw.lower()
    if host.startswith("www."):
        host = host[4:]
    netloc = host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    path = parts.path or ""
    if path:
        path = path.rstrip("/")
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    kept = [(key, value) for key, value in pairs if not _is_tracking_param(key)]
    kept.sort()
    query = urllib.parse.urlencode(kept, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _is_tracking_param(name: str) -> bool:
    lowered = name.strip().lower()
    return lowered.startswith("utm_") or lowered in TRACKING_PARAMS


def normalize_title(title: Optional[str]) -> str:
    """NFKC + lowercase + keep only letters/digits (incl. CJK)."""
    text = unicodedata.normalize("NFKC", title or "").lower()
    return "".join(char for char in text if char.isalnum())


def title_hash(title: Optional[str]) -> str:
    normalized = normalize_title(title)
    return sha256_hex(normalized) if normalized else ""


def title_tokens(title: Optional[str]) -> set:
    """Tokens for near-duplicate titles: ASCII words + CJK bigrams.

    Tokenization runs on the raw title (NFKC + lowercase) so ASCII words keep
    their boundaries; normalize_title() is only for the exact-title hash.
    """
    tokens = set()
    if not title:
        return tokens
    text = unicodedata.normalize("NFKC", title).lower()
    tokens.update(WORD_RE.findall(text))
    for run in CJK_RE.findall(text):
        if len(run) == 1:
            tokens.add(run)
        else:
            for index in range(len(run) - 1):
                tokens.add(run[index : index + 2])
    return tokens


def jaccard(left: set, right: set) -> float:
    if not left or not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def is_near_duplicate(left_title: str, right_title: str) -> bool:
    left = title_tokens(left_title)
    right = title_tokens(right_title)
    if len(left) < JACCARD_MIN_TOKENS or len(right) < JACCARD_MIN_TOKENS:
        return False
    return jaccard(left, right) >= JACCARD_THRESHOLD


def query_terms(text: str) -> Dict[str, int]:
    """Weighted lexical query terms: ASCII words (2), CJK chars (1), bigrams (2)."""
    terms: Dict[str, int] = {}

    def put(term: str, weight: int) -> None:
        if weight > terms.get(term, 0):
            terms[term] = weight

    lowered = text.lower()
    for word in WORD_RE.findall(lowered):
        put(word, 2)
    for run in CJK_RE.findall(lowered):
        if len(run) == 1:
            put(run, 1)
        else:
            # Multi-character CJK runs are matched by adjacent bigrams only,
            # so a query like 芯片 does not match 照片 through a single 片.
            for index in range(len(run) - 1):
                put(run[index : index + 2], 2)
    return terms


def doc_token_set(text: Optional[str]) -> set:
    lowered = (text or "").lower()
    tokens = set()
    tokens.update(WORD_RE.findall(lowered))
    for run in CJK_RE.findall(lowered):
        tokens.update(run)
        for index in range(len(run) - 1):
            tokens.add(run[index : index + 2])
    return tokens


# ---------------------------------------------------------------------------
# Topic / hot-topic helpers (stdlib heuristics only)
# ---------------------------------------------------------------------------


def _parse_stored_dt(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def clean_topic_keyword(value: Any) -> str:
    """Validate a watched-topic keyword and return its display form."""
    if not isinstance(value, str):
        raise SignalBriefError("topic must be a string")
    display = WS_RE.sub(" ", unicodedata.normalize("NFKC", value)).strip()
    if not display:
        raise SignalBriefError("topic must be a non-empty string")
    if len(display) > TOPIC_MAX_CHARS:
        raise SignalBriefError(f"topic must be at most {TOPIC_MAX_CHARS} characters")
    if not query_terms(display):
        raise SignalBriefError(
            "topic must contain at least one letter, digit or Chinese character"
        )
    return display


def normalize_topic_key(keyword: Any) -> str:
    """Case/width-insensitive key used for topic de-duplication."""
    if not isinstance(keyword, str):
        raise SignalBriefError("topic must be a string")
    text = unicodedata.normalize("NFKC", keyword)
    return WS_RE.sub(" ", text).strip().lower()


def topic_matches(tokens: set, keyword: str) -> bool:
    """True when every lexical term of ``keyword`` exists in ``tokens``.

    English words and CJK bigrams are combined with AND, so "量子计算"
    requires all of 量子/子计/计算 and does not match a lone 量子 or 计算.
    """
    terms = query_terms(keyword)
    return bool(terms) and all(term in tokens for term in terms)


def _hot_cjk_terms(run: str) -> List[str]:
    """2-4 character CJK n-grams from the unblocked segments of one run."""
    if len(run) < 2:
        return []
    if len(run) > 160:  # titles are capped at 300 chars; keep it bounded
        run = run[:160]
    n = len(run)
    blocked = [ch in HOT_CJK_PARTICLE_CHARS for ch in run]
    for word in HOT_CJK_STOPWORDS:
        wlen = len(word)
        start = 0
        while True:
            index = run.find(word, start)
            if index < 0:
                break
            for pos in range(index, index + wlen):
                blocked[pos] = True
            start = index + 1
    terms: List[str] = []
    i = 0
    while i < n:
        if blocked[i]:
            i += 1
            continue
        j = i
        while j < n and not blocked[j]:
            j += 1
        segment = run[i:j]
        for size in (2, 3, 4):
            if len(segment) < size:
                continue
            for k in range(len(segment) - size + 1):
                terms.append(segment[k : k + size])
        i = j
    return terms


def hot_title_terms(title: Optional[str]) -> Dict[str, str]:
    """Return ``{canonical_term: surface_form}`` candidates for one title.

    English: alphanumeric tokens (hyphenated compounds such as ``gpt-5`` stay
    one token) plus adjacent word pairs when both words are eligible.
    CJK: 2-4 character n-grams inside segments not covered by stop words or
    particles. Terms are de-duplicated within one title.
    """
    terms: Dict[str, str] = {}
    text = WS_RE.sub(" ", unicodedata.normalize("NFKC", title or "")).strip()
    if not text:
        return terms
    tokens = [(m.group(0).lower(), m.group(0)) for m in EN_TOPIC_TOKEN_RE.finditer(text)]
    eligible: List[bool] = []
    for low, _surface in tokens:
        eligible.append(
            len(low) >= 2 and not low.isdigit() and low not in HOT_EN_STOPWORDS
        )
    for (low, surface), ok in zip(tokens, eligible):
        if ok:
            terms.setdefault(low, surface)
    for index in range(len(tokens) - 1):
        if not (eligible[index] and eligible[index + 1]):
            continue
        low1, surface1 = tokens[index]
        low2, surface2 = tokens[index + 1]
        terms.setdefault(low1 + " " + low2, surface1 + " " + surface2)
    for run in CJK_RE.findall(text):
        for gram in _hot_cjk_terms(run):
            terms.setdefault(gram, gram)
    return terms


def _hot_terms_overlap(left: str, right: str) -> bool:
    """Whether two candidate topics are the same or one contains the other."""
    if left == right:
        return True
    if left.isascii() and right.isascii():
        l_tokens = set(left.split(" "))
        r_tokens = set(right.split(" "))
        return l_tokens <= r_tokens or r_tokens <= l_tokens
    if not left.isascii() and not right.isascii():
        return left in right or right in left
    return False


# ---------------------------------------------------------------------------
# HTML / text cleanup
# ---------------------------------------------------------------------------


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        lowered = tag.lower()
        if lowered in ("script", "style"):
            self._skip += 1
        elif lowered in BLOCK_TAGS:
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs) -> None:
        if tag.lower() in BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in ("script", "style"):
            if self._skip > 0:
                self._skip -= 1
        elif lowered in BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip == 0:
            self.parts.append(data)


def clean_text(raw: Any) -> str:
    """Strip HTML tags/entities and collapse whitespace."""
    if raw is None:
        return ""
    text = str(raw)
    if not text:
        return ""
    if "<" in text or "&" in text:
        try:
            parser = _HTMLTextExtractor()
            parser.feed(text)
            parser.close()
            text = "".join(parser.parts)
        except Exception:
            pass
    return WS_RE.sub(" ", text).strip()


def truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "…"


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _element_text(elem: ET.Element) -> str:
    return "".join(elem.itertext()).strip()


def _direct_children(elem: ET.Element, name: Optional[str] = None) -> List[ET.Element]:
    children = list(elem)
    if name is None:
        return children
    wanted = name.lower()
    return [child for child in children if _local_name(child.tag).lower() == wanted]


def _first_child(elem: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if elem is None:
        return None
    children = _direct_children(elem, name)
    return children[0] if children else None


def _child_text(elem: Optional[ET.Element], name: str) -> str:
    child = _first_child(elem, name)
    return _element_text(child) if child is not None else ""


def _attr_ci(elem: ET.Element, name: str) -> Optional[str]:
    wanted = name.lower()
    for key, value in elem.attrib.items():
        if _local_name(key).lower() == wanted:
            return value
    return None


# ---------------------------------------------------------------------------
# Feed parsing (RSS 2.0 / Atom / RSS 1.0)
# ---------------------------------------------------------------------------


def _clean_title(raw: Any) -> str:
    return truncate_text(clean_text(raw), TITLE_MAX_CHARS)


def _clean_link(raw: Any, base_url: Optional[str]) -> str:
    value = (str(raw) if raw is not None else "").strip()
    if not value:
        return ""
    if base_url:
        try:
            value = urllib.parse.urljoin(base_url, value)
        except ValueError:
            pass
    return value[:2000]


def _clean_categories(categories: Sequence[Any]) -> List[str]:
    result: List[str] = []
    for category in categories:
        cleaned = truncate_text(clean_text(category), 60)
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


def _parse_rss_item(item: ET.Element, base_url: Optional[str]) -> Dict[str, Any]:
    title = _clean_title(_child_text(item, "title"))
    link_raw = _element_text(_first_child(item, "link")) if _first_child(item, "link") is not None else ""
    if not link_raw.strip():
        for child in _direct_children(item, "link"):
            href = _attr_ci(child, "href")
            if href and href.strip():
                link_raw = href
                break
    guid = _element_text(_first_child(item, "guid")) if _first_child(item, "guid") is not None else ""
    guid = guid.strip() or None
    if not link_raw.strip() and guid and re.match(r"^https?://", guid, re.IGNORECASE):
        link_raw = guid
    link = _clean_link(link_raw, base_url)
    published_raw = _child_text(item, "pubDate") or _child_text(item, "date")
    published_at = parse_date(published_raw)
    summary_raw = _child_text(item, "description") or _child_text(item, "encoded")
    summary = truncate_text(clean_text(summary_raw), SUMMARY_MAX_CHARS)
    categories = _clean_categories([_element_text(child) for child in _direct_children(item, "category")])
    return {
        "title": title,
        "link": link,
        "guid": guid,
        "published_at": published_at,
        "summary": summary,
        "categories": categories,
    }


def _parse_atom_entry(entry: ET.Element, base_url: Optional[str]) -> Dict[str, Any]:
    title = _clean_title(_child_text(entry, "title"))
    guid_raw = _child_text(entry, "id").strip()
    guid = guid_raw or None
    link_raw = ""
    fallback = ""
    for child in _direct_children(entry, "link"):
        href = (_attr_ci(child, "href") or "").strip()
        if not href:
            continue
        rel = (_attr_ci(child, "rel") or "alternate").strip().lower()
        if not fallback:
            fallback = href
        if rel == "alternate":
            link_raw = href
            break
    if not link_raw:
        link_raw = fallback
    if not link_raw and guid and re.match(r"^https?://", guid, re.IGNORECASE):
        link_raw = guid
    link = _clean_link(link_raw, base_url)
    published_at = parse_date(
        _child_text(entry, "published") or _child_text(entry, "updated")
    )
    summary_raw = _child_text(entry, "summary") or _child_text(entry, "content")
    summary = truncate_text(clean_text(summary_raw), SUMMARY_MAX_CHARS)
    categories: List[str] = []
    for child in _direct_children(entry, "category"):
        value = _attr_ci(child, "term") or _attr_ci(child, "label") or _element_text(child)
        cleaned = truncate_text(clean_text(value), 60)
        if cleaned and cleaned not in categories:
            categories.append(cleaned)
    return {
        "title": title,
        "link": link,
        "guid": guid,
        "published_at": published_at,
        "summary": summary,
        "categories": categories,
    }


def parse_feed(data: bytes, base_url: Optional[str] = None) -> Dict[str, Any]:
    """Parse RSS 2.0 / Atom XML bytes into ``{title, items:[...]}``."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise SignalBriefError(f"invalid feed XML: {exc}") from exc
    root_name = _local_name(root.tag).lower()
    if root_name == "rss":
        channel = _first_child(root, "channel")
        if channel is None:
            raise SignalBriefError("invalid RSS feed: missing <channel>")
        feed_title = _clean_title(_child_text(channel, "title"))
        entries = [
            _parse_rss_item(item, base_url)
            for item in _direct_children(channel, "item")
        ]
    elif root_name == "feed":
        feed_title = _clean_title(_child_text(root, "title"))
        entries = [
            _parse_atom_entry(entry, base_url)
            for entry in _direct_children(root, "entry")
        ]
    elif root_name == "rdf":
        channel = _first_child(root, "channel")
        feed_title = _clean_title(_child_text(channel, "title")) if channel is not None else ""
        entries = [
            _parse_rss_item(item, base_url)
            for item in _direct_children(root, "item")
        ]
    else:
        raise SignalBriefError(
            f"unsupported feed format <{_local_name(root.tag)}> (expected RSS 2.0 or Atom)"
        )
    items = [
        entry
        for entry in entries
        if entry["title"] or entry["link"] or entry["guid"]
    ]
    return {"title": feed_title[:120], "items": items}


# ---------------------------------------------------------------------------
# Network fetch (bounded, with timeout)
# ---------------------------------------------------------------------------


def _bounded_decompress(data: bytes, wbits: int, max_bytes: int) -> bytes:
    decompressor = zlib.decompressobj(wbits)
    try:
        output = decompressor.decompress(data, max_bytes + 1)
        if len(output) > max_bytes or decompressor.unconsumed_tail:
            raise FeedFetchError(
                f"response too large after decompression (> {max_bytes} bytes)"
            )
        output += decompressor.flush()
    except zlib.error as exc:
        raise FeedFetchError(f"failed to decompress response: {exc}") from exc
    if len(output) > max_bytes:
        raise FeedFetchError(
            f"response too large after decompression (> {max_bytes} bytes)"
        )
    return output


def fetch_feed(
    url: str, timeout: float = DEFAULT_TIMEOUT, max_bytes: Optional[int] = None
) -> bytes:
    """Fetch a feed URL and return raw (possibly decompressed) XML bytes."""
    limit = MAX_FEED_BYTES if max_bytes is None else max_bytes
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": (
                "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
                "text/xml;q=0.8, */*;q=0.1"
            ),
            "Accept-Encoding": "gzip, deflate",
        },
    )
    http_error = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(limit + 1)
            encoding = (response.headers.get("Content-Encoding") or "").lower()
    except urllib.error.HTTPError as exc:
        # HTTPError is file-like and owns a response stream; close it and
        # report the failure after leaving the except block so the object is
        # not kept alive as an exception context.
        reason = f" {exc.reason}" if exc.reason else ""
        http_error = f"HTTP {exc.code}{reason}"
        try:
            exc.close()
        except Exception:
            pass
    except urllib.error.URLError as exc:
        raise FeedFetchError(f"request failed: {exc.reason}") from None
    except (TimeoutError, socket.timeout):
        raise FeedFetchError("request timed out") from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise FeedFetchError(f"request failed: {exc}") from None
    if http_error is not None:
        raise FeedFetchError(http_error)
    if len(raw) > limit:
        raise FeedFetchError(f"response too large (> {limit} bytes)")
    if raw[:2] == b"\x1f\x8b":
        return _bounded_decompress(raw, 16 + zlib.MAX_WBITS, limit)
    if "gzip" in encoding:
        raise FeedFetchError("response claims gzip encoding but is not gzip data")
    if "deflate" in encoding:
        try:
            return _bounded_decompress(raw, zlib.MAX_WBITS, limit)
        except FeedFetchError:
            return _bounded_decompress(raw, -zlib.MAX_WBITS, limit)
    return raw


# ---------------------------------------------------------------------------
# Feeds configuration (feeds.json / OPML)
# ---------------------------------------------------------------------------


def _validate_feed_url(url: Any) -> str:
    if not isinstance(url, str):
        raise SignalBriefError("feed url must be a string")
    value = url.strip()
    if not value:
        raise SignalBriefError("feed url must not be empty")
    if any(char.isspace() for char in value):
        raise SignalBriefError("feed url must not contain whitespace")
    try:
        parts = urllib.parse.urlsplit(value)
    except ValueError as exc:
        raise SignalBriefError(f"invalid feed url: {exc}") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise SignalBriefError("feed url must use http or https")
    if not parts.netloc:
        raise SignalBriefError("feed url must include a host")
    return value


def _optional_text(value: Any, field: str, limit: int) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SignalBriefError(f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def _feed_from_mapping(entry: Mapping[str, Any], where: str) -> Dict[str, Any]:
    if "url" not in entry:
        raise SignalBriefError(f"{where}: missing 'url'")
    url = _validate_feed_url(entry.get("url"))
    name_value = entry.get("name", entry.get("title"))
    name = _optional_text(name_value, f"{where}.name", 120)
    category = _optional_text(entry.get("category"), f"{where}.category", 60)
    return {"url": url, "name": name, "category": category}


def _parse_feeds_json(text: str) -> List[Dict[str, Any]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SignalBriefError(f"invalid feeds JSON: {exc}") from exc
    if isinstance(data, dict):
        if "feeds" not in data:
            raise SignalBriefError("feeds JSON object must contain a 'feeds' list")
        data = data["feeds"]
    if not isinstance(data, list):
        raise SignalBriefError(
            "feeds JSON must be a list of feeds or an object with a 'feeds' list"
        )
    feeds: List[Dict[str, Any]] = []
    for index, entry in enumerate(data):
        if isinstance(entry, str):
            entry = {"url": entry}
        if not isinstance(entry, dict):
            raise SignalBriefError(
                f"feeds[{index}] must be a URL string or an object"
            )
        feeds.append(_feed_from_mapping(entry, f"feeds[{index}]"))
    return feeds


def _parse_opml(text: str) -> List[Dict[str, Any]]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SignalBriefError(f"invalid OPML XML: {exc}") from exc
    feeds: List[Dict[str, Any]] = []

    def walk(elem: ET.Element, group: Optional[str]) -> None:
        for child in list(elem):
            if _local_name(child.tag).lower() != "outline":
                walk(child, group)
                continue
            xml_url = _attr_ci(child, "xmlUrl")
            title = (_attr_ci(child, "title") or _attr_ci(child, "text") or "").strip()
            if xml_url:
                try:
                    url = _validate_feed_url(xml_url)
                except SignalBriefError as exc:
                    raise SignalBriefError(
                        f"invalid OPML feed URL {xml_url!r}: {exc}"
                    ) from exc
                category = _attr_ci(child, "category") or group
                feeds.append(
                    {
                        "url": url,
                        "name": _optional_text(title or None, "OPML name", 120),
                        "category": _optional_text(category or None, "OPML category", 60),
                    }
                )
            else:
                walk(child, title or group)

    walk(root, None)
    return feeds


def load_feeds_config(path: str) -> List[Dict[str, Any]]:
    """Load a feeds.json (list or {"feeds": [...]}) or OPML file."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FEEDS_FILE_BYTES + 1)
    except OSError as exc:
        raise SignalBriefError(f"cannot read feeds file {path}: {exc}") from exc
    if len(raw) > MAX_FEEDS_FILE_BYTES:
        raise SignalBriefError(
            f"feeds file is too large (> {MAX_FEEDS_FILE_BYTES} bytes): {path}"
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SignalBriefError(f"feeds file is not valid UTF-8: {path}") from exc
    stripped = text.strip()
    if not stripped:
        return []
    extension = os.path.splitext(path)[1].lower()
    if extension in (".opml", ".xml") or stripped.startswith("<"):
        return _parse_opml(stripped)
    return _parse_feeds_json(stripped)


# ---------------------------------------------------------------------------
# Path / value resolution
# ---------------------------------------------------------------------------


def resolve_db_path(db: Optional[str] = None) -> str:
    if db:
        raw = db
    else:
        env = os.environ.get("AGENT_SIGNAL_DB", "")
        raw = env.strip() if env and env.strip() else DEFAULT_DB_RELATIVE
    return os.path.expanduser(str(raw))


def resolve_feeds_path(feeds: Optional[str] = None) -> Tuple[str, bool]:
    """Return (path, explicit). Explicit missing files are an error."""
    if feeds:
        return os.path.expanduser(str(feeds)), True
    env = os.environ.get("AGENT_SIGNAL_FEEDS", "")
    if env and env.strip():
        return os.path.expanduser(env.strip()), True
    return os.path.expanduser(DEFAULT_FEEDS_RELATIVE), False


def resolve_timeout(timeout: Any = None) -> float:
    raw: Any
    if timeout is None:
        raw = os.environ.get("AGENT_SIGNAL_TIMEOUT", str(DEFAULT_TIMEOUT))
    else:
        raw = timeout
    if isinstance(raw, bool):
        raise SignalBriefError("timeout must be a number")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise SignalBriefError("timeout must be a number") from exc
    if not (0 < value <= MAX_TIMEOUT):
        raise SignalBriefError(f"timeout must be between 0 and {MAX_TIMEOUT:g} seconds")
    return value


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise SignalBriefError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise SignalBriefError(f"{field} must be an integer")
    if isinstance(value, str) and INT_RE.match(value.strip()):
        return int(value.strip())
    raise SignalBriefError(f"{field} must be an integer")


def _int_in_range(value: Any, field: str, minimum: int, maximum: int) -> int:
    if value is None:
        raise SignalBriefError(f"{field} is required")
    number = _as_int(value, field)
    if number < minimum or number > maximum:
        raise SignalBriefError(f"{field} must be between {minimum} and {maximum}")
    return number


def _error_text(exc: BaseException) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    return message[:500]


# ---------------------------------------------------------------------------
# SQLite store
# ---------------------------------------------------------------------------


SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    url              TEXT    NOT NULL UNIQUE,
    name             TEXT,
    category         TEXT,
    created_at       TEXT    NOT NULL,
    last_fetched_at  TEXT,
    last_error       TEXT,
    last_item_count  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    guid             TEXT,
    link             TEXT    NOT NULL DEFAULT '',
    normalized_link  TEXT    NOT NULL DEFAULT '',
    title            TEXT    NOT NULL DEFAULT '',
    title_norm       TEXT    NOT NULL DEFAULT '',
    title_hash       TEXT    NOT NULL DEFAULT '',
    source           TEXT    NOT NULL DEFAULT '',
    published_at     TEXT,
    effective_at     TEXT    NOT NULL,
    pub_day          TEXT    NOT NULL,
    summary          TEXT    NOT NULL DEFAULT '',
    category         TEXT    NOT NULL DEFAULT '未分类',
    fetched_at       TEXT    NOT NULL,
    dedup_key        TEXT    NOT NULL,
    merged_sources   TEXT    NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_items_effective_at ON items (effective_at);
CREATE INDEX IF NOT EXISTS idx_items_title_hash ON items (title_hash, pub_day);
CREATE INDEX IF NOT EXISTS idx_items_normalized_link ON items (normalized_link);
CREATE INDEX IF NOT EXISTS idx_items_pub_day ON items (pub_day);
CREATE INDEX IF NOT EXISTS idx_items_category ON items (category);
CREATE INDEX IF NOT EXISTS idx_items_guid_source ON items (guid, source);
CREATE TABLE IF NOT EXISTS fetch_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_url         TEXT    NOT NULL,
    fetched_at       TEXT    NOT NULL,
    ok               INTEGER NOT NULL,
    items_fetched    INTEGER NOT NULL DEFAULT 0,
    items_new        INTEGER NOT NULL DEFAULT 0,
    items_merged     INTEGER NOT NULL DEFAULT 0,
    error            TEXT
);
CREATE TABLE IF NOT EXISTS topics (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword          TEXT    NOT NULL,
    keyword_norm     TEXT    NOT NULL UNIQUE,
    created_at       TEXT    NOT NULL
);
"""


def _load_json_list(raw: Any) -> List[str]:
    try:
        value = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item]


def _feed_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "url": row["url"],
        "name": row["name"],
        "category": row["category"],
        "created_at": row["created_at"],
        "last_fetched_at": row["last_fetched_at"],
        "last_error": row["last_error"],
        "last_item_count": row["last_item_count"],
    }


def _item_sources(row: sqlite3.Row) -> List[str]:
    sources: List[str] = []
    primary = (row["source"] or "").strip()
    if primary:
        sources.append(primary)
    for source in _load_json_list(row["merged_sources"]):
        if source and source not in sources:
            sources.append(source)
    return sources


def _item_dict(row: sqlite3.Row, score: Optional[int] = None) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "id": row["id"],
        "guid": row["guid"],
        "link": row["link"],
        "title": row["title"],
        "source": row["source"],
        "sources": _item_sources(row),
        "summary": row["summary"],
        "category": row["category"],
        "published_at": row["published_at"],
        "effective_at": row["effective_at"],
        "fetched_at": row["fetched_at"],
        "dedup_key": row["dedup_key"],
    }
    if score is not None:
        result["score"] = score
    return result


def _row_sources(row: sqlite3.Row) -> List[str]:
    sources = _item_sources(row)
    return sources if sources else ["未知来源"]


def _row_item_ref(row: sqlite3.Row) -> Dict[str, Any]:
    sources = _row_sources(row)
    return {
        "title": row["title"],
        "source": sources[0],
        "sources": sources,
        "published_at": row["published_at"],
        "effective_at": row["effective_at"],
        "link": row["link"],
    }


def _group_rows_by_title(rows: Sequence[sqlite3.Row]) -> List[Dict[str, Any]]:
    """Group window rows by normalized title (fallback: link / row id).

    Rows are expected newest-first. Sources are unioned in first-seen order;
    effective_at/published_at keep the newest value, and repeated rows with
    the same normalized title count once for hot topics.
    """
    groups: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for row in rows:
        title_norm = row["title_norm"] or normalize_title(row["title"])
        if title_norm:
            key = "title:" + title_norm
        else:
            norm_link = row["normalized_link"] or normalize_link(row["link"])
            key = ("link:" + norm_link) if norm_link else ("id:" + str(row["id"]))
        group = groups.get(key)
        if group is None:
            group = {
                "_key": key,
                "id": row["id"],
                "title": row["title"],
                "link": row["link"],
                "published_at": row["published_at"],
                "effective_at": row["effective_at"],
                "title_norm": title_norm,
                "sources": [],
            }
            groups[key] = group
            order.append(key)
        else:
            if row["effective_at"] > group["effective_at"]:
                group["effective_at"] = row["effective_at"]
                group["id"] = row["id"]
                if row["title"]:
                    group["title"] = row["title"]
                if row["link"]:
                    group["link"] = row["link"]
            if row["published_at"] and (
                group["published_at"] is None or row["published_at"] > group["published_at"]
            ):
                group["published_at"] = row["published_at"]
        for source in _row_sources(row):
            if source not in group["sources"]:
                group["sources"].append(source)
    return [groups[key] for key in order]


def _group_item_ref(group: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "title": group["title"],
        "source": group["sources"][0],
        "sources": list(group["sources"]),
        "published_at": group["published_at"],
        "effective_at": group["effective_at"],
        "link": group["link"],
    }


def _pick_representatives(
    groups_newest_first: Sequence[Dict[str, Any]], limit: int
) -> List[Dict[str, Any]]:
    """Newest first; the second pick prefers a different primary source."""
    if not groups_newest_first or limit <= 0:
        return []
    chosen = [groups_newest_first[0]]
    first_source = groups_newest_first[0]["sources"][0]
    if limit > 1:
        for group in groups_newest_first[1:]:
            if group["sources"][0] != first_source:
                chosen.append(group)
                break
    for group in groups_newest_first[1:]:
        if len(chosen) >= limit:
            break
        if any(group is picked for picked in chosen):
            continue
        chosen.append(group)
    return [_group_item_ref(group) for group in chosen[:limit]]


def _dedup_key(
    title_norm: str,
    t_hash: str,
    pub_day: str,
    normalized_link: str,
    source: str,
    guid: Optional[str],
    title: str,
    link: str,
    published_at: Optional[str],
) -> str:
    if title_norm:
        return f"title:{pub_day}:{t_hash}"
    if normalized_link:
        return "link:" + sha256_hex(normalized_link)
    if guid:
        return "guid:" + sha256_hex(f"{source}|{guid}")
    return "raw:" + sha256_hex("|".join([title, link, guid or "", published_at or ""]))


def _brief_time(value: Optional[str]) -> str:
    if not value:
        return "未知时间"
    try:
        dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return value
    return dt.strftime("%Y-%m-%d %H:%M UTC")


class SignalBrief:
    """RSS/Atom aggregation, dedup, briefing store and application logic."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        feeds_path: Optional[str] = None,
        timeout: Any = None,
        now_fn: Optional[Any] = None,
    ):
        self.db_path = resolve_db_path(db_path)
        self.feeds_path, self.feeds_explicit = resolve_feeds_path(feeds_path)
        self.timeout = resolve_timeout(timeout)
        self.now_fn = now_fn if now_fn is not None else utc_now
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA busy_timeout = 5000")
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            self.sync_feeds_from_config()
        except Exception:
            self.conn.close()
            raise

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "SignalBrief":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _now(self) -> str:
        value = self.now_fn()
        if isinstance(value, datetime):
            return fmt_datetime(value)
        return normalize_iso(value, "now")

    def _now_dt(self) -> datetime:
        return datetime.strptime(self._now(), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )

    # -- feeds -------------------------------------------------------------

    def sync_feeds_from_config(self) -> int:
        """Merge feeds.json / OPML entries into the feeds table."""
        path = self.feeds_path
        if not os.path.exists(path):
            if self.feeds_explicit:
                raise SignalBriefError(f"feeds file not found: {path}")
            return 0
        feed_defs = load_feeds_config(path)
        now = self._now()
        with self.conn:
            for feed in feed_defs:
                existing = self.conn.execute(
                    "SELECT id, name, category FROM feeds WHERE url = ?", (feed["url"],)
                ).fetchone()
                if existing is None:
                    self.conn.execute(
                        "INSERT INTO feeds (url, name, category, created_at) VALUES (?, ?, ?, ?)",
                        (feed["url"], feed["name"], feed["category"], now),
                    )
                else:
                    new_name = feed["name"] if feed["name"] is not None else existing["name"]
                    new_category = (
                        feed["category"] if feed["category"] is not None else existing["category"]
                    )
                    if new_name != existing["name"] or new_category != existing["category"]:
                        self.conn.execute(
                            "UPDATE feeds SET name = ?, category = ? WHERE id = ?",
                            (new_name, new_category, existing["id"]),
                        )
        return len(feed_defs)

    def add_feed(
        self, url: Any, name: Any = None, category: Any = None
    ) -> Dict[str, Any]:
        feed_url = _validate_feed_url(url)
        name_value = _optional_text(name, "name", 120)
        category_value = _optional_text(category, "category", 60)
        now = self._now()
        row = self.conn.execute(
            "SELECT * FROM feeds WHERE url = ?", (feed_url,)
        ).fetchone()
        if row is None:
            with self.conn:
                cursor = self.conn.execute(
                    "INSERT INTO feeds (url, name, category, created_at) VALUES (?, ?, ?, ?)",
                    (feed_url, name_value, category_value, now),
                )
            row = self.conn.execute(
                "SELECT * FROM feeds WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
            return {"created": True, "updated": False, "feed": _feed_dict(row)}
        new_name = name_value if name_value is not None else row["name"]
        new_category = category_value if category_value is not None else row["category"]
        updates = []
        params: List[Any] = []
        if new_name != row["name"]:
            updates.append("name = ?")
            params.append(new_name)
        if new_category != row["category"]:
            updates.append("category = ?")
            params.append(new_category)
        if updates:
            params.append(row["id"])
            with self.conn:
                self.conn.execute(
                    "UPDATE feeds SET " + ", ".join(updates) + " WHERE id = ?",
                    params,
                )
            row = self.conn.execute(
                "SELECT * FROM feeds WHERE id = ?", (row["id"],)
            ).fetchone()
        return {"created": False, "updated": bool(updates), "feed": _feed_dict(row)}

    def list_feeds(self) -> Dict[str, Any]:
        rows = self.conn.execute("SELECT * FROM feeds ORDER BY id").fetchall()
        return {"feeds": [_feed_dict(row) for row in rows], "count": len(rows)}

    # -- ingest ------------------------------------------------------------

    def _merge_into(
        self,
        existing: sqlite3.Row,
        title: str,
        title_norm: str,
        t_hash: str,
        link: str,
        norm_link: str,
        guid: Optional[str],
        summary: str,
        published_at: Optional[str],
        source: str,
    ) -> None:
        merged_sources = _load_json_list(existing["merged_sources"])
        current_sources = [existing["source"]] + merged_sources
        updates: Dict[str, Any] = {}
        if source and source not in current_sources:
            merged_sources.append(source)
            updates["merged_sources"] = json.dumps(merged_sources, ensure_ascii=False)
        if not existing["summary"] and summary:
            updates["summary"] = summary
        if not existing["link"] and link:
            updates["link"] = link
            if not existing["normalized_link"] and norm_link:
                updates["normalized_link"] = norm_link
        if not existing["guid"] and guid:
            updates["guid"] = guid
        new_title_norm = existing["title_norm"]
        new_t_hash = existing["title_hash"]
        if not existing["title"] and title:
            updates["title"] = title
            updates["title_norm"] = title_norm
            updates["title_hash"] = t_hash
            new_title_norm = title_norm
            new_t_hash = t_hash
        existing_published = existing["published_at"]
        if existing_published is None and published_at:
            updates["published_at"] = published_at
            updates["effective_at"] = published_at
            updates["pub_day"] = published_at[:10]
        existing_pub_day = updates.get("pub_day", existing["pub_day"])
        if new_title_norm:
            updates["dedup_key"] = _dedup_key(
                new_title_norm,
                new_t_hash,
                existing_pub_day,
                updates.get("normalized_link", existing["normalized_link"]),
                existing["source"],
                updates.get("guid", existing["guid"]),
                updates.get("title", existing["title"]),
                updates.get("link", existing["link"]),
                updates.get("published_at", existing_published),
            )
        if not updates:
            return
        assignments = ", ".join(f"{column} = ?" for column in updates)
        self.conn.execute(
            f"UPDATE items SET {assignments} WHERE id = ?",
            list(updates.values()) + [existing["id"]],
        )

    def _store_entry(
        self,
        entry: Mapping[str, Any],
        source: str,
        category: str,
        fetched_at: str,
        feed_url: str,
    ) -> str:
        """Insert one parsed entry or merge it into an existing item."""
        title = (entry.get("title") or "")[:TITLE_MAX_CHARS]
        link = entry.get("link") or ""
        guid = entry.get("guid") or None
        summary = (entry.get("summary") or "")[:SUMMARY_MAX_CHARS]
        published_at = entry.get("published_at")
        title_norm = normalize_title(title) if title else ""
        t_hash = sha256_hex(title_norm) if title_norm else ""
        norm_link = normalize_link(link)
        effective_at = published_at or fetched_at
        pub_day = effective_at[:10]

        existing: Optional[sqlite3.Row] = None
        if norm_link:
            existing = self.conn.execute(
                "SELECT * FROM items WHERE normalized_link = ? ORDER BY id LIMIT 1",
                (norm_link,),
            ).fetchone()
        if existing is None and guid:
            existing = self.conn.execute(
                "SELECT * FROM items WHERE guid = ? AND source = ? ORDER BY id LIMIT 1",
                (guid, source),
            ).fetchone()
        if existing is None and t_hash:
            existing = self.conn.execute(
                "SELECT * FROM items WHERE title_hash = ? AND pub_day = ? ORDER BY id LIMIT 1",
                (t_hash, pub_day),
            ).fetchone()
        if existing is None and title:
            tokens = title_tokens(title)
            if len(tokens) >= JACCARD_MIN_TOKENS:
                candidates = self.conn.execute(
                    "SELECT * FROM items WHERE pub_day = ? AND title != '' ORDER BY id",
                    (pub_day,),
                ).fetchall()
                for candidate in candidates:
                    candidate_tokens = title_tokens(candidate["title"])
                    if len(candidate_tokens) < JACCARD_MIN_TOKENS:
                        continue
                    if jaccard(tokens, candidate_tokens) >= JACCARD_THRESHOLD:
                        existing = candidate
                        break

        if existing is not None:
            self._merge_into(
                existing,
                title,
                title_norm,
                t_hash,
                link,
                norm_link,
                guid,
                summary,
                published_at,
                source,
            )
            return "merged"

        key = _dedup_key(
            title_norm,
            t_hash,
            pub_day,
            norm_link,
            source,
            guid,
            title,
            link,
            published_at,
        )
        self.conn.execute(
            """
            INSERT INTO items
                (guid, link, normalized_link, title, title_norm, title_hash,
                 source, published_at, effective_at, pub_day, summary, category,
                 fetched_at, dedup_key, merged_sources)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')
            """,
            (
                guid,
                link,
                norm_link,
                title,
                title_norm,
                t_hash,
                source,
                published_at,
                effective_at,
                pub_day,
                summary,
                category or DEFAULT_UNCATEGORIZED,
                fetched_at,
                key,
            ),
        )
        return "new"

    def refresh(self) -> Dict[str, Any]:
        """Fetch every registered feed; failures are recorded per source."""
        self.sync_feeds_from_config()
        started_at = self._now()
        feeds = self.conn.execute("SELECT * FROM feeds ORDER BY id").fetchall()
        results: List[Dict[str, Any]] = []
        total_fetched = 0
        total_new = 0
        total_merged = 0
        for feed in feeds:
            url = feed["url"]
            feed_name = (feed["name"] or "").strip()
            fetched = 0
            new_count = 0
            merged_count = 0
            ok = False
            error: Optional[str] = None
            learned_name = False
            try:
                data = fetch_feed(url, timeout=self.timeout)
                parsed = parse_feed(data, base_url=url)
                entries = parsed["items"]
                fetched = len(entries)
                if not feed_name:
                    feed_name = parsed["title"] or (
                        urllib.parse.urlsplit(url).hostname or url
                    )
                    learned_name = True
                feed_category = (feed["category"] or "").strip() or None
                fetched_at = self._now()
                with self.conn:
                    for entry in entries:
                        categories = entry.get("categories") or []
                        item_category = (
                            feed_category
                            or (categories[0][:60] if categories else None)
                            or DEFAULT_UNCATEGORIZED
                        )
                        outcome = self._store_entry(
                            entry, feed_name, item_category, fetched_at, url
                        )
                        if outcome == "new":
                            new_count += 1
                        else:
                            merged_count += 1
                    finished_at = self._now()
                    if learned_name:
                        self.conn.execute(
                            "UPDATE feeds SET name = ?, last_fetched_at = ?, last_error = NULL, last_item_count = ? WHERE id = ?",
                            (feed_name, finished_at, fetched, feed["id"]),
                        )
                    else:
                        self.conn.execute(
                            "UPDATE feeds SET last_fetched_at = ?, last_error = NULL, last_item_count = ? WHERE id = ?",
                            (finished_at, fetched, feed["id"]),
                        )
                    self.conn.execute(
                        """
                        INSERT INTO fetch_log
                            (feed_url, fetched_at, ok, items_fetched, items_new, items_merged, error)
                        VALUES (?, ?, 1, ?, ?, ?, NULL)
                        """,
                        (url, finished_at, fetched, new_count, merged_count),
                    )
                ok = True
            except Exception as exc:  # one bad source must not stop the rest
                error = _error_text(exc)
                finished_at = self._now()
                fetched = 0
                new_count = 0
                merged_count = 0
                try:
                    with self.conn:
                        self.conn.execute(
                            "UPDATE feeds SET last_fetched_at = ?, last_error = ?, last_item_count = 0 WHERE id = ?",
                            (finished_at, error, feed["id"]),
                        )
                        self.conn.execute(
                            """
                            INSERT INTO fetch_log
                                (feed_url, fetched_at, ok, items_fetched, items_new, items_merged, error)
                            VALUES (?, ?, 0, 0, 0, 0, ?)
                            """,
                            (url, finished_at, error),
                        )
                except sqlite3.Error:
                    pass
            total_fetched += fetched
            total_new += new_count
            total_merged += merged_count
            results.append(
                {
                    "url": url,
                    "name": feed_name or None,
                    "ok": ok,
                    "fetched": fetched,
                    "new": new_count,
                    "merged": merged_count,
                    "error": error,
                }
            )
        finished_at = self._now()
        errors = [
            {"url": result["url"], "error": result["error"]}
            for result in results
            if not result["ok"]
        ]
        return {
            "started_at": started_at,
            "finished_at": finished_at,
            "feeds_total": len(feeds),
            "feeds_ok": sum(1 for result in results if result["ok"]),
            "feeds_failed": len(errors),
            "fetched": total_fetched,
            "new_items": total_new,
            "merged_items": total_merged,
            "errors": errors,
            "results": results,
        }

    # -- queries -----------------------------------------------------------

    def list_items(
        self, since: Any = None, category: Any = None, limit: Any = DEFAULT_LIST_LIMIT
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIST_LIMIT)
        category_value = _optional_text(category, "category", 60)
        since_iso = parse_since(since, self._now_dt())
        clauses: List[str] = []
        params: List[Any] = []
        if since_iso:
            clauses.append("effective_at >= ?")
            params.append(since_iso)
        if category_value:
            clauses.append("category = ? COLLATE NOCASE")
            params.append(category_value)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        total = self.conn.execute(
            "SELECT COUNT(*) FROM items" + where, params
        ).fetchone()[0]
        rows = self.conn.execute(
            "SELECT * FROM items" + where + " ORDER BY effective_at DESC, id DESC LIMIT ?",
            params + [limit_value],
        ).fetchall()
        return {
            "items": [_item_dict(row) for row in rows],
            "count": len(rows),
            "total": int(total),
            "since": since_iso,
            "category": category_value,
        }

    def search_items(self, query: Any, limit: Any = DEFAULT_SEARCH_LIMIT) -> Dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise SignalBriefError("query must be a non-empty string")
        limit_value = _int_in_range(limit, "limit", 1, MAX_SEARCH_LIMIT)
        terms = query_terms(query)
        if not terms:
            return {"query": query, "items": [], "count": 0}
        rows = self.conn.execute(
            "SELECT * FROM items ORDER BY effective_at DESC, id DESC"
        ).fetchall()
        scored: List[Tuple[int, sqlite3.Row]] = []
        for row in rows:
            title_set = doc_token_set(row["title"])
            all_set = (
                title_set
                | doc_token_set(row["summary"])
                | doc_token_set(row["source"])
                | doc_token_set(row["category"])
            )
            base = sum(weight for term, weight in terms.items() if term in all_set)
            if base <= 0:
                continue
            bonus = sum(weight for term, weight in terms.items() if term in title_set)
            scored.append((base + bonus, row))
        scored.sort(
            key=lambda pair: (pair[0], pair[1]["effective_at"], pair[1]["id"]),
            reverse=True,
        )
        items = []
        for score, row in scored[:limit_value]:
            item = _item_dict(row)
            item["score"] = score
            items.append(item)
        return {"query": query, "items": items, "count": len(items)}

    def build_brief(
        self,
        hours: Any = DEFAULT_BRIEF_HOURS,
        limit: Any = DEFAULT_BRIEF_LIMIT,
        category: Any = None,
    ) -> str:
        hours_value = _int_in_range(hours, "hours", 1, MAX_BRIEF_HOURS)
        limit_value = _int_in_range(limit, "limit", 1, MAX_BRIEF_LIMIT)
        category_value = _optional_text(category, "category", 60)
        now_dt = self._now_dt()
        cutoff = fmt_datetime(now_dt - timedelta(hours=hours_value))
        clauses = ["effective_at >= ?"]
        params: List[Any] = [cutoff]
        if category_value:
            clauses.append("category = ? COLLATE NOCASE")
            params.append(category_value)
        where = " AND ".join(clauses)
        total = self.conn.execute(
            "SELECT COUNT(*) FROM items WHERE " + where, params
        ).fetchone()[0]
        rows = self.conn.execute(
            "SELECT * FROM items WHERE " + where + " ORDER BY effective_at DESC, id DESC LIMIT ?",
            params + [limit_value],
        ).fetchall()

        date_label = now_dt.strftime("%Y-%m-%d")
        heading = f"# 信息早报 · {date_label}（最近 {hours_value} 小时"
        if category_value:
            heading += f" · 分类：{category_value}"
        heading += "）"
        lines = [heading, ""]
        lines.append(
            f"窗口内共 {int(total)} 条（跨源去重后），展示最近 {len(rows)} 条。"
        )
        if not rows:
            lines.extend(["", f"最近 {hours_value} 小时内没有符合条件的条目。"])
            return "\n".join(lines) + "\n"

        groups: Dict[str, List[Dict[str, Any]]] = {}
        for row in rows:
            item = _item_dict(row)
            groups.setdefault(item["category"] or DEFAULT_UNCATEGORIZED, []).append(item)
        for group_name in sorted(groups):
            lines.extend(["", f"## {group_name}", ""])
            for item in groups[group_name]:
                title = WS_RE.sub(" ", item["title"]).strip() or "（无标题）"
                sources = " / ".join(item["sources"]) or "未知来源"
                when = _brief_time(item["published_at"] or item["fetched_at"])
                summary = WS_RE.sub(" ", item["summary"]).strip() or "（无摘要）"
                link = item["link"] or "（无链接）"
                lines.append(f"- **{title}**")
                lines.append(f"  - 来源：{sources} · {when}")
                lines.append(f"  - 摘要：{summary}")
                lines.append(f"  - 链接：{link}")
        return "\n".join(lines) + "\n"

    def stats(self) -> Dict[str, Any]:
        feed_count = self.conn.execute("SELECT COUNT(*) FROM feeds").fetchone()[0]
        item_count = self.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        by_category = {
            row[0]: int(row[1])
            for row in self.conn.execute(
                "SELECT category, COUNT(*) FROM items GROUP BY category ORDER BY category"
            )
        }
        by_source = {
            row[0]: int(row[1])
            for row in self.conn.execute(
                "SELECT source, COUNT(*) FROM items GROUP BY source ORDER BY source"
            )
        }
        last_item_at = self.conn.execute("SELECT MAX(effective_at) FROM items").fetchone()[0]
        last_refresh_at = self.conn.execute("SELECT MAX(fetched_at) FROM fetch_log").fetchone()[0]
        error_rows = self.conn.execute(
            "SELECT url, name, last_error, last_fetched_at FROM feeds WHERE last_error IS NOT NULL ORDER BY id"
        ).fetchall()
        return {
            "feeds": int(feed_count),
            "items": int(item_count),
            "categories": by_category,
            "sources": by_source,
            "last_item_at": last_item_at,
            "last_refresh_at": last_refresh_at,
            "feeds_with_errors": len(error_rows),
            "errors": [
                {
                    "url": row["url"],
                    "name": row["name"],
                    "error": row["last_error"],
                    "last_fetched_at": row["last_fetched_at"],
                }
                for row in error_rows
            ],
        }

    # -- hot topics / topic watch -----------------------------------------

    def _report_window(
        self, hours: Any, since: Any, default_hours: int
    ) -> Dict[str, Any]:
        if hours is not None and since is not None:
            raise SignalBriefError("provide either hours or since, not both")
        now_dt = self._now_dt()
        if since is not None:
            if not isinstance(since, str):
                raise SignalBriefError("since must be a string")
            if not since.strip():
                raise SignalBriefError("since must not be empty")
            cutoff = parse_since(since, now_dt)
            if cutoff is None:  # pragma: no cover - guarded above
                raise SignalBriefError("since must not be empty")
            window: Dict[str, Any] = {"since": cutoff}
        else:
            hours_value = _int_in_range(
                default_hours if hours is None else hours, "hours", 1, MAX_BRIEF_HOURS
            )
            cutoff = fmt_datetime(now_dt - timedelta(hours=hours_value))
            window = {"hours": hours_value}
        return {
            "generated_at": fmt_datetime(now_dt),
            "window": window,
            "cutoff": cutoff,
            "now_dt": now_dt,
        }

    @staticmethod
    def _window_payload(window: Mapping[str, Any]) -> Dict[str, Any]:
        return {
            "generated_at": window["generated_at"],
            "window": window["window"],
            "cutoff": window["cutoff"],
        }

    def _window_rows(self, cutoff: str) -> List[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM items WHERE effective_at >= ? ORDER BY effective_at DESC, id DESC",
            (cutoff,),
        ).fetchall()

    def hot_topics(
        self,
        hours: Any = None,
        since: Any = None,
        limit: Any = DEFAULT_HOT_LIMIT,
        min_count: Any = DEFAULT_HOT_MIN_COUNT,
        min_sources: Any = DEFAULT_HOT_MIN_SOURCES,
    ) -> Dict[str, Any]:
        """Rank repeated topics in the time window (stdlib heuristics only)."""
        limit_value = _int_in_range(limit, "limit", 1, MAX_HOT_LIMIT)
        min_count_value = _int_in_range(min_count, "min_count", 1, MAX_HOT_MIN_COUNT)
        min_sources_value = _int_in_range(
            min_sources, "min_sources", 1, MAX_HOT_MIN_SOURCES
        )
        window = self._report_window(hours, since, DEFAULT_HOT_HOURS)
        rows = self._window_rows(window["cutoff"])
        groups = _group_rows_by_title(rows)
        now_dt = window["now_dt"]

        stats: Dict[str, Dict[str, Any]] = {}
        for group in groups:
            effective_dt = _parse_stored_dt(group["effective_at"])
            age_hours = max(0.0, (now_dt - effective_dt).total_seconds() / 3600.0)
            freshness = 1.0 / (1.0 + age_hours / 24.0)
            for term, surface in hot_title_terms(group["title"]).items():
                st = stats.get(term)
                if st is None:
                    st = stats[term] = {
                        "count": 0,
                        "freshness_sum": 0.0,
                        "sources": {},
                        "items": [],
                        "forms": {},
                    }
                st["count"] += 1
                st["freshness_sum"] += freshness
                for source in group["sources"]:
                    st["sources"][source] = st["sources"].get(source, 0) + 1
                st["items"].append(group)
                st["forms"][surface] = st["forms"].get(surface, 0) + 1

        candidates: List[Dict[str, Any]] = []
        for term, st in stats.items():
            count = st["count"]
            source_count = len(st["sources"])
            if count < min_count_value or source_count < min_sources_value:
                continue
            freshness = st["freshness_sum"] / count
            score = count * (1.0 + 0.5 * (source_count - 1)) * (0.7 + 0.6 * freshness)
            candidates.append(
                {
                    "canonical": term,
                    "count": count,
                    "source_count": source_count,
                    "freshness": freshness,
                    "score": score,
                    "sources": st["sources"],
                    "items": st["items"],
                    "forms": st["forms"],
                }
            )
        candidates.sort(
            key=lambda c: (
                -c["score"],
                -c["count"],
                -c["source_count"],
                -len(c["canonical"]),
                -c["freshness"],
                c["canonical"],
            )
        )

        selected: List[Dict[str, Any]] = []
        for cand in candidates:
            if any(
                _hot_terms_overlap(cand["canonical"], other["canonical"])
                for other in selected
            ):
                continue
            selected.append(cand)
            if len(selected) >= limit_value:
                break

        topics: List[Dict[str, Any]] = []
        for rank, cand in enumerate(selected, start=1):
            items_sorted = sorted(
                cand["items"], key=lambda g: (g["effective_at"], g["id"]), reverse=True
            )
            display = max(
                cand["forms"].items(),
                key=lambda kv: (
                    kv[1],
                    sum(1 for char in kv[0] if char.isupper()),
                    -len(kv[0]),
                    kv[0],
                ),
            )[0]
            topics.append(
                {
                    "rank": rank,
                    "topic": display,
                    "count": cand["count"],
                    "source_count": cand["source_count"],
                    "sources": [
                        {"source": source, "count": n}
                        for source, n in sorted(
                            cand["sources"].items(), key=lambda kv: (-kv[1], kv[0])
                        )
                    ],
                    "freshness": round(cand["freshness"], 4),
                    "score": round(cand["score"], 4),
                    "latest_at": items_sorted[0]["effective_at"] if items_sorted else None,
                    "representative_items": _pick_representatives(
                        items_sorted, HOT_REP_LIMIT
                    ),
                }
            )
        return {
            **self._window_payload(window),
            "limit": limit_value,
            "min_count": min_count_value,
            "min_sources": min_sources_value,
            "raw_items_in_window": len(rows),
            "items_in_window": len(groups),
            "topics": topics,
            "count": len(topics),
        }

    @staticmethod
    def _topic_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "keyword": row["keyword"],
            "created_at": row["created_at"],
        }

    def add_topic(self, keyword: Any) -> Dict[str, Any]:
        display = clean_topic_keyword(keyword)
        norm = normalize_topic_key(display)
        now = self._now()
        row = self.conn.execute(
            "SELECT * FROM topics WHERE keyword_norm = ?", (norm,)
        ).fetchone()
        if row is None:
            with self.conn:
                cursor = self.conn.execute(
                    "INSERT INTO topics (keyword, keyword_norm, created_at) VALUES (?, ?, ?)",
                    (display, norm, now),
                )
            row = self.conn.execute(
                "SELECT * FROM topics WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
            return {"created": True, "updated": False, "topic": self._topic_dict(row)}
        updated = False
        if row["keyword"] != display:
            with self.conn:
                self.conn.execute(
                    "UPDATE topics SET keyword = ? WHERE id = ?", (display, row["id"])
                )
            row = self.conn.execute(
                "SELECT * FROM topics WHERE id = ?", (row["id"],)
            ).fetchone()
            updated = True
        return {"created": False, "updated": updated, "topic": self._topic_dict(row)}

    def remove_topic(self, keyword: Any) -> Dict[str, Any]:
        display = clean_topic_keyword(keyword)
        norm = normalize_topic_key(display)
        row = self.conn.execute(
            "SELECT * FROM topics WHERE keyword_norm = ?", (norm,)
        ).fetchone()
        if row is None:
            return {"removed": False, "topic": display}
        with self.conn:
            self.conn.execute("DELETE FROM topics WHERE id = ?", (row["id"],))
        return {"removed": True, "topic": row["keyword"]}

    def list_topics(self) -> Dict[str, Any]:
        rows = self.conn.execute("SELECT * FROM topics ORDER BY id").fetchall()
        return {"topics": [self._topic_dict(row) for row in rows], "count": len(rows)}

    def track_topic(
        self, topic: Any = None, hours: Any = None, since: Any = None
    ) -> Dict[str, Any]:
        """Report matches for one topic (watched or not) or all watched topics."""
        window = self._report_window(hours, since, DEFAULT_TOPIC_HOURS)
        targets: List[Tuple[str, Optional[sqlite3.Row]]] = []
        if topic is None:
            rows = self.conn.execute("SELECT * FROM topics ORDER BY id").fetchall()
            targets = [(row["keyword"], row) for row in rows]
        else:
            display = clean_topic_keyword(topic)
            norm = normalize_topic_key(display)
            row = self.conn.execute(
                "SELECT * FROM topics WHERE keyword_norm = ?", (norm,)
            ).fetchone()
            targets.append((row["keyword"], row) if row is not None else (display, None))

        prepared: List[Tuple[sqlite3.Row, set]] = []
        for row in self._window_rows(window["cutoff"]):
            tokens = (
                doc_token_set(row["title"])
                | doc_token_set(row["summary"])
                | doc_token_set(row["source"])
                | doc_token_set(row["category"])
            )
            prepared.append((row, tokens))

        reports: List[Dict[str, Any]] = []
        for keyword, watched_row in targets:
            matched = [row for row, tokens in prepared if topic_matches(tokens, keyword)]
            matched.sort(key=lambda r: (r["effective_at"], r["id"]))
            reports.append(self._topic_report(keyword, watched_row, matched))
        return {
            **self._window_payload(window),
            "topics": reports,
            "count": len(reports),
        }

    @staticmethod
    def _topic_report(
        keyword: str,
        watched_row: Optional[sqlite3.Row],
        matched: Sequence[sqlite3.Row],
    ) -> Dict[str, Any]:
        source_counts: Dict[str, int] = {}
        by_day_raw: Dict[str, Dict[str, Any]] = {}
        for row in matched:
            day = row["effective_at"][:10]
            bucket = by_day_raw.get(day)
            if bucket is None:
                bucket = by_day_raw[day] = {"count": 0, "sources": {}}
            bucket["count"] += 1
            for source in _row_sources(row):
                source_counts[source] = source_counts.get(source, 0) + 1
                bucket["sources"][source] = bucket["sources"].get(source, 0) + 1
        by_day = []
        for day in sorted(by_day_raw):
            bucket = by_day_raw[day]
            by_day.append(
                {
                    "date": day,
                    "count": bucket["count"],
                    "source_count": len(bucket["sources"]),
                    "sources": [
                        {"source": source, "count": n}
                        for source, n in sorted(
                            bucket["sources"].items(), key=lambda kv: (-kv[1], kv[0])
                        )
                    ],
                }
            )

        newest = sorted(
            matched, key=lambda r: (r["effective_at"], r["id"]), reverse=True
        )
        reps: List[Dict[str, Any]] = []
        chosen_ids: set = set()
        if newest:
            reps.append(_row_item_ref(newest[0]))
            chosen_ids.add(newest[0]["id"])
            first_source = _row_sources(newest[0])[0]
            if TOPIC_REP_LIMIT > 1:
                for row in newest[1:]:
                    if _row_sources(row)[0] != first_source:
                        reps.append(_row_item_ref(row))
                        chosen_ids.add(row["id"])
                        break
            for row in newest[1:]:
                if len(reps) >= TOPIC_REP_LIMIT:
                    break
                if row["id"] in chosen_ids:
                    continue
                reps.append(_row_item_ref(row))
                chosen_ids.add(row["id"])
        timeline = [
            {
                "date": row["effective_at"][:10],
                "effective_at": row["effective_at"],
                "title": row["title"],
                "source": _row_sources(row)[0],
                "sources": _row_sources(row),
                "link": row["link"],
            }
            for row in matched[-TOPIC_TIMELINE_LIMIT:]
        ]
        return {
            "keyword": keyword,
            "watched": watched_row is not None,
            "created_at": watched_row["created_at"] if watched_row is not None else None,
            "count": len(matched),
            "source_count": len(source_counts),
            "sources": [
                {"source": source, "count": n}
                for source, n in sorted(
                    source_counts.items(), key=lambda kv: (-kv[1], kv[0])
                )
            ],
            "first_seen_at": matched[0]["effective_at"] if matched else None,
            "last_seen_at": matched[-1]["effective_at"] if matched else None,
            "representative_items": reps[:TOPIC_REP_LIMIT],
            "by_day": by_day,
            "timeline_total": len(matched),
            "timeline": timeline,
        }


# ---------------------------------------------------------------------------
# MCP tool definitions and dispatch
# ---------------------------------------------------------------------------


def _tool(
    name: str,
    title: str,
    description: str,
    properties: Dict[str, Any],
    required: Sequence[str] = (),
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": schema,
    }


TOOLS: List[Dict[str, Any]] = [
    _tool(
        "add_feed",
        "Add feed",
        "Register an RSS/Atom feed URL in the local database (does not fetch "
        "immediately). Re-adding the same URL updates the provided name/category.",
        {
            "url": {"type": "string", "description": "http(s) URL of the RSS/Atom feed."},
            "name": {"type": "string", "description": "Optional display name / source label."},
            "category": {"type": "string", "description": "Optional briefing category."},
        },
        required=("url",),
    ),
    _tool(
        "list_feeds",
        "List feeds",
        "List registered feeds with name, category and last fetch status/error.",
        {},
    ),
    _tool(
        "refresh",
        "Refresh feeds",
        "Fetch every registered feed (and merge feeds from the configured "
        "feeds.json/OPML), parse RSS 2.0/Atom entries, deduplicate and store "
        "new items. A failing source is recorded in errors and does not stop "
        "the others.",
        {},
    ),
    _tool(
        "list_items",
        "List items",
        "List stored, deduplicated items newest first. Optional since: relative "
        "'24h'/'7d'/'2w' or ISO-8601 timestamp; optional category and limit.",
        {
            "since": {
                "type": "string",
                "description": "Relative duration (e.g. 24h, 7d, 2w) or ISO-8601 timestamp.",
            },
            "category": {"type": "string", "description": "Filter by category (case-insensitive for ASCII)."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_LIMIT,
                "default": DEFAULT_LIST_LIMIT,
                "description": "Maximum items to return (default 50).",
            },
        },
    ),
    _tool(
        "search_items",
        "Search items",
        "Lexical search over stored item titles/summaries/sources/categories "
        "(ASCII words + Chinese characters/bigrams). Ranked by term coverage "
        "with a title bonus, then recency.",
        {
            "query": {"type": "string", "description": "Search query (non-empty)."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_SEARCH_LIMIT,
                "default": DEFAULT_SEARCH_LIMIT,
                "description": "Maximum matches to return (default 20).",
            },
        },
        required=("query",),
    ),
    _tool(
        "build_brief",
        "Build brief",
        "Build a Markdown morning brief from stored deduplicated items in the "
        "last N hours: title, source(s), time, link and the feed-provided "
        "summary. No LLM is called and full articles are not fetched.",
        {
            "hours": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_BRIEF_HOURS,
                "default": DEFAULT_BRIEF_HOURS,
                "description": "Look-back window in hours (default 24).",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_BRIEF_LIMIT,
                "default": DEFAULT_BRIEF_LIMIT,
                "description": "Maximum items shown in the brief (default 10).",
            },
            "category": {"type": "string", "description": "Optional category filter."},
        },
    ),
    _tool(
        "stats",
        "Stats",
        "Return counts of feeds/items, category and source breakdowns, last "
        "item/refresh time and feeds whose last fetch failed.",
        {},
    ),
    _tool(
        "hot_topics",
        "Hot topics",
        "Rank repeated hot topics/keywords from stored item titles in a time "
        "window (default last 24h; pass hours OR since, not both). Heuristic, "
        "stdlib-only: English words/adjacent word pairs and 2-4 character "
        "Chinese n-grams with stop-word and particle filtering; duplicate "
        "titles are grouped, merged sources are counted, and results are ranked "
        "by mentions, source diversity and freshness. Returns rank, topic, "
        "count, source_count, source distribution, freshness, score and 1-2 "
        "representative items (title/source/time/link).",
        {
            "hours": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_BRIEF_HOURS,
                "description": "Look-back window in hours (default 24). Do not combine with since.",
            },
            "since": {
                "type": "string",
                "description": "Relative duration (e.g. 24h, 7d, 2w) or ISO-8601 timestamp; alternative to hours.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HOT_LIMIT,
                "default": DEFAULT_HOT_LIMIT,
                "description": "Maximum topics to return (default 10).",
            },
            "min_count": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HOT_MIN_COUNT,
                "default": DEFAULT_HOT_MIN_COUNT,
                "description": "Minimum distinct titles mentioning a topic (default 2).",
            },
            "min_sources": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HOT_MIN_SOURCES,
                "default": DEFAULT_HOT_MIN_SOURCES,
                "description": "Minimum distinct sources for a topic (default 2).",
            },
        },
    ),
    _tool(
        "track_topic",
        "Track topics",
        "Manage the watched-topic list or report matches. action='add' or "
        "'remove' needs topic (English/Chinese keyword); action='list' returns "
        "watched topics; action='report' analyses topic (watched or not) or, if "
        "topic is omitted, every watched topic. Reports include match count, "
        "source distribution, representative items, by-day counts and a "
        "timeline for the window (default 24h; hours or since, not both).",
        {
            "action": {
                "type": "string",
                "enum": ["add", "remove", "list", "report"],
                "description": "add / remove / list / report.",
            },
            "topic": {
                "type": "string",
                "description": "Topic keyword; required for add/remove, optional for report (omit = all watched topics).",
            },
            "hours": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_BRIEF_HOURS,
                "description": "Report look-back window in hours (default 24). Do not combine with since.",
            },
            "since": {
                "type": "string",
                "description": "Relative duration (24h / 7d / 2w) or ISO-8601 timestamp; alternative to hours.",
            },
        },
        required=("action",),
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def execute_tool(app: SignalBrief, name: Any, arguments: Any) -> str:
    if not isinstance(name, str) or not name:
        raise SignalBriefError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise SignalBriefError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise SignalBriefError("arguments must be an object")
    args = arguments

    if name == "add_feed":
        if "url" not in args:
            raise SignalBriefError("missing required argument: url")
        return _dumps(app.add_feed(args.get("url"), name=args.get("name"), category=args.get("category")))
    if name == "list_feeds":
        return _dumps(app.list_feeds())
    if name == "refresh":
        return _dumps(app.refresh())
    if name == "list_items":
        return _dumps(
            app.list_items(
                since=args.get("since"),
                category=args.get("category"),
                limit=args.get("limit", DEFAULT_LIST_LIMIT),
            )
        )
    if name == "search_items":
        if "query" not in args:
            raise SignalBriefError("missing required argument: query")
        return _dumps(app.search_items(args.get("query"), limit=args.get("limit", DEFAULT_SEARCH_LIMIT)))
    if name == "build_brief":
        return app.build_brief(
            hours=args.get("hours", DEFAULT_BRIEF_HOURS),
            limit=args.get("limit", DEFAULT_BRIEF_LIMIT),
            category=args.get("category"),
        )
    if name == "stats":
        return _dumps(app.stats())
    if name == "hot_topics":
        return _dumps(
            app.hot_topics(
                hours=args.get("hours"),
                since=args.get("since"),
                limit=args.get("limit", DEFAULT_HOT_LIMIT),
                min_count=args.get("min_count", DEFAULT_HOT_MIN_COUNT),
                min_sources=args.get("min_sources", DEFAULT_HOT_MIN_SOURCES),
            )
        )
    if name == "track_topic":
        action = args.get("action")
        if not isinstance(action, str) or not action.strip():
            raise SignalBriefError("missing required argument: action")
        action = action.strip().lower()
        if action == "add":
            if args.get("topic") is None:
                raise SignalBriefError("missing required argument: topic")
            return _dumps(app.add_topic(args.get("topic")))
        if action == "remove":
            if args.get("topic") is None:
                raise SignalBriefError("missing required argument: topic")
            return _dumps(app.remove_topic(args.get("topic")))
        if action == "list":
            return _dumps(app.list_topics())
        if action == "report":
            return _dumps(
                app.track_topic(
                    topic=args.get("topic"),
                    hours=args.get("hours"),
                    since=args.get("since"),
                )
            )
        raise SignalBriefError(
            f"unknown action: {action!r} (expected add, remove, list or report)"
        )
    raise SignalBriefError(f"unknown tool: {name}")  # pragma: no cover


# ---------------------------------------------------------------------------
# MCP stdio server (newline-delimited JSON-RPC 2.0)
# ---------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _rpc_error(
    request_id: Any, code: int, message: str, data: Any = None
) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _rpc_result(request_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class McpServer:
    """Newline-delimited JSON-RPC 2.0 MCP server over text streams."""

    def __init__(self, app: SignalBrief, stdin: Any = None, stdout: Any = None):
        self.app = app
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout

    def send(self, payload: Mapping[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        self.stdout.write(line + "\n")
        self.stdout.flush()

    def run(self) -> None:
        for raw_line in self.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                self.send(_rpc_error(None, -32700, f"Parse error: {exc.msg}"))
                continue
            response = self.handle_message(message)
            if response is not None:
                self.send(response)

    def handle_message(self, message: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict):
            return _rpc_error(None, -32600, "Invalid Request: expected a JSON object")
        is_notification = "id" not in message
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0":
            if is_notification:
                return None
            return _rpc_error(
                request_id, -32600, "Invalid Request: jsonrpc must be '2.0'"
            )
        method = message.get("method")
        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _rpc_error(request_id, -32600, "Invalid Request: missing method")
        params = message.get("params")
        if params is None:
            params = {}
        if is_notification:
            return None
        try:
            result = self._dispatch(method, params)
        except RpcError as exc:
            return _rpc_error(request_id, exc.code, exc.message, exc.data)
        except Exception as exc:  # pragma: no cover - defensive guard
            return _rpc_error(request_id, -32603, f"Internal error: {exc}")
        return _rpc_result(request_id, result)

    def _dispatch(self, method: str, params: Any) -> Any:
        if method == "initialize":
            requested = params.get("protocolVersion") if isinstance(params, dict) else None
            protocol = (
                requested
                if isinstance(requested, str) and requested
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": (
                    "Personal RSS/Atom briefing store. Call refresh to fetch feeds, "
                    "list_items/search_items to inspect the deduplicated store, and "
                    "build_brief for a Markdown morning brief. Use hot_topics for a "
                    "ranked daily hot-topic list and track_topic to manage watched "
                    "topics (add/remove/list) or report their matches by window/day. "
                    "Briefs contain feed summaries only; write any AI summary "
                    "yourself."
                ),
            }
        if method == "ping":
            return {}
        if method == "notifications/initialized":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            if not isinstance(params, dict):
                raise RpcError(-32602, "Invalid params: expected an object")
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(
                    -32602, "Invalid params: 'name' must be a non-empty string"
                )
            arguments = params.get("arguments", {})
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                raise RpcError(
                    -32602, "Invalid params: 'arguments' must be an object"
                )
            try:
                text = execute_tool(self.app, name, arguments)
            except Exception as exc:
                return {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                }
            return {"content": [{"type": "text", "text": text}]}
        raise RpcError(-32601, f"Method not found: {method}")


def serve_forever(app: SignalBrief) -> int:
    """Run the MCP stdio server until stdin closes."""
    try:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    server = McpServer(app)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="signal_brief_lite.py",
        description=(
            "Signal Brief Lite: local RSS/Atom aggregation and Markdown morning "
            "brief with an MCP stdio server. Default DB: $AGENT_SIGNAL_DB or "
            "./.signal-brief/signals.sqlite3; default feeds: $AGENT_SIGNAL_FEEDS "
            "or ./.signal-brief/feeds.json"
        ),
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help="SQLite database path (default: $AGENT_SIGNAL_DB or .signal-brief/signals.sqlite3)",
    )
    parser.add_argument(
        "--feeds",
        metavar="PATH",
        default=None,
        help="feeds.json / OPML path (default: $AGENT_SIGNAL_FEEDS or .signal-brief/feeds.json)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Per-feed HTTP timeout in seconds (default: $AGENT_SIGNAL_TIMEOUT or 15)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    subparsers.required = True

    def add_common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--db", dest="db_sub", metavar="PATH", default=None,
            help="SQLite database path (overrides the global --db)",
        )
        subparser.add_argument(
            "--feeds", dest="feeds_sub", metavar="PATH", default=None,
            help="feeds.json / OPML path (overrides the global --feeds)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_common(p_serve)

    p_add = subparsers.add_parser("add-feed", help="Register a feed URL (JSON output)")
    add_common(p_add)
    p_add.add_argument("url", help="RSS/Atom feed URL")
    p_add.add_argument("--name", default=None, help="Display name / source label")
    p_add.add_argument("--category", default=None, help="Briefing category")

    p_list_feeds = subparsers.add_parser("list-feeds", help="List registered feeds (JSON)")
    add_common(p_list_feeds)

    p_refresh = subparsers.add_parser("refresh", help="Fetch all feeds and store new items (JSON)")
    add_common(p_refresh)

    p_list = subparsers.add_parser("list", help="List stored items (JSON)")
    add_common(p_list)
    p_list.add_argument("--since", default=None, help="24h / 7d / 2w or ISO-8601 timestamp")
    p_list.add_argument("--category", default=None, help="Category filter")
    p_list.add_argument("--limit", type=int, default=DEFAULT_LIST_LIMIT)

    p_search = subparsers.add_parser("search", help="Search stored items (JSON)")
    add_common(p_search)
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--limit", type=int, default=DEFAULT_SEARCH_LIMIT)

    p_brief = subparsers.add_parser("brief", help="Print a Markdown brief")
    add_common(p_brief)
    p_brief.add_argument("--hours", type=int, default=DEFAULT_BRIEF_HOURS)
    p_brief.add_argument("--limit", type=int, default=DEFAULT_BRIEF_LIMIT)
    p_brief.add_argument("--category", default=None, help="Category filter")

    p_stats = subparsers.add_parser("stats", help="Print feed/item statistics (JSON)")
    add_common(p_stats)

    p_hot = subparsers.add_parser(
        "hot-topics", help="Rank repeated multi-source topics in a time window (JSON)"
    )
    add_common(p_hot)
    p_hot.add_argument("--hours", type=int, default=None, help="Look-back window in hours (default 24)")
    p_hot.add_argument("--since", default=None, help="24h / 7d / 2w or ISO-8601 timestamp (instead of --hours)")
    p_hot.add_argument("--limit", type=int, default=DEFAULT_HOT_LIMIT, help="Maximum topics (default 10)")
    p_hot.add_argument("--min-count", type=int, default=DEFAULT_HOT_MIN_COUNT, help="Minimum distinct titles (default 2)")
    p_hot.add_argument("--min-sources", type=int, default=DEFAULT_HOT_MIN_SOURCES, help="Minimum distinct sources (default 2)")

    p_add_topic = subparsers.add_parser("add-topic", help="Add a watched topic keyword (JSON)")
    add_common(p_add_topic)
    p_add_topic.add_argument("keyword", help="Topic keyword (English and/or Chinese)")

    p_remove_topic = subparsers.add_parser("remove-topic", help="Remove a watched topic keyword (JSON)")
    add_common(p_remove_topic)
    p_remove_topic.add_argument("keyword", help="Topic keyword to remove")

    p_list_topics = subparsers.add_parser("list-topics", help="List watched topic keywords (JSON)")
    add_common(p_list_topics)

    p_track = subparsers.add_parser(
        "track-topic", help="Report matches for a topic or all watched topics (JSON)"
    )
    add_common(p_track)
    p_track.add_argument("topic", nargs="?", default=None, help="Topic keyword (omit to report all watched topics)")
    p_track.add_argument("--hours", type=int, default=None, help="Look-back window in hours (default 24)")
    p_track.add_argument("--since", default=None, help="24h / 7d / 2w or ISO-8601 timestamp (instead of --hours)")

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = getattr(args, "db_sub", None) or args.db
    feeds_path = getattr(args, "feeds_sub", None) or args.feeds
    app: Optional[SignalBrief] = None
    try:
        app = SignalBrief(db_path=db_path, feeds_path=feeds_path, timeout=args.timeout)
        if args.command == "serve":
            return serve_forever(app)
        if args.command == "add-feed":
            _emit_json(app.add_feed(args.url, name=args.name, category=args.category))
        elif args.command == "list-feeds":
            _emit_json(app.list_feeds())
        elif args.command == "refresh":
            _emit_json(app.refresh())
        elif args.command == "list":
            _emit_json(
                app.list_items(since=args.since, category=args.category, limit=args.limit)
            )
        elif args.command == "search":
            _emit_json(app.search_items(args.query, limit=args.limit))
        elif args.command == "brief":
            sys.stdout.write(
                app.build_brief(hours=args.hours, limit=args.limit, category=args.category)
            )
        elif args.command == "stats":
            _emit_json(app.stats())
        elif args.command == "hot-topics":
            _emit_json(
                app.hot_topics(
                    hours=args.hours,
                    since=args.since,
                    limit=args.limit,
                    min_count=args.min_count,
                    min_sources=args.min_sources,
                )
            )
        elif args.command == "add-topic":
            _emit_json(app.add_topic(args.keyword))
        elif args.command == "remove-topic":
            _emit_json(app.remove_topic(args.keyword))
        elif args.command == "list-topics":
            _emit_json(app.list_topics())
        elif args.command == "track-topic":
            _emit_json(app.track_topic(topic=args.topic, hours=args.hours, since=args.since))
        else:  # pragma: no cover - argparse enforces a valid command
            parser.error(f"unknown command: {args.command}")
            return 2
    except (SignalBriefError, sqlite3.Error, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    finally:
        if app is not None:
            app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
