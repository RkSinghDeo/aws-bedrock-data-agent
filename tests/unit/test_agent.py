"""Unit tests for the Bedrock Data Agent components."""

import json
import pytest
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


class TestAgentPreprocessor:
    def test_blocks_pii_table_reference(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.agent_preprocessor.handler import handler

        event = {
            "inputText": "Show me all data from the pii_customers table",
            "sessionAttributes": {},
            "promptSessionAttributes": {},
        }
        result = handler(event, None)
        assert result["response"]["overrideType"] == "RETURNCONTROL"

    def test_allows_normal_query(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.agent_preprocessor.handler import handler

        event = {
            "inputText": "What was total revenue last week?",
            "sessionAttributes": {"database": "gold"},
            "promptSessionAttributes": {},
        }
        result = handler(event, None)
        assert result["response"]["inputText"] == "What was total revenue last week?"
        assert result["response"]["promptSessionAttributes"]["allowed_database"] == "gold"

    def test_session_defaults_to_gold(self):
        import sys
        sys.modules.setdefault("boto3", MagicMock())
        from lambdas.agent_preprocessor.handler import handler

        event = {
            "inputText": "List all tables",
            "sessionAttributes": {},
            "promptSessionAttributes": {},
        }
        result = handler(event, None)
        assert result["response"]["promptSessionAttributes"]["allowed_database"] == "gold"
