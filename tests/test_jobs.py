import threading
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.session import init_pool
from app.services import db_manager
from app.services.job_runner import JobCancelledError, JobRunner, job_runner


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db_file = tmp_path / "jobs_test.db"
    monkeypatch.setenv("POKODLER_DB_PATH", str(db_file))
    get_settings.cache_clear()
    init_pool(db_file)
    db_manager.init_db()
    yield
    get_settings.cache_clear()


def test_ytdlp_progress_hook_emits_percent_speed_eta():
    runner = JobRunner()
    runner.start_progress("j-hook", job_type="single", message="Starting", total=1)
    cancel_ev = runner.get_cancel_event("j-hook")
    progress_hooks, _ = runner.make_ytdlp_hooks("j-hook", cancel_event=cancel_ev, label="audio")

    progress_hooks[0]({
        "status": "downloading",
        "downloaded_bytes": 5 * 1024 * 1024,
        "total_bytes": 10 * 1024 * 1024,
        "speed": 2.5 * 1024 * 1024,
        "eta": 65,
    })

    snap = runner.get_job("j-hook")
    assert snap is not None
    assert snap["phase"] == "downloading"
    assert snap["progress_percent"] == 50.0
    assert snap["speed"] == "2.5 MB/s"
    assert snap["eta"] == "01:05"


def test_ytdlp_progress_hook_raises_on_cancel():
    runner = JobRunner()
    runner.start_progress("j-cancel", job_type="single", message="Starting", total=1)
    cancel_ev = runner.get_cancel_event("j-cancel")
    progress_hooks, _ = runner.make_ytdlp_hooks("j-cancel", cancel_event=cancel_ev)

    cancel_ev.set()
    with pytest.raises(JobCancelledError):
        progress_hooks[0]({"status": "downloading", "downloaded_bytes": 100, "total_bytes": 1000})


def test_enqueue_and_cancel_running_job():
    runner = JobRunner()
    started = threading.Event()
    gate = threading.Event()

    def slow_worker(jid, cancel_event):
        started.set()
        while not gate.is_set():
            if cancel_event.is_set():
                raise JobCancelledError("Cancelled")
            time.sleep(0.02)
        return {"ok": True}

    snap = runner.enqueue("single", slow_worker, job_id="j-slow")
    assert snap["phase"] == "queued"
    assert started.wait(timeout=2.0)

    runner.cancel_job("j-slow")
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        cur = runner.get_job("j-slow")
        if cur and cur["phase"] == "cancelled":
            break
        time.sleep(0.02)

    final = runner.get_job("j-slow")
    assert final is not None
    assert final["phase"] == "cancelled"
    runner.shutdown()


def test_mark_interrupted_jobs():
    now = datetime.now(timezone.utc)
    db_manager.upsert_job(
        "j-stale",
        job_type="playlist",
        phase="downloading",
        message="In flight",
        total=5,
        completed=2,
        started_at=now,
        updated_at=now,
    )
    runner = JobRunner()
    count = runner.mark_interrupted_jobs()
    assert count >= 1
    row = db_manager.get_job("j-stale")
    assert row is not None
    assert row["phase"] == "interrupted"


def test_jobs_api_enqueue_list_and_retry_failed():
    from app.main import app

    fake_result = {
        "title": "Demo",
        "filepath": "/tmp/demo.mp3",
        "size_mb": 3.2,
        "duration_minutes": 3.0,
        "downloaded_at": datetime.now(timezone.utc),
        "url": "https://youtube.com/watch?v=demo",
        "kind": "audio",
        "job_id": "api-job-1",
        "duration_seconds": 1.0,
    }

    with TestClient(app) as client:
        with patch("app.api.routes.jobs.downloads_service.download_audio", return_value=fake_result):
            resp = client.post(
                "/api/v1/jobs/enqueue/single",
                json={"url": "https://youtube.com/watch?v=demo", "kind": "audio", "job_id": "api-job-1"},
            )
            assert resp.status_code == 202
            assert resp.json()["job_id"] == "api-job-1"

            # Wait briefly for worker thread to complete
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                g = client.get("/api/v1/jobs/api-job-1")
                if g.status_code == 200 and g.json()["phase"] == "done":
                    break
                time.sleep(0.02)

        final = client.get("/api/v1/jobs/api-job-1")
        assert final.status_code == 200
        assert final.json()["phase"] == "done"

        listed = client.get("/api/v1/jobs")
        assert listed.status_code == 200
        assert any(j["job_id"] == "api-job-1" for j in listed.json()["jobs"])

        # Retry-failed on a job without failures should return 404
        retry_404 = client.post("/api/v1/jobs/api-job-1/retry-failed")
        assert retry_404.status_code == 404

        # Store a playlist retry spec and verify retry-failed enqueues a new 202 job
        job_runner.store_retry_spec(
            "api-job-fail",
            {
                "type": "playlist",
                "kind": "audio",
                "resolution": None,
                "bitrate": "192",
                "playlist_title": "Test Playlist",
                "playlist_dir": "/tmp/retry_test",
                "entries": [{"title": "Failed Track", "url": "https://youtube.com/watch?v=x"}],
            },
        )
        with patch(
            "app.api.routes.jobs.downloads_service._download_playlist_entries",
            return_value={"count": 1, "items": [], "playlist_title": "Test Playlist (Retry)", "job_id": "", "duration_seconds": 0.1, "failed": 0, "errors": []},
        ):
            retry_resp = client.post("/api/v1/jobs/api-job-fail/retry-failed")
            assert retry_resp.status_code == 202
            assert retry_resp.json()["phase"] == "queued"
