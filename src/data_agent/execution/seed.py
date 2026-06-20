"""为 Mini profile 生成合成 e-commerce 数据(DuckDB)。

确定性(固定随机种子),保证 eval 的 execution accuracy 可复现。
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from data_agent.execution.warehouse import Warehouse

REGIONS = ["EU", "US", "APAC"]
TIERS = ["VIP", "Gold", "Silver", "Bronze"]
CATEGORIES = ["electronics", "fashion", "home", "grocery"]
STATUSES = ["completed", "paid", "refunded", "cancelled"]
# 状态分布权重:多数有效,少数退款/取消
STATUS_WEIGHTS = [0.6, 0.2, 0.12, 0.08]


def seed(wh: Warehouse, *, n_customers: int = 200, n_orders: int = 5000, seed_val: int = 42) -> None:
    rng = random.Random(seed_val)
    conn = wh.raw()
    conn.execute("CREATE SCHEMA IF NOT EXISTS dwd")
    conn.execute("CREATE SCHEMA IF NOT EXISTS dim")
    conn.execute("DROP TABLE IF EXISTS dwd.dwd_order_detail")
    conn.execute("DROP TABLE IF EXISTS dim.dim_customer")

    conn.execute(
        """
        CREATE TABLE dim.dim_customer (
            id VARCHAR, name VARCHAR, region VARCHAR, tier VARCHAR, signup_at TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE dwd.dwd_order_detail (
            order_id VARCHAR, customer_id VARCHAR, amount DECIMAL(12,2),
            status VARCHAR, product_category VARCHAR, created_at TIMESTAMP
        )
        """
    )

    base_day = datetime(2025, 1, 1)
    customers = []
    for i in range(n_customers):
        cid = f"C{i:05d}"
        customers.append(
            (
                cid,
                f"customer_{i}",
                rng.choice(REGIONS),
                rng.choices(TIERS, weights=[0.1, 0.2, 0.35, 0.35])[0],
                base_day - timedelta(days=rng.randint(0, 720)),
            )
        )
    conn.executemany(
        "INSERT INTO dim.dim_customer VALUES (?, ?, ?, ?, ?)", customers
    )

    orders = []
    for i in range(n_orders):
        cid = f"C{rng.randint(0, n_customers - 1):05d}"
        status = rng.choices(STATUSES, weights=STATUS_WEIGHTS)[0]
        amount = round(rng.uniform(10, 2000), 2)
        created = base_day + timedelta(
            days=rng.randint(0, 364), seconds=rng.randint(0, 86399)
        )
        orders.append(
            (f"O{i:07d}", cid, amount, status, rng.choice(CATEGORIES), created)
        )
    conn.executemany(
        "INSERT INTO dwd.dwd_order_detail VALUES (?, ?, ?, ?, ?, ?)", orders
    )


def build_demo_warehouse(path: str = ":memory:") -> Warehouse:
    wh = Warehouse(path)
    seed(wh)
    return wh
