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


def test_issue_single_match_creates_pending_action_and_executes(
    fresh_db, sample_book, sample_student
):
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
    s1 = student_service.add_student(
        {"student_code": "STU101", "name": "Rahul Sharma", "class_name": "10", "division": "A"}
    )
    student_service.add_student(
        {"student_code": "STU102", "name": "Rahul Verma", "class_name": "9", "division": "B"}
    )
    b1 = book_service.add_book(
        {"title": "Physics Vol 1", "author": "Verma", "category": "Science", "total_quantity": 3}
    )
    book_service.add_book(
        {"title": "Physics Vol 2", "author": "Verma", "category": "Science", "total_quantity": 3}
    )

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


def test_return_single_and_multi_issue_disambiguation(
    fresh_db, sample_book, sample_student
):
    from services import issue_service

    b2 = book_service.add_book(
        {"title": "Chemistry", "author": "Morrison", "category": "Science", "total_quantity": 2}
    )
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


def test_book_search_and_recommendation_export_columns_align(fresh_db, sample_student):
    from services import issue_service

    b1 = book_service.add_book(
        {
            "title": "Alpha Guide",
            "author": "Alice",
            "category": "Computer Science",
            "total_quantity": 7,
            "price": 325.5,
            "stock_no": "STK-77",
        }
    )
    b2 = book_service.add_book(
        {
            "title": "Beta Guide",
            "author": "Bob",
            "category": "Computer Science",
            "total_quantity": 3,
            "price": 199.0,
            "stock_no": "STK-88",
        }
    )
    issue_service.issue_book(sample_student["id"], b1, "2026-07-01", "2026-07-08")
    issue_service.issue_book(sample_student["id"], b2, "2026-07-01", "2026-07-08")

    search = assistant_service.handle_query("Alpha Guide")
    assert len(search.export_rows) == 1
    vals = list(search.export_rows[0].values())
    assert len(vals) == len(search.export_columns) == 8
    assert vals[0] == b1
    assert vals[1] == "Alpha Guide"
    assert vals[2] == "Alice"
    assert vals[3] == "Computer Science"
    assert vals[4] == 7
    assert vals[5] == 6
    assert vals[6] == "STK-77"
    assert float(vals[7]) == 325.5

    rec = assistant_service.handle_query("recommend books like Alpha Guide")
    assert len(rec.export_rows) >= 1
    rec_vals = list(rec.export_rows[0].values())
    assert len(rec_vals) == len(rec.export_columns) == 5


def test_class_division_a_filter_works(fresh_db, sample_book, sample_student):
    from services import issue_service

    s_b = student_service.add_student(
        {"student_code": "STU002", "name": "DivB Student", "class_name": "10", "division": "B"}
    )
    issue_service.issue_book(sample_student["id"], sample_book["id"], "2020-01-01", "2020-01-08")
    issue_service.issue_book(s_b, sample_book["id"], "2020-01-01", "2020-01-08")

    ov = assistant_service.handle_query("overdue books class 10 A")
    assert len(ov.rows) == 1
    assert ov.rows[0]["student_code"] == "STU001"

    notice = assistant_service.handle_query("draft overdue notice for class 10 A")
    assert notice.copy_text is not None
    assert "Rahul" in notice.copy_text
    assert "DivB Student" not in notice.copy_text


def test_write_parsers_handle_articles_typos_greedy_to_and_read_give_me(
    fresh_db, sample_book, sample_student
):
    from services import issue_service

    add_a = assistant_service.handle_query("add a book Clean Code")
    assert add_a.pending_action is not None
    assert add_a.pending_action.kind == "add_book"
    assert add_a.pending_action.fields["title"] == "Clean Code"

    add_new = assistant_service.handle_query("add new student STU077 Maya class 7 A")
    assert add_new.pending_action is not None
    assert add_new.pending_action.kind == "add_student"
    assert add_new.pending_action.fields["student_code"] == "STU077"
    assert add_new.pending_action.fields["name"] == "Maya"
    assert add_new.pending_action.fields["class_name"] == "7"
    assert add_new.pending_action.fields["division"] == "A"

    typo_issue = assistant_service.handle_query("issu Mathematics to STU001")
    assert typo_issue.pending_action is not None
    assert typo_issue.pending_action.kind == "issue"

    book_service.add_book(
        {"title": "Guide to Python", "author": "Guido", "category": "Computer Science", "total_quantity": 2}
    )
    greedy = assistant_service.handle_query("issue Guide to Python to STU001")
    assert greedy.pending_action is not None
    assert greedy.pending_action.kind == "issue"
    assert "Guide to Python" in greedy.pending_action.fields["book_label"]

    issue_service.issue_book(sample_student["id"], sample_book["id"], "2020-01-01", "2020-01-08")
    typo_ret = assistant_service.handle_query("retrn STU001")
    assert typo_ret.pending_action is not None
    assert typo_ret.pending_action.kind == "return"

    read_ov = assistant_service.handle_query("give me overdue books")
    assert read_ov.pending_action is None
    assert len(read_ov.rows) == 1

    read_sum = assistant_service.handle_query("give me today summary")
    assert read_sum.pending_action is None
    assert "Total Books" in read_sum.reply


def test_possessive_return_with_book_title(fresh_db, sample_book, sample_student):
    from services import issue_service

    issue_service.issue_book(sample_student["id"], sample_book["id"], "2026-07-01", "2026-07-08")

    r1 = assistant_service.handle_query("return STU001's Mathematics book")
    assert r1.pending_action is not None
    assert r1.pending_action.kind == "return"

    r2 = assistant_service.handle_query("return Rahul's Mathematics")
    assert r2.pending_action is not None
    assert r2.pending_action.kind == "return"


def test_recommendations_skip_blank_category_and_author_fallback(fresh_db):
    book_service.add_book({"title": "Unclassified One", "total_quantity": 2})
    book_service.add_book({"title": "Unclassified Two", "total_quantity": 2})

    rec = assistant_service.handle_query("recommend books like Unclassified One")
    assert not any(r["title"] == "Unclassified Two" for r in rec.rows)


def test_student_history_not_broken_by_has_substring_in_name(fresh_db, sample_book):
    from services import issue_service

    sid = student_service.add_student(
        {"student_code": "STU088", "name": "Subhash", "class_name": "9", "division": "A"}
    )
    iid = issue_service.issue_book(sid, sample_book["id"], "2026-07-01", "2026-07-08")
    issue_service.return_book(iid, "2026-07-05")

    res = assistant_service.handle_query("history of Subhash")
    assert any(r["status"] == "RETURNED" for r in res.rows)


def test_quoted_destructive_blocked_and_how_to_help_reachable(fresh_db, sample_student):
    for prompt in ('"delete" STU001', "run promotion"):
        res = assistant_service.handle_query(prompt)
        assert res.pending_action is None
        assert "disabled" in res.reply.lower() or "cannot" in res.reply.lower()

    h_restore = assistant_service.handle_query("how do I restore backup")
    assert h_restore.pending_action is None
    assert "disabled" not in h_restore.reply.lower()
    assert "settings" in h_restore.reply.lower()

    h_promote = assistant_service.handle_query("how do I promote students")
    assert h_promote.pending_action is None
    assert "disabled" not in h_promote.reply.lower()
    assert "student management" in h_promote.reply.lower()
