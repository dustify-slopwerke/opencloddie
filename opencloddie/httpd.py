"""HTTP listeners.

Two listeners share one process and one database:

* web  - internal only; nginx + Authelia add `Remote-User`.  Serves the UI,
         account management, and browser terminal WebSockets.
* api  - public, API-key authenticated; serves the Anthropic-compatible
         gateway, the CLI session API, and the agent WebSocket.

The agent connections live in this process, so the web listener can bridge a
browser terminal straight to a client's tmux-backed session.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import re
import socket
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .auth import ApiIdentity, AuthError, WebIdentity, api_identity, web_identity
from .chat import ChatBroker, ChatError
from .config import APP_NAME
from .crypto import decrypt_secret, encrypt_secret
from .db import MailboxFull
from .gateway import Gateway, GatewayError, error_body
from .messages import SendLimiter, clean_body, public_message, resolve_session
from .metrics import Metrics, process_snapshot
from .models import context_tokens_for, model_ids, normalize_model
from .sessions import SESSION_ID_RE, AgentHub, AgentUnavailable
from .util import (
    human_age,
    iso,
    json_dumps,
    mask_secret,
    redact_query,
)
from .websocket import OP_BINARY, OP_TEXT, WSClosed, WebSocket, WebSocketError, accept_key

log = logging.getLogger("opencloddie.http")
access_log = logging.getLogger("opencloddie.access")

VERSION = __version__
MAX_BODY = 32 * 1024 * 1024
MAX_MACRO_NAME = 64
MAX_MACRO_BODY = 20_000
MAX_MACROS_PER_USER = 100
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
}
SAFE_STATIC = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+$")


def _empty_key_metrics(key_id: str) -> dict[str, Any]:
    return {
        "id": key_id,
        "name": "",
        "user": "",
        "model": "",
        "requests": 0,
        "errors": 0,
        "rate_limited": 0,
        "bytes_in": 0,
        "bytes_out": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "last_used_at": None,
    }


class App:
    def __init__(self, cfg: dict[str, Any]):
        from .db import Database

        self.cfg = cfg
        self.db = Database(cfg["database"]["path"], cfg["secrets"]["master"])
        self.db.mark_all_sessions_offline()
        self.db.purge_offline_sessions(90)
        self.started_at = time.time()
        metrics_cfg = cfg.get("metrics") or {}
        self.metrics = Metrics(
            started_at=self.started_at,
            sample_seconds=int(metrics_cfg.get("sample_seconds") or 60),
            retention_days=int(metrics_cfg.get("retention_days") or 7),
            admin_groups=list(metrics_cfg.get("admin_groups") or ["god"]),
        )
        self.db.purge_metrics(self.metrics.retention_cutoff())
        self._metrics_lock = threading.Lock()
        self.gateway = Gateway(cfg, self.db, self.metrics)
        self.hub = AgentHub(self)
        self.chat = ChatBroker(self)
        messages_cfg = cfg.get("messages") or {}
        self.messages_cfg = messages_cfg
        self.messages_enabled = bool(messages_cfg.get("enabled", True))
        self.message_limiter = SendLimiter(
            int(messages_cfg.get("rate_limit_per_minute") or 0)
        )
        self._messages_purge_lock = threading.Lock()
        self._last_messages_purge = time.time()
        if self.messages_enabled:
            self.db.purge_messages(int(messages_cfg.get("retention_days") or 30))
        self.web_root = Path(__file__).resolve().parent / "web"
        package_client = Path(__file__).resolve().parent / "client" / "opencloddie"
        repo_client = Path(__file__).resolve().parent.parent / "bin" / "opencloddie"
        self.client_script = package_client if package_client.is_file() else repo_client
        self.models = cfg["gateway"]["models"]
        self.model_ids = model_ids(self.models)
        self.default_model = cfg["gateway"]["default_model"]

    def public_urls(self, headers: Any) -> dict[str, str]:
        web = str(self.cfg["server"].get("public_web_url") or "").rstrip("/")
        api = str(self.cfg["server"].get("public_api_url") or "").rstrip("/")
        proto = headers.get("X-Forwarded-Proto") or "http"
        host = headers.get("Host") or "localhost"
        hostname = urlsplit(f"//{host}").hostname or "localhost"
        if self.cfg["server"].get("behind_proxy", False):
            base = f"{proto}://{host}"
            return {"web": web or base, "api": api or base}
        # Local/split-port mode: derive each listener's own origin.
        return {
            "web": web or f"http://{hostname}:{self.cfg['server']['web_port']}",
            "api": api or f"http://{hostname}:{self.cfg['server']['api_port']}",
        }

    def user_public(self, user: dict[str, Any]) -> dict[str, Any]:
        return {
            "username": user["username"],
            "name": user.get("name") or user["username"],
            "email": user.get("email") or "",
            "groups": json.loads(user.get("groups") or "[]"),
            "default_model": normalize_model(
                self.models, user.get("default_model"), self.default_model
            ),
        }

    def is_metrics_admin(self, identity: WebIdentity) -> bool:
        groups = set(identity.groups)
        return any(group in groups for group in self.metrics.admin_groups)

    def metrics_tick(self, force: bool = False) -> None:
        """Flush live counters and one instance sample into SQLite if due."""
        now = time.time()
        with self._metrics_lock:
            if not force and not self.metrics.flush_due(now):
                return
            rows = self.metrics.pending()
            bucket = int(now // 60 * 60)
            if rows:
                self.db.add_usage_rows(bucket, rows)
            counts = self.db.instance_counts()
            hub = self.hub.stats()
            proc = process_snapshot(
                started_at=self.started_at, db_path=self.cfg["database"]["path"]
            )
            cpu = proc.get("cpu") or {}
            self.db.add_instance_sample(
                bucket,
                {
                    "sessions_online": counts["sessions_online"],
                    "sessions_total": counts["sessions_total"],
                    "agents": hub.get("agents", 0),
                    "viewers": hub.get("viewers", 0),
                    "rss_bytes": (proc.get("memory") or {}).get("rss_bytes"),
                    "cpu_seconds": round(
                        float(cpu.get("user_seconds") or 0)
                        + float(cpu.get("system_seconds") or 0),
                        3,
                    ),
                    "threads": proc.get("threads"),
                    "db_bytes": (proc.get("database") or {}).get("size_bytes"),
                },
            )
            self.metrics.mark_flushed(now)
            if self.metrics.purge_due(now):
                self.db.purge_metrics(self.metrics.retention_cutoff(now))
                self.metrics.mark_purged(now)

    def messages_purge_tick(self, force: bool = False) -> None:
        if not self.messages_enabled:
            return
        now = time.time()
        with self._messages_purge_lock:
            if not force and now - self._last_messages_purge < 3600:
                return
            self._last_messages_purge = now
        try:
            self.db.purge_messages(int(self.messages_cfg.get("retention_days") or 30))
        except Exception:  # noqa: BLE001 - retention is best-effort
            log.exception("message purge failed")


class OpenCloddieHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def __init__(self, address: tuple[str, int], app: App, mode: str):
        self.app = app
        self.mode = mode
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"{APP_NAME}/{VERSION}"
    sys_version = ""
    timeout = 300  # keep-alive idle timeout

    # ------------------------------------------------------------- plumbing
    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    @property
    def mode(self) -> str:
        return self.server.mode  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        try:
            message = redact_query(fmt % args)
        except Exception:  # noqa: BLE001
            message = str(fmt)
        access_log.info("%s %s", self.client_address[0], message)

    def handle_one_request(self) -> None:
        self._response_started = False
        try:
            super().handle_one_request()
        except (ConnectionResetError, BrokenPipeError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            self.close_connection = True
            log.exception("unhandled error while serving request")

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # -------------------------------------------------------------- helpers
    def _path_query(self) -> tuple[str, str]:
        parts = urlsplit(self.path)
        return parts.path, parts.query

    def _query(self) -> dict[str, list[str]]:
        return parse_qs(urlsplit(self.path).query, keep_blank_values=True)

    def _read_body(self, limit: int = MAX_BODY) -> bytes:
        transfer = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in transfer:
            return self._read_chunked(limit)
        raw_length = self.headers.get("Content-Length")
        if not raw_length:
            return b""
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise AuthError(400, "invalid Content-Length", "invalid_request_error") from exc
        if length < 0 or length > limit:
            raise AuthError(413, "request body too large", "invalid_request_error")
        data = self.rfile.read(length)
        if len(data) != length:
            raise AuthError(400, "incomplete request body", "invalid_request_error")
        return data

    def _read_chunked(self, limit: int) -> bytes:
        data = bytearray()
        while True:
            line = self.rfile.readline(65536)
            if not line:
                break
            try:
                size = int(line.split(b";", 1)[0].strip() or b"0", 16)
            except ValueError as exc:
                raise AuthError(400, "invalid chunked encoding") from exc
            if size == 0:
                while True:
                    trailer = self.rfile.readline(65536)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                break
            if len(data) + size > limit:
                raise AuthError(413, "request body too large")
            data += self.rfile.read(size)
            self.rfile.read(2)
        return bytes(data)

    def _json_body(self, limit: int = MAX_BODY) -> dict[str, Any]:
        raw = self._read_body(limit)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AuthError(400, "request body must be valid JSON", "invalid_request_error") from exc
        if not isinstance(parsed, dict):
            raise AuthError(400, "request body must be a JSON object", "invalid_request_error")
        return parsed

    def _common_headers(self, *, html: bool = False, cache: str = "no-store") -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", cache)
        if html:
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self' ws: wss:; font-src 'self' data:; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            )

    def _send_json(
        self,
        status: int,
        obj: Any,
        *,
        headers: dict[str, str] | None = None,
        html: bool = False,
    ) -> None:
        body = json_dumps(obj)
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._common_headers(html=html)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _send_api_error(
        self,
        status: int,
        message: str,
        error_type: str = "api_error",
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        error: dict[str, Any] = {"message": message, "type": error_type}
        if extra:
            error.update(extra)
        self._send_json(status, {"ok": False, "error": error}, headers=headers)

    def _send_anthropic_error(
        self, status: int, message: str, error_type: str = "api_error", headers: dict[str, str] | None = None
    ) -> None:
        body = error_body(message, error_type)
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._common_headers()
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _send_html(self, status: int, html: str) -> None:
        body = html.encode("utf-8")
        self._response_started = True
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self._common_headers(html=True)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    # -------------------------------------------------------------- routing
    def _dispatch(self, method: str) -> None:
        try:
            if self.mode == "api":
                self._dispatch_api(method)
            else:
                self._dispatch_web(method)
        except ChatError as exc:
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            self._send_api_error(exc.status, exc.message, exc.code)
        except AuthError as exc:
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            path, _ = self._path_query()
            if self.mode == "web" and path in ("", "/", "/index.html"):
                return self._send_html(
                    exc.status,
                    _auth_page(exc.message, self.app.cfg["web"].get("auth_portal_url") or ""),
                )
            if self._is_gateway_path():
                self._send_anthropic_error(
                    exc.status, exc.message, exc.error_type, headers=exc.headers
                )
            else:
                self._send_api_error(
                    exc.status,
                    exc.message,
                    exc.error_type,
                    headers=exc.headers,
                    extra=exc.extra,
                )
        except GatewayError as exc:
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            self._send_anthropic_error(exc.status, exc.message, exc.error_type, headers=exc.headers)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:  # noqa: BLE001
            log.error("request failed: %s", traceback.format_exc())
            if getattr(self, "_response_started", False):
                self.close_connection = True
                return
            try:
                self._send_api_error(500, "internal server error")
            except Exception:  # noqa: BLE001
                self.close_connection = True

    def _is_gateway_path(self) -> bool:
        path, _ = self._path_query()
        return path.startswith("/v1/") or path.startswith("/gateway/")

    # ------------------------------------------------------------- web mode
    def _dispatch_web(self, method: str) -> None:
        path, _ = self._path_query()

        if path == "/healthz":
            return self._send_json(200, {"ok": True, "version": VERSION, "mode": "web"})

        if path.startswith("/api/"):
            identity = web_identity(self, self.app)
            if method not in ("GET", "HEAD", "OPTIONS"):
                self._check_csrf()
            return self._route_web_api(method, path, identity)

        # The shell page requires authentication; static assets do not (nginx
        # already gates everything on this listener).
        if path in ("/", "/index.html"):
            web_identity(self, self.app)
            return self._serve_static("index.html", head=method == "HEAD")

        if path.startswith("/vendor/") or path in (
            "/app.js",
            "/stats.js",
            "/chat.js",
            "/chat-render.js",
            "/subagents.js",
            "/chat.css",
            "/style.css",
            "/favicon.svg",
            "/manifest.webmanifest",
        ):
            rel = path.lstrip("/")
            return self._serve_static(rel, head=method == "HEAD")

        if path == "/install/opencloddie":
            return self._serve_client_script()

        return self._send_api_error(404, "not found", "not_found")

    def _check_csrf(self) -> None:
        """State-changing web calls must come from our own UI.

        Authelia uses a cookie, so a cross-site request could otherwise carry a
        valid identity.  Requiring a custom header forces a CORS preflight that
        this server never approves, and Origin/Sec-Fetch checks catch the rest.
        """
        if (self.headers.get("X-OpenCloddie-Client") or "") != "web":
            raise AuthError(403, "missing X-OpenCloddie-Client header", "forbidden")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site and fetch_site not in ("same-origin", "none"):
            raise AuthError(403, "cross-site request rejected", "forbidden")
        origin = self.headers.get("Origin")
        if origin:
            host = self.headers.get("Host") or ""
            if urlsplit(origin).hostname != urlsplit(f"//{host}").hostname:
                raise AuthError(403, "cross-origin request rejected", "forbidden")

    def _require_messages(self) -> None:
        if not self.app.messages_enabled:
            raise AuthError(403, "session messaging is disabled", "messages_disabled")

    def _route_web_api(self, method: str, path: str, identity: WebIdentity) -> None:
        app = self.app
        user = app.db.user_by_id(identity.user_id) or identity.user

        if path == "/api/me" and method in ("GET", "HEAD"):
            urls = app.public_urls(self.headers)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "user": app.user_public(user),
                    "opencode_key_set": bool(user.get("opencode_key_enc")),
                    "opencode_key_hint": user.get("opencode_key_hint") or "",
                    "models": app.models,
                    "default_model": normalize_model(
                        app.models, user.get("default_model"), app.default_model
                    ),
                    "messages_enabled": app.messages_enabled,
                    "features": {"chat": bool(app.chat.enabled)},
                    "chat": {
                        "max_image_bytes": app.chat.max_image_bytes,
                        "max_input_images": app.chat.max_input_images,
                        "max_inline_event_image_bytes": app.chat.max_inline_event_image_bytes,
                        "permission_mode": (app.cfg.get("chat") or {}).get(
                            "permission_mode", ""
                        ),
                    },
                    "urls": urls,
                    "install": {
                        "command": (
                            f"curl -fsSL {urls['api']}/install/opencloddie "
                            "-o ~/.local/bin/opencloddie && chmod +x ~/.local/bin/opencloddie"
                        ),
                        "login": (
                            f"opencloddie login --server {urls['api']} --api-key <your-key>"
                        ),
                    },
                },
            )

        if path == "/api/models" and method in ("GET", "HEAD"):
            return self._send_json(200, {"ok": True, "models": app.models})

        if path == "/api/stats" and method in ("GET", "HEAD"):
            stats = app.db.stats(identity.user_id)
            stats.update(app.hub.stats())
            return self._send_json(200, {"ok": True, "stats": stats})

        if path == "/api/system" and method in ("GET", "HEAD"):
            urls = app.public_urls(self.headers)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "version": VERSION,
                    "uptime_seconds": int(time.time() - app.started_at),
                    "urls": urls,
                    "models": app.models,
                    "gateway": {
                        "upstream": app.cfg["gateway"]["upstream"],
                        "auth_style": app.cfg["gateway"]["auth_style"],
                    },
                    "hub": app.hub.stats(),
                },
            )

        if path == "/api/metrics" and method in ("GET", "HEAD"):
            return self._send_json(200, self._metrics_payload(identity))

        if path == "/api/opencode-key":
            if method in ("PUT", "POST"):
                body = self._json_body()
                key = str(body.get("key") or "").strip()
                if not key:
                    raise AuthError(400, "OpenCode key is required", "invalid_request_error")
                if len(key) > 512:
                    raise AuthError(400, "OpenCode key is too long", "invalid_request_error")
                encrypted = encrypt_secret(key, app.cfg["secrets"]["master"])
                app.db.set_opencode_key(identity.user_id, encrypted, mask_secret(key, 4))
                return self._send_json(200, {"ok": True, "opencode_key_hint": mask_secret(key, 4)})
            if method == "DELETE":
                app.db.clear_opencode_key(identity.user_id)
                return self._send_json(200, {"ok": True})
            raise AuthError(405, "method not allowed")

        if path == "/api/opencode-key/test" and method == "POST":
            body = self._json_body()
            key = str(body.get("key") or "").strip()
            if not key:
                encrypted = app.db.user_secret(identity.user_id)
                if not encrypted:
                    raise AuthError(400, "no OpenCode key configured", "invalid_request_error")
                try:
                    key = decrypt_secret(encrypted, app.cfg["secrets"]["master"])
                except ValueError as exc:
                    raise AuthError(400, "stored key cannot be decrypted; re-save it") from exc
            model = normalize_model(
                app.models, user.get("default_model"), app.default_model
            )
            result = app.gateway.test_opencode_key(key, model)
            return self._send_json(200, {"ok": bool(result["ok"]), "result": result})

        if path == "/api/usage" and method in ("GET", "HEAD"):
            encrypted = app.db.user_secret(identity.user_id)
            if not encrypted:
                return self._send_json(200, {"ok": True, "usage": None, "reason": "no_key"})
            try:
                key = decrypt_secret(encrypted, app.cfg["secrets"]["master"])
            except ValueError:
                return self._send_json(
                    200, {"ok": False, "usage": None, "reason": "key_unreadable"}
                )
            try:
                usage = app.gateway.usage(key)
            except GatewayError as exc:
                return self._send_json(
                    200,
                    {"ok": False, "usage": None, "reason": "upstream_error", "error": exc.message},
                )
            return self._send_json(200, {"ok": True, "usage": usage})

        if path == "/api/settings" and method in ("PUT", "POST"):
            body = self._json_body()
            model = normalize_model(app.models, body.get("default_model"), app.default_model)
            app.db.set_default_model(identity.user_id, model)
            return self._send_json(200, {"ok": True, "default_model": model})

        if path == "/api/macros":
            if method in ("GET", "HEAD"):
                macros = [
                    self._public_macro(row)
                    for row in app.db.list_chat_macros(identity.user_id)
                ]
                return self._send_json(200, {"ok": True, "macros": macros})
            if method == "POST":
                body = self._json_body(limit=MAX_MACRO_BODY * 4 + 4096)
                name, text = self._macro_fields(body)
                taken = {
                    row["name"].casefold()
                    for row in app.db.list_chat_macros(identity.user_id)
                }
                if name.casefold() in taken:
                    raise AuthError(
                        409, "a macro with that name already exists", "name_taken"
                    )
                if app.db.count_chat_macros(identity.user_id) >= MAX_MACROS_PER_USER:
                    raise AuthError(
                        400,
                        f"at most {MAX_MACROS_PER_USER} macros are allowed",
                        "invalid_request_error",
                    )
                row = app.db.create_chat_macro(identity.user_id, name, text)
                return self._send_json(
                    201, {"ok": True, "macro": self._public_macro(row)}
                )
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(r"/api/macros/([A-Za-z0-9_-]+)", path)
        if match:
            macro_id = match.group(1)
            row = app.db.get_chat_macro(identity.user_id, macro_id)
            if row is None:
                raise AuthError(404, "macro not found", "not_found")
            if method in ("PATCH", "PUT"):
                body = self._json_body(limit=MAX_MACRO_BODY * 4 + 4096)
                name, text = self._macro_fields(body)
                taken = {
                    other["name"].casefold()
                    for other in app.db.list_chat_macros(identity.user_id)
                    if other["id"] != macro_id
                }
                if name.casefold() in taken:
                    raise AuthError(
                        409, "a macro with that name already exists", "name_taken"
                    )
                row = app.db.update_chat_macro(
                    identity.user_id, macro_id, name=name, body=text
                )
                if row is None:
                    raise AuthError(404, "macro not found", "not_found")
                return self._send_json(
                    200, {"ok": True, "macro": self._public_macro(row)}
                )
            if method == "DELETE":
                if not app.db.delete_chat_macro(identity.user_id, macro_id):
                    raise AuthError(404, "macro not found", "not_found")
                return self._send_json(200, {"ok": True})
            raise AuthError(405, "method not allowed")

        if path == "/api/keys":
            if method in ("GET", "HEAD"):
                keys = [self._public_key(k) for k in app.db.list_api_keys(identity.user_id)]
                return self._send_json(200, {"ok": True, "keys": keys})
            if method == "POST":
                body = self._json_body()
                name = str(body.get("name") or "CLI key").strip()[:80] or "CLI key"
                model = normalize_model(
                    app.models,
                    body.get("model"),
                    normalize_model(app.models, user.get("default_model"), app.default_model),
                )
                row, token = app.db.create_api_key(identity.user_id, name, model)
                data = self._public_key(row)
                data["token"] = token
                return self._send_json(
                    201,
                    {
                        "ok": True,
                        "key": data,
                        "notice": "Copy this key now; it is never shown again.",
                    },
                )
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(r"/api/keys/([A-Za-z0-9_-]+)", path)
        if match:
            key_id = match.group(1)
            if method == "PATCH":
                body = self._json_body()
                name = body.get("name")
                model = body.get("model")
                if name is not None:
                    name = str(name).strip()[:80]
                if model is not None:
                    model = normalize_model(app.models, str(model), app.default_model)
                revoked = body.get("revoked")
                row = app.db.update_api_key(
                    identity.user_id,
                    key_id,
                    name=name,
                    model=model,
                    revoked=bool(revoked) if revoked is not None else None,
                )
                if not row:
                    raise AuthError(404, "key not found", "not_found")
                return self._send_json(200, {"ok": True, "key": self._public_key(row)})
            if method == "DELETE":
                if not app.db.delete_api_key(identity.user_id, key_id):
                    raise AuthError(404, "key not found", "not_found")
                return self._send_json(200, {"ok": True})
            raise AuthError(405, "method not allowed")

        if path == "/api/sessions" and method in ("GET", "HEAD"):
            unread = app.db.unread_counts(identity.user_id)
            sessions = [
                self._public_session(s, unread=unread.get(s["id"], 0))
                for s in app.db.list_sessions(identity.user_id)
            ]
            return self._send_json(
                200,
                {
                    "ok": True,
                    "sessions": sessions,
                    "unread_total": sum(unread.values()),
                },
            )

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)", path)
        if match:
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            if method == "DELETE":
                app.chat.session_removed(session_id)
                app.hub.close_session(session_id, kill=True)
                app.db.delete_session(session_id, identity.user_id)
                return self._send_json(200, {"ok": True})
            if method in ("GET", "HEAD"):
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "session": self._public_session(
                            session,
                            unread=app.db.count_unread(identity.user_id, session_id),
                        ),
                    },
                )
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)/ws", path)
        if match:
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            return self._web_terminal_ws(session)

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)/chat/ws", path)
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            return self._web_chat_ws(session)

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)/chat", path)
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if method in ("GET", "HEAD"):
                query = self._query()
                limit = _int_param(query, "limit", 200)
                after = _int_param(query, "after_seq", 0, minimum=0)
                before = _int_param(query, "before_seq", 0, minimum=0)
                if after:
                    events = app.db.chat_events_after(session_id, after, limit)
                elif before:
                    events = app.db.chat_events_before(session_id, before, limit)
                else:
                    events = app.db.latest_chat_events(session_id, limit)
                state = app.chat.public_state(session_id, identity.user_id)
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "chat": state,
                        "events": [app.chat.public_event(row) for row in events],
                        "pending": [
                            app.chat.public_permission(row)
                            for row in app.db.chat_permissions_pending(session_id)
                        ],
                        "checkpoints": [
                            {
                                "uuid": row.get("checkpoint_uuid"),
                                "event_seq": int(row.get("event_seq") or 0),
                            }
                            for row in app.db.chat_checkpoints(session_id)
                        ],
                        "last_seq": state["last_seq"],
                        "has_more": bool(
                            events
                            and app.db.chat_events_exist_before(
                                session_id, int(events[0]["seq"])
                            )
                        ),
                    },
                )
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_-]+)/chat/subagents", path
        )
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if method not in ("GET", "HEAD"):
                raise AuthError(405, "method not allowed")
            data = app.chat.list_subagents(session_id, identity.user_id)
            return self._send_json(200, {"ok": True, **data})

        match = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_-]+)/chat/subagents/([^/]+)", path
        )
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if method not in ("GET", "HEAD"):
                raise AuthError(405, "method not allowed")
            query = self._query()
            limit = _int_param(query, "limit", 200)
            before = _int_param(query, "before_seq", 0, minimum=0)
            data = app.chat.subagent_detail(
                session_id,
                identity.user_id,
                unquote(match.group(2)),
                before_seq=before,
                limit=limit,
            )
            return self._send_json(200, {"ok": True, **data})

        match = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_-]+)/chat/search", path
        )
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if method not in ("GET", "HEAD"):
                raise AuthError(405, "method not allowed")
            query = self._query()
            text = (query.get("q") or [""])[0].strip()
            if not text:
                raise ChatError(400, "q is required", "invalid")
            limit = _int_param(query, "limit", 50)
            rows, has_more = app.db.search_chat_events(session_id, text, limit)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "query": text,
                    "events": [app.chat.public_event(row) for row in rows],
                    "has_more": bool(has_more),
                },
            )

        match = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_-]+)/chat/(input|interrupt|mode|read|history|config|rewind)",
            path,
        )
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id, action = match.group(1), match.group(2)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if action == "history" and method == "DELETE":
                deleted = app.chat.delete_history(session_id, identity.user_id)
                return self._send_json(200, {"ok": True, "deleted": deleted})
            if method not in ("POST", "PUT"):
                raise AuthError(405, "method not allowed")
            body = self._json_body()
            if action == "input":
                result = app.chat.send_input(
                    session_id,
                    identity.user_id,
                    body.get("content", ""),
                    str(body.get("client_msg_id") or ""),
                )
                return self._send_json(200, {"ok": True, **result})
            if action == "interrupt":
                app.chat.interrupt(session_id, identity.user_id)
                return self._send_json(200, {"ok": True})
            if action == "mode":
                app.chat.request_mode(
                    session_id,
                    identity.user_id,
                    str(body.get("mode") or "chat"),
                    force=bool(body.get("force")),
                )
                return self._send_json(202, {"ok": True})
            if action == "read":
                app.chat.mark_read(
                    session_id, identity.user_id, int(body.get("last_seq") or 0)
                )
                return self._send_json(200, {"ok": True})
            if action == "config":
                app.chat.request_config(
                    session_id,
                    identity.user_id,
                    permission_mode=body.get("permission_mode"),
                    model=body.get("model"),
                    force=bool(body.get("force")),
                )
                return self._send_json(202, {"ok": True})
            if action == "rewind":
                app.chat.request_rewind(
                    session_id,
                    identity.user_id,
                    str(body.get("checkpoint_uuid") or ""),
                    force=bool(body.get("force")),
                )
                return self._send_json(202, {"ok": True})
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_-]+)/chat/permissions/([A-Za-z0-9_-]+)", path
        )
        if match:
            if not app.chat.enabled:
                raise AuthError(404, "chat is disabled", "chat_disabled")
            session_id, permission_id = match.group(1), match.group(2)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            self._require_chat_client(session)
            if method not in ("POST", "PUT"):
                raise AuthError(405, "method not allowed")
            body = self._json_body()
            result = app.chat.decide_permission(
                session_id, identity.user_id, permission_id, body
            )
            return self._send_json(200, {"ok": True, **result})

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)/messages", path)
        if match:
            self._require_messages()
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            if method in ("GET", "HEAD"):
                query = self._query()
                peer = (query.get("peer") or [""])[0].strip()
                if peer:
                    peer_row = app.db.get_session(peer)
                    if not peer_row or peer_row["user_id"] != identity.user_id:
                        raise AuthError(404, "peer session not found", "not_found")
                limit = _int_param(query, "limit", 50)
                rows = app.db.list_conversation(
                    identity.user_id, session_id, peer, limit=limit
                )
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "messages": [public_message(row) for row in rows],
                        "unread": app.db.count_unread(identity.user_id, session_id),
                    },
                )
            if method == "POST":
                max_body = int(app.messages_cfg.get("max_body_bytes") or 65536)
                body = self._json_body(limit=min(MAX_BODY, max_body + 4096))
                text = clean_body(body.get("body"), max_body)
                app.message_limiter.check(identity.user_id)
                try:
                    row = app.db.add_message(
                        user_id=identity.user_id,
                        to_session_id=session_id,
                        body=text,
                        from_name=identity.name or identity.username,
                        to_name=session.get("name") or "",
                        max_unread=int(
                            app.messages_cfg.get("max_unread_per_session") or 0
                        ),
                    )
                except LookupError as exc:
                    raise AuthError(404, "session not found", "not_found") from exc
                except MailboxFull as exc:
                    raise AuthError(
                        409, "the recipient mailbox is full", "mailbox_full"
                    ) from exc
                return self._send_json(
                    201,
                    {
                        "ok": True,
                        "message": public_message(row),
                        "unread": app.db.count_unread(identity.user_id, session_id),
                    },
                )
            raise AuthError(405, "method not allowed")

        match = re.fullmatch(r"/api/sessions/([A-Za-z0-9_-]+)/messages/read", path)
        if match:
            self._require_messages()
            if method != "POST":
                raise AuthError(405, "method not allowed")
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            body = self._json_body()
            ids = body.get("ids")
            if not isinstance(ids, list):
                raise AuthError(400, "ids must be a list", "invalid_request")
            marked = app.db.mark_messages_read(identity.user_id, session_id, ids)
            return self._send_json(200, {"ok": True, "marked": marked})

        raise AuthError(404, "not found", "not_found")

    def _metrics_payload(self, identity: WebIdentity) -> dict[str, Any]:
        app = self.app
        app.metrics_tick()
        admin = app.is_metrics_admin(identity)
        scope_user = None if admin else identity.user_id

        windows = {3600: 60, 21600: 300, 86400: 900, 604800: 3600}
        try:
            requested = int((self._query().get("window") or ["3600"])[0])
        except (TypeError, ValueError):
            requested = 3600
        max_window = app.metrics.retention_days * 86400
        allowed = [value for value in windows if value <= max_window] or [3600]
        window = requested if requested in allowed else (3600 if 3600 in allowed else max(allowed))
        step = windows[window]
        now = time.time()
        since = int(now) - window

        counts = app.db.instance_counts()
        hub_stats = app.hub.stats()
        process = process_snapshot(
            started_at=app.started_at, db_path=app.cfg["database"]["path"]
        )
        process["version"] = VERSION
        gateway = app.metrics.snapshot(scope_user)
        gateway["rate_limit"] = {
            "limit_per_minute": int(app.cfg["gateway"].get("rate_limit_per_minute") or 0),
            "window_seconds": 60,
        }

        live_keys = {row["id"]: row for row in gateway["by_key"]}
        key_rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for key in app.db.list_api_keys_scoped(scope_user):
            row = live_keys.get(key["id"]) or _empty_key_metrics(key["id"])
            row.update(
                {
                    "name": key["name"],
                    "user": key.get("username") or "",
                    "prefix": key["prefix"],
                    "model": key["model"],
                    "revoked": bool(key.get("revoked_at")),
                    "created_at": key.get("created_at"),
                    "last_used_at": key.get("last_used_at") or row.get("last_used_at"),
                }
            )
            key_rows.append(row)
            seen.add(key["id"])
        for key_id, row in live_keys.items():
            if key_id not in seen:
                key_rows.append(row)
        rates = app.gateway.rate_snapshot({row["id"] for row in key_rows})
        for row in key_rows:
            row["rate"] = rates.get(row["id"]) or {
                "used": 0,
                "limit": 0,
                "remaining": 0,
                "reset_in_seconds": 0,
            }
        key_rows.sort(key=lambda row: (-row["requests"], row["name"]))
        gateway["by_key"] = key_rows

        hub_items = {item["session_id"]: item for item in app.hub.snapshot(scope_user)}
        sessions: list[dict[str, Any]] = []
        for row in app.db.list_sessions_scoped(scope_user):
            item = hub_items.get(row["id"])
            last_seen_at = (item or {}).get("last_seen_at") or row.get("last_seen_at")
            sessions.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "user": row.get("username") or "",
                    "hostname": row.get("hostname") or "",
                    "cwd": row.get("cwd") or "",
                    "model": row.get("model") or "",
                    "online": item is not None,
                    "viewers": item["viewers"] if item else 0,
                    "connected_at": item["connected_at"] if item else None,
                    "connected_seconds": item["connected_seconds"] if item else None,
                    "last_seen_at": last_seen_at,
                    "last_seen": human_age(last_seen_at),
                    "terminal_bytes_in": item["terminal_bytes_in"] if item else 0,
                    "terminal_bytes_out": item["terminal_bytes_out"] if item else 0,
                }
            )
        sessions.sort(key=lambda item: (not item["online"], item["name"]))

        return {
            "ok": True,
            "generated_at": iso(),
            "scope": "admin" if admin else "self",
            "window_seconds": window,
            "step_seconds": step,
            "live": {
                "process": process,
                "instance": {
                    "sessions_online": counts["sessions_online"],
                    "sessions_total": counts["sessions_total"],
                    "agents": hub_stats.get("agents", 0),
                    "viewers": hub_stats.get("viewers", 0),
                    "users": counts["users"],
                    "api_keys_active": counts["api_keys_active"],
                },
                "gateway": gateway,
                "sessions": sessions,
                "hub": hub_stats,
            },
            "history": {
                "gateway": app.db.usage_series(since, step, scope_user),
                "instance": app.db.instance_series(since, step),
            },
        }

    def _public_key(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "prefix": row["prefix"],
            "model": row["model"],
            "created_at": row["created_at"],
            "last_used_at": row.get("last_used_at"),
            "revoked": bool(row.get("revoked_at")),
            "revoked_at": row.get("revoked_at"),
        }

    def _public_macro(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "body": row["body"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _macro_fields(self, body: dict[str, Any]) -> tuple[str, str]:
        name = str(body.get("name") or "").strip()
        if name.startswith("/"):
            name = name[1:].strip()
        name = re.sub(r"\s+", " ", name)
        if not name:
            raise AuthError(400, "macro name is required", "invalid_request_error")
        if len(name) > MAX_MACRO_NAME:
            raise AuthError(
                400,
                f"macro name must be at most {MAX_MACRO_NAME} characters",
                "invalid_request_error",
            )
        if any(ord(char) < 32 for char in name):
            raise AuthError(
                400, "macro name must be a single line", "invalid_request_error"
            )
        text = str(body.get("body") or "")
        if not text.strip():
            raise AuthError(400, "macro body is required", "invalid_request_error")
        if len(text) > MAX_MACRO_BODY:
            raise AuthError(
                400,
                f"macro body must be at most {MAX_MACRO_BODY} characters",
                "invalid_request_error",
            )
        return name, text

    def _require_chat_client(self, session: dict[str, Any]) -> None:
        """Allow configured chat clients; opencode must be in chat mode."""
        client = str(self._session_metadata(session).get("client") or "claude")
        if client not in self.app.chat.clients:
            raise AuthError(
                409,
                f"structured chat is not enabled for {client} sessions",
                "chat_unavailable",
            )
        if client != "claude":
            state = self.app.db.chat_state_get(session["id"]) or {}
            mode = str(state.get("mode") or "tui")
            if mode == "tui":
                raise AuthError(
                    409,
                    "this session is not in structured chat mode",
                    "chat_unavailable",
                )

    def _session_metadata(self, session: dict[str, Any]) -> dict[str, Any]:
        metadata = session.get("metadata")
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except (TypeError, ValueError):
                metadata = {}
        return metadata if isinstance(metadata, dict) else {}

    def _public_session(self, session: dict[str, Any], *, unread: int = 0) -> dict[str, Any]:
        agent = self.app.hub.get_for_session(session["id"])
        metadata = self._session_metadata(session)
        client = str(metadata.get("client") or "claude")
        client_version = str(metadata.get("client_version") or "")
        chat = None
        # Claude always advertises chat so a TUI session can be handed off.
        # opencode's TUI and web chat are separate conversations, so its
        # session advertises chat only while the private chat backend is the
        # selected mode (the persisted chat_state seeded by the agent hello).
        if self.app.chat.enabled and client in self.app.chat.clients:
            state = self.app.chat.public_state(session["id"], session["user_id"])
            if client == "claude" or state["mode"] != "tui":
                chat = {
                    "mode": state["mode"],
                    "status": state["status"],
                    "pending": state["pending_count"],
                    "unread": state["unread"],
                    "last_seq": state["last_seq"],
                    "handoff": client == "claude",
                }
        return {
            "id": session["id"],
            "name": session["name"],
            "client": client,
            "client_version": client_version,
            "hostname": session.get("hostname") or "",
            "cwd": session.get("cwd") or "",
            "model": session.get("model") or "",
            # The hub is the source of truth; the DB flag is a fallback for
            # historical rows and is only used when no agent object exists.
            "online": agent is not None,
            "created_at": session.get("created_at"),
            "last_seen_at": session.get("last_seen_at"),
            "last_seen": human_age(session.get("last_seen_at")),
            "viewers": len(agent.channels) if agent else 0,
            "unread": int(unread),
            "chat": chat,
        }

    # -------------------------------------------------------------- ws: web
    def _check_ws_origin(self) -> None:
        origin = self.headers.get("Origin")
        if not origin:
            return
        host = self.headers.get("Host") or ""
        if urlsplit(origin).hostname != urlsplit(f"//{host}").hostname:
            raise AuthError(403, "cross-origin websocket rejected", "forbidden")

    def _accept_websocket(self) -> WebSocket:
        key = self.headers.get("Sec-WebSocket-Key") or ""
        upgrade = (self.headers.get("Upgrade") or "").lower()
        connection = (self.headers.get("Connection") or "").lower()
        if upgrade != "websocket" or "upgrade" not in connection or not key:
            raise AuthError(400, "websocket upgrade required", "invalid_request_error")
        if (self.headers.get("Sec-WebSocket-Version") or "") != "13":
            raise AuthError(400, "unsupported websocket version", "invalid_request_error")
        self._response_started = True
        self.wfile.write(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: " + accept_key(key).encode("ascii") + b"\r\n\r\n"
        )
        self.wfile.flush()
        self.close_connection = True
        # A terminal may be idle for a long time; don't inherit the HTTP
        # keep-alive timeout on the upgraded socket.
        self.connection.settimeout(None)
        return WebSocket(self.rfile, self.wfile, self.connection)

    def _web_terminal_ws(self, session: dict[str, Any]) -> None:
        self._check_ws_origin()
        ws = self._accept_websocket()
        session_id = session["id"]
        query = self._query()
        cols = _int_param(query, "cols", 120)
        rows = _int_param(query, "rows", 32)
        agent = self.app.hub.get_for_session(session_id)
        if agent is None:
            try:
                ws.send_text(json.dumps({"t": "error", "message": "session is offline"}))
                ws.close(1011, "session offline")
            except (OSError, WebSocketError):
                pass
            return
        try:
            channel = agent.open_channel(cols, rows)
        except AgentUnavailable as exc:
            try:
                ws.send_text(json.dumps({"t": "error", "message": str(exc)}))
                ws.close(1011, "agent unavailable")
            except (OSError, WebSocketError):
                pass
            return

        try:
            ws.send_text(
                json.dumps(
                    {
                        "t": "hello",
                        "session": self._public_session(self.app.db.get_session(session_id) or session),
                        "model": session.get("model"),
                        "agent_features": dict(agent.features),
                    }
                )
            )
        except (OSError, WebSocketError):
            channel.close()
            return

        stop = threading.Event()

        def pump() -> None:
            while not stop.is_set():
                try:
                    kind, value = channel.queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                if stop.is_set():
                    break
                try:
                    if kind == "data":
                        ws.send_binary(value)
                    elif kind == "error":
                        ws.send_text(json.dumps({"t": "error", "message": value}))
                    elif kind == "buffer":
                        payload = {"t": "tmux_buffer"}
                        if isinstance(value, dict):
                            payload.update(value)
                        ws.send_text(json.dumps(payload))
                    elif kind == "exit":
                        ws.send_text(json.dumps({"t": "exit", "code": value}))
                        break
                except (OSError, WSClosed, WebSocketError):
                    break
            stop.set()
            try:
                ws.close()
            except (OSError, WebSocketError):
                pass

        pump_thread = threading.Thread(target=pump, name=f"term-{session_id}", daemon=True)
        pump_thread.start()

        try:
            while not stop.is_set():
                opcode, payload = ws.recv()
                if opcode == OP_BINARY:
                    channel.send_input(payload)
                elif opcode == OP_TEXT:
                    try:
                        message = json.loads(payload.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    kind = message.get("t")
                    if kind == "resize":
                        channel.resize(message.get("cols"), message.get("rows"))
                    elif kind == "get_tmux_buffer":
                        channel.request_buffer()
                    elif kind == "ping":
                        ws.send_text(json.dumps({"t": "pong"}))
        except (WSClosed, OSError, WebSocketError):
            pass
        finally:
            stop.set()
            channel.close()
            try:
                self.connection.close()
            except OSError:
                pass

    def _web_chat_ws(self, session: dict[str, Any]) -> None:
        self._check_ws_origin()
        ws = self._accept_websocket()
        session_id = session["id"]
        query = self._query()
        after = _int_param(query, "after_seq", 0, minimum=0)
        viewer_id = -1
        try:
            viewer_id, q, snap = self.app.chat.attach_with_snapshot(
                session_id, after_seq=after, limit=200
            )
            state = self.app.chat.public_state(session_id, session["user_id"])
            ws.send_text(
                json.dumps(
                    {
                        "t": "hello",
                        "session": self._public_session(
                            self.app.db.get_session(session_id) or session
                        ),
                        "chat": state,
                        "pending": snap["pending"],
                        "events": snap["events"],
                        "checkpoints": [
                            {
                                "uuid": row.get("checkpoint_uuid"),
                                "event_seq": int(row.get("event_seq") or 0),
                            }
                            for row in self.app.db.chat_checkpoints(session_id)
                        ],
                        "last_seq": state["last_seq"],
                        "has_more": bool(
                            snap["events"]
                            and self.app.db.chat_events_exist_before(
                                session_id, int(snap["events"][0]["seq"])
                            )
                        ),
                    }
                )
            )
        except (OSError, WebSocketError, ChatError) as exc:
            try:
                if isinstance(exc, ChatError):
                    ws.send_text(
                        json.dumps({"t": "error", "message": exc.message, "code": exc.code})
                    )
                ws.close()
            except (OSError, WebSocketError):
                pass
            self.app.chat.detach_viewer(session_id, viewer_id)
            return

        stop = threading.Event()

        def pump() -> None:
            while not stop.is_set():
                try:
                    frame = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                try:
                    ws.send_text(json.dumps(frame))
                except (OSError, WSClosed, WebSocketError):
                    break
            stop.set()

        threading.Thread(
            target=pump, name=f"chat-{session_id}", daemon=True
        ).start()

        def send_error(message: str, code: str = "chat_error") -> None:
            try:
                ws.send_text(json.dumps({"t": "error", "message": message, "code": code}))
            except (OSError, WebSocketError):
                pass

        try:
            while not stop.is_set():
                opcode, payload = ws.recv()
                if opcode != OP_TEXT:
                    continue
                try:
                    message = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                kind = message.get("t")
                try:
                    if kind == "input":
                        self.app.chat.send_input(
                            session_id,
                            session["user_id"],
                            message.get("content", ""),
                            str(message.get("client_msg_id") or ""),
                        )
                    elif kind == "permission":
                        self.app.chat.decide_permission(
                            session_id,
                            session["user_id"],
                            str(message.get("permission_id") or ""),
                            message,
                        )
                    elif kind == "interrupt":
                        self.app.chat.interrupt(session_id, session["user_id"])
                    elif kind == "handoff":
                        self.app.chat.request_mode(
                            session_id,
                            session["user_id"],
                            str(message.get("to") or "tui"),
                            force=bool(message.get("force")),
                        )
                    elif kind == "read":
                        self.app.chat.mark_read(
                            session_id,
                            session["user_id"],
                            int(message.get("last_seq") or 0),
                        )
                    elif kind == "resync":
                        seq = int(message.get("after_seq") or 0)
                        rows = self.app.db.chat_events_after(session_id, seq, 500)
                        for row in rows:
                            ws.send_text(
                                json.dumps(
                                    {
                                        "t": "event",
                                        **self.app.chat.public_event(row),
                                    }
                                )
                            )
                        ws.send_text(
                            json.dumps(
                                {
                                    "t": "state",
                                    "chat": self.app.chat.public_state(
                                        session_id, session["user_id"]
                                    ),
                                }
                            )
                        )
                    elif kind == "ping":
                        ws.send_text(json.dumps({"t": "pong"}))
                except ChatError as exc:
                    send_error(exc.message, exc.code)
        except (WSClosed, OSError, WebSocketError):
            pass
        finally:
            stop.set()
            self.app.chat.detach_viewer(session_id, viewer_id)
            try:
                self.connection.close()
            except OSError:
                pass

    # ------------------------------------------------------------- api mode
    def _dispatch_api(self, method: str) -> None:
        path, _ = self._path_query()

        if path == "/healthz":
            return self._send_json(
                200, {"ok": True, "version": VERSION, "mode": "api", "uptime": int(time.time() - self.app.started_at)}
            )

        if path in ("/", ""):
            urls = self.app.public_urls(self.headers)
            return self._send_json(
                200,
                {
                    "ok": True,
                    "service": APP_NAME,
                    "version": VERSION,
                    "gateway": "/v1/messages",
                    "client_api": "/client/me",
                    "install": f"{urls['api']}/install/opencloddie",
                    "web": urls["web"],
                },
            )

        if path == "/install/opencloddie":
            return self._serve_client_script()

        if path == "/install":
            urls = self.app.public_urls(self.headers)
            return self._send_html(200, _install_page(urls["api"], urls["web"]))

        if path == "/agent/ws":
            identity = api_identity(self, self.app)
            return self._agent_ws(identity)

        if path.startswith("/client/"):
            identity = api_identity(self, self.app)
            return self._route_client_api(method, path, identity)

        if path.startswith("/gateway/v1/"):
            path = path[len("/gateway") :]

        if path == "/v1/models" and method in ("GET", "HEAD"):
            identity = api_identity(self, self.app)
            payload = self.app.gateway.models_response()
            payload["ok"] = True
            return self._send_json(200, payload)

        if method == "POST" and (path == "/v1/messages" or path == "/v1/messages/count_tokens"):
            identity = api_identity(self, self.app)
            body = self._read_body(int(self.app.cfg["gateway"].get("max_body_bytes") or MAX_BODY))
            _, query = self._path_query()
            result = self.app.gateway.proxy(identity, path, query, self.headers, body)
            return self._relay_upstream(result)

        raise AuthError(404, "not found", "not_found")

    def _route_client_api(self, method: str, path: str, identity: ApiIdentity) -> None:
        app = self.app
        if path == "/client/me" and method in ("GET", "HEAD"):
            user = app.db.user_by_id(identity.user_id) or {}
            urls = app.public_urls(self.headers)
            model = identity.model
            return self._send_json(
                200,
                {
                    "ok": True,
                    "user": {"username": identity.username, "name": user.get("name") or identity.username},
                    "key": {"id": identity.key_id, "name": identity.key_name, "model": model},
                    "model": model,
                    "context_tokens": context_tokens_for(app.models, model),
                    "models": app.models,
                    "opencode_key_set": bool(identity.opencode_key_enc),
                    "messages_enabled": app.messages_enabled,
                    "features": {
                        "chat": bool(app.chat.enabled),
                        # Relay clients this server knows how to register.
                        # chat_clients is operator-controlled (`chat.clients`);
                        # opencode's native chat is opt-in.
                        "clients": ["claude", "opencode"],
                        "chat_clients": list(app.chat.clients),
                    },
                    "chat": {
                        "max_event_bytes": app.chat.max_event_bytes,
                        "max_tool_result_bytes": app.chat.max_tool_result_bytes,
                        "max_image_bytes": app.chat.max_image_bytes,
                        "max_input_images": app.chat.max_input_images,
                        "max_inline_event_image_bytes": (
                            app.chat.max_inline_event_image_bytes
                        ),
                        "permission_timeout_seconds": app.chat.permission_timeout,
                        "permission_mode": (app.cfg.get("chat") or {}).get(
                            "permission_mode", ""
                        ),
                        "min_claude_version": (app.cfg.get("chat") or {}).get(
                            "min_claude_version", "2.1.300"
                        ),
                        "min_opencode_version": "2.4.3",
                    },
                    "gateway_base_url": urls["api"],
                    # Anthropic-compatible base for the opencode provider
                    # config (`settings.baseURL`).  It must include /v1.
                    "gateway_anthropic_base_url": urls["api"].rstrip("/") + "/v1",
                    "web_url": urls["web"],
                    "install": {
                        "command": (
                            f"curl -fsSL {urls['api']}/install/opencloddie "
                            "-o ~/.local/bin/opencloddie && chmod +x ~/.local/bin/opencloddie"
                        )
                    },
                },
            )

        if path == "/client/sessions" and method in ("GET", "HEAD"):
            unread = app.db.unread_counts(identity.user_id)
            sessions = [
                self._public_session(s, unread=unread.get(s["id"], 0))
                for s in app.db.list_sessions(identity.user_id)
            ]
            return self._send_json(
                200,
                {
                    "ok": True,
                    "sessions": sessions,
                    "unread_total": sum(unread.values()),
                },
            )

        match = re.fullmatch(r"/client/sessions/([A-Za-z0-9_-]+)", path)
        if match:
            session_id = match.group(1)
            session = app.db.get_session(session_id)
            if not session or session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "not_found")
            if method == "DELETE":
                app.chat.session_removed(session_id)
                app.hub.close_session(session_id, kill=True)
                app.db.delete_session(session_id, identity.user_id)
                return self._send_json(200, {"ok": True})
            if method in ("GET", "HEAD"):
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "session": self._public_session(
                            session,
                            unread=app.db.count_unread(identity.user_id, session_id),
                        ),
                    },
                )
            raise AuthError(405, "method not allowed")

        if path == "/client/mailbox":
            self._require_messages()
            if method in ("GET", "HEAD"):
                query = self._query()
                session_id = (query.get("session") or [""])[0].strip()
                if not SESSION_ID_RE.fullmatch(session_id):
                    raise AuthError(400, "session is required", "invalid_request")
                session = app.db.get_session(session_id)
                if session is not None and session["user_id"] != identity.user_id:
                    raise AuthError(404, "session not found", "session_not_found")
                unread_only = (query.get("unread") or ["1"])[0].lower() not in (
                    "0",
                    "false",
                    "no",
                )
                limit = max(1, min(_int_param(query, "limit", 20), 100))
                try:
                    after = max(0, int((query.get("after") or ["0"])[0]))
                except (TypeError, ValueError):
                    after = 0
                rows = app.db.list_messages(
                    identity.user_id,
                    session_id,
                    unread_only=unread_only,
                    limit=limit,
                    after_id=after or None,
                )
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "messages": [public_message(row) for row in rows],
                        "unread": app.db.count_unread(identity.user_id, session_id),
                        "has_more": len(rows) >= limit,
                    },
                )
            if method == "POST":
                max_body = int(app.messages_cfg.get("max_body_bytes") or 65536)
                body = self._json_body(limit=min(MAX_BODY, max_body + 4096))
                sender_id = str(body.get("session") or "").strip()
                if sender_id and not SESSION_ID_RE.fullmatch(sender_id):
                    raise AuthError(400, "invalid session id", "invalid_request")
                sender = app.db.get_session(sender_id) if sender_id else None
                if sender is not None and sender["user_id"] != identity.user_id:
                    raise AuthError(404, "session not found", "session_not_found")
                target = resolve_session(
                    app.db, identity.user_id, str(body.get("to") or "")
                )
                if sender_id and target["id"] == sender_id:
                    raise AuthError(
                        400,
                        "cannot send a message to the same session",
                        "cannot_message_self",
                    )
                text = clean_body(body.get("body"), max_body)
                reply_to = body.get("reply_to")
                if reply_to is not None:
                    try:
                        reply_to = int(reply_to)
                    except (TypeError, ValueError) as exc:
                        raise AuthError(
                            400, "reply_to must be a message id", "invalid_request"
                        ) from exc
                    if app.db.get_message(identity.user_id, reply_to) is None:
                        raise AuthError(
                            400, "reply_to message not found", "invalid_request"
                        )
                app.message_limiter.check(identity.user_id)
                try:
                    row = app.db.add_message(
                        user_id=identity.user_id,
                        to_session_id=target["id"],
                        body=text,
                        from_session_id=sender_id or None,
                        from_name=(sender or {}).get("name")
                        or ("" if sender_id else identity.username),
                        to_name=target.get("name") or "",
                        reply_to=reply_to,
                        max_unread=int(
                            app.messages_cfg.get("max_unread_per_session") or 0
                        ),
                    )
                except LookupError as exc:
                    raise AuthError(
                        404, "target session not found", "target_not_found"
                    ) from exc
                except MailboxFull as exc:
                    raise AuthError(
                        409, "the recipient mailbox is full", "mailbox_full"
                    ) from exc
                return self._send_json(
                    201,
                    {
                        "ok": True,
                        "message": public_message(row),
                        "target": {
                            "id": target["id"],
                            "name": target.get("name") or "",
                            "hostname": target.get("hostname") or "",
                            "online": app.hub.is_online(target["id"]),
                        },
                        "unread": app.db.count_unread(identity.user_id, target["id"]),
                    },
                )
            raise AuthError(405, "method not allowed")

        if path == "/client/mailbox/read":
            self._require_messages()
            if method != "POST":
                raise AuthError(405, "method not allowed")
            body = self._json_body()
            session_id = str(body.get("session") or "").strip()
            if not SESSION_ID_RE.fullmatch(session_id):
                raise AuthError(400, "session is required", "invalid_request")
            session = app.db.get_session(session_id)
            if session is not None and session["user_id"] != identity.user_id:
                raise AuthError(404, "session not found", "session_not_found")
            ids = body.get("ids")
            if not isinstance(ids, list):
                raise AuthError(400, "ids must be a list", "invalid_request")
            marked = app.db.mark_messages_read(identity.user_id, session_id, ids)
            return self._send_json(200, {"ok": True, "marked": marked})

        raise AuthError(404, "not found", "not_found")

    def _agent_ws(self, identity: ApiIdentity) -> None:
        ws = self._accept_websocket()
        try:
            self.connection.settimeout(20)
            opcode, payload = ws.recv()
            if opcode != OP_TEXT:
                raise ValueError("expected a JSON hello")
            hello = json.loads(payload.decode("utf-8"))
            if not isinstance(hello, dict):
                raise ValueError("hello must be an object")
            if not hello.get("agent_id"):
                q = self._query()
                hello["agent_id"] = (q.get("agent_id") or [""])[0]
            conn = self.app.hub.attach(ws, identity, hello)
            self.connection.settimeout(None)
            conn.send_json(
                {
                    "t": "welcome",
                    "server_time": iso(),
                    "session_id": conn.session_id,
                    "model": identity.model,
                }
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("agent handshake failed: %s", exc)
            try:
                ws.send_text(json.dumps({"t": "error", "message": f"handshake failed: {exc}"}))
                ws.close(1008, "handshake failed")
            except (OSError, WebSocketError):
                pass
            return
        try:
            while conn.alive:
                opcode, payload = ws.recv()
                if opcode != OP_TEXT:
                    continue
                try:
                    message = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(message, dict):
                    conn.dispatch(message)
        except (WSClosed, OSError, socket.timeout, TimeoutError) as exc:
            log.info(
                "agent websocket ended (agent=%s session=%s): %s: %s",
                conn.agent_id,
                conn.session_id,
                type(exc).__name__,
                exc,
            )
        except Exception:  # noqa: BLE001
            log.exception("agent connection error")
        finally:
            conn.close(reason="agent disconnected")

    # ------------------------------------------------------------ streaming
    def _relay_upstream(self, result: Any) -> None:
        self._response_started = True
        if result.is_stream:
            self.send_response_only(result.status)
            for name, value in result.headers:
                self.send_header(name, value)
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self._common_headers()
            self.end_headers()
            self.close_connection = True
            try:
                for chunk in result.iter_bytes():
                    if not chunk:
                        continue
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                result.close()
                self.close_connection = True
            return

        body = result.read_all()
        self.send_response(result.status)
        for name, value in result.headers:
            self.send_header(name, value)
        self._common_headers()
        self.send_header("Content-Length", str(len(body)))
        if result.status >= 400:
            self.send_header("X-OpenCloddie-Error", "upstream")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # -------------------------------------------------------------- static
    def _serve_static(self, rel: str, *, head: bool = False) -> None:
        if not SAFE_STATIC.fullmatch("/" + rel.lstrip("/")):
            raise AuthError(404, "not found", "not_found")
        root = self.app.web_root.resolve()
        candidate = (root / unquote(rel)).resolve()
        if root not in candidate.parents and candidate != root:
            raise AuthError(404, "not found", "not_found")
        if not candidate.is_file():
            raise AuthError(404, "not found", "not_found")
        suffix = candidate.suffix.lower()
        content_type = STATIC_TYPES.get(suffix) or mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        data = candidate.read_bytes()
        self._response_started = True
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self._common_headers(
            html=suffix == ".html",
            cache="public, max-age=604800, immutable" if rel.startswith("vendor/") else "no-cache",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if not head:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    def _serve_client_script(self) -> None:
        path = self.app.client_script
        if not path.is_file():
            raise AuthError(404, "client script not installed on this server", "not_found")
        data = path.read_bytes()
        self._response_started = True
        self.send_response(200)
        self.send_header("Content-Type", "text/x-python; charset=utf-8")
        self.send_header("Content-Disposition", 'inline; filename="opencloddie"')
        self._common_headers(cache="no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True


def _int_param(
    query: dict[str, list[str]], name: str, default: int, minimum: int = 1
) -> int:
    try:
        value = int((query.get(name) or [default])[0])
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, 500))


def _install_page(api_url: str, web_url: str) -> str:
    api = _html_escape(api_url)
    web = _html_escape(web_url)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Install opencloddie</title>
<style>
body{{background:#0b0d10;color:#e6edf3;font:15px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;max-width:820px;margin:6vh auto;padding:0 20px}}
h1{{font-size:26px;letter-spacing:-.5px}} code,pre{{background:#141922;border:1px solid #232b36;border-radius:8px}}
code{{padding:2px 6px}} pre{{padding:16px;overflow:auto}} a{{color:#7ee787}}
.muted{{color:#8b949e}} .step{{margin:28px 0}}
</style></head><body>
<h1>opencloddie</h1>
<p class="muted">Ship a local Claude Code session to <a href="{web}">{web}</a>.</p>
<div class="step"><h3>1. Install the client</h3>
<pre>mkdir -p ~/.local/bin
curl -fsSL {api}/install/opencloddie -o ~/.local/bin/opencloddie
chmod +x ~/.local/bin/opencloddie</pre></div>
<div class="step"><h3>2. Generate an API key</h3>
<p>Open <a href="{web}">{web}</a>, sign in, add your OpenCode key, then create an API key.</p></div>
<div class="step"><h3>3. Sign in the client</h3>
<pre>opencloddie login --server {api} --api-key ocd_sk_...</pre></div>
<div class="step"><h3>4. Start a session</h3>
<pre>opencloddie                 # new session in the current directory
opencloddie --name work     # named session
# Ctrl-b d detaches; the session keeps running
opencloddie attach work     # re-attach locally
opencloddie ls              # list sessions from the API</pre></div>
<div class="step"><h3>Web UI</h3>
<p>Open <a href="{web}">{web}</a> to see every connected session in tabs.</p></div>
</body></html>"""


