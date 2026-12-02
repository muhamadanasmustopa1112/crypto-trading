from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from app.database import add_log, get_state, set_state

REDIRECT_URI = "http://localhost:51121/oauth-callback"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v1/userinfo?alt=json"

SCOPES = [
    "https://www.googleapis.com/auth/aicode",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
]

ENDPOINT_CANDIDATES = [
    "https://daily-cloudcode-pa.googleapis.com",
    "https://cloudcode-pa.googleapis.com",
]

DEFAULT_USER_AGENT = (
    "antigravity/cli/1.5.5 (aidev_client; os_type=linux; arch=amd64; cl=982146307; auth_method=consumer)"
)

STATE_KEY = "antigravity_oauth_json"

_PENDING_LOCK = threading.Lock()
_PENDING_FLOWS: Dict[str, Dict[str, Any]] = {}
_CALLBACK_SERVER: Optional[HTTPServer] = None
_MODEL_ENUM_CACHE: Dict[str, str] = {}


def _client_id() -> str:
    env_val = os.getenv("ANTIGRAVITY_CLIENT_ID", "").strip()
    if env_val:
        return env_val
    return base64.b64decode(
        "MTA3MTAwNjA2MDU5MS10bWhzc2luMmgyMWxjcmUyMzV2dG9sb2poNGc0MDNlc"
        "C5hcHBzLmdvb2dsZXVzZXJjb250ZW50LmNvbQ=="
    ).decode("utf-8")


def _client_secret() -> str:
    env_val = os.getenv("ANTIGRAVITY_CLIENT_SECRET", "").strip()
    if env_val:
        return env_val
    return base64.b64decode("R09DU1BYLUs1OEZXUjQ4NkxkTEoxbUxCOHNYQzR6NnFEQWY=").decode("utf-8")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_pkce() -> tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def _stable_project_id(seed: str) -> str:
    digest = bytearray(hashlib.sha1(f"antigravity:{seed}".encode("utf-8")).digest()[:16])
    digest[6] = (digest[6] & 0x0F) | 0x50
    digest[8] = (digest[8] & 0x3F) | 0x80
    h = digest.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def _headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": os.getenv("ANTIGRAVITY_USER_AGENT", DEFAULT_USER_AGENT),
    }


def _extract_project_id(data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return None
    for key in (
        "antigravityProjectId",
        "projectId",
        "backendProjectId",
        "userDefinedCloudaicompanionProject",
        "cloudaicompanionProject",
        "project",
    ):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict) and isinstance(val.get("id"), str) and val["id"].strip():
            return val["id"].strip()
    for list_key in ("projects", "projectIds", "cloudaicompanionProjects"):
        arr = data.get(list_key)
        if isinstance(arr, list):
            for item in arr:
                if isinstance(item, str) and item.strip():
                    return item.strip()
                nested = _extract_project_id(item)
                if nested:
                    return nested
    return None


def _discover_project_id(access_token: str) -> Optional[str]:
    env_pid = os.getenv("ANTIGRAVITY_PROJECT_ID", "").strip()
    if env_pid:
        return env_pid

    with httpx.Client(timeout=10.0) as client:
        for endpoint in ENDPOINT_CANDIDATES:
            try:
                resp = client.post(
                    f"{endpoint}/v1internal:loadCodeAssist",
                    headers=_headers(access_token),
                    json={"metadata": {"ideType": "ANTIGRAVITY"}},
                )
                if resp.is_success:
                    pid = _extract_project_id(resp.json())
                    if pid:
                        return pid
            except Exception:
                continue
        for endpoint in ENDPOINT_CANDIDATES:
            try:
                resp = client.post(
                    f"{endpoint}/v1internal:listCloudAICompanionProjects",
                    headers=_headers(access_token),
                    json={},
                )
                if resp.is_success:
                    pid = _extract_project_id(resp.json())
                    if pid:
                        return pid
            except Exception:
                continue
    return None


def _fetch_user_email(access_token: str) -> str:
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
            if resp.is_success:
                return str(resp.json().get("email") or "")
    except Exception:
        pass
    return ""


def _save_credentials(creds: Dict[str, Any], db_path: Optional[Path] = None) -> None:
    set_state(STATE_KEY, json.dumps(creds), db_path=db_path)


