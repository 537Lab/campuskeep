"""多厂商 AI OAuth 免 API Key 账号登录、本机安全导入、令牌刷新与推理适配。

支持以下主流 OAuth 渠道（全部仅使用 Python 标准库，跨平台零第三方依赖）：
- openai_oauth: OpenAI / ChatGPT（Codex OAuth：浏览器 PKCE + 自动降级设备码 + Codex Responses SSE）
- openrouter_oauth: OpenRouter（浏览器 PKCE 换取用户专属密钥，直通全球主流模型）
- xai_oauth: xAI Grok（SuperGrok / Premium+ OIDC Device Code OAuth）
- minimax_oauth: MiniMax（国际 / 国内版 User-Code + PKCE OAuth）
- qwen_oauth: 通义千问 Qwen（本机 OAuth 会话导入与自动刷新）

安全边界：
- 所有凭据仅以 0o600 权限保存在 <private_dir>/ai_oauth.json（位于 data/ 之外，永不随离线档案导出）。
- status() 与所有错误消息严禁包含任何 access_token / refresh_token / api_key 原始秘文。
- 所有外网请求均包裹在 rc_runtime.manual_network() 显式网络门控内。
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import http.server
import json
import os
import secrets
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from typing import Any

from study_briefs import NoRedirect, parse_model_json

OPENAI_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
OPENAI_ISSUER = "https://auth.openai.com"
OPENAI_AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/oauth/token"
OPENAI_CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
OPENAI_CALLBACK_PORT = 1455
OPENAI_CALLBACK_PATH = "/auth/callback"

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

XAI_ISSUER = "https://auth.x.ai"
XAI_DISCOVERY_URL = "https://auth.x.ai/.well-known/openid-configuration"
XAI_DEVICE_CODE_URL = "https://auth.x.ai/oauth2/device/code"
XAI_CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
XAI_SCOPE = "openid profile email offline_access grok-cli:access api:access"
XAI_BASE_URL = "https://api.x.ai/v1"

MINIMAX_CLIENT_ID = "78257093-7e40-4613-99e0-527b14b39113"
MINIMAX_SCOPE = "group_id profile model.completion"
MINIMAX_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:user_code"
MINIMAX_GLOBAL_PORTAL = "https://api.minimax.io"
MINIMAX_CN_PORTAL = "https://api.minimaxi.com"
MINIMAX_GLOBAL_BASE = "https://api.minimax.io/v1"
MINIMAX_CN_BASE = "https://api.minimaxi.com/v1"

QWEN_CLIENT_ID = "f0304373b74a44d2b584a3fb70ca9e56"
QWEN_TOKEN_URL = "https://chat.qwen.ai/api/v1/oauth2/token"
QWEN_BASE_URL = "https://portal.qwen.ai/v1"

DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"

OAUTH_PROVIDERS: dict[str, dict[str, Any]] = {
    "openai_oauth": {
        "label": "ChatGPT",
        "vendor": "OpenAI",
        "default_base_url": OPENAI_CODEX_BASE_URL,
        "default_model": "gpt-6.2-sol",
        "models": ["gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-sol", "gpt-5.6-sol"],
        "supports_login": True,
        "supports_import": True,
        "transport": "codex_responses",
    },
    "openrouter_oauth": {
        "label": "OpenRouter",
        "vendor": "OpenRouter",
        "default_base_url": OPENROUTER_BASE_URL,
        "default_model": "openai/gpt-4o-mini",
        "models": ["openai/gpt-4o-mini", "google/gemini-2.5-flash", "anthropic/claude-sonnet-4", "deepseek/deepseek-chat-v3-0324"],
        "supports_login": True,
        "supports_import": False,
        "transport": "chat_completions",
    },
    "xai_oauth": {
        "label": "Grok",
        "vendor": "xAI",
        "default_base_url": XAI_BASE_URL,
        "default_model": "grok-3-mini",
        "models": ["grok-3-mini", "grok-3", "grok-4"],
        "supports_login": True,
        "supports_import": True,
        "transport": "chat_completions",
    },
    "minimax_oauth": {
        "label": "MiniMax",
        "vendor": "MiniMax",
        "default_base_url": MINIMAX_GLOBAL_BASE,
        "default_model": "MiniMax-M1",
        "models": ["MiniMax-M1", "MiniMax-Text-01"],
        "supports_login": True,
        "supports_import": True,
        "transport": "chat_completions",
    },
    "qwen_oauth": {
        "label": "Qwen",
        "vendor": "Qwen",
        "default_base_url": QWEN_BASE_URL,
        "default_model": "coder-model",
        "models": ["coder-model", "qwen3-coder-plus"],
        "supports_login": False,
        "supports_import": True,
        "transport": "chat_completions",
    },
}

MAX_HTTP_BYTES = 1024 * 1024
MAX_STREAM_BYTES = 2 * 1024 * 1024


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def _decode_jwt_claims(token: Any) -> dict[str, Any]:
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _jwt_expiring(token: Any, skew_seconds: int = 120) -> bool:
    exp = _decode_jwt_claims(token).get("exp")
    return isinstance(exp, (int, float)) and float(exp) <= (time.time() + max(0, int(skew_seconds)))


def _token_identity(token: str) -> tuple | None:
    """只使用稳定的主体和工作区标识，显示名和掩码邮箱不能用于授权。"""
    claims = _decode_jwt_claims(token)
    auth = claims.get("https://api.openai.com/auth")
    auth = auth if isinstance(auth, dict) else {}
    subject = claims.get("sub")
    account = auth.get("chatgpt_account_id")
    if not any(isinstance(value, str) and value.strip() for value in (subject, account)):
        return None
    return claims.get("iss"), subject, account, auth.get("chatgpt_user_id")


def _openai_account_info(token: str) -> dict[str, str]:
    """从 OpenAI OAuth JWT 中提取脱敏账号元信息与必填工作区请求头。"""
    claims = _decode_jwt_claims(token)
    auth = claims.get("https://api.openai.com/auth")
    auth = auth if isinstance(auth, dict) else {}
    profile = claims.get("https://api.openai.com/profile")
    profile = profile if isinstance(profile, dict) else {}
    out: dict[str, str] = {}
    acct = auth.get("chatgpt_account_id")
    if isinstance(acct, str) and acct.strip():
        out["account_id"] = acct.strip()
    residency = auth.get("chatgpt_data_residency") or auth.get("chatgpt_compute_residency")
    if isinstance(residency, str) and residency.strip():
        out["residency"] = residency.strip()
    plan = auth.get("chatgpt_plan_type")
    if isinstance(plan, str) and plan.strip():
        out["plan"] = plan.strip()
    email = profile.get("email") or claims.get("email")
    if isinstance(email, str) and "@" in email:
        name, domain = email.split("@", 1)
        masked = (name[:2] + "***" if len(name) > 2 else name[:1] + "***") + "@" + domain
        out["account_hint"] = masked
    return out


def _http_request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
                  json_body: Any = None, form_body: dict[str, str] | None = None,
                  timeout: float = 25.0) -> tuple[int, dict[str, str], bytes]:
    """在显式 manual_network() 门控下发起单次有界 HTTP 请求（禁止重定向）。"""
    req_headers = {"Accept": "application/json", "User-Agent": "CampusKeep/6.8.0"}
    if headers:
        req_headers.update(headers)
    data = None
    if json_body is not None:
        req_headers["Content-Type"] = "application/json"
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
    elif form_body is not None:
        req_headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(form_body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    from rc_runtime import manual_network
    from platform_compat import safe_proxy_handler
    with manual_network():
        opener = urllib.request.build_opener(NoRedirect(), safe_proxy_handler(url))
        try:
            with opener.open(request, timeout=timeout) as resp:
                raw = resp.read(MAX_HTTP_BYTES + 1)
                if len(raw) > MAX_HTTP_BYTES:
                    raise ValueError("ai_response_too_large")
                return resp.status, dict(resp.headers.items()), raw
        except urllib.error.HTTPError as err:
            try:
                raw = err.read(65536)
            except Exception:
                raw = b""
            hdrs = dict(err.headers.items()) if err.headers else {}
            code = err.code
            try:
                err.close()
            except Exception:
                pass
            return code, hdrs, raw


def _parse_json_bytes(raw: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _user_home() -> Path:
    try:
        from settings import user_home
        return user_home()
    except Exception:
        return Path.home()


def _detect_local_sources() -> dict[str, dict[str, Any]]:
    """只读探测本机已登录的 OAuth 会话元信息（绝不返回任何 token 秘文）。"""
    home = _user_home()
    found: dict[str, dict[str, Any]] = {}

    # 1. Hermes auth.json（支持 openai-codex、xai-oauth、minimax-oauth、qwen-oauth）
    hermes_auth = home / ".hermes" / "auth.json"
    if hermes_auth.is_file():
        try:
            store = json.loads(hermes_auth.read_text(encoding="utf-8-sig"))
        except Exception:
            store = {}
        if isinstance(store, dict):
            pool = store.get("credential_pool") if isinstance(store.get("credential_pool"), dict) else {}
            provs = store.get("providers") if isinstance(store.get("providers"), dict) else {}

            # OpenAI Codex
            codex_entries = [e for e in (pool.get("openai-codex") or []) if isinstance(e, dict) and e.get("access_token")]
            codex_single = (provs.get("openai-codex") or {}).get("tokens") if isinstance(provs.get("openai-codex"), dict) else None
            if codex_entries or (isinstance(codex_single, dict) and codex_single.get("access_token")):
                labels = [str(e.get("label") or f"账号 {i + 1}") for i, e in enumerate(codex_entries)]
                found["openai_oauth"] = {
                    "available": True,
                    "source": "hermes",
                    "count": max(1, len(codex_entries)),
                    "label": labels[0] if labels else "Hermes ChatGPT",
                }

            # xAI Grok
            xai_entries = [e for e in (pool.get("xai-oauth") or []) if isinstance(e, dict) and e.get("access_token")]
            xai_single = (provs.get("xai-oauth") or {}).get("tokens") if isinstance(provs.get("xai-oauth"), dict) else None
            if xai_entries or (isinstance(xai_single, dict) and xai_single.get("access_token")):
                found["xai_oauth"] = {"available": True, "source": "hermes", "count": max(1, len(xai_entries)), "label": "Hermes xAI"}

            # MiniMax
            mm = provs.get("minimax-oauth") if isinstance(provs.get("minimax-oauth"), dict) else None
            if mm and mm.get("access_token"):
                found["minimax_oauth"] = {"available": True, "source": "hermes", "count": 1, "label": "Hermes MiniMax"}

    # 2. Codex CLI (~/.codex/auth.json)
    if "openai_oauth" not in found:
        codex_cli = home / ".codex" / "auth.json"
        if codex_cli.is_file():
            try:
                toks = (json.loads(codex_cli.read_text(encoding="utf-8-sig")) or {}).get("tokens")
                if isinstance(toks, dict) and toks.get("access_token") and toks.get("refresh_token"):
                    found["openai_oauth"] = {"available": True, "source": "codex_cli", "count": 1, "label": "Codex CLI"}
            except Exception:
                pass

    # 3. Qwen CLI (~/.qwen/oauth_creds.json)
    qwen_cli = home / ".qwen" / "oauth_creds.json"
    if qwen_cli.is_file():
        try:
            qdata = json.loads(qwen_cli.read_text(encoding="utf-8-sig"))
            if isinstance(qdata, dict) and qdata.get("access_token"):
                found["qwen_oauth"] = {"available": True, "source": "qwen_cli", "count": 1, "label": "Qwen CLI"}
        except Exception:
            pass

    return found


def _read_local_import_record(provider: str) -> dict[str, Any] | None:
    """仅在用户显式同意导入时读取本机已有 OAuth 会话（仅返回写入 CampusKeep 私有存储所需的结构）。"""
    home = _user_home()
    hermes_auth = home / ".hermes" / "auth.json"

    if provider == "openai_oauth":
        if hermes_auth.is_file():
            try:
                store = json.loads(hermes_auth.read_text(encoding="utf-8-sig"))
            except Exception:
                store = {}
            if isinstance(store, dict):
                pool = (store.get("credential_pool") or {}).get("openai-codex")
                if isinstance(pool, list):
                    # 优先选择状态健康的账号，其次选未过期的账号
                    ordered = sorted(
                        [e for e in pool if isinstance(e, dict) and str(e.get("access_token") or "").strip()],
                        key=lambda e: (0 if e.get("last_status") == "ok" else 1, 0 if not _jwt_expiring(e.get("access_token"), 0) else 1),
                    )
                    if ordered:
                        pick = ordered[0]
                        at = str(pick.get("access_token") or "").strip()
                        rt = str(pick.get("refresh_token") or "").strip()
                        info = _openai_account_info(at)
                        return {
                            "access_token": at,
                            "refresh_token": rt,
                            "base_url": str(pick.get("base_url") or OPENAI_CODEX_BASE_URL).strip() or OPENAI_CODEX_BASE_URL,
                            "source": "imported_hermes",
                            "label": str(pick.get("label") or info.get("account_hint") or "ChatGPT"),
                            "plan": info.get("plan", ""),
                            "account_hint": info.get("account_hint", ""),
                            "updated_at": _now_iso(),
                        }
                prov = (store.get("providers") or {}).get("openai-codex")
                toks = prov.get("tokens") if isinstance(prov, dict) else None
                if isinstance(toks, dict) and str(toks.get("access_token") or "").strip():
                    at = str(toks["access_token"]).strip()
                    rt = str(toks.get("refresh_token") or "").strip()
                    info = _openai_account_info(at)
                    return {
                        "access_token": at,
                        "refresh_token": rt,
                        "base_url": OPENAI_CODEX_BASE_URL,
                        "source": "imported_hermes",
                        "label": info.get("account_hint") or "ChatGPT",
                        "plan": info.get("plan", ""),
                        "account_hint": info.get("account_hint", ""),
                        "updated_at": _now_iso(),
                    }
        codex_cli = home / ".codex" / "auth.json"
        if codex_cli.is_file():
            try:
                toks = (json.loads(codex_cli.read_text(encoding="utf-8-sig")) or {}).get("tokens")
            except Exception:
                toks = None
            if isinstance(toks, dict) and str(toks.get("access_token") or "").strip():
                at = str(toks["access_token"]).strip()
                rt = str(toks.get("refresh_token") or "").strip()
                info = _openai_account_info(at)
                return {
                    "access_token": at,
                    "refresh_token": rt,
                    "base_url": OPENAI_CODEX_BASE_URL,
                    "source": "imported_codex_cli",
                    "label": info.get("account_hint") or "ChatGPT",
                    "plan": info.get("plan", ""),
                    "account_hint": info.get("account_hint", ""),
                    "updated_at": _now_iso(),
                }
        return None

    if provider == "xai_oauth" and hermes_auth.is_file():
        try:
            store = json.loads(hermes_auth.read_text(encoding="utf-8-sig"))
        except Exception:
            store = {}
        if isinstance(store, dict):
            pool = (store.get("credential_pool") or {}).get("xai-oauth") or []
            for e in pool if isinstance(pool, list) else ():
                if isinstance(e, dict) and str(e.get("access_token") or "").strip():
                    return {
                        "access_token": str(e["access_token"]).strip(),
                        "refresh_token": str(e.get("refresh_token") or "").strip(),
                        "base_url": XAI_BASE_URL,
                        "source": "imported_hermes",
                        "label": str(e.get("label") or "xAI Grok"),
                        "updated_at": _now_iso(),
                    }
            prov = (store.get("providers") or {}).get("xai-oauth")
            toks = prov.get("tokens") if isinstance(prov, dict) else None
            if isinstance(toks, dict) and str(toks.get("access_token") or "").strip():
                return {
                    "access_token": str(toks["access_token"]).strip(),
                    "refresh_token": str(toks.get("refresh_token") or "").strip(),
                    "base_url": XAI_BASE_URL,
                    "source": "imported_hermes",
                    "label": "xAI Grok",
                    "updated_at": _now_iso(),
                }
        return None

    if provider == "minimax_oauth" and hermes_auth.is_file():
        try:
            store = json.loads(hermes_auth.read_text(encoding="utf-8-sig"))
        except Exception:
            store = {}
        prov = (store.get("providers") or {}).get("minimax-oauth") if isinstance(store, dict) else None
        if isinstance(prov, dict) and str(prov.get("access_token") or "").strip():
            region = str(prov.get("region") or "global")
            base_url = MINIMAX_CN_BASE if region == "cn" else MINIMAX_GLOBAL_BASE
            return {
                "access_token": str(prov["access_token"]).strip(),
                "refresh_token": str(prov.get("refresh_token") or "").strip(),
                "portal_base_url": str(prov.get("portal_base_url") or (MINIMAX_CN_PORTAL if region == "cn" else MINIMAX_GLOBAL_PORTAL)),
                "base_url": base_url,
                "region": region,
                "source": "imported_hermes",
                "label": f"MiniMax ({'国内' if region == 'cn' else '国际'})",
                "updated_at": _now_iso(),
            }
        return None

    if provider == "qwen_oauth":
        qwen_cli = home / ".qwen" / "oauth_creds.json"
        if qwen_cli.is_file():
            try:
                qdata = json.loads(qwen_cli.read_text(encoding="utf-8-sig"))
            except Exception:
                qdata = None
            if isinstance(qdata, dict) and str(qdata.get("access_token") or "").strip():
                return {
                    "access_token": str(qdata["access_token"]).strip(),
                    "refresh_token": str(qdata.get("refresh_token") or "").strip(),
                    "expiry_date": qdata.get("expiry_date"),
                    "base_url": QWEN_BASE_URL,
                    "source": "imported_qwen_cli",
                    "label": "Qwen",
                    "updated_at": _now_iso(),
                }
    return None


class _CallbackServer(socketserver.TCPServer):
    allow_reuse_address = True


def _run_loopback_pkce(*, port: int, path: str, auth_url: str, cancel_event: threading.Event,
                       timeout: float = 300.0) -> tuple[dict[str, str] | None, str]:
    """在本地回环端口监听 OAuth 回调，支持取消与超时。"""
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path != path:
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            for k in ("code", "state", "error", "error_description"):
                if k in qs and qs[k]:
                    result[k] = str(qs[k][0])
            ok = bool(result.get("code")) and not result.get("error")
            html = (
                "<!doctype html><meta charset=utf-8><title>CampusKeep</title>"
                "<body style='font-family:-apple-system,sans-serif;text-align:center;padding:64px 20px;background:#111;color:#f5f5f5'>"
                f"<h2>{'授权成功，可关闭此标签页返回 CampusKeep' if ok else '授权未完成，请返回 CampusKeep 查看'}</h2>"
                "</body>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            done.set()

    try:
        server = _CallbackServer(("127.0.0.1", port), Handler)
    except OSError:
        return None, "port_busy"
    server.timeout = 0.5
    actual_port = server.server_address[1]
    full_auth_url = auth_url.replace("__PORT__", str(actual_port))
    try:
        webbrowser.open(full_auth_url)
    except Exception:
        pass
    deadline = time.monotonic() + timeout
    try:
        while not done.is_set() and not cancel_event.is_set() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        try:
            server.server_close()
        except Exception:
            pass
    if cancel_event.is_set():
        return None, "cancelled"
    if not done.is_set():
        return None, "timeout"
    return result, "ok"


class OAuthManager:
    """管理 CampusKeep 内置 AI 的多厂商 OAuth 凭据与登录流。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.private_dir = self.root.parent / "private"
        self.store_path = self.private_dir / "ai_oauth.json"
        self._lock = threading.Lock()
        self._flow_lock = threading.Lock()
        self._cancel_event: threading.Event | None = None
        self._flow: dict[str, Any] = {"status": "idle", "provider": "", "message": ""}

    def _load_store(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise ValueError("ai_oauth_store_unreadable") from None
        if not isinstance(data, dict):
            raise ValueError("ai_oauth_store_invalid")
        return data

    def _save_store(self, data: dict[str, dict[str, Any]]) -> None:
        self.private_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.private_dir, 0o700)
        except OSError:
            pass
        tmp = self.store_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        os.replace(tmp, self.store_path)
        try:
            os.chmod(self.store_path, 0o600)
        except OSError:
            pass

    def _set_provider_record(self, provider: str, record: dict[str, Any], *,
                             expected: dict[str, Any] | None = None) -> None:
        with self._lock:
            store = self._load_store()
            if expected is not None and store.get(provider) != expected:
                raise ValueError("ai_oauth_not_connected")
            store[provider] = record
            self._save_store(store)

    def _get_provider_record(self, provider: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._load_store().get(provider)
            return dict(rec) if isinstance(rec, dict) else None

    def disconnect(self, provider: str) -> dict[str, Any]:
        if provider not in OAUTH_PROVIDERS:
            raise ValueError("ai_invalid_settings")
        with self._lock:
            store = self._load_store()
            store.pop(provider, None)
            self._save_store(store)
        return {"ok": True, "oauth": self.status()}

    def status(self) -> dict[str, Any]:
        """返回脱敏后的全部 OAuth 渠道状态（严禁返回任何 token 或密钥字段）。"""
        store_error = None
        with self._lock:
            try:
                store = self._load_store()
            except ValueError as err:
                store = {}
                store_error = str(err)
        local_sources = _detect_local_sources()
        providers_out: dict[str, dict[str, Any]] = {}
        for pid, meta in OAUTH_PROVIDERS.items():
            rec = store.get(pid) if isinstance(store.get(pid), dict) else None
            connected = bool(rec and (rec.get("access_token") or rec.get("api_key")))
            providers_out[pid] = {
                "id": pid,
                "label": meta["label"],
                "vendor": meta["vendor"],
                "connected": connected,
                "account": str((rec or {}).get("label") or (rec or {}).get("account_hint") or "") if connected else "",
                "plan": str((rec or {}).get("plan") or "") if connected else "",
                "source": str((rec or {}).get("source") or "") if connected else "",
                "default_model": (rec or {}).get("default_model") or meta["default_model"],
                "models": list((rec or {}).get("models") or meta["models"]),
                "supports_login": bool(meta["supports_login"]),
                "supports_import": bool(meta["supports_import"]),
                "local_available": bool(local_sources.get(pid, {}).get("available")),
                "local_label": str(local_sources.get(pid, {}).get("label") or ""),
            }
        with self._flow_lock:
            flow = dict(self._flow)
        out: dict[str, Any] = {"providers": providers_out, "flow": flow}
        if store_error:
            out["store_error"] = store_error
        return out

    def cancel_login(self) -> dict[str, Any]:
        with self._flow_lock:
            if self._cancel_event:
                self._cancel_event.set()
            self._flow = {"status": "idle", "provider": "", "message": ""}
        return {"ok": True, "oauth": self.status()}

    def import_local(self, provider: str) -> dict[str, Any]:
        if provider not in OAUTH_PROVIDERS or not OAUTH_PROVIDERS[provider]["supports_import"]:
            raise ValueError("ai_oauth_import_unsupported")
        record = _read_local_import_record(provider)
        if not record:
            raise ValueError("ai_oauth_local_not_found")
        self._set_provider_record(provider, record)
        return {"ok": True, "provider": provider, "oauth": self.status()}

    def start_login(self, provider: str, *, region: str = "global", on_complete=None) -> dict[str, Any]:
        if provider not in OAUTH_PROVIDERS or not OAUTH_PROVIDERS[provider]["supports_login"]:
            raise ValueError("ai_invalid_settings")
        with self._flow_lock:
            if self._flow.get("status") in ("authorizing", "device_code"):
                raise ValueError("ai_oauth_already_running")
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            self._flow = {
                "status": "authorizing",
                "provider": provider,
                "message": f"正在准备 {OAUTH_PROVIDERS[provider]['label']} 登录授权…",
            }

        def worker():
            try:
                if provider == "openai_oauth":
                    record = self._login_openai(cancel_event)
                elif provider == "openrouter_oauth":
                    record = self._login_openrouter(cancel_event)
                elif provider == "xai_oauth":
                    record = self._login_xai(cancel_event)
                elif provider == "minimax_oauth":
                    record = self._login_minimax(cancel_event, region=region)
                else:
                    raise ValueError("ai_invalid_settings")
                if cancel_event.is_set():
                    return
                self._set_provider_record(provider, record)
                if callable(on_complete):
                    try:
                        on_complete(provider, record)
                    except Exception:
                        pass
                with self._flow_lock:
                    self._flow = {
                        "status": "success",
                        "provider": provider,
                        "message": f"{OAUTH_PROVIDERS[provider]['label']} 授权成功",
                    }
            except Exception as err:
                if cancel_event.is_set():
                    return
                code = str(err) if type(err) is ValueError else "ai_oauth_failed"
                with self._flow_lock:
                    self._flow = {"status": "failed", "provider": provider, "message": code}

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "oauth": self.status()}

    def _update_flow(self, **kwargs: Any) -> None:
        with self._flow_lock:
            self._flow.update(kwargs)

    def _login_openai(self, cancel_event: threading.Event) -> dict[str, Any]:
        verifier, challenge = _pkce_pair()
        state = secrets.token_urlsafe(24)
        redirect_uri = f"http://localhost:{OPENAI_CALLBACK_PORT}{OPENAI_CALLBACK_PATH}"
        auth_url = f"{OPENAI_AUTHORIZE_URL}?" + urllib.parse.urlencode({
            "response_type": "code",
            "client_id": OPENAI_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "scope": "openid profile email offline_access",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "id_token_add_organizations": "true",
            "state": state,
        })
        self._update_flow(
            status="authorizing",
            auth_url=auth_url,
            user_code="",
            message="请在浏览器中完成 ChatGPT 登录授权",
        )
        cb, reason = _run_loopback_pkce(
            port=OPENAI_CALLBACK_PORT, path=OPENAI_CALLBACK_PATH, auth_url=auth_url,
            cancel_event=cancel_event, timeout=300.0,
        )
        if reason == "cancelled":
            raise ValueError("ai_oauth_cancelled")
        if reason == "port_busy":
            return self._login_openai_device(cancel_event)
        if reason != "ok" or not cb:
            raise ValueError("ai_oauth_timeout")
        if cb.get("error"):
            raise ValueError("ai_oauth_denied")
        if not hmac.compare_digest(str(cb.get("state") or ""), state):
            raise ValueError("ai_oauth_state_mismatch")
        code = str(cb.get("code") or "").strip()
        if not code:
            raise ValueError("ai_oauth_failed")
        st, _, raw = _http_request(
            OPENAI_TOKEN_URL,
            method="POST",
            form_body={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": OPENAI_CLIENT_ID,
                "code_verifier": verifier,
            },
        )
        if st != 200:
            raise ValueError("ai_rate_limited" if st == 429 else "ai_oauth_failed")
        toks = _parse_json_bytes(raw)
        at = str(toks.get("access_token") or "").strip()
        rt = str(toks.get("refresh_token") or "").strip()
        if not at:
            raise ValueError("ai_oauth_failed")
        info = _openai_account_info(at)
        return {
            "access_token": at,
            "refresh_token": rt,
            "base_url": OPENAI_CODEX_BASE_URL,
            "source": "browser_oauth",
            "label": info.get("account_hint") or "ChatGPT",
            "plan": info.get("plan", ""),
            "account_hint": info.get("account_hint", ""),
            "updated_at": _now_iso(),
        }

    def _login_openai_device(self, cancel_event: threading.Event) -> dict[str, Any]:
        st, _, raw = _http_request(
            f"{OPENAI_ISSUER}/api/accounts/deviceauth/usercode",
            method="POST",
            json_body={"client_id": OPENAI_CLIENT_ID},
        )
        if st != 200:
            raise ValueError("ai_rate_limited" if st == 429 else "ai_oauth_failed")
        data = _parse_json_bytes(raw)
        user_code = str(data.get("user_code") or "").strip()
        device_auth_id = str(data.get("device_auth_id") or "").strip()
        interval = max(3, int(data.get("interval") or 5))
        if not user_code or not device_auth_id:
            raise ValueError("ai_oauth_failed")
        verify_url = f"{OPENAI_ISSUER}/codex/device"
        self._update_flow(
            status="device_code",
            auth_url=verify_url,
            user_code=user_code,
            message=f"请在浏览器打开验证页并输入验证码 {user_code}",
        )
        try:
            webbrowser.open(verify_url)
        except Exception:
            pass
        deadline = time.monotonic() + 600.0
        code_resp = None
        while time.monotonic() < deadline and not cancel_event.is_set():
            cancel_event.wait(interval)
            if cancel_event.is_set():
                raise ValueError("ai_oauth_cancelled")
            pst, _, praw = _http_request(
                f"{OPENAI_ISSUER}/api/accounts/deviceauth/token",
                method="POST",
                json_body={"device_auth_id": device_auth_id, "user_code": user_code},
            )
            if pst == 200:
                code_resp = _parse_json_bytes(praw)
                break
            if pst not in (403, 404):
                raise ValueError("ai_oauth_failed")
        if not code_resp:
            raise ValueError("ai_oauth_timeout")
        auth_code = str(code_resp.get("authorization_code") or "").strip()
        verifier = str(code_resp.get("code_verifier") or "").strip()
        if not auth_code or not verifier:
            raise ValueError("ai_oauth_failed")
        tst, _, traw = _http_request(
            OPENAI_TOKEN_URL,
            method="POST",
            form_body={
                "grant_type": "authorization_code",
                "code": auth_code,
                "redirect_uri": f"{OPENAI_ISSUER}/deviceauth/callback",
                "client_id": OPENAI_CLIENT_ID,
                "code_verifier": verifier,
            },
        )
        if tst != 200:
            raise ValueError("ai_oauth_failed")
        toks = _parse_json_bytes(traw)
        at = str(toks.get("access_token") or "").strip()
        rt = str(toks.get("refresh_token") or "").strip()
        if not at:
            raise ValueError("ai_oauth_failed")
        info = _openai_account_info(at)
        return {
            "access_token": at,
            "refresh_token": rt,
            "base_url": OPENAI_CODEX_BASE_URL,
            "source": "device_code",
            "label": info.get("account_hint") or "ChatGPT",
            "plan": info.get("plan", ""),
            "account_hint": info.get("account_hint", ""),
            "updated_at": _now_iso(),
        }

    def _login_openrouter(self, cancel_event: threading.Event) -> dict[str, Any]:
        verifier, challenge = _pkce_pair()
        nonce = secrets.token_urlsafe(16)
        cb_path = f"/callback/{nonce}"
        redirect_tpl = f"http://127.0.0.1:__PORT__{cb_path}"
        auth_url_tpl = f"{OPENROUTER_AUTH_URL}?" + urllib.parse.urlencode({
            "callback_url": redirect_tpl,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        self._update_flow(
            status="authorizing",
            auth_url="",
            user_code="",
            message="请在浏览器中完成 OpenRouter 登录授权",
        )
        cb, reason = _run_loopback_pkce(
            port=0, path=cb_path, auth_url=auth_url_tpl, cancel_event=cancel_event, timeout=300.0,
        )
        if reason == "cancelled":
            raise ValueError("ai_oauth_cancelled")
        if reason != "ok" or not cb:
            raise ValueError("ai_oauth_timeout")
        if cb.get("error"):
            raise ValueError("ai_oauth_denied")
        code = str(cb.get("code") or "").strip()
        if not code:
            raise ValueError("ai_oauth_failed")
        st, _, raw = _http_request(
            OPENROUTER_KEYS_URL,
            method="POST",
            json_body={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
        )
        if st != 200:
            raise ValueError("ai_oauth_failed")
        key = str(_parse_json_bytes(raw).get("key") or "").strip()
        if not key:
            raise ValueError("ai_oauth_failed")
        return {
            "api_key": key,
            "base_url": OPENROUTER_BASE_URL,
            "source": "browser_oauth",
            "label": "OpenRouter",
            "updated_at": _now_iso(),
        }

    def _login_xai(self, cancel_event: threading.Event) -> dict[str, Any]:
        dst, _, draw = _http_request(XAI_DISCOVERY_URL)
        disc = _parse_json_bytes(draw) if dst == 200 else {}
        token_ep = str(disc.get("token_endpoint") or f"{XAI_ISSUER}/oauth2/token")
        device_ep = str(disc.get("device_authorization_endpoint") or XAI_DEVICE_CODE_URL)
        for ep in (token_ep, device_ep):
            host = (urllib.parse.urlsplit(ep).hostname or "").lower()
            if not (host == "x.ai" or host.endswith(".x.ai")):
                raise ValueError("ai_oauth_failed")
        st, _, raw = _http_request(
            device_ep,
            method="POST",
            form_body={"client_id": XAI_CLIENT_ID, "scope": XAI_SCOPE},
        )
        if st != 200:
            raise ValueError("ai_rate_limited" if st == 429 else "ai_oauth_failed")
        data = _parse_json_bytes(raw)
        device_code = str(data.get("device_code") or "").strip()
        user_code = str(data.get("user_code") or "").strip()
        verify_url = str(data.get("verification_uri_complete") or data.get("verification_uri") or f"{XAI_ISSUER}/device").strip()
        interval = max(3, int(data.get("interval") or 5))
        expires_in = min(900, max(60, int(data.get("expires_in") or 600)))
        if not device_code or not user_code:
            raise ValueError("ai_oauth_failed")
        self._update_flow(
            status="device_code",
            auth_url=verify_url,
            user_code=user_code,
            message=f"请在浏览器完成 xAI Grok 登录并确认验证码 {user_code}",
        )
        try:
            webbrowser.open(verify_url)
        except Exception:
            pass
        deadline = time.monotonic() + expires_in
        while time.monotonic() < deadline and not cancel_event.is_set():
            cancel_event.wait(interval)
            if cancel_event.is_set():
                raise ValueError("ai_oauth_cancelled")
            pst, _, praw = _http_request(
                token_ep,
                method="POST",
                form_body={
                    "grant_type": DEVICE_CODE_GRANT_TYPE,
                    "device_code": device_code,
                    "client_id": XAI_CLIENT_ID,
                },
            )
            payload = _parse_json_bytes(praw)
            if pst == 200 and str(payload.get("access_token") or "").strip():
                return {
                    "access_token": str(payload["access_token"]).strip(),
                    "refresh_token": str(payload.get("refresh_token") or "").strip(),
                    "token_endpoint": token_ep,
                    "base_url": XAI_BASE_URL,
                    "source": "device_code",
                    "label": "xAI Grok",
                    "updated_at": _now_iso(),
                }
            err = str(payload.get("error") or "")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval = min(15, interval + 2)
                continue
            raise ValueError("ai_oauth_denied" if err == "access_denied" else "ai_oauth_failed")
        raise ValueError("ai_oauth_timeout")

    def _login_minimax(self, cancel_event: threading.Event, *, region: str = "global") -> dict[str, Any]:
        is_cn = region == "cn"
        portal = MINIMAX_CN_PORTAL if is_cn else MINIMAX_GLOBAL_PORTAL
        base_url = MINIMAX_CN_BASE if is_cn else MINIMAX_GLOBAL_BASE
        verifier, challenge = _pkce_pair()
        state = secrets.token_urlsafe(16)
        st, _, raw = _http_request(
            f"{portal}/oauth/code",
            method="POST",
            headers={"x-request-id": str(uuid.uuid4())},
            form_body={
                "response_type": "code",
                "client_id": MINIMAX_CLIENT_ID,
                "scope": MINIMAX_SCOPE,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            },
        )
        if st != 200:
            raise ValueError("ai_oauth_failed")
        data = _parse_json_bytes(raw)
        user_code = str(data.get("user_code") or "").strip()
        verify_url = str(data.get("verification_uri") or "").strip()
        if not user_code or not verify_url or data.get("state") != state:
            raise ValueError("ai_oauth_failed")
        interval = max(2.0, float(data.get("interval") or 2000) / 1000.0)
        self._update_flow(
            status="device_code",
            auth_url=verify_url,
            user_code=user_code,
            message=f"请在浏览器完成 MiniMax 登录并确认验证码 {user_code}",
        )
        try:
            webbrowser.open(verify_url)
        except Exception:
            pass
        deadline = time.monotonic() + 600.0
        while time.monotonic() < deadline and not cancel_event.is_set():
            cancel_event.wait(interval)
            if cancel_event.is_set():
                raise ValueError("ai_oauth_cancelled")
            pst, _, praw = _http_request(
                f"{portal}/oauth/token",
                method="POST",
                form_body={
                    "grant_type": MINIMAX_GRANT_TYPE,
                    "client_id": MINIMAX_CLIENT_ID,
                    "user_code": user_code,
                    "code_verifier": verifier,
                },
            )
            if pst != 200:
                raise ValueError("ai_oauth_failed")
            payload = _parse_json_bytes(praw)
            if payload.get("status") == "error":
                raise ValueError("ai_oauth_denied")
            if payload.get("status") == "success" and payload.get("access_token"):
                return {
                    "access_token": str(payload["access_token"]).strip(),
                    "refresh_token": str(payload.get("refresh_token") or "").strip(),
                    "portal_base_url": portal,
                    "base_url": base_url,
                    "region": "cn" if is_cn else "global",
                    "source": "device_code",
                    "label": f"MiniMax ({'国内' if is_cn else '国际'})",
                    "updated_at": _now_iso(),
                }
        raise ValueError("ai_oauth_timeout")

    def _refresh_if_needed(self, provider: str, record: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        """在令牌临期或收到 401 时平滑刷新，导入来源优先同步原工具新令牌避免单次 refresh_token 冲突。"""
        if provider == "openrouter_oauth":
            return record
        at = str(record.get("access_token") or "").strip()
        rt = str(record.get("refresh_token") or "").strip()

        need_refresh = force
        if not need_refresh:
            if provider in ("openai_oauth", "xai_oauth"):
                need_refresh = _jwt_expiring(at, 120)
            elif provider == "qwen_oauth":
                try:
                    exp_ms = int(record.get("expiry_date") or 0)
                    need_refresh = bool(exp_ms and (time.time() + 120) * 1000 >= exp_ms)
                except Exception:
                    need_refresh = False
        if not need_refresh:
            return record

        # 导入自本机工具的会话：先尝试重读对方是否已刷新（避免双端争用单次 refresh_token）
        if str(record.get("source") or "").startswith("imported_"):
            fresh_local = _read_local_import_record(provider)
            if fresh_local:
                endpoints = ("source", "base_url", "portal_base_url", "token_endpoint")
                if any(fresh_local.get(key) != record.get(key) for key in endpoints):
                    raise ValueError("ai_oauth_not_connected")
                new_at = fresh_local["access_token"]
                if new_at != at:
                    identity = _token_identity(at)
                    if not identity or _token_identity(new_at) != identity:
                        raise ValueError("ai_oauth_not_connected")
                    if not _jwt_expiring(new_at, 60):
                        self._set_provider_record(provider, fresh_local, expected=record)
                        return fresh_local

        if not rt:
            return record

        if provider == "openai_oauth":
            st, _, raw = _http_request(
                OPENAI_TOKEN_URL,
                method="POST",
                form_body={"grant_type": "refresh_token", "refresh_token": rt, "client_id": OPENAI_CLIENT_ID},
            )
            if st == 429:
                raise ValueError("ai_rate_limited")
            if st != 200:
                raise ValueError("ai_auth_failed")
            payload = _parse_json_bytes(raw)
            new_at = str(payload.get("access_token") or "").strip()
            if not new_at:
                raise ValueError("ai_auth_failed")
            updated = dict(record)
            updated["access_token"] = new_at
            if str(payload.get("refresh_token") or "").strip():
                updated["refresh_token"] = str(payload["refresh_token"]).strip()
            updated["updated_at"] = _now_iso()
            self._set_provider_record(provider, updated, expected=record)
            return updated

        if provider == "xai_oauth":
            token_ep = str(record.get("token_endpoint") or f"{XAI_ISSUER}/oauth2/token")
            st, _, raw = _http_request(
                token_ep,
                method="POST",
                form_body={"grant_type": "refresh_token", "refresh_token": rt, "client_id": XAI_CLIENT_ID},
            )
            if st != 200:
                raise ValueError("ai_auth_failed")
            payload = _parse_json_bytes(raw)
            new_at = str(payload.get("access_token") or "").strip()
            if not new_at:
                raise ValueError("ai_auth_failed")
            updated = dict(record)
            updated["access_token"] = new_at
            if str(payload.get("refresh_token") or "").strip():
                updated["refresh_token"] = str(payload["refresh_token"]).strip()
            updated["updated_at"] = _now_iso()
            self._set_provider_record(provider, updated, expected=record)
            return updated

        if provider == "qwen_oauth":
            st, _, raw = _http_request(
                QWEN_TOKEN_URL,
                method="POST",
                form_body={"grant_type": "refresh_token", "refresh_token": rt, "client_id": QWEN_CLIENT_ID},
            )
            if st != 200:
                raise ValueError("ai_auth_failed")
            payload = _parse_json_bytes(raw)
            new_at = str(payload.get("access_token") or "").strip()
            if not new_at:
                raise ValueError("ai_auth_failed")
            exp_s = int(payload.get("expires_in") or 21600)
            updated = dict(record)
            updated["access_token"] = new_at
            if str(payload.get("refresh_token") or "").strip():
                updated["refresh_token"] = str(payload["refresh_token"]).strip()
            updated["expiry_date"] = int(time.time() * 1000) + max(60, exp_s) * 1000
            updated["updated_at"] = _now_iso()
            self._set_provider_record(provider, updated, expected=record)
            return updated

        if provider == "minimax_oauth":
            portal = str(record.get("portal_base_url") or MINIMAX_GLOBAL_PORTAL)
            st, _, raw = _http_request(
                f"{portal}/oauth/token",
                method="POST",
                form_body={"grant_type": "refresh_token", "refresh_token": rt, "client_id": MINIMAX_CLIENT_ID},
            )
            if st != 200:
                raise ValueError("ai_auth_failed")
            payload = _parse_json_bytes(raw)
            new_at = str(payload.get("access_token") or "").strip()
            if not new_at:
                raise ValueError("ai_auth_failed")
            updated = dict(record)
            updated["access_token"] = new_at
            if str(payload.get("refresh_token") or "").strip():
                updated["refresh_token"] = str(payload["refresh_token"]).strip()
            updated["updated_at"] = _now_iso()
            self._set_provider_record(provider, updated, expected=record)
            return updated

        return record

    def _resolve_bearer(self, provider: str, *, retry_of: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
        rec = self._get_provider_record(provider)
        if not rec or (retry_of is not None and rec != retry_of):
            raise ValueError("ai_oauth_not_connected")
        rec = self._refresh_if_needed(provider, rec, force=retry_of is not None)
        token = str(rec.get("access_token") or rec.get("api_key") or "").strip()
        if not token:
            raise ValueError("ai_oauth_not_connected")
        return token, rec

    def _openai_codex_headers(self, token: str) -> dict[str, str]:
        headers = {
            "Authorization": "Bearer " + token,
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
            "originator": "codex_cli_rs",
            "User-Agent": "CampusKeep/6.8.0",
        }
        info = _openai_account_info(token)
        if info.get("account_id"):
            headers["ChatGPT-Account-ID"] = info["account_id"]
        if info.get("residency"):
            headers["x-openai-internal-codex-residency"] = info["residency"]
        return headers

    def _call_codex_responses(self, token: str, base_url: str, model: str,
                              system_prompt: str, user_prompt: str, timeout: float = 55.0,
                              reasoning_effort: str = "auto", service_tier: str = "default") -> str:
        url = base_url.rstrip("/") + "/responses"
        payload: dict[str, Any] = {
            "model": model,
            "instructions": system_prompt,
            "input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": user_prompt}]}],
            "store": False,
            "stream": True,
        }
        if reasoning_effort in ("none", "low", "medium", "high", "xhigh"):
            payload["reasoning"] = {"effort": reasoning_effort}
        if service_tier == "fast":
            payload["service_tier"] = "priority"
        has_optional = "reasoning" in payload or "service_tier" in payload
        return self._stream_codex_responses(token, url, payload, timeout=timeout, allow_fallback=has_optional)

    def _stream_codex_responses(self, token: str, url: str, payload: dict[str, Any],
                                timeout: float = 55.0, allow_fallback: bool = False) -> str:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._openai_codex_headers(token), method="POST")
        from rc_runtime import manual_network
        started = time.monotonic()
        deltas: list[str] = []
        completed_text = ""
        try:
            from platform_compat import safe_proxy_handler
            with manual_network(), urllib.request.build_opener(NoRedirect(), safe_proxy_handler(url)).open(req, timeout=timeout) as resp:
                total_bytes = 0
                for raw_line in resp:
                    total_bytes += len(raw_line)
                    if total_bytes > MAX_STREAM_BYTES:
                        raise ValueError("ai_response_too_large")
                    if time.monotonic() - started > timeout:
                        raise ValueError("ai_timeout")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    try:
                        ev = json.loads(chunk)
                    except Exception:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    etype = ev.get("type")
                    if etype == "response.output_text.delta" and isinstance(ev.get("delta"), str):
                        deltas.append(ev["delta"])
                    elif etype == "response.output_text.done" and isinstance(ev.get("text"), str) and not deltas:
                        completed_text = ev["text"]
                    elif etype == "response.output_item.done":
                        item = ev.get("item")
                        if isinstance(item, dict) and item.get("type") == "message":
                            for part in item.get("content") or []:
                                if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                                    if not deltas and not completed_text:
                                        completed_text = part["text"]
                    elif etype in ("response.failed", "error"):
                        raise ValueError("ai_generation_failed")
        except urllib.error.HTTPError as err:
            try:
                err.close()
            except Exception:
                pass
            if err.code == 400 and allow_fallback:
                # 若所选模型不支持 reasoning / service_tier 参数，自动剥离可选参数重试
                stripped = {k: v for k, v in payload.items() if k not in ("reasoning", "service_tier")}
                return self._stream_codex_responses(token, url, stripped, timeout=timeout, allow_fallback=False)
            code = {401: "ai_auth_failed", 403: "ai_auth_failed", 429: "ai_rate_limited",
                    400: "ai_invalid_request", 404: "ai_model_or_endpoint_unavailable"}.get(
                err.code, "ai_service_unavailable" if err.code >= 500 else "ai_connection_failed"
            )
            raise ValueError(code) from None
        except TimeoutError:
            raise ValueError("ai_timeout") from None
        except ValueError:
            raise
        except Exception:
            raise ValueError("ai_connection_failed") from None
        text = "".join(deltas).strip() or completed_text.strip()
        if not text:
            raise ValueError("ai_invalid_result")
        return text

    def _fetch_openai_models(self, token: str, base_url: str) -> list[str]:
        headers = self._openai_codex_headers(token)
        headers["Accept"] = "application/json"
        try:
            st, _, raw = _http_request(
                base_url.rstrip("/") + "/models?client_version=1.0.0",
                headers=headers,
                timeout=15.0,
            )
            if st == 200:
                parsed = _parse_json_bytes(raw)
                rows = parsed.get("models") or parsed.get("data") or []
                models = [
                    str(m.get("slug") or m.get("id")).strip()
                    for m in rows
                    if isinstance(m, dict) and str(m.get("slug") or m.get("id") or "").strip()
                ]
                return [m for m in models if m != "codex-auto-review"][:30]
        except Exception:
            pass
        return []

    def test_connection(self, provider: str, model: str = "", service_tier: str = "default") -> dict[str, Any]:
        meta = OAUTH_PROVIDERS.get(provider)
        if not meta:
            raise ValueError("ai_invalid_settings")
        token, rec = self._resolve_bearer(provider)
        base_url = str(rec.get("base_url") or meta["default_base_url"]).rstrip("/")
        use_model = model or rec.get("default_model") or meta["default_model"]

        if provider == "openai_oauth":
            live_models = self._fetch_openai_models(token, base_url)
            if not live_models:
                # 令牌可能刚过期，尝试刷新一次再拉模型目录
                token, rec = self._resolve_bearer(provider, retry_of=rec)
                live_models = self._fetch_openai_models(token, base_url)
            if live_models:
                updated = dict(rec, models=live_models, default_model=live_models[0])
                self._set_provider_record(provider, updated, expected=rec)
                rec = updated
                if use_model not in live_models:
                    use_model = live_models[0]
            # 连通测试固定采用低思考强度与 22 秒限时，避免推理模型因单次 ping 长时间等待
            try:
                reply = self._call_codex_responses(
                    token, base_url, use_model,
                    "Reply with exactly: OK", "ping", timeout=22.0,
                    reasoning_effort="low", service_tier=service_tier,
                )
            except ValueError as err:
                if str(err) == "ai_auth_failed":
                    token, rec = self._resolve_bearer(provider, retry_of=rec)
                    reply = self._call_codex_responses(
                        token, base_url, use_model,
                        "Reply with exactly: OK", "ping", timeout=22.0,
                        reasoning_effort="low", service_tier=service_tier,
                    )
                else:
                    raise
            if not reply:
                raise ValueError("ai_connection_failed")
            return {"models": live_models or list(meta["models"]), "model": use_model}

        # 标准 OpenAI 兼容端点验证 /models
        st, _, raw = _http_request(
            base_url + "/models",
            headers={"Authorization": "Bearer " + token},
            timeout=20.0,
        )
        if st == 401:
            token, rec = self._resolve_bearer(provider, retry_of=rec)
            st, _, raw = _http_request(
                base_url + "/models",
                headers={"Authorization": "Bearer " + token},
                timeout=20.0,
            )
        if st == 429:
            raise ValueError("ai_rate_limited")
        if st in (401, 403):
            raise ValueError("ai_auth_failed")
        if st != 200:
            raise ValueError("ai_connection_failed")
        parsed = _parse_json_bytes(raw)
        data = parsed.get("data") if isinstance(parsed.get("data"), list) else []
        models = [str(r["id"]) for r in data if isinstance(r, dict) and isinstance(r.get("id"), str)][:80]
        return {"models": models or list(meta["models"]), "model": use_model}

    def complete_json(self, provider: str, model: str, system_prompt: str, user_prompt: str,
                      reasoning_effort: str = "auto", service_tier: str = "default") -> dict[str, Any]:
        meta = OAUTH_PROVIDERS.get(provider)
        if not meta:
            raise ValueError("ai_invalid_settings")
        token, rec = self._resolve_bearer(provider)
        base_url = str(rec.get("base_url") or meta["default_base_url"]).rstrip("/")
        use_model = model or meta["default_model"]

        if provider == "openai_oauth":
            try:
                text = self._call_codex_responses(
                    token, base_url, use_model, system_prompt, user_prompt,
                    reasoning_effort=reasoning_effort, service_tier=service_tier,
                )
            except ValueError as err:
                if str(err) == "ai_auth_failed":
                    token, rec = self._resolve_bearer(provider, retry_of=rec)
                    text = self._call_codex_responses(
                        token, base_url, use_model, system_prompt, user_prompt,
                        reasoning_effort=reasoning_effort, service_tier=service_tier,
                    )
                elif str(err) in ("ai_invalid_request", "ai_model_or_endpoint_unavailable"):
                    live_models = self._fetch_openai_models(token, base_url)
                    if live_models and use_model not in live_models:
                        use_model = live_models[0]
                        updated = dict(rec, models=live_models, default_model=use_model)
                        self._set_provider_record(provider, updated, expected=rec)
                        text = self._call_codex_responses(
                            token, base_url, use_model, system_prompt, user_prompt,
                            reasoning_effort=reasoning_effort, service_tier=service_tier,
                        )
                    else:
                        raise
                else:
                    raise
            try:
                result = parse_model_json(text, {})
            except ValueError:
                raise ValueError("ai_invalid_result") from None
            if not isinstance(result, dict) or not result:
                raise ValueError("ai_invalid_result")
            return result

        # 标准 OpenAI 兼容 /chat/completions
        from ai_organizer import request_json, parse_completion
        cfg = {"base_url": base_url, "model": use_model}
        payload: dict[str, Any] = {
            "model": use_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": 4000,
        }
        if reasoning_effort in ("none", "low", "medium", "high", "xhigh"):
            payload["reasoning_effort"] = reasoning_effort
        if service_tier == "fast":
            payload["service_tier"] = "priority"
        try:
            raw = request_json(cfg, "/chat/completions", token, payload)
        except ValueError as err:
            if str(err) == "ai_auth_failed":
                token, rec = self._resolve_bearer(provider, retry_of=rec)
                raw = request_json(cfg, "/chat/completions", token, payload)
            elif str(err) == "ai_invalid_request" and ("reasoning_effort" in payload or "service_tier" in payload):
                payload.pop("reasoning_effort", None)
                payload.pop("service_tier", None)
                raw = request_json(cfg, "/chat/completions", token, payload)
            else:
                raise
        return parse_completion(raw)
