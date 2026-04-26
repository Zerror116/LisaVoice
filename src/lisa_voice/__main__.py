from __future__ import annotations

import argparse
from dataclasses import replace
import os
from pathlib import Path
import sys

from lisa_voice.api_server import ApiServerSettings, run_api_server
from lisa_voice.assistant import AssistantSettings, LisaVoiceAssistant
from lisa_voice.audio import AudioDeviceManager
from lisa_voice.build_runtime import build_desktop_artifact
from lisa_voice.model_manager import MODEL_CATALOG, download_model
from lisa_voice.profiles import PROFILES, resolve_profile
from lisa_voice.settings import (
    AppSettings,
    AssistantIdentitySettings,
    AudioRuntimeSettings,
    DialogRuntimeSettings,
    SecurityRuntimeSettings,
    SettingsStore,
    SettingsStoreSettings,
    WakeEngineRuntimeSettings,
)
from lisa_voice.stt import ModelNotFoundError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Voice assistant with configurable wake names.",
    )
    parser.add_argument(
        "--settings-path",
        type=Path,
        help="Path to persistent settings.json file.",
    )
    parser.add_argument(
        "--save-settings",
        action="store_true",
        help="Persist CLI overrides into settings file.",
    )
    parser.add_argument(
        "--text",
        help="Process a text command instead of microphone audio.",
    )
    parser.add_argument(
        "--armed",
        action="store_true",
        help="Treat --text as a follow-up command after wake word activation.",
    )
    parser.add_argument(
        "--model-path",
        type=Path,
        help="Path to local Vosk model directory.",
    )
    parser.add_argument(
        "--stt-engine",
        choices=["hybrid", "vosk", "whisper"],
        default=None,
        help="Speech recognition engine. hybrid = Vosk + Whisper fallback.",
    )
    parser.add_argument(
        "--whisper-model",
        default=None,
        help="Whisper model size/name for whisper/hybrid modes.",
    )
    parser.add_argument(
        "--whisper-model-path",
        type=Path,
        help="Custom path to a local Whisper model directory.",
    )
    parser.add_argument(
        "--whisper-device",
        choices=["auto", "cpu"],
        default=None,
        help="Device for Whisper mode.",
    )
    parser.add_argument(
        "--whisper-vosk-threshold",
        type=float,
        default=0.86,
        help="Hybrid mode threshold: higher values prefer Whisper fallback.",
    )
    parser.add_argument(
        "--download-model",
        choices=sorted(MODEL_CATALOG.keys()),
        help="Download a Vosk model into ./models and exit.",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        help="Custom directory for model download.",
    )
    parser.add_argument(
        "--no-voice",
        action="store_true",
        help="Disable spoken responses (TTS).",
    )
    parser.add_argument(
        "--no-listening-cue",
        action="store_true",
        help="Disable short sound cue after wake word.",
    )
    parser.add_argument(
        "--ai-model",
        help="LLM model for AI core (overrides LISA_AI_MODEL).",
    )
    parser.add_argument(
        "--ai-base-url",
        help="OpenAI-compatible base URL for local/remote LLM (overrides LISA_AI_BASE_URL).",
    )
    parser.add_argument(
        "--ai-api-key",
        help="API key for OpenAI-compatible provider (overrides OPENAI_API_KEY).",
    )
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES.keys()),
        help="Performance profile: fast, balanced, quality, server.",
    )
    parser.add_argument(
        "--lang",
        choices=["ru", "en"],
        help="Assistant response language.",
    )
    parser.add_argument(
        "--speaker-verify",
        action="store_true",
        help="Enable lightweight speaker verification.",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="Run HTTP API server mode (text commands).",
    )
    parser.add_argument(
        "--http-host",
        default="127.0.0.1",
        help="HTTP API host.",
    )
    parser.add_argument(
        "--http-port",
        type=int,
        default=8765,
        help="HTTP API port.",
    )
    parser.add_argument(
        "--http-token",
        help="API token for HTTP mode (Bearer token or X-API-Key).",
    )
    parser.add_argument(
        "--http-token-file",
        help="Path to file with one HTTP token per line (for rotation).",
    )
    parser.add_argument(
        "--http-tokens",
        help="Comma-separated extra HTTP tokens.",
    )
    parser.add_argument(
        "--http-scoped-tokens",
        help="Scoped tokens map: token=sc1,sc2;token2=*",
    )
    parser.add_argument(
        "--http-rate-limit",
        type=int,
        default=60,
        help="HTTP rate limit per client IP (requests/minute).",
    )
    parser.add_argument(
        "--auto-backup-hour",
        type=int,
        help="Enable daily auto-backup at given hour (0-23).",
    )
    parser.add_argument(
        "--backup-retention",
        type=int,
        help="How many backup zip files to keep.",
    )
    parser.add_argument(
        "--followup-timeout",
        type=float,
        default=None,
        help="Seconds to wait for command after wake word.",
    )
    parser.add_argument(
        "--display-name",
        help="Assistant display name (e.g. Энигма or Лиса).",
    )
    parser.add_argument(
        "--wake-mode",
        choices=["dual", "enigma_only", "lisa_only"],
        help="Wake mode: dual / enigma_only / lisa_only.",
    )
    parser.add_argument(
        "--wake-names",
        help="Comma-separated wake names to use (e.g. Энигма,Лиса).",
    )
    parser.add_argument(
        "--wake-engine",
        choices=["openwakeword", "stt"],
        help="Wake engine provider.",
    )
    parser.add_argument(
        "--wake-model-dir",
        help="Path to openWakeWord model directory (.onnx/.tflite).",
    )
    parser.add_argument(
        "--wake-threshold",
        type=float,
        help="Wake confidence threshold (0.05..0.99).",
    )
    parser.add_argument(
        "--input-device-id",
        type=int,
        help="Audio input device id (from --list-audio-devices).",
    )
    parser.add_argument(
        "--output-device-id",
        type=int,
        help="Preferred audio output device id for future-compatible configs.",
    )
    parser.add_argument(
        "--list-audio-devices",
        action="store_true",
        help="Print available audio input/output devices and exit.",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Run desktop window + tray shell (PySide6 required).",
    )
    parser.add_argument(
        "--desktop-window",
        action="store_true",
        help="Run desktop window + tray shell (explicit mode).",
    )
    parser.add_argument(
        "--tray-only",
        action="store_true",
        help="Run tray/menu bar shell without opening main window.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Disable desktop UI and run console/headless assistant mode.",
    )
    parser.add_argument(
        "--theme",
        choices=["auto", "light", "dark"],
        help="Desktop theme mode.",
    )
    parser.add_argument(
        "--accent-color",
        help="Desktop accent color name or #hex value.",
    )
    parser.add_argument(
        "--animation-level",
        choices=["off", "low", "medium", "high"],
        help="Desktop animation intensity.",
    )
    parser.add_argument(
        "--reduce-motion",
        action="store_true",
        help="Reduce desktop UI motion and transitions.",
    )
    parser.add_argument(
        "--contrast-mode",
        choices=["normal", "high"],
        help="Desktop contrast mode.",
    )
    parser.add_argument(
        "--startup-view",
        choices=["dashboard", "voice", "logs"],
        help="Main desktop tab to open on app startup.",
    )
    parser.add_argument(
        "--skip-setup-wizard",
        action="store_true",
        help="Skip first-run desktop setup wizard for this launch.",
    )
    parser.add_argument(
        "--policy-profile",
        choices=["safe", "full_access"],
        help="Security policy profile.",
    )
    parser.add_argument(
        "--hotkey",
        help="Global hotkey for manual activation (desktop mode).",
    )
    parser.add_argument(
        "--dialog-session-timeout",
        type=float,
        help="Dialog session timeout in seconds.",
    )
    parser.add_argument(
        "--confirmation-timeout",
        type=float,
        help="Timeout for confirmations in seconds.",
    )
    parser.add_argument(
        "--no-barge-in",
        action="store_true",
        help="Disable voice barge-in while assistant is responding.",
    )
    parser.add_argument(
        "--build-on-start",
        action="store_true",
        help="Build desktop artifact before assistant startup.",
    )
    parser.add_argument(
        "--build-to-desktop",
        action="store_true",
        help="Copy built artifact to Desktop after build.",
    )
    parser.add_argument(
        "--build-only",
        action="store_true",
        help="Only build artifact (optionally copy to Desktop) and exit.",
    )
    return parser


