"""Tests for skills/time-tracker/scripts/time_tracker.py.

Run from the repository root:

    python3 -m unittest discover -s tests -v
"""

import contextlib
import csv
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "skills", "time-tracker", "scripts", "time_tracker.py")

spec = importlib.util.spec_from_file_location("time_tracker", SCRIPT)
tt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tt)

try:
    from zoneinfo import ZoneInfo

    ZoneInfo("Europe/Warsaw")
    HAS_TZDATA = True
except Exception:  # no time zone data, as on Windows without the tzdata package
    HAS_TZDATA = False

# Warsaw is UTC+01:00 in December, so the tests give the same results with
# the IANA zone and with the fixed offset.
ZONE = "Europe/Warsaw" if HAS_TZDATA else "+01:00"
NOW = datetime(2026, 12, 11, 15, 0, 0, tzinfo=timezone(timedelta(hours=1)))


class TrackerTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="stt-test-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.now = NOW

    def run_cli(self, *args, ok=True, now=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tt.main(["--dir", self.folder, "--tz", ZONE, *args], now=now or self.now)
        if ok:
            self.assertEqual(code, 0, f"{args} failed: {err.getvalue()}")
        else:
            self.assertEqual(code, 1, f"{args} should fail, output: {out.getvalue()}")
        return out.getvalue(), err.getvalue()

    def rows(self):
        path = os.path.join(self.folder, tt.ENTRIES_FILE)
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def header(self):
        path = os.path.join(self.folder, tt.ENTRIES_FILE)
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return next(csv.reader(handle))

    def tasks(self):
        with open(os.path.join(self.folder, tt.TASKS_FILE), encoding="utf-8") as handle:
            return json.load(handle)

    def seed(self):
        self.run_cli("task", "add", "Client A / Website / Design")
        self.run_cli("task", "add", "Client A / Website / Backend")
        self.run_cli("task", "add", "Internal / Admin")


class TaskTests(TrackerTestCase):
    def test_add_path_creates_missing_levels(self):
        out, _ = self.run_cli("task", "add", "Client A / Website / Design")
        self.assertIn("Created task #3: Client A / Website / Design", out)
        self.assertEqual(
            self.tasks(),
            [
                {"id": 1, "name": "Client A", "parent_id": None},
                {"id": 2, "name": "Website", "parent_id": 1},
                {"id": 3, "name": "Design", "parent_id": 2},
            ],
        )
        out, _ = self.run_cli("task", "add", "client a / website / Backend")
        self.assertIn("Created task #4: Client A / Website / Backend", out)
        _, err = self.run_cli("task", "add", "Client A / Website", ok=False)
        self.assertIn("already exists", err)

    def test_add_with_parent(self):
        self.run_cli("task", "add", "Client A")
        out, _ = self.run_cli("task", "add", "Support", "--parent", "Client A")
        self.assertIn("Client A / Support", out)

    def test_resolve_by_id_path_tail_and_name(self):
        self.seed()
        tasks = tt.Tasks.load(os.path.join(self.folder, tt.TASKS_FILE))
        self.assertEqual(tasks.resolve("3")["name"], "Design")
        self.assertEqual(tasks.resolve("#4")["name"], "Backend")
        self.assertEqual(tasks.resolve("Client A / Website / Design")["id"], 3)
        self.assertEqual(tasks.resolve("website/backend")["id"], 4)
        self.assertEqual(tasks.resolve("admin")["id"], 6)
        with self.assertRaises(tt.TrackerError) as caught:
            tasks.resolve("Desing")
        self.assertIn("Close matches: #3 Client A / Website / Design", str(caught.exception))
        with self.assertRaises(tt.TrackerError):
            tasks.resolve("#99")

    def test_ambiguous_name(self):
        self.run_cli("task", "add", "Client A / Meetings")
        self.run_cli("task", "add", "Client B / Meetings")
        _, err = self.run_cli("start", "Meetings", ok=False)
        self.assertIn("more than one task", err)
        self.run_cli("start", "Client B / Meetings")

    def test_names_cannot_hold_separator(self):
        self.run_cli("task", "add", "Client A")
        _, err = self.run_cli("task", "rename", "Client A", "A/B", ok=False)
        self.assertIn("can't contain '/'", err)

    def test_rename_and_move_update_csv(self):
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-10 09:00", "--end", "10:00")
        self.run_cli("add", "Admin", "--start", "2026-12-10 10:00", "--end", "11:00")
        self.run_cli("task", "rename", "Website", "Web site")
        self.assertEqual(
            [(row["task_level_1"], row["task_level_2"], row["task_level_3"]) for row in self.rows()],
            [("Client A", "Web site", "Design"), ("Internal", "Admin", "")],
        )
        self.run_cli("task", "move", "Admin", "--parent", "Client A")
        self.assertEqual(self.rows()[1]["task_level_1"], "Client A")
        self.assertEqual(self.rows()[1]["task_level_2"], "Admin")
        _, err = self.run_cli("task", "move", "Client A", "--parent", "Design", ok=False)
        self.assertIn("inside itself", err)
        self.run_cli("task", "move", "Design", "--root")
        self.assertEqual(self.rows()[0]["task_level_1"], "Design")

    def test_delete_rules(self):
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-10 09:00", "--end", "10:00")
        _, err = self.run_cli("task", "delete", "Website", ok=False)
        self.assertIn("2 subtasks", err)
        _, err = self.run_cli("task", "delete", "Design", ok=False)
        self.assertIn("1 time entry", err)
        out, _ = self.run_cli("task", "delete", "Backend")
        self.assertIn("Deleted task #4", out)
        self.assertNotIn(4, [task["id"] for task in self.tasks()])

    def test_list_tree_and_json(self):
        self.seed()
        out, _ = self.run_cli("task", "list")
        self.assertEqual(out.splitlines()[0].split(), ["#1", "Client", "A"])
        out, _ = self.run_cli("task", "list", "--format", "json")
        data = json.loads(out)
        self.assertEqual(data[2]["path"], ["Client A", "Website", "Design"])
        self.assertEqual(data[2]["depth"], 3)

    def test_keeps_unknown_task_fields(self):
        path = os.path.join(self.folder, tt.TASKS_FILE)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([{"id": 7, "name": "Client", "parent_id": None, "color": "blue"}], handle)
        self.run_cli("task", "add", "Client / Ops")
        self.assertEqual(self.tasks()[0]["color"], "blue")
        self.assertEqual(self.tasks()[1], {"id": 8, "name": "Ops", "parent_id": 7})

    def test_bad_task_files(self):
        path = os.path.join(self.folder, tt.TASKS_FILE)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        _, err = self.run_cli("task", "list", ok=False)
        self.assertIn("is not valid JSON", err)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(
                [{"id": 1, "name": "A", "parent_id": 2}, {"id": 2, "name": "B", "parent_id": 1}], handle
            )
        _, err = self.run_cli("task", "list", ok=False)
        self.assertIn("loop", err)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump([{"id": 1, "name": "A", "parent_id": 5}], handle)
        _, err = self.run_cli("task", "list", ok=False)
        self.assertIn("no task with that id", err)


class TimerTests(TrackerTestCase):
    def test_start_status_stop(self):
        self.seed()
        out, _ = self.run_cli("start", "Design", "--at", "14:00", "--note", "Hero")
        self.assertIn("Started timer #1 on Client A / Website / Design at 2026-12-11 14:00", out)
        row = self.rows()[0]
        self.assertEqual(row["start"], "2026-12-11T14:00:00+01:00")
        self.assertEqual(row["end"], "")
        self.assertEqual(row["duration_seconds"], "")
        out, _ = self.run_cli("status")
        self.assertIn("Running: #1 2026-12-11 14:00-now (running, 1h 00m)", out)
        status = json.loads(self.run_cli("status", "--format", "json")[0])
        self.assertEqual(status["running"][0]["elapsed_seconds"], 3600)
        self.assertEqual(status["today"]["seconds"], 3600)
        out, _ = self.run_cli("stop")
        self.assertIn("(1h 00m)", out)
        row = self.rows()[0]
        self.assertEqual(row["end"], "2026-12-11T15:00:00+01:00")
        self.assertEqual(row["duration_seconds"], "3600")
        self.assertEqual(row["duration_hours"], "1.00")
        self.assertEqual(row["note"], "Hero")
        _, err = self.run_cli("stop", ok=False)
        self.assertIn("No timer is running", err)

    def test_start_stops_running_timer(self):
        self.seed()
        self.run_cli("start", "Design", "--at", "13:00")
        out, _ = self.run_cli("start", "Admin", "--at", "14:15")
        self.assertIn("Stopped timer #1 2026-12-11 13:00-14:15 (1h 15m)", out)
        self.assertIn("Started timer #2 on Internal / Admin", out)
        rows = self.rows()
        self.assertEqual(rows[0]["end"], "2026-12-11T14:15:00+01:00")
        self.assertEqual(rows[1]["end"], "")
        _, err = self.run_cli("start", "Design", "--at", "14:00", ok=False)
        self.assertIn("Stop it first", err)

    def test_timer_rules(self):
        self.seed()
        _, err = self.run_cli("start", "Design", "--at", "16:00", ok=False)
        self.assertIn("future", err)
        self.run_cli("start", "Design", "--at", "14:00")
        _, err = self.run_cli("stop", "--at", "13:00", ok=False)
        self.assertIn("must be after the start time", err)
        _, err = self.run_cli("stop", "--at", "15:30", ok=False)
        self.assertIn("future", err)
        self.run_cli("stop", "--at", "14:30", "--note", "short")
        self.assertEqual(self.rows()[0]["note"], "short")

    def test_start_in_past_checks_overlap(self):
        self.seed()
        self.run_cli("add", "Admin", "--start", "13:00", "--end", "14:00")
        _, err = self.run_cli("start", "Design", "--at", "13:30", ok=False)
        self.assertIn("overlaps 1 entry", err)
        self.run_cli("start", "Design", "--at", "14:00")


class EntryTests(TrackerTestCase):
    def test_add_forms(self):
        self.seed()
        out, _ = self.run_cli(
            "add", "Design", "--start", "2026-12-10 09:00", "--end", "10:30", "--note", "Hero"
        )
        self.assertIn("Added entry #1 2026-12-10 09:00-10:30 (1h 30m)", out)
        out, _ = self.run_cli("add", "Backend", "--start", "2026-12-10T10:30:00+01:00", "--duration", "1h15m")
        self.assertIn("10:30-11:45 (1h 15m)", out)
        out, _ = self.run_cli("add", "Admin", "--date", "2026-12-10", "--duration", "30m")
        self.assertIn("11:45-12:15 (0h 30m)", out)
        out, _ = self.run_cli("add", "Admin", "--date", "yesterday", "--duration", "0.5h", "--allow-overlap")
        self.assertIn("12:15-12:45", out)
        out, _ = self.run_cli("add", "Admin", "--date", "2026-12-09", "--duration", "1:30")
        self.assertIn("2026-12-09 09:00-10:30 (1h 30m)", out)
        _, err = self.run_cli("add", "Admin", "--start", "2026-12-08 10:00", "--end", "09:00", ok=False)
        self.assertIn("must be after the start time", err)
        _, err = self.run_cli("add", "Admin", "--start", "2026-12-08", "--end", "09:00", ok=False)
        self.assertIn("no time", err)
        _, err = self.run_cli("add", "Admin", "--date", "2026-12-08", ok=False)
        self.assertIn("--duration", err)
        _, err = self.run_cli(
            "add",
            "Admin",
            "--start",
            "2026-12-08 10:00",
            "--date",
            "2026-12-08",
            "--duration",
            "1h",
            ok=False,
        )
        self.assertIn("not both", err)
        _, err = self.run_cli("add", "Admin", "--start", "2026-12-08 10:00", "--duration", "90", ok=False)
        self.assertIn("1h30m", err)

    def test_utc_input_is_stored_in_local_zone(self):
        self.seed()
        self.run_cli("add", "Admin", "--start", "2026-12-10T08:00:00Z", "--end", "2026-12-10T09:00:00Z")
        row = self.rows()[0]
        self.assertEqual(row["start"], "2026-12-10T09:00:00+01:00")
        self.assertEqual(row["date"], "2026-12-10")

    def test_overlap_with_running_timer(self):
        self.seed()
        self.run_cli("start", "Design", "--at", "14:00")
        _, err = self.run_cli("add", "Admin", "--start", "14:30", "--end", "14:45", ok=False)
        self.assertIn("running", err)
        self.run_cli("add", "Admin", "--start", "14:30", "--end", "14:45", "--allow-overlap")
        self.assertEqual(len(self.rows()), 2)

    def test_edit_and_delete(self):
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-10 09:00", "--end", "10:00")
        self.run_cli("add", "Design", "--start", "2026-12-10 11:00", "--end", "12:00")
        out, _ = self.run_cli("edit", "1", "--task", "Admin", "--end", "10:30", "--note", "Fixed")
        self.assertIn('After:  #1 2026-12-10 09:00-10:30 (1h 30m) Internal / Admin "Fixed"', out)
        _, err = self.run_cli("edit", "1", "--end", "11:30", ok=False)
        self.assertIn("overlaps", err)
        self.run_cli("edit", "2", "--duration", "15m")
        self.assertEqual(self.rows()[1]["end"], "2026-12-10T11:15:00+01:00")
        self.run_cli("edit", "1", "--note", "")
        self.assertEqual(self.rows()[0]["note"], "")
        out, _ = self.run_cli("delete", "#1")
        self.assertIn("Deleted entry #1", out)
        self.assertEqual([row["id"] for row in self.rows()], ["2"])
        _, err = self.run_cli("delete", "1", ok=False)
        self.assertIn("no time entry with id 1", err)

    def test_entries_list_filters_and_formats(self):
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-01 09:00", "--end", "10:00")
        self.run_cli("add", "Admin", "--start", "2026-12-10 09:00", "--end", "10:00")
        self.run_cli("add", "Backend", "--start", "2026-12-11 09:00", "--end", "11:00")
        out, _ = self.run_cli("entries", "--period", "this-week")
        self.assertNotIn("2026-12-01", out)
        self.assertIn("Total: 3h 00m (3.00 h) in 2 entries.", out)
        out, _ = self.run_cli("entries", "--task", "Client A", "--format", "json")
        self.assertEqual([item["id"] for item in json.loads(out)], [1, 3])
        out, _ = self.run_cli("entries", "--from", "2026-12-10", "--to", "2026-12-10", "--format", "csv")
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("id,date,start,end"))
        self.assertEqual(len(lines), 2)
        out, _ = self.run_cli("entries", "--limit", "1")
        self.assertIn("Showing the last 1 of 3", out)
        _, err = self.run_cli("entries", "--period", "today", "--from", "2026-12-01", ok=False)
        self.assertIn("not both", err)


