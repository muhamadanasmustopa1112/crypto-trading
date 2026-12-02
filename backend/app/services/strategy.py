from __future__ import annotations

from typing import Any, Dict

import numpy as np
import pandas as pd

MIN_BARS_REQUIRED = 210


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ema20"] = out["close"].ewm(span=20, adjust=False).mean()
    out["ema50"] = out["close"].ewm(span=50, adjust=False).mean()
    out["ema200"] = out["close"].ewm(span=200, adjust=False).mean()

    delta = out["close"].diff()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    rs = gain / loss.replace(0.0, np.nan)
    out["rsi14"] = 100.0 - (100.0 / (1.0 + rs))

    high_low = out["high"] - out["low"]
    high_close = (out["high"] - out["close"].shift(1)).abs()
    low_close = (out["low"] - out["close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    out["atr14"] = tr.rolling(14).mean()
    out["vol_sma20"] = out["volume"].rolling(20).mean()
    return out


def check_entry_at_index(ind: pd.DataFrame, i: int, symbol: str) -> Dict[str, Any]:
    """
    Strategy v2 — Macro-Filtered Trend Pullback (shared by live bot & backtester):
    1. Macro Trend Filter: Close > EMA200, EMA50 > EMA200, EMA200 slope non-declining (10-bar).
    2. Structure Filter: EMA20 > EMA50 and Close > EMA20.
    3. Momentum & Volume: RSI14 in [45, 65], bullish bar or upward turn, volume >= 0.85 * VolSMA20.
    4. Risk/Reward: SL = max(10-bar swing low, Close - 1.5*ATR14) clamped to 1%-5%, TP = 2.5R.
    """
    if i < MIN_BARS_REQUIRED - 1 or i >= len(ind):
        return {"signal": "HOLD", "reason": f"Insufficient candles (<{MIN_BARS_REQUIRED})"}

    row = ind.iloc[i]
    prev = ind.iloc[i - 1]
    ema200_prev10 = float(ind.iloc[i - 10]["ema200"])

    open_p = float(row["open"])
    close = float(row["close"])
    ema20 = float(row["ema20"])
    ema50 = float(row["ema50"])
    ema200 = float(row["ema200"])
    rsi = float(row["rsi14"]) if not np.isnan(row["rsi14"]) else 50.0
    prev_rsi = float(prev["rsi14"]) if not np.isnan(prev["rsi14"]) else 50.0
    atr = float(row["atr14"]) if not np.isnan(row["atr14"]) else close * 0.015
    vol = float(row["volume"])
    vol_sma = float(row["vol_sma20"]) if not np.isnan(row["vol_sma20"]) else 0.0

    metrics = {
        "close": round(close, 4),
        "ema20": round(ema20, 4),
        "ema50": round(ema50, 4),
        "ema200": round(ema200, 4),
        "rsi14": round(rsi, 1),
        "atr14": round(atr, 4),
    }

    if close <= ema200 or ema50 <= ema200:
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: Macro downtrend — Close/EMA50 di bawah EMA200 ({ema200:.2f}), entry ditahan",
            "metrics": metrics,
        }

    if ema200 < ema200_prev10 * 0.999:
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: Slope EMA200 masih menurun ({ema200:.2f} vs {ema200_prev10:.2f})",
            "metrics": metrics,
        }

    if ema20 <= ema50 or close <= ema20:
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: Menunggu struktur naik (Close {close:.2f}, EMA20 {ema20:.2f}, EMA50 {ema50:.2f})",
            "metrics": metrics,
        }

    if not (45.0 <= rsi <= 65.0):
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: RSI14 {rsi:.1f} di luar zona pullback sehat (45–65)",
            "metrics": metrics,
        }

    bullish_confirm = (close >= open_p) or (close > float(prev["close"]) and rsi > prev_rsi)
    if not bullish_confirm:
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: Menunggu konfirmasi candle bullish / momentum naik",
            "metrics": metrics,
        }

    if vol_sma > 0 and vol < 0.85 * vol_sma:
        return {
            "signal": "HOLD",
            "reason": f"{symbol}: Volume rendah ({vol:.0f} < 85% rata-rata {vol_sma:.0f})",
            "metrics": metrics,
        }

    swing_low = float(ind.iloc[max(0, i - 9) : i + 1]["low"].min())
    atr_stop = close - 1.5 * atr
    stop_loss = max(swing_low, atr_stop)
    # Clamp stop distance to 1.0% - 5.0% to avoid fee/noise choke or oversized stops
    stop_loss = min(stop_loss, close * 0.99)
    stop_loss = max(stop_loss, close * 0.95)

    risk_per_unit = close - stop_loss
    take_profit = close + 2.5 * risk_per_unit

    return {
        "signal": "BUY",
        "entry_price": round(close, 4),
        "stop_loss": round(stop_loss, 4),
        "take_profit": round(take_profit, 4),
        "reason": (
            f"Macro Uptrend (>EMA200 {ema200:.2f}), EMA20({ema20:.2f})>EMA50({ema50:.2f}), "
            f"RSI14={rsi:.1f}, Vol OK, 2.5R + BE/Trail"
        ),
        "metrics": metrics,
    }


def evaluate_spot_entry(symbol: str, df: pd.DataFrame) -> Dict[str, Any]:
    if len(df) < MIN_BARS_REQUIRED:
        return {"signal": "HOLD", "reason": f"Insufficient candles (<{MIN_BARS_REQUIRED})"}
    ind = compute_indicators(df).reset_index(drop=True)
    return check_entry_at_index(ind, len(ind) - 1, symbol)
