"""Окно демонстрации строковых функций PostgreSQL (ЛР №2, п. 4)."""

from __future__ import annotations

import psycopg2
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from db import Database
from ui_helpers import show_db_error


class StringFunctionsDialog(QDialog):
    """UPPER, LOWER, TRIM, SUBSTRING, LPAD, RPAD, CONCAT и оператор ||."""

    HEADERS = ("Операция", "SQL-выражение", "Результат")

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Строковые функции PostgreSQL")
        self.resize(880, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Строковые функции PostgreSQL")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)

        hint = QLabel(
            "Все выражения вычисляются одним запросом: значения передаются "
            "параметрами, поэтому ввод не может изменить текст SQL."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555;")
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)

        self.text_edit = QLineEdit("  DDoS Attack  ")
        self.text_edit.setPlaceholderText("Исходная строка")
        self.second_edit = QLineEdit("detector")
        self.second_edit.setPlaceholderText("Вторая строка для CONCAT и ||")
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, 100)
        self.start_spin.setValue(3)
        self.length_spin = QSpinBox()
        self.length_spin.setRange(1, 100)
        self.length_spin.setValue(5)
        self.pad_spin = QSpinBox()
        self.pad_spin.setRange(1, 100)
        self.pad_spin.setValue(16)
        self.pad_char_edit = QLineEdit("*")
        self.pad_char_edit.setMaxLength(3)

        form.addRow("Строка s", self.text_edit)
        form.addRow("Вторая строка", self.second_edit)
        form.addRow("SUBSTRING: с позиции", self.start_spin)
        form.addRow("SUBSTRING: длина", self.length_spin)
        form.addRow("LPAD/RPAD: длина", self.pad_spin)
        form.addRow("LPAD/RPAD: символ", self.pad_char_edit)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.run_button = QPushButton("Выполнить")
        self.run_button.setDefault(True)
        close_button = QPushButton("Закрыть")
        buttons.addWidget(self.run_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)

        self.status = QLabel("Нажмите «Выполнить», чтобы увидеть результат.")
        self.status.setStyleSheet("color: #555;")
        layout.addWidget(self.status)

        self.run_button.clicked.connect(self._run)
        close_button.clicked.connect(self.accept)
        self.text_edit.returnPressed.connect(self._run)

    def _run(self) -> None:
        text = self.text_edit.text()
        if not text:
            QMessageBox.warning(self, "Проверьте данные", "Введите исходную строку.")
            return
        try:
            rows = self.db.string_functions_demo(
                text=text,
                second=self.second_edit.text(),
                start=self.start_spin.value(),
                length=self.length_spin.value(),
                pad_length=self.pad_spin.value(),
                pad_char=self.pad_char_edit.text() or " ",
            )
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for row_index, (operation, snippet, value) in enumerate(rows):
            for column, item_text in enumerate((operation, snippet, value)):
                item = QTableWidgetItem(item_text)
                item.setToolTip(item_text)
                if column == 1:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(row_index, column, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.status.setText(f"Вычислено выражений: {len(rows)}.")
