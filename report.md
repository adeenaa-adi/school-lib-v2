# School Library Management System — Audit Bug Report & Fix Plan

**Date:** 2027-01-01  
**Scope:** Full repository (`app/`, `services/`, `ui/`, `database/`, `tests/`, build scripts, PyInstaller specs, Inno Setup script, `BUILD.md`)  
**Assumed Load:** Single librarian on one Windows PC with up to 10,000 books, 10,000 students, and 50,000 issue records (matching `tests/test_large_dataset.py`).

## What This Repo Does
An offline desktop application for managing school library operations built with Python, PySide6 (Qt6), SQLite, and openpyxl. Librarians manage books and students, issue and return copies, run reports, import/export Excel sheets, and back up/restore the SQLite database.

---

## Summary Status Table

| # | Severity | Issue | Primary File(s) | Status |
|---|---|---|---|---|
| 1 | Must fix | Saved backup/export folders forgotten after restart; Excel backup ignores backup folder; sidebar brand resets | `services/backup_service.py`, `services/excel_service.py`, `ui/main_window.py` | Fixed & Verified |
| 2 | Must fix | `database.transaction()` re-raises raw `sqlite3.Error` instead of `DatabaseError` | `app/database.py` | Fixed & Verified |
| 3 | Must fix | Restore deletes `-wal`/`-shm` before `os.replace`, leaves stale sidecars on rollback, leaks `check` handle, allows same-file restore, and leaves sidebar enabled | `services/backup_service.py`, `ui/settings_page.py` | Fixed & Verified |
| 4 | Must fix | "Returned Books" report filters and orders by `issue_date` instead of `return_date` | `services/report_service.py` | Fixed & Verified |
| 5 | Must fix | Switching report type lets you export the previous report under the new report's name | `ui/reports_page.py` | Fixed & Verified |
| 6 | Must fix | `NaN`/`Infinity` prices and `Infinity`/fractional quantities crash or roll back Excel book imports | `app/validators.py`, `services/excel_service.py` | Fixed & Verified |
| 7 | Must fix | Issue screen & Reports student search are uncapped/undebounced; `refresh_all()` reloads all 7 pages plus duplicate `self.refresh()` calls | `ui/issue_book_page.py`, `ui/reports_page.py`, `ui/main_window.py`, `ui/return_book_page.py` | Fixed & Verified |
| 8 | Must fix | `build_exe.bat` hardcodes `python314.dll`; both build scripts always run `pip install --upgrade pyinstaller` | `build_exe.bat`, `build_onefile.bat` | Fixed & Verified |
| 9 | Should fix | Books/Students Excel exports ignore active dropdown filters; full Excel backup omits book `status` | `ui/books_page.py`, `ui/students_page.py`, `services/excel_service.py` | Fixed & Verified |
| 10 | Should fix | Editing a missing book opens "Add Book"; `BooksPage.refresh` and `StudentsPage.refresh` do not catch `ServiceError` | `ui/books_page.py`, `ui/students_page.py` | Fixed & Verified |
| 11 | Should fix | Default dates stay stuck on yesterday when the app remains open overnight | `ui/issue_book_page.py`, `ui/return_book_page.py`, `ui/reports_page.py` | Fixed & Verified |
| 12 | Should fix | PyInstaller specs bundle all of PySide6 instead of used modules; `installer.iss` uses placeholder `AppId` | `school_library_management.spec`, `school_library_management_onefile.spec`, `installer.iss` | Fixed & Verified |
| 13 | Should fix | Missing tests for date-filtered `report_returned_books`, `report_date_wise_return`, `report_most_issued_books`, real `PRAGMA integrity_check` corruption, and restore rollback | `tests/test_report_service.py`, `tests/test_backup_service.py` | Fixed & Verified |
| 14 | Should fix | Duplicated `compute_book_key` (3 places), `_resolve_dir` (2 places), `_EMBEDDED_SCHEMA` (92 lines), and delete `QMessageBox` dialogs | `app/utils.py`, `app/database.py`, `services/book_service.py`, `services/excel_service.py`, `services/backup_service.py`, `ui/books_page.py`, `ui/students_page.py` | Fixed & Verified |
| 15 | Should fix | Dead `PlaceholderPage` fallback hides real `ImportError`s; unused `MainWindow.navigate()` | `ui/main_window.py` | Fixed & Verified |
| 16 | Nice to have | Excel export re-scans every row once per column in `_autosize` | `services/excel_service.py` | Fixed & Verified |
| 17 | Nice to have | `dashboard_summary()` opens 6 SQLite connections and runs the same `ISSUED` count query twice | `services/report_service.py` | Fixed & Verified |
| 18 | Minor | `import_students_batch` does not update its in-memory `existing` dict on insert/update | `services/student_service.py` | Fixed & Verified |
| 19 | Minor | `SettingsPage._save_settings` does not catch `database.DatabaseError` | `ui/settings_page.py` | Fixed & Verified |
| 20 | Minor | `BUILD.md` Inno Setup install path disagrees with `installer.iss` | `BUILD.md` | Fixed & Verified |

---

## Must Fix (1–8)

### 1. Saved backup and export folders are forgotten after restart — and Excel backups always ignore them
- **Location:** `services/backup_service.py:46`, `services/excel_service.py:428`, `services/excel_service.py:533-536`, `ui/main_window.py:156`
- **Root cause:** `backup_service._backup_folder` and `excel_service._export_folder` are in-memory module globals populated only when the user clicks "Save Settings". Neither service reads `utils.get_setting("backup_path")` / `utils.get_setting("export_path")` as a fallback. `export_full_backup` passes `directory` directly to `_resolve_dir` without checking either `_backup_folder` or the setting. `MainWindow._build_sidebar()` hardcodes `"School Library"` instead of reading `library_name`. `reload_after_restore()` also leaves stale in-memory folder overrides and due-days values from before restore.
- **Concrete failure case:** A librarian sets Backup Folder to `D:\LibraryBackups`, closes the app, reopens it, and clicks "Backup Database" or "Export Full Excel Backup". Backups silently land in the local default `backups/` folder instead of `D:\LibraryBackups`.
- **How to fix:**
  1. Add shared `utils.resolve_dir(path, default)` in `app/utils.py`.
  2. In `backup_database(directory=None)`, resolve `directory or _backup_folder or utils.get_setting("backup_path", "")` with default `config.BACKUPS_DIR`.
  3. In `_export_path(filename)`, resolve `_export_folder or utils.get_setting("export_path", "")` with default `config.EXPORTS_DIR`.
  4. In `export_full_backup(directory=None)`, resolve `directory or backup_service._backup_folder or utils.get_setting("backup_path", "")` with default `config.BACKUPS_DIR`.
  5. Initialize `self.brand` in `MainWindow._build_sidebar()` from `utils.get_setting("library_name", "School Library")`.
  6. In `reload_after_restore()`, reset in-memory folder overrides to `None`, refresh `self.brand`, and reload `default_due_days` into `self.issue`.
- **Verification:** Tests in `tests/test_backup_service.py` and `tests/test_excel_service.py` verifying persisted settings are honored when in-memory globals are `None`, plus offscreen GUI check on `MainWindow.brand` and `reload_after_restore()`.
- **Status:** Fixed & Verified

### 2. Database errors inside `database.transaction()` bypass all error handling
- **Location:** `app/database.py:468-482`
- **Root cause:** Unlike `fetch_all`, `fetch_one`, and `execute`, `transaction()` catches `Exception`, rolls back, and re-raises raw `sqlite3.Error`. All service callers (`issue_service`, `book_service`, `student_service`) catch `database.DatabaseError` and convert it to `ServiceError`.
- **Concrete failure case:** If SQLite raises `IntegrityError`, `OperationalError` (database locked), or `DatabaseError` inside a transaction (issue, return, delete, or batch import), the exception escapes uncaught instead of becoming a user-friendly `ServiceError`.
- **How to fix:** Catch `sqlite3.Error as exc` inside `transaction()`, roll back, and `raise DatabaseError(str(exc)) from exc`.
- **Verification:** Unit test in `tests/test_database.py` forcing an `IntegrityError` inside `database.transaction()` and asserting `database.DatabaseError` is raised and changes are rolled back.
- **Status:** Fixed & Verified

### 3. Backup restore deletes live WAL sidecars before replacing the DB file, leaks handle, lacks same-file guard, and leaves sidebar enabled
- **Location:** `services/backup_service.py:75-159`, `ui/settings_page.py:202-228`
- **Root cause:**
  1. Step 3 removes `-wal` and `-shm` *before* `os.replace(temp_path, config.DATABASE_PATH)`. If `os.replace` fails (e.g., locked by antivirus or another open connection), recent uncheckpointed commits are wiped out.
  2. Step 4 rollback copies `safety_path` directly onto `config.DATABASE_PATH` without removing stale `-wal`/`-shm` sidecars or staging through a temp file.
  3. Step 1 does not close `check` in a `finally` block if a `sqlite3.Error` occurs during validation.
  4. There is no check preventing restoring `config.DATABASE_PATH` onto itself.
  5. `SettingsPage._restore_backup()` passes `self` instead of `self.main_window` to `run_worker()`, allowing the user to click sidebar navigation and query the DB mid-restore.
- **Concrete failure case:** Antivirus locks `library.db` during restore; `-wal` is already deleted before `os.replace` throws `PermissionError`, causing data loss of recent transactions.
- **How to fix:**
  1. Reject restoring when `os.path.samefile(backup_path, config.DATABASE_PATH)`.
  2. Close `check` in a `finally` block.
  3. In step 3, call `os.replace(temp_path, config.DATABASE_PATH)` *first*, then delete `-wal` and `-shm`.
  4. In step 4 rollback, copy `safety_path` to a temp file, `os.replace` onto `config.DATABASE_PATH`, then delete `-wal`/`-shm` before calling `database.initialize_database()`.
  5. Disable `self.main_window` during restore in `SettingsPage._restore_backup()`.
- **Verification:** Tests in `tests/test_backup_service.py` covering same-file rejection, preserving `-wal` when `os.replace` fails, real `PRAGMA integrity_check` failure, and rollback on `initialize_database()` failure.
- **Status:** Fixed & Verified

