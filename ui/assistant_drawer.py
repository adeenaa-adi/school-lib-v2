"""Docked right-side Smart Librarian Assistant drawer."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QThreadPool, QTimer, Signal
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

from app.config import COLORS
from app import database
from services import ServiceError, assistant_service, excel_service, local_llm_service
from services.assistant_service import ActionChoice, AssistantResponse, PendingAction
from ui import theme
from ui.workers import Worker, run_worker

_QUICK_PROMPTS = [
    ("Library Health", "library health"),
    ("Overdue Books", "overdue books"),
    ("Today's Summary", "today summary"),
    ("Low Stock", "low stock books"),
    ("Overdue Notice", "draft overdue notice"),
    ("Add Book", "add book"),
]


class _ConfirmationCard(QFrame):
    """Inline editable confirmation card for a PendingAction."""

    def __init__(self, action: PendingAction, on_confirm, parent=None):
        super().__init__(parent)
        self.action = action
        self._on_confirm = on_confirm
        self.field_widgets: dict[str, QWidget] = {}
        self.setObjectName("assistantConfirmCard")
        self.setStyleSheet(
            f"""
            QFrame#assistantConfirmCard {{
                background: #F8FAFC;
                border: 1px solid {COLORS['border']};
                border-left: 3px solid {COLORS['primary']};
                border-radius: 8px;
            }}
            """
        )
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel(self.action.summary)
        title.setWordWrap(True)
        title.setStyleSheet("font-weight: 700; font-size: 12px; color: #111827;")
        layout.addWidget(title)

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
            qty.setValue(max(0, int(f.get("total_quantity", 1))))
            form.addRow("Qty *", qty)
            self.field_widgets["total_quantity"] = qty
            price = QDoubleSpinBox()
            price.setRange(0.0, 999999.99)
            price.setDecimals(2)
            price.setPrefix("₹ ")
            try:
                price.setValue(max(0.0, float(f.get("price", 0.0))))
            except (ValueError, TypeError):
                price.setValue(0.0)
            form.addRow("Price", price)
            self.field_widgets["price"] = price
            self._add_line_row(form, "stock_no", "Stock No", str(f.get("stock_no", "")), "Optional")
        elif self.action.kind == "add_student":
            self._add_line_row(form, "student_code", "Student ID *", str(f.get("student_code", "")), "e.g. STU021")
            self._add_line_row(form, "name", "Name *", str(f.get("name", "")), "Student name")
            self._add_line_row(form, "class_name", "Class", str(f.get("class_name", "")), "e.g. 10")
            self._add_line_row(form, "division", "Division", str(f.get("division", "")), "e.g. A")

        layout.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("font-size: 11px; color: #6B7280;")
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addStretch()
        self.cancel_btn = theme.make_button("Cancel", "secondary")
        self.cancel_btn.setStyleSheet("padding: 5px 12px; font-size: 12px;")
        self.cancel_btn.clicked.connect(self._handle_cancel)
        self.confirm_btn = theme.make_button("Confirm", "primary")
        self.confirm_btn.setStyleSheet("padding: 5px 12px; font-size: 12px;")
        self.confirm_btn.clicked.connect(self._handle_confirm)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.confirm_btn)
        layout.addLayout(btn_row)

    def _add_readonly_row(self, form: QFormLayout, label: str, value: str):
        val = QLabel(value or "-")
        val.setWordWrap(True)
        val.setStyleSheet("color: #374151; font-size: 12px;")
        form.addRow(label, val)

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
        edit.setStyleSheet("padding: 4px 8px; font-size: 12px; min-height: 18px;")
        form.addRow(label, edit)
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
        self.status_label.setStyleSheet("font-size: 11px; color: #6B7280;")
        self.status_label.setVisible(True)

    def _handle_confirm(self):
        action = self.collect_action()
        result = self._on_confirm(action)
        self.status_label.setText(result.reply)
        self.status_label.setVisible(True)
        if result.ok:
            self.status_label.setStyleSheet("font-size: 11px; color: #166534; font-weight: 600;")
            self._set_disabled_state()
        else:
            # Keep card editable so the librarian can fix and retry.
            self.status_label.setStyleSheet("font-size: 11px; color: #DC2626; font-weight: 600;")


class AssistantDrawer(QFrame):
    """Docked 360px right-side panel for the offline Smart Librarian Assistant."""

    closed = Signal()

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self._context = assistant_service.ConversationContext()
        self._messages: list[QWidget] = []
        self._confirmation_cards: list[_ConfirmationCard] = []
        self._pending_workers: set = set()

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
        header.setStyleSheet(
            f"background: #F8FAFC; border-bottom: 1px solid {COLORS['border']};"
        )
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(12, 10, 10, 10)
        h_layout.setSpacing(6)

        title = QLabel("Library Assistant")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #111827;")
        h_layout.addWidget(title)

        self.mode_badge = QLabel("Offline · NLU")
        self.mode_badge.setStyleSheet(
            "background: #DCFCE7; color: #166534; border-radius: 9px; "
            "padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
        h_layout.addWidget(self.mode_badge)
        self.refresh_mode_badge()
        h_layout.addStretch()

        clear_btn = QPushButton("Clear")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setStyleSheet(
            "background: transparent; color: #6B7280; border: none; "
            "padding: 4px 6px; font-size: 11px; font-weight: 600;"
        )
        clear_btn.clicked.connect(self.clear_chat)
        h_layout.addWidget(clear_btn)

        close_btn = QPushButton("×")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(26, 26)
        close_btn.setStyleSheet(
            "background: transparent; color: #374151; border: none; "
            "font-size: 18px; font-weight: 600; padding: 0;"
        )
        close_btn.clicked.connect(self._close_drawer)
        h_layout.addWidget(close_btn)
        root.addWidget(header)

        # Quick-prompt chips (2 compact rows)
        chips_wrap = QFrame()
        chips_wrap.setStyleSheet(
            f"background: {COLORS['surface']}; border-bottom: 1px solid {COLORS['border']};"
        )
        chips_v = QVBoxLayout(chips_wrap)
        chips_v.setContentsMargins(10, 8, 10, 8)
        chips_v.setSpacing(6)
        for row_slice in (_QUICK_PROMPTS[:3], _QUICK_PROMPTS[3:]):
            row = QHBoxLayout()
            row.setSpacing(6)
            for label, prompt in row_slice:
                chip = QPushButton(label)
                chip.setCursor(Qt.PointingHandCursor)
                chip.setStyleSheet(
                    "background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; "
                    "border-radius: 11px; padding: 4px 8px; font-size: 11px; font-weight: 600;"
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
        self.thread_widget.setStyleSheet(f"background: {COLORS['background']};")
        self.thread_layout = QVBoxLayout(self.thread_widget)
        self.thread_layout.setContentsMargins(10, 10, 10, 10)
        self.thread_layout.setSpacing(10)
        self.thread_layout.addStretch()
        self.scroll.setWidget(self.thread_widget)
        root.addWidget(self.scroll, 1)

        # Input bar
        input_wrap = QFrame()
        input_wrap.setStyleSheet(
            f"background: {COLORS['surface']}; border-top: 1px solid {COLORS['border']};"
        )
        i_layout = QHBoxLayout(input_wrap)
        i_layout.setContentsMargins(10, 8, 10, 8)
        i_layout.setSpacing(6)

        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("Ask or type a command (e.g. overdue, issue...)")
        self.input_box.returnPressed.connect(self._on_send_clicked)
        i_layout.addWidget(self.input_box, 1)

        self.send_btn = theme.make_button("Send", "primary")
        self.send_btn.setStyleSheet("padding: 7px 14px; font-size: 12px;")
        self.send_btn.clicked.connect(self._on_send_clicked)
        i_layout.addWidget(self.send_btn)
        root.addWidget(input_wrap)

    # -- Public API ---------------------------------------------------------
    def refresh_mode_badge(self) -> None:
        cfg = local_llm_service.get_ai_config()
        if cfg["ai_mode"] == "ollama" and cfg["ollama_model"]:
            model_short = cfg["ollama_model"][:16]
            self.mode_badge.setText(f"AI · {model_short}")
            self.mode_badge.setStyleSheet(
                "background: #DBEAFE; color: #1E40AF; border-radius: 9px; "
                "padding: 2px 7px; font-size: 10px; font-weight: 700;"
            )
        else:
            self.mode_badge.setText("Offline · NLU")
            self.mode_badge.setStyleSheet(
                "background: #DCFCE7; color: #166534; border-radius: 9px; "
                "padding: 2px 7px; font-size: 10px; font-weight: 700;"
            )

    def focus_input(self) -> None:
        self.input_box.setFocus()

    def clear_chat(self) -> None:
        for widget in self._messages:
            self.thread_layout.removeWidget(widget)
            widget.deleteLater()
        self._messages.clear()
        self._confirmation_cards.clear()
        self._context.reset()
        self._add_welcome()

    def submit_query(self, text: str) -> None:
        query = (text or "").strip()
        if not query:
            return
        self.input_box.clear()
        self._add_user_bubble(query)

        if not local_llm_service.is_local_ai_enabled():
            try:
                response = assistant_service.handle_query(query, context=self._context)
            except (ServiceError, database.DatabaseError) as exc:
                response = AssistantResponse(reply=f"Sorry, I could not complete that: {exc}", ok=False)
            self._add_assistant_bubble(response)
            return

        # Non-blocking Local AI (Ollama) query with automatic offline fallback.
        self.input_box.setEnabled(False)
        self.send_btn.setEnabled(False)
        thinking = QLabel("Thinking with local AI...")
        thinking.setStyleSheet(
            "background: #EFF6FF; color: #1E40AF; border: 1px solid #BFDBFE; "
            "border-radius: 10px; padding: 8px 11px; font-size: 12px; font-style: italic;"
        )
        self._append_widget(thinking)

        worker = Worker(local_llm_service.ask_with_fallback, query, self._context)
        self._pending_workers.add(worker)

        def _finish(result):
            self._pending_workers.discard(worker)
            self._remove_widget(thinking)
            self.input_box.setEnabled(True)
            self.send_btn.setEnabled(True)
            response, source = result
            if source == "offline":
                self.mode_badge.setText("Offline fallback")
                self.mode_badge.setStyleSheet(
                    "background: #FEF3C7; color: #92400E; border-radius: 9px; "
                    "padding: 2px 7px; font-size: 10px; font-weight: 700;"
                )
            else:
                self.refresh_mode_badge()
            self._add_assistant_bubble(response)

        def _error(msg):
            self._pending_workers.discard(worker)
            self._remove_widget(thinking)
            self.input_box.setEnabled(True)
            self.send_btn.setEnabled(True)
            try:
                resp = assistant_service.handle_query(query, context=self._context)
            except (ServiceError, database.DatabaseError) as exc:
                resp = AssistantResponse(reply=f"Sorry, I could not complete that: {exc}", ok=False)
            self._add_assistant_bubble(resp)

        worker.signals.finished.connect(_finish)
        worker.signals.error.connect(_error)
        QThreadPool.globalInstance().start(worker)

    def _remove_widget(self, widget: QWidget) -> None:
        if widget in self._messages:
            self._messages.remove(widget)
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
        self._add_assistant_bubble(
            AssistantResponse(
                reply=(
                    "Hi! I'm your offline library assistant. Try:\n"
                    "• overdue books class 10\n"
                    "• issue Mathematics to STU001\n"
                    "• return STU001 book\n"
                    "• add book / add student"
                )
            )
        )

    def _add_user_bubble(self, text: str):
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(36, 0, 0, 0)
        layout.addStretch()

        bubble = QLabel(text)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setStyleSheet(
            f"background: {COLORS['primary']}; color: #FFFFFF; "
            "border-radius: 10px; padding: 8px 11px; font-size: 12px;"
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
                border-radius: 10px;
            }}
            """
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 9, 10, 9)
        layout.setSpacing(8)

        text_lbl = QLabel(response.reply)
        text_lbl.setWordWrap(True)
        text_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text_lbl.setStyleSheet("color: #111827; font-size: 12px;")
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
                    "text-align: left; background: #EFF6FF; color: #1E40AF; "
                    "border: 1px solid #BFDBFE; border-radius: 6px; "
                    "padding: 6px 8px; font-size: 11px; font-weight: 600;"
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
                exp_btn = QPushButton("Export Excel")
                exp_btn.setCursor(Qt.PointingHandCursor)
                exp_btn.setStyleSheet(
                    "background: #DCFCE7; color: #166534; border: 1px solid #BBF7D0; "
                    "border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
                )
                exp_btn.clicked.connect(lambda _=False, r=response: self._export_response(r))
                footer.addWidget(exp_btn)
            if response.nav_target:
                page_idx, label = response.nav_target
                nav_btn = QPushButton(label)
                nav_btn.setCursor(Qt.PointingHandCursor)
                nav_btn.setStyleSheet(
                    "background: #F3F4F6; color: #111827; border: 1px solid #D1D5DB; "
                    "border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
                )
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
                    "background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; "
                    "border-radius: 10px; padding: 3px 8px; font-size: 10px; font-weight: 600;"
                )
                pill.clicked.connect(lambda _=False, s=sug: self._on_choice_clicked(s))
                sug_row.addWidget(pill)
            sug_row.addStretch()
            layout.addLayout(sug_row)

        self._append_widget(card)

    def _build_preview_table(self, response: AssistantResponse) -> QTableWidget:
        shown = response.rows[:assistant_service.MAX_PREVIEW_ROWS]
        table = QTableWidget(len(shown), len(response.columns))
        table.setHorizontalHeaderLabels(response.columns)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionMode(QTableWidget.NoSelection)
        table.setAlternatingRowColors(True)
        table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        table.setStyleSheet("QTableWidget { font-size: 11px; } QHeaderView::section { padding: 4px; font-size: 11px; } QTableWidget::item { padding: 3px 5px; }")
        for r_idx, row in enumerate(shown):
            table.setRowHeight(r_idx, 26)
            for c_idx, key in enumerate(response.row_keys):
                val = row.get(key)
                table.setItem(r_idx, c_idx, QTableWidgetItem("" if val is None else str(val)))
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        table.setFixedHeight(min(220, 32 + len(shown) * 26))
        return table

    def _build_copy_block(self, copy_text: str) -> QWidget:
        wrap = QWidget()
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        edit = QPlainTextEdit(copy_text)
        edit.setReadOnly(True)
        edit.setFixedHeight(130)
        edit.setStyleSheet(
            "background: #F8FAFC; color: #111827; border: 1px solid #E5E7EB; "
            "border-radius: 6px; font-size: 11px;"
        )
        v.addWidget(edit)
        btn = QPushButton("Copy Notice")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "background: #FFFFFF; color: #111827; border: 1px solid #D1D5DB; "
            "border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: 600;"
        )

        def _copy():
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(copy_text)
            btn.setText("Copied!")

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
        slug = "".join(c.lower() if c.isalnum() else "_" for c in title).strip("_")[:60] or "assistant_export"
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
