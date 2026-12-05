import asyncio
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Dict, Literal

import yt_dlp

from app.core.config import get_settings
from app.core.paths import get_ffmpeg_location, sanitize_filename
from app.services import db_manager
from app.services.job_runner import JobCancelledError, job_runner

DownloadKind = Literal["audio", "video"]
SUPPORTED_AUDIO_FORMATS = ("mp3", "m4a", "opus", "flac")


def normalize_audio_format(fmt: str | None) -> str:
    cleaned = (fmt or "mp3").strip().lower()
    return cleaned if cleaned in SUPPORTED_AUDIO_FORMATS else "mp3"


def validate_media_file(filepath: str) -> None:
    """Reject empty files, .mhtml storyboards, or HTML error pages saved as media."""
    if not os.path.isfile(filepath):
        raise ValueError(f"Expected media file not found: {filepath}")
    ext = os.path.splitext(filepath)[1].lower()
    if ext in {".mhtml", ".html", ".htm"}:
        os.remove(filepath)
        raise ValueError(f"Rejected non-media fallback file ({ext})")
    size = os.path.getsize(filepath)
    if size < 1024:
        os.remove(filepath)
        raise ValueError(f"Downloaded file is unexpectedly small ({size} bytes)")
    with open(filepath, "rb") as f:
        head = f.read(64).lstrip()
    lowered = head.lower()
    if lowered.startswith((b"mime-version:", b"<!doctype", b"<html", b"from: <saved")):
        os.remove(filepath)
        raise ValueError("Rejected HTML/MHTML content saved instead of media")

# Semaphore initialized lazily on first async call.
_download_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _download_semaphore
    if _download_semaphore is None:
        settings = get_settings()
        _download_semaphore = asyncio.Semaphore(settings.max_concurrent_downloads)
    return _download_semaphore


def _set_progress(job_id: str, **fields) -> None:
    job_runner.set_progress(job_id, **fields)


def _start_progress(job_id: str, job_type: str, message: str = "", total: int | None = None) -> None:
    job_runner.start_progress(job_id, job_type=job_type, message=message, total=total)


def _finish_progress(job_id: str, message: str = "Completed", error: str | None = None) -> None:
    job_runner.finish_progress(job_id, message=message, error=error)


def get_progress(job_id: str) -> Dict | None:
    return job_runner.get_job(job_id)


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _sanitize(name: str) -> str:
    return sanitize_filename(name, fallback="playlist")


def _base_opts(download_dir: str) -> Dict:
    opts: Dict = {
        "outtmpl": os.path.join(download_dir, "%(title)s.%(ext)s"),
        "quiet": True,
        "noplaylist": True,
        "merge_output_format": "mp4",
        "windowsfilenames": True,
    }
    ffmpeg_loc = get_ffmpeg_location()
    if ffmpeg_loc:
        opts["ffmpeg_location"] = ffmpeg_loc
    return opts


def _write_id3_tags(
    filepath: str,
    title: str,
    artist: str = "",
    album: str | None = None,
    year: str | None = None,
    artwork_url: str | None = None,
) -> None:
    try:
        if not filepath.lower().endswith(".mp3"):
            import mutagen

            audio_file = mutagen.File(filepath, easy=True)
            if audio_file is not None:
                audio_file["title"] = title
                if artist:
                    audio_file["artist"] = artist
                if album:
                    audio_file["album"] = album
                if year:
                    audio_file["date"] = str(year)
                audio_file.save()
            return

        from mutagen.id3 import ID3, TIT2, TPE1, TALB, TDRC, APIC
        from mutagen.mp3 import MP3
        import requests as req

        audio = MP3(filepath, ID3=ID3)
        try:
            audio.add_tags()
        except Exception:
            pass  # Tags already exist

        audio.tags["TIT2"] = TIT2(encoding=3, text=title)
        if artist:
            audio.tags["TPE1"] = TPE1(encoding=3, text=artist)
        if album:
            audio.tags["TALB"] = TALB(encoding=3, text=album)
        if year:
            audio.tags["TDRC"] = TDRC(encoding=3, text=str(year))
        if artwork_url:
            try:
                resp = req.get(artwork_url, timeout=10)
                if resp.status_code == 200:
                    audio.tags["APIC"] = APIC(
                        encoding=3,
                        mime="image/jpeg",
                        type=3,
                        desc="Cover",
                        data=resp.content,
                    )
            except Exception:
                pass
        audio.save(v2_version=3)
    except Exception as e:
        logging.warning(f"Could not write audio tags to {filepath}: {e}")


