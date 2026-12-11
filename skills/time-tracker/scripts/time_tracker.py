#!/usr/bin/env python3
"""Simple Time Tracker: track your own time in two plain files.

The data folder holds:

- tasks.json: a JSON list of tasks. Each task has "id", "name" and
  "parent_id" (null for a top-level task).
- time-entries.csv: one row per time entry. Each row has the task id and the
  task name at each level of the task tree (task_level_1, task_level_2, ...),
  so you can filter and pivot the file in a spreadsheet.

The script uses only the Python standard library (3.9 or later). It never
connects to the network. Run it with --help to see the commands.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import difflib
import io
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Sequence
from datetime import date, datetime, time, timedelta, timezone, tzinfo

VERSION = "1.0.0"

TASKS_FILE = "tasks.json"
ENTRIES_FILE = "time-entries.csv"
DIR_ENV = "SIMPLE_TIME_TRACKER_DIR"
TZ_ENV = "SIMPLE_TIME_TRACKER_TZ"
DEFAULT_DIR = os.path.join("~", "time-tracker")

LEVEL_PREFIX = "task_level_"
HEAD_COLUMNS = ["id", "date", "start", "end", "duration_seconds", "duration_hours", "task_id"]
TAIL_COLUMNS = ["note"]
REQUIRED_COLUMNS = ("id", "task_id", "start")
PATH_SEPARATOR = "/"
DEFAULT_DAY_START = time(9, 0)
FUTURE_TOLERANCE = timedelta(minutes=1)
DEFAULT_LIST_LIMIT = 20

PERIODS = (
    "today",
    "yesterday",
    "this-week",
    "last-week",
    "this-month",
    "last-month",
    "this-year",
    "last-year",
    "all",
)
TIME_GROUPS = ("date", "week", "month")


class TrackerError(Exception):
    """A problem to show to the user as one line, without a traceback."""


# ---------------------------------------------------------------------------
# Time and parsing
# ---------------------------------------------------------------------------


def parse_zone(name: str) -> tzinfo:
    """Read an IANA zone (Europe/Warsaw), UTC, or a fixed offset (+01:00)."""
    value = name.strip()
    if value.upper() in ("UTC", "Z"):
        return timezone.utc
    match = re.fullmatch(r"(?:UTC)?([+-])(\d{1,2})(?::?(\d{2}))?", value, re.IGNORECASE)
    if match:
        offset = timedelta(hours=int(match[2]), minutes=int(match[3] or 0))
        if offset > timedelta(hours=14):
            raise TrackerError(f"'{name}' is not a valid UTC offset.")
        return timezone(-offset if match[1] == "-" else offset)
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(value)
    except Exception as exc:  # ZoneInfoNotFoundError, ValueError, ImportError
        raise TrackerError(
            f"Unknown time zone '{name}'. Use an IANA name such as Europe/Warsaw, "
            "or a fixed UTC offset such as +01:00."
        ) from exc


class Clock:
    """Gives the current time and converts times to the user's time zone."""

    def __init__(self, tz_name: str | None = None, now: datetime | None = None):
        self.tz = parse_zone(tz_name) if tz_name else None
        self._fixed_now = now

    def to_local(self, value: datetime) -> datetime:
        return value.astimezone(self.tz) if self.tz else value.astimezone()

    def attach(self, naive: datetime) -> datetime:
        """Read a naive date and time as local time in the user's zone."""
        if self.tz:
            return naive.replace(tzinfo=self.tz)
        return naive.astimezone()

    def now(self) -> datetime:
        value = self._fixed_now or datetime.now(timezone.utc)
        return self.to_local(value).replace(microsecond=0)

    def today(self) -> date:
        return self.now().date()


def parse_datetime(text: str, clock: Clock, base_date: date | None = None) -> datetime:
    """Read 'now', 'HH:MM', 'YYYY-MM-DD HH:MM' or ISO 8601 with an offset."""
    value = text.strip()
    if value.lower() == "now":
        return clock.now()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", value)
    if match:
        day = base_date or clock.today()
        try:
            clock_time = time(int(match[1]), int(match[2]), int(match[3] or 0))
        except ValueError as exc:
            raise TrackerError(f"'{text}' is not a valid time of day.") from exc
        return clock.attach(datetime.combine(day, clock_time))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise TrackerError(f"'{text}' has a date but no time. Use YYYY-MM-DD HH:MM.")
    iso = value.replace(" ", "T", 1)
    if iso[-1:] in ("Z", "z"):
        iso = iso[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso)
    except ValueError as exc:
        raise TrackerError(f"Can't read the time '{text}'. Use HH:MM, YYYY-MM-DD HH:MM or ISO 8601.") from exc
    parsed = clock.attach(parsed) if parsed.tzinfo is None else clock.to_local(parsed)
    return parsed.replace(microsecond=0)


def parse_stored_datetime(text: str, clock: Clock) -> datetime:
    """Read a time from the CSV file. Keep the stored UTC offset."""
    iso = text.strip().replace(" ", "T", 1)
    if iso[-1:] in ("Z", "z"):
        iso = iso[:-1] + "+00:00"
    parsed = datetime.fromisoformat(iso)
    if parsed.tzinfo is None:
        parsed = clock.attach(parsed)
    return parsed.replace(microsecond=0)


def parse_date(text: str, clock: Clock) -> date:
    value = text.strip().lower()
    if value == "today":
        return clock.today()
    if value == "yesterday":
        return clock.today() - timedelta(days=1)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise TrackerError(f"Can't read the date '{text}'. Use YYYY-MM-DD.") from exc


