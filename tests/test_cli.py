import subprocess
from pathlib import Path

import pytest

from software_factory.cli import main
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


@pytest.mark.parametrize("options", [
    ["--mutants", "0", "--min-mutation-score", "80"], ["--max-attempts", "0"],
])
def test_options_that_cannot_work_are_refused(tmp_path, options):
    assert main(["run", SLUGIFY, "--demo", "--out", str(tmp_path / "b"), *options]) == 2
