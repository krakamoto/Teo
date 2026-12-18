"""Token usage tracking, budgets and exhaustion forecasts for Teo.

Every `agy` call reports a `usage` block (input/output/thinking/cache tokens).
We persist it locally and compare it against user-defined daily/weekly budgets.
"""

from datetime import datetime, timedelta
from typing import Any

from .db import get_all_settings, get_db, new_id, now_iso

DEFAULT_DAILY_BUDGET = 2_000_000
DEFAULT_WEEKLY_BUDGET = 10_000_000
AVG_WINDOW_DAYS = 14


GIORNI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


def _fmt(n: float | int) -> str:
    return f"{round(n):,}".replace(",", ".")


def _day_label(d: datetime) -> str:
    return f"{GIORNI[d.weekday()]} {d.strftime('%d/%m alle %H:%M')}"


def _int(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def record_usage(usage: dict[str, Any] | None, model: str = "", purpose: str = "") -> None:
    """Persist one agy call's token usage. Never raises (tracking must not break the app)."""
    if not usage:
        return
    try:
        inp = _int(usage.get("input_tokens"))
        out = _int(usage.get("output_tokens"))
        think = _int(usage.get("thinking_tokens"))
        cache = _int(usage.get("cache_read_tokens"))
        total = _int(usage.get("total_tokens")) or (inp + out + think)
        if total <= 0:
            return
        with get_db() as conn:
            conn.execute(
                "INSERT INTO token_usage (id, created_at, local_ts, model, purpose, input_tokens, "
                "output_tokens, thinking_tokens, cache_read_tokens, total_tokens) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id(),
                    now_iso(),
                    datetime.now().replace(microsecond=0).isoformat(),
                    model or "",
                    purpose or "",
                    inp,
                    out,
                    think,
                    cache,
                    total,
                ),
            )
    except Exception:
        pass


def _period_bounds(now: datetime, reset_hour: int, week_day: int) -> tuple[datetime, datetime, datetime, datetime]:
    """Return (day_start, day_end, week_start, week_end) in local time."""
    day_start = now.replace(hour=reset_hour, minute=0, second=0, microsecond=0)
    if now < day_start:
        day_start -= timedelta(days=1)
    day_end = day_start + timedelta(days=1)

    delta_days = (day_start.weekday() - week_day) % 7
    week_start = day_start - timedelta(days=delta_days)
    week_end = week_start + timedelta(days=7)
    return day_start, day_end, week_start, week_end


def _sum_between(conn, start: datetime, end: datetime) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(total_tokens), 0) AS s FROM token_usage WHERE local_ts >= ? AND local_ts < ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    return int(row["s"] or 0)


def _pct(used: int, budget: int) -> float:
    if budget <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * (budget - used) / budget)), 1)


