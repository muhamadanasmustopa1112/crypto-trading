from __future__ import annotations

import asyncio
import base64
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import settings
from app.database import add_log, get_conn, get_state, init_db, list_logs, set_state, utc_now_iso
from app.services.antigravity_oauth import (
    complete_antigravity_login,
    disconnect_antigravity,
    get_antigravity_status,
    start_antigravity_login,
)
from app.services.backtester import run_backtest_on_df
from app.services.bot_runner import close_position_by_id, run_bot_tick
from app.services.crypto_regime import compute_and_save_crypto_regime, get_latest_regime
from app.services.llm_analyst import (
    fetch_available_models,
    get_latest_llm_analysis,
    get_llm_settings,
    is_llm_veto_active,
    run_llm_market_analysis,
    save_llm_settings,
)
from app.services.market_data import BinancePublicClient
from app.services.risk_manager import calculate_position_size, evaluate_circuit_breaker, get_account_summary
from app.services.strategy import HTF_MAP, compute_indicators, evaluate_spot_entry
from app.services.telegram_notifier import is_telegram_configured, send_telegram_message


async def _auto_loop() -> None:
    while True:
        try:
            if get_state("auto_running", "false") == "true":
                await asyncio.to_thread(run_bot_tick, False)
        except Exception as exc:
            add_log("ERROR", "auto_loop", f"Auto-loop error: {exc}")
        await asyncio.sleep(max(15, settings.loop_interval_seconds))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    task = asyncio.create_task(_auto_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Crypto Spot Dry-Run Bot", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def dashboard_basic_auth_middleware(request: Request, call_next):
    expected_user = settings.dashboard_user.strip()
    expected_pass = settings.dashboard_password
    if not expected_user or not expected_pass:
        return await call_next(request)

    if request.url.path == "/api/health" or request.method == "OPTIONS":
        return await call_next(request)

    auth_header = request.headers.get("Authorization", "")
    authorized = False
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
            user, sep, password = decoded.partition(":")
            if sep and secrets.compare_digest(user, expected_user) and secrets.compare_digest(password, expected_pass):
                authorized = True
        except Exception:
            authorized = False

    if not authorized:
        return Response(
            content="Authentication required",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Crypto Spot Bot Desk"'},
        )
    return await call_next(request)


class ToggleRequest(BaseModel):
    running: bool


class RuntimeSettingsRequest(BaseModel):
    initial_capital_usdt: float
    trading_pairs: str
    timeframe: str
    risk_per_trade_pct: float
    max_open_positions: int
    ignore_regime_gate: bool
    allow_short: bool = False
    leverage: float = 1.0
    dynamic_risk: bool = True


class SimulateBuyRequest(BaseModel):
    symbol: str
    stop_loss: float
    take_profit: float
    risk_pct: float


class BacktestRequest(BaseModel):
    symbol: str = "BTC/USDT"
    timeframe: str = "1h"
    days: int = 90
    initial_capital_usdt: float = 62.5
    risk_pct: float = 1.0
    fee_pct: float = 0.1
    allow_short: bool = False
    leverage: float = 1.0
    dynamic_risk: bool = True


class LlmSettingsRequest(BaseModel):
    enabled: bool = True
    veto_enabled: bool = True
    auto_refresh_hours: float = 4.0
    provider: str = "9router_antigravity"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    clear_api_key: bool = False


class LlmModelsProbeRequest(BaseModel):
    provider: str = "antigravity_direct"
    base_url: str = ""
    api_key: str = ""


class AntigravityCompleteRequest(BaseModel):
    callback_url: str
    state: str = ""


def _get_runtime_config() -> Dict[str, Any]:
    raw_pairs = get_state("trading_pairs", settings.trading_pairs)
    pairs = [p.strip().upper() for p in raw_pairs.split(",") if p.strip()] or settings.pairs_list
    return {
        "initial_capital_usdt": float(get_state("initial_capital_usdt", str(settings.initial_capital_usdt))),
        "trading_pairs": ", ".join(pairs),
        "pairs_list": pairs,
        "timeframe": get_state("timeframe", settings.timeframe) or settings.timeframe,
        "risk_per_trade_pct": float(get_state("risk_per_trade_pct", str(settings.risk_per_trade_pct))),
        "max_open_positions": int(float(get_state("max_open_positions", str(settings.max_open_positions)))),
        "ignore_regime_gate": get_state("ignore_regime_gate", "false") == "true",
        "allow_short": get_state("allow_short", "false") == "true",
        "leverage": float(get_state("leverage", "1.0") or "1.0"),
        "dynamic_risk": get_state("dynamic_risk", "true") == "true",
    }


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "dry_run": settings.dry_run}


