# Offline Smart Librarian Assistant Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a 100% offline, Pentium-friendly Smart Librarian Assistant (`services/assistant_service.py` + docked right-side `ui/assistant_drawer.py` inside `MainWindow`) supporting typo-tolerant read queries, actionable replies, and 4 inline-confirmed write actions (Issue, Return, Quick Add Book, Quick Add Student).

**Architecture:** Pure-Python stdlib NLP router + SQLite FTS5 trigram / capped fuzzy matcher in `services/assistant_service.py` (no PySide6 imports, no new dependencies, no DB schema changes) returning typed dataclasses (`AssistantResponse`, `PendingAction`, `ActionChoice`). A 360px docked right-side `AssistantDrawer` in `ui/assistant_drawer.py` renders chat bubbles, compact tables, copyable notices, clickable disambiguation chips, Excel export buttons, and inline confirmation cards, wired into `ui/main_window.py` via a top-bar toggle and `Ctrl+K`.

**Tech Stack:** Python 3.10+ stdlib (`dataclasses`, `difflib`, `math`, `re`, `datetime`), PySide6 (Qt6), SQLite (existing FTS5 trigram indexes), existing services (`book_service`, `student_service`, `issue_service`, `report_service`, `excel_service`), pytest.

**Spec:** `docs/superpowers/specs/2027-01-02-librarian-assistant-design.md`

## Global Constraints

- Zero new third-party dependencies (pure Python stdlib + existing PySide6/SQLite/openpyxl only).
- Zero database schema changes (no new tables or columns; chat history is fresh per session).
- All mutations MUST go through `issue_service.issue_book`, `issue_service.return_book`, `book_service.add_book`, or `student_service.add_student` — never direct SQL writes, and never without explicit confirmation via `execute_action(action)`.
- Destructive intents (`delete`, `remove`, `drop`, `restore`, `promote`, `rollover`, `graduate`, `clear database`) MUST be refused and never return a `PendingAction`.
- Fuzzy fallback scans at most `5,000` active rows (only after FTS5 returns 0 matches) to keep Pentium latency < 50 ms.
- Inline preview tables cap at `15` rows (`rows[:15]`); `export_rows` preserves the full result set.
- Disambiguation choices cap at `6` candidates (`choices[:6]`).
- Drawer width is `360px` fixed, Light Mode palette from `app/config.py` `COLORS`, fitting inside `MainWindow` minimum width `1100px`.

## Review Focus

1. Empty, whitespace-only, or punctuation-only queries (`""`, `"   "`, `"???"`) return a friendly hint with example commands instead of crashing or running a wildcard book search (pinned in Task 1).
2. Destructive queries even with typos (`"delet STU001"`, `"restor backup"`, `"promot class 10"`) are caught by the safety guard and never return a `PendingAction` or mutate data (pinned in Task 1).
3. Empty database (0 books, 0 students, 0 issues) handles summary, overdue, overdue notice, low stock, recommendations, and fuzzy search cleanly with zero errors (pinned in Task 2).
4. Two-sided ambiguous issue command (both student and book match multiple records) disambiguates student first via `ActionChoice.query_override` pinning `student_code`, then disambiguates book, then produces a `PendingAction` (pinned in Task 3).
5. Validation/service errors on Confirm (e.g., duplicate student code, out-of-stock book, duplicate active issue) keep the inline confirmation card editable and display the error inline so the librarian can fix and retry without re-typing (pinned in Task 3 & Task 4).

---

### File Map

| File | Action | Responsibility |
|---|---|---|
| `services/assistant_service.py` | Create | Dataclasses, typo/synonym normalizer, safety guard, FTS5 + capped fuzzy entity resolvers, read intent handlers, write action staging/disambiguation, `handle_query()`, `execute_action()`. |
| `ui/assistant_drawer.py` | Create | Docked 360px right-side `AssistantDrawer(QFrame)`: header, quick chips, scrollable chat bubbles, compact 15-row table, copyable notice box, disambiguation chips, inline editable confirmation cards, Excel export & navigation buttons, input bar. |
| `ui/main_window.py` | Modify | Top-bar `Assistant (Ctrl+K)` checkable button, global `Ctrl+K` `QShortcut`, right-side `AssistantDrawer` in `body` layout, `toggle_assistant()`, `navigate_to_page(index, search_text=None)`. |
| `tests/test_assistant_service.py` | Create | Full unit test coverage for NLP normalization, safety guard, every read intent, all 4 confirmed write intents, disambiguation, and Review Focus edge cases. |
| `tests/test_assistant_ui.py` | Create | Offscreen Qt integration tests for `AssistantDrawer` and `MainWindow` wiring (`Ctrl+K`, `Esc`, quick chips, confirmation cards, error retry, navigation, post-write refresh). |

