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
            "SELECT quantity, entry_price, COALESCE(leverage, 1.0) AS leverage FROM positions WHERE status = 'OPEN'"
        ).fetchall()

    realized_total = sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows)
    total_trades = len(closed_rows)
    wins = sum(1 for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) > 0)
    losses = sum(1 for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) <= 0)
    gross_profit = sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) > 0)
    gross_loss = abs(sum(float(r["realized_pnl_usdt"] or 0.0) for r in closed_rows if float(r["realized_pnl_usdt"] or 0.0) < 0))

    allocated_cost = sum(
        (float(r["quantity"]) * float(r["entry_price"])) / max(1.0, float(r["leverage"] or 1.0))
        for r in open_rows
    )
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


def get_open_correlation_factor(open_positions: List[Dict[str, Any]], side: str) -> float:
    """Scale down risk when stacking same-direction positions across correlated crypto majors."""
    same_dir = sum(1 for p in open_positions if str(p.get("side", "BUY")).upper() == side.upper())
    if same_dir <= 0:
        return 1.0
    if same_dir == 1:
        return 0.65
    return 0.45


def calculate_position_size(
    equity_usdt: float,
    free_cash_usdt: float,
    entry_price: float,
    stop_loss: float,
    risk_pct: Optional[float] = None,
    regime_zone: str = "NEUTRAL",
    side: str = "BUY",
    leverage: float = 1.0,
    confidence_multiplier: float = 1.0,
    correlation_multiplier: float = 1.0,
) -> Dict[str, Any]:
    """Risk-based 2-way (Spot LONG & Isolated Futures LONG/SHORT) position sizer."""
    side_u = side.upper()
    lev = max(1.0, min(10.0, float(leverage or 1.0)))

    if entry_price <= 0 or stop_loss <= 0:
        return {"allowed": False, "reason": "Invalid entry/stop_loss price", "quantity": 0.0}
    if side_u == "BUY" and stop_loss >= entry_price:
        return {"allowed": False, "reason": "Invalid entry/stop_loss for long trade", "quantity": 0.0}
    if side_u == "SELL" and stop_loss <= entry_price:
        return {"allowed": False, "reason": "Invalid entry/stop_loss for short trade", "quantity": 0.0}

    eff_risk_pct = risk_pct if risk_pct is not None else settings.risk_per_trade_pct
    if side_u == "BUY":
        if regime_zone == "NEUTRAL":
            eff_risk_pct *= 0.75
        elif regime_zone == "RISK_OFF":
            return {"allowed": False, "reason": "Regime is RISK_OFF; new LONG entries blocked", "quantity": 0.0}
    else:  # SELL / SHORT
        if regime_zone == "NEUTRAL":
            eff_risk_pct *= 0.75
        elif regime_zone == "RISK_ON":
            return {"allowed": False, "reason": "Regime is RISK_ON; new SHORT entries blocked", "quantity": 0.0}

    eff_risk_pct *= max(0.25, min(1.5, float(confidence_multiplier)))
    eff_risk_pct *= max(0.25, min(1.0, float(correlation_multiplier)))

    risk_usdt = equity_usdt * (eff_risk_pct / 100.0)
    risk_per_unit = (entry_price - stop_loss) if side_u == "BUY" else (stop_loss - entry_price)
    raw_qty = risk_usdt / risk_per_unit
    notional = raw_qty * entry_price
    margin_required = notional / lev

    # Cap isolated margin to available free cash (95% buffer for fees/slippage)
    max_affordable_margin = free_cash_usdt * 0.95
    if max_affordable_margin < 5.0:
        return {"allowed": False, "reason": "Insufficient free cash (<5 USDT)", "quantity": 0.0}

    max_affordable_notional = max_affordable_margin * lev
    if notional > max_affordable_notional:
        raw_qty = max_affordable_notional / entry_price
        notional = raw_qty * entry_price
        margin_required = notional / lev
        risk_usdt = raw_qty * risk_per_unit

    liq_price: Optional[float] = None
    if lev > 1.0:
        # Approximate isolated liquidation price (90% margin wipe buffer)
        if side_u == "BUY":
            liq_price = round(entry_price * max(0.0, 1.0 - (0.9 / lev)), 4)
        else:
            liq_price = round(entry_price * (1.0 + (0.9 / lev)), 4)

    return {
        "allowed": True,
        "side": side_u,
        "leverage": round(lev, 2),
        "quantity": round(raw_qty, 6),
        "notional_usdt": round(notional, 4),
        "margin_usdt": round(margin_required, 4),
        "liquidation_price": liq_price,
        "risk_usdt": round(risk_usdt, 4),
        "risk_pct_effective": round((risk_usdt / equity_usdt) * 100.0, 2) if equity_usdt > 0 else 0.0,
    }
