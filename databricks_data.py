"""Databricks data access for the Meridian Retail case dashboard."""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from dotenv import dotenv_values

BASE_CATALOG = "meridian_retail_uc"
BASE_SCHEMA = "case_study"
MAX_PAGE_SIZE = 100
STATEMENT_TIMEOUT_SECONDS = 60


class DatabricksDataError(RuntimeError):
    """A safe, user-facing Databricks SQL API error."""


class CaseNotFoundError(RuntimeError):
    """A requested support case does not exist."""


def _setting(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        value = dotenv_values(".env", interpolate=False).get(name)
    return value or default


def _connection_settings() -> tuple[str, str, str, str, str]:
    host = _setting("APP_DATABRICKS_HOST")
    token = _setting("APP_DATABRICKS_TOKEN")
    warehouse_id = _setting("APP_DATABRICKS_SQL_WAREHOUSE_ID")
    catalog = _setting("APP_DATABRICKS_CATALOG", BASE_CATALOG)
    schema = _setting("APP_DATABRICKS_SCHEMA", BASE_SCHEMA)
    if not host or not token or not warehouse_id:
        raise DatabricksDataError(
            "Set APP_DATABRICKS_HOST, APP_DATABRICKS_TOKEN, and "
            "APP_DATABRICKS_SQL_WAREHOUSE_ID in .env."
        )
    if not host.startswith("https://"):
        raise DatabricksDataError("APP_DATABRICKS_HOST must use HTTPS.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", warehouse_id):
        raise DatabricksDataError("APP_DATABRICKS_SQL_WAREHOUSE_ID is invalid.")
    for identifier in (catalog, schema):
        if not identifier or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", identifier):
            raise DatabricksDataError("Databricks catalog or schema name is invalid.")
    return host.rstrip("/"), token, warehouse_id, catalog, schema


def _request_json(
    url: str, token: str, payload: dict | None = None
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            error_body = json.loads(exc.read().decode("utf-8"))
            message = error_body.get("message") or error_body.get("error_code")
        except (UnicodeDecodeError, json.JSONDecodeError):
            message = None
        detail = f": {message}" if message else ""
        raise DatabricksDataError(
            f"Databricks SQL request failed (HTTP {exc.code}){detail}"
        ) from exc
    except (URLError, TimeoutError) as exc:
        raise DatabricksDataError(
            "Could not connect to the Databricks SQL warehouse."
        ) from exc
    except json.JSONDecodeError as exc:
        raise DatabricksDataError("Databricks returned an invalid JSON response.") from exc


def _execute_statement(statement: str, parameters: list[dict] | None = None) -> list[dict]:
    host, token, warehouse_id, catalog, schema = _connection_settings()
    payload = {
        "warehouse_id": warehouse_id,
        "catalog": catalog,
        "schema": schema,
        "statement": statement,
        "wait_timeout": "10s",
        "on_wait_timeout": "CONTINUE",
        "format": "JSON_ARRAY",
    }
    if parameters:
        payload["parameters"] = parameters
    body = _request_json(
        f"{host}/api/2.0/sql/statements", token, payload=payload
    )
    statement_id = body.get("statement_id")
    status = body.get("status", {})
    state = status.get("state")
    deadline = time.monotonic() + STATEMENT_TIMEOUT_SECONDS
    while state in {"PENDING", "RUNNING"} and statement_id:
        if time.monotonic() >= deadline:
            raise DatabricksDataError("Databricks SQL query exceeded its time limit.")
        time.sleep(1)
        body = _request_json(
            f"{host}/api/2.0/sql/statements/{quote(statement_id, safe='')}", token
        )
        status = body.get("status", {})
        state = status.get("state")
    if state != "SUCCEEDED":
        error = status.get("error", {})
        message = error.get("message") or "The SQL statement did not succeed."
        raise DatabricksDataError(f"Databricks SQL query failed: {message}")

    column_names = [
        column["name"]
        for column in body.get("manifest", {}).get("schema", {}).get("columns", [])
    ]
    return [
        dict(zip(column_names, row))
        for row in body.get("result", {}).get("data_array", [])
    ]


def _table(name: str, catalog: str, schema: str) -> str:
    return f"`{catalog}`.`{schema}`.`{name}`"


def load_case_for_ai_review(case_id: str) -> dict:
    """Load one support case and its linked facts for a pending-case AI review."""
    _, _, _, catalog, schema = _connection_settings()
    support_cases = _table("support_cases", catalog, schema)
    issue_records = _table("issue_records", catalog, schema)
    orders = _table("orders", catalog, schema)
    rows = _execute_statement(
        f"""
        SELECT
            c.case_id, c.order_id, c.received_at, c.customer_question,
            c.case_type, c.review_status,
            i.issue_type, i.issue_details, i.reported_delivery_date,
            i.evidence_status, o.product, o.order_date, o.delivery_date,
            o.payment_status
        FROM {support_cases} c
        LEFT JOIN {issue_records} i ON i.case_id = c.case_id
        LEFT JOIN {orders} o ON o.order_id = c.order_id
        WHERE c.case_id = :case_id
        LIMIT 2
        """,
        [{"name": "case_id", "value": case_id, "type": "STRING"}],
    )
    if not rows:
        raise CaseNotFoundError(f"Case {case_id} was not found.")
    if len(rows) != 1:
        raise DatabricksDataError("Case facts are not unique for AI evaluation.")
    return rows[0]


def load_dashboard_data(
    *,
    limit: int = 50,
    offset: int = 0,
    search: str = "",
    review_status: str = "",
    case_type: str = "",
) -> dict:
    """Fetch one live case page, summary counts, table freshness, and active rules."""
    if not 1 <= limit <= MAX_PAGE_SIZE or offset < 0:
        raise ValueError("Invalid case page.")
    connection = _connection_settings()
    catalog, schema = connection[3], connection[4]

    support_cases = _table("support_cases", catalog, schema)
    issue_records = _table("issue_records", catalog, schema)
    orders = _table("orders", catalog, schema)
    human_reviews = _table("human_reviews", catalog, schema)
    validation_rules = _table("validation_rules", catalog, schema)

    filters = []
    parameters = [
        {"name": "limit", "value": str(limit), "type": "INT"},
        {"name": "offset", "value": str(offset), "type": "INT"},
    ]
    if search:
        filters.append(
            "("
            "LOWER(c.case_id) LIKE :search OR "
            "LOWER(COALESCE(c.order_id, '')) LIKE :search OR "
            "LOWER(COALESCE(c.customer_question, '')) LIKE :search OR "
            "LOWER(COALESCE(i.issue_type, '')) LIKE :search OR "
            "LOWER(COALESCE(i.issue_details, '')) LIKE :search OR "
            "LOWER(COALESCE(o.product, '')) LIKE :search"
            ")"
        )
        parameters.append(
            {"name": "search", "value": f"%{search.lower()}%", "type": "STRING"}
        )
    if review_status:
        filters.append("c.review_status = :review_status")
        parameters.append(
            {"name": "review_status", "value": review_status, "type": "STRING"}
        )
    if case_type:
        filters.append("c.case_type = :case_type")
        parameters.append(
            {"name": "case_type", "value": case_type, "type": "STRING"}
        )
    where_clause = " AND ".join(filters) if filters else "1 = 1"

    case_query = f"""
        WITH latest_review AS (
            SELECT
                review_id, case_id, triggered_rule_id, reviewer_role, decision,
                decision_reason, reviewed_at,
                ROW_NUMBER() OVER (
                    PARTITION BY case_id ORDER BY reviewed_at DESC, review_id DESC
                ) AS review_rank
            FROM {human_reviews}
        )
        SELECT
            c.case_id, c.order_id, c.received_at, c.customer_question,
            c.case_type, c.review_status, c.extract_generated_at AS case_extract_at,
            i.issue_type, i.issue_details, i.reported_delivery_date,
            i.evidence_status, i.extract_generated_at AS issue_extract_at,
            o.product, o.order_date, o.delivery_date, o.payment_status,
            o.extract_generated_at AS order_extract_at,
            r.review_id, r.triggered_rule_id, r.reviewer_role, r.decision,
            r.decision_reason, r.reviewed_at,
            COUNT(*) OVER() AS filtered_total
        FROM {support_cases} c
        LEFT JOIN {issue_records} i ON i.case_id = c.case_id
        LEFT JOIN {orders} o ON o.order_id = c.order_id
        LEFT JOIN latest_review r
            ON r.case_id = c.case_id AND r.review_rank = 1
        WHERE {where_clause}
        ORDER BY c.extract_generated_at DESC NULLS LAST,
                 c.received_at DESC NULLS LAST, c.case_id
        LIMIT :limit OFFSET :offset
    """
    rows = _execute_statement(case_query, parameters)
    filtered_total = int(rows[0].pop("filtered_total")) if rows else 0
    status_rows = _execute_statement(
        f"SELECT review_status, COUNT(*) AS case_count FROM {support_cases} "
        "GROUP BY review_status"
    )
    type_rows = _execute_statement(
        f"SELECT case_type, COUNT(*) AS case_count FROM {support_cases} "
        "GROUP BY case_type ORDER BY case_type"
    )
    freshness_rows = _execute_statement(
        f"""
        SELECT 'support_cases' AS source, MAX(extract_generated_at) AS latest_extract
        FROM {support_cases}
        UNION ALL
        SELECT 'issue_records', MAX(extract_generated_at) FROM {issue_records}
        UNION ALL
        SELECT 'orders', MAX(extract_generated_at) FROM {orders}
        UNION ALL
        SELECT 'human_reviews', MAX(extract_generated_at) FROM {human_reviews}
        """
    )
    rules = _execute_statement(
        f"""
        SELECT rule_id, applies_to_file, field_name, rule_type, condition_text,
               failure_route, reason, enabled
        FROM {validation_rules}
        WHERE enabled = TRUE
        ORDER BY rule_id
        """
    )

    latest_extract = max(
        (row["latest_extract"] for row in freshness_rows if row["latest_extract"]),
        default=None,
    )
    stale_sources = [
        row["source"]
        for row in freshness_rows
        if row["latest_extract"]
        and (
            datetime.now(timezone.utc)
            - datetime.fromisoformat(row["latest_extract"].replace("Z", "+00:00"))
        )
        > timedelta(hours=24)
    ]

    return {
        "cases": rows,
        "pagination": {
            "limit": limit,
            "offset": offset,
            "filtered_total": filtered_total,
        },
        "summary": {
            "total": sum(int(row["case_count"]) for row in status_rows),
            "review_statuses": {
                row["review_status"]: int(row["case_count"]) for row in status_rows
            },
            "case_types": [
                {
                    "case_type": row["case_type"],
                    "count": int(row["case_count"]),
                }
                for row in type_rows
            ],
        },
        "freshness": {
            "latest_extract": latest_extract,
            "stale": bool(stale_sources),
            "stale_sources": stale_sources,
        },
        "validation_rules": rules,
        "source": f"{catalog}.{schema}",
    }
