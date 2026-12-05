import os
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import init_pool
from app.services import db_manager
from app.services.downloads import normalize_audio_format, validate_media_file
from app.services.spotify import score_youtube_candidate, select_best_candidate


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


def test_download_archive_deduplication(tmp_path):
    media = tmp_path / "song.mp3"
    media.write_bytes(b"ID3" + b"\x00" * 2048)

    db_manager.record_archive(
        archive_key="yt:audio:mp3:abc123",
        source="playlist",
        playlist_key="my_list",
        title="Song",
        filepath=str(media),
        downloaded_at=datetime.now(timezone.utc),
    )
    assert db_manager.is_archived("yt:audio:mp3:abc123") == str(media)

    # If the user deletes the file on disk, archive should allow re-downloading
    media.unlink()
    assert db_manager.is_archived("yt:audio:mp3:abc123") is None


def test_validate_media_file_rejects_mhtml_and_html(tmp_path):
    mhtml = tmp_path / "bad.mhtml"
    mhtml.write_bytes(b"MIME-Version: 1.0\r\n" + b"x" * 2048)
    with pytest.raises(ValueError):
        validate_media_file(str(mhtml))
    assert not mhtml.exists()

    fake_mp3 = tmp_path / "fake.mp3"
    fake_mp3.write_bytes(b"<!DOCTYPE html><html>error</html>" + b" " * 2048)
    with pytest.raises(ValueError):
        validate_media_file(str(fake_mp3))
    assert not fake_mp3.exists()

    good_mp3 = tmp_path / "good.mp3"
    good_mp3.write_bytes(b"ID3" + b"\x00" * 2048)
    validate_media_file(str(good_mp3))
    assert good_mp3.exists()


def test_normalize_audio_format():
    assert normalize_audio_format("flac") == "flac"
    assert normalize_audio_format("M4A") == "m4a"
    assert normalize_audio_format("opus") == "opus"
    assert normalize_audio_format("invalid") == "mp3"
    assert normalize_audio_format(None) == "mp3"


def test_spotify_candidate_scoring_prefers_official_audio():
    candidates = [
        {
            "id": "bad1",
            "title": "November Rain (10 Hours Loop Slowed Reverb)",
            "channel": "Random Uploads",
            "duration": 36000,
        },
        {
            "id": "bad2",
            "title": "November Rain Acoustic Cover Live",
            "channel": "Cover Guy",
            "duration": 240,
        },
        {
            "id": "good1",
            "title": "Guns N' Roses - November Rain (Official Audio)",
            "channel": "Guns N' Roses - Topic",
            "duration": 537,
        },
    ]
    best = select_best_candidate(candidates, "November Rain", "Guns N' Roses", kind="audio")
    assert best is not None
    assert best["id"] == "good1"
    assert score_youtube_candidate(candidates[2], "November Rain", "Guns N' Roses") > score_youtube_candidate(
        candidates[1], "November Rain", "Guns N' Roses"
    )


def test_library_m3u_export_and_folder_delete(tmp_path):
    from app.main import app

    pl_dir = tmp_path / "playlists" / "My_Mix"
    pl_dir.mkdir(parents=True)
    (pl_dir / "001_Alpha.mp3").write_bytes(b"ID3" + b"\x00" * 2048)
    (pl_dir / "002_Beta.opus").write_bytes(b"OggS" + b"\x00" * 2048)

    with TestClient(app) as client:
        with patch("app.api.routes.files.get_settings") as ms:
            ms.return_value.download_dir = str(tmp_path)

            # Export M3U
            r_m3u = client.get("/api/v1/files/m3u/playlists/My_Mix")
            assert r_m3u.status_code == 200
            assert "#EXTM3U" in r_m3u.text
            assert "001_Alpha.mp3" in r_m3u.text
            assert "002_Beta.opus" in r_m3u.text

            # Reject deleting root category
            r_bad = client.delete("/api/v1/files/folder/playlists")
            assert r_bad.status_code == 400

            # Delete subfolder
            r_del = client.delete("/api/v1/files/folder/playlists/My_Mix")
            assert r_del.status_code == 200
            assert not pl_dir.exists()

            # Reveal nonexistent file returns 404
            r_rev = client.post("/api/v1/files/reveal/playlists/ghost.mp3")
            assert r_rev.status_code == 404
