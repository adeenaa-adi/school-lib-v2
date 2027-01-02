"""SQLite database access layer.

This module owns everything about the raw database: creating required
folders, initializing the schema on first run, handing out connections with
foreign keys enabled, and providing small query helpers plus a transaction
context manager. Services build on top of this; UI never touches it directly.
"""

import logging
import os
import sqlite3
import threading
import weakref
from contextlib import contextmanager

from app import config, utils

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 8


class _ConnHolder:
    """Weak-referencable wrapper that closes its SQLite connection when garbage-collected."""

    __slots__ = ("conn", "__weakref__")

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def close(self) -> None:
        conn = self.conn
        if conn is None:
            return
        self.conn = None
        try:
            conn.close()
        except sqlite3.Error:
            pass

    def __del__(self):
        self.close()


_local = threading.local()
_conn_lock = threading.Lock()
_all_conns: weakref.WeakSet = weakref.WeakSet()
_conn_generation: int = 0


class DatabaseError(Exception):
    """Raised for database problems that services can surface to the UI."""


def ensure_directories() -> None:
    """Create all required application folders if they are missing."""
    for path in config.REQUIRED_DIRS:
        os.makedirs(path, exist_ok=True)


def _configure_connection(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA cache_size = -65536;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA mmap_size = 268435456;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _thread_conn() -> sqlite3.Connection:
    """Return a persistent SQLite connection for the current thread."""
    holder = getattr(_local, "holder", None)
    db_path = getattr(_local, "db_path", None)
    gen = getattr(_local, "gen", -1)
    with _conn_lock:
        current_gen = _conn_generation
        target_path = config.DATABASE_PATH
    if (
        holder is not None
        and holder.conn is not None
        and db_path == target_path
        and gen == current_gen
    ):
        return holder.conn
    if holder is not None:
        with _conn_lock:
            _all_conns.discard(holder)
        holder.close()
        _local.holder = None

    for _attempt in range(3):
        with _conn_lock:
            open_gen = _conn_generation
            target_path = config.DATABASE_PATH
        conn = None
        try:
            # check_same_thread=False allows close_connections() from another
            # thread (e.g. restore running on a worker thread on Windows).
            conn = sqlite3.connect(
                target_path, timeout=10, check_same_thread=False
            )
            _configure_connection(conn)
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            raise DatabaseError(f"Could not open database: {exc}") from exc

        holder = _ConnHolder(conn)
        with _conn_lock:
            if _conn_generation != open_gen or config.DATABASE_PATH != target_path:
                # A restore/close raced with connect(); discard and retry.
                stale = True
            else:
                _all_conns.add(holder)
                stale = False
        if stale:
            holder.close()
            continue
        _local.holder = holder
        _local.db_path = target_path
        _local.gen = open_gen
        return conn

    raise DatabaseError("Could not open database due to concurrent close/restore.")


def close_connections() -> None:
    """Close all cached thread-local connections (e.g. before restore/delete)."""
    global _conn_generation
    with _conn_lock:
        _conn_generation += 1
        holders = list(_all_conns)
        _all_conns.clear()
    local_holder = getattr(_local, "holder", None)
    if local_holder is not None:
        holders.append(local_holder)
    for holder in holders:
        holder.close()
    _local.holder = None
    _local.db_path = None
    _local.gen = -1


def check_integrity() -> None:
    """Run full PRAGMA integrity_check. Raises DatabaseError on failure."""
    if not os.path.exists(config.DATABASE_PATH):
        return
    conn = get_connection()
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        if not row or row[0] != "ok":
            raise DatabaseError("Database integrity check failed. The database may be corrupted.")
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not verify database integrity: {exc}") from exc
    finally:
        conn.close()


def quick_check() -> None:
    """Run fast PRAGMA quick_check(1) for background startup verification."""
    if not os.path.exists(config.DATABASE_PATH):
        return
    conn = get_connection()
    try:
        row = conn.execute("PRAGMA quick_check(1)").fetchone()
        if not row or row[0] != "ok":
            raise DatabaseError("Database integrity check failed. The database may be corrupted.")
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not verify database integrity: {exc}") from exc
    finally:
        conn.close()


def get_connection() -> sqlite3.Connection:
    """Open a new SQLite connection with sensible defaults.

    - ``row_factory`` returns dict-like rows (access columns by name).
    - Foreign keys are enforced (must be enabled per-connection in SQLite).
    """
    conn = None
    try:
        conn = sqlite3.connect(config.DATABASE_PATH, timeout=10)
        return _configure_connection(conn)
    except sqlite3.Error as exc:  # pragma: no cover - defensive
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        raise DatabaseError(f"Could not open database: {exc}") from exc


def initialize_database() -> None:
    """Create folders and run the schema so the app is ready to use.

    Safe to call on every startup: the schema uses ``CREATE TABLE IF NOT
    EXISTS`` and ``INSERT OR IGNORE`` so existing data is never overwritten.
    Also records/checks a schema version via PRAGMA user_version, and runs
    any pending schema migrations.
    """
    close_connections()
    ensure_directories()
    schema_sql = _load_schema_sql()
    conn = get_connection()
    try:
        books_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='books'"
        ).fetchone() is not None
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if books_exists and version > SCHEMA_VERSION:
            raise DatabaseError(
                f"Database version ({version}) is newer than this application supports "
                f"({SCHEMA_VERSION}). Please update the application."
            )
        conn.executescript(schema_sql)
        conn.execute("PRAGMA journal_mode = WAL;")
        if not books_exists:
            # Fresh database: the schema is already current.
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_books_book_key "
                "ON books(book_key) WHERE book_key IS NOT NULL"
            )
            _setup_books_fts(conn, rebuild=False)
            _setup_v7_perf(conn, rebuild=False)
            _setup_v8_promotion(conn)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
        else:
            if version == 0:
                # Pre-versioning database: it is the v1 schema.
                conn.execute("PRAGMA user_version = 1")
            conn.commit()
            _run_migrations(conn)
        try:
            conn.execute("PRAGMA optimize(0x10002);")
        except sqlite3.Error:
            try:
                conn.execute("PRAGMA optimize;")
            except sqlite3.Error:
                pass
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Could not initialize database: {exc}") from exc
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Schema migrations
# ---------------------------------------------------------------------------


