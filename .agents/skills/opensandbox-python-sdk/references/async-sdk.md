# 异步 SDK 用法

以下导入、签名和示例面向 `opensandbox==1.3.0`。沙箱操作需要可访问的 OpenSandbox 服务。

## 连接与超时

用 `opensandbox.config.ConnectionConfig` 传入 `domain`、`protocol` 和 `api_key`。SDK 可从 `OPEN_SANDBOX_DOMAIN` 和 `OPEN_SANDBOX_API_KEY` 读取未显式传入的值。根据实际服务选择 HTTP 或 HTTPS。从应用配置读取访问凭据，并在同一服务进程内复用连接配置。

| 参数 | 控制范围 |
| --- | --- |
| `ConnectionConfig.request_timeout` | SDK 的 HTTP 请求超时 |
| `Sandbox.create(timeout=...)` | 远端沙箱 TTL，省略时为 10 分钟，显式传入 `None` 时无自动过期 |
| `Sandbox.create(ready_timeout=...)` | 创建时等待沙箱就绪的预算 |
| `Sandbox.connect(connect_timeout=...)` | 连接时等待沙箱就绪的预算 |
| `RunCommandOpts(timeout=...)` | 命令执行超时 |

这些参数使用 `datetime.timedelta`。

## 创建、写文件、执行与清理

示例在 Linux 沙箱内写入固定的 Python 脚本，再以参数列表执行。

```python
from datetime import timedelta

from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.models.execd import RunCommandOpts
from opensandbox.models.filesystem import WriteEntry


async def run_sandbox_check(config: ConnectionConfig) -> str:
    sandbox = await Sandbox.create(
        "python:3.12-slim",
        connection_config=config,
        timeout=timedelta(minutes=5),
        ready_timeout=timedelta(seconds=60),
    )
    try:
        script_path = "/tmp/xlaunch_check.py"
        await sandbox.files.write_files([
            WriteEntry(path=script_path, data="print('sandbox ready')\n", mode=644),
        ])
        execution = await sandbox.commands.run(
            ["python", script_path],
            opts=RunCommandOpts(timeout=timedelta(seconds=10)),
        )
        if execution.exit_code != 0:
            raise RuntimeError(f"Sandbox command exited with {execution.exit_code}")
        return "".join(message.text for message in execution.logs.stdout)
    finally:
        await sandbox.destroy()
```

- `sandbox.commands.run(...)` 接受字符串或参数列表。需要传递外部输入时，将输入作为独立参数传入。用 `ExecutionHandlers` 的异步 `on_stdout` 和 `on_stderr` 回调接收流式输出。
- 用 `await sandbox.files.read_file(path)` 读取文本。文件路径属于远端沙箱。批量写入使用 `WriteEntry`，权限字段采用 `644` 这样的形式。
- 从 `opensandbox.exceptions` 导入 `SandboxException` 处理 SDK 错误。前台命令返回后用 `execution.exit_code` 判断成功或失败。记录清理故障时，同时保留导致退出的原始异常信息。

## 跨请求连接与清理

以下函数接收已通过应用归属校验的沙箱 ID。

```python
from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.manager import SandboxManager


async def read_sandbox_report(config: ConnectionConfig, sandbox_id: str) -> str:
    async with await Sandbox.connect(sandbox_id, connection_config=config) as sandbox:
        return await sandbox.files.read_file("/tmp/report.txt")


async def terminate_sandbox(config: ConnectionConfig, sandbox_id: str) -> None:
    async with await SandboxManager.create(connection_config=config) as manager:
        await manager.kill_sandbox(sandbox_id)
```

可通过 `await manager.get_sandbox_info(sandbox_id)` 查询最新状态。对暂时无法连接到执行端的沙箱，管理器仍能通过控制面发起终止请求。

来源见 [官方 Python SDK 文档](https://open-sandbox.ai/sdks/python)和 [PyPI 1.3.0 版本文档](https://pypi.org/project/opensandbox/1.3.0/)。
