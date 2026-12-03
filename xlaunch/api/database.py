"""从 FastAPI 应用状态获取数据库连接和请求会话。"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlmodel import Session


def get_engine(request: Request) -> Engine:
    return request.app.state.database


DatabaseDep = Annotated[Engine, Depends(get_engine)]


def get_session(engine: DatabaseDep) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session, scope="function")]