def _ensure_migration_audit(conn):
    """Create migration_audit if missing, adding status column for existing."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS migration_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            migration_from INTEGER NOT NULL,
            migration_to INTEGER NOT NULL,
            table_name TEXT NOT NULL,
            row_id INTEGER,
            column_name TEXT NOT NULL DEFAULT '',
            old_value TEXT,
            new_value TEXT,
            status TEXT NOT NULL DEFAULT 'corrected'
                CHECK (status IN ('corrected', 'manual_review_required')),
            reason TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        )
    """)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_audit)").fetchall()}
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE migration_audit ADD COLUMN "
            "status TEXT NOT NULL DEFAULT 'corrected'"
        )


def _migrate_v1_to_v2(conn):
    """Add book_key column and unique partial index for duplicate detection.

    Handles existing duplicate books by merging issue records into a canonical
    book and deleting the duplicate rows. Duplicate detection is based on
    normalized title|author|category only — the schema has no ISBN, accession,
    publisher, edition, or publication-year columns, so those cannot be checked.
    Future schema versions should add those columns and update this logic.
    """
    columns = {r[1] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "book_key" not in columns:
        conn.execute("ALTER TABLE books ADD COLUMN book_key TEXT")

    _ensure_migration_audit(conn)

    rows = conn.execute(
        "SELECT id, title, author, category, status FROM books WHERE book_key IS NULL"
    ).fetchall()
    groups = {}
    for row in rows:
        key = utils.compute_book_key(row["title"], row["author"], row["category"])
        groups.setdefault(key, []).append(dict(row))

    merged_ok = 0
    merged_review = 0

    for key, group in groups.items():
        if len(group) == 1:
            conn.execute("UPDATE books SET book_key = ? WHERE id = ?",
                         (key, group[0]["id"]))
        else:
            # Prefer an ACTIVE book over an INACTIVE one when picking canonical.
            canonical = min(
                group,
                key=lambda r: (0 if r.get("status") == "ACTIVE" else 1, r["id"]),
            )
            conn.execute("UPDATE books SET book_key = ? WHERE id = ?",
                         (key, canonical["id"]))
            duplicates = [r for r in group if r["id"] != canonical["id"]]
            dup_ids = tuple(r["id"] for r in duplicates)
            all_ids = tuple(r["id"] for r in group)

            # Reassigning issues to one book can break the unique active-issue
            # rule if a student held two duplicate copies. Flag instead of abort.
            all_placeholders = ",".join("?" * len(all_ids))
            conflict_count = conn.execute(
                "SELECT COUNT(*) FROM ("
                "SELECT student_id FROM book_issues "
                f"WHERE status = 'ISSUED' AND book_id IN ({all_placeholders}) "
                "GROUP BY student_id HAVING COUNT(DISTINCT book_id) > 1"
                ")",
                all_ids,
            ).fetchone()[0]
            if conflict_count:
                conn.execute(
                    "INSERT INTO migration_audit "
                    "(migration_from, migration_to, table_name, row_id, "
                    "column_name, old_value, new_value, status, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (1, 2, "books", canonical["id"], "book_id",
                     str(all_ids), str(canonical["id"]),
                     "manual_review_required",
                     f"{conflict_count} student(s) hold active issues on "
                     "duplicate copies; merge skipped. Review these books "
                     "manually."),
                )
                logger.warning(
                    "v1→v2: skipped merging book group %s — %d student(s) "
                    "hold active issues on duplicate copies",
                    all_ids, conflict_count,
                )
                merged_review += 1
                continue

            conn.execute(
                "UPDATE book_issues SET book_id = ? WHERE book_id IN ({})".format(
                    ",".join("?" * len(dup_ids))
                ),
                (canonical["id"], *dup_ids),
            )

            total = conn.execute(
                "SELECT COALESCE(MAX(total_quantity), 0) FROM books "
                "WHERE id IN ({})".format(",".join("?" * len(all_ids))),
                all_ids,
            ).fetchone()[0]
            active = conn.execute(
                "SELECT COUNT(*) FROM book_issues "
                "WHERE book_id = ? AND status = 'ISSUED'",
                (canonical["id"],),
            ).fetchone()[0]
            avail = total - active
            if avail < 0:
                avail = 0

            conn.execute(
                "UPDATE books SET total_quantity = ?, available_quantity = ? "
                "WHERE id = ?",
                (total, avail, canonical["id"]),
            )
            conn.execute(
                "DELETE FROM books WHERE id IN ({})".format(
                    ",".join("?" * len(dup_ids))
                ),
                dup_ids,
            )

            if active > total:
                conn.execute(
                    "INSERT INTO migration_audit "
                    "(migration_from, migration_to, table_name, row_id, "
                    "column_name, old_value, new_value, status, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (1, 2, "books", canonical["id"],
                     "total_quantity", str(total), str(avail),
                     "manual_review_required",
                     f"Active issues ({active}) exceed max quantity ({total}) "
                     f"after merging {len(dup_ids)} duplicate(s). "
                     "Manual inventory review required."),
                )
                logger.warning(
                    "v1→v2: merged %d duplicate(s) into book %s "
                    "(active=%d, total=%d) — requires manual review",
                    len(dup_ids), canonical["id"], active, total,
                )
                merged_review += 1
            else:
                merged_ok += 1
                logger.warning(
                    "Merged %d duplicate book(s) into canonical id=%s (key=%s)",
                    len(dup_ids), canonical["id"], key,
                )

    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_books_book_key "
        "ON books(book_key) WHERE book_key IS NOT NULL"
    )

    parts = []
    if merged_ok:
        parts.append(f"{merged_ok} group(s) merged")
    if merged_review:
        parts.append(f"{merged_review} group(s) flagged for manual review")
    if not merged_ok and not merged_review:
        parts.append("no duplicates found")
    logger.info("Migration v1→v2 complete (%s)", ", ".join(parts))


