CREATE TABLE IF NOT EXISTS restaurants (
    restaurant_id SERIAL PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    cuisine VARCHAR(60) NOT NULL,
    city VARCHAR(60) NOT NULL,
    rating NUMERIC(2, 1) NOT NULL CHECK (rating >= 0 AND rating <= 5),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS menu_items (
    item_id SERIAL PRIMARY KEY,
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(restaurant_id),
    name VARCHAR(120) NOT NULL,
    category VARCHAR(60) NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    is_available BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id SERIAL PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    city VARCHAR(60) NOT NULL,
    signup_date DATE NOT NULL,
    loyalty_tier VARCHAR(20) NOT NULL DEFAULT 'standard'
);

CREATE TABLE IF NOT EXISTS drivers (
    driver_id SERIAL PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    vehicle_type VARCHAR(30) NOT NULL,
    city VARCHAR(60) NOT NULL,
    rating NUMERIC(2, 1) NOT NULL DEFAULT 5.0
);

CREATE TABLE IF NOT EXISTS orders (
    order_id SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    restaurant_id INTEGER NOT NULL REFERENCES restaurants(restaurant_id),
    driver_id INTEGER REFERENCES drivers(driver_id),
    status VARCHAR(30) NOT NULL,
    subtotal_cents INTEGER NOT NULL,
    delivery_fee_cents INTEGER NOT NULL,
    total_cents INTEGER NOT NULL,
    ordered_at TIMESTAMP NOT NULL,
    delivered_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS order_items (
    order_item_id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(order_id),
    item_id INTEGER NOT NULL REFERENCES menu_items(item_id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents > 0)
);

INSERT INTO restaurants (name, cuisine, city, rating, is_active) VALUES
    ('Spice Garden', 'Indian', 'San Francisco', 4.7, TRUE),
    ('Pasta Palace', 'Italian', 'San Francisco', 4.5, TRUE),
    ('Tokyo Ramen', 'Japanese', 'Seattle', 4.8, TRUE),
    ('Taco Fiesta', 'Mexican', 'Austin', 4.3, TRUE),
    ('Green Bowl', 'Healthy', 'Seattle', 4.6, TRUE);

INSERT INTO menu_items (restaurant_id, name, category, price_cents, is_available) VALUES
    (1, 'Butter Chicken', 'Main', 1800, TRUE),
    (1, 'Garlic Naan', 'Side', 450, TRUE),
    (2, 'Truffle Carbonara', 'Main', 2100, TRUE),
    (2, 'Tiramisu', 'Dessert', 900, TRUE),
    (3, 'Tonkotsu Ramen', 'Main', 1650, TRUE),
    (4, 'Carne Asada Tacos', 'Main', 1400, TRUE),
    (5, 'Harvest Quinoa Bowl', 'Main', 1550, TRUE);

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
    (1, 1, 1, 1800),
    (1, 2, 1, 450),
    (2, 5, 2, 1650),
    (3, 3, 1, 2100),
    (3, 4, 1, 900),
    (4, 6, 1, 1400),
    (5, 7, 1, 1550),
    (6, 3, 1, 2100);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'analytics_readonly') THEN
        CREATE ROLE analytics_readonly WITH LOGIN PASSWORD 'readonly_pass';
    END IF;
END
$$;

REVOKE ALL ON SCHEMA public FROM analytics_readonly;
GRANT USAGE ON SCHEMA public TO analytics_readonly;
GRANT SELECT ON restaurants, menu_items, customers, drivers, orders, order_items TO analytics_readonly;
ALTER ROLE analytics_readonly SET default_transaction_read_only = on;
ALTER ROLE analytics_readonly SET statement_timeout = '5000ms';
