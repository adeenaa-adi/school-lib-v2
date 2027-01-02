# Year-End Promotion Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Year-End Promotion safe (preview + Excel export + selective undo), complete (repeaters, division remapping, pending-book resolution, new admissions import), and traceable (promotion log + academic year + `class_at_issue`).

**Architecture:** Add schema v8 (`promotion_runs`, `promotion_changes`, `book_issues.class_at_issue`, `academic_year` setting), introduce `services/promotion_service.py` as the pure-logic/DB layer, upgrade the promotion dialog into a 3-step wizard with a Promotion History dialog, add `mark_lost`/`mark_damaged` and `PendingBooksDialog`, and expose a read-only preview intent in the assistant.

**Tech Stack:** Python 3.10+, PySide6 (Qt6), SQLite (`PRAGMA foreign_keys = ON`, `PRAGMA user_version`), openpyxl, pytest.

**Spec:** [2027-01-02-year-end-promotion-design.md](file:///C:/Hackathon/school-lib-v2/docs/superpowers/specs/2027-01-02-year-end-promotion-design.md)

## Global Constraints
- Offline desktop app: Python 3.10+, PySide6 (Qt6), SQLite (`PRAGMA foreign_keys = ON`, schema versioned via `PRAGMA user_version`), openpyxl. Zero new third-party dependencies.
- Services hold business logic and SQL; UI never executes SQL directly. Long-running work uses `ui.workers.run_worker`.
- Keep `student_service.promote_classes()` intact and backwards-compatible so existing tests continue to pass.
- Safety backup (`backup_service.create_safety_backup("auto_before_promotion")`) must always run before applying a promotion in the UI.
- Promotion apply and undo must each run in a single `BEGIN IMMEDIATE` transaction (`database.transaction()`).
- Assistant must NEVER execute a promotion or undo (`pending_action` is always `None` for promotion preview; destructive verbs without `preview` stay blocked).

## Review Focus
1. Returning a healthy copy after marking another copy of the same book `DAMAGED` must NOT restore the damaged copy into `available_quantity`.
2. Deleting a student who appears in `promotion_changes` must NOT fail with an FK error, and calling `undo_last_run()` afterward must skip the deleted student and revert the rest.
3. Calling `undo_last_run()` after manually editing one student's class/division/status must revert untouched students, skip and list the edited student, and reject a second undo call.
4. Sequential promotions (`1 -> 2`, `2 -> 3`) and swapped division remaps (`9 A -> 10 B`, `9 B -> 10 A`) in one run must never double-promote or collide.
5. Assistant `"promotion preview for class 10"` returns read-only preview rows with `pending_action is None`, while `"promote class 10"`, `"run promotion"`, and `"graduate class 12"` remain blocked.

---

## Phase 1: Schema v8, Academic Year Utilities, Promotion Service, and Promotion UI

### Task 1: Academic Year Helpers & Schema Migration v8
**Files:** `app/utils.py`, `database/schema.sql`, `app/database.py`, `tests/conftest.py`, `tests/test_utils.py`, `tests/test_database.py`
- [ ] Add `default_academic_year`, `next_academic_year`, `academic_year_date_range`, `get_academic_year` to `app/utils.py`.
- [ ] Add `class_at_issue`, `promotion_runs`, `promotion_changes` + indexes to `database/schema.sql`.
- [ ] Bump `SCHEMA_VERSION = 8`, add `_setup_v8_promotion(conn)`, `_migrate_v7_to_v8(conn)`, register in `_MIGRATIONS`, call on fresh DBs.
- [ ] Update `tests/conftest.py` cleanup order and default `academic_year` setting.
- [ ] Add unit tests in `tests/test_utils.py` and `tests/test_database.py`, verify passing.

### Task 2: Promotion Service (`services/promotion_service.py`)
**Files:** `services/promotion_service.py`, `tests/test_promotion_service.py`
- [ ] Implement `get_class_division_summary()`, `build_plan()`, `apply_plan()`, `undo_last_run()`, `list_runs()`, `get_run_changes()`, `export_plan_rows()`.
- [ ] Add tests covering pure-read preview, division remaps, exclusions, sequential promotions, selective undo (edited + deleted student + double-undo rejection), and Excel export alignment.
- [ ] Verify `pytest tests/test_promotion_service.py -q`.

### Task 3: Phase 1 UI — 3-Step Promotion Wizard & Promotion History Dialog
**Files:** `ui/promotion_dialogs.py`, `ui/students_page.py`, `tests/test_promotion_ui.py`
- [ ] Implement `YearEndPromotionWizard` (3-step `QStackedWidget`: Mapping, Preview, Result) and `PromotionHistoryDialog`.
- [ ] Update `ui/students_page.py` to use `YearEndPromotionWizard` (aliased as `YearEndPromotionDialog`) and add `"Promotion History"` button.
- [ ] Add offscreen Qt tests in `tests/test_promotion_ui.py`.
- [ ] Run `pytest -q -m "not slow"` and commit Phase 1.

---

## Phase 2: Pending Books Resolution (Lost / Damaged) + Report

### Task 4: `mark_lost` / `mark_damaged` Service + Stock Invariant + Lost/Damaged Report
**Files:** `services/issue_service.py`, `services/book_service.py`, `services/report_service.py`, `tests/test_issue_service.py`, `tests/test_report_service.py`
- [ ] Implement `mark_lost()`, `mark_damaged()`, `get_pending_for_students()`, and fix `return_book()` to count `IN ('ISSUED', 'DAMAGED')`.
- [ ] Add `book_service.get_unavailable_count()` and use it in `update_book()` and `import_books_batch()`.
- [ ] Add `report_service.report_lost_damaged()`.
- [ ] Add tests covering Review Focus #1, double mark rejection, `library_stats`, and `report_lost_damaged`.

### Task 5: `PendingBooksDialog` & Reports Page Integration
**Files:** `ui/promotion_dialogs.py`, `ui/reports_page.py`, `tests/test_promotion_ui.py`
- [ ] Add `PendingBooksDialog` and wire `"Resolve Pending Books..."` in `YearEndPromotionWizard` Step 2.
- [ ] Add `"Lost / Damaged Books"` report to `ui/reports_page.py`.
- [ ] Add offscreen Qt test, run `pytest -q -m "not slow"`, and commit Phase 2.

---

## Phase 3: Academic Year, `class_at_issue`, Report Year Filter, and Admissions Import

### Task 6: Record `class_at_issue` & Academic Year Report Filtering
**Files:** `services/issue_service.py`, `services/student_service.py`, `services/report_service.py`, `tests/test_issue_service.py`, `tests/test_report_service.py`
- [ ] Snapshot `class_at_issue` in `issue_service.issue_book()`.
- [ ] Return `bi.class_at_issue` in `student_service.get_student_history()` and `"Class"` in `report_student_history()`.
- [ ] Support optional `date_from`/`date_to` in `report_most_issued_books()` (in `LEFT JOIN ON`) and add `list_academic_years()`.
- [ ] Add unit tests and verify passing.

### Task 7: Academic Year UI (Settings, Sidebar, Dashboard, Reports, Student History, Admissions Import)
**Files:** `ui/settings_page.py`, `ui/main_window.py`, `ui/dashboard.py`, `ui/reports_page.py`, `ui/students_page.py`, `ui/promotion_dialogs.py`, `tests/test_promotion_ui.py`
- [ ] Add Academic Year input in `SettingsPage`, display in `MainWindow` sidebar and `DashboardPage` pill.
- [ ] Show `"Class"` (`class_at_issue`) in `StudentHistoryDialog`.
- [ ] Add `year_combo` to `ReportsPage` and include `"Most Issued Books"` in `NEEDS_DATE_FILTER`.
- [ ] Wire `"Import New Admissions (Excel)"` in `YearEndPromotionWizard` Step 3.
- [ ] Add offscreen Qt tests, run `pytest -q -m "not slow"`, and commit Phase 3.

---

## Phase 4: Assistant Promotion Preview Intent

### Task 8: Read-Only Promotion Preview in Assistant
**Files:** `services/assistant_service.py`, `tests/test_assistant_service.py`
- [ ] Add `_handle_promotion_preview()` and route preview queries BEFORE `_check_safety_block()` while keeping promote/run/graduate blocked.
- [ ] Add tests covering class preview, full-school preview, `pending_action is None`, no DB mutation, and destructive prompts remaining blocked.
- [ ] Run `pytest -q -m "not slow"` and commit Phase 4.
