"""Слой работы с PostgreSQL: подключение, DDL/DML, транзакции, проверки.

Принципы:
* все запросы с пользовательскими данными — параметризованные (%s);
* каждая операция выполняется в отдельной транзакции: COMMIT при успехе,
  ROLLBACK при любой ошибке (событие пишется в журнал);
* проверки ссылочной целостности выполняются в транзакциях, которые
  всегда откатываются, поэтому данные не портятся.
"""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Iterator

import psycopg2
from psycopg2 import errorcodes
from psycopg2 import sql

from config import DB_CONFIG, SCHEMA_FILE, SEED_FILE
from errors import humanize

log = logging.getLogger("db")

SCHEMA = "ddos_lab"

# Типы, которые разрешено выбирать в окне ALTER TABLE (белый список).
ALLOWED_TYPES = (
    "TEXT",
    "VARCHAR(50)",
    "VARCHAR(100)",
    "INTEGER",
    "BIGINT",
    "SMALLINT",
    "NUMERIC(5, 4)",
    "NUMERIC(10, 2)",
    "BOOLEAN",
    "DATE",
    "TIMESTAMPTZ",
    "DOUBLE PRECISION",
)

REFERENTIAL_ACTIONS = ("NO ACTION", "RESTRICT", "CASCADE", "SET NULL", "SET DEFAULT")


class SchemaMissingError(Exception):
    """Схема ddos_lab ещё не создана или в ней нет данных."""


