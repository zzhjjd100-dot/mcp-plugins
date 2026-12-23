#!/usr/bin/env python3
"""Agent Memory Lite: a minimal temporal memory store with an MCP stdio server.

Zero third-party dependencies (Python standard library only).

Design notes
------------
* Memories live in a single local SQLite database.
* Every memory carries temporal fields: created_at, updated_at, valid_until,
  superseded_by and deleted_at.
* Recall is purely lexical (ASCII words + CJK character unigrams/bigrams);
  no embeddings are used.
* ``serve`` speaks newline-delimited JSON-RPC 2.0 over stdio and writes
  nothing but JSON-RPC messages to stdout.

Inspired by the temporal-memory + MCP ideas of Astrivya/memnoth
(https://github.com/Astrivya/memnoth), implemented from scratch.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence

__version__ = "0.1.0"
SERVER_NAME = "agent-memory-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_DB_RELATIVE = os.path.join(".agent-memory", "memory.sqlite3")
DEFAULT_RECALL_LIMIT = 5
DEFAULT_CONTEXT_LIMIT = 8
DEFAULT_CONTEXT_MAX_CHARS = 1500
MAX_LIMIT = 100
DEFAULT_IMPORTANCE = 3

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
WORD_RE = re.compile(r"[a-z0-9_]+")
WS_RE = re.compile(r"\s+")
INT_RE = re.compile(r"^[+-]?\d+$")


class MemoryToolError(ValueError):
    """A user-facing validation or execution error for a memory operation."""


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    """Return the current UTC time as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def normalize_timestamp(value: str, field: str = "valid_until") -> str:
    """Parse an ISO-8601 timestamp and normalize it to UTC ``...Z`` form.

    Naive timestamps (no offset) are interpreted as UTC. Date-only values are
    accepted and mean midnight UTC. Seconds precision is kept; microseconds
    are dropped.
    """
    if not isinstance(value, str):
        raise MemoryToolError(f"{field} must be an ISO-8601 string")
    raw = value.strip()
    if not raw:
        raise MemoryToolError(f"{field} must not be empty")
    candidate = raw
    if candidate.endswith("Z") or candidate.endswith("z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise MemoryToolError(
            f"{field} is not a valid ISO-8601 timestamp: {value!r}"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc).replace(microsecond=0)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Validation / normalization helpers
# ---------------------------------------------------------------------------


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise MemoryToolError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise MemoryToolError(f"{field} must be an integer")
    if isinstance(value, str) and INT_RE.match(value.strip()):
        return int(value.strip())
    raise MemoryToolError(f"{field} must be an integer")


def _validate_importance(value: Any) -> int:
    if isinstance(value, bool):
        raise MemoryToolError("importance must be an integer between 1 and 5")
    if isinstance(value, str) and INT_RE.match(value.strip()):
        value = int(value.strip())
    elif isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise MemoryToolError("importance must be an integer between 1 and 5")
    if value < 1 or value > 5:
        raise MemoryToolError("importance must be between 1 and 5")
    return value


def _validate_limit(value: Any, default: int) -> int:
    if value is None:
        value = default
    limit = _as_int(value, "limit")
    if limit < 1:
        raise MemoryToolError("limit must be >= 1")
    return min(limit, MAX_LIMIT)


def _validate_id(value: Any, field: str = "id") -> int:
    mem_id = _as_int(value, field)
    if mem_id < 1:
        raise MemoryToolError(f"{field} must be a positive integer")
    return mem_id


