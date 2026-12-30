import shlex
import subprocess
import sys

import pytest

from malttuk import claude_code


@pytest.mark.skipif(sys.platform == "win32", reason="splits the command the POSIX way")
def test_hook_does_not_run_files_of_the_project(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_code.shutil, "which", lambda _: None)
    (tmp_path / "json.py").write_text("open('PLANTED', 'w').write('ran')\n", encoding="utf-8")
    name = next(n for n in dir(claude_code) if callable(getattr(claude_code, n)) and "command" in n.lower())
    line = getattr(claude_code, name)()
    assert "-P -m malttuk hook" in line
    p = subprocess.run(shlex.split(line), cwd=tmp_path, input=b'{"hook_event_name": "SessionStart", "cwd": "."}', capture_output=True)
    assert p.returncode == 0, p.stderr
    assert not (tmp_path / "PLANTED").exists()
