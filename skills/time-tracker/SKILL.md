---
name: time-tracker
description: Track the user's own working time in plain local files. Start, stop and check a timer, log, change or delete time entries, keep a task tree (clients, projects, tasks), and make reports by task, day, week or month as a table, CSV or JSON. Use when the user asks to start or stop a timer, what they are tracking now, to log hours ("I worked 2h on X yesterday"), to fix an entry, to add or rename tasks, or how much time went to a task, client or project. Data stays in tasks.json and time-entries.csv in a folder the user owns. No account and no network.
---

# Simple Time Tracker

The user's time is in two plain files in one data folder. You read and change them with your own file tools. There is no script and no server.

- `tasks.json` - the task tree.
- `time-entries.csv` - one row per time entry.

## 1. Find the data folder

- The user named a folder in the request or in their instructions (for example a line in CLAUDE.md such as `Simple Time Tracker folder: ~/Documents/time`): use it.
- On the user's own computer (Claude Code) with no folder named: use `~/time-tracker`.
- In Cowork: the session's home folder is not kept. Use `time-tracker` in a folder that the user connected. If no folder is connected, ask the user to connect one.
- In a chat without a lasting folder: tell the user that the chat does not keep files between conversations. Ask them to upload `tasks.json` and `time-entries.csv` if they have them. Work on copies and give both files back as downloads after each change.

If the folder or a file is not there, make it: `tasks.json` with `[]`, and `time-entries.csv` with only the header row from section 2.

## 2. File format

`tasks.json` is a JSON list. Each task has a whole-number `id` (above 0, unique), a `name`, and a `parent_id` (the id of the task one level up, or `null` for a top-level task):

```json
[
  {"id": 1, "name": "Client A", "parent_id": null},
  {"id": 2, "name": "Website", "parent_id": 1},
  {"id": 3, "name": "Design", "parent_id": 2}
]
```

- The path of a task is the names from the top level down, joined by ` / `, such as `Client A / Website / Design`.
- Names cannot contain `/`. Tasks with the same parent must have different names (letter case does not count).
- Keep fields that the user added, such as `"color"`. Write the file as JSON with two-space indents.

`time-entries.csv` has one row per time entry, with these columns in this order:

```csv
id,date,start,end,duration_seconds,duration_hours,task_id,task_level_1,task_level_2,task_level_3,note
1,2026-12-10,2026-12-10T09:00:00+01:00,2026-12-10T10:30:00+01:00,5400,1.50,3,Client A,Website,Design,Hero section
2,2026-12-11,2026-12-11T14:00:00+01:00,,,,2,Client A,Website,,
```

- `id`: a whole number, unique in the file.
- `date`: the day of `start`, as `YYYY-MM-DD`.
- `start` and `end`: ISO 8601 local time with seconds and the UTC offset, such as `2026-12-10T09:00:00+01:00`.
- A row with an empty `end` is the running timer. Its `duration_seconds` and `duration_hours` are empty too. Only one row can have an empty `end`.
- `duration_seconds`: `end` minus `start` in whole seconds. `duration_hours`: `duration_seconds / 3600` with two decimals.
- `task_id`: the task's `id` in `tasks.json`.
- `task_level_1`, `task_level_2`, ...: the names in the task's path, one per column. There are as many of these columns as levels in the deepest task (at least one). Leave the columns below the task's level empty.
- `note`: free text, can be empty.
- Columns after `note` are the user's own (such as `billable`). Keep them and their values.
- Comma separated, UTF-8. If the file starts with a byte order mark, keep it. Put a value in double quotes if it has a comma, a double quote or a line break, and write each double quote in it twice.
- Keep the rows sorted by `start`.

## 3. Current time and time zone

- Every time you need "now", get it from the computer. Do not guess. In a shell, run `date +%Y-%m-%dT%H:%M:%S%z` (in Windows PowerShell, `Get-Date -Format "yyyy-MM-ddTHH:mm:sszzz"`), and write the offset as `+01:00`.
- Write all times in the user's time zone. If the computer uses UTC but the user lives elsewhere (common in sandboxes), change the times to the user's zone. Use the zone from the user's instructions, or ask once.
- Change words such as "yesterday at 3 pm" or "Monday" to a full date and time. Weeks start on Monday.

## 4. Find a task

- The user can name a task by id (`12` or `#12`), by full path (`Client A / Website`), by the end of a path (`Website / Design`), or by name. Ignore letter case and extra spaces.
- If two or more tasks match, ask the user which one. Show each path with its id.
- If no task matches:
  - If a task is clearly the one the user meant (a typo, other letter case, a shorter name), use it.
  - If the user named a new task clearly, such as a full path `Client / Project`, and no similar task exists, make it and tell the user.
  - If the name is vague (such as "email") or a similar task could be a different one, ask the user. Show the closest tasks.
- To make a task, add the missing levels from the top down. Each new task gets the highest `id` in `tasks.json` plus one, and the `parent_id` of the level above (`null` at the top).

## 5. Change time entries

Read both files again before each change, because the user can edit them.

- Start a timer: get "now" (or the start time that the user gave, which cannot be in the future). If a row has an empty `end`, set its `end` to the new start time and fill its durations. Tell the user which timer stopped. Then add the new row with an empty `end`.
- Stop the timer: set `end` on the row with an empty `end` to "now" (or the time that the user gave) and fill the durations. If no row has an empty `end`, say that no timer is running.
- Log finished time: the user gives a start and an end, or a start and a length. If the user gives only a day and a length, start the entry at the end of the last entry on that day, or at 09:00 if the day has no entries.
- Change an entry: change only what the user asked for. Then calculate `date` and the durations again.
- Delete an entry: show the row and ask the user to confirm first.
- A new row gets the highest `id` in the file plus one (1 for an empty file).
- `end` must be after `start`. A timer cannot start or stop in the future.
- Overlaps: before you add or change an entry, look for other entries whose time overlaps it. A running timer counts until now. If you find one, do not write. Show the overlap and ask the user what to do. Keep both entries only if the user wants that.
- To find an entry, show the entries of a short range (such as today) with their ids.

## 6. Change tasks

- Rename or move a task: change `tasks.json`. Then change `task_level_N` in every CSV row of that task and of all its subtasks, so the names match the new path.
- When a task is deeper than the `task_level_N` columns, add the missing columns after the last `task_level_N` column and fill them in every row.
- Delete a task only if it has no subtasks and no time entries, and ask the user first.
- If the user edited `tasks.json` by hand, update the `task_level_N` names in all rows.

## 7. Write the files safely

- For a change to one row, change only that row and keep the other lines as they are.
- For a change to many rows (rename, move, a new level column), write the whole file again. If you can run code, use a CSV library (such as Python's `csv` module) instead of editing the text by hand.
- Do not remove rows, columns or tasks that the user did not ask you to remove.
- After a change, read the changed lines again and check them against the rules in section 2.

## 8. Reports

For totals and reports, follow [references/reports.md](references/reports.md).

## 9. Replies

- Keep replies short. For each change, give one line, such as `#12 Client A / Website, 2026-12-11 09:00-10:30 (1h 30m)`.
- Do not paste the files.
- Record only time that the user gives you about their own work.
