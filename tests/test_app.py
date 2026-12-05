"""
Comprehensive app tests — backed by a temporary SQLite database.
Run with: venv/bin/python3 -m pytest tests/test_app.py -v
"""
import os
import tempfile
from datetime import datetime, timezone
from unittest.mock import patch
import pytest

from app.core.config import get_settings, Settings
from app.core.paths import get_ffmpeg_location, sanitize_filename
from app.db.session import init_pool
from app.services import db_manager
from app.models import (
    DownloadRequest, DownloadResult, StatsResponse,
    HistoryItem, HistoryResponse, SpotifyHistoryItem, SpotifyHistoryResponse,
    StatsBreakdownItem, StatsBreakdownResponse,
    ProgressSnapshot, SpotifyMirrorRequest, SpotifyMirrorResponse,
)


@pytest.fixture(autouse=True)
def isolated_sqlite_db(tmp_path, monkeypatch):
    """Give every test its own clean SQLite database file."""
    db_file = tmp_path / "pokodler_test.db"
    monkeypatch.setenv("POKODLER_DB_PATH", str(db_file))
    get_settings.cache_clear()
    init_pool(db_file)
    db_manager.init_db()
    yield
    get_settings.cache_clear()


# ── Config tests ───────────────────────────────────────────────────────────────

class TestConfig:
    def test_settings_defaults(self):
        s = Settings(
            _env_file=None,
            db_password="x",
        )
        assert s.max_concurrent_downloads == 3
        assert s.cleanup_days == 0
        assert s.db_port == 5432

    def test_db_dsn_format(self):
        from app.core.config import db_dsn
        s = Settings(_env_file=None, db_host="myhost", db_port=5432,
                     db_name="mydb", db_user="myuser", db_password="secret",
                     db_sslmode="require")
        dsn = db_dsn(s)
        assert "host=myhost" in dsn
        assert "port=5432" in dsn
        assert "dbname=mydb" in dsn
        assert "user=myuser" in dsn
        assert "password=secret" in dsn
        assert "sslmode=require" in dsn


# ── Model tests ────────────────────────────────────────────────────────────────

class TestModels:
    def test_download_request_defaults(self):
        r = DownloadRequest(url="https://youtube.com/watch?v=abc")
        assert r.kind == "audio"
        assert r.resolution is None
        assert r.bitrate is None

    def test_history_item(self):
        item = HistoryItem(
            id=1, type="audio", title="Test Song",
            size_mb=4.5, downloaded_date=datetime.now(timezone.utc),
        )
        assert item.id == 1
        assert item.type == "audio"

    def test_history_response(self):
        items = [HistoryItem(id=i, type="audio", title=f"Song {i}") for i in range(3)]
        resp = HistoryResponse(items=items, total=3)
        assert resp.total == 3
        assert len(resp.items) == 3

    def test_spotify_history_item(self):
        item = SpotifyHistoryItem(
            id=1, playlist_title="My Playlist", track_title="Track",
            artist="Artist", status="downloaded",
        )
        assert item.status == "downloaded"

    def test_stats_breakdown(self):
        breakdown = [
            StatsBreakdownItem(type="audio", count=10, total_mb=120.5),
            StatsBreakdownItem(type="video", count=3, total_mb=450.0),
        ]
        resp = StatsBreakdownResponse(breakdown=breakdown, storage=[])
        assert len(resp.breakdown) == 2
        assert resp.breakdown[0].count == 10

    def test_progress_snapshot(self):
        snap = ProgressSnapshot(
            job_id="abc-123", job_type="single", phase="downloading",
            message="Downloading...", total=1, completed=0,
        )
        assert snap.job_id == "abc-123"
        assert snap.phase == "downloading"

    def test_spotify_mirror_request_defaults(self):
        req = SpotifyMirrorRequest(url="spotify:playlist:abc123")
        assert req.kind == "audio"
        assert req.resolution is None
        assert req.bitrate == "192"


# ── DB manager tests (SQLite) ──────────────────────────────────────────────────

