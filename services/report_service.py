"""Reporting logic: dashboard summary and all report data queries.

Each ``report_*`` function returns a tuple ``(columns, rows)`` where columns is
a list of header strings and rows is a list of dicts. The UI renders these
generically and the Excel service exports them the same way.
"""

import logging

from app import database, utils
from services import ServiceError, issue_service, student_service

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
def dashboard_summary() -> dict:
    """Return all headline numbers for the dashboard cards."""
    try:
        stats = database.fetch_one(
            "SELECT total_books, available_books, total_students, issued_books "
            "FROM library_stats WHERE id = 1"
        )
        if stats is None:
            total_books = available_books = total_students = issued_books = 0
        else:
            total_books = int(stats["total_books"])
            available_books = int(stats["available_books"])
            total_students = int(stats["total_students"])
            issued_books = int(stats["issued_books"])
        overdue_books = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues "
            "WHERE status = 'ISSUED' AND due_date IS NOT NULL "
            "AND TRIM(due_date) != '' AND due_date < ?",
            (utils.today_str(),),
            default=0,
        ))
        unique_titles = int(database.fetch_value(
            "SELECT COUNT(*) FROM books WHERE status = 'ACTIVE'",
            default=0,
        ))
        return {
            "total_books": total_books,
            "unique_titles": unique_titles,
            "available_books": available_books,
            "issued_books": issued_books,
            "total_students": total_students,
            "pending_returns": issued_books,
            "overdue_books": overdue_books,
        }
    except database.DatabaseError:
        logger.exception("dashboard_summary failed")
        raise ServiceError("Unable to load dashboard summary.")


def recent_issues(limit: int = 8):
    """Most recent issue records for the dashboard."""
    try:
        query = (
            "SELECT s.name AS student_name, b.title AS book_title, bi.issue_date, "
            "bi.due_date, bi.status FROM book_issues bi "
            "JOIN books b ON bi.book_id = b.id "
            "JOIN students s ON bi.student_id = s.id "
            "ORDER BY bi.id DESC LIMIT ?"
        )
        return [dict(r) for r in database.fetch_all(query, (limit,))]
    except database.DatabaseError:
        logger.exception("recent_issues failed")
        raise ServiceError("Unable to load recent issues.")


def recent_returns(limit: int = 8):
    """Most recent return records for the dashboard."""
    try:
        query = (
            "SELECT s.name AS student_name, b.title AS book_title, bi.issue_date, "
            "bi.return_date FROM book_issues bi "
            "JOIN books b ON bi.book_id = b.id "
            "JOIN students s ON bi.student_id = s.id "
            "WHERE bi.status = 'RETURNED' AND bi.return_date IS NOT NULL "
            "ORDER BY bi.return_date DESC, bi.id DESC LIMIT ?"
        )
        return [dict(r) for r in database.fetch_all(query, (limit,))]
    except database.DatabaseError:
        logger.exception("recent_returns failed")
        raise ServiceError("Unable to load recent returns.")


# ---------------------------------------------------------------------------
# Reports — each returns (columns, rows)
# ---------------------------------------------------------------------------
def report_all_books(search: str = ""):
    try:
        term = (search or "").strip()
        if len(term) >= 3:
            rows = database.fetch_all(
                "SELECT b.id, b.title, b.author, b.category, "
                "b.total_quantity, b.available_quantity, b.status "
                "FROM books_fts f JOIN books b ON b.id = f.rowid "
                "WHERE books_fts MATCH ? ORDER BY b.title ASC",
                (utils.fts_phrase(term),),
            )
        else:
            like = utils.like_pattern(term) if term else "%"
            rows = database.fetch_all(
                "SELECT id, title, author, category, "
                "total_quantity, available_quantity, status FROM books "
                "WHERE (title LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\' "
                "OR category LIKE ? ESCAPE '\\') "
                "ORDER BY title ASC",
                (like, like, like),
            )
        columns = ["ID", "Title", "Author", "Category",
                   "Total Qty", "Available Qty", "Status"]
        return columns, [dict(r) for r in rows]
    except database.DatabaseError:
        logger.exception("report_all_books failed")
        raise ServiceError("Unable to load book report.")