class Database:
    """Тонкая обёртка над psycopg2: одно соединение на операцию."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or DB_CONFIG)

    # ------------------------------------------------------------------
    # Служебные методы
    # ------------------------------------------------------------------
    def _target(self) -> str:
        cfg = self.config
        return f"{cfg['user']}@{cfg['host']}:{cfg['port']}/{cfg['dbname']}"

    @contextmanager
    def _connection(self, action: str) -> Iterator[psycopg2.extensions.connection]:
        log.info("Подключение к %s — %s", self._target(), action)
        try:
            conn = psycopg2.connect(**self.config)
        except psycopg2.Error as exc:
            log.error("Ошибка подключения к %s: %s", self._target(), humanize(exc))
            raise
        try:
            yield conn
            conn.commit()
            log.info("COMMIT — %s", action)
        except Exception as exc:
            conn.rollback()
            log.error("ROLLBACK — %s: %s", action, humanize(exc))
            raise
        finally:
            conn.close()

    def _execute(self, sql: str, params: tuple | None = None) -> list[tuple]:
        """Параметризованный запрос; результат — строки SELECT/RETURNING."""
        with self._connection("выполнение запроса") as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                if cur.description is not None:
                    return cur.fetchall()
                return []

    # ------------------------------------------------------------------
    # Подключение и служебные сведения
    # ------------------------------------------------------------------
    def ping(self) -> dict[str, str]:
        """Проверка подключения: возвращает БД, пользователя и версию сервера."""
        rows = self._execute(
            "SELECT current_database(), current_user, version()"
        )
        dbname, user, version = rows[0]
        return {"dbname": dbname, "user": user, "version": version}

    def counts(self) -> tuple[int, int, int, int]:
        """Количество строк в таблицах: датасеты, модели, эксперименты, запуски."""
        rows = self._execute(
            """
            SELECT (SELECT count(*) FROM ddos_lab.datasets),
                   (SELECT count(*) FROM ddos_lab.models),
                   (SELECT count(*) FROM ddos_lab.experiments),
                   (SELECT count(*) FROM ddos_lab.runs)
            """
        )
        return tuple(int(value) for value in rows[0])  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # DDL и демо-данные
    # ------------------------------------------------------------------
    def create_schema(self) -> None:
        """Выполняет schema.sql: DROP/CREATE схемы, типов, таблиц, индексов."""
        if not SCHEMA_FILE.exists():
            raise FileNotFoundError(f"Не найден файл {SCHEMA_FILE}")
        sql = SCHEMA_FILE.read_text(encoding="utf-8")
        log.info(
            "DDL: DROP SCHEMA IF EXISTS ddos_lab CASCADE; "
            "CREATE SCHEMA / TYPE (attack_type, model_family, run_status) / "
            "TABLE (datasets, models, experiments, runs) / INDEX"
        )
        try:
            with self._connection("создание схемы") as conn:
                with conn.cursor() as cur:
                    cur.execute(sql)
        except psycopg2.Error as exc:
            log.error("Ошибка DDL при создании схемы: %s", humanize(exc))
            raise
        log.info("DDL: схема ddos_lab успешно создана")

    def load_seed(self) -> tuple[int, int, int, int]:
        """Загружает демонстрационные данные из seed.sql."""
        if not SEED_FILE.exists():
            raise FileNotFoundError(f"Не найден файл {SEED_FILE}")
        sql = SEED_FILE.read_text(encoding="utf-8")
        log.info("DML: выполнение seed.sql (INSERT демо-данных)")
        with self._connection("загрузка демо-данных") as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
        counts = self.counts()
        log.info(
            "DML: демо-данные загружены (датасеты=%s, модели=%s, "
            "эксперименты=%s, запуски=%s)",
            *counts,
        )
        return counts

    # ------------------------------------------------------------------
    # INSERT с параметрами
    # ------------------------------------------------------------------
    def insert_dataset(
        self,
        name: str,
        source: str | None,
        attack_types: list[str],
        records_count: int,
        size_gb: float | None,
        collected_on: date,
        is_public: bool,
    ) -> int:
        sql = """
            INSERT INTO ddos_lab.datasets
                (name, source, attack_types, records_count, size_gb,
                 collected_on, is_public)
            VALUES (%s, %s, %s::ddos_lab.attack_type[], %s, %s, %s, %s)
            RETURNING dataset_id
        """
        log.info(
            "DML: INSERT INTO ddos_lab.datasets (name=%r, attack_types=%s, "
            "records_count=%s)", name, attack_types, records_count,
        )
        with self._connection("вставка датасета") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (name, source, attack_types, records_count, size_gb,
                     collected_on, is_public),
                )
                dataset_id = cur.fetchone()[0]
        log.info("DML: добавлен датасет dataset_id=%s", dataset_id)
        return dataset_id

    def insert_model(
        self,
        name: str,
        version: str,
        family: str,
        features: list[str],
        params_count: int | None,
        is_active: bool,
    ) -> int:
        sql = """
            INSERT INTO ddos_lab.models
                (name, version, family, features, params_count, is_active)
            VALUES (%s, %s, %s::ddos_lab.model_family, %s, %s, %s)
            RETURNING model_id
        """
        log.info(
            "DML: INSERT INTO ddos_lab.models (name=%r, version=%r, family=%s)",
            name, version, family,
        )
        with self._connection("вставка модели") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (name, version, family, features, params_count, is_active),
                )
                model_id = cur.fetchone()[0]
        log.info("DML: добавлена модель model_id=%s", model_id)
        return model_id

    def insert_experiment(
        self,
        title: str,
        attack: str,
        dataset_id: int,
        model_id: int | None,
        researcher: str,
        started_at: datetime,
        tags: list[str],
        notes: str | None,
    ) -> int:
        sql = """
            INSERT INTO ddos_lab.experiments
                (title, attack, dataset_id, model_id, researcher,
                 started_at, tags, notes)
            VALUES (%s, %s::ddos_lab.attack_type, %s, %s, %s, %s, %s, %s)
            RETURNING experiment_id
        """
        log.info(
            "DML: INSERT INTO ddos_lab.experiments (title=%r, attack=%s, "
            "dataset_id=%s, model_id=%s)", title, attack, dataset_id, model_id,
        )
        with self._connection("вставка эксперимента") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (title, attack, dataset_id, model_id, researcher,
                     started_at, tags, notes),
                )
                experiment_id = cur.fetchone()[0]
        log.info("DML: добавлен эксперимент experiment_id=%s", experiment_id)
        return experiment_id

    def insert_run(
        self,
        experiment_id: int,
        run_no: int,
        status: str,
        started_at: datetime,
        finished_at: datetime | None,
        learning_rate: float | None,
        epochs: int | None,
        precision_score: float | None,
        recall_score: float | None,
        f1_score: float | None,
        roc_auc: float | None,
        latency_ms: int | None,
        gpu_used: bool,
    ) -> int:
        sql = """
            INSERT INTO ddos_lab.runs
                (experiment_id, run_no, status, started_at, finished_at,
                 learning_rate, epochs, precision_score, recall_score,
                 f1_score, roc_auc, latency_ms, gpu_used)
            VALUES (%s, %s, %s::ddos_lab.run_status, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s)
            RETURNING run_id
        """
        log.info(
            "DML: INSERT INTO ddos_lab.runs (experiment_id=%s, run_no=%s, "
            "status=%s)", experiment_id, run_no, status,
        )
        with self._connection("вставка запуска") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (experiment_id, run_no, status, started_at, finished_at,
                     learning_rate, epochs, precision_score, recall_score,
                     f1_score, roc_auc, latency_ms, gpu_used),
                )
                run_id = cur.fetchone()[0]
        log.info("DML: добавлен запуск run_id=%s", run_id)
        return run_id

    # ------------------------------------------------------------------
    # SELECT для выпадающих списков
    # ------------------------------------------------------------------
    def list_datasets(self) -> list[tuple[int, str]]:
        return self._execute(
            "SELECT dataset_id, name FROM ddos_lab.datasets ORDER BY name"
        )  # type: ignore[return-value]

    def list_models(self) -> list[tuple[int, str]]:
        return self._execute(
            """
            SELECT model_id, name || ' ' || version
            FROM ddos_lab.models
            ORDER BY name, version
            """
        )  # type: ignore[return-value]

    def list_experiments(self) -> list[tuple[int, str, str]]:
        return self._execute(
            """
            SELECT experiment_id, title, attack::text
            FROM ddos_lab.experiments
            ORDER BY experiment_id
            """
        )  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Сводная таблица с фильтрами
    # ------------------------------------------------------------------
    def fetch_summary(
        self,
        attack: str | None = None,
        dataset_id: int | None = None,
        date_from: date | None = None,
        min_f1: float | None = None,
        search: str | None = None,
    ) -> list[tuple]:
        """Эксперименты с JOIN датасетов, моделей и запусков (LEFT JOIN)."""
        conditions: list[str] = []
        having: list[str] = []
        params: list[Any] = []

        if attack:
            conditions.append("e.attack = %s::ddos_lab.attack_type")
            params.append(attack)
        if dataset_id is not None:
            conditions.append("e.dataset_id = %s")
            params.append(dataset_id)
        if date_from is not None:
            conditions.append("e.started_at >= %s")
            params.append(date_from)
        if search:
            conditions.append("e.title ILIKE %s")
            params.append(f"%{search}%")
        if min_f1 is not None:
            having.append("COALESCE(MAX(r.f1_score), 0) >= %s")
            params.append(min_f1)

        where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        having_sql = ("HAVING " + " AND ".join(having)) if having else ""

        sql = f"""
            SELECT
                e.experiment_id,
                e.title,
                e.attack::text,
                d.name,
                COALESCE(m.name || ' ' || m.version, '—'),
                e.researcher,
                e.started_at,
                array_to_string(e.tags, ', '),
                COUNT(r.run_id),
                MAX(r.f1_score),
                MAX(r.roc_auc),
                AVG(r.latency_ms)
            FROM ddos_lab.experiments e
            JOIN ddos_lab.datasets d ON d.dataset_id = e.dataset_id
            LEFT JOIN ddos_lab.models m ON m.model_id = e.model_id
            LEFT JOIN ddos_lab.runs r ON r.experiment_id = e.experiment_id
            {where_sql}
            GROUP BY e.experiment_id, d.name, m.name, m.version
            {having_sql}
            ORDER BY e.experiment_id
        """
        log.info(
            "SELECT: сводка экспериментов (attack=%r, dataset_id=%r, "
            "date_from=%r, min_f1=%r, search=%r)",
            attack, dataset_id, date_from, min_f1, search,
        )
        try:
            return self._execute(sql, tuple(params))
        except psycopg2.Error as exc:
            log.error("Ошибка чтения сводной таблицы: %s", humanize(exc))
            raise

    def fetch_runs(self, experiment_id: int) -> list[tuple]:
        """Запуски выбранного эксперимента."""
        return self._execute(
            """
            SELECT run_no, status::text, f1_score, roc_auc, latency_ms,
                   gpu_used, started_at, finished_at
            FROM ddos_lab.runs
            WHERE experiment_id = %s
            ORDER BY run_no
            """,
            (experiment_id,),
        )  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Демонстрация ссылочной целостности
    # ------------------------------------------------------------------
    _CHECKS: tuple[dict[str, Any], ...] = (
        {
            "name": "FOREIGN KEY: запуск на несуществующий эксперимент",
            "sql": """
                INSERT INTO ddos_lab.runs (experiment_id, run_no, status)
                VALUES (999999, 1, 'QUEUED')
            """,
            "codes": (errorcodes.FOREIGN_KEY_VIOLATION,),
            "expected": "23503 — нарушение внешнего ключа",
        },
        {
            "name": "FOREIGN KEY: эксперимент на несуществующий датасет",
            "sql": """
                INSERT INTO ddos_lab.experiments
                    (title, attack, dataset_id, researcher)
                VALUES ('Проверка FK', 'MIXED', 999999, 'тест')
            """,
            "codes": (errorcodes.FOREIGN_KEY_VIOLATION,),
            "expected": "23503 — нарушение внешнего ключа",
        },
        {
            "name": "ON DELETE RESTRICT: удаление используемого датасета",
            "sql": """
                DELETE FROM ddos_lab.datasets
                WHERE dataset_id = (
                    SELECT dataset_id FROM ddos_lab.experiments LIMIT 1
                )
            """,
            "codes": (errorcodes.FOREIGN_KEY_VIOLATION, errorcodes.RESTRICT_VIOLATION),
            "expected": "23503 — нельзя удалить используемый датасет",
        },
        {
            "name": "UNIQUE: повтор названия датасета",
            "sql": """
                INSERT INTO ddos_lab.datasets
                    (name, attack_types, records_count, collected_on)
                SELECT name, attack_types, records_count, collected_on
                FROM ddos_lab.datasets
                ORDER BY dataset_id
                LIMIT 1
            """,
            "codes": (errorcodes.UNIQUE_VIOLATION,),
            "expected": "23505 — нарушение уникальности",
        },
        {
            "name": "CHECK: F1-мера вне диапазона 0…1",
            "sql": """
                INSERT INTO ddos_lab.runs
                    (experiment_id, run_no, status, f1_score, finished_at)
                SELECT experiment_id, 999, 'SUCCESS', 1.5, now()
                FROM ddos_lab.experiments
                ORDER BY experiment_id
                LIMIT 1
            """,
            "codes": (errorcodes.CHECK_VIOLATION,),
            "expected": "23514 — нарушение CHECK",
        },
        {
            "name": "NOT NULL: не заполнен исследователь",
            "sql": """
                INSERT INTO ddos_lab.experiments
                    (title, attack, dataset_id, researcher)
                SELECT 'Проверка NOT NULL', 'MIXED', dataset_id, NULL
                FROM ddos_lab.datasets
                ORDER BY dataset_id
                LIMIT 1
            """,
            "codes": (errorcodes.NOT_NULL_VIOLATION,),
            "expected": "23502 — обязательное поле пустое",
        },
        {
            "name": "Тип данных: строка в числовом поле",
            "sql": "SELECT run_id FROM ddos_lab.runs WHERE latency_ms = 'abc'",
            "codes": (errorcodes.INVALID_TEXT_REPRESENTATION,),
            "expected": "22P02 — значение не соответствует типу",
        },
    )

    def run_integrity_checks(self) -> list[dict[str, Any]]:
        """Пытается нарушить ограничения; каждая попытка откатывается."""
        datasets, _, experiments, _ = self.counts()
        if datasets == 0 or experiments == 0:
            raise SchemaMissingError(
                "В базе нет данных для проверки.\n"
                "Сначала загрузите демо-данные или добавьте записи вручную."
            )

        results: list[dict[str, Any]] = []
        for check in self._CHECKS:
            log.info("Проверка целостности: %s", check["name"])
            conn = psycopg2.connect(**self.config)
            try:
                conn.autocommit = False
                with conn.cursor() as cur:
                    cur.execute(check["sql"])
                # Операция неожиданно прошла — откатываем и фиксируем провал.
                conn.rollback()
                log.warning(
                    "Проверка «%s»: СУБД не отклонила операцию", check["name"]
                )
                results.append(
                    {
                        "name": check["name"],
                        "expected": check["expected"],
                        "actual": "операция выполнена",
                        "ok": False,
                        "detail": "СУБД не стала отклонять операцию.",
                    }
                )
            except psycopg2.Error as exc:
                conn.rollback()
                ok = exc.pgcode in check["codes"]
                log.warning(
                    "Проверка «%s»: ожидаемое отклонение (%s): %s",
                    check["name"], exc.pgcode, humanize(exc),
                )
                results.append(
                    {
                        "name": check["name"],
                        "expected": check["expected"],
                        "actual": f"{exc.pgcode}",
                        "ok": ok,
                        "detail": humanize(exc),
                    }
                )
            finally:
                conn.close()
        return results

    # ==================================================================
    # ЛР №2. Метаданные схемы
    # ==================================================================
    def list_tables(self) -> list[str]:
        """Таблицы, представления и материализованные представления схемы."""
        rows = self._execute(
            """
            SELECT c.relname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
            ORDER BY c.relname
            """,
            (SCHEMA,),
        )
        return [row[0] for row in rows]

    def list_columns(self, table: str) -> list[dict[str, Any]]:
        """Столбцы таблицы/представления: имя, тип, допустимость NULL, DEFAULT."""
        rows = self._execute(
            """
            SELECT a.attname,
                   format_type(a.atttypid, a.atttypmod),
                   NOT a.attnotnull,
                   pg_get_expr(d.adbin, d.adrelid)
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            LEFT JOIN pg_attrdef d
              ON d.adrelid = a.attrelid AND d.adnum = a.attnum
            WHERE n.nspname = %s AND c.relname = %s
              AND a.attnum > 0 AND NOT a.attisdropped
              AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
            ORDER BY a.attnum
            """,
            (SCHEMA, table),
        )
        return [
            {
                "name": name,
                "type": data_type,
                "nullable": nullable,
                "default": default,
            }
            for name, data_type, nullable, default in rows
        ]

    def list_constraints(self, table: str) -> list[dict[str, str]]:
        """Ограничения таблицы: имя, вид, определение PostgreSQL."""
        rows = self._execute(
            """
            SELECT c.conname, c.contype, pg_get_constraintdef(c.oid)
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = %s AND t.relname = %s
            ORDER BY c.conname
            """,
            (SCHEMA, table),
        )
        titles = {
            "p": "PRIMARY KEY",
            "u": "UNIQUE",
            "c": "CHECK",
            "f": "FOREIGN KEY",
            "x": "EXCLUDE",
        }
        return [
            {"name": name, "type": titles.get(kind, kind), "definition": definition}
            for name, kind, definition in rows
        ]

    # ==================================================================
    # ЛР №2. ALTER TABLE
    # ==================================================================
    @staticmethod
    def _ident(value: str, what: str = "имя") -> sql.Identifier:
        """Проверяет и экранирует идентификатор (таблица, столбец, ограничение)."""
        if not value or not re.fullmatch(r"[a-z_][a-z0-9_]*", value):
            raise ValueError(
                f"Недопустимое {what}: «{value}». Используйте латинские буквы, "
                "цифры и подчёркивание; первый символ — буква."
            )
        return sql.Identifier(value)

    @staticmethod
    def _data_type(value: str) -> sql.Composable:
        """Встроенный тип из белого списка или пользовательский тип схемы."""
        if value in ALLOWED_TYPES:
            return sql.SQL(value)
        if value and re.fullmatch(r"[a-z_][a-z0-9_]*", value):
            return sql.SQL("{}.{}").format(
                sql.Identifier(SCHEMA), sql.Identifier(value)
            )
        raise ValueError(f"Тип данных «{value}» не разрешён.")

    @staticmethod
    def _action(value: str) -> sql.SQL:
        if value not in REFERENTIAL_ACTIONS:
            raise ValueError(f"Действие «{value}» не разрешено.")
        return sql.SQL(value)

    def _ddl(self, statement: sql.Composable, action: str) -> str:
        """Выполняет DDL-оператор в отдельной транзакции, возвращает текст SQL."""
        with self._connection(action) as conn:
            text = statement.as_string(conn)
            log.info("DDL: %s", text)
            with conn.cursor() as cur:
                cur.execute(statement)
        return text

    def _table(self, table: str) -> sql.Composed:
        return sql.SQL("{}.{}").format(sql.Identifier(SCHEMA), self._ident(table, "таблица"))

    def alter_add_column(
        self,
        table: str,
        column: str,
        data_type: str,
        not_null: bool = False,
        default: str | None = None,
    ) -> str:
        extra = sql.SQL("")
        if default not in (None, ""):
            extra = sql.SQL(" DEFAULT {}").format(sql.Literal(default))
        if not_null:
            extra = extra + sql.SQL(" NOT NULL")
        statement = sql.SQL("ALTER TABLE {} ADD COLUMN {} {}{}").format(
            self._table(table),
            self._ident(column, "имя столбца"),
            self._data_type(data_type),
            extra,
        )
        return self._ddl(statement, "ALTER TABLE: добавление столбца")

    def alter_drop_column(self, table: str, column: str, cascade: bool = False) -> str:
        statement = sql.SQL("ALTER TABLE {} DROP COLUMN {}{}").format(
            self._table(table),
            self._ident(column, "имя столбца"),
            sql.SQL(" CASCADE") if cascade else sql.SQL(""),
        )
        return self._ddl(statement, "ALTER TABLE: удаление столбца")

    def alter_rename_table(self, table: str, new_name: str) -> str:
        statement = sql.SQL("ALTER TABLE {} RENAME TO {}").format(
            self._table(table),
            self._ident(new_name, "новое имя таблицы"),
        )
        return self._ddl(statement, "ALTER TABLE: переименование таблицы")

    def alter_rename_column(self, table: str, column: str, new_name: str) -> str:
        statement = sql.SQL("ALTER TABLE {} RENAME COLUMN {} TO {}").format(
            self._table(table),
            self._ident(column, "имя столбца"),
            self._ident(new_name, "новое имя столбца"),
        )
        return self._ddl(statement, "ALTER TABLE: переименование столбца")

    def alter_column_type(self, table: str, column: str, new_type: str) -> str:
        data_type = self._data_type(new_type)
        statement = sql.SQL(
            "ALTER TABLE {} ALTER COLUMN {} TYPE {} USING {}::{}"
        ).format(
            self._table(table),
            self._ident(column, "имя столбца"),
            data_type,
            self._ident(column),
            data_type,
        )
        return self._ddl(statement, "ALTER TABLE: изменение типа столбца")

    def alter_nullable(self, table: str, column: str, not_null: bool) -> str:
        statement = sql.SQL("ALTER TABLE {} ALTER COLUMN {} {} NOT NULL").format(
            self._table(table),
            self._ident(column, "имя столбца"),
            sql.SQL("SET") if not_null else sql.SQL("DROP"),
        )
        return self._ddl(statement, "ALTER TABLE: ограничение NOT NULL")

    def alter_add_check(self, table: str, name: str, expression: str) -> str:
        expression = (expression or "").strip()
        if not expression:
            raise ValueError("Введите условие CHECK, например: latency_ms >= 0")
        if ";" in expression:
            raise ValueError("Условие CHECK не должно содержать точку с запятой.")
        statement = sql.SQL("ALTER TABLE {} ADD CONSTRAINT {} CHECK ({})").format(
            self._table(table),
            self._ident(name, "имя ограничения"),
            sql.SQL(expression),
        )
        return self._ddl(statement, "ALTER TABLE: добавление CHECK")

    def alter_add_unique(self, table: str, name: str, columns: list[str]) -> str:
        if not columns:
            raise ValueError("Выберите хотя бы один столбец для UNIQUE.")
        statement = sql.SQL("ALTER TABLE {} ADD CONSTRAINT {} UNIQUE ({})").format(
            self._table(table),
            self._ident(name, "имя ограничения"),
            sql.SQL(", ").join(sql.Identifier(c) for c in columns),
        )
        return self._ddl(statement, "ALTER TABLE: добавление UNIQUE")

    def alter_add_foreign_key(
        self,
        table: str,
        name: str,
        columns: list[str],
        ref_table: str,
        ref_columns: list[str],
        on_delete: str,
        on_update: str,
    ) -> str:
        if not columns or len(columns) != len(ref_columns):
            raise ValueError("Число столбцов внешнего ключа и ссылки должно совпадать.")
        statement = sql.SQL(
            "ALTER TABLE {} ADD CONSTRAINT {} FOREIGN KEY ({}) "
            "REFERENCES {} ({}) ON DELETE {} ON UPDATE {}"
        ).format(
            self._table(table),
            self._ident(name, "имя ограничения"),
            sql.SQL(", ").join(sql.Identifier(c) for c in columns),
            self._table(ref_table),
            sql.SQL(", ").join(sql.Identifier(c) for c in ref_columns),
            self._action(on_delete),
            self._action(on_update),
        )
        return self._ddl(statement, "ALTER TABLE: добавление FOREIGN KEY")

    def alter_drop_constraint(
        self, table: str, name: str, cascade: bool = False
    ) -> str:
        statement = sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}{}").format(
            self._table(table),
            self._ident(name, "имя ограничения"),
            sql.SQL(" CASCADE") if cascade else sql.SQL(""),
        )
        return self._ddl(statement, "ALTER TABLE: удаление ограничения")

    # ==================================================================
    # ЛР №2. SELECT-конструктор, JOIN и строковые функции
    # ==================================================================
    def run_query(
        self, query: sql.Composable, params: list[Any], action: str = "SELECT"
    ) -> tuple[list[str], list[tuple], str]:
        """Выполняет произвольный выбор; возвращает заголовки, строки и текст SQL."""
        with self._connection(action) as conn:
            with conn.cursor() as cur:
                preview = cur.mogrify(query, params).decode("utf-8", "replace")
                log.info("SQL: %s", preview[:800])
                cur.execute(query, params)
                columns = [description.name for description in cur.description]
                rows = cur.fetchall()
        return columns, rows, preview

    def string_functions_demo(
        self,
        text: str,
        second: str,
        start: int,
        length: int,
        pad_length: int,
        pad_char: str,
    ) -> list[tuple[str, str, str]]:
        """Вычисляет строковые функции PostgreSQL; возвращает (операция, SQL, результат)."""
        query = sql.SQL(
            """
            SELECT t.operation, t.value
            FROM (VALUES
                ('UPPER', UPPER(%s)::text),
                ('LOWER', LOWER(%s)::text),
                ('TRIM',  TRIM(%s)::text),
                ('SUBSTRING', SUBSTRING(%s FROM %s FOR %s)),
                ('LPAD', LPAD(%s, %s, %s)),
                ('RPAD', RPAD(%s, %s, %s)),
                ('CONCAT', CONCAT(%s, %s)),
                ('||', %s || %s)
            ) AS t(operation, value)
            """
        )
        params = [
            text,
            text,
            text,
            text,
            start,
            length,
            text,
            pad_length,
            pad_char or " ",
            text,
            pad_length,
            pad_char or " ",
            text,
            second,
            text,
            second,
        ]
        _, rows, _ = self.run_query(query, params, action="строковые функции")

        snippets = {
            "UPPER": f"UPPER({text!r})",
            "LOWER": f"LOWER({text!r})",
            "TRIM": f"TRIM({text!r})",
            "SUBSTRING": f"SUBSTRING({text!r} FROM {start} FOR {length})",
            "LPAD": f"LPAD({text!r}, {pad_length}, {pad_char!r})",
            "RPAD": f"RPAD({text!r}, {pad_length}, {pad_char!r})",
            "CONCAT": f"CONCAT({text!r}, {second!r})",
            "||": f"{text!r} || {second!r}",
        }
        return [
            (operation, snippets.get(operation, operation), value)
            for operation, value in rows
        ]

    # ==================================================================
    # ЛР №3. Пользовательские типы данных
    # ==================================================================
    def list_user_types(self) -> list[dict[str, str]]:
        """ENUM и составные типы схемы ddos_lab с их составом."""
        enums = self._execute(
            """
            SELECT t.typname,
                   string_agg(e.enumlabel, ', ' ORDER BY e.enumsortorder)
            FROM pg_type t
            JOIN pg_enum e ON e.enumtypid = t.oid
            JOIN pg_namespace n ON n.oid = t.typnamespace
            WHERE n.nspname = %s
            GROUP BY t.typname
            ORDER BY t.typname
            """,
            (SCHEMA,),
        )
        composites = self._execute(
            """
            SELECT t.typname,
                   '(' || string_agg(
                       a.attname || ' ' || format_type(a.atttypid, a.atttypmod),
                       ', ' ORDER BY a.attnum
                   ) || ')'
            FROM pg_type t
            JOIN pg_class c ON c.oid = t.typrelid
            JOIN pg_namespace n ON n.oid = t.typnamespace
            JOIN pg_attribute a
              ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            WHERE n.nspname = %s AND t.typtype = 'c' AND c.relkind = 'c'
            GROUP BY t.typname
            ORDER BY t.typname
            """,
            (SCHEMA,),
        )
        result = [
            {"name": name, "kind": "ENUM", "definition": definition}
            for name, definition in enums
        ]
        result += [
            {"name": name, "kind": "COMPOSITE", "definition": definition}
            for name, definition in composites
        ]
        return sorted(result, key=lambda item: (item["kind"], item["name"]))

    def create_enum_type(self, name: str, values: list[str]) -> str:
        clean: list[str] = []
        for value in values:
            value = value.strip()
            if value and value not in clean:
                clean.append(value)
        if not clean:
            raise ValueError("Укажите хотя бы одно значение ENUM.")
        statement = sql.SQL("CREATE TYPE {}.{} AS ENUM ({})").format(
            sql.Identifier(SCHEMA),
            self._ident(name, "имя типа"),
            sql.SQL(", ").join(sql.Literal(value) for value in clean),
        )
        return self._ddl(statement, "CREATE TYPE: ENUM")

    def create_composite_type(self, name: str, fields: list[dict[str, str]]) -> str:
        if not fields:
            raise ValueError("Добавьте хотя бы одно поле составного типа.")
        parts = [
            sql.SQL("{} {}").format(
                self._ident(field["name"], "имя поля"),
                self._data_type(field["type"]),
            )
            for field in fields
        ]
        statement = sql.SQL("CREATE TYPE {}.{} AS ({})").format(
            sql.Identifier(SCHEMA),
            self._ident(name, "имя типа"),
            sql.SQL(", ").join(parts),
        )
        return self._ddl(statement, "CREATE TYPE: составной тип")

    def create_table_with_columns(
        self, table: str, columns: list[dict[str, object]]
    ) -> str:
        """CREATE TABLE с произвольными столбцами (включая пользовательские типы)."""
        if not columns:
            raise ValueError("Добавьте хотя бы один столбец.")
        definitions: list[sql.Composable] = []
        primary_keys: list[sql.Identifier] = []
        for column in columns:
            name = str(column["name"])
            part = sql.SQL("{} {}").format(
                self._ident(name, "имя столбца"),
                self._data_type(str(column["type"])),
            )
            if column.get("not_null"):
                part = part + sql.SQL(" NOT NULL")
            if column.get("pk"):
                primary_keys.append(sql.Identifier(name))
            definitions.append(part)
        if primary_keys:
            definitions.append(
                sql.SQL("PRIMARY KEY ({})").format(
                    sql.SQL(", ").join(primary_keys)
                )
            )
        statement = sql.SQL("CREATE TABLE {}.{} ({})").format(
            sql.Identifier(SCHEMA),
            self._ident(table, "имя таблицы"),
            sql.SQL(", ").join(definitions),
        )
        return self._ddl(statement, "CREATE TABLE")

    def alter_type_add_value(self, type_name: str, value: str) -> str:
        if not value.strip():
            raise ValueError("Введите новое значение ENUM.")
        statement = sql.SQL("ALTER TYPE {}.{} ADD VALUE {}").format(
            sql.Identifier(SCHEMA),
            self._ident(type_name, "имя типа"),
            sql.Literal(value.strip()),
        )
        return self._ddl(statement, "ALTER TYPE: новое значение")

    def rename_type(self, type_name: str, new_name: str) -> str:
        statement = sql.SQL("ALTER TYPE {}.{} RENAME TO {}").format(
            sql.Identifier(SCHEMA),
            self._ident(type_name, "имя типа"),
            self._ident(new_name, "новое имя типа"),
        )
        return self._ddl(statement, "ALTER TYPE: переименование")

    def drop_type(self, type_name: str, cascade: bool = False) -> str:
        statement = sql.SQL("DROP TYPE {}.{}{}").format(
            sql.Identifier(SCHEMA),
            self._ident(type_name, "имя типа"),
            sql.SQL(" CASCADE") if cascade else sql.SQL(""),
        )
        return self._ddl(statement, "DROP TYPE")

    # ==================================================================
    # ЛР №4. Представления и материализованные представления
    # ==================================================================
    def list_views(self) -> list[dict[str, str]]:
        """Обычные и материализованные представления схемы с определениями."""
        rows = self._execute(
            """
            SELECT viewname, 'VIEW', definition
            FROM pg_views WHERE schemaname = %s
            UNION ALL
            SELECT matviewname, 'MATERIALIZED VIEW', definition
            FROM pg_matviews WHERE schemaname = %s
            ORDER BY 1
            """,
            (SCHEMA, SCHEMA),
        )
        return [
            {"name": name, "kind": kind, "definition": definition}
            for name, kind, definition in rows
        ]

    @staticmethod
    def _literal_condition(
        condition: dict[str, str]
    ) -> tuple[sql.Composable, str]:
        """Условие с литералом (для DDL, где параметры не передаются)."""
        column = condition["column"]
        op = condition["op"]
        if op in ("IS NULL", "IS NOT NULL"):
            return (
                sql.SQL("{} {}").format(sql.Identifier(column), sql.SQL(op)),
                f'"{column}" {op}',
            )
        if op not in ("=", "<>", ">", ">=", "<", "<="):
            raise ValueError(f"Недопустимый оператор условия: {op}")
        value = condition.get("value")
        if value in (None, ""):
            raise ValueError("Заполните значение условия для представления.")
        return (
            sql.SQL("{} {} {}").format(
                sql.Identifier(column), sql.SQL(op), sql.Literal(value)
            ),
            f'"{column}" {op} {value!r}',
        )

    def _view_select(
        self,
        table: str,
        columns: list[str],
        condition: dict[str, str] | None,
    ) -> tuple[sql.Composable, str]:
        if not columns:
            raise ValueError("Выберите хотя бы один столбец представления.")
        select_sql = sql.SQL("SELECT {} FROM {}.{}").format(
            sql.SQL(", ").join(sql.Identifier(column) for column in columns),
            sql.Identifier(SCHEMA),
            self._ident(table, "имя таблицы"),
        )
        text = (
            "SELECT "
            + ", ".join(f'"{column}"' for column in columns)
            + f' FROM "{SCHEMA}"."{table}"'
        )
        if condition:
            part, condition_text = self._literal_condition(condition)
            select_sql = select_sql + sql.SQL(" WHERE ") + part
            text += " WHERE " + condition_text
        return select_sql, text

    def create_view(
        self,
        name: str,
        table: str,
        columns: list[str],
        condition: dict[str, str] | None = None,
        or_replace: bool = False,
    ) -> str:
        select_sql, select_text = self._view_select(table, columns, condition)
        prefix = (
            sql.SQL("CREATE OR REPLACE VIEW ")
            if or_replace
            else sql.SQL("CREATE VIEW ")
        )
        statement = (
            prefix
            + sql.SQL("{}.{}").format(
                sql.Identifier(SCHEMA), self._ident(name, "имя представления")
            )
            + sql.SQL(" AS ")
            + select_sql
        )
        action = "CREATE VIEW" if not or_replace else "CREATE OR REPLACE VIEW"
        text = f"{action} {SCHEMA}.{name} AS {select_text}"
        log.info("DDL: %s", text)
        return self._ddl(statement, action)

    def create_materialized_view(
        self,
        name: str,
        table: str,
        columns: list[str],
        condition: dict[str, str] | None = None,
        with_data: bool = True,
    ) -> str:
        select_sql, select_text = self._view_select(table, columns, condition)
        statement = (
            sql.SQL("CREATE MATERIALIZED VIEW {}.{} AS ").format(
                sql.Identifier(SCHEMA), self._ident(name, "имя представления")
            )
            + select_sql
            + (sql.SQL(" WITH DATA") if with_data else sql.SQL(" WITH NO DATA"))
        )
        log.info(
            "DDL: CREATE MATERIALIZED VIEW %s.%s AS %s %s",
            SCHEMA, name, select_text, "WITH DATA" if with_data else "WITH NO DATA",
        )
        return self._ddl(statement, "CREATE MATERIALIZED VIEW")

    def refresh_materialized_view(self, name: str) -> str:
        statement = sql.SQL("REFRESH MATERIALIZED VIEW {}.{}").format(
            sql.Identifier(SCHEMA), self._ident(name, "имя представления")
        )
        return self._ddl(statement, "REFRESH MATERIALIZED VIEW")

    def drop_view(self, name: str, materialized: bool, cascade: bool = False) -> str:
        kind = "MATERIALIZED VIEW" if materialized else "VIEW"
        statement = sql.SQL("DROP {} {}.{}{}").format(
            sql.SQL(kind),
            sql.Identifier(SCHEMA),
            self._ident(name, "имя представления"),
            sql.SQL(" CASCADE") if cascade else sql.SQL(""),
        )
        return self._ddl(statement, f"DROP {kind}")

    def view_rows(
        self, name: str, limit: int = 100
    ) -> tuple[list[str], list[tuple], str]:
        query = sql.SQL("SELECT * FROM {}.{} LIMIT {}").format(
            sql.Identifier(SCHEMA),
            self._ident(name, "имя представления"),
            sql.Literal(int(limit)),
        )
        return self.run_query(query, [], action="SELECT из представления")
