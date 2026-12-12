"""Общие вспомогательные функции интерфейса."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from PySide6.QtWidgets import QMessageBox, QWidget

from errors import humanize, technical


def show_db_error(parent: QWidget, exc: BaseException) -> None:
    """Единое окно с понятным сообщением и техническими подробностями."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle("Ошибка базы данных")
    box.setText(humanize(exc))
    box.setDetailedText(technical(exc))
    box.exec()


def format_value(value: Any) -> str:
    """Значение для показа в таблице результата запроса."""
    if value is None:
        return "NULL"
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone()
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, (list, tuple)):
        return "{" + ", ".join(str(item) for item in value) + "}"
    return str(value)