def report_available_books(search: str = ""):
    try:
        term = (search or "").strip()
        if len(term) >= 3:
            rows = database.fetch_all(
                "SELECT b.id, b.title, b.author, b.category, b.available_quantity "
                "FROM books_fts f JOIN books b ON b.id = f.rowid "
                "WHERE books_fts MATCH ? AND b.status = 'ACTIVE' "
                "AND b.available_quantity > 0 ORDER BY b.title ASC",
                (utils.fts_phrase(term),),
            )
        else:
            like = utils.like_pattern(term) if term else "%"
            rows = database.fetch_all(
                "SELECT id, title, author, category, available_quantity "
                "FROM books WHERE status = 'ACTIVE' AND available_quantity > 0 "
                "AND (title LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\' "
                "OR category LIKE ? ESCAPE '\\') ORDER BY title ASC",
                (like, like, like),
            )
        columns = ["ID", "Title", "Author", "Category", "Available Qty"]
        return columns, [dict(r) for r in rows]
    except database.DatabaseError:
        logger.exception("report_available_books failed")
        raise ServiceError("Unable to load available books report.")


def report_students(search: str = ""):
    try:
        students = student_service.get_students(search=search)
        rows = [{
            "student_code": s.get("student_code"),
            "name": s.get("name"),
            "class_name": s.get("class_name"),
            "division": (s.get("division") or "").strip().upper() or None,
            "status": s.get("status"),
        } for s in students]
        columns = ["Student ID", "Name", "Class", "Division", "Status"]
        return columns, rows
    except ServiceError:
        raise
    except database.DatabaseError:
        logger.exception("report_students failed")
        raise ServiceError("Unable to load student report.")


def report_issued_books(search: str = "", date_from: str = None, date_to: str = None):
    return _issue_report(status="ISSUED", search=search,
                         date_from=date_from, date_to=date_to)


def report_returned_books(search: str = "", date_from: str = None, date_to: str = None):
    return _issue_report(status="RETURNED", search=search,
                         date_from=date_from, date_to=date_to)


def report_pending_returns(search: str = ""):
    columns = ["Issue ID", "Student ID", "Student Name", "Book Title",
               "Issue Date", "Due Date", "Overdue Days"]
    rows = issue_service.get_pending_returns(search)
    result = []
    for r in rows:
        result.append({
            "issue_id": r["issue_id"],
            "student_code": r.get("student_code", ""),
            "student_name": r.get("student_name", ""),
            "book_title": r.get("book_title", ""),
            "issue_date": r.get("issue_date", ""),
            "due_date": r.get("due_date", ""),
            "overdue_days": r.get("overdue_days", 0),
        })
    return columns, result


def report_overdue(search: str = ""):
    columns = ["Issue ID", "Student ID", "Student Name", "Book Title",
               "Issue Date", "Due Date", "Overdue Days"]
    rows = issue_service.get_overdue_books(search)
    return columns, rows


def report_student_history(student_id: int):
    columns = ["Issue ID", "Book Title", "Class", "Issue Date", "Due Date",
               "Return Date", "Remarks"]
    history = student_service.get_student_history(student_id)
    rows = [{
        "issue_id": r.get("issue_id"),
        "book_title": r.get("book_title"),
        "class_at_issue": r.get("class_at_issue") or "-",
        "issue_date": r.get("issue_date"),
        "due_date": r.get("due_date"),
        "return_date": r.get("return_date"),
        "remarks": r.get("remarks"),
    } for r in history]
    return columns, rows


