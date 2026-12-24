#!/usr/bin/env python3
"""CalDAV Lite: read-only calendar & task MCP plugin (Python stdlib only).

What it does
------------
* Reads calendars from a JSON config (``--config`` / ``AGENT_CALDAV_CONFIG``
  / ``./.caldav/config.json``). Two calendar types are supported:
    - CalDAV collections: {"name", "url", "username", "password" | "password_env"}
    - local ICS files:    {"name", "ics": "/path/file.ics"}
* Fetches CalDAV calendars with HTTP ``REPORT`` ``calendar-query`` requests
  (VEVENT with a time-range, VTODO without one), HTTP Basic auth, a timeout
  and a response size cap. A failing calendar never blocks the others: its
  error is reported in the ``errors`` list of the result.
* Parses iCalendar (RFC 5545) text locally: unfolded lines, escaped text,
  all-day DATE values, UTC ``Z`` times, floating times, TZID (via zoneinfo
  when available), simple RRULE expansion (FREQ=DAILY/WEEKLY/MONTHLY with
  INTERVAL, COUNT, UNTIL, BYDAY, WKST), VEVENT and VTODO.
* Strictly read-only: only REPORT requests are sent; nothing is created,
  modified or deleted. Passwords and Authorization headers are never printed.
* MCP stdio (newline-delimited JSON-RPC 2.0): initialize,
  notifications/initialized, tools/list, tools/call, ping.
* CLI: serve / calendars / events / tasks.

Inspired by langmail/caldav-mcp (https://github.com/langmail/caldav-mcp) and
its "CalDAV calendars/tasks + MCP" idea. This is an independent Python
implementation; no TypeScript source code or README text was copied.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__version__ = "0.1.0"
SERVER_NAME = "caldav-lite"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_CONFIG_RELATIVE = os.path.join(".caldav", "config.json")
USER_AGENT = "CalDAVLite/0.1.0 (read-only CalDAV/ICS MCP; Python urllib)"

DEFAULT_TIMEOUT = 15.0
MAX_TIMEOUT = 120.0
MAX_CONFIG_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_ICS_FILE_BYTES = 10 * 1024 * 1024
MAX_RRULE_STEPS = 20000

SUMMARY_MAX_CHARS = 300
DESCRIPTION_MAX_CHARS = 300
LOCATION_MAX_CHARS = 200

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
DEFAULT_RANGE_DAYS = 7

DAV_NS = "DAV:"
CALDAV_NS = "urn:ietf:params:xml:ns:caldav"

WEEKDAY_INDEX = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
WEEKDAY_LABELS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
# A small, documented mapping for common Windows timezone names. IANA TZIDs
# are resolved through zoneinfo; unknown TZIDs fall back to floating/UTC.
WINDOWS_TZ_MAP = {
    "UTC": "UTC",
    "GMT": "UTC",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "Central Standard Time": "America/Chicago",
    "Eastern Standard Time": "America/New_York",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "India Standard Time": "Asia/Kolkata",
    "AUS Eastern Standard Time": "Australia/Sydney",
}


class CalendarError(ValueError):
    """A user-facing validation, configuration or fetch/parse error."""


# ---------------------------------------------------------------------------
# Date / time helpers
# ---------------------------------------------------------------------------


def fmt_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_basic(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y%m%dT%H%M%SZ")


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def parse_bound(value: Any, field: str) -> datetime:
    """Parse a date (00:00 UTC) or ISO-8601 datetime into aware UTC."""
    if not isinstance(value, str) or not value.strip():
        raise CalendarError(f"{field} must be a date or ISO-8601 datetime string")
    raw = value.strip()
    candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        try:
            d = date.fromisoformat(raw)
        except ValueError as exc:
            raise CalendarError(
                f"{field} is not a valid date or ISO-8601 datetime: {value!r}"
            ) from exc
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def resolve_today(today: Any = None) -> Optional[str]:
    """Explicit/env today as YYYY-MM-DD, or None for the system date."""
    raw: Any = today
    field = "today"
    if _is_blank(raw):
        env = os.environ.get("AGENT_CALDAV_DATE", "")
        if env and env.strip():
            raw = env.strip()
            field = "AGENT_CALDAV_DATE"
        else:
            return None
    if not isinstance(raw, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", raw.strip()):
        raise CalendarError(f"{field} must be a date in YYYY-MM-DD format: {raw!r}")
    try:
        return date.fromisoformat(raw.strip()).isoformat()
    except ValueError as exc:
        raise CalendarError(f"{field} is not a valid date: {raw!r}") from exc


def resolve_timeout(timeout: Any = None) -> float:
    raw: Any = timeout
    if raw is None:
        raw = os.environ.get("AGENT_CALDAV_TIMEOUT", str(DEFAULT_TIMEOUT))
    if isinstance(raw, bool):
        raise CalendarError("timeout must be a number")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise CalendarError("timeout must be a number") from exc
    if not (0 < value <= MAX_TIMEOUT):
        raise CalendarError(f"timeout must be between 0 and {MAX_TIMEOUT:g} seconds")
    return value


def resolve_config_path(config: Any = None) -> str:
    if not _is_blank(config):
        return os.path.expanduser(str(config))
    env = os.environ.get("AGENT_CALDAV_CONFIG", "")
    if env and env.strip():
        return os.path.expanduser(env.strip())
    return os.path.expanduser(DEFAULT_CONFIG_RELATIVE)


def resolve_tzid(tzid: Any) -> Optional[Any]:
    if not tzid:
        return None
    name = str(tzid).strip().strip('"')
    if not name:
        return None
    name = WINDOWS_TZ_MAP.get(name, name)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError, OSError):
        return None


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise CalendarError(f"{field} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise CalendarError(f"{field} must be an integer")
    if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
        return int(value.strip())
    raise CalendarError(f"{field} must be an integer")


def _int_in_range(value: Any, field: str, minimum: int, maximum: int) -> int:
    if value is None:
        raise CalendarError(f"{field} is required")
    number = _as_int(value, field)
    if number < minimum or number > maximum:
        raise CalendarError(f"{field} must be between {minimum} and {maximum}")
    return number


# ---------------------------------------------------------------------------
# ICS time / duration values
# ---------------------------------------------------------------------------


class ICSTime:
    """An iCalendar DATE or DATE-TIME value.

    ``value`` is a ``date`` when ``all_day`` is True, otherwise a naive
    ``datetime`` interpreted in ``tz`` (None means floating, treated as UTC).
    """

    __slots__ = ("all_day", "value", "tz")

    def __init__(self, all_day: bool, value: Any, tz: Optional[Any] = None):
        self.all_day = all_day
        self.value = value
        self.tz = tz

    def utc(self) -> datetime:
        if self.all_day:
            d = self.value
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        tzinfo = self.tz if self.tz is not None else timezone.utc
        return self.value.replace(tzinfo=tzinfo).astimezone(timezone.utc)

    def iso(self) -> str:
        if self.all_day:
            return self.value.isoformat()
        return fmt_utc(self.utc())


def _parse_basic_datetime(value: str) -> Tuple[Optional[datetime], bool]:
    """Return (naive datetime, is_utc) for a YYYYMMDDTHHMMSS[Z] value."""
    match = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$", value)
    if not match:
        raise CalendarError(f"unsupported ICS date-time value: {value!r}")
    try:
        naive = datetime(
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            int(match.group(4)),
            int(match.group(5)),
            int(match.group(6)),
        )
    except ValueError as exc:
        raise CalendarError(f"invalid ICS date-time value: {value!r}") from exc
    return naive, match.group(7) == "Z"


def parse_ics_time(params: Mapping[str, str], value: str) -> ICSTime:
    raw = (value or "").strip()
    value_type = (params.get("VALUE") or "").strip().upper()
    if value_type == "DATE" or (len(raw) == 8 and raw.isdigit()):
        if len(raw) < 8 or not raw[:8].isdigit():
            raise CalendarError(f"unsupported ICS date value: {value!r}")
        try:
            d = date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        except ValueError as exc:
            raise CalendarError(f"invalid ICS date value: {value!r}") from exc
        return ICSTime(True, d)
    naive, is_utc = _parse_basic_datetime(raw)
    if is_utc:
        return ICSTime(False, naive, timezone.utc)
    tzid = params.get("TZID")
    if tzid:
        zone = resolve_tzid(tzid)
        if zone is not None:
            return ICSTime(False, naive, zone)
    return ICSTime(False, naive, None)


DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)$",
    re.IGNORECASE,
)


def parse_duration(value: str) -> Optional[timedelta]:
    text = (value or "").strip()
    if not text:
        return None
    match = DURATION_RE.match(text)
    if not match:
        return None
    sign, weeks, days, hours, minutes, seconds = match.groups()
    if not any((weeks, days, hours, minutes, seconds)):
        return None
    total = timedelta(
        weeks=int(weeks or 0),
        days=int(days or 0),
        hours=int(hours or 0),
        minutes=int(minutes or 0),
        seconds=int(seconds or 0),
    )
    return -total if sign == "-" else total


# ---------------------------------------------------------------------------
# ICS parsing (RFC 5545 subset)
# ---------------------------------------------------------------------------


def _split_outside_quotes(text: str, sep: str) -> List[str]:
    parts: List[str] = []
    current: List[str] = []
    in_quotes = False
    for char in text:
        if char == '"':
            in_quotes = not in_quotes
            current.append(char)
        elif char == sep and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _find_colon_outside_quotes(text: str) -> int:
    in_quotes = False
    for index, char in enumerate(text):
        if char == '"':
            in_quotes = not in_quotes
        elif char == ":" and not in_quotes:
            return index
    return -1


def unfold_ics(text: str) -> List[str]:
    """Unfold RFC 5545 folded lines and split into logical lines."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded = re.sub(r"\n[ \t]", "", normalized)
    return [line for line in unfolded.split("\n") if line.strip()]


