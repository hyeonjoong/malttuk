from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from . import claude_code as cc
from .rules import FILE, RuleError, Rules


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="malttuk", description="Rules for agents that survive compaction and are checked before every action.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def cmd(name, text):
        return sub.add_parser(name, help=text, description=text)

    p = cmd("add", "add a rule to malttuk.toml in this folder")
    p.add_argument("text", help="the rule in plain words")
    p.add_argument("--command", action="append", default=[], metavar="CMD", help='stop this command, such as "git push" or "rm -rf"')
    p.add_argument("--path", action="append", default=[], metavar="GLOB", help="stop changes to these files")
    p.add_argument("--tool", action="append", default=[], metavar="NAME", help='stop this tool, such as "mcp__*__send_message"')
    p.add_argument("--content", action="append", default=[], metavar="REGEX", help="stop new text that matches")
    p.add_argument("--files", action="append", default=[], metavar="GLOB", help="limit --content to these files")
    p.add_argument("--ask", action="store_true", help="ask the person instead of refusing")
    cmd("list", "show the rules that apply here")
    p = cmd("test", "see what the rules say about a command, without running it")
    p.add_argument("command")
    p = cmd("connect", "add the hooks to this project's Claude Code settings")
    p.add_argument("--shared", action="store_true", help="use .claude/settings.json, which is committed, instead of settings.local.json")
    p.add_argument("--print", action="store_true", dest="show", help="only print the hooks")
    p = cmd("audit", "find instructions that went missing when a session was compacted")
    p.add_argument("transcript", nargs="+", type=Path, help="Claude Code session files (.jsonl)")
    p.add_argument("--quiet", action="store_true", help="print counts only, not the sentences")
    cmd("log", "show what was stopped and what compactions left out")
    cmd("hook", "answer a Claude Code hook (used by the settings)")
    cmd("serve", "offer the rules to other agents over MCP")
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        return cc.hook()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return run(a)
    except (RuleError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def _need() -> Rules:
    r = Rules.load()
    if r is None:
        raise RuleError(f'There is no {FILE} here. Start with: malttuk add "Do not push without asking" --command "git push"')
    return r


def run(a) -> int:
    if a.cmd == "add":
        above = Rules.find("..") if not Path(FILE).exists() else None
        r = Rules.append(".", a.text, "ask" if a.ask else "deny", command=a.command, path=a.path, tool=a.tool, content=a.content, files=a.files)
        print(f"Added to {FILE}: {r.text}")
        print("It is checked before every action." if r.enforced else "It has no check, so it is a reminder that agents see with every message.")
        if above:
            print(f"Note: the rules in {above / FILE} no longer apply in this folder, because only the closest file counts.")
    elif a.cmd == "list":
        print(cc.rule_text(_need()) or "No rules yet.")
    elif a.cmd == "test":
        hit = _need().check("Bash", {"command": a.command})
        print(f"{hit[0].action}: {hit[0].text} ({hit[1]})" if hit else "allow")
        return 2 if hit else 0
    elif a.cmd == "connect":
        if a.show:
            print(json.dumps({"hooks": cc.settings(cc.default_command())}, indent=2))
            return 0
        f = Path(".claude") / ("settings.json" if a.shared else "settings.local.json")
        new = cc.connect(f, "malttuk hook" if a.shared else None)
        print(f"{'Added the hooks to' if new else 'The hooks are already in'} {f}. New sessions in this folder will use them.")
    elif a.cmd == "audit":
        said = lost = n = 0
        for t in a.transcript:
            for r in cc.audit(t):
                n, said, lost = n + 1, said + r["said"], lost + len(r["missing"])
                if not a.quiet:
                    print(f"{t.name}  {r['at']}: {len(r['missing'])} of {r['said']} instructions are missing from the summary")
                    for s in r["missing"]:
                        print(f"    {s}")
        print(f"{n} compactions. {lost} of {said} instructions missing" + (f" ({lost / said:.0%})." if said else "."))
        print("This compares wording. An instruction that was rephrased can be counted as missing.")
    elif a.cmd == "log":
        f = _need().root / ".malttuk" / "log.jsonl"
        for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else []:
            e = json.loads(line)
            if e["event"] == "stopped":
                print(f"{e['at']}  {e['action']}  {e['rule']}  ({e['why']})")
            else:
                print(f"{e['at']}  compacted: {len(e['missing_from_summary'])} of {e['rules']} instructions left out of the summary")
    elif a.cmd == "serve":
        from .mcp_server import build

        build().run()
    return 0
