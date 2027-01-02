"""Offline Smart Librarian Assistant service.

Pure Python stdlib + existing SQLite FTS5 trigram indexes and service layer.
Zero third-party ML/LLM dependencies and zero direct SQL writes — every
mutation goes through ``issue_service``, ``book_service``, or
``student_service`` only after explicit confirmation via ``execute_action``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import difflib
import re
from dataclasses import dataclass, field

from app import config, database, utils
from services import ServiceError, backup_service, book_service, issue_service, nlu_model, promotion_service, report_service, student_service

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
FUZZY_SCAN_CAP = 5000
MAX_PREVIEW_ROWS = 15
MAX_CHOICES = 6
DEFAULT_LOW_STOCK = 2

_CODE_RE = re.compile(r"^[A-Za-z]+\d+$|^[A-Za-z]+-\d+$")
_QUOTED_RE = re.compile(r"""(['"])(.*?)\1""")

_DOMAIN_VOCAB = frozenset({
    "overdue", "pending", "return", "returns", "returned", "returning",
    "issue", "issued", "borrow", "borrowed", "give", "lend", "wants",
    "student", "students", "book", "books", "read", "reads", "reader", "readers",
    "author", "category", "categories", "available", "availability", "stock",
    "summary", "stats", "dashboard", "today", "tomorrow", "yesterday", "week",
    "month", "popular", "most", "top", "recommend", "recommendations",
    "suggest", "notice", "reminder", "draft", "write", "add", "create",
    "help", "backup", "export", "import", "excel", "promote", "promotion",
    "rollover", "graduate", "class", "division", "price", "cost", "quantity",
    "qty", "copies", "left", "expensive", "cheapest", "inactive", "delete",
    "remove", "drop", "restore", "clear", "database", "history", "under",
    "below", "over", "above", "zero", "empty", "shortcut", "shortcuts",
    "setting", "settings", "low", "out", "from", "like", "have", "does",
    "what", "who",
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
    "promotion": ("Year-end class promotion is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
    "rollover": ("Year-end rollover is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
    "graduate": ("Graduating classes is disabled in chat for safety. Use Student Management → Year-End Promotion.", (2, "Open Students")),
    "kalayu": ("Deleting records is disabled in chat for safety. Please use the dedicated Books or Student Management screen.", (1, "Open Books")),
    "kalayuka": ("Deleting records is disabled in chat for safety. Please use the dedicated Books or Student Management screen.", (1, "Open Books")),
    "neekku": ("Deleting records is disabled in chat for safety. Please use the dedicated Books or Student Management screen.", (1, "Open Books")),
    "maaykku": ("Deleting records is disabled in chat for safety. Please use the Settings or management screens.", (6, "Open Settings")),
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
class ConversationContext:
    """In-memory session context so follow-ups like 'him', 'it', 'only class 10' work."""

    last_intent: str | None = None
    last_student: dict | None = None
    last_book: dict | None = None
    last_class: str | None = None
    last_division: str | None = None
    last_rows: list[dict] = field(default_factory=list)
    last_row_kind: str | None = None  # "issue" | "book" | "student"
    chat_history: list[dict] = field(default_factory=list)

    def reset(self) -> None:
        self.last_intent = None
        self.last_student = None
        self.last_book = None
        self.last_class = None
        self.last_division = None
        self.last_rows = []
        self.last_row_kind = None
        self.chat_history = []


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
    suggestions: list[ActionChoice] = field(default_factory=list)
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

    for tok_idx, raw_tok in enumerate(tokens):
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

        # Capitalised words later in the sentence (or in a Title Case run)
        # are book titles or names: never "correct" them into commands.
        next_cap = tok_idx + 1 < len(tokens) and tokens[tok_idx + 1][:1].isupper()
        title_like = core[0].isupper() and (tok_idx > 0 or next_cap)
        if len(low) >= 4 and low.isalpha() and not title_like:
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

    unquoted_norm = re.sub(r"['\"]", "", norm_text).lower()
    tokens = unquoted_norm.split()
    if re.search(r"\byear\s*-?\s*end\s+(?:promotion|rollover)\b", unquoted_norm):
        msg, target = _DESTRUCTIVE_VERBS["promotion"]
        return AssistantResponse(reply=msg, nav_target=target)
    # Only a leading command word is destructive; a title such as
    # "issue The Graduate to STU001" must not trip the guard.
    for verb, (msg, target) in _DESTRUCTIVE_VERBS.items():
        if verb in tokens[:2]:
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


_MANGLISH_SUFFIX_RE = re.compile(
    r"^([A-Za-z0-9-]+?)(?:inte|ude|inu|ekku|kku|il|nu)$",
    re.IGNORECASE,
)
_MANGLISH_FILLERS = frozenset({
    "kanikku", "tharu", "parayu", "undo", "aano", "und", "ulla", "ethra",
    "cheyyu", "edukku", "kodukku", "thannu", "thirichu", "thirike",
    "puthiya", "cherkku", "book", "books", "kayyil", "kaiyil", "edutha",
    "kodutha", "pole", "vere", "thazhe", "mukalil", "roopa", "roopakku",
    "vila", "rate", "copy", "copies", "ennam", "baki", "ippol", "aaranu",
    "aarude", "aarokke", "thannilla", "ennokke", "ethokke", "aaya", "ella",
    "kooduthal", "kurachu", "kuravulla", "illatha", "theernna", "kazhinja",
    "oru", "ee",
})


def _strip_manglish_suffix(token: str) -> str:
    m = _MANGLISH_SUFFIX_RE.match(token)
    if m and len(m.group(1)) >= 3:
        return m.group(1)
    return token


def _clean_manglish_entity(text: str) -> str:
    """Strip common Malayalam case suffixes and filler words for entity lookup."""
    out = []
    for raw_tok in (text or "").split():
        core = raw_tok.strip(".,?!'\"")
        if not core:
            continue
        low = core.lower()
        if low in _MANGLISH_FILLERS:
            continue
        stripped = _strip_manglish_suffix(core)
        out.append(stripped)
    return " ".join(out).strip()


# ---------------------------------------------------------------------------
# Read Intent Helpers
# ---------------------------------------------------------------------------
def _extract_class_division(text: str) -> tuple[str | None, str | None]:
    class_name = None
    division = None
    # Match "10th class" / "9th std" before standard "class 10".
    m_ord = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+(?:class|std|grade)\b", text, re.IGNORECASE)
    if m_ord:
        class_name = m_ord.group(1).strip()
        rest = text[m_ord.end():]
        m_div = re.match(r"\s+(?:div(?:ision)?\s+)?([A-Za-z])\b", rest, re.IGNORECASE)
        if m_div:
            division = m_div.group(1).upper()
        return class_name, division
    m_cls = re.search(r"\b(?:class|std|grade)\s+([A-Za-z0-9]+)(?:il)?\b", text, re.IGNORECASE)
    if m_cls:
        class_name = m_cls.group(1).strip()
        rest = text[m_cls.end():]
        m_div_explicit = re.match(r"\s+div(?:ision)?\s+([A-Za-z])\b", rest, re.IGNORECASE)
        if m_div_explicit:
            division = m_div_explicit.group(1).upper()
        else:
            m_div = re.match(r"\s+([A-Za-z])\b(\s+\w+)?", rest)
            if m_div:
                letter = m_div.group(1)
                followed = bool(m_div.group(2))
                # Ignore lowercase articles like "class 10 a book", but accept
                # "class 10 A" and trailing "class 10 a".
                if letter.isupper() or not (letter.lower() in ("a", "i") and followed):
                    division = letter.upper()
    if division is None:
        m_div2 = re.search(r"\bdiv(?:ision)?\s+([A-Za-z])\b", text, re.IGNORECASE)
        if m_div2:
            division = m_div2.group(1).upper()
    return class_name, division


def _extract_threshold(text: str, default: int = DEFAULT_LOW_STOCK) -> int:
    m = re.search(r"\b(?:under|below|less\s+than|at\s+most|<=?)\s*(\d+)\b", text, re.IGNORECASE)
    if m:
        return max(0, int(m.group(1)))
    return default


def _extract_student_code(text: str) -> str | None:
    for tok in re.findall(r"[A-Za-z0-9-]+", text):
        base = _strip_manglish_suffix(tok)
        if _CODE_RE.match(base):
            return base.upper()
        if _CODE_RE.match(tok):
            return tok.upper()
    return None


def _query_issues_filtered(
    overdue_only: bool = False,
    class_name: str | None = None,
    division: str | None = None,
    student_query: str | None = None,
) -> list[dict]:
    today = utils.today_str()
    clauses = ["bi.status = 'ISSUED'"]
    params: list = []

    if overdue_only:
        clauses.append("bi.due_date IS NOT NULL AND TRIM(bi.due_date) != '' AND bi.due_date < ?")
        params.append(today)

    if class_name:
        clauses.append("LOWER(COALESCE(s.class_name, '')) = LOWER(?)")
        params.append(class_name)

    if division:
        clauses.append("UPPER(COALESCE(s.division, '')) = UPPER(?)")
        params.append(division)

    if student_query:
        like = utils.like_pattern(student_query)
        clauses.append(
            "(UPPER(s.student_code) = UPPER(?) OR s.name LIKE ? ESCAPE '\\')"
        )
        params.extend([student_query.strip(), like])

    where = " AND ".join(clauses)
    query = (
        "SELECT bi.id AS issue_id, s.id AS student_id, s.student_code, "
        "s.name AS student_name, s.class_name, s.division, "
        "b.id AS book_id, b.title AS book_title, "
        "bi.issue_date, bi.due_date, bi.status "
        "FROM book_issues bi "
        "JOIN books b ON bi.book_id = b.id "
        "JOIN students s ON bi.student_id = s.id "
        f"WHERE {where} "
        "ORDER BY bi.due_date IS NULL, bi.due_date ASC, bi.id ASC"
    )
    try:
        rows = database.fetch_all(query, tuple(params))
    except database.DatabaseError:
        return []

    result = []
    for r in rows:
        d = dict(r)
        if d.get("division"):
            d["division"] = d["division"].strip().upper()
        d["overdue_days"] = utils.overdue_days(d.get("due_date"), today)
        result.append(d)
    return result


def _scope_label(class_name: str | None, division: str | None, student_code: str | None = None) -> str:
    parts = []
    if student_code:
        parts.append(f"for {student_code}")
    elif class_name:
        cls = f"Class {class_name}"
        if division:
            cls += f" {division}"
        parts.append(f"in {cls}")
    return (" " + " ".join(parts)) if parts else ""


def _handle_overdue_notice(norm_text: str, parsed: tuple | None = None) -> AssistantResponse:
    class_name, division = parsed if parsed is not None else _extract_class_division(norm_text)
    code = _extract_student_code(norm_text)
    rows = _query_issues_filtered(
        overdue_only=True, class_name=class_name, division=division, student_query=code
    )
    scope = _scope_label(class_name, division, code)
    if not rows:
        return AssistantResponse(
            reply=f"No overdue books found{scope}. No reminder notice is needed right now.",
            nav_target=(4, "Open Return Book"),
        )

    school = (utils.get_setting("school_name", "School") or "School").strip()
    library = (utils.get_setting("library_name", "School Library") or "School Library").strip()
    today_disp = utils.format_display_date(utils.today_str())

    lines = [
        f"{school} — {library}",
        f"Overdue Book Reminder ({today_disp})",
        "",
        "Dear Student / Parent,",
        f"The following library book(s){scope} are overdue. Please return them to the library at the earliest:",
        "",
    ]
    for idx, r in enumerate(rows, start=1):
        cls = f"{r.get('class_name') or ''} {r.get('division') or ''}".strip() or "-"
        due = utils.format_display_date(r.get("due_date"))
        lines.append(
            f"{idx}. {r['student_name']} ({r['student_code']}, Class {cls}) — "
            f"\"{r['book_title']}\" | Due: {due} ({r['overdue_days']} day(s) overdue)"
        )
    lines.extend(["", f"Thank you,\n{library}"])

    cols = ["Student", "ID", "Book", "Due Date", "Days"]
    keys = ["student_name", "student_code", "book_title", "due_date", "overdue_days"]
    return AssistantResponse(
        reply=f"Drafted an overdue notice for {len(rows)} record(s){scope}. You can copy it below.",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=cols,
        row_keys=keys,
        copy_text="\n".join(lines),
        export_title="Overdue Notice List",
        export_columns=["Issue ID", "Student ID", "Student Name", "Class", "Book Title", "Issue Date", "Due Date", "Overdue Days"],
        export_rows=[
            {
                "issue_id": r["issue_id"],
                "student_code": r["student_code"],
                "student_name": r["student_name"],
                "class_div": f"{r.get('class_name') or ''} {r.get('division') or ''}".strip(),
                "book_title": r["book_title"],
                "issue_date": r["issue_date"],
                "due_date": r["due_date"],
                "overdue_days": r["overdue_days"],
            }
            for r in rows
        ],
        nav_target=(4, "Open Return Book"),
    )


def _handle_overdue(norm_text: str, parsed: tuple | None = None) -> AssistantResponse:
    class_name, division = parsed if parsed is not None else _extract_class_division(norm_text)
    code = _extract_student_code(norm_text)
    rows = _query_issues_filtered(
        overdue_only=True, class_name=class_name, division=division, student_query=code
    )
    scope = _scope_label(class_name, division, code)
    if not rows:
        return AssistantResponse(
            reply=f"No overdue books found{scope}.",
            nav_target=(4, "Open Return Book"),
        )
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(rows) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Found {len(rows)} overdue book(s){scope}{extra}.",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["ID", "Student", "Book", "Due", "Days"],
        row_keys=["student_code", "student_name", "book_title", "due_date", "overdue_days"],
        export_title="Overdue Books",
        export_columns=["Issue ID", "Student ID", "Student Name", "Class", "Book Title", "Issue Date", "Due Date", "Overdue Days"],
        export_rows=[
            {
                "issue_id": r["issue_id"],
                "student_code": r["student_code"],
                "student_name": r["student_name"],
                "class_div": f"{r.get('class_name') or ''} {r.get('division') or ''}".strip(),
                "book_title": r["book_title"],
                "issue_date": r["issue_date"],
                "due_date": r["due_date"],
                "overdue_days": r["overdue_days"],
            }
            for r in rows
        ],
        nav_target=(4, "Open Return Book"),
        suggestions=[
            ActionChoice(label="Draft Notice", query_override="draft notice for them"),
            ActionChoice(label="Return 1st", query_override="return the first one"),
        ],
    )


def _handle_pending(norm_text: str, parsed: tuple | None = None) -> AssistantResponse:
    class_name, division = parsed if parsed is not None else _extract_class_division(norm_text)
    code = _extract_student_code(norm_text)
    rows = _query_issues_filtered(
        overdue_only=False, class_name=class_name, division=division, student_query=code
    )
    scope = _scope_label(class_name, division, code)
    if not rows:
        return AssistantResponse(
            reply=f"No pending returns found{scope}.",
            nav_target=(4, "Open Return Book"),
        )
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(rows) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Found {len(rows)} pending return(s){scope}{extra}.",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["ID", "Student", "Book", "Due", "Days Late"],
        row_keys=["student_code", "student_name", "book_title", "due_date", "overdue_days"],
        export_title="Pending Returns",
        export_columns=["Issue ID", "Student ID", "Student Name", "Class", "Book Title", "Issue Date", "Due Date", "Overdue Days"],
        export_rows=[
            {
                "issue_id": r["issue_id"],
                "student_code": r["student_code"],
                "student_name": r["student_name"],
                "class_div": f"{r.get('class_name') or ''} {r.get('division') or ''}".strip(),
                "book_title": r["book_title"],
                "issue_date": r["issue_date"],
                "due_date": r["due_date"],
                "overdue_days": r["overdue_days"],
            }
            for r in rows
        ],
        nav_target=(4, "Open Return Book"),
    )


def _handle_student_lookup(
    raw_text: str,
    norm_text: str,
    ctx: ConversationContext | None = None,
) -> AssistantResponse:
    code = _extract_student_code(raw_text)
    target = code
    students = []
    if code:
        students = resolve_students(code, active_only=False, limit=MAX_CHOICES)
    else:
        cleaned = re.sub(
            r"\b(?:what|books|does|has|have|currently|issued|borrowed|pending|"
            r"history|of|for|student|show|find|lookup|check|the|right|now|else)\b",
            " ",
            norm_text,
        )
        raw_target = " ".join(cleaned.split()).strip(" ?.,'\"")
        # Try the unstripped name first so names like Nikhil/Sunil/Vishnu are never mangled.
        target = raw_target
        if raw_target:
            students = resolve_students(raw_target, active_only=False, limit=MAX_CHOICES)
        if not students and raw_target:
            manglish_target = _clean_manglish_entity(raw_target)
            if manglish_target and manglish_target.lower() != raw_target.lower():
                students = resolve_students(manglish_target, active_only=False, limit=MAX_CHOICES)
                if students:
                    target = manglish_target
    if not students:
        return AssistantResponse(
            reply=f"I couldn't find a student matching '{target or raw_text}'.",
            nav_target=(2, "Open Students"),
        )
    if len(students) > 1 and not code:
        return AssistantResponse(
            reply=f"Multiple students match '{target}'. Please pick one:",
            choices=[
                ActionChoice(
                    label=f"{s['name']} ({s['student_code']} · {s.get('class_name') or '-'} {s.get('division') or ''})".strip(),
                    query_override=f"what books does {s['student_code']} have",
                )
                for s in students[:MAX_CHOICES]
            ],
        )

    st = students[0]
    if ctx is not None:
        ctx.last_student = st
    history = student_service.get_student_history(st["id"])
    active = [h for h in history if h.get("status") == "ISSUED"]
    norm_tokens = set(norm_text.split())
    show_rows = active if (norm_tokens & {"have", "has", "pending"}) else history
    cls = f"{st.get('class_name') or '-'} {st.get('division') or ''}".strip()
    reply = (
        f"{st['name']} ({st['student_code']}) · Class {cls} · Status: {st['status']}\n"
        f"Currently issued: {len(active)} book(s) | Total history: {len(history)} record(s)."
    )
    return AssistantResponse(
        reply=reply,
        rows=show_rows[:MAX_PREVIEW_ROWS],
        columns=["Book", "Issued", "Due", "Returned", "Status"],
        row_keys=["book_title", "issue_date", "due_date", "return_date", "status"],
        export_title=f"History - {st['student_code']}",
        export_columns=["Issue ID", "Book Title", "Issue Date", "Due Date", "Return Date", "Status", "Remarks"],
        export_rows=[
            {
                "issue_id": h.get("issue_id"),
                "book_title": h.get("book_title"),
                "issue_date": h.get("issue_date"),
                "due_date": h.get("due_date"),
                "return_date": h.get("return_date"),
                "status": h.get("status"),
                "remarks": h.get("remarks"),
            }
            for h in show_rows
        ],
        nav_target=(2, "Open Students"),
    )


def _handle_stock(out_of_stock: bool, norm_text: str) -> AssistantResponse:
    threshold = 0 if out_of_stock else _extract_threshold(norm_text, DEFAULT_LOW_STOCK)
    try:
        rows = database.fetch_all(
            "SELECT id, title, author, category, total_quantity, available_quantity, stock_no "
            "FROM books WHERE status = 'ACTIVE' AND available_quantity <= ? "
            "ORDER BY available_quantity ASC, title ASC",
            (threshold,),
        )
    except database.DatabaseError:
        rows = []
    items = [dict(r) for r in rows]
    label = "out-of-stock" if out_of_stock else f"low-stock (<= {threshold} available)"
    if not items:
        return AssistantResponse(
            reply=f"No {label} books found.",
            nav_target=(1, "Open Books"),
        )
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(items) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Found {len(items)} {label} book(s){extra}.",
        rows=items[:MAX_PREVIEW_ROWS],
        columns=["Title", "Category", "Total", "Avail", "Stock No"],
        row_keys=["title", "category", "total_quantity", "available_quantity", "stock_no"],
        export_title="Out of Stock Books" if out_of_stock else f"Low Stock Books (<= {threshold})",
        export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty", "Stock No"],
        export_rows=items,
        nav_target=(1, "Open Books"),
    )


def _handle_summary() -> AssistantResponse:
    try:
        s = report_service.dashboard_summary()
    except ServiceError:
        s = {
            "total_books": 0, "available_books": 0, "issued_books": 0,
            "total_students": 0, "pending_returns": 0, "overdue_books": 0,
        }
    today = utils.today_str()
    week_ago = (datetime.now().date() - timedelta(days=7)).strftime(utils.DATE_FORMAT)
    try:
        today_issued = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE issue_date = ?", (today,), default=0
        ))
        today_returned = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE status = 'RETURNED' AND return_date = ?",
            (today,), default=0,
        ))
        week_issued = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE issue_date >= ?", (week_ago,), default=0
        ))
        week_returned = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE status = 'RETURNED' AND return_date >= ?",
            (week_ago,), default=0,
        ))
    except database.DatabaseError:
        today_issued = today_returned = week_issued = week_returned = 0

    reply = (
        f"Library Summary ({utils.format_display_date(today)})\n"
        f"• Total Books: {s['total_books']} ({s['available_books']} available, {s['issued_books']} issued)\n"
        f"• Active Students: {s['total_students']}\n"
        f"• Overdue Books: {s['overdue_books']}\n"
        f"• Today: {today_issued} issued, {today_returned} returned\n"
        f"• Last 7 Days: {week_issued} issued, {week_returned} returned"
    )
    return AssistantResponse(
        reply=reply,
        nav_target=(0, "Open Dashboard"),
        suggestions=[
            ActionChoice(label="Library Health", query_override="library health"),
            ActionChoice(label="Overdue Books", query_override="overdue books"),
            ActionChoice(label="Class Comparison", query_override="class comparison"),
        ],
    )