def parse_duration(text: str) -> int:
    """Read 1h30m, 90m, 1.5h, 45s or 1:30 (hours:minutes). Return seconds."""
    value = text.strip().lower().replace(" ", "")
    match = re.fullmatch(r"(\d+):(\d{2})(?::(\d{2}))?", value)
    if match:
        seconds = int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3] or 0)
    else:
        match = re.fullmatch(r"(?:(\d+(?:[.,]\d+)?)h)?(?:(\d+(?:[.,]\d+)?)m(?:in)?)?(?:(\d+)s)?", value)
        if not match or not any(match.groups()):
            raise TrackerError(f"Can't read the duration '{text}'. Use 1h30m, 90m, 1.5h or 1:30.")
        hours = float((match[1] or "0").replace(",", "."))
        minutes = float((match[2] or "0").replace(",", "."))
        seconds = round(hours * 3600 + minutes * 60 + int(match[3] or 0))
    if seconds <= 0:
        raise TrackerError("The duration must be longer than zero.")
    return seconds


def iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def fmt_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def fmt_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours}h {minutes:02d}m"


def count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def hours_text(seconds: int) -> str:
    return f"{seconds / 3600:.2f}"


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------


def split_path(text: str) -> list[str]:
    parts = [part.strip() for part in text.split(PATH_SEPARATOR)]
    if not parts or any(not part for part in parts):
        raise TrackerError(f"'{text}' is not a valid task path. Use names joined by ' / '.")
    return parts


def check_task_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise TrackerError("A task name can't be empty.")
    if PATH_SEPARATOR in cleaned:
        raise TrackerError(
            f"A task name can't contain '{PATH_SEPARATOR}', because '{PATH_SEPARATOR}' joins "
            "the levels of a task path."
        )
    if "\n" in cleaned or "\r" in cleaned:
        raise TrackerError("A task name must be one line.")
    return cleaned


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class Tasks:
    """The task tree from tasks.json. Unknown task fields are kept as they are."""

    def __init__(self, items: list[dict]):
        self.items = items
        self.by_id: dict[int, dict] = {task["id"]: task for task in items}

    @classmethod
    def load(cls, path: str) -> Tasks:
        if not os.path.exists(path):
            return cls([])
        try:
            with open(path, encoding="utf-8-sig") as handle:
                text = handle.read()
        except UnicodeDecodeError as exc:
            raise TrackerError(f"{path} is not UTF-8 text.") from exc
        if not text.strip():
            return cls([])
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TrackerError(f"{path} is not valid JSON: {exc}.") from exc
        if not isinstance(data, list):
            raise TrackerError(f"{path} must hold a JSON list of tasks.")
        seen = set()
        for number, task in enumerate(data, start=1):
            if not isinstance(task, dict):
                raise TrackerError(f"Task {number} in {path} is not a JSON object.")
            task_id = task.get("id")
            if not is_int(task_id) or task_id < 1:
                raise TrackerError(f"Task {number} in {path} needs an 'id' that is a whole number above 0.")
            if task_id in seen:
                raise TrackerError(f"Task id {task_id} is in {path} more than once.")
            seen.add(task_id)
            name = task.get("name")
            if not isinstance(name, str) or not name.strip():
                raise TrackerError(f"Task {task_id} in {path} needs a 'name'.")
            parent_id = task.get("parent_id")
            if parent_id is not None and not is_int(parent_id):
                raise TrackerError(
                    f"Task {task_id} in {path} has a 'parent_id' that is not a whole number or null."
                )
        tasks = cls(data)
        for task in data:
            parent_id = task.get("parent_id")
            if parent_id is not None and parent_id not in tasks.by_id:
                raise TrackerError(
                    f"Task {task['id']} in {path} has parent_id {parent_id}, "
                    "but there is no task with that id."
                )
        for task in data:
            tasks.path_ids(task["id"])  # raises on a loop
        return tasks

    def to_json(self) -> str:
        return json.dumps(self.items, indent=2, ensure_ascii=False) + "\n"

    def parent_of(self, task_id: int) -> int | None:
        return self.by_id[task_id].get("parent_id")

    def path_ids(self, task_id: int) -> list[int]:
        ids: list[int] = []
        current: int | None = task_id
        while current is not None:
            if current in ids:
                raise TrackerError(f"Task {task_id} is inside itself (a loop of parent_id values).")
            ids.append(current)
            current = self.by_id[current].get("parent_id")
        ids.reverse()
        return ids

    def path(self, task_id: int) -> list[str]:
        return [self.by_id[item]["name"].strip() for item in self.path_ids(task_id)]

    def display(self, task_id: int) -> str:
        return f" {PATH_SEPARATOR} ".join(self.path(task_id))

    def max_depth(self) -> int:
        return max((len(self.path_ids(task["id"])) for task in self.items), default=0)

    def children(self, parent_id: int | None) -> list[dict]:
        found = [task for task in self.items if task.get("parent_id") == parent_id]
        return sorted(found, key=lambda task: (task["name"].strip().lower(), task["id"]))

    def subtree_ids(self, task_id: int) -> set:
        found = {task_id}
        stack = [task_id]
        while stack:
            current = stack.pop()
            for child in self.children(current):
                if child["id"] not in found:
                    found.add(child["id"])
                    stack.append(child["id"])
        return found

    def child_by_name(self, parent_id: int | None, name: str) -> dict | None:
        wanted = name.strip().lower()
        for task in self.children(parent_id):
            if task["name"].strip().lower() == wanted:
                return task
        return None

    def next_id(self) -> int:
        return max(self.by_id, default=0) + 1

    def add(self, name: str, parent_id: int | None) -> dict:
        task = {"id": self.next_id(), "name": check_task_name(name), "parent_id": parent_id}
        self.items.append(task)
        self.by_id[task["id"]] = task
        return task

    def remove(self, task_id: int) -> None:
        task = self.by_id.pop(task_id)
        self.items.remove(task)

    def resolve(self, ref: str) -> dict:
        """Find one task by id (12 or #12), full path, end of a path, or name."""
        text = ref.strip()
        match = re.fullmatch(r"#?(\d+)", text)
        if match and int(match[1]) in self.by_id:
            return self.by_id[int(match[1])]
        if match and text.startswith("#"):
            raise TrackerError(f"There is no task with id {match[1]}.")
        parts = [part.lower() for part in split_path(text)]
        paths = {task["id"]: [name.lower() for name in self.path(task["id"])] for task in self.items}
        exact = [task_id for task_id, path in paths.items() if path == parts]
        if len(exact) == 1:
            return self.by_id[exact[0]]
        tail = [task_id for task_id, path in paths.items() if path[-len(parts) :] == parts]
        if len(tail) == 1:
            return self.by_id[tail[0]]
        if match and not tail:
            raise TrackerError(f"There is no task with id {match[1]}.")
        if tail:
            options = "; ".join(f"#{task_id} {self.display(task_id)}" for task_id in sorted(tail))
            raise TrackerError(f"'{ref}' matches more than one task: {options}. Use the id or the full path.")
        raise TrackerError(self._not_found(ref))

    def _not_found(self, ref: str) -> str:
        labels = {self.display(task["id"]).lower(): task["id"] for task in self.items}
        labels.update({task["name"].strip().lower(): task["id"] for task in self.items})
        close = difflib.get_close_matches(ref.strip().lower(), list(labels), n=5, cutoff=0.5)
        ids: list[int] = []
        for label in close:
            if labels[label] not in ids:
                ids.append(labels[label])
        message = f"No task matches '{ref}'."
        if ids:
            message += (
                " Close matches: " + "; ".join(f"#{task_id} {self.display(task_id)}" for task_id in ids) + "."
            )
        message += f' To make a new task, run: task add "{ref}"'
        return message


