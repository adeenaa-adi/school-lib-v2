"""Student Management page: list, search, filter, add/edit, delete,
view issue history, and Excel import/export."""

import logging

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import config, utils
from services import ServiceError, backup_service, excel_service, student_service
from ui import theme
from ui.table_helpers import ActionButtonsDelegate, BadgeDelegate, DictTableModel
from ui.workers import run_worker

logger = logging.getLogger(__name__)


class StudentFormDialog(QDialog):
    """Modal Add/Edit student form."""

    def __init__(self, parent=None, student: dict = None):
        super().__init__(parent)
        self.student = student
        self.setWindowTitle("Edit Student" if student else "Add Student")
        self.setMinimumWidth(440)
        self._build_ui()
        if student:
            self._load(student)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)

        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("Admission number / student ID")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Enter student name")
        self.class_input = QLineEdit()
        self.class_input.setPlaceholderText("Enter class")
        self.division_input = QLineEdit()
        self.division_input.setPlaceholderText("Enter division")
        self.division_input.textChanged.connect(self._uppercase_division)
        self.status_input = QComboBox()
        self.status_input.addItems(["ACTIVE", "INACTIVE"])

        form.addRow(self._req("Student ID"), self.code_input)
        form.addRow(self._req("Student Name"), self.name_input)
        form.addRow("Class", self.class_input)
        form.addRow("Division", self.division_input)
        form.addRow("Status", self.status_input)
        layout.addLayout(form)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = theme.make_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        save = theme.make_button("Save Student", "primary")
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _uppercase_division(self):
        text = self.division_input.text()
        upper = text.upper()
        if upper != text:
            pos = self.division_input.cursorPosition()
            self.division_input.blockSignals(True)
            self.division_input.setText(upper)
            self.division_input.setCursorPosition(pos)
            self.division_input.blockSignals(False)

    def _req(self, text) -> QLabel:
        label = QLabel(f"{text} *")
        label.setObjectName("fieldLabel")
        return label

    def _load(self, student):
        self.code_input.setText(student.get("student_code") or "")
        self.name_input.setText(student.get("name") or "")
        self.class_input.setText(student.get("class_name") or "")
        self.division_input.setText(student.get("division") or "")
        self.status_input.setCurrentText(student.get("status") or "ACTIVE")

    def _validate(self) -> bool:
        code = self.code_input.text().strip()
        name = self.name_input.text().strip()
        if not code:
            self.error_label.setText("Student ID is required.")
            self.code_input.setFocus()
            return False
        if not name:
            self.error_label.setText("Student name is required.")
            self.name_input.setFocus()
            return False
        return True

    def _save(self):
        self.error_label.setText("")
        if not self._validate():
            return
        data = {
            "student_code": self.code_input.text(),
            "name": self.name_input.text(),
            "class_name": self.class_input.text(),
            "division": self.division_input.text(),
            "status": self.status_input.currentText(),
        }
        try:
            if self.student:
                student_service.update_student(self.student["id"], data)
            else:
                student_service.add_student(data)
            self.accept()
        except ServiceError as exc:
            self.error_label.setText(str(exc))


class StudentHistoryDialog(QDialog):
    """Read-only dialog showing a student's full issue history."""

    def __init__(self, parent, student: dict):
        super().__init__(parent)
        self.setWindowTitle(f"Issue History — {student.get('name')}")
        self.setMinimumSize(640, 400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)

        heading = QLabel(
            f"{student.get('name')}  ·  {student.get('student_code')}  ·  "
            f"Class {student.get('class_name') or '-'} {student.get('division') or ''}"
        )
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)

        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            ["Book Title", "Issue Date", "Due Date", "Return Date", "Remarks"]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(table)

        try:
            history = student_service.get_student_history(student["id"])
        except ServiceError as exc:
            history = []
            layout.addWidget(QLabel(f"Unable to load history: {exc}"))
        if not history:
            layout.addWidget(QLabel("This student has no issue history yet."))
        for rec in history:
            r = table.rowCount()
            table.insertRow(r)
            table.setItem(r, 0, QTableWidgetItem(rec.get("book_title") or ""))
            table.setItem(r, 1, QTableWidgetItem(utils.format_display_date(rec.get("issue_date"))))
            table.setItem(r, 2, QTableWidgetItem(utils.format_display_date(rec.get("due_date"))))
            table.setItem(r, 3, QTableWidgetItem(utils.format_display_date(rec.get("return_date"))))
            table.setItem(r, 4, QTableWidgetItem(rec.get("remarks") or ""))
        for col, w in ((0, 250), (1, 120), (2, 120), (3, 120), (4, 180)):
            table.setColumnWidth(col, w)

        close = theme.make_button("Close", "secondary")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)