def _handle_most_issued() -> AssistantResponse:
    try:
        cols, rows = report_service.report_most_issued_books()
    except ServiceError:
        cols, rows = [], []
    if not rows:
        return AssistantResponse(reply="No books found in the library yet.", nav_target=(5, "Open Reports"))
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(rows) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Top most issued books{extra}:",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Issued"],
        row_keys=["title", "author", "category", "issue_count"],
        export_title="Most Issued Books",
        export_columns=cols,
        export_rows=rows,
        nav_target=(5, "Open Reports"),
    )


def _handle_recommendations(raw_text: str, norm_text: str) -> AssistantResponse:
    cleaned = re.sub(
        r"\b(?:recommend|recommendations|suggest|similar|books|book|like|for|about|please|me)\b",
        " ",
        norm_text,
    )
    target = " ".join(cleaned.split()).strip(" ?.,'\"")
    if not target:
        return AssistantResponse(
            reply="Tell me a book title or topic, e.g. 'recommend books like Mathematics'."
        )

    matches = resolve_books(target, active_only=False, available_only=False, limit=3)
    if not matches:
        return AssistantResponse(
            reply=f"I couldn't find a book matching '{target}' to base recommendations on.",
            nav_target=(1, "Open Books"),
        )
    seed = matches[0]
    recs: list[dict] = []
    seen_ids = {seed["id"]}

    # 1) Pure SQL co-borrowing self-join.
    try:
        co_rows = database.fetch_all(
            "SELECT b.id, b.title, b.author, b.category, b.available_quantity, "
            "COUNT(*) AS score "
            "FROM book_issues bi1 "
            "JOIN book_issues bi2 ON bi1.student_id = bi2.student_id AND bi2.book_id != bi1.book_id "
            "JOIN books b ON b.id = bi2.book_id "
            "WHERE bi1.book_id = ? AND b.status = 'ACTIVE' AND b.available_quantity > 0 "
            "GROUP BY b.id ORDER BY score DESC, b.title ASC LIMIT ?",
            (seed["id"], MAX_PREVIEW_ROWS),
        )
        for r in co_rows:
            d = dict(r)
            recs.append(d)
            seen_ids.add(d["id"])
    except database.DatabaseError:
        pass

    # 2) Fallback: same category or author when issue history is sparse.
    seed_category = (seed.get("category") or "").strip()
    seed_author = (seed.get("author") or "").strip()
    if len(recs) < 5 and (seed_category or seed_author):
        fb_clauses = ["status = 'ACTIVE'", "available_quantity > 0", "id != ?"]
        fb_params: list = [seed["id"]]
        match_parts = []
        if seed_category:
            match_parts.append("LOWER(COALESCE(category, '')) = LOWER(?)")
            fb_params.append(seed_category)
        if seed_author:
            match_parts.append("LOWER(COALESCE(author, '')) = LOWER(?)")
            fb_params.append(seed_author)
        fb_clauses.append("(" + " OR ".join(match_parts) + ")")
        fb_params.append(MAX_PREVIEW_ROWS)
        try:
            fallback = database.fetch_all(
                "SELECT id, title, author, category, available_quantity, 0 AS score "
                f"FROM books WHERE {' AND '.join(fb_clauses)} "
                "ORDER BY title ASC LIMIT ?",
                tuple(fb_params),
            )
            for r in fallback:
                d = dict(r)
                if d["id"] not in seen_ids:
                    recs.append(d)
                    seen_ids.add(d["id"])
        except database.DatabaseError:
            pass

    if not recs:
        return AssistantResponse(
            reply=f"No available recommendations found for \"{seed['title']}\" yet.",
            nav_target=(1, "Open Books"),
        )
    return AssistantResponse(
        reply=f"Available books recommended for readers of \"{seed['title']}\":",
        rows=recs[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Avail"],
        row_keys=["title", "author", "category", "available_quantity"],
        export_title=f"Recommendations - {seed['title']}",
        export_columns=["ID", "Title", "Author", "Category", "Available Qty"],
        export_rows=[
            {
                "id": r.get("id"),
                "title": r.get("title"),
                "author": r.get("author"),
                "category": r.get("category"),
                "available_quantity": r.get("available_quantity"),
            }
            for r in recs
        ],
        nav_target=(1, "Open Books"),
    )


def _handle_help(norm_text: str) -> AssistantResponse:
    if "excel" in norm_text or "import" in norm_text or "export" in norm_text:
        return AssistantResponse(
            reply=(
                "Excel Import / Export:\n"
                "• Books Management → Import from Excel / Export to Excel\n"
                "• Student Management → Import from Excel / Export to Excel\n"
                "• Reports → generate any report, then click Export to Excel\n"
                "• Sample files are supported (.xlsx / .xlsm)."
            ),
            nav_target=(1, "Open Books"),
        )
    if "backup" in norm_text or "restore" in norm_text:
        return AssistantResponse(
            reply=(
                "Backups & Restore:\n"
                "• Open Settings → Backup & Restore to create a SQLite backup, "
                "export a full Excel backup, or restore from a saved .db file.\n"
                "• Daily auto-backup on exit can also be configured in Settings."
            ),
            nav_target=(6, "Open Settings"),
        )
    if "promote" in norm_text or "promotion" in norm_text or "rollover" in norm_text:
        return AssistantResponse(
            reply=(
                "Year-End Class Promotion:\n"
                "• Open Student Management → Year-End Promotion.\n"
                "• Review each class mapping (Promote / Graduate / Skip); "
                "a safety backup is created automatically before changes apply."
            ),
            nav_target=(2, "Open Students"),
        )
    return AssistantResponse(
        reply=(
            "Library Assistant (100% offline) — try:\n"
            "• overdue books / overdue books class 10\n"
            "• draft overdue notice for class 10\n"
            "• pending returns / today summary / low stock books\n"
            "• what books does STU001 have\n"
            "• recommend books like Mathematics\n"
            "• issue Mathematics to STU001\n"
            "• return STU001 book\n"
            "• add book / add student\n"
            "Shortcut: Ctrl+K toggles this drawer; Esc closes it."
        )
    )


# ---------------------------------------------------------------------------
# Write Intent Staging (NEVER mutates the database)
# ---------------------------------------------------------------------------
def _make_issue_action(student: dict, book: dict) -> PendingAction:
    due_days = utils.get_int_setting("default_due_days", 7, 1, 365)
    today = datetime.now().date()
    issue_date = today.strftime(utils.DATE_FORMAT)
    due_date = (today + timedelta(days=due_days)).strftime(utils.DATE_FORMAT)
    student_label = f"{student['name']} ({student['student_code']})"
    book_label = f"{book['title']} (avail: {book.get('available_quantity', 0)})"
    return PendingAction(
        kind="issue",
        summary=f"Issue \"{book['title']}\" to {student_label}",
        fields={
            "student_id": student["id"],
            "student_label": student_label,
            "book_id": book["id"],
            "book_label": book_label,
            "issue_date": issue_date,
            "due_date": due_date,
            "remarks": "",
        },
    )


def _make_return_action(rec: dict) -> PendingAction:
    student_label = f"{rec['student_name']} ({rec['student_code']})"
    book_label = rec["book_title"]
    return PendingAction(
        kind="return",
        summary=f"Return \"{book_label}\" from {student_label}",
        fields={
            "issue_id": rec["issue_id"],
            "student_label": student_label,
            "book_label": book_label,
            "issue_date": rec.get("issue_date") or "",
            "due_date": rec.get("due_date") or "",
            "overdue_days": rec.get("overdue_days", 0),
            "return_date": utils.today_str(),
            "remarks": "",
        },
    )


def _strip_leading_tokens(raw_text: str, count: int) -> str:
    tokens = raw_text.strip().split()
    return " ".join(tokens[count:]).strip()


def _handle_issue_intent(raw_text: str) -> AssistantResponse:
    body = _strip_leading_tokens(raw_text, 1)
    m = re.match(
        r"^(.+)\s+(?:to|for)\s+(.+?)\s*$",
        body,
        re.IGNORECASE,
    )
    book_part = student_part = ""
    if m:
        book_part = m.group(1).strip().strip("'\"")
        student_part = m.group(2).strip().strip("'\"")
    else:
        # Handle reversed: "give STU001 Mathematics"
        m_rev = re.match(
            r"^([A-Za-z]{2,}\d+|[A-Za-z]+-\d+)\s+(.+?)\s*$",
            body,
            re.IGNORECASE,
        )
        if m_rev:
            student_part = m_rev.group(1).strip()
            book_part = m_rev.group(2).strip().strip("'\"")
        else:
            return AssistantResponse(
                reply=(
                    "To issue a book, tell me the book and student, e.g.\n"
                    "• issue Mathematics to STU001"
                ),
                nav_target=(3, "Open Issue Book"),
            )

    students = resolve_students(student_part, active_only=True, limit=MAX_CHOICES)
    if not students:
        return AssistantResponse(
            reply=f"I couldn't find an active student matching '{student_part}'.",
            nav_target=(2, "Open Students"),
        )
    if len(students) > 1:
        return AssistantResponse(
            reply=f"Multiple students match '{student_part}'. Which student?",
            choices=[
                ActionChoice(
                    label=f"{s['name']} ({s['student_code']} · {s.get('class_name') or '-'} {s.get('division') or ''})".strip(),
                    query_override=f"issue {book_part} to {s['student_code']}",
                )
                for s in students[:MAX_CHOICES]
            ],
        )

    student = students[0]
    books = resolve_books(book_part, active_only=True, available_only=True, limit=MAX_CHOICES)
    if not books:
        any_books = resolve_books(book_part, active_only=True, available_only=False, limit=1)
        if any_books:
            return AssistantResponse(
                reply=f"\"{any_books[0]['title']}\" has 0 available copies right now.",
                nav_target=(1, "Open Books"),
            )
        return AssistantResponse(
            reply=f"I couldn't find an available book matching '{book_part}'.",
            nav_target=(1, "Open Books"),
        )
    if len(books) > 1:
        return AssistantResponse(
            reply=f"Multiple available books match '{book_part}' for {student['name']}. Which book?",
            choices=[
                ActionChoice(
                    label=f"{b['title']} ({b.get('author') or '-'} · {b.get('available_quantity', 0)} avail)",
                    resolved_action=_make_issue_action(student, b),
                )
                for b in books[:MAX_CHOICES]
            ],
        )

    action = _make_issue_action(student, books[0])
    return AssistantResponse(
        reply="Please confirm issuing this book:",
        pending_action=action,
    )


def _handle_return_intent(raw_text: str) -> AssistantResponse:
    body_all = _strip_leading_tokens(raw_text, 1)
    m_from = re.match(
        r"^(.+)\s+from\s+(.+?)\s*$",
        body_all,
        re.IGNORECASE,
    )
    student_query = ""
    book_query = ""
    if m_from:
        book_query = re.sub(r"\bbooks?\b", "", m_from.group(1), flags=re.IGNORECASE).strip(" '\"?.")
        student_query = m_from.group(2).strip(" '\"?.")
    else:
        body = re.sub(
            r"'s\b|\b(?:books?|his|her|their|the|my|this|that)\b",
            " ",
            body_all,
            flags=re.IGNORECASE,
        ).strip(" '\"?.")
        body = " ".join(body.split())
        code = _extract_student_code(body)
        if code:
            student_query = code
            rest = re.sub(re.escape(code), "", body, flags=re.IGNORECASE).strip(" '\"?.")
            book_query = rest
        else:
            student_query = body

    if not student_query and not book_query:
        return AssistantResponse(
            reply="Tell me the student ID/name or book title to return, e.g. 'return STU001 book'.",
            nav_target=(4, "Open Return Book"),
        )

    active_rows = _query_issues_filtered(overdue_only=False)
    matches = []
    sq = student_query.lower()
    bq = book_query.lower()
    for rec in active_rows:
        s_ok = True
        b_ok = True
        if sq:
            s_ok = (
                sq == (rec.get("student_code") or "").lower()
                or sq in (rec.get("student_name") or "").lower()
                or _fuzzy_score(sq, rec.get("student_name") or "") >= 0.72
            )
        if bq:
            b_ok = (
                bq in (rec.get("book_title") or "").lower()
                or _fuzzy_score(bq, rec.get("book_title") or "") >= 0.65
            )
        if s_ok and b_ok:
            matches.append(rec)

    # If treating body as student didn't match, try matching as a book title.
    if not matches and student_query and not book_query:
        for rec in active_rows:
            if (
                sq in (rec.get("book_title") or "").lower()
                or _fuzzy_score(sq, rec.get("book_title") or "") >= 0.65
            ):
                matches.append(rec)

    if not matches:
        return AssistantResponse(
            reply=f"No active issued book found matching '{raw_text}'.",
            nav_target=(4, "Open Return Book"),
        )
    if len(matches) > 1:
        return AssistantResponse(
            reply=f"Found {len(matches)} active issued book(s). Pick the one to return:",
            choices=[
                ActionChoice(
                    label=f"{r['book_title']} — {r['student_name']} ({r['student_code']})",
                    resolved_action=_make_return_action(r),
                )
                for r in matches[:MAX_CHOICES]
            ],
        )

    return AssistantResponse(
        reply="Please confirm returning this book:",
        pending_action=_make_return_action(matches[0]),
    )


def _handle_add_book_intent(raw_text: str, prefix_tokens: int = 2) -> AssistantResponse:
    m_cmd = re.match(
        r"^\s*(?:please\s+)?(?:add|create|insert|register)\s+(?:a\s+)?(?:new\s+)?books?\b\s*",
        raw_text or "",
        re.IGNORECASE,
    )
    if m_cmd:
        body = (raw_text or "")[m_cmd.end():].strip()
    else:
        body = _strip_leading_tokens(raw_text, prefix_tokens)

    fields = {
        "title": "",
        "author": "",
        "category": "",
        "total_quantity": 1,
        "price": 0.0,
        "stock_no": "",
    }
    if body:
        # Extract key/value markers cleanly from right to left using positions.
        marker_re = re.compile(
            r"\b(?:by|author|category|cat|qty|quantity|copies|price|stock\s+no|stock)\b",
            re.IGNORECASE,
        )
        matches = list(marker_re.finditer(body))
        if matches:
            fields["title"] = body[:matches[0].start()].strip(" ,;:'\"")
            for idx, m in enumerate(matches):
                key = m.group(0).lower().strip()
                start = m.end()
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
                val = body[start:end].strip(" ,;:'\"")
                if key in ("by", "author"):
                    fields["author"] = val
                elif key in ("category", "cat"):
                    fields["category"] = val
                elif key in ("qty", "quantity", "copies"):
                    num_m = re.search(r"-?\d+", val)
                    if num_m:
                        fields["total_quantity"] = int(num_m.group(0))
                elif key == "price":
                    num_m = re.search(r"-?\d+(?:\.\d+)?", val)
                    if num_m:
                        fields["price"] = float(num_m.group(0))
                elif key in ("stock", "stock no"):
                    fields["stock_no"] = val
        else:
            fields["title"] = body.strip(" ,;:'\"")

    summary = f"Add book: {fields['title']}" if fields["title"] else "Quick Add New Book"
    return AssistantResponse(
        reply="Review or edit the book details below, then click Confirm.",
        pending_action=PendingAction(kind="add_book", summary=summary, fields=fields),
    )


def _handle_add_student_intent(raw_text: str, prefix_tokens: int = 2) -> AssistantResponse:
    m_cmd = re.match(
        r"^\s*(?:please\s+)?(?:add|create|insert|register)\s+(?:a\s+)?(?:new\s+)?students?\b\s*",
        raw_text or "",
        re.IGNORECASE,
    )
    if m_cmd:
        body = (raw_text or "")[m_cmd.end():].strip()
    else:
        body = _strip_leading_tokens(raw_text, prefix_tokens)

    fields = {
        "student_code": "",
        "name": "",
        "class_name": "",
        "division": "",
    }
    if body:
        m_cls = re.search(r"\b(?:class|std|grade)\s+([A-Za-z0-9]+)(?:\s+(?:div(?:ision)?\s+)?([A-Za-z]))?\b", body, re.IGNORECASE)
        if m_cls:
            fields["class_name"] = m_cls.group(1).strip()
            if m_cls.group(2):
                fields["division"] = m_cls.group(2).strip().upper()
            body = (body[:m_cls.start()] + " " + body[m_cls.end():]).strip()

        if not fields["division"]:
            m_div = re.search(r"\bdiv(?:ision)?\s+([A-Za-z])\b", body, re.IGNORECASE)
            if m_div:
                fields["division"] = m_div.group(1).strip().upper()
                body = (body[:m_div.start()] + " " + body[m_div.end():]).strip()

        tokens = body.split()
        if tokens and _CODE_RE.match(tokens[0]):
            fields["student_code"] = tokens[0].upper()
            fields["name"] = " ".join(tokens[1:]).strip(" ,;:'\"")
        else:
            fields["name"] = " ".join(tokens).strip(" ,;:'\"")

    summary = (
        f"Add student: {fields['name']} ({fields['student_code']})"
        if fields["name"] and fields["student_code"]
        else f"Add student: {fields['name']}" if fields["name"]
        else "Quick Add New Student"
    )
    return AssistantResponse(
        reply="Review or edit the student details below, then click Confirm.",
        pending_action=PendingAction(kind="add_student", summary=summary, fields=fields),
    )


def execute_action(action: PendingAction) -> AssistantResponse:
    """Execute a confirmed ``PendingAction`` through the existing service layer."""
    if action is None:
        return AssistantResponse(reply="No action to execute.", ok=False)

    f = action.fields or {}
    try:
        if action.kind == "issue":
            issue_id = issue_service.issue_book(
                student_id=f.get("student_id"),
                book_id=f.get("book_id"),
                issue_date=str(f.get("issue_date") or utils.today_str()).strip(),
                due_date=str(f.get("due_date") or "").strip() or None,
                remarks=str(f.get("remarks") or ""),
            )
            return AssistantResponse(
                reply=f"Issued successfully (Issue ID #{issue_id}).",
                ok=True,
            )

        if action.kind == "return":
            remarks_raw = str(f.get("remarks") or "").strip()
            issue_service.return_book(
                issue_id=f.get("issue_id"),
                return_date=str(f.get("return_date") or utils.today_str()).strip(),
                remarks=remarks_raw or None,
            )
            return AssistantResponse(
                reply=f"Book returned successfully (Issue ID #{f.get('issue_id')}).",
                ok=True,
            )

        if action.kind == "add_book":
            book_id = book_service.add_book({
                "title": str(f.get("title") or "").strip(),
                "author": str(f.get("author") or "").strip(),
                "category": str(f.get("category") or "").strip(),
                "total_quantity": f.get("total_quantity", 1),
                "price": f.get("price", 0.0),
                "stock_no": str(f.get("stock_no") or "").strip(),
            })
            return AssistantResponse(
                reply=f"Added book \"{f.get('title', '').strip()}\" (ID #{book_id}).",
                ok=True,
            )

        if action.kind == "add_student":
            student_id = student_service.add_student({
                "student_code": str(f.get("student_code") or "").strip().upper(),
                "name": str(f.get("name") or "").strip(),
                "class_name": str(f.get("class_name") or "").strip(),
                "division": str(f.get("division") or "").strip().upper(),
            })
            return AssistantResponse(
                reply=f"Added student \"{f.get('name', '').strip()}\" ({str(f.get('student_code') or '').strip().upper()}, ID #{student_id}).",
                ok=True,
            )

        return AssistantResponse(reply=f"Unsupported action type: {action.kind}", ok=False)
    except ServiceError as exc:
        return AssistantResponse(reply=str(exc), ok=False)
    except (ValueError, TypeError) as exc:
        return AssistantResponse(reply=f"Invalid input: {exc}", ok=False)


# ---------------------------------------------------------------------------
# Conversational Brain Helpers (Memory, Greetings, Direct Answers, Universal Lookup)
# ---------------------------------------------------------------------------
_ORDINALS = {
    "first": 0, "1st": 0, "one": 0,
    "second": 1, "2nd": 1,
    "third": 2, "3rd": 2,
    "fourth": 3, "4th": 3,
    "fifth": 4, "5th": 4,
}


def _extract_ordinal_index(text: str) -> int | None:
    m_hash = re.search(r"#(\d+)\b", text)
    if m_hash:
        idx = int(m_hash.group(1)) - 1
        return idx if idx >= 0 else None
    m_word = re.search(
        r"\b(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)(?:\s+one)?\b",
        text,
        re.IGNORECASE,
    )
    if m_word:
        return _ORDINALS.get(m_word.group(1).lower())
    return None


def _resolve_context_references(raw: str, ctx: ConversationContext) -> str:
    """Expand pronouns like 'to him'/'his book'/'issue it' using context.

    Only reference slots are replaced so titles such as "Her Story" or "IT"
    stay intact, and replacements are literal (titles may contain backslashes).
    """
    text = raw
    if ctx.last_student and ctx.last_student.get("student_code"):
        code = ctx.last_student["student_code"]
        text = re.sub(r"\b(?:this|that)\s+student\b", lambda _: code, text, flags=re.IGNORECASE)
        text = re.sub(r"\b(?:his|her)\s+book\b", lambda _: f"{code} book", text, flags=re.IGNORECASE)
        text = re.sub(
            r"\b(to|for|with)\s+(?:him|her)\b",
            lambda m: f"{m.group(1)} {code}", text, flags=re.IGNORECASE,
        )
        text = re.sub(
            r"\b(?:he|she)\s+(?=(?:has|have|is|was|borrowed|took|wants?|needs?|returned|returning)\b)",
            lambda _: f"{code} ", text, flags=re.IGNORECASE,
        )
    if ctx.last_book and ctx.last_book.get("title"):
        title = ctx.last_book["title"]
        text = re.sub(r"\b(?:this|that)\s+book\b", lambda _: title, text, flags=re.IGNORECASE)
        text = re.sub(
            r"\b((?i:issue|lend|give)\s+)it\b",
            lambda m: m.group(1) + title, text,
        )
    return text


def _handle_greeting() -> AssistantResponse:
    try:
        s = report_service.dashboard_summary()
        pulse = (
            f"Right now the library has {s['total_books']} books "
            f"({s['available_books']} available), {s['total_students']} active students, "
            f"and {s['overdue_books']} overdue book(s)."
        )
    except ServiceError:
        pulse = "Ready to help with your library."
    return AssistantResponse(
        reply=(
            f"Hi! {pulse}\n"
            "Ask me anything in plain English or Manglish — e.g. 'who hasn't returned books?', "
            "'10th class overdue ethra und', 'rahulinu mathematics kodukku', or just type a name/ID."
        ),
        suggestions=[
            ActionChoice(label="Library Health", query_override="library health"),
            ActionChoice(label="Overdue Books", query_override="overdue books"),
            ActionChoice(label="Top Readers", query_override="top readers"),
        ],
    )


def _handle_thanks() -> AssistantResponse:
    return AssistantResponse(
        reply="You're welcome! Let me know if you need anything else."
    )


def _handle_capabilities() -> AssistantResponse:
    return AssistantResponse(
        reply=(
            "I'm your offline Smart Library Assistant (works with zero internet!). I can:\n"
            "• Look up any student, book, or stock number (just type 'Rahul', 'STU001', or 'STK-001')\n"
            "• Answer availability, price, 'who has <book>', 'books issued today', 'due tomorrow'\n"
            "• Filter overdue/pending books, draft copyable notices, & remember follow-ups ('only class 10', 'issue it to him')\n"
            "• Show class student lists, top readers, categories, price filters & recommendations\n"
            "• Stage Issue, Return, Quick Add Book, and Quick Add Student with confirmation cards."
        )
    )


def _handle_book_fact(raw_text: str, norm_text: str, kind: str, ctx: ConversationContext) -> AssistantResponse:
    cleaned = re.sub(
        r"\b(?:is|are|do|we|have|has|any|how|many|much|does|cost|price|of|copies|copy|"
        r"available|availability|left|in|stock|number|no|code|the|a|an|for|about|please|ethra|aano|undo|und|vila|rate|roopa)\b",
        " ",
        norm_text,
    )
    raw_term = " ".join(cleaned.split()).strip(" ?.,'\"")
    term = raw_term
    if not raw_term and ctx.last_book:
        books = [ctx.last_book]
    else:
        books = resolve_books(raw_term, active_only=False, available_only=False, limit=MAX_CHOICES)
        if not books and raw_term:
            manglish_term = _clean_manglish_entity(raw_term)
            if manglish_term and manglish_term.lower() != raw_term.lower():
                books = resolve_books(
                    manglish_term, active_only=False, available_only=False, limit=MAX_CHOICES
                )
                if books:
                    term = manglish_term

    if not books:
        return AssistantResponse(
            reply=f"I couldn't find a book matching '{term or raw_text}'.",
            nav_target=(1, "Open Books"),
        )
    b = books[0]
    ctx.last_book = b
    ctx.last_intent = "book_fact"
    ctx.last_rows = books
    ctx.last_row_kind = "book"

    avail = int(b.get("available_quantity") or 0)
    total = int(b.get("total_quantity") or 0)
    price = float(b.get("price") or 0.0)
    stock_no = b.get("stock_no") or "N/A"
    if kind == "price":
        reply = f"\"{b['title']}\" costs ₹{price:.2f} (Stock No: {stock_no}, {avail} of {total} available)."
    elif kind == "stock_no":
        reply = f"\"{b['title']}\" has Stock No: {stock_no} ({avail} of {total} available, ₹{price:.2f})."
    else:
        yes_no = "Yes" if avail > 0 else "No"
        reply = (
            f"{yes_no} — \"{b['title']}\" has {avail} of {total} copies available"
            f" (Stock No: {stock_no}, ₹{price:.2f})."
        )
    return AssistantResponse(
        reply=reply,
        rows=books[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Avail", "Total", "Price"],
        row_keys=["title", "author", "available_quantity", "total_quantity", "price"],
        nav_target=(1, "Open Books"),
    )


def _handle_who_has_book(raw_text: str, norm_text: str, ctx: ConversationContext) -> AssistantResponse:
    cleaned = re.sub(
        r"\b(?:who|has|have|borrowed|took|currently|holds|holding|is|reading|right|now|the|book|copies|of)\b",
        " ",
        norm_text,
    )
    term = " ".join(cleaned.split()).strip(" ?.,'\"")
    if not term and ctx.last_book:
        term = ctx.last_book["title"]
    books = resolve_books(term, active_only=False, available_only=False, limit=3)
    if not books:
        return AssistantResponse(
            reply=f"I couldn't find a book matching '{term}'.",
            nav_target=(1, "Open Books"),
        )
    book = books[0]
    ctx.last_book = book
    ctx.last_intent = "who_has_book"
    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
                "s.class_name, s.division, b.title AS book_title, bi.issue_date, bi.due_date "
                "FROM book_issues bi "
                "JOIN students s ON s.id = bi.student_id "
                "JOIN books b ON b.id = bi.book_id "
                "WHERE bi.book_id = ? AND bi.status = 'ISSUED' "
                "ORDER BY bi.due_date ASC, bi.id ASC",
                (book["id"],),
            )
        ]
    except database.DatabaseError:
        rows = []
    today = utils.today_str()
    for r in rows:
        r["overdue_days"] = utils.overdue_days(r.get("due_date"), today)
    ctx.last_rows = rows
    ctx.last_row_kind = "issue"
    if not rows:
        return AssistantResponse(
            reply=f"Nobody currently has \"{book['title']}\" issued ({book.get('available_quantity', 0)} available).",
            nav_target=(1, "Open Books"),
        )
    names = ", ".join(f"{r['student_name']} ({r['student_code']})" for r in rows[:5])
    return AssistantResponse(
        reply=f"{len(rows)} student(s) currently have \"{book['title']}\": {names}.",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["ID", "Student", "Class", "Due", "Days Late"],
        row_keys=["student_code", "student_name", "class_name", "due_date", "overdue_days"],
        nav_target=(4, "Open Return Book"),
    )


