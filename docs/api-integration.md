# xLaunch 接口接入指南

业务系统通过 `POST /api/harness` 提交任务，通过 SSE 接收文本、工具事件和交付物。需要附件时先上传再运行，输出文件通过 SSE 返回的地址下载。

## 适合的场景

xLaunch 适合**目标、业务规则和交付标准相对确定，但输入数据的格式或表达不确定**的任务。例如，从格式各异的报告中提取指定字段，将不同来源的材料整理成统一格式，或依据明确口径汇总附件并生成报告。这类任务可以利用 AI 理解不同格式和表述的能力，同时通过提示词、技能和输出约束明确交付要求。AI 的处理结果仍可能出错，业务系统应根据场景进行校验和必要的人工复核。

如果需求本身高度灵活，需要用户在过程中不断澄清意图、反馈结果并通过多轮对话修正方向，则更适合使用支持连续交互的对话产品。xLaunch 的一次调用围绕既定目标自主执行；后续调用是独立运行，需要重新提供修正后的要求和必要输入。对于输入、处理规则和输出都能明确编程的确定性任务，也应优先考虑常规程序处理。

## 接入思路：从输入到交付

接入时先确定交付物，再据此准备输入和执行要求。

1. **定义目标和验收标准**：说明要解决的问题、目标读者、结果用途及判断完成的条件。
2. **准备输入**：明确附件、数据来源和必要背景；需要外部信息时配置可访问的 MCP 工具。说明各输入的用途和优先级。
3. **约束处理过程**：写清筛选范围、计算口径、格式要求和异常处理。信息不足时要求明确标注缺失，避免猜测或编造。
4. **声明交付物**：用 `output_files` 指定文件路径，用 `schema_properties` 定义需要程序消费的字段；在提示词中说明内容要求及文件与结构化结果之间的一致性。两者至少提供一项。
5. **测试并迭代**：在测试页运行真实或代表性样本，检查事件和交付物；根据实际偏差修改提示词或技能，再用正常、缺失和边界输入复测。

例如，与其只写“分析附件并生成报告”，可以写：

```text
根据附件 sales.csv 生成月度销售报告，面向销售负责人。
按月份汇总销售额，说明环比变化；缺失月份或无法计算环比时明确标注，不要推测原因。
将报告保存并提交为 reports/sales.md。结构化结果返回月份和对应销售额，口径与报告一致。
```

请求还需在 `output_files` 中列出 `reports/sales.md`，并在 `schema_properties` 中定义月份和销售额的字段。提示词与这两项配置应保持一致。具体字段、计算口径和异常规则应按实际业务补充；清晰的提示词有助于减少偏差，但仍需检查交付物。

### 在测试页调试并改进

打开「测试案例」，选择已注册的系统或填写该系统的 ID 和签名密钥。填写提示词和输出要求，按需上传附件或技能、配置 MCP，然后点击「运行测试」。在「测试结果」检查结构化输出和下载文件，确认内容、格式和业务口径符合验收标准。

打开「实时事件流」，按顺序观察 `content`、`tool.started` 和 `tool.completed`，用 `call_id` 对照工具调用的参数、结果和错误，追踪 Agent 实际采取的步骤；模型提供可读思考时还可查看 `reasoning`。输出工具的调用细节不在普通工具事件中展示，成功交付以 `output.structured` 和 `output.file` 为准。检查最终是否收到 `run.completed` 或 `run.error`，断流且没有终态时按中断处理。

输入理解有偏差时，补充背景、字段含义和口径。工具调用失败时，检查地址、权限和参数。交付内容不符合要求时，明确格式、路径和验收标准。跨任务复用的流程、领域规则和参考资料可整理进技能包，具体任务的数据与交付要求仍写在请求中。每次调整后复测并核对产物。

测试页的「查看命令」根据当前表单生成 Bash 格式的 cURL 命令，供接入开发参考。本文的命令示例也使用 Bash。将验证通过的请求参数、SSE 处理和下载逻辑移入业务系统，JWT 签名密钥保存在业务后端。

## 1. 准备服务地址和系统令牌

向管理员获取 API 地址、系统 ID（`system_id`）和该系统的 JWT 签名密钥。以下示例使用 `http://127.0.0.1:8224`，接入时请替换为实际 API 地址。可通过 `/docs` 查看交互式接口文档，或通过 `/openapi.json` 获取接口定义。

在业务后端使用签名密钥签发 `HS256` JWT。`iss` 填系统 ID，`exp` 填 UTC Unix 秒时间戳。以下示例使用 15 分钟有效期。上传、运行和下载都发送 `Authorization: Bearer <JWT>`。浏览器直连时，由业务后端提供短期令牌，签名密钥保留在业务后端。

