"""Local JSON persistence for validated AI case reviews."""

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

FORMAT = "meridian-ai-review-results"
VERSION = 1
RESULTS_PATH = Path(__file__).with_name("ai_review_results.json")
_STORE_LOCK = Lock()


class AIReviewStoreError(RuntimeError):
    """A safe, user-facing local AI review storage error."""


def _validate_review(case_id: str, review: object) -> dict:
    if not isinstance(review, dict):
        raise AIReviewStoreError("AI review JSON contains an invalid review.")
    required = {
        "case_id",
        "draft_reply",
        "evidence_refs",
        "missing_information",
        "review_status",
        "model",
        "evaluated_at",
        "source_fingerprint",
    }
    if set(review) != required or review["case_id"] != case_id:
        raise AIReviewStoreError("AI review JSON contains an invalid review.")
    if any(
        not isinstance(review[key], str)
        for key in (
            "case_id",
            "draft_reply",
            "review_status",
            "model",
            "evaluated_at",
            "source_fingerprint",
        )
    ):
        raise AIReviewStoreError("AI review JSON contains an invalid review.")
    if any(
        type(review[key]) is not list
        or any(not isinstance(item, str) for item in review[key])
        for key in ("evidence_refs", "missing_information")
    ):
        raise AIReviewStoreError("AI review JSON contains invalid review arrays.")
    return review


def _read_reviews() -> dict[str, dict]:
    if not RESULTS_PATH.exists():
        return {}
    try:
        with RESULTS_PATH.open(encoding="utf-8") as results_file:
            document = json.load(results_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AIReviewStoreError(
            "Could not read ai_review_results.json; check that it is valid JSON."
        ) from exc
    if (
        not isinstance(document, dict)
        or document.get("format") != FORMAT
        or type(document.get("version")) is not int
        or document.get("version") != VERSION
        or not isinstance(document.get("reviews"), dict)
        or set(document) != {"format", "version", "reviews"}
    ):
        raise AIReviewStoreError(
            "ai_review_results.json has an unsupported format or version."
        )
    reviews = {}
    for case_id, review in document["reviews"].items():
        if not isinstance(case_id, str) or not re.fullmatch(
            r"[A-Za-z0-9._-]{1,120}", case_id
        ):
            raise AIReviewStoreError("AI review JSON contains an invalid case ID.")
        reviews[case_id] = _validate_review(case_id, review)
    return reviews


def load_reviews() -> dict[str, dict]:
    """Load all saved reviews keyed by case ID."""
    with _STORE_LOCK:
        return _read_reviews()


def load_review(case_id: str) -> dict | None:
    """Load one saved review."""
    return load_reviews().get(case_id)


def save_review(
    case_id: str,
    result: dict,
    model: str,
    source_fingerprint: str,
) -> dict:
    """Atomically save a validated review and return its stored representation."""
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", case_id):
        raise AIReviewStoreError("Invalid case ID for AI review storage.")
    review = _validate_review(
        case_id,
        {
            "case_id": case_id,
            "draft_reply": result["draft_reply"],
            "evidence_refs": result["evidence_refs"],
            "missing_information": result["missing_information"],
            "review_status": result["review_status"],
            "model": model,
            "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source_fingerprint": source_fingerprint,
        },
    )
    with _STORE_LOCK:
        reviews = _read_reviews()
        reviews[case_id] = review
        document = {"format": FORMAT, "version": VERSION, "reviews": reviews}
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=RESULTS_PATH.parent,
                prefix=f".{RESULTS_PATH.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump(document, temporary_file, ensure_ascii=False, indent=2)
                temporary_file.write("\n")
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            os.replace(temporary_path, RESULTS_PATH)
        except OSError as exc:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
            raise AIReviewStoreError(
                "Could not write ai_review_results.json."
            ) from exc
    return review
