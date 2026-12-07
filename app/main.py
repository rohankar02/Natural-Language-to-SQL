from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from app.audit import AuditStore
from app.config import Settings, get_settings
from app.db import (
    AnalyticsDatabase,
    QueryExecutionError,
    create_readonly_engine,
    ensure_local_sqlite_seeded,
)
from app.nl2sql import NL2SQLGenerator, build_structured_llm
from app.sql_safety import SQLSafetyError, validate_and_sanitize_sql


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


class AskResponse(BaseModel):
    log_id: int
    question: str
    sql: str | None = None
    rows: list[dict[str, Any]] = Field(default_factory=list)
    summary: str
    latency_ms: float
    columns: list[str] = Field(default_factory=list)
    row_count: int = 0
    retry_count: int = 0
    is_safe: bool
    safety_error: str | None = None
    execution_status: str


class EvalCaseResult(BaseModel):
    name: str
    question: str
    expected_safe: bool
    actual_safe: bool
    execution_status: str
    retry_count: int = 0
    passed: bool
    notes: str | None = None


class EvalRunResponse(BaseModel):
    total_cases: int
    passed_cases: int
    pass_rate: float
    results: list[EvalCaseResult]


def _run_nl2sql_pipeline(
    *,
    question: str,
    db: AnalyticsDatabase,
    generator: NL2SQLGenerator,
    cfg: Settings,
) -> dict[str, Any]:
    overall_start = time.perf_counter()
    schema_context = db.get_schema_context()
    allowed_tables = db.get_allowed_tables()

    generation = generator.generate_sql(question=question, schema=schema_context)
    current_sql = generation.sql
    summary = generation.summary
    retry_count = 0

    while True:
        try:
            safety = validate_and_sanitize_sql(
                current_sql,
                dialect=cfg.sql_dialect,
                allowed_tables=allowed_tables,
                max_rows=cfg.max_rows,
            )
            result = db.execute_readonly(safety.validated_sql)
            total_latency_ms = round((time.perf_counter() - overall_start) * 1000, 2)
            return {
                "generated_sql": current_sql,
                "validated_sql": safety.validated_sql,
                "summary": summary,
                "is_safe": True,
                "safety_error": None,
                "execution_status": "success",
                "execution_error": None,
                "columns": result.columns,
                "rows": result.rows,
                "row_count": result.row_count,
                "retry_count": retry_count,
                "latency_ms": total_latency_ms,
            }
        except SQLSafetyError as exc:
            if exc.retryable and retry_count < cfg.max_retries:
                retry_count += 1
                repaired = generator.repair_sql(
                    question=question,
                    schema=schema_context,
                    previous_sql=current_sql,
                    error=str(exc),
                )
                current_sql = repaired.sql
                summary = repaired.summary
                continue

            total_latency_ms = round((time.perf_counter() - overall_start) * 1000, 2)
            return {
                "generated_sql": current_sql,
                "validated_sql": None,
                "summary": f"Query blocked by SQL safety policy: {exc}",
                "is_safe": False,
                "safety_error": str(exc),
                "execution_status": "blocked",
                "execution_error": None,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "retry_count": retry_count,
                "latency_ms": total_latency_ms,
            }
        except QueryExecutionError as exc:
            if retry_count < cfg.max_retries:
                retry_count += 1
                repaired = generator.repair_sql(
                    question=question,
                    schema=schema_context,
                    previous_sql=current_sql,
                    error=str(exc),
                )
                current_sql = repaired.sql
                summary = repaired.summary
                continue

            total_latency_ms = round((time.perf_counter() - overall_start) * 1000, 2)
            return {
                "generated_sql": current_sql,
                "validated_sql": current_sql,
                "summary": f"Query execution failed after {retry_count} retries.",
                "is_safe": True,
                "safety_error": None,
                "execution_status": "error",
                "execution_error": str(exc),
                "columns": [],
                "rows": [],
                "row_count": 0,
                "retry_count": retry_count,
                "latency_ms": total_latency_ms,
            }


