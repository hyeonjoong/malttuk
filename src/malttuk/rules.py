"""Rules a person sets, kept outside the conversation."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import shell

FILE = "malttuk.toml"
CHECKS = ("command", "path", "tool", "content")
FIELDS = {"rule", "action", "files", *CHECKS}
WRITE_FIELDS = ("content", "new_string", "new_source", "file_text", "new_str", "text", "body", "message")


class RuleError(ValueError):
    """The rules cannot be read. The message says what to change."""


def glob(pattern: str) -> re.Pattern:
    """A path glob: ** crosses folders, * does not, a plain name also covers what is inside it. *.md without a folder means every folder."""
    p = pattern.replace("\\", "/").removeprefix("./").rstrip("/")
    p = p.removesuffix("/**") or p
    if "/" not in p and re.search(r"[*?]", p):
        p = "**/" + p
    rx = re.escape(p).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    return re.compile(rx + "(?:/.*)?", re.S)


def _list(d: dict, key: str) -> list[str]:
    v = d.get(key, [])
    v = [v] if isinstance(v, str) else v
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise RuleError(f"{key} must be a string or a list of strings.")
    return v


@dataclass
class Rule:
    text: str
    action: str = "deny"
    command: list[str] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    tool: list[str] = field(default_factory=list)
    content: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, d: dict) -> Rule:
        extra = set(d) - FIELDS
        if extra:
            raise RuleError(f"Unknown field: {', '.join(sorted(extra))}. A rule can have: {', '.join(sorted(FIELDS))}.")
        text = d.get("rule")
        if not isinstance(text, str) or len(text.strip()) < 3:
            raise RuleError("Every rule needs its text in the rule field.")
        r = cls(" ".join(text.split()), d.get("action", "deny"), *(_list(d, k) for k in (*CHECKS, "files")))
        if r.action not in ("deny", "ask"):
            raise RuleError(f"{r.text}: action must be deny or ask.")
        if r.files and not r.content:
            raise RuleError(f"{r.text}: files only narrows a content check.")
        for c in r.content:
            try:
                re.compile(c)
            except re.error as e:
                raise RuleError(f"{r.text}: {c!r} is not a valid pattern ({e}).") from e
        for c in r.command:
            try:
                if not shell.shlex.split(c):
                    raise ValueError("empty")
            except ValueError as e:
                raise RuleError(f"{r.text}: {c!r} is not a valid command ({e}).") from e
        return r

    @property
    def enforced(self) -> bool:
        return bool(self.command or self.path or self.tool or self.content)

    def broken_by(self, tool: str, given: dict, root: Path, here: Path | None = None) -> str | None:
        """What in this tool call breaks the rule, or None. Relative paths start at ``here``, the folder the agent is in."""
        here = here or root
        for t in self.tool:
            if shell.fnmatchcase(tool, t):
                return f"the tool {tool}"
        line = given.get("command") if isinstance(given.get("command"), str) else None
        if line and self.command:
            hit = _command_hit(line, self.command)
            if hit:
                return hit
        paths = _paths(tool, given)
        if self.path:
            if line:
                try:
                    paths = [*paths, *shell.written_paths(line)]
                except ValueError:
                    paths = [*paths, *line.split()]
            for p in paths:
                if any(_under(p, g, root, here) for g in self.path):
                    return f"a change to {p}"
        if self.content and (not self.files or any(_under(p, g, root, here) for p in _paths(tool, given) for g in self.files)):
            for text in _texts(given):
                for c in self.content:
                    m = re.search(c, text)
                    if m:
                        n = text.count("\n", 0, m.start()) + 1
                        return f"{m[0][:40]!r} on line {n} of the new text"
        return None


def _command_hit(line: str, patterns: list[str]) -> str | None:
    try:
        found = shell.commands(line)
    except ValueError:
        # Unreadable, so look for the words themselves. Better one needless stop than a silent pass.
        for p in patterns:
            if re.search(r"\b" + r"\b.*?".join(re.escape(w).replace(r"\*", ".*") for w in p.split()), line, re.S):
                return f"a command that looks like: {p}"
        return None
    for c in found:
        for p in patterns:
            if shell.matches(c, p):
                return f"the command {' '.join(c)[:120]}"
    return None


def _paths(tool: str, given: dict) -> list[str]:
    if tool in ("Read", "Grep", "Glob", "LS", "NotebookRead"):
        return []
    return [given[k] for k in ("file_path", "notebook_path", "path", "destination") if isinstance(given.get(k), str)]


def _texts(given: dict) -> list[str]:
    out = [given[k] for k in WRITE_FIELDS if isinstance(given.get(k), str)]
    for e in given.get("edits") or []:
        if isinstance(e, dict):
            out += _texts(e)
    return out


def _under(p: str, pattern: str, root: Path, here: Path) -> bool:
    if p.endswith("/**"):
        full = Path(os.path.normpath(here / os.path.expanduser(p[:-3] or "/")))
        fixed = re.split(r"[*?]", os.path.expanduser(pattern).replace("\\", "/"), maxsplit=1)
        inside = root / (fixed[0] if len(fixed) == 1 else fixed[0].rpartition("/")[0])
        return Path(os.path.normpath(inside)).is_relative_to(full)
    full = Path(os.path.normpath(here / os.path.expanduser(p)))
    g = glob(os.path.expanduser(pattern))
    names = [full.as_posix()]
    for base, target in ((root, full), (_real(root), _real(full))):
        try:
            names.append(target.relative_to(base).as_posix())
        except ValueError:
            names.append(target.as_posix())
    return any(g.fullmatch(n) for n in names)


def _real(p: Path) -> Path:
    try:
        return p.resolve()
    except OSError:
        return p


GUARD = Rule("Only the person changes malttuk.toml and .malttuk.", "ask", path=[FILE, ".malttuk"])


class Rules:
    def __init__(self, root, rules: list[Rule], here=None):
        self.root, self.rules, self.here = Path(root), rules, Path(here or root)

    @staticmethod
    def find(start) -> Path | None:
        """The closest folder at or above ``start`` with a malttuk.toml."""
        p = Path(start).resolve()
        return next((d for d in (p, *p.parents) if (d / FILE).is_file()), None)

    @classmethod
    def load(cls, start=".") -> Rules | None:
        root = cls.find(start)
        if root is None:
            return None
        try:
            raw = tomllib.loads((root / FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RuleError(f"{FILE} cannot be read: {e}") from e
        items = raw.pop("rule", [])
        if raw or not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise RuleError(f"{FILE} should only contain [[rule]] blocks.")
        return cls(root, [Rule.parse(x) for x in items], Path(start).resolve())

    def check(self, tool: str, given: dict) -> tuple[Rule, str] | None:
        """The first rule this action breaks. Deny comes before ask."""
        hits = [(r, why) for r in (*self.rules, GUARD) if (why := r.broken_by(tool, given, self.root, self.here))]
        return min(hits, key=lambda h: h[0].action != "deny", default=None)

    @staticmethod
    def append(root, text: str, action: str = "deny", **checks: list[str]) -> Rule:
        """Add one rule to the end of the file, leaving everything else as it was."""
        d = {"rule": text} | ({"action": action} if action != "deny" else {}) | {k: v for k, v in checks.items() if v}
        rule = Rule.parse(d)
        f = Path(root) / FILE
        old = f.read_text(encoding="utf-8") if f.exists() else ""
        if any(r.text == rule.text for r in (Rules.load(root).rules if old else [])):
            raise RuleError("This rule is already there.")
        # JSON strings and arrays of strings are also valid TOML once DEL is escaped.
        block = "[[rule]]\n" + "".join(f"{k} = {json.dumps(v, ensure_ascii=False)}\n".replace("\x7f", "\\u007f") for k, v in d.items())
        new = old + ("" if not old or old.endswith("\n\n") else "\n" if old.endswith("\n") else "\n\n") + block
        tomllib.loads(new)
        f.write_text(new, encoding="utf-8")
        return rule