@app.get("/api/overview")
def get_overview() -> Dict[str, Any]:
    summary = get_account_summary()
    cb = evaluate_circuit_breaker()
    regime = get_latest_regime()
    auto_running = get_state("auto_running", "false") == "true"
    last_tick_at = get_state("last_tick_at", "")
    rt = _get_runtime_config()

    tickers: Dict[str, Any] = {}
    try:
        tickers = BinancePublicClient().fetch_tickers(rt["pairs_list"])
    except Exception:
        tickers = {}

    with get_conn() as conn:
        open_rows = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN' ORDER BY id DESC").fetchall()]

    unrealized_total = 0.0
    for pos in open_rows:
        sym = pos["symbol"]
        side = str(pos.get("side") or "BUY").upper()
        last_price = float(tickers.get(sym, {}).get("last", pos["entry_price"]))
        entry_p = float(pos["entry_price"])
        qty = float(pos["quantity"])
        unrealized_total += (last_price - entry_p) * qty if side == "BUY" else (entry_p - last_price) * qty

    total_equity = summary["cash_equity_usdt"] + unrealized_total

    return {
        "dry_run": settings.dry_run,
        "auto_running": auto_running,
        "last_tick_at": last_tick_at,
        "telegram_configured": is_telegram_configured(),
        "usdt_to_idr_rate": settings.usdt_to_idr_rate,
        "pairs": rt["pairs_list"],
        "timeframe": rt["timeframe"],
        "ignore_regime_gate": rt["ignore_regime_gate"],
        "allow_short": rt["allow_short"],
        "leverage": rt["leverage"],
        "dynamic_risk": rt["dynamic_risk"],
        "tickers": tickers,
        "account": {
            **summary,
            "unrealized_pnl_usdt": round(unrealized_total, 4),
            "total_equity_usdt": round(total_equity, 4),
            "total_equity_idr": round(total_equity * settings.usdt_to_idr_rate),
        },
        "circuit_breaker": cb,
        "regime": regime,
        "llm_veto": is_llm_veto_active(),
        "llm_latest": get_latest_llm_analysis(),
    }


@app.get("/api/positions")
def get_positions() -> Dict[str, List[Dict[str, Any]]]:
    with get_conn() as conn:
        open_rows = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN' ORDER BY id DESC").fetchall()]
        closed_rows = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'CLOSED' ORDER BY id DESC LIMIT 100").fetchall()]

    tickers: Dict[str, Any] = {}
    if open_rows:
        try:
            tickers = BinancePublicClient().fetch_tickers(sorted({r["symbol"] for r in open_rows}))
        except Exception:
            tickers = {}

    for pos in open_rows:
        sym = pos["symbol"]
        side = str(pos.get("side") or "BUY").upper()
        current_price = float(tickers.get(sym, {}).get("last", pos["entry_price"]))
        entry = float(pos["entry_price"])
        stop = float(pos["stop_loss"])
        qty = float(pos["quantity"])
        unrealized = (current_price - entry) * qty if side == "BUY" else (entry - current_price) * qty
        risk_usdt = float(pos.get("risk_usdt") or 0.0)
        raw_dist = (entry - stop) if side == "BUY" else (stop - entry)
        risk_unit = (risk_usdt / qty) if (risk_usdt > 0 and qty > 0) else max(1e-9, abs(raw_dist))
        pos["current_price"] = round(current_price, 4)
        pos["unrealized_pnl_usdt"] = round(unrealized, 4)
        pos["unrealized_r"] = round(((current_price - entry) if side == "BUY" else (entry - current_price)) / risk_unit, 2)

    return {"open": open_rows, "closed": closed_rows}


