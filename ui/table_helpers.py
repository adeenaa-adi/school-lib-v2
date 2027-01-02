"""Lightweight model/view table helpers: DictTableModel and painted delegates.

Avoids creating thousands of child QLabel/QPushButton widgets inside tables so
refreshing 500 rows stays under a few milliseconds.
"""

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from app.config import COLORS
from ui import icons
from ui.theme import _BADGE_STYLES, category_badge_colors

_DIVIDER_COLOR = QColor("#F1F5F9")
_SELECTED_BG = QColor("#EFF6FF")
_ACCENT_BAR = QColor(COLORS["primary"])

_BUTTON_STYLES = {
    "primary": (COLORS["primary"], "#FFFFFF", None, COLORS["primary_hover"]),
    "success": (COLORS["secondary"], "#FFFFFF", None, COLORS["success_hover"]),
    "danger": (COLORS["danger"], "#FFFFFF", None, COLORS["danger_hover"]),
    "secondary": (COLORS["surface"], COLORS["text_primary"], "#D1D5DB", "#F8FAFC"),
    "outline": ("#FFFFFF", "#1E293B", "#D1D5DB", "#F8FAFC"),
    "primary_soft": ("#EFF6FF", "#1D4ED8", "#BFDBFE", "#DBEAFE"),
    "icon_danger": (None, "#64748B", None, "#FEE2E2"),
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
        align_fn=None,
        font_fn=None,
        parent=None,
    ):
        super().__init__(parent)
        self._headers = list(headers)
        self._row_fn = row_fn
        self._bg_fn = bg_fn
        self._fg_fn = fg_fn
        self._sort_key_fn = sort_key_fn
        self._align_center = align_center
        self._align_fn = align_fn
        self._font_fn = font_fn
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
        if role == Qt.TextAlignmentRole:
            if self._align_fn is not None:
                return int(self._align_fn(record, col))
            if self._align_center:
                return int(Qt.AlignCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.BackgroundRole and self._bg_fn is not None:
            color = self._bg_fn(record, col)
            if color is not None:
                return QBrush(QColor(color))
        if role == Qt.ForegroundRole and self._fg_fn is not None:
            color = self._fg_fn(record, col)
            if color is not None:
                return QBrush(QColor(color))
        if role == Qt.FontRole and self._font_fn is not None:
            font = self._font_fn(record, col)
            if font is not None:
                return font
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


class CleanRowDelegate(QStyledItemDelegate):
    """Paints flat borderless rows with subtle bottom dividers and optional left selection bar."""

    def __init__(self, parent=None, show_left_accent: bool = False, pad_x: int = 12):
        super().__init__(parent)
        self._show_left_accent = show_left_accent
        self._pad_x = pad_x

    def _paint_cell_chrome(self, painter: QPainter, option, index: QModelIndex):
        selected = bool(option.state & QStyle.State_Selected)
        if selected:
            painter.fillRect(option.rect, _SELECTED_BG)
        else:
            bg_brush = index.data(Qt.BackgroundRole)
            if bg_brush is not None:
                painter.fillRect(option.rect, bg_brush)
            else:
                painter.fillRect(option.rect, QColor("#FFFFFF"))

        painter.setPen(_DIVIDER_COLOR)
        y = option.rect.bottom()
        painter.drawLine(option.rect.left(), y, option.rect.right(), y)

        if selected and self._show_left_accent and index.column() == 0:
            bar = QRect(option.rect.left(), option.rect.top() + 2, 3, option.rect.height() - 4)
            painter.fillRect(bar, _ACCENT_BAR)

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        self._paint_cell_chrome(painter, option, index)

        text = str(index.data(Qt.DisplayRole) or "")
        if text:
            font = index.data(Qt.FontRole)
            painter.setFont(font if font is not None else option.font)
            selected = bool(option.state & QStyle.State_Selected)
            fg_brush = index.data(Qt.ForegroundRole)
            if selected and self._show_left_accent:
                painter.setPen(QColor("#1D4ED8"))
            elif fg_brush is not None:
                painter.setPen(fg_brush.color())
            else:
                painter.setPen(QColor(COLORS["text_primary"]))

            align_val = index.data(Qt.TextAlignmentRole)
            align = Qt.Alignment(align_val) if align_val is not None else (Qt.AlignLeft | Qt.AlignVCenter)
            text_rect = option.rect.adjusted(self._pad_x, 0, -self._pad_x, 0)
            elided = painter.fontMetrics().elidedText(text, Qt.ElideRight, text_rect.width())
            painter.drawText(text_rect, align, elided)
        painter.restore()


class StockCodeDelegate(CleanRowDelegate):
    """Paints a stock number or student ID inside a crisp neutral pill badge."""

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        self._paint_cell_chrome(painter, option, index)
        text = str(index.data(Qt.DisplayRole) or "")
        if text:
            painter.setRenderHint(QPainter.Antialiasing, True)
            font = QFont(option.font)
            font.setPointSize(9)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)

            fm = painter.fontMetrics()
            pill_w = min(fm.horizontalAdvance(text) + 18, option.rect.width() - 16)
            pill_h = 24
            x = option.rect.x() + self._pad_x
            y = option.rect.y() + (option.rect.height() - pill_h) // 2
            rect = QRect(x, y, max(pill_w, 40), pill_h)

            painter.setPen(QColor("#E2E8F0"))
            painter.setBrush(QColor("#F8FAFC"))
            painter.drawRoundedRect(rect, 6, 6)
            painter.setPen(QColor("#475569"))
            elided = fm.elidedText(text, Qt.ElideRight, rect.width() - 10)
            painter.drawText(rect, Qt.AlignCenter, elided)
        painter.restore()


