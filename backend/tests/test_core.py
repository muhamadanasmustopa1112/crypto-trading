from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.database import get_conn, init_db, set_state, utc_now_iso
from app.services.risk_manager import calculate_position_size, evaluate_circuit_breaker
from app.services.strategy import evaluate_spot_entry


def test_position_sizer_respects_risk_and_cash() -> None:
    res = calculate_position_size(
        equity_usdt=100.0,
        free_cash_usdt=100.0,
        entry_price=100.0,
        stop_loss=95.0,
        risk_pct=1.0,
        regime_zone="RISK_ON",
    )
    assert res["allowed"] is True
    assert res["risk_usdt"] == 1.0
    assert res["quantity"] == 0.2

    blocked = calculate_position_size(
        equity_usdt=100.0,
        free_cash_usdt=100.0,
        entry_price=100.0,
        stop_loss=95.0,
        regime_zone="RISK_OFF",
    )
    assert blocked["allowed"] is False


def test_circuit_breaker_triggers_cooldown_on_two_losses(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    init_db(db_file)
    set_state("initial_capital_usdt", "100.0", db_path=db_file)
    now = datetime.now(timezone.utc)

    with get_conn(db_file) as conn:
        for i in range(2):
            conn.execute(
                """
                INSERT INTO positions (
                    symbol, side, status, quantity, entry_price, stop_loss, take_profit,
                    risk_usdt, entry_reason, regime_zone, regime_score, opened_at,
                    closed_at, exit_price, exit_reason, realized_pnl_usdt, r_multiple
                ) VALUES (?, 'BUY', 'CLOSED', 1.0, 100.0, 99.0, 102.0, 1.0, 'test', 'NEUTRAL', 55.0, ?, ?, 99.0, 'STOP_LOSS', -0.5, -0.5)
                """,
                ("BTC/USDT", utc_now_iso(), now.isoformat()),
            )
        conn.commit()

    cb = evaluate_circuit_breaker(now=now, db_path=db_file)
    assert cb["recommendation"] == "COOLDOWN"
    assert cb["metrics"]["consecutive_losses"] == 2


def test_strategy_generates_buy_on_uptrend_pullback() -> None:
    # Construct synthetic uptrend (>210 bars for EMA200) followed by a realistic 8-bar pullback & bounce (RSI14 ~55)
    n = 260
    t = np.arange(n, dtype=float)
    base = 100.0 + 0.3 * t + 2.0 * np.sin(t * 0.4)
    anchor = base[-10]
    base[-10:] = [
        anchor + 1.0,
        anchor + 1.6,
        anchor + 0.9,
        anchor + 0.1,
        anchor - 0.8,
        anchor - 1.3,
        anchor - 0.9,
        anchor - 0.5,
        anchor + 0.1,
        anchor + 0.7,
    ]
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base - 0.3,
            "high": base + 0.9,
            "low": base - 0.9,
            "close": base,
            "volume": np.full(n, 1000.0),
        }
    )
    sig = evaluate_spot_entry("BTC/USDT", df)
    assert sig["signal"] == "BUY", f"Unexpected HOLD: {sig}"
    assert sig["stop_loss"] < sig["entry_price"] < sig["take_profit"]


def test_strategy_blocks_entry_in_bear_market() -> None:
    n = 260
    t = np.arange(n, dtype=float)
    base = 200.0 - 0.3 * t + 1.5 * np.sin(t * 0.4)
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base - 0.2,
            "high": base + 0.8,
            "low": base - 0.8,
            "close": base,
            "volume": np.full(n, 1000.0),
        }
    )
    sig = evaluate_spot_entry("BTC/USDT", df)
    assert sig["signal"] == "HOLD"
    assert "EMA200" in sig["reason"]


