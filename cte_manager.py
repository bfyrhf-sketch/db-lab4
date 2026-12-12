"""Конструктор запросов с CTE (WITH) — ЛР №4, п. 4."""

from __future__ import annotations

import re

import psycopg2
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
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
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db import Database
import cte_builder as cb
from ui_helpers import format_value, show_db_error


class CteManagerDialog(QDialog):
    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._ctes: list[dict] = []
        self._headers: list[str] = []
        self._rows: list[tuple] = []
        self._loading = False

        self.setWindowTitle("Конструктор CTE (WITH)")
        self.resize(1180, 760)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        title = QLabel("Конструктор CTE: временные выборки WITH и итоговый запрос")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_cte_panel())
        splitter.addWidget(self._build_final_panel())
        splitter.setSizes([470, 690])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.status = QLabel("Добавьте одну или несколько CTE, затем выполните итоговый запрос.")
        self.status.setStyleSheet("color: #555;")
        bottom.addWidget(self.status, 1)
        close_button = QPushButton("Закрыть")
        bottom.addWidget(close_button)
        root.addLayout(bottom)

        close_button.clicked.connect(self.accept)
        self.table_combo.currentTextChanged.connect(lambda _: self._fill_source_columns())
        self.condition_check.toggled.connect(self._sync_condition)
        self.add_cte_button.clicked.connect(self._add_cte)
        self.remove_cte_button.clicked.connect(self._remove_cte)
        self.main_combo.currentTextChanged.connect(lambda _: self._rebuild_final())
        self.join_combo.currentTextChanged.connect(lambda _: self._rebuild_final())

        self._sync_condition(False)
        self._reload_tables()

    # ------------------------------------------------------------------
    # Левая панель: список CTE и форма добавления
    # ------------------------------------------------------------------
    def _build_cte_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        list_box = QGroupBox("Определённые CTE")
        list_layout = QVBoxLayout(list_box)
        self.cte_list = QListWidget()
        self.cte_list.setMinimumHeight(110)
        list_layout.addWidget(self.cte_list)
        self.remove_cte_button = QPushButton("Удалить выбранную CTE")
        list_layout.addWidget(self.remove_cte_button)
        layout.addWidget(list_box)

        add_box = QGroupBox("Добавить CTE")
        form = QFormLayout(add_box)
        self.cte_name = QLineEdit()
        self.cte_name.setPlaceholderText("например, successful_runs")
        self.table_combo = QComboBox()
        self.columns_list = QListWidget()
        self.columns_list.setMinimumHeight(140)
        self.condition_check = QCheckBox("Добавить условие WHERE")
        self.condition_column = QComboBox()
        self.condition_op = QComboBox()
        self.condition_op.addItems(
            ["=", "<>", ">", ">=", "<", "<=", "IS NULL", "IS NOT NULL"]
        )
        self.condition_value = QLineEdit()
        self.condition_value.setPlaceholderText("значение")
        self.add_cte_button = QPushButton("Добавить CTE")
        form.addRow("Имя CTE *", self.cte_name)
        form.addRow("Таблица *", self.table_combo)
        form.addRow("Столбцы *", self.columns_list)
        form.addRow(self.condition_check)
        form.addRow("Столбец", self.condition_column)
        form.addRow("Оператор", self.condition_op)
        form.addRow("Значение", self.condition_value)
        form.addRow(self.add_cte_button)
        layout.addWidget(add_box)
        layout.addStretch()

        note = QLabel(
            "CTE — это именованный подзапрос в WITH. Итоговый запрос может "
            "читать одну CTE или соединять две CTE по ключам."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(note)
        return panel

    # ------------------------------------------------------------------
    # Правая панель: итоговый запрос и результат
    # ------------------------------------------------------------------
    def _build_final_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        final_box = QGroupBox("Итоговый запрос")
        final_layout = QVBoxLayout(final_box)

        top = QHBoxLayout()
        top.addWidget(QLabel("Основная CTE:"))
        self.main_combo = QComboBox()
        self.main_combo.setMinimumWidth(150)
        top.addWidget(self.main_combo)
        top.addWidget(QLabel("Соединить с:"))
        self.join_combo = QComboBox()
        self.join_combo.setMinimumWidth(150)
        top.addWidget(self.join_combo)
        top.addWidget(QLabel("Тип:"))
        self.join_type = QComboBox()
        self.join_type.addItems(list(cb.JOIN_TYPES))
        top.addWidget(self.join_type)
        top.addStretch()
        final_layout.addLayout(top)

        keys = QHBoxLayout()
        keys.addWidget(QLabel("a.ключ:"))
        self.left_key = QComboBox()
        keys.addWidget(self.left_key)
        keys.addWidget(QLabel("b.ключ:"))
        self.right_key = QComboBox()
        keys.addWidget(self.right_key)
        keys.addStretch()
        final_layout.addLayout(keys)

        final_layout.addWidget(QLabel("Столбцы результата:"))
        self.final_columns = QListWidget()
        self.final_columns.setMinimumHeight(120)
        final_layout.addWidget(self.final_columns)

        sort_row = QHBoxLayout()
        sort_row.addWidget(QLabel("ORDER BY:"))
        self.order_combo = QComboBox()
        self.order_combo.setMinimumWidth(180)
        sort_row.addWidget(self.order_combo)
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["По возрастанию", "По убыванию"])
        sort_row.addWidget(self.dir_combo)
        sort_row.addWidget(QLabel("LIMIT:"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10000)
        self.limit_spin.setSpecialValueText("без ограничения")
        sort_row.addWidget(self.limit_spin)
        sort_row.addStretch()
        final_layout.addLayout(sort_row)

        buttons = QHBoxLayout()
        self.run_button = QPushButton("Выполнить запрос")
        self.run_button.setDefault(True)
        buttons.addWidget(self.run_button)
        buttons.addStretch()
        final_layout.addLayout(buttons)
        layout.addWidget(final_box)

        self.sql_preview = QPlainTextEdit()
        self.sql_preview.setReadOnly(True)
        self.sql_preview.setFixedHeight(70)
        self.sql_preview.setPlaceholderText("SQL с WITH появится после выполнения.")
        self.sql_preview.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px;"
        )
        layout.addWidget(self.sql_preview)

        self.result = QTableWidget(0, 0)
        self.result.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result.setAlternatingRowColors(True)
        self.result.setWordWrap(False)
        self.result.verticalHeader().setVisible(False)
        self.result.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeToContents
        )
        layout.addWidget(self.result, 2)

        self.run_button.clicked.connect(self._execute)
        return panel

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------
    def _reload_tables(self) -> None:
        try:
            tables = self.db.list_tables()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        self.table_combo.addItems(tables)
        self.table_combo.blockSignals(False)
        self._fill_source_columns()
        self._rebuild_final()

    def _fill_source_columns(self) -> None:
        table = self.table_combo.currentText()
        if not table:
            return
        try:
            columns = [column["name"] for column in self.db.list_columns(table)]
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        self.columns_list.clear()
        for index, name in enumerate(columns):
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if index < 3 else Qt.Unchecked)
            self.columns_list.addItem(item)
        self.condition_column.clear()
        self.condition_column.addItems(columns)

    def _sync_condition(self, checked: bool) -> None:
        for widget in (
            self.condition_column,
            self.condition_op,
            self.condition_value,
        ):
            widget.setEnabled(checked)

    @staticmethod
    def _checked_columns(widget: QListWidget) -> list[str]:
        return [
            widget.item(index).data(Qt.UserRole)
            for index in range(widget.count())
            if widget.item(index).checkState() == Qt.Checked
        ]

    def _add_cte(self) -> None:
        name = self.cte_name.text().strip()
        try:
            if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
                raise ValueError(
                    "Имя CTE: латинские буквы, цифры и подчёркивание, "
                    "первый символ — буква."
                )
            if any(cte["name"] == name for cte in self._ctes):
                raise ValueError("CTE с таким именем уже добавлена.")
            table = self.table_combo.currentText()
            columns = self._checked_columns(self.columns_list)
            if not columns:
                raise ValueError("Выберите хотя бы один столбец CTE.")
            condition = None
            if self.condition_check.isChecked():
                condition = {
                    "column": self.condition_column.currentText(),
                    "op": self.condition_op.currentText(),
                    "value": self.condition_value.text().strip(),
                }
                if condition["op"] not in ("IS NULL", "IS NOT NULL") and not condition["value"]:
                    raise ValueError("Заполните значение условия CTE.")
            cte = {
                "name": name,
                "table": table,
                "columns": columns,
                "condition": condition,
            }
            # Проверка сборки на временном списке.
            cb.build_cte_query([cte], name, [("a", columns[0])], None, None, False, None)
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте CTE", str(exc))
            return

        self._ctes.append(cte)
        item = QListWidgetItem(f"{name}: {', '.join(columns)} из {table}")
        item.setData(Qt.UserRole, cte)
        self.cte_list.addItem(item)
        self.cte_name.clear()
        self.status.setText(f"CTE «{name}» добавлена.")
        self._rebuild_final()

    def _remove_cte(self) -> None:
        row = self.cte_list.currentRow()
        if row < 0:
            return
        self.cte_list.takeItem(row)
        if row < len(self._ctes):
            self._ctes.pop(row)
        self._rebuild_final()

    def _cte_by_name(self, name: str) -> dict | None:
        for cte in self._ctes:
            if cte["name"] == name:
                return cte
        return None

    def _rebuild_final(self) -> None:
        if self._loading:
            return
        self._loading = True
        names = [cte["name"] for cte in self._ctes]

        main_current = self.main_combo.currentText()
        self.main_combo.blockSignals(True)
        self.main_combo.clear()
        self.main_combo.addItems(names)
        if main_current in names:
            self.main_combo.setCurrentText(main_current)
        self.main_combo.blockSignals(False)

        join_current = self.join_combo.currentData()
        self.join_combo.blockSignals(True)
        self.join_combo.clear()
        self.join_combo.addItem("— без соединения —", None)
        for name in names:
            if name != self.main_combo.currentText():
                self.join_combo.addItem(name, name)
        index = self.join_combo.findData(join_current)
        if index >= 0:
            self.join_combo.setCurrentIndex(index)
        self.join_combo.blockSignals(False)

        main_cte = self._cte_by_name(self.main_combo.currentText())
        join_name = self.join_combo.currentData()
        join_cte = self._cte_by_name(join_name) if join_name else None

        self.left_key.clear()
        self.right_key.clear()
        if main_cte:
            self.left_key.addItems(main_cte["columns"])
        if join_cte:
            self.right_key.addItems(join_cte["columns"])

        joined = join_cte is not None
        for widget in (self.join_type, self.left_key, self.right_key):
            widget.setEnabled(joined)

        self.final_columns.clear()
        items: list[tuple[str, str]] = []
        if main_cte:
            items += [("a", column) for column in main_cte["columns"]]
        if join_cte:
            items += [("b", column) for column in join_cte["columns"]]
        right_key = join_cte["columns"][0] if join_cte else None
        for alias, column in items:
            item = QListWidgetItem(f"{alias}.{column}")
            item.setData(Qt.UserRole, (alias, column))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            checked = alias == "a" or column == right_key
            item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            self.final_columns.addItem(item)

        self.order_combo.clear()
        self.order_combo.addItem("— не задавать —", None)
        for alias, column in items:
            self.order_combo.addItem(f"{alias}.{column}", (alias, column))

        self._loading = False

    # ------------------------------------------------------------------
    # Выполнение
    # ------------------------------------------------------------------
    def _execute(self) -> None:
        main_name = self.main_combo.currentText()
        join_name = self.join_combo.currentData()
        join = None
        if join_name:
            join = {
                "name": join_name,
                "type": self.join_type.currentText(),
                "left_key": self.left_key.currentText(),
                "right_key": self.right_key.currentText(),
            }
        columns = [
            self.final_columns.item(index).data(Qt.UserRole)
            for index in range(self.final_columns.count())
            if self.final_columns.item(index).checkState() == Qt.Checked
        ]
        try:
            query, params, text = cb.build_cte_query(
                ctes=self._ctes,
                main_name=main_name,
                columns=columns,
                join=join,
                order_by=self.order_combo.currentData(),
                descending=self.dir_combo.currentIndex() == 1,
                limit=self.limit_spin.value() or None,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте запрос", str(exc))
            return

        self.sql_preview.setPlainText(text)
        try:
            headers, rows, _ = self.db.run_query(query, params, action="CTE-запрос")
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
                self.result.setItem(row_index, column_index, item)
        self.result.resizeColumnsToContents()
        self.status.setText(
            f"Строк в результате: {len(rows)}. Столбцов: {len(headers)}."
        )
