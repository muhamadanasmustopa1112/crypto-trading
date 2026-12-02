from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.database import add_log, get_conn, get_state, set_state, utc_now_iso
from app.services.antigravity_oauth import (
    call_antigravity_completion,
    fetch_antigravity_models,
    get_antigravity_status,
)
from app.services.news_fetcher import fetch_latest_crypto_news

LLM_PROVIDER_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "antigravity_direct",
        "label": "Antigravity Direct OAuth (Mandiri — Siap Deploy, Tanpa 9Router)",
        "protocol": "antigravity_direct",
        "default_base_url": "https://daily-cloudcode-pa.googleapis.com",
        "default_model": "gemini-3.8-flash-medium",
        "requires_api_key": False,
        "oauth_portal_url": "",
        "hint": "Login Google OAuth langsung di dalam app ini. Cocok untuk lokal maupun deploy di server/VPS tanpa 9Router.",
    },
    {
        "id": "gemini_api",
        "label": "Google Gemini API Resmi (AI Studio)",
        "protocol": "openai_compatible",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "API resmi Google AI Studio (aistudio.google.com) dengan free tier, stabil untuk server production.",
    },
    {
        "id": "9router_antigravity",
        "label": "9Router Local Gateway (Opsional — Lokal Saja)",
        "protocol": "openai_compatible",
        "default_base_url": "http://127.0.0.1:20128/v1",
        "default_model": "ag/gemini-4-hydrogen-high",
        "requires_api_key": False,
        "oauth_portal_url": "http://127.0.0.1:20128",
        "hint": "Opsional jika menjalankan 9Router lokal di port 20128.",
    },
    {
        "id": "anthropic",
        "label": "Anthropic Claude (Native API)",
        "protocol": "anthropic",
        "default_base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-5",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Gunakan Anthropic API Key (sk-ant-...) dari console.anthropic.com.",
    },
    {
        "id": "openai",
        "label": "OpenAI / Codex",
        "protocol": "openai_compatible",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1-mini",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Mendukung GPT-4.1, o4-mini, GPT-4o, dan model Codex OpenAI.",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "protocol": "openai_compatible",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Mendukung deepseek-chat (V3) dan deepseek-reasoner (R1).",
    },
    {
        "id": "qwen",
        "label": "Qwen (Alibaba DashScope)",
        "protocol": "openai_compatible",
        "default_base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Mendukung qwen-plus, qwen-max, qwen3-235b-a22b via DashScope OpenAI-compatible endpoint.",
    },
    {
        "id": "mimo",
        "label": "Xiaomi MiMo",
        "protocol": "openai_compatible",
        "default_base_url": "https://api.xiaomimimo.com/v1",
        "default_model": "mimo-v2-flash",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Endpoint OpenAI-compatible resmi Xiaomi MiMo.",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter (Multi-Model Gateway)",
        "protocol": "openai_compatible",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "deepseek/deepseek-chat",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Satu API key untuk akses Claude, GPT, Gemini, DeepSeek, Qwen, dan MiMo.",
    },
    {
        "id": "groq",
        "label": "Groq (Ultra-Fast Inference)",
        "protocol": "openai_compatible",
        "default_base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "requires_api_key": True,
        "oauth_portal_url": "",
        "hint": "Tersedia free tier cepat untuk Llama 3.3 & Qwen.",
    },
    {
        "id": "ollama",
        "label": "Ollama Lokal (Offline)",
        "protocol": "openai_compatible",
        "default_base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "requires_api_key": False,
        "oauth_portal_url": "",
        "hint": "Jalankan model lokal gratis di mesin Linux Anda tanpa API key.",
    },
    {
        "id": "custom",
        "label": "Custom OpenAI-Compatible Endpoint",
        "protocol": "openai_compatible",
        "default_base_url": "http://127.0.0.1:8080/v1",
        "default_model": "custom-model",
        "requires_api_key": False,
        "oauth_portal_url": "",
        "hint": "Endpoint kompatibel /v1/chat/completions apa pun.",
    },
]

PRESET_BY_ID = {p["id"]: p for p in LLM_PROVIDER_PRESETS}


