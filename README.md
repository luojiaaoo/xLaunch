<p align="center">
  <img src="docs/assets/xlaunch-logo.png" alt="xLaunch 标志" width="380">
</p>

# xLaunch Harness

## 准备配置文件

安装 Docker 和 Docker Compose，确保 Docker 能运行 Linux 容器。在仓库根目录用 Bash 复制配置示例。

```bash
cp -n xlaunch/xlaunch.toml.example xlaunch/xlaunch.toml
cp -n docker/opensandbox/opensandbox.toml.example docker/opensandbox/opensandbox.toml
cp -n docker/nexus/init.toml.example docker/nexus/init.toml
```

| 配置文件 | 需要填写的内容 |
| --- | --- |
| `xlaunch/xlaunch.toml` | 填写 `[model].id` 和 `[model].api_key`。使用其他 OpenAI 兼容服务时，修改 `[model].base_url`。模型需支持工具调用，模型地址需能从沙箱访问。`[admin].username` 默认是 `admin`，请设置 `[admin].password` 和至少 32 个字符的随机 `[admin].jwt_secret`。 |
| `docker/opensandbox/opensandbox.toml` | 生成一个独立的随机 API Key，同时填入此文件的 `[server].api_key` 和 `xlaunch/xlaunch.toml` 的 `[sandbox].api_key`。 |
| `docker/nexus/init.toml` | 设置 `[admin].password`，按需修改 `[pypi]` 和 `[npm]` 的代理仓库。已有 Nexus 实例时填写当前管理员密码。 |

需要修改宿主机端口时，运行 `cp -n .env.example .env`，再编辑 `.env` 中的 `XLAUNCH_API_PORT` 和 `XLAUNCH_NEXUS_PORT`。

## 启动 Docker

```bash
docker compose up -d --build --wait

# 首次启动时初始化 Nexus 代理仓库
docker compose --profile setup run --rm nexus-init
```

默认可在 [xLaunch 管理台](http://127.0.0.1:8224/) 登录。首次使用 Nexus 时，在 [Nexus 管理界面](http://127.0.0.1:8223/) 用 `admin` 和 `init.toml` 中的密码登录，完成社区版许可向导。

## 管理台截图

![测试案例页，左侧配置任务，右侧展示输出文件与结构化结果](screenshots/PixPin_2026-12-10_17-12-53.jpg)

<details>
<summary>调用历史</summary>

![调用历史页，支持按系统、用户 ID 和运行状态筛选](screenshots/PixPin_2026-12-10_17-12-05.jpg)

</details>

<details>
<summary>调用详情与事件流</summary>

![调用详情页，展示运行信息和按顺序排列的事件流](screenshots/PixPin_2026-12-10_18-02-11.jpg)

</details>

<details>
<summary>系统管理</summary>

![系统管理页，展示已注册系统及遮挡后的 JWT 密钥](screenshots/PixPin_2026-12-10_17-12-33.jpg)

</details>
