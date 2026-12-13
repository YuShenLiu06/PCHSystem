"""全服世界地图 API 包（挂载前缀 ``/v1/map``）。"""
from fastapi import APIRouter

from app.api.worldmap.admin import router as admin_router
from app.api.worldmap.sync import router as sync_router
from app.api.worldmap.waypoints import router as waypoints_router
from app.api.worldmap.worlds import router as worlds_router

router = APIRouter(prefix="/v1/map", tags=["worldmap"])
router.include_router(worlds_router)
router.include_router(sync_router)
router.include_router(waypoints_router)
router.include_router(admin_router)