def _migrate_v2_to_v3(conn):
    """Correct available_quantity for books affected by the v1→v2 sum bug.

    v1→v2 originally used SUM(total_quantity) when merging duplicates, inflating
    quantities. This migration recalculates available_quantity = total - active
    issues for every book and logs corrections in a migration_audit table.

    Books where active_issues > total_quantity are flagged for manual review
    (available set to 0 defensively). No quantities are automatically inflated.
    """
    _ensure_migration_audit(conn)

    rows = conn.execute("""
        SELECT b.id, b.title, b.total_quantity, b.available_quantity,
               COALESCE((SELECT COUNT(*) FROM book_issues bi
                WHERE bi.book_id = b.id AND bi.status = 'ISSUED'), 0) AS active_issues
        FROM books b
    """).fetchall()

    corrections = 0
    reviews = 0
    for row in rows:
        row_id = row["id"]
        total_qty = row["total_quantity"]
        avail_qty = row["available_quantity"]
        active = row["active_issues"]
        correct = total_qty - active
        if correct < 0:
            correct = 0
        needs_review = active > total_qty
        eq_needs_update = avail_qty != correct

        if eq_needs_update or needs_review:
            if eq_needs_update:
                conn.execute(
                    "UPDATE books SET available_quantity = ? WHERE id = ?",
                    (correct, row_id),
                )

            if needs_review:
                status = "manual_review_required"
                reason = (
                    f"Active issue count ({active}) exceeds total quantity "
                    f"({total_qty}). Manual inventory review is required."
                )
                reviews += 1
            else:
                status = "corrected"
                reason = (
                    f"Corrected available_quantity from {avail_qty} to {correct} "
                    f"(total={total_qty}, active_issues={active})"
                )
                corrections += 1

            conn.execute(
                "INSERT INTO migration_audit "
                "(migration_from, migration_to, table_name, row_id, "
                "column_name, old_value, new_value, status, reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (2, 3, "books", row_id,
                 "available_quantity", str(avail_qty), str(correct),
                 status, reason),
            )

    parts = []
    if corrections:
        parts.append(f"{corrections} corrected")
    if reviews:
        parts.append(f"{reviews} flagged for manual review")
    if not corrections and not reviews:
        parts.append("no changes needed")

    if corrections or reviews:
        logger.warning(
            "v2→v3: %s", ", ".join(parts),
        )
    logger.info("Migration v2→v3 complete (%s)", ", ".join(parts))


