"""Input that is long, broken or half an emoji must not lose a stop."""

import json
import os
import random
import shlex
import subprocess
import sys
import time

import pytest

from malttuk import shell

TOML = """
[[rule]]
rule = "Do not commit."
command = ["git commit"]

[[rule]]
rule = "Raw data is read-only."
path = ["data/raw"]

[[rule]]
rule = "Never write secrets."
content = "(a+)+$"
"""


@pytest.fixture
def root(tmp_path):
    (tmp_path / "malttuk.toml").write_text(TOML, encoding="utf-8")
    return tmp_path


def run(root, data):
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return subprocess.run([sys.executable, "-m", "malttuk", "hook"], input=data, capture_output=True, cwd=root, env=env, timeout=60)


def decide(root, tool="Bash", **given):
    p = run(root, json.dumps({"hook_event_name": "PreToolUse", "cwd": str(root), "tool_name": tool, "tool_input": given}).encode())
    assert p.returncode == 0 and p.stderr == b""
    return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout else None


@pytest.mark.parametrize("message", ["a" * 1_000_000, '"' + "word " * 200_000 + '"'])
def test_a_very_long_command_is_still_stopped(root, message):
    start = time.monotonic()
    assert decide(root, command="git commit -m " + message) == "deny"
    assert time.monotonic() - start < 9


@pytest.mark.skipif(sys.platform == "win32", reason="a thread cannot interrupt a pattern")
def test_a_check_that_takes_too_long_asks(root):
    assert decide(root, "Write", file_path="x.txt", content="a" * 60 + "!") == "ask"


def test_half_an_emoji_keeps_the_stop(root):
    assert decide(root, command="git commit -m \ud83d") == "deny"
    assert decide(root, command="rm data/raw/\ud83d") == "deny"


@pytest.mark.parametrize("data", [b"", b"{", b"\xff\xfe", b"[]", b"null"])
def test_input_that_is_no_event_ends_quietly(root, data):
    p = run(root, data)
    assert (p.returncode, p.stdout, p.stderr) == (0, b"", b"")


def test_a_project_that_cannot_be_written_to(root):
    (root / ".malttuk").write_text("a file in the way", encoding="utf-8")  # fails for every user, root too
    assert decide(root, command="git commit") == "deny"
    for event in ({"hook_event_name": "UserPromptSubmit", "prompt": "Never touch the raw data."}, {"hook_event_name": "PostCompact", "compact_summary": "x"}):
        p = run(root, json.dumps({"cwd": str(root), **event}).encode())
        assert (p.returncode, p.stderr) == (0, b"")


def test_words_are_split_as_shlex_does():
    def old(text):
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split, lex.commenters = True, ""
        return list(lex)

    def result(f, text):
        try:
            return f(text)
        except ValueError:
            return "unreadable"

    rnd = random.Random(1)
    for _ in range(20_000):
        text = "".join(rnd.choice("ab-#$` \t\n\\\\''\"\";&|()<>\u00e9") for _ in range(rnd.randint(0, 12)))
        assert result(shell._words, text) == result(old, text), repr(text)
