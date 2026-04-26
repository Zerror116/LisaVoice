from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import html
import json
import os
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Iterable, Mapping

from lisa_voice.actions import SystemAction, action_category
from lisa_voice.assistant import LisaVoiceAssistant
from lisa_voice.commands import DANGEROUS_SYSTEM_COMMANDS
from lisa_voice.logger import JsonLogger


@dataclass(frozen=True)
class ApiServerSettings:
    host: str = "127.0.0.1"
    port: int = 8765
    auth_token: str | None = None
    rate_limit_per_minute: int = 60
    logger: JsonLogger | None = None


class RateLimiter:
    def __init__(self, *, per_minute: int = 60) -> None:
        self.per_minute = max(1, per_minute)
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, now_ts: float | None = None) -> bool:
        now = now_ts if now_ts is not None else time.time()
        window_start = now - 60.0
        with self._lock:
            queue = self._events[key]
            while queue and queue[0] < window_start:
                queue.popleft()
            if len(queue) >= self.per_minute:
                return False
            queue.append(now)
            return True


ALL_SCOPE = "*"


def _normalize_scope(scope: str) -> str:
    clean = re.sub(r"[^a-z0-9_*]+", "_", scope.strip().lower())
    return clean.strip("_")


def _parse_scopes(raw_scopes: str | None) -> set[str]:
    if raw_scopes is None:
        return {ALL_SCOPE}
    cleaned = raw_scopes.strip()
    if not cleaned:
        return {ALL_SCOPE}
    scopes: set[str] = set()
    for part in re.split(r"[,\s]+", cleaned):
        if not part:
            continue
        normalized = _normalize_scope(part)
        if not normalized:
            continue
        if normalized in {"all", "full", "*"}:
            return {ALL_SCOPE}
        scopes.add(normalized)
    return scopes or {ALL_SCOPE}


def _merge_policy(policies: dict[str, set[str]], token: str, scopes: set[str]) -> None:
    clean_token = token.strip()
    if not clean_token:
        return
    existing = set(policies.get(clean_token, set()))
    if ALL_SCOPE in existing or ALL_SCOPE in scopes:
        policies[clean_token] = {ALL_SCOPE}
        return
    existing.update(scopes)
    policies[clean_token] = existing


def _parse_scoped_entry(entry: str) -> tuple[str, set[str]] | None:
    raw = entry.strip()
    if not raw:
        return None
    if raw.startswith("#"):
        return None

    token_part = raw
    scopes_part: str | None = None
    if "|" in raw:
        token_part, scopes_part = raw.split("|", 1)
    elif "=" in raw:
        token_part, scopes_part = raw.split("=", 1)
    elif re.search(r"\s", raw):
        token_part, scopes_part = raw.split(None, 1)

    token = token_part.strip()
    if not token:
        return None
    return token, _parse_scopes(scopes_part)


def load_auth_policies(explicit_token: str | None = None) -> dict[str, set[str]]:
    policies: dict[str, set[str]] = {}
    if explicit_token and explicit_token.strip():
        _merge_policy(policies, explicit_token.strip(), {ALL_SCOPE})

    single_env = os.environ.get("LISA_HTTP_TOKEN", "").strip()
    if single_env:
        _merge_policy(policies, single_env, {ALL_SCOPE})

    multi_env = os.environ.get("LISA_HTTP_TOKENS", "").strip()
    if multi_env:
        for token in multi_env.split(","):
            clean = token.strip()
            if clean:
                _merge_policy(policies, clean, {ALL_SCOPE})

    scoped_env = os.environ.get("LISA_HTTP_TOKENS_SCOPED", "").strip()
    if scoped_env:
        for entry in scoped_env.split(";"):
            parsed = _parse_scoped_entry(entry)
            if parsed is None:
                continue
            token, scopes = parsed
            _merge_policy(policies, token, scopes)

    file_path = os.environ.get("LISA_HTTP_TOKEN_FILE", "").strip()
    if file_path:
        try:
            for line in Path(file_path).expanduser().read_text(encoding="utf-8").splitlines():
                parsed = _parse_scoped_entry(line)
                if parsed is None:
                    continue
                token, scopes = parsed
                _merge_policy(policies, token, scopes)
        except OSError:
            pass

    return policies