@app.get("/api/logs")
def get_logs(limit: int = 60) -> Dict[str, List[Dict[str, Any]]]:
    return {"logs": list_logs(limit=limit)}


@app.post("/api/bot/tick")
def trigger_tick() -> Dict[str, Any]:
    return run_bot_tick(force_regime_refresh=False)


@app.post("/api/bot/toggle")
def toggle_bot(body: ToggleRequest) -> Dict[str, Any]:
    set_state("auto_running", "true" if body.running else "false")
    add_log("INFO", "system", f"Auto-loop {'STARTED' if body.running else 'PAUSED'} by user")
    return {"auto_running": body.running}


@app.post("/api/regime/refresh")
def refresh_regime() -> Dict[str, Any]:
    regime = compute_and_save_crypto_regime()
    add_log("INFO", "regime", f"Manual regime refresh: {regime['zone']} ({regime['score']}/100)")
    return regime


@app.post("/api/positions/{position_id}/close")
def manual_close(position_id: int) -> Dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT symbol FROM positions WHERE id = ? AND status = 'OPEN'", (position_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Open position not found")
        symbol = row["symbol"]

    price = BinancePublicClient().fetch_last_price(symbol)
    return close_position_by_id(position_id, price, "MANUAL_EXIT")


@app.get("/api/settings")
def get_runtime_settings() -> Dict[str, Any]:
    return _get_runtime_config()


@app.post("/api/settings")
def update_runtime_settings(body: RuntimeSettingsRequest) -> Dict[str, Any]:
    if body.initial_capital_usdt < 10:
        raise HTTPException(status_code=400, detail="Modal awal minimal 10 USDT")
    if not (0.1 <= body.risk_per_trade_pct <= 10.0):
        raise HTTPException(status_code=400, detail="Risk per trade harus antara 0.1% - 10%")
    if not (1 <= body.max_open_positions <= 10):
        raise HTTPException(status_code=400, detail="Max open positions antara 1 - 10")
    if body.timeframe not in {"5m", "15m", "1h", "4h", "1d"}:
        raise HTTPException(status_code=400, detail="Timeframe tidak didukung")
    if not (1.0 <= body.leverage <= 5.0):
        raise HTTPException(status_code=400, detail="Leverage isolated harus antara 1x - 5x")

    pairs = [p.strip().upper() for p in body.trading_pairs.split(",") if p.strip()]
    if not pairs:
        raise HTTPException(status_code=400, detail="Minimal 1 trading pair harus diisi")

    set_state("initial_capital_usdt", str(round(body.initial_capital_usdt, 2)))
    set_state("trading_pairs", ",".join(pairs))
    set_state("timeframe", body.timeframe)
    set_state("risk_per_trade_pct", str(round(body.risk_per_trade_pct, 2)))
    set_state("max_open_positions", str(body.max_open_positions))
    set_state("ignore_regime_gate", "true" if body.ignore_regime_gate else "false")
    set_state("allow_short", "true" if body.allow_short else "false")
    set_state("leverage", str(round(body.leverage, 2)))
    set_state("dynamic_risk", "true" if body.dynamic_risk else "false")
    add_log(
        "INFO",
        "settings",
        f"Updated runtime settings: pairs={','.join(pairs)}, tf={body.timeframe}, risk={body.risk_per_trade_pct}%, short={body.allow_short}, lev={body.leverage}x",
    )
    return _get_runtime_config()


