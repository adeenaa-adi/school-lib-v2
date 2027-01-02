"""Shared UI theme, reusable widgets, and helpers.

Centralizes the clean light desktop SaaS aesthetic: color palette, global Qt
stylesheet, status & category badges, upgraded KPI cards, toggle switch,
pills, empty state widget, and light-themed message box helpers.
"""

import os

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import COLORS, LOGO_PATH
from ui import icons

# ---------------------------------------------------------------------------
# Badge color mapping (background, text) per status label
# ---------------------------------------------------------------------------
_BADGE_STYLES = {
    "In Stock": ("#DCFCE7", "#15803D"),
    "Not Available": ("#FEE2E2", "#B91C1C"),
    "Inactive": ("#F1F5F9", "#475569"),
    "ACTIVE": ("#DCFCE7", "#15803D"),
    "INACTIVE": ("#F1F5F9", "#475569"),
    "ISSUED": ("#DBEAFE", "#1D4ED8"),
    "Issued": ("#DBEAFE", "#1D4ED8"),
    "RETURNED": ("#DCFCE7", "#15803D"),
    "Returned": ("#DCFCE7", "#15803D"),
    "OVERDUE": ("#FEE2E2", "#B91C1C"),
    "Overdue": ("#FEE2E2", "#B91C1C"),
    "LOST": ("#FEE2E2", "#B91C1C"),
    "DAMAGED": ("#FEF3C7", "#B45309"),
    "APPLIED": ("#DCFCE7", "#15803D"),
    "UNDONE": ("#F1F5F9", "#475569"),
    "Promoted": ("#DBEAFE", "#1D4ED8"),
    "Graduated": ("#F3E8FF", "#7E22CE"),
    "Ready": ("#DCFCE7", "#15803D"),
    "Blocked": ("#FEE2E2", "#B91C1C"),
    "Excluded": ("#FEF3C7", "#B45309"),
}

_CATEGORY_KNOWN = {
    "science": ("#DBEAFE", "#1D4ED8"),
    "physics": ("#DBEAFE", "#1D4ED8"),
    "chemistry": ("#DBEAFE", "#1D4ED8"),
    "biology": ("#DCFCE7", "#15803D"),
    "mathematics": ("#E0E7FF", "#3730A3"),
    "math": ("#E0E7FF", "#3730A3"),
    "maths": ("#E0E7FF", "#3730A3"),
    "computer science": ("#F3E8FF", "#7E22CE"),
    "computer": ("#F3E8FF", "#7E22CE"),
    "technology": ("#F3E8FF", "#7E22CE"),
    "history": ("#F1F5F9", "#475569"),
    "geography": ("#FEF3C7", "#92400E"),
    "literature": ("#FCE7F3", "#9D174D"),
    "english": ("#FCE7F3", "#9D174D"),
    "fiction": ("#EDE9FE", "#6D28D9"),
    "reference": ("#E0F2FE", "#0369A1"),
}

_CATEGORY_FALLBACK = [
    ("#DBEAFE", "#1D4ED8"),
    ("#E0E7FF", "#3730A3"),
    ("#F3E8FF", "#7E22CE"),
    ("#DCFCE7", "#15803D"),
    ("#FEF3C7", "#92400E"),
    ("#F1F5F9", "#475569"),
    ("#FCE7F3", "#9D174D"),
    ("#E0F2FE", "#0369A1"),
]


def category_badge_colors(category: str) -> tuple[str, str]:
    """Return a deterministic soft pastel (bg, fg) pair for a book category."""
    key = (category or "").strip().lower()
    if not key:
        return ("#F1F5F9", "#64748B")
    if key in _CATEGORY_KNOWN:
        return _CATEGORY_KNOWN[key]
    idx = sum(ord(ch) for ch in key) % len(_CATEGORY_FALLBACK)
    return _CATEGORY_FALLBACK[idx]


