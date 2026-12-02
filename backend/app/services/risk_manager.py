from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import settings
from app.database import get_conn, get_state


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_account_summary(db_path: Optional[Path] = None) -> Dict[str, Any]:
    initial_str = get_state("initial_capital_usdt", str(settings.initial_capital_usdt), db_path=db_path)
    initial_capital = float(initial_str)

    with get_conn(db_path) as conn:
        closed_rows = conn.execute(
            "SELECT realized_pnl_usdt, r_multiple FROM positions WHERE status = 'CLOSED'"
        ).fetchall()
        open_rows = conn.execute(
            "SELECT quantity, entry_price FROM positions WHERE status = 'OPEN'"
        ).fetchall()

    realized_total = sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows)
    total_trades = len(closed_rows)
    wins = sum(1 for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) > 0)
    losses = sum(1 for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) <= 0)
    gross_profit = sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) > 0)
    gross_loss = abs(sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) < 0))

    allocated_cost = sum(float(r["quantity"]) * float(r["entry_price"]) for r in open_rows)
    cash_equity = initial_capital + realized_total
    free_cash = max(0.0, cash_equity - allocated_cost)

    win_rate = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

    return {
        "initial_capital_usdt": round(initial_capital, 4),
        "cash_equity_usdt": round(cash_equity, 4),
        "free_cash_usdt": round(free_cash, 4),
        "allocated_usdt": round(allocated_cost, 4),
        "realized_pnl_usdt": round(realized_total, 4),
        "realized_pnl_pct": round((realized_total / initial_capital * 100.0) if initial_capital > 0 else 0.0, 2),
        "total_closed_trades": total_trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate, 1),
        "profit_factor": round(profit_factor, 2),
        "open_positions_count": len(open_rows),
    }


