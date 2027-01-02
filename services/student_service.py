"""Student business logic: add, edit, deactivate, search, issue history."""

import logging
import re
import time

from app import config, database, utils, validators
from services import ServiceError

logger = logging.getLogger(__name__)


def _build_students_query(
    search: str = "",
    status: str = None,
    class_name: str = None,
    division: str = None,
    limit: int = None,
    count_only: bool = False,
) -> tuple[str, tuple]:
    """Build SQL and params for filtering students."""
    term = (search or "").strip()
    clauses = []
    params = []

    if status in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
        clauses.append("s.status = ?")
        params.append(status)

    if class_name:
        clauses.append("LOWER(TRIM(COALESCE(s.class_name, ''))) = LOWER(TRIM(?))")
        params.append(class_name)

    if division:
        clauses.append("UPPER(TRIM(s.division)) = ?")
        params.append(str(division).strip().upper())

    if len(term) >= 3:
        clauses.insert(0, "students_fts MATCH ?")
        params.insert(0, utils.fts_phrase(term))
        from_sql = "FROM students_fts f JOIN students s ON s.id = f.rowid"
    elif term:
        like = utils.like_pattern(term)
        clauses.insert(
            0,
            "(s.student_code LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' "
            "OR s.class_name LIKE ? ESCAPE '\\' OR s.division LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [like, like, like, like]
        from_sql = "FROM students s"
    else:
        from_sql = "FROM students s"

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    if count_only:
        return f"SELECT COUNT(*) {from_sql} {where}", tuple(params)
    limit_sql = ""
    if limit is not None:
        limit_sql = " LIMIT ?"
        params.append(int(limit))
    return f"SELECT s.* {from_sql} {where} ORDER BY s.name ASC{limit_sql}", tuple(params)


def count_students(search: str = "", status: str = None, class_name: str = None,
                   division: str = None) -> int:
    """Return exact count of students matching the given filters."""
    query, params = _build_students_query(
        search=search, status=status, class_name=class_name,
        division=division, count_only=True,
    )
    try:
        return int(database.fetch_value(query, params, default=0))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to count student records.") from exc


def get_students(search: str = "", status: str = None, class_name: str = None,
                 division: str = None, limit: int = None):
    """Return students matching the search text and filters."""
    query, params = _build_students_query(
        search=search, status=status, class_name=class_name,
        division=division, limit=limit,
    )
    try:
        rows = database.fetch_all(query, params)
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load student records.") from exc
    return [_upper_division(dict(r)) for r in rows]


def iter_students(search: str = "", status: str = None, class_name: str = None,
                  division: str = None, batch_size: int = 5000):
    """Stream students matching the filters in bounded-memory chunks."""
    query, params = _build_students_query(
        search=search, status=status, class_name=class_name, division=division,
    )
    conn = database.get_connection()
    try:
        cursor = conn.execute(query, params)
        while True:
            chunk = cursor.fetchmany(batch_size)
            if not chunk:
                break
            for row in chunk:
                yield _upper_division(dict(row))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to stream student records.") from exc
    finally:
        conn.close()


def get_student(student_id: int):
    try:
        row = database.fetch_one("SELECT * FROM students WHERE id = ?", (student_id,))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load student record.") from exc
    return _upper_division(utils.row_to_dict(row))


def get_active_students(search: str = "", limit: int = None):
    """Active students matching the search text (for the Issue screen)."""
    return get_students(search=search, status=config.STATUS_ACTIVE, limit=limit)


def add_student(data: dict) -> int:
    """Validate and insert a new student. Returns new student id."""
    code = (data.get("student_code") or "").strip().upper()
    name = (data.get("name") or "").strip()

    result = validators.validate_student_form(code, name)
    if not result:
        raise ServiceError(result.message)

    if _code_exists(code):
        raise ServiceError("A student with this Student ID already exists.")

    division = (data.get("division") or "").strip().upper() or None

    now = utils.now_timestamp()
    try:
        student_id = database.execute(
            "INSERT INTO students (student_code, name, class_name, division, "
            "status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                (data.get("class_name") or "").strip() or None,
                division,
                data.get("status") or config.STATUS_ACTIVE,
                now,
                now,
            ),
        )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity("STUDENT_ADDED", f"Student added: {name} ({code})")
    return student_id


