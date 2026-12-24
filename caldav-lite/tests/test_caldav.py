"""Tests for caldav_lite (standard-library unittest only).

Run from the project root:
    python3 -m unittest discover -s tests -v

No external network is used: CalDAV is simulated by a local ThreadingHTTPServer
on 127.0.0.1 with an ephemeral port.
"""

from __future__ import annotations

import base64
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
from datetime import date, datetime, time as dtime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import caldav_lite as cl  # noqa: E402

SCRIPT = ROOT / "caldav_lite.py"
TODAY = "2026-12-24"
AUTH_HEADER = "Basic " + base64.b64encode(b"alice:s3cret").decode("ascii")
PASSWORD = "s3cret"


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# ICS fixtures
# ---------------------------------------------------------------------------


def build_main_ics() -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//caldav-lite-tests//EN",
        "BEGIN:VEVENT",
        "UID:ics-utc",
        "SUMMARY:UTC 会议",
        "DTSTART:20261224T100000Z",
        "DTEND:20261224T110000Z",
        "LOCATION:会议室 A",
        r"DESCRIPTION:第一行\n第二行\, 带逗号\; 分号\\斜杠",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-folded",
        "SUMMARY:Folded \r\n Summary Continued",
        "DTSTART:20261225T090000Z",
        "DURATION:PT45M",
        "DESCRIPTION:This is a long description that is folded\r\n across two lines with a leading space\r\n\tand a tab continuation.",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-allday",
        "SUMMARY:元旦",
        "DTSTART;VALUE=DATE:20261231",
        "DTEND;VALUE=DATE:20270102",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-allday-default",
        "SUMMARY:单日全天",
        "DTSTART;VALUE=DATE:20261226",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-floating",
        "SUMMARY:Floating Time",
        "DTSTART:20261224T090000",
        "DTEND:20261224T100000",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-tzid",
        "SUMMARY:上海时间会议",
        "DTSTART;TZID=Asia/Shanghai:20261224T090000",
        "DTEND;TZID=Asia/Shanghai:20261224T100000",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-windows-tzid",
        "SUMMARY:Windows 时区会议",
        "DTSTART;TZID=China Standard Time:20261224T090000",
        "DTEND;TZID=China Standard Time:20261224T100000",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-unknown-tzid",
        "SUMMARY:未知时区会议",
        "DTSTART;TZID=Custom/Nowhere:20261224T090000",
        "DTEND;TZID=Custom/Nowhere:20261224T100000",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-overlap",
        "SUMMARY:跨范围",
        "DTSTART:20261223T230000Z",
        "DTEND:20261224T010000Z",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-edge-end",
        "SUMMARY:结束正好在起点",
        "DTSTART:20261223T230000Z",
        "DTEND:20261224T000000Z",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-zero",
        "SUMMARY:零时长",
        "DTSTART:20261224T000000Z",
        "DTEND:20261224T000000Z",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:ics-daily",
        "SUMMARY:Daily Standup",
        "DTSTART:20261220T080000Z",
        "DTEND:20261220T083000Z",
        "RRULE:FREQ=DAILY;COUNT=5",
        "END:VEVENT",
        "BEGIN:VTODO",
        "UID:todo-1",
        "SUMMARY:提交周报",
        "DUE:20261225T100000Z",
        "STATUS:NEEDS-ACTION",
        "DESCRIPTION:写周报",
        "END:VTODO",
        "BEGIN:VTODO",
        "UID:todo-2",
        "SUMMARY:已完成任务",
        "DUE:20261220T090000Z",
        "STATUS:COMPLETED",
        "END:VTODO",
        "BEGIN:VTODO",
        "UID:todo-3",
        "SUMMARY:进行中任务",
        "DUE;VALUE=DATE:20261226",
        "STATUS:IN-PROCESS",
        "END:VTODO",
        "BEGIN:VTODO",
        "UID:todo-4",
        "SUMMARY:无截止任务",
        "END:VTODO",
        "BEGIN:VTODO",
        "UID:todo-5",
        "SUMMARY:已取消任务",
        "DUE:20261227T000000Z",
        "STATUS:CANCELLED",
        "END:VTODO",
        "BEGIN:VTODO",
        "UID:todo-6",
        "SUMMARY:小写状态任务",
        "DUE:20261224T000000Z",
        "STATUS:needs-action",
        "END:VTODO",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def build_rrule_ics() -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "BEGIN:VEVENT",
        "UID:r-daily-count",
        "SUMMARY:Daily Count",
        "DTSTART:20261220T080000Z",
        "DTEND:20261220T090000Z",
        "RRULE:FREQ=DAILY;COUNT=5",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-daily-until",
        "SUMMARY:Daily Until",
        "DTSTART:20261222T080000Z",
        "DTEND:20261222T083000Z",
        "RRULE:FREQ=DAILY;INTERVAL=2;UNTIL=20261226T080000Z",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-weekly-byday",
        "SUMMARY:Weekly ByDay",
        "DTSTART:20261221T100000Z",
        "DTEND:20261221T110000Z",
        "RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-weekly-interval",
        "SUMMARY:Biweekly TU/TH",
        "DTSTART:20261222T060000Z",
        "DTEND:20261222T063000Z",
        "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-monthly-byday",
        "SUMMARY:Monthly 2nd Monday",
        "DTSTART:20261109T090000Z",
        "DTEND:20261109T100000Z",
        "RRULE:FREQ=MONTHLY;BYDAY=2MO;COUNT=3",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-monthly-date",
        "SUMMARY:Monthly 31st",
        "DTSTART:20260131T090000Z",
        "DTEND:20260131T100000Z",
        "RRULE:FREQ=MONTHLY;COUNT=3",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-unsupported",
        "SUMMARY:Yearly Unsupported",
        "DTSTART:20260101T090000Z",
        "DTEND:20260101T100000Z",
        "RRULE:FREQ=YEARLY;COUNT=3",
        "END:VEVENT",
        "BEGIN:VEVENT",
        "UID:r-all-day",
        "SUMMARY:All-day weekly",
        "DTSTART;VALUE=DATE:20261221",
        "RRULE:FREQ=WEEKLY;COUNT=3",
        "END:VEVENT",
        "BEGIN:VTODO",
        "UID:r-todo",
        "SUMMARY:Recurring task",
        "DUE:20261224T120000Z",
        "STATUS:NEEDS-ACTION",
        "RRULE:FREQ=DAILY;COUNT=5",
        "END:VTODO",
        "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def build_caldav_ics(components: list) -> str:
    """components: list of raw component line lists."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//caldav-lite-tests//EN"]
    for comp in components:
        lines.extend(comp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _event_lines(uid, summary, start, end=None, extra=None):
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"SUMMARY:{summary}",
        f"DTSTART:{start}",
    ]
    if end:
        lines.append(f"DTEND:{end}")
    if extra:
        lines.extend(extra)
    lines.append("END:VEVENT")
    return lines


def _todo_lines(uid, summary, due=None, status=None, description=None):
    lines = ["BEGIN:VTODO", f"UID:{uid}", f"SUMMARY:{summary}"]
    if due:
        lines.append(f"DUE:{due}")
    if status:
        lines.append(f"STATUS:{status}")
    if description:
        lines.append(f"DESCRIPTION:{description}")
    lines.append("END:VTODO")
    return lines


# CalDAV server resources -----------------------------------------------------

WORK_RESOURCES = [
    {
        "href": "/cal/work/ev1.ics",
        "ics": build_caldav_ics(
            [
                _event_lines(
                    "work-sync",
                    "Team Sync",
                    "20261224T100000Z",
                    "20261224T110000Z",
                    extra=["LOCATION:Room A", "DESCRIPTION:Sync notes"],
                )
            ]
        ),
    },
    {
        "href": "/cal/work/ev2.ics",
        "ics": build_caldav_ics(
            [
                [
                    "BEGIN:VEVENT",
                    "UID:work-holiday",
                    "SUMMARY:Company Holiday",
                    "DTSTART;VALUE=DATE:20261225",
                    "DTEND;VALUE=DATE:20261226",
                    "END:VEVENT",
                ]
            ]
        ),
    },
    {
        "href": "/cal/work/ev3.ics",
        "ics": build_caldav_ics(
            [
                _event_lines(
                    "work-triage",
                    "Daily Bug Triage",
                    "20261222T090000Z",
                    "20261222T093000Z",
                    extra=["RRULE:FREQ=DAILY;COUNT=4"],
                )
            ]
        ),
    },
    {
        "href": "/cal/work/old.ics",
        "ics": build_caldav_ics(
            [_event_lines("work-old", "Old Event", "20200101T000000Z", "20200101T010000Z")]
        ),
    },
    {"href": "/cal/work/deleted.ics", "ics": None},  # href-only 404 propstat
]

PERSONAL_EVENTS = [
    {
        "href": "/cal/personal/ev1.ics",
        "ics": build_caldav_ics(
            [
                _event_lines(
                    "personal-dentist",
                    "Dentist",
                    "20261225T150000Z",
                    "20261225T160000Z",
                    extra=["LOCATION:Clinic"],
                )
            ]
        ),
    }
]

PERSONAL_TODOS = [
    {
        "href": "/cal/personal/todos.ics",
        "ics": build_caldav_ics(
            [
                _todo_lines("personal-milk", "Buy milk", "20261226T120000Z", "NEEDS-ACTION", "2% milk"),
                _todo_lines("personal-chore", "Done chore", "20261220T080000Z", "COMPLETED"),
            ]
        ),
    }
]

TASK_RESOURCES = [
    {
        "href": "/cal/tasks/t1.ics",
        "ics": build_caldav_ics(
            [
                _todo_lines("todo-1", "提交周报", "20261225T100000Z", "NEEDS-ACTION", "写周报"),
                _todo_lines("todo-2", "已完成任务", "20261220T090000Z", "COMPLETED"),
                _todo_lines("todo-3", "进行中任务", "20261226", "IN-PROCESS"),
            ]
        ),
    },
    {
        "href": "/cal/tasks/t2.ics",
        "ics": build_caldav_ics(
            [
                _todo_lines("todo-4", "无截止任务"),
                _todo_lines("todo-5", "已取消任务", "20261227T000000Z", "CANCELLED"),
                _todo_lines("todo-6", "小写状态任务", "20261224T000000Z", "needs-action"),
            ]
        ),
    },
]


def _multistatus(resources) -> bytes:
    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">',
    ]
    for resource in resources:
        href = escape(resource["href"])
        if resource.get("ics") is None:
            parts.append(
                f"<d:response><d:href>{href}</d:href>"
                "<d:propstat><d:prop><d:getetag/></d:prop>"
                "<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>"
            )
            continue
        ics = resource["ics"].replace("\r\n", "\n")
        parts.append(
            f"<d:response><d:href>{href}</d:href>"
            "<d:propstat><d:prop><d:getetag>\"1\"</d:getetag>"
            f"<c:calendar-data>{escape(ics)}</c:calendar-data></d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
            "<d:propstat><d:prop><d:displayname/></d:prop>"
            "<d:status>HTTP/1.1 404 Not Found</d:status></d:propstat></d:response>"
        )
    parts.append("</d:multistatus>")
    return "".join(parts).encode("utf-8")


class _CalDavHandler(BaseHTTPRequestHandler):
    requests: list = []
    lock = threading.Lock()

    def _send(self, status, body, ctype="application/xml; charset=utf-8", extra=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_REPORT(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        header_map = {key.lower(): value for key, value in self.headers.items()}
        with type(self).lock:
            type(self).requests.append(
                {
                    "method": "REPORT",
                    "path": self.path,
                    "headers": header_map,
                    "body": body.decode("utf-8", "replace"),
                }
            )
        path = urllib.parse.urlsplit(self.path).path
        protected = ("/cal/work/", "/cal/personal/", "/cal/tasks/", "/cal/badauth/")
        if path in protected:
            if self.headers.get("Authorization") != AUTH_HEADER:
                self._send(
                    401,
                    b"unauthorized",
                    "text/plain",
                    {"WWW-Authenticate": 'Basic realm="test"'},
                )
                return
        if path == "/cal/broken/":
            self._send(500, b"boom", "text/plain")
            return
        if path == "/cal/unauth/":
            self._send(
                401, b"auth required", "text/plain",
                {"WWW-Authenticate": 'Basic realm="test"'},
            )
            return
        if path == "/cal/missing/":
            self._send(404, b"not found", "text/plain")
            return
        if path == "/cal/slow/":
            time.sleep(1.0)
            self._send(207, _multistatus([]))
            return
        if path == "/cal/big/":
            self._send(
                207,
                b'<d:multistatus xmlns:d="DAV:"><!--' + b"x" * 4000 + b"--></d:multistatus>",
            )
            return
        if path == "/cal/badxml/":
            self._send(207, b"<d:multistatus><oops")
            return
        if path == "/cal/notmulti/":
            self._send(200, b'<?xml version="1.0"?><d:foo xmlns:d="DAV:"/>')
            return
        if path not in protected:
            self._send(404, b"not found", "text/plain")
            return
        if self.headers.get("Depth") != "1":
            self._send(400, b"missing Depth: 1", "text/plain")
            return
        wants_todo = b"VTODO" in body
        if path == "/cal/badauth/":
            self._send(207, _multistatus([]))
            return
        if path == "/cal/work/":
            self._send(207, _multistatus([] if wants_todo else WORK_RESOURCES))
            return
        if path == "/cal/personal/":
            self._send(207, _multistatus(PERSONAL_TODOS if wants_todo else PERSONAL_EVENTS))
            return
        if path == "/cal/tasks/":
            self._send(207, _multistatus(TASK_RESOURCES if wants_todo else []))
            return

    def do_GET(self):  # noqa: N802
        self._send(405, b"read-only plugin", "text/plain")

    def do_PUT(self):  # noqa: N802
        self._send(405, b"read-only plugin", "text/plain")

    def log_message(self, *args):
        pass


class LocalCalDavServer:
    def __init__(self):
        self.handler_class = type("CalDavHandler", (_CalDavHandler,), {"requests": [], "lock": threading.Lock()})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler_class)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @property
    def requests(self):
        return self.handler_class.requests


def write_config(path: str, calendars: list, top_level_object: bool = True) -> str:
    data = {"calendars": calendars} if top_level_object else calendars
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False)
    return path


# ---------------------------------------------------------------------------
# MCP stdio client
# ---------------------------------------------------------------------------


class McpProcess:
    def __init__(self, args, cwd=None, env=None):
        run_env = os.environ.copy()
        for key in ("AGENT_CALDAV_CONFIG", "AGENT_CALDAV_DATE", "AGENT_CALDAV_TIMEOUT",
                    "WORK_CALDAV_PASSWORD"):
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
            raise AssertionError(f"server closed stdout unexpectedly; stderr={stderr!r}")
        return json.loads(line)

    def request(self, request_id, method, params=None):
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        response = self.recv()
        if response.get("id") != request_id:
            raise AssertionError(f"expected response id {request_id!r}, got {response!r}")
        return response

    def call_tool(self, request_id, name, arguments):
        response = self.request(request_id, "tools/call", {"name": name, "arguments": arguments})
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


def json_text(result):
    assert "isError" not in result, result
    return json.loads(result["content"][0]["text"])


# ---------------------------------------------------------------------------
# Pure ICS / RRULE parsing tests
# ---------------------------------------------------------------------------


class IcsParsingTests(unittest.TestCase):
    def test_ics_folding_escaping_times_and_overlap(self):
        text = build_main_ics()
        start, end = utc(2026, 12, 24), utc(2026, 12, 25)
        events = cl.parse_ics_events(text, "本地", start, end)
        by_uid = {event["uid"]: event for event in events}
        self.assertEqual(
            set(by_uid),
            {
                "ics-utc", "ics-floating", "ics-tzid", "ics-windows-tzid",
                "ics-unknown-tzid", "ics-overlap", "ics-zero", "ics-daily",
            },
        )  # ics-edge-end ends exactly at range start -> excluded; folded starts on 25th

        utc_event = by_uid["ics-utc"]
        self.assertEqual(utc_event["summary"], "UTC 会议")
        self.assertEqual(utc_event["start"], "2026-12-24T10:00:00Z")
        self.assertEqual(utc_event["end"], "2026-12-24T11:00:00Z")
        self.assertEqual(utc_event["all_day"], False)
        self.assertEqual(utc_event["location"], "会议室 A")
        self.assertEqual(utc_event["description"], r"第一行 第二行, 带逗号; 分号\斜杠")
        self.assertEqual(utc_event["calendar"], "本地")
        self.assertEqual(
            set(utc_event),
            {"uid", "summary", "start", "end", "all_day", "location", "description", "calendar"},
        )

        # Floating time (no Z, no TZID) is interpreted as UTC.
        self.assertEqual(by_uid["ics-floating"]["start"], "2026-12-24T09:00:00Z")
        # IANA TZID and a common Windows TZID map to Asia/Shanghai (+08:00).
        self.assertEqual(by_uid["ics-tzid"]["start"], "2026-12-24T01:00:00Z")
        self.assertEqual(by_uid["ics-tzid"]["end"], "2026-12-24T02:00:00Z")
        self.assertEqual(by_uid["ics-windows-tzid"]["start"], "2026-12-24T01:00:00Z")
        # Unknown TZID falls back to floating/UTC.
        self.assertEqual(by_uid["ics-unknown-tzid"]["start"], "2026-12-24T09:00:00Z")

        # Overlap with range start, zero-duration at range start, recurrence.
        self.assertEqual(by_uid["ics-overlap"]["start"], "2026-12-23T23:00:00Z")
        self.assertEqual(by_uid["ics-zero"]["start"], "2026-12-24T00:00:00Z")
        self.assertEqual(by_uid["ics-zero"]["end"], "2026-12-24T00:00:00Z")
        self.assertEqual(by_uid["ics-daily"]["start"], "2026-12-24T08:00:00Z")
        self.assertEqual(by_uid["ics-daily"]["end"], "2026-12-24T08:30:00Z")

        # Folded SUMMARY / DESCRIPTION and DURATION on the 25th.
        folded = cl.parse_ics_events(text, "本地", utc(2026, 12, 25), utc(2026, 12, 26))
        self.assertEqual([e["uid"] for e in folded], ["ics-folded"])
        self.assertEqual(folded[0]["summary"], "Folded Summary Continued")
        self.assertEqual(
            folded[0]["description"],
            "This is a long description that is foldedacross two lines with a leading spaceand a tab continuation.",
        )
        self.assertEqual(folded[0]["start"], "2026-12-25T09:00:00Z")
        self.assertEqual(folded[0]["end"], "2026-12-25T09:45:00Z")

        # Folded lines are unfolded before property parsing.
        lines = cl.unfold_ics("SUMMARY:a \r\n b\r\n\tc\r\nX:1")
        self.assertEqual(lines, ["SUMMARY:a bc", "X:1"])
        name, params, value = cl.parse_content_line('DTSTART;TZID="Asia/Shanghai";VALUE=DATE-TIME:20261224T090000')
        self.assertEqual(name, "DTSTART")
        self.assertEqual(params, {"TZID": "Asia/Shanghai", "VALUE": "DATE-TIME"})
        self.assertEqual(value, "20261224T090000")

    def test_all_day_events_and_duration(self):
        text = build_main_ics()
        events = cl.parse_ics_events(text, "cal", utc(2026, 12, 26), utc(2027, 1, 3))
        by_uid = {event["uid"]: event for event in events}
        self.assertEqual(set(by_uid), {"ics-allday-default", "ics-allday"})
        single = by_uid["ics-allday-default"]
        self.assertTrue(single["all_day"])
        self.assertEqual(single["start"], "2026-12-26")
        self.assertEqual(single["end"], "2026-12-27")
        multi = by_uid["ics-allday"]
        self.assertTrue(multi["all_day"])
        self.assertEqual(multi["start"], "2026-12-31")
        self.assertEqual(multi["end"], "2027-01-02")
        # Event starting exactly at range end is excluded.
        self.assertNotIn("ics-allday", cl.parse_ics_events(text, "cal", utc(2026, 12, 26), utc(2026, 12, 31)))

    def test_rrule_simple_expansion(self):
        text = build_rrule_ics()
        start, end = utc(2026, 12, 19), utc(2027, 1, 13)
        events = cl.parse_ics_events(text, "rrule", start, end)
        starts = {}
        for event in events:
            starts.setdefault(event["uid"], []).append(event["start"])
        self.assertEqual(starts["r-daily-count"], [
            "2026-12-20T08:00:00Z", "2026-12-21T08:00:00Z", "2026-12-22T08:00:00Z",
            "2026-12-23T08:00:00Z", "2026-12-24T08:00:00Z",
        ])
        self.assertEqual(starts["r-daily-until"], [
            "2026-12-22T08:00:00Z", "2026-12-24T08:00:00Z", "2026-12-26T08:00:00Z",
        ])
        self.assertEqual(starts["r-weekly-byday"], [
            "2026-12-21T10:00:00Z", "2026-12-23T10:00:00Z",
            "2026-12-28T10:00:00Z", "2026-12-30T10:00:00Z",
        ])
        self.assertEqual(starts["r-weekly-interval"], [
            "2026-12-22T06:00:00Z", "2026-12-24T06:00:00Z",
            "2027-01-05T06:00:00Z", "2027-01-07T06:00:00Z",
        ])
        self.assertEqual(starts["r-monthly-byday"], ["2027-01-11T09:00:00Z"])
        self.assertNotIn("r-monthly-date", starts)
        self.assertNotIn("r-unsupported", starts)  # base occurrence is before the range
        self.assertEqual(starts["r-all-day"], [
            "2026-12-21", "2026-12-28", "2027-01-04",
        ])
        all_day = [e for e in events if e["uid"] == "r-all-day"]
        self.assertEqual([e["end"] for e in all_day], [
            "2026-12-22", "2026-12-29", "2027-01-05",
        ])
        self.assertTrue(all(e["all_day"] for e in all_day))

        # Narrower windows only return overlapping occurrences.
        narrow = cl.parse_ics_events(
            text, "rrule", utc(2026, 12, 24), utc(2026, 12, 25)
        )
        narrow_starts = {}
        for event in narrow:
            narrow_starts.setdefault(event["uid"], []).append(event["start"])
        self.assertEqual(narrow_starts["r-daily-count"], ["2026-12-24T08:00:00Z"])
        self.assertEqual(narrow_starts["r-daily-until"], ["2026-12-24T08:00:00Z"])
        self.assertEqual(narrow_starts["r-weekly-interval"], ["2026-12-24T06:00:00Z"])
        self.assertNotIn("r-weekly-byday", narrow_starts)

        # Unsupported yearly rule: only its base DTSTART occurrence.
        yearly = cl.parse_ics_events(
            text, "rrule", utc(2026, 1, 1), utc(2029, 1, 1)
        )
        self.assertEqual(
            [e["start"] for e in yearly if e["uid"] == "r-unsupported"],
            ["2026-01-01T09:00:00Z"],
        )
        # Monthly on the 31st skips months without a 31st day.
        monthly = cl.parse_ics_events(
            text, "rrule", utc(2026, 1, 1), utc(2026, 12, 31)
        )
        self.assertEqual(
            [e["start"] for e in monthly if e["uid"] == "r-monthly-date"],
            ["2026-01-31T09:00:00Z", "2026-03-31T09:00:00Z", "2026-05-31T09:00:00Z"],
        )
        # VTODO RRULE is not expanded by task listing.
        tasks = cl.parse_ics_tasks(text, "rrule")
        self.assertEqual([t["uid"] for t in tasks], ["r-todo"])
        self.assertEqual(tasks[0]["due"], "2026-12-24T12:00:00Z")

    def test_rrule_parser_supported_and_unsupported(self):
        rule = cl.parse_rrule("FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;WKST=MO;COUNT=5")
        self.assertEqual(rule["freq"], "WEEKLY")
        self.assertEqual(rule["interval"], 2)
        self.assertEqual(rule["count"], 5)
        self.assertEqual(sorted(wd for _, wd in rule["byday"]), [1, 3])
        self.assertEqual(rule["wkst"], 0)

        monthly = cl.parse_rrule("FREQ=MONTHLY;BYDAY=-1FR")
        self.assertEqual(monthly["byday"], [(-1, 4)])
        until_rule = cl.parse_rrule("FREQ=DAILY;UNTIL=20261231T235959Z")
        self.assertEqual(until_rule["until"].utc(), utc(2026, 12, 31, 23, 59, 59))

        for unsupported in (
            "",
            "garbage",
            "FREQ=YEARLY;COUNT=3",
            "FREQ=HOURLY",
            "FREQ=DAILY;BYMONTH=1",
            "FREQ=DAILY;BYMONTHDAY=1",
            "FREQ=DAILY;COUNT=0",
            "FREQ=DAILY;COUNT=x",
            "FREQ=DAILY;INTERVAL=0",
            "FREQ=WEEKLY;BYDAY=1MO",
            "FREQ=MONTHLY;BYDAY=0MO",
            "FREQ=DAILY;UNTIL=not-a-date",
            "FREQ=DAILY;FREQ=WEEKLY",
            "FREQ=WEEKLY;BYDAY=XX",
            "FREQ=WEEKLY;WKST=ZZ",
        ):
            with self.subTest(rrule=unsupported):
                self.assertIsNone(cl.parse_rrule(unsupported))

    def test_mixed_timezone_durations_and_recurrence_end_times(self):
        def ev(uid, start_line, end_line, extra=None):
            lines = ["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{uid}", start_line, end_line]
            if extra:
                lines.extend(extra)
            lines.append("END:VEVENT")
            return lines

        ics = build_caldav_ics(
            [
                # TZID -> Z: 10:00 Asia/Shanghai == 02:00Z, end 03:00Z => 1 hour.
                ev("tzid-to-z", "DTSTART;TZID=Asia/Shanghai:20261224T100000", "DTEND:20261224T030000Z"),
                # Z -> TZID: 02:00Z, 11:00 Asia/Shanghai == 03:00Z => 1 hour.
                ev("z-to-tzid", "DTSTART:20261224T020000Z", "DTEND;TZID=Asia/Shanghai:20261224T110000"),
                # floating (UTC) 10:00 -> TZID 19:00+08 == 11:00Z => 1 hour.
                ev("floating-to-tzid", "DTSTART:20261224T100000", "DTEND;TZID=Asia/Shanghai:20261224T190000"),
                # TZID 18:00+08 == 10:00Z -> floating 11:00 (UTC) => 1 hour.
                ev("tzid-to-floating", "DTSTART;TZID=Asia/Shanghai:20261224T180000", "DTEND:20261224T110000"),
                # floating -> Z and Z -> floating.
                ev("floating-to-z", "DTSTART:20261224T100000", "DTEND:20261224T110000Z"),
                ev("z-to-floating", "DTSTART:20261224T100000Z", "DTEND:20261224T110000"),
                # Mixed representations with daily recurrence.
                ev(
                    "rec-tzid-z",
                    "DTSTART;TZID=Asia/Shanghai:20261223T100000",
                    "DTEND:20261223T030000Z",
                    ["RRULE:FREQ=DAILY;COUNT=2"],
                ),
                ev(
                    "rec-z-tzid",
                    "DTSTART:20261223T020000Z",
                    "DTEND;TZID=Asia/Shanghai:20261223T110000",
                    ["RRULE:FREQ=DAILY;COUNT=2"],
                ),
                ev(
                    "rec-floating-tzid",
                    "DTSTART:20261223T100000",
                    "DTEND;TZID=Asia/Shanghai:20261223T190000",
                    ["RRULE:FREQ=DAILY;COUNT=2"],
                ),
                # DST boundary in America/New_York (2026-03-08): 09:00 local is
                # 14:00Z before and 13:00Z after; each occurrence lasts 1 hour.
                ev(
                    "rec-dst",
                    "DTSTART;TZID=America/New_York:20260307T090000",
                    "DTEND;TZID=America/New_York:20260307T100000",
                    ["RRULE:FREQ=DAILY;COUNT=3"],
                ),
            ]
        )
        events = cl.parse_ics_events(ics, "mixed", utc(2026, 12, 23), utc(2026, 12, 25))
        by_uid = {}
        for event in events:
            by_uid.setdefault(event["uid"], []).append((event["start"], event["end"]))

        self.assertEqual(by_uid["tzid-to-z"], [("2026-12-24T02:00:00Z", "2026-12-24T03:00:00Z")])
        self.assertEqual(by_uid["z-to-tzid"], [("2026-12-24T02:00:00Z", "2026-12-24T03:00:00Z")])
        self.assertEqual(by_uid["floating-to-tzid"], [("2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z")])
        self.assertEqual(by_uid["tzid-to-floating"], [("2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z")])
        self.assertEqual(by_uid["floating-to-z"], [("2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z")])
        self.assertEqual(by_uid["z-to-floating"], [("2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z")])

        expected_rec = [
            ("2026-12-23T02:00:00Z", "2026-12-23T03:00:00Z"),
            ("2026-12-24T02:00:00Z", "2026-12-24T03:00:00Z"),
        ]
        self.assertEqual(by_uid["rec-tzid-z"], expected_rec)
        self.assertEqual(by_uid["rec-z-tzid"], expected_rec)
        expected_float = [
            ("2026-12-23T10:00:00Z", "2026-12-23T11:00:00Z"),
            ("2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z"),
        ]
        self.assertEqual(by_uid["rec-floating-tzid"], expected_float)

        dst_events = cl.parse_ics_events(ics, "mixed", utc(2026, 3, 7), utc(2026, 3, 10))
        self.assertEqual(
            [(e["start"], e["end"]) for e in dst_events if e["uid"] == "rec-dst"],
            [
                ("2026-03-07T14:00:00Z", "2026-03-07T15:00:00Z"),
                ("2026-03-08T13:00:00Z", "2026-03-08T14:00:00Z"),
                ("2026-03-09T13:00:00Z", "2026-03-09T14:00:00Z"),
            ],
        )

    def test_parse_bound_and_duration_helpers(self):
        self.assertEqual(cl.parse_bound("2026-12-24", "start"), utc(2026, 12, 24))
        self.assertEqual(
            cl.parse_bound("2026-12-24T09:00:00+08:00", "start"),
            utc(2026, 12, 24, 1, 0, 0),
        )
        self.assertEqual(cl.parse_bound("2026-12-24T09:00:00", "x"), utc(2026, 12, 24, 9, 0))
        self.assertEqual(cl.parse_bound("2026-12-24T09:00:00Z", "x"), utc(2026, 12, 24, 9, 0))
        for bad in ("", "bad", 123, None):
            with self.assertRaises(cl.CalendarError):
                cl.parse_bound(bad, "start")
        self.assertEqual(cl.parse_duration("PT45M"), timedelta(minutes=45))
        self.assertEqual(cl.parse_duration("P1DT2H3M4S"), timedelta(days=1, hours=2, minutes=3, seconds=4))
        self.assertEqual(cl.parse_duration("P2W"), timedelta(weeks=2))
        self.assertEqual(cl.parse_duration("-PT30M"), timedelta(minutes=-30))
        for bad in ("", "P", "PT", "bad", "P1Y"):
            self.assertIsNone(cl.parse_duration(bad))
        self.assertEqual(
            cl.parse_ics_tasks(build_main_ics(), "本地")[0],
            {
                "uid": "todo-1",
                "summary": "提交周报",
                "due": "2026-12-25T10:00:00Z",
                "status": "NEEDS-ACTION",
                "description": "写周报",
                "calendar": "本地",
            },
        )
        for bad in ("", "2026-13-40", "2026-12-24T25:00:00Z"):
            with self.assertRaises(cl.CalendarError):
                cl.parse_bound(bad, "start")


# ---------------------------------------------------------------------------
# Config / masking / helpers
# ---------------------------------------------------------------------------


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def _write(self, name, content):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return path

    def test_list_calendars_masking_and_config_shapes(self):
        config_path = self._write(
            "config.json",
            json.dumps(
                {
                    "calendars": [
                        {
                            "name": "工作",
                            "url": "http://bob:topsecret@cal.example.com:8080/dav/calendars/me/work/?token=querysecret#frag",
                            "username": "alice",
                            "password": "configured-secret",
                        },
                        {
                            "name": "本地",
                            "ics": "fixtures/timetable.ics",
                        },
                        {
                            "name": "公开",
                            "url": "https://cal.example.com/public/",
                        },
                    ]
                },
                ensure_ascii=False,
            ),
        )
        app = cl.CalendarApp(config_path, today=TODAY)
        listed = app.list_calendars()
        self.assertEqual(listed["count"], 3)
        by_name = {entry["name"]: entry for entry in listed["calendars"]}
        self.assertEqual(
            set(by_name["工作"]),
            {"name", "type", "url", "ics", "auth"},
        )
        self.assertEqual(by_name["工作"]["type"], "caldav")
        self.assertEqual(by_name["工作"]["auth"], "basic")
        self.assertIsNone(by_name["工作"]["ics"])
        work_url = by_name["工作"]["url"]
        self.assertIn("cal.example.com:8080", work_url)
        self.assertIn("***@", work_url)
        self.assertIn("token=***", work_url)
        self.assertNotIn("topsecret", work_url)
        self.assertNotIn("bob", work_url)
        self.assertNotIn("querysecret", work_url)
        self.assertNotIn("configured-secret", json.dumps(listed, ensure_ascii=False))
        self.assertNotIn("frag", work_url)
        self.assertEqual(by_name["本地"]["type"], "ics")
        self.assertEqual(by_name["本地"]["auth"], None)
        self.assertIsNone(by_name["本地"]["url"])
        self.assertEqual(
            by_name["本地"]["ics"],
            os.path.join(os.path.abspath(self.dir), "fixtures", "timetable.ics"),
        )
        self.assertEqual(by_name["公开"]["auth"], "none")
        self.assertEqual(by_name["公开"]["url"], "https://cal.example.com/public/")

        # Top-level list is accepted too.
        list_path = self._write(
            "list.json",
            json.dumps([{"name": "列表配置", "url": "https://example.com/cal/"}], ensure_ascii=False),
        )
        app2 = cl.CalendarApp(list_path, today=TODAY)
        self.assertEqual(app2.list_calendars()["calendars"][0]["name"], "列表配置")

    def test_config_validation_and_missing_password_env(self):
        bad_configs = [
            ("bad-json.json", "{not json"),
            ("no-calendars.json", json.dumps({"something": []})),
            ("not-list.json", json.dumps({"calendars": "x"})),
            ("entry-not-object.json", json.dumps([{"name": "x"}, "y"])),
            ("missing-name.json", json.dumps([{"url": "https://example.com/"}])) ,
            ("empty-name.json", json.dumps([{"name": "  ", "url": "https://example.com/"}])),
            (
                "duplicate-name.json",
                json.dumps([
                    {"name": "重复", "url": "https://example.com/a"},
                    {"name": "重复", "url": "https://example.com/b"},
                ]),
            ),
            (
                "both.json",
                json.dumps([{"name": "x", "url": "https://example.com/", "ics": "a.ics"}]),
            ),
            ("neither.json", json.dumps([{"name": "x"}])),
            (
                "bad-scheme.json",
                json.dumps([{"name": "x", "url": "ftp://example.com/cal"}]),
            ),
            (
                "space-url.json",
                json.dumps([{"name": "x", "url": "https://example.com/a b"}]),
            ),
            (
                "user-no-password.json",
                json.dumps([{"name": "x", "url": "https://example.com/", "username": "u"}]),
            ),
            (
                "password-no-user.json",
                json.dumps([{"name": "x", "url": "https://example.com/", "password": "p"}]),
            ),
            (
                "both-password.json",
                json.dumps([{
                    "name": "x", "url": "https://example.com/",
                    "username": "u", "password": "p", "password_env": "E",
                }]),
            ),
            (
                "empty-ics.json",
                json.dumps([{"name": "x", "ics": "   "}]),
            ),
            (
                "empty-password.json",
                json.dumps([{
                    "name": "x", "url": "https://example.com/",
                    "username": "u", "password": "",
                }]),
            ),
            (
                "empty-password-env.json",
                json.dumps([{
                    "name": "x", "url": "https://example.com/",
                    "username": "u", "password_env": "   ",
                }]),
            ),
        ]
        for filename, content in bad_configs:
            with self.subTest(filename=filename):
                path = self._write(filename, content)
                with self.assertRaises(cl.CalendarError):
                    cl.load_config(path)
        with self.assertRaises(cl.CalendarError):
            cl.load_config(os.path.join(self.dir, "missing.json"))

        # Missing password_env is a per-calendar fetch error, not a startup error.
        path = self._write(
            "env-missing.json",
            json.dumps([{
                "name": "缺凭据源",
                "url": "http://127.0.0.1:9/cal/",
                "username": "alice",
                "password_env": "CALDAV_TEST_UNSET_ENV_VAR",
            }]),
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CALDAV_TEST_UNSET_ENV_VAR", None)
            app = cl.CalendarApp(path, today=TODAY)
            listed = app.list_calendars()
            self.assertEqual(listed["calendars"][0]["auth"], "basic")
            result = app.list_events()
            self.assertEqual(result["events"], [])
            self.assertEqual(result["count"], 0)
            self.assertEqual(len(result["errors"]), 1)
            self.assertEqual(result["errors"][0]["calendar"], "缺凭据源")
            self.assertIn("password_env CALDAV_TEST_UNSET_ENV_VAR is not set", result["errors"][0]["error"])
            self.assertNotIn("Authorization", json.dumps(result, ensure_ascii=False))
            tasks = app.list_tasks()
            self.assertEqual(tasks["tasks"], [])
            self.assertEqual(len(tasks["errors"]), 1)

    def test_resolve_today_timeout_and_masks(self):
        with mock.patch.dict(os.environ, {"AGENT_CALDAV_DATE": "2026-12-31"}):
            app = cl.CalendarApp(config_path=None, today=None, specs=[])
            self.assertEqual(app.today_iso(), "2026-12-31")
            self.assertEqual(
                cl.CalendarApp(specs=[], today="2026-12-24").today_iso(), "2026-12-24"
            )
        with self.assertRaises(cl.CalendarError):
            cl.resolve_today("2026/12/24")
        with self.assertRaises(cl.CalendarError):
            cl.resolve_today("bad")
        self.assertEqual(cl.resolve_timeout(3), 3.0)
        for bad in (0, -1, 121, "x", True):
            with self.assertRaises(cl.CalendarError):
                cl.resolve_timeout(bad)
        with mock.patch.dict(os.environ, {"AGENT_CALDAV_TIMEOUT": "7"}):
            self.assertEqual(cl.resolve_timeout(None), 7.0)
        self.assertEqual(cl.mask_url("https://u:p@host/a?x=1#f"), "https://***@host/a?x=***")
        self.assertIsNone(cl.mask_url(None))


# ---------------------------------------------------------------------------
# Local ICS application tests (no HTTP)
# ---------------------------------------------------------------------------


class IcsAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.main_ics = os.path.join(self.dir, "main.ics")
        self.rrule_ics = os.path.join(self.dir, "rrule.ics")
        with open(self.main_ics, "w", encoding="utf-8", newline="") as handle:
            handle.write(build_main_ics())
        with open(self.rrule_ics, "w", encoding="utf-8", newline="") as handle:
            handle.write(build_rrule_ics())
        self.config = write_config(
            os.path.join(self.dir, "config.json"),
            [
                {"name": "本地", "ics": "main.ics"},
                {"name": "重复规则", "ics": "rrule.ics"},
                {"name": "缺失文件", "ics": "missing.ics"},
            ],
        )
        self.app = cl.CalendarApp(self.config, today=TODAY)

    def test_events_defaults_overlap_order_limit_and_errors(self):
        result = self.app.list_events(calendar="本地")
        self.assertEqual(result["start"], "2026-12-24T00:00:00Z")
        self.assertEqual(result["end"], "2026-12-31T00:00:00Z")
        self.assertEqual(result["today"], TODAY)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["count"], 10)
        self.assertEqual(result["total"], 10)
        self.assertFalse(result["truncated"])
        self.assertEqual(
            [event["uid"] for event in result["events"]],
            [
                "ics-overlap",      # starts 12-23 23:00 UTC, overlaps range
                "ics-zero",         # zero-length at range start
                "ics-tzid",         # 01:00Z
                "ics-windows-tzid", # 01:00Z (tie: calendar, uid)
                "ics-daily",        # 08:00Z
                "ics-floating",     # 09:00Z
                "ics-unknown-tzid", # 09:00Z (tie: calendar, uid)
                "ics-utc",          # 10:00Z
                "ics-folded",       # 12-25 09:00Z
                "ics-allday-default",  # 12-26
            ],
        )
        # ics-allday starts exactly at range end (12-31) -> excluded.
        uids = {event["uid"] for event in result["events"]}
        self.assertNotIn("ics-allday", uids)
        self.assertNotIn("ics-edge-end", uids)

        limited = self.app.list_events(calendar="本地", limit=3)
        self.assertEqual(limited["count"], 3)
        self.assertEqual(limited["total"], 10)
        self.assertTrue(limited["truncated"])
        self.assertEqual(
            [event["uid"] for event in limited["events"]],
            ["ics-overlap", "ics-zero", "ics-tzid"],
        )

        # Explicit range around New Year: all-day event; end defaults to start+7d.
        new_year = self.app.list_events(calendar="本地", start="2026-12-31", end="2027-01-03")
        self.assertEqual([e["uid"] for e in new_year["events"]], ["ics-allday"])
        self.assertEqual(new_year["events"][0]["start"], "2026-12-31")
        self.assertEqual(new_year["events"][0]["end"], "2027-01-02")
        self.assertTrue(new_year["events"][0]["all_day"])
        default_end = self.app.list_events(calendar="本地", start="2026-12-25", end="")
        self.assertEqual(default_end["start"], "2026-12-25T00:00:00Z")
        self.assertEqual(default_end["end"], "2027-01-01T00:00:00Z")
        self.assertIn("ics-folded", {e["uid"] for e in default_end["events"]})

        # Empty end is allowed; equal/earlier end is rejected.
        with self.assertRaises(cl.CalendarError):
            self.app.list_events(start="2026-12-25", end="2026-12-25")
        with self.assertRaises(cl.CalendarError):
            self.app.list_events(start="2026-12-25", end="2026-12-24")

        # A broken ICS calendar is reported in errors and does not block others.
        partial = self.app.list_events()
        self.assertGreater(partial["count"], 0)
        self.assertEqual([e["calendar"] for e in partial["errors"]], ["缺失文件"])
        self.assertIn("cannot read ICS file", partial["errors"][0]["error"])
        only_broken = self.app.list_events(calendar="缺失文件")
        self.assertEqual(only_broken["events"], [])
        self.assertEqual(only_broken["count"], 0)
        self.assertEqual(only_broken["errors"][0]["calendar"], "缺失文件")

        with self.assertRaises(cl.CalendarError):
            self.app.list_events(calendar="不存在")
        for kwargs in ({"limit": 0}, {"limit": 501}, {"limit": "x"}, {"start": "bad"},
                       {"start": "2026-12-24", "end": "bad"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(cl.CalendarError):
                    self.app.list_events(**kwargs)

    def test_rrule_ranges_through_app_and_today_injection(self):
        result = self.app.list_events(
            calendar="重复规则", start="2026-12-19", end="2027-01-13", limit=500
        )
        starts = {}
        for event in result["events"]:
            starts.setdefault(event["uid"], []).append(event["start"])
        self.assertEqual(len(starts["r-daily-count"]), 5)
        self.assertEqual(len(starts["r-daily-until"]), 3)
        self.assertEqual(len(starts["r-weekly-byday"]), 4)
        self.assertEqual(len(starts["r-weekly-interval"]), 4)
        self.assertEqual(starts["r-monthly-byday"], ["2027-01-11T09:00:00Z"])
        self.assertEqual(starts["r-all-day"], ["2026-12-21", "2026-12-28", "2027-01-04"])
        self.assertEqual(result["total"], 20)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["errors"], [])

        # --today changes the default range start.
        late_app = cl.CalendarApp(self.config, today="2026-12-31")
        late = late_app.list_events(calendar="本地")
        self.assertEqual(late["start"], "2026-12-31T00:00:00Z")
        self.assertEqual(late["end"], "2027-01-07T00:00:00Z")
        self.assertEqual([e["uid"] for e in late["events"]], ["ics-allday"])

    def test_tasks_default_unfinished_filters_order_and_errors(self):
        result = self.app.list_tasks(calendar="本地")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["status_filter"], "NOT_COMPLETED")
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["total"], 5)
        self.assertFalse(result["truncated"])
        self.assertEqual(
            [task["uid"] for task in result["tasks"]],
            ["todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
        )
        by_uid = {task["uid"]: task for task in result["tasks"]}
        self.assertEqual(
            set(by_uid["todo-1"]),
            {"uid", "summary", "due", "status", "description", "calendar"},
        )
        self.assertEqual(by_uid["todo-1"]["summary"], "提交周报")
        self.assertEqual(by_uid["todo-1"]["due"], "2026-12-25T10:00:00Z")
        self.assertEqual(by_uid["todo-1"]["status"], "NEEDS-ACTION")
        self.assertEqual(by_uid["todo-1"]["description"], "写周报")
        self.assertEqual(by_uid["todo-1"]["calendar"], "本地")
        self.assertEqual(by_uid["todo-3"]["due"], "2026-12-26")
        self.assertEqual(by_uid["todo-3"]["status"], "IN-PROCESS")
        self.assertIsNone(by_uid["todo-4"]["due"])
        self.assertEqual(by_uid["todo-4"]["status"], "NEEDS-ACTION")
        self.assertEqual(by_uid["todo-5"]["status"], "CANCELLED")
        self.assertEqual(by_uid["todo-6"]["status"], "NEEDS-ACTION")

        all_tasks = self.app.list_tasks(calendar="本地", status="ALL")
        self.assertEqual(all_tasks["status_filter"], "ALL")
        self.assertEqual(
            [task["uid"] for task in all_tasks["tasks"]],
            ["todo-2", "todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
        )
        completed = self.app.list_tasks(calendar="本地", status="completed")
        self.assertEqual([task["uid"] for task in completed["tasks"]], ["todo-2"])
        in_process = self.app.list_tasks(calendar="本地", status="in-process")
        self.assertEqual([task["uid"] for task in in_process["tasks"]], ["todo-3"])

        due_26 = self.app.list_tasks(calendar="本地", due_before="2026-12-26")
        self.assertEqual([task["uid"] for task in due_26["tasks"]], ["todo-6", "todo-1"])
        self.assertEqual(due_26["due_before"], "2026-12-26T00:00:00Z")
        due_25 = self.app.list_tasks(calendar="本地", due_before="2026-12-25")
        self.assertEqual([task["uid"] for task in due_25["tasks"]], ["todo-6"])
        due_26_all = self.app.list_tasks(calendar="本地", due_before="2026-12-26", status="ALL")
        self.assertEqual(
            [task["uid"] for task in due_26_all["tasks"]], ["todo-2", "todo-6", "todo-1"]
        )

        limited = self.app.list_tasks(calendar="本地", limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 5)
        self.assertTrue(limited["truncated"])
        self.assertEqual([task["uid"] for task in limited["tasks"]], ["todo-6", "todo-1"])

        partial = self.app.list_tasks()
        self.assertEqual([e["calendar"] for e in partial["errors"]], ["缺失文件"])
        # main (5 unfinished) + r-todo from rrule.ics
        self.assertEqual(partial["total"], 6)
        self.assertIn("r-todo", [task["uid"] for task in partial["tasks"]])

        only_broken = self.app.list_tasks(calendar="缺失文件")
        self.assertEqual(only_broken["tasks"], [])
        self.assertEqual(len(only_broken["errors"]), 1)

        with self.assertRaises(cl.CalendarError):
            self.app.list_tasks(calendar="不存在")
        for kwargs in ({"limit": 0}, {"limit": 501}, {"limit": "x"}, {"status": 123},
                       {"due_before": "bad"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(cl.CalendarError):
                    self.app.list_tasks(**kwargs)


# ---------------------------------------------------------------------------
# CalDAV via local HTTP server
# ---------------------------------------------------------------------------


class CalDavServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalCalDavServer().start()
        cls.base = cls.server.base_url

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.main_ics = os.path.join(self.dir, "main.ics")
        with open(self.main_ics, "w", encoding="utf-8", newline="") as handle:
            handle.write(build_main_ics())
        patcher = mock.patch.dict(os.environ, {"WORK_CALDAV_PASSWORD": PASSWORD})
        patcher.start()
        self.addCleanup(patcher.stop)

    def caldav_cal(self, name, path, password=PASSWORD, username="alice"):
        spec = {
            "name": name,
            "url": f"{self.base}{path}",
            "username": username,
            "password_env": "WORK_CALDAV_PASSWORD",
        }
        if password is not None:
            spec.pop("password_env")
            spec["password"] = password
        return spec

    def work_spec(self, name="工作"):
        return self.caldav_cal(name, "/cal/work/")

    def tasks_spec(self, name="任务清单"):
        return self.caldav_cal(name, "/cal/tasks/")

    def personal_spec(self, name="个人"):
        return self.caldav_cal(name, "/cal/personal/")

    def make_app(self, calendars, today=TODAY, timeout=5):
        path = write_config(os.path.join(self.dir, "config.json"), calendars)
        return cl.CalendarApp(path, today=today, timeout=timeout)

    def last_request_for(self, path):
        matches = [req for req in self.server.requests if req["path"].startswith(path)]
        self.assertTrue(matches, f"no request recorded for {path}")
        return matches[-1]


class CalDavTests(CalDavServerCase):
    def test_basic_auth_report_207_events_and_multistatus(self):
        app = self.make_app([self.work_spec(), self.personal_spec(), {"name": "本地", "ics": self.main_ics}])
        before = len(self.server.requests)
        result = app.list_events(calendar="工作")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["start"], "2026-12-24T00:00:00Z")
        self.assertEqual(result["end"], "2026-12-31T00:00:00Z")
        uids = [(e["uid"], e["start"], e["end"], e["all_day"]) for e in result["events"]]
        self.assertEqual(
            uids,
            [
                ("work-triage", "2026-12-24T09:00:00Z", "2026-12-24T09:30:00Z", False),
                ("work-sync", "2026-12-24T10:00:00Z", "2026-12-24T11:00:00Z", False),
                ("work-holiday", "2026-12-25", "2026-12-26", True),
                ("work-triage", "2026-12-25T09:00:00Z", "2026-12-25T09:30:00Z", False),
            ],
        )
        timestamps = [cl._event_sort_ts(e) for e in result["events"]]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertEqual(result["count"], 4)
        self.assertEqual(len(self.server.requests), before + 1)

        request = self.last_request_for("/cal/work/")
        self.assertEqual(request["method"], "REPORT")
        self.assertEqual(request["headers"].get("depth"), "1")
        self.assertEqual(request["headers"].get("authorization"), AUTH_HEADER)
        self.assertIn("xml", request["headers"].get("content-type", ""))
        self.assertIn("calendar-query", request["body"])
        self.assertIn('name="VEVENT"', request["body"])
        self.assertIn('time-range start="20261224T000000Z" end="20261231T000000Z"', request["body"])
        self.assertNotIn(PASSWORD, request["body"])

        sync = [e for e in result["events"] if e["uid"] == "work-sync"][0]
        self.assertEqual(sync["summary"], "Team Sync")
        self.assertEqual(sync["location"], "Room A")
        self.assertEqual(sync["description"], "Sync notes")
        self.assertEqual(sync["calendar"], "工作")
        self.assertEqual(sync["all_day"], False)
        self.assertNotIn("work-old", {e["uid"] for e in result["events"]})
        self.assertEqual(len([e for e in result["events"] if e["uid"] == "work-triage"]), 2)

        # Explicit range narrows the server-side REPORT time-range.
        narrow = app.list_events(calendar="工作", start="2026-12-25", end="2026-12-26")
        self.assertEqual(
            [(e["uid"], e["start"]) for e in narrow["events"]],
            [("work-holiday", "2026-12-25"), ("work-triage", "2026-12-25T09:00:00Z")],
        )
        request2 = self.last_request_for("/cal/work/")
        self.assertIn('time-range start="20261225T000000Z" end="20261226T000000Z"', request2["body"])

        # Personal calendar works with the same Basic credentials and mixed data.
        dentist = app.list_events(calendar="个人", start="2026-12-24", end="2026-12-31")
        self.assertEqual([e["uid"] for e in dentist["events"]], ["personal-dentist"])
        self.assertEqual(dentist["events"][0]["calendar"], "个人")

        # All calendars together (CalDAV + local ICS), still no errors.
        combined = app.list_events(start="2026-12-24", end="2026-12-26", limit=500)
        self.assertEqual(combined["errors"], [])
        calendars_seen = {e["calendar"] for e in combined["events"]}
        self.assertEqual(calendars_seen, {"工作", "个人", "本地"})

    def test_caldav_tasks_query_and_filters(self):
        app = self.make_app(
            [self.tasks_spec(), self.personal_spec(), self.work_spec(), {"name": "本地", "ics": self.main_ics}]
        )
        result = app.list_tasks(calendar="任务清单")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["status_filter"], "NOT_COMPLETED")
        self.assertEqual(
            [t["uid"] for t in result["tasks"]],
            ["todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
        )
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["total"], 5)
        t1 = [t for t in result["tasks"] if t["uid"] == "todo-1"][0]
        self.assertEqual(t1["summary"], "提交周报")
        self.assertEqual(t1["due"], "2026-12-25T10:00:00Z")
        self.assertEqual(t1["status"], "NEEDS-ACTION")
        self.assertEqual(t1["description"], "写周报")
        self.assertEqual(t1["calendar"], "任务清单")

        request = self.last_request_for("/cal/tasks/")
        self.assertEqual(request["headers"].get("authorization"), AUTH_HEADER)
        self.assertEqual(request["headers"].get("depth"), "1")
        self.assertIn("calendar-query", request["body"])
        self.assertIn('name="VTODO"', request["body"])
        self.assertNotIn("time-range", request["body"])

        all_tasks = app.list_tasks(calendar="任务清单", status="ALL")
        self.assertEqual(
            [t["uid"] for t in all_tasks["tasks"]],
            ["todo-2", "todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
        )
        self.assertEqual(
            [t["uid"] for t in app.list_tasks(calendar="任务清单", status="COMPLETED")["tasks"]],
            ["todo-2"],
        )
        self.assertEqual(
            [t["uid"] for t in app.list_tasks(calendar="任务清单", due_before="2026-12-26")["tasks"]],
            ["todo-6", "todo-1"],
        )
        limited = app.list_tasks(calendar="任务清单", limit=2)
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 5)
        self.assertTrue(limited["truncated"])

        # Personal VTODO collection (unfinished by default, COMPLETED hidden).
        personal = app.list_tasks(calendar="个人")
        self.assertEqual([t["uid"] for t in personal["tasks"]], ["personal-milk"])
        personal_all = app.list_tasks(calendar="个人", status="ALL")
        self.assertEqual(
            [t["uid"] for t in personal_all["tasks"]], ["personal-chore", "personal-milk"]
        )

    def test_single_source_failures_error_codes_and_no_secret_leak(self):
        calendars = [
            self.work_spec("工作"),
            self.tasks_spec("任务清单"),
            self.caldav_cal("坏源500", "/cal/broken/"),
            self.caldav_cal("未授权", "/cal/unauth/"),
            self.caldav_cal("不存在404", "/cal/missing/"),
            self.caldav_cal("密码错误", "/cal/badauth/", password="wrong-password"),
            self.caldav_cal("坏XML", "/cal/badxml/"),
            {
                "name": "缺环境变量",
                "url": f"{self.base}/cal/work/",
                "username": "alice",
                "password_env": "CALDAV_TEST_UNSET_ENV_VAR",
            },
            {"name": "缺ICS文件", "ics": os.path.join(self.dir, "missing.ics")},
            {"name": "本地", "ics": self.main_ics},
        ]
        os.environ.pop("CALDAV_TEST_UNSET_ENV_VAR", None)
        app = self.make_app(calendars)

        events = app.list_events(limit=500)
        # Working calendars still contribute events.
        self.assertGreater(events["count"], 0)
        self.assertEqual({e["calendar"] for e in events["events"]} >= {"工作", "本地"}, True)
        errors = {entry["calendar"]: entry["error"] for entry in events["errors"]}
        self.assertEqual(
            set(errors),
            {"坏源500", "未授权", "不存在404", "密码错误", "坏XML", "缺环境变量", "缺ICS文件"},
        )
        self.assertIn("HTTP 500", errors["坏源500"])
        self.assertIn("HTTP 401", errors["未授权"])
        self.assertIn("HTTP 404", errors["不存在404"])
        self.assertIn("HTTP 401", errors["密码错误"])
        self.assertIn("invalid CalDAV XML response", errors["坏XML"])
        self.assertIn("CALDAV_TEST_UNSET_ENV_VAR is not set", errors["缺环境变量"])
        self.assertIn("cannot read ICS file", errors["缺ICS文件"])

        tasks = app.list_tasks(limit=500)
        self.assertGreater(tasks["count"], 0)
        task_error_names = {entry["calendar"] for entry in tasks["errors"]}
        self.assertEqual(
            task_error_names,
            {"坏源500", "未授权", "不存在404", "密码错误", "坏XML", "缺环境变量", "缺ICS文件"},
        )
        self.assertIn("task", "task")  # no-op marker for readability

        dumped = json.dumps(
            {"events": events, "tasks": tasks, "calendars": app.list_calendars()},
            ensure_ascii=False,
        )
        for secret in (PASSWORD, "wrong-password", AUTH_HEADER, base64.b64encode(b"alice:s3cret").decode()):
            self.assertNotIn(secret, dumped)
        self.assertNotIn("Authorization", dumped)

        # A successful request does not carry an Authorization header when no username is set.
        public_app = self.make_app([{"name": "公开源", "url": f"{self.base}/cal/broken/"}])
        public_result = public_app.list_events()
        self.assertEqual(public_result["events"], [])
        self.assertIn("HTTP 500", public_result["errors"][0]["error"])
        latest = self.last_request_for("/cal/broken/")
        self.assertNotIn("authorization", latest["headers"])

    def test_timeout_size_cap_and_bad_response_root(self):
        # Timeout.
        app = self.make_app([{"name": "慢源", "url": f"{self.base}/cal/slow/"}], timeout=0.25)
        started = time.monotonic()
        result = app.list_events()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0)
        self.assertEqual(result["events"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["calendar"], "慢源")
        self.assertIn("timed out", result["errors"][0]["error"])

        # Response size cap (patched small so the fixture stays tiny).
        big_app = self.make_app([{"name": "大响应", "url": f"{self.base}/cal/big/"}])
        with mock.patch.object(cl, "MAX_RESPONSE_BYTES", 800):
            big_result = big_app.list_events()
        self.assertEqual(big_result["events"], [])
        self.assertEqual(len(big_result["errors"]), 1)
        self.assertIn("response too large", big_result["errors"][0]["error"])

        # Non-multistatus XML root and bad XML are recorded as calendar errors.
        root_app = self.make_app([{"name": "非多状态", "url": f"{self.base}/cal/notmulti/"}])
        root_result = root_app.list_events()
        self.assertEqual(root_result["events"], [])
        self.assertIn("unexpected CalDAV response root <foo>", root_result["errors"][0]["error"])

        badxml_app = self.make_app([{"name": "坏XML", "url": f"{self.base}/cal/badxml/"}])
        badxml_result = badxml_app.list_events()
        self.assertIn("invalid CalDAV XML response", badxml_result["errors"][0]["error"])

        # Invalid arguments are tool errors, not calendar errors.
        for kwargs in ({"limit": 0}, {"limit": 501}, {"start": "bad"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(cl.CalendarError):
                    app.list_events(**kwargs)
        with self.assertRaises(cl.CalendarError):
            app.list_events(calendar="不存在")


# ---------------------------------------------------------------------------
# MCP stdio tests (real subprocess)
# ---------------------------------------------------------------------------


class McpStdioTests(CalDavServerCase):
    def setUp(self):
        super().setUp()
        self.config = write_config(
            os.path.join(self.dir, "config.json"),
            [
                {
                    "name": "工作",
                    "url": f"{self.base}/cal/work/",
                    "username": "alice",
                    "password_env": "WORK_CALDAV_PASSWORD",
                },
                {
                    "name": "任务清单",
                    "url": f"{self.base}/cal/tasks/",
                    "username": "alice",
                    "password": PASSWORD,
                },
                {"name": "本地", "ics": "main.ics"},
            ],
        )

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(
            ["--config", self.config, "--today", TODAY, "serve"],
            env={"WORK_CALDAV_PASSWORD": PASSWORD},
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
            self.assertEqual(init_result["serverInfo"]["name"], "caldav-lite")
            self.assertIn("tools", init_result["capabilities"])
            self.assertIn("instructions", init_result)

            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertEqual(set(tools), {"list_calendars", "list_events", "list_tasks"})
            for tool in tools.values():
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertTrue(tool["description"])
            self.assertEqual(tools["list_calendars"]["inputSchema"]["properties"], {})
            self.assertEqual(
                set(tools["list_events"]["inputSchema"]["properties"]),
                {"calendar", "start", "end", "limit"},
            )
            self.assertEqual(
                set(tools["list_tasks"]["inputSchema"]["properties"]),
                {"calendar", "due_before", "status", "limit"},
            )

            calendars = json_text(client.call_tool(3, "list_calendars", {}))
            self.assertEqual(calendars["count"], 3)
            names = {entry["name"]: entry for entry in calendars["calendars"]}
            self.assertEqual(names["工作"]["type"], "caldav")
            self.assertEqual(names["工作"]["auth"], "basic")
            self.assertIn("127.0.0.1", names["工作"]["url"])
            self.assertNotIn("alice", names["工作"]["url"])
            self.assertNotIn(PASSWORD, json.dumps(calendars, ensure_ascii=False))
            self.assertEqual(names["本地"]["type"], "ics")

            events = json_text(
                client.call_tool(
                    4,
                    "list_events",
                    {"calendar": "工作", "start": "2026-12-24", "end": "2026-12-26"},
                )
            )
            self.assertEqual(events["errors"], [])
            self.assertEqual(events["start"], "2026-12-24T00:00:00Z")
            self.assertEqual(events["end"], "2026-12-26T00:00:00Z")
            self.assertEqual(
                [(e["uid"], e["start"]) for e in events["events"]],
                [
                    ("work-triage", "2026-12-24T09:00:00Z"),
                    ("work-sync", "2026-12-24T10:00:00Z"),
                    ("work-holiday", "2026-12-25"),
                    ("work-triage", "2026-12-25T09:00:00Z"),
                ],
            )

            ics_events = json_text(
                client.call_tool(
                    5,
                    "list_events",
                    {"calendar": "本地", "start": "2026-12-24", "end": "2026-12-25"},
                )
            )
            self.assertEqual(ics_events["count"], 8)
            self.assertIn("ics-utc", {e["uid"] for e in ics_events["events"]})
            self.assertNotIn("ics-folded", {e["uid"] for e in ics_events["events"]})

            tasks = json_text(
                client.call_tool(6, "list_tasks", {"calendar": "任务清单"})
            )
            self.assertEqual(
                [t["uid"] for t in tasks["tasks"]],
                ["todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
            )
            self.assertEqual(tasks["errors"], [])
            all_tasks = json_text(
                client.call_tool(7, "list_tasks", {"calendar": "任务清单", "status": "ALL"})
            )
            self.assertEqual(all_tasks["total"], 6)

            # Tool execution errors -> isError: true.
            error_calls = [
                (8, "list_events", {"calendar": "不存在"}),
                (9, "list_events", {"start": "bad-date"}),
                (10, "list_tasks", {"limit": 0}),
                (11, "no_such_tool", {}),
            ]
            for request_id, tool, arguments in error_calls:
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    self.assertIn("Error:", result["content"][0]["text"])

            ping = client.request(12, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(13, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            client.send_raw("{not valid json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            invalid_params = client.request(
                14, "tools/call", {"name": "list_events", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)
            still_alive = client.request(15, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

    def test_mcp_default_env_config_and_bad_config(self):
        # Default config relative to cwd (.caldav/config.json) + AGENT_CALDAV_DATE.
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(os.path.join(cwd, ".caldav"))
        write_config(
            os.path.join(cwd, ".caldav", "config.json"),
            [{"name": "本地", "ics": self.main_ics}],
        )
        client = McpProcess(["serve"], cwd=cwd, env={"AGENT_CALDAV_DATE": TODAY})
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            calendars = json_text(client.call_tool(2, "list_calendars", {}))
            self.assertEqual(calendars["count"], 1)
            events = json_text(client.call_tool(3, "list_events", {}))
            self.assertEqual(events["start"], "2026-12-24T00:00:00Z")
            self.assertEqual(events["end"], "2026-12-31T00:00:00Z")
            self.assertEqual(events["count"], 10)
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

        # Missing config / bad config / bad --today fail at startup on stderr.
        for args in (
            ["--config", os.path.join(self.dir, "missing.json"), "serve"],
            ["--today", "bad-date", "serve"],
        ):
            with self.subTest(args=args):
                completed = subprocess.run(
                    [sys.executable, str(SCRIPT)] + args,
                    cwd=cwd,
                    input="",
                    text=True,
                    encoding="utf-8",
                    capture_output=True,
                    timeout=20,
                    env={
                        **os.environ,
                        "PYTHONIOENCODING": "utf-8",
                        "AGENT_CALDAV_DATE": "",
                    },
                )
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("Error:", completed.stderr)


# ---------------------------------------------------------------------------
# CLI tests
# ---------------------------------------------------------------------------


class CliTests(CalDavServerCase):
    def setUp(self):
        super().setUp()
        self.config = write_config(
            os.path.join(self.dir, "config.json"),
            [
                {
                    "name": "工作",
                    "url": f"{self.base}/cal/work/",
                    "username": "alice",
                    "password_env": "WORK_CALDAV_PASSWORD",
                },
                {
                    "name": "任务清单",
                    "url": f"{self.base}/cal/tasks/",
                    "username": "alice",
                    "password": PASSWORD,
                },
                {"name": "本地", "ics": "main.ics"},
            ],
        )
        self.rrule_ics = os.path.join(self.dir, "rrule.ics")
        with open(self.rrule_ics, "w", encoding="utf-8", newline="") as handle:
            handle.write(build_rrule_ics())

    def _run(self, args, cwd=None, env_extra=None):
        env = os.environ.copy()
        for key in ("AGENT_CALDAV_CONFIG", "AGENT_CALDAV_DATE", "AGENT_CALDAV_TIMEOUT",
                    "WORK_CALDAV_PASSWORD"):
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

    def test_cli_calendars_events_tasks_and_ics(self):
        calendars = self._run(["--config", self.config, "calendars"])
        self.assertEqual(calendars.returncode, 0, calendars.stderr)
        cal_data = json.loads(calendars.stdout)
        self.assertEqual(cal_data["count"], 3)
        self.assertEqual(
            [c["name"] for c in cal_data["calendars"]], ["工作", "任务清单", "本地"]
        )
        self.assertNotIn(PASSWORD, calendars.stdout)

        # Events from CalDAV (--config/--today before the subcommand).
        events = self._run(
            [
                "--config", self.config, "--today", TODAY, "events",
                "--calendar", "工作", "--start", "2026-12-24", "--end", "2026-12-26",
                "--limit", "10",
            ],
            env_extra={"WORK_CALDAV_PASSWORD": PASSWORD},
        )
        self.assertEqual(events.returncode, 0, events.stderr)
        self.assertEqual(events.stderr, "")
        event_data = json.loads(events.stdout)
        self.assertEqual(event_data["errors"], [])
        self.assertEqual(
            [(e["uid"], e["start"]) for e in event_data["events"]],
            [
                ("work-triage", "2026-12-24T09:00:00Z"),
                ("work-sync", "2026-12-24T10:00:00Z"),
                ("work-holiday", "2026-12-25"),
                ("work-triage", "2026-12-25T09:00:00Z"),
            ],
        )

        # Events from local ICS using env config and env date (default range).
        env = {
            "AGENT_CALDAV_CONFIG": self.config,
            "AGENT_CALDAV_DATE": TODAY,
        }
        local_events = self._run(["events", "--calendar", "本地"], env_extra=env)
        self.assertEqual(local_events.returncode, 0, local_events.stderr)
        local_data = json.loads(local_events.stdout)
        self.assertEqual(local_data["start"], "2026-12-24T00:00:00Z")
        self.assertEqual(local_data["end"], "2026-12-31T00:00:00Z")
        self.assertEqual(local_data["count"], 10)

        # --ics bypasses config entirely (run in an empty directory).
        empty_cwd = os.path.join(self.dir, "no-config")
        os.makedirs(empty_cwd)
        ics_events = self._run(
            [
                "events", "--ics", self.rrule_ics, "--today", TODAY,
                "--start", "2026-12-19", "--end", "2027-01-13", "--limit", "500",
            ],
            cwd=empty_cwd,
        )
        self.assertEqual(ics_events.returncode, 0, ics_events.stderr)
        ics_data = json.loads(ics_events.stdout)
        self.assertEqual(ics_data["total"], 20)
        self.assertEqual(ics_data["errors"], [])
        self.assertTrue(all(e["calendar"] == "rrule.ics" for e in ics_data["events"]))

        # Tasks: default excludes COMPLETED; --all includes it.
        tasks = self._run(
            ["tasks", "--config", self.config, "--calendar", "本地", "--limit", "100"],
        )
        self.assertEqual(tasks.returncode, 0, tasks.stderr)
        task_data = json.loads(tasks.stdout)
        self.assertEqual(
            [t["uid"] for t in task_data["tasks"]],
            ["todo-6", "todo-1", "todo-3", "todo-5", "todo-4"],
        )
        all_tasks = self._run(
            ["tasks", "--config", self.config, "--calendar", "本地", "--all"]
        )
        self.assertEqual(all_tasks.returncode, 0, all_tasks.stderr)
        self.assertEqual(json.loads(all_tasks.stdout)["total"], 6)

        # Tasks from CalDAV.
        caldav_tasks = self._run(
            ["tasks", "--config", self.config, "--calendar", "任务清单",
             "--status", "in-process"],
            env_extra={"WORK_CALDAV_PASSWORD": PASSWORD},
        )
        self.assertEqual(caldav_tasks.returncode, 0, caldav_tasks.stderr)
        self.assertEqual(
            [t["uid"] for t in json.loads(caldav_tasks.stdout)["tasks"]], ["todo-3"]
        )

        # Tasks from --ics with due_before.
        due_ics = self._run(
            ["tasks", "--ics", self.main_ics, "--due-before", "2026-12-26",
             "--today", TODAY],
            cwd=empty_cwd,
        )
        self.assertEqual(due_ics.returncode, 0, due_ics.stderr)
        due_data = json.loads(due_ics.stdout)
        self.assertEqual([t["uid"] for t in due_data["tasks"]], ["todo-6", "todo-1"])
        self.assertEqual(due_data["tasks"][0]["calendar"], "main.ics")

        # Both --all and --status is an error.
        conflict = self._run(
            ["tasks", "--ics", self.main_ics, "--all", "--status", "COMPLETED"]
        )
        self.assertEqual(conflict.returncode, 2)
        self.assertEqual(conflict.stdout, "")
        self.assertIn("Error:", conflict.stderr)

    def test_cli_default_config_env_and_errors(self):
        # Default config path: cwd/.caldav/config.json.
        cwd = os.path.join(self.dir, "default-cwd")
        os.makedirs(os.path.join(cwd, ".caldav"))
        write_config(
            os.path.join(cwd, ".caldav", "config.json"),
            [{"name": "本地", "ics": self.main_ics}],
        )
        listed = self._run(["calendars"], cwd=cwd)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(listed.stdout)["count"], 1)

        # --config after the subcommand works.
        after = self._run(["calendars", "--config", self.config])
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertEqual(json.loads(after.stdout)["count"], 3)

        # Errors: exit 2, stderr only, stdout empty.
        no_config_cwd = os.path.join(self.dir, "empty-cwd")
        os.makedirs(no_config_cwd)
        bad_invocations = [
            (["calendars"], no_config_cwd, None),
            (["--config", os.path.join(self.dir, "missing.json"), "events"], self.dir, None),
            (["--config", self.config, "events", "--calendar", "不存在"], self.dir, None),
            (["--config", self.config, "events", "--start", "bad"], self.dir, None),
            (["--config", self.config, "events", "--start", "2026-12-25", "--end", "2026-12-24"], self.dir, None),
            (["--config", self.config, "events", "--limit", "0"], self.dir, None),
            (["--config", self.config, "tasks", "--limit", "501"], self.dir, None),
            (["--config", self.config, "tasks", "--due-before", "bad"], self.dir, None),
            (["--config", self.config, "events", "--ics", ""], self.dir, None),
            (["--config", self.config, "events", "--today", "bad-date"], self.dir, None),
            (["--config", self.config, "events", "--bogus"], self.dir, None),
            (["events"], no_config_cwd, {"AGENT_CALDAV_DATE": "bad-date"}),
        ]
        for args, cwd, env_extra in bad_invocations:
            with self.subTest(args=args):
                completed = self._run(args, cwd=cwd, env_extra=env_extra)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("error", completed.stderr.lower())

        # Missing --ics file is a per-calendar error in the JSON result (exit 0).
        missing_ics = self._run(
            ["events", "--ics", os.path.join(self.dir, "missing.ics")],
            cwd=no_config_cwd,
        )
        self.assertEqual(missing_ics.returncode, 0, missing_ics.stderr)
        missing_data = json.loads(missing_ics.stdout)
        self.assertEqual(missing_data["events"], [])
        self.assertEqual(missing_data["errors"][0]["calendar"], "missing.ics")
        self.assertIn("cannot read ICS file", missing_data["errors"][0]["error"])


if __name__ == "__main__":
    unittest.main()
