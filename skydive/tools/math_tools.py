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


_MAX_EXPR_LEN = 200
_MAX_DEPTH = 24
_MAX_MAG = 1e15


def _eval_node(node: ast.AST, depth: int = 0) -> float:
    if depth > _MAX_DEPTH:
        raise ValueError("expression nested too deeply")
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left, depth + 1)
        right = _eval_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 100 or abs(left) > 1e6:
                raise ValueError("exponent or base too large")
            # Guard against huge integer overflow via float log bound
            if left != 0 and right > 0 and (right * math.log10(abs(left))) > 15:
                raise ValueError("power result too large")
        val = _BIN_OPS[type(node.op)](left, right)
        if isinstance(val, (int, float)) and (math.isinf(val) or abs(val) > _MAX_MAG):
            raise ValueError("result too large")
        return val
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand, depth + 1))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if len(node.args) > 2:
            raise ValueError("too many arguments")
        args = [_eval_node(a, depth + 1) for a in node.args]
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
        if len(expression or "") > _MAX_EXPR_LEN:
            return "ERROR: expression too long"
        norm = _normalize(expression)
        tree = ast.parse(norm, mode="eval")
        val = _eval_node(tree)
        return _fmt(val)
    except ZeroDivisionError:
        return "ERROR: division by zero"
    except Exception as e:
        return f"ERROR: invalid math expression ({e})"