def report_lost_damaged(search: str = "", date_from: str = None, date_to: str = None):
    try:
        like = utils.like_pattern(search) if search else "%"
        clauses = [
            "bi.status IN ('LOST', 'DAMAGED')",
            "(s.student_code LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' "
            "OR b.title LIKE ? ESCAPE '\\')",
        ]
        params = [like, like, like]
        date_from = (date_from or "").strip() or None
        date_to = (date_to or "").strip() or None
        if date_from:
            clauses.append("bi.issue_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("bi.issue_date <= ?")
            params.append(f"{date_to} 23:59:59")
        where = " AND ".join(clauses)
        rows = database.fetch_all(
            f"SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
            f"b.title AS book_title, bi.issue_date, bi.status, bi.remarks "
            f"FROM book_issues bi JOIN books b ON bi.book_id = b.id "
            f"JOIN students s ON bi.student_id = s.id WHERE {where} "
            f"ORDER BY bi.issue_date DESC, bi.id DESC",
            tuple(params),
        )
        columns = ["Issue ID", "Student ID", "Student Name", "Book Title",
                   "Issue Date", "Status", "Remarks"]
        return columns, [dict(r) for r in rows]
    except database.DatabaseError:
        logger.exception("report_lost_damaged failed")
        raise ServiceError("Unable to load lost/damaged books report.")


def list_academic_years() -> list[str]:
    """Return distinct academic year labels newest-first for report filters."""
    years: set[str] = {utils.get_academic_year()}
    try:
        for r in database.fetch_all(
            "SELECT academic_year_from, academic_year_to FROM promotion_runs"
        ):
            for val in (r["academic_year_from"], r["academic_year_to"]):
                cleaned = (val or "").strip()
                if cleaned:
                    years.add(cleaned)
        for r in database.fetch_all(
            "SELECT DISTINCT issue_date FROM book_issues WHERE issue_date IS NOT NULL"
        ):
            d = utils.parse_date(r["issue_date"])
            if d is not None:
                years.add(utils.default_academic_year(d))
    except database.DatabaseError:
        pass
    return sorted(years, reverse=True)


def report_most_issued_books(search: str = "", date_from: str = None, date_to: str = None):
    try:
        like = utils.like_pattern(search) if search else "%"
        join_clauses = ["bi.book_id = b.id"]
        params: list = []
        date_from = (date_from or "").strip() or None
        date_to = (date_to or "").strip() or None
        if date_from:
            join_clauses.append("bi.issue_date >= ?")
            params.append(date_from)
        if date_to:
            join_clauses.append("bi.issue_date <= ?")
            params.append(f"{date_to} 23:59:59")
        params.extend([like, like, like])
        join_sql = " AND ".join(join_clauses)
        rows = database.fetch_all(
            f"SELECT b.id, b.title, b.author, b.category, "
            f"COUNT(bi.id) AS issue_count "
            f"FROM books b LEFT JOIN book_issues bi ON {join_sql} "
            f"WHERE (b.title LIKE ? ESCAPE '\\' OR b.author LIKE ? ESCAPE '\\' "
            f"OR b.category LIKE ? ESCAPE '\\') "
            f"GROUP BY b.id ORDER BY issue_count DESC, b.title ASC",
            tuple(params),
        )
        columns = ["ID", "Title", "Author", "Category", "Times Issued"]
        return columns, [dict(r) for r in rows]
    except database.DatabaseError:
        logger.exception("report_most_issued_books failed")
        raise ServiceError("Unable to load most issued books report.")


def report_date_wise_issue(date_from: str = None, date_to: str = None):
    return _issue_query(
        "issue_date", date_from=date_from, date_to=date_to, require_date_not_null=True
    )


def report_date_wise_return(date_from: str = None, date_to: str = None):
    return _issue_query(
        "return_date",
        status="RETURNED",
        date_from=date_from,
        date_to=date_to,
        require_date_not_null=True,
    )


# ---------------------------------------------------------------------------
# Internal shared builders
# ---------------------------------------------------------------------------
def _issue_report(status, search="", date_from=None, date_to=None):
    date_col = "return_date" if status == "RETURNED" else "issue_date"
    return _issue_query(
        date_col,
        status=status,
        search=search,
        date_from=date_from,
        date_to=date_to,
        include_search=True,
    )


def _issue_query(
    date_col: str,
    status: str = None,
    search: str = "",
    date_from: str = None,
    date_to: str = None,
    require_date_not_null: bool = False,
    include_search: bool = False,
):
    if date_col not in ("issue_date", "return_date"):
        raise ValueError(f"Unsupported date column: {date_col}")
    try:
        clauses = []
        params = []
        if require_date_not_null:
            clauses.append(f"bi.{date_col} IS NOT NULL")
        if status:
            clauses.append("bi.status = ?")
            params.append(status)
        if include_search:
            term = (search or "").strip()
            if term:
                like = utils.like_pattern(term)
                clauses.append(
                    "(s.student_code LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' "
                    "OR b.title LIKE ? ESCAPE '\\')"
                )
                params.extend([like, like, like])
        date_from = (date_from or "").strip() or None
        date_to = (date_to or "").strip() or None
        if date_from:
            clauses.append(f"bi.{date_col} >= ?")
            params.append(date_from)
        if date_to:
            clauses.append(f"bi.{date_col} <= ?")
            params.append(f"{date_to} 23:59:59")
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        rows = database.fetch_all(
            f"SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
            f"b.title AS book_title, bi.issue_date, bi.due_date, bi.return_date, "
            f"bi.status FROM book_issues bi JOIN books b ON bi.book_id = b.id "
            f"JOIN students s ON bi.student_id = s.id {where}"
            f"ORDER BY bi.{date_col} DESC, bi.id DESC",
            tuple(params),
        )
        columns = ["Issue ID", "Student ID", "Student Name", "Book Title",
                   "Issue Date", "Due Date", "Return Date", "Status"]
        return columns, [dict(r) for r in rows]
    except database.DatabaseError:
        logger.exception("_issue_query failed")
        raise ServiceError("Unable to load the requested report.")
