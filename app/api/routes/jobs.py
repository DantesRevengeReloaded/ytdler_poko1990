from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.models import (
    DownloadRequest,
    PlaylistDownloadRequest,
    SpotifyMirrorRequest,
)
from app.services import downloads as downloads_service
from app.services import spotify as spotify_service
from app.services.job_runner import _serialize_snapshot, format_sse_event, job_runner

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


@router.get("")
async def list_jobs(limit: int = Query(25, ge=1, le=100)):
    """Return active, queued, and recent jobs."""
    jobs = [_serialize_snapshot(j) for j in job_runner.list_jobs(limit=limit)]
    return {"jobs": jobs, "count": len(jobs)}


@router.get("/events")
async def stream_job_events(request: Request):
    """Server-Sent Events stream pushing live job progress updates."""
    loop = asyncio.get_running_loop()
    queue = job_runner.subscribe(loop)

    async def event_generator():
        try:
            # Initial snapshot so refreshed clients immediately sync active/recent jobs
            initial = [_serialize_snapshot(j) for j in job_runner.list_jobs(limit=15)]
            yield format_sse_event({"jobs": initial}, event_name="snapshot")

            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield format_sse_event(item["job"], event_name="job_update")
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            job_runner.unsubscribe(loop, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{job_id}")
async def get_job(job_id: str):
    job = job_runner.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _serialize_snapshot(job)


@router.post("/enqueue/single", status_code=202)
async def enqueue_single_download(payload: DownloadRequest):
    logger.info("Enqueuing single download: kind=%s url=%s", payload.kind, payload.url)

    def _worker(jid, cancel_event):
        if payload.kind == "audio":
            return downloads_service.download_audio(
                payload.url,
                payload.bitrate,
                jid,
                cancel_event=cancel_event,
                audio_format=payload.audio_format,
                force_redownload=payload.force_redownload,
            )
        return downloads_service.download_video(payload.url, payload.resolution, jid, cancel_event=cancel_event)

    snapshot = job_runner.enqueue(
        job_type="single",
        worker_fn=_worker,
        job_id=payload.job_id,
        initial_message="Queued single download",
    )
    return _serialize_snapshot(snapshot)


@router.post("/enqueue/playlist", status_code=202)
async def enqueue_playlist_download(payload: PlaylistDownloadRequest):
    logger.info("Enqueuing playlist download: kind=%s url=%s", payload.kind, payload.url)

    def _worker(jid, cancel_event):
        return downloads_service.download_playlist(
            payload.kind,
            payload.url,
            payload.resolution,
            payload.bitrate,
            jid,
            cancel_event=cancel_event,
            audio_format=payload.audio_format,
            force_redownload=payload.force_redownload,
        )

    snapshot = job_runner.enqueue(
        job_type="playlist",
        worker_fn=_worker,
        job_id=payload.job_id,
        initial_message="Queued playlist download",
    )
    return _serialize_snapshot(snapshot)


@router.post("/enqueue/spotify", status_code=202)
async def enqueue_spotify_mirror(payload: SpotifyMirrorRequest):
    logger.info("Enqueuing Spotify mirror: kind=%s url=%s", payload.kind, payload.url)

    def _worker(jid, cancel_event):
        return spotify_service.mirror_to_youtube(
            payload.url,
            payload.kind,
            payload.resolution,
            payload.bitrate,
            jid,
            cancel_event=cancel_event,
            audio_format=payload.audio_format,
            force_redownload=payload.force_redownload,
        )

    snapshot = job_runner.enqueue(
        job_type="spotify",
        worker_fn=_worker,
        job_id=payload.job_id,
        initial_message="Queued Spotify mirror",
    )
    return _serialize_snapshot(snapshot)


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: str):
    snapshot = job_runner.cancel_job(job_id)
    if not snapshot:
        raise HTTPException(status_code=404, detail="Job not found")
    return _serialize_snapshot(snapshot)


@router.post("/{job_id}/retry-failed", status_code=202)
async def retry_failed_tracks(job_id: str):
    spec = job_runner.get_retry_spec(job_id)
    if not spec:
        raise HTTPException(status_code=404, detail="No failed tracks available to retry for this job")

    retry_type = spec.get("type")
    if retry_type == "playlist":
        entries = spec.get("entries") or []
        if not entries:
            raise HTTPException(status_code=400, detail="No failed playlist entries to retry")

        def _worker(jid, cancel_event):
            return downloads_service._download_playlist_entries(
                kind=spec["kind"],
                entries=entries,
                playlist_title=f"{spec['playlist_title']} (Retry)",
                playlist_dir=spec["playlist_dir"],
                resolution=spec.get("resolution"),
                bitrate=spec.get("bitrate"),
                job_id=jid,
                cancel_event=cancel_event,
            )

        snapshot = job_runner.enqueue(
            job_type="playlist",
            worker_fn=_worker,
            initial_message=f"Retrying {len(entries)} failed items",
        )
        return _serialize_snapshot(snapshot)

    if retry_type == "spotify":
        tracks = spec.get("tracks") or []
        if not tracks:
            raise HTTPException(status_code=400, detail="No failed Spotify tracks to retry")

        def _worker(jid, cancel_event):
            return spotify_service._mirror_tracks(
                tracks=tracks,
                playlist_title=f"{spec['playlist_title']} (Retry)",
                source_type=spec.get("source_type", "playlist"),
                playlist_dir=spec["playlist_dir"],
                kind=spec["kind"],
                resolution=spec.get("resolution"),
                bitrate=spec.get("bitrate"),
                job_id=jid,
                cancel_event=cancel_event,
            )

        snapshot = job_runner.enqueue(
            job_type="spotify",
            worker_fn=_worker,
            initial_message=f"Retrying {len(tracks)} failed tracks",
        )
        return _serialize_snapshot(snapshot)

    raise HTTPException(status_code=400, detail="Unsupported retry job type")
