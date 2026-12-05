from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from app.core.config import get_settings
from app.services import db_manager

logger = logging.getLogger(__name__)

ACTIVE_PHASES = {"queued", "start", "metadata", "downloading", "postprocessing", "finishing"}
TERMINAL_PHASES = {"done", "error", "cancelled", "interrupted"}


class JobCancelledError(Exception):
    """Raised inside a download worker when the user cancels a job."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_speed(speed_bytes: float | None) -> str | None:
    if not speed_bytes or speed_bytes <= 0:
        return None
    if speed_bytes >= 1024 * 1024:
        return f"{speed_bytes / (1024 * 1024):.1f} MB/s"
    if speed_bytes >= 1024:
        return f"{speed_bytes / 1024:.0f} KB/s"
    return f"{speed_bytes:.0f} B/s"


def _format_eta(eta_seconds: float | int | None) -> str | None:
    if eta_seconds is None or eta_seconds < 0:
        return None
    secs = int(eta_seconds)
    mins, rem = divmod(secs, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def _serialize_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    out = dict(snapshot)
    for dt_key in ("started_at", "updated_at"):
        val = out.get(dt_key)
        if isinstance(val, datetime):
            out[dt_key] = val.isoformat()
    return out


class JobRunner:
    """Thread-safe background job queue with cancellation, retry specs, and SSE broadcast."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._futures: dict[str, concurrent.futures.Future] = {}
        self._retry_specs: dict[str, dict[str, Any]] = {}
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()
        self._executor: concurrent.futures.ThreadPoolExecutor | None = None

    def _get_executor(self) -> concurrent.futures.ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                max_workers = max(1, int(get_settings().max_concurrent_downloads or 3))
                self._executor = concurrent.futures.ThreadPoolExecutor(
                    max_workers=max_workers,
                    thread_name_prefix="pokodler-job",
                )
            return self._executor

    def shutdown(self) -> None:
        with self._lock:
            for ev in self._cancel_events.values():
                ev.set()
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    # ── SSE Pub/Sub ──────────────────────────────────────────────────────────

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        with self._lock:
            self._subscribers.add((loop, queue))
        return queue

    def unsubscribe(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard((loop, queue))

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        if not subs:
            return
        data = {"event": event_type, "job": _serialize_snapshot(payload)}
        for loop, queue in subs:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._enqueue_nonblocking, queue, data)
            except RuntimeError:
                pass

    @staticmethod
    def _enqueue_nonblocking(queue: asyncio.Queue, item: dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    # ── Job State Management ─────────────────────────────────────────────────

    def get_cancel_event(self, job_id: str) -> threading.Event:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev is None:
                ev = threading.Event()
                self._cancel_events[job_id] = ev
            return ev

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            return bool(ev and ev.is_set())

    def set_progress(self, job_id: str, persist: bool = True, **fields: Any) -> dict[str, Any]:
        now = fields.pop("updated_at", None) or _utc_now()
        with self._lock:
            current = dict(self._jobs.get(job_id, {"job_id": job_id}))
            current.update(fields)
            current["job_id"] = job_id
            current["updated_at"] = now

            # Compute progress_percent automatically if not explicitly supplied
            if "progress_percent" not in fields:
                total = current.get("total") or 0
                completed = current.get("completed") or 0
                if total:
                    current["progress_percent"] = round(min(100.0, max(0.0, (completed / total) * 100.0)), 1)
                elif current.get("phase") == "done":
                    current["progress_percent"] = 100.0

            self._jobs[job_id] = current
            snapshot = dict(current)

        if persist:
            try:
                db_manager.upsert_job(job_id, **snapshot)
            except Exception:
                pass

        self._broadcast("job_update", snapshot)
        return snapshot

    def start_progress(
        self,
        job_id: str,
        job_type: str,
        message: str = "",
        total: int | None = None,
        phase: str = "start",
    ) -> dict[str, Any]:
        now = _utc_now()
        return self.set_progress(
            job_id,
            job_type=job_type,
            phase=phase,
            message=message,
            total=total,
            completed=0,
            progress_percent=0.0,
            speed=None,
            eta=None,
            started_at=now,
            updated_at=now,
            error=None,
        )

    def finish_progress(
        self,
        job_id: str,
        message: str = "Completed",
        error: str | None = None,
        cancelled: bool = False,
        result: dict[str, Any] | None = None,
        failed_count: int = 0,
        can_retry: bool = False,
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            entry = dict(self._jobs.get(job_id, {}))
        total = entry.get("total")
        completed = entry.get("completed")

        if cancelled:
            phase = "cancelled"
            final_message = message or "Cancelled by user"
            pct = entry.get("progress_percent") or 0.0
        elif error:
            phase = "error"
            final_message = error
            pct = entry.get("progress_percent") or 0.0
        else:
            phase = "done"
            final_message = message
            pct = 100.0
            if completed is None and total is not None:
                completed = total

        extra: dict[str, Any] = {
            "phase": phase,
            "message": final_message,
            "error": error,
            "completed": completed,
            "progress_percent": pct,
            "speed": None,
            "eta": None,
            "updated_at": now,
            "failed_count": failed_count,
            "can_retry": can_retry,
        }
        if result is not None:
            extra["result"] = result
        return self.set_progress(job_id, **extra)

    def store_retry_spec(self, job_id: str, spec: dict[str, Any]) -> None:
        with self._lock:
            self._retry_specs[job_id] = spec

    def get_retry_spec(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            spec = self._retry_specs.get(job_id)
            return dict(spec) if spec else None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry:
                return dict(entry)
        try:
            row = db_manager.get_job(job_id)
            if row:
                total = row.get("total") or 0
                completed = row.get("completed") or 0
                row["progress_percent"] = (
                    round(min(100.0, max(0.0, (completed / total) * 100.0)), 1)
                    if total
                    else (100.0 if row.get("phase") == "done" else None)
                )
            return row
        except Exception:
            return None

    def list_jobs(self, limit: int = 25) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        try:
            for row in db_manager.get_recent_jobs(limit=limit):
                total = row.get("total") or 0
                completed = row.get("completed") or 0
                row["progress_percent"] = (
                    round(min(100.0, max(0.0, (completed / total) * 100.0)), 1)
                    if total
                    else (100.0 if row.get("phase") == "done" else None)
                )
                merged[row["job_id"]] = row
        except Exception:
            pass

        with self._lock:
            for jid, entry in self._jobs.items():
                merged[jid] = dict(entry)

        def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
            is_active = 0 if item.get("phase") in ACTIVE_PHASES else 1
            updated = item.get("updated_at")
            ts = updated.isoformat() if isinstance(updated, datetime) else str(updated or "")
            return (is_active, ts)

        # Active jobs first, then newest updated_at first
        active = [j for j in merged.values() if j.get("phase") in ACTIVE_PHASES]
        inactive = [j for j in merged.values() if j.get("phase") not in ACTIVE_PHASES]
        active.sort(key=lambda x: _sort_key(x)[1], reverse=True)
        inactive.sort(key=lambda x: _sort_key(x)[1], reverse=True)
        return (active + inactive)[:limit]

    # ── Enqueue & Cancel ─────────────────────────────────────────────────────

    def enqueue(
        self,
        job_type: str,
        worker_fn: Callable[[str, threading.Event], dict[str, Any]],
        job_id: str | None = None,
        initial_message: str = "Queued",
    ) -> dict[str, Any]:
        jid = job_id or str(uuid.uuid4())
        cancel_event = self.get_cancel_event(jid)
        cancel_event.clear()

        snapshot = self.start_progress(
            jid,
            job_type=job_type,
            message=initial_message,
            total=None,
            phase="queued",
        )

        def _run() -> None:
            if cancel_event.is_set():
                self.finish_progress(jid, message="Cancelled before start", cancelled=True)
                return
            try:
                result = worker_fn(jid, cancel_event)
                if cancel_event.is_set():
                    self.finish_progress(jid, message="Cancelled by user", cancelled=True, result=result)
                    return

                # Extract failure info for retry-failed support
                failed_count = 0
                if isinstance(result, dict):
                    if "failed" in result:
                        failed_count = int(result.get("failed") or 0)
                    elif "items" in result and "track_count" in result:
                        failed_count = sum(
                            1 for it in (result.get("items") or []) if it.get("status") == "failed"
                        )
                can_retry = failed_count > 0 and self.get_retry_spec(jid) is not None

                with self._lock:
                    existing_msg = self._jobs.get(jid, {}).get("message") or "Completed"
                    existing_phase = self._jobs.get(jid, {}).get("phase")
                if existing_phase not in TERMINAL_PHASES or result is not None:
                    self.finish_progress(
                        jid,
                        message=existing_msg,
                        result=result,
                        failed_count=failed_count,
                        can_retry=can_retry,
                    )
            except JobCancelledError:
                self.finish_progress(jid, message="Cancelled by user", cancelled=True)
            except Exception as exc:
                logger.error("Background job %s (%s) failed: %s", jid, job_type, exc)
                self.finish_progress(jid, error=str(exc), message="Failed")

        future = self._get_executor().submit(_run)
        with self._lock:
            self._futures[jid] = future
        return snapshot

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        job = self.get_job(job_id)
        if not job:
            return None
        if job.get("phase") in TERMINAL_PHASES:
            return job

        ev = self.get_cancel_event(job_id)
        ev.set()

        with self._lock:
            fut = self._futures.get(job_id)
        if fut and fut.cancel():
            return self.finish_progress(job_id, message="Cancelled while queued", cancelled=True)

        return self.set_progress(job_id, message="Cancelling...", speed=None, eta=None)

    def mark_interrupted_jobs(self) -> int:
        """Mark any leftover active jobs in SQLite as interrupted after a restart."""
        updated = 0
        try:
            recent = db_manager.get_recent_jobs(limit=50)
            now = _utc_now()
            for row in recent:
                if row.get("phase") in ACTIVE_PHASES:
                    db_manager.upsert_job(
                        row["job_id"],
                        job_type=row.get("job_type"),
                        phase="interrupted",
                        message="Interrupted by app restart",
                        total=row.get("total"),
                        completed=row.get("completed"),
                        playlist_title=row.get("playlist_title"),
                        error="Interrupted by app restart",
                        started_at=row.get("started_at"),
                        updated_at=now,
                    )
                    updated += 1
        except Exception as exc:
            logger.debug("Could not mark interrupted jobs: %s", exc)
        return updated

    # ── yt-dlp Progress Hooks ────────────────────────────────────────────────

    def make_ytdlp_hooks(
        self,
        job_id: str | None,
        cancel_event: threading.Event | None = None,
        item_index: int | None = None,
        total_items: int | None = None,
        label: str | None = None,
    ) -> tuple[list[Callable], list[Callable]]:
        """Build yt-dlp progress_hooks and postprocessor_hooks with live %/speed/ETA and cancellation."""
        last_emit = {"t": 0.0}

        def _check_cancel() -> None:
            if (cancel_event and cancel_event.is_set()) or (job_id and self.is_cancelled(job_id)):
                raise JobCancelledError("Cancelled by user")

        def progress_hook(d: dict[str, Any]) -> None:
            _check_cancel()
            if not job_id:
                return

            status = d.get("status")
            now = time.monotonic()

            if status == "downloading":
                if now - last_emit["t"] < 0.25:
                    return
                last_emit["t"] = now

                total_bytes = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded_bytes = d.get("downloaded_bytes") or 0
                frac = min(1.0, max(0.0, downloaded_bytes / total_bytes)) if total_bytes else 0.0

                if item_index is not None and total_items:
                    overall_pct = ((item_index - 1) + frac) / total_items * 100.0
                    prefix = f"{label}: " if label else ""
                    msg = f"{prefix}Downloading {item_index}/{total_items} ({frac * 100:.0f}%)"
                else:
                    overall_pct = frac * 100.0
                    msg = f"Downloading {label or 'media'} ({overall_pct:.0f}%)" if total_bytes else f"Downloading {label or 'media'}..."

                self.set_progress(
                    job_id,
                    persist=False,
                    phase="downloading",
                    message=msg,
                    progress_percent=round(min(99.5, overall_pct), 1),
                    speed=_format_speed(d.get("speed")),
                    eta=_format_eta(d.get("eta")),
                )
            elif status == "finished":
                prefix = f"{label}: " if label else ""
                msg = (
                    f"{prefix}Converting {item_index}/{total_items}..."
                    if item_index is not None and total_items
                    else "Converting / finalizing..."
                )
                self.set_progress(
                    job_id,
                    persist=False,
                    phase="postprocessing",
                    message=msg,
                    speed=None,
                    eta=None,
                )

        def postprocessor_hook(d: dict[str, Any]) -> None:
            _check_cancel()

        return [progress_hook], [postprocessor_hook]


job_runner = JobRunner()


def format_sse_event(data: dict[str, Any], event_name: str = "message") -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"
