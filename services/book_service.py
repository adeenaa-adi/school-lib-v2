"""Book business logic: add, edit, delete, search, quantity helpers."""

from app import config, database, utils, validators
from services import ServiceError


def get_books(search: str = "", status: str = None, availability: str = None,
              limit: int = None):
    """Return books matching the given search text and filters.

    - ``search`` matches title/author/category (case-insensitive). Uses the
      FTS5 trigram index for queries of 3+ characters and LIKE for 1–2 chars.
    - ``status`` filters ACTIVE/INACTIVE (None = all).
    - ``availability`` may be 'available' or 'issued' (issued = some copies out).
    - ``limit`` caps rows returned from SQL (useful for UI tables on large DBs).
    """
    term = (search or "").strip()
    clauses = []
    params = []

    if status in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
        clauses.append("b.status = ?")
        params.append(status)

    if availability == "available":
        clauses.append("b.available_quantity > 0")
    elif availability == "issued":
        clauses.append("b.available_quantity < b.total_quantity")

    sort_in_python = False
    if len(term) >= 3:
        phrase = utils.fts_phrase(term)
        like = utils.like_pattern(term)
        clauses.insert(
            0,
            "(b.id IN (SELECT rowid FROM books_fts WHERE books_fts MATCH ?) "
            "OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [phrase, like]
        from_sql = "FROM books b"
        if limit is not None:
            try:
                probe = database.fetch_all(
                    "SELECT rowid FROM books_fts WHERE books_fts MATCH ? LIMIT 5001",
                    (phrase,),
                )
            except database.DatabaseError as exc:
                raise ServiceError("Unable to load books.") from exc
            # For <=5000 matches sort alphabetically in SQL; for massive sets
            # cap first to stay under 10ms on 1M-row libraries.
            sort_in_python = len(probe) > 5000
    elif term:
        like = utils.like_pattern(term)
        clauses.insert(
            0,
            "(b.title LIKE ? ESCAPE '\\' OR b.author LIKE ? ESCAPE '\\' "
            "OR b.category LIKE ? ESCAPE '\\' OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [like, like, like, like]
        from_sql = "FROM books b"
        sort_in_python = False
    else:
        from_sql = "FROM books b"

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    order_sql = "" if sort_in_python else " ORDER BY b.title ASC"
    limit_sql = ""
    if limit is not None:
        limit_sql = " LIMIT ?"
        params.append(int(limit))

    query = f"SELECT b.* {from_sql} {where}{order_sql}{limit_sql}"
    try:
        rows = database.fetch_all(query, tuple(params))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load books.") from exc

    result = [dict(r) for r in rows]
    if sort_in_python:
        result.sort(key=lambda r: (r.get("title") or ""))
    return result


def count_books(search: str = "", status: str = None, availability: str = None) -> int:
    """Return exact count of books matching the given filters."""
    term = (search or "").strip()
    clauses = []
    params = []
    if status in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
        clauses.append("b.status = ?")
        params.append(status)
    if availability == "available":
        clauses.append("b.available_quantity > 0")
    elif availability == "issued":
        clauses.append("b.available_quantity < b.total_quantity")
    if len(term) >= 3:
        clauses.insert(
            0,
            "(b.id IN (SELECT rowid FROM books_fts WHERE books_fts MATCH ?) "
            "OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [utils.fts_phrase(term), utils.like_pattern(term)]
    elif term:
        like = utils.like_pattern(term)
        clauses.insert(
            0,
            "(b.title LIKE ? ESCAPE '\\' OR b.author LIKE ? ESCAPE '\\' "
            "OR b.category LIKE ? ESCAPE '\\' OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [like, like, like, like]
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    try:
        return int(database.fetch_value(f"SELECT COUNT(*) FROM books b {where}", tuple(params), default=0))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to count books.") from exc


def iter_books(search: str = "", status: str = None, availability: str = None,
               batch_size: int = 5000):
    """Stream books matching the given filters in bounded-memory chunks."""
    term = (search or "").strip()
    clauses = []
    params = []
    if status in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
        clauses.append("b.status = ?")
        params.append(status)
    if availability == "available":
        clauses.append("b.available_quantity > 0")
    elif availability == "issued":
        clauses.append("b.available_quantity < b.total_quantity")
    if len(term) >= 3:
        clauses.insert(
            0,
            "(b.id IN (SELECT rowid FROM books_fts WHERE books_fts MATCH ?) "
            "OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [utils.fts_phrase(term), utils.like_pattern(term)]
    elif term:
        like = utils.like_pattern(term)
        clauses.insert(
            0,
            "(b.title LIKE ? ESCAPE '\\' OR b.author LIKE ? ESCAPE '\\' "
            "OR b.category LIKE ? ESCAPE '\\' OR b.stock_no LIKE ? ESCAPE '\\')",
        )
        params[0:0] = [like, like, like, like]
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    query = f"SELECT b.* FROM books b {where} ORDER BY b.title ASC"
    conn = database.get_connection()
    try:
        cursor = conn.execute(query, tuple(params))
        while True:
            chunk = cursor.fetchmany(batch_size)
            if not chunk:
                break
            for row in chunk:
                yield dict(row)
    except database.DatabaseError as exc:
        raise ServiceError("Unable to stream books.") from exc
    finally:
        conn.close()


def get_book(book_id: int):
    """Return a single book as a dict, or None."""
    try:
        row = database.fetch_one("SELECT * FROM books WHERE id = ?", (book_id,))
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load book.") from exc
    return utils.row_to_dict(row)


def get_active_available_books(search: str = "", limit: int = None):
    """Active books that currently have at least one available copy."""
    return get_books(
        search=search,
        status=config.STATUS_ACTIVE,
        availability="available",
        limit=limit,
    )


def add_book(data: dict) -> int:
    """Validate and insert a new book. Returns the new book id.

    ``available_quantity`` defaults to ``total_quantity`` when not supplied.
    Duplicate detection uses the normalized composite key.
    """
    title = (data.get("title") or "").strip()
    total_raw = data.get("total_quantity")
    available_raw = data.get("available_quantity")
    price_raw = data.get("price")

    result = validators.validate_book_form(title, total_raw, available_raw, price_raw)
    if not result:
        raise ServiceError(result.message)

    total = int(str(total_raw).strip())
    if available_raw is None or str(available_raw).strip() == "":
        available = total
    else:
        available = int(str(available_raw).strip())

    price = _parse_price(price_raw)

    book_key = utils.compute_book_key(title, data.get("author"), data.get("category"))
    status = data.get("status")
    if status not in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
        status = config.STATUS_ACTIVE
    now = utils.now_timestamp()
    try:
        book_id = database.execute(
            "INSERT INTO books (title, author, category, book_key, "
            "total_quantity, available_quantity, price, stock_no, status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                (data.get("author") or "").strip() or None,
                (data.get("category") or "").strip() or None,
                book_key,
                total,
                available,
                price,
                (data.get("stock_no") or "").strip() or None,
                status,
                now,
                now,
            ),
        )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity("BOOK_ADDED", f"Book added: {title}")
    return book_id


def update_book(book_id: int, data: dict) -> None:
    """Validate and update an existing book.

    Total quantity cannot drop below the number of copies currently issued.
    Available quantity is adjusted so ``total - available == issued`` stays true.
    """
    title = (data.get("title") or "").strip()
    total_raw = data.get("total_quantity")
    price_raw = data.get("price")
    result = validators.validate_book_form(title, total_raw, price=price_raw)
    if not result:
        raise ServiceError(result.message)
    new_total = int(str(total_raw).strip())

    author = (data.get("author") or "").strip() or None
    category = (data.get("category") or "").strip() or None
    book_key = utils.compute_book_key(title, author, category)

    try:
        with database.transaction() as conn:
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            if row is None:
                raise ServiceError("Book not found.")
            book = dict(row)

            price = _parse_price(price_raw) if price_raw is not None else book.get("price", 0.0)
            issued = int(conn.execute(
                "SELECT COUNT(*) FROM book_issues WHERE book_id = ? AND status = 'ISSUED'",
                (book_id,),
            ).fetchone()[0])
            if new_total < issued:
                raise ServiceError(
                    f"Total quantity cannot be less than currently issued copies ({issued})."
                )

            # Keep issued and damaged copies unavailable.
            unavailable = int(conn.execute(
                "SELECT COUNT(*) FROM book_issues "
                "WHERE book_id = ? AND status IN ('ISSUED', 'DAMAGED')",
                (book_id,),
            ).fetchone()[0])
            new_available = max(0, new_total - unavailable)

            # Absent key = keep current value; present (possibly empty) = set/clear it.
            if "stock_no" in data:
                stock_no = (data.get("stock_no") or "").strip() or None
            else:
                stock_no = book.get("stock_no")

            status = data.get("status")
            if status not in (config.STATUS_ACTIVE, config.STATUS_INACTIVE):
                status = book["status"]

            conn.execute(
                "UPDATE books SET title = ?, author = ?, category = ?, "
                "book_key = ?, total_quantity = ?, "
                "available_quantity = ?, price = ?, stock_no = ?, status = ?, updated_at = ? WHERE id = ?",
                (
                    title,
                    author,
                    category,
                    book_key,
                    new_total,
                    new_available,
                    price,
                    stock_no,
                    status,
                    utils.now_timestamp(),
                    book_id,
                ),
            )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity("BOOK_UPDATED", f"Book updated: {title}")


def delete_book(book_id: int) -> None:
    """Permanently delete a book and all its issue/return history.

    Refused if any copies of the book are currently issued.
    All operations run inside a single transaction.
    """
    try:
        with database.transaction() as conn:
            book = conn.execute("SELECT id, title FROM books WHERE id = ?", (book_id,)).fetchone()
            if book is None:
                raise ServiceError("Book not found.")
            issued = int(conn.execute(
                "SELECT COUNT(*) FROM book_issues WHERE book_id = ? AND status = 'ISSUED'",
                (book_id,),
            ).fetchone()[0])
            if issued > 0:
                raise ServiceError(
                    "This book cannot be deleted because one or more copies are "
                    "currently issued. Return all copies before deleting the book."
                )
            title = book["title"]
            conn.execute(
                "DELETE FROM book_issues WHERE book_id = ?", (book_id,)
            )
            conn.execute(
                "DELETE FROM books WHERE id = ?", (book_id,)
            )
    except database.DatabaseError as exc:
        raise ServiceError(_friendly_db_error(exc)) from exc

    utils.log_activity(
        "BOOK_DELETED",
        f"Book deleted: {title} (id={book_id})",
    )


def get_issued_count(book_id: int) -> int:
    """How many copies of this book are currently issued out."""
    try:
        val = database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE book_id = ? AND status = 'ISSUED'",
            (book_id,),
            default=0,
        )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load issued count.") from exc
    return int(val)


def get_unavailable_count(book_id: int) -> int:
    """How many copies of this book are unavailable (ISSUED or DAMAGED)."""
    try:
        val = database.fetch_value(
            "SELECT COUNT(*) FROM book_issues "
            "WHERE book_id = ? AND status IN ('ISSUED', 'DAMAGED')",
            (book_id,),
            default=0,
        )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load unavailable count.") from exc
    return int(val)


# ---------------------------------------------------------------------------
# Duplicate-aware import (used by Excel import)
# ---------------------------------------------------------------------------


def import_books_batch(books: list[dict]) -> dict:
    """Import many books in a single transaction.

    Each dict needs ``title`` and ``total_quantity``; ``author``/``category``
    are optional and ``row`` is only used for result messages. Returns counts
    plus ``results`` as ``(row, kind, reason)`` tuples where kind is one of
    ``imported``, ``updated``, ``skipped`` or ``error``.
    """
    imported = updated = skipped = errors = 0
    results = []

    existing = {}
    candidate_keys = list({
        utils.compute_book_key(
            (d.get("title") or "").strip(),
            (d.get("author") or "").strip() or None,
            (d.get("category") or "").strip() or None,
        )
        for d in books
        if (d.get("title") or "").strip()
    })
    issued_counts = {}
    unavailable_counts = {}

    now = utils.now_timestamp()
    try:
        with database.transaction() as conn:
            for i in range(0, len(candidate_keys), 500):
                chunk = candidate_keys[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                for r in conn.execute(
                    f"SELECT * FROM books WHERE book_key IN ({placeholders})",
                    tuple(chunk),
                ).fetchall():
                    if r["book_key"]:
                        existing[r["book_key"]] = dict(r)
            existing_ids = [b["id"] for b in existing.values()]
            for i in range(0, len(existing_ids), 500):
                chunk = existing_ids[i:i + 500]
                placeholders = ",".join("?" * len(chunk))
                for r in conn.execute(
                    f"SELECT book_id, "
                    f"SUM(CASE WHEN status = 'ISSUED' THEN 1 ELSE 0 END), "
                    f"COUNT(*) "
                    f"FROM book_issues "
                    f"WHERE status IN ('ISSUED', 'DAMAGED') AND book_id IN ({placeholders}) "
                    f"GROUP BY book_id",
                    tuple(chunk),
                ).fetchall():
                    issued_counts[r[0]] = int(r[1] or 0)
                    unavailable_counts[r[0]] = int(r[2] or 0)

            for data in books:
                row_number = data.get("row")
                title = (data.get("title") or "").strip()
                if not title:
                    skipped += 1
                    results.append((row_number, "skipped", "Missing book title."))
                    continue
                author = (data.get("author") or "").strip() or None
                category = (data.get("category") or "").strip() or None
                key = utils.compute_book_key(title, author, category)
                existing_book = existing.get(key)
                has_quantity = bool(data.get("has_quantity", True))
                try:
                    total = int(str(data.get("total_quantity")).strip())
                except (ValueError, TypeError):
                    if existing_book and not has_quantity:
                        total = existing_book["total_quantity"]
                    else:
                        errors += 1
                        results.append((row_number, "error",
                                        "Total quantity is not a valid number."))
                        continue
                if total < 0:
                    errors += 1
                    results.append((row_number, "error",
                                    "Total quantity cannot be negative."))
                    continue
                if total > validators.MAX_QUANTITY:
                    errors += 1
                    results.append((row_number, "error",
                                    "Total quantity is too large."))
                    continue
                if existing_book and not has_quantity:
                    total = existing_book["total_quantity"]

                has_price = bool(data.get("has_price"))
                price_raw = data.get("price")
                has_price_value = (
                    has_price
                    and price_raw is not None
                    and str(price_raw).strip() != ""
                )
                price = 0.0
                if has_price_value:
                    price_check = validators.validate_price(price_raw)
                    if not price_check:
                        errors += 1
                        results.append((row_number, "error", price_check.message))
                        continue
                    price = _parse_price(price_raw)

                has_stock = bool(data.get("has_stock"))
                stock_raw = data.get("stock_no")
                stock_no = ("" if stock_raw is None else str(stock_raw)).strip() or None

                if existing_book:
                    if not has_price_value:
                        price = existing_book.get("price", 0.0)
                    if not has_stock:
                        stock_no = existing_book.get("stock_no")

                    issued = issued_counts.get(existing_book["id"], 0)
                    if total < issued:
                        errors += 1
                        results.append((row_number, "error",
                                        f"Total quantity cannot be reduced below "
                                        f"the {issued} currently issued copies."))
                        continue
                    if (existing_book["total_quantity"] == total
                            and float(existing_book.get("price", 0.0)) == price
                            and (existing_book.get("stock_no") or None) == stock_no):
                        skipped += 1
                        results.append((row_number, "skipped",
                                        "Book already exists and no values changed."))
                        continue
                    unavailable = unavailable_counts.get(existing_book["id"], issued)
                    conn.execute(
                        "UPDATE books SET title = ?, author = ?, category = ?, "
                        "total_quantity = ?, available_quantity = ?, book_key = ?, "
                        "price = ?, stock_no = ?, updated_at = ? WHERE id = ?",
                        (title, author, category, total, max(0, total - unavailable),
                         key, price, stock_no, now, existing_book["id"]),
                    )
                    existing_book["total_quantity"] = total
                    existing_book["price"] = price
                    existing_book["stock_no"] = stock_no
                    updated += 1
                    results.append((row_number, "updated",
                                    "Existing book quantity/content changed."))
                else:
                    cursor = conn.execute(
                        "INSERT INTO books (title, author, category, book_key, "
                        "total_quantity, available_quantity, price, stock_no, "
                        "status, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (title, author, category, key, total, total,
                         price, stock_no, config.STATUS_ACTIVE, now, now),
                    )
                    existing[key] = {
                        "id": cursor.lastrowid,
                        "total_quantity": total,
                        "price": price,
                        "stock_no": stock_no,
                    }
                    imported += 1
                    results.append((row_number, "imported", ""))
    except database.DatabaseError as exc:
        raise ServiceError("Error during batch book import.") from exc

    return {
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "results": results,
    }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_price(value) -> float:
    if value is None or str(value).strip() == "":
        return 0.0
    try:
        return round(float(str(value).strip()), 2)
    except (ValueError, TypeError):
        return 0.0


def _friendly_db_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "unique" in text:
        return "A book with this title, author, and category already exists."
    if "check" in text:
        return "Invalid quantity values. Please check the numbers entered."
    return "Unable to save the book. Please try again."
