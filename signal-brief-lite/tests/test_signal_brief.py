"""Tests for signal_brief_lite (standard-library unittest only).

Run from the project root:
    python3 -m unittest discover -s tests -v

No external network is used: every feed is served by a local
ThreadingHTTPServer on 127.0.0.1 with an ephemeral port.
"""

from __future__ import annotations

import email.utils
import gzip
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import signal_brief_lite as sb  # noqa: E402

SCRIPT = ROOT / "signal_brief_lite.py"

# Make sure local test traffic is never sent through an environment proxy.
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

FIXED_NOW = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-24T12:00:00Z"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


# ---------------------------------------------------------------------------
# Feed XML builders + local test server
# ---------------------------------------------------------------------------


def rss_item_xml(item: dict) -> str:
    parts = []
    if "title" in item:
        parts.append(f"<title>{escape(item['title'])}</title>")
    if item.get("link"):
        parts.append(f"<link>{escape(item['link'])}</link>")
    if item.get("guid"):
        parts.append(f"<guid>{escape(item['guid'])}</guid>")
    if item.get("pubDate"):
        parts.append(f"<pubDate>{escape(item['pubDate'])}</pubDate>")
    if "description" in item:
        parts.append(f"<description><![CDATA[{item['description']}]]></description>")
    for category in item.get("categories", []):
        parts.append(f"<category>{escape(category)}</category>")
    return "<item>" + "".join(parts) + "</item>"


def rss_feed(title: str, items: list) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>{escape(title)}</title><link>https://example.com/</link>"
        "<description>test feed</description>"
        + "".join(rss_item_xml(item) for item in items)
        + "</channel></rss>"
    ).encode("utf-8")


def atom_feed(title: str, entries: list) -> bytes:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{escape(title)}</title>",
        "<id>urn:test:feed</id>",
        "<updated>2026-12-24T12:00:00Z</updated>",
    ]
    for entry in entries:
        parts.append("<entry>")
        parts.append(f"<id>{escape(entry['id'])}</id>")
        parts.append(f"<title>{escape(entry['title'])}</title>")
        if entry.get("link"):
            parts.append(
                f'<link rel="alternate" type="text/html" href="{escape(entry["link"])}"/>'
            )
        if entry.get("published"):
            parts.append(f"<published>{escape(entry['published'])}</published>")
        if entry.get("updated"):
            parts.append(f"<updated>{escape(entry['updated'])}</updated>")
        if "summary" in entry:
            parts.append(f'<summary type="html">{escape(entry["summary"])}</summary>')
        if "content" in entry:
            parts.append(f"<content>{escape(entry['content'])}</content>")
        for term in entry.get("categories", []):
            parts.append(f'<category term="{escape(term)}"/>')
        parts.append("</entry>")
    parts.append("</feed>")
    return "".join(parts).encode("utf-8")


def make_route(body, status=200, ctype="application/rss+xml; charset=utf-8",
               headers=None, delay=0.0):
    route = {
        "status": status,
        "ctype": ctype,
        "body": body if isinstance(body, bytes) else body.encode("utf-8"),
        "headers": headers or {},
        "delay": delay,
    }
    return route


def build_routes(reference_now: datetime) -> dict:
    def pub(hours_ago: float) -> str:
        return email.utils.format_datetime(reference_now - timedelta(hours=hours_ago))

    def iso_at(hours_ago: float) -> str:
        return iso(reference_now - timedelta(hours=hours_ago))

    routes = {}

    routes["/tech.xml"] = make_route(
        rss_feed(
            "科技日报",
            [
                {
                    "title": "OpenAI 发布 GPT-5 模型",
                    "link": "https://example.com/gpt5?utm_source=rss&id=1#frag",
                    "guid": "tech-openai-gpt5",
                    "pubDate": pub(2),
                    "description": "<p>OpenAI 发布了 <b>GPT-5</b> 模型 &amp; 新功能。</p>",
                    "categories": ["AI"],
                },
                {
                    "title": "苹果发布新品手机",
                    "link": "https://example.com/apple-phone",
                    "guid": "tech-apple",
                    "pubDate": pub(3),
                    "description": "苹果发布新品手机，搭载新芯片。",
                    "categories": ["科技"],
                },
                {
                    "title": "上周的旧闻：芯片设备出口",
                    "link": "https://example.com/old-chip",
                    "guid": "tech-old",
                    "pubDate": pub(72),
                    "description": "这是一条 72 小时前的旧闻，摘要提到芯片设备出口。",
                    "categories": ["科技"],
                },
                {
                    "title": "国产芯片突破",
                    "link": "https://example.com/cn-chip",
                    "guid": "tech-cn-chip",
                    "pubDate": pub(5),
                    "description": "国产芯片突破，市场份额提升。",
                    "categories": ["科技"],
                },
            ],
        )
    )

    routes["/tech2.xml"] = make_route(
        rss_feed(
            "创投观察",
            [
                {
                    "title": "openai 发布 gpt-5 模型！",
                    "link": "https://vc.example.com/openai-gpt5",
                    "guid": "vc-openai",
                    "pubDate": pub(1.5),
                    "description": "创投观察转载：OpenAI 发布 GPT-5 模型。",
                    "categories": ["AI"],
                },
                {
                    "title": "国产芯片突破（快讯）",
                    "link": "https://vc.example.com/cn-chip",
                    "guid": "vc-cn-chip",
                    "pubDate": pub(4.5),
                    "description": "快讯：国产芯片突破。",
                    "categories": ["科技"],
                },
            ],
        )
    )

    routes["/en1.xml"] = make_route(
        rss_feed(
            "EN One",
            [
                {
                    "title": "OpenAI launches GPT-5 model",
                    "link": "https://en1.example.com/gpt5-launch",
                    "guid": "en1-gpt5",
                    "pubDate": pub(2.5),
                    "description": "English summary: OpenAI launched GPT-5.",
                    "categories": ["World"],
                }
            ],
        )
    )

    routes["/en2.xml"] = make_route(
        rss_feed(
            "EN Two",
            [
                {
                    "title": "OpenAI officially launches GPT-5 model",
                    "link": "https://en2.example.com/gpt5-launch",
                    "guid": "en2-gpt5",
                    "pubDate": pub(2.6),
                    "description": "English summary two: officially launched.",
                    "categories": ["World"],
                },
                {
                    "title": "OpenAI launches GPT-5 pricing",
                    "link": "https://en2.example.com/gpt5-pricing",
                    "guid": "en2-pricing",
                    "pubDate": pub(2.7),
                    "description": "Pricing details for GPT-5.",
                    "categories": ["World"],
                },
            ],
        )
    )

    routes["/repeat.xml"] = make_route(
        rss_feed(
            "历史源",
            [
                {
                    "title": "OpenAI 发布 GPT-5 模型",
                    "link": "https://history.example.com/gpt5-old",
                    "guid": "hist-openai",
                    "pubDate": pub(48),
                    "description": "两天前的同名标题，不应合并到今天的条目。",
                    "categories": ["科技"],
                }
            ],
        )
    )

    routes["/linkdup.xml"] = make_route(
        rss_feed(
            "链接转载源",
            [
                {
                    "title": "GPT-5 发布（转载）",
                    "link": "https://www.example.com/gpt5/?id=1&utm_medium=5",
                    "guid": "linkdup-1",
                    "pubDate": pub(1.2),
                    "description": "通过不同链接参数转载的同一篇文章。",
                    "categories": ["科技"],
                }
            ],
        )
    )

    routes["/manual.xml"] = make_route(
        rss_feed(
            "手动源",
            [
                {
                    "title": "手动源独家条目",
                    "link": "https://manual.example.com/1",
                    "guid": "manual-1",
                    "pubDate": pub(1.2),
                    "description": "手动添加的订阅源条目。",
                    "categories": ["手动"],
                }
            ],
        )
    )

    routes["/atom.xml"] = make_route(
        atom_feed(
            "Atom 示例",
            [
                {
                    "id": "atom-quantum",
                    "title": "量子计算新进展",
                    "link": "https://atom.example.com/quantum",
                    "published": iso_at(4),
                    "summary": "<p>研究人员展示了新的量子<b>纠错</b>方案。</p>",
                    "categories": ["物理"],
                },
                {
                    "id": "atom-mars",
                    "title": "火星探测器传回新照片",
                    "link": "https://atom.example.com/mars",
                    "updated": iso_at(6),
                    "content": "内容摘要：火星探测器传回新照片。",
                },
                {
                    "id": "atom-nodate",
                    "title": "无日期条目：开源工具发布",
                    "link": "https://atom.example.com/nodate",
                    "summary": "没有发布时间的条目，以抓取时间作为有效时间。",
                },
            ],
        ),
        ctype="application/atom+xml; charset=utf-8",
    )

    routes["/bad.xml"] = make_route(
        b"boom", status=500, ctype="text/plain; charset=utf-8"
    )
    routes["/malformed.xml"] = make_route(
        b"<rss><channel><item><title>bad xml", ctype="application/xml"
    )
    routes["/slow.xml"] = make_route(
        rss_feed(
            "慢源",
            [
                {
                    "title": "慢速条目",
                    "link": "https://slow.example.com/1",
                    "guid": "slow-1",
                    "pubDate": pub(2),
                    "description": "很慢的源。",
                }
            ],
        ),
        delay=1.0,
    )
    routes["/big.xml"] = make_route(
        rss_feed(
            "大源",
            [
                {
                    "title": "大响应条目",
                    "link": "https://big.example.com/1",
                    "guid": "big-1",
                    "pubDate": pub(2),
                    "description": "x" * 5000,
                }
            ],
        )
    )
    gzip_body = gzip.compress(
        rss_feed(
            "压缩源",
            [
                {
                    "title": "gzip 压缩 feed 测试",
                    "link": "https://gzip.example.com/1",
                    "guid": "gz-1",
                    "pubDate": pub(2),
                    "description": "gzip 正文",
                    "categories": ["测试"],
                }
            ],
        )
    )
    routes["/gzip.xml"] = make_route(
        gzip_body,
        headers={"Content-Encoding": "gzip", "Content-Type": "application/rss+xml"},
    )
    return routes


class _FeedHandler(BaseHTTPRequestHandler):
    routes: dict = {}

    def do_GET(self):  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        route = self.routes.get(path)
        if route is None:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if route.get("delay"):
            time.sleep(route["delay"])
        body = route["body"]
        try:
            self.send_response(route["status"])
            self.send_header("Content-Type", route["ctype"])
            self.send_header("Content-Length", str(len(body)))
            for key, value in route["headers"].items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *args):
        pass


class LocalFeedServer:
    def __init__(self, reference_now: datetime):
        self.reference_now = reference_now
        handler = type("FeedHandler", (_FeedHandler,), {"routes": build_routes(reference_now)})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def write_feeds_file(path: str, feeds: list) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(feeds, handle, ensure_ascii=False)


def feed(url: str, name=None, category=None) -> dict:
    return {"url": url, "name": name, "category": category}


def store_item(app, title, source, when, summary="", link="", category="未分类"):
    """Insert an item through the real ingest/dedup path with a fixed clock."""
    with app.conn:
        return app._store_entry(
            {
                "title": title,
                "link": link,
                "summary": summary,
                "published_at": iso(when),
            },
            source,
            category,
            FIXED_NOW_ISO,
            "https://example.invalid/feed",
        )


# ---------------------------------------------------------------------------
# Blocking MCP stdio client
# ---------------------------------------------------------------------------


class McpProcess:
    def __init__(self, args, cwd=None, env=None):
        run_env = os.environ.copy()
        for key in ("AGENT_SIGNAL_DB", "AGENT_SIGNAL_FEEDS", "AGENT_SIGNAL_TIMEOUT"):
            run_env.pop(key, None)
        run_env["PYTHONIOENCODING"] = "utf-8"
        run_env.setdefault("NO_PROXY", "127.0.0.1,localhost")
        run_env.setdefault("no_proxy", "127.0.0.1,localhost")
        if env:
            run_env.update(env)
        self.proc = subprocess.Popen(
            [sys.executable, str(SCRIPT)] + list(args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=run_env,
            cwd=str(cwd) if cwd else str(ROOT),
        )
        self._lines: "queue.Queue[str | None]" = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def send(self, payload):
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def send_raw(self, raw: str):
        self.proc.stdin.write(raw + "\n")
        self.proc.stdin.flush()

    def recv(self, timeout=20):
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError("timed out waiting for a JSON-RPC response") from exc
        if line is None:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(
                f"server closed stdout unexpectedly; stderr={stderr!r}"
            )
        return json.loads(line)

    def request(self, request_id, method, params=None):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        response = self.recv()
        if response.get("id") != request_id:
            raise AssertionError(
                f"expected response id {request_id!r}, got {response!r}"
            )
        return response

    def call_tool(self, request_id, name, arguments):
        response = self.request(
            request_id, "tools/call", {"name": name, "arguments": arguments}
        )
        return response["result"]

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def close(self, timeout=20):
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=timeout)
            raise
        self._reader.join(timeout=timeout)
        stderr = self.proc.stderr.read() if self.proc.stderr else ""
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()
        return self.proc.returncode, stderr


# ---------------------------------------------------------------------------
# Pure parsing / normalization tests (no network)
# ---------------------------------------------------------------------------