def parse_content_line(line: str) -> Tuple[str, Dict[str, str], str]:
    colon = _find_colon_outside_quotes(line)
    if colon < 0:
        return "", {}, line
    left = line[:colon]
    value = line[colon + 1 :]
    segments = _split_outside_quotes(left, ";")
    name = segments[0].strip().upper()
    params: Dict[str, str] = {}
    for segment in segments[1:]:
        if "=" not in segment:
            continue
        key, raw_value = segment.split("=", 1)
        params[key.strip().upper()] = raw_value.strip().strip('"')
    return name, params, value


def _parse_components(text: str) -> List[Dict[str, Any]]:
    root: Dict[str, Any] = {"type": "ROOT", "props": {}, "children": []}
    stack: List[Dict[str, Any]] = [root]
    for line in unfold_ics(text):
        name, params, value = parse_content_line(line)
        if not name:
            continue
        if name == "BEGIN":
            comp = {"type": value.strip().upper(), "props": {}, "children": []}
            stack[-1]["children"].append(comp)
            stack.append(comp)
        elif name == "END":
            end_type = value.strip().upper()
            if len(stack) > 1 and stack[-1]["type"] == end_type:
                stack.pop()
        else:
            if len(stack) > 1:
                stack[-1]["props"].setdefault(name, []).append((params, value))
    return root["children"]


def _walk_components(
    components: Sequence[Dict[str, Any]], wanted: Iterable[str]
) -> List[Dict[str, Any]]:
    wanted_set = set(wanted)
    found: List[Dict[str, Any]] = []

    def walk(nodes: Sequence[Dict[str, Any]]) -> None:
        for node in nodes:
            if node["type"] in wanted_set:
                found.append(node)
            walk(node["children"])

    walk(components)
    return found


def _prop(comp: Mapping[str, Any], name: str) -> Optional[Tuple[Dict[str, str], str]]:
    values = comp["props"].get(name.upper())
    return values[0] if values else None


def _prop_value(comp: Mapping[str, Any], name: str, default: str = "") -> str:
    prop = _prop(comp, name)
    return prop[1] if prop is not None else default


