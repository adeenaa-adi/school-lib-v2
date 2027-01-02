"""Excel import/export using openpyxl.

Excel is a support format only: importing books/students, exporting reports,
and full backups. It is never the main data store.
"""

import csv
import itertools
import logging
import math
import os
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime

import openpyxl
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import IllegalCharacterError

from app import config, database, utils, validators
from services import (
    OperationCancelled,
    ServiceError,
    backup_service,
    book_service,
    student_service,
)

IMPORT_BATCH_SIZE = 5000
MAX_SUMMARY_MESSAGES = 200
MAX_SEEN_DICT_SIZE = 100_000
MAX_XLSX_DATA_ROWS = 1_048_500
_PROGRESS_EVERY_EXPORT = 2000
_PROGRESS_EVERY_CSV = 5000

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
    """Result of an Excel/CSV import operation, with bounded message memory."""

    def __init__(self):
        self.total = 0
        self.imported = 0
        self.updated = 0
        self.skipped = 0
        self.duplicate_in_file = 0
        self.errors = 0
        self.messages = []
        self._overflow_messages = 0

    def _append_message(self, msg: str) -> None:
        if len(self.messages) < MAX_SUMMARY_MESSAGES:
            self.messages.append(msg)
        else:
            self._overflow_messages += 1

    def add_imported(self, row_number):
        self.imported += 1

    def add_updated(self, row_number, reason=""):
        self.updated += 1
        self._append_message(f"Row {row_number} — Updated: {reason}")

    def add_skip(self, row_number, reason):
        self.skipped += 1
        self._append_message(f"Row {row_number} — Skipped: {reason}")

    def add_duplicate_in_file(self, row_number, original_row):
        self.duplicate_in_file += 1
        self._append_message(
            f"Row {row_number} — Duplicate in workbook: "
            f"Same record already appeared at row {original_row}."
        )

    def add_error(self, row_number, reason):
        self.errors += 1
        self._append_message(f"Row {row_number} — Failed: {reason}")

    def add_detail(self, message: str) -> None:
        self._append_message(message)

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
            hidden = max(0, len(self.messages) - 25) + self._overflow_messages
            if hidden > 0:
                lines.append(f"...and {hidden} more.")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Header reading helper
# ---------------------------------------------------------------------------
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _header_map(worksheet, expected_headers=None, max_scan_rows: int = 10) -> tuple[dict, int]:
    """Map normalized header text -> column index and return (headers, 1-based row index).

    When ``expected_headers`` is provided, scans rows 1..``max_scan_rows`` to
    locate the real header row (e.g. row 5 in exported report sheets).
    Falls back to row 1 if none matches.
    """
    expected = {h.lower() for h in (expected_headers or ())}
    first_headers = {}
    for row_idx, row in enumerate(
        worksheet.iter_rows(min_row=1, max_row=max_scan_rows, values_only=True),
        start=1,
    ):
        if row is None:
            continue
        headers = {}
        for idx, value in enumerate(row):
            if value is None:
                continue
            key = str(value).strip().lower()
            if key and key not in headers:
                headers[key] = idx
        if row_idx == 1:
            first_headers = headers
        if not expected:
            return headers, row_idx
        if headers and any(name in headers for name in expected):
            return headers, row_idx
    return first_headers, 1


def _raw_cell_error(row, headers, *names) -> str | None:
    """Return an Excel formula error token (e.g. '#REF!') if present in a column."""
    for name in names:
        idx = headers.get(name.lower())
        if idx is not None and idx < len(row):
            value = row[idx]
            if value is None:
                continue
            text = str(value).strip().upper()
            if text in _EXCEL_ERRORS:
                return text
    return None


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


def _safe_cell(worksheet, value, font=None, fill=None, alignment=None):
    """Build an Excel cell immune to formula injection (CWE-1236)."""
    clean = _clean_excel_value(value)
    is_str = isinstance(clean, str)
    needs_quote = is_str and bool(clean) and (
        clean[0] in _FORMULA_PREFIXES
        or clean.lstrip()[:1] in ("=", "+", "-", "@")
    )
    if font is not None or fill is not None or alignment is not None or needs_quote:
        cell = WriteOnlyCell(worksheet, value=clean)
        if is_str:
            cell.data_type = "s"
        if needs_quote:
            cell.quotePrefix = True
        if font is not None:
            cell.font = font
        if fill is not None:
            cell.fill = fill
        if alignment is not None:
            cell.alignment = alignment
        return cell
    return clean


