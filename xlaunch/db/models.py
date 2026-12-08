"""Harness 系统和调用记录。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import JsonValue
from sqlalchemy import Index, String, Text
from sqlmodel import JSON, Field, SQLModel

RunStatus = Literal["running", "completed", "failed", "cancelled"]


class System(SQLModel, table=True):
    system_id: str = Field(primary_key=True)
    name: str
    jwt_secret: str


class RunRecord(SQLModel, table=True):
    __tablename__ = "run_record"
    __table_args__ = (Index("ix_run_record_system_run", "system_id", "run_id"),)

    id: int | None = Field(default=None, primary_key=True)
    system_id: str = Field(foreign_key="system.system_id")
    run_id: str
    user_id: str | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), index=True)
    status: RunStatus = Field(default="running", index=True, sa_type=String)
    error: str | None = None
    error_reason: str | None = Field(default=None, sa_type=Text)
    error_traceback: str | None = Field(default=None, sa_type=Text)
    input_json: str
    skill_id: str | None = None
    mcp_json: str | None = None
    input_files: list[str] = Field(default_factory=list, sa_type=JSON)
    output_files: list[str] = Field(default_factory=list, sa_type=JSON)
    structured_output: str | None = None
    content: str | None = None


class RunEvent(SQLModel, table=True):
    __tablename__ = "run_event"

    id: int | None = Field(default=None, primary_key=True)
    record_id: int = Field(foreign_key="run_record.id", index=True)
    event: str
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    data: dict[str, JsonValue] = Field(sa_type=JSON)
