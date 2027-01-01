"""Tests for the embedded pure-Python English + Manglish NLU intent model."""

import os
import time

from app import config
from services import nlu_model


def test_bundled_model_exists_and_is_compact():
    assert os.path.exists(config.ASSISTANT_MODEL_PATH)
    size_bytes = os.path.getsize(config.ASSISTANT_MODEL_PATH)
    assert size_bytes < 1024 * 1024  # strictly < 1 MB


def test_model_inference_speed_and_unseen_english_manglish_queries():
    nlu_model.reset_cache()
    # Warm cache
    nlu_model.predict_intent("hello")

    cases = [
        ("namaskaram", "greeting"),
        ("valare nanni", "thanks"),
        ("10th class overdue ethra und", "overdue"),
        ("overdue notice undakku class 9", "overdue_notice"),
        ("aarokke book thirichu thannilla", "pending"),
        ("nale due ulla books", "due_date_query"),
        ("innu edutha books", "date_circulation"),
        ("physics available aano", "book_availability"),
        ("chemistry vila ethra", "book_price"),
        ("stock kuravulla books", "low_stock"),
        ("stock illatha books", "out_of_stock"),
        ("ettavum kooduthal edutha books", "most_issued"),
        ("ettavum kooduthal vayikkunna students", "top_readers"),
        ("ethokke category und", "categories"),
        ("class 10 il ethra students und", "student_list"),
        ("rahulinte books kanikku", "student_lookup"),
        ("rahulinu physics kodukku", "issue_book"),
        ("meera book thirichu thannu", "return_book"),
        ("puthiya book cherkku Atomic Habits", "add_book"),
        ("puthiya student cherkku STU044 Anu class 8 A", "add_student"),
        ("STU009 delete cheyyu", "safety_blocked"),
        ("book kalayu", "safety_blocked"),
    ]

    t0 = time.perf_counter()
    for text, expected in cases:
        pred, conf, _ = nlu_model.predict_intent(text)
        assert pred == expected, f"'{text}' -> got {pred} ({conf:.2f}), expected {expected}"
    avg_ms = ((time.perf_counter() - t0) / len(cases)) * 1000.0
    assert avg_ms < 50.0, f"Inference too slow: {avg_ms:.2f} ms/query"


def test_missing_model_falls_back_gracefully(monkeypatch, tmp_path):
    missing = str(tmp_path / "does_not_exist.json.gz")
    monkeypatch.setattr(config, "ASSISTANT_MODEL_PATH", missing)
    nlu_model.reset_cache()
    try:
        intent, conf, probs = nlu_model.predict_intent("overdue books")
        assert intent == "unknown"
        assert conf == 0.0
        assert probs == {}
    finally:
        nlu_model.reset_cache()
