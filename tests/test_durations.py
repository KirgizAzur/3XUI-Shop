from __future__ import annotations

from datetime import datetime, timezone

import pytest

from shopweb.durations import (
    add_duration,
    combine_durations,
    duration_label,
    duration_short,
    normalize_duration,
)


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (1, "hour", "1 час"),
        (3, "hour", "3 часа"),
        (5, "hour", "5 часов"),
        (1, "day", "1 день"),
        (2, "day", "2 дня"),
        (5, "day", "5 дней"),
        (1, "month", "1 месяц"),
        (3, "month", "3 месяца"),
        (12, "month", "12 месяцев"),
        (1, "year", "1 год"),
        (2, "year", "2 года"),
        (5, "year", "5 лет"),
    ],
)
def test_duration_label(value, unit, expected):
    assert duration_label(value, unit) == expected


def test_duration_normalization():
    assert normalize_duration(0, "hour") == (1, "hour")
    assert normalize_duration("3", "day") == (3, "day")
    assert normalize_duration(2, "unknown") == (2, "month")


def test_add_duration_hours_days_and_calendar_months():
    base = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
    assert add_duration(base, 3, "hour") == datetime(2026, 1, 31, 15, 0, tzinfo=timezone.utc)
    assert add_duration(base, 2, "day") == datetime(2026, 2, 2, 12, 0, tzinfo=timezone.utc)
    assert add_duration(base, 1, "month") == datetime(2026, 2, 28, 12, 0, tzinfo=timezone.utc)
    assert add_duration(base, 1, "year") == datetime(2027, 1, 31, 12, 0, tzinfo=timezone.utc)


def test_combine_durations_same_unit():
    assert combine_durations(1, "day", 2, "day") == (3, "day")
    assert combine_durations(2, "hour", 1, "hour") == (3, "hour")


def test_duration_short():
    assert duration_short(2, "day") == "2 дн."
