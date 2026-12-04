# xLaunch Harness

xLaunch 通过 `POST /api/harness` 为多个业务系统提供 Harness 服务。FastAPI 为每次调用创建一个 OpenSandbox Docker 容器，Microsoft Agent Framework 在容器内处理提示和工作区文件。FastAPI 通过 SSE 发送运行状态、完整的思考和输出，以及工具调用和返回值。任务结束或客户端断开后，服务会尝试销毁沙箱，沙箱也会自动过期。

API 服务代码位于 `xlaunch/`。沙箱运行时代码位于仓库根目录的 `harness_worker/`，通过 `python -m harness_worker.worker` 启动。两边共用 `harness_worker/protocol.py` 中的请求模型、标准输出事件和沙箱路径，并各自维护 `pyproject.toml` 和 `uv.lock`。在仓库根目录用 `uv lock --project xlaunch` 或 `uv lock --project harness_worker` 更新对应的锁文件。

Agent 可以使用 MAF 的 `run_shell` 在沙箱工作区异步执行 Bash 命令，并用 `file_access_*` 列目录、读写文件和搜索内容。`run_shell` 单次超时为 30 秒，返回退出码、stdout 和 stderr。

API 应用和进程入口分别是 `xlaunch/app.py` 和 `xlaunch/__main__.py`，TOML 配置由 `xlaunch/settings.py` 加载。服务代码按职责组织：

- `xlaunch/api/` 提供 Harness 和管理台路由、认证、请求数据库会话与下载响应。
- `xlaunch/harness/` 定义运行参数、编排沙箱生命周期、安装依赖并与 Worker 通信。
- `xlaunch/db/` 定义 SQLite 表、启动初始化和运行记录写入。
- `xlaunch/storage/` 保存和查找上传附件、输出归档和技能包。

## 使用 Docker Compose 启动

xLaunch API 只允许在 Docker 容器中启动。

首次启动前，在仓库根目录用 PowerShell 从示例创建本地配置。

```powershell
Copy-Item xlaunch/xlaunch.toml.example xlaunch/xlaunch.toml
Copy-Item docker/opensandbox/opensandbox.toml.example docker/opensandbox/opensandbox.toml
```

编辑 `xlaunch/xlaunch.toml`，填写 `[model].id` 和 `[model].api_key`。使用兼容 OpenAI Chat Completions 的模型服务时，将 `[model].base_url` 改为该服务的 API 地址。模型需支持工具调用，且 API 地址需能从沙箱容器访问。

填写 `[admin].username`、`[admin].password` 和 `[admin].jwt_secret`。所有 API worker 使用同一份管理员签名密钥，可以用 `python -c "import secrets; print(secrets.token_hex(32))"` 生成。容器启动后访问 `http://127.0.0.1:8000/`，登录后在「系统管理」中添加系统，填写系统名称、系统 ID 和至少 32 个字符的独立随机 JWT 密钥。系统列表默认以星号遮住密钥，可点击查看或复制。

为 OpenSandbox 生成一个独立的随机 API Key，并同时填入 `xlaunch/xlaunch.toml` 的 `[sandbox].api_key` 与 `docker/opensandbox/opensandbox.toml` 的 `[server].api_key`。已有 Harness 配置需将 `api_key_env` 换成 `[model]` 下的 `api_key`，并将 `[sandbox].domain` 改为 `opensandbox:8090`。

在仓库根目录运行以下 PowerShell 命令。需要支持 Linux 容器的 Docker 和 Docker Compose。

```powershell
docker build -f docker/worker/Dockerfile -t xlaunch-worker:local .
docker compose up -d --build --wait
# 首次启动时运行一次，创建包代理仓库。
docker compose run --rm nexus-init
```

`[sandbox]` 配置 Worker 镜像、OpenSandbox 地址和协议。xLaunch 默认连接 `opensandbox:8090`，通过 OpenSandbox 转发 Worker 请求。已有配置中的 `[sandbox].use_server_proxy` 请删除。

Compose 将 `xlaunch/xlaunch.toml` 以只读方式挂载到 API 容器中。各 API worker 缓存配置 30 秒。修改文件内容后，缓存过期后的首个请求会重新读取配置。