---

### Task 1: Assistant Data Contracts, Normalization, Safety Guard & Entity Resolution

**Files:**
- Create: `services/assistant_service.py`
- Create: `tests/test_assistant_service.py`

**Interfaces:**
- Consumes: `app.config`, `app.database`, `app.utils`, `services.book_service`, `services.student_service`
- Produces in `services/assistant_service.py`:
  - `@dataclass class PendingAction(kind: str, summary: str, fields: dict)` (`kind` in `"issue" | "return" | "add_book" | "add_student"`)
  - `@dataclass class ActionChoice(label: str, query_override: str | None = None, resolved_action: PendingAction | None = None)`
  - `@dataclass class AssistantResponse(reply: str, rows: list[dict] = ..., columns: list[str] = ..., row_keys: list[str] = ..., copy_text: str | None = None, export_title: str | None = None, export_columns: list[str] = ..., export_rows: list[dict] = ..., nav_target: tuple[int, str] | None = None, choices: list[ActionChoice] = ..., pending_action: PendingAction | None = None, ok: bool = True)`
  - `normalize_query(text: str) -> str`
  - `expand_topic_synonyms(text: str) -> list[str]`
  - `resolve_students(query: str, active_only: bool = True, limit: int = 6) -> list[dict]`
  - `resolve_books(query: str, active_only: bool = True, available_only: bool = False, limit: int = 6) -> list[dict]`
  - `handle_query(text: str) -> AssistantResponse` (initially handles empty/punctuation input and safety guard; extended in Tasks 2–3)

- [ ] **Step 1: Write failing tests for contracts, normalization, safety guard, and entity resolution**

In `tests/test_assistant_service.py`, add tests:
```python
from services import assistant_service, book_service, student_service


def test_normalize_preserves_codes_numbers_and_fixes_typos():
    assert "overdue" in assistant_service.normalize_query("overdu boks clas 10")
    assert "books" in assistant_service.normalize_query("overdu boks clas 10")
    assert "class" in assistant_service.normalize_query("overdu boks clas 10")
    out = assistant_service.normalize_query("isue STU013 'Python Crash' qty 5")
    assert "STU013" in out or "stu013" in out
    assert "5" in out
    assert "issue" in out


def test_topic_synonyms_expand_school_subjects():
    assert "Computer Science" in assistant_service.expand_topic_synonyms("coding books")
    assert "Mathematics" in assistant_service.expand_topic_synonyms("maths")
    assert "Science" in assistant_service.expand_topic_synonyms("bio")


def test_empty_and_punctuation_queries_return_helpful_hint(fresh_db):
    for raw in ("", "   ", "???"):
        res = assistant_service.handle_query(raw)
        assert res.pending_action is None
        assert res.rows == []
        assert "help" in res.reply.lower() or "try" in res.reply.lower()


def test_safety_guard_blocks_destructive_prompts_including_typos(fresh_db, sample_book, sample_student):
    for prompt in (
        "delete book Mathematics",
        "delet STU001",
        "remove all books",
        "restore backup",
        "restor database",
        "promote class 10",
        "promot students",
        "graduate class 12",
    ):
        res = assistant_service.handle_query(prompt)
        assert res.pending_action is None, f"Destructive prompt returned action: {prompt}"
        assert "cannot" in res.reply.lower() or "disabled" in res.reply.lower() or "screen" in res.reply.lower()
    assert book_service.get_book(sample_book["id"]) is not None
    assert student_service.get_student(sample_student["id"]) is not None


def test_resolve_entities_fts_and_fuzzy_fallback(fresh_db, sample_book, sample_student):
    assert assistant_service.resolve_students("STU001")[0]["id"] == sample_student["id"]
    assert assistant_service.resolve_students("rahl")[0]["id"] == sample_student["id"]
    assert assistant_service.resolve_books("mathematcs")[0]["id"] == sample_book["id"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_assistant_service.py -v`
