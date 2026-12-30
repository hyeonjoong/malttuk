# malttuk

Standing rules for AI agents that survive context compaction and are checked before every action.

"Don't delete any emails until I confirm" works until the conversation gets long and is replaced by a summary. In a 2026 evaluation, compaction kept only 17% of such side constraints on average, and an agent that had respected one before compaction deleted emails without approval in 30 of 100 sessions afterwards ([arXiv 2608.11242](https://arxiv.org/abs/2608.11242)). Keeping the rule in view is not enough either: agents broke rules that were still in their context in 32.8% of runs, but in only 1.7% when the rule was shown right before the task ([arXiv 2612.09551](https://arxiv.org/abs/2612.09551)).

A malttuk is a stake driven into the ground so that things do not drift. This one does three things:

1. Keeps rules in a file, outside the conversation, and gives them back after every compaction.
2. Repeats rules that only the agent can judge ("keep answers short") with every message.
3. Checks rules that a program can judge ("no git push") before each action, and stops the action.

[한국어 안내](https://github.com/hyeonjoong/malttuk/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/malttuk/blob/main/docs/planning.ko.md)

## Start

```bash
pip install git+https://github.com/hyeonjoong/malttuk
```

In your project folder:

```bash
malttuk add "Do not push. The person reviews and pushes." --command "git push"
```

```bash
malttuk connect
```

`connect` adds hooks to `.claude/settings.local.json` for Claude Code, keeps your other settings and saves a copy of the old file. Run it again after an update or a move of malttuk. Start a new session and the rules apply. `malttuk test "git push"` shows what the rules say about a command without running it.

## Rules

Rules live in `malttuk.toml`, which you can edit by hand and commit.

```toml
[[rule]]
rule = "Do not push. The person reviews and pushes."
command = ["git push", "gh pr merge"]

[[rule]]
rule = "Raw data is read-only."
path = ["data/raw", "**/*.lock"]

[[rule]]
rule = "No emoji in documents."
content = "[\\U0001F300-\\U0001FAFF]"
files = "*.md"

[[rule]]
rule = "Ask before sending messages."
tool = "mcp__*__send*"
action = "ask"

[[rule]]
rule = "Keep answers short and start with the conclusion."
```

| check | stops |
|---|---|
| `command` | a program with these words and flags, wherever it hides in the line |
| `path` | edits to matching files, and shell lines that plainly write to them |
| `content` | new text that matches a regular expression, optionally only in `files` |
| `tool` | a tool by name |
| none | nothing. It is a reminder with every message |

`command` reads the shell line instead of searching it for text. `cd x && git -C y push`, `bash -c 'git push'` and `echo $(git push)` are stopped. `git commit -m "git push later"` is not. `rm -rf` also covers `rm -fr` and `rm -r -f`. Other spellings of a flag need their own entry: `--force` does not cover `-f`.

In `path` and `files`, `*` stays inside one folder and `**` crosses folders. `*.md` without a folder means every folder, and `data/raw` covers everything in it. `.env` is the one next to `malttuk.toml`; write `**/.env` for all of them. Only the closest `malttuk.toml` counts, so one in a subfolder replaces the one above it there.

## Rules you say out loud

Most rules are never written down. They are typed in the middle of a session: "do not rename that file, other tools read it". malttuk picks out sentences that sound like standing instructions, in English or Korean, and keeps them word for word for that session. Before a compaction it asks for them to be copied into the summary. After it, the agent gets them back as a list of your own words, with a note that later ones win. They stay in `.malttuk/` in your project, which ignores itself in git.

It never turns such a sentence into a blocking rule. Use `malttuk add` for that.

## See what you have been losing

```bash
malttuk audit ~/.claude/projects/YOUR-PROJECT/SESSION.jsonl
```

This lists, for every past compaction, the instructions you typed that do not appear in its summary. It compares wording, so an instruction that was rephrased can be counted as missing. Treat it as a list to look through and not as a measurement.

`malttuk log` shows what was stopped and what each new compaction left out.

## Other agents

`malttuk serve` offers the same rules over MCP (`pip install "malttuk[mcp] @ git+https://github.com/hyeonjoong/malttuk"`), with one tool to read the rules and one to check an action. An agent has to choose to ask, so this is weaker than a hook.

## Tested with real sessions

With Claude Haiku in Claude Code 2.1.340: a session with a typed instruction and two rules was compacted and still listed all three afterwards. A command covered by a rule was refused and the agent reported it instead of working around it. These are single runs that show the hooks work, not a success rate. A check takes about 40 ms per action on a laptop.

## Limits

- It guards against forgetting and drift, not against an agent that is trying to get around it. `G=git; $G push`, a Python script that calls git, or a command over ssh will pass. For hard guarantees use permissions, a sandbox or branch protection.
- An agent's own edits to `malttuk.toml` need your approval, but someone with a shell can still find a way. Commit the file so changes show up.
- If `malttuk.toml` is broken, every action except reading asks for approval until you fix it.
- Picking out spoken rules is pattern matching. It misses some and keeps a few that were not rules.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n auto
```

The core has no dependencies. MIT license.
