"""Issue / return business logic.

Both issue and return run inside a single SQLite transaction so the issue
record and the book's ``available_quantity`` always stay consistent — if any
step fails, the whole operation rolls back.
"""

from app import database, utils, validators
from services import ServiceError


def issue_book(student_id: int, book_id: int, issue_date: str,
               due_date: str = None, remarks: str = "") -> int:
    """Issue a book to a student atomically. Returns the new issue id.

    Validates active student/book, availability, duplicate pending issue, and
    date rules before writing. Decrements available_quantity by exactly 1.
    """
    if not student_id:
        raise ServiceError("Please select a student.")
    if not book_id:
        raise ServiceError("Please select a book.")

    date_check = validators.validate_issue_dates(issue_date, due_date)
    if not date_check:
        raise ServiceError(date_check.message)

    issue_date = utils.parse_date(issue_date).strftime(utils.DATE_FORMAT)
    if due_date is not None and str(due_date).strip() != "":
        due_date = utils.parse_date(due_date).strftime(utils.DATE_FORMAT)
    else:
        due_date = None

    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            student = conn.execute(
                "SELECT * FROM students WHERE id = ?", (student_id,)
            ).fetchone()
            if student is None:
                raise ServiceError("Student not found.")
            if student["status"] != "ACTIVE":
                raise ServiceError("Cannot issue book to an inactive student.")

            book = conn.execute(
                "SELECT * FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            if book is None:
                raise ServiceError("Book not found.")
            if book["status"] != "ACTIVE":
                raise ServiceError("Cannot issue an inactive book.")
            if book["available_quantity"] <= 0:
                raise ServiceError("This book is currently not available.")

            # Duplicate pending issue guard (also enforced by a unique index).
            existing = conn.execute(
                "SELECT id FROM book_issues WHERE student_id = ? AND book_id = ? "
                "AND status = 'ISSUED'",
                (student_id, book_id),
            ).fetchone()
            if existing is not None:
                raise ServiceError("This student already has this book issued.")

            cursor = conn.execute(
                "INSERT INTO book_issues (book_id, student_id, issue_date, "
                "due_date, return_date, status, remarks, class_at_issue, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, NULL, 'ISSUED', ?, ?, ?, ?)",
                (
                    book_id,
                    student_id,
                    issue_date,
                    due_date or None,
                    (remarks or "").strip() or None,
                    (student["class_name"] or "").strip() or None,
                    now,
                    now,
                ),
            )
            issue_id = cursor.lastrowid

            # Decrement availability only if a copy is genuinely free.
            updated = conn.execute(
                "UPDATE books SET available_quantity = available_quantity - 1, "
                "updated_at = ? WHERE id = ? AND available_quantity > 0",
                (now, book_id),
            )
            if updated.rowcount != 1:
                raise ServiceError("This book is currently not available.")
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_issue_error(exc)) from exc

    utils.log_activity(
        "BOOK_ISSUED",
        f"Book id={book_id} issued to student id={student_id}",
    )
    return issue_id


def return_book(issue_id: int, return_date: str, remarks: str = None) -> None:
    """Return an issued book atomically.

    Only ISSUED records can be returned. Sets status/return_date and increments
    available_quantity by exactly 1 (never above total_quantity).
    """
    if not issue_id:
        raise ServiceError("Please select an issued book record.")

    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            issue = conn.execute(
                "SELECT * FROM book_issues WHERE id = ?", (issue_id,)
            ).fetchone()
            if issue is None:
                raise ServiceError("Issue record not found.")
            if issue["status"] != "ISSUED":
                if issue["status"] == "RETURNED":
                    raise ServiceError("This book has already been returned.")
                raise ServiceError(
                    f"This issue record is marked {issue['status']} and cannot be returned."
                )

            date_check = validators.validate_return_date(
                issue["issue_date"], return_date
            )
            if not date_check:
                raise ServiceError(date_check.message)

            canon_return = utils.parse_date(return_date).strftime(utils.DATE_FORMAT)
            # Legacy timestamped issue_date (e.g. "2026-07-01 10:30:00") compares
            # lexicographically greater than "2026-07-01" in SQLite's CHECK constraint.
            issue_date_str = str(issue["issue_date"] or "")
            if (
                canon_return < issue_date_str
                and utils.parse_date(canon_return) == utils.parse_date(issue_date_str)
            ):
                canon_return = issue_date_str
            trimmed_remarks = "" if remarks is None else str(remarks).strip()
            new_remarks = trimmed_remarks if trimmed_remarks else issue["remarks"]
            updated = conn.execute(
                "UPDATE book_issues SET status = 'RETURNED', return_date = ?, "
                "remarks = ?, updated_at = ? WHERE id = ? AND status = 'ISSUED'",
                (canon_return, new_remarks, now, issue_id),
            )
            if updated.rowcount != 1:
                raise ServiceError("This book has already been returned.")

            # Recompute availability from active + damaged issues so over-issued
            # or damaged books never inflate available_quantity.
            remaining = conn.execute(
                "SELECT COUNT(*) FROM book_issues "
                "WHERE book_id = ? AND status IN ('ISSUED', 'DAMAGED')",
                (issue["book_id"],),
            ).fetchone()[0]
            conn.execute(
                "UPDATE books SET available_quantity = MAX(0, total_quantity - ?), "
                "updated_at = ? WHERE id = ?",
                (remaining, now, issue["book_id"]),
            )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_issue_error(exc)) from exc

    utils.log_activity("BOOK_RETURNED", f"Issue id={issue_id} returned")


