from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.core.paths import get_data_dir

logger = logging.getLogger(__name__)

ALLOWED_KEYS = {
    "download_dir",
    "max_concurrent_downloads",
    "cleanup_days",
    "spotify_client_id",
    "spotify_client_secret",
    "spotify_sp_dc",
    "default_audio_bitrate",
    "default_video_resolution",
}

SECRET_KEYS = {"spotify_client_secret", "spotify_sp_dc"}


def get_settings_file() -> Path:
    return get_data_dir() / "settings.json"


def load_user_settings() -> dict[str, Any]:
    path = get_settings_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if k in ALLOWED_KEYS}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read user settings from %s: %s", path, exc)
        return {}


def save_user_settings(updates: dict[str, Any]) -> dict[str, Any]:
    current = load_user_settings()
    for key, value in updates.items():
        if key not in ALLOWED_KEYS:
            continue
        if value is None:
            continue
        if key == "download_dir":
            cleaned = str(value).strip()
            if cleaned:
                current[key] = str(Path(cleaned).expanduser())
        elif key == "max_concurrent_downloads":
            current[key] = max(1, min(10, int(value)))
        elif key == "cleanup_days":
            current[key] = max(0, min(3650, int(value)))
        else:
            current[key] = str(value).strip()

    path = get_settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    tmp_path.replace(path)
    return current


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:3]}…{value[-3:]}"
