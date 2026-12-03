"""在 API 容器内保存和读取待注入的技能文件。"""

from uuid import UUID, uuid4

from anyio import CancelScope, Path

from xlaunch.schema.api import SkillFiles

SKILLS = Path("data/skills")


async def save_skills(skills: SkillFiles) -> UUID:
    skill_id = uuid4()
    await SKILLS.mkdir(parents=True, exist_ok=True)
    target = SKILLS / str(skill_id)
    temporary = SKILLS / f".{skill_id}.part"
    try:
        await temporary.write_text(skills.model_dump_json(), encoding="utf-8")
        await temporary.replace(target)
    finally:
        with CancelScope(shield=True):
            await temporary.unlink(missing_ok=True)
    return skill_id


async def load_skills(skill_id: UUID) -> SkillFiles | None:
    try:
        content = await (SKILLS / str(skill_id)).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return SkillFiles.model_validate_json(content)
