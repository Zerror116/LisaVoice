from pathlib import Path
from types import SimpleNamespace

from lisa_voice.actions import SystemAction
from lisa_voice.api_server import (
    RateLimiter,
    has_scope,
    is_authorized,
    is_authorized_for_scope,
    load_auth_policies,
    load_auth_tokens,
    requires_admin_scope_for_command,
)


def test_is_authorized_without_token() -> None:
    assert is_authorized({}, None) is True


def test_is_authorized_with_bearer_token() -> None:
    headers = {"Authorization": "Bearer secret-token"}
    assert is_authorized(headers, "secret-token") is True
    assert is_authorized(headers, "other-token") is False


def test_is_authorized_with_api_key_header() -> None:
    headers = {"X-API-Key": "my-key"}
    assert is_authorized(headers, "my-key") is True
    assert is_authorized(headers, "bad-key") is False


def test_is_authorized_with_multiple_tokens() -> None:
    headers = {"Authorization": "Bearer t2"}
    assert is_authorized(headers, {"t1", "t2"}) is True
    assert is_authorized(headers, {"t1", "t3"}) is False


def test_rate_limiter_blocks_after_limit() -> None:
    limiter = RateLimiter(per_minute=2)
    assert limiter.allow("ip", now_ts=100.0) is True
    assert limiter.allow("ip", now_ts=101.0) is True
    assert limiter.allow("ip", now_ts=102.0) is False
    assert limiter.allow("ip", now_ts=161.0) is True


def test_load_auth_tokens_from_env_and_file(monkeypatch, tmp_path: Path) -> None:
    token_file = tmp_path / "tokens.txt"
    token_file.write_text("file-token-1\n#comment\nfile-token-2\n", encoding="utf-8")

    monkeypatch.setenv("LISA_HTTP_TOKEN", "single-token")
    monkeypatch.setenv("LISA_HTTP_TOKENS", "multi1,multi2")
    monkeypatch.setenv("LISA_HTTP_TOKEN_FILE", str(token_file))

    tokens = load_auth_tokens("explicit-token")

    assert "explicit-token" in tokens
    assert "single-token" in tokens
    assert "multi1" in tokens
    assert "multi2" in tokens
    assert "file-token-1" in tokens
    assert "file-token-2" in tokens


def test_load_auth_policies_supports_scopes(monkeypatch, tmp_path: Path) -> None:
    token_file = tmp_path / "scoped_tokens.txt"
    token_file.write_text("ops-token|command,health\nreadonly-token metrics\n", encoding="utf-8")
    monkeypatch.setenv("LISA_HTTP_TOKENS_SCOPED", "dash=health,metrics;admin=admin,command")
    monkeypatch.setenv("LISA_HTTP_TOKEN_FILE", str(token_file))

    policies = load_auth_policies("root-token")

    assert policies["root-token"] == {"*"}
    assert policies["dash"] == {"health", "metrics"}
    assert policies["admin"] == {"admin", "command"}
    assert policies["ops-token"] == {"command", "health"}
    assert policies["readonly-token"] == {"metrics"}


def test_scope_authorization_returns_forbidden_when_scope_missing() -> None:
    headers = {"Authorization": "Bearer readonly"}
    allowed, forbidden, scopes = is_authorized_for_scope(
        headers,
        {"readonly": {"health"}},
        required_scope="command",
    )
    assert allowed is False
    assert forbidden is True
    assert scopes == {"health"}
    assert has_scope(scopes, "command") is False


def test_requires_admin_scope_for_dangerous_system_command() -> None:
    assistant = SimpleNamespace(
        parser=SimpleNamespace(
            parse=lambda text, armed=False: SimpleNamespace(action=SystemAction(command="shutdown", title="off"))
        )
    )
    assert requires_admin_scope_for_command(assistant, "Энигма выключи компьютер", armed=False) is True