def mark_lost(issue_id: int, remarks: str = None) -> None:
    """Mark an ISSUED book as LOST and reduce total_quantity by 1."""
    if not issue_id:
        raise ServiceError("Please select an issued book record.")

    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            issue = conn.execute(
                "SELECT * FROM book_issues WHERE id = ?", (issue_id,)
            ).fetchone()
            if issue is None:
                raise ServiceError("Issue record not found.")
            if issue["status"] != "ISSUED":
                raise ServiceError(
                    f"This issue record is marked {issue['status']} and cannot be marked lost."
                )

            trimmed_remarks = "" if remarks is None else str(remarks).strip()
            new_remarks = trimmed_remarks if trimmed_remarks else issue["remarks"]
            updated = conn.execute(
                "UPDATE book_issues SET status = 'LOST', remarks = ?, updated_at = ? "
                "WHERE id = ? AND status = 'ISSUED'",
                (new_remarks, now, issue_id),
            )
            if updated.rowcount != 1:
                raise ServiceError("This issue record is no longer active.")

            unavailable = conn.execute(
                "SELECT COUNT(*) FROM book_issues "
                "WHERE book_id = ? AND status IN ('ISSUED', 'DAMAGED')",
                (issue["book_id"],),
            ).fetchone()[0]
            conn.execute(
                "UPDATE books SET "
                "total_quantity = MAX(0, total_quantity - 1), "
                "available_quantity = MAX(0, MAX(0, total_quantity - 1) - ?), "
                "updated_at = ? WHERE id = ?",
                (unavailable, now, issue["book_id"]),
            )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_issue_error(exc)) from exc

    utils.log_activity("BOOK_LOST", f"Issue id={issue_id} marked LOST")


def mark_damaged(issue_id: int, remarks: str = None) -> None:
    """Mark an ISSUED book as DAMAGED (keeps total_quantity, does not restore availability)."""
    if not issue_id:
        raise ServiceError("Please select an issued book record.")

    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            issue = conn.execute(
                "SELECT * FROM book_issues WHERE id = ?", (issue_id,)
            ).fetchone()
            if issue is None:
                raise ServiceError("Issue record not found.")
            if issue["status"] != "ISSUED":
                raise ServiceError(
                    f"This issue record is marked {issue['status']} and cannot be marked damaged."
                )

            trimmed_remarks = "" if remarks is None else str(remarks).strip()
            new_remarks = trimmed_remarks if trimmed_remarks else issue["remarks"]
            updated = conn.execute(
                "UPDATE book_issues SET status = 'DAMAGED', remarks = ?, updated_at = ? "
                "WHERE id = ? AND status = 'ISSUED'",
                (new_remarks, now, issue_id),
            )
            if updated.rowcount != 1:
                raise ServiceError("This issue record is no longer active.")
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_issue_error(exc)) from exc

    utils.log_activity("BOOK_DAMAGED", f"Issue id={issue_id} marked DAMAGED")