def load_auth_tokens(explicit_token: str | None = None) -> set[str]:
    return set(load_auth_policies(explicit_token).keys())


def _normalize_tokens(token_or_tokens: str | Iterable[str] | None) -> set[str]:
    if token_or_tokens is None:
        return set()
    if isinstance(token_or_tokens, str):
        clean = token_or_tokens.strip()
        return {clean} if clean else set()
    tokens: set[str] = set()
    for token in token_or_tokens:
        clean = str(token).strip()
        if clean:
            tokens.add(clean)
    return tokens


def _extract_presented_token(headers: Mapping[str, str]) -> str | None:
    auth_header = str(headers.get("Authorization", "")).strip()
    if auth_header.lower().startswith("bearer "):
        provided = auth_header[7:].strip()
        if provided:
            return provided
    api_key_header = str(headers.get("X-API-Key", "")).strip()
    if api_key_header:
        return api_key_header
    return None


def resolve_token_scopes(headers: Mapping[str, str], token_policies: Mapping[str, set[str]]) -> set[str] | None:
    if not token_policies:
        return {ALL_SCOPE}
    provided = _extract_presented_token(headers)
    if not provided:
        return None
    scopes = token_policies.get(provided)
    if scopes is None:
        return None
    return set(scopes)


def has_scope(scopes: set[str], required_scope: str) -> bool:
    normalized_required = _normalize_scope(required_scope)
    return ALL_SCOPE in scopes or normalized_required in scopes


def is_authorized_for_scope(
    headers: Mapping[str, str],
    token_policies: Mapping[str, set[str]],
    *,
    required_scope: str,
) -> tuple[bool, bool, set[str] | None]:
    scopes = resolve_token_scopes(headers, token_policies)
    if scopes is None:
        return False, False, None
    if has_scope(scopes, required_scope):
        return True, False, scopes
    return False, True, scopes


def is_authorized(headers: Mapping[str, str], token_or_tokens: str | Iterable[str] | None) -> bool:
    required_tokens = _normalize_tokens(token_or_tokens)
    if not required_tokens:
        return True
    provided = _extract_presented_token(headers)
    return bool(provided and provided in required_tokens)


def requires_admin_scope_for_command(assistant: LisaVoiceAssistant, text: str, *, armed: bool) -> bool:
    try:
        match = assistant.parser.parse(text, armed=armed)
    except Exception:
        return False
    action = match.action
    if isinstance(action, SystemAction) and action.command in DANGEROUS_SYSTEM_COMMANDS:
        return True
    if action is None:
        return False
    try:
        decision = assistant.guard.evaluate(action)
    except Exception:
        return False
    if decision.verdict in {"confirm", "deny"}:
        return True
    return action_category(action) in {"system", "files", "smart_actions"}


