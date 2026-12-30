"""malttuk: rules for agents that survive compaction and are checked before every action."""

from .rules import Rule, RuleError, Rules

__version__ = "0.1.1"
__all__ = ["Rule", "RuleError", "Rules", "__version__"]
