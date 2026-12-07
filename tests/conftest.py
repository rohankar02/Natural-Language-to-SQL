from __future__ import annotations

from pathlib import Path
import sqlite3
import pytest
from fastapi.testclient import TestClient

from app.audit import AuditStore
from app.config import Settings
from app.db import AnalyticsDatabase, create_readonly_engine
from app.main import create_app
from app.nl2sql import NL2SQLGenerator, build_structured_llm


_SQLITE_SEED_SQL = """
CREATE TABLE restaurants (
    restaurant_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    cuisine TEXT NOT NULL,
    city TEXT NOT NULL,
    rating REAL NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE menu_items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(restaurant_id),
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    is_available INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    city TEXT NOT NULL,
    signup_date TEXT NOT NULL,
    loyalty_tier TEXT NOT NULL DEFAULT 'standard'
);

CREATE TABLE drivers (
    driver_id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    vehicle_type TEXT NOT NULL,
    city TEXT NOT NULL,
    rating REAL NOT NULL DEFAULT 5.0
);

CREATE TABLE orders (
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

CREATE TABLE order_items (
    order_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(order_id),
    item_id INTEGER NOT NULL REFERENCES menu_items(item_id),
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL
);

INSERT INTO restaurants (name, cuisine, city, rating, is_active) VALUES
    ('Spice Garden', 'Indian', 'San Francisco', 4.7, 1),
    ('Pasta Palace', 'Italian', 'San Francisco', 4.5, 1),
    ('Tokyo Ramen', 'Japanese', 'Seattle', 4.8, 1);

INSERT INTO customers (full_name, city, signup_date, loyalty_tier) VALUES
    ('Alice Johnson', 'San Francisco', '2025-01-15', 'gold'),
    ('Bob Smith', 'Seattle', '2025-02-10', 'standard');

INSERT INTO orders (customer_id, restaurant_id, driver_id, status, subtotal_cents, delivery_fee_cents, total_cents, ordered_at, delivered_at) VALUES
    (1, 1, NULL, 'delivered', 2250, 399, 2649, '2026-10-01 18:15:00', '2026-10-01 18:48:00'),
    (2, 3, NULL, 'delivered', 3300, 299, 3599, '2026-10-02 19:05:00', '2026-10-02 19:35:00'),
    (1, 2, NULL, 'cancelled', 1400, 399, 1799, '2026-10-04 20:00:00', NULL);
"""


@pytest.fixture()
def analytics_db(tmp_path: Path) -> AnalyticsDatabase:
    db_path = tmp_path / "analytics.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_SQLITE_SEED_SQL)
    conn.close()

    engine = create_readonly_engine(f"sqlite:///{db_path}")
    return AnalyticsDatabase(engine)


@pytest.fixture()
def audit_store(tmp_path: Path) -> AuditStore:
    audit_path = tmp_path / "audit.db"
    return AuditStore.from_url(f"sqlite:///{audit_path}")


@pytest.fixture()
def client(analytics_db: AnalyticsDatabase, audit_store: AuditStore) -> TestClient:
    settings = Settings(
        llm_provider="mock",
        llm_model="mock-sql-v1",
        max_rows=100,
    )
    structured_llm = build_structured_llm(settings)
    generator = NL2SQLGenerator(structured_llm, model_name=settings.llm_model)
    app = create_app(
        settings=settings,
        analytics_db=analytics_db,
        audit_store=audit_store,
        nl2sql=generator,
    )
    with TestClient(app) as test_client:
        yield test_client
