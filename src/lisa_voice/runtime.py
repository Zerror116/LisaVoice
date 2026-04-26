from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import threading
import time
from typing import Callable


class RuntimeState(str, Enum):
    SLEEP = "sleep"
    WAKE_DETECTED = "wake_detected"
    LISTENING = "listening"
    PROCESSING = "processing"
    RESPONDING = "responding"


@dataclass
class RuntimeSession:
    armed_until: float = 0.0
    dialog_until: float = 0.0
    conversation_active: bool = False
    pending_confirmation_until: float = 0.0
    barge_in_enabled: bool = True
    stop_requested: bool = False


@dataclass(frozen=True)
class RuntimeHealth:
    state: RuntimeState
    loop_ticks: int
    restarted_loops: int
    last_tick_ts: float
    last_error: str | None


class RuntimeOrchestrator:
    def __init__(
        self,
        *,
        state_callback: Callable[[RuntimeState], None] | None = None,
    ) -> None:
        self.session = RuntimeSession()
        self._state = RuntimeState.SLEEP
        self._state_lock = threading.Lock()
        self._state_callback = state_callback
        self._loop_ticks = 0
        self._restarted_loops = 0
        self._last_tick_ts = time.monotonic()
        self._last_error: str | None = None

    def set_state(self, state: RuntimeState) -> None:
        callback = None
        with self._state_lock:
            if self._state == state:
                return
            self._state = state
            callback = self._state_callback
        if callback is not None:
            try:
                callback(state)
            except Exception:
                return

    def get_state(self) -> RuntimeState:
        with self._state_lock:
            return self._state

    def tick(self) -> None:
        with self._state_lock:
            self._loop_ticks += 1
            self._last_tick_ts = time.monotonic()

    def mark_recovery(self, error: Exception) -> None:
        with self._state_lock:
            self._restarted_loops += 1
            self._last_error = f"{type(error).__name__}: {error}"

    def arm_followup(self, *, followup_timeout: float, dialog_timeout: float) -> None:
        now = time.monotonic()
        self.session.conversation_active = False
        self.session.armed_until = now + max(1.0, followup_timeout)
        self.session.dialog_until = now + max(2.0, dialog_timeout)
        self.set_state(RuntimeState.LISTENING)

    def start_conversation(self) -> None:
        self.session.conversation_active = True
        self.session.armed_until = float("inf")
        self.session.dialog_until = 0.0
        self.set_state(RuntimeState.LISTENING)

    def stop_conversation(self) -> None:
        self.session.conversation_active = False
        self.session.armed_until = 0.0
        self.session.dialog_until = 0.0
        if self.get_state() in {
            RuntimeState.WAKE_DETECTED,
            RuntimeState.LISTENING,
            RuntimeState.PROCESSING,
            RuntimeState.RESPONDING,
        }:
            self.set_state(RuntimeState.SLEEP)

    def is_armed(self) -> bool:
        if self.session.conversation_active:
            return True
        return time.monotonic() < self.session.armed_until

    def expire(self) -> None:
        if self.session.conversation_active:
            return
        now = time.monotonic()
        if self.session.armed_until and now > self.session.armed_until:
            self.session.armed_until = 0.0
            if self.get_state() == RuntimeState.LISTENING:
                self.set_state(RuntimeState.SLEEP)
        if self.session.dialog_until and now > self.session.dialog_until:
            self.session.dialog_until = 0.0
            if self.get_state() in {RuntimeState.WAKE_DETECTED, RuntimeState.LISTENING}:
                self.set_state(RuntimeState.SLEEP)

    def health(self) -> RuntimeHealth:
        with self._state_lock:
            return RuntimeHealth(
                state=self._state,
                loop_ticks=self._loop_ticks,
                restarted_loops=self._restarted_loops,
                last_tick_ts=self._last_tick_ts,
                last_error=self._last_error,
            )
