import os
import subprocess
from pathlib import Path

import pytest

from software_factory.cli import main
from software_factory.errors import InfrastructureError
from software_factory.llm import check_credentials
from software_factory.spec import Spec

SLUGIFY = str(Path(__file__).parents[1] / "evals/cases/slugify/spec.toml")


def test_demo_run_ships_and_exits_zero(tmp_path, capsys):
    assert main(["run", SLUGIFY, "--demo", "--mutants", "0", "--out", str(tmp_path)]) == 0
    assert "status: shipped" in capsys.readouterr().out


@pytest.mark.parametrize("content", [None, "name = ", 'name = "x"'])
def test_a_bad_spec_is_an_error_message_not_a_traceback(tmp_path, capsys, content):
    spec = tmp_path / "spec.toml"
    if content is not None:
        spec.write_text(content)
    assert main(["run", str(spec), "--demo", "--out", str(tmp_path)]) == 2
    assert "error: " in capsys.readouterr().err


def test_requirements_must_be_a_list(tmp_path):
    spec = tmp_path / "spec.toml"
    spec.write_text('name = "x"\ngoal = "g"\nrequirements = "Returns 1"\n')
    with pytest.raises(ValueError, match="requirements"):
        Spec.from_toml(spec)


def test_pr_problems_are_found_before_the_run(tmp_path, monkeypatch, capsys):
    """A live run costs money, so an undeliverable one must not start."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    out = tmp_path / "build"
    assert main(["run", SLUGIFY, "--demo", "--out", str(out), "--pr", "generated"]) == 2
    assert "git" in capsys.readouterr().err
    assert not out.exists()


def test_pr_needs_the_gh_cli(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: None if name == "gh" else name)
    out = tmp_path / "build"
    assert main(["run", SLUGIFY, "--demo", "--out", str(out), "--pr", "generated"]) == 2
    assert "gh" in capsys.readouterr().err
    assert not out.exists()


def test_eval_compares_the_arms(tmp_path, capsys):
    assert main(["eval", "--demo", "--only", "slugify", "--baseline", "--mutants", "0",
                 "--out", str(tmp_path)]) == 0  # only the single call's build is wrong
    printed = capsys.readouterr().out
    assert "The factory against one call: 1 run each" in printed
    assert "measures nothing" in printed


@pytest.fixture
def no_credentials(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("ANTHROPIC_"):
            monkeypatch.delenv(name)
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "home"))  # where `ant auth login` keeps a sign-in


@pytest.mark.parametrize("command", [["run", SLUGIFY], ["eval", "--trials", "3"]])
def test_missing_credentials_stop_the_command_before_the_first_run(
    tmp_path, no_credentials, capsys, command
):
    out = tmp_path / "out"
    assert main([*command, "--out", str(out)]) == 2
    printed = capsys.readouterr()
    assert "ant auth login" in printed.err and "ANTHROPIC_API_KEY" in printed.err
    assert len(printed.err.splitlines()) == 1 and "==" not in printed.out
    assert not out.exists()


def test_a_broken_sign_in_is_explained_too(no_credentials, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "missing"))
    with pytest.raises(InfrastructureError, match="can't load.*ant auth login"):
        check_credentials()


def test_any_credential_source_the_sdk_accepts_is_enough(no_credentials, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        with monkeypatch.context() as m:
            m.setenv(name, "x")
            check_credentials()


@pytest.mark.parametrize("options", [
    ["--mutants", "0", "--min-mutation-score", "80"], ["--max-attempts", "0"],
])
def test_options_that_cannot_work_are_refused(tmp_path, options):
    assert main(["run", SLUGIFY, "--demo", "--out", str(tmp_path / "b"), *options]) == 2
