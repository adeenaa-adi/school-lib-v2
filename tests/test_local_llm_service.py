"""Tests for optional local Ollama tool-calling backend with mocked HTTP."""

import json
import urllib.error

from app import utils
from services import book_service, local_llm_service


def _enable_ollama(model: str = "qwen2.5:1.5b", url: str = "http://localhost:11434"):
    utils.set_setting("ai_mode", "ollama")
    utils.set_setting("ollama_url", url)
    utils.set_setting("ollama_model", model)


def test_list_models_and_test_connection(fresh_db, monkeypatch):
    def fake_http_json(url, payload=None, timeout=5.0):
        assert url.endswith("/api/tags")
        return {"models": [{"name": "qwen2.5:1.5b"}, {"name": "llama3.2:1b"}]}

    monkeypatch.setattr(local_llm_service, "_http_json", fake_http_json)
    models = local_llm_service.list_models("http://localhost:11434")
    assert "qwen2.5:1.5b" in models

    ok, msg = local_llm_service.test_connection("http://localhost:11434", "qwen2.5:1.5b")
    assert ok is True
    assert "ready" in msg.lower()

    ok_missing, msg_missing = local_llm_service.test_connection("http://localhost:11434", "mistral:7b")
    assert ok_missing is False
    assert "not pulled" in msg_missing.lower()

    def fail_http(url, payload=None, timeout=5.0):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(local_llm_service, "_http_json", fail_http)
    ok_down, msg_down = local_llm_service.test_connection("http://localhost:11434", "qwen2.5:1.5b")
    assert ok_down is False
    assert "cannot reach" in msg_down.lower()


def test_read_tool_call_roundtrip_preserves_table_and_export(fresh_db, sample_book, sample_student, monkeypatch):
    _enable_ollama()
    calls = []

    def fake_http_json(url, payload=None, timeout=5.0):
        calls.append(payload)
        if len(calls) == 1:
            return {
                "message": {
                    "role": "assistant",
                    "tool_calls": [
                        {"function": {"name": "get_overdue", "arguments": {"class_name": "10"}}}
                    ],
                }
            }
        # Confirm tool response was injected into messages.
        assert any(m.get("role") == "tool" for m in payload["messages"])
        return {
            "message": {
                "role": "assistant",
                "content": "Class 10 has 1 overdue book (Rahul - Mathematics).",
            }
        }

    from services import issue_service
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2020-01-01", "2020-01-08")
    monkeypatch.setattr(local_llm_service, "_http_json", fake_http_json)

    res, source = local_llm_service.ask_with_fallback("tell me overdue books in class 10")
    assert source == "ollama"
    assert "Class 10" in res.reply
    assert len(res.rows) == 1
    assert len(res.export_rows) == 1


def test_write_tool_call_only_stages_confirmation_card(fresh_db, sample_book, sample_student, monkeypatch):
    _enable_ollama()

    def fake_http_json(url, payload=None, timeout=5.0):
        return {
            "message": {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "stage_issue",
                            "arguments": {"book": "Mathematics", "student": "STU001"},
                        }
                    }
                ],
            }
        }

    monkeypatch.setattr(local_llm_service, "_http_json", fake_http_json)
    res, source = local_llm_service.ask_with_fallback("please give maths to rahul")
    assert source == "ollama"
    assert res.pending_action is not None
    assert res.pending_action.kind == "issue"
    # DB must NOT be mutated until confirmed!
    assert book_service.get_book(sample_book["id"])["available_quantity"] == 5


def test_safety_block_runs_before_ollama_http(fresh_db, monkeypatch):
    _enable_ollama()
    called = False

    def fail_if_called(url, payload=None, timeout=5.0):
        nonlocal called
        called = True
        raise AssertionError("HTTP should never be called for destructive commands!")

    monkeypatch.setattr(local_llm_service, "_http_json", fail_if_called)
    res, source = local_llm_service.ask_with_fallback("delete STU001")
    assert called is False
    assert res.pending_action is None
    assert "disabled" in res.reply.lower() or "cannot" in res.reply.lower()


def test_unreachable_ollama_falls_back_to_offline_brain(fresh_db, sample_book, sample_student, monkeypatch):
    _enable_ollama()

    def fail_http(url, payload=None, timeout=5.0):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(local_llm_service, "_http_json", fail_http)
    res, source = local_llm_service.ask_with_fallback("today summary")
    assert source == "offline"
    assert "total books" in res.reply.lower()