def test_simulate_buy_endpoint(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import main as main_mod
    from app.config import settings

    db_file = tmp_path / "api_test.db"
    monkeypatch.setattr(settings, "database_path", str(db_file))
    init_db(db_file)
    monkeypatch.setattr(main_mod.BinancePublicClient, "fetch_last_price", lambda self, sym: 60000.0)

    client = TestClient(main_mod.app)
    resp = client.post(
        "/api/positions/simulate-buy",
        json={"symbol": "BTC/USDT", "stop_loss": 58800.0, "take_profit": 62400.0, "risk_pct": 1.0},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["symbol"] == "BTC/USDT"
    assert data["entry_price"] == 60000.0
    assert data["quantity"] > 0


def test_backtester_and_endpoint(monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import main as main_mod
    from app.services.backtester import run_backtest_on_df

    n = 340
    t = np.arange(n, dtype=float)
    # Trending up with oscillations so entries & exits trigger cleanly after 210-bar EMA200 warmup
    base = 100.0 + 0.35 * t + 3.8 * np.sin(t * 0.32)
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base - 0.3,
            "high": base + 1.6,
            "low": base - 1.6,
            "close": base,
            "volume": np.full(n, 500.0),
        }
    )

    res = run_backtest_on_df("BTC/USDT", df, timeframe="1h", initial_capital_usdt=100.0, risk_pct=1.0, fee_pct=0.1)
    assert res["candles_analyzed"] == n - 209
    assert res["total_trades"] >= 1
    assert res["total_fees_usdt"] > 0
    assert len(res["equity_curve"]) > 10
    assert res["verdict"]["status"] in {"DEFENSIVE_CASH", "INSUFFICIENT_SAMPLE", "CONSTRUCTIVE", "MARGINAL", "NEGATIVE"}

    monkeypatch.setattr(main_mod.BinancePublicClient, "fetch_historical_ohlcv_df", lambda self, **kw: df)
    client = TestClient(main_mod.app)
    resp = client.post(
        "/api/backtest",
        json={"symbol": "BTC/USDT", "timeframe": "1h", "days": 90, "initial_capital_usdt": 100.0, "risk_pct": 1.0, "fee_pct": 0.1},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["total_trades"] == res["total_trades"]


def test_llm_settings_and_risk_veto_gate(tmp_path: Path, monkeypatch) -> None:
    import json
    from app.services import llm_analyst

    db_file = tmp_path / "llm_test.db"
    init_db(db_file)

    saved = llm_analyst.save_llm_settings(
        {
            "enabled": True,
            "veto_enabled": True,
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-secret-test-123456",
        },
        db_path=db_file,
    )
    assert saved["provider"] == "deepseek"
    assert saved["has_api_key"] is True
    assert "api_key" not in saved
    assert "sk-secret-test-123456" not in str(saved)

    fake_json = json.dumps(
        {
            "market_bias": "BEARISH",
            "event_risk": "HIGH",
            "veto_new_entries": True,
            "confidence_pct": 84,
            "recommended_posture": "DEFENSIVE_CASH",
            "executive_summary": "Berita makro hawkish & arus keluar ETF menekan BTC.",
            "news_catalysts": [{"headline": "CPI hotter than expected", "impact": "BEARISH", "takeaway": "Likuiditas ketat"}],
            "pair_recommendations": [{"symbol": "BTC/USDT", "action": "AVOID", "reason": "Di bawah EMA200"}],
            "strategy_adjustments": ["Tahan cash hingga harga kembali di atas EMA200"],
        }
    )
    monkeypatch.setattr(llm_analyst, "_call_llm_completion", lambda cfg, sp, up: f"```json\n{fake_json}\n```")

    analysis = llm_analyst.run_llm_market_analysis(
        regime={"zone": "RISK_OFF", "score": 32.0},
        scanner_items=[],
        circuit_breaker={"recommendation": "TRADING_ALLOWED", "metrics": {}},
        open_positions=[],
        news_items=[{"source": "CoinDesk", "title": "CPI hotter", "published": "today", "summary": "Macro pressure", "link": ""}],
        db_path=db_file,
    )
    assert analysis["market_bias"] == "BEARISH"
    assert analysis["veto_new_entries"] is True

    veto = llm_analyst.is_llm_veto_active(db_path=db_file)
    assert veto["active"] is True
    assert "BEARISH" in veto["reason"]


def test_antigravity_direct_oauth_flow(tmp_path: Path, monkeypatch) -> None:
    from app.services import antigravity_oauth as ag

    db_file = tmp_path / "ag_oauth.db"
    init_db(db_file)
    monkeypatch.setattr(ag, "_try_start_local_callback_server", lambda db_path=None: False)

    started = ag.start_antigravity_login(db_path=db_file)
    assert "accounts.google.com/o/oauth2/v2/auth" in started["auth_url"]
    assert started["state"]

    class FakeResp:
        is_success = True
        status_code = 200
        text = "ok"

        def json(self):
            return {"access_token": "tok_access_123", "refresh_token": "tok_refresh_456", "expires_in": 3600}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            return FakeResp()

    monkeypatch.setattr(ag.httpx, "Client", FakeClient)
    monkeypatch.setattr(ag, "_fetch_user_email", lambda tok: "trader@example.com")
    monkeypatch.setattr(ag, "_discover_project_id", lambda tok: "proj-antigravity-1")

    cb_url = f"http://localhost:51121/oauth-callback?state={started['state']}&code=auth_code_xyz"
    status = ag.complete_antigravity_login(cb_url, expected_state=started["state"], db_path=db_file)
    assert status["connected"] is True
    assert status["email"] == "trader@example.com"
    assert status["project_id"] == "proj-antigravity-1"

    creds = ag.get_valid_antigravity_credentials(db_path=db_file)
    assert creds["access"] == "tok_access_123"

    ag.disconnect_antigravity(db_path=db_file)
    assert ag.get_antigravity_status(db_path=db_file)["connected"] is False


def test_bot_autopilot_llm_refresh_and_per_coin_avoid(tmp_path: Path, monkeypatch) -> None:
    import json
    from app.config import settings
    from app.services import bot_runner, llm_analyst

    db_file = tmp_path / "autopilot.db"
    monkeypatch.setattr(settings, "database_path", str(db_file))
    init_db(db_file)
    set_state("trading_pairs", "BTC/USDT,ETH/USDT")
    set_state("initial_capital_usdt", "100.0")

    llm_analyst.save_llm_settings(
        {
            "enabled": True,
            "veto_enabled": True,
            "auto_refresh_hours": 4.0,
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-test-autopilot",
        }
    )

    # Global ALLOW, but BTC/USDT is marked AVOID while ETH/USDT is BUY_PULLBACK
    fake_ai = json.dumps(
        {
            "market_bias": "BULLISH",
            "event_risk": "LOW",
            "veto_new_entries": False,
            "confidence_pct": 80,
            "recommended_posture": "SELECTIVE",
            "executive_summary": "Pasar kondusif, hindari BTC sementara, fokus ETH.",
            "news_catalysts": [],
            "pair_recommendations": [
                {"symbol": "BTC/USDT", "action": "AVOID", "reason": "Unlock & tekanan jual jangka pendek"},
                {"symbol": "ETH/USDT", "action": "BUY_PULLBACK", "reason": "Momentum ekosistem kuat"},
            ],
            "strategy_adjustments": [],
        }
    )
    monkeypatch.setattr(llm_analyst, "_call_llm_completion", lambda cfg, sp, up: fake_ai)
    monkeypatch.setattr(llm_analyst, "fetch_latest_crypto_news", lambda max_items=12: [])
    monkeypatch.setattr(
        bot_runner,
        "get_latest_regime",
        lambda: {"zone": "RISK_ON", "score": 82.0, "created_at": utc_now_iso()},
    )
    monkeypatch.setattr(
        bot_runner.BinancePublicClient,
        "fetch_tickers",
        lambda self, syms: {s: {"symbol": s, "last": 100.0, "percentage": 1.0, "quoteVolume": 1e6} for s in syms},
    )

    n = 260
    t = np.arange(n, dtype=float)
    base = 100.0 + 0.3 * t
    dummy_df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base - 0.2,
            "high": base + 0.8,
            "low": base - 0.8,
            "close": base,
            "volume": np.full(n, 1000.0),
        }
    )
    monkeypatch.setattr(bot_runner.BinancePublicClient, "fetch_ohlcv_df", lambda self, sym, timeframe="15m", limit=250: dummy_df)
    monkeypatch.setattr(
        bot_runner,
        "evaluate_spot_entry",
        lambda sym, df: {
            "signal": "BUY",
            "entry_price": 100.0,
            "stop_loss": 97.0,
            "take_profit": 107.5,
            "reason": "Synthetic BUY",
        },
    )
    monkeypatch.setattr(bot_runner, "send_telegram_message", lambda msg: {"sent": False})

    res = bot_runner.run_bot_tick(force_regime_refresh=False)

    # Verify auto-refresh ran and BTC/USDT was skipped by AI AVOID while ETH/USDT opened
    assert any("Auto-refreshed AI News" in a for a in res["actions"])
    assert any("Skipped BTC/USDT (AI AVOID)" in a for a in res["actions"])
    assert any("Opened BUY ETH/USDT" in a for a in res["actions"])

    with get_conn(db_file) as conn:
        open_syms = [r["symbol"] for r in conn.execute("SELECT symbol FROM positions WHERE status = 'OPEN'").fetchall()]
    assert open_syms == ["ETH/USDT"]
    # Second check: should no longer be stale immediately after refresh
    assert llm_analyst.is_llm_analysis_stale() is False


