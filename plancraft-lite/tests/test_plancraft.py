"""Tests for plancraft_lite (standard-library unittest only).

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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import plancraft_lite as pc  # noqa: E402

SCRIPT = ROOT / "plancraft_lite.py"
TODAY = "2026-12-24"


class FakeClock:
    """Strictly increasing UTC clock so updated_at/completed_at are testable."""

    def __init__(self, start: datetime | None = None, step_seconds: int = 1):
        self.current = start or datetime(2026, 12, 24, 9, 0, 0, tzinfo=timezone.utc)
        self.step = timedelta(seconds=step_seconds)

    def __call__(self) -> datetime:
        value = self.current
        self.current += self.step
        return value


class McpProcess:
    """Blocking client for the newline-delimited JSON-RPC stdio server."""

    def __init__(self, args, cwd=None, env=None):
        run_env = os.environ.copy()
        for key in ("AGENT_PLANCRAFT_DB", "AGENT_PLANCRAFT_DATE"):
            run_env.pop(key, None)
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


def json_text(result) -> object:
    """Parse the JSON text payload of a tools/call result."""
    assert "isError" not in result, result
    return json.loads(result["content"][0]["text"])


class PlanCraftCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "plancraft.sqlite3")
        self.clock = FakeClock()
        self.app = pc.PlanCraft(self.db_path, today=TODAY, now_fn=self.clock)
        self.addCleanup(self.app.close)

    def new_project(self, name="测试项目", description="项目描述"):
        return self.app.add_project(name, description)

    def new_task(self, project_id, title, **kwargs):
        return self.app.add_task(project_id, title, **kwargs)


# ---------------------------------------------------------------------------
# Project / task CRUD, dependencies, listing, stats
# ---------------------------------------------------------------------------


class CrudTests(PlanCraftCase):
    def test_projects_add_list_and_validation(self):
        p1 = self.app.add_project("  论文  ", description="  写论文  ")
        self.assertEqual(
            set(p1), {"id", "name", "description", "created_at"}
        )
        self.assertEqual(p1["id"], 1)
        self.assertEqual(p1["name"], "论文")
        self.assertEqual(p1["description"], "写论文")
        self.assertEqual(p1["created_at"], "2026-12-24T09:00:00Z")

        p2 = self.app.add_project("无描述")
        self.assertEqual(p2["id"], 2)
        self.assertIsNone(p2["description"])
        self.assertEqual(p2["created_at"], "2026-12-24T09:00:01Z")

        listed = self.app.list_projects()
        self.assertEqual(listed["count"], 2)
        self.assertEqual([p["name"] for p in listed["projects"]], ["论文", "无描述"])
        self.assertEqual(listed["projects"][0], p1)

        for bad_name in ("", "   ", 123, None):
            with self.subTest(name=bad_name):
                with self.assertRaises(pc.PlanCraftError):
                    self.app.add_project(bad_name)
        with self.assertRaises(pc.PlanCraftError):
            self.app.add_project("x", description=123)
        self.assertEqual(self.app.list_projects()["count"], 2)

    def test_add_task_defaults_normalization_and_validation(self):
        project = self.new_project()["id"]
        other = self.new_project("其他项目")["id"]
        other_task = self.new_task(other, "其他项目的任务")

        t1 = self.new_task(project, "  任务一  ")
        self.assertEqual(
            set(t1),
            {
                "id", "project_id", "title", "status", "priority", "due_date",
                "estimate_minutes", "tags", "depends_on", "created_at",
                "updated_at", "completed_at",
            },
        )
        self.assertEqual(t1["title"], "任务一")
        self.assertEqual(t1["project_id"], project)
        self.assertEqual(t1["status"], "todo")
        self.assertEqual(t1["priority"], 3)
        self.assertIsNone(t1["due_date"])
        self.assertIsNone(t1["estimate_minutes"])
        self.assertEqual(t1["tags"], [])
        self.assertEqual(t1["depends_on"], [])
        self.assertIsNone(t1["completed_at"])
        self.assertEqual(t1["created_at"], t1["updated_at"])
        self.assertRegex(t1["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

        t2 = self.new_task(
            project,
            "任务二",
            due_date="2026-12-26",
            priority=5,
            estimate_minutes=45,
            tags="a, b, a",
            depends_on=[t1["id"]],
        )
        self.assertEqual(t2["due_date"], "2026-12-26")
        self.assertEqual(t2["priority"], 5)
        self.assertEqual(t2["estimate_minutes"], 45)
        self.assertEqual(t2["tags"], ["a", "b"])
        self.assertEqual(t2["depends_on"], [t1["id"]])

        # Datetime due dates are normalized to a date (UTC for aware values).
        t3 = self.new_task(project, "时区任务", due_date="2026-12-24T23:00:00-05:00")
        self.assertEqual(t3["due_date"], "2026-12-25")
        t4 = self.new_task(project, "无时区任务", due_date="2026-12-24T08:00:00")
        self.assertEqual(t4["due_date"], "2026-12-24")

        t5 = self.new_task(
            project,
            "字符串参数",
            due_date="",
            estimate_minutes="",
            priority="4",
            tags=["X", " x ", "X", ""],
            depends_on=f"{t1['id']}, {t2['id']}",
        )
        self.assertIsNone(t5["due_date"])
        self.assertIsNone(t5["estimate_minutes"])
        self.assertEqual(t5["priority"], 4)
        self.assertEqual(t5["tags"], ["X", "x"])
        self.assertEqual(t5["depends_on"], [t1["id"], t2["id"]])

        t6 = self.new_task(project, "单依赖", depends_on=t1["id"], estimate_minutes="30")
        self.assertEqual(t6["depends_on"], [t1["id"]])
        self.assertEqual(t6["estimate_minutes"], 30)

        before = self.app.list_tasks()["total"]
        bad_calls = [
            lambda: self.new_task(project, ""),
            lambda: self.new_task(project, "   "),
            lambda: self.new_task(project, 123),
            lambda: self.new_task(9999, "x"),
            lambda: self.new_task(project, "x", priority=0),
            lambda: self.new_task(project, "x", priority=6),
            lambda: self.new_task(project, "x", priority="high"),
            lambda: self.new_task(project, "x", priority=None),
            lambda: self.new_task(project, "x", priority=True),
            lambda: self.new_task(project, "x", estimate_minutes=0),
            lambda: self.new_task(project, "x", estimate_minutes=-5),
            lambda: self.new_task(project, "x", estimate_minutes=43201),
            lambda: self.new_task(project, "x", estimate_minutes="abc"),
            lambda: self.new_task(project, "x", estimate_minutes=True),
            lambda: self.new_task(project, "x", due_date="not-a-date"),
            lambda: self.new_task(project, "x", tags={"a": 1}),
            lambda: self.new_task(project, "x", tags=[1]),
            lambda: self.new_task(project, "x", depends_on=[9999]),
            lambda: self.new_task(project, "x", depends_on=[other_task["id"]]),
            lambda: self.new_task(project, "x", depends_on="abc"),
            lambda: self.new_task(project, "x", depends_on=[0]),
            lambda: self.new_task(project, "x", depends_on=object()),
        ]
        for index, call in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(pc.PlanCraftError):
                    call()
        self.assertEqual(self.app.list_tasks()["total"], before)

    def test_update_task_fields_completed_at_and_validation(self):
        project = self.new_project()["id"]
        task = self.new_task(project, "原标题")
        task_id = task["id"]
        self.assertEqual(task["created_at"], task["updated_at"])

        u1 = self.app.update_task(task_id, title="新标题")
        self.assertEqual(u1["title"], "新标题")
        self.assertGreater(u1["updated_at"], task["updated_at"])
        u1_updated = u1["updated_at"]

        u2 = self.app.update_task(
            task_id, status="doing", priority=5, due_date="2026-12-30", estimate_minutes=80
        )
        self.assertEqual(u2["status"], "doing")
        self.assertEqual(u2["priority"], 5)
        self.assertEqual(u2["due_date"], "2026-12-30")
        self.assertEqual(u2["estimate_minutes"], 80)
        self.assertIsNone(u2["completed_at"])
        self.assertGreater(u2["updated_at"], u1_updated)

        u3 = self.app.update_task(task_id, status="done")
        self.assertEqual(u3["status"], "done")
        self.assertIsNotNone(u3["completed_at"])
        self.assertEqual(u3["completed_at"], u3["updated_at"])

        u4 = self.app.update_task(task_id, status="done")
        self.assertEqual(u4["completed_at"], u3["completed_at"])
        self.assertGreater(u4["updated_at"], u3["updated_at"])

        u5 = self.app.update_task(task_id, status="blocked")
        self.assertEqual(u5["status"], "blocked")
        self.assertIsNone(u5["completed_at"])

        u6 = self.app.update_task(task_id, status="done")
        self.assertIsNotNone(u6["completed_at"])
        self.assertEqual(u6["completed_at"], u6["updated_at"])
        self.assertGreater(u6["completed_at"], u3["completed_at"])

        u7 = self.app.update_task(task_id, due_date=None, estimate_minutes=None)
        self.assertIsNone(u7["due_date"])
        self.assertIsNone(u7["estimate_minutes"])
        self.assertEqual(u7["title"], "新标题")
        self.assertEqual(u7["priority"], 5)

        u8 = self.app.update_task(task_id, due_date="2026-12-31", estimate_minutes="25")
        self.assertEqual(u8["due_date"], "2026-12-31")
        self.assertEqual(u8["estimate_minutes"], 25)
        u9 = self.app.update_task(task_id, due_date="", estimate_minutes="")
        self.assertIsNone(u9["due_date"])
        self.assertIsNone(u9["estimate_minutes"])

        for index, call in enumerate(
            [
                lambda: self.app.update_task(9999, title="x"),
                lambda: self.app.update_task(0, title="x"),
                lambda: self.app.update_task("abc", title="x"),
                lambda: self.app.update_task(task_id),
                lambda: self.app.update_task(task_id, title=""),
                lambda: self.app.update_task(task_id, status="bad"),
                lambda: self.app.update_task(task_id, priority=0),
                lambda: self.app.update_task(task_id, priority=6),
                lambda: self.app.update_task(task_id, priority=None),
                lambda: self.app.update_task(task_id, estimate_minutes=0),
                lambda: self.app.update_task(task_id, estimate_minutes=43201),
                lambda: self.app.update_task(task_id, due_date="bad"),
            ]
        ):
            with self.subTest(index=index):
                with self.assertRaises(pc.PlanCraftError):
                    call()
        current = self.app.list_tasks()["tasks"][0]
        self.assertEqual(current["title"], "新标题")
        self.assertEqual(current["status"], "done")

    def test_delete_task_is_hard_and_cleans_dependency_edges(self):
        project = self.new_project()["id"]
        a = self.new_task(project, "A")
        b = self.new_task(project, "B", depends_on=[a["id"]])
        c = self.new_task(project, "C", depends_on=[b["id"]])
        self.assertEqual(
            self.app._task_deps(c["id"]), [b["id"]]
        )

        result = self.app.delete_task(b["id"])
        self.assertEqual(result["deleted"], b["id"])
        self.assertEqual(result["title"], "B")
        self.assertTrue(result["hard_deleted"])
        self.assertEqual(result["removed_dependency_edges"], 2)

        ids = [task["id"] for task in self.app.list_tasks()["tasks"]]
        self.assertEqual(ids, [a["id"], c["id"]])
        self.assertEqual(self.app.list_tasks()["total"], 2)
        self.assertEqual(self.app._task_deps(c["id"]), [])
        self.assertEqual(
            self.app.conn.execute(
                "SELECT COUNT(*) FROM task_deps WHERE task_id = ? OR depends_on_id = ?",
                (b["id"], b["id"]),
            ).fetchone()[0],
            0,
        )
        with self.assertRaises(pc.PlanCraftError):
            self.app.update_task(b["id"], title="x")
        with self.assertRaises(pc.PlanCraftError):
            self.app.delete_task(b["id"])

        ready = self.app.ready_tasks(project)["tasks"]
        self.assertEqual([task["id"] for task in ready], [a["id"], c["id"]])
        self.assertEqual(self.app.delete_task(a["id"])["removed_dependency_edges"], 0)
        self.assertEqual(self.app.delete_task(c["id"])["removed_dependency_edges"], 0)
        self.assertEqual(self.app.list_tasks()["total"], 0)

    def test_list_tasks_filters_and_order(self):
        p1 = self.new_project("项目一")["id"]
        p2 = self.new_project("项目二")["id"]
        t1 = self.new_task(p1, "T1", due_date="2026-12-26", priority=3)
        t2 = self.new_task(p1, "T2", priority=4)
        t3 = self.new_task(p1, "T3", due_date="2026-12-25", priority=2)
        t4 = self.new_task(p1, "T4", due_date="2026-12-25", priority=5)
        t5 = self.new_task(p1, "T5", due_date="2026-12-24", priority=1)
        t6 = self.new_task(p2, "T6", due_date="2026-12-20", priority=5)
        t7 = self.new_task(p1, "T7", priority=4)
        self.app.update_task(t5["id"], status="done")
        self.app.update_task(t3["id"], status="doing")

        listed = self.app.list_tasks(project_id=p1)
        self.assertEqual(listed["count"], 6)
        self.assertEqual(listed["total"], 6)
        self.assertEqual(
            [task["id"] for task in listed["tasks"]],
            [t5["id"], t4["id"], t3["id"], t1["id"], t2["id"], t7["id"]],
        )

        todo = self.app.list_tasks(project_id=p1, status="todo")
        self.assertEqual(
            [task["id"] for task in todo["tasks"]],
            [t4["id"], t1["id"], t2["id"], t7["id"]],
        )
        self.assertEqual(todo["total"], 4)
        doing = self.app.list_tasks(project_id=p1, status="doing")
        self.assertEqual([task["id"] for task in doing["tasks"]], [t3["id"]])

        due_25 = self.app.list_tasks(project_id=p1, due_before="2026-12-25")
        self.assertEqual([task["id"] for task in due_25["tasks"]], [t5["id"]])
        due_26 = self.app.list_tasks(project_id=p1, due_before="2026-12-26")
        self.assertEqual(
            [task["id"] for task in due_26["tasks"]],
            [t5["id"], t4["id"], t3["id"]],
        )
        # Timezone-aware datetime due_before is normalized to a date.
        due_25_tz = self.app.list_tasks(
            project_id=p1, due_before="2026-12-25T23:00:00+08:00"
        )
        self.assertEqual([task["id"] for task in due_25_tz["tasks"]], [t5["id"]])
        for empty in (None, "", "   "):
            self.assertEqual(
                self.app.list_tasks(project_id=p1, due_before=empty)["total"], 6
            )

        limited = self.app.list_tasks(project_id=p1, limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 6)
        self.assertEqual([task["id"] for task in limited["tasks"]], [t5["id"], t4["id"]])

        self.assertEqual(
            [task["id"] for task in self.app.list_tasks(project_id=p2)["tasks"]],
            [t6["id"]],
        )
        self.assertEqual(self.app.list_tasks()["total"], 7)

        for kwargs in (
            {"project_id": 9999},
            {"project_id": p1, "status": "bad"},
            {"project_id": p1, "due_before": "bad"},
            {"limit": 0},
            {"limit": 1001},
            {"limit": "abc"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pc.PlanCraftError):
                    self.app.list_tasks(**kwargs)

    def test_ready_tasks_rules_and_order(self):
        p = self.new_project("项目")["id"]
        other = self.new_project("其他")["id"]
        a = self.new_task(p, "A", due_date="2026-12-26", priority=3)
        b = self.new_task(p, "B", due_date="2026-12-24", priority=1)
        c = self.new_task(p, "C", priority=5)
        d = self.new_task(p, "D", due_date="2026-12-27", priority=2, depends_on=[a["id"]])
        e = self.new_task(p, "E", due_date="2026-12-24", priority=4)
        f = self.new_task(p, "F", priority=3)
        g = self.new_task(p, "G", priority=3)
        h = self.new_task(p, "H", priority=3)
        o = self.new_task(other, "O", due_date="2026-12-20", priority=5)
        self.app.update_task(f["id"], status="blocked")
        self.app.update_task(g["id"], status="done")
        self.app.update_task(h["id"], status="doing")

        ready = self.app.ready_tasks(p)
        # Same due date (12-24): higher priority first (E P4 before B P1).
        self.assertEqual(
            [task["id"] for task in ready["tasks"]],
            [e["id"], b["id"], a["id"], c["id"]],
        )
        self.assertEqual(ready["count"], 4)
        self.assertEqual(
            [task["id"] for task in self.app.ready_tasks(other)["tasks"]], [o["id"]]
        )
        all_ready = self.app.ready_tasks()
        self.assertEqual(all_ready["tasks"][0]["id"], o["id"])
        self.assertEqual(all_ready["count"], 5)
        limited = self.app.ready_tasks(p, limit=2)
        self.assertEqual([task["id"] for task in limited["tasks"]], [e["id"], b["id"]])
        self.assertEqual(limited["count"], 2)

        # Only "done" dependencies satisfy a task.
        self.app.update_task(a["id"], status="doing")
        self.assertNotIn(d["id"], [task["id"] for task in self.app.ready_tasks(p)["tasks"]])
        self.app.update_task(a["id"], status="done")
        self.assertEqual(
            [task["id"] for task in self.app.ready_tasks(p)["tasks"]],
            [e["id"], b["id"], d["id"], c["id"]],
        )

        # Blocked tasks are excluded; switching back to todo makes them ready.
        self.app.update_task(f["id"], status="todo")
        self.assertEqual(
            [task["id"] for task in self.app.ready_tasks(p)["tasks"]],
            [e["id"], b["id"], d["id"], c["id"], f["id"]],
        )
        self.app.update_task(e["id"], status="blocked")
        self.assertEqual(
            [task["id"] for task in self.app.ready_tasks(p)["tasks"]],
            [b["id"], d["id"], c["id"], f["id"]],
        )

        for kwargs in (
            {"project_id": 9999},
            {"project_id": p, "limit": 0},
            {"project_id": p, "limit": 501},
            {"limit": "abc"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pc.PlanCraftError):
                    self.app.ready_tasks(**kwargs)

    def test_stats_overdue_completion_and_today_injection(self):
        p = self.new_project("项目")["id"]
        other = self.new_project("其他")["id"]
        empty = self.new_project("空项目")["id"]

        def task(project_id, title, due, status=None):
            created = self.new_task(project_id, title, due_date=due)
            if status:
                self.app.update_task(created["id"], status=status)
            return created

        task(p, "完成-逾期", "2026-12-20", "done")
        task(p, "待办-逾期", "2026-12-23")
        task(p, "待办-未到期", "2026-12-25")
        task(p, "进行中-逾期", "2026-12-22", "doing")
        task(p, "阻塞-无截止", None, "blocked")
        task(p, "完成-未到期", "2026-12-30", "done")
        task(p, "待办-今天到期", TODAY)
        task(other, "其他-逾期", "2026-12-23")

        stats_p = self.app.stats(p)
        self.assertEqual(stats_p["project_id"], p)
        self.assertEqual(stats_p["total"], 7)
        self.assertEqual(
            stats_p["by_status"], {"todo": 3, "doing": 1, "done": 2, "blocked": 1}
        )
        self.assertEqual(stats_p["overdue"], 2)
        self.assertEqual(stats_p["completion_rate"], round(2 / 7, 4))
        self.assertEqual(stats_p["completion_percent"], round(200 / 7, 1))
        self.assertEqual(stats_p["today"], TODAY)

        stats_other = self.app.stats(other)
        self.assertEqual(stats_other["total"], 1)
        self.assertEqual(
            stats_other["by_status"], {"todo": 1, "doing": 0, "done": 0, "blocked": 0}
        )
        self.assertEqual(stats_other["overdue"], 1)
        self.assertEqual(stats_other["completion_rate"], 0.0)
        self.assertEqual(stats_other["completion_percent"], 0.0)

        stats_all = self.app.stats()
        self.assertIsNone(stats_all["project_id"])
        self.assertEqual(stats_all["total"], 8)
        self.assertEqual(
            stats_all["by_status"], {"todo": 4, "doing": 1, "done": 2, "blocked": 1}
        )
        self.assertEqual(stats_all["overdue"], 3)
        self.assertEqual(stats_all["completion_rate"], 0.25)
        self.assertEqual(stats_all["completion_percent"], 25.0)

        stats_empty = self.app.stats(empty)
        self.assertEqual(stats_empty["total"], 0)
        self.assertEqual(
            stats_empty["by_status"], {"todo": 0, "doing": 0, "done": 0, "blocked": 0}
        )
        self.assertEqual(stats_empty["overdue"], 0)
        self.assertEqual(stats_empty["completion_rate"], 0.0)
        self.assertEqual(stats_empty["completion_percent"], 0.0)

        # Today injection changes the overdue boundary (strictly due_date < today).
        with pc.PlanCraft(self.db_path, today="2026-12-23") as earlier:
            self.assertEqual(earlier.today_iso(), "2026-12-23")
            self.assertEqual(earlier.stats(p)["overdue"], 1)
            self.assertEqual(earlier.stats()["overdue"], 1)
        with pc.PlanCraft(self.db_path, today="2026-12-25") as next_day:
            self.assertEqual(next_day.stats(p)["overdue"], 3)

        with self.assertRaises(pc.PlanCraftError):
            self.app.stats(9999)
        with self.assertRaises(pc.PlanCraftError):
            pc.PlanCraft(self.db_path, today="bad-date")


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


class ScheduleTests(PlanCraftCase):
    def test_schedule_dependencies_budget_and_default_estimate(self):
        project = self.new_project("排期项目")["id"]
        c = self.new_task(
            project, "独立任务", due_date="2026-12-25", priority=5, estimate_minutes=30
        )
        a = self.new_task(
            project, "前置任务", due_date="2026-12-26", priority=2, estimate_minutes=90
        )
        b = self.new_task(
            project, "后续任务", due_date="2026-12-24", priority=1,
            estimate_minutes=60, depends_on=[a["id"]],
        )
        d = self.new_task(
            project, "收尾任务", priority=3, estimate_minutes=120, depends_on=[b["id"]]
        )
        e = self.new_task(
            project, "无估算任务", priority=3, depends_on=[d["id"]]
        )

        data = self.app.compute_schedule(
            project, start_date="2026-12-24", days=4, minutes_per_day=120
        )
        self.assertEqual(data["project"], {"id": project, "name": "排期项目"})
        self.assertEqual(data["today"], TODAY)
        self.assertEqual(data["start_date"], "2026-12-24")
        self.assertEqual(data["horizon_days"], 4)
        self.assertEqual(data["minutes_per_day"], 120)
        self.assertEqual(data["cycles"], [])
        self.assertEqual(data["cycle_task_ids"], [])
        self.assertEqual(data["total_scheduled"], 5)
        self.assertEqual(data["total_minutes"], 330)
        self.assertEqual(data["total_unscheduled"], 0)

        scheduled = data["scheduled"]
        self.assertEqual(
            [entry["task"]["title"] for entry in scheduled],
            ["独立任务", "前置任务", "后续任务", "收尾任务", "无估算任务"],
        )
        self.assertEqual([entry["order"] for entry in scheduled], [1, 2, 3, 4, 5])
        self.assertEqual(
            [entry["date"] for entry in scheduled],
            ["2026-12-24", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27"],
        )
        self.assertEqual([entry["minutes"] for entry in scheduled], [30, 90, 60, 120, 30])
        self.assertEqual(
            [entry["default_estimate"] for entry in scheduled],
            [False, False, False, False, True],
        )
        self.assertEqual([entry["slot_index"] for entry in scheduled], [0, 0, 1, 2, 3])

        # Dependencies are never scheduled before their prerequisites.
        positions = {entry["task"]["id"]: index for index, entry in enumerate(scheduled)}
        dates = {entry["task"]["id"]: entry["date"] for entry in scheduled}
        for task_id, task in ((b["id"], b), (d["id"], d), (e["id"], e)):
            for dep in task["depends_on"]:
                self.assertGreater(positions[task_id], positions[dep])
                self.assertGreaterEqual(dates[task_id], dates[dep])
        self.assertEqual(
            [dep["id"] for dep in scheduled[2]["depends_on_info"]], [a["id"]]
        )
        self.assertEqual(scheduled[2]["depends_on_info"][0]["title"], "前置任务")

        slots = data["slots"]
        self.assertEqual(
            [(slot["date"], slot["weekday"], slot["used_minutes"], slot["remaining_minutes"])
             for slot in slots],
            [
                ("2026-12-24", "周四", 120, 0),
                ("2026-12-25", "周五", 60, 60),
                ("2026-12-26", "周六", 120, 0),
                ("2026-12-27", "周日", 30, 90),
            ],
        )
        self.assertTrue(all(not slot["over_budget"] for slot in slots))
        self.assertEqual([len(slot["items"]) for slot in slots], [2, 1, 1, 1])

        markdown = self.app.schedule(
            project, start_date="2026-12-24", days=4, minutes_per_day=120
        )
        self.assertTrue(
            markdown.startswith(
                "# 排期计划 · 排期项目 · 2026-12-24 起 4 天（每日 120 分钟）\n\n"
            )
        )
        self.assertIn("排入 5 项 · 预计 330 分钟 · 未排入 0 项", markdown)
        self.assertIn("## 2026-12-24（周四） · 120/120 分钟", markdown)
        self.assertIn("## 2026-12-25（周五） · 60/120 分钟", markdown)
        self.assertIn("## 2026-12-26（周六） · 120/120 分钟", markdown)
        self.assertIn("## 2026-12-27（周日） · 30/120 分钟", markdown)
        self.assertIn("- 1. **独立任务**（#1 · P5 · 30 分钟 · 截止 2026-12-25）", markdown)
        self.assertIn("- 2. **前置任务**（#2 · P2 · 90 分钟 · 截止 2026-12-26）", markdown)
        self.assertIn("- 3. **后续任务**（#3 · P1 · 60 分钟 · 截止 2026-12-24）", markdown)
        self.assertIn("  - 依赖：#2《前置任务》", markdown)
        self.assertIn("- 4. **收尾任务**（#4 · P3 · 120 分钟 · 无截止）", markdown)
        self.assertIn("  - 依赖：#3《后续任务》", markdown)
        self.assertIn("- 5. **无估算任务**（#5 · P3 · 30 分钟（默认） · 无截止）", markdown)
        self.assertIn("  - 依赖：#4《收尾任务》", markdown)
        self.assertIn("启发式排期：拓扑顺序 + 截止/优先级 + 每日分钟预算，不是最优解", markdown)
        self.assertTrue(markdown.endswith("\n"))
        self.assertNotIn("## 未排入的任务", markdown)
        self.assertNotIn("（无任务）", markdown)
        # Topological sequence in the Markdown text.
        order = [
            markdown.index("**独立任务**"),
            markdown.index("**前置任务**"),
            markdown.index("**后续任务**"),
            markdown.index("**收尾任务**"),
            markdown.index("**无估算任务**"),
        ]
        self.assertEqual(order, sorted(order))
        self.assertEqual(c["id"] + 1, a["id"])

        # Tighter budget: 收尾任务 does not fit, 无估算任务 is blocked by it.
        tight = self.app.compute_schedule(
            project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertEqual(
            [entry["task"]["title"] for entry in tight["scheduled"]],
            ["独立任务", "前置任务", "后续任务"],
        )
        reasons = {item["task"]["title"]: item for item in tight["unscheduled"]}
        self.assertEqual(set(reasons), {"收尾任务", "无估算任务"})
        self.assertEqual(reasons["收尾任务"]["reason"], "budget_exceeded")
        self.assertEqual(reasons["无估算任务"]["reason"], "dependency_unscheduled")
        self.assertEqual(reasons["无估算任务"]["depends_on"], [d["id"]])
        self.assertEqual(tight["total_scheduled"], 3)
        self.assertEqual(tight["total_minutes"], 180)
        self.assertEqual(tight["total_unscheduled"], 2)
        tight_md = self.app.schedule(
            project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertIn("排入 3 项 · 预计 180 分钟 · 未排入 2 项", tight_md)
        self.assertIn("## 未排入的任务", tight_md)
        self.assertIn(
            "- **收尾任务**（#4 · P3 · 120 分钟 · 无截止）— 超出 2 天 × 120 分钟预算",
            tight_md,
        )
        self.assertIn(
            "- **无估算任务**（#5 · P3 · 30 分钟（默认） · 无截止）— 前置任务未排入：#4",
            tight_md,
        )
        self.assertNotIn("**收尾任务**（#4 · P3 · 120 分钟 · 无截止）\n", tight_md)

        # A task larger than one day's budget gets a fresh day and is flagged.
        oversize_project = self.new_project("超预算项目")["id"]
        big = self.new_task(oversize_project, "大任务", estimate_minutes=200)
        small = self.new_task(oversize_project, "小任务", estimate_minutes=30)
        over = self.app.compute_schedule(
            oversize_project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertEqual(
            [entry["task"]["id"] for entry in over["scheduled"]],
            [big["id"], small["id"]],
        )
        self.assertTrue(over["scheduled"][0]["over_budget"])
        self.assertEqual(over["scheduled"][0]["date"], "2026-12-24")
        self.assertEqual(over["scheduled"][0]["minutes"], 200)
        self.assertEqual(over["scheduled"][1]["date"], "2026-12-25")
        self.assertFalse(over["scheduled"][1]["over_budget"])
        self.assertTrue(over["slots"][0]["over_budget"])
        self.assertEqual(over["slots"][0]["used_minutes"], 200)
        self.assertEqual(over["slots"][0]["remaining_minutes"], 0)
        over_md = self.app.schedule(
            oversize_project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertIn("## 2026-12-24（周四） · 200/120 分钟 · ⚠ 超出预算", over_md)
        self.assertIn(
            "- 1. **大任务**（#6 · P3 · 200 分钟 · 无截止 · ⚠ 超出当日预算）",
            over_md,
        )
        self.assertIn("- 2. **小任务**（#7 · P3 · 30 分钟 · 无截止）", over_md)

        # Overdue task is flagged relative to injected today.
        overdue_project = self.new_project("逾期项目")["id"]
        self.new_task(
            overdue_project, "已到期", due_date="2026-12-23", estimate_minutes=20
        )
        overdue_md = self.app.schedule(overdue_project, days=1)
        self.assertIn("截止 2026-12-23 · ⚠ 已逾期", overdue_md)
        self.assertIn("## 2026-12-24（周四） · 20/120 分钟", overdue_md)

        # Empty project.
        empty_project = self.new_project("空项目")["id"]
        empty_md = self.app.schedule(empty_project)
        self.assertIn("排入 0 项 · 预计 0 分钟 · 未排入 0 项", empty_md)
        self.assertIn("没有未完成的任务可排期。", empty_md)
        self.assertNotIn("## 2026-", empty_md)

    def test_schedule_priority_dates_completed_exclusion_and_validation(self):
        project = self.new_project("优先级项目")["id"]
        x = self.new_task(project, "X", priority=1, estimate_minutes=30)
        y = self.new_task(project, "Y", priority=5, estimate_minutes=30)
        z = self.new_task(project, "Z", priority=5, estimate_minutes=30)

        data = self.app.compute_schedule(
            project, start_date="2026-12-25", days=1, minutes_per_day=30
        )
        self.assertEqual([entry["task"]["id"] for entry in data["scheduled"]], [y["id"]])
        self.assertEqual(data["scheduled"][0]["date"], "2026-12-25")
        self.assertEqual(
            {item["task"]["id"]: item["reason"] for item in data["unscheduled"]},
            {x["id"]: "budget_exceeded", z["id"]: "budget_exceeded"},
        )
        self.assertEqual(data["slots"][0]["weekday"], "周五")
        markdown = self.app.schedule(
            project, start_date="2026-12-25", days=1, minutes_per_day=30
        )
        self.assertTrue(
            markdown.startswith(
                "# 排期计划 · 优先级项目 · 2026-12-25 起 1 天（每日 30 分钟）\n\n"
            )
        )
        self.assertIn("## 2026-12-25（周五） · 30/30 分钟", markdown)
        self.assertIn("- 1. **Y**（#2 · P5 · 30 分钟 · 无截止）", markdown)
        self.assertIn("未排入 2 项", markdown)

        # Default start date is today (2026-12-24); default horizon/budget apply.
        default_md = self.app.schedule(project)
        self.assertIn("2026-12-24 起 7 天（每日 120 分钟）", default_md)

        # Done tasks are excluded; blocked tasks are still scheduled and shown.
        extra = self.new_project("状态项目")["id"]
        done = self.new_task(extra, "已完成", estimate_minutes=45)
        self.app.update_task(done["id"], status="done")
        blocked = self.new_task(extra, "阻塞中", estimate_minutes=15)
        self.app.update_task(blocked["id"], status="blocked")
        extra_data = self.app.compute_schedule(
            extra, start_date="2026-12-24", days=1, minutes_per_day=120
        )
        self.assertEqual(
            [entry["task"]["id"] for entry in extra_data["scheduled"]], [blocked["id"]]
        )
        extra_md = self.app.schedule(
            extra, start_date="2026-12-24", days=1, minutes_per_day=120
        )
        self.assertIn("**阻塞中**（#5 · P3 · 15 分钟 · 无截止 · 状态：blocked）", extra_md)
        self.assertNotIn("**已完成**", extra_md)

        # All projects: no project name in header, tasks from every project.
        p_a = self.new_project("项目A")["id"]
        p_b = self.new_project("项目B")["id"]
        a_task = self.new_task(p_a, "A 任务", estimate_minutes=20, priority=4)
        b_task = self.new_task(p_b, "B 任务", estimate_minutes=20, priority=2)
        combined = self.app.compute_schedule(
            None, start_date="2026-12-24", days=1, minutes_per_day=120
        )
        self.assertIsNone(combined["project"])
        scheduled_ids = {entry["task"]["id"] for entry in combined["scheduled"]}
        self.assertTrue({a_task["id"], b_task["id"]}.issubset(scheduled_ids))
        all_md = self.app.schedule(None, start_date="2026-12-24", days=1, minutes_per_day=120)
        self.assertTrue(all_md.startswith("# 排期计划 · 2026-12-24 起 1 天（每日 120 分钟）\n"))

        for kwargs in (
            {"days": 0},
            {"days": 61},
            {"minutes_per_day": 0},
            {"minutes_per_day": 1441},
            {"start_date": "bad-date"},
            {"project_id": 9999},
            {"days": "abc"},
            {"days": None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pc.PlanCraftError):
                    self.app.compute_schedule(**kwargs)
                with self.assertRaises(pc.PlanCraftError):
                    self.app.schedule(**kwargs)

    def test_schedule_detects_cycles_and_delete_breaks_cycles(self):
        project = self.new_project("循环项目")["id"]
        a = self.new_task(project, "A", estimate_minutes=30)
        b = self.new_task(project, "B", estimate_minutes=30, depends_on=[a["id"]])
        c = self.new_task(project, "C", estimate_minutes=30, depends_on=[b["id"]])
        e = self.new_task(project, "E", estimate_minutes=30, depends_on=[a["id"]])
        d = self.new_task(project, "D", estimate_minutes=30)

        # The public API cannot create a cycle, so corrupt the DB directly.
        with self.app.conn:
            self.app.conn.execute(
                "INSERT INTO task_deps (task_id, depends_on_id) VALUES (?, ?)",
                (a["id"], c["id"]),
            )
        self.assertEqual(self.app._task_deps(a["id"]), [c["id"]])

        data = self.app.compute_schedule(
            project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertEqual([entry["task"]["id"] for entry in data["scheduled"]], [d["id"]])
        self.assertEqual(data["cycles"], [{"tasks": [a["id"], b["id"], c["id"]]}])
        self.assertEqual(data["cycle_task_ids"], [a["id"], b["id"], c["id"]])
        self.assertEqual(data["total_scheduled"], 1)
        self.assertEqual(data["total_unscheduled"], 4)
        unscheduled = {item["task"]["id"]: item for item in data["unscheduled"]}
        for task_id in (a["id"], b["id"], c["id"]):
            self.assertEqual(unscheduled[task_id]["reason"], "cycle")
            self.assertEqual(unscheduled[task_id]["cycle"], [a["id"], b["id"], c["id"]])
        self.assertEqual(unscheduled[e["id"]]["reason"], "blocked_by_cycle")
        self.assertEqual(unscheduled[e["id"]]["depends_on"], [a["id"]])

        markdown = self.app.schedule(
            project, start_date="2026-12-24", days=2, minutes_per_day=120
        )
        self.assertIn("循环依赖 1 组", markdown)
        self.assertIn("## 依赖问题", markdown)
        self.assertIn(
            "- 循环依赖：#1《A》、#2《B》、#3《C》（相关任务均未排期）", markdown
        )
        self.assertIn("## 未排入的任务", markdown)
        self.assertIn("- **A**（#1 · P3 · 30 分钟 · 无截止）— 循环依赖：#1、#2、#3", markdown)
        self.assertIn(
            "- **E**（#4 · P3 · 30 分钟 · 无截止）— 受循环依赖影响，等待：#1", markdown
        )
        self.assertIn("- 1. **D**（#5 · P3 · 30 分钟 · 无截止）", markdown)

        # ready_tasks does not crash either; only the independent task is ready.
        self.assertEqual(
            [task["id"] for task in self.app.ready_tasks(project)["tasks"]], [d["id"]]
        )
        # Schedule across all projects also reports the cycle instead of failing.
        all_data = self.app.compute_schedule(
            None, start_date="2026-12-24", days=1, minutes_per_day=120
        )
        self.assertIn({"tasks": [a["id"], b["id"], c["id"]]}, all_data["cycles"])

        # Deleting C removes both cycle edges and the graph becomes schedulable.
        deleted = self.app.delete_task(c["id"])
        self.assertEqual(deleted["removed_dependency_edges"], 2)
        self.assertEqual(self.app._task_deps(a["id"]), [])
        after = self.app.compute_schedule(
            project, start_date="2026-12-24", days=1, minutes_per_day=120
        )
        self.assertEqual(after["cycles"], [])
        self.assertEqual(after["cycle_task_ids"], [])
        self.assertEqual(after["total_scheduled"], 4)
        self.assertEqual(after["total_unscheduled"], 0)
        # Topological order: A first (id 1), then its dependents and D.
        self.assertEqual(
            [entry["task"]["id"] for entry in after["scheduled"]],
            [a["id"], b["id"], e["id"], d["id"]],
        )


# ---------------------------------------------------------------------------
# MCP stdio tests (real subprocess)
# ---------------------------------------------------------------------------


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "mcp.sqlite3")

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(["--db", self.db_path, "--today", TODAY, "serve"])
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
            self.assertEqual(init_result["serverInfo"]["name"], "plancraft-lite")
            self.assertIn("tools", init_result["capabilities"])
            self.assertIn("instructions", init_result)

            # notifications/initialized gets no response; next is tools/list (id 2).
            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertEqual(
                set(tools),
                {
                    "add_project", "list_projects", "add_task", "update_task",
                    "delete_task", "list_tasks", "ready_tasks", "schedule", "stats",
                },
            )
            for tool in tools.values():
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertTrue(tool["description"])
            self.assertEqual(tools["add_project"]["inputSchema"]["required"], ["name"])
            self.assertEqual(
                tools["add_task"]["inputSchema"]["required"], ["project_id", "title"]
            )
            self.assertEqual(tools["update_task"]["inputSchema"]["required"], ["id"])
            self.assertEqual(tools["delete_task"]["inputSchema"]["required"], ["id"])
            self.assertEqual(
                set(tools["schedule"]["inputSchema"]["properties"]),
                {"project_id", "start_date", "days", "minutes_per_day"},
            )
            self.assertEqual(tools["list_projects"]["inputSchema"]["properties"], {})

            project = json_text(
                client.call_tool(
                    3, "add_project", {"name": "发布计划", "description": "v1 发布"}
                )
            )
            self.assertEqual(project["id"], 1)
            self.assertEqual(project["name"], "发布计划")
            projects = json_text(client.call_tool(4, "list_projects", {}))
            self.assertEqual(projects["count"], 1)

            t1 = json_text(
                client.call_tool(
                    5,
                    "add_task",
                    {
                        "project_id": 1,
                        "title": "写需求文档",
                        "due_date": "2026-12-26",
                        "priority": 4,
                        "estimate_minutes": 45,
                        "tags": ["文档", "需求"],
                    },
                )
            )
            self.assertEqual(t1["id"], 1)
            self.assertEqual(t1["status"], "todo")
            self.assertEqual(t1["tags"], ["文档", "需求"])
            t2 = json_text(
                client.call_tool(
                    6,
                    "add_task",
                    {
                        "project_id": 1,
                        "title": "评审需求",
                        "due_date": "2026-12-25",
                        "priority": 2,
                        "estimate_minutes": 30,
                        "depends_on": [1],
                    },
                )
            )
            self.assertEqual(t2["id"], 2)
            self.assertEqual(t2["depends_on"], [1])
            t3 = json_text(
                client.call_tool(
                    7,
                    "add_task",
                    {
                        "project_id": 1,
                        "title": "开发",
                        "estimate_minutes": 90,
                        "depends_on": [2],
                    },
                )
            )
            self.assertEqual(t3["id"], 3)
            t4 = json_text(
                client.call_tool(
                    8,
                    "add_task",
                    {"project_id": 1, "title": "写测试", "depends_on": [3]},
                )
            )
            self.assertEqual(t4["id"], 4)
            self.assertIsNone(t4["estimate_minutes"])

            ready = json_text(client.call_tool(9, "ready_tasks", {"project_id": 1}))
            self.assertEqual([task["id"] for task in ready["tasks"]], [1])
            self.assertEqual(ready["count"], 1)

            scheduled_result = client.call_tool(
                10,
                "schedule",
                {
                    "project_id": 1,
                    "start_date": "2026-12-24",
                    "days": 3,
                    "minutes_per_day": 90,
                },
            )
            self.assertNotIn("isError", scheduled_result)
            markdown = scheduled_result["content"][0]["text"]
            self.assertTrue(
                markdown.startswith(
                    "# 排期计划 · 发布计划 · 2026-12-24 起 3 天（每日 90 分钟）\n\n"
                )
            )
            self.assertIn("排入 4 项 · 预计 195 分钟 · 未排入 0 项", markdown)
            self.assertIn("## 2026-12-24（周四） · 75/90 分钟", markdown)
            self.assertIn("## 2026-12-25（周五） · 90/90 分钟", markdown)
            self.assertIn("## 2026-12-26（周六） · 30/90 分钟", markdown)
            self.assertIn(
                "- 1. **写需求文档**（#1 · P4 · 45 分钟 · 截止 2026-12-26 · 标签：文档、需求）",
                markdown,
            )
            self.assertIn("- 2. **评审需求**（#2 · P2 · 30 分钟 · 截止 2026-12-25）", markdown)
            self.assertIn("  - 依赖：#1《写需求文档》", markdown)
            self.assertIn("- 3. **开发**（#3 · P3 · 90 分钟 · 无截止）", markdown)
            self.assertIn("  - 依赖：#2《评审需求》", markdown)
            self.assertIn("- 4. **写测试**（#4 · P3 · 30 分钟（默认） · 无截止）", markdown)
            self.assertIn("  - 依赖：#3《开发》", markdown)
            order = [
                markdown.index("**写需求文档**"),
                markdown.index("**评审需求**"),
                markdown.index("**开发**"),
                markdown.index("**写测试**"),
            ]
            self.assertEqual(order, sorted(order))
            self.assertNotIn("（无任务）", markdown)

            updated = json_text(
                client.call_tool(11, "update_task", {"id": 1, "status": "doing"})
            )
            self.assertEqual(updated["status"], "doing")
            self.assertIsNone(updated["completed_at"])
            done = json_text(
                client.call_tool(12, "update_task", {"id": 1, "status": "done"})
            )
            self.assertEqual(done["status"], "done")
            self.assertIsNotNone(done["completed_at"])

            ready2 = json_text(client.call_tool(13, "ready_tasks", {"project_id": 1}))
            self.assertEqual([task["id"] for task in ready2["tasks"]], [2])

            todo = json_text(
                client.call_tool(
                    14, "list_tasks", {"project_id": 1, "status": "todo"}
                )
            )
            self.assertEqual(todo["total"], 3)
            self.assertEqual([task["id"] for task in todo["tasks"]], [2, 3, 4])
            done_list = json_text(
                client.call_tool(15, "list_tasks", {"project_id": 1, "status": "done"})
            )
            self.assertEqual([task["id"] for task in done_list["tasks"]], [1])
            before = json_text(
                client.call_tool(
                    16,
                    "list_tasks",
                    {"project_id": 1, "due_before": "2026-12-26"},
                )
            )
            self.assertEqual([task["id"] for task in before["tasks"]], [2])
            self.assertEqual(before["total"], 1)

            stats = json_text(client.call_tool(17, "stats", {"project_id": 1}))
            self.assertEqual(stats["total"], 4)
            self.assertEqual(
                stats["by_status"], {"todo": 3, "doing": 0, "done": 1, "blocked": 0}
            )
            self.assertEqual(stats["overdue"], 0)
            self.assertEqual(stats["completion_rate"], 0.25)
            self.assertEqual(stats["completion_percent"], 25.0)
            self.assertEqual(stats["today"], TODAY)

            deleted = json_text(client.call_tool(18, "delete_task", {"id": 4}))
            self.assertTrue(deleted["hard_deleted"])
            self.assertEqual(deleted["removed_dependency_edges"], 1)
            after_delete = json_text(
                client.call_tool(19, "list_tasks", {"project_id": 1})
            )
            self.assertEqual(after_delete["total"], 3)

            # Tool errors -> isError: true; server stays usable.
            error_calls = [
                (20, "add_project", {}),
                (21, "add_task", {"project_id": 99, "title": "x"}),
                (22, "update_task", {"id": 2, "status": "bad"}),
                (23, "update_task", {"id": 1}),
                (24, "schedule", {"days": 0}),
                (25, "delete_task", {"id": 4}),
                (26, "no_such_tool", {}),
            ]
            for request_id, tool, arguments in error_calls:
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    self.assertIn("Error:", result["content"][0]["text"])

            ping = client.request(27, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(28, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            client.send_raw("{not valid json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            invalid_params = client.request(
                29, "tools/call", {"name": "list_tasks", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)
            still_alive = client.request(30, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(os.path.exists(self.db_path))

    def test_mcp_env_defaults_and_bad_today_startup(self):
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(cwd)
        env_db = os.path.join(self.dir, "env.sqlite3")
        client = McpProcess(
            ["serve"],
            cwd=cwd,
            env={
                "AGENT_PLANCRAFT_DB": env_db,
                "AGENT_PLANCRAFT_DATE": "2026-12-24",
            },
        )
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            project = json_text(client.call_tool(2, "add_project", {"name": "环境项目"}))
            self.assertEqual(project["id"], 1)
            task = json_text(
                client.call_tool(
                    3,
                    "add_task",
                    {"project_id": 1, "title": "逾期任务", "due_date": "2026-12-23"},
                )
            )
            self.assertEqual(task["id"], 1)
            stats = json_text(client.call_tool(4, "stats", {}))
            self.assertEqual(stats["today"], "2026-12-24")
            self.assertEqual(stats["overdue"], 1)
            self.assertEqual(stats["total"], 1)
            scheduled_result = client.call_tool(5, "schedule", {"project_id": 1})
            self.assertNotIn("isError", scheduled_result)
            markdown = scheduled_result["content"][0]["text"]
            self.assertTrue(
                markdown.startswith(
                    "# 排期计划 · 环境项目 · 2026-12-24 起 7 天（每日 120 分钟）\n\n"
                )
            )
            self.assertIn("**逾期任务**", markdown)
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(os.path.exists(env_db))

        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--db", os.path.join(self.dir, "x.sqlite3"),
             "--today", "bad-date", "serve"],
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
# CLI tests
# ---------------------------------------------------------------------------


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "cli.sqlite3")

    def _run(self, args, cwd=None, env_extra=None):
        env = os.environ.copy()
        for key in ("AGENT_PLANCRAFT_DB", "AGENT_PLANCRAFT_DATE"):
            env.pop(key, None)
        env["PYTHONIOENCODING"] = "utf-8"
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
        added_project = self._run(
            [
                "--db", self.db_path, "--today", TODAY,
                "add-project", "毕业论文", "--description", "本科毕业论文",
            ]
        )
        self.assertEqual(added_project.returncode, 0, added_project.stderr)
        project = json.loads(added_project.stdout)
        self.assertEqual(project["id"], 1)
        self.assertEqual(project["name"], "毕业论文")

        listed_projects = self._run(["--db", self.db_path, "list-projects"])
        self.assertEqual(listed_projects.returncode, 0, listed_projects.stderr)
        self.assertEqual(json.loads(listed_projects.stdout)["count"], 1)

        added_task = self._run(
            [
                "add-task", "1", "文献综述",
                "--due-date", "2026-12-26", "--priority", "4",
                "--estimate-minutes", "90", "--tags", "论文,阅读",
                "--db", self.db_path, "--today", TODAY,
            ]
        )
        self.assertEqual(added_task.returncode, 0, added_task.stderr)
        task1 = json.loads(added_task.stdout)
        self.assertEqual(task1["id"], 1)
        self.assertEqual(task1["tags"], ["论文", "阅读"])
        self.assertEqual(task1["due_date"], "2026-12-26")
        self.assertEqual(task1["priority"], 4)
        self.assertEqual(task1["estimate_minutes"], 90)

        added_task2 = self._run(
            [
                "add-task", "1", "写提纲", "--estimate-minutes", "60",
                "--depends-on", "1", "--today", TODAY, "--db", self.db_path,
            ]
        )
        self.assertEqual(added_task2.returncode, 0, added_task2.stderr)
        task2 = json.loads(added_task2.stdout)
        self.assertEqual(task2["id"], 2)
        self.assertEqual(task2["depends_on"], [1])

        added_task3 = self._run(
            [
                "add-task", "1", "开题报告", "--estimate-minutes", "30",
                "--depends-on", "2,1", "--due-date", "2026-12-25",
                "--db", self.db_path,
            ]
        )
        self.assertEqual(added_task3.returncode, 0, added_task3.stderr)
        task3 = json.loads(added_task3.stdout)
        self.assertEqual(task3["id"], 3)
        self.assertEqual(task3["depends_on"], [1, 2])

        listed = self._run(
            ["list", "--db", self.db_path, "--today", TODAY]
        )
        self.assertEqual(listed.returncode, 0, listed.stderr)
        list_data = json.loads(listed.stdout)
        self.assertEqual(list_data["total"], 3)
        self.assertEqual([t["id"] for t in list_data["tasks"]], [3, 1, 2])

        before = self._run(
            ["list", "--due-before", "2026-12-26", "--db", self.db_path]
        )
        self.assertEqual(before.returncode, 0, before.stderr)
        before_data = json.loads(before.stdout)
        self.assertEqual([t["id"] for t in before_data["tasks"]], [3])
        self.assertEqual(before_data["total"], 1)

        todo = self._run(
            ["list", "--project-id", "1", "--status", "todo", "--db", self.db_path]
        )
        self.assertEqual(json.loads(todo.stdout)["total"], 3)

        updated2 = self._run(["update", "2", "--status", "done", "--db", self.db_path])
        self.assertEqual(updated2.returncode, 0, updated2.stderr)
        task2_updated = json.loads(updated2.stdout)
        self.assertEqual(task2_updated["status"], "done")
        self.assertIsNotNone(task2_updated["completed_at"])

        ready1 = self._run(["ready", "--db", self.db_path])
        self.assertEqual(ready1.returncode, 0, ready1.stderr)
        ready1_data = json.loads(ready1.stdout)
        self.assertEqual([t["id"] for t in ready1_data["tasks"]], [1])
        self.assertEqual(ready1_data["count"], 1)

        updated1 = self._run(["update", "1", "--status", "done", "--db", self.db_path])
        self.assertEqual(updated1.returncode, 0, updated1.stderr)
        self.assertEqual(json.loads(updated1.stdout)["status"], "done")

        ready2 = self._run(["ready", "--db", self.db_path])
        ready2_data = json.loads(ready2.stdout)
        self.assertEqual([t["id"] for t in ready2_data["tasks"]], [3])

        edited2 = self._run(
            ["update", "2", "--title", "写提纲（修订）", "--priority", "5", "--db", self.db_path]
        )
        self.assertEqual(edited2.returncode, 0, edited2.stderr)
        self.assertEqual(json.loads(edited2.stdout)["title"], "写提纲（修订）")
        self.assertEqual(json.loads(edited2.stdout)["priority"], 5)

        cleared1 = self._run(["update", "1", "--due-date", "", "--db", self.db_path])
        self.assertEqual(cleared1.returncode, 0, cleared1.stderr)
        self.assertIsNone(json.loads(cleared1.stdout)["due_date"])

        scheduled = self._run(
            [
                "--db", self.db_path, "--today", TODAY,
                "schedule", "--project-id", "1", "--start-date", "2026-12-24",
                "--days", "2", "--minutes-per-day", "90",
            ]
        )
        self.assertEqual(scheduled.returncode, 0, scheduled.stderr)
        self.assertEqual(scheduled.stderr, "")
        markdown = scheduled.stdout
        self.assertTrue(
            markdown.startswith(
                "# 排期计划 · 毕业论文 · 2026-12-24 起 2 天（每日 90 分钟）\n\n"
            )
        )
        self.assertIn("排入 1 项 · 预计 30 分钟 · 未排入 0 项", markdown)
        self.assertIn("## 2026-12-24（周四） · 30/90 分钟", markdown)
        self.assertIn("- 1. **开题报告**（#3 · P3 · 30 分钟 · 截止 2026-12-25）", markdown)
        self.assertIn(
            "  - 依赖：#1《文献综述》（已完成）、#2《写提纲（修订）》（已完成）",
            markdown,
        )
        self.assertIn("## 2026-12-25（周五） · 0/90 分钟\n- （无任务）", markdown)

        stats = self._run(
            [
                "--db", self.db_path, "--today", TODAY,
                "stats", "--project-id", "1",
            ]
        )
        self.assertEqual(stats.returncode, 0, stats.stderr)
        stats_data = json.loads(stats.stdout)
        self.assertEqual(stats_data["total"], 3)
        self.assertEqual(
            stats_data["by_status"], {"todo": 1, "doing": 0, "done": 2, "blocked": 0}
        )
        self.assertEqual(stats_data["overdue"], 0)
        self.assertEqual(stats_data["completion_rate"], 0.6667)
        self.assertEqual(stats_data["completion_percent"], 66.7)
        self.assertEqual(stats_data["today"], TODAY)

    def test_cli_env_default_paths_today_precedence_and_errors(self):
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(cwd)
        env_db = os.path.join(self.dir, "env.sqlite3")
        env = {
            "AGENT_PLANCRAFT_DB": env_db,
            "AGENT_PLANCRAFT_DATE": "2026-12-24",
        }
        added = self._run(["add-project", "环境项目"], cwd=cwd, env_extra=env)
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertEqual(json.loads(added.stdout)["id"], 1)
        added_task = self._run(
            ["add-task", "1", "逾期任务", "--due-date", "2026-12-23"],
            cwd=cwd,
            env_extra=env,
        )
        self.assertEqual(added_task.returncode, 0, added_task.stderr)
        stats = self._run(["stats"], cwd=cwd, env_extra=env)
        self.assertEqual(stats.returncode, 0, stats.stderr)
        stats_data = json.loads(stats.stdout)
        self.assertEqual(stats_data["today"], "2026-12-24")
        self.assertEqual(stats_data["overdue"], 1)
        self.assertEqual(stats_data["total"], 1)
        scheduled = self._run(["schedule", "--project-id", "1"], cwd=cwd, env_extra=env)
        self.assertEqual(scheduled.returncode, 0, scheduled.stderr)
        self.assertTrue(
            scheduled.stdout.startswith(
                "# 排期计划 · 环境项目 · 2026-12-24 起 7 天（每日 120 分钟）\n\n"
            )
        )
        self.assertIn("**逾期任务**", scheduled.stdout)
        self.assertIn("截止 2026-12-23 · ⚠ 已逾期", scheduled.stdout)
        self.assertTrue(os.path.exists(env_db))

        # --today (after the subcommand) overrides AGENT_PLANCRAFT_DATE.
        override_env = {"AGENT_PLANCRAFT_DB": env_db, "AGENT_PLANCRAFT_DATE": "2026-12-20"}
        override = self._run(
            ["stats", "--today", "2026-12-24"], cwd=cwd, env_extra=override_env
        )
        self.assertEqual(override.returncode, 0, override.stderr)
        self.assertEqual(json.loads(override.stdout)["today"], "2026-12-24")
        # With the env date (12-20) nothing is overdue; the override (12-24) counts it.
        self.assertEqual(json.loads(override.stdout)["overdue"], 1)
        env_only = self._run(["stats"], cwd=cwd, env_extra=override_env)
        self.assertEqual(json.loads(env_only.stdout)["today"], "2026-12-20")
        self.assertEqual(json.loads(env_only.stdout)["overdue"], 0)

        # No env, no --db, no --today: default .plancraft/plancraft.sqlite3.
        default_cwd = os.path.join(self.dir, "default")
        os.makedirs(default_cwd)
        default_added = self._run(
            ["add-project", "默认库项目", "--today", "2026-12-24"], cwd=default_cwd
        )
        self.assertEqual(default_added.returncode, 0, default_added.stderr)
        self.assertEqual(json.loads(default_added.stdout)["id"], 1)
        default_task = self._run(
            ["add-task", "1", "任务", "--today", "2026-12-24"], cwd=default_cwd
        )
        self.assertEqual(default_task.returncode, 0, default_task.stderr)
        default_projects = self._run(["list-projects"], cwd=default_cwd)
        self.assertEqual(json.loads(default_projects.stdout)["count"], 1)
        default_db = os.path.join(default_cwd, ".plancraft", "plancraft.sqlite3")
        self.assertTrue(os.path.exists(default_db))
        default_stats = self._run(
            ["stats", "--today", "2026-12-24"], cwd=default_cwd
        )
        self.assertEqual(default_stats.returncode, 0, default_stats.stderr)
        self.assertEqual(json.loads(default_stats.stdout)["total"], 1)
        self.assertEqual(json.loads(default_stats.stdout)["today"], "2026-12-24")

        # Errors: exit code 2, stderr only, no stdout.
        bad_invocations = [
            ["--db", self.db_path, "add-project", ""],
            ["--db", self.db_path, "add-task", "99", "x"],
            ["--db", self.db_path, "add-task", "1", "x", "--priority", "9"],
            ["--db", self.db_path, "update", "1", "--status", "bad"],
            ["--db", self.db_path, "update", "1"],
            ["--db", self.db_path, "schedule", "--days", "0"],
            ["--db", self.db_path, "schedule", "--minutes-per-day", "2000"],
            ["--db", self.db_path, "list", "--due-before", "bad"],
            ["--db", self.db_path, "list", "--limit", "0"],
            ["--db", self.db_path, "stats", "--today", "bad-date"],
            ["--db", self.db_path, "--today", "bad-date", "stats"],
            ["--db", self.db_path, "--today", "2026-12-24", "ready", "--project-id", "999"],
            ["--db", self.db_path, "--today", "2026-12-24", "add-task", "1", "x", "--bogus"],
        ]
        for args in bad_invocations:
            with self.subTest(args=args):
                completed = self._run(args)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("error", completed.stderr.lower())
        bad_env = self._run(
            ["list-projects"],
            env_extra={"AGENT_PLANCRAFT_DB": self.db_path, "AGENT_PLANCRAFT_DATE": "bad"},
        )
        self.assertEqual(bad_env.returncode, 2)
        self.assertEqual(bad_env.stdout, "")
        self.assertIn("Error:", bad_env.stderr)


if __name__ == "__main__":
    unittest.main()