def get_usage_stats() -> dict[str, Any]:
    now = datetime.now().replace(microsecond=0)
    with get_db() as conn:
        all_s = get_all_settings(conn)
        daily_budget = _int(all_s.get("token_budget_daily") or DEFAULT_DAILY_BUDGET)
        weekly_budget = _int(all_s.get("token_budget_weekly") or DEFAULT_WEEKLY_BUDGET)
        reset_hour = max(0, min(23, _int(all_s.get("token_reset_hour") or 0)))
        week_day = max(0, min(6, _int(all_s.get("token_week_reset_day") or 0)))

        day_start, day_end, week_start, week_end = _period_bounds(now, reset_hour, week_day)
        hist_start = day_start - timedelta(days=AVG_WINDOW_DAYS)
        fetch_start = min(hist_start, week_start)

        usage_rows = conn.execute(
            "SELECT local_ts, total_tokens FROM token_usage WHERE local_ts >= ? AND local_ts < ?",
            (fetch_start.isoformat(), max(day_end, week_end).isoformat()),
        ).fetchall()

        used_today = 0
        used_week = 0
        calls_today = 0
        first_today: datetime | None = None
        day_buckets: dict[str, int] = {}
        day_start_iso = day_start.isoformat()
        day_end_iso = day_end.isoformat()
        week_start_iso = week_start.isoformat()
        week_end_iso = week_end.isoformat()

        for row in usage_rows:
            ts_str = row["local_ts"] or ""
            toks = int(row["total_tokens"] or 0)
            if day_start_iso <= ts_str < day_end_iso:
                used_today += toks
                calls_today += 1
                try:
                    dt_cur = datetime.fromisoformat(ts_str)
                    if first_today is None or dt_cur < first_today:
                        first_today = dt_cur
                except ValueError:
                    pass
            if week_start_iso <= ts_str < week_end_iso:
                used_week += toks
            try:
                dt = datetime.fromisoformat(ts_str)
                bucket_day = (dt - timedelta(hours=reset_hour)).date().isoformat()
                day_buckets[bucket_day] = day_buckets.get(bucket_day, 0) + toks
            except ValueError:
                pass

        history: list[dict[str, Any]] = []
        for i in range(AVG_WINDOW_DAYS, 0, -1):
            s = day_start - timedelta(days=i)
            d_iso = s.date().isoformat()
            history.append({"date": d_iso, "tokens": day_buckets.get(d_iso, 0)})

        first_row = conn.execute("SELECT MIN(local_ts) AS m FROM token_usage").fetchone()
        first_ts = datetime.fromisoformat(first_row["m"]) if first_row and first_row["m"] else None

        breakdown_rows = conn.execute(
            "SELECT purpose, model, COUNT(*) AS calls, SUM(total_tokens) AS tokens FROM token_usage "
            "WHERE local_ts >= ? GROUP BY purpose, model ORDER BY tokens DESC",
            ((now - timedelta(days=7)).isoformat(),),
        ).fetchall()

    # --- average daily usage: only over days since first ever record (max 14) ---
    past_days = []
    if first_ts:
        for h in history:
            if datetime.fromisoformat(h["date"]).date() >= (first_ts - timedelta(hours=reset_hour)).date():
                past_days.append(h["tokens"])
    avg_daily = round(sum(past_days) / len(past_days)) if past_days else None
    avg_basis = f"{len(past_days)} giorni" if past_days else "solo oggi"
    effective_daily = avg_daily if avg_daily else used_today  # fallback when no history yet

    # --- daily forecast ---
    daily_remaining = max(0, daily_budget - used_today)
    daily_fc: dict[str, Any] = {"status": "ok", "eta": None, "projected_used_pct": None}
    if daily_budget > 0:
        projected_today = max(used_today, effective_daily or 0)
        daily_fc["projected_used_pct"] = round(100.0 * projected_today / daily_budget, 1)
        if used_today >= daily_budget:
            daily_fc["status"] = "exhausted"
            daily_fc["message"] = f"Budget giornaliero esaurito. Si ricarica il {day_end.strftime('%d/%m alle %H:%M')}."
        elif first_today and used_today > 0:
            hours_active = max(0.5, (now - first_today).total_seconds() / 3600.0)
            rate = used_today / hours_active  # tokens/hour during today's session
            eta = now + timedelta(hours=daily_remaining / rate) if rate > 0 else None
            if eta and eta < day_end and projected_today >= daily_budget:
                daily_fc["status"] = "warning"
                daily_fc["eta"] = eta.isoformat()
                daily_fc["message"] = (
                    f"Al ritmo di oggi (~{_fmt(rate)} token/h) esaurisci il budget verso le {eta.strftime('%H:%M')}."
                )
            elif eta and eta < day_end:
                daily_fc["status"] = "ok"
                daily_fc["eta"] = eta.isoformat()
                daily_fc["message"] = (
                    f"Se studi senza pause al ritmo attuale finiresti verso le {eta.strftime('%H:%M')}; "
                    f"con il tuo uso medio arrivi a fine giornata al {daily_fc['projected_used_pct']}% consumato."
                )
            else:
                daily_fc["message"] = "Al ritmo attuale il budget di oggi basta fino al reset."
        else:
            daily_fc["message"] = (
                f"Nessun consumo oggi. Con l'uso medio arrivi a fine giornata al {daily_fc['projected_used_pct']}%."
                if avg_daily
                else "Nessun consumo ancora registrato oggi."
            )

    # --- weekly forecast ---
    weekly_remaining = max(0, weekly_budget - used_week)
    weekly_fc: dict[str, Any] = {"status": "ok", "eta": None, "projected_used_pct": None}
    if weekly_budget > 0:
        days_to_reset = (week_end - now).total_seconds() / 86400.0
        # remaining part of today counts as max(0, avg - used_today)
        rest_today = max(0, (effective_daily or 0) - used_today)
        full_days_after_today = max(0.0, (week_end - day_end).total_seconds() / 86400.0)
        projected_week = used_week + rest_today + (effective_daily or 0) * full_days_after_today
        weekly_fc["projected_used_pct"] = round(100.0 * projected_week / weekly_budget, 1)
        if used_week >= weekly_budget:
            weekly_fc["status"] = "exhausted"
            weekly_fc["message"] = f"Budget settimanale esaurito. Si ricarica {_day_label(week_end)}."
        elif effective_daily:
            days_left = weekly_remaining / effective_daily
            eta = now + timedelta(days=days_left)
            weekly_fc["days_left"] = round(days_left, 1)
            if eta < week_end:
                weekly_fc["status"] = "warning"
                weekly_fc["eta"] = eta.isoformat()
                weekly_fc["message"] = (
                    f"Con l'uso medio (~{_fmt(effective_daily)} token/giorno) esaurisci il settimanale "
                    f"tra ~{days_left:.1f} giorni ({_day_label(eta)}), prima del reset."
                )
            else:
                weekly_fc["message"] = (
                    f"Il budget settimanale basta fino al reset (tra {days_to_reset:.1f} giorni); "
                    f"proiezione a fine settimana: {weekly_fc['projected_used_pct']}% consumato."
                )
        else:
            weekly_fc["message"] = "Dati insufficienti per una previsione: usa Teo un po' e riprova."

    return {
        "now": now.isoformat(),
        "daily": {
            "budget": daily_budget,
            "used": used_today,
            "remaining": daily_remaining,
            "remaining_pct": _pct(used_today, daily_budget),
            "reset_at": day_end.isoformat(),
            "calls": calls_today,
            "forecast": daily_fc,
        },
        "weekly": {
            "budget": weekly_budget,
            "used": used_week,
            "remaining": weekly_remaining,
            "remaining_pct": _pct(used_week, weekly_budget),
            "reset_at": week_end.isoformat(),
            "forecast": weekly_fc,
        },
        "avg_daily": avg_daily,
        "avg_basis": avg_basis,
        "history": history + [{"date": day_start.date().isoformat(), "tokens": used_today, "today": True}],
        "breakdown_7d": [dict(r) for r in breakdown_rows],
        "settings": {
            "token_budget_daily": daily_budget,
            "token_budget_weekly": weekly_budget,
            "token_reset_hour": reset_hour,
            "token_week_reset_day": week_day,
        },
    }
