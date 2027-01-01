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

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QApplication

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