def _migrate_v3_to_v4(conn):
    """Add the price column to existing books tables when missing."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "price" in columns:
        logger.info("Migration v3→v4: price column already exists")
        return
    conn.execute("ALTER TABLE books ADD COLUMN price REAL NOT NULL DEFAULT 0.0")
    logger.info("Migration v3→v4: added price column to books")


def _migrate_v4_to_v5(conn):
    """Add the stock_no column to existing books tables when missing."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(books)").fetchall()}
    if "stock_no" in columns:
        logger.info("Migration v4→v5: stock_no column already exists")
        return
    conn.execute("ALTER TABLE books ADD COLUMN stock_no TEXT")
    logger.info("Migration v4→v5: added stock_no column to books")


def _setup_books_fts(conn, rebuild: bool = False) -> None:
    """Create the FTS5 trigram index and sync triggers for books."""
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS books_fts USING fts5("
        "title, author, category, content='books', content_rowid='id', "
        "tokenize='trigram')"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_ai AFTER INSERT ON books BEGIN "
        "INSERT INTO books_fts(rowid, title, author, category) "
        "VALUES (new.id, new.title, new.author, new.category); END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_ad AFTER DELETE ON books BEGIN "
        "INSERT INTO books_fts(books_fts, rowid, title, author, category) "
        "VALUES ('delete', old.id, old.title, old.author, old.category); END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_au "
        "AFTER UPDATE OF title, author, category ON books BEGIN "
        "INSERT INTO books_fts(books_fts, rowid, title, author, category) "
        "VALUES ('delete', old.id, old.title, old.author, old.category); "
        "INSERT INTO books_fts(rowid, title, author, category) "
        "VALUES (new.id, new.title, new.author, new.category); END"
    )
    if rebuild:
        conn.execute("INSERT INTO books_fts(books_fts) VALUES('rebuild')")