Expected: FAIL with `ImportError: cannot import name 'assistant_service'`

- [ ] **Step 3: Implement Task 1 symbols in `services/assistant_service.py`**

Implement:
- `PendingAction`, `ActionChoice`, `AssistantResponse` dataclasses.
- `FUZZY_SCAN_CAP = 5000`, `MAX_PREVIEW_ROWS = 15`, `MAX_CHOICES = 6`, `DEFAULT_LOW_STOCK = 2`.
- Curated ~60-word `_DOMAIN_VOCAB` and `_TOPIC_SYNONYMS` dictionary (including `math/maths -> Mathematics`, `coding/programming/cs/python/java -> Computer Science`, `physics/chemistry/bio/biology -> Science`, `novel/story/stories -> Fiction`, `grammar -> English`, `atlas/maps -> Geography`, `dict/dictionary -> Reference`, `history/historical -> History`, `bio/biography -> Biography`).
- `normalize_query(text: str) -> str`: preserves quoted segments, tokens matching `^[A-Za-z]{2,}\d+$` (student/stock codes), and numeric tokens; applies `difflib.get_close_matches(token, _DOMAIN_VOCAB, n=1, cutoff=0.78)` on other alpha tokens (length >= 4) so typos like `overdu`, `boks`, `clas`, `delet`, `restor`, `promot` normalize cleanly.
- Safety guard `_check_safety_block(norm_text: str) -> AssistantResponse | None` matching destructive verbs (`delete`, `remove`, `drop`, `restore`, `promote`, `rollover`, `graduate`, `clear database`) and returning a helpful refusal + `nav_target` pointing to the relevant screen (Books=1, Students=2, Settings=6).
- `resolve_students(query, active_only=True, limit=6)` (exact uppercase `student_code` → `student_service.get_students(search=..., limit=20)` → capped `5,000`-row `SequenceMatcher` + token overlap fallback).
- `resolve_books(query, active_only=True, available_only=False, limit=6)` (FTS5 `book_service.get_books(..., limit=20)` → topic synonym search → capped `5,000`-row pure-Python TF-IDF / `SequenceMatcher` fallback).
- `handle_query(text: str) -> AssistantResponse` handling empty/punctuation input and `_check_safety_block`.

- [ ] **Step 4: Run tests to verify Task 1 passes**

Run: `pytest tests/test_assistant_service.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit Task 1**

```bash
git add services/assistant_service.py tests/test_assistant_service.py
git commit -m "feat(assistant): add response contracts, normalizer, safety guard, and fuzzy resolvers"
```

---

### Task 2: Read Intents (Overdue, Pending, Book/Student Lookup, Stock, Summary, Most Issued, Recommendations, Notices, App Help)

**Files:**
- Modify: `services/assistant_service.py`
- Modify: `tests/test_assistant_service.py`

**Interfaces:**
- Consumes: Task 1 helpers + `services.report_service`, `services.issue_service`, `services.book_service`, `services.student_service`, `app.database`, `app.utils`
- Produces: Complete read-intent routing inside `handle_query(text: str) -> AssistantResponse` covering:
  - `overdue_notice` (returns `copy_text` with `school_name`/`library_name`, `rows`, `export_*`, `nav_target=(4, "Open Return Book")`)
  - `overdue` (optional class/division/student filter via read-only SQL join on `book_issues`+`students`+`books`)
  - `pending` (optional class/division/student filter)
  - `student_lookup` (student info, pending count, active loans, recent history, `nav_target=(2, "Open Students")`)
  - `out_of_stock` (`available_quantity = 0`) and `low_stock` (`available_quantity <= threshold`, default `2`, overridable via `"under N"` / `"<= N"`)
  - `summary` (uses `report_service.dashboard_summary()` + today's and last-7-days issue/return counts)
  - `most_issued` (uses `report_service.report_most_issued_books()`)
  - `recommendations` (co-borrowing SQL self-join on `book_issues` filtered to active & available books, falling back to same category/author when issue history is sparse)
  - `app_help` (concise help topics: Excel import, backup/restore, year-end promotion, shortcuts, general capabilities)
  - `book_search` (fallback: FTS5 → topic/synonym → fuzzy TF-IDF, `nav_target=(1, "Open Books")`, `export_*`, `rows[:15]`)

- [ ] **Step 1: Write failing tests for all read intents and empty-DB edge cases**

Append to `tests/test_assistant_service.py`:
```python
def test_empty_db_read_intents_never_crash(fresh_db):
    for q in (
        "summary",
        "overdue books",
        "draft overdue notice",
        "pending returns",
        "low stock books",
        "out of stock",
        "most issued books",
        "recommend books like Python",
        "python books",
        "help",
    ):
        res = assistant_service.handle_query(q)
        assert isinstance(res.reply, str) and len(res.reply) > 0
        assert res.pending_action is None