def global_stylesheet() -> str:
    """Return the application-wide Qt stylesheet."""
    c = COLORS
    return f"""
    QWidget {{
        font-family: 'Segoe UI Variable', 'Segoe UI', 'Inter', Arial, sans-serif;
        font-size: 13px;
        color: {c['text_primary']};
    }}
    QMainWindow, QDialog, #contentArea {{
        background: {c['background']};
    }}
    QLabel {{
        background: transparent;
    }}

    /* Sidebar */
    #sidebar {{
        background: {c['sidebar_bg']};
    }}
    #sidebarSectionLabel {{
        color: #64748B;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 0.8px;
        padding: 14px 20px 4px 20px;
    }}

    /* Page headings */
    #pageTitle {{
        font-size: 24px;
        font-weight: 700;
        color: {c['text_primary']};
    }}
    #pageSubtitle {{
        color: {c['text_secondary']};
        font-size: 13px;
    }}
    #sectionTitle {{
        font-size: 15px;
        font-weight: 700;
        color: {c['text_primary']};
    }}

    /* Cards */
    #card {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: 12px;
    }}
    #dangerCard {{
        background: #FEF2F2;
        border: 1px solid #FECACA;
        border-radius: 12px;
    }}
    #subCard {{
        background: #FFFFFF;
        border: 1px solid #E5E7EB;
        border-radius: 10px;
    }}
    #cardTitle {{
        color: {c['text_secondary']};
        font-size: 12px;
        font-weight: 500;
    }}
    #cardValue {{
        font-size: 28px;
        font-weight: 700;
        color: {c['text_primary']};
    }}
    #cardSublabel {{
        color: #94A3B8;
        font-size: 11px;
    }}

    /* Inputs */
    QLineEdit, QComboBox, QDateEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {{
        background: {c['surface']};
        color: {c['text_primary']};
        border: 1px solid #D1D5DB;
        border-radius: 8px;
        padding: 6px 10px;
        min-height: 22px;
    }}
    QLineEdit:hover, QComboBox:hover, QDateEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
        border-color: #94A3B8;
    }}
    QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTextEdit:focus,
    QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border: 1.5px solid {c['primary']};
    }}
    QLineEdit:read-only {{
        background: #F8FAFC;
        color: #475569;
    }}
    QLineEdit#searchInput {{
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 8px;
        padding: 6px 10px 6px 6px;
        min-height: 22px;
    }}
    QLineEdit#searchInput:focus {{
        background: #FFFFFF;
        border: 1.5px solid {c['primary']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 24px;
    }}
    QComboBox QAbstractItemView {{
        background: {c['surface']};
        color: {c['text_primary']};
        border: 1px solid {c['border']};
        border-radius: 8px;
        selection-background-color: #EFF6FF;
        selection-color: {c['text_primary']};
        outline: none;
        padding: 4px;
    }}
    QDateEdit::drop-down {{
        border: none;
        width: 24px;
    }}
    QCheckBox {{
        color: {c['text_primary']};
        background: transparent;
        spacing: 8px;
    }}
    QToolTip {{
        background: #0F172A;
        color: #FFFFFF;
        border: none;
        border-radius: 6px;
        padding: 5px 9px;
        font-size: 12px;
    }}
    QLabel#fieldLabel {{
        color: #334155;
        font-weight: 600;
        font-size: 12px;
    }}
    QLabel#errorLabel {{
        color: {c['danger']};
        font-size: 12px;
        font-weight: 500;
    }}
    QLabel#hintLabel {{
        color: {c['text_secondary']};
        font-size: 12px;
    }}

    /* Buttons */
    QPushButton {{
        border-radius: 8px;
        padding: 7px 14px;
        font-weight: 600;
        font-size: 13px;
        min-height: 22px;
    }}
    QPushButton#primaryButton {{
        background: {c['primary']};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#primaryButton:hover {{
        background: {c['primary_hover']};
    }}
    QPushButton#primaryButton:disabled {{
        background: #93C5FD;
        color: #EFF6FF;
    }}
    QPushButton#successButton {{
        background: {c['secondary']};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#successButton:hover {{
        background: {c['success_hover']};
    }}
    QPushButton#dangerButton {{
        background: {c['danger']};
        color: #FFFFFF;
        border: none;
    }}
    QPushButton#dangerButton:hover {{
        background: {c['danger_hover']};
    }}
    QPushButton#dangerOutlineButton {{
        background: #FFFFFF;
        color: {c['danger']};
        border: 1px solid #FCA5A5;
    }}
    QPushButton#dangerOutlineButton:hover {{
        background: #FEE2E2;
        border-color: #F87171;
    }}
    QPushButton#secondaryButton {{
        background: {c['surface']};
        color: #1E293B;
        border: 1px solid #D1D5DB;
    }}
    QPushButton#secondaryButton:hover {{
        background: #F8FAFC;
        border-color: #94A3B8;
    }}
    QPushButton#secondaryButton:disabled {{
        color: #94A3B8;
        background: #F8FAFC;
    }}
    QPushButton#ghostButton {{
        background: transparent;
        color: #475569;
        border: none;
    }}
    QPushButton#ghostButton:hover {{
        background: #F1F5F9;
        color: #0F172A;
    }}
    QPushButton#linkButton {{
        background: transparent;
        color: {c['primary']};
        border: none;
        padding: 2px 4px;
        min-height: 0px;
        font-size: 12px;
        font-weight: 600;
    }}
    QPushButton#linkButton:hover {{
        color: {c['primary_hover']};
        text-decoration: underline;
    }}

    /* Tables (NOTE: no QTableView::item rules so Fusion preserves BackgroundRole) */
    QTableWidget, QTableView {{
        background: {c['surface']};
        border: none;
        gridline-color: transparent;
        selection-background-color: #EFF6FF;
        selection-color: {c['text_primary']};
        alternate-background-color: #FFFFFF;
        outline: none;
    }}
    QHeaderView {{
        background: #F8FAFC;
        border: none;
    }}
    QHeaderView::section {{
        background: #F8FAFC;
        color: #64748B;
        padding: 10px 12px;
        border: none;
        border-bottom: 1px solid #E5E7EB;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.4px;
        min-height: 20px;
    }}
    QTableWidget::item {{
        padding: 8px 12px;
        border: none;
        border-bottom: 1px solid #F1F5F9;
    }}

    /* Slim Scrollbars */
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: #CBD5E1;
        border-radius: 4px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #94A3B8;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: #CBD5E1;
        border-radius: 4px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: #94A3B8;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}

    #statusBadge {{
        border-radius: 12px;
        padding: 4px 10px;
        font-weight: 700;
    }}

    /* Tabs */
    QTabBar::tab {{
        background: transparent;
        padding: 8px 16px;
        margin-right: 4px;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        color: {c['text_secondary']};
    }}
    QTabBar::tab:selected {{
        background: {c['surface']};
        color: {c['primary']};
        font-weight: 600;
    }}
    QTabWidget::pane {{
        border: 1px solid {c['border']};
        border-radius: 8px;
        top: -1px;
    }}

    QScrollArea {{
        border: none;
        background: transparent;
    }}
    """


