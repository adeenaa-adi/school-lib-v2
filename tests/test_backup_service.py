"""Tests for services/backup_service.py — backup, restore, integrity checks."""

import os
import sqlite3
import tempfile

import pytest

from app import config
from services import ServiceError, backup_service


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_invalid_sqlite(path: str):
    with open(path, "wb") as f:
        f.write(b"not a sqlite database")


def _make_empty_sqlite(path: str):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE dummy (id INTEGER)")
    conn.close()


def _make_partial_sqlite(path: str):
    """Create a DB missing one required table."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE books (id INTEGER PRIMARY KEY);
        CREATE TABLE students (id INTEGER PRIMARY KEY);
        CREATE TABLE book_issues (id INTEGER PRIMARY KEY);
        CREATE TABLE settings (key TEXT PRIMARY KEY);
        -- Missing activity_logs table
    """)
    conn.close()


# ---------------------------------------------------------------------------
# Backup tests
# ---------------------------------------------------------------------------

class TestBackup:
    def test_backup_creates_file(self, fresh_db, sample_book):
        path = backup_service.backup_database()
        assert os.path.isfile(path)
        assert path.endswith(".db")
        # Backup should contain the sample data.
        conn = sqlite3.connect(path)
        count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        conn.close()
        assert count == 1

    def test_backup_without_db_raises(self, fresh_db):
        from app import database
        database.close_connections()
        os.remove(config.DATABASE_PATH)
        with pytest.raises(ServiceError, match="No database"):
            backup_service.backup_database()

    def test_backup_custom_directory(self, fresh_db):
        custom_dir = tempfile.mkdtemp(prefix="backup_test_")
        path = backup_service.backup_database(custom_dir)
        assert custom_dir in path
        assert os.path.isfile(path)

    def test_backup_timestamped_filename(self, fresh_db):
        import re
        path = backup_service.backup_database()
        assert re.search(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}", path)

    def test_relative_backup_folder_resolves_under_data_dir(self, fresh_db):
        backup_service.set_backup_folder("mybackups")
        try:
            path = backup_service.backup_database()
        finally:
            backup_service.set_backup_folder(None)
        assert path.startswith(os.path.join(config.DATA_DIR, "mybackups"))

    def test_backup_uses_persisted_backup_path_setting(self, fresh_db):
        from app import utils
        backup_service.set_backup_folder(None)
        custom_dir = tempfile.mkdtemp(prefix="backup_setting_")
        utils.set_setting("backup_path", custom_dir)
        path = backup_service.backup_database()
        assert os.path.dirname(path) == custom_dir
        assert os.path.isfile(path)


# ---------------------------------------------------------------------------
# Restore tests
# ---------------------------------------------------------------------------

