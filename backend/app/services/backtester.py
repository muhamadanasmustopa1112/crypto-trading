from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd

from app.services.strategy import (
    MIN_BARS_REQUIRED,
    check_entry_at_index,
    compute_indicators,
    derive_htf_bias_series,
)


def _build_verdict(
    total_trades: int,
    total_return_pct: float,
    buy_hold_pct: float,
    profit_factor: float,
    max_dd_pct: float,
) -> Dict[str, str]:
    if total_trades == 0:
        if buy_hold_pct < -5.0:
            return {
                "status": "DEFENSIVE_CASH",
                "summary": (
                    f"Filter EMA200 menahan 100% modal di cash selama pasar turun (Buy & Hold {buy_hold_pct:+.2f}%). "
                    "Modal terlindungi (0% drawdown)."
                ),
            }
        return {
            "status": "INSUFFICIENT_SAMPLE",
            "summary": "Tidak ada sinyal yang memenuhi syarat pada periode ini. Coba perpanjang periode atau ganti pair/timeframe.",
        }
    if total_trades < 8:
        return {
            "status": "INSUFFICIENT_SAMPLE",
            "summary": (
                f"Sampel masih kecil ({total_trades} transaksi, return {total_return_pct:+.2f}% vs Buy & Hold {buy_hold_pct:+.2f}%). "
                "Perpanjang periode ke 180 hari untuk evaluasi lebih kuat."
            ),
        }
    if total_return_pct > 0 and profit_factor >= 1.2 and max_dd_pct <= 15.0:
        rel = "mengungguli" if total_return_pct >= buy_hold_pct else "lebih rendah dari"
        return {
            "status": "CONSTRUCTIVE",
            "summary": (
                f"Strategi v2 menghasilkan profit bersih ({total_return_pct:+.2f}%, PF {profit_factor:.2f}) "
                f"dengan drawdown terkendali (-{max_dd_pct:.2f}%), {rel} Buy & Hold ({buy_hold_pct:+.2f}%)."
            ),
        }
    if total_return_pct >= 0:
        return {
            "status": "MARGINAL",
            "summary": (
                f"Strategi tipis positif/impas ({total_return_pct:+.2f}%, PF {profit_factor:.2f}, max DD -{max_dd_pct:.2f}%) "
                f"dibanding Buy & Hold ({buy_hold_pct:+.2f}%)."
            ),
        }
    return {
        "status": "NEGATIVE",
        "summary": (
            f"Strategi rugi bersih ({total_return_pct:+.2f}%, PF {profit_factor:.2f}, max DD -{max_dd_pct:.2f}%) "
            f"pada periode ini (Buy & Hold: {buy_hold_pct:+.2f}%). Jangan jalankan live tanpa penyesuaian lebih lanjut."
        ),
    }


