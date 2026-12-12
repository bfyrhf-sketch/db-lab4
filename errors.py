"""Преобразование ошибок PostgreSQL в понятные пользователю сообщения.

Каждое ограничение в schema.sql имеет явное имя (uq_…, chk_…, fk_…),
поэтому по имени можно подобрать точный текст подсказки.
"""

from __future__ import annotations

import psycopg2
from psycopg2 import errorcodes

# Названия полей для сообщений «не заполнено обязательное поле»
COLUMN_TITLES = {
    "name": "название",
    "title": "название",
    "version": "версия",
    "source": "источник",
    "attack_types": "типы атак",
    "records_count": "число записей",
    "size_gb": "размер, ГБ",
    "collected_on": "дата сбора",
    "family": "семейство модели",
    "features": "признаки",
    "params_count": "число параметров",
    "attack": "тип атаки",
    "dataset_id": "датасет",
    "model_id": "модель",
    "researcher": "исследователь",
    "started_at": "дата начала",
    "tags": "теги",
    "experiment_id": "эксперимент",
    "run_no": "номер запуска",
    "status": "статус",
    "finished_at": "дата окончания",
    "learning_rate": "скорость обучения",
    "epochs": "число эпох",
    "precision_score": "precision",
    "recall_score": "recall",
    "f1_score": "F1-мера",
    "roc_auc": "ROC-AUC",
    "latency_ms": "задержка обнаружения",
    "gpu_used": "признак GPU",
}

UNIQUE_MESSAGES = {
    "uq_datasets_name": "Датасет с таким названием уже есть в справочнике.",
    "uq_models_name_version": "У модели с таким названием уже существует такая версия.",
    "uq_experiments_title": "Эксперимент с таким названием уже зарегистрирован.",
    "uq_runs_experiment_no": "У этого эксперимента уже есть запуск с таким номером.",
}

CHECK_MESSAGES = {
    "chk_datasets_attack_types": "В датасете должен быть указан хотя бы один тип атаки.",
    "chk_datasets_records": "Число записей в датасете должно быть больше нуля.",
    "chk_datasets_size": "Размер датасета должен быть больше нуля.",
    "chk_datasets_date": "Дата сбора не может быть раньше 2000 года.",
    "chk_models_version": "Версия модели должна иметь вид X.Y.Z, например 1.0.0.",
    "chk_models_features": "У модели должен быть указан хотя бы один признак.",
    "chk_models_params": "Число параметров модели должно быть больше нуля.",
    "chk_experiments_researcher": "Поле «Исследователь» не может быть пустым.",
    "chk_runs_no": "Номер запуска должен быть больше нуля.",
    "chk_runs_learning_rate": "Скорость обучения должна быть больше 0 и не больше 1.",
    "chk_runs_epochs": "Число эпох должно быть от 1 до 1000.",
    "chk_runs_precision": "Precision должна быть в диапазоне от 0 до 1.",
    "chk_runs_recall": "Recall должна быть в диапазоне от 0 до 1.",
    "chk_runs_f1": "F1-мера должна быть в диапазоне от 0 до 1.",
    "chk_runs_roc_auc": "ROC-AUC должна быть в диапазоне от 0 до 1.",
    "chk_runs_latency": "Задержка обнаружения не может быть отрицательной.",
    "chk_runs_time_order": "Окончание запуска не может быть раньше его начала.",
    "chk_runs_success_finished": "Для успешного запуска нужно указать дату окончания.",
}

FK_MESSAGES = {
    "fk_experiments_dataset": "Указанного датасета не существует. Сначала добавьте датасет.",
    "fk_experiments_model": "Указанной модели не существует. Сначала добавьте модель.",
    "fk_runs_experiment": (
        "Указанного эксперимента не существует. Сначала добавьте эксперимент, "
        "а затем запуск."
    ),
}

# Действия ON DELETE/ON UPDATE, которые подсказывают текст при удалении родителя
RESTRICT_MESSAGES = {
    "fk_experiments_dataset": (
        "Нельзя удалить датасет: с ним связаны эксперименты "
        "(ON DELETE RESTRICT). Сначала удалите или переназначьте эксперименты."
    ),
    "fk_runs_experiment": (
        "Нельзя удалить эксперимент: с ним связаны запуски обучения "
        "(ON DELETE CASCADE удалил бы их вместе с экспериментом)."
    ),
}


def _diag(exc: BaseException) -> tuple[str | None, str | None, str | None]:
    """Возвращает (имя ограничения, имя колонки, сообщение сервера)."""
    diag = getattr(exc, "diag", None)
    constraint = getattr(diag, "constraint_name", None) if diag is not None else None
    column = getattr(diag, "column_name", None) if diag is not None else None
    message = getattr(diag, "message_primary", None) if diag is not None else None
    return constraint, column, message


def technical(exc: BaseException) -> str:
    """Технические подробности для кнопки «Показать подробности»."""
    if not isinstance(exc, psycopg2.Error):
        return f"{type(exc).__name__}: {exc}"
    constraint, column, message = _diag(exc)
    parts = []
    if exc.pgcode:
        parts.append(f"SQLSTATE: {exc.pgcode}")
    if constraint:
        parts.append(f"ограничение: {constraint}")
    if column:
        parts.append(f"поле: {column}")
    server_message = (message or str(exc)).strip().splitlines()
    if server_message:
        parts.append("сервер: " + server_message[0])
    return "\n".join(parts)


