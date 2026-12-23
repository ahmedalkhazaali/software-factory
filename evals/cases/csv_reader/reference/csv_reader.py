import re

_PLAIN = re.compile(r'(?:[^,"\r\n]|\r(?!\n))*')
_QUOTED = re.compile(r'"((?:[^"]|"")*+)"')  # possessive: never reads half of a doubled quote
_END = re.compile(r",|\r?\n|\Z")


class ParseError(ValueError):
    def __init__(self, message, text, position):
        before = text[:position]
        self.line = before.count("\n") + 1
        self.column = position - before.rfind("\n")
        super().__init__(f"line {self.line}, column {self.column}: {message}")


def parse(text):
    rows, row, position = [], [], 0
    while row or position < len(text):
        if text.startswith('"', position):
            match = _QUOTED.match(text, position)
            if match is None:
                raise ParseError("this quote is never closed", text, position)
            row.append(match[1].replace('""', '"'))
        else:
            match = _PLAIN.match(text, position)
            row.append(match[0])
        end = _END.match(text, match.end())
        if end is None:
            raise ParseError("expected a comma or a new line", text, match.end())
        position = end.end()
        if end[0] != ",":
            rows.append(row)
            row = []
    return rows