### 4. "Returned Books" report filters and orders by `issue_date` instead of `return_date`
- **Location:** `services/report_service.py:143-145`, `services/report_service.py:218-246`
- **Root cause:** `report_returned_books()` delegates to `_issue_report(status="RETURNED", ...)`, which always filters and orders by `bi.issue_date`.
- **Concrete failure case:** A book issued on `2026-06-28` and returned on `2026-07-02` is missing from the July Returned Books report (`2026-07-01` to `2026-07-31`), while a book issued on `2026-07-01` and returned on `2026-08-05` is wrongly included.
- **How to fix:** In `_issue_report`, pick `date_col = "return_date" if status == "RETURNED" else "issue_date"` for both `WHERE` date clauses and `ORDER BY`.
- **Verification:** Test in `tests/test_report_service.py` with books crossing month boundaries.
- **Status:** Fixed & Verified

### 5. Switching report type lets you export the previous report under the new report's name
- **Location:** `ui/reports_page.py:168-185`, `ui/reports_page.py:312-332`
- **Root cause:** `_on_type_changed()` only clears `self._columns`/`self._rows` and the table when switching to Student History. Switching between any other two report types keeps the old data and leaves `export_btn` enabled while `_export()` labels the file with `self._current_type()`.
- **Concrete failure case:** User generates "All Books", changes dropdown to "Overdue Books", clicks "Export to Excel" — gets `overdue_books_report_*.xlsx` titled "Overdue Books Report" containing all books.
- **How to fix:** Always call `self._clear_main_table()`, `self.export_btn.setEnabled(False)`, and `self.status_label.setText("")` at the top of `_on_type_changed()`.
- **Verification:** Offscreen PySide6 smoke check verifying generating a report enables export and changing report type clears rows and disables export.
- **Status:** Fixed & Verified

### 6. `NaN`, `Infinity`, and fractional quantities break Excel book imports
- **Location:** `app/validators.py:56-65`, `services/excel_service.py:155-163`
- **Root cause:** `validate_price` checks `number < 0`, which is `False` for `nan` and `inf`. SQLite stores `NaN` as `NULL`, hitting `NOT NULL constraint failed: books.price` and aborting the whole batch import. Quantity parsing calls `int(float(total_qty))`, which raises `OverflowError` on `inf`, `ValueError` on `nan` (if not finite-checked), and silently truncates `3.7` to `3`.
- **Concrete failure case:** A single spreadsheet row with `Price = nan` rolls back every valid book in the same Excel file; `Total Quantity = inf` crashes the import with `OverflowError`.
- **How to fix:** Check `math.isfinite(number)` in `validate_price`. In `import_books`, parse quantity as `float`, reject non-finite or non-integer values (`not math.isfinite(raw_num) or not raw_num.is_integer()`), then cast to `int`.
- **Verification:** Tests in `tests/test_validators.py` and `tests/test_excel_service.py`.
- **Status:** Fixed & Verified

### 7. Uncapped/undebounced tables and `refresh_all()` reloading all 7 pages plus duplicate refreshes
- **Location:** `ui/issue_book_page.py:234-266`, `ui/issue_book_page.py:343-346`, `ui/reports_page.py:144`, `ui/reports_page.py:233-250`, `ui/main_window.py:251-295`, `ui/return_book_page.py:286-291`
- **Root cause:**
  - `IssueBookPage._reload_students` and `_reload_books` load every row with no `MAX_TABLE_ROWS` cap and insert row by row without `setUpdatesEnabled(False)`.
  - `ReportsPage._search_students` runs on every keystroke with no debounce and no row cap.
  - `MainWindow.refresh_all()` reloads all 7 pages (6 of which are hidden and already refresh on tab switch) after every save.
  - `IssueBookPage._issue()` and `ReturnBookPage._return()` call `self.refresh()` again immediately after `self.main_window.refresh_all()`.
- **Concrete failure case:** With 10,000 books and 10,000 students, issuing a book or typing in the student history search rebuilds tens of thousands of `QTableWidgetItem`s and freezes the window.
- **How to fix:** Cap `IssueBookPage` and `ReportsPage._search_students` at `config.MAX_TABLE_ROWS` with batched `setRowCount` + `setUpdatesEnabled(False/True)`, add a 250 ms `QTimer` debounce to `student_search_input`, update `MainWindow.refresh_all()` to refresh only the current page + top bar, simplify `apply_updated_settings()`/`reload_after_restore()`, and remove the duplicate `self.refresh()` calls.
- **Verification:** Full test suite + offscreen PySide6 smoke check verifying `IssueBookPage` caps rows at `MAX_TABLE_ROWS`.
- **Status:** Fixed & Verified

### 8. `build_exe.bat` hardcodes `python314.dll`; build scripts always run `pip install --upgrade pyinstaller`
- **Location:** `build_exe.bat:44`, `build_exe.bat:69-77`, `build_onefile.bat:59`
- **Root cause:** `build_exe.bat` checks specifically for `_internal\python314.dll` even though `README.md`/`BUILD.md` target Python 3.10+. Both scripts unconditionally run `pip install --upgrade pyinstaller`, ignoring the pinned version in `requirements.txt` and breaking offline builds.
- **Concrete failure case:** Running `build_exe.bat` on Python 3.12 prints `[ERROR] Build incomplete — missing runtime DLL` even after PyInstaller succeeds.
- **How to fix:** Check for `python3*.dll` with `dir /b`. Only run `python -m pip install pyinstaller` if `python -m PyInstaller --version` fails.
- **Verification:** Inspect updated batch script syntax and logic.
- **Status:** Fixed & Verified

---

## Should Fix (9–15)

### 9. Books/Students Excel exports ignore active dropdown filters; full Excel backup omits book `status`
- **Location:** `ui/books_page.py:345-349`, `ui/students_page.py:400-404`, `services/excel_service.py:337-353`, `services/excel_service.py:386-401`
- **Root cause:** `_export_excel()` on both pages passes only `search`, dropping `status` (and `availability` on Books). `export_books()` and `export_full_backup()` omit the `status` column from the Books sheet.
- **Concrete failure case:** Filtering Books to "Inactive" and clicking Export exports active books too. Restoring mentally from a full Excel backup loses which books were deactivated.
- **How to fix:** Pass active filter values in both `_export_excel()` handlers and add `"Status"` to `export_books()` and the Books sheet of `export_full_backup()`.
- **Verification:** Unit tests in `tests/test_excel_service.py` asserting `"Status"` column is present in both exports.
- **Status:** Fixed & Verified

### 10. `BooksPage._edit_book` missing `None`/`ServiceError` guard; `refresh()` uncaught `ServiceError`
- **Location:** `ui/books_page.py:213-222`, `ui/books_page.py:305-310`, `ui/students_page.py:265-270`
- **Root cause:** `BooksPage._edit_book()` passes the result of `book_service.get_book()` straight to `BookFormDialog` without checking for `None` or catching `ServiceError`. Passing `None` opens an "Add Book" dialog. Neither `BooksPage.refresh()` nor `StudentsPage.refresh()` catches `ServiceError`.
- **Concrete failure case:** Editing a book row that no longer exists silently opens "Add Book" instead of notifying the librarian.
- **How to fix:** Mirror `StudentsPage._edit_student()`'s `try/except ServiceError` and `if fresh is None` guard in `BooksPage._edit_book()`, and catch `ServiceError` in both `refresh()` methods.
- **Verification:** Offscreen PySide6 smoke check calling `_edit_book` with a missing book ID.
- **Status:** Fixed & Verified

### 11. Default dates stay stuck on yesterday if the app stays open overnight
- **Location:** `ui/issue_book_page.py:176-191`, `ui/return_book_page.py:137-141`, `ui/reports_page.py:108-110`
- **Root cause:** `QDate.currentDate()` is evaluated once during widget construction.
- **Concrete failure case:** A library PC left running overnight records the next day's issues and returns with yesterday's date, and Reports cuts off today by default.
- **How to fix:** Reset `issue_date` and `due_date` in `IssueBookPage.refresh()`. Track `self._last_date` on `ReturnBookPage` and `ReportsPage` so dates roll forward when the calendar day changes (and after completing a return).
- **Verification:** Offscreen PySide6 smoke check confirming `IssueBookPage.refresh()` resets dates to today.
- **Status:** Fixed & Verified

### 12. PyInstaller specs bundle all of PySide6; `installer.iss` uses placeholder `AppId`
- **Location:** `school_library_management.spec:22-24`, `school_library_management_onefile.spec:11-15,29-36`, `installer.iss:9`
- **Root cause:** Code only imports `QtCore`, `QtGui`, and `QtWidgets`, but both specs call `collect_submodules("PySide6")` (and the one-file spec calls `collect_data_files("PySide6")`), bundling unused Qt modules. `installer.iss` uses `A1B2C3D4-E5F6-7890-ABCD-EF1234567890`.
- **Concrete failure case:** Bloated installer/executable size, slow single-file extraction on launch, and potential Windows uninstall registry collision with other apps using the example GUID.
- **How to fix:** Remove `collect_submodules("PySide6")`, `collect_data_files("PySide6")`, and unused imports (`site`, `sys`, `Path`) from the specs; replace `AppId` with a real UUID4 GUID.
- **Verification:** Review modified specs and `installer.iss` syntax.
- **Status:** Fixed & Verified

### 13. Risky report and restore branches have no tests
- **Location:** `tests/test_report_service.py:62-108`, `tests/test_backup_service.py:114-126`
- **Root cause:** `report_returned_books` is untested with date filters, `report_date_wise_return` and `report_most_issued_books` have zero tests, `test_integrity_check_failure_raises` overwrites the header with zeroes instead of corrupting page body data, and step-4 rollback is untested.
- **Concrete failure case:** Date-filtering regressions and broken restore rollback pass `pytest` silently.
- **How to fix:** Add focused tests for all 5 cases.
- **Verification:** `pytest tests/test_report_service.py tests/test_backup_service.py -q`.
- **Status:** Fixed & Verified

