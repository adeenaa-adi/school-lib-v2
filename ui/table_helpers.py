"""Lightweight model/view table helpers: DictTableModel and painted delegates.

Avoids creating thousands of child QLabel/QPushButton widgets inside tables so
refreshing 500 rows stays under a few milliseconds.
"""

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from app.config import COLORS
from ui.theme import _BADGE_STYLES

_BUTTON_STYLES = {
    "primary": (COLORS["primary"], "#FFFFFF", None),
    "success": (COLORS["secondary"], "#FFFFFF", None),
    "danger": (COLORS["danger"], "#FFFFFF", None),
    "secondary": (COLORS["surface"], COLORS["text_primary"], COLORS["border"]),
}


class DictTableModel(QAbstractTableModel):
    """QAbstractTableModel backed by a list of dicts."""

    def __init__(
        self,
        headers,
        row_fn,
        bg_fn=None,
        fg_fn=None,
        sort_key_fn=None,
        align_center: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._headers = list(headers)
        self._row_fn = row_fn
        self._bg_fn = bg_fn
        self._fg_fn = fg_fn
        self._sort_key_fn = sort_key_fn
        self._align_center = align_center
        self._rows: list = []
        self._sort_col = None
        self._sort_order = Qt.AscendingOrder

    def set_headers(self, headers):
        self.beginResetModel()
        self._headers = list(headers)
        self.endResetModel()

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows)
        if self._sort_col is not None and self._sort_key_fn is not None:
            self._rows.sort(
                key=lambda r: self._sort_key_fn(r, self._sort_col),
                reverse=(self._sort_order == Qt.DescendingOrder),
            )
        self.endResetModel()

    def row_data(self, row: int):
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def rows(self) -> list:
        return self._rows

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if 0 <= section < len(self._headers):
                return self._headers[section]
        return None

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        col = index.column()
        if row < 0 or row >= len(self._rows):
            return None
        record = self._rows[row]

        if role == Qt.DisplayRole:
            values = self._row_fn(record)
            if col < len(values):
                val = values[col]
                return "" if val is None else str(val)
            return ""
        if role == Qt.TextAlignmentRole and self._align_center:
            return int(Qt.AlignCenter)
        if role == Qt.BackgroundRole and self._bg_fn is not None:
            color = self._bg_fn(record, col)
            if color is not None:
                return QBrush(QColor(color))
        if role == Qt.ForegroundRole and self._fg_fn is not None:
            color = self._fg_fn(record, col)
            if color is not None:
                return QBrush(QColor(color))
        return None

    def sort(self, column: int, order=Qt.AscendingOrder):
        if self._sort_key_fn is None:
            return
        self._sort_col = column
        self._sort_order = order
        if not self._rows:
            return
        reverse = order == Qt.DescendingOrder
        self.layoutAboutToBeChanged.emit()
        self._rows.sort(
            key=lambda r: self._sort_key_fn(r, column),
            reverse=reverse,
        )
        self.layoutChanged.emit()


class BadgeDelegate(QStyledItemDelegate):
    """Paints a colored pill badge directly inside a table cell."""

    def paint(self, painter: QPainter, option, index: QModelIndex):
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        else:
            bg_brush = index.data(Qt.BackgroundRole)
            if bg_brush is not None:
                painter.fillRect(option.rect, bg_brush)
        text = str(index.data(Qt.DisplayRole) or "")
        if not text:
            return
        bg, fg = _BADGE_STYLES.get(text, ("#E5E7EB", "#374151"))

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont(option.font)
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)

        fm = painter.fontMetrics()
        pill_w = max(fm.horizontalAdvance(text) + 20, 68)
        pill_h = 26
        x = option.rect.x() + (option.rect.width() - pill_w) // 2
        y = option.rect.y() + (option.rect.height() - pill_h) // 2
        rect = QRect(x, y, pill_w, pill_h)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, 12, 12)
        painter.setPen(QColor(fg))
        painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()


class ActionButtonsDelegate(QStyledItemDelegate):
    """Paints clickable rounded action buttons directly inside a table cell."""

    clicked = Signal(str, int)

    def __init__(self, buttons: list, parent=None, spacing: int = 8, height: int = 34):
        """buttons: list of (action_key, label, kind, width) tuples."""
        super().__init__(parent)
        self._buttons = list(buttons)
        self._spacing = spacing
        self._height = height
        self._pressed = None

    def _button_rects(self, cell_rect: QRect):
        total_w = sum(b[3] for b in self._buttons) + self._spacing * max(len(self._buttons) - 1, 0)
        x = cell_rect.x() + (cell_rect.width() - total_w) // 2
        y = cell_rect.y() + (cell_rect.height() - self._height) // 2
        rects = []
        for key, label, kind, width in self._buttons:
            rects.append((key, label, kind, QRect(x, y, width, self._height)))
            x += width + self._spacing
        return rects

    def paint(self, painter: QPainter, option, index: QModelIndex):
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        else:
            bg_brush = index.data(Qt.BackgroundRole)
            if bg_brush is not None:
                painter.fillRect(option.rect, bg_brush)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)

        for _key, label, kind, rect in self._button_rects(option.rect):
            bg, fg, border = _BUTTON_STYLES.get(kind, _BUTTON_STYLES["secondary"])
            if border:
                painter.setPen(QColor(border))
            else:
                painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor(fg))
            painter.drawText(rect, Qt.AlignCenter, label)
        painter.restore()

    def editorEvent(self, event, model, option, index: QModelIndex) -> bool:
        etype = event.type()
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            self._pressed = None
            for key, _label, _kind, rect in self._button_rects(option.rect):
                if rect.contains(pos):
                    self._pressed = (key, index.row())
                    return True
            return False
        if etype == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            pressed = self._pressed
            self._pressed = None
            if pressed is None:
                return False
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            for key, _label, _kind, rect in self._button_rects(option.rect):
                if rect.contains(pos) and pressed == (key, index.row()):
                    self.clicked.emit(key, index.row())
                    return True
        return False
