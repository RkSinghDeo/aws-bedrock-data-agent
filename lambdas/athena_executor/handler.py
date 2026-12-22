"""
Athena Executor — Bedrock Agent action group Lambda.

Receives a natural-language SQL intent from Amazon Bedrock Agent,
executes it against the data lakehouse via Athena, and returns
structured results the agent can embed in its final response.
"""

import json
import os
import re
import time

import boto3

athena = boto3.client("athena")
s3 = boto3.client("s3")

ATHENA_WORKGROUP = os.environ.get("ATHENA_WORKGROUP", "primary")
RESULTS_BUCKET = os.environ["RESULTS_BUCKET"]
RESULTS_PREFIX = "agent-query-results/"
DATABASE = os.environ.get("ATHENA_DATABASE", "gold")
POLL_INTERVAL = 2  # seconds between status checks
MAX_WAIT = 120  # seconds


def _start_query(sql: str) -> str:
    resp = athena.start_query_execution(
        QueryString=sql,
        QueryExecutionContext={"Database": DATABASE},
        ResultConfiguration={
            "OutputLocation": f"s3://{RESULTS_BUCKET}/{RESULTS_PREFIX}"
        },
        WorkGroup=ATHENA_WORKGROUP,
    )
    return resp["QueryExecutionId"]


def _wait_for_query(execution_id: str) -> str:
    elapsed = 0
    while elapsed < MAX_WAIT:
        resp = athena.get_query_execution(QueryExecutionId=execution_id)
        state = resp["QueryExecution"]["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return state
        time.sleep(POLL_INTERVAL)
        elapsed += POLL_INTERVAL
    return "TIMEOUT"


def _fetch_results(execution_id: str, max_rows: int = 50) -> list[dict]:
    resp = athena.get_query_results(
        QueryExecutionId=execution_id,
        MaxResults=max_rows + 1,  # +1 for header row
    )
    rows = resp["ResultSet"]["Rows"]
    if not rows:
        return []
    headers = [c.get("VarCharValue", "") for c in rows[0]["Data"]]
    results = []
    for row in rows[1:]:
        values = [c.get("VarCharValue", "") for c in row["Data"]]
        results.append(dict(zip(headers, values)))
    return results


_FORBIDDEN = re.compile(
    r"\b(DROP|DELETE|INSERT|UPDATE|CREATE|ALTER|TRUNCATE|MERGE|GRANT|UNLOAD)\b"
)
_ALLOWED_FIRST_WORDS = ("SELECT", "WITH", "SHOW", "DESCRIBE")

# Tables nobody should reach through the agent. "_" counts as a word character
# for \b, so r"\bpii\b" would miss "pii_customers". These lookarounds only treat
# letters and digits as part of the word.
_RESTRICTED = re.compile(
    r"(?<![a-z0-9])(pii|raw_credentials|payment_tokens)(?![a-z0-9])", re.IGNORECASE
)
_TABLE_NAME = re.compile(r"[A-Za-z0-9_]+")


def _validate_sql(sql: str) -> str | None:
    """Allow one read-only statement; return an error message or None.

    The old check only looked for a keyword after a space, so
    "SELECT 1;DROP TABLE x" or a DROP after a newline got through.
    """
    statement = sql.strip().rstrip(";").strip()
    if not statement:
        return "Empty statement"
    if ";" in statement:
        return "Only one statement per query is allowed"
    upper = statement.upper()
    if not upper.startswith(_ALLOWED_FIRST_WORDS):
        return "Only SELECT, WITH, SHOW and DESCRIBE queries are allowed"
    match = _FORBIDDEN.search(upper)
    if match:
        return f"Statement contains forbidden keyword: {match.group(1)}"
    if _RESTRICTED.search(statement):
        return "This query touches a restricted table"
    return None


def _validate_table_name(table: str) -> str | None:
    """Check the name before it goes into a DESCRIBE statement."""
    if not _TABLE_NAME.fullmatch(table):
        return "Invalid table name"
    if _RESTRICTED.search(table):
        return "This table is restricted"
    return None


def handler(event: dict, context: object) -> dict:
    """
    Bedrock Agent action group Lambda handler.

    Supported actions:
    - run_sql_query: execute a SELECT query and return results
    - list_tables: list available tables in the gold database
    - describe_table: return column names and types for a table
    """
    action_group = event.get("actionGroup", "")
    api_path = event.get("apiPath", "")
    parameters = {p["name"]: p["value"] for p in event.get("parameters", [])}
    request_body = event.get("requestBody", {})

    print(f"Action group: {action_group}, API path: {api_path}")
    print(f"Parameters: {parameters}")

    try:
        if api_path == "/run_sql_query":
            sql = (
                parameters.get("sql")
                or request_body.get("content", {})
                .get("application/json", {})
                .get("properties", {})
                .get("sql", {})
                .get("value", "")
            )
            if not sql:
                raise ValueError("Missing required parameter: sql")

            error = _validate_sql(sql)
            if error:
                raise ValueError(error)

            execution_id = _start_query(sql)
            state = _wait_for_query(execution_id)

            if state != "SUCCEEDED":
                raise RuntimeError(f"Query {state}: execution_id={execution_id}")

            rows = _fetch_results(execution_id)
            response_body = {
                "query": sql,
                "row_count": len(rows),
                "results": rows,
            }

        elif api_path == "/list_tables":
            execution_id = _start_query(f"SHOW TABLES IN {DATABASE}")
            _wait_for_query(execution_id)
            rows = _fetch_results(execution_id, max_rows=100)
            tables = [list(r.values())[0] for r in rows if r]
            tables = [t for t in tables if not _RESTRICTED.search(t)]
            response_body = {"database": DATABASE, "tables": tables}

        elif api_path == "/describe_table":
            table = parameters.get("table_name", "")
            if not table:
                raise ValueError("Missing required parameter: table_name")
            error = _validate_table_name(table)
            if error:
                raise ValueError(error)
            execution_id = _start_query(f"DESCRIBE {DATABASE}.{table}")
            _wait_for_query(execution_id)
            rows = _fetch_results(execution_id, max_rows=200)
            response_body = {"table": table, "columns": rows}

        else:
            raise ValueError(f"Unknown API path: {api_path}")

    except Exception as exc:
        print(f"Error: {exc}")
        return {
            "messageVersion": "1.0",
            "response": {
                "actionGroup": action_group,
                "apiPath": api_path,
                "httpMethod": event.get("httpMethod", "POST"),
                "httpStatusCode": 400,
                "responseBody": {
                    "application/json": {
                        "body": json.dumps({"error": str(exc)})
                    }
                },
            },
        }

    return {
        "messageVersion": "1.0",
        "response": {
            "actionGroup": action_group,
            "apiPath": api_path,
            "httpMethod": event.get("httpMethod", "POST"),
            "httpStatusCode": 200,
            "responseBody": {
                "application/json": {
                    "body": json.dumps(response_body)
                }
            },
        },
    }