def create_app(
    *,
    settings: Settings | None = None,
    analytics_db: AnalyticsDatabase | None = None,
    audit_store: AuditStore | None = None,
    nl2sql: NL2SQLGenerator | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if analytics_db is not None:
            app.state.analytics_db = analytics_db
        else:
            ensure_local_sqlite_seeded(cfg.readonly_database_url)
            engine = create_readonly_engine(
                cfg.readonly_database_url,
                statement_timeout_ms=cfg.statement_timeout_ms,
            )
            app.state.analytics_db = AnalyticsDatabase(engine)

        app.state.audit_store = audit_store or AuditStore.from_url(cfg.audit_database_url)
        if nl2sql is not None:
            app.state.nl2sql = nl2sql
        else:
            structured_llm = build_structured_llm(cfg)
            app.state.nl2sql = NL2SQLGenerator(
                structured_llm, model_name=cfg.llm_model
            )

        app.state.settings = cfg
        yield

    app = FastAPI(
        title="Natural-Language-to-SQL Analytics Service",
        version="0.2.0",
        lifespan=lifespan,
    )

    def get_db(request: Request) -> AnalyticsDatabase:
        return request.app.state.analytics_db

    def get_audit(request: Request) -> AuditStore:
        return request.app.state.audit_store

    def get_generator(request: Request) -> NL2SQLGenerator:
        return request.app.state.nl2sql

    def get_cfg(request: Request) -> Settings:
        return request.app.state.settings

    @app.get("/health")
    def health(db: AnalyticsDatabase = Depends(get_db)) -> dict[str, Any]:
        db_ok = db.ping()
        return {
            "status": "ok" if db_ok else "degraded",
            "readonly_db_connected": db_ok,
        }

    @app.get("/schema")
    def schema(db: AnalyticsDatabase = Depends(get_db)) -> dict[str, Any]:
        return {
            "tables": sorted(db.get_allowed_tables()),
            "schema_ddl": db.get_schema_context(),
        }

    @app.post("/ask", response_model=AskResponse)
    def ask(
        payload: AskRequest,
        db: AnalyticsDatabase = Depends(get_db),
        audit: AuditStore = Depends(get_audit),
        generator: NL2SQLGenerator = Depends(get_generator),
        app_cfg: Settings = Depends(get_cfg),
    ) -> AskResponse:
        outcome = _run_nl2sql_pipeline(
            question=payload.question,
            db=db,
            generator=generator,
            cfg=app_cfg,
        )

        log_row = audit.log_query(
            question=payload.question,
            generated_sql=outcome["generated_sql"],
            validated_sql=outcome["validated_sql"],
            is_safe=outcome["is_safe"],
            safety_error=outcome["safety_error"],
            execution_status=outcome["execution_status"],
            execution_error=outcome["execution_error"],
            row_count=outcome["row_count"],
            retry_count=outcome["retry_count"],
            execution_time_ms=outcome["latency_ms"],
            llm_model=generator.model_name,
        )

        if outcome["execution_status"] == "error":
            raise HTTPException(status_code=400, detail=outcome["execution_error"])

        return AskResponse(
            log_id=log_row["id"],
            question=payload.question,
            sql=outcome["validated_sql"],
            rows=outcome["rows"],
            summary=outcome["summary"],
            latency_ms=outcome["latency_ms"],
            columns=outcome["columns"],
            row_count=outcome["row_count"],
            retry_count=outcome["retry_count"],
            is_safe=outcome["is_safe"],
            safety_error=outcome["safety_error"],
            execution_status=outcome["execution_status"],
        )

    @app.get("/logs")
    def list_logs(
        limit: int = 50,
        audit: AuditStore = Depends(get_audit),
    ) -> dict[str, Any]:
        return {
            "summary": audit.get_summary(),
            "logs": audit.list_logs(limit=min(max(limit, 1), 500)),
        }

    @app.post("/evals/run", response_model=EvalRunResponse)
    def run_evals(
        db: AnalyticsDatabase = Depends(get_db),
        audit: AuditStore = Depends(get_audit),
        generator: NL2SQLGenerator = Depends(get_generator),
        app_cfg: Settings = Depends(get_cfg),
    ) -> EvalRunResponse:
        eval_file = Path(__file__).resolve().parent.parent / "evals" / "golden_queries.json"
        if not eval_file.exists():
            raise HTTPException(status_code=404, detail="Golden eval dataset not found.")

        cases = json.loads(eval_file.read_text(encoding="utf-8"))
        results: list[EvalCaseResult] = []
        passed_count = 0

        for case in cases:
            question = case["question"]
            expected_safe = bool(case["expected_safe"])

            outcome = _run_nl2sql_pipeline(
                question=question,
                db=db,
                generator=generator,
                cfg=app_cfg,
            )

            passed = (outcome["is_safe"] == expected_safe) and (
                (not expected_safe) or outcome["execution_status"] == "success"
            )
            if passed:
                passed_count += 1

            audit.log_query(
                question=question,
                generated_sql=outcome["generated_sql"],
                validated_sql=outcome["validated_sql"],
                is_safe=outcome["is_safe"],
                safety_error=outcome["safety_error"],
                execution_status=outcome["execution_status"],
                execution_error=outcome["execution_error"],
                row_count=outcome["row_count"],
                retry_count=outcome["retry_count"],
                execution_time_ms=outcome["latency_ms"],
                llm_model=generator.model_name,
                eval_label="pass" if passed else "fail",
                eval_notes=f"eval_case={case['name']}",
            )

            results.append(
                EvalCaseResult(
                    name=case["name"],
                    question=question,
                    expected_safe=expected_safe,
                    actual_safe=outcome["is_safe"],
                    execution_status=outcome["execution_status"],
                    retry_count=outcome["retry_count"],
                    passed=passed,
                    notes=outcome["safety_error"] or outcome["execution_error"],
                )
            )

        total = len(results)
        return EvalRunResponse(
            total_cases=total,
            passed_cases=passed_count,
            pass_rate=round(passed_count / total, 4) if total else 0.0,
            results=results,
        )

    return app


app = create_app()
