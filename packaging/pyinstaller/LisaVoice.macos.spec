# PyInstaller spec for macOS .app build

from pathlib import Path

block_cipher = None
from PyInstaller.utils.hooks import collect_all

PROJECT_ROOT = Path(SPECPATH).resolve().parents[1]
ENTRY_SCRIPT = str(PROJECT_ROOT / "main.py")

vosk_datas, vosk_binaries, vosk_hidden = collect_all('vosk')
ddgs_datas, ddgs_binaries, ddgs_hidden = collect_all('ddgs')
openwakeword_datas, openwakeword_binaries, openwakeword_hidden = collect_all('openwakeword')
faster_whisper_datas, faster_whisper_binaries, faster_whisper_hidden = collect_all('faster_whisper')
project_models = PROJECT_ROOT / "models"
runtime_assets = PROJECT_ROOT / "src" / "lisa_voice" / "assets"
macos_icon = PROJECT_ROOT / "packaging" / "assets" / "LisaVoice.icns"
extra_datas = [*vosk_datas, *ddgs_datas, *openwakeword_datas, *faster_whisper_datas]
if project_models.exists():
    extra_datas.append((str(project_models), "models"))
if runtime_assets.exists():
    extra_datas.append((str(runtime_assets), "assets"))

a = Analysis(
    [ENTRY_SCRIPT],
    pathex=[str(PROJECT_ROOT), str(PROJECT_ROOT / "src")],
    binaries=[*vosk_binaries, *ddgs_binaries, *openwakeword_binaries, *faster_whisper_binaries],
    datas=extra_datas,
    hiddenimports=[
        'lisa_voice.desktop',
        'lisa_voice.hotkeys',
        'lisa_voice.ui',
        'lisa_voice.ui.audio_meter',
        'lisa_voice.ui.dialogs',
        'lisa_voice.ui.theme',
        'lisa_voice.wake',
        'faster_whisper',
        *vosk_hidden,
        *ddgs_hidden,
        *openwakeword_hidden,
        *faster_whisper_hidden,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LisaVoice',
    debug=False,
    strip=False,
    upx=True,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name='LisaVoice',
)

app = BUNDLE(
    coll,
    name='LisaVoice.app',
    bundle_identifier='com.lisavoice.assistant',
    icon=str(macos_icon) if macos_icon.exists() else None,
    info_plist={
        "NSMicrophoneUsageDescription": "LisaVoice использует микрофон для голосовых команд и проверки микрофона.",
    },
)
