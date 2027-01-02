"""Background workers for long operations using QRunnable + QThreadPool.

Usage::

    from ui.workers import run_worker

    def on_done(result):
        theme.show_success(self, f"Exported to {result}")

    def on_error(msg):
        theme.show_error(self, msg)

    run_worker(self, excel_service.export_rows, on_done, on_error,
               columns, rows, filename)
"""

import logging
import threading
import time

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QApplication, QProgressDialog

from services import OperationCancelled

try:
    from shiboken6 import isValid as _is_valid
except ImportError:  # pragma: no cover - fallback
    def _is_valid(obj) -> bool:
        return obj is not None

logger = logging.getLogger(__name__)

# Keep Python references to running QRunnable instances so autoDelete never
# destroys WorkerSignals before queued signals are delivered to the main thread.
_active_workers: set = set()


class WorkerSignals(QObject):
    finished = Signal(object)
    error = Signal(str)
    progress = Signal(int, int, str)
    cancelled = Signal()


class Worker(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            result = self.fn(*self.args, **self.kwargs)
            self.signals.finished.emit(result)
        except Exception as exc:
            logger.exception("Worker failed: %s", exc)
            self.signals.error.emit(str(exc))


def wait_for_workers(timeout_ms: int = -1) -> bool:
    """Block until all active background workers finish."""
    return QThreadPool.globalInstance().waitForDone(timeout_ms)


def run_worker(parent, fn, on_finished, on_error, *args, **kwargs):
    """Run a callable in a background thread.

    Parameters
    ----------
    parent : QWidget
        The widget that owns the operation (for cursor + button control).
    fn : callable
        The function to run in the background.
    on_finished : callable
        Called on the main thread with the return value of fn.
    on_error : callable
        Called on the main thread with the error message string.
    *args, **kwargs
        Passed to fn.
    """
    QApplication.setOverrideCursor(Qt.WaitCursor)
    if _is_valid(parent):
        parent.setEnabled(False)

    worker = Worker(fn, *args, **kwargs)
    _active_workers.add(worker)
    pool = QThreadPool.globalInstance()

    def _cleanup():
        _active_workers.discard(worker)
        QApplication.restoreOverrideCursor()
        if not _is_valid(parent):
            return False
        parent.setEnabled(True)
        return True

    def _done(result):
        if _cleanup():
            on_finished(result)

    def _error(msg):
        if _cleanup():
            on_error(msg)

    worker.signals.finished.connect(_done)
    worker.signals.error.connect(_error)
    pool.start(worker)


class ProgressWorker(QRunnable):
    """Background worker that supports throttled progress updates & cancellation."""

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.cancel_event = threading.Event()
        self.signals = WorkerSignals()
        self._last_emit = 0.0

    def _emit_progress(self, current: int, total: int = 0, message: str = "") -> None:
        now = time.monotonic()
        if now - self._last_emit >= 0.08 or (total > 0 and current >= total):
            self._last_emit = now
            self.signals.progress.emit(int(current), int(total), str(message))

    @Slot()
    def run(self):
        try:
            result = self.fn(
                *self.args,
                progress_cb=self._emit_progress,
                cancel_event=self.cancel_event,
                **self.kwargs,
            )
            self.signals.finished.emit(result)
        except OperationCancelled:
            self.signals.cancelled.emit()
        except Exception as exc:
            logger.exception("ProgressWorker failed: %s", exc)
            self.signals.error.emit(str(exc))


def run_progress_worker(
    parent,
    title: str,
    fn,
    on_finished,
    on_error,
    *args,
    on_cancelled=None,
    **kwargs,
):
    """Run a streaming callable in the background with a cancellable progress dialog."""
    dialog = QProgressDialog(f"{title}...", "Cancel", 0, 0, parent if _is_valid(parent) else None)
    dialog.setWindowTitle(title)
    dialog.setWindowModality(Qt.WindowModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    dialog.setMinimumWidth(380)

    worker = ProgressWorker(fn, *args, **kwargs)
    _active_workers.add(worker)
    pool = QThreadPool.globalInstance()
    finished_flag = {"done": False}

    def _on_cancel():
        if finished_flag["done"]:
            return
        worker.cancel_event.set()
        if _is_valid(dialog):
            dialog.setLabelText("Cancelling...")
            dialog.setCancelButton(None)

    dialog.canceled.connect(_on_cancel)

    def _on_progress(current: int, total: int, message: str):
        if finished_flag["done"] or not _is_valid(dialog):
            return
        if total > 0:
            if dialog.maximum() != total:
                dialog.setRange(0, total)
            dialog.setValue(min(current, total))
        elif dialog.maximum() != 0:
            dialog.setRange(0, 0)
        if message:
            dialog.setLabelText(message)

    def _cleanup():
        finished_flag["done"] = True
        _active_workers.discard(worker)
        if _is_valid(dialog):
            dialog.hide()
            dialog.deleteLater()
        return _is_valid(parent)

    def _done(result):
        if _cleanup() and on_finished is not None:
            on_finished(result)

    def _error(msg: str):
        if _cleanup() and on_error is not None:
            on_error(msg)

    def _cancelled():
        if _cleanup() and on_cancelled is not None:
            on_cancelled()

    worker.signals.progress.connect(_on_progress)
    worker.signals.finished.connect(_done)
    worker.signals.error.connect(_error)
    worker.signals.cancelled.connect(_cancelled)
    dialog.show()
    pool.start(worker)
    return worker, dialog
