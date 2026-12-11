# Simple Time Tracker

Track your own time with Claude in two plain files that you own. Start and stop a timer, log time that you forgot to track, keep a tree of clients, projects and tasks, and get reports by task, day, week or month as a table, CSV or JSON.

No account. No server. The plugin does not connect to the network.

## Install

- **Claude, Cowork and Claude Code:** add Simple Time Tracker from the plugin directory in Claude.
- **Claude Code, from GitHub:**

  ```text
  /plugin install simple-time-tracker --marketplace timecamp-org/simple-time-tracker-claude-plugin
  ```

  On Claude Code versions before 2.1.275, run `/plugin marketplace add timecamp-org/simple-time-tracker-claude-plugin` and then `/plugin install simple-time-tracker@simple-time-tracker`.

## What you can ask

- "Start the timer on Client A / Website."
- "What am I tracking now?"
- "Stop the timer. Note: fixed the login bug."
- "I worked on Admin yesterday from 14:00 to 16:30."
- "Add 45 minutes of email to Monday."
- "Move entry 12 to Design and make it end at 11:30."
- "Rename the task Website to Web shop."
- "How much time did I spend per client last month?"
- "Save this week's report by day and task as a CSV file."

## Your data

All data is in one folder, in two files.

`tasks.json` is a list of tasks. Each task has an `id`, a `name` and a `parent_id`. A top-level task has `"parent_id": null`. The tree can have as many levels as you need.

```json
[
  {"id": 1, "name": "Client A", "parent_id": null},
  {"id": 2, "name": "Website", "parent_id": 1},
  {"id": 3, "name": "Design", "parent_id": 2}
]
```

`time-entries.csv` has one row per time entry. Each row has the task id and also the task name at each level of the tree, so you can filter, sort and pivot the file in Excel, Google Sheets or pandas with no lookups.

```csv
id,date,start,end,duration_seconds,duration_hours,task_id,task_level_1,task_level_2,task_level_3,note
1,2026-12-10,2026-12-10T09:00:00+01:00,2026-12-10T10:30:00+01:00,5400,1.50,3,Client A,Website,Design,Hero section
2,2026-12-11,2026-12-11T14:00:00+01:00,,,,2,Client A,Website,,
```

- A row with an empty `end` is the running timer.
- `date` is the day of `start`. `start` and `end` are ISO 8601 times with the UTC offset.
- The `task_level_N` columns follow the deepest task. When you rename or move a task, Claude updates the names in all rows.
- The file is UTF-8 with a byte order mark, so Excel shows all letters correctly.
- You can add your own columns, such as `billable`. The plugin keeps them.
- You can edit `tasks.json` by hand. Then ask Claude to "sync the time tracker" to update the names in the CSV.

Reports that you save go to a file that you name, for example `reports/2026-12.csv` in the data folder.

## Where the files are

- **Claude Code:** in `~/time-tracker` by default. To use another folder, set `SIMPLE_TIME_TRACKER_DIR` in your Claude Code settings, for example `"env": {"SIMPLE_TIME_TRACKER_DIR": "/Users/you/Documents/time"}` in `~/.claude/settings.json`. You can also name a folder in your request.
- **Cowork:** in a folder that you connect to the task. Claude uses a `time-tracker` folder in it.
- **Claude chat:** a chat does not keep files between conversations. Upload your `tasks.json` and `time-entries.csv` at the start, and download the updated files that Claude gives back. This needs code execution turned on.

Times use your computer's time zone. If Claude runs in a sandbox that uses UTC, tell Claude your time zone once, for example "I am in Europe/Warsaw".

## How it works

The plugin has one skill, `time-tracker`, and one script, `skills/time-tracker/scripts/time_tracker.py`. Claude runs the script with Python 3.9 or later. The script uses only the Python standard library.

- It reads and writes only `tasks.json` and `time-entries.csv` in the data folder, and report files that you ask for.
- It writes each file to a temporary file first and then replaces the old file, so a failed write does not damage your data.
- It refuses entries that overlap other entries, unless you confirm that you want both.
- It keeps one timer running at a time. Starting a new timer stops the running one.
- It refuses task names that are not unique at their level, so that a task path always points to one task.

You can also run the script yourself:

```bash
python3 skills/time-tracker/scripts/time_tracker.py --help
python3 skills/time-tracker/scripts/time_tracker.py start "Client A / Website"
python3 skills/time-tracker/scripts/time_tracker.py report --period this-week --group-by date,task --depth 1
```

## Privacy

- The plugin has no MCP servers, no hooks and no network access. It sends no data anywhere.
- It records only the time that you give Claude about your own work. It does not watch your apps, your screen or other people.
- Your time entries stay in your files. Claude sees the command results in the conversation, as with any other file that you work on with Claude.

## Development

```bash
python3 -m unittest discover -s tests -v
claude plugin validate .
claude --plugin-dir .
```

The `tests` folder and the GitHub workflow are for development only. The plugin does not run them.

## Support

Report problems and ideas in [GitHub issues](https://github.com/timecamp-org/simple-time-tracker-claude-plugin/issues).

Made by TimeCamp SA. This plugin works on its own: it does not need a TimeCamp account and does not connect to TimeCamp.

## License

[MIT](LICENSE)
