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


def test_pending_books_dialog_resolves_and_unblocks(qt_app, fresh_db, sample_book):
    from services import issue_service
    from ui.promotion_dialogs import PendingBooksDialog

    s12 = student_service.add_student({
        "student_code": "S12", "name": "GradKid", "class_name": "12", "division": "A",
    })
    iid = issue_service.issue_book(s12, sample_book["id"], "2026-07-01", "2026-07-08")

    dlg = PendingBooksDialog([s12])
    assert dlg.table.rowCount() == 1
    dlg._do_return(iid)
    assert dlg.resolved_any is True
    assert dlg.table.rowCount() == 0


def test_academic_year_ui_and_report_filter(qt_app, fresh_db, sample_book, sample_student):
    from PySide6.QtCore import QDate
    from app import utils
    from services import issue_service
    from ui.dashboard import DashboardPage
    from ui.reports_page import ReportsPage
    from ui.settings_page import SettingsPage
    from ui.students_page import StudentHistoryDialog

    utils.set_setting("academic_year", "2026-27")
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2026-07-01", "2026-07-08")

    sp = SettingsPage(None)
    sp.refresh()
    assert sp.academic_year_input.text() == "2026-27"

    dp = DashboardPage(None)
    dp.refresh()
    assert "2026-27" in dp.ay_pill.text_label.text()

    rp = ReportsPage(None)
    rp.refresh()
    idx = rp.year_combo.findData("2026-27")
    assert idx >= 0
    rp.year_combo.setCurrentIndex(idx)
    assert rp.date_from.date() == QDate(2026, 6, 1)
    assert rp.date_to.date() == QDate(2027, 5, 31)
    assert rp.type_combo.findText("Lost / Damaged Books") >= 0

    hd = StudentHistoryDialog(None, sample_student)
    assert hd.findChildren(object)  # dialog builds cleanly with Class column
