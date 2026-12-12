"""Безопасная сборка запросов для ЛР №2–№3.

Имена таблиц и столбцов всегда берутся из метаданных и передаются через
``psycopg2.sql.Identifier``; значения — только через параметры ``%s``.
Операторы, агрегатные функции, типы, виды поиска и соединений выбираются из
белых списков, поэтому подставить произвольный SQL через интерфейс нельзя.
"""

from __future__ import annotations

from typing import Any

from psycopg2 import sql

SCHEMA = "ddos_lab"

AGGREGATES = ("COUNT", "SUM", "AVG", "MIN", "MAX")
COMPARISONS = ("=", "<>", ">", ">=", "<", "<=")
SEARCH_MODES = (
    "LIKE",
    "ILIKE",
    "SIMILAR TO",
    "NOT SIMILAR TO",
    "~",
    "~*",
    "!~",
    "!~*",
)
JOIN_TYPES = ("INNER", "LEFT", "RIGHT", "FULL")
SUBQUERY_MODES = ("EXISTS", "NOT EXISTS", "ANY", "ALL")
GROUP_MODES = ("GROUP BY", "ROLLUP", "CUBE", "GROUPING SETS")
CASE_OPERATORS = ("=", "<>", ">", ">=", "<", "<=", "IS NULL", "IS NOT NULL")


def quote(name: str) -> str:
    """Кавычки для предварительного просмотра SQL (как в PostgreSQL)."""
    return '"' + name.replace('"', '""') + '"'


def _qualified(table: str) -> str:
    return f"{quote(SCHEMA)}.{quote(table)}"


def _aggregate_text(func: str, column: str) -> str:
    inside = "*" if column == "*" else quote(column)
    return f"{func}({inside})"


def _comparison(spec: dict[str, Any]) -> tuple[sql.Composable, list[Any], str]:
    """Возвращает (SQL-условие, параметры, текст для предпросмотра)."""
    column = spec["column"]
    op = spec["op"]
    ident = sql.Identifier(column)
    if op in ("IS NULL", "IS NOT NULL"):
        return sql.SQL("{} {}").format(ident, sql.SQL(op)), [], f"{quote(column)} {op}"
    if op not in COMPARISONS:
        raise ValueError(f"Недопустимый оператор сравнения: {op}")
    value = spec.get("value")
    if value in (None, ""):
        raise ValueError(f"Не заполнено значение для условия по столбцу «{column}».")
    return (
        sql.SQL("{} {} %s").format(ident, sql.SQL(op)),
        [value],
        f"{quote(column)} {op} {value!r}",
    )


def _computed(
    spec: dict[str, Any], params: list[Any]
) -> tuple[sql.Composable, str, str]:
    """CASE / COALESCE / NULLIF: возвращает (выражение, псевдоним, текст)."""
    kind = spec.get("kind")
    alias = spec.get("alias", "")

    if kind == "case":
        branches = spec.get("branches") or []
        if not branches:
            raise ValueError("Добавьте хотя бы одну ветку WHEN для CASE.")
        when_parts: list[sql.Composable] = []
        when_text: list[str] = []
        for branch in branches:
            condition, values, text = _comparison(branch)
            params.extend(values)
            params.append(branch.get("result", ""))
            when_parts.append(
                sql.SQL("WHEN {} THEN %s").format(condition)
            )
            when_text.append(f"WHEN {text} THEN {branch.get('result', '')!r}")
        else_value = spec.get("else_value", "")
        params.append(else_value)
        expression = (
            sql.SQL("CASE ")
            + sql.SQL(" ").join(when_parts)
            + sql.SQL(" ELSE %s END")
        )
        text = "CASE " + " ".join(when_text) + f" ELSE {else_value!r} END"
        return expression, alias, text

    if kind == "coalesce":
        column = spec.get("column")
        value = spec.get("value", "")
        params.append(value)
        expression = sql.SQL("COALESCE({}, %s)").format(sql.Identifier(column))
        return expression, alias, f"COALESCE({quote(column)}, {value!r})"

    if kind == "nullif":
        column = spec.get("column")
        value = spec.get("value", "")
        params.append(value)
        expression = sql.SQL("NULLIF({}, %s)").format(sql.Identifier(column))
        return expression, alias, f"NULLIF({quote(column)}, {value!r})"

    raise ValueError(f"Неизвестный вид вычисляемого столбца: {kind}")


