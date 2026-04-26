from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

from lisa_voice.actions import ActionExecutor, CancelAction, ConfirmAction, VoiceAction
from lisa_voice.audio import AudioSettings, SpeechSegmentRecorder
from lisa_voice.commands import CommandParser
from lisa_voice.logger import JsonLogger
from lisa_voice.runtime import RuntimeOrchestrator, RuntimeState
from lisa_voice.security import PolicyGuard, PolicyGuardSettings
from lisa_voice.settings import AppSettings, SettingsStore
from lisa_voice.speaker import SpeakerVerifier, SpeakerVerifierSettings
from lisa_voice.stt import (
    OfflineSpeechRecognizerSettings,
    SpeechRecognizer,
    WhisperUnavailableError,
    create_speech_recognizer,
)
from lisa_voice.tts import TtsSettings, VoiceResponder
from lisa_voice.wake import WakeDetector, WakeDetection, create_wake_detector

FOLLOWUP_READY_REPLY = "Слушаю команду."
MANUAL_READY_REPLY = "Жду команду."
CONVERSATION_STOP_REPLY = "Хорошо, жду, когда позовете меня снова."
AssistantState = RuntimeState


@dataclass(frozen=True)
class AssistantSettings:
    followup_timeout: float = 12.0
    dialog_session_timeout: float = 25.0
    confirmation_timeout: float = 15.0
    housekeeping_interval: float = 5.0
    watchdog_max_restarts: int = 5
    watchdog_backoff_sec: float = 1.1


