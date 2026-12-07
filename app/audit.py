from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    create_engine,
    desc,
    func,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class QueryLog(Base):
    __tablename__ = "query_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    generated_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    validated_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_safe: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    safety_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    execution_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending"
    )
    execution_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    execution_time_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_model: Mapped[str] = mapped_column(String(120), nullable=False)
    eval_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    eval_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "question": self.question,
            "generated_sql": self.generated_sql,
            "validated_sql": self.validated_sql,
            "is_safe": self.is_safe,
            "safety_error": self.safety_error,
            "execution_status": self.execution_status,
            "execution_error": self.execution_error,
            "row_count": self.row_count,
            "retry_count": self.retry_count,
            "latency_ms": self.execution_time_ms,
            "execution_time_ms": self.execution_time_ms,
            "llm_model": self.llm_model,
            "eval_label": self.eval_label,
            "eval_notes": self.eval_notes,
        }


class AuditStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        Base.metadata.create_all(self.engine)

    @classmethod
    def from_url(cls, audit_database_url: str) -> AuditStore:
        connect_args = (
            {"check_same_thread": False}
            if audit_database_url.startswith("sqlite")
            else {}
        )
        engine = create_engine(
            audit_database_url,
            connect_args=connect_args,
            pool_pre_ping=True,
        )
        return cls(engine)

    def log_query(
        self,
        *,
        question: str,
        generated_sql: str | None,
        validated_sql: str | None,
        is_safe: bool,
        safety_error: str | None,
        execution_status: str,
        execution_error: str | None = None,
        row_count: int | None = None,
        retry_count: int = 0,
        execution_time_ms: float | None = None,
        llm_model: str,
        eval_label: str | None = None,
        eval_notes: str | None = None,
    ) -> dict[str, Any]:
        entry = QueryLog(
            question=question,
            generated_sql=generated_sql,
            validated_sql=validated_sql,
            is_safe=is_safe,
            safety_error=safety_error,
            execution_status=execution_status,
            execution_error=execution_error,
            row_count=row_count,
            retry_count=retry_count,
            execution_time_ms=execution_time_ms,
            llm_model=llm_model,
            eval_label=eval_label,
            eval_notes=eval_notes,
        )
        with Session(self.engine) as session:
            session.add(entry)
            session.commit()
            session.refresh(entry)
            return entry.to_dict()

    def list_logs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            stmt = select(QueryLog).order_by(desc(QueryLog.id)).limit(limit)
            rows = session.scalars(stmt).all()
            return [row.to_dict() for row in rows]

    def get_summary(self) -> dict[str, Any]:
        with Session(self.engine) as session:
            total = session.scalar(select(func.count(QueryLog.id))) or 0
            safe_count = (
                session.scalar(
                    select(func.count(QueryLog.id)).where(QueryLog.is_safe.is_(True))
                )
                or 0
            )
            blocked_count = (
                session.scalar(
                    select(func.count(QueryLog.id)).where(
                        QueryLog.execution_status == "blocked"
                    )
                )
                or 0
            )
            success_count = (
                session.scalar(
                    select(func.count(QueryLog.id)).where(
                        QueryLog.execution_status == "success"
                    )
                )
                or 0
            )
            return {
                "total_queries": total,
                "safe_queries": safe_count,
                "blocked_queries": blocked_count,
                "successful_executions": success_count,
            }