## 系统认证和调用历史

上传、运行和下载均需要在 `Authorization: Bearer <JWT>` 中携带所属系统签发的 HS256 JWT。JWT 必须包含 `iss`（系统 ID）和 `exp`（UTC Unix 秒时间戳），例如由业务系统用 PyJWT 执行 `jwt.encode({"iss": "billing", "exp": datetime.now(UTC) + timedelta(minutes=15)}, jwt_secret, algorithm="HS256")`。下面的 PowerShell 示例使用已签发的令牌。

```powershell
$auth = "Authorization: Bearer $env:HARNESS_JWT"
'{"user_id":"u-42","prompt":"Read notes.txt and summarize it in one sentence.","files":{"notes.txt":"The prototype is running in Docker."}}' |
  curl.exe -N http://127.0.0.1:8000/api/harness -H $auth -H "Content-Type: application/json" --data-binary "@-"
```

请求体中的 `user_id` 用于调用跟踪和历史筛选，接受最多 128 个字符的字符串，可省略。管理台支持同时按系统、用户 ID 和运行状态筛选。每次进入运行的调用有独立历史记录，复用同一个上传 `run_id` 时也会生成新记录。详情包含输入、技能包、MCP JSON、附件、归档、结构化结果和最后的 `content` 块。管理台下载使用登录后发放的 JWT Cookie。

在「测试案例」选择已注册的系统后，点击「运行测试」会自动获取临时系统 JWT，上传示例附件和技能，并调用 XSCT 的 Streamable HTTP MCP 查询榜单。右侧「测试结果」的「归档文件」提供 ZIP 下载，默认包含榜单明细 `leaderboard.md` 和榜单摘要 `leaderboard-summary.md`。「结构化输出」在归档下方显示来源和排名的 JSON。页面可替换输入文件和技能包，也可编辑提示词、MCP 配置和 JSON Schema。默认调用以 `leaderboard-demo` 作为用户 ID 写入历史。

SQLite 默认保存在 `./data/db/harness.sqlite3`，Compose 挂载该目录。系统密钥、调用输入和 MCP 认证头会随历史持久化。API 容器运行 4 个 Uvicorn worker。容器启动时会在启动 worker 之前把上次服务遗留的运行中记录标记为已取消。管理台会话在任一 worker 上都可验证，修改管理员密码或签名密钥后需要重新登录。

SQLite 3.51.3 起启用 WAL。较早的版本使用回滚日志，以避开旧版 WAL 在并发写入时的已知缺陷。

附件和技能按系统存放在各自路径下的 `<system_id>/`。升级时，为历史文件选定所属系统，将已有归档目录和技能文件移动到该系统目录下，保留原 `run_id` 和技能 UUID 即可继续使用。升级前的调用没有历史记录可导入。

## 依赖缓存

Nexus 社区版的配置和缓存保存在 `data/nexus-data/`。初始化会创建两个供沙箱匿名读取的仓库组。首次下载前，在本机管理界面 `http://127.0.0.1:8081` 使用 `admin` 登录并完成社区版许可向导。初始化生成的管理员密码保存在 `data/nexus-data/xlaunch-admin.password`。

- `pypi-group` 依次包含清华、南京大学、中国科大和 PyPI 官方源。
- `npm-group` 依次包含 npmmirror、腾讯云和 npm 官方源。

Compose 服务和 Worker 共用名为 `xlaunch` 的 Docker 网络。OpenSandbox 从 `docker/opensandbox/opensandbox.toml` 读取网络配置，并为新沙箱设置 pip、uv 和 npm 的默认仓库。Worker 通过 `nexus:8081` 访问仓库组。

## 请求和事件

`prompt` 是必填文本。`files` 可选，以相对路径为键、文本内容为值，最多 8 个文件。工作区提供目录列表、查找文件、内容搜索、读取、写入、局部替换和删除工具。每个请求有独立工作区，文件随沙箱销毁。

### 上传输入附件