class LisaVoiceAssistant:
    def __init__(
        self,
        *,
        assistant_settings: AssistantSettings | None = None,
        audio_settings: AudioSettings | None = None,
        parser: CommandParser | None = None,
        executor: ActionExecutor | None = None,
        speech_recognizer: SpeechRecognizer | None = None,
        responder: VoiceResponder | None = None,
        settings_store: SettingsStore | None = None,
        app_settings: AppSettings | None = None,
        model_path: Path | None = None,
        stt_engine: str = "hybrid",
        whisper_model: str = "small",
        whisper_model_path: Path | None = None,
        whisper_device: str = "auto",
        whisper_vosk_threshold: float = 0.86,
        listening_cue_enabled: bool | None = None,
        voice_enabled: bool | None = None,
        speaker_verification: bool = False,
        logger: JsonLogger | None = None,
        state_callback: Callable[[AssistantState], None] | None = None,
        event_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.settings_store = settings_store or SettingsStore()
        self.app_settings = app_settings or self.settings_store.load()
        identity = self.app_settings.assistant_identity
        self.display_name = identity.display_name
        self._wake_words = identity.resolve_active_wake_words()
        os.environ["LISA_ASSISTANT_DISPLAY_NAME"] = self.display_name
        os.environ["LISA_WAKE_WORDS"] = ",".join(self._wake_words)

        dialog_settings = self.app_settings.dialog
        self.assistant_settings = assistant_settings or AssistantSettings(
            followup_timeout=dialog_settings.followup_timeout,
            confirmation_timeout=dialog_settings.confirmation_timeout,
            dialog_session_timeout=dialog_settings.dialog_session_timeout,
        )
        audio_defaults = self.app_settings.audio
        self.audio_settings = audio_settings or AudioSettings(
            input_device_id=audio_defaults.input_device_id,
            output_device_id=audio_defaults.output_device_id,
            silence_threshold=audio_defaults.silence_threshold,
            noise_gate_level=audio_defaults.noise_gate_level,
            normalize_audio=audio_defaults.normalize_audio,
            target_rms=audio_defaults.target_rms,
            max_gain=audio_defaults.max_gain,
        )
        self.parser = parser or CommandParser(wake_words=list(self._wake_words))
        if parser is not None and hasattr(parser, "set_wake_words"):
            parser.set_wake_words(list(self._wake_words))
        self.executor = executor or ActionExecutor()
        self._speech_recognizer = speech_recognizer
        self._wake_speech_recognizer: SpeechRecognizer | None = None
        self._wake_recognizer_uses_main = False
        self._wake_poll_min_interval_sec = 0.30
        self._last_wake_poll_ts = 0.0
        self._suppress_wake_until_ts = 0.0
        self._wake_suppression_after_tts_sec = 1.2
        self._model_path = model_path
        self._stt_engine = stt_engine
        self._whisper_model = whisper_model
        self._whisper_model_path = whisper_model_path
        self._whisper_device = whisper_device
        self._whisper_vosk_threshold = whisper_vosk_threshold
        effective_voice_enabled = dialog_settings.voice_enabled if voice_enabled is None else bool(voice_enabled)
        effective_cue_enabled = (
            dialog_settings.listening_cue_enabled if listening_cue_enabled is None else bool(listening_cue_enabled)
        )
        self.responder = responder or VoiceResponder(
            TtsSettings(
                enabled=effective_voice_enabled,
                output_device_id=audio_defaults.output_device_id,
                listening_cue_enabled=effective_cue_enabled,
            )
        )
        self.speaker_verifier = SpeakerVerifier(SpeakerVerifierSettings(enabled=speaker_verification))
        self.logger = logger or JsonLogger()
        self.guard = PolicyGuard(
            PolicyGuardSettings(
                profile=self.app_settings.security.policy_profile,  # type: ignore[arg-type]
                confirm_shell_commands=self.app_settings.security.confirm_shell_commands,
                confirm_file_destructive=self.app_settings.security.confirm_file_destructive,
                allow_network_sensitive_actions=self.app_settings.security.allow_network_sensitive_actions,
            )
        )
        self._runtime = RuntimeOrchestrator(state_callback=state_callback)
        self._runtime.session.barge_in_enabled = bool(dialog_settings.barge_in_enabled)
        self._event_callback = event_callback
        self._pending_confirmation: VoiceAction | None = None
        self._pending_confirmation_until = 0.0
        self._housekeeping_stop = threading.Event()
        self._housekeeping_thread: threading.Thread | None = None

    def run(self, stop_event: threading.Event | None = None) -> None:
        recognizer = self._get_recognizer()
        recorder = SpeechSegmentRecorder(self.audio_settings)
        wake_detector = self._create_wake_detector()
        print(f"Скажите '{self.display_name}', затем команду. Например: '{self.display_name}, открой ютуб'.")
        self.responder.start()
        self.logger.log("assistant_started", stt_engine=self._stt_engine, wake_engine=self.app_settings.wake.engine)
        self._set_state(AssistantState.SLEEP)
        self.start_background_worker()

        restart_attempts = 0
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    with recorder.open(stop_event=stop_event) as segments:
                        for segment in segments:
                            if stop_event is not None and stop_event.is_set():
                                break
                            self._runtime.tick()
                            self._runtime.expire()
                            if self._state_is(AssistantState.RESPONDING) and not self.responder.is_busy():
                                self._emit_event("tts_stopped", reason="completed")
                                if self._runtime.is_armed():
                                    self._set_state(AssistantState.LISTENING)
                                else:
                                    self._set_state(AssistantState.SLEEP)

                            if self.speaker_verifier.settings.enabled and not self.speaker_verifier.verify(segment):
                                self.logger.log("speaker_verification_failed")
                                continue

                            if self._state_is(AssistantState.SLEEP):
                                wake_detection = self._poll_wake_event(
                                    wake_detector=wake_detector,
                                    recognizer=recognizer,
                                    segment=segment,
                                )
                                if wake_detection is None:
                                    continue
                                self._on_wake_detected(wake_detection, recognizer=recognizer, segment=segment)
                                continue

                            if self._state_is(AssistantState.RESPONDING) and self._runtime.session.barge_in_enabled:
                                if wake_detector.requires_transcript:
                                    # STT fallback in barge-in mode can capture assistant's own TTS.
                                    # Keep barge-in voice interruption for dedicated wake engines only.
                                    continue
                                wake_detection = self._poll_wake_event(
                                    wake_detector=wake_detector,
                                    recognizer=recognizer,
                                    segment=segment,
                                )
                                if wake_detection is not None:
                                    self.responder.interrupt()
                                    self._emit_event("tts_stopped", reason="barge_in")
                                    self.logger.log("barge_in", source=wake_detection.source)
                                    self._on_wake_detected(wake_detection, recognizer=recognizer, segment=segment)
                                    continue

                            transcript = recognizer.transcribe(segment)
                            if not transcript:
                                continue

                            self._set_state(AssistantState.PROCESSING)
                            reply = self.handle_text(transcript)
                            if reply == "ignored":
                                if not self._runtime.is_armed():
                                    self._set_state(AssistantState.SLEEP)
                                continue

                            print(f"Распознано: {transcript}")
                            print(reply)
                            self._emit_event("transcript_final", transcript=transcript, reply=reply)
                            self._emit_reply(reply)
                            self.logger.log("handled_transcript", transcript=transcript, reply=reply)
                            if reply != FOLLOWUP_READY_REPLY:
                                recorder.discard_buffer()
                    break
                except Exception as error:
                    restart_attempts += 1
                    self._runtime.mark_recovery(error)
                    self._emit_event(
                        "runtime_recovered",
                        attempt=restart_attempts,
                        error=f"{type(error).__name__}: {error}",
                    )
                    self.logger.log("runtime_recovered", attempt=restart_attempts, error=f"{type(error).__name__}: {error}")
                    if restart_attempts > self.assistant_settings.watchdog_max_restarts:
                        raise
                    time.sleep(max(0.2, self.assistant_settings.watchdog_backoff_sec))
        finally:
            wake_detector.stop()
            self._set_state(AssistantState.SLEEP)
            self.stop_background_worker()
            self.responder.shutdown()

    def start_background_worker(self) -> None:
        if self._housekeeping_thread is not None and self._housekeeping_thread.is_alive():
            return
        self._housekeeping_stop.clear()
        self._housekeeping_thread = threading.Thread(
            target=self._housekeeping_loop,
            name="lisa-housekeeping",
            daemon=True,
        )
        self._housekeeping_thread.start()

    def stop_background_worker(self) -> None:
        self._housekeeping_stop.set()
        thread = self._housekeeping_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._housekeeping_thread = None

    def _housekeeping_loop(self) -> None:
        interval = max(1.0, self.assistant_settings.housekeeping_interval)
        while not self._housekeeping_stop.wait(interval):
            messages = self.executor.run_housekeeping()
            for message in messages:
                print(message)
                self._speak_async(message)
                self.logger.log("notification", message=message)

    def handle_text(self, text: str, *, armed: bool = False) -> str:
        now = time.monotonic()
        self._expire_pending_confirmation(now)

        if self._pending_confirmation is not None:
            control_match = self.parser.parse(text, armed=True)
            if isinstance(control_match.action, ConfirmAction):
                action = self._pending_confirmation
                self._clear_pending_confirmation()
                self._emit_event("action_started", action=type(action).__name__, source="confirmation")
                result = self.executor.execute(action)
                self.logger.log("action_executed", action=type(action).__name__, success=result.success)
                if not result.success:
                    self._emit_event(
                        "action_failed",
                        action=type(action).__name__,
                        message=result.message,
                    )
                return result.message
            if isinstance(control_match.action, CancelAction):
                self._clear_pending_confirmation()
                if self.parser.is_dialog_stop_phrase(text) and self._runtime.session.conversation_active:
                    self._runtime.stop_conversation()
                    self.logger.log("conversation_stopped", transcript=text, source="confirmation")
                    return CONVERSATION_STOP_REPLY
                self.logger.log("command_canceled", transcript=text)
                return "Команда отменена."
            return "Ожидаю подтверждение: скажите 'подтверждаю' или 'отмена'."

        effective_armed = armed or self._runtime.is_armed()
        match = self.parser.parse(text, armed=effective_armed)

        if match.wake_word_detected and not self._runtime.session.conversation_active:
            self._runtime.start_conversation()
            self.logger.log("conversation_started", source="inline_wake")

        if match.needs_followup:
            self._set_state(AssistantState.WAKE_DETECTED)
            self._emit_event("wake_detected", source="stt", confidence=1.0, transcript=text)
            return FOLLOWUP_READY_REPLY
        if match.action is None:
            if match.wake_word_detected or effective_armed:
                return (
                    "Не распознала команду. Попробуйте: "
                    f"'{self.display_name}, открой стим', '{self.display_name}, открой github.com' "
                    f"или '{self.display_name}, открой стим в браузере'."
                )
            return "ignored"
        if isinstance(match.action, ConfirmAction):
            return "ignored"
        if isinstance(match.action, CancelAction):
            if self._runtime.session.conversation_active and self.parser.is_dialog_stop_phrase(text):
                self._runtime.stop_conversation()
                self.logger.log("conversation_stopped", transcript=text, source="voice")
                return CONVERSATION_STOP_REPLY
            if self._runtime.session.conversation_active:
                self.logger.log("conversation_continue", transcript=text, source="voice")
                return "Я продолжаю слушать. Чтобы завершить разговор, скажите 'Хватит'."
            if effective_armed:
                self._runtime.session.armed_until = 0.0
                self._runtime.session.dialog_until = 0.0
                self.logger.log("followup_canceled", transcript=text)
                return "Отменила ожидание команды."
            return "ignored"

        decision = self.guard.evaluate(match.action)
        action_name = type(match.action).__name__
        self.logger.log(
            "guard_decision",
            action=action_name,
            verdict=decision.verdict,
            reason=decision.reason,
        )
        self._emit_event(
            "guard_decision",
            action=action_name,
            verdict=decision.verdict,
            reason=decision.reason,
        )
        if decision.verdict == "deny":
            return f"Действие заблокировано политикой. {decision.reason}".strip()
        if decision.verdict == "confirm":
            self._pending_confirmation = match.action
            self._pending_confirmation_until = now + self.assistant_settings.confirmation_timeout
            if not self._runtime.session.conversation_active:
                self._runtime.session.armed_until = 0.0
            self._emit_event("action_pending_confirmation", action=action_name)
            return "Подтвердите действие: скажите 'подтверждаю' или 'отмена'."

        if not self._runtime.session.conversation_active:
            self._runtime.session.armed_until = 0.0
        self._set_state(AssistantState.PROCESSING)
        self.logger.log("action_requested", action=action_name)
        self._emit_event("action_requested", action=action_name)
        self._emit_event("action_started", action=action_name)
        result = self.executor.execute(match.action)
        self.logger.log("action_executed", action=action_name, success=result.success)
        self._emit_event("action_executed", action=action_name, success=result.success, message=result.message)
        if not result.success:
            self._emit_event("action_failed", action=action_name, message=result.message)
        return result.message

    def _create_wake_detector(self) -> WakeDetector:
        detector = create_wake_detector(
            settings=self.app_settings.wake,
            parser=self.parser,
            sample_rate=self.audio_settings.sample_rate,
        )
        if detector.requires_transcript:
            self.logger.log("wake_detector_fallback", engine="stt")
            print("Wake engine: STT fallback (локальный). Для меньшего числа ложных срабатываний можно подключить openWakeWord-модель.")
        else:
            self.logger.log("wake_detector_ready", engine="openwakeword")
            print("Wake engine: openWakeWord.")
        return detector

    def _poll_wake_event(
        self,
        *,
        wake_detector: WakeDetector,
        recognizer: SpeechRecognizer,
        segment: bytes,
    ) -> WakeDetection | None:
        now = time.monotonic()
        if now < self._suppress_wake_until_ts:
            return None
        transcript = None
        if wake_detector.requires_transcript:
            if (now - self._last_wake_poll_ts) < self._wake_poll_min_interval_sec:
                return None
            self._last_wake_poll_ts = now
            wake_recognizer = self._get_wake_recognizer(main_recognizer=recognizer)
            transcript = wake_recognizer.transcribe(segment)
            if transcript and self.app_settings.diagnostics.verbose_runtime_events:
                print(f"Wake STT: {transcript}")
            if transcript:
                self._emit_event("transcript_partial", transcript=transcript, source="wake_stt")
        return wake_detector.poll_event(pcm_bytes=segment, transcript=transcript)

    def _on_wake_detected(
        self,
        detection: WakeDetection,
        *,
        recognizer: SpeechRecognizer,
        segment: bytes,
    ) -> None:
        self._set_state(AssistantState.WAKE_DETECTED)
        if not self._runtime.session.conversation_active:
            self._runtime.start_conversation()
            self.logger.log("conversation_started", source=detection.source)

        inline_transcript = detection.transcript
        if detection.source == "openwakeword":
            inline_transcript = recognizer.transcribe(segment) or inline_transcript

        if inline_transcript:
            reply = self.handle_text(inline_transcript)
        else:
            reply = FOLLOWUP_READY_REPLY
        self._emit_reply(reply)
        self.logger.log(
            "wake_detected",
            source=detection.source,
            confidence=detection.confidence,
            reply=reply,
        )
        self._emit_event(
            "wake_detected",
            source=detection.source,
            confidence=detection.confidence,
            transcript=inline_transcript or "",
            reply=reply,
        )

    def _emit_reply(self, reply: str) -> None:
        if reply == FOLLOWUP_READY_REPLY:
            self._set_state(AssistantState.LISTENING)
            self._emit_event("tts_cue")
            self.responder.cue_async()
            return
        self._set_state(AssistantState.RESPONDING)
        self._suppress_wake_until_ts = time.monotonic() + self._wake_suppression_after_tts_sec
        self._emit_event("tts_started", text=reply)
        self._speak_async(reply)

    def _speak_async(self, text: str) -> None:
        self.responder.speak_async(text)

    def _get_recognizer(self) -> SpeechRecognizer:
        if self._speech_recognizer is None:
            prompt_name = self.display_name
            wake_hint = ", ".join(self._wake_words[:4])
            whisper_prompt = (
                f"Голосовой ассистент {prompt_name}. "
                f"Слова активации: {wake_hint}. "
                "Обычная разговорная русская речь и короткие команды. "
                "Распознавай только реально сказанные слова, не придумывай команды и не подставляй сайты или приложения."
            )
            recognizer_settings = OfflineSpeechRecognizerSettings(
                sample_rate=self.audio_settings.sample_rate,
                model_path=self._model_path,
                stt_engine=self._stt_engine,
                whisper_model=self._whisper_model,
                whisper_model_path=self._whisper_model_path,
                whisper_device=self._whisper_device,
                whisper_vosk_threshold=self._whisper_vosk_threshold,
                whisper_initial_prompt=whisper_prompt,
            )
            try:
                self._speech_recognizer = create_speech_recognizer(recognizer_settings)
            except WhisperUnavailableError:
                if self._stt_engine != "whisper":
                    raise
                fallback_settings = replace(recognizer_settings, stt_engine="hybrid")
                self._stt_engine = "hybrid"
                print("Whisper недоступен, переключаюсь на hybrid/vosk режим.")
                self.logger.log("stt_fallback_to_hybrid")
                self._speech_recognizer = create_speech_recognizer(fallback_settings)
        return self._speech_recognizer

    def _get_wake_recognizer(self, *, main_recognizer: SpeechRecognizer) -> SpeechRecognizer:
        if self._wake_speech_recognizer is not None:
            return self._wake_speech_recognizer
        if self._wake_recognizer_uses_main:
            return main_recognizer
        wake_settings = OfflineSpeechRecognizerSettings(
            sample_rate=self.audio_settings.sample_rate,
            model_path=self._model_path,
            stt_engine="vosk",
        )
        try:
            self._wake_speech_recognizer = create_speech_recognizer(wake_settings)
            self.logger.log("wake_stt_recognizer_ready", engine="vosk")
            return self._wake_speech_recognizer
        except Exception as error:
            self._wake_recognizer_uses_main = True
            self.logger.log(
                "wake_stt_recognizer_fallback",
                fallback="main_recognizer",
                error=f"{type(error).__name__}: {error}",
            )
            return main_recognizer

    def _expire_pending_confirmation(self, now: float) -> None:
        if self._pending_confirmation is None:
            return
        if now <= self._pending_confirmation_until:
            return
        self._clear_pending_confirmation()

    def _clear_pending_confirmation(self) -> None:
        self._pending_confirmation = None
        self._pending_confirmation_until = 0.0

    def arm_for_followup(self, *, spoken_prompt: str | None = None) -> None:
        self._runtime.arm_followup(
            followup_timeout=self.assistant_settings.followup_timeout,
            dialog_timeout=self.assistant_settings.dialog_session_timeout,
        )
        prompt = (spoken_prompt or "").strip()
        if prompt and self.responder.settings.enabled:
            self._set_state(AssistantState.RESPONDING)
            self._suppress_wake_until_ts = time.monotonic() + self._wake_suppression_after_tts_sec
            self._emit_event("tts_started", text=prompt)
            self._speak_async(prompt)
            return
        self.responder.cue_async()

    def get_state(self) -> AssistantState:
        return self._runtime.get_state()

    def get_health(self) -> dict[str, object]:
        health = self._runtime.health()
        return {
            "state": health.state.value,
            "loop_ticks": health.loop_ticks,
            "restarted_loops": health.restarted_loops,
            "last_tick_ts": health.last_tick_ts,
            "last_error": health.last_error,
        }

    def _set_state(self, state: AssistantState) -> None:
        self._runtime.set_state(state)
        self._emit_event("runtime_state_changed", state=state.value)

    def _state_is(self, state: AssistantState) -> bool:
        return self._runtime.get_state() == state

    def _emit_event(self, event_type: str, **payload: Any) -> None:
        callback = self._event_callback
        if callback is None:
            return
        try:
            callback(event_type, payload)
        except Exception:
            return
