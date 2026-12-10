"""Where the gates execute model-written code.

`LocalRunner` uses a plain subprocess: fast, but not isolated. `DockerRunner` uses a
throwaway container with no network, no credentials, a read-only root filesystem,
and memory, CPU and process limits. Only the workspace is mounted, read-write.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SANDBOX_IMAGE = "software-factory-sandbox"


class Runner(Protocol):
    def run(self, args: list[str], workspace: Path, timeout: float) -> tuple[int, str]:
        """Run `python -m <args>` in `workspace`. Return (exit code, combined output)."""
        ...


@dataclass(frozen=True)
class LocalRunner:
    def run(self, args: list[str], workspace: Path, timeout: float) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
        # .pyc validity is mtime (in whole seconds) plus size, so a same-size rewrite within
        # a second would run stale code. Never write bytecode; the sandbox image does the same.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-m", *args],
            cwd=workspace, env=env, capture_output=True, text=True, timeout=timeout,
        )
        return proc.returncode, proc.stdout + proc.stderr


@dataclass(frozen=True)
class DockerRunner:
    image: str = SANDBOX_IMAGE
    memory: str = "512m"
    cpus: str = "1"

    def argv(self, args: list[str], workspace: Path, name: str) -> list[str]:
        user = ["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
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
                self.argv(args, workspace, name), capture_output=True, text=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            # Killing the docker client does not stop the container; stop it by name.
            subprocess.run(["docker", "kill", name], capture_output=True)
            raise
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