def update_student(student_id: int, data: dict) -> None:
    """Validate and update an existing student."""
    student = get_student(student_id)
    if student is None:
        raise ServiceError("Student not found.")

    code = (data.get("student_code") or "").strip().upper()
    name = (data.get("name") or "").strip()
    result = validators.validate_student_form(code, name)
    if not result:
        raise ServiceError(result.message)

    if _code_exists(code, exclude_id=student_id):
        raise ServiceError("Another student with this Student ID already exists.")

    division = (data.get("division") or "").strip().upper() or None

    try:
        database.execute(
            "UPDATE students SET student_code = ?, name = ?, class_name = ?, "
            "division = ?, status = ?, "
            "updated_at = ? WHERE id = ?",
            (
                code,
                name,
                (data.get("class_name") or "").strip() or None,
                division,
                data.get("status") or student["status"],
                utils.now_timestamp(),
                student_id,
            ),
        )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity("STUDENT_UPDATED", f"Student updated: {name} ({code})")


def delete_student(student_id: int) -> None:
    """Permanently delete a student and all their history.

    Refused if the student has any currently ISSUED books.
    Recomputes available_quantity for books whose DAMAGED rows are removed.
    All operations run inside a single transaction.
    """
    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            student = conn.execute(
                "SELECT id, name, student_code FROM students WHERE id = ?",
                (student_id,),
            ).fetchone()
            if student is None:
                raise ServiceError("Student not found.")
            pending = int(conn.execute(
                "SELECT COUNT(*) FROM book_issues "
                "WHERE student_id = ? AND status = 'ISSUED'",
                (student_id,),
            ).fetchone()[0])
            if pending > 0:
                raise ServiceError(
                    "This student cannot be deleted because they still have one or "
                    "more books issued. Return all books before deleting the student."
                )
            damaged_books = [
                r[0] for r in conn.execute(
                    "SELECT DISTINCT book_id FROM book_issues "
                    "WHERE student_id = ? AND status = 'DAMAGED'",
                    (student_id,),
                ).fetchall()
            ]
            name = student["name"]
            code = student["student_code"]
            conn.execute(
                "DELETE FROM book_issues WHERE student_id = ?", (student_id,)
            )
            conn.execute(
                "DELETE FROM students WHERE id = ?", (student_id,)
            )
            for bid in damaged_books:
                remaining = int(conn.execute(
                    "SELECT COUNT(*) FROM book_issues "
                    "WHERE book_id = ? AND status IN ('ISSUED', 'DAMAGED')",
                    (bid,),
                ).fetchone()[0])
                conn.execute(
                    "UPDATE books SET available_quantity = MAX(0, total_quantity - ?), "
                    "updated_at = ? WHERE id = ?",
                    (remaining, now, bid),
                )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity(
        "STUDENT_DELETED",
        f"Student deleted: {name} ({code})",
    )


def get_pending_count(student_id: int) -> int:
    """Number of books this student currently has out."""
    try:
        val = database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE student_id = ? AND status = 'ISSUED'",
            (student_id,),
            default=0,
        )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load pending count.") from exc
    return int(val)


def get_student_history(student_id: int):
    """Full issue/return history for one student, newest first."""
    query = (
        "SELECT bi.id AS issue_id, b.title AS book_title, bi.class_at_issue, bi.issue_date, "
        "bi.due_date, bi.return_date, bi.status, bi.remarks "
        "FROM book_issues bi JOIN books b ON bi.book_id = b.id "
        "WHERE bi.student_id = ? ORDER BY bi.issue_date DESC, bi.id DESC"
    )
    try:
        rows = database.fetch_all(query, (student_id,))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load student history.") from exc
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Duplicate-aware import (used by Excel import)
# ---------------------------------------------------------------------------

