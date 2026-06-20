import pytest

from data_agent.governance.rbac import (
    AccessPolicy,
    ColumnRule,
    PermissionError,
    PolicyEngine,
    RowRule,
)
from data_agent.types import UserContext


def test_row_filter_injection_for_analyst():
    eng = PolicyEngine(
        AccessPolicy(
            row_rules=[
                RowRule(
                    model="Customer",
                    predicate="Customer.region = {region}",
                    attribute="region",
                    applies_to_roles=["analyst"],
                )
            ]
        )
    )
    user = UserContext(user_id="a", roles=["analyst"], attributes={"region": "EU"})
    filters = eng.row_filters(user, ["Customer"])
    assert filters == ["Customer.region = 'EU'"]


def test_admin_not_row_restricted():
    eng = PolicyEngine(
        AccessPolicy(
            row_rules=[
                RowRule(
                    model="Customer",
                    predicate="Customer.region = {region}",
                    attribute="region",
                    applies_to_roles=["analyst"],
                )
            ]
        )
    )
    admin = UserContext(user_id="admin", roles=["admin"])
    assert eng.row_filters(admin, ["Customer"]) == []


def test_missing_attribute_denies():
    eng = PolicyEngine(
        AccessPolicy(
            row_rules=[
                RowRule(
                    model="Customer",
                    predicate="Customer.region = {region}",
                    attribute="region",
                    applies_to_roles=["analyst"],
                )
            ]
        )
    )
    user = UserContext(user_id="a", roles=["analyst"])
    with pytest.raises(PermissionError):
        eng.row_filters(user, ["Customer"])


def test_column_access_denied():
    eng = PolicyEngine(
        AccessPolicy(
            column_rules=[ColumnRule(model="Customer", column="name", allowed_roles=["admin"])]
        )
    )
    user = UserContext(user_id="a", roles=["analyst"])
    with pytest.raises(PermissionError):
        eng.check_column_access(user, [("Customer", "name")])


def test_model_access_denied():
    eng = PolicyEngine(AccessPolicy(model_access={"Order": ["admin"]}))
    user = UserContext(user_id="a", roles=["analyst"])
    with pytest.raises(PermissionError):
        eng.check_model_access(user, ["Order"])
