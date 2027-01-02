"""Return Book page: unified pending returns table, empty state, and return form."""

import logging

from PySide6.QtCore import QDate, QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app import config, utils
from services import ServiceError, issue_service
from ui import theme
from ui.table_helpers import (
    ActionButtonsDelegate,
    BadgeDelegate,
    CleanRowDelegate,
    DictTableModel,
    StockCodeDelegate,
)

logger = logging.getLogger(__name__)


class ReturnBookPage(QWidget):
    """Pending returns table + selected issue detail + return confirmation card."""

    COLUMNS = [
        "ISSUE ID", "STUDENT ID", "STUDENT NAME", "BOOK TITLE",
        "ISSUE DATE", "DUE DATE", "OVERDUE", "STATUS", "ACTION",
    ]

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.selected_issue = None
        self._last_date = QDate.currentDate()
        self._rows = []
        self._all_rows = []
        self._overdue_only = False
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        # Header row
        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Return Book")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Search pending returns and record returned books.")
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        self.summary_pill = theme.make_pill(
            "All clear", bg="#DCFCE7", fg="#15803D", icon_name="check_circle",
        )
        header_row.addWidget(self.summary_pill, alignment=Qt.AlignVCenter)
        layout.addLayout(header_row)

        # Unified card containing toolbar + table / empty state + footer
        card = QFrame()
        card.setObjectName("card")
        card_v = QVBoxLayout(card)
        card_v.setContentsMargins(0, 0, 0, 0)
        card_v.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(16, 14, 16, 14)
        t_row.setSpacing(10)

        self.search_input = theme.make_search_input(
            "Search by Student ID, Student Name, or Book Title..."
        )
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(80)
        self._search_timer.timeout.connect(self.refresh)
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        t_row.addWidget(self.search_input, 1)

        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        for idx, (label, is_overdue) in enumerate(
            [("All Pending", False), ("Overdue Only", True)]
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                """
                QPushButton {
                    background: #FFFFFF; color: #475569; border: 1px solid #D1D5DB;
                    border-radius: 7px; padding: 6px 12px; font-size: 12px; font-weight: 600;
                }
                QPushButton:hover { background: #F8FAFC; }
                QPushButton:checked {
                    background: #EFF6FF; color: #1D4ED8; border-color: #93C5FD;
                }
                """
            )
            btn.clicked.connect(lambda _=False, ov=is_overdue: self._set_overdue_filter(ov))
            self._filter_group.addButton(btn, idx)
            t_row.addWidget(btn)
        card_v.addWidget(toolbar)

        self.table_stack = QStackedWidget()
        self.model = DictTableModel(
            self.COLUMNS,
            row_fn=lambda rec: (
                f"#{rec.get('issue_id')}",
                rec.get("student_code") or "",
                rec.get("student_name") or "",
                rec.get("book_title") or "",
                utils.format_display_date(rec.get("issue_date")),
                utils.format_display_date(rec.get("due_date")),
                f"{rec.get('overdue_days', 0)}d" if rec.get("overdue_days", 0) else "—",
                "Overdue" if rec.get("overdue_days", 0) > 0 else "Issued",
                "",
            ),
            bg_fn=lambda rec, col: "#FEF2F2" if col < 7 and rec.get("overdue_days", 0) > 0 else None,
            fg_fn=lambda rec, col: (
                "#B91C1C" if col == 6 and rec.get("overdue_days", 0) > 0
                else ("#475569" if col in (0, 4, 5, 6) else None)
            ),
            align_fn=self._align_for_col,
            font_fn=lambda _r, col: self._semibold_font() if col in (2, 3) else None,
            parent=self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(50)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)

        self.table.setItemDelegate(CleanRowDelegate(self.table))
        self.table.setItemDelegateForColumn(1, StockCodeDelegate(self.table))
        self.badge_delegate = BadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(7, self.badge_delegate)
        self.actions_delegate = ActionButtonsDelegate(
            [("return", "Return", "primary_soft", 92, "return")],
            parent=self.table,
            height=30,
        )
        self.actions_delegate.clicked.connect(self._on_action)
        self.table.setItemDelegateForColumn(8, self.actions_delegate)

        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        for col, width in ((0, 82), (1, 118), (2, 165), (4, 108),
                           (5, 108), (6, 84), (7, 104), (8, 120)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)
        self.table.selectionModel().selectionChanged.connect(self._on_selected)

        self.table_stack.addWidget(self.table)
        self.table_stack.addWidget(
            theme.EmptyStateWidget(
                "check_circle",
                "All books returned",
                "No pending returns match your current filter.",
                icon_bg="#ECFDF5",
                icon_fg="#16A34A",
            )
        )
        card_v.addWidget(self.table_stack, 1)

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
        layout.addWidget(self._detail_panel())

    def _detail_panel(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("card")
        v = QVBoxLayout(frame)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(12)

        header = QLabel("Return Details")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        strip = QFrame()
        strip.setObjectName("returnDetailStrip")
        strip.setStyleSheet(
            "QFrame#returnDetailStrip { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 8px; }"
        )
        info_grid = QHBoxLayout(strip)
        info_grid.setContentsMargins(14, 10, 14, 10)
        info_grid.setSpacing(28)

        left = QVBoxLayout()
        left.setSpacing(2)
        self.detail_student = QLabel("Student: —")
        self.detail_student.setTextFormat(Qt.PlainText)
        self.detail_student.setObjectName("fieldLabel")
        self.detail_book = QLabel("Book: —")
        self.detail_book.setTextFormat(Qt.PlainText)
        self.detail_book.setStyleSheet("color: #475569; font-size: 12px;")
        left.addWidget(self.detail_student)
        left.addWidget(self.detail_book)
        info_grid.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(2)
        self.detail_issue_date = QLabel("Issue Date: —")
        self.detail_issue_date.setStyleSheet("color: #475569; font-size: 12px;")
        self.detail_due_date = QLabel("Due Date: —")
        self.detail_due_date.setStyleSheet("color: #475569; font-size: 12px;")
        right.addWidget(self.detail_issue_date)
        right.addWidget(self.detail_due_date)
        info_grid.addLayout(right)
        v.addWidget(strip)

        form_row = QHBoxLayout()
        form_row.setSpacing(14)

        date_box = QVBoxLayout()
        date_box.setSpacing(4)
        date_box.addWidget(self._field_label("Return Date *"))
        self.return_date = QDateEdit()
        self.return_date.setCalendarPopup(True)
        self.return_date.setDisplayFormat("yyyy-MM-dd")
        self.return_date.setDate(QDate.currentDate())
        self.return_date.setFixedWidth(155)
        date_box.addWidget(self.return_date)
        form_row.addLayout(date_box)

        remarks_box = QVBoxLayout()
        remarks_box.setSpacing(4)
        remarks_box.addWidget(self._field_label("Remarks (Optional)"))
        self.remarks_input = QLineEdit()
        self.remarks_input.setPlaceholderText("Add optional condition or return notes...")
        remarks_box.addWidget(self.remarks_input)
        form_row.addLayout(remarks_box, 1)

        btn_box = QVBoxLayout()
        btn_box.setSpacing(4)
        btn_box.addWidget(QLabel(""))
        self.return_button = theme.make_button(
            "Confirm Return", "primary", icon_name="check_circle"
        )
        self.return_button.setEnabled(False)
        self.return_button.setMinimumWidth(160)
        self.return_button.clicked.connect(self._return)
        btn_box.addWidget(self.return_button)
        form_row.addLayout(btn_box)

        v.addLayout(form_row)
        return frame

    @staticmethod
    def _align_for_col(_rec, col: int):
        if col in (6, 7, 8):
            return Qt.AlignCenter
        return Qt.AlignLeft | Qt.AlignVCenter

    @staticmethod
    def _semibold_font() -> QFont:
        f = QFont()
        f.setWeight(QFont.DemiBold)
        return f

    def _field_label(self, text) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    def _update_summary_pill(self, text: str, bg: str, fg: str, icon_name: str):
        from ui import icons
        self.summary_pill.text_label.setText(text)
        self.summary_pill.setStyleSheet(
            f"background: {bg}; border: none; border-radius: 14px;"
        )
        self.summary_pill.text_label.setStyleSheet(
            f"color: {fg}; font-size: 12px; font-weight: 600; background: transparent; border: none;"
        )
        if getattr(self.summary_pill, "icon_label", None) is not None:
            self.summary_pill.icon_label.setPixmap(icons.svg_pixmap(icon_name, fg, 14))

    def _set_overdue_filter(self, overdue_only: bool):
        self._overdue_only = overdue_only
        self._apply_rows()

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
        self._has_more = len(rows) > config.MAX_TABLE_ROWS
        self._all_rows = rows[:config.MAX_TABLE_ROWS]
        self._apply_rows()

    def _apply_rows(self):
        self.selected_issue = None
        self.return_button.setEnabled(False)
        self._clear_detail()

        overdue_count = sum(1 for r in self._all_rows if r.get("overdue_days", 0) > 0)
        if not self._all_rows:
            self._update_summary_pill("All clear", "#DCFCE7", "#15803D", "check_circle")
        else:
            pill_text = f"{len(self._all_rows)} pending"
            if overdue_count:
                pill_text += f" · {overdue_count} overdue"
                self._update_summary_pill(pill_text, "#FEE2E2", "#B91C1C", "alert_circle")
            else:
                self._update_summary_pill(pill_text, "#DBEAFE", "#1D4ED8", "clock")

        if self._overdue_only:
            self._rows = [r for r in self._all_rows if r.get("overdue_days", 0) > 0]
        else:
            self._rows = list(self._all_rows)

        self.model.set_rows(self._rows)
        self.table_stack.setCurrentIndex(0 if self._rows else 1)

        if not self._rows:
            self.status_label.setText(
                "No overdue books found." if self._overdue_only
                else "No pending returns. All issued books are returned."
            )
        elif getattr(self, "_has_more", False):
            self.status_label.setText(
                f"Showing first {len(self._rows)}+ pending return(s). Refine your search."
            )
        else:
            self.status_label.setText(f"{len(self._rows)} pending return(s).")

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
        overdue_text = (
            f"  ·  Overdue by {overdue} day{'s' if overdue != 1 else ''}" if overdue else ""
        )
        self.detail_student.setText(
            f"Student: {rec.get('student_name')} ({rec.get('student_code')})"
        )
        self.detail_book.setText(f"Book: {rec.get('book_title')}")
        self.detail_issue_date.setText(
            f"Issue Date: {utils.format_display_date(rec.get('issue_date'))}"
        )
        self.detail_due_date.setText(
            f"Due Date: {utils.format_display_date(rec.get('due_date'))}{overdue_text}"
        )
        self.detail_due_date.setStyleSheet(
            "color: #B91C1C; font-size: 12px; font-weight: 600;"
            if overdue else "color: #475569; font-size: 12px;"
        )

    def _clear_detail(self):
        self.detail_student.setText("Student: —")
        self.detail_book.setText("Book: —")
        self.detail_issue_date.setText("Issue Date: —")
        self.detail_due_date.setText("Due Date: —")
        self.detail_due_date.setStyleSheet("color: #475569; font-size: 12px;")

    def _return(self, target_issue=None):
        is_inline = target_issue is not None and target_issue is not self.selected_issue
        issue = target_issue if target_issue is not None else self.selected_issue
        if issue is None:
            return
        if is_inline:
            return_date = QDate.currentDate().toString("yyyy-MM-dd")
            remarks = None
        else:
            return_date = self.return_date.date().toString("yyyy-MM-dd")
            remarks = self.remarks_input.text().strip() or None
        try:
            issue_service.return_book(issue["issue_id"], return_date, remarks)
            theme.show_success(self, "Book returned successfully.")
            self.remarks_input.clear()
            today = QDate.currentDate()
            self._last_date = today
            self.return_date.setDate(today)
            self.table.clearSelection()
            self.main_window.refresh_all()
        except ServiceError as exc:
            theme.show_error(self, str(exc))