def run_api_server(assistant: LisaVoiceAssistant, settings: ApiServerSettings | None = None) -> None:
    config = settings or ApiServerSettings()
    limiter = RateLimiter(per_minute=config.rate_limit_per_minute)
    logger = config.logger or JsonLogger()
    assistant.start_background_worker()

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str, status: int = HTTPStatus.OK) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type,Authorization,X-API-Key")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            required_scope = "ui"
            if self.path == "/health":
                required_scope = "health"
            elif self.path == "/metrics":
                required_scope = "metrics"
            elif self.path == "/runtime-health":
                required_scope = "health"
            current_policies = load_auth_policies(config.auth_token)
            allowed, forbidden, _ = is_authorized_for_scope(
                self.headers,
                current_policies,
                required_scope=required_scope,
            )
            if not allowed:
                status = HTTPStatus.FORBIDDEN if forbidden else HTTPStatus.UNAUTHORIZED
                error = "forbidden" if forbidden else "unauthorized"
                self._send_json({"error": error}, status=status)
                logger.log(
                    "api_forbidden" if forbidden else "api_unauthorized",
                    method="GET",
                    path=self.path,
                    client=self.client_address[0],
                    scope=required_scope,
                )
                return
            if self.path == "/health":
                self._send_json(assistant.executor.get_health())
                return
            if self.path == "/metrics":
                self._send_json(assistant.executor.get_metrics())
                return
            if self.path == "/runtime-health":
                self._send_json(assistant.get_health())
                return
            if self.path == "/":
                self._send_html(_web_ui())
                return
            self._send_json({"error": "not_found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/command":
                self._send_json({"error": "not_found"}, status=HTTPStatus.NOT_FOUND)
                return
            current_policies = load_auth_policies(config.auth_token)
            allowed, forbidden, scopes = is_authorized_for_scope(
                self.headers,
                current_policies,
                required_scope="command",
            )
            if not allowed:
                status = HTTPStatus.FORBIDDEN if forbidden else HTTPStatus.UNAUTHORIZED
                error = "forbidden" if forbidden else "unauthorized"
                self._send_json({"error": error}, status=status)
                logger.log(
                    "api_forbidden" if forbidden else "api_unauthorized",
                    method="POST",
                    path=self.path,
                    client=self.client_address[0],
                    scope="command",
                )
                return
            client_key = self.client_address[0]
            if not limiter.allow(client_key):
                self._send_json({"error": "rate_limited"}, status=HTTPStatus.TOO_MANY_REQUESTS)
                logger.log("api_rate_limited", client=client_key, path=self.path)
                return
            payload = self._read_json_payload()
            if payload is None:
                self._send_json({"error": "invalid_json"}, status=HTTPStatus.BAD_REQUEST)
                return
            text = str(payload.get("text", "")).strip()
            armed = bool(payload.get("armed", False))
            if not text:
                self._send_json({"error": "empty_text"}, status=HTTPStatus.BAD_REQUEST)
                return

            effective_scopes = scopes or set()
            if requires_admin_scope_for_command(assistant, text, armed=armed) and not has_scope(
                effective_scopes,
                "admin",
            ):
                self._send_json({"error": "forbidden", "reason": "admin_scope_required"}, status=HTTPStatus.FORBIDDEN)
                logger.log("api_forbidden", client=client_key, path=self.path, scope="admin")
                return

            reply = assistant.handle_text(text, armed=armed)
            self._send_json({"ok": True, "reply": reply})
            logger.log("api_command", client=client_key, text=text, reply=reply)

        def _read_json_payload(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return None
            return payload if isinstance(payload, dict) else None

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            # Keep server logs concise for assistant app output.
            return

    server = ThreadingHTTPServer((config.host, config.port), Handler)
    assistant_name = os.environ.get("LISA_ASSISTANT_DISPLAY_NAME", "Энигма").strip() or "Энигма"
    print(f"HTTP API запущен: http://{config.host}:{config.port}")
    print(f"Endpoint: POST /command {{\"text\":\"{assistant_name} ...\"}}")
    print("Endpoint: GET /health, GET /metrics, GET /runtime-health")
    if load_auth_policies(config.auth_token):
        print("API auth: включён (Bearer token / X-API-Key, optional scopes).")
    try:
        server.serve_forever()
    finally:
        assistant.stop_background_worker()


def _web_ui() -> str:
    assistant_name = html.escape(os.environ.get("LISA_ASSISTANT_DISPLAY_NAME", "Энигма").strip() or "Энигма")
    return """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>LisaVoice API</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 24px; max-width: 720px; }
    textarea { width: 100%; min-height: 96px; }
    button { padding: 8px 14px; margin-top: 8px; }
    pre { background: #111; color: #ddd; padding: 12px; border-radius: 8px; overflow-x: auto; }
  </style>
</head>
<body>
  <h2>LisaVoice Web Console</h2>
  <p>Отправьте команду как текст. Например: <code>ASSISTANT_NAME, открой ютуб</code>.</p>
  <textarea id="cmd"></textarea><br/>
  <button onclick="sendCmd()">Отправить</button>
  <pre id="out">Ожидание...</pre>
  <script>
    async function sendCmd() {
      const text = document.getElementById('cmd').value.trim();
      if (!text) return;
      const res = await fetch('/command', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({text})
      });
      const data = await res.json();
      document.getElementById('out').textContent = JSON.stringify(data, null, 2);
    }
  </script>
</body>
</html>""".replace("ASSISTANT_NAME", assistant_name)
