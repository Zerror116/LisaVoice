import platform
from lisa_voice.tts import TtsSettings, VoiceResponder


def test_listening_cue_macos(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(VoiceResponder, "_play_generated_tone", lambda self: False)
    monkeypatch.setattr(VoiceResponder, "_run_process", lambda self, command: calls.append(command) or True)

    responder = VoiceResponder(TtsSettings(enabled=False, listening_cue_enabled=True))
    responder.listening_cue()

    assert calls
    assert calls[0][0] == "afplay"


def test_listening_cue_windows(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(VoiceResponder, "_play_generated_tone", lambda self: False)
    monkeypatch.setattr(VoiceResponder, "_run_process", lambda self, command: calls.append(command) or True)

    responder = VoiceResponder(TtsSettings(enabled=False, listening_cue_enabled=True))
    responder.listening_cue()

    assert calls
    assert calls[0][0] == "powershell.exe"
