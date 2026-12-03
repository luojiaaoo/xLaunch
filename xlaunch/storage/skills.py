"""校验技能上传并在 API 容器内保存原始文件。"""

import re
from io import BytesIO
from lzma import LZMAError
from pathlib import PurePosixPath
from stat import S_ISLNK
from uuid import UUID, uuid4
from zipfile import BadZipFile, ZipFile, is_zipfile
from zlib import error as ZlibError

import yaml
from anyio import CancelScope, Path
from asyncer import asyncify
from pydantic import BaseModel
from yaml.nodes import MappingNode, ScalarNode

from harness_worker.protocol import (
    FileText,
    WorkspacePath,
    validate_file_tree,
    validate_workspace_path,
)
from xlaunch.settings import load_paths_config

MAX_SKILL_BYTES = 32 * 1024 * 1024
MAX_SKILL_MARKDOWN_BYTES = 128 * 1024
MAX_SKILL_FILES = 128
SKILL_FILENAME = "SKILL.md"
FRONTMATTER = re.compile(
    r"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", re.MULTILINE | re.DOTALL
)
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TEXT_TAGS = {
    f"tag:yaml.org,2002:{tag}" for tag in ("str", "bool", "int", "float", "timestamp")
}

type SkillBundle = dict[str, bytes]


class InvalidSkillUpload(ValueError):
    """上传文件无法作为 Agent Skills 加载。"""


class LegacySkillFiles(BaseModel):
    """兼容此前已经生成 UUID 的 JSON 技能包。"""

    files: dict[WorkspacePath, FileText]


def skill_name(content: bytes, path: str) -> str:
    if len(content) > MAX_SKILL_MARKDOWN_BYTES:
        raise InvalidSkillUpload(f"{path} exceeds 128 KiB.")

    try:
        match = FRONTMATTER.match(content.decode("utf-8-sig"))
        frontmatter = yaml.compose(match[1], Loader=yaml.SafeLoader) if match else None
    except (
        UnicodeError,
        yaml.YAMLError,
        RecursionError,
        ValueError,
        OverflowError,
    ) as exc:
        raise InvalidSkillUpload(
            f"{path} contains invalid UTF-8 or YAML frontmatter."
        ) from exc
    if (
        not isinstance(frontmatter, MappingNode)
        or frontmatter.tag != "tag:yaml.org,2002:map"
    ):
        raise InvalidSkillUpload(
            f"{path} must begin with YAML frontmatter delimited by '---'."
        )

    fields: dict[str, str] = {}
    for key, value in frontmatter.value:
        if not isinstance(key, ScalarNode) or key.value not in {"name", "description"}:
            continue
        if key.value in fields:
            raise InvalidSkillUpload(f"{path} contains duplicate '{key.value}' fields.")
        if (
            not isinstance(value, ScalarNode)
            or value.tag not in TEXT_TAGS
            or not value.value.strip()
        ):
            raise InvalidSkillUpload(
                f"{path} requires a non-empty '{key.value}' field."
            )
        fields[key.value] = value.value

    name = fields.get("name", "")
    description = fields.get("description", "")
    if not name or not description:
        raise InvalidSkillUpload(f"{path} requires both 'name' and 'description'.")
    if len(name) > 64 or not SKILL_NAME.fullmatch(name):
        raise InvalidSkillUpload(f"{path} has an invalid skill name.")
    if len(description) > 1024 or any(
        "\ud800" <= char <= "\udfff" for char in description
    ):
        raise InvalidSkillUpload(f"{path} has an invalid skill description.")
    return name