def humanize(exc: BaseException) -> str:
    """Понятное человеку описание ошибки базы данных."""
    if not isinstance(exc, psycopg2.Error):
        return f"Непредвиденная ошибка: {exc}"

    code = exc.pgcode
    constraint, column, _ = _diag(exc)

    if code == errorcodes.INVALID_PASSWORD:
        return (
            "Неверный пароль пользователя PostgreSQL.\n"
            "Проверьте параметры подключения в файле config.py."
        )
    if code == errorcodes.INVALID_CATALOG_NAME:
        return (
            "База данных не найдена. Создайте её, например:\n"
            "  createdb -U postgres ddos_lab\n"
            "или укажите другое имя в config.py."
        )
    if code == errorcodes.INVALID_AUTHORIZATION_SPECIFICATION:
        return "Пользователь PostgreSQL не существует или не имеет права подключаться."
    if code == errorcodes.INSUFFICIENT_PRIVILEGE:
        return "Недостаточно прав у пользователя PostgreSQL для этой операции."

    if isinstance(exc, psycopg2.OperationalError):
        first_line = str(exc).strip().splitlines()
        detail = first_line[0] if first_line else ""
        return (
            "Не удалось подключиться к PostgreSQL.\n"
            "Проверьте, что сервер запущен, база данных существует, "
            "а host/port/user/password в config.py указаны верно."
            + (f"\n\nПодробности: {detail}" if detail else "")
        )

    if code == errorcodes.UNDEFINED_TABLE:
        return "Таблица не найдена. Сначала нажмите «Создать схему и таблицы»."
    if code in (errorcodes.UNDEFINED_OBJECT, errorcodes.INVALID_SCHEMA_NAME):
        return (
            "Схема ddos_lab, её типы или другие объекты не найдены. "
            "Сначала нажмите «Создать схему и таблицы»."
        )

    if code == errorcodes.UNIQUE_VIOLATION:
        return UNIQUE_MESSAGES.get(
            constraint,
            "Нарушено ограничение UNIQUE: такая запись уже существует.",
        )

    if code == errorcodes.NOT_NULL_VIOLATION:
        field = COLUMN_TITLES.get(column or "", column or "—")
        return f"Не заполнено обязательное поле «{field}» (ограничение NOT NULL)."

    if code == errorcodes.CHECK_VIOLATION:
        return CHECK_MESSAGES.get(
            constraint,
            "Значение не прошло проверку ограничения CHECK.",
        )

    if code in (errorcodes.FOREIGN_KEY_VIOLATION, errorcodes.RESTRICT_VIOLATION):
        # PostgreSQL возвращает 23503 и для ON DELETE RESTRICT; отличаем
        # попытку удаления родителя по тексту «is still referenced».
        deleting_parent = "still referenced" in str(exc)
        if constraint in RESTRICT_MESSAGES and (
            code == errorcodes.RESTRICT_VIOLATION or deleting_parent
        ):
            return RESTRICT_MESSAGES[constraint]
        return FK_MESSAGES.get(
            constraint,
            "Нарушена ссылочная целостность: связанная запись не найдена "
            "или ещё используется.",
        )

    if code == errorcodes.INVALID_TEXT_REPRESENTATION and "enum" in str(exc):
        return (
            "Значение не входит в перечень допустимых для этого ENUM-типа. "
            "Выберите значение из списка."
        )

    if code == errorcodes.DATATYPE_MISMATCH:
        return (
            "Типы данных несовместимы. Например, внешний ключ должен ссылаться "
            "на столбец того же типа."
        )

    if code in (
        errorcodes.INVALID_TEXT_REPRESENTATION,
        errorcodes.INVALID_DATETIME_FORMAT,
    ):
        return (
            "Значение не соответствует типу данных PostgreSQL. "
            "Проверьте формат введённых данных."
        )

    if code in (
        errorcodes.STRING_DATA_RIGHT_TRUNCATION,
        errorcodes.NUMERIC_VALUE_OUT_OF_RANGE,
    ):
        return "Значение выходит за допустимые пределы для этого поля."

    if code == errorcodes.SYNTAX_ERROR:
        return "Ошибка синтаксиса SQL. Обратитесь к журналу приложения."

    # --- ошибки, характерные для ЛР №2 (ALTER TABLE и конструктор SELECT) ---
    if code == errorcodes.UNDEFINED_COLUMN:
        return "Столбец не найден. Обновите список столбцов таблицы."
    if code == errorcodes.DUPLICATE_COLUMN:
        return "Столбец с таким именем уже существует в таблице."
    if code == errorcodes.DUPLICATE_TABLE:
        return "Таблица (или объект) с таким именем уже существует."
    if code == errorcodes.DUPLICATE_OBJECT:
        return (
            "Тип (или другой объект) с таким именем уже существует. "
            "Выберите другое имя."
        )
    if code == errorcodes.INVALID_REGULAR_EXPRESSION:
        return (
            "Некорректное регулярное выражение. Проверьте шаблон, "
            "например: ^DDoS.*$"
        )
    if code == errorcodes.GROUPING_ERROR:
        return (
            "Столбец должен быть указан в GROUP BY или использован внутри "
            "агрегатной функции."
        )
    if code == errorcodes.DEPENDENT_OBJECTS_STILL_EXIST:
        return (
            "Нельзя удалить объект: от него зависят другие объекты. "
            "Повторите операцию с CASCADE."
        )
    if code == errorcodes.FEATURE_NOT_SUPPORTED:
        return (
            "Операция не поддерживается для этих данных. "
            "Возможно, типы несовместимы и нужно другое преобразование."
        )
    if code == errorcodes.INVALID_COLUMN_REFERENCE:
        return "Недопустимая ссылка на столбец в GROUP BY или ORDER BY."
    if code == errorcodes.WRONG_OBJECT_TYPE:
        return (
            "Объект другого типа: например, представление нельзя удалить "
            "командой для материализованного представления и наоборот."
        )

    first_line = str(exc).strip().splitlines()
    detail = first_line[0] if first_line else ""
    return "Ошибка PostgreSQL" + (f": {detail}" if detail else ".")