def get_llm_settings(include_secret: bool = False, db_path: Optional[Path] = None) -> Dict[str, Any]:
    provider = get_state("llm_provider", "antigravity_direct", db_path=db_path) or "antigravity_direct"
    preset = PRESET_BY_ID.get(provider, PRESET_BY_ID["antigravity_direct"])
    base_url = get_state("llm_base_url", preset["default_base_url"], db_path=db_path) or preset["default_base_url"]
    model = get_state("llm_model", preset["default_model"], db_path=db_path) or preset["default_model"]
    api_key = get_state("llm_api_key", "", db_path=db_path)
    enabled = get_state("llm_enabled", "true", db_path=db_path) == "true"
    veto_enabled = get_state("llm_veto_enabled", "true", db_path=db_path) == "true"
    auto_refresh_hours = float(get_state("llm_auto_refresh_hours", "4", db_path=db_path) or "4")

    data: Dict[str, Any] = {
        "enabled": enabled,
        "veto_enabled": veto_enabled,
        "auto_refresh_hours": auto_refresh_hours,
        "provider": provider,
        "protocol": preset["protocol"],
        "base_url": base_url,
        "model": model,
        "has_api_key": bool(api_key.strip()),
        "api_key_masked": (f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) >= 12 else ("***" if api_key else "")),
        "antigravity_status": get_antigravity_status(db_path=db_path),
        "presets": LLM_PROVIDER_PRESETS,
    }
    if include_secret:
        data["api_key"] = api_key
    return data


def save_llm_settings(payload: Dict[str, Any], db_path: Optional[Path] = None) -> Dict[str, Any]:
    provider = str(payload.get("provider") or "9router_antigravity").strip()
    if provider not in PRESET_BY_ID:
        raise ValueError(f"Unsupported LLM provider: {provider}")
    preset = PRESET_BY_ID[provider]

    base_url = str(payload.get("base_url") or preset["default_base_url"]).strip().rstrip("/")
    model = str(payload.get("model") or preset["default_model"]).strip()
    if not base_url or not model:
        raise ValueError("Base URL dan Model wajib diisi.")

    enabled = bool(payload.get("enabled", True))
    veto_enabled = bool(payload.get("veto_enabled", True))
    auto_refresh_hours = max(1.0, min(24.0, float(payload.get("auto_refresh_hours", 4.0))))

    set_state("llm_provider", provider, db_path=db_path)
    set_state("llm_base_url", base_url, db_path=db_path)
    set_state("llm_model", model, db_path=db_path)
    set_state("llm_enabled", "true" if enabled else "false", db_path=db_path)
    set_state("llm_veto_enabled", "true" if veto_enabled else "false", db_path=db_path)
    set_state("llm_auto_refresh_hours", str(auto_refresh_hours), db_path=db_path)

    # Preserve existing key if user leaves api_key empty unless clear_api_key is True
    if payload.get("clear_api_key"):
        set_state("llm_api_key", "", db_path=db_path)
    elif payload.get("api_key") is not None and str(payload.get("api_key")).strip():
        set_state("llm_api_key", str(payload["api_key"]).strip(), db_path=db_path)

    add_log(
        "INFO",
        "llm_settings",
        f"Updated LLM settings: provider={provider}, model={model}, veto={'ON' if veto_enabled else 'OFF'}",
        db_path=db_path,
    )
    return get_llm_settings(include_secret=False, db_path=db_path)


def fetch_available_models(provider: str, base_url: str, api_key: str = "") -> List[str]:
    preset = PRESET_BY_ID.get(provider, PRESET_BY_ID["custom"])
    if preset["protocol"] == "antigravity_direct":
        return fetch_antigravity_models()
    if preset["protocol"] == "anthropic":
        return [
            "claude-sonnet-4-5",
            "claude-3-7-sonnet-latest",
            "claude-3-5-sonnet-latest",
            "claude-3-5-haiku-latest",
        ]

    url = f"{base_url.rstrip('/')}/models"
    headers: Dict[str, str] = {}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    with httpx.Client(timeout=10.0) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        body = resp.json()

    raw_list = body.get("data") if isinstance(body, dict) else body
    models: List[str] = []
    if isinstance(raw_list, list):
        for item in raw_list:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
            elif isinstance(item, str):
                models.append(item)
    return sorted(set(models))[:120]


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON is not an object")
    return parsed


