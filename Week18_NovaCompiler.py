
#!/usr/bin/env python3
"""
Week 18 - Nova Compiler
A single-file compiler and virtual machine for the Nova language.

Pipeline:
    Source -> Lexer -> Parser -> AST -> Optimizer
           -> Semantic Analyzer -> Bytecode Compiler -> Virtual Machine

Features:
- Variables and assignment
- Integers, floats, strings, booleans
- Arithmetic and comparison operators
- Boolean logic
- if / else statements
- while loops
- Nested blocks
- Lexer with line and column tracking
- Recursive-descent parser and precedence handling
- Semantic analysis and definite-assignment checks
- Constant folding and dead-branch elimination
- Stack-based bytecode compiler
- Virtual machine with execution limits
- Source-level runtime error reporting
- Bytecode inspection
- Interactive REPL

Usage:
    python Week18_NovaCompiler.py
    python Week18_NovaCompiler.py program.nova
    python Week18_NovaCompiler.py program.nova --bytecode
    python Week18_NovaCompiler.py program.nova --tokens
    python Week18_NovaCompiler.py program.nova --ast
    python Week18_NovaCompiler.py -e "print 10 + 20;"
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


# ============================================================
# Errors
# ============================================================

class NovaError(Exception):
    pass


class NovaSyntaxError(NovaError):
    pass


class NovaSemanticError(NovaError):
    pass


class NovaRuntimeError(NovaError):
    pass


@dataclass
class SourceLocation:
    line: int
    column: int

    def __str__(self):
        return f"line {self.line}, column {self.column}"


# ============================================================
# Lexer
# ============================================================

@dataclass
class Token:
    kind: str
    value: Any
    location: SourceLocation

    def __repr__(self):
        return (
            f"Token({self.kind}, {self.value!r}, "
            f"{self.location.line}:{self.location.column})"
        )


KEYWORDS = {
    "let": "LET",
    "print": "PRINT",
    "if": "IF",
    "else": "ELSE",
    "while": "WHILE",
    "true": "TRUE",
    "false": "FALSE",
    "and": "AND",
    "or": "OR",
    "not": "NOT",
}


class Lexer:
    TWO_CHAR = {"==", "!=", "<=", ">="}
    SINGLE_CHAR = {
        "+", "-", "*", "/", "%",
        "=", "<", ">",
        "(", ")", "{", "}",
        ";",
    }

    def __init__(self, source: str):
        self.source = source
        self.position = 0
        self.line = 1
        self.column = 1

    def peek(self, offset: int = 0) -> str:
        index = self.position + offset
        if index >= len(self.source):
            return "\0"
        return self.source[index]

    def advance(self) -> str:
        char = self.peek()

        if char == "\0":
            return char

        self.position += 1

        if char == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1

        return char

    def location(self) -> SourceLocation:
        return SourceLocation(self.line, self.column)

    def error(self, message: str):
        raise NovaSyntaxError(
            f"{message} at line {self.line}, column {self.column}"
        )

    def read_number(self, start: SourceLocation) -> Token:
        chars = []

        while self.peek().isdigit():
            chars.append(self.advance())

        if self.peek() == "." and self.peek(1).isdigit():
            chars.append(self.advance())

            while self.peek().isdigit():
                chars.append(self.advance())

            return Token("NUMBER", float("".join(chars)), start)

        return Token("NUMBER", int("".join(chars)), start)

    def read_identifier(self, start: SourceLocation) -> Token:
        chars = []

        while self.peek().isalnum() or self.peek() == "_":
            chars.append(self.advance())

        value = "".join(chars)
        kind = KEYWORDS.get(value, "IDENT")
        return Token(kind, value, start)

    def read_string(self, start: SourceLocation) -> Token:
        quote = self.advance()
        chars = []

        while self.peek() != quote:
            char = self.peek()

            if char == "\0":
                self.error("Unterminated string")

            if char == "\n":
                self.error("Newlines are not allowed inside strings")

            if char == "\\":
                self.advance()
                escaped = self.advance()

                escapes = {
                    "n": "\n",
                    "t": "\t",
                    "r": "\r",
                    "\\": "\\",
                    "'": "'",
                    '"': '"',
                }

                if escaped not in escapes:
                    self.error(f"Unknown escape sequence: \\{escaped}")

                chars.append(escapes[escaped])
            else:
                chars.append(self.advance())

        self.advance()
        return Token("STRING", "".join(chars), start)

    def tokenize(self) -> list[Token]:
        tokens = []

        while self.peek() != "\0":
            char = self.peek()

            if char.isspace():
                self.advance()
                continue

            if char == "#":
                while self.peek() not in ("\n", "\0"):
                    self.advance()
                continue

            start = self.location()

            if char.isdigit():
                tokens.append(self.read_number(start))
                continue

            if char.isalpha() or char == "_":
                tokens.append(self.read_identifier(start))
                continue

            if char in ("'", '"'):
                tokens.append(self.read_string(start))
                continue

            pair = char + self.peek(1)

            if pair in self.TWO_CHAR:
                self.advance()
                self.advance()
                tokens.append(Token("OP", pair, start))
                continue

            if char in self.SINGLE_CHAR:
                self.advance()
                tokens.append(Token("PUNCT", char, start))
                continue

            self.error(f"Unexpected character {char!r}")

        tokens.append(
            Token("EOF", None, self.location())
        )

        return tokens


# ============================================================
# Abstract Syntax Tree
# ============================================================

@dataclass
class Node:
    location: SourceLocation


@dataclass
class Program(Node):
    statements: list[Node]


@dataclass
class Block(Node):
    statements: list[Node]


@dataclass
class LetStatement(Node):
    name: str
    initializer: Node


@dataclass
class Assignment(Node):
    name: str
    expression: Node


@dataclass
class PrintStatement(Node):
    expression: Node


@dataclass
class ExpressionStatement(Node):
    expression: Node


@dataclass
class IfStatement(Node):
    condition: Node
    then_branch: Block
    else_branch: Block | None


@dataclass
class WhileStatement(Node):
    condition: Node
    body: Block


@dataclass
class Literal(Node):
    value: Any


@dataclass
class Variable(Node):
    name: str


@dataclass
class Unary(Node):
    operator: str
    operand: Node


@dataclass
class Binary(Node):
    left: Node
    operator: str
    right: Node


# ============================================================
# Parser
# ============================================================

class Parser:
    PRECEDENCE = {
        "or": 1,
        "and": 2,
        "==": 3,
        "!=": 3,
        "<": 3,
        ">": 3,
        "<=": 3,
        ">=": 3,
        "+": 4,
        "-": 4,
        "*": 5,
        "/": 5,
        "%": 5,
    }

    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.position = 0

    def peek(self) -> Token:
        return self.tokens[self.position]

    def advance(self) -> Token:
        token = self.peek()

        if token.kind != "EOF":
            self.position += 1

        return token

    def check(self, kind: str, value: Any = None) -> bool:
        token = self.peek()

        if token.kind != kind:
            return False

        return value is None or token.value == value

    def match(self, kind: str, value: Any = None) -> bool:
        if self.check(kind, value):
            self.advance()
            return True
        return False

    def expect(
        self,
        kind: str,
        value: Any = None,
        description: str | None = None,
    ) -> Token:
        if self.check(kind, value):
            return self.advance()

        token = self.peek()
        expected = description or value or kind

        raise NovaSyntaxError(
            f"Expected {expected} at {token.location}, "
            f"got {token.value!r}"
        )

    def parse(self) -> Program:
        statements = []

        while not self.check("EOF"):
            statements.append(self.statement())

        return Program(
            self.tokens[0].location,
            statements,
        )

    def statement(self) -> Node:
        if self.match("LET"):
            return self.let_statement()

        if self.match("PRINT"):
            return self.print_statement()

        if self.match("IF"):
            return self.if_statement()

        if self.match("WHILE"):
            return self.while_statement()

        if self.match("PUNCT", "{"):
            return self.block_statement(
                self.tokens[self.position - 1].location
            )

        if self.check("IDENT") and self.tokens[
            min(self.position + 1, len(self.tokens) - 1)
        ].value == "=":
            return self.assignment_statement()

        return self.expression_statement()

    def let_statement(self) -> LetStatement:
        name = self.expect("IDENT", description="variable name")
        self.expect("PUNCT", "=", "equals sign")
        initializer = self.expression()
        self.expect("PUNCT", ";", "semicolon")

        return LetStatement(
            name.location,
            name.value,
            initializer,
        )

    def assignment_statement(self) -> Assignment:
        name = self.expect("IDENT")
        self.expect("PUNCT", "=")
        expression = self.expression()
        self.expect("PUNCT", ";")

        return Assignment(
            name.location,
            name.value,
            expression,
        )

    def print_statement(self) -> PrintStatement:
        location = self.tokens[self.position - 1].location
        expression = self.expression()
        self.expect("PUNCT", ";")

        return PrintStatement(location, expression)

    def expression_statement(self) -> ExpressionStatement:
        expression = self.expression()
        self.expect("PUNCT", ";")

        return ExpressionStatement(
            expression.location,
            expression,
        )

    def block_statement(self, location: SourceLocation) -> Block:
        statements = []

        while not self.check("PUNCT", "}"):
            if self.check("EOF"):
                raise NovaSyntaxError(
                    f"Unclosed block starting at {location}"
                )

            statements.append(self.statement())

        self.advance()
        return Block(location, statements)

    def require_block(self) -> Block:
        token = self.expect("PUNCT", "{")
        return self.block_statement(token.location)

    def if_statement(self) -> IfStatement:
        location = self.tokens[self.position - 1].location

        condition = self.expression()
        then_branch = self.require_block()

        else_branch = None

        if self.match("ELSE"):
            if self.match("IF"):
                nested = self.if_statement()
                else_branch = Block(
                    nested.location,
                    [nested],
                )
            else:
                else_branch = self.require_block()

        return IfStatement(
            location,
            condition,
            then_branch,
            else_branch,
        )

    def while_statement(self) -> WhileStatement:
        location = self.tokens[self.position - 1].location
        condition = self.expression()
        body = self.require_block()

        return WhileStatement(location, condition, body)

    def expression(self, minimum: int = 1) -> Node:
        left = self.prefix()

        while True:
            token = self.peek()
            operator = token.value

            if token.kind == "AND":
                operator = "and"
            elif token.kind == "OR":
                operator = "or"
            elif token.kind == "OP":
                pass
            else:
                break

            precedence = self.PRECEDENCE.get(operator, -1)

            if precedence < minimum:
                break

            self.advance()
            right = self.expression(precedence + 1)

            left = Binary(
                token.location,
                left,
                operator,
                right,
            )

        return left

    def prefix(self) -> Node:
        token = self.advance()

        if token.kind == "NUMBER":
            return Literal(token.location, token.value)

        if token.kind == "STRING":
            return Literal(token.location, token.value)

        if token.kind == "TRUE":
            return Literal(token.location, True)

        if token.kind == "FALSE":
            return Literal(token.location, False)

        if token.kind == "IDENT":
            return Variable(token.location, token.value)

        if token.kind == "NOT":
            operand = self.expression(6)
            return Unary(token.location, "not", operand)

        if token.kind == "OP" and token.value in ("-", "+"):
            operand = self.expression(6)
            return Unary(token.location, token.value, operand)

        if token.kind == "PUNCT" and token.value == "(":
            expression = self.expression()
            self.expect("PUNCT", ")")
            return expression

        raise NovaSyntaxError(
            f"Expected an expression at {token.location}, "
            f"got {token.value!r}"
        )


# ============================================================
# AST optimizer
# ============================================================

def constant_value(node: Node):
    if isinstance(node, Literal):
        return True, node.value

    if isinstance(node, Unary):
        known, value = constant_value(node.operand)

        if not known:
            return False, None

        try:
            if node.operator == "-":
                return True, -value
            if node.operator == "+":
                return True, +value
            if node.operator == "not":
                return True, not bool(value)
        except (TypeError, ValueError):
            return False, None

    if isinstance(node, Binary):
        left_known, left = constant_value(node.left)
        right_known, right = constant_value(node.right)

        if not left_known or not right_known:
            return False, None

        try:
            result = apply_binary(node.operator, left, right)
            return True, result
        except (ArithmeticError, TypeError, ValueError):
            return False, None

    return False, None


def optimize_expression(node: Node) -> Node:
    if isinstance(node, Unary):
        node.operand = optimize_expression(node.operand)

    elif isinstance(node, Binary):
        node.left = optimize_expression(node.left)
        node.right = optimize_expression(node.right)

    known, value = constant_value(node)

    if known:
        return Literal(node.location, value)

    return node


class Optimizer:
    def optimize(self, program: Program) -> Program:
        program.statements = self.optimize_statements(
            program.statements
        )
        return program

    def optimize_statements(self, statements: list[Node]) -> list[Node]:
        optimized = []

        for statement in statements:
            if isinstance(statement, LetStatement):
                statement.initializer = optimize_expression(
                    statement.initializer
                )

            elif isinstance(statement, Assignment):
                statement.expression = optimize_expression(
                    statement.expression
                )

            elif isinstance(statement, PrintStatement):
                statement.expression = optimize_expression(
                    statement.expression
                )

            elif isinstance(statement, ExpressionStatement):
                statement.expression = optimize_expression(
                    statement.expression
                )

            elif isinstance(statement, Block):
                statement.statements = self.optimize_statements(
                    statement.statements
                )

            elif isinstance(statement, IfStatement):
                statement.condition = optimize_expression(
                    statement.condition
                )

                known, value = constant_value(statement.condition)

                if known:
                    selected = (
                        statement.then_branch
                        if bool(value)
                        else statement.else_branch
                    )

                    if selected is not None:
                        optimized.extend(
                            self.optimize_statements(selected.statements)
                        )
                    continue

                statement.then_branch.statements = (
                    self.optimize_statements(
                        statement.then_branch.statements
                    )
                )

                if statement.else_branch:
                    statement.else_branch.statements = (
                        self.optimize_statements(
                            statement.else_branch.statements
                        )
                    )

            elif isinstance(statement, WhileStatement):
                statement.condition = optimize_expression(
                    statement.condition
                )

                known, value = constant_value(statement.condition)

                if known and not bool(value):
                    continue

                statement.body.statements = (
                    self.optimize_statements(
                        statement.body.statements
                    )
                )

            optimized.append(statement)

        return optimized


# ============================================================
# Semantic analysis
# ============================================================

class SemanticAnalyzer:
    """
    Nova currently uses a single global variable namespace.

    Variables must be declared before use.
    Declarations inside a conditional branch are definitely
    available after the branch only if both paths declare them.
    Declarations inside loops are not assumed to execute.
    """

    def __init__(self):
        self.symbols: dict[str, int] = {}
        self.next_slot = 0

    def error(self, node: Node, message: str):
        raise NovaSemanticError(
            f"{message} at {node.location}"
        )

    def analyze(self, program: Program) -> dict[str, int]:
        self.analyze_statements(program.statements, set())
        return self.symbols

    def analyze_statements(
        self,
        statements: list[Node],
        initialized: set[str],
    ) -> set[str]:

        current = set(initialized)

        for statement in statements:
            if isinstance(statement, LetStatement):
                if statement.name in self.symbols:
                    self.error(
                        statement,
                        f"Variable '{statement.name}' is already declared",
                    )

                self.analyze_expression(
                    statement.initializer,
                    current,
                )

                self.symbols[statement.name] = self.next_slot
                self.next_slot += 1
                current.add(statement.name)

            elif isinstance(statement, Assignment):
                if statement.name not in self.symbols:
                    self.error(
                        statement,
                        f"Assignment to undeclared variable '{statement.name}'",
                    )

                if statement.name not in current:
                    self.error(
                        statement,
                        f"Variable '{statement.name}' may be uninitialized",
                    )

                self.analyze_expression(statement.expression, current)

            elif isinstance(statement, PrintStatement):
                self.analyze_expression(statement.expression, current)

            elif isinstance(statement, ExpressionStatement):
                self.analyze_expression(statement.expression, current)

            elif isinstance(statement, Block):
                current = self.analyze_statements(
                    statement.statements,
                    current,
                )

            elif isinstance(statement, IfStatement):
                self.analyze_expression(statement.condition, current)

                then_state = self.analyze_statements(
                    statement.then_branch.statements,
                    set(current),
                )

                if statement.else_branch:
                    else_state = self.analyze_statements(
                        statement.else_branch.statements,
                        set(current),
                    )
                else:
                    else_state = set(current)

                current = then_state & else_state

            elif isinstance(statement, WhileStatement):
                self.analyze_expression(statement.condition, current)

                self.analyze_statements(
                    statement.body.statements,
                    set(current),
                )

        return current

    def analyze_expression(
        self,
        expression: Node,
        initialized: set[str],
    ) -> None:

        if isinstance(expression, Literal):
            return

        if isinstance(expression, Variable):
            if expression.name not in self.symbols:
                self.error(
                    expression,
                    f"Undefined variable '{expression.name}'",
                )

            if expression.name not in initialized:
                self.error(
                    expression,
                    f"Variable '{expression.name}' may be uninitialized",
                )

            return

        if isinstance(expression, Unary):
            self.analyze_expression(
                expression.operand,
                initialized,
            )
            return

        if isinstance(expression, Binary):
            self.analyze_expression(expression.left, initialized)
            self.analyze_expression(expression.right, initialized)
            return

        self.error(expression, "Unknown expression node")


# ============================================================
# Runtime operators
# ============================================================

def apply_binary(operator: str, left: Any, right: Any):
    if operator == "and":
        return bool(left) and bool(right)

    if operator == "or":
        return bool(left) or bool(right)

    if operator in ("==", "!="):
        return left == right if operator == "==" else left != right

    if operator in ("<", ">", "<=", ">="):
        if type(left) is not type(right):
            if not (
                isinstance(left, (int, float))
                and not isinstance(left, bool)
                and isinstance(right, (int, float))
                and not isinstance(right, bool)
            ):
                raise TypeError("Cannot compare incompatible types")

        if operator == "<":
            return left < right
        if operator == ">":
            return left > right
        if operator == "<=":
            return left <= right
        return left >= right

    if operator == "+":
        if isinstance(left, str) and isinstance(right, str):
            return left + right

        if is_number(left) and is_number(right):
            return left + right

        raise TypeError(" '+' requires two numbers or two strings")

    if operator in ("-", "*", "/", "%"):
        if not is_number(left) or not is_number(right):
            raise TypeError(f"'{operator}' requires numeric operands")

        if operator == "-":
            return left - right
        if operator == "*":
            return left * right
        if operator == "/":
            return left / right
        if operator == "%":
            return left % right

    raise ValueError(f"Unknown operator: {operator}")


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ============================================================
# Bytecode compiler
# ============================================================

@dataclass
class Instruction:
    opcode: str
    argument: Any
    line: int

    def __repr__(self):
        if self.argument is None:
            return f"{self.opcode:<12} ; line {self.line}"

        return (
            f"{self.opcode:<12} {self.argument!r} "
            f"; line {self.line}"
        )


class BytecodeCompiler:
    def __init__(self, symbols: dict[str, int]):
        self.symbols = symbols
        self.instructions: list[Instruction] = []

    def emit(self, opcode: str, argument: Any, node: Node) -> int:
        self.instructions.append(
            Instruction(opcode, argument, node.location.line)
        )
        return len(self.instructions) - 1

    def patch(self, position: int, target: int):
        self.instructions[position].argument = target

    def compile(self, program: Program) -> list[Instruction]:
        for statement in program.statements:
            self.compile_statement(statement)

        self.emit("HALT", None, program)
        return self.instructions

    def compile_statement(self, node: Node):
        if isinstance(node, LetStatement):
            self.compile_expression(node.initializer)
            self.emit(
                "STORE",
                self.symbols[node.name],
                node,
            )

        elif isinstance(node, Assignment):
            self.compile_expression(node.expression)
            self.emit(
                "STORE",
                self.symbols[node.name],
                node,
            )

        elif isinstance(node, PrintStatement):
            self.compile_expression(node.expression)
            self.emit("PRINT", None, node)

        elif isinstance(node, ExpressionStatement):
            self.compile_expression(node.expression)
            self.emit("POP", None, node)

        elif isinstance(node, Block):
            for statement in node.statements:
                self.compile_statement(statement)

        elif isinstance(node, IfStatement):
            self.compile_expression(node.condition)

            false_jump = self.emit("JUMP_IF_FALSE", None, node)

            for statement in node.then_branch.statements:
                self.compile_statement(statement)

            if node.else_branch:
                end_jump = self.emit("JUMP", None, node)
                self.patch(false_jump, len(self.instructions))

                for statement in node.else_branch.statements:
                    self.compile_statement(statement)

                self.patch(end_jump, len(self.instructions))
            else:
                self.patch(false_jump, len(self.instructions))

        elif isinstance(node, WhileStatement):
            loop_start = len(self.instructions)

            self.compile_expression(node.condition)
            exit_jump = self.emit("JUMP_IF_FALSE", None, node)

            for statement in node.body.statements:
                self.compile_statement(statement)

            self.emit("JUMP", loop_start, node)
            self.patch(exit_jump, len(self.instructions))

        else:
            raise NovaError(
                f"Compiler does not support node: {type(node).__name__}"
            )

    def compile_expression(self, node: Node):
        if isinstance(node, Literal):
            self.emit("PUSH", node.value, node)

        elif isinstance(node, Variable):
            self.emit(
                "LOAD",
                self.symbols[node.name],
                node,
            )

        elif isinstance(node, Unary):
            self.compile_expression(node.operand)

            opcode = {
                "-": "NEG",
                "+": "POS",
                "not": "NOT",
            }[node.operator]

            self.emit(opcode, None, node)

        elif isinstance(node, Binary):
            self.compile_expression(node.left)
            self.compile_expression(node.right)

            opcode = {
                "+": "ADD",
                "-": "SUB",
                "*": "MUL",
                "/": "DIV",
                "%": "MOD",
                "==": "EQ",
                "!=": "NE",
                "<": "LT",
                ">": "GT",
                "<=": "LE",
                ">=": "GE",
                "and": "AND",
                "or": "OR",
            }[node.operator]

            self.emit(opcode, None, node)

        else:
            raise NovaError(
                f"Unknown expression node: {type(node).__name__}"
            )


# ============================================================
# Virtual machine
# ============================================================

class VirtualMachine:
    def __init__(
        self,
        instructions: list[Instruction],
        variable_count: int,
        max_steps: int = 1_000_000,
    ):
        self.instructions = instructions
        self.variables = [None] * variable_count
        self.stack: list[Any] = []
        self.ip = 0
        self.steps = 0
        self.max_steps = max_steps
        self.halted = False

    def pop(self):
        if not self.stack:
            raise NovaRuntimeError("Stack underflow")
        return self.stack.pop()

    def push(self, value):
        self.stack.append(value)

    def execute(self):
        while not self.halted:
            if self.ip < 0 or self.ip >= len(self.instructions):
                raise NovaRuntimeError(
                    "Instruction pointer outside bytecode"
                )

            self.steps += 1

            if self.steps > self.max_steps:
                raise NovaRuntimeError(
                    f"Execution limit exceeded ({self.max_steps} steps). "
                    "Possible infinite loop."
                )

            instruction = self.instructions[self.ip]
            self.ip += 1

            try:
                self.run_instruction(instruction)
            except NovaRuntimeError:
                raise
            except (ArithmeticError, TypeError, ValueError, IndexError) as error:
                raise NovaRuntimeError(
                    f"{error} at source line {instruction.line}"
                ) from error

        return self.steps

    def run_instruction(self, instruction: Instruction):
        opcode = instruction.opcode
        argument = instruction.argument

        if opcode == "PUSH":
            self.push(argument)

        elif opcode == "LOAD":
            value = self.variables[argument]
            if value is None:
                raise NovaRuntimeError(
                    f"Uninitialized variable at line {instruction.line}"
                )
            self.push(value)

        elif opcode == "STORE":
            self.variables[argument] = self.pop()

        elif opcode == "POP":
            self.pop()

        elif opcode == "PRINT":
            print(self.display(self.pop()))

        elif opcode == "NEG":
            value = self.pop()
            if not is_number(value):
                raise NovaRuntimeError("Unary minus requires a number")
            self.push(-value)

        elif opcode == "POS":
            value = self.pop()
            if not is_number(value):
                raise NovaRuntimeError("Unary plus requires a number")
            self.push(+value)

        elif opcode == "NOT":
            self.push(not bool(self.pop()))

        elif opcode in {
            "ADD", "SUB", "MUL", "DIV", "MOD",
            "EQ", "NE", "LT", "GT", "LE", "GE",
            "AND", "OR",
        }:
            right = self.pop()
            left = self.pop()

            operator = {
                "ADD": "+",
                "SUB": "-",
                "MUL": "*",
                "DIV": "/",
                "MOD": "%",
                "EQ": "==",
                "NE": "!=",
                "LT": "<",
                "GT": ">",
                "LE": "<=",
                "GE": ">=",
                "AND": "and",
                "OR": "or",
            }[opcode]

            self.push(apply_binary(operator, left, right))

        elif opcode == "JUMP":
            self.ip = argument

        elif opcode == "JUMP_IF_FALSE":
            condition = self.pop()
            if not bool(condition):
                self.ip = argument

        elif opcode == "HALT":
            self.halted = True

        else:
            raise NovaRuntimeError(f"Unknown opcode: {opcode}")

    @staticmethod
    def display(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"

        if isinstance(value, float) and value.is_integer():
            return str(int(value))

        return str(value)


# ============================================================
# Compiler pipeline
# ============================================================

class NovaCompiler:
    def __init__(
        self,
        optimize: bool = True,
        max_steps: int = 1_000_000,
    ):
        self.optimize_enabled = optimize
        self.max_steps = max_steps
        self.tokens: list[Token] = []
        self.ast: Program | None = None
        self.symbols: dict[str, int] = {}
        self.bytecode: list[Instruction] = []

    def compile(self, source: str):
        self.tokens = Lexer(source).tokenize()

        self.ast = Parser(self.tokens).parse()

        if self.optimize_enabled:
            self.ast = Optimizer().optimize(self.ast)

        analyzer = SemanticAnalyzer()
        self.symbols = analyzer.analyze(self.ast)

        bytecode_compiler = BytecodeCompiler(self.symbols)
        self.bytecode = bytecode_compiler.compile(self.ast)

        return self.bytecode

    def run(self, source: str) -> int:
        self.compile(source)

        machine = VirtualMachine(
            self.bytecode,
            variable_count=len(self.symbols),
            max_steps=self.max_steps,
        )

        return machine.execute()


# ============================================================
# Inspection utilities
# ============================================================

def print_tokens(tokens: list[Token]):
    print("\nTOKEN STREAM")
    print("=" * 65)

    for index, token in enumerate(tokens):
        print(
            f"{index:04d}  "
            f"{token.kind:<12} "
            f"{str(token.value):<20} "
            f"{token.location}"
        )


def print_ast(node: Any, indent: int = 0):
    prefix = "  " * indent

    if isinstance(node, list):
        for child in node:
            print_ast(child, indent)
        return

    if not hasattr(node, "__dataclass_fields__"):
        print(prefix + repr(node))
        return

    print(prefix + type(node).__name__)

    for field_name in node.__dataclass_fields__:
        if field_name == "location":
            continue

        value = getattr(node, field_name)

        print(prefix + f"  {field_name}:")

        if isinstance(value, list):
            print_ast(value, indent + 2)
        elif hasattr(value, "__dataclass_fields__"):
            print_ast(value, indent + 2)
        else:
            print(prefix + "    " + repr(value))


def print_bytecode(instructions: list[Instruction]):
    print("\nGENERATED BYTECODE")
    print("=" * 65)

    for index, instruction in enumerate(instructions):
        print(f"{index:04d}  {instruction}")


# ============================================================
# Interactive REPL
# ============================================================

def repl():
    print("Nova Language v1.0")
    print("Type Nova statements and finish each with ';'.")
    print("Commands: :help, :quit, :reset\n")

    variables: dict[str, Any] = {}

    while True:
        try:
            line = input("nova> ").strip()

            if not line:
                continue

            if line == ":quit":
                break

            if line == ":help":
                print("""
