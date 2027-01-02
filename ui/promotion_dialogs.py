"""Year-end promotion dialogs: 3-step wizard and promotion history/undo."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import utils
from services import ServiceError, backup_service, excel_service, issue_service, promotion_service, student_service
from ui import theme
from ui.workers import run_worker


class YearEndPromotionWizard(QDialog):
    """3-step Year-End Class Promotion wizard: Mapping -> Preview -> Result."""

    _ACTIONS = [
        ("promote", "Promote"),
        ("graduate", "Graduate (Deactivate)"),
        ("skip", "Skip"),
    ]

    def __init__(self, parent=None, main_window=None):
        super().__init__(parent)
        self.main_window = main_window
        self.setWindowTitle("Year-End Class Promotion")
        self.setMinimumSize(820, 560)

        self._classes = student_service.get_class_summary()
        self._div_rows = promotion_service.get_class_division_summary()
        self._row_controls: list[tuple[dict, QComboBox, QLineEdit]] = []
        self._div_controls: list[tuple[dict, QLineEdit]] = []
        self._excluded_ids: set[int] = set()
        self._current_mappings: list[dict] = []
        self._current_div_maps: list[dict] = []
        self._current_plan: dict | None = None
        self._last_result: dict | None = None
        self.applied = False

        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_step1_mapping())
        self.stack.addWidget(self._build_step2_preview())
        self.stack.addWidget(self._build_step3_result())
        root.addWidget(self.stack, 1)

    # -- Step 1: Class & division mapping ----------------------------------
    def _build_step1_mapping(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        title = QLabel("Step 1 of 3 — Map Classes & Divisions")
        title.setObjectName("sectionTitle")
        v.addWidget(title)

        ay_from = utils.get_academic_year()
        ay_to = utils.next_academic_year(ay_from)
        ay_banner = QLabel(f"Academic Year: {ay_from}  →  {ay_to}")
        ay_banner.setStyleSheet(
            "background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; "
            "border-radius: 8px; padding: 8px 12px; font-weight: 600;"
        )
        v.addWidget(ay_banner)

        hint = QLabel(
            "Choose Promote, Graduate, or Skip for each class. Use the division remap "
            "table below only if you want to rename or reshuffle divisions."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        v.addWidget(hint)

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        self.mapping_table = QTableWidget(0, 5)
        self.mapping_table.setHorizontalHeaderLabels([
            "Current Class", "Active", "Pending Books", "Action", "Target Class"
        ])
        self.mapping_table.setShowGrid(False)
        self.mapping_table.verticalHeader().setVisible(False)
        self.mapping_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.mapping_table.setSelectionMode(QTableWidget.NoSelection)
        header = self.mapping_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.mapping_table.setColumnWidth(3, 195)

        action_to_idx = {key: idx for idx, (key, _) in enumerate(self._ACTIONS)}
        for info in self._classes:
            r = self.mapping_table.rowCount()
            self.mapping_table.insertRow(r)
            self.mapping_table.setRowHeight(r, 44)
            self.mapping_table.setItem(r, 0, QTableWidgetItem(info["class_name"]))
            a_item = QTableWidgetItem(str(info["active_count"]))
            a_item.setTextAlignment(Qt.AlignCenter)
            self.mapping_table.setItem(r, 1, a_item)
            p_item = QTableWidgetItem(str(info["pending_students"]))
            p_item.setTextAlignment(Qt.AlignCenter)
            self.mapping_table.setItem(r, 2, p_item)

            combo = QComboBox()
            for _, label in self._ACTIONS:
                combo.addItem(label)
            combo.setCurrentIndex(action_to_idx.get(info["suggested_action"], 2))

            target = QLineEdit(info["suggested_next"])
            target.setPlaceholderText("New class name")
            target.setEnabled(info["suggested_action"] == "promote")
            combo.currentIndexChanged.connect(
                lambda idx, edit=target: edit.setEnabled(idx == 0)
            )
            self.mapping_table.setCellWidget(r, 3, combo)
            self.mapping_table.setCellWidget(r, 4, target)
            self._row_controls.append((info, combo, target))
        cv.addWidget(self.mapping_table)
        v.addWidget(card, 2)

        div_label = QLabel("Division Remap (optional — leave as-is to keep current division)")
        div_label.setObjectName("fieldLabel")
        v.addWidget(div_label)

        div_card = QFrame()
        div_card.setObjectName("card")
        dv = QVBoxLayout(div_card)
        dv.setContentsMargins(0, 0, 0, 0)
        self.div_table = QTableWidget(0, 4)
        self.div_table.setHorizontalHeaderLabels([
            "Current Class", "Current Division", "Active", "New Division"
        ])
        self.div_table.setShowGrid(False)
        self.div_table.verticalHeader().setVisible(False)
        self.div_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.div_table.setSelectionMode(QTableWidget.NoSelection)
        dh = self.div_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.Stretch)
        dh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        dh.setSectionResizeMode(3, QHeaderView.Stretch)
        for info in self._div_rows:
            r = self.div_table.rowCount()
            self.div_table.insertRow(r)
            self.div_table.setRowHeight(r, 38)
            self.div_table.setItem(r, 0, QTableWidgetItem(info["class_name"]))
            self.div_table.setItem(r, 1, QTableWidgetItem(info["division"] or "-"))
            c_item = QTableWidgetItem(str(info["active_count"]))
            c_item.setTextAlignment(Qt.AlignCenter)
            self.div_table.setItem(r, 2, c_item)
            new_div = QLineEdit(info["division"])
            new_div.setPlaceholderText("Keep / new division")
            self.div_table.setCellWidget(r, 3, new_div)
            self._div_controls.append((info, new_div))
        dv.addWidget(self.div_table)
        v.addWidget(div_card, 1)

        self.allow_pending_cb = QCheckBox(
            "Allow graduating students who still have unreturned books"
        )
        v.addWidget(self.allow_pending_cb)

        self.step1_error = QLabel("")
        self.step1_error.setObjectName("errorLabel")
        self.step1_error.setWordWrap(True)
        v.addWidget(self.step1_error)
        if not self._classes:
            self.step1_error.setText("No active students with a class assigned.")

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = theme.make_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        self.next_btn = theme.make_button("Next: Preview →", "primary")
        self.next_btn.setEnabled(bool(self._classes))
        self.next_btn.clicked.connect(self._go_to_preview)
        buttons.addWidget(cancel)
        buttons.addWidget(self.next_btn)
        v.addLayout(buttons)
        return page

    # -- Step 2: Preview & repeater exclusion ------------------------------
    def _build_step2_preview(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        title = QLabel("Step 2 of 3 — Preview Changes & Exclude Repeaters")
        title.setObjectName("sectionTitle")
        v.addWidget(title)

        self.preview_summary_label = QLabel("")
        self.preview_summary_label.setStyleSheet(
            "background: #F8FAFC; color: #0F172A; border: 1px solid #E2E8F0; "
            "border-radius: 8px; padding: 8px 12px; font-weight: 600;"
        )
        self.preview_summary_label.setWordWrap(True)
        v.addWidget(self.preview_summary_label)

        hint = QLabel(
            "Untick any individual student who is repeating or should stay in their current class."
        )
        hint.setObjectName("hintLabel")
        v.addWidget(hint)

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        self.preview_table = QTableWidget(0, 7)
        self.preview_table.setHorizontalHeaderLabels([
            "Include", "Student ID", "Name", "Current", "New", "Pending", "Note"
        ])
        self.preview_table.setShowGrid(False)
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview_table.setSelectionMode(QTableWidget.NoSelection)
        ph = self.preview_table.horizontalHeader()
        ph.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(2, QHeaderView.Stretch)
        ph.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(6, QHeaderView.Stretch)
        cv.addWidget(self.preview_table)
        v.addWidget(card, 1)

        self.step2_error = QLabel("")
        self.step2_error.setObjectName("errorLabel")
        self.step2_error.setWordWrap(True)
        v.addWidget(self.step2_error)

        tools = QHBoxLayout()
        self.export_preview_btn = theme.make_button("Export Preview (Excel)", "secondary")
        self.export_preview_btn.clicked.connect(self._export_preview)
        self.resolve_pending_btn = theme.make_button("Resolve Pending Books...", "secondary")
        self.resolve_pending_btn.setVisible(False)
        self.resolve_pending_btn.clicked.connect(self._open_pending_books)
        tools.addWidget(self.export_preview_btn)
        tools.addWidget(self.resolve_pending_btn)
        tools.addStretch()
        back = theme.make_button("← Back", "secondary")
        back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        self.run_btn = theme.make_button("Run Promotion", "primary")
        self.run_btn.clicked.connect(self._run_promotion)
        tools.addWidget(back)
        tools.addWidget(self.run_btn)
        v.addLayout(tools)
        return page

    # -- Step 3: Result summary & new admissions ---------------------------
    def _build_step3_result(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        title = QLabel("Step 3 of 3 — Promotion Complete")
        title.setObjectName("sectionTitle")
        v.addWidget(title)

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setStyleSheet(
            "background: #ECFDF5; color: #065F46; border: 1px solid #A7F3D0; "
            "border-radius: 8px; padding: 14px 16px; font-size: 13px;"
        )
        v.addWidget(self.result_label)
        v.addStretch()

        buttons = QHBoxLayout()
        self.import_admissions_btn = theme.make_button(
            "Import New Admissions (Excel)", "secondary"
        )
        self.import_admissions_btn.clicked.connect(self._import_new_admissions)
        buttons.addWidget(self.import_admissions_btn)
        buttons.addStretch()
        done_btn = theme.make_button("Done", "primary")
        done_btn.clicked.connect(self.accept)
        buttons.addWidget(done_btn)
        v.addLayout(buttons)
        return page

    # -- Mapping & preview logic -------------------------------------------
    def _collect_mappings(self) -> tuple[list[dict], list[dict]]:
        mappings = []
        for info, combo, target in self._row_controls:
            action_key = self._ACTIONS[combo.currentIndex()][0]
            to_class = target.text().strip()
            mappings.append({
                "from_class": info["class_name"],
                "action": action_key,
                "to_class": to_class,
            })
        div_maps = []
        for info, edit in self._div_controls:
            new_div = edit.text().strip().upper()
            if new_div != info["division"]:
                div_maps.append({
                    "from_class": info["class_name"],
                    "from_division": info["division"],
                    "to_division": new_div,
                })
        return mappings, div_maps

    def _go_to_preview(self):
        self.step1_error.setText("")
        mappings, div_maps = self._collect_mappings()
        try:
            plan = promotion_service.build_plan(
                mappings,
                division_maps=div_maps,
                excluded_student_ids=self._excluded_ids,
                allow_pending_graduation=self.allow_pending_cb.isChecked(),
            )
        except ServiceError as exc:
            self.step1_error.setText(str(exc))
            return

        if not plan["changes"] and not plan["excluded_count"]:
            self.step1_error.setText("No class changes selected.")
            return

        self._current_mappings = mappings
        self._current_div_maps = div_maps
        self._refresh_preview_table(plan)
        self.stack.setCurrentIndex(1)

    def _rebuild_preview(self):
        try:
            plan = promotion_service.build_plan(
                self._current_mappings,
                division_maps=self._current_div_maps,
                excluded_student_ids=self._excluded_ids,
                allow_pending_graduation=self.allow_pending_cb.isChecked(),
            )
        except ServiceError as exc:
            self.step2_error.setText(str(exc))
            return
        self._refresh_preview_table(plan)

    def _refresh_preview_table(self, plan: dict):
        self._current_plan = plan
        self.step2_error.setText("")
        self.preview_summary_label.setText(
            f"AY {plan['academic_year_from']} → {plan['academic_year_to']}   |   "
            f"Promote: {plan['promote_count']}   ·   Graduate: {plan['graduate_count']}   ·   "
            f"Excluded: {plan['excluded_count']}   ·   Blocked (Pending): {plan['blocked_count']}"
        )
        self.resolve_pending_btn.setVisible(plan["blocked_count"] > 0)
        self.resolve_pending_btn.setEnabled(plan["blocked_count"] > 0)

        # Show both included changes and currently excluded students so users can re-tick them.
        full_plan = promotion_service.build_plan(
            self._current_mappings,
            division_maps=self._current_div_maps,
            excluded_student_ids=set(),
            allow_pending_graduation=self.allow_pending_cb.isChecked(),
        )
        self.preview_table.setRowCount(0)
        for ch in full_plan["changes"]:
            sid = int(ch["student_id"])
            r = self.preview_table.rowCount()
            self.preview_table.insertRow(r)
            self.preview_table.setRowHeight(r, 38)

            cb = QCheckBox()
            cb.setChecked(sid not in self._excluded_ids)
            cb.stateChanged.connect(
                lambda state, student_id=sid: self._on_toggle_student(student_id, state)
            )
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(0, 0, 0, 0)
            wl.setAlignment(Qt.AlignCenter)
            wl.addWidget(cb)
            self.preview_table.setCellWidget(r, 0, wrap)

            old_lbl = f"{ch['old_class'] or ''} {ch['old_division'] or ''}".strip()
            if ch["action"] == "graduate":
                new_lbl = "Graduated (Inactive)"
            else:
                new_lbl = f"{ch['new_class'] or ''} {ch['new_division'] or ''}".strip()
            note = "Blocked: pending books" if ch["blocked"] else (
                "Excluded (repeater)" if sid in self._excluded_ids else ""
            )

            self.preview_table.setItem(r, 1, QTableWidgetItem(ch["student_code"]))
            self.preview_table.setItem(r, 2, QTableWidgetItem(ch["student_name"]))
            self.preview_table.setItem(r, 3, QTableWidgetItem(old_lbl))
            self.preview_table.setItem(r, 4, QTableWidgetItem(new_lbl))
            p_item = QTableWidgetItem(str(ch["pending_count"]) if ch["pending_count"] else "-")
            p_item.setTextAlignment(Qt.AlignCenter)
            self.preview_table.setItem(r, 5, p_item)
            self.preview_table.setItem(r, 6, QTableWidgetItem(note))

        self.run_btn.setEnabled(
            (plan["promote_count"] + plan["graduate_count"]) > 0
        )

    def _on_toggle_student(self, student_id: int, state: int):
        if state == Qt.Checked.value or state == 2:
            self._excluded_ids.discard(student_id)
        else:
            self._excluded_ids.add(student_id)
        self._rebuild_preview()

    def _export_preview(self):
        if not self._current_plan or not self._current_plan["changes"]:
            theme.show_info(self, "No preview rows to export.")
            return
        cols, rows = promotion_service.export_plan_rows(self._current_plan)
        filename = f"promotion_preview_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.xlsx"

        def on_ok(path):
            theme.show_success(self, f"Preview exported to:\n{path}")

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(
            self,
            excel_service.export_rows,
            on_ok,
            on_err,
            cols,
            rows,
            filename,
            sheet_title="Promotion Preview",
            report_title="Year-End Promotion Preview",
        )

    def _open_pending_books(self):
        if not self._current_plan or not self._current_plan["blocked_students"]:
            return
        ids = [int(s["student_id"]) for s in self._current_plan["blocked_students"]]
        dlg = PendingBooksDialog(ids, self)
        dlg.exec()
        self._rebuild_preview()

    def _run_promotion(self):
        if not self._current_plan:
            return
        plan = self._current_plan
        if not theme.confirm(
            self,
            f"This will promote {plan['promote_count']} student(s) and graduate "
            f"(deactivate) {plan['graduate_count']} student(s).\n\n"
            "A safety backup will be created automatically first. Continue?",
            title="Confirm Year-End Promotion",
            ok_text="Run Promotion",
        ):
            return

        safety_path = None
        try:
            safety_path = backup_service.create_safety_backup("auto_before_promotion")
        except (ServiceError, OSError) as exc:
            self.step2_error.setText(f"Could not create safety backup: {exc}")
            return

        try:
            result = promotion_service.apply_plan(
                plan, allow_pending_graduation=self.allow_pending_cb.isChecked()
            )
        except ServiceError as exc:
            self.step2_error.setText(str(exc))
            return

        self.applied = True
        self._last_result = result
        lines = [
            f"Run #{result['run_id']} applied successfully.",
            f"Academic Year: {result['academic_year_from']} → {result['academic_year_to']}",
            "",
            f"Promoted: {result['promoted']}",
            f"Graduated (deactivated): {result['graduated']}",
        ]
        if result["blocked_graduation"]:
            lines.append(f"Kept active (pending books): {result['blocked_graduation']}")
            for st in result["blocked_students"][:10]:
                lines.append(f"  - {st['student_code']} {st['name']} (Class {st['class_name']})")
        if safety_path:
            lines.extend(["", f"Safety backup saved at:\n{safety_path}"])
        self.result_label.setText("\n".join(lines))
        self.stack.setCurrentIndex(2)

    def _import_new_admissions(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select New Admissions Excel File", "", "Excel Files (*.xlsx *.xlsm)"
        )
        if not path:
            return

        def on_ok(summary):
            theme.show_info(self, summary.as_text(), "Admissions Import Summary")
            if self.main_window is not None and hasattr(self.main_window, "refresh_all"):
                self.main_window.refresh_all()

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(
            self.main_window or self,
            excel_service.import_students,
            on_ok,
            on_err,
            path,
        )


class PendingBooksDialog(QDialog):
    """Resolve unreturned books (Return / Mark Lost / Mark Damaged) before graduating."""

    def __init__(self, student_ids: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resolve Pending Books")
        self.setMinimumSize(760, 420)
        self._student_ids = [int(s) for s in (student_ids or ())]
        self._rows: list[dict] = []
        self.resolved_any = False
        self._build_ui()
        self._reload()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        title = QLabel("Resolve Pending Books Before Graduation")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        hint = QLabel(
            "Return each book, mark it Lost (reduces total stock by 1), "
            "or mark it Damaged (keeps total stock, stays unavailable)."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            "Student", "Book", "Issue Date", "Due Date", "Actions"
        ])
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(4, 270)
        cv.addWidget(self.table)
        layout.addWidget(card, 1)

        self.empty_label = QLabel("")
        self.empty_label.setObjectName("hintLabel")
        layout.addWidget(self.empty_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = theme.make_button("Done", "primary")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def _reload(self):
        try:
            self._rows = issue_service.get_pending_for_students(self._student_ids)
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            self._rows = []

        self.table.setRowCount(0)
        for rec in self._rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setRowHeight(r, 44)
            stu_lbl = f"{rec['student_name']} ({rec['student_code']})"
            self.table.setItem(r, 0, QTableWidgetItem(stu_lbl))
            self.table.setItem(r, 1, QTableWidgetItem(rec["book_title"]))
            self.table.setItem(r, 2, QTableWidgetItem(utils.format_display_date(rec.get("issue_date"))))
            self.table.setItem(r, 3, QTableWidgetItem(utils.format_display_date(rec.get("due_date"))))

            wrap = QWidget()
            hl = QHBoxLayout(wrap)
            hl.setContentsMargins(6, 4, 6, 4)
            hl.setSpacing(6)
            issue_id = int(rec["issue_id"])
            ret_btn = theme.make_button("Return", "secondary")
            ret_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_return(iid))
            lost_btn = theme.make_button("Lost", "danger")
            lost_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_mark(iid, "lost"))
            dmg_btn = theme.make_button("Damaged", "secondary")
            dmg_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_mark(iid, "damaged"))
            hl.addWidget(ret_btn)
            hl.addWidget(lost_btn)
            hl.addWidget(dmg_btn)
            self.table.setCellWidget(r, 4, wrap)

        if not self._rows:
            self.empty_label.setText("All pending books for these students are resolved.")
        else:
            self.empty_label.setText(f"{len(self._rows)} pending book(s) remaining.")

    def _do_return(self, issue_id: int):
        try:
            issue_service.return_book(issue_id, utils.today_str())
            self.resolved_any = True
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        self._reload()

    def _do_mark(self, issue_id: int, kind: str):
        title = "Mark Book Lost" if kind == "lost" else "Mark Book Damaged"
        prompt = (
            "Optional remark (marking LOST reduces total stock by 1):"
            if kind == "lost"
            else "Optional remark (marking DAMAGED keeps total stock but unavailable):"
        )
        remarks, ok = QInputDialog.getText(self, title, prompt)
        if not ok:
            return
        try:
            if kind == "lost":
                issue_service.mark_lost(issue_id, remarks)
            else:
                issue_service.mark_damaged(issue_id, remarks)
            self.resolved_any = True
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        self._reload()


class PromotionHistoryDialog(QDialog):
    """Browse past promotion runs and selectively undo the most recent run."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Promotion History")
        self.setMinimumSize(780, 520)
        self.did_undo = False
        self._runs: list[dict] = []
        self._build_ui()
        self._reload()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        title = QLabel("Year-End Promotion History")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        runs_card = QFrame()
        runs_card.setObjectName("card")
        rv = QVBoxLayout(runs_card)
        rv.setContentsMargins(0, 0, 0, 0)
        self.runs_table = QTableWidget(0, 6)
        self.runs_table.setHorizontalHeaderLabels([
            "Run #", "Date", "Academic Year", "Changes", "Status", "Summary"
        ])
        self.runs_table.setShowGrid(False)
        self.runs_table.verticalHeader().setVisible(False)
        self.runs_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.runs_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.runs_table.setSelectionMode(QTableWidget.SingleSelection)
        rh = self.runs_table.horizontalHeader()
        rh.setSectionResizeMode(5, QHeaderView.Stretch)
        self.runs_table.itemSelectionChanged.connect(self._on_run_selected)
        rv.addWidget(self.runs_table)
        layout.addWidget(runs_card, 1)

        det_lbl = QLabel("Changes in Selected Run")
        det_lbl.setObjectName("fieldLabel")
        layout.addWidget(det_lbl)

        det_card = QFrame()
        det_card.setObjectName("card")
        dv = QVBoxLayout(det_card)
        dv.setContentsMargins(0, 0, 0, 0)
        self.changes_table = QTableWidget(0, 5)
        self.changes_table.setHorizontalHeaderLabels([
            "Student ID", "Name", "Old Class/Div", "New Class/Div", "Status Change"
        ])
        self.changes_table.setShowGrid(False)
        self.changes_table.verticalHeader().setVisible(False)
        self.changes_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.changes_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        dv.addWidget(self.changes_table)
        layout.addWidget(det_card, 1)

        btn_row = QHBoxLayout()
        self.undo_btn = theme.make_button("Undo Last Promotion", "danger")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self._undo_last)
        btn_row.addWidget(self.undo_btn)
        btn_row.addStretch()
        close_btn = theme.make_button("Close", "secondary")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def _reload(self):
        self._runs = promotion_service.list_runs()
        self.runs_table.setRowCount(0)
        for run in self._runs:
            r = self.runs_table.rowCount()
            self.runs_table.insertRow(r)
            ay = f"{run.get('academic_year_from') or '-'} → {run.get('academic_year_to') or '-'}"
            self.runs_table.setItem(r, 0, QTableWidgetItem(f"#{run['id']}"))
            self.runs_table.setItem(r, 1, QTableWidgetItem(str(run.get("created_at") or "")))
            self.runs_table.setItem(r, 2, QTableWidgetItem(ay))
            self.runs_table.setItem(r, 3, QTableWidgetItem(str(run.get("change_count") or 0)))
            self.runs_table.setItem(r, 4, QTableWidgetItem(str(run.get("status") or "")))
            self.runs_table.setItem(r, 5, QTableWidgetItem(str(run.get("summary") or "")))
        self.changes_table.setRowCount(0)
        can_undo = bool(self._runs) and self._runs[0].get("status") == "APPLIED"
        self.undo_btn.setEnabled(can_undo)
        if self._runs:
            self.runs_table.selectRow(0)

    def _on_run_selected(self):
        row = self.runs_table.currentRow()
        if row < 0 or row >= len(self._runs):
            self.changes_table.setRowCount(0)
            return
        changes = promotion_service.get_run_changes(self._runs[row]["id"])
        self.changes_table.setRowCount(0)
        for ch in changes:
            r = self.changes_table.rowCount()
            self.changes_table.insertRow(r)
            old_cd = f"{ch.get('old_class') or ''} {ch.get('old_division') or ''}".strip()
            new_cd = f"{ch.get('new_class') or ''} {ch.get('new_division') or ''}".strip()
            st_chg = f"{ch['old_status']} → {ch['new_status']}"
            self.changes_table.setItem(r, 0, QTableWidgetItem(ch["student_code"]))
            self.changes_table.setItem(r, 1, QTableWidgetItem(ch["student_name"]))
            self.changes_table.setItem(r, 2, QTableWidgetItem(old_cd))
            self.changes_table.setItem(r, 3, QTableWidgetItem(new_cd))
            self.changes_table.setItem(r, 4, QTableWidgetItem(st_chg))

    def _undo_last(self):
        if not theme.confirm(
            self,
            "Undo the most recent promotion run?\n\n"
            "Students edited or deleted after the promotion will be skipped and listed.",
            title="Confirm Undo",
            ok_text="Undo",
        ):
            return
        try:
            res = promotion_service.undo_last_run()
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        self.did_undo = True
        lines = [
            f"Run #{res['run_id']} undone.",
            f"Reverted: {res['reverted']}",
            f"Skipped: {res['skipped']}",
        ]
        for st in res["skipped_students"][:15]:
            lines.append(f"  - {st['student_code']} {st['student_name']}: {st['reason']}")
        theme.show_info(self, "\n".join(lines), "Undo Summary")
        self._reload()
