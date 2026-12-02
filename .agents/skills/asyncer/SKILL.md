---
name: asyncer
description: 在已使用 Asyncer 的 Python 项目中组织并发任务和同步、异步调用。适用于任务组、soonify 结果收集、阻塞 I/O 以及 FastAPI 等框架中的线程边界。
---

# Asyncer

根据调用方所在的执行环境选择 API。

| 场景 | 用法 |
| --- | --- |
| 并行执行一组异步函数并收集结果 | 用 `asyncer.create_task_group()` 和 `task_group.soonify(fn)(...)`，在任务组退出后读取 `SoonValue.value` |
| 异步函数调用阻塞的同步函数 | `await asyncer.asyncify(fn)(...)` |
| AnyIO 工作线程内的同步代码调用异步函数 | `asyncer.syncify(fn)(...)` |
| 同步程序入口运行一次异步函数 | `asyncer.runnify(fn)(...)` |

- 已经在异步函数中时直接 `await`。调用 `syncify()` 前确认线程由 AnyIO 或框架的 AnyIO 集成管理。
- 任务组退出时会等待子任务并传播失败。只有确实需要提前读取结果时，才在组内检查 `SoonValue.ready`。
- 涉及线程限流、取消、兼容模式或流式处理时，读取参数说明及示例。 [Asyncer 用法参考](references/asyncer.md)
