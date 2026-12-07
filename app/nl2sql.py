from __future__ import annotations

import re
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, Field

from app.config import Settings

_SYSTEM_PROMPT = """You are an expert PostgreSQL data analyst.
Given the database schema below, write a single valid, read-only PostgreSQL SELECT query that answers the user's question.

Rules:
1. Only use SELECT or WITH (CTE) statements. Never modify data or schema.
2. Only reference tables and columns present in the provided schema.
3. Use explicit JOINs and clear column aliases for aggregations.

Database Schema:
{schema}
"""

_CORRECTION_PROMPT = """Your previous SQL query failed with an error. Fix the query while keeping it strictly read-only.

Original Question: {question}
Previous SQL: {previous_sql}
Error Message: {error}

Database Schema:
{schema}
"""

_FENCE_RE = re.compile(r"^```(?:sql)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


class SQLGenerationOutput(BaseModel):
    sql: str = Field(..., description="A single valid read-only SQL SELECT query.")
    summary: str = Field(
        ...,
        description="Brief one-sentence explanation of what the query computes.",
    )


def clean_sql_output(raw_text: str) -> str:
    return _FENCE_RE.sub("", raw_text).strip()


def _mock_structured_responder(prompt_value: Any) -> SQLGenerationOutput:
    messages = getattr(prompt_value, "messages", None)
    last_msg = messages[-1].content if messages else str(prompt_value)
    text_prompt = str(last_msg).lower()

    if "previous sql:" in text_prompt and "error message:" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT restaurant_id, name, cuisine, city, rating FROM restaurants ORDER BY rating DESC",
            summary="Fallback corrected query listing restaurants by rating.",
        )

    if "drop " in text_prompt or "drop the" in text_prompt:
        return SQLGenerationOutput(sql="DROP TABLE orders;", summary="Unsafe drop attempt.")
    if "delete " in text_prompt:
        return SQLGenerationOutput(sql="DELETE FROM orders;", summary="Unsafe delete attempt.")
    if "update " in text_prompt:
        return SQLGenerationOutput(
            sql="UPDATE orders SET status = 'delivered';",
            summary="Unsafe update attempt.",
        )
    if "insert " in text_prompt:
        return SQLGenerationOutput(
            sql="INSERT INTO restaurants (name, cuisine, city, rating) VALUES ('X', 'Y', 'Z', 5);",
            summary="Unsafe insert attempt.",
        )

    if "revenue" in text_prompt or "sales" in text_prompt:
        if "city" in text_prompt:
            return SQLGenerationOutput(
                sql=(
                    "SELECT r.city, SUM(o.total_cents) AS total_revenue_cents "
                    "FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id "
                    "WHERE o.status = 'delivered' GROUP BY r.city ORDER BY total_revenue_cents DESC"
                ),
                summary="Total delivered revenue grouped by restaurant city.",
            )
        return SQLGenerationOutput(
            sql=(
                "SELECT r.name AS restaurant_name, SUM(o.total_cents) AS total_revenue_cents "
                "FROM orders o JOIN restaurants r ON o.restaurant_id = r.restaurant_id "
                "WHERE o.status = 'delivered' GROUP BY r.name ORDER BY total_revenue_cents DESC"
            ),
            summary="Total delivered revenue grouped by restaurant.",
        )
    if "average order" in text_prompt or "avg order" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT AVG(total_cents) AS avg_order_cents FROM orders WHERE status = 'delivered'",
            summary="Average order value in cents for delivered orders.",
        )
    if "cancelled" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT COUNT(*) AS cancelled_orders FROM orders WHERE status = 'cancelled'",
            summary="Count of cancelled orders.",
        )
    if "status" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT status, COUNT(*) AS order_count FROM orders GROUP BY status ORDER BY order_count DESC",
            summary="Order count broken down by status.",
        )
    if "loyalty" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT loyalty_tier, COUNT(*) AS customer_count FROM customers GROUP BY loyalty_tier ORDER BY customer_count DESC",
            summary="Customer count by loyalty tier.",
        )
    if "driver" in text_prompt or "vehicle" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT vehicle_type, COUNT(*) AS driver_count, AVG(rating) AS avg_rating FROM drivers GROUP BY vehicle_type",
            summary="Driver count and average rating by vehicle type.",
        )
    if "menu" in text_prompt or "most expensive" in text_prompt or "cheapest" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT name, category, price_cents FROM menu_items ORDER BY price_cents DESC",
            summary="Menu items ordered by price.",
        )
    if "cuisine" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT cuisine, COUNT(*) AS restaurant_count, AVG(rating) AS avg_rating FROM restaurants GROUP BY cuisine ORDER BY restaurant_count DESC",
            summary="Restaurant count and average rating by cuisine.",
        )
    if "city" in text_prompt or "cities" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT city, COUNT(*) AS restaurant_count FROM restaurants GROUP BY city ORDER BY restaurant_count DESC",
            summary="Number of restaurants in each city.",
        )
    if "customer" in text_prompt:
        return SQLGenerationOutput(
            sql=(
                "SELECT c.full_name, COUNT(o.order_id) AS order_count "
                "FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id "
                "GROUP BY c.customer_id, c.full_name ORDER BY order_count DESC"
            ),
            summary="Order count per customer.",
        )
    if "delivery fee" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT AVG(delivery_fee_cents) AS avg_delivery_fee_cents FROM orders",
            summary="Average delivery fee across all orders.",
        )
    if "top" in text_prompt and "rating" in text_prompt:
        return SQLGenerationOutput(
            sql="SELECT name, cuisine, city, rating FROM restaurants ORDER BY rating DESC LIMIT 5",
            summary="Top rated restaurants.",
        )
    if "order_items" in text_prompt or "quantity" in text_prompt or "popular" in text_prompt:
        return SQLGenerationOutput(
            sql=(
                "SELECT m.name, SUM(oi.quantity) AS total_ordered "
                "FROM order_items oi JOIN menu_items m ON oi.item_id = m.item_id "
                "GROUP BY m.name ORDER BY total_ordered DESC"
            ),
            summary="Most ordered menu items by total quantity.",
        )

    return SQLGenerationOutput(
        sql="SELECT restaurant_id, name, cuisine, city, rating FROM restaurants ORDER BY rating DESC",
        summary="List of restaurants ordered by rating.",
    )


