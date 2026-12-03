"""条件分支表达式求值器。

支持字段路径、字面量、比较运算、contains / in 以及 and / or / not 组合。
刻意不实现完整 DSL，只覆盖自动化流程里最常见的判断场景。
"""

from __future__ import annotations

import re
from typing import Any


def get_path(context: dict, path: str) -> Any:
    """读取点分路径，例如 lead.email；找不到返回 None。"""
    current: Any = context
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _split_top(expression: str, token: str) -> list[str]:
    """仅在引号外按 token 切分，避免字符串里的 'and' 被误判。"""
    parts: list[str] = []
    depth = 0
    quote = ""
    start = 0
    i = 0
    while i < len(expression):
        ch = expression[i]
        if quote:
            if ch == quote and (i == 0 or expression[i - 1] != "\\"):
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif expression.startswith(token, i):
            if depth == 0:
                parts.append(expression[start:i])
                start = i + len(token)
            i += len(token) - 1
        i += 1
    parts.append(expression[start:])
    return [p.strip() for p in parts if p.strip()]


def _literal(raw: str, context: dict) -> Any:
    """把表达式右侧转成值：数字 / 布尔 / 引号字符串 / 字段路径。"""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text) if "." in text else int(text)
    if re.fullmatch(r"[\w.]+", text):
        value = get_path(context, text)
        # 裸词优先当字段路径；路径不存在时退化为字符串字面量（如 contains vip）
        return text if value is None else value
    return text


_COMPARE = re.compile(
    r"^(?P<left>[\w.]+)\s*(?P<op>==|!=|>=|<=|>|<|contains|not_contains|in)\s*(?P<right>.+)$",
    re.DOTALL,
)


class ConditionEvaluator:
    """条件求值器：evaluate(表达式, 上下文) -> bool。"""

    def evaluate(self, expression: str, context: dict) -> bool:
        expr = expression.strip()
        if not expr:
            raise ValueError("条件表达式不能为空")

        ors = _split_top(expr, " or ")
        if len(ors) > 1:
            return any(self.evaluate(part, context) for part in ors)
        ands = _split_top(expr, " and ")
        if len(ands) > 1:
            return all(self.evaluate(part, context) for part in ands)
        if expr.lower().startswith("not "):
            return not self.evaluate(expr[4:], context)

        match = _COMPARE.match(expr)
        if not match:
            raise ValueError(f"无法解析条件表达式: {expression}")
        left = get_path(context, match.group("left"))
        right = _literal(match.group("right"), context)
        op = match.group("op")
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == ">":
            return self._number(left) > self._number(right)
        if op == ">=":
            return self._number(left) >= self._number(right)
        if op == "<":
            return self._number(left) < self._number(right)
        if op == "<=":
            return self._number(left) <= self._number(right)
        if op == "contains":
            return right in left if isinstance(left, (str, list, dict)) else False
        if op == "not_contains":
            return right not in left if isinstance(left, (str, list, dict)) else True
        if op == "in":
            return left in right if isinstance(right, (str, list, dict)) else False
        raise ValueError(f"未知运算符: {op}")

    @staticmethod
    def _number(value: Any) -> float:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"无法转成数字进行比较: {value!r}") from exc
