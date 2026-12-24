#!/usr/bin/env python3
"""Garmin Lite: read-only local health-data MCP plugin (Python stdlib only).

What it does
------------
* Reads local health data files from a data directory (``--data-dir`` /
  ``AGENT_GARMIN_DIR`` / ``./.garmin/health-data``). It never contacts Garmin,
  never uses network or API keys, and never stores credentials.
* Daily metrics come from ``daily*.csv`` / ``daily*.json`` files; activities
  come from ``activities*.csv`` / ``activities*.json`` files. JSON may be a
  pure array (classified by filename prefix) or an object with ``daily`` /
  ``activities`` arrays. CSV headers tolerate case, spaces and camelCase.
* Bad rows (missing/invalid dates) are skipped with a warning; invalid
  numeric cells become null with a warning; broken files are skipped with a
  warning. Nothing crashes the whole load because of one bad file/row.
* Multiple files are merged: daily rows are merged by date (non-null fields
  from later files override earlier ones), activities are concatenated.
* MCP tools: list_days, get_day, list_activities, summarize, stats.
* Date ranges are half-open ``[start, end)`` over calendar dates; the default
  window is the last 7 days including today: ``[today-6, today+1)``.
* CLI: serve / days / day <date> / activities / summarize / stats.

Inspired by Mason-Levyy/garmin-personal-mcp
(https://github.com/Mason-Levyy/garmin-personal-mcp) and its idea of handing
Garmin sleep/HRV/resting-HR/activity data to an AI via MCP. This is an
independent Python implementation for local files; no source code or README
text was copied.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__version__ = "0.1.0"
SERVER_NAME = "garmin-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_DATA_DIR_RELATIVE = os.path.join(".garmin", "health-data")

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_WARNINGS = 200
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_RANGE_DAYS = 7

DAILY_NUMERIC_FIELDS = (
    "sleep_minutes",
    "sleep_score",
    "hrv_ms",
    "resting_hr",
    "steps",
    "body_battery_max",
    "body_battery_min",
    "stress_avg",
    "resp_rate",
    "spo2",
    "weight_kg",
)
DAILY_FIELDS = ("date",) + DAILY_NUMERIC_FIELDS
ACTIVITY_NUMERIC_FIELDS = (
    "duration_min",
    "distance_km",
    "avg_hr",
    "max_hr",
    "calories",
)
ACTIVITY_FIELDS = ("date", "start_time", "type", "name") + ACTIVITY_NUMERIC_FIELDS


class GarminError(ValueError):
    """A user-facing validation or tool-execution error."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def round_half_up(value: float, digits: int) -> float:
    """Round a finite number half away from zero to ``digits`` decimals.

    Python's built-in ``round`` uses banker's rounding (10.25 -> 10.2 at one
    decimal), which does not match README's "四舍五入" wording. Decimal
    quantization on the number's shortest repr gives true half-up rounding
    (10.25 -> 10.3).
    """
    quantum = Decimal(1).scaleb(-digits)
    return float(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def normalize_key(key: Any) -> str:
    """Normalize a column/JSON key: camelCase -> snake_case, lower, alnum/underscore."""
    text = str(key if key is not None else "").strip()
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    special = {"sp_o2": "spo2"}
    return special.get(text, text)


def resolve_data_dir(data_dir: Any = None) -> str:
    if not _is_blank(data_dir):
        raw = str(data_dir)
    else:
        env = os.environ.get("AGENT_GARMIN_DIR", "")
        raw = env.strip() if env and env.strip() else DEFAULT_DATA_DIR_RELATIVE
    return os.path.abspath(os.path.expanduser(raw))


def resolve_today(today: Any = None) -> Optional[str]:
    raw: Any = today
    field = "today"
    if _is_blank(raw):
        env = os.environ.get("AGENT_GARMIN_DATE", "")
        if env and env.strip():
            raw = env.strip()
            field = "AGENT_GARMIN_DATE"
        else:
            return None
    if not isinstance(raw, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", raw.strip()):
        raise GarminError(f"{field} must be a date in YYYY-MM-DD format: {raw!r}")
    try:
        return date.fromisoformat(raw.strip()).isoformat()
    except ValueError as exc:
        raise GarminError(f"{field} is not a valid date: {raw!r}") from exc


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise GarminError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise GarminError(f"{field} must be an integer")
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    raise GarminError(f"{field} must be an integer")


def _int_in_range(value: Any, field: str, minimum: int, maximum: int) -> int:
    if value is None:
        raise GarminError(f"{field} is required")
    number = _as_int(value, field)
    if number < minimum or number > maximum:
        raise GarminError(f"{field} must be between {minimum} and {maximum}")
    return number


def parse_date_arg(value: Any, field: str) -> date:
    """Parse a date argument (YYYY-MM-DD or ISO datetime -> date)."""
    if not isinstance(value, str) or not value.strip():
        raise GarminError(f"{field} must be a date string (YYYY-MM-DD)")
    raw = value.strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise GarminError(f"{field} is not a valid date: {value!r}") from exc
    candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise GarminError(f"{field} is not a valid date: {value!r}") from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.date()


def resolve_range(
    start: Any, end: Any, today: date
) -> Tuple[str, str]:
    """Resolve half-open [start, end) date range with a default 7-day window.

    Neither given: [today-6, today+1) (7 days including today).
    Only start:   [start, start+7).
    Only end:     [end-7, end).
    Both:         [start, end).
    """
    start_blank = _is_blank(start)
    end_blank = _is_blank(end)
    if start_blank and end_blank:
        end_d = today + timedelta(days=1)
        start_d = end_d - timedelta(days=DEFAULT_RANGE_DAYS)
    elif start_blank:
        end_d = parse_date_arg(end, "end")
        start_d = end_d - timedelta(days=DEFAULT_RANGE_DAYS)
    elif end_blank:
        start_d = parse_date_arg(start, "start")
        end_d = start_d + timedelta(days=DEFAULT_RANGE_DAYS)
    else:
        start_d = parse_date_arg(start, "start")
        end_d = parse_date_arg(end, "end")
    if end_d <= start_d:
        raise GarminError("end must be after start (range is half-open [start, end))")
    return start_d.isoformat(), end_d.isoformat()


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def _parse_date_only(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _parse_start_time(value: Any) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (date_iso, start_time_iso, error) where error is None/missing/invalid."""
    if not isinstance(value, str):
        return None, None, "invalid"
    text = value.strip()
    if not text:
        return None, None, "missing"
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        try:
            d = date.fromisoformat(text).isoformat()
        except ValueError:
            return None, None, "invalid"
        return d, d, None
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        return None, None, "invalid"
    try:
        date_iso = dt.date().isoformat()
    except ValueError:
        return None, None, "invalid"
    if dt.microsecond:
        dt = dt.replace(microsecond=0)
    iso = dt.isoformat()
    if iso.endswith("+00:00"):
        iso = iso[:-6] + "Z"
    return date_iso, iso, None


class _LoadedData:
    def __init__(self) -> None:
        self.daily: Dict[str, Dict[str, Any]] = {}
        self.activities: List[Dict[str, Any]] = []
        self.files_daily: List[str] = []
        self.files_activities: List[str] = []
        self.warnings: List[str] = []
        self._warnings_truncated = False

    def warn(self, message: str) -> None:
        if len(self.warnings) >= MAX_WARNINGS:
            self._warnings_truncated = True
            return
        self.warnings.append(message)

    def final_warnings(self) -> List[str]:
        result = list(self.warnings)
        if self._warnings_truncated:
            result.append(f"… additional warnings truncated (max {MAX_WARNINGS})")
        return result


def _parse_number(value: Any, field: str, where: str, data: _LoadedData) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, bool):
        data.warn(f"{where}: invalid value for {field}: {value!r}; set to None")
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            data.warn(f"{where}: invalid value for {field}: {value!r}; set to None")
            return None
    else:
        data.warn(f"{where}: invalid value for {field}: {value!r}; set to None")
        return None
    if not math.isfinite(number):
        data.warn(f"{where}: invalid value for {field}: {value!r}; set to None")
        return None
    if number.is_integer():
        return int(number)
    return number


def _parse_label(value: Any, field: str, where: str, data: _LoadedData) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    data.warn(f"{where}: invalid value for {field}: {value!r}; set to None")
    return None


def _normalize_daily(
    raw: Mapping[str, Any], where: str, data: _LoadedData
) -> Optional[Dict[str, Any]]:
    date_raw = raw.get("date")
    if _is_blank(date_raw):
        data.warn(f"{where}: missing date; row skipped")
        return None
    date_iso = _parse_date_only(date_raw)
    if date_iso is None:
        data.warn(f"{where}: invalid date {date_raw!r}; row skipped")
        return None
    record: Dict[str, Any] = {"date": date_iso}
    for field in DAILY_NUMERIC_FIELDS:
        record[field] = _parse_number(raw.get(field), field, where, data)
    return record


def _normalize_activity(
    raw: Mapping[str, Any], where: str, data: _LoadedData
) -> Optional[Dict[str, Any]]:
    date_raw = raw.get("date")
    st_raw = raw.get("start_time")
    date_present = not _is_blank(date_raw)
    st_present = not _is_blank(st_raw)

    date_iso: Optional[str] = None
    if date_present:
        date_iso = _parse_date_only(date_raw)
    st_date: Optional[str] = None
    st_iso: Optional[str] = None
    st_invalid = False
    if st_present:
        st_date, st_iso, st_err = _parse_start_time(st_raw)
        st_invalid = st_err is not None

    final_date: Optional[str] = None
    if date_present and date_iso is not None:
        final_date = date_iso
        if st_present and st_invalid:
            data.warn(f"{where}: invalid start_time {st_raw!r}; set to None")
            st_iso = None
    elif date_present and date_iso is None:
        if st_date is not None:
            data.warn(f"{where}: invalid date {date_raw!r}; using date from start_time")
            final_date = st_date
        else:
            detail = f"invalid date {date_raw!r}"
            if st_present and st_invalid:
                detail += f" and invalid start_time {st_raw!r}"
            data.warn(f"{where}: {detail}; row skipped")
            return None
    else:  # no date column/value
        if st_date is not None:
            final_date = st_date
        else:
            if st_present and st_invalid:
                data.warn(f"{where}: invalid start_time {st_raw!r}; row skipped")
            else:
                data.warn(f"{where}: missing date/start_time; row skipped")
            return None

    record: Dict[str, Any] = {
        "date": final_date,
        "start_time": st_iso,
        "type": _parse_label(raw.get("type"), "type", where, data),
        "name": _parse_label(raw.get("name"), "name", where, data),
    }
    for field in ACTIVITY_NUMERIC_FIELDS:
        record[field] = _parse_number(raw.get(field), field, where, data)
    return record


def _merge_daily(data: _LoadedData, record: Mapping[str, Any]) -> None:
    existing = data.daily.get(record["date"])
    if existing is None:
        data.daily[record["date"]] = {
            field: record.get(field) for field in DAILY_FIELDS
        }
        return
    for field in DAILY_NUMERIC_FIELDS:
        value = record.get(field)
        if value is not None:
            existing[field] = value


def _read_data_text(name: str, path: str, data: _LoadedData) -> Optional[str]:
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        data.warn(f"{name}: cannot stat file: {exc}; skipped")
        return None
    if size > MAX_FILE_BYTES:
        data.warn(f"{name}: file too large (> {MAX_FILE_BYTES} bytes); skipped")
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        data.warn(f"{name}: cannot read file: {exc}; skipped")
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        data.warn(f"{name}: not valid UTF-8; file skipped")
        return None


class GarminApp:
    """Read-only queries over a local health-data directory."""

    def __init__(
        self,
        data_dir: Any = None,
        today: Any = None,
        today_fn: Optional[Any] = None,
    ):
        self.data_dir = resolve_data_dir(data_dir)
        if not os.path.isdir(self.data_dir):
            raise GarminError(f"data directory not found: {self.data_dir}")
        self._today_fixed = resolve_today(today)
        self.today_fn = today_fn

    def today(self) -> date:
        if self.today_fn is not None:
            value = self.today_fn()
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            return parse_date_arg(value, "today")
        if self._today_fixed:
            return date.fromisoformat(self._today_fixed)
        return date.today()

    def today_iso(self) -> str:
        return self.today().isoformat()

    # -- loading -----------------------------------------------------------

    def _load(self) -> _LoadedData:
        data = _LoadedData()
        try:
            names = sorted(os.listdir(self.data_dir))
        except OSError as exc:
            raise GarminError(f"cannot list data directory {self.data_dir}: {exc}") from exc
        candidates: List[str] = []
        for name in names:
            lower = name.lower()
            if not lower.endswith((".csv", ".json")):
                continue
            if not (lower.startswith("daily") or lower.startswith("activities")):
                continue
            path = os.path.join(self.data_dir, name)
            if os.path.isfile(path):
                candidates.append(name)
        for name in candidates:
            path = os.path.join(self.data_dir, name)
            lower = name.lower()
            if lower.endswith(".csv"):
                self._load_csv_file(name, path, data)
            else:
                self._load_json_file(name, path, data)
        if not candidates:
            data.warn(
                f"no daily*/activities* CSV/JSON data files found in {self.data_dir}"
            )
        return data

    def _load_csv_file(self, name: str, path: str, data: _LoadedData) -> None:
        text = _read_data_text(name, path, data)
        if text is None:
            return
        if not text.strip():
            data.warn(f"{name}: empty CSV file; skipped")
            return
        kind = "daily" if name.lower().startswith("daily") else "activities"
        reader = csv.reader(io.StringIO(text))
        try:
            header_row = next(reader)
        except StopIteration:
            data.warn(f"{name}: empty CSV file; skipped")
            return
        except csv.Error as exc:
            data.warn(f"{name}: CSV parse error: {exc}; file skipped")
            return
        headers = [normalize_key(cell) for cell in header_row]
        if kind == "daily" and "date" not in headers:
            data.warn(f"{name}: missing required column 'date'; file skipped")
            return
        if kind == "activities" and "date" not in headers and "start_time" not in headers:
            data.warn(f"{name}: missing required column 'date' or 'start_time'; file skipped")
            return
        target_files = data.files_daily if kind == "daily" else data.files_activities
        if name not in target_files:
            target_files.append(name)
        while True:
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                data.warn(
                    f"{name}: line {reader.line_num}: CSV parse error: {exc}; stopped reading file"
                )
                break
            line_no = reader.line_num
            if not any(str(cell).strip() for cell in row):
                continue
            raw: Dict[str, Any] = {}
            for index, key in enumerate(headers):
                if not key or key in raw:
                    continue
                raw[key] = row[index] if index < len(row) else None
            where = f"{name}: line {line_no}"
            if kind == "daily":
                record = _normalize_daily(raw, where, data)
                if record is not None:
                    _merge_daily(data, record)
            else:
                record = _normalize_activity(raw, where, data)
                if record is not None:
                    data.activities.append(record)

    def _load_json_rows(
        self, name: str, rows: List[Any], kind: str, data: _LoadedData
    ) -> None:
        target_files = data.files_daily if kind == "daily" else data.files_activities
        if name not in target_files:
            target_files.append(name)
        for index, item in enumerate(rows, 1):
            where = f"{name}[{index}]"
            if not isinstance(item, dict):
                data.warn(f"{where}: expected a JSON object; row skipped")
                continue
            raw: Dict[str, Any] = {}
            for key, value in item.items():
                normalized = normalize_key(key)
                if normalized and normalized not in raw:
                    raw[normalized] = value
            if kind == "daily":
                record = _normalize_daily(raw, where, data)
                if record is not None:
                    _merge_daily(data, record)
            else:
                record = _normalize_activity(raw, where, data)
                if record is not None:
                    data.activities.append(record)

    def _load_json_file(self, name: str, path: str, data: _LoadedData) -> None:
        text = _read_data_text(name, path, data)
        if text is None:
            return
        if not text.strip():
            data.warn(f"{name}: empty JSON file; skipped")
            return
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            data.warn(
                f"{name}: invalid JSON ({exc.msg} at line {exc.lineno}); file skipped"
            )
            return
        lower = name.lower()
        if isinstance(obj, list):
            kind = "daily" if lower.startswith("daily") else "activities"
            self._load_json_rows(name, obj, kind, data)
            return
        if isinstance(obj, dict):
            mapping: Dict[str, Any] = {}
            for key, value in obj.items():
                normalized = normalize_key(key)
                if normalized in ("daily", "activities") and normalized not in mapping:
                    mapping[normalized] = value
            if not mapping:
                data.warn(
                    f"{name}: JSON object has neither 'daily' nor 'activities'; file skipped"
                )
                return
            for kind in ("daily", "activities"):
                if kind not in mapping:
                    continue
                rows = mapping[kind]
                if not isinstance(rows, list):
                    data.warn(f"{name}: '{kind}' must be an array; skipped")
                    continue
                self._load_json_rows(name, rows, kind, data)
            return
        data.warn(
            f"{name}: JSON must be an array or an object with 'daily'/'activities'; file skipped"
        )

    # -- output helpers ----------------------------------------------------

    @staticmethod
    def _public_daily(record: Mapping[str, Any]) -> Dict[str, Any]:
        return {field: record.get(field) for field in DAILY_FIELDS}

    @staticmethod
    def _public_activity(record: Mapping[str, Any]) -> Dict[str, Any]:
        return {field: record.get(field) for field in ACTIVITY_FIELDS}

    def _sorted_activities_for_day(
        self, activities: Sequence[Mapping[str, Any]], day: str
    ) -> List[Dict[str, Any]]:
        # Python's sort is stable even with reverse=True: equal start_time
        # values (including None) keep their original reading order.
        selected = [
            activity for activity in activities if activity["date"] == day
        ]
        selected.sort(key=lambda activity: activity["start_time"] or "", reverse=True)
        return [self._public_activity(activity) for activity in selected]

    def _sorted_activities_in_range(
        self, activities: Sequence[Mapping[str, Any]], start: str, end: str
    ) -> List[Dict[str, Any]]:
        # Stable reverse sort: ties (same date and start_time/None) keep the
        # original reading order.
        selected = [
            activity
            for activity in activities
            if start <= activity["date"] < end
        ]
        selected.sort(
            key=lambda activity: (
                activity["date"],
                activity["start_time"] or "",
            ),
            reverse=True,
        )
        return [self._public_activity(activity) for activity in selected]

    # -- tools -------------------------------------------------------------

    def list_days(
        self, start: Any = None, end: Any = None, limit: Any = DEFAULT_LIMIT
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIMIT)
        data = self._load()
        start_iso, end_iso = resolve_range(start, end, self.today())
        records = [
            record
            for day, record in data.daily.items()
            if start_iso <= day < end_iso
        ]
        records.sort(key=lambda record: record["date"], reverse=True)
        total = len(records)
        returned = [self._public_daily(record) for record in records[:limit_value]]
        return {
            "days": returned,
            "count": len(returned),
            "total": total,
            "truncated": total > len(returned),
            "start": start_iso,
            "end": end_iso,
            "today": self.today_iso(),
            "warnings": data.final_warnings(),
        }

    def get_day(self, day: Any) -> Dict[str, Any]:
        if _is_blank(day):
            raise GarminError("date is required")
        day_iso = parse_date_arg(day, "date").isoformat()
        data = self._load()
        record = data.daily.get(day_iso)
        daily = self._public_daily(record) if record is not None else None
        return {
            "date": day_iso,
            "daily": daily,
            "activities": self._sorted_activities_for_day(data.activities, day_iso),
            "warnings": data.final_warnings(),
        }

    def list_activities(
        self,
        start: Any = None,
        end: Any = None,
        type_filter: Any = None,
        limit: Any = DEFAULT_LIMIT,
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIMIT)
        data = self._load()
        start_iso, end_iso = resolve_range(start, end, self.today())
        if _is_blank(type_filter):
            type_value: Optional[str] = None
        elif not isinstance(type_filter, str):
            raise GarminError("type must be a string")
        else:
            type_value = type_filter.strip() or None
        indexed = []
        for activity in data.activities:
            if not (start_iso <= activity["date"] < end_iso):
                continue
            if type_value is not None:
                if (activity["type"] or "").casefold() != type_value.casefold():
                    continue
            indexed.append(activity)
        # Stable reverse sort: equal (date, start_time) entries (including
        # start_time=null) keep their original reading order.
        indexed.sort(
            key=lambda activity: (
                activity["date"],
                activity["start_time"] or "",
            ),
            reverse=True,
        )
        total = len(indexed)
        returned = [self._public_activity(activity) for activity in indexed[:limit_value]]
        return {
            "activities": returned,
            "count": len(returned),
            "total": total,
            "truncated": total > len(returned),
            "start": start_iso,
            "end": end_iso,
            "type": type_value,
            "today": self.today_iso(),
            "warnings": data.final_warnings(),
        }

    def summarize(self, start: Any = None, end: Any = None) -> Dict[str, Any]:
        data = self._load()
        start_iso, end_iso = resolve_range(start, end, self.today())
        day_records = [
            record
            for day, record in data.daily.items()
            if start_iso <= day < end_iso
        ]
        activities = [
            activity
            for activity in data.activities
            if start_iso <= activity["date"] < end_iso
        ]

        def metric_summary(field: str) -> Dict[str, Any]:
            values = [
                record[field]
                for record in day_records
                if record.get(field) is not None
            ]
            if not values:
                return {"avg": None, "median": None, "n": 0}
            ordered = sorted(values)
            count = len(ordered)
            if count % 2 == 1:
                median = float(ordered[count // 2])
            else:
                median = (ordered[count // 2 - 1] + ordered[count // 2]) / 2
            return {
                "avg": round_half_up(sum(ordered) / count, 1),
                "median": round_half_up(float(median), 1),
                "n": count,
            }

        def activity_summary(field: str, digits: int) -> Dict[str, Any]:
            values = [
                activity[field]
                for activity in activities
                if activity.get(field) is not None
            ]
            if not values:
                return {"total": 0.0, "avg": None, "n": 0}
            return {
                "total": round_half_up(float(sum(values)), digits),
                "avg": round_half_up(sum(values) / len(values), digits),
                "n": len(values),
            }

        by_type: Dict[str, int] = {}
        for activity in activities:
            key = (activity["type"] or "unknown").casefold()
            by_type[key] = by_type.get(key, 0) + 1
        ordered_types = {key: by_type[key] for key in sorted(by_type)}

        return {
            "start": start_iso,
            "end": end_iso,
            "today": self.today_iso(),
            "days": {
                "records": len(day_records),
                "sleep_minutes": metric_summary("sleep_minutes"),
                "hrv_ms": metric_summary("hrv_ms"),
                "resting_hr": metric_summary("resting_hr"),
                "steps": metric_summary("steps"),
            },
            "activities": {
                "count": len(activities),
                "by_type": ordered_types,
                "duration_min": activity_summary("duration_min", 1),
                "distance_km": activity_summary("distance_km", 2),
                "calories": activity_summary("calories", 1),
            },
            "warnings": data.final_warnings(),
        }

    def stats(self) -> Dict[str, Any]:
        data = self._load()
        daily_dates = sorted(data.daily)
        activity_dates = sorted({activity["date"] for activity in data.activities})
        return {
            "data_dir": self.data_dir,
            "today": self.today_iso(),
            "daily": {
                "count": len(data.daily),
                "start": daily_dates[0] if daily_dates else None,
                "end": daily_dates[-1] if daily_dates else None,
                "files": list(data.files_daily),
            },
            "activities": {
                "count": len(data.activities),
                "start": activity_dates[0] if activity_dates else None,
                "end": activity_dates[-1] if activity_dates else None,
                "files": list(data.files_activities),
            },
            "warnings": data.final_warnings(),
        }


# ---------------------------------------------------------------------------
# MCP tools & stdio server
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


_RANGE_NOTE = (
    "Date range is half-open [start, end) over calendar dates "
    "(YYYY-MM-DD; ISO datetimes are converted to UTC dates). "
    "Default is the last 7 days including today: [today-6, today+1). "
    "Only start given -> [start, start+7); only end -> [end-7, end)."
)

TOOLS: List[Dict[str, Any]] = [
    _tool(
        "list_days",
        "List days",
        "List daily health summaries (sleep, HRV, resting HR, steps, Body "
        "Battery, stress, respiration, SpO2, weight) sorted newest first. "
        + _RANGE_NOTE,
        {
            "start": {"type": "string", "description": "Range start date (inclusive), YYYY-MM-DD."},
            "end": {"type": "string", "description": "Range end date (exclusive), YYYY-MM-DD."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT,
                "description": "Maximum days to return (default 100).",
            },
        },
    ),
    _tool(
        "get_day",
        "Get day",
        "Return all daily metrics for one date plus that day's activities. "
        "Returns daily=null and activities=[] when there is no record for the date.",
        {
            "date": {"type": "string", "description": "Date in YYYY-MM-DD format."},
        },
        required=("date",),
    ),
    _tool(
        "list_activities",
        "List activities",
        "List activities (multiple per day allowed) sorted newest first. "
        "Optional case-insensitive exact type filter. " + _RANGE_NOTE,
        {
            "start": {"type": "string", "description": "Range start date (inclusive), YYYY-MM-DD."},
            "end": {"type": "string", "description": "Range end date (exclusive), YYYY-MM-DD."},
            "type": {"type": "string", "description": "Optional activity type filter (case-insensitive exact match)."},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT,
                "description": "Maximum activities to return (default 100).",
            },
        },
    ),
    _tool(
        "summarize",
        "Summarize",
        "Aggregate a date range: average and median sleep minutes, HRV, "
        "resting heart rate, average/median steps, and activity count with "
        "total/avg duration, distance and calories. Each metric reports its "
        "sample count n; avg/median are null when no data. " + _RANGE_NOTE,
        {
            "start": {"type": "string", "description": "Range start date (inclusive), YYYY-MM-DD."},
            "end": {"type": "string", "description": "Range end date (exclusive), YYYY-MM-DD."},
        },
    ),
    _tool(
        "stats",
        "Stats",
        "Return the data directory, daily/activity counts, date ranges, files "
        "loaded and any parse warnings (bad rows/files are skipped).",
        {},
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def execute_tool(app: GarminApp, name: Any, arguments: Any) -> str:
    if not isinstance(name, str) or not name:
        raise GarminError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise GarminError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise GarminError("arguments must be an object")
    args = arguments
    if name == "list_days":
        limit = args.get("limit")
        return _dumps(
            app.list_days(
                start=args.get("start"),
                end=args.get("end"),
                limit=DEFAULT_LIMIT if limit is None else limit,
            )
        )
    if name == "get_day":
        if "date" not in args:
            raise GarminError("missing required argument: date")
        return _dumps(app.get_day(args.get("date")))
    if name == "list_activities":
        limit = args.get("limit")
        return _dumps(
            app.list_activities(
                start=args.get("start"),
                end=args.get("end"),
                type_filter=args.get("type"),
                limit=DEFAULT_LIMIT if limit is None else limit,
            )
        )
    if name == "summarize":
        return _dumps(
            app.summarize(start=args.get("start"), end=args.get("end"))
        )
    if name == "stats":
        return _dumps(app.stats())
    raise GarminError(f"unknown tool: {name}")  # pragma: no cover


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
    def __init__(self, app: GarminApp, stdin: Any = None, stdout: Any = None):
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
                    "Read-only local health data (no network, no Garmin API, no "
                    "credentials). Tools: list_days, get_day, list_activities, "
                    "summarize, stats. Ranges are half-open [start, end) and "
                    "default to the last 7 days including today. Data quality "
                    "warnings are in stats().warnings."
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


def serve_forever(app: GarminApp) -> int:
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
        prog="garmin_lite.py",
        description=(
            "Garmin Lite: read-only local health-data queries (CSV/JSON) with "
            "an MCP stdio server. Data dir default: $AGENT_GARMIN_DIR or "
            "./.garmin/health-data"
        ),
    )
    parser.add_argument(
        "--data-dir",
        dest="data_dir",
        metavar="DIR",
        default=None,
        help="Health data directory (default: $AGENT_GARMIN_DIR or .garmin/health-data)",
    )
    parser.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        default=None,
        help="Inject today's date for default ranges (default: $AGENT_GARMIN_DATE or system date)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    subparsers.required = True

    def add_common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--data-dir", dest="data_dir_sub", metavar="DIR", default=None,
            help="Health data directory (overrides global --data-dir)",
        )
        subparser.add_argument(
            "--today", dest="today_sub", metavar="YYYY-MM-DD", default=None,
            help="Inject today's date (overrides global --today)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_common(p_serve)

    p_days = subparsers.add_parser("days", help="List daily summaries (JSON)")
    add_common(p_days)
    p_days.add_argument("--start", default=None, help="Range start date (inclusive), YYYY-MM-DD")
    p_days.add_argument("--end", default=None, help="Range end date (exclusive), YYYY-MM-DD")
    p_days.add_argument("--limit", type=int, default=DEFAULT_LIMIT)

    p_day = subparsers.add_parser("day", help="Show one day's metrics and activities (JSON)")
    add_common(p_day)
    p_day.add_argument("date", help="Date in YYYY-MM-DD format")

    p_activities = subparsers.add_parser("activities", help="List activities (JSON)")
    add_common(p_activities)
    p_activities.add_argument("--start", default=None, help="Range start date (inclusive), YYYY-MM-DD")
    p_activities.add_argument("--end", default=None, help="Range end date (exclusive), YYYY-MM-DD")
    p_activities.add_argument("--type", dest="activity_type", default=None, help="Activity type filter")
    p_activities.add_argument("--limit", type=int, default=DEFAULT_LIMIT)

    p_summarize = subparsers.add_parser("summarize", help="Aggregate a date range (JSON)")
    add_common(p_summarize)
    p_summarize.add_argument("--start", default=None, help="Range start date (inclusive), YYYY-MM-DD")
    p_summarize.add_argument("--end", default=None, help="Range end date (exclusive), YYYY-MM-DD")

    p_stats = subparsers.add_parser("stats", help="Data directory, counts, ranges, warnings (JSON)")
    add_common(p_stats)

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    data_dir = getattr(args, "data_dir_sub", None) or args.data_dir
    today_arg = getattr(args, "today_sub", None) or args.today
    try:
        app = GarminApp(data_dir=data_dir, today=today_arg)
        if args.command == "serve":
            return serve_forever(app)
        if args.command == "days":
            _emit_json(
                app.list_days(start=args.start, end=args.end, limit=args.limit)
            )
        elif args.command == "day":
            _emit_json(app.get_day(args.date))
        elif args.command == "activities":
            _emit_json(
                app.list_activities(
                    start=args.start,
                    end=args.end,
                    type_filter=args.activity_type,
                    limit=args.limit,
                )
            )
        elif args.command == "summarize":
            _emit_json(app.summarize(start=args.start, end=args.end))
        elif args.command == "stats":
            _emit_json(app.stats())
        else:  # pragma: no cover - argparse enforces a valid command
            parser.error(f"unknown command: {args.command}")
            return 2
    except (GarminError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