```python
import os
from datetime import UTC, datetime, timedelta

import jwt  # PyJWT

token = jwt.encode(
    {
        "iss": os.environ["XLAUNCH_SYSTEM_ID"],
        "exp": datetime.now(UTC) + timedelta(minutes=15),
    },
    os.environ["XLAUNCH_JWT_SECRET"],
    algorithm="HS256",
)
```

### 浏览器跨域接入

跨域请求使用 `credentials: "omit"` 和业务后端签发的短期系统 JWT。下面的函数接收 API 地址和令牌，返回供 SSE 解析器读取的响应流。

```javascript
async function startHarness(apiBase, token) {
  const response = await fetch(new URL("/api/harness", apiBase), {
    method: "POST",
    credentials: "omit",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify({
      prompt: "用一句话概括项目状态",
      schema_properties: { summary: { type: "string" } },
    }),
  });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} ${await response.text()}`);
  }
  return response.body;
}
```

浏览器会先为带 `Authorization` 的跨域请求发送 `OPTIONS` 预检。可以用下面的 Bash 命令验证预检响应。

```bash
curl -i -X OPTIONS 'http://127.0.0.1:8224/api/harness' \
  -H 'Origin: http://localhost:5173' \
  -H 'Access-Control-Request-Method: POST' \
  -H 'Access-Control-Request-Headers: authorization,content-type'
```

预检应返回 HTTP 200，`Access-Control-Allow-Origin` 为 `*`，`Access-Control-Allow-Methods` 包含 `POST`，`Access-Control-Allow-Headers` 包含所请求的两个头。正式请求仍需要有效 JWT。

## 2. 发起一次运行

在 Bash 中，将已签发的系统 JWT 设为环境变量 `HARNESS_JWT`，再执行以下命令。`-N` 让 `curl` 即时显示事件流。

```bash
base='http://127.0.0.1:8224'
auth="Authorization: Bearer ${HARNESS_JWT:?请先设置系统 JWT}"

curl -sS -N "$base/api/harness" \
  -H "$auth" -H 'Content-Type: application/json' -H 'Accept: text/event-stream' \
  --data-binary '{"prompt":"Summarize this note in one sentence: The project passed acceptance.","user_id":"u-42","schema_properties":{"summary":{"type":"string"}}}'
```

`POST /api/harness` 接收 JSON。必填 `prompt`，并至少提供 `output_files` 或 `schema_properties` 中的一项。两项均省略或为 `null` 时返回 HTTP 422。接口拒绝未定义的字段。

| 字段 | 格式与用途 |
| --- | --- |
| `prompt` | 字符串，去除首尾空白后长度为 1–16,000 字符。 |
| `timeout_minutes` | Worker 的执行预算，接受 1–60 的整数（分钟），默认 3 分钟。Worker 最多再用 5 分钟收尾，API 最多再等 5 秒接收退出结果。客户端还需为任务准备和依赖安装预留时间。 |
| `user_id` | 业务方传入的用户标识，用于跟踪调用。去除首尾空白后长度为 1–128 字符。认证以 JWT 为准。 |
| `run_id` | 附件上传返回的 ID，由 32 位小写十六进制字符组成。无附件时省略，由服务生成。 |
| `skill_id` | 技能上传返回的 UUID。 |
| `output_files` | 要提交的工作区相对路径数组，包含 1–128 个不同路径，每个路径最长 256 字符，例如 `reports/summary.md`。使用 `/` 分隔目录。省略时无需提交文件。 |
| `schema_properties` | 直接填写输出对象的 JSON Schema `properties` 映射。结果中的对象字段均为必填，禁止额外字段。完整 Schema 的序列化长度上限为 16,000 字符。允许空值的字段可用 `{"type":["number","null"]}`。 |
| `mcp` | MCP 服务名到连接配置的映射，最多 8 个服务。 |
| `init` | 任务开始前需要安装的依赖，按 `apt`、`python`、`npm` 顺序安装，每类最多 32 项。示例 `{"python":["requests==2.32.5"]}`。 |

所有请求的交付物通过校验后，Worker 会关闭全部工具，让 Agent 在最终 `content` 中按顺序列出已执行的步骤。

同时请求文件和结构化结果时，可以使用以下请求体。字段定义需兼容所配置模型服务的严格模式 JSON Schema。

```json
{
  "prompt": "把‘项目已通过验收’写成一句摘要，提交结构化摘要，并把同一句话写入 reports/summary.md 后提交该文件。",
  "user_id": "u-42",
  "output_files": ["reports/summary.md"],
  "schema_properties": {
    "summary": {
      "type": "string",
      "description": "概括项目验收结果的一句话，与报告文件中的摘要一致。"
    }
  }
}
```

## 3. 上传附件和技能

### 输入附件

`POST /api/harness/input` 接收 `multipart/form-data`，每个文件使用一个名为 `files` 的字段。一次上传 1–128 个文件，合计最多 32 MiB。文件名只能是单个文件名，同一批次内忽略大小写后仍须唯一。上传成功返回 HTTP 201 和 `{"run_id":"…"}`。

以下示例需要当前目录中有 `notes.txt` 和 `table.xlsx`，以及用于解析 JSON 的 Python 3，并沿用前面的 `$base` 和 `$auth`。

```bash
upload=$(curl -fsS "$base/api/harness/input" -H "$auth" \
  -F 'files=@notes.txt' -F 'files=@table.xlsx') &&
