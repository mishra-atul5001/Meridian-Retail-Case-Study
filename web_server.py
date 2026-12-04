"""Local read-only dashboard backed by Meridian Retail Unity Catalog tables."""

import re
from datetime import datetime
from threading import Lock

from flask import Flask, jsonify, render_template, request

import databricks_data

web_app = Flask(__name__)
_refresh_lock = Lock()
_last_refreshed: str | None = None
PAGE_SIZE = 50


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
        return (
            databricks_data.load_dashboard_data(
                limit=PAGE_SIZE,
                offset=page * PAGE_SIZE,
                search=search,
                review_status=review_status,
                case_type=case_type,
            ),
            page,
            None,
        )
    except ValueError as exc:
        return None, None, str(exc)


@web_app.get("/")
def dashboard():
    return render_template("dashboard.html")


@web_app.get("/api/cases")
def get_cases():
    try:
        payload, page, error = _dashboard_data()
    except databricks_data.DatabricksDataError as exc:
        return jsonify({"error": str(exc)}), 502
    if error:
        return jsonify({"error": error}), 400
    payload["page"] = page
    payload["last_refreshed"] = _last_refreshed
    return jsonify(payload)


@web_app.post("/api/refresh")
def refresh_cases():
    global _last_refreshed
    request_host = request.host.split(":", 1)[0].strip("[]").lower()
    request_origin = request.headers.get("Origin")
    if (
        request_host not in {"127.0.0.1", "localhost"}
        or request_origin != request.host_url.rstrip("/")
    ):
        return (
            jsonify({"error": "Refresh requests must come from this local dashboard."}),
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
    return jsonify(payload)


@web_app.post("/api/chat")
def chat_not_configured():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("message"), str):
        return jsonify({"error": "A message is required."}), 400
    if not payload["message"].strip():
        return jsonify({"error": "A message is required."}), 400
    if len(payload["message"]) > 4000:
        return jsonify({"error": "Messages must be 4,000 characters or fewer."}), 413
    return (
        jsonify(
            {
                "error": (
                    "Chat is not connected yet. Choose the assistant model before "
                    "sending messages."
                )
            }
        ),
        503,
    )


if __name__ == "__main__":
    web_app.run(host="127.0.0.1", port=8000, debug=False, threaded=True)