def test_dashboard_basic_auth_middleware(tmp_path: Path, monkeypatch) -> None:
    import base64
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.main import app

    db_file = tmp_path / "auth.db"
    monkeypatch.setattr(settings, "database_path", str(db_file))
    init_db(db_file)

    client = TestClient(app)

    # Disabled by default when env vars are empty
    monkeypatch.setattr(settings, "dashboard_user", "")
    monkeypatch.setattr(settings, "dashboard_password", "")
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/settings").status_code == 200

    # Enabled when both user and password are set
    monkeypatch.setattr(settings, "dashboard_user", "admin")
    monkeypatch.setattr(settings, "dashboard_password", "super-secret-pass")

    # Health check remains accessible for Docker/CI probes
    assert client.get("/api/health").status_code == 200

    # Protected routes reject unauthenticated or wrong credentials
    res_no_auth = client.get("/api/settings")
    assert res_no_auth.status_code == 401
    assert "Basic" in res_no_auth.headers.get("www-authenticate", "")

    bad_token = base64.b64encode(b"admin:wrong").decode("ascii")
    assert client.get("/api/settings", headers={"Authorization": f"Basic {bad_token}"}).status_code == 401

    good_token = base64.b64encode(b"admin:super-secret-pass").decode("ascii")
    assert client.get("/api/settings", headers={"Authorization": f"Basic {good_token}"}).status_code == 200


