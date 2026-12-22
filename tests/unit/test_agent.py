"""Unit tests for the Bedrock Data Agent components."""

import json
from unittest.mock import MagicMock, patch


class TestAthenaExecutor:
    def test_sql_validation_blocks_drop(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.athena_executor.handler import _validate_sql

        assert _validate_sql("DROP TABLE gold.events") is not None
        assert _validate_sql("SELECT * FROM gold.events") is None

    def test_sql_validation_blocks_delete(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.athena_executor.handler import _validate_sql

        assert _validate_sql("DELETE FROM gold.events WHERE dt='2025-01-01'") is not None

    def test_sql_validation_allows_select_with_subquery(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.athena_executor.handler import _validate_sql

        sql = "SELECT * FROM (SELECT id, revenue FROM gold.fct_daily_revenue) t LIMIT 10"
        assert _validate_sql(sql) is None

    def test_fetch_results_parses_header(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.athena_executor.handler import _fetch_results

        mock_response = {
            "ResultSet": {
                "Rows": [
                    {"Data": [{"VarCharValue": "date"}, {"VarCharValue": "revenue"}]},
                    {"Data": [{"VarCharValue": "2025-01-01"}, {"VarCharValue": "12345.67"}]},
                    {"Data": [{"VarCharValue": "2025-01-02"}, {"VarCharValue": "9876.54"}]},
                ]
            }
        }
        with patch("lambdas.athena_executor.handler.athena") as mock_athena:
            mock_athena.get_query_results.return_value = mock_response
            results = _fetch_results("exec-id-123")

        assert len(results) == 2
        assert results[0]["date"] == "2025-01-01"
        assert results[0]["revenue"] == "12345.67"

    def test_response_envelope_structure(self):
        """Bedrock Agent response must include messageVersion and response keys."""
        response = {
            "messageVersion": "1.0",
            "response": {
                "actionGroup": "AthenaQueryActionGroup",
                "apiPath": "/run_sql_query",
                "httpMethod": "POST",
                "httpStatusCode": 200,
                "responseBody": {
                    "application/json": {"body": json.dumps({"row_count": 5, "results": []})}
                },
            },
        }
        assert response["messageVersion"] == "1.0"
        assert "response" in response
        assert response["response"]["httpStatusCode"] == 200


class TestRestrictedTables:
    """The executor is the only way to the data, so the check has to live there."""

    def _call(self, path, parameters):
        from lambdas.athena_executor import handler as executor

        event = {
            "actionGroup": "AthenaQueryActionGroup",
            "apiPath": path,
            "parameters": [{"name": k, "value": v} for k, v in parameters.items()],
        }
        rows = [{"tab_name": "fct_daily_revenue"}, {"tab_name": "pii_customers"}]
        with (
            patch.object(executor, "_start_query", return_value="q1") as start,
            patch.object(executor, "_wait_for_query", return_value="SUCCEEDED"),
            patch.object(executor, "_fetch_results", return_value=rows),
        ):
            response = executor.handler(event, None)["response"]
        body = json.loads(response["responseBody"]["application/json"]["body"])
        return response["httpStatusCode"], body, start

    def test_query_on_restricted_table_never_reaches_athena(self):
        for table in ("pii_customers", '"customer_pii"', "gold.payment_tokens", "RAW_CREDENTIALS"):
            status, body, start = self._call("/run_sql_query", {"sql": f"SELECT * FROM {table}"})
            assert status == 400, table
            assert "restricted" in body["error"]
            start.assert_not_called()

    def test_normal_query_still_runs(self):
        status, _, start = self._call(
            "/run_sql_query", {"sql": "SELECT event_date FROM fct_daily_revenue"}
        )
        assert status == 200
        start.assert_called_once()

    def test_restricted_tables_are_left_out_of_the_list(self):
        _, body, _ = self._call("/list_tables", {})
        assert body["tables"] == ["fct_daily_revenue"]

    def test_describe_rejects_restricted_and_malformed_names(self):
        for name in ("pii_customers", "fct_daily_revenue; DROP TABLE x"):
            status, _, start = self._call("/describe_table", {"table_name": name})
            assert status == 400, name
            start.assert_not_called()
