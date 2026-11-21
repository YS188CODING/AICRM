# -*- coding: utf-8 -*-
"""数据库初始化与轻量迁移 —— 启动与脚本共用。

为什么抽出来：
    `create_all` 只建缺失的表，不会给已有表加列。
    加一个字段（比如 Project.test_result）而不迁移，老库一查就抛
    `no such column`，而且是运行到那一行才炸。
    所以「建表 + 补列」必须是一条统一的启动步骤，服务、脚本、测试都走同一份实现。

    生产环境仍建议 Alembic（见 DEPLOY.md）；这里的迁移只覆盖 SQLite 演示库与
    小规模单机部署，按模型自动比对，够用且不需要维护手写清单。
"""
from __future__ import annotations

from sqlmodel import SQLModel


def ensure_schema(engine) -> list[str]:
    """建表 + 给已有表补缺失列。返回补了哪些列（便于日志与自检）。"""
    SQLModel.metadata.create_all(engine)
    return add_missing_columns(engine)


def add_missing_columns(engine) -> list[str]:
    url = str(engine.url)
    if not url.startswith("sqlite"):
        return []
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    added: list[str] = []
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if table.name not in existing:
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                try:
                    ddl = col.type.compile(engine.dialect)
                    # SQLite 的 ADD COLUMN 不支持「NOT NULL 且无默认值」，先建成可空
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))
                    added.append(f"{table.name}.{col.name}")
                    # 有标量默认值的列，顺手回填历史行，避免老数据出现 NULL
                    d = col.default
                    if d is not None and not d.is_callable and not d.is_sequence \
                            and isinstance(d.arg, (str, int, float)):
                        conn.execute(
                            text(f'UPDATE "{table.name}" SET "{col.name}" = :v '
                                 f'WHERE "{col.name}" IS NULL'),
                            {"v": d.arg},
                        )
                except Exception as e:                      # noqa: BLE001
                    print(f"[migrate] 跳过 {table.name}.{col.name}: {e}")
    if added:
        print("[migrate] 已补列：", ", ".join(added))
    return added
