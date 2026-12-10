import pytest
from slugify import slugify


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  --Hello--World--  ", "hello-world"),
        ("Ünïcödé Straße", "unicode-strae"),
        ("C++ & Rust: 2026!", "c-rust-2026"),
        ("ALL CAPS", "all-caps"),
        ("!!!", ""),
    ],
)
def test_slugify(text, expected):
    assert slugify(text) == expected


def test_cut_on_word_boundary():
    assert slugify("hello world foo", max_length=11) == "hello-world"


def test_single_long_word_is_hard_cut():
    assert slugify("supercalifragilistic", max_length=5) == "super"


@pytest.mark.parametrize("limit", range(0, 30))
def test_never_exceeds_max_length(limit):
    slug = slugify("the quick brown fox jumps over the lazy dog", max_length=limit)
    assert len(slug) <= limit and not slug.endswith("-")


def test_a_slug_exactly_at_the_limit_is_kept_whole():
    assert slugify("Hello World", max_length=11) == "hello-world"
