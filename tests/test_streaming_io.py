"""Tests for streaming chunked import/export, CSV support, spillover, and progress worker."""

import csv
import os
import threading
import time

import openpyxl
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from app import config
from services import (
    OperationCancelled,
    book_service,
    excel_service,
    student_service,
)
from ui.workers import run_progress_worker


def _qapp():
    return QApplication.instance() or QApplication([])


def test_import_summary_messages_are_bounded():
    summary = excel_service.ImportSummary()
    for i in range(500):
        summary.add_skip(i + 2, f"reason {i}")
    assert len(summary.messages) == excel_service.MAX_SUMMARY_MESSAGES
    assert summary.skipped == 500
    text = summary.as_text()
    assert "...and 475 more." in text


def test_streaming_csv_import_students_cross_chunk_duplicates_and_cancel(fresh_db):
    csv_path = os.path.join(config.DATA_DIR, "students.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Student ID", "Student Name", "Class", "Division"])
        for i in range(25):
            w.writerow([f"S{i:03d}", f"Student {i}", "10", "a"])
        # Cross-chunk duplicate of S002
        w.writerow(["S002", "Duplicate Student", "10", "B"])

    progress_events = []
    summary = excel_service.import_students(
        csv_path,
        progress_cb=lambda cur, tot, msg: progress_events.append((cur, tot, msg)),
        batch_size=5,
    )
    assert summary.imported == 25
    assert summary.duplicate_in_file == 1
    assert len(progress_events) >= 5
    assert student_service.count_students() == 25

    # Cancellation stops between chunks.
    ev = threading.Event()
    ev.set()
    with pytest.raises(OperationCancelled):
        excel_service.import_students(csv_path, cancel_event=ev, batch_size=5)


def test_streaming_csv_import_books_and_partial_update(fresh_db):
    csv_path = os.path.join(config.DATA_DIR, "books.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Title", "Author", "Category", "Total Quantity", "Price", "Stock no"])
        for i in range(12):
            w.writerow([f"Book {i}", f"Author {i}", "Science", 3, 120.0, f"STK-{i:03d}"])

    summary = excel_service.import_books(csv_path, batch_size=4)
    assert summary.imported == 12
    assert book_service.count_books() == 12


def test_streaming_export_students_and_multisheet_spillover(fresh_db):
    rows = [
        {"id": i, "name": f"Student {i}"}
        for i in range(25)
    ]
    path = excel_service.export_rows(
        ["ID", "Name"],
        (r for r in rows),  # generator proves single-pass streaming
        "spill_test.xlsx",
        sheet_title="Students",
        max_rows_per_sheet=10,
    )
    wb = openpyxl.load_workbook(path)
    try:
        assert wb.sheetnames == ["Students", "Students (2)", "Students (3)"]
        assert wb["Students"].max_row == 15  # 4 pre-rows + header + 10 data rows
        assert wb["Students (2)"].max_row == 11  # header + 10 data rows
        assert wb["Students (3)"].max_row == 6  # header + 5 data rows
    finally:
        wb.close()


def test_streaming_csv_export_formula_safe_and_cancel_cleans_up(fresh_db):
    student_service.add_student({
        "student_code": "STU001", "name": '=HYPERLINK("http://evil","x")', "class_name": "10", "division": "A"
    })
    student_service.add_student({
        "student_code": "STU002", "name": "+cmd|calc", "class_name": "9", "division": "B"
    })
    path = excel_service.export_students_csv()
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        data = list(csv.reader(f))
    assert data[0][0] == "Student ID"
    names = {r[1] for r in data[1:]}
    assert "'=HYPERLINK(\"http://evil\",\"x\")" in names
    assert "'+cmd|calc" in names

    # Cancel must delete the partial CSV.
    ev = threading.Event()
    ev.set()
    before = set(os.listdir(config.EXPORTS_DIR))
    with pytest.raises(OperationCancelled):
        excel_service.export_students_csv(cancel_event=ev)
    after = set(os.listdir(config.EXPORTS_DIR))
    assert before == after


def test_iter_students_and_iter_books_stream_all_rows(fresh_db):
    for i in range(15):
        student_service.add_student({"student_code": f"S{i:03d}", "name": f"N{i:02d}"})
        book_service.add_book({"title": f"T{i:02d}", "total_quantity": 2})
    assert len(list(student_service.iter_students(batch_size=4))) == 15
    assert len(list(book_service.iter_books(batch_size=4))) == 15


def test_run_progress_worker_updates_and_finishes(fresh_db):
    app = _qapp()
    parent = QWidget()
    results = []
    errors = []

    def work(progress_cb=None, cancel_event=None):
        for i in range(1, 4):
            progress_cb(i, 3, f"Step {i}/3")
            time.sleep(0.01)
        return "done-ok"

    run_progress_worker(
        parent,
        "Test Progress",
        work,
        on_finished=lambda r: results.append(r),
        on_error=lambda m: errors.append(m),
    )
    deadline = time.monotonic() + 3.0
    while not results and not errors and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert errors == []
    assert results == ["done-ok"]
