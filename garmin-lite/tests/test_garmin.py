"""Tests for garmin_lite (standard-library unittest only).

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
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import garmin_lite as gl  # noqa: E402

SCRIPT = ROOT / "garmin_lite.py"
TODAY = "2026-12-24"

DAILY_CSV = """Date, Sleep Minutes , sleep_score,hrv_ms,resting_hr,steps,body_battery_max,body_battery_min,stress_avg,resp_rate,spo2,weight_kg
2026-12-18,420,80,52,58,8200,85,20,32,14.2,97,72.5
2026-12-19,450,85,55,57,9100,90,25,28,14.0,98,72.1
not-a-date,430,80,50,56,8000,80,20,30,14.0,97,72.0
,430,80,50,56,8000,80,20,30,14.0,97,72.0
2026-12-20,, ,48,,,70,,,13.8,,
2026-12-21,480,88,60,55,10000,95,30,25,14.5,98,71.8
2026-12-22,390,75,45,60,6000,80,15,40,13.9,96,72.0
2026-12-23,500,90,65,54,11000,98,35,22,14.6,99,71.5
2026-12-24,460,86,58,56,abc,92,28,27,14.3,98,71.9
2026-12-25,430,82,50,59,7000,84,22,35,14.1,97,71.7
"""

DAILY2_JSON = [
    {
        "date": "2026-12-24",
        "sleep_score": 91,
        "hrv_ms": 59,
        "resting_hr": None,
        "steps": 9500,
        "weight_kg": 71.6,
    },
    {
        "date": "2026-12-26",
        "sleep_minutes": 415,
        "sleep_score": 79,
        "hrv_ms": 49,
        "resting_hr": 57,
        "steps": 7800,
        "body_battery_max": 83,
        "body_battery_min": 21,
        "stress_avg": 30,
        "resp_rate": 14.0,
        "spo2": 97,
        "weight_kg": 71.4,
    },
]

ACTIVITIES_CSV = """Start Time,Type,Name,Duration Min,Distance Km,Avg HR,Max HR,Calories
2026-12-24T07:30:00+08:00,Running,晨跑,32.5,5.2,145,168,320
2026-12-24 18:00:00,Strength,力量训练,45,,110,150,250
2026-12-22,Cycling,骑行,60,20.5,130,155,500
2026-12-23T08:00:00Z,Walking,散步,abc,2.0,100,120,150
2026-12-21T09:00:00Z,Walk,步行,,3.1,95,110,
2026-12-24T20:00:00,Yoga,瑜伽,30,0,85,100,120
,Running,No Date,30,5,140,160,300
not-a-date,Rowing,划船,30,4,120,140,200
"""

ACTIVITIES2_JSON = {
    "daily": [
        {
            "date": "2026-12-29",
            "sleep_minutes": 405,
            "sleep_score": 78,
            "hrv_ms": 47,
            "resting_hr": 58,
            "steps": 8100,
            "body_battery_max": 82,
            "body_battery_min": 19,
            "stress_avg": 31,
            "resp_rate": 14.0,
            "spo2": 97,
            "weight_kg": 71.3,
        }
    ],
    "activities": [
        {
            "date": "2026-12-26",
            "type": "Hiking",
            "name": "徒步",
            "duration_min": 120,
            "distance_km": 8.4,
            "avg_hr": 125,
            "max_hr": 150,
            "calories": 600,
        },
        {
            "date": "2026-12-24",
            "start_time": "2026-12-24T21:30:00+08:00",
            "type": "running",
            "name": "夜跑",
            "duration_min": 20,
            "distance_km": 3.0,
            "avg_hr": 150,
            "max_hr": 170,
            "calories": 210,
        },
        {"type": "NoDate", "name": "缺日期", "duration_min": 10},
        {
            "date": "2026-12-27",
            "start_time": "2026-12-27T10:00:00Z",
            "type": "Rowing",
            "name": "划船",
            "duration_min": 45,
            "distance_km": 6.0,
            "avg_hr": 125,
            "max_hr": 140,
            "calories": 330,
        },
        {"date": "bad-date", "type": "X"},
        "not-an-object",
    ],
}


def write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def build_fixture_dir(base: str) -> str:
    data_dir = os.path.join(base, "health-data")
    os.makedirs(data_dir)
    write_text(os.path.join(data_dir, "daily.csv"), DAILY_CSV)
    write_text(
        os.path.join(data_dir, "daily2.json"),
        json.dumps(DAILY2_JSON, ensure_ascii=False),
    )
    write_text(os.path.join(data_dir, "activities.csv"), ACTIVITIES_CSV)
    write_text(
        os.path.join(data_dir, "activities2.json"),
        json.dumps(ACTIVITIES2_JSON, ensure_ascii=False),
    )
    return data_dir


class McpProcess:
    def __init__(self, args, cwd=None, env=None):
        run_env = os.environ.copy()
        for key in ("AGENT_GARMIN_DIR", "AGENT_GARMIN_DATE"):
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
# Fixture-based application tests
# ---------------------------------------------------------------------------


class FixtureAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.data_dir = build_fixture_dir(self.dir)
        self.app = gl.GarminApp(self.data_dir, today=TODAY)

    def test_list_days_range_merge_missing_values_and_limit(self):
        result = self.app.list_days()
        self.assertEqual(result["start"], "2026-12-18")
        self.assertEqual(result["end"], "2026-12-25")
        self.assertEqual(result["today"], TODAY)
        self.assertEqual(result["count"], 7)
        self.assertEqual(result["total"], 7)
        self.assertFalse(result["truncated"])
        self.assertEqual(
            [d["date"] for d in result["days"]],
            ["2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21", "2026-12-20", "2026-12-19", "2026-12-18"],
        )
        self.assertEqual(set(result["days"][0]), set(gl.DAILY_FIELDS))

        day24 = result["days"][0]
        # daily2.json is processed after daily.csv: non-null fields override,
        # null fields do not erase existing values.
        self.assertEqual(day24["sleep_minutes"], 460)
        self.assertEqual(day24["sleep_score"], 91)
        self.assertEqual(day24["hrv_ms"], 59)
        self.assertEqual(day24["resting_hr"], 56)
        self.assertEqual(day24["steps"], 9500)
        self.assertEqual(day24["body_battery_max"], 92)
        self.assertEqual(day24["body_battery_min"], 28)
        self.assertEqual(day24["stress_avg"], 27)
        self.assertEqual(day24["resp_rate"], 14.3)
        self.assertEqual(day24["spo2"], 98)
        self.assertEqual(day24["weight_kg"], 71.6)

        day20 = [d for d in result["days"] if d["date"] == "2026-12-20"][0]
        self.assertIsNone(day20["sleep_minutes"])
        self.assertIsNone(day20["sleep_score"])
        self.assertEqual(day20["hrv_ms"], 48)
        self.assertIsNone(day20["resting_hr"])
        self.assertIsNone(day20["steps"])
        self.assertEqual(day20["body_battery_max"], 70)
        self.assertIsNone(day20["body_battery_min"])
        self.assertIsNone(day20["stress_avg"])
        self.assertEqual(day20["resp_rate"], 13.8)
        self.assertIsNone(day20["spo2"])
        self.assertIsNone(day20["weight_kg"])

        self.assertEqual(len(result["warnings"]), 9)
        self.assertTrue(any("daily.csv: line 10" in w and "invalid value for steps" in w for w in result["warnings"]))

        # Explicit range [2026-12-24, 2026-12-27): 24, 25, 26 (29 is 12-29).
        three = self.app.list_days(start="2026-12-24", end="2026-12-27")
        self.assertEqual([d["date"] for d in three["days"]], ["2026-12-26", "2026-12-25", "2026-12-24"])
        day26 = three["days"][0]
        self.assertEqual(day26["sleep_minutes"], 415)
        self.assertEqual(day26["weight_kg"], 71.4)
        self.assertEqual(three["count"], 3)

        # Only start -> start+7; only end -> end-7.
        only_start = self.app.list_days(start="2026-12-24")
        self.assertEqual(only_start["start"], "2026-12-24")
        self.assertEqual(only_start["end"], "2026-12-31")
        self.assertEqual(
            [d["date"] for d in only_start["days"]],
            ["2026-12-29", "2026-12-26", "2026-12-25", "2026-12-24"],
        )
        only_end = self.app.list_days(end="2026-12-25")
        self.assertEqual(only_end["start"], "2026-12-18")
        self.assertEqual(only_end["end"], "2026-12-25")
        self.assertEqual(only_end["count"], 7)

        limited = self.app.list_days(limit=2)
        self.assertEqual([d["date"] for d in limited["days"]], ["2026-12-24", "2026-12-23"])
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 7)
        self.assertTrue(limited["truncated"])

        for kwargs in (
            {"limit": 0},
            {"limit": 1001},
            {"limit": "x"},
            {"start": "bad"},
            {"end": "2026-13-40"},
            {"start": "2026-12-25", "end": "2026-12-25"},
            {"start": "2026-12-25", "end": "2026-12-24"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(gl.GarminError):
                    self.app.list_days(**kwargs)

    def test_get_day_metrics_activities_and_no_data(self):
        day = self.app.get_day("2026-12-24")
        self.assertEqual(day["date"], "2026-12-24")
        self.assertEqual(day["daily"]["steps"], 9500)
        self.assertEqual(day["daily"]["sleep_score"], 91)
        activities = day["activities"]
        self.assertEqual(
            [a["name"] for a in activities], ["夜跑", "瑜伽", "力量训练", "晨跑"]
        )
        self.assertEqual(
            set(activities[0]),
            {"date", "start_time", "type", "name", "duration_min", "distance_km", "avg_hr", "max_hr", "calories"},
        )
        night = activities[0]
        self.assertEqual(night["date"], "2026-12-24")
        self.assertEqual(night["start_time"], "2026-12-24T21:30:00+08:00")
        self.assertEqual(night["type"], "running")
        self.assertEqual(night["duration_min"], 20)
        self.assertEqual(night["distance_km"], 3.0)
        self.assertEqual(night["avg_hr"], 150)
        self.assertEqual(night["max_hr"], 170)
        self.assertEqual(night["calories"], 210)
        run = [a for a in activities if a["name"] == "晨跑"][0]
        self.assertEqual(run["start_time"], "2026-12-24T07:30:00+08:00")
        self.assertEqual(run["duration_min"], 32.5)
        strength = [a for a in activities if a["name"] == "力量训练"][0]
        self.assertIsNone(strength["distance_km"])
        yoga = [a for a in activities if a["name"] == "瑜伽"][0]
        self.assertEqual(yoga["start_time"], "2026-12-24T20:00:00")
        self.assertEqual(yoga["distance_km"], 0)

        day23 = self.app.get_day("2026-12-23")
        self.assertEqual(len(day23["activities"]), 1)
        walk = day23["activities"][0]
        self.assertEqual(walk["name"], "散步")
        self.assertEqual(walk["start_time"], "2026-12-23T08:00:00Z")
        self.assertIsNone(walk["duration_min"])
        self.assertEqual(walk["distance_km"], 2.0)
        self.assertEqual(walk["calories"], 150)

        # A date with neither daily metrics nor activities is not an error.
        empty_day = self.app.get_day("2026-12-28")
        self.assertEqual(empty_day["date"], "2026-12-28")
        self.assertIsNone(empty_day["daily"])
        self.assertEqual(empty_day["activities"], [])

        # Date with activities but no daily metrics.
        day27 = self.app.get_day("2026-12-27")
        self.assertIsNone(day27["daily"])
        self.assertEqual([a["name"] for a in day27["activities"]], ["划船"])

        for bad in ("", "   ", "bad-date", "2026-13-40", None, 123):
            with self.subTest(bad=bad):
                with self.assertRaises(gl.GarminError):
                    self.app.get_day(bad)

    def test_list_activities_range_type_order_and_limit(self):
        result = self.app.list_activities()
        self.assertEqual(result["start"], "2026-12-18")
        self.assertEqual(result["end"], "2026-12-25")
        self.assertEqual(result["type"], None)
        self.assertEqual(result["count"], 7)
        self.assertEqual(result["total"], 7)
        self.assertFalse(result["truncated"])
        self.assertEqual(
            [(a["date"], a["start_time"], a["name"]) for a in result["activities"]],
            [
                ("2026-12-24", "2026-12-24T21:30:00+08:00", "夜跑"),
                ("2026-12-24", "2026-12-24T20:00:00", "瑜伽"),
                ("2026-12-24", "2026-12-24T18:00:00", "力量训练"),
                ("2026-12-24", "2026-12-24T07:30:00+08:00", "晨跑"),
                ("2026-12-23", "2026-12-23T08:00:00Z", "散步"),
                ("2026-12-22", "2026-12-22", "骑行"),
                ("2026-12-21", "2026-12-21T09:00:00Z", "步行"),
            ],
        )
        date_only = [a for a in result["activities"] if a["name"] == "骑行"][0]
        self.assertEqual(date_only["start_time"], "2026-12-22")
        self.assertEqual(date_only["duration_min"], 60)
        self.assertEqual(date_only["distance_km"], 20.5)

        # Case-insensitive exact type filter.
        running = self.app.list_activities(type_filter="RUNNING")
        self.assertEqual(
            [a["name"] for a in running["activities"]], ["夜跑", "晨跑"]
        )
        self.assertEqual(running["type"], "RUNNING")
        hiking = self.app.list_activities(
            start="2026-12-24", end="2026-12-28", type_filter="hiking"
        )
        self.assertEqual([a["name"] for a in hiking["activities"]], ["徒步"])
        self.assertEqual(hiking["total"], 1)
        self.assertEqual(hiking["count"], 1)
        self.assertFalse(self.app.list_activities(type_filter="swimming")["activities"])

        # Explicit range 24..28: 24 (4) + 27 Rowing + 26 Hiking (date order).
        ranged = self.app.list_activities(start="2026-12-24", end="2026-12-28")
        self.assertEqual(
            [(a["date"], a["name"]) for a in ranged["activities"]],
            [
                ("2026-12-27", "划船"),
                ("2026-12-26", "徒步"),
                ("2026-12-24", "夜跑"),
                ("2026-12-24", "瑜伽"),
                ("2026-12-24", "力量训练"),
                ("2026-12-24", "晨跑"),
            ],
        )
        self.assertEqual(ranged["count"], 6)

        # Only start -> start+7.
        only_start = self.app.list_activities(start="2026-12-24")
        self.assertEqual(only_start["start"], "2026-12-24")
        self.assertEqual(only_start["end"], "2026-12-31")
        self.assertEqual(only_start["count"], 6)

        limited = self.app.list_activities(limit=2)
        self.assertEqual([a["name"] for a in limited["activities"]], ["夜跑", "瑜伽"])
        self.assertEqual(limited["count"], 2)
        self.assertEqual(limited["total"], 7)
        self.assertTrue(limited["truncated"])

        for kwargs in (
            {"limit": 0},
            {"limit": 1001},
            {"type_filter": 123},
            {"start": "bad"},
            {"start": "2026-12-25", "end": "2026-12-25"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(gl.GarminError):
                    self.app.list_activities(**kwargs)

    def test_summarize_default_window_metrics_activities_and_empty(self):
        result = self.app.summarize()
        self.assertEqual(result["start"], "2026-12-18")
        self.assertEqual(result["end"], "2026-12-25")
        self.assertEqual(result["today"], TODAY)
        days = result["days"]
        self.assertEqual(days["records"], 7)
        self.assertEqual(days["sleep_minutes"], {"avg": 450.0, "median": 455.0, "n": 6})
        self.assertEqual(days["hrv_ms"], {"avg": 54.9, "median": 55.0, "n": 7})
        self.assertEqual(days["resting_hr"], {"avg": 56.7, "median": 56.5, "n": 6})
        self.assertEqual(days["steps"], {"avg": 8966.7, "median": 9300.0, "n": 6})

        activities = result["activities"]
        self.assertEqual(activities["count"], 7)
        self.assertEqual(
            activities["by_type"],
            {"cycling": 1, "running": 2, "strength": 1, "walk": 1, "walking": 1, "yoga": 1},
        )
        self.assertEqual(
            activities["duration_min"], {"total": 187.5, "avg": 37.5, "n": 5}
        )
        self.assertEqual(
            activities["distance_km"], {"total": 33.8, "avg": 5.63, "n": 6}
        )
        self.assertEqual(
            activities["calories"], {"total": 1550.0, "avg": 258.3, "n": 6}
        )
        self.assertEqual(len(result["warnings"]), 9)

        # Explicit sub-range 24..30: days 24,25,26,29; activities 24(4)+26+27.
        sub = self.app.summarize(start="2026-12-24", end="2026-12-30")
        self.assertEqual(sub["days"]["records"], 4)
        self.assertEqual(sub["days"]["sleep_minutes"]["n"], 4)
        self.assertEqual(sub["days"]["sleep_minutes"]["avg"], 427.5)  # 460,430,415,405
        self.assertEqual(sub["days"]["sleep_minutes"]["median"], 422.5)
        self.assertEqual(sub["activities"]["count"], 6)
        self.assertEqual(sub["activities"]["duration_min"], {"total": 292.5, "avg": 48.8, "n": 6})

        # Empty range: honest nulls and zero sample counts.
        empty = self.app.summarize(start="2020-01-01", end="2020-01-08")
        self.assertEqual(empty["days"]["records"], 0)
        for field in ("sleep_minutes", "hrv_ms", "resting_hr", "steps"):
            self.assertEqual(empty["days"][field], {"avg": None, "median": None, "n": 0})
        self.assertEqual(empty["activities"]["count"], 0)
        self.assertEqual(empty["activities"]["by_type"], {})
        for field in ("duration_min", "distance_km", "calories"):
            self.assertEqual(
                empty["activities"][field], {"total": 0.0, "avg": None, "n": 0}
            )

        for kwargs in (
            {"start": "bad"},
            {"start": "2026-12-25", "end": "2026-12-25"},
            {"end": "not-a-date"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(gl.GarminError):
                    self.app.summarize(**kwargs)

    def test_activity_tie_order_is_stable_for_same_and_null_start_time(self):
        data_dir = os.path.join(self.dir, "tie-order")
        os.makedirs(data_dir)
        rows = [
            {"date": "2026-12-24", "start_time": "2026-12-24T08:00:00Z", "type": "run", "name": "A"},
            {"date": "2026-12-24", "type": "run", "name": "B"},
            {"date": "2026-12-24", "start_time": "2026-12-24T08:00:00Z", "type": "run", "name": "C"},
            {"date": "2026-12-24", "type": "run", "name": "D"},
            {"date": "2026-12-24", "start_time": "2026-12-24T20:00:00Z", "type": "run", "name": "E"},
            {"date": "2026-12-24", "start_time": "2026-12-24T08:00:00Z", "type": "run", "name": "F"},
        ]
        write_text(
            os.path.join(data_dir, "activities.json"),
            json.dumps(rows, ensure_ascii=False),
        )
        app = gl.GarminApp(data_dir, today=TODAY)
        # Descending start_time first; ties at 08:00 and nulls (sorted last)
        # each keep their original reading order.
        expected = ["E", "A", "C", "F", "B", "D"]
        self.assertEqual(
            [a["name"] for a in app.get_day("2026-12-24")["activities"]], expected
        )
        listed = app.list_activities(start="2026-12-24", end="2026-12-25")
        self.assertEqual([a["name"] for a in listed["activities"]], expected)

    def test_round_half_up_for_metrics_and_activities(self):
        # Direct helper checks: banker's rounding would give 10.2 / 10.3 / 0.25.
        self.assertEqual(gl.round_half_up(10.25, 1), 10.3)
        self.assertEqual(gl.round_half_up(10.35, 1), 10.4)
        self.assertEqual(gl.round_half_up(0.255, 2), 0.26)
        self.assertEqual(gl.round_half_up(0.085, 2), 0.09)

        data_dir = os.path.join(self.dir, "rounding")
        os.makedirs(data_dir)
        daily = [
            {"date": "2026-12-20", "sleep_minutes": 10, "hrv_ms": 10.1},
            {"date": "2026-12-21", "sleep_minutes": 10, "hrv_ms": 10.4},
            {"date": "2026-12-22", "sleep_minutes": 10},
            {"date": "2026-12-23", "sleep_minutes": 11},
        ]
        activities = [
            {"date": "2026-12-24", "start_time": "2026-12-24T08:00:00Z", "type": "run", "duration_min": 10, "distance_km": 0.125, "calories": 100},
            {"date": "2026-12-24", "start_time": "2026-12-24T09:00:00Z", "type": "run", "duration_min": 10, "distance_km": 0.125, "calories": 100},
            {"date": "2026-12-24", "start_time": "2026-12-24T10:00:00Z", "type": "run", "duration_min": 10, "distance_km": 0.005, "calories": 100},
            {"date": "2026-12-24", "start_time": "2026-12-24T11:00:00Z", "type": "run", "duration_min": 11, "calories": 101},
        ]
        write_text(
            os.path.join(data_dir, "daily.json"),
            json.dumps({"daily": daily}, ensure_ascii=False),
        )
        write_text(
            os.path.join(data_dir, "activities.json"),
            json.dumps({"activities": activities}, ensure_ascii=False),
        )
        app = gl.GarminApp(data_dir, today=TODAY)
        result = app.summarize(start="2026-12-20", end="2026-12-25")
        # 10,10,10,11 -> mean 10.25 -> 10.3; median (10+10)/2 = 10.0.
        self.assertEqual(
            result["days"]["sleep_minutes"], {"avg": 10.3, "median": 10.0, "n": 4}
        )
        # 10.1,10.4 -> mean and median both 10.25 -> 10.3.
        self.assertEqual(
            result["days"]["hrv_ms"], {"avg": 10.3, "median": 10.3, "n": 2}
        )
        self.assertEqual(
            result["activities"]["duration_min"],
            {"total": 41.0, "avg": 10.3, "n": 4},
        )
        # 0.125+0.125+0.005 = 0.255 -> 0.26; mean 0.085 -> 0.09.
        self.assertEqual(
            result["activities"]["distance_km"],
            {"total": 0.26, "avg": 0.09, "n": 3},
        )
        self.assertEqual(
            result["activities"]["calories"],
            {"total": 401.0, "avg": 100.3, "n": 4},
        )

    def test_stats_counts_ranges_files_and_warnings(self):
        stats = self.app.stats()
        self.assertEqual(stats["data_dir"], os.path.abspath(self.data_dir))
        self.assertEqual(stats["today"], TODAY)
        self.assertEqual(stats["daily"]["count"], 10)
        self.assertEqual(stats["daily"]["start"], "2026-12-18")
        self.assertEqual(stats["daily"]["end"], "2026-12-29")
        self.assertEqual(
            stats["daily"]["files"], ["activities2.json", "daily.csv", "daily2.json"]
        )
        self.assertEqual(stats["activities"]["count"], 9)
        self.assertEqual(stats["activities"]["start"], "2026-12-21")
        self.assertEqual(stats["activities"]["end"], "2026-12-27")
        self.assertEqual(
            stats["activities"]["files"], ["activities.csv", "activities2.json"]
        )
        warnings = stats["warnings"]
        self.assertEqual(len(warnings), 9)
        expected_fragments = [
            "daily.csv: line 4: invalid date 'not-a-date'; row skipped",
            "daily.csv: line 5: missing date; row skipped",
            "daily.csv: line 10: invalid value for steps: 'abc'; set to None",
            "activities.csv: line 5: invalid value for duration_min: 'abc'; set to None",
            "activities.csv: line 8: missing date/start_time; row skipped",
            "activities.csv: line 9: invalid start_time 'not-a-date'; row skipped",
            "activities2.json[3]: missing date/start_time; row skipped",
            "activities2.json[5]: invalid date 'bad-date'; row skipped",
            "activities2.json[6]: expected a JSON object; row skipped",
        ]
        for fragment in expected_fragments:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, warnings)

    def test_today_injection_changes_default_window_only(self):
        app = gl.GarminApp(self.data_dir, today="2026-12-25")
        result = app.list_days()
        self.assertEqual(result["start"], "2026-12-19")
        self.assertEqual(result["end"], "2026-12-26")
        self.assertEqual(
            [d["date"] for d in result["days"]],
            ["2026-12-25", "2026-12-24", "2026-12-23", "2026-12-22", "2026-12-21", "2026-12-20", "2026-12-19"],
        )
        # Explicit ranges are unaffected by today.
        explicit = app.list_days(start="2026-12-26", end="2026-12-27")
        self.assertEqual([d["date"] for d in explicit["days"]], ["2026-12-26"])
        # today_fn overrides fixed/env date.
        fn_app = gl.GarminApp(self.data_dir, today_fn=lambda: date(2026, 12, 20))
        self.assertEqual(fn_app.list_days()["today"], "2026-12-20")
        self.assertEqual(fn_app.list_days()["start"], "2026-12-14")
        self.assertEqual(fn_app.list_days()["end"], "2026-12-21")


class RobustnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def test_bad_files_and_rows_warn_but_do_not_crash(self):
        data_dir = os.path.join(self.dir, "data")
        os.makedirs(data_dir)
        write_text(
            os.path.join(data_dir, "daily.csv"),
            "DATE, Sleep Minutes ,HRV MS\n2026-12-24,420,50\n",
        )
        write_text(
            os.path.join(data_dir, "daily-broken.csv"),
            "foo,bar\n1,2\n",
        )
        write_text(os.path.join(data_dir, "daily-bad.json"), "{not json")
        write_text(os.path.join(data_dir, "daily-weird.json"), '{"foo": 1}')
        write_text(os.path.join(data_dir, "daily-empty.csv"), "")
        write_text(
            os.path.join(data_dir, "daily0-camel.json"),
            json.dumps(
                {
                    "daily": [
                        {
                            "date": "2026-12-24",
                            "sleepMinutes": 400,
                            "restingHR": 55,
                            "bodyBatteryMax": 88,
                            "spo2": 99,
                        }
                    ]
                }
            ),
        )
        write_text(
            os.path.join(data_dir, "activities-bad.json"),
            json.dumps(
                {
                    "activities": [
                        1,
                        "x",
                        {"date": "2026-12-24", "start_time": "not-a-time", "type": "Run", "durationMin": 30},
                        {"date": "2026-12-25", "type": "Walk", "duration_min": "NaN"},
                    ]
                }
            ),
        )
        write_text(
            os.path.join(data_dir, "activities-empty.csv"), "Start Time,Type\n"
        )
        with open(os.path.join(data_dir, "daily-latin1.csv"), "wb") as handle:
            handle.write(b"date,steps\n2026-12-23,\xff\xfe\n")
        write_text(os.path.join(data_dir, "notes.txt"), "ignored\n")

        app = gl.GarminApp(data_dir, today=TODAY)
        days = app.list_days(start="2026-12-23", end="2026-12-26")
        # daily.csv and daily0-camel.json are merged for 2026-12-24:
        # camelCase keys are normalized; daily0-camel.json sorts after daily.csv
        # so its non-null fields override, while absent hrv_ms keeps daily.csv's 50.
        self.assertEqual([d["date"] for d in days["days"]], ["2026-12-24"])
        day = days["days"][0]
        self.assertEqual(day["sleep_minutes"], 400)
        self.assertEqual(day["hrv_ms"], 50)
        self.assertEqual(day["resting_hr"], 55)
        self.assertEqual(day["body_battery_max"], 88)
        self.assertEqual(day["spo2"], 99)

        tasks = app.list_activities(start="2026-12-24", end="2026-12-26")
        # invalid start_time becomes None (row kept); NaN duration becomes None (row kept).
        self.assertEqual([a["type"] for a in tasks["activities"]], ["Walk", "Run"])
        run = [a for a in tasks["activities"] if a["type"] == "Run"][0]
        self.assertIsNone(run["start_time"])
        self.assertEqual(run["duration_min"], 30)
        walk = [a for a in tasks["activities"] if a["type"] == "Walk"][0]
        self.assertIsNone(walk["duration_min"])

        stats = app.stats()
        warnings = stats["warnings"]
        for fragment in (
            "daily-broken.csv: missing required column 'date'",
            "daily-bad.json: invalid JSON",
            "daily-weird.json: JSON object has neither 'daily' nor 'activities'",
            "daily-empty.csv: empty CSV file",
            "daily-latin1.csv: not valid UTF-8",
            "activities-bad.json[1]: expected a JSON object",
            "activities-bad.json[2]: expected a JSON object",
            "activities-bad.json[3]: invalid start_time 'not-a-time'",
            "activities-bad.json[4]: invalid value for duration_min: 'NaN'",
        ):
            with self.subTest(fragment=fragment):
                self.assertTrue(
                    any(fragment in warning for warning in warnings),
                    f"missing warning {fragment!r} in {warnings}",
                )
        self.assertFalse(any("notes.txt" in warning for warning in warnings))
        self.assertIn("daily.csv", stats["daily"]["files"])
        self.assertIn("daily0-camel.json", stats["daily"]["files"])

    def test_empty_directory_and_missing_directory(self):
        empty_dir = os.path.join(self.dir, "empty")
        os.makedirs(empty_dir)
        app = gl.GarminApp(empty_dir, today=TODAY)
        days = app.list_days()
        self.assertEqual(days["count"], 0)
        self.assertEqual(days["total"], 0)
        self.assertEqual(days["start"], "2026-12-18")
        self.assertEqual(days["end"], "2026-12-25")
        self.assertEqual(len(days["warnings"]), 1)
        self.assertIn("no daily*/activities* CSV/JSON data files found", days["warnings"][0])
        summary = app.summarize()
        self.assertEqual(summary["days"]["records"], 0)
        self.assertEqual(
            summary["days"]["sleep_minutes"], {"avg": None, "median": None, "n": 0}
        )
        self.assertEqual(summary["activities"]["count"], 0)
        self.assertEqual(
            summary["activities"]["duration_min"], {"total": 0.0, "avg": None, "n": 0}
        )
        day = app.get_day("2026-12-24")
        self.assertIsNone(day["daily"])
        self.assertEqual(day["activities"], [])
        stats = app.stats()
        self.assertEqual(stats["daily"]["count"], 0)
        self.assertIsNone(stats["daily"]["start"])
        self.assertIsNone(stats["daily"]["end"])
        self.assertEqual(stats["activities"]["count"], 0)
        self.assertEqual(stats["daily"]["files"], [])
        self.assertEqual(stats["activities"]["files"], [])

        with self.assertRaises(gl.GarminError):
            gl.GarminApp(os.path.join(self.dir, "missing-dir"), today=TODAY)

    def test_normalization_helpers_and_today_resolution(self):
        self.assertEqual(gl.normalize_key("Start Time"), "start_time")
        self.assertEqual(gl.normalize_key("startTime"), "start_time")
        self.assertEqual(gl.normalize_key(" HRV (ms) "), "hrv_ms")
        self.assertEqual(gl.normalize_key("Sleep  Minutes"), "sleep_minutes")
        self.assertEqual(gl.normalize_key("DATE"), "date")
        self.assertEqual(gl.normalize_key("bodyBatteryMax"), "body_battery_max")
        self.assertEqual(gl.normalize_key("avgHR"), "avg_hr")
        self.assertEqual(gl.normalize_key("spO2"), "spo2")

        self.assertEqual(gl._parse_start_time("2026-12-24"), ("2026-12-24", "2026-12-24", None))
        self.assertEqual(
            gl._parse_start_time("2026-12-24T07:30:00+08:00"),
            ("2026-12-24", "2026-12-24T07:30:00+08:00", None),
        )
        self.assertEqual(
            gl._parse_start_time("2026-12-24 18:00:00"),
            ("2026-12-24", "2026-12-24T18:00:00", None),
        )
        self.assertEqual(
            gl._parse_start_time("2026-12-24T09:00:00Z"),
            ("2026-12-24", "2026-12-24T09:00:00Z", None),
        )
        self.assertEqual(gl._parse_start_time("bad"), (None, None, "invalid"))
        self.assertEqual(gl._parse_start_time(""), (None, None, "missing"))

        today = date(2026, 12, 24)
        self.assertEqual(gl.resolve_range(None, None, today), ("2026-12-18", "2026-12-25"))
        self.assertEqual(gl.resolve_range("2026-12-24", "", today), ("2026-12-24", "2026-12-31"))
        self.assertEqual(gl.resolve_range(None, "2026-12-25", today), ("2026-12-18", "2026-12-25"))
        self.assertEqual(
            gl.resolve_range("2026-12-20", "2026-12-22", today), ("2026-12-20", "2026-12-22")
        )
        for start, end in (("2026-12-25", "2026-12-25"), ("2026-12-25", "2026-12-24")):
            with self.assertRaises(gl.GarminError):
                gl.resolve_range(start, end, today)
        with self.assertRaises(gl.GarminError):
            gl.resolve_range("bad", None, today)
        self.assertEqual(
            gl.parse_date_arg("2026-12-24T09:00:00+08:00", "x"), date(2026, 12, 24)
        )

        with mock_env({"AGENT_GARMIN_DATE": "2026-12-31"}):
            self.assertEqual(gl.resolve_today(None), "2026-12-31")
            self.assertEqual(gl.resolve_today("2026-12-24"), "2026-12-24")
        with mock_env({"AGENT_GARMIN_DATE": "bad"}):
            with self.assertRaises(gl.GarminError):
                gl.resolve_today(None)
        for bad in ("2026/12/24", "bad", "2026-13-40"):
            with self.assertRaises(gl.GarminError):
                gl.resolve_today(bad)

    def test_warnings_are_capped(self):
        data_dir = os.path.join(self.dir, "many-bad")
        os.makedirs(data_dir)
        rows = ["date,steps"] + ["bad-date,1"] * 260
        write_text(os.path.join(data_dir, "daily.csv"), "\n".join(rows) + "\n")
        stats = gl.GarminApp(data_dir, today=TODAY).stats()
        self.assertEqual(len(stats["warnings"]), gl.MAX_WARNINGS + 1)
        self.assertIn("additional warnings truncated", stats["warnings"][-1])


class mock_env:
    """Tiny helper to temporarily set/remove env vars."""

    def __init__(self, values):
        self.values = values
        self.saved = {}

    def __enter__(self):
        for key, value in self.values.items():
            self.saved[key] = os.environ.get(key)
            os.environ[key] = value
        return self

    def __exit__(self, exc_type, exc, tb):
        for key, previous in self.saved.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


# ---------------------------------------------------------------------------
# MCP stdio tests
# ---------------------------------------------------------------------------


class McpStdioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.data_dir = build_fixture_dir(self.dir)

    def test_mcp_stdio_full_flow(self):
        client = McpProcess(["--data-dir", self.data_dir, "--today", TODAY, "serve"])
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
            self.assertEqual(init_result["serverInfo"]["name"], "garmin-lite")
            self.assertIn("tools", init_result["capabilities"])
            self.assertIn("instructions", init_result)

            client.notify("notifications/initialized")
            listed = client.request(2, "tools/list")
            tools = {tool["name"]: tool for tool in listed["result"]["tools"]}
            self.assertEqual(
                set(tools), {"list_days", "get_day", "list_activities", "summarize", "stats"}
            )
            for tool in tools.values():
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertTrue(tool["description"])
            self.assertEqual(tools["get_day"]["inputSchema"]["required"], ["date"])
            self.assertEqual(
                set(tools["list_days"]["inputSchema"]["properties"]),
                {"start", "end", "limit"},
            )
            self.assertEqual(
                set(tools["list_activities"]["inputSchema"]["properties"]),
                {"start", "end", "type", "limit"},
            )
            self.assertEqual(
                set(tools["summarize"]["inputSchema"]["properties"]),
                {"start", "end"},
            )
            self.assertEqual(tools["stats"]["inputSchema"]["properties"], {})

            days = json_text(client.call_tool(3, "list_days", {}))
            self.assertEqual(days["count"], 7)
            self.assertEqual(days["start"], "2026-12-18")
            self.assertEqual(days["end"], "2026-12-25")
            self.assertEqual(days["days"][0]["date"], "2026-12-24")
            self.assertEqual(days["days"][0]["steps"], 9500)

            day = json_text(client.call_tool(4, "get_day", {"date": "2026-12-24"}))
            self.assertEqual(day["daily"]["sleep_score"], 91)
            self.assertEqual(day["daily"]["hrv_ms"], 59)
            self.assertEqual(len(day["activities"]), 4)
            self.assertEqual(day["activities"][0]["name"], "夜跑")

            activities = json_text(
                client.call_tool(
                    5,
                    "list_activities",
                    {"start": "2026-12-24", "end": "2026-12-28", "type": "RUNNING"},
                )
            )
            self.assertEqual(activities["count"], 2)
            self.assertEqual(
                [a["name"] for a in activities["activities"]], ["夜跑", "晨跑"]
            )

            summary = json_text(
                client.call_tool(
                    6, "summarize", {"start": "2026-12-18", "end": "2026-12-25"}
                )
            )
            self.assertEqual(summary["days"]["records"], 7)
            self.assertEqual(
                summary["days"]["sleep_minutes"], {"avg": 450.0, "median": 455.0, "n": 6}
            )
            self.assertEqual(summary["days"]["hrv_ms"], {"avg": 54.9, "median": 55.0, "n": 7})
            self.assertEqual(summary["activities"]["count"], 7)
            self.assertEqual(
                summary["activities"]["duration_min"], {"total": 187.5, "avg": 37.5, "n": 5}
            )
            self.assertEqual(
                summary["activities"]["distance_km"], {"total": 33.8, "avg": 5.63, "n": 6}
            )

            stats = json_text(client.call_tool(7, "stats", {}))
            self.assertEqual(stats["daily"]["count"], 10)
            self.assertEqual(stats["activities"]["count"], 9)
            self.assertEqual(len(stats["warnings"]), 9)
            self.assertEqual(stats["data_dir"], os.path.abspath(self.data_dir))

            # Tool errors -> isError: true, server stays alive.
            error_calls = [
                (8, "get_day", {"date": "bad-date"}),
                (9, "get_day", {}),
                (10, "list_days", {"limit": 0}),
                (11, "list_activities", {"start": "bad"}),
                (12, "summarize", {"start": "2026-12-25", "end": "2026-12-24"}),
                (13, "no_such_tool", {}),
            ]
            for request_id, tool, arguments in error_calls:
                with self.subTest(tool=tool, arguments=arguments):
                    result = client.call_tool(request_id, tool, arguments)
                    self.assertTrue(result.get("isError"), result)
                    self.assertIn("Error:", result["content"][0]["text"])

            ping = client.request(14, "ping")
            self.assertEqual(ping["result"], {})
            unknown_method = client.request(15, "does/not/exist")
            self.assertEqual(unknown_method["error"]["code"], -32601)

            client.send_raw("{not valid json")
            parse_error = client.recv()
            self.assertEqual(parse_error["error"]["code"], -32700)
            self.assertIsNone(parse_error["id"])

            invalid_params = client.request(
                16, "tools/call", {"name": "list_days", "arguments": ["not", "an", "object"]}
            )
            self.assertEqual(invalid_params["error"]["code"], -32602)
            still_alive = client.request(17, "ping")
            self.assertEqual(still_alive["result"], {})
        finally:
            returncode, stderr = client.close()

        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

    def test_mcp_env_vars_and_bad_startup(self):
        cwd = os.path.join(self.dir, "cwd")
        os.makedirs(cwd)
        client = McpProcess(
            ["serve"],
            cwd=cwd,
            env={"AGENT_GARMIN_DIR": self.data_dir, "AGENT_GARMIN_DATE": TODAY},
        )
        try:
            client.request(1, "initialize")
            client.notify("notifications/initialized")
            days = json_text(client.call_tool(2, "list_days", {}))
            self.assertEqual(days["count"], 7)
            self.assertEqual(days["start"], "2026-12-18")
            self.assertEqual(days["end"], "2026-12-25")
            stats = json_text(client.call_tool(3, "stats", {}))
            self.assertEqual(stats["data_dir"], os.path.abspath(self.data_dir))
            self.assertEqual(stats["today"], TODAY)
        finally:
            returncode, stderr = client.close()
        self.assertEqual(returncode, 0)
        self.assertEqual(stderr, "")

        for args in (
            ["--data-dir", os.path.join(self.dir, "missing-dir"), "serve"],
            ["--data-dir", self.data_dir, "--today", "bad-date", "serve"],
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
                    env={
                        **os.environ,
                        "PYTHONIOENCODING": "utf-8",
                        "AGENT_GARMIN_DIR": "",
                        "AGENT_GARMIN_DATE": "",
                    },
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
        self.data_dir = build_fixture_dir(self.dir)

    def _run(self, args, cwd=None, env_extra=None):
        env = os.environ.copy()
        for key in ("AGENT_GARMIN_DIR", "AGENT_GARMIN_DATE"):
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
        days = self._run(["--data-dir", self.data_dir, "--today", TODAY, "days"])
        self.assertEqual(days.returncode, 0, days.stderr)
        self.assertEqual(days.stderr, "")
        days_data = json.loads(days.stdout)
        self.assertEqual(days_data["count"], 7)
        self.assertEqual(days_data["start"], "2026-12-18")
        self.assertEqual(days_data["end"], "2026-12-25")
        self.assertEqual(days_data["days"][0]["date"], "2026-12-24")
        self.assertEqual(days_data["days"][0]["steps"], 9500)
        self.assertEqual(len(days_data["warnings"]), 9)

        days_limited = self._run(
            [
                "days", "--start", "2026-12-24", "--end", "2026-12-27",
                "--limit", "2", "--data-dir", self.data_dir, "--today", TODAY,
            ]
        )
        self.assertEqual(days_limited.returncode, 0, days_limited.stderr)
        limited_data = json.loads(days_limited.stdout)
        self.assertEqual([d["date"] for d in limited_data["days"]], ["2026-12-26", "2026-12-25"])
        self.assertEqual(limited_data["count"], 2)
        self.assertEqual(limited_data["total"], 3)
        self.assertTrue(limited_data["truncated"])

        day = self._run(["day", "2026-12-24", "--data-dir", self.data_dir])
        self.assertEqual(day.returncode, 0, day.stderr)
        day_data = json.loads(day.stdout)
        self.assertEqual(day_data["daily"]["sleep_score"], 91)
        self.assertEqual([a["name"] for a in day_data["activities"]], ["夜跑", "瑜伽", "力量训练", "晨跑"])
        day_empty = self._run(["day", "2026-12-28", "--data-dir", self.data_dir])
        self.assertEqual(day_empty.returncode, 0, day_empty.stderr)
        empty_data = json.loads(day_empty.stdout)
        self.assertIsNone(empty_data["daily"])
        self.assertEqual(empty_data["activities"], [])

        activities = self._run(
            ["--data-dir", self.data_dir, "--today", TODAY, "activities", "--type", "running"]
        )
        self.assertEqual(activities.returncode, 0, activities.stderr)
        act_data = json.loads(activities.stdout)
        self.assertEqual([a["name"] for a in act_data["activities"]], ["夜跑", "晨跑"])
        self.assertEqual(act_data["count"], 2)

        activities_limited = self._run(
            [
                "activities", "--start", "2026-12-24", "--end", "2026-12-28",
                "--type", "RUNNING", "--limit", "1",
                "--data-dir", self.data_dir,
            ]
        )
        self.assertEqual(activities_limited.returncode, 0, activities_limited.stderr)
        act_limited = json.loads(activities_limited.stdout)
        self.assertEqual(act_limited["count"], 1)
        self.assertEqual(act_limited["total"], 2)
        self.assertTrue(act_limited["truncated"])
        self.assertEqual(act_limited["activities"][0]["name"], "夜跑")

        activities_all = self._run(
            ["activities", "--data-dir", self.data_dir, "--today", TODAY]
        )
        self.assertEqual(json.loads(activities_all.stdout)["total"], 7)

        summary = self._run(
            ["summarize", "--data-dir", self.data_dir, "--today", TODAY]
        )
        self.assertEqual(summary.returncode, 0, summary.stderr)
        summary_data = json.loads(summary.stdout)
        self.assertEqual(summary_data["days"]["sleep_minutes"], {"avg": 450.0, "median": 455.0, "n": 6})
        self.assertEqual(summary_data["activities"]["count"], 7)
        self.assertEqual(summary_data["activities"]["duration_min"]["total"], 187.5)
        self.assertEqual(summary_data["activities"]["distance_km"]["total"], 33.8)

        summary_empty = self._run(
            ["summarize", "--start", "2020-01-01", "--end", "2020-01-08",
             "--data-dir", self.data_dir]
        )
        self.assertEqual(summary_empty.returncode, 0, summary_empty.stderr)
        empty_summary = json.loads(summary_empty.stdout)
        self.assertEqual(empty_summary["days"]["records"], 0)
        self.assertEqual(empty_summary["days"]["sleep_minutes"]["avg"], None)
        self.assertEqual(empty_summary["activities"]["count"], 0)

        stats = self._run(["stats", "--data-dir", self.data_dir, "--today", TODAY])
        self.assertEqual(stats.returncode, 0, stats.stderr)
        stats_data = json.loads(stats.stdout)
        self.assertEqual(stats_data["daily"]["count"], 10)
        self.assertEqual(stats_data["activities"]["count"], 9)
        self.assertEqual(stats_data["daily"]["start"], "2026-12-18")
        self.assertEqual(stats_data["daily"]["end"], "2026-12-29")
        self.assertEqual(len(stats_data["warnings"]), 9)

    def test_cli_env_default_dir_and_errors(self):
        # Env vars supply data dir and today.
        env = {"AGENT_GARMIN_DIR": self.data_dir, "AGENT_GARMIN_DATE": TODAY}
        days = self._run(["days"], env_extra=env)
        self.assertEqual(days.returncode, 0, days.stderr)
        days_data = json.loads(days.stdout)
        self.assertEqual(days_data["start"], "2026-12-18")
        self.assertEqual(days_data["end"], "2026-12-25")
        self.assertEqual(days_data["today"], TODAY)

        # --today after the subcommand overrides the env date.
        override = self._run(
            ["days", "--today", "2026-12-20"],
            env_extra={"AGENT_GARMIN_DIR": self.data_dir, "AGENT_GARMIN_DATE": "2026-12-24"},
        )
        self.assertEqual(override.returncode, 0, override.stderr)
        override_data = json.loads(override.stdout)
        self.assertEqual(override_data["today"], "2026-12-20")
        self.assertEqual(override_data["start"], "2026-12-14")
        self.assertEqual(override_data["end"], "2026-12-21")
        self.assertEqual(
            [d["date"] for d in override_data["days"]],
            ["2026-12-20", "2026-12-19", "2026-12-18"],
        )
        env_only = self._run(["days"], env_extra={"AGENT_GARMIN_DIR": self.data_dir, "AGENT_GARMIN_DATE": "2026-12-20"})
        self.assertEqual(json.loads(env_only.stdout)["today"], "2026-12-20")

        # Default data dir: cwd/.garmin/health-data (build a minimal copy).
        default_cwd = os.path.join(self.dir, "default-cwd")
        default_dir = os.path.join(default_cwd, ".garmin", "health-data")
        os.makedirs(default_dir)
        write_text(
            os.path.join(default_dir, "daily.csv"),
            "date,sleep_minutes,steps\n2026-12-24,420,8000\n",
        )
        default_stats = self._run(
            ["stats", "--today", TODAY], cwd=default_cwd
        )
        self.assertEqual(default_stats.returncode, 0, default_stats.stderr)
        default_data = json.loads(default_stats.stdout)
        self.assertEqual(default_data["daily"]["count"], 1)
        self.assertEqual(default_data["daily"]["files"], ["daily.csv"])
        self.assertEqual(
            default_data["data_dir"], os.path.abspath(default_dir)
        )

        # Errors: exit code 2, stderr only, no stdout.
        empty_cwd = os.path.join(self.dir, "empty-cwd")
        os.makedirs(empty_cwd)
        bad_invocations = [
            (["stats"], empty_cwd, None),
            (["--data-dir", os.path.join(self.dir, "missing-dir"), "days"], self.dir, None),
            (["--data-dir", self.data_dir, "--today", "bad-date", "days"], self.dir, None),
            (["days", "--data-dir", self.data_dir, "--today", "bad-date"], self.dir, None),
            (["day", "bad-date", "--data-dir", self.data_dir], self.dir, None),
            (["day", "--data-dir", self.data_dir], self.dir, None),
            (["days", "--data-dir", self.data_dir, "--limit", "0"], self.dir, None),
            (["days", "--data-dir", self.data_dir, "--start", "2026-12-25", "--end", "2026-12-24"], self.dir, None),
            (["days", "--data-dir", self.data_dir, "--start", "bad"], self.dir, None),
            (["activities", "--data-dir", self.data_dir, "--start", "bad"], self.dir, None),
            (["activities", "--data-dir", self.data_dir, "--limit", "1001"], self.dir, None),
            (["summarize", "--data-dir", self.data_dir, "--end", "bad"], self.dir, None),
            (["stats", "--data-dir", self.data_dir, "--bogus"], self.dir, None),
        ]
        for args, cwd, env_extra in bad_invocations:
            with self.subTest(args=args):
                completed = self._run(args, cwd=cwd, env_extra=env_extra)
                self.assertEqual(completed.returncode, 2)
                self.assertEqual(completed.stdout, "")
                self.assertIn("error", completed.stderr.lower())


if __name__ == "__main__":
    unittest.main()
