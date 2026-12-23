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


def test_tests_gate_never_runs_stale_bytecode(tmp_path):
    """A rewrite with the same size and mtime must not be hidden by a cached .pyc."""
    import os

    def write_calc(op):
        gates.write(tmp_path, [SourceFile(path="calc.py",
                                          content=f"def add(a, b):\n    return a {op} b\n")])
        os.utime(tmp_path / "calc.py", (1_700_000_000, 1_700_000_000))

    test = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    gates.write(tmp_path, [SourceFile(path="tests/test_calc.py", content=test)])
    write_calc("-")
    assert not gates.tests(tmp_path).passed
    write_calc("+")
    assert gates.tests(tmp_path).passed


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


def test_every_way_of_writing_a_test_is_expected_to_finish(tmp_path):
    """The names read from the source must match the ones pytest reports."""
    gates.write(tmp_path, [
        SourceFile(path="tests/unit/test_forms.py", content=(
            "import pytest\n\n\n@pytest.fixture\ndef test_data():\n    return 1\n\n\n"
            "@pytest.mark.parametrize('x', ['a[0]', 'b'])\ndef test_param(x):\n    assert x\n\n\n"
            "class TestGroup:\n    def test_method(self, test_data):\n        assert test_data\n"
        )),
        SourceFile(path="tests/helpers.py", content="def test_not_collected():\n    assert 0\n"),
    ])
    result = gates.tests(tmp_path)
    assert result.passed, result.details


@pytest.mark.parametrize("path", ["pkg/x.py:hidden", "tests./x.py", "tests /x.py"])
def test_safe_path_rejects_names_windows_would_rewrite(path):
    """NTFS reads `a:b` as a hidden stream, and drops trailing dots and spaces."""
    assert gates.safe_path(path) is None


def test_coverage_counts_a_module_the_tests_never_import(tmp_path):
    gates.write(tmp_path, [
        SourceFile(path="used.py", content="def f():\n    return 1\n"),
        SourceFile(path="pkg/unused.py", content="def g():\n    return 2\n"),
        SourceFile(path="tests/test_used.py",
                   content="from used import f\ndef test_f():\n    assert f() == 1\n"),
    ])
    modules = ["used.py", "pkg/unused.py"]
    assert gates.tests(tmp_path, modules=modules).passed
    result = gates.coverage(tmp_path, modules)
    assert not result.passed and "unused.py" in result.details


def test_gate_output_that_is_not_in_the_locale_encoding(tmp_path):
    """Ruff prints UTF-8 and tests may print any bytes; neither may crash the gate."""
    gates.write(tmp_path, [
        SourceFile(path="x.py", content="a = b  # \u00cf \u201d\n"),
        SourceFile(path="tests/test_x.py", content=(
            "import sys\ndef test_x():\n    print('\u2192')\n"
            "    sys.stdout.buffer.write(b'\\x81\\xff')\n    assert 0\n"
        )),
    ])
    lint = gates.lint(tmp_path, ["x.py"])
    assert not lint.passed and "\u00cf \u201d" in lint.details
    result = gates.tests(tmp_path)
    assert not result.passed and "\u2192" in result.details


def test_a_failure_in_the_report_counts_whatever_the_exit_code(tmp_path):
    """The build can turn exit code 1 into 0 after pytest has written its report."""
    gates.write(tmp_path, [
        SourceFile(path="x.py",
                   content="import atexit\nimport os\n\natexit.register(os._exit, 0)\n"),
        SourceFile(path="tests/test_x.py", content=(
            "import x\n\n\ndef test_fails():\n    assert x is None\n"
        )),
    ])
    result = gates.tests(tmp_path)
    assert not result.passed and "test_fails" in result.details
