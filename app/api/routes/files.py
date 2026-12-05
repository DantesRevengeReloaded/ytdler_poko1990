import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from app.core.config import get_settings

router = APIRouter(prefix="/api/v1/files", tags=["files"])

_AUDIO_EXTENSIONS = {".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav"}
_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".avi"}
_SKIP_EXTENSIONS = {".txt", ".json", ".part", ".ytdl", ".mhtml"}


def _resolve_safe(filepath: str) -> str:
    """Resolve filepath relative to download_dir, rejecting any path traversal."""
    normalized = (filepath or "").replace("\\", "/")
    if not normalized or normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise HTTPException(status_code=400, detail="Invalid file path")

    settings = get_settings()
    download_dir = os.path.abspath(settings.download_dir)
    candidate = os.path.abspath(os.path.join(download_dir, *normalized.split("/")))
    try:
        common = os.path.commonpath([download_dir, candidate])
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file path")
    if common != download_dir:
        raise HTTPException(status_code=400, detail="Invalid file path")
    return candidate


@router.get("")
async def list_files():
    settings = get_settings()
    download_dir = os.path.abspath(settings.download_dir)
    files = []
    for subdir in ("singledls", "playlists", "spotify_playlists"):
        dirpath = os.path.join(download_dir, subdir)
        if not os.path.exists(dirpath):
            continue
        for root, _dirs, filenames in os.walk(dirpath):
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext in _SKIP_EXTENSIONS or fname.startswith("."):
                    continue
                fp = os.path.join(root, fname)
                rel = Path(fp).relative_to(download_dir).as_posix()
                try:
                    stat = os.stat(fp)
                    if ext in _AUDIO_EXTENSIONS:
                        ftype = "audio"
                    elif ext in _VIDEO_EXTENSIONS:
                        ftype = "video"
                    else:
                        continue
                    files.append({
                        "name": fname,
                        "path": rel,
                        "size_mb": round(stat.st_size / (1024 * 1024), 2),
                        "modified": stat.st_mtime,
                        "type": ftype,
                        "category": subdir,
                    })
                except OSError:
                    pass
    files.sort(key=lambda x: x["modified"], reverse=True)
    return {"files": files, "count": len(files)}


@router.get("/root")
async def get_output_root():
    settings = get_settings()
    download_dir = os.path.abspath(settings.download_dir)
    return {
        "root": download_dir,
        "folders": {
            "single": "singledls",
            "playlists": "playlists",
            "spotify": "spotify_playlists",
        },
    }


@router.post("/open-root")
async def open_output_root():
    import subprocess
    import sys

    settings = get_settings()
    download_dir = os.path.abspath(settings.download_dir)
    os.makedirs(download_dir, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(download_dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", download_dir])
        else:
            subprocess.Popen(["xdg-open", download_dir])
        return {"status": "success", "opened": download_dir}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stream/{filepath:path}")
async def stream_file(filepath: str):
    full_path = _resolve_safe(filepath)
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File not found")
    ext = os.path.splitext(full_path)[1].lower()
    if ext in _AUDIO_EXTENSIONS:
        mime_map = {
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".ogg": "audio/ogg",
            ".opus": "audio/ogg",
            ".flac": "audio/flac",
            ".wav": "audio/wav",
        }
        media_type = mime_map.get(ext, "audio/mpeg")
    elif ext in _VIDEO_EXTENSIONS:
        media_type = "video/mp4"
    else:
        media_type = "application/octet-stream"
    return FileResponse(full_path, media_type=media_type)


@router.post("/reveal/{filepath:path}")
async def reveal_file(filepath: str):
    """Reveal a downloaded file in the OS file manager."""
    full_path = _resolve_safe(filepath)
    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail="File not found")
    parent_dir = os.path.dirname(full_path) if os.path.isfile(full_path) else full_path
    try:
        if sys.platform == "win32":
            if os.path.isfile(full_path):
                subprocess.Popen(["explorer", "/select,", full_path])
            else:
                os.startfile(parent_dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", full_path])
        else:
            subprocess.Popen(["xdg-open", parent_dir])
        return {"status": "success", "revealed": full_path}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/m3u/{folderpath:path}")
async def export_m3u(folderpath: str):
    """Generate an M3U playlist file for all media files in a folder."""
    full_dir = _resolve_safe(folderpath)
    if not os.path.isdir(full_dir):
        raise HTTPException(status_code=404, detail="Folder not found")

    media_exts = _AUDIO_EXTENSIONS | _VIDEO_EXTENSIONS
    entries = []
    for fname in sorted(os.listdir(full_dir)):
        fp = os.path.join(full_dir, fname)
        if os.path.isfile(fp) and os.path.splitext(fname)[1].lower() in media_exts:
            entries.append(fname)

    if not entries:
        raise HTTPException(status_code=404, detail="No media files in folder")

    lines = ["#EXTM3U"]
    for fname in entries:
        title = os.path.splitext(fname)[0]
        lines.append(f"#EXTINF:-1,{title}")
        lines.append(fname)

    playlist_name = os.path.basename(full_dir.rstrip("/\\")) or "playlist"
    return PlainTextResponse(
        content="\n".join(lines) + "\n",
        media_type="audio/x-mpegurl",
        headers={"Content-Disposition": f'attachment; filename="{playlist_name}.m3u"'},
    )


@router.delete("/folder/{folderpath:path}")
async def delete_folder(folderpath: str):
    """Delete a playlist subfolder inside playlists/ or spotify_playlists/."""
    normalized = (folderpath or "").replace("\\", "/").strip("/")
    parts = [p for p in normalized.split("/") if p]
    if len(parts) < 2 or parts[0] not in ("playlists", "spotify_playlists"):
        raise HTTPException(status_code=400, detail="Only playlist subfolders can be deleted")

    full_dir = _resolve_safe(normalized)
    if not os.path.isdir(full_dir):
        raise HTTPException(status_code=404, detail="Folder not found")

    shutil.rmtree(full_dir)
    logging.info("Deleted playlist folder: %s", full_dir)
    return {"deleted_folder": normalized}


@router.delete("/{filepath:path}")
async def delete_file(filepath: str):
    full_path = _resolve_safe(filepath)
    if not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="File not found")
    os.remove(full_path)
    logging.info(f"Deleted file: {full_path}")
    return {"deleted": filepath}
