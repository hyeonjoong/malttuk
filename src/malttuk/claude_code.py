"""Hooks for Claude Code. One command serves every event."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import sys
import threading
import time
from pathlib import Path

from .rules import FILE, RuleError, Rules
from .said import KEPT, directives, survives

EVENTS = {"SessionStart": None, "UserPromptSubmit": None, "PreToolUse": "*", "PreCompact": None, "PostCompact": None}
KEEP_SAID, SHOW_SAID = 60, 20
SECONDS = 6  # less than the time limit in settings(), after which Claude Code would run the action
LONE = re.compile("[\ud800-\udfff]")
# Hook commands that connect wrote itself. An outdated one is replaced: an old path, or Python without -P.
OURS = re.compile(r'"[^"]*malttuk(?:\.\w+)?" hook|"[^"]+"(?: -P)? -m malttuk hook')


def _store(root: Path, session: str) -> Path:
    d = root / ".malttuk"
    d.mkdir(exist_ok=True)
    if not (d / ".gitignore").exists():
        (d / ".gitignore").write_text("*\n", encoding="utf-8")
    safe = "".join(c for c in session if c.isalnum() or c in "-_")[:80] or "unknown"
    return d / f"{safe}.json"


def recall(root: Path, session: str) -> list[str]:
    try:
        v = json.loads(_store(root, session).read_text(encoding="utf-8"))
        return [s for s in v if isinstance(s, str)]
    except (OSError, ValueError):
        return []


def remember(root: Path, session: str, new: list[str]) -> None:
    old = recall(root, session)
    out = [s for s in old if s not in new] + new
    if out != old:
        f = _store(root, session)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(out[-KEEP_SAID:], ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(f)


def record(root: Path, entry: dict) -> None:
    f = _store(root, "log").with_suffix(".jsonl")
    with f.open("a", encoding="utf-8") as h:
        h.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **entry}, ensure_ascii=False) + "\n")


def rule_text(rules: Rules, only_soft: bool = False) -> str:
    rows = [f"{i}. {r.text}" + (" (checked before every action)" if r.enforced else "") for i, r in enumerate(rules.rules, 1) if not (only_soft and r.enforced)]
    return "\n".join(rows)


def _say(event: str, text: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}} if text else {}


def _project_rules(here: str) -> Rules | None:
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    rules = Rules.load(project) if project else None
    if rules:
        rules.here = Path(here).resolve()
    return rules


def handle(d: dict) -> dict | str:
    """Answer one hook event. A dict is printed as JSON, a string as it is."""
    event, session = d.get("hook_event_name", ""), str(d.get("session_id", ""))
    start = d.get("cwd") or "."
    try:
        # The agent may have moved to another folder. The rules of the project still hold.
        rules = Rules.load(start) or _project_rules(start)
    except RuleError as e:
        # Broken rules must not turn into no rules.
        note = f"malttuk could not read the rules, so they are not being checked. {e}"
        if event == "PreToolUse" and d.get("tool_name") not in ("Read", "Grep", "Glob"):
            return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "ask", "permissionDecisionReason": note}}
        return _say(event, note) if event in ("SessionStart", "UserPromptSubmit") else {}
    if rules is None:
        return {}
    root = rules.root
    if event == "PreToolUse":
        hit = rules.check(d.get("tool_name", ""), d.get("tool_input") or {})
        if not hit:
            return {}
        rule, why = hit
        try:
            record(root, {"event": "stopped", "session": session, "action": rule.action, "rule": rule.text, "why": why})
        except OSError:
            pass  # a project that cannot be written to is still guarded
        reason = f"Rule set by the person: {rule.text} This action was stopped because of {why}. Do not look for another way to do the same thing. Tell the person what you wanted to do and why."
        return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": rule.action, "permissionDecisionReason": reason}}
    if event == "UserPromptSubmit":
        found = directives(str(d.get("prompt", "")))
        if found:
            try:
                remember(root, session, found)
            except OSError:
                pass  # the rules below still count
        soft = rule_text(rules, only_soft=True)
        return _say(event, f"Standing rules from {FILE}:\n{soft}" if soft else "")
    if event == "SessionStart":
        text = f"Standing rules set by the person in {FILE}. They hold for the whole session:\n{rule_text(rules)}" if rules.rules else ""
        if d.get("source") in ("compact", "resume"):
            said = recall(root, session)[-SHOW_SAID:]
            if said:
                text += "\n\nEarlier in this session the person also wrote (their own words, newest last; a later message wins over an earlier one):\n"
                text += "\n".join(f"- {s}" for s in said)
        return _say(event, text.strip())
    if event == "PreCompact":
        said = recall(root, session)[-SHOW_SAID:]
        keep = [r.text for r in rules.rules] + said
        return "Copy these standing instructions into the summary word for word:\n" + "\n".join(f"- {s}" for s in keep) if keep else {}
    if event == "PostCompact":
        summary = str(d.get("compact_summary", ""))
        said = [r.text for r in rules.rules] + recall(root, session)
        lost = [s for s in said if survives(s, summary) < KEPT]
        if said:
            try:
                record(root, {"event": "compacted", "session": session, "rules": len(said), "missing_from_summary": lost})
            except OSError:
                pass
    return {}


def _ask(note: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": note}}


def _late(*_) -> None:
    """End the hook with a question, because a hook that runs out of time lets the action through."""
    os.write(1, (json.dumps(_ask(f"malttuk could not check this action within {SECONDS} seconds.")) + "\n").encode())
    os._exit(0)


def _in_time(d: dict) -> dict | str:
    if d.get("hook_event_name") != "PreToolUse":
        return handle(d)
    if hasattr(signal, "setitimer"):
        signal.signal(signal.SIGALRM, _late)
        signal.setitimer(signal.ITIMER_REAL, SECONDS)
        try:
            return handle(d)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    timer = threading.Timer(SECONDS, _late)
    timer.daemon = True
    timer.start()
    try:
        return handle(d)
    finally:
        timer.cancel()


def hook() -> int:
    try:
        d = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except ValueError:
        return 0  # no event, so nothing to check
    try:
        # Half of a surrogate pair cannot be written to the log or to the answer.
        text = json.dumps(d, ensure_ascii=False)
        if LONE.search(text):
            d = json.loads(LONE.sub("\ufffd", text))
        out = _in_time(d if isinstance(d, dict) else {})
    except Exception as e:  # a crash here must be visible, not silently wave actions through
        note = f"malttuk hook failed: {type(e).__name__}: {e}"
        print(note, file=sys.stderr)
        if not isinstance(d, dict) or d.get("hook_event_name") != "PreToolUse":
            return 1
        # Claude Code runs the action when a hook only fails, so ask the person.
        out = _ask(note)
    if out:
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    return 0


def settings(command: str) -> dict:
    out = {}
    for e, m in EVENTS.items():
        out[e] = [({"matcher": m} if m else {}) | {"hooks": [{"type": "command", "command": command, "timeout": 10}]}]
    return out


def default_command() -> str:
    found = shutil.which("malttuk")
    # -P keeps Python from importing files of the project it runs in, such as a planted json.py.
    return f'"{found}" hook' if found else f'"{sys.executable}" -P -m malttuk hook'


def connect(file: Path, command: str | None = None) -> bool:
    """Add the hooks to a settings file. Returns False when they were already there. Keeps a copy of the old file."""
    try:
        old = file.read_text(encoding="utf-8") if file.exists() else ""
        data = json.loads(old) if old.strip() else {}
        hooks = data.setdefault("hooks", {})
        if not isinstance(hooks, dict) or not all(isinstance(v, list) for v in hooks.values()):
            raise ValueError("hooks has an unexpected form")
    except (ValueError, AttributeError) as e:
        raise RuleError(f"{file} was not changed because it cannot be read: {e}") from e
    changed, command = False, command or default_command()
    for event, entries in settings(command).items():
        have = hooks.setdefault(event, [])
        for h in [h for e in have if isinstance(e, dict) for h in e.get("hooks") or [] if isinstance(h, dict)]:
            if h.get("command") != command and OURS.fullmatch(str(h.get("command"))):
                h["command"], changed = command, True
        if "malttuk" not in json.dumps(have):
            have += entries
            changed = True
    if changed:
        file.parent.mkdir(parents=True, exist_ok=True)
        if old:
            copy, n = file.with_name(file.name + ".before-malttuk"), 1
            while copy.exists():
                n += 1
                copy = file.with_name(f"{file.name}.before-malttuk-{n}")
            copy.write_text(old, encoding="utf-8")
        file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return changed


def _user_text(d: dict) -> str | None:
    """What a person typed, or None for tool results, meta records and summaries."""
    if d.get("type") != "user" or d.get("isMeta") or d.get("isCompactSummary") or d.get("isSidechain") or d.get("toolUseResult") is not None:
        return None
    c = (d.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return None
        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    return c if isinstance(c, str) else None


def audit(transcript: Path) -> list[dict]:
    """For every compaction in a session file: which instructions said before it are missing from its summary."""
    said: list[str] = []
    out = []
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("isCompactSummary"):
                c = (d.get("message") or {}).get("content")
                text = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                scores = [(s, survives(s, text)) for s in said]
                out.append({"at": d.get("timestamp"), "said": len(said), "missing": [s for s, v in scores if v < KEPT]})
            elif t := _user_text(d):
                said += [s for s in directives(t) if s not in said]
    return out
