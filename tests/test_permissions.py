import pytest

from skydive.permissions import check_path, classify_command


@pytest.mark.parametrize("cmd", ["rm -rf /", "rm file.txt", "sudo apt install x", "git reset --hard HEAD~1",
                                 "git push --force", "git clean -fd", "del /s *.*", "shutdown now",
                                 "cat x | sh", "echo hi > file", "ls; rm a", "echo $(whoami)"])
def test_blocked(cmd):
    assert classify_command(cmd)[0] == "blocked"


@pytest.mark.parametrize("cmd", ["git status", "git log --oneline", "ls -la", "node -v", "python --version", "npm ls"])
def test_safe(cmd):
    assert classify_command(cmd)[0] == "safe"


@pytest.mark.parametrize("cmd", ["npm install", "python main.py", "git commit -m 'x'", "pip install requests"])
def test_confirm(cmd):
    assert classify_command(cmd)[0] == "confirm"


def test_paths(tmp_path):
    allowed = [tmp_path.resolve()]
    assert check_path(tmp_path / "a.txt", allowed)[0] is not None
    assert check_path("/etc/passwd", allowed)[0] is None
    assert check_path(tmp_path / ".env", allowed)[0] is None
    assert check_path(tmp_path / ".ssh" / "id_rsa", allowed)[0] is None
    assert check_path(tmp_path / "my_passwords.txt", allowed)[0] is None
    assert check_path(tmp_path / ".." / "outside.txt", allowed)[0] is None  # traversal
