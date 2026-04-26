from lisa_voice.actions import AskAction, ExecutionResult, SystemAction
from lisa_voice.assistant import LisaVoiceAssistant
from lisa_voice.stt import WhisperUnavailableError


class FakeExecutor:
    def __init__(self) -> None:
        self.actions = []

    def execute(self, action):
        self.actions.append(action)
        return ExecutionResult(True, "ok")


def test_requires_confirmation_for_dangerous_system_action() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    first_reply = assistant.handle_text("Энигма перезагрузи компьютер")
    second_reply = assistant.handle_text("подтверждаю")

    assert "Подтвердите действие" in first_reply
    assert second_reply == "ok"
    assert len(executor.actions) == 1
    assert isinstance(executor.actions[0], SystemAction)
    assert executor.actions[0].command == "restart"


def test_cancel_dangerous_action() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    assistant.handle_text("Энигма выключи компьютер")
    reply = assistant.handle_text("отмена")

    assert reply == "Команда отменена."
    assert executor.actions == []


def test_wake_word_followup_command() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    wake_reply = assistant.handle_text("Энигма")
    command_reply = assistant.handle_text("Открой ютуб")

    assert wake_reply == "Слушаю команду."
    assert command_reply == "ok"
    assert len(executor.actions) == 1


def test_cancel_armed_followup_mode() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    assistant.arm_for_followup()
    cancel_reply = assistant.handle_text("стоп")
    command_reply = assistant.handle_text("Открой ютуб")

    assert cancel_reply == "Отменила ожидание команды."
    assert command_reply == "ignored"


def test_wake_word_starts_persistent_conversation_mode() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    wake_reply = assistant.handle_text("Энигма")
    first_reply = assistant.handle_text("Открой ютуб")
    second_reply = assistant.handle_text("который час")

    assert wake_reply == "Слушаю команду."
    assert first_reply == "ok"
    assert second_reply == "ok"
    assert assistant._runtime.session.conversation_active is True
    assert len(executor.actions) == 2


def test_conversation_stops_on_hvatit() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    assistant.handle_text("Энигма")
    assistant.handle_text("Открой ютуб")
    stop_reply = assistant.handle_text("Хватит")
    next_reply = assistant.handle_text("который час")

    assert stop_reply == "Хорошо, жду, когда позовете меня снова."
    assert next_reply == "ignored"
    assert assistant._runtime.session.conversation_active is False
    assert len(executor.actions) == 1


def test_inline_wake_command_keeps_conversation_active() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    first_reply = assistant.handle_text("Энигма открой ютуб")
    second_reply = assistant.handle_text("который час")

    assert first_reply == "ok"
    assert second_reply == "ok"
    assert assistant._runtime.session.conversation_active is True
    assert len(executor.actions) == 2


def test_stop_does_not_end_persistent_conversation() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    assistant.handle_text("Энигма")
    stop_reply = assistant.handle_text("стоп")
    next_reply = assistant.handle_text("который час")

    assert stop_reply == "Я продолжаю слушать. Чтобы завершить разговор, скажите 'Хватит'."
    assert next_reply == "ok"
    assert assistant._runtime.session.conversation_active is True


def test_freeform_question_is_routed_to_action_executor() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    reply = assistant.handle_text("Энигма сколько будет два плюс два")

    assert reply == "ok"
    assert isinstance(executor.actions[0], AskAction)


def test_whisper_mode_falls_back_to_hybrid_if_dependency_missing(monkeypatch) -> None:
    assistant = LisaVoiceAssistant(stt_engine="whisper", voice_enabled=False)
    calls: list[str] = []

    def fake_create_speech_recognizer(settings):
        calls.append(settings.stt_engine)
        if settings.stt_engine == "whisper":
            raise WhisperUnavailableError("faster-whisper missing")
        return object()

    monkeypatch.setattr("lisa_voice.assistant.create_speech_recognizer", fake_create_speech_recognizer)
    recognizer = assistant._get_recognizer()

    assert recognizer is not None
    assert calls == ["whisper", "hybrid"]


def test_shell_command_blocked_in_safe_mode() -> None:
    executor = FakeExecutor()
    assistant = LisaVoiceAssistant(executor=executor, voice_enabled=False)

    reply = assistant.handle_text("Энигма выполни команду echo test")

    assert "заблокировано политикой" in reply.lower()
    assert executor.actions == []


def test_wake_recognizer_uses_dedicated_vosk_when_available(monkeypatch) -> None:
    assistant = LisaVoiceAssistant(voice_enabled=False)
    main_recognizer = object()
    calls: list[str] = []
    dedicated_wake = object()

    def fake_create_speech_recognizer(settings):
        calls.append(settings.stt_engine)
        if settings.stt_engine == "vosk":
            return dedicated_wake
        return main_recognizer

    monkeypatch.setattr("lisa_voice.assistant.create_speech_recognizer", fake_create_speech_recognizer)
    wake_recognizer = assistant._get_wake_recognizer(main_recognizer=main_recognizer)

    assert calls == ["vosk"]
    assert wake_recognizer is dedicated_wake


def test_wake_recognizer_falls_back_to_main_recognizer(monkeypatch) -> None:
    assistant = LisaVoiceAssistant(voice_enabled=False)
    main_recognizer = object()
    calls: list[str] = []

    def fake_create_speech_recognizer(settings):
        calls.append(settings.stt_engine)
        raise RuntimeError("vosk init failed")

    monkeypatch.setattr("lisa_voice.assistant.create_speech_recognizer", fake_create_speech_recognizer)
    wake_recognizer_first = assistant._get_wake_recognizer(main_recognizer=main_recognizer)
    wake_recognizer_second = assistant._get_wake_recognizer(main_recognizer=main_recognizer)

    assert calls == ["vosk"]
    assert wake_recognizer_first is main_recognizer
    assert wake_recognizer_second is main_recognizer


def test_emit_reply_sets_wake_suppression_after_tts() -> None:
    assistant = LisaVoiceAssistant(voice_enabled=False)
    assistant._emit_reply("Тестовый ответ")
    assert assistant._suppress_wake_until_ts > 0.0


def test_whisper_prompt_is_neutral(monkeypatch) -> None:
    assistant = LisaVoiceAssistant(stt_engine="hybrid", voice_enabled=False)
    captured_prompts: list[str] = []

    def fake_create_speech_recognizer(settings):
        captured_prompts.append(settings.whisper_initial_prompt)
        return object()

    monkeypatch.setattr("lisa_voice.assistant.create_speech_recognizer", fake_create_speech_recognizer)
    assistant._get_recognizer()

    prompt = captured_prompts[0].lower()
    assert "ютуб" not in prompt
    assert "github" not in prompt
    assert "стим" not in prompt
