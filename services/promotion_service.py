"""Year-end promotion service: preview plans, division remaps, audit log, and undo."""

from __future__ import annotations

from app import config, database, utils
from services import ServiceError, student_service


def _norm_class(value) -> str | None:
    cleaned = ("" if value is None else str(value)).strip()
    return cleaned or None


def _norm_div(value) -> str | None:
    cleaned = ("" if value is None else str(value)).strip().upper()
    return cleaned or None


def get_class_division_summary() -> list[dict]:
    """Return active student counts and pending-return counts per (class, division)."""
    query = (
        "SELECT TRIM(s.class_name) AS class_name, "
        "UPPER(TRIM(COALESCE(s.division, ''))) AS division, "
        "COUNT(DISTINCT s.id) AS active_count, "
        "COUNT(DISTINCT CASE WHEN bi.status = 'ISSUED' THEN s.id END) AS pending_students "
        "FROM students s "
        "LEFT JOIN book_issues bi ON bi.student_id = s.id AND bi.status = 'ISSUED' "
        "WHERE s.status = 'ACTIVE' AND s.class_name IS NOT NULL AND TRIM(s.class_name) != '' "
        "GROUP BY TRIM(s.class_name), UPPER(TRIM(COALESCE(s.division, '')))"
    )
    try:
        rows = database.fetch_all(query)
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load class/division summary.") from exc

    items = [
        {
            "class_name": row["class_name"],
            "division": row["division"],
            "active_count": int(row["active_count"]),
            "pending_students": int(row["pending_students"]),
        }
        for row in rows
    ]
    items.sort(key=lambda it: (student_service._class_sort_key(it["class_name"]), it["division"]))
    return items


def build_plan(
    mappings: list[dict],
    division_maps: list[dict] | None = None,
    excluded_student_ids: set[int] | list[int] | None = None,
    allow_pending_graduation: bool = False,
    academic_year_from: str | None = None,
    academic_year_to: str | None = None,
) -> dict:
    """Build a read-only per-student promotion plan from class/division mappings."""
    actionable: dict[str, dict] = {}
    for item in mappings or []:
        from_class = _norm_class(item.get("from_class"))
        action = (item.get("action") or "skip").strip().lower()
        to_class = _norm_class(item.get("to_class")) or ""
        if not from_class or action == "skip":
            continue
        if from_class in actionable:
            raise ServiceError(f"Duplicate mapping for class '{from_class}'.")
        if action == "promote":
            if not to_class:
                raise ServiceError(f"Please enter a target class for '{from_class}'.")
        elif action != "graduate":
            raise ServiceError(f"Invalid promotion action: {action}")
        actionable[from_class] = {
            "from_class": from_class,
            "action": action,
            "to_class": to_class,
        }

    div_lookup: dict[tuple[str, str], dict] = {}
    for dm in division_maps or []:
        fc = _norm_class(dm.get("from_class"))
        fd = _norm_div(dm.get("from_division")) or ""
        if not fc:
            continue
        div_lookup[(fc, fd)] = {
            "to_class": _norm_class(dm.get("to_class")),
            "to_division": _norm_div(dm.get("to_division")),
        }

    excluded = {int(sid) for sid in (excluded_student_ids or ())}
    ay_from = (academic_year_from if academic_year_from is not None else utils.get_academic_year()).strip()
    ay_to = (academic_year_to if academic_year_to is not None else utils.next_academic_year(ay_from)).strip()

    changes: list[dict] = []
    blocked_students: list[dict] = []
    excluded_count = 0
    promote_count = 0
    graduate_count = 0

    if actionable:
        class_names = list(actionable.keys())
        ph = ",".join("?" * len(class_names))
        try:
            rows = database.fetch_all(
                f"SELECT s.id, s.student_code, s.name, s.class_name, s.division, s.status, "
                f"(SELECT COUNT(*) FROM book_issues bi "
                f" WHERE bi.student_id = s.id AND bi.status = 'ISSUED') AS pending_count "
                f"FROM students s "
                f"WHERE s.status = 'ACTIVE' AND TRIM(s.class_name) IN ({ph}) "
                f"ORDER BY TRIM(s.class_name) ASC, UPPER(TRIM(COALESCE(s.division, ''))) ASC, s.name ASC",
                tuple(class_names),
            )
        except database.DatabaseError as exc:
            raise ServiceError("Unable to build promotion preview.") from exc

        for r in rows:
            sid = int(r["id"])
            old_class = _norm_class(r["class_name"])
            old_div = _norm_div(r["division"])
            old_status = r["status"]
            pending_count = int(r["pending_count"] or 0)
            m = actionable.get(old_class)
            if m is None:
                continue

            if sid in excluded:
                excluded_count += 1
                continue

            action = m["action"]
            if action == "promote":
                new_class = m["to_class"]
                new_div = old_div
                new_status = config.STATUS_ACTIVE
                override = div_lookup.get((old_class, old_div or ""))
                if override is not None:
                    if override["to_class"]:
                        new_class = override["to_class"]
                    new_div = override["to_division"]
            else:
                new_class = old_class
                new_div = old_div
                new_status = config.STATUS_INACTIVE

            # Drop no-op changes where nothing actually differs.
            if (new_class, new_div, new_status) == (old_class, old_div, old_status):
                continue

            blocked = action == "graduate" and pending_count > 0 and not allow_pending_graduation
            entry = {
                "student_id": sid,
                "student_code": r["student_code"],
                "student_name": r["name"],
                "action": action,
                "old_class": old_class,
                "old_division": old_div,
                "old_status": old_status,
                "new_class": new_class,
                "new_division": new_div,
                "new_status": new_status,
                "pending_count": pending_count,
                "blocked": blocked,
            }
            changes.append(entry)
            if blocked:
                blocked_students.append(entry)
            elif action == "promote":
                promote_count += 1
            else:
                graduate_count += 1

    return {
        "academic_year_from": ay_from,
        "academic_year_to": ay_to,
        "changes": changes,
        "excluded_count": excluded_count,
        "promote_count": promote_count,
        "graduate_count": graduate_count,
        "blocked_count": len(blocked_students),
        "blocked_students": blocked_students,
    }


