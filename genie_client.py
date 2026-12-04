"""Minimal server-side client for the Databricks Genie conversation API."""

import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from dotenv import dotenv_values

import app

DEFAULT_SPACE_ID = "01f1efee034c10e0b8139ed2b6dd56d4"
GENIE_API_PREFIX = "/api/2.0/genie/spaces"
GENIE_TIMEOUT_SECONDS = 120
POLL_INTERVAL_SECONDS = 1
PENDING_STATUSES = {"SUBMITTED", "IN_PROGRESS", "RUNNING"}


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


def _request_json(
    host: str, token: str, method: str, path: str, payload: dict | None = None
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(f"{host.rstrip('/')}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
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
        if exc.code == 403 and "genie" in detail.lower():
            message = "The configured token needs the Genie API scope."
        elif exc.code == 401:
            message = "Databricks rejected the configured token."
        elif exc.code == 404:
            message = "The Genie space was not found or is not accessible to this token."
        else:
            message = f"Genie API request failed (HTTP {exc.code})."
        if request_id:
            message += f" Request ID: {request_id}."
        raise GenieAPIError(message) from exc
    except (URLError, TimeoutError) as exc:
        raise GenieAPIError("Could not connect to the Databricks Genie API.") from exc
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GenieAPIError("Databricks returned an invalid Genie API response.") from exc


def _response_message(body: dict) -> dict:
    message = body.get("message")
    return message if isinstance(message, dict) else body


def _answer_text(message: dict) -> str:
    answers = []
    for attachment in message.get("attachments", []):
        if not isinstance(attachment, dict):
            continue
        text = attachment.get("text")
        content = text.get("content") if isinstance(text, dict) else text
        if isinstance(content, str) and content.strip():
            answers.append(content.strip())
    return "\n\n".join(answers)


def send_message(message_text: str, conversation_id: str | None = None) -> dict:
    """Send a message to the configured Genie space and wait for its response."""
    host, token, _ = app.configured_model_settings()
    if not host or not token:
        raise GenieAPIError(
            "Configure APP_DATABRICKS_HOST and APP_DATABRICKS_TOKEN in .env."
        )
    space_id = _space_id()
    space_path = f"{GENIE_API_PREFIX}/{quote(space_id, safe='')}"

    if conversation_id:
        conversation_path = (
            f"{space_path}/conversations/{quote(conversation_id, safe='')}"
        )
        body = _request_json(
            host,
            token,
            "POST",
            f"{conversation_path}/messages",
            {"content": message_text},
        )
    else:
        conversation_path = ""
        body = _request_json(
            host,
            token,
            "POST",
            f"{space_path}/start-conversation",
            {"content": message_text},
        )

    conversation = body.get("conversation")
    if isinstance(conversation, dict):
        conversation_id = conversation.get("id") or conversation.get("conversation_id")
    conversation_id = conversation_id or body.get("conversation_id")
    message = _response_message(body)
    message_id = message.get("id") or body.get("message_id")
    if not isinstance(conversation_id, str) or not isinstance(message_id, str):
        raise GenieAPIError("Genie did not return a conversation and message ID.")
    if not conversation_path:
        conversation_path = (
            f"{space_path}/conversations/{quote(conversation_id, safe='')}"
        )

    deadline = time.monotonic() + GENIE_TIMEOUT_SECONDS
    status = str(message.get("status", "")).upper()
    while status in PENDING_STATUSES:
        if time.monotonic() >= deadline:
            raise GenieAPIError(
                "Genie is still processing the request. Please try again shortly."
            )
        time.sleep(POLL_INTERVAL_SECONDS)
        body = _request_json(
            host,
            token,
            "GET",
            f"{conversation_path}/messages/{quote(message_id, safe='')}",
        )
        message = _response_message(body)
        status = str(message.get("status", "")).upper()

    if status in {"FAILED", "CANCELLED", "ERROR", "QUERY_RESULT_EXPIRED"}:
        raise GenieAPIError(f"Genie could not complete the request (status: {status}).")
    answer = _answer_text(message)
    if not answer:
        answer = (
            "Genie completed the request but returned no text summary. "
            "Use Open Genie to view the result."
        )
    return {"answer": answer, "conversation_id": conversation_id}
