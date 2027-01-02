"""SQLite database backup and restore.

Backups are timestamped copies of ``library.db``. Restore always creates an
automatic safety backup of the current database first, then replaces it.
"""

import logging
import os
import shutil
import sqlite3
import stat
from datetime import datetime
from pathlib import Path

from app import config, database, utils
from services import ServiceError

logger = logging.getLogger(__name__)
_backup_folder = None


def set_backup_folder(path: str):
    """Update the backup folder at runtime (overrides config.BACKUPS_DIR)."""
    global _backup_folder
    _backup_folder = path


def get_backup_dir(directory: str = None) -> str:
    """Resolve the active backup folder without crashing if the live DB is damaged."""
    configured = ""
    if not directory and not _backup_folder:
        try:
            configured = utils.get_setting("backup_path", "")
        except database.DatabaseError:
            configured = ""
    return utils.resolve_dir(
        directory or _backup_folder or configured,
        config.BACKUPS_DIR,
    )


def _timestamp_for_filename() -> str:
    """Filesystem-safe timestamp: YYYY-MM-DD_HH-MM-SS."""
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def _sqlite_backup_atomic(dest: str, error_message: str) -> None:
    """Create a consistent SQLite backup atomically using a temporary file."""
    tmp_dest = dest + ".tmp"
    if os.path.exists(tmp_dest):
        try:
            os.remove(tmp_dest)
        except OSError:
            pass

    source = backup_conn = None
    try:
        source = sqlite3.connect(config.DATABASE_PATH)
        backup_conn = sqlite3.connect(tmp_dest)
        with backup_conn:
            source.backup(backup_conn)
    except sqlite3.Error as exc:
        if backup_conn is not None:
            backup_conn.close()
            backup_conn = None
        if os.path.exists(tmp_dest):
            try:
                os.remove(tmp_dest)
            except OSError:
                pass
        raise ServiceError(error_message) from exc
    finally:
        if backup_conn is not None:
            backup_conn.close()
        if source is not None:
            source.close()

    try:
        os.replace(tmp_dest, dest)
    except OSError as exc:
        if os.path.exists(tmp_dest):
            try:
                os.remove(tmp_dest)
            except OSError:
                pass
        raise ServiceError(error_message) from exc


def backup_database(directory: str = None, update_metadata: bool = True) -> str:
    """Copy the live database to a timestamped file in the backups folder.

    Uses SQLite's online backup API so the copy is consistent even if the app
    is mid-write. Returns the saved path.
    """
    if not os.path.exists(config.DATABASE_PATH):
        raise ServiceError("No database file found to back up.")

    target_dir = get_backup_dir(directory)
    try:
        os.makedirs(target_dir, exist_ok=True)
    except OSError as exc:
        raise ServiceError(
            "Backup failed. Please check folder permission."
        ) from exc
    stem = f"library_backup_{_timestamp_for_filename()}"
    dest = os.path.join(target_dir, f"{stem}.db")
    counter = 1
    while os.path.exists(dest):
        dest = os.path.join(target_dir, f"{stem}_{counter}.db")
        counter += 1

    _sqlite_backup_atomic(dest, "Backup failed. Please check folder permission.")

    if update_metadata:
        try:
            utils.set_setting("last_backup_at", utils.now_timestamp())
        except database.DatabaseError:
            logger.warning("Could not update last_backup_at setting", exc_info=True)
        utils.log_activity("DB_BACKUP", f"Database backup created: {dest}")
    return dest


def create_safety_backup(subfolder: str) -> str | None:
    """Create a timestamped safety backup under the configured backup folder."""
    if not os.path.exists(config.DATABASE_PATH):
        return None
    base_dir = get_backup_dir()
    safety_dir = os.path.join(base_dir, subfolder)
    try:
        return backup_database(safety_dir, update_metadata=False)
    except (ServiceError, database.DatabaseError):
        try:
            database.close_connections()
            os.makedirs(safety_dir, exist_ok=True)
            safety_path = os.path.join(
                safety_dir, f"safety_{_timestamp_for_filename()}.db"
            )
            shutil.copy2(config.DATABASE_PATH, safety_path)
            return safety_path
        except OSError as exc:
            raise ServiceError(
                "Could not create a safety backup. Please check folder permissions."
            ) from exc


