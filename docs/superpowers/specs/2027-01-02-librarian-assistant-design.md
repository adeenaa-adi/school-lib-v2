# Offline Smart Librarian Assistant — Design Spec

**Date:** 2027-01-02
**Target Hardware:** Low-end / Pentium-class Windows school PCs (4 GB RAM, no GPU, 100% offline)
**Scope:** New local assistant service (`services/assistant_service.py`), docked right-side drawer UI (`ui/assistant_drawer.py`), `MainWindow` integration (`ui/main_window.py`), and unit tests (`tests/test_assistant_service.py`). No database schema changes and no new third-party dependencies.

---

## 1. Intent & Why

School librarians using this desktop app on low-end offline PCs want a fast, conversational helper to answer everyday library questions ("who has overdue books in Class 10?", "do we have Python books?", "what does Rahul have?") and perform high-frequency tasks (issuing, returning, quick-adding books/students) without clicking through multiple screens or needing an internet connection or a heavy GPU/LLM.

Success means:
- Answers return in **< 50 ms** on a Pentium PC with **0 MB** of extra model downloads or dependencies.
- Every number, student record, and book availability count comes directly from SQLite via the existing service layer (**zero hallucination**).
- Every database write is strictly gated behind an explicit **inline confirmation card** inside the drawer.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **100% offline, zero new dependencies:** Pure Python stdlib + existing SQLite FTS5 trigram indexes (`books_fts`, `students_fts`).
- **Typo-tolerant & topic-aware understanding:** Handles common misspellings (e.g. `"overdu boks clas 10"`, `"pyton crsh"`) and school-library synonyms/topics (e.g. `"coding"` → Computer Science, `"maths"` → Mathematics, `"bio"` → Biology).
- **Docked pop-out right drawer** inside `MainWindow` (toggled from top bar or `Ctrl+K`), usable alongside every page without losing context.
- **Read queries + 4 confirmed write actions:** Issue Book, Return Book, Quick Add Book, Quick Add Student.
- **Actionable replies:** Copyable overdue notices, Excel export of query results, one-click navigation links to relevant pages, and book recommendations from co-borrowing history.

### Non-Goals
- No bundled local LLM / ONNX / `numpy` / `scikit-learn` (explicitly excluded by `school_library_management_onefile.spec` to keep standalone builds lean).
- No chat history persistence across app restarts (fresh session on each launch; no new DB tables).
- No destructive actions from chat: deleting books/students, restoring backups, and running year-end promotion are **never** executed from chat (the assistant refuses and directs the librarian to the appropriate screen).
- No direct SQL writes from the assistant — all mutations go through `issue_service`, `book_service`, and `student_service`.

### Anti-Goals (Failure Modes to Prevent)
- Silently mutating the database without an explicit user click on **Confirm**.
- Freezing the UI on large libraries (10k–100k rows) during fuzzy search.
- Breaking the Light Mode styling when Windows is in Dark Mode.
- Hallucinating or guessing book quantities, student names, or overdue counts.

---

## 3. Approaches Considered

| Approach | Summary | Trade-offs | Decision |
|---|---|---|---|
| **Approach 1 (Selected)** | Pure-Python intent router + FTS5/fuzzy/TF-IDF matcher + **inline confirmation cards** inside a 360px docked right drawer | 0 MB extra, <50 ms on Pentium, 100% unit-testable, smooth in-drawer UX for all 4 write actions; adds a small inline form card for Quick Add | **Picked by user** |
| **Approach 2** | Same pure-Python engine, but Quick Add opens pre-filled `BookFormDialog` / `StudentFormDialog` center modals | Reuses existing modal widgets, but interrupts the side-drawer flow with modal popups | Rejected |
| **Approach 3** | Bundled `scikit-learn` / ONNX mini-embedding model | Adds 60–150 MB to `.exe` (conflicting with `numpy`/`scipy` excludes) and slows startup on Pentium PCs | Dropped |

---

## 4. Architecture & Data Contracts