class FeedParsingTests(unittest.TestCase):
    def test_parse_rss_items_and_cleanup(self):
        xml = rss_feed(
            "RSS 测试源",
            [
                {
                    "title": "RSS 标题 & 实体",
                    "link": " /post/1 ",
                    "guid": "rss-1",
                    "pubDate": "Wed, 24 Dec 2026 18:00:00 +0800",
                    "description": (
                        "<div>正文 <b>加粗</b> &amp; "
                        "<script>alert('x')</script>结尾</div>"
                    ),
                    "categories": ["科技", "AI"],
                },
                {
                    "link": "https://example.com/only-link",
                    "guid": "rss-2",
                    "description": "仅链接条目",
                },
                {
                    "title": "仅标题条目",
                    "description": "没有链接和 guid",
                },
                {
                    "title": "长摘要条目",
                    "guid": "rss-long",
                    "description": "长" * 700,
                },
            ],
        )
        # rss_feed already has a description; add an empty <item> by hand.
        xml = xml.replace(b"</channel>", b"<item></item></channel>")
        parsed = sb.parse_feed(xml, base_url="https://site.example/feed.xml")
        self.assertEqual(parsed["title"], "RSS 测试源")
        items = parsed["items"]
        self.assertEqual(len(items), 4)  # the empty <item> is skipped

        first = items[0]
        self.assertEqual(first["title"], "RSS 标题 & 实体")
        self.assertEqual(first["link"], "https://site.example/post/1")
        self.assertEqual(first["guid"], "rss-1")
        self.assertEqual(first["published_at"], "2026-12-24T10:00:00Z")
        self.assertEqual(first["summary"], "正文 加粗 & 结尾")
        self.assertEqual(first["categories"], ["科技", "AI"])

        second = items[1]
        self.assertEqual(second["title"], "")
        self.assertEqual(second["link"], "https://example.com/only-link")
        self.assertEqual(second["guid"], "rss-2")
        self.assertIsNone(second["published_at"])
        self.assertEqual(second["summary"], "仅链接条目")

        third = items[2]
        self.assertEqual(third["title"], "仅标题条目")
        self.assertEqual(third["link"], "")
        self.assertIsNone(third["guid"])

        fourth = items[3]
        self.assertEqual(len(fourth["summary"]), sb.SUMMARY_MAX_CHARS)
        self.assertTrue(fourth["summary"].endswith("…"))

    def test_parse_atom_fields_and_link_selection(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            "<title>Atom 测试源</title>"
            "<entry>"
            '<id>urn:atom:1</id><title>Atom 标题</title>'
            '<link rel="self" href="https://atom.example/self/1"/>'
            '<link rel="alternate" href="https://atom.example/post/1"/>'
            "<published>2026-12-24T08:00:00+08:00</published>"
            '<summary type="html">&lt;p&gt;摘要 &lt;b&gt;加粗&lt;/b&gt; 结束&lt;/p&gt;</summary>'
            '<category term="科技"/><category label="AI"/>'
            "</entry>"
            "<entry>"
            "<id>urn:atom:2</id><title>第二篇</title>"
            '<link href="/relative/post/2"/>'
            "<updated>2026-12-23T12:00:00Z</updated>"
            "<content>内容 &lt;b&gt;摘要&lt;/b&gt;</content>"
            "</entry>"
            "<entry><id>urn:atom:3</id><title>无链接条目</title></entry>"
            "</feed>"
        ).encode("utf-8")
        parsed = sb.parse_feed(xml, base_url="https://atom.example/feed.xml")
        self.assertEqual(parsed["title"], "Atom 测试源")
        items = parsed["items"]
        self.assertEqual(len(items), 3)

        first = items[0]
        self.assertEqual(first["title"], "Atom 标题")
        self.assertEqual(first["link"], "https://atom.example/post/1")
        self.assertEqual(first["guid"], "urn:atom:1")
        self.assertEqual(first["published_at"], "2026-12-24T00:00:00Z")
        self.assertEqual(first["summary"], "摘要 加粗 结束")
        self.assertEqual(first["categories"], ["科技", "AI"])

        second = items[1]
        self.assertEqual(second["link"], "https://atom.example/relative/post/2")
        self.assertEqual(second["published_at"], "2026-12-23T12:00:00Z")
        self.assertEqual(second["summary"], "内容 摘要")

        third = items[2]
        self.assertEqual(third["link"], "")
        self.assertIsNone(third["published_at"])
        self.assertEqual(third["summary"], "")

    def test_parse_errors_and_date_formats(self):
        with self.assertRaises(sb.SignalBriefError):
            sb.parse_feed(b"<rss><channel><item>")
        with self.assertRaises(sb.SignalBriefError):
            sb.parse_feed(b"<html><body>not a feed</body></html>")
        with self.assertRaises(sb.SignalBriefError):
            sb.parse_feed(b"<rss></rss>")  # missing <channel>

        self.assertEqual(
            sb.parse_date("Wed, 24 Dec 2026 18:00:00 +0800"),
            "2026-12-24T10:00:00Z",
        )
        self.assertEqual(sb.parse_date("2026-12-24T10:00:00Z"), "2026-12-24T10:00:00Z")
        self.assertEqual(sb.parse_date("2026-12-24T10:00:00"), "2026-12-24T10:00:00Z")
        self.assertEqual(sb.parse_date("2026-12-24"), "2026-12-24T00:00:00Z")
        self.assertIsNone(sb.parse_date("not a date"))
        self.assertIsNone(sb.parse_date(""))
        self.assertIsNone(sb.parse_date(None))


class NormalizationTests(unittest.TestCase):
    def test_normalize_link(self):
        self.assertEqual(
            sb.normalize_link(
                "HTTPS://WWW.Example.com:443/Path/?utm_source=x&b=2&a=1#frag"
            ),
            "https://example.com/Path?a=1&b=2",
        )
        self.assertEqual(
            sb.normalize_link("http://example.com:80/"), "http://example.com"
        )
        self.assertEqual(
            sb.normalize_link("https://example.com/"), "https://example.com"
        )
        self.assertEqual(
            sb.normalize_link("https://www.example.com/gpt5/?id=1&utm_medium=5"),
            "https://example.com/gpt5?id=1",
        )
        self.assertEqual(
            sb.normalize_link("https://example.com/x?fbclid=1&id=2&gclid=3"),
            "https://example.com/x?id=2",
        )
        self.assertEqual(sb.normalize_link(""), "")
        # Path case is significant, tracking-only links keep their path.
        self.assertNotEqual(
            sb.normalize_link("https://example.com/a"),
            sb.normalize_link("https://example.com/A"),
        )
        self.assertEqual(
            sb.normalize_link("https://example.com/post/"),
            sb.normalize_link("https://example.com/post"),
        )

    def test_normalize_title_tokens_and_jaccard(self):
        normalized = sb.normalize_title("OpenAI 发布 GPT-5 模型！")
        self.assertEqual(normalized, "openai发布gpt5模型")
        self.assertEqual(
            sb.normalize_title("  ｏｐｅｎａｉ发布 gpt-5 模型 "), normalized
        )
        self.assertEqual(
            sb.normalize_title("openai 发布 gpt-5 模型！"), normalized
        )
        self.assertEqual(sb.title_hash("OpenAI 发布 GPT-5 模型！"), sb.title_hash("openai发布gpt5模型"))
        self.assertEqual(sb.title_hash(""), "")

        self.assertTrue(
            sb.is_near_duplicate(
                "OpenAI launches GPT-5 model",
                "OpenAI officially launches GPT-5 model",
            )
        )  # 5/6 = 0.833
        self.assertFalse(
            sb.is_near_duplicate(
                "OpenAI launches GPT-5 model", "OpenAI launches GPT-5 pricing"
            )
        )  # 4/6 = 0.667 < 0.70
        self.assertTrue(
            sb.is_near_duplicate("国产芯片突破", "国产芯片突破（快讯）")
        )  # 5/6 = 0.833
        self.assertFalse(
            sb.is_near_duplicate("苹果发布新品手机", "苹果发布新品平板")
        )  # 5/9 = 0.556
        self.assertFalse(sb.is_near_duplicate("AI", "AI 发展"))  # < 3 tokens
        self.assertEqual(sb.jaccard(set(), {"a"}), 0.0)
        self.assertEqual(sb.jaccard({"a", "b"}, {"a", "b"}), 1.0)
        self.assertEqual(sb.jaccard({"a", "b"}, {"b", "c"}), 1 / 3)

    def test_parse_since_and_normalize_iso(self):
        now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(sb.parse_since("24h", now), "2026-12-23T12:00:00Z")
        self.assertEqual(sb.parse_since("7d", now), "2026-12-17T12:00:00Z")
        self.assertEqual(sb.parse_since("2w", now), "2026-12-10T12:00:00Z")
        self.assertEqual(
            sb.parse_since("2026-12-24T09:00:00+08:00", now),
            "2026-12-24T01:00:00Z",
        )
        self.assertEqual(sb.parse_since("2026-12-24", now), "2026-12-24T00:00:00Z")
        self.assertEqual(sb.parse_since("2026-12-24T01:00:00Z", now), "2026-12-24T01:00:00Z")
        self.assertIsNone(sb.parse_since(None, now))
        self.assertIsNone(sb.parse_since("   ", now))
        for bad in (42, "0h", "bad", "1m", "24", "2026-13-40"):
            with self.subTest(bad=bad):
                with self.assertRaises(sb.SignalBriefError):
                    sb.parse_since(bad, now)

    def test_clean_text_and_truncate(self):
        self.assertEqual(
            sb.clean_text("<p>Hello&nbsp;<b>World</b></p><p>Next</p>"),
            "Hello World Next",
        )
        self.assertEqual(sb.clean_text("  a \n\t b  "), "a b")
        self.assertEqual(sb.clean_text(None), "")
        self.assertEqual(sb.truncate_text("abcdef", 4), "abc…")
        self.assertEqual(sb.truncate_text("abc", 4), "abc")
        self.assertEqual(sb.truncate_text("abc", 1), "a")


class FeedsConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _write(self, name, content):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return path

    def test_load_feeds_json_forms_and_errors(self):
        path = self._write(
            "feeds-list.json",
            json.dumps(
                [
                    "https://example.com/a.xml",
                    {"url": "https://example.com/b.xml", "name": "B 源", "category": "科技"},
                    {"url": "https://example.com/c.xml", "title": "C 源"},
                ],
                ensure_ascii=False,
            ),
        )
        feeds = sb.load_feeds_config(path)
        self.assertEqual(
            feeds,
            [
                {"url": "https://example.com/a.xml", "name": None, "category": None},
                {"url": "https://example.com/b.xml", "name": "B 源", "category": "科技"},
                {"url": "https://example.com/c.xml", "name": "C 源", "category": None},
            ],
        )

        obj_path = self._write(
            "feeds-obj.json",
            json.dumps({"feeds": [{"url": "https://example.com/d.xml"}]}),
        )
        self.assertEqual(
            sb.load_feeds_config(obj_path),
            [{"url": "https://example.com/d.xml", "name": None, "category": None}],
        )

        empty_path = self._write("empty.json", "  \n")
        self.assertEqual(sb.load_feeds_config(empty_path), [])

        bad_contents = [
            "{bad json",
            json.dumps({"nofeeds": []}),
            json.dumps([{"name": "missing url"}]),
            json.dumps([{"url": "file:///etc/passwd"}]),
            json.dumps([{"url": "ftp://example.com/feed.xml"}]),
            json.dumps([{"url": "not a url"}]),
            json.dumps([{"url": "http://exa mple.com/feed.xml"}]),
            json.dumps(["http://"]),
            json.dumps([123]),
        ]
        for index, content in enumerate(bad_contents):
            with self.subTest(index=index, content=content):
                path = self._write(f"bad-{index}.json", content)
                with self.assertRaises(sb.SignalBriefError):
                    sb.load_feeds_config(path)

        with self.assertRaises(sb.SignalBriefError):
            sb.load_feeds_config(os.path.join(self.dir, "missing.json"))

    def test_load_opml(self):
        opml = """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>订阅</title></head>
  <body>
    <outline text="科技" title="科技">
      <outline type="rss" text="科技日报" title="科技日报" xmlUrl="https://example.com/tech.xml"/>
      <outline type="rss" text="创投观察" xmlUrl="https://example.com/vc.xml"/>
    </outline>
    <outline type="rss" text="Atom 示例" xmlUrl="https://example.com/atom.xml" category="科学"/>
  </body>
</opml>"""
        path = self._write("feeds.opml", opml)
        feeds = sb.load_feeds_config(path)
        self.assertEqual(
            feeds,
            [
                {"url": "https://example.com/tech.xml", "name": "科技日报", "category": "科技"},
                {"url": "https://example.com/vc.xml", "name": "创投观察", "category": "科技"},
                {"url": "https://example.com/atom.xml", "name": "Atom 示例", "category": "科学"},
            ],
        )

        bad_xml = self._write("bad.opml", "<opml><body><outline>")
        with self.assertRaises(sb.SignalBriefError):
            sb.load_feeds_config(bad_xml)

        bad_url = self._write(
            "bad-url.opml",
            '<opml><body><outline type="rss" text="x" xmlUrl="file:///x"/></body></opml>',
        )
        with self.assertRaises(sb.SignalBriefError):
            sb.load_feeds_config(bad_url)

    def test_sync_config_update_and_missing_explicit_file(self):
        feeds_path = os.path.join(self.dir, "feeds.json")
        db_path = os.path.join(self.dir, "sync.sqlite3")
        write_feeds_file(
            feeds_path,
            [{"url": "https://example.com/a.xml", "name": "旧名", "category": "旧类"}],
        )
        app = sb.SignalBrief(
            db_path, feeds_path, now_fn=lambda: FIXED_NOW
        )
        self.addCleanup(app.close)
        listed = app.list_feeds()
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["feeds"][0]["name"], "旧名")
        self.assertEqual(listed["feeds"][0]["category"], "旧类")

        write_feeds_file(
            feeds_path,
            [
                {"url": "https://example.com/a.xml", "name": "新名", "category": "新类"},
                {"url": "https://example.com/b.xml", "name": "B 源", "category": "科技"},
            ],
        )
        app.sync_feeds_from_config()
        listed = app.list_feeds()
        self.assertEqual(listed["count"], 2)
        by_url = {entry["url"]: entry for entry in listed["feeds"]}
        self.assertEqual(by_url["https://example.com/a.xml"]["name"], "新名")
        self.assertEqual(by_url["https://example.com/a.xml"]["category"], "新类")
        self.assertEqual(by_url["https://example.com/b.xml"]["name"], "B 源")

        # Explicitly missing feeds file -> clear error.
        with self.assertRaises(sb.SignalBriefError):
            sb.SignalBrief(db_path, os.path.join(self.dir, "nope.json"))

        # Existing but empty feeds file -> fine, no feeds.
        empty_db = os.path.join(self.dir, "empty.sqlite3")
        empty_feeds = os.path.join(self.dir, "empty.json")
        write_feeds_file(empty_feeds, [])
        empty_app = sb.SignalBrief(empty_db, empty_feeds)
        self.addCleanup(empty_app.close)
        self.assertEqual(empty_app.list_feeds()["count"], 0)


# ---------------------------------------------------------------------------
# In-process store / refresh / dedup / brief tests against the local server
# ---------------------------------------------------------------------------


class InProcessServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalFeedServer(FIXED_NOW).start()
        cls.base = cls.server.base_url

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "signals.sqlite3")
        self.feeds_file = os.path.join(self.dir, "feeds.json")

    def url(self, path: str) -> str:
        return self.base + path

    def write_feeds(self, specs: list) -> None:
        write_feeds_file(
            self.feeds_file,
            [feed(self.url(path), name, category) for path, name, category in specs],
        )

    def make_app(self, db_path=None, feeds_path=None, timeout=None):
        app = sb.SignalBrief(
            db_path or self.db_path,
            feeds_path or self.feeds_file,
            timeout=timeout,
            now_fn=lambda: FIXED_NOW,
        )
        self.addCleanup(app.close)
        return app


class RefreshAndDedupTests(InProcessServerCase):
    def test_refresh_rss_atom_storage_and_listing(self):
        self.write_feeds(
            [("/tech.xml", "科技日报", "科技"), ("/atom.xml", "Atom 示例", "科学")]
        )
        app = self.make_app()
        result = app.refresh()
        self.assertFalse(result["errors"])
        self.assertEqual(result["feeds_total"], 2)
        self.assertEqual(result["feeds_ok"], 2)
        self.assertEqual(result["feeds_failed"], 0)
        self.assertEqual(result["fetched"], 7)
        self.assertEqual(result["new_items"], 7)
        self.assertEqual(result["merged_items"], 0)
        self.assertEqual(result["started_at"], FIXED_NOW_ISO)
        self.assertEqual(result["finished_at"], FIXED_NOW_ISO)
        self.assertEqual([r["ok"] for r in result["results"]], [True, True])
        self.assertEqual([r["fetched"] for r in result["results"]], [4, 3])

        data = app.list_items(limit=100)
        self.assertEqual(data["count"], 7)
        self.assertEqual(data["total"], 7)
        self.assertIsNone(data["since"])
        titles = [item["title"] for item in data["items"]]
        self.assertEqual(
            titles,
            [
                "无日期条目：开源工具发布",
                "OpenAI 发布 GPT-5 模型",
                "苹果发布新品手机",
                "量子计算新进展",
                "国产芯片突破",
                "火星探测器传回新照片",
                "上周的旧闻：芯片设备出口",
            ],
        )
        required_keys = {
            "id", "guid", "link", "title", "source", "sources", "summary",
            "category", "published_at", "effective_at", "fetched_at", "dedup_key",
        }
        for item in data["items"]:
            self.assertTrue(required_keys.issubset(item.keys()), item.keys())
            self.assertEqual(item["fetched_at"], FIXED_NOW_ISO)
            self.assertTrue(item["dedup_key"])

        by_title = {item["title"]: item for item in data["items"]}
        openai = by_title["OpenAI 发布 GPT-5 模型"]
        self.assertEqual(openai["guid"], "tech-openai-gpt5")
        self.assertEqual(
            openai["link"], "https://example.com/gpt5?utm_source=rss&id=1#frag"
        )
        self.assertEqual(openai["source"], "科技日报")
        self.assertEqual(openai["sources"], ["科技日报"])
        self.assertEqual(openai["category"], "科技")  # feed category wins over item "AI"
        self.assertEqual(openai["summary"], "OpenAI 发布了 GPT-5 模型 & 新功能。")
        self.assertEqual(openai["published_at"], "2026-12-24T10:00:00Z")
        self.assertEqual(openai["effective_at"], "2026-12-24T10:00:00Z")
        self.assertEqual(openai["dedup_key"], "title:2026-12-24:" + sb.title_hash("OpenAI 发布 GPT-5 模型"))
        self.assertEqual(by_title["苹果发布新品手机"]["published_at"], "2026-12-24T09:00:00Z")
        self.assertEqual(by_title["上周的旧闻：芯片设备出口"]["published_at"], "2026-12-21T12:00:00Z")

        quantum = by_title["量子计算新进展"]
        self.assertEqual(quantum["source"], "Atom 示例")
        self.assertEqual(quantum["category"], "科学")
        self.assertEqual(quantum["summary"], "研究人员展示了新的量子纠错方案。")
        self.assertEqual(quantum["published_at"], "2026-12-24T08:00:00Z")
        self.assertEqual(quantum["guid"], "atom-quantum")
        mars = by_title["火星探测器传回新照片"]
        self.assertEqual(mars["published_at"], "2026-12-24T06:00:00Z")
        self.assertEqual(mars["summary"], "内容摘要：火星探测器传回新照片。")
        nodate = by_title["无日期条目：开源工具发布"]
        self.assertIsNone(nodate["published_at"])
        self.assertEqual(nodate["effective_at"], FIXED_NOW_ISO)
        self.assertEqual(nodate["fetched_at"], FIXED_NOW_ISO)
        self.assertEqual(nodate["category"], "科学")

        tech = app.list_items(category="科技", limit=100)
        self.assertEqual((tech["count"], tech["total"]), (4, 4))
        self.assertTrue(all(item["category"] == "科技" for item in tech["items"]))
        science = app.list_items(category="科学", limit=100)
        self.assertEqual((science["count"], science["total"]), (3, 3))
        self.assertEqual(app.list_items(category="不存在")["count"], 0)

        since6 = app.list_items(since="6h", limit=100)
        self.assertEqual((since6["count"], since6["total"]), (6, 6))
        self.assertNotIn(
            "上周的旧闻：芯片设备出口", [item["title"] for item in since6["items"]]
        )
        since1 = app.list_items(since="1h", limit=100)
        self.assertEqual(since1["count"], 1)
        self.assertEqual(since1["items"][0]["title"], "无日期条目：开源工具发布")
        since_iso = app.list_items(since="2026-12-24T09:00:00Z", limit=100)
        self.assertEqual(since_iso["count"], 3)
        self.assertEqual(
            [item["title"] for item in since_iso["items"]],
            ["无日期条目：开源工具发布", "OpenAI 发布 GPT-5 模型", "苹果发布新品手机"],
        )
        self.assertEqual(
            app.list_items(since="2026-12-24T09:00:00+08:00")["since"],
            "2026-12-24T01:00:00Z",
        )

        limited = app.list_items(limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 7)
        for bad_kwargs in ({"limit": 0}, {"limit": 501}, {"since": "bad"}, {"category": 123}):
            with self.subTest(kwargs=bad_kwargs):
                with self.assertRaises(sb.SignalBriefError):
                    app.list_items(**bad_kwargs)

        stats = app.stats()
        self.assertEqual(stats["feeds"], 2)
        self.assertEqual(stats["items"], 7)
        self.assertEqual(stats["categories"], {"科技": 4, "科学": 3})
        self.assertEqual(stats["sources"], {"科技日报": 4, "Atom 示例": 3})
        self.assertEqual(stats["last_item_at"], FIXED_NOW_ISO)
        self.assertEqual(stats["last_refresh_at"], FIXED_NOW_ISO)
        self.assertEqual(stats["feeds_with_errors"], 0)
        self.assertEqual(stats["errors"], [])

        feeds = app.list_feeds()
        self.assertEqual(feeds["count"], 2)
        self.assertEqual([f["name"] for f in feeds["feeds"]], ["科技日报", "Atom 示例"])
        self.assertEqual([f["last_item_count"] for f in feeds["feeds"]], [4, 3])
        self.assertTrue(all(f["last_error"] is None for f in feeds["feeds"]))
        self.assertTrue(all(f["last_fetched_at"] == FIXED_NOW_ISO for f in feeds["feeds"]))

    def test_refresh_single_feed_failure_and_idempotent(self):
        self.write_feeds(
            [
                ("/bad.xml", "坏源", "科技"),
                ("/malformed.xml", "坏格式", "科技"),
                ("/tech.xml", "科技日报", "科技"),
            ]
        )
        app = self.make_app()
        result = app.refresh()
        self.assertEqual(result["feeds_total"], 3)
        self.assertEqual(result["feeds_ok"], 1)
        self.assertEqual(result["feeds_failed"], 2)
        self.assertEqual(result["fetched"], 4)
        self.assertEqual(result["new_items"], 4)
        self.assertEqual(result["merged_items"], 0)
        errors = {entry["url"]: entry["error"] for entry in result["errors"]}
        self.assertEqual(set(errors), {self.url("/bad.xml"), self.url("/malformed.xml")})
        self.assertIn("HTTP 500", errors[self.url("/bad.xml")])
        self.assertIn("invalid feed XML", errors[self.url("/malformed.xml")])
        by_url = {entry["url"]: entry for entry in result["results"]}
        self.assertFalse(by_url[self.url("/bad.xml")]["ok"])
        self.assertEqual(by_url[self.url("/bad.xml")]["fetched"], 0)
        self.assertTrue(by_url[self.url("/tech.xml")]["ok"])
        self.assertEqual(by_url[self.url("/tech.xml")]["new"], 4)

        listed = app.list_feeds()
        feeds_by_url = {entry["url"]: entry for entry in listed["feeds"]}
        self.assertIn("HTTP 500", feeds_by_url[self.url("/bad.xml")]["last_error"])
        self.assertIn("invalid feed XML", feeds_by_url[self.url("/malformed.xml")]["last_error"])
        self.assertIsNone(feeds_by_url[self.url("/tech.xml")]["last_error"])
        self.assertEqual(feeds_by_url[self.url("/tech.xml")]["last_item_count"], 4)
        self.assertEqual(feeds_by_url[self.url("/bad.xml")]["last_item_count"], 0)
        self.assertEqual(feeds_by_url[self.url("/bad.xml")]["last_fetched_at"], FIXED_NOW_ISO)

        stats = app.stats()
        self.assertEqual(stats["feeds"], 3)
        self.assertEqual(stats["items"], 4)
        self.assertEqual(stats["feeds_with_errors"], 2)
        self.assertEqual(len(stats["errors"]), 2)
        self.assertEqual(
            {entry["url"] for entry in stats["errors"]},
            {self.url("/bad.xml"), self.url("/malformed.xml")},
        )
        self.assertEqual(stats["last_refresh_at"], FIXED_NOW_ISO)

        # Refreshing again does not duplicate items; they are merged instead.
        again = app.refresh()
        self.assertEqual(again["feeds_total"], 3)
        self.assertEqual(again["feeds_ok"], 1)
        self.assertEqual(again["feeds_failed"], 2)
        self.assertEqual(again["fetched"], 4)
        self.assertEqual(again["new_items"], 0)
        self.assertEqual(again["merged_items"], 4)
        self.assertEqual(app.list_items(limit=100)["total"], 4)
        self.assertEqual(app.stats()["items"], 4)

    def test_cross_source_title_and_jaccard_dedup(self):
        self.write_feeds(
            [
                ("/tech.xml", "科技日报", "科技"),
                ("/tech2.xml", "创投观察", "科技"),
                ("/en1.xml", "EN One", "World"),
                ("/en2.xml", "EN Two", "World"),
            ]
        )
        app = self.make_app()
        result = app.refresh()
        self.assertFalse(result["errors"])
        # tech 4 + tech2 2 + en1 1 + en2 2 = 9 fetched; 3 cross-source merges.
        self.assertEqual(result["fetched"], 9)
        self.assertEqual(result["new_items"], 6)
        self.assertEqual(result["merged_items"], 3)

        data = app.list_items(limit=100)
        self.assertEqual(data["total"], 6)
        titles = {item["title"] for item in data["items"]}
        self.assertEqual(
            titles,
            {
                "OpenAI 发布 GPT-5 模型",
                "苹果发布新品手机",
                "上周的旧闻：芯片设备出口",
                "国产芯片突破",
                "OpenAI launches GPT-5 model",
                "OpenAI launches GPT-5 pricing",
            },
        )
        self.assertFalse(any("正式" in title or "快讯" in title for title in titles))
        by_title = {item["title"]: item for item in data["items"]}

        openai = by_title["OpenAI 发布 GPT-5 模型"]
        self.assertEqual(openai["source"], "科技日报")
        self.assertEqual(openai["sources"], ["科技日报", "创投观察"])
        self.assertEqual(openai["summary"], "OpenAI 发布了 GPT-5 模型 & 新功能。")
        self.assertEqual(openai["category"], "科技")

        chip = by_title["国产芯片突破"]
        self.assertEqual(chip["source"], "科技日报")
        self.assertEqual(chip["sources"], ["科技日报", "创投观察"])
        self.assertEqual(chip["summary"], "国产芯片突破，市场份额提升。")

        en_model = by_title["OpenAI launches GPT-5 model"]
        self.assertEqual(en_model["source"], "EN One")
        self.assertEqual(en_model["sources"], ["EN One", "EN Two"])
        self.assertEqual(en_model["summary"], "English summary: OpenAI launched GPT-5.")
        self.assertEqual(en_model["category"], "World")

        pricing = by_title["OpenAI launches GPT-5 pricing"]
        self.assertEqual(pricing["source"], "EN Two")
        self.assertEqual(pricing["sources"], ["EN Two"])

        categories = app.stats()["categories"]
        self.assertEqual(categories, {"科技": 4, "World": 2})
        self.assertEqual(app.stats()["sources"], {"科技日报": 4, "EN One": 1, "EN Two": 1})

    def test_link_dedup_and_cross_day_title_rule(self):
        self.write_feeds(
            [("/tech.xml", "科技日报", "科技"), ("/linkdup.xml", "链接转载源", "科技")]
        )
        app = self.make_app()
        result = app.refresh()
        self.assertEqual(result["fetched"], 5)
        self.assertEqual(result["new_items"], 4)
        self.assertEqual(result["merged_items"], 1)
        items = app.list_items(limit=100)["items"]
        self.assertEqual(len(items), 4)
        by_title = {item["title"]: item for item in items}
        self.assertNotIn("GPT-5 发布（转载）", by_title)
        openai = by_title["OpenAI 发布 GPT-5 模型"]
        self.assertEqual(openai["sources"], ["科技日报", "链接转载源"])
        self.assertEqual(
            openai["link"], "https://example.com/gpt5?utm_source=rss&id=1#frag"
        )
        self.assertEqual(openai["summary"], "OpenAI 发布了 GPT-5 模型 & 新功能。")

        # Same normalized title on a different UTC day must NOT be merged.
        db2 = os.path.join(self.dir, "repeat.sqlite3")
        feeds2 = os.path.join(self.dir, "repeat-feeds.json")
        write_feeds_file(
            feeds2,
            [
                feed(self.url("/tech.xml"), "科技日报", "科技"),
                feed(self.url("/repeat.xml"), "历史源", "科技"),
            ],
        )
        app2 = self.make_app(db_path=db2, feeds_path=feeds2)
        result2 = app2.refresh()
        self.assertEqual(result2["fetched"], 5)
        self.assertEqual(result2["new_items"], 5)
        self.assertEqual(result2["merged_items"], 0)
        items2 = app2.list_items(limit=100)["items"]
        self.assertEqual(len(items2), 5)
        openai_titles = [item for item in items2 if item["title"] == "OpenAI 发布 GPT-5 模型"]
        self.assertEqual(len(openai_titles), 2)
        self.assertEqual(
            {item["published_at"] for item in openai_titles},
            {"2026-12-24T10:00:00Z", "2026-12-22T12:00:00Z"},
        )
        self.assertEqual(
            {tuple(item["sources"]) for item in openai_titles},
            {("科技日报",), ("历史源",)},
        )

    def test_add_feed_upsert_validation_opml_and_resync(self):
        write_feeds_file(self.feeds_file, [])
        app = self.make_app()
        first = app.add_feed(self.url("/linkdup.xml"), name="手动源", category="手动")
        self.assertTrue(first["created"])
        self.assertFalse(first["updated"])
        self.assertEqual(first["feed"]["name"], "手动源")
        self.assertEqual(first["feed"]["category"], "手动")
        self.assertEqual(app.list_feeds()["count"], 1)

        second = app.add_feed(self.url("/linkdup.xml"))
        self.assertFalse(second["created"])
        self.assertFalse(second["updated"])
        self.assertEqual(second["feed"]["name"], "手动源")

        third = app.add_feed(self.url("/linkdup.xml"), name="改名源", category="新分类")
        self.assertFalse(third["created"])
        self.assertTrue(third["updated"])
        self.assertEqual(third["feed"]["name"], "改名源")
        self.assertEqual(third["feed"]["category"], "新分类")
        self.assertEqual(app.list_feeds()["count"], 1)

        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.com/feed.xml",
            "not a url",
            "http://",
            "http://exa mple.com/rss",
            "",
            None,
        ):
            with self.subTest(url=bad_url):
                with self.assertRaises(sb.SignalBriefError):
                    app.add_feed(bad_url)
        with self.assertRaises(sb.SignalBriefError):
            app.add_feed(self.url("/linkdup.xml"), name=123)

        refresh = app.refresh()
        self.assertEqual(refresh["feeds_total"], 1)
        self.assertEqual(refresh["new_items"], 1)
        items = app.list_items(limit=10)["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "GPT-5 发布（转载）")
        self.assertEqual(items[0]["source"], "改名源")
        self.assertEqual(items[0]["category"], "新分类")
        self.assertEqual(items[0]["published_at"], "2026-12-24T10:48:00Z")

        # Rewriting feeds.json and refreshing updates name/category in place.
        write_feeds_file(
            self.feeds_file,
            [{"url": self.url("/linkdup.xml"), "name": "文件源", "category": "文件类"}],
        )
        refresh2 = app.refresh()
        self.assertEqual(refresh2["fetched"], 1)
        self.assertEqual(refresh2["new_items"], 0)
        self.assertEqual(refresh2["merged_items"], 1)
        feed_row = app.list_feeds()["feeds"][0]
        self.assertEqual(feed_row["name"], "文件源")
        self.assertEqual(feed_row["category"], "文件类")

        # OPML file (nested group -> category) works as a feed source.
        opml_path = os.path.join(self.dir, "feeds.opml")
        with open(opml_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(
                '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body>'
                '<outline text="科技"><outline type="rss" text="科技日报" '
                f'xmlUrl="{self.url("/tech.xml")}"/></outline>'
                f'<outline type="rss" text="Atom 示例" xmlUrl="{self.url("/atom.xml")}" category="科学"/>'
                "</body></opml>"
            )
        opml_app = self.make_app(
            db_path=os.path.join(self.dir, "opml.sqlite3"), feeds_path=opml_path
        )
        opml_feeds = opml_app.list_feeds()["feeds"]
        self.assertEqual(
            [(f["url"], f["name"], f["category"]) for f in opml_feeds],
            [
                (self.url("/tech.xml"), "科技日报", "科技"),
                (self.url("/atom.xml"), "Atom 示例", "科学"),
            ],
        )

    def test_timeout_size_cap_and_gzip(self):
        # Timeout: slow source fails quickly with a clear error.
        self.write_feeds([("/slow.xml", "慢源", "科技")])
        app = self.make_app(timeout=0.25)
        started = time.monotonic()
        result = app.refresh()
        elapsed = time.monotonic() - started
        self.assertEqual(result["feeds_total"], 1)
        self.assertEqual(result["feeds_ok"], 0)
        self.assertEqual(result["feeds_failed"], 1)
        self.assertEqual(result["new_items"], 0)
        self.assertLess(elapsed, 2.0)
        error = result["errors"][0]["error"].lower()
        self.assertTrue("timed out" in error or "timeout" in error, error)
        self.assertEqual(app.list_items()["total"], 0)
        self.assertIsNotNone(app.list_feeds()["feeds"][0]["last_error"])

        # Response size cap (patched small so the fixture stays tiny).
        feeds_big = os.path.join(self.dir, "feeds-big.json")
        write_feeds_file(feeds_big, [feed(self.url("/big.xml"), "大源", "科技")])
        big_app = self.make_app(
            db_path=os.path.join(self.dir, "big.sqlite3"), feeds_path=feeds_big
        )
        with mock.patch.object(sb, "MAX_FEED_BYTES", 300):
            big_result = big_app.refresh()
        self.assertEqual(big_result["feeds_failed"], 1)
        self.assertEqual(big_result["new_items"], 0)
        self.assertIn("too large", big_result["errors"][0]["error"].lower())
        self.assertEqual(big_app.list_items()["total"], 0)

        # gzip-compressed HTTP response is transparently decompressed.
        feeds_gzip = os.path.join(self.dir, "feeds-gzip.json")
        write_feeds_file(
            feeds_gzip, [feed(self.url("/gzip.xml"), "压缩源", "测试")]
        )
        gzip_app = self.make_app(
            db_path=os.path.join(self.dir, "gzip.sqlite3"), feeds_path=feeds_gzip
        )
        gzip_result = gzip_app.refresh()
        self.assertEqual(gzip_result["feeds_ok"], 1)
        self.assertEqual(gzip_result["new_items"], 1)
        item = gzip_app.list_items()["items"][0]
        self.assertEqual(item["title"], "gzip 压缩 feed 测试")
        self.assertEqual(item["summary"], "gzip 正文")
        self.assertEqual(item["source"], "压缩源")
        self.assertEqual(item["category"], "测试")
        self.assertEqual(item["published_at"], "2026-12-24T10:00:00Z")


class BriefAndSearchTests(InProcessServerCase):
    def setUp(self):
        super().setUp()
        self.write_feeds(
            [("/tech.xml", "科技日报", "科技"), ("/atom.xml", "Atom 示例", "科学")]
        )
        self.app = self.make_app()
        result = self.app.refresh()
        self.assertEqual(result["feeds_failed"], 0)
        self.assertEqual(result["new_items"], 7)

    def test_markdown_brief_windows_limits_and_categories(self):
        brief = self.app.build_brief()
        self.assertTrue(brief.startswith("# 信息早报 · 2026-12-24（最近 24 小时）\n\n"))
        self.assertIn("窗口内共 6 条（跨源去重后），展示最近 6 条。", brief)
        self.assertIn("## 科技", brief)
        self.assertIn("## 科学", brief)
        for title in (
            "OpenAI 发布 GPT-5 模型",
            "苹果发布新品手机",
            "国产芯片突破",
            "量子计算新进展",
            "火星探测器传回新照片",
            "无日期条目：开源工具发布",
        ):
            self.assertIn(f"- **{title}**", brief)
        self.assertNotIn("上周的旧闻", brief)
        self.assertEqual(brief.count("- **"), 6)
        self.assertIn("来源：科技日报 · 2026-12-24 10:00 UTC", brief)
        self.assertIn("来源：Atom 示例 · 2026-12-24 08:00 UTC", brief)
        self.assertIn("摘要：OpenAI 发布了 GPT-5 模型 & 新功能。", brief)
        self.assertIn("摘要：研究人员展示了新的量子纠错方案。", brief)
        self.assertIn("链接：https://example.com/gpt5?utm_source=rss&id=1#frag", brief)
        self.assertIn("链接：https://atom.example.com/quantum", brief)
        # "科学" sorts before "科技" by Unicode code point.
        self.assertLess(brief.index("## 科学"), brief.index("## 科技"))
        self.assertTrue(brief.endswith("\n"))

        science = self.app.build_brief(hours=24, limit=10, category="科学")
        self.assertIn("最近 24 小时 · 分类：科学", science)
        self.assertIn("窗口内共 3 条", science)
        self.assertIn("## 科学", science)
        self.assertNotIn("## 科技", science)
        for title in ("量子计算新进展", "火星探测器传回新照片", "无日期条目：开源工具发布"):
            self.assertIn(f"- **{title}**", science)
        self.assertNotIn("OpenAI 发布 GPT-5 模型", science)
        self.assertEqual(science.count("- **"), 3)

        limited = self.app.build_brief(limit=2)
        self.assertIn("窗口内共 6 条", limited)
        self.assertIn("展示最近 2 条", limited)
        self.assertEqual(limited.count("- **"), 2)
        self.assertIn("无日期条目：开源工具发布", limited)
        self.assertIn("OpenAI 发布 GPT-5 模型", limited)

        one_hour = self.app.build_brief(hours=1)
        self.assertIn("（最近 1 小时）", one_hour)
        self.assertIn("窗口内共 1 条", one_hour)
        self.assertIn("- **无日期条目：开源工具发布**", one_hour)
        self.assertNotIn("OpenAI 发布 GPT-5 模型", one_hour)

        empty = self.app.build_brief(category="不存在")
        self.assertIn("窗口内共 0 条", empty)
        self.assertIn("最近 24 小时内没有符合条件的条目。", empty)
        self.assertNotIn("- **", empty)

        for bad_kwargs in (
            {"hours": 0},
            {"hours": 8761},
            {"limit": 0},
            {"limit": 101},
            {"category": 123},
            {"hours": None},
            {"limit": None},
            {"hours": "abc"},
        ):
            with self.subTest(kwargs=bad_kwargs):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.build_brief(**bad_kwargs)

    def test_search_items_lexical_and_limits(self):
        chip = self.app.search_items("芯片")
        self.assertEqual(chip["count"], 3)
        self.assertEqual(
            [item["title"] for item in chip["items"]],
            ["国产芯片突破", "上周的旧闻：芯片设备出口", "苹果发布新品手机"],
        )
        self.assertTrue(all(item["score"] > 0 for item in chip["items"]))
        self.assertNotIn(
            "火星探测器传回新照片", [item["title"] for item in chip["items"]]
        )

        quantum = self.app.search_items("量子")
        self.assertEqual([item["title"] for item in quantum["items"]], ["量子计算新进展"])
        self.assertIn("score", quantum["items"][0])
        self.assertEqual(quantum["items"][0]["source"], "Atom 示例")

        uppercase = self.app.search_items("OPENAI")
        self.assertEqual(
            [item["title"] for item in uppercase["items"]], ["OpenAI 发布 GPT-5 模型"]
        )
        gpt = self.app.search_items("gpt-5")
        self.assertEqual(
            [item["title"] for item in gpt["items"]], ["OpenAI 发布 GPT-5 模型"]
        )
        mars = self.app.search_items("火星 照片")
        self.assertEqual(
            [item["title"] for item in mars["items"]], ["火星探测器传回新照片"]
        )
        none = self.app.search_items("zzz不存在")
        self.assertEqual(none["query"], "zzz不存在")
        self.assertEqual(none["items"], [])
        self.assertEqual(none["count"], 0)

        limited = self.app.search_items("芯片", limit=1)
        self.assertEqual(limited["count"], 1)
        self.assertEqual(limited["items"][0]["title"], "国产芯片突破")

        for bad_query in ("", "   ", 123, None):
            with self.subTest(query=bad_query):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.search_items(bad_query)
        for bad_limit in (0, 201, "abc"):
            with self.subTest(limit=bad_limit):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.search_items("芯片", limit=bad_limit)


# ---------------------------------------------------------------------------
# Hot topics / topic watch tests (fixed clock, no network)
# ---------------------------------------------------------------------------


class TopicAnalyticsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.feeds_file = os.path.join(self.dir, "feeds.json")
        with open(self.feeds_file, "w", encoding="utf-8") as handle:
            handle.write("[]")
        self.db_path = os.path.join(self.dir, "analytics.sqlite3")
        self.app = self.open_app(self.db_path)

    def open_app(self, db_path):
        app = sb.SignalBrief(db_path, self.feeds_file, now_fn=lambda: FIXED_NOW)
        self.addCleanup(app.close)
        return app

    def add(self, title, source, hours_ago, summary="", link="", category="未分类", app=None):
        target = app if app is not None else self.app
        return store_item(
            target,
            title,
            source,
            FIXED_NOW - timedelta(hours=hours_ago),
            summary=summary,
            link=link,
            category=category,
        )

    def add_chip_dataset(self):
        rows = [
            ("国产芯片突破", "科技日报", 10, "", "https://example.com/chip-1", "科技"),
            ("国产芯片突破（快讯）", "创投观察", 9.5, "", "https://example.com/chip-2", "科技"),
            ("芯片设备出口增长", "财经晨报", 8, "", "https://example.com/chip-3", "财经"),
            ("芯片人才需求上升", "科技日报", 7, "", "https://example.com/chip-4", "科技"),
            ("全球芯片销售回暖", "国际观察", 6, "", "https://example.com/chip-5", "国际"),
            ("OpenAI launches GPT-5 model", "EN One", 10.5, "", "https://example.com/en-1", "World"),
            ("OpenAI officially launches GPT-5 model", "EN Two", 10.4, "", "https://example.com/en-2", "World"),
            ("OpenAI launches GPT-5 pricing", "EN Two", 9, "", "https://example.com/en-3", "World"),
            ("OpenAI unveils GPT-5 API", "EN Three", 8.5, "", "https://example.com/en-4", "World"),
            ("AI 公司发布新品手机", "科技日报", 5, "", "https://example.com/ai-1", "科技"),
            ("AI 公司发布新模型", "财经晨报", 4, "", "https://example.com/ai-2", "财经"),
            ("AI 公司发布新战略", "国际观察", 3, "", "https://example.com/ai-3", "国际"),
            ("量子计算新进展", "科技日报", 10, "", "https://example.com/q-1", "科学"),
            ("量子计算纠错方案", "Atom 示例", 9, "", "https://example.com/q-2", "科学"),
        ]
        for title, source, hours_ago, summary, link, category in rows:
            self.add(title, source, hours_ago, summary=summary, link=link, category=category)


class HotTopicsTests(TopicAnalyticsCase):
    def test_hot_topics_chinese_english_multi_source_and_representatives(self):
        self.add_chip_dataset()
        res = self.app.hot_topics()
        self.assertEqual(res["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(res["window"], {"hours": 24})
        self.assertEqual(res["cutoff"], iso(FIXED_NOW - timedelta(hours=24)))
        self.assertEqual(res["limit"], 10)
        self.assertEqual(res["min_count"], 2)
        self.assertEqual(res["min_sources"], 2)
        self.assertEqual(res["raw_items_in_window"], 12)  # 14 adds, 2 merged into existing rows
        self.assertEqual(res["items_in_window"], 12)  # 12 stored titles, all distinct
        self.assertEqual(res["count"], 4)
        self.assertEqual([t["rank"] for t in res["topics"]], [1, 2, 3, 4])

        top = res["topics"][0]
        self.assertEqual(top["topic"], "芯片")
        self.assertEqual(top["count"], 4)
        self.assertEqual(top["source_count"], 4)
        self.assertEqual(top["sources"][0], {"source": "科技日报", "count": 2})
        self.assertEqual(
            {entry["source"] for entry in top["sources"]},
            {"科技日报", "创投观察", "财经晨报", "国际观察"},
        )
        self.assertGreater(top["score"], 0)
        self.assertGreater(top["freshness"], 0)
        self.assertEqual(top["latest_at"], iso(FIXED_NOW - timedelta(hours=6)))

        reps = top["representative_items"]
        self.assertEqual(len(reps), 2)
        self.assertEqual(
            set(reps[0]),
            {"title", "source", "sources", "published_at", "effective_at", "link"},
        )
        self.assertEqual(reps[0]["title"], "全球芯片销售回暖")
        self.assertEqual(reps[0]["source"], "国际观察")
        self.assertEqual(reps[0]["effective_at"], iso(FIXED_NOW - timedelta(hours=6)))
        self.assertEqual(reps[0]["link"], "https://example.com/chip-5")
        # Second representative prefers a different primary source.
        self.assertEqual(reps[1]["source"], "科技日报")
        self.assertNotEqual(reps[0]["source"], reps[1]["source"])

        topics_cf = [t["topic"].casefold() for t in res["topics"]]
        self.assertEqual(topics_cf, ["芯片", "openai", "gpt-5", "量子计算"])
        self.assertEqual(res["topics"][1]["topic"], "OpenAI")
        self.assertEqual(res["topics"][2]["topic"], "GPT-5")
        for item in res["topics"][1:3]:
            self.assertEqual(item["count"], 3)
            self.assertEqual(item["source_count"], 3)
        quantum = res["topics"][3]
        self.assertEqual(quantum["count"], 2)
        self.assertEqual(quantum["source_count"], 2)
        for banned in ("ai", "公司", "发布", "launches", "model", "公司发布"):
            self.assertNotIn(banned, topics_cf)
        for item in res["topics"]:
            self.assertGreater(len(item["topic"].replace(" ", "")), 1)
            self.assertGreaterEqual(len(item["representative_items"]), 1)
            self.assertLessEqual(len(item["representative_items"]), 2)

        limited = self.app.hot_topics(limit=2)
        self.assertEqual([t["topic"] for t in limited["topics"]], ["芯片", "OpenAI"])
        self.assertEqual(limited["count"], 2)
        strict_count = self.app.hot_topics(min_count=3)
        self.assertEqual(
            [t["topic"] for t in strict_count["topics"]], ["芯片", "OpenAI", "GPT-5"]
        )
        strict_sources = self.app.hot_topics(min_sources=3)
        self.assertEqual(
            [t["topic"] for t in strict_sources["topics"]], ["芯片", "OpenAI", "GPT-5"]
        )

    def test_hot_topics_window_since_freshness_and_validation(self):
        self.add("量子计算新进展", "科技日报", 2, link="https://example.com/q1")
        self.add("量子计算纠错方案", "Atom 示例", 3, link="https://example.com/q2")
        self.add("火星探测器新发现", "科学源", 30, link="https://example.com/m1")
        self.add("火星探测任务更新", "太空源", 29, link="https://example.com/m2")
        self.add("开源工具发布", "单一源", 5, link="https://example.com/o1")
        self.add("开源工具更新", "单一源", 4, link="https://example.com/o2")

        recent = self.app.hot_topics()
        self.assertEqual(recent["window"], {"hours": 24})
        self.assertEqual([t["topic"] for t in recent["topics"]], ["量子计算"])

        wider = self.app.hot_topics(hours=48)
        self.assertEqual(wider["window"], {"hours": 48})
        self.assertEqual(wider["cutoff"], iso(FIXED_NOW - timedelta(hours=48)))
        self.assertEqual([t["topic"] for t in wider["topics"]], ["量子计算", "火星探测"])
        quantum, mars = wider["topics"]
        self.assertEqual(quantum["count"], 2)
        self.assertEqual(mars["count"], 2)
        self.assertEqual(quantum["source_count"], 2)
        self.assertEqual(mars["source_count"], 2)
        self.assertGreater(quantum["freshness"], mars["freshness"])
        self.assertGreater(quantum["score"], mars["score"])

        loose = self.app.hot_topics(min_sources=1)
        loose_topics = [t["topic"] for t in loose["topics"]]
        self.assertIn("开源工具", loose_topics)
        self.assertIn("量子计算", loose_topics)
        self.assertNotIn("火星探测", loose_topics)

        last4 = self.app.hot_topics(since="4h")
        self.assertEqual(last4["window"], {"since": iso(FIXED_NOW - timedelta(hours=4))})
        self.assertEqual(last4["cutoff"], iso(FIXED_NOW - timedelta(hours=4)))
        self.assertEqual([t["topic"] for t in last4["topics"]], ["量子计算"])
        last4_loose = self.app.hot_topics(since="4h", min_count=1, min_sources=1)
        self.assertIn("开源工具", [t["topic"] for t in last4_loose["topics"]])

        last1 = self.app.hot_topics(since="1h")
        self.assertEqual(last1["topics"], [])
        self.assertEqual(last1["count"], 0)
        self.assertEqual(last1["raw_items_in_window"], 0)

        bad_kwargs = (
            {"hours": 0},
            {"hours": 8761},
            {"hours": "abc"},
            {"hours": True},
            {"since": 123},
            {"since": ""},
            {"since": "   "},
            {"since": "bad"},
            {"hours": 24, "since": "24h"},
            {"limit": 0},
            {"limit": 51},
            {"limit": "abc"},
            {"limit": None},
            {"min_count": 0},
            {"min_count": 1001},
            {"min_sources": 0},
            {"min_sources": 501},
        )
        for kwargs in bad_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.hot_topics(**kwargs)

    def test_hot_topics_title_grouping_merged_sources_and_stopwords(self):
        # Same normalized title on two days within a 48h window: counted once,
        # sources unioned.
        self.add("OpenAI 发布 GPT-5 模型", "源甲", 10, link="https://example.com/dup-a")
        self.add("OpenAI 发布 GPT-5 模型", "源乙", 26, link="https://example.com/dup-b")
        self.assertEqual(self.app.list_items(limit=50)["total"], 2)
        grouped = self.app.hot_topics(hours=48, min_count=1, min_sources=2)
        self.assertEqual(grouped["raw_items_in_window"], 2)
        self.assertEqual(grouped["items_in_window"], 1)
        # "OpenAI" and "GPT-5" are adjacent Latin tokens, so the merged phrase
        # is the selected topic; it still counts once with both sources.
        phrase = [t for t in grouped["topics"] if t["topic"].casefold() == "openai gpt-5"]
        self.assertEqual(len(phrase), 1)
        self.assertEqual(phrase[0]["topic"], "OpenAI GPT-5")
        self.assertEqual(phrase[0]["count"], 1)
        self.assertEqual(phrase[0]["source_count"], 2)
        self.assertEqual({s["source"] for s in phrase[0]["sources"]}, {"源甲", "源乙"})
        self.assertEqual(
            set(phrase[0]["representative_items"][0]["sources"]), {"源甲", "源乙"}
        )
        self.assertEqual(len(phrase[0]["representative_items"]), 1)

        # Same-day cross-source duplicates merge to one item with 3 sources;
        # each source is counted once (no double counting from duplicate rows).
        self.add("量子计算新进展", "源甲", 5, link="https://example.com/q-a")
        self.add("量子计算新进展", "源乙", 5, link="https://example.com/q-b")
        self.add("量子计算新进展", "源丙", 5, link="https://example.com/q-c")
        res = self.app.hot_topics(hours=24, min_count=1, min_sources=1)
        quantum = [t for t in res["topics"] if t["topic"] == "量子计算"]
        self.assertEqual(len(quantum), 1)
        self.assertEqual(quantum[0]["count"], 1)
        self.assertEqual(quantum[0]["source_count"], 3)
        self.assertEqual(
            {s["source"] for s in quantum[0]["sources"]}, {"源甲", "源乙", "源丙"}
        )
        self.assertEqual(sum(s["count"] for s in quantum[0]["sources"]), 3)

        # Titles made only of generic stop words / single characters yield nothing.
        stop_app = self.open_app(os.path.join(self.dir, "stopwords.sqlite3"))
        self.add("AI 公司发布", "源甲", 3, app=stop_app)
        self.add("AI 公司发布", "源乙", 3, app=stop_app)
        self.add("AI 公司发布", "源丙", 3, app=stop_app)
        self.add("AI 公司发布报告", "源丁", 2, app=stop_app)
        stopped = stop_app.hot_topics(min_count=1, min_sources=1)
        self.assertEqual(stopped["topics"], [])
        self.assertEqual(stopped["count"], 0)
        self.assertEqual(stopped["raw_items_in_window"], 2)  # 3 duplicates merged + 1
        self.assertEqual(stopped["items_in_window"], 2)
        for term in ("ai", "公司", "发布", "报告", "司发"):
            self.assertNotIn(term, json.dumps(stopped, ensure_ascii=False).lower())

    def test_hot_topics_empty_database_and_old_schema_upgrade(self):
        empty_app = self.open_app(os.path.join(self.dir, "empty.sqlite3"))
        res = empty_app.hot_topics()
        self.assertEqual(res["topics"], [])
        self.assertEqual(res["count"], 0)
        self.assertEqual(res["raw_items_in_window"], 0)
        self.assertEqual(res["items_in_window"], 0)
        self.assertEqual(res["window"], {"hours": 24})
        self.assertEqual(res["cutoff"], iso(FIXED_NOW - timedelta(hours=24)))
        self.assertEqual(empty_app.hot_topics(min_count=1, min_sources=1)["count"], 0)

        all_topics = empty_app.track_topic()
        self.assertEqual(all_topics["topics"], [])
        self.assertEqual(all_topics["count"], 0)
        one = empty_app.track_topic("芯片")
        self.assertEqual(one["count"], 1)
        report = one["topics"][0]
        self.assertEqual(report["keyword"], "芯片")
        self.assertEqual(report["count"], 0)
        self.assertEqual(report["source_count"], 0)
        self.assertEqual(report["sources"], [])
        self.assertEqual(report["representative_items"], [])
        self.assertEqual(report["by_day"], [])
        self.assertEqual(report["timeline"], [])
        self.assertEqual(report["timeline_total"], 0)
        self.assertIsNone(report["first_seen_at"])
        self.assertIsNone(report["last_seen_at"])
        self.assertFalse(report["watched"])
        self.assertIsNone(report["created_at"])

        # An existing 0.1.0-style DB has no topics table: reopening creates it
        # via CREATE TABLE IF NOT EXISTS and everything keeps working.
        old_db = os.path.join(self.dir, "old.sqlite3")
        old_app = self.open_app(old_db)
        self.add("芯片", "旧源", 2, app=old_app)
        old_app.conn.execute("DROP TABLE topics")
        old_app.conn.commit()
        old_app.close()
        reopened = self.open_app(old_db)
        self.assertEqual(reopened.list_topics(), {"topics": [], "count": 0})
        added = reopened.add_topic("芯片")
        self.assertTrue(added["created"])
        hot = reopened.hot_topics(min_count=1, min_sources=1)
        self.assertEqual(hot["count"], 1)
        self.assertEqual(hot["topics"][0]["topic"], "芯片")
        tracked = reopened.track_topic("芯片")["topics"][0]
        self.assertEqual(tracked["count"], 1)
        self.assertTrue(tracked["watched"])


class TopicTokenizerTests(unittest.TestCase):
    """Small unit checks for the hot-topic title tokenizer."""

    def test_tokenizer_english_and_chinese_rules(self):
        en = sb.hot_title_terms("OpenAI releases GPT-5 model")
        self.assertIn("openai", en)
        self.assertEqual(en["openai"], "OpenAI")
        self.assertIn("gpt-5", en)
        self.assertEqual(en["gpt-5"], "GPT-5")
        # "releases" is a stop word and breaks adjacency, so no openai+gpt-5 pair.
        self.assertNotIn("openai gpt-5", en)
        self.assertEqual(en["gpt-5 model"], "GPT-5 model")
        self.assertIn("model", en)
        self.assertNotIn("releases", en)  # news-verb stop word
        self.assertNotIn("ai", sb.hot_title_terms("AI company news"))

        cn = sb.hot_title_terms("苹果发布新品手机")
        self.assertIn("苹果", cn)
        self.assertIn("新品", cn)
        self.assertIn("手机", cn)
        self.assertIn("新品手机", cn)
        self.assertNotIn("果发", cn)
        self.assertNotIn("发布", cn)
        self.assertNotIn("公司发布", sb.hot_title_terms("AI 公司发布"))
        self.assertEqual(sb.hot_title_terms("AI 公司发布"), {})
        for term in sb.hot_title_terms("国产芯片突破"):
            self.assertGreaterEqual(len(term), 2)

    def test_topic_matching_requires_all_terms(self):
        tokens = sb.doc_token_set("量子计算新进展")
        self.assertTrue(sb.topic_matches(tokens, "量子计算"))
        self.assertTrue(sb.topic_matches(tokens, "量子"))
        self.assertFalse(sb.topic_matches(tokens, "量子力学"))
        other = sb.doc_token_set("量子力学与计算")
        self.assertFalse(sb.topic_matches(other, "量子计算"))
        self.assertFalse(sb.topic_matches(set(), "ai"))


class TopicWatchTests(TopicAnalyticsCase):
    def test_topic_crud_duplicates_validation_and_list(self):
        added = self.app.add_topic(" 芯片 ")
        self.assertTrue(added["created"])
        self.assertFalse(added["updated"])
        self.assertEqual(added["topic"]["keyword"], "芯片")
        self.assertEqual(added["topic"]["created_at"], FIXED_NOW_ISO)
        again = self.app.add_topic("芯片")
        self.assertFalse(again["created"])
        self.assertFalse(again["updated"])
        self.assertEqual(again["topic"]["id"], added["topic"]["id"])

        first = self.app.add_topic("OpenAI")
        self.assertTrue(first["created"])
        recased = self.app.add_topic("openai")
        self.assertFalse(recased["created"])
        self.assertTrue(recased["updated"])
        self.assertEqual(recased["topic"]["id"], first["topic"]["id"])
        self.assertEqual(recased["topic"]["keyword"], "openai")
        spaced = self.app.add_topic("  GPT-5  ")
        self.assertTrue(spaced["created"])
        self.assertEqual(spaced["topic"]["keyword"], "GPT-5")

        listed = self.app.list_topics()
        self.assertEqual(listed["count"], 3)
        self.assertEqual(
            [t["keyword"] for t in listed["topics"]], ["芯片", "openai", "GPT-5"]
        )
        self.assertEqual(set(listed["topics"][0]), {"id", "keyword", "created_at"})
        self.assertTrue(
            all(t["created_at"] == FIXED_NOW_ISO for t in listed["topics"])
        )

        removed = self.app.remove_topic("芯片")
        self.assertEqual(removed, {"removed": True, "topic": "芯片"})
        removed_again = self.app.remove_topic("芯片")
        self.assertEqual(removed_again, {"removed": False, "topic": "芯片"})
        missing = self.app.remove_topic("量子计算")
        self.assertEqual(missing, {"removed": False, "topic": "量子计算"})
        self.assertEqual(self.app.list_topics()["count"], 2)

        for bad in ("", "   ", "!!!", 123, None, "x" * 81, "芯" * 81):
            with self.subTest(keyword=bad):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.add_topic(bad)
        for bad in ("", "!!!", 123):
            with self.subTest(keyword=bad):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.remove_topic(bad)

    def test_track_topic_chinese_window_by_day_sources_and_timeline(self):
        self.add(
            "国产芯片突破", "科技日报", 10,
            link="https://example.com/c1", category="科技",
        )
        self.add(
            "芯片设备出口增长", "财经晨报", 8, link="https://example.com/c2"
        )
        self.add(
            "半导体行业观察", "国际观察", 4, summary="芯片供应持续紧张",
            link="https://example.com/c3",
        )
        self.add(
            "芯片人才需求上升", "科技日报", 20, link="https://example.com/c4"
        )
        self.add("芯片旧闻", "科技日报", 30, link="https://example.com/c5")
        self.add(
            "OpenAI 发布 GPT-5 模型", "Atom 示例", 2,
            link="https://example.com/c6",
        )

        initial = self.app.track_topic("芯片")
        self.assertEqual(initial["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(initial["window"], {"hours": 24})
        self.assertEqual(initial["cutoff"], iso(FIXED_NOW - timedelta(hours=24)))
        self.assertEqual(initial["count"], 1)
        report = initial["topics"][0]
        self.assertEqual(report["keyword"], "芯片")
        self.assertFalse(report["watched"])
        self.assertIsNone(report["created_at"])
        self.assertEqual(report["count"], 4)
        self.assertEqual(report["source_count"], 3)
        self.assertEqual(
            report["sources"],
            [
                {"source": "科技日报", "count": 2},
                {"source": "国际观察", "count": 1},
                {"source": "财经晨报", "count": 1},
            ],
        )
        self.assertEqual(report["first_seen_at"], iso(FIXED_NOW - timedelta(hours=20)))
        self.assertEqual(report["last_seen_at"], iso(FIXED_NOW - timedelta(hours=4)))
        reps = report["representative_items"]
        self.assertEqual(
            [r["title"] for r in reps],
            ["半导体行业观察", "芯片设备出口增长", "国产芯片突破"],
        )
        self.assertEqual(
            [r["source"] for r in reps], ["国际观察", "财经晨报", "科技日报"]
        )
        self.assertEqual(
            report["by_day"],
            [
                {
                    "date": "2026-12-23",
                    "count": 1,
                    "source_count": 1,
                    "sources": [{"source": "科技日报", "count": 1}],
                },
                {
                    "date": "2026-12-24",
                    "count": 3,
                    "source_count": 3,
                    "sources": [
                        {"source": "国际观察", "count": 1},
                        {"source": "科技日报", "count": 1},
                        {"source": "财经晨报", "count": 1},
                    ],
                },
            ],
        )
        timeline = report["timeline"]
        self.assertEqual(report["timeline_total"], 4)
        self.assertEqual(
            [e["title"] for e in timeline],
            [
                "芯片人才需求上升",
                "国产芯片突破",
                "芯片设备出口增长",
                "半导体行业观察",
            ],
        )
        self.assertEqual(
            [e["date"] for e in timeline],
            ["2026-12-23", "2026-12-24", "2026-12-24", "2026-12-24"],
        )
        self.assertEqual(
            set(timeline[0]),
            {"date", "effective_at", "title", "source", "sources", "link"},
        )
        self.assertEqual(timeline[-1]["link"], "https://example.com/c3")

        wider = self.app.track_topic("芯片", hours=48)["topics"][0]
        self.assertEqual(wider["count"], 5)
        self.assertEqual([d["date"] for d in wider["by_day"]], ["2026-12-23", "2026-12-24"])
        self.assertEqual([d["count"] for d in wider["by_day"]], [2, 3])
        self.assertEqual(wider["first_seen_at"], iso(FIXED_NOW - timedelta(hours=30)))

        six = self.app.track_topic("芯片", since="6h")["topics"][0]
        self.assertEqual(six["count"], 1)
        self.assertEqual(
            [r["title"] for r in six["representative_items"]], ["半导体行业观察"]
        )
        self.assertEqual(six["by_day"][0]["date"], "2026-12-24")
        self.assertEqual(six["timeline_total"], 1)

        hour = self.app.track_topic("芯片", since="1h")["topics"][0]
        self.assertEqual(hour["count"], 0)
        self.assertEqual(hour["sources"], [])
        self.assertEqual(hour["representative_items"], [])
        self.assertEqual(hour["by_day"], [])
        self.assertEqual(hour["timeline"], [])
        self.assertIsNone(hour["first_seen_at"])
        self.assertIsNone(hour["last_seen_at"])

        added = self.app.add_topic("芯片")
        self.assertTrue(added["created"])
        watched = self.app.track_topic("芯片")["topics"][0]
        self.assertTrue(watched["watched"])
        self.assertEqual(watched["created_at"], FIXED_NOW_ISO)
        all_report = self.app.track_topic()
        self.assertEqual(all_report["count"], 1)
        self.assertEqual(all_report["topics"][0]["keyword"], "芯片")
        self.assertTrue(all_report["topics"][0]["watched"])

        for kwargs in (
            {"topic": ""},
            {"topic": "  "},
            {"topic": "!!!"},
            {"topic": 123},
            {"topic": "x" * 81},
            {"hours": 0},
            {"hours": 8761},
            {"hours": "abc"},
            {"since": "bad"},
            {"since": ""},
            {"hours": 24, "since": "24h"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sb.SignalBriefError):
                    self.app.track_topic(**kwargs)

    def test_track_topic_english_phrase_watched_reports_and_removal(self):
        self.add(
            "OpenAI releases GPT-5 model", "源 A", 10,
            summary="OpenAI GPT-5", link="https://example.com/e1",
        )
        self.add(
            "OpenAI safety report", "源 B", 8,
            summary="GPT-5 API pricing", link="https://example.com/e2",
        )
        self.add(
            "GPT-5 pricing update", "源 B", 6,
            summary="no company name", link="https://example.com/e3",
        )
        self.add(
            "量子计算新进展", "源 C", 4, summary="quantum",
            link="https://example.com/e4",
        )
        self.add(
            "量子力学与计算", "源 C", 3,
            summary="contains 量子 and 计算 separately",
            link="https://example.com/e5",
        )

        openai = self.app.track_topic("openai")["topics"][0]
        self.assertEqual(openai["keyword"], "openai")
        self.assertFalse(openai["watched"])
        self.assertEqual(openai["count"], 2)
        self.assertEqual(openai["source_count"], 2)
        self.assertEqual({s["source"] for s in openai["sources"]}, {"源 A", "源 B"})
        self.assertEqual(
            [r["title"] for r in openai["representative_items"]],
            ["OpenAI safety report", "OpenAI releases GPT-5 model"],
        )
        self.assertEqual(openai["representative_items"][0]["source"], "源 B")
        self.assertEqual(
            [e["title"] for e in openai["timeline"]],
            ["OpenAI releases GPT-5 model", "OpenAI safety report"],
        )

        gpt = self.app.track_topic("GPT-5")["topics"][0]
        self.assertEqual(gpt["count"], 3)
        self.assertEqual(gpt["source_count"], 2)
        self.assertEqual({s["source"] for s in gpt["sources"]}, {"源 A", "源 B"})
        self.assertEqual(
            {r["title"] for r in gpt["representative_items"]},
            {"GPT-5 pricing update", "OpenAI safety report", "OpenAI releases GPT-5 model"},
        )
        self.assertEqual(
            [r["source"] for r in gpt["representative_items"]], ["源 B", "源 A", "源 B"]
        )

        phrase = self.app.track_topic("量子计算")["topics"][0]
        self.assertEqual(phrase["count"], 1)
        self.assertEqual(
            phrase["representative_items"][0]["title"], "量子计算新进展"
        )

        missing = self.app.track_topic("不存在的主题")["topics"][0]
        self.assertEqual(missing["count"], 0)
        self.assertEqual(missing["sources"], [])
        self.assertEqual(missing["by_day"], [])
        self.assertEqual(missing["timeline"], [])
        self.assertEqual(missing["representative_items"], [])

        self.assertTrue(self.app.add_topic("openai")["created"])
        self.assertTrue(self.app.add_topic("GPT-5")["created"])
        self.assertTrue(self.app.add_topic("量子计算")["created"])
        listed = self.app.list_topics()
        self.assertEqual(
            [t["keyword"] for t in listed["topics"]], ["openai", "GPT-5", "量子计算"]
        )
        all_report = self.app.track_topic()
        self.assertEqual(all_report["count"], 3)
        self.assertEqual(
            [t["keyword"] for t in all_report["topics"]], ["openai", "GPT-5", "量子计算"]
        )
        self.assertEqual([t["count"] for t in all_report["topics"]], [2, 3, 1])
        self.assertTrue(all(t["watched"] for t in all_report["topics"]))
        self.assertTrue(
            all(t["created_at"] == FIXED_NOW_ISO for t in all_report["topics"])
        )

        removed = self.app.remove_topic("gpt-5")
        self.assertEqual(removed, {"removed": True, "topic": "GPT-5"})
        after_remove = self.app.track_topic()
        self.assertEqual(
            [t["keyword"] for t in after_remove["topics"]], ["openai", "量子计算"]
        )
        unwatched = self.app.track_topic("GPT-5")["topics"][0]
        self.assertFalse(unwatched["watched"])
        self.assertEqual(unwatched["count"], 3)
        self.assertTrue(self.app.remove_topic("openai")["removed"])
        self.assertTrue(self.app.remove_topic("量子计算")["removed"])
        self.assertEqual(
            self.app.track_topic(),
            {
                "generated_at": FIXED_NOW_ISO,
                "window": {"hours": 24},
                "cutoff": iso(FIXED_NOW - timedelta(hours=24)),
                "topics": [],
                "count": 0,
            },
        )


# ---------------------------------------------------------------------------
# MCP stdio tests (real subprocess, local server with real "now")
# ---------------------------------------------------------------------------


class McpStdioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref_now = datetime.now(timezone.utc).replace(microsecond=0)
        cls.server = LocalFeedServer(cls.ref_now).start()
        cls.base = cls.server.base_url

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "mcp.sqlite3")
        self.feeds_file = os.path.join(self.dir, "feeds.json")
        write_feeds_file(
            self.feeds_file,
            [
                feed(self.base + "/tech.xml", "科技日报", "科技"),
                feed(self.base + "/atom.xml", "Atom 示例", "科学"),
                feed(self.base + "/bad.xml", "坏源", "科技"),
            ],
        )

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(
            ["--db", self.db_path, "--feeds", self.feeds_file, "serve"]
        )
        try:
            init = client.request(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "unittest", "version": "1.0"},
                },
            )
            init_result = init["result"]
            self.assertEqual(init_result["protocolVersion"], "2025-03-26")
            self.assertEqual(init_result["serverInfo"]["name"], "signal-brief-lite")
            self.assertEqual(init_result["serverInfo"]["version"], sb.__version__)
            self.assertEqual(sb.__version__, "0.2.0")
            self.assertIn("tools", init_result["capabilities"])
            self.assertIn("instructions", init_result)
            self.assertIn("hot_topics", init_result["instructions"])
            self.assertIn("track_topic", init_result["instructions"])

            # notifications/initialized gets no reply; next reply is id 2.
            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertEqual(
                set(tools),
                {
                    "add_feed", "list_feeds", "refresh", "list_items",
                    "search_items", "build_brief", "stats", "hot_topics",
                    "track_topic",
                },
            )
            for tool in tools.values():
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertTrue(tool["description"])
            self.assertEqual(tools["add_feed"]["inputSchema"]["required"], ["url"])
            self.assertEqual(tools["search_items"]["inputSchema"]["required"], ["query"])
            self.assertEqual(tools["track_topic"]["inputSchema"]["required"], ["action"])
            self.assertEqual(
                tools["track_topic"]["inputSchema"]["properties"]["action"]["enum"],
                ["add", "remove", "list", "report"],
            )
            self.assertEqual(
                set(tools["list_items"]["inputSchema"]["properties"]),
                {"since", "category", "limit"},
            )
            self.assertEqual(
                set(tools["build_brief"]["inputSchema"]["properties"]),
                {"hours", "limit", "category"},
            )
            self.assertEqual(
                set(tools["hot_topics"]["inputSchema"]["properties"]),
                {"hours", "since", "limit", "min_count", "min_sources"},
            )
            self.assertEqual(
                set(tools["track_topic"]["inputSchema"]["properties"]),
                {"action", "topic", "hours", "since"},
            )
            self.assertEqual(tools["refresh"]["inputSchema"]["properties"], {})

            # add_feed: create, then update category on repeat.
            added = client.call_tool(
                3,
                "add_feed",
                {"url": self.base + "/manual.xml", "name": "手动源", "category": "手动"},
            )
            self.assertNotIn("isError", added)
            added_data = json.loads(added["content"][0]["text"])
            self.assertTrue(added_data["created"])
            self.assertEqual(added_data["feed"]["name"], "手动源")

            added2 = client.call_tool(
                4,
                "add_feed",
                {"url": self.base + "/manual.xml", "category": "手动2"},
            )
            added2_data = json.loads(added2["content"][0]["text"])
            self.assertFalse(added2_data["created"])
            self.assertTrue(added2_data["updated"])
            self.assertEqual(added2_data["feed"]["category"], "手动2")
            self.assertEqual(added2_data["feed"]["name"], "手动源")

            feeds = client.call_tool(5, "list_feeds", {})
            feeds_data = json.loads(feeds["content"][0]["text"])
            self.assertEqual(feeds_data["count"], 4)
            self.assertIn("手动源", [entry["name"] for entry in feeds_data["feeds"]])

            # refresh: 3 ok (tech 4 + atom 3 + manual 1 = 8), 1 failed (bad HTTP 500)
            refreshed = client.call_tool(6, "refresh", {})
            self.assertNotIn("isError", refreshed)
            refresh_data = json.loads(refreshed["content"][0]["text"])
            self.assertEqual(refresh_data["feeds_total"], 4)
            self.assertEqual(refresh_data["feeds_ok"], 3)
            self.assertEqual(refresh_data["feeds_failed"], 1)
            self.assertEqual(refresh_data["fetched"], 8)
            self.assertEqual(refresh_data["new_items"], 8)
            self.assertEqual(refresh_data["merged_items"], 0)
            self.assertEqual(
                [entry["url"] for entry in refresh_data["errors"]],
                [self.base + "/bad.xml"],
            )
            self.assertIn("HTTP 500", refresh_data["errors"][0]["error"])

            listed_items = client.call_tool(7, "list_items", {"limit": 100})
            items_data = json.loads(listed_items["content"][0]["text"])
            self.assertEqual(items_data["count"], 8)
            self.assertEqual(items_data["total"], 8)
            titles = {item["title"] for item in items_data["items"]}
            for title in (
                "OpenAI 发布 GPT-5 模型",
                "手动源独家条目",
                "无日期条目：开源工具发布",
                "量子计算新进展",
            ):
                self.assertIn(title, titles)
            manual = [item for item in items_data["items"] if item["title"] == "手动源独家条目"][0]
            self.assertEqual(manual["source"], "手动源")
            self.assertEqual(manual["category"], "手动2")

            science = client.call_tool(8, "list_items", {"category": "科学", "limit": 10})
            science_data = json.loads(science["content"][0]["text"])
            self.assertEqual(science_data["count"], 3)
            self.assertTrue(all(item["category"] == "科学" for item in science_data["items"]))

            searched = client.call_tool(9, "search_items", {"query": "量子"})
            self.assertNotIn("isError", searched)
            search_data = json.loads(searched["content"][0]["text"])
            self.assertEqual(search_data["count"], 1)
            self.assertEqual(search_data["items"][0]["title"], "量子计算新进展")
            self.assertGreater(search_data["items"][0]["score"], 0)

            brief = client.call_tool(10, "build_brief", {"hours": 24, "limit": 10})
            self.assertNotIn("isError", brief)
            brief_text = brief["content"][0]["text"]
            self.assertTrue(brief_text.startswith("# 信息早报 · "))
            self.assertIn("（最近 24 小时）", brief_text)
            self.assertIn("## 科技", brief_text)
            self.assertIn("## 科学", brief_text)
            self.assertIn("## 手动2", brief_text)
            self.assertIn("- **OpenAI 发布 GPT-5 模型**", brief_text)
            self.assertIn("- **手动源独家条目**", brief_text)
            self.assertNotIn("上周的旧闻", brief_text)

            science_brief = client.call_tool(11, "build_brief", {"category": "科学"})
            science_text = science_brief["content"][0]["text"]
            self.assertIn("分类：科学", science_text)
            self.assertIn("- **量子计算新进展**", science_text)
            self.assertNotIn("## 科技", science_text)

            stats = client.call_tool(12, "stats", {})
            stats_data = json.loads(stats["content"][0]["text"])
            self.assertEqual(stats_data["feeds"], 4)
            self.assertEqual(stats_data["items"], 8)
            self.assertEqual(stats_data["feeds_with_errors"], 1)
            self.assertEqual(stats_data["categories"], {"科技": 4, "科学": 3, "手动2": 1})

            # Tool errors -> isError: true, server stays alive.
            for request_id, tool, arguments in (
                (13, "add_feed", {"url": "file:///etc/passwd"}),
                (14, "add_feed", {}),
                (15, "search_items", {"query": "   "}),
                (16, "list_items", {"limit": 0}),
                (17, "no_such_tool", {}),
            ):
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    self.assertIn("Error:", result["content"][0]["text"])

            ping = client.request(18, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(19, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            client.send_raw("{not valid json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            invalid_params = client.request(
                20, "tools/call", {"name": "list_items", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)
            still_alive = client.request(21, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(os.path.exists(self.db_path))

    def test_mcp_hot_topics_and_track_topic_tools(self):
        feeds_file = os.path.join(self.dir, "topic-feeds.json")
        write_feeds_file(
            feeds_file,
            [
                feed(self.base + "/tech.xml", "科技日报", "科技"),
                feed(self.base + "/tech2.xml", "创投观察", "科技"),
                feed(self.base + "/en1.xml", "EN One", "World"),
                feed(self.base + "/en2.xml", "EN Two", "World"),
                feed(self.base + "/atom.xml", "Atom 示例", "科学"),
            ],
        )
        client = McpProcess(["--db", self.db_path, "--feeds", feeds_file, "serve"])
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            refreshed = client.call_tool(2, "refresh", {})
            refresh_data = json.loads(refreshed["content"][0]["text"])
            self.assertEqual(refresh_data["feeds_total"], 5)
            self.assertEqual(refresh_data["feeds_ok"], 5)
            self.assertEqual(refresh_data["new_items"], 9)

            hot = client.call_tool(3, "hot_topics", {})
            self.assertNotIn("isError", hot)
            hot_data = json.loads(hot["content"][0]["text"])
            self.assertEqual(hot_data["window"], {"hours": 24})
            self.assertEqual(hot_data["count"], 2)
            self.assertEqual(
                [
                    (t["rank"], t["topic"], t["count"], t["source_count"])
                    for t in hot_data["topics"]
                ],
                [(1, "OpenAI", 3, 4), (2, "GPT-5", 3, 4)],
            )
            top = hot_data["topics"][0]
            self.assertEqual(len(top["representative_items"]), 2)
            self.assertEqual(
                set(top["representative_items"][0]),
                {"title", "source", "sources", "published_at", "effective_at", "link"},
            )

            limited = json.loads(
                client.call_tool(4, "hot_topics", {"limit": 1})["content"][0]["text"]
            )
            self.assertEqual([t["topic"] for t in limited["topics"]], ["OpenAI"])
            strict = json.loads(
                client.call_tool(
                    5, "hot_topics", {"min_count": 3, "min_sources": 4}
                )["content"][0]["text"]
            )
            self.assertEqual(strict["count"], 2)
            no_topics = json.loads(
                client.call_tool(
                    6, "hot_topics", {"hours": 24, "min_sources": 5}
                )["content"][0]["text"]
            )
            self.assertEqual(no_topics["topics"], [])
            self.assertEqual(no_topics["count"], 0)

            added = json.loads(
                client.call_tool(
                    7, "track_topic", {"action": "add", "topic": "芯片"}
                )["content"][0]["text"]
            )
            self.assertTrue(added["created"])
            self.assertEqual(added["topic"]["keyword"], "芯片")
            added2 = json.loads(
                client.call_tool(
                    8, "track_topic", {"action": "add", "topic": "OpenAI"}
                )["content"][0]["text"]
            )
            self.assertTrue(added2["created"])
            listed = json.loads(
                client.call_tool(9, "track_topic", {"action": "list"})["content"][0]["text"]
            )
            self.assertEqual([t["keyword"] for t in listed["topics"]], ["芯片", "OpenAI"])

            report_all = json.loads(
                client.call_tool(10, "track_topic", {"action": "report"})["content"][0]["text"]
            )
            self.assertEqual(report_all["count"], 2)
            by_key = {t["keyword"]: t for t in report_all["topics"]}
            self.assertEqual(by_key["芯片"]["count"], 2)
            self.assertEqual(by_key["芯片"]["source_count"], 2)
            self.assertTrue(by_key["芯片"]["watched"])
            self.assertEqual(sum(d["count"] for d in by_key["芯片"]["by_day"]), 2)
            self.assertEqual(by_key["OpenAI"]["count"], 3)
            self.assertEqual(by_key["OpenAI"]["source_count"], 4)
            self.assertTrue(by_key["OpenAI"]["watched"])
            self.assertEqual(len(by_key["OpenAI"]["representative_items"]), 3)

            unwatched = json.loads(
                client.call_tool(
                    11, "track_topic", {"action": "report", "topic": "量子"}
                )["content"][0]["text"]
            )
            self.assertEqual(unwatched["count"], 1)
            self.assertFalse(unwatched["topics"][0]["watched"])
            self.assertEqual(unwatched["topics"][0]["count"], 1)

            removed = json.loads(
                client.call_tool(
                    12, "track_topic", {"action": "remove", "topic": "芯片"}
                )["content"][0]["text"]
            )
            self.assertTrue(removed["removed"])
            listed2 = json.loads(
                client.call_tool(13, "track_topic", {"action": "list"})["content"][0]["text"]
            )
            self.assertEqual([t["keyword"] for t in listed2["topics"]], ["OpenAI"])

            for request_id, tool, arguments in (
                (14, "track_topic", {"action": "add"}),
                (15, "track_topic", {"action": "remove"}),
                (16, "track_topic", {"action": "bogus"}),
                (17, "track_topic", {"action": "report", "topic": "!!!"}),
                (18, "track_topic", {"action": "report", "since": "bad"}),
                (19, "hot_topics", {"hours": 0}),
                (20, "hot_topics", {"hours": 24, "since": "24h"}),
                (21, "hot_topics", {"limit": 51}),
                (22, "track_topic", {"action": "report", "hours": 24, "since": "24h"}),
            ):
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    self.assertIn("Error:", result["content"][0]["text"])

            self.assertEqual(client.request(23, "ping")["result"], {})
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

    def test_mcp_default_paths_env_and_bad_config(self):
        # Run with cwd containing .signal-brief/feeds.json; AGENT_SIGNAL_DB
        # supplies the database path from the environment.
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(os.path.join(cwd, ".signal-brief"))
        write_feeds_file(
            os.path.join(cwd, ".signal-brief", "feeds.json"),
            [feed(self.base + "/atom.xml", "Atom 示例", "科学")],
        )
        env_db = os.path.join(self.dir, "env.sqlite3")
        client = McpProcess(["serve"], cwd=cwd, env={"AGENT_SIGNAL_DB": env_db})
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            feeds = client.call_tool(2, "list_feeds", {})
            feeds_data = json.loads(feeds["content"][0]["text"])
            self.assertEqual(feeds_data["count"], 1)
            self.assertEqual(feeds_data["feeds"][0]["name"], "Atom 示例")
            refreshed = client.call_tool(3, "refresh", {})
            refresh_data = json.loads(refreshed["content"][0]["text"])
            self.assertEqual(refresh_data["feeds_ok"], 1)
            self.assertEqual(refresh_data["new_items"], 3)
            listed = client.call_tool(4, "list_items", {"limit": 100})
            listed_data = json.loads(listed["content"][0]["text"])
            self.assertEqual(listed_data["total"], 3)
            brief = client.call_tool(5, "build_brief", {"hours": 24, "limit": 10})
            self.assertIn("- **量子计算新进展**", brief["content"][0]["text"])
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(os.path.exists(env_db))

        # A bad feeds file or bad --db fails at startup on stderr only.
        bad_feeds = os.path.join(self.dir, "bad-feeds.json")
        with open(bad_feeds, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        for args in (
            ["--db", os.path.join(self.dir, "x.sqlite3"), "--feeds", bad_feeds, "serve"],
            ["--db", os.path.join(self.dir, "y.sqlite3"), "--feeds", os.path.join(self.dir, "missing.json"), "serve"],
        ):
            with self.subTest(args=args):
                completed = subprocess.run(
                    [sys.executable, str(SCRIPT)] + args,
                    cwd=self.dir,
                    input="",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("Error:", completed.stderr)


# ---------------------------------------------------------------------------
# CLI tests (real subprocess)
# ---------------------------------------------------------------------------


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref_now = datetime.now(timezone.utc).replace(microsecond=0)
        cls.server = LocalFeedServer(cls.ref_now).start()
        cls.base = cls.server.base_url

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "cli.sqlite3")
        self.feeds_file = os.path.join(self.dir, "feeds.json")
        write_feeds_file(
            self.feeds_file,
            [
                feed(self.base + "/tech.xml", "科技日报", "科技"),
                feed(self.base + "/atom.xml", "Atom 示例", "科学"),
            ],
        )

    def _run(self, args, cwd=None, env_extra=None):
        env = os.environ.copy()
        for key in ("AGENT_SIGNAL_DB", "AGENT_SIGNAL_FEEDS", "AGENT_SIGNAL_TIMEOUT"):
            env.pop(key, None)
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("NO_PROXY", "127.0.0.1,localhost")
        env.setdefault("no_proxy", "127.0.0.1,localhost")
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            cwd=str(cwd) if cwd else self.dir,
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
        )

    def test_cli_all_subcommands(self):
        # --db/--feeds before the subcommand.
        feeds = self._run(["--db", self.db_path, "--feeds", self.feeds_file, "list-feeds"])
        self.assertEqual(feeds.returncode, 0, feeds.stderr)
        feeds_data = json.loads(feeds.stdout)
        self.assertEqual(feeds_data["count"], 2)
        self.assertEqual(
            [entry["name"] for entry in feeds_data["feeds"]], ["科技日报", "Atom 示例"]
        )

        # --db/--feeds after the subcommand.
        added = self._run(
            [
                "add-feed", self.base + "/manual.xml",
                "--name", "手动源", "--category", "手动",
                "--db", self.db_path, "--feeds", self.feeds_file,
            ]
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        added_data = json.loads(added.stdout)
        self.assertTrue(added_data["created"])
        self.assertEqual(added_data["feed"]["name"], "手动源")

        listed_feeds = self._run(["list-feeds", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(json.loads(listed_feeds.stdout)["count"], 3)

        refreshed = self._run(["refresh", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        refresh_data = json.loads(refreshed.stdout)
        self.assertEqual(refresh_data["feeds_total"], 3)
        self.assertEqual(refresh_data["feeds_ok"], 3)
        self.assertEqual(refresh_data["fetched"], 8)  # 4 + 3 + 1
        self.assertEqual(refresh_data["new_items"], 8)
        self.assertEqual(refresh_data["errors"], [])

        # list: category + limit
        cat = self._run(
            ["list", "--category", "科技", "--limit", "5", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(cat.returncode, 0, cat.stderr)
        cat_data = json.loads(cat.stdout)
        self.assertEqual(cat_data["count"], 4)
        self.assertEqual(cat_data["total"], 4)
        self.assertTrue(all(item["category"] == "科技" for item in cat_data["items"]))

        # list: relative since windows
        recent = self._run(
            ["list", "--since", "24h", "--limit", "100", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(recent.returncode, 0, recent.stderr)
        recent_data = json.loads(recent.stdout)
        self.assertEqual(recent_data["count"], 7)  # 8 items minus the 72h old one
        self.assertNotIn(
            "上周的旧闻：芯片设备出口",
            [item["title"] for item in recent_data["items"]],
        )
        hour = self._run(
            ["list", "--since", "1h", "--limit", "100", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        hour_data = json.loads(hour.stdout)
        self.assertEqual(hour_data["count"], 1)
        self.assertEqual(hour_data["items"][0]["title"], "无日期条目：开源工具发布")

        # search
        searched = self._run(["search", "量子", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(searched.returncode, 0, searched.stderr)
        search_data = json.loads(searched.stdout)
        self.assertEqual(search_data["count"], 1)
        self.assertEqual(search_data["items"][0]["title"], "量子计算新进展")
        searched_en = self._run(["search", "OPENAI", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(
            [item["title"] for item in json.loads(searched_en.stdout)["items"]],
            ["OpenAI 发布 GPT-5 模型"],
        )

        # brief: Markdown on stdout
        brief = self._run(
            ["--db", self.db_path, "--feeds", self.feeds_file, "brief", "--hours", "24", "--limit", "10"]
        )
        self.assertEqual(brief.returncode, 0, brief.stderr)
        self.assertEqual(brief.stderr, "")
        self.assertTrue(brief.stdout.startswith("# 信息早报 · "))
        self.assertIn("## 科技", brief.stdout)
        self.assertIn("## 科学", brief.stdout)
        self.assertIn("## 手动", brief.stdout)
        self.assertIn("- **OpenAI 发布 GPT-5 模型**", brief.stdout)
        self.assertIn("- **手动源独家条目**", brief.stdout)
        self.assertNotIn("上周的旧闻", brief.stdout)

        brief_science = self._run(
            ["brief", "--hours", "24", "--limit", "10", "--category", "科学",
             "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(brief_science.returncode, 0, brief_science.stderr)
        self.assertIn("分类：科学", brief_science.stdout)
        self.assertIn("- **量子计算新进展**", brief_science.stdout)
        self.assertNotIn("## 科技", brief_science.stdout)

        # stats
        stats = self._run(["stats", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(stats.returncode, 0, stats.stderr)
        stats_data = json.loads(stats.stdout)
        self.assertEqual(stats_data["feeds"], 3)
        self.assertEqual(stats_data["items"], 8)
        self.assertEqual(stats_data["categories"], {"科技": 4, "科学": 3, "手动": 1})
        self.assertEqual(stats_data["feeds_with_errors"], 0)

    def test_cli_hot_topics_and_topic_commands(self):
        write_feeds_file(
            self.feeds_file,
            [
                feed(self.base + "/tech.xml", "科技日报", "科技"),
                feed(self.base + "/tech2.xml", "创投观察", "科技"),
                feed(self.base + "/en1.xml", "EN One", "World"),
                feed(self.base + "/en2.xml", "EN Two", "World"),
                feed(self.base + "/atom.xml", "Atom 示例", "科学"),
            ],
        )
        refreshed = self._run(["refresh", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        self.assertEqual(json.loads(refreshed.stdout)["new_items"], 9)

        version = self._run(["--version"])
        self.assertEqual(version.returncode, 0)
        self.assertEqual(version.stdout.strip(), "signal_brief_lite.py 0.2.0")

        hot = self._run(["--db", self.db_path, "--feeds", self.feeds_file, "hot-topics"])
        self.assertEqual(hot.returncode, 0, hot.stderr)
        self.assertEqual(hot.stderr, "")
        hot_data = json.loads(hot.stdout)
        self.assertEqual(hot_data["window"], {"hours": 24})
        self.assertEqual(hot_data["count"], 2)
        self.assertEqual(
            [
                (t["rank"], t["topic"], t["count"], t["source_count"])
                for t in hot_data["topics"]
            ],
            [(1, "OpenAI", 3, 4), (2, "GPT-5", 3, 4)],
        )

        hot_limited = self._run(
            [
                "hot-topics", "--hours", "24", "--limit", "1", "--min-count", "3",
                "--min-sources", "4", "--since", "24h", "--db", self.db_path,
                "--feeds", self.feeds_file,
            ]
        )
        self.assertEqual(hot_limited.returncode, 2)
        self.assertEqual(hot_limited.stdout, "")
        self.assertIn("Error:", hot_limited.stderr)

        hot_limited = self._run(
            [
                "hot-topics", "--hours", "24", "--limit", "1", "--min-count", "3",
                "--min-sources", "4", "--db", self.db_path, "--feeds", self.feeds_file,
            ]
        )
        self.assertEqual(hot_limited.returncode, 0, hot_limited.stderr)
        limited_data = json.loads(hot_limited.stdout)
        self.assertEqual([t["topic"] for t in limited_data["topics"]], ["OpenAI"])
        self.assertEqual(limited_data["min_count"], 3)
        self.assertEqual(limited_data["min_sources"], 4)

        hot_since = self._run(
            ["hot-topics", "--since", "48h", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(hot_since.returncode, 0, hot_since.stderr)
        since_data = json.loads(hot_since.stdout)
        self.assertIn("since", since_data["window"])
        self.assertEqual(len(since_data["window"]), 1)

        added = self._run(["add-topic", "芯片", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(added.returncode, 0, added.stderr)
        added_data = json.loads(added.stdout)
        self.assertTrue(added_data["created"])
        self.assertEqual(added_data["topic"]["keyword"], "芯片")
        for keyword in ("OpenAI", "量子计算"):
            result = self._run(
                ["add-topic", keyword, "--db", self.db_path, "--feeds", self.feeds_file]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["created"])

        listed = self._run(["list-topics", "--db", self.db_path, "--feeds", self.feeds_file])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        listed_data = json.loads(listed.stdout)
        self.assertEqual([t["keyword"] for t in listed_data["topics"]], ["芯片", "OpenAI", "量子计算"])
        self.assertTrue(all(t["created_at"] for t in listed_data["topics"]))

        track_chip = self._run(
            ["track-topic", "芯片", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(track_chip.returncode, 0, track_chip.stderr)
        chip_data = json.loads(track_chip.stdout)
        self.assertEqual(chip_data["count"], 1)
        chip_report = chip_data["topics"][0]
        self.assertEqual(chip_report["keyword"], "芯片")
        self.assertEqual(chip_report["count"], 2)
        self.assertTrue(chip_report["watched"])
        self.assertEqual(sum(d["count"] for d in chip_report["by_day"]), 2)

        track_all = self._run(
            ["track-topic", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(track_all.returncode, 0, track_all.stderr)
        all_data = json.loads(track_all.stdout)
        self.assertEqual(all_data["count"], 3)
        self.assertEqual([t["keyword"] for t in all_data["topics"]], ["芯片", "OpenAI", "量子计算"])
        self.assertTrue(all(t["watched"] for t in all_data["topics"]))

        track_since = self._run(
            [
                "track-topic", "OpenAI", "--since", "48h", "--db", self.db_path,
                "--feeds", self.feeds_file,
            ]
        )
        self.assertEqual(track_since.returncode, 0, track_since.stderr)
        since_topic = json.loads(track_since.stdout)
        self.assertIn("since", since_topic["window"])
        self.assertEqual(since_topic["topics"][0]["keyword"], "OpenAI")
        self.assertEqual(since_topic["topics"][0]["count"], 3)

        removed = self._run(
            ["remove-topic", "芯片", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertEqual(json.loads(removed.stdout), {"removed": True, "topic": "芯片"})
        removed_again = self._run(
            ["remove-topic", "芯片", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(removed_again.returncode, 0, removed_again.stderr)
        self.assertEqual(json.loads(removed_again.stdout)["removed"], False)
        after_remove = self._run(
            ["track-topic", "--db", self.db_path, "--feeds", self.feeds_file]
        )
        self.assertEqual(
            [t["keyword"] for t in json.loads(after_remove.stdout)["topics"]],
            ["OpenAI", "量子计算"],
        )

        bad_invocations = [
            ["hot-topics", "--hours", "0"],
            ["hot-topics", "--since", "bad"],
            ["hot-topics", "--hours", "24", "--since", "24h"],
            ["hot-topics", "--limit", "51"],
            ["hot-topics", "--min-sources", "0"],
            ["add-topic", "!!!"],
            ["add-topic", ""],
            ["remove-topic", "!!!"],
            ["track-topic", "--hours", "0"],
            ["track-topic", "--since", "bad"],
            ["track-topic", "!!!"],
            ["track-topic", "芯片", "--hours", "24", "--since", "24h"],
        ]
        for args in bad_invocations:
            with self.subTest(args=args):
                completed = self._run(
                    args + ["--db", self.db_path, "--feeds", self.feeds_file]
                )
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("error", completed.stderr.lower())

    def test_cli_default_paths_env_and_errors(self):
        # AGENT_SIGNAL_DB + explicitly supplied feeds file.
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(cwd)
        env_db = os.path.join(self.dir, "env.sqlite3")
        env = {"AGENT_SIGNAL_DB": env_db}
        added = self._run(
            [
                "add-feed", self.base + "/manual.xml", "--name", "环境源",
                "--category", "测试", "--feeds", self.feeds_file,
            ],
            cwd=cwd,
            env_extra=env,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertTrue(os.path.exists(env_db))
        refreshed = self._run(["refresh", "--feeds", self.feeds_file], cwd=cwd, env_extra=env)
        refresh_data = json.loads(refreshed.stdout)
        self.assertEqual(refresh_data["feeds_ok"], 3)
        listed = self._run(["list", "--category", "测试"], cwd=cwd, env_extra=env)
        listed_data = json.loads(listed.stdout)
        self.assertEqual(listed_data["count"], 1)
        self.assertEqual(listed_data["items"][0]["source"], "环境源")

        # AGENT_SIGNAL_FEEDS supplies the feeds file when --feeds is omitted.
        env_feeds_file = os.path.join(self.dir, "env-feeds.json")
        write_feeds_file(
            env_feeds_file, [feed(self.base + "/atom.xml", "Atom 示例", "科学")]
        )
        env_db2 = os.path.join(self.dir, "env2.sqlite3")
        env_feeds = self._run(
            ["list-feeds"], cwd=cwd, env_extra={"AGENT_SIGNAL_DB": env_db2, "AGENT_SIGNAL_FEEDS": env_feeds_file}
        )
        self.assertEqual(env_feeds.returncode, 0, env_feeds.stderr)
        env_feeds_data = json.loads(env_feeds.stdout)
        self.assertEqual(env_feeds_data["count"], 1)
        self.assertEqual(env_feeds_data["feeds"][0]["category"], "科学")

        # No env, no --db, no --feeds: default paths under cwd/.signal-brief.
        default_cwd = os.path.join(self.dir, "default")
        os.makedirs(default_cwd)
        default_added = self._run(
            ["add-feed", self.base + "/linkdup.xml", "--name", "默认源", "--category", "默认"],
            cwd=default_cwd,
        )
        self.assertEqual(default_added.returncode, 0, default_added.stderr)
        self.assertTrue(json.loads(default_added.stdout)["created"])
        default_refreshed = self._run(["refresh"], cwd=default_cwd)
        self.assertEqual(default_refreshed.returncode, 0, default_refreshed.stderr)
        default_stats = json.loads(
            self._run(["stats"], cwd=default_cwd).stdout
        )
        self.assertEqual(default_stats["feeds"], 1)
        self.assertEqual(default_stats["items"], 1)
        default_db = os.path.join(default_cwd, ".signal-brief", "signals.sqlite3")
        self.assertTrue(os.path.exists(default_db))
        self.assertFalse(
            os.path.exists(os.path.join(default_cwd, ".signal-brief", "feeds.json"))
        )
        default_brief = self._run(["brief"], cwd=default_cwd)
        self.assertIn("- **GPT-5 发布（转载）**", default_brief.stdout)

        # Validation / configuration errors: exit 2, stderr only, no stdout.
        bad_invocations = [
            ["--db", self.db_path, "--feeds", self.feeds_file, "add-feed", "file:///etc/passwd"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "add-feed", "not a url"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "search", "   "],
            ["--db", self.db_path, "--feeds", self.feeds_file, "list", "--limit", "0"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "list", "--since", "bad"],
            ["--db", self.db_path, "--feeds", os.path.join(self.dir, "missing.json"), "refresh"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "brief", "--hours", "0"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "search", "量子", "--limit", "0"],
            ["--db", self.db_path, "--feeds", self.feeds_file, "add-feed", "https://example.com/x", "--bogus"],
        ]
        for args in bad_invocations:
            with self.subTest(args=args):
                completed = self._run(args)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("error", completed.stderr.lower())


if __name__ == "__main__":
    unittest.main()
