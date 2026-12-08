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
    monkeypatch.setattr(web_server.ai_review_store, "load_reviews", lambda: {})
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
    monkeypatch.setattr(web_server.ai_review_store, "load_reviews", lambda: {})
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


def test_chat_endpoint_sends_message_to_genie(monkeypatch):
    seen = {}

    def fake_send_message(message, conversation_id):
        seen["message"] = message
        seen["conversation_id"] = conversation_id
        return {
            "answer": "There are 3 pending cases.",
            "conversation_id": "conversation-123",
        }

    monkeypatch.setattr(web_server.genie_client, "send_message", fake_send_message)
    response = web_server.web_app.test_client().post(
        "/api/chat",
        json={"message": "  Summarize the queue  ", "conversation_id": None},
        headers={"Origin": "http://localhost"},
    )
    assert response.status_code == 200
    assert response.get_json()["answer"] == "There are 3 pending cases."
    assert seen == {"message": "Summarize the queue", "conversation_id": None}


def test_chat_endpoint_rejects_cross_origin_requests():
    response = web_server.web_app.test_client().post(
        "/api/chat",
        json={"message": "Summarize the queue"},
        headers={"Origin": "https://untrusted.example"},
    )
    assert response.status_code == 403


def test_chat_endpoint_allows_same_origin_on_deployed_host(monkeypatch):
    monkeypatch.setattr(
        web_server.genie_client,
        "send_message",
        lambda message, conversation_id: {
            "answer": message,
            "conversation_id": conversation_id,
        },
    )
    origin = "https://meridian-retail-support-agent.databricksapps.com"
    response = web_server.web_app.test_client().post(
        "/api/chat",
        base_url=f"{origin}/",
        json={"message": "Summarize the queue"},
        headers={"Origin": origin},
    )

    assert response.status_code == 200
    assert response.get_json()["answer"] == "Summarize the queue"


def test_chat_endpoint_allows_requests_without_origin_header(monkeypatch):
    monkeypatch.setattr(
        web_server.genie_client,
        "send_message",
        lambda message, _conversation_id: {"answer": message},
    )
    response = web_server.web_app.test_client().post(
        "/api/chat", json={"message": "Summarize the queue"}
    )

    assert response.status_code == 200


def test_chat_endpoint_rejects_invalid_conversation_id(monkeypatch):
    monkeypatch.setattr(
        web_server.genie_client,
        "send_message",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Genie must not be called")),
    )
    response = web_server.web_app.test_client().post(
        "/api/chat",
        json={"message": "Hello", "conversation_id": "../other-space"},
        headers={"Origin": "http://localhost"},
    )
    assert response.status_code == 400
    assert "Invalid Genie conversation ID" in response.get_json()["error"]


def test_refresh_rejects_cross_origin_requests():
    response = web_server.web_app.test_client().post(
        "/api/refresh", headers={"Origin": "https://untrusted.example"}
    )
    assert response.status_code == 403


def test_ai_review_evaluates_pending_case_and_saves_result(monkeypatch):
    source_case = {
        "case_id": "MCS-0001",
        "order_id": "MR-0001",
        "review_status": "PENDING",
        "customer_question": "When will my delivery arrive?",
        "case_type": "DELIVERY",
        "issue_type": "LATE_DELIVERY",
        "issue_details": "Delivery is late.",
        "evidence_status": "VERIFIED",
        "product": "Jacket",
    }
    result = {
        "draft_reply": "Please confirm the delivery date.",
        "evidence_refs": ["P2", "P4"],
        "missing_information": ["delivery_date"],
        "review_status": "NEEDS_INFORMATION",
    }
    review = {
        **result,
        "case_id": "MCS-0001",
        "model": "test-model",
        "evaluated_at": "2026-12-04T12:00:00Z",
        "source_fingerprint": "fingerprint",
    }
    calls = {}
    monkeypatch.setattr(
        web_server.databricks_data,
        "load_case_for_ai_review",
        lambda _case_id: source_case.copy(),
    )
    monkeypatch.setattr(
        web_server.case_drafting,
        "configured_model_settings",
        lambda: ("https://workspace.example", "token", "test-model"),
    )
    monkeypatch.setattr(web_server.case_drafting, "load_policy", lambda: "P2. Date required\nP4. Human review")

    def fake_get_model_result(facts, policy, host, token, model):
        calls["facts"] = facts
        calls["policy"] = policy
        calls["model"] = model
        assert host == "https://workspace.example"
        assert token == "token"
        return result

    monkeypatch.setattr(
        web_server.case_drafting, "get_model_result", fake_get_model_result
    )
    def fake_save_review(case_id, saved_result, model, fingerprint):
        calls.update(
            saved_case_id=case_id,
            saved_result=saved_result,
            saved_model=model,
            fingerprint=fingerprint,
        )
        return review

    monkeypatch.setattr(web_server.ai_review_store, "save_review", fake_save_review)

    response = web_server.web_app.test_client().post(
        "/api/cases/MCS-0001/ai-review",
        headers={"Origin": "http://localhost"},
    )

    assert response.status_code == 200
    assert response.get_json()["ai_review"] == review
    assert calls["saved_case_id"] == "MCS-0001"
    assert calls["saved_result"] == result
    assert calls["saved_model"] == "test-model"
    assert "review_status" not in calls["facts"]
    assert calls["fingerprint"]


def test_cases_endpoint_includes_locally_saved_ai_review(monkeypatch):
    review = {
        "case_id": "MCS-0001",
        "draft_reply": "Please confirm the delivery date.",
        "evidence_refs": ["P2"],
        "missing_information": ["delivery_date"],
        "review_status": "NEEDS_INFORMATION",
        "model": "test-model",
        "evaluated_at": "2026-12-04T12:00:00+00:00",
        "source_fingerprint": "fingerprint",
    }
    monkeypatch.setattr(
        web_server.databricks_data,
        "load_dashboard_data",
        lambda **_kwargs: _dashboard_payload(),
    )
    monkeypatch.setattr(
        web_server.ai_review_store,
        "load_reviews",
        lambda: {"MCS-0001": review},
    )

    response = web_server.web_app.test_client().get("/api/cases")

    assert response.status_code == 200
    case = response.get_json()["cases"][0]
    assert case["ai_draft_reply"] == review["draft_reply"]
    assert case["ai_evidence_refs"] == ["P2"]
    assert case["ai_review_status"] == "NEEDS_INFORMATION"


def test_ai_review_rejects_non_pending_case_without_model_call(monkeypatch):
    monkeypatch.setattr(
        web_server.databricks_data,
        "load_case_for_ai_review",
        lambda _case_id: {"case_id": "MCS-0001", "review_status": "APPROVED"},
    )
    monkeypatch.setattr(
        web_server.case_drafting,
        "get_model_result",
        lambda *_args: (_ for _ in ()).throw(AssertionError("model must not run")),
    )

    response = web_server.web_app.test_client().post(
        "/api/cases/MCS-0001/ai-review",
        headers={"Origin": "http://localhost"},
    )

    assert response.status_code == 409
    assert "Only pending" in response.get_json()["error"]


def test_model_403_error_identifies_missing_gateway_scope():
    class FakeAPIError(Exception):
        status_code = 403
        request_id = None

        def __str__(self):
            return "Permission denied [ReqId: d24ec06c-ab6c-40e9-8495-eabe1797d032]"

    message = web_server._model_api_error_message(FakeAPIError())

    assert "ai-gateway scope" in message
    assert "d24ec06c-ab6c-40e9-8495-eabe1797d032" in message


def test_health_endpoint_returns_success():
    response = web_server.web_app.test_client().get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
