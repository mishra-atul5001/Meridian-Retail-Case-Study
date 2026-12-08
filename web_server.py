"""Local case dashboard backed by Meridian Retail Unity Catalog tables."""

import hashlib
import json
import logging
import os
import re
from datetime import datetime
from threading import Lock

import anthropic
from flask import Flask, jsonify, render_template, request

import app as case_drafting
import ai_review_store
import databricks_data
import genie_client

web_app = Flask(__name__)
_refresh_lock = Lock()
_ai_review_lock = Lock()
_last_refreshed: str | None = None
PAGE_SIZE = 50
logger = logging.getLogger(__name__)


class AIReviewError(RuntimeError):
    """A safe, user-facing AI review error."""


class AIReviewConflictError(RuntimeError):
    """The support case changed or is no longer eligible for AI evaluation."""


class AIReviewConfigurationError(RuntimeError):
    """The configured Databricks model credentials are missing."""


def _is_same_origin_request() -> bool:
    request_origin = request.headers.get("Origin")
    return request_origin is None or request_origin == request.host_url.rstrip("/")


def _ai_facts(case: dict) -> dict:
    fields = (
        "case_id",
        "order_id",
        "received_at",
        "customer_question",
        "case_type",
        "issue_type",
        "issue_details",
        "reported_delivery_date",
        "evidence_status",
        "product",
        "order_date",
        "delivery_date",
        "payment_status",
    )
    return {field: case.get(field) for field in fields}


def _fingerprint(facts: dict) -> str:
    source = json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _model_api_error_message(error: Exception) -> str:
    status = getattr(error, "status_code", None)
    request_id = getattr(error, "request_id", None)
    if not request_id:
        match = re.search(r"\[ReqId:\s*([A-Za-z0-9-]{8,64})\]", str(error))
        request_id = match.group(1) if match else None
    logger.warning(
        "Databricks model request failed (status=%s, request_id=%s)",
        status,
        request_id,
    )
    if status == 403:
        message = (
            "Databricks denied access to the model: the configured token is missing "
            "the required ai-gateway scope. Update APP_DATABRICKS_TOKEN with a token "
            "that has ai-gateway access and verify model permissions."
        )
    elif status is not None:
        message = (
            f"The Databricks model gateway returned HTTP {status}. "
            "Check the configured model and token permissions."
        )
    else:
        message = (
            "Could not connect to the Databricks model gateway. "
            "Check the workspace URL and network access."
        )
    if request_id:
        message += f" Request ID: {request_id}."
    return message


def _evaluate_case(case_id: str) -> dict:
    case = databricks_data.load_case_for_ai_review(case_id)
    if case.get("review_status") != "PENDING":
        raise AIReviewConflictError("Only pending support cases can be evaluated.")

    facts = _ai_facts(case)
    source_fingerprint = _fingerprint(facts)
    host, token, model = case_drafting.configured_model_settings()
    if not host or not token:
        raise AIReviewConfigurationError(
            "Configure APP_DATABRICKS_HOST and APP_DATABRICKS_TOKEN to evaluate cases."
        )

    policy = case_drafting.load_policy()
    try:
        result = case_drafting.get_model_result(
            facts, policy, host, token, model
        )
    except anthropic.APIError as exc:
        raise AIReviewError(_model_api_error_message(exc)) from exc
    except ValueError as exc:
        raise AIReviewError(
            f"The model returned an invalid review: {exc}"
        ) from exc

    current_case = databricks_data.load_case_for_ai_review(case_id)
    if current_case.get("review_status") != "PENDING":
        raise AIReviewConflictError(
            "The case is no longer pending; the AI result was not saved."
        )
    if _fingerprint(_ai_facts(current_case)) != source_fingerprint:
        raise AIReviewConflictError(
            "The case facts changed during evaluation; the AI result was not saved."
        )

    return ai_review_store.save_review(
        case_id, result, model, source_fingerprint
    )


def _attach_ai_reviews(payload: dict) -> None:
    reviews = ai_review_store.load_reviews()
    for case in payload["cases"]:
        review = reviews.get(case["case_id"])
        case.update(
            {
                "ai_draft_reply": review["draft_reply"] if review else None,
                "ai_evidence_refs": review["evidence_refs"] if review else [],
                "ai_missing_information": (
                    review["missing_information"] if review else []
                ),
                "ai_review_status": review["review_status"] if review else None,
                "ai_model": review["model"] if review else None,
                "ai_evaluated_at": review["evaluated_at"] if review else None,
                "ai_source_fingerprint": (
                    review["source_fingerprint"] if review else None
                ),
            }
        )


