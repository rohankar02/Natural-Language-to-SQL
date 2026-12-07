# Natural-Language-to-SQL Analytics Service

FastAPI service that translates natural-language analytics questions into validated, read-only PostgreSQL queries and logs every run for audit and evaluation.

## Stack

- **API**: FastAPI, Pydantic, Uvicorn
- **NL-to-SQL**: LangChain (`langchain-core`, `langchain-openai` with `with_structured_output` and a bounded retry loop on query errors)
- **SQL Safety**: `sqlglot` AST validation (blocks DDL/DML, dangerous functions, system schemas, and enforces `LIMIT`) + read-only DB connection
- **Database**: PostgreSQL (or local SQLite for quick testing) via SQLAlchemy
- **Audit & Evals**: `query_logs` table (SQLite or PostgreSQL) + `pytest`

## Setup

### Local (SQLite quickstart)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload
```

### PostgreSQL (Docker)

```bash
docker compose up -d
```

Update `.env` with `DATABASE_URL`, `READONLY_DATABASE_URL`, `LLM_PROVIDER=openai`, and `OPENAI_API_KEY`, then start the server:

```bash
uvicorn app.main:app --reload
```

## Endpoints

- `GET /health` — DB connectivity check
- `GET /schema` — introspected tables and DDL
- `POST /ask` — run a natural-language question (`{"question": "..."}`)
- `GET /logs` — recent `query_logs` entries and summary counts
- `POST /evals/run` — run the 24-query eval set in `evals/golden_queries.json`

## Tests

```bash
pytest -v
```