def _migrate_v5_to_v6(conn):
    """Create and populate the FTS5 trigram search index for books."""
    _setup_books_fts(conn, rebuild=True)
    logger.info("Migration v5→v6: created and populated books_fts index")


def _setup_v7_perf(conn, rebuild: bool = False) -> None:
    """Create library_stats triggers, partial/composite indexes, and students_fts."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS library_stats ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "total_books INTEGER NOT NULL DEFAULT 0, "
        "available_books INTEGER NOT NULL DEFAULT 0, "
        "total_students INTEGER NOT NULL DEFAULT 0, "
        "issued_books INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO library_stats "
        "(id, total_books, available_books, total_students, issued_books) "
        "VALUES (1, 0, 0, 0, 0)"
    )

    # books -> library_stats
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_stats_ai AFTER INSERT ON books "
        "WHEN new.status = 'ACTIVE' BEGIN "
        "UPDATE library_stats SET "
        "total_books = total_books + new.total_quantity, "
        "available_books = available_books + new.available_quantity "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_stats_ad AFTER DELETE ON books "
        "WHEN old.status = 'ACTIVE' BEGIN "
        "UPDATE library_stats SET "
        "total_books = total_books - old.total_quantity, "
        "available_books = available_books - old.available_quantity "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS books_stats_au "
        "AFTER UPDATE OF status, total_quantity, available_quantity ON books BEGIN "
        "UPDATE library_stats SET "
        "total_books = total_books "
        "- (CASE WHEN old.status = 'ACTIVE' THEN old.total_quantity ELSE 0 END) "
        "+ (CASE WHEN new.status = 'ACTIVE' THEN new.total_quantity ELSE 0 END), "
        "available_books = available_books "
        "- (CASE WHEN old.status = 'ACTIVE' THEN old.available_quantity ELSE 0 END) "
        "+ (CASE WHEN new.status = 'ACTIVE' THEN new.available_quantity ELSE 0 END) "
        "WHERE id = 1; END"
    )

    # students -> library_stats
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_stats_ai AFTER INSERT ON students "
        "WHEN new.status = 'ACTIVE' BEGIN "
        "UPDATE library_stats SET total_students = total_students + 1 "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_stats_ad AFTER DELETE ON students "
        "WHEN old.status = 'ACTIVE' BEGIN "
        "UPDATE library_stats SET total_students = total_students - 1 "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_stats_au "
        "AFTER UPDATE OF status ON students BEGIN "
        "UPDATE library_stats SET total_students = total_students "
        "- (CASE WHEN old.status = 'ACTIVE' THEN 1 ELSE 0 END) "
        "+ (CASE WHEN new.status = 'ACTIVE' THEN 1 ELSE 0 END) "
        "WHERE id = 1; END"
    )

    # book_issues -> library_stats
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS issues_stats_ai AFTER INSERT ON book_issues "
        "WHEN new.status = 'ISSUED' BEGIN "
        "UPDATE library_stats SET issued_books = issued_books + 1 "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS issues_stats_ad AFTER DELETE ON book_issues "
        "WHEN old.status = 'ISSUED' BEGIN "
        "UPDATE library_stats SET issued_books = issued_books - 1 "
        "WHERE id = 1; END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS issues_stats_au "
        "AFTER UPDATE OF status ON book_issues BEGIN "
        "UPDATE library_stats SET issued_books = issued_books "
        "- (CASE WHEN old.status = 'ISSUED' THEN 1 ELSE 0 END) "
        "+ (CASE WHEN new.status = 'ISSUED' THEN 1 ELSE 0 END) "
        "WHERE id = 1; END"
    )

    # Partial and composite indexes for overdue and recent returns
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_active_due "
        "ON book_issues(due_date) WHERE status = 'ISSUED' AND due_date IS NOT NULL"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_status_return "
        "ON book_issues(status, return_date DESC, id DESC)"
    )

    # students_fts trigram index + triggers
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS students_fts USING fts5("
        "student_code, name, class_name, division, "
        "content='students', content_rowid='id', tokenize='trigram')"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_ai AFTER INSERT ON students BEGIN "
        "INSERT INTO students_fts(rowid, student_code, name, class_name, division) "
        "VALUES (new.id, new.student_code, new.name, new.class_name, new.division); END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_ad AFTER DELETE ON students BEGIN "
        "INSERT INTO students_fts(students_fts, rowid, student_code, name, class_name, division) "
        "VALUES ('delete', old.id, old.student_code, old.name, old.class_name, old.division); END"
    )
    conn.execute(
        "CREATE TRIGGER IF NOT EXISTS students_au "
        "AFTER UPDATE OF student_code, name, class_name, division ON students BEGIN "
        "INSERT INTO students_fts(students_fts, rowid, student_code, name, class_name, division) "
        "VALUES ('delete', old.id, old.student_code, old.name, old.class_name, old.division); "
        "INSERT INTO students_fts(rowid, student_code, name, class_name, division) "
        "VALUES (new.id, new.student_code, new.name, new.class_name, new.division); END"
    )

    if rebuild:
        conn.execute(
            "UPDATE library_stats SET "
            "total_books = (SELECT COALESCE(SUM(total_quantity), 0) FROM books WHERE status = 'ACTIVE'), "
            "available_books = (SELECT COALESCE(SUM(available_quantity), 0) FROM books WHERE status = 'ACTIVE'), "
            "total_students = (SELECT COUNT(*) FROM students WHERE status = 'ACTIVE'), "
            "issued_books = (SELECT COUNT(*) FROM book_issues WHERE status = 'ISSUED') "
            "WHERE id = 1"
        )
        conn.execute("INSERT INTO students_fts(students_fts) VALUES('rebuild')")


def _migrate_v6_to_v7(conn):
    """Add library_stats summary triggers, issue indexes, and students_fts."""
    _setup_v7_perf(conn, rebuild=True)
    logger.info("Migration v6→v7: added library_stats, issue indexes, and students_fts")


def _setup_v8_promotion(conn) -> None:
    """Create promotion audit tables, book_issues.class_at_issue, and default academic_year."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(book_issues)").fetchall()}
    if "class_at_issue" not in cols:
        conn.execute("ALTER TABLE book_issues ADD COLUMN class_at_issue TEXT")

    conn.execute(
        "CREATE TABLE IF NOT EXISTS promotion_runs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "academic_year_from TEXT, "
        "academic_year_to TEXT, "
        "created_at TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'APPLIED' CHECK (status IN ('APPLIED', 'UNDONE')), "
        "undone_at TEXT, "
        "summary TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS promotion_changes ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "run_id INTEGER NOT NULL, "
        "student_id INTEGER, "
        "student_code TEXT NOT NULL, "
        "student_name TEXT NOT NULL, "
        "old_class TEXT, "
        "old_division TEXT, "
        "old_status TEXT NOT NULL, "
        "new_class TEXT, "
        "new_division TEXT, "
        "new_status TEXT NOT NULL, "
        "FOREIGN KEY (run_id) REFERENCES promotion_runs(id) ON DELETE CASCADE, "
        "FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE SET NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_promotion_changes_run_id "
        "ON promotion_changes(run_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_promotion_changes_student_id "
        "ON promotion_changes(student_id)"
    )
    conn.execute(
        "INSERT OR IGNORE INTO settings (setting_key, setting_value) VALUES (?, ?)",
        ("academic_year", utils.default_academic_year()),
    )