def test_overdue_and_class_filter_and_notice(fresh_db, sample_book, sample_student):
    from services import issue_service
    s2_id = student_service.add_student({"student_code": "STU002", "name": "Meera", "class_name": "9", "division": "B"})
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2020-01-01", "2020-01-08")
    issue_service.issue_book(s2_id, sample_book["id"], "2020-01-01", "2020-01-08")

    all_ov = assistant_service.handle_query("overdu boks")
    assert len(all_ov.rows) == 2
    assert all_ov.nav_target == (4, "Open Return Book")
    assert len(all_ov.export_rows) == 2

    cls10 = assistant_service.handle_query("overdue books class 10")
    assert len(cls10.rows) == 1
    assert cls10.rows[0]["student_code"] == "STU001"

    notice = assistant_service.handle_query("draft overdue notice for class 10")
    assert notice.copy_text is not None
    assert "ABC Public School" in notice.copy_text
    assert "Rahul" in notice.copy_text
    assert "Meera" not in notice.copy_text


def test_low_stock_out_of_stock_and_preview_cap(fresh_db):
    for i in range(18):
        book_service.add_book({"title": f"Test Book {i:02d}", "author": "Author", "category": "Science", "total_quantity": 2})
    book_service.add_book({"title": "Zero Copy Book", "author": "Author", "category": "Science", "total_quantity": 0})

    out = assistant_service.handle_query("out of stock books")
    assert any(r["title"] == "Zero Copy Book" for r in out.rows)

    low = assistant_service.handle_query("low stock books")
    assert len(low.rows) == 15
    assert len(low.export_rows) == 19

    custom = assistant_service.handle_query("low stock under 1")
    assert len(custom.export_rows) == 1


def test_summary_student_lookup_most_issued_recommendations_and_help(fresh_db, sample_book, sample_student):
    from services import issue_service
    b2 = book_service.add_book({"title": "Higher Algebra", "author": "Hall", "category": "Academic", "total_quantity": 3})
    b3 = book_service.add_book({"title": "Python Crash Course", "author": "Eric", "category": "Computer Science", "total_quantity": 4})
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2026-07-01", "2026-07-08")
    issue_service.issue_book(sample_student["id"], b2, "2026-07-01", "2026-07-08")

    summary = assistant_service.handle_query("today summary")
    assert "Total Books" in summary.reply or "books" in summary.reply.lower()

    stu = assistant_service.handle_query("what books does STU001 have")
    assert "Rahul" in stu.reply
    assert len(stu.rows) == 2

    top = assistant_service.handle_query("most issued books")
    assert len(top.rows) >= 2

    rec = assistant_service.handle_query("recommend books like Mathematics")
    assert any(r["title"] == "Higher Algebra" for r in rec.rows)

    topic = assistant_service.handle_query("coding books")
    assert any(r["title"] == "Python Crash Course" for r in topic.rows)

    help_res = assistant_service.handle_query("how do I import excel")
    assert "excel" in help_res.reply.lower()
