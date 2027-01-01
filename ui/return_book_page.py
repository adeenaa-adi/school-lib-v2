"""Return Book page: search pending issues, select one, and return it."""

import logging

from PySide6.QtCore import QDate, QTimer, Qt
from PySide6.QtWidgets import (
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app import config, utils
from services import ServiceError, issue_service
from ui import theme
from ui.table_helpers import ActionButtonsDelegate, BadgeDelegate, DictTableModel

logger = logging.getLogger(__name__)


class ReturnBookPage(QWidget):
    """Pending returns table + selected issue detail + return form."""

    COLUMNS = [
        "Issue ID", "Student Code", "Student Name", "Book Title",
        "Issue Date", "Due Date", "Overdue Days", "Status", "Action",
    ]

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.selected_issue = None
        self._last_date = QDate.currentDate()
        self._rows = []
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)

        title = QLabel("Return Book")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Search pending returns and record book returns.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by Student ID, Student Name, or Book Title")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(80)
        self._search_timer.timeout.connect(self.refresh)
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        layout.addWidget(self.search_input)

        self.model = DictTableModel(
            self.COLUMNS,
            row_fn=lambda rec: (
                str(rec.get("issue_id")),
                rec.get("student_code") or "",
                rec.get("student_name") or "",
                rec.get("book_title") or "",
                utils.format_display_date(rec.get("issue_date")),
                utils.format_display_date(rec.get("due_date")),
                str(rec.get("overdue_days", 0)) if rec.get("overdue_days", 0) else "-",
                "OVERDUE" if rec.get("overdue_days", 0) > 0 else "ISSUED",
                "",
            ),
            bg_fn=lambda rec, col: "#FEF2F2" if col < 7 and rec.get("overdue_days", 0) > 0 else None,
            fg_fn=lambda rec, col: "#991B1B" if col == 6 and rec.get("overdue_days", 0) > 0 else None,
            parent=self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(56)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.badge_delegate = BadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(7, self.badge_delegate)
        self.actions_delegate = ActionButtonsDelegate(
            [("return", "Return", "primary", 100)],
            parent=self.table,
        )
        self.actions_delegate.clicked.connect(self._on_action)
        self.table.setItemDelegateForColumn(8, self.actions_delegate)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.Fixed)
        header.setSectionResizeMode(7, QHeaderView.Fixed)
        header.setSectionResizeMode(8, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 140)
        self.table.setColumnWidth(2, 180)
        self.table.setColumnWidth(6, 120)
        self.table.setColumnWidth(7, 130)
        self.table.setColumnWidth(8, 140)
        self.table.selectionModel().selectionChanged.connect(self._on_selected)
        layout.addWidget(self.table, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        layout.addWidget(self.status_label)

        layout.addWidget(self._detail_panel())

    def _detail_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        v = QVBoxLayout(frame)
        v.setContentsMargins(16, 14, 16, 16)
        v.setSpacing(10)

        header = QLabel("Return Details")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        info_grid = QHBoxLayout()
        info_grid.setSpacing(24)

        left = QVBoxLayout()
        left.setSpacing(4)
        self.detail_student = QLabel("Student: —")
        self.detail_student.setObjectName("fieldLabel")
        self.detail_book = QLabel("Book: —")
        self.detail_book.setObjectName("fieldLabel")
        left.addWidget(self.detail_student)
        left.addWidget(self.detail_book)
        info_grid.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(4)
        self.detail_issue_date = QLabel("Issue Date: —")
        self.detail_issue_date.setObjectName("fieldLabel")
        self.detail_due_date = QLabel("Due Date: —")
        self.detail_due_date.setObjectName("fieldLabel")
        right.addWidget(self.detail_issue_date)
        right.addWidget(self.detail_due_date)
        info_grid.addLayout(right)

        v.addLayout(info_grid)

        form_row = QHBoxLayout()
        form_row.setSpacing(16)

        date_box = QVBoxLayout()
        date_box.addWidget(self._field_label("Return Date *"))
        self.return_date = QDateEdit()
        self.return_date.setCalendarPopup(True)
        self.return_date.setDisplayFormat("yyyy-MM-dd")
        self.return_date.setDate(QDate.currentDate())
        date_box.addWidget(self.return_date)
        form_row.addLayout(date_box)

        remarks_box = QVBoxLayout()
        remarks_box.addWidget(self._field_label("Remarks"))
        self.remarks_input = QLineEdit()
        self.remarks_input.setPlaceholderText("Optional")
        remarks_box.addWidget(self.remarks_input)
        form_row.addLayout(remarks_box, 1)

        v.addLayout(form_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.return_button = theme.make_button("Return Book", "primary")
        self.return_button.setEnabled(False)
        self.return_button.clicked.connect(self._return)
        btn_row.addWidget(self.return_button)
        v.addLayout(btn_row)

        return frame

    def _field_label(self, text) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def refresh(self):
        today = QDate.currentDate()
        if today != self._last_date:
            self._last_date = today
            self.return_date.setDate(today)
        self.selected_issue = None
        self.return_button.setEnabled(False)
        self._clear_detail()
        try:
            rows = issue_service.get_pending_returns(
                self.search_input.text(), limit=config.MAX_TABLE_ROWS + 1
            )
        except ServiceError:
            logger.exception("Failed to load pending returns")
            return
        # shortcut: tables cap at MAX_TABLE_ROWS to stay responsive, replace
        # with a model/view if browsing all rows at once is needed.
        has_more = len(rows) > config.MAX_TABLE_ROWS
        self._rows = rows[:config.MAX_TABLE_ROWS]
        self.model.set_rows(self._rows)
        if not rows:
            self.status_label.setText(
                "No pending returns. All issued books are returned."
            )
        elif has_more:
            self.status_label.setText(
                f"Showing first {len(self._rows)}+ pending return(s). "
                "Refine your search."
            )
        else:
            self.status_label.setText(f"{len(rows)} pending return(s).")

    def _on_action(self, action_key: str, row: int):
        if action_key == "return":
            rec = self.model.row_data(row)
            if rec is not None:
                self._return_record(rec)

    def _return_record(self, rec):
        self._return(target_issue=rec)

    def _on_selected(self, *_args):
        sel = self.table.selectionModel().selectedRows()
        row = sel[0].row() if sel else -1
        if row < 0 or row >= len(self._rows):
            self.selected_issue = None
            self.return_button.setEnabled(False)
            self._clear_detail()
            return
        self.selected_issue = self._rows[row]
        self.return_button.setEnabled(True)
        rec = self.selected_issue
        overdue = rec.get("overdue_days", 0)
        overdue_text = f" (Overdue by {overdue} day{'s' if overdue != 1 else ''})" if overdue else ""
        self.detail_student.setText(f"Student: {rec.get('student_name')} ({rec.get('student_code')})")
        self.detail_book.setText(f"Book: {rec.get('book_title')}")
        self.detail_issue_date.setText(f"Issue Date: {utils.format_display_date(rec.get('issue_date'))}")
        self.detail_due_date.setText(f"Due Date: {utils.format_display_date(rec.get('due_date'))}{overdue_text}")

    def _clear_detail(self):
        self.detail_student.setText("Student: —")
        self.detail_book.setText("Book: —")
        self.detail_issue_date.setText("Issue Date: —")
        self.detail_due_date.setText("Due Date: —")

    def _return(self, target_issue=None):
        issue = target_issue if target_issue is not None else self.selected_issue
        if issue is None:
            return
        return_date = self.return_date.date().toString("yyyy-MM-dd")
        remarks = self.remarks_input.text().strip() or None
        try:
            issue_service.return_book(
                issue["issue_id"], return_date, remarks
            )
            theme.show_success(self, "Book returned successfully.")
            self.remarks_input.clear()
            today = QDate.currentDate()
            self._last_date = today
            self.return_date.setDate(today)
            self.table.clearSelection()
            self.main_window.refresh_all()
        except ServiceError as exc:
            theme.show_error(self, str(exc))
