"""Excel import/export using openpyxl.

Excel is a support format only: importing books/students, exporting reports,
and full backups. It is never the main data store.
"""

import logging
import math
import os
import zipfile
from datetime import datetime

import openpyxl
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError

from app import config, database, utils, validators
from services import ServiceError, backup_service, book_service, student_service

_EXCEL_ERRORS = {
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A",
}

logger = logging.getLogger(__name__)
_export_folder = None


def set_export_folder(path: str):
    """Update the export folder at runtime (overrides config.EXPORTS_DIR)."""
    global _export_folder
    _export_folder = path

# Header styling for exported sheets.
_HEADER_FILL = PatternFill("solid", fgColor="2563EB")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_TITLE_FONT = Font(bold=True, size=14, color="111827")


class ImportSummary:
    """Result of an Excel import operation, shown to the user."""

    def __init__(self):
        self.total = 0
        self.imported = 0
        self.updated = 0
        self.skipped = 0
        self.duplicate_in_file = 0
        self.errors = 0
        self.messages = []

    def add_imported(self, row_number):
        self.imported += 1

    def add_updated(self, row_number, reason=""):
        self.updated += 1
        self.messages.append(f"Row {row_number} — Updated: {reason}")

    def add_skip(self, row_number, reason):
        self.skipped += 1
        self.messages.append(f"Row {row_number} — Skipped: {reason}")

    def add_duplicate_in_file(self, row_number, original_row):
        self.duplicate_in_file += 1
        self.messages.append(
            f"Row {row_number} — Duplicate in workbook: "
            f"Same record already appeared at row {original_row}."
        )

    def add_error(self, row_number, reason):
        self.errors += 1
        self.messages.append(f"Row {row_number} — Failed: {reason}")

    def as_text(self) -> str:
        lines = [
            f"Total rows: {self.total}",
            f"Imported: {self.imported}",
            f"Updated: {self.updated}",
            f"Skipped (unchanged): {self.skipped}",
        ]
        if self.duplicate_in_file:
            lines.append(f"Duplicates inside Excel: {self.duplicate_in_file}")
        lines.append(f"Failed: {self.errors}")
        if self.messages:
            lines.append("")
            lines.append("Details:")
            lines.extend(self.messages[:25])
            if len(self.messages) > 25:
                lines.append(f"...and {len(self.messages) - 25} more.")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Header reading helper
# ---------------------------------------------------------------------------
def _header_map(worksheet) -> dict:
    """Map normalized header text -> column index from the first row."""
    headers = {}
    first_row = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
    if first_row is None:
        return headers
    for idx, value in enumerate(first_row):
        if value is None:
            continue
        key = str(value).strip().lower()
        if key and key not in headers:
            headers[key] = idx
    return headers


def _cell(row, headers, *names):
    """Return the first matching cell value for any of the given header names."""
    for name in names:
        idx = headers.get(name.lower())
        if idx is not None and idx < len(row):
            value = row[idx]
            if value is None:
                continue
            if isinstance(value, float) and math.isfinite(value) and value.is_integer():
                text = str(int(value))
            else:
                text = str(value).strip()
            if text and text.upper() not in _EXCEL_ERRORS:
                return text
    return ""


def _clean_excel_value(value):
    """Strip XML-illegal control characters from string values."""
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    return value


