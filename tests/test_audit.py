from app.audit import AuditStore


def test_audit_store_logs_and_summarizes(audit_store: AuditStore):
    row1 = audit_store.log_query(
        question="Total revenue by restaurant",
        generated_sql="SELECT * FROM orders",
        validated_sql="SELECT * FROM orders LIMIT 100",
        is_safe=True,
        safety_error=None,
        execution_status="success",
        row_count=2,
        execution_time_ms=1.5,
        llm_model="mock-sql-v1",
    )
    row2 = audit_store.log_query(
        question="Drop all tables",
        generated_sql="DROP TABLE orders;",
        validated_sql=None,
        is_safe=False,
        safety_error="Only SELECT queries are allowed; got Drop.",
        execution_status="blocked",
        llm_model="mock-sql-v1",
    )

    assert row1["id"] == 1
    assert row2["id"] == 2

    logs = audit_store.list_logs(limit=10)
    assert len(logs) == 2
    assert logs[0]["id"] == 2
    assert logs[1]["id"] == 1

    summary = audit_store.get_summary()
    assert summary == {
        "total_queries": 2,
        "safe_queries": 1,
        "blocked_queries": 1,
        "successful_executions": 1,
    }
