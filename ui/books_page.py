"""Books Management page: unified search/filter card, scannable table, and Excel."""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from app import config
from services import ServiceError, book_service, excel_service
from ui import theme
from ui.table_helpers import (
    ActionButtonsDelegate,
    AvailabilityPillDelegate,
    CategoryPillDelegate,
    CleanRowDelegate,
    DictTableModel,
    StockCodeDelegate,
)
from ui.workers import run_progress_worker


class BookFormDialog(QDialog):
    """Modal Add/Edit book form."""

    def __init__(self, parent=None, book: dict = None):
        super().__init__(parent)
        self.book = book
        self.setWindowTitle("Edit Book" if book else "Add Book")
        self.setMinimumWidth(460)
        self._build_ui()
        if book:
            self._load(book)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        heading = QLabel("Edit Book Details" if self.book else "Add New Book")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)

        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignLeft)

        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("Enter book title")
        self.author_input = QLineEdit()
        self.author_input.setPlaceholderText("Enter author name")
        self.category_input = QLineEdit()
        self.category_input.setPlaceholderText("Enter book category")
        self.total_input = QSpinBox()
        self.total_input.setRange(0, 1000000)
        self.price_input = QDoubleSpinBox()
        self.price_input.setRange(0.0, 999999.99)
        self.price_input.setDecimals(2)
        self.price_input.setPrefix("₹ ")
        self.price_input.setValue(0.0)
        self.stock_no_input = QLineEdit()
        self.stock_no_input.setPlaceholderText("e.g. STK-001")
        self.status_input = QComboBox()
        self.status_input.addItems(["ACTIVE", "INACTIVE"])

        form.addRow(self._req("Book Title"), self.title_input)
        form.addRow("Author", self.author_input)
        form.addRow("Category", self.category_input)
        form.addRow(self._req("Total Quantity"), self.total_input)
        form.addRow("Price", self.price_input)
        form.addRow("Stock No", self.stock_no_input)
        form.addRow("Status", self.status_input)
        layout.addLayout(form)

        self.hint = QLabel("Available quantity is managed automatically.")
        self.hint.setObjectName("hintLabel")
        layout.addWidget(self.hint)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorLabel")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = theme.make_button("Cancel", "secondary")
        cancel.clicked.connect(self.reject)
        save = theme.make_button("Save Book", "primary")
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _req(self, text) -> QLabel:
        label = QLabel(f"{text} *")
        label.setObjectName("fieldLabel")
        return label

    def _load(self, book):
        self.title_input.setText(book.get("title") or "")
        self.author_input.setText(book.get("author") or "")
        self.category_input.setText(book.get("category") or "")
        self.total_input.setValue(int(book.get("total_quantity") or 0))
        self.price_input.setValue(float(book.get("price") or 0.0))
        self.stock_no_input.setText(book.get("stock_no") or "")
        self.status_input.setCurrentText(book.get("status") or "ACTIVE")
        try:
            issued = book_service.get_issued_count(book["id"])
        except ServiceError:
            issued = 0
        if issued:
            self.hint.setText(
                f"{issued} copy(ies) currently issued. Total cannot go below {issued}."
            )

    def _save(self):
        self.error_label.setText("")
        data = {
            "title": self.title_input.text(),
            "author": self.author_input.text(),
            "category": self.category_input.text(),
            "total_quantity": self.total_input.value(),
            "price": self.price_input.value(),
            "stock_no": self.stock_no_input.text(),
            "status": self.status_input.currentText(),
        }
        try:
            if self.book:
                book_service.update_book(self.book["id"], data)
            else:
                book_service.add_book(data)
            self.accept()
        except ServiceError as exc:
            self.error_label.setText(str(exc))