def test_funding_rate_falls_back_to_okx_when_binance_blocked(monkeypatch) -> None:
    from app.services import market_data

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None):
            if "fapi.binance.com" in url:
                raise RuntimeError("HTTP 451 geo-blocked")
            raise AssertionError(f"Unexpected URL {url}")

    monkeypatch.setattr(market_data.httpx, "Client", FakeClient)
    monkeypatch.setattr(
        market_data,
        "fetch_okx_funding_rates",
        lambda syms: {"BTCUSDT": 0.0001, "ETHUSDT": 0.00008},
    )

    rates = market_data.fetch_binance_funding_rates(["BTCUSDT", "ETHUSDT"])
    assert rates == {"BTCUSDT": 0.0001, "ETHUSDT": 0.00008}


def test_strategy_v3_short_signal_grading_and_htf_filter() -> None:
    # Construct synthetic bear market (>210 bars) with pullback & bearish continuation (RSI ~42-50)
    n = 260
    t = np.arange(n, dtype=float)
    base = 260.0 - 0.35 * t + 2.0 * np.sin(t * 0.4)
    anchor = base[-10]
    base[-10:] = [
        anchor - 1.0,
        anchor - 1.6,
        anchor - 0.9,
        anchor - 0.1,
        anchor + 0.8,
        anchor + 1.3,
        anchor + 0.9,
        anchor + 0.5,
        anchor - 0.1,
        anchor - 0.8,
    ]
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base + 0.3,
            "high": base + 0.9,
            "low": base - 0.9,
            "close": base,
            "volume": np.full(n, 1200.0),
        }
    )

    # Bearish HTF aligns -> SELL emitted with grade & risk_multiplier
    htf_bear = pd.DataFrame({"close": np.linspace(300.0, 200.0, 70)})
    sig = evaluate_spot_entry("BTC/USDT", df, allow_short=True, htf_df=htf_bear)
    assert sig["signal"] == "SELL", f"Unexpected non-SELL: {sig}"
    assert sig["take_profit"] < sig["entry_price"] < sig["stop_loss"]
    assert sig["grade"] in {"A+", "A", "B"}
    assert sig["risk_multiplier"] in {1.35, 1.0, 0.75}
    assert sig["htf_bias"] == "BEARISH"

    # Bullish HTF blocks SHORT
    htf_bull = pd.DataFrame({"close": np.linspace(100.0, 220.0, 70)})
    blocked = evaluate_spot_entry("BTC/USDT", df, allow_short=True, htf_df=htf_bull)
    assert blocked["signal"] == "HOLD"
    assert "HTF" in blocked["reason"]