def _migrate_v7_to_v8(conn):
    """Add promotion log tables, book_issues.class_at_issue, and academic_year setting."""
    _setup_v8_promotion(conn)
    logger.info("Migration v7→v8: added promotion_runs, promotion_changes, class_at_issue, academic_year")


_MIGRATIONS: dict = {
    2: _migrate_v1_to_v2,
    3: _migrate_v2_to_v3,
    4: _migrate_v3_to_v4,
    5: _migrate_v4_to_v5,
    6: _migrate_v5_to_v6,
    7: _migrate_v6_to_v7,
    8: _migrate_v7_to_v8,
}


def _run_migrations(conn):
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    orig_iso = conn.isolation_level
    conn.isolation_level = None
    try:
        while current < SCHEMA_VERSION:
            next_ver = current + 1
            migrator = _MIGRATIONS.get(next_ver)
            if migrator is None:
                break
            logger.info("Schema migration v%s → v%s", current, next_ver)
            conn.execute("BEGIN")
            try:
                migrator(conn)
                conn.execute(f"PRAGMA user_version = {next_ver}")
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            current = next_ver
    finally:
        conn.isolation_level = orig_iso


def _load_schema_sql() -> str:
    """Load schema.sql from disk. Raises DatabaseError if missing."""
    if not os.path.exists(config.SCHEMA_PATH):
        raise DatabaseError(f"Schema file not found: {config.SCHEMA_PATH}")
    with open(config.SCHEMA_PATH, "r", encoding="utf-8") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------
