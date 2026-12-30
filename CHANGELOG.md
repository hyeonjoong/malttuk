# Changelog

## 0.1.3 (2026-12-30)

Fixes for stops that were lost or weakened by unusual input.

- A very long command, such as `git commit -m` with a million letters, kept the hook busy past its 10 second limit, and Claude Code then ran the action. Long commands are now read quickly. If a check still takes longer than 6 seconds, the hook asks the person.
- Half of an emoji (a lone surrogate) in a command turned a deny into a question. It stays a deny.
- Empty, broken or non-UTF-8 input made the hook fail with exit code 1. It now ends quietly with 0. The same holds in a project folder that cannot be written to, where the rules are still shown and checked.

## 0.1.2 (2026-12-30)

Fixes for actions that passed although a rule covers them.

- Path rules read relative paths from the project folder, not from the folder the agent was in. `cd data/raw && rm a.csv` passed. So did removing the folder above (`rm -rf data`), `find data/raw -delete`, `make &> data/raw/log` and quoted paths with spaces.
- Apostrophes in two comments, a here-string (`cat <<<word`) or `$((1<<n))` could hide the commands after them.
- Options between `docker compose` and its subcommand hid the subcommand.
- A stop was lost when the log could not be written. A crash of the check now asks the person instead of letting the action through.
- Rules were lost when the agent moved to a folder outside the project.
- `files = "*.md"` only covered the top folder. A pattern with a wildcard and no folder now covers every folder.
- Pasted HTML with many unclosed tags could keep the hook busy past its time limit.
- `malttuk connect` replaces an outdated hook of its own, such as the one without -P from 0.1.0 or one with an old path. Before, it said the hooks were already there. If you removed the old line after 0.1.1, run `malttuk connect` once more. Older backups of the settings are kept.
- `malttuk add` in a subfolder says when it makes the rules above stop applying there.

## 0.1.1 (2026-12-30)

Security fix. When the malttuk command was not on PATH at the time of `malttuk connect`, the hook was written as `python -m malttuk`, which let Python import files from the project folder. A project with a planted file such as json.py could have run code. The hook now starts Python with -P. If your .claude/settings.local.json has a line with `-m malttuk hook`, install 0.1.2 or later and run `malttuk connect` again.

## 0.1.0 (2026-12-30)

First release: rules in malttuk.toml, checks for commands, paths, text and tools, hooks for Claude Code, session instructions kept word for word across compaction, an audit of past sessions and an MCP server.
