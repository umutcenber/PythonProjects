
#!/usr/bin/env python3
"""
Week 17 - MiniDB Engine
A miniature relational database engine built from scratch.

Features
--------
- Custom SQL tokenizer and recursive-descent parser
- SQL expressions: AND, OR, NOT, comparisons, IS NULL, LIKE
- CREATE TABLE with INTEGER, REAL, TEXT, BOOLEAN
- INSERT, SELECT, UPDATE, DELETE
- WHERE, ORDER BY, LIMIT
- B+ tree indexes with linked leaves
- Equality-index query optimization
- Primary key and NOT NULL constraints
- Atomic JSON persistence
- BEGIN, COMMIT, ROLLBACK transactions
- EXPLAIN query plans
- Interactive SQL shell

Run
---
python Week17_MiniDBEngine.py
python Week17_MiniDBEngine.py --db school.mdb
python Week17_MiniDBEngine.py --execute "SHOW TABLES;"
"""

from __future__ import annotations

import argparse
import bisect
import copy
import json
import math
import os
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any


# ============================================================
# Exceptions
# ============================================================

class MiniDBError(Exception):
    pass


class ParseError(MiniDBError):
    pass


class ConstraintError(MiniDBError):
    pass


# ============================================================
# SQL tokenizer
# ============================================================

TOKEN_PATTERN = re.compile(
    r"""
    (?P<SPACE>\s+)
    |(?P<STRING>'(?:''|[^'])*'|"(?:\\.|[^"])*")
    |(?P<NUMBER>\d+(?:\.\d+)?)
    |(?P<OP><=|>=|!=|<>|=|<|>)
    |(?P<PUNCT>[(),.*;])
    |(?P<IDENT>[A-Za-z_][A-Za-z0-9_$]*)
    |(?P<UNKNOWN>.)
    """,
    re.VERBOSE,
)


def tokenize(sql: str) -> list[str]:
    tokens = []

    for match in TOKEN_PATTERN.finditer(sql):
        kind = match.lastgroup
        value = match.group()

        if kind == "SPACE":
            continue
        if kind == "UNKNOWN":
            raise ParseError(f"Unexpected character: {value!r}")

        tokens.append(value)

    return tokens


# ============================================================
# B+ tree implementation
# ============================================================

class BPlusNode:
    def __init__(self, leaf: bool = True):
        self.leaf = leaf
        self.keys: list[Any] = []
        self.values: list[Any] = []
        self.children: list[BPlusNode] = []
        self.next: BPlusNode | None = None


class BPlusTree:
    """
    B+ tree storing unique keys.

    Internal nodes contain separator keys.
    All actual values live in linked leaf nodes.
    """

    def __init__(self, order: int = 16):
        if order < 4:
            raise ValueError("B+ tree order must be at least 4.")

        self.order = order
        self.root = BPlusNode()
        self.size = 0

    def get(self, key: Any) -> Any | None:
        node = self.root

        while not node.leaf:
            index = bisect.bisect_right(node.keys, key)
            node = node.children[index]

        index = bisect.bisect_left(node.keys, key)

        if index < len(node.keys) and node.keys[index] == key:
            return node.values[index]

        return None

    def insert(self, key: Any, value: Any) -> None:
        split = self._insert_recursive(self.root, key, value)

        if split is not None:
            separator, right_node = split
            new_root = BPlusNode(leaf=False)
            new_root.keys = [separator]
            new_root.children = [self.root, right_node]
            self.root = new_root

    def _insert_recursive(
        self, node: BPlusNode, key: Any, value: Any
    ) -> tuple[Any, BPlusNode] | None:

        if node.leaf:
            index = bisect.bisect_left(node.keys, key)

            if index < len(node.keys) and node.keys[index] == key:
                node.values[index] = value
                return None

            node.keys.insert(index, key)
            node.values.insert(index, value)
            self.size += 1

            if len(node.keys) < self.order:
                return None

            middle = len(node.keys) // 2
            right = BPlusNode(leaf=True)

            right.keys = node.keys[middle:]
            right.values = node.values[middle:]

            node.keys = node.keys[:middle]
            node.values = node.values[:middle]

            right.next = node.next
            node.next = right

            return right.keys[0], right

        child_index = bisect.bisect_right(node.keys, key)
        split = self._insert_recursive(
            node.children[child_index], key, value
        )

        if split is None:
            return None

        separator, right_child = split
        node.keys.insert(child_index, separator)
        node.children.insert(child_index + 1, right_child)

        if len(node.keys) < self.order:
            return None

        middle = len(node.keys) // 2
        promoted = node.keys[middle]

        right = BPlusNode(leaf=False)
        right.keys = node.keys[middle + 1:]
        right.children = node.children[middle + 1:]

        node.keys = node.keys[:middle]
        node.children = node.children[:middle + 1]

        return promoted, right

    def delete(self, key: Any) -> bool:
        """
        Rebuild-based deletion keeps this educational implementation
        compact. Inserts and lookups use normal B+ tree operations.
        """
        items = list(self.items())
        if not any(existing == key for existing, _ in items):
            return False

        items = [(k, v) for k, v in items if k != key]
        self.root = BPlusNode()
        self.size = 0

        for existing_key, value in items:
            self.insert(existing_key, value)

        return True

    def _leftmost_leaf(self) -> BPlusNode:
        node = self.root

        while not node.leaf:
            node = node.children[0]

        return node

    def items(self):
        node = self._leftmost_leaf()

        while node is not None:
            for key, value in zip(node.keys, node.values):
                yield key, value
            node = node.next

    def range(self, low=None, high=None):
        for key, value in self.items():
            if low is not None and key < low:
                continue
            if high is not None and key > high:
                break
            yield key, value


