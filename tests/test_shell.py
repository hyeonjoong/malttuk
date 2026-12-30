import pytest

from malttuk.shell import commands, matches, written_paths


def hit(line, pattern):
    return any(matches(c, pattern) for c in commands(line))


@pytest.mark.parametrize("line", [
    "git push", "git push origin main", "git -C /tmp/x push", "git -c a.b=c push -f", "cd x && git push", "true; git push", "make || git push",
    "sudo -u bob git push", "GIT_TRACE=1 git push", "env A=1 git push", "/usr/bin/git push", "bash -c 'git push'", "sh -lc \"cd a && git push\"",
    "eval 'git push'", "echo $(git push)", 'echo "$(git push)"', "echo `git push`", "nohup git push &", "timeout -k 5 30 git push", "(git push)",
    "if true; then git push; fi", "git \\\n push", "bash <<EOF\ngit push\nEOF", "echo hi\ngit push", "find . -name x -exec git push \\;", "ls | xargs -n 1 git push",
    "for x in a; do git push $x; done", "bash -c \"bash -c 'git push'\"", "! git push", "cat <<EOF\n$(git push)\nEOF", "git push>log", "true&&git push",
    "diff <(git push) x", "watch -n 5 git push", "function f { git push; }; f", "f() { git push; }; f", "case x in x) git push;; esac", "git pu''sh", "\\git push",
    "cat <<<hello\ngit push", "echo $((1<<n))\ngit push", 'echo "see <<EOF"\ngit push', "ls # don't worry\ngit push # it's ok", 'echo "$(echo "a # b")"; git push',
    "echo $# ${#x}; git push", "# it's a note\ngit push",
])
def test_finds_the_command(line):
    assert hit(line, "git push")


@pytest.mark.parametrize("line", [
    "git status", "git commit -m 'push later'", "git commit -m push", "echo git push", "echo 'git push'", "grep -r 'git push' .", "git stash push", "git log --grep push",
    "cat <<'EOF'\ngit push\nEOF", "git commit -F - <<EOF\nthen git push\nEOF", "legit push", "git-push-helper", "echo 'a; git push'", "gitk push", "ls # git push",
    "ls # first; git push", "# don't use git push here\nls", "cat <<'EOF' > x\nit's\ngit push\nEOF\nls",
])
def test_ignores_mentions(line):
    assert not hit(line, "git push")


@pytest.mark.parametrize("line, pattern, want", [
    ("rm -rf x", "rm -rf", True), ("rm -fr x", "rm -rf", True), ("rm -r -f x", "rm -rf", True), ("rm -Rf x", "rm -rf", False), ("rm -r x", "rm -rf", False),
    ("git push --force", "git push --force", True), ("git push origin main --force", "git push --force", True), ("git push", "git push --force", False),
    ("git push --force-with-lease", "git push --force", False), ("npm publish --tag=x", "npm publish --tag", True), ("gh -R a/b pr merge 3", "gh pr merge", True),
    ("gh pr list", "gh pr merge", False), ("aws s3 rm s3://b", "aws * rm", True), ("pip install x", "pip*", True), ("git push origin main", "git push origin main", True),
    ("git push origin dev", "git push * main", False), ("docker compose -f prod.yml -p x down", "docker compose down", True),
    ("docker-compose -f prod.yml down", "docker-compose down", True),
    ("docker compose -f prod.yml up", "docker compose down", False), ("aws --output json s3 rm s3://b", "aws s3 rm", True),
])
def test_patterns(line, pattern, want):
    assert hit(line, pattern) is want


@pytest.mark.parametrize("line, path", [
    ("echo x > a.txt", "a.txt"), ("echo x >>a.txt", "a.txt"), ("rm -f a.txt", "a.txt"), ("cat b | tee a.txt", "a.txt"), ("sed -i '' s/a/b/ a.txt", "a.txt"),
    ("cp b a.txt", "a.txt"), ("mv a.txt b", "a.txt"), ("git checkout -- a.txt", "a.txt"), ("cmd 2> a.txt", "a.txt"), ("echo x > 'a.txt'", "a.txt"),
    ("make &> a.txt", "a.txt"), ("make > 'my file.txt'", "my file.txt"), ("find d -name '*.csv' -delete", "d"), ("rm -rf d/", "d/**"), ("mv d e", "d/**"),
])
def test_written_paths(line, path):
    assert path in written_paths(line)


@pytest.mark.parametrize("line", ["cat a.txt", "cp a.txt b", "grep x a.txt", "sed s/a/b/ a.txt", "ls 2>&1", "test 3 -gt 2", "grep '>' a.txt | grep \"x\"", "grep \">\" a.txt"])
def test_reading_is_not_writing(line):
    assert "a.txt" not in written_paths(line) and "&1" not in written_paths(line)


def test_unreadable_lines_raise():
    with pytest.raises(ValueError):
        commands("echo 'unfinished")