def download_audio(
    url: str,
    bitrate: str | None = "192",
    job_id: str | None = None,
    cancel_event: threading.Event | None = None,
    audio_format: str | None = "mp3",
    force_redownload: bool = False,
) -> Dict:
    codec = normalize_audio_format(audio_format)
    logging.info(f"Starting audio ({codec}) download for URL: {url}")
    started_at = datetime.now(timezone.utc)
    settings = get_settings()
    download_dir = os.path.join(settings.download_dir, "singledls")
    _ensure_dir(download_dir)
    if job_id:
        _start_progress(job_id, job_type="single", message="Fetching metadata", total=1)
    opts = _base_opts(download_dir)
    progress_hooks, pp_hooks = job_runner.make_ytdlp_hooks(job_id, cancel_event=cancel_event, label="audio")
    pp: Dict = {
        "key": "FFmpegExtractAudio",
        "preferredcodec": codec,
    }
    if codec != "flac":
        pp["preferredquality"] = bitrate or "192"
    opts.update(
        {
            "format": "bestaudio[ext!=mhtml]/bestaudio/best",
            "progress_hooks": progress_hooks,
            "postprocessor_hooks": pp_hooks,
            "postprocessors": [pp],
        }
    )
    try:
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Cancelled by user")
        with yt_dlp.YoutubeDL(opts) as ydl:
            logging.info(f"Extracting info and downloading audio from {url}")
            info = ydl.extract_info(url, download=True)
            filepath = ydl.prepare_filename(info)
            expected_ext = f".{codec}"
            if not filepath.lower().endswith(expected_ext):
                base, _ = os.path.splitext(filepath)
                filepath = base + expected_ext
            validate_media_file(filepath)
    except JobCancelledError:
        if job_id:
            job_runner.finish_progress(job_id, message="Cancelled by user", cancelled=True)
        raise
    except Exception as exc:
        if job_id:
            _finish_progress(job_id, error=str(exc), message="Failed")
        raise
    logging.info(f"Audio extraction and download finished for {url}")
    size_mb = round(os.path.getsize(filepath) / (1024 * 1024), 2)
    duration_minutes = round((info.get("duration") or 0) / 60, 2)
    downloaded_at = datetime.now(timezone.utc)
    duration_seconds = (downloaded_at - started_at).total_seconds()
    if job_id:
        _set_progress(job_id, phase="finishing", message="Finalizing", completed=1, total=1, updated_at=downloaded_at)
    db_manager.store_song(
        kind="audio",
        title=info.get("title", "unknown"),
        length_minutes=duration_minutes,
        size_mb=size_mb,
        downloaded_at=downloaded_at,
        url=url,
    )
    vid_id = info.get("id")
    if vid_id:
        db_manager.record_archive(
            archive_key=f"yt:audio:{codec}:{vid_id}",
            source="single",
            playlist_key=None,
            title=info.get("title", "unknown"),
            filepath=filepath,
            downloaded_at=downloaded_at,
        )
    # Write audio tags
    upload_date = info.get("upload_date", "")
    year = upload_date[:4] if upload_date and len(upload_date) >= 4 else None
    _write_id3_tags(
        filepath,
        title=info.get("title", "unknown"),
        artist=info.get("uploader") or info.get("channel") or "",
        year=year,
        artwork_url=info.get("thumbnail"),
    )
    logging.info(f"Audio download completed: {filepath}")
    result = {
        "title": info.get("title", "unknown"),
        "filepath": filepath,
        "size_mb": size_mb,
        "duration_minutes": duration_minutes,
        "downloaded_at": downloaded_at,
        "url": url,
        "kind": "audio",
        "job_id": job_id or "",
        "duration_seconds": duration_seconds,
    }
    if job_id:
        job_runner.finish_progress(job_id, message=f"Saved {os.path.basename(filepath)}", result=result)
    return result


