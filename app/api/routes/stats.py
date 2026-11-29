from fastapi import APIRouter

from app.core.config import get_settings
from app.models import StatsBreakdownResponse, StatsBreakdownItem, StatsResponse
from app.services import db_manager

router = APIRouter(prefix="/api/v1", tags=["stats"])


@router.get("/stats", response_model=StatsResponse)
async def get_stats():
    settings = get_settings()
    storage = db_manager.get_storage_stats(settings.download_dir)
    disk_size_mb = round(sum(float(item.get("size_mb") or 0) for item in storage), 2)
    disk_items = sum(int(item.get("file_count") or 0) for item in storage)
    db_size_mb = db_manager.get_total_size()
    db_items = db_manager.get_total_songs()
    return StatsResponse(
        total_size_mb=disk_size_mb if storage else db_size_mb,
        total_items=disk_items if disk_items > 0 else db_items,
    )


@router.get("/stats/breakdown", response_model=StatsBreakdownResponse)
async def get_stats_breakdown():
    settings = get_settings()
    breakdown = db_manager.get_stats_breakdown()
    storage = db_manager.get_storage_stats(settings.download_dir)
    return StatsBreakdownResponse(
        breakdown=[StatsBreakdownItem(**item) for item in breakdown],
        storage=storage,
    )


@router.get("/healthz")
async def healthcheck():
    return {"status": "ok"}
