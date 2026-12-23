"""Tests for agent_memory_lite (standard-library unittest only).

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agent_memory_lite as aml  # noqa: E402

SCRIPT = ROOT / "agent_memory_lite.py"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


class McpProcess:
    """Tiny blocking client for the newline-delimited JSON-RPC stdio server."""

    def __init__(self, args, env=None, cwd=None):
        run_env = os.environ.copy()
        run_env.pop("AGENT_MEMORY_DB", None)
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
            stderr = self.proc.stderr.read()
            raise AssertionError(f"server closed stdout unexpectedly; stderr={stderr!r}")
        # Every line on stdout must be a single JSON-RPC message.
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


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")
        self.store = aml.MemoryStore(self.db_path)
        self.addCleanup(self.store.close)

    # -- basic remember / recall ------------------------------------------

    def test_remember_and_recall_chinese(self):
        stored = self.store.remember(
            "用户喜欢喝绿茶，尤其是龙井",
            tags=["偏好", "饮食"],
            topic="饮食",
            importance=4,
            source="对话",
        )
        self.assertIsInstance(stored["id"], int)
        self.assertEqual(stored["text"], "用户喜欢喝绿茶，尤其是龙井")
        self.assertEqual(stored["tags"], ["偏好", "饮食"])
        self.assertEqual(stored["topic"], "饮食")
        self.assertEqual(stored["importance"], 4)
        self.assertEqual(stored["source"], "对话")
        self.assertIsNone(stored["valid_until"])
        self.assertIsNone(stored["superseded_by"])
        self.assertIsNone(stored["deleted_at"])
        self.assertRegex(stored["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(stored["created_at"], stored["updated_at"])

        # Natural Chinese question recalls the memory lexically.
        hits = self.store.recall("喜欢喝什么茶")
        self.assertEqual([hit["id"] for hit in hits], [stored["id"]])
        self.assertGreater(hits[0]["score"], 0)

        # A different Chinese keyword still matches.
        hits = self.store.recall("龙井")
        self.assertEqual([hit["id"] for hit in hits], [stored["id"]])

        # Unrelated Chinese query returns nothing.
        self.assertEqual(self.store.recall("火星殖民计划"), [])

        # Empty / missing query lists all active memories.
        self.assertEqual(len(self.store.recall()), 1)
        self.assertEqual(len(self.store.recall("")), 1)
        self.assertEqual(self.store.recall(limit=1)[0]["score"], 0)

        # ASCII lexical matching is case-insensitive and whole-word based.
        self.store.remember("Deploy the server on Friday", tags=["ops"])
        self.assertEqual(len(self.store.recall("server friday")), 1)
        self.assertEqual(self.store.recall("serv"), [])

    def test_relevance_beats_importance_but_importance_breaks_ties(self):
        broad = self.store.remember("绿茶不错", importance=5)
        specific = self.store.remember(
            "用户喜欢喝绿茶，尤其是龙井，每天早上都泡一杯", importance=1
        )
        hits = self.store.recall("绿茶 龙井")
        self.assertEqual([hit["id"] for hit in hits], [specific["id"], broad["id"]])
        self.assertGreater(hits[0]["score"], hits[1]["score"])

    def test_tags_filter(self):
        project = self.store.remember(
            "项目周会定在周五下午", tags=["工作", "周会"], importance=2
        )
        sports = self.store.remember("周末去打球", tags=["运动"], importance=4)
        notes = self.store.remember("周会纪要要发邮件", tags=["工作"], importance=4)

        work = self.store.recall(tags=["工作"])
        self.assertEqual({hit["id"] for hit in work}, {project["id"], notes["id"]})
        self.assertNotIn(sports["id"], {hit["id"] for hit in work})

        # Tags combine with AND semantics.
        only_project = self.store.recall(tags=["工作", "周会"])
        self.assertEqual([hit["id"] for hit in only_project], [project["id"]])

        # Tag filter + query, ordered by importance (same relevance).
        combined = self.store.recall("周会", tags=["工作"])
        self.assertEqual(
            [hit["id"] for hit in combined], [notes["id"], project["id"]]
        )

        self.assertEqual(self.store.recall(tags=["不存在"]), [])

        # Tags are normalized to lowercase and deduplicated.
        mixed = self.store.remember("Use the cache", tags=["Work", "WORK", " ops "])
        self.assertEqual(mixed["tags"], ["work", "ops"])
        self.assertEqual(
            [hit["id"] for hit in self.store.recall(tags=["WORK"])], [mixed["id"]]
        )

    def test_importance_and_time_ordering(self):
        high = self.store.remember("周会安排在周五下午", importance=5)
        middle_new = self.store.remember("周会安排在周五下午", importance=3)
        middle_old = self.store.remember("周会安排在周五下午", importance=3)
        low = self.store.remember("周会安排在周五下午", importance=2)
        # Backdate middle_old so recency is deterministic (no sleeping).
        with self.store.conn:
            self.store.conn.execute(
                "UPDATE memories SET created_at = ? WHERE id = ?",
                ("2020-01-01T00:00:00Z", middle_old["id"]),
            )
        hits = self.store.recall("周会", limit=10)
        self.assertEqual(
            [hit["id"] for hit in hits],
            [high["id"], middle_new["id"], middle_old["id"], low["id"]],
        )
        # Without a query, ordering is importance then recency.
        hits_all = self.store.recall(limit=3)
        self.assertEqual(
            [hit["id"] for hit in hits_all],
            [high["id"], middle_new["id"], middle_old["id"]],
        )

    # -- temporal fields ---------------------------------------------------

    def test_valid_until_expiry(self):
        now = datetime.now(timezone.utc)
        past = iso(now - timedelta(hours=1))
        future = iso(now + timedelta(days=1))

        expired = self.store.remember("过期记忆：旧地址是A", valid_until=past)
        active = self.store.remember("未来有效：新地址是B", valid_until=future)
        forever = self.store.remember("永久有效：电话是C")
        self.assertEqual(expired["valid_until"], past)
        self.assertEqual(active["valid_until"], future)
        self.assertIsNone(forever["valid_until"])

        # Expired memories are hidden by default.
        default_hits = self.store.recall("地址")
        self.assertEqual([hit["id"] for hit in default_hits], [active["id"]])
        self.assertEqual(self.store.recall("地址", limit=10)[0]["id"], active["id"])

        self.assertEqual(self.store.recall("过期记忆"), [])
        # "旧地址" still shares 地址 with the active memory, but never returns
        # the expired one.
        self.assertEqual([hit["id"] for hit in self.store.recall("旧地址")], [active["id"]])
        self.assertEqual(self.store.recall("旧"), [])

        # include_expired surfaces them.
        with_expired = self.store.recall("地址", include_expired=True, limit=10)
        self.assertEqual({hit["id"] for hit in with_expired}, {expired["id"], active["id"]})
        self.assertEqual(
            [hit["id"] for hit in self.store.recall("过期", include_expired=True)],
            [expired["id"]],
        )

        # Listing without query also hides expired memories.
        self.assertEqual(
            {hit["id"] for hit in self.store.recall(limit=10)},
            {active["id"], forever["id"]},
        )

        stats = self.store.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["active"], 2)
        self.assertEqual(stats["expired"], 1)
        self.assertEqual(stats["superseded"], 0)
        self.assertEqual(stats["deleted"], 0)

    def test_valid_until_normalization(self):
        # Offset-aware timestamps are converted to UTC.
        m1 = self.store.remember("时区测试1", valid_until="2030-01-01T08:00:00+08:00")
        self.assertEqual(m1["valid_until"], "2030-01-01T00:00:00Z")
        # Naive timestamps are treated as UTC.
        m2 = self.store.remember("时区测试2", valid_until="2030-01-01T00:00:00")
        self.assertEqual(m2["valid_until"], "2030-01-01T00:00:00Z")
        # Date-only values are midnight UTC.
        m3 = self.store.remember("时区测试3", valid_until="2030-01-01")
        self.assertEqual(m3["valid_until"], "2030-01-01T00:00:00Z")
        # Trailing Z form is accepted too.
        m4 = self.store.remember("时区测试4", valid_until="2030-01-01T00:00:00Z")
        self.assertEqual(m4["valid_until"], "2030-01-01T00:00:00Z")
        # Empty string means no expiry.
        m5 = self.store.remember("时区测试5", valid_until="   ")
        self.assertIsNone(m5["valid_until"])
        # All four future timestamp forms are still active.
        self.assertEqual(len(self.store.recall("时区测试", limit=10)), 5)

    def test_replaces_supersedes_old_memory(self):
        old = self.store.remember("我住在北京", tags=["居住"], importance=4)
        new = self.store.remember(
            "我搬到了上海", tags=["居住"], importance=4, replaces=old["id"]
        )
        self.assertEqual(new["replaces"], old["id"])

        old_after = self.store.get(old["id"])
        self.assertIsNotNone(old_after["valid_until"])
        self.assertEqual(old_after["superseded_by"], new["id"])
        self.assertEqual(old_after["deleted_at"], None)

        # Old memory is expired and no longer recalled by default.
        self.assertEqual(self.store.recall("北京"), [])
        self.assertEqual(self.store.recall("上海")[0]["id"], new["id"])
        expired_hits = self.store.recall("北京", include_expired=True)
        self.assertEqual([hit["id"] for hit in expired_hits], [old["id"]])
        self.assertEqual(expired_hits[0]["superseded_by"], new["id"])

        # The new memory is unaffected and active.
        self.assertEqual(
            [hit["id"] for hit in self.store.recall("居住", limit=10)], [new["id"]]
        )
        stats = self.store.stats()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["active"], 1)
        self.assertEqual(stats["expired"], 1)
        self.assertEqual(stats["superseded"], 1)
        self.assertEqual(stats["deleted"], 0)

        # Replacing a missing or deleted memory is an error.
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("替换不存在的记忆", replaces=99999)
        self.assertEqual(self.store.stats()["total"], 2)
        self.store.forget(new["id"])
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("替换已删除的记忆", replaces=new["id"])

    def test_replaces_does_not_extend_earlier_expiry(self):
        old = self.store.remember("旧偏好", valid_until="2020-01-01T00:00:00Z")
        new = self.store.remember("新偏好", replaces=old["id"])
        self.assertEqual(new["replaces"], old["id"])
        old_after = self.store.get(old["id"])
        self.assertEqual(old_after["valid_until"], "2020-01-01T00:00:00Z")
        self.assertEqual(old_after["superseded_by"], new["id"])

    def test_forget_soft_delete(self):
        memory = self.store.remember("临时信息：提示词是蓝色", tags=["临时"])
        result = self.store.forget(memory["id"])
        self.assertEqual(result["status"], "deleted")
        self.assertEqual(result["forgotten"], memory["id"])
        self.assertIsNotNone(result["deleted_at"])

        row = self.store.get(memory["id"])
        self.assertIsNotNone(row["deleted_at"])
        self.assertEqual(row["text"], "临时信息：提示词是蓝色")  # still on disk

        self.assertEqual(self.store.recall("蓝色"), [])
        self.assertEqual(self.store.recall("蓝色", include_expired=True), [])
        self.assertEqual(self.store.recall(tags=["临时"], include_expired=True), [])
        self.assertEqual(self.store.context("蓝色"), "")
        self.assertEqual(self.store.stats()["deleted"], 1)
        self.assertEqual(self.store.stats()["active"], 0)

        # Soft delete is idempotent and keeps the original deletion time.
        again = self.store.forget(memory["id"])
        self.assertEqual(again["status"], "already_deleted")
        self.assertEqual(again["deleted_at"], result["deleted_at"])
        self.assertEqual(self.store.get(memory["id"])["deleted_at"], result["deleted_at"])

        with self.assertRaises(aml.MemoryToolError):
            self.store.forget(99999)

    # -- context -----------------------------------------------------------

    def test_context_format_limit_and_empty(self):
        ids = []
        for index in range(5):
            memory = self.store.remember(
                f"训练计划第{index + 1}条：今天练习运球和投篮",
                tags=["训练"],
                importance=3,
            )
            ids.append(memory["id"])

        text = self.store.context("训练", limit=3, max_chars=1000)
        self.assertLessEqual(len(text), 1000)
        self.assertTrue(text.startswith("## Memory\n\n"))
        lines = [line for line in text.split("\n") if line.startswith("- ")]
        self.assertEqual(len(lines), 3)
        for line in lines:
            self.assertIn("tags: 训练", line)
            self.assertRegex(line, r"\(#\d+;")
        # Newest memory comes first among equal relevance/importance.
        self.assertTrue(lines[0].startswith("- 训练计划第5条"))
        self.assertIn(f"#{ids[-1]};", lines[0])
        # The remaining memories are excluded by limit.
        self.assertEqual(text.count("\n- "), 3)

        # No query: latest 2 memories.
        text_no_query = self.store.context(limit=2, max_chars=1000)
        self.assertEqual(text_no_query.count("\n- "), 2)

        # Empty store / no match returns an empty string.
        self.assertEqual(self.store.context("不存在的主题"), "")
        empty_store = aml.MemoryStore(os.path.join(self.tmp.name, "empty.sqlite3"))
        self.addCleanup(empty_store.close)
        self.assertEqual(empty_store.context(), "")

        # Too small for even a header + one line -> empty, never over budget.
        self.assertEqual(self.store.context(max_chars=5), "")
        tiny = self.store.context("训练", max_chars=20)
        self.assertLessEqual(len(tiny), 20)
        for max_chars in (1, 9, 10, 11, 12, 15, 30, 47):
            self.assertLessEqual(len(self.store.context("训练", max_chars=max_chars)), max_chars)

    def test_context_truncation(self):
        short = self.store.remember("短记忆：每周一训练", importance=5)
        long = self.store.remember("长记忆：" + "篮球运球投篮传球上篮防守" * 40, importance=3)
        text = self.store.context("记忆", limit=5, max_chars=100)
        self.assertLessEqual(len(text), 100)
        self.assertTrue(text.startswith("## Memory\n\n"))
        self.assertIn("短记忆", text)  # highest-importance complete entry is kept
        self.assertTrue(text.endswith("…"))
        self.assertIn(long["text"][:5], text)
        self.assertNotIn(long["text"], text)
        lines = [line for line in text.split("\n") if line.startswith("- ")]
        self.assertEqual(len(lines), 2)

        # A single very long memory is truncated to fit exactly within budget.
        only_one = self.store.context("篮球", limit=1, max_chars=60)
        self.assertLessEqual(len(only_one), 60)
        self.assertTrue(only_one.endswith("…"))
        self.assertTrue(only_one.startswith("## Memory\n\n- 长记忆"))

        # A generous budget returns the full memory without an ellipsis.
        full = self.store.context("篮球", limit=1, max_chars=5000)
        self.assertIn(long["text"], full)
        self.assertFalse(full.endswith("…"))
        self.assertNotIn(short["text"], full)

    # -- validation --------------------------------------------------------

    def test_validation_errors(self):
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("")
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("   \n\t ")
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember(123)
        for bad in (0, 6, -1, "high", 2.5, True):
            with self.assertRaises(aml.MemoryToolError):
                self.store.remember("x", importance=bad)
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("x", valid_until="not-a-date")
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("x", valid_until=123)
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("x", tags={"a": 1})
        with self.assertRaises(aml.MemoryToolError):
            self.store.remember("x", replaces=0)
        with self.assertRaises(aml.MemoryToolError):
            self.store.forget(0)
        with self.assertRaises(aml.MemoryToolError):
            self.store.forget("abc")
        with self.assertRaises(aml.MemoryToolError):
            self.store.recall(limit=0)
        with self.assertRaises(aml.MemoryToolError):
            self.store.recall(include_expired="yes")
        with self.assertRaises(aml.MemoryToolError):
            self.store.recall(query=42)
        with self.assertRaises(aml.MemoryToolError):
            self.store.context(max_chars=0)
        # Nothing was stored by any failed call.
        self.assertEqual(self.store.stats()["total"], 0)

    def test_lexical_terms(self):
        terms = aml.lexical_terms("Agent 记忆 Memory")
        self.assertEqual(terms["agent"], 2)
        self.assertEqual(terms["memory"], 2)
        self.assertEqual(terms["记"], 1)
        self.assertEqual(terms["记忆"], 2)
        self.assertEqual(terms["忆"], 1)
        self.assertEqual(aml.lexical_terms("，。！？"), {})
        self.assertEqual(aml.lexical_terms(""), {})


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "mcp.sqlite3")

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(["--db", self.db_path, "serve"])
        try:
            # 1) initialize -> capabilities + server info, echoes protocol version.
            init = client.request(
                1,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "unittest", "version": "1.0"},
                },
            )
            self.assertIn("result", init)
            result = init["result"]
            self.assertEqual(result["protocolVersion"], "2025-03-26")
            self.assertIn("tools", result["capabilities"])
            self.assertEqual(result["serverInfo"]["name"], "agent-memory-lite")
            self.assertIn("version", result["serverInfo"])

            # 2) notifications/initialized gets NO response; next response is id 2.
            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            self.assertEqual(
                {tool["name"] for tool in listed["result"]["tools"]},
                {"remember", "recall", "forget", "context", "stats"},
            )
            tools_by_name = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertIn("text", tools_by_name["remember"]["inputSchema"]["properties"])
            self.assertEqual(tools_by_name["remember"]["inputSchema"]["required"], ["text"])
            self.assertEqual(tools_by_name["forget"]["inputSchema"]["required"], ["id"])
            for schema_tool in listed["result"]["tools"]:
                self.assertEqual(schema_tool["inputSchema"]["type"], "object")
                self.assertIn("description", schema_tool)
                self.assertIn("inputSchema", schema_tool)

            # 3) tools/call remember (Chinese content, tags, importance).
            remembered = client.request(
                3,
                "tools/call",
                {
                    "name": "remember",
                    "arguments": {
                        "text": "用户喜欢喝绿茶，尤其是龙井",
                        "tags": ["偏好", "饮食"],
                        "topic": "饮食",
                        "importance": 4,
                        "source": "mcp-test",
                    },
                },
            )
            call_result = remembered["result"]
            self.assertNotIn("isError", call_result)
            self.assertEqual(call_result["content"][0]["type"], "text")
            saved = json.loads(call_result["content"][0]["text"])
            self.assertEqual(saved["id"], 1)
            self.assertEqual(saved["importance"], 4)
            self.assertEqual(saved["tags"], ["偏好", "饮食"])
            self.assertIsNone(saved["valid_until"])

            # 4) tools/call recall finds it by a natural Chinese question.
            recalled = client.request(
                4,
                "tools/call",
                {
                    "name": "recall",
                    "arguments": {"query": "喜欢喝什么茶", "limit": 3, "tags": ["偏好"]},
                },
            )
            recall_result = recalled["result"]
            self.assertNotIn("isError", recall_result)
            hits = json.loads(recall_result["content"][0]["text"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["id"], 1)
            self.assertEqual(hits[0]["text"], "用户喜欢喝绿茶，尤其是龙井")
            self.assertGreater(hits[0]["score"], 0)

            # 5) tools/call context returns compact Markdown within max_chars.
            ctx = client.request(
                5,
                "tools/call",
                {"name": "context", "arguments": {"query": "茶", "max_chars": 60}},
            )
            ctx_text = ctx["result"]["content"][0]["text"]
            self.assertTrue(ctx_text.startswith("## Memory\n\n"))
            self.assertLessEqual(len(ctx_text), 60)
            self.assertNotIn("isError", ctx["result"])

            # 6) Tool execution errors -> isError: true with a text explanation.
            bad = client.request(
                6, "tools/call", {"name": "remember", "arguments": {"text": "   "}}
            )
            self.assertTrue(bad["result"]["isError"])
            self.assertEqual(bad["result"]["content"][0]["type"], "text")
            self.assertIn("Error:", bad["result"]["content"][0]["text"])

            unknown_tool = client.request(
                7, "tools/call", {"name": "no_such_tool", "arguments": {}}
            )
            self.assertTrue(unknown_tool["result"]["isError"])
            self.assertIn("unknown tool", unknown_tool["result"]["content"][0]["text"])

            bad_importance = client.request(
                8,
                "tools/call",
                {"name": "remember", "arguments": {"text": "x", "importance": 9}},
            )
            self.assertTrue(bad_importance["result"]["isError"])

            # 7) stats + forget + recall after deletion.
            stats = client.request(9, "tools/call", {"name": "stats", "arguments": {}})
            self.assertEqual(json.loads(stats["result"]["content"][0]["text"])["total"], 1)

            forgotten = client.request(
                10, "tools/call", {"name": "forget", "arguments": {"id": 1}}
            )
            self.assertNotIn("isError", forgotten["result"])
            self.assertEqual(
                json.loads(forgotten["result"]["content"][0]["text"])["status"], "deleted"
            )
            after = client.request(11, "tools/call", {"name": "recall", "arguments": {}})
            self.assertEqual(json.loads(after["result"]["content"][0]["text"]), [])

            # 8) ping + protocol-level errors.
            ping = client.request(12, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(13, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            # Malformed JSON -> parse error with id null, then server keeps going.
            client.send_raw("{this is not json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            # Non-object params for tools/call -> invalid params error.
            invalid_params = client.request(
                14, "tools/call", {"name": "recall", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)

            # Server still works after errors.
            still_alive = client.request(15, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        # The server persisted data in the requested SQLite file.
        self.assertTrue(os.path.exists(self.db_path))
        with aml.MemoryStore(self.db_path) as store:
            self.assertEqual(store.stats()["total"], 1)
            self.assertEqual(store.stats()["deleted"], 1)

    def test_mcp_uses_env_database_and_bad_args_do_not_crash(self):
        env_db = os.path.join(self.tmp.name, "env-mcp.sqlite3")
        client = McpProcess(["serve"], env={"AGENT_MEMORY_DB": env_db})
        try:
            client.request(1, "initialize", {"protocolVersion": "2024-11-05"})
            client.notify("notifications/initialized")
            saved = client.request(
                2,
                "tools/call",
                {"name": "remember", "arguments": {"text": "环境变量数据库测试"}},
            )
            self.assertNotIn("isError", saved["result"])
            # Missing required argument, unsupported type, unknown id -> isError.
            missing = client.request(
                3, "tools/call", {"name": "forget", "arguments": {}}
            )
            self.assertTrue(missing["result"]["isError"])
            wrong_type = client.request(
                4, "tools/call", {"name": "recall", "arguments": {"limit": "many"}}
            )
            self.assertTrue(wrong_type["result"]["isError"])
            missing_id = client.request(
                5, "tools/call", {"name": "forget", "arguments": {"id": 4242}}
            )
            self.assertTrue(missing_id["result"]["isError"])
            still_ok = client.request(
                6, "tools/call", {"name": "recall", "arguments": {"query": "环境变量"}}
            )
            hits = json.loads(still_ok["result"]["content"][0]["text"])
            self.assertEqual(len(hits), 1)
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(os.path.exists(env_db))
        # No stray database in the project directory.
        self.assertFalse(os.path.exists(os.path.join(str(ROOT), ".agent-memory")))


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _run(self, args, cwd=None, env_extra=None):
        env = os.environ.copy()
        env.pop("AGENT_MEMORY_DB", None)
        env["PYTHONIOENCODING"] = "utf-8"
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            cwd=cwd or self.dir,
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
        )

    def test_cli_subcommands_with_db_flag(self):
        db = os.path.join(self.dir, "cli.sqlite3")
        # --db before the subcommand.
        remembered = self._run(
            [
                "--db", db, "remember", "CLI 测试：周五练习投篮",
                "--tags", "训练,计划", "--topic", "训练", "--importance", "4",
            ]
        )
        self.assertEqual(remembered.returncode, 0, remembered.stderr)
        saved = json.loads(remembered.stdout)
        self.assertEqual(saved["id"], 1)
        self.assertEqual(saved["tags"], ["训练", "计划"])

        # --db after the subcommand works too.
        second = self._run(
            ["remember", "CLI 测试：周日练习运球", "--importance", "2", "--db", db]
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(second.stdout)["id"], 2)

        recalled = self._run(["--db", db, "recall", "投篮", "--tags", "训练", "--limit", "5"])
        self.assertEqual(recalled.returncode, 0, recalled.stderr)
        hits = json.loads(recalled.stdout)
        self.assertEqual([hit["id"] for hit in hits], [1])

        stats = self._run(["--db", db, "stats"])
        self.assertEqual(stats.returncode, 0, stats.stderr)
        self.assertEqual(json.loads(stats.stdout)["active"], 2)

        context = self._run(["--db", db, "context", "训练", "--max-chars", "80"])
        self.assertEqual(context.returncode, 0, context.stderr)
        self.assertTrue(context.stdout.startswith("## Memory\n\n"))
        self.assertLessEqual(len(context.stdout.rstrip("\n")), 80)

        forgotten = self._run(["--db", db, "forget", "1"])
        self.assertEqual(forgotten.returncode, 0, forgotten.stderr)
        self.assertEqual(json.loads(forgotten.stdout)["status"], "deleted")

        recalled_again = self._run(["--db", db, "recall", "投篮"])
        self.assertEqual(json.loads(recalled_again.stdout), [])

        # Empty text -> validation error on stderr, non-zero exit code.
        bad = self._run(["--db", db, "remember", "   "])
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertIn("Error:", bad.stderr)

    def test_env_and_default_db_paths(self):
        env_db = os.path.join(self.dir, "from-env.sqlite3")
        env = {"AGENT_MEMORY_DB": env_db}
        saved = self._run(["remember", "环境变量路径记忆"], env_extra=env)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertTrue(os.path.exists(env_db))

        # Explicit --db overrides AGENT_MEMORY_DB.
        explicit_db = os.path.join(self.dir, "explicit.sqlite3")
        other = self._run(["--db", explicit_db, "remember", "显式路径记忆"], env_extra=env)
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertTrue(os.path.exists(explicit_db))
        env_stats = json.loads(self._run(["stats"], env_extra=env).stdout)
        self.assertEqual(env_stats["total"], 1)

        # Default: ./.agent-memory/memory.sqlite3 relative to the current directory.
        default_dir = os.path.join(self.dir, "default-cwd")
        os.makedirs(default_dir)
        default = self._run(["remember", "默认路径记忆"], cwd=default_dir)
        self.assertEqual(default.returncode, 0, default.stderr)
        default_db = os.path.join(default_dir, ".agent-memory", "memory.sqlite3")
        self.assertTrue(os.path.exists(default_db))
        fallback = self._run(["stats"], cwd=default_dir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(json.loads(fallback.stdout)["total"], 1)

    def test_mcp_serve_via_db_env(self):
        env_db = os.path.join(self.dir, "serve-env.sqlite3")
        client = McpProcess(["--db", env_db, "serve"])
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            client.request(
                2, "tools/call", {"name": "remember", "arguments": {"text": "stdio 冒烟"}}
            )
            result = client.request(
                3, "tools/call", {"name": "recall", "arguments": {"query": "stdio"}}
            )
            self.assertEqual(len(json.loads(result["result"]["content"][0]["text"])), 1)
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")


if __name__ == "__main__":
    unittest.main()
