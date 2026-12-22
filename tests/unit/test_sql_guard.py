"""Edge cases for the executor's read-only SQL check."""

import pytest

from lambdas.athena_executor.handler import _validate_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1;DROP TABLE gold.events",
        "SELECT 1;\nDROP TABLE gold.events",
        "SELECT * FROM gold.events\nDELETE FROM gold.events",
        "select 1;\tdelete from gold.events",
        "WITH x AS (SELECT 1) INSERT INTO gold.t SELECT * FROM x",
        "UNLOAD (SELECT * FROM gold.events) TO 's3://somewhere/'",
        "MERGE INTO gold.t USING s ON t.id = s.id WHEN MATCHED THEN DELETE",
        "drop table gold.events",
        "",
        "   ;  ",
    ],
)
def test_rejects(sql):
    assert _validate_sql(sql) is not None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM gold.fct_daily_revenue LIMIT 10;",
        "  select order_id, drop_reason, updated_at from gold.orders",
        "WITH r AS (SELECT * FROM gold.fct_daily_revenue) SELECT sum(revenue) FROM r",
        "SHOW TABLES IN gold",
        "DESCRIBE gold.fct_daily_revenue",
    ],
)
def test_allows_read_only(sql):
    assert _validate_sql(sql) is None
