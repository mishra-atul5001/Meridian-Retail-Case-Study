from datetime import datetime, timezone

import databricks_data


def test_load_dashboard_data_uses_parameterized_filters_and_joined_tables(monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    calls = []

    monkeypatch.setattr(
        databricks_data,
        "_connection_settings",
        lambda: (
            "https://workspace.example",
            "test-token",
            "warehouse-id",
            "meridian_retail_uc",
            "case_study",
        ),
    )

    def fake_execute(statement, parameters=None):
        calls.append((statement, parameters or []))
        if "COUNT(*) OVER() AS filtered_total" in statement:
            assert "LEFT JOIN" in statement
            assert "human_reviews" in statement
            assert "ai_review_support_cases" not in statement
            assert "issue_records" in statement
            assert "orders" in statement
            return [{
                "case_id": "MCS-1",
                "review_status": "PENDING",
                "filtered_total": 7,
            }]
        if "SELECT review_status, COUNT(*) AS case_count" in statement:
            return [
                {"review_status": "PENDING", "case_count": 6},
                {"review_status": "APPROVED", "case_count": 3},
            ]
        if "SELECT case_type, COUNT(*) AS case_count" in statement:
            return [{"case_type": "RETURN", "case_count": 9}]
        if "'support_cases' AS source" in statement:
            return [
                {"source": "support_cases", "latest_extract": now},
                {"source": "issue_records", "latest_extract": now},
            ]
        if "FROM `meridian_retail_uc`.`case_study`.`validation_rules`" in statement:
            return [{"rule_id": "VR-001", "condition_text": "case ID required"}]
        raise AssertionError(f"Unexpected query: {statement}")

    monkeypatch.setattr(databricks_data, "_execute_statement", fake_execute)
    payload = databricks_data.load_dashboard_data(
        limit=10,
        offset=20,
        search="%' OR 1=1 --",
        review_status="PENDING",
        case_type="RETURN",
    )

    assert payload["pagination"] == {"limit": 10, "offset": 20, "filtered_total": 7}
    assert payload["summary"]["total"] == 9
    assert payload["summary"]["review_statuses"] == {"PENDING": 6, "APPROVED": 3}
    assert payload["source"] == "meridian_retail_uc.case_study"
    assert payload["freshness"]["stale"] is False
    assert payload["validation_rules"][0]["rule_id"] == "VR-001"
    case_query, params = calls[0]
    assert "1=1" not in case_query
    assert "%%' or 1=1 --%" == next(p["value"] for p in params if p["name"] == "search")
    assert {"name": "limit", "value": "10", "type": "INT"} in params
    assert {"name": "offset", "value": "20", "type": "INT"} in params
    assert len(calls) == 5


def test_load_dashboard_data_rejects_invalid_pagination():
    try:
        databricks_data.load_dashboard_data(limit=1000)
    except ValueError as exc:
        assert "Invalid case page" in str(exc)
    else:
        raise AssertionError("Invalid page size was accepted")