def _call_llm_completion(cfg: Dict[str, Any], system_prompt: str, user_prompt: str) -> str:
    protocol = cfg["protocol"]
    if protocol == "antigravity_direct":
        return call_antigravity_completion(cfg["model"], system_prompt, user_prompt)

    base_url = cfg["base_url"].rstrip("/")
    model = cfg["model"]
    api_key = cfg.get("api_key", "").strip()

    if protocol == "anthropic":
        if not api_key:
            raise ValueError("Anthropic API Key belum diisi di Settings -> AI / LLM Provider.")
        url = f"{base_url}/v1/messages" if not base_url.endswith("/v1/messages") else base_url
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body = {
            "model": model,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        blocks = data.get("content") or []
        return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")

    # OpenAI-compatible protocol (9Router/Antigravity, OpenAI/Codex, DeepSeek, Qwen, MiMo, OpenRouter, Groq, Ollama)
    url = f"{base_url}/chat/completions" if not base_url.endswith("/chat/completions") else base_url
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    elif cfg["provider"] == "9router_antigravity":
        headers["Authorization"] = "Bearer local-9router"

    body = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 4096,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    with httpx.Client(timeout=75.0) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    choices = data.get("choices") or []
    if not choices:
        raise ValueError("LLM returned empty choices")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        return "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


SYSTEM_PROMPT = """Anda adalah Senior Institutional Crypto Quant & Risk Manager yang disiplin.
Prinsip Anda:
1. Prioritas #1 adalah perlindungan modal (capital preservation) dan expectancy positif, bukan janji win rate palsu.
2. Gabungkan katalis BERITA PASAR TERBARU dengan data CRYPTO REGIME dan TEKNIKAL (EMA20/50/200, RSI14) untuk menilai apakah entry Spot Long aman hari ini.
3. Aktifkan `veto_new_entries: true` jika ada berita makro/crypto negatif serius (hack besar, regulasi keras, FOMC hawkish, eskalasi geopolitik, likuidasi massal) ATAU jika pasar jelas dalam tren turun berisiko tinggi.
4. Jawab HANYA dalam format JSON valid (tanpa teks tambahan di luar JSON) dengan schema tepat berikut:
{
  "market_bias": "BULLISH" | "NEUTRAL" | "BEARISH",
  "event_risk": "LOW" | "MEDIUM" | "HIGH",
  "veto_new_entries": true | false,
  "confidence_pct": 0-100,
  "recommended_posture": "AGGRESSIVE" | "SELECTIVE" | "DEFENSIVE_CASH",
  "executive_summary": "Ringkasan tajam 2-4 kalimat dalam Bahasa Indonesia mengenai kondisi berita + teknikal hari ini dan keputusan terbaik.",
  "news_catalysts": [
    {"headline": "judul singkat", "impact": "BULLISH" | "BEARISH" | "NEUTRAL", "takeaway": "dampak singkat ke harga crypto"}
  ],
  "pair_recommendations": [
    {"symbol": "BTC/USDT", "action": "BUY_PULLBACK" | "WAIT" | "AVOID", "reason": "alasan singkat berbasis teknikal + berita"}
  ],
  "strategy_adjustments": [
    "saran konkret 1 untuk parameter/disiplin bot hari ini",
    "saran konkret 2"
  ]
}"""


def run_llm_market_analysis(
    regime: Optional[Dict[str, Any]],
    scanner_items: List[Dict[str, Any]],
    circuit_breaker: Dict[str, Any],
    open_positions: List[Dict[str, Any]],
    news_items: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    cfg = get_llm_settings(include_secret=True, db_path=db_path)
    if not cfg["enabled"]:
        raise ValueError("LLM Analyst sedang dinonaktifkan di Settings -> AI / LLM Provider.")

    headlines = news_items if news_items is not None else fetch_latest_crypto_news(max_items=12)

    context_blob = {
        "timestamp_utc": utc_now_iso(),
        "crypto_regime": regime or {"zone": "UNKNOWN", "score": None},
        "circuit_breaker": {
            "recommendation": circuit_breaker.get("recommendation"),
            "metrics": circuit_breaker.get("metrics"),
        },
        "open_positions_count": len(open_positions),
        "open_positions": [
            {
                "symbol": p["symbol"],
                "entry_price": p["entry_price"],
                "stop_loss": p["stop_loss"],
                "take_profit": p["take_profit"],
            }
            for p in open_positions
        ],
        "watchlist_technicals": scanner_items,
        "latest_crypto_news": [
            {
                "source": n["source"],
                "title": n["title"],
                "published": n["published"],
                "summary": n["summary"],
            }
            for n in headlines
        ],
    }

    user_prompt = (
        "Analisis data pasar crypto live dan berita terbaru berikut ini, lalu hasilkan keputusan JSON sesuai schema:\n\n"
        + json.dumps(context_blob, ensure_ascii=False, indent=2)
    )

    raw_output = _call_llm_completion(cfg, SYSTEM_PROMPT, user_prompt)
    parsed = _extract_json_object(raw_output)

    market_bias = str(parsed.get("market_bias", "NEUTRAL")).upper()
    if market_bias not in {"BULLISH", "NEUTRAL", "BEARISH"}:
        market_bias = "NEUTRAL"

    event_risk = str(parsed.get("event_risk", "MEDIUM")).upper()
    if event_risk not in {"LOW", "MEDIUM", "HIGH"}:
        event_risk = "MEDIUM"

    veto_new_entries = bool(parsed.get("veto_new_entries", event_risk == "HIGH"))
    confidence_pct = max(0, min(100, int(round(float(parsed.get("confidence_pct", 60))))))
    recommended_posture = str(parsed.get("recommended_posture", "SELECTIVE")).upper()
    if recommended_posture not in {"AGGRESSIVE", "SELECTIVE", "DEFENSIVE_CASH"}:
        recommended_posture = "DEFENSIVE_CASH" if veto_new_entries else "SELECTIVE"

    executive_summary = str(parsed.get("executive_summary") or "Analisa selesai.").strip()
    news_catalysts = parsed.get("news_catalysts") if isinstance(parsed.get("news_catalysts"), list) else []
    pair_recommendations = parsed.get("pair_recommendations") if isinstance(parsed.get("pair_recommendations"), list) else []
    strategy_adjustments = parsed.get("strategy_adjustments") if isinstance(parsed.get("strategy_adjustments"), list) else []

    payload = {
        "news_catalysts": news_catalysts[:8],
        "pair_recommendations": pair_recommendations[:12],
        "strategy_adjustments": [str(x) for x in strategy_adjustments[:6]],
        "headlines": headlines,
    }

    now = utc_now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO llm_analyses (
                provider, model, market_bias, event_risk, veto_new_entries,
                confidence_pct, recommended_posture, executive_summary, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cfg["provider"],
                cfg["model"],
                market_bias,
                event_risk,
                1 if veto_new_entries else 0,
                confidence_pct,
                recommended_posture,
                executive_summary,
                json.dumps(payload, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()
        row_id = cur.lastrowid

    add_log(
        "WARN" if veto_new_entries else "INFO",
        "llm_analyst",
        f"[{cfg['provider']}/{cfg['model']}] Bias={market_bias}, EventRisk={event_risk}, Veto={'YES' if veto_new_entries else 'NO'} ({confidence_pct}%)",
        db_path=db_path,
    )

    return {
        "id": row_id,
        "provider": cfg["provider"],
        "model": cfg["model"],
        "market_bias": market_bias,
        "event_risk": event_risk,
        "veto_new_entries": veto_new_entries,
        "confidence_pct": confidence_pct,
        "recommended_posture": recommended_posture,
        "executive_summary": executive_summary,
        **payload,
        "created_at": now,
    }


def get_latest_llm_analysis(db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, provider, model, market_bias, event_risk, veto_new_entries,
                   confidence_pct, recommended_posture, executive_summary, payload_json, created_at
            FROM llm_analyses
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        if not row:
            return None
        extra = json.loads(row["payload_json"]) if row["payload_json"] else {}
        return {
            "id": row["id"],
            "provider": row["provider"],
            "model": row["model"],
            "market_bias": row["market_bias"],
            "event_risk": row["event_risk"],
            "veto_new_entries": bool(row["veto_new_entries"]),
            "confidence_pct": row["confidence_pct"],
            "recommended_posture": row["recommended_posture"],
            "executive_summary": row["executive_summary"],
            "news_catalysts": extra.get("news_catalysts", []),
            "pair_recommendations": extra.get("pair_recommendations", []),
            "strategy_adjustments": extra.get("strategy_adjustments", []),
            "headlines": extra.get("headlines", []),
            "created_at": row["created_at"],
        }


def is_llm_veto_active(max_age_hours: float = 8.0, db_path: Optional[Path] = None) -> Dict[str, Any]:
    cfg = get_llm_settings(include_secret=False, db_path=db_path)
    if not cfg["enabled"] or not cfg["veto_enabled"]:
        return {"active": False, "reason": "LLM Veto Gate disabled"}

    latest = get_latest_llm_analysis(db_path=db_path)
    if not latest:
        return {"active": False, "reason": "No LLM analysis snapshot yet"}

    try:
        dt = datetime.fromisoformat(latest["created_at"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - dt) > timedelta(hours=max_age_hours):
            return {"active": False, "reason": "Latest LLM analysis expired (>8h)"}
    except Exception:
        return {"active": False, "reason": "Invalid LLM timestamp"}

    if latest["veto_new_entries"] or latest["event_risk"] == "HIGH":
        return {
            "active": True,
            "reason": (
                f"LLM Risk Veto aktif ({latest['market_bias']} / Event Risk {latest['event_risk']} — "
                f"{latest['provider']}/{latest['model']})"
            ),
            "analysis": latest,
        }
    return {"active": False, "reason": f"LLM allows entries ({latest['market_bias']} / {latest['event_risk']})"}


def get_llm_avoid_symbols(max_age_hours: float = 8.0, db_path: Optional[Path] = None) -> Dict[str, str]:
    """Return {SYMBOL: reason} for pairs explicitly marked AVOID in the latest non-expired AI analysis."""
    cfg = get_llm_settings(include_secret=False, db_path=db_path)
    if not cfg["enabled"] or not cfg["veto_enabled"]:
        return {}

    latest = get_latest_llm_analysis(db_path=db_path)
    if not latest:
        return {}

    try:
        dt = datetime.fromisoformat(latest["created_at"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - dt) > timedelta(hours=max_age_hours):
            return {}
    except Exception:
        return {}

    avoid: Dict[str, str] = {}
    for rec in latest.get("pair_recommendations") or []:
        if not isinstance(rec, dict):
            continue
        sym = str(rec.get("symbol") or "").strip().upper()
        action = str(rec.get("action") or "").strip().upper()
        if sym and action == "AVOID":
            avoid[sym] = str(rec.get("reason") or "Ditandai AVOID oleh AI News Analyst")
    return avoid


def is_llm_analysis_stale(retry_cooldown_minutes: float = 15.0, db_path: Optional[Path] = None) -> bool:
    """True when LLM is enabled, last analysis exceeds auto_refresh_hours, and retry cooldown has passed."""
    cfg = get_llm_settings(include_secret=False, db_path=db_path)
    if not cfg["enabled"]:
        return False

    now = datetime.now(timezone.utc)
    # Prevent hammering LLM every 60s if a previous auto-refresh attempt failed recently
    last_attempt = get_state("llm_last_auto_attempt_at", "", db_path=db_path).strip()
    if last_attempt:
        try:
            att_dt = datetime.fromisoformat(last_attempt)
            if att_dt.tzinfo is None:
                att_dt = att_dt.replace(tzinfo=timezone.utc)
            if (now - att_dt) < timedelta(minutes=retry_cooldown_minutes):
                return False
        except Exception:
            pass

    latest = get_latest_llm_analysis(db_path=db_path)
    if not latest:
        return True

    max_age_hours = max(1.0, float(cfg.get("auto_refresh_hours") or 4.0))
    try:
        dt = datetime.fromisoformat(latest["created_at"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt) > timedelta(hours=max_age_hours)
    except Exception:
        return True