### 4.1 Module Boundaries
- `services/assistant_service.py` — Pure business/NLP logic (no PySide6 imports). Stateless per query (except optional lightweight in-memory fuzzy index cache invalidated when DB counts/timestamps change).
- `ui/assistant_drawer.py` — Docked PySide6 right-side widget (`AssistantDrawer(QFrame)`), renders messages, compact tables, clickable candidate chips, inline confirmation cards, and quick-action buttons.
- `ui/main_window.py` — Adds top-bar `Assistant` toggle button (`Ctrl+K` shortcut via `QShortcut`), embeds `AssistantDrawer` in the right side of the main `body` `QHBoxLayout` (hidden by default), and exposes `navigate_to_page(index, search_text=None)` / `refresh_all()` hooks for drawer links and completed writes.

### 4.2 Structured Response Contract (`services/assistant_service.py`)
All calls to `handle_query(text: str) -> AssistantResponse` and `execute_action(action: PendingAction) -> AssistantResponse` return dataclasses:

- `AssistantResponse`:
  - `reply: str` — concise plain-text answer.
  - `rows: list[dict]` — optional compact result rows (capped at 15 shown in chat; full rows stored in `export_rows` / `export_columns` when exportable).
  - `columns: list[str]` — display headers for `rows` (parallel to `row_keys: list[str]`).
  - `row_keys: list[str]` — dict keys matching `columns`.
  - `copy_text: str | None` — optional ready-to-copy block (e.g. overdue reminder notice).
  - `export_title: str | None`, `export_columns: list[str]`, `export_rows: list[dict]` — when present, drawer renders an **Export to Excel** button that runs `excel_service.export_rows` via `ui.workers.run_worker`.
  - `nav_target: tuple[int, str] | None` — optional `(page_index, button_label)` to jump straight to a screen (e.g. `(4, "Open Return Book")`).
  - `choices: list[ActionChoice]` — clickable disambiguation buttons when a student, book, or active issue matches multiple candidates (capped at 6 choices; clicking a choice submits a deterministic follow-up or resolves the pending action directly).
  - `pending_action: PendingAction | None` — when present, drawer renders an inline confirmation card.
- `ActionChoice`:
  - `label: str` — human-readable label (e.g. `"Rahul Kumar (STU013 · 10 A)"`).
  - `query_override: str | None` — follow-up query or resolved `PendingAction` payload (`resolved_action: PendingAction | None`).
- `PendingAction`:
  - `kind: Literal["issue", "return", "add_book", "add_student"]`
  - `summary: str` — one-line summary shown in the card header.
  - `fields: dict` — pre-filled values for the card:
    - `issue`: `student_id`, `student_label`, `book_id`, `book_label`, `issue_date` (default today), `due_date` (default today + `default_due_days` setting), `remarks` (editable optional text).
    - `return`: `issue_id`, `student_label`, `book_label`, `issue_date`, `due_date`, `overdue_days`, `return_date` (default today, editable), `remarks` (editable optional text).
    - `add_book`: `title`, `author`, `category`, `total_quantity` (default `1` if omitted), `price` (default `0.0`), `stock_no` (default `""`). All fields editable on the card before clicking Confirm.
    - `add_student`: `student_code`, `name`, `class_name`, `division`. All fields editable on the card before clicking Confirm.

---

## 5. NLP, Typo Correction & Search Strategy

1. **Normalization & Typo Tolerance:**
   - Lowercase, trim punctuation, collapse spaces.
   - Normalize domain keywords via `difflib.get_close_matches` (cutoff `0.78`) against a curated ~60-word library vocabulary (`overdue`, `pending`, `return`, `issue`, `borrow`, `student`, `book`, `books`, `author`, `category`, `available`, `stock`, `summary`, `today`, `week`, `month`, `popular`, `most`, `recommend`, `notice`, `reminder`, `add`, `create`, `help`, `backup`, `export`, `promote`, `class`, `division`, `price`, `quantity`, `qty`, `delete`, etc.) — **never** mutating student codes (`STU013`), numeric tokens, or quoted phrases.
   - Expand a built-in **topic/synonym dictionary** (e.g. `math/maths -> Mathematics`, `coding/programming/cs/python/java -> Computer Science`, `physics/chemistry/bio/biology -> Science`, `novel/story/stories -> Fiction`, `grammar -> English`, `atlas/maps -> Geography`, `dict/dictionary -> Reference`).

