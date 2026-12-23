"""A canned run for evals/cases/slugify/spec.toml, so the factory can be seen working offline.

The first build has a real bug; the tests gate catches it, and the feedback loop fixes it.
"""

from .llm import ScriptedLLM
from .models import Answer, Build, Plan, Review, SourceFile

TESTS = '''\
import pytest

from slugify import slugify


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello World", "hello-world"),
        ("  Trim me  ", "trim-me"),
        ("Many   spaces -- and dashes", "many-spaces-and-dashes"),
        ("Crème brûlée!", "creme-brulee"),
        ("", ""),
    ],
)
def test_slugify(text, expected):
    assert slugify(text) == expected


def test_max_length_cuts_on_word_boundary():
    assert slugify("software factories are here", max_length=20) == "software-factories"
'''

BUGGY = '''\
import re
import unicodedata


def slugify(text: str, max_length: int | None = None) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]", "-", text.lower()).strip("-")
    return slug[:max_length] if max_length else slug
'''

FIXED = '''\
"""URL slugs: lowercase ASCII words joined by single hyphens."""

import re
import unicodedata


def slugify(text: str, max_length: int | None = None) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if max_length is not None and len(slug) > max_length:
        cut = slug[: max_length + 1]
        slug = cut.rsplit("-", 1)[0] if "-" in cut else slug[:max_length]
    return slug
'''


def demo_llm() -> ScriptedLLM:
    return ScriptedLLM(
        Plan(
            summary="One module, slugify.py, exposing slugify(text, max_length=None).",
            modules=["slugify.py"],
            tests=[SourceFile(path="tests/test_slugify.py", content=TESTS)],
        ),
        Build(files=[SourceFile(path="slugify.py", content=BUGGY)], notes="First attempt."),
        Build(
            files=[SourceFile(path="slugify.py", content=FIXED)],
            notes="Collapse runs of separators into one hyphen; cut on a word boundary.",
        ),
        Review(approved=True, issues=[]),
    )


def demo_one_call() -> ScriptedLLM:
    """The Builder's first, buggy attempt, with nothing to catch it."""
    return ScriptedLLM(Answer(files=[SourceFile(path="slugify.py", content=BUGGY)]))
