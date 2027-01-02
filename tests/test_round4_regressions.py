"""Regression tests for Round 4 full-codebase and live-build audit fixes."""

import gc
import os
import shutil
import sqlite3
import tempfile
import threading
import zipfile

import pytest
from openpyxl import Workbook

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QLabel

import main as app_main
from app import config, database, utils
from services import (
    ServiceError,
    assistant_service,
    backup_service,
    book_service,
    excel_service,
    issue_service,
    local_llm_service,
    report_service,
    student_service,
)
from ui.assistant_drawer import AssistantDrawer, _ConfirmationCard
from ui.main_window import MainWindow
from ui.reports_page import STUDENT_HISTORY_TYPE, ReportsPage
from ui.return_book_page import ReturnBookPage
from ui.students_page import StudentsPage


def _qapp():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------
# R4-13 & R4-2 (DB layer)
# ---------------------------------------------------------------------------
def test_r4_13_worker_thread_connections_do_not_leak(fresh_db):
    database.close_connections()
    threads = [
        threading.Thread(target=lambda: database.fetch_value("SELECT 1"))
        for _ in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    gc.collect()
    assert len(database._all_conns) == 0


def test_r4_2_initialize_rejects_newer_schema_version(db_path):
    database.initialize_database()
    conn = database.get_connection()
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    with pytest.raises(database.DatabaseError, match="newer"):
        database.initialize_database()


# ---------------------------------------------------------------------------
# R4-1 & R4-2 (Backup & Restore)
# ---------------------------------------------------------------------------
def test_r4_1_restore_succeeds_when_live_db_is_corrupted(fresh_db):
    book_service.add_book({"title": "Survivor", "total_quantity": 3})
    good_bk = backup_service.backup_database()
    database.close_connections()
    with open(config.DATABASE_PATH, "wb") as f:
        f.write(b"NOT A VALID SQLITE FILE" * 100)

    safety = backup_service.restore_database(good_bk)
    assert safety is not None
    assert len(book_service.get_books(search="Survivor")) == 1


def test_r4_2_restore_rejects_future_version_missing_stats_and_evil_trigger(fresh_db):
    bad_bk = os.path.join(config.DATA_DIR, "evil.db")
    shutil.copy2(config.DATABASE_PATH, bad_bk)
    c = sqlite3.connect(bad_bk)
    c.execute("PRAGMA user_version = 99")
    c.execute("DROP TABLE library_stats")
    c.execute(
        "CREATE TRIGGER evil AFTER INSERT ON settings BEGIN "
        "INSERT INTO activity_logs(action_type, description, created_at) "
        "VALUES ('PWNED', 'x', '2026-01-01'); END"
    )
    c.commit()
    c.close()

    with pytest.raises(ServiceError):
        backup_service.restore_database(bad_bk)

    # Same trigger at current version must still be rejected.
    bad_trig = os.path.join(config.DATA_DIR, "evil_trig.db")
    shutil.copy2(config.DATABASE_PATH, bad_trig)
    c = sqlite3.connect(bad_trig)
    c.execute(
        "CREATE TRIGGER evil AFTER INSERT ON settings BEGIN "
        "INSERT INTO activity_logs(action_type, description, created_at) "
        "VALUES ('PWNED', 'x', '2026-01-01'); END"
    )
    c.commit()
    c.close()

    with pytest.raises(ServiceError, match="trigger"):
        backup_service.restore_database(bad_trig)


# ---------------------------------------------------------------------------
# R4-3, R4-9, R4-15 (Excel)
# ---------------------------------------------------------------------------
def test_r4_3_partial_student_import_preserves_class_and_division(fresh_db):
    student_service.add_student({
        "student_code": "STU001", "name": "Alice", "class_name": "10", "division": "A"
    })
    wb = Workbook()
    ws = wb.active
    ws.append(["Student ID", "Student Name"])
    ws.append(["STU001", "Alice Smith"])
    path = os.path.join(config.DATA_DIR, "stu_partial.xlsx")
    wb.save(path)

    summary = excel_service.import_students(path)
    assert summary.updated == 1
    st = student_service.get_students(search="STU001")[0]
    assert st["name"] == "Alice Smith"
    assert st["class_name"] == "10"
    assert st["division"] == "A"


def test_r4_9_excel_export_neutralizes_formula_injection(fresh_db):
    utils.set_setting("school_name", '=HYPERLINK("http://evil","Click")')
    book_service.add_book({
        "title": "+cmd|calc",
        "author": "=1+1",
        "category": "-2+3",
        "total_quantity": 2,
        "stock_no": "@SUM(1)",
    })
    xlsx_path = excel_service.export_books(book_service.get_books())
    with zipfile.ZipFile(xlsx_path) as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        styles_xml = zf.read("xl/styles.xml").decode("utf-8")
    assert "<f>" not in sheet_xml
    assert 'quotePrefix="1"' in styles_xml


def test_r4_15_excel_roundtrip_and_formula_errors(fresh_db):
    book_service.add_book({
        "title": "RoundTrip Book",
        "author": "Author RT",
        "category": "Science",
        "total_quantity": 4,
        "stock_no": "RT-01",
    })
    exported = excel_service.export_books(book_service.get_books())
    reimport = excel_service.import_books(exported)
    assert reimport.skipped == 1
    assert reimport.errors == 0

    wb = Workbook()
    ws = wb.active
    ws.append(["Title", "Author", "Category", "Total Quantity", "Price", "Stock no"])
    ws.append(["Bad Formula", "Auth", "Sci", "#REF!", "#VALUE!", "#N/A"])
    err_path = os.path.join(config.DATA_DIR, "err_cells.xlsx")
    wb.save(err_path)
    esum = excel_service.import_books(err_path)
    assert esum.imported == 0
    assert esum.errors == 1


# ---------------------------------------------------------------------------
# R4-4, R4-7, R4-8, R4-17 (Core services)
# ---------------------------------------------------------------------------
def test_r4_4_delete_student_with_damaged_book_restores_availability(fresh_db):
    bid = book_service.add_book({"title": "DamageTest", "total_quantity": 2})
    sid = student_service.add_student({
        "student_code": "DMG1", "name": "Bob", "class_name": "9", "division": "B"
    })
    iid = issue_service.issue_book(sid, bid, "2026-07-01", "2026-07-08")
    issue_service.mark_damaged(iid, "torn")
    student_service.delete_student(sid)
    bk = book_service.get_book(bid)
    assert bk["total_quantity"] == 2
    assert bk["available_quantity"] == 2


def test_r4_7_book_search_matches_stock_no(fresh_db):
    book_service.add_book({"title": "Physics", "total_quantity": 2, "stock_no": "STK-001"})
    hits = book_service.get_books(search="STK-001")
    assert len(hits) == 1
    assert hits[0]["stock_no"] == "STK-001"


def test_r4_8_dashboard_unique_titles_excludes_inactive(fresh_db):
    book_service.add_book({"title": "Active", "total_quantity": 2, "status": "ACTIVE"})
    book_service.add_book({"title": "Retired", "total_quantity": 5, "status": "INACTIVE"})
    s = report_service.dashboard_summary()
    assert s["total_books"] == 2
    assert s["unique_titles"] == 1


def test_r4_17_same_day_return_of_timestamped_issue_date(fresh_db):
    bid = book_service.add_book({"title": "TsBook", "total_quantity": 2})
    sid = student_service.add_student({"student_code": "TS1", "name": "Carol"})
    now_s = utils.now_timestamp()
    with database.transaction() as conn:
        cur = conn.execute(
            "INSERT INTO book_issues "
            "(book_id, student_id, issue_date, due_date, return_date, status, created_at, updated_at) "
            "VALUES (?, ?, '2026-07-01 10:30:00', '2026-07-08', NULL, 'ISSUED', ?, ?)",
            (bid, sid, now_s, now_s),
        )
        iid = cur.lastrowid
    issue_service.return_book(iid, "2026-07-01")
    assert issue_service.get_issue(iid)["status"] == "RETURNED"


# ---------------------------------------------------------------------------
# R4-10, R4-11, R4-12 (Assistant & Local LLM)
# ---------------------------------------------------------------------------
def test_r4_10_local_llm_rejects_non_loopback_and_file_urls():
    for bad in ("file:///C:/Windows/win.ini", "http://evil.example:11434", "ftp://localhost:21"):
        with pytest.raises(ValueError):
            local_llm_service._validate_ollama_url(bad)
    assert local_llm_service._validate_ollama_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert local_llm_service._validate_ollama_url("http://localhost:11434") == "http://localhost:11434"


def test_r4_11_llm_null_args_and_stand_by_me_and_fallback_parser(fresh_db):
    ctx = assistant_service.ConversationContext()
    local_llm_service._execute_tool("get_stock", {"threshold": None}, ctx)
    local_llm_service._execute_tool("get_stock", "not-a-dict", ctx)
    _, res, _ = local_llm_service._execute_tool(
        "stage_add_book",
        {"title": "Stand by Me", "author": "Stephen King", "quantity": 3},
        ctx,
    )
    assert res.pending_action.fields["title"] == "Stand by Me"
    parsed = local_llm_service._parse_fallback_tool_call(
        'Call {"tool": "get_summary", "arguments": {}} and note {ignored}'
    )
    assert parsed == {"name": "get_summary", "arguments": {}}


def test_r4_12_assistant_names_context_manglish_and_add_new_book(fresh_db):
    book_service.add_book({"title": "Budget Book", "price": 150.0, "total_quantity": 2})
    student_service.add_student({"student_code": "STU002", "name": "Meera", "class_name": "8", "division": "A"})
    student_service.add_student({"student_code": "STU003", "name": "Rahul", "class_name": "8", "division": "B"})
    student_service.add_student({"student_code": "STU004", "name": "Nikhil", "class_name": "9", "division": "A"})

    ctx = assistant_service.ConversationContext()
    assistant_service.handle_query("what books does STU002 have", ctx)
    assert ctx.last_student["student_code"] == "STU002"
    assistant_service.handle_query("what books does Rahul have", ctx)
    assert ctx.last_student["student_code"] == "STU003"
    r_nik = assistant_service.handle_query("what books does Nikhil have", ctx)
    assert "Nikhil" in r_nik.reply

    r_price = assistant_service.handle_query("300 roopakku thazhe ulla books", ctx)
    assert "Budget Book" in str(r_price.rows)

    r_add = assistant_service.handle_query("add a new book Clean Code", ctx)
    assert r_add.pending_action.fields["title"] == "Clean Code"

    book_service.add_book({
        "title": "Civil Engineering", "author": "Claude Shannon", "total_quantity": 3
    })
    r_civ = assistant_service.handle_query("is Civil Engineering available?", ctx)
    assert "Civil Engineering" in r_civ.reply
    r_shannon = assistant_service.handle_query("books by Claude Shannon", ctx)
    assert "Civil Engineering" in str(r_shannon.rows)


# ---------------------------------------------------------------------------
# R4-5, R4-6, R4-11 (UI), R4-14, R4-17 (UI), R4-21
# ---------------------------------------------------------------------------
def test_r4_5_r4_6_r4_11_r4_14_ui_regressions(fresh_db):
    _qapp()
    student_service.add_student({"student_code": "S1", "name": "Meera", "status": "ACTIVE"})
    student_service.add_student({"student_code": "S2", "name": "Aaron", "status": "INACTIVE"})
    sp = StudentsPage(main_window=None)
    sp.status_filter.setCurrentText("Status: All")
    sp.refresh()
    assert sp.model._sort_col is None
    assert [sp.model.row_data(i)["name"] for i in range(sp.model.rowCount())] == ["Aaron", "Meera"]

    b1 = book_service.add_book({"title": "NonOverdue", "total_quantity": 2})
    b2 = book_service.add_book({"title": "OverdueBook", "total_quantity": 2})
    s1 = student_service.get_students(search="S1")[0]["id"]
    issue_service.issue_book(s1, b1, utils.today_str(), "2099-01-01")
    issue_service.issue_book(s1, b2, "2020-01-01", "2020-01-08")
    rp = ReturnBookPage(main_window=None)
    rp.refresh()
    non_ov_idx = next(i for i, r in enumerate(rp._rows) if r["overdue_days"] == 0)
    rp.table.selectRow(non_ov_idx)
    rp._on_selected()
    assert rp.selected_issue is not None
    rp._set_overdue_filter(True)
    assert rp.selected_issue is None
    assert not rp.return_button.isEnabled()

    # R4-11 UI: QSpinBox overflow & clear_chat DeferredDelete
    resp = assistant_service.handle_query("add book Test qty 9999999999", assistant_service.ConversationContext())
    card = _ConfirmationCard(resp.pending_action, lambda a: None)
    assert card.field_widgets["total_quantity"].value() == 1_000_000

    drawer = AssistantDrawer(main_window=None)
    thinking = drawer._build_thinking_pill()
    drawer._append_widget(thinking)
    drawer.clear_chat()
    QCoreApplication.sendPostedEvents(thinking, QEvent.DeferredDelete)
    drawer._remove_widget(thinking)  # must not raise RuntimeError

    # R4-14: PlainText format on bubbles
    drawer._add_user_bubble("<b>Hello</b>")
    lbls = drawer.findChildren(QLabel)
    assert any(l.text() == "<b>Hello</b>" and l.textFormat() == Qt.PlainText for l in lbls)


def test_r4_17_reports_timer_guard_and_mode_badge_refresh(fresh_db):
    _qapp()
    rep = ReportsPage(main_window=None)
    rep.type_combo.setCurrentText(STUDENT_HISTORY_TYPE)
    rep._rows = [{"a": 1}]
    rep.export_btn.setEnabled(True)
    rep.type_combo.setCurrentText("All Books")
    rep._search_students()  # must be ignored when not on Student History
    assert rep._current_type() == "All Books"

    win = MainWindow()
    utils.set_setting("ai_mode", "ollama")
    win.assistant_drawer.refresh_mode_badge()
    assert "AI" in win.assistant_drawer.mode_badge.text()
    utils.set_setting("ai_mode", "offline")
    win.reload_after_restore()
    assert "Offline" in win.assistant_drawer.mode_badge.text()


def test_r4_21_setup_logging_survives_oserror(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        blocker = os.path.join(tmp, "logs")
        with open(blocker, "w", encoding="utf-8") as f:
            f.write("block")
        monkeypatch.setattr(config, "DATA_DIR", tmp)
        res = app_main._setup_logging()
        assert res == "(logging unavailable)"