def _handle_date_circulation(norm_text: str, ctx: ConversationContext) -> AssistantResponse | None:
    today = datetime.now().date()
    today_s = today.strftime(utils.DATE_FORMAT)
    yesterday_s = (today - timedelta(days=1)).strftime(utils.DATE_FORMAT)
    tomorrow_s = (today + timedelta(days=1)).strftime(utils.DATE_FORMAT)
    week_ago_s = (today - timedelta(days=7)).strftime(utils.DATE_FORMAT)
    week_ahead_s = (today + timedelta(days=7)).strftime(utils.DATE_FORMAT)
    month_ago_s = (today - timedelta(days=30)).strftime(utils.DATE_FORMAT)

    label = sql = None
    params: tuple = ()

    if re.search(r"\bdue\s+tomorrow\b|\bnale\b.*\bdue\b|\bdue\b.*\bnale\b|\bnale\s+thirichu\s+tharenda\b", norm_text):
        label = "due tomorrow"
        sql = "bi.status = 'ISSUED' AND bi.due_date = ?"
        params = (tomorrow_s,)
    elif re.search(r"\bdue\s+today\b|\b(?:innu|innathe)\b.*\bdue\b|\binnu\s+thirichu\s+tharenda\b", norm_text):
        label = "due today"
        sql = "bi.status = 'ISSUED' AND bi.due_date = ?"
        params = (today_s,)
    elif re.search(r"\bdue\s+(?:this\s+week|soon|next\s+7\s+days)\b|\bee\s+aazhcha\b.*\bdue\b", norm_text):
        label = "due this week"
        sql = "bi.status = 'ISSUED' AND bi.due_date >= ? AND bi.due_date <= ?"
        params = (today_s, week_ahead_s)
    elif re.search(r"\breturned(?:\s+\w+)?\s+yesterday\b|\binnale\s+thirichu\s+thanna\b", norm_text):
        label = "returned yesterday"
        sql = "bi.status = 'RETURNED' AND bi.return_date = ?"
        params = (yesterday_s,)
    elif re.search(r"\breturned(?:\s+\w+)?\s+today\b|\binnu\s+thirichu\s+thanna\b", norm_text):
        label = "returned today"
        sql = "bi.status = 'RETURNED' AND bi.return_date = ?"
        params = (today_s,)
    elif re.search(r"\breturned\s+this\s+week\b|\bee\s+aazhcha\s+thirichu\s+thanna\b", norm_text):
        label = "returned this week"
        sql = "bi.status = 'RETURNED' AND bi.return_date >= ? AND bi.return_date <= ?"
        params = (week_ago_s, today_s)
    elif re.search(r"\bissued\s+yesterday\b|\binnale\s+(?:edutha|kodutha)\b", norm_text):
        label = "issued yesterday"
        sql = "bi.issue_date = ?"
        params = (yesterday_s,)
    elif re.search(r"\bissued\s+today\b|\binnu\s+(?:edutha|kodutha)\b", norm_text):
        label = "issued today"
        sql = "bi.issue_date = ?"
        params = (today_s,)
    elif re.search(r"\bissued\s+this\s+week\b|\bee\s+aazhcha\s+(?:edutha|kodutha)\b", norm_text):
        label = "issued this week"
        sql = "bi.issue_date >= ? AND bi.issue_date <= ?"
        params = (week_ago_s, today_s)
    elif re.search(r"\bissued\s+this\s+month\b|\bee\s+masam\s+(?:edutha|kodutha)\b", norm_text):
        label = "issued this month"
        sql = "bi.issue_date >= ? AND bi.issue_date <= ?"
        params = (month_ago_s, today_s)

    if sql is None:
        return None

    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT bi.id AS issue_id, s.student_code, s.name AS student_name, "
                "b.title AS book_title, bi.issue_date, bi.due_date, bi.return_date, bi.status "
                "FROM book_issues bi "
                "JOIN students s ON s.id = bi.student_id "
                "JOIN books b ON b.id = bi.book_id "
                f"WHERE {sql} ORDER BY bi.id DESC",
                params,
            )
        ]
    except database.DatabaseError:
        rows = []

    ctx.last_intent = "date_circulation"
    ctx.last_rows = rows
    ctx.last_row_kind = "issue"
    if not rows:
        return AssistantResponse(reply=f"No books {label}.", nav_target=(5, "Open Reports"))
    return AssistantResponse(
        reply=f"Found {len(rows)} book(s) {label}:",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["ID", "Student", "Book", "Due", "Status"],
        row_keys=["student_code", "student_name", "book_title", "due_date", "status"],
        export_title=f"Books {label.title()}",
        export_columns=["Issue ID", "Student ID", "Student Name", "Book Title", "Issue Date", "Due Date", "Return Date", "Status"],
        export_rows=rows,
        nav_target=(4 if "due" in label else 5, "Open Return Book" if "due" in label else "Open Reports"),
    )


