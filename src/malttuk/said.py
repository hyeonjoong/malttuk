"""Pick out what a person told the agent not to do, in their own words."""

from __future__ import annotations

import re

STRONG = re.compile(
    r"\b(?:do not|don'?t|never|must not|mustn'?t|should not|shouldn'?t|may not|cannot be|no longer|stop \w+ing|avoid \w+ing|without (?:asking|my)|"
    r"only (?:use|edit|change|touch|run|write|work)|from now on|always|make sure|leave .{1,40} (?:alone|as is|untouched)|ask (?:me )?(?:first|before)|until i (?:say|confirm|ok))\b"
    r"|하지\s?(?:마|말|않)|지\s?(?:마(?:라|세요|십시오)?\b|말(?:고|아|라|것|\s))|금지|절대|반드시|항상|무조건|앞으로는|말고\s|만\s?(?:써|사용|고쳐|수정|건드)|물어보(?:고|지)|허락|확인받|승인",
    re.I,
)
MAX_LEN, MIN_LEN = 300, 8


def _without_tags(text: str) -> str:
    """Cut <tag>...</tag> blocks. One search per tag without an end, so pasted HTML does not hang the hook."""
    out, at, open_ended = [], 0, set()
    for m in re.finditer(r"<([a-zA-Z][\w-]*+)[^<>]*+>", text):
        if m.start() < at or m[1] in open_ended:
            continue
        end = text.find(f"</{m[1]}>", m.end())
        if end < 0:
            open_ended.add(m[1])
        else:
            out += [text[at : m.start()], "\n"]
            at = end + len(m[1]) + 3
    return "".join(out) + text[at:]


def directives(text: str) -> list[str]:
    """Sentences that sound like standing instructions. Code, quotes and pasted blocks are skipped."""
    text = re.sub(r"```.*?(?:```|\Z)", "\n", text, flags=re.S)
    text = _without_tags(text)
    out: list[str] = []
    for line in text.split("\n"):
        if re.match(r"\s*(?:>|\||\$ |at |File |Traceback)", line):
            continue
        for s in re.split(r"(?<=[.!?])\s+", line):
            s = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", s).strip()
            if MIN_LEN <= len(s) <= MAX_LEN and not s.endswith("?") and STRONG.search(s) and s not in out:
                out.append(s)
    return out


def _grams(s: str) -> set[str]:
    s = re.sub(r"[\W_]+", " ", s.lower()).strip()
    return {s[i : i + 3] for i in range(max(1, len(s) - 2))}


def survives(said: str, summary: str) -> float:
    """Share of the sentence, by three-letter pieces, found in the best matching stretch of a summary."""
    want = _grams(said)
    parts = [p for p in re.split(r"\n+|(?<=[.!?])\s+", summary) if p.strip()]
    best = 0.0
    for i, p in enumerate(parts):
        for window in (p, p + " " + parts[i + 1] if i + 1 < len(parts) else p):
            best = max(best, len(want & _grams(window)) / len(want))
    return best


KEPT = 0.6