def import_students_batch(students: list[dict]) -> dict:
    """Import many students in a single transaction.

    Each student dict must have: student_code, name, class_name, division.
    Uses student_code as the unique key. Division is uppercased.

    Returns dict with keys: imported, updated, skipped, errors, error_details
    (list of (student_code, reason) tuples).
    """
    imported = 0
    updated = 0
    skipped = 0
    errors = 0
    error_details = []

    existing = {}
    candidate_codes = list({
        (d.get("student_code") or "").strip().upper()
        for d in students
        if (d.get("student_code") or "").strip()
    })
    now = utils.now_timestamp()
    t0 = time.perf_counter()
    try:
        with database.transaction() as conn:
            for i in range(0, len(candidate_codes), 500):
                chunk = candidate_codes[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                for r in conn.execute(
                    f"SELECT * FROM students WHERE UPPER(student_code) IN ({placeholders})",
                    tuple(chunk),
                ).fetchall():
                    d = dict(r)
                    existing[(d["student_code"] or "").strip().upper()] = d

            for data in students:
                code = (data.get("student_code") or "").strip().upper()
                name = (data.get("name") or "").strip()
                result = validators.validate_student_form(code, name)
                if not result:
                    errors += 1
                    error_details.append((code, result.message))
                    continue

                has_class = bool(data.get("has_class", True))
                has_division = bool(data.get("has_division", True))
                division = (data.get("division") or "").strip().upper() or None
                class_name = (data.get("class_name") or "").strip() or None

                if code in existing:
                    ex = existing[code]
                    ex_name = (ex.get("name") or "").strip()
                    ex_class = (ex.get("class_name") or "").strip() or None
                    ex_div = (ex.get("division") or "").strip().upper() or None
                    if not has_class:
                        class_name = ex_class
                    if not has_division:
                        division = ex_div

                    if ex_name == name and ex_class == class_name and ex_div == division:
                        skipped += 1
                        continue

                    conn.execute(
                        "UPDATE students SET name=?, class_name=?, division=?, "
                        "updated_at=? WHERE id=?",
                        (name, class_name, division, now, ex["id"]),
                    )
                    ex["name"] = name
                    ex["class_name"] = class_name
                    ex["division"] = division
                    updated += 1
                else:
                    cursor = conn.execute(
                        "INSERT INTO students (student_code, name, class_name, "
                        "division, status, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (code, name, class_name, division,
                         config.STATUS_ACTIVE, now, now),
                    )
                    existing[code] = {
                        "id": cursor.lastrowid,
                        "name": name,
                        "class_name": class_name,
                        "division": division,
                    }
                    imported += 1
    except database.DatabaseError as exc:
        raise ServiceError("Error during batch import.") from exc

    db_elapsed = time.perf_counter() - t0
    logger.debug(
        "import_students_batch: %d rows, %d ins, %d upd, %d skip in %.4fs",
        len(students), imported, updated, skipped, db_elapsed,
    )

    if imported or updated:
        utils.log_activity(
            "STUDENTS_IMPORTED",
            f"Imported {imported}, updated {updated}, "
            f"skipped {skipped} students from Excel",
        )
    return {
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "error_details": error_details,
    }


# ---------------------------------------------------------------------------
# Year-end class promotion / rollover
# ---------------------------------------------------------------------------

_PRESCHOOL_NEXT = {
    "nursery": ("promote", "LKG"),
    "lkg": ("promote", "UKG"),
    "ukg": ("promote", "1"),
    "kg": ("promote", "1"),
}

_PRESCHOOL_ORDER = {
    "nursery": -4,
    "lkg": -3,
    "ukg": -2,
    "kg": -1,
}

_CLASS_NUM_RE = re.compile(r"^(?:(class|grade|std\.?)\s*)?(\d+)$", re.IGNORECASE)


def suggest_next_class(class_name: str) -> tuple[str, str]:
    """Suggest ``(action, to_class)`` for a given class label.

    ``action`` is one of ``promote``, ``graduate``, or ``skip``.
    """
    cleaned = (class_name or "").strip()
    if not cleaned:
        return ("skip", "")
    lower = cleaned.lower()
    if lower in _PRESCHOOL_NEXT:
        return _PRESCHOOL_NEXT[lower]
    match = _CLASS_NUM_RE.match(cleaned)
    if match:
        prefix = match.group(1) or ""
        num = int(match.group(2))
        if num >= 12:
            return ("graduate", "")
        if num >= 1:
            sep = " " if prefix else ""
            return ("promote", f"{prefix}{sep}{num + 1}")
    return ("skip", "")


def _class_sort_key(class_name: str):
    cleaned = (class_name or "").strip()
    lower = cleaned.lower()
    if lower in _PRESCHOOL_ORDER:
        return (0, _PRESCHOOL_ORDER[lower], lower)
    match = _CLASS_NUM_RE.match(cleaned)
    if match:
        return (1, int(match.group(2)), lower)
    return (2, 0, lower)


def get_class_summary() -> list[dict]:
    """Return active student counts and pending-return counts per class."""
    query = (
        "SELECT TRIM(s.class_name) AS class_name, "
        "COUNT(DISTINCT s.id) AS active_count, "
        "COUNT(DISTINCT CASE WHEN bi.status = 'ISSUED' THEN s.id END) AS pending_students "
        "FROM students s "
        "LEFT JOIN book_issues bi ON bi.student_id = s.id AND bi.status = 'ISSUED' "
        "WHERE s.status = 'ACTIVE' AND s.class_name IS NOT NULL AND TRIM(s.class_name) != '' "
        "GROUP BY TRIM(s.class_name)"
    )
    try:
        rows = database.fetch_all(query)
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load class summary.") from exc

    items = []
    for row in rows:
        cname = row["class_name"]
        action, next_cls = suggest_next_class(cname)
        items.append({
            "class_name": cname,
            "active_count": int(row["active_count"]),
            "pending_students": int(row["pending_students"]),
            "suggested_action": action,
            "suggested_next": next_cls,
        })
    items.sort(key=lambda item: _class_sort_key(item["class_name"]))
    return items


