import subprocess

import pytest

from software_factory.delivery import open_pull_request
from software_factory.pipeline import RunReport


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    for k, v in [("user.name", "t"), ("user.email", "t@example.com")]:
        git("config", k, v, cwd=work)
    git("commit", "-q", "--allow-empty", "-m", "init", cwd=work)
    git("remote", "add", "origin", str(remote), cwd=work)
    return work


def test_pull_request_pushes_a_branch_and_leaves_checkout_alone(repo, tmp_path):
    build = tmp_path / "build"
    (build / "tests").mkdir(parents=True)
    (build / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (build / "factory-report.json").write_text("{}\n")
    report = RunReport(spec="calc", status="shipped", plan="One module.", files=["calc.py"])
    calls = []

    url = open_pull_request(report, build, repo, "generated/calc",
                            open_pr=lambda *a: calls.append(a) or "https://example/pr/1")

    assert url == "https://example/pr/1"
    _, branch, title, body = calls[0]
    assert branch.startswith("factory/calc-") and title == "factory: calc"
    assert "`calc` (shipped)" in body
    remote_files = git("ls-tree", "-r", "--name-only", f"origin/{branch}", cwd=repo)
    assert "generated/calc/calc.py" in remote_files.splitlines()
    assert git("branch", "--show-current", cwd=repo) == "main"
    assert git("status", "--porcelain", cwd=repo) == ""


def test_only_shipped_builds_are_delivered(repo, tmp_path):
    with pytest.raises(ValueError, match="only shipped"):
        open_pull_request(RunReport(spec="x", status="rejected"), tmp_path, repo, "out")


def test_only_the_shipped_files_go_into_the_pull_request(repo, tmp_path):
    build = tmp_path / "build"
    (build / "other-run").mkdir(parents=True)
    for name in ("calc.py", "other-run/secret.py", "factory-report.json"):
        (build / name).write_text("{}\n")
    report = RunReport(spec="rate limiter: v2", status="shipped", files=["calc.py"])
    branch = open_pull_request(report, build, repo, "gen", open_pr=lambda *a: a[1])

    files = git("ls-tree", "-r", "--name-only", f"origin/{branch}", cwd=repo).splitlines()
    assert sorted(files) == ["gen/calc.py", "gen/factory-report.json"]


def test_a_failed_push_reports_what_git_said(repo, tmp_path):
    git("remote", "set-url", "origin", str(tmp_path / "missing.git"), cwd=repo)
    build = tmp_path / "build"
    build.mkdir()
    for name in ("calc.py", "factory-report.json"):
        (build / name).write_text("{}\n")
    report = RunReport(spec="calc", status="shipped", files=["calc.py"])
    with pytest.raises(RuntimeError, match="missing.git"):
        open_pull_request(report, build, repo, "gen", open_pr=lambda *a: "")