@app.get("/api/market/chart")
def get_market_chart(symbol: str = "BTC/USDT", timeframe: str = "", limit: int = 240) -> Dict[str, Any]:
    rt = _get_runtime_config()
    tf = timeframe or rt["timeframe"]
    client = BinancePublicClient()
    fetch_limit = max(260, min(500, limit + 210))
    try:
        df = client.fetch_ohlcv_df(symbol, timeframe=tf, limit=fetch_limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gagal mengambil chart {symbol}: {exc}")

    htf_df = None
    htf_tf = HTF_MAP.get(tf)
    if htf_tf:
        try:
            htf_df = client.fetch_ohlcv_df(symbol, timeframe=htf_tf, limit=80)
        except Exception:
            htf_df = None

    ind = compute_indicators(df).tail(limit)
    sig = evaluate_spot_entry(symbol, df, allow_short=rt["allow_short"], htf_df=htf_df)
    candles = []
    for _, row in ind.iterrows():
        candles.append(
            {
                "time": row["timestamp"].isoformat(),
                "open": round(float(row["open"]), 4),
                "high": round(float(row["high"]), 4),
                "low": round(float(row["low"]), 4),
                "close": round(float(row["close"]), 4),
                "volume": round(float(row["volume"]), 2),
                "ema20": round(float(row["ema20"]), 4),
                "ema50": round(float(row["ema50"]), 4),
                "ema200": round(float(row["ema200"]), 4),
                "rsi14": round(float(row["rsi14"]), 2) if row["rsi14"] == row["rsi14"] else 50.0,
            }
        )

    last_close = candles[-1]["close"] if candles else 0.0
    suggested_sl = sig.get("stop_loss", round(last_close * 0.98, 4))
    suggested_tp = sig.get("take_profit", round(last_close + 2.5 * (last_close - suggested_sl), 4))

    return {
        "symbol": symbol,
        "timeframe": tf,
        "candles": candles,
        "evaluation": sig,
        "suggested_sl": suggested_sl,
        "suggested_tp": suggested_tp,
    }


@app.get("/api/scanner")
def get_scanner() -> Dict[str, Any]:
    rt = _get_runtime_config()
    client = BinancePublicClient()
    results = []
    for sym in rt["pairs_list"]:
        try:
            df = client.fetch_ohlcv_df(sym, timeframe=rt["timeframe"], limit=250)
            htf_df = None
            htf_tf = HTF_MAP.get(rt["timeframe"])
            if htf_tf:
                try:
                    htf_df = client.fetch_ohlcv_df(sym, timeframe=htf_tf, limit=80)
                except Exception:
                    htf_df = None
            sig = evaluate_spot_entry(sym, df, allow_short=rt["allow_short"], htf_df=htf_df)
            ind = compute_indicators(df).iloc[-1]
            results.append(
                {
                    "symbol": sym,
                    "close": round(float(ind["close"]), 4),
                    "ema20": round(float(ind["ema20"]), 4),
                    "ema50": round(float(ind["ema50"]), 4),
                    "ema200": round(float(ind["ema200"]), 4),
                    "rsi14": round(float(ind["rsi14"]), 1) if ind["rsi14"] == ind["rsi14"] else 50.0,
                    "signal": sig["signal"],
                    "grade": sig.get("grade"),
                    "htf_bias": sig.get("htf_bias"),
                    "reason": sig["reason"],
                }
            )
        except Exception as exc:
            results.append({"symbol": sym, "signal": "ERROR", "reason": str(exc)})
    return {"timeframe": rt["timeframe"], "items": results}


@app.post("/api/positions/simulate-buy")
def simulate_manual_buy(body: SimulateBuyRequest) -> Dict[str, Any]:
    summary = get_account_summary()
    cb = evaluate_circuit_breaker()
    if cb["recommendation"] != "TRADING_ALLOWED":
        raise HTTPException(status_code=400, detail=f"Diblokir oleh Circuit Breaker ({cb['recommendation']})")

    client = BinancePublicClient()
    entry_price = client.fetch_last_price(body.symbol)
    sizing = calculate_position_size(
        equity_usdt=summary["cash_equity_usdt"],
        free_cash_usdt=summary["free_cash_usdt"],
        entry_price=entry_price,
        stop_loss=body.stop_loss,
        risk_pct=body.risk_pct,
        regime_zone="NEUTRAL",
    )
    if not sizing["allowed"]:
        raise HTTPException(status_code=400, detail=sizing["reason"])
    if body.take_profit <= entry_price:
        raise HTTPException(status_code=400, detail="Take-Profit harus lebih tinggi dari harga Entry")

    regime = get_latest_regime() or {"zone": "NEUTRAL", "score": 50.0}
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO positions (
                symbol, side, status, quantity, entry_price, stop_loss, take_profit,
                risk_usdt, entry_reason, regime_zone, regime_score, opened_at
            ) VALUES (?, 'BUY', 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.symbol,
                sizing["quantity"],
                round(entry_price, 4),
                round(body.stop_loss, 4),
                round(body.take_profit, 4),
                sizing["risk_usdt"],
                "Manual Dry-Run simulation from Desk Planner",
                regime["zone"],
                regime["score"],
                now,
            ),
        )
        conn.commit()
        pos_id = cur.lastrowid

    add_log(
        "INFO",
        "trade_open",
        f"[DRY-RUN MANUAL] Opened BUY {body.symbol} @ ${entry_price:,.2f} (SL ${body.stop_loss:,.2f}, TP ${body.take_profit:,.2f})",
    )
    send_telegram_message(
        f"<b>[DRY-RUN MANUAL] OPEN BUY {body.symbol}</b>\n"
        f"Qty: <code>{sizing['quantity']}</code> (~${sizing['notional_usdt']:.2f})\n"
        f"Entry: <code>${entry_price:,.2f}</code> | SL: <code>${body.stop_loss:,.2f}</code> | TP: <code>${body.take_profit:,.2f}</code>"
    )
    return {"id": pos_id, "symbol": body.symbol, "entry_price": round(entry_price, 4), **sizing}


