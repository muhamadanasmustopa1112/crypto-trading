from __future__ import annotations

from typing import Any, Dict

import httpx

from app.config import settings
from app.database import add_log


def is_telegram_configured() -> bool:
    return bool(settings.telegram_bot_token.strip() and settings.telegram_chat_id.strip())


def send_telegram_message(text: str) -> Dict[str, Any]:
    if not is_telegram_configured():
        return {"sent": False, "reason": "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured"}

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token.strip()}/sendMessage"
    payload = {
        "chat_id": settings.telegram_chat_id.strip(),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            return {"sent": True}
    except Exception as exc:
        add_log("WARN", "telegram", f"Failed to send Telegram message: {exc}")
        return {"sent": False, "reason": str(exc)}
