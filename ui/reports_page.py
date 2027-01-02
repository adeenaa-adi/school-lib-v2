"""Reports page: unified filter toolbar, auto-loaded results, and Excel export."""

import logging
from datetime import datetime

from PySide6.QtCore import QDate, QTimer, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app import config, utils
from services import ServiceError, excel_service, report_service, student_service
from ui import theme
from ui.table_helpers import CleanRowDelegate, DictTableModel
from ui.workers import run_progress_worker, run_worker

logger = logging.getLogger(__name__)

REPORT_TYPES = [
    "All Books",
    "Available Books",
    "Issued Books",
    "Returned Books",
    "Pending Returns",
    "Overdue Books",
    "Lost / Damaged Books",
    "Students",
    "Student-wise Issue History",
    "Date-wise Issue Report",
    "Date-wise Return Report",
    "Most Issued Books",
]

REPORT_MAP = {
    "All Books": report_service.report_all_books,
    "Available Books": report_service.report_available_books,
    "Issued Books": report_service.report_issued_books,
    "Returned Books": report_service.report_returned_books,
    "Pending Returns": report_service.report_pending_returns,
    "Overdue Books": report_service.report_overdue,
    "Lost / Damaged Books": report_service.report_lost_damaged,
    "Students": report_service.report_students,
    "Student-wise Issue History": None,
    "Date-wise Issue Report": report_service.report_date_wise_issue,
    "Date-wise Return Report": report_service.report_date_wise_return,
    "Most Issued Books": report_service.report_most_issued_books,
}

NEEDS_DATE_FILTER = {
    "Issued Books",
    "Returned Books",
    "Lost / Damaged Books",
    "Date-wise Issue Report",
    "Date-wise Return Report",
    "Most Issued Books",
}

DATE_WISE_ONLY = {"Date-wise Issue Report", "Date-wise Return Report"}

STUDENT_HISTORY_TYPE = "Student-wise Issue History"