def _dashboard_data():
    try:
        page = int(request.args.get("page", "0"))
        if page < 0:
            raise ValueError("Page must be zero or greater.")
        search = request.args.get("search", "").strip()
        if len(search) > 120:
            raise ValueError("Search text must be 120 characters or fewer.")
        review_status = request.args.get("review_status", "").strip().upper()
        case_type = request.args.get("case_type", "").strip().upper()
        if review_status and not re.fullmatch(r"[A-Z_]{1,30}", review_status):
            raise ValueError("Invalid review status filter.")
        if case_type and not re.fullmatch(r"[A-Z_]{1,30}", case_type):
            raise ValueError("Invalid case type filter.")
        payload = databricks_data.load_dashboard_data(
            limit=PAGE_SIZE,
            offset=page * PAGE_SIZE,
            search=search,
            review_status=review_status,
            case_type=case_type,
        )
        _attach_ai_reviews(payload)
        return payload, page, None
    except ValueError as exc:
        return None, None, str(exc)


@web_app.get("/")
def dashboard():
    return render_template("dashboard.html")


@web_app.get("/health")
def health():
    return jsonify({"status": "ok"})


@web_app.get("/api/cases")
def get_cases():
    try:
        payload, page, error = _dashboard_data()
    except databricks_data.DatabricksDataError as exc:
        return jsonify({"error": str(exc)}), 502
    except ai_review_store.AIReviewStoreError as exc:
        return jsonify({"error": str(exc)}), 500
    if error:
        return jsonify({"error": error}), 400
    payload["page"] = page
    payload["last_refreshed"] = _last_refreshed
    return jsonify(payload)


@web_app.post("/api/refresh")
def refresh_cases():
    global _last_refreshed
    if not _is_same_origin_request():
        return (
            jsonify({"error": "Refresh requests must come from this dashboard."}),
            403,
        )
    try:
        with _refresh_lock:
            payload, page, error = _dashboard_data()
            if error:
                return jsonify({"error": error}), 400
            _last_refreshed = datetime.now().astimezone().isoformat(timespec="seconds")
            payload["page"] = page
            payload["last_refreshed"] = _last_refreshed
    except databricks_data.DatabricksDataError as exc:
        return jsonify({"error": str(exc)}), 502
    except ai_review_store.AIReviewStoreError as exc:
        return jsonify({"error": str(exc)}), 500
    return jsonify(payload)


@web_app.post("/api/cases/<case_id>/ai-review")
def evaluate_case(case_id: str):
    if not _is_same_origin_request():
        return (
            jsonify({"error": "AI review requests must come from this dashboard."}),
            403,
        )
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", case_id):
        return jsonify({"error": "Invalid case ID."}), 400
    try:
        with _ai_review_lock:
            review = _evaluate_case(case_id)
    except databricks_data.CaseNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except AIReviewConflictError as exc:
        return jsonify({"error": str(exc)}), 409
    except AIReviewConfigurationError as exc:
        return jsonify({"error": str(exc)}), 503
    except (
        AIReviewError,
        databricks_data.DatabricksDataError,
        ai_review_store.AIReviewStoreError,
    ) as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify({"case_id": case_id, "ai_review": review})


@web_app.post("/api/chat")
def chat():
    if not _is_same_origin_request():
        return (
            jsonify({"error": "Chat requests must come from this dashboard."}),
            403,
        )
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("message"), str):
        return jsonify({"error": "A message is required."}), 400
    message = payload["message"].strip()
    if not message:
        return jsonify({"error": "A message is required."}), 400
    if len(message) > 4000:
        return jsonify({"error": "Messages must be 4,000 characters or fewer."}), 413
    conversation_id = payload.get("conversation_id")
    if conversation_id is not None and (
        not isinstance(conversation_id, str)
        or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", conversation_id)
    ):
        return jsonify({"error": "Invalid Genie conversation ID."}), 400
    try:
        response = genie_client.send_message(message, conversation_id)
    except genie_client.GenieAPIError as exc:
        return jsonify({"error": str(exc)}), 502
    return jsonify(response)


if __name__ == "__main__":
    web_app.run(
        host="0.0.0.0",
        port=int(os.environ.get("DATABRICKS_APP_PORT", "8000")),
        debug=False,
        threaded=True,
    )