def get_pending_for_students(student_ids: list[int]) -> list[dict]:
    """All ISSUED records for the given student IDs, with overdue days."""
    ids = [int(sid) for sid in (student_ids or ()) if sid]
    if not ids:
        return []
    today = utils.today_str()
    result: list[dict] = []
    try:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ",".join("?" * len(chunk))
            rows = database.fetch_all(
                "SELECT bi.id AS issue_id, s.id AS student_id, s.student_code, "
                "s.name AS student_name, s.class_name, s.division, "
                "b.id AS book_id, b.title AS book_title, "
                "bi.issue_date, bi.due_date, bi.status "
                "FROM book_issues bi "
                "JOIN books b ON bi.book_id = b.id "
                "JOIN students s ON bi.student_id = s.id "
                f"WHERE bi.status = 'ISSUED' AND s.id IN ({ph}) "
                "ORDER BY s.name ASC, bi.due_date IS NULL, bi.due_date ASC",
                tuple(chunk),
            )
            for row in rows:
                item = dict(row)
                item["overdue_days"] = utils.overdue_days(item.get("due_date"), today)
                result.append(item)
    except database.DatabaseError:
        raise ServiceError("Could not load pending books for selected students.")
    return result


def get_pending_returns(search: str = "", limit: int = None):
    """All ISSUED records with student/book details and overdue days."""
    like = utils.like_pattern(search) if search else "%"
    params = [like, like, like]
    limit_sql = ""
    if limit is not None:
        limit_sql = " LIMIT ?"
        params.append(int(limit))
    query = (
        "SELECT bi.id AS issue_id, s.id AS student_id, s.student_code, "
        "s.name AS student_name, b.id AS book_id, b.title AS book_title, "
        "bi.issue_date, bi.due_date, bi.status "
        "FROM book_issues bi "
        "JOIN books b ON bi.book_id = b.id "
        "JOIN students s ON bi.student_id = s.id "
        "WHERE bi.status = 'ISSUED' AND "
        "(s.student_code LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' "
        "OR b.title LIKE ? ESCAPE '\\') "
        f"ORDER BY bi.due_date IS NULL, bi.due_date ASC{limit_sql}"
    )
    try:
        rows = database.fetch_all(query, tuple(params))
    except database.DatabaseError:
        raise ServiceError("Could not load pending returns.")
    today = utils.today_str()
    result = []
    for row in rows:
        item = dict(row)
        item["overdue_days"] = utils.overdue_days(item.get("due_date"), today)
        result.append(item)
    return result


def get_overdue_books(search: str = ""):
    """ISSUED records whose due date is in the past, with overdue days.

    If ``search`` is provided, filters by student code, name, or book title.
    """
    like = utils.like_pattern(search) if search else "%"
    today = utils.today_str()
    query = (
        "SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
        "b.title AS book_title, bi.issue_date, bi.due_date "
        "FROM book_issues bi "
        "JOIN books b ON bi.book_id = b.id "
        "JOIN students s ON bi.student_id = s.id "
        "WHERE bi.status = 'ISSUED' AND bi.due_date IS NOT NULL "
        "AND TRIM(bi.due_date) != '' AND bi.due_date < ? "
        "AND (s.student_code LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' "
        "OR b.title LIKE ? ESCAPE '\\') "
        "ORDER BY bi.due_date ASC"
    )
    try:
        rows = database.fetch_all(query, (today, like, like, like))
    except database.DatabaseError:
        raise ServiceError("Could not load overdue books.")
    result = []
    for row in rows:
        item = dict(row)
        item["overdue_days"] = utils.overdue_days(item.get("due_date"), today)
        result.append(item)
    return result


def get_issue(issue_id: int):
    """Full detail for one issue record joined with student and book."""
    query = (
        "SELECT bi.*, s.student_code, s.name AS student_name, "
        "b.title AS book_title, b.total_quantity, b.available_quantity "
        "FROM book_issues bi "
        "JOIN books b ON bi.book_id = b.id "
        "JOIN students s ON bi.student_id = s.id WHERE bi.id = ?"
    )
    try:
        row = database.fetch_one(query, (issue_id,))
    except database.DatabaseError:
        raise ServiceError("Could not load issue details.")
    return dict(row) if row is not None else None


def _friendly_issue_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "unique" in text:
        return "This student already has this book issued."
    if "return_date" in text and "check" in text:
        return "Return date cannot be earlier than the issue date."
    if "check" in text:
        return "Quantity limits prevent this action."
    return "Something went wrong while saving. Please try again."
