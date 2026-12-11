# Reports

Read this file when the user asks how much time went to something, or asks for a report or a summary file.

## Choose the entries

- Range: today, yesterday, this week, last week, this month, last month, this year, last year, all time, or the days that the user gives. Weeks start on Monday. Both the first and the last day are part of the range.
- An entry belongs to the day in its `date` column (the day it started).
- To report on one task, take that task and all its subtasks.
- A running timer counts until now. Say so under the report.

## Group the time

- By task: use the path down to a depth. Depth 1 is the top level only (such as clients). Without a depth, use the full path.
- By date (`YYYY-MM-DD`), week (ISO week, `YYYY-Www`, such as `2026-W50`) or month (`YYYY-MM`).
- Or by two keys in the order that the user asks for, such as week, then task.

For each group, give:

- `hours`: the total in hours, with two decimals.
- `seconds`: the total in whole seconds.
- `entries`: the number of entries.
- `share_percent`: the share of the total, in percent, with one decimal.

Sort groups by time key first (oldest first) if there is one, then by time, largest first.

Calculate the totals from `start` and `end` (or `duration_seconds`) with code if you can run code. Do not add up times in your head.

## Show a report in the chat

Use a Markdown table. Show time as `3h 05m` and add a total row:

```markdown
| task_level_1 | task_level_2 | time | hours | entries | share |
| --- | --- | ---: | ---: | ---: | ---: |
| Client A | Website | 2h 45m | 2.75 | 2 | 84.6% |
| Internal | Email | 0h 30m | 0.50 | 1 | 15.4% |
| Total | | 3h 15m | 3.25 | 3 | 100.0% |
```

Put the range and the grouping above the table, such as `2026-12-07 to 2026-12-13, by task (depth 2)`.

## Save a report as a file

Save to the path that the user gives, or to `reports/<name>.csv` or `reports/<name>.json` in the data folder. Use a name that tells the range and grouping, such as `2026-12-by-date-and-task.csv`. Then give the user the path, or the download in a chat.

CSV: a header row, then one row per group, with no total row. The key columns come first, then `hours`, `seconds`, `entries`, `share_percent`:

```csv
date,task_level_1,task_level_2,hours,seconds,entries,share_percent
2026-12-07,Internal,Email,1.50,5400,2,42.9
2026-12-10,Acme,Support,2.00,7200,1,57.1
```

JSON:

```json
{
  "from": "2026-12-01",
  "to": "2026-12-31",
  "task": null,
  "group_by": ["date", "task"],
  "depth": 2,
  "generated_at": "2026-12-11T15:20:00+01:00",
  "running_timer_ids": [],
  "total_seconds": 12600,
  "total_hours": 3.5,
  "entries": 3,
  "rows": [
    {"date": "2026-12-07", "task_level_1": "Internal", "task_level_2": "Email", "hours": 1.5, "seconds": 5400, "entries": 2, "share_percent": 42.9}
  ]
}
```

`from` and `to` are `null` for all time. `task` is the task path when the report is for one task.

## Other analysis

For charts, pivots or invoices, read `time-entries.csv` directly. Use `date`, `duration_seconds` and the `task_level_N` columns.