def _subquery(
    spec: dict[str, Any], params: list[Any]
) -> tuple[sql.Composable, str]:
    """Условие WHERE на основе вложенного SELECT (EXISTS/ANY/ALL)."""
    mode = spec.get("mode")
    if mode not in SUBQUERY_MODES:
        raise ValueError(f"Недопустимый вид подзапроса: {mode}")
    sub_table = spec.get("sub_table")
    if not sub_table:
        raise ValueError("Выберите таблицу подзапроса.")

    inner_parts: list[sql.Composable] = []
    inner_text: list[str] = []

    corr_sub = spec.get("corr_sub")
    corr_outer = spec.get("corr_outer")
    if corr_sub and corr_outer:
        inner_parts.append(
            sql.SQL("s.{} = e.{}").format(
                sql.Identifier(corr_sub), sql.Identifier(corr_outer)
            )
        )
        inner_text.append(f"s.{quote(corr_sub)} = e.{quote(corr_outer)}")

    inner_column = spec.get("inner_column")
    inner_op = spec.get("inner_op")
    if inner_column and inner_op:
        if inner_op in ("IS NULL", "IS NOT NULL"):
            inner_parts.append(
                sql.SQL("s.{} {}").format(
                    sql.Identifier(inner_column), sql.SQL(inner_op)
                )
            )
            inner_text.append(f"s.{quote(inner_column)} {inner_op}")
        else:
            if inner_op not in COMPARISONS:
                raise ValueError(f"Недопустимый оператор условия: {inner_op}")
            inner_value = spec.get("inner_value")
            if inner_value in (None, ""):
                raise ValueError("Заполните значение условия внутри подзапроса.")
            inner_parts.append(
                sql.SQL("s.{} {} %s").format(
                    sql.Identifier(inner_column), sql.SQL(inner_op)
                )
            )
            params.append(inner_value)
            inner_text.append(f"s.{quote(inner_column)} {inner_op} {inner_value!r}")

    where_sql = sql.SQL("")
    where_text = ""
    if inner_parts:
        where_sql = sql.SQL(" WHERE ") + sql.SQL(" AND ").join(inner_parts)
        where_text = " WHERE " + " AND ".join(inner_text)

    source = sql.SQL(" FROM {}.{} AS s").format(
        sql.Identifier(SCHEMA), sql.Identifier(sub_table)
    )

    if mode in ("EXISTS", "NOT EXISTS"):
        condition = (
            sql.SQL("{} (").format(sql.SQL(mode))
            + sql.SQL("SELECT 1")
            + source
            + where_sql
            + sql.SQL(")")
        )
        text = (
            f"{mode} (SELECT 1 FROM {_qualified(sub_table)} AS s"
            f"{where_text})"
        )
        return condition, text

    outer_column = spec.get("outer_column")
    op = spec.get("op")
    sub_column = spec.get("sub_column")
    if not outer_column:
        raise ValueError("Выберите внешний столбец для ANY/ALL.")
    if op not in COMPARISONS:
        raise ValueError(f"Недопустимый оператор для ANY/ALL: {op}")
    if not sub_column:
        raise ValueError("Выберите столбец подзапроса для ANY/ALL.")

    condition = (
        sql.SQL("e.{} {} {} (").format(
            sql.Identifier(outer_column), sql.SQL(op), sql.SQL(mode)
        )
        + sql.SQL("SELECT s.{}").format(sql.Identifier(sub_column))
        + source
        + where_sql
        + sql.SQL(")")
    )
    text = (
        f"e.{quote(outer_column)} {op} {mode} "
        f"(SELECT s.{quote(sub_column)} FROM {_qualified(sub_table)} AS s"
        f"{where_text})"
    )
    return condition, text


