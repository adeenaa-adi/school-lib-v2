"""Issue Book page: guided 1-2-3 picker flow with live confirmation strip."""

import logging

from PySide6.QtCore import QDate, QTimer, Qt
from PySide6.QtGui import QFont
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
from app.config import DEFAULT_SETTINGS
from services import ServiceError, book_service, issue_service, student_service
from ui import icons, theme
from ui.table_helpers import (
    AvailabilityPillDelegate,
    CleanRowDelegate,
    DictTableModel,
)

logger = logging.getLogger(__name__)


class IssueBookPage(QWidget):
    """Two-panel selector (student / book) plus issue details confirmation card."""

    STUDENT_COLUMNS = ["ID", "Name", "Class"]
    BOOK_COLUMNS = ["Title", "Author", "Avail."]

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.selected_student = None
        self.selected_book = None
        self._selected_pending = 0
        self._students = []
        self._books = []
        self.default_due_days = utils.get_int_setting(
            "default_due_days",
            int(DEFAULT_SETTINGS["default_due_days"]),
            1,
            365,
        )
        self._student_debounce = QTimer(self)
        self._student_debounce.setSingleShot(True)
        self._student_debounce.timeout.connect(self._reload_students)
        self._book_debounce = QTimer(self)
        self._book_debounce.setSingleShot(True)
        self._book_debounce.timeout.connect(self._reload_books)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        # Header row
        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Issue Book")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Select an active student and an available book to record a loan."
        )
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        self.loan_pill = theme.make_pill(
            f"Default loan period: {self.default_due_days} days",
            bg="#FFFFFF", fg="#475569", icon_name="clock", border="#E2E8F0",
        )
        header_row.addWidget(self.loan_pill)
        layout.addLayout(header_row)

        panels = QHBoxLayout()
        panels.setSpacing(16)
        panels.addWidget(self._student_panel(), 1)
        panels.addWidget(self._book_panel(), 1)
        layout.addLayout(panels, 1)

        layout.addWidget(self._details_panel())

    # -- Student panel -----------------------------------------------------
    def _student_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        v = QVBoxLayout(frame)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(theme.make_step_badge(1))
        header = QLabel("Select Student")
        header.setObjectName("sectionTitle")
        head.addWidget(header)
        head.addStretch()
        self.student_selected_pill = theme.make_pill(
            "Selected", bg="#DCFCE7", fg="#15803D", icon_name="check", icon_size=12,
        )
        self.student_selected_pill.setVisible(False)
        head.addWidget(self.student_selected_pill)
        v.addLayout(head)

        self.student_search = theme.make_search_input(
            "Search student ID, name, class..."
        )
        self.student_search.textChanged.connect(lambda: self._student_debounce.start(80))
        v.addWidget(self.student_search)

        table_wrap = QFrame()
        table_wrap.setObjectName("pickerTableWrap")
        table_wrap.setStyleSheet(
            "QFrame#pickerTableWrap { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 8px; }"
        )
        tw = QVBoxLayout(table_wrap)
        tw.setContentsMargins(1, 1, 1, 1)

        self.student_model = DictTableModel(
            self.STUDENT_COLUMNS,
            row_fn=lambda st: (
                st.get("student_code") or "",
                st.get("name") or "",
                self._format_class(st),
            ),
            fg_fn=lambda _st, col: "#475569" if col in (0, 2) else None,
            font_fn=lambda _st, col: self._semibold_font() if col == 1 else None,
            align_center=False,
            parent=self,
        )
        self.student_table = QTableView()
        self.student_table.setModel(self.student_model)
        self.student_table.setShowGrid(False)
        self.student_table.verticalHeader().setVisible(False)
        self.student_table.verticalHeader().setDefaultSectionSize(42)
        self.student_table.setEditTriggers(QTableView.NoEditTriggers)
        self.student_table.setSelectionBehavior(QTableView.SelectRows)
        self.student_table.setSelectionMode(QTableView.SingleSelection)
        self.student_table.setItemDelegate(
            CleanRowDelegate(self.student_table, show_left_accent=True)
        )
        sh = self.student_table.horizontalHeader()
        sh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        sh.setSectionResizeMode(0, QHeaderView.Fixed)
        sh.setSectionResizeMode(1, QHeaderView.Stretch)
        sh.setSectionResizeMode(2, QHeaderView.Fixed)
        self.student_table.setColumnWidth(0, 100)
        self.student_table.setColumnWidth(2, 86)
        self.student_table.selectionModel().selectionChanged.connect(
            self._on_student_selected
        )
        tw.addWidget(self.student_table)
        v.addWidget(table_wrap, 1)

        # Compatibility attributes (hidden; summary is shown in Step 3 strip).
        self.student_card = QWidget()
        self.student_card.setVisible(False)
        self.student_card_label = QLabel("No student selected.")
        return frame

    # -- Book panel --------------------------------------------------------
    def _book_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        v = QVBoxLayout(frame)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(theme.make_step_badge(2))
        header = QLabel("Select Available Book")
        header.setObjectName("sectionTitle")
        head.addWidget(header)
        head.addStretch()
        self.book_selected_pill = theme.make_pill(
            "Selected", bg="#DCFCE7", fg="#15803D", icon_name="check", icon_size=12,
        )
        self.book_selected_pill.setVisible(False)
        head.addWidget(self.book_selected_pill)
        v.addLayout(head)

        self.book_search = theme.make_search_input(
            "Search book title, author, category..."
        )
        self.book_search.textChanged.connect(lambda: self._book_debounce.start(80))
        v.addWidget(self.book_search)

        table_wrap = QFrame()
        table_wrap.setObjectName("pickerTableWrap")
        table_wrap.setStyleSheet(
            "QFrame#pickerTableWrap { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 8px; }"
        )
        tw = QVBoxLayout(table_wrap)
        tw.setContentsMargins(1, 1, 1, 1)

        self.book_model = DictTableModel(
            self.BOOK_COLUMNS,
            row_fn=lambda b: (
                b.get("title") or "",
                b.get("author") or "",
                str(b.get("available_quantity", 0)),
            ),
            fg_fn=lambda _b, col: "#475569" if col == 1 else None,
            font_fn=lambda _b, col: self._semibold_font() if col == 0 else None,
            align_fn=lambda _b, col: Qt.AlignCenter if col == 2 else (Qt.AlignLeft | Qt.AlignVCenter),
            parent=self,
        )
        self.book_table = QTableView()
        self.book_table.setModel(self.book_model)
        self.book_table.setShowGrid(False)
        self.book_table.verticalHeader().setVisible(False)
        self.book_table.verticalHeader().setDefaultSectionSize(42)
        self.book_table.setEditTriggers(QTableView.NoEditTriggers)
        self.book_table.setSelectionBehavior(QTableView.SelectRows)
        self.book_table.setSelectionMode(QTableView.SingleSelection)
        self.book_table.setItemDelegate(
            CleanRowDelegate(self.book_table, show_left_accent=True)
        )
        self.book_table.setItemDelegateForColumn(
            2, AvailabilityPillDelegate(self.book_table)
        )
        bh = self.book_table.horizontalHeader()
        bh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        bh.setSectionResizeMode(0, QHeaderView.Stretch)
        bh.setSectionResizeMode(1, QHeaderView.Fixed)
        bh.setSectionResizeMode(2, QHeaderView.Fixed)
        self.book_table.setColumnWidth(1, 165)
        self.book_table.setColumnWidth(2, 74)
        self.book_table.selectionModel().selectionChanged.connect(
            self._on_book_selected
        )
        tw.addWidget(self.book_table)
        v.addWidget(table_wrap, 1)

        # Compatibility attributes (hidden; summary is shown in Step 3 strip).
        self.book_card = QWidget()
        self.book_card.setVisible(False)
        self.book_card_label = QLabel("No book selected.")
        return frame

    # -- Details confirmation panel ----------------------------------------
    def _details_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        v = QVBoxLayout(frame)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(theme.make_step_badge(3))
        header = QLabel("Confirm Issue Details")
        header.setObjectName("sectionTitle")
        head.addWidget(header)
        head.addStretch()
        v.addLayout(head)

        # Live summary strip
        strip = QFrame()
        strip.setObjectName("issueSummaryStrip")
        strip.setStyleSheet(
            "QFrame#issueSummaryStrip { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px; }"
        )
        s_row = QHBoxLayout(strip)
        s_row.setContentsMargins(14, 9, 14, 9)
        s_row.setSpacing(10)

        self.summary_student_icon = QLabel()
        self.summary_student_icon.setPixmap(icons.svg_pixmap("user", "#64748B", 15))
        s_row.addWidget(self.summary_student_icon)

        self.summary_student_label = QLabel("Select a student above")
        self.summary_student_label.setStyleSheet("color: #64748B; font-size: 13px; font-weight: 500;")
        s_row.addWidget(self.summary_student_label)

        arrow = QLabel()
        arrow.setPixmap(icons.svg_pixmap("arrow_right", "#94A3B8", 15))
        s_row.addWidget(arrow)

        self.summary_book_icon = QLabel()
        self.summary_book_icon.setPixmap(icons.svg_pixmap("books", "#64748B", 15))
        s_row.addWidget(self.summary_book_icon)

        self.summary_book_label = QLabel("Select an available book above")
        self.summary_book_label.setStyleSheet("color: #64748B; font-size: 13px; font-weight: 500;")
        s_row.addWidget(self.summary_book_label)
        s_row.addStretch()
        v.addWidget(strip)

        # Input row + primary confirm CTA aligned cleanly
        row = QHBoxLayout()
        row.setSpacing(14)

        issue_box = QVBoxLayout()
        issue_box.setSpacing(4)
        issue_box.addWidget(self._field_label("Issue Date *"))
        self.issue_date = QDateEdit()
        self.issue_date.setCalendarPopup(True)
        self.issue_date.setDisplayFormat("yyyy-MM-dd")
        self.issue_date.setDate(QDate.currentDate())
        self.issue_date.setFixedWidth(155)
        issue_box.addWidget(self.issue_date)
        row.addLayout(issue_box)

        due_box = QVBoxLayout()
        due_box.setSpacing(4)
        due_box.addWidget(self._field_label("Due Date *"))
        self.due_date = QDateEdit()
        self.due_date.setCalendarPopup(True)
        self.due_date.setDisplayFormat("yyyy-MM-dd")
        self.due_date.setDate(QDate.currentDate().addDays(self.default_due_days))
        self.due_date.setFixedWidth(155)
        due_box.addWidget(self.due_date)
        row.addLayout(due_box)

        remarks_box = QVBoxLayout()
        remarks_box.setSpacing(4)
        remarks_box.addWidget(self._field_label("Remarks (Optional)"))
        self.remarks = QLineEdit()
        self.remarks.setPlaceholderText("Add optional loan notes...")
        remarks_box.addWidget(self.remarks)
        row.addLayout(remarks_box, 1)

        btn_box = QVBoxLayout()
        btn_box.setSpacing(4)
        btn_box.addWidget(QLabel(""))  # align with inputs
        self.issue_button = theme.make_button(
            "Confirm Issue Book", "primary", icon_name="check_circle"
        )
        self.issue_button.setEnabled(False)
        self.issue_button.setMinimumWidth(175)
        self.issue_button.clicked.connect(self._issue)
        btn_box.addWidget(self.issue_button)
        row.addLayout(btn_box)
        v.addLayout(row)

        self.warning_label = QLabel("")
        self.warning_label.setObjectName("hintLabel")
        self.warning_label.setVisible(False)
        v.addWidget(self.warning_label)

        return frame

    @staticmethod
    def _semibold_font() -> QFont:
        f = QFont()
        f.setWeight(QFont.DemiBold)
        return f

    @staticmethod
    def _format_class(st: dict) -> str:
        cls = (st.get("class_name") or "").strip()
        div = (st.get("division") or "").strip().upper()
        if cls and div:
            return f"{cls}-{div}"
        return cls or div or "-"

    def _field_label(self, text) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def set_default_due_days(self, days: int):
        self.default_due_days = int(days)
        self.due_date.setDate(QDate.currentDate().addDays(self.default_due_days))
        self.loan_pill.text_label.setText(
            f"Default loan period: {self.default_due_days} days"
        )

    # -- Data loading ------------------------------------------------------
    def refresh(self):
        self.selected_student = None
        self.selected_book = None
        self._selected_pending = 0
        self.student_selected_pill.setVisible(False)
        self.book_selected_pill.setVisible(False)
        self.student_card_label.setText("No student selected.")
        self.book_card_label.setText("No book selected.")
        today = QDate.currentDate()
        self.issue_date.setDate(today)
        self.due_date.setDate(today.addDays(self.default_due_days))
        self._reload_students()
        self._reload_books()
        self._update_issue_enabled()

    def _reload_students(self):
        try:
            students = student_service.get_active_students(
                self.student_search.text(), limit=config.MAX_TABLE_ROWS
            )
        except ServiceError:
            logger.exception("Failed to load students")
            return
        self._students = students[:config.MAX_TABLE_ROWS]
        self.student_model.set_rows(self._students)
        self.selected_student = None
        self._selected_pending = 0
        self.student_selected_pill.setVisible(False)
        self.student_card_label.setText("No student selected.")
        self._update_issue_enabled()

    def _reload_books(self):
        try:
            books = book_service.get_active_available_books(
                self.book_search.text(), limit=config.MAX_TABLE_ROWS
            )
        except ServiceError:
            logger.exception("Failed to load books")
            return
        self._books = books[:config.MAX_TABLE_ROWS]
        self.book_model.set_rows(self._books)
        self.selected_book = None
        self.book_selected_pill.setVisible(False)
        self.book_card_label.setText("No book selected.")
        self._update_issue_enabled()

    # -- Selection handlers ------------------------------------------------
    def _on_student_selected(self, *_args):
        sel = self.student_table.selectionModel().selectedRows()
        row = sel[0].row() if sel else -1
        if row < 0 or row >= len(self._students):
            self.selected_student = None
            self._selected_pending = 0
            self.student_selected_pill.setVisible(False)
            self._update_issue_enabled()
            return
        self.selected_student = self._students[row]
        st = self.selected_student
        try:
            pending = student_service.get_pending_count(st["id"])
        except ServiceError:
            logger.exception("Failed to load pending count")
            pending = 0
        self._selected_pending = pending
        self.student_card_label.setText(
            f"Name: {st.get('name')} ({st.get('student_code')}) · Pending: {pending}"
        )
        self.student_selected_pill.setVisible(True)
        self._update_issue_enabled()

    def _on_book_selected(self, *_args):
        sel = self.book_table.selectionModel().selectedRows()
        row = sel[0].row() if sel else -1
        if row < 0 or row >= len(self._books):
            self.selected_book = None
            self.book_selected_pill.setVisible(False)
            self._update_issue_enabled()
            return
        self.selected_book = self._books[row]
        b = self.selected_book
        self.book_card_label.setText(
            f"Title: {b.get('title')} · Available: {b.get('available_quantity', 0)}"
        )
        self.book_selected_pill.setVisible(True)
        self._update_issue_enabled()

    def _update_issue_enabled(self):
        if self.selected_student is not None:
            st = self.selected_student
            pending_note = f" · {self._selected_pending} active" if self._selected_pending else ""
            self.summary_student_label.setText(
                f"{st.get('name')}  ({st.get('student_code')} · Class {self._format_class(st)}{pending_note})"
            )
            self.summary_student_label.setStyleSheet(
                "color: #0F172A; font-size: 13px; font-weight: 600;"
            )
            self.summary_student_icon.setPixmap(icons.svg_pixmap("user", "#2563EB", 15))
        else:
            self.summary_student_label.setText("Select a student above")
            self.summary_student_label.setStyleSheet(
                "color: #64748B; font-size: 13px; font-weight: 500;"
            )
            self.summary_student_icon.setPixmap(icons.svg_pixmap("user", "#94A3B8", 15))

        if self.selected_book is not None:
            b = self.selected_book
            avail = int(b.get("available_quantity", 0))
            self.summary_book_label.setText(f"{b.get('title')}  ({avail} available)")
            self.summary_book_label.setStyleSheet(
                "color: #0F172A; font-size: 13px; font-weight: 600;"
            )
            self.summary_book_icon.setPixmap(icons.svg_pixmap("books", "#2563EB", 15))
        else:
            self.summary_book_label.setText("Select an available book above")
            self.summary_book_label.setStyleSheet(
                "color: #64748B; font-size: 13px; font-weight: 500;"
            )
            self.summary_book_icon.setPixmap(icons.svg_pixmap("books", "#94A3B8", 15))

        reasons = []
        if self.selected_student is None:
            reasons.append("select a student")
        if self.selected_book is None:
            reasons.append("select a book")
        elif self.selected_book.get("available_quantity", 0) <= 0:
            reasons.append("book is not available")
        can_issue = not reasons
        self.issue_button.setEnabled(can_issue)
        self.warning_label.setText(
            "" if can_issue else "Please " + " and ".join(reasons) + "."
        )

    # -- Issue action ------------------------------------------------------
    def _issue(self):
        if self.selected_student is None or self.selected_book is None:
            return
        issue_date = self.issue_date.date().toString("yyyy-MM-dd")
        due_date = self.due_date.date().toString("yyyy-MM-dd")
        try:
            issue_service.issue_book(
                self.selected_student["id"],
                self.selected_book["id"],
                issue_date,
                due_date,
                self.remarks.text(),
            )
            theme.show_success(self, "Book issued successfully.")
            self.remarks.clear()
            self.main_window.refresh_all()
        except ServiceError as exc:
            theme.show_error(self, str(exc))
