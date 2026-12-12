"""Мастер соединений JOIN (ЛР №2, п. 5)."""

from __future__ import annotations

import csv

import psycopg2
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db import Database
import select_builder as sb
from ui_helpers import format_value, show_db_error


class JoinWizardDialog(QDialog):
    """Соединение двух таблиц по выбранным столбцам (INNER/LEFT/RIGHT/FULL)."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._left_columns: list[str] = []
        self._right_columns: list[str] = []
        self._headers: list[str] = []
        self._rows: list[tuple] = []
        self._loading = False

        self.setWindowTitle("Мастер соединений JOIN")
        self.resize(1150, 760)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        title = QLabel("Мастер соединений: соберите JOIN без ручного SQL")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        root.addWidget(self._build_join_box())
        root.addWidget(self._build_columns_box(), 1)

        filters = QHBoxLayout()
        filters.addWidget(self._build_filter_box(), 1)
        filters.addWidget(self._build_order_box(), 1)
        root.addLayout(filters)

        self.sql_preview = QPlainTextEdit()
        self.sql_preview.setReadOnly(True)
        self.sql_preview.setFixedHeight(58)
        self.sql_preview.setPlaceholderText("SQL появится после выполнения.")
        self.sql_preview.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        root.addWidget(self.sql_preview)

        actions = QHBoxLayout()
        self.run_button = QPushButton("Выполнить соединение")
        self.run_button.setDefault(True)
        self.export_button = QPushButton("Экспорт CSV")
        close_button = QPushButton("Закрыть")
        actions.addWidget(self.run_button)
        actions.addWidget(self.export_button)
        actions.addStretch()
        actions.addWidget(close_button)
        root.addLayout(actions)

        quick = QHBoxLayout()
        quick.addWidget(QLabel("Быстрый фильтр по результату:"))
        self.quick_filter = QLineEdit()
        self.quick_filter.setPlaceholderText("подстрока в любой ячейке")
        self.quick_filter.setClearButtonEnabled(True)
        quick.addWidget(self.quick_filter, 1)
        root.addLayout(quick)

        self.result = QTableWidget(0, 0)
        self.result.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result.setAlternatingRowColors(True)
        self.result.setWordWrap(False)
        self.result.verticalHeader().setVisible(False)
        self.result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        root.addWidget(self.result, 2)

        self.status = QLabel("Выберите таблицы и столбцы для связи.")
        self.status.setStyleSheet("color: #555;")
        root.addWidget(self.status)

        self.run_button.clicked.connect(self.execute)
        self.export_button.clicked.connect(self._export_csv)
        close_button.clicked.connect(self.accept)
        self.quick_filter.textChanged.connect(self._apply_quick_filter)

        self._reload_tables()

    # ------------------------------------------------------------------
    def _build_join_box(self) -> QGroupBox:
        box = QGroupBox("Параметры соединения")
        grid = QGridLayout(box)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self.left_table = QComboBox()
        self.left_table.setMinimumWidth(170)
        self.left_key = QComboBox()
        self.right_table = QComboBox()
        self.right_table.setMinimumWidth(170)
        self.right_key = QComboBox()
        self.join_type = QComboBox()
        self.join_type.addItems(list(sb.JOIN_TYPES))
        self.join_type.setToolTip(
            "INNER — только совпавшие строки; LEFT/RIGHT — все строки одной "
            "из таблиц; FULL — все строки обеих таблиц."
        )

        grid.addWidget(QLabel("Левая таблица (l):"), 0, 0)
        grid.addWidget(self.left_table, 0, 1)
        grid.addWidget(QLabel("Столбец связи:"), 0, 2)
        grid.addWidget(self.left_key, 0, 3)
        grid.addWidget(QLabel("Тип соединения:"), 0, 4)
        grid.addWidget(self.join_type, 0, 5)

        grid.addWidget(QLabel("Правая таблица (r):"), 1, 0)
        grid.addWidget(self.right_table, 1, 1)
        grid.addWidget(QLabel("Столбец связи:"), 1, 2)
        grid.addWidget(self.right_key, 1, 3)
        grid.setColumnStretch(6, 1)

        self.left_table.currentTextChanged.connect(lambda _: self._tables_changed())
        self.right_table.currentTextChanged.connect(lambda _: self._tables_changed())
        return box

    def _build_columns_box(self) -> QGroupBox:
        box = QGroupBox("Столбцы результата (l — левая таблица, r — правая)")
        layout = QHBoxLayout(box)
        self.columns_list = QListWidget()
        self.columns_list.setMinimumHeight(110)
        layout.addWidget(self.columns_list, 1)

        buttons = QVBoxLayout()
        select_all = QPushButton("Отметить все")
        select_none = QPushButton("Снять все")
        select_all.clicked.connect(lambda: self._check_all(True))
        select_none.clicked.connect(lambda: self._check_all(False))
        buttons.addWidget(select_all)
        buttons.addWidget(select_none)
        buttons.addStretch()
        layout.addLayout(buttons)
        return box

    def _build_filter_box(self) -> QGroupBox:
        box = QGroupBox("Фильтр WHERE (необязательно)")
        form = QFormLayout(box)
        self.filter_check = QCheckBox("Включить условие")
        self.filter_alias = QComboBox()
        self.filter_alias.addItem("l — левая", "l")
        self.filter_alias.addItem("r — правая", "r")
        self.filter_column = QComboBox()
        self.filter_op = QComboBox()
        self.filter_op.addItems(list(sb.COMPARISONS) + ["IS NULL", "IS NOT NULL"])
        self.filter_value = QLineEdit()
        self.filter_value.setPlaceholderText("значение")
        form.addRow(self.filter_check)
        form.addRow("Сторона", self.filter_alias)
        form.addRow("Столбец", self.filter_column)
        form.addRow("Оператор", self.filter_op)
        form.addRow("Значение", self.filter_value)
        self.filter_alias.currentIndexChanged.connect(lambda _: self._sync_filter_columns())
        self.filter_op.currentTextChanged.connect(self._sync_filter_value)
        self.filter_check.toggled.connect(self._sync_filter_value)
        return box

    def _build_order_box(self) -> QGroupBox:
        box = QGroupBox("Сортировка и лимит")
        form = QFormLayout(box)
        self.order_combo = QComboBox()
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["По возрастанию", "По убыванию"])
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10000)
        self.limit_spin.setValue(0)
        self.limit_spin.setSpecialValueText("без ограничения")
        form.addRow("Сортировать по", self.order_combo)
        form.addRow("Направление", self.dir_combo)
        form.addRow("Ограничить строк", self.limit_spin)
        return box

    # ------------------------------------------------------------------
    def _reload_tables(self) -> None:
        try:
            tables = self.db.list_tables()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        self._loading = True
        for combo in (self.left_table, self.right_table):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(tables)
        left_default = tables.index("experiments") if "experiments" in tables else 0
        right_default = tables.index("models") if "models" in tables else min(1, len(tables) - 1)
        if tables:
            self.left_table.setCurrentIndex(left_default)
            self.right_table.setCurrentIndex(right_default)
        for combo in (self.left_table, self.right_table):
            combo.blockSignals(False)
        self._loading = False
        self._tables_changed()

    def _tables_changed(self) -> None:
        if self._loading:
            return
        left = self.left_table.currentText()
        right = self.right_table.currentText()
        if not left or not right:
            return
        try:
            self._left_columns = [c["name"] for c in self.db.list_columns(left)]
            self._right_columns = [c["name"] for c in self.db.list_columns(right)]
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        for combo, columns in (
            (self.left_key, self._left_columns),
            (self.right_key, self._right_columns),
        ):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(columns)
            if current in columns:
                combo.setCurrentText(current)
            combo.blockSignals(False)

        self._guess_keys()
        self._fill_columns_list()
        self._fill_order_combo()
        self._sync_filter_columns()
        self._sync_filter_value()
        self.status.setText(f"{left}: {len(self._left_columns)} столбцов; "
                            f"{right}: {len(self._right_columns)}.")

    def _guess_keys(self) -> None:
        common = [name for name in self._left_columns if name in self._right_columns]
        preferred = ("model_id", "experiment_id", "dataset_id", "run_id")
        for name in preferred:
            if name in common:
                self.left_key.setCurrentText(name)
                self.right_key.setCurrentText(name)
                return
        if common:
            self.left_key.setCurrentText(common[0])
            self.right_key.setCurrentText(common[0])

    def _fill_columns_list(self) -> None:
        checked = {
            self.columns_list.item(index).data(Qt.UserRole)
            for index in range(self.columns_list.count())
            if self.columns_list.item(index).data(Qt.UserRole) is not None
            and self.columns_list.item(index).checkState() == Qt.Checked
        }
        defaults: set[tuple[str, str]] = set()
        defaults.add(("l", self.left_key.currentText()))
        defaults.add(("r", self.right_key.currentText()))
        for alias, columns in (("l", self._left_columns), ("r", self._right_columns)):
            for name in columns[:3]:
                defaults.add((alias, name))
        selected = checked or defaults

        self._loading = True
        self.columns_list.clear()
        for alias, columns, title in (
            ("l", self._left_columns, f"l — {self.left_table.currentText()}"),
            ("r", self._right_columns, f"r — {self.right_table.currentText()}"),
        ):
            header = QListWidgetItem(title)
            header.setFlags(Qt.ItemIsEnabled)
            header.setForeground(QColor("#666666"))
            self.columns_list.addItem(header)
            for name in columns:
                item = QListWidgetItem(f"{alias}.{name}")
                item.setData(Qt.UserRole, (alias, name))
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.Checked if (alias, name) in selected else Qt.Unchecked
                )
                self.columns_list.addItem(item)
        self._loading = False

    def _fill_order_combo(self) -> None:
        self.order_combo.clear()
        self.order_combo.addItem("— не задавать —", None)
        for alias, columns in (("l", self._left_columns), ("r", self._right_columns)):
            for name in columns:
                self.order_combo.addItem(f"{alias}.{name}", (alias, name))

    def _check_all(self, state: bool) -> None:
        for index in range(self.columns_list.count()):
            item = self.columns_list.item(index)
            if item.data(Qt.UserRole) is None:
                continue
            item.setCheckState(Qt.Checked if state else Qt.Unchecked)

    def _sync_filter_columns(self) -> None:
        alias = self.filter_alias.currentData()
        columns = self._left_columns if alias == "l" else self._right_columns
        current = self.filter_column.currentText()
        self.filter_column.clear()
        self.filter_column.addItems(columns)
        if current in columns:
            self.filter_column.setCurrentText(current)

    def _sync_filter_value(self) -> None:
        enabled = self.filter_check.isChecked()
        self.filter_alias.setEnabled(enabled)
        self.filter_column.setEnabled(enabled)
        self.filter_op.setEnabled(enabled)
        needs_value = self.filter_op.currentText() not in ("IS NULL", "IS NOT NULL")
        self.filter_value.setEnabled(enabled and needs_value)

    # ------------------------------------------------------------------
    def _selected_columns(self) -> list[tuple[str, str]]:
        columns: list[tuple[str, str]] = []
        for index in range(self.columns_list.count()):
            item = self.columns_list.item(index)
            data = item.data(Qt.UserRole)
            if data is not None and item.checkState() == Qt.Checked:
                columns.append(data)
        return columns

    def _build(self):
        condition = None
        if self.filter_check.isChecked():
            condition = {
                "alias": self.filter_alias.currentData(),
                "column": self.filter_column.currentText(),
                "op": self.filter_op.currentText(),
                "value": self.filter_value.text().strip(),
            }
        return sb.build_join(
            left_table=self.left_table.currentText(),
            right_table=self.right_table.currentText(),
            left_key=self.left_key.currentText(),
            right_key=self.right_key.currentText(),
            join_type=self.join_type.currentText(),
            columns=self._selected_columns(),
            condition=condition,
            order_by=self.order_combo.currentData(),
            descending=self.dir_combo.currentIndex() == 1,
            limit=self.limit_spin.value() or None,
        )

    def execute(self) -> None:
        try:
            query, params, text = self._build()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте параметры", str(exc))
            return
        self.sql_preview.setPlainText(text)
        try:
            headers, rows, _ = self.db.run_query(query, params, action="мастер JOIN")
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self._headers = headers
        self._rows = rows
        self.result.clear()
        self.result.setColumnCount(len(headers))
        self.result.setHorizontalHeaderLabels(headers)
        self.result.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                item = QTableWidgetItem(format_value(value))
                item.setToolTip(format_value(value))
                if isinstance(value, (int, float)) or value.__class__.__name__ == "Decimal":
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.result.setItem(row_index, column_index, item)
        self.result.resizeColumnsToContents()
        self.result.setSortingEnabled(True)
        self._apply_quick_filter()
        self.status.setText(f"Строк в результате: {len(rows)}.")

    def _apply_quick_filter(self) -> None:
        needle = self.quick_filter.text().strip().casefold()
        for row in range(self.result.rowCount()):
            visible = not needle
            if needle:
                for column in range(self.result.columnCount()):
                    item = self.result.item(row, column)
                    if item and needle in item.text().casefold():
                        visible = True
                        break
            self.result.setRowHidden(row, not visible)

    def _export_csv(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Экспорт", "Таблица пуста — нечего сохранять.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить результат", "join.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(self._headers)
                for row in self._rows:
                    writer.writerow([format_value(value) for value in row])
        except OSError as exc:
            QMessageBox.critical(self, "Экспорт", f"Не удалось записать файл:\n{exc}")
            return
        QMessageBox.information(self, "Экспорт", f"Сохранено:\n{path}")