def unescape_ics_text(value: str) -> str:
    out: List[str] = []
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if char == "\\" and index + 1 < length:
            nxt = value[index + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in (",", ";", "\\", ":"):
                out.append(nxt)
            else:
                out.append(nxt)
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def clean_text(raw: Any, limit: int) -> str:
    text = unescape_ics_text(str(raw) if raw is not None else "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _overlaps(
    event_start: datetime, event_end: datetime, range_start: datetime, range_end: datetime
) -> bool:
    if event_start == event_end:
        return range_start <= event_start < range_end
    return event_start < range_end and event_end > range_start


# -- RRULE ------------------------------------------------------------------


def parse_rrule(value: str) -> Optional[Dict[str, Any]]:
    """Parse a simple RRULE; return None when unsupported/complex.

    Supported: FREQ=DAILY|WEEKLY|MONTHLY, INTERVAL, COUNT, UNTIL, BYDAY, WKST.
    Any other key or FREQ returns None (caller keeps only the DTSTART
    occurrence).
    """
    text = (value or "").strip()
    if not text:
        return None
    parts: Dict[str, str] = {}
    for piece in text.split(";"):
        if not piece.strip():
            continue
        if "=" not in piece:
            return None
        key, raw = piece.split("=", 1)
        key = key.strip().upper()
        if not key or key in parts:
            return None
        parts[key] = raw.strip()
    if "FREQ" not in parts:
        return None
    freq = parts["FREQ"].upper()
    if freq not in ("DAILY", "WEEKLY", "MONTHLY"):
        return None
    allowed = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST"}
    if any(key not in allowed for key in parts):
        return None
    try:
        interval = int(parts.get("INTERVAL", "1"))
    except ValueError:
        return None
    if interval < 1:
        return None
    count: Optional[int] = None
    if "COUNT" in parts:
        try:
            count = int(parts["COUNT"])
        except ValueError:
            return None
        if count < 1:
            return None
    until: Optional[ICSTime] = None
    if "UNTIL" in parts:
        try:
            until = parse_ics_time({}, parts["UNTIL"])
        except CalendarError:
            return None
    byday: Optional[List[Tuple[Optional[int], int]]] = None
    if "BYDAY" in parts:
        parsed_byday: List[Tuple[Optional[int], int]] = []
        for token in parts["BYDAY"].split(","):
            match = re.match(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$", token.strip().upper())
            if not match:
                return None
            nth: Optional[int] = int(match.group(1)) if match.group(1) else None
            if freq in ("DAILY", "WEEKLY") and nth is not None:
                return None
            if nth == 0:
                return None
            weekday = WEEKDAY_INDEX[match.group(2)]
            entry = (nth, weekday)
            if entry not in parsed_byday:
                parsed_byday.append(entry)
        if not parsed_byday:
            return None
        byday = parsed_byday
    wkst = WEEKDAY_INDEX.get(parts.get("WKST", "MO").upper())
    if wkst is None:
        return None
    return {
        "freq": freq,
        "interval": interval,
        "count": count,
        "until": until,
        "byday": byday,
        "wkst": wkst,
    }


def _iter_rule_occurrences(
    start: ICSTime,
    rule: Mapping[str, Any],
    range_end: datetime,
) -> Iterable[ICSTime]:
    """Yield occurrence starts in chronological order, stopping at range_end."""
    freq = rule["freq"]
    interval = int(rule["interval"])
    count = rule["count"]
    until: Optional[ICSTime] = rule["until"]
    byday: Optional[List[Tuple[Optional[int], int]]] = rule["byday"]
    wkst = int(rule["wkst"])
    all_day = start.all_day

    if until is not None:
        if all_day:
            until_limit: Any = until.value if until.all_day else until.utc().date()
        else:
            if until.all_day:
                d = until.value
                until_limit = datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=timezone.utc)
            else:
                until_limit = until.utc()
    else:
        until_limit = None

    def beyond_until(occ: ICSTime) -> bool:
        if until is None:
            return False
        if all_day:
            occ_date = occ.value if occ.all_day else occ.utc().date()
            return occ_date > until_limit
        return occ.utc() > until_limit

    base_date: date = start.value if all_day else start.value.date()
    start_time: Optional[time] = None if all_day else start.value.time()

    def make_occ(d: date) -> ICSTime:
        if all_day:
            return ICSTime(True, d)
        return ICSTime(False, datetime.combine(d, start_time), start.tz)

    emitted = 0
    steps = 0

    if freq == "DAILY":
        allowed_weekdays = {wd for _, wd in byday} if byday else None
        current = base_date
        while steps < MAX_RRULE_STEPS:
            steps += 1
            occ = make_occ(current)
            if occ.utc() >= range_end:
                break
            if beyond_until(occ):
                break
            if allowed_weekdays is None or current.weekday() in allowed_weekdays:
                emitted += 1
                yield occ
                if count is not None and emitted >= count:
                    break
            current = current + timedelta(days=interval)
        return

    if freq == "WEEKLY":
        week_start = base_date - timedelta(days=(base_date.weekday() - wkst) % 7)
        if byday:
            day_offsets = sorted({(wd - wkst) % 7 for _, wd in byday})
        else:
            day_offsets = [(base_date.weekday() - wkst) % 7]
        week_number = 0
        while steps < MAX_RRULE_STEPS:
            steps += 1
            if make_occ(week_start).utc() >= range_end:
                break
            base = week_start + timedelta(weeks=week_number * interval)
            week_number += 1
            for offset in day_offsets:
                d = base + timedelta(days=offset)
                if d < base_date:
                    continue
                occ = make_occ(d)
                if occ.utc() >= range_end:
                    return
                if beyond_until(occ):
                    return
                emitted += 1
                yield occ
                if count is not None and emitted >= count:
                    return
        return

    # MONTHLY
    start_month_index = base_date.year * 12 + (base_date.month - 1)
    month_number = 0
    while steps < MAX_RRULE_STEPS:
        steps += 1
        total_month = start_month_index + month_number * interval
        month_number += 1
        year, month0 = divmod(total_month, 12)
        month = month0 + 1
        first_day = date(year, month, 1)
        if make_occ(first_day).utc() >= range_end:
            break
        next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
        days_in_month = (next_month - first_day).days
        candidate_dates: List[date] = []
        if byday:
            selected = set()
            for nth, weekday in byday:
                matching = [
                    day
                    for day in range(1, days_in_month + 1)
                    if date(year, month, day).weekday() == weekday
                ]
                if nth is None:
                    selected.update(matching)
                elif nth > 0:
                    if nth <= len(matching):
                        selected.add(matching[nth - 1])
                else:
                    position = len(matching) + nth
                    if 0 <= position < len(matching):
                        selected.add(matching[position])
            candidate_dates = [date(year, month, day) for day in sorted(selected)]
        else:
            if base_date.day <= days_in_month:
                candidate_dates = [date(year, month, base_date.day)]
        for d in candidate_dates:
            if d < base_date:
                continue
            occ = make_occ(d)
            if occ.utc() >= range_end:
                return
            if beyond_until(occ):
                return
            emitted += 1
            yield occ
            if count is not None and emitted >= count:
                return


def _event_occurrences(
    start: ICSTime,
    duration: timedelta,
    duration_days: int,
    rrule_value: str,
    range_end: datetime,
) -> Iterable[ICSTime]:
    rule = parse_rrule(rrule_value) if rrule_value else None
    if rule is None:
        yield start
        return
    yield from _iter_rule_occurrences(start, rule, range_end)


def _extract_events(
    text: str, calendar_name: str, range_start: datetime, range_end: datetime
) -> List[Dict[str, Any]]:
    components = _parse_components(text)
    events: List[Dict[str, Any]] = []
    for comp in _walk_components(components, ("VEVENT",)):
        # Modified recurrence instances (RECURRENCE-ID) are not merged with
        # their master; skip them to avoid duplicate/misleading output.
        if _prop(comp, "RECURRENCE-ID") is not None:
            continue
        dtstart_prop = _prop(comp, "DTSTART")
        if dtstart_prop is None:
            continue
        try:
            start_t = parse_ics_time(*dtstart_prop)
        except CalendarError:
            continue
        all_day = start_t.all_day
        duration = timedelta(0)
        duration_days = 1
        if all_day:
            start_date = start_t.value
            end_date: Optional[date] = None
            dtend_prop = _prop(comp, "DTEND")
            if dtend_prop is not None:
                try:
                    end_t = parse_ics_time(*dtend_prop)
                    end_date = end_t.value if end_t.all_day else end_t.utc().date()
                except CalendarError:
                    end_date = None
            if end_date is None:
                duration_prop = _prop(comp, "DURATION")
                delta = parse_duration(duration_prop[1]) if duration_prop else None
                if delta is not None and delta.total_seconds() > 0:
                    duration_days = max(1, int(delta.total_seconds() // 86400))
                else:
                    duration_days = 1
            else:
                duration_days = (end_date - start_date).days
                if duration_days <= 0:
                    duration_days = 1
        else:
            dtend_prop = _prop(comp, "DTEND")
            duration_prop = _prop(comp, "DURATION")
            if dtend_prop is not None:
                try:
                    end_t = parse_ics_time(*dtend_prop)
                    # Compute the duration between absolute instants: DTSTART
                    # and DTEND may use different representations (TZID, UTC
                    # Z, floating, DATE), so normalize both to UTC first.
                    duration = end_t.utc() - start_t.utc()
                except CalendarError:
                    duration = timedelta(0)
            elif duration_prop is not None:
                parsed_duration = parse_duration(duration_prop[1])
                if parsed_duration is not None:
                    duration = parsed_duration
            if duration < timedelta(0):
                duration = timedelta(0)

        uid = _prop_value(comp, "UID").strip()
        summary = clean_text(_prop_value(comp, "SUMMARY"), SUMMARY_MAX_CHARS)
        location = clean_text(_prop_value(comp, "LOCATION"), LOCATION_MAX_CHARS)
        description = clean_text(_prop_value(comp, "DESCRIPTION"), DESCRIPTION_MAX_CHARS)
        rrule_value = _prop_value(comp, "RRULE").strip()

        for occ in _event_occurrences(
            start_t, duration, duration_days, rrule_value, range_end
        ):
            if all_day:
                occ_start_date = occ.value if occ.all_day else occ.utc().date()
                occ_end_date = occ_start_date + timedelta(days=duration_days)
                s_utc = ICSTime(True, occ_start_date).utc()
                e_utc = ICSTime(True, occ_end_date).utc()
                start_out = occ_start_date.isoformat()
                end_out = occ_end_date.isoformat()
            else:
                if occ.all_day:
                    continue
                # Each recurrence occurrence ends at its UTC start + duration
                # (do not add the wall-clock duration and re-apply the zone).
                s_utc = occ.utc()
                e_utc = s_utc + duration
                start_out = occ.iso()
                end_out = fmt_utc(e_utc)
            if not _overlaps(s_utc, e_utc, range_start, range_end):
                continue
            events.append(
                {
                    "uid": uid,
                    "summary": summary,
                    "start": start_out,
                    "end": end_out,
                    "all_day": all_day,
                    "location": location,
                    "description": description,
                    "calendar": calendar_name,
                }
            )
    return events


def parse_ics_events(
    text: str, calendar_name: str, range_start: datetime, range_end: datetime
) -> List[Dict[str, Any]]:
    """Parse ICS text and return expanded VEVENT occurrences overlapping [start, end)."""
    return _extract_events(text, calendar_name, range_start, range_end)


def _extract_todos(text: str, calendar_name: str) -> List[Dict[str, Any]]:
    components = _parse_components(text)
    tasks: List[Dict[str, Any]] = []
    for comp in _walk_components(components, ("VTODO",)):
        uid = _prop_value(comp, "UID").strip()
        summary = clean_text(_prop_value(comp, "SUMMARY"), SUMMARY_MAX_CHARS)
        description = clean_text(_prop_value(comp, "DESCRIPTION"), DESCRIPTION_MAX_CHARS)
        status = _prop_value(comp, "STATUS").strip().upper() or "NEEDS-ACTION"
        due_prop = _prop(comp, "DUE")
        due_out: Optional[str] = None
        due_utc: Optional[datetime] = None
        if due_prop is not None:
            try:
                due_t = parse_ics_time(*due_prop)
                due_out = due_t.iso()
                due_utc = due_t.utc()
            except CalendarError:
                due_out = None
                due_utc = None
        tasks.append(
            {
                "uid": uid,
                "summary": summary,
                "due": due_out,
                "status": status,
                "description": description,
                "calendar": calendar_name,
                "_due_utc": due_utc,
            }
        )
    return tasks


def parse_ics_tasks(text: str, calendar_name: str) -> List[Dict[str, Any]]:
    """Parse ICS text and return raw VTODO entries (no status/due filtering)."""
    return [_task_public(task) for task in _extract_todos(text, calendar_name)]


def _task_public(task: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "uid": task["uid"],
        "summary": task["summary"],
        "due": task["due"],
        "status": task["status"],
        "description": task["description"],
        "calendar": task["calendar"],
    }


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _validate_url(url: Any) -> str:
    if not isinstance(url, str) or not url.strip():
        raise CalendarError("calendar 'url' must be a non-empty string")
    text = url.strip()
    if any(char.isspace() for char in text):
        raise CalendarError("calendar 'url' must not contain whitespace")
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError as exc:
        raise CalendarError(f"invalid calendar url: {exc}") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise CalendarError("calendar 'url' must use http or https")
    if not parts.netloc:
        raise CalendarError("calendar 'url' must include a host")
    return text


def load_config(path: str) -> List[Dict[str, Any]]:
    """Load and validate the JSON calendar config. Never returns secrets in errors."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise CalendarError(f"config file not found or unreadable: {path}") from exc
    if size > MAX_CONFIG_BYTES:
        raise CalendarError(f"config file is too large (> {MAX_CONFIG_BYTES} bytes): {path}")
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise CalendarError(f"cannot read config file {path}: {exc}") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CalendarError(f"config file is not valid UTF-8: {path}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CalendarError(f"invalid config JSON in {path}: {exc}") from exc
    entries: Any
    if isinstance(data, dict):
        if "calendars" not in data:
            raise CalendarError("config JSON object must contain a 'calendars' list")
        entries = data["calendars"]
    else:
        entries = data
    if not isinstance(entries, list):
        raise CalendarError("config must be a list of calendars or an object with a 'calendars' list")

    base_dir = os.path.dirname(os.path.abspath(path))
    specs: List[Dict[str, Any]] = []
    seen_names = set()
    for index, entry in enumerate(entries):
        where = f"calendars[{index}]"
        if not isinstance(entry, dict):
            raise CalendarError(f"{where} must be an object")
        name_raw = entry.get("name")
        if not isinstance(name_raw, str) or not name_raw.strip():
            raise CalendarError(f"{where}.name must be a non-empty string")
        name = name_raw.strip()
        if name in seen_names:
            raise CalendarError(f"duplicate calendar name: {name!r}")
        seen_names.add(name)

        url_raw = entry.get("url")
        ics_raw = entry.get("ics")
        has_url = not _is_blank(url_raw)
        has_ics = not _is_blank(ics_raw)
        if has_url == has_ics:
            raise CalendarError(f"{where} ({name}) must define exactly one of 'url' or 'ics'")
        if has_url:
            url = _validate_url(url_raw)
            username_raw = entry.get("username")
            if username_raw is not None and not isinstance(username_raw, str):
                raise CalendarError(f"{where}.username must be a string")
            username = username_raw.strip() if isinstance(username_raw, str) and username_raw.strip() else None
            has_password = "password" in entry and entry.get("password") is not None
            has_password_env = "password_env" in entry and entry.get("password_env") is not None
            if has_password and has_password_env:
                raise CalendarError(
                    f"{where} ({name}) must use either 'password' or 'password_env', not both"
                )
            if username is None and (has_password or has_password_env):
                raise CalendarError(f"{where} ({name}): password given without username")
            password: Optional[str] = None
            auth_error: Optional[str] = None
            if username is not None:
                if has_password:
                    pwd = entry.get("password")
                    if not isinstance(pwd, str):
                        raise CalendarError(f"{where}.password must be a string")
                    if not pwd:
                        raise CalendarError(f"{where} ({name}): password must not be empty")
                    password = pwd
                elif has_password_env:
                    env_name = entry.get("password_env")
                    if not isinstance(env_name, str) or not env_name.strip():
                        raise CalendarError(f"{where}.password_env must be a non-empty string")
                    env_name = env_name.strip()
                    env_value = os.environ.get(env_name, "")
                    if not env_value:
                        auth_error = f"password_env {env_name} is not set"
                    else:
                        password = env_value
                else:
                    raise CalendarError(
                        f"{where} ({name}): username requires password or password_env"
                    )
            specs.append(
                {
                    "name": name,
                    "type": "caldav",
                    "url": url,
                    "ics": None,
                    "username": username,
                    "password": password,
                    "auth_error": auth_error,
                }
            )
        else:
            if not isinstance(ics_raw, str) or not ics_raw.strip():
                raise CalendarError(f"{where} ({name}).ics must be a non-empty string path")
            ics_path = os.path.expanduser(ics_raw.strip())
            if not os.path.isabs(ics_path):
                ics_path = os.path.normpath(os.path.join(base_dir, ics_path))
            specs.append(
                {
                    "name": name,
                    "type": "ics",
                    "url": None,
                    "ics": ics_path,
                    "username": None,
                    "password": None,
                    "auth_error": None,
                }
            )
    return specs


def mask_url(url: Optional[str]) -> Optional[str]:
    """Mask credentials and query values in a URL for display."""
    if not url:
        return None
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid url>"
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host + (f":{port}" if port is not None else "")
    if parts.username is not None or parts.password is not None:
        netloc = "***@" + netloc
    query = ""
    if parts.query:
        pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        query = "&".join(
            f"{urllib.parse.quote(key, safe='')}=***" for key, _value in pairs
        )
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _read_ics_file(path: str) -> str:
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise CalendarError(f"cannot read ICS file {path}: {exc}") from exc
    if size > MAX_ICS_FILE_BYTES:
        raise CalendarError(f"ICS file is too large (> {MAX_ICS_FILE_BYTES} bytes): {path}")
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise CalendarError(f"cannot read ICS file {path}: {exc}") from exc
    return raw.decode("utf-8-sig", errors="replace")


# ---------------------------------------------------------------------------
# CalDAV REPORT client
# ---------------------------------------------------------------------------


def _local(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def build_event_report(range_start: datetime, range_end: datetime) -> bytes:
    start = fmt_basic(range_start)
    end = fmt_basic(range_end)
    body = (
        '<?xml version="1.0" encoding="utf-8" ?>\n'
        '<d:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">\n'
        "  <d:prop><d:getetag/><c:calendar-data/></d:prop>\n"
        "  <c:filter>\n"
        '    <c:comp-filter name="VCALENDAR">\n'
        '      <c:comp-filter name="VEVENT">\n'
        f'        <c:time-range start="{start}" end="{end}"/>\n'
        "      </c:comp-filter>\n"
        "    </c:comp-filter>\n"
        "  </c:filter>\n"
        "</d:calendar-query>\n"
    )
    return body.encode("utf-8")


def build_todo_report() -> bytes:
    body = (
        '<?xml version="1.0" encoding="utf-8" ?>\n'
        '<d:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">\n'
        "  <d:prop><d:getetag/><c:calendar-data/></d:prop>\n"
        "  <c:filter>\n"
        '    <c:comp-filter name="VCALENDAR">\n'
        '      <c:comp-filter name="VTODO"/>\n'
        "    </c:comp-filter>\n"
        "  </c:filter>\n"
        "</d:calendar-query>\n"
    )
    return body.encode("utf-8")


def _basic_authorization(spec: Mapping[str, Any]) -> Optional[str]:
    username = spec.get("username")
    if not username:
        return None
    if spec.get("auth_error"):
        raise CalendarError(spec["auth_error"])
    password = spec.get("password")
    if password is None:
        raise CalendarError("password is not configured")
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return "Basic " + token


def caldav_report(
    spec: Mapping[str, Any],
    body: bytes,
    timeout: float,
    max_bytes: Optional[int] = None,
) -> bytes:
    """Send one read-only REPORT calendar-query request and return the body."""
    limit = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    headers = {
        "User-Agent": USER_AGENT,
        "Depth": "1",
        "Content-Type": "application/xml; charset=utf-8",
        "Accept": "application/xml, text/xml;q=0.9, */*;q=0.1",
    }
    authorization = _basic_authorization(spec)
    if authorization:
        # Never print or log this header.
        headers["Authorization"] = authorization
    request = urllib.request.Request(
        spec["url"], data=body, headers=headers, method="REPORT"
    )
    http_error: Optional[str] = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(limit + 1)
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        reason = f" {exc.reason}" if exc.reason else ""
        http_error = f"HTTP {exc.code}{reason}"
        try:
            exc.close()
        except Exception:
            pass
    except urllib.error.URLError as exc:
        raise CalendarError(f"request failed: {exc.reason}") from None
    except (TimeoutError, socket.timeout):
        raise CalendarError("request timed out") from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise CalendarError(f"request failed: {exc}") from None
    if http_error is not None:
        raise CalendarError(http_error)
    if len(data) > limit:
        raise CalendarError(f"response too large (> {limit} bytes)")
    if status not in (200, 207):
        raise CalendarError(f"unexpected HTTP status {status}")
    return data


def parse_multistatus(data: bytes) -> List[str]:
    """Extract calendar-data payloads from a 207 Multi-Status XML response."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise CalendarError(f"invalid CalDAV XML response: {exc}") from exc
    if _local(root.tag).lower() != "multistatus":
        raise CalendarError(
            f"unexpected CalDAV response root <{_local(root.tag)}> (expected multistatus)"
        )
    payloads: List[str] = []
    for response in root.iter():
        if _local(response.tag).lower() != "response":
            continue
        direct_children = list(response)
        propstats = [child for child in direct_children if _local(child.tag).lower() == "propstat"]
        if propstats:
            for propstat in propstats:
                status_ok = True
                for child in list(propstat):
                    if _local(child.tag).lower() == "status":
                        status_text = "".join(child.itertext())
                        match = re.search(r"HTTP/\d(?:\.\d)?\s+(\d{3})", status_text)
                        if match and match.group(1) != "200":
                            status_ok = False
                if not status_ok:
                    continue
                for node in propstat.iter():
                    if _local(node.tag).lower() == "calendar-data":
                        text = "".join(node.itertext())
                        if text.strip():
                            payloads.append(text)
        else:
            for node in response.iter():
                if _local(node.tag).lower() == "calendar-data":
                    text = "".join(node.itertext())
                    if text.strip():
                        payloads.append(text)
    return payloads


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------


def _error_text(exc: BaseException) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    return message[:500]


def _event_sort_ts(event: Mapping[str, Any]) -> float:
    start = event["start"]
    if event["all_day"]:
        dt = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    else:
        dt = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return dt.timestamp()


class CalendarApp:
    """Read-only calendar/task queries over configured CalDAV/ICS sources."""

    def __init__(
        self,
        config_path: Optional[str] = None,
        timeout: Any = None,
        today: Any = None,
        specs: Optional[List[Dict[str, Any]]] = None,
    ):
        self.timeout = resolve_timeout(timeout)
        self._today_fixed = resolve_today(today)
        if specs is not None:
            self.config_path = None
            self.specs = list(specs)
        else:
            self.config_path = resolve_config_path(config_path)
            self.specs = load_config(self.config_path)

    def today(self) -> date:
        if self._today_fixed:
            return date.fromisoformat(self._today_fixed)
        return date.today()

    def today_iso(self) -> str:
        return self.today().isoformat()

    # -- calendars ---------------------------------------------------------

    def list_calendars(self) -> Dict[str, Any]:
        calendars = []
        for spec in self.specs:
            if spec["type"] == "caldav":
                calendars.append(
                    {
                        "name": spec["name"],
                        "type": "caldav",
                        "url": mask_url(spec["url"]),
                        "ics": None,
                        "auth": "basic" if spec.get("username") else "none",
                    }
                )
            else:
                calendars.append(
                    {
                        "name": spec["name"],
                        "type": "ics",
                        "url": None,
                        "ics": spec["ics"],
                        "auth": None,
                    }
                )
        return {"calendars": calendars, "count": len(calendars)}

    def _select(self, calendar: Any) -> List[Dict[str, Any]]:
        if _is_blank(calendar):
            return list(self.specs)
        if not isinstance(calendar, str):
            raise CalendarError("calendar must be a string")
        name = calendar.strip()
        for spec in self.specs:
            if spec["name"] == name:
                return [spec]
        lowered = name.casefold()
        matches = [spec for spec in self.specs if spec["name"].casefold() == lowered]
        if len(matches) == 1:
            return matches
        names = ", ".join(spec["name"] for spec in self.specs) or "(none)"
        raise CalendarError(f"unknown calendar: {name!r} (configured: {names})")

    # -- fetching ----------------------------------------------------------

    def _fetch_events(
        self, spec: Mapping[str, Any], range_start: datetime, range_end: datetime
    ) -> List[Dict[str, Any]]:
        if spec["type"] == "ics":
            text = _read_ics_file(spec["ics"])
            return _extract_events(text, spec["name"], range_start, range_end)
        body = build_event_report(range_start, range_end)
        data = caldav_report(spec, body, self.timeout)
        events: List[Dict[str, Any]] = []
        for ics_text in parse_multistatus(data):
            events.extend(_extract_events(ics_text, spec["name"], range_start, range_end))
        return events

    def _fetch_tasks(self, spec: Mapping[str, Any]) -> List[Dict[str, Any]]:
        if spec["type"] == "ics":
            text = _read_ics_file(spec["ics"])
            return _extract_todos(text, spec["name"])
        body = build_todo_report()
        data = caldav_report(spec, body, self.timeout)
        tasks: List[Dict[str, Any]] = []
        for ics_text in parse_multistatus(data):
            tasks.extend(_extract_todos(ics_text, spec["name"]))
        return tasks

    # -- queries -----------------------------------------------------------

    def list_events(
        self,
        calendar: Any = None,
        start: Any = None,
        end: Any = None,
        limit: Any = DEFAULT_LIMIT,
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIMIT)
        specs = self._select(calendar)
        today_d = self.today()
        if _is_blank(start):
            start_dt = datetime(today_d.year, today_d.month, today_d.day, tzinfo=timezone.utc)
        else:
            start_dt = parse_bound(start, "start")
        if _is_blank(end):
            end_dt = start_dt + timedelta(days=DEFAULT_RANGE_DAYS)
        else:
            end_dt = parse_bound(end, "end")
        if end_dt <= start_dt:
            raise CalendarError("end must be after start")

        events: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        for spec in specs:
            try:
                events.extend(self._fetch_events(spec, start_dt, end_dt))
            except Exception as exc:  # one failing calendar must not block others
                errors.append({"calendar": spec["name"], "error": _error_text(exc)})
        events.sort(
            key=lambda ev: (
                _event_sort_ts(ev),
                ev["calendar"],
                ev["uid"],
                ev["summary"],
            )
        )
        total = len(events)
        returned = events[:limit_value]
        return {
            "events": returned,
            "count": len(returned),
            "total": total,
            "truncated": total > len(returned),
            "start": fmt_utc(start_dt),
            "end": fmt_utc(end_dt),
            "today": today_d.isoformat(),
            "errors": errors,
        }

    def list_tasks(
        self,
        calendar: Any = None,
        due_before: Any = None,
        status: Any = None,
        limit: Any = DEFAULT_LIMIT,
    ) -> Dict[str, Any]:
        limit_value = _int_in_range(limit, "limit", 1, MAX_LIMIT)
        specs = self._select(calendar)
        due_bound = None if _is_blank(due_before) else parse_bound(due_before, "due_before")
        if _is_blank(status):
            status_mode = "unfinished"
            wanted_status: Optional[str] = None
        elif not isinstance(status, str):
            raise CalendarError("status must be a string")
        else:
            cleaned_status = status.strip().upper()
            if cleaned_status in ("ALL", "*"):
                status_mode = "all"
                wanted_status = None
            else:
                status_mode = "exact"
                wanted_status = cleaned_status

        tasks: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        for spec in specs:
            try:
                fetched = self._fetch_tasks(spec)
            except Exception as exc:
                errors.append({"calendar": spec["name"], "error": _error_text(exc)})
                continue
            for task in fetched:
                task_status = task["status"]
                if status_mode == "unfinished" and task_status == "COMPLETED":
                    continue
                if status_mode == "exact" and task_status != wanted_status:
                    continue
                if due_bound is not None:
                    due_utc = task.get("_due_utc")
                    if due_utc is None or not (due_utc < due_bound):
                        continue
                tasks.append(task)

        far_future = datetime.max.replace(tzinfo=timezone.utc)

        def task_key(task: Mapping[str, Any]):
            due_utc = task.get("_due_utc")
            return (
                due_utc is None,
                due_utc if due_utc is not None else far_future,
                task["calendar"],
                task["uid"],
                task["summary"],
            )

        tasks.sort(key=task_key)
        total = len(tasks)
        returned = [_task_public(task) for task in tasks[:limit_value]]
        return {
            "tasks": returned,
            "count": len(returned),
            "total": total,
            "truncated": total > len(returned),
            "due_before": fmt_utc(due_bound) if due_bound is not None else None,
            "status_filter": (
                "ALL" if status_mode == "all" else (wanted_status or "NOT_COMPLETED")
            ),
            "today": self.today_iso(),
            "errors": errors,
        }


def make_ics_spec(path: Any) -> Dict[str, Any]:
    if not isinstance(path, str) or not path.strip():
        raise CalendarError("--ics must be a non-empty file path")
    resolved = os.path.abspath(os.path.expanduser(path.strip()))
    return {
        "name": os.path.basename(resolved) or "ics",
        "type": "ics",
        "url": None,
        "ics": resolved,
        "username": None,
        "password": None,
        "auth_error": None,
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


TOOLS: List[Dict[str, Any]] = [
    _tool(
        "list_calendars",
        "List calendars",
        "List configured calendars (name, type caldav/ics, masked URL or ICS path, "
        "auth mode). Read-only; never returns usernames, passwords or tokens.",
        {},
    ),
    _tool(
        "list_events",
        "List events",
        "List VEVENT occurrences overlapping [start, end) from configured CalDAV "
        "and/or local ICS calendars. Defaults: start = today 00:00 UTC, end = "
        "start + 7 days. CalDAV uses REPORT calendar-query (VEVENT + time-range). "
        "Simple RRULEs are expanded; recurring instances are not merged with "
        "RECURRENCE-ID overrides. Failing calendars are reported in 'errors' "
        "without failing the whole call. All returned times are UTC (all-day "
        "events use YYYY-MM-DD dates; end date is exclusive).",
        {
            "calendar": {"type": "string", "description": "Optional calendar name filter."},
            "start": {
                "type": "string",
                "description": "Range start (inclusive): YYYY-MM-DD (00:00 UTC) or ISO-8601 datetime. Default today.",
            },
            "end": {
                "type": "string",
                "description": "Range end (exclusive): YYYY-MM-DD (00:00 UTC) or ISO-8601 datetime. Default start + 7 days.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT,
                "description": "Maximum events to return (default 100).",
            },
        },
    ),
    _tool(
        "list_tasks",
        "List tasks",
        "List VTODO tasks. By default only tasks whose STATUS is not COMPLETED "
        "are returned; pass status='ALL' for every status or a specific status "
        "(e.g. COMPLETED, IN-PROCESS, NEEDS-ACTION, CANCELLED). due_before keeps "
        "tasks with due < due_before (tasks without DUE are then excluded). "
        "CalDAV uses REPORT calendar-query (VTODO). Failing calendars are "
        "reported in 'errors'.",
        {
            "calendar": {"type": "string", "description": "Optional calendar name filter."},
            "due_before": {
                "type": "string",
                "description": "Keep tasks due strictly before this date/datetime (YYYY-MM-DD means 00:00 UTC).",
            },
            "status": {
                "type": "string",
                "description": "Status filter (case-insensitive). Omit to exclude COMPLETED; 'ALL' or '*' returns all statuses.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT,
                "description": "Maximum tasks to return (default 100).",
            },
        },
    ),
]

TOOL_NAMES = {tool["name"] for tool in TOOLS}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def execute_tool(app: CalendarApp, name: Any, arguments: Any) -> str:
    if not isinstance(name, str) or not name:
        raise CalendarError("tool name must be a non-empty string")
    if name not in TOOL_NAMES:
        raise CalendarError(f"unknown tool: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise CalendarError("arguments must be an object")
    args = arguments
    if name == "list_calendars":
        return _dumps(app.list_calendars())
    if name == "list_events":
        limit = args.get("limit")
        return _dumps(
            app.list_events(
                calendar=args.get("calendar"),
                start=args.get("start"),
                end=args.get("end"),
                limit=DEFAULT_LIMIT if limit is None else limit,
            )
        )
    if name == "list_tasks":
        limit = args.get("limit")
        return _dumps(
            app.list_tasks(
                calendar=args.get("calendar"),
                due_before=args.get("due_before"),
                status=args.get("status"),
                limit=DEFAULT_LIMIT if limit is None else limit,
            )
        )
    raise CalendarError(f"unknown tool: {name}")  # pragma: no cover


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
    def __init__(self, app: CalendarApp, stdin: Any = None, stdout: Any = None):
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
                    "Read-only calendar and task access over configured CalDAV "
                    "collections and local ICS files. Use list_calendars, "
                    "list_events (VEVENT; default today..+7 days UTC; RRULE "
                    "simple expansion) and list_tasks (VTODO; default excludes "
                    "COMPLETED). No write operations are implemented."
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


def serve_forever(app: CalendarApp) -> int:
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
        prog="caldav_lite.py",
        description=(
            "CalDAV Lite: read-only CalDAV/ICS calendar & task queries with an "
            "MCP stdio server. Config default: $AGENT_CALDAV_CONFIG or "
            "./.caldav/config.json"
        ),
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="JSON config path (default: $AGENT_CALDAV_CONFIG or .caldav/config.json)",
    )
    parser.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        default=None,
        help="Inject today's date (default: $AGENT_CALDAV_DATE or system date)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Per-calendar HTTP timeout (default: $AGENT_CALDAV_TIMEOUT or 15)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    subparsers.required = True

    def add_common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--config", dest="config_sub", metavar="PATH", default=None,
            help="JSON config path (overrides global --config)",
        )
        subparser.add_argument(
            "--today", dest="today_sub", metavar="YYYY-MM-DD", default=None,
            help="Inject today's date (overrides global --today)",
        )

    p_serve = subparsers.add_parser(
        "serve", help="Run the MCP stdio server (newline-delimited JSON-RPC 2.0)"
    )
    add_common(p_serve)

    p_calendars = subparsers.add_parser("calendars", help="List configured calendars (JSON)")
    add_common(p_calendars)

    p_events = subparsers.add_parser("events", help="List events in a range (JSON)")
    add_common(p_events)
    p_events.add_argument("--calendar", default=None, help="Calendar name filter")
    p_events.add_argument("--start", default=None, help="Range start (inclusive), YYYY-MM-DD or ISO datetime")
    p_events.add_argument("--end", default=None, help="Range end (exclusive), YYYY-MM-DD or ISO datetime")
    p_events.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p_events.add_argument("--ics", default=None, help="Read this local ICS file directly instead of config")

    p_tasks = subparsers.add_parser("tasks", help="List VTODO tasks (JSON)")
    add_common(p_tasks)
    p_tasks.add_argument("--calendar", default=None, help="Calendar name filter")
    p_tasks.add_argument("--due-before", dest="due_before", default=None, help="Keep tasks due before this date/datetime")
    p_tasks.add_argument("--status", default=None, help="Status filter (default excludes COMPLETED; ALL for all)")
    p_tasks.add_argument("--all", action="store_true", help="Include every task status (same as --status ALL)")
    p_tasks.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p_tasks.add_argument("--ics", default=None, help="Read this local ICS file directly instead of config")

    return parser


def _emit_json(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _build_app(args: argparse.Namespace, use_ics: bool = False) -> CalendarApp:
    config_arg = getattr(args, "config_sub", None) or args.config
    today_arg = getattr(args, "today_sub", None) or args.today
    if use_ics:
        return CalendarApp(
            timeout=args.timeout,
            today=today_arg,
            specs=[make_ics_spec(getattr(args, "ics", None))],
        )
    return CalendarApp(config_path=config_arg, timeout=args.timeout, today=today_arg)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in ("events", "tasks") and getattr(args, "ics", None) is not None:
            app = _build_app(args, use_ics=True)
        else:
            app = _build_app(args, use_ics=False)
        if args.command == "serve":
            return serve_forever(app)
        if args.command == "calendars":
            _emit_json(app.list_calendars())
        elif args.command == "events":
            _emit_json(
                app.list_events(
                    calendar=args.calendar,
                    start=args.start,
                    end=args.end,
                    limit=args.limit,
                )
            )
        elif args.command == "tasks":
            if args.all and args.status is not None:
                raise CalendarError("use either --all or --status, not both")
            status = "ALL" if args.all else args.status
            _emit_json(
                app.list_tasks(
                    calendar=args.calendar,
                    due_before=args.due_before,
                    status=status,
                    limit=args.limit,
                )
            )
        else:  # pragma: no cover - argparse enforces a valid command
            parser.error(f"unknown command: {args.command}")
            return 2
    except (CalendarError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
