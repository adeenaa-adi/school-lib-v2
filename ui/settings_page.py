"""Settings page: general config, circulation defaults, backups, and AI assistant."""

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import config, database, utils
from services import ServiceError, backup_service, excel_service, local_llm_service
from ui import icons, theme
from ui.workers import run_progress_worker, run_worker

logger = logging.getLogger(__name__)


class SettingsPage(QWidget):
    """Configuration form plus calm backup/restore and AI assistant cards."""

    settings_updated = Signal(dict)

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._build_ui()

    def _build_ui(self):
        self.setObjectName("settingsPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            f"QScrollArea {{ background: {config.COLORS['background']}; border: none; }}"
        )
        outer.addWidget(scroll)

        container = QWidget()
        container.setObjectName("settingsContainer")
        container.setStyleSheet(f"#settingsContainer {{ background: {config.COLORS['background']}; }}")
        scroll.setWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Settings")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Configure school details, circulation defaults, AI assistant, and database backups."
        )
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        columns = QHBoxLayout()
        columns.setSpacing(18)
        columns.addWidget(self._settings_card(), 56)

        right_col = QVBoxLayout()
        right_col.setSpacing(16)
        right_col.addWidget(self._backup_card())
        right_col.addWidget(self._danger_card())
        right_col.addStretch()
        columns.addLayout(right_col, 44)
        layout.addLayout(columns)

        layout.addWidget(self._ai_card())
        layout.addStretch()

    def _field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("fieldLabel")
        return lbl

    def _settings_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 20, 22, 20)
        v.setSpacing(14)

        head_col = QVBoxLayout()
        head_col.setSpacing(2)
        header = QLabel("General & Circulation Settings")
        header.setObjectName("sectionTitle")
        sub = QLabel("Manage school identity, circulation rules, and local storage paths.")
        sub.setObjectName("hintLabel")
        head_col.addWidget(header)
        head_col.addWidget(sub)
        v.addLayout(head_col)

        # School Name + Library Name side by side
        names_row = QHBoxLayout()
        names_row.setSpacing(14)

        school_box = QVBoxLayout()
        school_box.setSpacing(5)
        school_box.addWidget(self._field_label("School Name"))
        self.school_input = QLineEdit()
        school_box.addWidget(self.school_input)
        names_row.addLayout(school_box, 1)

        lib_box = QVBoxLayout()
        lib_box.setSpacing(5)
        lib_box.addWidget(self._field_label("Library Name"))
        self.library_input = QLineEdit()
        lib_box.addWidget(self.library_input)
        names_row.addLayout(lib_box, 1)
        v.addLayout(names_row)

        # Compact Default Loan Period + Academic Year side by side
        period_row = QHBoxLayout()
        period_row.setSpacing(14)

        due_box = QVBoxLayout()
        due_box.setSpacing(5)
        due_box.addWidget(self._field_label("Default Loan Period"))
        self.due_input = QSpinBox()
        self.due_input.setRange(1, 365)
        self.due_input.setSuffix(" days")
        self.due_input.setFixedWidth(155)
        due_box.addWidget(self.due_input)
        due_hint = QLabel("Applied automatically when issuing books")
        due_hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        due_box.addWidget(due_hint)
        period_row.addLayout(due_box)

        ay_box = QVBoxLayout()
        ay_box.setSpacing(5)
        ay_box.addWidget(self._field_label("Academic Year"))
        self.academic_year_input = QLineEdit()
        self.academic_year_input.setPlaceholderText("e.g. 2026-27")
        self.academic_year_input.setFixedWidth(155)
        ay_box.addWidget(self.academic_year_input)
        ay_hint = QLabel("June–May label used in reports & promotion")
        ay_hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        ay_box.addWidget(ay_hint)
        period_row.addLayout(ay_box)
        period_row.addStretch()
        v.addLayout(period_row)

        # Backup Folder
        bpath_box = QVBoxLayout()
        bpath_box.setSpacing(5)
        bpath_box.addWidget(self._field_label("Backup Folder"))
        backup_row = QHBoxLayout()
        backup_row.setSpacing(8)
        self.backup_path_input = QLineEdit()
        self.backup_path_input.setReadOnly(True)
        self.backup_browse = theme.make_button("Browse...", "secondary", icon_name="folder")
        self.backup_browse.clicked.connect(lambda: self._browse_folder("backup_path_input"))
        backup_row.addWidget(self.backup_path_input, 1)
        backup_row.addWidget(self.backup_browse)
        bpath_box.addLayout(backup_row)
        v.addLayout(bpath_box)

        # Export Folder
        epath_box = QVBoxLayout()
        epath_box.setSpacing(5)
        epath_box.addWidget(self._field_label("Export Folder"))
        export_row = QHBoxLayout()
        export_row.setSpacing(8)
        self.export_path_input = QLineEdit()
        self.export_path_input.setReadOnly(True)
        self.export_browse = theme.make_button("Browse...", "secondary", icon_name="folder")
        self.export_browse.clicked.connect(lambda: self._browse_folder("export_path_input"))
        export_row.addWidget(self.export_path_input, 1)
        export_row.addWidget(self.export_browse)
        epath_box.addLayout(export_row)
        v.addLayout(epath_box)

        # Thin divider + Automatic Exit Backup section
        div = QFrame()
        div.setFrameShape(QFrame.HLine)
        div.setStyleSheet("background: #F1F5F9; max-height: 1px; border: none; margin: 4px 0;")
        v.addWidget(div)

        auto_head = QLabel("Automatic Exit Backup")
        auto_head.setStyleSheet(
            f"color: {config.COLORS['text_primary']}; font-size: 13px; font-weight: 700;"
        )
        v.addWidget(auto_head)

        self.auto_backup_checkbox = theme.ToggleSwitch(
            "Auto-backup database on exit (daily)"
        )
        v.addWidget(self.auto_backup_checkbox)

        ret_box = QVBoxLayout()
        ret_box.setSpacing(5)
        ret_box.addWidget(self._field_label("Keep Auto-Backups"))
        self.retention_input = QSpinBox()
        self.retention_input.setRange(1, 365)
        self.retention_input.setSuffix(" days")
        self.retention_input.setFixedWidth(155)
        ret_box.addWidget(self.retention_input)
        v.addLayout(ret_box)

        v.addStretch()

        save_row = QHBoxLayout()
        save_row.addStretch()
        save = theme.make_button("Save Settings", "primary", icon_name="check")
        save.setMinimumWidth(145)
        save.clicked.connect(self._save_settings)
        save_row.addWidget(save)
        v.addLayout(save_row)
        return card

    def _backup_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(12)

        header = QLabel("Database Backup & Export")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        self.backup_pill = theme.make_pill(
            "● Last backup: Checking...",
            bg="#DCFCE7", fg="#15803D",
        )
        self.backup_info = self.backup_pill.text_label
        pill_row = QHBoxLayout()
        pill_row.addWidget(self.backup_pill)
        pill_row.addStretch()
        v.addLayout(pill_row)

        # Action row 1: Create Manual Backup
        v.addWidget(self._action_subcard(
            "database", "#EFF6FF", "#2563EB",
            "Create Manual Backup",
            "Save a SQLite snapshot to backups folder",
            "Backup Now",
            self._backup_database,
        ))

        # Action row 2: Export Full Excel Workbook
        v.addWidget(self._action_subcard(
            "spreadsheet", "#ECFDF5", "#16A34A",
            "Export Full Excel Workbook",
            "Books, students, and full issue history (.xlsx)",
            "Export Excel",
            self._export_full_backup,
        ))
        return card

    def _action_subcard(
        self, icon_name: str, icon_bg: str, icon_fg: str,
        title: str, subtitle: str, btn_text: str, callback,
    ) -> QFrame:
        box = QFrame()
        box.setObjectName("subCard")
        row = QHBoxLayout(box)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(12)

        row.addWidget(icons.icon_badge(
            icon_name, fg=icon_fg, bg=icon_bg, box_size=36, icon_size=18, radius=9
        ))

        col = QVBoxLayout()
        col.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(
            f"color: {config.COLORS['text_primary']}; font-size: 13px; font-weight: 600;"
        )
        s_lbl = QLabel(subtitle)
        s_lbl.setStyleSheet("color: #64748B; font-size: 11px;")
        s_lbl.setWordWrap(True)
        col.addWidget(t_lbl)
        col.addWidget(s_lbl)
        row.addLayout(col, 1)

        btn = theme.make_button(btn_text, "secondary")
        btn.setMinimumWidth(104)
        btn.clicked.connect(callback)
        row.addWidget(btn)
        return box

    def _danger_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("dangerCard")
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icons.svg_pixmap("alert_triangle", "#DC2626", 18))
        head.addWidget(ic)
        title = QLabel("Danger Zone — Restore Backup")
        title.setStyleSheet("color: #991B1B; font-size: 14px; font-weight: 700;")
        head.addWidget(title)
        head.addStretch()
        v.addLayout(head)

        warning = QLabel(
            "Restoring a backup replaces all current library records. "
            "An automatic safety snapshot is saved before restoring."
        )
        warning.setStyleSheet("color: #7F1D1D; font-size: 12px;")
        warning.setWordWrap(True)
        v.addWidget(warning)

        btn_row = QHBoxLayout()
        restore_btn = theme.make_button(
            "Restore from Backup File...", "dangerOutline", icon_name="return"
        )
        restore_btn.clicked.connect(self._restore_backup)
        btn_row.addWidget(restore_btn)
        btn_row.addStretch()
        v.addLayout(btn_row)
        return card

    def _ai_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 18, 22, 18)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(icons.icon_badge(
            "sparkles", fg="#2563EB", bg="#EFF6FF", box_size=34, icon_size=17, radius=9
        ))
        col = QVBoxLayout()
        col.setSpacing(1)
        header = QLabel("AI Assistant (Optional Local AI via Ollama)")
        header.setObjectName("sectionTitle")
        hint = QLabel(
            "Built-in Offline NLU runs in <5 ms on any PC (English + Manglish, 0 MB download). "
            "Optionally enable local Ollama for conversational tool-calling with automatic offline fallback."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        col.addWidget(header)
        col.addWidget(hint)
        head.addLayout(col, 1)
        v.addLayout(head)

        form = QFormLayout()
        form.setSpacing(10)

        self.ai_mode_combo = QComboBox()
        self.ai_mode_combo.addItem("Built-in Offline NLU (Fastest)", "offline")
        self.ai_mode_combo.addItem("Hybrid: Local AI (Ollama) + Offline Fallback", "ollama")

        self.ollama_url_input = QLineEdit()
        self.ollama_url_input.setPlaceholderText("http://localhost:11434")

        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.setEditable(True)
        self.ollama_model_combo.addItems(["qwen2.5:1.5b", "qwen2.5:0.5b", "llama3.2:1b", "gemma2:2b"])

        model_row = QHBoxLayout()
        model_row.setSpacing(8)
        model_row.addWidget(self.ollama_model_combo, 1)
        self.refresh_models_btn = theme.make_button("Refresh Models", "secondary")
        self.refresh_models_btn.clicked.connect(self._refresh_ollama_models)
        model_row.addWidget(self.refresh_models_btn)

        self.test_ai_btn = theme.make_button("Test Connection", "secondary")
        self.test_ai_btn.clicked.connect(self._test_ollama_connection)
        model_row.addWidget(self.test_ai_btn)

        form.addRow(self._field_label("Assistant Mode"), self.ai_mode_combo)
        form.addRow(self._field_label("Ollama URL"), self.ollama_url_input)
        form.addRow(self._field_label("Ollama Model"), model_row)
        v.addLayout(form)

        self.ai_status_label = QLabel("")
        self.ai_status_label.setObjectName("hintLabel")
        self.ai_status_label.setWordWrap(True)
        v.addWidget(self.ai_status_label)
        return card

    def _refresh_ollama_models(self):
        url = self.ollama_url_input.text().strip() or "http://localhost:11434"
        current = self.ollama_model_combo.currentText().strip()
        self.ai_status_label.setText("Checking Ollama models...")
        self.ai_status_label.setStyleSheet("color: #64748B; font-size: 12px;")

        def on_ok(models):
            if not models:
                self.ai_status_label.setText("Ollama responded, but no models are installed yet.")
                self.ai_status_label.setStyleSheet("color: #B45309; font-size: 12px;")
                return
            self.ollama_model_combo.clear()
            self.ollama_model_combo.addItems(models)
            if current and current in models:
                self.ollama_model_combo.setCurrentText(current)
            self.ai_status_label.setText(f"Found {len(models)} installed model(s).")
            self.ai_status_label.setStyleSheet("color: #15803D; font-size: 12px;")

        def on_err(msg):
            self.ai_status_label.setText(f"Could not fetch models: {msg}")
            self.ai_status_label.setStyleSheet("color: #DC2626; font-size: 12px;")

        run_worker(self.main_window or self, local_llm_service.list_models, on_ok, on_err, url)

    def _test_ollama_connection(self):
        url = self.ollama_url_input.text().strip() or "http://localhost:11434"
        model = self.ollama_model_combo.currentText().strip()
        self.ai_status_label.setText("Testing Ollama connection...")
        self.ai_status_label.setStyleSheet("color: #64748B; font-size: 12px;")

        def on_ok(result):
            ok, msg = result
            self.ai_status_label.setText(msg)
            color = "#15803D" if ok else "#DC2626"
            self.ai_status_label.setStyleSheet(f"color: {color}; font-size: 12px;")

        def on_err(msg):
            self.ai_status_label.setText(msg)
            self.ai_status_label.setStyleSheet("color: #DC2626; font-size: 12px;")

        run_worker(
            self.main_window or self,
            local_llm_service.test_connection,
            on_ok,
            on_err,
            url,
            model,
        )

    # -- Data --------------------------------------------------------------
    def refresh(self):
        try:
            settings = utils.get_all_settings()
            backup_text = backup_service.last_backup_display()
        except database.DatabaseError as exc:
            theme.show_error(self, f"Unable to load settings: {exc}")
            return
        self.school_input.setText(settings.get("school_name", ""))
        self.library_input.setText(settings.get("library_name", ""))
        self.due_input.setValue(utils.get_int_setting("default_due_days", 7, 1, 365))
        self.academic_year_input.setText(utils.get_academic_year())
        self.backup_path_input.setText(settings.get("backup_path", ""))
        self.export_path_input.setText(settings.get("export_path", ""))
        self.auto_backup_checkbox.setChecked(
            str(settings.get("auto_backup_on_exit", "1")) != "0"
        )
        try:
            retention = int(settings.get("backup_retention_count", 14) or 14)
        except (ValueError, TypeError):
            retention = 14
        self.retention_input.setValue(max(1, min(365, retention)))
        ai_mode = str(settings.get("ai_mode", "offline") or "offline").strip().lower()
        idx = self.ai_mode_combo.findData(ai_mode)
        self.ai_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.ollama_url_input.setText(
            settings.get("ollama_url", config.DEFAULT_SETTINGS["ollama_url"])
        )
        self.ollama_model_combo.setCurrentText(
            settings.get("ollama_model", config.DEFAULT_SETTINGS["ollama_model"])
        )
        self.ai_status_label.setText("")
        display_text = backup_text if backup_text.startswith("●") else f"● {backup_text}"
        self.backup_info.setText(display_text)

    def _save_settings(self):
        auto_backup_val = "1" if self.auto_backup_checkbox.isChecked() else "0"
        retention_val = str(self.retention_input.value())
        academic_year_val = self.academic_year_input.text().strip() or utils.default_academic_year()
        ai_mode_val = str(self.ai_mode_combo.currentData() or "offline")
        ollama_url_val = (
            self.ollama_url_input.text().strip() or config.DEFAULT_SETTINGS["ollama_url"]
        )
        ollama_model_val = self.ollama_model_combo.currentText().strip()
        try:
            utils.set_setting("school_name", self.school_input.text().strip())
            utils.set_setting("library_name", self.library_input.text().strip())
            utils.set_setting("default_due_days", self.due_input.value())
            utils.set_setting("academic_year", academic_year_val)
            utils.set_setting("backup_path", self.backup_path_input.text().strip())
            utils.set_setting("export_path", self.export_path_input.text().strip())
            utils.set_setting("auto_backup_on_exit", auto_backup_val)
            utils.set_setting("backup_retention_count", retention_val)
            utils.set_setting("ai_mode", ai_mode_val)
            utils.set_setting("ollama_url", ollama_url_val)
            utils.set_setting("ollama_model", ollama_model_val)
        except database.DatabaseError as exc:
            theme.show_error(self, f"Unable to save settings: {exc}")
            return
        updated = {
            "school_name": self.school_input.text().strip(),
            "library_name": self.library_input.text().strip(),
            "default_due_days": str(self.due_input.value()),
            "academic_year": academic_year_val,
            "backup_path": self.backup_path_input.text().strip(),
            "export_path": self.export_path_input.text().strip(),
            "auto_backup_on_exit": auto_backup_val,
            "backup_retention_count": retention_val,
            "ai_mode": ai_mode_val,
            "ollama_url": ollama_url_val,
            "ollama_model": ollama_model_val,
        }
        self.settings_updated.emit(updated)
        theme.show_success(self, "Settings saved and applied successfully.")

    def _browse_folder(self, attr: str):
        path = QFileDialog.getExistingDirectory(self, "Select Folder")
        if path:
            getattr(self, attr).setText(path)

    def _backup_database(self):
        def on_ok(path):
            theme.show_success(
                self, f"Backup created successfully.\nFile saved at:\n{path}"
            )
            self.refresh()

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(self.main_window or self, backup_service.backup_database, on_ok, on_err)

    def _export_full_backup(self):
        def on_ok(path):
            theme.show_success(
                self,
                f"Full Excel backup created successfully.\nFile saved at:\n{path}",
            )

        def on_err(msg):
            theme.show_error(self, msg)

        def on_cancel():
            theme.show_info(self, "Excel backup cancelled.", "Cancelled")

        run_progress_worker(
            self.main_window or self,
            "Exporting Full Excel Backup",
            excel_service.export_full_backup,
            on_ok,
            on_err,
            on_cancelled=on_cancel,
        )

    def _restore_backup(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Backup Database File", "", "Database Files (*.db)"
        )
        if not path:
            return
        if not theme.confirm(
            self,
            "Restoring will replace ALL current data. A safety backup will be "
            "created first. Continue?",
            ok_text="Restore",
        ):
            return
        backup_path = path

        def on_ok(safety):
            self.main_window.reload_after_restore()
            message = "Backup restored successfully."
            if safety:
                message += (
                    f"\n\nA safety copy of your previous data was saved at:\n{safety}"
                )
            theme.show_success(self, message)

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(
            self.main_window or self,
            backup_service.restore_database,
            on_ok,
            on_err,
            backup_path,
        )
