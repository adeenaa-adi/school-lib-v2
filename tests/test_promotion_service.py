"""Tests for services/promotion_service.py (preview, remap, apply, undo, export)."""

import pytest

from app import database, utils
from services import (
    ServiceError,
    book_service,
    excel_service,
    issue_service,
    promotion_service,
    student_service,
)


def _add_student(code, name, cls, div="A"):
    sid = student_service.add_student({
        "student_code": code,
        "name": name,
        "class_name": cls,
        "division": div,
    })
    return student_service.get_student(sid)


def test_build_plan_pure_read_division_remap_exclude_and_blocked(fresh_db):
    book_id = book_service.add_book({"title": "Physics", "total_quantity": 3})
    s1 = _add_student("S1", "Anu", "9", "A")
    s2 = _add_student("S2", "Ben", "9", "B")
    s3 = _add_student("S3", "Cy", "12", "A")
    s4 = _add_student("S4", "Dev", "12", "A")
    issue_service.issue_book(s3["id"], book_id, "2026-07-01", "2026-07-08")

    mappings = [
        {"from_class": "9", "action": "promote", "to_class": "10"},
        {"from_class": "12", "action": "graduate", "to_class": ""},
    ]
    # Swapped divisions: 9 A -> 10 B, 9 B -> 10 A
    div_maps = [
        {"from_class": "9", "from_division": "A", "to_division": "B"},
        {"from_class": "9", "from_division": "B", "to_division": "A"},
    ]
    plan = promotion_service.build_plan(
        mappings,
        division_maps=div_maps,
        excluded_student_ids={s2["id"]},
        allow_pending_graduation=False,
    )

    assert plan["excluded_count"] == 1
    assert plan["promote_count"] == 1
    assert plan["graduate_count"] == 1
    assert plan["blocked_count"] == 1
    assert plan["blocked_students"][0]["student_code"] == "S3"

    by_code = {c["student_code"]: c for c in plan["changes"]}
    assert by_code["S1"]["new_class"] == "10" and by_code["S1"]["new_division"] == "B"
    assert by_code["S4"]["new_status"] == "INACTIVE"
    assert "S2" not in by_code

    # Pure read: DB untouched and no promotion run logged.
    assert student_service.get_student(s1["id"])["class_name"] == "9"
    assert promotion_service.list_runs() == []


def test_apply_plan_sequential_and_swapped_divisions_no_double_promote(fresh_db):
    utils.set_setting("academic_year", "2026-27")
    s1 = _add_student("S1", "One", "1", "A")
    s2 = _add_student("S2", "Two", "2", "A")
    s9a = _add_student("S9A", "NineA", "9", "A")
    s9b = _add_student("S9B", "NineB", "9", "B")
    s12 = _add_student("S12", "Twelve", "12", "A")

    mappings = [
        {"from_class": "1", "action": "promote", "to_class": "2"},
        {"from_class": "2", "action": "promote", "to_class": "3"},
        {"from_class": "9", "action": "promote", "to_class": "10"},
        {"from_class": "12", "action": "graduate", "to_class": ""},
    ]
    div_maps = [
        {"from_class": "9", "from_division": "A", "to_division": "B"},
        {"from_class": "9", "from_division": "B", "to_division": "A"},
    ]
    plan = promotion_service.build_plan(mappings, division_maps=div_maps)
    res = promotion_service.apply_plan(plan)

    assert res["promoted"] == 4
    assert res["graduated"] == 1
    assert student_service.get_student(s1["id"])["class_name"] == "2"
    assert student_service.get_student(s2["id"])["class_name"] == "3"
    assert (student_service.get_student(s9a["id"])["class_name"], student_service.get_student(s9a["id"])["division"]) == ("10", "B")
    assert (student_service.get_student(s9b["id"])["class_name"], student_service.get_student(s9b["id"])["division"]) == ("10", "A")
    assert student_service.get_student(s12["id"])["status"] == "INACTIVE"
    assert utils.get_academic_year() == "2027-28"

    # library_stats.total_students stays accurate (4 active left).
    stats_total = database.fetch_value("SELECT total_students FROM library_stats WHERE id = 1")
    assert stats_total == 4

    runs = promotion_service.list_runs()
    assert len(runs) == 1 and runs[0]["status"] == "APPLIED" and runs[0]["change_count"] == 5
    changes = promotion_service.get_run_changes(res["run_id"])
    assert len(changes) == 5


def test_undo_last_run_skips_edited_and_deleted_and_rejects_second_undo(fresh_db):
    utils.set_setting("academic_year", "2026-27")
    s1 = _add_student("S1", "Untouched", "9", "A")
    s2 = _add_student("S2", "EditedLater", "9", "A")
    s3 = _add_student("S3", "DeletedLater", "9", "A")

    plan = promotion_service.build_plan([{"from_class": "9", "action": "promote", "to_class": "10"}])
    promotion_service.apply_plan(plan)
    assert utils.get_academic_year() == "2027-28"

    # Manually edit S2 after promotion.
    student_service.update_student(s2["id"], {
        "student_code": "S2", "name": "EditedLater", "class_name": "10", "division": "C",
    })
    # Delete S3 — must NOT fail with FK error (ON DELETE SET NULL).
    student_service.delete_student(s3["id"])

    undone = promotion_service.undo_last_run()
    assert undone["reverted"] == 1
    assert undone["skipped"] == 2
    reasons = {item["student_code"]: item["reason"] for item in undone["skipped_students"]}
    assert reasons["S2"] == "Modified after promotion"
    assert reasons["S3"] == "Student was deleted"

    # S1 reverted, S2 preserved, academic year reverted.
    assert student_service.get_student(s1["id"])["class_name"] == "9"
    assert student_service.get_student(s2["id"])["division"] == "C"
    assert utils.get_academic_year() == "2026-27"

    # Second undo is rejected.
    with pytest.raises(ServiceError):
        promotion_service.undo_last_run()


def test_export_plan_rows_aligns_and_writes_excel(fresh_db):
    _add_student("S1", "Asha", "10", "A")
    plan = promotion_service.build_plan([{"from_class": "10", "action": "promote", "to_class": "11"}])
    cols, rows = promotion_service.export_plan_rows(plan)
    assert len(cols) == 10
    assert len(rows) == 1
    assert len(rows[0].values()) == len(cols)
    out = excel_service.export_rows(cols, rows, "promo_preview_test.xlsx", "Preview", "Promotion Preview")
    assert out.endswith(".xlsx")
