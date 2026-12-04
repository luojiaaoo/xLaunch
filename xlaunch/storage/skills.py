"""校验技能上传并将技能文件保存到系统目录。"""

import re
from io import BytesIO
from lzma import LZMAError
from pathlib import Path, PurePosixPath
from stat import S_ISLNK
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zlib import error as ZlibError

import yaml
from asyncer import asyncify
from yaml.nodes import MappingNode, ScalarNode

from harness_worker.protocol import validate_file_tree, validate_workspace_path
from xlaunch.settings import load_paths_config
from xlaunch.storage.run_files import is_archive_filename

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


def read_skill_zip(content: bytes) -> tuple[SkillBundle, set[str]]:
    files: SkillBundle = {}
    directories: set[str] = set()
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
                # 拒绝绝对路径、上级路径、反斜杠和符号链接。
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
                    directories.add(path)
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
    return files, directories


def normalize_skills(files: SkillBundle) -> SkillBundle:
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


def _extract_zip(target: Path, content: bytes) -> None:
    files, directories = read_skill_zip(content)
    for path in files:
        name = PurePosixPath(path).name
        if name.lower() == SKILL_FILENAME.lower() and name != SKILL_FILENAME:
            raise InvalidSkillUpload(f"{path} must be named SKILL.md (case-sensitive).")
    normalize_skills(files)
    directories.update(
        parent.as_posix()
        for name in directories | files.keys()
        for parent in PurePosixPath(name).parents
        if parent.parts
    )
    paths = directories | files.keys()
    if (
        directories & files.keys()
        or len({name.casefold() for name in paths}) != len(paths)
        or any(
            not all(is_archive_filename(part) for part in name.split("/"))
            for name in paths
        )
    ):
        raise InvalidSkillUpload("Skill ZIP contains invalid or conflicting paths.")
    for name in directories:
        (target / name).mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (target / name).write_bytes(data)


def _save_skills(directory: Path, filename: str, content: bytes) -> UUID:
    if not is_archive_filename(filename):
        raise InvalidSkillUpload("Upload filename must be a valid plain filename.")
    is_zip = Path(filename).suffix.lower() == ".zip"
    if not is_zip and filename != SKILL_FILENAME:
        raise InvalidSkillUpload(
            "Upload a .zip file or a file named SKILL.md (case-sensitive)."
        )
    skill_id = uuid4()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as staging:
        pending = Path(staging) / str(skill_id)
        pending.mkdir()
        if is_zip:
            _extract_zip(pending, content)
        else:
            name = skill_name(content, filename)
            if not is_archive_filename(name):
                raise InvalidSkillUpload(
                    f"'{name}' is not a valid skill directory name."
                )
            skill_directory = pending / name
            skill_directory.mkdir()
            (skill_directory / SKILL_FILENAME).write_bytes(content)
        pending.rename(directory / str(skill_id))
    return skill_id


async def save_skills(system_id: str, filename: str, content: bytes) -> UUID:
    paths = await load_paths_config()
    return await asyncify(_save_skills)(paths.skills / system_id, filename, content)


def _find_skill(root: Path, system_id: str, skill_id: UUID) -> Path | None:
    path = root.resolve() / system_id / str(skill_id)
    return path if path.resolve() == path and path.is_dir() else None


async def find_skill(system_id: str, skill_id: UUID) -> Path | None:
    paths = await load_paths_config()
    return await asyncify(_find_skill)(paths.skills, system_id, skill_id)


def _stored_zip_entries(directory: Path) -> list[Path]:
    return [path for path in sorted(directory.rglob("*")) if path.resolve() == path]


def build_skill_zip(directory: Path) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(directory, directory.name)
        for path in _stored_zip_entries(directory):
            if path.is_dir() or path.is_file():
                archive.write(path, path.relative_to(directory.parent).as_posix())
    return output.getvalue()


def _load_skills(directory: Path) -> SkillBundle:
    return normalize_skills(
        {
            path.relative_to(directory).as_posix(): path.read_bytes()
            for path in _stored_zip_entries(directory)
            if path.is_file()
        }
    )


async def load_skills(system_id: str, skill_id: UUID) -> SkillBundle | None:
    directory = await find_skill(system_id, skill_id)
    if directory is None:
        return None
    return await asyncify(_load_skills)(directory)
