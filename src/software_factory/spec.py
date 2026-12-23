"""The work order: what a human asks the factory to build."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Spec:
    name: str
    goal: str
    requirements: tuple[str, ...]

    @classmethod
    def from_toml(cls, path: str | Path) -> Spec:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data.get("requirements", []), list):
            raise ValueError(f"spec {path}: requirements must be a list of strings")
        try:
            return cls(
                name=data["name"],
                goal=data["goal"].strip(),
                requirements=tuple(data["requirements"]),
            )
        except KeyError as missing:
            raise ValueError(f"spec {path} is missing required key {missing}") from None

    def render(self) -> str:
        reqs = "\n".join(f"- {r}" for r in self.requirements)
        return f"# {self.name}\n\n{self.goal}\n\nRequirements:\n{reqs}"
