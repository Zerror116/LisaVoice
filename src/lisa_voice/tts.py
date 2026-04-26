from __future__ import annotations

from dataclasses import dataclass
from queue import Empty, Queue
import platform
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import wave

import numpy as np
import sounddevice as sd


@dataclass(frozen=True)
class TtsSettings:
    enabled: bool = True
    macos_voice: str | None = None
    output_device_id: int | None = None
    listening_cue_enabled: bool = True
    listening_cue_frequency_hz: int = 880
    listening_cue_duration_ms: int = 180
    macos_listening_sound: str = "/System/Library/Sounds/Ping.aiff"


class VoiceResponder:
    def __init__(self, settings: TtsSettings | None = None) -> None:
        self.settings = settings or TtsSettings()
        self.system_name = platform.system()
        self._queue: Queue[tuple[str, str]] = Queue()
        self._worker: threading.Thread | None = None
        self._stop_worker = threading.Event()
        self._interrupt_request = threading.Event()
        self._process_lock = threading.Lock()
        self._current_process: subprocess.Popen[str] | None = None

    def speak(self, text: str) -> None:
        if not self.settings.enabled:
            return
        if not text.strip():
            return

        self._interrupt_request.clear()
        if self.system_name == "Darwin":
            self._run_process(self._macos_speak_command(text))
            return
        if self.system_name == "Windows":
            self._speak_windows(text)
            return

    def listening_cue(self) -> None:
        if not self.settings.listening_cue_enabled:
            return
        self._interrupt_request.clear()
        if self.system_name == "Darwin":
            self._play_macos_cue()
            return
        if self.system_name == "Windows":
            self._play_windows_cue()
            return
        self._play_terminal_bell()

    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stop_worker.clear()
        self._worker = threading.Thread(target=self._worker_loop, name="lisa-tts", daemon=True)
        self._worker.start()

    def shutdown(self) -> None:
        self._stop_worker.set()
        self._queue.put(("noop", ""))
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        self._worker = None
        self.interrupt()

    def speak_async(self, text: str) -> None:
        if not text.strip():
            return
        self.start()
        self._queue.put(("speak", text))

    def cue_async(self) -> None:
        self.start()
        self._queue.put(("cue", ""))

    def interrupt(self) -> None:
        self._interrupt_request.set()
        with self._process_lock:
            process = self._current_process
        if process is not None:
            try:
                process.terminate()
            except Exception:
                return

    def is_busy(self) -> bool:
        with self._process_lock:
            process = self._current_process
        if process is not None and process.poll() is None:
            return True
        return not self._queue.empty()

    def _worker_loop(self) -> None:
        while not self._stop_worker.is_set():
            try:
                event, payload = self._queue.get(timeout=0.2)
            except Empty:
                continue
            if event == "noop":
                continue
            if event == "speak":
                self.speak(payload)
            elif event == "cue":
                self.listening_cue()

    def _macos_speak_command(self, text: str) -> list[str]:
        command = ["say"]
        if self.settings.macos_voice:
            command.extend(["-v", self.settings.macos_voice])
        command.append(text)
        return command

    def _speak_windows(self, text: str) -> None:
        if self.settings.output_device_id is not None:
            with tempfile.NamedTemporaryFile(prefix="lisa_tts_", suffix=".wav", delete=False) as temp_file:
                wav_path = Path(temp_file.name)
            escaped_path = str(wav_path).replace("'", "''")
            escaped_text = text.replace("'", "''")
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                f"$speaker.SetOutputToWaveFile('{escaped_path}');"
                f"$speaker.Speak('{escaped_text}');"
                "$speaker.Dispose();"
            )
            try:
                self._run_process(["powershell.exe", "-NoProfile", "-Command", script])
                self._play_wave_file(wav_path)
            finally:
                wav_path.unlink(missing_ok=True)
            return

        escaped = text.replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"$speaker.Speak('{escaped}');"
        )
        self._run_process(["powershell.exe", "-NoProfile", "-Command", script])

    def _play_macos_cue(self) -> None:
        if self._play_generated_tone():
            return
        sound_path = self.settings.macos_listening_sound.strip()
        if sound_path:
            try:
                self._run_process(["afplay", sound_path])
                return
            except Exception:
                pass
        self._play_terminal_bell()

    def _play_windows_cue(self) -> None:
        if self._play_generated_tone():
            return
        hz = max(200, min(3000, int(self.settings.listening_cue_frequency_hz)))
        ms = max(60, min(2000, int(self.settings.listening_cue_duration_ms)))
        script = f"[console]::beep({hz}, {ms})"
        try:
            self._run_process(["powershell.exe", "-NoProfile", "-Command", script])
            return
        except Exception:
            pass
        self._play_terminal_bell()

    def _play_generated_tone(self) -> bool:
        try:
            hz = max(200, min(3000, int(self.settings.listening_cue_frequency_hz)))
            duration_sec = max(0.06, min(2.0, float(self.settings.listening_cue_duration_ms) / 1000.0))
            sample_rate = 24000
            samples = np.arange(int(sample_rate * duration_sec), dtype=np.float32)
            wave_data = (0.25 * np.sin(2.0 * np.pi * hz * samples / sample_rate)).astype(np.float32)
            sd.play(
                wave_data,
                samplerate=sample_rate,
                device=self.settings.output_device_id,
            )
            sd.wait()
            return True
        except Exception:
            return False

    def _play_wave_file(self, path: Path) -> None:
        with wave.open(str(path), "rb") as handle:
            nchannels = handle.getnchannels()
            framerate = handle.getframerate()
            sampwidth = handle.getsampwidth()
            raw = handle.readframes(handle.getnframes())
        if sampwidth != 2:
            return
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if nchannels > 1:
            data = data.reshape(-1, nchannels)
        sd.play(data, samplerate=framerate, device=self.settings.output_device_id)
        sd.wait()

    def _run_process(self, command: list[str]) -> bool:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except Exception:
            return False
        with self._process_lock:
            self._current_process = process
        try:
            while True:
                if self._interrupt_request.is_set():
                    try:
                        process.terminate()
                    except Exception:
                        pass
                result = process.poll()
                if result is not None:
                    return result == 0
                time.sleep(0.05)
        finally:
            with self._process_lock:
                self._current_process = None
            self._interrupt_request.clear()

    @staticmethod
    def _play_terminal_bell() -> None:
        # Fallback cue for environments without platform audio command.
        print("\a", end="", flush=True, file=sys.stdout)