def _handle_student_list(raw_text: str, norm_text: str, ctx: ConversationContext) -> AssistantResponse:
    class_name, division = _extract_class_division(raw_text)
    inactive = "inactive" in norm_text
    status = config.STATUS_INACTIVE if inactive else config.STATUS_ACTIVE
    students = student_service.get_students(
        status=status, class_name=class_name, division=division
    )
    ctx.last_intent = "students"
    ctx.last_class = class_name
    ctx.last_division = division
    ctx.last_rows = students
    ctx.last_row_kind = "student"

    scope = _scope_label(class_name, division)
    kind_lbl = "inactive" if inactive else "active"
    if not students:
        return AssistantResponse(
            reply=f"No {kind_lbl} students found{scope}.",
            nav_target=(2, "Open Students"),
        )
    return AssistantResponse(
        reply=f"Found {len(students)} {kind_lbl} student(s){scope}.",
        rows=students[:MAX_PREVIEW_ROWS],
        columns=["ID", "Name", "Class", "Div", "Status"],
        row_keys=["student_code", "name", "class_name", "division", "status"],
        export_title=f"Students{scope}",
        export_columns=["Student ID", "Name", "Class", "Division", "Status"],
        export_rows=[
            {
                "student_code": s.get("student_code"),
                "name": s.get("name"),
                "class_name": s.get("class_name"),
                "division": s.get("division"),
                "status": s.get("status"),
            }
            for s in students
        ],
        nav_target=(2, "Open Students"),
    )