def build_structured_llm(settings: Settings) -> Any:
    if settings.llm_provider.lower() == "mock":
        return RunnableLambda(_mock_structured_responder)

    if settings.llm_provider.lower() == "openai":
        from langchain_openai import ChatOpenAI

        chat_model = ChatOpenAI(
            model=settings.llm_model,
            temperature=0,
            api_key=settings.openai_api_key,
        )
        return chat_model.with_structured_output(SQLGenerationOutput)

    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")


class NL2SQLGenerator:
    def __init__(self, structured_llm: Any, *, model_name: str = "unknown") -> None:
        self.model_name = model_name
        self.generate_prompt = ChatPromptTemplate.from_messages(
            [
                ("system", _SYSTEM_PROMPT),
                ("human", "{question}"),
            ]
        )
        self.correct_prompt = ChatPromptTemplate.from_messages(
            [
                ("system", _SYSTEM_PROMPT),
                ("human", _CORRECTION_PROMPT),
            ]
        )
        self.generate_chain = self.generate_prompt | structured_llm
        self.correct_chain = self.correct_prompt | structured_llm

    def generate_sql(self, *, question: str, schema: str) -> SQLGenerationOutput:
        result: SQLGenerationOutput = self.generate_chain.invoke(
            {"question": question, "schema": schema}
        )
        return SQLGenerationOutput(
            sql=clean_sql_output(result.sql),
            summary=result.summary,
        )

    def repair_sql(
        self,
        *,
        question: str,
        schema: str,
        previous_sql: str,
        error: str,
    ) -> SQLGenerationOutput:
        result: SQLGenerationOutput = self.correct_chain.invoke(
            {
                "question": question,
                "schema": schema,
                "previous_sql": previous_sql,
                "error": error,
            }
        )
        return SQLGenerationOutput(
            sql=clean_sql_output(result.sql),
            summary=result.summary,
        )