```

- [ ] **Step 2: Run tests to verify new read tests fail**

Run: `pytest tests/test_assistant_service.py -v`
Expected: FAIL on the 4 newly added tests

- [ ] **Step 3: Implement all read intents in `services/assistant_service.py`**

Add read-intent extraction helpers (`_extract_class_division`, `_extract_threshold`, `_query_issues_filtered`) and handlers (`_handle_overdue_notice`, `_handle_overdue`, `_handle_pending`, `_handle_student_lookup`, `_handle_out_of_stock`, `_handle_low_stock`, `_handle_summary`, `_handle_most_issued`, `_handle_recommendations`, `_handle_help`, `_handle_book_search`) wired in priority order inside `handle_query()`. Ensure `rows` is always sliced to `[:MAX_PREVIEW_ROWS]` while `export_rows` preserves all rows.

- [ ] **Step 4: Run tests to verify Task 2 passes**

Run: `pytest tests/test_assistant_service.py -v`
Expected: 9 passed

- [ ] **Step 5: Commit Task 2**

```bash
git add services/assistant_service.py tests/test_assistant_service.py
git commit -m "feat(assistant): implement offline read intents, notices, recommendations, and help"
```

---

### Task 3: Confirmed Write Intents (Issue, Return, Quick Add Book, Quick Add Student), Disambiguation & `execute_action()`

**Files:**
- Modify: `services/assistant_service.py`
- Modify: `tests/test_assistant_service.py`

**Interfaces:**
- Consumes: Task 1–2 helpers + `services.issue_service.issue_book`, `services.issue_service.return_book`, `services.book_service.add_book`, `services.student_service.add_student`, `services.ServiceError`
- Produces:
  - Write intent routing inside `handle_query(text: str) -> AssistantResponse` returning `PendingAction` or disambiguation `choices` (capped at 6) — NEVER mutating the database during `handle_query`.
  - `execute_action(action: PendingAction) -> AssistantResponse` — calls the corresponding existing service function, catches `ServiceError` and returns `AssistantResponse(reply=str(exc), ok=False)`.

- [ ] **Step 1: Write failing tests for all 4 write intents, disambiguation, and error handling**

Append to `tests/test_assistant_service.py`:
```python
def test_issue_single_match_creates_pending_action_and_executes(fresh_db, sample_book, sample_student):
    res = assistant_service.handle_query("issue Mathematics to STU001")
    assert res.pending_action is not None
    assert res.pending_action.kind == "issue"
    assert res.pending_action.fields["student_id"] == sample_student["id"]
    assert res.pending_action.fields["book_id"] == sample_book["id"]
    # handle_query must NEVER mutate the DB before confirmation
    assert book_service.get_book(sample_book["id"])["available_quantity"] == 5

    done = assistant_service.execute_action(res.pending_action)
    assert done.ok is True
    assert book_service.get_book(sample_book["id"])["available_quantity"] == 4

    # Re-executing duplicate active issue returns ok=False with friendly error
    dup = assistant_service.execute_action(res.pending_action)
    assert dup.ok is False
    assert "already" in dup.reply.lower()


def test_issue_two_sided_disambiguation_resolves_step_by_step(fresh_db):
    s1 = student_service.add_student({"student_code": "STU101", "name": "Rahul Sharma", "class_name": "10", "division": "A"})
    student_service.add_student({"student_code": "STU102", "name": "Rahul Verma", "class_name": "9", "division": "B"})
    b1 = book_service.add_book({"title": "Physics Vol 1", "author": "Verma", "category": "Science", "total_quantity": 3})
    book_service.add_book({"title": "Physics Vol 2", "author": "Verma", "category": "Science", "total_quantity": 3})

    step1 = assistant_service.handle_query("issue Physics to Rahul")
    assert step1.pending_action is None
    assert len(step1.choices) == 2
    assert step1.choices[0].query_override is not None

    step2 = assistant_service.handle_query(step1.choices[0].query_override)
    assert step2.pending_action is None
    assert len(step2.choices) == 2

    choice_b1 = next(c for c in step2.choices if "Vol 1" in c.label)
    if choice_b1.resolved_action is not None:
        action = choice_b1.resolved_action
    else:
        step3 = assistant_service.handle_query(choice_b1.query_override)
        action = step3.pending_action
    assert action is not None and action.kind == "issue"
    assert action.fields["student_id"] == s1
    assert action.fields["book_id"] == b1


