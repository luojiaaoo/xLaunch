"""FastAPI 应用入口，创建应用并挂载一级路由。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from xlaunch.api import api_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if not Path("/.dockerenv").is_file():
        raise RuntimeError("xLaunch requires Docker. Run docker compose up --build.")
    yield


app = FastAPI(title="xLaunch Harness", lifespan=lifespan)
app.include_router(api_router)
