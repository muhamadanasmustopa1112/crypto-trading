from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import httpx
import numpy as np
import pandas as pd

from app.database import get_conn, utc_now_iso
from app.services.market_data import BinancePublicClient, fetch_binance_funding_rates

REGIME_UNIVERSE = [
    "BTC/USDT",
    "ETH/USDT",
    "BNB/USDT",
    "SOL/USDT",
    "XRP/USDT",
    "ADA/USDT",
    "DOGE/USDT",
    "AVAX/USDT",
    "LINK/USDT",
    "DOT/USDT",
]

BASE_WEIGHTS = {
    "btc_trend": 0.25,
    "alt_breadth": 0.20,
    "btc_dominance": 0.15,
    "funding_regime": 0.15,
    "drawdown_volatility": 0.15,
    "momentum_thrust": 0.10,
}


def _clamp(val: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(val)))


def _score_btc_trend(btc_df: pd.DataFrame) -> Dict[str, Any]:
    closes = btc_df["close"]
    if len(closes) < 210:
        return {"score": 50.0, "data_available": False, "signal": "Insufficient BTC 1D history (<210 bars)"}

    last = float(closes.iloc[-1])
    sma50 = float(closes.rolling(50).mean().iloc[-1])
    sma200 = float(closes.rolling(200).mean().iloc[-1])
    sma200_prev = float(closes.rolling(200).mean().iloc[-21])
    slope_200 = (sma200 - sma200_prev) / sma200_prev if sma200_prev > 0 else 0.0

    score = 0.0
    if last > sma200:
        score += 40.0
    if last > sma50:
        score += 25.0
    if sma50 > sma200:
        score += 20.0
    if slope_200 > 0.005:
        score += 15.0
    elif slope_200 > 0:
        score += 7.5

    signal = (
        f"BTC ${last:,.0f} vs 50D ${sma50:,.0f} / 200D ${sma200:,.0f} "
        f"(200D slope {slope_200 * 100:+.2f}%)"
    )
    return {"score": round(_clamp(score), 1), "data_available": True, "signal": signal}


