"""FastAPI 应用入口，创建应用并挂载一级路由。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from asyncer import asyncify
from fastapi import FastAPI

from xlaunch.api import api_router
from xlaunch.service.database import open_database
from xlaunch.setting import load_database_config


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


app = FastAPI(title="xLaunch Harness", lifespan=lifespan)
app.include_router(api_router)

frontend = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if frontend.is_dir():
    app.frontend("/", directory=frontend, fallback=None)
