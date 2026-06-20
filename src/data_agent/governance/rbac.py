"""RBAC / ABAC + 行列级权限,compile-time 强制(README §3.7)。

核心原则:agent 继承调用用户身份,绝不是超级账号。未授权的意图直接编译失败
(SQL 根本不生成 / 数据根本不读),而非执行后过滤 —— 否则就是数据泄露通道。

- 列级:用户无权访问的列 → 引用即拒绝(compile error)。
- 行级:按用户属性注入 WHERE 谓词(如只能看本大区),由 MetricCompiler 在编译期合入。
- 表级:无权访问的 model → 拒绝。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field

from data_agent.types import UserContext


class PermissionError(RuntimeError):
    """越权:在编译期抛出,阻止 SQL 生成 / 数据读取。"""


class RowRule(BaseModel):
    """行级规则:对某 model 注入谓词。

    `predicate` 可含 `{attr}` 占位,运行时用用户属性填充;为空属性则该用户无任何行权限。
    `applies_to_roles` 为空表示对所有角色生效;否则仅对列出角色生效(其余角色不受限)。
    """

    model: str
    predicate: str
    attribute: Optional[str] = None
    applies_to_roles: list[str] = Field(default_factory=list)


class ColumnRule(BaseModel):
    """列级规则:限制某 model 的列只对特定角色可见。"""

    model: str
    column: str
    allowed_roles: list[str] = Field(default_factory=list)


class AccessPolicy(BaseModel):
    row_rules: list[RowRule] = Field(default_factory=list)
    column_rules: list[ColumnRule] = Field(default_factory=list)
    # 角色 → 可访问的 model 白名单;model 未列出表示所有角色可访问
    model_access: dict[str, list[str]] = Field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str | Path) -> "AccessPolicy":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls.model_validate(data)


class PolicyEngine:
    def __init__(self, policy: AccessPolicy):
        self.policy = policy

    # ---- 行级:生成要注入的 WHERE 谓词 ----
    def row_filters(self, user: UserContext, models: list[str]) -> list[str]:
        out: list[str] = []
        for rule in self.policy.row_rules:
            if rule.model not in models:
                continue
            if rule.applies_to_roles and not any(
                user.has_role(r) for r in rule.applies_to_roles
            ):
                continue
            pred = rule.predicate
            if rule.attribute:
                val = user.attributes.get(rule.attribute)
                if val is None:
                    raise PermissionError(
                        f"用户 {user.user_id} 缺少属性 {rule.attribute!r},无法满足 "
                        f"{rule.model} 的行级权限"
                    )
                if isinstance(val, (list, tuple)):
                    quoted = ", ".join(f"'{v}'" for v in val)
                    pred = pred.format(**{rule.attribute: quoted})
                else:
                    pred = pred.format(**{rule.attribute: f"'{val}'"})
            out.append(pred)
        return out

    # ---- 表级 ----
    def check_model_access(self, user: UserContext, models: list[str]) -> None:
        for m in models:
            allowed = self.policy.model_access.get(m)
            if allowed is not None and not any(user.has_role(r) for r in allowed):
                raise PermissionError(
                    f"用户 {user.user_id}(roles={user.roles})无权访问模型 {m}"
                )

    # ---- 列级 ----
    def check_column_access(self, user: UserContext, refs: list[tuple[str, str]]) -> None:
        """refs: (model, column) 列表。引用到受限列且无角色 → 拒绝。"""
        for rule in self.policy.column_rules:
            for model, col in refs:
                if model == rule.model and col == rule.column:
                    if not any(user.has_role(r) for r in rule.allowed_roles):
                        raise PermissionError(
                            f"用户 {user.user_id} 无权访问列 {model}.{col}"
                        )
