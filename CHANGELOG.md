# Changelog

## 1.0.1 - 2026-12-12

- The skill and README text now meets the Claude directory policy: no names of instruction files, no command-line options and no shell commands. Claude still reads the current time from the computer's clock.
- README: one install method for Claude Code, and the development steps in words.

## 1.0.0 - 2026-12-11

- First release.
- Skill `time-tracker`: timer, time entries, task tree and reports.
- Data in `tasks.json` and `time-entries.csv` (with `task_level_N` columns) in a folder that you choose.
- Reports by task, date, week or month as a Markdown table, CSV or JSON.
- Markdown only: Claude changes the files with its own tools. A version with a bundled Python script is on the `python-script` branch.
