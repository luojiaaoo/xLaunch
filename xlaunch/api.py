"""FastAPI 应用入口，集中注册 /api 一级路由。"""

from fastapi import APIRouter, FastAPI

from xlaunch.router import harness_router

api_router = APIRouter(prefix="/api")
api_router.include_router(harness_router)

app = FastAPI(title="xLaunch Harness")
app.include_router(api_router)