def apply_plan(plan: dict, allow_pending_graduation: bool = False) -> dict:
    """Atomically apply a promotion plan and record an undoable run log."""
    planned = list((plan or {}).get("changes") or [])
    if not planned:
        raise ServiceError("No student changes to apply.")

    ay_from = (plan.get("academic_year_from") or "").strip()
    ay_to = (plan.get("academic_year_to") or "").strip()
    now = utils.now_timestamp()

    promoted = 0
    graduated = 0
    skipped = 0
    blocked_students: list[dict] = []
    applied_records: list[dict] = []

    try:
        with database.transaction() as conn:
            # 1) Snapshot live student state and pending-book counts before any UPDATE.
            live_by_id: dict[int, dict] = {}
            ids = [int(c["student_id"]) for c in planned]
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                ph = ",".join("?" * len(chunk))
                rows = conn.execute(
                    f"SELECT s.id, s.student_code, s.name, s.class_name, s.division, s.status, "
                    f"(SELECT COUNT(*) FROM book_issues bi "
                    f" WHERE bi.student_id = s.id AND bi.status = 'ISSUED') AS pending_count "
                    f"FROM students s WHERE s.id IN ({ph})",
                    tuple(chunk),
                ).fetchall()
                for r in rows:
                    live_by_id[int(r["id"])] = dict(r)

            for c in planned:
                sid = int(c["student_id"])
                live = live_by_id.get(sid)
                if live is None or live["status"] != config.STATUS_ACTIVE:
                    skipped += 1
                    continue

                action = c["action"]
                pending_count = int(live["pending_count"] or 0)
                if action == "graduate" and pending_count > 0 and not allow_pending_graduation:
                    blocked_students.append({
                        "id": sid,
                        "student_id": sid,
                        "student_code": live["student_code"],
                        "name": live["name"],
                        "student_name": live["name"],
                        "class_name": _norm_class(live["class_name"]) or "",
                        "pending_count": pending_count,
                    })
                    continue

                old_class = _norm_class(live["class_name"])
                old_div = _norm_div(live["division"])
                old_status = live["status"]
                new_class = _norm_class(c.get("new_class"))
                new_div = _norm_div(c.get("new_division"))
                new_status = c.get("new_status") or config.STATUS_ACTIVE

                if (new_class, new_div, new_status) == (old_class, old_div, old_status):
                    skipped += 1
                    continue

                applied_records.append({
                    "student_id": sid,
                    "student_code": live["student_code"],
                    "student_name": live["name"],
                    "old_class": old_class,
                    "old_division": old_div,
                    "old_status": old_status,
                    "new_class": new_class,
                    "new_division": new_div,
                    "new_status": new_status,
                    "action": action,
                })

            if not applied_records:
                if blocked_students:
                    raise ServiceError(
                        "All graduating students still have unreturned books. "
                        "Resolve pending books or allow graduation with pending books."
                    )
                raise ServiceError("No student changes to apply.")

            # 2) Apply all updates by snapshotted student_id (prevents double-promotion).
            for rec in applied_records:
                conn.execute(
                    "UPDATE students SET class_name = ?, division = ?, status = ?, updated_at = ? "
                    "WHERE id = ?",
                    (rec["new_class"], rec["new_division"], rec["new_status"], now, rec["student_id"]),
                )
                if rec["action"] == "graduate":
                    graduated += 1
                else:
                    promoted += 1

            summary = f"Promoted {promoted}, graduated {graduated}"
            if blocked_students:
                summary += f", blocked {len(blocked_students)}"
            if skipped:
                summary += f", skipped {skipped}"

            cursor = conn.execute(
                "INSERT INTO promotion_runs "
                "(academic_year_from, academic_year_to, created_at, status, summary) "
                "VALUES (?, ?, ?, 'APPLIED', ?)",
                (ay_from or None, ay_to or None, now, summary),
            )
            run_id = cursor.lastrowid

            conn.executemany(
                "INSERT INTO promotion_changes "
                "(run_id, student_id, student_code, student_name, "
                "old_class, old_division, old_status, new_class, new_division, new_status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        rec["student_id"],
                        rec["student_code"],
                        rec["student_name"],
                        rec["old_class"],
                        rec["old_division"],
                        rec["old_status"],
                        rec["new_class"],
                        rec["new_division"],
                        rec["new_status"],
                    )
                    for rec in applied_records
                ],
            )

            if ay_to:
                conn.execute(
                    "INSERT INTO settings (setting_key, setting_value) VALUES ('academic_year', ?) "
                    "ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value",
                    (ay_to,),
                )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to apply year-end promotion.") from exc

    utils.log_activity(
        "YEAR_END_PROMOTION",
        f"Run #{run_id}: promoted {promoted}, graduated {graduated}, "
        f"blocked {len(blocked_students)}, skipped {skipped}",
    )
    return {
        "run_id": run_id,
        "promoted": promoted,
        "graduated": graduated,
        "blocked_graduation": len(blocked_students),
        "blocked_students": blocked_students,
        "skipped": skipped,
        "academic_year_from": ay_from,
        "academic_year_to": ay_to,
    }


