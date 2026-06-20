"""MDL(Modeling Definition Language)数据结构 — README §3.1。

以 Wren MDL / dbt MetricFlow 的通用概念为准:Model/Entity、Metric、Dimension、
Relationship、Calculated Field。JSON 存储,人类可读、Git-friendly。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field


class TableReference(BaseModel):
    schema_: str = Field(alias="schema")
    table: str

    model_config = {"populate_by_name": True}

    @property
    def qualified(self) -> str:
        return f"{self.schema_}.{self.table}" if self.schema_ else self.table


class Column(BaseModel):
    name: str
    type: str
    comment: Optional[str] = None
    # calculated field:查询时计算的业务表达式(基于本 model 的物理列)
    expression: Optional[str] = None
    # 是否参与字面值索引(低基数 categorical 列)
    is_categorical: bool = False


class Model(BaseModel):
    """逻辑表,包裹物理表,只暴露需要的列。"""

    name: str
    table_reference: TableReference = Field(alias="tableReference")
    columns: list[Column] = Field(default_factory=list)
    primary_key: Optional[str] = Field(default=None, alias="primaryKey")
    display_name: Optional[str] = Field(default=None, alias="displayName")
    comment: Optional[str] = None

    model_config = {"populate_by_name": True}

    def column(self, name: str) -> Optional[Column]:
        return next((c for c in self.columns if c.name == name), None)

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


class Relationship(BaseModel):
    """model 间的 join 路径,让模型不用猜怎么 join。"""

    name: str
    models: list[str]
    join_type: Literal["ONE_TO_ONE", "ONE_TO_MANY", "MANY_TO_ONE", "MANY_TO_MANY"] = Field(
        alias="joinType"
    )
    condition: str

    model_config = {"populate_by_name": True}


class Dimension(BaseModel):
    """metric 的切片维度。支持时间粒度 `col__grain` 与跨 model `Model.col`。"""

    name: str
    expression: Optional[str] = None  # 显式 SQL 表达式覆盖默认解析
    display_name: Optional[str] = Field(default=None, alias="displayName")

    model_config = {"populate_by_name": True}


class Metric(BaseModel):
    """标准化口径的指标 —— 口径一次定义,全局复用。"""

    name: str
    base_model: str = Field(alias="baseModel")
    expression: str  # 聚合表达式,如 SUM(amount)
    display_name: Optional[str] = Field(default=None, alias="displayName")
    filter: Optional[str] = None  # 口径过滤,如 status NOT IN ('refunded')
    dimensions: list[str] = Field(default_factory=list)  # 允许的切片维度白名单
    description: Optional[str] = None

    model_config = {"populate_by_name": True}


class MDL(BaseModel):
    """完整语义模型。"""

    models: list[Model] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)
    metrics: list[Metric] = Field(default_factory=list)
    dimensions: list[Dimension] = Field(default_factory=list)

    # ---- 查询便捷方法 ----
    def model(self, name: str) -> Optional[Model]:
        return next((m for m in self.models if m.name == name), None)

    def metric(self, name: str) -> Optional[Metric]:
        return next((m for m in self.metrics if m.name == name), None)

    def relationship_between(self, a: str, b: str) -> Optional[Relationship]:
        for r in self.relationships:
            if a in r.models and b in r.models:
                return r
        return None

    @classmethod
    def load(cls, path: str | Path) -> "MDL":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)