class TestDbManager:
    def test_get_total_size_empty(self):
        assert db_manager.get_total_size() == 0.0

    def test_store_and_get_history(self):
        now = datetime(2025, 1, 1, 12, 0, 0)
        db_manager.store_song(
            kind="audio", title="Song Title", length_minutes=3.5,
            size_mb=4.2, downloaded_at=now, url="https://yt.com/1",
        )
        assert db_manager.get_total_size() == 4.2
        assert db_manager.get_total_songs() == 1.0
        result = db_manager.get_history()
        assert len(result) == 1
        assert result[0]["type"] == "audio"
        assert result[0]["title"] == "Song Title"
        assert result[0]["downloaded_date"] == now

    def test_get_spotify_history_empty(self):
        assert db_manager.get_spotify_history() == []

    def test_get_stats_breakdown(self):
        now = datetime(2025, 1, 1, 12, 0, 0)
        db_manager.store_song("audio", "A1", 3.0, 10.5, now, "https://yt/1")
        db_manager.store_song("audio", "A2", 3.0, 20.0, now, "https://yt/2")
        db_manager.store_song("video", "V1", 5.0, 100.0, now, "https://yt/3")
        result = db_manager.get_stats_breakdown()
        by_type = {r["type"]: r for r in result}
        assert by_type["audio"]["count"] == 2
        assert by_type["audio"]["total_mb"] == 30.5
        assert by_type["video"]["count"] == 1

    def test_get_job_missing(self):
        assert db_manager.get_job("nonexistent-job") is None

    def test_upsert_and_get_job(self):
        now = datetime(2025, 1, 1, 12, 0, 0)
        db_manager.upsert_job(
            "job-1", job_type="single", phase="done", message="Completed",
            total=1, completed=1, started_at=now, updated_at=now,
        )
        result = db_manager.get_job("job-1")
        assert result is not None
        assert result["job_id"] == "job-1"
        assert result["phase"] == "done"


# ── Cross-platform path & launcher tests ───────────────────────────────────────

class TestCrossPlatformPortability:
    def test_sanitize_windows_reserved_and_unicode(self):
        assert sanitize_filename("CON") == "CON_dir"
        assert sanitize_filename("nul") == "nul_dir"
        assert sanitize_filename("Τα Καλύτερα Λαϊκά") == "Τα_Καλύτερα_Λαϊκά"
        assert sanitize_filename("a" * 200, max_length=50) == "a" * 50

    def test_ffmpeg_location_found(self):
        ffmpeg = get_ffmpeg_location()
        assert ffmpeg is not None
        assert os.path.isfile(ffmpeg)

    def test_launcher_find_available_port(self):
        from launcher import find_available_port
        port = find_available_port(0)
        assert isinstance(port, int) and port > 0


# ── Downloads service tests ────────────────────────────────────────────────────

class TestDownloads:
    def test_sanitize(self):
        from app.services.downloads import _sanitize
        assert _sanitize("My Playlist!") == "My_Playlist"
        assert _sanitize("") == "playlist"
        assert _sanitize("   ") == "playlist"
        assert _sanitize("hello-world_123") == "hello-world_123"

    def test_ensure_dir(self):
        from app.services.downloads import _ensure_dir
        with tempfile.TemporaryDirectory() as tmp:
            new_dir = os.path.join(tmp, "a", "b", "c")
            _ensure_dir(new_dir)
            assert os.path.isdir(new_dir)

    def test_get_semaphore_returns_semaphore(self):
        import asyncio
        from app.services import downloads
        # Reset so we get a fresh semaphore
        downloads._download_semaphore = None
        sem = downloads._get_semaphore()
        assert isinstance(sem, asyncio.Semaphore)

    def test_progress_in_memory(self):
        from app.services.downloads import _start_progress, _set_progress, get_progress, _finish_progress
        import uuid
        jid = str(uuid.uuid4())
        with patch("app.services.downloads.db_manager.upsert_job"):
            _start_progress(jid, job_type="single", message="Starting", total=1)
            snap = get_progress(jid)
            assert snap is not None
            assert snap["job_type"] == "single"
            assert snap["phase"] == "start"

            _set_progress(jid, phase="downloading", completed=0)
            snap = get_progress(jid)
            assert snap["phase"] == "downloading"

            _finish_progress(jid, message="Done")
            snap = get_progress(jid)
            assert snap["phase"] == "done"

    def test_get_progress_db_fallback(self):
        from app.services import downloads
        import uuid
        jid = str(uuid.uuid4())  # ID never in memory
        db_manager.upsert_job(
            jid, job_type="spotify", phase="done", message="Completed",
            total=10, completed=10, playlist_title="Playlist",
            started_at=datetime(2025, 1, 1), updated_at=datetime(2025, 1, 1),
        )
        snap = downloads.get_progress(jid)
        assert snap is not None
        assert snap["phase"] == "done"

    def test_write_id3_tags_graceful_failure(self):
        """_write_id3_tags should not raise even if mutagen fails."""
        from app.services.downloads import _write_id3_tags
        # Pass a non-existent file — should warn but not raise
        _write_id3_tags("/tmp/nonexistent_test_file.mp3", title="Test", artist="Artist")

    def test_cleanup_no_op_when_disabled(self):
        from app.services.downloads import cleanup_old_files
        # cleanup_days=0 means disabled; should return without doing anything
        with patch("app.services.downloads.get_settings") as mock_settings:
            mock_settings.return_value.cleanup_days = 0
            cleanup_old_files()  # Should not raise