# ============================================================
# SQL expression parser
# ============================================================

class ExpressionParser:
    PRECEDENCE = {
        "OR": 1,
        "AND": 2,
        "=": 3,
        "!=": 3,
        "<>": 3,
        "<": 3,
        ">": 3,
        "<=": 3,
        ">=": 3,
        "LIKE": 3,
        "IS": 3,
    }

    def __init__(self, tokens: list[str]):
        self.tokens = tokens
        self.position = 0

    def peek(self) -> str | None:
        if self.position >= len(self.tokens):
            return None
        return self.tokens[self.position]

    def consume(self) -> str:
        token = self.peek()
        if token is None:
            raise ParseError("Unexpected end of expression.")
        self.position += 1
        return token

    def match(self, *values: str) -> bool:
        token = self.peek()
        if token is not None and token.upper() in values:
            self.position += 1
            return True
        return False

    def parse(self):
        expression = self.parse_binary(0)

        if self.peek() is not None:
            raise ParseError(f"Unexpected expression token: {self.peek()}")

        return expression

    def parse_binary(self, minimum: int):
        left = self.parse_prefix()

        while True:
            operator = self.peek()
            if operator is None:
                break

            operator_upper = operator.upper()
            precedence = self.PRECEDENCE.get(operator_upper, -1)

            if precedence < minimum:
                break

            self.consume()

            if operator_upper == "IS":
                negated = self.match("NOT")
                if not self.match("NULL"):
                    raise ParseError("IS must be followed by NULL.")
                right = ("literal", None)
                left = ("is_null", left, negated)
                continue

            right = self.parse_binary(precedence + 1)
            left = ("binary", operator_upper, left, right)

        return left

    def parse_prefix(self):
        if self.match("NOT"):
            return ("not", self.parse_binary(3))

        if self.match("("):
            expression = self.parse_binary(0)
            if not self.match(")"):
                raise ParseError("Expected closing parenthesis.")
            return expression

        token = self.consume()

        if token == "*":
            return ("star",)

        if token.startswith("'") or token.startswith('"'):
            if token.startswith("'"):
                value = token[1:-1].replace("''", "'")
            else:
                value = bytes(token[1:-1], "utf-8").decode(
                    "unicode_escape"
                )
            return ("literal", value)

        if re.fullmatch(r"\d+", token):
            return ("literal", int(token))

        if re.fullmatch(r"\d+\.\d+", token):
            return ("literal", float(token))

        upper = token.upper()

        if upper == "NULL":
            return ("literal", None)
        if upper == "TRUE":
            return ("literal", True)
        if upper == "FALSE":
            return ("literal", False)

        return ("column", token)


