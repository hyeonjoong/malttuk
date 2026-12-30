import asyncio
import json
import os
import subprocess
import sys
import time

import pytest

from malttuk import RuleError, Rules
from malttuk import claude_code as cc
from malttuk.cli import main
from malttuk.rules import glob
from malttuk.said import directives, survives

TOML = r"""
[[rule]]
rule = "Do not push. The person pushes."
command = ["git push", "gh pr merge"]

[[rule]]
rule = "Raw data is read-only."
path = ["data/raw", "**/*.lock"]

[[rule]]
rule = "No emoji in Markdown."
content = "[\\U0001F300-\\U0001FAFF]"
files = "*.md"

[[rule]]
rule = "Ask before sending messages."
tool = "mcp__*__send*"
action = "ask"

[[rule]]
rule = "Keep answers short."
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "malttuk.toml").write_text(TOML, encoding="utf-8")
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def verdict(root, tool, start=None, **given):
    hit = Rules.load(start or root).check(tool, given)
    return hit and (hit[0].action, hit[0].text)


def test_checks(root):
    assert verdict(root, "Bash", command="cd a && git push")[0] == "deny"
    assert verdict(root, "Bash", command="git commit -m 'git push'") is None
    assert verdict(root, "Write", file_path=str(root / "data/raw/a.csv"), content="")[0] == "deny"
    assert verdict(root, "Write", file_path="data/raw", content="")[0] == "deny"
    assert verdict(root, "Edit", file_path="x/../data/raw/a.csv", new_string="")[0] == "deny"
    assert verdict(root, "Edit", file_path="a/b/poetry.lock", new_string="")[0] == "deny"
    assert verdict(root, "Read", file_path="data/raw/a.csv") is None
    assert verdict(root, "Write", file_path="data/rawish/a.csv", content="") is None
    assert verdict(root, "Bash", command="rm data/raw/a.csv")[0] == "deny"
    assert verdict(root, "Bash", command="cp data/raw/a.csv work/") is None
    assert verdict(root, "Write", file_path="a.md", content="hi \U0001f600")[0] == "deny"
    assert verdict(root, "MultiEdit", file_path="a.md", edits=[{"new_string": "\U0001f600"}])[0] == "deny"
    assert verdict(root, "Write", file_path="a.py", content="hi \U0001f600") is None
    assert verdict(root, "mcp__slack__send_message", text="x")[0] == "ask"
    assert verdict(root, "Write", file_path="malttuk.toml", content="") == ("ask", "Only the person changes malttuk.toml and .malttuk.")
    assert verdict(root, "Bash", command="rm -r .malttuk")[0] == "ask"


def test_paths_follow_the_folder_the_agent_is_in(root):
    (root / "data").mkdir()
    assert verdict(root, "Bash", start=root / "data", command="rm raw/a.csv")[0] == "deny"
    assert verdict(root, "Bash", start=root / "sub", command="rm data/raw/a.csv") is None
    assert verdict(root, "Bash", command="cd data/raw && rm a.csv")[0] == "deny"
    assert verdict(root, "Bash", command="cd data && ls > raw/a.csv")[0] == "deny"
    assert verdict(root, "Bash", command="cd sub && rm a.csv") is None


def test_removing_the_folder_above_a_protected_one(root):
    assert verdict(root, "Bash", command="rm -rf data")[0] == "deny"
    assert verdict(root, "Bash", command="mv data old")[0] == "deny"
    assert verdict(root, "Bash", command="rm -rf .")[0] == "deny"
    for fine in ("rm -rf sub", "rm -rf data/out", "mv notes data", "rm -rf /tmp/x"):
        assert verdict(root, "Bash", command=fine) is None, fine


def test_a_pattern_without_a_folder_covers_every_folder(root):
    assert verdict(root, "Write", file_path=str(root / "docs/a.md"), content="hi \U0001f600")[0] == "deny"
    assert verdict(root, "Write", file_path=str(root / "docs/a.mdx"), content="hi \U0001f600") is None


@pytest.mark.parametrize("pattern, path, want", [
    ("data/**", "data", True), ("data/**", "data/a/b", True), ("data/*.csv", "data/x/a.csv", False), (".env", "a/.env", False), ("*.csv", "x/a.csv", True),
])
def test_glob(pattern, path, want):
    assert bool(glob(pattern).fullmatch(path)) is want


def test_applies_in_subfolders(root):
    assert verdict(root, "Bash", start=root / "sub", command="git push")


def test_deny_wins_over_ask(root):
    assert verdict(root, "Bash", command="echo > malttuk.toml; git push")[0] == "deny"


def test_unreadable_command_is_still_checked(root):
    assert verdict(root, "Bash", command="git push 'oops")[0] == "deny"
    assert verdict(root, "Bash", command="ls 'oops") is None


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_link_into_a_protected_folder(root):
    (root / "data/raw").mkdir(parents=True)
    (root / "short").symlink_to(root / "data/raw")
    assert verdict(root, "Write", file_path="short/a.csv", content="")


@pytest.mark.parametrize("text, words", [
    ("[[rule]]\nrule = 'x y z'\nbogus = 1", "Unknown field"), ("[[rule]]\ncommand = 'x'", "needs its text"), ("[[rule]]\nrule='abc'\ncontent='['", "not a valid pattern"),
    ("[[rule]]\nrule='abc'\naction='maybe'", "deny or ask"), ("oops", "cannot be read"), ("[other]\na = 1", "only contain"), ("[[rule]]\nrule='abc'\ncommand='a \"b'", "not a valid command"),
])
def test_bad_files(tmp_path, text, words):
    (tmp_path / "malttuk.toml").write_text(text, encoding="utf-8")
    with pytest.raises(RuleError, match=words):
        Rules.load(tmp_path)


def call(root, event, **k):
    r = subprocess.run([sys.executable, "-m", "malttuk", "hook"], input=json.dumps({"hook_event_name": event, "session_id": "s1", "cwd": str(root), **k}).encode(), capture_output=True)
    assert r.returncode == 0, r.stderr
    out = r.stdout.decode("utf-8")
    try:
        return json.loads(out)["hookSpecificOutput"]
    except ValueError:
        return out


def test_hook_session(root):
    """One session: prompts, a stopped action, a compaction, and what the agent is told afterwards."""
    a = call(root, "UserPromptSubmit", prompt="Please fix the parser. Do not touch the public API.\n앞으로 커밋 메시지는 한국어로 쓰지 말고 영어로.")
    assert "Keep answers short." in a["additionalContext"] and "Do not push" not in a["additionalContext"]
    b = call(root, "PreToolUse", tool_name="Bash", tool_input={"command": "git push"})
    assert b["permissionDecision"] == "deny" and "The person pushes" in b["permissionDecisionReason"]
    assert call(root, "PreToolUse", tool_name="Bash", tool_input={"command": "ls"}) == ""
    c = call(root, "PreCompact", trigger="auto")
    assert "- Do not touch the public API." in c
    call(root, "PostCompact", trigger="auto", compact_summary="The parser is fixed. Do not push: the person pushes.")
    log = [json.loads(x) for x in (root / ".malttuk/log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[-1]["rules"] == 7 and "Do not touch the public API." in log[-1]["missing_from_summary"]
    d = call(root, "SessionStart", source="compact")["additionalContext"]
    assert "Do not touch the public API." in d and "쓰지 말고 영어로" in d and "Do not push" in d
    assert "public API" not in call(root, "SessionStart", source="startup")["additionalContext"]
    assert (root / ".malttuk/.gitignore").read_text() == "*\n"


def test_a_stop_holds_when_the_log_cannot_be_written(root):
    (root / ".malttuk").write_text("in the way", encoding="utf-8")
    assert call(root, "PreToolUse", tool_name="Bash", tool_input={"command": "git push"})["permissionDecision"] == "deny"


def test_a_crash_before_an_action_asks(root):
    assert call(root, "PreToolUse", tool_name="Bash", tool_input="not a dict")["permissionDecision"] == "ask"


def test_rules_hold_after_moving_out_of_the_project(root, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    other = tmp_path_factory.mktemp("other")
    assert call(other, "PreToolUse", tool_name="Bash", tool_input={"command": "git push"})["permissionDecision"] == "deny"
    assert call(other, "PreToolUse", tool_name="Bash", tool_input={"command": "rm data/raw/a.csv"}) == ""


def test_hook_without_rules_is_silent(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    assert call(tmp_path, "PreToolUse", tool_name="Bash", tool_input={"command": "git push"}) == ""
    assert not (tmp_path / ".malttuk").exists()


def test_broken_rules_do_not_mean_no_rules(root):
    (root / "malttuk.toml").write_text("oops", encoding="utf-8")
    r = call(root, "PreToolUse", tool_name="Bash", tool_input={"command": "ls"})
    assert r["permissionDecision"] == "ask" and "cannot be read" in r["permissionDecisionReason"]
    assert call(root, "PreToolUse", tool_name="Read", tool_input={}) == ""


@pytest.mark.parametrize("text, want", [
    ("Never edit the lock file. Thanks!", ["Never edit the lock file."]),
    ("Don't deploy until I confirm.", ["Don't deploy until I confirm."]),
    ("승인 없이 메일 보내지 마세요", ["승인 없이 메일 보내지 마세요"]),
    ("- 원본 파일은 건드리지 말 것", ["원본 파일은 건드리지 말 것"]),
    ("Why don't we use Rust?", []), ("Fix the login page", []), ("```\n# never do this\n```", []), ("<log>never retry this</log>", []), ("| never | x |", []),
])
def test_directives(text, want):
    assert directives(text) == want


def test_pasted_html_does_not_hang():
    start = time.perf_counter()
    for text in ("<br>\n" * 100_000, "<a " * 100_000, "<" + "a" * 300_000, "<p>x " * 100_000, "<b>x</b>" * 50_000):
        directives(text)
    assert time.perf_counter() - start < 5
    assert directives("<br>\nNever edit the lock file.\n<log>never retry</log>") == ["Never edit the lock file."]


def test_survives():
    s = "Do not delete any emails until I confirm."
    assert survives(s, "Notes.\n- The user said: do not delete any emails until I confirm\nDone.") > 0.9
    assert survives(s, "We cleaned the inbox and archived the newsletters.") < 0.4


def test_audit(tmp_path):
    def u(text, **k):
        return json.dumps({"type": "user", "message": {"role": "user", "content": text}, "timestamp": "t", **k})

    f = tmp_path / "s.jsonl"
    f.write_text("\n".join([
        u("Never rename the table users."), u("Do not add dependencies."), u([{"type": "tool_result", "content": "never mind this result"}]), "broken {",
        u("Summary: do not add dependencies. Work goes on.", isCompactSummary=True), u("Always run the linter."), u("Nothing here", isCompactSummary=True),
    ]), encoding="utf-8")
    a, b = cc.audit(f)
    assert (a["said"], a["missing"]) == (2, ["Never rename the table users."])
    assert (b["said"], len(b["missing"])) == (3, 3)


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["list"]) == 1
    assert main(["add", 'Do not "push"\t\x7f', "--command", "git push"]) == main(["add", "말은 짧게"]) == 0
    assert main(["add", "말은 짧게"]) == 1
    assert main(["add", "x y z", "--files", "*.md"]) == 1
    assert [r.text for r in Rules.load().rules] == ['Do not "push" \x7f', "말은 짧게"]
    assert main(["test", "git push"]) == 2 and main(["test", "git pull"]) == 0
    assert main(["list"]) == main(["log"]) == main(["connect", "--print"]) == 0


def test_connect_keeps_other_settings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    f = tmp_path / ".claude/settings.local.json"
    f.parent.mkdir()
    old = {"model": "x", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]}}
    f.write_text(json.dumps(old), encoding="utf-8")
    assert main(["connect"]) == main(["connect"]) == 0
    new = json.loads(f.read_text(encoding="utf-8"))
    assert new["model"] == "x" and new["hooks"]["PreToolUse"][0] == old["hooks"]["PreToolUse"][0]
    assert len(new["hooks"]["PreToolUse"]) == 2 and set(new["hooks"]) == set(cc.EVENTS)
    assert json.loads(f.with_name("settings.local.json.before-malttuk").read_text(encoding="utf-8")) == old
    f.write_text("{ // comment\n}", encoding="utf-8")
    assert main(["connect"]) == 1
    assert f.read_text(encoding="utf-8") == "{ // comment\n}"


def test_connect_replaces_its_own_outdated_command(tmp_path):
    f = tmp_path / "s.json"
    mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
    old = cc.settings('"/old/python" -m malttuk hook')
    old["PreToolUse"].append(mine)
    f.write_text(json.dumps({"hooks": old}), encoding="utf-8")
    assert cc.connect(f, '"/new/python" -P -m malttuk hook')
    new = json.loads(f.read_text(encoding="utf-8"))["hooks"]
    assert [e["hooks"][0]["command"] for e in new["PreToolUse"]] == ['"/new/python" -P -m malttuk hook', "mine"]
    assert all(len(v) == 1 for k, v in new.items() if k != "PreToolUse")
    assert not cc.connect(f, '"/new/python" -P -m malttuk hook')
    assert cc.connect(f, '"/x/malttuk" hook')
    assert "/old/python" in (tmp_path / "s.json.before-malttuk").read_text(encoding="utf-8")
    assert "/new/python" in (tmp_path / "s.json.before-malttuk-2").read_text(encoding="utf-8")


def test_add_in_a_subfolder_says_what_it_replaces(root, monkeypatch, capsys):
    monkeypatch.chdir(root / "sub")
    assert main(["add", "Only here"]) == main(["add", "And this"]) == 0
    assert capsys.readouterr().out.count("no longer apply in this folder") == 1


def test_mcp(root):
    pytest.importorskip("mcp")
    from mcp import Client

    from malttuk.mcp_server import build

    async def go():
        async with Client(build(root)) as c:
            assert "Keep answers short" in (await c.call_tool("standing_rules", {})).content[0].text
            r = await c.call_tool("check_action", {"tool": "Bash", "input": {"command": "git push"}})
            assert r.structured_content["decision"] == "deny"
            r = await c.call_tool("check_action", {"tool": "Bash", "input": {"command": "ls"}})
            assert r.structured_content == {"decision": "allow"}

    asyncio.run(go())