# ---------------------------------------------------------------------------
# Time entries
# ---------------------------------------------------------------------------


class Entry:
    """One time entry. A running timer has no end."""

    __slots__ = ("id", "task_id", "start", "end", "note", "levels", "extra")

    def __init__(
        self,
        entry_id: int,
        task_id: int,
        start: datetime,
        end: datetime | None,
        note: str = "",
        levels: list[str] | None = None,
        extra: dict[str, str] | None = None,
    ):
        self.id = entry_id
        self.task_id = task_id
        self.start = start
        self.end = end
        self.note = note
        self.levels = levels or []
        self.extra = extra or {}

    @property
    def running(self) -> bool:
        return self.end is None

    @property
    def day(self) -> date:
        return self.start.date()

    def seconds(self, now: datetime) -> int:
        """Length in seconds. A running timer counts up to now."""
        end = self.end or now
        return max(0, int((end - self.start).total_seconds()))


def task_levels(entry: Entry, tasks: Tasks) -> list[str]:
    """Task names from the top level down. Kept from the CSV if the task is gone."""
    if entry.task_id in tasks.by_id:
        return tasks.path(entry.task_id)
    return list(entry.levels)


def task_label(entry: Entry, tasks: Tasks) -> str:
    levels = task_levels(entry, tasks)
    label = f" {PATH_SEPARATOR} ".join(levels) if levels else "(unknown task)"
    if entry.task_id not in tasks.by_id:
        label += f" (task {entry.task_id} is not in {TASKS_FILE})"
    return label


def fmt_range(entry: Entry) -> str:
    start = fmt_dt(entry.start)
    if entry.end is None:
        return f"{start}-now"
    if entry.end.date() == entry.start.date():
        return f"{start}-{entry.end.strftime('%H:%M')}"
    return f"{start} - {fmt_dt(entry.end)}"


def describe(entry: Entry, tasks: Tasks, now: datetime) -> str:
    state = "running, " if entry.running else ""
    length = fmt_duration(entry.seconds(now))
    text = f"#{entry.id} {fmt_range(entry)} ({state}{length}) {task_label(entry, tasks)}"
    if entry.note:
        text += f' "{entry.note}"'
    return text


def level_columns(depth: int) -> list[str]:
    return [f"{LEVEL_PREFIX}{level}" for level in range(1, depth + 1)]


def entry_row(entry: Entry, tasks: Tasks, depth: int) -> dict[str, object]:
    levels = task_levels(entry, tasks)
    seconds = None if entry.end is None else int((entry.end - entry.start).total_seconds())
    row: dict[str, object] = dict(entry.extra)
    row.update(
        {
            "id": entry.id,
            "date": entry.day.isoformat(),
            "start": iso(entry.start),
            "end": iso(entry.end),
            "duration_seconds": "" if seconds is None else seconds,
            "duration_hours": "" if seconds is None else hours_text(seconds),
            "task_id": entry.task_id,
            "note": entry.note,
        }
    )
    for index, column in enumerate(level_columns(depth)):
        row[column] = levels[index] if index < len(levels) else ""
    return row


def entries_depth(entries: Iterable[Entry], tasks: Tasks) -> int:
    return max([len(task_levels(entry, tasks)) for entry in entries] + [1])


def entries_csv(entries: Sequence[Entry], tasks: Tasks, depth: int, extra_columns: Sequence[str] = ()) -> str:
    columns = HEAD_COLUMNS + level_columns(depth) + TAIL_COLUMNS + list(extra_columns)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for entry in sorted(entries, key=lambda item: (item.start, item.id)):
        writer.writerow(entry_row(entry, tasks, depth))
    return buffer.getvalue()


def find_overlaps(
    entries: Iterable[Entry],
    start: datetime,
    end: datetime | None,
    now: datetime,
    exclude_id: int | None = None,
) -> list[Entry]:
    finish = end or max(now, start)
    found = []
    for entry in entries:
        if entry.id == exclude_id:
            continue
        entry_end = entry.end or max(now, entry.start)
        if entry.start < finish and start < entry_end:
            found.append(entry)
    return found


def overlap_error(found: list[Entry], tasks: Tasks, now: datetime) -> TrackerError:
    listed = "; ".join(describe(entry, tasks, now) for entry in found)
    return TrackerError(
        f"This time overlaps {len(found)} entr{'y' if len(found) == 1 else 'ies'}: {listed}. "
        "Change the times, or add --allow-overlap to keep both."
    )


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def atomic_write(path: str, text: str, bom: bool = False) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temp_path)
        raise