2. **Intent Routing (Priority Order):**
   1. **Safety block:** Destructive intents (`delete`, `remove`, `drop`, `restore`, `promote`, `rollover`, `graduate`, `clear database`) → polite refusal explaining where in the UI to perform it safely.
   2. **Write intents** (always return `PendingAction` or disambiguation `choices`, never write directly):
      - `issue`: patterns like `issue <book> to <student>` or `give <student> <book>` (also accepts reversed order if one side clearly matches a student code/name and the other matches a book).
      - `return`: patterns like `return <student>'s book`, `return <book> from <student>`, `return <student>`, `return <book>`.
      - `add_book`: patterns like `add book <title> [by <author>] [category <cat>] [qty/copies <n>] [price <p>] [stock <stk>]` (even bare `"add book"` opens a blank editable Quick Add Book card inside the drawer!).
      - `add_student`: patterns like `add student <code?> <name> [class <c>] [div/division <d>]` (even bare `"add student"` opens a blank editable Quick Add Student card!).
   3. **Read intents:**
      - `overdue_notice`: *"draft/write/create overdue notice/reminder [for class X / for student Y]"* → generates a clean formatted notice using `school_name` and `library_name` from `settings`, with `copy_text` ready for WhatsApp/print.
      - `overdue`: *"overdue [books] [class X] [student Y]"* → queries `issue_service.get_overdue_books()` with optional class/student filtering.
      - `pending`: *"pending returns / currently issued [for class X / student Y]"*.
      - `student_lookup`: *"what books does <student> have / student <code or name> / history of <student>"* → shows student details, pending count, active loans, and recent history.
      - `low_stock` / `out_of_stock`: *"out of stock / unavailable books"* (`available_quantity = 0`) and *"low stock books"* (`available_quantity <= 2` active books — builder call, configurable via query like `"low stock under 5"`).
      - `summary`: *"summary / stats / today / this week / dashboard"* → uses `report_service.dashboard_summary()` + today's/week's issue & return counts.
      - `most_issued`: *"most issued / popular / top books"*.
      - `recommendations`: *"recommend books like <book>"* or *"suggest books for <student>"* → pure SQL co-borrowing query (`book_issues` self-join: students who borrowed X also borrowed Y, filtered to `status = 'ACTIVE'` and `available_quantity > 0`), falling back to same category/author if issue history is sparse.
      - `app_help`: *"how do I import excel / backup / restore / promote / shortcut / help"* → curated concise help snippets grounded in this app's real screens.
      - `book_search` (default fallback for general queries): FTS5 search (`book_service.get_books`) → topic/synonym search → pure-Python TF-IDF / fuzzy token-similarity fallback over active books (capped scan of up to 5,000 rows if FTS5 returns 0 matches, so Pentium latency stays < 50 ms even on massive databases).

3. **Entity Resolution & Disambiguation (for Issue / Return / Lookup):**
   - **Students:** exact uppercase `student_code` match first → `student_service.get_students(search=..., limit=20)` (FTS5) → fuzzy `SequenceMatcher` fallback over active students (capped scan).
   - **Books:** exact/substring FTS5 match (`book_service.get_books(..., limit=20)`) → fuzzy token + `SequenceMatcher` fallback over active books.
   - If **1 high-confidence match** → proceed directly to confirmation card.
   - If **2–6 matches** → return clickable `ActionChoice` buttons so the librarian picks the exact record in one click (no re-typing).
   - If **0 matches** → helpful message suggesting the closest matches or checking spelling.

---

## 6. UI & UX Specification (`ui/assistant_drawer.py` & `ui/main_window.py`)

### 6.1 Integration in `MainWindow`
- **Top bar:** Add a sleek `"Assistant (Ctrl+K)"` toggle button (checkable `QPushButton`) on the right side of `_build_top_bar()` before the school logo/date.
- **Shortcut:** Global `QShortcut(QKeySequence("Ctrl+K"), self)` toggles the drawer and focuses the chat input box when opened.
- **Layout:** Inside `MainWindow.__init__`, add `self.assistant_drawer = AssistantDrawer(self)` to `body` (`QHBoxLayout`) to the right of the content stack, fixed width `360px`, initially hidden (`setVisible(False)`). Minimum window width stays `1100px` (240px sidebar + 500px content + 360px drawer = 1100px — fits cleanly with zero horizontal overflow!).