Nova syntax:
    let x = 10;
    x = x + 5;
    print x;

    if x > 10 {
        print "large";
    } else {
        print "small";
    }

    while x > 0 {
        print x;
        x = x - 1;
    }

Supported operators:
    + - * / %
    == != < > <= >=
    and or not

Strings use single or double quotes.
Comments begin with #.
Every statement ends with a semicolon.
                """)
                continue

            if line == ":reset":
                variables.clear()
                print("REPL variables cleared.")
                continue

            # REPL mode persists variables between submissions.
            source = "\n".join(
                f"let {name} = {repr(value).lower() if isinstance(value, bool) else repr(value)};"
                for name, value in variables.items()
            )

            source += "\n" + line

            compiler = NovaCompiler()
            compiler.compile(source)

            machine = VirtualMachine(
                compiler.bytecode,
                len(compiler.symbols),
            )

            for name, slot in compiler.symbols.items():
                if name in variables:
                    machine.variables[slot] = variables[name]

            machine.execute()

            for name, slot in compiler.symbols.items():
                variables[name] = machine.variables[slot]

        except (NovaError, ValueError) as error:
            print(f"ERROR: {error}")

        except KeyboardInterrupt:
            print("\nUse :quit to exit.")

        except EOFError:
            print()
            break


# ============================================================
# CLI
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        prog="nova",
        description="Nova - a miniature compiler and virtual machine.",
    )

    parser.add_argument(
        "file",
        nargs="?",
        help="Path to a .nova source file",
    )

    parser.add_argument(
        "-e",
        "--execute",
        help="Execute Nova source directly",
    )

    parser.add_argument(
        "--tokens",
        action="store_true",
        help="Print lexer output",
    )

    parser.add_argument(
        "--ast",
        action="store_true",
        help="Print optimized abstract syntax tree",
    )

    parser.add_argument(
        "--bytecode",
        action="store_true",
        help="Print generated bytecode",
    )

    parser.add_argument(
        "--no-optimize",
        action="store_true",
        help="Disable AST optimization",
    )

    parser.add_argument(
        "--max-steps",
        type=int,
        default=1_000_000,
        help="Maximum virtual machine instruction count",
    )

    args = parser.parse_args()

    if args.max_steps < 1:
        parser.error("--max-steps must be positive")

    if args.execute is not None:
        source = args.execute

    elif args.file:
        path = Path(args.file)

        if not path.is_file():
            parser.error(f"File not found: {path}")

        try:
            source = path.read_text(encoding="utf-8")
        except OSError as error:
            parser.error(f"Could not read source file: {error}")

    else:
        repl()
        return

    compiler = NovaCompiler(
        optimize=not args.no_optimize,
        max_steps=args.max_steps,
    )

    try:
        compiler.compile(source)

        if args.tokens:
            print_tokens(compiler.tokens)

        if args.ast:
            print("\nOPTIMIZED ABSTRACT SYNTAX TREE")
            print("=" * 65)
            print_ast(compiler.ast)

        if args.bytecode:
            print_bytecode(compiler.bytecode)

        if not (args.tokens or args.ast or args.bytecode):
            machine = VirtualMachine(
                compiler.bytecode,
                len(compiler.symbols),
                max_steps=args.max_steps,
            )

            steps = machine.execute()
            print(f"\n[ Nova completed in {steps} VM steps ]")

    except NovaError as error:
        print(f"\nNOVA ERROR: {error}", file=sys.stderr)
        sys.exit(1)

    except OSError as error:
        print(f"\nSYSTEM ERROR: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
