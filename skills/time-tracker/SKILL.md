---
name: time-tracker
description: Track the user's own working time in plain local files. Start, stop and check a timer, log, change or delete time entries, keep a task tree (clients, projects, tasks), and make reports by task, day, week or month as a table, CSV or JSON. Use when the user asks to start or stop a timer, what they are tracking now, to log hours ("I worked 2h on X yesterday"), to fix an entry, to add or rename tasks, or how much time went to a task, client or project. Data stays in tasks.json and time-entries.csv in a folder the user owns. No account and no network.
---

# Simple Time Tracker

The user's time is in two files in one data folder:

- `tasks.json` - a JSON list of tasks. Each task has `id`, `name` and `parent_id` (`null` for a top-level task).
- `time-entries.csv` - one row per time entry, with the `task_id` and the task name at each level of the tree (`task_level_1`, `task_level_2`, ...).

Always change the files with the script `scripts/time_tracker.py` in this skill's folder. Do not edit the files by hand. The script checks overlaps, keeps the task names in the CSV current, and writes each file safely.

## 1. Find the data folder

- The user named a folder in the request or in their instructions (for example a line in CLAUDE.md such as `Simple Time Tracker folder: ~/Documents/time`): use it with `--dir`.
- On the user's own computer (Claude Code) with no folder named: leave out `--dir`. The script uses `~/time-tracker`.
- In Cowork: the session's home folder is not kept. Use a folder that the user connected, as `--dir "<connected folder>/time-tracker"`. If no folder is connected, ask the user to connect one.
- In a chat without a lasting folder: tell the user that the chat does not keep files between conversations. Ask them to upload `tasks.json` and `time-entries.csv` if they have them. Work in a folder in your sandbox and give both files back as downloads after each change.

On first use in a session, run `init`. It creates missing files and shows the folder and the time zone.

## 2. Run the script

```bash
python3 "<this skill's folder>/scripts/time_tracker.py" [--dir DATA_FOLDER] [--tz ZONE] COMMAND ...
```

- Run each command as one plain `python3` call with the full path of the script. Do not use shell variables, `cd`, or `&&` chains. Then the user can allow the command once, and permission rules such as `Bash(python3:*)` match it.
- It needs Python 3.9 or later and no packages. On Windows, use `python` if `python3` is not found.
- Time zone: the script uses the computer's zone. If the user's instructions name a zone, or `init` shows UTC but the user lives elsewhere (common in sandboxes), add `--tz` with their zone to every command, such as `--tz Europe/Warsaw` or `--tz +01:00`. If you do not know their zone, ask once.
- The script prints one line per change, or `Error: ...` and exits with code 1. Errors tell you what to do next.

## 3. Commands

| Goal | Command |
| --- | --- |
| Show folder, files, time zone | `init` |
| Show running timer and today's total | `status` |
| Start a timer (stops a running one) | `start TASK [--at TIME] [--note TEXT]` |
| Stop the timer | `stop [--at TIME] [--note TEXT]` |
| Log finished time | `add TASK --start TIME (--end TIME \| --duration LENGTH) [--note TEXT]` |
| Log a length only | `add TASK --date DATE --duration LENGTH` (goes after the day's last entry, else at 09:00) |
| Change an entry | `edit ID [--task TASK] [--start TIME] [--end TIME \| --duration LENGTH] [--note TEXT]` |
| Delete an entry | `delete ID` |
| List entries | `entries [--period P \| --from DATE --to DATE] [--task TASK] [--format table\|csv\|json]` |
| Report | `report [range] [--task TASK] [--group-by ...] [--depth N] [--format ...] [--output FILE]` |
| Add tasks | `task add "Client A / Website / Design"` (adds the missing levels) |
| Show the task tree | `task list [--format json]` |
| Rename, move, delete a task | `task rename TASK NAME`, `task move TASK (--parent TASK \| --root)`, `task delete TASK` |
| Refresh names after a hand edit of tasks.json | `sync` |

Values:

- TIME: `now`, `HH:MM` (today), `YYYY-MM-DD HH:MM`, or ISO 8601. Change words such as "yesterday at 3 pm" to `YYYY-MM-DD HH:MM` yourself.
- LENGTH: `1h30m`, `90m`, `1.5h` or `1:30`.
- DATE: `YYYY-MM-DD`, `today` or `yesterday`.
- TASK: an id (`12` or `#12`), a full path (`Client A / Website`), the end of a path (`Website / Design`), or a name that only one task has.
- Period P: `today`, `yesterday`, `this-week`, `last-week`, `this-month`, `last-month`, `this-year`, `last-year`, `all`. Weeks start on Monday.

## 4. Rules

- One timer runs at a time. `start` stops the running timer at the new start time. Tell the user which timer stopped.
- Task not found: the error lists close matches.
  - If a close match is clearly the task that the user meant (a typo, other letter case, a shorter name), use it.
  - If the user named a new task clearly, such as a full path `Client / Project`, and no close match exists, run `task add`, then run the first command again. Tell the user that you made the task.
  - If the name is vague (such as "email") or a close match could be a different task, ask the user. Show the closest tasks.
- Overlaps: the script refuses times that overlap other entries. Show the conflict and ask the user. Add `--allow-overlap` only if the user wants to keep both.
- Before `delete` or `task delete`, show the entry or task and ask the user to confirm.
- To find an entry id, run `entries` with a short range, such as `entries --period today`.
- Keep replies short: give the result line that the script printed, in plain words. Do not paste file content.
- Record only time that the user gives you about their own work.

## 5. Reports

- Range: `--period P`, or `--from DATE --to DATE`. Without a range, the report covers all entries.
- Grouping: `--group-by task` (the default), `date`, `week`, `month`, or a list such as `week,task`. `--depth 1` shows top-level tasks only, for example clients. `--task TASK` limits the report to one task and its subtasks.
- In the chat, use `--format markdown` and show the table.
- For a file, use `--format csv` or `--format json` with `--output "<data folder>/reports/<name>.csv"`, and give the user the path (or the download in a chat).
- A running timer counts up to now. The report says so.
- For other analysis (charts, pivots, invoices), read `time-entries.csv` directly. Use `date`, `duration_seconds` and the `task_level_N` columns.

## 6. File format

`tasks.json`:

```json
[
  {"id": 1, "name": "Client A", "parent_id": null},
  {"id": 2, "name": "Website", "parent_id": 1},
  {"id": 3, "name": "Design", "parent_id": 2}
]
```

`time-entries.csv` (UTF-8 with a byte order mark, so that Excel shows all letters correctly):

```csv
id,date,start,end,duration_seconds,duration_hours,task_id,task_level_1,task_level_2,task_level_3,note
1,2026-12-10,2026-12-10T09:00:00+01:00,2026-12-10T10:30:00+01:00,5400,1.50,3,Client A,Website,Design,Hero section
2,2026-12-11,2026-12-11T14:00:00+01:00,,,,2,Client A,Website,,
```

- A row with an empty `end` is the running timer.
- `date` is the day of `start`. Times are ISO 8601 with the UTC offset.
- The number of `task_level_N` columns follows the deepest task. The script fills them from `tasks.json` on every change.
- Task names cannot contain `/`, because `/` joins the levels of a task path. Tasks at the same level must have different names.
- The script keeps columns that the user adds to the CSV, such as `billable`, and keeps extra fields in `tasks.json`.
