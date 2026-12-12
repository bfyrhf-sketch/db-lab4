"""Диалоговые окна приложения: ввод данных, вывод с фильтрами, проверки, журнал."""

from __future__ import annotations

import csv
import logging
from datetime import datetime

import psycopg2
from PySide6.QtCore import QDate, QDateTime, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDateTimeEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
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
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import (
    ATTACK_TITLES,
    ATTACK_TYPES,
    FAMILY_TITLES,
    LOG_FILE,
    MODEL_FAMILIES,
    RUN_STATUSES,
    STATUS_TITLES,
)
from db import Database, SchemaMissingError
from query_tab import SelectTab
from text_tools import StringFunctionsDialog
from ui_helpers import show_db_error

log = logging.getLogger("ui")


# ----------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------
def parse_list(text: str) -> list[str]:
    """«a, b; c» -> ['a', 'b', 'c']."""
    parts: list[str] = []
    for chunk in text.replace(";", ",").split(","):
        item = chunk.strip()
        if item:
            parts.append(item)
    return parts


def format_dt(value: datetime | None, with_time: bool = True) -> str:
    if value is None:
        return "—"
    if value.tzinfo is not None:
        value = value.astimezone()  # показываем в часовом поясе компьютера
    return value.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")


def to_local(value: datetime) -> datetime:
    """Naive-время из QDateTimeEdit считаем местным и делаем aware."""
    return value.astimezone()


def format_num(value, digits: int = 4) -> str:
    return "—" if value is None else f"{float(value):.{digits}f}"


def make_checkable_list(values: list[tuple[str, str]]) -> QListWidget:
    widget = QListWidget()
    widget.setFixedHeight(150)
    for value, title in values:
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, value)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Unchecked)
        widget.addItem(item)
    return widget


def checked_values(widget: QListWidget) -> list[str]:
    return [
        item.data(Qt.UserRole)
        for index in range(widget.count())
        if (item := widget.item(index)).checkState() == Qt.Checked
    ]


# ----------------------------------------------------------------------
# Базовое модальное окно формы
# ----------------------------------------------------------------------
class FormDialog(QDialog):
    """Общая рамка формы: описание, поля, кнопки, обработка ошибок БД."""

    title = "Добавить запись"
    description = ""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle(self.title)
        self.setModal(True)
        self.setMinimumWidth(520)

        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(20, 18, 20, 14)
        self.root.setSpacing(10)

        if self.description:
            subtitle = QLabel(self.description)
            subtitle.setWordWrap(True)
            subtitle.setStyleSheet("color: #555;")
            self.root.addWidget(subtitle)

        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.form.setSpacing(8)
        self.root.addLayout(self.form)

        self.hint_layout = QVBoxLayout()
        self.hint_layout.setSpacing(4)
        self.root.addLayout(self.hint_layout)

        self.root.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.submit_button = QPushButton("Добавить")
        self.submit_button.setDefault(True)
        self.cancel_button = QPushButton("Отмена")
        buttons.addWidget(self.submit_button)
        buttons.addWidget(self.cancel_button)
        self.root.addLayout(buttons)

        self.submit_button.clicked.connect(self._submit)
        self.cancel_button.clicked.connect(self.reject)

    def add_hint(self, text: str) -> None:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: #777; font-size: 11px;")
        self.hint_layout.addWidget(label)

    def load_choices(self) -> None:
        """Заполнение выпадающих списков; переопределяется в наследниках."""

    def save(self) -> None:
        raise NotImplementedError

    def _submit(self) -> None:
        try:
            self.save()
        except ValueError as exc:
            QMessageBox.warning(self, "Проверьте данные", str(exc))
        except psycopg2.Error as exc:
            show_db_error(self, exc)
        except SchemaMissingError as exc:
            QMessageBox.warning(self, "Схема не создана", str(exc))
        except Exception as exc:  # noqa: BLE001
            log.exception("Неожиданная ошибка при сохранении")
            QMessageBox.critical(
                self, "Ошибка", f"Не удалось добавить данные:\n{exc}"
            )

    def _require_list(self, values: list[str], what: str) -> None:
        if not values:
            raise ValueError(f"Укажите хотя бы одно значение: {what}.")


