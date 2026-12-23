import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from software_factory import Factory, Spec, gates
from software_factory.demo import demo_llm
from software_factory.models import SourceFile
from software_factory.sandbox import SANDBOX_IMAGE, DockerRunner, LocalRunner


def _image_available() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(["docker", "image", "inspect", SANDBOX_IMAGE], capture_output=True)
    return probe.returncode == 0


if os.environ.get("REQUIRE_SANDBOX") and not _image_available():
    raise RuntimeError(f"REQUIRE_SANDBOX is set but the {SANDBOX_IMAGE} image is not available")

needs_docker = pytest.mark.skipif(
    not _image_available(),
    reason=f"needs Docker and the {SANDBOX_IMAGE} image (built in CI)",
)


def test_container_is_locked_down(tmp_path):
    argv = DockerRunner().argv(["pytest"], tmp_path, "factory-x")
    for flag in (["--network", "none"], ["--read-only"], ["--cap-drop", "ALL"],
                 ["--pids-limit", "128"], ["--security-opt", "no-new-privileges"]):
        assert any(argv[i:i + len(flag)] == flag for i in range(len(argv))), flag
    assert not any(a.startswith("-e") or a == "--env" for a in argv)
    assert argv[-3:] == ["python", "-m", "pytest"]


@needs_docker
def test_sandbox_blocks_network_secrets_and_filesystem(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    gates.write(tmp_path, [SourceFile(path="tests/test_escape.py", content='''\
import os
import socket

import pytest


def test_no_credentials():
    assert not any(k.startswith("ANTHROPIC") for k in os.environ)


def test_no_network():
    with pytest.raises(OSError):
        socket.create_connection(("1.1.1.1", 53), timeout=3)


def test_root_filesystem_is_read_only():
    with pytest.raises(OSError):
        open("/usr/evil", "w")
''')])
    result = gates.tests(tmp_path, runner=DockerRunner())
    assert result.passed, result.details


@needs_docker
def test_timeout_kills_the_container(tmp_path):
    gates.write(tmp_path, [SourceFile(path="tests/test_hang.py",
                                      content="def test_hang():\n    while True:\n        pass\n")])
    result = gates.tests(tmp_path, timeout=10, runner=DockerRunner())
    assert not result.passed and "timed out" in result.details
    running = subprocess.run(["docker", "ps", "-q", "--filter", f"ancestor={SANDBOX_IMAGE}"],
                             capture_output=True, text=True).stdout.strip()
    assert running == ""


@needs_docker
def test_demo_ships_inside_the_sandbox(tmp_path):
    spec = Spec.from_toml(Path(__file__).parents[1] / "evals/cases/slugify/spec.toml")
    report = Factory(demo_llm(), runner=DockerRunner()).run(spec, tmp_path)
    assert report.status == "shipped", report.to_json()


def test_a_docker_failure_is_an_error_not_a_verdict(tmp_path, monkeypatch):
    """Exit 125 means the container never ran. Read as a test failure, it would send the
    Builder after a bug that isn't there and count every mutant as caught."""
    failed = subprocess.CompletedProcess([], 125, "", "Cannot connect to the Docker daemon")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: failed)
    with pytest.raises(RuntimeError, match="Cannot connect"):
        gates.tests(tmp_path, runner=DockerRunner())


@pytest.mark.parametrize("name", [
    "GH_TOKEN", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANY_OTHER_NAME",
])
def test_the_local_runner_passes_on_no_secret(tmp_path, monkeypatch, name):
    monkeypatch.setenv(name, "s3cret")
    (tmp_path / "show.py").write_text("import os\nprint(dict(os.environ))\n")
    code, output = LocalRunner().run(["show"], tmp_path, timeout=20)
    assert code == 0 and "s3cret" not in output


CHILD = "import time; time.sleep(8); open('alive', 'w')"
SPAWN = f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {CHILD!r}])\n"


def test_timeout_kills_the_whole_process_tree(tmp_path):
    (tmp_path / "spawn.py").write_text(SPAWN + "import time\ntime.sleep(30)\n")
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        LocalRunner().run(["spawn"], tmp_path, timeout=3)
    assert time.monotonic() - start < 7  # it does not wait for the child to finish
    time.sleep(max(0, 12 - (time.monotonic() - start)))
    assert not (tmp_path / "alive").exists()


def test_a_process_left_running_does_not_hold_up_the_result(tmp_path):
    (tmp_path / "spawn.py").write_text(SPAWN + "print('done', flush=True)\n")
    start = time.monotonic()
    code, output = LocalRunner().run(["spawn"], tmp_path, timeout=20)
    assert (code, output.strip()) == (0, "done")
    assert time.monotonic() - start < 7
