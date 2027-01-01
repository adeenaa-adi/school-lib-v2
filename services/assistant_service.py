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
from services import ServiceError, book_service, report_service, student_service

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


# ---------------------------------------------------------------------------
# Read Intent Helpers
# ---------------------------------------------------------------------------
def _extract_class_division(text: str) -> tuple[str | None, str | None]:
    class_name = None
    division = None
    m_cls = re.search(r"\b(?:class|std|grade)\s+([A-Za-z0-9]+)\b", text, re.IGNORECASE)
    if m_cls:
        class_name = m_cls.group(1).strip()
        rest = text[m_cls.end():]
        m_div = re.match(r"\s+(?:div(?:ision)?\s+)?([A-Za-z])\b", rest, re.IGNORECASE)
        if m_div and m_div.group(1).lower() not in ("a", "i"):
            division = m_div.group(1).upper()
        elif m_div and re.match(r"\s+div(?:ision)?\s+[A-Za-z]\b", rest, re.IGNORECASE):
            division = m_div.group(1).upper()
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


def _handle_overdue_notice(norm_text: str) -> AssistantResponse:
    class_name, division = _extract_class_division(norm_text)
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


def _handle_overdue(norm_text: str) -> AssistantResponse:
    class_name, division = _extract_class_division(norm_text)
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
    )


def _handle_pending(norm_text: str) -> AssistantResponse:
    class_name, division = _extract_class_division(norm_text)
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


def _handle_student_lookup(raw_text: str, norm_text: str) -> AssistantResponse:
    code = _extract_student_code(raw_text)
    target = code
    if not target:
        cleaned = re.sub(
            r"\b(?:what|books|does|has|have|currently|issued|borrowed|pending|"
            r"history|of|for|student|show|find|lookup|check|the|right|now)\b",
            " ",
            norm_text,
        )
        target = " ".join(cleaned.split()).strip(" ?.,'\"")
    students = resolve_students(target, active_only=False, limit=MAX_CHOICES)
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
    history = student_service.get_student_history(st["id"])
    active = [h for h in history if h.get("status") == "ISSUED"]
    show_rows = active if ("have" in norm_text or "has" in norm_text or "pending" in norm_text) else history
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
    return AssistantResponse(reply=reply, nav_target=(0, "Open Dashboard"))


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
    if len(recs) < 5:
        try:
            fallback = database.fetch_all(
                "SELECT id, title, author, category, available_quantity, 0 AS score "
                "FROM books WHERE status = 'ACTIVE' AND available_quantity > 0 "
                "AND id != ? AND (LOWER(COALESCE(category, '')) = LOWER(?) "
                "OR LOWER(COALESCE(author, '')) = LOWER(?)) "
                "ORDER BY title ASC LIMIT ?",
                (seed["id"], seed.get("category") or "", seed.get("author") or "", MAX_PREVIEW_ROWS),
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
        export_rows=recs,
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


def _handle_book_search(raw_text: str, norm_text: str) -> AssistantResponse:
    cleaned = re.sub(
        r"\b(?:do|we|have|any|find|search|show|list|books|book|available|copies|copy|by|the|for|about|in|on)\b",
        " ",
        norm_text,
    )
    term = " ".join(cleaned.split()).strip(" ?.,'\"")
    if not term:
        term = raw_text.strip()

    books = resolve_books(term, active_only=True, available_only=False, limit=100)
    if not books:
        return AssistantResponse(
            reply=f"No books found matching '{term}'. Try searching by title, author, or subject.",
            nav_target=(1, "Open Books"),
        )
    extra = f" (showing first {MAX_PREVIEW_ROWS})" if len(books) > MAX_PREVIEW_ROWS else ""
    return AssistantResponse(
        reply=f"Found {len(books)} book(s) matching '{term}'{extra}:",
        rows=books[:MAX_PREVIEW_ROWS],
        columns=["Title", "Author", "Category", "Avail"],
        row_keys=["title", "author", "category", "available_quantity"],
        export_title=f"Books - {term}",
        export_columns=["ID", "Title", "Author", "Category", "Total Qty", "Available Qty", "Stock No", "Price"],
        export_rows=books,
        nav_target=(1, "Open Books"),
    )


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

    tokens = set(norm.split())

    # 1) Read intents in priority order.
    if ("notice" in tokens or "reminder" in tokens) and ("overdue" in tokens or "draft" in tokens or "write" in tokens or "create" in tokens or "notice" in tokens or "reminder" in tokens):
        return _handle_overdue_notice(norm)

    if "overdue" in tokens:
        return _handle_overdue(norm)

    if "pending" in tokens or "currently issued" in norm:
        return _handle_pending(norm)

    if (
        ("what" in tokens and ("have" in tokens or "has" in tokens or "borrowed" in tokens))
        or "history" in tokens
        or ("student" in tokens and _extract_student_code(raw) is not None)
    ):
        return _handle_student_lookup(raw, norm)

    if "out of stock" in norm or "unavailable" in tokens or ("zero" in tokens and "stock" in tokens):
        return _handle_stock(out_of_stock=True, norm_text=norm)

    if "low stock" in norm or ("low" in tokens and "copies" in tokens):
        return _handle_stock(out_of_stock=False, norm_text=norm)

    if any(k in tokens for k in ("summary", "stats", "dashboard")) or ("today" in tokens and "issued" not in tokens) or "this week" in norm:
        return _handle_summary()

    if "most issued" in norm or "popular" in tokens or ("top" in tokens and ("book" in tokens or "books" in tokens)):
        return _handle_most_issued()

    if "recommend" in tokens or "recommendations" in tokens or "suggest" in tokens:
        return _handle_recommendations(raw, norm)

    if (
        "help" in tokens
        or "shortcut" in tokens
        or "shortcuts" in tokens
        or "how do i" in norm
        or "how to" in norm
        or "where are" in norm
        or ("backup" in tokens and "backups" not in tokens)
        or ("import" in tokens and "excel" in tokens)
    ):
        return _handle_help(norm)

    # 2) Default fallback: smart book search.
    return _handle_book_search(raw, norm)
