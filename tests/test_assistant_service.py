"""Unit tests for the offline Smart Librarian Assistant service."""

from services import assistant_service, book_service, student_service


def test_normalize_preserves_codes_numbers_and_fixes_typos():
    norm = assistant_service.normalize_query("overdu boks clas 10")
    assert "overdue" in norm
    assert "books" in norm
    assert "class" in norm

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


def test_safety_guard_blocks_destructive_prompts_including_typos(
    fresh_db, sample_book, sample_student
):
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
        assert (
            "cannot" in res.reply.lower()
            or "disabled" in res.reply.lower()
            or "screen" in res.reply.lower()
        )
    assert book_service.get_book(sample_book["id"]) is not None
    assert student_service.get_student(sample_student["id"]) is not None


def test_resolve_entities_fts_and_fuzzy_fallback(fresh_db, sample_book, sample_student):
    assert assistant_service.resolve_students("STU001")[0]["id"] == sample_student["id"]
    assert assistant_service.resolve_students("rahl")[0]["id"] == sample_student["id"]
    assert assistant_service.resolve_books("mathematcs")[0]["id"] == sample_book["id"]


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

    s2_id = student_service.add_student(
        {"student_code": "STU002", "name": "Meera", "class_name": "9", "division": "B"}
    )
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
        book_service.add_book(
            {"title": f"Test Book {i:02d}", "author": "Author", "category": "Science", "total_quantity": 2}
        )
    book_service.add_book(
        {"title": "Zero Copy Book", "author": "Author", "category": "Science", "total_quantity": 0}
    )

    out = assistant_service.handle_query("out of stock books")
    assert any(r["title"] == "Zero Copy Book" for r in out.rows)

    low = assistant_service.handle_query("low stock books")
    assert len(low.rows) == 15
    assert len(low.export_rows) == 19

    custom = assistant_service.handle_query("low stock under 1")
    assert len(custom.export_rows) == 1


def test_summary_student_lookup_most_issued_recommendations_and_help(
    fresh_db, sample_book, sample_student
):
    from services import issue_service

    b2 = book_service.add_book(
        {"title": "Higher Algebra", "author": "Hall", "category": "Academic", "total_quantity": 3}
    )
    book_service.add_book(
        {"title": "Python Crash Course", "author": "Eric", "category": "Computer Science", "total_quantity": 4}
    )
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
