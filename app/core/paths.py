from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

from platformdirs import user_data_dir, user_log_dir, user_music_dir

APP_NAME = "PokoDler"
logger = logging.getLogger(__name__)


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def get_bundle_root() -> Path:
    """Return the root directory for read-only bundled assets (static UI, images)."""
    if is_frozen():
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parents[2]


def get_static_dir() -> Path:
    return get_bundle_root() / "app" / "web" / "static"


def get_images_dir() -> Path:
    return get_bundle_root() / "images"


def get_data_dir() -> Path:
    """Return the writable OS-standard application data directory."""
    override = os.environ.get("POKODLER_DATA_DIR", "").strip()
    if override:
        path = Path(override).expanduser().resolve()
    else:
        path = Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_log_dir() -> Path:
    """Return the writable OS-standard log directory."""
    override = os.environ.get("POKODLER_LOG_DIR", "").strip()
    if override:
        path = Path(override).expanduser().resolve()
    else:
        path = Path(user_log_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_log_file_path() -> Path:
    return get_log_dir() / "app.log"


def get_db_path(explicit_path: str | None = None) -> Path:
    """Return the SQLite database file path."""
    raw = (explicit_path or os.environ.get("POKODLER_DB_PATH") or "").strip()
    if raw:
        path = Path(raw).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    return get_data_dir() / "pokodler.db"


def get_spotify_token_path() -> Path:
    """Return the path for persisted Spotify OAuth tokens outside the code tree."""
    return get_data_dir() / "spotify_user_token.json"


def get_default_download_dir() -> Path:
    """Return the default download directory.

    In dev mode, if a local ./downloads directory already exists in the repo,
    keep using it for backwards compatibility. Otherwise default to the OS
    Music/PokoDler directory.
    """
    if not is_frozen():
        local_downloads = get_bundle_root() / "downloads"
        if local_downloads.is_dir():
            return local_downloads
    return Path(user_music_dir()) / APP_NAME


def get_ffmpeg_location() -> str | None:
    """Locate an FFmpeg executable across Linux/Windows (env, PATH, bundle, imageio-ffmpeg)."""
    env_path = os.environ.get("POKODLER_FFMPEG_PATH", "").strip()
    if env_path and Path(env_path).expanduser().is_file():
        return str(Path(env_path).expanduser().resolve())

    # Check bundled binary inside PyInstaller bundle first when frozen
    if is_frozen():
        exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        for candidate in (
            get_bundle_root() / "bin" / exe_name,
            get_bundle_root() / exe_name,
        ):
            if candidate.is_file():
                return str(candidate)

    # Check system PATH
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    # Fall back to imageio-ffmpeg bundled binary
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and os.path.isfile(bundled):
            return bundled
    except Exception as exc:
        logger.debug("imageio-ffmpeg lookup failed: %s", exc)

    return None


_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(name: str, fallback: str = "playlist", max_length: int = 120) -> str:
    """Sanitize a folder/file name safely for both Linux and Windows."""
    clean = "".join(c for c in (name or "") if c.isalnum() or c in (" ", "-", "_"))
    clean = clean.strip().replace(" ", "_")
    # Strip trailing dots/underscores and collapse repeated underscores
    while "__" in clean:
        clean = clean.replace("__", "_")
    clean = clean.strip("._")
    if not clean:
        return fallback
    if clean.upper() in _WINDOWS_RESERVED_NAMES:
        clean = f"{clean}_dir"
    if len(clean) > max_length:
        clean = clean[:max_length].rstrip("._") or fallback
    return clean
