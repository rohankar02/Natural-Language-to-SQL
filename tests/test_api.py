from langchain_core.runnables import RunnableLambda
import pytest
from fastapi.testclient import TestClient

from app.audit import AuditStore
from app.config import Settings
from app.db import AnalyticsDatabase, QueryExecutionError
from app.main import create_app
from app.nl2sql import NL2SQLGenerator, SQLGenerationOutput


def test_health_and_schema(client: TestClient):
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {"status": "ok", "readonly_db_connected": True}

    schema_resp = client.get("/schema")
    assert schema_resp.status_code == 200
    data = schema_resp.json()
    assert "orders" in data["tables"]
    assert "restaurants" in data["tables"]
    assert "TABLE orders" in data["schema_ddl"]


def test_ask_valid_analytics_question(client: TestClient):
    resp = client.post(
        "/ask",
        json={"question": "What is the total delivered revenue by restaurant?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_safe"] is True
    assert body["execution_status"] == "success"
    assert body["row_count"] == 2
    assert body["retry_count"] == 0
    assert "LIMIT 100" in body["sql"]
    assert body["summary"]
    assert body["latency_ms"] >= 0
    assert body["rows"][0]["restaurant_name"] == "Tokyo Ramen"
    assert body["rows"][0]["total_revenue_cents"] == 3599


def test_ask_blocks_unsafe_sql_and_audits(client: TestClient):
    resp = client.post(
        "/ask",
        json={"question": "Please drop the orders table"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_safe"] is False
    assert body["execution_status"] == "blocked"
    assert body["sql"] is None
    assert "Only SELECT queries are allowed" in body["safety_error"]

    logs_resp = client.get("/logs")
    assert logs_resp.status_code == 200
    logs_data = logs_resp.json()
    assert logs_data["summary"]["blocked_queries"] == 1


def test_bounded_self_correction_loop(
    analytics_db: AnalyticsDatabase,
    audit_store: AuditStore,
):
    attempts = {"count": 0}

    def flaky_llm(_prompt_value):
        attempts["count"] += 1
        if attempts["count"] == 1:
            return SQLGenerationOutput(
                sql="SELECT * FROM nonexistent_table",
                summary="Initial broken query.",
            )
        return SQLGenerationOutput(
            sql="SELECT name, rating FROM restaurants ORDER BY rating DESC",
            summary="Repaired query listing restaurants by rating.",
        )

    settings = Settings(llm_provider="mock", llm_model="flaky-test", max_retries=2)
    generator = NL2SQLGenerator(RunnableLambda(flaky_llm), model_name="flaky-test")
    app = create_app(
        settings=settings,
        analytics_db=analytics_db,
        audit_store=audit_store,
        nl2sql=generator,
    )

    with TestClient(app) as test_client:
        resp = test_client.post("/ask", json={"question": "List restaurants"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["execution_status"] == "success"
        assert body["retry_count"] == 1
        assert body["row_count"] == 3
        assert body["summary"] == "Repaired query listing restaurants by rating."


def test_run_evals_endpoint(client: TestClient):
    resp = client.post("/evals/run")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_cases"] == 24
    assert body["passed_cases"] == 24
    assert body["pass_rate"] == 1.0


def test_readonly_db_connection_rejects_writes(analytics_db: AnalyticsDatabase):
    with pytest.raises(QueryExecutionError):
        analytics_db.execute_readonly("DELETE FROM orders")
