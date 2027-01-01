"""Offline Smart Librarian Assistant service.

Pure Python stdlib + existing SQLite FTS5 trigram indexes and service layer.
Zero third-party ML/LLM dependencies and zero direct SQL writes — every
mutation goes through ``issue_service``, ``book_service``, or
``student_service`` only after explicit confirmation via ``execute_action``.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from app import config, database, utils
from services import ServiceError, book_service, student_service

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
FUZZY_SCAN_CAP = 5000
MAX_PREVIEW_ROWS = 15
MAX_CHOICES = 6
DEFAULT_LOW_STOCK = 2

_CODE_RE = re.compile(r"^[A-Za-z]{2,}\d+$|^[A-Za-z]+-\d+$")
_QUOTED_RE = re.compile(r"""(['"])(.*?)\1""")

_DOMAIN_VOCAB = frozenset({
    "overdue", "pending", "return", "returns", "issue", "issued", "borrow",
    "borrowed", "give", "lend", "student", "students", "book", "books",
    "author", "category", "available", "availability", "stock", "summary",
    "stats", "dashboard", "today", "week", "month", "popular", "most", "top",
    "recommend", "recommendations", "suggest", "notice", "reminder", "draft",
    "write", "add", "create", "help", "backup", "export", "import", "excel",
    "promote", "promotion", "rollover", "graduate", "class", "division",
    "price", "quantity", "qty", "copies", "delete", "remove", "drop",
    "restore", "clear", "database", "history", "under", "below", "zero",
    "empty", "shortcut", "shortcuts", "setting", "settings", "low", "out",
    "from", "like", "have", "does", "what", "who",
})

_TOPIC_SYNONYMS: dict[str, str] = {
    "math": "Mathematics",
    "maths": "Mathematics",
    "mathematics": "Mathematics",
    "algebra": "Mathematics",
    "geometry": "Mathematics",
    "calculus": "Mathematics",
    "coding": "Computer Science",
    "programming": "Computer Science",
    "python": "Computer Science",
    "java": "Computer Science",
    "algorithm": "Computer Science",
    "algorithms": "Computer Science",
    "computer": "Computer Science",
    "computers": "Computer Science",
    "cs": "Computer Science",
    "physics": "Science",
    "chemistry": "Science",
    "bio": "Science",
    "biology": "Science",
    "science": "Science",
    "novel": "Fiction",
    "novels": "Fiction",
    "story": "Fiction",
    "stories": "Fiction",
    "fiction": "Fiction",
    "grammar": "English",
    "english": "English",
    "atlas": "Geography",
    "map": "Geography",
    "maps": "Geography",
    "geography": "Geography",
    "dict": "Reference",
    "dictionary": "Reference",
    "reference": "Reference",
    "history": "History",
    "historical": "History",
    "biography": "Biography",
    "biographies": "Biography",
    "literature": "Literature",
}

_PROTECTED_WORDS = frozenset({
    "clean", "code", "crash", "course", "higher", "world", "young", "girl",
    "diary", "fire", "wings", "india", "pride", "power", "word", "easy",
    "basic", "basics", "guide", "staff", "press", "oxford", "vol", "part",
    "class", "name", "from", "with", "into", "that", "this", "have", "does",
})

_DESTRUCTIVE_VERBS = {
    "delete": ("Deleting records is disabled in chat for safety.", (1, "Open Books")),
    "remove": ("Deleting records is disabled in chat for safety.", (1, "Open Books")),
    "drop": ("Deleting database data is disabled in chat for safety.", (6, "Open Settings")),
    "restore": ("Restoring a backup is disabled in chat for safety. Use Settings → Backup & Restore.", (6, "Open Settings")),
    "promote": ("Year-end class promotion is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
    "rollover": ("Year-end rollover is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
    "graduate": ("Graduating classes is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
}


# ---------------------------------------------------------------------------
# Response Contracts
# ---------------------------------------------------------------------------
@dataclass
class PendingAction:
    kind: str  # "issue" | "return" | "add_book" | "add_student"
    summary: str
    fields: dict = field(default_factory=dict)


@dataclass
class ActionChoice:
    label: str
    query_override: str | None = None
    resolved_action: PendingAction | None = None


@dataclass
class AssistantResponse:
    reply: str
    rows: list[dict] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    row_keys: list[str] = field(default_factory=list)
    copy_text: str | None = None
    export_title: str | None = None
    export_columns: list[str] = field(default_factory=list)
    export_rows: list[dict] = field(default_factory=list)
    nav_target: tuple[int, str] | None = None
    choices: list[ActionChoice] = field(default_factory=list)
    pending_action: PendingAction | None = None
    ok: bool = True


# ---------------------------------------------------------------------------
# Normalization & Topic Expansion
# ---------------------------------------------------------------------------
def normalize_query(text: str) -> str:
    """Normalize punctuation/spacing and fix typos in library command words.

    Preserves quoted strings, student/stock codes (e.g. STU013, STK-01),
    numeric tokens, and common proper/title words.
    """
    if not text:
        return ""

    # Stash quoted phrases verbatim so we never mutate book titles or names.
    quoted: list[str] = []

    def _stash(match: re.Match) -> str:
        quoted.append(match.group(0))
        return f"__QUOTED_{len(quoted) - 1}__"

    working = _QUOTED_RE.sub(_stash, str(text).strip())
    tokens = working.split()
    normalized: list[str] = []

    for raw_tok in tokens:
        if raw_tok.startswith("__QUOTED_") and raw_tok.endswith("__"):
            normalized.append(raw_tok)
            continue

        lead = ""
        trail = ""
        core = raw_tok
        while core and not core[0].isalnum() and core[0] not in ("+",):
            lead += core[0]
            core = core[1:]
        while core and not core[-1].isalnum():
            trail = core[-1] + trail
            core = core[:-1]

        if not core:
            continue

        # Preserve codes and numbers untouched.
        if core.isdigit() or _CODE_RE.match(core) or any(ch.isdigit() for ch in core):
            normalized.append(core)
            continue

        low = core.lower()
        if low in _DOMAIN_VOCAB or low in _TOPIC_SYNONYMS or low in _PROTECTED_WORDS:
            normalized.append(low)
            continue

        if len(low) >= 4 and low.isalpha():
            matches = difflib.get_close_matches(low, _DOMAIN_VOCAB, n=1, cutoff=0.78)
            if matches:
                normalized.append(matches[0])
                continue

        normalized.append(low)

    result = " ".join(normalized)
    for idx, q in enumerate(quoted):
        result = result.replace(f"__QUOTED_{idx}__", q)
    return result


def expand_topic_synonyms(text: str) -> list[str]:
    """Return matching canonical library categories for topic words in text."""
    if not text:
        return []
    found: list[str] = []
    tokens = re.findall(r"[a-zA-Z]+", str(text).lower())
    for tok in tokens:
        cat = _TOPIC_SYNONYMS.get(tok)
        if cat and cat not in found:
            found.append(cat)
    return found


# ---------------------------------------------------------------------------
# Entity Resolution (FTS5 first, capped pure-Python fuzzy fallback)
# ---------------------------------------------------------------------------
def _fuzzy_score(query: str, text: str) -> float:
    q = (query or "").strip().lower()
    t = (text or "").strip().lower()
    if not q or not t:
        return 0.0
    if q in t:
        return 0.95 + (len(q) / max(len(t), 1)) * 0.05
    full_ratio = difflib.SequenceMatcher(None, q, t).ratio()
    q_tokens = q.split()
    t_tokens = t.split()
    if not q_tokens or not t_tokens:
        return full_ratio
    token_scores = []
    for qt in q_tokens:
        best = max(difflib.SequenceMatcher(None, qt, tt).ratio() for tt in t_tokens)
        token_scores.append(best)
    avg_tok = sum(token_scores) / len(token_scores)
    return max(full_ratio, avg_tok)


def resolve_students(query: str, active_only: bool = True, limit: int = MAX_CHOICES) -> list[dict]:
    """Resolve students by exact code, FTS5 search, then capped fuzzy fallback."""
    term = (query or "").strip()
    if not term:
        return []

    status = config.STATUS_ACTIVE if active_only else None
    code_up = term.upper()

    # 1) Exact student_code match.
    try:
        exact_sql = "SELECT * FROM students WHERE UPPER(student_code) = ?"
        params: list = [code_up]
        if active_only:
            exact_sql += " AND status = 'ACTIVE'"
        exact_row = database.fetch_one(exact_sql, tuple(params))
        if exact_row is not None:
            d = dict(exact_row)
            if d.get("division"):
                d["division"] = d["division"].strip().upper()
            return [d]
    except database.DatabaseError:
        pass

    # 2) FTS5 / LIKE service lookup.
    try:
        hits = student_service.get_students(search=term, status=status, limit=20)
        if hits:
            return hits[:limit]
    except ServiceError:
        pass

    # 3) Capped fuzzy fallback (never scans more than FUZZY_SCAN_CAP rows).
    try:
        where = "WHERE status = 'ACTIVE'" if active_only else ""
        candidates = database.fetch_all(
            f"SELECT * FROM students {where} ORDER BY name ASC LIMIT ?",
            (FUZZY_SCAN_CAP,),
        )
    except database.DatabaseError:
        return []

    scored = []
    for row in candidates:
        d = dict(row)
        if d.get("division"):
            d["division"] = d["division"].strip().upper()
        name_score = _fuzzy_score(term, d.get("name") or "")
        code_score = _fuzzy_score(term, d.get("student_code") or "")
        score = max(name_score, code_score)
        if score >= 0.58:
            scored.append((score, d))

    scored.sort(key=lambda pair: (-pair[0], pair[1].get("name") or ""))
    return [item for _, item in scored[:limit]]


def resolve_books(
    query: str,
    active_only: bool = True,
    available_only: bool = False,
    limit: int = MAX_CHOICES,
) -> list[dict]:
    """Resolve books by FTS5 search, topic synonyms, then capped fuzzy fallback."""
    term = (query or "").strip()
    if not term:
        return []

    status = config.STATUS_ACTIVE if active_only else None
    availability = "available" if available_only else None

    # 1) FTS5 / LIKE service lookup.
    try:
        hits = book_service.get_books(
            search=term, status=status, availability=availability, limit=20
        )
        if hits:
            return hits[:limit]
    except ServiceError:
        pass

    # 2) Topic/synonym category lookup.
    topics = expand_topic_synonyms(term)
    for topic in topics:
        try:
            hits = book_service.get_books(
                search=topic, status=status, availability=availability, limit=20
            )
            if hits:
                return hits[:limit]
        except ServiceError:
            pass

    # 3) Capped fuzzy fallback (never scans more than FUZZY_SCAN_CAP rows).
    clauses = []
    params: list = []
    if active_only:
        clauses.append("status = 'ACTIVE'")
    if available_only:
        clauses.append("available_quantity > 0")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(FUZZY_SCAN_CAP)

    try:
        candidates = database.fetch_all(
            f"SELECT * FROM books {where} ORDER BY title ASC LIMIT ?",
            tuple(params),
        )
    except database.DatabaseError:
        return []

    scored = []
    for row in candidates:
        d = dict(row)
        haystack = " ".join([
            d.get("title") or "",
            d.get("author") or "",
            d.get("category") or "",
        ])
        s = max(
            _fuzzy_score(term, d.get("title") or ""),
            _fuzzy_score(term, d.get("author") or ""),
            _fuzzy_score(term, haystack),
        )
        if s >= 0.56:
            scored.append((s, d))

    scored.sort(key=lambda pair: (-pair[0], pair[1].get("title") or ""))
    return [item for _, item in scored[:limit]]


# ---------------------------------------------------------------------------
# Safety Guard & Entry Point
# ---------------------------------------------------------------------------
def _check_safety_block(norm_text: str) -> AssistantResponse | None:
    if re.search(r"\bclear\s+(the\s+)?database\b|\breset\s+database\b|\bwipe\b", norm_text):
        return AssistantResponse(
            reply=(
                "Clearing or wiping the database is disabled in chat for safety. "
                "Manage database backups and restores from the Settings screen."
            ),
            nav_target=(6, "Open Settings"),
        )

    tokens = norm_text.split()
    for verb, (msg, target) in _DESTRUCTIVE_VERBS.items():
        if verb in tokens:
            if verb in ("delete", "remove"):
                if "student" in tokens or "students" in tokens or any(_CODE_RE.match(t) for t in tokens):
                    target = (2, "Open Students")
                    msg = (
                        "Deleting students is disabled in chat for safety. "
                        "Please delete the student from Student Management."
                    )
                else:
                    msg = (
                        "Deleting records is disabled in chat for safety. "
                        "Please use the dedicated Books or Student Management screen."
                    )
            return AssistantResponse(reply=msg, nav_target=target)
    return None


def handle_query(text: str) -> AssistantResponse:
    """Process a natural-language query or command and return a response."""
    raw = (text or "").strip()
    if not raw or not re.search(r"[A-Za-z0-9]", raw):
        return AssistantResponse(
            reply=(
                "Try asking something like:\n"
                "• overdue books\n"
                "• today summary\n"
                "• low stock books\n"
                "• issue Mathematics to STU001\n"
                "• help"
            )
        )

    norm = normalize_query(raw)
    blocked = _check_safety_block(norm)
    if blocked is not None:
        return blocked

    return AssistantResponse(
        reply="I understood your message, but that command isn't wired up yet. Try 'help'."
    )