调用 `POST /api/harness/input`，用 `multipart/form-data` 的多个 `files` 字段上传文件。单次最多上传 128 个文件，总大小最多 32 MiB。上传成功返回 HTTP 201 和 `{"run_id":"<run_id>"}`。附件原样保存在 `data/archives/<system_id>/<run_id>/input/`，可用同系统 JWT 请求 `GET /api/harness/input/<run_id>/<filename>` 下载。

```powershell
$upload = curl.exe -fsS -H $auth -F "files=@notes.txt" -F "files=@table.xlsx" http://127.0.0.1:8000/api/harness/input | ConvertFrom-Json
@{ prompt = "用附件编写报告"; run_id = $upload.run_id; user_id = "u-42" } | ConvertTo-Json -Compress |
  curl.exe -N http://127.0.0.1:8000/api/harness -H $auth -H "Content-Type: application/json" --data-binary "@-"
```

在 Harness 请求中传入该 `run_id` 后，SSE 沿用同一个 ID。每次运行将附件传入新沙箱的 `/runtime/workspace`，并在提示词中列出附件路径。附件与内联 `files` 路径冲突时返回 HTTP 422，找不到对应输入目录时返回 HTTP 404。

### 注入技能

调用 `POST /api/harness/skills`，用 `multipart/form-data` 的 `file` 字段上传一个 ZIP 或单个 `SKILL.md`。ZIP 必须至少包含一个 `SKILL.md`，可以放在 ZIP 根目录或技能子目录里。参考资料和脚本放在同一个技能目录内，注入时保留相对路径。

```powershell
curl.exe -H $auth -F "file=@report-style.zip" http://127.0.0.1:8000/api/harness/skills
curl.exe -H $auth -F "file=@SKILL.md" http://127.0.0.1:8000/api/harness/skills
```

每个 `SKILL.md` 都必须是 UTF-8，且以 `---` 包围的 YAML 头开头。`name` 和 `description` 都必填。`name` 使用小写字母、数字和连字符，最多 64 个字符。`description` 最多 1,024 个字符。服务以 `name` 作为注入时的技能目录名。ZIP 最多包含 128 个文件，上传大小和解压总大小上限均为 32 MiB，单个 `SKILL.md` 最大 128 KiB。

校验失败返回 HTTP 422。上传成功返回 HTTP 201 和 `{"skill_id":"<uuid>"}`，原文件保存到 `./data/skills/<system_id>/<uuid>`。在 `POST /api/harness` 的 JSON 请求体传入 `"skill_id": "<uuid>"` 即可加载对应技能。相同系统可调用 `GET /api/harness/skills/<uuid>` 下载原件。该系统不存在此 UUID 时返回 HTTP 404。

### 注入 MCP 工具

在 `POST /api/harness` 的请求体内直接传入 `mcp`。它按服务名称配置，最多 8 个服务。`type` 默认是 `streamable-http`。连接旧版 HTTP+SSE 服务时，设置 `"type": "sse"`，`url` 填服务的 SSE 入口（通常是 `/sse`）。两种传输都支持在 `headers` 填写 `Authorization` 或 `X-API-Key` 等认证头。

```json
{
  "prompt": "使用 search 服务查找报告",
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
  "prompt": "读取 notes.txt 并总结",
  "files": {"notes.txt": "初始化示例"},
  "init": {
    "apt": ["jq"],
    "python": ["requests==2.32.5"],
    "npm": ["lodash@4.17.21"]
  }
}
```

沙箱内的 Worker 代码和自身的 Python 环境位于 `/opt/xlaunch`，进程和 Agent 文件工具都在 `/runtime/workspace` 工作。APT 使用沙箱的 Debian 软件源。业务 Python wheel 安装到 `/runtime/.venv`，npm 包安装到 `/runtime/node_modules`，npm 安装期间跳过生命周期脚本。安装命令在 Worker 获得模型凭据前执行。安装失败时会发送 `run.error`，其 `code` 为 `dependencies_failed`。

