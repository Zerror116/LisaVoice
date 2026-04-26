from __future__ import annotations

from lisa_voice.actions import DeletePathAction, RunShellCommandAction, SystemAction
from lisa_voice.security import PolicyGuard, PolicyGuardSettings


def test_safe_profile_denies_shell_command() -> None:
    guard = PolicyGuard(PolicyGuardSettings(profile="safe"))
    decision = guard.evaluate(RunShellCommandAction(command="echo hello"))
    assert decision.verdict == "deny"


def test_safe_profile_requires_confirmation_for_destructive_system_action() -> None:
    guard = PolicyGuard(PolicyGuardSettings(profile="safe"))
    decision = guard.evaluate(SystemAction(command="shutdown", title="выключение"))
    assert decision.verdict == "confirm"


def test_full_access_allows_non_critical_file_delete_without_confirmation() -> None:
    guard = PolicyGuard(
        PolicyGuardSettings(
            profile="full_access",
            confirm_file_destructive=False,
        )
    )
    decision = guard.evaluate(DeletePathAction(path="/tmp/lisa_voice_test.tmp", recursive=False))
    assert decision.verdict == "allow"