def test_position_sizer_short_leverage_and_correlation_guard() -> None:
    from app.services.risk_manager import get_open_correlation_factor

    # Short allowed in RISK_OFF with isolated leverage & dynamic confidence multiplier
    res = calculate_position_size(
        equity_usdt=100.0,
        free_cash_usdt=100.0,
        entry_price=100.0,
        stop_loss=102.0,
        risk_pct=1.0,
        regime_zone="RISK_OFF",
        side="SELL",
        leverage=3.0,
        confidence_multiplier=1.35,
    )
    assert res["allowed"] is True
    assert res["side"] == "SELL"
    assert res["leverage"] == 3.0
    assert res["liquidation_price"] is not None and res["liquidation_price"] > 100.0
    assert res["margin_usdt"] < res["notional_usdt"]

    # Short blocked in RISK_ON
    blocked = calculate_position_size(
        equity_usdt=100.0,
        free_cash_usdt=100.0,
        entry_price=100.0,
        stop_loss=102.0,
        regime_zone="RISK_ON",
        side="SELL",
        leverage=2.0,
    )
    assert blocked["allowed"] is False

    # Correlation guard scales down stacked same-direction positions
    assert get_open_correlation_factor([], "SELL") == 1.0
    assert get_open_correlation_factor([{"symbol": "BTC/USDT", "side": "SELL"}], "SELL") == 0.65
    assert get_open_correlation_factor([{"symbol": "BTC/USDT", "side": "BUY"}], "SELL") == 1.0


def test_backtester_two_way_short_and_leverage() -> None:
    from app.services.backtester import run_backtest_on_df

    n = 340
    t = np.arange(n, dtype=float)
    # Clean downtrend with oscillations so SHORT entries & exits trigger after EMA200 warmup
    base = 400.0 - 0.35 * t + 3.8 * np.sin(t * 0.32)
    df = pd.DataFrame(
        {
            "timestamp": pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC"),
            "open": base + 0.3,
            "high": base + 1.6,
            "low": base - 1.6,
            "close": base,
            "volume": np.full(n, 500.0),
        }
    )

    res = run_backtest_on_df(
        "BTC/USDT",
        df,
        timeframe="1h",
        initial_capital_usdt=100.0,
        risk_pct=1.5,
        fee_pct=0.05,
        allow_short=True,
        leverage=2.0,
        dynamic_risk=True,
    )
    assert res["allow_short"] is True
    assert res["leverage"] == 2.0
    assert res["short_trades"] >= 1
    assert any(tr["side"] == "SELL" for tr in res["trades"])


def test_bot_runner_short_position_lifecycle(tmp_path: Path, monkeypatch) -> None:
    from app.config import settings
    from app.services import bot_runner

    db_file = tmp_path / "short_life.db"
    monkeypatch.setattr(settings, "database_path", str(db_file))
    init_db(db_file)
    set_state("initial_capital_usdt", "100.0")
    monkeypatch.setattr(bot_runner, "send_telegram_message", lambda msg: {"sent": False})

    # Insert an OPEN SHORT position: entry=100, SL=102, TP=95, qty=1.0, risk=2.0
    with get_conn(db_file) as conn:
        cur = conn.execute(
            """
            INSERT INTO positions (
                symbol, side, status, quantity, entry_price, stop_loss, take_profit,
                risk_usdt, entry_reason, regime_zone, regime_score, opened_at, leverage
            ) VALUES ('BTC/USDT', 'SELL', 'OPEN', 1.0, 100.0, 102.0, 95.0, 2.0, 'test short', 'RISK_OFF', 20.0, ?, 2.0)
            """,
            (utc_now_iso(),),
        )
        conn.commit()
        pos_id = int(cur.lastrowid)

    # Close at TP (95.0) -> +5.0 USDT (+2.5R)
    closed = bot_runner.close_position_by_id(pos_id, 95.0, "TAKE_PROFIT")
    assert closed["side"] == "SELL"
    assert closed["pnl_usdt"] == 5.0
    assert closed["r_multiple"] == 2.5