`schema` 可选，接受 JSON Schema Draft 2020-12。传入时，Agent 必须调用 `output_structured_data`。根类型是 `object` 的 schema 直接定义工具的参数对象。非对象值，以及通过 `patternProperties` 声明字段并禁止额外字段的对象，由工具的 `data` 参数承载。工具按传入的完整 schema 校验结果。通过校验后，API 在 `output.structured` 的 `data` 字段发送序列化后的 JSON 字符串。如果运行结束前没有通过校验的数据，终态是 `run.error`，错误码为 `structured_output_required`。

`archive_paths` 可选，接受 1 至 128 个互不重复的工作区相对文件路径。传入时，提示词会要求 Agent 在一次 `archive_files` 调用中提交完整清单，顺序不限。路径多了、少了、重复或对应文件缺失时，工具会向 Agent 返回错误以便重试。Worker 正常结束时仍没有符合清单的归档，API 会返回 `archive_required`。省略 `archive_paths` 表示用户无文件制品要求，`archive_files` 会向 Agent 返回错误。

```json
{
  "prompt": "总结 notes.txt，并将原文件归档为 notes.zip。",
  "files": {"notes.txt": "项目已完成验收。"},
  "archive_paths": ["notes.txt"],
  "schema": {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": false
  }
}
```

`archive_files` 接收工作区相对文件路径和以 `.zip` 结尾的文件名，支持中文文件名。Worker 检查文件是否存在，并将缺失错误反馈给 Agent 以便重试。API 通过 OpenSandbox 文件接口逐个读取已确认的文件，在宿主机的 `./data/archives/<system_id>/<run_id>/output/<filename>` 生成 ZIP，保存成功后通过 `archive.ready` 发送文件名和下载链接。同一个 `run_id` 再次产出同名 ZIP 时，新文件名会加上唯一后缀。单个归档的原始文件总大小和 ZIP 大小上限均为 32 MiB。下载地址 `GET /api/harness/archives/<run_id>/<filename>` 需要所属系统的 Bearer JWT。

| SSE 事件 | `data` 字段 |
| --- | --- |
| `run.started` | `run_id` |
| `sandbox.ready` | `run_id` |
| `dependencies.started` | `run_id`、`manager`（`apt`、`python` 或 `npm`） |
| `dependencies.completed` | `run_id`、`manager` |
| `reasoning` | `run_id`、`text` |
| `content` | `run_id`、`content` |
| `tool.started` | `run_id`、`call_id`、`name`、`arguments`（JSON 对象） |
| `tool.completed` | `run_id`、`call_id`、`name`、`ok`、`result`（返回文本，抛出异常时为 `null`）、可选的 `error`（异常类型） |
| `output.structured` | `run_id`、`data`（可解析的 JSON 字符串） |
| `archive.ready` | `run_id`、`filename`、`url`（相对下载地址） |
| `run.completed` | `run_id` |
| `run.error` | `run_id`、`code` |

`tool.started` 和 `tool.completed` 的 `call_id` 沿用模型服务返回的工具调用 ID。`output_structured_data` 和 `archive_files` 的调用参数、返回值和校验错误只交给 Agent。客户端分别通过 `output.structured` 和 `archive.ready` 接收成功提交的结果。

每轮结束后，请求所需的归档和结构化输出均已通过校验时，Worker 结束运行。未请求这两类交付物时，Worker 在本轮自然结束后退出。还有交付物缺失时，Worker 把缺项和未完成的待办交给 Agent，在同一会话中继续执行，直到交付完成、Agent 调用 `give_up` 或 Worker 达到现有的三分钟运行时限。待办操作、放弃调用和续跑提示仅在 Worker 内部流转。

思考或正文块结束就发送，工具调用开始和结束时也各自立即发送事件。模型返回可读思考时才会发送 `reasoning`。客户端可按 `call_id` 关联同一次工具调用，在收到 `run.completed` 或 `run.error` 后结束处理。浏览器可用 `fetch` 发送 POST 并读取响应流。

xLaunch API 的 `8000` 和 Nexus 管理界面的 `8081` 发布到宿主机。OpenSandbox 的 `8090` 仅在 `xlaunch` Docker 网络内使用。运行 `docker compose down` 可停止这些服务。
