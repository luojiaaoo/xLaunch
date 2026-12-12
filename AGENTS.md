# xLaunch 开发指南

## 服务架构

xLaunch 通过 `POST /api/harness` 为多个业务系统提供 Harness 服务。FastAPI 为每次调用创建一个 OpenSandbox Docker 容器，Microsoft Agent Framework 在容器内处理提示和工作区文件。FastAPI 通过 SSE 发送运行状态、完整的思考和输出，以及工具调用和返回值。沙箱创建时会设置固定有效期，覆盖任务准备、执行、收尾和清理。任务结束或客户端断开后，服务会尝试销毁沙箱，沙箱也会自动过期。

API 服务代码位于 `xlaunch/`。沙箱运行时代码位于仓库根目录的 `harness_worker/`，通过 `python -m harness_worker.worker` 启动。两边共用 `harness_worker/protocol.py` 中的请求模型、标准输出事件和沙箱路径，并各自维护 `pyproject.toml` 和 `uv.lock`。在仓库根目录用 `uv lock --project xlaunch` 或 `uv lock --project harness_worker` 更新对应的锁文件。

Agent 可以使用 MAF 的 `run_shell` 在沙箱工作区异步执行 Bash 命令，并用 `file_access_*` 列目录、读写文件和搜索内容。`run_shell` 单次超时为 30 秒，返回退出码、stdout 和 stderr。

API 应用和进程入口分别是 `xlaunch/app.py` 和 `xlaunch/__main__.py`，TOML 配置由 `xlaunch/settings.py` 加载。服务代码按职责组织：

- `xlaunch/api/` 提供 Harness 和管理台路由、认证、请求数据库会话与下载响应。
- `xlaunch/harness/` 定义运行参数、编排沙箱生命周期、安装依赖并与 Worker 通信。
- `xlaunch/db/` 定义 SQLite 表、启动初始化和运行记录写入。
- `xlaunch/storage/` 保存和查找输入文件、输出文件和技能包。

## Docker 运行机制

Compose 的 `worker-init` 构建 `xlaunch-worker:local` 并运行一次后退出。API 等待它成功退出，OpenSandbox 在收到运行请求时用该镜像创建沙箱。

`[sandbox]` 配置 Worker 镜像、OpenSandbox 地址和协议。xLaunch 默认连接 `opensandbox:8090`，通过 OpenSandbox 转发 Worker 请求。已有 Harness 配置需将 `api_key_env` 换成 `[model]` 下的 `api_key`，并将 `[sandbox].domain` 改为 `opensandbox:8090`。 已有配置中的 `[sandbox].use_server_proxy` 请删除。

Compose 将 `xlaunch/xlaunch.toml` 以只读方式挂载到 API 容器中。各 API worker 缓存配置 30 秒。修改文件内容后，缓存过期后的首个请求会重新读取配置。

`[model]` 的 `max_context_window_tokens` 和 `max_output_tokens` 按推理网关实际限制填写。Worker 扣除生成预算后，为本地估算与网关实际用量的差异预留输入预算的 10%（至少 256 token）。MAF 在模型调用前用 `CharacterEstimatorTokenizer` 在 Worker 内按约 4 个字符折算 1 个 token。超出预算时按需压缩旧工具结果、生成摘要并按消息组裁剪历史。上传附件由 Agent 在沙箱里读取。

摘要复用 `[model].id` 指定的模型。摘要输入上限取 8,000 token 与压缩预算中的较小值，使用同一估算器计数。

## 系统认证和调用历史

启动后访问管理台并登录，在「系统管理」中添加系统，填写系统名称、系统 ID 和至少 32 个字符的独立随机 JWT 密钥。系统列表默认以星号遮住密钥，可点击查看或复制。

上传、运行和下载均需要在 `Authorization: Bearer <JWT>` 中携带所属系统签发的 HS256 JWT。JWT 必须包含 `iss`（系统 ID）和 `exp`（UTC Unix 秒时间戳），例如由业务系统用 PyJWT 执行 `jwt.encode({"iss": "billing", "exp": datetime.now(UTC) + timedelta(minutes=15)}, jwt_secret, algorithm="HS256")`。下面的 Bash 示例使用已签发的令牌。

```bash
auth="Authorization: Bearer ${HARNESS_JWT:?请先设置系统 JWT}"
curl -sS -N http://127.0.0.1:8224/api/harness \
  -H "$auth" -H 'Content-Type: application/json' \
  --data-binary '{"user_id":"u-42","prompt":"用一句话概括项目状态","schema_properties":{"summary":{"type":"string"}}}'
```