def download_video(
    url: str,
    resolution: str | None = None,
    job_id: str | None = None,
    cancel_event: threading.Event | None = None,
) -> Dict:
    logging.info(f"Starting video download for URL: {url}")
    started_at = datetime.now(timezone.utc)
    settings = get_settings()
    download_dir = os.path.join(settings.download_dir, "singledls")
    _ensure_dir(download_dir)
    if job_id:
        _start_progress(job_id, job_type="single", message="Fetching metadata", total=1)
    opts = _base_opts(download_dir)
    progress_hooks, pp_hooks = job_runner.make_ytdlp_hooks(job_id, cancel_event=cancel_event, label="video")
    fmt = "bestvideo+bestaudio/best" if resolution in (None, "highest") else f"bestvideo[height<={resolution[:-1]}]+bestaudio/best"
    opts.update({
        "format": fmt,
        "progress_hooks": progress_hooks,
        "postprocessor_hooks": pp_hooks,
    })
    try:
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Cancelled by user")
        with yt_dlp.YoutubeDL(opts) as ydl:
            logging.info(f"Extracting info and downloading video from {url}")
            info = ydl.extract_info(url, download=True)
            filepath = ydl.prepare_filename(info)
    except JobCancelledError:
        if job_id:
            job_runner.finish_progress(job_id, message="Cancelled by user", cancelled=True)
        raise
    except Exception as exc:
        if job_id:
            _finish_progress(job_id, error=str(exc), message="Failed")
        raise
    logging.info(f"Video extraction and download finished for {url}")
    size_mb = round(os.path.getsize(filepath) / (1024 * 1024), 2)
    duration_minutes = round((info.get("duration") or 0) / 60, 2)
    downloaded_at = datetime.now(timezone.utc)
    duration_seconds = (downloaded_at - started_at).total_seconds()
    if job_id:
        _set_progress(job_id, phase="finishing", message="Finalizing", completed=1, total=1, updated_at=downloaded_at)
    db_manager.store_song(
        kind="video",
        title=info.get("title", "unknown"),
        length_minutes=duration_minutes,
        size_mb=size_mb,
        downloaded_at=downloaded_at,
        url=url,
    )
    logging.info(f"Video download completed: {filepath}")
    result = {
        "title": info.get("title", "unknown"),
        "filepath": filepath,
        "size_mb": size_mb,
        "duration_minutes": duration_minutes,
        "downloaded_at": downloaded_at,
        "url": url,
        "kind": "video",
        "job_id": job_id or "",
        "duration_seconds": duration_seconds,
    }
    if job_id:
        job_runner.finish_progress(job_id, message=f"Saved {os.path.basename(filepath)}", result=result)
    return result


async def download(kind: DownloadKind, url: str, resolution: str | None = None, bitrate: str | None = None, job_id: str | None = None) -> Dict:
    async with _get_semaphore():
        if kind == "audio":
            return await asyncio.to_thread(download_audio, url, bitrate, job_id)
        return await asyncio.to_thread(download_video, url, resolution, job_id)


def _playlist_opts(
    download_dir: str,
    for_video: bool,
    resolution: str | None,
    bitrate: str | None,
    audio_format: str | None = "mp3",
) -> Dict:
    opts = _base_opts(download_dir)
    opts["noplaylist"] = False
    opts["ignoreerrors"] = True
    if for_video:
        fmt = (
            "bestvideo[ext!=mhtml]+bestaudio[ext!=mhtml]/best[ext!=mhtml]"
            if resolution in (None, "highest")
            else f"bestvideo[height<={resolution[:-1]}][ext!=mhtml]+bestaudio[ext!=mhtml]/best[ext!=mhtml]"
        )
        opts.update({"format": fmt})
    else:
        codec = normalize_audio_format(audio_format)
        pp: Dict = {
            "key": "FFmpegExtractAudio",
            "preferredcodec": codec,
        }
        if codec != "flac":
            pp["preferredquality"] = bitrate or "192"
        opts.update(
            {
                "format": "bestaudio[ext!=mhtml]/bestaudio/best",
                "postprocessors": [pp],
            }
        )
    return opts