@app.post("/api/backtest")
def run_backtest(body: BacktestRequest) -> Dict[str, Any]:
    if body.timeframe not in {"15m", "1h", "4h", "1d"}:
        raise HTTPException(status_code=400, detail="Timeframe backtest harus 15m, 1h, 4h, atau 1d")
    if not (7 <= body.days <= 365):
        raise HTTPException(status_code=400, detail="Periode backtest harus antara 7 - 365 hari")
    if body.initial_capital_usdt < 10:
        raise HTTPException(status_code=400, detail="Modal awal minimal 10 USDT")
    if not (0.1 <= body.risk_pct <= 10.0):
        raise HTTPException(status_code=400, detail="Risk per trade antara 0.1% - 10%")
    if not (0.0 <= body.fee_pct <= 1.0):
        raise HTTPException(status_code=400, detail="Fee harus antara 0% - 1%")
    if not (1.0 <= body.leverage <= 5.0):
        raise HTTPException(status_code=400, detail="Leverage isolated harus antara 1x - 5x")

    # Cap 15m window to 30 days to keep fetch fast (~3000 candles)
    effective_days = min(body.days, 30) if body.timeframe == "15m" else body.days

    client = BinancePublicClient()
    try:
        df = client.fetch_historical_ohlcv_df(
            symbol=body.symbol.strip().upper(),
            timeframe=body.timeframe,
            days=effective_days,
        )
        result = run_backtest_on_df(
            symbol=body.symbol.strip().upper(),
            df=df,
            timeframe=body.timeframe,
            initial_capital_usdt=body.initial_capital_usdt,
            risk_pct=body.risk_pct,
            fee_pct=body.fee_pct,
            allow_short=body.allow_short,
            leverage=body.leverage,
            dynamic_risk=body.dynamic_risk,
        )
        result["requested_days"] = body.days
        result["effective_days"] = effective_days
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gagal mengambil data historis Binance: {exc}")


@app.get("/api/llm/settings")
def api_get_llm_settings() -> Dict[str, Any]:
    return get_llm_settings(include_secret=False)


