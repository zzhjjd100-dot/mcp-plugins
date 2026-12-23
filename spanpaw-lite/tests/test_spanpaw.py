"""Tests for spanpaw_lite (standard-library unittest only).

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import spanpaw_lite as sp  # noqa: E402

SCRIPT = ROOT / "spanpaw_lite.py"

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    "</Types>"
)
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"


# ---------------------------------------------------------------------------
# Minimal Office / zip fixture builders (stdlib zipfile only)
# ---------------------------------------------------------------------------


def _write(path: str, content) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(content, (bytes, bytearray)):
        with open(path, "wb") as handle:
            handle.write(content)
    else:
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)


def make_docx(path: str, paragraphs) -> None:
    """paragraphs: iterable of (style_or_None, text)."""
    body = []
    for style, text in paragraphs:
        style_xml = (
            f'<w:pPr><w:pStyle w:val="{escape(style)}"/></w:pPr>' if style else ""
        )
        body.append(
            f'<w:p>{style_xml}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'
        )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{"".join(body)}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("word/document.xml", document)


def make_xlsx(path: str, shared_strings, sheets) -> None:
    """sheets: iterable of (name, dimension_ref_or_None, cells).

    cells: iterable of (ref, kind, value) where kind is "s" (shared index),
    "inlineStr", "b", or "n" (raw number/text).
    """
    shared = "".join(
        f"<si><t>{escape(text)}</t></si>" for text in shared_strings
    )
    sst = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="{S_NS}" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">{shared}</sst>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<workbook xmlns="{S_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        + "".join(
            f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
            for index, (name, _dimension, _cells) in enumerate(sheets, 1)
        )
        + "</sheets></workbook>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{index}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{index}.xml"/>'
            for index in range(1, len(sheets) + 1)
        )
        + "</Relationships>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr("xl/sharedStrings.xml", sst)
        for index, (_name, dimension, cells) in enumerate(sheets, 1):
            row_map = {}
            for ref, kind, value in cells:
                row_number = int(re.match(r"^[A-Za-z]+(\d+)$", ref).group(1))  # type: ignore[union-attr]
                if kind == "s":
                    cell_xml = f'<c r="{ref}" t="s"><v>{value}</v></c>'
                elif kind == "inlineStr":
                    cell_xml = (
                        f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
                    )
                elif kind == "b":
                    cell_xml = f'<c r="{ref}" t="b"><v>{value}</v></c>'
                else:
                    cell_xml = f'<c r="{ref}"><v>{escape(str(value))}</v></c>'
                row_map.setdefault(row_number, []).append(cell_xml)
            sheet_data = "".join(
                f'<row r="{row}">{"".join(row_map[row])}</row>'
                for row in sorted(row_map)
            )
            dimension_xml = f'<dimension ref="{dimension}"/>' if dimension else ""
            sheet_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<worksheet xmlns="{S_NS}">{dimension_xml}'
                f"<sheetData>{sheet_data}</sheetData></worksheet>"
            )
            zf.writestr(f"xl/worksheets/sheet{index}.xml", sheet_xml)


def make_pptx(path: str, slides) -> None:
    """slides: iterable of (title, [body_paragraphs])."""

    def paragraph(text: str) -> str:
        return f"<a:p><a:r><a:t>{escape(text)}</a:t></a:r></a:p>"

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        for index, (title, bodies) in enumerate(slides, 1):
            shapes = (
                '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/>'
                '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr/>'
                f"<p:txBody><a:bodyPr/>{paragraph(title)}</p:txBody></p:sp>"
            )
            if bodies:
                shapes += (
                    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content"/><p:cNvSpPr/>'
                    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
                    "<p:txBody><a:bodyPr/>"
                    + "".join(paragraph(body) for body in bodies)
                    + "</p:txBody></p:sp>"
                )
            slide = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<p:sld xmlns:a="{A_NS}" xmlns:p="{P_NS}" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f"<p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{index}.xml", slide)


def make_zip(path: str, entries) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            zf.writestr(name, content)


def corrupt_zip_member_data(path: str, member: str, fill: int = 0xFF) -> None:
    """Overwrite a deflated member's compressed bytes to trigger zlib.error.

    The local header and central directory stay intact, so zipfile can open
    the archive and locate the member; only decompression fails.
    """
    with zipfile.ZipFile(path) as zf:
        info = zf.getinfo(member)
    with open(path, "r+b") as handle:
        handle.seek(info.header_offset)
        header = handle.read(30)
        if len(header) != 30:
            raise AssertionError("truncated local file header")
        (
            signature,
            _version,
            _flags,
            method,
            _mtime,
            _mdate,
            _crc,
            compressed_size,
            _uncompressed_size,
            name_len,
            extra_len,
        ) = struct.unpack("<4s5H3L2H", header)
        if signature != b"PK\x03\x04" or method != zipfile.ZIP_DEFLATED:
            raise AssertionError("unexpected local header; expected a deflated member")
        if compressed_size != info.compress_size or compressed_size <= 0:
            raise AssertionError("unexpected compressed size in local header")
        handle.seek(info.header_offset + 30 + name_len + extra_len)
        handle.write(bytes([fill]) * compressed_size)


def snapshot_tree(directory: str):
    """Capture (relpath, kind, size, mtime_ns) for everything under directory."""
    records = []
    for current, dirs, files in os.walk(directory, followlinks=False):
        dirs.sort()
        files.sort()
        rel_dir = os.path.relpath(current, directory)
        for name in dirs:
            full = os.path.join(current, name)
            rel = name if rel_dir == "." else os.path.join(rel_dir, name)
            records.append((rel, "dir", os.lstat(full).st_size, os.lstat(full).st_mtime_ns))
        for name in files:
            full = os.path.join(current, name)
            rel = name if rel_dir == "." else os.path.join(rel_dir, name)
            stat = os.lstat(full)
            records.append((rel, "file", stat.st_size, stat.st_mtime_ns))
    return records


def build_mini_root(base: str):
    """Small fixture tree shared by CLI and MCP tests."""
    root = os.path.join(base, "root")
    os.makedirs(os.path.join(root, "docs"))
    os.makedirs(os.path.join(root, ".git"))
    hello = "你好世界，这是 MCP 测试。\n" * 10
    _write(os.path.join(root, "docs", "hello.txt"), hello)
    _write(os.path.join(root, "docs", "note.md"), "# 标题\n这里有 alpha 关键词\n")
    _write(os.path.join(root, ".git", "config"), "alpha hidden git\n")
    make_docx(os.path.join(root, "word.docx"), [(None, "MCP 文档内容")])
    make_xlsx(
        os.path.join(root, "sheet.xlsx"),
        ["销量"],
        [("数据", "A1:A1", [("A1", "s", "0")])],
    )
    make_pptx(
        os.path.join(root, "deck.pptx"),
        [("演示标题", ["幻灯片正文"]), ("第二页", ["末尾"])],
    )
    make_zip(
        os.path.join(root, "arch.zip"),
        {"notes/a.txt": "archive member text\n", "empty.txt": "", "data.bin": b"\x00\x01"},
    )
    outside = os.path.join(base, "outside.txt")
    _write(outside, "OUTSIDE SECRET\n")
    return root, hello, outside


# ---------------------------------------------------------------------------
# Blocking stdio MCP test client
# ---------------------------------------------------------------------------


class McpProcess:
    def __init__(self, args, cwd=None, env=None):
        run_env = os.environ.copy()
        run_env["PYTHONIOENCODING"] = "utf-8"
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

    def recv(self, timeout=15):
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError("timed out waiting for a JSON-RPC response") from exc
        if line is None:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(
                f"server closed stdout unexpectedly; stderr={stderr!r}"
            )
        # Every stdout line must be one JSON-RPC message.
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

    def close(self, timeout=15):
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
# Fixture tree with every supported format
# ---------------------------------------------------------------------------


class FileToolTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        self.root = os.path.join(self.base, "root")
        os.makedirs(os.path.join(self.root, "docs"))
        os.makedirs(os.path.join(self.root, "src", "deep"))
        os.makedirs(os.path.join(self.root, "data"))
        os.makedirs(os.path.join(self.root, ".git"))
        os.makedirs(os.path.join(self.root, "node_modules", "pkg"))
        os.makedirs(os.path.join(self.root, "__pycache__"))
        os.makedirs(os.path.join(self.root, "venv"))
        os.makedirs(os.path.join(self.base, "root-evil"))

        # Plain text files
        self.chunk_text = "你好，世界！SpanPaw 分段读取测试。\n" * 20
        _write(os.path.join(self.root, "chunk.txt"), self.chunk_text)
        _write(
            os.path.join(self.root, "docs", "readme.md"),
            "# SpanPaw 指南\n\nSpanPaw 是一个只读的本地文件工具。\n## 搜索\n支持跨文件搜索。\n",
        )
        _write(
            os.path.join(self.root, "docs", "extra.md"),
            "# 真正标题\n\n```python\n# 这不是标题\n```\n\nSetext 标题\n===\n",
        )
        _write(
            os.path.join(self.root, "docs", "notes.txt"),
            "Alpha line one\nBudget plan for Q4\nalpha lowercase mention\n",
        )
        _write(
            os.path.join(self.root, "src", "app.py"),
            'def hello():\n    return "Hello World"\n\n# TODO: budget review\n',
        )
        _write(
            os.path.join(self.root, "src", "deep", "util.py"),
            'VALUE = "deep needle"\n',
        )
        _write(
            os.path.join(self.root, "data", "config.json"),
            '{"name": "spanpaw", "budget": 42}\n',
        )
        _write(os.path.join(self.root, "custom.dat"), "custom text content\n")
        _write(os.path.join(self.root, "empty.txt"), "")
        with open(os.path.join(self.root, "bom.txt"), "wb") as handle:
            handle.write(b"\xef\xbb\xbfHello \xe4\xb8\x96\xe7\x95\x8c\n")
        _write(os.path.join(self.root, "plain.pdf"), b"%PDF-1.4\n%fake pdf\n")
        _write(os.path.join(self.root, "binary.bin"), b"\x00\x01\x02\xff\xfe")

        # Noise directories that must be skipped
        _write(os.path.join(self.root, ".git", "config"), "budget hidden git\n")
        _write(
            os.path.join(self.root, "node_modules", "pkg", "index.js"),
            "budget hidden node_modules\n",
        )
        _write(os.path.join(self.root, "__pycache__", "cache.txt"), "budget hidden pycache\n")
        _write(os.path.join(self.root, "venv", "lib.txt"), "budget hidden venv\n")

        # Office fixtures
        self.docx_paragraphs = [
            ("Heading1", "项目预算报告"),
            (None, "这是第一段正文，说明季度预算安排。"),
            ("Heading2", "里程碑"),
            (None, "十月完成验收并发布。"),
            (None, "预算需要审批。"),
        ]
        make_docx(os.path.join(self.root, "report.docx"), self.docx_paragraphs)
        self.docx_text = "\n".join(text for _style, text in self.docx_paragraphs)

        self.xlsx_shared = ["苹果", "销量", "香蕉", "Alice", "工程师"]
        make_xlsx(
            os.path.join(self.root, "budget.xlsx"),
            self.xlsx_shared,
            [
                (
                    "预算",
                    "A1:B2",
                    [
                        ("A1", "s", "0"),
                        ("B1", "s", "1"),
                        ("A2", "s", "2"),
                        ("B2", "n", "10"),
                    ],
                ),
                (
                    "人员",
                    "A1:B1",
                    [("A1", "s", "3"), ("B1", "s", "4")],
                ),
            ],
        )
        self.xlsx_text = (
            "## Sheet: 预算\n苹果\t销量\n香蕉\t10\n## Sheet: 人员\nAlice\t工程师"
        )

        self.pptx_slides = [
            ("季度回顾", ["销量增长百分之二十", "预算执行良好"]),
            ("下一步计划", ["扩大渠道覆盖", "budget next quarter"]),
        ]
        make_pptx(os.path.join(self.root, "deck.pptx"), self.pptx_slides)
        self.pptx_text = (
            "## Slide 1\n季度回顾\n销量增长百分之二十\n预算执行良好\n"
            "## Slide 2\n下一步计划\n扩大渠道覆盖\nbudget next quarter"
        )

        self.zip_entries = {
            "notes/a.txt": "zip 内的文本 hello zip\n第二行",
            "empty.txt": "",
            "data.bin": b"\x00\x01\x02",
        }
        make_zip(os.path.join(self.root, "bundle.zip"), self.zip_entries)

        # Outside-the-jail targets
        self.outside = os.path.join(self.base, "outside.txt")
        _write(self.outside, "OUTSIDE SECRET budget\n")
        self.sibling_secret = os.path.join(self.base, "root-evil", "secret.txt")
        _write(self.sibling_secret, "SIBLING SECRET budget\n")

        self.symlink_ok = True
        try:
            os.symlink(self.outside, os.path.join(self.root, "escape_link.txt"))
            os.symlink(
                os.path.join(self.base, "root-evil"),
                os.path.join(self.root, "escape_dir"),
            )
        except (OSError, NotImplementedError, AttributeError):
            self.symlink_ok = False

        self.app = sp.SpanPaw(self.root)


class ListFilesTests(FileToolTestCase):
    def test_list_defaults_types_and_skip_dirs(self):
        result = self.app.list_files()
        self.assertEqual(result["root"], ".")
        paths = [entry["path"] for entry in result["files"]]
        self.assertEqual(paths, sorted(paths))
        self.assertEqual(result["count"], len(paths))
        self.assertFalse(result["truncated"])

        expected = {
            "chunk.txt",
            "docs/readme.md",
            "docs/notes.txt",
            "docs/extra.md",
            "src/app.py",
            "src/deep/util.py",
            "data/config.json",
            "report.docx",
            "budget.xlsx",
            "deck.pptx",
            "bundle.zip",
            "plain.pdf",
            "binary.bin",
            "empty.txt",
            "bom.txt",
            "custom.dat",
        }
        self.assertTrue(expected.issubset(set(paths)))

        for noise in (
            ".git/config",
            "node_modules/pkg/index.js",
            "__pycache__/cache.txt",
            "venv/lib.txt",
            "escape_link.txt",
        ):
            self.assertNotIn(noise, paths)
        self.assertFalse(any(path.startswith("escape_dir") for path in paths))

        by_path = {entry["path"]: entry for entry in result["files"]}
        self.assertEqual(by_path["docs/readme.md"]["type"], "text")
        self.assertEqual(by_path["docs/readme.md"]["ext"], ".md")
        self.assertEqual(by_path["report.docx"]["type"], "docx")
        self.assertEqual(by_path["budget.xlsx"]["type"], "xlsx")
        self.assertEqual(by_path["deck.pptx"]["type"], "pptx")
        self.assertEqual(by_path["bundle.zip"]["type"], "zip")
        self.assertEqual(by_path["plain.pdf"]["type"], "pdf")
        self.assertEqual(by_path["binary.bin"]["type"], "binary")
        self.assertEqual(by_path["custom.dat"]["type"], "text")  # sniffed
        self.assertEqual(by_path["chunk.txt"]["size"], len(self.chunk_text.encode("utf-8")))
        self.assertEqual(by_path["empty.txt"]["size"], 0)

    def test_list_depth_glob_subdir_and_limit(self):
        depth1 = self.app.list_files(max_depth=1)
        depth1_paths = {entry["path"] for entry in depth1["files"]}
        self.assertIn("report.docx", depth1_paths)
        self.assertNotIn("docs/readme.md", depth1_paths)
        self.assertNotIn("src/app.py", depth1_paths)

        depth2 = self.app.list_files(max_depth=2)
        depth2_paths = {entry["path"] for entry in depth2["files"]}
        self.assertIn("docs/readme.md", depth2_paths)
        self.assertIn("src/app.py", depth2_paths)
        self.assertNotIn("src/deep/util.py", depth2_paths)

        depth3 = self.app.list_files(max_depth=3)
        self.assertIn("src/deep/util.py", {e["path"] for e in depth3["files"]})

        self.assertEqual(self.app.list_files(max_depth=0)["files"], [])

        md = self.app.list_files(glob="*.md")
        self.assertEqual(
            {entry["path"] for entry in md["files"]},
            {"docs/readme.md", "docs/extra.md"},
        )
        py = self.app.list_files(glob="*.py")
        self.assertEqual(
            {entry["path"] for entry in py["files"]},
            {"src/app.py", "src/deep/util.py"},
        )
        by_basename = self.app.list_files(glob="app.py")
        self.assertEqual([entry["path"] for entry in by_basename["files"]], ["src/app.py"])

        sub = self.app.list_files(root="docs")
        self.assertEqual(sub["root"], "docs")
        self.assertEqual(
            {entry["path"] for entry in sub["files"]},
            {"docs/readme.md", "docs/extra.md", "docs/notes.txt"},
        )
        sub_flat = self.app.list_files(root="docs", glob="*.md", max_depth=1)
        self.assertEqual(
            {entry["path"] for entry in sub_flat["files"]},
            {"docs/readme.md", "docs/extra.md"},
        )

        limited = self.app.list_files(limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertTrue(limited["truncated"])
        full = self.app.list_files(limit=1000)
        self.assertFalse(full["truncated"])
        self.assertGreater(full["count"], 2)

        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(limit=0)
        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(limit=1001)
        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(max_depth=-1)
        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(max_depth=51)
        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(glob=123)
        with self.assertRaises(sp.SpanPawError):
            self.app.list_files(root="docs/readme.md")  # a file, not a directory


class ReadFileTests(FileToolTestCase):
    def test_chunked_text_reading_roundtrip(self):
        first = self.app.read_file("chunk.txt", offset_chars=0, max_chars=50)
        self.assertEqual(first["type"], "text")
        self.assertEqual(first["content"], self.chunk_text[:50])
        self.assertEqual(first["total_chars"], len(self.chunk_text))
        self.assertEqual(first["next_offset"], 50)
        self.assertFalse(first["eof"])
        self.assertEqual(first["max_chars"], 50)

        pieces = []
        offset = 0
        steps = 0
        while True:
            page = self.app.read_file("chunk.txt", offset_chars=offset, max_chars=37)
            pieces.append(page["content"])
            self.assertLessEqual(len(page["content"]), 37)
            self.assertEqual(page["next_offset"], offset + len(page["content"]))
            self.assertEqual(page["total_chars"], len(self.chunk_text))
            offset = page["next_offset"]
            steps += 1
            self.assertLess(steps, 200)
            if page["eof"]:
                break
        self.assertEqual("".join(pieces), self.chunk_text)
        self.assertEqual(offset, len(self.chunk_text))
        self.assertTrue(page["eof"])

        # Character-level pagination also round-trips Chinese and punctuation.
        small_pieces = []
        offset = 0
        while True:
            page = self.app.read_file("chunk.txt", offset_chars=offset, max_chars=1)
            small_pieces.append(page["content"])
            offset = page["next_offset"]
            if page["eof"]:
                break
        self.assertEqual("".join(small_pieces), self.chunk_text)

        at_end = self.app.read_file("chunk.txt", offset_chars=len(self.chunk_text))
        self.assertEqual(at_end["content"], "")
        self.assertTrue(at_end["eof"])
        self.assertEqual(at_end["next_offset"], len(self.chunk_text))

        beyond = self.app.read_file("chunk.txt", offset_chars=len(self.chunk_text) + 500)
        self.assertEqual(beyond["content"], "")
        self.assertTrue(beyond["eof"])
        self.assertEqual(beyond["next_offset"], len(self.chunk_text))

        whole = self.app.read_file("chunk.txt", max_chars=6000)
        self.assertEqual(whole["content"], self.chunk_text)
        self.assertTrue(whole["eof"])
        self.assertEqual(whole["next_offset"], len(self.chunk_text))

    def test_plain_text_variants(self):
        bom = self.app.read_file("bom.txt")
        self.assertEqual(bom["content"], "Hello 世界\n")
        self.assertEqual(bom["total_chars"], len("Hello 世界\n"))
        self.assertTrue(bom["eof"])

        empty = self.app.read_file("empty.txt")
        self.assertEqual(empty["content"], "")
        self.assertEqual(empty["total_chars"], 0)
        self.assertEqual(empty["next_offset"], 0)
        self.assertTrue(empty["eof"])

        custom = self.app.read_file("custom.dat")
        self.assertEqual(custom["content"], "custom text content\n")
        self.assertEqual(custom["type"], "text")

        absolute = os.path.join(self.root, "docs", "notes.txt")
        inside = self.app.read_file(absolute, max_chars=5)
        self.assertEqual(inside["content"], "Alpha")
        self.assertEqual(inside["path"], "docs/notes.txt")

    def test_read_office_formats_and_chunking(self):
        docx = self.app.read_file("report.docx", max_chars=100000)
        self.assertEqual(docx["type"], "docx")
        self.assertEqual(docx["content"], self.docx_text)
        self.assertEqual(docx["total_chars"], len(self.docx_text))
        self.assertTrue(docx["eof"])

        docx_chunks = []
        offset = 0
        while True:
            page = self.app.read_file("report.docx", offset_chars=offset, max_chars=9)
            docx_chunks.append(page["content"])
            offset = page["next_offset"]
            if page["eof"]:
                break
        self.assertEqual("".join(docx_chunks), self.docx_text)

        xlsx = self.app.read_file("budget.xlsx")
        self.assertEqual(xlsx["type"], "xlsx")
        self.assertEqual(xlsx["content"], self.xlsx_text)
        self.assertEqual(xlsx["total_chars"], len(self.xlsx_text))

        pptx = self.app.read_file("deck.pptx")
        self.assertEqual(pptx["type"], "pptx")
        self.assertEqual(pptx["content"], self.pptx_text)
        self.assertEqual(pptx["total_chars"], len(self.pptx_text))

        # Chunked reads work the same way for office documents.
        first = self.app.read_file("deck.pptx", offset_chars=0, max_chars=10)
        second = self.app.read_file(
            "deck.pptx", offset_chars=first["next_offset"], max_chars=10
        )
        self.assertEqual(first["content"], self.pptx_text[:10])
        self.assertEqual(
            first["content"] + second["content"], self.pptx_text[:20]
        )

    def test_zip_listing_and_member_reading(self):
        listing = self.app.read_file("bundle.zip", max_chars=100000)
        self.assertEqual(listing["type"], "zip")
        self.assertIn("notes/a.txt\t", listing["content"])
        self.assertIn("data.bin\t3", listing["content"])
        self.assertTrue(listing["eof"])

        member = self.app.read_file("bundle.zip", member="notes/a.txt")
        self.assertEqual(member["content"], self.zip_entries["notes/a.txt"])
        self.assertEqual(member["type"], "zip")
        self.assertEqual(member["member"], "notes/a.txt")
        self.assertTrue(member["eof"])

        piece = self.app.read_file("bundle.zip", member="notes/a.txt", max_chars=6)
        rest = self.app.read_file(
            "bundle.zip",
            member="notes/a.txt",
            offset_chars=piece["next_offset"],
            max_chars=100000,
        )
        self.assertEqual(piece["content"] + rest["content"], self.zip_entries["notes/a.txt"])
        self.assertTrue(rest["eof"])

        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("bundle.zip", member="nope.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("bundle.zip", member="data.bin")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("chunk.txt", member="notes/a.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("bundle.zip", member="")

    def test_unsupported_and_invalid_reads(self):
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("plain.pdf")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("binary.bin")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("docs")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("missing.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("chunk.txt", max_chars=0)
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("chunk.txt", max_chars=100001)
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("chunk.txt", offset_chars=-1)
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("chunk.txt", max_chars="abc")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("")

        bad_docx = os.path.join(self.root, "broken.docx")
        with open(bad_docx, "wb") as handle:
            handle.write(b"this is not a zip")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("broken.docx")


class ReadFileDecompressErrorTests(FileToolTestCase):
    def test_corrupt_deflate_streams_raise_clean_errors(self):
        bad_zip = os.path.join(self.root, "corrupt.zip")
        make_zip(
            bad_zip,
            {"notes/a.txt": "压缩数据会被破坏 " * 40, "ok.txt": "fine text"},
        )
        corrupt_zip_member_data(bad_zip, "notes/a.txt")
        # Fixture sanity check: raw member reading really raises zlib.error.
        with zipfile.ZipFile(bad_zip) as zf:
            with self.assertRaises(zlib.error):
                with zf.open("notes/a.txt") as handle:
                    handle.read()

        with self.assertRaises(sp.SpanPawError) as ctx:
            self.app.read_file("corrupt.zip", member="notes/a.txt")
        self.assertIn("notes/a.txt", str(ctx.exception))
        self.assertNotIn("Traceback", str(ctx.exception))
        # Listing entries does not decompress, so it still works.
        listing = self.app.read_file("corrupt.zip")
        self.assertIn("notes/a.txt", listing["content"])
        # An intact member in the same archive is still readable.
        self.assertEqual(
            self.app.read_file("corrupt.zip", member="ok.txt")["content"],
            "fine text",
        )

        bad_docx = os.path.join(self.root, "corrupt.docx")
        make_docx(bad_docx, [(None, "损坏的文档正文 " * 40)])
        corrupt_zip_member_data(bad_docx, "word/document.xml")
        with zipfile.ZipFile(bad_docx) as zf:
            with self.assertRaises(zlib.error):
                zf.read("word/document.xml")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("corrupt.docx")
        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("corrupt.docx")

        bad_xlsx = os.path.join(self.root, "corrupt.xlsx")
        make_xlsx(bad_xlsx, ["销量"], [("数据", "A1:A1", [("A1", "s", "0")])])
        corrupt_zip_member_data(bad_xlsx, "xl/worksheets/sheet1.xml")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("corrupt.xlsx")
        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("corrupt.xlsx")

    def test_zip_member_strict_utf8_binary_detection(self):
        weird = os.path.join(self.root, "weird.zip")
        make_zip(
            weird,
            {
                # No NUL byte, but not valid UTF-8: must be rejected as binary.
                "weird.txt": bytes([0xFF, 0xFE, 0xFD, 0xFC, 0xFB]),
                "nul.txt": b"abc\x00def",
                "good.txt": "正常 UTF-8 文本 ✓".encode("utf-8"),
                "bom.txt": b"\xef\xbb\xbfBOM \xe6\x96\x87\xe6\x9c\xac",
            },
        )
        self.assertEqual(
            self.app.read_file("weird.zip", member="good.txt")["content"],
            "正常 UTF-8 文本 ✓",
        )
        self.assertEqual(
            self.app.read_file("weird.zip", member="bom.txt")["content"],
            "BOM 文本",
        )
        for member in ("weird.txt", "nul.txt"):
            with self.subTest(member=member):
                with self.assertRaises(sp.SpanPawError) as ctx:
                    self.app.read_file("weird.zip", member=member)
                message = str(ctx.exception)
                self.assertTrue(
                    "binary" in message or "UTF-8" in message,
                    f"unexpected error message: {message}",
                )
                self.assertIn(member, message)


class SearchFilesTests(FileToolTestCase):
    def test_search_plain_files_case_insensitive_and_skips(self):
        result = self.app.search_files("budget")
        self.assertEqual(result["query"], "budget")
        self.assertEqual(result["root"], ".")
        self.assertEqual(result["count"], len(result["results"]))
        self.assertFalse(result["truncated"])
        self.assertGreater(result["scanned_files"], 0)

        paths = {hit["path"] for hit in result["results"]}
        self.assertEqual(
            paths,
            {
                "docs/notes.txt",
                "src/app.py",
                "data/config.json",
                "deck.pptx",
            },
        )
        for forbidden in (
            ".git/config",
            "node_modules/pkg/index.js",
            "__pycache__/cache.txt",
            "venv/lib.txt",
            "escape_link.txt",
            "outside.txt",
        ):
            self.assertNotIn(forbidden, paths)
        for hit in result["results"]:
            self.assertEqual(set(hit), {"path", "locator", "snippet"})
            self.assertIn("budget", hit["snippet"].lower())

        notes_hits = [hit for hit in result["results"] if hit["path"] == "docs/notes.txt"]
        self.assertEqual([hit["locator"] for hit in notes_hits], ["line 2"])
        self.assertIn("Budget", notes_hits[0]["snippet"])

        app_hits = [hit for hit in result["results"] if hit["path"] == "src/app.py"]
        self.assertEqual([hit["locator"] for hit in app_hits], ["line 4"])

        # Case-insensitive matching, one result per matching line.
        alpha = self.app.search_files("ALPHA")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in alpha["results"]],
            [("docs/notes.txt", "line 1"), ("docs/notes.txt", "line 3")],
        )

        # No matches -> empty result list, still scanned some files.
        none = self.app.search_files("zzzz-not-present-anywhere")
        self.assertEqual(none["results"], [])
        self.assertEqual(none["count"], 0)
        self.assertFalse(none["truncated"])
        self.assertGreater(none["scanned_files"], 0)

    def test_search_office_formats_with_locators(self):
        # docx: paragraph locators.
        docx_hits = self.app.search_files("预算", glob="*.docx")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in docx_hits["results"]],
            [
                ("report.docx", "paragraph 1"),
                ("report.docx", "paragraph 2"),
                ("report.docx", "paragraph 5"),
            ],
        )
        self.assertTrue(all("预算" in hit["snippet"] for hit in docx_hits["results"]))

        milestone = self.app.search_files("里程碑")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in milestone["results"]],
            [("report.docx", "paragraph 3")],
        )

        # xlsx: sheet!cell locators, including sheet names with Chinese.
        xlsx_hits = self.app.search_files("销量", glob="*.xlsx")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in xlsx_hits["results"]],
            [("budget.xlsx", "sheet 预算!B1")],
        )
        engineer = self.app.search_files("工程师")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in engineer["results"]],
            [("budget.xlsx", "sheet 人员!B1")],
        )
        number = self.app.search_files("10", glob="*.xlsx")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in number["results"]],
            [("budget.xlsx", "sheet 预算!B2")],
        )

        # pptx: slide locators.
        slide_hits = self.app.search_files("渠道")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in slide_hits["results"]],
            [("deck.pptx", "slide 2, paragraph 2")],
        )
        self.assertIn("扩大渠道覆盖", slide_hits["results"][0]["snippet"])
        quarter = self.app.search_files("next QUARTER", glob="*.pptx")
        self.assertEqual(len(quarter["results"]), 1)
        self.assertTrue(quarter["results"][0]["locator"].startswith("slide 2"))

        # Combined Chinese query over all formats: docx + pptx.
        combined = self.app.search_files("预算")
        combined_paths = {hit["path"] for hit in combined["results"]}
        self.assertEqual(combined_paths, {"report.docx", "deck.pptx"})
        slide_only = [hit for hit in combined["results"] if hit["path"] == "deck.pptx"]
        self.assertEqual(slide_only[0]["locator"], "slide 1, paragraph 3")

    def test_search_root_glob_limits_and_snippets(self):
        in_docs = self.app.search_files("budget", root="docs")
        self.assertEqual(in_docs["root"], "docs")
        self.assertEqual(
            [hit["path"] for hit in in_docs["results"]], ["docs/notes.txt"]
        )

        only_py = self.app.search_files("budget", glob="*.py")
        self.assertEqual([hit["path"] for hit in only_py["results"]], ["src/app.py"])

        only_md = self.app.search_files("budget", glob="*.md")
        self.assertEqual(only_md["results"], [])

        limited = self.app.search_files("budget", max_results=1)
        self.assertEqual(limited["count"], 1)
        self.assertTrue(limited["truncated"])
        self.assertEqual(limited["results"][0]["path"], "data/config.json")

        exact = self.app.search_files("Budget", context_chars=0)
        self.assertTrue(exact["results"])
        for hit in exact["results"]:
            self.assertEqual(hit["snippet"].lower(), "budget")

        small = self.app.search_files("budget", context_chars=10)
        for hit in small["results"]:
            self.assertLessEqual(len(hit["snippet"]), len("budget") + 10 + 2)
            self.assertIn("budget", hit["snippet"].lower())

        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("")
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("   ")
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files(123)
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("budget", max_results=0)
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("budget", max_results=201)
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("budget", context_chars=-1)
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("budget", context_chars=1001)
        with self.assertRaises(sp.SpanPawError):
            self.app.search_files("budget", glob=42)


    def test_search_skips_corrupt_office_files_and_counts_them(self):
        baseline = self.app.search_files("alpha")
        self.assertEqual(
            [(hit["path"], hit["locator"]) for hit in baseline["results"]],
            [("docs/notes.txt", "line 1"), ("docs/notes.txt", "line 3")],
        )

        bad_docx = os.path.join(self.root, "corrupt.docx")
        make_docx(bad_docx, [(None, "alpha 损坏文档 " * 40)])
        corrupt_zip_member_data(bad_docx, "word/document.xml")
        bad_xlsx = os.path.join(self.root, "corrupt.xlsx")
        make_xlsx(bad_xlsx, ["alpha 损坏表格"], [("数据", "A1:A1", [("A1", "s", "0")])])
        corrupt_zip_member_data(bad_xlsx, "xl/worksheets/sheet1.xml")

        after = self.app.search_files("alpha")
        self.assertEqual(after["results"], baseline["results"])
        self.assertEqual(after["skipped_files"], baseline["skipped_files"] + 2)
        self.assertFalse(after["truncated"])
        self.assertNotIn(
            "corrupt.docx", {hit["path"] for hit in after["results"]}
        )


class OutlineAndArchiveTests(FileToolTestCase):
    def test_outline_text_and_markdown(self):
        md = self.app.outline_file("docs/readme.md")
        self.assertEqual(md["type"], "markdown")
        self.assertEqual(md["lines"], 5)
        self.assertEqual(md["chars"], len("" "# SpanPaw 指南\n\nSpanPaw 是一个只读的本地文件工具。\n## 搜索\n支持跨文件搜索。\n"))
        self.assertEqual(
            md["headings"],
            [
                {"line": 1, "level": 1, "text": "SpanPaw 指南"},
                {"line": 4, "level": 2, "text": "搜索"},
            ],
        )

        # Fenced code blocks are ignored; setext headings are recognized.
        extra = self.app.outline_file("docs/extra.md")
        self.assertEqual(extra["type"], "markdown")
        self.assertEqual(
            extra["headings"],
            [
                {"line": 1, "level": 1, "text": "真正标题"},
                {"line": 7, "level": 1, "text": "Setext 标题"},
            ],
        )

        txt = self.app.outline_file("docs/notes.txt")
        self.assertEqual(txt["type"], "text")
        self.assertEqual(txt["lines"], 3)
        self.assertEqual(txt["headings"], [])

        empty = self.app.outline_file("empty.txt")
        self.assertEqual(empty["lines"], 0)
        self.assertEqual(empty["chars"], 0)

    def test_outline_office_and_zip(self):
        docx = self.app.outline_file("report.docx")
        self.assertEqual(docx["type"], "docx")
        self.assertEqual(docx["paragraphs"], 5)
        self.assertEqual(
            [(h["paragraph"], h["level"], h["text"]) for h in docx["headings"]],
            [(1, 1, "项目预算报告"), (3, 2, "里程碑")],
        )
        self.assertEqual(docx["headings"][0]["style"], "Heading1")
        self.assertEqual(docx["tables"], 0)

        xlsx = self.app.outline_file("budget.xlsx")
        self.assertEqual(xlsx["type"], "xlsx")
        self.assertEqual(xlsx["sheet_count"], 2)
        self.assertEqual(
            xlsx["sheets"],
            [
                {"name": "预算", "rows": 2, "cols": 2},
                {"name": "人员", "rows": 1, "cols": 2},
            ],
        )

        pptx = self.app.outline_file("deck.pptx")
        self.assertEqual(pptx["type"], "pptx")
        self.assertEqual(pptx["slide_count"], 2)
        self.assertEqual(
            pptx["slides"],
            [
                {"index": 1, "title": "季度回顾"},
                {"index": 2, "title": "下一步计划"},
            ],
        )

        zip_outline = self.app.outline_file("bundle.zip")
        self.assertEqual(zip_outline["type"], "zip")
        self.assertEqual(
            [entry["name"] for entry in zip_outline["entries"]],
            list(self.zip_entries),
        )
        self.assertEqual(zip_outline["count"], len(self.zip_entries))

        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("plain.pdf")
        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("binary.bin")
        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("missing.md")
        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("docs")

    def test_archive_list(self):
        result = self.app.archive_list("bundle.zip")
        self.assertEqual(result["path"], "bundle.zip")
        self.assertEqual(result["count"], len(self.zip_entries))
        self.assertEqual(
            [entry["name"] for entry in result["entries"]], list(self.zip_entries)
        )
        sizes = {entry["name"]: entry["size"] for entry in result["entries"]}
        for name, content in self.zip_entries.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            self.assertEqual(sizes[name], len(raw))

        # Office files are zip containers too; listing them exposes members.
        docx_entries = self.app.archive_list("report.docx")
        self.assertIn("word/document.xml", [entry["name"] for entry in docx_entries["entries"]])

        # Nothing was extracted next to the archive.
        self.assertFalse(os.path.exists(os.path.join(self.root, "notes")))

        with self.assertRaises(sp.SpanPawError):
            self.app.archive_list("docs/notes.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.archive_list("missing.zip")
        with self.assertRaises(sp.SpanPawError):
            self.app.archive_list("docs")


class JailAndReadOnlyTests(FileToolTestCase):
    def test_escape_attempts_are_rejected(self):
        rejected_paths = [
            "../outside.txt",
            os.path.join(self.base, "outside.txt"),
            "docs/../../outside.txt",
            "../root-evil/secret.txt",  # sibling with the same prefix as root
            os.path.join(self.base, "root-evil", "secret.txt"),
        ]
        for path in rejected_paths:
            with self.subTest(path=path):
                with self.assertRaises(sp.SpanPawError) as ctx:
                    self.app.read_file(path)
                self.assertIn("escapes", str(ctx.exception))

        for bad_root in ("..", self.base, "../root-evil", "/"):
            with self.subTest(root=bad_root):
                with self.assertRaises(sp.SpanPawError):
                    self.app.list_files(root=bad_root)
                with self.assertRaises(sp.SpanPawError):
                    self.app.search_files("budget", root=bad_root)

        with self.assertRaises(sp.SpanPawError):
            self.app.outline_file("../outside.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.archive_list("../outside.txt")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("")
        with self.assertRaises(sp.SpanPawError):
            self.app.read_file("docs/\x00bad")

        if self.symlink_ok:
            with self.assertRaises(sp.SpanPawError):
                self.app.read_file("escape_link.txt")
            with self.assertRaises(sp.SpanPawError):
                self.app.read_file("escape_dir/secret.txt")
            # Walking never follows symlinks, so the escape target is invisible.
            listing = self.app.list_files(limit=1000)
            self.assertFalse(
                any("escape" in entry["path"] for entry in listing["files"])
            )
            found = self.app.search_files("SECRET")
            self.assertNotIn("escape_link.txt", [hit["path"] for hit in found["results"]])

    def test_tools_do_not_modify_anything(self):
        before = snapshot_tree(self.base)
        self.app.list_files(limit=1000)
        self.app.read_file("chunk.txt", max_chars=20)
        self.app.read_file("report.docx")
        self.app.read_file("budget.xlsx")
        self.app.read_file("deck.pptx")
        self.app.read_file("bundle.zip")
        self.app.read_file("bundle.zip", member="notes/a.txt")
        self.app.search_files("budget")
        self.app.outline_file("report.docx")
        self.app.outline_file("budget.xlsx")
        self.app.outline_file("deck.pptx")
        self.app.archive_list("bundle.zip")
        after = snapshot_tree(self.base)
        self.assertEqual(before, after)

    def test_application_root_validation(self):
        with self.assertRaises(sp.SpanPawError):
            sp.SpanPaw(os.path.join(self.base, "does-not-exist"))
        with self.assertRaises(sp.SpanPawError):
            sp.SpanPaw(os.path.join(self.root, "chunk.txt"))
        app = sp.SpanPaw(self.root)
        self.assertEqual(os.path.realpath(app.root), self.root)


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        self.root, self.hello_text, self.outside = build_mini_root(self.base)

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(["--root", self.root, "serve"])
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
            result = init["result"]
            self.assertEqual(result["protocolVersion"], "2025-03-26")
            self.assertIn("tools", result["capabilities"])
            self.assertEqual(result["serverInfo"]["name"], "spanpaw-lite")
            self.assertIn("version", result["serverInfo"])
            self.assertIn("instructions", result)

            # notifications/initialized gets no reply; next reply is id 2.
            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertEqual(
                set(tools),
                {"list_files", "read_file", "search_files", "outline_file", "archive_list"},
            )
            for tool in tools.values():
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertTrue(tool["description"])
            self.assertEqual(tools["read_file"]["inputSchema"]["required"], ["path"])
            self.assertEqual(tools["search_files"]["inputSchema"]["required"], ["query"])
            self.assertEqual(tools["outline_file"]["inputSchema"]["required"], ["path"])
            self.assertEqual(tools["archive_list"]["inputSchema"]["required"], ["path"])

            # list_files via tools/call
            listed_files = client.call_tool(3, "list_files", {})
            self.assertNotIn("isError", listed_files)
            files = json.loads(listed_files["content"][0]["text"])
            paths = {entry["path"] for entry in files["files"]}
            self.assertIn("docs/hello.txt", paths)
            self.assertIn("word.docx", paths)
            self.assertNotIn(".git/config", paths)
            self.assertEqual(files["count"], len(files["files"]))

            # read_file chunk 1, then continue with next_offset.
            first = client.call_tool(
                4, "read_file", {"path": "docs/hello.txt", "max_chars": 10}
            )
            self.assertNotIn("isError", first)
            page1 = json.loads(first["content"][0]["text"])
            self.assertEqual(page1["content"], self.hello_text[:10])
            self.assertEqual(page1["total_chars"], len(self.hello_text))
            self.assertEqual(page1["next_offset"], 10)
            self.assertFalse(page1["eof"])
            self.assertEqual(page1["path"], "docs/hello.txt")

            second = client.call_tool(
                5,
                "read_file",
                {
                    "path": "docs/hello.txt",
                    "offset_chars": page1["next_offset"],
                    "max_chars": 5000,
                },
            )
            page2 = json.loads(second["content"][0]["text"])
            self.assertEqual(page1["content"] + page2["content"], self.hello_text)
            self.assertTrue(page2["eof"])
            self.assertEqual(page2["next_offset"], len(self.hello_text))

            # Office read through the MCP surface.
            xlsx = client.call_tool(6, "read_file", {"path": "sheet.xlsx"})
            xlsx_page = json.loads(xlsx["content"][0]["text"])
            self.assertEqual(xlsx_page["type"], "xlsx")
            self.assertIn("## Sheet: 数据", xlsx_page["content"])
            self.assertIn("销量", xlsx_page["content"])

            # search_files via tools/call
            searched = client.call_tool(7, "search_files", {"query": "ALPHA"})
            self.assertNotIn("isError", searched)
            hits = json.loads(searched["content"][0]["text"])
            self.assertEqual(
                [(hit["path"], hit["locator"]) for hit in hits["results"]],
                [("docs/note.md", "line 2")],
            )
            self.assertIn("alpha", hits["results"][0]["snippet"].lower())

            # outline_file and archive_list via tools/call
            outlined = client.call_tool(8, "outline_file", {"path": "docs/note.md"})
            outline = json.loads(outlined["content"][0]["text"])
            self.assertEqual(outline["type"], "markdown")
            self.assertEqual(outline["headings"][0]["text"], "标题")

            archived = client.call_tool(9, "archive_list", {"path": "arch.zip"})
            archive = json.loads(archived["content"][0]["text"])
            self.assertEqual(
                [entry["name"] for entry in archive["entries"]],
                ["notes/a.txt", "empty.txt", "data.bin"],
            )

            # Tool errors -> isError: true with a text explanation.
            escape = client.call_tool(10, "read_file", {"path": "../outside.txt"})
            self.assertTrue(escape["isError"])
            self.assertIn("Error:", escape["content"][0]["text"])
            self.assertIn("escapes", escape["content"][0]["text"])

            missing = client.call_tool(11, "read_file", {"path": "missing.txt"})
            self.assertTrue(missing["isError"])
            missing_arg = client.call_tool(12, "read_file", {})
            self.assertTrue(missing_arg["isError"])
            unknown_tool = client.call_tool(13, "no_such_tool", {})
            self.assertTrue(unknown_tool["isError"])
            self.assertIn("unknown tool", unknown_tool["content"][0]["text"])
            bad_query = client.call_tool(14, "search_files", {"query": "  "})
            self.assertTrue(bad_query["isError"])
            pdf_error = client.call_tool(15, "read_file", {"path": "arch.zip", "member": "data.bin"})
            self.assertTrue(pdf_error["isError"])

            # ping + protocol-level errors
            ping = client.request(16, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(17, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            client.send_raw("{not valid json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            invalid_params = client.request(
                18, "tools/call", {"name": "read_file", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)

            still_alive = client.request(19, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        # The server never wrote to the served tree.
        self.assertFalse(os.path.exists(os.path.join(self.root, ".spanpaw")))
        self.assertNotIn("OUTSIDE SECRET", json.dumps(files, ensure_ascii=False))

    def test_mcp_default_root_is_cwd_and_bad_root_fails(self):
        client = McpProcess(["serve"], cwd=self.root)
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            listed = client.call_tool(2, "list_files", {})
            files = json.loads(listed["content"][0]["text"])
            self.assertIn("docs/hello.txt", {entry["path"] for entry in files["files"]})
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

        # A missing or non-directory --root fails at startup on stderr only.
        for bad_root in (
            os.path.join(self.base, "missing"),
            os.path.join(self.root, "docs", "hello.txt"),
        ):
            with self.subTest(root=bad_root):
                completed = subprocess.run(
                    [sys.executable, str(SCRIPT), "--root", bad_root, "serve"],
                    cwd=self.base,
                    input="",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                )
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("Error:", completed.stderr)


    def test_mcp_corrupt_deflate_and_binary_member_handling(self):
        baseline = sp.SpanPaw(self.root).search_files("alpha")

        bad_docx = os.path.join(self.root, "corrupt.docx")
        make_docx(bad_docx, [(None, "alpha 损坏文档 " * 40)])
        corrupt_zip_member_data(bad_docx, "word/document.xml")
        bad_xlsx = os.path.join(self.root, "corrupt.xlsx")
        make_xlsx(
            bad_xlsx, ["alpha 损坏表格"], [("数据", "A1:A1", [("A1", "s", "0")])]
        )
        corrupt_zip_member_data(bad_xlsx, "xl/worksheets/sheet1.xml")
        bad_zip = os.path.join(self.root, "corrupt.zip")
        make_zip(bad_zip, {"notes/a.txt": "corrupt stream data " * 40})
        corrupt_zip_member_data(bad_zip, "notes/a.txt")
        weird_zip = os.path.join(self.root, "weird.zip")
        make_zip(
            weird_zip,
            {
                "weird.txt": bytes([0xFF, 0xFE, 0xFD, 0xFC, 0xFB]),
                "ok.txt": "zip text OK",
            },
        )

        client = McpProcess(["--root", self.root, "serve"])
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")

            # read_file / outline_file on damaged files -> isError: true.
            error_calls = [
                (2, "read_file", {"path": "corrupt.docx"}),
                (3, "read_file", {"path": "corrupt.xlsx"}),
                (4, "read_file", {"path": "corrupt.zip", "member": "notes/a.txt"}),
                (5, "outline_file", {"path": "corrupt.docx"}),
                (6, "outline_file", {"path": "corrupt.xlsx"}),
                (7, "read_file", {"path": "weird.zip", "member": "weird.txt"}),
            ]
            for request_id, tool, arguments in error_calls:
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    message = result["content"][0]["text"]
                    self.assertIn("Error:", message)
                    self.assertNotIn("Traceback", message)
            weird_error = client.call_tool(
                8, "read_file", {"path": "weird.zip", "member": "weird.txt"}
            )
            self.assertIn("UTF-8", weird_error["content"][0]["text"])
            self.assertIn("weird.txt", weird_error["content"][0]["text"])

            # Valid text member in the same zip still reads.
            ok_member = client.call_tool(
                9, "read_file", {"path": "weird.zip", "member": "ok.txt"}
            )
            self.assertNotIn("isError", ok_member)
            self.assertEqual(
                json.loads(ok_member["content"][0]["text"])["content"], "zip text OK"
            )

            # search_files does NOT fail as a whole: it skips the damaged
            # office files and counts them in skipped_files.
            searched = client.call_tool(10, "search_files", {"query": "alpha"})
            self.assertNotIn("isError", searched)
            after = json.loads(searched["content"][0]["text"])
            self.assertEqual(after["results"], baseline["results"])
            # +1 corrupt.docx, +1 corrupt.xlsx, +2 zip archives (corrupt.zip, weird.zip)
            self.assertEqual(after["skipped_files"], baseline["skipped_files"] + 4)
            self.assertFalse(after["truncated"])

            # Server is still healthy after all those failures.
            ping = client.request(11, "ping")
            self.assertEqual(ping["result"], {})
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = self.tmp.name
        self.root, self.hello_text, self.outside = build_mini_root(self.base)

    def _run(self, args, cwd=None):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            cwd=str(cwd) if cwd else self.base,
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
        )

    def test_cli_subcommands(self):
        listed = self._run(["--root", self.root, "list"])
        self.assertEqual(listed.returncode, 0, listed.stderr)
        listing = json.loads(listed.stdout)
        paths = {entry["path"] for entry in listing["files"]}
        self.assertIn("docs/hello.txt", paths)
        self.assertIn("sheet.xlsx", paths)
        self.assertNotIn(".git/config", paths)
        self.assertEqual(listing["root"], ".")

        # --root after the subcommand, positional subdir, and glob.
        sub = self._run(["list", "docs", "--glob", "*.md", "--root", self.root])
        self.assertEqual(sub.returncode, 0, sub.stderr)
        sub_listing = json.loads(sub.stdout)
        self.assertEqual(sub_listing["root"], "docs")
        self.assertEqual(
            [entry["path"] for entry in sub_listing["files"]], ["docs/note.md"]
        )

        # Chunked CLI read reassembles the whole file.
        first = self._run(["read", "docs/hello.txt", "--max-chars", "17", "--root", self.root])
        self.assertEqual(first.returncode, 0, first.stderr)
        page1 = json.loads(first.stdout)
        self.assertEqual(page1["content"], self.hello_text[:17])
        self.assertFalse(page1["eof"])
        second = self._run(
            [
                "read", "docs/hello.txt",
                "--offset-chars", str(page1["next_offset"]),
                "--root", self.root,
            ]
        )
        page2 = json.loads(second.stdout)
        self.assertEqual(page1["content"] + page2["content"], self.hello_text)
        self.assertTrue(page2["eof"])

        # Zip member read.
        member = self._run(["read", "arch.zip", "--member", "notes/a.txt", "--root", self.root])
        self.assertEqual(member.returncode, 0, member.stderr)
        self.assertEqual(json.loads(member.stdout)["content"], "archive member text\n")

        # Search with limits.
        searched = self._run(
            ["search", "alpha", "--max-results", "1", "--context-chars", "10", "--root", self.root]
        )
        self.assertEqual(searched.returncode, 0, searched.stderr)
        search = json.loads(searched.stdout)
        self.assertEqual(search["count"], 1)
        self.assertFalse(search["truncated"])
        self.assertTrue(search["results"][0]["path"].startswith("docs/"))
        self.assertIn("alpha", search["results"][0]["snippet"].lower())

        # Outline + archive.
        outlined = self._run(["--root", self.root, "outline", "docs/note.md"])
        self.assertEqual(outlined.returncode, 0, outlined.stderr)
        outline = json.loads(outlined.stdout)
        self.assertEqual(outline["headings"][0]["text"], "标题")

        archived = self._run(["--root", self.root, "archive", "arch.zip"])
        self.assertEqual(archived.returncode, 0, archived.stderr)
        self.assertEqual(
            [entry["name"] for entry in json.loads(archived.stdout)["entries"]],
            ["notes/a.txt", "empty.txt", "data.bin"],
        )

    def test_cli_default_root_errors_and_read_only(self):
        # Default root is the current working directory.
        listed = self._run(["list"], cwd=self.root)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn(
            "docs/hello.txt",
            {entry["path"] for entry in json.loads(listed.stdout)["files"]},
        )

        # Escape attempts fail with exit code 2, stderr only, stdout empty.
        for args in (
            ["--root", self.root, "read", "../outside.txt"],
            ["--root", self.root, "read", os.path.join(self.base, "outside.txt")],
            ["--root", self.root, "read", "missing.txt"],
            ["--root", self.root, "read", "docs/hello.txt", "--max-chars", "0"],
            ["--root", self.root, "search", "alpha", ".."],
            ["--root", self.root, "outline", "../outside.txt"],
            ["--root", self.root, "archive", "docs/hello.txt"],
            ["--root", os.path.join(self.base, "missing"), "list"],
            ["--root", os.path.join(self.root, "docs", "hello.txt"), "list"],
        ):
            with self.subTest(args=args):
                bad = self._run(args)
                self.assertEqual(bad.returncode, 2)
                self.assertEqual(bad.stdout, "")
                self.assertIn("Error:", bad.stderr)

        before = snapshot_tree(self.root)
        self._run(["--root", self.root, "search", "alpha"])
        self._run(["--root", self.root, "read", "word.docx"])
        self._run(["--root", self.root, "outline", "sheet.xlsx"])
        self.assertEqual(before, snapshot_tree(self.root))

    def test_cli_handles_corrupt_deflate_without_traceback(self):
        baseline = sp.SpanPaw(self.root).search_files("alpha")
        bad_docx = os.path.join(self.root, "corrupt.docx")
        make_docx(bad_docx, [(None, "alpha 损坏文档 " * 40)])
        corrupt_zip_member_data(bad_docx, "word/document.xml")
        bad_zip = os.path.join(self.root, "corrupt.zip")
        make_zip(bad_zip, {"notes/a.txt": "corrupt stream data " * 40})
        corrupt_zip_member_data(bad_zip, "notes/a.txt")
        weird_zip = os.path.join(self.root, "weird.zip")
        make_zip(
            weird_zip,
            {"weird.txt": bytes([0xFF, 0xFE, 0xFD, 0xFC, 0xFB])},
        )

        # read / outline: clean Error line, exit code 2, no traceback.
        for args in (
            ["--root", self.root, "read", "corrupt.docx"],
            ["--root", self.root, "read", "corrupt.zip", "--member", "notes/a.txt"],
            ["--root", self.root, "read", "weird.zip", "--member", "weird.txt"],
            ["--root", self.root, "outline", "corrupt.docx"],
        ):
            with self.subTest(args=args):
                completed = self._run(args)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("Error:", completed.stderr)
                self.assertNotIn("Traceback", completed.stderr)

        # search: still succeeds and reports the damaged docx as skipped.
        searched = self._run(["--root", self.root, "search", "alpha"])
        self.assertEqual(searched.returncode, 0, searched.stderr)
        self.assertEqual(searched.stderr, "")
        self.assertNotIn("Traceback", searched.stderr)
        after = json.loads(searched.stdout)
        self.assertEqual(after["results"], baseline["results"])
        self.assertFalse(after["truncated"])
        # +1 corrupt.docx, +2 zip archives (corrupt.zip, weird.zip).
        self.assertEqual(after["skipped_files"], baseline["skipped_files"] + 3)
        self.assertNotIn("corrupt.docx", {hit["path"] for hit in after["results"]})


if __name__ == "__main__":
    unittest.main()