@contextmanager
def _open_tabular_rows(file_path: str, preferred_sheet: str = None, expected_headers=None):
    """Yield (headers, header_row_idx, row_iterator) for .csv, .xlsx, or .xlsm files."""
    if not file_path or not os.path.exists(file_path):
        raise ServiceError("Selected file could not be found.")
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".csv":
        handle = None
        try:
            handle = open(file_path, "r", encoding="utf-8-sig", newline="")
        except OSError as exc:
            raise ServiceError("Could not open the CSV file.") from exc
        try:
            reader = csv.reader(handle)
            buffered = []
            for _ in range(10):
                row = next(reader, None)
                if row is None:
                    break
                buffered.append(tuple(row))
            if not buffered:
                raise ServiceError("The CSV file appears to be empty.")
            expected = {h.lower() for h in (expected_headers or ())}
            headers = {}
            header_row = 1
            first_headers = {}
            for row_idx, row in enumerate(buffered, start=1):
                hmap = {}
                for idx, val in enumerate(row):
                    key = str(val).strip().lower()
                    if key and key not in hmap:
                        hmap[key] = idx
                if row_idx == 1:
                    first_headers = hmap
                if not expected or (hmap and any(name in hmap for name in expected)):
                    headers = hmap
                    header_row = row_idx
                    break
            else:
                headers = first_headers
                header_row = 1
            tail_rows = itertools.chain(buffered[header_row:], (tuple(r) for r in reader))
            yield headers, header_row, tail_rows
        finally:
            if handle is not None:
                handle.close()
        return

    workbook, worksheet = _open_workbook(file_path, preferred_sheet=preferred_sheet)
    try:
        headers, header_row = _header_map(worksheet, expected_headers=expected_headers)
        if not headers:
            raise ServiceError("The Excel file appears to be empty.")
        row_iter = worksheet.iter_rows(min_row=header_row + 1, values_only=True)
        yield headers, header_row, row_iter
    finally:
        workbook.close()


def _check_cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Operation cancelled by user.")


def _csv_safe_value(value):
    clean = _clean_excel_value(value)
    if clean is None:
        return ""
    if isinstance(clean, str) and clean and (
        clean[0] in _FORMULA_PREFIXES or clean.lstrip()[:1] in ("=", "+", "-", "@")
    ):
        return "'" + clean
    return clean


