from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys


@dataclass(frozen=True)
class BuildResult:
    ok: bool
    message: str
    artifact_path: Path | None = None
    desktop_path: Path | None = None


def detect_desktop_artifact(*, project_root: Path) -> Path | None:
    root = project_root.expanduser().resolve()
    system_name = platform.system()
    if system_name == "Darwin":
        executable = Path(sys.executable).resolve()
        if executable.name == "LisaVoice" and executable.parent.name == "MacOS":
            bundle = executable.parents[2]
            if bundle.suffix == ".app" and bundle.exists():
                return bundle
        primary = root / "dist" / "LisaVoice.app"
        nested = root / "dist" / "LisaVoice" / "LisaVoice.app"
        if primary.exists():
            return primary
        if nested.exists():
            return nested
        return None
    if system_name == "Windows":
        executable = Path(sys.executable).resolve()
        if executable.name.lower() == "lisavoice.exe" and executable.exists():
            return executable
        artifact = root / "dist" / "LisaVoice.exe"
        return artifact if artifact.exists() else None
    return None


def copy_artifact_to_desktop(artifact: Path) -> tuple[bool, str, Path | None]:
    desktop = Path.home() / "Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    destination = desktop / artifact.name
    try:
        if destination.exists():
            if destination.is_dir():
                shutil.rmtree(destination)
            else:
                destination.unlink()
        if artifact.is_dir():
            if platform.system() == "Darwin" and artifact.suffix == ".app":
                completed = subprocess.run(
                    ["ditto", str(artifact), str(destination)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if completed.returncode != 0:
                    output = (completed.stderr or completed.stdout or "").strip()
                    raise RuntimeError(output or "ditto завершился с ошибкой")
            else:
                shutil.copytree(artifact, destination)
        else:
            shutil.copy2(artifact, destination)
    except Exception as error:
        return False, f"Не удалось скопировать на Desktop: {error}", None
    return True, f"Артефакт скопирован на Desktop: {destination}", destination


def build_desktop_artifact(
    *,
    project_root: Path,
    copy_to_desktop: bool = False,
    python_bin: str | None = None,
) -> BuildResult:
    system_name = platform.system()
    python_executable = python_bin or sys.executable
    root = project_root.expanduser().resolve()

    if system_name == "Darwin":
        script = root / "scripts" / "build_macos.sh"
        if not script.exists():
            return BuildResult(False, f"Скрипт сборки не найден: {script}")
        try:
            completed = subprocess.run(
                [str(script)],
                cwd=str(root),
                env={**os.environ, "PYTHON_BIN": python_executable},
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as error:
            return BuildResult(False, f"Ошибка запуска build script: {error}")
        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip()
            tail = output[-1000:] if output else "unknown build error"
            return BuildResult(False, f"Сборка macOS не удалась: {tail}")
        artifact = detect_desktop_artifact(project_root=root)

    elif system_name == "Windows":
        script = root / "scripts" / "build_windows.ps1"
        if not script.exists():
            return BuildResult(False, f"Скрипт сборки не найден: {script}")
        try:
            completed = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                    "-Python",
                    python_executable,
                ],
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as error:
            return BuildResult(False, f"Ошибка запуска build script: {error}")
        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip()
            tail = output[-1000:] if output else "unknown build error"
            return BuildResult(False, f"Сборка Windows не удалась: {tail}")
        artifact = detect_desktop_artifact(project_root=root)
    else:
        return BuildResult(False, f"Автосборка не поддерживается на ОС {system_name}.")

    if artifact is None or not artifact.exists():
        return BuildResult(False, f"Артефакт после сборки не найден: {artifact}")

    desktop_path: Path | None = None
    if copy_to_desktop:
        copied, message, destination = copy_artifact_to_desktop(artifact)
        if not copied:
            return BuildResult(
                False,
                f"Сборка завершена, но {message.lower()}",
                artifact_path=artifact,
            )
        desktop_path = destination

    message = f"Сборка завершена: {artifact}"
    if desktop_path is not None:
        message += f" | Desktop: {desktop_path}"
    return BuildResult(True, message, artifact_path=artifact, desktop_path=desktop_path)
