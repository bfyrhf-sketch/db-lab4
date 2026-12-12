"""Вкладка «Конструктор SELECT» (ЛР №2–№3).

Столбцы, WHERE, поиск (LIKE / SIMILAR TO / регулярные выражения), агрегаты,
GROUP BY, HAVING, подзапросы ANY/ALL/EXISTS, вычисляемые столбцы CASE,
COALESCE и NULLIF, сортировка и LIMIT.
"""

from __future__ import annotations

import csv

import psycopg2
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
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
    QScrollArea,
    QSplitter,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from db import Database
import select_builder as sb
from ui_helpers import format_value, show_db_error


class ConditionRow(QWidget):
    """Одна строка условия WHERE: столбец, оператор, значение."""

    removed = Signal(object)

    def __init__(self, columns: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.enable = QCheckBox()
        self.enable.setChecked(True)
        self.enable.setToolTip("Включить условие в запрос")

        self.column = QComboBox()
        self.column.setMinimumWidth(150)
        self.column.addItems(columns or ["—"])

        self.op = QComboBox()
        self.op.addItems(list(sb.COMPARISONS) + ["IS NULL", "IS NOT NULL"])

        self.value = QLineEdit()
        self.value.setPlaceholderText("значение")
        self.value.setClearButtonEnabled(True)

        remove = QPushButton("×")
        remove.setFixedWidth(28)
        remove.setToolTip("Удалить условие")
        remove.clicked.connect(lambda: self.removed.emit(self))

        layout.addWidget(self.enable)
        layout.addWidget(self.column)
        layout.addWidget(self.op)
        layout.addWidget(self.value, 1)
        layout.addWidget(remove)

        self.op.currentTextChanged.connect(self._sync_value)
        self.enable.toggled.connect(self._sync_enabled)
        self._sync_value()

    def _sync_value(self) -> None:
        needs_value = self.op.currentText() not in ("IS NULL", "IS NOT NULL")
        self.value.setEnabled(needs_value and self.enable.isChecked())
        self.value.setPlaceholderText("значение" if needs_value else "не требуется")

    def _sync_enabled(self, enabled: bool) -> None:
        self.column.setEnabled(enabled)
        self.op.setEnabled(enabled)
        self._sync_value()

    def set_columns(self, columns: list[str]) -> None:
        current = self.column.currentText()
        self.column.blockSignals(True)
        self.column.clear()
        self.column.addItems(columns)
        if current in columns:
            self.column.setCurrentText(current)
        self.column.blockSignals(False)

    def payload(self) -> dict[str, str] | None:
        if not self.enable.isChecked():
            return None
        column = self.column.currentText()
        if not column or column == "—":
            return None
        return {
            "column": column,
            "op": self.op.currentText(),
            "value": self.value.text().strip(),
        }


class CaseBranchRow(QWidget):
    """Ветка CASE: WHEN столбец оператор значение THEN результат."""

    removed = Signal(object)

    def __init__(self, columns: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.column = QComboBox()
        self.column.addItems(columns or ["—"])
        self.column.setMinimumWidth(120)
        self.op = QComboBox()
        self.op.addItems(list(sb.CASE_OPERATORS))
        self.value = QLineEdit()
        self.value.setPlaceholderText("значение условия")
        self.result = QLineEdit()
        self.result.setPlaceholderText("THEN: результат")
        remove = QPushButton("×")
        remove.setFixedWidth(28)
        remove.setToolTip("Удалить ветку")
        remove.clicked.connect(lambda: self.removed.emit(self))

        layout.addWidget(QLabel("WHEN"))
        layout.addWidget(self.column, 2)
        layout.addWidget(self.op)
        layout.addWidget(self.value, 2)
        layout.addWidget(QLabel("THEN"))
        layout.addWidget(self.result, 2)
        layout.addWidget(remove)

        self.op.currentTextChanged.connect(self._sync_value)
        self._sync_value()

    def _sync_value(self) -> None:
        needs_value = self.op.currentText() not in ("IS NULL", "IS NOT NULL")
        self.value.setEnabled(needs_value)
        self.value.setPlaceholderText(
            "значение условия" if needs_value else "не требуется"
        )

    def set_columns(self, columns: list[str]) -> None:
        current = self.column.currentText()
        self.column.clear()
        self.column.addItems(columns or ["—"])
        if current in columns:
            self.column.setCurrentText(current)

    def payload(self) -> dict[str, str] | None:
        column = self.column.currentText()
        if not column or column == "—":
            return None
        return {
            "column": column,
            "op": self.op.currentText(),
            "value": self.value.text().strip(),
            "result": self.result.text(),
        }


class SelectTab(QWidget):
    """Сборка SELECT без ручного SQL: столбцы, фильтры, подзапросы, CASE, группы."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._columns: list[dict] = []
        self._names: list[str] = []
        self._conditions: list[ConditionRow] = []
        self._computed: list[dict] = []
        self._subqueries: list[dict] = []
        self._case_rows: list[CaseBranchRow] = []
        self._rows: list[tuple] = []
        self._headers: list[str] = []
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.addWidget(QLabel("Таблица:"))
        self.table_combo = QComboBox()
        self.table_combo.setMinimumWidth(200)
        top.addWidget(self.table_combo)
        refresh = QPushButton("Обновить структуру")
        top.addWidget(refresh)
        top.addStretch()
        hint = QLabel("Имена столбцов экранируются, значения передаются параметрами.")
        hint.setStyleSheet("color: #777; font-size: 11px;")
        top.addWidget(hint)
        root.addLayout(top)

        body = QSplitter(Qt.Horizontal)
        body.addWidget(self._build_left_panel())
        body.addWidget(self._build_right_panel())
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([320, 900])
        root.addWidget(body, 2)

        self.sql_preview = QPlainTextEdit()
        self.sql_preview.setReadOnly(True)
        self.sql_preview.setFixedHeight(64)
        self.sql_preview.setPlaceholderText("Здесь появится SQL после выполнения.")
        self.sql_preview.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        root.addWidget(self.sql_preview)

        actions = QHBoxLayout()
        self.run_button = QPushButton("Выполнить запрос")
        self.run_button.setDefault(True)
        clear_button = QPushButton("Сбросить")
        self.export_button = QPushButton("Экспорт CSV")
        actions.addWidget(self.run_button)
        actions.addWidget(clear_button)
        actions.addWidget(self.export_button)
        actions.addStretch()
        self.status = QLabel("Выберите столбцы и нажмите «Выполнить запрос».")
        self.status.setStyleSheet("color: #555;")
        actions.addWidget(self.status)
        root.addLayout(actions)

        self.result = QTableWidget(0, 0)
        self.result.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result.setAlternatingRowColors(True)
        self.result.setWordWrap(False)
        self.result.verticalHeader().setVisible(False)
        self.result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        root.addWidget(self.result, 3)

        refresh.clicked.connect(lambda: self.reload())
        self.table_combo.currentTextChanged.connect(lambda _: self._load_columns())
        self.run_button.clicked.connect(self.execute)
        clear_button.clicked.connect(self._reset)
        self.export_button.clicked.connect(self._export_csv)

        self._add_condition(enabled=False)
        self._add_case_branch()
        self._sync_group_mode()
        self.reload()

    # ------------------------------------------------------------------
    # Построение панелей
    # ------------------------------------------------------------------
    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        columns_box = QGroupBox("Столбцы для вывода")
        columns_layout = QVBoxLayout(columns_box)
        self.columns_list = QListWidget()
        self.columns_list.setMinimumHeight(150)
        columns_layout.addWidget(self.columns_list)
        layout.addWidget(columns_box)

        aggregates_box = QGroupBox("Агрегатные функции")
        aggregates_layout = QVBoxLayout(aggregates_box)
        row = QHBoxLayout()
        self.agg_func = QComboBox()
        self.agg_func.addItems(sb.AGGREGATES)
        self.agg_column = QComboBox()
        self.agg_column.setMinimumWidth(120)
        add_button = QPushButton("Добавить")
        row.addWidget(self.agg_func)
        row.addWidget(self.agg_column, 1)
        row.addWidget(add_button)
        aggregates_layout.addLayout(row)
        self.agg_list = QListWidget()
        self.agg_list.setMinimumHeight(70)
        aggregates_layout.addWidget(self.agg_list)
        remove_button = QPushButton("Убрать выбранный агрегат")
        remove_button.clicked.connect(self._remove_aggregate)
        aggregates_layout.addWidget(remove_button)
        layout.addWidget(aggregates_box)
        layout.addStretch()

        add_button.clicked.connect(self._add_aggregate)
        self.agg_func.currentTextChanged.connect(lambda _: self._sync_agg_columns())
        return panel

    def _build_right_panel(self) -> QWidget:
        tabs = QTabWidget()

        # --- WHERE и поиск ---
        where_page = QWidget()
        where_layout = QVBoxLayout(where_page)
        where_layout.setContentsMargins(8, 8, 8, 8)
        where_layout.setSpacing(8)

        conditions_box = QGroupBox("Условия WHERE (объединяются через AND)")
        conditions_layout = QVBoxLayout(conditions_box)
        self.conditions_host = QWidget()
        self.conditions_layout = QVBoxLayout(self.conditions_host)
        self.conditions_layout.setContentsMargins(0, 0, 0, 0)
        self.conditions_layout.setSpacing(4)
        self.conditions_layout.addStretch()
        conditions_layout.addWidget(self.conditions_host)
        add_condition = QPushButton("Добавить условие")
        add_condition.clicked.connect(lambda: self._add_condition())
        conditions_layout.addWidget(add_condition)
        where_layout.addWidget(conditions_box)

        search_box = QGroupBox("Поиск по тексту: LIKE и POSIX-регулярные выражения")
        search_form = QFormLayout(search_box)
        self.search_check = QCheckBox("Включить поиск")
        self.search_column = QComboBox()
        self.search_mode = QComboBox()
        self.search_mode.addItems(sb.SEARCH_MODES)
        self.search_pattern = QLineEdit()
        self.search_pattern.setPlaceholderText("%DDoS%  или  ^CNN.*$")
        search_form.addRow(self.search_check)
        search_form.addRow("Столбец", self.search_column)
        search_form.addRow("Вид поиска", self.search_mode)
        search_form.addRow("Шаблон", self.search_pattern)
        note = QLabel(
            "LIKE — символы % и _; ~ и ~* — регулярные выражения "
            "(~* без учёта регистра); !~ и !~* — отрицание."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        search_form.addRow(note)
        where_layout.addWidget(search_box)
        where_layout.addStretch()
        tabs.addTab(where_page, "WHERE и поиск")
        tabs.addTab(self._build_subquery_tab(), "Подзапросы")

        # --- HAVING и GROUP BY ---
        having_page = QWidget()
        having_layout = QVBoxLayout(having_page)
        having_layout.setContentsMargins(8, 8, 8, 8)
        having_layout.setSpacing(8)

        group_box = QGroupBox("Группировка: GROUP BY / ROLLUP / CUBE / GROUPING SETS")
        group_layout = QVBoxLayout(group_box)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Режим:"))
        self.group_mode = QComboBox()
        self.group_mode.addItems(sb.GROUP_MODES)
        mode_row.addWidget(self.group_mode)
        mode_row.addStretch()
        group_layout.addLayout(mode_row)

        self.group_list = QListWidget()
        self.group_list.setFixedHeight(110)
        group_layout.addWidget(self.group_list)

        self.sets_box = QWidget()
        sets_layout = QVBoxLayout(self.sets_box)
        sets_layout.setContentsMargins(0, 4, 0, 0)
        self.group_sets_list = QListWidget()
        self.group_sets_list.setFixedHeight(64)
        sets_layout.addWidget(self.group_sets_list)
        sets_buttons = QHBoxLayout()
        add_set = QPushButton("Добавить набор из отмеченных")
        add_empty = QPushButton("Добавить пустой набор")
        remove_set = QPushButton("Удалить набор")
        sets_buttons.addWidget(add_set)
        sets_buttons.addWidget(add_empty)
        sets_buttons.addWidget(remove_set)
        sets_layout.addLayout(sets_buttons)
        group_layout.addWidget(self.sets_box)
        having_layout.addWidget(group_box)

        having_form_widget = QWidget()
        having_form = QFormLayout(having_form_widget)
        having_form.setContentsMargins(0, 0, 0, 0)
        self.having_check = QCheckBox("Включить HAVING")
        self.having_func = QComboBox()
        self.having_func.addItems(sb.AGGREGATES)
        self.having_column = QComboBox()
        self.having_op = QComboBox()
        self.having_op.addItems(list(sb.COMPARISONS))
        self.having_value = QLineEdit()
        self.having_value.setPlaceholderText("например, 1")
        having_form.addRow(self.having_check)
        having_form.addRow("Агрегат", self.having_func)
        having_form.addRow("Столбец", self.having_column)
        having_form.addRow("Оператор", self.having_op)
        having_form.addRow("Значение", self.having_value)
        note = QLabel(
            "HAVING фильтрует группы после GROUP BY, например: "
            "COUNT(*) > 1 или AVG(f1_score) >= 0.9."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        having_form.addRow(note)
        having_layout.addWidget(having_form_widget)
        having_layout.addStretch()

        add_set.clicked.connect(lambda: self._add_group_set(False))
        add_empty.clicked.connect(lambda: self._add_group_set(True))
        remove_set.clicked.connect(self._remove_group_set)
        self.group_mode.currentTextChanged.connect(lambda _: self._sync_group_mode())

        having_scroll = QScrollArea()
        having_scroll.setWidgetResizable(True)
        having_scroll.setWidget(having_page)
        tabs.addTab(having_scroll, "Группировка и HAVING")
        tabs.addTab(self._build_expression_tab(), "CASE и NULL")

        # --- ORDER BY и LIMIT ---
        order_page = QWidget()
        order_form = QFormLayout(order_page)
        order_form.setContentsMargins(10, 10, 10, 10)
        self.order_combo = QComboBox()
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["По возрастанию", "По убыванию"])
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 10000)
        self.limit_spin.setValue(0)
        self.limit_spin.setSpecialValueText("без ограничения")
        order_form.addRow("Сортировать по", self.order_combo)
        order_form.addRow("Направление", self.dir_combo)
        order_form.addRow("Ограничить строк", self.limit_spin)
        note = QLabel(
            "ORDER BY задаёт порядок строк, LIMIT ограничивает результат. "
            "Эти настройки применяются после фильтров и группировки."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        order_form.addRow(note)
        tabs.addTab(order_page, "Сортировка и лимит")

        self.right_tabs = tabs
        return tabs

    # ------------------------------------------------------------------
    # Подзапросы (ЛР №3)
    # ------------------------------------------------------------------
    def _build_subquery_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.sub_mode = QComboBox()
        self.sub_mode.addItems(sb.SUBQUERY_MODES)
        self.sub_outer = QComboBox()
        self.sub_op = QComboBox()
        self.sub_op.addItems(list(sb.COMPARISONS))
        self.sub_table = QComboBox()
        self.sub_column = QComboBox()
        self.sub_corr_check = QCheckBox("Коррелированный")
        self.sub_corr_sub = QComboBox()
        self.sub_corr_outer = QComboBox()
        self.sub_inner_column = QComboBox()
        self.sub_inner_op = QComboBox()
        self.sub_inner_op.addItems(
            ["— нет —"] + list(sb.COMPARISONS) + ["IS NULL", "IS NOT NULL"]
        )
        self.sub_inner_value = QLineEdit()
        self.sub_inner_value.setPlaceholderText("значение")

        grid.addWidget(QLabel("Режим:"), 0, 0)
        grid.addWidget(self.sub_mode, 0, 1)
        grid.addWidget(QLabel("Внешний столбец:"), 0, 2)
        grid.addWidget(self.sub_outer, 0, 3)
        grid.addWidget(QLabel("Оператор:"), 0, 4)
        grid.addWidget(self.sub_op, 0, 5)

        grid.addWidget(QLabel("Таблица подзапроса:"), 1, 0)
        grid.addWidget(self.sub_table, 1, 1)
        grid.addWidget(QLabel("Столбец подзапроса:"), 1, 2)
        grid.addWidget(self.sub_column, 1, 3)

        grid.addWidget(self.sub_corr_check, 2, 0)
        grid.addWidget(QLabel("s.столбец:"), 2, 1)
        grid.addWidget(self.sub_corr_sub, 2, 2)
        grid.addWidget(QLabel("= e.столбец:"), 2, 3)
        grid.addWidget(self.sub_corr_outer, 2, 4)

        grid.addWidget(QLabel("Условие внутри:"), 3, 0)
        grid.addWidget(self.sub_inner_column, 3, 1)
        grid.addWidget(self.sub_inner_op, 3, 2)
        grid.addWidget(self.sub_inner_value, 3, 3)
        grid.setColumnStretch(6, 1)
        layout.addLayout(grid)

        buttons = QHBoxLayout()
        add_button = QPushButton("Добавить фильтр-подзапрос")
        remove_button = QPushButton("Удалить выбранный")
        buttons.addWidget(add_button)
        buttons.addWidget(remove_button)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.subquery_list = QListWidget()
        self.subquery_list.setMinimumHeight(70)
        layout.addWidget(self.subquery_list)

        hint = QLabel(
            "EXISTS проверяет наличие строк, ANY/ALL сравнивает внешний столбец "
            "со значениями подзапроса. Коррелированная связь задаёт условие "
            "s.столбец = e.столбец. Пример: EXISTS (SELECT 1 FROM runs AS s "
            "WHERE s.experiment_id = e.experiment_id AND s.f1_score > 0.9)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(hint)
        layout.addStretch()

        self.sub_mode.currentTextChanged.connect(
            lambda _: self._sync_subquery_mode()
        )
        self.sub_corr_check.toggled.connect(lambda _: self._sync_subquery_corr())
        self.sub_table.currentTextChanged.connect(
            lambda _: self._sync_subquery_columns()
        )
        self.sub_inner_op.currentTextChanged.connect(
            lambda _: self._sync_inner_value()
        )
        add_button.clicked.connect(self._add_subquery)
        remove_button.clicked.connect(self._remove_subquery)

        self._sync_subquery_mode()
        self._sync_subquery_corr()
        self._sync_inner_value()
        return page

    def _sync_subquery_mode(self) -> None:
        comparison = self.sub_mode.currentText() in ("ANY", "ALL")
        self.sub_outer.setEnabled(comparison)
        self.sub_op.setEnabled(comparison)

    def _sync_subquery_corr(self) -> None:
        enabled = self.sub_corr_check.isChecked()
        self.sub_corr_sub.setEnabled(enabled)
        self.sub_corr_outer.setEnabled(enabled)

    def _sync_subquery_columns(self) -> None:
        table = self.sub_table.currentText()
        if not table:
            return
        try:
            columns = [column["name"] for column in self.db.list_columns(table)]
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        for combo, placeholder in (
            (self.sub_column, None),
            (self.sub_corr_sub, None),
            (self.sub_inner_column, "— нет —"),
        ):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            if placeholder:
                combo.addItem(placeholder)
            combo.addItems(columns)
            if current in columns:
                combo.setCurrentText(current)
            combo.blockSignals(False)

    def _sync_inner_value(self) -> None:
        op = self.sub_inner_op.currentText()
        self.sub_inner_value.setEnabled(
            op not in ("— нет —", "IS NULL", "IS NOT NULL")
        )

    def _add_subquery(self) -> None:
        inner_column = self.sub_inner_column.currentText()
        if inner_column == "— нет —":
            inner_column = ""
        inner_op = self.sub_inner_op.currentText()
        if inner_op == "— нет —":
            inner_op = ""
        checked = self.sub_corr_check.isChecked()
        spec = {
            "mode": self.sub_mode.currentText(),
            "outer_column": self.sub_outer.currentText(),
            "op": self.sub_op.currentText(),
            "sub_table": self.sub_table.currentText(),
            "sub_column": self.sub_column.currentText(),
            "corr_sub": self.sub_corr_sub.currentText() if checked else "",
            "corr_outer": self.sub_corr_outer.currentText() if checked else "",
            "inner_column": inner_column,
            "inner_op": inner_op,
            "inner_value": self.sub_inner_value.text().strip(),
        }
        try:
            _, text = sb._subquery(spec, [])
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте подзапрос", str(exc))
            return
        self._subqueries.append(spec)
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, spec)
        item.setToolTip(text)
        self.subquery_list.addItem(item)
        self.status.setText("Фильтр-подзапрос добавлен в WHERE.")

    def _remove_subquery(self) -> None:
        row = self.subquery_list.currentRow()
        if row < 0:
            return
        self.subquery_list.takeItem(row)
        if row < len(self._subqueries):
            self._subqueries.pop(row)

    # ------------------------------------------------------------------
    # CASE, COALESCE, NULLIF (ЛР №3)
    # ------------------------------------------------------------------
    def _build_expression_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        case_box = QGroupBox("CASE … WHEN … THEN … ELSE … END")
        case_layout = QVBoxLayout(case_box)
        alias_row = QHBoxLayout()
        alias_row.addWidget(QLabel("Псевдоним:"))
        self.case_alias = QLineEdit("risk_level")
        alias_row.addWidget(self.case_alias, 1)
        case_layout.addLayout(alias_row)

        self.case_branches_host = QWidget()
        self.case_branches_layout = QVBoxLayout(self.case_branches_host)
        self.case_branches_layout.setContentsMargins(0, 0, 0, 0)
        self.case_branches_layout.setSpacing(4)
        self.case_branches_layout.addStretch()
        case_layout.addWidget(self.case_branches_host)

        case_buttons = QHBoxLayout()
        add_branch = QPushButton("Добавить ветку WHEN")
        case_buttons.addWidget(add_branch)
        case_buttons.addWidget(QLabel("ELSE:"))
        self.case_else = QLineEdit("—")
        case_buttons.addWidget(self.case_else, 1)
        self.add_case_button = QPushButton("Добавить CASE")
        case_buttons.addWidget(self.add_case_button)
        case_layout.addLayout(case_buttons)
        layout.addWidget(case_box)

        coalesce_box = QGroupBox("COALESCE — подстановка значения вместо NULL")
        coalesce_form = QFormLayout(coalesce_box)
        self.coalesce_column = QComboBox()
        self.coalesce_value = QLineEdit("—")
        self.coalesce_alias = QLineEdit("filled_value")
        self.add_coalesce_button = QPushButton("Добавить COALESCE")
        coalesce_form.addRow("Столбец", self.coalesce_column)
        coalesce_form.addRow("Чем заменить NULL", self.coalesce_value)
        coalesce_form.addRow("Псевдоним", self.coalesce_alias)
        coalesce_form.addRow(self.add_coalesce_button)
        layout.addWidget(coalesce_box)

        nullif_box = QGroupBox("NULLIF — замена совпадающего значения на NULL")
        nullif_form = QFormLayout(nullif_box)
        self.nullif_column = QComboBox()
        self.nullif_value = QLineEdit("QUEUED")
        self.nullif_alias = QLineEdit("status_null")
        self.add_nullif_button = QPushButton("Добавить NULLIF")
        nullif_form.addRow("Столбец", self.nullif_column)
        nullif_form.addRow("Заменить это значение", self.nullif_value)
        nullif_form.addRow("Псевдоним", self.nullif_alias)
        nullif_form.addRow(self.add_nullif_button)
        layout.addWidget(nullif_box)

        computed_box = QGroupBox("Добавленные вычисляемые столбцы")
        computed_layout = QVBoxLayout(computed_box)
        self.computed_list = QListWidget()
        self.computed_list.setMinimumHeight(70)
        computed_layout.addWidget(self.computed_list)
        remove_computed = QPushButton("Удалить выбранный столбец")
        computed_layout.addWidget(remove_computed)
        layout.addWidget(computed_box)
        layout.addStretch()

        add_branch.clicked.connect(lambda: self._add_case_branch())
        self.add_case_button.clicked.connect(self._add_case)
        self.add_coalesce_button.clicked.connect(self._add_coalesce)
        self.add_nullif_button.clicked.connect(self._add_nullif)
        remove_computed.clicked.connect(self._remove_computed)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _add_case_branch(self) -> None:
        row = CaseBranchRow(self._names)
        row.removed.connect(self._remove_case_branch)
        self._case_rows.append(row)
        self.case_branches_layout.insertWidget(
            self.case_branches_layout.count() - 1, row
        )

    def _remove_case_branch(self, row: CaseBranchRow) -> None:
        if row in self._case_rows:
            self._case_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _append_computed(self, spec: dict, text: str) -> None:
        self._computed.append(spec)
        item = QListWidgetItem(f"{text} AS {spec['alias']}")
        item.setData(Qt.UserRole, spec)
        item.setToolTip(item.text())
        self.computed_list.addItem(item)
        self.status.setText("Вычисляемый столбец добавлен в SELECT.")

    def _add_case(self) -> None:
        alias = self.case_alias.text().strip()
        if not alias:
            QMessageBox.warning(self, "CASE", "Укажите псевдоним вычисляемого столбца.")
            return
        branches = [row.payload() for row in self._case_rows]
        branches = [branch for branch in branches if branch]
        if not branches:
            QMessageBox.warning(self, "CASE", "Добавьте хотя бы одну ветку WHEN.")
            return
        spec = {
            "kind": "case",
            "alias": alias,
            "branches": branches,
            "else_value": self.case_else.text(),
        }
        try:
            _, _, text = sb._computed(spec, [])
        except ValueError as exc:
            QMessageBox.warning(self, "CASE", str(exc))
            return
        self._append_computed(spec, text)

    def _add_coalesce(self) -> None:
        column = self.coalesce_column.currentText()
        if not column:
            QMessageBox.warning(self, "COALESCE", "Выберите столбец.")
            return
        alias = self.coalesce_alias.text().strip() or f"coalesce_{column}"
        spec = {
            "kind": "coalesce",
            "column": column,
            "value": self.coalesce_value.text(),
            "alias": alias,
        }
        try:
            _, _, text = sb._computed(spec, [])
        except ValueError as exc:
            QMessageBox.warning(self, "COALESCE", str(exc))
            return
        self._append_computed(spec, text)

    def _add_nullif(self) -> None:
        column = self.nullif_column.currentText()
        if not column:
            QMessageBox.warning(self, "NULLIF", "Выберите столбец.")
            return
        alias = self.nullif_alias.text().strip() or f"nullif_{column}"
        spec = {
            "kind": "nullif",
            "column": column,
            "value": self.nullif_value.text(),
            "alias": alias,
        }
        try:
            _, _, text = sb._computed(spec, [])
        except ValueError as exc:
            QMessageBox.warning(self, "NULLIF", str(exc))
            return
        self._append_computed(spec, text)

    def _remove_computed(self) -> None:
        row = self.computed_list.currentRow()
        if row < 0:
            return
        self.computed_list.takeItem(row)
        if row < len(self._computed):
            self._computed.pop(row)

    def _refresh_subquery_choices(self) -> None:
        for combo in (self.sub_outer, self.sub_corr_outer):
            current = combo.currentText()
            combo.clear()
            combo.addItems(self._names)
            if current in self._names:
                combo.setCurrentText(current)
        self._sync_subquery_columns()

    def _refresh_expression_choices(self) -> None:
        for combo in (self.coalesce_column, self.nullif_column):
            current = combo.currentText()
            combo.clear()
            combo.addItems(self._names)
            if current in self._names:
                combo.setCurrentText(current)
        for row in self._case_rows:
            row.set_columns(self._names)

    def _sync_group_mode(self) -> None:
        enabled = self.group_mode.currentText() == "GROUPING SETS"
        self.sets_box.setEnabled(enabled)
        self.group_sets_list.setEnabled(enabled)

    def _add_group_set(self, empty: bool) -> None:
        names = [] if empty else self._checked_names(self.group_list)
        text = "(" + ", ".join(names) + ")" if names else "()"
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, names)
        self.group_sets_list.addItem(item)
        self.status.setText(
            "Набор группировки добавлен. Пустой набор () даёт общий итог."
        )

    def _remove_group_set(self) -> None:
        row = self.group_sets_list.currentRow()
        if row >= 0:
            self.group_sets_list.takeItem(row)

    def _group_sets_payload(self) -> list[list[str]]:
        return [
            self.group_sets_list.item(index).data(Qt.UserRole)
            for index in range(self.group_sets_list.count())
        ]

    # ------------------------------------------------------------------
    # Работа с метаданными
    # ------------------------------------------------------------------
    def reload(self) -> None:
        """Перечитывает список таблиц схемы."""
        try:
            tables = self.db.list_tables()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        current = self.table_combo.currentText()
        self._loading = True
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        self.table_combo.addItems(tables)
        if current in tables:
            self.table_combo.setCurrentText(current)
        self.table_combo.blockSignals(False)
        self._loading = False
        self._fill_subquery_tables(tables)
        self._load_columns()

    def _fill_subquery_tables(self, tables: list[str]) -> None:
        current = self.sub_table.currentText()
        self.sub_table.blockSignals(True)
        self.sub_table.clear()
        self.sub_table.addItems(tables)
        if current in tables:
            self.sub_table.setCurrentText(current)
        self.sub_table.blockSignals(False)
        self._sync_subquery_columns()

    def _load_columns(self) -> None:
        if self._loading:
            return
        table = self.table_combo.currentText()
        if not table:
            return
        try:
            self._columns = self.db.list_columns(table)
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self._names = [column["name"] for column in self._columns]
        self._loading = True

        self.columns_list.clear()
        for index, name in enumerate(self._names):
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if index < min(4, len(self._names)) else Qt.Unchecked)
            self.columns_list.addItem(item)

        self.group_list.clear()
        for name in self._names:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.group_list.addItem(item)
        self.group_sets_list.clear()

        self._sync_agg_columns()
        self.search_column.clear()
        self.search_column.addItems(self._names)
        self.having_column.clear()
        self.having_column.addItem("*")
        self.having_column.addItems(self._names)

        self.order_combo.clear()
        self.order_combo.addItem("— не задавать —", None)
        for name in self._names:
            self.order_combo.addItem(name, name)

        for row in self._conditions:
            row.set_columns(self._names)

        self._loading = False
        self._refresh_subquery_choices()
        self._refresh_expression_choices()
        self._clear_result()
        self.status.setText(f"Таблица «{table}»: столбцов — {len(self._names)}.")

    def _sync_agg_columns(self) -> None:
        func = self.agg_func.currentText()
        current = self.agg_column.currentText()
        self.agg_column.blockSignals(True)
        self.agg_column.clear()
        if func == "COUNT":
            self.agg_column.addItem("*")
        self.agg_column.addItems(self._names)
        if current and self.agg_column.findText(current) >= 0:
            self.agg_column.setCurrentText(current)
        self.agg_column.blockSignals(False)

    # ------------------------------------------------------------------
    # Условия и агрегаты
    # ------------------------------------------------------------------
    def _add_condition(self, enabled: bool = True) -> None:
        row = ConditionRow(self._names)
        row.enable.setChecked(enabled)
        row.removed.connect(self._remove_condition)
        self._conditions.append(row)
        self.conditions_layout.insertWidget(self.conditions_layout.count() - 1, row)

    def _remove_condition(self, row: ConditionRow) -> None:
        if row in self._conditions:
            self._conditions.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _add_aggregate(self) -> None:
        func = self.agg_func.currentText()
        column = self.agg_column.currentText()
        if not column:
            return
        payload = {"func": func, "column": column}
        for index in range(self.agg_list.count()):
            if self.agg_list.item(index).data(Qt.UserRole) == payload:
                QMessageBox.information(self, "Агрегат", "Такой агрегат уже добавлен.")
                return
        item = QListWidgetItem(f"{func}({column if column != '*' else '*'})")
        item.setData(Qt.UserRole, payload)
        self.agg_list.addItem(item)
        self.status.setText("Агрегат добавлен — при необходимости задайте GROUP BY.")

    def _remove_aggregate(self) -> None:
        row = self.agg_list.currentRow()
        if row >= 0:
            self.agg_list.takeItem(row)

    # ------------------------------------------------------------------
    # Выполнение
    # ------------------------------------------------------------------
    def _checked_names(self, widget: QListWidget) -> list[str]:
        return [
            widget.item(index).data(Qt.UserRole)
            for index in range(widget.count())
            if widget.item(index).checkState() == Qt.Checked
        ]

    def _build(self):
        table = self.table_combo.currentText()
        if not table:
            raise ValueError("Схема пуста: сначала создайте таблицы.")

        aggregates = [
            self.agg_list.item(index).data(Qt.UserRole)
            for index in range(self.agg_list.count())
        ]
        conditions = [row.payload() for row in self._conditions]
        conditions = [condition for condition in conditions if condition]

        search = None
        if self.search_check.isChecked():
            search = {
                "column": self.search_column.currentText(),
                "mode": self.search_mode.currentText(),
                "pattern": self.search_pattern.text(),
            }

        having = None
        if self.having_check.isChecked():
            having = {
                "func": self.having_func.currentText(),
                "column": self.having_column.currentText(),
                "op": self.having_op.currentText(),
                "value": self.having_value.text().strip(),
            }

        return sb.build_select(
            table=table,
            columns=self._checked_names(self.columns_list),
            aggregates=aggregates,
            conditions=conditions,
            search=search,
            group_by=self._checked_names(self.group_list),
            having=having,
            order_by=self.order_combo.currentData(),
            descending=self.dir_combo.currentIndex() == 1,
            limit=self.limit_spin.value() or None,
            computed=self._computed,
            subqueries=self._subqueries,
            group_mode=self.group_mode.currentText(),
            group_sets=self._group_sets_payload(),
        )

    def execute(self) -> None:
        try:
            query, params, text = self._build()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте запрос", str(exc))
            return
        self.sql_preview.setPlainText(text)
        try:
            headers, rows, preview = self.db.run_query(
                query, params, action="конструктор SELECT"
            )
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self._headers = headers
        self._rows = rows
        self._fill_result(headers, rows)
        self.status.setText(
            f"Строк в результате: {len(rows)}. Столбцов: {len(headers)}."
        )

    def _fill_result(self, headers: list[str], rows: list[tuple]) -> None:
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

    def _clear_result(self) -> None:
        self.result.clear()
        self.result.setRowCount(0)
        self.result.setColumnCount(0)
        self._rows = []
        self._headers = []

    def _reset(self) -> None:
        for row in list(self._conditions):
            self._remove_condition(row)
        self._add_condition(enabled=False)
        self.agg_list.clear()
        self._loading = True
        for widget in (self.columns_list, self.group_list):
            for index in range(widget.count()):
                widget.item(index).setCheckState(Qt.Unchecked)
        self._loading = False
        self.search_check.setChecked(False)
        self.having_check.setChecked(False)
        self.order_combo.setCurrentIndex(0)
        self.dir_combo.setCurrentIndex(0)
        self.limit_spin.setValue(0)
        self._computed.clear()
        self.computed_list.clear()
        self._subqueries.clear()
        self.subquery_list.clear()
        self.group_sets_list.clear()
        self.group_mode.setCurrentIndex(0)
        self._sync_group_mode()
        for row in list(self._case_rows):
            self._remove_case_branch(row)
        self._add_case_branch()
        self.sql_preview.clear()
        self._clear_result()
        self.status.setText("Настройки сброшены.")

    def _export_csv(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Экспорт", "Таблица пуста — нечего сохранять.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить результат", "select.csv", "CSV (*.csv)"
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