# ---------------------------------------------------------------------------
# Import: books
# ---------------------------------------------------------------------------
def import_books(
    file_path: str,
    progress_cb=None,
    cancel_event=None,
    batch_size: int = IMPORT_BATCH_SIZE,
) -> ImportSummary:
    """Import books from an Excel or CSV file in constant-memory batches."""
    summary = ImportSummary()
    batch_size = max(1, int(batch_size or IMPORT_BATCH_SIZE))

    def _flush_books(batch: list[dict]) -> None:
        if not batch:
            return
        result = book_service.import_books_batch(batch)
        for row_number, kind, reason in result["results"]:
            if kind == "imported":
                summary.add_imported(row_number)
            elif kind == "updated":
                summary.add_updated(row_number, reason)
            elif kind == "skipped":
                summary.add_skip(row_number, reason)
            else:
                summary.add_error(row_number, reason)
        batch.clear()
        if progress_cb is not None:
            progress_cb(summary.total, 0, f"Imported {summary.total:,} book row(s)...")
        time.sleep(0)

    with _open_tabular_rows(
        file_path,
        preferred_sheet="Books",
        expected_headers=("book title", "title"),
    ) as (headers, header_row, row_iter):
        seen_in_file: dict[str, int] = {}
        seen_overflow: set[str] = set()
        books: list[dict] = []
        has_quantity = any(
            name in headers for name in ("total quantity", "total qty", "quantity")
        )
        has_price = "price" in headers
        has_stock = any(
            name in headers for name in ("stock no", "stock_no", "stock number")
        )

        for row_number, row in enumerate(row_iter, start=header_row + 1):
            if row is None or all(c is None or str(c).strip() == "" for c in row):
                continue
            summary.total += 1

            err_tok = (
                _raw_cell_error(row, headers, "Book Title", "Title")
                or _raw_cell_error(row, headers, "Total Quantity", "Total Qty", "Quantity")
                or _raw_cell_error(row, headers, "Price")
                or _raw_cell_error(row, headers, "Stock no", "Stock No", "stock_no", "Stock Number")
            )
            if err_tok:
                summary.add_error(
                    row_number, f"Cell contains an Excel formula error ({err_tok})."
                )
                continue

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
            if book_key in seen_overflow:
                summary.add_duplicate_in_file(row_number, "an earlier row")
                continue
            if len(seen_in_file) < MAX_SEEN_DICT_SIZE:
                seen_in_file[book_key] = row_number
            else:
                seen_overflow.add(book_key)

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

            if len(books) >= batch_size:
                _check_cancelled(cancel_event)
                _flush_books(books)

        if books:
            _check_cancelled(cancel_event)
            _flush_books(books)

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
def import_students(
    file_path: str,
    progress_cb=None,
    cancel_event=None,
    batch_size: int = IMPORT_BATCH_SIZE,
) -> ImportSummary:
    """Import students from an Excel or CSV file in constant-memory batches."""
    summary = ImportSummary()
    batch_size = max(1, int(batch_size or IMPORT_BATCH_SIZE))

    def _flush_students(batch: list[dict]) -> None:
        if not batch:
            return
        result = student_service.import_students_batch(batch)
        summary.imported += result["imported"]
        summary.updated += result["updated"]
        summary.skipped += result["skipped"]
        summary.errors += result["errors"]
        for code, msg in result["error_details"]:
            summary.add_detail(f"Code {code} — Failed: {msg}")
        batch.clear()
        if progress_cb is not None:
            progress_cb(summary.total, 0, f"Imported {summary.total:,} student row(s)...")
        time.sleep(0)

    with _open_tabular_rows(
        file_path,
        preferred_sheet="Students",
        expected_headers=("student id", "student code", "admission number"),
    ) as (headers, header_row, row_iter):
        has_class = any(name in headers for name in ("class", "class name"))
        has_division = "division" in headers
        seen_in_file: dict[str, int] = {}
        seen_overflow: set[str] = set()
        students: list[dict] = []

        for row_number, row in enumerate(row_iter, start=header_row + 1):
            if row is None or all(c is None or str(c).strip() == "" for c in row):
                continue
            summary.total += 1

            err_tok = (
                _raw_cell_error(row, headers, "Student ID", "Student Code", "Admission Number")
                or _raw_cell_error(row, headers, "Student Name", "Name")
            )
            if err_tok:
                summary.add_error(
                    row_number, f"Cell contains an Excel formula error ({err_tok})."
                )
                continue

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
            if code_normalized in seen_overflow:
                summary.add_duplicate_in_file(row_number, "an earlier row")
                continue
            if len(seen_in_file) < MAX_SEEN_DICT_SIZE:
                seen_in_file[code_normalized] = row_number
            else:
                seen_overflow.add(code_normalized)

            students.append({
                "student_code": code,
                "name": name,
                "class_name": _cell(row, headers, "Class", "Class Name"),
                "division": _cell(row, headers, "Division"),
                "has_class": has_class,
                "has_division": has_division,
            })

            if len(students) >= batch_size:
                _check_cancelled(cancel_event)
                _flush_students(students)

        if students:
            _check_cancelled(cancel_event)
            _flush_students(students)

    logger.debug(
        "import_students: %d total, %d imported, %d updated, %d skipped, %d errors",
        summary.total, summary.imported, summary.updated,
        summary.skipped, summary.errors,
    )
    return summary


