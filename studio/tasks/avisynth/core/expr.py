"""`{expression}` placeholders in preset arguments, e.g. `-b:a {64*ch}k`.

Only arithmetic on numbers and the given names, plus min/max/round/int, is
allowed: nothing else from Python can run.
"""

from __future__ import annotations

import ast
import operator
import re

from .errors import JobError

_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
_BINARY = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS = {"min": min, "max": max, "round": round, "int": int}


def evaluate(expression: str, names: dict[str, float]) -> float:
    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise JobError(f"Unknown name '{node.id}' in {{{expression}}} "
                               f"(available: {', '.join(sorted(names))})")
            return names[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            return _BINARY[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](walk(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _FUNCTIONS and not node.keywords):
            return _FUNCTIONS[node.func.id](*(walk(a) for a in node.args))
        raise JobError(f"Not allowed in {{{expression}}}: {ast.unparse(node)}")

    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        raise JobError(f"Bad expression {{{expression}}}") from None
    try:
        return walk(tree)
    except ZeroDivisionError:
        raise JobError(f"Division by zero in {{{expression}}}") from None


def _format(value: float) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def expand(text: str, names: dict[str, float]) -> str:
    """Replace each {expression} in text with its value."""
    return _PLACEHOLDER.sub(lambda m: _format(evaluate(m.group(1), names)), text)


def placeholders(text: str) -> list[str]:
    return _PLACEHOLDER.findall(text)