def fetch_all(query: str, params: tuple = ()) -> list:
    """Run a SELECT and return all rows as a list of sqlite3.Row."""
    conn = _thread_conn()
    try:
        return conn.execute(query, params).fetchall()
    except sqlite3.Error as exc:
        raise DatabaseError(str(exc)) from exc


def fetch_one(query: str, params: tuple = ()):
    """Run a SELECT and return the first row (or None)."""
    conn = _thread_conn()
    try:
        return conn.execute(query, params).fetchone()
    except sqlite3.Error as exc:
        raise DatabaseError(str(exc)) from exc


def fetch_value(query: str, params: tuple = (), default=None):
    """Run a SELECT that returns a single scalar value."""
    row = fetch_one(query, params)
    if row is None:
        return default
    value = row[0]
    return default if value is None else value


def execute(query: str, params: tuple = ()) -> int:
    """Run a single INSERT/UPDATE/DELETE, commit, and return lastrowid."""
    conn = _thread_conn()
    try:
        cursor = conn.execute(query, params)
        conn.commit()
        return cursor.lastrowid
    except sqlite3.Error as exc:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise DatabaseError(str(exc)) from exc


@contextmanager
def transaction():
    """Context manager for multi-step transactions (issue/return).

    Uses ``BEGIN IMMEDIATE`` so initial SELECT checks execute inside the write
    transaction and never hit WAL lock-upgrade deadlocks.
    """
    conn = get_connection()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except sqlite3.Error as exc:
        if conn.in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise DatabaseError(str(exc)) from exc
    except Exception:
        if conn.in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise
    finally:
        conn.close()
