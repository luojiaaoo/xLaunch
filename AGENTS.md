# xLaunch 项目技能

项目技能保存在 `.agents/skills/`。以下命令均在仓库根目录运行。

## OpenSandbox

当前从官方 `opensandbox-cli` **1.3.0** 安装了全部内置技能。来源见 [OpenSandbox CLI 文档](https://open-sandbox.ai/cli/#agent-skills)和 [PyPI 版本历史](https://pypi.org/project/opensandbox-cli/#history)。

| 技能 | 用途 |
| --- | --- |
| [`sandbox-lifecycle`](.agents/skills/sandbox-lifecycle/SKILL.md) | 创建、续期、暂停和清理沙箱 |
| [`command-execution`](.agents/skills/command-execution/SKILL.md) | 在沙箱内执行命令和查看执行状态 |
| [`file-operations`](.agents/skills/file-operations/SKILL.md) | 读写和传输沙箱文件 |
| [`network-egress`](.agents/skills/network-egress/SKILL.md) | 查看和配置沙箱出口策略 |
| [`sandbox-troubleshooting`](.agents/skills/sandbox-troubleshooting/SKILL.md) | 通过状态、日志和事件排查沙箱故障 |
| [`credential-vault`](.agents/skills/credential-vault/SKILL.md) | 管理沙箱的凭据注入和绑定 |

更新时，在 PyPI 版本历史中选定要升级的 CLI 版本，替换下面的 `1.3.0`，然后重新运行命令。安装器会更新已有技能并安装该版本新增的内置技能。`--target opencode --scope project` 将文件写入本仓库的 `.agents/skills/`。安装后，将本文记录的 CLI 版本一并更新。

```powershell
uvx --python 3.12 --from 'opensandbox-cli==1.3.0' osb skills install --all-builtins --target opencode --scope project
```

### Python SDK

应用代码接入使用项目技能 [`opensandbox-python-sdk`](.agents/skills/opensandbox-python-sdk/SKILL.md)。该技能依据官方文档整理，并对照 `xlaunch/uv.lock` 中的 `opensandbox==1.3.0` 核对用法。升级 SDK 后，对照新版本的签名和生命周期行为更新技能及其示例。 [官方 Python SDK 文档](https://open-sandbox.ai/sdks/python)

## Microsoft Agent Framework

本地的 [`agent-framework-builder-python`](.agents/skills/agent-framework-builder-python/SKILL.md) 来自 [Microsoft Agent Framework 官方仓库的 `main` 分支](https://github.com/microsoft/agent-framework/tree/main/skills/agent-framework-builder-python)。

运行以下命令从上游重新安装该技能及其 `references/`。命令需要 Node.js 和 `npx`。参见 [Microsoft 官方安装说明](https://github.com/microsoft/agent-framework/blob/main/skills/README.md#install)。

```powershell
npx skills add microsoft/agent-framework --skill agent-framework-builder-python --agent codex -y
```

更新后，用 `git status --short -- .agents/skills` 和 `git diff -- .agents/skills` 检查新增、修改和删除的文件。重新打开编码助手会话以加载更新后的技能。

## Python 库用法

| 技能 | 本地来源 | 用途 |
| --- | --- | --- |
| [`asyncer`](.agents/skills/asyncer/SKILL.md) | [asyncer.md](asyncer.md) | 并发任务组及同步、异步调用桥接 |
| [`sqlmodel`](.agents/skills/sqlmodel/SKILL.md) | [sqlmodel.md](sqlmodel.md) | 数据模型、会话、查询、更新与关系映射 |
| [`yarl`](.agents/skills/yarl/SKILL.md) | [yarl.md](yarl.md) | URL 解析、构造、编码及查询参数 |

每个技能的 `references/` 保存对应的原文。更新根目录笔记时，同步更新技能内的参考副本和相关指导。
