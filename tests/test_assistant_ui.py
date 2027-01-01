"""Offscreen Qt tests for AssistantDrawer and MainWindow integration."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from services import student_service


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


class _FakeMainWindow:
    def __init__(self):
        self.refresh_calls = 0
        self.navigated = []

    def refresh_all(self):
        self.refresh_calls += 1

    def navigate_to_page(self, index: int, search_text: str = None):
        self.navigated.append((index, search_text))


def test_drawer_quick_query_and_welcome(qt_app, fresh_db, sample_book, sample_student):
    from ui.assistant_drawer import AssistantDrawer

    fake_window = _FakeMainWindow()
    drawer = AssistantDrawer(fake_window)
    assert drawer.width() == 360
    drawer.submit_query("summary")
    assert drawer.input_box.text() == ""
    assert drawer.message_count() >= 3  # welcome + user + assistant


def test_drawer_confirmation_card_executes_and_handles_error_retry(
    qt_app, fresh_db, sample_book, sample_student
):
    from ui.assistant_drawer import AssistantDrawer

    fake_window = _FakeMainWindow()
    drawer = AssistantDrawer(fake_window)
    drawer.submit_query("add student STU001 Duplicate Name class 10 A")
    card = drawer.last_confirmation_card()
    assert card is not None

    # Confirming duplicate STU001 fails inline and keeps Confirm enabled for retry.
    card.confirm_btn.click()
    assert card.confirm_btn.isEnabled()
    assert "already exists" in card.status_label.text().lower()

    # Fixing student_code on the card and clicking Confirm succeeds and refreshes MainWindow.
    card.field_widgets["student_code"].setText("STU099")
    card.confirm_btn.click()
    assert not card.confirm_btn.isEnabled()
    assert fake_window.refresh_calls >= 1
    assert student_service.get_students("STU099")


def test_main_window_assistant_toggle_and_navigation(
    qt_app, fresh_db, sample_book, sample_student
):
    from ui.main_window import MainWindow

    win = MainWindow()
    win.show()
    assert not win.assistant_drawer.isVisible()
    assert not win.assistant_btn.isChecked()

    win.toggle_assistant()
    assert win.assistant_drawer.isVisible()
    assert win.assistant_btn.isChecked()

    win.navigate_to_page(1)
    assert win.stack.currentIndex() == 1

    win.toggle_assistant(False)
    assert not win.assistant_drawer.isVisible()
    assert not win.assistant_btn.isChecked()
    win.close()


def test_drawer_preserves_context_across_turns_and_resets_on_clear(
    qt_app, fresh_db, sample_book, sample_student
):
    from ui.assistant_drawer import AssistantDrawer

    fake_window = _FakeMainWindow()
    drawer = AssistantDrawer(fake_window)
    drawer.submit_query("Rahul")
    drawer.submit_query("issue Mathematics to him")
    card = drawer.last_confirmation_card()
    assert card is not None
    assert card.action.kind == "issue"
    assert card.action.fields["student_id"] == sample_student["id"]

    drawer.clear_chat()
    assert drawer._context.last_student is None


def test_drawer_mode_badge_and_settings_ai_persistence(
    qt_app, fresh_db, sample_book, sample_student, monkeypatch
):
    from app import utils
    from ui import theme
    from ui.assistant_drawer import AssistantDrawer
    from ui.settings_page import SettingsPage

    monkeypatch.setattr(theme, "show_success", lambda *a, **kw: None)

    fake_window = _FakeMainWindow()
    drawer = AssistantDrawer(fake_window)
    assert "offline" in drawer.mode_badge.text().lower()

    sp = SettingsPage(fake_window)
    sp.refresh()
    idx = sp.ai_mode_combo.findData("ollama")
    sp.ai_mode_combo.setCurrentIndex(idx)
    sp.ollama_url_input.setText("http://127.0.0.1:11434")
    sp.ollama_model_combo.setCurrentText("qwen2.5:0.5b")
    sp._save_settings()

    assert utils.get_setting("ai_mode") == "ollama"
    assert utils.get_setting("ollama_model") == "qwen2.5:0.5b"

    drawer.refresh_mode_badge()
    assert "qwen2.5:0.5b" in drawer.mode_badge.text()
