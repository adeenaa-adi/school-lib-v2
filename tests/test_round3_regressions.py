"""Regression tests for the Round 3 audit fixes (see report.md R3-*)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import openpyxl
import pytest

from services import (
    ServiceError, assistant_service, backup_service, book_service,
    excel_service, issue_service, student_service,
)


def test_r3_2_restore_rolls_back_when_sidecar_cleanup_fails(
    fresh_db, sample_book, monkeypatch
):
    backup = backup_service.backup_database()
    book_service.add_book({"title": "Added Later", "total_quantity": 1})

    real = backup_service._remove_wal_sidecars

    def flaky(strict=False):
        if strict:
            raise ServiceError("locked")
        return real(strict=False)

    monkeypatch.setattr(backup_service, "_remove_wal_sidecars", flaky)
    with pytest.raises(ServiceError):
        backup_service.restore_database(backup)
    titles = {b["title"] for b in book_service.get_books()}
    assert "Added Later" in titles  # original data is back


def test_r3_3_titles_with_blocked_words_and_history_books(fresh_db, sample_student):
    book_service.add_book({"title": "The Graduate", "category": "Fiction", "total_quantity": 2})
    book_service.add_book({"title": "World History", "category": "History", "total_quantity": 2})

    res = assistant_service.handle_query("issue The Graduate to STU001")
    assert res.pending_action is not None and res.pending_action.kind == "issue"

    hist = assistant_service.handle_query("history books")
    assert "student" not in hist.reply.lower()
    assert any(r["title"] == "World History" for r in hist.rows)

    assert assistant_service.handle_query("year end promotion").pending_action is None
    assert "disabled" in assistant_service.handle_query("delete book The Graduate").reply.lower()


def test_r3_4_title_words_are_not_rewritten(fresh_db):
    assert assistant_service.normalize_query("The Novice") == "the novice"
    assert assistant_service.normalize_query("White Fang") == "white fang"
    assert "notice" not in assistant_service.normalize_query("Looking Glass Novice")
    assert "overdue" in assistant_service.normalize_query("overdu boks")


def test_r3_5_division_kept_when_words_follow(fresh_db, sample_book, sample_student):
    s_b = student_service.add_student(
        {"student_code": "STU002", "name": "Other", "class_name": "10", "division": "B"}
    )
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2020-01-01", "2020-01-08")
    issue_service.issue_book(s_b, sample_book["id"], "2020-01-01", "2020-01-08")
    res = assistant_service.handle_query("overdue class 10 A books")
    assert [r["student_code"] for r in res.rows] == ["STU001"]


def test_r3_6_pronouns_only_in_reference_slots(fresh_db, sample_book, sample_student):
    ctx = assistant_service.ConversationContext(last_student=sample_student)
    out = assistant_service._resolve_context_references("issue Her Story to STU002", ctx)
    assert out == "issue Her Story to STU002"
    assert assistant_service._resolve_context_references("issue X to him", ctx).endswith("STU001")

    ctx.last_book = {"title": "A\\1B"}
    assert assistant_service._resolve_context_references("issue it to STU002", ctx) == "issue A\\1B to STU002"


def test_r3_7_class_filter_is_case_insensitive(fresh_db):
    student_service.add_student({"student_code": "STU010", "name": "Anu", "class_name": "LKG"})
    assert len(student_service.get_students(class_name="lkg")) == 1
    assert len(assistant_service.handle_query("list class lkg students").rows) == 1


def test_r3_8_drawer_survives_service_errors(fresh_db, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app import database
    from ui.assistant_drawer import AssistantDrawer

    QApplication.instance() or QApplication([])

    def boom(*_a, **_k):
        raise database.DatabaseError("locked")

    monkeypatch.setattr(assistant_service, "handle_query", boom)
    drawer = AssistantDrawer(object())
    before = drawer.message_count()
    drawer.submit_query("anything")
    assert drawer.message_count() == before + 2  # user bubble + error bubble


def test_r3_10_category_returned_today_and_short_codes(fresh_db):
    book_service.add_book({"title": "Dune", "category": "Fiction", "total_quantity": 1})
    book_service.add_book({"title": "Atlas", "category": "Geography", "total_quantity": 1})
    res = assistant_service.handle_query("books in Fiction category")
    assert [r["title"] for r in res.rows] == ["Dune"]

    res = assistant_service.handle_query("who returned books today")
    assert "Library Summary" not in res.reply

    res = assistant_service.handle_query("add student S001 Kiran class 9 A")
    assert res.pending_action.fields["student_code"] == "S001"
    assert res.pending_action.fields["name"] == "Kiran"