class BooksPage(QWidget):
    """Books Management screen."""

    COLUMNS = ["STOCK NO", "TITLE", "AUTHOR", "CATEGORY", "AVAILABILITY", "PRICE", "ACTIONS"]

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        # Header row: title/subtitle on left, calm action group on right
        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title = QLabel("Books Management")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Manage catalog inventory, stock codes, and availability.")
        subtitle.setObjectName("pageSubtitle")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header_row.addLayout(title_col, 1)

        import_btn = theme.make_button("Import Excel", "secondary", icon_name="upload")
        import_btn.clicked.connect(self._import_excel)
        export_btn = theme.make_button("Export Excel", "secondary", icon_name="download")
        export_btn.clicked.connect(self._export_excel)
        add_btn = theme.make_button("Add Book", "primary", icon_name="plus")
        add_btn.clicked.connect(self._add_book)
        header_row.addWidget(import_btn)
        header_row.addWidget(export_btn)
        header_row.addWidget(add_btn)
        layout.addLayout(header_row)

        # Unified card containing filter toolbar + table + footer
        card = QFrame()
        card.setObjectName("card")
        card_v = QVBoxLayout(card)
        card_v.setContentsMargins(0, 0, 0, 0)
        card_v.setSpacing(0)

        # Filter toolbar
        toolbar = QFrame()
        toolbar.setObjectName("cardToolbar")
        toolbar.setStyleSheet(
            "QFrame#cardToolbar { background: transparent; border: none; border-bottom: 1px solid #F1F5F9; }"
        )
        t_row = QHBoxLayout(toolbar)
        t_row.setContentsMargins(16, 14, 16, 14)
        t_row.setSpacing(10)

        self.search_input = theme.make_search_input(
            "Search by title, author, category, or stock no..."
        )
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(80)
        self._search_timer.timeout.connect(self.refresh)
        self.search_input.textChanged.connect(lambda _: self._search_timer.start())
        t_row.addWidget(self.search_input, 1)

        self.status_filter = QComboBox()
        self.status_filter.addItems(["Status: All", "Status: Active", "Status: Inactive"])
        self.status_filter.setMinimumWidth(140)
        self.status_filter.currentIndexChanged.connect(self.refresh)
        t_row.addWidget(self.status_filter)

        self.avail_filter = QComboBox()
        self.avail_filter.addItems(["Stock: All", "Stock: In Stock", "Stock: Issued"])
        self.avail_filter.setMinimumWidth(140)
        self.avail_filter.currentIndexChanged.connect(self.refresh)
        t_row.addWidget(self.avail_filter)

        self.showing_label = QLabel("")
        self.showing_label.setStyleSheet("color: #64748B; font-size: 12px; padding-left: 6px;")
        t_row.addWidget(self.showing_label)
        card_v.addWidget(toolbar)

        # Virtualized Table
        self.model = DictTableModel(
            self.COLUMNS,
            row_fn=lambda b: (
                (b.get("stock_no") or "").strip() or f"#{b['id']}",
                b.get("title") or "",
                b.get("author") or "",
                b.get("category") or "",
                f"{int(b.get('available_quantity', 0))} / {int(b.get('total_quantity', 0))}",
                f"₹{float(b.get('price', 0)):,.2f}",
                "",
            ),
            fg_fn=lambda _b, col: "#475569" if col in (2, 5) else None,
            align_fn=self._align_for_col,
            font_fn=self._font_for_col,
            sort_key_fn=self._sort_key,
            parent=self,
        )
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setMouseTracking(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setSortingEnabled(True)

        self.table.setItemDelegate(CleanRowDelegate(self.table))
        self.table.setItemDelegateForColumn(0, StockCodeDelegate(self.table))
        self.table.setItemDelegateForColumn(3, CategoryPillDelegate(self.table))
        self.table.setItemDelegateForColumn(4, AvailabilityPillDelegate(self.table))
        self.actions_delegate = ActionButtonsDelegate(
            [
                ("edit", "Edit", "outline", 74, "edit"),
                ("delete", "", "icon_danger", 36, "trash"),
            ],
            parent=self.table,
            spacing=8,
            height=32,
        )
        self.actions_delegate.clicked.connect(self._on_action)
        self.table.setItemDelegateForColumn(6, self.actions_delegate)

        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSortIndicator(-1, Qt.AscendingOrder)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in ((0, 112), (2, 180), (3, 155), (4, 118), (5, 110), (6, 140)):
            header.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)
        card_v.addWidget(self.table, 1)

        # Card footer
        footer = QFrame()
        footer.setStyleSheet(
            "background: #FFFFFF; border: none; border-top: 1px solid #F1F5F9; "
            "border-bottom-left-radius: 12px; border-bottom-right-radius: 12px;"
        )
        f_row = QHBoxLayout(footer)
        f_row.setContentsMargins(16, 10, 16, 10)
        self.status_label = QLabel("")
        self.status_label.setObjectName("hintLabel")
        f_row.addWidget(self.status_label)
        f_row.addStretch()
        card_v.addWidget(footer)

        layout.addWidget(card, 1)

    @staticmethod
    def _align_for_col(_book: dict, col: int):
        if col == 4:
            return Qt.AlignCenter
        if col == 5:
            return Qt.AlignRight | Qt.AlignVCenter
        return Qt.AlignLeft | Qt.AlignVCenter

    @staticmethod
    def _font_for_col(_book: dict, col: int):
        if col == 1:
            f = QFont()
            f.setWeight(QFont.DemiBold)
            return f
        return None

    # -- Data --------------------------------------------------------------
    def _current_filters(self):
        status_map = {"Status: Active": "ACTIVE", "Status: Inactive": "INACTIVE"}
        status = status_map.get(self.status_filter.currentText())
        avail_map = {"Stock: In Stock": "available", "Stock: Issued": "issued"}
        availability = avail_map.get(self.avail_filter.currentText())
        return self.search_input.text(), status, availability

    def refresh(self):
        search, status, availability = self._current_filters()
        try:
            books = book_service.get_books(
                search=search,
                status=status,
                availability=availability,
                limit=config.MAX_TABLE_ROWS + 1,
            )
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return
        has_more = len(books) > config.MAX_TABLE_ROWS
        shown = books[:config.MAX_TABLE_ROWS]
        self._populate(shown)
        total_copies = sum(int(b.get("total_quantity") or 0) for b in shown)
        if not books:
            self.showing_label.setText("0 titles")
            self.status_label.setText(
                "No books found. Click \"Add Book\" to add your first library book."
            )
        elif has_more:
            self.showing_label.setText(f"{len(shown)}+ titles")
            self.status_label.setText(
                f"Showing first {len(shown)}+ book(s). Refine your search."
            )
        else:
            self.showing_label.setText(f"Showing {len(shown)} titles")
            self.status_label.setText(
                f"{len(shown)} book(s) shown · {total_copies} total copies"
            )

    @staticmethod
    def _sort_key(book: dict, col: int):
        if col == 0:
            return (book.get("stock_no") or str(book.get("id") or "")).lower()
        if col == 1:
            return (book.get("title") or "").lower()
        if col == 2:
            return (book.get("author") or "").lower()
        if col == 3:
            return (book.get("category") or "").lower()
        if col == 4:
            return int(book.get("available_quantity") or 0)
        if col == 5:
            return float(book.get("price") or 0.0)
        return 0

    def _populate(self, books):
        self.model.set_rows(books)

    def _on_action(self, action_key: str, row: int):
        book = self.model.row_data(row)
        if book is None:
            return
        if action_key == "edit":
            self._edit_book(book)
        elif action_key == "delete":
            self._delete_book(book)

    # -- Actions -----------------------------------------------------------
    def _add_book(self):
        dialog = BookFormDialog(self)
        if dialog.exec() == QDialog.Accepted:
            theme.show_success(self, "Book added successfully.")
            self.main_window.refresh_all()

    def _edit_book(self, book):
        try:
            fresh = book_service.get_book(book["id"])
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            self.refresh()
            return
        if fresh is None:
            theme.show_error(self, "Book not found. It may have been deleted.")
            self.refresh()
            return
        dialog = BookFormDialog(self, fresh)
        if dialog.exec() == QDialog.Accepted:
            theme.show_success(self, "Book updated successfully.")
            self.main_window.refresh_all()

    def _delete_book(self, book):
        if not theme.confirm(
            self,
            "Are you sure you want to permanently delete this book?\n\n"
            "This action cannot be undone.",
            title="Delete Book",
            ok_text="Delete",
        ):
            return
        try:
            book_service.delete_book(book["id"])
            theme.show_success(self, "Book deleted successfully.")
            self.main_window.refresh_all()
        except ServiceError as exc:
            theme.show_error(self, str(exc))

    def _import_excel(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Books Excel or CSV File",
            "",
            "Excel & CSV Files (*.xlsx *.xlsm *.csv);;Excel Files (*.xlsx *.xlsm);;CSV Files (*.csv)",
        )
        if not path:
            return

        def on_ok(summary):
            theme.show_info(self, summary.as_text(), "Import Summary")
            self.main_window.refresh_all()

        def on_err(msg):
            theme.show_error(self, msg)

        def on_cancel():
            theme.show_info(self, "Import cancelled.", "Cancelled")
            self.main_window.refresh_all()

        run_progress_worker(
            self.main_window or self,
            "Importing Books",
            excel_service.import_books,
            on_ok,
            on_err,
            path,
            on_cancelled=on_cancel,
        )

    def _export_excel(self):
        search, status, availability = self._current_filters()
        try:
            count = book_service.count_books(
                search=search, status=status, availability=availability
            )
        except ServiceError as exc:
            theme.show_error(self, str(exc))
            return

        use_csv = False
        if count > 50_000:
            use_csv = theme.confirm(
                self,
                f"There are {count:,} books to export.\n\n"
                "Export as fast CSV (recommended for 50,000+ rows)?\n"
                "Choose Cancel to export as Excel (.xlsx) instead.",
                title="Large Export",
                ok_text="Export CSV",
            )

        export_fn = excel_service.export_books_csv if use_csv else excel_service.export_books
        title = "Exporting Books (CSV)" if use_csv else "Exporting Books (Excel)"

        def on_ok(path):
            theme.show_success(
                self, f"Books exported successfully.\nFile saved at:\n{path}"
            )

        def on_err(msg):
            theme.show_error(self, msg)

        def on_cancel():
            theme.show_info(self, "Export cancelled.", "Cancelled")

        run_progress_worker(
            self.main_window or self,
            title,
            export_fn,
            on_ok,
            on_err,
            search=search,
            status=status,
            availability=availability,
            on_cancelled=on_cancel,
        )
