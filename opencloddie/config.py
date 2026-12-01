"""Configuration loading, defaults and first-run initialisation."""

from __future__ import annotations

import copy
import json
import os
import secrets
from pathlib import Path
from typing import Any

from .crypto import new_master_secret
from .models import DEFAULT_MODELS, normalize_models
from .util import atomic_write_json, ensure_dir, expand_path, read_json

APP_NAME = "opencloddie"

DEFAULT_CONFIG: dict[str, Any] = {
    "server": {
        # The web listener is *internal*: nginx + Authelia sit in front and add
        # the Remote-User header.  Never publish this port.
        "web_host": "127.0.0.1",
        "web_port": 8787,
        # The API listener is public (still key-authenticated) and speaks the
        # Anthropic Messages API to Claude Code.
        "api_host": "127.0.0.1",
        "api_port": 8788,
        "public_web_url": "",
        "public_api_url": "",
        "log_level": "info",
        "state_dir": "",
        "tls_cert": "",
        "tls_key": "",
        "behind_proxy": False,
    },
    "web": {
        "user_header": "Remote-User",
        "groups_header": "Remote-Groups",
        "email_header": "Remote-Email",
        "name_header": "Remote-Name",
        # Optional defence in depth: require this value in the request header.
        "proxy_secret": "",
        "proxy_secret_header": "X-OpenCloddie-Proxy-Secret",
        # For local development only (no nginx/Authelia).  Empty in production.
        "dev_user": "",
        "auth_portal_url": "",
        "title": "opencloddie",
    },
    "gateway": {
        "upstream": "https://opencode.ai/inference/go/anthropic",
        "auth_style": "bearer",  # bearer | x-api-key
        "connect_timeout": 30,
        "read_timeout": 900,
        "max_body_bytes": 32 * 1024 * 1024,
        "fallback_model": "",
        "default_model": DEFAULT_MODELS[0]["id"],
        "models": DEFAULT_MODELS,
        "allow_client_model_override": False,
        "rate_limit_per_minute": 120,
        "user_agent": "opencloddie-gateway/0.1",
    },
    "secrets": {
        "master": "",
    },
    "metrics": {
        # How often live gateway counters are flushed to SQLite.
        "sample_seconds": 60,
        # How long per-minute history is kept.
        "retention_days": 7,
        # Proxy-injected groups that may see all users' usage in the UI.
        "admin_groups": ["god"],
    },
    "messages": {
        # Session-to-session mailbox.  Pull-only: the receiving agent calls
        # `check_mailbox`; nothing is pushed into a running session.
        "enabled": True,
        "retention_days": 30,
        "max_body_bytes": 64 * 1024,
        "max_unread_per_session": 500,
        "rate_limit_per_minute": 60,
    },
    "chat": {
        # Structured (headless stream-json) sessions.  Chat history is stored
        # in the same SQLite database as everything else; terminal output was
        # never persisted, so this is a deliberate new privacy surface.
        "enabled": True,
        # Relay clients allowed to use structured chat.  opencode's native
        # chat is opt-in (experimental upstream API); Claude is the default.
        "clients": ["claude"],
        "persist": True,
        "retention_days": 30,
        "max_events_per_session": 5000,
        "max_event_bytes": 2 * 1024 * 1024,
        "max_tool_result_bytes": 64 * 1024,
        "max_input_text_bytes": 256 * 1024,
        # Phase 2 image input.  Images are decoded server-side; the per-image
        # cap applies to the decoded bytes and the count caps one message.
        "max_image_bytes": 5 * 1024 * 1024,
        "max_input_images": 4,
        # Transcript events keep an image inline (as a data: URL) up to this
        # decoded size; larger ones become a placeholder block.
        "max_inline_event_image_bytes": 1 * 1024 * 1024,
        "permission_timeout_seconds": 3600,
        "auto_restart": True,
        "store_tool_outputs": True,
        # Force this permission mode for chat sessions.  "auto" matches Claude
        # Code's own default for interactive sessions; set "" to defer to
        # permissions.defaultMode (the same setting the TUI uses).
        # Values: default|acceptEdits|plan|auto|dontAsk.
        "permission_mode": "auto",
        "min_claude_version": "2.1.300",
    },
    "database": {
        "path": "",
    },
}


def config_home() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / APP_NAME


def default_config_path() -> Path:
    return Path(os.environ.get("OPENCLODDIE_CONFIG") or config_home() / "config.json")