# ---------------------------------------------------------------------------
# Reusable widgets
# ---------------------------------------------------------------------------
class StatCard(QFrame):
    """Dashboard KPI card with optional top-right SVG icon badge and sublabel."""

    def __init__(
        self,
        title: str,
        value: str = "0",
        accent: str = None,
        icon_name: str = None,
        icon_bg: str = "#EFF6FF",
        icon_fg: str = "#2563EB",
        sublabel: str = "",
    ):
        super().__init__()
        self.setObjectName("card")
        self.setMinimumWidth(160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 15, 18, 15)
        outer.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)

        left_col = QVBoxLayout()
        left_col.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")
        left_col.addWidget(self.title_label)
        top.addLayout(left_col, 1)

        if icon_name:
            self.icon_label = icons.icon_badge(
                icon_name, fg=icon_fg, bg=icon_bg, box_size=36, icon_size=18, radius=10
            )
            top.addWidget(self.icon_label, alignment=Qt.AlignTop | Qt.AlignRight)
        else:
            self.icon_label = None

        outer.addLayout(top)

        self.value_label = QLabel(str(value))
        self.value_label.setObjectName("cardValue")
        if accent:
            self.value_label.setStyleSheet(f"color: {accent}; font-size: 28px; font-weight: 700;")
        outer.addWidget(self.value_label)

        self.sublabel = QLabel(sublabel)
        self.sublabel.setObjectName("cardSublabel")
        self.sublabel.setVisible(bool(sublabel))
        outer.addWidget(self.sublabel)
        outer.addStretch(1)

    def set_value(self, value):
        self.value_label.setText(str(value))

    def set_sublabel(self, text: str):
        self.sublabel.setText(text)
        self.sublabel.setVisible(bool(text))


