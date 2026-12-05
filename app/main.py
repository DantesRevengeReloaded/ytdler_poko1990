from contextlib import asynccontextmanager
import logging
import os

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import downloads, files, jobs, settings as settings_route, spotify, stats, system
from app.core.config import get_settings
from app.core.paths import get_images_dir, get_log_file_path, get_static_dir
from app.db.session import init_pool
from app.services.db_manager import init_db
from app.services.downloads import cleanup_old_files
from app.services.job_runner import job_runner

settings = get_settings()

# Set up logging (writes to OS-standard log directory)
_log_file = get_log_file_path()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(str(_log_file), encoding="utf-8"),
        logging.StreamHandler()
    ]
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_pool()
    init_db()
    job_runner.mark_interrupted_jobs()
    cleanup_old_files()
    try:
        yield
    finally:
        job_runner.shutdown()


app = FastAPI(title=settings.app_name, lifespan=lifespan)


app.include_router(downloads.router)
app.include_router(files.router)
app.include_router(jobs.router)
app.include_router(settings_route.router)
app.include_router(spotify.router)
app.include_router(stats.router)
app.include_router(system.router)

static_dir = str(get_static_dir())
images_dir = str(get_images_dir())
app.mount("/static", StaticFiles(directory=static_dir), name="static")
if os.path.isdir(images_dir):
    app.mount("/images", StaticFiles(directory=images_dir), name="images")


@app.get("/")
def index():
    return FileResponse(os.path.join(static_dir, "index.html"))
