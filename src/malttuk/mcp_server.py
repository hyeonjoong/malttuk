"""The same rules for agents without hooks. They have to ask, so this is weaker than a hook."""

from __future__ import annotations

from typing import Any

from . import __version__
from .claude_code import rule_text
from .rules import RuleError, Rules

GUIDE = """A person keeps standing rules for this project here, outside the conversation.
Call standing_rules when you start, after your context was shortened, and before a large or irreversible step.
Call check_action before you run a command, write a file or send something. If it is stopped, do not look for another way. Ask the person."""


def build(start="."):
    try:
        from mcp.server import MCPServer
    except ImportError as e:
        raise RuleError('MCP support is not installed. Run: pip install "malttuk[mcp]"') from e
    app = MCPServer("malttuk", instructions=GUIDE, version=__version__, log_level="WARNING")

    def load() -> Rules:
        r = Rules.load(start)
        if r is None:
            raise RuleError("There is no malttuk.toml here.")
        return r

    @app.tool()
    def standing_rules() -> str:
        """The person's current rules for this project."""
        try:
            return rule_text(load()) or "No rules are set."
        except RuleError as e:
            return str(e)

    @app.tool()
    def check_action(tool: str, input: dict[str, Any]) -> dict[str, Any]:
        """Check one action before doing it. Examples: tool "Bash" with {"command": "git push"},
        tool "Write" with {"file_path": "notes.md", "content": "..."}."""
        try:
            hit = load().check(tool, input)
        except RuleError as e:
            return {"decision": "ask", "reason": str(e)}
        return {"decision": hit[0].action, "rule": hit[0].text, "reason": hit[1]} if hit else {"decision": "allow"}

    return app
