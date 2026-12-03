---
name: opensandbox-python-sdk
description: 使用 opensandbox Python SDK 在应用代码中接入沙箱。适用于 FastAPI、Microsoft Agent Framework 或其他 Python 服务中的沙箱生命周期、命令执行、文件读写和连接排查。
---

# OpenSandbox Python SDK

在 `xlaunch/uv.lock` 中确认项目使用的 `opensandbox` 版本，再用对应版本的文档或本地 SDK 源码确认签名和行为。首次为 FastAPI 或异步 MAF 工具接入时，使用 `Sandbox`、`SandboxManager` 和 `ConnectionConfig` 的异步接口组合。同步调用方使用 `SandboxSync`、`SandboxManagerSync` 和 `ConnectionConfigSync`。

## 生命周期

- 一次性任务通过 `await Sandbox.create(...)` 创建沙箱，给沙箱设置有限 TTL，并在 `finally` 中调用 `await sandbox.destroy()`。`destroy()` 请求终止远端沙箱，并在远端终止失败时仍关闭本地客户端。
- 跨请求复用时，在服务端保存租户与沙箱 ID 的关联。校验归属后，用 `await Sandbox.connect(...)` 连接运行中的沙箱。退出 `async with` 或调用 `close()` 只释放本次连接的客户端资源，远端沙箱继续存活到 TTL 到期或被显式终止。
- 管理已有沙箱的状态或清理时，可以用 `SandboxManager` 按 ID 调用控制面。`get_endpoint(port)` 返回应用路由及可能需要的请求头。应用探活要另行请求对应的健康检查路径。

## 接入 xLaunch

- 从服务端配置提供 SDK 地址和凭据。FastAPI 的异步路由与 MAF 的异步工具可以共用服务层的沙箱操作，由服务层负责沙箱的归属校验和清理。
- 按请求场景分别设置沙箱 TTL、就绪等待、SDK 请求和命令执行的超时。记录 SDK 异常与可用的请求 ID，命令返回后单独判断退出码。
- 实现连接、命令或文件操作时，查阅已针对 `opensandbox==1.3.0` 核对的示例和签名。 [异步 SDK 用法](references/async-sdk.md)

## 上游资料

- [OpenSandbox Python SDK 文档](https://open-sandbox.ai/sdks/python)
- [OpenSandbox Python SDK 1.3.0 发布说明及示例](https://pypi.org/project/opensandbox/1.3.0/)
