#!/usr/bin/env python3
"""PlanCraft Lite: local task & scheduling MCP plugin (stdlib only).

What it does
------------
* SQLite projects / tasks / task_deps (DAG, multiple dependencies per task).
* Tasks have status todo/doing/done/blocked, priority 1-5 (default 3),
  optional due_date (stored as YYYY-MM-DD), optional estimate_minutes, tags,
  created_at / updated_at / completed_at.
* MCP tools: add_project, list_projects, add_task, update_task, delete_task,
  list_tasks, ready_tasks, schedule, stats.
* ``schedule`` returns a readable Markdown plan built with a deterministic
  heuristic: topological order (Kahn) + due date/priority ordering + a daily
  minute budget. Missing estimates default to 30 minutes. Unfinished
  dependencies are never scheduled after their dependents; cycles (possible
  only via external DB edits) are detected and reported without crashing.
* delete_task is a HARD delete and also removes every dependency edge that
  references the task.
* CLI: serve / add-project / add-task / list-projects / list / update /
  ready / schedule / stats. Current date can be injected with --today or the
  AGENT_PLANCRAFT_DATE environment variable; DB path with --db or
  AGENT_PLANCRAFT_DB.
* MCP stdio is newline-delimited JSON-RPC 2.0; stdout carries JSON-RPC only;
  tool execution errors return isError: true.

Inspired by rallegretti/PlanCraft (https://github.com/rallegretti/PlanCraft)
and its "project planning & scheduling + MCP" idea. This is an independent
Python implementation; no Rust source code or README text was copied.
"""

from __future__ import annotations

import argparse
import heapq
import json
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__version__ = "0.1.0"
SERVER_NAME = "plancraft-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_DB_RELATIVE = os.path.join(".plancraft", "plancraft.sqlite3")

DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 1000
DEFAULT_READY_LIMIT = 20
MAX_READY_LIMIT = 500

DEFAULT_SCHEDULE_DAYS = 7
MAX_SCHEDULE_DAYS = 60
DEFAULT_MINUTES_PER_DAY = 120
MAX_MINUTES_PER_DAY = 1440
DEFAULT_ESTIMATE_MINUTES = 30
MIN_ESTIMATE_MINUTES = 1
MAX_ESTIMATE_MINUTES = 43200  # 30 days

STATUSES = ("todo", "doing", "done", "blocked")
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
MAX_TAGS = 20
MAX_TAG_LENGTH = 40

UNSET = object()


class PlanCraftError(ValueError):
    """A user-facing validation or tool-execution error."""


