"""Окно изменения структуры БД через ALTER TABLE (ЛР №2, п. 1)."""

from __future__ import annotations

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
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from db import ALLOWED_TYPES, REFERENTIAL_ACTIONS, Database
from ui_helpers import show_db_error


class StructureEditorDialog(QDialog):
    ACTIONS = (
        ("Добавить столбец", "add_column"),
        ("Удалить столбец", "drop_column"),
        ("Переименовать таблицу", "rename_table"),
        ("Переименовать столбец", "rename_column"),
        ("Изменить тип столбца", "change_type"),
        ("Установить / снять NOT NULL", "not_null"),
        ("Добавить CHECK", "add_check"),
        ("Добавить UNIQUE", "add_unique"),
        ("Добавить FOREIGN KEY", "add_fk"),
        ("Удалить ограничение", "drop_constraint"),
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._tables: list[str] = []
        self._columns: list[str] = []
        self._loading = False

        self.setWindowTitle("Структура БД — ALTER TABLE")
        self.resize(1150, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        title = QLabel("Изменение структуры базы данных (ALTER TABLE)")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        top = QHBoxLayout()
        top.addWidget(QLabel("Таблица:"))
        self.table_combo = QComboBox()
        self.table_combo.setMinimumWidth(220)
        top.addWidget(self.table_combo)
        refresh = QPushButton("Обновить")
        top.addWidget(refresh)
        top.addStretch()
        hint = QLabel("Каждая операция выполняется одной транзакцией.")
        hint.setStyleSheet("color: #777; font-size: 11px;")
        top.addWidget(hint)
        root.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_structure_view())
        splitter.addWidget(self._build_action_panel())
        splitter.setSizes([560, 560])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.result_label = QLabel("Выберите операцию и нажмите «Выполнить».")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_label.setStyleSheet("color: #555;")
        bottom.addWidget(self.result_label, 1)
        close_button = QPushButton("Закрыть")
        bottom.addWidget(close_button)
        root.addLayout(bottom)

        close_button.clicked.connect(self.accept)
        refresh.clicked.connect(self.reload)
        self.table_combo.currentTextChanged.connect(lambda _: self._load_metadata())
        self.action_combo.currentIndexChanged.connect(self._stack.setCurrentIndex)
        self.run_button.clicked.connect(self._execute)
        self.ref_table_combo.currentTextChanged.connect(
            lambda _: self._fill_ref_columns()
        )

        self.reload()

    # ------------------------------------------------------------------
    # Левая часть: текущая структура
    # ------------------------------------------------------------------
    def _build_structure_view(self) -> QWidget:
        tabs = QTabWidget()

        columns_page = QWidget()
        columns_layout = QVBoxLayout(columns_page)
        self.columns_table = QTableWidget(0, 4)
        self.columns_table.setHorizontalHeaderLabels(("Столбец", "Тип", "NULL?", "По умолчанию"))
        self.columns_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.columns_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.columns_table.verticalHeader().setVisible(False)
        columns_header = self.columns_table.horizontalHeader()
        columns_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        columns_header.setSectionResizeMode(3, QHeaderView.Stretch)
        columns_layout.addWidget(self.columns_table)
        tabs.addTab(columns_page, "Столбцы")

        constraints_page = QWidget()
        constraints_layout = QVBoxLayout(constraints_page)
        self.constraints_table = QTableWidget(0, 3)
        self.constraints_table.setHorizontalHeaderLabels(("Имя", "Вид", "Определение"))
        self.constraints_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.constraints_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.constraints_table.verticalHeader().setVisible(False)
        self.constraints_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.constraints_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        constraints_layout.addWidget(self.constraints_table)
        tabs.addTab(constraints_page, "Ограничения")

        return tabs

    # ------------------------------------------------------------------
    # Правая часть: операция
    # ------------------------------------------------------------------
    def _build_action_panel(self) -> QWidget:
        box = QGroupBox("Операция ALTER TABLE")
        layout = QVBoxLayout(box)

        self.action_combo = QComboBox()
        for title, key in self.ACTIONS:
            self.action_combo.addItem(title, key)
        layout.addWidget(self.action_combo)

        self._stack = QStackedWidget()
        self._build_pages()
        layout.addWidget(self._stack, 1)

        self.run_button = QPushButton("Выполнить")
        self.run_button.setDefault(True)
        layout.addWidget(self.run_button)
        return box

    def _form_page(self) -> tuple[QWidget, QFormLayout]:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(8, 8, 8, 8)
        form.setSpacing(8)
        return page, form

    def _build_pages(self) -> None:
        # 0. добавить столбец
        page, form = self._form_page()
        self.new_column_name = QLineEdit()
        self.new_column_name.setPlaceholderText("например, detected_by")
        self.new_column_type = QComboBox()
        self.new_column_type.addItems(ALLOWED_TYPES)
        self.new_column_type.setCurrentText("TEXT")
        self.new_column_not_null = QCheckBox("NOT NULL")
        self.new_column_default = QLineEdit()
        self.new_column_default.setPlaceholderText("необязательно: значение по умолчанию")
        form.addRow("Имя столбца *", self.new_column_name)
        form.addRow("Тип данных *", self.new_column_type)
        form.addRow("Ограничение", self.new_column_not_null)
        form.addRow("DEFAULT", self.new_column_default)
        self._stack.addWidget(page)

        # 1. удалить столбец
        page, form = self._form_page()
        self.drop_column_combo = QComboBox()
        self.drop_column_cascade = QCheckBox("CASCADE (удалить зависимые объекты)")
        form.addRow("Столбец *", self.drop_column_combo)
        form.addRow("", self.drop_column_cascade)
        self._stack.addWidget(page)

        # 2. переименовать таблицу
        page, form = self._form_page()
        self.rename_table_edit = QLineEdit()
        self.rename_table_edit.setPlaceholderText("новое_имя_таблицы")
        self.rename_table_hint = QLabel()
        self.rename_table_hint.setStyleSheet("color: #777;")
        form.addRow("Новое имя *", self.rename_table_edit)
        form.addRow(self.rename_table_hint)
        self._stack.addWidget(page)

        # 3. переименовать столбец
        page, form = self._form_page()
        self.rename_column_combo = QComboBox()
        self.rename_column_edit = QLineEdit()
        self.rename_column_edit.setPlaceholderText("новое_имя_столбца")
        form.addRow("Столбец *", self.rename_column_combo)
        form.addRow("Новое имя *", self.rename_column_edit)
        self._stack.addWidget(page)

        # 4. изменить тип
        page, form = self._form_page()
        self.type_column_combo = QComboBox()
        self.type_new_combo = QComboBox()
        self.type_new_combo.addItems(ALLOWED_TYPES)
        form.addRow("Столбец *", self.type_column_combo)
        form.addRow("Новый тип *", self.type_new_combo)
        note = QLabel(
            "Оператор выполняется как ALTER COLUMN … TYPE … USING столбец::тип, "
            "поэтому существующие значения преобразуются явно."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow(note)
        self._stack.addWidget(page)

        # 5. NOT NULL
        page, form = self._form_page()
        self.nullable_column_combo = QComboBox()
        self.nullable_mode = QComboBox()
        self.nullable_mode.addItems(["SET NOT NULL", "DROP NOT NULL"])
        form.addRow("Столбец *", self.nullable_column_combo)
        form.addRow("Действие *", self.nullable_mode)
        self._stack.addWidget(page)

        # 6. CHECK
        page, form = self._form_page()
        self.check_name = QLineEdit("chk_custom")
        self.check_expression = QLineEdit()
        self.check_expression.setPlaceholderText("например: latency_ms >= 0")
        form.addRow("Имя ограничения *", self.check_name)
        form.addRow("Условие CHECK *", self.check_expression)
        self._stack.addWidget(page)

        # 7. UNIQUE
        page, form = self._form_page()
        self.unique_name = QLineEdit("uq_custom")
        self.unique_columns = QListWidget()
        self.unique_columns.setMinimumHeight(120)
        form.addRow("Имя ограничения *", self.unique_name)
        form.addRow("Столбцы *", self.unique_columns)
        self._stack.addWidget(page)

        # 8. FOREIGN KEY
        page, form = self._form_page()
        self.fk_name = QLineEdit("fk_custom")
        self.fk_columns = QListWidget()
        self.fk_columns.setMaximumHeight(90)
        self.ref_table_combo = QComboBox()
        self.ref_columns = QListWidget()
        self.ref_columns.setMaximumHeight(90)
        self.fk_on_delete = QComboBox()
        self.fk_on_delete.addItems(REFERENTIAL_ACTIONS)
        self.fk_on_delete.setCurrentText("RESTRICT")
        self.fk_on_update = QComboBox()
        self.fk_on_update.addItems(REFERENTIAL_ACTIONS)
        self.fk_on_update.setCurrentText("CASCADE")
        form.addRow("Имя ограничения *", self.fk_name)
        form.addRow("Столбцы таблицы *", self.fk_columns)
        form.addRow("Ссылается на таблицу *", self.ref_table_combo)
        form.addRow("Столбцы таблицы-цели *", self.ref_columns)
        form.addRow("ON DELETE", self.fk_on_delete)
        form.addRow("ON UPDATE", self.fk_on_update)
        note = QLabel(
            "Отметьте столбцы в одинаковом порядке слева и справа: "
            "внешний ключ связывает их попарно."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow(note)
        self._stack.addWidget(page)

        # 9. удалить ограничение
        page, form = self._form_page()
        self.constraint_combo = QComboBox()
        self.constraint_cascade = QCheckBox("CASCADE (удалить зависимые объекты)")
        form.addRow("Ограничение *", self.constraint_combo)
        form.addRow("", self.constraint_cascade)
        self._stack.addWidget(page)

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------
    def reload(self) -> None:
        try:
            self._tables = self.db.list_tables()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        current = self.table_combo.currentText()
        self._loading = True
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        self.table_combo.addItems(self._tables)
        if current in self._tables:
            self.table_combo.setCurrentText(current)
        self.table_combo.blockSignals(False)
        self._loading = False
        self._load_metadata()

    def _load_metadata(self) -> None:
        if self._loading:
            return
        table = self.table_combo.currentText()
        if not table:
            return
        try:
            columns = self.db.list_columns(table)
            constraints = self.db.list_constraints(table)
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self._columns = [column["name"] for column in columns]
        self._refresh_type_choices()

        self.columns_table.setRowCount(0)
        self.columns_table.setRowCount(len(columns))
        for row, column in enumerate(columns):
            values = (
                column["name"],
                column["type"],
                "да" if column["nullable"] else "нет",
                column["default"] or "—",
            )
            for index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.columns_table.setItem(row, index, item)

        self.constraints_table.setRowCount(0)
        self.constraints_table.setRowCount(len(constraints))
        for row, constraint in enumerate(constraints):
            values = (constraint["name"], constraint["type"], constraint["definition"])
            for index, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.constraints_table.setItem(row, index, item)

        for combo in (
            self.drop_column_combo,
            self.rename_column_combo,
            self.type_column_combo,
            self.nullable_column_combo,
        ):
            current = combo.currentText()
            combo.clear()
            combo.addItems(self._columns)
            if current in self._columns:
                combo.setCurrentText(current)

        self._fill_checkable_list(self.unique_columns, self._columns)
        self._fill_checkable_list(self.fk_columns, self._columns)

        self.constraint_combo.clear()
        for constraint in constraints:
            self.constraint_combo.addItem(
                f"{constraint['name']} — {constraint['type']}", constraint["name"]
            )

        self.rename_table_hint.setText(f"Текущее имя: {table}")

        ref_current = self.ref_table_combo.currentText()
        self.ref_table_combo.blockSignals(True)
        self.ref_table_combo.clear()
        self.ref_table_combo.addItems(self._tables)
        if ref_current in self._tables:
            self.ref_table_combo.setCurrentText(ref_current)
        self.ref_table_combo.blockSignals(False)
        self._fill_ref_columns()

        self.result_label.setText(
            f"Таблица «{table}»: столбцов — {len(columns)}, ограничений — {len(constraints)}."
        )

    def _refresh_type_choices(self) -> None:
        """Добавляет в списки типов пользовательские типы схемы (ЛР №3)."""
        types = list(ALLOWED_TYPES)
        try:
            for type_info in self.db.list_user_types():
                if type_info["name"] not in types:
                    types.append(type_info["name"])
        except psycopg2.Error:
            pass
        for combo in (self.new_column_type, self.type_new_combo):
            current = combo.currentText()
            combo.clear()
            combo.addItems(types)
            if current in types:
                combo.setCurrentText(current)

    @staticmethod
    def _fill_checkable_list(widget: QListWidget, values: list[str]) -> None:
        widget.clear()
        for value in values:
            item = QListWidgetItem(value)
            item.setData(Qt.UserRole, value)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            widget.addItem(item)

    def _fill_ref_columns(self) -> None:
        table = self.ref_table_combo.currentText()
        if not table:
            return
        try:
            columns = [column["name"] for column in self.db.list_columns(table)]
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        self._fill_checkable_list(self.ref_columns, columns)

    def _checked(self, widget: QListWidget) -> list[str]:
        return [
            widget.item(index).data(Qt.UserRole)
            for index in range(widget.count())
            if widget.item(index).checkState() == Qt.Checked
        ]

    # ------------------------------------------------------------------
    # Выполнение
    # ------------------------------------------------------------------
    def _execute(self) -> None:
        table = self.table_combo.currentText()
        if not table:
            QMessageBox.warning(self, "Нет таблицы", "Сначала создайте схему и таблицы.")
            return
        action = self.action_combo.currentData()

        try:
            if action == "add_column":
                sql_text = self.db.alter_add_column(
                    table,
                    self.new_column_name.text().strip(),
                    self.new_column_type.currentText(),
                    self.new_column_not_null.isChecked(),
                    self.new_column_default.text().strip() or None,
                )
            elif action == "drop_column":
                sql_text = self.db.alter_drop_column(
                    table,
                    self.drop_column_combo.currentText(),
                    self.drop_column_cascade.isChecked(),
                )
            elif action == "rename_table":
                sql_text = self.db.alter_rename_table(
                    table, self.rename_table_edit.text().strip()
                )
            elif action == "rename_column":
                sql_text = self.db.alter_rename_column(
                    table,
                    self.rename_column_combo.currentText(),
                    self.rename_column_edit.text().strip(),
                )
            elif action == "change_type":
                sql_text = self.db.alter_column_type(
                    table,
                    self.type_column_combo.currentText(),
                    self.type_new_combo.currentText(),
                )
            elif action == "not_null":
                sql_text = self.db.alter_nullable(
                    table,
                    self.nullable_column_combo.currentText(),
                    self.nullable_mode.currentText() == "SET NOT NULL",
                )
            elif action == "add_check":
                sql_text = self.db.alter_add_check(
                    table,
                    self.check_name.text().strip(),
                    self.check_expression.text(),
                )
            elif action == "add_unique":
                sql_text = self.db.alter_add_unique(
                    table,
                    self.unique_name.text().strip(),
                    self._checked(self.unique_columns),
                )
            elif action == "add_fk":
                sql_text = self.db.alter_add_foreign_key(
                    table,
                    self.fk_name.text().strip(),
                    self._checked(self.fk_columns),
                    self.ref_table_combo.currentText(),
                    self._checked(self.ref_columns),
                    self.fk_on_delete.currentText(),
                    self.fk_on_update.currentText(),
                )
            else:
                constraint_name = self.constraint_combo.currentData()
                if not constraint_name:
                    raise ValueError("Выберите ограничение для удаления.")
                sql_text = self.db.alter_drop_constraint(
                    table,
                    constraint_name,
                    self.constraint_cascade.isChecked(),
                )
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте параметры", str(exc))
            return
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Ошибка", str(exc))
            return

        self.result_label.setText(f"Выполнено: {sql_text}")
        QMessageBox.information(self, "Структура изменена", f"Выполнен оператор:\n\n{sql_text}")
        self.reload()
