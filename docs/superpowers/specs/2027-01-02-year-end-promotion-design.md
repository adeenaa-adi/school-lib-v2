# Year-End Promotion Upgrade — Design

Date: 2027-01-02 · Status: awaiting approval · Size: project (4 phases)

## Intent and why
The current Year-End Promotion (`student_service.promote_classes`, `YearEndPromotionDialog`) moves whole classes and makes a safety backup, but a mistake can only be fixed by restoring the whole database, which also erases every issue/return/edit made afterwards. Librarians also cannot handle repeaters, division reshuffles, unreturned books or new admissions inside the same flow. Goal: make year-end safe (preview + undo), complete (exceptions, remap, pending books, admissions) and traceable (history, academic year).

## Goals
- Preview every change (old -> new) before running; export preview to Excel.
- Undo the last promotion without losing later data.
- Exclude individual students (repeaters) and remap divisions.
- Resolve unreturned books (returned / lost / damaged) before graduating.
- Record promotion history and an academic-year label; use both in reports and student history.
- Offer new-admission import after promotion.
- Assistant can show a preview and link to the dialog.

## Non-goals
- No automatic promotion on a date, no marks/attendance logic.
- The assistant never runs a promotion or undo itself.
- No fines/payment handling for lost books.

## Anti-goals (failure even if it "works")
- Any undo that overwrites data entered after the promotion.
- A promotion that is half-applied (must stay one transaction).
- Double-promoting a student (existing snapshot rule must be kept).

## Constraints
- Offline desktop app: Python, PySide6, SQLite, schema versioned via `PRAGMA user_version` (currently 7, migrations in `app/database.py`).
- Services hold logic, UI never touches SQL. Long work goes through `ui.workers.run_worker`.
- Every new behaviour gets tests in `tests/`; full non-slow suite must pass.
- Must keep the safety backup step before running.

## Approaches considered
- **A. Promotion log tables (chosen).** `promotion_runs` + `promotion_changes` with per-student before/after. Enables preview, undo, history, repeaters. Cost: migration v8.
- B. Restore safety backup as undo — rejected: loses later data.
- C. JSON snapshot files per run — rejected: outside DB/backups, no history in reports.

## Design

### Data (migration v8, also added to `schema.sql` and the fresh-DB path)
- `promotion_runs(id, academic_year_from, academic_year_to, created_at, status CHECK IN ('APPLIED','UNDONE'), undone_at, summary)`
- `promotion_changes(id, run_id FK, student_id FK, old_class, old_division, old_status, new_class, new_division, new_status)`; index on `run_id` and `student_id`.
- Setting `academic_year` (e.g. `2026-27`), default derived from today's date (June-start year), editable in Settings.
- Book issues get `class_at_issue` TEXT (nullable; filled on issue from the student's class). Old rows stay NULL.

### Service layer (`services/promotion_service.py`, new; `student_service` keeps class helpers)
- `build_plan(mappings, division_maps, excluded_student_ids)` -> list of per-student changes. Pure read; used by preview and by apply.
- `apply_plan(plan, allow_pending_graduation)` -> one `BEGIN IMMEDIATE` transaction: snapshot ids first (existing no-double-promote rule), write run + changes, update students, bump `academic_year` setting. Safety backup is created by the caller before it, as today.
- `undo_last_run()` -> for each change, revert only if the student still equals the "after" values; others are counted as skipped and listed. Marks run `UNDONE`. Only the latest APPLIED run can be undone.
- `list_runs()`, `get_run_changes(run_id)`, `export_plan_rows(plan)` (feeds `excel_service.export_rows`).
- Division remap: mapping `{from_class, from_division} -> {to_class, to_division}`; absent means keep division. Excluded students are simply left out of the plan.

### Pending books (phase 2)
- `issue_service.mark_lost(issue_id, remarks)` / `mark_damaged(...)`: status `LOST`/`DAMAGED`, stock: available_quantity is **not** restored and total_quantity is reduced by 1 for LOST (book is gone); DAMAGED keeps total and does not restore availability. Both leave the unique active-issue index (status no longer ISSUED).
- Dashboard/summary counts already key off `ISSUED`, so they stay correct; add a "Lost / Damaged" report.
- New `PendingBooksDialog` reachable from the promotion dialog, listing blocked students with Return / Lost / Damaged actions.

### UI
- Promotion dialog becomes a 3-step wizard: (1) mapping table with division remap column and class-level options, (2) preview table (old -> new, untick rows to exclude, Export Excel, pending-book warnings with "Resolve..." button), (3) confirm + result with "Import new admissions" button (opens existing student Excel import) and "Undo" available later from a "Promotion History" button on the Students page.
- Promotion History dialog: runs list, detail of changes, Undo last run.
- Top bar and Settings show the academic year; Reports page gets an academic-year/date range filter (issue date based, using year start/end dates); student history shows `class_at_issue`.

### Assistant (phase 4)
- New read intent "promotion preview for class N": calls `build_plan` for that class only, shows counts + rows, nav button to Students. Existing safety block for promote/rollover/graduate stays unchanged.

## Phases (each ends with passing tests and a commit)
1. Core: migration v8, promotion service, preview + Excel export, undo, per-student exclude, division remap, history dialog.
2. Pending books: lost/damaged service + dialog + report.
3. Academic year setting, `class_at_issue`, report filter, admissions-import step.
4. Assistant preview intent.

## Decisions taken by the designer (please flag any you disagree with)
- Only the latest run can be undone (simple and safe).
- LOST reduces `total_quantity`; DAMAGED does not.
- Academic year starts in June (Indian school calendar); editable.
- `class_at_issue` is not back-filled for old issues.

## Left to the builder
Exact widget layout, column widths, wording of messages, test fixtures, and whether the wizard is one dialog with a stacked widget or separate dialogs.
