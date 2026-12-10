"""Сроки подписок: единицы измерения, названия и календарное прибавление."""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

DURATION_UNITS = ("hour", "day", "month", "year")
DEFAULT_DURATION_UNIT = "month"

UNIT_LABELS = {
    "hour": ("час", "часа", "часов"),
    "day": ("день", "дня", "дней"),
    "month": ("месяц", "месяца", "месяцев"),
    "year": ("год", "года", "лет"),
}

UNIT_SHORT = {
    "hour": "ч",
    "day": "дн.",
    "month": "мес.",
    "year": "г.",
}


def normalize_duration(value: int | str | None, unit: str | None) -> tuple[int, str]:
    """Приводит срок к допустимым целым значениям. По умолчанию — 1 месяц."""
    try:
        amount = int(value or 0)
    except (TypeError, ValueError):
        amount = 0
    unit = (unit or DEFAULT_DURATION_UNIT).strip().lower()
    if unit not in DURATION_UNITS:
        unit = DEFAULT_DURATION_UNIT
    if amount < 1:
        amount = 1
    limits = {"hour": 24 * 365 * 10, "day": 365 * 10, "month": 120, "year": 10}
    amount = min(amount, limits[unit])
    return amount, unit


def _plural(value: int, forms: tuple[str, str, str]) -> str:
    value = abs(int(value))
    if value % 100 in (11, 12, 13, 14):
        return forms[2]
    if value % 10 == 1:
        return forms[0]
    if value % 10 in (2, 3, 4):
        return forms[1]
    return forms[2]


def duration_label(value: int | str | None, unit: str | None = None) -> str:
    amount, unit = normalize_duration(value, unit)
    return f"{amount} {_plural(amount, UNIT_LABELS[unit])}"


def duration_short(value: int | str | None, unit: str | None = None) -> str:
    amount, unit = normalize_duration(value, unit)
    return f"{amount} {UNIT_SHORT[unit]}"


def add_duration(base: datetime, value: int | str | None, unit: str | None = None) -> datetime:
    """Прибавляет срок к дате; месяцы и годы считаются по календарю."""
    amount, unit = normalize_duration(value, unit)
    if unit == "hour":
        return base + timedelta(hours=amount)
    if unit == "day":
        return base + timedelta(days=amount)
    months = amount if unit == "month" else amount * 12
    month_index = base.month - 1 + months
    year = base.year + month_index // 12
    month = month_index % 12 + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return base.replace(year=year, month=month, day=day)


def duration_to_months(value: int | str | None, unit: str | None = None) -> float:
    """Приблизительное число месяцев — для совместимого поля months и цен за месяц."""
    amount, unit = normalize_duration(value, unit)
    if unit == "month":
        return float(amount)
    if unit == "year":
        return float(amount * 12)
    if unit == "day":
        return amount / 30.0
    return amount / (24 * 30)


def duration_to_hours(value: int | str | None, unit: str | None = None) -> float:
    amount, unit = normalize_duration(value, unit)
    if unit == "hour":
        return float(amount)
    if unit == "day":
        return float(amount * 24)
    if unit == "month":
        return float(amount * 24 * 30)
    return float(amount * 24 * 365)


def combine_durations(
    first_value: int | str | None,
    first_unit: str | None,
    second_value: int | str | None,
    second_unit: str | None,
) -> tuple[int, str]:
    """Складывает два срока. При разных единицах приводит к более крупной."""
    first_amount, first_unit = normalize_duration(first_value, first_unit)
    second_amount, second_unit = normalize_duration(second_value, second_unit)
    if first_unit == second_unit:
        return normalize_duration(first_amount + second_amount, first_unit)
    order = {unit: index for index, unit in enumerate(DURATION_UNITS)}
    target = first_unit if order[first_unit] >= order[second_unit] else second_unit
    total_hours = duration_to_hours(first_amount, first_unit) + duration_to_hours(
        second_amount, second_unit
    )
    if target == "year":
        return normalize_duration(round(total_hours / (24 * 365)), "year")
    if target == "month":
        return normalize_duration(round(total_hours / (24 * 30)), "month")
    if target == "day":
        return normalize_duration(round(total_hours / 24), "day")
    return normalize_duration(round(total_hours), "hour")
