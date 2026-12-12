"""Сборка запросов с Common Table Expressions (ЛР №4, п. 4).

CTE — это именованные временные выборки, объявленные в WITH. Итоговый запрос
может читать одну CTE или соединять две CTE по выбранным столбцам.
"""

from __future__ import annotations

import re
from typing import Any

from psycopg2 import sql

SCHEMA = "ddos_lab"
COMPARISONS = ("=", "<>", ">", ">=", "<", "<=")
JOIN_TYPES = ("INNER", "LEFT", "RIGHT", "FULL")


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _ident(value: str, what: str = "имя") -> sql.Identifier:
    if not value or not re.fullmatch(r"[a-z_][a-z0-9_]*", value):
        raise ValueError(
            f"Недопустимое {what}: «{value}». Используйте латинские буквы, "
            "цифры и подчёркивание."
        )
    return sql.Identifier(value)


def _condition(
    spec: dict[str, str], params: list[Any]
) -> tuple[sql.Composable, str]:
    column = spec["column"]
    op = spec["op"]
    if op in ("IS NULL", "IS NOT NULL"):
        return (
            sql.SQL("{} {}").format(sql.Identifier(column), sql.SQL(op)),
            f"{quote(column)} {op}",
        )
    if op not in COMPARISONS:
        raise ValueError(f"Недопустимый оператор условия: {op}")
    value = spec.get("value")
    if value in (None, ""):
        raise ValueError(f"Заполните значение условия для столбца «{column}».")
    params.append(value)
    return (
        sql.SQL("{} {} %s").format(sql.Identifier(column), sql.SQL(op)),
        f"{quote(column)} {op} {value!r}",
    )


def build_cte_query(
    ctes: list[dict[str, Any]],
    main_name: str,
    columns: list[tuple[str, str]],
    join: dict[str, str] | None,
    order_by: tuple[str, str] | None,
    descending: bool,
    limit: int | None,
) -> tuple[sql.Composable, list[Any], str]:
    """Собирает WITH … SELECT … [JOIN] … [ORDER BY] [LIMIT]."""
    if not ctes:
        raise ValueError("Добавьте хотя бы одну CTE.")
    names = [cte["name"] for cte in ctes]
    if main_name not in names:
        raise ValueError("Выберите основную CTE.")
    if not columns:
        raise ValueError("Выберите столбцы итогового запроса.")

    params: list[Any] = []
    cte_parts: list[sql.Composable] = []
    cte_texts: list[str] = []
    for cte in ctes:
        name = _ident(cte["name"], "имя CTE")
        table = _ident(cte["table"], "имя таблицы")
        if not cte["columns"]:
            raise ValueError(f"В CTE «{cte['name']}» не выбраны столбцы.")
        select_sql = sql.SQL("SELECT {} FROM {}.{}").format(
            sql.SQL(", ").join(
                sql.Identifier(column) for column in cte["columns"]
            ),
            sql.Identifier(SCHEMA),
            table,
        )
        select_text = (
            "SELECT "
            + ", ".join(quote(column) for column in cte["columns"])
            + f" FROM {quote(SCHEMA)}.{quote(cte['table'])}"
        )
        condition = cte.get("condition")
        if condition:
            part, part_text = _condition(condition, params)
            select_sql = select_sql + sql.SQL(" WHERE ") + part
            select_text += " WHERE " + part_text
        cte_parts.append(
            sql.SQL("{} AS (").format(name) + select_sql + sql.SQL(")")
        )
        cte_texts.append(f"{quote(cte['name'])} AS ({select_text})")

    select_parts: list[sql.Composable] = []
    select_texts: list[str] = []
    for alias, column in columns:
        if alias not in ("a", "b"):
            raise ValueError("Недопустимый псевдоним источника.")
        select_parts.append(
            sql.SQL("{}.{}").format(sql.SQL(alias), sql.Identifier(column))
        )
        select_texts.append(f"{alias}.{quote(column)}")

    from_sql = sql.SQL(" FROM {} AS a ").format(_ident(main_name, "имя CTE"))
    from_text = f" FROM {quote(main_name)} AS a"

    if join:
        join_type = join.get("type", "INNER")
        if join_type not in JOIN_TYPES:
            raise ValueError(f"Недопустимый тип соединения: {join_type}")
        join_name = join.get("name")
        if join_name not in names:
            raise ValueError("Выберите CTE для соединения.")
        left_key = join.get("left_key")
        right_key = join.get("right_key")
        if not left_key or not right_key:
            raise ValueError("Выберите столбцы связи для соединения CTE.")
        keyword = sql.SQL(join_type) + sql.SQL(" JOIN")
        if join_type == "FULL":
            keyword = sql.SQL("FULL OUTER JOIN")
        from_sql = from_sql + keyword + sql.SQL(" {} AS b ON a.{} = b.{}").format(
            _ident(join_name, "имя CTE"),
            sql.Identifier(left_key),
            sql.Identifier(right_key),
        )
        from_text += (
            f" {join_type} JOIN {quote(join_name)} AS b "
            f"ON a.{quote(left_key)} = b.{quote(right_key)}"
        )

    order_sql = sql.SQL("")
    order_text = ""
    if order_by:
        alias, column = order_by
        direction = sql.SQL("DESC") if descending else sql.SQL("ASC")
        order_sql = sql.SQL(" ORDER BY {}.{} {}").format(
            sql.SQL(alias), sql.Identifier(column), direction
        )
        order_text = f" ORDER BY {alias}.{quote(column)} {'DESC' if descending else 'ASC'}"

    limit_sql = sql.SQL("")
    limit_text = ""
    if limit:
        if limit < 1 or limit > 10000:
            raise ValueError("LIMIT должен быть от 1 до 10000.")
        limit_sql = sql.SQL(" LIMIT {}").format(sql.Literal(int(limit)))
        limit_text = f" LIMIT {int(limit)}"

    query = (
        sql.SQL("WITH ")
        + sql.SQL(", ").join(cte_parts)
        + sql.SQL(" SELECT ")
        + sql.SQL(", ").join(select_parts)
        + from_sql
        + order_sql
        + limit_sql
    )
    text = (
        "WITH "
        + ", ".join(cte_texts)
        + " SELECT "
        + ", ".join(select_texts)
        + from_text
        + order_text
        + limit_text
    )
    return query, params, text