class ToggleSwitch(QCheckBox):
    """Modern pill toggle switch implementing the full QCheckBox API."""

    _TRACK_W = 40
    _TRACK_H = 22
    _SPACING = 10

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.text()) if self.text() else 0
        w = self._TRACK_W + (self._SPACING + text_w if text_w else 0) + 4
        h = max(self._TRACK_H, fm.height()) + 4
        return QSize(w, h)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        cy = self.height() / 2.0
        track_y = cy - self._TRACK_H / 2.0
        track_rect = QRectF(0, track_y, self._TRACK_W, self._TRACK_H)

        if not self.isEnabled():
            track_color = QColor("#E2E8F0")
        elif self.isChecked():
            track_color = QColor(COLORS["primary"])
        else:
            track_color = QColor("#CBD5E1")

        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track_rect, self._TRACK_H / 2.0, self._TRACK_H / 2.0)

        knob_d = self._TRACK_H - 6
        knob_x = (self._TRACK_W - knob_d - 3) if self.isChecked() else 3
        knob_y = track_y + 3
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(knob_x, knob_y, knob_d, knob_d))

        if self.text():
            text_rect = QRectF(
                self._TRACK_W + self._SPACING,
                0,
                self.width() - self._TRACK_W - self._SPACING,
                self.height(),
            )
            painter.setPen(QColor(COLORS["text_primary"] if self.isEnabled() else "#94A3B8"))
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, self.text())

        painter.end()


def make_button(
    text: str,
    kind: str = "primary",
    icon_name: str = None,
    icon_color: str = None,
    icon_size: int = 16,
) -> QPushButton:
    """Create a styled button with optional leading SVG icon."""
    button = QPushButton(text)
    button.setObjectName(f"{kind}Button")
    button.setCursor(Qt.PointingHandCursor)
    if icon_name:
        if icon_color is None:
            default_colors = {
                "primary": "#FFFFFF",
                "success": "#FFFFFF",
                "danger": "#FFFFFF",
                "dangerOutline": COLORS["danger"],
                "secondary": "#475569",
                "ghost": "#475569",
                "link": COLORS["primary"],
            }
            icon_color = default_colors.get(kind, "#475569")
        button.setIcon(icons.svg_icon(icon_name, icon_color, icon_size))
        button.setIconSize(QSize(icon_size, icon_size))
    return button


def make_search_input(placeholder: str = "Search...") -> QLineEdit:
    """Create a clean search input with leading magnifying-glass icon."""
    edit = QLineEdit()
    edit.setObjectName("searchInput")
    edit.setPlaceholderText(placeholder)
    edit.setClearButtonEnabled(True)
    edit.addAction(
        icons.svg_icon("search", "#94A3B8", 16),
        QLineEdit.LeadingPosition,
    )
    return edit


def make_step_badge(number: int) -> QLabel:
    """Create a 24x24 circular cobalt step badge."""
    lbl = QLabel(str(number))
    lbl.setFixedSize(24, 24)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setStyleSheet(
        f"background: {COLORS['primary']}; color: #FFFFFF; "
        "border-radius: 12px; font-size: 12px; font-weight: 700;"
    )
    return lbl