run_id=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["run_id"])' <<< "$upload") &&
curl -sS -N "$base/api/harness" \
  -H "$auth" -H 'Content-Type: application/json' -H 'Accept: text/event-stream' \
  --data-binary @- <<JSON
{"prompt":"Summarize notes.txt and table.xlsx, then submit reports/summary.md.","run_id":"$run_id","output_files":["reports/summary.md"]}
JSON
```

提示词中可以直接引用附件的原始文件名。同一个上传 `run_id` 可以重复使用。每次 POST 都会发起一次新任务，同一个 `run_id` 下新提交的同路径输出文件会覆盖旧文件。

### 技能包

`POST /api/harness/skill` 接收一个名为 `file` 的文件字段，支持单个 `SKILL.md` 或包含至少一个 `SKILL.md` 的 ZIP。主定义文件名区分大小写，必须写成 `SKILL.md`。上传大小和解压后总大小各有 32 MiB 上限，ZIP 最多 128 个文件，单个 `SKILL.md` 上限为 128 KiB。`SKILL.md` 使用 UTF-8，文件开头的 YAML 元数据须包含 `name` 和 `description`。可将参考资料与 `SKILL.md` 放在同一技能目录，注入时会保留相对路径。

```bash
curl -fsS "$base/api/harness/skill" -H "$auth" -F 'file=@report-style.zip'
```

成功时返回 HTTP 201 和 `{"skill_id":"…"}`，将 `skill_id` 放入后续的运行请求体。同一个技能可由所属系统多次使用。

## 4. 配置远程 MCP 工具

`mcp` 按服务名配置。服务名使用小写字母、数字和连字符，首尾须为字母或数字，长度为 1–32 字符。`url` 必填，请填写 xLaunch 可访问的 MCP 地址。`type` 默认为 `streamable-http`，旧版 HTTP+SSE 服务填 `sse` 并提供 SSE 入口 URL。

```json
{
  "prompt": "使用 catalog 服务查询报告目录，并列出最新的三个条目。",
  "schema_properties": { "entries": { "type": "array", "items": { "type": "string" } } },
  "mcp": {
    "catalog": {
      "url": "https://tools.example.com/mcp",
      "type": "streamable-http",
      "headers": { "Authorization": "Bearer <MCP_TOKEN>" }
    }
  }
}
```

MCP 工具名带有 `mcp_<服务名>_` 前缀。通过 `headers` 传递 MCP 服务的认证信息，例如 `Authorization` 或 `X-API-Key`。每个服务最多 16 个自定义请求头，名称按大小写不敏感比较须唯一。`Accept`、`Connection`、`Content-Length`、`Content-Type`、`Host`、`Mcp-Protocol-Version`、`Mcp-Session-Id` 和 `Transfer-Encoding` 由客户端管理。

## 5. 消费 SSE 和下载结果

运行请求进入事件流后返回 HTTP 200 和 `Content-Type: text/event-stream`。以下是一次可能的事件片段，每条事件以空行结束。

```text
event: run.started
data: {"run_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}

event: output.structured
data: {"run_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","data":"{\"summary\":\"项目已通过验收\"}"}

event: output.file
data: {"run_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","path":"summary.md","url":"/api/harness/output/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/summary.md"}

event: run.completed
data: {"run_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}

```

先按 SSE 帧切分，读取 `event:` 确定事件类型，再将 `data:` 的内容解析为 JSON 对象。只有 `output.structured` 需要再解析一次其中的 `data` 字段。网络分块可能切在 UTF-8 字符或 SSE 帧中间，使用增量解码并缓存未读完的帧，忽略以 `:` 开头的保活注释。浏览器可用 `fetch` 发送 POST 并读取 `response.body`。 [前端调用示例](../frontend/src/Example.jsx)

每条业务事件的 JSON 都包含 `run_id`（字符串），格式为 32 位小写十六进制。请求带有上传返回的 `run_id` 时沿用该值，否则服务端生成新 ID。可用它关联下载地址和服务端日志。同一个上传 ID 可以用于多次运行，客户端按各自的响应流跟踪运行状态。

| `event` | `data:` 中除 `run_id` 外的字段及含义 |
| --- | --- |
| `run.started` | 只有 `run_id`。服务开始本次运行。 |
| `sandbox.ready` | 只有 `run_id`。沙箱已就绪，随后安装所需依赖或启动 Worker。 |
| `dependencies.started` | `manager`（字符串）为 `apt`、`python` 或 `npm`，表示该类依赖开始安装。仅为请求中指定了软件包的管理器发送。 |
| `dependencies.completed` | `manager`（字符串）为 `apt`、`python` 或 `npm`，表示该类依赖已全部安装成功。 |
| `reasoning` | `text`（字符串）为一个完整的思考块。模型提供可读思考时才会发送，一次运行可能有多个块。 |
| `content` | `content`（字符串）为一个完整的正文块。一次运行可能有多个块，可按接收顺序展示。强制打断总结也通过此事件发送，最后一个总结正文块同时用作 `run.error.reason`。 |
| `tool.started` | `call_id`（字符串）为模型返回的工具调用 ID，在同一响应流内用它关联 `tool.completed`。`name`（字符串）为工具名，MCP 工具带 `mcp_<服务名>_` 前缀。`arguments`（JSON 对象）为传给工具的实参。 |
| `tool.completed` | `call_id` 和 `name`（字符串）对应开始事件。`status`（字符串）在工具正常返回时为 `succeeded`，抛出异常时为 `failed`。`result`（字符串，可为空）为工具返回的文本。抛出异常时，`result` 为错误消息，同时发送 `error`（字符串）记录异常类型名。 |
| `output.structured` | `data`（字符串）为通过请求中 `schema_properties` 对应 Schema 校验的 JSON。再次解析该字符串得到业务结果对象，例如 `{"summary":"项目已通过验收"}`。 |
| `output.file` | `path`（字符串）为文件在沙箱工作区中的原始相对路径。`url`（字符串）为已编码、以 `/api/harness/output/` 开头的相对下载地址。服务端每成功保存一份文件就发送一条，此时即可下载。 |
| `run.completed` | 只有 `run_id`。本次运行成功结束，请求指定的交付物均已提交。 |
| `run.error` | `code`（字符串）为程序可识别的错误码，取值见下节。`reason`（字符串）为可展示的失败原因。`traceback`（字符串）为可用的 Worker 标准错误输出末尾，可为 `""`。本次运行以失败结束。 |

输出文件每次运行合计最多 32 MiB。优先将 `output.file.url` 拼到 `$base` 后直接发送 `GET`，沿用同一系统的 Bearer JWT，无需再次编码地址。以下命令读取一条实际事件里的 `url`，并将响应写入本地文件。

```bash
read -r -p 'Paste output.file.url: ' output_url
curl -fsS "$base$output_url" -H "$auth" -o summary.md
```

| 下载接口 | 地址参数 |
| --- | --- |
| `GET /api/harness/output/{run_id}/{path}` | 使用 `output.file` 事件的 `run_id` 和 `path`。自行拼接时逐段编码路径，保留 `/` 分隔符。 |
| `GET /api/harness/input/{run_id}/{filename}` | 使用上传返回的 `run_id` 和原始文件名，文件名按 URL 路径段编码。 |
| `GET /api/harness/skill/{skill_id}` | 下载 `<skill_id>.zip`，其中包含完整的技能 UUID 目录。 |

## 6. 判断成功、失败和中断

| 收到的结果 | 客户端处理 |
| --- | --- |
| HTTP `401` | 检查 Bearer 头、`iss`、签名密钥和令牌是否过期。 |
| HTTP `404` | 检查资源 ID 是否存在且属于 JWT 对应系统。 |
| HTTP `413` | 检查上传大小。 |
| HTTP `422` | 读取 JSON 响应中的 `detail`。字段校验错误通常含 `loc` 和 `msg`，文件校验错误可能直接返回字符串。 |
| `run.completed` | 将任务标为成功。 |
| `run.error` | 将任务标为失败并显示 `reason`。`code` 包括 `agent_abandoned`（模型调用 `give_up` 主动结束，`reason` 为模型提交的原因）、`worker_interrupted`（有交付物缺失时被强制打断，`reason` 使用模型正文，无正文时列出未交付项）、`model_failed`（模型接口或响应异常）、`worker_timeout`（Worker 命令超时或 API 等待退出结果超时）、`worker_failed`（任务执行异常）、`structured_output_required`（缺少结构化结果）、`output_files_required`（缺少输出文件）和 `run_failed`（其他运行异常）。 |
| 终态前断流 | 将本次运行视为中断，记录已收到的 `run_id` 以便排查。 |

HTTP 200 表示流已建立。收到 `run.completed` 后再确认整次运行成功。重新 POST 会开启一次新运行，客户端应按业务规则决定是否重试。