def _score_alt_breadth(alt_dfs: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    above_200 = 0
    above_50 = 0
    valid = 0
    for df in alt_dfs.values():
        if len(df) < 200:
            continue
        valid += 1
        last = float(df["close"].iloc[-1])
        sma50 = float(df["close"].rolling(50).mean().iloc[-1])
        sma200 = float(df["close"].rolling(200).mean().iloc[-1])
        if last > sma200:
            above_200 += 1
        if last > sma50:
            above_50 += 1

    if valid == 0:
        return {"score": 50.0, "data_available": False, "signal": "No altcoin 200D data available"}

    pct_200 = (above_200 / valid) * 100.0
    pct_50 = (above_50 / valid) * 100.0
    score = 0.6 * pct_200 + 0.4 * pct_50
    signal = f"{above_200}/{valid} alts > 200DMA ({pct_200:.0f}%), {above_50}/{valid} > 50DMA ({pct_50:.0f}%)"
    return {"score": round(_clamp(score), 1), "data_available": True, "signal": signal}


def _score_btc_dominance(btc_df: pd.DataFrame) -> Dict[str, Any]:
    try:
        with httpx.Client(timeout=6.0) as client:
            resp = client.get("https://api.coingecko.com/api/v3/global")
            resp.raise_for_status()
            dom = float(resp.json()["data"]["market_cap_percentage"]["btc"])
    except Exception:
        return {
            "score": 50.0,
            "data_available": False,
            "signal": "CoinGecko BTC dominance unavailable; weight redistributed",
        }

    # Heuristic: healthy dominance 48-60% with BTC uptrend
    btc_above_50 = float(btc_df["close"].iloc[-1]) > float(btc_df["close"].rolling(50).mean().iloc[-1])
    if 45.0 <= dom <= 60.0:
        score = 72.0 if btc_above_50 else 45.0
    elif dom > 60.0:
        score = 58.0 if btc_above_50 else 30.0
    else:
        score = 80.0 if btc_above_50 else 40.0

    signal = f"BTC.D at {dom:.1f}% ({'constructive' if btc_above_50 else 'defensive'} with BTC trend)"
    return {"score": round(_clamp(score), 1), "data_available": True, "signal": signal}


def _score_funding(rates: Dict[str, float]) -> Dict[str, Any]:
    if not rates:
        return {
            "score": 50.0,
            "data_available": False,
            "signal": "Binance funding endpoint unavailable; weight redistributed",
        }
    avg_rate_pct = (sum(rates.values()) / len(rates)) * 100.0
    # Healthy positive/neutral funding: 0.00% to +0.02% per 8h -> 75-85
    # Overheated > +0.05% -> contrarian caution (30-45)
    # Deeply negative < -0.02% -> washout/fear (35-55)
    if 0.0 <= avg_rate_pct <= 0.02:
        score = 82.0
    elif 0.02 < avg_rate_pct <= 0.05:
        score = 62.0
    elif avg_rate_pct > 0.05:
        score = 32.0
    elif -0.02 <= avg_rate_pct < 0.0:
        score = 65.0
    else:
        score = 40.0

    signal = f"Avg 8h perp funding {avg_rate_pct:+.4f}% across {len(rates)} majors"
    return {"score": round(_clamp(score), 1), "data_available": True, "signal": signal}


def _score_drawdown_volatility(btc_df: pd.DataFrame) -> Dict[str, Any]:
    closes = btc_df["close"].tail(365)
    if len(closes) < 60:
        return {"score": 50.0, "data_available": False, "signal": "Insufficient BTC history for drawdown/vol"}

    high_1y = float(closes.max())
    last = float(closes.iloc[-1])
    dd_pct = ((last - high_1y) / high_1y) * 100.0  # negative or 0

    returns = closes.pct_change().dropna()
    vol_30d = float(returns.tail(30).std() * np.sqrt(365) * 100.0)

    # Closer to 1y high -> higher score; moderate vol -> healthier
    dd_score = _clamp(100.0 + dd_pct * 1.8, 10.0, 100.0)
    vol_score = _clamp(100.0 - max(0.0, vol_30d - 45.0) * 1.2, 20.0, 95.0)
    score = 0.65 * dd_score + 0.35 * vol_score
    signal = f"BTC drawdown {dd_pct:.1f}% from 1Y high; 30D annualized vol {vol_30d:.1f}%"
    return {"score": round(_clamp(score), 1), "data_available": True, "signal": signal}


def _score_momentum_thrust(all_dfs: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    pos_30d = 0
    valid = 0
    for df in all_dfs.values():
        if len(df) < 31:
            continue
        valid += 1
        ret_30d = (float(df["close"].iloc[-1]) / float(df["close"].iloc[-31])) - 1.0
        if ret_30d > 0:
            pos_30d += 1

    if valid == 0:
        return {"score": 50.0, "data_available": False, "signal": "No 30D momentum data"}

    pct = (pos_30d / valid) * 100.0
    signal = f"{pos_30d}/{valid} tracked assets positive over 30D ({pct:.0f}%)"
    return {"score": round(_clamp(pct), 1), "data_available": True, "signal": signal}


def compute_and_save_crypto_regime(client: Optional[BinancePublicClient] = None) -> Dict[str, Any]:
    market = client or BinancePublicClient()
    all_dfs: Dict[str, pd.DataFrame] = {}
    for sym in REGIME_UNIVERSE:
        try:
            all_dfs[sym] = market.fetch_ohlcv_df(sym, timeframe="1d", limit=365)
        except Exception:
            continue

    if "BTC/USDT" not in all_dfs:
        raise RuntimeError("Failed to fetch BTC/USDT daily candles from Binance public API")

    btc_df = all_dfs["BTC/USDT"]
    alt_dfs = {k: v for k, v in all_dfs.items() if k != "BTC/USDT"}
    funding = fetch_binance_funding_rates(["BTCUSDT", "ETHUSDT", "SOLUSDT"])

    components = {
        "btc_trend": _score_btc_trend(btc_df),
        "alt_breadth": _score_alt_breadth(alt_dfs),
        "btc_dominance": _score_btc_dominance(btc_df),
        "funding_regime": _score_funding(funding),
        "drawdown_volatility": _score_drawdown_volatility(btc_df),
        "momentum_thrust": _score_momentum_thrust(all_dfs),
    }

    available_weight = sum(BASE_WEIGHTS[k] for k, v in components.items() if v["data_available"])
    if available_weight <= 0:
        composite_score = 50.0
    else:
        composite_score = sum(
            v["score"] * (BASE_WEIGHTS[k] / available_weight)
            for k, v in components.items()
            if v["data_available"]
        )
    composite_score = round(_clamp(composite_score), 1)

    if composite_score >= 80.0:
        zone = "RISK_ON"
        guidance = "Broad risk-on conditions; normal position sizing allowed within risk limits."
    elif composite_score >= 40.0:
        zone = "NEUTRAL"
        guidance = "Mixed conditions; selective entries only with strict stop-loss."
    else:
        zone = "RISK_OFF"
        guidance = "Defensive regime; new long entries paused until conditions improve."

    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO regime_snapshots (score, zone, guidance, components_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (composite_score, zone, guidance, json.dumps(components), now),
        )
        conn.commit()

    return {
        "score": composite_score,
        "zone": zone,
        "guidance": guidance,
        "components": components,
        "created_at": now,
    }


def get_latest_regime() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, score, zone, guidance, components_json, created_at FROM regime_snapshots ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "score": row["score"],
            "zone": row["zone"],
            "guidance": row["guidance"],
            "components": json.loads(row["components_json"]),
            "created_at": row["created_at"],
        }
