"""Integration tests for services/student_service.py."""

import pytest

from app import config
from services import ServiceError, student_service


class TestStudentService:
    def test_add_valid_student(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "STU001",
            "name": "Rahul",
            "class_name": "10",
            "division": "A",
        })
        assert sid > 0
        student = student_service.get_student(sid)
        assert student["student_code"] == "STU001"
        assert student["name"] == "Rahul"
        assert student["status"] == config.STATUS_ACTIVE

    def test_add_duplicate_code_raises(self, fresh_db, sample_student):
        with pytest.raises(ServiceError, match="already exists"):
            student_service.add_student({
                "student_code": "STU001",
                "name": "Duplicate",
            })

    def test_add_student_without_code_raises(self, fresh_db):
        with pytest.raises(ServiceError, match="required"):
            student_service.add_student({
                "student_code": "",
                "name": "No Code",
            })

    def test_add_student_uppercases_code(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "  stu007  ", "name": "Lower",
        })
        assert student_service.get_student(sid)["student_code"] == "STU007"

    def test_add_duplicate_code_is_case_insensitive(self, fresh_db):
        student_service.add_student({"student_code": "STU001", "name": "First"})
        with pytest.raises(ServiceError, match="already exists"):
            student_service.add_student({"student_code": "stu001", "name": "Second"})

    def test_update_duplicate_code_is_case_insensitive(self, fresh_db):
        student_service.add_student({"student_code": "S1", "name": "First"})
        s2_id = student_service.add_student({"student_code": "S2", "name": "Second"})
        with pytest.raises(ServiceError, match="already exists"):
            student_service.update_student(s2_id, {
                "student_code": "s1", "name": "Second",
            })

    def test_import_matches_existing_code_case_insensitively(self, fresh_db):
        student_service.add_student({"student_code": "STU001", "name": "Alice"})
        result = student_service.import_students_batch([{
            "student_code": "stu001", "name": "Alice",
            "class_name": "", "division": "",
        }])
        assert result["skipped"] == 1
        assert result["imported"] == 0
        assert len(student_service.get_students()) == 1

    def test_import_batch_handles_duplicate_new_codes(self, fresh_db):
        result = student_service.import_students_batch([
            {"student_code": "DUP1", "name": "Alice", "class_name": "10", "division": "A"},
            {"student_code": "dup1", "name": "Alice", "class_name": "10", "division": "a"},
        ])
        assert result["imported"] == 1
        assert result["skipped"] == 1
        assert result["errors"] == 0

    def test_search_by_name(self, fresh_db):
        student_service.add_student({"student_code": "S1", "name": "Alpha"})
        student_service.add_student({"student_code": "S2", "name": "Beta"})
        students = student_service.get_students(search="Alpha")
        assert len(students) == 1

    def test_search_by_code(self, fresh_db):
        student_service.add_student({"student_code": "STU001", "name": "Rahul"})
        students = student_service.get_students(search="STU001")
        assert len(students) == 1

    def test_get_active_students(self, fresh_db, sample_student):
        active = student_service.get_active_students()
        codes = [s["student_code"] for s in active]
        assert "STU001" in codes

    def test_update_student(self, fresh_db, sample_student):
        student_service.update_student(sample_student["id"], {
            "student_code": "STU001",
            "name": "Rahul Updated",
            "class_name": "11",
            "division": "B",
        })
        updated = student_service.get_student(sample_student["id"])
        assert updated["name"] == "Rahul Updated"
        assert updated["class_name"] == "11"

    def test_update_duplicate_code_raises(self, fresh_db):
        student_service.add_student({"student_code": "S1", "name": "First"})
        s2_id = student_service.add_student({"student_code": "S2", "name": "Second"})
        with pytest.raises(ServiceError, match="already exists"):
            student_service.update_student(s2_id, {
                "student_code": "S1",
                "name": "Second",
            })

    def test_delete_student(self, fresh_db, sample_student):
        student_service.delete_student(sample_student["id"])
        assert student_service.get_student(sample_student["id"]) is None

    def test_delete_with_active_issue_raises(self, fresh_db, sample_issue):
        with pytest.raises(ServiceError, match="issued"):
            student_service.delete_student(sample_issue["student_id"])

    def test_get_pending_count(self, fresh_db, sample_issue):
        count = student_service.get_pending_count(sample_issue["student_id"])
        assert count == 1

    def test_get_student_history(self, fresh_db, sample_issue):
        history = student_service.get_student_history(sample_issue["student_id"])
        assert len(history) >= 1
        assert history[0]["book_title"] == sample_issue["book_title"]

    # -- Division uppercase tests -------------------------------------------

    def test_add_student_uppercases_division_a(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_A", "name": "Test A",
            "division": "a",
        })
        student = student_service.get_student(sid)
        assert student["division"] == "A"

    def test_add_student_uppercases_division_b(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_B", "name": "Test B",
            "division": "b",
        })
        student = student_service.get_student(sid)
        assert student["division"] == "B"

    def test_add_student_uppercases_division_multi_word(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_MW", "name": "Test MW",
            "division": "science a",
        })
        student = student_service.get_student(sid)
        assert student["division"] == "SCIENCE A"

    def test_add_student_uppercases_division_mixed_case(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_MC", "name": "Test MC",
            "division": "mixedCase",
        })
        student = student_service.get_student(sid)
        assert student["division"] == "MIXEDCASE"

    def test_add_student_strips_and_uppercases_division(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_WS", "name": "Test WS",
            "division": "  c  ",
        })
        student = student_service.get_student(sid)
        assert student["division"] == "C"

    def test_add_student_empty_division_is_none(self, fresh_db):
        sid = student_service.add_student({
            "student_code": "DIV_EM", "name": "Test EM",
            "division": "",
        })
        student = student_service.get_student(sid)
        assert student["division"] is None

    def test_update_student_uppercases_division(self, fresh_db, sample_student):
        student_service.update_student(sample_student["id"], {
            "student_code": sample_student["student_code"],
            "name": sample_student["name"],
            "division": "lowercase",
        })
        updated = student_service.get_student(sample_student["id"])
        assert updated["division"] == "LOWERCASE"

    def test_students_fts_search_update_and_delete_sync(self, fresh_db):
        from app import database

        sid = student_service.add_student({
            "student_code": "ADM901",
            "name": "Priya Sharma",
            "class_name": "12",
            "division": "B",
        })
        assert [s["name"] for s in student_service.get_students(search="iya")] == ["Priya Sharma"]
        assert [s["name"] for s in student_service.get_students(search="901")] == ["Priya Sharma"]

        student_service.update_student(sid, {
            "student_code": "ADM902",
            "name": "Priya Menon",
            "class_name": "12",
            "division": "A",
        })
        assert student_service.get_students(search="Sharma") == []
        assert [s["name"] for s in student_service.get_students(search="Menon")] == ["Priya Menon"]

        student_service.delete_student(sid)
        assert student_service.get_students(search="Menon") == []

        conn = database.get_connection()
        conn.execute("INSERT INTO students_fts(students_fts) VALUES('integrity-check')")
        conn.close()