请求体中的 `user_id` 用于调用跟踪和历史筛选，接受最多 128 个字符的字符串，可省略。管理台支持同时按系统、用户 ID 和运行状态筛选。每次进入运行的调用有独立历史记录，复用同一个上传 `run_id` 时也会生成新记录。详情包含请求参数、技能包、MCP JSON、输入文件、输出文件、结构化结果和最后的 `content` 块。管理台下载使用登录后发放的 JWT Cookie。

在「测试案例」选择已注册的系统后，点击「运行测试」会自动获取临时系统 JWT。默认示例调用 XSCT 的 Streamable HTTP MCP 查询榜单，生成榜单明细 `leaderboard.md` 和榜单摘要 `leaderboard-summary.md`。右侧「测试结果」收到实际产物后，会在「输出文件」中提供逐个下载的链接，并在「结构化输出」中显示来源和排名的 JSON。点击「实时事件流」可查看运行事件及其数据。可关闭默认示例文件、上传自己的附件或技能，并编辑提示词与输出文件路径。MCP 配置、JSON Schema 和输出文件路径均可留空。默认调用以 `leaderboard-demo` 作为用户 ID 写入历史。

SQLite 默认保存在 `./data/db/harness.sqlite3`，Compose 挂载该目录。系统密钥、调用输入和 MCP 认证头会随历史持久化。API 容器运行 4 个 Uvicorn worker。容器启动时会在启动 worker 之前把上次服务遗留的运行中记录标记为已取消。管理台会话在任一 worker 上都可验证，修改管理员密码或签名密钥后需要重新登录。

SQLite 3.51.3 起启用 WAL。较早的版本使用回滚日志，以避开旧版 WAL 在并发写入时的已知缺陷。

输入和输出文件按系统与运行 ID 存放，技能文件按系统存放。

## 依赖缓存

Nexus 社区版的配置和缓存保存在 `data/nexus-data/`。`nexus-init` 首次运行时设置 `admin` 密码，并创建两个供沙箱匿名读取的仓库组。

- `pypi-group` 按 `[pypi]` 的声明顺序访问代理仓库。示例包含清华、南京大学、中国科大和 PyPI 官方源。
- `npm-group` 按 `[npm]` 的声明顺序访问代理仓库。示例包含 npmmirror、腾讯云和 npm 官方源。

Compose 服务和 Worker 共用名为 `xlaunch` 的 Docker 网络。OpenSandbox 从 `docker/opensandbox/opensandbox.toml` 读取网络配置，并为新沙箱设置 pip、uv 和 npm 的默认仓库。Worker 通过 `nexus:8081` 访问仓库组。

### 单独配置 Nexus

首次单独配置 Nexus 时，在仓库根目录运行 `cp -n docker/nexus/init.toml.example docker/nexus/init.toml`，然后填写 `[admin].password`，按需调整 `[pypi]` 和 `[npm]` 中的代理仓库。如果 Nexus 已设置管理员密码，请在配置中填写当前密码。

```bash
docker compose --profile setup run --rm nexus-init
```

`--profile setup` 启用初始化 profile，`run --rm nexus-init` 只启动初始化任务及其依赖 Nexus。Compose 等待 Nexus 健康检查通过后执行初始化，任务退出后自动删除初始化容器，Nexus 继续在后台运行。修改仓库配置后，重新运行同一条命令即可应用。

首次下载前，使用 `admin` 和 `init.toml` 中的密码登录本机管理界面 `http://127.0.0.1:8223`，完成社区版许可向导。后续改密请在 Nexus 管理界面操作，再同步 `init.toml`。

## 请求和事件

`prompt` 是必填文本。`output_files` 和 `schema_properties` 至少提供一个，两个都省略或为 `null` 时返回 HTTP 422。Agent 只获得请求所指定的输出工具。需要输入文件时，先通过附件接口上传，然后在运行请求中传入返回的 `run_id`。工作区提供目录列表、查找文件、内容搜索、读取、写入、局部替换和删除工具。每个请求有独立工作区，文件随沙箱销毁。

### 浏览器跨域接入