class Store:
    def __init__(self, folder: str, clock: Clock):
        self.folder = os.path.abspath(os.path.expanduser(folder))
        self.clock = clock
        self.tasks_path = os.path.join(self.folder, TASKS_FILE)
        self.entries_path = os.path.join(self.folder, ENTRIES_FILE)
        # Columns that people add to the CSV themselves. They are kept as they are.
        self.extra_columns: list[str] = []

    def load_tasks(self) -> Tasks:
        return Tasks.load(self.tasks_path)

    def load_entries(self) -> list[Entry]:
        path = self.entries_path
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                columns = reader.fieldnames or []
                if not columns:
                    return []
                missing = [column for column in REQUIRED_COLUMNS if column not in columns]
                if missing:
                    raise TrackerError(f"{path} has no column {', '.join(missing)}.")
                levels = sorted(
                    (column for column in columns if re.fullmatch(rf"{LEVEL_PREFIX}\d+", column)),
                    key=lambda column: int(column[len(LEVEL_PREFIX) :]),
                )
                known = set(HEAD_COLUMNS) | set(TAIL_COLUMNS) | set(levels)
                self.extra_columns = [column for column in columns if column and column not in known]
                entries: list[Entry] = []
                seen = set()
                for line, row in enumerate(reader, start=2):
                    if not any((value or "").strip() for value in row.values() if isinstance(value, str)):
                        continue
                    entry = self._read_row(row, levels, line)
                    if entry.id in seen:
                        raise TrackerError(
                            f"{path} line {line}: entry id {entry.id} is in the file more than once."
                        )
                    seen.add(entry.id)
                    entries.append(entry)
        except UnicodeDecodeError as exc:
            raise TrackerError(f"{path} is not UTF-8 text.") from exc
        running = [entry.id for entry in entries if entry.running]
        if len(running) > 1:
            print(
                f"Warning: {len(running)} entries have no end time (ids {', '.join(map(str, running))}). "
                "Set an end time with: edit ID --end TIME",
                file=sys.stderr,
            )
        return entries

    def _read_row(self, row: dict[str, str], levels: list[str], line: int) -> Entry:
        where = f"{self.entries_path} line {line}"
        try:
            entry_id = int((row.get("id") or "").strip())
            task_id = int((row.get("task_id") or "").strip())
        except ValueError as exc:
            raise TrackerError(f"{where}: 'id' and 'task_id' must be whole numbers.") from exc
        try:
            start = parse_stored_datetime(row.get("start") or "", self.clock)
            end_text = (row.get("end") or "").strip()
            end = parse_stored_datetime(end_text, self.clock) if end_text else None
        except ValueError as exc:
            raise TrackerError(
                f"{where}: 'start' and 'end' must be ISO 8601 times, such as 2026-01-31T09:00:00+01:00."
            ) from exc
        if end is not None and end <= start:
            raise TrackerError(f"{where}: the end time is not after the start time.")
        names = [(row.get(column) or "").strip() for column in levels]
        while names and not names[-1]:
            names.pop()
        extra = {column: row.get(column) or "" for column in self.extra_columns}
        return Entry(entry_id, task_id, start, end, (row.get("note") or "").strip(), names, extra)

    def save_tasks(self, tasks: Tasks) -> None:
        atomic_write(self.tasks_path, tasks.to_json())

    def save_entries(self, entries: Sequence[Entry], tasks: Tasks) -> None:
        depth = max(tasks.max_depth(), entries_depth(entries, tasks), 1)
        atomic_write(self.entries_path, entries_csv(entries, tasks, depth, self.extra_columns), bom=True)


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


def period_range(name: str, today: date) -> tuple[date | None, date | None]:
    if name == "today":
        return today, today
    if name == "yesterday":
        day = today - timedelta(days=1)
        return day, day
    if name in ("this-week", "last-week"):
        monday = today - timedelta(days=today.weekday())
        if name == "last-week":
            monday -= timedelta(days=7)
        return monday, monday + timedelta(days=6)
    if name in ("this-month", "last-month"):
        first = today.replace(day=1)
        if name == "last-month":
            first = (first - timedelta(days=1)).replace(day=1)
        following = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        return first, following - timedelta(days=1)
    if name in ("this-year", "last-year"):
        year = today.year - (1 if name == "last-year" else 0)
        return date(year, 1, 1), date(year, 12, 31)
    return None, None


def date_range(args: argparse.Namespace, clock: Clock) -> tuple[date | None, date | None]:
    period = getattr(args, "period", None)
    first = getattr(args, "from_date", None)
    last = getattr(args, "to_date", None)
    if period and (first or last):
        raise TrackerError("Use --period, or --from and --to, not both.")
    if period:
        return period_range(period, clock.today())
    start = parse_date(first, clock) if first else None
    end = parse_date(last, clock) if last else None
    if start and end and start > end:
        raise TrackerError("--from is after --to.")
    return start, end


def select_entries(
    entries: Iterable[Entry],
    tasks: Tasks,
    start: date | None,
    end: date | None,
    task_ref: str | None,
) -> list[Entry]:
    allowed = None
    if task_ref:
        allowed = tasks.subtree_ids(tasks.resolve(task_ref)["id"])
    chosen = []
    for entry in entries:
        if start and entry.day < start:
            continue
        if end and entry.day > end:
            continue
        if allowed is not None and entry.task_id not in allowed:
            continue
        chosen.append(entry)
    return sorted(chosen, key=lambda item: (item.start, item.id))


def range_label(start: date | None, end: date | None) -> str:
    if not start and not end:
        return "all time"
    if start == end:
        return start.isoformat()  # type: ignore[union-attr]
    return f"{start.isoformat() if start else 'start'} to {end.isoformat() if end else 'today'}"


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def text_table(columns: list[str], rows: list[list[str]], right: Sequence[str] = ()) -> str:
    widths = [len(column) for column in columns]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))
    lines = []
    for values in [columns] + rows:
        cells = []
        for index, cell in enumerate(values):
            if columns[index] in right:
                cells.append(cell.rjust(widths[index]))
            else:
                cells.append(cell.ljust(widths[index]))
        lines.append("  ".join(cells).rstrip())
    lines.insert(1, "  ".join("-" * width for width in widths))
    return "\n".join(lines)


