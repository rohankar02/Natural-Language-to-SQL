from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
import time
from typing import Any

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


_LOCAL_SQLITE_SEED = """
CREATE TABLE IF NOT EXISTS restaurants (
    restaurant_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    cuisine TEXT NOT NULL,
    city TEXT NOT NULL,
    rating REAL NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS menu_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(restaurant_id),
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    is_available INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    city TEXT NOT NULL,
    signup_date TEXT NOT NULL,
    loyalty_tier TEXT NOT NULL DEFAULT 'standard'
);
CREATE TABLE IF NOT EXISTS drivers (
    driver_id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    vehicle_type TEXT NOT NULL,
    city TEXT NOT NULL,
    rating REAL NOT NULL DEFAULT 5.0
);
CREATE TABLE IF NOT EXISTS orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(restaurant_id),
    driver_id INTEGER REFERENCES drivers(driver_id),
    status TEXT NOT NULL,
    subtotal_cents INTEGER NOT NULL,
    delivery_fee_cents INTEGER NOT NULL,
    total_cents INTEGER NOT NULL,
    ordered_at TEXT NOT NULL,
    delivered_at TEXT
);
CREATE TABLE IF NOT EXISTS order_items (
    order_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(order_id),
    item_id INTEGER NOT NULL REFERENCES menu_items(item_id),
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL
);
INSERT INTO restaurants (name, cuisine, city, rating, is_active) VALUES
    ('Spice Garden', 'Indian', 'San Francisco', 4.7, 1),
    ('Pasta Palace', 'Italian', 'San Francisco', 4.5, 1),
    ('Tokyo Ramen', 'Japanese', 'Seattle', 4.8, 1),
    ('Taco Fiesta', 'Mexican', 'Austin', 4.3, 1),
    ('Green Bowl', 'Healthy', 'Seattle', 4.6, 1);
INSERT INTO menu_items (restaurant_id, name, category, price_cents, is_available) VALUES
    (1, 'Butter Chicken', 'Main', 1800, 1),
    (1, 'Garlic Naan', 'Side', 450, 1),
    (2, 'Truffle Carbonara', 'Main', 2100, 1),
    (2, 'Tiramisu', 'Dessert', 900, 1),
    (3, 'Tonkotsu Ramen', 'Main', 1650, 1),
    (4, 'Carne Asada Tacos', 'Main', 1400, 1),
    (5, 'Harvest Quinoa Bowl', 'Main', 1550, 1);
INSERT INTO customers (full_name, city, signup_date, loyalty_tier) VALUES
    ('Alice Johnson', 'San Francisco', '2025-01-15', 'gold'),
    ('Bob Smith', 'Seattle', '2025-02-10', 'standard'),
    ('Carol Lee', 'San Francisco', '2025-03-05', 'platinum'),
    ('David Kim', 'Austin', '2025-04-20', 'standard'),
    ('Eva Patel', 'Seattle', '2025-05-12', 'gold');
INSERT INTO drivers (full_name, vehicle_type, city, rating) VALUES
    ('Marcus Vance', 'ebike', 'San Francisco', 4.9),
    ('Elena Rostova', 'car', 'Seattle', 4.8),
    ('Liam OConnor', 'scooter', 'Austin', 4.7);
INSERT INTO orders (customer_id, restaurant_id, driver_id, status, subtotal_cents, delivery_fee_cents, total_cents, ordered_at, delivered_at) VALUES
    (1, 1, 1, 'delivered', 2250, 399, 2649, '2026-10-01 18:15:00', '2026-10-01 18:48:00'),
    (2, 3, 2, 'delivered', 3300, 299, 3599, '2026-10-02 19:05:00', '2026-10-02 19:35:00'),
    (3, 2, 1, 'delivered', 3000, 0, 3000, '2026-10-03 12:30:00', '2026-10-03 13:02:00'),
    (4, 4, 3, 'cancelled', 1400, 399, 1799, '2026-10-04 20:00:00', NULL),
    (5, 5, 2, 'delivered', 1550, 299, 1849, '2026-10-05 13:10:00', '2026-10-05 13:40:00'),
    (1, 2, 1, 'delivered', 2100, 399, 2499, '2026-10-06 19:20:00', '2026-10-06 19:55:00');
INSERT INTO order_items (order_id, item_id, quantity, unit_price_cents) VALUES
    (1, 1, 1, 1800), (1, 2, 1, 450), (2, 5, 2, 1650), (3, 3, 1, 2100),
    (3, 4, 1, 900), (4, 6, 1, 1400), (5, 7, 1, 1550), (6, 3, 1, 2100);
"""


def ensure_local_sqlite_seeded(database_url: str) -> None:
    if not database_url.startswith("sqlite:///"):
        return
    raw_path = database_url.removeprefix("sqlite:///")
    if raw_path == ":memory:":
        return
    db_file = Path(raw_path)
    if db_file.exists() and db_file.stat().st_size > 0:
        return
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_file)
    conn.executescript(_LOCAL_SQLITE_SEED)
    conn.close()


class QueryExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    execution_time_ms: float


def create_readonly_engine(
    readonly_database_url: str,
    *,
    statement_timeout_ms: int = 5000,
) -> Engine:
    is_postgres = readonly_database_url.startswith("postgresql")
    is_sqlite = readonly_database_url.startswith("sqlite")

    connect_args: dict[str, Any] = {}
    if is_postgres:
        connect_args["options"] = (
            f"-c default_transaction_read_only=on "
            f"-c statement_timeout={int(statement_timeout_ms)}"
        )

    engine = create_engine(
        readonly_database_url,
        connect_args=connect_args,
        pool_pre_ping=True,
    )

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_readonly(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA query_only = ON;")
            cursor.close()

    return engine


class AnalyticsDatabase:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get_allowed_tables(self) -> set[str]:
        inspector = inspect(self.engine)
        return {name.lower() for name in inspector.get_table_names()}

    def get_schema_context(self) -> str:
        inspector = inspect(self.engine)
        table_names = sorted(inspector.get_table_names())
        lines: list[str] = []

        for table in table_names:
            columns = inspector.get_columns(table)
            fks = inspector.get_foreign_keys(table)
            fk_map = {
                fk["constrained_columns"][0]: (
                    f"{fk['referred_table']}.{fk['referred_columns'][0]}"
                )
                for fk in fks
                if fk.get("constrained_columns") and fk.get("referred_columns")
            }

            col_parts: list[str] = []
            for col in columns:
                col_name = col["name"]
                col_type = str(col["type"])
                fk_ref = f" REFERENCES {fk_map[col_name]}" if col_name in fk_map else ""
                col_parts.append(f"  {col_name} {col_type}{fk_ref}")

            lines.append(f"TABLE {table} (\n" + ",\n".join(col_parts) + "\n);")

        return "\n\n".join(lines)

    def execute_readonly(self, validated_sql: str) -> QueryResult:
        start = time.perf_counter()
        try:
            with self.engine.connect() as conn:
                result = conn.execute(text(validated_sql))
                columns = list(result.keys())
                rows = [dict(row._mapping) for row in result.fetchall()]
        except SQLAlchemyError as exc:
            raise QueryExecutionError(f"Database execution error: {exc}") from exc

        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            execution_time_ms=elapsed_ms,
        )

    def ping(self) -> bool:
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False
