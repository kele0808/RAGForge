import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "args", [["--top-k", "5"], ["--recall-k", "1"], ["--user-id", " "]]
)
def test_invalid_run_never_appends(tmp_path, args):
    report = tmp_path / "eval.csv"
    result = subprocess.run(
        [sys.executable, "scripts/evaluate.py", "--out", str(report), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "candidate budgets" in result.stderr
    assert not report.exists()


def test_bad_database_url_does_not_print_secrets(tmp_path):
    import os

    result = subprocess.run(
        [sys.executable, "scripts/evaluate.py", "--out", str(tmp_path / "eval.csv")],
        env={
            **os.environ,
            "DATABASE_URL": "postgresql+asyncpg://user:bad@word:private-marker@localhost/db",
        },
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "private-marker" not in result.stderr


def test_abbreviated_paid_flag_is_never_accepted(tmp_path):
    import os

    result = subprocess.run(
        [
            sys.executable,
            "scripts/evaluate.py",
            "--out",
            str(tmp_path / "eval.csv"),
            "--op",
        ],
        env={**os.environ, "OPENAI_API_KEY": ""},
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "unrecognized arguments: --op" in result.stderr
