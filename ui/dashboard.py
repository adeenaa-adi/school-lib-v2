"""Dashboard page: KPI bento grid, quick actions, and recent activity tables."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app import utils
from app.config import COLORS
from services import ServiceError, report_service
from ui import icons, theme
from ui.table_helpers import BadgeDelegate, CleanRowDelegate, DictTableModel


class _QuickActionRow(QFrame):
    """Clickable row inside the Dashboard Quick Actions card."""

    def __init__(self, icon_name: str, icon_bg: str, icon_fg: str,
                 title: str, subtitle: str, callback):
        super().__init__()
        self._callback = callback
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("quickActionRow")
        self.setStyleSheet(
            """
            QFrame#quickActionRow {
                background: #FFFFFF;
                border: 1px solid transparent;
                border-radius: 9px;
            }
            QFrame#quickActionRow:hover {
                background: #F8FAFC;
                border-color: #E2E8F0;
            }
            """
        )

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 10, 8)
        row.setSpacing(12)

        row.addWidget(icons.icon_badge(icon_name, fg=icon_fg, bg=icon_bg,
                                       box_size=36, icon_size=18, radius=9))

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: 13px; font-weight: 600;"
        )
        s_lbl = QLabel(subtitle)
        s_lbl.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 11px;"
        )
        text_col.addWidget(t_lbl)
        text_col.addWidget(s_lbl)
        row.addLayout(text_col, 1)

        chev = QLabel()
        chev.setPixmap(icons.svg_pixmap("chevron_right", "#94A3B8", 16))
        row.addWidget(chev)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._callback()
        super().mouseReleaseEvent(event)


class DashboardPage(QWidget):
    """First screen after startup. Reloads its data via ``refresh()``."""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._build_ui()

    # -- UI construction ---------------------------------------------------
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.setObjectName("dashboardPage")
        self.setStyleSheet(f"#dashboardPage {{ background: {COLORS['background']}; }}")

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(
            f"QScrollArea {{ background: {COLORS['background']}; border: none; }}"
            f"QScrollArea > QWidget > QWidget {{ background: {COLORS['background']}; }}"
        )
        outer.addWidget(scroll)

        container = QWidget()
        container.setObjectName("dashboardContainer")
        container.setStyleSheet(
            f"#dashboardContainer {{ background: {COLORS['background']}; }}"
        )
        scroll.setWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)

        # Header row
        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Dashboard")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Overview of library inventory and daily circulation.")
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        self.ay_pill = theme.make_pill(
            f"AY {utils.get_academic_year()}",
            bg="#EFF6FF", fg="#1D4ED8", border="#BFDBFE",
        )
        header_row.addWidget(self.ay_pill)

        self.date_pill = theme.make_pill(
            utils.format_display_date(utils.today_str()),
            bg="#FFFFFF", fg="#334155", icon_name="calendar", border="#E2E8F0",
        )
        header_row.addWidget(self.date_pill)

        issue_cta = theme.make_button("Issue Book", "primary", icon_name="plus")
        issue_cta.clicked.connect(lambda: self.main_window.navigate(3))
        header_row.addWidget(issue_cta)
        layout.addLayout(header_row)

        # Top Bento row: 3x2 KPI cards (left 72%) + Quick Actions card (right 28%)
        bento = QHBoxLayout()
        bento.setSpacing(16)

        self.cards = {}
        card_defs = [
            ("total_books", "Total Books", None, "books", "#EFF6FF", "#2563EB", "0 unique titles"),
            ("available_books", "Available Copies", None, "check_circle", "#ECFDF5", "#16A34A", "0% on shelf"),
            ("issued_books", "Issued Books", None, "bookmark", "#EEF2FF", "#4F46E5", "Active loans"),
            ("total_students", "Total Students", None, "students", "#F1F5F9", "#475569", "Registered members"),
            ("pending_returns", "Pending Returns", None, "clock", "#FFFBEB", "#D97706", "Awaiting return"),
            ("overdue_books", "Overdue Books", COLORS["danger"], "alert_circle", "#FEF2F2", "#DC2626", "All on time"),
        ]
        grid = QGridLayout()
        grid.setSpacing(14)
        for index, (key, label, accent, ic, ic_bg, ic_fg, sub) in enumerate(card_defs):
            card = theme.StatCard(
                label, "0", accent=accent,
                icon_name=ic, icon_bg=ic_bg, icon_fg=ic_fg, sublabel=sub,
            )
            self.cards[key] = card
            grid.addWidget(card, index // 3, index % 3)

        bento.addLayout(grid, 72)
        bento.addWidget(self._quick_actions_card(), 28)
        layout.addLayout(bento)

        # Bottom row: Recent Issues & Recent Returns side by side
        tables_row = QHBoxLayout()
        tables_row.setSpacing(16)
        tables_row.addWidget(self._recent_issues_card(), 1)
        tables_row.addWidget(self._recent_returns_card(), 1)
        layout.addLayout(tables_row, 1)

    def _quick_actions_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumWidth(240)
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(6)

        header = QLabel("Quick Actions")
        header.setObjectName("sectionTitle")
        v.addWidget(header)
        v.addSpacing(4)

        actions = [
            ("issue", "#EFF6FF", "#2563EB", "Issue a Book",
             "Assign copy to student", lambda: self.main_window.navigate(3)),
            ("return", "#ECFDF5", "#16A34A", "Record Return",
             "Check in borrowed book", lambda: self.main_window.navigate(4)),
            ("books", "#EEF2FF", "#4F46E5", "Add New Book",
             "Register stock item", self._quick_add_book),
            ("students", "#F1F5F9", "#475569", "Add Student",
             "Enroll new member", self._quick_add_student),
        ]
        for ic, bg, fg, title, sub, cb in actions:
            v.addWidget(_QuickActionRow(ic, bg, fg, title, sub, cb))
        v.addStretch()
        return card

    def _quick_add_book(self):
        self.main_window.navigate(1)
        self.main_window.books._add_book()

    def _quick_add_student(self):
        self.main_window.navigate(2)
        self.main_window.students._add_student()

    def _recent_issues_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 14, 0, 8)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setContentsMargins(18, 0, 18, 0)
        lbl = QLabel("Recent Issues")
        lbl.setObjectName("sectionTitle")
        head.addWidget(lbl)
        head.addStretch()
        view_all = theme.make_button("View all →", "link")
        view_all.clicked.connect(lambda: self.main_window.navigate(4))
        head.addWidget(view_all)
        v.addLayout(head)

        self.issues_stack = QStackedWidget()
        self.issues_model = DictTableModel(
            ["Student", "Book", "Due Date", "Status"],
            row_fn=lambda r: (
                r.get("student_name") or "",
                r.get("book_title") or "",
                utils.format_display_date(r.get("due_date")),
                r.get("_display_status") or "",
            ),
            align_fn=lambda _r, col: Qt.AlignCenter if col == 3 else (Qt.AlignLeft | Qt.AlignVCenter),
            font_fn=self._medium_col_font,
            parent=self,
        )
        self.issues_table = self._make_view(self.issues_model)
        self.issues_table.setItemDelegate(CleanRowDelegate(self.issues_table))
        self.issues_table.setItemDelegateForColumn(3, BadgeDelegate(self.issues_table))
        header = self.issues_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.issues_table.setColumnWidth(0, 140)
        self.issues_table.setColumnWidth(2, 105)
        self.issues_table.setColumnWidth(3, 96)

        self.issues_stack.addWidget(self.issues_table)
        self.issues_stack.addWidget(
            theme.EmptyStateWidget(
                "bookmark", "No issues recorded yet",
                "Issued books will appear here as soon as loans are created.",
                icon_bg="#EFF6FF", icon_fg="#2563EB",
            )
        )
        v.addWidget(self.issues_stack, 1)
        return card

    def _recent_returns_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 14, 0, 8)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setContentsMargins(18, 0, 18, 0)
        lbl = QLabel("Recent Returns")
        lbl.setObjectName("sectionTitle")
        head.addWidget(lbl)
        head.addStretch()
        view_all = theme.make_button("View all →", "link")
        view_all.clicked.connect(lambda: self.main_window.navigate(5))
        head.addWidget(view_all)
        v.addLayout(head)

        self.returns_stack = QStackedWidget()
        self.returns_model = DictTableModel(
            ["Student", "Book", "Returned"],
            row_fn=lambda r: (
                r.get("student_name") or "",
                r.get("book_title") or "",
                utils.format_display_date(r.get("return_date")),
            ),
            align_center=False,
            font_fn=self._medium_col_font,
            parent=self,
        )
        self.returns_table = self._make_view(self.returns_model)
        self.returns_table.setItemDelegate(CleanRowDelegate(self.returns_table))
        header = self.returns_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        self.returns_table.setColumnWidth(0, 150)
        self.returns_table.setColumnWidth(2, 110)

        self.returns_stack.addWidget(self.returns_table)
        self.returns_stack.addWidget(
            theme.EmptyStateWidget(
                "check_circle", "No returns recorded yet",
                "Returned books will show up here for quick confirmation.",
                icon_bg="#ECFDF5", icon_fg="#16A34A",
            )
        )
        v.addWidget(self.returns_stack, 1)
        return card

    def _make_view(self, model: DictTableModel) -> QTableView:
        table = QTableView()
        table.setModel(model)
        table.setShowGrid(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(44)
        table.setEditTriggers(QTableView.NoEditTriggers)
        table.setSelectionMode(QTableView.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.setMinimumHeight(210)
        return table

    @staticmethod
    def _medium_col_font(_rec, col: int):
        if col == 1:
            f = QFont()
            f.setWeight(QFont.DemiBold)
            return f
        return None

    def refresh_header_meta(self):
        self.ay_pill.text_label.setText(f"AY {utils.get_academic_year()}")
        self.date_pill.text_label.setText(utils.format_display_date(utils.today_str()))

    # -- Data --------------------------------------------------------------
    def refresh(self):
        """Reload all dashboard data from the database."""
        self.refresh_header_meta()
        today = utils.today_str()
        try:
            summary = report_service.dashboard_summary()
            total_books = int(summary.get("total_books", 0))
            avail_books = int(summary.get("available_books", 0))
            unique_titles = int(summary.get("unique_titles", 0))
            overdue = int(summary.get("overdue_books", 0))
            pct = (avail_books / total_books * 100.0) if total_books > 0 else 0.0

            for key, card in self.cards.items():
                card.set_value(summary.get(key, 0))
            self.cards["total_books"].set_sublabel(f"{unique_titles} unique title{'s' if unique_titles != 1 else ''}")
            self.cards["available_books"].set_sublabel(f"{pct:.1f}% on shelf")
            self.cards["overdue_books"].set_sublabel("Needs follow-up" if overdue > 0 else "All on time")

            raw_issues = report_service.recent_issues(limit=6)
            issues = []
            for r in raw_issues:
                item = dict(r)
                st = (item.get("status") or "").upper()
                due = (item.get("due_date") or "").strip()
                if st == "ISSUED" and due and due < today:
                    item["_display_status"] = "Overdue"
                elif st == "ISSUED":
                    item["_display_status"] = "Issued"
                elif st == "RETURNED":
                    item["_display_status"] = "Returned"
                else:
                    item["_display_status"] = item.get("status") or ""
                issues.append(item)

            self.issues_model.set_rows(issues)
            self.issues_stack.setCurrentIndex(0 if issues else 1)

            returns = report_service.recent_returns(limit=6)
            self.returns_model.set_rows(returns)
            self.returns_stack.setCurrentIndex(0 if returns else 1)
        except ServiceError:
            pass  # keep previous values visible
