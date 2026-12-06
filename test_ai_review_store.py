import json

import pytest

import ai_review_store


def test_save_review_persists_json_and_replaces_same_case(tmp_path, monkeypatch):
    results_path = tmp_path / "ai_review_results.json"
    monkeypatch.setattr(ai_review_store, "RESULTS_PATH", results_path)
    result = {
        "draft_reply": "Please confirm the delivery date.",
        "evidence_refs": ["P2"],
        "missing_information": ["delivery_date"],
        "review_status": "NEEDS_INFORMATION",
    }

    saved = ai_review_store.save_review("MCS-1", result, "test-model", "fingerprint")
    updated = ai_review_store.save_review(
        "MCS-1",
        {**result, "draft_reply": "Updated draft."},
        "test-model",
        "fingerprint",
    )
    document = json.loads(results_path.read_text(encoding="utf-8"))

    assert saved["case_id"] == "MCS-1"
    assert ai_review_store.load_review("MCS-1") == updated
    assert document["format"] == ai_review_store.FORMAT
    assert document["version"] == ai_review_store.VERSION
    assert list(document["reviews"]) == ["MCS-1"]
    assert document["reviews"]["MCS-1"]["draft_reply"] == "Updated draft."
    assert list(tmp_path.iterdir()) == [results_path]


def test_save_review_does_not_overwrite_unrecognized_json(tmp_path, monkeypatch):
    results_path = tmp_path / "ai_review_results.json"
    results_path.write_text('{"format":"unknown"}', encoding="utf-8")
    monkeypatch.setattr(ai_review_store, "RESULTS_PATH", results_path)

    with pytest.raises(ai_review_store.AIReviewStoreError, match="unsupported format"):
        ai_review_store.save_review(
            "MCS-1",
            {
                "draft_reply": "Draft",
                "evidence_refs": [],
                "missing_information": [],
                "review_status": "NEEDS_INFORMATION",
            },
            "test-model",
            "fingerprint",
        )

    assert json.loads(results_path.read_text(encoding="utf-8")) == {
        "format": "unknown"
    }