def markdown_table(columns: list[str], rows: list[list[str]], right: Sequence[str] = ()) -> str:
    def escape(cell: str) -> str:
        return cell.replace("|", "\\|")

    align = ["---:" if column in right else "---" for column in columns]
    lines = ["| " + " | ".join(escape(column) for column in columns) + " |", "| " + " | ".join(align) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(escape(cell) for cell in row) + " |")
    return "\n".join(lines)


def write_output(path: str, text: str, bom: bool = False) -> str:
    target = os.path.abspath(os.path.expanduser(path))
    atomic_write(target, text, bom=bom)
    return target


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    created = []
    if not os.path.exists(store.tasks_path):
        store.save_tasks(tasks)
        created.append(TASKS_FILE)
    if not os.path.exists(store.entries_path):
        store.save_entries(entries, tasks)
        created.append(ENTRIES_FILE)
    print(f"Data folder: {store.folder}")
    print(f"Tasks: {store.tasks_path} ({count(len(tasks.items), 'task', 'tasks')})")
    print(f"Time entries: {store.entries_path} ({count(len(entries), 'entry', 'entries')})")
    print(f"Time zone: {store.clock.now().strftime('%Z %z')} (now {fmt_dt(store.clock.now())})")
    if created:
        print("Created: " + ", ".join(created))