# ---------------------------------------------------------------------------
# Export helpers
# ---------------------------------------------------------------------------
def export_rows(
    columns,
    rows,
    filename: str,
    sheet_title: str = "Report",
    report_title: str = None,
    progress_cb=None,
    cancel_event=None,
    total_hint: int = 0,
    max_rows_per_sheet: int = MAX_XLSX_DATA_ROWS,
) -> str:
    """Write a generic (columns, rows) report to an Excel file in exports/.

    Streams rows in a single pass with O(1) memory and automatically spills to
    continuation worksheets when exceeding ``max_rows_per_sheet``.
    """
    workbook = Workbook(write_only=True)
    base_title = sheet_title or "Report"
    worksheet = workbook.create_sheet(title=_safe_sheet_name(base_title))

    school = utils.get_setting("school_name", "")
    library = utils.get_setting("library_name", "")
    heading = report_title or base_title

    title_cell = _safe_cell(worksheet, f"{heading}", font=_TITLE_FONT)
    meta = []
    if school:
        meta.append(_clean_excel_value(school))
    if library:
        meta.append(_clean_excel_value(library))
    pre_rows = [
        [title_cell],
        [_safe_cell(worksheet, " — ".join(meta))] if meta else [],
        [_safe_cell(worksheet, f"Exported on: {utils.now_timestamp()}")],
        [],
    ]

    def _new_sheet(part_num: int):
        suffix = f" ({part_num})"
        name = _safe_sheet_name(base_title[: 31 - len(suffix)] + suffix)
        return workbook.create_sheet(title=name)

    path = None
    try:
        _write_table_stream(
            worksheet,
            columns,
            rows,
            pre_rows=pre_rows,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            total_hint=total_hint,
            max_data_rows=max_rows_per_sheet,
            on_overflow_sheet=_new_sheet,
        )
        _check_cancelled(cancel_event)
        path = _export_path(filename)
        workbook.save(path)
    except OperationCancelled:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        raise
    except (OSError, IllegalCharacterError, ValueError) as exc:
        raise ServiceError(
            "Could not save the Excel file. Check folder permissions."
        ) from exc
    return path


