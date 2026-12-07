"""Restricted exact arithmetic verification for generated practice answers."""

from __future__ import annotations

import ast
from fractions import Fraction
import re


class ArithmeticValidationError(ValueError):
    """Raised when a generated arithmetic expression is unsafe or unsupported."""


_MAX_NODES = 40
_MAX_BITS = 256
_NUMERIC_MARKERS = re.compile(
    r"(?:\d|[+*/=×÷]|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\b)",
    re.IGNORECASE,
)


def _bounded(value: Fraction) -> Fraction:
    if value.numerator.bit_length() > _MAX_BITS or value.denominator.bit_length() > _MAX_BITS:
        raise ArithmeticValidationError("Arithmetic expression exceeds the supported numeric range.")
    return value


def evaluate_arithmetic(expression: str) -> Fraction:
    """Evaluate only numeric literals, parentheses, unary signs, and + - * /."""
    if not expression or len(expression) > 120:
        raise ArithmeticValidationError("Arithmetic expression length is invalid.")
    normalized = expression.replace("×", "*").replace("÷", "/").replace("^", "**")
    try:
        tree = ast.parse(normalized, mode="eval")
    except (SyntaxError, ValueError) as error:
        raise ArithmeticValidationError("Arithmetic expression is malformed.") from error
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise ArithmeticValidationError("Arithmetic expression is too complex.")

    def visit(node: ast.AST) -> Fraction:
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if len(str(node.value)) > 24:
                raise ArithmeticValidationError("Numeric literal is too long.")
            try:
                return _bounded(Fraction(str(node.value)))
            except (ValueError, ZeroDivisionError, OverflowError) as error:
                raise ArithmeticValidationError("Numeric literal is invalid.") from error
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return _bounded(value if isinstance(node.op, ast.UAdd) else -value)
        if isinstance(node, ast.BinOp):
            left = visit(node.left)
            right = visit(node.right)
            if isinstance(node.op, ast.Add):
                return _bounded(left + right)
            if isinstance(node.op, ast.Sub):
                return _bounded(left - right)
            if isinstance(node.op, ast.Mult):
                return _bounded(left * right)
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ArithmeticValidationError("Division by zero is unsupported.")
                return _bounded(left / right)
        raise ArithmeticValidationError("Expression contains an unsupported operation.")

    return visit(tree)


def numeric_answer_matches(answer: str, expected: Fraction) -> bool:
    try:
        return evaluate_arithmetic(answer) == expected
    except ArithmeticValidationError:
        return False


def format_fraction(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def has_numeric_marker(text: str) -> bool:
    return _NUMERIC_MARKERS.search(text) is not None


def display_expression(expression: str) -> str:
    parsed = ast.parse(expression.replace("×", "*").replace("÷", "/"), mode="eval")
    import ast as ast_module

    return ast_module.unparse(parsed.body).replace("*", "×").replace("/", "÷")
