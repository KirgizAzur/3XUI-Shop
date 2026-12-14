"""Агрегаты для раздела аналитики в админке."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import db


def _scalar(conn, sql: str, params: tuple = ()) -> float:
    row = conn.execute(sql, params).fetchone()
    return float(row[0] or 0) if row else 0.0


def build_analytics(period_days: int = 30) -> dict[str, Any]:
    days = period_days if period_days in {7, 30, 90} else 30
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start_iso = start.isoformat(timespec="seconds")
    now_iso = now.isoformat(timespec="seconds")
    next_week = (now + timedelta(days=7)).isoformat(timespec="seconds")
    period = (start_iso, now_iso)

    with db.connect() as conn:
        registrations = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM users WHERE created_at >= ? AND created_at <= ?",
            period,
        ))
        completed_purchases = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM orders o WHERE o.kind = 'purchase' "
            "AND o.status = 'completed' AND o.total > 0 "
            "AND COALESCE(o.completed_at, o.created_at) >= ? "
            "AND COALESCE(o.completed_at, o.created_at) <= ?",
            period,
        ))
        revenue = _scalar(
            conn,
            "SELECT COALESCE(SUM(o.total), 0) FROM orders o WHERE o.kind = 'purchase' "
            "AND o.status = 'completed' AND o.total > 0 "
            "AND COALESCE(o.completed_at, o.created_at) >= ? "
            "AND COALESCE(o.completed_at, o.created_at) <= ?",
            period,
        )
        first_purchases = int(_scalar(
            conn,
            """
            SELECT COUNT(*) FROM orders o
            WHERE o.kind = 'purchase' AND o.status = 'completed' AND o.total > 0
              AND COALESCE(o.completed_at, o.created_at) >= ?
              AND COALESCE(o.completed_at, o.created_at) <= ?
              AND NOT EXISTS (
                SELECT 1 FROM orders p
                WHERE p.user_id = o.user_id AND p.kind = 'purchase'
                  AND p.status = 'completed' AND p.total > 0
                  AND (
                    COALESCE(p.completed_at, p.created_at) < COALESCE(o.completed_at, o.created_at)
                    OR (
                      COALESCE(p.completed_at, p.created_at) = COALESCE(o.completed_at, o.created_at)
                      AND p.id < o.id
                    )
                  )
              )
            """,
            period,
        ))
        renewals = int(_scalar(
            conn,
            """
            SELECT COUNT(*) FROM orders o
            WHERE o.kind = 'purchase' AND o.status = 'completed' AND o.total > 0
              AND COALESCE(o.completed_at, o.created_at) >= ?
              AND COALESCE(o.completed_at, o.created_at) <= ?
              AND EXISTS (
                SELECT 1 FROM orders p
                WHERE p.user_id = o.user_id AND p.kind = 'purchase'
                  AND p.status = 'completed' AND p.total > 0
                  AND (
                    COALESCE(p.completed_at, p.created_at) < COALESCE(o.completed_at, o.created_at)
                    OR (
                      COALESCE(p.completed_at, p.created_at) = COALESCE(o.completed_at, o.created_at)
                      AND p.id < o.id
                    )
                  )
              )
            """,
            period,
        ))
        trial_users = int(_scalar(
            conn,
            "SELECT COUNT(DISTINCT user_id) FROM orders "
            "WHERE payment_method = 'trial' AND status = 'completed' "
            "AND COALESCE(completed_at, created_at) >= ? "
            "AND COALESCE(completed_at, created_at) <= ?",
            period,
        ))
        trial_conversions = int(_scalar(
            conn,
            """
            SELECT COUNT(DISTINCT t.user_id) FROM orders t
            WHERE t.payment_method = 'trial' AND t.status = 'completed'
              AND COALESCE(t.completed_at, t.created_at) >= ?
              AND COALESCE(t.completed_at, t.created_at) <= ?
              AND EXISTS (
                SELECT 1 FROM orders p
                WHERE p.user_id = t.user_id AND p.kind = 'purchase'
                  AND p.payment_method != 'trial' AND p.status = 'completed' AND p.total > 0
              )
            """,
            period,
        ))
        active_keys = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM vpn_keys WHERE pending_activation = 0 "
            "AND (expiry_at > ? OR expiry_at = ?)",
            (now_iso, db.UNLIMITED_EXPIRY),
        ))
        expiring_keys = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM vpn_keys WHERE pending_activation = 0 "
            "AND expiry_at > ? AND expiry_at <= ?",
            (now_iso, next_week),
        ))
        auto_renew_keys = int(_scalar(
            conn,
            "SELECT COUNT(*) FROM vpn_keys WHERE auto_renew = 1 AND pending_activation = 0",
        ))
        methods = [
            dict(row)
            for row in conn.execute(
                """
                SELECT COALESCE(NULLIF(o.payment_method, ''), '—') AS method,
                       COUNT(*) AS orders, COALESCE(SUM(o.total), 0) AS revenue
                FROM orders o
                WHERE o.kind = 'purchase' AND o.status = 'completed' AND o.total > 0
                  AND COALESCE(o.completed_at, o.created_at) >= ?
                  AND COALESCE(o.completed_at, o.created_at) <= ?
                GROUP BY o.payment_method ORDER BY revenue DESC
                """,
                period,
            ).fetchall()
        ]
        plans = [
            dict(row)
            for row in conn.execute(
                """
                SELECT COALESCE(p.name, 'Без тарифа') AS plan_name,
                       COUNT(*) AS orders, COALESCE(SUM(o.total), 0) AS revenue
                FROM orders o LEFT JOIN plans p ON p.id = o.plan_id
                WHERE o.kind = 'purchase' AND o.status = 'completed' AND o.total > 0
                  AND COALESCE(o.completed_at, o.created_at) >= ?
                  AND COALESCE(o.completed_at, o.created_at) <= ?
                GROUP BY o.plan_id ORDER BY revenue DESC LIMIT 12
                """,
                period,
            ).fetchall()
        ]
        daily_rows = conn.execute(
            """
            SELECT substr(COALESCE(o.completed_at, o.created_at), 1, 10) AS day,
                   COALESCE(SUM(o.total), 0) AS amount
            FROM orders o
            WHERE o.kind = 'purchase' AND o.status = 'completed' AND o.total > 0
              AND COALESCE(o.completed_at, o.created_at) >= ?
              AND COALESCE(o.completed_at, o.created_at) <= ?
            GROUP BY day ORDER BY day
            """,
            period,
        ).fetchall()
        by_day = {str(row["day"]): float(row["amount"] or 0) for row in daily_rows}
        series = []
        cursor = start.date()
        while cursor <= now.date():
            key = cursor.isoformat()
            series.append({"day": key, "amount": round(by_day.get(key, 0), 2)})
            cursor += timedelta(days=1)

    avg_check = round(revenue / completed_purchases, 2) if completed_purchases else 0.0
    trial_conversion = round(trial_conversions / trial_users * 100, 1) if trial_users else 0.0
    reg_conversion = round(first_purchases / registrations * 100, 1) if registrations else 0.0
    return {
        "days": days,
        "start": start_iso,
        "registrations": registrations,
        "completed_purchases": completed_purchases,
        "first_purchases": first_purchases,
        "renewals": renewals,
        "revenue": round(revenue, 2),
        "avg_check": avg_check,
        "trial_users": trial_users,
        "trial_conversions": trial_conversions,
        "trial_conversion": trial_conversion,
        "reg_conversion": reg_conversion,
        "active_keys": active_keys,
        "expiring_keys": expiring_keys,
        "auto_renew_keys": auto_renew_keys,
        "methods": methods,
        "plans": plans,
        "series": series,
    }
