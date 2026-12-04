import web_server


def _dashboard_payload():
    return {
        "cases": [
            {
                "case_id": "MCS-0001",
                "order_id": "MR-0001",
                "case_type": "RETURN",
                "review_status": "PENDING",
                "issue_type": "RETURN_REQUEST",
                "evidence_status": "VERIFIED",
                "product": "Jacket",
                "review_id": None,
            }
        ],
        "pagination": {"limit": 50, "offset": 0, "filtered_total": 1},
        "summary": {
            "total": 25000,
            "review_statuses": {"PENDING": 6251, "APPROVED": 13750, "REJECTED": 4999},
            "case_types": [{"case_type": "RETURN", "count": 5000}],
        },
        "freshness": {
            "latest_extract": "2026-09-18T11:45:00.000Z",
            "stale": True,
            "stale_sources": ["support_cases"],
        },
        "validation_rules": [],
        "source": "meridian_retail_uc.case_study",
    }


def test_cases_endpoint_returns_catalog_data_and_query_filters(monkeypatch):
    seen = {}

    def fake_load_dashboard_data(**kwargs):
        seen.update(kwargs)
        return _dashboard_payload()

    monkeypatch.setattr(web_server.databricks_data, "load_dashboard_data", fake_load_dashboard_data)
    response = web_server.web_app.test_client().get(
        "/api/cases?page=2&search=chair&review_status=PENDING&case_type=DAMAGE"
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["source"] == "meridian_retail_uc.case_study"
    assert payload["summary"]["total"] == 25000
    assert payload["cases"][0]["review_status"] == "PENDING"
    assert payload["page"] == 2
    assert seen == {
        "limit": 50,
        "offset": 100,
        "search": "chair",
        "review_status": "PENDING",
        "case_type": "DAMAGE",
    }


def test_refresh_requeries_catalog_and_reports_freshness(monkeypatch):
    calls = []

    def fake_load_dashboard_data(**kwargs):
        calls.append(kwargs)
        return _dashboard_payload()

    monkeypatch.setattr(web_server.databricks_data, "load_dashboard_data", fake_load_dashboard_data)
    response = web_server.web_app.test_client().post(
        "/api/refresh?page=0", headers={"Origin": "http://localhost"}
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["freshness"]["stale"] is True
    assert payload["last_refreshed"]
    assert len(calls) == 1


def test_invalid_filters_are_rejected_before_query(monkeypatch):
    monkeypatch.setattr(
        web_server.databricks_data,
        "load_dashboard_data",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("query should not run")),
    )
    response = web_server.web_app.test_client().get("/api/cases?review_status=BAD%20STATUS")
    assert response.status_code == 400
    assert "Invalid review status" in response.get_json()["error"]


def test_chat_endpoint_explicitly_reports_unconfigured_model():
    response = web_server.web_app.test_client().post(
        "/api/chat", json={"message": "Summarize the queue"}
    )
    assert response.status_code == 503
    assert "not connected yet" in response.get_json()["error"]


def test_refresh_rejects_cross_origin_requests():
    response = web_server.web_app.test_client().post(
        "/api/refresh", headers={"Origin": "https://untrusted.example"}
    )
    assert response.status_code == 403