class TestSpotifyService:
    def test_restricted_playlist_403_uses_youtube_music_fallback(self):
        from app.services import spotify

        with patch.object(spotify, "_get_token", return_value="token"), \
             patch.object(
                 spotify,
                 "_fetch_playlist_meta",
                 return_value={
                     "name": "Restricted Playlist",
                     "description": None,
                     "owner": {"display_name": "Spotify"},
                     "tracks": {"total": 2},
                 },
             ), \
             patch.object(
                 spotify,
                 "_fetch_playlist_tracks",
                 side_effect=spotify.SpotifyAPIError(
                     'Spotify tracks fetch failed (403): {"detail":"Active premium subscription required for the owner of the app."}'
                 ),
             ), \
             patch.object(spotify, "_get_tracks_from_embed", return_value=([], "")), \
             patch.object(spotify, "_oembed_title", return_value="My Spotify Playlist"), \
             patch.object(
                 spotify,
                 "_ytmusic_tracks_for_query",
                 return_value=(
                     [
                         {"title": "Song A", "artist": "Artist A", "album": "Album A", "spotify_url": None},
                         {"title": "Song B", "artist": "Artist B", "album": "Album B", "spotify_url": None},
                     ],
                     "YouTube Playlist Match",
                 ),
             ):
            data = spotify.get_playlist_details("https://open.spotify.com/playlist/3AdtT7GdY0TTfXDy3c6w2K")

        assert data["playlist_title"] == "YouTube Playlist Match"
        assert data["track_count"] == 2
        assert data["owner"] == "Spotify restricted playlist (via Fallback)"
        assert data["tracks"][0]["title"] == "Song A"

    def test_restricted_playlist_without_fallback_match_raises_actionable_error(self):
        from app.services import spotify

        with patch.object(spotify, "_get_token", return_value="token"), \
             patch.object(
                 spotify,
                 "_fetch_playlist_meta",
                 return_value={
                     "name": "Restricted Playlist",
                     "description": None,
                     "owner": {"display_name": "Spotify"},
                     "tracks": {"total": 1},
                 },
             ), \
             patch.object(
                 spotify,
                 "_fetch_playlist_tracks",
                 side_effect=spotify.SpotifyAPIError(
                     'Spotify tracks fetch failed (403): {"detail":"Active premium subscription required for the owner of the app."}'
                 ),
             ), \
             patch.object(spotify, "_get_tracks_from_embed", return_value=([], "")), \
             patch.object(spotify, "_oembed_title", return_value="My Spotify Playlist"), \
             patch.object(spotify, "_ytmusic_tracks_for_query", return_value=([], "My Spotify Playlist")):
            with pytest.raises(spotify.SpotifyAPIError) as exc_info:
                spotify.get_playlist_details("https://open.spotify.com/playlist/3AdtT7GdY0TTfXDy3c6w2K")

        message = str(exc_info.value)
        assert "blocked by Spotify API access restrictions" in message
        assert "connect a Spotify account through OAuth" in message

    @pytest.mark.parametrize(
        ("status_code", "response_text", "expected"),
        [
            (404, "not found", True),
            (403, '{"detail":"Active premium subscription required for the owner of the app."}', True),
            (403, '{"detail":"Forbidden"}', False),
            (500, "server error", False),
        ],
    )
    def test_restricted_playlist_response_detection(self, status_code, response_text, expected):
        from app.services import spotify

        assert spotify._is_restricted_playlist_response(status_code, response_text) is expected


# ── File route path safety tests ───────────────────────────────────────────────

class TestFileSafety:
    def test_resolve_safe_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                from app.api.routes import files as files_mod
                path = files_mod._resolve_safe("singledls/song.mp3")
                assert path.startswith(tmp)

    def test_resolve_safe_traversal_blocked(self):
        from fastapi import HTTPException
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                from app.api.routes import files as files_mod
                with pytest.raises(HTTPException) as exc:
                    files_mod._resolve_safe("../../etc/passwd")
                assert exc.value.status_code == 400

    def test_resolve_safe_absolute_blocked(self):
        from fastapi import HTTPException
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                from app.api.routes import files as files_mod
                with pytest.raises(HTTPException):
                    files_mod._resolve_safe("/etc/passwd")
                with pytest.raises(HTTPException):
                    files_mod._resolve_safe("C:\\Windows\\System32\\cmd.exe")
                with pytest.raises(HTTPException):
                    files_mod._resolve_safe("..\\..\\secret.txt")


