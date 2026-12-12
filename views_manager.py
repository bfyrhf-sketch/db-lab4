"""Модуль представлений VIEW и MATERIALIZED VIEW (ЛР №4, пп. 2–3)."""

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
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db import Database
from ui_helpers import format_value, show_db_error


class ViewDataDialog(QDialog):
    """Показ строк или структуры выбранного представления."""

    def __init__(
        self,
        title: str,
        headers: list[str],
        rows: list[tuple],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 460)
        layout = QVBoxLayout(self)
        table = QTableWidget(len(rows), len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row):
                item = QTableWidgetItem(format_value(value))
                item.setToolTip(format_value(value))
                table.setItem(row_index, column_index, item)
        layout.addWidget(table, 1)
        close_button = QPushButton("Закрыть")
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button, 0, Qt.AlignRight)


class ViewsManagerDialog(QDialog):
    ACTIONS = (
        ("Создать VIEW", "view"),
        ("Создать MATERIALIZED VIEW", "matview"),
        ("Обновить MATERIALIZED VIEW (REFRESH)", "refresh"),
        ("Удалить представление", "drop"),
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self._views: list[dict[str, str]] = []
        self._tables: list[str] = []
        self._loading = False

        self.setWindowTitle("Представления (VIEW и MATERIALIZED VIEW)")
        self.resize(1120, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        title = QLabel("Представления и материализованные представления")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_list_panel())
        splitter.addWidget(self._build_action_panel())
        splitter.setSizes([430, 660])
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
        self.tree.currentItemChanged.connect(lambda *_: self._show_details())
        self.action_combo.currentIndexChanged.connect(self._stack.setCurrentIndex)
        self.run_button.clicked.connect(self._execute)
        self.reload()

    # ------------------------------------------------------------------
    def _build_list_panel(self) -> QWidget:
        box = QGroupBox("Представления схемы ddos_lab")
        layout = QVBoxLayout(box)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(("Имя", "Тип"))
        self.tree.setColumnWidth(0, 220)
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        refresh = QPushButton("Обновить список")
        structure = QPushButton("Структура")
        data = QPushButton("Данные")
        buttons.addWidget(refresh)
        buttons.addWidget(structure)
        buttons.addWidget(data)
        layout.addLayout(buttons)

        self.details = QLabel("Выберите представление, чтобы увидеть его определение.")
        self.details.setWordWrap(True)
        self.details.setStyleSheet("color: #555;")
        layout.addWidget(self.details)

        refresh.clicked.connect(lambda: self.reload())
        structure.clicked.connect(self._show_structure)
        data.clicked.connect(self._show_data)
        return box

    def _build_action_panel(self) -> QWidget:
        box = QGroupBox("Операция")
        layout = QVBoxLayout(box)
        self.action_combo = QComboBox()
        for title, key in self.ACTIONS:
            self.action_combo.addItem(title, key)
        layout.addWidget(self.action_combo)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_create_page(materialized=False))
        self._stack.addWidget(self._build_create_page(materialized=True))
        self._stack.addWidget(self._build_refresh_page())
        self._stack.addWidget(self._build_drop_page())
        layout.addWidget(self._stack, 1)

        self.run_button = QPushButton("Выполнить")
        self.run_button.setDefault(True)
        layout.addWidget(self.run_button)
        return box

    def _build_create_page(self, materialized: bool) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        prefix = "matview" if materialized else "view"

        name = QLineEdit()
        name.setPlaceholderText(
            "например, v_experiment_runs" if not materialized else "например, mv_runs_stats"
        )
        table = QComboBox()
        columns = QListWidget()
        columns.setMinimumHeight(160)
        condition_check = QCheckBox("Добавить условие WHERE")
        condition_column = QComboBox()
        condition_op = QComboBox()
        condition_op.addItems(["=", "<>", ">", ">=", "<", "<=", "IS NULL", "IS NOT NULL"])
        condition_value = QLineEdit()
        condition_value.setPlaceholderText("значение")
        extra = QCheckBox("CREATE OR REPLACE (обновить существующее)") if not materialized else QCheckBox("WITH DATA (заполнить сразу)")
        if not materialized:
            extra.setChecked(False)
        else:
            extra.setChecked(True)

        form.addRow("Имя представления *", name)
        form.addRow("Таблица-источник *", table)
        form.addRow("Столбцы *", columns)
        form.addRow(condition_check)
        form.addRow("Столбец условия", condition_column)
        form.addRow("Оператор", condition_op)
        form.addRow("Значение", condition_value)
        form.addRow("", extra)

        setattr(self, f"{prefix}_name", name)
        setattr(self, f"{prefix}_table", table)
        setattr(self, f"{prefix}_columns", columns)
        setattr(self, f"{prefix}_condition_check", condition_check)
        setattr(self, f"{prefix}_condition_column", condition_column)
        setattr(self, f"{prefix}_condition_op", condition_op)
        setattr(self, f"{prefix}_condition_value", condition_value)
        setattr(self, f"{prefix}_extra", extra)

        table.currentTextChanged.connect(lambda _: self._fill_columns(prefix))
        condition_check.toggled.connect(
            lambda checked: self._sync_condition(prefix, checked)
        )
        self._sync_condition(prefix, condition_check.isChecked())
        return page

    def _build_refresh_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.refresh_combo = QComboBox()
        form.addRow("Материализованное представление", self.refresh_combo)
        note = QLabel(
            "REFRESH MATERIALIZED VIEW заново выполняет запрос представления "
            "и обновляет сохранённые данные."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow(note)
        return page

    def _build_drop_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.drop_combo = QComboBox()
        self.drop_cascade = QCheckBox("CASCADE (удалить зависимые объекты)")
        form.addRow("Представление *", self.drop_combo)
        form.addRow("", self.drop_cascade)
        note = QLabel(
            "Обычное представление удаляется через DROP VIEW, "
            "материализованное — через DROP MATERIALIZED VIEW."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #777; font-size: 11px;")
        form.addRow(note)
        return page

    # ------------------------------------------------------------------
    def _sync_condition(self, prefix: str, checked: bool) -> None:
        for suffix in ("condition_column", "condition_op", "condition_value"):
            getattr(self, f"{prefix}_{suffix}").setEnabled(checked)

    def _fill_columns(self, prefix: str) -> None:
        table = getattr(self, f"{prefix}_table").currentText()
        if not table:
            return
        try:
            columns = [column["name"] for column in self.db.list_columns(table)]
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        widget: QListWidget = getattr(self, f"{prefix}_columns")
        widget.clear()
        for index, name in enumerate(columns):
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if index < 3 else Qt.Unchecked)
            widget.addItem(item)
        combo: QComboBox = getattr(self, f"{prefix}_condition_column")
        combo.clear()
        combo.addItems(columns)

    def _checked_columns(self, widget: QListWidget) -> list[str]:
        return [
            widget.item(index).data(Qt.UserRole)
            for index in range(widget.count())
            if widget.item(index).checkState() == Qt.Checked
        ]

    # ------------------------------------------------------------------
    def reload(self) -> None:
        try:
            self._views = self.db.list_views()
            self._tables = self.db.list_tables()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self.tree.clear()
        groups = {
            "VIEW": QTreeWidgetItem(["Представления", ""]),
            "MATERIALIZED VIEW": QTreeWidgetItem(["Материализованные", ""]),
        }
        for item in groups.values():
            item.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(item)
        for view in self._views:
            child = QTreeWidgetItem([view["name"], view["kind"]])
            child.setData(0, Qt.UserRole, view)
            child.setToolTip(0, view["definition"])
            groups[view["kind"]].addChild(child)
        self.tree.expandAll()

        self.refresh_combo.clear()
        self.drop_combo.clear()
        for view in self._views:
            label = f"{view['name']} — {view['kind']}"
            self.drop_combo.addItem(label, view)
            if view["kind"] == "MATERIALIZED VIEW":
                self.refresh_combo.addItem(view["name"], view["name"])

        for prefix in ("view", "matview"):
            combo: QComboBox = getattr(self, f"{prefix}_table")
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(self._tables)
            if current in self._tables:
                combo.setCurrentText(current)
            combo.blockSignals(False)
            self._fill_columns(prefix)

        self.result_label.setText(
            f"Всего представлений: {len(self._views)}."
        )

    def _selected_view(self) -> dict[str, str] | None:
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _show_details(self) -> None:
        view = self._selected_view()
        if not view:
            self.details.setText("Выберите представление, чтобы увидеть его определение.")
            return
        self.details.setText(
            f"{view['kind']}: {view['name']}\n{view['definition']}"
        )

    def _show_structure(self) -> None:
        view = self._selected_view()
        if not view:
            QMessageBox.information(self, "Структура", "Сначала выберите представление.")
            return
        try:
            columns = self.db.list_columns(view["name"])
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        rows = [
            (
                column["name"],
                column["type"],
                "да" if column["nullable"] else "нет",
                column["default"] or "—",
            )
            for column in columns
        ]
        ViewDataDialog(
            f"Структура: {view['name']}",
            ["Столбец", "Тип", "NULL?", "По умолчанию"],
            rows,
            self,
        ).exec()

    def _show_data(self) -> None:
        view = self._selected_view()
        if not view:
            QMessageBox.information(self, "Данные", "Сначала выберите представление.")
            return
        try:
            headers, rows, _ = self.db.view_rows(view["name"])
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return
        ViewDataDialog(f"Данные: {view['name']}", headers, rows, self).exec()

    # ------------------------------------------------------------------
    def _execute(self) -> None:
        action = self.action_combo.currentData()
        try:
            if action in ("view", "matview"):
                prefix = "view" if action == "view" else "matview"
                table = getattr(self, f"{prefix}_table").currentText()
                condition = None
                if getattr(self, f"{prefix}_condition_check").isChecked():
                    condition = {
                        "column": getattr(self, f"{prefix}_condition_column").currentText(),
                        "op": getattr(self, f"{prefix}_condition_op").currentText(),
                        "value": getattr(self, f"{prefix}_condition_value").text().strip(),
                    }
                if action == "view":
                    sql_text = self.db.create_view(
                        getattr(self, f"{prefix}_name").text().strip(),
                        table,
                        self._checked_columns(getattr(self, f"{prefix}_columns")),
                        condition,
                        or_replace=getattr(self, f"{prefix}_extra").isChecked(),
                    )
                else:
                    sql_text = self.db.create_materialized_view(
                        getattr(self, f"{prefix}_name").text().strip(),
                        table,
                        self._checked_columns(getattr(self, f"{prefix}_columns")),
                        condition,
                        with_data=getattr(self, f"{prefix}_extra").isChecked(),
                    )
            elif action == "refresh":
                name = self.refresh_combo.currentText()
                if not name:
                    raise ValueError("Нет материализованных представлений.")
                sql_text = self.db.refresh_materialized_view(name)
            else:
                view = self.drop_combo.currentData()
                if not view:
                    raise ValueError("Выберите представление для удаления.")
                sql_text = self.db.drop_view(
                    view["name"],
                    view["kind"] == "MATERIALIZED VIEW",
                    self.drop_cascade.isChecked(),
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