def _html_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;").replace("'", "&#39;")
    )


def _auth_page(message: str, portal: str) -> str:
    portal_link = (
        f'<p><a href="{_html_escape(portal)}">Sign in</a></p>' if portal else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>opencloddie - authentication required</title>
<style>
body{{background:#0b0d10;color:#e6edf3;font:15px/1.6 ui-monospace,monospace;display:grid;place-items:center;min-height:100vh;margin:0}}
.card{{max-width:520px;padding:32px;border:1px solid #232b36;border-radius:14px;background:#12161d}}
h1{{font-size:20px;margin:0 0 12px}} p{{color:#9aa7b4}} code{{color:#7ee787}} a{{color:#7ee787}}
</style></head><body><div class="card">
<h1>Authentication required</h1>
<p>{_html_escape(message)}</p>
<p>Route this service through nginx + Authelia. The proxy must forward the
<code>Remote-User</code> header.</p>
{portal_link}
</div></body></html>"""


def make_server(app: App, mode: str) -> OpenCloddieHTTPServer:
    cfg = app.cfg["server"]
    if mode == "web":
        host, port = str(cfg["web_host"]), int(cfg["web_port"])
    elif mode == "api":
        host, port = str(cfg["api_host"]), int(cfg["api_port"])
    else:
        raise ValueError(f"unknown mode: {mode}")
    return OpenCloddieHTTPServer((host, port), app, mode)
