from datetime import datetime

from app.db.session import init_pool
from app.services import db_manager


def _use_temp_db(tmp_path):
    init_pool(tmp_path / "test_pokodler.db")
    db_manager.init_db()


def test_store_and_read_song(tmp_path):
    _use_temp_db(tmp_path)
    now = datetime(2026, 1, 2, 3, 4, 5)
    db_manager.store_song(
        kind="audio",
        title="Test Track",
        length_minutes=3.5,
        size_mb=4.2,
        downloaded_at=now,
        url="https://youtube.com/watch?v=test",
    )

    assert db_manager.get_total_size() == 4.2
    assert db_manager.get_total_songs() == 1.0
    history = db_manager.get_history()
    assert len(history) == 1
    assert history[0]["title"] == "Test Track"
    assert history[0]["downloaded_date"] == now


def test_upsert_and_get_job(tmp_path):
    _use_temp_db(tmp_path)
    t1 = datetime(2026, 1, 2, 10, 0, 0)
    t2 = datetime(2026, 1, 2, 10, 1, 0)
    db_manager.upsert_job(
        "job-42",
        job_type="playlist",
        phase="start",
        message="Starting",
        total=5,
        completed=0,
        started_at=t1,
        updated_at=t1,
    )
    db_manager.upsert_job(
        "job-42",
        phase="done",
        message="Completed",
        completed=5,
        updated_at=t2,
    )

    job = db_manager.get_job("job-42")
    assert job is not None
    assert job["job_type"] == "playlist"
    assert job["phase"] == "done"
    assert job["completed"] == 5
    assert job["total"] == 5
    assert job["started_at"] == t1
    assert job["updated_at"] == t2


def test_spotify_history_and_breakdown(tmp_path):
    _use_temp_db(tmp_path)
    now = datetime(2026, 1, 2, 12, 0, 0)
    db_manager.store_song("audio", "S1", 3.0, 5.0, now, "https://yt/1")
    db_manager.store_song("video", "V1", 4.0, 25.0, now, "https://yt/2")
    db_manager.store_spotify_mirror_entry(
        playlist_title="My Mix",
        source_type="playlist",
        track_title="Song X",
        artist="Artist Y",
        query="Song X Artist Y",
        filepath="/tmp/song_x.mp3",
        status="downloaded",
        error=None,
        downloaded_at=now,
    )

    assert db_manager.get_total_songs() == 3.0
    assert db_manager.get_spotify_history_count() == 1
    sp_hist = db_manager.get_spotify_history()
    assert sp_hist[0]["track_title"] == "Song X"

    breakdown = {row["type"]: row for row in db_manager.get_stats_breakdown()}
    assert breakdown["audio"]["count"] == 1
    assert breakdown["video"]["total_mb"] == 25.0
