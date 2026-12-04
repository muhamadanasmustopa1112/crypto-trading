from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

MIN_BARS_REQUIRED = 210

HTF_MAP = {
    "5m": "1h",
    "15m": "4h",
    "1h": "4h",
    "4h": "1d",
}

PANDAS_FREQ_MAP = {
    "1h": "1h",
    "4h": "4h",
    "1d": "1D",
}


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

    # ADX14 for trend strength grading
    up_move = out["high"].diff()
    down_move = -out["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    tr_s = tr.ewm(alpha=1 / 14, adjust=False).mean().replace(0.0, np.nan)
    plus_di = 100.0 * pd.Series(plus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / tr_s
    minus_di = 100.0 * pd.Series(minus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / tr_s
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)).fillna(0.0)
    out["adx14"] = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return out


def compute_htf_bias_from_df(htf_df: Optional[pd.DataFrame]) -> Optional[str]:
    """Classify higher-timeframe directional bias from OHLCV DataFrame."""
    if htf_df is None or len(htf_df) < 55:
        return None
    closes = htf_df["close"]
    ema20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(closes.ewm(span=50, adjust=False).mean().iloc[-1])
    last = float(closes.iloc[-1])
    if last > ema50 and ema20 > ema50:
        return "BULLISH"
    if last < ema50 and ema20 < ema50:
        return "BEARISH"
    return "NEUTRAL"


def derive_htf_bias_series(df: pd.DataFrame, base_timeframe: str) -> Optional[pd.Series]:
    """Resample base OHLCV to higher timeframe with 1-bar shift (zero look-ahead bias)."""
    htf_tf = HTF_MAP.get(base_timeframe)
    freq = PANDAS_FREQ_MAP.get(htf_tf or "")
    if not freq or "timestamp" not in df.columns or len(df) < 60:
        return None

    ts = pd.to_datetime(df["timestamp"], utc=True)
    tmp = df.copy()
    tmp.index = ts
    htf = tmp["close"].resample(freq).last().dropna()
    if len(htf) < 55:
        return None

    ema20 = htf.ewm(span=20, adjust=False).mean()
    ema50 = htf.ewm(span=50, adjust=False).mean()
    bias = pd.Series("NEUTRAL", index=htf.index)
    bias[(htf > ema50) & (ema20 > ema50)] = "BULLISH"
    bias[(htf < ema50) & (ema20 < ema50)] = "BEARISH"
    # Shift by 1 completed HTF candle so intra-bar future close is never leaked
    bias_shifted = bias.shift(1).fillna("NEUTRAL")
    aligned = bias_shifted.reindex(ts, method="ffill").fillna("NEUTRAL")
    return pd.Series(aligned.values, index=df.index)


def _grade_setup(
    side: str,
    rsi: float,
    adx: float,
    vol_ratio: float,
    htf_bias: Optional[str],
) -> Dict[str, Any]:
    score = 40
    expected_htf = "BULLISH" if side == "BUY" else "BEARISH"
    if htf_bias == expected_htf:
        score += 20
    elif htf_bias is None or htf_bias == "NEUTRAL":
        score += 10

    if adx >= 25.0:
        score += 15
    elif adx >= 18.0:
        score += 8

    if vol_ratio >= 1.3:
        score += 15
    elif vol_ratio >= 1.0:
        score += 8

    if side == "BUY" and 48.0 <= rsi <= 58.0:
        score += 10
    elif side == "SELL" and 42.0 <= rsi <= 52.0:
        score += 10
    else:
        score += 4

    score = min(100, max(0, score))
    if score >= 82:
        return {"grade": "A+", "confidence_score": score, "risk_multiplier": 1.35}
    if score >= 65:
        return {"grade": "A", "confidence_score": score, "risk_multiplier": 1.0}
    return {"grade": "B", "confidence_score": score, "risk_multiplier": 0.75}


def check_entry_at_index(
    ind: pd.DataFrame,
    i: int,
    symbol: str,
    allow_short: bool = False,
    htf_bias: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Strategy v3 — MTF Macro-Filtered Trend Pullback (2-Way LONG & SHORT + Setup Grading):
    LONG:
      1. Macro Trend Filter: Close > EMA200, EMA50 > EMA200, EMA200 slope non-declining (10-bar), HTF not BEARISH.
      2. Structure Filter: EMA20 > EMA50 and Close > EMA20.
      3. Momentum & Volume: RSI14 in [45, 65], bullish bar or upward turn, volume >= 0.85 * VolSMA20.
      4. Risk/Reward: SL = max(10-bar swing low, Close - 1.5*ATR14) clamped to 1%-5%, TP = 2.5R.
    SHORT (when allow_short=True):
      1. Macro Downtrend Filter: Close < EMA200, EMA50 < EMA200, EMA200 slope non-rising (10-bar), HTF not BULLISH.
      2. Structure Filter: EMA20 < EMA50 and Close < EMA20.
      3. Momentum & Volume: RSI14 in [35, 55], bearish bar or downward turn, volume >= 0.85 * VolSMA20.
      4. Risk/Reward: SL = min(10-bar swing high, Close + 1.5*ATR14) clamped to 1%-5%, TP = 2.5R.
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
    adx = float(row["adx14"]) if "adx14" in row and not np.isnan(row["adx14"]) else 20.0
    vol = float(row["volume"])
    vol_sma = float(row["vol_sma20"]) if not np.isnan(row["vol_sma20"]) else 0.0
    vol_ratio = (vol / vol_sma) if vol_sma > 0 else 1.0

    metrics = {
        "close": round(close, 4),
        "ema20": round(ema20, 4),
        "ema50": round(ema50, 4),
        "ema200": round(ema200, 4),
        "rsi14": round(rsi, 1),
        "atr14": round(atr, 4),
        "adx14": round(adx, 1),
    }

    # --- LONG BRANCH ---
    if close > ema200 and ema50 > ema200:
        if htf_bias == "BEARISH":
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: HTF bias masih BEARISH — entry LONG ditahan",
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
        stop_loss = min(stop_loss, close * 0.99)
        stop_loss = max(stop_loss, close * 0.95)

        risk_per_unit = close - stop_loss
        take_profit = close + 2.5 * risk_per_unit
        grading = _grade_setup("BUY", rsi, adx, vol_ratio, htf_bias)

        return {
            "signal": "BUY",
            "entry_price": round(close, 4),
            "stop_loss": round(stop_loss, 4),
            "take_profit": round(take_profit, 4),
            "grade": grading["grade"],
            "confidence_score": grading["confidence_score"],
            "risk_multiplier": grading["risk_multiplier"],
            "htf_bias": htf_bias or "N/A",
            "reason": (
                f"[{grading['grade']}] Macro Uptrend (>EMA200 {ema200:.2f}), EMA20({ema20:.2f})>EMA50({ema50:.2f}), "
                f"RSI14={rsi:.1f}, ADX={adx:.1f}, HTF={htf_bias or 'N/A'}, 2.5R + BE/Trail"
            ),
            "metrics": metrics,
        }

    # --- SHORT BRANCH (Futures 2-Way Mode) ---
    if allow_short and close < ema200 and ema50 < ema200:
        if htf_bias == "BULLISH":
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: HTF bias masih BULLISH — entry SHORT ditahan",
                "metrics": metrics,
            }
        if ema200 > ema200_prev10 * 1.001:
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: Slope EMA200 masih menanjak ({ema200:.2f} vs {ema200_prev10:.2f}) — SHORT ditahan",
                "metrics": metrics,
            }
        if ema20 >= ema50 or close >= ema20:
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: Menunggu struktur turun SHORT (Close {close:.2f}, EMA20 {ema20:.2f}, EMA50 {ema50:.2f})",
                "metrics": metrics,
            }
        if not (35.0 <= rsi <= 55.0):
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: RSI14 {rsi:.1f} di luar zona pullback SHORT sehat (35–55)",
                "metrics": metrics,
            }
        bearish_confirm = (close <= open_p) or (close < float(prev["close"]) and rsi < prev_rsi)
        if not bearish_confirm:
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: Menunggu konfirmasi candle bearish / momentum turun",
                "metrics": metrics,
            }
        if vol_sma > 0 and vol < 0.85 * vol_sma:
            return {
                "signal": "HOLD",
                "reason": f"{symbol}: Volume rendah ({vol:.0f} < 85% rata-rata {vol_sma:.0f})",
                "metrics": metrics,
            }

        swing_high = float(ind.iloc[max(0, i - 9) : i + 1]["high"].max())
        atr_stop = close + 1.5 * atr
        stop_loss = min(swing_high, atr_stop)
        stop_loss = max(stop_loss, close * 1.01)
        stop_loss = min(stop_loss, close * 1.05)

        risk_per_unit = stop_loss - close
        take_profit = close - 2.5 * risk_per_unit
        grading = _grade_setup("SELL", rsi, adx, vol_ratio, htf_bias)

        return {
            "signal": "SELL",
            "entry_price": round(close, 4),
            "stop_loss": round(stop_loss, 4),
            "take_profit": round(take_profit, 4),
            "grade": grading["grade"],
            "confidence_score": grading["confidence_score"],
            "risk_multiplier": grading["risk_multiplier"],
            "htf_bias": htf_bias or "N/A",
            "reason": (
                f"[{grading['grade']}] Macro Downtrend (<EMA200 {ema200:.2f}), EMA20({ema20:.2f})<EMA50({ema50:.2f}), "
                f"RSI14={rsi:.1f}, ADX={adx:.1f}, HTF={htf_bias or 'N/A'}, SHORT 2.5R + BE/Trail"
            ),
            "metrics": metrics,
        }

    return {
        "signal": "HOLD",
        "reason": f"{symbol}: Macro downtrend — Close/EMA50 di bawah EMA200 ({ema200:.2f}), entry ditahan",
        "metrics": metrics,
    }


def evaluate_spot_entry(
    symbol: str,
    df: pd.DataFrame,
    allow_short: bool = False,
    htf_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    if len(df) < MIN_BARS_REQUIRED:
        return {"signal": "HOLD", "reason": f"Insufficient candles (<{MIN_BARS_REQUIRED})"}
    ind = compute_indicators(df).reset_index(drop=True)
    htf_bias = compute_htf_bias_from_df(htf_df)
    return check_entry_at_index(ind, len(ind) - 1, symbol, allow_short=allow_short, htf_bias=htf_bias)
