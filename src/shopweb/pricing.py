"""Расчёт цен: варианты срока тарифа и дополнительные опции."""

from __future__ import annotations

import json
import math
from typing import Any

from .durations import (
    DEFAULT_DURATION_UNIT,
    DURATION_UNITS,
    duration_label,
    duration_short,
    duration_to_hours,
    duration_to_months,
    normalize_duration,
)
from .utils import plan_discount_percent

TRAFFIC_MODES = ("periodic", "total", "fixed")


def plan_traffic_mode(plan: dict[str, Any] | None) -> str:
    mode = str((plan or {}).get("traffic_mode") or "total")
    return mode if mode in TRAFFIC_MODES else "total"


def traffic_period_days(plan: dict[str, Any] | None) -> int:
    """Длина базового периода в днях — шаг сброса трафика для режима periodic."""
    plan = plan or {}
    base_value = plan.get("duration_value") or plan.get("months") or 1
    base_unit = plan.get("duration_unit") or DEFAULT_DURATION_UNIT
    value, unit = normalize_duration(base_value, base_unit)
    return max(1, int(math.floor(duration_to_hours(value, unit) / 24.0 + 0.5)))


def parse_duration_options(raw: Any, fallback: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Превращает JSON/список опций срока в чистый список."""
    items: list[Any]
    if isinstance(raw, str):
        try:
            items = json.loads(raw)
        except (TypeError, ValueError):
            items = []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            value = int(item.get("value") if item.get("value") is not None else item.get("duration_value") or 0)
        except (TypeError, ValueError):
            continue
        unit = str(item.get("unit") or item.get("duration_unit") or DEFAULT_DURATION_UNIT).strip().lower()
        if unit not in DURATION_UNITS or value < 1:
            continue
        try:
            price = float(item.get("price"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price < 0:
            continue
        old_price = None
        try:
            raw_old = item.get("old_price")
            if raw_old not in (None, "", 0, "0"):
                old_price = float(raw_old)
                if not math.isfinite(old_price) or old_price <= 0:
                    old_price = None
        except (TypeError, ValueError):
            old_price = None
        value, unit = normalize_duration(value, unit)
        if (value, unit) in seen:
            continue
        seen.add((value, unit))
        out.append({
            "value": value,
            "unit": unit,
            "price": round(price, 2),
            "old_price": round(old_price, 2) if old_price else None,
        })
    if not out and fallback:
        try:
            value = int(fallback.get("duration_value") or fallback.get("months") or 1)
            unit = str(fallback.get("duration_unit") or DEFAULT_DURATION_UNIT)
            price = float(fallback.get("price") or 0)
            old_raw = fallback.get("old_price")
            old_price = float(old_raw) if old_raw not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            return []
        value, unit = normalize_duration(value, unit)
        out.append({"value": value, "unit": unit, "price": round(max(0.0, price), 2), "old_price": round(old_price, 2) if old_price and old_price > 0 else None})
    return out


def price_option_meta(option: dict[str, Any], index: int = 0) -> dict[str, Any]:
    """Добавляет к варианту срока вычисляемые подписи и цены за период."""
    value = int(option["value"])
    unit = str(option["unit"])
    price = float(option["price"])
    months = max(0.01, duration_to_months(value, unit))
    days = max(1.0, duration_to_hours(value, unit) / 24.0)
    per_day = math.floor((price / days) * 100 + 1e-9) / 100
    old_price = option.get("old_price")
    return {
        **option,
        "index": index,
        "label": duration_label(value, unit),
        "short": duration_short(value, unit),
        "per_month": round(price / months, 2),
        "per_day": per_day,
        "per_day_text": f"{per_day:.2f}".replace(".", ",") + " ₽ в день",
        "price_input": f"{price:g}",
        "old_price_input": f"{float(old_price):g}" if old_price else "",
        "discount_percent": plan_discount_percent(price, option.get("old_price")),
    }


def effective_traffic_limit_gb(
    plan: dict[str, Any] | None,
    duration_value: int | str | None = None,
    duration_unit: str | None = None,
    *,
    base_value: int | str | None = None,
    base_unit: str | None = None,
) -> int:
    """Трафик на выбранный срок.

    В тарифе ``traffic_limit_gb`` хранится квота за базовый срок
    (``duration_value``/``duration_unit``, то есть первый вариант срока).
    При покупке или продлении на другой срок квота масштабируется
    пропорционально длительности. Сроки, близкие к целому числу базовых
    периодов (365 дней ≈ 12 × 30 дней), округляются до целого числа
    периодов, чтобы годовой тариф давал круглую квоту.
    """
    plan = plan or {}
    limit = max(0, int(plan.get("traffic_limit_gb") or 0))
    if limit <= 0:
        return 0
    if base_value is None:
        base_value = plan.get("duration_value") or plan.get("months")
        base_unit = plan.get("duration_unit") or DEFAULT_DURATION_UNIT
    if base_value is None or duration_value is None or duration_unit is None:
        return limit
    base_amount, base_u = normalize_duration(base_value, base_unit)
    amount, unit = normalize_duration(duration_value, duration_unit)
    base_hours = duration_to_hours(base_amount, base_u)
    hours = duration_to_hours(amount, unit)
    if base_hours <= 0 or hours <= 0:
        return limit
    ratio = hours / base_hours
    nearest = round(ratio)
    if nearest >= 1 and abs(ratio - nearest) <= 0.2:
        ratio = float(nearest)
    return max(1, int(math.floor(limit * ratio + 0.5)))


def _traffic_meta(
    plan: dict[str, Any],
    duration_value: int,
    duration_unit: str,
    base_value: int,
    base_unit: str,
) -> dict[str, Any]:
    limit = max(0, int(plan.get("traffic_limit_gb") or 0))
    mode = plan_traffic_mode(plan)
    period_days = traffic_period_days(
        {"duration_value": base_value, "duration_unit": base_unit}
    ) if mode == "periodic" else 0
    period_label = duration_short(base_value, base_unit) if mode == "periodic" else ""
    if limit <= 0:
        quota, label = 0, "Безлимит"
    elif mode == "periodic":
        quota, label = limit, f"{limit} ГБ / {period_label}"
    elif mode == "fixed":
        quota, label = limit, f"{limit} ГБ"
    else:
        quota = effective_traffic_limit_gb(
            plan,
            duration_value,
            duration_unit,
            base_value=base_value,
            base_unit=base_unit,
        )
        label = f"{quota} ГБ"
    return {
        "traffic_mode": mode,
        "traffic_limit_gb": quota,
        "traffic_label": label,
        "traffic_period_days": period_days,
        "traffic_period_label": period_label,
    }


def plan_price_options(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not plan:
        return []
    options = parse_duration_options(plan.get("duration_options"), fallback=plan)
    if not options:
        return []
    base_value = plan.get("duration_value") or plan.get("months") or options[0]["value"]
    base_unit = plan.get("duration_unit") or options[0]["unit"] or DEFAULT_DURATION_UNIT
    result: list[dict[str, Any]] = []
    for index, option in enumerate(options):
        meta = price_option_meta(option, index)
        meta.update(
            _traffic_meta(
                plan,
                option["value"],
                option["unit"],
                base_value,
                base_unit,
            )
        )
        result.append(meta)
    return result


def resolve_price_option(plan: dict[str, Any], requested: Any = None) -> tuple[int, dict[str, Any]]:
    """Возвращает (индекс, вариант срока); неверный индекс → первый вариант."""
    options = plan.get("price_options") or plan_price_options(plan)
    if not options:
        options = plan_price_options(plan) or [price_option_meta({
            "value": int(plan.get("duration_value") or plan.get("months") or 1),
            "unit": plan.get("duration_unit") or DEFAULT_DURATION_UNIT,
            "price": float(plan.get("price") or 0),
            "old_price": plan.get("old_price"),
        })]
    try:
        index = int(requested)
    except (TypeError, ValueError):
        index = 0
    if index < 0 or index >= len(options):
        index = 0
    option = options[index]
    if "traffic_limit_gb" not in option:
        base_value = plan.get("duration_value") or plan.get("months") or option.get("value") or 1
        base_unit = plan.get("duration_unit") or option.get("unit") or DEFAULT_DURATION_UNIT
        option = {
            **option,
            **_traffic_meta(
                plan,
                int(option.get("value") or 1),
                str(option.get("unit") or DEFAULT_DURATION_UNIT),
                int(base_value),
                str(base_unit),
            ),
        }
    return index, option