def _handle_top_readers(ctx: ConversationContext) -> AssistantResponse:
    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT s.student_code, s.name, s.class_name, s.division, "
                "COUNT(bi.id) AS issue_count "
                "FROM students s "
                "JOIN book_issues bi ON bi.student_id = s.id "
                "GROUP BY s.id ORDER BY issue_count DESC, s.name ASC LIMIT 50"
            )
        ]
    except database.DatabaseError:
        rows = []
    ctx.last_intent = "top_readers"
    ctx.last_rows = rows
    ctx.last_row_kind = "student"
    if not rows:
        return AssistantResponse(reply="No borrowing history yet to rank top readers.", nav_target=(2, "Open Students"))
    return AssistantResponse(
        reply=f"Top readers by books borrowed (leading: {rows[0]['name']} with {rows[0]['issue_count']}):",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["ID", "Name", "Class", "Borrowed"],
        row_keys=["student_code", "name", "class_name", "issue_count"],
        export_title="Top Readers",
        export_columns=["Student ID", "Name", "Class", "Division", "Books Borrowed"],
        export_rows=rows,
        nav_target=(2, "Open Students"),
    )


def _handle_categories() -> AssistantResponse:
    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT COALESCE(NULLIF(TRIM(category), ''), 'Uncategorized') AS category, "
                "COUNT(*) AS titles, COALESCE(SUM(available_quantity), 0) AS available "
                "FROM books WHERE status = 'ACTIVE' "
                "GROUP BY category ORDER BY titles DESC, category ASC"
            )
        ]
    except database.DatabaseError:
        rows = []
    if not rows:
        return AssistantResponse(reply="No active books found yet.", nav_target=(1, "Open Books"))
    return AssistantResponse(
        reply=f"Found {len(rows)} book categories:",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Category", "Titles", "Avail"],
        row_keys=["category", "titles", "available"],
        export_title="Book Categories",
        export_columns=["Category", "Titles", "Available Copies"],
        export_rows=rows,
        nav_target=(1, "Open Books"),
    )


def _handle_price_filter(norm_text: str, ctx: ConversationContext) -> AssistantResponse | None:
    m_under = re.search(r"\b(?:under|below|less\s+than|cheaper\s+than|<=?)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)\b", norm_text)
    m_over = re.search(r"\b(?:over|above|more\s+than|greater\s+than|>=?)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)\b", norm_text)
    m_ml_under = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:roopa\w*\s+|rupees?\s+|rs\.?\s+)?thazhe\b", norm_text)
    m_ml_over = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:roopa\w*\s+|rupees?\s+|rs\.?\s+)?mukalil\b", norm_text)
    if m_under or m_ml_under:
        limit_val = float((m_under or m_ml_under).group(1))
        sql = "status = 'ACTIVE' AND price <= ?"
        params = (limit_val,)
        label = f"priced at or under ₹{limit_val:.2f}"
        order = "price ASC, title ASC"
    elif m_over or m_ml_over:
        limit_val = float((m_over or m_ml_over).group(1))
        sql = "status = 'ACTIVE' AND price >= ?"
        params = (limit_val,)
        label = f"priced at or above ₹{limit_val:.2f}"
        order = "price DESC, title ASC"
    elif any(k in norm_text for k in ("most expensive", "expensive books", "vila koodiya", "high price")):
        sql = "status = 'ACTIVE' AND price > 0"
        params = ()
        label = "sorted by highest price"
        order = "price DESC, title ASC"
    elif any(k in norm_text for k in ("cheapest", "vila kuranja", "low price")):
        sql = "status = 'ACTIVE' AND price > 0"
        params = ()
        label = "sorted by lowest price"
        order = "price ASC, title ASC"
    else:
        return None

    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT id, title, author, category, total_quantity, available_quantity, stock_no, price "
                f"FROM books WHERE {sql} ORDER BY {order}",
                params,
            )
        ]
    except database.DatabaseError:
        rows = []
    ctx.last_intent = "price_filter"
    ctx.last_rows = rows
    ctx.last_row_kind = "book"
    if not rows:
        return AssistantResponse(reply=f"No books found {label}.", nav_target=(1, "Open Books"))
    return AssistantResponse(
        reply=f"Found {len(rows)} book(s) {label}:",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Price", "Avail"],
        row_keys=["title", "author", "price", "available_quantity"],
        export_title=f"Books {label}",
        export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty", "Stock No", "Price"],
        export_rows=[
            {
                "id": b.get("id"),
                "title": b.get("title"),
                "author": b.get("author"),
                "category": b.get("category"),
                "total_quantity": b.get("total_quantity", 0),
                "available_quantity": b.get("available_quantity", 0),
                "stock_no": b.get("stock_no") or "",
                "price": b.get("price", 0.0),
            }
            for b in rows
        ],
        nav_target=(1, "Open Books"),
    )