def prune_backups(directory: str, keep: int, prefix: str = "auto_backup_") -> list[str]:
    """Keep only the newest ``keep`` matching .db backups in ``directory``."""
    if keep <= 0 or not os.path.isdir(directory):
        return []
    files = sorted(
        (
            f for f in os.listdir(directory)
            if f.startswith(prefix) and f.endswith(".db")
            and os.path.isfile(os.path.join(directory, f))
        ),
        reverse=True,
    )
    deleted = []
    for name in files[keep:]:
        path = os.path.join(directory, name)
        try:
            os.remove(path)
            deleted.append(path)
        except OSError as exc:
            logger.warning("Could not remove old backup %s: %s", path, exc)
    return deleted


def auto_backup_on_exit() -> str | None:
    """Create (or refresh) today's auto-backup and enforce retention limit."""
    enabled = str(utils.get_setting("auto_backup_on_exit", "1")).strip().lower()
    if enabled in ("0", "false", "no", "off"):
        return None
    if not os.path.exists(config.DATABASE_PATH):
        return None

    base_dir = get_backup_dir()
    auto_dir = os.path.join(base_dir, "auto_on_exit")
    try:
        os.makedirs(auto_dir, exist_ok=True)
    except OSError as exc:
        raise ServiceError("Auto-backup could not create backup folder.") from exc
    dest = os.path.join(auto_dir, f"auto_backup_{utils.today_str()}.db")
    _sqlite_backup_atomic(dest, "Auto-backup failed.")

    try:
        retention = int(utils.get_setting("backup_retention_count", "14") or 14)
    except (ValueError, TypeError):
        retention = 14
    retention = max(1, retention)
    prune_backups(auto_dir, keep=retention, prefix="auto_backup_")

    utils.set_setting("last_backup_at", utils.now_timestamp())
    utils.log_activity("DB_AUTO_BACKUP", f"Auto-backup created: {dest}")
    return dest


_REQUIRED_TABLES = {"books", "students", "book_issues", "settings", "activity_logs"}
_REQUIRED_COLUMNS = {
    "books": {"id", "title", "total_quantity", "available_quantity", "status"},
    "students": {"id", "student_code", "name", "status"},
    "book_issues": {"id", "book_id", "student_id", "issue_date", "status"},
    "settings": {"setting_key", "setting_value"},
    "activity_logs": {"action_type", "created_at"},
}
_V7_REQUIRED_TABLES = {"library_stats", "books_fts", "students_fts"}
_ALLOWED_TRIGGERS = {
    "books_ai", "books_ad", "books_au",
    "students_ai", "students_ad", "students_au",
    "books_stats_ai", "books_stats_ad", "books_stats_au",
    "students_stats_ai", "students_stats_ad", "students_stats_au",
    "issues_stats_ai", "issues_stats_ad", "issues_stats_au",
}