# ---------------------------------------------------------------------------
# Year-end class promotion / rollover tests
# ---------------------------------------------------------------------------

class TestYearEndPromotion:
    def test_suggest_next_class(self):
        assert student_service.suggest_next_class("Nursery") == ("promote", "LKG")
        assert student_service.suggest_next_class("LKG") == ("promote", "UKG")
        assert student_service.suggest_next_class("UKG") == ("promote", "1")
        assert student_service.suggest_next_class("1") == ("promote", "2")
        assert student_service.suggest_next_class("11") == ("promote", "12")
        assert student_service.suggest_next_class("12") == ("graduate", "")
        assert student_service.suggest_next_class("Class 5") == ("promote", "Class 6")
        assert student_service.suggest_next_class("Class 12") == ("graduate", "")
        assert student_service.suggest_next_class("Alumni") == ("skip", "")

    def test_get_class_summary_counts_and_order(self, fresh_db, sample_book):
        from services.issue_service import issue_book

        student_service.add_student({"student_code": "N1", "name": "N", "class_name": "Nursery"})
        s10 = student_service.add_student({"student_code": "C10", "name": "Ten", "class_name": "10"})
        student_service.add_student({"student_code": "C2", "name": "Two", "class_name": "2"})
        issue_book(s10, sample_book["id"], "2026-07-01", "2026-07-08")

        summary = student_service.get_class_summary()
        assert [c["class_name"] for c in summary] == ["Nursery", "2", "10"]
        assert summary[2]["active_count"] == 1
        assert summary[2]["pending_students"] == 1
        assert summary[2]["suggested_action"] == "promote"
        assert summary[2]["suggested_next"] == "11"

    def test_promote_classes_no_double_promotion(self, fresh_db):
        s1 = student_service.add_student({"student_code": "P1", "name": "One", "class_name": "1"})
        s2 = student_service.add_student({"student_code": "P2", "name": "Two", "class_name": "2"})
        s3 = student_service.add_student({"student_code": "P3", "name": "Three", "class_name": "3"})

        result = student_service.promote_classes([
            {"from_class": "1", "action": "promote", "to_class": "2"},
            {"from_class": "2", "action": "promote", "to_class": "3"},
            {"from_class": "3", "action": "graduate", "to_class": ""},
        ])
        assert result["promoted"] == 2
        assert result["graduated"] == 1
        assert student_service.get_student(s1)["class_name"] == "2"
        assert student_service.get_student(s2)["class_name"] == "3"
        assert student_service.get_student(s3)["status"] == config.STATUS_INACTIVE

    def test_promote_classes_blocks_pending_graduation_by_default(self, fresh_db, sample_book):
        from app import database
        from services.issue_service import issue_book
        from services.report_service import dashboard_summary

        s_clear = student_service.add_student({"student_code": "G1", "name": "Cleared", "class_name": "12"})
        s_hold = student_service.add_student({"student_code": "G2", "name": "Holding", "class_name": "12"})
        issue_book(s_hold, sample_book["id"], "2026-07-01", "2026-07-08")

        result = student_service.promote_classes([
            {"from_class": "12", "action": "graduate", "to_class": ""},
        ])
        assert result["graduated"] == 1
        assert result["blocked_graduation"] == 1
        assert result["blocked_students"][0]["student_code"] == "G2"
        assert student_service.get_student(s_clear)["status"] == config.STATUS_INACTIVE
        assert student_service.get_student(s_hold)["status"] == config.STATUS_ACTIVE
        assert dashboard_summary()["total_students"] == 1

        # Allowing pending graduation deactivates the remaining student.
        result2 = student_service.promote_classes(
            [{"from_class": "12", "action": "graduate", "to_class": ""}],
            allow_pending_graduation=True,
        )
        assert result2["graduated"] == 1
        assert student_service.get_student(s_hold)["status"] == config.STATUS_INACTIVE
        assert dashboard_summary()["total_students"] == 0

        conn = database.get_connection()
        conn.execute("INSERT INTO students_fts(students_fts) VALUES('integrity-check')")
        conn.close()