def _book_export_row(b):
    return {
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


def _student_export_row(s):
    return {
        "student_code": s["student_code"], "name": s["name"],
        "class_name": s.get("class_name"), "division": s.get("division"),
        "status": s["status"],
        "created_at": s.get("created_at"), "updated_at": s.get("updated_at"),
    }


_BOOK_EXPORT_COLS = [
    "Book ID", "Title", "Author", "Category",
    "Total Quantity", "Available Quantity", "Stock no", "Price",
    "Status", "Created At", "Updated At",
]
_STUDENT_EXPORT_COLS = [
    "Student ID", "Student Name", "Class", "Division",
    "Status", "Created At", "Updated At",
]


def export_books(
    rows=None,
    search: str = "",
    status: str = None,
    availability: str = None,
    progress_cb=None,
    cancel_event=None,
) -> str:
    """Export books to Excel using constant-memory streaming."""
    if rows is None:
        total_hint = book_service.count_books(
            search=search, status=status, availability=availability
        )
        source = book_service.iter_books(
            search=search, status=status, availability=availability
        )
    else:
        total_hint = len(rows) if hasattr(rows, "__len__") else 0
        source = rows
    table = (_book_export_row(b) for b in source)
    return export_rows(
        _BOOK_EXPORT_COLS,
        table,
        _timestamped_filename("books_export"),
        "Books",
        "Books List",
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        total_hint=total_hint,
    )


def export_students(
    rows=None,
    search: str = "",
    status: str = None,
    progress_cb=None,
    cancel_event=None,
) -> str:
    """Export students to Excel using constant-memory streaming."""
    if rows is None:
        total_hint = student_service.count_students(search=search, status=status)
        source = student_service.iter_students(search=search, status=status)
    else:
        total_hint = len(rows) if hasattr(rows, "__len__") else 0
        source = rows
    table = (_student_export_row(s) for s in source)
    return export_rows(
        _STUDENT_EXPORT_COLS,
        table,
        _timestamped_filename("students_export"),
        "Students",
        "Students List",
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        total_hint=total_hint,
    )


def _export_csv_stream(
    columns,
    rows,
    filename: str,
    progress_cb=None,
    cancel_event=None,
    total_hint: int = 0,
) -> str:
    """Stream rows directly to a formula-safe UTF-8-BOM CSV file atomically."""
    _check_cancelled(cancel_event)
    path = _export_path(filename)
    stem, ext = os.path.splitext(path)
    counter = 1
    while os.path.exists(path):
        path = f"{stem}_{counter}{ext}"
        counter += 1
    tmp_path = path + ".tmp"
    col_count = len(columns)
    written = 0
    try:
        with open(tmp_path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow([_csv_safe_value(h) for h in columns])
            for row in rows:
                writer.writerow(
                    [_csv_safe_value(v) for v in list(row.values())[:col_count]]
                )
                written += 1
                if written % _PROGRESS_EVERY_CSV == 0:
                    _check_cancelled(cancel_event)
                    if progress_cb is not None:
                        progress_cb(written, total_hint, f"Exported {written:,} rows...")
                    time.sleep(0)
        _check_cancelled(cancel_event)
        os.replace(tmp_path, path)
        if progress_cb is not None:
            progress_cb(written, total_hint or written, f"Exported {written:,} rows.")
    except OperationCancelled:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    except OSError as exc:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise ServiceError(
            "Could not save the CSV file. Check folder permissions."
        ) from exc
    return path


def export_books_csv(
    rows=None,
    search: str = "",
    status: str = None,
    availability: str = None,
    progress_cb=None,
    cancel_event=None,
) -> str:
    """Fast streaming CSV export for large book libraries (100k–1M+ rows)."""
    if rows is None:
        total_hint = book_service.count_books(
            search=search, status=status, availability=availability
        )
        source = book_service.iter_books(
            search=search, status=status, availability=availability
        )
    else:
        total_hint = len(rows) if hasattr(rows, "__len__") else 0
        source = rows
    table = (_book_export_row(b) for b in source)
    return _export_csv_stream(
        _BOOK_EXPORT_COLS,
        table,
        _timestamped_filename("books_export", ".csv"),
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        total_hint=total_hint,
    )


def export_students_csv(
    rows=None,
    search: str = "",
    status: str = None,
    progress_cb=None,
    cancel_event=None,
) -> str:
    """Fast streaming CSV export for large student directories (100k–1M+ rows)."""
    if rows is None:
        total_hint = student_service.count_students(search=search, status=status)
        source = student_service.iter_students(search=search, status=status)
    else:
        total_hint = len(rows) if hasattr(rows, "__len__") else 0
        source = rows
    table = (_student_export_row(s) for s in source)
    return _export_csv_stream(
        _STUDENT_EXPORT_COLS,
        table,
        _timestamped_filename("students_export", ".csv"),
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        total_hint=total_hint,
    )


def _stream_query(query: str, mapper=None, batch_size: int = 5000):
    """Yield rows from a dedicated SQLite cursor in bounded-memory chunks."""
    conn = database.get_connection()
    try:
        cursor = conn.execute(query)
        while True:
            chunk = cursor.fetchmany(batch_size)
            if not chunk:
                break
            for r in chunk:
                d = dict(r)
                yield mapper(d) if mapper is not None else d
    finally:
        conn.close()


def export_full_backup(
    directory: str = None,
    progress_cb=None,
    cancel_event=None,
) -> str:
    """Export books, students, book_issues, and settings to one workbook.

    Streams every table via SQLite fetchmany chunks in O(batch) memory.
    """
    target_dir = backup_service.get_backup_dir(directory)
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        raise ServiceError(
            "Could not save the Excel backup. Check folder permissions."
        ) from exc

    workbook = Workbook(write_only=True)
    try:
        # Books sheet
        ws_books = workbook.create_sheet("Books")
        _write_table_stream(
            ws_books,
            _BOOK_EXPORT_COLS,
            _stream_query("SELECT * FROM books ORDER BY id", mapper=_book_export_row),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

        # Students sheet
        ws_students = workbook.create_sheet("Students")
        student_cols = ["Student ID", "Name", "Class", "Division",
                        "Status", "Created At", "Updated At"]
        _write_table_stream(
            ws_students,
            student_cols,
            _stream_query("SELECT * FROM students ORDER BY id", mapper=_student_backup_row),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

        # Book issues sheet
        ws_issues = workbook.create_sheet("Book Issues")
        issue_cols = ["Issue ID", "Student ID", "Student Name", "Book Title",
                      "Issue Date", "Due Date", "Return Date", "Status", "Remarks"]
        _write_table_stream(
            ws_issues,
            issue_cols,
            _stream_query(
                "SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
                "b.title AS book_title, bi.issue_date, bi.due_date, bi.return_date, "
                "bi.status, bi.remarks FROM book_issues bi "
                "JOIN books b ON bi.book_id = b.id "
                "JOIN students s ON bi.student_id = s.id ORDER BY bi.id"
            ),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

        # Settings sheet
        ws_settings = workbook.create_sheet("Settings")
        _write_table_stream(
            ws_settings,
            ["Setting Key", "Setting Value"],
            _stream_query(
                "SELECT setting_key, setting_value FROM settings ORDER BY setting_key"
            ),
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

        _check_cancelled(cancel_event)
        path = os.path.join(target_dir, _timestamped_filename("library_full_backup"))
        workbook.save(path)
    except OperationCancelled:
        raise
    except (OSError, IllegalCharacterError, ValueError, database.DatabaseError) as exc:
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


def _apply_column_widths(worksheet, max_widths):
    for col_idx, width in enumerate(max_widths):
        letter = get_column_letter(col_idx + 1)
        worksheet.column_dimensions[letter].width = min(width + 4, 45)


def _write_header_row(worksheet, columns):
    header_cells = [
        _safe_cell(
            worksheet,
            str(header),
            font=_HEADER_FONT,
            fill=_HEADER_FILL,
            alignment=Alignment(horizontal="center"),
        )
        for header in columns
    ]
    worksheet.append(header_cells)


def _write_table_stream(
    worksheet,
    columns,
    rows,
    pre_rows=None,
    progress_cb=None,
    cancel_event=None,
    total_hint: int = 0,
    max_data_rows: int = None,
    on_overflow_sheet=None,
):
    """Stream headers + rows in a SINGLE pass with O(1) memory and spillover."""
    col_count = len(columns)
    max_widths = [len(str(h)) for h in columns]
    row_iter = iter(rows)
    sample = list(itertools.islice(row_iter, 200))
    for row in sample:
        for col_idx, value in enumerate(row.values()):
            if col_idx >= col_count:
                break
            if value is not None:
                length = len(str(value))
                if length > max_widths[col_idx]:
                    max_widths[col_idx] = length

    _apply_column_widths(worksheet, max_widths)
    if pre_rows:
        for pre in pre_rows:
            worksheet.append(pre)
    _write_header_row(worksheet, columns)

    current_ws = worksheet
    sheet_rows = 0
    written = 0
    part_num = 1
    for row in itertools.chain(sample, row_iter):
        if max_data_rows and on_overflow_sheet is not None and sheet_rows >= max_data_rows:
            part_num += 1
            current_ws = on_overflow_sheet(part_num)
            _apply_column_widths(current_ws, max_widths)
            _write_header_row(current_ws, columns)
            sheet_rows = 0
        out = [
            _safe_cell(current_ws, value)
            for value in list(row.values())[:col_count]
        ]
        current_ws.append(out)
        sheet_rows += 1
        written += 1
        if written % _PROGRESS_EVERY_EXPORT == 0:
            _check_cancelled(cancel_event)
            if progress_cb is not None:
                progress_cb(written, total_hint, f"Exported {written:,} rows...")
            time.sleep(0)

    if progress_cb is not None:
        progress_cb(written, total_hint or written, f"Exported {written:,} rows.")


def _open_workbook(file_path: str, preferred_sheet: str = None):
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
    try:
        worksheet = None
        if preferred_sheet:
            target = preferred_sheet.strip().lower()
            for name in workbook.sheetnames:
                if name.strip().lower() == target:
                    candidate = workbook[name]
                    if hasattr(candidate, "iter_rows"):
                        worksheet = candidate
                        break
        if worksheet is None:
            active = workbook.active
            if active is not None and hasattr(active, "iter_rows"):
                worksheet = active
        if worksheet is None:
            for ws in getattr(workbook, "worksheets", ()):
                if hasattr(ws, "iter_rows"):
                    worksheet = ws
                    break
        if worksheet is None:
            raise ServiceError("The Excel file contains no readable worksheet.")
        return workbook, worksheet
    except ServiceError:
        workbook.close()
        raise
    except Exception:
        workbook.close()
        logger.exception("Unexpected error selecting worksheet: %s", file_path)
        raise ServiceError("Could not read the Excel file.")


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