# ---------------------------------------------------------------------------
# Timestamp / date helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _now_from(value: Any, field: str = "now") -> str:
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    if not isinstance(value, str) or not value.strip():
        raise PlanCraftError(f"{field} must be a datetime or ISO-8601 string")
    raw = value.strip()
    candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise PlanCraftError(f"{field} is not a valid ISO-8601 datetime: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def normalize_date(value: Any, field: str) -> str:
    """Normalize a date / ISO-8601 datetime to ``YYYY-MM-DD``.

    Date-only values are kept as-is. Datetimes with a timezone are converted
    to UTC before taking the date; naive datetimes use their own date.
    """
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
        return dt.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise PlanCraftError(f"{field} must be a date string (YYYY-MM-DD)")
    raw = value.strip()
    if not raw:
        raise PlanCraftError(f"{field} must not be empty")
    candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError as exc:
            raise PlanCraftError(
                f"{field} is not a valid date (expected YYYY-MM-DD): {value!r}"
            ) from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.date().isoformat()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# ---------------------------------------------------------------------------
# Argument helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise PlanCraftError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise PlanCraftError(f"{field} must be an integer")
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    raise PlanCraftError(f"{field} must be an integer")


def _int_in_range(value: Any, field: str, minimum: int, maximum: int) -> int:
    if value is None:
        raise PlanCraftError(f"{field} is required")
    number = _as_int(value, field)
    if number < minimum or number > maximum:
        raise PlanCraftError(f"{field} must be between {minimum} and {maximum}")
    return number


def _require_title(value: Any, field: str = "title") -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlanCraftError(f"{field} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any, field: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PlanCraftError(f"{field} must be a string")
    cleaned = value.strip()
    return cleaned or None


def _optional_due(value: Any, field: str = "due_date") -> Optional[str]:
    if _is_blank(value):
        return None
    return normalize_date(value, field)


def _optional_estimate(value: Any, field: str = "estimate_minutes") -> Optional[int]:
    if _is_blank(value):
        return None
    return _int_in_range(value, field, MIN_ESTIMATE_MINUTES, MAX_ESTIMATE_MINUTES)


def _validate_status(value: Any) -> str:
    if not isinstance(value, str):
        raise PlanCraftError("status must be one of: " + ", ".join(STATUSES))
    cleaned = value.strip().lower()
    if cleaned not in STATUSES:
        raise PlanCraftError(
            f"invalid status {value!r}; expected one of: " + ", ".join(STATUSES)
        )
    return cleaned


def _normalize_tags(tags: Any) -> List[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        parts = tags.split(",")
    elif isinstance(tags, (list, tuple)):
        parts = []
        for item in tags:
            if item is None:
                continue
            if not isinstance(item, str):
                raise PlanCraftError("tags must be strings")
            parts.extend(item.split(","))
    else:
        raise PlanCraftError("tags must be a list of strings or a comma-separated string")
    result: List[str] = []
    for part in parts:
        tag = part.strip()[:MAX_TAG_LENGTH]
        if tag and tag not in result:
            result.append(tag)
    return result[:MAX_TAGS]


def _normalize_depends(value: Any) -> List[int]:
    if value is None:
        return []
    if isinstance(value, str):
        if not value.strip():
            return []
        raw_items: List[Any] = [part for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        raw_items = list(value)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        raw_items = [value]
    else:
        raise PlanCraftError("depends_on must be an int, a list of task IDs, or a comma-separated string")
    result: List[int] = []
    for item in raw_items:
        dep = _as_int(item, "depends_on")
        if dep < 1:
            raise PlanCraftError("depends_on task IDs must be positive integers")
        if dep not in result:
            result.append(dep)
    return result


def _load_tags(raw: Any) -> List[str]:
    try:
        value = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, str)]


def resolve_db_path(db: Optional[str] = None) -> str:
    if db:
        raw = db
    else:
        env = os.environ.get("AGENT_PLANCRAFT_DB", "")
        raw = env.strip() if env and env.strip() else DEFAULT_DB_RELATIVE
    return os.path.expanduser(str(raw))


def resolve_today(today: Optional[str] = None) -> Optional[str]:
    """Return an explicit/env date (YYYY-MM-DD) or None for system date."""
    if today is not None and str(today).strip():
        return normalize_date(today, "today")
    env = os.environ.get("AGENT_PLANCRAFT_DATE", "")
    if env and env.strip():
        return normalize_date(env.strip(), "AGENT_PLANCRAFT_DATE")
    return None


# ---------------------------------------------------------------------------
# SQLite schema / helpers
# ---------------------------------------------------------------------------


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id       INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title            TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'todo'
                     CHECK (status IN ('todo', 'doing', 'done', 'blocked')),
    priority         INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    due_date         TEXT,
    estimate_minutes INTEGER,
    tags             TEXT NOT NULL DEFAULT '[]',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    completed_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks (project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks (due_date);
CREATE TABLE IF NOT EXISTS task_deps (
    task_id       INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, depends_on_id),
    CHECK (task_id != depends_on_id)
);
CREATE INDEX IF NOT EXISTS idx_task_deps_dep ON task_deps (depends_on_id);
"""


class PlanCraft:
    """Project/task store with dependency-aware heuristic scheduling."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        today: Optional[str] = None,
        now_fn: Optional[Any] = None,
    ):
        self.db_path = resolve_db_path(db_path)
        self._today_fixed = resolve_today(today)
        self.now_fn = now_fn if now_fn is not None else utc_now
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.conn.execute("PRAGMA busy_timeout = 5000")
            self.conn.executescript(SCHEMA)
            self.conn.commit()
        except Exception:
            self.conn.close()
            raise

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "PlanCraft":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _now(self) -> str:
        value = self.now_fn()
        return _now_from(value, "now")

    def today(self) -> date:
        if getattr(self, "today_fn", None) is not None:
            value = self.today_fn()
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            return date.fromisoformat(normalize_date(value, "today"))
        if self._today_fixed:
            return date.fromisoformat(self._today_fixed)
        return date.today()

    def today_iso(self) -> str:
        return self.today().isoformat()

    # -- projects ----------------------------------------------------------

    def add_project(self, name: Any, description: Any = None) -> Dict[str, Any]:
        project_name = _require_title(name, "name")
        description_value = _optional_text(description, "description")
        now = self._now()
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO projects (name, description, created_at) VALUES (?, ?, ?)",
                (project_name, description_value, now),
            )
        row = self._project_row(cursor.lastrowid)
        return self._project_dict(row)

    def _project_row(self, project_id: Any) -> sqlite3.Row:
        pid = _as_int(project_id, "project_id")
        if pid < 1:
            raise PlanCraftError("project_id must be a positive integer")
        row = self.conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise PlanCraftError(f"project #{pid} not found")
        return row

    @staticmethod
    def _project_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "created_at": row["created_at"],
        }

    def list_projects(self) -> Dict[str, Any]:
        rows = self.conn.execute("SELECT * FROM projects ORDER BY id").fetchall()
        return {"projects": [self._project_dict(row) for row in rows], "count": len(rows)}

    # -- tasks -------------------------------------------------------------

    def _task_row(self, task_id: Any) -> sqlite3.Row:
        tid = _as_int(task_id, "id")
        if tid < 1:
            raise PlanCraftError("task id must be a positive integer")
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        if row is None:
            raise PlanCraftError(f"task #{tid} not found")
        return row

    def _task_deps(self, task_id: int) -> List[int]:
        rows = self.conn.execute(
            "SELECT depends_on_id FROM task_deps WHERE task_id = ? ORDER BY depends_on_id",
            (task_id,),
        ).fetchall()
        return [int(row[0]) for row in rows]

    def _task_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "title": row["title"],
            "status": row["status"],
            "priority": row["priority"],
            "due_date": row["due_date"],
            "estimate_minutes": row["estimate_minutes"],
            "tags": _load_tags(row["tags"]),
            "depends_on": self._task_deps(row["id"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def add_task(
        self,
        project_id: Any,
        title: Any,
        *,
        due_date: Any = None,
        priority: Any = 3,
        estimate_minutes: Any = None,
        depends_on: Any = None,
        tags: Any = None,
    ) -> Dict[str, Any]:
        project = self._project_row(project_id)
        title_value = _require_title(title, "title")
        due_value = _optional_due(due_date)
        priority_value = _int_in_range(priority, "priority", 1, 5)
        estimate_value = _optional_estimate(estimate_minutes)
        dep_ids = _normalize_depends(depends_on)
        tag_list = _normalize_tags(tags)
        now = self._now()
        with self.conn:
            if dep_ids:
                placeholders = ",".join("?" for _ in dep_ids)
                rows = self.conn.execute(
                    f"SELECT id, project_id FROM tasks WHERE id IN ({placeholders})",
                    dep_ids,
                ).fetchall()
                found = {int(row["id"]): int(row["project_id"]) for row in rows}
                missing = [dep for dep in dep_ids if dep not in found]
                if missing:
                    raise PlanCraftError(
                        "depends_on task(s) not found: " + ", ".join(f"#{dep}" for dep in missing)
                    )
                other_project = [dep for dep in dep_ids if found[dep] != project["id"]]
                if other_project:
                    raise PlanCraftError(
                        "depends_on task(s) must belong to the same project "
                        f"#{project['id']}: " + ", ".join(f"#{dep}" for dep in other_project)
                    )
            cursor = self.conn.execute(
                """
                INSERT INTO tasks
                    (project_id, title, status, priority, due_date, estimate_minutes,
                     tags, created_at, updated_at, completed_at)
                VALUES (?, ?, 'todo', ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    project["id"],
                    title_value,
                    priority_value,
                    due_value,
                    estimate_value,
                    json.dumps(tag_list, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid)
            for dep in dep_ids:
                self.conn.execute(
                    "INSERT INTO task_deps (task_id, depends_on_id) VALUES (?, ?)",
                    (new_id, dep),
                )
        return self._task_dict(self._task_row(new_id))

    def update_task(
        self,
        task_id: Any,
        *,
        title: Any = UNSET,
        status: Any = UNSET,
        due_date: Any = UNSET,
        priority: Any = UNSET,
        estimate_minutes: Any = UNSET,
    ) -> Dict[str, Any]:
        row = self._task_row(task_id)
        provided = any(
            value is not UNSET
            for value in (title, status, due_date, priority, estimate_minutes)
        )
        if not provided:
            raise PlanCraftError(
                "nothing to update: provide at least one of title, status, due_date, priority, estimate_minutes"
            )
        now = self._now()
        updates: Dict[str, Any] = {"updated_at": now}
        if title is not UNSET:
            updates["title"] = _require_title(title, "title")
        if status is not UNSET:
            new_status = _validate_status(status)
            if new_status != row["status"]:
                updates["status"] = new_status
                if new_status == "done":
                    updates["completed_at"] = row["completed_at"] or now
                else:
                    updates["completed_at"] = None
            elif new_status == "done" and row["completed_at"] is None:
                updates["completed_at"] = now
        if due_date is not UNSET:
            updates["due_date"] = _optional_due(due_date)
        if priority is not UNSET:
            updates["priority"] = _int_in_range(priority, "priority", 1, 5)
        if estimate_minutes is not UNSET:
            updates["estimate_minutes"] = _optional_estimate(estimate_minutes)
        assignments = ", ".join(f"{column} = ?" for column in updates)
        with self.conn:
            self.conn.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?",
                list(updates.values()) + [row["id"]],
            )
        return self._task_dict(self._task_row(row["id"]))

    def delete_task(self, task_id: Any) -> Dict[str, Any]:
        """Hard-delete a task and all dependency edges that reference it."""
        row = self._task_row(task_id)
        with self.conn:
            edge_count = self.conn.execute(
                "SELECT COUNT(*) FROM task_deps WHERE task_id = ? OR depends_on_id = ?",
                (row["id"], row["id"]),
            ).fetchone()[0]
            # Manual cleanup in addition to ON DELETE CASCADE.
            self.conn.execute(
                "DELETE FROM task_deps WHERE task_id = ? OR depends_on_id = ?",
                (row["id"], row["id"]),
            )
            self.conn.execute("DELETE FROM tasks WHERE id = ?", (row["id"],))
        return {
            "deleted": row["id"],
            "title": row["title"],
            "hard_deleted": True,
            "removed_dependency_edges": int(edge_count),
        }

    def list_tasks(
        self,
        project_id: Any = None,
        status: Any = None,
        due_before: Any = None,
        limit: Any = DEFAULT_LIST_LIMIT,
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIST_LIMIT)
        clauses: List[str] = []
        params: List[Any] = []
        if project_id is not None:
            project = self._project_row(project_id)
            clauses.append("project_id = ?")
            params.append(project["id"])
        if status is not None:
            clauses.append("status = ?")
            params.append(_validate_status(status))
        if not _is_blank(due_before):
            before = normalize_date(due_before, "due_before")
            clauses.append("due_date IS NOT NULL AND due_date < ?")
            params.append(before)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        total = self.conn.execute(
            "SELECT COUNT(*) FROM tasks" + where, params
        ).fetchone()[0]
        rows = self.conn.execute(
            "SELECT * FROM tasks"
            + where
            + " ORDER BY (due_date IS NULL), due_date ASC, priority DESC, id ASC LIMIT ?",
            params + [limit_value],
        ).fetchall()
        return {
            "tasks": [self._task_dict(row) for row in rows],
            "count": len(rows),
            "total": int(total),
        }

    def ready_tasks(self, project_id: Any = None, limit: Any = DEFAULT_READY_LIMIT) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_READY_LIMIT)
        clauses = [
            "t.status = 'todo'",
            "NOT EXISTS (SELECT 1 FROM task_deps d JOIN tasks dt ON dt.id = d.depends_on_id "
            "WHERE d.task_id = t.id AND dt.status != 'done')",
        ]
        params: List[Any] = []
        if project_id is not None:
            project = self._project_row(project_id)
            clauses.append("t.project_id = ?")
            params.append(project["id"])
        rows = self.conn.execute(
            "SELECT t.* FROM tasks t WHERE "
            + " AND ".join(clauses)
            + " ORDER BY (t.due_date IS NULL), t.due_date ASC, t.priority DESC, t.id ASC LIMIT ?",
            params + [limit_value],
        ).fetchall()
        return {"tasks": [self._task_dict(row) for row in rows], "count": len(rows)}

    def stats(self, project_id: Any = None) -> Dict[str, Any]:
        project = self._project_row(project_id) if project_id is not None else None
        params: List[Any] = []
        base_where = ""
        if project is not None:
            base_where = " WHERE project_id = ?"
            params.append(project["id"])
        counts = {status: 0 for status in STATUSES}
        for row in self.conn.execute(
            "SELECT status, COUNT(*) FROM tasks" + base_where + " GROUP BY status", params
        ):
            if row[0] in counts:
                counts[row[0]] = int(row[1])
        total = sum(counts.values())
        today = self.today_iso()
        overdue_where = base_where + (" AND" if base_where else " WHERE")
        overdue_where += " status != 'done' AND due_date IS NOT NULL AND due_date < ?"
        overdue = self.conn.execute(
            "SELECT COUNT(*) FROM tasks" + overdue_where, params + [today]
        ).fetchone()[0]
        done = counts["done"]
        return {
            "project_id": project["id"] if project is not None else None,
            "total": total,
            "by_status": counts,
            "overdue": int(overdue),
            "completion_rate": round(done / total, 4) if total else 0.0,
            "completion_percent": round(done * 100 / total, 1) if total else 0.0,
            "today": today,
        }

    # -- scheduling --------------------------------------------------------

    def compute_schedule(
        self,
        project_id: Any = None,
        start_date: Any = None,
        days: Any = DEFAULT_SCHEDULE_DAYS,
        minutes_per_day: Any = DEFAULT_MINUTES_PER_DAY,
    ) -> Dict[str, Any]:
        """Deterministic heuristic schedule data (used by schedule())."""
        project = self._project_row(project_id) if project_id is not None else None
        today = self.today_iso()
        if _is_blank(start_date):
            start = today
        else:
            start = normalize_date(start_date, "start_date")
        days_value = _int_in_range(days, "days", 1, MAX_SCHEDULE_DAYS)
        budget = _int_in_range(
            minutes_per_day, "minutes_per_day", 1, MAX_MINUTES_PER_DAY
        )

        if project is not None:
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE project_id = ? ORDER BY id", (project["id"],)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
        all_tasks: Dict[int, Dict[str, Any]] = {
            int(row["id"]): self._task_dict(row) for row in rows
        }
        active_ids = [tid for tid, task in all_tasks.items() if task["status"] != "done"]
        active_set = set(active_ids)

        # Edges only between active tasks; dependencies that are done (or were
        # removed with a deleted task) are already satisfied.
        deps_active: Dict[int, List[int]] = {
            tid: [dep for dep in all_tasks[tid]["depends_on"] if dep in active_set]
            for tid in active_ids
        }
        dependents: Dict[int, List[int]] = {tid: [] for tid in active_ids}
        indegree: Dict[int, int] = {}
        for tid in active_ids:
            indegree[tid] = len(deps_active[tid])
            for dep in deps_active[tid]:
                dependents[dep].append(tid)

        def priority_key(tid: int) -> Tuple[str, int, int]:
            task = all_tasks[tid]
            return (task["due_date"] or "9999-12-31", -int(task["priority"]), tid)

        heap: List[Tuple[str, int, int]] = [
            priority_key(tid) for tid in active_ids if indegree[tid] == 0
        ]
        heapq.heapify(heap)
        topo: List[int] = []
        while heap:
            _due_key, _neg_priority, tid = heapq.heappop(heap)
            topo.append(tid)
            for dependent in dependents[tid]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    heapq.heappush(heap, priority_key(dependent))

        visited = set(topo)
        remaining = [tid for tid in active_ids if tid not in visited]

        # Tarjan SCC on the residual graph (cycle detection; defensive — the
        # public API cannot create cycles, but corrupted/edited DBs can).
        residual = set(remaining)
        index_counter = [0]
        stack: List[int] = []
        on_stack = set()
        indices: Dict[int, int] = {}
        low: Dict[int, int] = {}
        sccs: List[List[int]] = []

        def strongconnect(node: int) -> None:
            indices[node] = low[node] = index_counter[0]
            index_counter[0] += 1
            stack.append(node)
            on_stack.add(node)
            for nxt in deps_active[node]:
                if nxt not in residual:
                    continue
                if nxt not in indices:
                    strongconnect(nxt)
                    low[node] = min(low[node], low[nxt])
                elif nxt in on_stack:
                    low[node] = min(low[node], indices[nxt])
            if low[node] == indices[node]:
                component: List[int] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                sccs.append(component)

        for node in remaining:
            if node not in indices:
                strongconnect(node)

        cycles: List[Dict[str, List[int]]] = []
        cycle_ids = set()
        for component in sccs:
            self_loop = len(component) == 1 and component[0] in deps_active[component[0]]
            if len(component) > 1 or self_loop:
                sorted_ids = sorted(component)
                cycles.append({"tasks": sorted_ids})
                cycle_ids.update(sorted_ids)
        cycles.sort(key=lambda group: group["tasks"][0])

        start_day = date.fromisoformat(start)
        slots: List[Dict[str, Any]] = []
        for offset in range(days_value):
            current = start_day + timedelta(days=offset)
            slots.append(
                {
                    "date": current.isoformat(),
                    "weekday": WEEKDAYS[current.weekday()],
                    "budget_minutes": budget,
                    "used_minutes": 0,
                    "remaining_minutes": budget,
                    "over_budget": False,
                    "items": [],
                }
            )

        scheduled: List[Dict[str, Any]] = []
        scheduled_ids = set()
        unscheduled: List[Dict[str, Any]] = []
        current_slot = 0

        for tid in topo:
            task = all_tasks[tid]
            pending_deps = [dep for dep in deps_active[tid] if dep not in scheduled_ids]
            if pending_deps:
                unscheduled.append(
                    {
                        "task": task,
                        "reason": "dependency_unscheduled",
                        "depends_on": pending_deps,
                    }
                )
                continue
            estimate = (
                task["estimate_minutes"]
                if task["estimate_minutes"] is not None
                else DEFAULT_ESTIMATE_MINUTES
            )
            default_estimate = task["estimate_minutes"] is None
            chosen: Optional[int] = None
            for slot_index in range(current_slot, days_value):
                slot = slots[slot_index]
                if estimate <= slot["remaining_minutes"]:
                    chosen = slot_index
                    break
                if estimate > budget and not slot["items"]:
                    # A task larger than one day's budget is placed alone on a
                    # fresh day and flagged as over budget.
                    chosen = slot_index
                    break
            if chosen is None:
                unscheduled.append(
                    {"task": task, "reason": "budget_exceeded", "depends_on": []}
                )
                continue
            slot = slots[chosen]
            over_budget = estimate > slot["remaining_minutes"]
            dep_info = []
            for dep in task["depends_on"]:
                dep_task = all_tasks.get(dep)
                if dep_task is not None:
                    dep_info.append(
                        {
                            "id": dep,
                            "title": dep_task["title"],
                            "status": dep_task["status"],
                        }
                    )
            entry = {
                "order": len(scheduled) + 1,
                "date": slot["date"],
                "slot_index": chosen,
                "task": task,
                "minutes": estimate,
                "default_estimate": default_estimate,
                "over_budget": over_budget,
                "depends_on_info": dep_info,
            }
            slot["items"].append(entry)
            slot["used_minutes"] += estimate
            slot["remaining_minutes"] = max(0, slot["budget_minutes"] - slot["used_minutes"])
            slot["over_budget"] = slot["over_budget"] or over_budget
            scheduled.append(entry)
            scheduled_ids.add(tid)
            current_slot = chosen

        for tid in remaining:
            task = all_tasks[tid]
            if tid in cycle_ids:
                group = next(
                    (group["tasks"] for group in cycles if tid in group["tasks"]), [tid]
                )
                unscheduled.append(
                    {"task": task, "reason": "cycle", "depends_on": [], "cycle": group}
                )
            else:
                pending = [dep for dep in deps_active[tid] if dep not in scheduled_ids]
                unscheduled.append(
                    {"task": task, "reason": "blocked_by_cycle", "depends_on": pending}
                )
        unscheduled.sort(key=lambda item: int(item["task"]["id"]))

        return {
            "project": (
                {"id": project["id"], "name": project["name"]} if project is not None else None
            ),
            "today": today,
            "start_date": start,
            "horizon_days": days_value,
            "minutes_per_day": budget,
            "slots": slots,
            "scheduled": scheduled,
            "unscheduled": unscheduled,
            "cycles": cycles,
            "cycle_task_ids": sorted(cycle_ids),
            "total_scheduled": len(scheduled),
            "total_minutes": sum(int(item["minutes"]) for item in scheduled),
            "total_unscheduled": len(unscheduled),
        }

    def schedule(
        self,
        project_id: Any = None,
        start_date: Any = None,
        days: Any = DEFAULT_SCHEDULE_DAYS,
        minutes_per_day: Any = DEFAULT_MINUTES_PER_DAY,
    ) -> str:
        data = self.compute_schedule(
            project_id=project_id,
            start_date=start_date,
            days=days,
            minutes_per_day=minutes_per_day,
        )
        return render_schedule_markdown(data)


def _task_meta(task: Mapping[str, Any], minutes: int, default_estimate: bool) -> str:
    parts = [
        f"#{task['id']}",
        f"P{task['priority']}",
        f"{minutes} 分钟" + ("（默认）" if default_estimate else ""),
    ]
    if task["due_date"]:
        parts.append(f"截止 {task['due_date']}")
    else:
        parts.append("无截止")
    if task["status"] != "todo":
        parts.append(f"状态：{task['status']}")
    if task["tags"]:
        parts.append("标签：" + "、".join(task["tags"]))
    return " · ".join(parts)


def render_schedule_markdown(data: Mapping[str, Any]) -> str:
    header = "# 排期计划"
    if data["project"] is not None:
        header += f" · {data['project']['name']}"
    header += (
        f" · {data['start_date']} 起 {data['horizon_days']} 天"
        f"（每日 {data['minutes_per_day']} 分钟）"
    )
    lines = [header, ""]
    summary = (
        f"排入 {data['total_scheduled']} 项 · 预计 {data['total_minutes']} 分钟"
        f" · 未排入 {data['total_unscheduled']} 项"
    )
    if data["cycles"]:
        summary += f" · 循环依赖 {len(data['cycles'])} 组"
    lines.append(summary)
    lines.append(
        f"（今日：{data['today']}；启发式排期：拓扑顺序 + 截止/优先级 + 每日分钟预算，不是最优解）"
    )

    if not data["scheduled"] and not data["unscheduled"]:
        lines.extend(["", "没有未完成的任务可排期。"])
        return "\n".join(lines) + "\n"

    title_by_id: Dict[int, str] = {}
    for entry in data["scheduled"]:
        title_by_id[int(entry["task"]["id"])] = entry["task"]["title"]
    for item in data["unscheduled"]:
        title_by_id[int(item["task"]["id"])] = item["task"]["title"]

    if data["cycles"]:
        lines.extend(["", "## 依赖问题"])
        for group in data["cycles"]:
            names = "、".join(
                f"#{tid}《{title_by_id.get(tid, '?')}》" for tid in group["tasks"]
            )
            lines.append(f"- 循环依赖：{names}（相关任务均未排期）")

    today = data["today"]
    for slot in data["slots"]:
        day_header = (
            f"## {slot['date']}（{slot['weekday']}） · "
            f"{slot['used_minutes']}/{slot['budget_minutes']} 分钟"
        )
        if slot["over_budget"]:
            day_header += " · ⚠ 超出预算"
        lines.extend(["", day_header])
        if not slot["items"]:
            lines.append("- （无任务）")
            continue
        for entry in slot["items"]:
            task = entry["task"]
            meta = _task_meta(task, int(entry["minutes"]), bool(entry["default_estimate"]))
            extra: List[str] = []
            if task["due_date"] and task["due_date"] < today:
                extra.append("⚠ 已逾期")
            if entry["over_budget"]:
                extra.append("⚠ 超出当日预算")
            if extra:
                meta += " · " + " · ".join(extra)
            lines.append(f"- {entry['order']}. **{task['title']}**（{meta}）")
            if entry["depends_on_info"]:
                dep_text = "、".join(
                    f"#{dep['id']}《{dep['title']}》"
                    + ("（已完成）" if dep["status"] == "done" else "")
                    for dep in entry["depends_on_info"]
                )
                lines.append(f"  - 依赖：{dep_text}")

    if data["unscheduled"]:
        lines.extend(["", "## 未排入的任务"])
        for item in data["unscheduled"]:
            task = item["task"]
            minutes = (
                task["estimate_minutes"]
                if task["estimate_minutes"] is not None
                else DEFAULT_ESTIMATE_MINUTES
            )
            meta = _task_meta(task, int(minutes), task["estimate_minutes"] is None)
            reason = item["reason"]
            if reason == "cycle":
                reason_text = "循环依赖：" + "、".join(
                    f"#{tid}" for tid in item.get("cycle", [task["id"]])
                )
            elif reason == "blocked_by_cycle":
                reason_text = "受循环依赖影响，等待：" + "、".join(
                    f"#{dep}" for dep in item["depends_on"]
                )
            elif reason == "dependency_unscheduled":
                reason_text = "前置任务未排入：" + "、".join(
                    f"#{dep}" for dep in item["depends_on"]
                )
            else:
                reason_text = (
                    f"超出 {data['horizon_days']} 天 × {data['minutes_per_day']} 分钟预算"
                )
            lines.append(f"- **{task['title']}**（{meta}）— {reason_text}")

    return "\n".join(lines) + "\n"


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


_STATUS_SCHEMA = {
    "type": "string",
    "enum": list(STATUSES),
    "description": "Task status: todo, doing, done or blocked.",
}

TOOLS: List[Dict[str, Any]] = [
    _tool(
        "add_project",
        "Add project",
        "Create a local project.",
        {
            "name": {"type": "string", "description": "Project name (non-empty)."},
            "description": {"type": "string", "description": "Optional description."},
        },
        required=("name",),
    ),
    _tool(
        "list_projects",
        "List projects",
        "List all projects ordered by id.",
        {},
    ),
    _tool(
        "add_task",
        "Add task",
        "Create a task in a project. Status starts as todo. Dependencies must "
        "exist and belong to the same project; they form a DAG.",
        {
            "project_id": {"type": "integer", "minimum": 1, "description": "Project ID."},
            "title": {"type": "string", "description": "Task title (non-empty)."},
            "due_date": {
                "type": "string",
                "description": "Optional due date (YYYY-MM-DD or ISO-8601 datetime; datetimes with timezone are converted to UTC date).",
            },
            "priority": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "default": 3,
                "description": "Priority 1-5, higher is more important. Default 3.",
            },
            "estimate_minutes": {
                "type": "integer",
                "minimum": MIN_ESTIMATE_MINUTES,
                "maximum": MAX_ESTIMATE_MINUTES,
                "description": "Optional estimate in minutes (scheduling defaults to 30 when unset).",
            },
            "depends_on": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1},
                "description": "Optional IDs of tasks this task depends on (same project).",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional tags.",
            },
        },
        required=("project_id", "title"),
    ),
    _tool(
        "update_task",
        "Update task",
        "Update one or more fields of a task. Setting status to done fills "
        "completed_at; moving away from done clears it. Pass due_date or "
        "estimate_minutes as null (or empty string) to clear them.",
        {
            "id": {"type": "integer", "minimum": 1, "description": "Task ID."},
            "title": {"type": "string", "description": "New title."},
            "status": _STATUS_SCHEMA,
            "due_date": {
                "type": ["string", "null"],
                "description": "New due date, or null/empty string to clear.",
            },
            "priority": {"type": "integer", "minimum": 1, "maximum": 5},
            "estimate_minutes": {
                "type": ["integer", "null"],
                "minimum": MIN_ESTIMATE_MINUTES,
                "maximum": MAX_ESTIMATE_MINUTES,
                "description": "New estimate in minutes, or null/empty string to clear.",
            },
        },
        required=("id",),
    ),
    _tool(
        "delete_task",
        "Delete task",
        "HARD-delete a task by ID. Every dependency edge referencing it "
        "(as task or as dependency) is removed as well; other tasks that "
        "depended on it become unblocked. This cannot be undone.",
        {
            "id": {"type": "integer", "minimum": 1, "description": "Task ID."},
        },
        required=("id",),
    ),
    _tool(
        "list_tasks",
        "List tasks",
        "List tasks with optional filters, ordered by due date (no due last), "
        "priority (high first), id. due_before keeps tasks whose due_date is "
        "strictly earlier than the given date.",
        {
            "project_id": {"type": "integer", "minimum": 1, "description": "Filter by project."},
            "status": _STATUS_SCHEMA,
            "due_before": {
                "type": "string",
                "description": "Date/datetime; keeps tasks with due_date < that date.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_LIMIT,
                "default": DEFAULT_LIST_LIMIT,
                "description": "Maximum tasks to return (default 100).",
            },
        },
    ),
    _tool(
        "ready_tasks",
        "Ready tasks",
        "List todo tasks whose dependencies are all done, ordered by due date "
        "(no due last), priority (high first), id.",
        {
            "project_id": {"type": "integer", "minimum": 1, "description": "Filter by project."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_READY_LIMIT,
                "default": DEFAULT_READY_LIMIT,
                "description": "Maximum tasks to return (default 20).",
            },
        },
    ),
    _tool(
        "schedule",
        "Schedule",
        "Return a readable Markdown schedule for unfinished tasks using a "
        "heuristic: topological order + due date/priority + daily minute "
        "budget. Missing estimates count as 30 minutes. Dependencies are "
        "never scheduled after their dependents; cycle dependencies are "
        "reported without failing. Tasks that do not fit are listed as "
        "unscheduled.",
        {
            "project_id": {"type": "integer", "minimum": 1, "description": "Optional project filter; omit for all projects."},
            "start_date": {"type": "string", "description": "First day (YYYY-MM-DD); defaults to today."},
            "days": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_SCHEDULE_DAYS,
                "default": DEFAULT_SCHEDULE_DAYS,
                "description": "Horizon in days (default 7).",
            },
            "minutes_per_day": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MINUTES_PER_DAY,
                "default": DEFAULT_MINUTES_PER_DAY,
                "description": "Daily minute budget (default 120).",
            },
        },
    ),
    _tool(
        "stats",
        "Stats",
        "Return task counts: total, by_status, overdue (unfinished with "
        "due_date < today), completion_rate (0-1) and completion_percent.",
        {
            "project_id": {"type": "integer", "minimum": 1, "description": "Optional project filter."},
        },
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _arg_or(args: Mapping[str, Any], key: str, default: Any) -> Any:
    value = args.get(key)
    return default if value is None else value


def execute_tool(app: PlanCraft, name: Any, arguments: Any) -> str:
    if not isinstance(name, str) or not name:
        raise PlanCraftError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise PlanCraftError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise PlanCraftError("arguments must be an object")
    args = arguments

    if name == "add_project":
        if "name" not in args:
            raise PlanCraftError("missing required argument: name")
        return _dumps(app.add_project(args.get("name"), description=args.get("description")))
    if name == "list_projects":
        return _dumps(app.list_projects())
    if name == "add_task":
        for required_key in ("project_id", "title"):
            if required_key not in args:
                raise PlanCraftError(f"missing required argument: {required_key}")
        return _dumps(
            app.add_task(
                args.get("project_id"),
                args.get("title"),
                due_date=args.get("due_date"),
                priority=_arg_or(args, "priority", 3),
                estimate_minutes=args.get("estimate_minutes"),
                depends_on=args.get("depends_on"),
                tags=args.get("tags"),
            )
        )
    if name == "update_task":
        if "id" not in args:
            raise PlanCraftError("missing required argument: id")
        kwargs: Dict[str, Any] = {}
        for key in ("title", "status", "due_date", "priority", "estimate_minutes"):
            if key in args:
                kwargs[key] = args[key]
        return _dumps(app.update_task(args.get("id"), **kwargs))
    if name == "delete_task":
        if "id" not in args:
            raise PlanCraftError("missing required argument: id")
        return _dumps(app.delete_task(args.get("id")))
    if name == "list_tasks":
        return _dumps(
            app.list_tasks(
                project_id=args.get("project_id"),
                status=args.get("status"),
                due_before=args.get("due_before"),
                limit=_arg_or(args, "limit", DEFAULT_LIST_LIMIT),
            )
        )
    if name == "ready_tasks":
        return _dumps(
            app.ready_tasks(
                project_id=args.get("project_id"),
                limit=_arg_or(args, "limit", DEFAULT_READY_LIMIT),
            )
        )
    if name == "schedule":
        return app.schedule(
            project_id=args.get("project_id"),
            start_date=args.get("start_date"),
            days=_arg_or(args, "days", DEFAULT_SCHEDULE_DAYS),
            minutes_per_day=_arg_or(args, "minutes_per_day", DEFAULT_MINUTES_PER_DAY),
        )
    if name == "stats":
        return _dumps(app.stats(project_id=args.get("project_id")))
    raise PlanCraftError(f"unknown tool: {name}")  # pragma: no cover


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

    def __init__(self, app: PlanCraft, stdin: Any = None, stdout: Any = None):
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
                    "Local projects/tasks with dependencies and heuristic scheduling. "
                    "Use add_project/add_task/update_task/delete_task to maintain work, "
                    "ready_tasks for what can be done now, schedule for a Markdown plan "
                    "(topological order + due/priority + daily minute budget), and "
                    "stats for counts/overdue/completion."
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


def serve_forever(app: PlanCraft) -> int:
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
        prog="plancraft_lite.py",
        description=(
            "PlanCraft Lite: local projects, tasks, dependencies and heuristic "
            "scheduling with an MCP stdio server. Default DB: $AGENT_PLANCRAFT_DB "
            "or ./.plancraft/plancraft.sqlite3"
        ),
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help="SQLite database path (default: $AGENT_PLANCRAFT_DB or .plancraft/plancraft.sqlite3)",
    )
    parser.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        default=None,
        help="Inject today's date for overdue/stats/schedule (default: $AGENT_PLANCRAFT_DATE or system date)",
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
            "--today", dest="today_sub", metavar="YYYY-MM-DD", default=None,
            help="Inject today's date (overrides the global --today)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_common(p_serve)

    p_add_project = subparsers.add_parser("add-project", help="Create a project (JSON output)")
    add_common(p_add_project)
    p_add_project.add_argument("name", help="Project name")
    p_add_project.add_argument("--description", default=None, help="Project description")

    p_list_projects = subparsers.add_parser("list-projects", help="List projects (JSON)")
    add_common(p_list_projects)

    p_add_task = subparsers.add_parser("add-task", help="Create a task (JSON output)")
    add_common(p_add_task)
    p_add_task.add_argument("project_id", help="Project ID")
    p_add_task.add_argument("title", help="Task title")
    p_add_task.add_argument("--due-date", default=None, dest="due_date", help="Due date YYYY-MM-DD")
    p_add_task.add_argument("--priority", default=3, help="Priority 1-5, default 3")
    p_add_task.add_argument(
        "--estimate-minutes", default=None, dest="estimate_minutes",
        help="Estimate in minutes",
    )
    p_add_task.add_argument(
        "--depends-on", default=None, dest="depends_on",
        help="Comma-separated task IDs this task depends on",
    )
    p_add_task.add_argument("--tags", default=None, help="Comma-separated tags")

    p_list = subparsers.add_parser("list", help="List tasks (JSON)")
    add_common(p_list)
    p_list.add_argument("--project-id", default=None, dest="project_id", help="Project ID filter")
    p_list.add_argument("--status", default=None, help="Status filter (todo/doing/done/blocked)")
    p_list.add_argument("--due-before", default=None, dest="due_before", help="Due date strictly before this date")
    p_list.add_argument("--limit", type=int, default=DEFAULT_LIST_LIMIT)

    p_update = subparsers.add_parser("update", help="Update a task (JSON output)")
    add_common(p_update)
    p_update.add_argument("task_id", help="Task ID")
    p_update.add_argument("--title", default=argparse.SUPPRESS, help="New title")
    p_update.add_argument("--status", default=argparse.SUPPRESS, help="todo/doing/done/blocked")
    p_update.add_argument(
        "--due-date", default=argparse.SUPPRESS, dest="due_date",
        help='New due date; pass "" to clear',
    )
    p_update.add_argument("--priority", default=argparse.SUPPRESS, help="Priority 1-5")
    p_update.add_argument(
        "--estimate-minutes", default=argparse.SUPPRESS, dest="estimate_minutes",
        help='New estimate in minutes; pass "" to clear',
    )

    p_ready = subparsers.add_parser("ready", help="List todo tasks whose dependencies are all done (JSON)")
    add_common(p_ready)
    p_ready.add_argument("--project-id", default=None, dest="project_id", help="Project ID filter")
    p_ready.add_argument("--limit", type=int, default=DEFAULT_READY_LIMIT)

    p_schedule = subparsers.add_parser("schedule", help="Print a Markdown schedule")
    add_common(p_schedule)
    p_schedule.add_argument("--project-id", default=None, dest="project_id", help="Project ID filter")
    p_schedule.add_argument("--start-date", default=None, dest="start_date", help="First day YYYY-MM-DD (default today)")
    p_schedule.add_argument("--days", type=int, default=DEFAULT_SCHEDULE_DAYS)
    p_schedule.add_argument("--minutes-per-day", type=int, default=DEFAULT_MINUTES_PER_DAY, dest="minutes_per_day")

    p_stats = subparsers.add_parser("stats", help="Task statistics (JSON)")
    add_common(p_stats)
    p_stats.add_argument("--project-id", default=None, dest="project_id", help="Project ID filter")

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


_UPDATE_FIELDS = ("title", "status", "due_date", "priority", "estimate_minutes")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = getattr(args, "db_sub", None) or args.db
    today_arg = getattr(args, "today_sub", None) or args.today
    app: Optional[PlanCraft] = None
    try:
        app = PlanCraft(db_path=db_path, today=today_arg)
        if args.command == "serve":
            return serve_forever(app)
        if args.command == "add-project":
            _emit_json(app.add_project(args.name, description=args.description))
        elif args.command == "list-projects":
            _emit_json(app.list_projects())
        elif args.command == "add-task":
            _emit_json(
                app.add_task(
                    args.project_id,
                    args.title,
                    due_date=args.due_date,
                    priority=args.priority,
                    estimate_minutes=args.estimate_minutes,
                    depends_on=args.depends_on,
                    tags=args.tags,
                )
            )
        elif args.command == "list":
            _emit_json(
                app.list_tasks(
                    project_id=args.project_id,
                    status=args.status,
                    due_before=args.due_before,
                    limit=args.limit,
                )
            )
        elif args.command == "update":
            kwargs = {
                key: getattr(args, key)
                for key in _UPDATE_FIELDS
                if hasattr(args, key)
            }
            _emit_json(app.update_task(args.task_id, **kwargs))
        elif args.command == "ready":
            _emit_json(app.ready_tasks(project_id=args.project_id, limit=args.limit))
        elif args.command == "schedule":
            sys.stdout.write(
                app.schedule(
                    project_id=args.project_id,
                    start_date=args.start_date,
                    days=args.days,
                    minutes_per_day=args.minutes_per_day,
                )
            )
        elif args.command == "stats":
            _emit_json(app.stats(project_id=args.project_id))
        else:  # pragma: no cover - argparse enforces a valid command
            parser.error(f"unknown command: {args.command}")
            return 2
    except (PlanCraftError, sqlite3.Error, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    finally:
        if app is not None:
            app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