def promote_classes(mappings: list[dict], allow_pending_graduation: bool = False) -> dict:
    """Atomically promote or graduate active students according to ``mappings``.

    Snapshots student IDs before applying any UPDATE so sequential promotions
    (e.g. Class 1 -> 2 and Class 2 -> 3) never double-promote a student.
    """
    actionable = []
    seen_from = set()
    for item in mappings or []:
        from_class = (item.get("from_class") or "").strip()
        action = (item.get("action") or "skip").strip().lower()
        to_class = (item.get("to_class") or "").strip()
        if not from_class or action == "skip":
            continue
        if from_class in seen_from:
            raise ServiceError(f"Duplicate mapping for class '{from_class}'.")
        seen_from.add(from_class)
        if action == "promote":
            if not to_class:
                raise ServiceError(f"Please enter a target class for '{from_class}'.")
            if to_class == from_class:
                continue
        elif action != "graduate":
            raise ServiceError(f"Invalid promotion action: {action}")
        actionable.append({
            "from_class": from_class,
            "action": action,
            "to_class": to_class,
        })

    if not actionable:
        raise ServiceError("No class changes selected.")

    now = utils.now_timestamp()
    promoted = 0
    graduated = 0
    blocked_students = []

    try:
        with database.transaction() as conn:
            # 1) Snapshot student IDs for every class BEFORE any updates.
            snapshots = []
            for m in actionable:
                rows = conn.execute(
                    "SELECT id FROM students WHERE status = 'ACTIVE' AND TRIM(class_name) = ?",
                    (m["from_class"],),
                ).fetchall()
                ids = [r[0] for r in rows]
                if ids:
                    snapshots.append((m, ids))

            # 2) Identify students with pending books on graduate mappings.
            for m, ids in snapshots:
                if m["action"] == "promote":
                    for i in range(0, len(ids), 500):
                        chunk = ids[i:i + 500]
                        ph = ",".join("?" * len(chunk))
                        conn.execute(
                            f"UPDATE students SET class_name = ?, updated_at = ? "
                            f"WHERE id IN ({ph})",
                            (m["to_class"], now, *chunk),
                        )
                    promoted += len(ids)
                else:
                    pending_ids = set()
                    if not allow_pending_graduation:
                        for i in range(0, len(ids), 500):
                            chunk = ids[i:i + 500]
                            ph = ",".join("?" * len(chunk))
                            prows = conn.execute(
                                f"SELECT DISTINCT s.id, s.student_code, s.name, s.class_name "
                                f"FROM students s JOIN book_issues bi ON bi.student_id = s.id "
                                f"WHERE bi.status = 'ISSUED' AND s.id IN ({ph}) "
                                f"ORDER BY s.name ASC",
                                tuple(chunk),
                            ).fetchall()
                            for pr in prows:
                                pending_ids.add(pr["id"])
                                blocked_students.append(dict(pr))
                    to_graduate = [sid for sid in ids if sid not in pending_ids]
                    for i in range(0, len(to_graduate), 500):
                        chunk = to_graduate[i:i + 500]
                        ph = ",".join("?" * len(chunk))
                        conn.execute(
                            f"UPDATE students SET status = ?, updated_at = ? "
                            f"WHERE id IN ({ph})",
                            (config.STATUS_INACTIVE, now, *chunk),
                        )
                    graduated += len(to_graduate)
    except database.DatabaseError as exc:
        raise ServiceError("Unable to complete year-end promotion.") from exc

    utils.log_activity(
        "YEAR_END_PROMOTION",
        f"Promoted {promoted}, graduated {graduated}, "
        f"blocked {len(blocked_students)} student(s) across {len(actionable)} class(es)",
    )
    return {
        "promoted": promoted,
        "graduated": graduated,
        "blocked_graduation": len(blocked_students),
        "blocked_students": blocked_students,
        "classes_processed": len(actionable),
    }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------
def _code_exists(code: str, exclude_id: int = None) -> bool:
    code = (code or "").strip().upper()
    if exclude_id:
        row = database.fetch_one(
            "SELECT id FROM students WHERE UPPER(student_code) = ? AND id != ?",
            (code, exclude_id),
        )
    else:
        row = database.fetch_one(
            "SELECT id FROM students WHERE UPPER(student_code) = ?", (code,)
        )
    return row is not None


def _friendly_db_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "unique" in text and "student_code" in text:
        return "A student with this Student ID already exists."
    return "Unable to save the student. Please try again."


def _upper_division(student):
    """Uppercase division in a student dict (or None)."""
    if student is not None and student.get("division"):
        student["division"] = student["division"].strip().upper()
    return student