def evaluate(expression, row: dict[str, Any]) -> Any:
    kind = expression[0]

    if kind == "literal":
        return expression[1]

    if kind == "column":
        name = expression[1]
        if name not in row:
            raise MiniDBError(f"Unknown column: {name}")
        return row[name]

    if kind == "star":
        return "*"

    if kind == "not":
        return not bool(evaluate(expression[1], row))

    if kind == "is_null":
        result = evaluate(expression[1], row) is None
        return not result if expression[2] else result

    if kind == "binary":
        operator, left_expr, right_expr = expression[1:]
        left = evaluate(left_expr, row)
        right = evaluate(right_expr, row)

        if operator == "AND":
            return bool(left) and bool(right)
        if operator == "OR":
            return bool(left) or bool(right)

        if operator == "LIKE":
            if left is None or right is None:
                return False

            pattern = re.escape(str(right))
            pattern = pattern.replace(r"\%", ".*").replace(r"\_", ".")
            return re.fullmatch(pattern, str(left), re.IGNORECASE) is not None

        if left is None or right is None:
            return False

        try:
            if operator == "=":
                return left == right
            if operator in ("!=", "<>"):
                return left != right
            if operator == "<":
                return left < right
            if operator == ">":
                return left > right
            if operator == "<=":
                return left <= right
            if operator == ">=":
                return left >= right
        except TypeError:
            return False

    raise MiniDBError("Unsupported expression.")


# ============================================================
# SQL statement parser helpers
# ============================================================

class SQLParser:
    def __init__(self, tokens: list[str]):
        self.tokens = tokens
        self.position = 0

    def peek(self) -> str | None:
        if self.position >= len(self.tokens):
            return None
        return self.tokens[self.position]

    def consume(self) -> str:
        token = self.peek()
        if token is None:
            raise ParseError("Unexpected end of SQL statement.")
        self.position += 1
        return token

    def match(self, *values: str) -> bool:
        token = self.peek()
        if token is not None and token.upper() in values:
            self.position += 1
            return True
        return False

    def expect(self, value: str) -> None:
        if not self.match(value):
            raise ParseError(f"Expected {value}, got {self.peek()!r}")

    def identifier(self) -> str:
        token = self.consume()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", token):
            raise ParseError(f"Expected identifier, got {token!r}")
        return token

    def value(self) -> Any:
        token = self.consume()

        if token.startswith("'"):
            return token[1:-1].replace("''", "'")
        if token.startswith('"'):
            return token[1:-1]
        if token.upper() == "NULL":
            return None
        if token.upper() == "TRUE":
            return True
        if token.upper() == "FALSE":
            return False
        if re.fullmatch(r"\d+", token):
            return int(token)
        if re.fullmatch(r"\d+\.\d+", token):
            return float(token)

        raise ParseError(f"Expected a literal value, got {token!r}")

    def comma_separated_identifiers(self) -> list[str]:
        values = [self.identifier()]
        while self.match(","):
            values.append(self.identifier())
        return values

    def expression_until(self, stop_words: set[str]):
        start = self.position
        depth = 0

        while self.position < len(self.tokens):
            token = self.tokens[self.position]
            upper = token.upper()

            if token == "(":
                depth += 1
            elif token == ")":
                if depth == 0:
                    break
                depth -= 1

            if depth == 0 and upper in stop_words:
                break

            self.position += 1

        if self.position == start:
            raise ParseError("Expected an expression.")

        return ExpressionParser(self.tokens[start:self.position]).parse()


# ============================================================
# Database engine
# ============================================================

