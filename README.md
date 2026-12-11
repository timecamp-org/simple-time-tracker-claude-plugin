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
- The file is UTF-8. To open it in Excel with all letters correct, use Data > From Text/CSV.
- You can add your own columns, such as `billable`. The plugin keeps them.
- You can edit both files by hand. After you rename tasks in `tasks.json`, ask Claude to update the task names in the CSV.

Reports that you save go to a file that you name, for example `reports/2026-12.csv` in the data folder.

## Where the files are

- **Claude Code:** in `~/time-tracker` by default. To use another folder, name it in your request, or add a line such as `Simple Time Tracker folder: ~/Documents/time` to your `~/.claude/CLAUDE.md`.
- **Cowork:** in a folder that you connect to the task. Claude uses a `time-tracker` folder in it.
- **Claude chat:** a chat does not keep files between conversations. Upload your `tasks.json` and `time-entries.csv` at the start, and download the updated files that Claude gives back. This needs code execution turned on.

Times use your computer's time zone. If Claude runs in a sandbox that uses UTC, tell Claude your time zone, for example "I am in Europe/Warsaw", or add it to your instructions for Claude.

## How it works

The plugin is one skill, `time-tracker`, in Markdown. It has no scripts, no MCP servers and no hooks. The skill tells Claude the file format and the rules, and Claude reads and changes the files with its own file tools. For reports and for changes to many rows, Claude uses its own code tool when it has one.

- Claude reads and writes only `tasks.json` and `time-entries.csv` in the data folder, and report files that you ask for.
- Claude gets the current time from your computer, not from a guess.
- One timer runs at a time. Starting a new timer stops the running one.
- Claude checks for overlapping entries before it writes and asks you what to do.
- Task names are unique at their level, so a task path always points to one task.
- Claude asks before it deletes an entry or a task.

## Privacy

- **What it stores:** the tasks and time entries that you give Claude: task names, start and end times, and notes. Task names and notes can hold names of clients or people if you write them.
- **Where:** only in `tasks.json`, `time-entries.csv` and the report files that you ask for, in a folder that you choose.
- **What it sends:** nothing. The plugin has no MCP servers, no hooks, no scripts and no network access. TimeCamp SA does not receive any data from it.
- **What it records:** only the time that you give Claude about your own work. It does not watch your apps, your screen or other people.
- **Claude:** Claude reads the files in the conversation, as with any other file that you work on with Claude. The privacy terms of your Claude plan apply to that conversation.
- **Delete your data:** delete the data folder.

## Development

```bash
claude plugin validate .
claude --plugin-dir .
```

## Support

Report problems and ideas in [GitHub issues](https://github.com/timecamp-org/simple-time-tracker-claude-plugin/issues).

Made by TimeCamp SA. This plugin works on its own: it does not need a TimeCamp account and does not connect to TimeCamp.

## License

[MIT](LICENSE)
