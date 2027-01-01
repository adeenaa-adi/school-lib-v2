"""Settings page: school/library config, and backup/restore controls."""

import logging

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import config, database, utils
from services import ServiceError, backup_service, excel_service, local_llm_service
from ui import theme
from ui.workers import run_worker

logger = logging.getLogger(__name__)


class SettingsPage(QWidget):
    """Configuration form plus backup/restore actions."""

    settings_updated = Signal(dict)

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea {{ background: {config.COLORS['background']}; border: none; }}")
        outer.addWidget(scroll)

        container = QWidget()
        container.setStyleSheet(f"background: {config.COLORS['background']};")
        scroll.setWidget(container)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("Settings")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Manage school, library, AI assistant, and backup settings.")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.addWidget(self._settings_card(), 1)
        columns.addWidget(self._backup_card(), 1)
        layout.addLayout(columns)
        layout.addWidget(self._ai_card())
        layout.addStretch()

    def _settings_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 16, 18, 18)
        v.setSpacing(12)

        header = QLabel("General Settings")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        form = QFormLayout()
        form.setSpacing(10)

        self.school_input = QLineEdit()
        self.library_input = QLineEdit()
        self.due_input = QSpinBox()
        self.due_input.setRange(1, 365)
        self.backup_path_input = QLineEdit()
        self.backup_path_input.setReadOnly(True)
        self.backup_browse = QPushButton("Browse")
        self.backup_browse.setFixedWidth(80)
        self.backup_browse.clicked.connect(lambda: self._browse_folder("backup_path_input"))
        self.export_path_input = QLineEdit()
        self.export_path_input.setReadOnly(True)
        self.export_browse = QPushButton("Browse")
        self.export_browse.setFixedWidth(80)
        self.export_browse.clicked.connect(lambda: self._browse_folder("export_path_input"))

        self.auto_backup_checkbox = QCheckBox("Auto-backup database on exit (daily)")
        self.retention_input = QSpinBox()
        self.retention_input.setRange(1, 365)
        self.retention_input.setSuffix(" days")

        form.addRow("School Name", self.school_input)
        form.addRow("Library Name", self.library_input)
        form.addRow("Default Due Days", self.due_input)
        backup_row = QHBoxLayout()
        backup_row.addWidget(self.backup_path_input, 1)
        backup_row.addWidget(self.backup_browse)
        form.addRow("Backup Folder", backup_row)

        export_row = QHBoxLayout()
        export_row.addWidget(self.export_path_input, 1)
        export_row.addWidget(self.export_browse)
        form.addRow("Export Folder", export_row)
        form.addRow("Exit Backup", self.auto_backup_checkbox)
        form.addRow("Keep Auto-Backups", self.retention_input)

        v.addLayout(form)

        save = theme.make_button("Save Settings", "primary")
        save.clicked.connect(self._save_settings)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(save)
        v.addLayout(row)
        return card

    def _backup_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 16, 18, 18)
        v.setSpacing(12)

        header = QLabel("Backup & Restore")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        self.backup_info = QLabel("")
        self.backup_info.setObjectName("hintLabel")
        self.backup_info.setWordWrap(True)
        v.addWidget(self.backup_info)

        backup_btn = theme.make_button("Backup Database", "success")
        backup_btn.clicked.connect(self._backup_database)
        v.addWidget(backup_btn)

        excel_btn = theme.make_button("Export Full Excel Backup", "success")
        excel_btn.clicked.connect(self._export_full_backup)
        v.addWidget(excel_btn)

        restore_btn = theme.make_button("Restore Backup", "danger")
        restore_btn.clicked.connect(self._restore_backup)
        v.addWidget(restore_btn)

        warning = QLabel(
            "Restoring a backup replaces all current data. "
            "A safety backup is created before restoring."
        )
        warning.setObjectName("hintLabel")
        warning.setWordWrap(True)
        v.addWidget(warning)
        v.addStretch()
        return card

    def _ai_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 16, 18, 18)
        v.setSpacing(10)

        header = QLabel("AI Assistant (Optional Local AI via Ollama)")
        header.setObjectName("sectionTitle")
        v.addWidget(header)

        hint = QLabel(
            "Built-in Offline NLU runs in <5 ms on any PC (English + Manglish, 0 MB download). "
            "Optionally enable local Ollama for full conversational tool-calling with automatic offline fallback."
        )
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        v.addWidget(hint)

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
        model_row.addWidget(self.ollama_model_combo, 1)
        self.refresh_models_btn = theme.make_button("Refresh Models", "secondary")
        self.refresh_models_btn.clicked.connect(self._refresh_ollama_models)
        model_row.addWidget(self.refresh_models_btn)

        self.test_ai_btn = theme.make_button("Test Connection", "secondary")
        self.test_ai_btn.clicked.connect(self._test_ollama_connection)
        model_row.addWidget(self.test_ai_btn)

        form.addRow("Assistant Mode", self.ai_mode_combo)
        form.addRow("Ollama URL", self.ollama_url_input)
        form.addRow("Ollama Model", model_row)
        v.addLayout(form)

        self.ai_status_label = QLabel("")
        self.ai_status_label.setObjectName("hintLabel")
        self.ai_status_label.setWordWrap(True)
        v.addWidget(self.ai_status_label)
        return card

    def _refresh_ollama_models(self):
        url = self.ollama_url_input.text().strip() or "http://localhost:11434"
        current = self.ollama_model_combo.currentText().strip()
        try:
            models = local_llm_service.list_models(url)
        except Exception as exc:
            self.ai_status_label.setText(f"Could not fetch models: {exc}")
            self.ai_status_label.setStyleSheet("color: #DC2626; font-size: 12px;")
            return
        if not models:
            self.ai_status_label.setText("Ollama responded, but no models are installed yet.")
            self.ai_status_label.setStyleSheet("color: #92400E; font-size: 12px;")
            return
        self.ollama_model_combo.clear()
        self.ollama_model_combo.addItems(models)
        if current and current in models:
            self.ollama_model_combo.setCurrentText(current)
        self.ai_status_label.setText(f"Found {len(models)} installed model(s).")
        self.ai_status_label.setStyleSheet("color: #166534; font-size: 12px;")

    def _test_ollama_connection(self):
        url = self.ollama_url_input.text().strip() or "http://localhost:11434"
        model = self.ollama_model_combo.currentText().strip()
        ok, msg = local_llm_service.test_connection(url, model)
        self.ai_status_label.setText(msg)
        color = "#166534" if ok else "#DC2626"
        self.ai_status_label.setStyleSheet(f"color: {color}; font-size: 12px;")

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
        self.due_input.setValue(
            utils.get_int_setting("default_due_days", 7, 1, 365)
        )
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
        self.backup_info.setText(backup_text)

    def _save_settings(self):
        auto_backup_val = "1" if self.auto_backup_checkbox.isChecked() else "0"
        retention_val = str(self.retention_input.value())
        ai_mode_val = str(self.ai_mode_combo.currentData() or "offline")
        ollama_url_val = self.ollama_url_input.text().strip() or config.DEFAULT_SETTINGS["ollama_url"]
        ollama_model_val = self.ollama_model_combo.currentText().strip()
        try:
            utils.set_setting("school_name", self.school_input.text().strip())
            utils.set_setting("library_name", self.library_input.text().strip())
            utils.set_setting("default_due_days", self.due_input.value())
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

        run_worker(self.main_window or self, excel_service.export_full_backup, on_ok, on_err)

    def _restore_backup(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Backup Database File", "",
            "Database Files (*.db)"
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
                message += f"\n\nA safety copy of your previous data was saved at:\n{safety}"
            theme.show_success(self, message)

        def on_err(msg):
            theme.show_error(self, msg)

        run_worker(
            self.main_window,
            backup_service.restore_database,
            on_ok,
            on_err,
            backup_path,
        )
