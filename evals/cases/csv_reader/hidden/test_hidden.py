import pytest
from csv_reader import ParseError, parse


@pytest.mark.parametrize(("text", "rows"), [
    ("", []),
    ("a", [["a"]]),
    ("a,b\nc,d", [["a", "b"], ["c", "d"]]),
    ("a,b\nc,d\n", [["a", "b"], ["c", "d"]]),
    ("a\r\nb\r\n", [["a"], ["b"]]),
    ("\n", [[""]]),
    ("a\n\nb", [["a"], [""], ["b"]]),
    ("a\n\n", [["a"], [""]]),
    (",", [["", ""]]),
    ("a,\nb", [["a", ""], ["b"]]),
    ("a,", [["a", ""]]),
    ("a,\n", [["a", ""]]),
    (" a , b ", [[" a ", " b "]]),
    ("a,b,c\nd", [["a", "b", "c"], ["d"]]),
    ('"a,b",c', [["a,b", "c"]]),
    ('"say ""hi""",x', [['say "hi"', "x"]]),
    ('""', [[""]]),
    ('"",""\n', [["", ""]]),
    ('""""', [['"']]),
    ('"two\nlines","and\r\nmore"\nx', [["two\nlines", "and\r\nmore"], ["x"]]),
    ('"a"\r\n"b"', [["a"], ["b"]]),
    ("a\rb,c", [["a\rb", "c"]]),
    ('"a\rb"', [["a\rb"]]),
    ("a\r", [["a\r"]]),
    ("a\r\r\nb", [["a\r"], ["b"]]),
])
def test_parse(text, rows):
    assert parse(text) == rows


@pytest.mark.parametrize(("text", "line", "column"), [
    ('a"', 1, 2),
    (' "a"', 1, 2),
    ('ab,cd"e"', 1, 6),
    ('"a"b', 1, 4),
    ('"a" ,b', 1, 4),
    ('"a"\rb', 1, 4),
    ('"a', 1, 1),
    ('"', 1, 1),
    ('x,"a""', 1, 3),
    ('ok\nx,"never closed\nand on', 2, 3),
    ('a\r\nbc"', 2, 3),
    ('a\n\nb"', 3, 2),
    ('"1\n2\r\n3"x', 3, 3),
    ('"1\n2",ab"', 2, 6),
    ('a\rb"', 1, 4),
    ('a"b\n"c', 1, 2),
    ('"a"b\n"c', 1, 4),
])
def test_errors_are_located(text, line, column):
    with pytest.raises(ParseError) as error:
        parse(text)
    assert (error.value.line, error.value.column) == (line, column)
    assert isinstance(error.value, ValueError)