def _download_playlist_entries(
    kind: DownloadKind,
    entries: list[Dict],
    playlist_title: str,
    playlist_dir: str,
    fallback_url: str = "",
    resolution: str | None = None,
    bitrate: str | None = None,
    job_id: str | None = None,
    cancel_event: threading.Event | None = None,
    audio_format: str | None = "mp3",
    force_redownload: bool = False,
) -> Dict:
    codec = normalize_audio_format(audio_format)
    started_at = datetime.now(timezone.utc)
    _ensure_dir(playlist_dir)
    opts = _playlist_opts(
        playlist_dir,
        for_video=(kind == "video"),
        resolution=resolution,
        bitrate=bitrate,
        audio_format=codec,
    )
    opts["outtmpl"] = os.path.join(playlist_dir, "%(playlist_index)03d_%(title)s.%(ext)s")

    items = []
    failures: list[Dict[str, str | None]] = []
    total_for_progress = len(entries)
    downloaded = 0
    skipped_existing = 0

    try:
        if job_id:
            _set_progress(
                job_id,
                total=total_for_progress or None,
                playlist_title=playlist_title,
                message=f"{playlist_title}: Total {total_for_progress or 'unknown'} songs",
                updated_at=datetime.now(timezone.utc),
            )

        for idx, entry in enumerate(entries, start=1):
            if (cancel_event and cancel_event.is_set()) or (job_id and job_runner.is_cancelled(job_id)):
                raise JobCancelledError("Cancelled by user")
            if not entry:
                continue
            entry_url = entry.get("webpage_url") or entry.get("url") or entry.get("id") or fallback_url
            entry_title = entry.get("title") or f"item_{idx}"
            entry_id = entry.get("id") or entry_url
            archive_key = f"yt:{kind}:{codec if kind == 'audio' else (resolution or 'highest')}:{entry_id}"

            if not force_redownload:
                existing_fp = db_manager.is_archived(archive_key)
                if existing_fp:
                    skipped_existing += 1
                    downloaded += 1
                    size_mb = round(os.path.getsize(existing_fp) / (1024 * 1024), 2)
                    items.append(
                        {
                            "title": entry_title,
                            "filepath": existing_fp,
                            "size_mb": size_mb,
                            "duration_minutes": round((entry.get("duration") or 0) / 60, 2),
                            "downloaded_at": datetime.now(timezone.utc),
                            "url": entry_url,
                            "kind": kind,
                            "job_id": job_id or "",
                        }
                    )
                    if job_id:
                        _set_progress(
                            job_id,
                            phase="downloading",
                            message=f"{playlist_title}: Skipped existing {idx}/{total_for_progress}",
                            completed=idx,
                            total=total_for_progress or None,
                            updated_at=datetime.now(timezone.utc),
                            playlist_title=playlist_title,
                        )
                    continue

            entry_opts = dict(opts)
            entry_opts["outtmpl"] = os.path.join(playlist_dir, f"{idx:03d}_%(title)s.%(ext)s")
            entry_opts["ignoreerrors"] = False
            progress_hooks, pp_hooks = job_runner.make_ytdlp_hooks(
                job_id,
                cancel_event=cancel_event,
                item_index=idx,
                total_items=total_for_progress,
                label=playlist_title,
            )
            entry_opts["progress_hooks"] = progress_hooks
            entry_opts["postprocessor_hooks"] = pp_hooks
            try:
                with yt_dlp.YoutubeDL(entry_opts) as ydl:
                    info = ydl.extract_info(entry_url, download=True)
                    title = info.get("title", entry_title)
                    duration_minutes = round((info.get("duration") or 0) / 60, 2)
                    base_fn = ydl.prepare_filename(info)
                    filepath = base_fn
                    if kind == "audio" and not filepath.lower().endswith(f".{codec}"):
                        base, _ = os.path.splitext(base_fn)
                        filepath = base + f".{codec}"
                    if not os.path.exists(filepath):
                        alt = base_fn.rsplit(".", 1)[0]
                        for ext in (f".{codec}", ".mp3", ".m4a", ".opus", ".flac", ".mp4"):
                            candidate = alt + ext
                            if os.path.exists(candidate):
                                filepath = candidate
                                break
                    validate_media_file(filepath)
                    size_mb = round(os.path.getsize(filepath) / (1024 * 1024), 2) if os.path.exists(filepath) else 0
                    downloaded_at = datetime.now(timezone.utc)
                    downloaded += 1
                    if job_id:
                        _set_progress(
                            job_id,
                            phase="downloading",
                            message=f"{playlist_title}: Downloaded {downloaded}/{total_for_progress} songs",
                            completed=idx,
                            total=total_for_progress or None,
                            updated_at=downloaded_at,
                            playlist_title=playlist_title,
                        )
                    db_manager.store_song(
                        kind=kind,
                        title=title,
                        length_minutes=duration_minutes,
                        size_mb=size_mb,
                        downloaded_at=downloaded_at,
                        url=entry_url,
                    )
                    db_manager.record_archive(
                        archive_key=archive_key,
                        source="playlist",
                        playlist_key=_sanitize(playlist_title),
                        title=title,
                        filepath=filepath,
                        downloaded_at=downloaded_at,
                    )
                    if kind == "audio" and os.path.exists(filepath):
                        upload_date = info.get("upload_date", "")
                        year = upload_date[:4] if upload_date and len(upload_date) >= 4 else None
                        _write_id3_tags(
                            filepath,
                            title=title,
                            artist=info.get("uploader") or info.get("channel") or "",
                            year=year,
                            artwork_url=info.get("thumbnail"),
                        )
                    items.append(
                        {
                            "title": title,
                            "filepath": filepath,
                            "size_mb": size_mb,
                            "duration_minutes": duration_minutes,
                            "downloaded_at": downloaded_at,
                            "url": entry_url,
                            "kind": kind,
                            "job_id": job_id or "",
                        }
                    )
            except JobCancelledError:
                raise
            except Exception as exc:
                error_msg = str(exc)
                logging.warning(f"Skipping playlist item {idx} ({entry_title}): {error_msg}")
                failures.append({"title": entry_title, "url": entry_url, "error": error_msg})
                if job_id:
                    _set_progress(
                        job_id,
                        phase="downloading",
                        message=f"{playlist_title}: Downloaded {downloaded}/{total_for_progress} songs (skipped {len(failures)})",
                        completed=idx,
                        total=total_for_progress or None,
                        updated_at=datetime.now(timezone.utc),
                        playlist_title=playlist_title,
                    )
                continue
    except JobCancelledError:
        if job_id:
            job_runner.finish_progress(job_id, message=f"{playlist_title}: Cancelled ({downloaded}/{total_for_progress})", cancelled=True)
        raise
    except Exception as exc:
        if job_id:
            _finish_progress(job_id, error=str(exc), message="Failed")
        raise

    summary_total = total_for_progress or (len(items) + len(failures))
    logging.info(
        f"Playlist download completed: {len(items)} items in {playlist_title} "
        f"(existing: {skipped_existing}, failed: {len(failures)})"
    )
    finished_at = datetime.now(timezone.utc)
    duration_seconds = (finished_at - started_at).total_seconds()
    result = {
        "count": len(items),
        "items": items,
        "playlist_title": playlist_title,
        "job_id": job_id or "",
        "duration_seconds": duration_seconds,
        "failed": len(failures),
        "errors": failures,
    }
    if job_id and failures:
        job_runner.store_retry_spec(
            job_id,
            {
                "type": "playlist",
                "kind": kind,
                "resolution": resolution,
                "bitrate": bitrate,
                "audio_format": codec,
                "playlist_title": playlist_title,
                "playlist_dir": playlist_dir,
                "entries": [{"title": f.get("title"), "url": f.get("url")} for f in failures if f.get("url")],
            },
        )
    if job_id:
        if len(items) == 0 and failures:
            job_runner.finish_progress(
                job_id,
                error=f"{playlist_title}: all {summary_total} songs failed",
                result=result,
                failed_count=len(failures),
                can_retry=True,
            )
        else:
            summary_message = f"{playlist_title}: {len(items)}/{summary_total} songs"
            if skipped_existing:
                summary_message += f" ({skipped_existing} already saved)"
            if failures:
                summary_message += f" ({len(failures)} failed)"
            job_runner.finish_progress(
                job_id,
                message=summary_message,
                result=result,
                failed_count=len(failures),
                can_retry=bool(failures),
            )
    return result


