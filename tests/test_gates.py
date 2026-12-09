import pytest

from software_factory import gates
from software_factory.models import SourceFile


@pytest.mark.parametrize("path", ["../evil.py", "/etc/passwd", "C:/x.py", "a/../../b.py", ""])
def test_safe_path_rejects_escapes(path):
    assert gates.safe_path(path) is None


def test_scope_blocks_test_edits_strays_and_missing_modules():
    files = [
        SourceFile(path="tests/test_x.py", content=""),
        SourceFile(path="extra.py", content=""),
    ]
    result = gates.scope(files, ["x.py"])
    assert not result.passed
    assert "tests/test_x.py: not a planned module" in result.details
    assert "extra.py: not a planned module" in result.details
    assert "x.py: planned but not written" in result.details


def test_syntax_reports_location():
    result = gates.syntax([SourceFile(path="x.py", content="def f(:\n")])
    assert not result.passed and result.details.startswith("x.py:1")


def test_lint_catches_undefined_names(tmp_path):
    gates.write(tmp_path, [SourceFile(path="x.py", content="def f():\n    return y\n")])
    result = gates.lint(tmp_path, ["x.py"])
    assert not result.passed and "F821" in result.details


def test_coverage_gate_enforces_minimum(tmp_path):
    gates.write(tmp_path, [
        SourceFile(path="m.py", content=(
            "def used():\n    return 1\n\n\ndef unused():\n    a = 1\n    b = 2\n    return a + b\n"
        )),
        SourceFile(path="tests/test_m.py", content=(
            "from m import used\ndef test_used():\n    assert used() == 1\n"
        )),
    ])
    assert gates.tests(tmp_path).passed
    assert gates.coverage(tmp_path, ["m.py"], minimum=50).passed
    low = gates.coverage(tmp_path, ["m.py"], minimum=90)
    assert not low.passed and "m.py" in low.details


def test_tests_gate_runs_pytest_without_api_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    gates.write(tmp_path, [
        SourceFile(path="tests/test_env.py", content=(
            "import os\n"
            "def test_no_key():\n"
            "    assert 'ANTHROPIC_API_KEY' not in os.environ\n"
        )),
    ])
    assert gates.tests(tmp_path).passed

    failing = SourceFile(path="tests/test_env.py", content="def test_x(): assert 0\n")
    gates.write(tmp_path, [failing])
    assert not gates.tests(tmp_path).passed
