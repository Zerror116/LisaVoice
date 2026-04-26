from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Literal

from lisa_voice.actions import SystemAction, VoiceAction, action_category


ActionPolicyProfile = Literal["safe", "full_access"]
GuardVerdict = Literal["allow", "confirm", "deny"]


@dataclass(frozen=True)
class GuardDecision:
    verdict: GuardVerdict
    reason: str = ""


@dataclass(frozen=True)
class PolicyGuardSettings:
    profile: ActionPolicyProfile = "safe"
    confirm_shell_commands: bool = True
    confirm_file_destructive: bool = True
    allow_network_sensitive_actions: bool = False


class PolicyGuard:
    """Evaluates high-risk actions before execution."""

    def __init__(self, settings: PolicyGuardSettings | None = None) -> None:
        self.settings = settings or PolicyGuardSettings()
        self._critical_roots = self._default_critical_roots()

    def evaluate(self, action: VoiceAction) -> GuardDecision:
        category = action_category(action)

        if isinstance(action, SystemAction):
            if action.command in {"restart", "shutdown", "sleep"}:
                return GuardDecision("confirm", "Системное действие требует подтверждения.")
            return GuardDecision("allow")

        action_name = type(action).__name__
        if action_name == "RunShellCommandAction":
            if self.settings.profile == "safe":
                return GuardDecision("deny", "Shell-команды запрещены в safe mode.")
            if self.settings.confirm_shell_commands:
                return GuardDecision("confirm", "Подтвердите выполнение shell-команды.")
            return GuardDecision("allow")

        if action_name in {"DeletePathAction", "OverwritePathAction"}:
            target = Path(str(getattr(action, "path", "") or ""))
            if self._is_critical_path(target):
                return GuardDecision("deny", "Действие заблокировано: критичный путь.")
            if self.settings.confirm_file_destructive:
                return GuardDecision("confirm", "Подтвердите удаление/перезапись файла.")
            return GuardDecision("allow")

        if action_name in {"MovePathAction", "CopyPathAction"}:
            destination = Path(str(getattr(action, "destination", "") or ""))
            if self._is_critical_path(destination):
                return GuardDecision("confirm", "Изменение критичного пути требует подтверждения.")
            return GuardDecision("allow")

        if action_name in {"NetworkCommandAction", "BrowserAutomationAction"}:
            if self.settings.profile == "safe" and not self.settings.allow_network_sensitive_actions:
                return GuardDecision("deny", "Сетевые чувствительные действия запрещены в safe mode.")
            return GuardDecision("confirm", "Подтвердите сетевое действие.")

        if category == "llm_fallback" and self.settings.profile == "safe":
            return GuardDecision("allow")

        return GuardDecision("allow")

    def _is_critical_path(self, path: Path) -> bool:
        if not path:
            return False
        if not path.is_absolute():
            return False
        target = path.expanduser().resolve()
        for root in self._critical_roots:
            try:
                if target == root or root in target.parents:
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    def _default_critical_roots() -> tuple[Path, ...]:
        roots: list[Path] = []
        home = Path.home().resolve()
        system_name = os.name
        if system_name == "nt":
            roots.append(Path(os.environ.get("WINDIR", "C:\\Windows")).resolve())
            roots.append(Path("C:\\Program Files").resolve())
            roots.append(Path("C:\\Program Files (x86)").resolve())
        else:
            roots.append(Path("/System"))
            roots.append(Path("/Library"))
            roots.append(Path("/usr"))
            roots.append(Path("/bin"))
            roots.append(Path("/sbin"))
        roots.append(home / ".ssh")
        roots.append(home / ".gnupg")
        return tuple(roots)

