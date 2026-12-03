"""Tests for the opt-in context-mode permission hook."""

import importlib.util
from pathlib import Path

import pytest

HOOK_PATH = Path(__file__).resolve().parents[1] / "hooks" / "context_mode_permission.py"
spec = importlib.util.spec_from_file_location("context_mode_permission", HOOK_PATH)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("/bin/ls", [["/bin/ls"]]),
        ("  echo '' \"a b\"; /bin/ls\n", [["echo", "", "a b"], ["/bin/ls"]]),
        (
            "cd /tmp && /bin/ls | /usr/bin/head -20 || echo none",
            [["cd", "/tmp"], ["/bin/ls"], ["/usr/bin/head", "-20"], ["echo", "none"]],
        ),
        (
            "'/usr/bin/grep' 'a|b(c); rm x > y &' file",
            [["/usr/bin/grep", "a|b(c); rm x > y &", "file"]],
        ),
        ("echo '$HOME \\ literal'", [["echo", "$HOME \\ literal"]]),
        ("/bin/ls;", [["/bin/ls"]]),
    ],
)
def test_lexer_accepts_literal_commands(code, expected):
    assert hook.parse_commands(code) == expected


@pytest.mark.parametrize(
    "code",
    [
        "",
        " ",
        "; /bin/ls",
        "/bin/ls;;echo hi",
        "/bin/ls &&",
        "/bin/ls | | echo hi",
        "/bin/ls ||| echo hi",
        "/bin/ls & echo hi",
        "/bin/ls |& echo hi",
        "echo $(id)",
        "echo `id`",
        'echo "$HOME"',
        "echo >file",
        "echo <file",
        "(echo hi)",
        "{ echo hi; }",
        "X=1 echo hi",
        "echo hi # comment",
        "/bin/ls *",
        "/bin/ls a?",
        "/bin/ls [ab]",
        "cd ~/src",
        "echo \\$HOME",
        'echo "\\$HOME"',
        "echo \\\nhi",
        "echo 'unterminated",
        'echo "unterminated',
        "echo hi\r",
        "echo hi\x7f",
        "echo hi\x00",
        "echo hi\n\n/bin/ls",
        "if echo hi; then echo ok; fi",
    ],
)
def test_lexer_rejects_uncertain_syntax(code):
    with pytest.raises(hook.UnsafeShell):
        hook.parse_commands(code)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("/usr/bin/grep -rn foo src | /usr/bin/head -20", True),
        ("/usr/bin/sed -n '5p' notes.txt", True),
        ("cd /tmp; /bin/ls -la", True),
        ("grep -rn foo src", False),
        ("/tmp/grep foo src", False),
        ("/usr/bin/sed -n '1p;w out' file", False),
        ("/usr/bin/sed -n 1p *", False),
        ("/bin/ls && rm file", False),
        ("/usr/bin/grep foo file > out", False),
        ("/usr/bin/grep --filter=command foo file", False),
        ("echo $(id)", False),
        ("/usr/bin/grep -Eiv 'a|b' ./-file", True),
        ("/usr/bin/grep -- foo file", True),
        ("/usr/bin/grep foo -file", False),
        ("/usr/bin/grep -e foo file", False),
        ("/usr/bin/grep -f file foo", False),
        ("/usr/bin/grep", False),
        ("/usr/bin/sed -n 1,20p file", True),
        ("/usr/bin/sed -n ١p file", False),
        ("/usr/bin/sed -n 1p -i file", False),
        ("/usr/bin/head -n 5 file", True),
        ("/usr/bin/tail -c20 file", True),
        ("/usr/bin/tail -f file", False),
        ("/usr/bin/head -n +5 file", False),
        ("/usr/bin/head -n file", False),
        ("/usr/bin/cut -c 1-3,5- file", True),
        ("/usr/bin/cut -f1,2 -d ':' -s file", True),
        ("/usr/bin/cut -c 0 file", False),
        ("/usr/bin/cut -c 1 -d : file", False),
        ("/usr/bin/cut -f1 -d ab file", False),
        ("/usr/bin/wc -clw file", True),
        ("/usr/bin/wc --files0-from=x", False),
        ("/bin/ls -aAlhdF ./-file", True),
        ("/usr/bin/ls --help", False),
        ("cd relative", False),
        ("cd /tmp /var", False),
        ("echo hello world", True),
        ("echo -n hello", False),
        ("echo 'literal\\backslash'", False),
        ("/usr/bin/grep '$HOME' file", True),
        ("/usr/bin/grep 'a\\b' file", True),
        ("/bin/ls; /bin/ls > file", False),
        ("/bin/ls && /usr/bin/tail -f file", False),
    ],
)
def test_policy(code, expected):
    assert hook.is_read_only_shell(code) is expected