def build_select(
    table: str,
    columns: list[str],
    aggregates: list[dict[str, str]],
    conditions: list[dict[str, str]],
    search: dict[str, str] | None,
    group_by: list[str],
    having: dict[str, str] | None,
    order_by: str | None,
    descending: bool,
    limit: int | None,
    computed: list[dict[str, Any]] | None = None,
    subqueries: list[dict[str, Any]] | None = None,
    group_mode: str = "GROUP BY",
    group_sets: list[list[str]] | None = None,
) -> tuple[sql.Composable, list[Any], str]:
    """Собирает SELECT: столбцы, вычисляемые столбцы, агрегаты, WHERE, поиск,
    подзапросы, GROUP BY/ROLLUP/CUBE/GROUPING SETS, HAVING, ORDER BY и LIMIT."""
    if not table:
        raise ValueError("Выберите таблицу.")
    if group_mode not in GROUP_MODES:
        raise ValueError(f"Недопустимый режим группировки: {group_mode}")

    params: list[Any] = []
    select_parts: list[sql.Composable] = []
    text_parts: list[str] = []
    seen_alias: set[str] = set()

    for column in columns:
        select_parts.append(sql.Identifier(column))
        text_parts.append(quote(column))

    for spec in computed or []:
        alias = spec.get("alias", "")
        if not alias:
            raise ValueError("Укажите псевдоним вычисляемого столбца.")
        if alias in seen_alias:
            raise ValueError(f"Псевдоним «{alias}» уже используется.")
        seen_alias.add(alias)
        expression, alias, text = _computed(spec, params)
        select_parts.append(
            expression + sql.SQL(" AS ") + sql.Identifier(alias)
        )
        text_parts.append(f"{text} AS {quote(alias)}")

    for item in aggregates:
        func = item["func"].upper()
        if func not in AGGREGATES:
            raise ValueError(f"Недопустимая агрегатная функция: {func}")
        column = item["column"]
        if column != "*":
            sql.Identifier(column)  # проверка типа
        if func == "COUNT" and column == "*":
            alias = "count_all"
        else:
            alias = f"{func.lower()}_{column}".replace("*", "all")
        if alias in seen_alias:
            raise ValueError(
                f"Агрегат {_aggregate_text(func, column)} уже добавлен."
            )
        seen_alias.add(alias)
        expression = sql.SQL("{}({})").format(
            sql.SQL(func),
            sql.SQL("*") if column == "*" else sql.Identifier(column),
        )
        select_parts.append(expression + sql.SQL(" AS ") + sql.Identifier(alias))
        text_parts.append(f"{_aggregate_text(func, column)} AS {quote(alias)}")

    if not select_parts:
        raise ValueError("Выберите хотя бы один столбец или добавьте агрегат.")

    where_parts: list[sql.Composable] = []
    where_text: list[str] = []

    for condition in conditions:
        part, values, text = _comparison(condition)
        where_parts.append(part)
        where_text.append(text)
        params.extend(values)

    if search:
        column = search.get("column", "")
        mode = search.get("mode", "")
        pattern = search.get("pattern", "")
        if mode not in SEARCH_MODES:
            raise ValueError(f"Недопустимый вид поиска: {mode}")
        if not pattern:
            raise ValueError("Введите шаблон поиска по тексту.")
        where_parts.append(
            sql.SQL("{} {} %s").format(sql.Identifier(column), sql.SQL(mode))
        )
        params.append(pattern)
        where_text.append(f"{quote(column)} {mode} {pattern!r}")

    for spec in subqueries or []:
        part, text = _subquery(spec, params)
        where_parts.append(part)
        where_text.append(text)

    group_sql = sql.SQL("")
    group_text = ""
    if group_mode == "GROUPING SETS":
        sets = group_sets or []
        if not sets:
            if not group_by:
                raise ValueError("Добавьте хотя бы один набор группировки.")
            sets = [group_by]
        parts: list[sql.Composable] = []
        texts: list[str] = []
        for one_set in sets:
            if one_set:
                parts.append(
                    sql.SQL("({})").format(
                        sql.SQL(", ").join(
                            sql.Identifier(column) for column in one_set
                        )
                    )
                )
                texts.append(
                    "(" + ", ".join(quote(column) for column in one_set) + ")"
                )
            else:
                parts.append(sql.SQL("()"))
                texts.append("()")
        group_sql = (
            sql.SQL(" GROUP BY GROUPING SETS (")
            + sql.SQL(", ").join(parts)
            + sql.SQL(")")
        )
        group_text = " GROUP BY GROUPING SETS (" + ", ".join(texts) + ")"
    elif group_by:
        columns_sql = sql.SQL(", ").join(
            sql.Identifier(column) for column in group_by
        )
        columns_text = ", ".join(quote(column) for column in group_by)
        if group_mode == "ROLLUP":
            group_sql = sql.SQL(" GROUP BY ROLLUP (") + columns_sql + sql.SQL(")")
            group_text = f" GROUP BY ROLLUP ({columns_text})"
        elif group_mode == "CUBE":
            group_sql = sql.SQL(" GROUP BY CUBE (") + columns_sql + sql.SQL(")")
            group_text = f" GROUP BY CUBE ({columns_text})"
        else:
            group_sql = sql.SQL(" GROUP BY ") + columns_sql
            group_text = " GROUP BY " + columns_text

    having_sql = sql.SQL("")
    having_text = ""
    if having:
        func = having["func"].upper()
        if func not in AGGREGATES:
            raise ValueError(f"Недопустимая агрегатная функция: {func}")
        if having["op"] not in COMPARISONS:
            raise ValueError(f"Недопустимый оператор HAVING: {having['op']}")
        value = having.get("value")
        if value in (None, ""):
            raise ValueError("Заполните значение условия HAVING.")
        expression = sql.SQL("{}({})").format(
            sql.SQL(func),
            sql.SQL("*")
            if having["column"] == "*"
            else sql.Identifier(having["column"]),
        )
        having_sql = sql.SQL(" HAVING {} {} %s").format(
            expression, sql.SQL(having["op"])
        )
        having_text = (
            f" HAVING {_aggregate_text(func, having['column'])} "
            f"{having['op']} {value!r}"
        )
        params.append(value)

    order_text = ""
    order_sql = sql.SQL("")
    if order_by:
        direction = sql.SQL("DESC") if descending else sql.SQL("ASC")
        order_sql = sql.SQL(" ORDER BY {} {}").format(
            sql.Identifier(order_by), direction
        )
        order_text = f" ORDER BY {quote(order_by)} {'DESC' if descending else 'ASC'}"

    limit_sql = sql.SQL("")
    limit_text = ""
    if limit:
        if limit < 1 or limit > 10000:
            raise ValueError("LIMIT должен быть от 1 до 10000.")
        limit_sql = sql.SQL(" LIMIT {}").format(sql.Literal(int(limit)))
        limit_text = f" LIMIT {int(limit)}"

    query = (
        sql.SQL("SELECT ")
        + sql.SQL(", ").join(select_parts)
        + sql.SQL(" FROM ")
        + sql.SQL("{}.{}").format(sql.Identifier(SCHEMA), sql.Identifier(table))
        + sql.SQL(" AS e")
    )
    if where_parts:
        query = query + sql.SQL(" WHERE ") + sql.SQL(" AND ").join(where_parts)
    query = query + group_sql + having_sql + order_sql + limit_sql

    text = "SELECT " + ", ".join(text_parts) + f" FROM {_qualified(table)} AS e"
    if where_text:
        text += " WHERE " + " AND ".join(where_text)
    text += group_text + having_text + order_text + limit_text
    return query, params, text