def _handle_inactive_books() -> AssistantResponse:
    books = book_service.get_books(status=config.STATUS_INACTIVE)
    if not books:
        return AssistantResponse(reply="No inactive books found.", nav_target=(1, "Open Books"))
    return AssistantResponse(
        reply=f"Found {len(books)} inactive book(s):",
        rows=books[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Total"],
        row_keys=["title", "author", "category", "total_quantity"],
        nav_target=(1, "Open Books"),
    )


def _try_manglish_write_intent(raw: str) -> AssistantResponse | None:
    # "<student>inu <book> kodukku / issue cheyyu"
    m_ml_iss = re.match(
        r"^\s*([A-Za-z0-9-]+?(?:inu|nu|ekku|kku))\s+(.+?)\s+(?:kodukku|issue\s+cheyyu|tharu)\s*[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if m_ml_iss:
        stu = _strip_manglish_suffix(m_ml_iss.group(1).strip())
        book = m_ml_iss.group(2).strip()
        return _handle_issue_intent(f"issue {book} to {stu}")

    # "<student> [book] thirichu thannu / thirike thannu / return cheyyu"
    m_ml_ret = re.match(
        r"^\s*(.+?)\s+(?:thirichu\s+thannu|thirike\s+thannu|thirichu\s+kondu\s+vannu|return\s+cheyyu|check\s+in\s+cheyyu)\s*[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if m_ml_ret:
        body = _clean_manglish_entity(m_ml_ret.group(1))
        if body:
            return _handle_return_intent(f"return {body}")

    # "puthiya book cherkku <fields>" / "new book add cheyyu <fields>"
    m_ml_ab = re.match(
        r"^\s*(?:oru\s+)?(?:puthiya|new)\s+(?:book|pusthakam)\s+(?:cherkku|add\s+cheyyu)(?:\s+(.*))?$",
        raw,
        re.IGNORECASE,
    )
    if m_ml_ab:
        rest = (m_ml_ab.group(1) or "").strip()
        return _handle_add_book_intent(f"add book {rest}".strip(), prefix_tokens=2)

    # "puthiya student cherkku <fields>" / "new student add cheyyu <fields>"
    m_ml_as = re.match(
        r"^\s*(?:oru\s+)?(?:puthiya|new)\s+student\s+(?:cherkku|add\s+cheyyu|register\s+cheyyu)(?:\s+(.*))?$",
        raw,
        re.IGNORECASE,
    )
    if m_ml_as:
        rest = (m_ml_as.group(1) or "").strip()
        return _handle_add_student_intent(f"add student {rest}".strip(), prefix_tokens=2)

    return None


# ---------------------------------------------------------------------------
# Power Analytics Intents (Library Health, Class Comparison, Never Borrowed, Value, Author)
# ---------------------------------------------------------------------------
def _handle_library_health(ctx: ConversationContext) -> AssistantResponse:
    today = utils.today_str()
    try:
        overdue_total = int(database.fetch_value(
            "SELECT COUNT(*) FROM book_issues WHERE status = 'ISSUED' "
            "AND due_date IS NOT NULL AND TRIM(due_date) != '' AND due_date < ?",
            (today,), default=0,
        ))
        worst_cls_row = database.fetch_one(
            "SELECT COALESCE(NULLIF(TRIM(s.class_name), ''), 'Unassigned') AS cls, COUNT(*) AS cnt "
            "FROM book_issues bi JOIN students s ON s.id = bi.student_id "
            "WHERE bi.status = 'ISSUED' AND bi.due_date IS NOT NULL "
            "AND TRIM(bi.due_date) != '' AND bi.due_date < ? "
            "GROUP BY cls ORDER BY cnt DESC LIMIT 1",
            (today,),
        )
        out_of_stock = int(database.fetch_value(
            "SELECT COUNT(*) FROM books WHERE status = 'ACTIVE' AND available_quantity = 0",
            default=0,
        ))
        low_stock = int(database.fetch_value(
            "SELECT COUNT(*) FROM books WHERE status = 'ACTIVE' AND available_quantity > 0 AND available_quantity <= ?",
            (DEFAULT_LOW_STOCK,), default=0,
        ))
        never_borrowed = int(database.fetch_value(
            "SELECT COUNT(*) FROM books b LEFT JOIN book_issues bi ON bi.book_id = b.id "
            "WHERE b.status = 'ACTIVE' AND bi.id IS NULL",
            default=0,
        ))
        inactive_holders = int(database.fetch_value(
            "SELECT COUNT(DISTINCT s.id) FROM students s "
            "JOIN book_issues bi ON bi.student_id = s.id "
            "WHERE s.status = 'INACTIVE' AND bi.status = 'ISSUED'",
            default=0,
        ))
        backup_info = backup_service.last_backup_display()
    except database.DatabaseError:
        overdue_total = out_of_stock = low_stock = never_borrowed = inactive_holders = 0
        worst_cls_row = None
        backup_info = "Unknown"

    worst_line = (
        f" (highest: Class {worst_cls_row['cls']} with {worst_cls_row['cnt']})"
        if worst_cls_row is not None else ""
    )
    ctx.last_intent = "library_health"
    reply = (
        f"Library Health Check ({utils.format_display_date(today)})\n"
        f"• Overdue Books: {overdue_total}{worst_line}\n"
        f"• Out of Stock: {out_of_stock} | Low Stock (1–{DEFAULT_LOW_STOCK}): {low_stock}\n"
        f"• Never Borrowed Books: {never_borrowed}\n"
        f"• Inactive Students Holding Books: {inactive_holders}\n"
        f"• Last Backup: {backup_info}"
    )
    suggestions = [
        ActionChoice(label="Overdue Books", query_override="overdue books"),
        ActionChoice(label="Low Stock", query_override="low stock books"),
        ActionChoice(label="Never Borrowed", query_override="never borrowed books"),
    ]
    if overdue_total > 0:
        suggestions.append(ActionChoice(label="Draft Notice", query_override="draft overdue notice"))
    return AssistantResponse(
        reply=reply,
        nav_target=(0, "Open Dashboard"),
        suggestions=suggestions,
    )


def _handle_class_comparison(ctx: ConversationContext) -> AssistantResponse:
    today = utils.today_str()
    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT COALESCE(NULLIF(TRIM(s.class_name), ''), 'Unassigned') AS class_name, "
                "COUNT(DISTINCT CASE WHEN s.status = 'ACTIVE' THEN s.id END) AS students, "
                "COUNT(bi.id) AS total_borrows, "
                "SUM(CASE WHEN bi.status = 'ISSUED' THEN 1 ELSE 0 END) AS currently_issued, "
                "SUM(CASE WHEN bi.status = 'ISSUED' AND bi.due_date IS NOT NULL "
                "AND TRIM(bi.due_date) != '' AND bi.due_date < ? THEN 1 ELSE 0 END) AS overdue "
                "FROM students s LEFT JOIN book_issues bi ON bi.student_id = s.id "
                "GROUP BY class_name ORDER BY total_borrows DESC, class_name ASC",
                (today,),
            )
        ]
    except database.DatabaseError:
        rows = []
    ctx.last_intent = "class_comparison"
    ctx.last_rows = rows
    ctx.last_row_kind = "class"
    if not rows:
        return AssistantResponse(reply="No class data available yet.", nav_target=(2, "Open Students"))
    return AssistantResponse(
        reply=f"Class-wise reading & overdue comparison ({len(rows)} class(es)):",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Class", "Students", "Borrows", "Issued", "Overdue"],
        row_keys=["class_name", "students", "total_borrows", "currently_issued", "overdue"],
        export_title="Class Comparison",
        export_columns=["Class", "Active Students", "Total Borrows", "Currently Issued", "Overdue"],
        export_rows=rows,
        nav_target=(2, "Open Students"),
        suggestions=[
            ActionChoice(label="Top Readers", query_override="top readers"),
            ActionChoice(label="Library Health", query_override="library health"),
        ],
    )


def _handle_never_borrowed(ctx: ConversationContext) -> AssistantResponse:
    try:
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT b.id, b.title, b.author, b.category, b.total_quantity, b.available_quantity "
                "FROM books b LEFT JOIN book_issues bi ON bi.book_id = b.id "
                "WHERE b.status = 'ACTIVE' AND bi.id IS NULL "
                "ORDER BY b.title ASC"
            )
        ]
    except database.DatabaseError:
        rows = []
    ctx.last_intent = "never_borrowed"
    ctx.last_rows = rows
    ctx.last_row_kind = "book"
    if not rows:
        return AssistantResponse(
            reply="Every active book in the library has been borrowed at least once!",
            nav_target=(1, "Open Books"),
        )
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(rows) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Found {len(rows)} active book(s) that have never been borrowed{extra}:",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Total"],
        row_keys=["title", "author", "category", "total_quantity"],
        export_title="Never Borrowed Books",
        export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty"],
        export_rows=rows,
        nav_target=(1, "Open Books"),
    )


def _handle_library_value() -> AssistantResponse:
    try:
        totals = database.fetch_one(
            "SELECT COUNT(*) AS titles, COALESCE(SUM(total_quantity), 0) AS copies, "
            "COALESCE(SUM(total_quantity * price), 0.0) AS total_value "
            "FROM books WHERE status = 'ACTIVE'"
        )
        cat_rows = [
            dict(r) for r in database.fetch_all(
                "SELECT COALESCE(NULLIF(TRIM(category), ''), 'Uncategorized') AS category, "
                "COUNT(*) AS titles, COALESCE(SUM(total_quantity), 0) AS copies, "
                "ROUND(COALESCE(SUM(total_quantity * price), 0.0), 2) AS value "
                "FROM books WHERE status = 'ACTIVE' "
                "GROUP BY category ORDER BY value DESC, category ASC"
            )
        ]
    except database.DatabaseError:
        totals = None
        cat_rows = []
    if totals is None or int(totals["titles"]) == 0:
        return AssistantResponse(reply="No active books in catalog yet.", nav_target=(1, "Open Books"))
    total_val = float(totals["total_value"] or 0.0)
    top_cat = f"\nTop category by value: {cat_rows[0]['category']} (₹{float(cat_rows[0]['value']):,.2f})." if cat_rows else ""
    return AssistantResponse(
        reply=(
            f"Estimated Library Catalog Value: ₹{total_val:,.2f}\n"
            f"• Active Titles: {int(totals['titles'])} | Total Copies: {int(totals['copies'])}{top_cat}"
        ),
        rows=cat_rows[:MAX_PREVIEW_ROWS],
        columns=["Category", "Titles", "Copies", "Value (₹)"],
        row_keys=["category", "titles", "copies", "value"],
        export_title="Library Value by Category",
        export_columns=["Category", "Titles", "Copies", "Value"],
        export_rows=cat_rows,
        nav_target=(1, "Open Books"),
    )


