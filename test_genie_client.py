import genie_client


def test_send_message_starts_and_polls_genie_conversation(monkeypatch):
    requests = []
    responses = iter(
        [
            {
                "conversation": {"id": "conversation-1"},
                "message": {"id": "message-1", "status": "IN_PROGRESS"},
            },
            {
                "message": {
                    "id": "message-1",
                    "status": "COMPLETED",
                    "attachments": [{"text": {"content": "There are 3 pending cases."}}],
                }
            },
        ]
    )
    monkeypatch.setattr(
        genie_client.app,
        "configured_model_settings",
        lambda: ("https://workspace.example", "secret-token", "unused-model"),
    )
    monkeypatch.setattr(genie_client, "_space_id", lambda: "space-1")
    monkeypatch.setattr(genie_client, "POLL_INTERVAL_SECONDS", 0)

    def fake_request(host, token, method, path, payload=None):
        requests.append((host, token, method, path, payload))
        return next(responses)

    monkeypatch.setattr(genie_client, "_request_json", fake_request)

    result = genie_client.send_message("Summarize pending cases.")

    assert result == {
        "answer": "There are 3 pending cases.",
        "conversation_id": "conversation-1",
    }
    assert requests[0][2:] == (
        "POST",
        "/api/2.0/genie/spaces/space-1/start-conversation",
        {"content": "Summarize pending cases."},
    )
    assert requests[1][2:4] == (
        "GET",
        "/api/2.0/genie/spaces/space-1/conversations/conversation-1/messages/message-1",
    )


def test_send_message_continues_existing_conversation(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        genie_client.app,
        "configured_model_settings",
        lambda: ("https://workspace.example", "secret-token", "unused-model"),
    )

    def fake_request(_host, _token, method, path, payload=None):
        seen.update(method=method, path=path, payload=payload)
        return {
            "conversation_id": "conversation-1",
            "message": {
                "id": "message-2",
                "status": "COMPLETED",
                "attachments": [{"text": {"content": "Current queue summary."}}],
            },
        }

    monkeypatch.setattr(genie_client, "_request_json", fake_request)
    monkeypatch.setattr(genie_client, "_space_id", lambda: "space-1")

    result = genie_client.send_message("And by case type?", "conversation-1")

    assert result["answer"] == "Current queue summary."
    assert result["conversation_id"] == "conversation-1"
    assert seen == {
        "method": "POST",
        "path": "/api/2.0/genie/spaces/space-1/conversations/conversation-1/messages",
        "payload": {"content": "And by case type?"},
    }