def default_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / APP_NAME


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | os.PathLike[str] | None = None, *, create: bool = False) -> dict[str, Any]:
    cfg_path = Path(path) if path else default_config_path()
    raw = read_json(cfg_path)
    if raw is None:
        if not create:
            raise FileNotFoundError(
                f"config not found: {cfg_path}\nRun `opencloddie-server init` first."
            )
        raw = build_default_config()
        atomic_write_json(cfg_path, raw)
    if not isinstance(raw, dict):
        raise ValueError(f"config must be a JSON object: {cfg_path}")

    cfg = _deep_merge(DEFAULT_CONFIG, raw)
    _apply_env(cfg)
    cfg["_config_path"] = str(cfg_path)
    cfg["gateway"]["models"] = normalize_models(cfg["gateway"].get("models"))

    state_dir = cfg["server"].get("state_dir") or str(default_state_dir())
    state_dir = str(expand_path(state_dir))
    cfg["_state_dir"] = state_dir
    ensure_dir(state_dir)

    db_path = cfg["database"].get("path") or os.path.join(state_dir, "opencloddie.db")
    cfg["database"]["path"] = str(expand_path(db_path))
    ensure_dir(Path(cfg["database"]["path"]).parent)

    master = cfg["secrets"].get("master", "")
    if not master:
        raise ValueError(
            "secrets.master is empty; run `opencloddie-server init` to generate one "
            "(or set OPENCLODDIE_MASTER_SECRET)."
        )
    _validate(cfg)
    return cfg


def _apply_env(cfg: dict[str, Any]) -> None:
    if os.environ.get("OPENCLODDIE_MASTER_SECRET"):
        cfg["secrets"]["master"] = os.environ["OPENCLODDIE_MASTER_SECRET"]
    if os.environ.get("OPENCLODDIE_WEB_PORT"):
        cfg["server"]["web_port"] = int(os.environ["OPENCLODDIE_WEB_PORT"])
    if os.environ.get("OPENCLODDIE_API_PORT"):
        cfg["server"]["api_port"] = int(os.environ["OPENCLODDIE_API_PORT"])
    if os.environ.get("OPENCLODDIE_WEB_HOST"):
        cfg["server"]["web_host"] = os.environ["OPENCLODDIE_WEB_HOST"]
    if os.environ.get("OPENCLODDIE_API_HOST"):
        cfg["server"]["api_host"] = os.environ["OPENCLODDIE_API_HOST"]
    if "OPENCLODDIE_DEV_USER" in os.environ:
        cfg["web"]["dev_user"] = os.environ["OPENCLODDIE_DEV_USER"]
    if os.environ.get("OPENCLODDIE_STATE_DIR"):
        cfg["server"]["state_dir"] = os.environ["OPENCLODDIE_STATE_DIR"]
    if os.environ.get("OPENCLODDIE_PUBLIC_WEB_URL"):
        cfg["server"]["public_web_url"] = os.environ["OPENCLODDIE_PUBLIC_WEB_URL"]
    if os.environ.get("OPENCLODDIE_PUBLIC_API_URL"):
        cfg["server"]["public_api_url"] = os.environ["OPENCLODDIE_PUBLIC_API_URL"]