def restore_database(backup_path: str) -> str:
    """Replace the current database with a selected backup file.

    A safety backup of the current database is created first. Returns the path
    of that safety backup so the UI can mention it.
    """
    if not backup_path or not os.path.exists(backup_path):
        raise ServiceError("Selected backup file could not be found.")

    if os.path.exists(config.DATABASE_PATH) and os.path.samefile(
        backup_path, config.DATABASE_PATH
    ):
        raise ServiceError("Cannot restore from the currently active database file.")

    if not _looks_like_sqlite(backup_path):
        raise ServiceError("The selected file is not a valid database backup.")

    # 1) Validate backup integrity & schema read-only before touching the live file.
    check = None
    try:
        ro_uri = Path(backup_path).resolve().as_uri() + "?mode=ro&immutable=1"
        check = sqlite3.connect(ro_uri, uri=True)
        integrity = check.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise ServiceError("The backup file is corrupted and cannot be restored.")
        version = check.execute("PRAGMA user_version").fetchone()[0]
        if version > database.SCHEMA_VERSION:
            raise ServiceError(
                f"This backup was created by a newer app version (schema v{version}; "
                f"supported up to v{database.SCHEMA_VERSION})."
            )
        tables = {
            r[0] for r in check.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        missing = _REQUIRED_TABLES - tables
        if missing:
            raise ServiceError(
                f"The backup is missing required tables: {', '.join(sorted(missing))}."
            )
        if version >= 7:
            missing_v7 = _V7_REQUIRED_TABLES - tables
            if missing_v7:
                raise ServiceError(
                    f"The backup is missing required tables: {', '.join(sorted(missing_v7))}."
                )
        for tbl, req_cols in _REQUIRED_COLUMNS.items():
            cols = {
                r[1] for r in check.execute(f"PRAGMA table_info({tbl})").fetchall()
            }
            missing_cols = req_cols - cols
            if missing_cols:
                raise ServiceError(
                    f"The backup table '{tbl}' is missing required columns: "
                    f"{', '.join(sorted(missing_cols))}."
                )
        views = [
            r[0] for r in check.execute(
                "SELECT name FROM sqlite_master WHERE type='view'"
            ).fetchall()
        ]
        if views:
            raise ServiceError("The backup contains unexpected database views.")
        triggers = {
            r[0] for r in check.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            ).fetchall()
        }
        unknown_triggers = triggers - _ALLOWED_TRIGGERS
        if unknown_triggers:
            raise ServiceError(
                f"The backup contains unexpected database triggers: "
                f"{', '.join(sorted(unknown_triggers))}."
            )
    except sqlite3.Error as exc:
        raise ServiceError("Could not validate the backup file.") from exc
    finally:
        if check is not None:
            check.close()

    # 2) Auto-backup current database before overwriting.
    safety_path = create_safety_backup("auto_before_restore")

    # 3) Close cached connections, replace the live database file atomically,
    #    then drop stale WAL sidecars so they are not replayed onto it.
    database.close_connections()
    os.makedirs(os.path.dirname(config.DATABASE_PATH), exist_ok=True)
    temp_path = config.DATABASE_PATH + ".restore-tmp"
    try:
        shutil.copy2(backup_path, temp_path)
        os.chmod(temp_path, stat.S_IWRITE | stat.S_IREAD)
        if os.path.exists(config.DATABASE_PATH):
            os.chmod(config.DATABASE_PATH, stat.S_IWRITE | stat.S_IREAD)
        os.replace(temp_path, config.DATABASE_PATH)
    except OSError as exc:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        raise ServiceError(
            "Restore failed while replacing the database file."
        ) from exc

    # 4) Drop stale sidecars and make sure the restored database has the
    #    required schema/objects. Any failure rolls back from the safety copy.
    try:
        _remove_wal_sidecars(strict=True)
        database.initialize_database()
    except (database.DatabaseError, ServiceError) as exc:
        # Try to roll back from the safety backup.
        if safety_path and os.path.exists(safety_path):
            database.close_connections()
            rollback_tmp = config.DATABASE_PATH + ".rollback-tmp"
            try:
                shutil.copy2(safety_path, rollback_tmp)
                os.chmod(rollback_tmp, stat.S_IWRITE | stat.S_IREAD)
                if os.path.exists(config.DATABASE_PATH):
                    os.chmod(config.DATABASE_PATH, stat.S_IWRITE | stat.S_IREAD)
                os.replace(rollback_tmp, config.DATABASE_PATH)
                _remove_wal_sidecars(strict=False)
                database.initialize_database()
            except (OSError, database.DatabaseError):
                if os.path.exists(rollback_tmp):
                    try:
                        os.remove(rollback_tmp)
                    except OSError:
                        pass
        raise ServiceError(
            "The backup was restored but the schema could not be verified. "
            "Try restoring again or contact support."
        ) from exc

    utils.log_activity("DB_RESTORE", f"Database restored from: {backup_path}")
    return safety_path


def last_backup_display() -> str:
    """Human-friendly last backup time, or a placeholder."""
    value = utils.get_setting("last_backup_at", "")
    if not value:
        return "No backup created yet."
    parsed = utils.parse_date(value)
    if parsed is None:
        return value
    # value is a full timestamp; show date + time.
    try:
        dt = datetime.strptime(value, utils.DATETIME_FORMAT)
        return dt.strftime("%d %B %Y, %I:%M %p")
    except ValueError:
        return value


def _remove_wal_sidecars(strict: bool = False) -> None:
    """Remove stale SQLite WAL/SHM sidecar files after replacing the DB."""
    for suffix in ("-wal", "-shm"):
        sidecar = config.DATABASE_PATH + suffix
        if os.path.exists(sidecar):
            try:
                os.remove(sidecar)
            except OSError as exc:
                if strict:
                    raise ServiceError(
                        "Restore failed: could not remove stale database journal files."
                    ) from exc


def _looks_like_sqlite(path: str) -> bool:
    """Verify a file starts with the SQLite magic header."""
    try:
        with open(path, "rb") as handle:
            return handle.read(16).startswith(b"SQLite format 3")
    except OSError:
        return False