def test_return_single_and_multi_issue_disambiguation(fresh_db, sample_book, sample_student):
    from services import issue_service
    b2 = book_service.add_book({"title": "Chemistry", "author": "Morrison", "category": "Science", "total_quantity": 2})
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2026-07-01", "2026-07-08")
    issue_service.issue_book(sample_student["id"], b2, "2026-07-01", "2026-07-08")

    amb = assistant_service.handle_query("return STU001 book")
    assert amb.pending_action is None
    assert len(amb.choices) == 2

    chosen = amb.choices[0].resolved_action
    assert chosen is not None and chosen.kind == "return"
    done = assistant_service.execute_action(chosen)
    assert done.ok is True


def test_quick_add_book_and_student_bare_and_parsed(fresh_db):
    bare_book = assistant_service.handle_query("add book")
    assert bare_book.pending_action is not None
    assert bare_book.pending_action.kind == "add_book"
    assert bare_book.pending_action.fields["total_quantity"] == 1

    parsed_book = assistant_service.handle_query(
        "add book Clean Code by Robert Martin category Computer Science qty 4 price 450.50 stock STK-99"
    )
    f = parsed_book.pending_action.fields
    assert f["title"] == "Clean Code"
    assert f["author"] == "Robert Martin"
    assert f["category"] == "Computer Science"
    assert f["total_quantity"] == 4
    assert float(f["price"]) == 450.50
    assert f["stock_no"] == "STK-99"
    done_b = assistant_service.execute_action(parsed_book.pending_action)
    assert done_b.ok is True
    assert len(book_service.get_books("Clean Code")) == 1

    bare_stu = assistant_service.handle_query("add student")
    assert bare_stu.pending_action is not None
    assert bare_stu.pending_action.kind == "add_student"

    parsed_stu = assistant_service.handle_query("add student STU055 Arjun Patel class 8 B")
    sf = parsed_stu.pending_action.fields
    assert sf["student_code"] == "STU055"
    assert sf["name"] == "Arjun Patel"
    assert sf["class_name"] == "8"
    assert sf["division"] == "B"
    done_s = assistant_service.execute_action(parsed_stu.pending_action)
    assert done_s.ok is True

    # Duplicate student code fails gracefully
    dup_s = assistant_service.execute_action(parsed_stu.pending_action)
    assert dup_s.ok is False