def _validate(cfg: dict[str, Any]) -> None:
    server = cfg["server"]
    for key in ("web_port", "api_port"):
        try:
            port = int(server[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"server.{key} must be a number") from exc
        if not 1 <= port <= 65535:
            raise ValueError(f"server.{key} out of range")
        server[key] = port
    if server["web_port"] == server["api_port"] and str(server["web_host"]) == str(
        server["api_host"]
    ):
        raise ValueError("web and api listeners cannot share host:port")
    if cfg["gateway"].get("auth_style") not in ("bearer", "x-api-key"):
        raise ValueError("gateway.auth_style must be 'bearer' or 'x-api-key'")

    metrics = cfg.get("metrics")
    if metrics is None:
        metrics = {}
    if not isinstance(metrics, dict):
        raise ValueError("metrics must be a JSON object")
    try:
        sample = int(metrics.get("sample_seconds", 60))
    except (TypeError, ValueError) as exc:
        raise ValueError("metrics.sample_seconds must be a number") from exc
    try:
        retention = int(metrics.get("retention_days", 7))
    except (TypeError, ValueError) as exc:
        raise ValueError("metrics.retention_days must be a number") from exc
    groups = metrics.get("admin_groups", ["god"])
    if isinstance(groups, str):
        groups = [groups]
    if not isinstance(groups, list):
        raise ValueError("metrics.admin_groups must be a list")
    groups = [str(group).strip() for group in groups if str(group).strip()]
    metrics["sample_seconds"] = min(3600, max(10, sample))
    metrics["retention_days"] = min(90, max(1, retention))
    metrics["admin_groups"] = groups or ["god"]
    cfg["metrics"] = metrics

    messages = cfg.get("messages")
    if messages is None:
        messages = {}
    if not isinstance(messages, dict):
        raise ValueError("messages must be a JSON object")
    enabled = messages.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("messages.enabled must be true or false")
    numeric: dict[str, tuple[int, int, int]] = {
        # key: (default, minimum, maximum)
        "retention_days": (30, 1, 365),
        "max_body_bytes": (64 * 1024, 1024, 1024 * 1024),
        "max_unread_per_session": (500, 1, 10000),
        "rate_limit_per_minute": (60, 0, 600),
    }
    for key, (default, low, high) in numeric.items():
        try:
            value = int(messages.get(key, default))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"messages.{key} must be a number") from exc
        messages[key] = min(high, max(low, value))
    messages["enabled"] = enabled
    cfg["messages"] = messages

    chat = cfg.get("chat")
    if chat is None:
        chat = {}
    if not isinstance(chat, dict):
        raise ValueError("chat must be a JSON object")
    for key in ("enabled", "persist", "auto_restart", "store_tool_outputs"):
        if not isinstance(chat.get(key, True), bool):
            raise ValueError(f"chat.{key} must be true or false")
    clients = chat.get("clients", ["claude"])
    if isinstance(clients, str):
        clients = [clients]
    if not isinstance(clients, list):
        raise ValueError("chat.clients must be a list")
    normalized_clients: list[str] = []
    for value in clients:
        if not isinstance(value, str):
            raise ValueError("chat.clients entries must be strings")
        name = value.strip().lower()
        if name not in {"claude", "opencode"}:
            raise ValueError(
                f"chat.clients contains an unsupported client: {value!r}"
            )
        if name not in normalized_clients:
            normalized_clients.append(name)
    chat["clients"] = normalized_clients
    chat_numeric: dict[str, tuple[int, int, int]] = {
        "retention_days": (30, 1, 365),
        "max_events_per_session": (5000, 100, 100000),
        "max_event_bytes": (2 * 1024 * 1024, 4096, 8 * 1024 * 1024),
        "max_tool_result_bytes": (64 * 1024, 1024, 4 * 1024 * 1024),
        "max_input_text_bytes": (256 * 1024, 1024, 8 * 1024 * 1024),
        "max_image_bytes": (5 * 1024 * 1024, 1024, 32 * 1024 * 1024),
        "max_input_images": (4, 0, 16),
        "max_inline_event_image_bytes": (1 * 1024 * 1024, 0, 8 * 1024 * 1024),
        "permission_timeout_seconds": (3600, 10, 86400),
    }
    for key, (default, low, high) in chat_numeric.items():
        try:
            value = int(chat.get(key, default))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"chat.{key} must be a number") from exc
        chat[key] = min(high, max(low, value))
    permission_mode = str(chat.get("permission_mode") or "").strip()
    allowed_modes = {
        "",
        "default",
        "acceptEdits",
        "plan",
        "auto",
        "dontAsk",
        "manual",
        "bypassPermissions",
    }
    if permission_mode not in allowed_modes:
        raise ValueError(f"chat.permission_mode must be one of {sorted(allowed_modes - {''})}")
    chat["permission_mode"] = permission_mode
    cfg["chat"] = chat


def build_default_config(*, dev: bool = False) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["secrets"]["master"] = new_master_secret()
    if dev:
        cfg["web"]["dev_user"] = "dev"
    else:
        cfg["web"]["dev_user"] = ""
    return cfg


def init_config(
    path: str | os.PathLike[str] | None = None,
    *,
    force: bool = False,
    dev: bool = False,
    public_web_url: str = "",
    public_api_url: str = "",
) -> Path:
    cfg_path = Path(path) if path else default_config_path()
    if cfg_path.exists() and not force:
        raise FileExistsError(f"config already exists: {cfg_path} (use --force to replace)")
    cfg = build_default_config(dev=dev)
    cfg["server"]["public_web_url"] = public_web_url
    cfg["server"]["public_api_url"] = public_api_url
    env_state = os.environ.get("OPENCLODDIE_STATE_DIR")
    if env_state:
        cfg["server"]["state_dir"] = env_state
    ensure_dir(cfg_path.parent)
    # Resolve and persist the state dir so a read-only home is never touched
    # on later starts (important in the container image).
    state_dir = Path(expand_path(cfg["server"]["state_dir"] or default_state_dir()))
    cfg["server"]["state_dir"] = str(state_dir)
    atomic_write_json(cfg_path, cfg)
    ensure_dir(state_dir)
    ensure_dir(state_dir / "logs")
    return cfg_path


def effective_public_urls(cfg: dict[str, Any], request_headers: Any = None) -> dict[str, str]:
    """Public web/api base URLs, preferring config then proxy headers."""
    web = str(cfg["server"].get("public_web_url") or "").rstrip("/")
    api = str(cfg["server"].get("public_api_url") or "").rstrip("/")
    if not web and request_headers is not None:
        proto = request_headers.get("X-Forwarded-Proto") or "http"
        host = request_headers.get("Host") or ""
        if host:
            web = f"{proto}://{host}"
    return {"web": web, "api": api}


def write_config(path: str | os.PathLike[str], cfg: dict[str, Any]) -> None:
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    atomic_write_json(path, clean)


def config_json_for_display(cfg: dict[str, Any]) -> str:
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    clean = copy.deepcopy(clean)
    if clean.get("secrets", {}).get("master"):
        clean["secrets"]["master"] = "<redacted>"
    if clean.get("web", {}).get("proxy_secret"):
        clean["web"]["proxy_secret"] = "<redacted>"
    return json.dumps(clean, indent=2)