### 6.2 Inside `AssistantDrawer`
- **Header:** `"Library Assistant"` title + `"Offline"` pill badge + **Clear** button + **Close (`×`)** button.
- **Quick-Prompt Chips** (2 compact rows at top, clickable):
  - `Overdue Books` · `Today's Summary` · `Low Stock` · `Overdue Notice` · `Add Book` · `Help`
- **Scrollable Chat Thread (`QScrollArea`):**
  - Clean light-mode bubbles matching `app/config.py` `COLORS`: user bubble right-aligned (`#2563EB` blue, white text), assistant bubble left-aligned (`#FFFFFF` card with `#E5E7EB` border, `#111827` dark text).
  - Assistant bubble optionally renders:
    - Compact inline preview table (up to 15 rows, read-only, crisp styling)
    - Copyable notice box (`QPlainTextEdit` read-only + **Copy** button)
    - Disambiguation chip buttons (`ActionChoice`)
    - Action footer buttons (**Export to Excel**, **Open <Page>**)
    - **Inline Confirmation Card** for `PendingAction`:
      - Highlighted `#F8FAFC` card with `#2563EB` left accent border.
      - Displays resolved fields (editable inputs for dates/remarks and for Quick Add Book / Student fields).
      - **Confirm** (primary) and **Cancel** (secondary) buttons; once clicked, buttons disable and show the outcome inline (success message or validation error from the service so the librarian can fix and retry).
- **Input Bar (bottom):** `QLineEdit` with placeholder `"Ask or type a command (e.g. overdue, issue...)"` + **Send** button (`Return` key submits).
- **Welcome Message:** Shown on first open and after Clear, listing 3–4 example prompts.
- **Post-Write Sync:** After any confirmed write succeeds, call `self.main_window.refresh_all()` so Dashboard, Books, Students, Return Book, and Reports immediately show the new data.

---

## 7. Calls Made by Designer (for User Review)

The following defaults were chosen to keep scope tight and practical — override any before we plan implementation:
1. **Drawer width:** `360px` (fits inside your existing `1100px` minimum window width alongside the 240px sidebar).
2. **Keyboard shortcut:** `Ctrl+K` to toggle drawer + focus input; `Esc` inside the drawer closes it.
3. **Chat persistence:** Fresh per session (in-memory only, clears on close, zero DB schema changes).
4. **Low-stock threshold:** `available_quantity <= 2` by default (can be overridden in the query, e.g. `"low stock under 5"`).
5. **Inline table cap:** Up to `15` rows shown inside a chat bubble, with an **Export to Excel** button exporting the full result set.
6. **Overdue notice format:** Plain-text school-branded notice (`school_name` / `library_name` + student list + due dates + overdue days) with a **Copy** button so it works cleanly for WhatsApp, email, or printing.
7. **Fuzzy scan cap:** FTS5 runs first (unlimited, < 5 ms); fuzzy fallback scans at most `5,000` active rows so even huge databases stay instant on Pentium CPUs.

---

## 8. Verification Plan (High-Level)

- Unit tests in `tests/test_assistant_service.py` covering:
  - Typo normalization & topic/synonym matching
  - Every read intent (overdue, class-filtered overdue, pending, book search, fuzzy typo book search, student lookup, low/out-of-stock, summary, most issued, co-borrowing recommendations, overdue notice drafting, app help)
  - All 4 write intents: single-match confirmation payload, multi-match disambiguation choices, `execute_action()` success + service validation errors (duplicate active issue, out-of-stock, duplicate student code, missing required fields)
  - Safety boundary: destructive prompts (`delete`, `restore`, `promote`) never return a `PendingAction` or mutate data
- Offscreen Qt smoke test verifying `MainWindow` + `AssistantDrawer` toggle, `Ctrl+K`, quick chips, confirmation card rendering, and Light Mode styling.
- Full `pytest -m "not slow"` regression check.