class MiniDB:
    def __init__(self, database_path: Path):
        self.path = database_path.resolve()
        self.data: dict[str, Any] = {
            "version": 1,
            "next_row_id": 1,
            "tables": {},
        }
        self.indexes: dict[str, dict[str, BPlusTree]] = {}
        self.transaction_snapshot: dict[str, Any] | None = None
        self.dirty = False

        self.load()
        self.rebuild_indexes()

    def load(self) -> None:
        if not self.path.exists():
            return

        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise MiniDBError(f"Could not read database: {self.path}")

        if (
            not isinstance(self.data, dict)
            or "tables" not in self.data
            or "next_row_id" not in self.data
        ):
            raise MiniDBError("Database file has an invalid structure.")

    def persist(self) -> None:
        if self.transaction_snapshot is not None:
            self.dirty = True
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")

        payload = json.dumps(
            self.data, indent=2, ensure_ascii=False, allow_nan=False
        )
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, self.path)
        self.dirty = False

    def rebuild_indexes(self) -> None:
        self.indexes = {}

        for table_name, table in self.data["tables"].items():
            self.indexes[table_name] = {}

            for column in table.get("indexes", []):
                tree = BPlusTree()

                for row in table["rows"]:
                    value = row["values"].get(column)
                    if value is not None:
                        tree.insert(
                            (self.sortable(value), row["id"]),
                            row["id"],
                        )

                self.indexes[table_name][column] = tree

    @staticmethod
    def sortable(value: Any):
        if isinstance(value, bool):
            return (0, int(value))
        if isinstance(value, int):
            return (1, value)
        if isinstance(value, float):
            return (2, value)
        if isinstance(value, str):
            return (3, value.casefold())
        return (4, str(value))

    def table(self, name: str) -> dict[str, Any]:
        if name not in self.data["tables"]:
            raise MiniDBError(f"Table does not exist: {name}")
        return self.data["tables"][name]

    def schema_columns(self, table: dict[str, Any]) -> list[str]:
        return list(table["columns"])

    def validate_value(self, value: Any, definition: dict[str, Any]):
        data_type = definition["type"]

        if value is None:
            if definition.get("not_null") or definition.get("primary_key"):
                raise ConstraintError(
                    f"Column '{definition['name']}' cannot be NULL."
                )
            return None

        if data_type == "INTEGER":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConstraintError(
                    f"Column '{definition['name']}' expects INTEGER."
                )

        elif data_type == "REAL":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConstraintError(
                    f"Column '{definition['name']}' expects REAL."
                )
            value = float(value)
            if not math.isfinite(value):
                raise ConstraintError("REAL values must be finite.")

        elif data_type == "TEXT":
            if not isinstance(value, str):
                raise ConstraintError(
                    f"Column '{definition['name']}' expects TEXT."
                )

        elif data_type == "BOOLEAN":
            if not isinstance(value, bool):
                raise ConstraintError(
                    f"Column '{definition['name']}' expects BOOLEAN."
                )

        return value

    def validate_row(
        self,
        table: dict[str, Any],
        values: dict[str, Any],
        ignore_row_id: int | None = None,
    ) -> dict[str, Any]:
        result = {}

        for name, definition in table["columns"].items():
            result[name] = self.validate_value(
                values.get(name), definition
            )

        for name, definition in table["columns"].items():
            if definition.get("primary_key"):
                value = result[name]

                for existing in table["rows"]:
                    if existing["id"] == ignore_row_id:
                        continue
                    if existing["values"].get(name) == value:
                        raise ConstraintError(
                            f"Duplicate primary key value in '{name}': {value}"
                        )

        return result

    # --------------------------------------------------------
    # DDL
    # --------------------------------------------------------

    def create_table(self, parser: SQLParser) -> None:
        name = parser.identifier()
        parser.expect("(")

        if name in self.data["tables"]:
            raise MiniDBError(f"Table already exists: {name}")

        columns = {}

        while True:
            column_name = parser.identifier()
            data_type = parser.consume().upper()

            if data_type not in {"INTEGER", "REAL", "TEXT", "BOOLEAN"}:
                raise ParseError(f"Unsupported data type: {data_type}")

            definition = {
                "name": column_name,
                "type": data_type,
                "not_null": False,
                "primary_key": False,
            }

            while parser.peek() and parser.peek() != "," and parser.peek() != ")":
                if parser.match("NOT"):
                    parser.expect("NULL")
                    definition["not_null"] = True
                elif parser.match("PRIMARY"):
                    parser.expect("KEY")
                    definition["primary_key"] = True
                    definition["not_null"] = True
                else:
                    raise ParseError(
                        f"Unexpected column constraint: {parser.peek()}"
                    )

            if column_name in columns:
                raise ParseError(f"Duplicate column: {column_name}")

            columns[column_name] = definition

            if parser.match(")"):
                break
            parser.expect(",")

        if not columns:
            raise ParseError("A table must have at least one column.")

        self.data["tables"][name] = {
            "columns": columns,
            "rows": [],
            "indexes": [],
        }

        self.indexes[name] = {}
        self.persist()
        print(f"Table '{name}' created.")

    def create_index(self, parser: SQLParser) -> None:
        parser.match("IF")
        parser.match("NOT")
        parser.match("EXISTS")

        index_name = parser.identifier()
        parser.expect("ON")
        table_name = parser.identifier()
        parser.expect("(")
        column = parser.identifier()
        parser.expect(")")

        table = self.table(table_name)

        if column not in table["columns"]:
            raise MiniDBError(f"Unknown column: {column}")

        if column in table["indexes"]:
            print(f"Index already exists on {table_name}.{column}.")
            return

        table["indexes"].append(column)
        self.rebuild_indexes()
        self.persist()
        print(f"Index '{index_name}' created on {table_name}.{column}.")

    # --------------------------------------------------------
    # DML
    # --------------------------------------------------------

    def insert(self, parser: SQLParser) -> None:
        table_name = parser.identifier()
        table = self.table(table_name)

        if parser.match("("):
            columns = parser.comma_separated_identifiers()
            parser.expect(")")
        else:
            columns = self.schema_columns(table)

        parser.expect("VALUES")
        inserted = 0

        while True:
            parser.expect("(")
            values = [parser.value()]

            while parser.match(","):
                values.append(parser.value())

            parser.expect(")")

            if len(values) != len(columns):
                raise ParseError(
                    "Column count does not match value count."
                )

            if len(set(columns)) != len(columns):
                raise ParseError("Duplicate column in INSERT.")

            unknown = set(columns) - set(table["columns"])
            if unknown:
                raise MiniDBError(f"Unknown columns: {', '.join(unknown)}")

            supplied = dict(zip(columns, values))
            row_values = self.validate_row(table, supplied)

            row_id = self.data["next_row_id"]
            self.data["next_row_id"] += 1

            table["rows"].append({
                "id": row_id,
                "values": row_values,
            })

            for column in table["indexes"]:
                value = row_values.get(column)
                if value is not None:
                    self.indexes[table_name][column].insert(
                        (self.sortable(value), row_id), row_id
                    )

            inserted += 1

            if not parser.match(","):
                break

        self.persist()
        print(f"{inserted} row(s) inserted.")

    def extract_where(self, parser: SQLParser):
        if parser.match("WHERE"):
            return parser.expression_until({"ORDER", "LIMIT"})
        return None

    def select(self, parser: SQLParser, explain: bool = False) -> None:
        columns = []

        if parser.match("*"):
            columns = ["*"]
        else:
            columns = parser.comma_separated_identifiers()

        parser.expect("FROM")
        table_name = parser.identifier()
        table = self.table(table_name)

        unknown = set(columns) - set(table["columns"]) - {"*"}
        if unknown:
            raise MiniDBError(f"Unknown columns: {', '.join(unknown)}")

        where = self.extract_where(parser)

        order_by = None
        descending = False
        limit = None

        if parser.match("ORDER"):
            parser.expect("BY")
            order_by = parser.identifier()
            if order_by not in table["columns"]:
                raise MiniDBError(f"Unknown column: {order_by}")
            if parser.match("DESC"):
                descending = True
            else:
                parser.match("ASC")

        if parser.match("LIMIT"):
            token = parser.consume()
            if not token.isdigit():
                raise ParseError("LIMIT must be a non-negative integer.")
            limit = int(token)

        if parser.peek() == ";":
            parser.consume()

        plan = "TABLE SCAN"
        candidates = table["rows"]

        # Basic index optimizer for column = literal predicates.
        if where and where[0] == "binary" and where[1] == "=":
            left, right = where[2], where[3]

            if left[0] == "column" and right[0] == "literal":
                indexed_column = left[1]
                lookup_value = right[1]

            elif right[0] == "column" and left[0] == "literal":
                indexed_column = right[1]
                lookup_value = left[1]

            else:
                indexed_column = None
                lookup_value = None

            if (
                indexed_column in table["indexes"]
                and lookup_value is not None
            ):
                tree = self.indexes[table_name][indexed_column]
                row_id = tree.get((
                    self.sortable(lookup_value),
                    self._find_row_id_for_value(
                        table, indexed_column, lookup_value
                    ),
                ))

                # Duplicate values can have multiple row IDs.
                matching_ids = {
                    row["id"] for row in table["rows"]
                    if row["values"].get(indexed_column) == lookup_value
                }
                candidates = [
                    row for row in table["rows"]
                    if row["id"] in matching_ids
                ]
                plan = f"INDEX LOOKUP ({indexed_column})"

        if explain:
            print(f"Query plan: {plan}")
            print(f"Estimated candidate rows: {len(candidates)}")
            return

        result = []

        for row in candidates:
            if where is None or evaluate(where, row["values"]):
                result.append(row)

        if order_by:
            result.sort(
                key=lambda row: (
                    row["values"].get(order_by) is None,
                    self.sortable(row["values"].get(order_by)),
                ),
                reverse=descending,
            )

        if limit is not None:
            result = result[:limit]

        selected_columns = (
            self.schema_columns(table) if columns == ["*"] else columns
        )

        self.print_result(selected_columns, result)

    def _find_row_id_for_value(
        self, table: dict[str, Any], column: str, value: Any
    ) -> int:
        for row in table["rows"]:
            if row["values"].get(column) == value:
                return row["id"]
        return -1

    def update(self, parser: SQLParser) -> None:
        table_name = parser.identifier()
        table = self.table(table_name)
        parser.expect("SET")

        assignments = {}

        while True:
            column = parser.identifier()
            if column not in table["columns"]:
                raise MiniDBError(f"Unknown column: {column}")

            parser.expect("=")
            assignments[column] = parser.value()

            if not parser.match(","):
                break

        where = self.extract_where(parser)
        updated = 0

        for row in table["rows"]:
            if where is None or evaluate(where, row["values"]):
                candidate = dict(row["values"])
                candidate.update(assignments)

                row["values"] = self.validate_row(
                    table, candidate, ignore_row_id=row["id"]
                )
                updated += 1

        self.rebuild_indexes()
        self.persist()
        print(f"{updated} row(s) updated.")

    def delete(self, parser: SQLParser) -> None:
        parser.expect("FROM")
        table_name = parser.identifier()
        table = self.table(table_name)
        where = self.extract_where(parser)

        original_count = len(table["rows"])

        if where is None:
            table["rows"] = []
        else:
            table["rows"] = [
                row for row in table["rows"]
                if not evaluate(where, row["values"])
            ]

        deleted = original_count - len(table["rows"])

        self.rebuild_indexes()
        self.persist()
        print(f"{deleted} row(s) deleted.")

    # --------------------------------------------------------
    # Transactions
    # --------------------------------------------------------

    def begin(self) -> None:
        if self.transaction_snapshot is not None:
            raise MiniDBError("A transaction is already active.")

        self.transaction_snapshot = copy.deepcopy(self.data)
        self.dirty = False
        print("Transaction started.")

    def commit_transaction(self) -> None:
        if self.transaction_snapshot is None:
            raise MiniDBError("No active transaction.")

        self.transaction_snapshot = None
        self.persist()
        print("Transaction committed.")

    def rollback(self) -> None:
        if self.transaction_snapshot is None:
            raise MiniDBError("No active transaction.")

        self.data = self.transaction_snapshot
        self.transaction_snapshot = None
        self.dirty = False
        self.rebuild_indexes()
        print("Transaction rolled back.")

    # --------------------------------------------------------
    # Utility commands
    # --------------------------------------------------------

    @staticmethod
    def print_result(columns: list[str], rows: list[dict[str, Any]]) -> None:
        if not columns:
            print("(no columns)")
            return

        values = [
            [MiniDB.display_value(row["values"].get(column)) for column in columns]
            for row in rows
        ]

        widths = [
            max(len(column), *(len(row[index]) for row in values))
            for index, column in enumerate(columns)
        ]

        def line(character: str = "-"):
            return "+" + "+".join(
                character * (width + 2) for width in widths
            ) + "+"

        def render(row: list[str]):
            return "| " + " | ".join(
                value.ljust(widths[index])
                for index, value in enumerate(row)
            ) + " |"

        print(line())
        print(render(columns))
        print(line("="))

        for row in values:
            print(render(row))

        print(line())
        print(f"{len(rows)} row(s).")

    @staticmethod
    def display_value(value: Any) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        return str(value)

    def show_tables(self) -> None:
        names = sorted(self.data["tables"])
        if not names:
            print("No tables.")
            return
        for name in names:
            print(name)

    def describe(self, table_name: str) -> None:
        table = self.table(table_name)

        print(f"\nTable: {table_name}")
        print("-" * 68)
        print(f"{'Column':20} {'Type':12} {'Not Null':10} {'Primary Key'}")
        print("-" * 68)

        for name, definition in table["columns"].items():
            print(
                f"{name:20} "
                f"{definition['type']:12} "
                f"{str(definition['not_null']):10} "
                f"{definition['primary_key']}"
            )

        print(f"\nRows: {len(table['rows'])}")
        print(f"Indexes: {', '.join(table['indexes']) or 'None'}")

    def execute(self, sql: str) -> None:
        sql = sql.strip()
        if not sql:
            return

        tokens = tokenize(sql)

        if tokens and tokens[-1] == ";":
            tokens.pop()

        if not tokens:
            return

        parser = SQLParser(tokens)
        command = parser.consume().upper()

        if command == "CREATE":
            if parser.match("TABLE"):
                self.create_table(parser)
            elif parser.match("INDEX"):
                self.create_index(parser)
            else:
                raise ParseError("Expected TABLE or INDEX after CREATE.")

        elif command == "INSERT":
            parser.expect("INTO")
            self.insert(parser)

        elif command == "SELECT":
            self.select(parser)

        elif command == "UPDATE":
            self.update(parser)

        elif command == "DELETE":
            self.delete(parser)

        elif command == "BEGIN":
            parser.match("TRANSACTION")
            self.begin()

        elif command == "COMMIT":
            self.commit_transaction()

        elif command == "ROLLBACK":
            self.rollback()

        elif command == "SHOW":
            parser.expect("TABLES")
            self.show_tables()

        elif command == "DESCRIBE":
            self.describe(parser.identifier())

        elif command == "EXPLAIN":
            parser.expect("SELECT")
            self.select(parser, explain=True)

        elif command == "HELP":
            self.help()

        elif command == "EXIT" or command == "QUIT":
            raise SystemExit

        else:
            raise ParseError(f"Unknown SQL command: {command}")

    @staticmethod
    def help() -> None:
        print("""
MiniDB SQL reference
--------------------

CREATE TABLE students (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    grade REAL,
    active BOOLEAN
);

INSERT INTO students (id, name, grade, active)
VALUES (1, 'Ada', 95.5, TRUE);

SELECT * FROM students;
SELECT name, grade FROM students WHERE grade >= 90;
SELECT * FROM students WHERE active = TRUE ORDER BY grade DESC LIMIT 5;

UPDATE students SET grade = 98.0 WHERE id = 1;
DELETE FROM students WHERE id = 1;

CREATE INDEX idx_grade ON students (grade);
EXPLAIN SELECT * FROM students WHERE grade = 95.5;

SHOW TABLES;
DESCRIBE students;

BEGIN;
UPDATE students SET grade = 100 WHERE id = 1;
ROLLBACK;

COMMIT;
HELP;
EXIT;

Supported types: INTEGER, REAL, TEXT, BOOLEAN
Supported operators: = != <> < > <= >= AND OR NOT LIKE IS NULL
        """)


