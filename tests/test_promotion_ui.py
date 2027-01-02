"""Offscreen Qt tests for YearEndPromotionWizard and PromotionHistoryDialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from services import promotion_service, student_service
from ui import theme


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_wizard_preview_exclude_apply_and_history_undo(qt_app, fresh_db, monkeypatch):
    from ui.promotion_dialogs import PromotionHistoryDialog, YearEndPromotionWizard

    s1 = student_service.add_student({
        "student_code": "S1", "name": "Alice", "class_name": "9", "division": "A",
    })
    s2 = student_service.add_student({
        "student_code": "S2", "name": "Bob", "class_name": "9", "division": "A",
    })

    monkeypatch.setattr(theme, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(theme, "show_info", lambda *a, **k: None)
    monkeypatch.setattr(theme, "show_error", lambda *a, **k: None)

    wiz = YearEndPromotionWizard()
    assert wiz.stack.currentIndex() == 0

    wiz._go_to_preview()
    assert wiz.stack.currentIndex() == 1
    assert wiz._current_plan["promote_count"] == 2
    assert wiz.preview_table.rowCount() == 2

    # Untick Bob (repeater) via helper.
    wiz._on_toggle_student(s2, 0)
    assert wiz._current_plan["excluded_count"] == 1
    assert wiz._current_plan["promote_count"] == 1

    wiz._run_promotion()
    assert wiz.stack.currentIndex() == 2
    assert wiz.applied is True
    assert student_service.get_student(s1)["class_name"] == "10"
    assert student_service.get_student(s2)["class_name"] == "9"

    hist = PromotionHistoryDialog()
    assert hist.runs_table.rowCount() == 1
    assert hist.undo_btn.isEnabled() is True
    hist._undo_last()
    assert hist.did_undo is True
    assert student_service.get_student(s1)["class_name"] == "9"
    assert hist.undo_btn.isEnabled() is False
    assert promotion_service.list_runs()[0]["status"] == "UNDONE"