def make_pill(
    text: str,
    bg: str = "#F1F5F9",
    fg: str = "#475569",
    icon_name: str = None,
    border: str = None,
    icon_size: int = 14,
) -> QFrame:
    """Create a compact rounded pill chip with optional leading icon."""
    frame = QFrame()
    border_css = f"border: 1px solid {border};" if border else "border: none;"
    frame.setStyleSheet(
        f"background: {bg}; {border_css} border-radius: 14px;"
    )
    row = QHBoxLayout(frame)
    row.setContentsMargins(10, 4, 12, 4)
    row.setSpacing(6)
    if icon_name:
        ic = QLabel()
        ic.setPixmap(icons.svg_pixmap(icon_name, fg, icon_size))
        ic.setStyleSheet("background: transparent; border: none;")
        row.addWidget(ic)
        frame.icon_label = ic
    else:
        frame.icon_label = None
    lbl = QLabel(text)
    lbl.setObjectName("pillText")
    lbl.setStyleSheet(
        f"color: {fg}; font-size: 12px; font-weight: 600; background: transparent; border: none;"
    )
    row.addWidget(lbl)
    frame.text_label = lbl
    return frame


class EmptyStateWidget(QWidget):
    """Centered calm empty state displayed inside empty tables/cards."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        subtitle: str = "",
        icon_bg: str = "#ECFDF5",
        icon_fg: str = "#16A34A",
        parent=None,
    ):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(8)
        layout.setContentsMargins(24, 32, 24, 32)

        badge = icons.icon_badge(
            icon_name, fg=icon_fg, bg=icon_bg, box_size=48, icon_size=24, radius=24
        )
        layout.addWidget(badge, alignment=Qt.AlignCenter)

        title_lbl = QLabel(title)
        title_lbl.setAlignment(Qt.AlignCenter)
        title_lbl.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: 14px; font-weight: 600;"
        )
        layout.addWidget(title_lbl)

        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setAlignment(Qt.AlignCenter)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; font-size: 12px;"
        )
        self.subtitle_label.setVisible(bool(subtitle))
        layout.addWidget(self.subtitle_label)


# ---------------------------------------------------------------------------
# Reusable logo widget
# ---------------------------------------------------------------------------
class LogoLabel(QLabel):
    """A fixed-size logo that preserves aspect ratio."""

    def __init__(self, size: int = 64, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        self._load(size)

    def _load(self, size: int):
        if os.path.exists(LOGO_PATH):
            pixmap = QPixmap(LOGO_PATH)
            if not pixmap.isNull():
                self.setPixmap(
                    pixmap.scaled(
                        size, size,
                        Qt.KeepAspectRatio,
                        Qt.SmoothTransformation,
                    )
                )
                return
        self.hide()


# ---------------------------------------------------------------------------
# Styled message boxes (light theme matching the rest of the application)
# ---------------------------------------------------------------------------
def _style_message_box(box: QMessageBox) -> None:
    """Apply light-theme styling so all text is clearly readable."""
    box.setStyleSheet("""
        QMessageBox {
            background-color: #FFFFFF;
        }
        QMessageBox QLabel {
            color: #0F172A;
            background-color: transparent;
            font-size: 13px;
        }
        QMessageBox QPushButton {
            min-width: 80px;
            min-height: 32px;
            padding: 6px 14px;
            border-radius: 8px;
            border: 1px solid #D1D5DB;
            background-color: #FFFFFF;
            color: #0F172A;
            font-weight: 600;
        }
        QMessageBox QPushButton:hover {
            background-color: #F8FAFC;
        }
        QMessageBox QPushButton:pressed {
            background-color: #E2E8F0;
        }
        QMessageBox QCheckBox {
            color: #0F172A;
        }
        QMessageBox QTextEdit {
            background-color: #F8FAFC;
            color: #0F172A;
            border: 1px solid #E5E7EB;
        }
    """)


def show_error(parent, message: str, title: str = "Error"):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.Ok)
    _style_message_box(box)
    return box.exec()


def show_success(parent, message: str, title: str = "Success"):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Information)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.Ok)
    _style_message_box(box)
    return box.exec()


def show_info(parent, message: str, title: str = "Information"):
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Information)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.Ok)
    _style_message_box(box)
    return box.exec()


def confirm(parent, message: str, title: str = "Please Confirm",
            ok_text: str = "Confirm") -> bool:
    """Show a Yes/No confirmation. Returns True if the user confirms."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle(title)
    box.setText(message)
    yes = box.addButton(ok_text, QMessageBox.AcceptRole)
    cancel = box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    _style_message_box(box)
    box.exec()
    return box.clickedButton() is yes