def _load_credentials(db_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    raw = get_state(STATE_KEY, "", db_path=db_path).strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("refresh"):
            return data
    except Exception:
        return None
    return None


def get_antigravity_status(db_path: Optional[Path] = None) -> Dict[str, Any]:
    creds = _load_credentials(db_path=db_path)
    if not creds:
        return {"connected": False, "email": "", "project_id": "", "expires_at": None}
    return {
        "connected": True,
        "email": creds.get("email", ""),
        "project_id": creds.get("project_id", ""),
        "expires_at": creds.get("expires_at"),
    }


def disconnect_antigravity(db_path: Optional[Path] = None) -> Dict[str, Any]:
    set_state(STATE_KEY, "", db_path=db_path)
    add_log("INFO", "antigravity_oauth", "Disconnected Antigravity OAuth account", db_path=db_path)
    return {"connected": False}


class _ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True


def _stop_callback_server(delay: float = 0.0) -> None:
    global _CALLBACK_SERVER
    if delay > 0:
        time.sleep(delay)
    srv = _CALLBACK_SERVER
    _CALLBACK_SERVER = None
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


def _try_start_local_callback_server(db_path: Optional[Path] = None) -> bool:
    global _CALLBACK_SERVER
    _stop_callback_server()

    class CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/oauth-callback":
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not Found")
                return

            qs = parse_qs(parsed.query)
            err = (qs.get("error") or [""])[0]
            code = (qs.get("code") or [""])[0]
            state = (qs.get("state") or [""])[0]

            if err or not code or not state:
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(f"<h3>Antigravity Login Gagal</h3><p>{err or 'Missing code/state'}</p>".encode("utf-8"))
                return

            try:
                # stop_server=False avoids deadlocking HTTPServer.shutdown() on the serve_forever thread
                complete_antigravity_login(self.path, expected_state=state, db_path=db_path, stop_server=False)
                body = (
                    b"<html><body style='font-family:sans-serif;padding:24px;background:#020617;color:#f8fafc'>"
                    b"<h2 style='color:#22c55e'>Antigravity OAuth Berhasil Terhubung!</h2>"
                    b"<p>Anda dapat menutup tab ini dan kembali ke Crypto Spot Desk.</p>"
                    b"</body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                threading.Thread(target=_stop_callback_server, args=(0.25,), daemon=True).start()
            except Exception as exc:
                err_body = f"<h3>Gagal menyelesaikan login</h3><p>{exc}</p>".encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(err_body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(err_body)
                self.wfile.flush()

    try:
        server = _ReusableHTTPServer(("127.0.0.1", 51121), CallbackHandler)
        _CALLBACK_SERVER = server
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        # Auto-shutdown after 5 minutes if unused
        def _auto_expire() -> None:
            time.sleep(300)
            if _CALLBACK_SERVER is server:
                _stop_callback_server()

        threading.Thread(target=_auto_expire, daemon=True).start()
        return True
    except OSError:
        return False


def start_antigravity_login(db_path: Optional[Path] = None) -> Dict[str, Any]:
    verifier, challenge = _generate_pkce()
    state = _b64url(secrets.token_bytes(32))
    now = time.time()

    with _PENDING_LOCK:
        # Clean stale flows >10m
        expired = [k for k, v in _PENDING_FLOWS.items() if now - v["created_at"] > 600]
        for k in expired:
            _PENDING_FLOWS.pop(k, None)
        _PENDING_FLOWS[state] = {"verifier": verifier, "created_at": now}

    local_cb_active = _try_start_local_callback_server(db_path=db_path)

    params = urlencode(
        {
            "client_id": _client_id(),
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": " ".join(SCOPES),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return {
        "auth_url": f"{AUTH_URL}?{params}",
        "state": state,
        "redirect_uri": REDIRECT_URI,
        "local_callback_active": local_cb_active,
    }


def parse_oauth_callback(raw_input: str) -> tuple[str, str]:
    text = (raw_input or "").strip()
    if not text:
        raise ValueError("URL callback kosong. Paste URL lengkap dari address bar browser setelah login Google.")
    if text.startswith("http://") or text.startswith("https://") or text.startswith("/"):
        parsed = urlparse(text)
        qs = parse_qs(parsed.query)
    else:
        qs = parse_qs(text.lstrip("?"))

    error = (qs.get("error") or [""])[0]
    if error:
        raise ValueError(f"Google OAuth menolak login: {error}")

    code = (qs.get("code") or [""])[0].strip()
    state = (qs.get("state") or [""])[0].strip()
    if not code or not state:
        raise ValueError("Parameter 'code' atau 'state' tidak ditemukan. Paste URL lengkap http://localhost:51121/oauth-callback?...")
    return code, state


def complete_antigravity_login(
    callback_input: str,
    expected_state: Optional[str] = None,
    db_path: Optional[Path] = None,
    stop_server: bool = True,
) -> Dict[str, Any]:
    code, state = parse_oauth_callback(callback_input)
    if expected_state and state != expected_state:
        raise ValueError("State mismatch. Ulangi tombol Login Google Antigravity lalu paste URL terbaru.")

    with _PENDING_LOCK:
        flow = _PENDING_FLOWS.pop(state, None)
    if not flow:
        raise ValueError("Sesi login OAuth sudah kedaluwarsa atau tidak ditemukan. Klik Login Google Antigravity lagi.")

    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            TOKEN_URL,
            data={
                "client_id": _client_id(),
                "client_secret": _client_secret(),
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": REDIRECT_URI,
                "code_verifier": flow["verifier"],
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if not resp.is_success:
            raise ValueError(f"Gagal menukar kode OAuth ({resp.status_code}): {resp.text[:240]}")
        token_data = resp.json()

    access_token = str(token_data.get("access_token") or "")
    refresh_token = str(token_data.get("refresh_token") or "")
    expires_in = int(token_data.get("expires_in") or 3600)
    if not access_token or not refresh_token:
        raise ValueError("Refresh token tidak diterima dari Google. Ulangi login dan izinkan akses offline.")

    email = _fetch_user_email(access_token)
    project_id = _discover_project_id(access_token) or _stable_project_id(email or "antigravity-default")
    expires_at = int(time.time()) + max(60, expires_in - 300)

    creds = {
        "access": access_token,
        "refresh": refresh_token,
        "expires_at": expires_at,
        "project_id": project_id,
        "email": email,
    }
    _save_credentials(creds, db_path=db_path)
    if stop_server:
        threading.Thread(target=_stop_callback_server, daemon=True).start()
    add_log("INFO", "antigravity_oauth", f"Connected Antigravity Direct OAuth ({email or 'authenticated'})", db_path=db_path)
    return get_antigravity_status(db_path=db_path)


def get_valid_antigravity_credentials(db_path: Optional[Path] = None) -> Dict[str, Any]:
    creds = _load_credentials(db_path=db_path)
    if not creds:
        raise ValueError("Akun Antigravity belum terhubung. Buka Settings → AI / LLM Provider → Login Google Antigravity.")

    now = int(time.time())
    if creds.get("access") and int(creds.get("expires_at") or 0) > now:
        return creds

    # Refresh token automatically
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            TOKEN_URL,
            data={
                "client_id": _client_id(),
                "client_secret": _client_secret(),
                "refresh_token": creds["refresh"],
                "grant_type": "refresh_token",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if not resp.is_success:
            raise ValueError(f"Gagal refresh token Antigravity ({resp.status_code}). Silakan login ulang.")
        data = resp.json()

    creds["access"] = str(data["access_token"])
    if data.get("refresh_token"):
        creds["refresh"] = str(data["refresh_token"])
    creds["expires_at"] = now + max(60, int(data.get("expires_in") or 3600) - 300)
    if not creds.get("project_id"):
        creds["project_id"] = _discover_project_id(creds["access"]) or _stable_project_id(creds.get("email") or "antigravity-default")
    _save_credentials(creds, db_path=db_path)
    return creds


def _is_usable_model_id(mid: str) -> bool:
    if not re.match(r"^[a-z0-9][a-z0-9_.-]*$", mid, flags=re.IGNORECASE):
        return False
    if re.match(r"^(MODEL_|chat_|tab_)", mid, flags=re.IGNORECASE):
        return False
    if "image" in mid.lower() or mid.lower().endswith("-disabled"):
        return False
    return True


def fetch_antigravity_models(db_path: Optional[Path] = None) -> List[str]:
    creds = get_valid_antigravity_credentials(db_path=db_path)
    found: set[str] = set()
    with httpx.Client(timeout=12.0) as client:
        for endpoint in ENDPOINT_CANDIDATES:
            try:
                resp = client.post(
                    f"{endpoint}/v1internal:fetchAvailableModels",
                    headers=_headers(creds["access"]),
                    json={"project": creds["project_id"]},
                )
                if not resp.is_success:
                    continue
                payload = resp.json()
                models_map = payload.get("models")
                if isinstance(models_map, dict):
                    for mid, info in models_map.items():
                        if not _is_usable_model_id(mid):
                            continue
                        if isinstance(info, dict) and (info.get("disabled") or info.get("isInternal")):
                            continue
                        if isinstance(info, dict) and isinstance(info.get("model"), str):
                            _MODEL_ENUM_CACHE[mid] = info["model"]
                        found.add(mid)
            except Exception:
                continue
    if found:
        return sorted(found)
    return [
        "gemini-3.8-flash-medium",
        "gemini-3.8-flash-high",
        "gemini-3.1-pro-low",
        "claude-sonnet-4-6",
        "claude-opus-4-6-thinking",
    ]


def call_antigravity_completion(
    model_id: str,
    system_prompt: str,
    user_prompt: str,
    db_path: Optional[Path] = None,
) -> str:
    creds = get_valid_antigravity_credentials(db_path=db_path)
    runtime_model = model_id.strip()
    if runtime_model.startswith("ag/"):
        runtime_model = runtime_model[3:]

    # Hydrate model_enum cache on cold start if needed
    if runtime_model not in _MODEL_ENUM_CACHE:
        try:
            fetch_antigravity_models(db_path=db_path)
        except Exception:
            pass

    is_claude = runtime_model.startswith("claude-")
    is_non_gemini = is_claude or runtime_model.startswith("gpt-oss-") or not runtime_model.startswith("gemini-")

    # Fold system prompt into user turn to stay safely below consumer systemInstruction limits
    combined_prompt = f"{system_prompt.strip()}\n\n---\n\n{user_prompt.strip()}"
    conv_id = str(uuid.uuid4())
    traj_id = str(uuid.uuid4())
    session_id = str(int.from_bytes(secrets.token_bytes(8), "little", signed=True))

    labels: Dict[str, str] = {
        "last_step_index": "0",
        "request_id": f"{traj_id}-0",
        "trajectory_id": traj_id,
        "used_claude": "true" if is_claude else "false",
        "used_claude_conservative": "true" if is_claude else "false",
        "used_non_gemini_model": "true" if is_non_gemini else "false",
    }
    if runtime_model in _MODEL_ENUM_CACHE:
        labels["model_enum"] = _MODEL_ENUM_CACHE[runtime_model]

    payload = {
        "project": creds["project_id"],
        "model": runtime_model,
        "request": {
            "contents": [{"role": "user", "parts": [{"text": combined_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                # Thinking models (gemini-4-*, claude-*-thinking) count thoughts against maxOutputTokens
                "maxOutputTokens": 16384,
            },
            "sessionId": session_id,
            "labels": labels,
        },
        "requestType": "agent",
        "userAgent": "antigravity",
        "requestId": f"agent/{conv_id}/{int(time.time() * 1000)}/{traj_id}/1",
    }

    last_err = "Unknown Antigravity error"
    with httpx.Client(timeout=75.0) as client:
        for endpoint in ENDPOINT_CANDIDATES:
            url = f"{endpoint}/v1internal:streamGenerateContent?alt=sse"
            try:
                with client.stream("POST", url, headers=_headers(creds["access"]), json=payload) as resp:
                    if not resp.is_success:
                        body = resp.read().decode("utf-8", errors="replace")[:300]
                        last_err = f"{endpoint} HTTP {resp.status_code}: {body}"
                        continue

                    chunks: List[str] = []
                    for line in resp.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw or raw == "[DONE]":
                            continue
                        try:
                            event = json.loads(raw)
                        except Exception:
                            continue
                        inner = event.get("response") if isinstance(event.get("response"), dict) else event
                        for cand in inner.get("candidates") or []:
                            content = cand.get("content") or {}
                            for part in content.get("parts") or []:
                                if isinstance(part, dict) and part.get("text") and not part.get("thought"):
                                    chunks.append(str(part["text"]))

                    output = "".join(chunks).strip()
                    if output:
                        return output
                    last_err = f"{endpoint} returned empty text stream"
            except Exception as exc:
                last_err = str(exc)
                continue

    raise RuntimeError(f"Antigravity Direct request gagal: {last_err}")
