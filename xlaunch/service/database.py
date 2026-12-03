"""SQLite 初始化和请求会话。"""

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import URL, Engine, event, update
from sqlmodel import Session, SQLModel, create_engine

from xlaunch.schema.database import RunRecord


def open_database(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        URL.create("sqlite", database=str(path.resolve())),
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection: sqlite3.Connection, _: object) -> None:
        connection.execute("PRAGMA foreign_keys = ON")

    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode = WAL")
        SQLModel.metadata.create_all(connection)
        connection.execute(
            update(RunRecord)
            .where(RunRecord.status == "running")
            .values(status="cancelled", error="service_restarted")
        )
    return engine


def get_engine(request: Request) -> Engine:
    return request.app.state.database


DatabaseDep = Annotated[Engine, Depends(get_engine)]


def get_session(engine: DatabaseDep) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session, scope="function")]