class CategoryPillDelegate(CleanRowDelegate):
    """Paints book categories as soft pastel rounded pills."""

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        self._paint_cell_chrome(painter, option, index)
        text = str(index.data(Qt.DisplayRole) or "")
        if text:
            bg, fg = category_badge_colors(text)
            painter.setRenderHint(QPainter.Antialiasing, True)
            font = QFont(option.font)
            font.setPointSize(9)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)

            fm = painter.fontMetrics()
            pill_w = min(fm.horizontalAdvance(text) + 20, option.rect.width() - 16)
            pill_h = 24
            x = option.rect.x() + self._pad_x
            y = option.rect.y() + (option.rect.height() - pill_h) // 2
            rect = QRect(x, y, max(pill_w, 48), pill_h)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QColor(fg))
            elided = fm.elidedText(text, Qt.ElideRight, rect.width() - 12)
            painter.drawText(rect, Qt.AlignCenter, elided)
        painter.restore()


class AvailabilityPillDelegate(CleanRowDelegate):
    """Paints availability ('3 / 3' or '8') as a semantic green/amber/red pill."""

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        self._paint_cell_chrome(painter, option, index)
        text = str(index.data(Qt.DisplayRole) or "").strip()
        if text:
            bg, fg = self._colors_for(text)
            painter.setRenderHint(QPainter.Antialiasing, True)
            font = QFont(option.font)
            font.setPointSize(9)
            font.setWeight(QFont.Bold)
            painter.setFont(font)

            fm = painter.fontMetrics()
            pill_w = max(fm.horizontalAdvance(text) + 20, 42 if "/" not in text else 58)
            pill_h = 24
            x = option.rect.x() + (option.rect.width() - pill_w) // 2
            y = option.rect.y() + (option.rect.height() - pill_h) // 2
            rect = QRect(x, y, pill_w, pill_h)

            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 12, 12)
            painter.setPen(QColor(fg))
            painter.drawText(rect, Qt.AlignCenter, text)
        painter.restore()

    @staticmethod
    def _colors_for(text: str) -> tuple[str, str]:
        try:
            if "/" in text:
                a_s, t_s = text.split("/", 1)
                avail = int(a_s.strip())
                total = int(t_s.strip())
                if avail <= 0:
                    return ("#FEE2E2", "#B91C1C")
                if total > 1 and (avail / total) <= 0.25:
                    return ("#FEF3C7", "#B45309")
                return ("#DCFCE7", "#15803D")
            avail = int(text)
            if avail <= 0:
                return ("#FEE2E2", "#B91C1C")
            if avail == 1:
                return ("#FEF3C7", "#B45309")
            return ("#DCFCE7", "#15803D")
        except (ValueError, ZeroDivisionError):
            return ("#F1F5F9", "#475569")


