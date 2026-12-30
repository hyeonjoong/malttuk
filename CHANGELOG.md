# Changelog

## 0.1.1 (2026-12-30)

Security fix. When the malttuk command was not on PATH at the time of `malttuk connect`, the hook was written as `python -m malttuk`, which let Python import files from the project folder. A project with a planted file such as json.py could have run code. The hook now starts Python with -P. If your .claude/settings.local.json has a line with `-m malttuk hook`, run `malttuk connect` again and remove the old line.

## 0.1.0 (2026-12-30)

First release: rules in malttuk.toml, checks for commands, paths, text and tools, hooks for Claude Code, session instructions kept word for word across compaction, an audit of past sessions and an MCP server.
