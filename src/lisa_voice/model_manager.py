from __future__ import annotations

import os
from pathlib import Path
import sys
import zipfile

import requests


MODEL_CATALOG = {
    "ru-small": {
        "folder": "vosk-model-small-ru-0.22",
        "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
    },
    "en-small": {
        "folder": "vosk-model-small-en-us-0.15",
        "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
    },
}


def default_models_dir() -> Path:
    env_dir = (Path(path).expanduser() for path in [os.environ.get("LISA_MODELS_DIR", "").strip()] if path)
    for candidate in env_dir:
        return candidate.resolve()

    project_root = Path(__file__).resolve().parents[2]
    project_models = project_root / "models"
    if project_models.exists():
        return project_models.resolve()

    return (Path.home() / ".lisa_voice" / "models").resolve()


def discover_model_roots() -> list[Path]:
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path | None) -> None:
        if path is None:
            return
        resolved = path.expanduser().resolve()
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        roots.append(resolved)

    env_model = os.environ.get("LISA_VOSK_MODEL", "").strip()
    if env_model:
        _add(Path(env_model))

    env_models_dir = os.environ.get("LISA_MODELS_DIR", "").strip()
    if env_models_dir:
        _add(Path(env_models_dir))

    _add(Path.cwd() / "models")
    _add(Path(__file__).resolve().parents[2] / "models")
    _add(Path.home() / ".lisa_voice" / "models")

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        _add(Path(str(meipass)) / "models")

    executable = Path(sys.executable).resolve()
    _add(executable.parent / "models")
    _add(executable.parent.parent / "Resources" / "models")
    _add(executable.parent.parent.parent / "Resources" / "models")

    return roots


def discover_downloaded_model(*, preferred_language: str = "ru") -> Path | None:
    preferred_language = preferred_language.strip().lower() or "ru"
    candidates: list[Path] = []
    for root in discover_model_roots():
        if not root.exists():
            continue
        if root.is_dir() and (root / "am").exists():
            candidates.append(root)
            continue
        for candidate in sorted(root.iterdir()):
            if candidate.is_dir() and (candidate / "am").exists():
                candidates.append(candidate)

    if not candidates:
        return None

    language_matches = [
        candidate
        for candidate in candidates
        if preferred_language in candidate.name.lower()
    ]
    if language_matches:
        return language_matches[0]
    return candidates[0]


def download_model(model_key: str, models_dir: Path | None = None) -> Path:
    if model_key not in MODEL_CATALOG:
        valid = ", ".join(sorted(MODEL_CATALOG))
        raise ValueError(f"Неизвестная модель '{model_key}'. Доступные: {valid}.")

    config = MODEL_CATALOG[model_key]
    model_folder = str(config["folder"])
    archive_url = str(config["url"])

    destination = (models_dir or default_models_dir()).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    model_path = destination / model_folder
    if model_path.exists():
        return model_path

    archive_path = destination / f"{model_folder}.zip"
    try:
        _download_file(archive_url, archive_path)
    except requests.exceptions.SSLError as error:
        raise RuntimeError(
            "Не удалось скачать модель из-за SSL-проверки сертификата. "
            "Обновите сертификаты Python/macOS и повторите запуск."
        ) from error
    except requests.RequestException as error:
        raise RuntimeError(f"Ошибка загрузки модели: {error}") from error

    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(destination)
    archive_path.unlink(missing_ok=True)

    if not model_path.exists():
        extracted = [item for item in destination.iterdir() if item.is_dir() and item.name.startswith("vosk-model")]
        if extracted:
            return extracted[0]
        raise FileNotFoundError(f"Не удалось найти папку модели после распаковки: {model_folder}")

    return model_path


def _download_file(url: str, destination: Path) -> None:
    with requests.get(url, stream=True, timeout=120) as response:
        response.raise_for_status()
        with destination.open("wb") as output:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    output.write(chunk)
