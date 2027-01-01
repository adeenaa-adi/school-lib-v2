"""Main application window: sidebar navigation, page stack, and top bar."""

import logging

from PySide6.QtCore import Qt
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
from ui.assistant_drawer import AssistantDrawer
from ui.books_page import BooksPage
from ui.dashboard import DashboardPage
from ui.issue_book_page import IssueBookPage
from ui.reports_page import ReportsPage
from ui.return_book_page import ReturnBookPage
from ui.settings_page import SettingsPage
from ui.students_page import StudentsPage
from ui.theme import LogoLabel
from ui.workers import wait_for_workers

SIDEBAR_BG = "#071C43"
NAV_ACTIVE_BG = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #246BFD, stop:1 #1556D8)"

# ---------------------------------------------------------------------------
# Sidebar entries
# ---------------------------------------------------------------------------
NAV_ITEMS = [
    ("Dashboard", "dashboard"),
    ("Books Management", "books"),
    ("Student Management", "students"),
    ("Issue Book", "issue"),
    ("Return Book", "return"),
    ("Reports", "reports"),
    ("Settings", "settings"),
]


class MainWindow(QMainWindow):
    """Top-level window hosting the sidebar and stacked pages."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{config.APP_NAME}  v{config.APP_VERSION}")
        self.resize(1200, 760)
        self.setMinimumSize(1100, 700)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_top_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_content(), 1)
        self.assistant_drawer = AssistantDrawer(self)
        self.assistant_drawer.setVisible(False)
        self.assistant_drawer.closed.connect(lambda: self.assistant_btn.setChecked(False))
        body.addWidget(self.assistant_drawer)
        body_widget = QWidget()
        body_widget.setLayout(body)
        root.addWidget(body_widget, 1)

        self.assistant_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self.assistant_shortcut.activated.connect(self.toggle_assistant)

        self._select_page(0)

    # -- Top bar ------------------------------------------------------------
    def _build_top_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topBar")
        bar.setFixedHeight(56)
        bar.setStyleSheet("background: #FFFFFF; border-bottom: 1px solid #E3EAF5;")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(24, 0, 24, 0)

        title = QLabel(config.APP_NAME)
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #111827; background: transparent;")
        layout.addWidget(title)

        layout.addStretch()

        self.assistant_btn = QPushButton("Assistant  Ctrl+K")
        self.assistant_btn.setCheckable(True)
        self.assistant_btn.setCursor(Qt.PointingHandCursor)
        self.assistant_btn.setStyleSheet(
            """
            QPushButton {
                background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;
                border-radius: 14px; padding: 5px 12px; font-size: 12px; font-weight: 600;
            }
            QPushButton:hover {
                background: #DBEAFE;
            }
            QPushButton:checked {
                background: #2563EB; color: #FFFFFF; border-color: #2563EB;
            }
            """
        )
        self.assistant_btn.clicked.connect(lambda checked: self.toggle_assistant(checked))
        layout.addWidget(self.assistant_btn)
        layout.addSpacing(10)

        logo_small = LogoLabel(32)
        layout.addWidget(logo_small)

        self.top_right = QLabel()
        self.top_right.setObjectName("topBarRight")
        layout.addWidget(self.top_right)
        self._refresh_top_bar()

        return bar

    # -- Sidebar ------------------------------------------------------------
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(240)
        sidebar.setStyleSheet(f"background: {SIDEBAR_BG};")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        logo = LogoLabel(56)
        layout.addWidget(logo, alignment=Qt.AlignCenter)

        library_name = utils.get_setting("library_name", "School Library").strip()
        self.brand = QLabel(library_name or "School Library")
        self.brand.setStyleSheet("color: #FFFFFF; font-size: 18px; font-weight: 700; padding: 8px 18px 0;")
        self.brand.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.brand)

        sub = QLabel("Management System")
        sub.setStyleSheet("color: #9CA3AF; font-size: 12px; padding: 2px 18px 12px;")
        sub.setAlignment(Qt.AlignCenter)
        layout.addWidget(sub)

        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setStyleSheet("background: #1E3A6F; max-height: 1px; margin: 4px 18px;")
        layout.addWidget(divider)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for index, (label, _) in enumerate(NAV_ITEMS):
            button = QPushButton(f"  {label}")
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                f"""
                QPushButton#navButton {{
                    color: #B0BEC5; background: transparent; border: none;
                    text-align: left; padding: 11px 18px; font-size: 13px;
                    margin: 2px 10px; border-radius: 8px;
                }}
                QPushButton#navButton:hover {{
                    background: #0F2D5E; color: #FFFFFF;
                }}
                QPushButton#navButton:checked {{
                    background: {NAV_ACTIVE_BG}; color: #FFFFFF; font-weight: 600;
                }}
                """
            )
            button.clicked.connect(lambda _=False, i=index: self._select_page(i))
            self.nav_group.addButton(button, index)
            layout.addWidget(button)

        layout.addStretch()

        version = QLabel(f"Version {config.APP_VERSION}")
        version.setStyleSheet("color: #6B7280; font-size: 11px; padding: 12px 18px;")
        layout.addWidget(version)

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

    @property
    def pages(self):
        return [self._ensure_page(i) for i in range(len(self._page_specs))]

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
    def dashboard(self):
        return self._ensure_page(0)

    @property
    def books(self):
        return self._ensure_page(1)

    @property
    def students(self):
        return self._ensure_page(2)

    @property
    def issue(self):
        return self._ensure_page(3)

    @property
    def reports(self):
        return self._ensure_page(5)

    @property
    def settings(self):
        return self._ensure_page(6)

    def _select_page(self, index: int):
        page = self._ensure_page(index)
        self.stack.setCurrentIndex(index)
        button = self.nav_group.button(index)
        if button:
            button.setChecked(True)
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
        try:
            library_name = utils.get_setting("library_name", "School Library").strip()
        except database.DatabaseError:
            library_name = ""
        self.brand.setText(library_name or "School Library")
        due_days = utils.get_int_setting("default_due_days", 7, 1, 365)
        issue_page = self._pages[3]
        if issue_page is not None and hasattr(issue_page, "set_default_due_days"):
            issue_page.set_default_due_days(due_days)
        self._refresh_top_bar()
        if hasattr(self, "assistant_drawer"):
            self.assistant_drawer.clear_chat()
        self._select_page(0)

    def _refresh_top_bar(self):
        try:
            school = (utils.get_setting("school_name", "DVNS") or "").strip() or "DVNS"
            library = (utils.get_setting("library_name", "School Library") or "").strip() or "School Library"
        except database.DatabaseError:
            school, library = "DVNS", "School Library"
        today = utils.format_display_date(utils.today_str())
        self.top_right.setText(
            f'{school} · {library}    {today}'
        )

    def apply_updated_settings(self, settings: dict):
        library_name = (settings.get("library_name") or "").strip()
        try:
            due_days = max(1, min(365, int(str(settings.get("default_due_days", 7)).strip())))
        except (ValueError, TypeError):
            due_days = 7

        self.brand.setText(library_name or "School Library")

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
