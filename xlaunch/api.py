"""集中注册 /api 一级路由。"""

from fastapi import APIRouter

from xlaunch.router import admin_router, harness_router

api_router = APIRouter(prefix="/api")
api_router.include_router(harness_router)
api_router.include_router(admin_router)
