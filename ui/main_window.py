"""Main application window: grouped dark sidebar navigation and page stack."""

import logging

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import config, database, utils
from services import backup_service, excel_service
from ui import icons
from ui.assistant_drawer import AssistantDrawer
from ui.books_page import BooksPage
from ui.dashboard import DashboardPage
from ui.issue_book_page import IssueBookPage
from ui.reports_page import ReportsPage
from ui.return_book_page import ReturnBookPage
from ui.settings_page import SettingsPage
from ui.students_page import StudentsPage
from ui.workers import wait_for_workers

SIDEBAR_BG = config.COLORS["sidebar_bg"]

# Grouped navigation entries: (section_title, [(index, label, icon_name), ...])
NAV_GROUPS = [
    ("OVERVIEW", [(0, "Dashboard", "dashboard")]),
    ("CATALOG", [
        (1, "Books Management", "books"),
        (2, "Student Management", "students"),
    ]),
    ("CIRCULATION", [
        (3, "Issue Book", "issue"),
        (4, "Return Book", "return"),
    ]),
    ("SYSTEM", [
        (5, "Reports", "reports"),
        (6, "Settings", "settings"),
    ]),
]


class MainWindow(QMainWindow):
    """Top-level window hosting the sidebar and stacked pages."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME}  v{config.APP_VERSION}")
        self.resize(1340, 820)
        self.setMinimumSize(1120, 700)

        self._nav_icons: dict[int, str] = {}

        central = QWidget()
        self.setCentralWidget(central)
        body = QHBoxLayout(central)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_content(), 1)

        self.assistant_drawer = AssistantDrawer(self)
        self.assistant_drawer.setVisible(False)
        self.assistant_drawer.closed.connect(
            lambda: self.assistant_btn.setChecked(False)
        )
        body.addWidget(self.assistant_drawer)

        self.assistant_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self.assistant_shortcut.activated.connect(self.toggle_assistant)

        self._refresh_top_bar()
        self._select_page(0)

    # -- Sidebar ------------------------------------------------------------
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)
        sidebar.setStyleSheet(f"QFrame#sidebar {{ background: {SIDEBAR_BG}; border: none; }}")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Brand block
        brand_wrap = QWidget()
        brand_wrap.setStyleSheet("background: transparent;")
        brand_row = QHBoxLayout(brand_wrap)
        brand_row.setContentsMargins(18, 20, 16, 16)
        brand_row.setSpacing(12)

        emblem = icons.icon_badge(
            "brand_book", fg="#FFFFFF", bg="#2563EB",
            box_size=38, icon_size=20, radius=10,
        )
        brand_row.addWidget(emblem)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        library_name = self._safe_setting("library_name", "School Library")
        self.brand = QLabel(library_name or "School Library")
        self.brand.setTextFormat(Qt.PlainText)
        self.brand.setStyleSheet(
            "color: #FFFFFF; font-size: 15px; font-weight: 700; background: transparent;"
        )
        text_col.addWidget(self.brand)

        school_name = self._safe_setting("school_name", "ABC Public School")
        self.school_sub = QLabel(school_name or "ABC Public School")
        self.school_sub.setTextFormat(Qt.PlainText)
        self.school_sub.setWordWrap(False)
        self.school_sub.setStyleSheet(
            "color: #94A3B8; font-size: 11px; background: transparent;"
        )
        text_col.addWidget(self.school_sub)

        ay = utils.get_academic_year()
        self.ay_sub = QLabel(f"Academic Year {ay}")
        self.ay_sub.setStyleSheet(
            "color: #60A5FA; font-size: 11px; font-weight: 600; background: transparent;"
        )
        text_col.addWidget(self.ay_sub)
        brand_row.addLayout(text_col, 1)
        layout.addWidget(brand_wrap)

        divider_top = QFrame()
        divider_top.setFrameShape(QFrame.HLine)
        divider_top.setStyleSheet("background: #1E293B; max-height: 1px; margin: 0 16px 4px 16px; border: none;")
        layout.addWidget(divider_top)

        # Grouped nav buttons
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for section_title, items in NAV_GROUPS:
            sec_lbl = QLabel(section_title)
            sec_lbl.setObjectName("sidebarSectionLabel")
            sec_lbl.setStyleSheet(
                "color: #64748B; font-size: 10px; font-weight: 700; "
                "letter-spacing: 0.8px; padding: 14px 20px 5px 20px; background: transparent;"
            )
            layout.addWidget(sec_lbl)

            for index, label, icon_name in items:
                self._nav_icons[index] = icon_name
                btn = QPushButton(f"  {label}")
                btn.setObjectName("navButton")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setIcon(icons.svg_icon(icon_name, "#94A3B8", 17))
                btn.setIconSize(QSize(17, 17))
                btn.setStyleSheet(
                    """
                    QPushButton#navButton {
                        color: #CBD5E1;
                        background: transparent;
                        border: none;
                        border-left: 3px solid transparent;
                        text-align: left;
                        padding: 9px 14px 9px 12px;
                        font-size: 13px;
                        font-weight: 500;
                        margin: 1px 12px;
                        border-radius: 7px;
                    }
                    QPushButton#navButton:hover {
                        background: #1E293B;
                        color: #FFFFFF;
                    }
                    QPushButton#navButton:checked {
                        background: #1E3A5F;
                        border-left: 3px solid #3B82F6;
                        color: #FFFFFF;
                        font-weight: 600;
                    }
                    """
                )
                btn.clicked.connect(lambda _=False, i=index: self._select_page(i))
                self.nav_group.addButton(btn, index)
                layout.addWidget(btn)

        layout.addStretch()

        # Bottom Assistant shortcut button + status footer
        divider_bot = QFrame()
        divider_bot.setFrameShape(QFrame.HLine)
        divider_bot.setStyleSheet("background: #1E293B; max-height: 1px; margin: 8px 16px; border: none;")
        layout.addWidget(divider_bot)

        self.assistant_btn = QPushButton("  Assistant   Ctrl+K")
        self.assistant_btn.setCheckable(True)
        self.assistant_btn.setCursor(Qt.PointingHandCursor)
        self.assistant_btn.setIcon(icons.svg_icon("sparkles", "#93C5FD", 15))
        self.assistant_btn.setIconSize(QSize(15, 15))
        self.assistant_btn.setStyleSheet(
            """
            QPushButton {
                background: #1E293B;
                color: #BFDBFE;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 8px 12px;
                margin: 4px 12px 8px 12px;
                font-size: 12px;
                font-weight: 600;
                text-align: left;
            }
            QPushButton:hover {
                background: #273449;
                color: #FFFFFF;
                border-color: #475569;
            }
            QPushButton:checked {
                background: #2563EB;
                color: #FFFFFF;
                border-color: #3B82F6;
            }
            """
        )
        self.assistant_btn.clicked.connect(lambda checked: self.toggle_assistant(checked))
        layout.addWidget(self.assistant_btn)

        footer = QWidget()
        footer.setStyleSheet("background: transparent;")
        f_row = QHBoxLayout(footer)
        f_row.setContentsMargins(18, 4, 16, 16)
        f_row.setSpacing(7)

        dot = QLabel()
        dot.setFixedSize(7, 7)
        dot.setStyleSheet("background: #22C55E; border-radius: 3px;")
        f_row.addWidget(dot)

        version = QLabel(f"v{config.APP_VERSION} · Local DB Ready")
        version.setStyleSheet("color: #64748B; font-size: 11px; background: transparent;")
        f_row.addWidget(version)
        f_row.addStretch()
        layout.addWidget(footer)

        return sidebar

    # -- Content stack ------------------------------------------------------
    def _build_content(self) -> QWidget:
        wrapper = QWidget()
        wrapper.setObjectName("contentArea")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        self._page_specs = [
            ("dashboard", DashboardPage),
            ("books", BooksPage),
            ("students", StudentsPage),
            ("issue", IssueBookPage),
            ("return", ReturnBookPage),
            ("reports", ReportsPage),
            ("settings", SettingsPage),
        ]
        self._pages = [None] * len(self._page_specs)
        for _ in self._page_specs:
            self.stack.addWidget(QWidget())

        # Instantiate only Dashboard immediately; other pages load on first visit.
        self._ensure_page(0)
        layout.addWidget(self.stack)
        return wrapper

    def _ensure_page(self, index: int) -> QWidget:
        page = self._pages[index]
        if page is not None:
            return page
        attr, page_cls = self._page_specs[index]
        page = page_cls(self)
        if attr == "settings" and hasattr(page, "settings_updated"):
            page.settings_updated.connect(self.apply_updated_settings)
        old = self.stack.widget(index)
        self.stack.insertWidget(index, page)
        self.stack.removeWidget(old)
        old.deleteLater()
        self._pages[index] = page
        return page

    @property
    def books(self):
        return self._ensure_page(1)

    @property
    def students(self):
        return self._ensure_page(2)

    @property
    def reports(self):
        return self._ensure_page(5)

    def _update_nav_icons(self, active_index: int):
        for idx, icon_name in self._nav_icons.items():
            btn = self.nav_group.button(idx)
            if btn is not None:
                color = "#60A5FA" if idx == active_index else "#94A3B8"
                btn.setIcon(icons.svg_icon(icon_name, color, 17))

    def _select_page(self, index: int):
        page = self._ensure_page(index)
        self.stack.setCurrentIndex(index)
        button = self.nav_group.button(index)
        if button:
            button.setChecked(True)
        self._update_nav_icons(index)
        if hasattr(page, "refresh"):
            page.refresh()

    # -- Public refresh hooks -----------------------------------------------
    def navigate(self, index: int):
        self._select_page(index)

    def navigate_to_page(self, index: int, search_text: str = None):
        self._select_page(index)
        if search_text:
            page = self._ensure_page(index)
            search_input = getattr(page, "search_input", None)
            if search_input is not None:
                search_input.setText(search_text)

    def toggle_assistant(self, show: bool | None = None):
        target = (not self.assistant_drawer.isVisible()) if show is None else bool(show)
        self.assistant_drawer.setVisible(target)
        self.assistant_btn.setChecked(target)
        if target:
            self.assistant_drawer.focus_input()

    def refresh_all(self):
        current = self.stack.currentWidget()
        if current is not None and hasattr(current, "refresh"):
            current.refresh()
        self._refresh_top_bar()

    def reload_after_restore(self):
        backup_service.set_backup_folder(None)
        excel_service.set_export_folder(None)
        library_name = self._safe_setting("library_name", "School Library")
        self.brand.setText(library_name or "School Library")
        due_days = utils.get_int_setting("default_due_days", 7, 1, 365)
        issue_page = self._pages[3]
        if issue_page is not None and hasattr(issue_page, "set_default_due_days"):
            issue_page.set_default_due_days(due_days)
        self._refresh_top_bar()
        if hasattr(self, "assistant_drawer"):
            self.assistant_drawer.clear_chat()
            self.assistant_drawer.refresh_mode_badge()
        self._select_page(0)

    def _safe_setting(self, key: str, default: str) -> str:
        try:
            return (utils.get_setting(key, default) or "").strip() or default
        except database.DatabaseError:
            return default

    def _refresh_top_bar(self):
        """Sync school/library branding, academic year, and date chips across visible pages."""
        school = self._safe_setting("school_name", "ABC Public School")
        ay = utils.get_academic_year()
        self.school_sub.setText(school)
        self.ay_sub.setText(f"Academic Year {ay}")
        self.brand.setText(self._safe_setting("library_name", "School Library"))
        for page in self._pages:
            if page is not None and hasattr(page, "refresh_header_meta"):
                page.refresh_header_meta()

    def apply_updated_settings(self, settings: dict):
        library_name = (settings.get("library_name") or "").strip()
        school_name = (settings.get("school_name") or "").strip()
        try:
            due_days = max(1, min(365, int(str(settings.get("default_due_days", 7)).strip())))
        except (ValueError, TypeError):
            due_days = 7

        self.brand.setText(library_name or "School Library")
        if school_name:
            self.school_sub.setText(school_name)
        ay = (settings.get("academic_year") or utils.get_academic_year()).strip()
        self.ay_sub.setText(f"Academic Year {ay}")

        issue_page = self._pages[3]
        if issue_page is not None and hasattr(issue_page, "set_default_due_days"):
            issue_page.set_default_due_days(due_days)

        backup_service.set_backup_folder(settings.get("backup_path", ""))
        excel_service.set_export_folder(settings.get("export_path", ""))
        if hasattr(self, "assistant_drawer"):
            self.assistant_drawer.refresh_mode_badge()
        self.refresh_all()

    def closeEvent(self, event):
        wait_for_workers()
        try:
            backup_service.auto_backup_on_exit()
        except Exception:
            logging.getLogger(__name__).warning(
                "Auto-backup on exit failed", exc_info=True
            )
        database.close_connections()
        super().closeEvent(event)
