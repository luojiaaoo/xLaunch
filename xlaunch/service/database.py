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

    return engine


def initialize_database(engine: Engine) -> None:
    """在启动 API worker 前建表并恢复上一次服务遗留的记录。"""
    # 旧版 SQLite 在多个连接并发写入和 checkpoint 时存在 WAL-reset 缺陷。
    journal_mode = "WAL" if sqlite3.sqlite_version_info >= (3, 51, 3) else "DELETE"
    with engine.begin() as connection:
        result = connection.exec_driver_sql(f"PRAGMA journal_mode = {journal_mode}")
        actual_mode = result.scalar_one()
        if actual_mode.upper() != journal_mode:
            raise RuntimeError(f"SQLite could not switch to {journal_mode} journal mode.")
        SQLModel.metadata.create_all(connection)
        connection.execute(
            update(RunRecord)
            .where(RunRecord.status == "running")
            .values(status="cancelled", error="service_restarted")
        )


def get_engine(request: Request) -> Engine:
    return request.app.state.database


DatabaseDep = Annotated[Engine, Depends(get_engine)]


def get_session(engine: DatabaseDep) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session, scope="function")]
