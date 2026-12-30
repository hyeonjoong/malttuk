"""Find the commands inside a shell line, so a rule about `git push` does not trip on a message that mentions it."""

from __future__ import annotations

import os
import re
import shlex
from fnmatch import fnmatchcase

SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# Words that run the command that follows them, with the options of theirs that take a value.
WRAPPERS = {
    "sudo": {"-u", "-g", "-C", "-p"}, "env": {"-u", "-C", "-S"}, "command": set(), "exec": {"-a"}, "nohup": set(), "time": {"-f", "-o"},
    "nice": {"-n"}, "xargs": {"-n", "-P", "-I", "-L", "-d", "-s", "-a", "-E"}, "timeout": {"-s", "-k"}, "stdbuf": {"-i", "-o", "-e"}, "setsid": set(),
    "caffeinate": {"-t", "-w"}, "builtin": set(), "doas": {"-u"}, "watch": {"-n"},
}
# Options that come before the subcommand and take a value.
VALUES = {
    "git": {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}, "gh": {"-R", "--repo"}, "docker": {"-H", "--host", "-c", "--context", "-l"},
    "docker-compose": {"-f", "--file", "-p", "--project-name", "--profile", "--env-file", "--project-directory"},
    "kubectl": {"-n", "--namespace", "--context", "--kubeconfig", "-s"}, "npm": {"--prefix", "-w", "--workspace"}, "terraform": set(),
    "aws": {"--profile", "--region", "--output", "--endpoint-url", "--query"},
}
ASSIGN = re.compile(r"^[A-Za-z_]\w*\+?=")
WORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "("}
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")
QUOTED = r"""'[^']*+'|"(?:[^"\\]|\\.)*+"|\\."""
PIECE = re.compile(QUOTED, re.S)
TOKEN = re.compile(r"[ \t\r\n]++|([;&|()<>]++)|((?:[^ \t\r\n;&|()<>'\"\\]++|" + QUOTED + ")++)", re.S)
WRITERS = {"rm", "rmdir", "mv", "cp", "tee", "truncate", "chmod", "chown", "ln", "touch", "dd", "install", "shred", "unlink", "rsync", "patch"}


def _strip_heredocs(text: str) -> tuple[str, list[str]]:
    """Take heredoc bodies out. Bodies fed to a shell are returned as commands of their own."""
    lines, out, run, i = text.split("\n"), [], [], 0
    last = {line.strip(): n for n, line in enumerate(lines)}
    while i < len(lines):
        line = lines[i]
        i += 1
        # Without a closing line it is no heredoc but something like $((1<<n)), and what follows are commands.
        docs = [m for m in HEREDOC.finditer(line) if last.get(m[2], 0) >= i]
        out.append(HEREDOC.sub(" ", line) if docs else line)
        for m in docs:
            body = []
            while i < len(lines) and lines[i].strip() != m[2]:
                body.append(lines[i])
                i += 1
            i += 1
            head = re.split(r"[|;&]", line[: m.start()])[-1].split()
            if head and head[0].rsplit("/", 1)[-1] in SHELLS:
                run.append("\n".join(body))
            elif not m[1]:
                run += _substitutions("\n".join(body))
    return "\n".join(out), run


def _strip_comments(text: str) -> str:
    """Take comments out, so that an apostrophe in one does not start a quote that hides the next line."""
    out, i, quotes = [], 0, [""]  # one open quote per level of ( )
    while i < len(text):
        c, quote = text[i], quotes[-1]
        if c == "\\" and quote != "'":
            out.append(text[i : i + 2])
            i += 2
            continue
        if c == "(" and (not quote or quote == '"' and text[i - 1] == "$"):
            quotes.append("")
        elif quote:
            quotes[-1] = "" if c == quote else quote
        elif c in "'\"":
            quotes[-1] = c
        elif c == ")" and len(quotes) > 1:
            quotes.pop()
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _substitutions(text: str) -> list[str]:
    """Commands inside $( ) and backticks, which run even inside double quotes, and inside <( ) and >( )."""
    out, i, single, double = [], 0, False, False
    while i < len(text):
        c = text[i]
        if c == "\\" and not single:
            i += 2
            continue
        if c == "'" and not double:
            single = not single
        elif c == '"' and not single:
            double = not double
        elif not single and text[i : i + 2] in ("$(", "<(", ">(") and not text.startswith("$((", i) and not (double and c != "$"):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            out.append(text[i + 2 : j - 1])
            i = j
            continue
        elif not single and c == "`":
            j = text.find("`", i + 1)
            if j > 0:
                out.append(text[i + 1 : j])
                i = j
        i += 1
    return out


def _words(text: str) -> list[str]:
    """Split as shlex does with punctuation_chars, in linear time. The time shlex needs grows with the square of the length of a word."""
    out, at = [], 0
    while at < len(text):
        m = TOKEN.match(text, at)
        if not m:
            raise ValueError("No closing quotation")
        at = m.end()
        if m[1]:
            out.append(m[1])
        elif m[2]:
            out.append(PIECE.sub(_unquote, m[2]))
    return out


def _unquote(m: re.Match) -> str:
    p = m[0]
    if p[0] == "'":
        return p[1:-1]
    return re.sub(r'\\(["\\])', r"\1", p[1:-1]) if p[0] == '"' else p[1:]


