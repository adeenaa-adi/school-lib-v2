"""Shared utility helpers: date/time, settings access, activity logging, data helpers."""

import logging
import os
import re
from datetime import datetime

from app import config, database

logger = logging.getLogger(__name__)

DATE_FORMAT = "%Y-%m-%d"
DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


# ---------------------------------------------------------------------------
# Date / time helpers (ISO strings stored in SQLite)
# ---------------------------------------------------------------------------
def now_timestamp() -> str:
    """Current date-time as 'YYYY-MM-DD HH:MM:SS'."""
    return datetime.now().strftime(DATETIME_FORMAT)


def today_str() -> str:
    """Current date as 'YYYY-MM-DD'."""
    return datetime.now().strftime(DATE_FORMAT)


def parse_date(value: str):
    """Parse a strict 'YYYY-MM-DD' (or 'YYYY-MM-DD HH:MM:SS') string into a date."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if _DATETIME_RE.match(text):
        text = text[:10]
    elif not _DATE_RE.match(text):
        return None
    try:
        return datetime.strptime(text, DATE_FORMAT).date()
    except (ValueError, TypeError):
        return None


def overdue_days(due_date: str, reference: str = None) -> int:
    """Number of days a due date is past the reference date (0 if not overdue)."""
    due = parse_date(due_date)
    if due is None:
        return 0
    ref = parse_date(reference) if reference else datetime.now().date()
    if ref is None:
        ref = datetime.now().date()
    delta = (ref - due).days
    return delta if delta > 0 else 0


def format_display_date(value: str) -> str:
    """Format a stored date/datetime for friendly display (e.g. 06 Jul 2026)."""
    if not value:
        return "-"
    parsed = parse_date(value)
    if parsed is None:
        return str(value)
    return parsed.strftime("%d %b %Y")


_AY_RE = re.compile(r"^(\d{4})-(\d{2})$")


def default_academic_year(today=None) -> str:
    """Return the June-start academic year label (e.g. '2026-27')."""
    d = today if today is not None else datetime.now().date()
    start = d.year if d.month >= 6 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def next_academic_year(label: str) -> str:
    """Increment a 'YYYY-YY' academic year label by one year."""
    cleaned = (label or "").strip()
    m = _AY_RE.match(cleaned)
    if not m:
        return cleaned
    start = int(m.group(1)) + 1
    return f"{start}-{(start + 1) % 100:02d}"


def academic_year_date_range(label: str) -> tuple[str, str] | None:
    """Return ('YYYY-06-01', '(YYYY+1)-05-31') for a 'YYYY-YY' label, or None."""
    cleaned = (label or "").strip()
    m = _AY_RE.match(cleaned)
    if not m:
        return None
    start = int(m.group(1))
    return (f"{start}-06-01", f"{start + 1}-05-31")


def get_academic_year() -> str:
    """Return the configured academic year, falling back to today's default."""
    try:
        val = (get_setting("academic_year", "") or "").strip()
    except database.DatabaseError:
        val = ""
    return val or default_academic_year()


# ---------------------------------------------------------------------------
# Settings helpers (settings table)
# ---------------------------------------------------------------------------
def get_setting(key: str, default: str = None) -> str:
    """Read a single setting value, falling back to config defaults."""
    row = database.fetch_one(
        "SELECT setting_value FROM settings WHERE setting_key = ?", (key,)
    )
    if row is not None and row["setting_value"] is not None:
        return row["setting_value"]
    if default is not None:
        return default
    return config.DEFAULT_SETTINGS.get(key, "")


def get_int_setting(
    key: str,
    default: int,
    min_val: int = None,
    max_val: int = None,
) -> int:
    """Read an integer setting safely, falling back to ``default`` if invalid."""
    try:
        raw = get_setting(key, str(default))
        value = int(str(raw).strip())
    except (ValueError, TypeError, database.DatabaseError):
        value = default
    if min_val is not None:
        value = max(min_val, value)
    if max_val is not None:
        value = min(max_val, value)
    return value


def set_setting(key: str, value) -> None:
    """Insert or update a single setting."""
    database.execute(
        "INSERT INTO settings (setting_key, setting_value) VALUES (?, ?) "
        "ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value",
        (key, str(value)),
    )


def get_all_settings() -> dict:
    """Return all settings as a plain dict."""
    rows = database.fetch_all("SELECT setting_key, setting_value FROM settings")
    return {row["setting_key"]: row["setting_value"] for row in rows}


# ---------------------------------------------------------------------------
# Activity log helper
# ---------------------------------------------------------------------------
def log_activity(action_type: str, description: str = "") -> None:
    """Record an entry in activity_logs. Never raises to the caller."""
    try:
        database.execute(
            "INSERT INTO activity_logs (action_type, description, created_at) "
            "VALUES (?, ?, ?)",
            (action_type, description, now_timestamp()),
        )
    except Exception:
        logger.exception("log_activity failed for %s", action_type)


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------
def normalize_key(text: str) -> str:
    """Normalize text for duplicate comparison: trim, collapse spaces, lowercase."""
    if text is None:
        return ""
    return " ".join(str(text).strip().lower().split())


def compute_book_key(title: str, author: str = None,
                     category: str = None) -> str:
    """Build the normalized unique key for a book (escaping delimiters)."""
    parts = [
        normalize_key(title).replace("\\", "\\\\").replace("|", "\\|"),
        normalize_key(author).replace("\\", "\\\\").replace("|", "\\|"),
        normalize_key(category).replace("\\", "\\\\").replace("|", "\\|"),
    ]
    return "|".join(parts)


def resolve_dir(path, default: str) -> str:
    """Resolve a folder setting; relative paths live under the app data dir."""
    cleaned = ("" if path is None else str(path)).strip()
    target = cleaned or default
    if not os.path.isabs(target):
        if not target.startswith(("\\\\", "//")):
            target = target.lstrip("/\\")
        target = os.path.join(config.DATA_DIR, target) if target else os.path.join(config.DATA_DIR, default)
    return target


def like_pattern(text: str) -> str:
    """Build a ``%...%`` LIKE pattern with user wildcards escaped.

    Use with ``ESCAPE '\\'`` so searching for ``%`` or ``_`` matches the
    literal character instead of matching everything.
    """
    raw = "" if text is None else str(text)
    escaped = (
        raw.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def fts_phrase(text: str) -> str:
    """Quote user input as a literal FTS5 phrase (safe with operators/punctuation)."""
    raw = "" if text is None else str(text)
    cleaned = raw.replace("\x00", "").strip()
    return '"' + cleaned.replace('"', '""') + '"'


def row_to_dict(row):
    """Convert a sqlite3.Row (or None) to a plain dict.

    Returns ``None`` when the row is ``None``, otherwise a dict copy.
    """
    return dict(row) if row is not None else None