# ---------------------------------------------------------------------------
# Import: books
# ---------------------------------------------------------------------------
def import_books(file_path: str) -> ImportSummary:
    """Import books from an Excel file. Returns an ImportSummary.

    Uses normalized (title + author + category) as the unique key, so changing
    any of those creates a new book rather than editing one. New books are
    inserted; existing books with unchanged data are skipped; existing books
    with a changed quantity are updated (preserving currently issued copies).
    Duplicate rows within the same workbook are detected and skipped.
    """
    summary = ImportSummary()
    workbook, worksheet = _open_workbook(file_path)
    try:
        headers = _header_map(worksheet)
        if not headers:
            raise ServiceError("The Excel file appears to be empty.")

        seen_in_file = {}
        books = []
        has_quantity = any(
            name in headers for name in ("total quantity", "total qty", "quantity")
        )
        has_price = "price" in headers
        has_stock = any(
            name in headers for name in ("stock no", "stock_no", "stock number")
        )

        for row_number, row in enumerate(
            worksheet.iter_rows(min_row=2, values_only=True), start=2
        ):
            if row is None or all(c is None or str(c).strip() == "" for c in row):
                continue
            summary.total += 1

            title = _cell(row, headers, "Book Title", "Title")
            total_qty = _cell(row, headers, "Total Quantity", "Total Qty", "Quantity")

            if not title:
                summary.add_skip(row_number, "Missing book title.")
                continue
            row_has_quantity = has_quantity and bool(total_qty)
            try:
                if total_qty:
                    raw_num = float(total_qty)
                    if not math.isfinite(raw_num) or not raw_num.is_integer():
                        summary.add_error(
                            row_number, "Total quantity must be a whole number."
                        )
                        continue
                    total = int(raw_num)
                else:
                    total = 0
            except (ValueError, TypeError):
                summary.add_error(row_number, "Total quantity is not a number.")
                continue
            if total < 0:
                summary.add_error(row_number, "Total quantity cannot be negative.")
                continue
            if total > validators.MAX_QUANTITY:
                summary.add_error(row_number, "Total quantity is too large.")
                continue

            author = _cell(row, headers, "Author")
            category = _cell(row, headers, "Category")

            book_key = utils.compute_book_key(title, author, category)
            if book_key in seen_in_file:
                summary.add_duplicate_in_file(row_number, seen_in_file[book_key])
                continue
            seen_in_file[book_key] = row_number

            books.append({
                "row": row_number,
                "title": title,
                "author": author,
                "category": category,
                "total_quantity": total,
                "has_quantity": row_has_quantity,
                "price": _cell(row, headers, "Price"),
                "stock_no": _cell(
                    row, headers, "Stock no", "Stock No", "stock_no", "Stock Number"
                ),
                "has_price": has_price,
                "has_stock": has_stock,
            })

        if books:
            result = book_service.import_books_batch(books)
            for row_number, kind, reason in result["results"]:
                if kind == "imported":
                    summary.add_imported(row_number)
                elif kind == "updated":
                    summary.add_updated(row_number, reason)
                elif kind == "skipped":
                    summary.add_skip(row_number, reason)
                else:
                    summary.add_error(row_number, reason)
    finally:
        workbook.close()

    utils.log_activity(
        "BOOKS_IMPORTED",
        f"Imported {summary.imported}, updated {summary.updated}, "
        f"skipped {summary.skipped} books from Excel"
    )
    logger.debug(
        "import_books: %d total, %d imported, %d updated, %d skipped, %d errors",
        summary.total, summary.imported, summary.updated,
        summary.skipped, summary.errors,
    )
    return summary


# ---------------------------------------------------------------------------
# Import: students
# ---------------------------------------------------------------------------
def import_students(file_path: str) -> ImportSummary:
    """Import students from Excel. Returns an ImportSummary.

    Uses student_code as the unique key. New students are inserted;
    existing students with unchanged data are skipped; existing students
    with changed metadata (name, class, division) are updated.
    Duplicate rows within the same workbook are detected and skipped.

    Performs the entire import in a single database transaction for
    performance (one commit instead of one per row).
    """
    summary = ImportSummary()
    workbook, worksheet = _open_workbook(file_path)
    try:
        headers = _header_map(worksheet)
        if not headers:
            raise ServiceError("The Excel file appears to be empty.")

        seen_in_file = {}
        students = []

        for row_number, row in enumerate(
            worksheet.iter_rows(min_row=2, values_only=True), start=2
        ):
            if row is None or all(c is None or str(c).strip() == "" for c in row):
                continue
            summary.total += 1

            code = _cell(row, headers, "Student ID", "Student Code", "Admission Number")
            name = _cell(row, headers, "Student Name", "Name")

            if not code:
                summary.add_skip(row_number, "Missing Student ID.")
                continue
            if not name:
                summary.add_skip(row_number, "Missing Student Name.")
                continue

            code_normalized = code.strip().upper()
            if code_normalized in seen_in_file:
                summary.add_duplicate_in_file(row_number, seen_in_file[code_normalized])
                continue
            seen_in_file[code_normalized] = row_number

            students.append({
                "student_code": code,
                "name": name,
                "class_name": _cell(row, headers, "Class", "Class Name"),
                "division": _cell(row, headers, "Division"),
            })

        if students:
            result = student_service.import_students_batch(students)
            summary.imported = result["imported"]
            summary.updated = result["updated"]
            summary.skipped += result["skipped"]
            summary.errors += result["errors"]
            for code, msg in result["error_details"]:
                summary.messages.append(f"Code {code} — Failed: {msg}")
    finally:
        workbook.close()

    logger.debug(
        "import_students: %d total, %d imported, %d updated, %d skipped, %d errors",
        summary.total, summary.imported, summary.updated,
        summary.skipped, summary.errors,
    )
    return summary