class YearEndPromotionDialog(QDialog):
    """Bulk year-end class promotion and graduation dialog."""

    _ACTIONS = [
        ("promote", "Promote"),
        ("graduate", "Graduate (Deactivate)"),
        ("skip", "Skip"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Year-End Class Promotion")
        self.setMinimumSize(720, 480)
        self._row_controls = []
        self._classes = student_service.get_class_summary()
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        title = QLabel("Year-End Class Promotion / Rollover")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        hint = QLabel(
            "Review each class mapping below. All changes apply atomically "
            "(no double-promotion) after creating an automatic safety backup."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            "Current Class", "Active", "Pending Books", "Action", "Target Class"
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setColumnWidth(3, 190)

        action_to_idx = {key: idx for idx, (key, _) in enumerate(self._ACTIONS)}
        for info in self._classes:
            r = self.table.rowCount()
            self.table.insertRow(r)
            self.table.setRowHeight(r, 44)
            self.table.setItem(r, 0, QTableWidgetItem(info["class_name"]))
            active_item = QTableWidgetItem(str(info["active_count"]))
            active_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(r, 1, active_item)
            pending_item = QTableWidgetItem(str(info["pending_students"]))
            pending_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(r, 2, pending_item)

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
            self.table.setCellWidget(r, 3, combo)
            self.table.setCellWidget(r, 4, target)
            self._row_controls.append((info, combo, target))

        layout.addWidget(self.table, 1)

        self.allow_pending_cb = QCheckBox(
            "Allow graduating students who still have unreturned books"
        )
        layout.addWidget(self.allow_pending_cb)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        if not self._classes:
            self.error_label.setText("No active students with a class assigned.")

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = theme.make_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        self.run_btn = theme.make_button("Run Promotion", "primary")
        self.run_btn.setEnabled(bool(self._classes))
        self.run_btn.clicked.connect(self._run_promotion)
        buttons.addWidget(cancel)
        buttons.addWidget(self.run_btn)
        layout.addLayout(buttons)

    def _run_promotion(self):
        self.error_label.setText("")
        mappings = []
        promote_est = 0
        grad_est = 0
        for info, combo, target in self._row_controls:
            action_key = self._ACTIONS[combo.currentIndex()][0]
            to_class = target.text().strip()
            if action_key == "promote" and not to_class:
                self.error_label.setText(
                    f"Please enter a target class for '{info['class_name']}'."
                )
                target.setFocus()
                return
            if action_key == "promote" and to_class != info["class_name"]:
                promote_est += info["active_count"]
            elif action_key == "graduate":
                grad_est += info["active_count"]
            mappings.append({
                "from_class": info["class_name"],
                "action": action_key,
                "to_class": to_class,
            })

        if not promote_est and not grad_est:
            self.error_label.setText("No class changes selected.")
            return

        if not theme.confirm(
            self,
            f"This will promote up to {promote_est} student(s) and graduate "
            f"(deactivate) up to {grad_est} student(s).\n\n"
            "A safety backup will be created automatically first. Continue?",
            title="Confirm Year-End Promotion",
            ok_text="Run Promotion",
        ):
            return

        safety_path = None
        try:
            safety_path = backup_service.create_safety_backup("auto_before_promotion")
        except (ServiceError, OSError) as exc:
            self.error_label.setText(f"Could not create safety backup: {exc}")
            return

        try:
            result = student_service.promote_classes(
                mappings,
                allow_pending_graduation=self.allow_pending_cb.isChecked(),
            )
        except ServiceError as exc:
            self.error_label.setText(str(exc))
            return

        lines = [
            "Year-end promotion complete.",
            "",
            f"Promoted: {result['promoted']}",
            f"Graduated (deactivated): {result['graduated']}",
        ]
        if result["blocked_graduation"]:
            lines.append(
                f"Kept active (unreturned books): {result['blocked_graduation']}"
            )
            for st in result["blocked_students"][:15]:
                lines.append(
                    f"  - {st['student_code']} {st['name']} (Class {st['class_name']})"
                )
            if len(result["blocked_students"]) > 15:
                lines.append(
                    f"  ...and {len(result['blocked_students']) - 15} more."
                )
        if safety_path:
            lines.extend(["", f"Safety backup saved at:\n{safety_path}"])
        theme.show_info(self, "\n".join(lines), "Promotion Summary")
        self.accept()


class StudentsPage(QWidget):
    """Student Management screen."""

    COLUMNS = ["Student ID", "Name", "Class", "Division", "Status", "Actions"]

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        title = QLabel("Student Management")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Manage student records and view issue history.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        actions = QHBoxLayout()
        add_btn = theme.make_button("Add Student", "primary")
        add_btn.clicked.connect(self._add_student)
        import_btn = theme.make_button("Import from Excel", "secondary")
        import_btn.clicked.connect(self._import_excel)
        export_btn = theme.make_button("Export to Excel", "success")
        export_btn.clicked.connect(self._export_excel)
        promote_btn = theme.make_button("Year-End Promotion", "secondary")
        promote_btn.clicked.connect(self._year_end_promotion)
        actions.addWidget(add_btn)
        actions.addWidget(import_btn)
        actions.addWidget(export_btn)
        actions.addWidget(promote_btn)
        actions.addStretch()
        layout.addLayout(actions)

        filters = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search by student ID, name, class, or division"
        )
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(80)
        self._search_timer.timeout.connect(self.refresh)
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All Status", "Active", "Inactive"])
        self.status_filter.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.search_input, 3)
        filters.addWidget(self.status_filter, 1)
        layout.addLayout(filters)

        self.model = DictTableModel(
            self.COLUMNS,
            row_fn=lambda st: (
                st.get("student_code") or "",
                st.get("name") or "",
                st.get("class_name") or "",
                st.get("division") or "",
                st.get("status") or "",
                "",
            ),
            sort_key_fn=self._sort_key,
            parent=self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(56)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.badge_delegate = BadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(4, self.badge_delegate)
        self.actions_delegate = ActionButtonsDelegate(
            [
                ("edit", "Edit", "secondary", 64),
                ("history", "History", "secondary", 78),
                ("delete", "Delete", "danger", 80),
            ],
            parent=self.table,
        )
        self.actions_delegate.clicked.connect(self._on_action)
        self.table.setItemDelegateForColumn(5, self.actions_delegate)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSortIndicator(-1, Qt.AscendingOrder)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in ((0, 150), (2, 120), (3, 100), (4, 130), (5, 280)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)
        layout.addWidget(self.table)

        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        layout.addWidget(self.status_label)

    def refresh(self):
        status_map = {"Active": "ACTIVE", "Inactive": "INACTIVE"}
        status = status_map.get(self.status_filter.currentText())
        try:
            students = student_service.get_students(
                search=self.search_input.text(),
                status=status,
                limit=config.MAX_TABLE_ROWS + 1,
            )
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        # shortcut: tables cap at MAX_TABLE_ROWS to stay responsive, replace
        # with a model/view if browsing all rows at once is needed.
        has_more = len(students) > config.MAX_TABLE_ROWS
        shown = students[:config.MAX_TABLE_ROWS]
        self._populate(shown)
        if not students:
            self.status_label.setText(
                "No students added yet. Click \"Add Student\" to register a student."
            )
        elif has_more:
            self.status_label.setText(
                f"Showing first {len(shown)}+ student(s). Refine your search."
            )
        else:
            self.status_label.setText(f"{len(shown)} student(s) shown.")

    @staticmethod
    def _sort_key(st: dict, col: int):
        keys = ("student_code", "name", "class_name", "division", "status")
        if col < len(keys):
            return (st.get(keys[col]) or "").lower()
        return ""

    def _populate(self, students):
        self.model.set_rows(students)

    def _on_action(self, action_key: str, row: int):
        student = self.model.row_data(row)
        if student is None:
            return
        if action_key == "edit":
            self._edit_student(student)
        elif action_key == "history":
            self._view_history(student)
        elif action_key == "delete":
            self._delete_student(student)

    # -- Actions -----------------------------------------------------------
    def _year_end_promotion(self):
        try:
            dialog = YearEndPromotionDialog(self)
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        if dialog.exec() == QDialog.Accepted:
            self.main_window.refresh_all()

    def _add_student(self):
        dialog = StudentFormDialog(self)
        if dialog.exec() == QDialog.Accepted:
            theme.show_success(self, "Student added successfully.")
            self.main_window.refresh_all()

    def _edit_student(self, student):
        try:
            fresh = student_service.get_student(student["id"])
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            self.refresh()
            return
        if fresh is None:
            theme.show_error(self, "Student not found. They may have been deleted.")
            self.refresh()
            return
        dialog = StudentFormDialog(self, fresh)
        if dialog.exec() == QDialog.Accepted:
            theme.show_success(self, "Student updated successfully.")
            self.main_window.refresh_all()

    def _view_history(self, student):
        StudentHistoryDialog(self, student).exec()

    def _delete_student(self, student):
        if not theme.confirm(
            self,
            "Are you sure you want to permanently delete this student?\n\n"
            "This action cannot be undone.",
            title="Delete Student",
            ok_text="Delete",
        ):
            return
        try:
            student_service.delete_student(student["id"])
            theme.show_success(self, "Student deleted successfully.")
            self.main_window.refresh_all()
        except ServiceError as exc:
            theme.show_error(self, str(exc))

    def _import_excel(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Students Excel File", "", "Excel Files (*.xlsx *.xlsm)"
        )
        if not path:
            return

        def on_ok(summary):
            theme.show_info(self, summary.as_text(), "Import Summary")
            self.main_window.refresh_all()

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(self.main_window or self, excel_service.import_students, on_ok, on_err, path)

    def _export_excel(self):
        status_map = {"Active": "ACTIVE", "Inactive": "INACTIVE"}
        status = status_map.get(self.status_filter.currentText())
        try:
            students = student_service.get_students(
                search=self.search_input.text(), status=status
            )
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return

        def on_ok(path):
            theme.show_success(
                self, f"Students exported successfully.\nFile saved at:\n{path}"
            )

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(self.main_window or self, excel_service.export_students, on_ok, on_err, students)
