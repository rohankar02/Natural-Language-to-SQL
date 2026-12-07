import pytest

from app.sql_safety import SQLSafetyError, validate_and_sanitize_sql


ALLOWED_TABLES = {"restaurants", "menu_items", "customers", "drivers", "orders", "order_items"}


def test_valid_select_injects_limit():
    res = validate_and_sanitize_sql(
        "SELECT name, city FROM restaurants ORDER BY rating DESC",
        allowed_tables=ALLOWED_TABLES,
        max_rows=200,
    )
    assert "LIMIT 200" in res.validated_sql
    assert res.limit_applied == 200
    assert res.referenced_tables == ("restaurants",)


def test_valid_select_clamps_excessive_limit():
    res = validate_and_sanitize_sql(
        "SELECT * FROM orders LIMIT 5000",
        allowed_tables=ALLOWED_TABLES,
        max_rows=100,
    )
    assert "LIMIT 100" in res.validated_sql
    assert res.limit_applied == 100


def test_valid_cte_is_allowed():
    sql = """
    WITH delivered AS (
        SELECT restaurant_id, total_cents FROM orders WHERE status = 'delivered'
    )
    SELECT r.name, SUM(d.total_cents) AS rev
    FROM delivered d
    JOIN restaurants r ON r.restaurant_id = d.restaurant_id
    GROUP BY r.name
    """
    res = validate_and_sanitize_sql(sql, allowed_tables=ALLOWED_TABLES, max_rows=50)
    assert set(res.referenced_tables) == {"orders", "restaurants"}
    assert res.limit_applied == 50


@pytest.mark.parametrize(
    "unsafe_sql",
    [
        "",
        "   ",
        "DROP TABLE orders",
        "DELETE FROM orders WHERE order_id = 1",
        "INSERT INTO restaurants (name, cuisine, city, rating) VALUES ('X', 'Y', 'Z', 5)",
        "UPDATE orders SET status = 'delivered'",
        "ALTER TABLE orders ADD COLUMN foo TEXT",
        "SELECT * FROM orders; DROP TABLE orders;",
        "SELECT pg_sleep(10)",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT * FROM pg_catalog.pg_tables",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM secret_admin_table",
        "SELECT * INTO temp_orders FROM orders",
    ],
)
def test_unsafe_sql_is_rejected(unsafe_sql: str):
    with pytest.raises(SQLSafetyError):
        validate_and_sanitize_sql(
            unsafe_sql,
            allowed_tables=ALLOWED_TABLES,
            max_rows=100,
        )
