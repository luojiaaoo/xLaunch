---
name: sqlmodel
description: 使用 SQLModel 定义数据表和 FastAPI 数据模型，编写查询、增删改、会话依赖及关系映射。适用于 SQLModel 与 SQLAlchemy 的集成代码。
---

# SQLModel

- 用 `SQLModel, table=True` 和 `Field()` 定义持久化模型。创建、更新和公开响应各使用适合的数据模型，按需共享基类。
- 常规查询使用 `Session(engine)`、`select()` 和 `session.exec()`。按主键查找用 `session.get()`。查询单个模型时，直接从 `exec()` 返回的结果读取模型对象。
- 创建时可用 `Model.model_validate()` 将输入模型转成表对象。处理 PATCH 时，用 `model_dump(exclude_unset=True)` 保留调用方明确提供的字段，再调用 `sqlmodel_update()`。需要返回数据库生成的值时，在提交后刷新对象。
- 关系映射优先用 `Relationship()`，多对多使用 `link_model`。确认删除规则与外键可空性一致。调用 `SQLModel.metadata.create_all()` 前，先导入对应的表模型。

针对关系、删除、SQLite 会话及 SQLAlchemy 扩展选项，查阅原文示例。 [SQLModel 用法参考](references/sqlmodel.md)
