import genie_client


def test_send_message_starts_agent_conversation(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        genie_client.app,
        "configured_model_settings",
        lambda: ("https://workspace.example", "secret-token", "unused-model"),
    )
    monkeypatch.setattr(genie_client, "_space_id", lambda: "agent-1")

    def fake_request(host, token, agent_id, payload):
        seen.update(host=host, token=token, agent_id=agent_id, payload=payload)
        return {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "conversation_id": "conversation-1",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {"type": "output_text", "text": "There are 3 pending cases."}
                        ],
                    }
                ],
            },
        }

    monkeypatch.setattr(genie_client, "_request_agent_response", fake_request)

    result = genie_client.send_message("How many cases are pending?")

    assert result == {
        "answer": "There are 3 pending cases.",
        "conversation_id": "conversation-1",
    }
    assert seen == {
        "host": "https://workspace.example",
        "token": "secret-token",
        "agent_id": "agent-1",
        "payload": {
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "How many cases are pending?",
                        }
                    ],
                }
            ]
        },
    }


def test_send_message_continues_agent_conversation(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        genie_client.app,
        "configured_model_settings",
        lambda: ("https://workspace.example", "secret-token", "unused-model"),
    )
    monkeypatch.setattr(genie_client, "_space_id", lambda: "agent-1")

    def fake_request(_host, _token, _agent_id, payload):
        seen.update(payload=payload)
        return {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "conversation_id": "conversation-1",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {"type": "output_text", "text": "Current queue summary."}
                        ],
                    }
                ],
            },
        }

    monkeypatch.setattr(genie_client, "_request_agent_response", fake_request)

    result = genie_client.send_message("And by case type?", "conversation-1")

    assert result["answer"] == "Current queue summary."
    assert result["conversation_id"] == "conversation-1"
    assert seen["payload"]["conversation_id"] == "conversation-1"


def test_send_message_uses_query_output_when_agent_has_no_report(monkeypatch):
    monkeypatch.setattr(
        genie_client.app,
        "configured_model_settings",
        lambda: ("https://workspace.example", "secret-token", "unused-model"),
    )
    monkeypatch.setattr(genie_client, "_space_id", lambda: "agent-1")
    monkeypatch.setattr(
        genie_client,
        "_request_agent_response",
        lambda *_args: {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "conversation_id": "conversation-1",
                "output": [
                    {
                        "type": "function_call_output",
                        "output": "Pending cases\n\n| count |\n| --- |\n| 3 |",
                    }
                ],
            },
        },
    )

    result = genie_client.send_message("How many cases are pending?")

    assert result["answer"] == "Pending cases\n\n| count |\n| --- |\n| 3 |"


def test_request_agent_response_parses_sse_stream(monkeypatch):
    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def __iter__(self):
            return iter(
                [
                    b"event: response.created\n",
                    b"data:\n",
                    b'{"type": "response.created", "response": {"status": "in_progress"}}\n',
                    b"\n",
                    b"event: response.completed\n",
                    b"data:\n",
                    b'{"type": "response.completed", "response": {"status": "completed",',
                    b'"conversation_id": "conversation-1", "output": []}}\n',
                    b"\n",
                ]
            )

    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["accept"] = request.get_header("Accept")
        seen["payload"] = request.data
        seen["timeout"] = timeout
        return FakeStream()

    monkeypatch.setattr(genie_client, "urlopen", fake_urlopen)

    result = genie_client._request_agent_response(
        "https://workspace.example",
        "secret-token",
        "agent-1",
        {"input": []},
    )

    assert result["type"] == "response.completed"
    assert seen["url"] == (
        "https://workspace.example/api/2.0/genie/agents/agent-1/responses"
    )
    assert seen["accept"] == "text/event-stream"
