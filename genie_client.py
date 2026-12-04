"""Minimal server-side client for the Databricks Genie conversation API."""

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from dotenv import dotenv_values

import app

DEFAULT_SPACE_ID = "01f1efee034c10e0b8139ed2b6dd56d4"
GENIE_API_PREFIX = "/api/2.0/genie/agents"
GENIE_TIMEOUT_SECONDS = 120
TERMINAL_RESPONSE_EVENTS = {
    "response.completed",
    "response.incomplete",
    "response.failed",
}


class GenieAPIError(RuntimeError):
    """A safe, user-facing Genie API error."""


def _space_id() -> str:
    space_id = os.environ.get("APP_DATABRICKS_GENIE_SPACE_ID")
    if space_id is None:
        settings = dotenv_values(app.BASE_DIR / ".env", interpolate=False)
        space_id = settings.get("APP_DATABRICKS_GENIE_SPACE_ID")
    space_id = space_id or DEFAULT_SPACE_ID
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", space_id):
        raise GenieAPIError("APP_DATABRICKS_GENIE_SPACE_ID is invalid.")
    return space_id


def _iter_sse_events(response):
    event_name = None
    data_lines = []

    def decode_event():
        if not data_lines:
            return None
        try:
            return json.loads("\n".join(data_lines))
        except json.JSONDecodeError as exc:
            raise GenieAPIError("Databricks returned an invalid Genie event.") from exc

    for raw_line in response:
        line = raw_line.decode("utf-8").rstrip("\r\n")
        if not line:
            event = decode_event()
            if event is not None:
                if isinstance(event, dict) and not event.get("type") and event_name:
                    event["type"] = event_name
                yield event
            event_name = None
            data_lines = []
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif data_lines:
            data_lines.append(line)

    event = decode_event()
    if event is not None:
        if isinstance(event, dict) and not event.get("type") and event_name:
            event["type"] = event_name
        yield event


def _request_agent_response(host: str, token: str, agent_id: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = Request(
        f"{host.rstrip('/')}{GENIE_API_PREFIX}/{quote(agent_id, safe='')}/responses",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=GENIE_TIMEOUT_SECONDS) as stream:
            for event in _iter_sse_events(stream):
                if isinstance(event, dict) and event.get("type") in TERMINAL_RESPONSE_EVENTS:
                    return event
        raise GenieAPIError("Genie ended the response stream without a final response.")
    except HTTPError as exc:
        try:
            error_body = json.loads(exc.read().decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            error_body = {}
        detail = str(error_body.get("message") or error_body.get("error_code") or "")
        request_id = (
            exc.headers.get("x-databricks-request-id")
            or exc.headers.get("x-request-id")
        )
        if not request_id:
            match = re.search(r"\[ReqId:\s*([A-Za-z0-9-]{8,64})\]", detail)
            request_id = match.group(1) if match else None
        if exc.code == 401:
            message = "Databricks rejected the configured token."
        elif exc.code == 403:
            message = "The token or principal lacks permission to query this Genie agent."
        elif exc.code == 404:
            message = "The Genie agent was not found or is not accessible to this token."
        else:
            message = f"Genie API request failed (HTTP {exc.code})."
        if request_id:
            message += f" Request ID: {request_id}."
        raise GenieAPIError(message) from exc
    except (URLError, TimeoutError) as exc:
        raise GenieAPIError("Could not connect to the Databricks Genie API.") from exc
    except UnicodeError as exc:
        raise GenieAPIError("Databricks returned an invalid Genie response stream.") from exc


def _agent_answer_text(response: dict) -> str:
    messages = []
    query_outputs = []
    for item in response.get("output", []):
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message" and item.get("role") == "assistant":
            content = item.get("content", [])
            if isinstance(content, list):
                messages.extend(
                    part["text"].strip()
                    for part in content
                    if isinstance(part, dict)
                    and part.get("type") == "output_text"
                    and isinstance(part.get("text"), str)
                    and part["text"].strip()
                )
        elif item.get("type") == "function_call_output":
            output = item.get("output")
            if isinstance(output, str) and output.strip():
                query_outputs.append(output.strip())
    return "\n\n".join(messages or query_outputs)


def send_message(message_text: str, conversation_id: str | None = None) -> dict:
    """Send a message to the configured Genie Agent and return its final response."""
    host, token, _ = app.configured_model_settings()
    if not host or not token:
        raise GenieAPIError(
            "Configure APP_DATABRICKS_HOST and APP_DATABRICKS_TOKEN in .env."
        )
    payload = {
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": message_text}],
            }
        ]
    }
    if conversation_id:
        payload["conversation_id"] = conversation_id
    event = _request_agent_response(host, token, _space_id(), payload)
    response = event.get("response")
    if not isinstance(response, dict):
        raise GenieAPIError("Genie did not return a final response object.")
    if event.get("type") == "response.failed" or response.get("status") == "failed":
        raise GenieAPIError("Genie could not complete the request.")

    conversation_id = response.get("conversation_id") or conversation_id
    if not isinstance(conversation_id, str):
        raise GenieAPIError("Genie did not return a conversation ID.")
    answer = _agent_answer_text(response)
    if not answer and response.get("status") == "incomplete":
        answer = "Genie is waiting for an approval or prompt response. Continue in Open Genie."
    if not answer:
        answer = "Genie completed the request but returned no text response."
    return {"answer": answer, "conversation_id": conversation_id}
