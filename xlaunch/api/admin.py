"""管理台登录、系统注册和运行记录查询。"""

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, SecretStr, field_validator
from sqlalchemy import ColumnElement, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from xlaunch.api.auth import (
    ADMIN_COOKIE,
    ADMIN_COOKIE_PATH,
    ALGORITHM,
    AdminConfigDep,
    authenticate_admin,
    login_admin,
)
from xlaunch.api.database import SessionDep
from xlaunch.api.downloads import (
    input_download,
    output_download,
    skill_download,
)
from xlaunch.db.models import RunEvent, RunRecord, RunStatus, System
from xlaunch.identifiers import SystemId, UserId

router = APIRouter(prefix="/admin", tags=["admin"])


def prevent_cache(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


protected = APIRouter(
    dependencies=[Depends(authenticate_admin), Depends(prevent_cache)]
)


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=1024)


class SystemInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    system_id: SystemId
    name: str


class SystemCreate(SystemInfo):
    name: str = Field(min_length=1, max_length=128)
    jwt_secret: SecretStr = Field(min_length=32, max_length=1024)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class SystemSecret(BaseModel):
    jwt_secret: str


class SystemTestToken(BaseModel):
    token: str


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    system_id: str
    run_id: str
    user_id: str | None
    created_at: datetime
    status: RunStatus
    error: str | None
    duration_seconds: float | None

    @field_validator("created_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )


class RunDetail(RunSummary):
    error_reason: str | None
    error_traceback: str | None
    input_json: str
    skill_id: UUID | None
    mcp_json: str | None
    input_files: list[str]
    output_files: list[str]
    structured_output: str | None
    content: str | None


class RunPage(BaseModel):
    items: list[RunSummary]
    total: int


class RunEventInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event: str
    created_at: datetime
    data: dict[str, JsonValue]


RecordId = Annotated[int, Path(gt=0)]


def get_record(record_id: RecordId, session: SessionDep) -> RunRecord:
    record = session.get(RunRecord, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Run record not found")
    return record


RecordDep = Annotated[RunRecord, Depends(get_record)]


def get_system(system_id: SystemId, session: SessionDep) -> System:
    system = session.get(System, system_id)
    if system is None:
        raise HTTPException(status_code=404, detail="System not found")
    return system


RegisteredSystemDep = Annotated[System, Depends(get_system)]


@router.post("/login", status_code=204, dependencies=[Depends(prevent_cache)])
def login(
    credentials: Credentials,
    config: AdminConfigDep,
    request: Request,
    response: Response,
) -> None:
    login_admin(
        request,
        response,
        config,
        credentials.username,
        credentials.password.get_secret_value(),
    )


@protected.get("/session", status_code=204)
def check_session() -> None:
    pass


@protected.post("/logout", status_code=204)
def logout(response: Response) -> None:
    response.delete_cookie(ADMIN_COOKIE, path=ADMIN_COOKIE_PATH)


@protected.get("/systems")
def list_systems(session: SessionDep) -> list[SystemInfo]:
    systems = session.exec(select(System).order_by(System.name, System.system_id)).all()
    return [SystemInfo.model_validate(system) for system in systems]


@protected.post("/systems", status_code=201)
def create_system(data: SystemCreate, session: SessionDep) -> SystemInfo:
    session.add(
        System(
            system_id=data.system_id,
            name=data.name,
            jwt_secret=data.jwt_secret.get_secret_value(),
        )
    )
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=409, detail="System ID already exists."
        ) from exc
    return SystemInfo(system_id=data.system_id, name=data.name)


@protected.get("/systems/{system_id}/secret")
def system_secret(system: RegisteredSystemDep) -> SystemSecret:
    return SystemSecret(jwt_secret=system.jwt_secret)


@protected.post("/systems/{system_id}/test-token")
def system_test_token(system: RegisteredSystemDep) -> SystemTestToken:
    token = jwt.encode(
        {"iss": system.system_id, "exp": datetime.now(UTC) + timedelta(hours=1)},
        system.jwt_secret,
        algorithm=ALGORITHM,
    )
    return SystemTestToken(token=token)


def run_duration_seconds() -> ColumnElement[float | None]:
    last_event_at = (
        select(RunEvent.created_at)
        .where(
            RunEvent.record_id == RunRecord.id,
            RunRecord.status != "running",
        )
        .order_by(col(RunEvent.id).desc())
        .limit(1)
        .scalar_subquery()
    )
    duration = (
        func.julianday(last_event_at) - func.julianday(RunRecord.created_at)
    ) * 86_400
    return func.max(0, func.round(duration, 3)).label("duration_seconds")


@protected.get("/runs")
def list_runs(
    session: SessionDep,
    system_id: SystemId | None = None,
    user_id: UserId | None = None,
    status: RunStatus | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RunPage:
    filters = []
    if system_id is not None:
        filters.append(RunRecord.system_id == system_id)
    if user_id is not None:
        filters.append(RunRecord.user_id == user_id)
    if status is not None:
        filters.append(RunRecord.status == status)
    total = session.exec(
        select(func.count()).select_from(RunRecord).where(*filters)
    ).one()
    records = session.exec(
        select(
            RunRecord.id,
            RunRecord.system_id,
            RunRecord.run_id,
            RunRecord.user_id,
            RunRecord.created_at,
            RunRecord.status,
            RunRecord.error,
            run_duration_seconds(),
        )
        .where(*filters)
        .order_by(RunRecord.created_at.desc(), RunRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return RunPage(
        items=[RunSummary.model_validate(record) for record in records], total=total
    )


@protected.get("/runs/{record_id}")
def run_detail(record_id: RecordId, session: SessionDep) -> RunDetail:
    result = session.exec(
        select(RunRecord, run_duration_seconds()).where(RunRecord.id == record_id)
    ).one_or_none()
    if result is None:
        raise HTTPException(status_code=404, detail="Run record not found")
    record, duration_seconds = result
    return RunDetail.model_validate(
        {**record.model_dump(), "duration_seconds": duration_seconds}
    )


@protected.get("/runs/{record_id}/events")
def run_events(record: RecordDep, session: SessionDep) -> list[RunEventInfo]:
    events = session.exec(
        select(RunEvent).where(RunEvent.record_id == record.id).order_by(RunEvent.id)
    )
    return [RunEventInfo.model_validate(event) for event in events]


@protected.get("/runs/{record_id}/input/{filename:path}", response_class=FileResponse)
async def download_run_input(record: RecordDep, filename: str) -> FileResponse:
    if filename not in record.input_files:
        raise HTTPException(status_code=404, detail="Input file not found")
    return await input_download(record.system_id, record.run_id, filename)


@protected.get("/runs/{record_id}/output/{filename:path}", response_class=FileResponse)
async def download_run_output(record: RecordDep, filename: str) -> FileResponse:
    if filename not in record.output_files:
        raise HTTPException(status_code=404, detail="Output file not found")
    return await output_download(record.system_id, record.run_id, filename)


@protected.get("/runs/{record_id}/skill", response_class=FileResponse)
async def download_run_skill(record: RecordDep) -> Response:
    if record.skill_id is None:
        raise HTTPException(status_code=404, detail="Skill files not found")
    return await skill_download(record.system_id, UUID(record.skill_id))


router.include_router(protected)