class TestRestore:
    def test_valid_restore(self, fresh_db, sample_book, sample_student):
        backup_path = backup_service.backup_database()
        # Delete a book to simulate data loss.
        conn = sqlite3.connect(config.DATABASE_PATH)
        conn.execute("DELETE FROM books")
        conn.commit()
        conn.close()
        # Restore from backup.
        safety = backup_service.restore_database(backup_path)
        conn = sqlite3.connect(config.DATABASE_PATH)
        count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        conn.close()
        assert count == 1
        if safety:
            assert os.path.isfile(safety)

    def test_nonexistent_backup_raises(self, fresh_db):
        with pytest.raises(ServiceError, match="not be found"):
            backup_service.restore_database("/nonexistent/path.db")

    def test_restore_same_file_raises(self, fresh_db):
        with pytest.raises(ServiceError, match="currently active"):
            backup_service.restore_database(config.DATABASE_PATH)

    def test_invalid_sqlite_file_raises(self, fresh_db):
        path = tempfile.mktemp(suffix=".db")
        _make_invalid_sqlite(path)
        with pytest.raises(ServiceError, match="not a valid"):
            backup_service.restore_database(path)
        os.unlink(path)

    def test_integrity_check_failure_raises(self, fresh_db, sample_book):
        """A backup with a valid SQLite header but corrupted body fails integrity_check."""
        backup_path = backup_service.backup_database()
        with open(backup_path, "r+b") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            assert size > 4096
            f.seek(4096)
            f.write(b"\xFF" * min(4096, size - 4096))
        with pytest.raises(ServiceError, match="corrupt|validate"):
            backup_service.restore_database(backup_path)

    def test_failed_replace_preserves_wal_sidecar(self, fresh_db, sample_book, monkeypatch):
        """If os.replace fails during restore, live -wal sidecar must not be removed."""
        backup_path = backup_service.backup_database()
        removed = []
        wal_path = config.DATABASE_PATH + "-wal"
        orig_remove = backup_service.os.remove

        def track_remove(path):
            removed.append(path)
            return orig_remove(path)

        def fail_replace(src, dst):
            # Create the WAL sentinel right before replace fails (after step 2's
            # safety backup has opened and closed SQLite).
            with open(wal_path, "wb") as f:
                f.write(b"pending-wal-data")
            raise OSError("locked by antivirus")

        monkeypatch.setattr(backup_service.os, "remove", track_remove)
        monkeypatch.setattr(backup_service.os, "replace", fail_replace)
        with pytest.raises(ServiceError, match="replacing"):
            backup_service.restore_database(backup_path)

        assert os.path.exists(wal_path)
        assert wal_path not in removed
        orig_remove(wal_path)

    def test_rollback_on_initialize_failure(self, fresh_db, sample_book, monkeypatch):
        """If initialize_database fails after replace, safety backup is restored."""
        from app import database
        backup_path = backup_service.backup_database()
        # Add a second book so live DB differs from backup.
        from services.book_service import add_book
        add_book({"title": "Second Live Book", "total_quantity": 2})

        orig_init = database.initialize_database
        calls = {"n": 0}

        def fail_once():
            calls["n"] += 1
            if calls["n"] == 1:
                raise database.DatabaseError("schema check failed")
            return orig_init()

        monkeypatch.setattr(database, "initialize_database", fail_once)
        with pytest.raises(ServiceError, match="schema could not be verified"):
            backup_service.restore_database(backup_path)

        assert calls["n"] == 2
        conn = sqlite3.connect(config.DATABASE_PATH)
        count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        conn.close()
        assert count == 2

    def test_missing_required_tables_raises(self, fresh_db):
        path = tempfile.mktemp(suffix=".db")
        _make_partial_sqlite(path)
        with pytest.raises(ServiceError, match="missing required"):
            backup_service.restore_database(path)
        os.unlink(path)

    def test_failed_copy_leaves_live_db_intact(self, fresh_db, sample_book, monkeypatch):
        """A half-finished copy must not damage the live database."""
        backup_path = backup_service.backup_database()

        def half_copy(src, dst, *args, **kwargs):
            with open(src, "rb") as handle:
                data = handle.read()
            with open(dst, "wb") as handle:
                handle.write(data[: len(data) // 2])
            raise OSError("disk full")

        monkeypatch.setattr(backup_service.shutil, "copy2", half_copy)
        with pytest.raises(ServiceError, match="replacing"):
            backup_service.restore_database(backup_path)

        conn = sqlite3.connect(config.DATABASE_PATH)
        count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        conn.close()
        assert count == 1
        assert not os.path.exists(config.DATABASE_PATH + ".restore-tmp")

    def test_after_restore_initialize_database_succeeds(self, fresh_db, sample_book):
        """Restore calls initialize_database; schema remains intact."""
        from app import database
        backup_path = backup_service.backup_database()
        database.close_connections()
        os.remove(config.DATABASE_PATH)
        backup_service.restore_database(backup_path)
        conn = sqlite3.connect(config.DATABASE_PATH)
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()]
        conn.close()
        for t in ("books", "students", "book_issues", "settings", "activity_logs"):
            assert t in tables


# ---------------------------------------------------------------------------
# Display tests
# ---------------------------------------------------------------------------

class TestLastBackupDisplay:
    def test_last_backup_display_no_backups(self, fresh_db):
        display = backup_service.last_backup_display()
        assert "No backup" in display


# ---------------------------------------------------------------------------
# Auto-backup on exit + retention tests
# ---------------------------------------------------------------------------

class TestAutoBackupOnExit:
    def test_auto_backup_creates_daily_file(self, fresh_db, sample_book):
        from app import utils
        backup_service.set_backup_folder(None)
        utils.set_setting("auto_backup_on_exit", "1")
        path = backup_service.auto_backup_on_exit()
        assert path is not None
        assert os.path.isfile(path)
        assert f"auto_backup_{utils.today_str()}.db" == os.path.basename(path)
        assert "auto_on_exit" in path

    def test_auto_backup_same_day_overwrites_single_file(self, fresh_db, sample_book):
        from app import utils
        from services.book_service import add_book
        backup_service.set_backup_folder(None)
        utils.set_setting("auto_backup_on_exit", "1")
        first = backup_service.auto_backup_on_exit()
        add_book({"title": "Added Later", "total_quantity": 2})
        second = backup_service.auto_backup_on_exit()
        assert first == second
        auto_dir = os.path.dirname(second)
        assert len([f for f in os.listdir(auto_dir) if f.endswith(".db")]) == 1
        conn = sqlite3.connect(second)
        count = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
        conn.close()
        assert count == 2

    def test_auto_backup_disabled_returns_none(self, fresh_db):
        from app import utils
        utils.set_setting("auto_backup_on_exit", "0")
        assert backup_service.auto_backup_on_exit() is None

    def test_auto_backup_retention_prunes_oldest_only(self, fresh_db, sample_book):
        from app import utils
        backup_service.set_backup_folder(None)
        utils.set_setting("auto_backup_on_exit", "1")
        utils.set_setting("backup_retention_count", "2")
        manual = backup_service.backup_database()
        auto_dir = os.path.join(config.DATA_DIR, "backups", "auto_on_exit")
        os.makedirs(auto_dir, exist_ok=True)
        for day in ("2025-01-01", "2025-01-02", "2025-01-03"):
            with open(os.path.join(auto_dir, f"auto_backup_{day}.db"), "wb") as f:
                f.write(b"old")
        latest = backup_service.auto_backup_on_exit()
        remaining = sorted(os.listdir(auto_dir))
        assert len(remaining) == 2
        assert os.path.basename(latest) in remaining
        assert "auto_backup_2025-01-03.db" in remaining
        assert os.path.isfile(manual)