API 已启用 CORS。允许来源、HTTP 方法、请求头和向浏览器公开的响应头均配置为 `*`，浏览器的 `OPTIONS` 预检由中间件处理。跨域调用时，前端用 `Authorization: Bearer <JWT>` 发送短期系统令牌，并设置 `credentials: "omit"`。管理台的 Cookie 会话通过同源访问使用。签名密钥由业务后端保管。 [浏览器调用与预检示例](docs/api-integration.md#浏览器跨域接入)

### 上传输入附件

调用 `POST /api/harness/input`，用 `multipart/form-data` 的多个 `files` 字段上传文件。单次最多上传 128 个文件，总大小最多 32 MiB。上传成功返回 HTTP 201 和 `{"run_id":"<run_id>"}`。附件原样保存在 `data/archives/<system_id>/<run_id>/input/`，可用同系统 JWT 请求 `GET /api/harness/input/<run_id>/<filename>` 下载。

以下示例沿用上面的 `$auth`，使用 Python 读取上传响应中的 `run_id`。

```bash
upload=$(curl -fsS http://127.0.0.1:8224/api/harness/input \
  -H "$auth" -F 'files=@notes.txt' -F 'files=@table.xlsx') &&
run_id=$(python -c 'import json, sys; print(json.load(sys.stdin)["run_id"])' <<< "$upload") &&
curl -sS -N http://127.0.0.1:8224/api/harness \
  -H "$auth" -H 'Content-Type: application/json' --data-binary @- <<JSON
{"prompt":"用附件编写报告并保存到 report.md","run_id":"$run_id","user_id":"u-42","output_files":["report.md"]}
JSON
```

在 Harness 请求中传入该 `run_id` 后，SSE 沿用同一个 ID。每次运行将附件传入新沙箱的 `/runtime/workspace`，并在提示词中列出附件路径。找不到对应输入目录时返回 HTTP 404。

### 注入技能

调用 `POST /api/harness/skill`，用 `multipart/form-data` 的 `file` 字段上传一个 ZIP 或单个 `SKILL.md`。ZIP 必须至少包含一个 `SKILL.md`，可以放在 ZIP 根目录或技能子目录里。主定义文件名区分大小写，必须写成 `SKILL.md`。参考资料和脚本放在同一个技能目录内，注入时保留相对路径。

```bash
curl -H "$auth" -F "file=@report-style.zip" http://127.0.0.1:8224/api/harness/skill
curl -H "$auth" -F "file=@SKILL.md" http://127.0.0.1:8224/api/harness/skill
```

每个 `SKILL.md` 都必须是 UTF-8，且以 `---` 包围的 YAML 头开头。`name` 和 `description` 都必填。`name` 使用小写字母、数字和连字符，最多 64 个字符。`description` 最多 1,024 个字符。服务以 `name` 作为注入时的技能目录名。ZIP 最多包含 128 个文件，上传大小和解压总大小上限均为 32 MiB，单个 `SKILL.md` 最大 128 KiB。

校验失败返回 HTTP 422。上传成功返回 HTTP 201 和 `{"skill_id":"<uuid>"}`。单文件保存为 `./data/skills/<system_id>/<uuid>/<name>/SKILL.md`。ZIP 直接解压到 `./data/skills/<system_id>/<uuid>/`，保留包内目录结构。

在 `POST /api/harness` 的 JSON 请求体传入 `"skill_id": "<uuid>"` 即可加载对应技能。相同系统可调用 `GET /api/harness/skill/<uuid>` 下载 `<uuid>.zip`。ZIP 的顶层为 UUID 目录，包含该目录下的全部技能文件。该系统不存在此 UUID 时返回 HTTP 404。

### 注入 MCP 工具

在 `POST /api/harness` 的请求体内直接传入 `mcp`。它按服务名称配置，最多 8 个服务。`type` 默认是 `streamable-http`。连接旧版 HTTP+SSE 服务时，设置 `"type": "sse"`，`url` 填服务的 SSE 入口（通常是 `/sse`）。两种传输都支持在 `headers` 填写 `Authorization` 或 `X-API-Key` 等认证头。

```json
{
  "prompt": "使用 search 服务查找报告",
  "schema_properties": { "reports": { "type": "array", "items": { "type": "string" } } },
  "mcp": {
    "search": {
      "url": "https://tools.example.com/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }
  }
}
```

Worker 从沙箱连接这些服务，并以 `mcp_<服务名>_` 为前缀向 Agent 提供工具。MCP 配置和认证头随本次运行传入沙箱，Worker 读取启动文件后会删除该文件。

### 运行参数

可在请求体中传入 `init`，让沙箱在启动 Agent 前按 `apt`、`python`、`npm` 的顺序安装依赖。各字段都是可选的包规格数组，支持包名和版本约束。

```json
{
  "prompt": "用 jq 提取 JSON {\"status\":\"ready\"} 中的 status 字段",
  "schema_properties": { "status": { "type": "string" } },
  "init": {
    "apt": ["jq"],
    "python": ["requests==2.32.5"],
    "npm": ["lodash@4.17.21"]
  }
}
```

沙箱内的 Worker 代码和自身的 Python 环境位于 `/opt/xlaunch`，进程和 Agent 文件工具都在 `/runtime/workspace` 工作。APT 使用沙箱的 Debian 软件源。业务 Python wheel 安装到 `/runtime/.venv`，npm 包安装到 `/runtime/node_modules`，npm 安装期间跳过生命周期脚本。安装命令在 Worker 获得模型凭据前执行。安装失败时 API 记录服务端日志，调用状态更新为 `failed`，事件流随即结束。

`schema_properties` 可选，直接填写 JSON Schema `properties` 的字段映射。服务端补齐根对象，自动将对象中的字段设为必填并禁止额外字段。允许空值的字段可在 `type` 中加入 `"null"`，例如 `{"type": ["number", "null"]}`。传入 `schema_properties` 时，Agent 必须调用启用了 `strict: true` 的 `output_structured_data`。字段定义需使用模型服务支持的严格模式 JSON Schema。工具再次校验提交的对象，校验成功后，API 在 `output.structured` 的 `data` 字段发送序列化后的 JSON 字符串。Worker 正常退出时若仍缺少通过校验的数据，API 发送错误码为 `structured_output_required` 的 `run.error`。

`output_files` 可选，接受 1 至 128 个互不重复的工作区相对文件路径。Agent 为每份文件调用一次 `output_file`，顺序不限。工具会拒绝清单外、重复提交和不存在的文件。Worker 正常退出时若仍有文件未提交，API 会返回 `output_files_required`。无需文件输出时省略 `output_files`。

```json
{
  "prompt": "将「项目已完成验收」写成一句摘要，保存到 summary.md 并提交该文件。",
  "output_files": ["summary.md"],
  "schema_properties": {
    "summary": {
      "type": "string",
      "description": "概括项目验收结果的一句话，与报告文件中的摘要一致。"
    }
  }
}
```

API 通过 OpenSandbox 读取每份文件的原始内容，并按工作区相对路径保存到 `output/` 下。每份文件保存成功后发出一条 `output.file`，下载地址为 `GET /api/harness/output/<run_id>/<path>`，需要所属系统的 Bearer JWT。每次运行的输出文件总大小上限为 32 MiB。重复使用同一 `run_id` 时，成功提交的同路径文件会覆盖旧文件。

| SSE 事件 | `data` 字段 |
| --- | --- |
| `run.started` | `run_id` |
| `sandbox.ready` | `run_id` |
| `dependencies.started` | `run_id`、`manager`（`apt`、`python` 或 `npm`） |
| `dependencies.completed` | `run_id`、`manager` |
| `reasoning` | `run_id`、`text` |
| `content` | `run_id`、`content` |
| `tool.started` | `run_id`、`call_id`、`name`、`arguments`（JSON 对象） |
| `tool.completed` | `run_id`、`call_id`、`name`、`status`（正常返回为 `succeeded`，抛出异常或调用被拦截为 `failed`）、`result`（返回文本、异常消息或拦截原因）、可选的 `error`（异常类型或 `ToolBlocked`） |
| `output.structured` | `run_id`、`data`（可解析的 JSON 字符串） |
| `output.file` | `run_id`、`path`（沙箱原始工作区相对路径）、`url`（相对下载地址） |
| `run.completed` | `run_id` |
| `run.error` | `run_id`、`code`、`reason`（例如模型接口异常、Worker 超时、交付结果缺失）、`traceback`（可用的 Worker 标准错误输出，可以为空） |

`tool.started` 和 `tool.completed` 的 `call_id` 沿用模型服务返回的工具调用 ID。`output_structured_data` 和 `output_file` 的调用参数、返回值和校验错误只交给 Agent。客户端分别通过 `output.structured` 和 `output.file` 接收成功提交的结果。

交付物已全部提交或进入超时总结阶段后，Worker 通过系统指令要求模型直接回复，并从模型请求中移除工具定义。如果模型仍请求调用已注册的公开工具，Worker 会拦截调用并依次发送 `tool.started` 和 `tool.completed`，完成事件的 `error` 为 `ToolBlocked`。总结最多请求三次。交付物已齐全时，用尽总结次数仍按交付成功结束运行。

每轮结束后，请求所需的文件和结构化输出均已通过校验时，Worker 结束运行。还有交付物缺失时，Worker 把缺项和未完成的待办交给 Agent，在同一会话中继续执行。Agent 遇到无法解决的具体阻碍时，可调用 `give_up` 主动结束运行，API 在错误码为 `agent_abandoned` 的 `run.error` 中返回 Agent 提交的原因。

Worker 在每轮模型请求准备开始时检查 `timeout_minutes` 的剩余预算。进入最后 10 秒前已经开始准备的轮次照常完成，包括上下文压缩、模型请求和返回的工具调用。如果到下一轮仍有交付物缺失，Worker 禁用工具，要求模型说明未完成的原因，并在总结结束后停止续跑。模型在总结阶段仍请求工具时，Worker 拒绝执行，并最多再请求两次总结。第二次补答仍请求工具时，Worker 返回模型反复请求已禁用工具的原因。API 通过 `content` 发送总结正文，并在错误码为 `worker_interrupted` 的 `run.error` 中将最后一个总结正文块用作 `reason`。没有总结正文时，Worker 用未完成的交付项生成原因。待办操作、`give_up` 工具调用和续跑提示仅在 Worker 内部流转。

Worker 命令的硬超时为 `timeout_minutes` 加 5 分钟。到达硬超时后，API 最多再等待 5 秒接收命令的退出结果。沙箱报告命令超时或 API 等待超时，都会返回错误码为 `worker_timeout` 的 `run.error`。

沙箱有效期为 Worker 命令的硬超时加 180 秒（3 分钟），用于等待就绪、传输文件、接收退出结果和清理。传入 `init` 时再加 3 分钟的依赖安装预算。默认 `timeout_minutes=3` 时，沙箱有效期为 11 分钟，传入 `init` 时为 14 分钟。

思考或正文块结束就发送，工具调用开始和结束时也各自立即发送事件。模型返回可读思考时才会发送 `reasoning`。客户端可按 `call_id` 关联同一次工具调用，在收到 `run.completed` 或 `run.error` 后结束处理。事件流在终态事件之前关闭时，客户端应将本次运行视为中断。API 内部异常详情在服务端日志中按 `run_id` 查询。浏览器可用 `fetch` 发送 POST 并读取响应流。

xLaunch API 和 Nexus 管理界面默认发布到宿主机的 `8224` 和 `8223` 端口。OpenSandbox 的 `8090` 仅在 `xlaunch` Docker 网络内使用。运行 `docker compose down` 可停止这些服务。

## 项目技能

项目技能保存在 `.agents/skills/`。以下命令均在仓库根目录运行。

### OpenSandbox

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

```bash
uvx --python 3.12 --from 'opensandbox-cli==1.3.0' osb skills install --all-builtins --target opencode --scope project
```

#### Python SDK

应用代码接入使用项目技能 [`opensandbox-python-sdk`](.agents/skills/opensandbox-python-sdk/SKILL.md)。该技能依据官方文档整理，并对照 `xlaunch/uv.lock` 中的 `opensandbox==1.3.0` 核对用法。升级 SDK 后，对照新版本的签名和生命周期行为更新技能及其示例。 [官方 Python SDK 文档](https://open-sandbox.ai/sdks/python)

### Microsoft Agent Framework

本地的 [`agent-framework-builder-python`](.agents/skills/agent-framework-builder-python/SKILL.md) 来自 [Microsoft Agent Framework 官方仓库的 `main` 分支](https://github.com/microsoft/agent-framework/tree/main/skills/agent-framework-builder-python)。

运行以下命令从上游重新安装该技能及其 `references/`。命令需要 Node.js 和 `npx`。参见 [Microsoft 官方安装说明](https://github.com/microsoft/agent-framework/blob/main/skills/README.md#install)。

```bash
npx skills add microsoft/agent-framework --skill agent-framework-builder-python --agent codex -y
```

更新后，用 `git status --short -- .agents/skills` 和 `git diff -- .agents/skills` 检查新增、修改和删除的文件。重新打开编码助手会话以加载更新后的技能。

### Python 库用法

| 技能 | 本地来源 | 用途 |
| --- | --- | --- |
| [`asyncer`](.agents/skills/asyncer/SKILL.md) | [asyncer.md](asyncer.md) | 并发任务组及同步、异步调用桥接 |
| [`sqlmodel`](.agents/skills/sqlmodel/SKILL.md) | [sqlmodel.md](sqlmodel.md) | 数据模型、会话、查询、更新与关系映射 |
| [`yarl`](.agents/skills/yarl/SKILL.md) | [yarl.md](yarl.md) | URL 解析、构造、编码及查询参数 |

每个技能的 `references/` 保存对应的原文。更新根目录笔记时，同步更新技能内的参考副本和相关指导。