# ============================================================
# Interactive shell
# ============================================================

def interactive_shell(database: MiniDB) -> None:
    print("MiniDB Engine v1.0")
    print(f"Database: {database.path}")
    print("Type HELP for commands. Type EXIT to quit.\n")

    buffer = ""

    while True:
        try:
            prompt = "minidb> " if not buffer else "      -> "
            line = input(prompt)

            if not line.strip():
                continue

            buffer += " " + line

            if not buffer.rstrip().endswith(";"):
                continue

            statement = buffer.strip()
            buffer = ""

            database.execute(statement)

        except KeyboardInterrupt:
            print("\nUse EXIT to close MiniDB.")
            buffer = ""

        except EOFError:
            print()
            break

        except SystemExit:
            break

        except MiniDBError as error:
            print(f"ERROR: {error}")

        except (ValueError, TypeError, KeyError) as error:
            print(f"ERROR: {error}")


# ============================================================
# Main
# ============================================================

def main() -> None:
    argument_parser = argparse.ArgumentParser(
        description="MiniDB - a miniature relational database engine."
    )

    argument_parser.add_argument(
        "--db",
        default="minidb.json",
        help="Database file path (default: minidb.json)",
    )

    argument_parser.add_argument(
        "--execute",
        "-e",
        help="Execute one SQL statement and exit.",
    )

    args = argument_parser.parse_args()

    try:
        database = MiniDB(Path(args.db))

        if args.execute:
            database.execute(args.execute)
        else:
            interactive_shell(database)

    except MiniDBError as error:
        print(f"MiniDB error: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
