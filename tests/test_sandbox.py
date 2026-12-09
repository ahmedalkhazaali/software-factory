import os
import shutil
import subprocess
from pathlib import Path

import pytest

from software_factory import Factory, Spec, gates
from software_factory.demo import demo_llm
from software_factory.models import SourceFile
from software_factory.sandbox import SANDBOX_IMAGE, DockerRunner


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
