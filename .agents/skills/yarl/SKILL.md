---
name: yarl
description: 使用 yarl.URL 解析、构造和修改 Python URL。适用于 Unicode 与 IDNA 编码、查询参数、相对 URL 解析、端口判断及 URL 组件读取。
---

# yarl

- 用 `URL(...)` 解析字符串，用 `URL.build(...)` 从部件构造。`URL` 不可变，修改方法会返回新对象。
- 发送请求时用 `str(url)` 获取编码后的地址。读取组件时根据用途选择解码属性或 `raw_` 属性。在需要保留编码斜杠时，核对 `path_safe` 的语义与当前版本支持情况。
- 用 `joinpath()` 或 `/` 追加路径片段。用 `join()` 解析相对 URL。追加路径会清除查询参数和片段，需要两者时可以先拼路径，再设置查询参数和片段。
- 用 `with_query()` 替换查询参数，`update_query()` 覆盖指定键，`extend_query()` 追加并保留重复键。
- 需要区分显式端口与协议默认值时，用 `explicit_port` 和 `port` 分别读取。

查找其他组件、编码细节、方法参数、功能版本或缓存配置时，读取完整参考。 [yarl 用法参考](references/yarl.md)
