from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from dotenv import load_dotenv

from app.core.paths import get_bundle_root, get_data_dir, get_db_path, get_default_download_dir

# Load .env from repo root (dev) or user data dir (packaged)
for _env_candidate in (get_bundle_root() / ".env", get_data_dir() / ".env"):
    if _env_candidate.is_file():
        load_dotenv(_env_candidate, override=False)


class Settings(BaseSettings):
    app_name: str = Field("PokoDL Web")
    log_level: str = Field("INFO")
    download_dir: str = Field(default_factory=lambda: str(get_default_download_dir()))

    # Database settings (SQLite by default for zero-setup portability)
    db_backend: str = Field("sqlite")
    db_path: str = Field("")

    # Legacy/optional PostgreSQL settings (used by migration script or if db_backend=postgres)
    db_host: str = Field("localhost")
    db_port: int = Field(5432)
    db_name: str = Field("pokodler")
    db_user: str = Field("pokodler")
    db_password: str = Field("")
    db_sslmode: str = Field("prefer")

    spotify_client_id: str = Field("")
    spotify_client_secret: str = Field("")
    spotify_redirect_uri: str = Field("http://127.0.0.1:8000/api/v1/spotify/auth/callback")
    spotify_sp_dc: str = Field("")

    max_concurrent_downloads: int = Field(3)
    cleanup_days: int = Field(0)
    default_audio_bitrate: str = Field("192")
    default_video_resolution: str = Field("highest")

    model_config = SettingsConfigDict(env_prefix="POKODLER_", extra='ignore')


@lru_cache
def get_settings() -> Settings:
    from app.core.settings_store import load_user_settings

    overrides = load_user_settings()
    if overrides:
        return Settings(**overrides)
    return Settings()


def resolved_db_path(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    return get_db_path(cfg.db_path or None)


def db_dsn(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    return (
        f"host={cfg.db_host} port={cfg.db_port} dbname={cfg.db_name} "
        f"user={cfg.db_user} password={cfg.db_password} sslmode={cfg.db_sslmode}"
    )