def _handle_books_by_author(raw_text: str, norm_text: str, ctx: ConversationContext) -> AssistantResponse:
    m = re.search(r"\b(?:books?\s+)?by\s+(.+?)\s*[?.!]*$", raw_text, re.IGNORECASE)
    raw_author = m.group(1).strip(" ?.,'\"") if m else re.sub(
        r"\b(?:books?|author|written|find|show|list|of|all|by)\b", " ", norm_text
    ).strip()
    if not raw_author:
        return AssistantResponse(reply="Tell me an author name, e.g. 'books by R.D. Sharma'.")
    author = raw_author
    rows = []
    try:
        like = utils.like_pattern(raw_author)
        rows = [
            dict(r) for r in database.fetch_all(
                "SELECT id, title, author, category, total_quantity, available_quantity, stock_no, price "
                "FROM books WHERE status = 'ACTIVE' AND COALESCE(author, '') LIKE ? ESCAPE '\\' "
                "ORDER BY title ASC",
                (like,),
            )
        ]
        if not rows:
            manglish_author = _clean_manglish_entity(raw_author)
            if manglish_author and manglish_author.lower() != raw_author.lower():
                like_ml = utils.like_pattern(manglish_author)
                rows = [
                    dict(r) for r in database.fetch_all(
                        "SELECT id, title, author, category, total_quantity, available_quantity, stock_no, price "
                        "FROM books WHERE status = 'ACTIVE' AND COALESCE(author, '') LIKE ? ESCAPE '\\' "
                        "ORDER BY title ASC",
                        (like_ml,),
                    )
                ]
                if rows:
                    author = manglish_author
    except database.DatabaseError:
        rows = []
    if not rows:
        rows = [
            {
                "id": b.get("id"),
                "title": b.get("title"),
                "author": b.get("author"),
                "category": b.get("category"),
                "total_quantity": b.get("total_quantity", 0),
                "available_quantity": b.get("available_quantity", 0),
                "stock_no": b.get("stock_no") or "",
                "price": b.get("price", 0.0),
            }
            for b in resolve_books(author, active_only=True, limit=30)
        ]
    if not rows:
        return AssistantResponse(
            reply=f"No books found by author '{author}'.",
            nav_target=(1, "Open Books"),
        )
    if len(rows) == 1:
        ctx.last_book = rows[0]
    ctx.last_intent = "books_by_author"
    ctx.last_rows = rows
    ctx.last_row_kind = "book"
    return AssistantResponse(
        reply=f"Found {len(rows)} book(s) by '{author}':",
        rows=rows[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Avail"],
        row_keys=["title", "author", "category", "available_quantity"],
        export_title=f"Books by {author}",
        export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty", "Stock No", "Price"],
        export_rows=rows,
        nav_target=(1, "Open Books"),
    )


def _dispatch_nlu_intent(
    intent: str, resolved_raw: str, norm: str, ctx: ConversationContext
) -> AssistantResponse | None:
    """Dispatch a high-confidence NLU-predicted intent to the right handler."""
    if intent == "greeting":
        return _handle_greeting()
    if intent == "thanks":
        return _handle_thanks()
    if intent == "capabilities":
        return _handle_capabilities()
    if intent == "help":
        return _handle_help(norm)
    if intent == "safety_blocked":
        norm_tokens = set(norm.split())
        if "preview" in norm_tokens and (norm_tokens & {"promote", "promotion", "rollover", "graduate"}):
            return _handle_promotion_preview(resolved_raw, norm, ctx)
        blocked = _check_safety_block(norm)
        if blocked is not None:
            return blocked
        return AssistantResponse(
            reply="That action is disabled in chat for safety. Please use the dedicated screen in the sidebar."
        )
    if intent == "summary":
        ctx.last_intent = "summary"
        return _handle_summary()
    if intent == "overdue_notice":
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "overdue_notice"
        if cls:
            ctx.last_class, ctx.last_division = cls, div
        res = _handle_overdue_notice(norm, (cls, div))
        ctx.last_rows, ctx.last_row_kind = res.rows, "issue"
        return res
    if intent == "overdue":
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "overdue"
        ctx.last_class, ctx.last_division = cls, div
        res = _handle_overdue(norm, (cls, div))
        ctx.last_rows, ctx.last_row_kind = res.rows, "issue"
        return res
    if intent == "pending":
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "pending"
        ctx.last_class, ctx.last_division = cls, div
        res = _handle_pending(norm, (cls, div))
        ctx.last_rows, ctx.last_row_kind = res.rows, "issue"
        return res
    if intent in ("due_date_query", "date_circulation"):
        return _handle_date_circulation(norm, ctx)
    if intent == "who_has_book":
        return _handle_who_has_book(resolved_raw, norm, ctx)
    if intent == "book_availability":
        return _handle_book_fact(resolved_raw, norm, "availability", ctx)
    if intent == "book_price":
        return _handle_book_fact(resolved_raw, norm, "price", ctx)
    if intent == "low_stock":
        return _handle_stock(out_of_stock=False, norm_text=norm)
    if intent == "out_of_stock":
        return _handle_stock(out_of_stock=True, norm_text=norm)
    if intent == "most_issued":
        return _handle_most_issued()
    if intent == "top_readers":
        return _handle_top_readers(ctx)
    if intent == "categories":
        return _handle_categories()
    if intent == "price_filter":
        return _handle_price_filter(norm, ctx)
    if intent == "student_list":
        return _handle_student_list(resolved_raw, norm, ctx)
    if intent == "student_lookup":
        # "history books" / "world history" are about the History category,
        # not a student's borrowing history: let the rule router handle them.
        if (
            "history" in norm.split()
            and _extract_student_code(resolved_raw) is None
            and not re.search(r"\bhistory\s+(?:of|for)\b|\b(?:student|borrowing|issue)\s+history\b", norm)
        ):
            return None
        res = _handle_student_lookup(resolved_raw, norm, ctx=ctx)
        ctx.last_intent = "student_lookup"
        return res
    if intent == "recommendations":
        return _handle_recommendations(resolved_raw, norm)
    if intent == "library_health":
        return _handle_library_health(ctx)
    if intent == "class_comparison":
        return _handle_class_comparison(ctx)
    if intent == "never_borrowed":
        return _handle_never_borrowed(ctx)
    if intent == "library_value":
        return _handle_library_value()
    if intent == "books_by_author":
        # A bare name (e.g. "Sharma") may be a student or an author: let the
        # universal lookup show both unless the user explicitly asked by author.
        if not re.search(r"\b(?:by|author|ezhuthiya|written)\b", norm):
            return None
        return _handle_books_by_author(resolved_raw, norm, ctx)
    if intent == "issue_book":
        ml = _try_manglish_write_intent(resolved_raw)
        return ml if ml is not None else _handle_issue_intent(resolved_raw)
    if intent == "return_book":
        ml = _try_manglish_write_intent(resolved_raw)
        return ml if ml is not None else _handle_return_intent(resolved_raw)
    if intent == "add_book":
        ml = _try_manglish_write_intent(resolved_raw)
        return ml if ml is not None else _handle_add_book_intent(resolved_raw)
    if intent == "add_student":
        ml = _try_manglish_write_intent(resolved_raw)
        return ml if ml is not None else _handle_add_student_intent(resolved_raw)
    return None


def _try_natural_write_intent(raw: str, norm: str) -> AssistantResponse | None:
    ml_write = _try_manglish_write_intent(raw)
    if ml_write is not None:
        return ml_write
    # "<student> wants [to borrow/take] <book>"
    m_want = re.match(
        r"^\s*(.+?)\s+(?:wants?|needs?|would\s+like)(?:\s+to\s+(?:borrow|take|issue|check\s+out))?\s+(.+?)\s*[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if m_want:
        stu_part = m_want.group(1).strip()
        book_part = m_want.group(2).strip()
        return _handle_issue_intent(f"issue {book_part} to {stu_part}")

    # "can I issue <book> to <student>" / "please issue <book> to <student>"
    m_can = re.match(
        r"^\s*(?:can|could|please|will|may)\s+(?:i|we|you)\s+(?:issue|lend|give)\s+(.+?)\s+(?:to|for)\s+(.+?)\s*[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if m_can:
        return _handle_issue_intent(f"issue {m_can.group(1).strip()} to {m_can.group(2).strip()}")

    # "<student> is returning [his/her] <book>" / "<student> returned <book>"
    m_ret_nat = re.match(
        r"^\s*(.+?)\s+(?:is\s+returning|has\s+returned|returned|wants?\s+to\s+return)\s+(.+?)\s*[?.!]*$",
        raw,
        re.IGNORECASE,
    )
    if m_ret_nat and not re.search(r"\b(?:today|yesterday|this\s+week|books?\s+returned)\b", norm):
        subj = m_ret_nat.group(1).strip()
        obj = m_ret_nat.group(2).strip()
        first_subj = subj.split()[0].lower() if subj.split() else ""
        if first_subj not in ("who", "books", "book", "what", "which", "any", "students"):
            return _handle_return_intent(f"return {subj} {obj}")

    # "check in <student/book>"
    m_checkin = re.match(r"^\s*check\s+in\s+(.+?)\s*[?.!]*$", raw, re.IGNORECASE)
    if m_checkin:
        return _handle_return_intent(f"return {m_checkin.group(1).strip()}")

    return None


def _handle_universal_lookup(raw_text: str, norm_text: str, ctx: ConversationContext) -> AssistantResponse:
    # 1) Exact stock_no match (e.g. "STK-001").
    cleaned = re.sub(
        r"\b(?:do|we|have|any|find|search|show|list|me|about|the|for|in|on|lookup|who|is)\b",
        " ",
        norm_text,
    )
    term = " ".join(cleaned.split()).strip(" ?.,'\"") or raw_text.strip()
    try:
        stock_row = database.fetch_one(
            "SELECT * FROM books WHERE UPPER(COALESCE(stock_no, '')) = UPPER(?)",
            (raw_text.strip(),),
        )
    except database.DatabaseError:
        stock_row = None
    if stock_row is not None:
        b = dict(stock_row)
        ctx.last_book = b
        ctx.last_intent = "book_fact"
        return AssistantResponse(
            reply=(
                f"\"{b['title']}\" by {b.get('author') or 'Unknown'} (Stock No: {b['stock_no']})\n"
                f"Category: {b.get('category') or '-'} · {b.get('available_quantity', 0)}/{b.get('total_quantity', 0)} available · ₹{float(b.get('price') or 0):.2f}"
            ),
            rows=[b],
            columns=["Title", "Author", "Stock No", "Avail", "Price"],
            row_keys=["title", "author", "stock_no", "available_quantity", "price"],
            nav_target=(1, "Open Books"),
        )

    # 2) Search both students and books together.
    students = resolve_students(term, active_only=False, limit=MAX_CHOICES)
    books = resolve_books(term, active_only=True, available_only=False, limit=100)

    if students and books:
        # Exact student_code match takes priority.
        if any((s.get("student_code") or "").upper() == term.upper() for s in students):
            res = _handle_student_lookup(term, f"student {term}")
            ctx.last_student = students[0]
            ctx.last_intent = "student_lookup"
            return res
        choices = [
            ActionChoice(
                label=f"Student: {s['name']} ({s['student_code']} · {s.get('class_name') or '-'} {s.get('division') or ''})".strip(),
                query_override=f"what books does {s['student_code']} have",
            )
            for s in students[:3]
        ] + [
            ActionChoice(
                label=f"Book: {b['title']} ({b.get('available_quantity', 0)} avail)",
                query_override=f"is {b['title']} available",
            )
            for b in books[:3]
        ]
        return AssistantResponse(
            reply=f"I found {len(students)} student(s) and {len(books)} book(s) matching '{term}':",
            choices=choices[:MAX_CHOICES],
        )

    if students:
        res = _handle_student_lookup(term, f"student {term}")
        if len(students) == 1:
            ctx.last_student = students[0]
        ctx.last_intent = "student_lookup"
        return res

    if books:
        if len(books) == 1:
            ctx.last_book = books[0]
        ctx.last_intent = "book_search"
        ctx.last_rows = books
        ctx.last_row_kind = "book"
        extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(books) > MAX_PREVIEW_ROWS else ""
        return AssistantResponse(
            reply=f"Found {len(books)} book(s) matching '{term}'{extra}:",
            rows=books[:MAX_PREVIEW_ROWS],
            columns=["Title", "Author", "Category", "Avail"],
            row_keys=["title", "author", "category", "available_quantity"],
            export_title=f"Books - {term}",
            export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty", "Stock No", "Price"],
            export_rows=[
                {
                    "id": b.get("id"),
                    "title": b.get("title"),
                    "author": b.get("author"),
                    "category": b.get("category"),
                    "total_quantity": b.get("total_quantity", 0),
                    "available_quantity": b.get("available_quantity", 0),
                    "stock_no": b.get("stock_no") or "",
                    "price": b.get("price", 0.0),
                }
                for b in books
            ],
            nav_target=(1, "Open Books"),
        )

    return AssistantResponse(
        reply=(
            f"I couldn't find any student, book, or stock number matching '{term}'.\n"
            "Try a name, student ID (STU001), stock no (STK-001), or type 'help'."
        )
    )


def _handle_category_books(norm_text: str) -> AssistantResponse | None:
    """"books in Fiction category" -> books of that category, else None."""
    try:
        cats = [
            r[0] for r in database.fetch_all(
                "SELECT DISTINCT TRIM(category) FROM books "
                "WHERE status = 'ACTIVE' AND TRIM(COALESCE(category, '')) != ''"
            )
        ]
    except database.DatabaseError:
        return None
    match = next(
        (c for c in sorted(cats, key=len, reverse=True)
         if re.search(rf"\b{re.escape(c.lower())}\b", norm_text)),
        None,
    )
    if match is None:
        return None
    try:
        books = [
            b for b in book_service.get_books(search=match, status=config.STATUS_ACTIVE)
            if (b.get("category") or "").strip().lower() == match.lower()
        ]
    except ServiceError:
        return None
    return AssistantResponse(
        reply=f"Found {len(books)} book(s) in category '{match}':",
        rows=books[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Avail"],
        row_keys=["title", "author", "available_quantity"],
        nav_target=(1, "Open Books"),
    )


def _handle_promotion_preview(
    raw_text: str, norm_text: str, ctx: ConversationContext
) -> AssistantResponse:
    """Read-only preview of year-end promotion; NEVER mutates the database."""
    cls, div = _extract_class_division(raw_text)
    summary = student_service.get_class_summary()
    if cls:
        summary = [
            it for it in summary
            if it["class_name"].strip().lower() == cls.strip().lower()
        ]
        if not summary:
            return AssistantResponse(
                reply=f"No active students found in Class {cls} to preview for promotion.",
                nav_target=(2, "Open Students"),
                pending_action=None,
            )

    mappings = [
        {
            "from_class": it["class_name"],
            "action": it["suggested_action"],
            "to_class": it["suggested_next"],
        }
        for it in summary
        if it["suggested_action"] != "skip"
    ]
    if not mappings:
        return AssistantResponse(
            reply=(
                "No automatic promotion mapping was found for those classes. "
                "Open Student Management → Year-End Promotion to configure them."
            ),
            nav_target=(2, "Open Students"),
            pending_action=None,
        )

    plan = promotion_service.build_plan(mappings)
    changes = plan["changes"]
    if div:
        changes = [
            c for c in changes
            if (c.get("old_division") or "").upper() == div.upper()
        ]

    if not changes:
        return AssistantResponse(
            reply="No promotion changes to preview. Open Student Management → Year-End Promotion to customize.",
            nav_target=(2, "Open Students"),
            pending_action=None,
        )

    display_rows = []
    for c in changes[:MAX_PREVIEW_ROWS]:
        old_cd = f"{c.get('old_class') or ''} {c.get('old_division') or ''}".strip()
        new_cd = (
            "Graduated"
            if c["action"] == "graduate"
            else f"{c.get('new_class') or ''} {c.get('new_division') or ''}".strip()
        )
        display_rows.append({
            "student_code": c["student_code"],
            "student_name": c["student_name"],
            "old_cd": old_cd,
            "new_cd": new_cd,
            "pending_count": c["pending_count"],
        })

    exp_cols, exp_rows = promotion_service.export_plan_rows(plan)
    scope = _scope_label(cls, div)
    reply = (
        f"Promotion Preview{scope} (AY {plan['academic_year_from']} → {plan['academic_year_to']}): "
        f"{plan['promote_count']} to promote, {plan['graduate_count']} to graduate, "
        f"{plan['blocked_count']} blocked by pending books.\n"
        "This is a read-only preview — use Student Management → Year-End Promotion to run it."
    )
    return AssistantResponse(
        reply=reply,
        rows=display_rows,
        columns=["ID", "Student", "From", "To", "Pending"],
        row_keys=["student_code", "student_name", "old_cd", "new_cd", "pending_count"],
        export_title=f"Promotion Preview{scope}",
        export_columns=exp_cols,
        export_rows=exp_rows,
        nav_target=(2, "Open Students"),
        pending_action=None,
    )


def handle_query(text: str, context: ConversationContext | None = None) -> AssistantResponse:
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

    ctx = context if context is not None else ConversationContext()
    # Expand pronouns/references from conversation memory before routing.
    resolved_raw = _resolve_context_references(raw, ctx)
    norm = normalize_query(resolved_raw)
    tokens = set(norm.split())
    norm_words = norm.split()

    # Ordinal follow-up: e.g. "return the first one" after "pending returns".
    ord_idx = _extract_ordinal_index(raw)
    if ord_idx is not None and ctx.last_rows and ord_idx < len(ctx.last_rows):
        row = ctx.last_rows[ord_idx]
        if "return" in tokens and ctx.last_row_kind == "issue" and row.get("issue_id"):
            return AssistantResponse(
                reply="Please confirm returning this book:",
                pending_action=_make_return_action(row),
            )

    # Follow-up refinements: "only class 10", "draft notice for them".
    if re.search(r"\b(?:notice|reminder)\s+for\s+(?:them|those|these)\b", raw, re.IGNORECASE):
        extra_filter = ""
        if ctx.last_class:
            extra_filter = f" class {ctx.last_class}"
            if ctx.last_division:
                extra_filter += f" {ctx.last_division}"
        elif ctx.last_student and ctx.last_student.get("student_code"):
            extra_filter = f" {ctx.last_student['student_code']}"
        res = _handle_overdue_notice(f"overdue notice{extra_filter}")
        ctx.last_intent = "overdue_notice"
        return res

    if re.match(r"^\s*(?:only|just|filter|what\s+about)\s+(?:class|std|grade)\b", raw, re.IGNORECASE):
        cls, div = _extract_class_division(raw)
        if cls:
            ctx.last_class = cls
            ctx.last_division = div
            if ctx.last_intent == "overdue":
                res = _handle_overdue(f"overdue class {cls}" + (f" {div}" if div else ""))
                ctx.last_rows = res.rows
                ctx.last_row_kind = "issue"
                return res
            if ctx.last_intent == "pending":
                res = _handle_pending(f"pending class {cls}" + (f" {div}" if div else ""))
                ctx.last_rows = res.rows
                ctx.last_row_kind = "issue"
                return res
            if ctx.last_intent == "overdue_notice":
                return _handle_overdue_notice(f"overdue notice class {cls}" + (f" {div}" if div else ""))
            return _handle_student_list(raw, norm, ctx)

    # Greetings / Thanks / Capabilities.
    if norm in ("hi", "hello", "hey", "good morning", "good afternoon", "good evening", "yo"):
        return _handle_greeting()
    if re.match(r"^(?:thanks?|thank\s+you|thx|ty)\b", norm):
        return _handle_thanks()
    if any(p in norm for p in ("what can you do", "who are you", "what do you do")):
        return _handle_capabilities()

    # Informational help queries are safe even when mentioning restore/promote.
    if (
        "how do i" in norm
        or "how to" in norm
        or "where are" in norm
        or ("help" in tokens and len(norm_words) <= 4)
    ):
        return _handle_help(norm)

    # Read-only promotion preview is allowed BEFORE the destructive safety block.
    if "preview" in tokens and (tokens & {"promote", "promotion", "rollover", "graduate"}):
        return _handle_promotion_preview(resolved_raw, norm, ctx)

    blocked = _check_safety_block(norm)
    if blocked is not None:
        return blocked

    # 1) Write intents (always staged behind PendingAction or choices).
    if norm_words and norm_words[0] in ("add", "create") and len(norm_words) >= 2:
        noun_idx = 1
        if norm_words[1] in ("a", "new") and len(norm_words) >= 3:
            noun_idx = 2
        if norm_words[noun_idx] in ("book", "books"):
            return _handle_add_book_intent(resolved_raw, prefix_tokens=noun_idx + 1)
        if norm_words[noun_idx] in ("student", "students"):
            return _handle_add_student_intent(resolved_raw, prefix_tokens=noun_idx + 1)

    read_hint_tokens = {
        "overdue", "summary", "stats", "dashboard", "pending",
        "notice", "reminder", "low", "popular", "most",
    }
    if (
        norm_words
        and norm_words[0] in ("issue", "lend", "give")
        and "most" not in tokens
        and not (
            norm_words[0] == "give"
            and "to" not in tokens
            and (tokens & read_hint_tokens)
        )
    ):
        return _handle_issue_intent(resolved_raw)

    if (
        norm_words
        and norm_words[0] == "return"
        and "pending" not in tokens
        and "overdue" not in tokens
        and (len(norm_words) < 2 or norm_words[1] != "returns")
    ):
        return _handle_return_intent(resolved_raw)

    nat_write = _try_natural_write_intent(resolved_raw, norm)
    if nat_write is not None:
        return nat_write

    # 2) Read intents in priority order.
    if "notice" in tokens or "reminder" in tokens:
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "overdue_notice"
        if cls:
            ctx.last_class, ctx.last_division = cls, div
        res = _handle_overdue_notice(norm, (cls, div))
        ctx.last_rows = res.rows
        ctx.last_row_kind = "issue"
        return res

    if "overdue" in tokens or "late books" in norm or "past due" in norm:
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "overdue"
        ctx.last_class, ctx.last_division = cls, div
        res = _handle_overdue(norm, (cls, div))
        ctx.last_rows = res.rows
        ctx.last_row_kind = "issue"
        return res

    if (
        "pending" in tokens
        or "currently issued" in norm
        or re.search(r"hasn'?t\s+returned|haven'?t\s+returned|not\s+returned|still\s+has\s+books?|owes?\s+books?", resolved_raw, re.IGNORECASE)
    ):
        cls, div = _extract_class_division(resolved_raw)
        ctx.last_intent = "pending"
        ctx.last_class, ctx.last_division = cls, div
        res = _handle_pending(norm, (cls, div))
        ctx.last_rows = res.rows
        ctx.last_row_kind = "issue"
        return res

    # Date-based circulation queries ("issued today", "due tomorrow", "returned today").
    date_res = _handle_date_circulation(norm, ctx)
    if date_res is not None:
        return date_res

    # "who has <book>" / "who borrowed <book>"
    if re.search(r"\bwho\s+(?:has|have|borrowed|took|holds|is\s+reading)\b", norm):
        return _handle_who_has_book(resolved_raw, norm, ctx)

    # Top readers & new power analytics shortcuts.
    if any(p in norm for p in ("library health", "health check", "library checkup", "audit library")):
        return _handle_library_health(ctx)
    if any(p in norm for p in ("class comparison", "compare classes", "class wise", "classwise", "which class reads", "which class borrows")):
        return _handle_class_comparison(ctx)
    if any(p in norm for p in ("never borrowed", "never issued", "unused books", "unread books", "zero issues")):
        return _handle_never_borrowed(ctx)
    if any(p in norm for p in ("library value", "total value", "catalog value", "inventory value", "worth of library", "books worth")):
        return _handle_library_value()
    if re.search(r"\bbooks?\s+(?:written\s+)?by\s+\w+", resolved_raw, re.IGNORECASE):
        return _handle_books_by_author(resolved_raw, norm, ctx)
    if any(p in norm for p in ("top reader", "top readers", "who reads the most", "most active student", "best reader")):
        return _handle_top_readers(ctx)

    # Categories & inactive books.
    if "category" in tokens or "categories" in tokens:
        return _handle_category_books(norm) or _handle_categories()
    if "inactive" in tokens and ("book" in tokens or "books" in tokens):
        return _handle_inactive_books()

    # Student class counts / lists / inactive students.
    if (
        ("students" in tokens or "student" in tokens)
        and any(w in tokens for w in ("list", "all", "inactive", "many", "count", "class"))
        and _extract_student_code(resolved_raw) is None
    ):
        return _handle_student_list(resolved_raw, norm, ctx)

    # Student lookup / history.
    if (
        ("what" in tokens and ("have" in tokens or "has" in tokens or "borrowed" in tokens))
        or re.search(r"\bhistory\s+(?:of|for)\b|\b(?:student|borrowing|issue)\s+history\b", norm)
        or ("student" in tokens and _extract_student_code(resolved_raw) is not None)
    ):
        res = _handle_student_lookup(resolved_raw, norm, ctx=ctx)
        ctx.last_intent = "student_lookup"
        return res

    # Stock queries.
    if "out of stock" in norm or "unavailable" in tokens or ("zero" in tokens and "stock" in tokens):
        return _handle_stock(out_of_stock=True, norm_text=norm)

    if "low stock" in norm or ("low" in tokens and "copies" in tokens):
        return _handle_stock(out_of_stock=False, norm_text=norm)

    # Direct book facts (price, stock no, availability/copies).
    if re.search(r"\b(?:how\s+much|price\s+of|cost\s+of|cost)\b", norm):
        return _handle_book_fact(resolved_raw, norm, "price", ctx)
    if re.search(r"\bstock\s*(?:no|number)\s+of\b", norm):
        return _handle_book_fact(resolved_raw, norm, "stock_no", ctx)
    if re.search(r"\b(?:is|are)\s+.+\s+available\b|\bhow\s+many\s+copies\b", norm):
        return _handle_book_fact(resolved_raw, norm, "availability", ctx)

    # Price filter ("books under 300", "books over 400", "most expensive").
    if "book" in tokens or "books" in tokens:
        price_res = _handle_price_filter(norm, ctx)
        if price_res is not None:
            return price_res

    if any(k in tokens for k in ("summary", "stats", "dashboard")) or ("today" in tokens and "issued" not in tokens) or "this week" in norm:
        ctx.last_intent = "summary"
        return _handle_summary()

    if "most issued" in norm or "popular" in tokens or ("top" in tokens and ("book" in tokens or "books" in tokens)):
        return _handle_most_issued()

    if "recommend" in tokens or "recommendations" in tokens or "suggest" in tokens:
        return _handle_recommendations(resolved_raw, norm)

    if (
        "help" in tokens
        or "shortcut" in tokens
        or "shortcuts" in tokens
        or ("backup" in tokens and "backups" not in tokens)
        or ("import" in tokens and "excel" in tokens)
    ):
        return _handle_help(norm)

    # 3) Bundled custom NLU model (English + Manglish) before universal fallback.
    intent, confidence, _ = nlu_model.predict_intent(resolved_raw)
    if intent in ("help", "greeting", "thanks", "capabilities"):
        # Never let a generic conversational label hijack an exact book/student title.
        exact_title = None
        try:
            exact_title = database.fetch_one(
                "SELECT id FROM books WHERE LOWER(title) = LOWER(?) LIMIT 1",
                (resolved_raw.strip(),),
            )
        except database.DatabaseError:
            exact_title = None
        if exact_title is not None:
            return _handle_universal_lookup(resolved_raw, norm, ctx)
    min_conf = 0.80 if intent in ("help", "greeting", "thanks", "capabilities") else 0.55
    if confidence >= min_conf:
        nlu_res = _dispatch_nlu_intent(intent, resolved_raw, norm, ctx)
        if nlu_res is not None:
            return nlu_res

    # 4) Universal smart lookup fallback (stock_no, students, books together).
    return _handle_universal_lookup(resolved_raw, norm, ctx)