def cmd_task_add(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    parent_id = tasks.resolve(args.parent)["id"] if args.parent else None
    created: list[dict] = []
    current = parent_id
    for part in split_path(args.path):
        child = tasks.child_by_name(current, part)
        if child is None:
            child = tasks.add(part, current)
            created.append(child)
        current = child["id"]
    if not created:
        raise TrackerError(f"The task already exists: #{current} {tasks.display(current)}.")  # type: ignore[arg-type]
    store.save_tasks(tasks)
    for task in created:
        print(f"Created task #{task['id']}: {tasks.display(task['id'])}")


def cmd_task_list(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    if args.format == "json":
        print_json(
            [
                {**task, "path": tasks.path(task["id"]), "depth": len(tasks.path_ids(task["id"]))}
                for task in sorted(tasks.items, key=lambda item: item["id"])
            ]
        )
        return
    if not tasks.items:
        print('No tasks yet. Add one with: task add "Client / Project"')
        return
    width = len(str(max(tasks.by_id)))

    def walk(parent_id: int | None, depth: int) -> None:
        for task in tasks.children(parent_id):
            print(f"#{str(task['id']).ljust(width)}  {'  ' * depth}{task['name'].strip()}")
            walk(task["id"], depth + 1)

    walk(None, 0)


def cmd_task_rename(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    task = tasks.resolve(args.task)
    name = check_task_name(args.name)
    other = tasks.child_by_name(task.get("parent_id"), name)
    if other and other["id"] != task["id"]:
        raise TrackerError(f"The same level already has #{other['id']} {tasks.display(other['id'])}.")
    old = tasks.display(task["id"])
    task["name"] = name
    store.save_tasks(tasks)
    store.save_entries(entries, tasks)
    moved = tasks.subtree_ids(task["id"])
    changed = sum(1 for entry in entries if entry.task_id in moved)
    print(
        f"Renamed task #{task['id']}: {old} -> {tasks.display(task['id'])}. "
        f"Updated {count(changed, 'time entry', 'time entries')}."
    )


def cmd_task_move(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    task = tasks.resolve(args.task)
    new_parent = None
    if not args.root:
        new_parent = tasks.resolve(args.parent)["id"]
        if new_parent in tasks.subtree_ids(task["id"]):
            raise TrackerError("A task can't move inside itself or inside one of its subtasks.")
    other = tasks.child_by_name(new_parent, task["name"])
    if other and other["id"] != task["id"]:
        raise TrackerError(f"The new level already has #{other['id']} {tasks.display(other['id'])}.")
    old = tasks.display(task["id"])
    task["parent_id"] = new_parent
    store.save_tasks(tasks)
    store.save_entries(entries, tasks)
    print(f"Moved task #{task['id']}: {old} -> {tasks.display(task['id'])}.")


def cmd_task_delete(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    task = tasks.resolve(args.task)
    children = tasks.children(task["id"])
    if children:
        raise TrackerError(
            f"#{task['id']} {tasks.display(task['id'])} has {count(len(children), 'subtask', 'subtasks')}. "
            "Delete or move them first."
        )
    used = [entry for entry in entries if entry.task_id == task["id"]]
    if used:
        raise TrackerError(
            f"#{task['id']} {tasks.display(task['id'])} has "
            f"{count(len(used), 'time entry', 'time entries')}. "
            "Move them with: edit ID --task OTHER, or delete them first."
        )
    label = tasks.display(task["id"])
    tasks.remove(task["id"])
    store.save_tasks(tasks)
    print(f"Deleted task #{task['id']}: {label}.")


def cmd_start(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    task = tasks.resolve(args.task)
    now = clock.now()
    start = parse_datetime(args.at, clock) if args.at else now
    if start > now + FUTURE_TOLERANCE:
        raise TrackerError("A timer can't start in the future.")
    stopped = []
    for entry in sorted((item for item in entries if item.running), key=lambda item: item.start):
        if start <= entry.start:
            raise TrackerError(
                f"Timer #{entry.id} started at {fmt_dt(entry.start)}, not before {fmt_dt(start)}. "
                "Stop it first, or start the new timer later."
            )
        entry.end = start
        stopped.append(entry)
    overlaps = find_overlaps(entries, start, None, now)
    if overlaps and not args.allow_overlap:
        raise overlap_error(overlaps, tasks, now)
    new = Entry(
        max((item.id for item in entries), default=0) + 1, task["id"], start, None, (args.note or "").strip()
    )
    entries.append(new)
    store.save_entries(entries, tasks)
    for entry in stopped:
        print(f"Stopped timer {describe(entry, tasks, now)}")
    print(f"Started timer #{new.id} on {tasks.display(task['id'])} at {fmt_dt(start)}.")


def cmd_stop(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    running = sorted((entry for entry in entries if entry.running), key=lambda entry: entry.start)
    if not running:
        raise TrackerError("No timer is running.")
    entry = running[-1]
    now = clock.now()
    end = parse_datetime(args.at, clock) if args.at else now
    if end <= entry.start:
        raise TrackerError(
            f"Timer #{entry.id} started at {iso(entry.start)}. The stop time must be after the start time."
        )
    if end > now + FUTURE_TOLERANCE:
        raise TrackerError("A timer can't stop in the future.")
    entry.end = end
    if args.note is not None:
        entry.note = args.note.strip()
    store.save_entries(entries, tasks)
    print(f"Stopped timer {describe(entry, tasks, now)}")


def cmd_status(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    now = clock.now()
    running = sorted((entry for entry in entries if entry.running), key=lambda entry: entry.start)
    today = [entry for entry in entries if entry.day == now.date()]
    today_seconds = sum(entry.seconds(now) for entry in today)
    if args.format == "json":
        print_json(
            {
                "now": iso(now),
                "running": [
                    {
                        "id": entry.id,
                        "task_id": entry.task_id,
                        "task_path": task_levels(entry, tasks),
                        "start": iso(entry.start),
                        "elapsed_seconds": entry.seconds(now),
                        "note": entry.note,
                    }
                    for entry in running
                ],
                "today": {"date": now.date().isoformat(), "seconds": today_seconds, "entries": len(today)},
            }
        )
        return
    if running:
        for entry in running:
            print(f"Running: {describe(entry, tasks, now)}")
    else:
        print("No timer is running.")
    print(
        f"Today ({now.date().isoformat()}): {fmt_duration(today_seconds)} "
        f"in {count(len(today), 'entry', 'entries')}."
    )


def cmd_add(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    task = tasks.resolve(args.task)
    now = clock.now()
    if args.start and args.date:
        raise TrackerError("Give --start or --date, not both.")
    if args.start:
        start = parse_datetime(args.start, clock)
        if args.end:
            end = parse_datetime(args.end, clock, base_date=start.date())
        elif args.duration:
            end = start + timedelta(seconds=parse_duration(args.duration))
        else:
            raise TrackerError("Give --end or --duration with --start.")
    elif args.date:
        if not args.duration or args.end:
            raise TrackerError("With --date, give --duration (and no --end).")
        day = parse_date(args.date, clock)
        ends = [entry.end for entry in entries if entry.end and entry.day == day]
        start = max(ends) if ends else clock.attach(datetime.combine(day, DEFAULT_DAY_START))
        end = start + timedelta(seconds=parse_duration(args.duration))
    else:
        raise TrackerError("Give --start with --end or --duration, or --date with --duration.")
    if end <= start:
        raise TrackerError(
            "The end time must be after the start time. For an entry past midnight, give the end date too."
        )
    overlaps = find_overlaps(entries, start, end, now)
    if overlaps and not args.allow_overlap:
        raise overlap_error(overlaps, tasks, now)
    new = Entry(
        max((item.id for item in entries), default=0) + 1, task["id"], start, end, (args.note or "").strip()
    )
    entries.append(new)
    store.save_entries(entries, tasks)
    print(f"Added entry {describe(new, tasks, now)}")
    if end > now + FUTURE_TOLERANCE:
        print("Note: this entry ends in the future.")


def find_entry(entries: list[Entry], entry_id: str) -> Entry:
    try:
        wanted = int(entry_id.strip().lstrip("#"))
    except ValueError as exc:
        raise TrackerError(f"'{entry_id}' is not an entry id.") from exc
    for entry in entries:
        if entry.id == wanted:
            return entry
    raise TrackerError(f"There is no time entry with id {wanted}.")


def cmd_edit(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    entry = find_entry(entries, args.id)
    now = clock.now()
    before = describe(entry, tasks, now)
    if args.task:
        entry.task_id = tasks.resolve(args.task)["id"]
        entry.levels = []
    if args.start:
        entry.start = parse_datetime(args.start, clock, base_date=entry.start.date())
    if args.end:
        entry.end = parse_datetime(args.end, clock, base_date=entry.start.date())
    if args.duration:
        entry.end = entry.start + timedelta(seconds=parse_duration(args.duration))
    if args.note is not None:
        entry.note = args.note.strip()
    if entry.end is not None and entry.end <= entry.start:
        raise TrackerError("The end time must be after the start time.")
    if entry.end is None and entry.start > now + FUTURE_TOLERANCE:
        raise TrackerError("A running timer can't start in the future.")
    overlaps = find_overlaps(entries, entry.start, entry.end, now, exclude_id=entry.id)
    if overlaps and not args.allow_overlap:
        raise overlap_error(overlaps, tasks, now)
    store.save_entries(entries, tasks)
    print(f"Before: {before}")
    print(f"After:  {describe(entry, tasks, now)}")


def cmd_delete(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    entry = find_entry(entries, args.id)
    entries.remove(entry)
    store.save_entries(entries, tasks)
    print(f"Deleted entry {describe(entry, tasks, store.clock.now())}")


def cmd_entries(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    start, end = date_range(args, clock)
    chosen = select_entries(entries, tasks, start, end, args.task)
    now = clock.now()
    note = ""
    limit = args.limit
    if limit is None and not start and not end and len(chosen) > DEFAULT_LIST_LIMIT:
        limit = DEFAULT_LIST_LIMIT
    if limit is not None and len(chosen) > limit:
        note = f"Showing the last {limit} of {len(chosen)} entries. Use --limit or a date range to see more."
        chosen = chosen[-limit:] if limit > 0 else []
    if args.format == "json":
        print_json(
            [
                {
                    "id": entry.id,
                    "date": entry.day.isoformat(),
                    "start": iso(entry.start),
                    "end": iso(entry.end) or None,
                    "duration_seconds": entry.seconds(now),
                    "running": entry.running,
                    "task_id": entry.task_id,
                    "task_path": task_levels(entry, tasks),
                    "note": entry.note,
                }
                for entry in chosen
            ]
        )
        return
    if args.format == "csv":
        sys.stdout.write(entries_csv(chosen, tasks, entries_depth(chosen, tasks), store.extra_columns))
        return
    if not chosen:
        print(f"No time entries for {range_label(start, end)}.")
        return
    for entry in chosen:
        print(describe(entry, tasks, now))
    total = sum(entry.seconds(now) for entry in chosen)
    print(
        f"Total: {fmt_duration(total)} ({hours_text(total)} h) in {count(len(chosen), 'entry', 'entries')}."
    )
    if note:
        print(note)


def week_key(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def cmd_report(args: argparse.Namespace, store: Store) -> None:
    clock = store.clock
    tasks = store.load_tasks()
    entries = store.load_entries()
    start, end = date_range(args, clock)
    chosen = select_entries(entries, tasks, start, end, args.task)
    now = clock.now()

    groups = [group.strip().lower() for group in args.group_by.split(",") if group.strip()]
    if not groups:
        groups = ["task"]
    for group in groups:
        if group not in ("task",) + TIME_GROUPS:
            raise TrackerError(f"Can't group by '{group}'. Use task, date, week or month.")
    if len(set(groups)) != len(groups):
        raise TrackerError("Each --group-by value can be given only once.")
    depth = args.depth if args.depth is not None else entries_depth(chosen, tasks)
    if depth < 1:
        raise TrackerError("--depth must be 1 or more.")

    key_columns: list[str] = []
    for group in groups:
        key_columns.extend(level_columns(depth) if group == "task" else [group])

    totals: dict[tuple[str, ...], list[int]] = {}
    for entry in chosen:
        key: list[str] = []
        for group in groups:
            if group == "task":
                levels = task_levels(entry, tasks)[:depth]
                key.extend(levels + [""] * (depth - len(levels)))
            elif group == "date":
                key.append(entry.day.isoformat())
            elif group == "week":
                key.append(week_key(entry.day))
            else:
                key.append(entry.day.strftime("%Y-%m"))
        bucket = totals.setdefault(tuple(key), [0, 0])
        bucket[0] += entry.seconds(now)
        bucket[1] += 1

    total_seconds = sum(bucket[0] for bucket in totals.values())
    time_first = groups[0] in TIME_GROUPS
    if time_first:
        ordered = sorted(totals.items(), key=lambda item: (item[0][0], -item[1][0], item[0]))
    else:
        ordered = sorted(totals.items(), key=lambda item: (-item[1][0], item[0]))

    def share(seconds: int) -> float:
        return round(seconds * 100 / total_seconds, 1) if total_seconds else 0.0

    running = [entry.id for entry in chosen if entry.running]
    rows = [
        {
            **dict(zip(key_columns, key)),
            "hours": round(bucket[0] / 3600, 2),
            "seconds": bucket[0],
            "entries": bucket[1],
            "share_percent": share(bucket[0]),
        }
        for key, bucket in ordered
    ]

    if args.format == "json":
        text = (
            json.dumps(
                {
                    "from": start.isoformat() if start else None,
                    "to": end.isoformat() if end else None,
                    "task": tasks.display(tasks.resolve(args.task)["id"]) if args.task else None,
                    "group_by": groups,
                    "depth": depth,
                    "generated_at": iso(now),
                    "running_timer_ids": running,
                    "total_seconds": total_seconds,
                    "total_hours": round(total_seconds / 3600, 2),
                    "entries": len(chosen),
                    "rows": rows,
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )
    elif args.format == "csv":
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer,
            fieldnames=key_columns + ["hours", "seconds", "entries", "share_percent"],
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "hours": f"{row['hours']:.2f}"})
        text = buffer.getvalue()
    else:
        columns = key_columns + ["time", "hours", "entries", "share"]
        table_rows = [
            [str(row[column]) for column in key_columns]
            + [
                fmt_duration(int(row["seconds"])),
                f"{row['hours']:.2f}",
                str(row["entries"]),
                f"{row['share_percent']:.1f}%",
            ]
            for row in rows
        ]
        table_rows.append(
            ["Total"]
            + [""] * (len(key_columns) - 1)
            + [
                fmt_duration(total_seconds),
                hours_text(total_seconds),
                str(len(chosen)),
                "100.0%" if total_seconds else "0.0%",
            ]
        )
        right = ("time", "hours", "entries", "share")
        title = f"Time report: {range_label(start, end)}"
        if args.task:
            title += f", task {tasks.display(tasks.resolve(args.task)['id'])}"
        title += f", grouped by {', '.join(groups)}"
        if "task" in groups:
            title += f" (depth {depth})"
        table = (
            markdown_table(columns, table_rows, right)
            if args.format == "markdown"
            else text_table(columns, table_rows, right)
        )
        lines = [title, "", table]
        if running:
            lines += ["", f"Includes running timer #{running[0]} up to now ({fmt_dt(now)})."]
        text = "\n".join(lines) + "\n"

    if not chosen and args.format in ("table", "markdown"):
        text = f"No time entries for {range_label(start, end)}.\n"

    if args.output:
        target = write_output(args.output, text, bom=args.format == "csv")
        print(f"Saved the report to {target}")
        print(
            f"Total: {fmt_duration(total_seconds)} ({hours_text(total_seconds)} h) "
            f"in {count(len(chosen), 'entry', 'entries')}, {count(len(rows), 'row', 'rows')}."
        )
    else:
        sys.stdout.write(text)


def cmd_sync(args: argparse.Namespace, store: Store) -> None:
    tasks = store.load_tasks()
    entries = store.load_entries()
    store.save_entries(entries, tasks)
    print(
        f"Rewrote {store.entries_path} with the current task names "
        f"({count(len(entries), 'entry', 'entries')})."
    )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def add_range_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--period", choices=PERIODS, help="a named date range")
    parser.add_argument(
        "--from", dest="from_date", metavar="DATE", help="first day, YYYY-MM-DD, today or yesterday"
    )
    parser.add_argument("--to", dest="to_date", metavar="DATE", help="last day (included)")
    parser.add_argument("--task", help="only this task and its subtasks (id, path or name)")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dir",
        default=argparse.SUPPRESS,
        help=f"data folder (default: ${DIR_ENV}, else {DEFAULT_DIR})",
    )
    common.add_argument(
        "--tz",
        default=argparse.SUPPRESS,
        help=f"time zone such as Europe/Warsaw or +01:00 (default: ${TZ_ENV}, else the computer's zone)",
    )

    parser = argparse.ArgumentParser(
        prog="time_tracker.py",
        description="Track your own time in tasks.json and time-entries.csv. No network access.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    commands.required = True

    sub = commands.add_parser("init", parents=[common], help="create the data files and show where they are")
    sub.set_defaults(func=cmd_init)

    task = commands.add_parser("task", parents=[common], help="add, list, rename, move or delete tasks")
    task_commands = task.add_subparsers(dest="task_command", metavar="ACTION")
    task_commands.required = True

    sub = task_commands.add_parser(
        "add", parents=[common], help="add a task; 'A / B / C' adds missing levels"
    )
    sub.add_argument("path", help="task name, or a path such as 'Client A / Website / Design'")
    sub.add_argument("--parent", help="add the path under this task (id, path or name)")
    sub.set_defaults(func=cmd_task_add)

    sub = task_commands.add_parser("list", parents=[common], help="show the task tree")
    sub.add_argument("--format", choices=("tree", "json"), default="tree")
    sub.set_defaults(func=cmd_task_list)

    sub = task_commands.add_parser("rename", parents=[common], help="rename a task")
    sub.add_argument("task", help="id, path or name")
    sub.add_argument("name", help="new name")
    sub.set_defaults(func=cmd_task_rename)

    sub = task_commands.add_parser("move", parents=[common], help="move a task under another task")
    sub.add_argument("task", help="id, path or name")
    where = sub.add_mutually_exclusive_group(required=True)
    where.add_argument("--parent", help="new parent task")
    where.add_argument("--root", action="store_true", help="make it a top-level task")
    sub.set_defaults(func=cmd_task_move)

    sub = task_commands.add_parser(
        "delete", parents=[common], help="delete a task with no subtasks and no entries"
    )
    sub.add_argument("task", help="id, path or name")
    sub.set_defaults(func=cmd_task_delete)

    sub = commands.add_parser("start", parents=[common], help="start a timer (stops a running one)")
    sub.add_argument("task", help="id, path or name")
    sub.add_argument("--at", help="start time (default: now)")
    sub.add_argument("--note", help="note for the entry")
    sub.add_argument("--allow-overlap", action="store_true", help="keep the entry even if it overlaps others")
    sub.set_defaults(func=cmd_start)

    sub = commands.add_parser("stop", parents=[common], help="stop the running timer")
    sub.add_argument("--at", help="stop time (default: now)")
    sub.add_argument("--note", help="set the note of the entry")
    sub.set_defaults(func=cmd_stop)

    sub = commands.add_parser("status", parents=[common], help="show the running timer and today's total")
    sub.add_argument("--format", choices=("text", "json"), default="text")
    sub.set_defaults(func=cmd_status)

    sub = commands.add_parser("add", parents=[common], help="add a finished time entry")
    sub.add_argument("task", help="id, path or name")
    sub.add_argument("--start", help="start time")
    finish = sub.add_mutually_exclusive_group()
    finish.add_argument("--end", help="end time")
    finish.add_argument("--duration", help="length, such as 1h30m, 90m, 1.5h or 1:30")
    sub.add_argument(
        "--date",
        help="day for an entry with only a duration; it goes after the day's last entry, or at 09:00",
    )
    sub.add_argument("--note", help="note for the entry")
    sub.add_argument("--allow-overlap", action="store_true", help="keep the entry even if it overlaps others")
    sub.set_defaults(func=cmd_add)

    sub = commands.add_parser("edit", parents=[common], help="change a time entry")
    sub.add_argument("id", help="entry id")
    sub.add_argument("--task", help="move the entry to this task")
    sub.add_argument("--start", help="new start time")
    finish = sub.add_mutually_exclusive_group()
    finish.add_argument("--end", help="new end time")
    finish.add_argument("--duration", help="new length from the start time")
    sub.add_argument("--note", help='new note (use "" to clear it)')
    sub.add_argument("--allow-overlap", action="store_true", help="keep the entry even if it overlaps others")
    sub.set_defaults(func=cmd_edit)

    sub = commands.add_parser("delete", parents=[common], help="delete a time entry")
    sub.add_argument("id", help="entry id")
    sub.set_defaults(func=cmd_delete)

    sub = commands.add_parser("entries", parents=[common], help="list time entries")
    add_range_options(sub)
    sub.add_argument("--format", choices=("table", "csv", "json"), default="table")
    sub.add_argument("--limit", type=int, help="show only the last N entries")
    sub.set_defaults(func=cmd_entries)

    sub = commands.add_parser("report", parents=[common], help="total time by task, date, week or month")
    add_range_options(sub)
    sub.add_argument(
        "--group-by", default="task", help="comma list of task, date, week, month (default: task)"
    )
    sub.add_argument("--depth", type=int, help="task levels to show, such as 1 for top-level tasks only")
    sub.add_argument("--format", choices=("table", "markdown", "csv", "json"), default="table")
    sub.add_argument("--output", help="save the report to this file instead of printing it")
    sub.set_defaults(func=cmd_report)

    sub = commands.add_parser(
        "sync", parents=[common], help="rewrite task names in the CSV after a hand edit of tasks.json"
    )
    sub.set_defaults(func=cmd_sync)

    return parser


def main(argv: Sequence[str] | None = None, now: datetime | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            with contextlib.suppress(ValueError, OSError):
                reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        clock = Clock(getattr(args, "tz", None) or os.environ.get(TZ_ENV) or None, now=now)
        folder = getattr(args, "dir", None) or os.environ.get(DIR_ENV) or DEFAULT_DIR
        args.func(args, Store(folder, clock))
        return 0
    except TrackerError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except PermissionError as exc:
        print(
            f"Error: can't write {exc.filename or 'a data file'}. If the file is open in another app, "
            "such as Excel, close it and try again.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