```

- [ ] **Step 2: Run tests to verify new write tests fail**

Run: `pytest tests/test_assistant_service.py -v`
Expected: FAIL on the 4 newly added write tests

- [ ] **Step 3: Implement write intent parsers, disambiguation, and `execute_action()` in `services/assistant_service.py`**

Implement:
- `_handle_issue_intent(raw_text, norm_text)`: parses `issue/give/lend <book> to <student>` (and reversed `give <student> <book>` when student token is clearly a student code), resolves student (active only) and book (active & available), disambiguates student first (building `query_override=f"issue {book_part} to {st['student_code']}"`), then disambiguates book (providing `resolved_action=PendingAction("issue", ...)` directly on each choice), or returns `PendingAction("issue", ...)` with default `issue_date=today`, `due_date=today + default_due_days`.
- `_handle_return_intent(raw_text, norm_text)`: parses student and/or book fragments, finds active `ISSUED` records matching them; 1 match → `PendingAction("return", ...)`; 2–6 matches → `ActionChoice` list with `resolved_action=PendingAction("return", ...)`.
- `_handle_add_book_intent(raw_text)`: supports bare `"add book"` and structured fields (`by <author>`, `category/cat <cat>`, `qty/quantity/copies <n>`, `price <p>`, `stock/stock no <stk>`) → returns `PendingAction("add_book", ...)`.
- `_handle_add_student_intent(raw_text)`: supports bare `"add student"` and structured fields (`<code?> <name> [class <c>] [div/division <d>]`) → returns `PendingAction("add_student", ...)`.
- `execute_action(action: PendingAction) -> AssistantResponse`: validates/dispatches to `issue_service.issue_book`, `issue_service.return_book`, `book_service.add_book`, `student_service.add_student`; catches `ServiceError` and returns `AssistantResponse(reply=str(exc), ok=False)`.

- [ ] **Step 4: Run tests to verify Task 3 passes**

Run: `pytest tests/test_assistant_service.py -v`
Expected: 13 passed

- [ ] **Step 5: Commit Task 3**

```bash
git add services/assistant_service.py tests/test_assistant_service.py
git commit -m "feat(assistant): add confirmed issue, return, and quick-add write intents"
```

---

### Task 4: Docked Right-Side `AssistantDrawer` UI

**Files:**
- Create: `ui/assistant_drawer.py`
- Create: `tests/test_assistant_ui.py`

**Interfaces:**
- Consumes: `services.assistant_service` (`AssistantResponse`, `PendingAction`, `ActionChoice`, `handle_query`, `execute_action`), `services.excel_service.export_rows`, `app.config.COLORS`, `ui.theme`, `ui.workers.run_worker`
- Produces in `ui/assistant_drawer.py`:
  - `class AssistantDrawer(QFrame)`:
    - `__init__(self, main_window, parent=None)`
    - Fixed width `360px` (`setFixedWidth(360)`), `objectName = "assistantDrawer"`
    - `closed = Signal()` (emitted when Close button or `Esc` hides the drawer)
    - `focus_input() -> None`
    - `clear_chat() -> None`
    - `submit_query(text: str) -> None`
    - Internal `_ConfirmationCard(QFrame)` supporting all 4 `PendingAction.kind` layouts (`issue`, `return`, `add_book`, `add_student`) with editable fields, inline error label, Confirm/Cancel buttons, keeping fields editable on `ok=False`, disabling controls on success/cancel, and calling `main_window.refresh_all()` after successful write.

- [ ] **Step 1: Write failing offscreen Qt tests for `AssistantDrawer`**

In `tests/test_assistant_ui.py`, add tests (using `QT_QPA_PLATFORM=offscreen` and a lightweight `FakeMainWindow` stub with `refresh_all()` and `navigate_to_page()`):
```python
def test_drawer_quick_query_and_welcome(qt_app, fresh_db, sample_book, sample_student):
    drawer = AssistantDrawer(fake_window)
    assert drawer.width() == 360
    drawer.submit_query("summary")
    # Assistant bubble added and input cleared
    assert drawer.input_box.text() == ""
    assert drawer.message_count() >= 3  # welcome + user + assistant


def test_drawer_confirmation_card_executes_and_handles_error_retry(qt_app, fresh_db, sample_book, sample_student):
    drawer = AssistantDrawer(fake_window)
    drawer.submit_query("add student STU001 Duplicate Name class 10 A")
    card = drawer.last_confirmation_card()
    assert card is not None
    # Confirming duplicate STU001 fails inline and keeps Confirm enabled for retry
    card.confirm_btn.click()
    assert card.confirm_btn.isEnabled()
    assert "already exists" in card.status_label.text().lower()

    # Fixing student_code on the card and clicking Confirm succeeds and refreshes MainWindow
    card.field_widgets["student_code"].setText("STU099")
    card.confirm_btn.click()
    assert not card.confirm_btn.isEnabled()
    assert fake_window.refresh_calls >= 1
    assert student_service.get_students("STU099")
```

- [ ] **Step 2: Run UI tests to verify they fail**

Run: `pytest tests/test_assistant_ui.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ui.assistant_drawer'`

- [ ] **Step 3: Implement `ui/assistant_drawer.py`**

Implement `AssistantDrawer(QFrame)` and `_ConfirmationCard(QFrame)`:
- Light-mode styling using `COLORS` (`#FFFFFF` drawer background, `#E5E7EB` left border, `#2563EB` user bubbles with white text, `#F8FAFC`/`#FFFFFF` assistant cards with `#111827` text).
- Header: `"Library Assistant"` + `"Offline"` pill + `Clear` + `×` Close.
- Quick-prompt chips (2 compact rows): `Overdue Books`, `Today's Summary`, `Low Stock`, `Overdue Notice`, `Add Book`, `Help`.
- Scrollable message list (`QScrollArea` auto-scrolling to bottom via `QTimer.singleShot(0, ...)`).
- Renders optional compact preview `QTableWidget` (up to 15 rows, read-only), copyable `QPlainTextEdit` + `Copy` button (`QApplication.clipboard().setText(...)`), clickable `ActionChoice` buttons (dispatching either `resolved_action` directly into a new confirmation card or calling `submit_query(choice.query_override)`), `Export to Excel` button (`run_worker(self, excel_service.export_rows, ...)`), `Open <Page>` button (`main_window.navigate_to_page(page_idx)`), and `_ConfirmationCard`.
- `keyPressEvent` handles `Qt.Key_Escape` by hiding the drawer and emitting `closed`.

