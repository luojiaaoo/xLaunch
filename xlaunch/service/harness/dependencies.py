"""在启动 Worker 前初始化请求指定的沙箱依赖。"""

from collections.abc import Awaitable, Callable
from datetime import timedelta

from anyio import fail_after
from opensandbox import Sandbox
from opensandbox.models.execd import ExecutionHandlers, RunCommandOpts
from pydantic import JsonValue

from xlaunch.schema.api import HarnessInit
from xlaunch.schema.harness import RUNTIME_DIR

INIT_TIMEOUT = timedelta(minutes=3)
PYTHON_ENV = f"{RUNTIME_DIR}/.venv"


async def install_dependencies(
    sandbox: Sandbox,
    init: HarnessInit,
    *,
    emit: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
) -> None:
    # apt 先安装系统库，业务依赖放在独立目录，避免改变 Worker 的 Python 环境。
    commands = {
        "apt": [
            ["/usr/bin/apt-get", "-o", "APT::Update::Error-Mode=any", "update"],
            [
                "/usr/bin/apt-get",
                "install",
                "-y",
                "--no-install-recommends",
                "--no-remove",
                "--",
                *init.apt,
            ],
        ],
        "python": [
            [
                "/usr/local/bin/uv",
                "venv",
                "--python",
                "/usr/local/bin/python3.12",
                PYTHON_ENV,
            ],
            [
                "/usr/local/bin/uv",
                "pip",
                "install",
                "--python",
                f"{PYTHON_ENV}/bin/python",
                "--only-binary",
                ":all:",
                "--",
                *init.python,
            ],
        ],
        "npm": [
            [
                "/usr/local/bin/npm",
                "install",
                "--prefix",
                RUNTIME_DIR,
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                "--no-save",
                "--",
                *init.npm,
            ],
        ],
    }
    with fail_after(INIT_TIMEOUT.total_seconds()):
        for manager, packages in (
            ("apt", init.apt),
            ("python", init.python),
            ("npm", init.npm),
        ):
            if not packages:
                continue
            await emit("dependencies.started", {"manager": manager})
            for command in commands[manager]:
                execution = await sandbox.commands.run(
                    command,
                    opts=RunCommandOpts(
                        working_directory=RUNTIME_DIR,
                        timeout=INIT_TIMEOUT,
                        envs={"DEBIAN_FRONTEND": "noninteractive"}
                        if manager == "apt"
                        else {},
                    ),
                    handlers=ExecutionHandlers(skip_accumulation=True),
                )
                if execution.exit_code != 0:
                    raise RuntimeError(
                        f"{manager} initialization failed (exit_code={execution.exit_code})"
                    )
            await emit("dependencies.completed", {"manager": manager})
