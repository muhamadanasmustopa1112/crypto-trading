from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.database import add_log, get_conn, get_state, set_state, utc_now_iso
from app.services.crypto_regime import compute_and_save_crypto_regime, get_latest_regime
from app.services.llm_analyst import (
    get_llm_avoid_symbols,
    is_llm_analysis_stale,
    is_llm_veto_active,
    run_llm_market_analysis,
)
from app.services.market_data import BinancePublicClient
from app.services.risk_manager import (
    calculate_position_size,
    evaluate_circuit_breaker,
    get_account_summary,
    get_open_correlation_factor,
)
from app.services.strategy import HTF_MAP, compute_indicators, evaluate_spot_entry
from app.services.telegram_notifier import is_telegram_configured, send_telegram_message


def _is_regime_stale(regime: Optional[Dict[str, Any]], max_age_hours: float = 4.0) -> bool:
    if not regime:
        return True
    try:
        dt = datetime.fromisoformat(regime["created_at"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) > timedelta(hours=max_age_hours)
    except Exception:
        return True


def _build_postmortem(entry_price: float, exit_price: float, stop_loss: float, exit_reason: str, r_mult: float) -> str:
    if exit_reason == "TAKE_PROFIT":
        return f"Target hit ({r_mult:+.2f}R). Setup followed trend & risk plan cleanly."
    if exit_reason == "TRAILING_STOP":
        return f"Trailing stop locked profit ({r_mult:+.2f}R) at ${exit_price:,.2f}."
    if exit_reason == "BREAKEVEN_STOP":
        return f"Breakeven stop protected capital ({r_mult:+.2f}R) after reaching +1R."
    if exit_reason == "STOP_LOSS":
        return f"Stop-loss triggered ({r_mult:+.2f}R). Risk contained within planned stop (${stop_loss:,.2f})."
    return f"Manual exit ({r_mult:+.2f}R) at ${exit_price:,.2f} vs entry ${entry_price:,.2f}."


def _initial_risk_unit(entry: float, stop: float, risk_usdt: float, qty: float, side: str = "BUY") -> float:
    if risk_usdt > 0 and qty > 0:
        return risk_usdt / qty
    dist = (entry - stop) if side.upper() == "BUY" else (stop - entry)
    return max(1e-9, abs(dist))


def _fetch_htf_df_safe(client: BinancePublicClient, sym: str, timeframe: str):
    htf = HTF_MAP.get(timeframe)
    if not htf:
        return None
    try:
        return client.fetch_ohlcv_df(sym, timeframe=htf, limit=80)
    except Exception:
        return None


def _evaluate_entry_compat(sym: str, df, allow_short: bool, htf_df) -> Dict[str, Any]:
    try:
        return evaluate_spot_entry(sym, df, allow_short=allow_short, htf_df=htf_df)
    except TypeError:
        return evaluate_spot_entry(sym, df)


def close_position_by_id(
    position_id: int,
    exit_price: float,
    exit_reason: str = "MANUAL_EXIT",
) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM positions WHERE id = ? AND status = 'OPEN'", (position_id,)).fetchone()
        if not row:
            raise ValueError(f"Open position {position_id} not found")

        side = str(row["side"] or "BUY").upper()
        qty = float(row["quantity"])
        entry = float(row["entry_price"])
        stop = float(row["stop_loss"])
        risk_unit = _initial_risk_unit(entry, stop, float(row["risk_usdt"]), qty, side=side)
        pnl_usdt = (exit_price - entry) * qty if side == "BUY" else (entry - exit_price) * qty
        r_mult = ((exit_price - entry) if side == "BUY" else (entry - exit_price)) / risk_unit
        postmortem = _build_postmortem(entry, exit_price, stop, exit_reason, r_mult)
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE positions
            SET status = 'CLOSED',
                closed_at = ?,
                exit_price = ?,
                exit_reason = ?,
                realized_pnl_usdt = ?,
                r_multiple = ?,
                postmortem_note = ?
            WHERE id = ?
            """,
            (now, round(exit_price, 4), exit_reason, round(pnl_usdt, 4), round(r_mult, 2), postmortem, position_id),
        )
        conn.commit()

    symbol = row["symbol"]
    idr_pnl = pnl_usdt * settings.usdt_to_idr_rate
    level = "INFO" if pnl_usdt >= 0 else "WARN"
    add_log(
        level,
        "trade_close",
        f"[DRY-RUN] Closed {side} {symbol} ({exit_reason}) @ ${exit_price:,.2f} | PnL: {pnl_usdt:+.2f} USDT ({r_mult:+.2f}R)",
        {"position_id": position_id, "side": side, "pnl_usdt": round(pnl_usdt, 4), "r_multiple": round(r_mult, 2)},
    )

    msg = (
        f"<b>[DRY-RUN] CLOSE {side} {symbol}</b> ({exit_reason})\n"
        f"Entry: <code>${entry:,.2f}</code> → Exit: <code>${exit_price:,.2f}</code>\n"
        f"PnL: <b>{pnl_usdt:+.2f} USDT</b> (~Rp {idr_pnl:+,.0f}) | <b>{r_mult:+.2f}R</b>\n"
        f"Postmortem: {postmortem}"
    )
    send_telegram_message(msg)
    return {"id": position_id, "symbol": symbol, "side": side, "pnl_usdt": round(pnl_usdt, 4), "r_multiple": round(r_mult, 2)}


def run_bot_tick(force_regime_refresh: bool = False) -> Dict[str, Any]:
    client = BinancePublicClient()
    actions: List[str] = []

    # 1. Crypto Regime Check
    regime = get_latest_regime()
    if force_regime_refresh or _is_regime_stale(regime):
        try:
            regime = compute_and_save_crypto_regime(client)
            add_log("INFO", "regime", f"Updated Crypto Regime: {regime['zone']} ({regime['score']}/100)")
        except Exception as exc:
            add_log("WARN", "regime", f"Regime refresh failed: {exc}")
            if not regime:
                regime = {"score": 50.0, "zone": "NEUTRAL", "guidance": "Fallback neutral (regime fetch failed)"}

    # 2. Fetch live prices for open positions + watchlist
    raw_pairs = get_state("trading_pairs", settings.trading_pairs)
    pairs_list = [p.strip() for p in raw_pairs.split(",") if p.strip()] or settings.pairs_list
    timeframe = get_state("timeframe", settings.timeframe) or settings.timeframe
    max_open_positions = int(float(get_state("max_open_positions", str(settings.max_open_positions))))
    risk_per_trade_pct = float(get_state("risk_per_trade_pct", str(settings.risk_per_trade_pct)))
    ignore_regime_gate = get_state("ignore_regime_gate", "false") == "true"
    allow_short = get_state("allow_short", "false") == "true"
    leverage = max(1.0, min(5.0, float(get_state("leverage", "1.0") or "1.0")))
    dynamic_risk = get_state("dynamic_risk", "true") == "true"

    with get_conn() as conn:
        open_positions = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN' ORDER BY id ASC").fetchall()]

    symbols_needed = sorted(set(pairs_list + [p["symbol"] for p in open_positions]))
    tickers = client.fetch_tickers(symbols_needed)

    # 3. Monitor Open Positions (SL / TP + Breakeven/Trailing Stop — 2-Way BUY & SELL)
    for pos in open_positions:
        sym = pos["symbol"]
        if sym not in tickers:
            continue
        side = str(pos.get("side") or "BUY").upper()
        price = tickers[sym]["last"]
        entry = float(pos["entry_price"])
        cur_sl = float(pos["stop_loss"])
        tp = float(pos["take_profit"])
        risk_unit = _initial_risk_unit(entry, cur_sl, float(pos["risk_usdt"]), float(pos["quantity"]), side=side)

        if side == "BUY":
            if price <= cur_sl:
                reason = "TRAILING_STOP" if cur_sl > entry * 1.003 else ("BREAKEVEN_STOP" if cur_sl >= entry else "STOP_LOSS")
                close_position_by_id(pos["id"], price, reason)
                actions.append(f"Closed BUY {sym} at {reason} (${price:,.2f})")
            elif price >= tp:
                close_position_by_id(pos["id"], price, "TAKE_PROFIT")
                actions.append(f"Closed BUY {sym} at TAKE_PROFIT (${price:,.2f})")
            else:
                new_sl: Optional[float] = None
                trail_label = ""
                if price >= entry + 1.6 * risk_unit:
                    candidate = round(entry + 0.6 * risk_unit, 4)
                    if candidate > cur_sl:
                        new_sl = candidate
                        trail_label = "Trailing +0.6R"
                elif price >= entry + 1.0 * risk_unit:
                    candidate = round(entry * 1.002, 4)
                    if candidate > cur_sl:
                        new_sl = candidate
                        trail_label = "Breakeven (+0.2%)"

                if new_sl is not None:
                    with get_conn() as conn:
                        conn.execute("UPDATE positions SET stop_loss = ? WHERE id = ?", (new_sl, pos["id"]))
                        conn.commit()
                    add_log("INFO", "risk_trail", f"[DRY-RUN] {sym} (BUY) SL dinaikkan ke ${new_sl:,.2f} ({trail_label})")
                    actions.append(f"Trailed BUY {sym} SL -> ${new_sl:,.2f} ({trail_label})")
        else:  # SELL / SHORT
            if price >= cur_sl:
                reason = "TRAILING_STOP" if cur_sl < entry * 0.997 else ("BREAKEVEN_STOP" if cur_sl <= entry else "STOP_LOSS")
                close_position_by_id(pos["id"], price, reason)
                actions.append(f"Closed SELL {sym} at {reason} (${price:,.2f})")
            elif price <= tp:
                close_position_by_id(pos["id"], price, "TAKE_PROFIT")
                actions.append(f"Closed SELL {sym} at TAKE_PROFIT (${price:,.2f})")
            else:
                new_sl = None
                trail_label = ""
                if price <= entry - 1.6 * risk_unit:
                    candidate = round(entry - 0.6 * risk_unit, 4)
                    if candidate < cur_sl:
                        new_sl = candidate
                        trail_label = "Trailing +0.6R"
                elif price <= entry - 1.0 * risk_unit:
                    candidate = round(entry * 0.998, 4)
                    if candidate < cur_sl:
                        new_sl = candidate
                        trail_label = "Breakeven (-0.2%)"

                if new_sl is not None:
                    with get_conn() as conn:
                        conn.execute("UPDATE positions SET stop_loss = ? WHERE id = ?", (new_sl, pos["id"]))
                        conn.commit()
                    add_log("INFO", "risk_trail", f"[DRY-RUN] {sym} (SELL) SL diturunkan ke ${new_sl:,.2f} ({trail_label})")
                    actions.append(f"Trailed SELL {sym} SL -> ${new_sl:,.2f} ({trail_label})")

    # 4. Evaluate Circuit Breaker & Auto-Refresh AI News Analysis when stale
    cb = evaluate_circuit_breaker()
    summary = get_account_summary()

    # Cache OHLCV evaluations per pair within this tick to avoid duplicate Binance calls
    pair_eval_cache: Dict[str, Dict[str, Any]] = {}

    if is_llm_analysis_stale():
        set_state("llm_last_auto_attempt_at", utc_now_iso())
        scanner_snapshot: List[Dict[str, Any]] = []
        for sym in pairs_list:
            try:
                df = client.fetch_ohlcv_df(sym, timeframe=timeframe, limit=250)
                htf_df = _fetch_htf_df_safe(client, sym, timeframe)
                sig = _evaluate_entry_compat(sym, df, allow_short=allow_short, htf_df=htf_df)
                ind_last = compute_indicators(df).iloc[-1]
                pair_eval_cache[sym] = sig
                scanner_snapshot.append(
                    {
                        "symbol": sym,
                        "close": round(float(ind_last["close"]), 4),
                        "ema20": round(float(ind_last["ema20"]), 4),
                        "ema50": round(float(ind_last["ema50"]), 4),
                        "ema200": round(float(ind_last["ema200"]), 4),
                        "rsi14": round(float(ind_last["rsi14"]), 1) if ind_last["rsi14"] == ind_last["rsi14"] else 50.0,
                        "signal": sig["signal"],
                        "reason": sig["reason"],
                    }
                )
            except Exception as exc:
                scanner_snapshot.append({"symbol": sym, "signal": "ERROR", "reason": str(exc)})

        try:
            ai_res = run_llm_market_analysis(
                regime=regime,
                scanner_items=scanner_snapshot,
                circuit_breaker=cb,
                open_positions=open_positions,
            )
            actions.append(
                f"Auto-refreshed AI News ({ai_res['market_bias']} / EventRisk {ai_res['event_risk']} / Veto={'ON' if ai_res['veto_new_entries'] else 'OFF'})"
            )
            if is_telegram_configured():
                veto_txt = "VETO ENTRY AKTIF" if ai_res["veto_new_entries"] else "ENTRY DIIZINKAN"
                send_telegram_message(
                    f"<b>[AUTO AI NEWS] {ai_res['market_bias']} | Risk: {ai_res['event_risk']}</b>\n"
                    f"Gate: <b>{veto_txt}</b> | Posture: <code>{ai_res['recommended_posture']}</code> ({ai_res['confidence_pct']}%)\n\n"
                    f"{ai_res['executive_summary']}"
                )
        except Exception as exc:
            add_log("WARN", "llm_auto_refresh", f"Auto-refresh AI News skipped/failed: {exc}")

    llm_veto = is_llm_veto_active()
    avoid_symbols = get_llm_avoid_symbols()

    if cb["recommendation"] != "TRADING_ALLOWED":
        add_log("WARN", "risk_gate", f"New entries blocked by Circuit Breaker: {cb['recommendation']}")
        actions.append(f"Entries blocked: {cb['recommendation']}")
    elif llm_veto["active"]:
        add_log("WARN", "llm_veto", llm_veto["reason"])
        actions.append(llm_veto["reason"])
    elif regime["zone"] == "RISK_OFF" and not ignore_regime_gate and not allow_short:
        add_log("INFO", "regime_gate", f"New entries paused: Crypto Regime is RISK_OFF ({regime['score']}/100)")
        actions.append("Entries paused: RISK_OFF")
    elif summary["open_positions_count"] >= max_open_positions:
        actions.append(f"Max open positions reached ({summary['open_positions_count']}/{max_open_positions})")
    else:
        with get_conn() as conn:
            active_open_positions = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN'").fetchall()]
        open_symbols = {p["symbol"] for p in active_open_positions}
        slots_left = max_open_positions - len(active_open_positions)

        for sym in pairs_list:
            if slots_left <= 0:
                break
            if sym in open_symbols:
                continue
            if sym in avoid_symbols:
                add_log("INFO", "llm_pair_filter", f"{sym} dilewati (AI AVOID): {avoid_symbols[sym]}")
                actions.append(f"Skipped {sym} (AI AVOID)")
                continue

            if sym in pair_eval_cache:
                sig = pair_eval_cache[sym]
            else:
                try:
                    df = client.fetch_ohlcv_df(sym, timeframe=timeframe, limit=250)
                    htf_df = _fetch_htf_df_safe(client, sym, timeframe)
                    sig = _evaluate_entry_compat(sym, df, allow_short=allow_short, htf_df=htf_df)
                except Exception as exc:
                    add_log("WARN", "strategy", f"Failed to evaluate {sym}: {exc}")
                    continue

            if sig["signal"] not in {"BUY", "SELL"}:
                add_log("INFO", "scan", sig["reason"])
                continue

            side = sig["signal"]
            eff_regime_zone = "NEUTRAL" if ignore_regime_gate else regime["zone"]
            if side == "BUY" and eff_regime_zone == "RISK_OFF":
                add_log("INFO", "regime_gate", f"{sym} BUY ditahan karena Regime RISK_OFF")
                continue
            if side == "SELL" and eff_regime_zone == "RISK_ON":
                add_log("INFO", "regime_gate", f"{sym} SELL ditahan karena Regime RISK_ON")
                continue

            # Refresh free cash before sizing
            summary = get_account_summary()
            conf_mult = float(sig.get("risk_multiplier", 1.0)) if dynamic_risk else 1.0
            corr_mult = get_open_correlation_factor(active_open_positions, side)
            eff_lev = leverage if allow_short else 1.0
            sizing = calculate_position_size(
                equity_usdt=summary["cash_equity_usdt"],
                free_cash_usdt=summary["free_cash_usdt"],
                entry_price=sig["entry_price"],
                stop_loss=sig["stop_loss"],
                risk_pct=risk_per_trade_pct,
                regime_zone=eff_regime_zone,
                side=side,
                leverage=eff_lev,
                confidence_multiplier=conf_mult,
                correlation_multiplier=corr_mult,
            )
            if not sizing["allowed"]:
                add_log("WARN", "position_sizer", f"{sym} ({side}) skipped: {sizing['reason']}")
                continue

            now = utc_now_iso()
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO positions (
                        symbol, side, status, quantity, entry_price, stop_loss, take_profit,
                        risk_usdt, entry_reason, regime_zone, regime_score, opened_at, leverage
                    ) VALUES (?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sym,
                        side,
                        sizing["quantity"],
                        sig["entry_price"],
                        sig["stop_loss"],
                        sig["take_profit"],
                        sizing["risk_usdt"],
                        sig["reason"],
                        regime["zone"],
                        regime["score"],
                        now,
                        sizing["leverage"],
                    ),
                )
                conn.commit()

            slots_left -= 1
            open_symbols.add(sym)
            active_open_positions.append({"symbol": sym, "side": side})
            lev_txt = f" ({sizing['leverage']:.1f}x)" if sizing["leverage"] > 1.0 else ""
            msg = (
                f"<b>[DRY-RUN] OPEN {side} {sym}{lev_txt}</b> [{sig.get('grade', 'A')}]\n"
                f"Qty: <code>{sizing['quantity']}</code> (~${sizing['notional_usdt']:.2f}, Margin ${sizing['margin_usdt']:.2f})\n"
                f"Entry: <code>${sig['entry_price']:,.2f}</code>\n"
                f"SL: <code>${sig['stop_loss']:,.2f}</code> | TP: <code>${sig['take_profit']:,.2f}</code>\n"
                f"Risk: <b>${sizing['risk_usdt']:.2f}</b> ({sizing['risk_pct_effective']}%) | Regime: {regime['zone']} ({regime['score']})\n"
                f"Reason: {sig['reason']}"
            )
            add_log(
                "INFO",
                "trade_open",
                f"[DRY-RUN] Opened {side} {sym}{lev_txt} [{sig.get('grade', 'A')}] @ ${sig['entry_price']:,.2f} (SL ${sig['stop_loss']:,.2f}, TP ${sig['take_profit']:,.2f})",
            )
            send_telegram_message(msg)
            actions.append(f"Opened {side} {sym}{lev_txt} @ ${sig['entry_price']:,.2f}")

    now_iso = utc_now_iso()
    set_state("last_tick_at", now_iso)
    return {
        "tick_at": now_iso,
        "regime": {"zone": regime["zone"], "score": regime["score"]},
        "circuit_breaker": cb["recommendation"],
        "actions": actions or ["No new trades; monitoring market."],
    }