def download_playlist(
    kind: DownloadKind,
    url: str,
    resolution: str | None = None,
    bitrate: str | None = None,
    job_id: str | None = None,
    cancel_event: threading.Event | None = None,
    audio_format: str | None = "mp3",
    force_redownload: bool = False,
) -> Dict:
    logging.info(f"Starting playlist download for URL: {url}")
    settings = get_settings()
    base_dir = os.path.join(settings.download_dir, "playlists")
    _ensure_dir(base_dir)

    if job_id:
        _start_progress(job_id, job_type="playlist", message="Fetching playlist metadata", total=None)

    meta_opts = _playlist_opts(
        base_dir,
        for_video=(kind == "video"),
        resolution=resolution,
        bitrate=bitrate,
        audio_format=audio_format,
    )
    try:
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Cancelled by user")
        with yt_dlp.YoutubeDL(meta_opts) as ydl_meta:
            logging.info(f"Extracting playlist metadata from {url}")
            info = ydl_meta.extract_info(url, download=False)
        logging.info(f"Playlist metadata extracted: {info.get('title', 'unknown')}")
    except JobCancelledError:
        if job_id:
            job_runner.finish_progress(job_id, message="Cancelled by user", cancelled=True)
        raise
    except Exception as exc:
        if job_id:
            _finish_progress(job_id, error=str(exc), message="Metadata failed")
        raise

    entries_meta = [e for e in (info.get("entries", []) or []) if e]
    total_entries = len(entries_meta)
    playlist_title = info.get("title") or "playlist"
    # Reuse stable folder name for incremental sync; timestamp only on force_redownload
    if force_redownload:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        playlist_dir = os.path.join(base_dir, f"{_sanitize(playlist_title)}_{timestamp}")
    else:
        playlist_dir = os.path.join(base_dir, _sanitize(playlist_title))

    if job_id:
        _set_progress(
            job_id,
            phase="metadata",
            playlist_title=playlist_title,
            message=f"Found {total_entries} songs in {playlist_title}",
            total=total_entries or None,
            updated_at=datetime.now(timezone.utc),
        )

    return _download_playlist_entries(
        kind=kind,
        entries=entries_meta,
        playlist_title=playlist_title,
        playlist_dir=playlist_dir,
        fallback_url=url,
        resolution=resolution,
        bitrate=bitrate,
        job_id=job_id,
        cancel_event=cancel_event,
        audio_format=audio_format,
        force_redownload=force_redownload,
    )


async def download_playlist_async(kind: DownloadKind, url: str, resolution: str | None = None, bitrate: str | None = None, job_id: str | None = None) -> Dict:
    async with _get_semaphore():
        return await asyncio.to_thread(download_playlist, kind, url, resolution, bitrate, job_id)


def cleanup_old_files() -> None:
    settings = get_settings()
    if not settings.cleanup_days:
        return
    import time
    cutoff = time.time() - (settings.cleanup_days * 86400)
    for subdir in ("singledls", "playlists", "spotify_playlists"):
        dirpath = os.path.join(settings.download_dir, subdir)
        if not os.path.exists(dirpath):
            continue
        for root, _dirs, files in os.walk(dirpath):
            for fname in files:
                fp = os.path.join(root, fname)
                try:
                    if os.path.getmtime(fp) < cutoff:
                        os.remove(fp)
                        logging.info(f"Cleanup: removed {fp}")
                except OSError:
                    pass
