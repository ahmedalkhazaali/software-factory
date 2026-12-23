"""Typed hand-offs between stations. Each LLM call must return one of these."""

from pydantic import BaseModel, Field


class SourceFile(BaseModel):
    path: str = Field(description="Workspace-relative POSIX path, e.g. 'slugify.py'.")
    content: str


class Plan(BaseModel):
    summary: str = Field(description="One paragraph: the approach and module layout.")
    modules: list[str] = Field(description="Implementation .py paths the Builder must create.")
    tests: list[SourceFile] = Field(description="pytest acceptance tests under tests/.")


class Build(BaseModel):
    files: list[SourceFile]
    notes: str = Field(description="What changed since the last attempt and why.")


class Answer(BaseModel):
    files: list[SourceFile] = Field(description="Every module the spec names, in full.")


class Hardening(BaseModel):
    files: list[SourceFile] = Field(description="New test files under tests/; never existing ones.")
    notes: str = Field(description="Which planted bugs the new tests catch, and any judged "
                                   "equivalent (no observable change) and skipped.")


class Review(BaseModel):
    approved: bool
    issues: list[str] = Field(description="Blocking problems; empty when approved.")
