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
