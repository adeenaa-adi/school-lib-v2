"""Docked right-side Smart Librarian Assistant drawer."""

from __future__ import annotations

from datetime import datetime
import math

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app import database
from app.config import COLORS
from services import ServiceError, assistant_service, excel_service, local_llm_service
from services.assistant_service import ActionChoice, AssistantResponse, PendingAction
from ui import icons, theme
from ui.workers import Worker, _is_valid, run_worker

_QUICK_PROMPTS = [
    ("Library Health", "library health"),
    ("Overdue Books", "overdue books"),
    ("Today's Summary", "today summary"),
    ("Low Stock", "low stock books"),
    ("Overdue Notice", "draft overdue notice"),
    ("Add Book", "add book"),
]

_WELCOME_EXAMPLES = [
    "overdue books class 10",
    "issue Mathematics to STU001",
    "return STU001 book",
    "add book",
]

_ACTION_ICON_MAP = {
    "issue": ("issue", "#2563EB", "#DBEAFE"),
    "return": ("return", "#16A34A", "#DCFCE7"),
    "add_book": ("books", "#4F46E5", "#E0E7FF"),
    "add_student": ("students", "#0F172A", "#E2E8F0"),
}


class _ConfirmationCard(QFrame):
    """Inline editable confirmation card for a PendingAction."""

    def __init__(self, action: PendingAction, on_confirm, parent=None):
        super().__init__(parent)
        self.action = action
        self._on_confirm = on_confirm
        self.field_widgets: dict[str, QWidget] = {}
        self.setObjectName("assistantConfirmCard")
        self.setStyleSheet(
            """
            QFrame#assistantConfirmCard {
                background: #FFFFFF;
                border: 1px solid #BFDBFE;
                border-radius: 10px;
            }
            """
        )
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Tinted banner strip
        banner = QFrame()
        banner.setObjectName("confirmBanner")
        banner.setStyleSheet(
            """
            QFrame#confirmBanner {
                background: #EFF6FF;
                border: none;
                border-bottom: 1px solid #DBEAFE;
                border-top-left-radius: 9px;
                border-top-right-radius: 9px;
            }
            """
        )
        b_row = QHBoxLayout(banner)
        b_row.setContentsMargins(10, 8, 10, 8)
        b_row.setSpacing(8)

        ic_name, ic_fg, ic_bg = _ACTION_ICON_MAP.get(
            self.action.kind, ("sparkles", "#2563EB", "#DBEAFE")
        )
        b_row.addWidget(
            icons.icon_badge(ic_name, fg=ic_fg, bg=ic_bg, box_size=24, icon_size=13, radius=6)
        )

        title = QLabel(self.action.summary)
        title.setTextFormat(Qt.PlainText)
        title.setWordWrap(True)
        title.setStyleSheet(
            "font-weight: 700; font-size: 12px; color: #0F172A; background: transparent; border: none;"
        )
        b_row.addWidget(title, 1)
        root.addWidget(banner)

        # Body form + status + buttons
        body = QVBoxLayout()
        body.setContentsMargins(10, 10, 10, 10)
        body.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignLeft)
        f = self.action.fields

        if self.action.kind == "issue":
            self._add_readonly_row(form, "Student", str(f.get("student_label", "")))
            self._add_readonly_row(form, "Book", str(f.get("book_label", "")))
            self._add_line_row(form, "issue_date", "Issue Date", str(f.get("issue_date", "")), "YYYY-MM-DD")
            self._add_line_row(form, "due_date", "Due Date", str(f.get("due_date", "")), "YYYY-MM-DD")
            self._add_line_row(form, "remarks", "Remarks", str(f.get("remarks", "")), "Optional")
        elif self.action.kind == "return":
            self._add_readonly_row(form, "Student", str(f.get("student_label", "")))
            self._add_readonly_row(form, "Book", str(f.get("book_label", "")))
            due_info = str(f.get("due_date") or "-")
            overdue = int(f.get("overdue_days") or 0)
            if overdue > 0:
                due_info += f" ({overdue}d overdue)"
            self._add_readonly_row(form, "Due Date", due_info)
            self._add_line_row(form, "return_date", "Return Date", str(f.get("return_date", "")), "YYYY-MM-DD")
            self._add_line_row(form, "remarks", "Remarks", str(f.get("remarks", "")), "Optional")
        elif self.action.kind == "add_book":
            self._add_line_row(form, "title", "Title *", str(f.get("title", "")), "Book title")
            self._add_line_row(form, "author", "Author", str(f.get("author", "")), "Optional")
            self._add_line_row(form, "category", "Category", str(f.get("category", "")), "Optional")
            qty = QSpinBox()
            qty.setRange(0, 1000000)
            try:
                q_val = max(0, min(1_000_000, int(f.get("total_quantity", 1))))
            except (ValueError, TypeError):
                q_val = 1
            qty.setValue(q_val)
            qty.setStyleSheet("padding: 4px 8px; font-size: 12px; min-height: 20px; border-radius: 7px;")
            form.addRow(self._label_widget("Qty *"), qty)
            self.field_widgets["total_quantity"] = qty
            price = QDoubleSpinBox()
            price.setRange(0.0, 999999.99)
            price.setDecimals(2)
            price.setPrefix("₹ ")
            try:
                p_val = float(f.get("price", 0.0))
                if not math.isfinite(p_val):
                    p_val = 0.0
                price.setValue(max(0.0, min(999999.99, p_val)))
            except (ValueError, TypeError):
                price.setValue(0.0)
            price.setStyleSheet("padding: 4px 8px; font-size: 12px; min-height: 20px; border-radius: 7px;")
            form.addRow(self._label_widget("Price"), price)
            self.field_widgets["price"] = price
            self._add_line_row(form, "stock_no", "Stock No", str(f.get("stock_no", "")), "Optional")
        elif self.action.kind == "add_student":
            self._add_line_row(form, "student_code", "Student ID *", str(f.get("student_code", "")), "e.g. STU021")
            self._add_line_row(form, "name", "Name *", str(f.get("name", "")), "Student name")
            self._add_line_row(form, "class_name", "Class", str(f.get("class_name", "")), "e.g. 10")
            self._add_line_row(form, "division", "Division", str(f.get("division", "")), "e.g. A")

        body.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(
            "background: #F1F5F9; color: #64748B; border-radius: 6px; "
            "padding: 6px 8px; font-size: 11px; font-weight: 600;"
        )
        self.status_label.setVisible(False)
        body.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.addStretch()
        self.cancel_btn = theme.make_button("Cancel", "secondary")
        self.cancel_btn.setStyleSheet("padding: 5px 12px; font-size: 12px; min-height: 18px;")
        self.cancel_btn.clicked.connect(self._handle_cancel)
        self.confirm_btn = theme.make_button("Confirm", "primary", icon_name="check", icon_size=13)
        self.confirm_btn.setStyleSheet("padding: 5px 12px; font-size: 12px; min-height: 18px;")
        self.confirm_btn.clicked.connect(self._handle_confirm)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.confirm_btn)
        body.addLayout(btn_row)

        root.addLayout(body)

    @staticmethod
    def _label_widget(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #475569; font-size: 11.5px; font-weight: 600; background: transparent;")
        return lbl

    def _add_readonly_row(self, form: QFormLayout, label: str, value: str):
        val = QLabel(value or "-")
        val.setTextFormat(Qt.PlainText)
        val.setWordWrap(True)
        val.setStyleSheet("color: #0F172A; font-size: 12px; font-weight: 500; background: transparent;")
        form.addRow(self._label_widget(label), val)

    def _add_line_row(
        self,
        form: QFormLayout,
        key: str,
        label: str,
        value: str,
        placeholder: str = "",
    ):
        edit = QLineEdit(value)
        if placeholder:
            edit.setPlaceholderText(placeholder)
        edit.setStyleSheet(
            "padding: 4px 8px; font-size: 12px; min-height: 20px; border-radius: 7px;"
        )
        form.addRow(self._label_widget(label), edit)
        self.field_widgets[key] = edit

    def collect_action(self) -> PendingAction:
        updated_fields = dict(self.action.fields)
        for key, widget in self.field_widgets.items():
            if isinstance(widget, QLineEdit):
                updated_fields[key] = widget.text().strip()
            elif isinstance(widget, QSpinBox):
                updated_fields[key] = widget.value()
            elif isinstance(widget, QDoubleSpinBox):
                updated_fields[key] = widget.value()
        return PendingAction(
            kind=self.action.kind,
            summary=self.action.summary,
            fields=updated_fields,
        )

    def _set_disabled_state(self):
        self.confirm_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        for widget in self.field_widgets.values():
            widget.setEnabled(False)

    def _handle_cancel(self):
        self._set_disabled_state()
        self.status_label.setText("Cancelled — no changes made.")
        self.status_label.setStyleSheet(
            "background: #F1F5F9; color: #64748B; border-radius: 6px; "
            "padding: 6px 8px; font-size: 11px; font-weight: 600;"
        )
        self.status_label.setVisible(True)

    def _handle_confirm(self):
        action = self.collect_action()
        result = self._on_confirm(action)
        self.status_label.setText(result.reply)
        self.status_label.setVisible(True)
        if result.ok:
            self.status_label.setStyleSheet(
                "background: #DCFCE7; color: #15803D; border-radius: 6px; "
                "padding: 6px 8px; font-size: 11px; font-weight: 600;"
            )
            self._set_disabled_state()
        else:
            # Keep card editable so the librarian can fix and retry.
            self.status_label.setStyleSheet(
                "background: #FEE2E2; color: #B91C1C; border-radius: 6px; "
                "padding: 6px 8px; font-size: 11px; font-weight: 600;"
            )


class AssistantDrawer(QFrame):
    """Docked 360px right-side panel for the Smart Librarian Assistant."""

    closed = Signal()

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self._context = assistant_service.ConversationContext()
        self._messages: list[QWidget] = []
        self._confirmation_cards: list[_ConfirmationCard] = []
        self._pending_workers: set = set()
        self._query_gen: int = 0

        self.setObjectName("assistantDrawer")
        self.setFixedWidth(360)
        self.setStyleSheet(
            f"""
            QFrame#assistantDrawer {{
                background: {COLORS['surface']};
                border-left: 1px solid {COLORS['border']};
            }}
            """
        )
        self._build_ui()
        self._add_welcome()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QFrame()
        header.setObjectName("assistantHeader")
        header.setStyleSheet(
            "QFrame#assistantHeader { background: #FFFFFF; border: none; border-bottom: 1px solid #F1F5F9; }"
        )
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(14, 13, 12, 12)
        h_layout.setSpacing(10)

        h_layout.addWidget(
            icons.icon_badge("sparkles", fg="#2563EB", bg="#EFF6FF", box_size=32, icon_size=16, radius=9)
        )

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Library Assistant")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #0F172A; background: transparent;")
        title_col.addWidget(title)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        self.mode_badge = QLabel("● Offline · NLU")
        self.mode_badge.setStyleSheet(
            "background: #DCFCE7; color: #15803D; border-radius: 8px; "
            "padding: 1px 7px; font-size: 10px; font-weight: 700;"
        )
        badge_row.addWidget(self.mode_badge)
        badge_row.addStretch()
        title_col.addLayout(badge_row)
        self.refresh_mode_badge()
        h_layout.addLayout(title_col, 1)

        clear_btn = QPushButton("Clear")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setStyleSheet(
            """
            QPushButton {
                background: transparent; color: #64748B; border: none;
                border-radius: 6px; padding: 4px 8px; font-size: 11px; font-weight: 600;
                min-height: 18px;
            }
            QPushButton:hover { background: #F1F5F9; color: #0F172A; }
            """
        )
        clear_btn.clicked.connect(self.clear_chat)
        h_layout.addWidget(clear_btn)

        close_btn = QPushButton()
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(28, 28)
        close_btn.setIcon(icons.svg_icon("x", "#64748B", 15))
        close_btn.setIconSize(QSize(15, 15))
        close_btn.setToolTip("Close Assistant (Esc)")
        close_btn.setStyleSheet(
            """
            QPushButton {
                background: transparent; border: none; border-radius: 7px;
                padding: 0; min-height: 0;
            }
            QPushButton:hover { background: #F1F5F9; }
            """
        )
        close_btn.clicked.connect(self._close_drawer)
        h_layout.addWidget(close_btn)
        root.addWidget(header)

        # Quick-prompt strip
        chips_wrap = QFrame()
        chips_wrap.setObjectName("assistantQuickStrip")
        chips_wrap.setStyleSheet(
            f"QFrame#assistantQuickStrip {{ background: #F8FAFC; border: none; border-bottom: 1px solid {COLORS['border']}; }}"
        )
        chips_v = QVBoxLayout(chips_wrap)
        chips_v.setContentsMargins(12, 9, 12, 10)
        chips_v.setSpacing(6)

        qp_lbl = QLabel("QUICK PROMPTS")
        qp_lbl.setStyleSheet(
            "color: #94A3B8; font-size: 9.5px; font-weight: 700; "
            "letter-spacing: 0.6px; background: transparent;"
        )
        chips_v.addWidget(qp_lbl)

        for row_slice in (_QUICK_PROMPTS[:3], _QUICK_PROMPTS[3:]):
            row = QHBoxLayout()
            row.setSpacing(6)
            for label, prompt in row_slice:
                chip = QPushButton(label)
                chip.setCursor(Qt.PointingHandCursor)
                chip.setStyleSheet(
                    """
                    QPushButton {
                        background: #FFFFFF; color: #334155; border: 1px solid #E2E8F0;
                        border-radius: 12px; padding: 4px 9px; font-size: 11px; font-weight: 600;
                        min-height: 16px;
                    }
                    QPushButton:hover {
                        background: #EFF6FF; color: #1D4ED8; border-color: #93C5FD;
                    }
                    """
                )
                chip.clicked.connect(lambda _=False, p=prompt: self.submit_query(p))
                row.addWidget(chip)
            row.addStretch()
            chips_v.addLayout(row)
        root.addWidget(chips_wrap)

        # Scrollable chat thread
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"QScrollArea {{ background: {COLORS['background']}; border: none; }}")
        self.thread_widget = QWidget()
        self.thread_widget.setObjectName("assistantThread")
        self.thread_widget.setStyleSheet(f"#assistantThread {{ background: {COLORS['background']}; }}")
        self.thread_layout = QVBoxLayout(self.thread_widget)
        self.thread_layout.setContentsMargins(12, 12, 12, 12)
        self.thread_layout.setSpacing(10)
        self.thread_layout.addStretch()
        self.scroll.setWidget(self.thread_widget)
        root.addWidget(self.scroll, 1)

        # Unified bottom composer
        footer = QFrame()
        footer.setObjectName("assistantFooter")
        footer.setStyleSheet(
            f"QFrame#assistantFooter {{ background: #FFFFFF; border: none; border-top: 1px solid {COLORS['border']}; }}"
        )
        f_v = QVBoxLayout(footer)
        f_v.setContentsMargins(12, 10, 12, 9)
        f_v.setSpacing(5)

        composer = QFrame()
        composer.setObjectName("assistantComposer")
        composer.setStyleSheet(
            """
            QFrame#assistantComposer {
                background: #F8FAFC;
                border: 1px solid #D1D5DB;
                border-radius: 10px;
            }
            """
        )
        c_row = QHBoxLayout(composer)
        c_row.setContentsMargins(10, 4, 5, 4)
        c_row.setSpacing(6)

        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("Ask or type a command...")
        self.input_box.setStyleSheet(
            """
            QLineEdit {
                background: transparent;
                border: none;
                padding: 4px 2px;
                font-size: 12.5px;
                color: #0F172A;
                min-height: 22px;
            }
            QLineEdit:focus { border: none; }
            """
        )
        self.input_box.returnPressed.connect(self._on_send_clicked)
        c_row.addWidget(self.input_box, 1)

        self.send_btn = QPushButton()
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedSize(30, 30)
        self.send_btn.setIcon(icons.svg_icon("send", "#FFFFFF", 14))
        self.send_btn.setIconSize(QSize(14, 14))
        self.send_btn.setToolTip("Send message")
        self.send_btn.setStyleSheet(
            """
            QPushButton {
                background: #2563EB; border: none; border-radius: 8px;
                padding: 0; min-height: 0;
            }
            QPushButton:hover { background: #1D4ED8; }
            QPushButton:disabled { background: #93C5FD; }
            """
        )
        self.send_btn.clicked.connect(self._on_send_clicked)
        c_row.addWidget(self.send_btn)
        f_v.addWidget(composer)

        hint = QLabel("Press Enter to send  ·  Esc to close")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color: #94A3B8; font-size: 10px; background: transparent;")
        f_v.addWidget(hint)
        root.addWidget(footer)

    # -- Public API ---------------------------------------------------------
    def refresh_mode_badge(self) -> None:
        cfg = local_llm_service.get_ai_config()
        if cfg["ai_mode"] == "ollama" and cfg["ollama_model"]:
            model_short = cfg["ollama_model"][:16]
            self.mode_badge.setText(f"● AI · {model_short}")
            self.mode_badge.setStyleSheet(
                "background: #DBEAFE; color: #1D4ED8; border-radius: 8px; "
                "padding: 1px 7px; font-size: 10px; font-weight: 700;"
            )
        else:
            self.mode_badge.setText("● Offline · NLU")
            self.mode_badge.setStyleSheet(
                "background: #DCFCE7; color: #15803D; border-radius: 8px; "
                "padding: 1px 7px; font-size: 10px; font-weight: 700;"
            )

    def focus_input(self) -> None:
        self.input_box.setFocus()

    def clear_chat(self) -> None:
        self._query_gen += 1
        for widget in self._messages:
            if _is_valid(widget):
                self.thread_layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        self._messages.clear()
        self._confirmation_cards.clear()
        self._context.reset()
        self.input_box.setEnabled(True)
        self.send_btn.setEnabled(True)
        self._add_welcome()

    def submit_query(self, text: str) -> None:
        if self._pending_workers:
            return
        query = (text or "").strip()
        if not query:
            return
        self.input_box.clear()
        self._add_user_bubble(query)

        if not local_llm_service.is_local_ai_enabled():
            try:
                response = assistant_service.handle_query(query, context=self._context)
            except (ServiceError, database.DatabaseError) as exc:
                response = AssistantResponse(
                    reply=f"Sorry, I could not complete that: {exc}", ok=False
                )
            self._add_assistant_bubble(response)
            return

        # Non-blocking Local AI (Ollama) query with automatic offline fallback.
        gen = self._query_gen
        self.input_box.setEnabled(False)
        self.send_btn.setEnabled(False)
        thinking = self._build_thinking_pill()
        self._append_widget(thinking)

        worker = Worker(local_llm_service.ask_with_fallback, query, self._context)
        self._pending_workers.add(worker)

        def _finish(result):
            self._pending_workers.discard(worker)
            if not _is_valid(self) or gen != self._query_gen:
                return
            self._remove_widget(thinking)
            self.input_box.setEnabled(True)
            self.send_btn.setEnabled(True)
            response, source = result
            if source == "offline":
                self.mode_badge.setText("● Offline fallback")
                self.mode_badge.setStyleSheet(
                    "background: #FEF3C7; color: #B45309; border-radius: 8px; "
                    "padding: 1px 7px; font-size: 10px; font-weight: 700;"
                )
            else:
                self.refresh_mode_badge()
            self._add_assistant_bubble(response)

        def _error(_msg):
            self._pending_workers.discard(worker)
            if not _is_valid(self) or gen != self._query_gen:
                return
            self._remove_widget(thinking)
            self.input_box.setEnabled(True)
            self.send_btn.setEnabled(True)
            try:
                resp = assistant_service.handle_query(query, context=self._context)
            except (ServiceError, database.DatabaseError) as exc:
                resp = AssistantResponse(
                    reply=f"Sorry, I could not complete that: {exc}", ok=False
                )
            self._add_assistant_bubble(resp)

        worker.signals.finished.connect(_finish)
        worker.signals.error.connect(_error)
        QThreadPool.globalInstance().start(worker)

    def _build_thinking_pill(self) -> QFrame:
        pill = QFrame()
        pill.setObjectName("thinkingPill")
        pill.setStyleSheet(
            "QFrame#thinkingPill { background: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 10px; }"
        )
        row = QHBoxLayout(pill)
        row.setContentsMargins(10, 7, 12, 7)
        row.setSpacing(7)
        ic = QLabel()
        ic.setPixmap(icons.svg_pixmap("sparkles", "#2563EB", 13))
        row.addWidget(ic)
        lbl = QLabel("Thinking with local AI...")
        lbl.setStyleSheet(
            "color: #1D4ED8; font-size: 12px; font-weight: 500; font-style: italic; background: transparent;"
        )
        row.addWidget(lbl)
        row.addStretch()
        return pill

    def _remove_widget(self, widget: QWidget) -> None:
        self._messages = [w for w in self._messages if w is not widget and _is_valid(w)]
        if not _is_valid(widget):
            return
        self.thread_layout.removeWidget(widget)
        widget.deleteLater()

    def message_count(self) -> int:
        return len(self._messages)

    def last_confirmation_card(self) -> _ConfirmationCard | None:
        return self._confirmation_cards[-1] if self._confirmation_cards else None

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._close_drawer()
            event.accept()
            return
        super().keyPressEvent(event)

    # -- Internal helpers ---------------------------------------------------
    def _close_drawer(self):
        self.hide()
        self.closed.emit()

    def _on_send_clicked(self):
        self.submit_query(self.input_box.text())

    def _append_widget(self, widget: QWidget):
        insert_pos = max(0, self.thread_layout.count() - 1)
        self.thread_layout.insertWidget(insert_pos, widget)
        self._messages.append(widget)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _add_welcome(self):
        card = QFrame()
        card.setObjectName("assistantBubble")
        card.setStyleSheet(
            f"""
            QFrame#assistantBubble {{
                background: {COLORS['surface']};
                border: 1px solid {COLORS['border']};
                border-radius: 12px;
            }}
            """
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(
            icons.icon_badge("sparkles", fg="#2563EB", bg="#EFF6FF", box_size=26, icon_size=14, radius=7)
        )
        title = QLabel("Hi! Ready to help")
        title.setStyleSheet("color: #0F172A; font-size: 13px; font-weight: 700; background: transparent;")
        head.addWidget(title)
        head.addStretch()
        v.addLayout(head)

        sub = QLabel("Ask in English or Manglish, or tap an example:")
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #64748B; font-size: 12px; background: transparent;")
        v.addWidget(sub)

        for example in _WELCOME_EXAMPLES:
            btn = QPushButton(f"  {example}")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIcon(icons.svg_icon("chevron_right", "#94A3B8", 13))
            btn.setIconSize(QSize(13, 13))
            btn.setStyleSheet(
                """
                QPushButton {
                    text-align: left;
                    background: #F8FAFC;
                    color: #334155;
                    border: 1px solid #E2E8F0;
                    border-radius: 8px;
                    padding: 6px 10px;
                    font-size: 11.5px;
                    font-weight: 500;
                    min-height: 18px;
                }
                QPushButton:hover {
                    background: #EFF6FF;
                    color: #1D4ED8;
                    border-color: #BFDBFE;
                }
                """
            )
            btn.clicked.connect(lambda _=False, q=example: self.submit_query(q))
            v.addWidget(btn)

        self._append_widget(card)

    def _add_user_bubble(self, text: str):
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(42, 0, 0, 0)
        layout.addStretch()

        bubble = QLabel(text)
        bubble.setTextFormat(Qt.PlainText)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setStyleSheet(
            f"""
            background: {COLORS['primary']};
            color: #FFFFFF;
            border-radius: 12px;
            padding: 8px 12px;
            font-size: 12.5px;
            font-weight: 500;
            """
        )
        layout.addWidget(bubble)
        self._append_widget(row)

    def _add_assistant_bubble(self, response: AssistantResponse):
        card = QFrame()
        card.setObjectName("assistantBubble")
        card.setStyleSheet(
            f"""
            QFrame#assistantBubble {{
                background: {COLORS['surface']};
                border: 1px solid {COLORS['border']};
                border-radius: 12px;
            }}
            """
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 11)
        layout.setSpacing(8)

        # Micro header
        micro = QHBoxLayout()
        micro.setSpacing(5)
        ic = QLabel()
        ic.setPixmap(icons.svg_pixmap("sparkles", "#2563EB", 12))
        ic.setStyleSheet("background: transparent;")
        micro.addWidget(ic)
        name = QLabel("Assistant")
        name.setStyleSheet("color: #64748B; font-size: 10.5px; font-weight: 700; background: transparent;")
        micro.addWidget(name)
        micro.addStretch()
        layout.addLayout(micro)

        text_lbl = QLabel(response.reply)
        text_lbl.setTextFormat(Qt.PlainText)
        text_lbl.setWordWrap(True)
        text_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text_lbl.setStyleSheet("color: #0F172A; font-size: 12.5px; background: transparent;")
        layout.addWidget(text_lbl)

        # Compact inline preview table (capped at 15 rows).
        if response.rows and response.columns and response.row_keys:
            layout.addWidget(self._build_preview_table(response))

        # Ready-to-copy notice block.
        if response.copy_text:
            layout.addWidget(self._build_copy_block(response.copy_text))

        # Disambiguation choice buttons.
        if response.choices:
            choices_wrap = QVBoxLayout()
            choices_wrap.setSpacing(5)
            for choice in response.choices:
                btn = QPushButton(choice.label)
                btn.setCursor(Qt.PointingHandCursor)
                btn.setStyleSheet(
                    """
                    QPushButton {
                        text-align: left;
                        background: #FFFFFF;
                        color: #1E293B;
                        border: 1px solid #E2E8F0;
                        border-radius: 8px;
                        padding: 6px 10px;
                        font-size: 11.5px;
                        font-weight: 600;
                        min-height: 18px;
                    }
                    QPushButton:hover {
                        background: #EFF6FF;
                        color: #1D4ED8;
                        border-color: #93C5FD;
                    }
                    """
                )
                btn.clicked.connect(lambda _=False, c=choice: self._on_choice_clicked(c))
                choices_wrap.addWidget(btn)
            layout.addLayout(choices_wrap)

        # Inline confirmation card for PendingAction.
        if response.pending_action is not None:
            confirm_card = _ConfirmationCard(
                response.pending_action,
                on_confirm=self._execute_pending_action,
            )
            self._confirmation_cards.append(confirm_card)
            layout.addWidget(confirm_card)

        # Footer action buttons (Export to Excel / Open Page).
        if response.export_rows or response.nav_target:
            footer = QHBoxLayout()
            footer.setSpacing(6)
            if response.export_rows and response.export_columns:
                exp_btn = theme.make_button(
                    "Export Excel", "secondary", icon_name="download", icon_size=13
                )
                exp_btn.setStyleSheet("padding: 4px 10px; font-size: 11px; min-height: 18px;")
                exp_btn.clicked.connect(lambda _=False, r=response: self._export_response(r))
                footer.addWidget(exp_btn)
            if response.nav_target:
                page_idx, label = response.nav_target
                nav_btn = theme.make_button(
                    label, "secondary", icon_name="arrow_right", icon_size=13
                )
                nav_btn.setStyleSheet("padding: 4px 10px; font-size: 11px; min-height: 18px;")
                nav_btn.clicked.connect(lambda _=False, idx=page_idx: self._navigate(idx))
                footer.addWidget(nav_btn)
            footer.addStretch()
            layout.addLayout(footer)

        # Follow-up suggestion pills.
        if response.suggestions:
            sug_row = QHBoxLayout()
            sug_row.setSpacing(5)
            for sug in response.suggestions[:4]:
                pill = QPushButton(sug.label)
                pill.setCursor(Qt.PointingHandCursor)
                pill.setStyleSheet(
                    """
                    QPushButton {
                        background: #F8FAFC; color: #475569; border: 1px solid #E2E8F0;
                        border-radius: 10px; padding: 3px 8px; font-size: 10.5px; font-weight: 600;
                        min-height: 14px;
                    }
                    QPushButton:hover {
                        background: #EFF6FF; color: #1D4ED8; border-color: #93C5FD;
                    }
                    """
                )
                pill.clicked.connect(lambda _=False, s=sug: self._on_choice_clicked(s))
                sug_row.addWidget(pill)
            sug_row.addStretch()
            layout.addLayout(sug_row)

        self._append_widget(card)

    def _build_preview_table(self, response: AssistantResponse) -> QFrame:
        shown = response.rows[:assistant_service.MAX_PREVIEW_ROWS]
        wrap = QFrame()
        wrap.setObjectName("previewTableWrap")
        wrap.setStyleSheet(
            f"QFrame#previewTableWrap {{ background: #FFFFFF; border: 1px solid {COLORS['border']}; border-radius: 8px; }}"
        )
        wv = QVBoxLayout(wrap)
        wv.setContentsMargins(1, 1, 1, 1)

        table = QTableWidget(len(shown), len(response.columns))
        table.setHorizontalHeaderLabels([c.upper() for c in response.columns])
        table.setShowGrid(False)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        table.setStyleSheet(
            """
            QTableWidget { font-size: 11px; color: #0F172A; border: none; background: #FFFFFF; }
            QHeaderView::section {
                background: #F8FAFC; color: #64748B; padding: 5px 7px;
                font-size: 9.5px; font-weight: 700; border: none; border-bottom: 1px solid #E5E7EB;
            }
            QTableWidget::item {
                padding: 4px 7px; border: none; border-bottom: 1px solid #F1F5F9;
            }
            """
        )
        for r_idx, row in enumerate(shown):
            table.setRowHeight(r_idx, 28)
            for c_idx, key in enumerate(response.row_keys):
                val = row.get(key)
                table.setItem(r_idx, c_idx, QTableWidgetItem("" if val is None else str(val)))
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        table.setFixedHeight(min(220, 30 + len(shown) * 28))
        wv.addWidget(table)
        return wrap

    def _build_copy_block(self, copy_text: str) -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        edit = QPlainTextEdit(copy_text)
        edit.setReadOnly(True)
        edit.setFixedHeight(130)
        edit.setStyleSheet(
            f"background: #F8FAFC; color: #0F172A; border: 1px solid {COLORS['border']}; "
            "border-radius: 8px; padding: 6px; font-size: 11px;"
        )
        v.addWidget(edit)

        btn = theme.make_button("Copy Notice", "secondary", icon_name="copy", icon_size=13)
        btn.setStyleSheet("padding: 4px 10px; font-size: 11px; min-height: 18px;")

        def _copy():
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(copy_text)
            btn.setText("Copied!")
            btn.setIcon(icons.svg_icon("check", "#15803D", 13))

        btn.clicked.connect(_copy)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn)
        v.addLayout(row)
        return wrap

    def _on_choice_clicked(self, choice: ActionChoice):
        if choice.resolved_action is not None:
            self._add_user_bubble(choice.label)
            self._add_assistant_bubble(
                AssistantResponse(
                    reply="Please confirm:",
                    pending_action=choice.resolved_action,
                )
            )
        elif choice.query_override:
            self.submit_query(choice.query_override)

    def _execute_pending_action(self, action: PendingAction) -> AssistantResponse:
        result = assistant_service.execute_action(action)
        if result.ok and hasattr(self.main_window, "refresh_all"):
            self.main_window.refresh_all()
        return result

    def _export_response(self, response: AssistantResponse):
        title = response.export_title or "Assistant Export"
        slug = (
            "".join(c.lower() if c.isalnum() else "_" for c in title).strip("_")[:60]
            or "assistant_export"
        )
        filename = f"{slug}_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.xlsx"

        def on_ok(path):
            parent = self if self.isVisible() else self.main_window
            theme.show_success(parent, f"Exported successfully.\nFile saved at:\n{path}")

        def on_err(msg):
            parent = self if self.isVisible() else self.main_window
            theme.show_error(parent, msg)

        run_worker(
            self.main_window if isinstance(self.main_window, QWidget) else self,
            excel_service.export_rows,
            on_ok,
            on_err,
            list(response.export_columns),
            list(response.export_rows),
            filename,
            sheet_title=title[:31],
            report_title=title,
        )

    def _navigate(self, index: int):
        if hasattr(self.main_window, "navigate_to_page"):
            self.main_window.navigate_to_page(index)
        elif hasattr(self.main_window, "navigate"):
            self.main_window.navigate(index)
