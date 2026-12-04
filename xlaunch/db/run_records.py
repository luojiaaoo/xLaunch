"""持久化每次 Harness 调用及其可下载产物。"""

from json import dumps

from asyncer import asyncify
from pydantic import JsonValue
from sqlalchemy import Engine
from sqlmodel import Session

from xlaunch.db.models import RunRecord
from xlaunch.harness.run_request import HarnessRequest


def create_record(
    engine: Engine,
    system_id: str,
    run_id: str,
    request: HarnessRequest,
    input_files: list[str],
) -> int:
    record = RunRecord(
        system_id=system_id,
        run_id=run_id,
        user_id=request.user_id,
        input_json=request.model_dump_json(by_alias=True, exclude={"mcp"}),
        input_files=input_files,
        skill_id=str(request.skill_id) if request.skill_id is not None else None,
        mcp_json=(
            dumps(request.model_dump(mode="json")["mcp"], ensure_ascii=False)
            if request.mcp is not None
            else None
        ),
    )
    with Session(engine, expire_on_commit=False) as session:
        session.add(record)
        session.commit()
        assert record.id is not None
        return record.id


async def record_event(
    engine: Engine, record_id: int, event: str, data: dict[str, JsonValue]
) -> None:
    if event not in {
        "content",
        "output.structured",
        "output.ready",
        "run.completed",
        "run.failed",
        "run.error",
    }:
        return
    await asyncify(_record_event)(engine, record_id, event, data)


def _record_event(
    engine: Engine, record_id: int, event: str, data: dict[str, JsonValue]
) -> None:
    with Session(engine) as session:
        record = session.get(RunRecord, record_id)
        assert record is not None
        match event:
            case "content":
                record.content = str(data["content"])
            case "output.structured":
                record.structured_output = str(data["data"])
            case "output.ready":
                record.output_files = [*record.output_files, str(data["reference"])]
            case "run.completed":
                record.status = "completed"
            case "run.failed":
                record.status = "failed"
            case "run.error":
                record.status = "failed"
                record.error = str(data["code"])
                reason = data.get("reason")
                traceback = data.get("traceback")
                record.error_reason = reason if isinstance(reason, str) else None
                record.error_traceback = (
                    traceback if isinstance(traceback, str) else None
                )
        session.commit()


def cancel_record(engine: Engine, record_id: int) -> None:
    with Session(engine) as session:
        record = session.get(RunRecord, record_id)
        if record is not None and record.status == "running":
            record.status = "cancelled"
            session.commit()
