"""FastAPI 应用入口，创建应用并挂载一级路由。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from asyncer import asyncify
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from xlaunch.api.admin import router as admin_router
from xlaunch.api.harness import router as harness_router
from xlaunch.db.sqlite import open_database
from xlaunch.settings import load_database_config


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("xLaunch requires Docker. Run docker compose up --build.")
    config = await load_database_config()
    engine = await asyncify(open_database)(config.path)
    app.state.database = engine
    try:
        yield
    finally:
        await asyncify(engine.dispose)()


api_router = APIRouter(prefix="/api")
api_router.include_router(harness_router)
api_router.include_router(admin_router)

app = FastAPI(title="xLaunch Harness", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    allow_credentials=False,
)
app.include_router(api_router)

frontend = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if frontend.is_dir():
    app.frontend("/", directory=frontend, fallback=None)