class BadgeDelegate(CleanRowDelegate):
    """Paints a colored status pill badge directly inside a table cell."""

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        self._paint_cell_chrome(painter, option, index)
        text = str(index.data(Qt.DisplayRole) or "")
        if text:
            bg, fg = _BADGE_STYLES.get(text, ("#E5E7EB", "#374151"))
            painter.setRenderHint(QPainter.Antialiasing, True)
            font = QFont(option.font)
            font.setPointSize(9)
            font.setBold(True)
            painter.setFont(font)

            fm = painter.fontMetrics()
            pill_w = max(fm.horizontalAdvance(text) + 22, 66)
            pill_h = 24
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
    """Paints clickable rounded action buttons (with optional SVG icons) inside a cell."""

    clicked = Signal(str, int)

    def __init__(self, buttons: list, parent=None, spacing: int = 8, height: int = 32):
        """buttons: list of 4-tuples (key, label, kind, width) or
        5-tuples (key, label, kind, width, icon_name)."""
        super().__init__(parent)
        self._buttons = [
            b if len(b) == 5 else (b[0], b[1], b[2], b[3], None)
            for b in buttons
        ]
        self._spacing = spacing
        self._height = height
        self._pressed = None
        self._hover = None  # (row, key)

    def _button_rects(self, cell_rect: QRect):
        total_w = sum(b[3] for b in self._buttons) + self._spacing * max(len(self._buttons) - 1, 0)
        x = cell_rect.x() + (cell_rect.width() - total_w) // 2
        y = cell_rect.y() + (cell_rect.height() - self._height) // 2
        rects = []
        for key, label, kind, width, icon_name in self._buttons:
            rects.append((key, label, kind, icon_name, QRect(x, y, width, self._height)))
            x += width + self._spacing
        return rects

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, _SELECTED_BG)
        else:
            bg_brush = index.data(Qt.BackgroundRole)
            if bg_brush is not None:
                painter.fillRect(option.rect, bg_brush)
            else:
                painter.fillRect(option.rect, QColor("#FFFFFF"))

        painter.setPen(_DIVIDER_COLOR)
        y = option.rect.bottom()
        painter.drawLine(option.rect.left(), y, option.rect.right(), y)

        painter.setRenderHint(QPainter.Antialiasing, True)
        font = QFont(option.font)
        font.setPointSize(9)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)

        row_idx = index.row()
        for key, label, kind, icon_name, rect in self._button_rects(option.rect):
            bg, fg, border, hover_bg = _BUTTON_STYLES.get(kind, _BUTTON_STYLES["outline"])
            is_hovered = self._hover == (row_idx, key)

            fill_color = hover_bg if is_hovered else bg
            if fill_color is not None:
                painter.setBrush(QColor(fill_color))
            else:
                painter.setBrush(Qt.NoBrush)

            if border:
                painter.setPen(QColor("#94A3B8" if (is_hovered and kind == "outline") else border))
            else:
                painter.setPen(Qt.NoPen)

            if fill_color is not None or border is not None:
                painter.drawRoundedRect(rect, 7, 7)

            icon_fg = "#DC2626" if (kind == "icon_danger" and is_hovered) else fg
            if icon_name and label:
                ic_size = 14
                gap = 5
                text_w = painter.fontMetrics().horizontalAdvance(label)
                total = ic_size + gap + text_w
                start_x = rect.x() + (rect.width() - total) // 2
                ic_y = rect.y() + (rect.height() - ic_size) // 2
                icons.draw_svg(painter, icon_name, QRect(start_x, ic_y, ic_size, ic_size), icon_fg)
                text_rect = QRect(start_x + ic_size + gap, rect.y(), text_w + 2, rect.height())
                painter.setPen(QColor(icon_fg))
                painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, label)
            elif icon_name:
                ic_size = 16
                ic_x = rect.x() + (rect.width() - ic_size) // 2
                ic_y = rect.y() + (rect.height() - ic_size) // 2
                icons.draw_svg(painter, icon_name, QRect(ic_x, ic_y, ic_size, ic_size), icon_fg)
            else:
                painter.setPen(QColor(icon_fg))
                painter.drawText(rect, Qt.AlignCenter, label)
        painter.restore()

    def editorEvent(self, event, model, option, index: QModelIndex) -> bool:
        etype = event.type()
        if etype == QEvent.MouseMove:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            new_hover = None
            for key, _label, _kind, _icon, rect in self._button_rects(option.rect):
                if rect.contains(pos):
                    new_hover = (index.row(), key)
                    break
            if new_hover != self._hover:
                self._hover = new_hover
                if option.widget is not None:
                    option.widget.viewport().update()
            return False
        if etype == QEvent.Leave:
            if self._hover is not None:
                self._hover = None
                if option.widget is not None:
                    option.widget.viewport().update()
            return False
        if etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            self._pressed = None
            for key, _label, _kind, _icon, rect in self._button_rects(option.rect):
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
            for key, _label, _kind, _icon, rect in self._button_rects(option.rect):
                if rect.contains(pos) and pressed == (key, index.row()):
                    self.clicked.emit(key, index.row())
                    return True
        return False