class ReportsPage(QWidget):
    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._columns = []
        self._rows = []
        self._student_rows = []
        self._last_date = QDate.currentDate()
        self._report_gen: int = 0
        self._student_search_timer = QTimer(self)
        self._student_search_timer.setSingleShot(True)
        self._student_search_timer.setInterval(80)
        self._student_search_timer.timeout.connect(self._search_students)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        # Header row
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Reports")
        title.setObjectName("pageTitle")
        subtitle = QLabel("View library reports and export them to Excel.")
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        self.export_btn = theme.make_button(
            "Export Excel", "secondary", icon_name="download"
        )
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self._export)
        header_row.addWidget(self.export_btn)

        generate_btn = theme.make_button("Generate Report", "primary", icon_name="reports")
        generate_btn.clicked.connect(self._generate)
        header_row.addWidget(generate_btn)
        layout.addLayout(header_row)

        # Unified white card
        card = QFrame()
        card.setObjectName("card")
        card_v = QVBoxLayout(card)
        card_v.setContentsMargins(0, 0, 0, 0)
        card_v.setSpacing(0)

        # Filter toolbar
        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(16, 14, 16, 14)
        t_row.setSpacing(10)

        type_lbl = QLabel("Report Type")
        type_lbl.setObjectName("fieldLabel")
        t_row.addWidget(type_lbl)

        self.type_combo = QComboBox()
        self.type_combo.setMinimumWidth(220)
        for r in REPORT_TYPES:
            self.type_combo.addItem(r)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        t_row.addWidget(self.type_combo)

        self.search_input = theme.make_search_input("Filter report records...")
        t_row.addWidget(self.search_input, 1)

        self.date_from_label = QLabel("From:")
        self.date_from_label.setObjectName("fieldLabel")
        self.date_from = QDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setDisplayFormat("yyyy-MM-dd")
        self.date_from.setDate(QDate(2000, 1, 1))
        self.date_to_label = QLabel("To:")
        self.date_to_label.setObjectName("fieldLabel")
        self.date_to = QDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setDisplayFormat("yyyy-MM-dd")
        self.date_to.setDate(QDate.currentDate())

        self.year_label = QLabel("Year:")
        self.year_label.setObjectName("fieldLabel")
        self.year_combo = QComboBox()
        self.year_combo.setMinimumWidth(115)
        self.year_combo.addItem("All Years", "")
        self.year_combo.currentIndexChanged.connect(self._on_year_changed)

        t_row.addWidget(self.year_label)
        t_row.addWidget(self.year_combo)
        t_row.addWidget(self.date_from_label)
        t_row.addWidget(self.date_from)
        t_row.addWidget(self.date_to_label)
        t_row.addWidget(self.date_to)
        card_v.addWidget(toolbar)

        # Conditional student selector
        self.student_selector = QFrame()
        self.student_selector.setStyleSheet(
            "background: #F8FAFC; border: none; border-bottom: 1px solid #E5E7EB;"
        )
        sel_layout = QVBoxLayout(self.student_selector)
        sel_layout.setContentsMargins(16, 12, 16, 12)
        sel_layout.setSpacing(8)
        sel_header = QLabel("Select a student to view their issue history:")
        sel_header.setObjectName("fieldLabel")
        sel_layout.addWidget(sel_header)
        self.student_search_input = theme.make_search_input(
            "Search by student ID, name, or class..."
        )
        self.student_search_input.textChanged.connect(
            lambda _: self._student_search_timer.start()
        )
        sel_layout.addWidget(self.student_search_input)
        self.student_model = DictTableModel(
            ["STUDENT ID", "NAME", "CLASS"],
            row_fn=lambda st: (
                st.get("student_code") or "",
                st.get("name") or "",
                f"{st.get('class_name') or ''} {st.get('division') or ''}".strip(),
            ),
            align_center=False,
            parent=self,
        )
        st_wrap = QFrame()
        st_wrap.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 8px;"
        )
        st_v = QVBoxLayout(st_wrap)
        st_v.setContentsMargins(1, 1, 1, 1)
        self.student_table = QTableView()
        self.student_table.setModel(self.student_model)
        self.student_table.setShowGrid(False)
        self.student_table.verticalHeader().setVisible(False)
        self.student_table.verticalHeader().setDefaultSectionSize(38)
        self.student_table.setEditTriggers(QTableView.NoEditTriggers)
        self.student_table.setSelectionBehavior(QTableView.SelectRows)
        self.student_table.setSelectionMode(QTableView.SingleSelection)
        self.student_table.setItemDelegate(
            CleanRowDelegate(self.student_table, show_left_accent=True)
        )
        self.student_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.student_table.setMaximumHeight(160)
        self.student_table.selectionModel().selectionChanged.connect(
            self._on_student_selected
        )
        st_v.addWidget(self.student_table)
        sel_layout.addWidget(st_wrap)
        self.student_selector.setVisible(False)
        card_v.addWidget(self.student_selector)

        # Stacked table / empty state
        self.result_stack = QStackedWidget()
        self.report_model = DictTableModel(
            [],
            row_fn=lambda row: list(row.values()),
            align_center=False,
            parent=self,
        )
        self.table = QTableView()
        self.table.setModel(self.report_model)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setItemDelegate(CleanRowDelegate(self.table))
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        self.result_stack.addWidget(self.table)
        self.empty_state = theme.EmptyStateWidget(
            "reports",
            "No report data yet",
            "Choose a report type and click Generate Report to view records.",
            icon_bg="#EFF6FF",
            icon_fg="#2563EB",
        )
        self.result_stack.addWidget(self.empty_state)
        card_v.addWidget(self.result_stack, 1)

        footer = QFrame()
        footer.setStyleSheet(
            "background: #FFFFFF; border: none; border-top: 1px solid #F1F5F9; "
            "border-bottom-left-radius: 12px; border-bottom-right-radius: 12px;"
        )
        f_row = QHBoxLayout(footer)
        f_row.setContentsMargins(16, 10, 16, 10)
        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        f_row.addWidget(self.status_label)
        f_row.addStretch()
        card_v.addWidget(footer)

        layout.addWidget(card, 1)
        self._on_type_changed()

    def _current_type(self):
        return REPORT_TYPES[self.type_combo.currentIndex()]

    def _sync_today(self):
        today = QDate.currentDate()
        if today != self._last_date:
            if self.date_to.date() == self._last_date:
                self.date_to.setDate(today)
            self._last_date = today

    def _on_type_changed(self):
        self._student_search_timer.stop()
        self._report_gen += 1
        self._sync_today()
        self._clear_main_table()
        self.export_btn.setEnabled(False)
        self.status_label.setText("")

        report_type = self._current_type()
        is_student_history = report_type == STUDENT_HISTORY_TYPE
        needs_date = report_type in NEEDS_DATE_FILTER
        needs_search = report_type not in DATE_WISE_ONLY and not is_student_history

        self.year_label.setVisible(needs_date)
        self.year_combo.setVisible(needs_date)
        self.date_from_label.setVisible(needs_date)
        self.date_from.setVisible(needs_date)
        self.date_to_label.setVisible(needs_date)
        self.date_to.setVisible(needs_date)
        self.search_input.setVisible(needs_search)
        self.student_selector.setVisible(is_student_history)

        if is_student_history:
            self._clear_student_table()
            self._search_students()

    def _refresh_years(self):
        current = self.year_combo.currentData() or ""
        self.year_combo.blockSignals(True)
        self.year_combo.clear()
        self.year_combo.addItem("All Years", "")
        for yr in report_service.list_academic_years():
            self.year_combo.addItem(yr, yr)
        idx = self.year_combo.findData(current)
        self.year_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.year_combo.blockSignals(False)

    def _on_year_changed(self):
        ay = self.year_combo.currentData() or ""
        if not ay:
            self.date_from.setDate(QDate(2000, 1, 1))
            self.date_to.setDate(QDate.currentDate())
            return
        rng = utils.academic_year_date_range(ay)
        if rng is not None:
            start = QDate.fromString(rng[0], "yyyy-MM-dd")
            end = QDate.fromString(rng[1], "yyyy-MM-dd")
            if start.isValid() and end.isValid():
                self.date_from.setDate(start)
                self.date_to.setDate(end)

    def refresh(self):
        """Auto-load default report on first visit and keep visible report synced."""
        self._sync_today()
        self._refresh_years()
        if self._current_type() == STUDENT_HISTORY_TYPE:
            self._search_students()
        else:
            self._generate()

    def _generate(self):
        report_type = self._current_type()
        if report_type == STUDENT_HISTORY_TYPE:
            self._search_students()
            self._columns, self._rows = [], []
            self._render([], [])
            self.export_btn.setEnabled(False)
            self.status_label.setText("Select a student from the list above.")
            return

        func = REPORT_MAP[report_type]
        search = self.search_input.text()
        date_from = self.date_from.date().toString("yyyy-MM-dd")
        date_to = self.date_to.date().toString("yyyy-MM-dd")

        self._report_gen += 1
        gen = self._report_gen
        self.status_label.setText("Generating report...")
        self.export_btn.setEnabled(False)

        def _fetch():
            if report_type in NEEDS_DATE_FILTER:
                if report_type in DATE_WISE_ONLY:
                    return func(date_from, date_to)
                return func(search, date_from, date_to)
            return func(search)

        def on_ok(result):
            if gen != self._report_gen or self._current_type() != report_type:
                return
            columns, rows = result
            self._columns, self._rows = columns, rows
            shown, total = self._render(columns, rows)
            self.export_btn.setEnabled(bool(rows))
            if not total:
                self.status_label.setText("No records found.")
            elif shown < total:
                self.status_label.setText(
                    f"Showing first {shown} of {total} record(s). Refine your search."
                )
            else:
                self.status_label.setText(f"{total} record(s) found.")

        def on_err(msg):
            if gen != self._report_gen:
                return
            self.status_label.setText(f"Error: {msg}")

        run_worker(self.main_window or self, _fetch, on_ok, on_err)

    def _search_students(self):
        if self._current_type() != STUDENT_HISTORY_TYPE:
            return
        text = self.student_search_input.text()
        try:
            students = student_service.get_students(
                search=text, limit=config.MAX_TABLE_ROWS
            )
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        self._student_rows = students[:config.MAX_TABLE_ROWS]
        self.student_model.set_rows(self._student_rows)
        self._clear_main_table()
        self.export_btn.setEnabled(False)

    def _on_student_selected(self, *_args):
        sel = self.student_table.selectionModel().selectedRows()
        row = sel[0].row() if sel else -1
        if row < 0 or row >= len(self._student_rows):
            self._clear_main_table()
            self.export_btn.setEnabled(False)
            return
        student = self._student_rows[row]
        try:
            columns, rows = report_service.report_student_history(student["id"])
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        self._columns, self._rows = columns, rows
        shown, total = self._render(columns, rows)
        self.export_btn.setEnabled(bool(rows))
        name = student.get("name", "")
        if not total:
            self.status_label.setText("No issue history for this student.")
        elif shown < total:
            self.status_label.setText(
                f"Showing first {shown} of {total} record(s) for {name}. "
                "Narrow the report to see the rest."
            )
        else:
            self.status_label.setText(f"{total} record(s) for {name}.")

    def _clear_student_table(self):
        self.student_model.set_rows([])
        self._student_rows = []

    def _clear_main_table(self):
        self.report_model.set_headers([])
        self.report_model.set_rows([])
        self._columns = []
        self._rows = []
        self.result_stack.setCurrentIndex(1)

    def _render(self, columns, rows):
        shown = rows[:config.MAX_TABLE_ROWS]
        self.report_model.set_headers([c.upper() for c in columns])
        self.report_model.set_rows(shown)
        header = self.table.horizontalHeader()
        for col in range(len(columns)):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            self.table.setColumnWidth(col, 145)
        if columns:
            header.setSectionResizeMode(len(columns) - 1, QHeaderView.Stretch)
        self.result_stack.setCurrentIndex(0 if shown else 1)
        return len(shown), len(rows)

    def _export(self):
        if not self._columns or not self._rows:
            theme.show_info(self, "No data to export.")
            return
        report_type = self._current_type()
        prefix = report_type.lower().replace(" ", "_").replace("-", "_")
        filename = f"{prefix}_report_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.xlsx"
        cols, rows = list(self._columns), list(self._rows)

        def on_ok(path):
            theme.show_success(
                self, f"Report exported successfully.\nFile saved at:\n{path}"
            )

        def on_err(msg):
            theme.show_error(self, msg)

        def on_cancel():
            theme.show_info(self, "Export cancelled.", "Cancelled")

        run_progress_worker(
            self.main_window or self,
            "Exporting Report",
            excel_service.export_rows,
            on_ok,
            on_err,
            cols,
            rows,
            filename,
            sheet_title=report_type[:31],
            report_title=f"{report_type} Report",
            total_hint=len(rows),
            on_cancelled=on_cancel,
        )
