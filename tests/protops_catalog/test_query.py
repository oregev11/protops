"""Unit tests for the SQL console's statement allowlist, no DB."""

import pytest

from protops_catalog.query import QueryRejectedError, check_sql


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 1", "SELECT 1"),
        ("  select 1;  ", "select 1"),
        ("WITH x AS (SELECT 1) SELECT * FROM x", "WITH x AS (SELECT 1) SELECT * FROM x"),
        ("/* note */ -- line\nSELECT ';' AS semi", "/* note */ -- line\nSELECT ';' AS semi"),
    ],
)
def test_check_sql_accepts_one_select_or_with(sql, expected):
    assert check_sql(sql) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ;  ",
        "DELETE FROM sequences",
        "INSERT INTO sequences DEFAULT VALUES",
        "DROP TABLE sequences",
        "SET transaction_read_only = off",
        "COMMIT",
        "SELECT 1; DROP TABLE sequences",
        "SELECT 1; COMMIT; DELETE FROM sequences",
    ],
)
def test_check_sql_rejects_everything_else(sql):
    with pytest.raises(QueryRejectedError):
        check_sql(sql)
