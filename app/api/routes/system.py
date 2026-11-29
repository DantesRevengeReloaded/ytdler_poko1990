import asyncio
import os
import sys
import logging
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/api/v1/system", tags=["system"])
logger = logging.getLogger(__name__)


def _get_log_file_path() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "logs", "app.log"))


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
    try:
        # Run pip install -U yt-dlp
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "pip", "install", "-U", "yt-dlp",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        
        output = stdout.decode('utf-8')
        err_output = stderr.decode('utf-8')
        
        if process.returncode != 0:
            logger.error(f"Failed to update yt-dlp. Exit code: {process.returncode}, Stderr: {err_output}")
            raise HTTPException(status_code=500, detail=f"Update failed:\n{err_output}")
            
        logger.info(f"Successfully updated core packages: {output}")
        return {"status": "success", "message": "Core packages successfully updated.", "details": output}
        
    except Exception as e:
        logger.error(f"Error updating packages: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/open-logs")
async def open_logs():
    """Open the app.log file in the system's default text editor."""
    import os
    import sys
    import subprocess
    
    log_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "logs", "app.log"))
    
    try:
        if sys.platform == "win32":
            os.startfile(log_file)
        elif sys.platform == "darwin":
            subprocess.run(["open", log_file])
        else:
            subprocess.run(["xdg-open", log_file])
        return {"status": "success", "opened": log_file}
    except Exception as e:
        logger.error(f"Failed to open logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))
