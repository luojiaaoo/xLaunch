"""FastAPI 应用入口，创建应用并挂载一级路由。"""

from fastapi import FastAPI

from xlaunch.api import api_router

app = FastAPI(title="xLaunch Harness")
app.include_router(api_router)
