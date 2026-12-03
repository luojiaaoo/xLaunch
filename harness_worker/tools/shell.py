"""配置沙箱内的 MAF 异步 Shell 工具。"""

import os
from pathlib import Path

from agent_framework import FunctionTool
from agent_framework_tools.shell import LocalShellTool

from harness_worker.protocol import PYTHON_ENV


def shell_tool(workspace: Path) -> FunctionTool:
    return LocalShellTool(
        mode="stateless",
        shell=[
            "/usr/bin/setpriv",
            "--reuid=xlaunch-shell",
            "--regid=xlaunch-shell",
            "--clear-groups",
            "--no-new-privs",
            "/bin/bash",
            "-c",
        ],
        workdir=workspace,
        clean_env=True,
        env={
            **{
                name: os.environ[name]
                for name in ("LANG", "LC_ALL", "UV_DEFAULT_INDEX", "UV_PYTHON")
                if name in os.environ
            },
            "HOME": "/home/xlaunch-shell",
            "PATH": f"{PYTHON_ENV}/bin:{os.environ.get('PATH', os.defpath)}",
        },
        timeout=30,
        max_stdout_bytes=32 * 1024,
        max_stderr_bytes=32 * 1024,
        # 命令已经位于每次请求独立的 OpenSandbox 中，且使用低权限账号运行。
        approval_mode="never_require",
        acknowledge_unsafe=True,
    ).as_function(
        description="Run a non-interactive Bash command in the workspace with a 30-second timeout."
    )
