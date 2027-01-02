"""Year-end promotion dialogs: redesigned 3-step wizard, history/undo, and pending books."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (
    QApplication,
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
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import config, database, utils
from services import (
    ServiceError,
    backup_service,
    excel_service,
    issue_service,
    promotion_service,
    student_service,
)
from ui import icons, theme
from ui.table_helpers import BadgeDelegate, CleanRowDelegate, StockCodeDelegate
from ui.workers import run_worker


# ---------------------------------------------------------------------------
# Shared visual building blocks
# ---------------------------------------------------------------------------
def _wrap_cell(widget: QWidget, margins=(8, 6, 8, 6), align=None) -> QWidget:
    """Wrap a cell control inside a padded transparent container."""
    wrap = QWidget()
    wrap.setStyleSheet("background: transparent;")
    hl = QHBoxLayout(wrap)
    hl.setContentsMargins(*margins)
    hl.setSpacing(0)
    if align is not None:
        hl.setAlignment(align)
    hl.addWidget(widget)
    return wrap


def _bold_item(text: str, align=Qt.AlignLeft | Qt.AlignVCenter, color: str | None = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    f = QFont()
    f.setWeight(QFont.DemiBold)
    item.setFont(f)
    item.setTextAlignment(align)
    if color:
        item.setForeground(QColor(color))
    return item


class _DialogHeader(QFrame):
    """Modern white dialog header bar with icon badge, title, subtitle, and optional footer slot."""

    def __init__(
        self,
        icon_name: str,
        icon_fg: str,
        icon_bg: str,
        title: str,
        subtitle: str,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("dialogHeader")
        self.setStyleSheet(
            "QFrame#dialogHeader { background: #FFFFFF; border: none; "
            "border-bottom: 1px solid #E5E7EB; }"
        )
        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(26, 18, 26, 16)
        self.outer_layout.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(14)

        top.addWidget(
            icons.icon_badge(
                icon_name, fg=icon_fg, bg=icon_bg, box_size=40, icon_size=20, radius=10
            ),
            alignment=Qt.AlignVCenter,
        )

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(
            f"color: {config.COLORS['text_primary']}; font-size: 18px; "
            "font-weight: 700; background: transparent;"
        )
        s_lbl = QLabel(subtitle)
        s_lbl.setStyleSheet(
            f"color: {config.COLORS['text_secondary']}; font-size: 12px; background: transparent;"
        )
        text_col.addWidget(t_lbl)
        text_col.addWidget(s_lbl)
        top.addLayout(text_col, 1)

        self.right_layout = QHBoxLayout()
        self.right_layout.setSpacing(10)
        top.addLayout(self.right_layout)

        self.outer_layout.addLayout(top)


class _StepIndicator(QWidget):
    """Horizontal 3-step progress indicator for multi-step wizards."""

    def __init__(self, labels: list[str], parent=None):
        super().__init__(parent)
        self._labels = list(labels)
        self._current = 0
        self._circles: list[QLabel] = []
        self._texts: list[QLabel] = []
        self._lines: list[QFrame] = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(10)

        for idx, text in enumerate(self._labels):
            circle = QLabel(str(idx + 1))
            circle.setFixedSize(24, 24)
            circle.setAlignment(Qt.AlignCenter)
            lbl = QLabel(text)
            self._circles.append(circle)
            self._texts.append(lbl)
            layout.addWidget(circle)
            layout.addWidget(lbl)
            if idx < len(self._labels) - 1:
                line = QFrame()
                line.setFixedHeight(2)
                line.setMinimumWidth(36)
                self._lines.append(line)
                layout.addWidget(line, 1)
        layout.addStretch(0)
        self.set_step(0)

    def set_step(self, index: int):
        self._current = index
        for idx, (circle, lbl) in enumerate(zip(self._circles, self._texts)):
            if idx < index:
                circle.setText("")
                circle.setPixmap(icons.svg_pixmap("check", "#FFFFFF", 13))
                circle.setStyleSheet(
                    "background: #16A34A; color: #FFFFFF; border-radius: 12px; "
                    "font-size: 12px; font-weight: 700;"
                )
                lbl.setStyleSheet(
                    "color: #15803D; font-size: 12px; font-weight: 600; background: transparent;"
                )
            elif idx == index:
                circle.setPixmap(QPixmap())
                circle.setText(str(idx + 1))
                circle.setStyleSheet(
                    f"background: {config.COLORS['primary']}; color: #FFFFFF; "
                    "border-radius: 12px; font-size: 12px; font-weight: 700;"
                )
                lbl.setStyleSheet(
                    f"color: {config.COLORS['text_primary']}; font-size: 12px; "
                    "font-weight: 700; background: transparent;"
                )
            else:
                circle.setPixmap(QPixmap())
                circle.setText(str(idx + 1))
                circle.setStyleSheet(
                    "background: #E2E8F0; color: #64748B; border-radius: 12px; "
                    "font-size: 12px; font-weight: 700;"
                )
                lbl.setStyleSheet(
                    "color: #64748B; font-size: 12px; font-weight: 500; background: transparent;"
                )
        for idx, line in enumerate(self._lines):
            color = "#16A34A" if idx < index else "#E2E8F0"
            line.setStyleSheet(f"background: {color}; border: none; max-height: 2px;")


class _MiniKpiCard(QFrame):
    """Compact KPI tile used in wizard preview and completion summaries."""

    def __init__(
        self,
        title: str,
        value: int = 0,
        accent: str = "#0F172A",
        icon_name: str = "graduation",
        icon_bg: str = "#EFF6FF",
        icon_fg: str = "#2563EB",
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 11, 14, 11)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(6)
        t_lbl = QLabel(title.upper())
        t_lbl.setStyleSheet(
            "color: #64748B; font-size: 10px; font-weight: 700; "
            "letter-spacing: 0.5px; background: transparent;"
        )
        top.addWidget(t_lbl, 1)
        top.addWidget(
            icons.icon_badge(
                icon_name, fg=icon_fg, bg=icon_bg, box_size=28, icon_size=14, radius=8
            )
        )
        layout.addLayout(top)

        self.value_label = QLabel(str(value))
        self.value_label.setStyleSheet(
            f"color: {accent}; font-size: 22px; font-weight: 700; background: transparent;"
        )
        layout.addWidget(self.value_label)

    def set_value(self, value: int):
        self.value_label.setText(str(value))


# ---------------------------------------------------------------------------
# Year-End Promotion Wizard (3 Steps)
# ---------------------------------------------------------------------------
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
        self.resize(940, 680)
        self.setMinimumSize(860, 600)

        self._classes = student_service.get_class_summary()
        self._div_rows = promotion_service.get_class_division_summary()
        self._row_controls: list[tuple[dict, QComboBox, QLineEdit]] = []
        self._div_controls: list[tuple[dict, QLineEdit]] = []
        self._excluded_ids: set[int] = set()
        self._preview_meta: list[dict] = []
        self._current_mappings: list[dict] = []
        self._current_div_maps: list[dict] = []
        self._current_plan: dict | None = None
        self._last_result: dict | None = None
        self.applied = False

        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        ay_from = utils.get_academic_year()
        ay_to = utils.next_academic_year(ay_from)
        header = _DialogHeader(
            "graduation",
            "#2563EB",
            "#EFF6FF",
            "Year-End Class Promotion",
            "Roll over classes, remap divisions, exclude repeaters, and archive graduates.",
        )
        ay_pill = theme.make_pill(
            f"AY {ay_from} → {ay_to}",
            bg="#EFF6FF",
            fg="#1D4ED8",
            icon_name="calendar",
            border="#BFDBFE",
        )
        header.right_layout.addWidget(ay_pill)

        self.stepper = _StepIndicator(["Map Classes", "Preview & Repeaters", "Complete"])
        header.outer_layout.addWidget(self.stepper)
        root.addWidget(header)

        content = QWidget()
        c_layout = QVBoxLayout(content)
        c_layout.setContentsMargins(26, 20, 26, 20)
        c_layout.setSpacing(12)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_step1_mapping())
        self.stack.addWidget(self._build_step2_preview())
        self.stack.addWidget(self._build_step3_result())
        c_layout.addWidget(self.stack, 1)
        root.addWidget(content, 1)

    def _set_step(self, index: int):
        self.stack.setCurrentIndex(index)
        self.stepper.set_step(index)

    # -- Step 1: Class & division mapping ----------------------------------
    def _build_step1_mapping(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        # Segmented switcher between Class Mapping and Division Remap
        tab_bar = QHBoxLayout()
        tab_bar.setSpacing(8)
        self._tab_class_btn = QPushButton(f"Class Mapping ({len(self._classes)})")
        self._tab_class_btn.setCheckable(True)
        self._tab_class_btn.setChecked(True)
        self._tab_class_btn.setCursor(Qt.PointingHandCursor)

        self._tab_div_btn = QPushButton(f"Division Remap ({len(self._div_rows)})")
        self._tab_div_btn.setCheckable(True)
        self._tab_div_btn.setCursor(Qt.PointingHandCursor)

        tab_css = """
            QPushButton {
                background: #FFFFFF; color: #475569; border: 1px solid #E2E8F0;
                border-radius: 8px; padding: 7px 14px; font-size: 12px; font-weight: 600;
            }
            QPushButton:hover { background: #F8FAFC; color: #0F172A; }
            QPushButton:checked {
                background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;
            }
        """
        self._tab_class_btn.setStyleSheet(tab_css)
        self._tab_div_btn.setStyleSheet(tab_css)
        self._tab_class_btn.clicked.connect(lambda: self._switch_step1_tab(0))
        self._tab_div_btn.clicked.connect(lambda: self._switch_step1_tab(1))
        tab_bar.addWidget(self._tab_class_btn)
        tab_bar.addWidget(self._tab_div_btn)
        tab_bar.addStretch()
        v.addLayout(tab_bar)

        self._step1_tabs = QStackedWidget()
        self._step1_tabs.addWidget(self._build_class_mapping_card())
        self._step1_tabs.addWidget(self._build_division_remap_card())
        v.addWidget(self._step1_tabs, 1)

        # Options bar
        opt_card = QFrame()
        opt_card.setObjectName("subCard")
        opt_row = QHBoxLayout(opt_card)
        opt_row.setContentsMargins(16, 12, 16, 12)
        opt_row.setSpacing(12)
        self.allow_pending_cb = theme.ToggleSwitch(
            "Allow graduating students who still have unreturned books"
        )
        opt_row.addWidget(self.allow_pending_cb, 1)
        opt_row.addWidget(
            theme.make_pill(
                "Auto safety backup enabled",
                bg="#ECFDF5",
                fg="#15803D",
                icon_name="database",
            )
        )
        v.addWidget(opt_card)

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
        self.next_btn = theme.make_button("Next: Preview", "primary", icon_name="arrow_right")
        self.next_btn.setEnabled(bool(self._classes))
        self.next_btn.clicked.connect(self._go_to_preview)
        buttons.addWidget(cancel)
        buttons.addWidget(self.next_btn)
        v.addLayout(buttons)
        return page

    def _switch_step1_tab(self, idx: int):
        self._step1_tabs.setCurrentIndex(idx)
        self._tab_class_btn.setChecked(idx == 0)
        self._tab_div_btn.setChecked(idx == 1)

    def _build_class_mapping_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; "
            "border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(16, 11, 16, 11)
        t_row.setSpacing(8)
        t_lbl = QLabel("Class Rollover Rules")
        t_lbl.setObjectName("fieldLabel")
        t_row.addWidget(t_lbl)
        t_row.addStretch()
        reset_btn = theme.make_button("Reset to Suggested", "ghost")
        reset_btn.clicked.connect(self._reset_class_suggestions)
        skip_btn = theme.make_button("Skip All", "ghost")
        skip_btn.clicked.connect(self._skip_all_classes)
        t_row.addWidget(reset_btn)
        t_row.addWidget(skip_btn)
        cv.addWidget(toolbar)

        self.mapping_table = QTableWidget(0, 5)
        self.mapping_table.setHorizontalHeaderLabels([
            "CURRENT CLASS", "ACTIVE", "PENDING BOOKS", "ACTION", "TARGET CLASS"
        ])
        self.mapping_table.setShowGrid(False)
        self.mapping_table.verticalHeader().setVisible(False)
        self.mapping_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.mapping_table.setSelectionMode(QTableWidget.NoSelection)
        self.mapping_table.setItemDelegateForColumn(0, CleanRowDelegate(self.mapping_table))
        self.mapping_table.setItemDelegateForColumn(1, CleanRowDelegate(self.mapping_table))
        self.mapping_table.setItemDelegateForColumn(2, CleanRowDelegate(self.mapping_table))
        header = self.mapping_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.mapping_table.setColumnWidth(1, 90)
        self.mapping_table.setColumnWidth(2, 130)
        self.mapping_table.setColumnWidth(3, 215)

        action_to_idx = {key: idx for idx, (key, _) in enumerate(self._ACTIONS)}
        for info in self._classes:
            r = self.mapping_table.rowCount()
            self.mapping_table.insertRow(r)
            self.mapping_table.setRowHeight(r, 54)
            self.mapping_table.setItem(r, 0, _bold_item(info["class_name"]))

            a_item = QTableWidgetItem(str(info["active_count"]))
            a_item.setTextAlignment(Qt.AlignCenter)
            self.mapping_table.setItem(r, 1, a_item)

            pending_n = int(info["pending_students"])
            p_item = _bold_item(
                str(pending_n) if pending_n else "—",
                align=Qt.AlignCenter,
                color="#DC2626" if pending_n > 0 else "#94A3B8",
            )
            self.mapping_table.setItem(r, 2, p_item)

            combo = QComboBox()
            combo.setStyleSheet("padding: 4px 10px; min-height: 18px;")
            for _, label in self._ACTIONS:
                combo.addItem(label)
            combo.setCurrentIndex(action_to_idx.get(info["suggested_action"], 2))

            target = QLineEdit(info["suggested_next"])
            target.setStyleSheet("padding: 4px 10px; min-height: 18px;")
            target.setPlaceholderText("New class name")
            target.setEnabled(info["suggested_action"] == "promote")
            combo.currentIndexChanged.connect(
                lambda idx, edit=target: edit.setEnabled(idx == 0)
            )
            self.mapping_table.setCellWidget(r, 3, _wrap_cell(combo, margins=(8, 6, 8, 6)))
            self.mapping_table.setCellWidget(r, 4, _wrap_cell(target, margins=(8, 6, 8, 6)))
            self._row_controls.append((info, combo, target))

        if self._classes:
            cv.addWidget(self.mapping_table, 1)
        else:
            cv.addWidget(
                theme.EmptyStateWidget(
                    "students",
                    "No active students with a class",
                    "Assign classes to active students before running year-end promotion.",
                    icon_bg="#EFF6FF",
                    icon_fg="#2563EB",
                ),
                1,
            )
        return card

    def _build_division_remap_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; "
            "border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(16, 11, 16, 11)
        hint = QLabel("Change 'New Division' only for classes whose sections are being renamed or merged.")
        hint.setObjectName("hintLabel")
        t_row.addWidget(hint, 1)
        reset_div = theme.make_button("Reset Divisions", "ghost")
        reset_div.clicked.connect(self._reset_divisions)
        t_row.addWidget(reset_div)
        cv.addWidget(toolbar)

        self.div_table = QTableWidget(0, 4)
        self.div_table.setHorizontalHeaderLabels([
            "CURRENT CLASS", "CURRENT DIVISION", "ACTIVE", "NEW DIVISION"
        ])
        self.div_table.setShowGrid(False)
        self.div_table.verticalHeader().setVisible(False)
        self.div_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.div_table.setSelectionMode(QTableWidget.NoSelection)
        self.div_table.setItemDelegateForColumn(0, CleanRowDelegate(self.div_table))
        self.div_table.setItemDelegateForColumn(1, CleanRowDelegate(self.div_table))
        self.div_table.setItemDelegateForColumn(2, CleanRowDelegate(self.div_table))
        dh = self.div_table.horizontalHeader()
        dh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        dh.setSectionResizeMode(0, QHeaderView.Stretch)
        dh.setSectionResizeMode(1, QHeaderView.Fixed)
        dh.setSectionResizeMode(2, QHeaderView.Fixed)
        dh.setSectionResizeMode(3, QHeaderView.Stretch)
        self.div_table.setColumnWidth(1, 150)
        self.div_table.setColumnWidth(2, 100)

        for info in self._div_rows:
            r = self.div_table.rowCount()
            self.div_table.insertRow(r)
            self.div_table.setRowHeight(r, 50)
            self.div_table.setItem(r, 0, _bold_item(info["class_name"]))
            d_item = QTableWidgetItem(info["division"] or "—")
            d_item.setTextAlignment(Qt.AlignCenter)
            self.div_table.setItem(r, 1, d_item)
            c_item = QTableWidgetItem(str(info["active_count"]))
            c_item.setTextAlignment(Qt.AlignCenter)
            self.div_table.setItem(r, 2, c_item)
            new_div = QLineEdit(info["division"])
            new_div.setStyleSheet("padding: 4px 10px; min-height: 18px;")
            new_div.setPlaceholderText("Keep / new division")
            new_div.textChanged.connect(self._update_div_tab_badge)
            self.div_table.setCellWidget(r, 3, _wrap_cell(new_div, margins=(8, 6, 8, 6)))
            self._div_controls.append((info, new_div))
        cv.addWidget(self.div_table, 1)
        return card

    def _reset_class_suggestions(self):
        action_to_idx = {key: idx for idx, (key, _) in enumerate(self._ACTIONS)}
        for info, combo, target in self._row_controls:
            combo.setCurrentIndex(action_to_idx.get(info["suggested_action"], 2))
            target.setText(info["suggested_next"])
            target.setEnabled(info["suggested_action"] == "promote")

    def _skip_all_classes(self):
        for _info, combo, target in self._row_controls:
            combo.setCurrentIndex(2)
            target.setEnabled(False)

    def _reset_divisions(self):
        for info, edit in self._div_controls:
            edit.setText(info["division"])
        self._update_div_tab_badge()

    def _update_div_tab_badge(self):
        changed = sum(
            1 for info, edit in self._div_controls
            if edit.text().strip().upper() != info["division"]
        )
        suffix = f"  ·  {changed} changed" if changed else ""
        self._tab_div_btn.setText(f"Division Remap ({len(self._div_rows)}){suffix}")

    # -- Step 2: Preview & repeater exclusion ------------------------------
    def _build_step2_preview(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        # 4 mini KPI tiles
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.kpi_promote = _MiniKpiCard("Promoting", 0, "#2563EB", "graduation", "#EFF6FF", "#2563EB")
        self.kpi_graduate = _MiniKpiCard("Graduating", 0, "#7E22CE", "check_circle", "#F3E8FF", "#7E22CE")
        self.kpi_excluded = _MiniKpiCard("Excluded", 0, "#D97706", "user", "#FEF3C7", "#D97706")
        self.kpi_blocked = _MiniKpiCard("Blocked", 0, "#DC2626", "alert_triangle", "#FEE2E2", "#DC2626")
        for card in (self.kpi_promote, self.kpi_graduate, self.kpi_excluded, self.kpi_blocked):
            kpi_row.addWidget(card, 1)
        v.addLayout(kpi_row)

        # Kept for backwards compatibility (text mirrors KPI counts).
        self.preview_summary_label = QLabel("")
        self.preview_summary_label.setVisible(False)
        v.addWidget(self.preview_summary_label)

        # Blocked pending books banner
        self.blocked_banner = QFrame()
        self.blocked_banner.setObjectName("dangerCard")
        br = QHBoxLayout(self.blocked_banner)
        br.setContentsMargins(16, 12, 16, 12)
        br.setSpacing(12)
        b_ic = QLabel()
        b_ic.setPixmap(icons.svg_pixmap("alert_triangle", "#DC2626", 18))
        br.addWidget(b_ic)
        self.blocked_text = QLabel("")
        self.blocked_text.setStyleSheet("color: #991B1B; font-size: 12px; font-weight: 600;")
        self.blocked_text.setWordWrap(True)
        br.addWidget(self.blocked_text, 1)
        self.resolve_pending_btn = theme.make_button(
            "Resolve Pending Books...", "dangerOutline", icon_name="return"
        )
        self.resolve_pending_btn.clicked.connect(self._open_pending_books)
        br.addWidget(self.resolve_pending_btn)
        self.blocked_banner.setVisible(False)
        v.addWidget(self.blocked_banner)

        # Unified preview card
        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)

        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; "
            "border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(14, 12, 14, 12)
        t_row.setSpacing(10)
        self.preview_search = theme.make_search_input("Search by student ID, name, or class...")
        self.preview_search.textChanged.connect(self._apply_preview_filter)
        t_row.addWidget(self.preview_search, 1)

        self.preview_filter = QComboBox()
        self.preview_filter.addItems(["All Students", "Promoting", "Graduating", "Excluded", "Blocked"])
        self.preview_filter.setMinimumWidth(145)
        self.preview_filter.currentIndexChanged.connect(self._apply_preview_filter)
        t_row.addWidget(self.preview_filter)

        self.export_preview_btn = theme.make_button(
            "Export Preview", "secondary", icon_name="download"
        )
        self.export_preview_btn.clicked.connect(self._export_preview)
        t_row.addWidget(self.export_preview_btn)
        cv.addWidget(toolbar)

        self.preview_table = QTableWidget(0, 7)
        self.preview_table.setHorizontalHeaderLabels([
            "INCLUDE", "STUDENT ID", "NAME", "CURRENT", "NEW", "PENDING", "STATUS"
        ])
        self.preview_table.setShowGrid(False)
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview_table.setSelectionMode(QTableWidget.NoSelection)
        self.preview_table.setItemDelegateForColumn(1, StockCodeDelegate(self.preview_table))
        self.preview_table.setItemDelegateForColumn(2, CleanRowDelegate(self.preview_table))
        self.preview_table.setItemDelegateForColumn(3, CleanRowDelegate(self.preview_table))
        self.preview_table.setItemDelegateForColumn(4, CleanRowDelegate(self.preview_table))
        self.preview_table.setItemDelegateForColumn(5, CleanRowDelegate(self.preview_table))
        self.preview_table.setItemDelegateForColumn(6, BadgeDelegate(self.preview_table))
        ph = self.preview_table.horizontalHeader()
        ph.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        ph.setSectionResizeMode(0, QHeaderView.Fixed)
        ph.setSectionResizeMode(1, QHeaderView.Fixed)
        ph.setSectionResizeMode(2, QHeaderView.Stretch)
        ph.setSectionResizeMode(3, QHeaderView.Fixed)
        ph.setSectionResizeMode(4, QHeaderView.Fixed)
        ph.setSectionResizeMode(5, QHeaderView.Fixed)
        ph.setSectionResizeMode(6, QHeaderView.Fixed)
        self.preview_table.setColumnWidth(0, 78)
        self.preview_table.setColumnWidth(1, 130)
        self.preview_table.setColumnWidth(3, 105)
        self.preview_table.setColumnWidth(4, 120)
        self.preview_table.setColumnWidth(5, 86)
        self.preview_table.setColumnWidth(6, 118)
        cv.addWidget(self.preview_table, 1)

        hint_footer = QFrame()
        hint_footer.setStyleSheet(
            "background: #FFFFFF; border: none; border-top: 1px solid #F1F5F9; "
            "border-bottom-left-radius: 12px; border-bottom-right-radius: 12px;"
        )
        hf = QHBoxLayout(hint_footer)
        hf.setContentsMargins(16, 8, 16, 8)
        hint = QLabel("Untick any student who is repeating or should stay in their current class.")
        hint.setObjectName("hintLabel")
        hf.addWidget(hint)
        hf.addStretch()
        cv.addWidget(hint_footer)
        v.addWidget(card, 1)

        self.step2_error = QLabel("")
        self.step2_error.setObjectName("errorLabel")
        self.step2_error.setWordWrap(True)
        v.addWidget(self.step2_error)

        tools = QHBoxLayout()
        back = theme.make_button("← Back", "secondary")
        back.clicked.connect(lambda: self._set_step(0))
        tools.addWidget(back)
        tools.addStretch()
        self.run_btn = theme.make_button("Run Promotion", "primary", icon_name="check")
        self.run_btn.clicked.connect(self._run_promotion)
        tools.addWidget(self.run_btn)
        v.addLayout(tools)
        return page

    # -- Step 3: Result summary & new admissions ---------------------------
    def _build_step3_result(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        hero = QFrame()
        hero.setObjectName("card")
        hv = QVBoxLayout(hero)
        hv.setContentsMargins(28, 24, 28, 24)
        hv.setSpacing(14)

        hv.addWidget(
            icons.icon_badge(
                "check_circle", fg="#16A34A", bg="#DCFCE7",
                box_size=52, icon_size=26, radius=26,
            ),
            alignment=Qt.AlignCenter,
        )
        title = QLabel("Year-End Promotion Complete")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            f"color: {config.COLORS['text_primary']}; font-size: 20px; font-weight: 700;"
        )
        hv.addWidget(title)

        self.result_subtitle = QLabel("")
        self.result_subtitle.setAlignment(Qt.AlignCenter)
        self.result_subtitle.setStyleSheet("color: #64748B; font-size: 13px;")
        hv.addWidget(self.result_subtitle)

        res_kpis = QHBoxLayout()
        res_kpis.setSpacing(12)
        self.res_promoted_kpi = _MiniKpiCard("Promoted", 0, "#2563EB", "graduation", "#EFF6FF", "#2563EB")
        self.res_graduated_kpi = _MiniKpiCard("Graduated", 0, "#7E22CE", "check_circle", "#F3E8FF", "#7E22CE")
        self.res_blocked_kpi = _MiniKpiCard("Kept Active", 0, "#D97706", "alert_triangle", "#FEF3C7", "#D97706")
        for c in (self.res_promoted_kpi, self.res_graduated_kpi, self.res_blocked_kpi):
            res_kpis.addWidget(c, 1)
        hv.addLayout(res_kpis)

        self.result_label = QLabel("")
        self.result_label.setTextFormat(Qt.PlainText)
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_label.setStyleSheet(
            "background: #F8FAFC; color: #334155; border: 1px solid #E2E8F0; "
            "border-radius: 8px; padding: 12px 14px; font-size: 12px;"
        )
        hv.addWidget(self.result_label)
        v.addWidget(hero)

        # Next step card: New Admissions Excel import
        next_card = QFrame()
        next_card.setObjectName("subCard")
        nr = QHBoxLayout(next_card)
        nr.setContentsMargins(18, 14, 18, 14)
        nr.setSpacing(14)
        nr.addWidget(
            icons.icon_badge(
                "upload", fg="#2563EB", bg="#EFF6FF", box_size=38, icon_size=18, radius=10
            )
        )
        ncol = QVBoxLayout()
        ncol.setSpacing(2)
        nt = QLabel("Next Step: Import New Admissions")
        nt.setStyleSheet(f"color: {config.COLORS['text_primary']}; font-size: 13px; font-weight: 700;")
        ns = QLabel("Upload a student Excel file (.xlsx) to enroll incoming students for the new year.")
        ns.setStyleSheet("color: #64748B; font-size: 12px;")
        ns.setWordWrap(True)
        ncol.addWidget(nt)
        ncol.addWidget(ns)
        nr.addLayout(ncol, 1)
        self.import_admissions_btn = theme.make_button(
            "Import Excel...", "secondary", icon_name="upload"
        )
        self.import_admissions_btn.clicked.connect(self._import_new_admissions)
        nr.addWidget(self.import_admissions_btn)
        v.addWidget(next_card)
        v.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        done_btn = theme.make_button("Done", "primary", icon_name="check")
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
        self._set_step(1)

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

        self.kpi_promote.set_value(plan["promote_count"])
        self.kpi_graduate.set_value(plan["graduate_count"])
        self.kpi_excluded.set_value(plan["excluded_count"])
        self.kpi_blocked.set_value(plan["blocked_count"])
        self.preview_summary_label.setText(
            f"AY {plan['academic_year_from']} → {plan['academic_year_to']}   |   "
            f"Promote: {plan['promote_count']}   ·   Graduate: {plan['graduate_count']}   ·   "
            f"Excluded: {plan['excluded_count']}   ·   Blocked (Pending): {plan['blocked_count']}"
        )

        blocked_n = int(plan["blocked_count"])
        self.blocked_banner.setVisible(blocked_n > 0)
        if blocked_n > 0:
            self.blocked_text.setText(
                f"{blocked_n} graduating student(s) still have unreturned books "
                "and will stay active until resolved."
            )

        # Show both included changes and currently excluded students so users can re-tick them.
        full_plan = promotion_service.build_plan(
            self._current_mappings,
            division_maps=self._current_div_maps,
            excluded_student_ids=set(),
            allow_pending_graduation=self.allow_pending_cb.isChecked(),
        )
        self._preview_meta = []
        self.preview_table.setRowCount(0)
        for ch in full_plan["changes"]:
            sid = int(ch["student_id"])
            is_excluded = sid in self._excluded_ids
            r = self.preview_table.rowCount()
            self.preview_table.insertRow(r)
            self.preview_table.setRowHeight(r, 44)

            cb = QCheckBox()
            cb.setChecked(not is_excluded)
            cb.stateChanged.connect(
                lambda state, student_id=sid: self._on_toggle_student(student_id, state)
            )
            self.preview_table.setCellWidget(
                r, 0, _wrap_cell(cb, margins=(0, 0, 0, 0), align=Qt.AlignCenter)
            )

            old_lbl = f"{ch['old_class'] or ''} {ch['old_division'] or ''}".strip()
            new_lbl = (
                "Graduated"
                if ch["action"] == "graduate"
                else f"{ch['new_class'] or ''} {ch['new_division'] or ''}".strip()
            )
            status_lbl = (
                "Excluded" if is_excluded else ("Blocked" if ch["blocked"] else "Ready")
            )

            self.preview_table.setItem(r, 1, QTableWidgetItem(ch["student_code"]))
            self.preview_table.setItem(r, 2, _bold_item(ch["student_name"]))
            self.preview_table.setItem(r, 3, QTableWidgetItem(old_lbl))
            self.preview_table.setItem(r, 4, _bold_item(new_lbl))
            p_n = int(ch["pending_count"] or 0)
            self.preview_table.setItem(
                r,
                5,
                _bold_item(
                    str(p_n) if p_n else "—",
                    align=Qt.AlignCenter,
                    color="#DC2626" if p_n > 0 else "#94A3B8",
                ),
            )
            self.preview_table.setItem(r, 6, QTableWidgetItem(status_lbl))

            self._preview_meta.append({
                "search": f"{ch['student_code']} {ch['student_name']} {old_lbl} {new_lbl}".lower(),
                "action": ch["action"],
                "status": status_lbl,
            })

        self._apply_preview_filter()
        self.run_btn.setEnabled((plan["promote_count"] + plan["graduate_count"]) > 0)

    def _apply_preview_filter(self):
        q = self.preview_search.text().strip().lower()
        mode = self.preview_filter.currentText()
        for r, meta in enumerate(self._preview_meta):
            match_q = (not q) or (q in meta["search"])
            if mode == "Promoting":
                match_f = meta["action"] == "promote" and meta["status"] != "Excluded"
            elif mode == "Graduating":
                match_f = meta["action"] == "graduate" and meta["status"] != "Excluded"
            elif mode == "Excluded":
                match_f = meta["status"] == "Excluded"
            elif mode == "Blocked":
                match_f = meta["status"] == "Blocked"
            else:
                match_f = True
            self.preview_table.setRowHidden(r, not (match_q and match_f))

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

        allow_pending = self.allow_pending_cb.isChecked()
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            try:
                safety_path = backup_service.create_safety_backup("auto_before_promotion")
            except (ServiceError, OSError, database.DatabaseError) as exc:
                self.step2_error.setText(f"Could not create safety backup: {exc}")
                return

            try:
                result = promotion_service.apply_plan(
                    plan, allow_pending_graduation=allow_pending
                )
            except ServiceError as exc:
                self.step2_error.setText(str(exc))
                return
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)

        self.applied = True
        self._last_result = result
        self.result_subtitle.setText(
            f"Run #{result['run_id']}  ·  Academic Year {result['academic_year_from']} → {result['academic_year_to']}"
        )
        self.res_promoted_kpi.set_value(result["promoted"])
        self.res_graduated_kpi.set_value(result["graduated"])
        self.res_blocked_kpi.set_value(result["blocked_graduation"])

        lines = []
        if result["blocked_graduation"]:
            lines.append(f"Kept active due to pending books ({result['blocked_graduation']}):")
            for st in result["blocked_students"][:10]:
                lines.append(f"  • {st['student_code']} {st['name']} (Class {st['class_name']})")
            lines.append("")
        if safety_path:
            lines.append(f"Safety backup saved at:\n{safety_path}")
        if not lines:
            lines.append("All selected student changes were applied cleanly.")
        self.result_label.setText("\n".join(lines))
        self._set_step(2)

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


# ---------------------------------------------------------------------------
# Resolve Pending Books Dialog
# ---------------------------------------------------------------------------
class PendingBooksDialog(QDialog):
    """Resolve unreturned books (Return / Mark Lost / Mark Damaged) before graduating."""

    def __init__(self, student_ids: list[int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resolve Pending Books")
        self.resize(840, 500)
        self.setMinimumSize(740, 440)
        self._student_ids = [int(s) for s in (student_ids or ())]
        self._rows: list[dict] = []
        self.resolved_any = False
        self._build_ui()
        self._reload()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = _DialogHeader(
            "alert_triangle",
            "#D97706",
            "#FFFBEB",
            "Resolve Pending Books",
            "Return or mark unreturned copies before graduating these students.",
        )
        self.remaining_pill = theme.make_pill(
            "0 Pending", bg="#FEF3C7", fg="#B45309", icon_name="clock"
        )
        header.right_layout.addWidget(self.remaining_pill)
        root.addWidget(header)

        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(0, 0, 0, 0)

        self.content_stack = QStackedWidget()
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            "STUDENT", "BOOK", "ISSUED", "DUE DATE", "ACTIONS"
        ])
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        for col in range(4):
            self.table.setItemDelegateForColumn(col, CleanRowDelegate(self.table))
        hdr = self.table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(3, 110)
        self.table.setColumnWidth(4, 260)
        self.content_stack.addWidget(self.table)

        self.content_stack.addWidget(
            theme.EmptyStateWidget(
                "check_circle",
                "All pending books resolved!",
                "You can now return to the promotion preview and complete graduation.",
                icon_bg="#DCFCE7",
                icon_fg="#16A34A",
            )
        )
        cv.addWidget(self.content_stack)
        v.addWidget(card, 1)

        btn_row = QHBoxLayout()
        legend = QLabel("Return = back in stock  ·  Lost = total −1  ·  Damaged = unavailable")
        legend.setObjectName("hintLabel")
        btn_row.addWidget(legend)
        btn_row.addStretch()
        close_btn = theme.make_button("Done", "primary", icon_name="check")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        v.addLayout(btn_row)
        root.addWidget(content, 1)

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
            self.table.setRowHeight(r, 54)
            stu_lbl = f"{rec['student_name']} ({rec['student_code']})"
            self.table.setItem(r, 0, _bold_item(stu_lbl))
            self.table.setItem(r, 1, QTableWidgetItem(rec["book_title"]))
            self.table.setItem(r, 2, QTableWidgetItem(utils.format_display_date(rec.get("issue_date"))))
            overdue = int(rec.get("overdue_days") or 0)
            due_item = QTableWidgetItem(utils.format_display_date(rec.get("due_date")))
            if overdue > 0:
                due_item.setForeground(QColor("#DC2626"))
                f = QFont()
                f.setWeight(QFont.DemiBold)
                due_item.setFont(f)
            self.table.setItem(r, 3, due_item)

            wrap = QWidget()
            wrap.setStyleSheet("background: transparent;")
            hl = QHBoxLayout(wrap)
            hl.setContentsMargins(8, 6, 8, 6)
            hl.setSpacing(6)
            issue_id = int(rec["issue_id"])
            btn_css = "padding: 4px 10px; min-height: 18px; font-size: 12px;"
            ret_btn = theme.make_button("Return", "secondary", icon_name="check", icon_size=13)
            ret_btn.setStyleSheet(btn_css)
            ret_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_return(iid))
            lost_btn = theme.make_button("Lost", "dangerOutline")
            lost_btn.setStyleSheet(btn_css)
            lost_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_mark(iid, "lost"))
            dmg_btn = theme.make_button("Damaged", "secondary")
            dmg_btn.setStyleSheet(btn_css)
            dmg_btn.clicked.connect(lambda _=False, iid=issue_id: self._do_mark(iid, "damaged"))
            hl.addWidget(ret_btn)
            hl.addWidget(lost_btn)
            hl.addWidget(dmg_btn)
            self.table.setCellWidget(r, 4, wrap)

        if not self._rows:
            self.content_stack.setCurrentIndex(1)
            self.remaining_pill.text_label.setText("All Resolved")
            self.remaining_pill.setStyleSheet("background: #DCFCE7; border: none; border-radius: 14px;")
            self.remaining_pill.text_label.setStyleSheet(
                "color: #15803D; font-size: 12px; font-weight: 600; background: transparent;"
            )
            if self.remaining_pill.icon_label:
                self.remaining_pill.icon_label.setPixmap(icons.svg_pixmap("check_circle", "#15803D", 14))
        else:
            self.content_stack.setCurrentIndex(0)
            self.remaining_pill.text_label.setText(f"{len(self._rows)} Pending")
            self.remaining_pill.setStyleSheet("background: #FEF3C7; border: none; border-radius: 14px;")
            self.remaining_pill.text_label.setStyleSheet(
                "color: #B45309; font-size: 12px; font-weight: 600; background: transparent;"
            )
            if self.remaining_pill.icon_label:
                self.remaining_pill.icon_label.setPixmap(icons.svg_pixmap("clock", "#B45309", 14))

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


# ---------------------------------------------------------------------------
# Promotion History & Undo Dialog (Master-Detail)
# ---------------------------------------------------------------------------
class PromotionHistoryDialog(QDialog):
    """Browse past promotion runs and selectively undo the most recent run."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Promotion History")
        self.resize(1040, 640)
        self.setMinimumSize(920, 560)
        self.did_undo = False
        self._runs: list[dict] = []
        self._change_meta: list[dict] = []
        self._build_ui()
        self._reload()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = _DialogHeader(
            "history",
            "#2563EB",
            "#EFF6FF",
            "Promotion History & Undo",
            "Audit past year-end rollovers and selectively undo the most recent run.",
        )
        self.runs_count_pill = theme.make_pill("0 Runs", bg="#F1F5F9", fg="#475569")
        header.right_layout.addWidget(self.runs_count_pill)
        self.undo_btn = theme.make_button(
            "Undo Last Promotion", "dangerOutline", icon_name="return"
        )
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self._undo_last)
        header.right_layout.addWidget(self.undo_btn)
        root.addWidget(header)

        content = QWidget()
        c_layout = QVBoxLayout(content)
        c_layout.setContentsMargins(24, 20, 24, 16)
        c_layout.setSpacing(12)

        self.body_stack = QStackedWidget()

        # Page 0: Empty state
        empty_card = QFrame()
        empty_card.setObjectName("card")
        ev = QVBoxLayout(empty_card)
        ev.addWidget(
            theme.EmptyStateWidget(
                "history",
                "No promotion runs recorded yet",
                "Completed year-end promotions will appear here with per-student audit trails and safe undo.",
                icon_bg="#EFF6FF",
                icon_fg="#2563EB",
            )
        )
        self.body_stack.addWidget(empty_card)

        # Page 1: Master-detail split
        split = QWidget()
        sl = QHBoxLayout(split)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(16)

        # Left card: Runs list
        runs_card = QFrame()
        runs_card.setObjectName("card")
        rv = QVBoxLayout(runs_card)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)

        r_head = QFrame()
        r_head.setObjectName("runsCardHeader")
        r_head.setStyleSheet(
            "QFrame#runsCardHeader { background: #F8FAFC; border: none; "
            "border-bottom: 1px solid #E5E7EB; "
            "border-top-left-radius: 12px; border-top-right-radius: 12px; }"
        )
        rh_l = QVBoxLayout(r_head)
        rh_l.setContentsMargins(16, 12, 16, 12)
        rh_l.setSpacing(2)
        rh_t = QLabel("PROMOTION RUNS")
        rh_t.setStyleSheet("color: #475569; font-size: 11px; font-weight: 700; letter-spacing: 0.5px; background: transparent; border: none;")
        rh_s = QLabel("Click a run to inspect student changes")
        rh_s.setStyleSheet("color: #64748B; font-size: 11px; background: transparent; border: none;")
        rh_l.addWidget(rh_t)
        rh_l.addWidget(rh_s)
        rv.addWidget(r_head)

        self.runs_table = QTableWidget(0, 4)
        self.runs_table.setHorizontalHeaderLabels(["RUN", "ACADEMIC YEAR", "COUNT", "STATUS"])
        self.runs_table.setShowGrid(False)
        self.runs_table.verticalHeader().setVisible(False)
        self.runs_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.runs_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.runs_table.setSelectionMode(QTableWidget.SingleSelection)
        for col in range(3):
            self.runs_table.setItemDelegateForColumn(
                col, CleanRowDelegate(self.runs_table, show_left_accent=True)
            )
        self.runs_table.setItemDelegateForColumn(3, BadgeDelegate(self.runs_table))
        rh = self.runs_table.horizontalHeader()
        rh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        rh.setSectionResizeMode(0, QHeaderView.Fixed)
        rh.setSectionResizeMode(1, QHeaderView.Stretch)
        rh.setSectionResizeMode(2, QHeaderView.Fixed)
        rh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.runs_table.setColumnWidth(0, 54)
        self.runs_table.setColumnWidth(2, 68)
        self.runs_table.setColumnWidth(3, 98)
        self.runs_table.itemSelectionChanged.connect(self._on_run_selected)
        rv.addWidget(self.runs_table, 1)
        sl.addWidget(runs_card, 42)

        # Right card: Selected run details
        det_card = QFrame()
        det_card.setObjectName("card")
        dv = QVBoxLayout(det_card)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(0)

        d_head = QFrame()
        d_head.setObjectName("detailCardHeader")
        d_head.setStyleSheet(
            "QFrame#detailCardHeader { background: #F8FAFC; border: none; "
            "border-bottom: 1px solid #E5E7EB; "
            "border-top-left-radius: 12px; border-top-right-radius: 12px; }"
        )
        dh_l = QVBoxLayout(d_head)
        dh_l.setContentsMargins(16, 12, 16, 12)
        dh_l.setSpacing(3)
        dt_row = QHBoxLayout()
        self.detail_title = QLabel("Select a promotion run")
        self.detail_title.setStyleSheet(
            f"color: {config.COLORS['text_primary']}; font-size: 14px; font-weight: 700; "
            "background: transparent; border: none;"
        )
        dt_row.addWidget(self.detail_title, 1)
        self.detail_status_pill = theme.make_pill("—", bg="#F1F5F9", fg="#475569")
        self.detail_status_pill.setObjectName("detailStatusPill")
        dt_row.addWidget(self.detail_status_pill)
        dh_l.addLayout(dt_row)
        self.detail_meta = QLabel("")
        self.detail_meta.setStyleSheet("color: #64748B; font-size: 12px; background: transparent; border: none;")
        dh_l.addWidget(self.detail_meta)
        dv.addWidget(d_head)

        d_bar = QFrame()
        d_bar.setObjectName("detailFilterBar")
        d_bar.setStyleSheet(
            "QFrame#detailFilterBar { background: #FFFFFF; border: none; "
            "border-bottom: 1px solid #F1F5F9; }"
        )
        db_row = QHBoxLayout(d_bar)
        db_row.setContentsMargins(14, 10, 14, 10)
        db_row.setSpacing(8)
        self.history_search = theme.make_search_input("Search by student ID, name, or class...")
        self.history_search.textChanged.connect(self._apply_change_filter)
        db_row.addWidget(self.history_search, 1)
        self.history_filter = QComboBox()
        self.history_filter.addItems(["All Changes", "Promoted", "Graduated"])
        self.history_filter.setMinimumWidth(128)
        self.history_filter.currentIndexChanged.connect(self._apply_change_filter)
        db_row.addWidget(self.history_filter)
        self.detail_count_label = QLabel("")
        self.detail_count_label.setStyleSheet("color: #64748B; font-size: 11px;")
        db_row.addWidget(self.detail_count_label)
        dv.addWidget(d_bar)

        self.changes_table = QTableWidget(0, 5)
        self.changes_table.setHorizontalHeaderLabels([
            "STUDENT ID", "NAME", "FROM", "TO", "ACTION"
        ])
        self.changes_table.setShowGrid(False)
        self.changes_table.verticalHeader().setVisible(False)
        self.changes_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.changes_table.setSelectionMode(QTableWidget.NoSelection)
        self.changes_table.setItemDelegateForColumn(0, StockCodeDelegate(self.changes_table))
        self.changes_table.setItemDelegateForColumn(1, CleanRowDelegate(self.changes_table))
        self.changes_table.setItemDelegateForColumn(2, CleanRowDelegate(self.changes_table))
        self.changes_table.setItemDelegateForColumn(3, CleanRowDelegate(self.changes_table))
        self.changes_table.setItemDelegateForColumn(4, BadgeDelegate(self.changes_table))
        ch_hdr = self.changes_table.horizontalHeader()
        ch_hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        ch_hdr.setSectionResizeMode(0, QHeaderView.Fixed)
        ch_hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        ch_hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        ch_hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        ch_hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        self.changes_table.setColumnWidth(0, 120)
        self.changes_table.setColumnWidth(2, 92)
        self.changes_table.setColumnWidth(3, 102)
        self.changes_table.setColumnWidth(4, 110)
        dv.addWidget(self.changes_table, 1)
        sl.addWidget(det_card, 58)

        self.body_stack.addWidget(split)
        c_layout.addWidget(self.body_stack, 1)

        footer = QHBoxLayout()
        foot_hint = QLabel(
            "Only the most recent APPLIED run can be undone; students edited afterward are safely skipped."
        )
        foot_hint.setObjectName("hintLabel")
        footer.addWidget(foot_hint, 1)
        close_btn = theme.make_button("Close", "secondary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        c_layout.addLayout(footer)
        root.addWidget(content, 1)

    def _reload(self):
        self._runs = promotion_service.list_runs()
        n = len(self._runs)
        self.runs_count_pill.text_label.setText(f"{n} Run{'s' if n != 1 else ''}")
        self.body_stack.setCurrentIndex(1 if self._runs else 0)

        self.runs_table.setRowCount(0)
        for run in self._runs:
            r = self.runs_table.rowCount()
            self.runs_table.insertRow(r)
            self.runs_table.setRowHeight(r, 48)
            ay = f"{run.get('academic_year_from') or '-'} → {run.get('academic_year_to') or '-'}"
            self.runs_table.setItem(r, 0, _bold_item(f"#{run['id']}"))
            self.runs_table.setItem(r, 1, QTableWidgetItem(ay))
            c_item = QTableWidgetItem(str(run.get("change_count") or 0))
            c_item.setTextAlignment(Qt.AlignCenter)
            self.runs_table.setItem(r, 2, c_item)
            self.runs_table.setItem(r, 3, QTableWidgetItem(str(run.get("status") or "")))

        self.changes_table.setRowCount(0)
        self._change_meta = []
        can_undo = bool(self._runs) and self._runs[0].get("status") == "APPLIED"
        self.undo_btn.setEnabled(can_undo)
        if self._runs:
            self.runs_table.selectRow(0)

    def _on_run_selected(self):
        row = self.runs_table.currentRow()
        if row < 0 or row >= len(self._runs):
            self.changes_table.setRowCount(0)
            self._change_meta = []
            return
        run = self._runs[row]
        ay = f"{run.get('academic_year_from') or '-'} → {run.get('academic_year_to') or '-'}"
        status = str(run.get("status") or "")
        self.detail_title.setText(f"Run #{run['id']}  ·  AY {ay}")
        self.detail_meta.setText(
            f"{run.get('created_at') or ''}  ·  {run.get('summary') or ''}"
        )
        bg, fg = theme._BADGE_STYLES.get(status, ("#F1F5F9", "#475569"))
        self.detail_status_pill.setStyleSheet(
            f"QFrame#detailStatusPill {{ background: {bg}; border: none; border-radius: 12px; }}"
        )
        self.detail_status_pill.text_label.setText(status)
        self.detail_status_pill.text_label.setStyleSheet(
            f"color: {fg}; font-size: 11px; font-weight: 700; background: transparent; border: none;"
        )

        changes = promotion_service.get_run_changes(run["id"])
        self._change_meta = []
        self.changes_table.setRowCount(0)
        for ch in changes:
            r = self.changes_table.rowCount()
            self.changes_table.insertRow(r)
            self.changes_table.setRowHeight(r, 44)
            old_cd = f"{ch.get('old_class') or ''} {ch.get('old_division') or ''}".strip()
            is_grad = ch["old_status"] == "ACTIVE" and ch["new_status"] == "INACTIVE"
            new_cd = "Graduated" if is_grad else f"{ch.get('new_class') or ''} {ch.get('new_division') or ''}".strip()
            action_lbl = "Graduated" if is_grad else "Promoted"

            self.changes_table.setItem(r, 0, QTableWidgetItem(ch["student_code"]))
            self.changes_table.setItem(r, 1, _bold_item(ch["student_name"]))
            self.changes_table.setItem(r, 2, QTableWidgetItem(old_cd))
            self.changes_table.setItem(r, 3, _bold_item(new_cd))
            self.changes_table.setItem(r, 4, QTableWidgetItem(action_lbl))
            self._change_meta.append({
                "search": f"{ch['student_code']} {ch['student_name']} {old_cd} {new_cd}".lower(),
                "action": action_lbl,
            })
        self._apply_change_filter()

    def _apply_change_filter(self):
        q = self.history_search.text().strip().lower()
        mode = self.history_filter.currentText()
        shown = 0
        for r, meta in enumerate(self._change_meta):
            match_q = (not q) or (q in meta["search"])
            match_f = (mode == "All Changes") or (meta["action"] == mode)
            visible = match_q and match_f
            self.changes_table.setRowHidden(r, not visible)
            if visible:
                shown += 1
        total = len(self._change_meta)
        if total == shown:
            self.detail_count_label.setText(f"{total} change{'s' if total != 1 else ''}")
        else:
            self.detail_count_label.setText(f"{shown} of {total}")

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