# ----------------------------------------------------------------------
# Датасет
# ----------------------------------------------------------------------
class DatasetDialog(FormDialog):
    title = "Новый датасет"
    description = (
        "Набор сетевого трафика с разметкой атак. Типы атак хранятся "
        "в массиве PostgreSQL (attack_type[])."
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(db, parent)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Например, CIC-DDoS2019")
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("Ссылка или описание источника")
        self.attacks_list = make_checkable_list(
            [(value, ATTACK_TITLES[value]) for value in ATTACK_TYPES]
        )
        self.records_spin = QSpinBox()
        self.records_spin.setRange(1, 2_000_000_000)
        self.records_spin.setValue(100_000)
        self.records_spin.setGroupSeparatorShown(True)
        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(0.01, 100_000.0)
        self.size_spin.setDecimals(2)
        self.size_spin.setValue(1.0)
        self.size_spin.setSuffix(" ГБ")
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd.MM.yyyy")
        self.date_edit.setMaximumDate(QDate.currentDate())
        self.public_check = QCheckBox("Датасет общедоступен")
        self.public_check.setChecked(True)

        self.form.addRow("Название *", self.name_edit)
        self.form.addRow("Источник", self.source_edit)
        self.form.addRow("Типы атак *", self.attacks_list)
        self.form.addRow("Число записей *", self.records_spin)
        self.form.addRow("Размер *", self.size_spin)
        self.form.addRow("Дата сбора *", self.date_edit)
        self.form.addRow("", self.public_check)
        self.add_hint(
            "Название уникально (UNIQUE); дата не раньше 2000 года; "
            "в датасете должен быть хотя бы один тип атаки."
        )
        self.adjustSize()

    def save(self) -> None:
        attack_types = checked_values(self.attacks_list)
        self._require_list(attack_types, "типы атак")
        name = self.name_edit.text().strip()
        if not name:
            raise ValueError("Название датасета обязательно.")

        dataset_id = self.db.insert_dataset(
            name=name,
            source=self.source_edit.text().strip() or None,
            attack_types=attack_types,
            records_count=self.records_spin.value(),
            size_gb=self.size_spin.value(),
            collected_on=self.date_edit.date().toPython(),
            is_public=self.public_check.isChecked(),
        )
        QMessageBox.information(
            self, "Готово", f"Датасет добавлен (dataset_id = {dataset_id})."
        )
        self.accept()


# ----------------------------------------------------------------------
# Модель
# ----------------------------------------------------------------------
class ModelDialog(FormDialog):
    title = "Новая ML-модель"
    description = (
        "Версия модели детектора. Название и версия вместе уникальны, "
        "список признаков хранится в массиве TEXT[]."
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(db, parent)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Например, CNN-FlowNet")
        self.version_edit = QLineEdit("1.0.0")
        self.version_edit.setPlaceholderText("X.Y.Z")
        self.family_combo = QComboBox()
        for family in MODEL_FAMILIES:
            self.family_combo.addItem(FAMILY_TITLES[family], family)
        self.features_edit = QLineEdit()
        self.features_edit.setPlaceholderText("flow_duration, packet_size, syn_flag_ratio")
        self.params_spin = QSpinBox()
        self.params_spin.setRange(0, 2_000_000_000)
        self.params_spin.setValue(0)
        self.params_spin.setGroupSeparatorShown(True)
        self.params_spin.setSpecialValueText("— не указано —")
        self.active_check = QCheckBox("Модель активна")
        self.active_check.setChecked(True)

        self.form.addRow("Название *", self.name_edit)
        self.form.addRow("Версия *", self.version_edit)
        self.form.addRow("Семейство * (ENUM)", self.family_combo)
        self.form.addRow("Признаки * (TEXT[])", self.features_edit)
        self.form.addRow("Число параметров", self.params_spin)
        self.form.addRow("", self.active_check)
        self.add_hint(
            "Версия должна иметь вид X.Y.Z (CHECK), признаков — минимум один, "
            "пара «название + версия» уникальна."
        )
        self.adjustSize()

    def save(self) -> None:
        name = self.name_edit.text().strip()
        version = self.version_edit.text().strip()
        features = parse_list(self.features_edit.text())
        if not name:
            raise ValueError("Название модели обязательно.")
        self._require_list(features, "признаки модели")

        model_id = self.db.insert_model(
            name=name,
            version=version,
            family=self.family_combo.currentData(),
            features=features,
            params_count=self.params_spin.value() or None,
            is_active=self.active_check.isChecked(),
        )
        QMessageBox.information(
            self, "Готово", f"Модель добавлена (model_id = {model_id})."
        )
        self.accept()


# ----------------------------------------------------------------------
# Эксперимент
# ----------------------------------------------------------------------
class ExperimentDialog(FormDialog):
    title = "Новый эксперимент"
    description = (
        "Эксперимент связывает датасет, модель и тип атаки. "
        "Датасет обязателен (FK, ON DELETE RESTRICT), модель — нет (FK, SET NULL)."
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(db, parent)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Например, CNN на CIC-DDoS2019")
        self.attack_combo = QComboBox()
        for attack in ATTACK_TYPES:
            self.attack_combo.addItem(ATTACK_TITLES[attack], attack)
        self.dataset_combo = QComboBox()
        self.model_combo = QComboBox()
        self.researcher_edit = QLineEdit()
        self.researcher_edit.setPlaceholderText("Фамилия И. О.")
        self.started_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.started_edit.setCalendarPopup(True)
        self.started_edit.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("baseline, rf, tcp")
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setFixedHeight(64)
        self.notes_edit.setPlaceholderText("Необязательный комментарий")

        self.form.addRow("Название *", self.title_edit)
        self.form.addRow("Тип атаки * (ENUM)", self.attack_combo)
        self.form.addRow("Датасет *", self.dataset_combo)
        self.form.addRow("Модель", self.model_combo)
        self.form.addRow("Исследователь *", self.researcher_edit)
        self.form.addRow("Дата начала *", self.started_edit)
        self.form.addRow("Теги (TEXT[])", self.tags_edit)
        self.form.addRow("Заметки", self.notes_edit)
        self.add_hint("Название эксперимента уникально (UNIQUE).")

        self.load_choices()
        self.adjustSize()

    def load_choices(self) -> None:
        try:
            datasets = self.db.list_datasets()
            models = self.db.list_models()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            self.dataset_combo.setEnabled(False)
            self.submit_button.setEnabled(False)
            return

        self.dataset_combo.clear()
        for dataset_id, name in datasets:
            self.dataset_combo.addItem(f"{dataset_id} — {name}", dataset_id)
        if not datasets:
            self.dataset_combo.addItem("— сначала добавьте датасет —", None)
            self.submit_button.setEnabled(False)

        self.model_combo.clear()
        self.model_combo.addItem("— без модели —", None)
        for model_id, label in models:
            self.model_combo.addItem(label, model_id)

    def save(self) -> None:
        title = self.title_edit.text().strip()
        researcher = self.researcher_edit.text().strip()
        dataset_id = self.dataset_combo.currentData()
        if not title:
            raise ValueError("Название эксперимента обязательно.")
        if not researcher:
            raise ValueError("Поле «Исследователь» обязательно.")
        if dataset_id is None:
            raise ValueError("Сначала добавьте хотя бы один датасет.")

        experiment_id = self.db.insert_experiment(
            title=title,
            attack=self.attack_combo.currentData(),
            dataset_id=dataset_id,
            model_id=self.model_combo.currentData(),
            researcher=researcher,
            started_at=to_local(self.started_edit.dateTime().toPython()),
            tags=parse_list(self.tags_edit.text()),
            notes=self.notes_edit.toPlainText().strip() or None,
        )
        QMessageBox.information(
            self,
            "Готово",
            f"Эксперимент добавлен (experiment_id = {experiment_id}).",
        )
        self.accept()


# ----------------------------------------------------------------------
# Запуск обучения
# ----------------------------------------------------------------------
class RunDialog(FormDialog):
    title = "Новый запуск обучения"
    description = (
        "Запуск ссылается на эксперимент (FK, ON DELETE CASCADE) "
        "и содержит метрики качества. Номер запуска уникален в рамках эксперимента."
    )

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(db, parent)

        self.experiment_combo = QComboBox()
        self.run_no_spin = QSpinBox()
        self.run_no_spin.setRange(1, 100_000)
        self.status_combo = QComboBox()
        for status in RUN_STATUSES:
            self.status_combo.addItem(STATUS_TITLES[status], status)
        self.started_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.started_edit.setCalendarPopup(True)
        self.started_edit.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.finished_check = QCheckBox("Запуск завершён")
        self.finished_edit = QDateTimeEdit(QDateTime.currentDateTime())
        self.finished_edit.setCalendarPopup(True)
        self.finished_edit.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.finished_edit.setEnabled(False)
        self.lr_spin = QDoubleSpinBox()
        self.lr_spin.setRange(0.00001, 1.0)
        self.lr_spin.setDecimals(5)
        self.lr_spin.setSingleStep(0.001)
        self.lr_spin.setValue(0.001)
        self.epochs_spin = QSpinBox()
        self.epochs_spin.setRange(1, 1000)
        self.epochs_spin.setValue(50)
        self.metrics_check = QCheckBox("Метрики рассчитаны")
        self.metrics_check.setChecked(True)
        self.precision_spin = self._metric_spin(0.90)
        self.recall_spin = self._metric_spin(0.90)
        self.f1_spin = self._metric_spin(0.90)
        self.roc_auc_spin = self._metric_spin(0.95)
        self.latency_spin = QSpinBox()
        self.latency_spin.setRange(0, 600_000)
        self.latency_spin.setValue(20)
        self.latency_spin.setSuffix(" мс")
        self.gpu_check = QCheckBox("Использовалось GPU")
        self.gpu_check.setChecked(False)

        self.form.addRow("Эксперимент *", self.experiment_combo)
        self.form.addRow("Номер запуска *", self.run_no_spin)
        self.form.addRow("Статус * (ENUM)", self.status_combo)
        self.form.addRow("Начало *", self.started_edit)
        self.form.addRow(self.finished_check, self.finished_edit)
        self.form.addRow("Learning rate", self.lr_spin)
        self.form.addRow("Эпохи", self.epochs_spin)
        self.form.addRow(self.metrics_check, QWidget())
        self.form.addRow("Precision", self.precision_spin)
        self.form.addRow("Recall", self.recall_spin)
        self.form.addRow("F1-мера", self.f1_spin)
        self.form.addRow("ROC-AUC", self.roc_auc_spin)
        self.form.addRow("Задержка", self.latency_spin)
        self.form.addRow("", self.gpu_check)
        self.add_hint(
            "Успешный запуск требует дату окончания, а её время не может быть "
            "раньше времени начала (CHECK)."
        )

        self.finished_check.toggled.connect(self.finished_edit.setEnabled)
        self.metrics_check.toggled.connect(self._sync_metrics)
        self._sync_metrics()
        self.load_choices()
        self.adjustSize()

    @staticmethod
    def _metric_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 1.0)
        spin.setDecimals(4)
        spin.setSingleStep(0.01)
        spin.setValue(value)
        return spin

    def _sync_metrics(self) -> None:
        enabled = self.metrics_check.isChecked()
        for spin in (
            self.precision_spin,
            self.recall_spin,
            self.f1_spin,
            self.roc_auc_spin,
        ):
            spin.setEnabled(enabled)

    def load_choices(self) -> None:
        try:
            experiments = self.db.list_experiments()
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            self.submit_button.setEnabled(False)
            return
        self.experiment_combo.clear()
        for experiment_id, title, attack in experiments:
            self.experiment_combo.addItem(
                f"{experiment_id} — {title} [{attack}]", experiment_id
            )
        if not experiments:
            self.experiment_combo.addItem("— сначала добавьте эксперимент —", None)
            self.submit_button.setEnabled(False)

    def save(self) -> None:
        experiment_id = self.experiment_combo.currentData()
        if experiment_id is None:
            raise ValueError("Сначала добавьте хотя бы один эксперимент.")
        if (
            self.finished_check.isChecked()
            and self.finished_edit.dateTime().toPython()
            < self.started_edit.dateTime().toPython()
        ):
            raise ValueError("Дата окончания не может быть раньше даты начала.")

        metrics = self.metrics_check.isChecked()
        run_id = self.db.insert_run(
            experiment_id=experiment_id,
            run_no=self.run_no_spin.value(),
            status=self.status_combo.currentData(),
            started_at=to_local(self.started_edit.dateTime().toPython()),
            finished_at=(
                to_local(self.finished_edit.dateTime().toPython())
                if self.finished_check.isChecked()
                else None
            ),
            learning_rate=self.lr_spin.value(),
            epochs=self.epochs_spin.value(),
            precision_score=self.precision_spin.value() if metrics else None,
            recall_score=self.recall_spin.value() if metrics else None,
            f1_score=self.f1_spin.value() if metrics else None,
            roc_auc=self.roc_auc_spin.value() if metrics else None,
            latency_ms=self.latency_spin.value(),
            gpu_used=self.gpu_check.isChecked(),
        )
        QMessageBox.information(
            self, "Готово", f"Запуск добавлен (run_id = {run_id})."
        )
        self.accept()


# ----------------------------------------------------------------------
# Меню «Внести данные»
# ----------------------------------------------------------------------
class InsertMenuDialog(QDialog):
    """Модальное окно выбора сущности; каждая форма открывается отдельно."""

    ITEMS = (
        ("dataset", "Датасет", "Набор трафика: типы атак, размер, дата сбора."),
        ("model", "Модель", "Версия ML-модели: семейство, признаки, параметры."),
        ("experiment", "Эксперимент", "Связка «датасет + модель + тип атаки»."),
        ("run", "Запуск обучения", "Метрики: precision, recall, F1, ROC-AUC."),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Внести данные")
        self.setModal(True)
        self.setMinimumWidth(470)
        self.choice: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(8)

        title = QLabel("Что добавить?")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)

        hint = QLabel(
            "Данные вводятся по порядку: датасет → модель → эксперимент → запуск."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666;")
        layout.addWidget(hint)
        layout.addSpacing(4)

        for key, name, description in self.ITEMS:
            button = QPushButton(f"{name}\n{description}")
            button.setMinimumHeight(52)
            button.setStyleSheet("text-align: left; padding: 8px 12px;")
            button.clicked.connect(lambda _=False, value=key: self._pick(value))
            layout.addWidget(button)

        close_button = QPushButton("Закрыть")
        close_button.clicked.connect(self.reject)
        layout.addWidget(close_button)

    def _pick(self, value: str) -> None:
        self.choice = value
        self.accept()


# ----------------------------------------------------------------------
# Вывод данных
# ----------------------------------------------------------------------
class ViewDialog(QDialog):
    HEADERS = (
        "ID",
        "Эксперимент",
        "Атака",
        "Датасет",
        "Модель",
        "Исследователь",
        "Начало",
        "Теги",
        "Запусков",
        "Лучший F1",
        "Лучший ROC-AUC",
        "Задержка",
    )
    RUN_HEADERS = ("№", "Статус", "F1", "ROC-AUC", "Задержка, мс", "GPU", "Начало", "Окончание")

    def __init__(
        self,
        db: Database,
        parent: QWidget | None = None,
        start_tab: int = 0,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self._rows: list[tuple] = []
        self.setWindowTitle("Показать данные")
        self.setModal(True)
        self.resize(1280, 760)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_summary_tab(), "Сводная таблица")
        self.select_tab = SelectTab(db, self)
        self.tabs.addTab(self.select_tab, "Конструктор SELECT")
        layout.addWidget(self.tabs, 1)

        bottom = QHBoxLayout()
        strings_button = QPushButton("Строковые функции")
        close_button = QPushButton("Закрыть")
        bottom.addWidget(strings_button)
        bottom.addStretch()
        bottom.addWidget(close_button)
        layout.addLayout(bottom)

        strings_button.clicked.connect(self._open_string_functions)
        close_button.clicked.connect(self.accept)

        self.tabs.setCurrentIndex(start_tab)
        self._load()

    def _build_summary_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(self._build_filters())

        splitter = QSplitter(Qt.Vertical)
        splitter.addWidget(self._build_experiments_table())
        splitter.addWidget(self._build_runs_panel())
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.count_label = QLabel("Экспериментов: 0")
        self.count_label.setStyleSheet("color: #555;")
        export_button = QPushButton("Экспорт в CSV")
        bottom.addWidget(self.count_label)
        bottom.addStretch()
        bottom.addWidget(export_button)
        layout.addLayout(bottom)

        export_button.clicked.connect(self._export_csv)
        return page

    def _open_string_functions(self) -> None:
        StringFunctionsDialog(self.db, self).exec()

    def _build_filters(self) -> QGroupBox:
        box = QGroupBox("Фильтры")
        grid = QHBoxLayout(box)
        grid.setSpacing(8)

        self.attack_filter = QComboBox()
        self.attack_filter.addItem("Все атаки", None)
        for attack in ATTACK_TYPES:
            self.attack_filter.addItem(ATTACK_TITLES[attack], attack)

        self.dataset_filter = QComboBox()
        self.dataset_filter.addItem("Все датасеты", None)
        try:
            for dataset_id, name in self.db.list_datasets():
                self.dataset_filter.addItem(name, dataset_id)
        except psycopg2.Error as exc:
            show_db_error(self, exc)

        self.date_check = QCheckBox("С даты")
        self.date_filter = QDateEdit(QDate.currentDate().addMonths(-6))
        self.date_filter.setCalendarPopup(True)
        self.date_filter.setDisplayFormat("dd.MM.yyyy")
        self.date_filter.setEnabled(False)

        self.f1_check = QCheckBox("F1 не ниже")
        self.f1_filter = QDoubleSpinBox()
        self.f1_filter.setRange(0.0, 1.0)
        self.f1_filter.setDecimals(2)
        self.f1_filter.setSingleStep(0.05)
        self.f1_filter.setValue(0.90)
        self.f1_filter.setEnabled(False)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Поиск по названию…")
        self.search_edit.setClearButtonEnabled(True)

        apply_button = QPushButton("Применить")
        reset_button = QPushButton("Сбросить")

        grid.addWidget(QLabel("Атака:"))
        grid.addWidget(self.attack_filter)
        grid.addWidget(QLabel("Датасет:"))
        grid.addWidget(self.dataset_filter)
        grid.addWidget(self.date_check)
        grid.addWidget(self.date_filter)
        grid.addWidget(self.f1_check)
        grid.addWidget(self.f1_filter)
        grid.addWidget(self.search_edit, 1)
        grid.addWidget(apply_button)
        grid.addWidget(reset_button)

        self.date_check.toggled.connect(self.date_filter.setEnabled)
        self.f1_check.toggled.connect(self.f1_filter.setEnabled)
        apply_button.clicked.connect(self._load)
        reset_button.clicked.connect(self._reset)
        self.search_edit.returnPressed.connect(self._load)
        return box

    def _build_experiments_table(self) -> QWidget:
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._load_runs)
        return self.table

    def _build_runs_panel(self) -> QGroupBox:
        box = QGroupBox("Запуски выбранного эксперимента")
        layout = QVBoxLayout(box)
        self.runs_label = QLabel("Выберите эксперимент в верхней таблице.")
        self.runs_label.setStyleSheet("color: #666;")
        layout.addWidget(self.runs_label)
        self.runs_table = QTableWidget(0, len(self.RUN_HEADERS))
        self.runs_table.setHorizontalHeaderLabels(self.RUN_HEADERS)
        self.runs_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.runs_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.runs_table.setWordWrap(False)
        self.runs_table.verticalHeader().setVisible(False)
        runs_header = self.runs_table.horizontalHeader()
        runs_header.setSectionResizeMode(QHeaderView.ResizeToContents)
        runs_header.setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(self.runs_table)
        return box

    # ------------------------------------------------------------------
    def _reset(self) -> None:
        self.attack_filter.setCurrentIndex(0)
        self.dataset_filter.setCurrentIndex(0)
        self.date_check.setChecked(False)
        self.f1_check.setChecked(False)
        self.search_edit.clear()
        self._load()

    def _load(self) -> None:
        try:
            self._rows = self.db.fetch_summary(
                attack=self.attack_filter.currentData(),
                dataset_id=self.dataset_filter.currentData(),
                date_from=(
                    self.date_filter.date().toPython()
                    if self.date_check.isChecked()
                    else None
                ),
                min_f1=self.f1_filter.value() if self.f1_check.isChecked() else None,
                search=self.search_edit.text().strip() or None,
            )
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self.table.setRowCount(0)
        self.table.setRowCount(len(self._rows))
        for row_index, row in enumerate(self._rows):
            (experiment_id, title, attack, dataset, model, researcher,
             started_at, tags, runs_count, best_f1, best_roc, avg_latency) = row
            values = (
                str(experiment_id),
                title,
                attack,
                dataset,
                model,
                researcher,
                format_dt(started_at),
                tags or "—",
                str(runs_count),
                format_num(best_f1),
                format_num(best_roc),
                "—" if avg_latency is None else f"{float(avg_latency):.1f}",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column in (0, 8, 9, 10, 11):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                item.setToolTip(value)
                self.table.setItem(row_index, column, item)

        self.count_label.setText(f"Экспериментов: {len(self._rows)}")
        self.runs_table.setRowCount(0)
        self.runs_label.setText("Выберите эксперимент в верхней таблице.")

    def _selected_experiment_id(self) -> int | None:
        index = self.table.currentIndex()
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        return int(self._rows[index.row()][0])

    def _load_runs(self) -> None:
        experiment_id = self._selected_experiment_id()
        if experiment_id is None:
            return
        try:
            runs = self.db.fetch_runs(experiment_id)
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            return

        self.runs_table.setRowCount(0)
        self.runs_table.setRowCount(len(runs))
        for row_index, (run_no, status, f1, roc_auc, latency,
                        gpu, started, finished) in enumerate(runs):
            values = (
                str(run_no),
                STATUS_TITLES.get(status, status),
                format_num(f1),
                format_num(roc_auc),
                "—" if latency is None else str(latency),
                "да" if gpu else "нет",
                format_dt(started),
                format_dt(finished),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column in (0, 2, 3, 4):
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.runs_table.setItem(row_index, column, item)
            if status == "FAILED":
                for column in range(len(values)):
                    self.runs_table.item(row_index, column).setForeground(QColor("#b00020"))

        self.runs_label.setText(f"Запусков: {len(runs)}")

    # ------------------------------------------------------------------
    def _export_csv(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Экспорт", "Таблица пуста — нечего сохранять.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить таблицу", "experiments.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh, delimiter=";")
                writer.writerow(self.HEADERS)
                for row in self.table_to_rows():
                    writer.writerow(row)
        except OSError as exc:
            QMessageBox.critical(self, "Экспорт", f"Не удалось записать файл:\n{exc}")
            return
        QMessageBox.information(self, "Экспорт", f"Сохранено:\n{path}")

    def table_to_rows(self) -> list[list[str]]:
        rows: list[list[str]] = []
        for row_index in range(self.table.rowCount()):
            rows.append([
                self.table.item(row_index, column).text()
                for column in range(self.table.columnCount())
            ])
        return rows


# ----------------------------------------------------------------------
# Проверка ссылочной целостности
# ----------------------------------------------------------------------
class IntegrityDialog(QDialog):
    HEADERS = ("Проверка", "Ожидаемый результат", "Получено", "Итог")

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Проверка ссылочной целостности")
        self.setModal(True)
        self.resize(860, 480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("Проверка ограничений средствами СУБД")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)

        hint = QLabel(
            "Каждый сценарий выполняется в отдельной транзакции и затем "
            "откатывается (ROLLBACK), поэтому данные в базе не меняются. "
            "СУБД должна отклонить операцию с указанным кодом SQLSTATE."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #555;")
        layout.addWidget(hint)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        layout.addWidget(self.table, 1)

        self.summary = QLabel("Проверки ещё не выполнялись.")
        self.summary.setStyleSheet("color: #555;")
        layout.addWidget(self.summary)

        buttons = QHBoxLayout()
        self.run_button = QPushButton("Выполнить проверки")
        self.run_button.setDefault(True)
        close_button = QPushButton("Закрыть")
        buttons.addWidget(self.run_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        self.run_button.clicked.connect(self._run)
        close_button.clicked.connect(self.accept)

    def _run(self) -> None:
        self.run_button.setEnabled(False)
        try:
            results = self.db.run_integrity_checks()
        except SchemaMissingError as exc:
            QMessageBox.warning(self, "Нет данных", str(exc))
            self.run_button.setEnabled(True)
            return
        except psycopg2.Error as exc:
            show_db_error(self, exc)
            self.run_button.setEnabled(True)
            return
        finally:
            self.run_button.setEnabled(True)

        self.table.setRowCount(0)
        self.table.setRowCount(len(results))
        passed = 0
        for row_index, result in enumerate(results):
            passed += int(result["ok"])
            values = (
                result["name"],
                result["expected"],
                result["actual"],
                "верно" if result["ok"] else "не отклонено",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(result["detail"])
                if column == 3:
                    item.setForeground(QColor("#1b5e20" if result["ok"] else "#b00020"))
                self.table.setItem(row_index, column, item)

        self.summary.setText(
            f"Пройдено проверок: {passed} из {len(results)}. "
            "Подсказку по каждой проверке можно увидеть во всплывающей подсказке."
        )
        if passed == len(results):
            self.summary.setStyleSheet("color: #1b5e20; font-weight: 600;")
        else:
            self.summary.setStyleSheet("color: #b00020; font-weight: 600;")


# ----------------------------------------------------------------------
# Просмотр журнала
# ----------------------------------------------------------------------
class LogDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Журнал приложения")
        self.resize(860, 560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)

        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
        layout.addWidget(self.viewer)

        buttons = QHBoxLayout()
        refresh_button = QPushButton("Обновить")
        close_button = QPushButton("Закрыть")
        buttons.addWidget(QLabel(f"Файл: {LOG_FILE}"))
        buttons.addStretch()
        buttons.addWidget(refresh_button)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        refresh_button.clicked.connect(self.refresh)
        close_button.clicked.connect(self.accept)
        self.refresh()

    def refresh(self) -> None:
        try:
            lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            self.viewer.setPlainText("Журнал пока пуст.")
            return
        self.viewer.setPlainText("\n".join(lines[-500:]))
        scrollbar = self.viewer.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
