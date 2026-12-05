from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.settings_store import mask_secret, save_user_settings
from app.services import downloads as downloads_service

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class SettingsUpdateRequest(BaseModel):
    download_dir: Optional[str] = None
    max_concurrent_downloads: Optional[int] = Field(None, ge=1, le=10)
    cleanup_days: Optional[int] = Field(None, ge=0, le=3650)
    default_audio_bitrate: Optional[str] = None
    default_video_resolution: Optional[str] = None
    spotify_client_id: Optional[str] = None
    spotify_client_secret: Optional[str] = None
    spotify_sp_dc: Optional[str] = None


def _serialize_settings() -> dict:
    cfg = get_settings()
    return {
        "download_dir": os.path.abspath(cfg.download_dir),
        "max_concurrent_downloads": cfg.max_concurrent_downloads,
        "cleanup_days": cfg.cleanup_days,
        "default_audio_bitrate": cfg.default_audio_bitrate,
        "default_video_resolution": cfg.default_video_resolution,
        "spotify_client_id": cfg.spotify_client_id,
        "spotify_client_secret_masked": mask_secret(cfg.spotify_client_secret),
        "has_spotify_secret": bool(cfg.spotify_client_secret),
        "spotify_sp_dc_masked": mask_secret(cfg.spotify_sp_dc),
        "has_spotify_sp_dc": bool(cfg.spotify_sp_dc),
    }


@router.get("")
async def read_settings():
    return _serialize_settings()


@router.patch("")
async def update_settings(payload: SettingsUpdateRequest):
    updates = payload.model_dump(exclude_none=True)

    # Validate download_dir is creatable/writable if changed
    if "download_dir" in updates:
        raw_dir = updates["download_dir"].strip()
        if not raw_dir:
            raise HTTPException(status_code=400, detail="Download directory cannot be empty")
        expanded = os.path.abspath(os.path.expanduser(raw_dir))
        try:
            os.makedirs(expanded, exist_ok=True)
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Cannot create download directory: {exc}")
        updates["download_dir"] = expanded

    save_user_settings(updates)
    get_settings.cache_clear()
    downloads_service._download_semaphore = None
    return _serialize_settings()