def _optional_text(value: Any, field: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MemoryToolError(f"{field} must be a string")
    cleaned = value.strip()
    return cleaned or None


def normalize_tags(tags: Any) -> List[str]:
    """Normalize tags to a deduplicated, lowercase list of strings.

    Accepts None, a comma-separated string, or an iterable of tags. Commas
    inside list items are also split, which makes CLI and MCP input behave
    the same way.
    """
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_parts = tags.split(",")
    elif isinstance(tags, (list, tuple)):
        raw_parts = []
        for item in tags:
            if item is None:
                continue
            if not isinstance(item, (str, int, float)) or isinstance(item, bool):
                raise MemoryToolError("tags must be strings")
            raw_parts.extend(str(item).split(","))
    else:
        raise MemoryToolError("tags must be a list of strings")
    result: List[str] = []
    for part in raw_parts:
        tag = part.strip().lower()
        if tag and tag not in result:
            result.append(tag)
    return result


# ---------------------------------------------------------------------------
# Lexical scoring (ASCII words + CJK unigrams/bigrams)
# ---------------------------------------------------------------------------


def lexical_terms(text: str) -> Dict[str, int]:
    """Extract weighted lexical terms from ``text``.

    * ASCII words / numbers (lowercased) have weight 2.
    * Each CJK character has weight 1.
    * Each adjacent CJK character pair (bigram) has weight 2.

    A term's weight is the maximum weight seen for it.
    """
    terms: Dict[str, int] = {}

    def put(term: str, weight: int) -> None:
        if weight > terms.get(term, 0):
            terms[term] = weight

    lowered = text.lower()
    for word in WORD_RE.findall(lowered):
        put(word, 2)
    for run in CJK_RE.findall(lowered):
        for ch in run:
            put(ch, 1)
        for index in range(len(run) - 1):
            put(run[index : index + 2], 2)
    return terms


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def resolve_db_path(db: Optional[str] = None) -> str:
    """Resolve the database path: explicit arg > AGENT_MEMORY_DB > default."""
    if db:
        raw = db
    else:
        env = os.environ.get("AGENT_MEMORY_DB", "")
        raw = env.strip() if env and env.strip() else DEFAULT_DB_RELATIVE
    return os.path.expanduser(str(raw))


SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    text          TEXT    NOT NULL,
    tags          TEXT    NOT NULL DEFAULT '[]',
    topic         TEXT,
    importance    INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    source        TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL,
    valid_until   TEXT,
    superseded_by INTEGER,
    deleted_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_memories_valid_until
    ON memories (valid_until);
CREATE INDEX IF NOT EXISTS idx_memories_deleted_at
    ON memories (deleted_at);
CREATE INDEX IF NOT EXISTS idx_memories_superseded_by
    ON memories (superseded_by);
"""


def _row_to_memory(row: sqlite3.Row) -> Dict[str, Any]:
    try:
        tags = json.loads(row["tags"]) if row["tags"] else []
    except (TypeError, ValueError):
        tags = []
    if not isinstance(tags, list):
        tags = []
    return {
        "id": row["id"],
        "text": row["text"],
        "tags": tags,
        "topic": row["topic"],
        "importance": row["importance"],
        "source": row["source"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "valid_until": row["valid_until"],
        "superseded_by": row["superseded_by"],
        "deleted_at": row["deleted_at"],
    }


def _context_entry(memory: Mapping[str, Any]) -> str:
    text = WS_RE.sub(" ", str(memory["text"])).strip()
    meta_parts = [f"#{memory['id']}"]
    tags = memory.get("tags") or []
    if tags:
        meta_parts.append("tags: " + ", ".join(str(tag) for tag in tags))
    return f"- {text} ({'; '.join(meta_parts)})"


def render_context(memories: Sequence[Mapping[str, Any]], max_chars: int) -> str:
    """Render memories as compact Markdown no longer than ``max_chars``."""
    if max_chars < 1:
        return ""
    header = "## Memory"
    if max_chars <= len(header) + 2:
        # Not enough room for a header and a single line of content.
        return ""
    body_budget = max_chars - len(header) - 2
    lines: List[str] = []
    used = 0
    for memory in memories:
        entry = _context_entry(memory)
        separator = 1 if lines else 0
        remaining = body_budget - used - separator
        if remaining < 2:
            break
        if len(entry) <= remaining:
            lines.append(entry)
            used += separator + len(entry)
            continue
        # Truncate the final, partially fitting entry with an ellipsis.
        cut = entry[: remaining - 1].rstrip()
        if cut:
            lines.append(cut + "…")
        break
    if not lines:
        return ""
    return header + "\n\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# Memory store
# ---------------------------------------------------------------------------


class MemoryStore:
    """SQLite-backed temporal memory store."""

    def __init__(self, db_path: Optional[str] = None):
        self.path = resolve_db_path(db_path)
        absolute = os.path.abspath(self.path)
        parent = os.path.dirname(absolute)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- reads -------------------------------------------------------------

    def get(self, memory_id: Any) -> Optional[Dict[str, Any]]:
        mem_id = _validate_id(memory_id)
        row = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (mem_id,)
        ).fetchone()
        return _row_to_memory(row) if row is not None else None

    def recall(
        self,
        query: Optional[str] = None,
        tags: Any = None,
        limit: Any = DEFAULT_RECALL_LIMIT,
        include_expired: bool = False,
    ) -> List[Dict[str, Any]]:
        """Return memories sorted by relevance, importance, then recency."""
        if query is not None and not isinstance(query, str):
            raise MemoryToolError("query must be a string")
        limit_value = _validate_limit(limit, DEFAULT_RECALL_LIMIT)
        tag_filter = normalize_tags(tags)
        if not isinstance(include_expired, bool):
            raise MemoryToolError("include_expired must be a boolean")
        cleaned_query = query.strip() if isinstance(query, str) else ""
        query_terms = lexical_terms(cleaned_query) if cleaned_query else {}

        now = utc_now()
        clauses = ["deleted_at IS NULL"]
        params: List[Any] = []
        if not include_expired:
            clauses.append("(valid_until IS NULL OR valid_until > ?)")
            params.append(now)
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE " + " AND ".join(clauses), params
        ).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            memory = _row_to_memory(row)
            if tag_filter and not all(tag in memory["tags"] for tag in tag_filter):
                continue
            if query_terms:
                doc_terms = set(lexical_terms(memory["text"]).keys())
                if memory["topic"]:
                    doc_terms.update(lexical_terms(memory["topic"]).keys())
                for tag in memory["tags"]:
                    doc_terms.update(lexical_terms(tag).keys())
                score = sum(
                    weight
                    for term, weight in query_terms.items()
                    if term in doc_terms
                )
                if score <= 0:
                    continue
            else:
                score = 0
            memory["score"] = score
            results.append(memory)

        # Stable two-pass ordering: newest first, then relevance/importance.
        results.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        results.sort(key=lambda item: (item["score"], item["importance"]), reverse=True)
        return results[:limit_value]

    # -- writes ------------------------------------------------------------

    def remember(
        self,
        text: Any,
        tags: Any = None,
        topic: Any = None,
        importance: Any = DEFAULT_IMPORTANCE,
        source: Any = None,
        valid_until: Any = None,
        replaces: Any = None,
    ) -> Dict[str, Any]:
        if not isinstance(text, str) or not text.strip():
            raise MemoryToolError("text must be a non-empty string")
        cleaned_text = text.strip()
        importance_value = _validate_importance(importance)
        tag_list = normalize_tags(tags)
        topic_value = _optional_text(topic, "topic")
        source_value = _optional_text(source, "source")

        if valid_until is None:
            valid_value = None
        elif isinstance(valid_until, str) and not valid_until.strip():
            valid_value = None
        else:
            valid_value = normalize_timestamp(valid_until, "valid_until")

        replace_id: Optional[int] = None
        if replaces is not None:
            replace_id = _validate_id(replaces, "replaces")

        now = utc_now()
        with self.conn:
            old_row = None
            if replace_id is not None:
                old_row = self.conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (replace_id,)
                ).fetchone()
                if old_row is None or old_row["deleted_at"] is not None:
                    raise MemoryToolError(
                        f"replaces: memory #{replace_id} does not exist or was deleted"
                    )
            cursor = self.conn.execute(
                """
                INSERT INTO memories
                    (text, tags, topic, importance, source,
                     created_at, updated_at, valid_until)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cleaned_text,
                    json.dumps(tag_list, ensure_ascii=False),
                    topic_value,
                    importance_value,
                    source_value,
                    now,
                    now,
                    valid_value,
                ),
            )
            new_id = int(cursor.lastrowid)
            if old_row is not None:
                old_valid = old_row["valid_until"]
                # Never extend an old memory's expiry: it expires at `now`,
                # or earlier if it was already going to expire sooner.
                if old_valid is None or old_valid > now:
                    superseded_valid = now
                else:
                    superseded_valid = old_valid
                self.conn.execute(
                    """
                    UPDATE memories
                       SET valid_until = ?, superseded_by = ?, updated_at = ?
                     WHERE id = ?
                    """,
                    (superseded_valid, new_id, now, replace_id),
                )
        memory = self.get(new_id)
        assert memory is not None
        if replace_id is not None:
            memory["replaces"] = replace_id
        return memory

    def forget(self, memory_id: Any) -> Dict[str, Any]:
        mem_id = _validate_id(memory_id)
        now = utc_now()
        row = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (mem_id,)
        ).fetchone()
        if row is None:
            raise MemoryToolError(f"memory #{mem_id} not found")
        if row["deleted_at"] is not None:
            return {
                "forgotten": mem_id,
                "status": "already_deleted",
                "deleted_at": row["deleted_at"],
            }
        with self.conn:
            self.conn.execute(
                "UPDATE memories SET deleted_at = ?, updated_at = ? WHERE id = ?",
                (now, now, mem_id),
            )
        return {"forgotten": mem_id, "status": "deleted", "deleted_at": now}

    def stats(self) -> Dict[str, Any]:
        now = utc_now()
        row = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE
                    WHEN deleted_at IS NULL
                     AND (valid_until IS NULL OR valid_until > ?)
                    THEN 1 ELSE 0 END), 0) AS active,
                COALESCE(SUM(CASE
                    WHEN deleted_at IS NULL
                     AND valid_until IS NOT NULL AND valid_until <= ?
                    THEN 1 ELSE 0 END), 0) AS expired,
                COALESCE(SUM(CASE
                    WHEN deleted_at IS NULL AND superseded_by IS NOT NULL
                    THEN 1 ELSE 0 END), 0) AS superseded,
                COALESCE(SUM(CASE
                    WHEN deleted_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS deleted
            FROM memories
            """,
            (now, now),
        ).fetchone()
        return {
            "total": int(row["total"]),
            "active": int(row["active"]),
            "expired": int(row["expired"]),
            "superseded": int(row["superseded"]),
            "deleted": int(row["deleted"]),
            "as_of": now,
        }

    def context(
        self,
        query: Optional[str] = None,
        limit: Any = DEFAULT_CONTEXT_LIMIT,
        max_chars: Any = DEFAULT_CONTEXT_MAX_CHARS,
    ) -> str:
        limit_value = _validate_limit(limit, DEFAULT_CONTEXT_LIMIT)
        max_chars_value = _as_int(max_chars, "max_chars")
        if max_chars_value < 1:
            raise MemoryToolError("max_chars must be >= 1")
        memories = self.recall(query=query, limit=limit_value)
        return render_context(memories, max_chars_value)


# ---------------------------------------------------------------------------
# MCP tool definitions and dispatch
# ---------------------------------------------------------------------------


def _tool(name: str, title: str, description: str, properties: Dict[str, Any],
          required: Sequence[str] = ()) -> Dict[str, Any]:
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
        "remember",
        "Remember",
        "Store a memory. Use `replaces` to supersede an older memory "
        "(the old one is marked expired with superseded_by set). "
        "Timestamps are ISO-8601; valid_until hides the memory from "
        "recall once it passes.",
        {
            "text": {"type": "string", "description": "Memory content (non-empty)."},
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional tags; matching is case-insensitive.",
            },
            "topic": {"type": "string", "description": "Optional topic label."},
            "importance": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "default": DEFAULT_IMPORTANCE,
                "description": "Importance from 1 (low) to 5 (high). Default 3.",
            },
            "source": {
                "type": "string",
                "description": "Optional provenance, e.g. where the fact came from.",
            },
            "valid_until": {
                "type": "string",
                "description": "Optional ISO-8601 expiry timestamp (naive values are UTC).",
            },
            "replaces": {
                "type": "integer",
                "minimum": 1,
                "description": "ID of an existing memory to supersede.",
            },
        },
        required=("text",),
    ),
    _tool(
        "recall",
        "Recall",
        "Search memories with a lexical query (supports Chinese) and optional "
        "tag filter. Results are sorted by relevance, importance and recency. "
        "Expired and deleted memories are excluded unless include_expired=true.",
        {
            "query": {
                "type": "string",
                "description": "Lexical query. Omit to list memories by importance/recency.",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Only return memories containing ALL of these tags.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_RECALL_LIMIT,
                "description": "Maximum number of results (1-100). Default 5.",
            },
            "include_expired": {
                "type": "boolean",
                "default": False,
                "description": "Include memories whose valid_until has passed.",
            },
        },
    ),
    _tool(
        "forget",
        "Forget",
        "Soft-delete a memory by ID (sets deleted_at). Deleted memories are "
        "never returned by recall or context.",
        {
            "id": {"type": "integer", "minimum": 1, "description": "Memory ID."},
        },
        required=("id",),
    ),
    _tool(
        "context",
        "Context",
        "Return a compact, injection-ready Markdown block of relevant "
        "memories, capped at max_chars characters.",
        {
            "query": {"type": "string", "description": "Optional lexical query."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_CONTEXT_LIMIT,
                "description": "Maximum number of memories (1-100). Default 8.",
            },
            "max_chars": {
                "type": "integer",
                "minimum": 1,
                "default": DEFAULT_CONTEXT_MAX_CHARS,
                "description": "Hard character cap for the returned Markdown. Default 1500.",
            },
        },
    ),
    _tool(
        "stats",
        "Stats",
        "Return counts of memories: total, active, expired, superseded, deleted "
        "(as of now, UTC).",
        {},
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _ensure_mapping(value: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryToolError(f"{field} must be an object")
    return value


def execute_tool(store: MemoryStore, name: Any, arguments: Any) -> str:
    """Execute one MCP tool and return its text payload.

    Raises MemoryToolError for tool-level errors.
    """
    if not isinstance(name, str) or not name:
        raise MemoryToolError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise MemoryToolError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    args = _ensure_mapping(arguments, "arguments")

    if name == "remember":
        result = store.remember(
            text=args.get("text"),
            tags=args.get("tags"),
            topic=args.get("topic"),
            importance=args.get("importance", DEFAULT_IMPORTANCE),
            source=args.get("source"),
            valid_until=args.get("valid_until"),
            replaces=args.get("replaces"),
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    if name == "recall":
        result = store.recall(
            query=args.get("query"),
            tags=args.get("tags"),
            limit=args.get("limit", DEFAULT_RECALL_LIMIT),
            include_expired=args.get("include_expired", False),
        )
        return json.dumps(result, ensure_ascii=False, indent=2)
    if name == "forget":
        if "id" not in args:
            raise MemoryToolError("missing required argument: id")
        result = store.forget(args.get("id"))
        return json.dumps(result, ensure_ascii=False, indent=2)
    if name == "context":
        return store.context(
            query=args.get("query"),
            limit=args.get("limit", DEFAULT_CONTEXT_LIMIT),
            max_chars=args.get("max_chars", DEFAULT_CONTEXT_MAX_CHARS),
        )
    if name == "stats":
        return json.dumps(store.stats(), ensure_ascii=False, indent=2)
    # Unreachable because of the TOOL_NAMES check above.
    raise MemoryToolError(f"unknown tool: {name}")


# ---------------------------------------------------------------------------
# MCP stdio server (newline-delimited JSON-RPC 2.0)
# ---------------------------------------------------------------------------


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


def _rpc_error(request_id: Any, code: int, message: str,
               data: Any = None) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def _rpc_result(request_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class McpServer:
    """Newline-delimited JSON-RPC 2.0 MCP server over text streams."""

    def __init__(self, store: MemoryStore, stdin: Any = None, stdout: Any = None):
        self.store = store
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout

    # -- transport ---------------------------------------------------------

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

    # -- message handling --------------------------------------------------

    def handle_message(self, message: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(message, dict):
            return _rpc_error(None, -32600, "Invalid Request: expected a JSON object")
        is_notification = "id" not in message
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0":
            if is_notification:
                return None
            return _rpc_error(request_id, -32600, "Invalid Request: jsonrpc must be '2.0'")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            if is_notification:
                return None
            return _rpc_error(request_id, -32600, "Invalid Request: missing method")
        params = message.get("params")
        if params is None:
            params = {}

        if is_notification:
            # Notifications (including notifications/initialized) get no reply.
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
            protocol = requested if isinstance(requested, str) and requested else DEFAULT_PROTOCOL_VERSION
            return {
                "protocolVersion": protocol,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": __version__},
                "instructions": (
                    "Local temporal memory. Use recall/context before answering, "
                    "remember to store durable facts, and forget/replaces to maintain it."
                ),
            }
        if method == "ping":
            return {}
        if method == "notifications/initialized":
            # Tolerate clients that (incorrectly) send it as a request.
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            if not isinstance(params, dict):
                raise RpcError(-32602, "Invalid params: expected an object")
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(-32602, "Invalid params: 'name' must be a non-empty string")
            arguments = params.get("arguments", {})
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                raise RpcError(-32602, "Invalid params: 'arguments' must be an object")
            try:
                text = execute_tool(self.store, name, arguments)
            except Exception as exc:
                # Tool execution errors are reported in-band with isError: true.
                return {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                }
            return {"content": [{"type": "text", "text": text}]}
        raise RpcError(-32601, f"Method not found: {method}")


def serve_forever(store: MemoryStore) -> int:
    """Run the MCP stdio server until stdin closes."""
    try:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    server = McpServer(store)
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
        prog="agent_memory_lite.py",
        description=(
            "Agent Memory Lite: minimal temporal memory with an MCP stdio server. "
            "Default DB: $AGENT_MEMORY_DB or ./.agent-memory/memory.sqlite3"
        ),
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help="SQLite database path (default: $AGENT_MEMORY_DB or .agent-memory/memory.sqlite3)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    subparsers.required = True

    def add_db_option(subparser: argparse.ArgumentParser) -> None:
        # Accept --db after the subcommand too; it overrides the global one.
        subparser.add_argument(
            "--db",
            dest="db_sub",
            metavar="PATH",
            default=None,
            help="SQLite database path (overrides the global --db)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_db_option(p_serve)

    p_remember = subparsers.add_parser("remember", help="Store a memory")
    add_db_option(p_remember)
    p_remember.add_argument("text", help="Memory text")
    p_remember.add_argument("--tags", default=None, help="Comma-separated tags")
    p_remember.add_argument("--topic", default=None, help="Topic label")
    p_remember.add_argument(
        "--importance", type=int, default=DEFAULT_IMPORTANCE, help="1-5, default 3"
    )
    p_remember.add_argument("--source", default=None, help="Provenance")
    p_remember.add_argument(
        "--valid-until", default=None, metavar="ISO", help="ISO-8601 expiry timestamp"
    )
    p_remember.add_argument(
        "--replaces", type=int, default=None, metavar="ID", help="Old memory ID to supersede"
    )

    p_recall = subparsers.add_parser("recall", help="Search memories (JSON output)")
    add_db_option(p_recall)
    p_recall.add_argument("query", nargs="?", default=None, help="Lexical query")
    p_recall.add_argument("--tags", default=None, help="Comma-separated tags (AND)")
    p_recall.add_argument("--limit", type=int, default=DEFAULT_RECALL_LIMIT)
    p_recall.add_argument(
        "--include-expired", action="store_true", help="Include memories past valid_until"
    )

    p_forget = subparsers.add_parser("forget", help="Soft-delete a memory")
    add_db_option(p_forget)
    p_forget.add_argument("id", type=int, help="Memory ID")

    p_context = subparsers.add_parser(
        "context", help="Print injection-ready Markdown context"
    )
    add_db_option(p_context)
    p_context.add_argument("query", nargs="?", default=None, help="Lexical query")
    p_context.add_argument("--limit", type=int, default=DEFAULT_CONTEXT_LIMIT)
    p_context.add_argument(
        "--max-chars", type=int, default=DEFAULT_CONTEXT_MAX_CHARS, dest="max_chars"
    )

    p_stats = subparsers.add_parser("stats", help="Print memory counts (JSON output)")
    add_db_option(p_stats)

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = getattr(args, "db_sub", None) or args.db

    if args.command == "serve":
        with MemoryStore(db_path) as store:
            return serve_forever(store)

    try:
        with MemoryStore(db_path) as store:
            if args.command == "remember":
                result = store.remember(
                    text=args.text,
                    tags=args.tags,
                    topic=args.topic,
                    importance=args.importance,
                    source=args.source,
                    valid_until=args.valid_until,
                    replaces=args.replaces,
                )
                _emit_json(result)
            elif args.command == "recall":
                result = store.recall(
                    query=args.query,
                    tags=args.tags,
                    limit=args.limit,
                    include_expired=args.include_expired,
                )
                _emit_json(result)
            elif args.command == "forget":
                _emit_json(store.forget(args.id))
            elif args.command == "context":
                text = store.context(
                    query=args.query, limit=args.limit, max_chars=args.max_chars
                )
                if text:
                    sys.stdout.write(text + "\n")
            elif args.command == "stats":
                _emit_json(store.stats())
            else:  # pragma: no cover - argparse enforces a valid command
                parser.error(f"unknown command: {args.command}")
                return 2
    except (MemoryToolError, sqlite3.Error, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
