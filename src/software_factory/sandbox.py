"""Where the gates execute model-written code.

`LocalRunner` uses a plain subprocess: fast, but not isolated. `DockerRunner` uses a
throwaway container with no network, no credentials, a read-only root filesystem,
and memory, CPU and process limits. Only the workspace is mounted, read-write.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .errors import InfrastructureError

SANDBOX_IMAGE = "software-factory-sandbox"

# All that generated code gets to see of the host's environment. A list of what to hide would miss
# the next secret; this one holds what Python and the gate tools need to start.
HOST_VARIABLES = (
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",  # some Python builds find their own library here
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
    "APPDATA", "PYTHONUSERBASE",  # where `pip install --user` puts packages
)


class Runner(Protocol):
    def run(self, args: list[str], workspace: Path, timeout: float) -> tuple[int, str]:
        """Run `python -m <args>` in `workspace`. Return (exit code, combined output)."""
        ...


@dataclass(frozen=True)
class LocalRunner:
    def run(self, args: list[str], workspace: Path, timeout: float) -> tuple[int, str]:
        env = {k: os.environ[k] for k in HOST_VARIABLES if k in os.environ}
        # .pyc validity is mtime (in whole seconds) plus size, so a same-size rewrite within
        # a second would run stale code. Never write bytecode; the sandbox image does the same.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"  # as in the sandbox image; Windows defaults to a legacy code page
        # A file, not a pipe: a process the code leaves behind holds a pipe open, and reading it
        # would block past the timeout.
        with tempfile.TemporaryFile() as output:
            proc = subprocess.Popen(
                [sys.executable, "-m", *args], cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
            )
            try:
                code = proc.wait(timeout)
            finally:
                _kill_tree(proc)
            output.seek(0)
            return code, output.read().decode("utf-8", errors="replace")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill `proc` and what it started. On Windows, children of a process that already exited
    can't be found, so only a run that is still going (a timeout) is cleaned up fully."""
    if sys.platform != "win32":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    elif proc.poll() is None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.wait()


@dataclass(frozen=True)
class DockerRunner:
    image: str = SANDBOX_IMAGE
    memory: str = "512m"
    cpus: str = "1"

    def argv(self, args: list[str], workspace: Path, name: str) -> list[str]:
        user: list[str] = []
        if sys.platform != "win32":
            user = ["--user", f"{os.getuid()}:{os.getgid()}"]
        return [
            "docker", "run", "--rm", "--name", name,
            "--network", "none",
            "--read-only", "--tmpfs", "/tmp",
            "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", "128",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            *user,
            "-v", f"{workspace.resolve()}:/work", "-w", "/work",
            self.image, "python", "-m", *args,
        ]

    def run(self, args: list[str], workspace: Path, timeout: float) -> tuple[int, str]:
        name = f"factory-{uuid.uuid4().hex[:12]}"
        try:
            proc = subprocess.run(
                self.argv(args, workspace, name), capture_output=True, timeout=timeout,
                encoding="utf-8", errors="replace",
            )
        except subprocess.TimeoutExpired:
            # Killing the docker client does not stop the container; stop it by name.
            subprocess.run(["docker", "kill", name], capture_output=True)
            raise
        if proc.returncode == 125:  # Docker's own failure, not a verdict on the code
            raise InfrastructureError(f"docker could not run the sandbox: {proc.stderr.strip()}")
        return proc.returncode, proc.stdout + proc.stderr

    def check(self) -> None:
        """Fail fast, with the fix, if Docker or the sandbox image is missing."""
        try:
            proc = subprocess.run(
                ["docker", "image", "inspect", self.image], capture_output=True, text=True
            )
        except FileNotFoundError:
            raise RuntimeError("--sandbox docker needs Docker installed and running") from None
        if proc.returncode != 0:
            raise RuntimeError(
                f"sandbox image {self.image!r} not found; build it with:\n"
                f"  docker build -f sandbox.Dockerfile -t {self.image} ."
            )


def make_runner(kind: str) -> Runner:
    if kind == "docker":
        docker = DockerRunner()
        docker.check()
        return docker
    return LocalRunner()