# ── FastAPI app integration tests (SQLite) ─────────────────────────────────────

@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    with patch.object(db_manager, "get_total_size", return_value=123.4), \
         patch.object(db_manager, "get_total_songs", return_value=42.0), \
         patch.object(db_manager, "get_stats_breakdown", return_value=[{"type": "audio", "count": 5, "total_mb": 50.0}]), \
         patch.object(db_manager, "get_storage_stats", return_value=[]):
        from app.main import app
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


class TestAPIEndpoints:
    def test_healthz(self, client):
        r = client.get("/api/v1/healthz")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_stats(self, client):
        r = client.get("/api/v1/stats")
        assert r.status_code == 200
        data = r.json()
        assert data["total_size_mb"] == 123.4
        assert data["total_items"] == 42.0

    def test_stats_breakdown(self, client):
        r = client.get("/api/v1/stats/breakdown")
        assert r.status_code == 200
        data = r.json()
        assert "breakdown" in data
        assert "storage" in data
        assert data["breakdown"][0]["type"] == "audio"

    def test_download_history_empty(self, client):
        r = client.get("/api/v1/downloads/history")
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_spotify_history_empty(self, client):
        r = client.get("/api/v1/spotify/history")
        assert r.status_code == 200
        data = r.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_spotify_auth_status(self, client):
        r = client.get("/api/v1/spotify/auth/status")
        assert r.status_code == 200
        data = r.json()
        assert "connected" in data

    def test_spotify_mirror_passes_kind_and_resolution(self, client):
        payload = {
            "playlist_title": "My Playlist",
            "source_type": "playlist",
            "track_count": 1,
            "downloaded": 1,
            "items": [
                {
                    "title": "Track",
                    "artist": "Artist",
                    "query": "Track Artist",
                    "filepath": "/tmp/video.mp4",
                    "status": "downloaded",
                    "error": None,
                }
            ],
            "job_id": "job-1",
        }
        with patch("app.api.routes.spotify.spotify_service.mirror_to_youtube", return_value=payload) as mirror:
            r = client.post(
                "/api/v1/spotify/mirror",
                json={
                    "url": "https://open.spotify.com/playlist/abc",
                    "kind": "video",
                    "resolution": "720p",
                    "bitrate": "192",
                    "job_id": "job-1",
                },
            )

        assert r.status_code == 200
        assert r.json()["downloaded"] == 1
        mirror.assert_called_once_with(
            "https://open.spotify.com/playlist/abc",
            "video",
            "720p",
            "192",
            "job-1",
        )

    def test_files_list_empty(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                r = client.get("/api/v1/files")
                assert r.status_code == 200
                data = r.json()
                assert data["count"] == 0
                assert data["files"] == []

    def test_files_list_with_mp3(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            # Create a fake mp3 in singledls
            singledls = os.path.join(tmp, "singledls")
            os.makedirs(singledls)
            test_mp3 = os.path.join(singledls, "test_song.mp3")
            with open(test_mp3, "wb") as f:
                f.write(b"\xff\xfb" + b"\x00" * 1000)  # fake mp3 content

            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                r = client.get("/api/v1/files")
                assert r.status_code == 200
                data = r.json()
                assert data["count"] == 1
                assert data["files"][0]["name"] == "test_song.mp3"
                assert data["files"][0]["type"] == "audio"
                assert data["files"][0]["category"] == "singledls"

    def test_file_delete_nonexistent(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                r = client.delete("/api/v1/files/singledls/nonexistent.mp3")
                assert r.status_code == 404

    def test_file_delete_success(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            singledls = os.path.join(tmp, "singledls")
            os.makedirs(singledls)
            test_mp3 = os.path.join(singledls, "delete_me.mp3")
            open(test_mp3, "wb").close()
            assert os.path.exists(test_mp3)

            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                r = client.delete("/api/v1/files/singledls/delete_me.mp3")
                assert r.status_code == 200
                assert not os.path.exists(test_mp3)

    def test_file_stream_nonexistent(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("app.api.routes.files.get_settings") as ms:
                ms.return_value.download_dir = tmp
                r = client.get("/api/v1/files/stream/singledls/ghost.mp3")
                assert r.status_code == 404

    def test_progress_not_found(self, client):
        # Patch at the import site in the route module
        with patch("app.api.routes.downloads.get_progress", return_value=None):
            r = client.get("/api/v1/downloads/progress/no-such-job")
            assert r.status_code == 404

    def test_index_html(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert b"Poko1990" in r.content