def undo_last_run() -> dict:
    """Selectively revert the most recent APPLIED promotion run.

    Students edited or deleted since the promotion are skipped and reported.
    """
    now = utils.now_timestamp()
    reverted = 0
    skipped_students: list[dict] = []

    try:
        with database.transaction() as conn:
            run = conn.execute(
                "SELECT * FROM promotion_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if run is None or run["status"] != "APPLIED":
                raise ServiceError("No active promotion run available to undo.")
            run_id = int(run["id"])

            changes = conn.execute(
                "SELECT * FROM promotion_changes WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()

            for ch in changes:
                sid = ch["student_id"]
                if sid is None:
                    skipped_students.append({
                        "student_id": None,
                        "student_code": ch["student_code"],
                        "student_name": ch["student_name"],
                        "reason": "Student was deleted",
                    })
                    continue

                live = conn.execute(
                    "SELECT id, class_name, division, status FROM students WHERE id = ?",
                    (sid,),
                ).fetchone()
                if live is None:
                    skipped_students.append({
                        "student_id": sid,
                        "student_code": ch["student_code"],
                        "student_name": ch["student_name"],
                        "reason": "Student was deleted",
                    })
                    continue

                live_state = (
                    _norm_class(live["class_name"]),
                    _norm_div(live["division"]),
                    live["status"],
                )
                after_state = (
                    _norm_class(ch["new_class"]),
                    _norm_div(ch["new_division"]),
                    ch["new_status"],
                )
                if live_state != after_state:
                    skipped_students.append({
                        "student_id": sid,
                        "student_code": ch["student_code"],
                        "student_name": ch["student_name"],
                        "reason": "Modified after promotion",
                    })
                    continue

                conn.execute(
                    "UPDATE students SET class_name = ?, division = ?, status = ?, updated_at = ? "
                    "WHERE id = ?",
                    (
                        _norm_class(ch["old_class"]),
                        _norm_div(ch["old_division"]),
                        ch["old_status"],
                        now,
                        sid,
                    ),
                )
                reverted += 1

            conn.execute(
                "UPDATE promotion_runs SET status = 'UNDONE', undone_at = ? WHERE id = ?",
                (now, run_id),
            )

            ay_from = (run["academic_year_from"] or "").strip()
            ay_to = (run["academic_year_to"] or "").strip()
            if ay_from and ay_to:
                cur = conn.execute(
                    "SELECT setting_value FROM settings WHERE setting_key = 'academic_year'"
                ).fetchone()
                if cur is not None and (cur["setting_value"] or "").strip() == ay_to:
                    conn.execute(
                        "UPDATE settings SET setting_value = ? WHERE setting_key = 'academic_year'",
                        (ay_from,),
                    )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to undo promotion run.") from exc

    utils.log_activity(
        "YEAR_END_PROMOTION_UNDO",
        f"Undid run #{run_id}: reverted {reverted}, skipped {len(skipped_students)}",
    )
    return {
        "run_id": run_id,
        "reverted": reverted,
        "skipped": len(skipped_students),
        "skipped_students": skipped_students,
    }


def list_runs() -> list[dict]:
    """Return promotion runs newest-first with change counts."""
    try:
        rows = database.fetch_all(
            "SELECT r.*, COUNT(c.id) AS change_count "
            "FROM promotion_runs r "
            "LEFT JOIN promotion_changes c ON c.run_id = r.id "
            "GROUP BY r.id ORDER BY r.id DESC"
        )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load promotion history.") from exc
    return [dict(r) for r in rows]


def get_run_changes(run_id: int) -> list[dict]:
    """Return per-student change rows for one promotion run."""
    try:
        rows = database.fetch_all(
            "SELECT * FROM promotion_changes WHERE run_id = ? ORDER BY student_code ASC, id ASC",
            (int(run_id),),
        )
    except database.DatabaseError as exc:
        raise ServiceError("Unable to load promotion run details.") from exc
    return [dict(r) for r in rows]


def export_plan_rows(plan: dict) -> tuple[list[str], list[dict]]:
    """Convert a promotion plan dict into (columns, rows) for Excel export."""
    columns = [
        "Student ID",
        "Student Name",
        "Action",
        "Current Class",
        "Current Division",
        "New Class",
        "New Division",
        "New Status",
        "Pending Books",
        "Note",
    ]
    rows = []
    for ch in (plan or {}).get("changes") or []:
        note = "Blocked: pending books" if ch.get("blocked") else ""
        rows.append({
            "student_code": ch.get("student_code") or "",
            "student_name": ch.get("student_name") or "",
            "action": (ch.get("action") or "").title(),
            "old_class": ch.get("old_class") or "",
            "old_division": ch.get("old_division") or "",
            "new_class": ch.get("new_class") or "",
            "new_division": ch.get("new_division") or "",
            "new_status": ch.get("new_status") or "",
            "pending_count": int(ch.get("pending_count") or 0),
            "note": note,
        })
    return columns, rows