def run_backtest_on_df(
    symbol: str,
    df: pd.DataFrame,
    timeframe: str = "1h",
    initial_capital_usdt: float = 62.5,
    risk_pct: float = 1.0,
    fee_pct: float = 0.1,
    allow_short: bool = False,
    leverage: float = 1.0,
    dynamic_risk: bool = False,
) -> Dict[str, Any]:
    """
    Bar-by-bar deterministic backtest of Strategy v3:
    - Uses shared check_entry_at_index (MTF HTF filter + EMA200 + EMA20/50 + RSI14 + ADX + Volume + 2.5R TP).
    - Supports Spot (LONG-only) and Isolated Futures 2-Way (LONG + SHORT + Leverage + Dynamic Setup Grading).
    - Conservative intra-bar fill: checks current stop_loss BEFORE take_profit on each bar.
    - After bar survives current SL without hitting TP, trails SL:
        * +1.0R reached -> move SL to Breakeven (+2*fee buffer)
        * +1.6R reached -> move SL to +0.6R Trailing Lock
    """
    if len(df) < MIN_BARS_REQUIRED + 10:
        raise ValueError(f"Minimal {MIN_BARS_REQUIRED + 10} candle dibutuhkan untuk menjalankan backtest EMA200.")

    ind = compute_indicators(df).reset_index(drop=True)
    htf_series = derive_htf_bias_series(ind, timeframe)
    start_idx = MIN_BARS_REQUIRED - 1
    fee_rate = max(0.0, fee_pct) / 100.0
    lev = max(1.0, min(10.0, float(leverage or 1.0)))

    equity = float(initial_capital_usdt)
    peak_equity = equity
    max_drawdown_pct = 0.0
    total_fees = 0.0

    first_price = float(ind.loc[start_idx, "close"])
    last_price = float(ind.loc[len(ind) - 1, "close"])
    buy_hold_return_pct = ((last_price / first_price) - 1.0) * 100.0 if first_price > 0 else 0.0

    open_pos: Dict[str, Any] | None = None
    trades: List[Dict[str, Any]] = []
    equity_curve: List[Dict[str, Any]] = []

    for i in range(start_idx, len(ind)):
        row = ind.iloc[i]
        ts_iso = row["timestamp"].isoformat()
        close = float(row["close"])
        high = float(row["high"])
        low = float(row["low"])

        # 1. Manage existing position
        if open_pos is not None:
            side = open_pos["side"]
            cur_sl = open_pos["stop_loss"]
            tp = open_pos["take_profit"]
            exit_price: float | None = None
            exit_reason: str | None = None

            if side == "BUY":
                if low <= cur_sl:
                    exit_price = cur_sl
                    exit_reason = open_pos["stop_label"]
                elif high >= tp:
                    exit_price = tp
                    exit_reason = "TAKE_PROFIT"
            else:
                if high >= cur_sl:
                    exit_price = cur_sl
                    exit_reason = open_pos["stop_label"]
                elif low <= tp:
                    exit_price = tp
                    exit_reason = "TAKE_PROFIT"

            if exit_price is not None and exit_reason is not None:
                qty = open_pos["quantity"]
                entry = open_pos["entry_price"]
                init_risk = open_pos["initial_risk_unit"]
                exit_fee = (exit_price * qty) * fee_rate
                gross_pnl = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
                net_pnl = gross_pnl - open_pos["entry_fee"] - exit_fee
                equity += gross_pnl - exit_fee
                total_fees += exit_fee

                r_mult = ((exit_price - entry) if side == "BUY" else (entry - exit_price)) / max(1e-9, init_risk)
                trades.append(
                    {
                        "side": side,
                        "grade": open_pos.get("grade", "A"),
                        "entry_time": open_pos["entry_time"],
                        "exit_time": ts_iso,
                        "entry_price": round(entry, 4),
                        "exit_price": round(exit_price, 4),
                        "stop_loss": round(cur_sl, 4),
                        "take_profit": round(tp, 4),
                        "quantity": round(qty, 6),
                        "exit_reason": exit_reason,
                        "pnl_usdt": round(net_pnl, 4),
                        "r_multiple": round(r_mult, 2),
                        "fee_usdt": round(open_pos["entry_fee"] + exit_fee, 4),
                    }
                )
                open_pos = None
            else:
                # Bar survived: apply Breakeven / Trailing Lock for subsequent bars
                entry = open_pos["entry_price"]
                init_risk = open_pos["initial_risk_unit"]
                if side == "BUY":
                    if high >= entry + 1.6 * init_risk:
                        trail_sl = entry + 0.6 * init_risk
                        if trail_sl > open_pos["stop_loss"]:
                            open_pos["stop_loss"] = trail_sl
                            open_pos["stop_label"] = "TRAILING_STOP"
                    elif high >= entry + 1.0 * init_risk:
                        be_sl = entry * (1.0 + 2.0 * fee_rate)
                        if be_sl > open_pos["stop_loss"]:
                            open_pos["stop_loss"] = be_sl
                            open_pos["stop_label"] = "BREAKEVEN_STOP"
                else:
                    if low <= entry - 1.6 * init_risk:
                        trail_sl = entry - 0.6 * init_risk
                        if trail_sl < open_pos["stop_loss"]:
                            open_pos["stop_loss"] = trail_sl
                            open_pos["stop_label"] = "TRAILING_STOP"
                    elif low <= entry - 1.0 * init_risk:
                        be_sl = entry * (1.0 - 2.0 * fee_rate)
                        if be_sl < open_pos["stop_loss"]:
                            open_pos["stop_loss"] = be_sl
                            open_pos["stop_label"] = "BREAKEVEN_STOP"

        # 2. Check new entry if flat
        if open_pos is None and equity >= 5.0:
            htf_bias = str(htf_series.iloc[i]) if htf_series is not None else None
            sig = check_entry_at_index(ind, i, symbol, allow_short=allow_short, htf_bias=htf_bias)
            if sig["signal"] in {"BUY", "SELL"}:
                side = sig["signal"]
                entry_p = float(sig["entry_price"])
                sl_p = float(sig["stop_loss"])
                tp_p = float(sig["take_profit"])
                risk_per_unit = (entry_p - sl_p) if side == "BUY" else (sl_p - entry_p)
                if risk_per_unit > 0:
                    mult = float(sig.get("risk_multiplier", 1.0)) if dynamic_risk else 1.0
                    risk_usdt = equity * ((risk_pct * mult) / 100.0)
                    qty = risk_usdt / risk_per_unit
                    notional = qty * entry_p
                    max_notional = equity * 0.95 * lev
                    if notional > max_notional:
                        qty = max_notional / entry_p
                        notional = qty * entry_p

                    entry_fee = notional * fee_rate
                    equity -= entry_fee
                    total_fees += entry_fee

                    open_pos = {
                        "side": side,
                        "grade": sig.get("grade", "A"),
                        "entry_time": ts_iso,
                        "entry_price": entry_p,
                        "stop_loss": sl_p,
                        "initial_risk_unit": risk_per_unit,
                        "stop_label": "STOP_LOSS",
                        "take_profit": tp_p,
                        "quantity": qty,
                        "entry_fee": entry_fee,
                    }

        mtm_equity = equity
        if open_pos is not None:
            if open_pos["side"] == "BUY":
                mtm_equity += (close - open_pos["entry_price"]) * open_pos["quantity"]
            else:
                mtm_equity += (open_pos["entry_price"] - close) * open_pos["quantity"]

        if mtm_equity > peak_equity:
            peak_equity = mtm_equity
        if peak_equity > 0:
            dd = ((peak_equity - mtm_equity) / peak_equity) * 100.0
            if dd > max_drawdown_pct:
                max_drawdown_pct = dd

        bh_equity = initial_capital_usdt * (close / first_price) if first_price > 0 else initial_capital_usdt
        equity_curve.append(
            {
                "time": ts_iso,
                "equity": round(mtm_equity, 4),
                "buy_hold_equity": round(bh_equity, 4),
            }
        )

    if open_pos is not None:
        side = open_pos["side"]
        qty = open_pos["quantity"]
        entry = open_pos["entry_price"]
        init_risk = open_pos["initial_risk_unit"]
        exit_fee = (last_price * qty) * fee_rate
        gross_pnl = (last_price - entry) * qty if side == "BUY" else (entry - last_price) * qty
        net_pnl = gross_pnl - open_pos["entry_fee"] - exit_fee
        equity += gross_pnl - exit_fee
        total_fees += exit_fee
        r_mult = ((last_price - entry) if side == "BUY" else (entry - last_price)) / max(1e-9, init_risk)
        trades.append(
            {
                "side": side,
                "grade": open_pos.get("grade", "A"),
                "entry_time": open_pos["entry_time"],
                "exit_time": ind.iloc[-1]["timestamp"].isoformat(),
                "entry_price": round(entry, 4),
                "exit_price": round(last_price, 4),
                "stop_loss": round(open_pos["stop_loss"], 4),
                "take_profit": round(open_pos["take_profit"], 4),
                "quantity": round(qty, 6),
                "exit_reason": "END_OF_PERIOD",
                "pnl_usdt": round(net_pnl, 4),
                "r_multiple": round(r_mult, 2),
                "fee_usdt": round(open_pos["entry_fee"] + exit_fee, 4),
            }
        )
        if equity_curve:
            equity_curve[-1]["equity"] = round(equity, 4)

    if len(equity_curve) > 160:
        step = max(1, len(equity_curve) // 160)
        sampled = equity_curve[::step]
        if sampled[-1]["time"] != equity_curve[-1]["time"]:
            sampled.append(equity_curve[-1])
        equity_curve = sampled

    total_trades = len(trades)
    wins = sum(1 for t in trades if t["pnl_usdt"] > 0)
    losses = total_trades - wins
    long_trades = sum(1 for t in trades if t.get("side") == "BUY")
    short_trades = sum(1 for t in trades if t.get("side") == "SELL")
    win_rate_pct = (wins / total_trades * 100.0) if total_trades > 0 else 0.0

    gross_profit = sum(t["pnl_usdt"] for t in trades if t["pnl_usdt"] > 0)
    gross_loss = abs(sum(t["pnl_usdt"] for t in trades if t["pnl_usdt"] < 0))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
    expectancy_r = (sum(t["r_multiple"] for t in trades) / total_trades) if total_trades > 0 else 0.0
    total_return_pct = ((equity - initial_capital_usdt) / initial_capital_usdt * 100.0) if initial_capital_usdt > 0 else 0.0

    verdict = _build_verdict(
        total_trades=total_trades,
        total_return_pct=total_return_pct,
        buy_hold_pct=buy_hold_return_pct,
        profit_factor=profit_factor,
        max_dd_pct=max_drawdown_pct,
    )

    mode_label = f"v3 MTF 2-Way ({lev:.1f}x)" if allow_short else "v3 MTF Spot (EMA200 + BE/Trail)"

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy_version": mode_label,
        "allow_short": allow_short,
        "leverage": lev,
        "dynamic_risk": dynamic_risk,
        "candles_analyzed": len(ind) - start_idx,
        "period_start": ind.iloc[start_idx]["timestamp"].isoformat(),
        "period_end": ind.iloc[-1]["timestamp"].isoformat(),
        "initial_capital_usdt": round(initial_capital_usdt, 4),
        "final_equity_usdt": round(equity, 4),
        "net_pnl_usdt": round(equity - initial_capital_usdt, 4),
        "total_return_pct": round(total_return_pct, 2),
        "buy_and_hold_return_pct": round(buy_hold_return_pct, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
        "total_trades": total_trades,
        "long_trades": long_trades,
        "short_trades": short_trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(win_rate_pct, 1),
        "profit_factor": round(profit_factor, 2),
        "expectancy_r": round(expectancy_r, 2),
        "total_fees_usdt": round(total_fees, 4),
        "fee_pct": fee_pct,
        "risk_pct": risk_pct,
        "verdict": verdict,
        "equity_curve": equity_curve,
        "trades": list(reversed(trades))[:150],
    }