# ---------------------------------------------------------------------------
# Export helpers
# ---------------------------------------------------------------------------
def export_rows(columns, rows, filename: str, sheet_title: str = "Report",
                report_title: str = None) -> str:
    """Write a generic (columns, rows) report to an Excel file in exports/.

    ``columns`` are display headers; ``rows`` are dicts. Values are matched to
    columns by position using each dict's values in insertion order. Returns
    the saved file path.
    """
    workbook = Workbook(write_only=True)
    worksheet = workbook.create_sheet(title=_safe_sheet_name(sheet_title))

    school = utils.get_setting("school_name", "")
    library = utils.get_setting("library_name", "")
    heading = report_title or sheet_title

    title_cell = WriteOnlyCell(worksheet, value=_clean_excel_value(f"{heading}"))
    title_cell.font = _TITLE_FONT
    meta = []
    if school:
        meta.append(_clean_excel_value(school))
    if library:
        meta.append(_clean_excel_value(library))
    pre_rows = [
        [title_cell],
        [" — ".join(meta)] if meta else [],
        [f"Exported on: {utils.now_timestamp()}"],
        [],
    ]
    try:
        _write_table_stream(worksheet, columns, rows, pre_rows=pre_rows)
        path = _export_path(filename)
        workbook.save(path)
    except (OSError, IllegalCharacterError, ValueError) as exc:
        raise ServiceError(
            "Could not save the Excel file. Check folder permissions."
        ) from exc
    return path


def export_books(rows=None) -> str:
    """Export the full books list to Excel."""
    if rows is None:
        rows = book_service.get_books()
    columns = ["Book ID", "Title", "Author", "Category",
               "Total Quantity", "Available Quantity", "Stock no", "Price",
               "Status", "Created At", "Updated At"]
    table = [
        {
            "id": b["id"], "title": b["title"], "author": b.get("author"),
            "category": b.get("category"),
            "total_quantity": b["total_quantity"],
            "available_quantity": b["available_quantity"],
            "stock_no": b.get("stock_no") or "",
            "price": b.get("price", 0.0),
            "status": b.get("status", config.STATUS_ACTIVE),
            "created_at": b.get("created_at"),
            "updated_at": b.get("updated_at"),
        }
        for b in rows
    ]
    return export_rows(columns, table, _timestamped_filename("books_export"), "Books", "Books List")


def export_students(rows=None) -> str:
    """Export the full students list to Excel."""
    if rows is None:
        rows = student_service.get_students()
    columns = ["Student ID", "Student Name", "Class", "Division",
               "Status", "Created At", "Updated At"]
    table = [
        {
            "student_code": s["student_code"], "name": s["name"],
            "class_name": s.get("class_name"), "division": s.get("division"),
            "status": s["status"],
            "created_at": s.get("created_at"), "updated_at": s.get("updated_at"),
        }
        for s in rows
    ]
    return export_rows(columns, table, _timestamped_filename("students_export"), "Students",
                       "Students List")