def commands(text: str, depth: int = 0) -> list[list[str]]:
    """Every simple command as a list of words. Raises ValueError when the line cannot be read."""
    if depth > 6:
        raise ValueError("nested too deeply")
    text, inner = _strip_heredocs(text.replace("\\\n", " "))
    text = _strip_comments(text)
    inner += _substitutions(text)
    found, now = [], []
    for w in [*_words(text.replace("\n", " ; ")), ";"]:
        if w and set(w) <= set(";&|()"):
            if now:
                found.append(now)
            now = []
        else:
            now.append(w)
    out = []
    for c in found:
        c = _unwrap(c)
        if not c:
            continue
        out.append(c)
        name = c[0].rsplit("/", 1)[-1]
        if name in SHELLS:
            for i, w in enumerate(c[1:], 1):
                if re.fullmatch(r"-[a-z]*c", w) and i + 1 < len(c):
                    inner.append(c[i + 1])
                    break
        elif name == "eval":
            inner.append(" ".join(c[1:]))
        elif name == "find":
            for i, w in enumerate(c):
                if w in ("-exec", "-execdir", "-ok"):
                    inner.append(shlex.join([x for x in c[i + 1 :] if x not in (";", "+")]))
    for t in inner:
        out += commands(t, depth + 1)
    return out


def _unwrap(c: list[str]) -> list[str]:
    while c:
        if ASSIGN.match(c[0]) or c[0] in WORDS:
            c = c[1:]
            continue
        if c[0] == "function":
            c = c[2:]
            continue
        name = c[0].rsplit("/", 1)[-1]
        if name not in WRAPPERS or len(c) == 1:
            return c
        i = 1
        while i < len(c) and (c[i].startswith("-") or ASSIGN.match(c[i])):
            i += 2 if c[i] in WRAPPERS[name] else 1
        if name == "timeout":
            i += 1
        c = c[i:]
    return c


def _split(args: list[str], name: str) -> tuple[list[str], list[str]]:
    """Separate plain words from flags."""
    words, flags, i = [], [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            words += args[i + 1 :]
            break
        if a.startswith("-") and len(a) > 1:
            if not words and a in VALUES.get(name, ()) or name == "docker" and words == ["compose"] and a in VALUES["docker-compose"]:
                i += 1
            else:
                flags.append(a)
        elif a not in ("<", ">", ">>", "<<<"):
            words.append(a)
        i += 1
    return words, flags


def _short(flags: list[str]) -> set[str]:
    return {ch for f in flags if re.fullmatch(r"-[A-Za-z]+", f) for ch in f[1:]}


def matches(command: list[str], pattern: str) -> bool:
    """`git push --force` matches the program, then its words in order from the first, then flags anywhere. Words may use * and ?."""
    want = shlex.split(pattern)
    name = command[0].rsplit("/", 1)[-1]
    if not want or not fnmatchcase(name, want[0]):
        return False
    words, flags = _split(command[1:], name)
    w_words, w_flags = _split(want[1:], want[0])
    if len(words) < len(w_words) or not all(fnmatchcase(a, b) for a, b in zip(words, w_words, strict=False)):
        return False
    if not _short(w_flags) <= _short(flags):
        return False
    longs = [f for f in w_flags if not re.fullmatch(r"-[A-Za-z]+", f)]
    return all(any(f == x or f.startswith(x + "=") for f in flags) for x in longs)


def written_paths(text: str) -> list[str]:
    """Paths a shell line plainly writes to or removes. A best effort: programs can write files in ways no parser sees.
    A folder that is removed or moved also comes back as folder/**, because everything in it goes along."""
    out = re.findall(r"""(?:^|[^0-9&<>=-]|&(?=>))\d?>{1,2}\|?\s*(?:"([^"\s][^"\n]*)"|'([^'\s][^'\n]*)'|([^\s'"&;|()<>]+))""", text)
    redirected = ["".join(p) for p in out]
    paths, here, been = [], "", [""]
    for c in commands(text):
        name = c[0].rsplit("/", 1)[-1]
        words, flags = _split(c[1:], name)
        before = len(paths)
        if name in ("cd", "pushd"):
            here = os.path.join(here, words[0]) if words and words[0] != "-" else ""
            been.append(here)
        elif name == "popd":
            here = ""
        elif name == "find" and "-delete" in c:
            paths += words
        elif name in WRITERS:
            paths += [w.removeprefix("of=") for w in (words[-1:] if name in ("cp", "rsync", "install") else words)]
            if name == "mv" or name == "rm" and (_short(flags) & {"r", "R"} or "--recursive" in flags):
                paths += [w.rstrip("/") + "/**" for w in (words[:-1] if name == "mv" else words)]
        elif name in ("sed", "perl", "gsed") and any(f.startswith("-") and "i" in f for f in flags):
            paths += words
        elif name == "git" and words[:1] in (["rm"], ["mv"], ["checkout"], ["restore"]):
            paths += words[1:]
        paths[before:] = [_at(here, p) for p in paths[before:]]
    # The order of redirections and cd is not known here, so every folder of the line counts.
    return paths + [_at(d, p) for p in redirected for d in dict.fromkeys(been)]


def _at(folder: str, path: str) -> str:
    return path if path.startswith("~") else os.path.join(folder, path)
