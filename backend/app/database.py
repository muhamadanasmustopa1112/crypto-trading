from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.config import settings


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db(db_path: Optional[Path] = None) -> None:
    target = db_path or settings.db_file
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL DEFAULT 'BUY',
                status TEXT NOT NULL DEFAULT 'OPEN',
                quantity REAL NOT NULL,
                entry_price REAL NOT NULL,
                stop_loss REAL NOT NULL,
                take_profit REAL NOT NULL,
                risk_usdt REAL NOT NULL,
                entry_reason TEXT NOT NULL,
                regime_zone TEXT NOT NULL,
                regime_score REAL NOT NULL,
                opened_at TEXT NOT NULL,
                closed_at TEXT,
                exit_price REAL,
                exit_reason TEXT,
                realized_pnl_usdt REAL,
                r_multiple REAL,
                postmortem_note TEXT
            );

            CREATE TABLE IF NOT EXISTS regime_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                score REAL NOT NULL,
                zone TEXT NOT NULL,
                guidance TEXT NOT NULL,
                components_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bot_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                category TEXT NOT NULL,
                message TEXT NOT NULL,
                meta_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS llm_analyses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                market_bias TEXT NOT NULL,
                event_risk TEXT NOT NULL,
                veto_new_entries INTEGER NOT NULL DEFAULT 0,
                confidence_pct INTEGER NOT NULL DEFAULT 50,
                recommended_posture TEXT NOT NULL,
                executive_summary TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        # Idempotent schema upgrade for existing DBs (add leverage column)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(positions)").fetchall()}
        if "leverage" not in cols:
            conn.execute("ALTER TABLE positions ADD COLUMN leverage REAL NOT NULL DEFAULT 1.0")

        # Initialize default bot_state keys if missing
        defaults = {
            "auto_running": "false",
            "initial_capital_usdt": str(settings.initial_capital_usdt),
            "last_tick_at": "",
        }
        now = utc_now_iso()
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO bot_state (key, value, updated_at) VALUES (?, ?, ?)",
                (k, v, now),
            )
        conn.commit()


@contextmanager
def get_conn(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    target = db_path or settings.db_file
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def get_state(key: str, default: str = "", db_path: Optional[Path] = None) -> str:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default


def set_state(key: str, value: str, db_path: Optional[Path] = None) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO bot_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, value, utc_now_iso()),
        )
        conn.commit()


def add_log(
    level: str,
    category: str,
    message: str,
    meta: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO bot_logs (level, category, message, meta_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (level, category, message, json.dumps(meta) if meta else None, utc_now_iso()),
        )
        conn.commit()


def list_logs(limit: int = 60, db_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT id, level, category, message, meta_json, created_at FROM bot_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["meta"] = json.loads(item.pop("meta_json")) if item.get("meta_json") else None
            result.append(item)
        return result