def unpack_skills(content: bytes) -> SkillBundle:
    files: SkillBundle = {}
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if sum(not member.is_dir() for member in members) > MAX_SKILL_FILES:
                raise InvalidSkillUpload("A skill ZIP can contain at most 128 files.")
            if sum(member.file_size for member in members) > MAX_SKILL_BYTES:
                raise InvalidSkillUpload(
                    "Uncompressed skill ZIP contents exceed 32 MiB."
                )
            for member in members:
                # 文件只会写入沙箱。拒绝绝对路径、上级路径、反斜杠和符号链接。
                try:
                    path = validate_workspace_path(
                        member.orig_filename.removesuffix("/")
                    )
                except ValueError as exc:
                    raise InvalidSkillUpload(
                        "Skill ZIP contains an invalid path."
                    ) from exc
                if len(path) > 256 or S_ISLNK(member.external_attr >> 16):
                    raise InvalidSkillUpload(
                        "Skill ZIP contains an invalid path or symbolic link."
                    )
                if member.is_dir():
                    continue
                if path in files:
                    raise InvalidSkillUpload("Skill ZIP contains duplicate file paths.")
                files[path] = archive.read(member)
        validate_file_tree(files)
    except InvalidSkillUpload:
        raise
    except (
        BadZipFile,
        EOFError,
        LZMAError,
        OSError,
        RuntimeError,
        ValueError,
        ZlibError,
    ) as exc:
        raise InvalidSkillUpload(
            "Invalid, encrypted, or unsupported skill ZIP."
        ) from exc

    roots: dict[PurePosixPath, str] = {}
    for path, data in files.items():
        entry = PurePosixPath(path)
        if entry.name == SKILL_FILENAME:
            name = skill_name(data, path)
            if name in roots.values():
                raise InvalidSkillUpload(
                    f"Skill ZIP contains duplicate skill name '{name}'."
                )
            roots[entry.parent] = name
    if not roots:
        raise InvalidSkillUpload("Skill ZIP must contain at least one SKILL.md.")

    # MAF 按目录名识别技能。保留每个技能内部的相对资源路径。
    normalized: SkillBundle = {}
    for path, data in files.items():
        entry = PurePosixPath(path)
        for parent in entry.parents:
            if parent in roots:
                normalized[f"{roots[parent]}/{entry.relative_to(parent)}"] = data
                break
    return normalized


def read_skill_upload(filename: str, content: bytes) -> SkillBundle:
    if filename == SKILL_FILENAME:
        return {f"{skill_name(content, filename)}/{SKILL_FILENAME}": content}
    if filename.lower().endswith(".zip"):
        return unpack_skills(content)
    raise InvalidSkillUpload("Upload a .zip file or a file named SKILL.md.")


def read_stored_skills(content: bytes) -> SkillBundle:
    if is_zipfile(BytesIO(content)):
        return unpack_skills(content)
    if content.lstrip().startswith(b"{"):
        files = LegacySkillFiles.model_validate_json(content).files
        return {
            path: data.encode("utf-8")
            for path, data in validate_file_tree(files).items()
        }
    return read_skill_upload(SKILL_FILENAME, content)


async def save_skills(system_id: str, filename: str, content: bytes) -> UUID:
    await asyncify(read_skill_upload)(filename, content)
    paths = await load_paths_config()
    directory = Path(paths.skills) / system_id
    skill_id = uuid4()
    await directory.mkdir(parents=True, exist_ok=True)
    target = directory / str(skill_id)
    temporary = directory / f".{skill_id}.part"
    try:
        await temporary.write_bytes(content)
        await temporary.replace(target)
    finally:
        with CancelScope(shield=True):
            await temporary.unlink(missing_ok=True)
    return skill_id


async def find_skill(system_id: str, skill_id: UUID) -> Path | None:
    paths = await load_paths_config()
    path = (await Path(paths.skills).resolve()) / system_id / str(skill_id)
    if await path.resolve() != path or not await path.is_file():
        return None
    return path


async def load_skills(system_id: str, skill_id: UUID) -> SkillBundle | None:
    path = await find_skill(system_id, skill_id)
    if path is None:
        return None
    return await asyncify(read_stored_skills)(await path.read_bytes())