def _parse_csv_values(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    values = [value.strip() for value in raw.split(",")]
    cleaned = [value for value in values if value]
    return cleaned or None


def _build_effective_settings(base: AppSettings, args: argparse.Namespace) -> AppSettings:
    identity = base.assistant_identity
    audio = base.audio
    dialog = base.dialog
    wake = base.wake
    security = base.security
    desktop = base.desktop

    if args.display_name or args.wake_mode or args.wake_names:
        identity = AssistantIdentitySettings(
            display_name=args.display_name or identity.display_name,
            wake_names=_parse_csv_values(args.wake_names) or identity.wake_names,
            aliases=identity.aliases,
            pronunciation_variants=identity.pronunciation_variants,
            active_wake_mode=args.wake_mode or identity.active_wake_mode,
        )

    if args.wake_engine or args.wake_model_dir or args.wake_threshold is not None:
        wake = WakeEngineRuntimeSettings(
            engine=args.wake_engine or wake.engine,
            model_dir=args.wake_model_dir if args.wake_model_dir is not None else wake.model_dir,
            threshold=(
                max(0.05, min(0.99, float(args.wake_threshold)))
                if args.wake_threshold is not None
                else wake.threshold
            ),
            cooldown_ms=wake.cooldown_ms,
        )

    if args.input_device_id is not None or args.output_device_id is not None:
        audio = AudioRuntimeSettings(
            input_device_id=args.input_device_id if args.input_device_id is not None else audio.input_device_id,
            output_device_id=args.output_device_id if args.output_device_id is not None else audio.output_device_id,
            silence_threshold=audio.silence_threshold,
            noise_gate_level=audio.noise_gate_level,
            normalize_audio=audio.normalize_audio,
            target_rms=audio.target_rms,
            max_gain=audio.max_gain,
        )

    if (
        args.followup_timeout is not None
        or args.dialog_session_timeout is not None
        or args.confirmation_timeout is not None
        or args.no_listening_cue
        or args.no_voice
        or args.no_barge_in
    ):
        dialog = DialogRuntimeSettings(
            followup_timeout=(
                max(3.0, min(45.0, float(args.followup_timeout)))
                if args.followup_timeout is not None
                else dialog.followup_timeout
            ),
            listening_cue_enabled=False if args.no_listening_cue else dialog.listening_cue_enabled,
            voice_enabled=False if args.no_voice else dialog.voice_enabled,
            confirmation_timeout=(
                max(3.0, min(60.0, float(args.confirmation_timeout)))
                if args.confirmation_timeout is not None
                else dialog.confirmation_timeout
            ),
            barge_in_enabled=False if args.no_barge_in else dialog.barge_in_enabled,
            dialog_session_timeout=(
                max(5.0, min(90.0, float(args.dialog_session_timeout)))
                if args.dialog_session_timeout is not None
                else dialog.dialog_session_timeout
            ),
        )

    if args.policy_profile:
        security = SecurityRuntimeSettings(
            policy_profile=args.policy_profile,
            confirm_shell_commands=security.confirm_shell_commands,
            confirm_file_destructive=security.confirm_file_destructive,
            allow_network_sensitive_actions=security.allow_network_sensitive_actions,
        )

    if args.hotkey:
        desktop = replace(
            desktop,
            hotkey=args.hotkey.strip() or desktop.hotkey,
        )
    if args.profile:
        desktop = replace(
            desktop,
            runtime_profile=args.profile,
        )
    if (
        args.theme
        or args.accent_color
        or args.animation_level
        or args.reduce_motion
        or args.contrast_mode
        or args.startup_view
        or args.skip_setup_wizard
    ):
        desktop = replace(
            desktop,
            theme_mode=args.theme or desktop.theme_mode,
            accent_color=(args.accent_color.strip() if args.accent_color else desktop.accent_color),
            animation_level=args.animation_level or desktop.animation_level,
            reduce_motion=True if args.reduce_motion else desktop.reduce_motion,
            contrast_mode=args.contrast_mode or desktop.contrast_mode,
            startup_view=args.startup_view or desktop.startup_view,
            show_setup_wizard_on_start=False if args.skip_setup_wizard else desktop.show_setup_wizard_on_start,
        )
    if args.build_on_start or args.build_to_desktop:
        desktop = replace(
            desktop,
            build_on_start=True if args.build_on_start else desktop.build_on_start,
            build_to_desktop=True if args.build_to_desktop else desktop.build_to_desktop,
        )

    return AppSettings(
        version=base.version,
        assistant_identity=identity,
        audio=audio,
        dialog=dialog,
        wake=wake,
        security=security,
        diagnostics=base.diagnostics,
        desktop=desktop,
    )


def main() -> None:
    args = build_parser().parse_args()
    desktop_window_requested = bool(args.desktop or args.desktop_window)
    tray_only_requested = bool(args.tray_only)
    if getattr(sys, "frozen", False) and not args.headless and not (
        desktop_window_requested
        or tray_only_requested
        or args.text
        or args.http
        or args.list_audio_devices
        or args.download_model
        or args.build_only
    ):
        # In packaged app mode launch window+tray shell by default.
        desktop_window_requested = True

    store_settings = SettingsStoreSettings(path=args.settings_path.expanduser()) if args.settings_path else None
    settings_store = SettingsStore(store_settings)
    persistent_settings = settings_store.load()

    if args.list_audio_devices:
        print("Input devices:")
        for item in AudioDeviceManager.list_input_devices():
            print(f"  [{item['id']}] {item['name']} (in={item['max_input_channels']})")
        print("Output devices:")
        for item in AudioDeviceManager.list_output_devices():
            print(f"  [{item['id']}] {item['name']} (out={item['max_output_channels']})")
        return

    if args.download_model:
        model_path = download_model(args.download_model, models_dir=args.models_dir)
        print(f"Модель готова: {model_path}")
        return

    effective_settings = _build_effective_settings(persistent_settings, args)
    if args.save_settings:
        settings_store.save(effective_settings)

    project_root = Path(__file__).resolve().parents[2]
    build_on_start = bool(args.build_on_start or effective_settings.desktop.build_on_start)
    build_to_desktop = bool(args.build_to_desktop or effective_settings.desktop.build_to_desktop)
    if build_on_start or args.build_only:
        build_result = build_desktop_artifact(
            project_root=project_root,
            copy_to_desktop=build_to_desktop,
            python_bin=sys.executable,
        )
        print(build_result.message)
        if args.build_only:
            if not build_result.ok:
                raise SystemExit(1)
            return

    profile = resolve_profile(effective_settings.desktop.runtime_profile)

    if args.ai_model:
        os.environ["LISA_AI_MODEL"] = args.ai_model
    if args.ai_base_url:
        os.environ["LISA_AI_BASE_URL"] = args.ai_base_url
    if args.ai_api_key:
        os.environ["OPENAI_API_KEY"] = args.ai_api_key
    if args.lang:
        os.environ["LISA_ASSISTANT_LANG"] = args.lang
    if args.http_token:
        os.environ["LISA_HTTP_TOKEN"] = args.http_token
    if args.http_token_file:
        os.environ["LISA_HTTP_TOKEN_FILE"] = args.http_token_file
    if args.http_tokens:
        os.environ["LISA_HTTP_TOKENS"] = args.http_tokens
    if args.http_scoped_tokens:
        os.environ["LISA_HTTP_TOKENS_SCOPED"] = args.http_scoped_tokens
    if args.auto_backup_hour is not None:
        os.environ["LISA_AUTO_BACKUP_HOUR"] = str(max(0, min(23, args.auto_backup_hour)))
    if args.backup_retention is not None:
        os.environ["LISA_BACKUP_RETENTION"] = str(max(1, args.backup_retention))

    stt_engine = args.stt_engine or profile.stt_engine
    whisper_model = args.whisper_model or profile.whisper_model
    whisper_device = args.whisper_device or profile.whisper_device

    if not args.headless and (desktop_window_requested or tray_only_requested):
        try:
            from lisa_voice.desktop import run_desktop_shell
        except Exception as error:
            print(f"Desktop shell недоступен: {error}")
            return
        try:
            run_desktop_shell(
                settings_store=settings_store,
                app_settings=effective_settings,
                model_path=args.model_path,
                profile_name=profile.name,
                stt_engine_override=args.stt_engine,
                whisper_model_override=args.whisper_model,
                whisper_model_path=args.whisper_model_path,
                whisper_device_override=args.whisper_device,
                whisper_vosk_threshold=max(0.5, min(0.99, float(args.whisper_vosk_threshold))),
                speaker_verification=args.speaker_verify,
                show_main_window=desktop_window_requested and not tray_only_requested,
                tray_only=tray_only_requested,
                skip_setup_wizard=args.skip_setup_wizard,
            )
        except Exception as error:
            print(f"Desktop shell недоступен: {error}")
        return

    assistant = LisaVoiceAssistant(
        settings_store=settings_store,
        app_settings=effective_settings,
        assistant_settings=AssistantSettings(
            followup_timeout=effective_settings.dialog.followup_timeout,
            confirmation_timeout=effective_settings.dialog.confirmation_timeout,
            dialog_session_timeout=effective_settings.dialog.dialog_session_timeout,
        ),
        model_path=args.model_path,
        stt_engine=stt_engine,
        whisper_model=whisper_model,
        whisper_model_path=args.whisper_model_path,
        whisper_device=whisper_device,
        whisper_vosk_threshold=max(0.5, min(0.99, float(args.whisper_vosk_threshold))),
        listening_cue_enabled=effective_settings.dialog.listening_cue_enabled,
        voice_enabled=effective_settings.dialog.voice_enabled,
        speaker_verification=args.speaker_verify,
    )

    if args.text:
        result = assistant.handle_text(args.text, armed=args.armed)
        print(result)
        return

    if args.http:
        run_api_server(
            assistant,
            ApiServerSettings(
                host=args.http_host,
                port=max(1, min(65535, args.http_port)),
                auth_token=args.http_token,
                rate_limit_per_minute=max(1, min(10_000, args.http_rate_limit)),
            ),
        )
        return

    try:
        assistant.run()
    except ModelNotFoundError as error:
        print(error)
    except KeyboardInterrupt:
        print("\nОстановлено пользователем.")


if __name__ == "__main__":
    main()