def build_join(
    left_table: str,
    right_table: str,
    left_key: str,
    right_key: str,
    join_type: str,
    columns: list[tuple[str, str]],
    condition: dict[str, str] | None,
    order_by: tuple[str, str] | None,
    descending: bool,
    limit: int | None,
) -> tuple[sql.Composable, list[Any], str]:
    """Собирает запрос с соединением двух таблиц (алиасы l и r)."""
    if not left_table or not right_table:
        raise ValueError("Выберите обе таблицы.")
    if join_type not in JOIN_TYPES:
        raise ValueError(f"Недопустимый тип соединения: {join_type}")
    if not columns:
        raise ValueError("Выберите хотя бы один столбец для вывода.")

    select_parts: list[sql.Composable] = []
    text_parts: list[str] = []
    for alias, column in columns:
        if alias not in ("l", "r"):
            raise ValueError("Недопустимый алиас таблицы.")
        select_parts.append(
            sql.SQL("{}.{}").format(sql.SQL(alias), sql.Identifier(column))
        )
        text_parts.append(f"{alias}.{quote(column)}")

    params: list[Any] = []
    where_sql = sql.SQL("")
    where_text = ""
    if condition:
        alias = condition["alias"]
        column = condition["column"]
        op = condition["op"]
        value = condition.get("value")
        if alias not in ("l", "r"):
            raise ValueError("Недопустимый алиас таблицы.")
        if op in ("IS NULL", "IS NOT NULL"):
            where_sql = sql.SQL(" WHERE {}.{} {}").format(
                sql.SQL(alias), sql.Identifier(column), sql.SQL(op)
            )
            where_text = f" WHERE {alias}.{quote(column)} {op}"
        else:
            if op not in COMPARISONS:
                raise ValueError(f"Недопустимый оператор сравнения: {op}")
            if value in (None, ""):
                raise ValueError(f"Не заполнено значение условия для {alias}.{column}.")
            where_sql = sql.SQL(" WHERE {}.{} {} %s").format(
                sql.SQL(alias), sql.Identifier(column), sql.SQL(op)
            )
            params.append(value)
            where_text = f" WHERE {alias}.{quote(column)} {op} {value!r}"

    order_sql = sql.SQL("")
    order_text = ""
    if order_by:
        alias, column = order_by
        direction = sql.SQL("DESC") if descending else sql.SQL("ASC")
        order_sql = sql.SQL(" ORDER BY {}.{} {}").format(
            sql.SQL(alias), sql.Identifier(column), direction
        )
        order_text = (
            f" ORDER BY {alias}.{quote(column)} {'DESC' if descending else 'ASC'}"
        )

    limit_sql = sql.SQL("")
    limit_text = ""
    if limit:
        if limit < 1 or limit > 10000:
            raise ValueError("LIMIT должен быть от 1 до 10000.")
        limit_sql = sql.SQL(" LIMIT {}").format(sql.Literal(int(limit)))
        limit_text = f" LIMIT {int(limit)}"

    join_keyword = sql.SQL(join_type) + sql.SQL(" JOIN")
    if join_type == "FULL":
        join_keyword = sql.SQL("FULL OUTER JOIN")

    query = (
        sql.SQL("SELECT ")
        + sql.SQL(", ").join(select_parts)
        + sql.SQL(" FROM {}.{} AS l {} {}.{} AS r ON l.{} = r.{}").format(
            sql.Identifier(SCHEMA),
            sql.Identifier(left_table),
            join_keyword,
            sql.Identifier(SCHEMA),
            sql.Identifier(right_table),
            sql.Identifier(left_key),
            sql.Identifier(right_key),
        )
        + where_sql
        + order_sql
        + limit_sql
    )

    text = (
        "SELECT "
        + ", ".join(text_parts)
        + f" FROM {_qualified(left_table)} AS l {join_type} JOIN "
        + f"{_qualified(right_table)} AS r ON l.{quote(left_key)} = r.{quote(right_key)}"
        + where_text
        + order_text
        + limit_text
    )
    return query, params, text