- [ ] **Step 4: Run UI tests to verify Task 4 passes**

Run: `pytest tests/test_assistant_ui.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit Task 4**

```bash
git add ui/assistant_drawer.py tests/test_assistant_ui.py
git commit -m "feat(ui): add docked right-side AssistantDrawer with inline confirmation cards"
```

---

### Task 5: `MainWindow` Integration (`Ctrl+K`, Top-Bar Toggle, Navigation) & Full Regression Verification

**Files:**
- Modify: `ui/main_window.py`
- Modify: `tests/test_assistant_ui.py`

**Interfaces:**
- Consumes: `ui.assistant_drawer.AssistantDrawer`
- Produces on `MainWindow`:
  - `self.assistant_btn: QPushButton` (checkable top-bar button `"Assistant (Ctrl+K)"`)
  - `self.assistant_drawer: AssistantDrawer` (added to `body` `QHBoxLayout`, initially hidden)
  - `self.assistant_shortcut: QShortcut` (`Ctrl+K`)
  - `toggle_assistant(show: bool | None = None) -> None`
  - `navigate_to_page(index: int, search_text: str = None) -> None`

- [ ] **Step 1: Write failing integration tests for `MainWindow` + `AssistantDrawer`**

Append to `tests/test_assistant_ui.py`:
```python
def test_main_window_assistant_toggle_and_navigation(qt_app, fresh_db, sample_book, sample_student):
    from ui.main_window import MainWindow
    win = MainWindow()
    assert not win.assistant_drawer.isVisible()
    assert not win.assistant_btn.isChecked()

    win.toggle_assistant()
    assert win.assistant_drawer.isVisible()
    assert win.assistant_btn.isChecked()

    win.navigate_to_page(1)
    assert win.stack.currentIndex() == 1

    win.toggle_assistant(False)
    assert not win.assistant_drawer.isVisible()
    assert not win.assistant_btn.isChecked()
    win.close()
```

- [ ] **Step 2: Run integration test to verify it fails**

Run: `pytest tests/test_assistant_ui.py::test_main_window_assistant_toggle_and_navigation -v`
Expected: FAIL with `AttributeError: 'MainWindow' object has no attribute 'assistant_drawer'`

- [ ] **Step 3: Wire `AssistantDrawer` into `ui/main_window.py`**

In `ui/main_window.py`:
- Import `QKeySequence`, `QShortcut` from `PySide6.QtGui` and `AssistantDrawer` from `ui.assistant_drawer`.
- In `_build_top_bar()`, add checkable `self.assistant_btn` (`"Assistant  Ctrl+K"`, subtle `#EFF6FF`/`#2563EB` pill style, connected to `self.toggle_assistant`) before `logo_small`.
- In `__init__()`, instantiate `self.assistant_drawer = AssistantDrawer(self)`, `setVisible(False)`, connect `closed` signal to sync `self.assistant_btn.setChecked(False)`, add to `body` after `self._build_content()`, and register `QShortcut(QKeySequence("Ctrl+K"), self)` connected to `self.toggle_assistant`.
- Implement `toggle_assistant(self, show: bool | None = None)` and `navigate_to_page(self, index: int, search_text: str = None)`.

- [ ] **Step 4: Run full verification suite**

Run: `pytest tests/test_assistant_service.py tests/test_assistant_ui.py -v`
Expected: all assistant unit + UI tests PASS

Run: `pytest -m "not slow" -q`
Expected: full regression suite PASS with 0 failures

- [ ] **Step 5: Commit Task 5**

```bash
git add ui/main_window.py tests/test_assistant_ui.py docs/superpowers/specs/2027-01-02-librarian-assistant-design.md docs/superpowers/plans/2027-01-02-librarian-assistant.md
git commit -m "feat(ui): integrate docked Librarian Assistant drawer and Ctrl+K shortcut into MainWindow"
```