### 14. Duplicated `compute_book_key`, `_resolve_dir`, `_EMBEDDED_SCHEMA`, and delete dialogs
- **Location:** `app/database.py:105-111,486-577`, `services/book_service.py:395-403`, `services/excel_service.py:167-171,525-530`, `services/backup_service.py:29-34`, `ui/books_page.py:312-323`, `ui/students_page.py:367-378`
- **Root cause:** Book uniqueness key logic exists in 3 places, `_resolve_dir` in 2 places, full 92-line SQL schema in both `database/schema.sql` and `_EMBEDDED_SCHEMA`, and delete confirmation dialogs duplicate `theme.confirm()`.
- **Concrete failure case:** Future schema or matching-rule changes update one copy and miss another, causing subtle drift.
- **How to fix:** Centralize `compute_book_key` and `resolve_dir` in `app/utils.py`, delete `_EMBEDDED_SCHEMA` (raise `DatabaseError` if `config.SCHEMA_PATH` is missing), and reuse `theme.confirm()` in both delete handlers.
- **Verification:** `pytest -q` and grep check confirming no leftover duplicate definitions.
- **Status:** Fixed & Verified

### 15. Dead `PlaceholderPage` fallback hides real `ImportError`s; unused `MainWindow.navigate()`
- **Location:** `ui/main_window.py:24-83,226-231,248-249`
- **Root cause:** All 7 pages exist, yet every import is wrapped in `try/except ImportError` replacing failed modules with `"Coming Soon"`. `navigate()` has zero callers.
- **Concrete failure case:** A typo or broken import inside a page module hides behind a placeholder instead of failing fast.
- **How to fix:** Import all 7 pages directly, delete `PlaceholderPage`, and delete `navigate()`.
- **Verification:** Offscreen PySide6 `MainWindow()` instantiation check.
- **Status:** Fixed & Verified

---

## Nice to Have (16–17)

### 16. Excel export re-scans every row once per column in `_autosize`
- **Location:** `services/excel_service.py:467-494`
- **Root cause:** `_write_table` iterates all rows to write cells, then `_autosize` loops through all rows once *per column*, calling `list(row.values())` repeatedly (500,000 temp lists for 50k × 10).
- **Concrete failure case:** Unnecessarily slow Excel exports and full backups on large datasets.
- **How to fix:** Track `max_widths` during `_write_table`'s single pass and remove `_autosize`.
- **Verification:** `pytest tests/test_excel_service.py -q` and `tests/test_large_dataset.py`.
- **Status:** Fixed & Verified

### 17. `dashboard_summary()` opens 6 SQLite connections and runs the same query twice
- **Location:** `services/report_service.py:19-41`
- **Root cause:** Each card metric calls `database.fetch_value()` separately, opening/closing SQLite 6 times, scanning `books` twice, and counting active `book_issues` twice.
- **Concrete failure case:** Unnecessary disk open/scan overhead on every Dashboard refresh.
- **How to fix:** Open one connection, combine `SUM(total_quantity), SUM(available_quantity)` into one query, combine `issued_books` and `overdue_books` into one query, set `pending_returns = issued_books`, and catch `(sqlite3.Error, database.DatabaseError)`.
- **Verification:** `pytest tests/test_report_service.py -q`.
- **Status:** Fixed & Verified

---

## Minor Items (18–20)

### 18. `student_service.import_students_batch` does not update its `existing` dict
- **Location:** `services/student_service.py:255-276`
- **Root cause:** Calling `import_students_batch()` directly with two rows sharing a new `student_code` hits a unique constraint error because the first insert is not added to `existing`, and updates do not refresh `ex`.
- **Concrete failure case:** Direct batch import callers passing duplicate codes raise a database error instead of skipping/updating.
- **How to fix:** Update `ex` on `UPDATE` and insert the new entry into `existing[code]` using `cursor.lastrowid` on `INSERT`.
- **Verification:** New test in `tests/test_student_service.py`.
- **Status:** Fixed & Verified

### 19. `SettingsPage._save_settings` does not catch `database.DatabaseError`
- **Location:** `ui/settings_page.py:157-170`
- **Root cause:** Calling `utils.set_setting()` five times without catching `DatabaseError` leaves UI exceptions unhandled if the DB is read-only or locked.
- **Concrete failure case:** Saving settings while the DB file is locked crashes the slot instead of showing an error dialog.
- **How to fix:** Wrap `utils.set_setting()` calls in `try/except database.DatabaseError as exc` and show an error dialog before returning.
- **Verification:** Code inspection + offscreen import check.
- **Status:** Fixed & Verified

