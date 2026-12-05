import asyncio
import logging
import os
import platform
import shutil
import subprocess
import sys
from fastapi import APIRouter, HTTPException, Query

from app.core.config import get_settings
from app.core.paths import get_ffmpeg_location, get_log_file_path, is_frozen
from app.db.session import get_db_file

router = APIRouter(prefix="/api/v1/system", tags=["system"])
logger = logging.getLogger(__name__)


def _get_log_file_path() -> str:
    return str(get_log_file_path())


def _probe_ffmpeg_version(ffmpeg_path: str | None) -> str | None:
    if not ffmpeg_path:
        return None
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-version"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        first_line = (proc.stdout or "").splitlines()[0].strip() if proc.stdout else ""
        return first_line or None
    except Exception:
        return None


@router.get("/diagnostics")
async def get_diagnostics():
    """Return system preflight diagnostics: FFmpeg, yt-dlp, SQLite DB, and disk space."""
    settings = get_settings()
    ffmpeg_path = get_ffmpeg_location()
    ffmpeg_version = await asyncio.to_thread(_probe_ffmpeg_version, ffmpeg_path)

    try:
        import yt_dlp
        yt_dlp_version = getattr(yt_dlp.version, "__version__", "unknown")
    except Exception:
        yt_dlp_version = "not installed"

    db_file = get_db_file()
    db_size_mb = round(db_file.stat().st_size / (1024 * 1024), 2) if db_file.exists() else 0.0

    download_dir = os.path.abspath(settings.download_dir)
    probe_dir = download_dir if os.path.exists(download_dir) else os.path.dirname(download_dir) or "."
    disk_free_gb = None
    disk_total_gb = None
    try:
        usage = shutil.disk_usage(probe_dir)
        disk_free_gb = round(usage.free / (1024 ** 3), 2)
        disk_total_gb = round(usage.total / (1024 ** 3), 2)
    except OSError:
        pass

    return {
        "os": f"{platform.system()} {platform.release()}",
        "python_version": platform.python_version(),
        "packaged": is_frozen(),
        "yt_dlp_version": yt_dlp_version,
        "ffmpeg_available": bool(ffmpeg_path),
        "ffmpeg_path": ffmpeg_path,
        "ffmpeg_version": ffmpeg_version,
        "db_path": str(db_file),
        "db_size_mb": db_size_mb,
        "download_dir": download_dir,
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
    }


@router.get("/logs")
async def get_logs(limit: int = Query(250, ge=1, le=1000)):
    """Return recent application log lines ordered newest to oldest."""
    log_file = _get_log_file_path()
    if not os.path.exists(log_file):
        return {"lines": [], "total_lines": 0, "path": log_file}
    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            all_lines = [line.rstrip("\r\n") for line in f if line.strip()]
        recent = list(reversed(all_lines[-limit:]))
        return {"lines": recent, "total_lines": len(all_lines), "path": log_file}
    except Exception as e:
        logger.error(f"Failed to read logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/update-core")
async def update_core_packages():
    """Update core packages like yt-dlp."""
    if is_frozen():
        raise HTTPException(
            status_code=400,
            detail="In-place pip updates are disabled in standalone builds. Download the latest PokoDler release to update yt-dlp.",
        )
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "pip", "install", "-U", "yt-dlp",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()

        output = stdout.decode("utf-8", errors="replace")
        err_output = stderr.decode("utf-8", errors="replace")

        if process.returncode != 0:
            logger.error(f"Failed to update yt-dlp. Exit code: {process.returncode}, Stderr: {err_output}")
            raise HTTPException(status_code=500, detail=f"Update failed:\n{err_output}")

        logger.info(f"Successfully updated core packages: {output}")
        return {"status": "success", "message": "Core packages successfully updated.", "details": output}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating packages: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/open-logs")
async def open_logs():
    """Open the app.log file in the system's default text editor."""
    log_file = _get_log_file_path()
    if not os.path.exists(log_file):
        open(log_file, "a", encoding="utf-8").close()

    try:
        if sys.platform == "win32":
            os.startfile(log_file)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", log_file])
        else:
            subprocess.Popen(["xdg-open", log_file])
        return {"status": "success", "opened": log_file}
    except Exception as e:
        logger.error(f"Failed to open logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))
