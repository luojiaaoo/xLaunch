# xLaunch Harness

xLaunch 提供一个免认证的本地开发接口 `POST /api/harness`。FastAPI 为每次请求创建一个 OpenSandbox Docker 容器，Microsoft Agent Framework 在容器内处理提示和工作区文件。FastAPI 将运行状态、工具调用和文本增量转发为 SSE。任务结束或客户端断开后，服务会尝试销毁沙箱，沙箱也会自动过期。

沙箱内的命令行 Worker 位于 `xlaunch/harness_worker/`，通过 `python -m xlaunch.harness_worker.worker` 启动。

## 本地启动

首次启动前，在仓库根目录用 PowerShell 从示例创建 Harness 配置。

```powershell
Copy-Item harness.toml.example harness.toml
```

编辑 `harness.toml`，填写 `[model].id`。使用兼容 OpenAI Chat Completions 的模型服务时，将 `[model].base_url` 改为该服务的 API 地址。模型需支持工具调用，且 API 地址需能从沙箱容器访问。

在仓库根目录运行以下 PowerShell 命令。需要 Docker 的 Linux 容器引擎和 uv。

```powershell
docker build -f docker/worker/Dockerfile -t xlaunch-worker:local .
docker compose up -d --wait
# 首次启动时运行一次，创建包代理仓库。
docker compose run --rm nexus-init

$env:OPENAI_API_KEY = "<模型 API Key>"
uv run --locked uvicorn xlaunch.app:app --host 127.0.0.1 --port 8000
```

`[model].api_key_env` 指定存放 API Key 的环境变量名，默认是 `OPENAI_API_KEY`。

`[sandbox]` 配置 Worker 镜像和 OpenSandbox 服务的地址、协议。省略该表时使用示例中的默认值。

服务进程缓存配置 30 秒。修改 `harness.toml` 后，缓存过期后的首个请求会重新读取配置。

另开一个终端调用接口。

```powershell
'{"prompt":"Read notes.txt and summarize it in one sentence.","files":{"notes.txt":"The prototype is running in Docker."}}' |
  curl.exe -N http://127.0.0.1:8000/api/harness -H "Content-Type: application/json" --data-binary "@-"
```

## 依赖缓存

Nexus 社区版的配置和缓存保存在 `data/nexus-data/`。初始化会创建两个供沙箱匿名读取的仓库组。首次下载前，在本机管理界面 `http://127.0.0.1:8081` 使用 `admin` 登录并完成社区版许可向导。初始化生成的管理员密码保存在 `data/nexus-data/xlaunch-admin.password`。

- `pypi-group` 依次包含清华、南京大学、中国科大和 PyPI 官方源。
- `npm-group` 依次包含 npmmirror、腾讯云和 npm 官方源。

Compose 直接挂载 `docker/opensandbox/opensandbox.toml`。OpenSandbox 通过该文件为新沙箱设置 pip、uv 和 npm 的默认仓库。沙箱在 `xlaunch_packages` Docker 网络上通过 `nexus:8081` 访问仓库组。

## 请求和事件

`prompt` 是必填文本。`files` 可选，以相对路径为键、文本内容为值，最多 8 个文件。工作区提供目录列表、查找文件、内容搜索、读取、写入、局部替换和删除工具。每个请求有独立工作区，文件随沙箱销毁。

| SSE 事件 | `data` 字段 |
| --- | --- |
| `run.started` | `run_id` |
| `sandbox.ready` | `run_id` |
| `tool.started` | `run_id`、`call_id`、`name` |
| `tool.completed` | `run_id`、`call_id`、`name`、`ok` |
| `text.delta` | `run_id`、`text` |
| `run.completed` | `run_id` |
| `run.error` | `run_id`、`code` |

客户端可按 `call_id` 关联同一次工具调用，按到达顺序拼接 `text.delta`，在收到 `run.completed` 或 `run.error` 后结束处理。`tool.completed` 的 `ok` 表示工具调用是否正常返回。浏览器可用 `fetch` 发送 POST 并读取响应流。

FastAPI 和 OpenSandbox 控制端口默认在本机监听。停止 OpenSandbox 可运行 `docker compose down`。
