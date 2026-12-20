"""Safe, instant exact math & percentage tool (no eval, no GUI calculator loop)."""
from __future__ import annotations

import ast
import math
import operator
import re

from . import tool

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_FUNCS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "log10": math.log10,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval_node(node.left), _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        args = [_eval_node(a) for a in node.args]
        return _FUNCS[node.func.id](*args)
    if isinstance(node, ast.Name) and node.id in ("pi", "e"):
        return math.pi if node.id == "pi" else math.e
    raise ValueError("unsupported expression")


def _normalize(expr: str) -> str:
    s = expr.strip().lower().replace(",", "").replace("×", "*").replace("÷", "/")
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)", r"((\1/100)*\2)", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*out\s*of\s*(\d+(?:\.\d+)?)", r"((\1/\2)*100)", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", s)
    return s


def _fmt(val: float) -> str:
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return f"{val:.6g}" if isinstance(val, float) else str(val)


@tool(
    "calculate",
    "Instantly evaluate arithmetic, percentages (e.g. '346/500*100', '15% of 200', '349-500'), and basic math. Always use this or answer directly instead of opening the Calculator app.",
    {"expression": {"type": "string"}},
    ["expression"],
)
def calculate(ctx, expression: str) -> str:
    try:
        norm = _normalize(expression)
        tree = ast.parse(norm, mode="eval")
        val = _eval_node(tree)
        return _fmt(val)
    except ZeroDivisionError:
        return "ERROR: division by zero"
    except Exception as e:
        return f"ERROR: invalid math expression ({e})"

