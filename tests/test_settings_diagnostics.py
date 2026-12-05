import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import init_pool
from app.services import db_manager


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "appdata"
    db_file = data_dir / "pokodler.db"
    monkeypatch.setenv("POKODLER_DATA_DIR", str(data_dir))
    monkeypatch.setenv("POKODLER_DB_PATH", str(db_file))
    get_settings.cache_clear()
    init_pool(db_file)
    db_manager.init_db()
    yield
    get_settings.cache_clear()


def test_settings_get_and_patch_live_reload(tmp_path):
    from app.main import app

    new_dl_dir = tmp_path / "custom_downloads"
    with TestClient(app) as client:
        r1 = client.get("/api/v1/settings")
        assert r1.status_code == 200
        assert "download_dir" in r1.json()

        r2 = client.patch(
            "/api/v1/settings",
            json={
                "download_dir": str(new_dl_dir),
                "max_concurrent_downloads": 5,
                "cleanup_days": 14,
                "spotify_client_id": "client_123456",
                "spotify_client_secret": "super_secret_value",
            },
        )
        assert r2.status_code == 200
        body = r2.json()
        assert body["download_dir"] == os.path.abspath(str(new_dl_dir))
        assert os.path.isdir(new_dl_dir)
        assert body["max_concurrent_downloads"] == 5
        assert body["cleanup_days"] == 14
        assert body["has_spotify_secret"] is True
        assert "super_secret_value" not in body["spotify_client_secret_masked"]

        # Verify live reload took effect immediately
        assert get_settings().max_concurrent_downloads == 5
        assert get_settings().download_dir == os.path.abspath(str(new_dl_dir))


def test_system_diagnostics_endpoint():
    from app.main import app

    with TestClient(app) as client:
        r = client.get("/api/v1/system/diagnostics")
        assert r.status_code == 200
        data = r.json()
        assert data["ffmpeg_available"] is True
        assert data["yt_dlp_version"] != "not installed"
        assert data["db_path"].endswith("pokodler.db")
        assert data["disk_free_gb"] is not None and data["disk_free_gb"] >= 0


def test_update_core_blocked_when_frozen():
    from app.main import app

    with TestClient(app) as client:
        with patch("app.api.routes.system.is_frozen", return_value=True):
            r = client.post("/api/v1/system/update-core")
            assert r.status_code == 400
            assert "standalone builds" in r.json()["detail"]