### 20. `BUILD.md` Inno Setup install path disagrees with `installer.iss`
- **Location:** `BUILD.md:59`
- **Root cause:** `BUILD.md` says the installer installs to `%LOCALAPPDATA%\Programs\School Library Management System\`, whereas `installer.iss` specifies `DefaultDirName={autopf}\{#MyAppName}` with `PrivilegesRequired=admin` (`C:\Program Files\School Library Management System\`).
- **Concrete failure case:** Documentation misleads maintainers/users looking for the installed executable.
- **How to fix:** Update `BUILD.md` line 59 to `C:\Program Files\School Library Management System\`.
- **Verification:** Review `BUILD.md` vs `installer.iss`.
- **Status:** Fixed & Verified


---

# Round 2 — Deep Parallel Codebase Audit (27 Verified Bugs)

**Date:** 2027-01-02  
**Method:** 4 parallel read-only domain audit agents (Core & Database, Business Services, IO & Packaging, UI & Threading) + live Python/SQLite/PySide6/openpyxl reproduction harness.

## Round 2 Summary Status Table

| # | Severity | Bug | Primary File(s) | Status |
|---|---|---|---|---|
| 1 | P0 Critical | `run_worker()` drops `finished`/`error` signals (10/10 reproduced), freezing UI & cursor | `ui/workers.py` | Fixed & Verified |
| 2 | P0 Critical | GUI Restore Backup fails on Windows due to cross-thread `close_connections()` | `app/database.py`, `services/backup_service.py` | Fixed & Verified |
| 3 | P0 Critical | `QTableView::item` stylesheet hides selection highlight & overdue `#FEF2F2` tint | `ui/theme.py`, `ui/table_helpers.py` | Fixed & Verified |
| 4 | P0 Critical | `stock_no` Excel header silently erases `stock_no` on import | `services/excel_service.py` | Fixed & Verified |
| 5 | P0 Critical | `closeEvent` races with active background workers & closes their DB handles | `ui/main_window.py`, `main.py`, `ui/workers.py` | Fixed & Verified |
| 6 | P1 High | Absent/blank `Total Quantity` in Excel import silently zeroes existing books | `services/excel_service.py`, `services/book_service.py` | Fixed & Verified |
| 7 | P1 High | Restoring a read-only `.db` backup permanently breaks live DB & fails rollback | `services/backup_service.py` | Fixed & Verified |
| 8 | P1 High | XML-illegal control characters crash all Excel exports & leak temp file | `services/excel_service.py` | Fixed & Verified |
| 9 | P1 High | `IssueBookPage` stale selection on search; selection slots use `currentIndex()` | `ui/issue_book_page.py`, `ui/return_book_page.py`, `ui/reports_page.py` | Fixed & Verified |
| 10 | P1 High | Invalid/empty `default_due_days` crashes Settings, Issue Book, and restore | `ui/settings_page.py`, `ui/issue_book_page.py`, `ui/main_window.py` | Fixed & Verified |
| 11 | P1 High | Unnormalized dates & whitespace `due_date` corrupt overdue checks & reports | `app/utils.py`, `app/validators.py`, `services/issue_service.py`, `services/report_service.py` | Fixed & Verified |
| 12 | P1 High | `_migrate_v1_to_v2()` picks `INACTIVE` `min(id)` over `ACTIVE` duplicate | `app/database.py` | Fixed & Verified |
| 13 | P1 High | `transaction()` lacks `BEGIN IMMEDIATE`; `return_book()` ignores `rowcount` & over-issued invariant | `app/database.py`, `services/issue_service.py` | Fixed & Verified |
| 14 | P1 High | `get_books()`/`get_students()` drop alphabetically earlier rows on `search + limit` | `services/book_service.py`, `services/student_service.py` | Fixed & Verified |
| 15 | P1 High | `import_students_batch()` duplicates legacy lowercase `student_code` rows | `services/student_service.py` | Fixed & Verified |
| 16 | P1 High | `create_safety_backup()` fallback copies raw WAL DB; uncaught `OSError` in promotion | `services/backup_service.py`, `ui/students_page.py` | Fixed & Verified |
| 17 | P1 High | `installer.iss` installs 64-bit exe in 32-bit mode (`Program Files (x86)`) | `installer.iss` | Fixed & Verified |
| 18 | P2 Medium | Uncaught `ServiceError`/`DatabaseError` in UI dialogs & refresh slots | `ui/books_page.py`, `ui/students_page.py`, `ui/settings_page.py`, `ui/main_window.py`, `ui/issue_book_page.py` | Fixed & Verified |
| 19 | P2 Medium | `import_books_batch()` ignores numeric `price=0` & crashes on non-string `stock_no` | `services/book_service.py` | Fixed & Verified |
| 20 | P2 Medium | `promote_classes()` fails on untrimmed `class_name` & double-mutates duplicate `from_class` | `services/student_service.py` | Fixed & Verified |
| 21 | P2 Medium | Formula round-trip (`=title`) lost, `#N/A` imported, dup headers overwrite, `1e20` `OverflowError` | `services/excel_service.py`, `app/validators.py` | Fixed & Verified |
| 22 | P2 Medium | `auto_backup_on_exit()` leaks corrupt `.tmp`; `_remove_wal_sidecars()` swallows `OSError` | `services/backup_service.py` | Fixed & Verified |
| 23 | P2 Medium | `get_students(division="a")` and `report_students(search="COMMERCE")` return `[]` | `services/student_service.py`, `services/report_service.py` | Fixed & Verified |
| 24 | P2 Medium | Sort indicator desyncs on `refresh()`; `ActionButtonsDelegate` fires on drag-release | `ui/table_helpers.py`, `ui/books_page.py`, `ui/students_page.py`, `ui/return_book_page.py` | Fixed & Verified |
| 25 | P2 Medium | Stale student history on `ReportsPage.refresh()`; blank `library_name` leaves stale brand | `ui/reports_page.py`, `ui/main_window.py` | Fixed & Verified |
| 26 | P2 Medium | Splash obscures startup error; PRAGMA leak; migration DDL autocommit; `LOCALAPPDATA=""`; `compute_book_key` `\|` collision; `resolve_dir` spaces/`/`; `fts_phrase` `\x00`; `return_book` blank remarks | `main.py`, `app/database.py`, `app/config.py`, `app/utils.py`, `services/issue_service.py` | Fixed & Verified |
| 27 | P2 Medium | `build_exe.bat` skips `.venv`; both `.bat` wipe `.venv\__pycache__`; `.spec` bundles `pandas`/`numpy`; `BUILD.md` outdated | `build_exe.bat`, `build_onefile.bat`, `school_library_management.spec`, `BUILD.md` | Fixed & Verified |

---

## Round 2 Detailed Bugs & Fix Plans

### 1. `run_worker()` drops `finished`/`error` signals (P0)
- **Location:** `ui/workers.py:47-84`
- **Verified:** Dropped **10/10** callbacks in live PySide6 test.
- **Root cause:** Local `worker = Worker(...)` uses Qt's default `autoDelete=True`; when `run()` finishes on the pool thread, C++ deletes `Worker` and destroys its unparented `WorkerSignals` before the queued signal runs on the main thread.
- **Fix:** Set `self.setAutoDelete(False)`, retain active workers in module-level `_active_workers`, discard them in `_done`/`_error`, always call `restoreOverrideCursor()`, and guard `parent` with `shiboken6.isValid()`.
- **Status:** Fixed & Verified

### 2. GUI Restore Backup fails on Windows via cross-thread `close_connections()` (P0)
- **Location:** `app/database.py:46-83`, `services/backup_service.py:206-222`, `ui/settings_page.py:249-255`
- **Verified:** `ServiceError: Restore failed while replacing the database file. (cause=PermissionError(13, 'Access is denied'))`.
- **Root cause:** `_thread_conn()` uses `check_same_thread=True`, so worker-thread `conn.close()` on the main thread's handle raises `ProgrammingError` (silently swallowed), leaving `library.db` locked and orphaning the handle from `_all_conns`.
- **Fix:** Open cached connections with `check_same_thread=False`, track `_conn_generation` so `_thread_conn()` invalidates closed handles on every thread, and increment `_conn_generation` inside `close_connections()`.
- **Status:** Fixed & Verified

### 3. `QTableView::item` stylesheet hides selection & overdue tint (P0)
- **Location:** `ui/theme.py:163-170`, `ui/return_book_page.py:76`
- **Verified:** Selected row pixel `#FFFFFF` (expected `#DBEAFE`); overdue row pixel `#E5E7EB` (expected `#FEF2F2`).
- **Root cause:** Styling `QTableView::item` without `:selected` overrides both `selection-background-color` and `Qt.BackgroundRole`.
- **Fix:** Remove `QTableView::item` from the stylesheet rule (keep `QTableWidget::item`), and fill `Qt.BackgroundRole` inside `BadgeDelegate.paint` and `ActionButtonsDelegate.paint` when unselected.
- **Status:** Fixed & Verified

### 4. `stock_no` Excel header silently wipes `stock_no` (P0)
- **Location:** `services/excel_service.py:135-137, 185-186`
- **Verified:** Importing header `stock_no` with `"NEW-100"` overwrote `"OLD-99"` with `None`.
- **Root cause:** `has_stock` checks `"stock_no"`, `_cell()` omits `"stock_no"`.
- **Fix:** Add `"stock_no"` to the `_cell()` header list.
- **Status:** Fixed & Verified

### 5. `closeEvent` races with active background workers (P0)
- **Location:** `ui/main_window.py:279-287`, `main.py:135-144`, `ui/workers.py:64-80`
- **Root cause:** `closeEvent` never waits for `QThreadPool.globalInstance().waitForDone()`, and DB-mutating page workers pass `self` instead of `self.main_window`.
- **Fix:** Wait for workers in `closeEvent` before `auto_backup_on_exit()`/`close_connections()`, retain `integrity_worker` safely with `isValid(window)`, and pass `self.main_window` for DB-mutating workers.
- **Status:** Fixed & Verified

### 6. Absent/blank `Total Quantity` zeroes existing books (P1)
- **Location:** `services/excel_service.py:150-166`, `services/book_service.py:387-416`
- **Verified:** Sheet without `Total Quantity` changed existing book quantity from `10` to `0`.
- **Fix:** Track `has_quantity` in `import_books` and preserve `existing_book["total_quantity"]` when absent/blank on update.
- **Status:** Fixed & Verified

### 7. Read-only `.db` backup permanently breaks live DB on Windows (P1)
- **Location:** `services/backup_service.py:209-243`
- **Verified:** `live_db_now_readonly=True` after failed restore and failed rollback.
- **Fix:** `os.chmod(temp_path, stat.S_IWRITE | stat.S_IREAD)` after copying backup, and ensure existing `DATABASE_PATH` is writable before `os.replace` in both step 3 and rollback.
- **Status:** Fixed & Verified

### 8. XML-illegal control characters crash Excel exports (P1)
- **Location:** `services/excel_service.py:458-493`
- **Verified:** `"Bad\x0bTitle"` raised `IllegalCharacterError`.
- **Fix:** Strip `openpyxl.cell.cell.ILLEGAL_CHARACTERS_RE` from exported strings and catch `OpenpyxlException` as `ServiceError`.
- **Status:** Fixed & Verified

### 9. Stale `IssueBookPage` selection & `currentIndex()` selection bug (P1)
- **Location:** `ui/issue_book_page.py:254-318`, `ui/return_book_page.py:231-271`, `ui/reports_page.py:288-291`
- **Verified:** `stale_after_search=True`, `stale_after_clear=True`.
- **Fix:** Reset `selected_student`/`selected_book` and cards in `_reload_students()`/`_reload_books()`; read `selectionModel().selectedRows()` instead of `currentIndex()` across all three pages.
- **Status:** Fixed & Verified

### 10. Invalid/empty `default_due_days` crashes Settings, Issue Book, and restore (P1)
- **Location:** `ui/settings_page.py:157`, `ui/issue_book_page.py:42`, `ui/main_window.py:249`
- **Verified:** `ValueError: invalid literal for int() with base 10: ''`.
- **Fix:** Add `utils.get_int_setting(key, default, min_val, max_val)` and use it everywhere `default_due_days` is read.
- **Status:** Fixed & Verified

### 11. Unnormalized dates & whitespace `due_date` corrupt overdue checks & reports (P1)
- **Location:** `app/utils.py:28-34`, `app/validators.py:107-135`, `services/issue_service.py:55-68`, `services/report_service.py:33-38, 252-284`
- **Verified:** `due_date="   "` triggered `overdue_books == 1`; `"2026-07-01garbage"` passed validation.
- **Fix:** Strict regex validation in `parse_date()`, reject falsy `0` in `validate_issue_dates`, canonicalize stored dates to `YYYY-MM-DD`, exclude `TRIM(due_date) = ''` in overdue SQL, strip `date_from`/`date_to` and compare `date_to + " 23:59:59"`.
- **Status:** Fixed & Verified

### 12. `_migrate_v1_to_v2()` picks `INACTIVE` duplicate over `ACTIVE` (P1)
- **Location:** `app/database.py:217-301`
- **Verified:** `surviving_status='INACTIVE'`, `dashboard={'total_books': 0, 'issued_books': 1}`.
- **Fix:** Prefer `status == 'ACTIVE'` when picking `canonical` in `_migrate_v1_to_v2()`.
- **Status:** Fixed & Verified

### 13. `BEGIN IMMEDIATE`, `return_book()` `rowcount`, over-issued invariant, `LOST`/`DAMAGED` message (P1)
- **Location:** `app/database.py:690-715`, `services/issue_service.py:104-126`
- **Verified:** Returning 1 of 3 active copies on `total=2` inflated `available_quantity` to `1`.
- **Fix:** Use explicit `BEGIN IMMEDIATE` in `transaction()`; check `updated.rowcount == 1`; recompute `available_quantity = MAX(0, total_quantity - remaining_issued)`; emit distinct error message for `LOST`/`DAMAGED`.
- **Status:** Fixed & Verified

### 14. `get_books()`/`get_students()` drop alphabetically earlier matches on `search + limit` (P1)
- **Location:** `services/book_service.py:29-67`, `services/student_service.py:32-68`
- **Verified:** `get_books(search="Math", limit=3)` dropped `"Algebra Math"`.
- **Fix:** Always use `ORDER BY s.name ASC` in `student_service`; in `book_service`, probe FTS5 match count up to 5001 so ≤5000 matches sort in SQL alphabetically, and use `ORDER BY b.title ASC LIMIT ?` for 1–2 char `LIKE`.
- **Status:** Fixed & Verified

### 15. `import_students_batch()` duplicates legacy lowercase `student_code` rows (P1)
- **Location:** `services/student_service.py:224-243`
- **Verified:** Importing `"LEGACY1"` alongside `'legacy1'` inserted a duplicate row.
- **Fix:** Query `WHERE UPPER(student_code) IN (...)`.
- **Status:** Fixed & Verified

### 16. `create_safety_backup()` fallback raw WAL copy & uncaught `OSError` in promotion (P1)
- **Location:** `services/backup_service.py:42-82`, `ui/students_page.py:321-327`
- **Fix:** Wrap `os.makedirs`/`shutil.copy2` in `ServiceError`, and call `database.close_connections()` before the fallback copy.
- **Status:** Fixed & Verified

### 17. `installer.iss` installs 64-bit exe in 32-bit mode (P1)
- **Location:** `installer.iss:8-24`
- **Fix:** Add `ArchitecturesAllowed=x64compatible` and `ArchitecturesInstallIn64BitMode=x64compatible`.
- **Status:** Fixed & Verified

### 18. Uncaught `ServiceError`/`DatabaseError` in UI dialogs & refresh slots (P2)
- **Locations:** `ui/books_page.py:107`, `ui/students_page.py:163`, `ui/settings_page.py:154,168`, `ui/main_window.py:255-261`, `ui/issue_book_page.py:42`
- **Fix:** Wrap all listed calls in `try/except (ServiceError, database.DatabaseError)`.
- **Status:** Fixed & Verified

### 19. `import_books_batch()` ignores numeric `price=0` & crashes on int `stock_no` (P2)
- **Location:** `services/book_service.py:326-342`
- **Verified:** `price_0_ignored=True`, `int_stock_AttributeError=True`.
- **Fix:** Check `price_raw is not None` and convert `stock_no` via `str(...)` before `.strip()`.
- **Status:** Fixed & Verified

### 20. `promote_classes()` untrimmed `class_name` & duplicate `from_class` mappings (P2)
- **Location:** `services/student_service.py:372-490`
- **Verified:** Duplicate `"5"` mapping returned `{'promoted': 1, 'graduated': 1}` on the same student.
- **Fix:** Group by `TRIM(s.class_name)` in `get_class_summary()`, reject duplicate `from_class` in `promote_classes()`, and match `TRIM(class_name) = ?`.
- **Status:** Fixed & Verified

### 21. Excel formula round-trip loss, `#N/A` literal text, dup headers, `1e20` `OverflowError` (P2)
- **Location:** `services/excel_service.py:91-162, 492-493`, `app/validators.py:42-52`
- **Verified:** `"=E=mc^2"` read back as `None`; `"#N/A"` imported literally; `validate_quantity("99999999999999999999")` passed.
- **Fix:** Store leading `=` data strings as `data_type='s'`, treat Excel error tokens as empty, keep first column on duplicate headers, reject `bool` and quantities > `1_000_000_000`.
- **Status:** Fixed & Verified

### 22. `auto_backup_on_exit()` corrupt `.tmp` leak & silent `_remove_wal_sidecars()` (P2)
- **Location:** `services/backup_service.py:121-145, 273-281`
- **Verified:** Corrupt `.tmp` broke `auto_backup_on_exit()`.
- **Fix:** Pre-remove and clean `tmp_dest` on `sqlite3.Error` (and partial `dest` in `backup_database`), and raise `ServiceError` in `_remove_wal_sidecars(strict=True)` during restore step 3.
- **Status:** Fixed & Verified

### 23. `get_students(division="a")` & `report_students(search="COMMERCE")` miss matches (P2)
- **Location:** `services/student_service.py:28-30`, `services/report_service.py:139-147`
- **Verified:** Both returned `[]`.
- **Fix:** Filter `UPPER(TRIM(s.division)) = ?` in `get_students`; add `OR division LIKE ? ESCAPE '\'` in `report_students`.
- **Status:** Fixed & Verified

### 24. Sort indicator desync & `ActionButtonsDelegate` drag-release click (P2)
- **Location:** `ui/table_helpers.py:48-51, 189-196`, `ui/books_page.py:217`, `ui/students_page.py:446`, `ui/return_book_page.py:227-229`
- **Verified:** `refresh()` reverted row order while header arrow stayed on col 7 DESC.
- **Fix:** Remember and re-apply sort state in `DictTableModel.set_rows()`, reset initial sort indicator to `-1`, track `MouseButtonPress` in `ActionButtonsDelegate`, and pass `rec` directly in `ReturnBookPage._return_record()`.
- **Status:** Fixed & Verified

### 25. Stale student history on `ReportsPage.refresh()` & blank `library_name` (P2)
- **Location:** `ui/reports_page.py:222-286`, `ui/main_window.py:255-270`
- **Fix:** Clear main table and disable Export in `ReportsPage._search_students()`; fall back to `"School Library"` / `"DVNS"` when empty in `MainWindow`.
- **Status:** Fixed & Verified

### 26. Core utility & startup edge bugs (P2)
- **Locations:** `main.py:113-131`, `app/database.py:59-63, 120-126, 625-636`, `app/config.py:23-27`, `app/utils.py:107-151`, `services/issue_service.py:114`
- **Verified:** `key_collide=True`, `resolve_dir_spaces=True`, `fts_nul_err=True`.
- **Fix:** Close splash on startup error; wrap `_configure_connection()` in `try/except`; explicit `BEGIN`/`COMMIT`/`ROLLBACK` in `_run_migrations()`; `LOCALAPPDATA or Path.home()`; escape `\` and `|` in `compute_book_key()`; strip whitespace and leading `/\` in `resolve_dir()`; handle `0` and strip `\x00` in `fts_phrase()`/`like_pattern()`; trim/preserve blank `remarks` in `return_book()`.
- **Status:** Fixed & Verified

### 27. Build & packaging bugs (P2)
- **Locations:** `build_exe.bat`, `build_onefile.bat`, `school_library_management.spec`, `BUILD.md`
- **Fix:** Activate `.venv` in `build_exe.bat`; scope `__pycache__`/`.pyc` cleanup to `app services ui tests`; add `"pandas"`, `"numpy"` to `excludes` in `school_library_management.spec`; update `BUILD.md` single-file section.
- **Status:** Fixed & Verified



---

# Round 3 — Ponytail Audit (Assistant + Import/Restore)

**Date:** 2027-01-02
**Method:** Full read of app/services/ui, 275 non-slow tests (all passing before changes), plus live reproduction on a temporary database.
**Assumed Load:** Same as above (single librarian, 10k books / 10k students / 50k issues).

| # | Severity | Bug | Primary File(s) | Status |
|---|---|---|---|---|
| R3-1 | Must fix | Blank `Stock no` cells in Excel import erase existing stock numbers | `services/book_service.py` | Withdrawn — intentional (`test_blank_stock_no_clears_existing`: blank cell = clear) |
| R3-2 | Must fix | Restore skips rollback when removing `-wal`/`-shm` fails | `services/backup_service.py` | Fixed & Verified |
| R3-3 | Must fix | Assistant: "history books" treated as student lookup; titles with "Graduate"/"drop"/"remove" blocked | `services/assistant_service.py` | Fixed & Verified |
| R3-4 | Must fix | Assistant typo-corrector rewrites title words ("The Novice" -> "notice") | `services/assistant_service.py` | Fixed & Verified |
| R3-5 | Must fix | Assistant loses Division `A` when more words follow ("class 10 A books") | `services/assistant_service.py` | Fixed & Verified |
| R3-6 | Must fix | Pronoun memory rewrites "Her Story"/"IT" and crashes on backslash titles | `services/assistant_service.py` | Fixed & Verified |
| R3-7 | Must fix | `class_name` filter is case-sensitive ("lkg" vs "LKG") | `services/student_service.py` | Fixed & Verified |
| R3-8 | Must fix | Assistant drawer does not catch DB errors; exports fetch rows on UI thread and leave window enabled | `ui/assistant_drawer.py`, `ui/books_page.py`, `ui/students_page.py`, `ui/reports_page.py` | Fixed & Verified |
| R3-9 | Should fix | Untracked, unwired NLU model (`services/nlu_model.py`, `ml/`, `assets/assistant_model.json.gz`) is required by both PyInstaller specs | specs, `app/config.py` | Open — NLU is now being wired in by separate in-progress work; decide before release |
| R3-10 | Should fix | Assistant: dead `_handle_book_search`; "books in Fiction category" lists all categories; "who returned books today" returns summary; single-letter IDs (`S001`) not parsed | `services/assistant_service.py` | Fixed & Verified (split into modules left open) |
| R3-11 | Should fix | `report_students` / `report_most_issued_books` use `LIKE '%x%'` full scans despite FTS indexes | `services/report_service.py` | Open |
| R3-12 | Should fix | Dead `make_badge` / `badge_in_cell` | `ui/theme.py` | Fixed & Verified |
| R3-13 | Should fix | Assistant "return" loads every active issue and fuzzy-scans it on the GUI thread | `services/assistant_service.py` | Open |
| R3-14 | Nice to have | Export-row dicts duplicated across assistant handlers | `services/assistant_service.py` | Open |

## R3-1. Blank `Stock no` cells erase existing stock numbers — WITHDRAWN
- The existing test `tests/test_excel_service.py::test_blank_stock_no_clears_existing` documents this as a deliberate rule (a present-but-blank column is how a librarian clears a stock number). The behaviour is left unchanged.
- **Location:** `services/book_service.py:392-400` (`import_books_batch`)
- **Root cause:** `has_stock` is true whenever the sheet has a stock column header. For an existing book, `stock_no` is only preserved when `has_stock` is false, so an empty cell writes `NULL`. `price` and `total_quantity` already keep the old value on blank cells.
- **Concrete failure:** Book has `stock_no="STK-100"`; importing a row with `Stock no` blank gives `stock_no=None` (reproduced).
- **Fix:** For existing books, keep the old `stock_no` when the cell is blank.
- **Verification:** New test in `tests/test_book_service.py`.

## R3-2. Restore skips rollback when WAL cleanup fails
- **Location:** `services/backup_service.py:267-294`
- **Root cause:** `_remove_wal_sidecars(strict=True)` sits outside the `try` that rolls back from the safety backup.
- **Concrete failure:** Antivirus locks `library.db-wal`; restore raises `ServiceError` with the restored DB in place and a stale WAL beside it, which SQLite may replay onto the restored file.
- **Fix:** Run the sidecar cleanup inside the same rollback-protected block and catch `ServiceError` too.
- **Verification:** New test in `tests/test_backup_service.py` that makes sidecar removal fail and asserts the original data is back.

## R3-3. Assistant safety filter and "history" routing are too broad
- **Location:** `services/assistant_service.py` `_check_safety_block`, `handle_query` student-lookup branch
- **Root cause:** Destructive verbs (`graduate`, `drop`, `remove`...) are matched anywhere in the message, and any message containing `history` goes to student lookup.
- **Concrete failure:** "issue The Graduate to STU001" -> "Graduating classes is disabled"; "history books" -> "I couldn't find a student matching 'history books'".
- **Fix:** Only block when the destructive verb is the first word (or follows "please/can you"), and route "history" to student lookup only when no book/category words are present.
- **Verification:** New tests; existing safety tests must still pass.

## R3-4. Typo corrector rewrites title words
- **Location:** `services/assistant_service.py:166-225` (`normalize_query`)
- **Root cause:** Fuzzy matching against command words is applied to every token.
- **Concrete failure:** "The Novice" -> "the notice" (drafts an overdue notice); "White Fang" -> "write fang"; "Looking Glass" -> "looking class".
- **Fix:** Fuzzy-correct only the first word (the command word). Other tokens are kept as typed.
- **Verification:** New test; existing typo tests (`overdu boks`, `isue`, `retrn`) must still pass — they start with a command word or rely on exact vocab words like `boks`. Words in later positions that are in vocabulary are still lower-cased and kept.

## R3-5. Division lost when extra words follow
- **Location:** `services/assistant_service.py` `_extract_class_division` and the overdue/pending/notice call sites in `handle_query`
- **Root cause:** Handlers re-parse the already lower-cased `norm` text, where "A" became "a" and is ignored when a word follows.
- **Concrete failure:** "overdue class 10 A books" returns both 10 A and 10 B (reproduced: 2 rows, expected 1).
- **Fix:** Pass the class/division parsed from the raw text into the three handlers.
- **Verification:** New test.

## R3-6. Pronoun expansion corrupts titles and crashes
- **Location:** `services/assistant_service.py:1411-1424`
- **Root cause:** `re.sub` with a raw replacement string (backslashes are escapes) and pronouns replaced anywhere.
- **Concrete failure:** "issue Her Story to STU002" after viewing Rahul becomes "issue STU001 Story ..."; a last book titled `A\1B` raises `re.PatternError` (reproduced).
- **Fix:** Use a function replacement, and only replace a pronoun when it is in a reference slot (`to him/her`, `his/her book`, `issue it`, `this/that book|student`).
- **Verification:** New tests; the multi-turn memory test must still pass.

## R3-7. Case-sensitive class filter
- **Location:** `services/student_service.py:24-26`
- **Fix:** Compare `LOWER(TRIM(class_name)) = LOWER(TRIM(?))`.
- **Concrete failure:** "list class lkg students" with stored "LKG" returns nothing (reproduced).

## R3-8. Assistant drawer and export handlers
- **Location:** `ui/assistant_drawer.py` `submit_query`, `_export_response`; `ui/books_page.py`, `ui/students_page.py`, `ui/reports_page.py` export handlers
- **Root cause:** `handle_query` can raise `ServiceError`/`DatabaseError` but the slot does not catch it. Exports run `get_books()`/`get_students()` on the UI thread before starting the worker and pass `self` (not the main window) so other pages stay clickable.
- **Fix:** Catch errors in `submit_query` and show them in a chat bubble; pass `self.main_window` to `run_worker` for exports.
- **Verification:** New offscreen UI test forcing an error in `handle_query`.
- **Note:** Moving the row fetch fully into the worker is left as follow-up; the window-disable part is fixed.

## R3-9. Unwired NLU model is required by the builds (open)
- **Location:** `services/nlu_model.py`, `ml/`, `assets/assistant_model.json.gz` (all untracked), `school_library_management*.spec`
- **Problem:** `assistant_service` never imports `nlu_model`; no tests. A clean checkout fails PyInstaller because the `.gz` is missing.
- **Options:** (a) wire it in with tests and commit the asset; (b) drop it from the specs until ready. Not changed because it is unfinished user work.

## R3-10. Assistant routing gaps and dead code
- Delete dead `_handle_book_search`.
- "books in Fiction category" should list Fiction books: when a category word is combined with a known category name, search books by that category.
- "who returned books today" should match `returned today`: extend the date regex to allow `who returned ... today`.
- Student code regex should accept one-letter prefixes (`S001`).
- Splitting the 2,200-line file by job is recommended but not done (pure refactor, high churn).

## R3-11 / R3-13 / R3-14 (open)
- R3-11: use `students_fts` / `books_fts` for 3+ character searches in the two reports.
- R3-13: in `_handle_return_intent`, pass the student query into `_query_issues_filtered` before fuzzy matching.
- R3-14: extract `_issue_export_rows` / `_book_export_rows` helpers.

## R3-12. Dead badge helpers
- Delete `make_badge` and `badge_in_cell` from `ui/theme.py` (zero callers; `BadgeDelegate` is used instead). `_BADGE_STYLES` stays.


---

# Round 4 — Full Parallel Codebase & Live Build Audit (24 Verified Bugs)

**Date:** 2027-01-02  
**Method:** 5 parallel read-only audit agents (Core & Build, Core Services, Backup & Excel, AI Assistant & ML, PySide6 UI) + live isolated Python/SQLite/PySide6/openpyxl reproduction + live PyInstaller one-folder build, isolated `.exe` smoke test, and Inno Setup 6 compilation.  
**Assumed Load:** Single librarian on one Windows PC with up to tens of thousands of books, students, and issue records, plus background `QThreadPool` workers running imports, exports, backups, and AI replies.

## Round 4 Summary Status Table

| # | Severity | Issue | Primary File(s) | Status |
|---|---|---|---|---|
| R4-1 | Must fix | Backup restore fails when live DB is corrupted (`create_safety_backup` reads settings before `try`) | `services/backup_service.py` | Fixed & Verified |
| R4-2 | Must fix | Restore accepts future `user_version`, missing `library_stats`, and hostile triggers; `initialize_database` accepts newer `user_version` | `services/backup_service.py`, `app/database.py` | Fixed & Verified |
| R4-3 | Must fix | Importing a student sheet without Class or Division wipes those fields to `NULL` | `services/excel_service.py`, `services/student_service.py` | Fixed & Verified |
| R4-4 | Must fix | `delete_student` with a `DAMAGED` book leaves `available_quantity` low; book/student writes & batch imports have check-then-write races | `services/student_service.py`, `services/book_service.py` | Fixed & Verified |
| R4-5 | Must fix | `ReturnBookPage` keeps stale hidden selection & enabled Confirm Return button after clicking "Overdue Only" | `ui/return_book_page.py` | Fixed & Verified |
| R4-6 | Must fix | `StudentsPage` silently sorts by `status` on load due to negative `-1` sort index | `ui/table_helpers.py`, `ui/students_page.py` | Fixed & Verified |
| R4-7 | Must fix | Books search box advertises `stock no` but `book_service.get_books()` never searches `stock_no` | `services/book_service.py`, `ui/books_page.py` | Fixed & Verified |
| R4-8 | Must fix | `dashboard_summary()["unique_titles"]` counts `INACTIVE` books while `total_books`/`available_books` count only `ACTIVE` | `services/report_service.py` | Fixed & Verified |
| R4-9 | Must fix | Excel exports emit live `<f>` formulas in headers/metadata and leave `+`/`-`/`@`/`\t`/`\r` cells unguarded | `services/excel_service.py` | Fixed & Verified |
| R4-10 | Must fix | Unvalidated `ollama_url` allows `file://`, remote SSRF, system proxy hijacking, and unbounded response reads | `services/local_llm_service.py` | Fixed & Verified |
| R4-11 | Must fix | Assistant crashes on Clear during AI reply (`RuntimeError`), huge book quantities (`OverflowError`), and `null` AI tool args (`TypeError`); `stage_add_book` mangles titles containing `"by"` | `ui/assistant_drawer.py`, `services/local_llm_service.py` | Fixed & Verified |
| R4-12 | Must fix | Assistant mangles normal Indian/English names (`Nikhil`/`Sunil`/`Vishnu`/`Civil Engineering`/`Claude Shannon`), forgets `ctx.last_student` on name lookups, and fails Manglish price & polite write queries | `services/assistant_service.py` | Fixed & Verified |
| R4-13 | Must fix | Retired worker threads leak SQLite connections in strong `_all_conns` set; `_thread_conn()` generation-stamping race with `close_connections()` | `app/database.py` | Fixed & Verified |
| R4-14 | Must fix | `QLabel` and `QMessageBox` default to `Qt.AutoText`, causing HTML/rich-text injection and collapsed newlines | `ui/theme.py`, `ui/assistant_drawer.py`, `ui/main_window.py`, `ui/students_page.py`, `ui/issue_book_page.py`, `ui/return_book_page.py`, `ui/promotion_dialogs.py` | Fixed & Verified |
| R4-15 | Should fix | Exported spreadsheets cannot be re-imported (header on Row 5 vs Row 1); Excel formula errors (`#REF!`, `#VALUE!`, `#N/A`) import silently as `0`/blank; 0-sheet/Chartsheet crashes `_open_workbook()` | `services/excel_service.py` | Fixed & Verified |
| R4-16 | Should fix | Reports, Ollama checks, large Excel exports, and Year-End Promotion backup/preview block the UI main thread | `ui/reports_page.py`, `ui/settings_page.py`, `ui/books_page.py`, `ui/students_page.py`, `ui/promotion_dialogs.py` | Fixed & Verified |
| R4-17 | Should fix | Timestamped same-day returns fail CHECK constraint; `ReportsPage` debounce timer wipes switched report; inline Return borrows another row's date/remarks; `reload_after_restore()` leaves stale mode badge | `services/issue_service.py`, `ui/reports_page.py`, `ui/return_book_page.py`, `ui/main_window.py` | Fixed & Verified |
| R4-18 | Should fix | Missing SQLite indexes (`idx_issues_active_book`, `idx_students_code_upper`), `report_students` ignores `students_fts`, and `PRAGMA optimize` is never run | `database/schema.sql`, `app/database.py`, `services/report_service.py` | Fixed & Verified |
| R4-19 | Should fix | Three existing DB tests are vacuous/incomplete; zero tests for `quick_check()`, R4 regressions, and non-assistant UI screens | `tests/test_database.py`, `tests/test_round4_regressions.py` | Fixed & Verified |
| R4-20 | Nice to have | Dead code (`LogoLabel`, unused QSS, `NAV_ITEMS`, unused `MainWindow` properties, dead `IssueBookPage` widgets, `find_by_normalized_key`), duplicate `idx_students_code` index, and duplicate backup/report/assistant helpers | `ui/theme.py`, `ui/main_window.py`, `ui/table_helpers.py`, `ui/issue_book_page.py`, `services/book_service.py`, `services/backup_service.py`, `services/report_service.py`, `services/assistant_service.py`, `database/schema.sql` | Fixed & Verified |
| R4-21 | Must fix | Frozen `.exe` fails to start when `logs` folder or log file cannot be opened (uncaught `OSError` in `_setup_logging()`) | `main.py` | Fixed & Verified |
| R4-22 | Should fix | `build_exe.bat` masks Inno Setup `ISCC.exe` failures and still exits `0` | `build_exe.bat` | Fixed & Verified |
| R4-23 | Should fix | Build bundles 54+ MB of unused Qt modules, duplicate OpenSSL DLLs, and ambient `lxml`; `school_library_management.spec` omits `et_xmlfile` | `school_library_management.spec`, `school_library_management_onefile.spec` | Fixed & Verified |
| R4-24 | Should fix | `installer.iss` omits `SetupIconFile` and `PrivilegesRequiredOverridesAllowed=dialog`; `README.md` filename mismatches; minor `.bat` cleanup | `installer.iss`, `README.md`, `build_exe.bat`, `build_onefile.bat` | Fixed & Verified |

*(Note: `package.json`, `opencode.json`, and `package-lock.json` are intentionally left intact because they are used for the local OpenCode/ponytail tooling in this workspace.)*

---

## Round 4 Detailed Bugs & Fix Plans

### R4-1. Backup restore fails when the live database is corrupted (Must fix)
- **Location:** `services/backup_service.py:L83-L106`
- **Root cause:** `create_safety_backup()` calls `utils.get_setting("backup_path", "")` before entering any `try/except`, and `backup_database()` writes `last_backup_at` to the dying live DB.
- **Verified repro:** Overwrite live `library.db` with invalid bytes, then call `backup_service.restore_database(good_bk)` -> fails with `DatabaseError: Could not open database: file is not a database`.
- **Fix:** Add `get_backup_dir()` wrapping `utils.get_setting("backup_path", "")` in `try/except database.DatabaseError` (falling back to `config.BACKUPS_DIR`). Extract `_sqlite_backup_atomic(dest)` with `.tmp` + `os.replace`, add `update_metadata: bool = True` to `backup_database()`, and catch `(ServiceError, database.DatabaseError)` in `create_safety_backup()`.
- **Verification:** `pytest tests/test_backup_service.py` + `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-2. Restore accepts future/malformed/hostile SQLite files; `initialize_database()` accepts newer `user_version` (Must fix)
- **Location:** `services/backup_service.py:L221-L242`, `app/database.py:L166-L195`
- **Root cause:** `restore_database()` opens `backup_path` read-write and checks only 5 table names. `initialize_database()` never rejects `user_version > SCHEMA_VERSION`.
- **Verified repro:** A backup with `PRAGMA user_version = 99`, dropped `library_stats`, and a hidden `AFTER INSERT ON settings` trigger passed restore, executed the trigger (`PWNED` logged), and crashed `dashboard_summary()`.
- **Fix:** Reject `books_exists and version > SCHEMA_VERSION` in `initialize_database()`. Open backup via read-only immutable URI (`?mode=ro&immutable=1`), validate `user_version <= SCHEMA_VERSION`, verify required baseline columns (and v7+ tables when `user_version >= 7`), reject any views, and allowlist only known app triggers.
- **Verification:** `pytest tests/test_database.py tests/test_backup_service.py tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-3. Importing a student sheet without Class or Division wipes those fields (Must fix)
- **Location:** `services/excel_service.py:L256-L315`, `services/student_service.py:L255-L285`
- **Root cause:** `import_students()` always emits `class_name=""` and `division=""` when those columns are absent, and `import_students_batch()` unconditionally overwrites DB values with `None`.
- **Verified repro:** Import `["Student ID", "Student Name"]` for existing student `STU001` (`10`, `A`) -> `class_name=None, division=None`.
- **Fix:** Pass `has_class` and `has_division` flags from `import_students()` and keep existing DB values when absent.
- **Verification:** `pytest tests/test_excel_service.py tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-4. `delete_student` with a `DAMAGED` book leaves `available_quantity` low; book/student writes can race (Must fix)
- **Location:** `services/student_service.py:L150-L170`, `services/student_service.py:L213-L295`, `services/book_service.py:L164-L245`, `services/book_service.py:L305-L450`
- **Root cause:** `delete_student()` deletes `DAMAGED` rows without recomputing `books.available_quantity`. `update_book()`, `delete_book()`, `delete_student()`, and both batch imports perform read-checks outside `database.transaction()`.
- **Verified repro:** Issue copy of book (`total=2, avail=1`), `mark_damaged`, `delete_student` -> `total=2, avail=1, unavailable_rows=0`.
- **Fix:** Move each read-check-write inside a single `with database.transaction() as conn:` block, and recompute `available_quantity` for books whose `DAMAGED` rows are deleted in `delete_student()`.
- **Verification:** `pytest tests/test_student_service.py tests/test_book_service.py tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-5. `ReturnBookPage` keeps stale hidden selection after clicking "Overdue Only" (Must fix)
- **Location:** `ui/return_book_page.py:L318-L320`, `ui/return_book_page.py:L345-L373`
- **Root cause:** `self.model.set_rows()` resets view selection without emitting `selectionChanged`, leaving `selected_issue` and `return_button` enabled.
- **Verified repro:** Select `NonOverdue`, click "Overdue Only" -> `visible_rows=1, selected_book='NonOverdue', btn_enabled=True`.
- **Fix:** Reset `self.selected_issue = None`, disable `self.return_button`, and call `self._clear_detail()` at the start of `_apply_rows()`.
- **Verification:** Offscreen PySide6 test in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-6. `StudentsPage` silently sorts by `status` on load due to `-1` sort index (Must fix)
- **Location:** `ui/table_helpers.py:L59-L67`, `ui/table_helpers.py:L131-L143`, `ui/students_page.py:L408-L413`
- **Root cause:** `header.setSortIndicator(-1, ...)` calls `DictTableModel.sort(-1, ...)`, storing `_sort_col = -1`. In `_sort_key`, `keys[-1]` indexes `"status"`.
- **Verified repro:** Load Students with `Status: All` -> `_sort_col=-1`, order `['Meera', 'Rahul', 'Aaron']` (`ACTIVE` before `INACTIVE`).
- **Fix:** In `DictTableModel.sort()`, if `column < 0`, set `self._sort_col = None` and return. Guard `0 <= col < len(keys)` in `StudentsPage._sort_key()`.
- **Verification:** Offscreen PySide6 test in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-7. Books search box promises stock number search but never searches `stock_no` (Must fix)
- **Location:** `services/book_service.py:L30-L60`, `ui/books_page.py:L207`
- **Root cause:** `books_fts` and short-query `LIKE` only search `title`, `author`, `category`.
- **Verified repro:** Add book with `stock_no='STK-001'`, call `book_service.get_books(search='STK-001')` -> `0` results.
- **Fix:** Include `OR b.stock_no LIKE ? ESCAPE '\\'` in both the FTS and short-query `LIKE` branches of `book_service.get_books()`.
- **Verification:** `pytest tests/test_book_service.py tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-8. `dashboard_summary()["unique_titles"]` counts `INACTIVE` books (Must fix)
- **Location:** `services/report_service.py:L37-L40`
- **Root cause:** Query omits `WHERE status = 'ACTIVE'`, unlike `library_stats`.
- **Verified repro:** 1 active book (qty 2) + 1 inactive book (qty 5) -> `total_books=2, unique_titles=2`.
- **Fix:** Filter `WHERE status = 'ACTIVE'` in `unique_titles`.
- **Verification:** `pytest tests/test_report_service.py tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-9. Excel exports emit live `<f>` formulas in headers/metadata and leave `+`/`-`/`@` cells unguarded (Must fix)
- **Location:** `services/excel_service.py:L329-L360`, `services/excel_service.py:L508-L555`
- **Root cause:** Metadata/title/header cells don't set `data_type = "s"`, and data cells only guard leading `=`, missing `+`, `-`, `@`, `\t`, `\r` and leading whitespace.
- **Verified repro:** `school_name='=HYPERLINK("http://evil","Click")'` and title `'+cmd|calc'` -> live `<f>` tag in `sheet1.xml` (`True`), `quotePrefix` (`False`).
- **Fix:** Route all title, metadata, header, and data cells through `_safe_cell()` setting `data_type = "s"` and `quotePrefix = True` on formula-like prefixes.
- **Verification:** XML inspection test in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-10. Unvalidated `ollama_url` allows `file://`, remote SSRF, proxy hijacking, and unbounded reads (Must fix)
- **Location:** `services/local_llm_service.py:L249-L290`
- **Root cause:** `_http_json()` calls `urllib.request.urlopen()` directly with no scheme/host validation, no response size cap, and default proxy handling.
- **Fix:** Add `_validate_ollama_url()` restricting to `http`/`https` on loopback (`localhost`, `127.0.0.1`, `::1`), bypass system proxies with `ProxyHandler({})`, and cap response reads at 2 MB.
- **Verification:** Unit tests in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-11. Assistant crashes on Clear during AI reply, huge quantities, and `null` AI tool args; title mangling (Must fix)
- **Location:** `ui/assistant_drawer.py:L149`, `ui/assistant_drawer.py:L520-L615`, `services/local_llm_service.py:L304-L410`, `services/local_llm_service.py:L515-L522`
- **Verified repros:**
  - `clear_chat()` + `DeferredDelete` -> `_remove_widget(thinking)` raises `RuntimeError: Internal C++ object (PySide6.QtWidgets.QFrame) already deleted`.
  - `add book Test qty 9999999999` -> `_ConfirmationCard` raises `OverflowError`.
  - `_execute_tool("get_stock", {"threshold": None}, ctx)` -> `TypeError`.
  - `_execute_tool("stage_add_book", {"title": "Stand by Me", ...}, ctx)` -> staged `title='Stand'`.
- **Fix:** Guard `submit_query()` while busy, add `_query_gen` and `_is_valid()` checks in `_finish`/`_error`/`_remove_widget`; clamp `QSpinBox` quantity and `price`; safely coerce non-dict/`None` tool args, construct `PendingAction` directly for `stage_add_book`/`stage_add_student`, use `raw_decode` in `_parse_fallback_tool_call()`, and catch `(TypeError, AttributeError)` in `ask_with_fallback()`.
- **Verification:** Tests in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-12. Assistant mangles Indian/English names, forgets name-based `ctx.last_student`, fails Manglish/polite queries (Must fix)
- **Location:** `services/assistant_service.py:L423-L456`, `L790-L810`, `L1766-L1792`, `L2535-L2545`, `L2674-L2687`
- **Verified repros:**
  - `_clean_manglish_entity`: `Nikhil -> Nikh`, `Sunil -> Sun`, `Vishnu -> Vish`, `Civil Engineering -> Civ Engineering`, `Claude Shannon -> Cla Shannon`.
  - `what books does STU002 have` then `what books does Rahul have` -> `ctx.last_student` stays `STU002`.
  - `300 roopakku thazhe ulla books` -> `"I couldn't find..."`.
  - `add a new book Clean Code` -> `title='new book Clean Code'`.
- **Fix:** Try unstripped entity lookup first and strip Manglish suffixes only as fallback; pass `ctx` into `_handle_student_lookup()` to always update `ctx.last_student`; add Manglish price patterns; strip full leading command phrases via regex in add-book/add-student handlers.
- **Verification:** Tests in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-13. Retired worker threads leak SQLite connections; generation-stamping race (Must fix)
- **Location:** `app/database.py:L21-L105`
- **Verified repro:** 5 short-lived threads calling `fetch_value('SELECT 1')` leave `len(database._all_conns) == 5` after join. `_thread_conn()` re-reads `_conn_generation` *after* `sqlite3.connect()`.
- **Fix:** Wrap connections in weak-referenced `_ConnHolder` objects inside `weakref.WeakSet()` with `__del__` closing the handle. Snapshot `open_gen` and `target_path` before `sqlite3.connect()` and discard/retry if changed before registration.
- **Verification:** Multi-thread test in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-14. `QLabel` and `QMessageBox` default to `Qt.AutoText` (Must fix)
- **Location:** `ui/theme.py:L712-L789`, `ui/assistant_drawer.py`, `ui/main_window.py`, `ui/students_page.py`, `ui/issue_book_page.py`, `ui/return_book_page.py`, `ui/promotion_dialogs.py`
- **Verified repro:** `QLabel("<b>Bold</b>").textFormat() == TextFormat.AutoText`.
- **Fix:** Call `setTextFormat(Qt.PlainText)` inside `_style_message_box()` and on dynamic user-data `QLabel` widgets.
- **Verification:** Offscreen PySide6 test in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-15. Exported Excel cannot be re-imported; formula errors import silently as `0`; 0-sheet/Chartsheet crash (Should fix)
- **Location:** `services/excel_service.py:L99-L295`, `L557-L575`
- **Verified repro:** Re-importing `export_books()` output yields `imported=0, updated=0, skipped=3`. Row with `#REF!`, `#VALUE!`, `#N/A` imports as `imported=1, errors=0, qty=0, price=0.0`.
- **Fix:** Scan rows 1–10 in `_header_map()` for expected headers (and select preferred `"Books"`/`"Students"` sheet in `_open_workbook()`, handling 0 sheets / Chartsheets safely). Detect Excel error tokens before `_cell()` swallows them and record row errors.
- **Verification:** Tests in `tests/test_excel_service.py` and `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-16. Reports, Ollama checks, large exports, and Promotion wizard block the UI main thread (Should fix)
- **Location:** `ui/reports_page.py`, `ui/settings_page.py`, `ui/books_page.py`, `ui/students_page.py`, `ui/promotion_dialogs.py`
- **Fix:** Dispatch report generation (with monotonic request counter), Ollama model refresh/connection test, and unbounded Excel export fetches via `run_worker()`; `YearEndPromotionWizard._run_promotion` disables `run_btn`, shows a wait cursor, and catches `DatabaseError` while remaining synchronous to preserve the modal dialog/test contract. Cache `_full_plan` in `YearEndPromotionWizard` and update toggled rows in place. Pass `self.main_window or self` in `SettingsPage._restore_backup()`.
- **Verification:** Offscreen PySide6 smoke check + full pytest suite.
- **Status:** Fixed & Verified

### R4-17. Timestamped same-day returns fail; stale UI state in Reports/Return/MainWindow (Should fix)
- **Location:** `services/issue_service.py:L119-L136, L237-L246`, `ui/reports_page.py`, `ui/return_book_page.py`, `ui/main_window.py`
- **Verified repro:** Returning `'2026-07-01 10:30:00'` on `'2026-07-01'` fails with `ServiceError: Quantity limits prevent this action.`.
- **Fix:** Handle same-day timestamped `issue_date` in `return_book()` and fix `_friendly_issue_error()`; stop `_student_search_timer` and guard report type in `ReportsPage._search_students()`; use today/blank remarks for inline returns of unselected rows in `ReturnBookPage._return()`; call `assistant_drawer.refresh_mode_badge()` in `reload_after_restore()`; clear `ai_status_label` in `SettingsPage.refresh()`.
- **Verification:** Tests in `tests/test_round4_regressions.py`.
- **Status:** Fixed & Verified

### R4-18. Missing SQLite indexes, `report_students` ignoring FTS, and no `PRAGMA optimize` (Should fix)
- **Location:** `database/schema.sql`, `app/database.py`, `services/report_service.py`
- **Fix:** Add `idx_issues_active_book` partial index and `idx_students_code_upper` expression index; drop duplicate `idx_students_code`; run `PRAGMA optimize(0x10002)` in `initialize_database()`; delegate `report_students` to `student_service.get_students()`.
- **Verification:** `pytest tests/test_database.py tests/test_report_service.py -q`.
- **Status:** Fixed & Verified

### R4-19. Vacuous existing DB tests and missing regression tests (Should fix)
- **Location:** `tests/test_database.py`, `tests/test_round4_regressions.py`
- **Fix:** Fix `test_check_integrity_on_missing_db`, `_MigrationTestBase._make_db` / `test_migrate_v7_to_v8_preserves_existing_data`, and `test_merge_stress_with_active_over_total`; add `quick_check()` tests; add `tests/test_round4_regressions.py` covering R4-1 through R4-18 and R4-21.
- **Verification:** `pytest -q`.
- **Status:** Fixed & Verified

### R4-20. Dead code, duplicate index, and duplicate helpers (Nice to have)
- **Locations:** `ui/theme.py`, `ui/main_window.py`, `ui/table_helpers.py`, `ui/issue_book_page.py`, `services/book_service.py`, `services/backup_service.py`, `services/report_service.py`, `services/assistant_service.py`, `database/schema.sql`
- **Fix:** Remove `LogoLabel`, unused QSS blocks (keeping `#dangerButton`/`#ghostButton` used by `ui/promotion_dialogs.py`), `NAV_ITEMS`, unused `MainWindow` properties, unused `_BUTTON_STYLES`/`rows()`, hidden compatibility widgets in `IssueBookPage`, `find_by_normalized_key()`, duplicate `idx_students_code`, unused `lead`/`trail` in `normalize_query()`; merge `_sqlite_backup_atomic()`, `_issue_query()`, and `_format_issue_export_rows()`.
- **Verification:** Full pytest suite + offscreen UI instantiation.
- **Status:** Fixed & Verified

### R4-21. Frozen `.exe` fails to start if `logs` folder/file cannot be opened (Must fix)
- **Location:** `main.py:L20-L38`
- **Verified repro:** Blocking `%LOCALAPPDATA%\School Library Management System\logs` prevents DB creation and crashes startup with uncaught `OSError`.
- **Fix:** Wrap `log_dir.mkdir(...)` and `logging.FileHandler(...)` in `try/except OSError`, falling back to `NullHandler()` (frozen) or `StreamHandler(sys.stderr)` (unfrozen).
- **Verification:** Unit test + live frozen `.exe` smoke test with blocked `logs` file.
- **Status:** Fixed & Verified

### R4-22. `build_exe.bat` masks Inno Setup installer failures (Should fix)
- **Location:** `build_exe.bat:L105-L120`
- **Fix:** Print `[ERROR] Installer build failed.`, `pause`, and `exit /b 1` on `ISCC` errorlevel 1.
- **Verification:** Script inspection.
- **Status:** Fixed & Verified

### R4-23. Build bundles 54+ MB of unused Qt modules, duplicate OpenSSL DLLs, ambient `lxml`; spec drift (Should fix)
- **Location:** `school_library_management.spec`, `school_library_management_onefile.spec`
- **Fix:** Add `et_xmlfile` hidden imports to one-folder spec; exclude `lxml`, `PySide6.QtNetwork`, `QtQml`, `QtQuick`, `QtPdf`, `QtOpenGL`, `QtVirtualKeyboard`; filter unused Qt binaries/translations and duplicate `libcrypto-3-x64.dll`/`libssl-3-x64.dll`; remove unused `block_cipher = None`.
- **Verification:** Live PyInstaller rebuild + `_internal/` size check + isolated `.exe` smoke test.
- **Status:** Fixed & Verified

### R4-24. Installer icon, non-admin override, README filename, minor `.bat` cleanup (Should fix)
- **Location:** `installer.iss`, `README.md:L21`, `build_exe.bat`, `build_onefile.bat`
- **Fix:** Add `SetupIconFile=assets\icons\app_icon.ico` and `PrivilegesRequiredOverridesAllowed=dialog` to `installer.iss`; align filename in `README.md` to `SchoolLibraryManagement_Setup_1.0.1.exe`; add `ml` to `__pycache__` cleanup in both `.bat` files; remove duplicate `(%%~zf)` in `build_onefile.bat`.
- **Verification:** Live `ISCC.exe installer.iss` compilation.
- **Status:** Fixed & Verified

---

## Round 4 Final Verification Summary

- **Full test suite:** `pytest -q` -> **356 passed** in 73.47s (0 failed, 0 errors, including all `slow` tests, `test_database.py` fixes, `test_promotion_ui.py`, and `tests/test_round4_regressions.py`).
- **PyInstaller one-folder build (`school_library_management.spec`):** Succeeded — shrunk from **129.7 MB (200 files)** to **66.5 MB (64 files)** after excluding `lxml` and unused Qt modules/translations and dropping duplicate OpenSSL DLLs.
- **Live `.exe` smoke tests (isolated `LOCALAPPDATA`, offscreen Qt):**
  - Normal startup: running cleanly, created `library.db` (`user_version = 8`).
  - Blocked `logs` folder (`R4-21`): running cleanly, created `library.db` with no crash.
- **Inno Setup 6 installer (`installer.iss`):** Compiled cleanly (`SchoolLibraryManagement_Setup_1.0.1.exe`, **22.53 MB**, down from **38.46 MB**) with `SetupIconFile=assets\icons\app_icon.ico` and `PrivilegesRequiredOverridesAllowed=dialog`.