def evaluate_circuit_breaker(
    now: Optional[datetime] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day_start = ref_now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = day_start - timedelta(days=day_start.weekday())
    month_start = day_start.replace(day=1)

    summary = get_account_summary(db_path=db_path)
    account_size = max(1e-6, summary["cash_equity_usdt"])

    with get_conn(db_path) as conn:
        closed = conn.execute(
            """
            SELECT id, symbol, realized_pnl_usdt, closed_at
            FROM positions
            WHERE status = 'CLOSED' AND closed_at IS NOT NULL
            ORDER BY closed_at DESC, id DESC
            """
        ).fetchall()

    pnl_today = 0.0
    pnl_wtd = 0.0
    pnl_mtd = 0.0
    consecutive_losses = 0
    streak_broken = False
    last_loss_exit_at: Optional[datetime] = None

    for row in closed:
        closed_dt = _parse_iso(row["closed_at"])
        pnl = float(row["realized_pnl_usdt"] or 0.0)
        if closed_dt >= day_start:
            pnl_today += pnl
        if closed_dt >= week_start:
            pnl_wtd += pnl
        if closed_dt >= month_start:
            pnl_mtd += pnl

        if not streak_broken:
            if pnl < 0:
                consecutive_losses += 1
                if last_loss_exit_at is None:
                    last_loss_exit_at = closed_dt
            else:
                streak_broken = True

    triggered_rules: List[Dict[str, Any]] = []
    recommendation = "TRADING_ALLOWED"

    daily_loss_limit_usdt = account_size * (settings.max_daily_loss_pct / 100.0)
    weekly_loss_limit_usdt = account_size * (settings.weekly_drawdown_pct / 100.0)
    monthly_loss_limit_usdt = account_size * (settings.monthly_drawdown_pct / 100.0)

    if pnl_today <= -daily_loss_limit_usdt:
        recommendation = "HALTED"
        triggered_rules.append(
            {
                "rule": "max_daily_loss",
                "threshold_pct": settings.max_daily_loss_pct,
                "observed_usdt": round(pnl_today, 4),
                "active_until": (day_start + timedelta(days=1)).isoformat(),
                "detail": f"Daily realized P&L ({pnl_today:+.2f} USDT) breached -{settings.max_daily_loss_pct}% limit.",
            }
        )

    if pnl_wtd <= -weekly_loss_limit_usdt:
        recommendation = "HALTED"
        triggered_rules.append(
            {
                "rule": "weekly_drawdown_halt",
                "threshold_pct": settings.weekly_drawdown_pct,
                "observed_usdt": round(pnl_wtd, 4),
                "active_until": (week_start + timedelta(days=7)).isoformat(),
                "detail": f"WTD realized P&L ({pnl_wtd:+.2f} USDT) breached -{settings.weekly_drawdown_pct}% limit.",
            }
        )

    if pnl_mtd <= -monthly_loss_limit_usdt:
        recommendation = "HALTED"
        next_month = (month_start + timedelta(days=32)).replace(day=1)
        triggered_rules.append(
            {
                "rule": "monthly_drawdown_halt",
                "threshold_pct": settings.monthly_drawdown_pct,
                "observed_usdt": round(pnl_mtd, 4),
                "active_until": next_month.isoformat(),
                "detail": f"MTD realized P&L ({pnl_mtd:+.2f} USDT) breached -{settings.monthly_drawdown_pct}% limit.",
            }
        )

    if consecutive_losses >= settings.losing_streak_limit and last_loss_exit_at is not None:
        cooldown_until = last_loss_exit_at + timedelta(hours=settings.cooldown_hours)
        if ref_now < cooldown_until:
            if recommendation != "HALTED":
                recommendation = "COOLDOWN"
            triggered_rules.append(
                {
                    "rule": "losing_streak_cooldown",
                    "threshold": settings.losing_streak_limit,
                    "observed": consecutive_losses,
                    "active_until": cooldown_until.isoformat(),
                    "detail": f"{consecutive_losses} consecutive losing trades; cooldown active for {settings.cooldown_hours:.0f}h.",
                }
            )

    if recommendation == "TRADING_ALLOWED":
        rationale = "No circuit breaker rule triggered; new entries permitted within risk budget."
    elif recommendation == "COOLDOWN":
        rationale = "Consecutive loss cooldown active. Existing positions remain managed; new entries paused."
    else:
        rationale = "Drawdown limit breached. New entries halted until reset window."

    return {
        "recommendation": recommendation,
        "triggered_rules": triggered_rules,
        "metrics": {
            "realized_pnl_today_usdt": round(pnl_today, 4),
            "realized_pnl_wtd_usdt": round(pnl_wtd, 4),
            "realized_pnl_mtd_usdt": round(pnl_mtd, 4),
            "consecutive_losses": consecutive_losses,
            "last_loss_exit_at": last_loss_exit_at.isoformat() if last_loss_exit_at else None,
        },
        "account_equity_usdt": round(account_size, 4),
        "rationale": rationale,
    }


def calculate_position_size(
    equity_usdt: float,
    free_cash_usdt: float,
    entry_price: float,
    stop_loss: float,
    risk_pct: Optional[float] = None,
    regime_zone: str = "NEUTRAL",
) -> Dict[str, Any]:
    """Risk-based spot position sizer modeled after position-sizer skill."""
    if entry_price <= 0 or stop_loss <= 0 or stop_loss >= entry_price:
        return {"allowed": False, "reason": "Invalid entry/stop_loss for long spot trade", "quantity": 0.0}

    eff_risk_pct = risk_pct if risk_pct is not None else settings.risk_per_trade_pct
    if regime_zone == "NEUTRAL":
        eff_risk_pct *= 0.75  # slightly smaller size in mixed regime
    elif regime_zone == "RISK_OFF":
        return {"allowed": False, "reason": "Regime is RISK_OFF; new entries blocked", "quantity": 0.0}

    risk_usdt = equity_usdt * (eff_risk_pct / 100.0)
    risk_per_unit = entry_price - stop_loss
    raw_qty = risk_usdt / risk_per_unit
    notional = raw_qty * entry_price

    # Cap notional to available free cash (95% buffer for spot fees/slippage)
    max_affordable_notional = free_cash_usdt * 0.95
    if max_affordable_notional < 5.0:
        return {"allowed": False, "reason": "Insufficient free cash (<5 USDT)", "quantity": 0.0}

    if notional > max_affordable_notional:
        raw_qty = max_affordable_notional / entry_price
        notional = raw_qty * entry_price
        risk_usdt = raw_qty * risk_per_unit

    return {
        "allowed": True,
        "quantity": round(raw_qty, 6),
        "notional_usdt": round(notional, 4),
        "risk_usdt": round(risk_usdt, 4),
        "risk_pct_effective": round((risk_usdt / equity_usdt) * 100.0, 2) if equity_usdt > 0 else 0.0,
    }