@app.post("/api/llm/settings")
def api_save_llm_settings(body: LlmSettingsRequest) -> Dict[str, Any]:
    try:
        return save_llm_settings(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/llm/antigravity/status")
def api_antigravity_status() -> Dict[str, Any]:
    return get_antigravity_status()


@app.post("/api/llm/antigravity/start")
def api_antigravity_start() -> Dict[str, Any]:
    return start_antigravity_login()


@app.post("/api/llm/antigravity/complete")
def api_antigravity_complete(body: AntigravityCompleteRequest) -> Dict[str, Any]:
    try:
        return complete_antigravity_login(body.callback_url, expected_state=body.state or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gagal menyelesaikan OAuth Antigravity: {exc}")


@app.post("/api/llm/antigravity/logout")
def api_antigravity_logout() -> Dict[str, Any]:
    return disconnect_antigravity()


@app.post("/api/llm/models")
def api_probe_llm_models(body: LlmModelsProbeRequest) -> Dict[str, Any]:
    cfg = get_llm_settings(include_secret=True)
    effective_key = body.api_key.strip() or (cfg.get("api_key", "") if body.provider == cfg["provider"] else "")
    base_url = body.base_url.strip() or cfg["base_url"]
    try:
        models = fetch_available_models(body.provider, base_url, effective_key)
        return {"models": models, "count": len(models)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gagal mengambil daftar model dari {base_url}: {exc}")


@app.get("/api/llm/latest")
def api_get_latest_llm() -> Dict[str, Any]:
    return {
        "settings": get_llm_settings(include_secret=False),
        "veto": is_llm_veto_active(),
        "analysis": get_latest_llm_analysis(),
    }


@app.post("/api/llm/analyze")
def api_run_llm_analysis() -> Dict[str, Any]:
    regime = get_latest_regime()
    cb = evaluate_circuit_breaker()
    scanner_data = get_scanner()
    with get_conn() as conn:
        open_rows = [dict(r) for r in conn.execute("SELECT * FROM positions WHERE status = 'OPEN'").fetchall()]

    try:
        analysis = run_llm_market_analysis(
            regime=regime,
            scanner_items=scanner_data["items"],
            circuit_breaker=cb,
            open_positions=open_rows,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LLM request gagal: {exc}")

    # Optionally forward briefing to Telegram if configured
    if is_telegram_configured():
        veto_txt = "VETO ENTRY AKTIF" if analysis["veto_new_entries"] else "ENTRY DIIZINKAN"
        msg = (
            f"<b>[AI NEWS ANALYST] {analysis['market_bias']} | Event Risk: {analysis['event_risk']}</b>\n"
            f"Gate: <b>{veto_txt}</b> | Posture: <code>{analysis['recommended_posture']}</code> ({analysis['confidence_pct']}%)\n"
            f"Model: <code>{analysis['provider']}/{analysis['model']}</code>\n\n"
            f"{analysis['executive_summary']}"
        )
        send_telegram_message(msg)

    return analysis


@app.post("/api/telegram/test")
def test_telegram() -> Dict[str, Any]:
    summary = get_account_summary()
    regime = get_latest_regime()
    regime_txt = f"{regime['zone']} ({regime['score']}/100)" if regime else "Belum dihitung"
    msg = (
        "<b>[DRY-RUN] Laporan Test Bot Crypto</b>\n"
        f"Equity: <code>${summary['cash_equity_usdt']:.2f}</code> (~Rp {summary['cash_equity_usdt'] * settings.usdt_to_idr_rate:,.0f})\n"
        f"Regime: {regime_txt}\n"
        f"Open Positions: {summary['open_positions_count']} | Closed: {summary['total_closed_trades']}"
    )
    res = send_telegram_message(msg)
    if not res["sent"]:
        raise HTTPException(status_code=400, detail=res["reason"])
    return res


# Serve built Linux Web UI (frontend/dist) when running as standalone/systemd service
_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if (_FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(_FRONTEND_DIST / "assets")), name="assets")


@app.get("/")
def serve_spa_root():
    index_file = _FRONTEND_DIST / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return {"message": "Crypto Spot Desk API is running. Build frontend or run Vite dev server on :5173."}
