"""Модуль пользовательских типов данных (ЛР №3, п. 2).

Позволяет без ручного SQL:
* просматривать ENUM и составные типы схемы;
* создавать ENUM и составные типы;
* создавать таблицы с пользовательскими типами;
* добавлять значения в ENUM, переименовывать и удалять типы.
"""

from __future__ import annotations

import psycopg2
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db import ALLOWED_TYPES, Database
from ui_helpers import show_db_error


class FieldRow(QWidget):
    """Строка составного типа: имя поля и тип."""

    removed = Signal(object)

    def __init__(self, type_items: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("имя поля")
        self.type_combo = QComboBox()
        self.type_combo.addItems(type_items)
        remove = QPushButton("×")
        remove.setFixedWidth(28)
        remove.clicked.connect(lambda: self.removed.emit(self))
        layout.addWidget(self.name_edit, 1)
        layout.addWidget(self.type_combo, 1)
        layout.addWidget(remove)

    def set_types(self, items: list[str]) -> None:
        current = self.type_combo.currentText()
        self.type_combo.clear()
        self.type_combo.addItems(items)
        if current in items:
            self.type_combo.setCurrentText(current)

    def payload(self) -> dict[str, str] | None:
        name = self.name_edit.text().strip()
        if not name:
            return None
        return {"name": name, "type": self.type_combo.currentText()}


class ColumnRow(QWidget):
    """Строка новой таблицы: имя, тип, NOT NULL, PRIMARY KEY."""

    removed = Signal(object)

    def __init__(self, type_items: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("имя столбца")
        self.type_combo = QComboBox()
        self.type_combo.addItems(type_items)
        self.not_null = QCheckBox("NOT NULL")
        self.primary_key = QCheckBox("PK")
        remove = QPushButton("×")
        remove.setFixedWidth(28)
        remove.clicked.connect(lambda: self.removed.emit(self))
        layout.addWidget(self.name_edit, 1)
        layout.addWidget(self.type_combo, 1)
        layout.addWidget(self.not_null)
        layout.addWidget(self.primary_key)
        layout.addWidget(remove)

    def set_types(self, items: list[str]) -> None:
        current = self.type_combo.currentText()
        self.type_combo.clear()
        self.type_combo.addItems(items)
        if current in items:
            self.type_combo.setCurrentText(current)

    def payload(self) -> dict[str, object] | None:
        name = self.name_edit.text().strip()
        if not name:
            return None
        return {
            "name": name,
            "type": self.type_combo.currentText(),
            "not_null": self.not_null.isChecked(),
            "pk": self.primary_key.isChecked(),
        }


class TypesManagerDialog(QDialog):
    ACTIONS = (
        ("Создать ENUM", "enum"),
        ("Создать составной тип", "composite"),
        ("Создать таблицу с типами", "table"),
        ("Изменить существующий тип", "modify"),
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._types: list[dict[str, str]] = []
        self._field_rows: list[FieldRow] = []
        self._column_rows: list[ColumnRow] = []

        self.setWindowTitle("Пользовательские типы данных")
        self.resize(1080, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        title = QLabel("Пользовательские типы данных (ENUM и составные типы)")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_types_panel())
        splitter.addWidget(self._build_action_panel())
        splitter.setSizes([420, 640])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.result_label = QLabel("Выберите действие и нажмите «Выполнить».")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.result_label.setStyleSheet("color: #555;")
        bottom.addWidget(self.result_label, 1)
        close_button = QPushButton("Закрыть")
        bottom.addWidget(close_button)
        root.addLayout(bottom)

        close_button.clicked.connect(self.accept)
        self.action_combo.currentIndexChanged.connect(self._stack.setCurrentIndex)
        self.modify_combo.currentIndexChanged.connect(self._sync_modify)
        self.run_button.clicked.connect(self._execute)
        self._sync_modify()
        self.reload()

    # ------------------------------------------------------------------
    # Левая часть: список типов
    # ------------------------------------------------------------------
    def _build_types_panel(self) -> QWidget:
        box = QGroupBox("Типы схемы ddos_lab")
        layout = QVBoxLayout(box)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(("Тип", "Состав"))
        self.tree.setColumnWidth(0, 190)
        self.tree.header().setStretchLastSection(True)
        self.tree.currentItemChanged.connect(lambda *_: self._show_details())
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        refresh = QPushButton("Обновить список")
        refresh.clicked.connect(lambda: self.reload())
        buttons.addWidget(refresh)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.details = QLabel("Выберите тип, чтобы увидеть состав.")
        self.details.setWordWrap(True)
        self.details.setStyleSheet("color: #555;")
        layout.addWidget(self.details)
        return box

    # ------------------------------------------------------------------
    # Правая часть: операции
    # ------------------------------------------------------------------
    def _build_action_panel(self) -> QWidget:
        box = QGroupBox("Операция")
        layout = QVBoxLayout(box)

        self.action_combo = QComboBox()
        for title, key in self.ACTIONS:
            self.action_combo.addItem(title, key)
        layout.addWidget(self.action_combo)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_enum_page())
        self._stack.addWidget(self._build_composite_page())
        self._stack.addWidget(self._build_table_page())
        self._stack.addWidget(self._build_modify_page())
        layout.addWidget(self._stack, 1)

        self.run_button = QPushButton("Выполнить")
        self.run_button.setDefault(True)
        layout.addWidget(self.run_button)
        return box

    def _build_enum_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.enum_name = QLineEdit()
        self.enum_name.setPlaceholderText("например, threat_level")
        self.enum_values = QLineEdit()
        self.enum_values.setPlaceholderText("low, medium, high")
        form.addRow("Имя ENUM *", self.enum_name)
        form.addRow("Значения через запятую *", self.enum_values)
        note = QLabel(
            "Будет выполнено CREATE TYPE … AS ENUM (…). Значения передаются "
            "параметрами и не могут изменить текст SQL."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow(note)
        return page

    def _build_composite_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.composite_name = QLineEdit()
        self.composite_name.setPlaceholderText("например, attack_location")
        form.addRow("Имя составного типа *", self.composite_name)
        layout.addLayout(form)

        self.fields_host = QWidget()
        self.fields_layout = QVBoxLayout(self.fields_host)
        self.fields_layout.setContentsMargins(0, 0, 0, 0)
        self.fields_layout.setSpacing(4)
        self.fields_layout.addStretch()
        layout.addWidget(self.fields_host, 1)

        add_field = QPushButton("Добавить поле")
        add_field.clicked.connect(lambda: self._add_field_row())
        layout.addWidget(add_field)
        note = QLabel(
            "Поля могут иметь встроенные и уже созданные пользовательские типы."
        )
        note.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(note)
        return page

    def _build_table_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.table_name = QLineEdit()
        self.table_name.setPlaceholderText("например, threat_events")
        form.addRow("Имя новой таблицы *", self.table_name)
        layout.addLayout(form)

        self.columns_host = QWidget()
        self.columns_layout = QVBoxLayout(self.columns_host)
        self.columns_layout.setContentsMargins(0, 0, 0, 0)
        self.columns_layout.setSpacing(4)
        self.columns_layout.addStretch()
        layout.addWidget(self.columns_host, 1)

        add_column = QPushButton("Добавить столбец")
        add_column.clicked.connect(lambda: self._add_column_row())
        layout.addWidget(add_column)
        note = QLabel(
            "Столбцам можно назначить пользовательский тип — так проверяется "
            "использование CREATE TYPE при создании таблиц."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(note)
        return page

    def _build_modify_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.modify_combo = QComboBox()
        self.modify_combo.addItems(
            ("Добавить значение ENUM", "Переименовать тип", "Удалить тип")
        )
        self.modify_type = QComboBox()
        self.modify_value = QLineEdit()
        self.modify_value.setPlaceholderText("новое значение ENUM")
        self.modify_cascade = QCheckBox("CASCADE при удалении")
        self.modify_hint = QLabel()
        self.modify_hint.setWordWrap(True)
        self.modify_hint.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow("Действие", self.modify_combo)
        form.addRow("Тип *", self.modify_type)
        form.addRow("Значение / новое имя *", self.modify_value)
        form.addRow("", self.modify_cascade)
        form.addRow(self.modify_hint)
        return page

    # ------------------------------------------------------------------
    # Данные
    # ------------------------------------------------------------------
    def reload(self) -> None:
        try:
            self._types = self.db.list_user_types()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self.tree.clear()
        groups = {"ENUM": QTreeWidgetItem(["ENUM", ""]), "COMPOSITE": QTreeWidgetItem(["Составные", ""])}
        for kind, item in groups.items():
            item.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(item)
        for type_info in self._types:
            parent = groups[type_info["kind"]]
            child = QTreeWidgetItem([type_info["name"], type_info["definition"]])
            child.setData(0, Qt.UserRole, type_info)
            child.setToolTip(0, type_info["definition"])
            child.setToolTip(1, type_info["definition"])
            parent.addChild(child)
        self.tree.expandAll()

        names = [type_info["name"] for type_info in self._types]
        self.modify_type.clear()
        self.modify_type.addItems(names)
        for row in self._field_rows:
            row.set_types(list(ALLOWED_TYPES) + names)
        for row in self._column_rows:
            row.set_types(list(ALLOWED_TYPES) + names)
        self.result_label.setText(f"Типов в схеме: {len(self._types)}.")

    def _show_details(self) -> None:
        item = self.tree.currentItem()
        data = item.data(0, Qt.UserRole) if item is not None else None
        if not data:
            self.details.setText("Выберите тип, чтобы увидеть состав.")
            return
        self.details.setText(
            f"{data['kind']}: {data['name']}\n{data['definition']}"
        )

    def _add_field_row(self) -> None:
        names = [type_info["name"] for type_info in self._types]
        row = FieldRow(list(ALLOWED_TYPES) + names)
        row.removed.connect(self._remove_field_row)
        self._field_rows.append(row)
        self.fields_layout.insertWidget(self.fields_layout.count() - 1, row)

    def _remove_field_row(self, row: FieldRow) -> None:
        if row in self._field_rows:
            self._field_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _add_column_row(self) -> None:
        names = [type_info["name"] for type_info in self._types]
        row = ColumnRow(list(ALLOWED_TYPES) + names)
        row.removed.connect(self._remove_column_row)
        self._column_rows.append(row)
        self.columns_layout.insertWidget(self.columns_layout.count() - 1, row)

    def _remove_column_row(self, row: ColumnRow) -> None:
        if row in self._column_rows:
            self._column_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _sync_modify(self) -> None:
        action = self.modify_combo.currentIndex()
        self.modify_value.setEnabled(action < 2)
        self.modify_cascade.setEnabled(action == 2)
        if action == 0:
            self.modify_value.setPlaceholderText("новое значение ENUM")
            self.modify_hint.setText(
                "ALTER TYPE … ADD VALUE добавит значение в конец перечисления."
            )
        elif action == 1:
            self.modify_value.setPlaceholderText("новое имя типа")
            self.modify_hint.setText("ALTER TYPE … RENAME TO переименует тип.")
        else:
            self.modify_hint.setText(
                "DROP TYPE удалит тип. Если он используется в таблицах, без "
                "CASCADE PostgreSQL вернёт ошибку."
            )

    # ------------------------------------------------------------------
    # Выполнение
    # ------------------------------------------------------------------
    def _execute(self) -> None:
        action = self.action_combo.currentData()
        try:
            if action == "enum":
                values = [
                    value.strip()
                    for value in self.enum_values.text().replace(";", ",").split(",")
                ]
                sql_text = self.db.create_enum_type(
                    self.enum_name.text().strip(), values
                )
            elif action == "composite":
                fields = [row.payload() for row in self._field_rows]
                fields = [field for field in fields if field]
                sql_text = self.db.create_composite_type(
                    self.composite_name.text().strip(), fields
                )
            elif action == "table":
                columns = [row.payload() for row in self._column_rows]
                columns = [column for column in columns if column]
                sql_text = self.db.create_table_with_columns(
                    self.table_name.text().strip(), columns
                )
            else:
                type_name = self.modify_type.currentText()
                if not type_name:
                    raise ValueError("Выберите тип.")
                index = self.modify_combo.currentIndex()
                if index == 0:
                    sql_text = self.db.alter_type_add_value(
                        type_name, self.modify_value.text()
                    )
                elif index == 1:
                    sql_text = self.db.rename_type(
                        type_name, self.modify_value.text().strip()
                    )
                else:
                    sql_text = self.db.drop_type(
                        type_name, self.modify_cascade.isChecked()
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
        QMessageBox.information(self, "Готово", f"Выполнен оператор:\n\n{sql_text}")
        self.reload()