def export_full_backup(directory: str = None) -> str:
    """Export books, students, book_issues, and settings to one workbook.

    Saved in the backups folder by default. Returns the saved path.
    """
    workbook = Workbook(write_only=True)

    # Books sheet
    ws_books = workbook.create_sheet("Books")
    book_cols = ["Book ID", "Title", "Author", "Category",
                 "Total Quantity", "Available Quantity", "Stock no", "Price",
                 "Status", "Created At", "Updated At"]
    _write_table_stream(
        ws_books,
        book_cols,
        [{
            "id": r["id"], "title": r["title"],
            "author": r["author"], "category": r["category"],
            "total_quantity": r["total_quantity"],
            "available_quantity": r["available_quantity"],
            "stock_no": r["stock_no"] or "",
            "price": r["price"],
            "status": r["status"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        } for r in database.fetch_all("SELECT * FROM books ORDER BY id")],
    )

    # Students sheet
    ws_students = workbook.create_sheet("Students")
    student_cols = ["Student ID", "Name", "Class", "Division",
                    "Status", "Created At", "Updated At"]
    _write_table_stream(
        ws_students,
        student_cols,
        [_student_backup_row(r) for r in database.fetch_all("SELECT * FROM students ORDER BY id")],
    )

    # Book issues sheet
    ws_issues = workbook.create_sheet("Book Issues")
    issue_cols = ["Issue ID", "Student ID", "Student Name", "Book Title",
                  "Issue Date", "Due Date", "Return Date", "Status", "Remarks"]
    _write_table_stream(ws_issues, issue_cols, _issue_backup_rows())

    # Settings sheet
    ws_settings = workbook.create_sheet("Settings")
    _write_table_stream(
        ws_settings,
        ["Setting Key", "Setting Value"],
        [dict(r) for r in database.fetch_all(
            "SELECT setting_key, setting_value FROM settings ORDER BY setting_key")],
    )

    target_dir = utils.resolve_dir(
        directory
        or backup_service._backup_folder
        or utils.get_setting("backup_path", ""),
        config.BACKUPS_DIR,
    )
    try:
        os.makedirs(target_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        path = os.path.join(target_dir, f"library_full_backup_{stamp}.xlsx")
        workbook.save(path)
    except (OSError, IllegalCharacterError, ValueError) as exc:
        raise ServiceError(
            "Could not save the Excel backup. Check folder permissions."
        ) from exc
    utils.log_activity("EXCEL_BACKUP", f"Full Excel backup created: {path}")
    return path


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------
def _student_backup_row(row):
    d = dict(row)
    division = (d.get("division") or "").strip().upper() or None
    return {
        "student_code": d.get("student_code"), "name": d.get("name"),
        "class_name": d.get("class_name"), "division": division,
        "status": d.get("status"),
        "created_at": d.get("created_at"), "updated_at": d.get("updated_at"),
    }


def _issue_backup_rows():
    rows = database.fetch_all(
        "SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
        "b.title AS book_title, bi.issue_date, bi.due_date, bi.return_date, "
        "bi.status, bi.remarks FROM book_issues bi "
        "JOIN books b ON bi.book_id = b.id "
        "JOIN students s ON bi.student_id = s.id ORDER BY bi.id"
    )
    return [dict(r) for r in rows]


def _write_table_stream(worksheet, columns, rows, pre_rows=None):
    """Stream headers + rows to a write_only worksheet with auto-sized widths."""
    col_count = len(columns)
    max_widths = [len(str(h)) for h in columns]
    for row in rows:
        for col_idx, value in enumerate(row.values()):
            if col_idx >= col_count:
                break
            if value is not None:
                length = len(str(value))
                if length > max_widths[col_idx]:
                    max_widths[col_idx] = length

    for col_idx, width in enumerate(max_widths):
        letter = get_column_letter(col_idx + 1)
        worksheet.column_dimensions[letter].width = min(width + 4, 45)

    if pre_rows:
        for pre in pre_rows:
            worksheet.append(pre)

    header_cells = []
    for header in columns:
        cell = WriteOnlyCell(worksheet, value=header)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        header_cells.append(cell)
    worksheet.append(header_cells)

    for row in rows:
        out = []
        for value in list(row.values())[:col_count]:
            clean = _clean_excel_value(value)
            if isinstance(clean, str) and clean.startswith("="):
                cell = WriteOnlyCell(worksheet, value=clean)
                cell.data_type = "s"
                out.append(cell)
            else:
                out.append(clean)
        worksheet.append(out)


def _open_workbook(file_path: str):
    """Open a workbook in read-only mode. Returns (workbook, worksheet).

    Caller MUST close the workbook in a finally block.
    """
    if not file_path or not os.path.exists(file_path):
        raise ServiceError("Selected Excel file could not be found.")
    try:
        workbook = load_workbook(file_path, read_only=True, data_only=True)
    except (OSError, ValueError, zipfile.BadZipFile,
            openpyxl.utils.exceptions.InvalidFileException):
        raise ServiceError("Invalid Excel file format.")
    except Exception:
        logger.exception("Unexpected error opening workbook: %s", file_path)
        raise ServiceError("Could not read the Excel file.")
    return workbook, workbook.active


def _safe_sheet_name(name: str) -> str:
    invalid = set('[]:*?/\\')
    clean = "".join(c for c in str(name) if c not in invalid)
    return (clean or "Sheet")[:31]


def _timestamped_filename(base: str, ext: str = ".xlsx") -> str:
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return f"{base}_{ts}{ext}"


def _export_path(filename: str) -> str:
    folder = utils.resolve_dir(
        _export_folder or utils.get_setting("export_path", ""),
        config.EXPORTS_DIR,
    )
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, filename)
