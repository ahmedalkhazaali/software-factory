from calendar import monthrange
from datetime import datetime, time, timedelta
from itertools import count

LIMITS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def next_run(expression, after):
    fields = expression.split()
    if len(fields) != len(LIMITS):
        raise ValueError("expected five fields")
    minutes, hours, days, months, weekdays = map(_values, fields, LIMITS)
    weekdays = {day or 7 for day in weekdays}
    match = all if fields[2].startswith("*") or fields[4].startswith("*") else any
    if match is all and not any(min(days) <= monthrange(2000, month)[1] for month in months):
        raise ValueError("no date ever matches")
    times = [time(hour, minute) for hour in sorted(hours) for minute in sorted(minutes)]
    for ahead in count():
        day = after.date() + timedelta(ahead)
        if day.month in months and match((day.day in days, day.isoweekday() in weekdays)):
            for moment in times:
                run = datetime.combine(day, moment)
                if run > after:
                    return run


def _values(field, limits):
    low, high = limits
    found = set()
    for item in field.split(","):
        span, slash, step = item.partition("/")
        first, dash, last = span.partition("-")
        if span == "*":
            start, stop = low, high
        else:
            start = _number(first)
            stop = _number(last) if dash else start
            if slash and not dash:
                raise ValueError(f"a step needs a range: {item!r}")
        if not low <= start <= stop <= high:
            raise ValueError(f"out of range: {item!r}")
        found.update(range(start, stop + 1, _number(step) if slash else 1))
    return found


def _number(text):
    if not (text.isascii() and text.isdigit()):
        raise ValueError(f"not a number: {text!r}")
    return int(text)
