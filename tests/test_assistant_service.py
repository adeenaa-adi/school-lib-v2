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
