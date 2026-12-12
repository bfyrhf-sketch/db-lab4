"""Лабораторная работа №1: настольное приложение для работы с PostgreSQL.

Предметная область — платформа экспериментов по обнаружению DDoS-атак:
датасеты трафика, версии ML-моделей, эксперименты и запуски обучения.

Запуск:  python main.py
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

import psycopg2
from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config import DB_CONFIG, LOG_DIR, LOG_FILE
from db import Database, SchemaMissingError
from dialogs import (
    DatasetDialog,
    ExperimentDialog,
    InsertMenuDialog,
    IntegrityDialog,
    LogDialog,
    ModelDialog,
    RunDialog,
    ViewDialog,
)
from join_wizard import JoinWizardDialog
from structure_editor import StructureEditorDialog
from types_manager import TypesManagerDialog
from views_manager import ViewsManagerDialog
from cte_manager import CteManagerDialog
from ui_helpers import show_db_error
from errors import humanize

log = logging.getLogger("app")


def setup_logging() -> None:
    """Файловый журнал INFO/ERROR с временными метками + вывод в консоль."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)


class MainWindow(QMainWindow):
    def __init__(self, db: Database | None = None) -> None:
        super().__init__()
        self.db = db or Database()
        self.setWindowTitle("Лабораторная работа №4 — PostgreSQL")
        self.setMinimumSize(720, 660)
        self.resize(800, 720)
        self._build_ui()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(26, 22, 26, 16)
        layout.setSpacing(14)

        title = QLabel("Эксперименты по обнаружению DDoS-атак")
        title.setStyleSheet("font-size: 20px; font-weight: 600;")
        subtitle = QLabel(
            "Лабораторная работа №4 · PostgreSQL + PySide6\n"
            "Схема ddos_lab: датасеты, модели, эксперименты и запуски обучения.\n"
            "Дополнительно: ROLLUP/CUBE/GROUPING SETS, представления и "
            "материализованные представления, конструктор CTE (WITH)."
        )
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #555;")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        layout.addWidget(self._build_db_group())
        layout.addWidget(self._build_data_group())
        layout.addWidget(self._build_lab2_group())
        layout.addWidget(self._build_lab3_group())
        layout.addWidget(self._build_lab4_group())
        layout.addWidget(self._build_stats_group())
        layout.addStretch()

        footer = QHBoxLayout()
        info = QLabel(
            f"БД: {DB_CONFIG['user']}@{DB_CONFIG['host']}:{DB_CONFIG['port']}/"
            f"{DB_CONFIG['dbname']}   ·   журнал: {LOG_FILE.name}"
        )
        info.setStyleSheet("color: #777; font-size: 11px;")
        footer.addWidget(info)
        footer.addStretch()
        log_button = QPushButton("Журнал")
        log_button.setFlat(True)
        log_button.clicked.connect(self._open_log)
        footer.addWidget(log_button)
        layout.addLayout(footer)

        self.setCentralWidget(central)
        self.statusBar().showMessage("Готово")

    def _build_db_group(self) -> QGroupBox:
        box = QGroupBox("База данных")
        grid = QHBoxLayout(box)
        grid.setSpacing(8)

        self.create_button = QPushButton("Создать схему и таблицы")
        self.create_button.setMinimumHeight(38)
        self.create_button.setToolTip(
            "Выполняет schema.sql: пересоздаёт схему ddos_lab, типы ENUM и таблицы"
        )

        self.seed_button = QPushButton("Загрузить демо-данные")
        self.seed_button.setMinimumHeight(38)
        self.seed_button.setToolTip("Выполняет seed.sql — добавляет примеры записей")

        self.ping_button = QPushButton("Проверить подключение")
        self.ping_button.setMinimumHeight(38)
        self.ping_button.setToolTip("Подключается к серверу и показывает его версию")

        grid.addWidget(self.create_button)
        grid.addWidget(self.seed_button)
        grid.addWidget(self.ping_button)

        self.create_button.clicked.connect(self._create_schema)
        self.seed_button.clicked.connect(self._load_seed)
        self.ping_button.clicked.connect(self._ping)
        return box

    def _build_data_group(self) -> QGroupBox:
        box = QGroupBox("Работа с данными")
        grid = QHBoxLayout(box)
        grid.setSpacing(8)

        self.insert_button = QPushButton("Внести данные")
        self.insert_button.setMinimumHeight(38)
        self.insert_button.setToolTip("Открывает модальные формы добавления записей")

        self.view_button = QPushButton("Показать данные")
        self.view_button.setMinimumHeight(38)
        self.view_button.setToolTip("Сводная таблица экспериментов с фильтрами")

        self.fk_button = QPushButton("Проверить ссылочную целостность")
        self.fk_button.setMinimumHeight(38)
        self.fk_button.setToolTip(
            "Показывает, что СУБД не позволяет нарушить связи между таблицами"
        )

        grid.addWidget(self.insert_button)
        grid.addWidget(self.view_button)
        grid.addWidget(self.fk_button)

        self.insert_button.clicked.connect(self._open_insert)
        self.view_button.clicked.connect(self._open_view)
        self.fk_button.clicked.connect(self._open_integrity)
        return box

    def _build_lab2_group(self) -> QGroupBox:
        box = QGroupBox("Лабораторная работа №2")
        grid = QHBoxLayout(box)
        grid.setSpacing(8)

        self.select_button = QPushButton("Конструктор SELECT")
        self.select_button.setMinimumHeight(38)
        self.select_button.setToolTip(
            "Окно вывода: выбор столбцов, WHERE, ORDER BY, GROUP BY, HAVING, "
            "агрегаты и поиск LIKE/регулярными выражениями"
        )

        self.join_button = QPushButton("Мастер JOIN")
        self.join_button.setMinimumHeight(38)
        self.join_button.setToolTip("Соединение двух таблиц: INNER, LEFT, RIGHT, FULL")

        self.alter_button = QPushButton("Структура БД (ALTER TABLE)")
        self.alter_button.setMinimumHeight(38)
        self.alter_button.setToolTip(
            "Добавление и удаление столбцов, переименование, изменение типов, "
            "CHECK, NOT NULL, UNIQUE, FOREIGN KEY"
        )

        grid.addWidget(self.select_button)
        grid.addWidget(self.join_button)
        grid.addWidget(self.alter_button)

        self.select_button.clicked.connect(self._open_select)
        self.join_button.clicked.connect(self._open_join)
        self.alter_button.clicked.connect(self._open_structure)
        return box

    def _build_lab3_group(self) -> QGroupBox:
        box = QGroupBox("Лабораторная работа №3")
        grid = QHBoxLayout(box)
        grid.setSpacing(8)

        self.types_button = QPushButton("Пользовательские типы (ENUM и составные)")
        self.types_button.setMinimumHeight(38)
        self.types_button.setToolTip(
            "Просмотр, создание и удаление пользовательских типов, "
            "создание таблиц с их использованием"
        )
        grid.addWidget(self.types_button)
        hint = QLabel(
            "Подзапросы, CASE, COALESCE и NULLIF — на вкладке «Конструктор SELECT» "
            "в окне вывода."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #777; font-size: 11px;")
        grid.addWidget(hint, 1)

        self.types_button.clicked.connect(self._open_types)
        return box

    def _build_lab4_group(self) -> QGroupBox:
        box = QGroupBox("Лабораторная работа №4")
        layout = QVBoxLayout(box)

        buttons = QHBoxLayout()
        self.views_button = QPushButton("Представления (VIEW / MATERIALIZED VIEW)")
        self.views_button.setMinimumHeight(38)
        self.views_button.setToolTip(
            "Создание, обновление, удаление и просмотр обычных и "
            "материализованных представлений"
        )
        self.cte_button = QPushButton("Конструктор CTE (WITH)")
        self.cte_button.setMinimumHeight(38)
        self.cte_button.setToolTip(
            "Несколько временных выборок WITH и итоговый запрос по ним"
        )
        buttons.addWidget(self.views_button)
        buttons.addWidget(self.cte_button)
        layout.addLayout(buttons)

        hint = QLabel(
            "ROLLUP, CUBE и GROUPING SETS — на вкладке «Группировка и HAVING» "
            "в конструкторе SELECT."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #777; font-size: 11px;")
        layout.addWidget(hint)

        self.views_button.clicked.connect(self._open_views)
        self.cte_button.clicked.connect(self._open_cte)
        return box

    def _build_stats_group(self) -> QGroupBox:
        box = QGroupBox("Состояние базы")
        row = QHBoxLayout(box)
        self.stats_label = QLabel(
            "Количество записей появится после создания схемы и загрузки данных."
        )
        self.stats_label.setStyleSheet("color: #444;")
        refresh_button = QPushButton("Обновить")
        refresh_button.clicked.connect(lambda: self._refresh_stats(show_errors=True))
        row.addWidget(self.stats_label, 1)
        row.addWidget(refresh_button)
        return box

    def _refresh_stats(self, show_errors: bool = False) -> None:
        try:
            datasets, models, experiments, runs = self.db.counts()
        except psycopg2.Error as exc:
            self.stats_label.setText(
                "База недоступна: создайте схему или проверьте параметры подключения."
            )
            if show_errors:
                show_db_error(self, exc)
            return
        self.stats_label.setText(
            f"Датасеты: {datasets}   ·   Модели: {models}   ·   "
            f"Эксперименты: {experiments}   ·   Запуски: {runs}"
        )

    # ------------------------------------------------------------------
    # Действия
    # ------------------------------------------------------------------
    def _create_schema(self) -> None:
        answer = QMessageBox.question(
            self,
            "Создать схему",
            "Схема ddos_lab будет создана заново.\n"
            "Все её таблицы, типы и данные будут удалены.\n\n"
            "Продолжить?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        self.statusBar().showMessage("Создание схемы…")
        try:
            self.db.create_schema()
        except psycopg2.Error as exc:
            self.statusBar().showMessage("Ошибка")
            show_db_error(self, exc)
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Не удалось создать схему")
            self.statusBar().showMessage("Ошибка")
            QMessageBox.critical(self, "Ошибка", f"Не удалось создать схему:\n{exc}")
            return

        self.statusBar().showMessage("Схема создана")
        self._refresh_stats()
        answer = QMessageBox.question(
            self,
            "Схема создана",
            "Схема ddos_lab создана:\n"
            "• типы attack_type, model_family, run_status;\n"
            "• таблицы datasets, models, experiments, runs;\n"
            "• ограничения NOT NULL, UNIQUE, CHECK, PRIMARY KEY, FOREIGN KEY.\n\n"
            "Загрузить демонстрационные данные?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer == QMessageBox.Yes:
            self._load_seed()

    def _load_seed(self) -> None:
        self.statusBar().showMessage("Загрузка демо-данных…")
        try:
            counts = self.db.load_seed()
        except psycopg2.Error as exc:
            self.statusBar().showMessage("Ошибка")
            show_db_error(self, exc)
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Не удалось загрузить демо-данные")
            self.statusBar().showMessage("Ошибка")
            QMessageBox.critical(self, "Ошибка", str(exc))
            return
        self.statusBar().showMessage("Демо-данные загружены")
        self._refresh_stats()
        QMessageBox.information(
            self,
            "Готово",
            "В базе сейчас:\n"
            f"• датасетов: {counts[0]}\n"
            f"• моделей: {counts[1]}\n"
            f"• экспериментов: {counts[2]}\n"
            f"• запусков: {counts[3]}",
        )

    def _ping(self) -> None:
        self.statusBar().showMessage("Проверка подключения…")
        try:
            info = self.db.ping()
        except psycopg2.Error as exc:
            self.statusBar().showMessage("Нет подключения")
            show_db_error(self, exc)
            return
        self.statusBar().showMessage("Подключение установлено")
        version = info["version"].split(",")[0]
        QMessageBox.information(
            self,
            "Подключение работает",
            f"База данных: {info['dbname']}\n"
            f"Пользователь: {info['user']}\n"
            f"Сервер: {version}",
        )

    def _open_insert(self) -> None:
        menu = InsertMenuDialog(self)
        if menu.exec() != InsertMenuDialog.Accepted or menu.choice is None:
            return
        dialogs = {
            "dataset": DatasetDialog,
            "model": ModelDialog,
            "experiment": ExperimentDialog,
            "run": RunDialog,
        }
        dialog = dialogs[menu.choice](self.db, self)
        log.info("Открыто окно добавления: %s", menu.choice)
        if dialog.exec() == QDialog.Accepted:
            self._refresh_stats()
        self.statusBar().showMessage("Готово")

    def _open_view(self) -> None:
        dialog = ViewDialog(self.db, self)
        log.info("Открыто окно «Показать данные»")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_integrity(self) -> None:
        dialog = IntegrityDialog(self.db, self)
        log.info("Открыто окно проверки ссылочной целостности")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_select(self) -> None:
        dialog = ViewDialog(self.db, self, start_tab=1)
        log.info("Открыт конструктор SELECT")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_join(self) -> None:
        dialog = JoinWizardDialog(self.db, self)
        log.info("Открыт мастер JOIN")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_structure(self) -> None:
        dialog = StructureEditorDialog(self.db, self)
        log.info("Открыт редактор структуры БД")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_types(self) -> None:
        dialog = TypesManagerDialog(self.db, self)
        log.info("Открыт модуль пользовательских типов")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_views(self) -> None:
        dialog = ViewsManagerDialog(self.db, self)
        log.info("Открыт модуль представлений")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_cte(self) -> None:
        dialog = CteManagerDialog(self.db, self)
        log.info("Открыт конструктор CTE")
        dialog.exec()
        self.statusBar().showMessage("Готово")

    def _open_log(self) -> None:
        LogDialog(self).exec()


def install_excepthook() -> None:
    """Непойманные исключения пишутся в журнал и показываются пользователю."""

    def hook(exc_type, exc, tb):  # noqa: ANN001
        log.error("Непойманное исключение: %s", exc)
        QMessageBox.critical(None, "Непредвиденная ошибка", f"{exc_type.__name__}: {exc}")

    sys.excepthook = hook


def main() -> int:
    setup_logging()
    log.info("Запуск приложения")
    app = QApplication(sys.argv)
    app.setApplicationName("DDoS MLOps Lab1")
    app.setStyle("Fusion")

    # Русские подписи стандартных кнопок Qt («Да», «Нет», «Отмена»)
    translator = QTranslator(app)
    translations = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(QLocale(QLocale.Language.Russian), "qtbase", "_", translations):
        app.installTranslator(translator)

    install_excepthook()
    window = MainWindow()
    window.show()
    code = app.exec()
    log.info("Завершение приложения")
    return code


if __name__ == "__main__":
    sys.exit(main())