class CsvFileTests(TrackerTestCase):
    def test_columns_bom_and_levels(self):
        self.seed()
        self.run_cli(
            "add", "Design", "--start", "2026-12-10 09:00", "--end", "10:00", "--note", 'Zażółć, "quoted"'
        )
        path = os.path.join(self.folder, tt.ENTRIES_FILE)
        with open(path, "rb") as handle:
            self.assertTrue(handle.read().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(
            self.header(),
            [
                "id",
                "date",
                "start",
                "end",
                "duration_seconds",
                "duration_hours",
                "task_id",
                "task_level_1",
                "task_level_2",
                "task_level_3",
                "note",
            ],
        )
        self.assertEqual(self.rows()[0]["note"], 'Zażółć, "quoted"')
        self.run_cli("task", "add", "Client A / Website / Design / Icons")
        self.run_cli("add", "Icons", "--start", "2026-12-10 10:00", "--end", "11:00")
        self.assertIn("task_level_4", self.header())
        self.assertEqual(self.rows()[1]["task_level_4"], "Icons")

    def test_keeps_extra_columns_and_missing_task_names(self):
        self.seed()
        path = os.path.join(self.folder, tt.ENTRIES_FILE)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(
                "id,date,start,end,duration_seconds,duration_hours,task_id,task_level_1,task_level_2,note,billable\n"
                "1,2026-12-10,2026-12-10T09:00:00+01:00,2026-12-10T10:00:00+01:00,"
                "3600,1.00,99,Old client,Old project,,yes\n"
            )
        self.run_cli("add", "Admin", "--start", "2026-12-10 10:00", "--end", "11:00")
        rows = self.rows()
        self.assertEqual(rows[0]["billable"], "yes")
        self.assertEqual(rows[1]["billable"], "")
        self.assertEqual((rows[0]["task_level_1"], rows[0]["task_level_2"]), ("Old client", "Old project"))
        out, _ = self.run_cli("report", "--depth", "1")
        self.assertIn("Old client", out)

    def test_hand_edited_rows(self):
        self.seed()
        path = os.path.join(self.folder, tt.ENTRIES_FILE)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write("id,task_id,start,end\n1,3,2026-12-10 09:00,2026-12-10 09:45\n\n")
        out, _ = self.run_cli("entries")
        self.assertIn("#1 2026-12-10 09:00-09:45 (0h 45m) Client A / Website / Design", out)
        self.run_cli("sync")
        self.assertEqual(self.rows()[0]["start"], "2026-12-10T09:00:00+01:00")
        self.assertEqual(self.rows()[0]["task_level_3"], "Design")
        with open(path, "a", encoding="utf-8", newline="") as handle:
            handle.write("2,3,yesterday,\n")
        _, err = self.run_cli("entries", ok=False)
        self.assertIn("line 3", err)

    def test_sync_after_hand_edit_of_tasks(self):
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-10 09:00", "--end", "10:00")
        tasks = self.tasks()
        tasks[0]["name"] = "Client Alpha"
        with open(os.path.join(self.folder, tt.TASKS_FILE), "w", encoding="utf-8") as handle:
            json.dump(tasks, handle)
        self.run_cli("sync")
        self.assertEqual(self.rows()[0]["task_level_1"], "Client Alpha")


class ReportTests(TrackerTestCase):
    def setUp(self):
        super().setUp()
        self.seed()
        self.run_cli("add", "Design", "--start", "2026-12-07 09:00", "--end", "11:00")
        self.run_cli("add", "Backend", "--start", "2026-12-08 09:00", "--end", "10:00")
        self.run_cli("add", "Admin", "--start", "2026-12-08 10:00", "--end", "10:30")
        self.run_cli("add", "Design", "--start", "2026-11-30 09:00", "--end", "10:00")

    def test_table_by_task(self):
        out, _ = self.run_cli("report", "--period", "this-week")
        self.assertIn("Time report: 2026-12-07 to 2026-12-13, grouped by task (depth 3)", out)
        lines = out.splitlines()
        self.assertTrue(lines[4].startswith("Client A      Website       Design"))
        self.assertIn("Total", lines[-1])
        self.assertIn("3h 30m", lines[-1])

    def test_depth_and_time_groups(self):
        data = json.loads(
            self.run_cli("report", "--period", "this-week", "--depth", "1", "--format", "json")[0]
        )
        self.assertEqual(
            [(row["task_level_1"], row["seconds"], row["share_percent"]) for row in data["rows"]],
            [("Client A", 10800, 85.7), ("Internal", 1800, 14.3)],
        )
        self.assertEqual(data["total_hours"], 3.5)
        data = json.loads(
            self.run_cli(
                "report",
                "--period",
                "this-month",
                "--group-by",
                "week,task",
                "--depth",
                "1",
                "--format",
                "json",
            )[0]
        )
        self.assertEqual(
            [(row["week"], row["task_level_1"], row["seconds"]) for row in data["rows"]],
            [("2026-W50", "Client A", 10800), ("2026-W50", "Internal", 1800)],
        )
        data = json.loads(self.run_cli("report", "--group-by", "month", "--format", "json")[0])
        self.assertEqual(
            [(row["month"], row["hours"]) for row in data["rows"]], [("2026-11", 1.0), ("2026-12", 3.5)]
        )
        data = json.loads(
            self.run_cli("report", "--group-by", "date", "--task", "Website", "--format", "json")[0]
        )
        self.assertEqual([row["date"] for row in data["rows"]], ["2026-11-30", "2026-12-07", "2026-12-08"])
        self.assertEqual(data["task"], "Client A / Website")

    def test_files(self):
        target = os.path.join(self.folder, "reports", "week.csv")
        out, _ = self.run_cli("report", "--period", "this-week", "--format", "csv", "--output", target)
        self.assertIn("Saved the report to", out)
        with open(target, "rb") as handle:
            self.assertTrue(handle.read().startswith(b"\xef\xbb\xbf"))
        with open(target, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(
            list(rows[0]),
            ["task_level_1", "task_level_2", "task_level_3", "hours", "seconds", "entries", "share_percent"],
        )
        self.assertEqual(rows[0]["hours"], "2.00")
        target = os.path.join(self.folder, "reports", "week.json")
        self.run_cli("report", "--period", "this-week", "--format", "json", "--output", target)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["entries"], 3)
        out, _ = self.run_cli("report", "--period", "this-week", "--format", "markdown")
        self.assertIn("| task_level_1 | task_level_2 | task_level_3 | time | hours | entries | share |", out)

    def test_running_timer_and_empty_range(self):
        self.run_cli("start", "Admin", "--at", "14:00")
        out, _ = self.run_cli("report", "--period", "today")
        self.assertIn("Includes running timer #5 up to now", out)
        self.assertIn("1h 00m", out)
        out, _ = self.run_cli("report", "--period", "last-year")
        self.assertIn("No time entries for 2025-01-01 to 2025-12-31.", out)
        _, err = self.run_cli("report", "--group-by", "client", ok=False)
        self.assertIn("Can't group by 'client'", err)
        _, err = self.run_cli("report", "--depth", "0", ok=False)
        self.assertIn("--depth", err)


class ParsingTests(unittest.TestCase):
    def test_durations(self):
        cases = {
            "1h30m": 5400,
            "90m": 5400,
            "1.5h": 5400,
            "1,5h": 5400,
            "1:30": 5400,
            "45s": 45,
            "2h": 7200,
            "10min": 600,
        }
        for text, seconds in cases.items():
            self.assertEqual(tt.parse_duration(text), seconds, text)
        for text in ("", "90", "0m", "abc"):
            with self.assertRaises(tt.TrackerError):
                tt.parse_duration(text)

    def test_periods(self):
        today = datetime(2026, 1, 7).date()
        self.assertEqual(
            tt.period_range("last-week", today), (datetime(2025, 12, 29).date(), datetime(2026, 1, 4).date())
        )
        self.assertEqual(
            tt.period_range("last-month", today),
            (datetime(2025, 12, 1).date(), datetime(2025, 12, 31).date()),
        )
        self.assertEqual(
            tt.period_range("this-month", datetime(2028, 2, 10).date())[1], datetime(2028, 2, 29).date()
        )

    def test_options_after_the_command(self):
        folder = tempfile.mkdtemp(prefix="stt-test-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        with contextlib.redirect_stdout(io.StringIO()):
            code = tt.main(["task", "add", "A / B", "--dir", folder, "--tz", ZONE], now=NOW)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(folder, tt.TASKS_FILE)))

    def test_fixed_offsets(self):
        self.assertEqual(tt.parse_zone("UTC"), timezone.utc)
        self.assertEqual(tt.parse_zone("+01:00").utcoffset(None), timedelta(hours=1))
        self.assertEqual(tt.parse_zone("UTC-05:30").utcoffset(None), timedelta(hours=-5, minutes=-30))
        self.assertEqual(tt.parse_zone("+0200").utcoffset(None), timedelta(hours=2))
        with self.assertRaises(tt.TrackerError):
            tt.parse_zone("+15:00")

    @unittest.skipUnless(HAS_TZDATA, "needs IANA time zone data")
    def test_iana_zone_follows_daylight_saving_time(self):
        clock = tt.Clock("Europe/Warsaw", now=NOW)
        summer = tt.parse_datetime("2026-07-01 09:00", clock)
        self.assertEqual(summer.isoformat(), "2026-07-01T09:00:00+02:00")

    def test_unknown_time_zone(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = tt.main(["--tz", "Mars/Base", "status"])
        self.assertEqual(code, 1)
        self.assertIn("Unknown time zone", err.getvalue())


if __name__ == "__main__":
    unittest.main()
